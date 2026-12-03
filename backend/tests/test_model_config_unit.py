import base64
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_secret_encrypt_decrypt_roundtrip(monkeypatch):
    monkeypatch.setenv("MODEL_SECRET_KEY", "test-master-secret-key-2026")
    from app.model_secrets import decrypt_secret, encrypt_secret, mask_api_key

    raw = "sk-deepseek-1234567890abcdef"
    ct1 = encrypt_secret(raw)
    ct2 = encrypt_secret(raw)
    assert isinstance(ct1, bytes)
    assert ct1 != ct2
    assert raw.encode() not in ct1
    assert decrypt_secret(ct1) == raw
    assert decrypt_secret(ct2) == raw

    with pytest.raises(ValueError):
        decrypt_secret(ct1[:-4] + b"XXXX")

    masked = mask_api_key(raw)
    assert raw not in masked
    assert masked.endswith("cdef")
    assert "****" in masked
    assert mask_api_key("short") == "****"
    assert mask_api_key("") is None


def test_validate_base_url_rejects_unsafe_schemes():
    from app.model_secrets import validate_base_url

    assert validate_base_url("https://api.deepseek.com/anthropic/") == "https://api.deepseek.com/anthropic"
    assert validate_base_url("http://127.0.0.1:8088/v1") == "http://127.0.0.1:8088/v1"
    for bad in ("", "ftp://example.com", "file:///etc/passwd", "https://", "not-a-url", "https://api.deepseek.com/bad url"):
        with pytest.raises(ValueError):
            validate_base_url(bad)


def test_probe_png_is_valid_decodable_image():
    import io
    from PIL import Image
    from app.deepseek_client import TINY_PNG_B64

    raw = base64.b64decode(TINY_PNG_B64)
    with Image.open(io.BytesIO(raw)) as img:
        img.verify()
    with Image.open(io.BytesIO(raw)) as img:
        assert img.format == "PNG"
        assert img.size == (64, 64)


def test_deepseek_client_anthropic_vision_and_tools():
    from app.deepseek_client import DeepSeekClient, RuntimeModelConfig

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            headers={"x-request-id": "req-anth-001"},
            json={
                "id": "msg_01",
                "model": "deepseek-reasoner-vision",
                "stop_reason": "tool_use",
                "content": [
                    {"type": "thinking", "thinking": "Inspecting title block"},
                    {"type": "text", "text": "放大查看尺寸区"},
                    {"type": "tool_use", "id": "tu_1", "name": "zoom_region", "input": {"page": 1, "rect": [0.1, 0.2, 0.5, 0.6]}},
                ],
                "usage": {"input_tokens": 1200, "output_tokens": 340},
            },
        )

    cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-chat",
        api_key="sk-secret-key-9999",
        enable_thinking=True,
        timeout_seconds=30,
    )
    client = DeepSeekClient(cfg, transport=httpx.MockTransport(handler))
    turn = client.create_turn(
        system="You are a CAD engineer.",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Read this drawing"},
                    {"type": "image", "mime_type": "image/png", "data_b64": base64.b64encode(b"\x89PNG").decode()},
                ],
            }
        ],
        tools=[
            {
                "name": "zoom_region",
                "description": "Zoom a region",
                "input_schema": {"type": "object", "properties": {"page": {"type": "integer"}}, "required": ["page"]},
            }
        ],
    )
    assert captured["url"] == "https://api.deepseek.com/anthropic/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-secret-key-9999"
    assert captured["body"]["model"] == "deepseek-chat"
    assert captured["body"]["tools"][0]["name"] == "zoom_region"
    assert captured["body"]["messages"][0]["content"][1]["source"]["type"] == "base64"
    assert turn.request_id == "req-anth-001"
    assert turn.stop_reason == "tool_use"
    assert turn.text == "放大查看尺寸区"
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0].id == "tu_1"
    assert turn.tool_calls[0].name == "zoom_region"
    assert turn.tool_calls[0].arguments["page"] == 1
    assert turn.usage["input_tokens"] == 1200
    assert turn.usage["output_tokens"] == 340


def test_deepseek_client_openai_vision_and_tools():
    from app.deepseek_client import DeepSeekClient, RuntimeModelConfig

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            headers={"x-request-id": "req-oai-002"},
            json={
                "id": "chatcmpl-01",
                "model": "deepseek-vl-reasoner",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "准备建模",
                            "reasoning_content": "先检查通孔直径",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "build_and_verify_cad",
                                        "arguments": json.dumps({"code": "PRODUCT='P1'"}),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 210},
            },
        )

    cfg = RuntimeModelConfig(
        protocol="openai",
        base_url="https://api.deepseek.com/v1",
        model_name="deepseek-reasoner",
        api_key="sk-secret-key-8888",
        enable_thinking=True,
        timeout_seconds=30,
    )
    client = DeepSeekClient(cfg, transport=httpx.MockTransport(handler))
    turn = client.create_turn(
        system="System prompt",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Build model"},
                    {"type": "image", "mime_type": "image/png", "data_b64": base64.b64encode(b"\x89PNG").decode()},
                ],
            }
        ],
        tools=[
            {
                "name": "build_and_verify_cad",
                "description": "Run CadQuery job",
                "input_schema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
            }
        ],
    )
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer sk-secret-key-8888"
    assert captured["body"]["messages"][0] == {"role": "system", "content": "System prompt"}
    assert captured["body"]["messages"][1]["content"][1]["type"] == "image_url"
    assert captured["body"]["tools"][0]["function"]["name"] == "build_and_verify_cad"
    assert turn.request_id == "req-oai-002"
    assert turn.stop_reason == "tool_use"
    assert turn.thinking == "先检查通孔直径"
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0].arguments == {"code": "PRODUCT='P1'"}
    assert turn.usage["input_tokens"] == 900
    assert turn.usage["output_tokens"] == 210


def test_deepseek_client_anthropic_sse_stream_and_transient_retry():
    from app.deepseek_client import DeepSeekClient, RuntimeModelConfig

    attempts = {"n": 0}
    sse_payload = (
        'event: message_start\n'
        'data: {"type":"message_start","message":{"id":"msg_sse_1","model":"deepseek-flash","usage":{"input_tokens":700}}}\n\n'
        'event: content_block_start\n'
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}\n\n'
        'event: content_block_delta\n'
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"plan CAD"}}\n\n'
        'event: content_block_stop\n'
        'data: {"type":"content_block_stop","index":0}\n\n'
        'event: content_block_start\n'
        'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"tu_sse","name":"build_and_verify_cad","input":{}}}\n\n'
        'event: content_block_delta\n'
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"code\\":\\"PRODUCT=\'S1\'\\"}"}}\n\n'
        'event: content_block_stop\n'
        'data: {"type":"content_block_stop","index":1}\n\n'
        'event: message_delta\n'
        'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":450}}\n\n'
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        body = json.loads(request.content.decode())
        assert body.get("stream") is True
        if attempts["n"] == 1:
            raise httpx.ConnectError("transient socket reset")
        return httpx.Response(200, headers={"content-type": "text/event-stream", "x-request-id": "req-sse-1"}, content=sse_payload)

    cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        model_name="deepseek-flash",
        api_key="sk-sse-test-1234",
        enable_thinking=True,
        timeout_seconds=30,
    )
    client = DeepSeekClient(cfg, transport=httpx.MockTransport(handler))
    turn = client.create_turn(
        system="CAD",
        messages=[{"role": "user", "content": "build"}],
        tools=[{"name": "build_and_verify_cad", "description": "build", "input_schema": {"type": "object"}}],
    )
    assert attempts["n"] == 2
    assert turn.thinking == "plan CAD"
    assert turn.stop_reason == "tool_use"
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0].id == "tu_sse"
    assert turn.tool_calls[0].arguments == {"code": "PRODUCT='S1'"}
    assert turn.usage["input_tokens"] == 700
    assert turn.usage["output_tokens"] == 450


def test_deepseek_client_openai_max_completion_tokens_and_sse_stream():
    from app.deepseek_client import DeepSeekClient, RuntimeModelConfig

    seen_bodies = []
    sse_payload = (
        'data: {"id":"chatcmpl-s1","model":"gpt-5","choices":[{"index":0,"delta":{"role":"assistant","content":"准备建模"}}]}\n\n'
        'data: {"id":"chatcmpl-s1","model":"gpt-5","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_9","type":"function","function":{"name":"build_and_verify_cad","arguments":"{\\"code\\":"}}]}}]}\n\n'
        'data: {"id":"chatcmpl-s1","model":"gpt-5","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"OK\\"}"}}]},"finish_reason":"tool_calls"}]}\n\n'
        'data: {"id":"chatcmpl-s1","model":"gpt-5","choices":[],"usage":{"prompt_tokens":600,"completion_tokens":180}}\n\n'
        'data: [DONE]\n\n'
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        seen_bodies.append(body)
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."}})
        return httpx.Response(200, headers={"content-type": "text/event-stream", "x-request-id": "req-oai-sse"}, content=sse_payload)

    cfg = RuntimeModelConfig(
        protocol="openai",
        base_url="https://api.openai.com/v1",
        model_name="custom-reasoning-v2",
        api_key="sk-oai-test-1234",
        enable_thinking=True,
        timeout_seconds=30,
    )
    client = DeepSeekClient(cfg, transport=httpx.MockTransport(handler))
    turn = client.create_turn(
        system="CAD",
        messages=[{"role": "user", "content": "build"}],
        tools=[{"name": "build_and_verify_cad", "description": "build", "input_schema": {"type": "object"}}],
        max_tokens=16384,
    )
    assert len(seen_bodies) == 2
    assert "max_completion_tokens" in seen_bodies[1]
    assert "max_tokens" not in seen_bodies[1]
    assert seen_bodies[1].get("stream_options") == {"include_usage": True}
    assert turn.stop_reason == "tool_use"
    assert turn.tool_calls[0].arguments == {"code": "OK"}
    assert turn.usage["input_tokens"] == 600
    assert turn.usage["output_tokens"] == 180


def test_deepseek_client_anthropic_thinking_400_fallback():
    from app.deepseek_client import DeepSeekClient, RuntimeModelConfig

    seen_bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        seen_bodies.append(body)
        if "thinking" in body:
            return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "thinking parameter is not supported for this model"}})
        return httpx.Response(200, json={"id": "msg_fb", "model": "claude-3-5-sonnet", "stop_reason": "end_turn", "content": [{"type": "text", "text": "OK"}], "usage": {"input_tokens": 10, "output_tokens": 5}})

    cfg = RuntimeModelConfig(
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        model_name="claude-3-5-sonnet",
        api_key="sk-ant-test-5678",
        enable_thinking=False,
        timeout_seconds=30,
    )
    client = DeepSeekClient(cfg, transport=httpx.MockTransport(handler))
    turn = client.create_turn(system="CAD", messages=[{"role": "user", "content": "hi"}], max_tokens=1024)
    assert len(seen_bodies) == 2
    assert "thinking" in seen_bodies[0]
    assert "thinking" not in seen_bodies[1]
    assert turn.text == "OK"


def test_model_family_detection_base_url_and_assert_cross_family():
    from app.model_family import (
        CANONICAL_FAMILIES,
        assert_cross_family,
        check_cross_family,
        detect_model_family,
        is_cross_family,
    )

    assert {"deepseek", "anthropic", "openai", "google", "qwen", "zhipu", "moonshot"}.issubset(CANONICAL_FAMILIES)

    # 1. Single-vendor base_url fallback only triggers when model_name & single-vendor provider_type miss
    assert detect_model_family("custom-alias-v1", "custom", "https://api.deepseek.com/v1") == "deepseek"
    assert detect_model_family("custom-alias-v1", "custom", "https://api.openai.com/v1") == "openai"
    assert detect_model_family("custom-alias-v1", "custom", "https://api.anthropic.com") == "anthropic"
    assert detect_model_family("custom-alias-v1", "custom", "https://generativelanguage.googleapis.com/v1beta") == "google"
    assert detect_model_family("custom-alias-v1", "custom", "https://dashscope.aliyuncs.com/compatible-mode/v1") == "qwen"

    # OpenRouter and custom relay base_url MUST NOT guess family by URL
    assert detect_model_family("my-private-model", "openrouter", "https://openrouter.ai/api/v1") == "unknown"
    assert detect_model_family("my-private-model", "custom", "https://cdn.shuaiapi.com/v1") == "unknown"
    # Model name still beats OpenRouter / custom relay
    assert detect_model_family("anthropic/claude-sonnet-4", "openrouter", "https://openrouter.ai/api/v1") == "anthropic"

    # 2. Same-family tiers / OpenRouter + direct same-family / unknown rejected
    ok_tier1, _ = check_cross_family("deepseek-flash", "deepseek-reasoner")
    assert ok_tier1 is False
    ok_tier2, _ = check_cross_family("gpt-4.1", "gpt-6.2-astra")
    assert ok_tier2 is False
    ok_or, _ = check_cross_family(
        "anthropic/claude-sonnet-4",
        "claude-opus-4",
        modeling_provider="openrouter",
        reviewer_provider="anthropic",
    )
    assert ok_or is False
    assert is_cross_family("my-private-model", "deepseek-flash", modeling_provider="custom") is False

    with pytest.raises(ValueError):
        assert_cross_family("gpt-4.1", "gpt-6.2-astra")

    # 3. Distinct families accepted and assert_cross_family returns normalized tuple
    assert assert_cross_family("gpt-6.2-astra", "deepseek-flash") == ("openai", "deepseek")
    assert assert_cross_family("claude-sonnet-4", "gemini-2.5-pro") == ("anthropic", "google")

    # 4. eval.model_family thin re-export preserves identical callables when eval/ is present on ROOT
    root_dir = Path(__file__).resolve().parents[2]
    if (root_dir / "eval" / "model_family.py").is_file():
        if str(root_dir) not in sys.path:
            sys.path.insert(0, str(root_dir))
        import eval.model_family as eval_mf
        import app.model_family as app_mf

        assert eval_mf.detect_model_family is app_mf.detect_model_family
        assert eval_mf.check_cross_family is app_mf.check_cross_family
        assert eval_mf.assert_cross_family is app_mf.assert_cross_family


def test_resolve_reviewer_config_never_falls_back_to_env(monkeypatch):
    from sqlalchemy import create_engine, text
    from app.model_config import resolve_reviewer_config

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-should-not-leak-to-reviewer")
    mem = create_engine("sqlite:///:memory:")
    with mem.begin() as conn:
        conn.execute(text("CREATE TABLE project (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO project (id) VALUES (1)"))
        conn.execute(
            text(
                """CREATE TABLE project_model_profile (
                    id INTEGER PRIMARY KEY,
                    project_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    provider_type TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    api_key_ciphertext BLOB,
                    enable_thinking BOOLEAN NOT NULL DEFAULT 1,
                    max_steps INTEGER NOT NULL DEFAULT 10,
                    timeout_seconds INTEGER NOT NULL DEFAULT 180,
                    is_default BOOLEAN NOT NULL DEFAULT 0,
                    is_default_reviewer BOOLEAN NOT NULL DEFAULT 0,
                    enabled BOOLEAN NOT NULL DEFAULT 1
                )"""
            )
        )
        assert resolve_reviewer_config(conn, 1) is None
        conn.execute(
            text(
                """INSERT INTO project_model_profile
                   (id, project_id, name, provider_type, protocol, base_url, model_name, api_key_ciphertext, is_default_reviewer, enabled)
                   VALUES (7, 1, 'NoKeyRev', 'openai', 'openai', 'https://api.openai.com/v1', 'gpt-6.2-sol', NULL, 1, 1)"""
            )
        )
        assert resolve_reviewer_config(conn, 1) is None
        assert resolve_reviewer_config(conn, 1, reviewer_profile_id=7) is None


