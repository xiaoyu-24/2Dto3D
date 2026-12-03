"""Blind cross-check script for eval/cases/*.json using a cross-family reviewer model.

Usage:
    python eval/crosscheck.py --reviewer-protocol anthropic --reviewer-base-url https://api.deepseek.com/anthropic \\
        --reviewer-model deepseek-flash --reviewer-provider deepseek --modeling-model gpt-6.2-astra
"""
import argparse
import base64
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import fitz
from PIL import Image, ImageDraw, ImageOps

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.deepseek_client import DeepSeekAPIError, DeepSeekClient, RuntimeModelConfig  # noqa: E402
from eval.model_family import check_cross_family, detect_model_family  # noqa: E402

PAGE_RE = re.compile(r"第\s*(\d+)\s*页")
BBOX_RE = re.compile(r"\[\s*([0-9]*\.?[0-9]+)\s*,\s*([0-9]*\.?[0-9]+)\s*,\s*([0-9]*\.?[0-9]+)\s*,\s*([0-9]*\.?[0-9]+)\s*\]")
PAREN_RE = re.compile(r"([（(])([^（）()]*?)([）)])")

MAX_OVERVIEW_EDGE = 1600
MAX_ZOOM_EDGE = 1400

SYSTEM_PROMPT = """你是一位严谨的机械工程图纸独立评审专家。
你的任务是对机械图纸执行严格**盲读**核对：只根据提供的原图整页图像、局部放大区域（红框标记目标区域）和几何检查目标，独立从图纸读取真实数值、实体数量、存在性或料号。

重要原则：
1. 只能依据图像中实际看到的尺寸标注、表格、视图与技术要求作答；若图纸局部放大仍无法辨认或信息不足，请明确返回 status="uncertain"。
2. 若图纸存在自相矛盾（如文字说明与图面视图尺寸明显冲突），请在 note 中说明并按你独立判断最可靠的图面事实输出，或返回 uncertain。
3. 严禁猜测或编造数字；必须严格返回单个合法 JSON 对象，不要输出多余说明。"""


def _load_dotenv() -> dict[str, str]:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_where_regions(where_text: str) -> list[tuple[int, tuple[float, float, float, float]]]:
    """Extract ordered (page, (x0, y0, x1, y1)) pairs from a draft `where` string."""
    if not where_text:
        return []
    tokens: list[tuple[int, str, Any]] = []
    for m in PAGE_RE.finditer(where_text):
        tokens.append((m.start(), "page", max(1, int(m.group(1)))))
    for m in BBOX_RE.finditer(where_text):
        coords = tuple(max(0.0, min(1.0, float(m.group(i)))) for i in range(1, 5))
        x0, y0, x1, y1 = coords
        if x1 > x0 and y1 > y0:
            tokens.append((m.start(), "bbox", (x0, y0, x1, y1)))
    tokens.sort(key=lambda entry: entry[0])

    current_page = 1
    regions: list[tuple[int, tuple[float, float, float, float]]] = []
    for _, kind, val in tokens:
        if kind == "page":
            current_page = val
        else:
            regions.append((current_page, val))
    return regions


def _strip_part_tokens(text: str, case: dict) -> str:
    cleaned = text
    for raw in [*(case.get("part_numbers") or []), case.get("hint")]:
        token = str(raw or "").strip()
        if len(token) >= 2:
            cleaned = re.sub(re.escape(token), "", cleaned, flags=re.IGNORECASE)
    return cleaned


def _clean_parenthetical(match: re.Match[str]) -> str:
    open_ch, inner, close_ch = match.group(1), match.group(2), match.group(3)
    parts = [seg.strip() for seg in re.split(r"[，,;；、]", inner) if seg.strip()]
    kept: list[str] = []
    for seg in parts:
        if re.search(r"(\d|±|\+|=|×|mm|MM|OD|ID|公差|放宽|取值|矛盾|写成)", seg):
            continue
        kept.append(seg)
    if not kept:
        return ""
    return f"{open_ch}{'，'.join(kept)}{close_ch}"


def sanitize_item_description(item: dict, case: dict) -> str:
    """Strip expected values, tolerances, equations, part numbers, and source tags from item description."""
    raw = str(item.get("desc") or item.get("id") or "")
    # Everything after the first Chinese full stop is usually draft rationale / drawing_error explanation.
    text = raw.split("。", 1)[0]
    text = _strip_part_tokens(text, case)

    for tag in ("drawing_error", "图纸有误", "图纸未示", "omitted", "drawing"):
        text = re.sub(re.escape(tag), "", text, flags=re.IGNORECASE)

    # Remove equation suffixes like ": A + B = 10.87" or "= 39.14"
    text = re.sub(r"[：:]\s*[^：:]*[=+±×][^：:]*$", "", text)
    text = re.sub(r"=\s*[^，,）)]+", "", text)

    # Clean numeric/formula clauses inside parentheses while keeping pure geometric hints
    for _ in range(2):
        text = PAREN_RE.sub(_clean_parenthetical, text)

    # Strip tolerance blocks and dimension prefixes + values
    text = re.sub(r"[±]\s*\d+(?:\.\d+)?(?:\s*(?:mm|MM))?", "", text)
    text = re.sub(r"[+\-−]\s*\d+(?:\.\d+)?(?:\s*/\s*[+\-−]?\d+(?:\.\d+)?)?", "", text)
    text = re.sub(
        r"(?:OD|ID|Pitch|pitch|REF|ref|φ|Φ|Ø|ø|□|\*)+\s*[:=]?\s*\d+(?:\.\d+)?(?:\s*[xX×*]\s*\d+(?:\.\d+)?)*(?:\s*(?:mm|MM|cm|m|PCS|pcs))?",
        "",
        text,
    )
    # Strip standalone numeric quantities (preserve alphanumeric identifiers like P1, C13, UL2464, USB3.0)
    text = re.sub(
        r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?:\s*[–—\-~×xX*+]\s*\d+(?:\.\d+)?)*(?:\s*(?:mm|MM|cm|m|PCS|pcs|位|针|芯|段|个|根|件|排))?",
        "",
        text,
    )

    val = item.get("value")
    if val is not None:
        variants = {str(val)}
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            variants.add(f"{val:g}")
            variants.add(f"{float(val):.1f}")
            variants.add(f"{float(val):.2f}")
            if float(val).is_integer():
                variants.add(str(int(val)))
        for v in sorted(variants, key=len, reverse=True):
            if len(v) >= 2 or "." in v:
                text = text.replace(v, "")

    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"[：:=，,、/]+$", "", text).strip()
    text = re.sub(r"\s*共\s*$", "", text).strip()
    if len(text) < 2:
        return str(item.get("id") or "target").replace("_", " ")
    return text


def build_item_blind_prompt(
    case: dict,
    item: dict,
    regions: list[tuple[int, tuple[float, float, float, float]]],
) -> str:
    """Construct a zero-leak blind prompt for a single check item."""
    target = sanitize_item_description(item, case)
    kind = item["kind"]
    loc_lines = [
        f"- 局部放大图 {idx}：位于第 {page} 页（图中红框标出目标关注区）"
        for idx, (page, _) in enumerate(regions[:3], start=1)
    ]
    loc_block = "\n".join(loc_lines) if loc_lines else "- 请查看提供的整页图纸"

    if kind in ("extent", "pitch"):
        expected_fmt = (
            '请从图中独立读取该目标尺寸数值（单位 mm）。返回 JSON：\n'
            '{"status": "ok" 或 "uncertain", "value": <浮点数或null>, "unit": "mm", '
            '"evidence_page": <页码整数>, "evidence_bbox": [x0, y0, x1, y1 归一化0到1小数], "note": "<简短依据说明>"}'
        )
    elif kind == "count":
        expected_fmt = (
            '请从图中独立数出或核实该目标的实体/件数（整数）。返回 JSON：\n'
            '{"status": "ok" 或 "uncertain", "value": <整数或null>, '
            '"evidence_page": <页码整数>, "evidence_bbox": [x0, y0, x1, y1 归一化0到1小数], "note": "<简短依据说明>"}'
        )
    elif kind == "exists":
        expected_fmt = (
            '请从图中独立确认该结构/零件在目标产品中是否存在。返回 JSON：\n'
            '{"status": "ok" 或 "uncertain", "present": <true 或 false 或 null>, '
            '"evidence_page": <页码整数>, "evidence_bbox": [x0, y0, x1, y1 归一化0到1小数], "note": "<简短依据说明>"}'
        )
    elif kind == "touch":
        expected_fmt = (
            '请结合图纸视图、接线表或技术要求，独立判断产品中该对导电/接触件是否必须导通或贴合连接。返回 JSON：\n'
            '{"status": "ok" 或 "uncertain", "present": <true 或 false 或 null>, '
            '"evidence_page": <页码整数>, "evidence_bbox": [x0, y0, x1, y1 归一化0到1小数], "note": "<简短依据说明>"}'
        )
    else:
        expected_fmt = '{"status": "uncertain", "note": "manual item"}'

    return (
        f"核对任务（盲读）：\n"
        f"- 检查项 ID：{item['id']}\n"
        f"- 检查类型：{kind}\n"
        f"- 几何查询目标：{target}\n"
        f"- 关注区域：\n{loc_block}\n\n"
        f"{expected_fmt}"
    )


def build_part_number_blind_prompt(case: dict, pages: list[int]) -> str:
    """Construct a zero-leak blind prompt for part_numbers without ever passing case['part_numbers']."""
    hint = str(case.get("hint") or "").strip()
    hint_line = (
        f"- 目标系列规格提示（由测试任务指定具体变型，请结合图纸订购规则/规格表验证其是否为合法完整料号）：{hint}\n"
        if hint
        else "- 本图为单一产品图纸，请直接从标题栏读取成品料号（PART NO / P/N，不含品类前缀或零件号）。\n"
    )
    page_text = "、".join(f"第 {p} 页" for p in pages)
    return (
        f"核对任务（料号盲读）：\n"
        f"- 浏览页面：{page_text}（附标题栏/规格区放大图）\n"
        f"{hint_line}"
        f"请独立给出该产品适用的完整成品料号字符串。若无法确认或提示规格不合法，请返回 uncertain。\n"
        f'返回 JSON：{{"status": "ok" 或 "uncertain", "part_number": "<料号字符串或null>", '
        f'"evidence_page": <页码整数>, "evidence_bbox": [x0, y0, x1, y1], "note": "<简短依据说明>"}}'
    )


def _normalize_pn(value: Any) -> str:
    return "".join(str(value or "").split()).upper()


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return num


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if re.fullmatch(r"-?\d+", s):
            return int(s)
        f = _as_float(s)
        if f is not None and f.is_integer():
            return int(f)
    return None


def _as_bool(data: dict) -> bool | None:
    for key in ("present", "connected", "value"):
        if key in data and isinstance(data[key], bool):
            return data[key]
    return None


def adjudicate_item(
    item: dict,
    response_data: dict,
    *,
    reviewer_model: str,
    reviewer_family: str,
    reviewed_at: str,
) -> dict:
    """Compare a single blind reviewer reading against the draft item without voting."""
    kind = item["kind"]
    base = {
        "model": reviewer_model,
        "model_family": reviewer_family,
        "reviewed_at": reviewed_at,
    }
    if kind == "manual":
        return {"status": "manual_skip", **base, "note": ""}

    if not isinstance(response_data, dict):
        return {"status": "disputed", **base, "read_value": None, "note": "评审输出解析失败"}

    ev_page = response_data.get("evidence_page")
    ev_bbox = response_data.get("evidence_bbox")
    note = str(response_data.get("note") or "")

    def result(status: str, read_val: Any, extra_note: str = "") -> dict:
        out = {
            "status": status,
            **base,
            "read_value": read_val,
            "unit": response_data.get("unit") or ("mm" if kind in ("extent", "pitch") else None),
            "evidence_page": ev_page,
            "evidence_bbox": ev_bbox,
            "note": extra_note or note,
        }
        return {k: v for k, v in out.items() if v is not None or k in ("read_value", "note")}

    if response_data.get("status") != "ok":
        return result("disputed", response_data.get("value"), note or "评审模型无法确认")

    if kind in ("extent", "pitch"):
        read_num = _as_float(response_data.get("value"))
        if read_num is None:
            return result("disputed", None, note or "未返回有效数值")
        ok = abs(read_num - float(item["value"])) <= float(item["tol"])
        return result("consistent" if ok else "disputed", read_num)

    if kind == "count":
        read_int = _as_int(response_data.get("value"))
        if read_int is None:
            return result("disputed", response_data.get("value"), note or "未返回有效整数计数")
        ok = read_int == int(item["value"])
        return result("consistent" if ok else "disputed", read_int)

    if kind in ("exists", "touch"):
        present = _as_bool(response_data)
        if present is None:
            return result("disputed", None, note or "未返回布尔判定")
        return result("consistent" if present else "disputed", present)

    return result("disputed", None, f"不支持的检查类型: {kind}")


def adjudicate_part_number(
    case: dict,
    response_data: dict,
    *,
    reviewer_model: str,
    reviewer_family: str,
    reviewed_at: str,
) -> dict:
    """Compare blind part-number reading against normalized case['part_numbers']."""
    base = {
        "model": reviewer_model,
        "model_family": reviewer_family,
        "reviewed_at": reviewed_at,
    }
    if not isinstance(response_data, dict) or response_data.get("status") != "ok":
        return {
            "status": "disputed",
            **base,
            "read_value": response_data.get("part_number") if isinstance(response_data, dict) else None,
            "note": (response_data.get("note") if isinstance(response_data, dict) else None) or "评审模型无法确认料号",
        }
    read_pn = response_data.get("part_number") or response_data.get("value")
    accepted = {_normalize_pn(p) for p in case.get("part_numbers") or []}
    ok = bool(read_pn) and _normalize_pn(read_pn) in accepted
    return {
        "status": "consistent" if ok else "disputed",
        **base,
        "read_value": str(read_pn or "").strip() or None,
        "note": str(response_data.get("note") or ""),
    }


def _encode_image_b64(img: Image.Image, *, fmt: str = "JPEG", max_edge: int = MAX_OVERVIEW_EDGE) -> tuple[str, str]:
    rgb = ImageOps.exif_transpose(img).convert("RGB")
    longest = max(rgb.size)
    if longest > max_edge:
        scale = max_edge / longest
        rgb = rgb.resize((max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    if fmt == "PNG":
        rgb.save(buf, format="PNG", optimize=True)
        mime = "image/png"
    else:
        rgb.save(buf, format="JPEG", quality=90, subsampling=0, optimize=True)
        mime = "image/jpeg"
    return mime, base64.b64encode(buf.getvalue()).decode("ascii")


class DrawingRenderer:
    """Render full pages and padded+highlighted high-DPI crops using PyMuPDF/Pillow."""

    def __init__(self, drawing_path: Path):
        self.path = drawing_path
        self.is_pdf = drawing_path.suffix.lower() == ".pdf"
        self._doc = fitz.open(str(drawing_path)) if self.is_pdf else None
        self._image = Image.open(drawing_path).convert("RGB") if not self.is_pdf else None
        self._page_cache: dict[int, tuple[str, str]] = {}

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
        if self._image is not None:
            self._image.close()

    @property
    def page_count(self) -> int:
        return len(self._doc) if self._doc is not None else 1

    def render_page(self, page_no: int) -> tuple[str, str]:
        p = max(1, min(self.page_count, page_no))
        if p in self._page_cache:
            return self._page_cache[p]
        if self._doc is not None:
            page = self._doc[p - 1]
            pix = page.get_pixmap(dpi=160)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            encoded = _encode_image_b64(img, fmt="JPEG", max_edge=MAX_OVERVIEW_EDGE)
        else:
            encoded = _encode_image_b64(self._image, fmt="JPEG", max_edge=MAX_OVERVIEW_EDGE)
        self._page_cache[p] = encoded
        return encoded

    def render_crop(self, page_no: int, bbox: tuple[float, float, float, float]) -> tuple[str, str]:
        p = max(1, min(self.page_count, page_no))
        x0, y0, x1, y1 = bbox
        bw, bh = x1 - x0, y1 - y0
        # Pad tightly for wide table rows, slightly wider for small point dimensions
        pad_x = max(0.025, (0.14 - bw) / 2.0) if bw < 0.14 else 0.02
        pad_y = 0.014 if (bh < 0.04 and bw > 0.12) else (max(0.025, (0.08 - bh) / 2.0) if bh < 0.08 else 0.02)
        cx0 = max(0.0, x0 - pad_x)
        cy0 = max(0.0, y0 - pad_y)
        cx1 = min(1.0, x1 + pad_x)
        cy1 = min(1.0, y1 + pad_y)

        if self._doc is not None:
            page = self._doc[p - 1]
            pw, ph = page.rect.width, page.rect.height
            clip = fitz.Rect(cx0 * pw, cy0 * ph, cx1 * pw, cy1 * ph)
            pix = page.get_pixmap(dpi=420, clip=clip)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            iw, ih = self._image.size
            crop = self._image.crop((int(cx0 * iw), int(cy0 * ih), max(1, int(cx1 * iw)), max(1, int(cy1 * ih))))
            img = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)

        # Draw crisp target outline on the exact `where` box so table rows / nearby dims are unambiguous
        cw, ch = max(1e-6, cx1 - cx0), max(1e-6, cy1 - cy0)
        rx0 = max(0, int(((x0 - cx0) / cw) * img.width))
        ry0 = max(0, int(((y0 - cy0) / ch) * img.height))
        rx1 = min(img.width - 1, max(rx0 + 2, int(((x1 - cx0) / cw) * img.width)))
        ry1 = min(img.height - 1, max(ry0 + 2, int(((y1 - cy0) / ch) * img.height)))
        draw = ImageDraw.Draw(img)
        draw.rectangle((rx0, ry0, rx1, ry1), outline=(220, 38, 38), width=max(2, min(img.width, img.height) // 250))
        return _encode_image_b64(img, fmt="PNG", max_edge=MAX_ZOOM_EDGE)


def _extract_json_obj(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _call_reviewer_once(
    client: DeepSeekClient,
    prompt: str,
    images: list[tuple[str, tuple[str, str]]],
    *,
    max_tokens: int = 1024,
) -> tuple[dict[str, Any] | None, dict[str, int], int, str]:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for label, (mime, data_b64) in images:
        content.append({"type": "text", "text": f"[{label}]"})
        content.append({"type": "image", "mime_type": mime, "data_b64": data_b64})

    last_exc: Exception | None = None
    for attempt in range(3):
        if attempt > 0:
            time.sleep(2.0 * attempt)
        try:
            turn = client.create_turn(
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": content}],
                tools=None,
                max_tokens=max_tokens,
            )
            parsed = _extract_json_obj(turn.text)
            return parsed, turn.usage, turn.elapsed_ms, turn.text[:240]
        except (DeepSeekAPIError, ValueError) as exc:
            last_exc = exc
            if "ConnectTimeout" in str(exc) or "Timeout" in str(exc):
                continue
            break
    return None, {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}, 0, f"API失败: {last_exc}"


def crosscheck_case(
    case: dict,
    client: DeepSeekClient,
    drawing_path: Path,
    *,
    reviewer_family: str,
    reviewed_at: str,
    reviewer_model_label: str | None = None,
    retry_api_errors_only: bool = False,
) -> tuple[dict, dict]:
    """Perform blind cross-check on one case (mutates a copy of case and returns (updated_case, stats))."""
    updated = json.loads(json.dumps(case, ensure_ascii=False))
    reviewer_name = reviewer_model_label or client.config.model_name
    renderer = DrawingRenderer(drawing_path)
    usage_total = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
    elapsed_total_ms = 0
    calls = 0

    try:
        # 1. Part-number blind review
        item_pages = sorted({p for it in updated["items"] for p, _ in parse_where_regions(it.get("where", ""))})
        existing_pn_rev = updated.get("part_number_review") or {}
        need_pn = (not retry_api_errors_only) or str(existing_pn_rev.get("note", "")).startswith("API失败:")
        if need_pn:
            pn_pages = [1] if renderer.page_count == 1 else sorted({1, *(item_pages[:2])})[:3]
            pn_images: list[tuple[str, tuple[str, str]]] = [
                (f"第 {p} 页整页图", renderer.render_page(p)) for p in pn_pages
            ]
            main_p = item_pages[0] if item_pages else 1
            pn_images.append((f"第 {main_p} 页标题栏与规格区放大", renderer.render_crop(main_p, (0.45, 0.52, 0.99, 0.99))))
            if main_p != 1:
                pn_images.append(("第 1 页标题栏区域放大", renderer.render_crop(1, (0.40, 0.35, 0.99, 0.99))))

            pn_prompt = build_part_number_blind_prompt(updated, pn_pages)
            pn_raw, pn_usage, pn_ms, pn_snippet = _call_reviewer_once(client, pn_prompt, pn_images)
            calls += 1
            elapsed_total_ms += pn_ms
            for k in usage_total:
                usage_total[k] += int(pn_usage.get(k) or 0)
            updated["part_number_review"] = adjudicate_part_number(
                updated,
                pn_raw if pn_raw is not None else {"status": "uncertain", "note": pn_snippet},
                reviewer_model=reviewer_name,
                reviewer_family=reviewer_family,
                reviewed_at=reviewed_at,
            )

        # 2. Item-level blind review (no voting; manual -> manual_skip)
        consistent_cnt = 0
        disputed_cnt = 0
        manual_cnt = 0
        disputed_rows: list[dict[str, Any]] = []

        for item in updated["items"]:
            if item["kind"] == "manual":
                if not retry_api_errors_only or not item.get("review"):
                    item["review"] = adjudicate_item(
                        item, {}, reviewer_model=reviewer_name, reviewer_family=reviewer_family, reviewed_at=reviewed_at
                    )
                manual_cnt += 1
                continue

            existing_rev = item.get("review") or {}
            need_item = (not retry_api_errors_only) or str(existing_rev.get("note", "")).startswith("API失败:")
            if need_item:
                regions = parse_where_regions(item.get("where", ""))
                pages = list(dict.fromkeys(p for p, _ in regions))[:3] or [1]
                images: list[tuple[str, tuple[str, str]]] = [
                    (f"第 {p} 页整页图", renderer.render_page(p)) for p in pages
                ]
                for idx, (p, bbox) in enumerate(regions[:3], start=1):
                    images.append((f"局部放大 {idx}（第 {p} 页）", renderer.render_crop(p, bbox)))

                prompt = build_item_blind_prompt(updated, item, regions)
                raw_data, u, ms, snippet = _call_reviewer_once(client, prompt, images)
                calls += 1
                elapsed_total_ms += ms
                for k in usage_total:
                    usage_total[k] += int(u.get(k) or 0)
                review = adjudicate_item(
                    item,
                    raw_data if raw_data is not None else {"status": "uncertain", "note": snippet},
                    reviewer_model=reviewer_name,
                    reviewer_family=reviewer_family,
                    reviewed_at=reviewed_at,
                )
                item["review"] = review
            else:
                review = existing_rev

            if review["status"] == "consistent":
                consistent_cnt += 1
            else:
                disputed_cnt += 1
                disputed_rows.append({
                    "case": updated["id"],
                    "item": item["id"],
                    "kind": item["kind"],
                    "source": item["source"],
                    "draft_value": item.get("value"),
                    "tol": item.get("tol"),
                    "read_value": review.get("read_value"),
                    "evidence_page": review.get("evidence_page"),
                    "evidence_bbox": review.get("evidence_bbox"),
                    "note": review.get("note", ""),
                })

        updated["verified_by"] = f"ai-crosscheck:{reviewer_name}@{reviewed_at}"
        updated.setdefault("draft_model", None)
    finally:
        renderer.close()

    stats = {
        "case": updated["id"],
        "part_number_status": updated["part_number_review"]["status"],
        "part_number_read": updated["part_number_review"].get("read_value"),
        "part_number_expected": updated.get("part_numbers"),
        "consistent": consistent_cnt,
        "disputed": disputed_cnt,
        "manual_skip": manual_cnt,
        "calls": calls,
        "elapsed_ms": elapsed_total_ms,
        "usage": usage_total,
        "disputed_rows": disputed_rows,
    }
    return updated, stats


def _resolve_api_key(args: argparse.Namespace, env_file: dict[str, str]) -> str:
    if args.reviewer_api_key_env:
        val = (os.environ.get(args.reviewer_api_key_env) or env_file.get(args.reviewer_api_key_env) or "").strip()
        if val:
            return val
    for name in ("REVIEWER_API_KEY", "DEEPSEEK_API_KEY"):
        val = (os.environ.get(name) or env_file.get(name) or "").strip()
        if val:
            return val
    raise SystemExit("未找到评审模型 API Key（请通过环境变量 REVIEWER_API_KEY 或 --reviewer-api-key-env 提供）")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render_crosscheck_report(summary: dict, case_stats: list[dict], out_dir: Path) -> str:
    lines = [
        "# 测试集盲读交叉核对报告（AI 交叉核对基线）",
        "",
        f"- 核对日期：{summary['reviewed_at']}",
        f"- 评审模型：`{summary['reviewer_model']}`（家族：`{summary['reviewer_family']}`，协议：`{summary['reviewer_protocol']}`）",
        f"- 对照建模模型：`{summary['modeling_model'] or '未指定'}`（家族：`{summary['modeling_family']}`）",
        f"- 用例数：{summary['cases']} 份",
        f"- 料号双读一致：{summary['part_number_consistent']}/{summary['cases']}，存疑：{summary['part_number_disputed']}",
        f"- 自动检查项双读一致：{summary['consistent']}/{summary['consistent'] + summary['disputed']}（存疑 {summary['disputed']}，人工项跳过 {summary['manual_skip']}）",
        f"- API 调用次数：{summary['calls']} 次，模型耗时：{summary['elapsed_ms'] / 1000:.1f} 秒",
        f"- Token 消耗：输入 {summary['usage']['input_tokens']:,}，输出 {summary['usage']['output_tokens']:,}，缓存命中 {summary['usage']['cache_read_input_tokens']:,}",
        "",
        "## 逐用例核对统计",
        "",
        "| 用例 | 料号核对 | 读出料号 | 一致项 | 存疑项 | 人工跳过 | 输入 Token | 输出 Token |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for st in case_stats:
        u = st["usage"]
        lines.append(
            f"| {st['case']} | {st['part_number_status']} | {st['part_number_read'] or '–'} "
            f"| {st['consistent']} | {st['disputed']} | {st['manual_skip']} "
            f"| {u['input_tokens']:,} | {u['output_tokens']:,} |"
        )
    disputed = [row for st in case_stats for row in st["disputed_rows"]]
    if disputed:
        lines += [
            "",
            "## 存疑项明细（不计入通过率分母）",
            "",
            "| 用例 | 检查项 | 类型 | 出处 | 草稿值 | 评审读数 | 依据页/区域 | 备注 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for row in disputed:
            draft = "" if row["draft_value"] is None else f"{row['draft_value']}" + (f" ±{row['tol']}" if row["tol"] is not None else "")
            ev = f"p{row['evidence_page']} {row['evidence_bbox']}" if row["evidence_page"] or row["evidence_bbox"] else "–"
            lines.append(
                f"| {row['case']} | {row['item']} | {row['kind']} | {row['source']} "
                f"| {draft} | {row['read_value']} | {ev} | {row['note']} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    env_file = _load_dotenv()
    parser = argparse.ArgumentParser(description="使用不同源评审模型对 eval/cases/*.json 执行盲读交叉核对")
    parser.add_argument("--cases", type=Path, default=ROOT / "eval" / "cases")
    parser.add_argument("--drawings", type=Path, default=ROOT / "eval" / "drawings")
    parser.add_argument("--out", type=Path, help="报告输出目录，默认 output/eval/<ts>-crosscheck")
    parser.add_argument("--reviewer-protocol", choices=("anthropic", "openai"), default=env_file.get("DEEPSEEK_PROTOCOL", "anthropic"))
    parser.add_argument("--reviewer-base-url", default=env_file.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/anthropic"))
    parser.add_argument("--reviewer-model", default=env_file.get("DEEPSEEK_MODEL", "deepseek-flash"))
    parser.add_argument("--reviewer-provider", default="custom")
    parser.add_argument("--reviewer-api-key-env", default="REVIEWER_API_KEY")
    parser.add_argument("--modeling-model", required=True, help="本次对照的建模模型名，用于强制不同源校验")
    parser.add_argument("--modeling-provider", default="custom")
    parser.add_argument("--only", nargs="*", help="仅核对指定用例 id（调试用）")
    parser.add_argument("--retry-api-errors", action="store_true", help="仅补跑之前因网络/API失败未获得模型读数的项（不对已有读数二次投票）")
    parser.add_argument("--dry-run", action="store_true", help="不回写 eval/cases/*.json，仅输出报告")
    args = parser.parse_args()

    ok, reason = check_cross_family(
        args.modeling_model,
        args.reviewer_model,
        modeling_provider=args.modeling_provider,
        reviewer_provider=args.reviewer_provider,
    )
    if not ok:
        sys.exit(f"拒绝执行交叉核对：{reason}")

    api_key = _resolve_api_key(args, env_file)
    reviewer_family = detect_model_family(args.reviewer_model, args.reviewer_provider)
    modeling_family = detect_model_family(args.modeling_model, args.modeling_provider)
    reviewed_at = dt.date.today().isoformat()

    out_dir = args.out or (ROOT / "output" / "eval" / f"{time.strftime('%Y%m%d-%H%M%S')}-crosscheck")
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = RuntimeModelConfig(
        protocol=args.reviewer_protocol,
        base_url=args.reviewer_base_url,
        model_name=args.reviewer_model,
        api_key=api_key,
        enable_thinking=False,
        timeout_seconds=120,
        provider_type=args.reviewer_provider,
        provider_name=f"crosscheck-{args.reviewer_model}",
    )
    client = DeepSeekClient(cfg)

    case_paths = sorted(args.cases.glob("*.json"))
    if args.only:
        allowed = set(args.only)
        case_paths = [p for p in case_paths if p.stem in allowed]
    if not case_paths:
        sys.exit("未找到待核对的用例 JSON 文件")

    all_stats: list[dict] = []
    manifest: list[dict] = []
    total_usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
    total_elapsed = 0
    total_calls = 0

    for path in case_paths:
        case = json.loads(path.read_text(encoding="utf-8"))
        drawing = next(args.drawings.glob(f"{case['drawing_sha256']}.*"))
        print(f"核对 {case['id']} ({drawing.name}) ...", flush=True)
        updated, stats = crosscheck_case(
            case,
            client,
            drawing,
            reviewer_family=reviewer_family,
            reviewed_at=reviewed_at,
            reviewer_model_label=args.reviewer_model,
            retry_api_errors_only=args.retry_api_errors,
        )
        if not args.dry_run:
            path.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        else:
            (out_dir / "cases").mkdir(parents=True, exist_ok=True)
            (out_dir / "cases" / path.name).write_text(
                json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        all_stats.append(stats)
        manifest.append({
            "id": updated["id"],
            "drawing_sha256": updated["drawing_sha256"],
            "case_sha256": _sha256_file(path) if not args.dry_run else hashlib.sha256(json.dumps(updated, ensure_ascii=False).encode("utf-8")).hexdigest(),
            "verified_by": updated["verified_by"],
        })
        total_calls += stats["calls"]
        total_elapsed += stats["elapsed_ms"]
        for k in total_usage:
            total_usage[k] += stats["usage"][k]
        print(
            f"  -> 料号={stats['part_number_status']} ({stats['part_number_read']}), "
            f"一致={stats['consistent']}, 存疑={stats['disputed']}, 人工={stats['manual_skip']}",
            flush=True,
        )

    summary = {
        "reviewed_at": reviewed_at,
        "reviewer_model": args.reviewer_model,
        "reviewer_family": reviewer_family,
        "reviewer_protocol": args.reviewer_protocol,
        "modeling_model": args.modeling_model,
        "modeling_family": modeling_family,
        "cases": len(all_stats),
        "part_number_consistent": sum(st["part_number_status"] == "consistent" for st in all_stats),
        "part_number_disputed": sum(st["part_number_status"] == "disputed" for st in all_stats),
        "consistent": sum(st["consistent"] for st in all_stats),
        "disputed": sum(st["disputed"] for st in all_stats),
        "manual_skip": sum(st["manual_skip"] for st in all_stats),
        "calls": total_calls,
        "elapsed_ms": total_elapsed,
        "usage": total_usage,
    }
    (out_dir / "crosscheck_results.json").write_text(
        json.dumps({"summary": summary, "cases": all_stats, "manifest": manifest}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    report_path = out_dir / "crosscheck_report.md"
    report_path.write_text(render_crosscheck_report(summary, all_stats, out_dir), encoding="utf-8")
    print(report_path)


if __name__ == "__main__":
    main()
