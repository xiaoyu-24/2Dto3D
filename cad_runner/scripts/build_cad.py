"""Export a checked STEP assembly and an offline HTML of that exact STEP."""

import argparse
from array import array
import base64
from collections import Counter, deque
import hashlib
import json
import math
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
import time

import cadquery as cq
from OCP.BRepMesh import BRepMesh_IncrementalMesh

try:
    from cad_runner.scripts.independent_verify import verify_against_reading_spec
    from cad_runner.scripts.part_contract import manifest_labels, validate_part_manifest
except ImportError:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    from independent_verify import verify_against_reading_spec
    from part_contract import manifest_labels, validate_part_manifest


ASSETS = Path(__file__).resolve().parent.parent / "assets"
MAX_ASSEMBLY_PARTS = 16
MAX_HARNESS_PARTS = 48
MAX_REPEAT_PREFIX_PARTS = 5
MAX_HARNESS_REPEAT_PREFIX_PARTS = 8
MAX_SLENDER_SPAN_MM = 350.0
MAX_SLENDER_ASPECT_RATIO = 12.0

VALID_MATERIALS = frozenset({
    "metal_nickel",
    "metal_gold",
    "metal_copper",
    "metal_tin",
    "metal_dark",
    "plastic_dark",
    "plastic_color",
    "cable_jacket",
    "rubber",
})

_RUBBER_HINTS = ("oring", "o_ring", "o-ring", "seal", "gasket", "sleeve", "rubber", "密封", "胶圈", "o 形圈", "o型圈", "热缩", "硅胶", "防尘")
_TIN_HINTS = ("solder", "tab", "peg", "tail", "lead", "tin", "焊脚", "焊片", "固定片", "耳片", "镀锡", "锡")
_GOLD_HINTS = ("pin", "contact", "gold", "brass", "针", "触针", "插针", "接点", "端子", "公针", "母针", "黄铜", "镀金", "金色", "黄金")
_COPPER_HINTS = ("conductor", "copper", "导体", "紫铜", "红铜", "铜")
_JACKET_HINTS = ("jacket", "sheath", "cable", "外被", "护套", "线缆", "网线")
_PLASTIC_HINTS = ("insul", "insert", "plastic", "pvc", "lcp", "nylon", "overmold", "innermold", "mold", "core", "filler", "塑", "胶", "绝缘", "针座", "定位件", "外模", "内模", "线芯", "填充")
_METAL_HINTS = ("shell", "metal", "nut", "coupling", "shield", "xshield", "frame", "bracket", "collar", "ring", "gland", "plate", "gear", "shaft", "flange", "铝", "钢", "金属", "壳", "螺母", "锁紧", "屏蔽", "压板", "法兰", "安装板", "支架")
_DARK_METAL_HINTS = ("coupling", "nut", "shell", "metal", "shield", "ring", "collar", "gland", "clamp", "screw", "bolt", "螺母", "锁紧", "壳", "金属", "屏蔽", "卡箍", "螺钉")


def infer_material(step_name: str, display_name: str, rgb: tuple[float, float, float], explicit: str | None = None) -> str:
    """Infer PBR material preset from explicit MATERIALS map, part names, and RGB color."""
    if isinstance(explicit, str) and explicit in VALID_MATERIALS:
        return explicit
    text = f"{step_name} {display_name}".lower()
    r, g, b = rgb
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    sat = max(rgb) - min(rgb)

    if any(k in text for k in _RUBBER_HINTS):
        return "rubber"
    if any(k in text for k in _TIN_HINTS) and sat < 0.25:
        return "metal_tin"
    if any(k in text for k in _COPPER_HINTS) and r > g >= b:
        return "metal_copper"
    if any(k in text for k in _GOLD_HINTS) and (
        "镀金" in text or "金色" in text or "黄金" in text or "gold" in text or "brass" in text or (sat > 0.14 and r >= g > b)
    ):
        return "metal_gold"
    if any(k in text for k in _JACKET_HINTS) and "filler" not in text and "shield" not in text:
        return "cable_jacket"
    if any(k in text for k in _PLASTIC_HINTS):
        return "plastic_dark" if (luma < 0.28 and sat < 0.14) else "plastic_color"
    if any(k in text for k in _DARK_METAL_HINTS) and luma < 0.30 and sat < 0.10:
        return "metal_dark"
    if any(k in text for k in _METAL_HINTS) and sat < 0.14 and luma >= 0.30:
        return "metal_nickel"

    if luma < 0.26 and sat < 0.12:
        return "plastic_dark"
    if sat < 0.12 and luma >= 0.38:
        return "metal_nickel"
    return "plastic_color"


def placed_parts(assembly):
    parts = {}
    for shape, path, location, color in assembly:
        name = path.partition("/")[2] or path
        if name in parts:
            raise ValueError(f"Duplicate part path: {name}")
        parts[name] = (shape.moved(location), color)
    return parts


def check_solids(parts, expected):
    count = 0
    for name, (shape, _) in parts.items():
        solids = shape.Solids()
        if not solids or not shape.isValid() or any(s.Volume() <= 0 for s in solids):
            raise ValueError(f"Invalid solid geometry: {name}")
        if any(not shell.Closed() for shell in shape.Shells()):
            raise ValueError(f"Open shell: {name}")
        if len(shape.Faces()) != sum(len(solid.Faces()) for solid in solids):
            raise ValueError(f"Faces outside solids: {name}")
        count += len(solids)
    if count != expected or count < 1:
        raise ValueError(f"Solid count: expected {expected}, got {count}")
    return count


def bounds(shape):
    box = shape.BoundingBox()
    return (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax)


def _color_hex(color):
    rgb = color.toTuple()[:3] if color is not None else (0.57, 0.64, 0.66)
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgb)


def check_ux_quality(restored, *, harness=None):
    part_names = list(restored.keys())
    max_parts = MAX_HARNESS_PARTS if harness else MAX_ASSEMBLY_PARTS
    if len(part_names) > max_parts:
        raise ValueError(
            f"装配部件列表过多（当前 {len(part_names)} 个独立部件，超过上限 {max_parts} 个），"
            "3D 查看器部件开关会过于冗长。请把同类型重复零件（如多根插针、内簧片、阵列焊脚/螺钉）"
            "用 cq.Compound.makeCompound(solids_list) 合并为单一复合部件后再加入装配"
            "（例如 name='Pins', LABELS={'Pins': '金属插针组'}）；合并后每个实体仍保持独立封闭，"
            "EXPECTED_SOLIDS 仍按总实体数核对，整机部件列表建议控制在 2–12 个。"
        )

    cable_set = set(harness.get("cable_parts", ())) if isinstance(harness, dict) else set()
    repeat_limit = MAX_HARNESS_REPEAT_PREFIX_PARTS if harness else MAX_REPEAT_PREFIX_PARTS
    prefixes = Counter()
    prefix_colors = {}
    for name in part_names:
        if name in cable_set:
            continue
        stem = name.rsplit("/", 1)[-1]
        base = re.sub(r"(?:[_\-]?[A-Za-z]?[0-9]+)+$", "", stem)
        if base and base != stem:
            prefixes[base] += 1
            prefix_colors.setdefault(base, set()).add(_color_hex(restored[name][1]))
    repeated = [
        (prefix, cnt)
        for prefix, cnt in prefixes.items()
        if cnt > repeat_limit and len(prefix_colors.get(prefix, ())) <= 1
    ]
    if repeated:
        prefix, cnt = max(repeated, key=lambda item: item[1])
        raise ValueError(
            f"检测到 {cnt} 个同类编号重复部件（前缀 '{prefix}'），请不要把每根引脚/触点逐一拆成独立部件。"
            "请改用 cq.Compound.makeCompound(solids_list) 将同类重复零件合并为一个命名部件"
            "（例如 name='Pins'），同时在 EXPECTED_SOLIDS 与 checks 中继续核对实际实体总数。"
        )

    all_boxes = [bounds(shape) for shape, _ in restored.values()]
    xlen = max(b[3] for b in all_boxes) - min(b[0] for b in all_boxes)
    ylen = max(b[4] for b in all_boxes) - min(b[1] for b in all_boxes)
    zlen = max(b[5] for b in all_boxes) - min(b[2] for b in all_boxes)
    d_max, d_mid, _ = sorted((xlen, ylen, zlen), reverse=True)
    aspect_ratio = d_max / max(d_mid, 1e-6)
    if not harness and d_max > MAX_SLENDER_SPAN_MM and aspect_ratio > MAX_SLENDER_ASPECT_RATIO:
        raise ValueError(
            f"模型长宽比过大（整体包围盒 {xlen:.1f}×{ylen:.1f}×{zlen:.1f} mm，长宽比 {aspect_ratio:.1f}:1），"
            "在 3D 查看器中接头与细节会缩成像素点无法正常观看！对于长线束/网线/长电缆产品，"
            "严禁在建模或 STEP 中直接截短线缆；请按图纸 1:1 真实全长建模并在脚本中配置 HARNESS，"
            "由 HTML 查看器默认提供中段省略总览并通过工具栏「省略」按钮一键切换 1:1 真实全长与端部特写。"
        )
    return {
        "bbox_mm": [round(xlen, 3), round(ylen, 3), round(zlen, 3)],
        "aspect_ratio": round(aspect_ratio, 2),
        "part_count": len(part_names),
    }


def _aabb_gap(ba, bb):
    dx = max(0.0, ba[0] - bb[3], bb[0] - ba[3])
    dy = max(0.0, ba[1] - bb[4], bb[1] - ba[4])
    dz = max(0.0, ba[2] - bb[5], bb[2] - ba[5])
    return math.hypot(dx, dy, dz)


def check_engineering_sanity(restored, *, harness=None):
    """Verify assembly physical sanity: reject floating disconnected parts and severe solid interference."""
    names = list(restored.keys())
    bbs = {n: bounds(restored[n][0]) for n in names}

    if len(names) > 1:
        gx0 = min(b[0] for b in bbs.values())
        gy0 = min(b[1] for b in bbs.values())
        gz0 = min(b[2] for b in bbs.values())
        gx1 = max(b[3] for b in bbs.values())
        gy1 = max(b[4] for b in bbs.values())
        gz1 = max(b[5] for b in bbs.values())
        min_dim = min(max(gx1 - gx0, 0.0), max(gy1 - gy0, 0.0), max(gz1 - gz0, 0.0))
        gap_limit = min(2.0, max(0.5, 0.015 * min_dim))

        adj = {n: [] for n in names}
        for i, a in enumerate(names):
            ba = bbs[a]
            for b in names[i + 1:]:
                if _aabb_gap(ba, bbs[b]) <= gap_limit:
                    adj[a].append(b)
                    adj[b].append(a)

        seen = set()
        components = []
        for start in names:
            if start in seen:
                continue
            comp = []
            q = deque([start])
            seen.add(start)
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nxt in adj[cur]:
                    if nxt not in seen:
                        seen.add(nxt)
                        q.append(nxt)
            components.append(comp)

        if len(components) > 1:
            components.sort(key=len)
            floating = components[0]
            rest = [n for c in components[1:] for n in c]
            min_gap = min(_aabb_gap(bbs[a], bbs[b]) for a in floating for b in rest)
            raise ValueError(
                f"检测到悬空孤立部件（{', '.join(floating)} 与主装配体最小间距 {min_gap:.2f} mm，"
                "未与任何零件贴合或连接）。请检查零件坐标定位、草图平面偏移或连接结构，"
                "确保所有零部件物理装配连贯。"
            )

    vols = {n: restored[n][0].Volume() for n in names}
    nfaces = {n: len(restored[n][0].Faces()) for n in names}
    cable_set = set(harness.get("cable_parts", ())) if isinstance(harness, dict) else set()
    deadline = time.monotonic() + 4.0
    checked_pairs = 0
    max_intersect_pairs = 80

    for i, a in enumerate(names):
        ba = bbs[a]
        for b in names[i + 1:]:
            if checked_pairs >= max_intersect_pairs or time.monotonic() > deadline:
                break
            bb = bbs[b]
            ox = min(ba[3], bb[3]) - max(ba[0], bb[0])
            oy = min(ba[4], bb[4]) - max(ba[1], bb[1])
            oz = min(ba[5], bb[5]) - max(ba[2], bb[2])
            if ox <= 0.05 or oy <= 0.05 or oz <= 0.05:
                continue
            min_vol = min(vols[a], vols[b])
            if min_vol <= 1e-6 or ox * oy * oz < 0.05 * min_vol:
                continue
            if nfaces[a] + nfaces[b] > 500:
                continue
            try:
                iv = restored[a][0].intersect(restored[b][0]).Volume()
            except Exception:
                continue
            checked_pairs += 1
            ratio = iv / min_vol
            if a in cable_set and b in cable_set:
                bad = iv > 0.05 and ratio > 0.05
            else:
                bad = iv > 0.25 and ratio > 0.25
            if bad:
                raise ValueError(
                    f"检测到严重实体互穿/未掏空内腔：'{a}' 与 '{b}' 重叠体积 {iv:.3f} mm³"
                    f"（占较小零件体积 {ratio * 100:.1f}%）。请先使用 .cut(...) 在外壳/绝缘座中"
                    "真实切出安装内腔、孔道或中空通道后再装配，避免实体相互吞并。"
                )

    return {
        "floating_parts": 0,
        "interference_pairs": 0,
        "checked_pairs": checked_pairs,
    }


def read_back(step, original):
    try:
        restored = placed_parts(cq.Assembly.load(str(step)))
    except ValueError as exc:
        if len(original) != 1 or "does not contain an assembly" not in str(exc).lower():
            raise
        name, (_, color) = next(iter(original.items()))
        restored = {name: (cq.importers.importStep(str(step)).val(), color)}
    if original.keys() != restored.keys():
        raise ValueError(f"STEP part names changed: {list(original)} -> {list(restored)}")
    for name, (before, _) in original.items():
        after = restored[name][0]
        if not math.isclose(before.Volume(), after.Volume(), rel_tol=1e-5, abs_tol=1e-6):
            raise ValueError(f"STEP volume changed: {name}")
        if any(abs(a - b) > 0.001 for a, b in zip(bounds(before), bounds(after))):
            raise ValueError(f"STEP position or dimensions changed: {name}")
    return restored


def pack(typecode, values):
    data = array(typecode, values)
    if sys.byteorder != "little":
        data.byteswap()
    return base64.b64encode(data.tobytes()).decode("ascii")


def web_part(name, shape, color, material=None):
    box = shape.BoundingBox()
    diagonal = math.hypot(box.xlen, box.ylen, box.zlen)
    vertices, triangles = shape.tessellate(diagonal / 1800, 0.16)
    if not triangles:
        raise ValueError(f"No display triangles: {name}")
    rgb = color.toTuple()[:3] if color is not None else (0.57, 0.64, 0.66)
    payload = {
        "name": name,
        "color": "#" + "".join(f"{round(v * 255):02x}" for v in rgb),
        "xyz": pack("f", (n for vertex in vertices for n in vertex.toTuple())),
        "index": pack("H" if len(vertices) <= 65536 else "I",
                      (n for tri in triangles for n in tri)),
    }
    if material:
        payload["material"] = material
    return payload, len(triangles)


def measure(job, restored):
    checks = []
    for label, target, measured, tolerance in job["checks"](
        {name: shape for name, (shape, _) in restored.items()}
    ):
        if not all(map(math.isfinite, (target, measured, tolerance))) or not abs(target - measured) <= tolerance:
            raise ValueError(f"{label}: expected {target} +/- {tolerance}, got {measured}")
        checks.append(dict(label=label, expected=target, measured=measured, tolerance=tolerance, origin="model_extra"))
    if not checks:
        raise ValueError("Supply at least one drawing dimension to check")
    return checks


def write_html(job, restored, checks, digest, destination, *, part_manifest=None, labels=None):
    scene = dict(
        title=job.get("TITLE", job["PRODUCT"]),
        source=job.get("SOURCE", ""),
        notes=job.get("NOTES", []),
        checks=checks,
        stepSha256=digest,
        eye=job.get("EYE", [1, -1.5, 1]),
        up=job.get("UP", [0, 0, 1]),
        parts=[],
    )
    triangles = {}
    manifest = part_manifest if isinstance(part_manifest, dict) else (
        job.get("PART_MANIFEST") if isinstance(job.get("PART_MANIFEST"), dict) else None
    )
    if labels is not None:
        effective_labels = dict(labels)
    else:
        effective_labels = dict(job.get("LABELS") or {})
        if manifest:
            effective_labels.update(manifest_labels(manifest))
    materials = job.get("MATERIALS", {})
    harness = job.get("HARNESS")
    viewer_addition = ""
    if harness:
        prepare = runpy.run_path(str(ASSETS.parent / "scripts" / "harness_view.py"))["prepare_harness"]
        scene["harness"] = prepare(
            harness, restored, checks, web_part, labels=effective_labels, part_manifest=manifest
        )
        viewer_addition = (ASSETS / "harness-view.js").read_text(encoding="utf-8")
    for name, (shape, color) in restored.items():
        if harness and name in harness["cable_parts"]:
            BRepMesh_IncrementalMesh(shape.wrapped, scene["harness"]["diameter"] / 800, False, 0.12)
        rgb = color.toTuple()[:3] if color is not None else (0.57, 0.64, 0.66)
        display_name = effective_labels.get(name, name)
        mat = infer_material(name, display_name, rgb, materials.get(name) if isinstance(materials, dict) else None)
        mesh, triangles[name] = web_part(display_name, shape, color, material=mat)
        mesh["stepPart"] = name
        if manifest and isinstance(manifest.get(name), dict) and manifest[name].get("role"):
            mesh["partRole"] = manifest[name]["role"]
        scene["parts"].append(mesh)
    model = json.dumps(scene, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    template = (ASSETS / "viewer.html").read_text(encoding="utf-8")
    library = (ASSETS / "three-viewer.min.js").read_text(encoding="utf-8")
    html = (
        template.replace("/*__VIEWER_LIB__*/", library)
        .replace("/*__HARNESS_VIEW__*/", viewer_addition)
        .replace("/*__MODEL__*/", model.replace("<", "\\u003c"))
    )
    destination.write_text(html, encoding="utf-8")
    return triangles


def refresh_html(job_path, destination):
    job = runpy.run_path(str(job_path))
    report = json.loads((destination / "validation.json").read_text(encoding="utf-8"))
    step = destination / (job["PRODUCT"] + ".step")
    output = step.with_suffix(".html")
    digest = hashlib.sha256(step.read_bytes()).hexdigest()
    if step.name != report["step"] or output.name != report["html"] or digest != report["step_sha256"]:
        raise ValueError("The existing STEP does not match the validated delivery")
    try:
        restored = placed_parts(cq.Assembly.load(str(step)))
    except ValueError as exc:
        if len(report["part_labels"]) != 1 or "does not contain an assembly" not in str(exc).lower():
            raise
        restored = {next(iter(report["part_labels"])): (cq.importers.importStep(str(step)).val(), None)}
    if restored.keys() != report["part_labels"].keys():
        raise ValueError("The STEP component list differs from the validation report")
    check_solids(restored, job["EXPECTED_SOLIDS"])
    checks = measure(job, restored)
    with TemporaryDirectory(prefix=".html-", dir=destination) as tmp:
        staged = Path(tmp) / output.name
        write_html(
            job,
            restored,
            checks,
            digest,
            staged,
            part_manifest=report.get("part_manifest"),
            labels=report.get("part_labels"),
        )
        staged.replace(output)
    return output


def check_internal_audit(
    restored: dict,
    *,
    labels: dict | None = None,
    materials: dict | None = None,
    harness: dict | None = None,
    part_manifest: dict | None = None,
) -> dict:
    """Run generic geometric internal audit and raise actionable Chinese repair hints on failure."""
    try:
        from cad_runner.scripts.internal_audit import audit_restored
    except ImportError:
        from internal_audit import audit_restored

    audit = audit_restored(
        restored,
        part_labels=labels,
        materials=materials,
        harness=harness,
        part_manifest=part_manifest,
    )
    if audit["disconnected_pin_parts"]:
        gap_by_part: dict[str, float] = {}
        for item in audit.get("virtual_strip_isolated") or []:
            pname = item["part"]
            gap = float(item.get("gap_mm") or 0.0)
            if pname not in gap_by_part or gap < gap_by_part[pname]:
                gap_by_part[pname] = gap
        parts_desc = "、".join(
            f"{pname} 与最近导体间距 {gap_by_part[pname]:.2f} mm" if pname in gap_by_part else pname
            for pname in audit["disconnected_pin_parts"]
        )
        raise ValueError(
            f"检测到插脚/端子未接到任何导体（{parts_desc}）。包胶插头和连接器的 2D 图通常不画内部接线，请按常识补全："
            "芯线从电缆伸入接头，末段剥去绝缘层，铜导体与对应插脚或端子的尾部贴合接触（间距 ≤ 0.05 mm）或少量嵌入；"
            "若使用 HARNESS，接头内转弯导线段请建成独立部件（不要列入 cable_parts），并在 NOTES 中写明「图纸未示，按常识补全：…」。"
        )
    if audit["floating_solids"]:
        top_floating = "、".join(
            f"{item['part']}#{item['solid_idx']}（距最近实体 {item.get('nearest_part') or '–'} 间距 {item['gap_mm']:.2f} mm）"
            for item in audit["floating_solids"][:5]
        )
        raise ValueError(
            f"检测到实体级悬空部件（接触判定阈值 0.10 mm）：{top_floating}，请检查坐标定位或连接结构（若使用复合部件，请确认每个独立封闭实体都与主装配真实接触）。"
        )
    if audit["severe_interference"]:
        top_inter = "、".join(
            f"{item['a']} 与 {item['b']} 重叠 {item['volume_mm3']:.3f} mm³（占较小件 {item['ratio'] * 100:.1f}%）"
            for item in audit["severe_interference"][:5]
        )
        raise ValueError(
            f"检测到严重实体穿插：{top_inter}，请使用 .cut() 掏空壳体/包胶内腔，或调整线芯截面与空间排布避免互穿。"
        )
    if audit["manifest_issues"]:
        raise ValueError("内部自查清单校验未通过：" + "；".join(audit["manifest_issues"][:5]))

    return {
        "status": audit["status"],
        "floating_solids": audit["floating_solids"],
        "disconnected_pin_parts": audit["disconnected_pin_parts"],
        "pin_conductor_summary": audit["pin_conductor_summary"],
        "severe_interference": audit["severe_interference"],
        "interference_warnings": audit["interference_warnings"],
        "skipped_pairs": audit["skipped_pairs"],
        "contact_budget_exceeded": audit["contact_budget_exceeded"],
        "elapsed_ms": audit["elapsed_ms"],
    }


def build_pair(
    job_path,
    destination,
    *,
    require_manifest: bool = False,
    expected_manifest: dict | None = None,
    reading_spec: dict | None = None,
    verify_mode: str = "shadow",
    new_measures_mode: str | None = None,
):
    if destination.exists():
        raise FileExistsError(f"Use a new output directory: {destination}")
    job = runpy.run_path(str(job_path))
    assembly = job["build"]()
    stem = job["PRODUCT"]
    if not stem or stem in (".", "..") or Path(stem).name != stem:
        raise ValueError("PRODUCT must be a file name without a directory")
    original = placed_parts(assembly)
    check_solids(original, job["EXPECTED_SOLIDS"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cad-pair-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "delivery"
        stage.mkdir()
        step = stage / f"{stem}.step"
        assembly.export(str(step))
        restored = read_back(step, original)
        count = check_solids(restored, job["EXPECTED_SOLIDS"])
        raw_manifest = job.get("PART_MANIFEST")
        if require_manifest and raw_manifest is None:
            raise ValueError("缺少 PART_MANIFEST 定义（请声明所有部件的蛇形 part_id、中文 label、role 和 expected_solids）")
        part_manifest = None
        if raw_manifest is not None or expected_manifest is not None:
            part_manifest = validate_part_manifest(
                raw_manifest,
                restored,
                expected_total_solids=job["EXPECTED_SOLIDS"],
                external_manifest=expected_manifest,
            )
        harness = job.get("HARNESS")
        ux = check_ux_quality(restored, harness=harness)
        sanity = check_engineering_sanity(restored, harness=harness)
        effective_labels = dict(job.get("LABELS") or {})
        if part_manifest:
            effective_labels.update(manifest_labels(part_manifest))
        internal_audit = check_internal_audit(
            restored,
            labels=effective_labels,
            materials=job.get("MATERIALS"),
            harness=harness,
            part_manifest=part_manifest,
        )
        checks = measure(job, restored)
        independent_verification = None
        if reading_spec is not None:
            independent_verification = verify_against_reading_spec(
                restored,
                reading_spec,
                part_manifest=part_manifest,
                mode=verify_mode,
                new_measures_mode=new_measures_mode,
            )
            if verify_mode == "gate" and independent_verification["blocking_failures"] > 0:
                details = "；".join(independent_verification.get("blocking_details") or ["存在失败项"])
                raise ValueError(f"平台独立 STEP 校验未通过，请修复几何尺寸或部件映射后重试：{details}")
        digest = hashlib.sha256(step.read_bytes()).hexdigest()
        triangles = write_html(
            job,
            restored,
            checks,
            digest,
            stage / f"{stem}.html",
            part_manifest=part_manifest,
            labels=effective_labels,
        )
        report = dict(
            step=step.name,
            html=f"{stem}.html",
            step_sha256=digest,
            solids=count,
            part_count=ux["part_count"],
            bbox_mm=ux["bbox_mm"],
            aspect_ratio=ux["aspect_ratio"],
            engineering_checks=sanity,
            internal_audit=internal_audit,
            part_labels={name: effective_labels.get(name, name) for name in restored},
            triangles_by_part=triangles,
            checks=checks,
            notes=job.get("NOTES", []),
        )
        if part_manifest is not None:
            report["part_manifest"] = part_manifest
        if independent_verification is not None:
            report["independent_verification"] = independent_verification
        (stage / "validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(destination)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("output", type=Path, help="delivery directory")
    parser.add_argument("--refresh-html", action="store_true", help="update HTML from the existing validated STEP")
    parser.add_argument("--require-manifest", action="store_true", help="require valid PART_MANIFEST definition")
    parser.add_argument("--expected-manifest", type=Path, default=None, help="JSON path of external expected_part_manifest")
    parser.add_argument("--reading-spec", type=Path, default=None, help="JSON path of frozen ReadingSpec")
    parser.add_argument("--verify-mode", choices=("shadow", "gate"), default="shadow")
    parser.add_argument("--new-measures-mode", choices=("shadow", "gate"), default=None)
    args = parser.parse_args()
    if args.refresh_html:
        print(refresh_html(args.job.resolve(), args.output.resolve()))
    else:
        ext_manifest = (
            json.loads(args.expected_manifest.read_text(encoding="utf-8"))
            if args.expected_manifest is not None
            else None
        )
        r_spec = (
            json.loads(args.reading_spec.read_text(encoding="utf-8"))
            if args.reading_spec is not None
            else None
        )
        result = build_pair(
            args.job.resolve(),
            args.output.resolve(),
            require_manifest=args.require_manifest,
            expected_manifest=ext_manifest,
            reading_spec=r_spec,
            verify_mode=args.verify_mode,
            new_measures_mode=args.new_measures_mode,
        )
        print(f"{args.output}: {result['solids']} solids, {len(result['checks'])} checks")
