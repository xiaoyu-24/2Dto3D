"""Blind cross-family reviewer verification with zero-leak prompt sanitization."""

from __future__ import annotations

from dataclasses import replace
import json
import math
import re
from typing import Any
import unicodedata

from app.deepseek_client import DeepSeekAPIError, DeepSeekClient, RuntimeModelConfig
from app.drawing_input import PreparedDrawing, encode_vision_image
from app.model_family import detect_model_family

PAREN_RE = re.compile(r"([（(])([^（）()]*?)([）)])")
TOL_EXPR_RE = re.compile(r"(?:±|\+/-|\+\s*\d+(?:\.\d+)?\s*/\s*-\s*\d+(?:\.\d+)?)\s*\d*(?:\.\d+)?\s*(?:mm|MM|cm|m|°)?")
NUMBER_UNIT_RE = re.compile(r"(?<![A-Za-z0-9._-])\d+(?:\.\d+)?\s*(?:mm|MM|cm|m|PCS|pcs|PIN|pin|芯|针|根)?(?![A-Za-z0-9._-])")
PROVENANCE_RE = re.compile(r"\b(?:user_confirmed|user_supplied|drawing|external|inferred)\b", re.IGNORECASE)

REVIEWER_SYSTEM_PROMPT = """你是一位独立的机械图纸盲读评审专家。
请**只根据**附图（整页图纸与标红框的局部放大图 `review-crop-*`）中可见的真实图面标注，独立读取料号与关键几何指标，严禁猜测或编造。
若局部放大图依然模糊、被遮挡或存在矛盾，请把该项 `status` 设为 `"uncertain"` 并在 `note` 说明原因。
必须只输出一个合法 JSON 对象，格式严格如下：
{
  "part_number": {"status": "ok|uncertain", "value": "字符串或null", "page": 1, "note": "简短说明"},
  "items": [
    {"id": "D1", "status": "ok|uncertain", "value": 数值或null, "present": true/false/null, "page": 1, "note": "简短说明"}
  ]
}"""


def select_key_review_items(reading_spec: dict[str, Any], *, max_items: int = 8) -> dict[str, Any]:
    """Select part_number + up to `max_items` high-value verifiable dimensions for blind review."""
    pn = reading_spec.get("part_number") or {}
    include_pn = bool(str(pn.get("value") or "").strip()) and pn.get("source") not in ("user_supplied", "external")

    eligible = [
        d
        for d in (reading_spec.get("dimensions") or [])
        if d.get("source") == "drawing"
        and d.get("measure") in ("extent", "single_solid_extent", "count", "pitch", "exists", "touch")
    ]
    b1: list[dict[str, Any]] = []
    b2: list[dict[str, Any]] = []
    b3: list[dict[str, Any]] = []
    b4: list[dict[str, Any]] = []
    for d in eligible:
        if d.get("of") == "*" or bool(d.get("critical")):
            b1.append(d)
        elif d.get("measure") == "count":
            b2.append(d)
        elif d.get("measure") == "touch":
            b3.append(d)
        else:
            b4.append(d)

    ordered = (b1 + b2 + b3 + b4)[: max(0, int(max_items))]
    return {
        "include_part_number": include_pn,
        "part_number": pn if include_pn else None,
        "items": ordered,
    }


def _number_variants(val: float | int) -> list[str]:
    f = float(val)
    variants: list[str] = []
    if abs(f - round(f)) <= 1e-6:
        i = int(round(f))
        variants.extend([str(i), f"{i}.0", f"{i}.00"])
    else:
        variants.extend([f"{f:g}", str(f), f"{f:.1f}", f"{f:.2f}"])
    return list(dict.fromkeys(v for v in variants if v))


def collect_forbidden_tokens(reading_spec: dict[str, Any], key_items: dict[str, Any]) -> list[str]:
    """Collect sensitive modeling outputs (part_number and >=2-char / decimal dimension numbers)."""
    tokens: list[str] = []
    pn_val = str((key_items.get("part_number") or {}).get("value") or "").strip()
    if len(pn_val) >= 2:
        tokens.append(pn_val)
        compact = re.sub(r"[\s\-_]+", "", pn_val)
        if len(compact) >= 3:
            tokens.append(compact)

    for d in key_items.get("items") or []:
        if d.get("value") is not None and not isinstance(d.get("value"), bool):
            for v in _number_variants(d["value"]):
                if len(v) >= 2 or "." in v:
                    tokens.append(v)
        for t in d.get("tol") or []:
            if t:
                for v in _number_variants(abs(float(t))):
                    if len(v) >= 2 or "." in v:
                        tokens.append(v)

    return sorted(dict.fromkeys(tokens), key=len, reverse=True)


def sanitize_review_desc(
    desc: str,
    *,
    forbidden_values: list[str] | None = None,
    part_number: str | None = None,
) -> str:
    """Strip numeric answers, tolerances, math formulas, provenance words, and part numbers."""
    text = str(desc or "")
    text = TOL_EXPR_RE.sub("", text)
    if part_number:
        for variant in (part_number, re.sub(r"[\s\-_]+", "", part_number)):
            if variant:
                text = re.sub(re.escape(variant), "", text, flags=re.IGNORECASE)

    def _clean_paren(match: re.Match[str]) -> str:
        inner = match.group(2)
        if re.search(r"[\d=+\-*/×÷±]", inner):
            return ""
        return match.group(0)

    text = PAREN_RE.sub(_clean_paren, text)
    text = NUMBER_UNIT_RE.sub("", text)
    for tok in forbidden_values or []:
        if not tok:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            text = re.sub(rf"(?<![A-Za-z0-9._-]){re.escape(tok)}(?![A-Za-z0-9._-])", "", text)
        else:
            text = re.sub(re.escape(tok), "", text, flags=re.IGNORECASE)
    text = PROVENANCE_RE.sub("", text)
    text = re.sub(r"[=+\-±*/]{2,}|\s{2,}", " ", text)
    text = re.sub(r"^\s*[,;:\-]+\s*|\s*[,;:\-]+\s*$", "", text).strip()
    return text or "关键几何尺寸"


def find_leaked_tokens(text_blob: str, forbidden_tokens: list[str]) -> list[str]:
    """Return any forbidden modeling tokens found verbatim/numerically inside reviewer prompt text."""
    leaks: list[str] = []
    lower_blob = text_blob.lower()
    for tok in forbidden_tokens:
        if not tok:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            if re.search(rf"(?<![A-Za-z0-9._-]){re.escape(tok)}(?![A-Za-z0-9._-])", text_blob):
                leaks.append(tok)
        elif tok.lower() in lower_blob:
            leaks.append(tok)
    return leaks


def build_blind_review_payload(
    drawing: PreparedDrawing,
    reading_spec: dict[str, Any],
    key_items: dict[str, Any],
) -> dict[str, Any]:
    """Construct zero-leak blind review prompt and annotated red-box crop images."""
    pn_val = str((key_items.get("part_number") or {}).get("value") or "").strip() or None
    forbidden = collect_forbidden_tokens(reading_spec, key_items)

    page_nums: list[int] = [1]
    crop_keys: dict[str, str] = {}
    crop_images: dict[str, bytes] = {}
    lines: list[str] = ["请盲读以下机械图纸检查目标并严格按 JSON 格式返回读数："]

    if key_items.get("include_part_number") and key_items.get("part_number"):
        pn_entry = key_items["part_number"]
        pn_page = max(1, min(len(drawing.pages), int(pn_entry.get("page") or 1)))
        if pn_page not in page_nums:
            page_nums.append(pn_page)
        ck = "review-crop-pn"
        crop_keys["__part_number__"] = ck
        crop_images[ck] = drawing.render_annotated_crop(pn_page, pn_entry.get("bbox"))
        lines.append(f"- 图号/料号 (`part_number`): 请读取第 {pn_page} 页图框/局部红框图 `{ck}` 中标示的图号或料号文本。")

    for idx, item in enumerate(key_items.get("items") or [], 1):
        did = item["id"]
        ip = max(1, min(len(drawing.pages), int(item.get("page") or 1)))
        if ip not in page_nums:
            page_nums.append(ip)
        ck = f"review-crop-{idx}"
        crop_keys[did] = ck
        crop_images[ck] = drawing.render_annotated_crop(ip, item.get("bbox"))
        clean_desc = sanitize_review_desc(item.get("desc") or did, forbidden_values=forbidden, part_number=pn_val)
        measure = item.get("measure")
        target = item.get("of")
        if measure == "count":
            ask = f"返回 `value`（整数个数）与 `present=null`（目标：{target}，描述：{clean_desc}）"
        elif measure in ("exists", "touch"):
            to_part = f"与 `{item.get('to')}` 的接触/连接" if measure == "touch" else "是否存在"
            ask = f"返回 `present`（true/false）与 `value=null`（核对 `{target}` {to_part}，描述：{clean_desc}）"
        else:
            ask = f"返回 `value`（数值，单位 {item.get('unit', 'mm')}）与 `present=null`（目标：{target}，描述：{clean_desc}）"
        lines.append(f"- 检查项 `{did}`（第 {ip} 页，局部红框 `{ck}`，类型 `{measure}`）：{ask}")

    user_text = "\n".join(lines)
    leaks = find_leaked_tokens(REVIEWER_SYSTEM_PROMPT + "\n" + user_text, forbidden)
    if leaks:
        raise ValueError(f"盲读脱敏自检失败，检测到泄露数值/料号：{leaks}")

    page_keys = [f"page-{p}" for p in page_nums if f"page-{p}" in drawing.page_images]
    return {
        "system_prompt": REVIEWER_SYSTEM_PROMPT,
        "user_text": user_text,
        "page_keys": page_keys,
        "crop_keys": crop_keys,
        "crop_images": crop_images,
        "forbidden_tokens": forbidden,
    }


def _strip_json_fences(raw_text: str) -> str:
    txt = str(raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    return txt


def _parse_review_json(raw_text: str) -> dict[str, Any] | None:
    cleaned = _strip_json_fences(raw_text)
    for candidate in (cleaned,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _norm_pn(val: Any) -> str:
    return re.sub(r"[\s]+", "", str(val or "")).upper()


_PN_WILDCARD_TOKEN_RE = re.compile(r"\*+|X{2,}|(?<=[0-9\-])X(?=[0-9\-])")


def _matches_pn_template(concrete: str, template: str) -> str | None:
    """Return `template` if `concrete` matches a bounded wildcard series template."""
    if not concrete or not template:
        return None
    if "*" in concrete or re.search(r"X{2,}", concrete):
        return None
    matches = list(_PN_WILDCARD_TOKEN_RE.finditer(template))
    if not matches:
        return None
    regex_parts: list[str] = ["^"]
    literal_chars: list[str] = []
    pos = 0
    for m in matches:
        lit = template[pos : m.start()]
        if lit:
            literal_chars.extend(lit)
            regex_parts.append(re.escape(lit))
        run_len = m.end() - m.start()
        regex_parts.append(f"[A-Z0-9]{{1,{run_len + 2}}}")
        pos = m.end()
    tail = template[pos:]
    if tail:
        literal_chars.extend(tail)
        regex_parts.append(re.escape(tail))
    regex_parts.append("$")
    literal_str = "".join(literal_chars)
    if len(literal_str) < 4 or sum(1 for ch in literal_str if ch.isalnum()) < 2:
        return None
    return template if re.fullmatch("".join(regex_parts), concrete) else None


def _is_template_part_number_match(a: str, b: str) -> str | None:
    """Return matched template string if one PN instantiates the other's series wildcard template."""
    na, nb = _norm_pn(a), _norm_pn(b)
    return _matches_pn_template(na, nb) or _matches_pn_template(nb, na)


_PN_TOKEN_EXTRACT_RE = re.compile(r"[A-Z0-9](?:[A-Z0-9\-/._]*[A-Z0-9])?")


def _is_allowed_pn_affix_char(ch: str) -> bool:
    if ch.isspace():
        return True
    cp = ord(ch)
    if (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF) or (0xF900 <= cp <= 0xFAFF):
        return True
    return unicodedata.category(ch).startswith("P")


def _normalize_pn_affix_match(modeling_pn: str, reviewer_pn: str) -> dict[str, str] | None:
    """Extract ASCII part-number fragment ([A-Z0-9-/._]) from reviewer_pn after NFKC & case normalization.
    Matches ONLY when:
      1. Exactly one ASCII part-number fragment exists and equals normalized modeling_pn verbatim; AND
      2. Every extra character outside that fragment is strictly CJK text, whitespace, or punctuation
         (zero differing letters, digits, or symbols).
    """
    mod_norm = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(modeling_pn or ""))).upper()
    if not mod_norm or not re.fullmatch(r"[A-Z0-9\-/._]+", mod_norm):
        return None
    rev_nfkc = unicodedata.normalize("NFKC", str(reviewer_pn or "")).strip()
    if not rev_nfkc:
        return None
    rev_upper = rev_nfkc.upper()
    matches = list(_PN_TOKEN_EXTRACT_RE.finditer(rev_upper))
    if len(matches) != 1:
        return None
    m = matches[0]
    if m.group(0) != mod_norm:
        return None
    before = rev_nfkc[: m.start()]
    after = rev_nfkc[m.end() :]
    if not all(_is_allowed_pn_affix_char(ch) for ch in (before + after)):
        return None
    prefix_clean = before.strip()
    suffix_clean = after.strip()
    if prefix_clean and suffix_clean:
        detail = f"已归一：去除前缀『{prefix_clean}』与后缀『{suffix_clean}』"
    elif prefix_clean:
        detail = f"已归一：去除前缀『{prefix_clean}』"
    elif suffix_clean:
        detail = f"已归一：去除后缀『{suffix_clean}』"
    else:
        detail = "已归一：全半角统一"
    return {
        "extracted_value": m.group(0),
        "removed_prefix": prefix_clean,
        "removed_suffix": suffix_clean,
        "detail": detail,
    }


def _format_not_reviewable_reason(
    derived_from: dict[str, Any],
    reading_spec: dict[str, Any],
) -> tuple[str, str | None]:
    formula = str(derived_from.get("formula") or "").strip()
    inputs = derived_from.get("inputs") if isinstance(derived_from.get("inputs"), dict) else {}
    inputs_txt = "，".join(f"{k}={v}" for k, v in inputs.items())
    reason = (
        f"未经二次盲读（公式推算值：{formula}，{inputs_txt}）"
        if inputs_txt
        else f"未经二次盲读（公式推算值：{formula}）"
    )
    auto_selected: str | None = None
    vs = reading_spec.get("variant_selection")
    if isinstance(vs, dict) and str(vs.get("mode") or "").strip() == "auto":
        auto_selected = str(vs.get("selected") or (reading_spec.get("part_number") or {}).get("value") or "").strip() or "auto"
        reason += f"；推算输入来自系列图自动选型（{auto_selected}）"
    return reason, auto_selected


def _as_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _norm_item_id(raw_id: Any) -> str:
    return str(raw_id or "").strip().strip("`").strip().lower()


def _extract_review_items_map(review_json: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Index review JSON items case-insensitively, supporting both list and dict shapes."""
    raw_items = (review_json or {}).get("items")
    rev_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(raw_items, list):
        for entry in raw_items:
            if isinstance(entry, dict) and entry.get("id") is not None:
                key = _norm_item_id(entry["id"])
                if key and key not in rev_by_id:
                    rev_by_id[key] = entry
    elif isinstance(raw_items, dict):
        for raw_key, entry in raw_items.items():
            if isinstance(entry, dict):
                key = _norm_item_id(entry.get("id") or raw_key)
                if key and key not in rev_by_id:
                    rev_by_id[key] = entry
    return rev_by_id


def _merge_review_json(first_parsed: dict[str, Any], second_parsed: dict[str, Any]) -> dict[str, Any]:
    """Merge missing part_number/items from completion retry without overwriting first-round entries."""
    merged: dict[str, Any] = dict(first_parsed)
    if not isinstance(merged.get("part_number"), dict) and isinstance(second_parsed.get("part_number"), dict):
        merged["part_number"] = second_parsed["part_number"]

    first_map = _extract_review_items_map(first_parsed)
    second_map = _extract_review_items_map(second_parsed)
    merged_items: list[dict[str, Any]] = []
    for norm_key, entry in first_map.items():
        item_copy = dict(entry)
        if not item_copy.get("id"):
            item_copy["id"] = norm_key
        merged_items.append(item_copy)
    for norm_key, entry in second_map.items():
        if norm_key not in first_map:
            item_copy = dict(entry)
            if not item_copy.get("id"):
                item_copy["id"] = norm_key
            merged_items.append(item_copy)
    merged["items"] = merged_items
    return merged


def compare_reading_and_review(
    reading_spec: dict[str, Any],
    key_items: dict[str, Any],
    review_json: dict[str, Any] | None,
    *,
    reviewer_model: str,
    reviewer_family: str,
    crop_keys: dict[str, str] | None = None,
    reviewer_error: str | None = None,
    user_hint: str | None = None,
) -> dict[str, Any]:
    """Compare frozen modeling ReadingSpec against blind reviewer response (no voting)."""
    ckeys = crop_keys or {}
    conflicts: list[dict[str, Any]] = []
    pn_entry = key_items.get("part_number") or reading_spec.get("part_number") or {}
    pn_expected = str(pn_entry.get("value") or "").strip()

    pn_diff: dict[str, Any] | None = None
    if key_items.get("include_part_number"):
        r_pn_raw = (review_json or {}).get("part_number")
        has_r_pn = isinstance(r_pn_raw, dict)
        r_pn = r_pn_raw if has_r_pn else {}
        r_status = str(r_pn.get("status") or "").strip().lower()
        r_val = str(r_pn.get("value") or "").strip() or None
        r_note = str(reviewer_error or r_pn.get("note") or "").strip()
        norm_hint = _norm_pn(user_hint)
        norm_expected = _norm_pn(pn_expected)
        pn_normalization: dict[str, str] | None = None
        if norm_hint and norm_expected and norm_hint == norm_expected:
            pn_status = "user_specified"
            pn_note = f"用户指定型号；评审读数 {r_val or '无'}"
        else:
            if reviewer_error or review_json is None or r_status != "ok" or not r_val:
                pn_status = "disputed"
            elif _norm_pn(r_val) == norm_expected:
                pn_status = "consistent"
            else:
                matched_tpl = _is_template_part_number_match(pn_expected, r_val)
                if matched_tpl:
                    pn_status = "consistent"
                    tpl_note = f"具体型号匹配图面通配模板 {matched_tpl}"
                    r_note = f"{r_note}；{tpl_note}" if r_note else tpl_note
                else:
                    affix_norm = _normalize_pn_affix_match(pn_expected, r_val)
                    if affix_norm is not None:
                        pn_status = "consistent_normalized"
                        pn_normalization = affix_norm
                        norm_note = affix_norm["detail"]
                        r_note = f"{norm_note}（{r_note}）" if r_note else norm_note
                    else:
                        pn_status = "disputed"
            if reviewer_error:
                pn_note = r_note or "评审响应解析失败"
            elif not has_r_pn:
                pn_note = r_note or "评审未返回该检查项"
            else:
                pn_note = r_note
        pn_diff = {
            "modeling_value": pn_expected,
            "reviewer_value": r_val,
            "status": pn_status,
            "page": int(pn_entry.get("page") or 1),
            "bbox": pn_entry.get("bbox"),
            "crop_image_key": ckeys.get("__part_number__"),
            "note": pn_note,
        }
        if pn_normalization is not None:
            pn_diff["normalization"] = pn_normalization
        if pn_status == "disputed":
            conflicts.append(
                {
                    "id": "part_number",
                    "desc": "图号/料号",
                    "modeling_value": pn_expected,
                    "reviewer_value": r_val,
                    "page": pn_diff["page"],
                    "crop_image_key": pn_diff["crop_image_key"],
                    "note": pn_diff["note"],
                }
            )

    rev_by_id = _extract_review_items_map(review_json)

    item_diffs: list[dict[str, Any]] = []
    for item in key_items.get("items") or []:
        did = item["id"]
        measure = item["measure"]
        mod_val = item.get("value")
        tol = item.get("tol") or [0.0, 0.0]
        rev_entry = rev_by_id.get(_norm_item_id(did))
        rev_missing = rev_entry is None
        rev = rev_entry or {}
        r_status = str(rev.get("status") or "").strip().lower()
        r_val = _as_float(rev.get("value"))
        r_present = rev.get("present")
        note = str(reviewer_error or rev.get("note") or "").strip()

        status = "disputed"
        if not reviewer_error and review_json is not None and r_status == "ok":
            if measure in ("extent", "single_solid_extent", "pitch"):
                if r_val is not None and mod_val is not None:
                    lo, hi = float(tol[0]), float(tol[1])
                    if lo == 0.0 and hi == 0.0:
                        lo, hi = -0.05, 0.05
                    diff = r_val - float(mod_val)
                    if (lo - 1e-6) <= diff <= (hi + 1e-6):
                        status = "consistent"
            elif measure == "count":
                if r_val is not None and mod_val is not None and int(round(r_val)) == int(round(float(mod_val))):
                    status = "consistent"
            elif measure in ("exists", "touch"):
                if r_present is True:
                    status = "consistent"

        derived_from = item.get("derived_from")
        has_valid_derived = (
            isinstance(derived_from, dict)
            and bool(str(derived_from.get("formula") or "").strip())
            and isinstance(derived_from.get("inputs"), dict)
            and bool(derived_from.get("inputs"))
        )
        raw_rev_val = rev.get("present") if measure in ("exists", "touch") else rev.get("value")
        rev_display = r_present if measure in ("exists", "touch") else r_val
        nr_reason: str | None = None
        nr_auto_selected: str | None = None
        if (
            status == "disputed"
            and has_valid_derived
            and not reviewer_error
            and review_json is not None
            and rev_display is None
            and raw_rev_val is None
        ):
            status = "not_reviewable"
            nr_reason, nr_auto_selected = _format_not_reviewable_reason(derived_from, reading_spec)

        if reviewer_error:
            item_note = note or "评审响应解析失败"
        elif status == "not_reviewable" and nr_reason:
            item_note = f"{nr_reason}；评审备注：{note}" if note else nr_reason
        elif rev_missing:
            item_note = note or "评审未返回该检查项"
        else:
            item_note = note

        diff_row = {
            "id": did,
            "desc": item.get("desc") or did,
            "measure": measure,
            "of": item.get("of"),
            "modeling_value": True if measure in ("exists", "touch") else mod_val,
            "tol": tol,
            "reviewer_value": rev_display,
            "status": status,
            "page": int(item.get("page") or 1),
            "bbox": item.get("bbox"),
            "crop_image_key": ckeys.get(did),
            "note": item_note,
        }
        if has_valid_derived:
            diff_row["derived_from"] = derived_from
        if nr_reason is not None:
            diff_row["not_reviewable_reason"] = nr_reason
        if nr_auto_selected is not None:
            diff_row["auto_variant_selected"] = nr_auto_selected
        item_diffs.append(diff_row)
        if status == "disputed":
            conflicts.append(
                {
                    "id": did,
                    "desc": item.get("desc") or did,
                    "modeling_value": diff_row["modeling_value"],
                    "reviewer_value": diff_row["reviewer_value"],
                    "page": diff_row["page"],
                    "crop_image_key": diff_row["crop_image_key"],
                    "note": diff_row["note"],
                }
            )

    if reviewer_error:
        overall = "reviewer_error"
    elif conflicts:
        overall = "disputed"
    else:
        overall = "consistent"

    summary = {
        "consistent": sum(1 for r in item_diffs if r["status"] == "consistent"),
        "consistent_normalized": (1 if (pn_diff and pn_diff.get("status") == "consistent_normalized") else 0),
        "not_reviewable": sum(1 for r in item_diffs if r["status"] == "not_reviewable"),
        "disputed": sum(1 for r in item_diffs if r["status"] == "disputed"),
    }

    return {
        "schema": "review-diff-v1",
        "status": overall,
        "reviewer_model": reviewer_model,
        "reviewer_family": reviewer_family,
        "part_number_diff": pn_diff,
        "item_diffs": item_diffs,
        "conflicts": conflicts,
        "summary": summary,
    }


def _append_usage(total: dict[str, int], turn_usage: dict[str, Any] | None, elapsed_ms: int) -> None:
    u = turn_usage or {}
    total["input_tokens"] += int(u.get("input_tokens") or 0)
    total["output_tokens"] += int(u.get("output_tokens") or 0)
    total["cache_read_input_tokens"] += int(u.get("cache_read_input_tokens") or 0)
    total["elapsed_ms"] += int(elapsed_ms or 0)


def run_reviewer_crosscheck(
    reviewer_cfg: RuntimeModelConfig,
    drawing: PreparedDrawing,
    reading_spec: dict[str, Any],
    *,
    client_factory=DeepSeekClient,
    max_items: int = 8,
    user_hint: str | None = None,
) -> dict[str, Any]:
    """Invoke cross-family reviewer in single-turn JSON mode (with 1 JSON/missing-item retry)."""
    rev_family = detect_model_family(
        reviewer_cfg.model_name,
        reviewer_cfg.provider_type,
        reviewer_cfg.base_url,
    )
    key_items = select_key_review_items(reading_spec, max_items=max_items)
    payload = build_blind_review_payload(drawing, reading_spec, key_items)

    content_blocks: list[dict[str, Any]] = []
    for pkey in payload["page_keys"]:
        mime, b64 = encode_vision_image(drawing.page_images[pkey], max_edge=1600)
        content_blocks.append({"type": "text", "text": f"[整页图纸 {pkey}]"})
        content_blocks.append({"type": "image", "mime_type": mime, "data_b64": b64})
    for ck, crop_bytes in payload["crop_images"].items():
        mime, b64 = encode_vision_image(crop_bytes, max_edge=1400)
        content_blocks.append({"type": "text", "text": f"[局部红框图 {ck}]"})
        content_blocks.append({"type": "image", "mime_type": mime, "data_b64": b64})
    content_blocks.append({"type": "text", "text": payload["user_text"]})

    messages: list[dict[str, Any]] = [{"role": "user", "content": content_blocks}]
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "elapsed_ms": 0}
    fast_cfg = replace(reviewer_cfg, enable_thinking=False) if isinstance(reviewer_cfg, RuntimeModelConfig) else reviewer_cfg
    client = client_factory(fast_cfg)
    first_parsed: dict[str, Any] | None = None
    parsed: dict[str, Any] | None = None
    err_msg: str | None = None

    for attempt in range(2):
        try:
            turn = client.create_turn(
                system=payload["system_prompt"],
                messages=messages,
                tools=[],
                max_tokens=8192,
            )
            _append_usage(usage, getattr(turn, "usage", None), getattr(turn, "elapsed_ms", 0))
            current_parsed = _parse_review_json(getattr(turn, "text", ""))
        except (DeepSeekAPIError, ValueError, RuntimeError) as exc:
            if first_parsed is not None:
                parsed = first_parsed
            else:
                err_msg = f"评审模型调用失败：{exc}"
            break

        if current_parsed is not None:
            if first_parsed is not None:
                parsed = _merge_review_json(first_parsed, current_parsed)
                break
            if attempt == 0:
                missing_pn = bool(
                    key_items.get("include_part_number")
                    and not isinstance(current_parsed.get("part_number"), dict)
                )
                rev_map = _extract_review_items_map(current_parsed)
                missing_ids = [
                    str(it["id"])
                    for it in (key_items.get("items") or [])
                    if _norm_item_id(it.get("id")) not in rev_map
                ]
                if missing_pn or missing_ids:
                    first_parsed = current_parsed
                    missing_parts: list[str] = []
                    if missing_ids:
                        missing_parts.append(f"缺失 items id = {json.dumps(missing_ids, ensure_ascii=False)}")
                    if missing_pn:
                        missing_parts.append("缺少 part_number")
                    followup_text = (
                        "你上一次返回的 JSON 缺少以下检查项，请严格沿用原样 id 字符串补齐并仅输出合法 JSON："
                        + "；".join(missing_parts)
                        + "。"
                    )
                    leaks = find_leaked_tokens(followup_text, payload["forbidden_tokens"])
                    if leaks:
                        raise ValueError(f"盲读补全提示脱敏自检失败，检测到泄露数值/料号：{leaks}")
                    messages.append(turn.raw_assistant or {"role": "assistant", "content": getattr(turn, "text", "")})
                    messages.append({"role": "user", "content": followup_text})
                    continue
            parsed = current_parsed
            break

        if first_parsed is not None:
            parsed = first_parsed
            break
        err_msg = "评审响应解析失败"
        if attempt == 0:
            messages.append(turn.raw_assistant or {"role": "assistant", "content": getattr(turn, "text", "")})
            messages.append(
                {
                    "role": "user",
                    "content": "你的上一次回复不是合法 JSON 对象。请仅输出一个合法 JSON 对象，不要附加解释文字或 Markdown。",
                }
            )

    review_diff = compare_reading_and_review(
        reading_spec,
        key_items,
        parsed,
        reviewer_model=reviewer_cfg.model_name,
        reviewer_family=rev_family,
        crop_keys=payload["crop_keys"],
        reviewer_error=err_msg if parsed is None else None,
        user_hint=user_hint,
    )
    return {
        "review_diff": review_diff,
        "crop_images": payload["crop_images"],
        "usage": usage,
    }
