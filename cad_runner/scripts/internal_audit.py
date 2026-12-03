"""Read-only geometric internal self-audit for delivered STEP assemblies."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import time
from typing import Any

import cadquery as cq

try:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_IN
    from OCP.gp import gp_Pnt
except ImportError:  # pragma: no cover - fallback when OCP direct classifier is unavailable
    Bnd_Box = None  # type: ignore[assignment]
    BRepBndLib = None  # type: ignore[assignment]
    BRepClass3d_SolidClassifier = None  # type: ignore[assignment]
    TopAbs_IN = None  # type: ignore[assignment]
    gp_Pnt = None  # type: ignore[assignment]

try:
    from cad_runner.scripts.build_cad import _aabb_gap, bounds, infer_material, placed_parts
    from cad_runner.scripts.part_contract import ROLE_TO_AUDIT
except ImportError:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    from build_cad import _aabb_gap, bounds, infer_material, placed_parts
    from part_contract import ROLE_TO_AUDIT


ELECTRICAL_CONTACT_GAP_MM = 0.05
MECHANICAL_CONTACT_GAP_MM = 0.10
CONTACT_GAP_MM = ELECTRICAL_CONTACT_GAP_MM
AABB_COARSE_GAP_MM = 1.0
INTERSECT_AABB_OVERLAP_MIN_MM = 1e-4
FLUSH_DIST_MAX_MM = 1e-6
MIN_OVERLAP_VOL_MM3 = 1e-4

MINOR_OVERLAP_MAX_VOL_MM3 = 0.5
MINOR_OVERLAP_MAX_RATIO = 0.05
WARN_GENERAL_MIN_RATIO = 0.15
SEVERE_GENERAL_MIN_VOL_MM3 = 0.25
SEVERE_GENERAL_MIN_RATIO = 0.25
SEVERE_WIRE_MIN_VOL_MM3 = 0.05
SEVERE_WIRE_MIN_RATIO = 0.05

DEFAULT_MAX_INTERSECT_PAIRS = 500
DEFAULT_MAX_FACES_PER_PAIR = 500
DEFAULT_CONTACT_TIME_BUDGET_SECONDS = 5.0
DEFAULT_TIME_BUDGET_SECONDS = 5.0
HEAVY_SOLID_FACE_THRESHOLD = 30

_EXPLICIT_WIRE_LEAD_HINTS = (
    "wires",
    "wire",
    "leads",
    "lead",
    "引线",
    "导线",
    "铜线",
    "铜丝",
    "铜芯",
    "导芯",
    "导体",
    "分线铜芯",
    "内引线",
    "上锡线",
    "浸锡端",
    "conductor",
)

_CONTACT_HINTS = (
    "pin",
    "blade",
    "contact",
    "terminal",
    "socket",
    "clip",
    "插脚",
    "插片",
    "插针",
    "插孔",
    "触点",
    "端子",
    "公针",
    "母针",
    "母触点",
    "接触套",
    "接触区",
    "簧片",
    "动触片",
    "定触片",
    "接线片",
)
_NON_PIN_HARDWARE_HINTS = (
    "shield",
    "xshield",
    "foil",
    "midplate",
    "divider",
    "clamp",
    "locks",
    "tabs",
    "nut",
    "ring",
    "collar",
    "seal",
    "flange",
    "plate",
    "shield",
    "屏蔽",
    "隔片",
    "固定脚",
    "固定片",
    "法兰",
    "安装板",
    "压帽",
    "压盖",
    "锁紧",
    "密封",
)
_PIN_OVER_TAB_HINTS = ("触点", "插针", "插脚", "插片", "插孔", "pin", "contact", "terminal", "簧片", "端子")
_SOLDER_TAB_HINTS = ("焊脚", "焊片", "焊尾", "外套", "tab", "tail", "peg", "locks")

_CONDUCTOR_HINTS = (
    "conductor",
    "copper",
    "导体",
    "导芯",
    "铜芯",
    "铜线",
    "铜丝",
    "内引线",
    "分线铜芯",
    "浸锡端",
    "上锡线",
)
_OUTER_SHEATH_HINTS = (
    "jacket",
    "sheath",
    "shrink",
    "tape",
    "wrap",
    "splice",
    "外被",
    "护套",
    "热缩",
    "包扎",
    "布基",
    "套管",
    "胶带",
    "外护套",
)
_INSUL_WORD_HINTS = (
    "insul",
    "绝缘",
    "pvc",
)
_WIRE_CORE_HINTS = (
    "黑芯",
    "红芯",
    "蓝芯",
    "绿芯",
    "白芯",
    "黄芯",
    "棕芯",
    "橙芯",
    "橙白",
    "蓝白",
    "绿白",
    "棕白",
    "相线",
    "中性线",
    "保护地",
    "地线",
    "黑线",
    "红线",
    "白线",
    "绿线",
    "线芯",
    "core",
)
_SHELL_HINTS = (
    "overmold",
    "innermold",
    "housing",
    "insert",
    "plug",
    "cover",
    "body",
    "shell",
    "cap",
    "胶壳",
    "针座",
    "包胶",
    "外模",
    "内模",
    "外壳",
    "尾壳",
    "后盖",
    "本体",
    "壳体",
    "绝缘座",
    "绝缘体",
    "绝缘芯",
    "器具端",
    "插座",
)
_ENVELOPE_ROLES = frozenset({"outer_shell", "overmold", "housing", "cable_jacket", "insulator"})


@dataclass
class SolidNode:
    idx: int
    part_name: str
    solid_idx: int
    display_name: str
    role: str
    is_wire_core: bool
    solid: cq.Solid
    bbox: tuple[float, float, float, float, float, float]
    volume: float
    face_count: int


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        p = self.parent
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.parent[rb] = ra
        return True


_LEGACY_MANIFEST_ROLE_MAP: dict[str, tuple[str, bool]] = {
    "overmold": ("outer_shell", False),
    "housing": ("outer_shell", False),
}


def _manifest_role_info(raw_role: str | None) -> tuple[str, bool] | None:
    if not raw_role:
        return None
    r = str(raw_role).strip().lower()
    if r in ROLE_TO_AUDIT:
        return ROLE_TO_AUDIT[r]
    if r in _LEGACY_MANIFEST_ROLE_MAP:
        return _LEGACY_MANIFEST_ROLE_MAP[r]
    return ("other", False)


def _normalize_manifest_role(raw_role: str | None) -> str | None:
    info = _manifest_role_info(raw_role)
    return info[0] if info is not None else None


def infer_part_role(
    part_name: str,
    display_name: str,
    rgb: tuple[float, float, float],
    *,
    explicit_material: str | None = None,
    manifest_role: str | None = None,
) -> tuple[str, bool]:
    """Return canonical role and whether this part represents an individual wire core/conductor."""
    manifest_info = _manifest_role_info(manifest_role)
    if manifest_info is not None:
        return manifest_info

    text = f"{part_name} {display_name}".lower()
    has_outer_sheath = any(k in text for k in _OUTER_SHEATH_HINTS)
    has_wire_core = any(k in text for k in _WIRE_CORE_HINTS)

    material = infer_material(part_name, display_name, rgb, explicit_material)

    # Reject shields/drains early before pin/conductor checks
    if any(k in text for k in ("shield", "xshield", "屏蔽", "引出线", "drain")):
        return "other", False

    has_contact_word = any(k in text for k in _CONTACT_HINTS)
    has_non_pin_hw = any(k in text for k in _NON_PIN_HARDWARE_HINTS)
    has_tab_word = any(k in text for k in _SOLDER_TAB_HINTS)
    has_strong_pin = any(k in text for k in _PIN_OVER_TAB_HINTS)
    has_insul_word = any(k in text for k in _INSUL_WORD_HINTS)
    has_explicit_wire_lead = any(k in text for k in _EXPLICIT_WIRE_LEAD_HINTS)
    looks_like_plastic = has_outer_sheath or has_insul_word or any(k in text for k in ("胶壳", "针座", "housing", "overmold"))

    # 1. Explicit copper/wire/lead parts win over substring matches like "socket"/"plug"/"pin"
    # (e.g. SocketWires, PlugWires, P1Leads, PinLeads -> conductor, never pin).
    has_any_jacket = has_outer_sheath or has_insul_word
    if has_explicit_wire_lead and not has_any_jacket and not has_non_pin_hw:
        if material == "metal_copper" or (
            not looks_like_plastic and (material.startswith("metal_") or not has_strong_pin)
        ):
            return "conductor", True

    # 2. Contact pins / terminals (never confuse brass/bronze pins with copper conductors)
    if has_contact_word and not looks_like_plastic:
        if not has_non_pin_hw and (not has_tab_word or has_strong_pin):
            if material.startswith("metal_") or has_strong_pin:
                return "pin", False

    # 3. Remaining conductors (avoid matching bare "铜" on alloys, and avoid jacket/insulation names)
    has_conductor_word = any(k in text for k in _CONDUCTOR_HINTS)
    if has_conductor_word and not has_any_jacket:
        return "conductor", True
    if material == "metal_copper" and not has_non_pin_hw and not has_any_jacket and not has_contact_word:
        return "conductor", True

    # 3. Insulated wire cores vs outer harness jackets/sleeves
    if has_wire_core and not material.startswith("metal_") and not has_outer_sheath:
        return "cable_jacket", True
    if has_outer_sheath or has_insul_word:
        is_core = has_wire_core and not has_outer_sheath
        return "cable_jacket", is_core

    # 4. Connector housings / overmolds / shells
    if any(k in text for k in _SHELL_HINTS):
        return "outer_shell", False

    return "other", False


def _load_metadata(labels_path: Path | None) -> dict[str, Any]:
    if labels_path is None:
        return {}
    raw = json.loads(labels_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Metadata JSON must be an object")
    if "validation" in raw and isinstance(raw["validation"], dict):
        val = raw["validation"]
        return {
            "part_labels": val.get("part_labels") or {},
            "expected_solids": val.get("solids"),
            "part_manifest": val.get("part_manifest"),
            "materials": val.get("materials"),
            "harness": val.get("harness"),
            "verify_labels": bool(val.get("part_labels")),
        }
    return {
        "part_labels": raw.get("part_labels") if "part_labels" in raw else raw,
        "expected_solids": raw.get("expected_solids") if "expected_solids" in raw else raw.get("solids"),
        "part_manifest": raw.get("part_manifest"),
        "materials": raw.get("materials"),
        "harness": raw.get("harness"),
        "verify_labels": True,
    }


def _load_step_parts(
    step_path: Path,
    *,
    part_labels: dict[str, str] | None = None,
    part_manifest: dict[str, dict] | None = None,
) -> dict[str, tuple[Any, Any]]:
    try:
        return placed_parts(cq.Assembly.load(str(step_path)))
    except ValueError as exc:
        if "does not contain an assembly" not in str(exc).lower():
            raise
        shape = cq.importers.importStep(str(step_path)).val()
        if part_manifest and len(part_manifest) == 1:
            part_name = next(iter(part_manifest))
        elif part_labels and len(part_labels) == 1:
            part_name = next(iter(part_labels))
        else:
            part_name = step_path.stem or "Part"
        return {part_name: (shape, None)}


def _check_manifest(
    restored: dict[str, tuple[Any, Any]],
    *,
    part_labels: dict[str, str] | None,
    expected_solids: int | None,
    part_manifest: dict[str, dict] | None,
    verify_labels: bool,
) -> list[str]:
    issues: list[str] = []
    actual_parts = set(restored.keys())
    total_solids = sum(len(shape.Solids()) for shape, _ in restored.values())

    if part_manifest:
        expected_parts = set(part_manifest.keys())
        missing = sorted(expected_parts - actual_parts)
        extra = sorted(actual_parts - expected_parts)
        if missing:
            issues.append(f"缺少声明部件: {', '.join(missing)}")
        if extra:
            issues.append(f"存在未声明部件: {', '.join(extra)}")
        for pname, spec in part_manifest.items():
            if pname in restored and isinstance(spec, dict) and spec.get("expected_solids") is not None:
                got_solids = len(restored[pname][0].Solids())
                exp_part_solids = int(spec["expected_solids"])
                if got_solids != exp_part_solids:
                    issues.append(f"部件 {pname} 实体数不符: 预期 {exp_part_solids}, 实测 {got_solids}")
    elif verify_labels and part_labels:
        expected_parts = set(part_labels.keys())
        missing = sorted(expected_parts - actual_parts)
        extra = sorted(actual_parts - expected_parts)
        if missing:
            issues.append(f"缺少预期部件: {', '.join(missing)}")
        if extra:
            issues.append(f"存在多余部件: {', '.join(extra)}")

    if expected_solids is not None and total_solids != int(expected_solids):
        issues.append(f"总实体数不符: 预期 {int(expected_solids)}, 实测 {total_solids}")

    return issues


def _min_distance_to_targets(node: SolidNode, targets: list[SolidNode]) -> tuple[str | None, float | None]:
    if not targets:
        return None, None
    ranked = sorted(targets, key=lambda t: _aabb_gap(node.bbox, t.bbox))
    best_dist: float | None = None
    best_label: str | None = None
    for cand in ranked:
        aabb_lb = _aabb_gap(node.bbox, cand.bbox)
        if best_dist is not None and aabb_lb > best_dist + 1e-6:
            break
        d = float(node.solid.distance(cand.solid))
        if best_dist is None or d < best_dist:
            best_dist = d
            best_label = f"{cand.part_name}#{cand.solid_idx}"
    return best_label, best_dist


def _aabb_overlap(ba: tuple[float, ...], bb: tuple[float, ...]) -> tuple[float, float, float]:
    return (
        min(ba[3], bb[3]) - max(ba[0], bb[0]),
        min(ba[4], bb[4]) - max(ba[1], bb[1]),
        min(ba[5], bb[5]) - max(ba[2], bb[2]),
    )


def _aabb_inside(inner: tuple[float, ...], outer: tuple[float, ...], tol: float = 1e-4) -> bool:
    return (
        inner[0] >= outer[0] - tol
        and inner[1] >= outer[1] - tol
        and inner[2] >= outer[2] - tol
        and inner[3] <= outer[3] + tol
        and inner[4] <= outer[4] + tol
        and inner[5] <= outer[5] + tol
    )


def _solid_vertex_inside(outer_solid: cq.Solid, inner_solid: cq.Solid) -> bool:
    if BRepClass3d_SolidClassifier is None or gp_Pnt is None or TopAbs_IN is None:
        return False
    verts = inner_solid.Vertices()
    if not verts:
        return False
    pt = verts[0].Center()
    clf = BRepClass3d_SolidClassifier(outer_solid.wrapped, gp_Pnt(pt.x, pt.y, pt.z), 1e-6)
    return clf.State() == TopAbs_IN


def _fast_face_bounds(shape: Any) -> tuple[float, float, float, float, float, float]:
    if Bnd_Box is not None and BRepBndLib is not None:
        box = Bnd_Box()
        BRepBndLib.Add_s(shape.wrapped, box, False)
        return box.Get()
    return bounds(shape)


def _solids_touch_within(
    na: SolidNode,
    nb: SolidNode,
    face_cache: dict[int, list[tuple[Any, tuple[float, ...]]]],
    *,
    check_mech: bool,
    check_elec: bool,
) -> tuple[bool, bool]:
    """Return ``(mech_touch <= 0.10 mm, elec_touch <= 0.05 mm)`` accurately."""
    max_gap = MECHANICAL_CONTACT_GAP_MM if check_mech else ELECTRICAL_CONTACT_GAP_MM
    if max(na.face_count, nb.face_count) > HEAVY_SOLID_FACE_THRESHOLD:
        if na.idx not in face_cache:
            face_cache[na.idx] = [(f, _fast_face_bounds(f)) for f in na.solid.Faces()]
        if nb.idx not in face_cache:
            face_cache[nb.idx] = [(f, _fast_face_bounds(f)) for f in nb.solid.Faces()]
        cands: list[tuple[float, Any, Any]] = []
        aabb_pad = max_gap + 0.01
        for fa, bfa in face_cache[na.idx]:
            if _aabb_gap(bfa, nb.bbox) > aabb_pad:
                continue
            for fb, bfb in face_cache[nb.idx]:
                fgap = _aabb_gap(bfa, bfb)
                if fgap <= aabb_pad:
                    cands.append((fgap, fa, fb))
        cands.sort(key=lambda item: item[0])
        mech_hit = False
        for fgap, fa, fb in cands:
            if mech_hit and (not check_elec or fgap > ELECTRICAL_CONTACT_GAP_MM + 0.01):
                break
            d = float(fa.distance(fb))
            if d <= ELECTRICAL_CONTACT_GAP_MM + 1e-6:
                return True, True
            if check_mech and d <= MECHANICAL_CONTACT_GAP_MM + 1e-6:
                if not check_elec:
                    return True, False
                mech_hit = True
        if mech_hit:
            return True, False
        if max(na.face_count, nb.face_count) <= 200 and (
            (_aabb_inside(na.bbox, nb.bbox) and _solid_vertex_inside(nb.solid, na.solid))
            or (_aabb_inside(nb.bbox, na.bbox) and _solid_vertex_inside(na.solid, nb.solid))
        ):
            return True, True
        if BRepClass3d_SolidClassifier is not None:
            return False, False

    d = float(na.solid.distance(nb.solid))
    return d <= MECHANICAL_CONTACT_GAP_MM + 1e-6, d <= ELECTRICAL_CONTACT_GAP_MM + 1e-6


def audit_step(
    step_path: Path | str,
    *,
    part_labels: dict[str, str] | None = None,
    expected_solids: int | None = None,
    part_manifest: dict[str, dict] | None = None,
    materials: dict[str, str] | None = None,
    harness: dict[str, Any] | None = None,
    verify_labels: bool = False,
    max_intersect_pairs: int = DEFAULT_MAX_INTERSECT_PAIRS,
    max_faces_per_pair: int = DEFAULT_MAX_FACES_PER_PAIR,
    contact_time_budget_seconds: float = DEFAULT_CONTACT_TIME_BUDGET_SECONDS,
    time_budget_seconds: float = DEFAULT_TIME_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Load STEP assembly from disk and run the generic internal geometry audit."""
    t0 = time.monotonic()
    step_file = Path(step_path)
    manifest = dict(part_manifest or {})
    labels = dict(part_labels or {})
    restored = _load_step_parts(step_file, part_labels=labels or None, part_manifest=manifest or None)
    return audit_restored(
        restored,
        part_labels=labels or None,
        expected_solids=expected_solids,
        part_manifest=manifest or None,
        materials=materials,
        harness=harness,
        verify_labels=verify_labels,
        max_intersect_pairs=max_intersect_pairs,
        max_faces_per_pair=max_faces_per_pair,
        contact_time_budget_seconds=contact_time_budget_seconds,
        time_budget_seconds=time_budget_seconds,
        audit_started=t0,
    )


def audit_restored(
    restored: dict[str, tuple[Any, Any]],
    *,
    part_labels: dict[str, str] | None = None,
    expected_solids: int | None = None,
    part_manifest: dict[str, dict] | None = None,
    materials: dict[str, str] | None = None,
    harness: dict[str, Any] | None = None,
    verify_labels: bool = False,
    max_intersect_pairs: int = DEFAULT_MAX_INTERSECT_PAIRS,
    max_faces_per_pair: int = DEFAULT_MAX_FACES_PER_PAIR,
    contact_time_budget_seconds: float = DEFAULT_CONTACT_TIME_BUDGET_SECONDS,
    time_budget_seconds: float = DEFAULT_TIME_BUDGET_SECONDS,
    audit_started: float | None = None,
) -> dict[str, Any]:
    """Audit an already-restored ``{part_name: (shape, color)}`` mapping without reloading STEP."""
    t0 = audit_started if audit_started is not None else time.monotonic()
    labels = dict(part_labels or {})
    manifest = dict(part_manifest or {})
    explicit_materials = dict(materials or {})
    cable_parts = set(harness.get("cable_parts", ())) if isinstance(harness, dict) else set()

    manifest_issues = _check_manifest(
        restored,
        part_labels=labels or None,
        expected_solids=expected_solids,
        part_manifest=manifest or None,
        verify_labels=verify_labels,
    )

    nodes: list[SolidNode] = []
    part_summaries: list[dict[str, Any]] = []
    for part_name, (shape, color) in restored.items():
        display = str(labels.get(part_name, part_name))
        rgb = color.toTuple()[:3] if color is not None else (0.57, 0.64, 0.66)
        man_entry = manifest.get(part_name) if isinstance(manifest.get(part_name), dict) else {}
        role, is_wire_core = infer_part_role(
            part_name,
            display,
            rgb,
            explicit_material=explicit_materials.get(part_name),
            manifest_role=man_entry.get("role"),
        )
        if part_name in cable_parts and role == "conductor":
            is_wire_core = True
        solids = list(shape.Solids())
        part_summaries.append(
            {
                "part": part_name,
                "display_name": display,
                "role": role,
                "solid_count": len(solids),
            }
        )
        for s_idx, solid in enumerate(solids):
            nodes.append(
                SolidNode(
                    idx=len(nodes),
                    part_name=part_name,
                    solid_idx=s_idx,
                    display_name=display,
                    role=role,
                    is_wire_core=is_wire_core,
                    solid=solid,
                    bbox=bounds(solid),
                    volume=float(solid.Volume()),
                    face_count=len(solid.Faces()),
                )
            )

    # 1. Exact Solid Contact Graph (Union-Find pruned) + Direct Cross-part AABB Overlap Candidates
    pin_nodes = [nd for nd in nodes if nd.role == "pin"]
    conductor_nodes = [nd for nd in nodes if nd.role == "conductor"]
    envelope_nodes = [nd for nd in nodes if nd.role in _ENVELOPE_ROLES]
    check_virt_strip = bool(pin_nodes and conductor_nodes and envelope_nodes)

    uf_global = _UnionFind(len(nodes))
    uf_cond = _UnionFind(len(nodes))
    cond_target: int | None = conductor_nodes[0].idx if conductor_nodes else None
    if cond_target is not None:
        for nd in conductor_nodes[1:]:
            uf_cond.union(cond_target, nd.idx)

    conductive_roles = frozenset({"pin", "conductor"})
    contact_candidates: list[tuple[int, int, int, int, float, int, int]] = []
    candidate_intersect_pairs: list[tuple[float, int, int, int]] = []

    for i in range(len(nodes)):
        na = nodes[i]
        for j in range(i + 1, len(nodes)):
            nb = nodes[j]
            gap = _aabb_gap(na.bbox, nb.bbox)
            if gap <= MECHANICAL_CONTACT_GAP_MM + 0.01:
                same_part = 1 if na.part_name == nb.part_name else 0
                tier = 0 if gap <= ELECTRICAL_CONTACT_GAP_MM + 0.005 else 1
                max_faces = max(na.face_count, nb.face_count)
                if (
                    check_virt_strip
                    and gap <= ELECTRICAL_CONTACT_GAP_MM + 0.005
                    and na.role in conductive_roles
                    and nb.role in conductive_roles
                ):
                    prio = 0
                elif max_faces <= 200:
                    prio = 1
                elif na.role == "outer_shell" or nb.role == "outer_shell":
                    prio = 2
                else:
                    prio = 3
                face_sum = na.face_count + nb.face_count
                contact_candidates.append((same_part, prio, tier, face_sum, round(gap, 6), i, j))
            if na.part_name != nb.part_name:
                ox, oy, oz = _aabb_overlap(na.bbox, nb.bbox)
                if ox > INTERSECT_AABB_OVERLAP_MIN_MM and oy > INTERSECT_AABB_OVERLAP_MIN_MM and oz > INTERSECT_AABB_OVERLAP_MIN_MM:
                    box_vol = ox * oy * oz
                    if box_vol <= MIN_OVERLAP_VOL_MM3:
                        continue
                    min_vol = min(na.volume, nb.volume)
                    both_wires = na.is_wire_core and nb.is_wire_core
                    if (
                        not both_wires
                        and box_vol <= SEVERE_GENERAL_MIN_VOL_MM3
                        and min_vol > 1e-9
                        and box_vol < 0.05 * min_vol
                    ):
                        continue
                    upper_ratio = (box_vol / min_vol) if min_vol > 1e-9 else 0.0
                    candidate_intersect_pairs.append((-upper_ratio, na.face_count + nb.face_count, i, j))

    # Pin-conductor edges first, then outer_shell hubs, then light cross-part pairs so Union-Find skips redundant spline/heavy calls
    contact_candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))
    face_cache: dict[int, list[tuple[Any, tuple[float, ...]]]] = {}
    contact_deadline = time.monotonic() + float(contact_time_budget_seconds)
    contact_budget_exceeded = False
    skipped_pairs = 0
    skipped_pair_details: list[dict[str, Any]] = []
    budget_skipped_edges: list[tuple[int, int]] = []
    budget_skipped_cond_nodes: set[int] = set()

    for _, _, _, _, gap_lb, i, j in contact_candidates:
        na, nb = nodes[i], nodes[j]
        need_global = uf_global.find(i) != uf_global.find(j)
        need_cond = (
            check_virt_strip
            and gap_lb <= ELECTRICAL_CONTACT_GAP_MM + 0.005
            and na.role in conductive_roles
            and nb.role in conductive_roles
            and uf_cond.find(i) != uf_cond.find(j)
        )
        if not need_global and not need_cond:
            continue
        if time.monotonic() >= contact_deadline:
            contact_budget_exceeded = True
            skipped_pairs += 1
            if need_global:
                budget_skipped_edges.append((i, j))
            if need_cond:
                budget_skipped_cond_nodes.add(i)
                budget_skipped_cond_nodes.add(j)
            if len(skipped_pair_details) < 50:
                skipped_pair_details.append(
                    {
                        "a": f"{na.part_name}#{na.solid_idx}",
                        "b": f"{nb.part_name}#{nb.solid_idx}",
                        "reason": "contact_time_budget_exceeded",
                    }
                )
            continue
        mech_ok, elec_ok = _solids_touch_within(
            na,
            nb,
            face_cache,
            check_mech=need_global,
            check_elec=need_cond,
        )
        if mech_ok:
            uf_global.union(i, j)
        if need_cond and elec_ok:
            uf_cond.union(i, j)

    # 2. Connected components -> floating_solids (never falsely blame unverified components after budget exhaustion)
    floating_solids: list[dict[str, Any]] = []
    if len(nodes) > 1:
        comp_map: dict[int, list[int]] = {}
        for idx in range(len(nodes)):
            comp_map.setdefault(uf_global.find(idx), []).append(idx)
        if len(comp_map) > 1:
            components = sorted(
                comp_map.values(),
                key=lambda c: (len(c), sum(nodes[k].volume for k in c)),
                reverse=True,
            )
            unverified_roots: set[int] = set()
            if contact_budget_exceeded:
                for i, j in budget_skipped_edges:
                    ri, rj = uf_global.find(i), uf_global.find(j)
                    if ri != rj:
                        unverified_roots.add(ri)
                        unverified_roots.add(rj)
            main_nodes = [nodes[k] for k in components[0]]
            for comp in components[1:]:
                if uf_global.find(comp[0]) in unverified_roots:
                    continue
                for k in comp:
                    nd = nodes[k]
                    nearest, gap_mm = _min_distance_to_targets(nd, main_nodes)
                    floating_solids.append(
                        {
                            "part": nd.part_name,
                            "solid_idx": nd.solid_idx,
                            "role": nd.role,
                            "nearest_part": nearest,
                            "gap_mm": round(float(gap_mm or 0.0), 4),
                        }
                    )

    # 3. Virtual Strip Check (strip outer envelopes -> check pin-to-conductor continuity)
    virtual_strip_isolated: list[dict[str, Any]] = []
    disconnected_pin_parts: list[str] = []
    connected_pin_ids: set[int] = set()

    if check_virt_strip and cond_target is not None:
        cond_root = uf_cond.find(cond_target)
        connected_pin_ids = {nd.idx for nd in pin_nodes if uf_cond.find(nd.idx) == cond_root}
        pins_by_part: dict[str, list[SolidNode]] = {}
        for nd in pin_nodes:
            pins_by_part.setdefault(nd.part_name, []).append(nd)
            if nd.idx not in connected_pin_ids:
                nearest_c, gap_c = _min_distance_to_targets(nd, conductor_nodes)
                virtual_strip_isolated.append(
                    {
                        "part": nd.part_name,
                        "solid_idx": nd.solid_idx,
                        "nearest_conductor": nearest_c,
                        "gap_mm": round(float(gap_c or 0.0), 4),
                    }
                )

        for pname, psolids in sorted(pins_by_part.items()):
            connected_in_part = sum(1 for nd in psolids if nd.idx in connected_pin_ids)
            has_unverified_pin = any(nd.idx in budget_skipped_cond_nodes for nd in psolids)
            if connected_in_part == 0 and not has_unverified_pin:
                disconnected_pin_parts.append(pname)
            else:
                man_entry = manifest.get(pname) if isinstance(manifest.get(pname), dict) else {}
                if man_entry.get("expected_wired_solids") is not None and not has_unverified_pin:
                    if connected_in_part < int(man_entry["expected_wired_solids"]):
                        disconnected_pin_parts.append(pname)

    pin_conductor_summary = {
        "total_pins": len(pin_nodes),
        "connected_pins": len(connected_pin_ids),
    }

    # 4. Detailed Solid Interference Audit (highest upper-bound overlap ratio first)
    severe_interference: list[dict[str, Any]] = []
    interference_warnings: list[dict[str, Any]] = []
    minor_overlaps: list[dict[str, Any]] = []

    intersect_deadline = time.monotonic() + float(time_budget_seconds)
    checked_pairs = 0
    candidate_intersect_pairs.sort(key=lambda item: (item[0], item[1]))

    for _, _, i, j in candidate_intersect_pairs:
        na, nb = nodes[i], nodes[j]
        pair_a = f"{na.part_name}#{na.solid_idx}"
        pair_b = f"{nb.part_name}#{nb.solid_idx}"

        if checked_pairs >= max_intersect_pairs:
            skipped_pairs += 1
            if len(skipped_pair_details) < 50:
                skipped_pair_details.append({"a": pair_a, "b": pair_b, "reason": "max_pairs_exceeded"})
            continue
        if time.monotonic() >= intersect_deadline:
            skipped_pairs += 1
            if len(skipped_pair_details) < 50:
                skipped_pair_details.append({"a": pair_a, "b": pair_b, "reason": "time_budget_exceeded"})
            continue
        if na.face_count + nb.face_count > max_faces_per_pair:
            skipped_pairs += 1
            if len(skipped_pair_details) < 50:
                skipped_pair_details.append({"a": pair_a, "b": pair_b, "reason": "face_count_limit"})
            continue

        try:
            inter = na.solid.intersect(nb.solid)
            iv = float(inter.Volume())
        except Exception as exc:
            skipped_pairs += 1
            if len(skipped_pair_details) < 50:
                skipped_pair_details.append({"a": pair_a, "b": pair_b, "reason": f"intersect_error: {exc}"})
            continue
        checked_pairs += 1

        if iv <= MIN_OVERLAP_VOL_MM3:
            continue

        min_vol = min(na.volume, nb.volume)
        ratio = iv / min_vol if min_vol > 1e-9 else 0.0
        both_wires = na.is_wire_core and nb.is_wire_core
        entry = {
            "a": pair_a,
            "b": pair_b,
            "role_a": na.role,
            "role_b": nb.role,
            "volume_mm3": round(iv, 4),
            "ratio": round(ratio, 4),
            "wire_pair": both_wires,
        }

        if both_wires:
            if iv > SEVERE_WIRE_MIN_VOL_MM3 and ratio > SEVERE_WIRE_MIN_RATIO:
                severe_interference.append(entry)
            else:
                minor_overlaps.append(entry)
        else:
            if iv > SEVERE_GENERAL_MIN_VOL_MM3 and ratio > SEVERE_GENERAL_MIN_RATIO:
                severe_interference.append(entry)
            elif iv > SEVERE_GENERAL_MIN_VOL_MM3 and WARN_GENERAL_MIN_RATIO < ratio <= SEVERE_GENERAL_MIN_RATIO:
                interference_warnings.append(entry)
            else:
                minor_overlaps.append(entry)

    has_failure = bool(
        floating_solids
        or disconnected_pin_parts
        or severe_interference
        or manifest_issues
    )
    elapsed_ms = int(round((time.monotonic() - t0) * 1000))

    return {
        "schema": "internal-audit-v1",
        "status": "fail" if has_failure else "pass",
        "part_count": len(restored),
        "solid_count": len(nodes),
        "parts": part_summaries,
        "floating_solids": floating_solids,
        "virtual_strip_isolated": virtual_strip_isolated,
        "disconnected_pin_parts": disconnected_pin_parts,
        "severe_interference": severe_interference,
        "interference_warnings": interference_warnings,
        "minor_overlaps": minor_overlaps,
        "manifest_issues": manifest_issues,
        "pin_conductor_summary": pin_conductor_summary,
        "skipped_pairs": skipped_pairs,
        "skipped_pair_details": skipped_pair_details,
        "contact_budget_exceeded": contact_budget_exceeded,
        "elapsed_ms": elapsed_ms,
    }


def main():
    parser = argparse.ArgumentParser(description="通用 CAD 几何内部自查")
    parser.add_argument("step", type=Path, help="STEP 文件路径")
    parser.add_argument("--labels", type=Path, default=None, help="detail.json 或 part_labels.json 路径")
    parser.add_argument("--out", type=Path, default=None, help="输出 audit JSON 文件路径（省略则打印到 stdout）")
    parser.add_argument("--max-intersect-pairs", type=int, default=DEFAULT_MAX_INTERSECT_PAIRS)
    parser.add_argument("--max-faces-per-pair", type=int, default=DEFAULT_MAX_FACES_PER_PAIR)
    parser.add_argument("--contact-time-budget", type=float, default=DEFAULT_CONTACT_TIME_BUDGET_SECONDS)
    parser.add_argument("--time-budget", type=float, default=DEFAULT_TIME_BUDGET_SECONDS)
    args = parser.parse_args()

    meta = _load_metadata(args.labels)
    result = audit_step(
        args.step,
        part_labels=meta.get("part_labels"),
        expected_solids=meta.get("expected_solids"),
        part_manifest=meta.get("part_manifest"),
        materials=meta.get("materials"),
        harness=meta.get("harness"),
        verify_labels=bool(meta.get("verify_labels", False)),
        max_intersect_pairs=args.max_intersect_pairs,
        max_faces_per_pair=args.max_faces_per_pair,
        contact_time_budget_seconds=args.contact_time_budget,
        time_budget_seconds=args.time_budget,
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    else:
        print(payload)


if __name__ == "__main__":
    main()
