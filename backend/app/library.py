"""Approved standard library: validation, series-key derivation, L1/L2/L3 matching,
correction logging, and automatic regression-set export."""

from __future__ import annotations

import ast
import datetime as dt
import difflib
import json
import os
import re
from typing import Any

from app.reading_spec import _OF_WHOLE_ALIASES

DEFAULT_PIPELINE_SIGNATURE = "d2d-v1.0"

# 5 blind holdout drawings (by original file SHA-256 hex) that must NEVER enter the approved
# library or the exported regression set:
#   b040108m0, m08axx-01-010, e200916071b, wlu3f0-181xxx190, 0119-0570-001
HOLDOUT_DRAWING_SHAS: frozenset[str] = frozenset(
    {
        "a99425986b8e6e483afb18b3a63f5dde00d78f9d0912f651333732a101050173",
        "444ef188bccc08bba1ebc55306c6c277aa7f5e673c459f96a4f94ed46059cc32",
        "18d1fc59b0ec5ee8249bbbcafd61c425cc034ddd16edb7c8c55915465760f293",
        "4be8db2ac55e9aab912eebe4c6731c5f632f26d9b91846ed1ad1762bb75a8183",
        "cb668bcb1a3c11d887d794f848396e4efb615a21125c0f6d415cc92cee86ffcf",
    }
)

_PN_WILDCARD_RE = re.compile(
    r"\*|X{2,}|(?<=[0-9\-_/])X(?=[0-9\-_/]|$)|(?:^|(?<=[\-_/]))X(?=[0-9\-_/]|$)",
    re.IGNORECASE,
)
_PN_TEMPLATE_TOKEN_RE = re.compile(r"\*+|X{2,}|(?<=[0-9\-_/])X(?=[0-9\-_/]|$)", re.IGNORECASE)
_SIG_VERSION_RE = re.compile(r"^([A-Za-z0-9_-]+)-v(\d+)(?:\.(\d+))?$")
_DRAWING_VER_RE = re.compile(
    r"(?:REV(?:ISION)?|版次|版本)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9._-]{0,15})|\b(V\d+(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_MEASURABLE_KINDS = frozenset({"extent", "single_solid_extent", "count", "pitch", "exists", "touch"})


def normalize_part_number(value: str | None) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def has_wildcard_part_number(value: str | None) -> bool:
    pn = normalize_part_number(value)
    if not pn:
        return False
    return _PN_WILDCARD_RE.search(pn) is not None


def validate_concrete_part_number(value: str | None) -> str:
    pn = normalize_part_number(value)
    if not pn:
        raise ValueError("料号不能为空，无法纳入正式库")
    if len(pn) > 160:
        raise ValueError("料号长度不能超过 160 个字符")
    if has_wildcard_part_number(pn):
        raise ValueError(f"料号「{pn}」包含 X 或 * 通配符，必须是具体型号才能纳入正式库")
    return pn


def is_holdout_drawing_sha(sha: bytes | str | None) -> bool:
    if not sha:
        return False
    if isinstance(sha, (bytes, bytearray)):
        hex_str = bytes(sha).hex().lower()
    else:
        hex_str = str(sha).strip().lower()
    return hex_str in HOLDOUT_DRAWING_SHAS


def get_pipeline_signature() -> str:
    env_sig = os.environ.get("LIBRARY_PIPELINE_SIGNATURE", "").strip()
    return (env_sig or DEFAULT_PIPELINE_SIGNATURE)[:64]


def is_pipeline_signature_compatible(entry_sig: str | None, current_sig: str | None = None) -> bool:
    es = str(entry_sig or "").strip()
    cs = str(current_sig or get_pipeline_signature()).strip()
    if not es or not cs:
        return False
    if es == cs:
        return True
    em = _SIG_VERSION_RE.fullmatch(es)
    cm = _SIG_VERSION_RE.fullmatch(cs)
    if em and cm:
        return em.group(1) == cm.group(1) and int(em.group(2)) == int(cm.group(2))
    return False


def _matches_template(concrete: str, template: str) -> bool:
    c = normalize_part_number(concrete).upper()
    t = normalize_part_number(template).upper()
    if not c or not t or has_wildcard_part_number(c) or not has_wildcard_part_number(t):
        return False
    matches = list(_PN_TEMPLATE_TOKEN_RE.finditer(t))
    if not matches:
        return False
    parts: list[str] = ["^"]
    pos = 0
    for m in matches:
        parts.append(re.escape(t[pos : m.start()]))
        tok = m.group(0)
        if tok.startswith("*"):
            parts.append("[A-Z0-9._/\\-]{1,12}")
        else:
            n = len(tok)
            parts.append(f"[A-Z0-9]{{1,{n + 2}}}")
        pos = m.end()
    parts.append(re.escape(t[pos:]))
    parts.append("$")
    return re.match("".join(parts), c) is not None


def _extract_template_candidates(
    reading_spec: dict[str, Any] | None,
    review_diff: dict[str, Any] | None,
    drawing_template: str | None = None,
) -> list[str]:
    candidates: list[str] = []
    if drawing_template:
        candidates.append(str(drawing_template))
    if isinstance(reading_spec, dict):
        pn_obj = reading_spec.get("part_number") or {}
        if isinstance(pn_obj, dict):
            if pn_obj.get("matched_text"):
                candidates.append(str(pn_obj["matched_text"]))
            if pn_obj.get("value") and has_wildcard_part_number(pn_obj.get("value")):
                candidates.append(str(pn_obj["value"]))
        vs = reading_spec.get("variant_selection") or {}
        if isinstance(vs, dict):
            if vs.get("template"):
                candidates.append(str(vs["template"]))
            basis = str(vs.get("basis") or "")
            for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-_/*]{3,40}", basis):
                if has_wildcard_part_number(tok):
                    candidates.append(tok)
    if isinstance(review_diff, dict):
        pn_diff = review_diff.get("part_number_diff") or {}
        if isinstance(pn_diff, dict) and pn_diff.get("reviewer_value"):
            candidates.append(str(pn_diff["reviewer_value"]))
    return candidates


def derive_series_key(
    part_number: str | None,
    *,
    drawing_template: str | None = None,
    reading_spec: dict[str, Any] | None = None,
    review_diff: dict[str, Any] | None = None,
    rules: list[dict[str, Any]] | None = None,
) -> str | None:
    """Derive series_key by strict priority:
    1. Normalized wildcard series template from the drawing itself.
    2. First matching admin regex rule in `library_series_rule`.
    3. None (participates in L1/L2 only, not L3).
    """
    pn = normalize_part_number(part_number)
    if not pn:
        return None

    for cand in _extract_template_candidates(reading_spec, review_diff, drawing_template):
        norm_cand = normalize_part_number(cand).upper()
        if not has_wildcard_part_number(norm_cand):
            continue
        if has_wildcard_part_number(pn):
            return norm_cand[:160]
        if _matches_template(pn, norm_cand):
            return norm_cand[:160]

    for rule in rules or []:
        pattern = str(rule.get("pattern") or "").strip()
        skey = str(rule.get("series_key") or "").strip()
        if not pattern or not skey:
            continue
        try:
            if re.search(pattern, pn, re.IGNORECASE):
                return skey[:160]
        except re.error:
            continue
    return None


def extract_drawing_version(reading_spec: dict[str, Any] | None) -> str | None:
    if not isinstance(reading_spec, dict):
        return None
    direct = str(reading_spec.get("drawing_version") or "").strip()
    if direct:
        return direct[:64]
    texts: list[str] = []
    if reading_spec.get("title"):
        texts.append(str(reading_spec["title"]))
    for note in reading_spec.get("technical_notes") or []:
        if isinstance(note, dict) and note.get("text"):
            texts.append(str(note["text"]))
    for txt in texts:
        m = _DRAWING_VER_RE.search(txt)
        if m:
            found = (m.group(1) or m.group(2) or "").strip()
            if found:
                return found[:64]
    return None


def count_review_warnings(
    validation: dict[str, Any] | None,
    reading_spec: dict[str, Any] | None,
    review_diff: dict[str, Any] | None,
) -> dict[str, int]:
    manual_required = 0
    if isinstance(validation, dict):
        iv = validation.get("independent_verification")
        if isinstance(iv, dict):
            counts = iv.get("counts") or {}
            manual_required = int(counts.get("manual_required") or 0)

    unconfirmed_conflicts = 0
    dims_by_id = {
        str(d.get("id")): d
        for d in ((reading_spec or {}).get("dimensions") or [])
        if isinstance(d, dict)
    }
    pn_confirmed = str(((reading_spec or {}).get("part_number") or {}).get("source") or "") == "user_confirmed"
    if isinstance(review_diff, dict):
        for c in review_diff.get("conflicts") or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            if cid == "part_number":
                if pn_confirmed:
                    continue
            elif cid in dims_by_id and dims_by_id[cid].get("source") == "user_confirmed":
                continue
            unconfirmed_conflicts += 1
    if isinstance(reading_spec, dict):
        for c in reading_spec.get("conflicts") or []:
            if isinstance(c, dict):
                unconfirmed_conflicts += 1
    return {
        "manual_required": manual_required,
        "unconfirmed_conflicts": unconfirmed_conflicts,
    }


def _sole_single_solid_part_id(parts_map: dict[str, dict[str, Any]]) -> str | None:
    """Return the sole part_id only when the spec has exactly one single-solid part."""
    if len(parts_map) != 1:
        return None
    pid, part = next(iter(parts_map.items()))
    exp = part.get("expected_solids")
    if exp is not None:
        try:
            if int(exp) != 1:
                return None
        except (TypeError, ValueError):
            return None
    return pid


def _norm_of_for_diff(val: Any, sole_part_id: str | None) -> Any:
    """Normalize `of` for single-solid specs by treating '*', whole aliases, and sole_part_id as equivalent."""
    if val is None:
        return None

    def _map_token(raw_tok: Any) -> str:
        s = str(raw_tok or "").strip()
        if not s:
            return ""
        if sole_part_id is not None:
            if s == "*" or s.lower() in _OF_WHOLE_ALIASES or s == sole_part_id:
                return "*"
        return s

    if isinstance(val, list):
        mapped = [t for t in (_map_token(x) for x in val) if t]
        if not mapped:
            return []
        if sole_part_id is not None and all(t == "*" for t in mapped):
            return "*"
        return sorted(mapped)
    return _map_token(val)


def _norm_target_key(val: Any, sole_part_id: str | None = None) -> str:
    norm = _norm_of_for_diff(val, sole_part_id)
    if norm is None:
        return ""
    if isinstance(norm, list):
        return ",".join(norm)
    return str(norm)


def _values_equal(a: Any, b: Any, eps: float = 1e-6) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None or isinstance(a, bool) or isinstance(b, bool):
        return a == b
    try:
        return abs(float(a) - float(b)) <= eps
    except (TypeError, ValueError):
        return a == b


def _tols_equal(t1: Any, t2: Any, eps: float = 1e-6) -> bool:
    def _pair(t: Any) -> tuple[float, float]:
        if isinstance(t, (list, tuple)) and len(t) == 2:
            try:
                return (float(t[0]), float(t[1]))
            except (TypeError, ValueError):
                return (0.0, 0.0)
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            v = abs(float(t))
            return (-v, v)
        return (0.0, 0.0)

    a, b = _pair(t1), _pair(t2)
    return abs(a[0] - b[0]) <= eps and abs(a[1] - b[1]) <= eps


def _bbox_iou(b1: Any, b2: Any) -> float | None:
    if not (isinstance(b1, (list, tuple)) and len(b1) == 4 and isinstance(b2, (list, tuple)) and len(b2) == 4):
        return None
    try:
        x1a, y1a, x2a, y2a = (float(v) for v in b1)
        x1b, y1b, x2b, y2b = (float(v) for v in b2)
    except (TypeError, ValueError):
        return None
    wa, ha = x2a - x1a, y2a - y1a
    wb, hb = x2b - x1b, y2b - y1b
    if wa <= 0 or ha <= 0 or wb <= 0 or hb <= 0:
        return None
    ix1, iy1 = max(x1a, x1b), max(y1a, y1b)
    ix2, iy2 = min(x2a, x2b), min(y2a, y2b)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = wa * ha + wb * hb - inter
    if union <= 0:
        return None
    return inter / union


def _desc_similarity(d1: Any, d2: Any) -> float:
    s1 = re.sub(r"[\s,，。、；;：:（）()\-_]+", "", str(d1 or "").lower())
    s2 = re.sub(r"[\s,，。、；;：:（）()\-_]+", "", str(d2 or "").lower())
    if not s1 or not s2:
        return 0.0
    return difflib.SequenceMatcher(None, s1, s2).ratio()


def _is_semantic_dim_rename(
    od: dict[str, Any],
    nd: dict[str, Any],
    *,
    sole_part_id: str | None = None,
) -> tuple[bool, float | None, float, float]:
    """Return `(matched, iou, desc_sim, score)` if `od` and `nd` represent the same dimension renamed."""
    if str(od.get("measure") or "") != str(nd.get("measure") or ""):
        return False, None, 0.0, 0.0
    if _norm_target_key(od.get("of"), sole_part_id) != _norm_target_key(nd.get("of"), sole_part_id):
        return False, None, 0.0, 0.0
    if _norm_target_key(od.get("to"), sole_part_id) != _norm_target_key(nd.get("to"), sole_part_id):
        return False, None, 0.0, 0.0
    if not _values_equal(od.get("value"), nd.get("value")):
        return False, None, 0.0, 0.0
    if not _tols_equal(od.get("tol"), nd.get("tol")):
        return False, None, 0.0, 0.0
    for qk in ("rank", "axis", "direction", "mode", "of_face", "to_face"):
        if str(od.get(qk) or "").lower() != str(nd.get(qk) or "").lower():
            return False, None, 0.0, 0.0
    iou = _bbox_iou(od.get("bbox"), nd.get("bbox"))
    sim = _desc_similarity(od.get("desc"), nd.get("desc"))
    if (iou is not None and iou > 0.7) or sim >= 0.75:
        score = max(iou or 0.0, sim)
        return True, iou, sim, score
    return False, iou, sim, 0.0


def compute_reading_spec_diff(
    old_spec: dict[str, Any] | None,
    new_spec: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare two ReadingSpec objects and return structured diff items, renamed items, + changed item IDs."""
    old_s = old_spec if isinstance(old_spec, dict) else {}
    new_s = new_spec if isinstance(new_spec, dict) else {}
    items: list[dict[str, Any]] = []
    renamed: list[dict[str, Any]] = []
    changed_ids: list[str] = []
    summary_lines: list[str] = []

    old_pn = old_s.get("part_number") if isinstance(old_s.get("part_number"), dict) else {}
    new_pn = new_s.get("part_number") if isinstance(new_s.get("part_number"), dict) else {}
    if old_pn.get("value") != new_pn.get("value") or old_pn.get("source") != new_pn.get("source"):
        items.append(
            {
                "field_path": "part_number",
                "kind": "changed",
                "item_id": "part_number",
                "desc": "料号",
                "before": {"value": old_pn.get("value"), "source": old_pn.get("source")},
                "after": {"value": new_pn.get("value"), "source": new_pn.get("source")},
                "page": new_pn.get("page") or old_pn.get("page"),
                "bbox": new_pn.get("bbox") or old_pn.get("bbox"),
            }
        )
        changed_ids.append("part_number")
        summary_lines.append(f"料号：`{old_pn.get('value')}` → `{new_pn.get('value')}`")

    old_parts = {p["part_id"]: p for p in (old_s.get("parts") or []) if isinstance(p, dict) and p.get("part_id")}
    new_parts = {p["part_id"]: p for p in (new_s.get("parts") or []) if isinstance(p, dict) and p.get("part_id")}
    for pid in sorted(set(old_parts) | set(new_parts)):
        op = old_parts.get(pid)
        np = new_parts.get(pid)
        if op is None and np is not None:
            items.append(
                {
                    "field_path": f"parts[{pid}]",
                    "kind": "added",
                    "item_id": pid,
                    "desc": f"新增部件 {np.get('label') or pid}",
                    "before": None,
                    "after": {"label": np.get("label"), "role": np.get("role"), "expected_solids": np.get("expected_solids"), "source": np.get("source")},
                    "page": np.get("page"),
                    "bbox": np.get("bbox"),
                }
            )
            changed_ids.append(pid)
            summary_lines.append(f"新增部件 `{pid}`（{np.get('label')}，role={np.get('role')}，solids={np.get('expected_solids')}）")
        elif np is None and op is not None:
            items.append(
                {
                    "field_path": f"parts[{pid}]",
                    "kind": "removed",
                    "item_id": pid,
                    "desc": f"移除部件 {op.get('label') or pid}",
                    "before": {"label": op.get("label"), "role": op.get("role"), "expected_solids": op.get("expected_solids"), "source": op.get("source")},
                    "after": None,
                    "page": op.get("page"),
                    "bbox": op.get("bbox"),
                }
            )
            changed_ids.append(pid)
            summary_lines.append(f"移除部件 `{pid}`（原 {op.get('label')}）")
        elif op is not None and np is not None:
            if (
                op.get("expected_solids") != np.get("expected_solids")
                or op.get("role") != np.get("role")
                or op.get("source") != np.get("source")
            ):
                items.append(
                    {
                        "field_path": f"parts[{pid}]",
                        "kind": "changed",
                        "item_id": pid,
                        "desc": f"部件 {np.get('label') or pid}",
                        "before": {"role": op.get("role"), "expected_solids": op.get("expected_solids"), "source": op.get("source")},
                        "after": {"role": np.get("role"), "expected_solids": np.get("expected_solids"), "source": np.get("source")},
                        "page": np.get("page") or op.get("page"),
                        "bbox": np.get("bbox") or op.get("bbox"),
                    }
                )
                changed_ids.append(pid)
                summary_lines.append(
                    f"部件 `{pid}`：solids {op.get('expected_solids')}→{np.get('expected_solids')}，role {op.get('role')}→{np.get('role')}"
                )

    old_sole = _sole_single_solid_part_id(old_parts)
    new_sole = _sole_single_solid_part_id(new_parts)
    single_part_id = old_sole if (old_sole is not None and old_sole == new_sole) else None

    old_dims = {d["id"]: d for d in (old_s.get("dimensions") or []) if isinstance(d, dict) and d.get("id")}
    new_dims = {d["id"]: d for d in (new_s.get("dimensions") or []) if isinstance(d, dict) and d.get("id")}

    # First handle common IDs; collect unmatched old/new IDs for semantic rename matching
    unmatched_old: list[str] = []
    unmatched_new: list[str] = []
    dim_order = list(dict.fromkeys([*(old_dims.keys()), *(new_dims.keys())]))
    for did in dim_order:
        od = old_dims.get(did)
        nd = new_dims.get(did)
        if od is None and nd is not None:
            unmatched_new.append(did)
        elif nd is None and od is not None:
            unmatched_old.append(did)
        elif od is not None and nd is not None:
            changed = (
                not _values_equal(od.get("value"), nd.get("value"))
                or not _tols_equal(od.get("tol"), nd.get("tol"))
                or od.get("measure") != nd.get("measure")
                or od.get("rank") != nd.get("rank")
                or _norm_of_for_diff(od.get("of"), single_part_id) != _norm_of_for_diff(nd.get("of"), single_part_id)
                or _norm_of_for_diff(od.get("to"), single_part_id) != _norm_of_for_diff(nd.get("to"), single_part_id)
                or od.get("source") != nd.get("source")
            )
            if changed:
                items.append(
                    {
                        "field_path": f"dimensions[{did}].value" if not _values_equal(od.get("value"), nd.get("value")) else f"dimensions[{did}]",
                        "kind": "changed",
                        "item_id": did,
                        "desc": str(nd.get("desc") or od.get("desc") or did),
                        "before": {k: od.get(k) for k in ("value", "tol", "measure", "of", "source")},
                        "after": {k: nd.get(k) for k in ("value", "tol", "measure", "of", "source")},
                        "page": nd.get("page") or od.get("page"),
                        "bbox": nd.get("bbox") or od.get("bbox"),
                    }
                )
                changed_ids.append(did)
                summary_lines.append(
                    f"尺寸 `{did}` {nd.get('desc') or ''}：{od.get('value')} → {nd.get('value')}（公差 {od.get('tol')} → {nd.get('tol')}）"
                )

    # Semantic 1-to-1 rename matching between unmatched_old and unmatched_new
    pair_candidates: list[tuple[float, str, str, float | None, float]] = []
    for oid in unmatched_old:
        od = old_dims[oid]
        for nid in unmatched_new:
            nd = new_dims[nid]
            ok_rn, iou, sim, score = _is_semantic_dim_rename(od, nd, sole_part_id=single_part_id)
            if ok_rn:
                pair_candidates.append((score, oid, nid, iou, sim))
    pair_candidates.sort(key=lambda x: (-x[0], x[1], x[2]))

    matched_old_ids: set[str] = set()
    matched_new_ids: set[str] = set()
    for _score, oid, nid, iou, sim in pair_candidates:
        if oid in matched_old_ids or nid in matched_new_ids:
            continue
        matched_old_ids.add(oid)
        matched_new_ids.add(nid)
        nd = new_dims[nid]
        od = old_dims[oid]
        label = f"改名：{oid} → {nid}"
        renamed.append(
            {
                "field_path": f"dimensions[{oid}->{nid}]",
                "kind": "renamed",
                "old_id": oid,
                "new_id": nid,
                "desc": str(nd.get("desc") or od.get("desc") or nid),
                "value": nd.get("value"),
                "measure": nd.get("measure"),
                "bbox_iou": round(iou, 4) if iou is not None else None,
                "desc_similarity": round(sim, 4),
                "label": label,
            }
        )
        summary_lines.append(label)

    for did in unmatched_old:
        if did in matched_old_ids:
            continue
        od = old_dims[did]
        items.append(
            {
                "field_path": f"dimensions[{did}]",
                "kind": "removed",
                "item_id": did,
                "desc": str(od.get("desc") or did),
                "before": {"value": od.get("value"), "tol": od.get("tol"), "measure": od.get("measure"), "of": od.get("of"), "source": od.get("source")},
                "after": None,
                "page": od.get("page"),
                "bbox": od.get("bbox"),
            }
        )
        changed_ids.append(did)
        summary_lines.append(f"移除尺寸 `{did}` {od.get('desc')}（原 {od.get('value')}）")

    for did in unmatched_new:
        if did in matched_new_ids:
            continue
        nd = new_dims[did]
        items.append(
            {
                "field_path": f"dimensions[{did}]",
                "kind": "added",
                "item_id": did,
                "desc": str(nd.get("desc") or did),
                "before": None,
                "after": {"value": nd.get("value"), "tol": nd.get("tol"), "measure": nd.get("measure"), "of": nd.get("of"), "source": nd.get("source")},
                "page": nd.get("page"),
                "bbox": nd.get("bbox"),
            }
        )
        changed_ids.append(did)
        summary_lines.append(f"新增尺寸 `{did}` {nd.get('desc')} = {nd.get('value')} {nd.get('unit') or ''}".strip())

    return {
        "items": items,
        "renamed": renamed,
        "changed_item_ids": changed_ids,
        "summary_lines": summary_lines,
    }


_L3_DIM_NUM_RE = re.compile(
    r"(?:±|\+/-|\+\s*\d+(?:\.\d+)?\s*/\s*-\s*\d+(?:\.\d+)?)\s*\d*(?:\.\d+)?\s*(?:mm²|mm2|mm|cm|m|°|deg)?|"
    r"(?<![A-Za-z0-9_])[ØΦφ∅]\s*\d+(?:\.\d+)?\s*(?:mm²|mm2|mm|cm|m)?(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?\s*(?:mm²|mm2|mm|cm|m|°|deg)(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_])\d+\.\d+(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_#第])[1-9]\d*(?![A-Za-z0-9_芯针根位孔排个件页版层])",
    re.IGNORECASE,
)


def _sanitize_l3_text(text: Any, forbidden_nums: set[str] | None = None) -> str:
    """Strip numeric dimension values from L3 structural descriptions so no drawing/trial dimensions leak."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = _L3_DIM_NUM_RE.sub("", raw)
    for tok in sorted(forbidden_nums or (), key=len, reverse=True):
        if not tok:
            continue
        cleaned = re.sub(rf"(?<![A-Za-z0-9._-]){re.escape(tok)}(?![A-Za-z0-9._-])", "", cleaned)
    cleaned = re.sub(r"[ØΦφ∅±]", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"([：:、，,;；])\s*([、，,;；])+", r"\1", cleaned)
    return cleaned.strip(" ，,、;；")


def _extract_manifest_and_notes_from_job_code(job_code: str | None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Statically parse top-level PART_MANIFEST and NOTES literals from immutable job_code (never executes code)."""
    if not job_code or not isinstance(job_code, str):
        return {}, []
    try:
        tree = ast.parse(job_code)
    except SyntaxError:
        return {}, []
    manifest: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id == "PART_MANIFEST":
                try:
                    val = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                if isinstance(val, dict):
                    for k, v in val.items():
                        if isinstance(k, str) and isinstance(v, dict):
                            manifest[k] = dict(v)
            elif target.id == "NOTES":
                try:
                    val = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                if isinstance(val, list):
                    notes = [str(x) for x in val if isinstance(x, str) and x.strip()]
    return manifest, notes


def _collect_spec_dimension_tokens(spec: dict[str, Any] | None) -> set[str]:
    tokens: set[str] = set()
    if not isinstance(spec, dict):
        return tokens
    for d in spec.get("dimensions") or []:
        if not isinstance(d, dict):
            continue
        val = d.get("value")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            f = float(val)
            tokens.add(f"{f:g}")
            tokens.add(str(f))
            if abs(f - round(f)) <= 1e-6:
                i = int(round(f))
                tokens.update({str(i), f"{i}.0"})
    return {t for t in tokens if len(t) >= 2 or "." in t}


def _extract_inferred_notes(notes: list[Any], forbidden_nums: set[str]) -> list[str]:
    out: list[str] = []
    for raw in notes or []:
        if not isinstance(raw, str):
            continue
        txt = raw.strip()
        if not txt:
            continue
        if "图纸未示" in txt and "按常识补全" in txt:
            sanitized = _sanitize_l3_text(txt, forbidden_nums)
            if sanitized and sanitized not in out:
                out.append(sanitized)
    return out


def extract_l3_inferred_reference(
    entries: list[dict[str, Any]],
    current_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract ONLY inferred/internal parts from up to 3 active non-holdout same-series entries:
      1. `reading_spec.parts` with `source='inferred'`
      2. Extra parts in approved `PART_MANIFEST` (from immutable `validation` or `job_code` AST)
         that are NOT declared in `reading_spec.parts`, plus sanitized `「图纸未示，按常识补全：…」` notes.
    Never injects drawing-annotated values or modeling code snippets.
    Conflicts with current drawing spec are dropped (drawing wins) and recorded in `conflicts`.
    """
    current_parts: dict[str, dict[str, Any]] = {}
    if isinstance(current_spec, dict):
        for p in current_spec.get("parts") or []:
            if isinstance(p, dict) and p.get("part_id"):
                current_parts[str(p["part_id"])] = p

    injected_parts: list[dict[str, Any]] = []
    seen_part_ids: set[str] = set()
    conflicts: list[dict[str, Any]] = []
    ref_entries: list[dict[str, Any]] = []
    inferred_notes: list[dict[str, Any]] = []

    eligible_entries: list[dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        raw_status = entry.get("status")
        if raw_status is not None and str(raw_status).strip().lower() != "active":
            continue
        if is_holdout_drawing_sha(entry.get("drawing_sha") or entry.get("drawing_sha256")):
            continue
        eligible_entries.append(entry)
        if len(eligible_entries) >= 3:
            break

    for entry in eligible_entries:
        entry_id = int(entry["id"])
        entry_pn = str(entry.get("part_number") or "")
        spec = entry.get("reading_spec") or {}
        if not isinstance(spec, dict):
            spec = {}
        ref_entries.append({"id": entry_id, "part_number": entry_pn, "drawing_version": entry.get("drawing_version")})

        forbidden_nums = _collect_spec_dimension_tokens(spec)
        spec_parts = [p for p in (spec.get("parts") or []) if isinstance(p, dict) and p.get("part_id")]
        spec_part_ids = {str(p["part_id"]).strip() for p in spec_parts}

        # Gather candidate inferred parts:
        # (a) reading_spec.parts with source='inferred'
        candidates: list[dict[str, Any]] = []
        cand_ids: set[str] = set()
        for part in spec_parts:
            if str(part.get("source") or "").strip() != "inferred":
                continue
            pid = str(part.get("part_id") or "").strip()
            if not pid or pid in cand_ids:
                continue
            cand_ids.add(pid)
            candidates.append(
                {
                    "part_id": pid,
                    "label": _sanitize_l3_text(part.get("label") or pid, forbidden_nums) or pid,
                    "role": str(part.get("role") or "other"),
                    "expected_solids": int(part.get("expected_solids") or 1),
                    "origin": "reading_spec_inferred",
                }
            )

        # (b) PART_MANIFEST extra internal parts not present in reading_spec.parts
        validation = entry.get("validation") if isinstance(entry.get("validation"), dict) else {}
        pm = entry.get("part_manifest") if isinstance(entry.get("part_manifest"), dict) else None
        if pm is None and isinstance(validation.get("part_manifest"), dict):
            pm = validation["part_manifest"]
        raw_notes = list(validation.get("notes") or []) if isinstance(validation.get("notes"), list) else []

        if (not pm or not raw_notes) and entry.get("job_code"):
            ast_pm, ast_notes = _extract_manifest_and_notes_from_job_code(entry.get("job_code"))
            if not pm and ast_pm:
                pm = ast_pm
            if not raw_notes and ast_notes:
                raw_notes = ast_notes

        if isinstance(pm, dict):
            for raw_pid in sorted(pm.keys()):
                pid = str(raw_pid or "").strip()
                if not pid or pid in spec_part_ids or pid in cand_ids:
                    continue
                meta = pm.get(raw_pid)
                if not isinstance(meta, dict):
                    continue
                try:
                    solids_n = max(1, int(meta.get("expected_solids") or 1))
                except (TypeError, ValueError):
                    solids_n = 1
                cand_ids.add(pid)
                candidates.append(
                    {
                        "part_id": pid,
                        "label": _sanitize_l3_text(meta.get("label") or pid, forbidden_nums) or pid,
                        "role": str(meta.get("role") or "other"),
                        "expected_solids": solids_n,
                        "origin": "part_manifest_extra",
                    }
                )

        entry_contributed = False
        for part in candidates:
            pid = part["part_id"]
            cur = current_parts.get(pid)
            if cur is not None:
                cur_src = str(cur.get("source") or "drawing")
                same_shape = (
                    cur.get("role") == part.get("role")
                    and int(cur.get("expected_solids") or 0) == int(part.get("expected_solids") or 0)
                )
                if cur_src != "inferred" or not same_shape:
                    conflicts.append(
                        {
                            "part_id": pid,
                            "entry_id": entry_id,
                            "entry_part_number": entry_pn,
                            "library_role": part.get("role"),
                            "library_expected_solids": part.get("expected_solids"),
                            "drawing_source": cur_src,
                            "drawing_role": cur.get("role"),
                            "drawing_expected_solids": cur.get("expected_solids"),
                            "resolution": "drawing_wins",
                            "detail": (
                                f"正式库 #{entry_id} 建议推断部件 `{pid}`（role={part.get('role')}，solids={part.get('expected_solids')}），"
                                f"与本次图纸（source={cur_src}，role={cur.get('role')}，solids={cur.get('expected_solids')}）冲突，以本次图纸为准"
                            ),
                        }
                    )
                    continue
                # If reading phase already adopted this exact library reference, preserve it in injected_parts
                if str(cur.get("basis") or "").strip() != f"library:{entry_id}":
                    continue
            if pid in seen_part_ids:
                continue
            seen_part_ids.add(pid)
            entry_contributed = True
            injected_parts.append(
                {
                    "part_id": pid,
                    "label": part["label"],
                    "role": part["role"],
                    "expected_solids": part["expected_solids"],
                    "source": "inferred",
                    "basis": f"library:{entry_id}",
                    "entry_id": entry_id,
                    "entry_part_number": entry_pn,
                    "origin": part["origin"],
                }
            )

        if entry_contributed:
            for note_txt in _extract_inferred_notes(raw_notes, forbidden_nums):
                inferred_notes.append(
                    {
                        "entry_id": entry_id,
                        "entry_part_number": entry_pn,
                        "text": note_txt,
                    }
                )

    return {
        "entries": ref_entries,
        "injected_parts": injected_parts,
        "inferred_notes": inferred_notes,
        "conflicts": conflicts,
    }


def format_l2_reading_naming_hint(entry: dict[str, Any]) -> str:
    """Build a modeling-side-only naming hint listing old dimensions[].id names (ZERO numeric values)."""
    spec = entry.get("reading_spec") if isinstance(entry, dict) else None
    if not isinstance(spec, dict):
        return ""
    dim_ids = [
        str(d.get("id") or "").strip()
        for d in (spec.get("dimensions") or [])
        if isinstance(d, dict) and str(d.get("id") or "").strip()
    ]
    if not dim_ids:
        return ""
    id_list = "、".join(f"`{did}`" for did in dict.fromkeys(dim_ids))
    return "\n".join(
        [
            f"【正式库 L2 尺寸命名提示（仅复用 ID 命名，严禁照搬旧数值）· 参考条目 #{entry.get('id')}（料号 {entry.get('part_number') or ''}）】",
            f"若本次新版图纸中存在与旧版相同物理意义的尺寸，请优先沿用以下 `dimensions[].id` 命名以减少差异清单改名噪声（所有数值与公差必须严格以本次图纸为准）：{id_list}。",
        ]
    )


def format_l2_modeling_context(
    entry: dict[str, Any],
    old_job_code: str,
    spec_diff: dict[str, Any],
) -> str:
    lines = [
        f"【正式库 L2 同料号基线参考 · 条目 #{entry['id']}（料号 {entry['part_number']}，版次 {entry.get('drawing_version') or '未标注'}）】",
        "本次为同料号的新版图纸。请以旧版已审核建模脚本为基础，严格按下方差异清单与本次冻结读图规格修改，禁止照搬已变更的旧尺寸：",
        "--- 与正式库条目的规格差异清单 ---",
    ]
    summary = spec_diff.get("summary_lines") or []
    if summary:
        for s in summary:
            lines.append(f"- {s}")
    else:
        lines.append("- 结构化规格项无明显数值差异，请核对图纸局部外形与技术要求是否有修订。")
    lines += [
        "--- 旧版已审核建模脚本（仅作修改基线） ---",
        "```python",
        old_job_code.strip(),
        "```",
    ]
    return "\n".join(lines)


def format_l3_context(l3_ref: dict[str, Any], *, phase: str = "modeling") -> str:
    injected = l3_ref.get("injected_parts") or []
    if not injected:
        return ""
    entry_labels = ", ".join(f"#{e['id']}({e['part_number']})" for e in (l3_ref.get("entries") or []))
    header = (
        f"【正式库 L3 同系列结构参考（仅内部/推断部件，非图纸标注尺寸）· 参考条目 {entry_labels}】"
    )
    lines = [
        header,
        "以下部件来自同系列已审核条目的内部推断结构参考（不含任何图纸标注数值或参考代码）；若与本次图纸存在冲突，必须以本次图纸为准：",
    ]
    for p in injected:
        lines.append(
            f"- `{p['part_id']}` ({p['label']}) | role=`{p['role']}` | expected_solids={p['expected_solids']} | source=`inferred` | basis=`{p['basis']}`"
        )
    notes = l3_ref.get("inferred_notes") or []
    if notes:
        lines.append("同系列内部结构补全说明（已去除具体尺寸数值，仅作结构组成参考）：")
        for n in notes:
            lines.append(f"- [参考正式库 #{n['entry_id']}] {n['text']}")
    if phase == "reading":
        lines.append("如采纳上述同系列内部推断部件，请在 `parts` 中标注 `source='inferred'` 与对应 `basis`（如 `library:N`）；严禁将任何参考内容标为 `drawing`。")
    else:
        lines.append("如采纳上述同系列内部推断部件，请在 `PART_MANIFEST` 中补齐对应内部件，并在 `NOTES` 中注明「图纸未示，按常识补全（参考正式库 #N）：…」；所有尺寸必须严格按本次图纸或物理几何推导。")
    return "\n".join(lines)


def render_library_report_section(
    library_mode: str | None,
    library_refs: dict[str, Any] | None,
) -> tuple[str | None, list[str]]:
    """Return `(first_line_banner, section_lines)` for `render_acceptance_report`."""
    if not library_mode or not isinstance(library_refs, dict):
        return None, []
    mode = str(library_mode).lower().strip()
    entries = library_refs.get("entries") or []
    if mode == "l1" and entries:
        e = entries[0]
        approver = e.get("approved_by_login") or e.get("approved_by") or "未知"
        approved_date = str(e.get("approved_at") or "")[:10] or "未知日期"
        banner = f"> 复用正式库条目 #{e['id']}（审核人：{approver}，日期：{approved_date}）"
        sec = [
            "",
            "## 正式库",
            "",
            f"- 复用模式：`L1 精确复用`（零模型调用，直接复用已审核交付物）",
            f"- 复用条目：正式库 `#{e['id']}`（料号 `{e.get('part_number')}`，版次 `{e.get('drawing_version') or '—'}`，审核人 `{approver}`，日期 `{approved_date}`）",
        ]
        return banner, sec

    if mode == "l2" and entries:
        e = entries[0]
        diff_lines = (library_refs.get("diff") or {}).get("summary_lines") or []
        sec = [
            "",
            "## 正式库",
            "",
            f"- 复用模式：`L2 同料号新版本`（基于正式库 `#{e['id']}` 旧脚本修改）",
            f"- 相对正式库 #{e['id']} 的变化项：",
        ]
        if diff_lines:
            for dline in diff_lines:
                sec.append(f"  - {dline}")
        else:
            sec.append("  - 规格主项无数值差异，已按新版图纸重新建模并独立验收。")
        return None, sec

    if mode == "l3":
        entry_txt = "、".join(f"#{e['id']}（{e.get('part_number')}）" for e in entries) or "无"
        injected = library_refs.get("injected_parts") or []
        inferred_notes = library_refs.get("inferred_notes") or []
        conflicts = library_refs.get("conflicts") or []
        sec = [
            "",
            "## 正式库",
            "",
            f"- 复用模式：`L3 同系列参考`（系列键 `{library_refs.get('series_key') or '—'}`，参考条目：{entry_txt}）",
        ]
        if injected:
            sec.append("- 参考的推断部件（均标记 `source=inferred`）：")
            for p in injected:
                sec.append(f"  - `{p['part_id']}` {p.get('label') or ''}（`basis={p.get('basis')}`，模型推断 · 参考正式库 #{p.get('entry_id')}）")
        if inferred_notes:
            sec.append("- 参考的内部结构说明（仅结构描述，不含尺寸值）：")
            for n in inferred_notes:
                sec.append(f"  - 参考正式库 #{n.get('entry_id')}：{n.get('text')}")
        if conflicts:
            sec.append(f"- 以下 {len(conflicts)} 项正式库参考与本次图纸冲突，已按图纸为准忽略参考：")
            for c in conflicts:
                sec.append(f"  - {c.get('detail') or c.get('part_id')}")
        return None, sec

    return None, []


def build_library_eval_case(
    entry: dict[str, Any],
    reading_spec: dict[str, Any],
    review_diff: dict[str, Any] | None,
    *,
    filename: str,
    approver_login: str,
    user_hint: str | None = None,
) -> dict[str, Any] | None:
    """Convert one active approved library entry into `eval/cases` JSON format.
    Excludes the 5 blind holdout SHAs and keeps ONLY:
      - `source='drawing'` items verified consistent by blind review
      - `source='user_confirmed'` items
    """
    if str(entry.get("status") or "active") != "active":
        return None
    sha_hex = str(entry.get("drawing_sha256") or "").lower().strip()
    if not sha_hex or is_holdout_drawing_sha(sha_hex):
        return None
    if not isinstance(reading_spec, dict):
        return None

    consistent_ids: set[str] = set()
    if isinstance(review_diff, dict):
        for diff_item in review_diff.get("item_diffs") or []:
            if isinstance(diff_item, dict) and diff_item.get("status") == "consistent" and diff_item.get("id"):
                consistent_ids.add(str(diff_item["id"]))

    parts_by_id = {
        str(p["part_id"]): p
        for p in (reading_spec.get("parts") or [])
        if isinstance(p, dict) and p.get("part_id")
    }

    def _part_keywords(ref: Any) -> tuple[list[str], list[str] | None]:
        if ref == "*" or ref is None:
            return ["*"], None
        ref_list = [ref] if isinstance(ref, str) else [str(x) for x in ref if str(x or "").strip()]
        if not ref_list or ref_list == ["*"]:
            return ["*"], None
        kws: list[str] = []
        pids: list[str] = []
        for r in ref_list:
            pids.append(r)
            kws.append(r)
            lbl = str((parts_by_id.get(r) or {}).get("label") or "").strip()
            if lbl and lbl not in kws:
                kws.append(lbl)
        return kws, pids

    exported_items: list[dict[str, Any]] = []
    for dim in reading_spec.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        measure = str(dim.get("measure") or "manual").strip()
        if measure not in _MEASURABLE_KINDS:
            continue
        src = str(dim.get("source") or "").strip()
        did = str(dim.get("id") or "").strip()
        if not did:
            continue
        if src == "drawing":
            if did not in consistent_ids:
                continue
        elif src == "user_confirmed":
            pass
        else:
            continue

        kind = "extent" if measure == "single_solid_extent" else measure
        kws, pids = _part_keywords(dim.get("of"))
        item_out: dict[str, Any] = {
            "id": did,
            "desc": str(dim.get("desc") or did),
            "kind": kind,
            "parts": kws,
            "source": "drawing",
            "origin_source": src,
            "where": f"第{int(dim.get('page') or 1)}页",
            "review": {
                "status": "consistent",
                "note": "user_confirmed" if src == "user_confirmed" else "blind_review_consistent",
            },
        }
        if pids:
            item_out["part_ids"] = pids
        if kind in ("extent", "count", "pitch"):
            item_out["value"] = dim.get("value")
        if kind in ("extent", "pitch"):
            raw_tol = dim.get("tol") or [0.0, 0.0]
            if isinstance(raw_tol, list) and len(raw_tol) == 2:
                tol_scalar = max(abs(float(raw_tol[0])), abs(float(raw_tol[1])))
            else:
                tol_scalar = abs(float(raw_tol or 0.0))
            item_out["tol"] = tol_scalar if tol_scalar > 0 else 0.5
        if kind == "extent":
            item_out["rank"] = dim.get("rank") or "max"
        if kind == "touch":
            to_kws, to_pids = _part_keywords(dim.get("to"))
            item_out["to"] = to_kws
            if to_pids:
                item_out["to_part_ids"] = to_pids
        exported_items.append(item_out)

    approved_raw = entry.get("approved_at")
    if hasattr(approved_raw, "strftime"):
        approved_date = approved_raw.strftime("%Y-%m-%d")
    else:
        approved_date = str(approved_raw or "")[:10] or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    pn = str(entry.get("part_number") or "").strip()
    case_id = re.sub(r"[^a-z0-9._-]+", "-", pn.lower()).strip("-") or f"lib-{entry.get('id')}"
    return {
        "id": f"lib-{entry.get('id')}-{case_id}"[:80],
        "library_entry_id": int(entry["id"]),
        "drawing_sha256": sha_hex,
        "filename": filename,
        "hint": user_hint,
        "part_numbers": [pn] if pn else [],
        "verified_by": f"library-approval:{approver_login}@{approved_date}",
        "notes": [f"自动导出自正式库条目 #{entry['id']}（审核人 {approver_login}，日期 {approved_date}）"],
        "items": exported_items,
    }


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _iso_utc(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="seconds") + "Z" if hasattr(value, "isoformat") else str(value)


def _one(conn, sql: str, **params):
    from sqlalchemy import text

    return conn.execute(text(sql), params).mappings().first()


def _rows(conn, sql: str, **params):
    from sqlalchemy import text

    return list(conn.execute(text(sql), params).mappings())


def _read_json_blob(conn, sha: bytes | None) -> dict[str, Any] | None:
    if not sha:
        return None
    from app.m1_sample import checked_blob

    item = _one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=sha)
    if not item or item["body"] is None:
        return None
    raw = checked_blob(item["body"], sha)
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _read_text_blob(conn, sha: bytes | None) -> str | None:
    if not sha:
        return None
    from app.m1_sample import checked_blob

    item = _one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=sha)
    if not item or item["body"] is None:
        return None
    return checked_blob(item["body"], sha).decode("utf-8", errors="replace")


def list_series_rules(conn) -> list[dict[str, Any]]:
    found = _rows(
        conn,
        """SELECT r.id, r.pattern, r.series_key, r.note, r.created_by, r.created_at,
                  u.login AS created_by_login
           FROM library_series_rule r
           LEFT JOIN app_user u ON u.id = r.created_by
           ORDER BY r.id ASC""",
    )
    return [
        {
            "id": int(r["id"]),
            "pattern": r["pattern"],
            "series_key": r["series_key"],
            "note": r["note"],
            "created_by": int(r["created_by"]),
            "created_by_login": r.get("created_by_login") or "",
            "created_at": _iso_utc(r["created_at"]),
        }
        for r in found
    ]


def record_correction_logs(
    conn,
    *,
    task_id: int,
    drawing_sha: bytes,
    part_number: str | None,
    drawing_version: str | None,
    trigger: str,
    entries: list[dict[str, Any]],
    operator_id: int,
) -> int:
    if not entries:
        return 0
    from sqlalchemy import text

    inserted = 0
    for item in entries:
        conn.execute(
            text(
                """INSERT INTO reading_correction_log
                   (task_id, drawing_sha, part_number, drawing_version, `trigger`, field_path,
                    before_json, after_json, page, bbox, reason, operator_id, created_at)
                   VALUES (:task_id, :dsha, :pn, :dver, :trig, :fpath,
                           :before_j, :after_j, :page, :bbox, :reason, :op_id, UTC_TIMESTAMP(6))"""
            ),
            {
                "task_id": int(task_id),
                "dsha": bytes(drawing_sha),
                "pn": (part_number or None),
                "dver": (drawing_version or None),
                "trig": trigger,
                "fpath": str(item.get("field_path") or "unknown")[:255],
                "before_j": json.dumps(item["before"], ensure_ascii=False) if item.get("before") is not None else None,
                "after_j": json.dumps(item["after"], ensure_ascii=False) if item.get("after") is not None else None,
                "page": int(item["page"]) if item.get("page") is not None else None,
                "bbox": json.dumps(item["bbox"], ensure_ascii=False) if item.get("bbox") is not None else None,
                "reason": str(item["reason"])[:2000] if item.get("reason") else None,
                "op_id": int(operator_id),
            },
        )
        inserted += 1
    return inserted


def match_l1_entry(
    conn,
    drawing_sha: bytes,
    *,
    user_hint: str | None = None,
    user_notes: str | None = None,
    attachment_count: int = 0,
    bypass_library: bool = False,
) -> dict[str, Any] | None:
    """Attempt exact L1 match before reading. Returns full library entry row if eligible, else None."""
    if bypass_library:
        return None
    if (user_notes or "").strip() or int(attachment_count or 0) > 0:
        return None
    candidates = _rows(
        conn,
        """SELECT e.*, u.login AS approved_by_login, v.html_check, v.step_check, v.basis_sha, v.snapshot_sha,
                  v.checklist_sha AS ver_checklist_sha, v.geometry_sha AS ver_geometry_sha,
                  v.html_sha AS ver_html_sha, v.step_sha AS ver_step_sha, v.report_sha AS ver_report_sha,
                  dr.title AS source_title, dr.review_diff_sha AS source_review_diff_sha,
                  dr.model_name AS source_model_name, dr.reading_version AS source_reading_version
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           LEFT JOIN m2_version v ON v.id = e.version_id
           LEFT JOIN dynamic_run dr ON dr.task_id = e.source_task_id
           WHERE e.drawing_sha = :dsha AND e.status = 'active'
           ORDER BY e.id DESC""",
        dsha=bytes(drawing_sha),
    )
    if not candidates:
        return None

    hint_norm = normalize_part_number(user_hint).upper()
    matched: dict[str, Any] | None = None
    if hint_norm:
        for cand in candidates:
            if normalize_part_number(cand["part_number"]).upper() == hint_norm:
                matched = dict(cand)
                break
    else:
        if len(candidates) == 1:
            matched = dict(candidates[0])

    if not matched:
        return None
    if not is_pipeline_signature_compatible(matched.get("pipeline_signature")):
        return None
    return matched


def match_l2_entry(conn, part_number: str | None, drawing_sha: bytes) -> dict[str, Any] | None:
    pn = normalize_part_number(part_number)
    if not pn or has_wildcard_part_number(pn):
        return None
    found = _one(
        conn,
        """SELECT e.*, u.login AS approved_by_login
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           WHERE e.part_number = :pn AND e.drawing_sha <> :dsha AND e.status = 'active'
           ORDER BY e.id DESC LIMIT 1""",
        pn=pn,
        dsha=bytes(drawing_sha),
    )
    if not found:
        return None
    entry = dict(found)
    entry["reading_spec"] = _read_json_blob(conn, entry["reading_sha"])
    entry["job_code"] = _read_text_blob(conn, entry["job_code_sha"]) or ""
    return entry


def match_l2_entry_for_reading(
    conn,
    *,
    user_hint: str | None,
    filename: str | None,
    drawing_sha: bytes,
) -> dict[str, Any] | None:
    """Pre-reading L2 lookup (used ONLY for modeling-side dimension ID naming hints)."""
    if user_hint:
        direct = match_l2_entry(conn, user_hint, drawing_sha)
        if direct is not None:
            return direct
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].strip()
    if len(stem) < 4:
        return None
    stem_upper = stem.upper()
    candidates = _rows(
        conn,
        """SELECT e.*, u.login AS approved_by_login
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           WHERE e.drawing_sha <> :dsha AND e.status = 'active'
           ORDER BY LENGTH(e.part_number) DESC, e.id DESC
           LIMIT 200""",
        dsha=bytes(drawing_sha),
    )
    for cand in candidates:
        pn = normalize_part_number(cand.get("part_number")).upper()
        if len(pn) < 4:
            continue
        if stem_upper == pn or (
            stem_upper.startswith(pn) and len(stem_upper) > len(pn) and stem_upper[len(pn)] in ("-", "_", ".", " ", "(")
        ):
            entry = dict(cand)
            entry["reading_spec"] = _read_json_blob(conn, entry["reading_sha"])
            return entry
    return None


def match_l3_entries(
    conn,
    series_key: str | None,
    *,
    exclude_drawing_sha: bytes | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    skey = str(series_key or "").strip()
    if not skey:
        return []
    excl_sql = "AND e.drawing_sha <> :dsha" if exclude_drawing_sha else ""
    params: dict[str, Any] = {"skey": skey, "lim": max(1, min(int(limit), 5))}
    if exclude_drawing_sha:
        params["dsha"] = bytes(exclude_drawing_sha)
    found = _rows(
        conn,
        f"""SELECT e.*, u.login AS approved_by_login
            FROM library_entry e
            LEFT JOIN app_user u ON u.id = e.approved_by
            WHERE e.series_key = :skey AND e.status = 'active' {excl_sql}
            ORDER BY e.id DESC LIMIT :lim""",
        **params,
    )
    out: list[dict[str, Any]] = []
    for r in found:
        item = dict(r)
        if is_holdout_drawing_sha(item.get("drawing_sha")):
            continue
        item["reading_spec"] = _read_json_blob(conn, item["reading_sha"])
        item["validation"] = _read_json_blob(conn, item.get("validation_sha"))
        has_pm = isinstance(item["validation"], dict) and bool(item["validation"].get("part_manifest"))
        has_notes = isinstance(item["validation"], dict) and bool(item["validation"].get("notes"))
        if not (has_pm and has_notes):
            item["job_code"] = _read_text_blob(conn, item.get("job_code_sha"))
        out.append(item)
    return out


def serialize_library_entry(row: dict[str, Any]) -> dict[str, Any]:
    review_duration_s: int | None = None
    if row.get("approved_at") and row.get("published_at"):
        try:
            delta = row["approved_at"] - row["published_at"]
            review_duration_s = max(0, int(delta.total_seconds()))
        except Exception:
            review_duration_s = None
    return {
        "id": int(row["id"]),
        "part_number": row["part_number"],
        "series_key": row.get("series_key"),
        "drawing_sha256": bytes(row["drawing_sha"]).hex() if isinstance(row.get("drawing_sha"), (bytes, bytearray)) else row.get("drawing_sha256"),
        "drawing_version": row.get("drawing_version"),
        "source_task_id": int(row["source_task_id"]),
        "version_id": int(row["version_id"]),
        "filename": row.get("filename"),
        "title": row.get("title"),
        "pipeline_signature": row["pipeline_signature"],
        "status": row["status"],
        "approved_by": int(row["approved_by"]),
        "approved_by_login": row.get("approved_by_login") or "",
        "approved_at": _iso_utc(row.get("approved_at")),
        "approval_note": row.get("approval_note"),
        "review_duration_seconds": review_duration_s,
        "revoked_by": int(row["revoked_by"]) if row.get("revoked_by") is not None else None,
        "revoked_by_login": row.get("revoked_by_login") or None,
        "revoked_at": _iso_utc(row.get("revoked_at")),
        "revoke_reason": row.get("revoke_reason"),
    }


def get_active_library_entry_for_task(conn, task_id: int) -> dict[str, Any] | None:
    found = _one(
        conn,
        """SELECT e.*, u.login AS approved_by_login, v.published_at, s.filename, r.title
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           LEFT JOIN m2_version v ON v.id = e.version_id
           LEFT JOIN product_task t ON t.id = e.source_task_id
           LEFT JOIN source_file s ON s.id = t.source_id
           LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
           WHERE e.source_task_id = :tid AND e.status = 'active'
           ORDER BY e.id DESC LIMIT 1""",
        tid=int(task_id),
    )
    return serialize_library_entry(dict(found)) if found else None


def build_approval_preview(conn, task_id: int) -> dict[str, Any]:
    from fastapi import HTTPException
    from app.item_reviews import load_item_reviews, review_summary, revision_token

    task = _one(
        conn,
        """SELECT t.id AS task_id, t.state AS task_state, s.sha AS drawing_sha, s.filename,
                  r.part_number, r.title, r.reading_sha, r.review_diff_sha, r.validation_sha, r.job_code_sha,
                  v.id AS version_id, v.state AS version_state, v.published_at,
                  v.version, v.geometry_revision, v.geometry_sha, v.checklist_sha
           FROM product_task t
           JOIN source_file s ON s.id = t.source_id
           JOIN dynamic_run r ON r.task_id = t.id
           LEFT JOIN m2_version v ON v.task_id = t.id
           WHERE t.id = :tid AND t.deleted_at IS NULL""",
        tid=int(task_id),
    )
    if not task:
        raise HTTPException(404, "任务不存在")
    reading_spec = _read_json_blob(conn, task.get("reading_sha"))
    review_diff = _read_json_blob(conn, task.get("review_diff_sha"))
    validation = _read_json_blob(conn, task.get("validation_sha"))
    warnings = count_review_warnings(validation, reading_spec, review_diff)
    vid = task["version_id"]
    reviews = load_item_reviews(conn, {vid: revision_token(task)})[vid] if vid else {}
    rules = list_series_rules(conn)
    pn = normalize_part_number(task.get("part_number"))
    suggested_series = derive_series_key(pn, reading_spec=reading_spec, review_diff=review_diff, rules=rules) if pn else None
    suggested_version = extract_drawing_version(reading_spec)
    is_holdout = is_holdout_drawing_sha(task["drawing_sha"])

    block_reason: str | None = None
    if task["task_state"] != "published" or not task.get("version_id") or task.get("version_state") != "published":
        block_reason = "仅已发布（published）的任务可以纳入正式库"
    elif not pn:
        block_reason = "任务缺少具体料号，无法纳入正式库"
    elif has_wildcard_part_number(pn):
        block_reason = f"料号「{pn}」含 X 或 * 通配符，必须是具体料号才能纳入正式库"
    elif is_holdout:
        block_reason = "该图纸属于盲测保留集，禁止纳入正式库"
    elif not task.get("reading_sha") or not task.get("job_code_sha"):
        block_reason = "任务缺少读图规格或建模脚本，无法纳入正式库"

    existing_active = None
    if pn:
        ex = _one(
            conn,
            """SELECT e.id, e.part_number, e.drawing_version, e.approved_at, u.login AS approved_by_login
               FROM library_entry e
               LEFT JOIN app_user u ON u.id = e.approved_by
               WHERE e.part_number = :pn AND e.drawing_sha = :dsha AND e.status = 'active'
               LIMIT 1""",
            pn=pn,
            dsha=bytes(task["drawing_sha"]),
        )
        if ex:
            existing_active = {
                "id": int(ex["id"]),
                "part_number": ex["part_number"],
                "drawing_version": ex["drawing_version"],
                "approved_by_login": ex.get("approved_by_login") or "",
                "approved_at": _iso_utc(ex["approved_at"]),
            }

    return {
        "task_id": int(task_id),
        "part_number": pn or None,
        "drawing_sha256": bytes(task["drawing_sha"]).hex(),
        "suggested_drawing_version": suggested_version,
        "suggested_series_key": suggested_series,
        "manual_required_count": warnings["manual_required"],
        "item_review_summary": review_summary((validation or {}).get("independent_verification"), reviews),
        "unconfirmed_conflict_count": warnings["unconfirmed_conflicts"],
        "is_holdout": is_holdout,
        "can_approve": block_reason is None,
        "block_reason": block_reason,
        "existing_active_entry": existing_active,
    }


def approve_task_to_library(
    conn,
    task_id: int,
    user_id: int,
    *,
    drawing_version: str | None = None,
    series_key: str | None = None,
    approval_note: str | None = None,
    replace_existing: bool = False,
) -> dict[str, Any]:
    from fastapi import HTTPException
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    task = _one(
        conn,
        """SELECT t.id AS task_id, t.state AS task_state, s.sha AS drawing_sha, s.filename,
                  r.part_number, r.title, r.reading_sha, r.review_diff_sha, r.validation_sha, r.job_code_sha,
                  v.id AS version_id, v.state AS version_state, v.published_at,
                  v.html_sha, v.step_sha, v.report_sha, v.geometry_sha, v.checklist_sha
           FROM product_task t
           JOIN source_file s ON s.id = t.source_id
           JOIN dynamic_run r ON r.task_id = t.id
           LEFT JOIN m2_version v ON v.task_id = t.id
           WHERE t.id = :tid AND t.deleted_at IS NULL
           FOR UPDATE""",
        tid=int(task_id),
    )
    if not task:
        raise HTTPException(404, "任务不存在")
    if task["task_state"] != "published" or not task.get("version_id") or task.get("version_state") != "published":
        raise HTTPException(422, "仅已发布（published）的任务可以纳入正式库")

    try:
        pn = validate_concrete_part_number(task.get("part_number"))
    except ValueError as err:
        raise HTTPException(422, str(err)) from err

    dsha = bytes(task["drawing_sha"])
    if is_holdout_drawing_sha(dsha):
        raise HTTPException(422, "该图纸属于盲测保留集，禁止纳入正式库")
    if not task.get("reading_sha") or not task.get("job_code_sha"):
        raise HTTPException(422, "该任务缺少完整的读图规格或建模脚本，无法纳入正式库")

    reading_spec = _read_json_blob(conn, task["reading_sha"])
    review_diff = _read_json_blob(conn, task.get("review_diff_sha"))
    rules = list_series_rules(conn)

    auto_series = derive_series_key(pn, reading_spec=reading_spec, review_diff=review_diff, rules=rules)
    auto_version = extract_drawing_version(reading_spec)

    final_series = (str(series_key).strip()[:160] or None) if series_key is not None else auto_series
    final_version = (str(drawing_version).strip()[:64] or None) if drawing_version is not None else auto_version
    final_note = (str(approval_note).strip()[:2000] or None) if approval_note is not None else None

    existing = _one(
        conn,
        """SELECT id FROM library_entry
           WHERE part_number = :pn AND drawing_sha = :dsha AND status = 'active'
           FOR UPDATE""",
        pn=pn,
        dsha=dsha,
    )
    replaced_id: int | None = None
    if existing:
        if not replace_existing:
            raise HTTPException(
                422,
                f"同一料号与图纸下已存在生效中的正式库条目 #{existing['id']}，请确认替换旧条目",
            )
        replaced_id = int(existing["id"])
        conn.execute(
            text(
                """UPDATE library_entry
                   SET status = 'revoked', revoked_by = :uid, revoked_at = UTC_TIMESTAMP(6),
                       revoke_reason = :reason
                   WHERE id = :id"""
            ),
            {"uid": int(user_id), "reason": f"被任务 #{task_id} 的新入库条目替换", "id": replaced_id},
        )
        record_correction_logs(
            conn,
            task_id=task_id,
            drawing_sha=dsha,
            part_number=pn,
            drawing_version=final_version,
            trigger="library_revoke",
            entries=[
                {
                    "field_path": "library_entry.status",
                    "before": {"status": "active", "entry_id": replaced_id},
                    "after": {"status": "revoked", "entry_id": replaced_id, "replaced_by_task_id": task_id},
                    "reason": f"被任务 #{task_id} 的新入库条目替换",
                }
            ],
            operator_id=user_id,
        )

    pipe_sig = get_pipeline_signature()
    try:
        entry_id = conn.execute(
            text(
                """INSERT INTO library_entry
                   (part_number, series_key, drawing_sha, drawing_version,
                    source_task_id, version_id, reading_sha, job_code_sha,
                    html_sha, step_sha, report_sha, geometry_sha, validation_sha,
                    pipeline_signature, status, approved_by, approved_at, approval_note)
                   VALUES (:pn, :skey, :dsha, :dver,
                           :tid, :vid, :rsha, :jsha,
                           :hsha, :ssha, :rpsha, :gsha, :vsha,
                           :psig, 'active', :uid, UTC_TIMESTAMP(6), :note)"""
            ),
            {
                "pn": pn,
                "skey": final_series,
                "dsha": dsha,
                "dver": final_version,
                "tid": int(task_id),
                "vid": int(task["version_id"]),
                "rsha": bytes(task["reading_sha"]),
                "jsha": bytes(task["job_code_sha"]),
                "hsha": bytes(task["html_sha"]) if task.get("html_sha") else None,
                "ssha": bytes(task["step_sha"]) if task.get("step_sha") else None,
                "rpsha": bytes(task["report_sha"]) if task.get("report_sha") else None,
                "gsha": bytes(task["geometry_sha"]) if task.get("geometry_sha") else None,
                "vsha": bytes(task["validation_sha"] or task["checklist_sha"]) if (task.get("validation_sha") or task.get("checklist_sha")) else None,
                "psig": pipe_sig,
                "uid": int(user_id),
                "note": final_note,
            },
        ).lastrowid
    except IntegrityError as err:
        raise HTTPException(422, "同一料号与图纸下已存在生效中的正式库条目，请刷新后重试或选择替换旧条目") from err

    # Record correction log if reviewer left approval_note or manually adjusted metadata
    rev_logs: list[dict[str, Any]] = []
    if final_note:
        rev_logs.append(
            {
                "field_path": "approval_note",
                "before": None,
                "after": {"approval_note": final_note, "entry_id": int(entry_id)},
                "reason": final_note,
            }
        )
    if drawing_version is not None and final_version != auto_version:
        rev_logs.append(
            {
                "field_path": "drawing_version",
                "before": {"drawing_version": auto_version},
                "after": {"drawing_version": final_version},
                "reason": final_note or "入库时人工修正图纸版次",
            }
        )
    if series_key is not None and final_series != auto_series:
        rev_logs.append(
            {
                "field_path": "series_key",
                "before": {"series_key": auto_series},
                "after": {"series_key": final_series},
                "reason": final_note or "入库时人工修正系列键",
            }
        )
    if rev_logs:
        record_correction_logs(
            conn,
            task_id=task_id,
            drawing_sha=dsha,
            part_number=pn,
            drawing_version=final_version,
            trigger="review_revision",
            entries=rev_logs,
            operator_id=user_id,
        )

    created = _one(
        conn,
        """SELECT e.*, u.login AS approved_by_login, v.published_at, s.filename, r.title
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           LEFT JOIN m2_version v ON v.id = e.version_id
           LEFT JOIN product_task t ON t.id = e.source_task_id
           LEFT JOIN source_file s ON s.id = t.source_id
           LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
           WHERE e.id = :id""",
        id=int(entry_id),
    )
    result = serialize_library_entry(dict(created))
    if replaced_id is not None:
        result["replaced_entry_id"] = replaced_id
    return result


def revoke_library_entry(conn, entry_id: int, user_id: int, reason: str) -> dict[str, Any]:
    from fastapi import HTTPException
    from sqlalchemy import text

    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise HTTPException(422, "撤回正式库条目必须填写原因")
    row = _one(conn, "SELECT * FROM library_entry WHERE id = :id FOR UPDATE", id=int(entry_id))
    if not row:
        raise HTTPException(404, "正式库条目不存在")
    if row["status"] == "revoked":
        raise HTTPException(409, "该正式库条目已处于撤回状态")
    conn.execute(
        text(
            """UPDATE library_entry
               SET status = 'revoked', revoked_by = :uid, revoked_at = UTC_TIMESTAMP(6),
                   revoke_reason = :reason
               WHERE id = :id"""
        ),
        {"uid": int(user_id), "reason": clean_reason[:2000], "id": int(entry_id)},
    )
    record_correction_logs(
        conn,
        task_id=int(row["source_task_id"]),
        drawing_sha=bytes(row["drawing_sha"]),
        part_number=row["part_number"],
        drawing_version=row.get("drawing_version"),
        trigger="library_revoke",
        entries=[
            {
                "field_path": "library_entry.status",
                "before": {"status": "active", "entry_id": int(entry_id)},
                "after": {"status": "revoked", "entry_id": int(entry_id)},
                "reason": clean_reason[:2000],
            }
        ],
        operator_id=user_id,
    )
    updated = _one(
        conn,
        """SELECT e.*, au.login AS approved_by_login, ru.login AS revoked_by_login,
                  v.published_at, s.filename, r.title
           FROM library_entry e
           LEFT JOIN app_user au ON au.id = e.approved_by
           LEFT JOIN app_user ru ON ru.id = e.revoked_by
           LEFT JOIN m2_version v ON v.id = e.version_id
           LEFT JOIN product_task t ON t.id = e.source_task_id
           LEFT JOIN source_file s ON s.id = t.source_id
           LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
           WHERE e.id = :id""",
        id=int(entry_id),
    )
    return serialize_library_entry(dict(updated))


def export_active_library_cases(conn) -> list[dict[str, Any]]:
    found = _rows(
        conn,
        """SELECT e.*, u.login AS approved_by_login, s.filename, r.review_diff_sha, r.user_hint
           FROM library_entry e
           LEFT JOIN app_user u ON u.id = e.approved_by
           LEFT JOIN product_task t ON t.id = e.source_task_id
           LEFT JOIN source_file s ON s.id = t.source_id
           LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
           WHERE e.status = 'active'
           ORDER BY e.id ASC""",
    )
    cases: list[dict[str, Any]] = []
    for row in found:
        dsha_hex = bytes(row["drawing_sha"]).hex()
        if is_holdout_drawing_sha(dsha_hex):
            continue
        spec = _read_json_blob(conn, row["reading_sha"])
        if not spec:
            continue
        rdiff = _read_json_blob(conn, row.get("review_diff_sha"))
        case = build_library_eval_case(
            {
                "id": int(row["id"]),
                "part_number": row["part_number"],
                "drawing_sha256": dsha_hex,
                "status": row["status"],
                "approved_at": row["approved_at"],
            },
            spec,
            rdiff,
            filename=row.get("filename") or f"{row['part_number']}.pdf",
            approver_login=row.get("approved_by_login") or str(row["approved_by"]),
            user_hint=row.get("user_hint"),
        )
        if case is not None:
            cases.append(case)
    return cases
