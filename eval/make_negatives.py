"""Generate deliberately broken negative STEP models to verify eval/score.py catches real faults.

Usage:
    D:\\projects\\3D\\.venv-cad\\Scripts\\python.exe eval/make_negatives.py [--out output/eval/negatives] [--synthetic-only]
"""
import argparse
import json
import sys
from pathlib import Path

import cadquery as cq

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from cad_runner.scripts.build_cad import placed_parts  # noqa: E402

DEFAULT_TASK36_DIR = ROOT / "output" / "eval" / "20261201-155117-existing" / "gb-power-cord"
REVIEW_META = {
    "status": "consistent",
    "model": "negative-fixture",
    "model_family": "fixture",
    "reviewed_at": "2026-12-02",
    "note": "负例回归基准项",
}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _export_case(
    out_dir: Path,
    case_id: str,
    assembly: cq.Assembly,
    labels: dict[str, str],
    items: list[dict],
    note: str,
) -> None:
    case_dir = out_dir / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    step_path = case_dir / "model.step"
    assembly.save(str(step_path))
    _write_json(
        case_dir / "detail.json",
        {
            "task_id": None,
            "state": "published",
            "part_number": f"NEG-{case_id.upper()}",
            "model_name": "negative-fixture",
            "provider_type": "fixture",
            "usage": {"input_tokens": 0, "output_tokens": 0},
            "validation": {"part_labels": labels},
            "steps": [{"kind": "cad_succeeded", "elapsed_ms": 100}],
        },
    )
    _write_json(
        out_dir / "cases" / f"{case_id}.json",
        {
            "id": case_id,
            "drawing_sha256": "0" * 64,
            "filename": f"{case_id}.pdf",
            "hint": None,
            "part_numbers": [f"NEG-{case_id.upper()}"],
            "verified_by": "negative-fixture@2026-12-02",
            "notes": [note],
            "items": items,
        },
    )


def _color_for(name: str) -> cq.Color:
    lower = name.lower()
    if "pin" in lower or "contact" in lower:
        return cq.Color(0.85, 0.66, 0.27)
    if "copper" in lower or "wire" in lower or "conductor" in lower:
        return cq.Color(0.72, 0.48, 0.32)
    return cq.Color(0.18, 0.20, 0.23)


def _assembly_from_parts(name: str, part_map: dict[str, cq.Shape]) -> cq.Assembly:
    assy = cq.Assembly(name=name)
    for part_name, shape in part_map.items():
        assy.add(shape, name=part_name, color=_color_for(part_name))
    return assy


def _build_from_task36(out_dir: Path, task36_dir: Path) -> bool:
    step_path = task36_dir / "model.step"
    detail_path = task36_dir / "detail.json"
    if not step_path.is_file() or not detail_path.is_file():
        return False

    detail = json.loads(detail_path.read_text(encoding="utf-8"))
    labels = dict((detail.get("validation") or {}).get("part_labels") or {})
    base_parts = {k: shape for k, (shape, _) in placed_parts(cq.Assembly.load(str(step_path))).items()}

    # 1. 总长缩水（基于任务 36 国标电源线将线缆缩水到 200 mm，总长约 323 mm vs 1500±30）
    short_map = {
        "Plug": base_parts["Plug"],
        "Pins": base_parts["Pins"],
        "PlugWires": base_parts["PlugWires"],
        "Jacket": cq.Solid.makeCylinder(3.35, 200.0, cq.Vector(63.0, 0.0, 0.0), cq.Vector(1, 0, 0)),
        "Copper": cq.Solid.makeCylinder(0.9, 215.0, cq.Vector(55.0, 0.0, 0.0), cq.Vector(1, 0, 0)),
        "Socket": base_parts["Socket"].translate(cq.Vector(-1177.0, 0.0, 0.0)),
    }
    _export_case(
        out_dir,
        "neg_overall_shortened",
        _assembly_from_parts("NEG-OVERALL-SHORTENED", short_map),
        {k: labels.get(k, k) for k in short_map},
        [
            {
                "id": "overall_length",
                "desc": "整体总长缩水负例（期望 1500±30 mm，实际缩水至 ~323 mm）",
                "kind": "extent",
                "parts": ["*"],
                "rank": "max",
                "value": 1500,
                "tol": 30,
                "source": "drawing",
                "where": "负例注入：总长缩水",
                "review": dict(REVIEW_META, read_value=1500),
            }
        ],
        "基于任务 36 真实 STEP 缩短线缆段，总长由 1500 mm 缩水至 ~323 mm",
    )

    # 2. 少 1 根插针（基于任务 36 删除 1 根插片：3 -> 2）
    pins_solids = list(base_parts["Pins"].Solids())
    missing_pin_map = dict(base_parts)
    missing_pin_map["Pins"] = cq.Compound.makeCompound(pins_solids[:-1])
    _export_case(
        out_dir,
        "neg_missing_pin",
        _assembly_from_parts("NEG-MISSING-PIN", missing_pin_map),
        labels,
        [
            {
                "id": "plug_pin_count",
                "desc": "少 1 根插针负例（期望 3 极插片，实际仅 2 个实体）",
                "kind": "count",
                "parts": ["插脚", "插片", "插销", "pin", "blade", "prong"],
                "value": 3,
                "source": "drawing",
                "where": "负例注入：删除 1 根插片",
                "review": dict(REVIEW_META, read_value=3),
            }
        ],
        "基于任务 36 真实 STEP 删除 1 根插片，Pins 实体数由 3 减为 2",
    )

    # 3. 插针脱离导体（基于任务 36 将 Pins 沿 Z 负向平移 2.5 mm，脱离 PlugWires 2.0 mm）
    detached_map = dict(base_parts)
    detached_map["Pins"] = base_parts["Pins"].translate(cq.Vector(0.0, 0.0, -2.5))
    _export_case(
        out_dir,
        "neg_pin_detached",
        _assembly_from_parts("NEG-PIN-DETACHED", detached_map),
        labels,
        [
            {
                "id": "plug_pin_touch",
                "desc": "插针脱离导体负例（将 Pins 移离 PlugWires 2.0 mm）",
                "kind": "touch",
                "parts": ["插脚", "插片", "插针", "插销", "端子", "pin", "blade", "prong", "terminal"],
                "to": ["导体", "导线", "引线", "导芯", "铜芯", "铜线", "铜丝", "conductor", "copper", "lead"],
                "source": "omitted",
                "where": "负例注入：插针平移脱离导体 2 mm",
                "review": dict(REVIEW_META, read_value=True),
            }
        ],
        "基于任务 36 真实 STEP 将 Pins 沿 -Z 平移 2.5 mm（与 PlugWires 间隙 2.0 mm）",
    )
    return True


def _build_synthetic_connector_faults(out_dir: Path, include_base_three: bool) -> None:
    def make_pin(x: float, z0: float = 3.0) -> cq.Solid:
        return cq.Solid.makeBox(1.0, 1.0, 8.0, cq.Vector(x - 0.5, -0.5, z0))

    housing = cq.Workplane("XY").box(20.0, 10.0, 6.0).val()
    conductors = cq.Compound.makeCompound(
        [cq.Solid.makeCylinder(0.4, 10.0, cq.Vector(x, 0.0, 11.0), cq.Vector(0, 0, 1)) for x in (-2.5, 0.0, 2.5)]
    )

    if include_base_three:
        # 1. 总长缩水（合成）
        short_assy = _assembly_from_parts(
            "NEG-OVERALL-SHORTENED",
            {
                "Housing": housing,
                "Jacket": cq.Solid.makeCylinder(2.5, 120.0, cq.Vector(0.0, 0.0, 6.0), cq.Vector(0, 0, 1)),
            },
        )
        _export_case(
            out_dir,
            "neg_overall_shortened",
            short_assy,
            {"Housing": "插头本体", "Jacket": "线缆外被"},
            [
                {
                    "id": "overall_length",
                    "desc": "整体总长缩水负例（期望 848±20 mm，实际 ~129 mm）",
                    "kind": "extent",
                    "parts": ["*"],
                    "rank": "max",
                    "value": 848,
                    "tol": 20,
                    "source": "drawing",
                    "where": "负例注入：合成总长缩水",
                    "review": dict(REVIEW_META, read_value=848),
                }
            ],
            "合成总长缩水负例",
        )

        # 2. 少 1 根插针（合成）
        missing_pin_assy = _assembly_from_parts(
            "NEG-MISSING-PIN",
            {
                "Housing": housing,
                "Pins": cq.Compound.makeCompound([make_pin(-2.5), make_pin(0.0)]),
            },
        )
        _export_case(
            out_dir,
            "neg_missing_pin",
            missing_pin_assy,
            {"Housing": "插头本体", "Pins": "插针组"},
            [
                {
                    "id": "pin_count",
                    "desc": "少 1 根插针负例（期望 3 针，实际 2 针）",
                    "kind": "count",
                    "parts": ["插针", "pin"],
                    "value": 3,
                    "source": "drawing",
                    "where": "负例注入：合成少 1 根插针",
                    "review": dict(REVIEW_META, read_value=3),
                }
            ],
            "合成少 1 根插针负例",
        )

        # 3. 插针脱离导体 2 mm（合成：Pins z=[1.0, 9.0] vs Conductors z=[11.0, 21.0] -> 间隙 2.0 mm）
        detached_assy = _assembly_from_parts(
            "NEG-PIN-DETACHED",
            {
                "Housing": housing,
                "Pins": cq.Compound.makeCompound([make_pin(x, z0=1.0) for x in (-2.5, 0.0, 2.5)]),
                "Conductors": conductors,
            },
        )
        _export_case(
            out_dir,
            "neg_pin_detached",
            detached_assy,
            {"Housing": "插头本体", "Pins": "插针组", "Conductors": "铜导体"},
            [
                {
                    "id": "pin_conductor_touch",
                    "desc": "插针脱离导体负例（插针与导体间存在 2.0 mm 空气间隙）",
                    "kind": "touch",
                    "parts": ["插针", "pin"],
                    "to": ["导体", "铜", "conductor"],
                    "source": "omitted",
                    "where": "负例注入：合成插针脱离导体 2 mm",
                    "review": dict(REVIEW_META, read_value=True),
                }
            ],
            "合成插针平移脱离导体 2 mm 负例",
        )

    # 4. 缺锁紧螺母
    no_nut_assy = _assembly_from_parts(
        "NEG-MISSING-NUT",
        {
            "Housing": housing,
            "Pins": cq.Compound.makeCompound([make_pin(x) for x in (-2.5, 0.0, 2.5)]),
            "Conductors": conductors,
        },
    )
    _export_case(
        out_dir,
        "neg_missing_nut",
        no_nut_assy,
        {"Housing": "插头本体", "Pins": "插针组", "Conductors": "铜导体"},
        [
            {
                "id": "coupling_nut_exists",
                "desc": "缺锁紧螺母负例（未建锁紧螺母零件）",
                "kind": "exists",
                "parts": ["Coupling", "锁紧", "连接螺母", "联接螺母", "前螺母", "FrontNut", "Front_Nut", "Knurl", "滚花"],
                "source": "drawing",
                "where": "负例注入：删除锁紧螺母",
                "review": dict(REVIEW_META, read_value=True),
            }
        ],
        "合成缺失前端锁紧螺母负例",
    )

    # 5. 针距偏移（期望 2.5±0.05 mm，实际最小针距 1.5 mm）
    shifted_assy = _assembly_from_parts(
        "NEG-PITCH-SHIFTED",
        {
            "Housing": housing,
            "Pins": cq.Compound.makeCompound([make_pin(-2.5), make_pin(0.0), make_pin(1.5)]),
        },
    )
    _export_case(
        out_dir,
        "neg_pitch_shifted",
        shifted_assy,
        {"Housing": "插头本体", "Pins": "插针组"},
        [
            {
                "id": "pin_pitch",
                "desc": "针距偏移负例（期望 2.50±0.05 mm，实际最小中心距 1.50 mm）",
                "kind": "pitch",
                "parts": ["插针", "pin"],
                "value": 2.5,
                "tol": 0.05,
                "source": "drawing",
                "where": "负例注入：第 3 根插针位置偏移 1.0 mm",
                "review": dict(REVIEW_META, read_value=2.5),
            }
        ],
        "合成针距偏移负例（-2.5 / 0.0 / 1.5 -> 最小中心距 1.5 mm）",
    )

    # 6. 端面距偏移（期望 P1 +x 至 P2 -x 为 450±5 mm，实际偏移至 410 mm）
    p1_housing = cq.Solid.makeBox(12.0, 10.0, 8.0, cq.Vector(0.0, -5.0, 0.0))
    p2_housing = cq.Solid.makeBox(12.0, 10.0, 8.0, cq.Vector(422.0, -5.0, 0.0))  # 422 - 12 = 410 mm
    bridge_cable = cq.Solid.makeCylinder(1.5, 410.0, cq.Vector(12.0, 0.0, 4.0), cq.Vector(1, 0, 0))
    offset_assy = _assembly_from_parts(
        "NEG-FACE-OFFSET-SHIFTED",
        {
            "p1_housing": p1_housing,
            "p2_housing": p2_housing,
            "cable_jacket": bridge_cable,
        },
    )
    _export_case(
        out_dir,
        "neg_face_offset_shifted",
        offset_assy,
        {"p1_housing": "P1连接器胶壳", "p2_housing": "P2连接器胶壳", "cable_jacket": "线缆外被"},
        [
            {
                "id": "wire_span",
                "desc": "端面距偏移负例（期望 P1/P2 相向端面距 450±5 mm，实际 410 mm）",
                "kind": "face_offset",
                "parts": ["p1_housing"],
                "part_ids": ["p1_housing"],
                "of_face": "+x",
                "to": ["p2_housing"],
                "to_part_ids": ["p2_housing"],
                "to_face": "-x",
                "value": 450.0,
                "tol": 5.0,
                "source": "drawing",
                "where": "负例注入：P2 端面距缩短 40 mm",
                "review": dict(REVIEW_META, read_value=450.0),
            }
        ],
        "合成端面距偏移负例（P1 +x=12 到 P2 -x=422，实测 410 mm vs 期望 450±5 mm）",
    )

    # 7. 孔径错误（法兰板 4 处安装孔期望 Ø6.0±0.1 mm，实际钻成 Ø7.5 mm）
    wrong_dia_plate = (
        cq.Workplane("XY")
        .box(80.0, 50.0, 8.0)
        .faces(">Z")
        .workplane()
        .hole(24.0)
        .faces(">Z")
        .workplane()
        .rect(64.0, 34.0, forConstruction=True)
        .vertices()
        .hole(7.5)
        .val()
    )
    dia_assy = _assembly_from_parts("NEG-HOLE-DIAMETER-WRONG", {"flange_plate": wrong_dia_plate})
    _export_case(
        out_dir,
        "neg_hole_diameter_wrong",
        dia_assy,
        {"flange_plate": "安装法兰板"},
        [
            {
                "id": "mount_hole_diameter",
                "desc": "孔径错误负例（期望 4 处安装孔 Ø6.0±0.1 mm，实际 Ø7.5 mm）",
                "kind": "hole_diameter",
                "parts": ["flange_plate"],
                "part_ids": ["flange_plate"],
                "axis": "z",
                "count": 4,
                "value": 6.0,
                "tol": 0.1,
                "source": "drawing",
                "where": "负例注入：4 个安装孔径扩大至 Ø7.5 mm",
                "review": dict(REVIEW_META, read_value=6.0),
            }
        ],
        "合成安装孔孔径错误负例（期望 Ø6.0±0.1 mm，实际 Ø7.5 mm）",
    )

    # 8. 孔距错误（5 孔单排板期望相邻孔距 3.96±0.1 mm，末孔偏移 1.0 mm 导致末段孔距 2.96 mm）
    wrong_pitch_plate = (
        cq.Workplane("XY")
        .box(30.0, 10.0, 4.0)
        .faces(">Z")
        .workplane()
        .pushPoints([(-7.92, 0.0), (-3.96, 0.0), (0.0, 0.0), (3.96, 0.0), (6.92, 0.0)])
        .hole(1.65)
        .val()
    )
    pitch_assy = _assembly_from_parts("NEG-HOLE-PITCH-WRONG", {"pcb_plate": wrong_pitch_plate})
    _export_case(
        out_dir,
        "neg_hole_pitch_wrong",
        pitch_assy,
        {"pcb_plate": "单排孔板"},
        [
            {
                "id": "pcb_hole_pitch",
                "desc": "孔距错误负例（期望相邻孔距 3.96±0.1 mm，末孔左移 1.0 mm 致相邻距 2.96 mm）",
                "kind": "hole_pitch",
                "parts": ["pcb_plate"],
                "part_ids": ["pcb_plate"],
                "axis": "z",
                "mode": "adjacent",
                "value": 3.96,
                "tol": 0.1,
                "source": "drawing",
                "where": "负例注入：末孔位置偏移 1.0 mm",
                "review": dict(REVIEW_META, read_value=3.96),
            }
        ],
        "合成孔距偏移负例（末孔偏移 1.0 mm -> 实测末段相邻孔距 2.96 mm vs 3.96±0.1 mm）",
    )

    # 9. 孔心到基准面偏移（插口孔轴线到底面期望 4.80±0.25 mm，实际偏移至 3.20 mm）
    h2f_box = cq.Solid.makeBox(10.0, 6.0, 8.0, cq.Vector(0.0, -3.0, 0.0))
    h2f_bore = cq.Solid.makeCylinder(2.1, 12.0, cq.Vector(-1.0, 0.0, 3.2), cq.Vector(1, 0, 0))
    h2f_housing = cq.Workplane(obj=h2f_box).cut(cq.Workplane(obj=h2f_bore)).val()
    h2f_assy = _assembly_from_parts("NEG-HOLE-TO-FACE-SHIFTED", {"housing": h2f_housing})
    _export_case(
        out_dir,
        "neg_hole_to_face_shifted",
        h2f_assy,
        {"housing": "连接器胶壳"},
        [
            {
                "id": "mouth_axis_height",
                "desc": "孔心到基准面偏移负例（期望底面至插口中心线 4.80±0.25 mm，实际 3.20 mm）",
                "kind": "hole_to_face",
                "parts": ["housing"],
                "part_ids": ["housing"],
                "axis": "+x",
                "to": ["housing"],
                "to_part_ids": ["housing"],
                "to_face": "-z",
                "select": "nearest",
                "value": 4.8,
                "tol": 0.25,
                "source": "drawing",
                "where": "负例注入：插口孔中心下移 1.6 mm 至 z=3.20",
                "review": dict(REVIEW_META, read_value=4.8),
            }
        ],
        "合成孔心到基准面偏移负例（期望 z=4.80±0.25 mm，实际 3.20 mm）",
    )

    # 10. 多实体阵列首末中心距错误（5 针排针期望首末针中心距 15.84±0.2 mm，实际压缩至 13.20 mm）
    wrong_span_pins = cq.Compound.makeCompound(
        [cq.Solid.makeCylinder(0.5, 10.0, cq.Vector(-6.6 + i * 3.3, 0.0, 0.0), cq.Vector(0, 0, 1)) for i in range(5)]
    )
    span_housing = cq.Solid.makeBox(20.0, 6.0, 4.0, cq.Vector(-10.0, -3.0, 2.0))
    span_assy = _assembly_from_parts(
        "NEG-SOLID-SPAN-WRONG",
        {"housing": span_housing, "pins": wrong_span_pins},
    )
    _export_case(
        out_dir,
        "neg_solid_span_wrong",
        span_assy,
        {"housing": "排针塑胶座", "pins": "5针插针阵列"},
        [
            {
                "id": "pin_array_span",
                "desc": "多实体阵列跨距错误负例（期望 5 针首末中心距 15.84±0.2 mm，实际 13.20 mm）",
                "kind": "solid_span",
                "parts": ["pins"],
                "part_ids": ["pins"],
                "direction": "+x",
                "count": 5,
                "value": 15.84,
                "tol": 0.2,
                "source": "drawing",
                "where": "负例注入：5 针阵列间距压缩至 3.30 mm（总跨距 13.20 mm）",
                "review": dict(REVIEW_META, read_value=15.84),
            }
        ],
        "合成多实体阵列首末跨距错误负例（期望 15.84±0.2 mm，实际 13.20 mm）",
    )


def build_negatives(
    out_dir: Path,
    *,
    task36_dir: Path = DEFAULT_TASK36_DIR,
    synthetic_only: bool = False,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    used_task36 = False if synthetic_only else _build_from_task36(out_dir, task36_dir)
    _build_synthetic_connector_faults(out_dir, include_base_three=not used_task36)
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="生成至少 5 类负例 STEP 用于评测评分回归")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "eval" / "negatives")
    parser.add_argument("--task36-dir", type=Path, default=DEFAULT_TASK36_DIR)
    parser.add_argument("--synthetic-only", action="store_true", help="强制使用合成装配而不读取任务 36 STEP")
    args = parser.parse_args()
    out = build_negatives(args.out, task36_dir=args.task36_dir, synthetic_only=args.synthetic_only)
    print(out)


if __name__ == "__main__":
    main()
