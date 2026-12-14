"""Platform-derived independent STEP verification against a frozen ReadingSpec (Stage 3C & Stage B)."""

from __future__ import annotations

import math
import os
import re
from typing import Any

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

_AXIS_INDEX: dict[str, int] = {"x": 0, "y": 1, "z": 2}


def normalize_axis_base(raw: Any) -> str:
    """Normalize 'x'/'y'/'z' or '±x'/'±y'/'±z' into unsigned base axis 'x'/'y'/'z' (empty if invalid)."""
    s = str(raw or "").strip().lower()
    if s not in VALID_SIGNED_AXES:
        return ""
    return s[-1]

_AXIS_VECTORS: dict[str, tuple[float, float, float]] = {
    "x": (1.0, 0.0, 0.0),
    "y": (0.0, 1.0, 0.0),
    "z": (0.0, 0.0, 1.0),
}

_FACE_BBOX_INDEX: dict[str, int] = {
    "-x": 0,
    "-y": 1,
    "-z": 2,
    "+x": 3,
    "+y": 4,
    "+z": 5,
}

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
        # Dimensions with measure='manual' are geometric unless clearly non-geometric.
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


def resolve_new_measures_mode(mode: str | None = None) -> str:
    raw = mode if mode is not None else os.environ.get("NEW_MEASURES_MODE", "shadow")
    norm = str(raw or "shadow").strip().lower()
    return "gate" if norm == "gate" else "shadow"


def _get_solids(shape: Any) -> list[Any]:
    if hasattr(shape, "Solids"):
        solids = list(shape.Solids())
        if solids:
            return solids
    return [shape]


def _bbox_tuple(shape: Any) -> tuple[float, float, float, float, float, float]:
    bb = shape.BoundingBox()
    return (float(bb.xmin), float(bb.ymin), float(bb.zmin), float(bb.xmax), float(bb.ymax), float(bb.zmax))


def _combined_bbox(shapes: list[Any]) -> tuple[float, float, float, float, float, float]:
    boxes = [_bbox_tuple(s) for s in shapes]
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        min(b[2] for b in boxes),
        max(b[3] for b in boxes),
        max(b[4] for b in boxes),
        max(b[5] for b in boxes),
    )


def _aabb_gap(ba: tuple[float, ...], bb: tuple[float, ...]) -> float:
    dx = max(0.0, max(ba[0], bb[0]) - min(ba[3], bb[3]))
    dy = max(0.0, max(ba[1], bb[1]) - min(ba[4], bb[4]))
    dz = max(0.0, max(ba[2], bb[2]) - min(ba[5], bb[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _combined_sorted_extents(shapes: list[Any]) -> tuple[float, float, float]:
    xmin, ymin, zmin, xmax, ymax, zmax = _combined_bbox(shapes)
    dims = sorted([max(0.0, xmax - xmin), max(0.0, ymax - ymin), max(0.0, zmax - zmin)])
    return dims[0], dims[1], dims[2]


def _min_centroid_pitch(shapes: list[Any]) -> float | None:
    solids: list[Any] = []
    for sh in shapes:
        solids.extend(_get_solids(sh))
    if len(solids) < 2:
        return None
    centers = []
    for s in solids:
        c = s.Center()
        centers.append((float(c.x), float(c.y), float(c.z)))
    best: float | None = None
    for i in range(len(centers)):
        ax, ay, az = centers[i]
        for j in range(i + 1, len(centers)):
            bx, by, bz = centers[j]
            dist = math.sqrt((ax - bx) ** 2 + (ay - by) ** 2 + (az - bz) ** 2)
            if best is None or dist < best:
                best = dist
    return best


def _brep_distance(sa: Any, sb: Any) -> float | None:
    """Compute exact minimum BRep distance using OCCT BRepExtrema_DistShapeShape."""
    if hasattr(sa, "wrapped") and hasattr(sb, "wrapped"):
        try:
            from OCP.BRepExtrema import BRepExtrema_DistShapeShape

            ext = BRepExtrema_DistShapeShape(sa.wrapped, sb.wrapped)
            if not ext.IsDone():
                return None
            return max(0.0, float(ext.Value()))
        except Exception:
            pass
    if hasattr(sa, "distance"):
        return max(0.0, float(sa.distance(sb)))
    return None


def _solids_touch_check(of_shapes: list[Any], to_shapes: list[Any], *, max_gap: float = 0.05) -> tuple[bool, float | None, str]:
    of_solids = [s for sh in of_shapes for s in _get_solids(sh)]
    to_solids = [s for sh in to_shapes for s in _get_solids(sh)]
    if not of_solids or not to_solids:
        return False, None, "目标实体为空"
    to_boxes = [(s, _bbox_tuple(s)) for s in to_solids]
    worst_gap = 0.0
    for idx, sa in enumerate(of_solids):
        ba = _bbox_tuple(sa)
        candidates = sorted(((_aabb_gap(ba, bb), sb) for sb, bb in to_boxes), key=lambda x: x[0])
        best_dist: float | None = None
        for gap_lb, sb in candidates:
            if best_dist is not None and gap_lb > best_dist + 1e-6:
                break
            d = float(sa.distance(sb))
            if best_dist is None or d < best_dist:
                best_dist = d
            if d <= max_gap + 1e-6:
                break
        if best_dist is None:
            return False, None, f"实体#{idx + 1} 距离计算失败"
        worst_gap = max(worst_gap, best_dist)
        if best_dist > max_gap + 1e-6:
            return False, round(best_dist, 3), f"实体#{idx + 1} 最近间距 {best_dist:.3f}mm > {max_gap}mm"
    return True, round(worst_gap, 3), f"全部实体接触（最大间距 {worst_gap:.3f}mm <= {max_gap}mm）"


def measure_face_offset(
    of_shapes: list[Any],
    of_face: str,
    to_shapes: list[Any],
    to_face: str,
) -> tuple[float | None, str]:
    """Measure absolute axial coordinate difference between designated bounding-box faces."""
    f1 = str(of_face or "").strip().lower()
    f2 = str(to_face or "").strip().lower()
    if f1 not in VALID_FACES or f2 not in VALID_FACES:
        return None, f"无效的包围面参数：of_face={of_face!r}, to_face={to_face!r}"
    if f1[1] != f2[1]:
        return None, f"of_face({f1}) 与 to_face({f2}) 必须沿同一坐标轴"
    if not of_shapes or not to_shapes:
        return None, "目标实体为空"
    bb_of = _combined_bbox(of_shapes)
    bb_to = _combined_bbox(to_shapes)
    c1 = bb_of[_FACE_BBOX_INDEX[f1]]
    c2 = bb_to[_FACE_BBOX_INDEX[f2]]
    dist = abs(c1 - c2)
    return round(dist, 3), f"面 {f1}({c1:.3f}) 至面 {f2}({c2:.3f}) 轴向差 {dist:.3f}mm"


def measure_brep_gap(
    of_shapes: list[Any],
    to_shapes: list[Any],
) -> tuple[float | None, str]:
    """Measure exact minimum BRep distance between two part shape sets via BRepExtrema."""
    of_solids = [s for sh in of_shapes for s in _get_solids(sh)]
    to_solids = [s for sh in to_shapes for s in _get_solids(sh)]
    if not of_solids or not to_solids:
        return None, "目标实体为空"
    of_boxes = [(s, _bbox_tuple(s)) for s in of_solids]
    to_boxes = [(s, _bbox_tuple(s)) for s in to_solids]
    pairs = sorted(
        ((_aabb_gap(ba, bb), sa, sb) for sa, ba in of_boxes for sb, bb in to_boxes),
        key=lambda x: x[0],
    )
    best: float | None = None
    for lb, sa, sb in pairs:
        if best is not None and lb > best + 1e-6:
            break
        d = _brep_distance(sa, sb)
        if d is None:
            continue
        if best is None or d < best:
            best = d
        if best <= 1e-6:
            break
    if best is None:
        return None, "BRepExtrema 最小距离计算失败"
    return round(best, 3), f"BRep 精确最小间距 {best:.3f}mm"


def _merged_angular_coverage(intervals: list[tuple[float, float]]) -> float:
    """Compute union coverage in radians modulo 2*pi for cylindrical face U-intervals."""
    two_pi = 2.0 * math.pi
    segs: list[tuple[float, float]] = []
    for u0, u1 in intervals:
        span = abs(u1 - u0)
        if span >= two_pi - 1e-4:
            return two_pi
        if span <= 1e-6:
            continue
        start = min(u0, u1) % two_pi
        end = start + span
        if end <= two_pi:
            segs.append((start, end))
        else:
            segs.append((start, two_pi))
            segs.append((0.0, end - two_pi))
    if not segs:
        return 0.0
    segs.sort(key=lambda x: x[0])
    total = 0.0
    cur_s, cur_e = segs[0]
    for s, e in segs[1:]:
        if s <= cur_e + 1e-3:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return min(two_pi, total)


def detect_inner_cylindrical_holes(
    shapes: list[Any],
    axis: str,
    *,
    min_angle_rad: float = 3.5,
    center_tol_mm: float = 0.05,
    dia_tol_mm: float = 0.02,
) -> list[dict[str, Any]]:
    """Detect inner (concave) cylindrical holes whose axis is parallel to `axis` ('x'/'y'/'z')."""
    ax_key = str(axis or "").strip().lower()
    if ax_key not in _AXIS_VECTORS:
        return []
    ax_vec = _AXIS_VECTORS[ax_key]

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_REVERSED

    raw_faces: list[dict[str, Any]] = []
    for sh in shapes:
        faces = list(sh.Faces()) if hasattr(sh, "Faces") else []
        for f in faces:
            try:
                if f.geomType() != "CYLINDER":
                    continue
                surf = BRepAdaptor_Surface(f.wrapped)
                cyl = surf.Cylinder()
                d_dir = cyl.Axis().Direction()
                align = abs(d_dir.X() * ax_vec[0] + d_dir.Y() * ax_vec[1] + d_dir.Z() * ax_vec[2])
                if align < 0.999:
                    continue

                u0, u1 = float(surf.FirstUParameter()), float(surf.LastUParameter())
                v0, v1 = float(surf.FirstVParameter()), float(surf.LastVParameter())
                um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
                p, d1u, d1v = gp_Pnt(), gp_Vec(), gp_Vec()
                surf.D1(um, vm, p, d1u, d1v)
                n = d1u.Crossed(d1v)
                if n.Magnitude() <= 1e-12:
                    continue
                if f.wrapped.Orientation() == TopAbs_REVERSED:
                    n.Reverse()

                loc = cyl.Location()
                dp = gp_Vec(loc, p)
                proj = dp.X() * d_dir.X() + dp.Y() * d_dir.Y() + dp.Z() * d_dir.Z()
                rad_vec = gp_Vec(
                    dp.X() - proj * d_dir.X(),
                    dp.Y() - proj * d_dir.Y(),
                    dp.Z() - proj * d_dir.Z(),
                )
                if rad_vec.Magnitude() <= 1e-12:
                    continue
                # Inner cylindrical face: outward material normal points TOWARD the cylinder axis (dot < 0).
                if n.Dot(rad_vec) >= 0.0:
                    continue

                # Axis center point aligned with the face midpoint
                ax_x = p.X() - rad_vec.X()
                ax_y = p.Y() - rad_vec.Y()
                ax_z = p.Z() - rad_vec.Z()
                if ax_key == "z":
                    c2d = (ax_x, ax_y)
                elif ax_key == "x":
                    c2d = (ax_y, ax_z)
                else:
                    c2d = (ax_x, ax_z)

                dia = 2.0 * float(cyl.Radius())
                if not math.isfinite(dia) or dia <= 1e-6:
                    continue
                raw_faces.append(
                    {
                        "c2d": c2d,
                        "c3d": (ax_x, ax_y, ax_z),
                        "diameter": dia,
                        "u_interval": (u0, u1),
                    }
                )
            except Exception:
                continue

    # Merge split/coaxial inner cylindrical faces belonging to the same hole
    groups: list[dict[str, Any]] = []
    for rf in raw_faces:
        placed = False
        for grp in groups:
            if (
                abs(grp["diameter"] - rf["diameter"]) <= dia_tol_mm
                and math.hypot(grp["c2d"][0] - rf["c2d"][0], grp["c2d"][1] - rf["c2d"][1]) <= center_tol_mm
            ):
                grp["intervals"].append(rf["u_interval"])
                grp["dias"].append(rf["diameter"])
                grp["c2ds"].append(rf["c2d"])
                grp["c3ds"].append(rf["c3d"])
                placed = True
                break
        if not placed:
            groups.append(
                {
                    "c2d": rf["c2d"],
                    "diameter": rf["diameter"],
                    "intervals": [rf["u_interval"]],
                    "dias": [rf["diameter"]],
                    "c2ds": [rf["c2d"]],
                    "c3ds": [rf["c3d"]],
                }
            )

    holes: list[dict[str, Any]] = []
    for grp in groups:
        coverage = _merged_angular_coverage(grp["intervals"])
        if coverage < min_angle_rad:
            continue
        n_pts = len(grp["dias"])
        holes.append(
            {
                "diameter": sum(grp["dias"]) / n_pts,
                "center_2d": (
                    sum(p[0] for p in grp["c2ds"]) / n_pts,
                    sum(p[1] for p in grp["c2ds"]) / n_pts,
                ),
                "center_3d": (
                    sum(p[0] for p in grp["c3ds"]) / n_pts,
                    sum(p[1] for p in grp["c3ds"]) / n_pts,
                    sum(p[2] for p in grp["c3ds"]) / n_pts,
                ),
                "angle_rad": coverage,
            }
        )
    return holes


def _cluster_holes_by_diameter(holes: list[dict[str, Any]], tol_mm: float = 0.05) -> list[list[dict[str, Any]]]:
    clusters: list[list[dict[str, Any]]] = []
    for h in sorted(holes, key=lambda item: item["diameter"]):
        if clusters and abs(clusters[-1][0]["diameter"] - h["diameter"]) <= tol_mm:
            clusters[-1].append(h)
        else:
            clusters.append([h])
    return clusters


def measure_hole_diameter(
    of_shapes: list[Any],
    axis: str,
    expected: float,
    tol: list[float],
    *,
    count: int | None = None,
) -> tuple[str, float | None, str]:
    """Measure inner cylindrical hole diameter parallel to `axis`, optionally checking `count`."""
    ax_key = str(axis or "").strip().lower()
    if ax_key not in VALID_AXES:
        return "manual_required", None, f"无效的孔轴向参数 axis={axis!r}"
    holes = detect_inner_cylindrical_holes(of_shapes, ax_key)
    if not holes:
        return "verified_fail", None, f"未在目标零件上检测到轴线平行于 {ax_key.upper()} 轴的内圆柱孔"

    clusters = _cluster_holes_by_diameter(holes)
    exp_f = float(expected)
    lo = exp_f + tol[0] - 1e-6
    hi = exp_f + tol[1] + 1e-6

    def _cluster_mean(cl: list[dict[str, Any]]) -> float:
        return sum(h["diameter"] for h in cl) / len(cl)

    if count is not None:
        exp_cnt = int(count)
        same_count = [cl for cl in clusters if len(cl) == exp_cnt]
        if same_count:
            chosen = min(same_count, key=lambda cl: abs(_cluster_mean(cl) - exp_f))
            vals = [h["diameter"] for h in chosen]
            if all(lo <= v <= hi for v in vals):
                measured = round(sum(vals) / len(vals), 3)
                return (
                    "verified_pass",
                    measured,
                    f"检测到 {len(vals)} 个 {ax_key.upper()} 轴向孔，实测直径 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]",
                )
            worst = max(vals, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
            measured = round(worst, 3)
            return (
                "verified_fail",
                measured,
                f"{len(vals)} 个 {ax_key.upper()} 轴向孔直径超差：期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm",
            )
        # No cluster matches expected count; report closest diameter cluster
        chosen = min(clusters, key=lambda cl: abs(_cluster_mean(cl) - exp_f))
        measured = round(_cluster_mean(chosen), 3)
        return (
            "verified_fail",
            measured,
            f"孔数量不符：期望 {exp_cnt} 个，实测最接近孔组仅 {len(chosen)} 个（直径 {measured}mm）",
        )

    # No explicit count: select cluster closest to expected diameter
    chosen = min(clusters, key=lambda cl: abs(_cluster_mean(cl) - exp_f))
    vals = [h["diameter"] for h in chosen]
    if all(lo <= v <= hi for v in vals):
        measured = round(sum(vals) / len(vals), 3)
        return (
            "verified_pass",
            measured,
            f"检测到 {len(vals)} 个 {ax_key.upper()} 轴向孔，实测直径 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]",
        )
    worst = max(vals, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
    measured = round(worst, 3)
    return (
        "verified_fail",
        measured,
        f"期望孔径 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测最接近孔组（{len(vals)} 孔）直径 {measured}mm",
    )


def _group_unique_coords(vals: list[float], merge_tol: float = 0.05) -> list[float]:
    if not vals:
        return []
    ordered = sorted(vals)
    groups: list[list[float]] = [[ordered[0]]]
    for v in ordered[1:]:
        if v - groups[-1][-1] <= merge_tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _group_holes_by_coord(
    holes: list[dict[str, Any]],
    coord_idx: int,
    merge_tol: float = 0.05,
) -> list[list[dict[str, Any]]]:
    """Group holes that share the same coordinate along an orthogonal axis (row/column grouping)."""
    if not holes:
        return []
    ordered = sorted(holes, key=lambda h: h["center_3d"][coord_idx])
    groups: list[list[dict[str, Any]]] = [[ordered[0]]]
    for h in ordered[1:]:
        if h["center_3d"][coord_idx] - groups[-1][0]["center_3d"][coord_idx] <= merge_tol:
            groups[-1].append(h)
        else:
            groups.append([h])
    return groups


def _principal_axis_2d(pts: list[tuple[float, float]]) -> tuple[float, float]:
    """Return unit direction vector of the dominant 2D spread axis."""
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
    if abs(sxy) <= 1e-12:
        return (1.0, 0.0) if sxx >= syy else (0.0, 1.0)
    theta = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    return (math.cos(theta), math.sin(theta))


def measure_hole_pitch(
    of_shapes: list[Any],
    axis: str,
    mode: str,
    expected: float,
    tol: list[float],
    *,
    direction: str | None = None,
    count: int | None = None,
) -> tuple[str, float | None, str]:
    """Measure adjacent pitch or first-to-last span among detected inner cylindrical holes."""
    ax_key = str(axis or "").strip().lower()
    mode_key = str(mode or "").strip().lower()
    if ax_key not in VALID_AXES:
        return "manual_required", None, f"无效的孔轴向参数 axis={axis!r}"
    if mode_key not in VALID_HOLE_PITCH_MODES:
        return "manual_required", None, f"无效的孔距模式 mode={mode!r}（仅支持 adjacent/span）"
    dir_key: str | None = None
    if direction is not None and str(direction).strip():
        dir_key = str(direction).strip().lower()
        if dir_key not in VALID_AXES or dir_key == ax_key:
            return "manual_required", None, f"无效的孔距方向 direction={direction!r}（须垂直于 axis={ax_key}）"

    all_holes = detect_inner_cylindrical_holes(of_shapes, ax_key)
    if len(all_holes) < 2:
        return "verified_fail", None, f"轴线平行于 {ax_key.upper()} 轴的内圆柱孔不足 2 个（实测 {len(all_holes)} 个）"

    # Select target hole array: exclude singleton center bores when multi-hole cluster(s) exist
    clusters = _cluster_holes_by_diameter(all_holes)
    selected_holes = all_holes
    if count is not None:
        exp_cnt = int(count)
        matching_cnt = [cl for cl in clusters if len(cl) == exp_cnt]
        if matching_cnt:
            selected_holes = matching_cnt[0] if len(matching_cnt) == 1 else max(matching_cnt, key=len)
        else:
            return "verified_fail", None, f"未找到数量为 {exp_cnt} 的孔组（共检出 {len(all_holes)} 个孔）"
    else:
        multi_clusters = [cl for cl in clusters if len(cl) >= 2]
        if len(multi_clusters) == 1:
            selected_holes = multi_clusters[0]
        elif len(multi_clusters) > 1:
            selected_holes = max(multi_clusters, key=len)

    if len(selected_holes) < 2:
        return "verified_fail", None, f"目标孔组数量不足 2 个（实测 {len(selected_holes)} 个）"

    exp_f = float(expected)
    lo = exp_f + tol[0] - 1e-6
    hi = exp_f + tol[1] + 1e-6

    # Case 1: explicit direction coordinate projection (e.g. X or Y pitch on a 2D flange or staggered array)
    if dir_key is not None:
        idx_3d = _AXIS_INDEX[dir_key]
        if mode_key == "span":
            unique_coords = _group_unique_coords([h["center_3d"][idx_3d] for h in selected_holes])
            if len(unique_coords) < 2:
                return "verified_fail", None, f"沿 {dir_key.upper()} 方向仅有 1 列孔心，无法测量孔距"
            measured = round(unique_coords[-1] - unique_coords[0], 3)
            if lo <= measured <= hi:
                return "verified_pass", measured, f"沿 {dir_key.upper()} 轴首末孔跨距 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]"
            return "verified_fail", measured, f"沿 {dir_key.upper()} 轴首末孔跨距期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm"

        # mode == "adjacent": group by the third orthogonal axis first so staggered multi-row
        # arrays do not interleave adjacent rows; require every orthogonal group to have >= 2 holes
        # so off-row singleton faults are never silently dropped.
        perp_key = next(iter(VALID_AXES - {ax_key, dir_key}))
        perp_groups = _group_holes_by_coord(selected_holes, _AXIS_INDEX[perp_key], merge_tol=0.05)
        grouped_rows = 0
        if perp_groups and all(len(grp) >= 2 for grp in perp_groups):
            steps: list[float] = []
            for grp in perp_groups:
                coords = sorted(h["center_3d"][idx_3d] for h in grp)
                steps.extend(coords[i + 1] - coords[i] for i in range(len(coords) - 1))
            grouped_rows = len(perp_groups)
        else:
            # Fallback to 1D coordinate projection (e.g. measuring row-to-row pitch across staggered rows
            # where each orthogonal coordinate only contains 1 hole).
            unique_coords = _group_unique_coords([h["center_3d"][idx_3d] for h in selected_holes])
            if len(unique_coords) < 2:
                return "verified_fail", None, f"沿 {dir_key.upper()} 方向仅有 1 列孔心，无法测量孔距"
            steps = [unique_coords[i + 1] - unique_coords[i] for i in range(len(unique_coords) - 1)]

        scope_prefix = f"沿 {dir_key.upper()} 轴同排/同列相邻孔距" if grouped_rows > 1 else f"沿 {dir_key.upper()} 轴相邻孔距"
        scope_count = f"{grouped_rows} 排/列共 {len(steps)} 段" if grouped_rows > 1 else f"{len(steps)} 段"
        if all(lo <= s <= hi for s in steps):
            measured = round(sum(steps) / len(steps), 3)
            return "verified_pass", measured, f"{scope_prefix}全部命中（{scope_count}，均值 {measured}mm）"
        worst = max(steps, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
        measured = round(worst, 3)
        return "verified_fail", measured, f"{scope_prefix}越界（{scope_count}）：期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，最偏 {measured}mm"

    # Case 2: automatic 1D collinear vs 2D array via principal axis
    pts = [h["center_2d"] for h in selected_holes]
    ux, uy = _principal_axis_2d(pts)
    vx, vy = -uy, ux
    projs = sorted((p[0] * ux + p[1] * uy, p[0] * vx + p[1] * vy, p) for p in pts)
    perp_spread = max(item[1] for item in projs) - min(item[1] for item in projs)

    if mode_key == "span":
        measured = round(projs[-1][0] - projs[0][0], 3)
        if lo <= measured <= hi:
            return "verified_pass", measured, f"主方向首末孔跨距 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]（{len(pts)} 孔）"
        return "verified_fail", measured, f"首末孔跨距期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm"

    # mode == "adjacent"
    if perp_spread <= 0.05:
        steps = [projs[i + 1][0] - projs[i][0] for i in range(len(projs) - 1)]
        if all(lo <= s <= hi for s in steps):
            measured = round(sum(steps) / len(steps), 3)
            return "verified_pass", measured, f"单排相邻孔距全部命中（{len(steps)} 段，均值 {measured}mm）"
        worst = max(steps, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
        measured = round(worst, 3)
        return "verified_fail", measured, f"单排相邻孔距越界：期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，最偏 {measured}mm"

    # 2D hole array without explicit direction: check each hole's nearest-neighbor distance
    nn_dists: list[float] = []
    for i, pa in enumerate(pts):
        best_d = min(math.hypot(pa[0] - pb[0], pa[1] - pb[1]) for j, pb in enumerate(pts) if j != i)
        nn_dists.append(best_d)
    if all(lo <= d <= hi for d in nn_dists):
        measured = round(sum(nn_dists) / len(nn_dists), 3)
        return "verified_pass", measured, f"二维孔阵最近相邻孔距全部命中（{len(nn_dists)} 孔，均值 {measured}mm）"
    worst = max(nn_dists, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
    measured = round(worst, 3)
    return "verified_fail", measured, f"二维孔阵相邻孔距越界：期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，最偏 {measured}mm"


def measure_hole_to_face(
    of_shapes: list[Any],
    axis: str,
    to_shapes: list[Any],
    to_face: str,
    expected: float,
    tol: list[float],
    *,
    select: str = "nearest",
    count: int | None = None,
) -> tuple[str, float | None, str]:
    """Measure perpendicular distance from inner cylindrical hole center(s) to a bounding-box face."""
    hole_ax = normalize_axis_base(axis)
    if not hole_ax:
        return "manual_required", None, f"无效的孔轴向参数 axis={axis!r}（允许值为 ±x/±y/±z 或 x/y/z）"
    face_key = str(to_face or "").strip().lower()
    if face_key not in VALID_FACES:
        return "manual_required", None, f"无效的基准面参数 to_face={to_face!r}（允许值为 ±x/±y/±z）"
    face_ax = face_key[1]
    if hole_ax == face_ax:
        return (
            "manual_required",
            None,
            f"孔轴向 {axis} 与基准面 {face_key} 法向平行，无法定义孔心到该面的垂直距离",
        )
    sel_key = str(select or "nearest").strip().lower() or "nearest"
    if sel_key not in VALID_HOLE_TO_FACE_SELECTS:
        return "manual_required", None, f"无效的孔选择策略 select={select!r}（允许值为 nearest/farthest/all）"
    if not of_shapes or not to_shapes:
        return "unmatched", None, "目标实体为空"

    all_holes = detect_inner_cylindrical_holes(of_shapes, hole_ax)
    if not all_holes:
        return "verified_fail", None, f"未在目标零件上检测到轴线平行于 {hole_ax.upper()} 轴的内圆柱孔"

    selected_holes = all_holes
    if count is not None:
        exp_cnt = int(count)
        clusters = _cluster_holes_by_diameter(all_holes)
        same_cnt = [cl for cl in clusters if len(cl) == exp_cnt]
        if same_cnt:
            if len(same_cnt) == 1:
                selected_holes = same_cnt[0]
            else:
                bb_to_tmp = _combined_bbox(to_shapes)
                fcoord_tmp = bb_to_tmp[_FACE_BBOX_INDEX[face_key]]
                fidx_tmp = _AXIS_INDEX[face_ax]

                def _cl_score(cl: list[dict[str, Any]]) -> float:
                    ds = [abs(h["center_3d"][fidx_tmp] - fcoord_tmp) for h in cl]
                    val = min(ds) if sel_key == "nearest" else (max(ds) if sel_key == "farthest" else sum(ds) / len(ds))
                    return abs(val - float(expected))

                selected_holes = min(same_cnt, key=_cl_score)
        elif len(all_holes) == exp_cnt:
            selected_holes = all_holes
        else:
            return (
                "verified_fail",
                None,
                f"孔数量不符：期望 {exp_cnt} 个，实测检出 {len(all_holes)} 个 {hole_ax.upper()} 轴向孔",
            )

    bb_to = _combined_bbox(to_shapes)
    face_coord = bb_to[_FACE_BBOX_INDEX[face_key]]
    face_idx = _AXIS_INDEX[face_ax]
    dists = [abs(h["center_3d"][face_idx] - face_coord) for h in selected_holes]

    exp_f = float(expected)
    lo = exp_f + tol[0] - 1e-6
    hi = exp_f + tol[1] + 1e-6

    if sel_key == "all":
        if all(lo <= d <= hi for d in dists):
            measured = round(sum(dists) / len(dists), 3)
            return (
                "verified_pass",
                measured,
                f"全部 {len(dists)} 个孔心至面 {face_key}({face_coord:.3f}) 距离命中：{min(dists):.3f}~{max(dists):.3f}mm",
            )
        worst = max(dists, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
        measured = round(worst, 3)
        return (
            "verified_fail",
            measured,
            f"全部 {len(dists)} 个孔心至面 {face_key} 距离越界（范围 {min(dists):.3f}~{max(dists):.3f}mm），"
            f"最偏 {measured}mm，期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm",
        )

    picked = min(dists) if sel_key == "nearest" else max(dists)
    measured = round(picked, 3)
    sel_cn = "最近" if sel_key == "nearest" else "最远"
    if lo <= measured <= hi:
        return (
            "verified_pass",
            measured,
            f"{sel_cn}孔心至面 {face_key}({face_coord:.3f}) 距离 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]（共 {len(dists)} 孔）",
        )
    return (
        "verified_fail",
        measured,
        f"{sel_cn}孔心至面 {face_key}({face_coord:.3f}) 距离期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm（共 {len(dists)} 孔）",
    )


def _solid_centroid(solid: Any) -> tuple[float, float, float] | None:
    """Return stable solid centroid (center of mass, falling back to bounding-box center)."""
    try:
        c = solid.Center()
        xyz = (float(c.x), float(c.y), float(c.z))
        if all(math.isfinite(v) for v in xyz):
            return xyz
    except Exception:
        pass
    try:
        bb = solid.BoundingBox()
        xyz = (0.5 * (float(bb.xmin) + float(bb.xmax)), 0.5 * (float(bb.ymin) + float(bb.ymax)), 0.5 * (float(bb.zmin) + float(bb.zmax)))
        if all(math.isfinite(v) for v in xyz):
            return xyz
    except Exception:
        pass
    return None


def measure_solid_span(
    of_shapes: list[Any],
    direction: str,
    expected: float,
    tol: list[float],
    *,
    count: int | None = None,
) -> tuple[str, float | None, str]:
    """Measure first-to-last centroid span of a multi-solid part projected onto `direction`."""
    dir_ax = normalize_axis_base(direction)
    if not dir_ax:
        return "manual_required", None, f"无效的投影方向 direction={direction!r}（允许值为 ±x/±y/±z 或 x/y/z）"
    solids = [s for sh in of_shapes for s in _get_solids(sh)]
    if len(solids) < 2:
        return (
            "manual_required",
            None,
            f"独立实体数不足 2 个（实测 {len(solids)} 个），无法测量多实体阵列首末中心距",
        )
    idx = _AXIS_INDEX[dir_ax]
    projs: list[float] = []
    for s in solids:
        c = _solid_centroid(s)
        if c is None:
            return "manual_required", None, "部分实体质心计算失败，降级人工核对"
        projs.append(c[idx])

    span = max(projs) - min(projs)
    measured = round(span, 3)

    if count is not None and len(solids) != int(count):
        return (
            "verified_fail",
            measured,
            f"实体数量不符：期望 {int(count)} 个，实测 {len(solids)} 个（沿 {dir_ax.upper()} 轴质心跨距 {measured}mm）",
        )

    exp_f = float(expected)
    lo = exp_f + tol[0] - 1e-6
    hi = exp_f + tol[1] + 1e-6
    if lo <= measured <= hi:
        return (
            "verified_pass",
            measured,
            f"沿 {dir_ax.upper()} 轴首末质心跨距 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]（{len(solids)} 个实体）",
        )
    return (
        "verified_fail",
        measured,
        f"沿 {dir_ax.upper()} 轴首末质心跨距期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm（{len(solids)} 个实体）",
    )


def _resolve_target(restored: dict[str, tuple[Any, Any]], ref: Any) -> tuple[bool, list[Any]]:
    if ref == "*":
        if not restored:
            return False, []
        return True, [shape for shape, _ in restored.values()]
    refs = [ref] if isinstance(ref, str) else ([str(x).strip() for x in ref if str(x or "").strip()] if isinstance(ref, list) else [])
    if not refs:
        return False, []
    shapes: list[Any] = []
    for pid in refs:
        if pid not in restored:
            return False, []
        shapes.append(restored[pid][0])
    return True, shapes


def _format_tol(tol: Any) -> list[float]:
    if isinstance(tol, (list, tuple)) and len(tol) == 2:
        return [float(tol[0]), float(tol[1])]
    if isinstance(tol, (int, float)) and not isinstance(tol, bool):
        t = abs(float(tol))
        return [-t, t]
    return [0.0, 0.0]


_REQUIRED_SOURCES = ("drawing", "user_confirmed", "user_supplied")


def verify_against_reading_spec(
    restored: dict[str, tuple[Any, Any]],
    reading_spec: dict[str, Any],
    *,
    part_manifest: dict[str, Any] | None = None,
    mode: str = "shadow",
    new_measures_mode: str | None = None,
) -> dict[str, Any]:
    """Verify restored STEP shapes independently against frozen `reading_spec`."""
    eff_new_mode = resolve_new_measures_mode(new_measures_mode)
    spec_parts = reading_spec.get("parts") or []
    spec_part_ids = {p["part_id"] for p in spec_parts if isinstance(p, dict) and p.get("part_id")}
    missing_drawing_parts: list[str] = []
    solid_count_mismatches: list[dict[str, Any]] = []

    for p in spec_parts:
        if not isinstance(p, dict):
            continue
        pid = p.get("part_id")
        if not pid or p.get("source") not in _REQUIRED_SOURCES:
            continue
        if pid not in restored:
            missing_drawing_parts.append(pid)
            continue
        actual_cnt = len(_get_solids(restored[pid][0]))
        exp_cnt = int(p.get("expected_solids") or 1)
        if actual_cnt != exp_cnt:
            solid_count_mismatches.append(
                {"part_id": pid, "expected_solids": exp_cnt, "actual_solids": actual_cnt}
            )

    extra_in_model = sorted(k for k in restored if k not in spec_part_ids)
    part_manifest_diff = {
        "missing_drawing_parts": missing_drawing_parts,
        "solid_count_mismatches": solid_count_mismatches,
        "extra_in_model": extra_in_model,
    }

    items: list[dict[str, Any]] = []
    blocking_details: list[str] = []

    for pid in missing_drawing_parts:
        blocking_details.append(f"缺少图纸必需部件 `{pid}`")
    for mm in solid_count_mismatches:
        blocking_details.append(
            f"部件 `{mm['part_id']}` 实体数不一致：图纸期望 {mm['expected_solids']}，模型实际 {mm['actual_solids']}"
        )

    def _maybe_block(measure_name: str, msg: str, *, item_source: str = "drawing") -> None:
        if item_source == "external":
            return
        if measure_name in NEW_MEASURES and eff_new_mode != "gate":
            return
        blocking_details.append(msg)

    for d in reading_spec.get("dimensions") or []:
        if not isinstance(d, dict):
            continue
        did = str(d.get("id") or "")
        measure = str(d.get("measure") or "manual")
        expected = d.get("value")
        tol = _format_tol(d.get("tol"))
        rank = d.get("rank")
        of_ref = d.get("of")
        to_ref = d.get("to")
        source = str(d.get("source") or "drawing")

        base_entry: dict[str, Any] = {
            "id": did,
            "desc": str(d.get("desc") or did),
            "measure": measure,
            "rank": rank,
            "of": of_ref,
            "to": to_ref,
            "expected": expected,
            "tol": tol,
            "measured": None,
            "status": "manual_required",
            "source": source,
            "page": int(d.get("page") or 1),
            "bbox": d.get("bbox"),
            "bbox_confidence": d.get("bbox_confidence") or "low_confidence_vision",
            "detail": "",
        }
        if d.get("ref"):
            base_entry["ref"] = str(d["ref"])
        if d.get("ext_ref"):
            base_entry["ext_ref"] = str(d["ext_ref"])
        if source == "external":
            base_entry["non_blocking_external"] = True
        for extra_k in ("of_face", "to_face", "axis", "mode", "direction", "count", "select"):
            if d.get(extra_k) is not None:
                base_entry[extra_k] = d[extra_k]
        if measure in NEW_MEASURES and eff_new_mode != "gate":
            base_entry["shadow"] = True

        if measure == "not_applicable":
            base_entry["status"] = "not_applicable"
            base_entry["reason"] = str(d.get("reason") or "非三维几何测量项")
            base_entry["detail"] = base_entry["reason"]
            items.append(base_entry)
            continue

        if measure == "manual":
            base_entry["status"] = "manual_required"
            base_entry["reason"] = str(d.get("reason") or "图纸局部/工艺细节需人工确认")
            base_entry["detail"] = base_entry["reason"]
            base_entry["manual_category"] = classify_manual_category(
                d.get("manual_category"),
                base_entry["desc"],
                base_entry["reason"],
                is_dimension=True,
                value=expected,
                item_id=did,
                of=of_ref,
            )
            items.append(base_entry)
            continue

        of_ok, of_shapes = _resolve_target(restored, of_ref)
        if measure == "exists":
            total_s = sum(len(_get_solids(sh)) for sh in of_shapes) if of_ok else 0
            base_entry["measured"] = total_s
            if of_ok and total_s >= 1:
                base_entry["status"] = "verified_pass"
                base_entry["detail"] = f"部件 `{of_ref}` 存在（{total_s} 个实体）"
            else:
                base_entry["status"] = "verified_fail"
                base_entry["detail"] = f"图纸要求部件 `{of_ref}` 不存在或无实体"
                _maybe_block(measure, f"{did} (`{of_ref}` exists): {base_entry['detail']}", item_source=source)
        elif measure == "count":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` count): 未匹配到零件 `{of_ref}`", item_source=source)
            else:
                actual = sum(len(_get_solids(sh)) for sh in of_shapes)
                exp_int = int(round(float(expected)))
                base_entry["measured"] = actual
                if actual == exp_int:
                    base_entry["status"] = "verified_pass"
                    base_entry["detail"] = f"实体数 {actual} == {exp_int}"
                else:
                    base_entry["status"] = "verified_fail"
                    base_entry["detail"] = f"期望实体数 {exp_int}，实测 {actual}"
                    _maybe_block(measure, f"{did} (`{of_ref}` count): 期望 {exp_int}，实测 {actual}", item_source=source)
        elif measure == "extent":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` extent): 未匹配到零件 `{of_ref}`", item_source=source)
            else:
                s_min, s_mid, s_max = _combined_sorted_extents(of_shapes)
                picked = s_min if rank == "min" else (s_mid if rank == "mid" else s_max)
                measured = round(picked, 3)
                base_entry["measured"] = measured
                exp_f = float(expected)
                lo = exp_f + tol[0] - 1e-6
                hi = exp_f + tol[1] + 1e-6
                if lo <= measured <= hi:
                    base_entry["status"] = "verified_pass"
                    base_entry["detail"] = f"实测 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]"
                else:
                    base_entry["status"] = "verified_fail"
                    base_entry["detail"] = f"期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm"
                    _maybe_block(
                        measure,
                        f"{did} (`{of_ref}` {rank or 'max'}): 期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]，实测 {measured}",
                        item_source=source,
                    )
        elif measure == "single_solid_extent":
            solids = [s for sh in of_shapes for s in _get_solids(sh)] if of_ok else []
            if not of_ok or not solids or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}` 或实体为空"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` single_solid_extent): 未匹配到零件 `{of_ref}`", item_source=source)
            else:
                idx = 0 if rank == "min" else (1 if rank == "mid" else 2)
                vals = [_combined_sorted_extents([s])[idx] for s in solids]
                exp_f = float(expected)
                lo = exp_f + tol[0] - 1e-6
                hi = exp_f + tol[1] + 1e-6
                if all(lo <= v <= hi for v in vals):
                    measured = round(sum(vals) / len(vals), 3)
                    base_entry["measured"] = measured
                    base_entry["status"] = "verified_pass"
                    base_entry["detail"] = (
                        f"逐实体单件包围盒 {len(vals)} 个实体全部命中：{min(vals):.3f}~{max(vals):.3f}mm"
                    )
                else:
                    worst = max(vals, key=lambda v: 0.0 if lo <= v <= hi else (lo - v if v < lo else v - hi))
                    measured = round(worst, 3)
                    base_entry["measured"] = measured
                    base_entry["status"] = "verified_fail"
                    base_entry["detail"] = (
                        f"逐实体单件包围盒 {len(vals)} 个实体越界：范围 {min(vals):.3f}~{max(vals):.3f}mm，"
                        f"最偏 {measured}mm 期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]"
                    )
                    _maybe_block(measure, f"{did} (`{of_ref}` {rank or 'max'}): {base_entry['detail']}", item_source=source)
        elif measure == "pitch":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` pitch): 未匹配到零件 `{of_ref}`", item_source=source)
            else:
                pitch = _min_centroid_pitch(of_shapes)
                if pitch is None:
                    base_entry["measured"] = None
                    base_entry["status"] = "verified_fail"
                    base_entry["detail"] = "目标实体数不足 2 个，无法测量中心距"
                    _maybe_block(measure, f"{did} (`{of_ref}` pitch): 实体不足 2 个", item_source=source)
                else:
                    measured = round(pitch, 3)
                    base_entry["measured"] = measured
                    exp_f = float(expected)
                    if (exp_f + tol[0] - 1e-6) <= measured <= (exp_f + tol[1] + 1e-6):
                        base_entry["status"] = "verified_pass"
                        base_entry["detail"] = f"中心距 {measured}mm ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]"
                    else:
                        base_entry["status"] = "verified_fail"
                        base_entry["detail"] = f"期望中心距 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm"
                        _maybe_block(
                            measure,
                            f"{did} (`{of_ref}` pitch): 期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]，实测 {measured}",
                            item_source=source,
                        )
        elif measure == "touch":
            to_ok, to_shapes = _resolve_target(restored, to_ref)
            if not of_ok or not to_ok:
                missing_pair = []
                if not of_ok:
                    missing_pair.append(str(of_ref))
                if not to_ok:
                    missing_pair.append(str(to_ref))
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"未匹配到接触部件：{', '.join(missing_pair)}"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} touch): {base_entry['detail']}", item_source=source)
            else:
                ok_touch, gap_mm, detail = _solids_touch_check(of_shapes, to_shapes, max_gap=0.05)
                base_entry["measured"] = gap_mm
                base_entry["status"] = "verified_pass" if ok_touch else "verified_fail"
                base_entry["detail"] = detail
                if not ok_touch:
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} touch): {detail}", item_source=source)
        elif measure == "face_offset":
            to_ok, to_shapes = _resolve_target(restored, to_ref)
            if not of_ok or not to_ok or expected is None:
                missing_pair = []
                if not of_ok:
                    missing_pair.append(str(of_ref))
                if not to_ok:
                    missing_pair.append(str(to_ref))
                base_entry["status"] = "unmatched"
                base_entry["detail"] = (
                    f"未匹配到端面距目标部件：{', '.join(missing_pair)}"
                    if missing_pair
                    else "缺少期望端面距数值"
                )
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} face_offset): {base_entry['detail']}")
            else:
                measured, detail = measure_face_offset(
                    of_shapes, str(d.get("of_face") or ""), to_shapes, str(d.get("to_face") or "")
                )
                if measured is None:
                    base_entry["status"] = "manual_required"
                    base_entry["detail"] = detail
                    base_entry["manual_category"] = "geometry"
                else:
                    base_entry["measured"] = measured
                    exp_f = float(expected)
                    if (exp_f + tol[0] - 1e-6) <= measured <= (exp_f + tol[1] + 1e-6):
                        base_entry["status"] = "verified_pass"
                        base_entry["detail"] = f"{detail} ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]"
                    else:
                        base_entry["status"] = "verified_fail"
                        base_entry["detail"] = f"期望端面距 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm（{detail}）"
                        _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} face_offset): {base_entry['detail']}", item_source=source)
        elif measure == "gap":
            to_ok, to_shapes = _resolve_target(restored, to_ref)
            if not of_ok or not to_ok or expected is None:
                missing_pair = []
                if not of_ok:
                    missing_pair.append(str(of_ref))
                if not to_ok:
                    missing_pair.append(str(to_ref))
                base_entry["status"] = "unmatched"
                base_entry["detail"] = (
                    f"未匹配到间隙目标部件：{', '.join(missing_pair)}"
                    if missing_pair
                    else "缺少期望间隙数值"
                )
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} gap): {base_entry['detail']}")
            else:
                measured, detail = measure_brep_gap(of_shapes, to_shapes)
                if measured is None:
                    base_entry["status"] = "manual_required"
                    base_entry["detail"] = detail
                    base_entry["manual_category"] = "geometry"
                else:
                    base_entry["measured"] = measured
                    exp_f = float(expected)
                    if (exp_f + tol[0] - 1e-6) <= measured <= (exp_f + tol[1] + 1e-6):
                        base_entry["status"] = "verified_pass"
                        base_entry["detail"] = f"{detail} ∈ [{exp_f + tol[0]:g}, {exp_f + tol[1]:g}]"
                    else:
                        base_entry["status"] = "verified_fail"
                        base_entry["detail"] = f"期望最小间隙 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]mm，实测 {measured}mm"
                        _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} gap): {base_entry['detail']}", item_source=source)
        elif measure == "hole_diameter":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` hole_diameter): 未匹配到零件 `{of_ref}`")
            else:
                st, measured, detail = measure_hole_diameter(
                    of_shapes,
                    str(d.get("axis") or ""),
                    float(expected),
                    tol,
                    count=int(d["count"]) if d.get("count") is not None else None,
                )
                base_entry["status"] = st
                base_entry["measured"] = measured
                base_entry["detail"] = detail
                if st == "manual_required":
                    base_entry["manual_category"] = "geometry"
                elif st == "verified_fail":
                    _maybe_block(measure, f"{did} (`{of_ref}` hole_diameter): {detail}", item_source=source)
        elif measure == "hole_pitch":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` hole_pitch): 未匹配到零件 `{of_ref}`")
            else:
                st, measured, detail = measure_hole_pitch(
                    of_shapes,
                    str(d.get("axis") or ""),
                    str(d.get("mode") or ""),
                    float(expected),
                    tol,
                    direction=str(d["direction"]) if d.get("direction") else None,
                    count=int(d["count"]) if d.get("count") is not None else None,
                )
                base_entry["status"] = st
                base_entry["measured"] = measured
                base_entry["detail"] = detail
                if st == "manual_required":
                    base_entry["manual_category"] = "geometry"
                elif st == "verified_fail":
                    _maybe_block(measure, f"{did} (`{of_ref}` hole_pitch): {detail}", item_source=source)
        elif measure == "hole_to_face":
            to_ok, to_shapes = _resolve_target(restored, to_ref)
            if not of_ok or not to_ok or expected is None:
                missing_pair = []
                if not of_ok:
                    missing_pair.append(str(of_ref))
                if not to_ok:
                    missing_pair.append(str(to_ref))
                base_entry["status"] = "unmatched"
                base_entry["detail"] = (
                    f"未匹配到孔到面目标部件：{', '.join(missing_pair)}"
                    if missing_pair
                    else "缺少期望孔到面距离数值"
                )
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} hole_to_face): {base_entry['detail']}")
            else:
                st, measured, detail = measure_hole_to_face(
                    of_shapes,
                    str(d.get("axis") or ""),
                    to_shapes,
                    str(d.get("to_face") or ""),
                    float(expected),
                    tol,
                    select=str(d.get("select") or "nearest"),
                    count=int(d["count"]) if d.get("count") is not None else None,
                )
                base_entry["status"] = st
                base_entry["measured"] = measured
                base_entry["detail"] = detail
                if st == "manual_required":
                    base_entry["manual_category"] = "geometry"
                elif st == "verified_fail":
                    _maybe_block(measure, f"{did} (`{of_ref}`->{to_ref} hole_to_face): {detail}", item_source=source)
        elif measure == "solid_span":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    _maybe_block(measure, f"{did} (`{of_ref}` solid_span): 未匹配到零件 `{of_ref}`")
            else:
                st, measured, detail = measure_solid_span(
                    of_shapes,
                    str(d.get("direction") or ""),
                    float(expected),
                    tol,
                    count=int(d["count"]) if d.get("count") is not None else None,
                )
                base_entry["status"] = st
                base_entry["measured"] = measured
                base_entry["detail"] = detail
                if st == "manual_required":
                    base_entry["manual_category"] = "geometry"
                elif st == "verified_fail":
                    _maybe_block(measure, f"{did} (`{of_ref}` solid_span): {detail}", item_source=source)
        else:
            base_entry["status"] = "manual_required"
            base_entry["detail"] = f"未识别测量类型 {measure!r}，降级人工核对"
            base_entry["manual_category"] = classify_manual_category(
                d.get("manual_category"),
                base_entry["desc"],
                base_entry["detail"],
                is_dimension=True,
                value=expected,
                item_id=did,
                of=of_ref,
            )

        items.append(base_entry)

    for note in reading_spec.get("technical_notes") or []:
        if not isinstance(note, dict):
            continue
        hint = "not_applicable" if note.get("status_hint") == "not_applicable" else "manual_required"
        note_desc = str(note.get("text") or "")
        note_reason = str(note.get("reason") or "技术要求需人工目视核对")
        note_entry: dict[str, Any] = {
            "id": str(note.get("id") or "N"),
            "desc": note_desc,
            "measure": "manual" if hint == "manual_required" else "not_applicable",
            "rank": None,
            "of": None,
            "to": None,
            "expected": None,
            "tol": [0.0, 0.0],
            "measured": None,
            "status": hint,
            "source": "drawing",
            "page": int(note.get("page") or 1),
            "bbox": note.get("bbox"),
            "bbox_confidence": note.get("bbox_confidence") or "low_confidence_vision",
            "reason": note_reason,
            "detail": note_reason,
        }
        if hint == "manual_required":
            note_entry["manual_category"] = classify_manual_category(
                note.get("manual_category"),
                note_desc,
                note_reason,
                is_dimension=False,
                item_id=note_entry["id"],
            )
        items.append(note_entry)

    counts = {
        "total": len(items),
        "verified_pass": sum(1 for it in items if it["status"] == "verified_pass"),
        "verified_fail": sum(1 for it in items if it["status"] == "verified_fail"),
        "manual_required": sum(1 for it in items if it["status"] == "manual_required"),
        "unmatched": sum(1 for it in items if it["status"] == "unmatched"),
        "not_applicable": sum(1 for it in items if it["status"] == "not_applicable"),
    }
    auto_denom = counts["verified_pass"] + counts["verified_fail"]
    auto_pass_rate = round(counts["verified_pass"] / auto_denom, 4) if auto_denom > 0 else None
    auto_checked_rate = round(auto_denom / counts["total"], 4) if counts["total"] > 0 else 0.0

    return {
        "schema": "independent-verify-v1",
        "mode": mode,
        "new_measures_mode": eff_new_mode,
        "reading_version": int(reading_spec.get("version") or 1),
        "disclaimer": "覆盖率基于已识别标注清单，不代表原图全部标注均已检出。",
        "part_manifest_diff": part_manifest_diff,
        "counts": counts,
        "auto_checked_rate": auto_checked_rate,
        "auto_pass_rate": auto_pass_rate,
        "blocking_failures": len(blocking_details),
        "blocking_details": blocking_details,
        "items": items,
    }
