"""Platform-derived independent STEP verification against a frozen ReadingSpec (Stage 3C)."""

from __future__ import annotations

import math
from typing import Any


def _get_solids(shape: Any) -> list[Any]:
    if hasattr(shape, "Solids"):
        solids = list(shape.Solids())
        if solids:
            return solids
    return [shape]


def _bbox_tuple(shape: Any) -> tuple[float, float, float, float, float, float]:
    bb = shape.BoundingBox()
    return (float(bb.xmin), float(bb.ymin), float(bb.zmin), float(bb.xmax), float(bb.ymax), float(bb.zmax))


def _aabb_gap(ba: tuple[float, ...], bb: tuple[float, ...]) -> float:
    dx = max(0.0, max(ba[0], bb[0]) - min(ba[3], bb[3]))
    dy = max(0.0, max(ba[1], bb[1]) - min(ba[4], bb[4]))
    dz = max(0.0, max(ba[2], bb[2]) - min(ba[5], bb[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _combined_sorted_extents(shapes: list[Any]) -> tuple[float, float, float]:
    boxes = [_bbox_tuple(s) for s in shapes]
    xmin = min(b[0] for b in boxes)
    ymin = min(b[1] for b in boxes)
    zmin = min(b[2] for b in boxes)
    xmax = max(b[3] for b in boxes)
    ymax = max(b[4] for b in boxes)
    zmax = max(b[5] for b in boxes)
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


def _solids_touch_check(of_shapes: list[Any], to_shapes: list[Any], *, max_gap: float = 0.05) -> tuple[bool, float | None, str]:
    of_solids = [s for sh in of_shapes for s in _get_solids(sh)]
    to_solids = [s for sh in to_shapes for s in _get_solids(sh)]
    if not of_solids or not to_solids:
        return False, None, "目标实体为空"
    to_boxes = [(s, _bbox_tuple(s)) for s in to_solids]
    worst_gap = 0.0
    for idx, sa in enumerate(of_solids):
        ba = _bbox_tuple(sa)
        candidates = sorted((( _aabb_gap(ba, bb), sb) for sb, bb in to_boxes), key=lambda x: x[0])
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
) -> dict[str, Any]:
    """Verify restored STEP shapes independently against frozen `reading_spec`."""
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
                blocking_details.append(f"{did} (`{of_ref}` exists): {base_entry['detail']}")
        elif measure == "count":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    blocking_details.append(f"{did} (`{of_ref}` count): 未匹配到零件 `{of_ref}`")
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
                    blocking_details.append(f"{did} (`{of_ref}` count): 期望 {exp_int}，实测 {actual}")
        elif measure == "extent":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    blocking_details.append(f"{did} (`{of_ref}` extent): 未匹配到零件 `{of_ref}`")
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
                    blocking_details.append(
                        f"{did} (`{of_ref}` {rank or 'max'}): 期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]，实测 {measured}"
                    )
        elif measure == "single_solid_extent":
            solids = [s for sh in of_shapes for s in _get_solids(sh)] if of_ok else []
            if not of_ok or not solids or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}` 或实体为空"
                if source in _REQUIRED_SOURCES:
                    blocking_details.append(f"{did} (`{of_ref}` single_solid_extent): 未匹配到零件 `{of_ref}`")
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
                    blocking_details.append(f"{did} (`{of_ref}` {rank or 'max'}): {base_entry['detail']}")
        elif measure == "pitch":
            if not of_ok or expected is None:
                base_entry["status"] = "unmatched"
                base_entry["detail"] = f"模型中未找到对应 part_id `{of_ref}`"
                if source in _REQUIRED_SOURCES:
                    blocking_details.append(f"{did} (`{of_ref}` pitch): 未匹配到零件 `{of_ref}`")
            else:
                pitch = _min_centroid_pitch(of_shapes)
                if pitch is None:
                    base_entry["measured"] = None
                    base_entry["status"] = "verified_fail"
                    base_entry["detail"] = "目标实体数不足 2 个，无法测量中心距"
                    blocking_details.append(f"{did} (`{of_ref}` pitch): 实体不足 2 个")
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
                        blocking_details.append(
                            f"{did} (`{of_ref}` pitch): 期望 {exp_f:g} [{tol[0]:+g}, {tol[1]:+g}]，实测 {measured}"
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
                    blocking_details.append(f"{did} (`{of_ref}`->{to_ref} touch): {base_entry['detail']}")
            else:
                ok_touch, gap_mm, detail = _solids_touch_check(of_shapes, to_shapes, max_gap=0.05)
                base_entry["measured"] = gap_mm
                base_entry["status"] = "verified_pass" if ok_touch else "verified_fail"
                base_entry["detail"] = detail
                if not ok_touch:
                    blocking_details.append(f"{did} (`{of_ref}`->{to_ref} touch): {detail}")
        else:
            base_entry["status"] = "manual_required"
            base_entry["detail"] = f"未识别测量类型 {measure!r}，降级人工核对"

        items.append(base_entry)

    for note in reading_spec.get("technical_notes") or []:
        if not isinstance(note, dict):
            continue
        hint = "not_applicable" if note.get("status_hint") == "not_applicable" else "manual_required"
        items.append(
            {
                "id": str(note.get("id") or "N"),
                "desc": str(note.get("text") or ""),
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
                "reason": str(note.get("reason") or "技术要求需人工目视核对"),
                "detail": str(note.get("reason") or "技术要求需人工目视核对"),
            }
        )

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
