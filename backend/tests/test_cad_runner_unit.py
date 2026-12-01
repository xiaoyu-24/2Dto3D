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


