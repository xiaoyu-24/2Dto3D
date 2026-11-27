from dataclasses import dataclass, field
import base64
import io
import json
import time
from typing import Any

import httpx
from PIL import Image


def _build_probe_png_b64() -> str:
    img = Image.new("RGB", (64, 64), color=(236, 242, 238))
    for x in range(16, 48):
        for y in range(16, 48):
            img.putpixel((x, y), (35, 91, 75))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


TINY_PNG_B64 = _build_probe_png_b64()
RETRYABLE_HTTP_STATUS = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class RuntimeModelConfig:
    protocol: str
    base_url: str
    model_name: str
    api_key: str
    enable_thinking: bool = True
    max_steps: int = 10
    timeout_seconds: int = 180
    source: str = "project"
    profile_id: int | None = None
    provider_type: str = "custom"
    provider_name: str = ""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelTurn:
    text: str
    thinking: str
    tool_calls: list[ToolCall]
    stop_reason: str
    actual_model: str | None
    request_id: str | None
    response_id: str | None
    usage: dict[str, int]
    elapsed_ms: int
    raw_assistant: dict[str, Any] = field(default_factory=dict)


class DeepSeekAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.request_id = request_id


def _extract_request_id(headers: httpx.Headers) -> str | None:
    for header in ("request-id", "x-request-id", "x-ds-request-id", "ds-trace-id", "x-ds-trace-id"):
        value = headers.get(header)
        if value:
            return value
    return None


def _anthropic_endpoint(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/v1/messages"):
        return clean
    if clean.endswith("/v1"):
        return clean + "/messages"
    return clean + "/v1/messages"


def _openai_endpoint(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/chat/completions"):
        return clean
    if clean.endswith("/v1"):
        return clean + "/chat/completions"
    return clean + "/v1/chat/completions"


def _encode_anthropic_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    blocks: list[dict[str, Any]] = []
    for item in content:
        kind = item.get("type")
        if kind == "text":
            blocks.append({"type": "text", "text": item["text"]})
        elif kind == "image":
            blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": item.get("mime_type", "image/png"),
                    "data": item["data_b64"],
                },
            })
        elif kind == "tool_use":
            blocks.append({
                "type": "tool_use",
                "id": item["id"],
                "name": item["name"],
                "input": item.get("arguments", {}),
            })
        elif kind == "tool_result":
            blocks.append({
                "type": "tool_result",
                "tool_use_id": item["tool_call_id"],
                "content": _encode_anthropic_blocks(item["content"]),
                "is_error": bool(item.get("is_error", False)),
            })
        elif kind == "thinking" and item.get("thinking"):
            blocks.append({
                "type": "thinking",
                "thinking": item["thinking"],
                **({"signature": item["signature"]} if item.get("signature") else {}),
            })
    return blocks


def _encode_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for message in messages:
        role = message["role"]
        content = message["content"]
        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            reasoning = None
            if isinstance(content, str):
                text_parts.append(content)
            else:
                for item in content:
                    kind = item.get("type")
                    if kind == "text" and item.get("text"):
                        text_parts.append(item["text"])
                    elif kind == "thinking" and item.get("thinking"):
                        reasoning = item["thinking"]
                    elif kind == "tool_use":
                        tool_calls.append({
                            "id": item["id"],
                            "type": "function",
                            "function": {
                                "name": item["name"],
                                "arguments": json.dumps(item.get("arguments", {}), ensure_ascii=False),
                            },
                        })
            entry: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts) if text_parts else None}
            if reasoning:
                entry["reasoning_content"] = reasoning
            if tool_calls:
                entry["tool_calls"] = tool_calls
            out.append(entry)
            continue

        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue

        tool_results = [item for item in content if item.get("type") == "tool_result"]
        if tool_results:
            followup_images: list[dict[str, Any]] = []
            for item in tool_results:
                inner = item["content"]
                if isinstance(inner, str):
                    text_val = inner
                else:
                    texts = [part["text"] for part in inner if part.get("type") == "text"]
                    text_val = "\n".join(texts) or "OK"
                    for part in inner:
                        if part.get("type") == "image":
                            followup_images.append(part)
                out.append({"role": "tool", "tool_call_id": item["tool_call_id"], "content": text_val})
            if followup_images:
                parts: list[dict[str, Any]] = [{"type": "text", "text": "以上工具返回的局部放大图像如下："}]
                for img in followup_images:
                    mime = img.get("mime_type", "image/png")
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img['data_b64']}"}})
                out.append({"role": "user", "content": parts})
            continue

        parts = []
        for item in content:
            kind = item.get("type")
            if kind == "text":
                parts.append({"type": "text", "text": item["text"]})
            elif kind == "image":
                mime = item.get("mime_type", "image/png")
                parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{item['data_b64']}"}})
        out.append({"role": role, "content": parts})
    return out


def _parse_anthropic_sse(lines: list[str]) -> dict[str, Any]:
    message: dict[str, Any] = {"id": None, "model": None, "stop_reason": "end_turn", "content": [], "usage": {}}
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}

    for line in lines:
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        etype = event.get("type")
        if etype == "message_start":
            msg = event.get("message") or {}
            message["id"] = msg.get("id") or message["id"]
            message["model"] = msg.get("model") or message["model"]
            message["usage"].update(msg.get("usage") or {})
        elif etype == "content_block_start":
            idx = int(event.get("index", len(blocks)))
            cb = dict(event.get("content_block") or {})
            blocks[idx] = cb
            if cb.get("type") == "tool_use":
                partial_json[idx] = []
        elif etype == "content_block_delta":
            idx = int(event.get("index", 0))
            delta = event.get("delta") or {}
            dtype = delta.get("type")
            cb = blocks.setdefault(idx, {})
            if dtype == "text_delta":
                cb["type"] = "text"
                cb["text"] = cb.get("text", "") + (delta.get("text") or "")
            elif dtype == "thinking_delta":
                cb["type"] = "thinking"
                cb["thinking"] = cb.get("thinking", "") + (delta.get("thinking") or "")
            elif dtype == "signature_delta":
                cb["signature"] = cb.get("signature", "") + (delta.get("signature") or "")
            elif dtype == "input_json_delta":
                partial_json.setdefault(idx, []).append(delta.get("partial_json") or "")
        elif etype == "message_delta":
            delta = event.get("delta") or {}
            if delta.get("stop_reason"):
                message["stop_reason"] = delta["stop_reason"]
            message["usage"].update(event.get("usage") or {})

    for idx in sorted(blocks):
        cb = blocks[idx]
        if cb.get("type") == "tool_use" and idx in partial_json:
            joined = "".join(partial_json[idx]).strip()
            if joined:
                try:
                    cb["input"] = json.loads(joined)
                except ValueError:
                    cb["input"] = {"_raw": joined}
        message["content"].append(cb)
    return message


def _parse_openai_sse(lines: list[str]) -> dict[str, Any]:
    response: dict[str, Any] = {"id": None, "model": None, "usage": {}, "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "", "reasoning_content": "", "tool_calls": []}}]}
    msg = response["choices"][0]["message"]
    tc_map: dict[int, dict[str, Any]] = {}

    for line in lines:
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            chunk = json.loads(raw)
        except ValueError:
            continue
        response["id"] = chunk.get("id") or response["id"]
        response["model"] = chunk.get("model") or response["model"]
        if chunk.get("usage"):
            response["usage"].update(chunk["usage"])
        choices = chunk.get("choices") or []
        if not choices:
            continue
        ch = choices[0]
        if ch.get("finish_reason"):
            response["choices"][0]["finish_reason"] = ch["finish_reason"]
        delta = ch.get("delta") or {}
        if delta.get("content"):
            msg["content"] += delta["content"]
        if delta.get("reasoning_content"):
            msg["reasoning_content"] += delta["reasoning_content"]
        for tc in delta.get("tool_calls") or []:
            idx = int(tc.get("index", 0))
            slot = tc_map.setdefault(idx, {"id": tc.get("id") or f"call_{idx + 1}", "type": "function", "function": {"name": "", "arguments": ""}})
            if tc.get("id"):
                slot["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] += fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]

    msg["tool_calls"] = [tc_map[i] for i in sorted(tc_map)]
    return response


class DeepSeekClient:
    def __init__(self, config: RuntimeModelConfig, *, transport: httpx.BaseTransport | None = None):
        self.config = config
        self._transport = transport

    def create_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 8192,
    ) -> ModelTurn:
        if self.config.protocol == "anthropic":
            return self._call_anthropic(system=system, messages=messages, tools=tools or [], max_tokens=max_tokens)
        if self.config.protocol == "openai":
            return self._call_openai(system=system, messages=messages, tools=tools or [], max_tokens=max_tokens)
        raise ValueError(f"不支持的模型协议: {self.config.protocol}")

    def _post_with_retry(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[int, httpx.Headers, str, list[str] | None, str, int]:
        started = time.monotonic()
        timeout = httpx.Timeout(float(self.config.timeout_seconds), connect=25.0)
        last_error: Exception | None = None

        for attempt in range(3):
            if attempt > 0 and self._transport is None:
                time.sleep(1.5 * attempt)
            try:
                with httpx.Client(timeout=timeout, transport=self._transport) as client:
                    with client.stream("POST", url, headers=headers, json=payload) as response:
                        status = response.status_code
                        resp_headers = response.headers
                        ctype = (resp_headers.get("content-type") or "").lower()
                        if status in RETRYABLE_HTTP_STATUS and attempt < 2:
                            response.read()
                            continue
                        if status == 200 and "text/event-stream" in ctype:
                            lines = list(response.iter_lines())
                            return status, resp_headers, ctype, lines, "", round((time.monotonic() - started) * 1000)
                        body_text = response.read().decode("utf-8", errors="replace")
                        return status, resp_headers, ctype, None, body_text, round((time.monotonic() - started) * 1000)
            except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.WriteTimeout) as error:
                last_error = error
                if attempt < 2:
                    continue
                if isinstance(error, httpx.TimeoutException):
                    raise DeepSeekAPIError(f"模型请求超时（>{self.config.timeout_seconds}s）") from error
                raise DeepSeekAPIError(f"模型网络请求失败：{type(error).__name__}") from error
            except httpx.HTTPError as error:
                raise DeepSeekAPIError(f"模型网络请求失败：{type(error).__name__}") from error

        raise DeepSeekAPIError(f"模型网络请求失败：{type(last_error).__name__ if last_error else 'unknown'}")

    def _call_anthropic(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int,
    ) -> ModelTurn:
        url = _anthropic_endpoint(self.config.base_url)
        headers = {
            "x-api-key": self.config.api_key,
            "Authorization": f"Bearer {self.config.api_key}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "max_tokens": max_tokens,
            "stream": True,
            "system": system,
            "messages": [{"role": m["role"], "content": _encode_anthropic_blocks(m["content"])} for m in messages],
        }
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
                for t in tools
            ]
        is_official_anthropic = self.config.provider_type == "anthropic" or "api.anthropic.com" in self.config.base_url.lower()
        if not self.config.enable_thinking:
            payload["thinking"] = {"type": "disabled"}
        elif is_official_anthropic and max_tokens >= 2048:
            payload["thinking"] = {"type": "enabled", "budget_tokens": min(10000, max_tokens // 2)}

        status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
        for _ in range(2):
            if status != 400:
                break
            lower_err = body_text.lower()
            if "thinking" in lower_err and "thinking" in payload:
                payload.pop("thinking", None)
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            if "max_tokens" in lower_err and payload.get("max_tokens", 0) > 8192:
                payload["max_tokens"] = 8192
                if isinstance(payload.get("thinking"), dict) and "budget_tokens" in payload["thinking"]:
                    payload["thinking"]["budget_tokens"] = min(payload["thinking"]["budget_tokens"], 4096)
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            break
        request_id = _extract_request_id(resp_headers)
        if status != 200:
            snippet = body_text[:300].replace(self.config.api_key, "***")
            raise DeepSeekAPIError(f"模型接口返回 HTTP {status}: {snippet}", status, request_id)
        try:
            data = _parse_anthropic_sse(sse_lines) if sse_lines is not None else json.loads(body_text)
        except ValueError as error:
            raise DeepSeekAPIError("模型接口未返回合法 JSON", status, request_id) from error

        texts: list[str] = []
        thinkings: list[str] = []
        tool_calls: list[ToolCall] = []
        normalized_blocks: list[dict[str, Any]] = []
        for block in data.get("content", []):
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text", ""))
                normalized_blocks.append({"type": "text", "text": block.get("text", "")})
            elif kind == "thinking":
                thinkings.append(block.get("thinking", ""))
                normalized_blocks.append({
                    "type": "thinking",
                    "thinking": block.get("thinking", ""),
                    **({"signature": block["signature"]} if block.get("signature") else {}),
                })
            elif kind == "tool_use":
                args = block.get("input") if isinstance(block.get("input"), dict) else {}
                tool_calls.append(ToolCall(id=block["id"], name=block["name"], arguments=args))
                normalized_blocks.append({"type": "tool_use", "id": block["id"], "name": block["name"], "arguments": args})

        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("input_tokens") or 0),
            "output_tokens": int(usage_raw.get("output_tokens") or 0),
            "cache_read_input_tokens": int(usage_raw.get("cache_read_input_tokens") or 0),
        }
        raw_stop = data.get("stop_reason") or "end_turn"
        stop_reason = "tool_use" if tool_calls else raw_stop
        return ModelTurn(
            text="\n".join(texts).strip(),
            thinking="\n".join(thinkings).strip(),
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            actual_model=data.get("model"),
            request_id=request_id or data.get("id"),
            response_id=data.get("id"),
            usage=usage,
            elapsed_ms=elapsed_ms,
            raw_assistant={"role": "assistant", "content": normalized_blocks},
        )

    def _call_openai(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int,
    ) -> ModelTurn:
        url = _openai_endpoint(self.config.base_url)
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        model_lower = self.config.model_name.lower()
        use_completion_tokens = model_lower.startswith(("o1", "o3", "o4", "gpt-5"))
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            ("max_completion_tokens" if use_completion_tokens else "max_tokens"): max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": _encode_openai_messages(system, messages),
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["input_schema"],
                    },
                }
                for t in tools
            ]
        status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
        for _ in range(3):
            if status != 400:
                break
            lower_err = body_text.lower()
            if "stream_options" in lower_err and "stream_options" in payload:
                payload.pop("stream_options", None)
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            if "max_completion_tokens" in lower_err and "max_tokens" in payload:
                payload["max_completion_tokens"] = payload.pop("max_tokens")
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            if "max_tokens" in lower_err and "max_tokens" in payload and payload["max_tokens"] > 8192:
                payload["max_tokens"] = 8192
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            if "max_completion_tokens" in lower_err and "max_completion_tokens" in payload and payload["max_completion_tokens"] > 8192:
                payload["max_completion_tokens"] = 8192
                status, resp_headers, _, sse_lines, body_text, elapsed_ms = self._post_with_retry(url, headers, payload)
                continue
            break
        request_id = _extract_request_id(resp_headers)
        if status != 200:
            snippet = body_text[:300].replace(self.config.api_key, "***")
            raise DeepSeekAPIError(f"模型接口返回 HTTP {status}: {snippet}", status, request_id)
        try:
            data = _parse_openai_sse(sse_lines) if sse_lines is not None else json.loads(body_text)
        except ValueError as error:
            raise DeepSeekAPIError("模型接口未返回合法 JSON", status, request_id) from error

        choices = data.get("choices") or []
        if not choices:
            raise DeepSeekAPIError("模型接口返回空 choices", status, request_id)
        choice = choices[0]
        message = choice.get("message") or {}
        text_val = (message.get("content") or "").strip()
        thinking_val = (message.get("reasoning_content") or "").strip()
        tool_calls: list[ToolCall] = []
        normalized_blocks: list[dict[str, Any]] = []
        if thinking_val:
            normalized_blocks.append({"type": "thinking", "thinking": thinking_val})
        if text_val:
            normalized_blocks.append({"type": "text", "text": text_val})
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except (ValueError, TypeError):
                args = {"_raw": str(raw_args)}
            tc = ToolCall(id=call.get("id") or f"call_{len(tool_calls) + 1}", name=fn.get("name", ""), arguments=args)
            tool_calls.append(tc)
            normalized_blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "arguments": tc.arguments})

        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("prompt_tokens") or 0),
            "output_tokens": int(usage_raw.get("completion_tokens") or 0),
            "cache_read_input_tokens": int(usage_raw.get("prompt_cache_hit_tokens") or 0),
        }
        raw_stop = choice.get("finish_reason") or "stop"
        stop_reason = "tool_use" if tool_calls else ("end_turn" if raw_stop == "stop" else raw_stop)
        return ModelTurn(
            text=text_val,
            thinking=thinking_val,
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            actual_model=data.get("model"),
            request_id=request_id or data.get("id"),
            response_id=data.get("id"),
            usage=usage,
            elapsed_ms=elapsed_ms,
            raw_assistant={"role": "assistant", "content": normalized_blocks},
        )

    def test_connection(self) -> dict[str, Any]:
        turn = self.create_turn(
            system="You are running a connectivity probe. Reply briefly with OK.",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Confirm you received this test image and reply OK."},
                        {"type": "image", "mime_type": "image/png", "data_b64": TINY_PNG_B64},
                    ],
                }
            ],
            tools=[
                {
                    "name": "ping",
                    "description": "Optional connectivity probe tool.",
                    "input_schema": {"type": "object", "properties": {"echo": {"type": "string"}}},
                }
            ],
            max_tokens=128,
        )
        return {
            "ok": True,
            "protocol": self.config.protocol,
            "actual_model": turn.actual_model or self.config.model_name,
            "request_id": turn.request_id,
            "elapsed_ms": turn.elapsed_ms,
            "usage": turn.usage,
            "message": f"连接与多模态视觉测试通过（模型 {turn.actual_model or self.config.model_name}，耗时 {turn.elapsed_ms} ms）",
        }
