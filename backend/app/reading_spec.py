"""Versioned reading-spec normalization, coordinate calibration, and deterministic consistency checks."""

from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

from app.drawing_input import PreparedDrawing, _normalize_bbox, calibrate_bbox

PART_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")

VALID_PART_ROLES = frozenset(
    {
        "outer_shell",
        "metal_shell",
        "insulator",
        "pin",
        "conductor",
        "cable_jacket",
        "cable_core",
        "shield",
        "seal",
        "sleeve",
        "fastener",
        "plate",
        "other",
    }
)

VALID_SOURCES = frozenset({"drawing", "user_confirmed", "user_supplied", "external", "inferred", "rule"})
_USER_REF_RE = re.compile(r"^(?:notes|attachment:[1-9]\d*)$")
_EXT_REF_RE = re.compile(r"^ext:[1-9]\d*$")
_PART_BASIS_RE = re.compile(r"^library:[1-9]\d*$")
VALID_MEASURES = frozenset(
    {
        "extent",
        "single_solid_extent",
        "count",
        "pitch",
        "exists",
        "touch",
        "face_offset",
        "gap",
        "hole_diameter",
        "hole_pitch",
        "hole_to_face",
        "solid_span",
        "manual",
        "not_applicable",
    }
)
NEW_MEASURES = frozenset(
    {"face_offset", "gap", "hole_diameter", "hole_pitch", "hole_to_face", "solid_span"}
)
VALID_FACES = frozenset({"+x", "-x", "+y", "-y", "+z", "-z"})
VALID_AXES = frozenset({"x", "y", "z"})
VALID_SIGNED_AXES = frozenset({"x", "y", "z", "+x", "-x", "+y", "-y", "+z", "-z"})
VALID_HOLE_PITCH_MODES = frozenset({"adjacent", "span"})
VALID_HOLE_TO_FACE_SELECTS = frozenset({"nearest", "farthest", "all"})
VALID_MANUAL_CATEGORIES = frozenset(
    {"geometry", "wiring", "pcb_reference", "test", "compliance", "revision", "other"}
)
_OF_WHOLE_ALIASES = frozenset({"assembly", "all", "overall", "whole", "entire_assembly", "product"})
_PCB_ID_RE = re.compile(r"(?:^|_)pcb(?:_|$)|(?:^|_)land_pattern(?:_|$)|(?:^|_)footprint(?:_|$)", re.IGNORECASE)
_PCB_REFERENCE_KEYWORDS = (
    "pcb", "land pattern", "recommended layout", "pcb layout", "pcb footprint",
    "推荐开孔", "印制板布局", "印制板", "线路板布局", "线路板开孔",
    "焊盘", "方焊盘", "信号焊盘", "固定焊盘", "触点焊盘", "槽焊盘",
)
# Conservative entity-part conflict guard: items mentioning concrete model parts or
# drawing-wide tolerances/wiring must NOT be folded into pcb_reference.
_PCB_ENTITY_CONFLICT_KEYWORDS = (
    "壳体", "外壳", "本体", "基座", "绝缘座", "绝缘体", "塑胶",
    "焊脚", "焊尾", "引脚", "插针", "针尖", "中心针", "接触体", "端子",
    "固定脚", "固定焊片", "定位柱", "金属壳", "金属件", "屏蔽壳", "挡壁", "插口",
    "弹片", "平片", "弯片", "线材", "线束", "导体", "线缆", "螺母", "螺钉", "压盖", "密封圈",
    "导通", "通断", "针序", "针位", "接线", "线序", "原理图", "电路图",
    "标题栏", "一般线性公差", "线性通差", "一般角度公差", "角度栏",
    "内部形状", "内部走向", "实物核对", "配合高度", "轮廓度",
    "housing", "connector body", "pin length", "solder tail", "terminal", "metal shell", "contact pin",
)

_TEST_KEYWORDS = (
    "测试", "试验", "实测", "电测", "电性能", "耐压", "绝缘电阻", "绝缘阻抗",
    "接触电阻", "导通阻抗", "过渡电阻", "冲击电压", "拉力", "保持力", "插入力",
    "拔出力", "插拔", "摇摆", "盐雾", "机械寿命", "ip67", "ip68", "工作温度",
    "储存温度", "短路", "断路", "目检", "外观允收", "检验基准", "额定", "kgf",
    "mω", "mΩ",
)
_COMPLIANCE_KEYWORDS = (
    "rohs", "reach", "hsf", "ul94", "ccc", "环保", "合规", "材证", "材料",
    "材质", "镀层", "镀金", "镀锡", "表面处理", "阻燃", "包装", "装箱", "纸箱",
    "pe袋", "热封袋", "防水袋", "扎带", "扎丝", "盘尺寸", "标签", "标识", "线标",
    "印字", "gb/t", "iec", "ipc-whma", "来料", "黄铜", "pa66",
)
_REVISION_KEYWORDS = (
    "版次", "版本", "发行版", "受控", "文控", "标题栏", "订货号", "订货码",
    "选型", "变更", "母版", "图号", "料号", "dwg.no", "rev:", "sheet:", "系列标题",
)
_WIRING_KEYWORDS = (
    "接线", "线序", "针序", "线色", "芯色", "并线", "极性", "针位", "端位", "测通",
    "导通", "通路", "连通", "剥线", "汽剥", "上锡", "修剪", "剪净", "不接线",
    "开关通断", "pin1", "1→1", "火线", "零线", "地线", "屏蔽通路", "nc只表示",
    "nc", "线规", "awg",
)
_GEOMETRY_KEYWORDS = (
    "孔径", "孔距", "间距", "跨距", "中心距", "中心线", "轴线", "端面", "基准",
    "伸出", "外露", "偏移", "高度", "宽度", "厚度", "料厚", "长度", "总长",
    "外径", "内径", "直径", "半径", "螺纹", "牙距", "螺距", "倒角", "圆角",
    "台阶", "轮廓度", "焊脚", "焊尾", "针尖", "定位柱", "定位孔", "长圆孔",
    "插口", "焊盘", "pcb", "公差", "it11", "朝向", "同向", "截面积", "槽轮廓",
    "板边", "基座", "背壁", "吸取面", "插合", "尺寸", "外缘", "排距", "孔位",
    "针距", "扁销", "方焊盘",
)


def _has_concrete_part_of(of: Any) -> bool:
    if of is None:
        return False
    if isinstance(of, list):
        refs = [str(x or "").strip() for x in of if str(x or "").strip()]
        return any(r != "*" and r.lower() not in _OF_WHOLE_ALIASES for r in refs)
    s = str(of).strip()
    return bool(s) and s != "*" and s.lower() not in _OF_WHOLE_ALIASES


def _is_pcb_reference_fallback(
    text: str,
    item_id: str,
    *,
    is_dimension: bool,
    of: Any,
) -> bool:
    if _has_concrete_part_of(of):
        return False
    if any(k in text for k in _PCB_ENTITY_CONFLICT_KEYWORDS):
        return False
    if any(k in text for k in _PCB_REFERENCE_KEYWORDS):
        return True
    if is_dimension and item_id and _PCB_ID_RE.search(item_id):
        return True
    return False


def classify_manual_category(
    raw_category: Any,
    desc: str,
    reason: str = "",
    *,
    is_dimension: bool = False,
    value: Any = None,
    item_id: str = "",
    of: Any = None,
) -> str:
    """Normalize model-provided manual_category or fall back to deterministic keyword rules."""
    cand = str(raw_category or "").strip().lower()
    if cand in VALID_MANUAL_CATEGORIES:
        if cand == "pcb_reference" and _has_concrete_part_of(of):
            return "geometry"
        return cand

    text = f"{desc or ''} {reason or ''}".lower()
    if is_dimension:
        if _is_pcb_reference_fallback(text, str(item_id or ""), is_dimension=True, of=of):
            return "pcb_reference"
        if any(k in text for k in _GEOMETRY_KEYWORDS):
            return "geometry"
        if any(k in text for k in _WIRING_KEYWORDS):
            return "wiring"
        if any(k in text for k in _TEST_KEYWORDS):
            return "test"
        if any(k in text for k in _COMPLIANCE_KEYWORDS):
            return "compliance"
        if any(k in text for k in _REVISION_KEYWORDS):
            return "revision"
        if value is not None:
            return "geometry"
        return "other"

    if any(k in text for k in _TEST_KEYWORDS):
        return "test"
    if any(k in text for k in _COMPLIANCE_KEYWORDS):
        return "compliance"
    if any(k in text for k in _REVISION_KEYWORDS):
        return "revision"
    if any(k in text for k in _WIRING_KEYWORDS):
        return "wiring"
    if _is_pcb_reference_fallback(text, str(item_id or ""), is_dimension=False, of=of):
        return "pcb_reference"
    if any(k in text for k in _GEOMETRY_KEYWORDS):
        return "geometry"
    return "other"


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_tol(raw_tol: Any) -> list[float]:
    """Normalize scalar or asymmetric tolerance into [low, high] with low <= 0 <= high."""
    if raw_tol is None:
        return [0.0, 0.0]
    if isinstance(raw_tol, bool):
        raise ValueError("tol 不能为布尔值")
    if isinstance(raw_tol, (int, float)):
        val = float(raw_tol)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"tol 标量公差必须为非负有限数值，收到：{raw_tol!r}")
        if val == 0.0:
            return [0.0, 0.0]
        return [-val, val]
    if isinstance(raw_tol, (list, tuple)) and len(raw_tol) == 2:
        if any(isinstance(v, bool) for v in raw_tol):
            raise ValueError("tol 二元公差不能包含布尔值")
        try:
            low = float(raw_tol[0])
            high = float(raw_tol[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"tol 二元公差必须为数值：{raw_tol!r}") from exc
        if not (math.isfinite(low) and math.isfinite(high)) or low > 0.0 or high < 0.0:
            raise ValueError(f"tol 二元公差必须满足 low <= 0 <= high，收到：{raw_tol!r}")
        return [0.0 if low == 0.0 else low, 0.0 if high == 0.0 else high]
    raise ValueError(f"tol 格式非法：{raw_tol!r}")


def _validate_source(raw: Any, default: str = "drawing", ctx: str = "字段") -> str:
    val = str(raw or default).strip()
    if val not in VALID_SOURCES:
        raise ValueError(f"{ctx}.source 非法：{val!r}，允许值为 {sorted(VALID_SOURCES)}")
    return val


def _normalize_user_ref(raw: Any, source: str) -> str | None:
    if source != "user_supplied" or raw is None:
        return None
    val = str(raw).strip()
    if not val or not _USER_REF_RE.fullmatch(val):
        return None
    return val


def _normalize_ext_ref(raw: Any, source: str) -> str | None:
    if source != "external" or raw is None:
        return None
    val = str(raw).strip()
    if not val or not _EXT_REF_RE.fullmatch(val):
        return None
    return val


def _normalize_knowledge_gaps(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("reading_spec.knowledge_gaps 必须为数组")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"knowledge_gaps[{idx}] 必须为对象")
        gid = str(item.get("gap_id") or "").strip()
        topic = str(item.get("topic") or "").strip()
        why = str(item.get("why_needed") or "").strip()
        if not gid:
            raise ValueError(f"knowledge_gaps[{idx}].gap_id 不能为空")
        if gid in seen_ids:
            raise ValueError(f"knowledge_gaps 中存在重复 gap_id：{gid!r}")
        if not topic:
            raise ValueError(f"knowledge_gaps[{gid}].topic 不能为空")
        if not why:
            raise ValueError(f"knowledge_gaps[{gid}].why_needed 不能为空")
        seen_ids.add(gid)
        entry: dict[str, Any] = {
            "gap_id": gid[:64],
            "topic": topic[:160],
            "why_needed": why[:400],
        }
        pid = str(item.get("part_id") or "").strip()
        if pid:
            entry["part_id"] = pid[:64]
        out.append(entry)
    return out[:20]


def _normalize_part_basis(raw: Any, source: str, ctx: str) -> str | None:
    if raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return None
    if not _PART_BASIS_RE.fullmatch(val):
        raise ValueError(f"{ctx}.basis={val!r} 非法，允许格式为 library:<id>")
    if source != "inferred":
        return None
    return val


def _normalize_derived_from(raw: Any, ctx: str) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx}.derived_from 必须为对象 {{formula, inputs}}")
    formula = str(raw.get("formula") or "").strip()
    raw_inputs = raw.get("inputs")
    if not formula or not isinstance(raw_inputs, dict) or not raw_inputs:
        raise ValueError(f"{ctx}.derived_from 必须包含非空 formula 字符串与非空 inputs 字典")
    clean_inputs: dict[str, Any] = {}
    for k, v in raw_inputs.items():
        key = str(k or "").strip()
        if not key:
            raise ValueError(f"{ctx}.derived_from.inputs 键名不能为空")
        if isinstance(v, bool):
            raise ValueError(f"{ctx}.derived_from.inputs[{key!r}] 不能为布尔值")
        if isinstance(v, (int, float)):
            fval = float(v)
            if not math.isfinite(fval):
                raise ValueError(f"{ctx}.derived_from.inputs[{key!r}] 必须为有限数值")
            clean_inputs[key] = int(v) if isinstance(v, int) else fval
        elif isinstance(v, str) and v.strip():
            clean_inputs[key] = v.strip()
        else:
            raise ValueError(f"{ctx}.derived_from.inputs[{key!r}] 必须为数值或非空字符串")
    return {"formula": formula[:160], "inputs": clean_inputs}


def _page_info(drawing: PreparedDrawing | None, page: int) -> dict[str, Any]:
    if drawing is None or not drawing.pages:
        return {}
    if 1 <= page <= len(drawing.pages):
        return drawing.pages[page - 1]
    return {}


def _calibrate_entry(
    target_text: Any,
    approx_bbox: Any,
    page: int,
    source: str,
    drawing: PreparedDrawing | None,
) -> tuple[list[float] | None, str, str | None]:
    if source in ("user_supplied", "external"):
        return None, "not_applicable", None
    norm_approx = _normalize_bbox(approx_bbox)
    if source == "inferred" and norm_approx is None:
        return None, "not_applicable", None
    pinfo = _page_info(drawing, page)
    if target_text is None:
        return norm_approx, "low_confidence_vision", None
    return calibrate_bbox(
        target_text,
        norm_approx,
        pinfo.get("text_boxes") or [],
        text_kind=pinfo.get("text_kind") or "raster_or_outlined",
    )


def _normalize_ref_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        s = raw.strip()
        return [s] if s else []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x or "").strip()]
    return []


def _intervals_overlap(v1: float, t1: list[float], v2: float, t2: list[float], eps: float = 1e-6) -> bool:
    lo1, hi1 = v1 + t1[0], v1 + t1[1]
    lo2, hi2 = v2 + t2[0], v2 + t2[1]
    return max(lo1, lo2) <= min(hi1, hi2) + eps


def _run_consistency_checks(
    parts_by_id: dict[str, dict[str, Any]],
    dimensions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    dims_by_id = {d["id"]: d for d in dimensions}

    # 1. segment_sum_equals_overall
    seg_dims = [d for d in dimensions if d.get("segment_ids")]
    seg_failures = 0
    for d in seg_dims:
        sids = d["segment_ids"]
        missing = [sid for sid in sids if sid not in dims_by_id]
        if missing:
            seg_failures += 1
            msg = f"{d['id']} 引用了不存在的分段尺寸：{', '.join(missing)}"
            checks.append({"id": f"C_SEG_{d['id']}", "rule": "segment_sum_equals_overall", "status": "fail", "detail": msg})
            conflicts.append({"id": d["id"], "kind": "consistency", "rule": "segment_sum_equals_overall", "detail": msg})
            continue
        segs = [dims_by_id[sid] for sid in sids]
        if d["value"] is None or any(s["value"] is None for s in segs):
            seg_failures += 1
            msg = f"{d['id']} 或分段尺寸缺少数值，无法校验分段求和"
            checks.append({"id": f"C_SEG_{d['id']}", "rule": "segment_sum_equals_overall", "status": "fail", "detail": msg})
            conflicts.append({"id": d["id"], "kind": "consistency", "rule": "segment_sum_equals_overall", "detail": msg})
            continue
        sum_val = sum(float(s["value"]) for s in segs)
        sum_lo = sum(float(s["tol"][0]) for s in segs)
        sum_hi = sum(float(s["tol"][1]) for s in segs)
        # Combined tolerance takes the envelope (wider of overall vs summed segment tolerances) without double-counting.
        allow_lo = min(float(d["tol"][0]), sum_lo)
        allow_hi = max(float(d["tol"][1]), sum_hi)
        diff = sum_val - float(d["value"])
        sum_expr = " + ".join(f"{s['id']}({s['value']:g})" for s in segs)
        if (allow_lo - 1e-4) <= diff <= (allow_hi + 1e-4):
            checks.append(
                {
                    "id": f"C_SEG_{d['id']}",
                    "rule": "segment_sum_equals_overall",
                    "status": "pass",
                    "detail": f"{sum_expr} = {sum_val:g}，与 {d['id']}({d['value']:g}) 一致",
                }
            )
        else:
            seg_failures += 1
            msg = f"{sum_expr} = {sum_val:g}，与 {d['id']}({d['value']:g} [{allow_lo:g}, {allow_hi:g}]) 超差冲突"
            checks.append({"id": f"C_SEG_{d['id']}", "rule": "segment_sum_equals_overall", "status": "fail", "detail": msg})
            conflicts.append({"id": d["id"], "kind": "consistency", "rule": "segment_sum_equals_overall", "detail": msg})
    if not seg_dims:
        checks.append(
            {
                "id": "C_SEG_ALL",
                "rule": "segment_sum_equals_overall",
                "status": "pass",
                "detail": "无声明分段求和约束或全部通过",
            }
        )

    # 2. count_matches_part_solids
    cnt_dims = [
        d for d in dimensions
        if d["measure"] == "count" and isinstance(d.get("of"), str) and d["of"] in parts_by_id
    ]
    if not cnt_dims:
        checks.append(
            {
                "id": "C_CNT_ALL",
                "rule": "count_matches_part_solids",
                "status": "pass",
                "detail": "数量尺寸与零件 expected_solids 一致",
            }
        )
    else:
        for d in cnt_dims:
            part = parts_by_id[d["of"]]
            val = float(d["value"])
            exp = int(part["expected_solids"])
            if abs(val - round(val)) <= 1e-6 and int(round(val)) == exp:
                checks.append(
                    {
                        "id": f"C_CNT_{d['id']}",
                        "rule": "count_matches_part_solids",
                        "status": "pass",
                        "detail": f"{d['id']}({exp}) 与 {part['part_id']}.expected_solids={exp} 一致",
                    }
                )
            else:
                msg = f"{d['id']} count={val:g} 与零件 {part['part_id']}.expected_solids={exp} 矛盾"
                checks.append({"id": f"C_CNT_{d['id']}", "rule": "count_matches_part_solids", "status": "fail", "detail": msg})
                conflicts.append({"id": d["id"], "kind": "consistency", "rule": "count_matches_part_solids", "detail": msg})

    # 3. dimension_part_ref_valid
    ref_bad = False
    for d in dimensions:
        if d["measure"] in ("manual", "not_applicable"):
            continue
        of_refs = _normalize_ref_list(d.get("of"))
        if not of_refs:
            ref_bad = True
            msg = f"{d['id']} 缺少目标零件引用 of"
            checks.append({"id": f"C_REF_{d['id']}", "rule": "dimension_part_ref_valid", "status": "fail", "detail": msg})
            conflicts.append({"id": d["id"], "kind": "consistency", "rule": "dimension_part_ref_valid", "detail": msg})
            continue
        if of_refs != ["*"]:
            unknown_of = [r for r in of_refs if r not in parts_by_id]
            if unknown_of:
                ref_bad = True
                msg = f"{d['id']} 的 of 引用了未在 parts 中声明的零件：{', '.join(unknown_of)}"
                checks.append({"id": f"C_REF_{d['id']}", "rule": "dimension_part_ref_valid", "status": "fail", "detail": msg})
                conflicts.append({"id": d["id"], "kind": "consistency", "rule": "dimension_part_ref_valid", "detail": msg})
        if d["measure"] in ("touch", "face_offset", "gap", "hole_to_face"):
            to_refs = _normalize_ref_list(d.get("to"))
            unknown_to = [r for r in to_refs if r not in parts_by_id]
            if not to_refs or unknown_to:
                ref_bad = True
                msg = f"{d['id']} ({d['measure']}) 的 to 目标零件无效或缺失：{to_refs}"
                checks.append({"id": f"C_REF_{d['id']}_TO", "rule": "dimension_part_ref_valid", "status": "fail", "detail": msg})
                conflicts.append({"id": d["id"], "kind": "consistency", "rule": "dimension_part_ref_valid", "detail": msg})
    if not ref_bad:
        checks.append(
            {
                "id": "C_REF_ALL",
                "rule": "dimension_part_ref_valid",
                "status": "pass",
                "detail": "所有几何检查项的零件引用均有效",
            }
        )

    # 4. conflicting_same_target_dimensions
    seen_targets: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for d in dimensions:
        if d["measure"] not in ("extent", "single_solid_extent", "count", "pitch") or d["value"] is None:
            continue
        if d["measure"] in ("extent", "single_solid_extent") and not d.get("rank"):
            continue
        of_key = ",".join(sorted(_normalize_ref_list(d.get("of"))))
        key = (of_key, d["measure"], str(d.get("rank") or ""))
        seen_targets.setdefault(key, []).append(d)

    dup_conflict = False
    for key, group in seen_targets.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if not _intervals_overlap(float(a["value"]), a["tol"], float(b["value"]), b["tol"]):
                    dup_conflict = True
                    msg = (
                        f"同一目标 {key} 上存在矛盾声明：{a['id']}({a['value']:g}) 与 "
                        f"{b['id']}({b['value']:g}) 公差区间不重叠"
                    )
                    checks.append(
                        {
                            "id": f"C_DUP_{a['id']}_{b['id']}",
                            "rule": "conflicting_same_target_dimensions",
                            "status": "fail",
                            "detail": msg,
                        }
                    )
                    conflicts.append(
                        {
                            "id": f"{a['id']}/{b['id']}",
                            "kind": "consistency",
                            "rule": "conflicting_same_target_dimensions",
                            "detail": msg,
                        }
                    )
    if not dup_conflict:
        checks.append(
            {
                "id": "C_DUP_ALL",
                "rule": "conflicting_same_target_dimensions",
                "status": "pass",
                "detail": "同一目标零件指标未发现相互矛盾的重复尺寸声明",
            }
        )

    return checks, conflicts


def _normalize_variant_selection(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    mode = str(raw.get("mode") or "").strip()
    if mode not in ("auto", "user_hint"):
        return None
    selected = str(raw.get("selected") or "").strip()
    raw_cands = raw.get("candidates")
    candidates = (
        [str(c).strip() for c in raw_cands if str(c or "").strip()][:20]
        if isinstance(raw_cands, list)
        else []
    )
    basis = str(raw.get("basis") or "").strip()
    return {
        "mode": mode,
        "selected": selected,
        "candidates": candidates,
        "basis": basis,
    }


def _normalize_confirmation_history(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            continue
        ans = str(item.get("answer") or "").strip()
        q = str(item.get("question") or "").strip()
        if not ans and not q:
            continue
        raw_round = item.get("round")
        rnd = int(raw_round) if _is_strict_int(raw_round) and raw_round >= 1 else idx
        out.append({"round": rnd, "question": q, "answer": ans})
    return out


def normalize_and_validate_reading_spec(
    raw_spec: dict[str, Any],
    drawing: PreparedDrawing | None,
    *,
    version: int = 1,
    revision_reason: str = "initial_read",
    confirmation_answer: str | None = None,
    confirmation_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate structural ReadingSpec rules, auto-calibrate bboxes, and run consistency checks."""
    if not isinstance(raw_spec, dict):
        raise ValueError("reading_spec 必须为 JSON 对象")

    max_page = len(drawing.pages) if drawing and drawing.pages else 1

    # part_number
    raw_pn = raw_spec.get("part_number")
    if isinstance(raw_pn, str):
        pn_obj = {"value": raw_pn.strip(), "source": "drawing", "page": 1, "bbox": None}
    elif isinstance(raw_pn, dict):
        pn_obj = dict(raw_pn)
    else:
        pn_obj = {"value": "", "source": "drawing", "page": 1, "bbox": None}
    pn_val = str(pn_obj.get("value") or "").strip()
    pn_src = _validate_source(pn_obj.get("source"), "drawing", "part_number")
    pn_page = max(1, min(max_page, int(pn_obj.get("page") or 1)))
    pn_box, pn_conf, pn_matched = _calibrate_entry(pn_val or None, pn_obj.get("bbox"), pn_page, pn_src, drawing)
    if not pn_val:
        pn_conf = "not_applicable" if pn_src in ("inferred", "user_supplied", "external") else "low_confidence_vision"
    part_number = {
        "value": pn_val,
        "source": pn_src,
        "page": pn_page,
        "bbox": pn_box,
        "bbox_confidence": pn_conf,
        "matched_text": pn_matched,
    }
    pn_ref = _normalize_user_ref(pn_obj.get("ref"), pn_src)
    if pn_ref is not None:
        part_number["ref"] = pn_ref
    pn_ext_ref = _normalize_ext_ref(pn_obj.get("ext_ref"), pn_src)
    if pn_ext_ref is not None:
        part_number["ext_ref"] = pn_ext_ref

    manufacturer = str(raw_spec.get("manufacturer") or "").strip()[:160]
    title = str(raw_spec.get("title") or "").strip()
    unit = str(raw_spec.get("unit") or "mm").strip() or "mm"
    knowledge_gaps = _normalize_knowledge_gaps(raw_spec.get("knowledge_gaps"))

    # views
    views: list[dict[str, Any]] = []
    for idx, raw_v in enumerate(raw_spec.get("views") or [], 1):
        if not isinstance(raw_v, dict):
            continue
        vp = max(1, min(max_page, int(raw_v.get("page") or 1)))
        views.append(
            {
                "id": str(raw_v.get("id") or f"V{idx}").strip(),
                "kind": str(raw_v.get("kind") or "main").strip(),
                "broken": bool(raw_v.get("broken", False)),
                "page": vp,
                "bbox": _normalize_bbox(raw_v.get("bbox")),
            }
        )

    # parts
    raw_parts = raw_spec.get("parts")
    if not isinstance(raw_parts, list) or not raw_parts:
        raise ValueError("reading_spec.parts 必须是非空数组，至少包含 1 个部件定义")
    parts: list[dict[str, Any]] = []
    parts_by_id: dict[str, dict[str, Any]] = {}
    for idx, rp in enumerate(raw_parts):
        if not isinstance(rp, dict):
            raise ValueError(f"parts[{idx}] 必须为对象")
        pid = str(rp.get("part_id") or "").strip()
        if not PART_ID_RE.fullmatch(pid):
            raise ValueError(f"parts[{idx}].part_id={pid!r} 非法，必须匹配 ^[a-z][a-z0-9_]{{1,47}}$")
        if pid in parts_by_id:
            raise ValueError(f"parts 中存在重复 part_id：{pid!r}")
        label = str(rp.get("label") or "").strip()
        if not label:
            raise ValueError(f"parts[{pid!r}].label 不能为空")
        role = str(rp.get("role") or "").strip()
        if role not in VALID_PART_ROLES:
            raise ValueError(f"parts[{pid!r}].role={role!r} 非法，允许角色：{sorted(VALID_PART_ROLES)}")
        exp_solids = rp.get("expected_solids")
        if not _is_strict_int(exp_solids) or exp_solids < 1:
            raise ValueError(f"parts[{pid!r}].expected_solids={exp_solids!r} 必须为正整数 >= 1")
        src = _validate_source(rp.get("source"), "drawing", f"parts[{pid}]")
        pp = max(1, min(max_page, int(rp.get("page") or 1)))
        pbox, pconf, pmatched = _calibrate_entry(None, rp.get("bbox"), pp, src, drawing)
        entry = {
            "part_id": pid,
            "label": label,
            "role": role,
            "expected_solids": int(exp_solids),
            "source": src,
            "page": pp,
            "bbox": pbox,
            "bbox_confidence": pconf,
            "matched_text": pmatched,
        }
        p_ref = _normalize_user_ref(rp.get("ref"), src)
        if p_ref is not None:
            entry["ref"] = p_ref
        p_ext_ref = _normalize_ext_ref(rp.get("ext_ref"), src)
        if p_ext_ref is not None:
            entry["ext_ref"] = p_ext_ref
        p_basis = _normalize_part_basis(rp.get("basis"), src, f"parts[{pid}]")
        if p_basis is not None:
            entry["basis"] = p_basis
        parts.append(entry)
        parts_by_id[pid] = entry

    # dimensions
    raw_dims = raw_spec.get("dimensions") or []
    if not isinstance(raw_dims, list):
        raise ValueError("reading_spec.dimensions 必须为数组")
    dimensions: list[dict[str, Any]] = []
    seen_dim_ids: set[str] = set()
    for idx, rd in enumerate(raw_dims, 1):
        if not isinstance(rd, dict):
            raise ValueError(f"dimensions[{idx - 1}] 必须为对象")
        did = str(rd.get("id") or f"D{idx}").strip()
        if did in seen_dim_ids:
            raise ValueError(f"dimensions 中存在重复 id：{did!r}")
        seen_dim_ids.add(did)
        measure = str(rd.get("measure") or "manual").strip()
        if measure not in VALID_MEASURES:
            raise ValueError(f"dimensions[{did}].measure={measure!r} 非法，允许值：{sorted(VALID_MEASURES)}")
        src = _validate_source(rd.get("source"), "drawing", f"dimensions[{did}]")
        tol = normalize_tol(rd.get("tol"))
        raw_val = rd.get("value")
        val_num: float | None = None
        if raw_val is not None and not isinstance(raw_val, bool):
            try:
                fval = float(raw_val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"dimensions[{did}].value={raw_val!r} 必须为数值或 null") from exc
            if not math.isfinite(fval):
                raise ValueError(f"dimensions[{did}].value={raw_val!r} 不是有限数值")
            val_num = fval
        if measure in ("extent", "single_solid_extent", "count", "pitch", "face_offset", "gap", "hole_diameter", "hole_pitch", "hole_to_face", "solid_span") and val_num is None:
            raise ValueError(f"dimensions[{did}] measure={measure} 必须提供数值 value")
        if measure in ("face_offset", "gap", "hole_to_face") and val_num is not None and val_num < 0:
            raise ValueError(f"dimensions[{did}] measure={measure} 的 value={val_num!r} 不能为负数")
        if measure in ("hole_diameter", "hole_pitch", "solid_span") and val_num is not None and val_num <= 0:
            raise ValueError(f"dimensions[{did}] measure={measure} 的 value={val_num!r} 必须大于 0")

        rank = rd.get("rank")
        if rank is not None:
            rank = str(rank).strip()
            if rank not in ("min", "mid", "max"):
                raise ValueError(f"dimensions[{did}].rank={rank!r} 非法，允许值为 min/mid/max")
        if measure in ("extent", "single_solid_extent") and rank is None:
            raise ValueError(
                f"dimensions[{did}] measure={measure} 必须显式指定 rank ('min'/'mid'/'max')；"
                "若无法确定主次轴请改设为 measure='manual'"
            )

        dp = max(1, min(max_page, int(rd.get("page") or 1)))
        cal_target: Any = None
        if val_num is not None and measure in (
            "extent", "single_solid_extent", "pitch", "count",
            "face_offset", "gap", "hole_diameter", "hole_pitch", "hole_to_face", "solid_span", "manual",
        ):
            cal_target = val_num
        dbox, dconf, dmatched = _calibrate_entry(cal_target, rd.get("bbox"), dp, src, drawing)

        raw_of = rd.get("of")
        if isinstance(raw_of, dict):
            raise ValueError(
                f"dimensions[{did}].of={raw_of!r} 不能为对象；of 必须是 '*'、单个 part_id 或 part_id 列表；"
                "单实体上的孔距/局部特征请设 measure='manual'"
            )
        if isinstance(raw_of, list):
            if any(isinstance(x, dict) for x in raw_of):
                raise ValueError(
                    f"dimensions[{did}].of={raw_of!r} 列表元素不能为对象；of 必须是 '*'、单个 part_id 或 part_id 列表"
                )
            norm_list: list[str] = []
            for x in raw_of:
                s = str(x or "").strip()
                if not s:
                    continue
                norm_list.append("*" if s.lower() in _OF_WHOLE_ALIASES else s)
            if not norm_list:
                of_val: Any = "*" if measure not in ("manual", "not_applicable") else None
            elif all(item == "*" for item in norm_list):
                of_val = "*"
            else:
                of_val = norm_list
        elif raw_of is None:
            of_val = "*" if measure not in ("manual", "not_applicable") else None
        else:
            s = str(raw_of).strip()
            if not s:
                of_val = "*" if measure not in ("manual", "not_applicable") else None
            elif s.lower() in _OF_WHOLE_ALIASES:
                of_val = "*"
            else:
                of_val = s

        if measure == "pitch":
            of_refs = _normalize_ref_list(of_val)
            if of_refs == ["*"]:
                total_pitch_solids = sum(int(p["expected_solids"]) for p in parts)
                if total_pitch_solids < 2:
                    raise ValueError(
                        f"dimensions[{did}] measure='pitch' 仅适用于至少 2 个独立实体的中心距"
                        f"（当前装配合计 expected_solids={total_pitch_solids} < 2）；"
                        "单实体内部孔距/槽距请改为 measure='manual'"
                    )
            elif of_refs and all(r in parts_by_id for r in of_refs):
                total_pitch_solids = sum(int(parts_by_id[r]["expected_solids"]) for r in of_refs)
                if total_pitch_solids < 2:
                    raise ValueError(
                        f"dimensions[{did}] measure='pitch' 仅适用于至少 2 个独立实体的中心距"
                        f"（引用 {of_refs} 合计 expected_solids={total_pitch_solids} < 2）；"
                        "单实体内部孔距/槽距请改为 measure='manual'"
                    )

        raw_to = rd.get("to")
        if isinstance(raw_to, list):
            to_val: Any = [str(x).strip() for x in raw_to if str(x or "").strip()]
        elif raw_to is not None:
            to_val = str(raw_to).strip() or None
        else:
            to_val = None

        extra_measure_fields: dict[str, Any] = {}
        if measure in NEW_MEASURES:
            of_refs = _normalize_ref_list(of_val)
            if not of_refs or of_refs == ["*"]:
                raise ValueError(f"dimensions[{did}] measure={measure} 必须指定具体目标零件 of（不能为 '*' 或空）")
            unknown_of = [r for r in of_refs if r not in parts_by_id]
            if unknown_of:
                raise ValueError(f"dimensions[{did}] measure={measure} 的 of 引用了不存在的 part_id：{', '.join(unknown_of)}")

            if measure in ("face_offset", "gap", "hole_to_face"):
                to_refs = _normalize_ref_list(to_val)
                if not to_refs or to_refs == ["*"]:
                    raise ValueError(f"dimensions[{did}] measure={measure} 必须指定具体目标零件 to")
                unknown_to = [r for r in to_refs if r not in parts_by_id]
                if unknown_to:
                    raise ValueError(f"dimensions[{did}] measure={measure} 的 to 引用了不存在的 part_id：{', '.join(unknown_to)}")

            if measure == "face_offset":
                of_face = str(rd.get("of_face") or "").strip().lower()
                to_face = str(rd.get("to_face") or "").strip().lower()
                if of_face not in VALID_FACES:
                    raise ValueError(f"dimensions[{did}] measure='face_offset' 缺少或非法 of_face={rd.get('of_face')!r}，允许值为 ±x/±y/±z")
                if to_face not in VALID_FACES:
                    raise ValueError(f"dimensions[{did}] measure='face_offset' 缺少或非法 to_face={rd.get('to_face')!r}，允许值为 ±x/±y/±z")
                if of_face[1] != to_face[1]:
                    raise ValueError(f"dimensions[{did}] measure='face_offset' 的 of_face({of_face}) 与 to_face({to_face}) 必须沿同一坐标轴")
                extra_measure_fields["of_face"] = of_face
                extra_measure_fields["to_face"] = to_face
            elif measure == "hole_diameter":
                axis_val = str(rd.get("axis") or "").strip().lower()
                if axis_val not in VALID_AXES:
                    raise ValueError(f"dimensions[{did}] measure='hole_diameter' 缺少或非法 axis={rd.get('axis')!r}，允许值为 x/y/z")
                extra_measure_fields["axis"] = axis_val
                if rd.get("count") is not None:
                    raw_cnt = rd.get("count")
                    if not _is_strict_int(raw_cnt) or raw_cnt < 1:
                        raise ValueError(f"dimensions[{did}] measure='hole_diameter' 的 count={raw_cnt!r} 必须为正整数 >= 1")
                    extra_measure_fields["count"] = int(raw_cnt)
            elif measure == "hole_pitch":
                axis_val = str(rd.get("axis") or "").strip().lower()
                if axis_val not in VALID_AXES:
                    raise ValueError(f"dimensions[{did}] measure='hole_pitch' 缺少或非法 axis={rd.get('axis')!r}，允许值为 x/y/z")
                mode_val = str(rd.get("mode") or "").strip().lower()
                if mode_val not in VALID_HOLE_PITCH_MODES:
                    raise ValueError(f"dimensions[{did}] measure='hole_pitch' 缺少或非法 mode={rd.get('mode')!r}，允许值为 adjacent/span")
                extra_measure_fields["axis"] = axis_val
                extra_measure_fields["mode"] = mode_val
                if rd.get("direction") is not None and str(rd.get("direction")).strip():
                    dir_val = str(rd.get("direction")).strip().lower()
                    if dir_val not in VALID_AXES or dir_val == axis_val:
                        raise ValueError(
                            f"dimensions[{did}] measure='hole_pitch' 的 direction={rd.get('direction')!r} 非法（须为 x/y/z 且垂直于 axis={axis_val}）"
                        )
                    extra_measure_fields["direction"] = dir_val
                if rd.get("count") is not None:
                    raw_cnt = rd.get("count")
                    if not _is_strict_int(raw_cnt) or raw_cnt < 2:
                        raise ValueError(f"dimensions[{did}] measure='hole_pitch' 的 count={raw_cnt!r} 必须为整数 >= 2")
                    extra_measure_fields["count"] = int(raw_cnt)
            elif measure == "hole_to_face":
                axis_val = str(rd.get("axis") or "").strip().lower()
                if axis_val not in VALID_SIGNED_AXES:
                    raise ValueError(f"dimensions[{did}] measure='hole_to_face' 缺少或非法 axis={rd.get('axis')!r}，允许值为 ±x/±y/±z 或 x/y/z")
                to_face = str(rd.get("to_face") or "").strip().lower()
                if to_face not in VALID_FACES:
                    raise ValueError(f"dimensions[{did}] measure='hole_to_face' 缺少或非法 to_face={rd.get('to_face')!r}，允许值为 ±x/±y/±z")
                if axis_val[-1] == to_face[1]:
                    raise ValueError(
                        f"dimensions[{did}] measure='hole_to_face' 的孔轴向 axis({axis_val}) 与基准面 to_face({to_face}) 法向平行，无法测量垂直距离"
                    )
                sel_raw = rd.get("select")
                sel_val = str(sel_raw if sel_raw is not None else "nearest").strip().lower() or "nearest"
                if sel_val not in VALID_HOLE_TO_FACE_SELECTS:
                    raise ValueError(f"dimensions[{did}] measure='hole_to_face' 的 select={sel_raw!r} 非法，允许值为 nearest/farthest/all")
                extra_measure_fields["axis"] = axis_val
                extra_measure_fields["to_face"] = to_face
                extra_measure_fields["select"] = sel_val
                if rd.get("count") is not None:
                    raw_cnt = rd.get("count")
                    if not _is_strict_int(raw_cnt) or raw_cnt < 1:
                        raise ValueError(f"dimensions[{did}] measure='hole_to_face' 的 count={raw_cnt!r} 必须为正整数 >= 1")
                    extra_measure_fields["count"] = int(raw_cnt)
            elif measure == "solid_span":
                dir_val = str(rd.get("direction") or "").strip().lower()
                if dir_val not in VALID_SIGNED_AXES:
                    raise ValueError(f"dimensions[{did}] measure='solid_span' 缺少或非法 direction={rd.get('direction')!r}，允许值为 ±x/±y/±z 或 x/y/z")
                extra_measure_fields["direction"] = dir_val
                if rd.get("count") is not None:
                    raw_cnt = rd.get("count")
                    if not _is_strict_int(raw_cnt) or raw_cnt < 2:
                        raise ValueError(f"dimensions[{did}] measure='solid_span' 的 count={raw_cnt!r} 必须为整数 >= 2")
                    extra_measure_fields["count"] = int(raw_cnt)

        seg_ids = [str(x).strip() for x in (rd.get("segment_ids") or []) if str(x or "").strip()]
        entry = {
            "id": did,
            "desc": str(rd.get("desc") or "").strip() or did,
            "value": val_num,
            "tol": tol,
            "unit": str(rd.get("unit") or unit).strip() or unit,
            "measure": measure,
            "rank": rank,
            "of": of_val,
            "to": to_val,
            "source": src,
            "page": dp,
            "bbox": dbox,
            "bbox_confidence": dconf,
            "matched_text": dmatched,
            "segment_ids": seg_ids,
            "critical": bool(rd.get("critical", of_val == "*")),
        }
        entry.update(extra_measure_fields)
        if rd.get("reason"):
            entry["reason"] = str(rd["reason"]).strip()
        if measure == "manual":
            entry["manual_category"] = classify_manual_category(
                rd.get("manual_category"),
                entry["desc"],
                entry.get("reason") or "",
                is_dimension=True,
                value=val_num,
                item_id=did,
                of=of_val,
            )
        d_ref = _normalize_user_ref(rd.get("ref"), src)
        if d_ref is not None:
            entry["ref"] = d_ref
        d_ext_ref = _normalize_ext_ref(rd.get("ext_ref"), src)
        if d_ext_ref is not None:
            entry["ext_ref"] = d_ext_ref
        d_derived = _normalize_derived_from(rd.get("derived_from"), f"dimensions[{did}]")
        if d_derived is not None:
            entry["derived_from"] = d_derived
        dimensions.append(entry)

    # technical_notes
    raw_notes = raw_spec.get("technical_notes") or []
    if not isinstance(raw_notes, list):
        raise ValueError("reading_spec.technical_notes 必须为数组")
    technical_notes: list[dict[str, Any]] = []
    for idx, rn in enumerate(raw_notes, 1):
        if not isinstance(rn, dict):
            continue
        np = max(1, min(max_page, int(rn.get("page") or 1)))
        nb, nconf, nmatched = _calibrate_entry(None, rn.get("bbox"), np, "drawing", drawing)
        hint = str(rn.get("status_hint") or "manual_required").strip()
        if hint not in ("manual_required", "not_applicable"):
            hint = "manual_required"
        note_text = str(rn.get("text") or "").strip()
        note_reason = str(rn.get("reason") or "技术要求需人工目视核对").strip()
        note_obj: dict[str, Any] = {
            "id": str(rn.get("id") or f"N{idx}").strip(),
            "text": note_text,
            "page": np,
            "bbox": nb,
            "bbox_confidence": nconf,
            "matched_text": nmatched,
            "status_hint": hint,
            "reason": note_reason,
        }
        if hint == "manual_required":
            note_obj["manual_category"] = classify_manual_category(
                rn.get("manual_category"),
                note_text,
                note_reason,
                is_dimension=False,
                item_id=note_obj["id"],
            )
        technical_notes.append(note_obj)

    cal_entries = [part_number, *parts, *dimensions, *technical_notes]
    cal_summary = {
        "vector_calibrated": sum(1 for e in cal_entries if e.get("bbox_confidence") == "vector_calibrated"),
        "low_confidence_vision": sum(1 for e in cal_entries if e.get("bbox_confidence") == "low_confidence_vision"),
        "not_applicable": sum(1 for e in cal_entries if e.get("bbox_confidence") == "not_applicable"),
        "total": len(cal_entries),
    }

    checks, conflicts = _run_consistency_checks(parts_by_id, dimensions)
    out = {
        "schema": "reading-spec-v1",
        "version": int(version),
        "revision_reason": revision_reason,
        "part_number": part_number,
        "title": title,
        "unit": unit,
        "views": views,
        "parts": parts,
        "dimensions": dimensions,
        "technical_notes": technical_notes,
        "calibration_summary": cal_summary,
        "consistency_checks": checks,
        "conflicts": conflicts,
    }
    if manufacturer:
        out["manufacturer"] = manufacturer
    if knowledge_gaps:
        out["knowledge_gaps"] = knowledge_gaps
    vtag = str(raw_spec.get("version_tag") or "").strip()
    if vtag:
        out["version_tag"] = vtag[:40]
    if confirmation_answer:
        out["confirmation_answer"] = confirmation_answer
    raw_history = confirmation_history if confirmation_history is not None else raw_spec.get("confirmation_history")
    norm_history = _normalize_confirmation_history(raw_history)
    if norm_history:
        out["confirmation_history"] = norm_history
    variant_selection = _normalize_variant_selection(raw_spec.get("variant_selection"))
    if variant_selection is not None:
        out["variant_selection"] = variant_selection
    return out


def parse_confirmation_updates(
    answer_text: str,
    prev_spec: dict[str, Any],
    *,
    review_diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically extract part_number / dimension / part confirmation overrides from operator answer."""
    ans = str(answer_text or "").strip()
    if not ans:
        return {}

    try:
        loaded = json.loads(ans) if ans.startswith("{") else None
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass

    updates: dict[str, Any] = {"dimensions": {}, "parts": {}}
    dims_by_id = {d["id"]: d for d in (prev_spec.get("dimensions") or []) if isinstance(d, dict)}
    parts_by_id = {p["part_id"]: p for p in (prev_spec.get("parts") or []) if isinstance(p, dict)}

    def _set_dim_numeric(did: str, numeric_val: float) -> None:
        dim = dims_by_id[did]
        if dim.get("measure") == "count":
            cnt_val = int(round(numeric_val))
            updates["dimensions"][did] = {"value": cnt_val}
            of_ref = dim.get("of")
            if isinstance(of_ref, str) and of_ref in parts_by_id:
                updates["parts"][of_ref] = {"expected_solids": cnt_val}
        else:
            updates["dimensions"][did] = {"value": float(numeric_val)}

    disputed_ids: list[str] = []
    if isinstance(review_diff, dict):
        for item in review_diff.get("item_diffs") or []:
            if item.get("status") == "disputed" and item.get("id") in dims_by_id:
                disputed_ids.append(item["id"])
    for c in prev_spec.get("conflicts") or []:
        cid = str(c.get("id") or "").split("/")[0]
        if cid in dims_by_id and cid not in disputed_ids:
            disputed_ids.append(cid)

    pn_match = re.search(r"(?:part_number|料号|图号)\s*[=:：]\s*([A-Za-z0-9._/\-]+)", ans, flags=re.IGNORECASE)
    explicit_dims = re.findall(r"\b([A-Za-z][A-Za-z0-9_]{0,24})\s*[=:：]\s*(-?\d+(?:\.\d+)?)\b", ans)

    # Shortcut semantics run first so explicit key=val tokens below always take precedence.
    use_reviewer = any(w in ans for w in ("按评审", "采纳评审", "评审读数"))
    use_modeling = (not use_reviewer) and any(
        w in ans for w in ("按建模", "确认", "按原图", "采纳", "不变", "为准")
    )
    if use_reviewer and isinstance(review_diff, dict):
        pn_diff = review_diff.get("part_number_diff") or {}
        rev_pn = str(pn_diff.get("reviewer_value") or "").strip()
        if pn_diff.get("status") == "disputed" and rev_pn:
            updates["part_number"] = rev_pn
        for item in review_diff.get("item_diffs") or []:
            if item.get("status") != "disputed" or item.get("id") not in dims_by_id:
                continue
            did = item["id"]
            dim_measure = dims_by_id[did].get("measure")
            rv = item.get("reviewer_value")
            if (
                dim_measure in ("extent", "single_solid_extent", "pitch", "count", "face_offset", "gap", "hole_diameter", "hole_pitch", "hole_to_face", "solid_span")
                and isinstance(rv, (int, float))
                and not isinstance(rv, bool)
                and math.isfinite(float(rv))
            ):
                _set_dim_numeric(did, float(rv))
            else:
                updates["dimensions"][did] = {}
    elif use_modeling:
        if isinstance(review_diff, dict) and (review_diff.get("part_number_diff") or {}).get("status") == "disputed":
            updates["part_number"] = {"source": "user_confirmed"}
        for did in disputed_ids:
            updates["dimensions"][did] = {}
    elif not explicit_dims and not pn_match and len(disputed_ids) == 1:
        num_hits = re.findall(r"-?\d+(?:\.\d+)?", ans)
        only_id = disputed_ids[0]
        updates["dimensions"][only_id] = {"value": float(num_hits[0])} if len(num_hits) == 1 else {}

    if pn_match:
        updates["part_number"] = pn_match.group(1).strip()
    for did_raw, val_raw in explicit_dims:
        if did_raw in dims_by_id:
            _set_dim_numeric(did_raw, float(val_raw))

    if not updates["dimensions"]:
        updates.pop("dimensions")
    if not updates["parts"]:
        updates.pop("parts")
    return updates


def apply_user_confirmation_to_reading_spec(
    prev_spec: dict[str, Any],
    answer_text: str,
    resolved_updates: dict[str, Any] | None = None,
    *,
    drawing: PreparedDrawing | None = None,
    question: str = "",
) -> dict[str, Any]:
    """Produce immutable version N+1 of a ReadingSpec with user-confirmed overrides."""
    updated = copy.deepcopy(prev_spec)
    updates = resolved_updates if isinstance(resolved_updates, dict) else {}

    if "part_number" in updates and updates["part_number"] is not None:
        pn_upd = updates["part_number"]
        if isinstance(pn_upd, dict):
            updated["part_number"] = {**updated.get("part_number", {}), **pn_upd, "source": "user_confirmed"}
        else:
            updated["part_number"] = {**updated.get("part_number", {}), "value": str(pn_upd).strip(), "source": "user_confirmed"}

    part_updates = updates.get("parts") if isinstance(updates.get("parts"), dict) else {}
    if part_updates:
        for p in updated.get("parts") or []:
            if p["part_id"] in part_updates and isinstance(part_updates[p["part_id"]], dict):
                p.update(part_updates[p["part_id"]])
                p["source"] = "user_confirmed"

    dim_updates = updates.get("dimensions") if isinstance(updates.get("dimensions"), dict) else {}
    if dim_updates:
        for d in updated.get("dimensions") or []:
            if d["id"] in dim_updates:
                du = dim_updates[d["id"]]
                if isinstance(du, dict):
                    d.update(du)
                elif isinstance(du, (int, float)) and not isinstance(du, bool):
                    d["value"] = float(du)
                d["source"] = "user_confirmed"

    ans_clean = str(answer_text or "").strip()
    prev_history = _normalize_confirmation_history(prev_spec.get("confirmation_history"))
    next_history = list(prev_history)
    if ans_clean:
        next_history.append(
            {
                "round": len(prev_history) + 1,
                "question": str(question or "").strip(),
                "answer": ans_clean,
            }
        )

    next_ver = int(prev_spec.get("version") or 1) + 1
    return normalize_and_validate_reading_spec(
        updated,
        drawing,
        version=next_ver,
        revision_reason="user_confirmed",
        confirmation_answer=ans_clean,
        confirmation_history=next_history or None,
    )


def format_reading_spec_for_modeling(spec: dict[str, Any]) -> str:
    """Format frozen ReadingSpec into concise read-only engineering prompt text for modeling agent."""
    pn = (spec.get("part_number") or {}).get("value") or "（未标明）"
    lines = [
        f"## 已冻结读图规格 v{spec.get('version', 1)}（只读事实契约，建模与 PART_MANIFEST 须严格遵守）",
        f"- 图号/料号：{pn}（出处：{(spec.get('part_number') or {}).get('source', 'drawing')}）",
        f"- 图纸标题：{spec.get('title') or '（未标明）'} | 单位：{spec.get('unit', 'mm')}",
        "- 部件清单（建模 PART_MANIFEST 须覆盖所有 source=drawing/user_confirmed/user_supplied 部件，并补充必要的内部线芯/绝缘层等 inferred 部件）：",
    ]
    for p in spec.get("parts") or []:
        ref_txt = f" | ref={p['ref']}" if p.get("ref") else ""
        ext_txt = f" | ext_ref={p['ext_ref']}" if p.get("ext_ref") else ""
        lines.append(
            f"  - `{p['part_id']}`: label={p['label']} | role={p['role']} | "
            f"expected_solids={p['expected_solids']} | source={p['source']}{ref_txt}{ext_txt}"
        )
    lines.append("- 尺寸与几何约束清单：")
    for d in spec.get("dimensions") or []:
        tol = d.get("tol") or [0.0, 0.0]
        val_txt = f"{d['value']:g} [{tol[0]:+g}, {tol[1]:+g}]" if d.get("value") is not None else "（存在/接触约束）"
        to_txt = f" -> {d['to']}" if d.get("to") else ""
        rank_txt = f" ({d['rank']})" if d.get("rank") else ""
        extra_parts = []
        for ek in ("of_face", "to_face", "axis", "mode", "direction", "select", "count"):
            if d.get(ek) is not None:
                extra_parts.append(f"{ek}={d[ek]}")
        extra_txt = f" | {' '.join(extra_parts)}" if extra_parts else ""
        ref_txt = f" | ref={d['ref']}" if d.get("ref") else ""
        ext_txt = f" | ext_ref={d['ext_ref']}" if d.get("ext_ref") else ""
        lines.append(
            f"  - {d['id']}: {d['desc']} | measure={d['measure']}{rank_txt}{extra_txt} | of={d.get('of')}{to_txt} | "
            f"value={val_txt} | source={d['source']}{ref_txt}{ext_txt} | bbox_conf={d.get('bbox_confidence')}"
        )
    if spec.get("technical_notes"):
        lines.append("- 技术要求（需并在代码中核实工艺合理性，不计入自动包围盒通过数）：")
        for n in spec["technical_notes"]:
            lines.append(f"  - {n['id']}: {n['text']}")
    history = _normalize_confirmation_history(spec.get("confirmation_history"))
    if history:
        for item in history:
            q_txt = item["question"] or "（无记录）"
            lines.append(f"- 人工确认 #{item['round']}：问 {q_txt} / 答 {item['answer']}")
    elif spec.get("confirmation_answer"):
        lines.append(f"- 人工确认裁决（v{spec.get('version')}）：{spec['confirmation_answer']}")
    return "\n".join(lines)
