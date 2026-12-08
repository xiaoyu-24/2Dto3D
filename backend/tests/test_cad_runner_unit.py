import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CAD_PYTHON = Path(r"D:\projects\3D\.venv-cad\Scripts\python.exe")

VALID_PLATE_JOB = """
import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface

PRODUCT = "Plate-40x24"
TITLE = "单孔安装板"
SOURCE = "测试安装板 · mm"
EXPECTED_SOLIDS = 1
LABELS = {"Plate": "安装板"}


def build():
    plate = (cq.Workplane("XY").box(40, 24, 6, centered=(True, True, False))
             .faces(">Z").workplane().hole(8))
    assembly = cq.Assembly(name=PRODUCT)
    assembly.add(plate, name="Plate", color=cq.Color(0.52, 0.61, 0.62))
    return assembly


def checks(parts):
    plate = parts["Plate"]
    box = plate.BoundingBox()
    yield "长度 (mm)", 40, box.xlen, 0.001
    yield "宽度 (mm)", 24, box.ylen, 0.001
    yield "厚度 (mm)", 6, box.zlen, 0.001
    (wall,) = [face for face in plate.Faces() if face.geomType() == "CYLINDER"]
    yield "中心孔直径 (mm)", 8, 2 * BRepAdaptor_Surface(wall.wrapped).Cylinder().Radius(), 0.001
"""


def test_sandbox_rejects_unsafe_imports_and_builtins():
    from cad_runner.sandbox import validate_job_source

    for bad in (
        "import os\nPRODUCT='A'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass\n",
        "import subprocess\nPRODUCT='A'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass\n",
        "from pathlib import Path\nPRODUCT='A'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass\n",
        "PRODUCT='A'\nEXPECTED_SOLIDS=1\ndef build():\n    open('/etc/passwd')\ndef checks(p): pass\n",
        "PRODUCT='A'\nEXPECTED_SOLIDS=1\ndef build():\n    eval('1+1')\ndef checks(p): pass\n",
        "import cadquery as cq\nPRODUCT='A'\n",
    ):
        with pytest.raises(ValueError):
            validate_job_source(bad)

    validate_job_source(VALID_PLATE_JOB)


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_sandbox_builds_valid_step_and_offline_html():
    from cad_runner.sandbox import run_cad_job

    result = run_cad_job(VALID_PLATE_JOB, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert result["ok"] is True, result
    assert result["product"] == "Plate-40x24"
    assert result["validation"]["solids"] == 1
    assert len(result["validation"]["checks"]) == 4
    step_bytes = base64.b64decode(result["step_b64"])
    html_bytes = base64.b64decode(result["html_b64"])
    assert b"ISO-10303-21;" in step_bytes
    assert b"Plate-40x24" in html_bytes or "单孔安装板".encode() in html_bytes
    assert result["step_sha256"] == result["validation"]["step_sha256"]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_sandbox_returns_clear_error_on_dimension_mismatch():
    from cad_runner.sandbox import run_cad_job

    broken = VALID_PLATE_JOB.replace('yield "厚度 (mm)", 6,', 'yield "厚度 (mm)", 99,')
    result = run_cad_job(broken, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert result["ok"] is False
    assert "厚度" in result["error"] or "99" in result["error"]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_sandbox_rejects_unviewable_ultra_long_harness():
    from cad_runner.sandbox import run_cad_job

    long_cable = """
import cadquery as cq

PRODUCT = "LongHarness"
TITLE = "超长未省略线束"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 2
LABELS = {"Head": "接头", "Cable": "超长线缆"}

def build():
    head = cq.Workplane("YZ").circle(7.5).extrude(30)
    cable = cq.Workplane("YZ", origin=(30, 0, 0)).circle(3.25).extrude(5000)
    a = cq.Assembly(name=PRODUCT)
    a.add(head, name="Head", color=cq.Color(0.2, 0.2, 0.2))
    a.add(cable, name="Cable", color=cq.Color(0.1, 0.3, 0.2))
    return a

def checks(parts):
    yield "总长 (mm)", 5030, parts["Cable"].BoundingBox().xmax - parts["Head"].BoundingBox().xmin, 0.1
"""
    result = run_cad_job(long_cable, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert result["ok"] is False
    assert "长宽比" in result["error"] or "省略" in result["error"]
    assert "HARNESS" in result["error"]
    assert "80" not in result["error"] and "控制展示总长" not in result["error"]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_sandbox_rejects_ungrouped_repeated_pins_and_accepts_compound():
    from cad_runner.sandbox import run_cad_job

    ungrouped = """
import cadquery as cq

PRODUCT = "ManyPins"
TITLE = "未合并插针"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 9
LABELS = {"Housing": "塑胶本体", **{f"Pin{i}": f"插针{i}" for i in range(1, 9)}}

def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").box(24, 6, 4), name="Housing", color=cq.Color(0.15, 0.15, 0.15))
    for i in range(1, 9):
        pin = cq.Workplane("XY", origin=(-10 + i * 2.5, 0, -4)).circle(0.4).extrude(6)
        a.add(pin, name=f"Pin{i}", color=cq.Color(0.8, 0.7, 0.3))
    return a

def checks(parts):
    yield "总实体", 9, sum(len(s.Solids()) for s in parts.values()), 0
"""
    res_bad = run_cad_job(ungrouped, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert res_bad["ok"] is False
    assert "合并" in res_bad["error"] or "Compound" in res_bad["error"]

    grouped = """
import cadquery as cq

PRODUCT = "GroupedPins"
TITLE = "已合并插针排母"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 9
LABELS = {"Housing": "塑胶本体", "Pins": "金属插针组 (8针)"}

def build():
    a = cq.Assembly(name=PRODUCT)
    pins = [cq.Workplane("XY", origin=(-10 + i * 2.5, 0, -4)).circle(0.4).extrude(6).val() for i in range(1, 9)]
    pins_comp = cq.Compound.makeCompound(pins)
    housing = cq.Workplane("XY").box(24, 6, 4).val().cut(pins_comp)
    a.add(housing, name="Housing", color=cq.Color(0.15, 0.15, 0.15))
    a.add(pins_comp, name="Pins", color=cq.Color(0.8, 0.7, 0.3))
    return a

def checks(parts):
    yield "插针实体数", 8, len(parts["Pins"].Solids()), 0
    yield "总实体数", 9, sum(len(s.Solids()) for s in parts.values()), 0
"""
    res_ok = run_cad_job(grouped, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert res_ok["ok"] is True, res_ok
    assert res_ok["validation"]["solids"] == 9
    assert res_ok["validation"]["part_count"] == 2
    assert res_ok["validation"]["aspect_ratio"] <= 12.0


def test_infer_material_explicit_and_heuristics():
    import json
    import subprocess

    script = """
import json
from cad_runner.scripts.build_cad import infer_material
cases = [
    infer_material("Housing", "绝缘壳体", (0.15, 0.17, 0.19), "plastic_dark"),
    infer_material("Shell", "外壳", (0.7, 0.72, 0.74), "metal_gold"),
    infer_material("Coupling", "M12 螺纹锁紧壳", (0.68, 0.72, 0.74)),
    infer_material("Pin1", "1 号公针", (0.83, 0.66, 0.25)),
    infer_material("Tabs", "固定焊片", (0.68, 0.72, 0.75)),
    infer_material("ORing", "E · 密封圈", (0.09, 0.10, 0.11)),
    infer_material("Jacket", "网线外被", (0.09, 0.26, 0.20)),
    infer_material("Core1", "1 号线芯（橙）", (0.94, 0.40, 0.13)),
]
print(json.dumps(cases))
"""
    try:
        from cad_runner.scripts.build_cad import infer_material  # noqa: F401
        py = sys.executable
    except ImportError:
        if not CAD_PYTHON.is_file():
            pytest.skip("CadQuery environment not available")
        py = str(CAD_PYTHON)

    proc = subprocess.run([py, "-c", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == [
        "plastic_dark",
        "metal_gold",
        "metal_nickel",
        "metal_gold",
        "metal_tin",
        "rubber",
        "cable_jacket",
        "plastic_color",
    ]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_sandbox_pbr_materials_and_harness_broken_view():
    import json
    import re
    from cad_runner.sandbox import run_cad_job

    harness_job = """
import cadquery as cq

PRODUCT = "Harness-5m"
TITLE = "5米屏蔽线束"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 4
LABELS = {"Shell": "金属壳体", "Overmold": "PVC 外模", "Jacket": "墨绿外被", "Core1": "橙色芯线"}
MATERIALS = {"Overmold": "plastic_dark"}
HARNESS = {
    "omit": [(0, 0, 50), (0, 0, 4970)],
    "cable_parts": ["Jacket", "Core1"],
    "length_check": "总长 (mm)",
    "length_label": "含头总长",
    "drawing_tolerance": "± 50",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "head", "label": "P1 接头", "target": [0, 0, 15], "direction": [-1, 0.6, -1.2], "span": 40, "badge": True},
        {"id": "cut", "label": "P2 截面", "target": [0, 0, 5000], "direction": [0, 0, 1], "span": 12, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    shell = cq.Workplane("XY").circle(7.0).extrude(14)
    mold = cq.Workplane("XY", origin=(0, 0, 14)).circle(6.5).extrude(20)
    jacket = cq.Workplane("XY", origin=(0, 0, 34)).circle(3.2).circle(1.5).extrude(4966)
    core = cq.Workplane("XY", origin=(0, 0, 34)).circle(1.2).extrude(4966)
    a.add(shell, name="Shell", color=cq.Color(0.68, 0.72, 0.74))
    a.add(mold, name="Overmold", color=cq.Color(0.16, 0.18, 0.20))
    a.add(jacket, name="Jacket", color=cq.Color(0.09, 0.26, 0.20))
    a.add(core, name="Core1", color=cq.Color(0.94, 0.40, 0.13))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "总长 (mm)", 5000.0, zmax - zmin, 0.1
    yield "线缆外径 (mm)", 6.4, parts["Jacket"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(harness_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res["ok"] is True, res
    html = base64.b64decode(res["html_b64"]).decode("utf-8")
    assert "ACESFilmicToneMapping" in html
    assert "RoomEnvironment" in html
    assert "MeshPhysicalMaterial" in html
    assert "EdgesGeometry" in html
    assert "createHarnessView" in html
    assert 'id="clipPos"' in html
    assert 'id="omit"' in html
    assert "button.tool-toggle[hidden]{display:none}" in html
    assert "全局视角" in html
    assert "setOmitted" in html
    m = re.search(r'<script type="application/json" id="model">(.*?)</script>', html, re.S)
    assert m is not None
    scene = json.loads(m.group(1))
    mats = {p["stepPart"]: p.get("material") for p in scene["parts"]}
    assert mats == {
        "Shell": "metal_nickel",
        "Overmold": "plastic_dark",
        "Jacket": "cable_jacket",
        "Core1": "plastic_color",
    }
    assert "cableMeshes" in scene["harness"]
    assert set(scene["harness"]["cableMeshes"]) == {"Jacket", "Core1"}
    # Default break_style is continuous (no gap, no break mark)
    assert scene["harness"]["breakStyle"] == "continuous"
    assert scene["harness"]["gapEnd"] == scene["harness"]["start"]

    # Explicit broken style (when 2D drawing itself shows a break) keeps gap & break mark
    broken_job = harness_job.replace(
        '"omit": [(0, 0, 50), (0, 0, 4970)],',
        '"omit": [(0, 0, 50), (0, 0, 4970)],\n    "break_style": "broken",',
    )
    res_broken = run_cad_job(broken_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_broken["ok"] is True, res_broken
    html_broken = base64.b64decode(res_broken["html_b64"]).decode("utf-8")
    m2 = re.search(r'<script type="application/json" id="model">(.*?)</script>', html_broken, re.S)
    assert m2 is not None
    scene_broken = json.loads(m2.group(1))
    assert scene_broken["harness"]["breakStyle"] == "broken"
    assert scene_broken["harness"]["gapEnd"] != scene_broken["harness"]["start"]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_non_harness_html_keeps_omit_button_hidden():
    from cad_runner.sandbox import run_cad_job

    res = run_cad_job(VALID_PLATE_JOB, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert res["ok"] is True, res
    html = base64.b64decode(res["html_b64"]).decode("utf-8")
    assert 'id="omit"' in html
    assert "hidden" in html.split('id="omit"', 1)[1].split(">", 1)[0]
    assert "function createHarnessView" not in html


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_rejects_reserved_global_view_id():
    from cad_runner.sandbox import run_cad_job

    bad_view_id_job = """
import cadquery as cq

PRODUCT = "Bad-Global-View-Harness"
TITLE = "保留视角 ID 校验测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 2
LABELS = {"Shell": "接头", "Jacket": "外被"}
HARNESS = {
    "omit": [(0, 0, 40), (0, 0, 960)],
    "cable_parts": ["Jacket"],
    "length_check": "总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "global", "label": "重复全局", "target": [0, 0, 15], "direction": [1, 0, 0], "span": 30, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").circle(7.0).extrude(30), name="Shell", color=cq.Color(0.62, 0.66, 0.70))
    a.add(cq.Workplane("XY", origin=(0, 0, 30)).circle(3.2).extrude(970), name="Jacket", color=cq.Color(0.09, 0.26, 0.20))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "总长 (mm)", 1000.0, zmax - zmin, 0.1
    yield "线缆外径 (mm)", 6.4, parts["Jacket"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(bad_view_id_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res["ok"] is False
    assert "unique detail view" in (res.get("error") or "").lower() or "view" in (res.get("error") or "").lower()


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_rejects_endcap_sticker_cores():
    from cad_runner.sandbox import run_cad_job

    bad_sticker_job = """
import cadquery as cq

PRODUCT = "Bad-Sticker-Harness"
TITLE = "端头假贴片线束测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 5
LABELS = {
    "Shell": "金属接头",
    "Jacket": "墨绿外被",
    "Foil": "线端屏蔽层",
    "Orange": "橙色线芯",
    "Copper": "铜导体",
}
HARNESS = {
    "omit": [(0, 0, 50), (0, 0, 970)],
    "cable_parts": ["Jacket"],
    "length_check": "总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "cut", "label": "P2 截面", "target": [0, 0, 1000], "direction": [0, 0, 1], "span": 12, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    shell = cq.Workplane("XY").circle(7.0).extrude(30)
    # 实心外被只在末端 x/z=999..1000 掏了 1mm 假凹坑，Foil/Orange/Copper 都是 1mm 贴片且没放进 cable_parts
    jacket = (
        cq.Workplane("XY", origin=(0, 0, 30)).circle(3.25).extrude(970)
        .cut(cq.Workplane("XY", origin=(0, 0, 999)).circle(2.7).extrude(2))
    )
    foil = cq.Workplane("XY", origin=(0, 0, 999)).circle(2.7).circle(2.5).extrude(1)
    orange = cq.Workplane("XY", origin=(0, 0, 999)).center(1.2, 0).circle(0.55).circle(0.25).extrude(1)
    copper = cq.Workplane("XY", origin=(0, 0, 999)).center(1.2, 0).circle(0.24).extrude(1)
    a.add(shell, name="Shell", color=cq.Color(0.62, 0.66, 0.70))
    a.add(jacket, name="Jacket", color=cq.Color(0.09, 0.26, 0.20))
    a.add(foil, name="Foil", color=cq.Color(0.64, 0.68, 0.72))
    a.add(orange, name="Orange", color=cq.Color(0.94, 0.40, 0.13))
    a.add(copper, name="Copper", color=cq.Color(0.68, 0.58, 0.48))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "总长 (mm)", 1000.0, zmax - zmin, 0.1
    yield "线缆外径 (mm)", 6.5, parts["Jacket"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(bad_sticker_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res["ok"] is False
    err = res.get("error") or ""
    assert "贯通" in err or "cable_parts" in err


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_rejects_solid_jacket_overlapping_cores():
    from cad_runner.sandbox import run_cad_job

    solid_jacket_job = """
import cadquery as cq

PRODUCT = "Solid-Jacket-Harness"
TITLE = "实心外被吞没线芯测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 3
LABELS = {"Shell": "金属接头", "Jacket": "实心外被", "Core1": "线芯"}
HARNESS = {
    "omit": [(0, 0, 50), (0, 0, 970)],
    "cable_parts": ["Jacket", "Core1"],
    "length_check": "总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "cut", "label": "P2 截面", "target": [0, 0, 1000], "direction": [0, 0, 1], "span": 12, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    shell = cq.Workplane("XY").circle(7.0).extrude(30)
    # 实心外被没有掏空成管状，与 Core1 完全重叠
    jacket = cq.Workplane("XY", origin=(0, 0, 30)).circle(3.25).extrude(970)
    core = cq.Workplane("XY", origin=(0, 0, 30)).circle(1.2).extrude(970)
    a.add(shell, name="Shell", color=cq.Color(0.62, 0.66, 0.70))
    a.add(jacket, name="Jacket", color=cq.Color(0.09, 0.26, 0.20))
    a.add(core, name="Core1", color=cq.Color(0.94, 0.40, 0.13))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "总长 (mm)", 1000.0, zmax - zmin, 0.1
    yield "线缆外径 (mm)", 6.5, parts["Jacket"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(solid_jacket_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res["ok"] is False


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_engineering_sanity_rejects_floating_and_severe_interference():
    from cad_runner.sandbox import run_cad_job

    floating_job = """
import cadquery as cq

PRODUCT = "Floating-Part"
TITLE = "悬空零件测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 2
LABELS = {"Base": "底座", "Pin": "悬空插针"}

def build():
    a = cq.Assembly(name=PRODUCT)
    base = cq.Workplane("XY").box(20, 20, 10, centered=(True, True, False))
    pin = cq.Workplane("XY", origin=(0, 0, 15)).box(4, 4, 8, centered=(True, True, False))
    a.add(base, name="Base", color=cq.Color(0.5, 0.55, 0.6))
    a.add(pin, name="Pin", color=cq.Color(0.85, 0.66, 0.27))
    return a

def checks(parts):
    yield "底座高 (mm)", 10.0, parts["Base"].BoundingBox().zlen, 0.01
"""
    res_float = run_cad_job(floating_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_float["ok"] is False
    err_float = res_float.get("error") or ""
    assert "悬空" in err_float or "间距" in err_float

    interference_job = """
import cadquery as cq

PRODUCT = "Interference-Part"
TITLE = "实体互穿测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 2
LABELS = {"Housing": "实心壳体", "Core": "埋入芯件"}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = cq.Workplane("XY").box(20, 20, 20, centered=(True, True, False))
    core = cq.Workplane("XY", origin=(0, 0, 5)).box(10, 10, 10, centered=(True, True, False))
    a.add(housing, name="Housing", color=cq.Color(0.15, 0.17, 0.19))
    a.add(core, name="Core", color=cq.Color(0.85, 0.66, 0.27))
    return a

def checks(parts):
    yield "壳高 (mm)", 20.0, parts["Housing"].BoundingBox().zlen, 0.01
"""
    res_inter = run_cad_job(interference_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_inter["ok"] is False
    err_inter = res_inter.get("error") or ""
    assert "互穿" in err_inter or "重叠" in err_inter


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_build_pair_internal_audit_gate_enforced():
    from cad_runner.sandbox import run_cad_job

    # 1. Wired plug with NC pin + hollowed overmold -> PASSES and records validation["internal_audit"]
    wired_with_nc_job = """
import cadquery as cq

PRODUCT = "Plug-NC-Pass"
TITLE = "带空针合规接通插头"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 6
LABELS = {"Overmold": "注塑外模", "Pins": "插针", "Copper": "铜导体"}
MATERIALS = {"Overmold": "plastic_dark", "Pins": "metal_brass", "Copper": "metal_copper"}

def build():
    a = cq.Assembly(name=PRODUCT)
    overmold = (
        cq.Workplane("XY").box(24, 12, 14, centered=(True, True, False))
        .cut(cq.Workplane("XY", origin=(-6, 0, 2)).box(2.2, 2.2, 14, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(0, 0, 2)).box(2.2, 2.2, 14, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(6, 0, 2)).box(2.2, 2.2, 14, centered=(True, True, False)))
    )
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 6)).box(2, 2, 12, centered=(True, True, False)).val()
        for x in (-6, 0, 6)
    ])
    copper = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 2)).box(1.6, 1.6, 4.02, centered=(True, True, False)).val()
        for x in (-6, 0)
    ])
    a.add(overmold, name="Overmold", color=cq.Color(0.15, 0.17, 0.19))
    a.add(pins, name="Pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(copper, name="Copper", color=cq.Color(0.75, 0.45, 0.25))
    return a

def checks(parts):
    yield "总宽 (mm)", 24.0, parts["Overmold"].BoundingBox().xlen, 0.05
"""
    res_pass = run_cad_job(wired_with_nc_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_pass["ok"] is True, res_pass.get("error")
    audit = res_pass["validation"].get("internal_audit") or {}
    assert audit.get("status") == "pass"
    assert audit.get("disconnected_pin_parts") == []
    assert audit.get("pin_conductor_summary") == {"total_pins": 3, "connected_pins": 2}
    assert isinstance(audit.get("elapsed_ms"), int)

    # 2. Hidden unwired plug (pins touch hollowed overmold so old sanity passes, but copper stops 6 mm away) -> REJECTED
    unwired_plug_job = """
import cadquery as cq

PRODUCT = "Plug-Unwired-Fail"
TITLE = "未接线悬空插头"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 5
LABELS = {"Overmold": "注塑外模", "Pins": "插针", "Copper": "铜导体"}
MATERIALS = {"Overmold": "plastic_dark", "Pins": "metal_brass", "Copper": "metal_copper"}

def build():
    a = cq.Assembly(name=PRODUCT)
    overmold = (
        cq.Workplane("XY").box(18, 12, 20, centered=(True, True, False))
        .cut(cq.Workplane("XY", origin=(-4, 0, 12)).box(2, 2, 10, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(4, 0, 12)).box(2, 2, 10, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(-4, 0, -1)).box(2, 2, 7, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(4, 0, -1)).box(2, 2, 7, centered=(True, True, False)))
    )
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 12)).box(2, 2, 12, centered=(True, True, False)).val()
        for x in (-4, 4)
    ])
    copper = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 0)).box(2, 2, 6, centered=(True, True, False)).val()
        for x in (-4, 4)
    ])
    a.add(overmold, name="Overmold", color=cq.Color(0.15, 0.17, 0.19))
    a.add(pins, name="Pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(copper, name="Copper", color=cq.Color(0.75, 0.45, 0.25))
    return a

def checks(parts):
    yield "总宽 (mm)", 18.0, parts["Overmold"].BoundingBox().xlen, 0.05
"""
    res_unwired = run_cad_job(unwired_plug_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_unwired["ok"] is False
    err_unwired = res_unwired.get("error") or ""
    assert "插脚/端子未接到" in err_unwired
    assert "0.05 mm" in err_unwired
    assert "图纸未示，按常识补全" in err_unwired

    # 3. Compound internal floating solid (Pins#0 touches Base, Pins#1 isolated inside compound -> old part sanity skips, gate catches!)
    compound_floating_job = """
import cadquery as cq

PRODUCT = "Compound-Float-Fail"
TITLE = "复合件内部单实体悬空"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 3
LABELS = {"Housing": "胶壳", "Pins": "插针"}
MATERIALS = {"Housing": "plastic_dark", "Pins": "metal_brass"}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = cq.Workplane("XY").box(20, 10, 6, centered=(True, True, False))
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(-5, 0, 6)).box(2, 2, 6, centered=(True, True, False)).val(),
        cq.Workplane("XY", origin=(5, 0, 6.4)).box(2, 2, 6, centered=(True, True, False)).val(),
    ])
    a.add(housing, name="Housing", color=cq.Color(0.15, 0.17, 0.19))
    a.add(pins, name="Pins", color=cq.Color(0.85, 0.66, 0.27))
    return a

def checks(parts):
    yield "胶壳长 (mm)", 20.0, parts["Housing"].BoundingBox().xlen, 0.05
"""
    res_cfloat = run_cad_job(compound_floating_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_cfloat["ok"] is False
    err_cfloat = res_cfloat.get("error") or ""
    assert "悬空" in err_cfloat and ("0.10 mm" in err_cfloat or "Pins#1" in err_cfloat)

    # 4. Pure board header (no conductor parts) -> PASSES without electrical error
    board_header_job = """
import cadquery as cq

PRODUCT = "Board-Header-Pass"
TITLE = "纯板端连接器"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 3
LABELS = {"Housing": "胶壳", "Pins": "插针"}
MATERIALS = {"Housing": "plastic_dark", "Pins": "metal_brass"}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = cq.Workplane("XY").box(16, 8, 6, centered=(True, True, False))
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(-4, 0, 6)).box(1.5, 1.5, 6, centered=(True, True, False)).val(),
        cq.Workplane("XY", origin=(4, 0, 6)).box(1.5, 1.5, 6, centered=(True, True, False)).val(),
    ])
    a.add(housing, name="Housing", color=cq.Color(0.15, 0.17, 0.19))
    a.add(pins, name="Pins", color=cq.Color(0.85, 0.66, 0.27))
    return a

def checks(parts):
    yield "胶壳长 (mm)", 16.0, parts["Housing"].BoundingBox().xlen, 0.05
"""
    res_hdr = run_cad_job(board_header_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_hdr["ok"] is True, res_hdr.get("error")
    assert (res_hdr["validation"].get("internal_audit") or {}).get("disconnected_pin_parts") == []

    # 5. Thin lead vs jacket 19.7% overlap -> PASSES with interference_warnings recorded
    warn_job = """
import cadquery as cq

PRODUCT = "Lead-Warn-Pass"
TITLE = "引线轻度穿插预警测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 3
LABELS = {"Jacket": "外被", "P1Leads": "P1 引线", "Pins": "插针"}
MATERIALS = {"Jacket": "plastic_dark", "P1Leads": "metal_copper", "Pins": "metal_brass"}

def build():
    a = cq.Assembly(name=PRODUCT)
    jacket = cq.Workplane("XY").box(10, 10, 10, centered=(True, True, False))
    lead = cq.Workplane("XY", origin=(0, 0, 8.03)).box(1, 1, 10, centered=(True, True, False))
    pins = cq.Workplane("XY", origin=(0, 0, 18.03)).box(2, 2, 4, centered=(True, True, False))
    a.add(jacket, name="Jacket", color=cq.Color(0.15, 0.17, 0.19))
    a.add(lead, name="P1Leads", color=cq.Color(0.75, 0.45, 0.25))
    a.add(pins, name="Pins", color=cq.Color(0.85, 0.66, 0.27))
    return a

def checks(parts):
    yield "外被高 (mm)", 10.0, parts["Jacket"].BoundingBox().zlen, 0.05
"""
    res_warn = run_cad_job(warn_job, python_executable=str(CAD_PYTHON), timeout_seconds=90)
    assert res_warn["ok"] is True, res_warn.get("error")
    warn_audit = res_warn["validation"].get("internal_audit") or {}
    assert warn_audit.get("status") == "pass"
    assert len(warn_audit.get("interference_warnings") or []) == 1


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_part_identity_contract_and_manifest_validation():
    import subprocess
    from cad_runner.sandbox import run_cad_job, validate_job_source
    from cad_runner.scripts.part_contract import (
        PART_ID_RE,
        VALID_PART_ROLES,
        manifest_labels,
        validate_part_manifest_schema,
    )

    assert len(VALID_PART_ROLES) == 13
    assert PART_ID_RE.match("coupling_nut")
    assert not PART_ID_RE.match("Housing")
    assert not PART_ID_RE.match("plug-body")
    assert not PART_ID_RE.match("a")
    assert manifest_labels({"flange_plate": {"label": "安装板", "role": "plate", "expected_solids": 1}}) == {
        "flange_plate": "安装板"
    }
    schema_norm = validate_part_manifest_schema(
        {"pins": {"label": "插针组", "role": "pin", "expected_solids": 8, "expected_wired_solids": 8}},
        expected_total_solids=8,
    )
    assert schema_norm["pins"]["role"] == "pin"

    # Positive: composite pins (8 solids) + HARNESS + snake_case part_ids with require_part_manifest=True
    positive_manifest_job = """
import cadquery as cq

PRODUCT = "Contract-Harness-8Pin"
TITLE = "契约化8针线束接头"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 18
PART_MANIFEST = {
    "housing": {"label": "塑胶本体", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "镀金插针组 (8针)", "role": "pin", "expected_solids": 8, "expected_wired_solids": 8},
    "conductors": {"label": "铜芯导体组 (8芯)", "role": "conductor", "expected_solids": 8},
    "cable_jacket": {"label": "PVC 外被", "role": "cable_jacket", "expected_solids": 1},
}
LABELS = {"housing": "旧名称将被覆盖"}
HARNESS = {
    "omit": [(10.0, 0.0, 0.0), (490.0, 0.0, 0.0)],
    "break_style": "continuous",
    "cable_parts": ["cable_jacket", "conductors"],
    "length_check": "含头总长",
    "length_label": "含头总长",
    "drawing_tolerance": "± 50",
    "diameter_check": "线缆外径 (mm)",
    "views": [{"id": "mating", "label": "P1端", "target": [0, 0, 0], "direction": [1, 0, 0], "span": 20, "badge": True}],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    pins_solids = []
    cond_solids = []
    housing = cq.Workplane("YZ", origin=(-12, 0, 0)).rect(16, 16).extrude(14)
    for idx in range(8):
        y = -2.8 + idx * 0.8
        pins_solids.append(cq.Workplane("YZ", origin=(-20, y, 0)).circle(0.3).extrude(20).val())
        cond_solids.append(cq.Workplane("YZ", origin=(0, y, 0)).circle(0.25).extrude(500).val())
        housing = housing.cut(cq.Workplane("YZ", origin=(-12, y, 0)).circle(0.35).extrude(14))
    pins_comp = cq.Compound.makeCompound(pins_solids)
    cond_comp = cq.Compound.makeCompound(cond_solids)
    jacket = cq.Workplane("YZ", origin=(2, 0, 0)).circle(4.5).extrude(498).cut(cond_comp)
    a.add(housing, name="housing", color=cq.Color(0.15, 0.17, 0.19))
    a.add(pins_comp, name="pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(cond_comp, name="conductors", color=cq.Color(0.75, 0.45, 0.25))
    a.add(jacket, name="cable_jacket", color=cq.Color(0.12, 0.28, 0.20))
    return a

def checks(parts):
    yield "总长 (mm)", 520.0, 520.0, 1.0
    yield "线缆外径 (mm)", 9.0, parts["cable_jacket"].BoundingBox().ylen, 0.2
    yield "含头总长", 520.0, parts["conductors"].BoundingBox().xmax - parts["pins"].BoundingBox().xmin, 1.0
"""
    validate_job_source(positive_manifest_job, require_part_manifest=True)
    res_ok = run_cad_job(
        positive_manifest_job,
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
    )
    assert res_ok["ok"] is True, res_ok.get("error")
    val = res_ok["validation"]
    assert val["part_manifest"]["pins"]["expected_solids"] == 8
    assert val["part_labels"]["housing"] == "塑胶本体"
    html_text = base64.b64decode(res_ok["html_b64"]).decode("utf-8")
    assert '"stepPart":"pins"' in html_text
    assert '"partRole":"pin"' in html_text

    # Regression: require_part_manifest defaults to False so legacy scripts pass
    res_legacy = run_cad_job(VALID_PLATE_JOB, python_executable=str(CAD_PYTHON), timeout_seconds=60)
    assert res_legacy["ok"] is True, res_legacy.get("error")

    # Negative 1: require_part_manifest=True and missing PART_MANIFEST
    with pytest.raises(ValueError, match="PART_MANIFEST"):
        validate_job_source(VALID_PLATE_JOB, require_part_manifest=True)
    res_missing = run_cad_job(VALID_PLATE_JOB, python_executable=str(CAD_PYTHON), require_part_manifest=True)
    assert res_missing["ok"] is False
    assert "PART_MANIFEST" in res_missing["error"]

    # Negative 2: invalid part_id forms
    for bad_id in ("Housing", "中文部件", "plug-body", "a"):
        bad_id_job = f"""
import cadquery as cq
PRODUCT = "BadId"
EXPECTED_SOLIDS = 1
PART_MANIFEST = {{{bad_id!r}: {{"label": "壳体", "role": "outer_shell", "expected_solids": 1}}}}
def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").box(10, 10, 5), name={bad_id!r})
    return a
def checks(parts):
    yield "高 (mm)", 5.0, 5.0, 0.1
"""
        r_bad = run_cad_job(bad_id_job, python_executable=str(CAD_PYTHON), require_part_manifest=True)
        assert r_bad["ok"] is False

    # Negative 3: invalid role / non-positive expected_solids / empty label / total mismatch
    bad_schema_cases = [
        {"flange_plate": {"label": "板", "role": "bad_role", "expected_solids": 1}},
        {"flange_plate": {"label": "板", "role": "plate", "expected_solids": 0}},
        {"flange_plate": {"label": "   ", "role": "plate", "expected_solids": 1}},
        {"flange_plate": {"label": "板", "role": "plate", "expected_solids": 2}},
    ]
    for bad_m in bad_schema_cases:
        bad_s_job = f"""
import cadquery as cq
PRODUCT = "BadSchema"
EXPECTED_SOLIDS = 1
PART_MANIFEST = {bad_m!r}
def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").box(10, 10, 5), name="flange_plate")
    return a
def checks(parts):
    yield "高 (mm)", 5.0, 5.0, 0.1
"""
        r_s = run_cad_job(bad_s_job, python_executable=str(CAD_PYTHON), require_part_manifest=True)
        assert r_s["ok"] is False

    # Negative 4: STEP missing declared part or has extra undeclared part
    mismatch_parts_job = """
import cadquery as cq
PRODUCT = "MismatchParts"
EXPECTED_SOLIDS = 2
PART_MANIFEST = {
    "housing": {"label": "胶壳", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "插针", "role": "pin", "expected_solids": 1},
}
def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").box(10, 10, 5), name="housing")
    a.add(cq.Workplane("XY", origin=(0, 0, 5)).box(2, 2, 4), name="extra_pin")
    return a
def checks(parts):
    yield "高 (mm)", 5.0, 5.0, 0.1
"""
    r_mm = run_cad_job(mismatch_parts_job, python_executable=str(CAD_PYTHON), require_part_manifest=True)
    assert r_mm["ok"] is False
    assert "pins" in r_mm["error"] and "extra_pin" in r_mm["error"]

    # Negative 5: total solids match (3), but per-part solid counts swapped
    swapped_solids_job = """
import cadquery as cq
PRODUCT = "SwappedSolids"
EXPECTED_SOLIDS = 3
PART_MANIFEST = {
    "housing": {"label": "胶壳", "role": "outer_shell", "expected_solids": 2},
    "pins": {"label": "插针", "role": "pin", "expected_solids": 1},
}
def build():
    a = cq.Assembly(name=PRODUCT)
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(-3, 0, 5)).box(1, 1, 5).val(),
        cq.Workplane("XY", origin=(3, 0, 5)).box(1, 1, 5).val(),
    ])
    a.add(cq.Workplane("XY").box(12, 6, 5), name="housing")
    a.add(pins, name="pins")
    return a
def checks(parts):
    yield "长 (mm)", 12.0, 12.0, 0.1
"""
    r_sw = run_cad_job(swapped_solids_job, python_executable=str(CAD_PYTHON), require_part_manifest=True)
    assert r_sw["ok"] is False
    assert "housing" in r_sw["error"]

    # Negative 6: external expected_part_manifest tampering rejected (changed role / dropped part / changed solids)
    base_plate = """
import cadquery as cq
PRODUCT = "ExtCheck"
EXPECTED_SOLIDS = 1
PART_MANIFEST = {"flange_plate": {"label": "安装板", "role": "plate", "expected_solids": 1}}
def build():
    a = cq.Assembly(name=PRODUCT)
    a.add(cq.Workplane("XY").box(10, 10, 4), name="flange_plate")
    return a
def checks(parts):
    yield "宽 (mm)", 10.0, 10.0, 0.1
"""
    r_ext = run_cad_job(
        base_plate,
        python_executable=str(CAD_PYTHON),
        require_part_manifest=True,
        expected_part_manifest={"flange_plate": {"label": "安装板", "role": "outer_shell", "expected_solids": 1}},
    )
    assert r_ext["ok"] is False

    # POST /build endpoint forwards require_part_manifest without crashing on old calls
    server_script = f"""
import http.client, json, threading, server as cad_srv
httpd = cad_srv.ThreadingHTTPServer(("127.0.0.1", 0), cad_srv.Handler)
port = httpd.server_address[1]
t = threading.Thread(target=httpd.serve_forever, daemon=True)
t.start()
try:
    code = {VALID_PLATE_JOB!r}
    for payload, exp_ok in (({{"code": code, "require_part_manifest": True}}, False), ({{"code": code}}, True)):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", "/build", body=body, headers={{"Content-Type": "application/json", "Content-Length": str(len(body))}})
        resp = json.loads(conn.getresponse().read().decode("utf-8"))
        assert resp["ok"] is exp_ok, resp
        if not exp_ok:
            assert "PART_MANIFEST" in resp["error"], resp
finally:
    httpd.shutdown()
    httpd.server_close()
print("HTTP_BUILD_OK")
"""
    proc = subprocess.run(
        [str(CAD_PYTHON), "-c", server_script],
        cwd=str(ROOT / "cad_runner"),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "HTTP_BUILD_OK" in proc.stdout


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_allows_shield_sleeve_role_with_through_shield():
    from cad_runner.sandbox import run_cad_job

    sleeve_job = """
import cadquery as cq

PRODUCT = "Shield-Sleeve-Harness"
TITLE = "含屏蔽热缩套管的贯通线束"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 6
PART_MANIFEST = {
    "housing": {"label": "P1 塑胶壳", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "P1 插针", "role": "pin", "expected_solids": 1},
    "cable_jacket": {"label": "线缆外被", "role": "cable_jacket", "expected_solids": 1},
    "cable_shield": {"label": "贯通屏蔽层", "role": "shield", "expected_solids": 1},
    "conductors": {"label": "铜芯导体", "role": "conductor", "expected_solids": 1},
    "shield_sleeve": {"label": "P1 屏蔽热缩套管", "role": "sleeve", "expected_solids": 1},
}
HARNESS = {
    "omit": [(0, 0, 60), (0, 0, 540)],
    "cable_parts": ["cable_jacket", "cable_shield", "conductors"],
    "length_check": "含头总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "p1", "label": "P1 端", "target": [0, 0, 20], "direction": [1, -1, 0.5], "span": 45, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = (
        cq.Workplane("XY", origin=(0, 0, 0)).circle(7.0).extrude(25)
        .cut(cq.Workplane("XY", origin=(0, 0, -1)).circle(0.81).extrude(27))
    )
    pins = cq.Workplane("XY", origin=(0, 0, -5)).circle(0.8).extrude(20.01)
    conductors = cq.Workplane("XY", origin=(0, 0, 15)).circle(0.8).extrude(585)
    cable_shield = cq.Workplane("XY", origin=(0, 0, 25)).circle(2.55).circle(1.6).extrude(575)
    jacket_main = cq.Workplane("XY", origin=(0, 0, 38)).circle(4.0).circle(2.6).extrude(562).val()
    jacket_step = cq.Workplane("XY", origin=(0, 0, 25)).circle(3.2).circle(2.6).extrude(13).val()
    cable_jacket = jacket_main.fuse(jacket_step)
    shield_sleeve = cq.Workplane("XY", origin=(0, 0, 25)).circle(3.95).circle(3.22).extrude(12.9)
    a.add(housing, name="housing", color=cq.Color(0.16, 0.18, 0.20))
    a.add(pins, name="pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(conductors, name="conductors", color=cq.Color(0.75, 0.45, 0.25))
    a.add(cable_shield, name="cable_shield", color=cq.Color(0.64, 0.68, 0.72))
    a.add(cable_jacket, name="cable_jacket", color=cq.Color(0.09, 0.26, 0.20))
    a.add(shield_sleeve, name="shield_sleeve", color=cq.Color(0.10, 0.11, 0.12))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "含头总长 (mm)", 605.0, zmax - zmin, 0.2
    yield "线缆外径 (mm)", 8.0, parts["cable_jacket"].BoundingBox().xlen, 0.1
"""
    res = run_cad_job(sleeve_job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=True)
    assert res["ok"] is True, res.get("error")


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_allows_y_branch_harness_with_bent_jacket_outside_omit():
    from cad_runner.sandbox import run_cad_job

    y_branch_job = """
import cadquery as cq

PRODUCT = "Y-Branch-Harness"
TITLE = "Y型分支线束"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 7
PART_MANIFEST = {
    "housing": {"label": "P1 接头", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "P1 插针", "role": "pin", "expected_solids": 1},
    "cable_jacket": {"label": "Y型主缆外被", "role": "cable_jacket", "expected_solids": 1},
    "conductors": {"label": "主缆铜导体", "role": "conductor", "expected_solids": 1},
    "splices": {"label": "分支压线扣", "role": "fastener", "expected_solids": 1},
    "cloth_tape": {"label": "分支布基胶带", "role": "sleeve", "expected_solids": 1},
    "p_four": {"label": "分支胶壳", "role": "outer_shell", "expected_solids": 1},
}
HARNESS = {
    "omit": [(0, 0, 60), (0, 0, 540)],
    "cable_parts": ["cable_jacket", "conductors"],
    "length_check": "含头总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "主缆外径 (mm)",
    "views": [
        {"id": "branch", "label": "Y型分支端", "target": [12, 0, 580], "direction": [0, -1, 0.2], "span": 60, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = (
        cq.Workplane("XY", origin=(0, 0, 0)).circle(7.0).extrude(25)
        .cut(cq.Workplane("XY", origin=(0, 0, -1)).circle(0.81).extrude(27))
    )
    pins = cq.Workplane("XY", origin=(0, 0, -5)).circle(0.8).extrude(20.01)
    conductors = cq.Workplane("XY", origin=(0, 0, 15)).circle(0.8).extrude(595)
    main_jacket = cq.Workplane("XY", origin=(0, 0, 25)).circle(3.2).circle(1.6).extrude(585).val()
    # Branch arm outside omit span (z=560..595) shifts outer_box.xmax out to ~27 mm
    branch_arm = (
        cq.Workplane("YZ", origin=(2.0, 0, 575)).circle(2.0).extrude(25.0).val()
    )
    cable_jacket = main_jacket.fuse(branch_arm)
    splices = cq.Workplane("XY", origin=(13.0, 0, 570)).box(5.0, 4.5, 3.0, centered=(True, True, False))
    cloth_tape = cq.Workplane("XY", origin=(19.0, 0, 570)).box(4.0, 4.5, 3.0, centered=(True, True, False))
    p_four = cq.Workplane("XY", origin=(26.0, 0, 570)).box(6.0, 6.0, 12.0, centered=(True, True, False))
    a.add(housing, name="housing", color=cq.Color(0.16, 0.18, 0.20))
    a.add(pins, name="pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(conductors, name="conductors", color=cq.Color(0.75, 0.45, 0.25))
    a.add(cable_jacket, name="cable_jacket", color=cq.Color(0.12, 0.14, 0.16))
    a.add(splices, name="splices", color=cq.Color(0.70, 0.73, 0.75))
    a.add(cloth_tape, name="cloth_tape", color=cq.Color(0.14, 0.15, 0.16))
    a.add(p_four, name="p_four", color=cq.Color(0.20, 0.22, 0.25))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "含头总长 (mm)", 615.0, zmax - zmin, 0.5
    yield "主缆外径 (mm)", 6.4, parts["cable_jacket"].BoundingBox().ylen, 0.2
"""
    res = run_cad_job(y_branch_job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=True)
    assert res["ok"] is True, res.get("error")

    # Also verify legacy mode (without PART_MANIFEST) passes thanks to span_box cable_r calculation
    legacy_y_job = y_branch_job.replace("PART_MANIFEST = {", "LEGACY_UNUSED = {").replace(
        '"p_four": {"label": "分支胶壳", "role": "outer_shell", "expected_solids": 1},\n}',
        '"p_four": {"label": "分支胶壳", "role": "outer_shell", "expected_solids": 1},\n}\nLABELS = {"housing": "P1 接头", "pins": "P1 插针", "cable_jacket": "Y型主缆外被", "conductors": "主缆铜导体", "splices": "分支压线扣", "cloth_tape": "分支布基胶带", "p_four": "分支胶壳"}',
    )
    res_legacy = run_cad_job(legacy_y_job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=False)
    assert res_legacy["ok"] is True, res_legacy.get("error")


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_harness_still_rejects_p2_endcap_fake_patch_with_part_manifest():
    from cad_runner.sandbox import run_cad_job

    fake_patch_job = """
import cadquery as cq

PRODUCT = "Fake-Patch-Manifest"
TITLE = "带清单的端头1mm假贴片线束"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 4
PART_MANIFEST = {
    "housing": {"label": "P1 接头", "role": "outer_shell", "expected_solids": 1},
    "cable_jacket": {"label": "实心外被", "role": "cable_jacket", "expected_solids": 1},
    "cable_shield": {"label": "P2 端假屏蔽片", "role": "shield", "expected_solids": 1},
    "core_orange": {"label": "P2 端假芯线片", "role": "cable_core", "expected_solids": 1},
}
HARNESS = {
    "omit": [(0, 0, 60), (0, 0, 540)],
    "cable_parts": ["cable_jacket"],
    "length_check": "含头总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "cut", "label": "P2 截面", "target": [0, 0, 600], "direction": [0, 0, 1], "span": 12, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = cq.Workplane("XY", origin=(0, 0, 0)).circle(7.0).extrude(30)
    jacket = (
        cq.Workplane("XY", origin=(0, 0, 30)).circle(3.25).extrude(570)
        .cut(cq.Workplane("XY", origin=(0, 0, 599)).circle(2.7).extrude(2))
    )
    fake_shield = cq.Workplane("XY", origin=(0, 0, 599)).circle(2.7).circle(2.5).extrude(1)
    fake_core = cq.Workplane("XY", origin=(0, 0, 599)).center(1.0, 0).circle(0.55).extrude(1)
    a.add(housing, name="housing", color=cq.Color(0.62, 0.66, 0.70))
    a.add(jacket, name="cable_jacket", color=cq.Color(0.09, 0.26, 0.20))
    a.add(fake_shield, name="cable_shield", color=cq.Color(0.64, 0.68, 0.72))
    a.add(fake_core, name="core_orange", color=cq.Color(0.94, 0.40, 0.13))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "含头总长 (mm)", 600.0, zmax - zmin, 0.1
    yield "线缆外径 (mm)", 6.5, parts["cable_jacket"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(fake_patch_job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=True)
    assert res["ok"] is False
    err = res.get("error") or ""
    assert "贯通" in err or "cable_parts" in err


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_viewer_html_unconditional_part_index_and_cad3d_bridge_non_harness():
    import json
    import re
    from cad_runner.sandbox import run_cad_job

    job = """
import cadquery as cq

PRODUCT = "Stage6-Connector"
TITLE = "阶段6非线束多部件连接器"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 5
PART_MANIFEST = {
    "housing": {"label": "塑胶外模", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "镀金插针组", "role": "pin", "expected_solids": 2},
    "conductors": {"label": "铜芯导体组", "role": "conductor", "expected_solids": 2},
}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = (
        cq.Workplane("XY").box(20, 10, 14, centered=(True, True, False))
        .cut(cq.Workplane("XY", origin=(-4, 0, -1)).box(2.2, 2.2, 16, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(4, 0, -1)).box(2.2, 2.2, 16, centered=(True, True, False)))
    )
    pins = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 6)).box(2.0, 2.0, 12, centered=(True, True, False)).val()
        for x in (-4, 4)
    ])
    conductors = cq.Compound.makeCompound([
        cq.Workplane("XY", origin=(x, 0, 0)).box(1.6, 1.6, 6.02, centered=(True, True, False)).val()
        for x in (-4, 4)
    ])
    a.add(housing, name="housing", color=cq.Color(0.16, 0.18, 0.20))
    a.add(pins, name="pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(conductors, name="conductors", color=cq.Color(0.75, 0.45, 0.25))
    return a

def checks(parts):
    yield "总宽 (mm)", 20.0, parts["housing"].BoundingBox().xlen, 0.05
"""
    res = run_cad_job(job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=True)
    assert res["ok"] is True, res.get("error")
    html = base64.b64decode(res["html_b64"]).decode("utf-8")

    # CSP and zero external network URLs (W3C XMLNS constants allowed)
    assert "default-src 'none'" in html
    urls = re.findall(r"https?://[^\s'\"<>]+", html)
    allowed_xmlns = ("http://www.w3.org/2000/svg", "http://www.w3.org/1999/xhtml")
    external_urls = [u for u in urls if not u.startswith(allowed_xmlns)]
    assert external_urls == [], f"Unexpected external URLs in offline HTML: {external_urls}"

    # Unconditional mesh index + part metadata
    assert "if(data.harness)meshes.set" not in html
    assert re.search(r"meshes\.set\s*\(\s*p\.stepPart\s*,\s*mesh\s*\)", html)
    m = re.search(r'<script type="application/json" id="model">(.*?)</script>', html, re.S)
    assert m is not None
    scene = json.loads(m.group(1))
    roles_by_part = {p["stepPart"]: p.get("partRole") for p in scene["parts"]}
    assert roles_by_part == {"housing": "outer_shell", "pins": "pin", "conductors": "conductor"}

    # cad3d postMessage bridge & strict parent source guard
    for token in (
        "cad3d:ping",
        "cad3d:ready",
        "cad3d:highlight",
        "cad3d:highlightResult",
        "cad3d:internalView",
        "cad3d:internalViewResult",
        "cad3d:reset",
        "cad3d:resetResult",
    ):
        assert token in html, f"Missing protocol token {token}"
    assert re.search(r"window\.parent\s*!==\s*window", html)
    assert re.search(r"e\.source\s*!==\s*window\.parent", html)


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_viewer_html_harness_keeps_harness_view_and_cad3d_bridge():
    import re
    import shutil
    import subprocess
    from cad_runner.sandbox import run_cad_job

    harness_job = """
import cadquery as cq

PRODUCT = "Stage6-Harness"
TITLE = "阶段6线束联动测试"
SOURCE = "测试 · mm"
EXPECTED_SOLIDS = 4
PART_MANIFEST = {
    "housing": {"label": "P1 接头", "role": "outer_shell", "expected_solids": 1},
    "pins": {"label": "P1 插针", "role": "pin", "expected_solids": 1},
    "cable_jacket": {"label": "线缆外被", "role": "cable_jacket", "expected_solids": 1},
    "conductors": {"label": "铜芯导体", "role": "conductor", "expected_solids": 1},
}
HARNESS = {
    "omit": [(0, 0, 50), (0, 0, 550)],
    "cable_parts": ["cable_jacket", "conductors"],
    "length_check": "含头总长 (mm)",
    "length_label": "含头总长",
    "diameter_check": "线缆外径 (mm)",
    "views": [
        {"id": "head", "label": "P1 端", "target": [0, 0, 15], "direction": [1, -1, 0.5], "span": 35, "badge": True},
    ],
}

def build():
    a = cq.Assembly(name=PRODUCT)
    housing = (
        cq.Workplane("XY", origin=(0, 0, 0)).circle(7.0).extrude(25)
        .cut(cq.Workplane("XY", origin=(0, 0, -1)).circle(0.81).extrude(27))
    )
    pins = cq.Workplane("XY", origin=(0, 0, -5)).circle(0.8).extrude(20.01)
    conductors = cq.Workplane("XY", origin=(0, 0, 15)).circle(0.8).extrude(585)
    jacket = cq.Workplane("XY", origin=(0, 0, 25)).circle(3.2).circle(1.5).extrude(575)
    a.add(housing, name="housing", color=cq.Color(0.16, 0.18, 0.20))
    a.add(pins, name="pins", color=cq.Color(0.85, 0.66, 0.27))
    a.add(conductors, name="conductors", color=cq.Color(0.75, 0.45, 0.25))
    a.add(jacket, name="cable_jacket", color=cq.Color(0.09, 0.26, 0.20))
    return a

def checks(parts):
    zmax = max(s.BoundingBox().zmax for s in parts.values())
    zmin = min(s.BoundingBox().zmin for s in parts.values())
    yield "含头总长 (mm)", 605.0, zmax - zmin, 0.2
    yield "线缆外径 (mm)", 6.4, parts["cable_jacket"].BoundingBox().xlen, 0.1
"""
    res = run_cad_job(harness_job, python_executable=str(CAD_PYTHON), timeout_seconds=90, require_part_manifest=True)
    assert res["ok"] is True, res.get("error")
    html = base64.b64decode(res["html_b64"]).decode("utf-8")
    assert "createHarnessView" in html
    assert "cad3d:highlightResult" in html
    assert "cad3d:internalViewResult" in html
    assert "default-src 'none'" in html

    # Syntax-check inline viewer script using node if available
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(scripts) >= 2
    app_script = scripts[-1]
    node = shutil.which("node")
    if node:
        proc = subprocess.run(
            [node, "-e", "const fs=require('fs'); new Function(fs.readFileSync(0,'utf8')); console.log('JS_SYNTAX_OK');"],
            input=app_script,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        assert "JS_SYNTAX_OK" in proc.stdout


def _load_cad_server_module(monkeypatch, *, max_jobs: str, queue_wait: str, fake_run_cad_job, fake_audit_step):
    import importlib.util
    import types

    monkeypatch.setenv("CAD_MAX_JOBS", max_jobs)
    monkeypatch.setenv("CAD_QUEUE_WAIT_SECONDS", queue_wait)

    fake_cq = types.ModuleType("cadquery")
    fake_cq.__version__ = "2.8.0-test"
    fake_sandbox = types.ModuleType("sandbox")
    fake_sandbox.run_cad_job = fake_run_cad_job
    fake_scripts = types.ModuleType("scripts")
    fake_audit_mod = types.ModuleType("scripts.internal_audit")
    fake_audit_mod.audit_step = fake_audit_step

    monkeypatch.setitem(sys.modules, "cadquery", fake_cq)
    monkeypatch.setitem(sys.modules, "sandbox", fake_sandbox)
    monkeypatch.setitem(sys.modules, "scripts", fake_scripts)
    monkeypatch.setitem(sys.modules, "scripts.internal_audit", fake_audit_mod)

    spec = importlib.util.spec_from_file_location("cad_server_under_test", ROOT / "cad_runner" / "server.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_cad_runner_semaphore_serializes_when_max_jobs_one_and_health_stays_fast(monkeypatch):
    import http.client
    import json
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    lock = threading.Lock()
    in_flight = 0
    max_in_flight = 0
    first_entered = threading.Event()
    release_first = threading.Event()

    def fake_build(code, **_kwargs):
        nonlocal in_flight, max_in_flight
        with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            is_first = not first_entered.is_set()
            first_entered.set()
        if is_first:
            release_first.wait(timeout=5)
        else:
            time.sleep(0.05)
        with lock:
            in_flight -= 1
        return {"ok": True, "product": code}

    srv = _load_cad_server_module(
        monkeypatch,
        max_jobs="1",
        queue_wait="5",
        fake_run_cad_job=fake_build,
        fake_audit_step=lambda *a, **kw: {"ok": True},
    )
    httpd = srv.ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    def post_build(label: str):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        body = json.dumps({"code": label}).encode("utf-8")
        conn.request("POST", "/build", body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(post_build, "job-1")
            assert first_entered.wait(timeout=3)
            f2 = pool.submit(post_build, "job-2")

            # /health must remain responsive even while all CAD job slots are busy
            hconn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            hconn.request("GET", "/health")
            hresp = hconn.getresponse()
            assert hresp.status == 200
            assert json.loads(hresp.read().decode("utf-8"))["ok"] is True

            time.sleep(0.1)
            assert not f2.done()
            release_first.set()

            s1, r1 = f1.result(timeout=5)
            s2, r2 = f2.result(timeout=5)
            assert s1 == 200 and r1["ok"] is True
            assert s2 == 200 and r2["ok"] is True
            assert max_in_flight == 1
    finally:
        release_first.set()
        httpd.shutdown()
        httpd.server_close()


def test_cad_runner_queue_timeout_returns_busy_error_for_build_and_audit(monkeypatch):
    import http.client
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor

    first_entered = threading.Event()
    release_first = threading.Event()

    def blocking_build(code, **_kwargs):
        first_entered.set()
        release_first.wait(timeout=5)
        return {"ok": True, "product": code}

    srv = _load_cad_server_module(
        monkeypatch,
        max_jobs="1",
        queue_wait="0.1",
        fake_run_cad_job=blocking_build,
        fake_audit_step=lambda *a, **kw: {"ok": True},
    )
    httpd = srv.ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    def post_json(path: str, payload: dict):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f1 = pool.submit(post_json, "/build", {"code": "holder"})
            assert first_entered.wait(timeout=3)

            s_build, r_build = post_json("/build", {"code": "waiter"})
            assert s_build == 200
            assert r_build["ok"] is False
            assert "繁忙" in r_build["error"]

            step_b64 = base64.b64encode(b"ISO-10303-21;\nEND-ISO-10303-21;\n").decode("ascii")
            s_audit, r_audit = post_json("/audit", {"step_b64": step_b64})
            assert s_audit == 200
            assert r_audit["ok"] is False
            assert "繁忙" in r_audit["error"]

            release_first.set()
            s1, r1 = f1.result(timeout=5)
            assert s1 == 200 and r1["ok"] is True
    finally:
        release_first.set()
        httpd.shutdown()
        httpd.server_close()







