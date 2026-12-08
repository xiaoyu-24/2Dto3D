import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CAD_PYTHON = Path(r"D:\projects\3D\.venv-cad\Scripts\python.exe")


def _sample_reading_spec(*, body_len: float = 48.0, extra_part: bool = False):
    parts = [
        {
            "part_id": "plug_body",
            "label": "插头主体",
            "role": "outer_shell",
            "expected_solids": 1,
            "source": "drawing",
            "page": 1,
            "bbox": [0.1, 0.1, 0.3, 0.3],
            "bbox_confidence": "vector_calibrated",
        },
        {
            "part_id": "pins",
            "label": "插针组",
            "role": "pin",
            "expected_solids": 4,
            "source": "drawing",
            "page": 1,
            "bbox": [0.1, 0.2, 0.2, 0.3],
            "bbox_confidence": "vector_calibrated",
        },
        {
            "part_id": "conductors",
            "label": "铜芯导体",
            "role": "conductor",
            "expected_solids": 4,
            "source": "drawing",
            "page": 1,
            "bbox": [0.3, 0.2, 0.5, 0.3],
            "bbox_confidence": "low_confidence_vision",
        },
    ]
    if extra_part:
        parts.append(
            {
                "part_id": "missing_shield",
                "label": "外屏蔽壳",
                "role": "shield",
                "expected_solids": 1,
                "source": "drawing",
                "page": 1,
                "bbox": [0.1, 0.1, 0.2, 0.2],
                "bbox_confidence": "low_confidence_vision",
            }
        )
    return {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "IV-TEST-01", "source": "drawing", "page": 1, "bbox": None, "bbox_confidence": "low_confidence_vision"},
        "parts": parts,
        "dimensions": [
            {
                "id": "D_EXT",
                "desc": "胶壳长度（非对称公差）",
                "value": body_len,
                "tol": [-0.5, 1.0],
                "measure": "extent",
                "rank": "max",
                "of": "plug_body",
                "source": "drawing",
                "page": 1,
                "bbox": [0.1, 0.1, 0.2, 0.2],
                "bbox_confidence": "vector_calibrated",
                "critical": True,
            },
            {
                "id": "D_CNT",
                "desc": "插针数量",
                "value": 4,
                "tol": [0.0, 0.0],
                "measure": "count",
                "of": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.1, 0.2, 0.2, 0.3],
                "bbox_confidence": "vector_calibrated",
            },
            {
                "id": "D_PITCH",
                "desc": "插针中心距",
                "value": 4.5,
                "tol": [-0.1, 0.1],
                "measure": "pitch",
                "of": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.2, 0.2, 0.3, 0.3],
                "bbox_confidence": "vector_calibrated",
            },
            {
                "id": "D_EXISTS",
                "desc": "胶壳存在性",
                "value": None,
                "tol": [0.0, 0.0],
                "measure": "exists",
                "of": "plug_body",
                "source": "drawing",
                "page": 1,
                "bbox": [0.1, 0.1, 0.2, 0.2],
                "bbox_confidence": "low_confidence_vision",
            },
            {
                "id": "D_TOUCH",
                "desc": "导体接触插针",
                "value": None,
                "tol": [0.0, 0.0],
                "measure": "touch",
                "of": "conductors",
                "to": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.2, 0.2, 0.3, 0.3],
                "bbox_confidence": "low_confidence_vision",
            },
            {
                "id": "D_NA",
                "desc": "辅助电性能标注",
                "value": None,
                "tol": [0.0, 0.0],
                "measure": "not_applicable",
                "of": None,
                "source": "drawing",
                "page": 1,
                "bbox": None,
                "bbox_confidence": "not_applicable",
                "reason": "非几何电性能要求",
            },
        ],
        "technical_notes": [
            {
                "id": "N1",
                "text": "线尾平齐裁断",
                "page": 1,
                "bbox": [0.5, 0.5, 0.7, 0.6],
                "bbox_confidence": "vector_calibrated",
                "status_hint": "manual_required",
                "reason": "工艺要求需目视确认",
            }
        ],
    }


def _job_source(*, body_len: float = 48.0, add_extra_inferred: bool = True, pin_gap_y: float = 4.5, touch: bool = True):
    extra_manifest = (
        '    "wire_retainer": {"label": "线束定位胶芯", "role": "insulator", "expected_solids": 1},\n'
        if add_extra_inferred
        else ""
    )
    extra_build = (
        f'    ret = cq.Workplane("XY").box(4, 18, 6).translate(({body_len + 2.0}, 0, 0))\n'
        '    assy.add(ret, name="wire_retainer", color=cq.Color(0.2, 0.2, 0.8))\n'
        if add_extra_inferred
        else ""
    )
    extra_solids = 10 if add_extra_inferred else 9
    cond_x0 = 8.0 if touch else 9.0
    return f"""
import cadquery as cq

PRODUCT = "IV-TEST-01"
TITLE = "独立验证连接器"
SOURCE = "test"
EXPECTED_SOLIDS = {extra_solids}
PART_MANIFEST = {{
    "plug_body": {{"label": "插头主体", "role": "outer_shell", "expected_solids": 1}},
    "pins": {{"label": "插针组", "role": "pin", "expected_solids": 4}},
    "conductors": {{"label": "铜芯导体", "role": "conductor", "expected_solids": 4}},
{extra_manifest}}}

def build():
    assy = cq.Assembly(name=PRODUCT)
    pins = cq.Compound.makeCompound([
        cq.Solid.makeCylinder(0.8, 16, cq.Vector(-8.0, (i - 1.5) * {pin_gap_y}, 0), cq.Vector(1, 0, 0))
        for i in range(4)
    ])
    conds = cq.Compound.makeCompound([
        cq.Solid.makeCylinder(0.7, 14, cq.Vector({cond_x0}, (i - 1.5) * {pin_gap_y}, 0), cq.Vector(1, 0, 0))
        for i in range(4)
    ])
    body = cq.Workplane("XY").box({body_len}, 24, 12).translate(({body_len / 2.0}, 0, 0))
    body = body.cut(cq.Shape.cast(pins.wrapped)).cut(cq.Shape.cast(conds.wrapped))
    assy.add(body.solids().first(), name="plug_body", color=cq.Color(0.2, 0.2, 0.2))
    assy.add(pins, name="pins", color=cq.Color(0.85, 0.7, 0.2))
    assy.add(conds, name="conductors", color=cq.Color(0.75, 0.4, 0.2))
{extra_build}
    return assy

def checks(parts):
    bb = parts["plug_body"].BoundingBox()
    yield "胶壳参考长度 (mm)", bb.xlen, bb.xlen, 0.1
"""


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_independent_verify_all_five_primitives_and_model_extra():
    from cad_runner.sandbox import run_cad_job

    spec = _sample_reading_spec(body_len=47.7)  # 48.0 inside [-0.5, +1.0] asymmetric tolerance of 47.7
    res = run_cad_job(
        _job_source(body_len=48.0, add_extra_inferred=True),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="shadow",
    )
    assert res["ok"] is True, res
    val = res["validation"]
    assert val["checks"][0]["origin"] == "model_extra"
    iv = val["independent_verification"]
    assert iv["schema"] == "independent-verify-v1"
    assert iv["mode"] == "shadow"
    assert iv["disclaimer"]
    assert "wire_retainer" in iv["part_manifest_diff"]["extra_in_model"]
    assert iv["part_manifest_diff"]["missing_drawing_parts"] == []
    # 6 dims (5 auto pass + 1 not_applicable) + 1 technical note (manual_required) = 7 total
    assert iv["counts"]["total"] == 7
    assert iv["counts"]["verified_pass"] == 5
    assert iv["counts"]["verified_fail"] == 0
    assert iv["counts"]["manual_required"] == 1
    assert iv["counts"]["not_applicable"] == 1
    assert iv["counts"]["unmatched"] == 0
    assert iv["blocking_failures"] == 0
    assert iv["auto_pass_rate"] == 1.0
    assert abs(iv["auto_checked_rate"] - 5 / 7) < 1e-4


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_independent_verify_catches_wrong_dimension_and_blocks_only_in_gate():
    from cad_runner.sandbox import run_cad_job

    # Spec expects 48.0 [-0.5, +1.0], but model builds 42.0 while self checks() returns 42==42 (PASS)!
    spec = _sample_reading_spec(body_len=48.0)
    wrong_job = _job_source(body_len=42.0, add_extra_inferred=False)

    shadow_res = run_cad_job(
        wrong_job,
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="shadow",
    )
    assert shadow_res["ok"] is True, shadow_res
    s_iv = shadow_res["validation"]["independent_verification"]
    assert s_iv["counts"]["verified_fail"] >= 1
    assert s_iv["blocking_failures"] >= 1
    d_ext = next(i for i in s_iv["items"] if i["id"] == "D_EXT")
    assert d_ext["status"] == "verified_fail"

    gate_res = run_cad_job(
        wrong_job,
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
    )
    assert gate_res["ok"] is False
    assert "D_EXT" in (gate_res["error"] + gate_res.get("stderr", ""))

    # Missing drawing-declared part also fails in gate mode
    gate_missing_part = run_cad_job(
        _job_source(body_len=48.0, add_extra_inferred=False),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=_sample_reading_spec(body_len=48.0, extra_part=True),
        independent_verify_mode="gate",
    )
    assert gate_missing_part["ok"] is False
    assert "missing_shield" in (gate_missing_part["error"] + gate_missing_part.get("stderr", ""))


def test_unmatched_and_strict_denominator_and_server_validation():
    from cad_runner.scripts.independent_verify import verify_against_reading_spec

    spec = _sample_reading_spec(body_len=48.0)
    spec["dimensions"] = [
        {"id": "U1", "desc": "失配尺寸", "value": 10.0, "tol": [-0.1, 0.1], "measure": "extent", "rank": "max", "of": "ghost", "source": "drawing", "page": 1},
        {"id": "M1", "desc": "人工项", "value": None, "tol": [0.0, 0.0], "measure": "manual", "of": None, "source": "drawing", "page": 1},
        {"id": "N_A", "desc": "不适用", "value": None, "tol": [0.0, 0.0], "measure": "not_applicable", "of": None, "source": "drawing", "page": 1, "reason": "工艺说明"},
    ]
    res = verify_against_reading_spec({}, spec, mode="shadow")
    assert res["counts"]["verified_pass"] == 0
    assert res["counts"]["unmatched"] == 1
    assert res["counts"]["manual_required"] == 2  # M1 + N1 technical note
    assert res["counts"]["not_applicable"] == 1
    assert res["auto_pass_rate"] is None
    assert res["auto_checked_rate"] == 0.0

    if CAD_PYTHON.is_file():
        probe = """
import json, sys, urllib.error, urllib.request
from http.server import HTTPServer
from threading import Thread
sys.path.insert(0, r"%s")
from server import Handler
srv = HTTPServer(("127.0.0.1", 0), Handler)
th = Thread(target=srv.serve_forever, daemon=True)
th.start()
try:
    port = srv.server_address[1]
    for bad_payload in ({"code": "x", "reading_spec": ["not-dict"]}, {"code": "x", "independent_verify_mode": "invalid"}):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/build", data=json.dumps(bad_payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("Expected HTTP 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400, exc.code
finally:
    srv.shutdown()
    srv.server_close()
print("HTTP400_OK")
""" % str(ROOT / "cad_runner").replace("\\", "\\\\")
        proc = subprocess.run([str(CAD_PYTHON), "-c", probe], capture_output=True, text=True, check=True, timeout=30)
        assert "HTTP400_OK" in proc.stdout


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_single_solid_extent_passes_multi_solid_array_and_blocks_short_pin():
    from cad_runner.sandbox import run_cad_job

    def _pin_array_job(*, short_last_pin: bool = False):
        pin_exprs = []
        for i in range(5):
            if short_last_pin and i == 4:
                length, x0 = 10.0, 0.0
            else:
                length, x0 = 14.0, -4.0
            pin_exprs.append(
                f'cq.Solid.makeCylinder(0.4, {length}, cq.Vector({x0}, {(i - 2) * 4.245:.3f}, 0), cq.Vector(1, 0, 0))'
            )
        return f"""
import cadquery as cq

PRODUCT = "IV-SSE-01"
TITLE = "单实体多针阵列测试"
SOURCE = "test"
EXPECTED_SOLIDS = 11
PART_MANIFEST = {{
    "plug_body": {{"label": "插头主体", "role": "outer_shell", "expected_solids": 1}},
    "pins": {{"label": "插针组", "role": "pin", "expected_solids": 5}},
    "conductors": {{"label": "铜芯导体", "role": "conductor", "expected_solids": 5}},
}}

def build():
    assy = cq.Assembly(name=PRODUCT)
    pins = cq.Compound.makeCompound([
        {", ".join(pin_exprs)}
    ])
    conds = cq.Compound.makeCompound([
        cq.Solid.makeCylinder(0.35, 6.0, cq.Vector(10.0, (i - 2) * 4.245, 0), cq.Vector(1, 0, 0))
        for i in range(5)
    ])
    body = cq.Workplane("XY").box(10.0, 26.0, 8.0).translate((7.0, 0, 0))
    body = body.cut(cq.Shape.cast(pins.wrapped)).cut(cq.Shape.cast(conds.wrapped))
    assy.add(body.solids().first(), name="plug_body", color=cq.Color(0.2, 0.2, 0.2))
    assy.add(pins, name="pins", color=cq.Color(0.85, 0.7, 0.2))
    assy.add(conds, name="conductors", color=cq.Color(0.75, 0.4, 0.2))
    return assy

def checks(parts):
    bb = parts["plug_body"].BoundingBox()
    yield "本体长", bb.xlen, bb.xlen, 0.1
"""

    spec = {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "IV-SSE-01", "source": "drawing", "page": 1, "bbox": None, "bbox_confidence": "low_confidence_vision"},
        "parts": [
            {"part_id": "plug_body", "label": "插头主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.1, 0.1, 0.3, 0.3], "bbox_confidence": "vector_calibrated"},
            {"part_id": "pins", "label": "插针组", "role": "pin", "expected_solids": 5, "source": "drawing", "page": 1, "bbox": [0.1, 0.2, 0.3, 0.4], "bbox_confidence": "vector_calibrated"},
            {"part_id": "conductors", "label": "铜芯导体", "role": "conductor", "expected_solids": 5, "source": "drawing", "page": 1, "bbox": [0.3, 0.2, 0.5, 0.4], "bbox_confidence": "vector_calibrated"},
        ],
        "dimensions": [
            {
                "id": "D_PIN_LEN",
                "desc": "单根插针长度",
                "value": 14.0,
                "tol": [-0.2, 0.2],
                "measure": "single_solid_extent",
                "rank": "max",
                "of": "pins",
                "source": "drawing",
                "page": 1,
                "bbox": [0.2, 0.2, 0.3, 0.3],
                "bbox_confidence": "vector_calibrated",
                "critical": True,
            }
        ],
        "technical_notes": [],
    }

    ok_res = run_cad_job(
        _pin_array_job(short_last_pin=False),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="shadow",
    )
    assert ok_res["ok"] is True, ok_res
    ok_iv = ok_res["validation"]["independent_verification"]
    assert ok_iv["counts"]["verified_pass"] == 1
    assert ok_iv["counts"]["verified_fail"] == 0
    assert ok_iv["items"][0]["status"] == "verified_pass"
    assert abs(ok_iv["items"][0]["measured"] - 14.0) < 0.01

    short_shadow = run_cad_job(
        _pin_array_job(short_last_pin=True),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="shadow",
    )
    assert short_shadow["ok"] is True
    short_iv = short_shadow["validation"]["independent_verification"]
    assert short_iv["counts"]["verified_fail"] == 1
    assert short_iv["items"][0]["status"] == "verified_fail"
    assert abs(short_iv["items"][0]["measured"] - 10.0) < 0.01

    short_gate = run_cad_job(
        _pin_array_job(short_last_pin=True),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
    )
    assert short_gate["ok"] is False
    assert "D_PIN_LEN" in (short_gate["error"] + short_gate.get("stderr", ""))


def test_user_supplied_dimension_is_measured_like_drawing():
    from cad_runner.scripts.independent_verify import verify_against_reading_spec

    # 1. Missing user_supplied part & unmatched user_supplied dim block just like drawing
    spec_missing = _sample_reading_spec(body_len=48.0)
    spec_missing["parts"] = [
        {
            "part_id": "flange",
            "label": "安装法兰",
            "role": "plate",
            "expected_solids": 1,
            "source": "user_supplied",
            "ref": "notes",
            "page": 1,
            "bbox": None,
            "bbox_confidence": "not_applicable",
        }
    ]
    spec_missing["dimensions"] = [
        {
            "id": "D_FLANGE_W",
            "desc": "法兰短边总宽",
            "value": 12.5,
            "tol": [-0.2, 0.2],
            "measure": "extent",
            "rank": "mid",
            "of": "flange",
            "source": "user_supplied",
            "ref": "notes",
            "page": 1,
            "bbox": None,
            "bbox_confidence": "not_applicable",
        }
    ]
    spec_missing["technical_notes"] = []
    res_missing = verify_against_reading_spec({}, spec_missing, mode="gate")
    assert "flange" in res_missing["part_manifest_diff"]["missing_drawing_parts"]
    assert res_missing["blocking_failures"] >= 2
    assert res_missing["items"][0]["source"] == "user_supplied"
    assert res_missing["items"][0]["ref"] == "notes"

    # 2. Real CadQuery geometry measurement for user_supplied dim (pass and fail + ref preserved)
    if CAD_PYTHON.is_file():
        from cad_runner.sandbox import run_cad_job

        spec_real = _sample_reading_spec(body_len=48.0)
        spec_real["parts"][0]["source"] = "user_supplied"
        spec_real["parts"][0]["ref"] = "attachment:1"
        spec_real["dimensions"][0]["source"] = "user_supplied"
        spec_real["dimensions"][0]["ref"] = "notes"
        spec_real["dimensions"][0]["value"] = 48.0

        pass_res = run_cad_job(
            _job_source(body_len=48.0, add_extra_inferred=False),
            python_executable=str(CAD_PYTHON),
            timeout_seconds=90,
            require_part_manifest=True,
            reading_spec=spec_real,
            independent_verify_mode="gate",
        )
        assert pass_res["ok"] is True, pass_res
        d_ext = next(i for i in pass_res["validation"]["independent_verification"]["items"] if i["id"] == "D_EXT")
        assert d_ext["status"] == "verified_pass"
        assert d_ext["source"] == "user_supplied"
        assert d_ext["ref"] == "notes"

        fail_res = run_cad_job(
            _job_source(body_len=40.0, add_extra_inferred=False),
            python_executable=str(CAD_PYTHON),
            timeout_seconds=90,
            require_part_manifest=True,
            reading_spec=spec_real,
            independent_verify_mode="gate",
        )
        assert fail_res["ok"] is False
        assert "D_EXT" in (fail_res["error"] + fail_res.get("stderr", ""))


def _two_housing_gap_job(*, p2_x0: float = 50.0, pin_z_min: float = -3.5):
    """Build two housings bridged by a cable + pins protruding below p1_housing."""
    return f"""
import cadquery as cq

PRODUCT = "IV-OFFSET-GAP"
TITLE = "端面距与间隙测试夹具"
SOURCE = "test"
EXPECTED_SOLIDS = 4
PART_MANIFEST = {{
    "p1_housing": {{"label": "P1胶壳", "role": "outer_shell", "expected_solids": 1}},
    "p2_housing": {{"label": "P2胶壳", "role": "outer_shell", "expected_solids": 1}},
    "cable_jacket": {{"label": "线缆", "role": "cable_jacket", "expected_solids": 1}},
    "pins": {{"label": "插针", "role": "pin", "expected_solids": 1}},
}}

def build():
    assy = cq.Assembly(name=PRODUCT)
    # p1_housing: x in [0, 10], y in [-5, 5], z in [0, 8]
    p1 = cq.Solid.makeBox(10.0, 10.0, 8.0, cq.Vector(0.0, -5.0, 0.0))
    # p2_housing: x in [p2_x0, p2_x0 + 10], y in [-5, 5], z in [0, 8]
    p2 = cq.Solid.makeBox(10.0, 10.0, 8.0, cq.Vector({p2_x0}, -5.0, 0.0))
    # cable bridges from x=10 to x=p2_x0 so nothing floats
    cable = cq.Solid.makeCylinder(1.5, {p2_x0} - 10.0, cq.Vector(10.0, 0.0, 4.0), cq.Vector(1, 0, 0))
    # pin touches p1 and protrudes downward to pin_z_min
    pin = cq.Solid.makeCylinder(0.6, 4.0 - ({pin_z_min}), cq.Vector(5.0, 0.0, {pin_z_min}), cq.Vector(0, 0, 1))
    p1 = cq.Workplane(obj=p1).cut(cq.Workplane(obj=pin)).val()
    assy.add(p1, name="p1_housing", color=cq.Color(0.2, 0.2, 0.2))
    assy.add(p2, name="p2_housing", color=cq.Color(0.2, 0.2, 0.25))
    assy.add(cable, name="cable_jacket", color=cq.Color(0.15, 0.15, 0.15))
    assy.add(pin, name="pins", color=cq.Color(0.85, 0.7, 0.2))
    return assy

def checks(parts):
    bb = parts["p1_housing"].BoundingBox()
    yield "P1长度", bb.xlen, bb.xlen, 0.1
"""


def _hole_plate_job(
    *,
    center_dia: float = 24.0,
    mount_dia: float = 6.0,
    mount_dx: float = 64.0,
    mount_dy: float = 34.0,
    row_hole_dia: float = 2.0,
    row_xs: tuple[float, ...] = (-8.0, -4.0, 0.0, 4.0, 8.0),
    include_holes: bool = True,
):
    """Build a flange plate with center bore + 4 mount holes + outer boss + corner fillet, plus a 1D perforated strip."""
    row_pts = ", ".join(f"({x}, 0.0)" for x in row_xs)
    hole_ops = (
        f"    plate = plate.faces('>Z').workplane().hole({center_dia})\n"
        f"    plate = plate.faces('>Z').workplane().rect({mount_dx}, {mount_dy}, forConstruction=True).vertices().hole({mount_dia})\n"
        if include_holes
        else ""
    )
    strip_ops = (
        f"    strip = strip.faces('>Z').workplane().pushPoints([{row_pts}]).hole({row_hole_dia})\n"
        if include_holes
        else ""
    )
    return f"""
import cadquery as cq

PRODUCT = "IV-HOLES"
TITLE = "孔径与孔距测试夹具"
SOURCE = "test"
EXPECTED_SOLIDS = 2
PART_MANIFEST = {{
    "flange_plate": {{"label": "安装法兰板", "role": "plate", "expected_solids": 1}},
    "pin_strip": {{"label": "单排孔条", "role": "plate", "expected_solids": 1}},
}}

def build():
    assy = cq.Assembly(name=PRODUCT)
    plate = cq.Workplane("XY").box(80.0, 50.0, 8.0)
    # Add an outer cylindrical boss (convex!) to ensure it is NOT mistaken for an inner hole
    boss = cq.Solid.makeCylinder(3.0, 4.0, cq.Vector(35.0, 0.0, 4.0), cq.Vector(0, 0, 1))
    plate = plate.union(cq.Workplane(obj=boss))
    # Add a concave L-step with a 90-degree fillet to ensure corner fillets are NOT mistaken for holes
    l_step = cq.Solid.makeBox(6.0, 10.0, 4.0, cq.Vector(-38.0, -5.0, 4.0))
    plate = plate.union(cq.Workplane(obj=l_step))
{hole_ops}
    strip = cq.Workplane("XY").box(24.0, 6.0, 4.0)
{strip_ops}
    strip = strip.translate((0.0, 28.0, 0.0))
    assy.add(plate.val(), name="flange_plate", color=cq.Color(0.6, 0.65, 0.7))
    assy.add(strip.val(), name="pin_strip", color=cq.Color(0.5, 0.55, 0.6))
    return assy

def checks(parts):
    bb = parts["flange_plate"].BoundingBox()
    yield "法兰长", bb.xlen, bb.xlen, 0.1
"""


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_new_measures_face_offset_and_gap_pass_fail_unmatched():
    from cad_runner.sandbox import run_cad_job

    spec = {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "IV-OFFSET-GAP", "source": "drawing", "page": 1, "bbox": None, "bbox_confidence": "not_applicable"},
        "parts": [
            {"part_id": "p1_housing", "label": "P1胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "p2_housing", "label": "P2胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "cable_jacket", "label": "线缆", "role": "cable_jacket", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "pins", "label": "插针", "role": "pin", "expected_solids": 1, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {
                "id": "D_WIRE_SPAN",
                "desc": "P1与P2相向出线端面间距",
                "value": 40.0,
                "tol": [-0.5, 0.5],
                "measure": "face_offset",
                "of": "p1_housing",
                "of_face": "+x",
                "to": "p2_housing",
                "to_face": "-x",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_PIN_TAIL",
                "desc": "针尖至P1安装基面伸出量",
                "value": 3.5,
                "tol": [-0.2, 0.2],
                "measure": "face_offset",
                "of": "pins",
                "of_face": "-z",
                "to": "p1_housing",
                "to_face": "-z",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_HOUSING_GAP",
                "desc": "P1与P2壳体最小净间隙",
                "value": 40.0,
                "tol": [-0.5, 0.5],
                "measure": "gap",
                "of": "p1_housing",
                "to": "p2_housing",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_MISSING_TARGET",
                "desc": "缺失目标零件的端面距",
                "value": 10.0,
                "tol": [-0.2, 0.2],
                "measure": "face_offset",
                "of": "p1_housing",
                "of_face": "+x",
                "to": "ghost_part",
                "to_face": "-x",
                "source": "drawing",
                "page": 1,
            },
        ],
        "technical_notes": [],
    }

    # Positive case: p2_x0=50 -> face_offset=40, gap=40; pin_z_min=-3.5 -> tail=3.5
    ok_res = run_cad_job(
        _two_housing_gap_job(p2_x0=50.0, pin_z_min=-3.5),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="shadow",
    )
    assert ok_res["ok"] is True, ok_res
    iv = ok_res["validation"]["independent_verification"]
    by_id = {it["id"]: it for it in iv["items"]}
    assert by_id["D_WIRE_SPAN"]["status"] == "verified_pass"
    assert abs(by_id["D_WIRE_SPAN"]["measured"] - 40.0) < 0.01
    assert by_id["D_PIN_TAIL"]["status"] == "verified_pass"
    assert abs(by_id["D_PIN_TAIL"]["measured"] - 3.5) < 0.01
    assert by_id["D_HOUSING_GAP"]["status"] == "verified_pass"
    assert abs(by_id["D_HOUSING_GAP"]["measured"] - 40.0) < 0.01
    assert by_id["D_MISSING_TARGET"]["status"] == "unmatched"
    # In shadow mode, even unmatched new measure must NOT block
    assert iv["blocking_failures"] == 0
    assert iv["counts"]["verified_pass"] == 3
    assert iv["counts"]["unmatched"] == 1

    # Negative case: p2_x0=42 -> face_offset=32, gap=32; pin_z_min=-1.5 -> tail=1.5
    bad_res = run_cad_job(
        _two_housing_gap_job(p2_x0=42.0, pin_z_min=-1.5),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="shadow",
    )
    assert bad_res["ok"] is True, bad_res  # shadow does not block!
    bad_iv = bad_res["validation"]["independent_verification"]
    bad_by_id = {it["id"]: it for it in bad_iv["items"]}
    assert bad_by_id["D_WIRE_SPAN"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_WIRE_SPAN"]["measured"] - 32.0) < 0.01
    assert bad_by_id["D_PIN_TAIL"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_PIN_TAIL"]["measured"] - 1.5) < 0.01
    assert bad_by_id["D_HOUSING_GAP"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_HOUSING_GAP"]["measured"] - 32.0) < 0.01
    assert bad_iv["blocking_failures"] == 0


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_new_measures_hole_diameter_and_hole_pitch_pass_fail():
    from cad_runner.sandbox import run_cad_job

    spec = {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "IV-HOLES", "source": "drawing", "page": 1, "bbox": None, "bbox_confidence": "not_applicable"},
        "parts": [
            {"part_id": "flange_plate", "label": "安装法兰板", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "pin_strip", "label": "单排孔条", "role": "plate", "expected_solids": 1, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {
                "id": "D_CENTER_DIA",
                "desc": "中心通孔直径",
                "value": 24.0,
                "tol": [-0.1, 0.1],
                "measure": "hole_diameter",
                "of": "flange_plate",
                "axis": "z",
                "count": 1,
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_MOUNT_DIA",
                "desc": "4处安装孔直径",
                "value": 6.0,
                "tol": [-0.1, 0.1],
                "measure": "hole_diameter",
                "of": "flange_plate",
                "axis": "z",
                "count": 4,
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_MOUNT_PITCH_X",
                "desc": "安装孔X向跨距",
                "value": 64.0,
                "tol": [-0.2, 0.2],
                "measure": "hole_pitch",
                "of": "flange_plate",
                "axis": "z",
                "mode": "span",
                "direction": "x",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_MOUNT_PITCH_Y",
                "desc": "安装孔Y向跨距",
                "value": 34.0,
                "tol": [-0.2, 0.2],
                "measure": "hole_pitch",
                "of": "flange_plate",
                "axis": "z",
                "mode": "span",
                "direction": "y",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_ROW_ADJ",
                "desc": "单排相邻孔距",
                "value": 4.0,
                "tol": [-0.1, 0.1],
                "measure": "hole_pitch",
                "of": "pin_strip",
                "axis": "z",
                "mode": "adjacent",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_ROW_SPAN",
                "desc": "单排首末孔跨距",
                "value": 16.0,
                "tol": [-0.1, 0.1],
                "measure": "hole_pitch",
                "of": "pin_strip",
                "axis": "z",
                "mode": "span",
                "source": "drawing",
                "page": 1,
            },
        ],
        "technical_notes": [],
    }

    ok_res = run_cad_job(
        _hole_plate_job(),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="shadow",
    )
    assert ok_res["ok"] is True, ok_res
    iv = ok_res["validation"]["independent_verification"]
    by_id = {it["id"]: it for it in iv["items"]}
    for did, exp_val in (
        ("D_CENTER_DIA", 24.0),
        ("D_MOUNT_DIA", 6.0),
        ("D_MOUNT_PITCH_X", 64.0),
        ("D_MOUNT_PITCH_Y", 34.0),
        ("D_ROW_ADJ", 4.0),
        ("D_ROW_SPAN", 16.0),
    ):
        assert by_id[did]["status"] == "verified_pass", f"{did}: {by_id[did]}"
        assert abs(by_id[did]["measured"] - exp_val) < 0.02, f"{did}: {by_id[did]}"

    # Negative case: wrong mount dia (7.5), wrong mount_dx (58.0), shifted last hole in row (+7.0 instead of +8.0)
    bad_res = run_cad_job(
        _hole_plate_job(mount_dia=7.5, mount_dx=58.0, row_xs=(-8.0, -4.0, 0.0, 4.0, 7.0)),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="shadow",
    )
    assert bad_res["ok"] is True, bad_res
    bad_by_id = {it["id"]: it for it in bad_res["validation"]["independent_verification"]["items"]}
    assert bad_by_id["D_CENTER_DIA"]["status"] == "verified_pass"
    assert bad_by_id["D_MOUNT_DIA"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_MOUNT_DIA"]["measured"] - 7.5) < 0.02
    assert bad_by_id["D_MOUNT_PITCH_X"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_MOUNT_PITCH_X"]["measured"] - 58.0) < 0.02
    assert bad_by_id["D_MOUNT_PITCH_Y"]["status"] == "verified_pass"
    assert bad_by_id["D_ROW_ADJ"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_ROW_ADJ"]["measured"] - 3.0) < 0.02
    assert bad_by_id["D_ROW_SPAN"]["status"] == "verified_fail"
    assert abs(bad_by_id["D_ROW_SPAN"]["measured"] - 15.0) < 0.02

    # No holes at all must be verified_fail (never pass!)
    no_holes_res = run_cad_job(
        _hole_plate_job(include_holes=False),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="shadow",
    )
    assert no_holes_res["ok"] is True, no_holes_res
    nh_items = no_holes_res["validation"]["independent_verification"]["items"]
    assert all(it["status"] == "verified_fail" for it in nh_items), nh_items


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_new_measures_shadow_vs_gate_and_legacy_regression():
    from cad_runner.sandbox import run_cad_job

    spec = {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "IV-OFFSET-GAP", "source": "drawing", "page": 1, "bbox": None, "bbox_confidence": "not_applicable"},
        "parts": [
            {"part_id": "p1_housing", "label": "P1胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "p2_housing", "label": "P2胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "cable_jacket", "label": "线缆", "role": "cable_jacket", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "pins", "label": "插针", "role": "pin", "expected_solids": 1, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {
                "id": "D_OLD_EXTENT",
                "desc": "P1长度",
                "value": 10.0,
                "tol": [-0.2, 0.2],
                "measure": "extent",
                "rank": "max",
                "of": "p1_housing",
                "source": "drawing",
                "page": 1,
            },
            {
                "id": "D_NEW_OFFSET",
                "desc": "P1与P2端面距",
                "value": 40.0,
                "tol": [-0.5, 0.5],
                "measure": "face_offset",
                "of": "p1_housing",
                "of_face": "+x",
                "to": "p2_housing",
                "to_face": "-x",
                "source": "drawing",
                "page": 1,
            },
        ],
        "technical_notes": [],
    }

    # 1. Default new_measures_mode (shadow): new measure fails, old passes -> succeeds, 0 blocking_failures, fail recorded
    shadow_res = run_cad_job(
        _two_housing_gap_job(p2_x0=42.0),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
    )
    assert shadow_res["ok"] is True, shadow_res
    s_iv = shadow_res["validation"]["independent_verification"]
    assert s_iv["new_measures_mode"] == "shadow"
    assert s_iv["counts"]["verified_pass"] == 1
    assert s_iv["counts"]["verified_fail"] == 1
    assert s_iv["blocking_failures"] == 0
    assert s_iv["blocking_details"] == []

    # 2. Explicit new_measures_mode="gate": new measure fails -> blocks!
    gate_res = run_cad_job(
        _two_housing_gap_job(p2_x0=42.0),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec,
        independent_verify_mode="gate",
        new_measures_mode="gate",
    )
    assert gate_res["ok"] is False
    assert "D_NEW_OFFSET" in (gate_res["error"] + gate_res.get("stderr", ""))

    # 3. Regression: old extent fails under default shadow new_measures_mode -> MUST STILL BLOCK!
    spec_bad_old = json.loads(json.dumps(spec))
    spec_bad_old["dimensions"][0]["value"] = 25.0  # actual is 10.0
    reg_res = run_cad_job(
        _two_housing_gap_job(p2_x0=50.0),
        python_executable=str(CAD_PYTHON),
        timeout_seconds=90,
        require_part_manifest=True,
        reading_spec=spec_bad_old,
        independent_verify_mode="gate",
    )
    assert reg_res["ok"] is False
    assert "D_OLD_EXTENT" in (reg_res["error"] + reg_res.get("stderr", ""))



