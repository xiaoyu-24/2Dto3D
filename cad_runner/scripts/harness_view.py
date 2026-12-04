"""Derive a broken view from a straight, uniform span of a STEP harness."""

import math
import re

import cadquery as cq


_CABLE_INTERIOR_RE = re.compile(
    r"(core|wire|foil|shield|copper|conductor|filler|braid|drain|orange|blue|green|brown|red|black|white|yellow|light|"
    r"线芯|芯线|铜|导体|屏蔽|填充|铝箔)",
    re.I,
)
_NON_CABLE_LEGACY_RE = re.compile(
    r"(sleeve|shrink|套管|热缩|tape|胶带|label|标签|clip|splice|压线)",
    re.I,
)
_NON_CABLE_INTERIOR_ROLES = frozenset({
    "outer_shell",
    "metal_shell",
    "insulator",
    "pin",
    "seal",
    "sleeve",
    "fastener",
    "plate",
    "other",
})
_CABLE_INTERIOR_ROLES = frozenset({"cable_core", "shield", "cable_jacket"})


def _merge_continuous(left, right_shifted):
    """Fuse left and shifted right cable segments into a seamless solid without a mid-span seam."""
    try:
        fused = left.fuse(right_shifted)
        if fused.Solids():
            try:
                cleaned = fused.clean()
                if cleaned.Solids():
                    return cleaned
            except Exception:
                return fused
            return fused
    except Exception:
        pass
    return cq.Compound.makeCompound([left, right_shifted])


def prepare_harness(spec, parts, checks, web_part, labels=None, part_manifest=None):
    dimensions = {row["label"]: row for row in checks}
    diameter = dimensions[spec["diameter_check"]]["measured"]
    start, end = (cq.Vector(*point) for point in spec["omit"])
    direction = end - start
    span = direction.Length
    break_style = str(spec.get("break_style") or "continuous").strip().lower()
    if break_style not in ("continuous", "broken"):
        raise ValueError("HARNESS['break_style'] must be 'continuous' or 'broken'")
    is_broken = break_style == "broken"
    gap = (1.6 * diameter) if is_broken else 0.0
    if not math.isfinite(span) or (is_broken and not 0 < gap < span) or (not is_broken and not span > 0):
        raise ValueError("The omitted span must be longer than the display gap")
    axis = direction.normalized()
    frame = cq.Plane(origin=start, normal=axis).location
    shift = axis * (gap - span)
    wires = set(spec["cable_parts"])
    if not wires or not wires.issubset(parts):
        raise ValueError(f"Check the cable layer IDs: {wires - parts.keys()}")

    local_shapes = {}
    local_boxes = {}
    for name, (shape, _) in parts.items():
        local = shape.moved(frame.inverse)
        local_shapes[name] = local
        local_boxes[name] = local.BoundingBox()

    def _span_bbox(name):
        local = local_shapes[name]
        box = local_boxes[name]
        try:
            tool = cq.Solid.makeBox(box.xlen + 2, box.ylen + 2, span, (box.xmin - 1, box.ymin - 1, 0))
            piece = local.intersect(tool)
            if piece.Solids():
                return piece.BoundingBox()
        except Exception:
            pass
        return box

    span_boxes = {n: _span_bbox(n) for n in wires}
    outer_name = max(wires, key=lambda n: max(span_boxes[n].xlen, span_boxes[n].ylen))
    outer_box = local_boxes[outer_name]
    span_box = span_boxes[outer_name]
    cx = (span_box.xmin + span_box.xmax) / 2.0
    cy = (span_box.ymin + span_box.ymax) / 2.0
    cable_r = max(diameter / 2.0, span_box.xlen / 2.0, span_box.ylen / 2.0)

    epsilon = 1e-5
    manifest_map = part_manifest if isinstance(part_manifest, dict) else {}

    def _part_role(part_name):
        entry = manifest_map.get(part_name)
        return str(entry.get("role") or "").strip().lower() if isinstance(entry, dict) else ""

    # 检查是否有未列入 cable_parts 的端头“假贴片”内部层（如只建在P2末端1mm的屏蔽/芯线/铜丝）
    non_wire_enclosures = [
        (name, local_boxes[name])
        for name in parts
        if name not in wires
        and _part_role(name) not in _CABLE_INTERIOR_ROLES
        and max(
            abs(local_boxes[name].xmin - cx),
            abs(local_boxes[name].xmax - cx),
            abs(local_boxes[name].ymin - cy),
            abs(local_boxes[name].ymax - cy),
        ) > cable_r * 1.15
    ]
    label_map = labels if isinstance(labels, dict) else {}
    non_through = []
    for name in parts:
        if name in wires:
            continue
        role = _part_role(name)
        if role in _NON_CABLE_INTERIOR_ROLES:
            continue
        box = local_boxes[name]
        in_axial_cable = box.zmin >= outer_box.zmin - 0.25 and box.zmax <= outer_box.zmax + 0.25
        in_radial_cable = (
            max(abs(box.xmin - cx), abs(box.xmax - cx)) <= cable_r + 0.08
            and max(abs(box.ymin - cy), abs(box.ymax - cy)) <= cable_r + 0.08
        )
        one_side_only = box.zmin >= span - epsilon or box.zmax <= epsilon
        if in_axial_cable and in_radial_cable and one_side_only:
            covered_by_connector = any(
                eb.zmin <= box.zmax + 2.0 and eb.zmax >= box.zmin - 2.0
                for _, eb in non_wire_enclosures
            )
            if role in _CABLE_INTERIOR_ROLES:
                non_through.append(name)
            elif role == "conductor":
                if not covered_by_connector:
                    non_through.append(name)
            else:
                display_label = str(label_map.get(name, ""))
                combined = f"{name} {display_label}"
                if not _NON_CABLE_LEGACY_RE.search(combined) and (
                    _CABLE_INTERIOR_RE.search(combined) or not covered_by_connector
                ):
                    non_through.append(name)
    if non_through:
        raise ValueError(
            f"检测到未贯通整段线缆、仅建在端头局部的内部层部件（{', '.join(non_through)}）！"
            "线缆的外被、总屏蔽层、填充物、各色绝缘芯与铜导体必须沿整段线缆全长同轴贯通建模，"
            "并全部列入 HARNESS['cable_parts']，严禁只在一端拼接端头假贴片。"
        )

    has_inner_wire_part = len(wires) >= 2 and any(
        max(span_boxes[w].xlen / 2.0, span_boxes[w].ylen / 2.0) < cable_r - 0.05
        for w in wires
        if w != outer_name
    )

    short_meshes, moved_parts = {}, []
    for name, (_, color) in parts.items():
        local = local_shapes[name]
        box = local_boxes[name]
        if name not in wires:
            if box.zmin >= span - epsilon:
                moved_parts.append(name)
            elif box.zmax > epsilon:
                raise ValueError(f"The omission overlaps a protected part: {name}")
            continue
        if box.zmin >= -epsilon or box.zmax <= span + epsilon:
            raise ValueError(f"Both break planes must pass through {name}")

        def clip(low, high):
            tool = cq.Solid.makeBox(box.xlen + 2, box.ylen + 2, high - low,
                                    (box.xmin - 1, box.ymin - 1, low))
            piece = local.intersect(tool)
            if not piece.Solids():
                raise ValueError(f"The break misses {name}")
            return piece

        left = clip(box.zmin - 1, 0)
        right = clip(span, box.zmax + 1)

        def on_cut(face, z):
            if face.geomType() != "PLANE":
                return False
            bounds = face.BoundingBox()
            return abs(bounds.zmin - z) < epsilon and abs(bounds.zmax - z) < epsilon

        section = [f for f in left.Faces() if on_cut(f, 0)]
        if not section:
            raise ValueError(f"No planar section at the break in {name}")
        if name == outer_name and has_inner_wire_part and not any(f.innerWires() for f in section):
            raise ValueError(
                f"线缆最外层 '{outer_name}' 在断口截面呈实心圆柱，未掏空内部通道！"
                "当线束包含内部屏蔽层或芯线时，必须将外被建为中空环形管件（outer_ring.cut(...)），"
                "避免实心外被与内部线芯实体重叠。"
            )
        prisms = [cq.Solid.extrudeLinear(f.outerWire(), f.innerWires(), (0, 0, span)) for f in section]
        prism = cq.Compound.makeCompound(prisms)
        middle = clip(0, span)
        limit = max(1e-6, middle.Volume() * 1e-7)
        if abs(prism.Volume() - middle.Volume()) > limit or middle.cut(prism).Volume() > limit:
            raise ValueError(f"The omitted cable layer is not straight and uniform: {name}")
        if is_broken:
            # 图纸明确画了断线时保留左右两段断口的闭合实体端面，使双波浪两侧都能看见平整对称的多层同轴横截面
            compact = cq.Compound.makeCompound([left.moved(frame), right.moved(frame).translate(shift)])
        else:
            # 图纸未画断线时将左右两段无缝衔接融合（gap=0），省略状态下中间连续不断开
            right_local = right.translate(cq.Vector(0, 0, -span))
            compact = _merge_continuous(left, right_local).moved(frame)
        mesh, _ = web_part(name, compact, color)
        short_meshes[name] = {key: mesh[key] for key in ("xyz", "index")}

    views = spec["views"]
    ids = [v["id"] for v in views]
    if len(set(ids)) != len(ids) or set(ids) & {"overview", "whole", "global", "free"}:
        raise ValueError("Use unique detail view IDs")
    for view in views:
        if not (view["span"] > 0 and cq.Vector(*view["direction"]).Length > 0):
            raise ValueError(f"Invalid detail framing: {view['id']}")
    length = dimensions[spec["length_check"]]
    return dict(
        start=start.toTuple(),
        gapEnd=(start + axis * gap).toTuple(),
        axis=axis.toTuple(),
        breakStyle=break_style,
        shift=shift.toTuple(),
        diameter=diameter,
        length=length["expected"],
        measuredLength=length["measured"],
        lengthLabel=spec["length_label"],
        tolerance=spec.get("drawing_tolerance", ""),
        views=views,
        cableMeshes=short_meshes,
        movedParts=moved_parts,
    )
