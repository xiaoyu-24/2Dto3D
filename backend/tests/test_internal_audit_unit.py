import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CAD_PYTHON = Path(r"D:\projects\3D\.venv-cad\Scripts\python.exe")
INTERNAL_AUDIT = ROOT / "cad_runner" / "scripts" / "internal_audit.py"
AUDIT_BATCH_SCRIPT = ROOT / "eval" / "audit_internal.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GENERATE_FIXTURES = r"""
import json
import sys
from pathlib import Path
import cadquery as cq

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
V = cq.Vector

def write_case(name, obj, detail):
    step_path = out / f"{name}.step"
    if isinstance(obj, cq.Assembly):
        obj.export(str(step_path))
    else:
        cq.exporters.export(obj, str(step_path))
    (out / f"{name}_detail.json").write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")

# 1. Positive: wired plug with outer overmold, cable jacket, 2 conductors reaching 2 of 3 pins (1 NC pin)
pins = cq.Compound.makeCompound([cq.Solid.makeBox(2, 2, 18, V(4, y - 1, -12)) for y in (-6, 0, 6)])
wires = cq.Compound.makeCompound([cq.Solid.makeCylinder(0.5, 34, V(6, y, 3), V(1, 0, 0)) for y in (-6, 0)])
jackets = cq.Compound.makeCompound([
    cq.Solid.makeCylinder(1.0, 26, V(14, y, 3), V(1, 0, 0)).cut(wires) for y in (-6, 0)
])
plug = cq.Solid.makeBox(20, 20, 12, V(0, -10, 0)).cut(pins).cut(wires).cut(jackets)
a1 = cq.Assembly(name="WiredPlug")
a1.add(pins, name="Pins", color=cq.Color(0.75, 0.72, 0.55))
a1.add(wires, name="Copper", color=cq.Color(0.68, 0.48, 0.28))
a1.add(jackets, name="CableJacket", color=cq.Color(0.15, 0.16, 0.18))
a1.add(plug, name="Plug", color=cq.Color(0.18, 0.20, 0.22))
write_case("positive_wired_nc", a1, {
    "state": "published",
    "validation": {
        "solids": 8,
        "part_labels": {"Pins": "三极插脚组", "Copper": "铜芯导体", "CableJacket": "线缆外被", "Plug": "插头包胶"},
    },
})

# 2. Positive: minor interference fit / solder overlap (overlap vol <= 0.5 mm^3 and <= 5% of min solid)
# Wire cylinder diameter ~1.0 radius -> cross-section area ~3.14; cylinder length 20 -> vol ~62.83 mm^3.
# Penetrate pin by 0.1 mm along x: overlap box ~0.31 mm^3 <= 0.5 mm^3 and ~0.5% <= 5%!
pin_fit = cq.Solid.makeBox(4, 4, 10, V(0, -2, -5))
wire_fit = cq.Solid.makeBox(1.5, 1.5, 20, V(3.85, -0.75, 0))  # overlaps pin_fit by 0.15 * 1.5 * 5? wait keep z in [0, 2]!
wire_fit = cq.Solid.makeBox(20, 1.5, 1.5, V(3.85, -0.75, -0.75))  # 0.15 * 1.5 * 1.5 = 0.3375 mm^3; wire vol = 45 mm^3 -> 0.75%
housing_fit = cq.Solid.makeBox(10, 10, 10, V(-2, -5, -5)).cut(pin_fit).cut(wire_fit)
a2 = cq.Assembly(name="MinorOverlap")
a2.add(pin_fit, name="Pins", color=cq.Color(0.75, 0.72, 0.55))
a2.add(wire_fit, name="Copper", color=cq.Color(0.68, 0.48, 0.28))
a2.add(housing_fit, name="Housing", color=cq.Color(0.2, 0.2, 0.22))
write_case("positive_minor_overlap", a2, {
    "state": "published",
    "validation": {
        "solids": 3,
        "part_labels": {"Pins": "端子", "Copper": "铜导体", "Housing": "胶壳"},
    },
})

# 3. Positive: pure board connector (no conductors -> must NOT report virtual_strip_isolated)
header_pins = cq.Compound.makeCompound([cq.Solid.makeBox(1.0, 1.0, 12.0, V(x - 0.5, -0.5, -4.0)) for x in (-2.5, 0.0, 2.5)])
header_housing = cq.Solid.makeBox(10.0, 4.0, 4.0, V(-5.0, -2.0, 0.0)).cut(header_pins)
a3 = cq.Assembly(name="BoardHeader")
a3.add(header_housing, name="Housing", color=cq.Color(0.85, 0.85, 0.82))
a3.add(header_pins, name="Pins", color=cq.Color(0.80, 0.70, 0.25))
write_case("positive_board_header", a3, {
    "state": "published",
    "validation": {
        "solids": 4,
        "part_labels": {"Housing": "白色针座", "Pins": "镀金插针"},
    },
})

# 4. Positive: single solid non-assembly STEP (flange plate)
plate = cq.Workplane("XY").box(30, 20, 4).val()
write_case("positive_single_solid", plate, {
    "state": "published",
    "validation": {
        "solids": 1,
        "part_labels": {"Plate": "铝合金安装板"},
    },
})

# 5. Negative: hidden floating pins inside overmold (pins touch hollowed plug cavity edge, NOT copper: gap = 2.0 mm)
pins_bad = cq.Compound.makeCompound([cq.Solid.makeBox(2, 2, 18, V(4, y - 1, -12)) for y in (-6, 0, 6)])
wires_bad = cq.Compound.makeCompound([cq.Solid.makeCylinder(0.5, 25, V(8, y, 3), V(1, 0, 0)) for y in (-6, 0, 6)])  # stops at x=8 while pin ends at x=6 (gap=2 mm)
plug_bad = cq.Solid.makeBox(20, 20, 12, V(0, -10, 0)).cut(pins_bad).cut(wires_bad)
a5 = cq.Assembly(name="UnwiredPlug")
a5.add(pins_bad, name="Pins", color=cq.Color(0.75, 0.72, 0.55))
a5.add(wires_bad, name="Copper", color=cq.Color(0.68, 0.48, 0.28))
a5.add(plug_bad, name="Plug", color=cq.Color(0.18, 0.20, 0.22))
write_case("negative_unwired_plug", a5, {
    "state": "published",
    "validation": {
        "solids": 7,
        "part_labels": {"Pins": "插脚组", "Copper": "铜导体", "Plug": "插头包胶"},
    },
})

# 6. Negative: floating solid inside a multi-solid compound (AABB overlaps Housing, but pin#2 floats inside air pocket!)
pocket = cq.Solid.makeBox(6, 6, 8, V(1.0, 3.0, -1.0))  # large air pocket at y=6
pins_comp = cq.Compound.makeCompound([
    cq.Solid.makeBox(2, 2, 14, V(3, -7, -2)),
    cq.Solid.makeBox(2, 2, 14, V(3, -1, -2)),
    cq.Solid.makeBox(1.5, 1.5, 4, V(3.25, 5.25, 1.0)),  # floats inside pocket with >=1mm gap on all sides!
])
housing_pocket = cq.Solid.makeBox(10, 20, 8, V(0, -10, 0)).cut(pocket).cut(
    cq.Solid.makeBox(2, 2, 14, V(3, -7, -2))
).cut(cq.Solid.makeBox(2, 2, 14, V(3, -1, -2)))
a6 = cq.Assembly(name="CompoundFloating")
a6.add(housing_pocket, name="Housing", color=cq.Color(0.2, 0.2, 0.25))
a6.add(pins_comp, name="Pins", color=cq.Color(0.8, 0.7, 0.3))
write_case("negative_compound_floating", a6, {
    "state": "published",
    "validation": {
        "solids": 4,
        "part_labels": {"Housing": "胶壳", "Pins": "插针组"},
    },
})

# 7. Negative: un-hollowed shell causing severe interference (>0.25 mm^3 and >15% of smaller solid)
pin_inner = cq.Solid.makeBox(2, 2, 10, V(4, -1, 1))  # fully/partially embedded inside solid shell (40 mm^3; overlap ~80%)
shell_uncut = cq.Solid.makeBox(10, 10, 8, V(0, -5, 0))  # NOT cut!
a7 = cq.Assembly(name="ShellInterference")
a7.add(shell_uncut, name="Housing", color=cq.Color(0.2, 0.2, 0.25))
a7.add(pin_inner, name="Pins", color=cq.Color(0.8, 0.7, 0.3))
write_case("negative_severe_shell", a7, {
    "state": "published",
    "validation": {
        "solids": 2,
        "part_labels": {"Housing": "未掏空外壳", "Pins": "插针"},
    },
})

# 8. Negative: harness core-to-core interference (>0.05 mm^3 and >5%, while <=0.25 mm^3 / <=15% of wire!)
# Core1 along X at y=0, z=0: box(20, 1.0, 1.0) -> vol = 20 mm^3
# Core2 parallel at y=0.88, z=0: box(1.0, 1.0, 1.0) overlaps? No, overlap in y = 0.12 mm, x overlap = 1.0 -> wait:
# x in [0, 20], y in [0, 1], z in [0, 1], vol = 20 mm^3
# WireB cross: box(2, 1, 1) -> vol = 2 mm^3, overlap = 0.12 * 1 * 1? Better: make WireB vol = 1.5 mm^3 (1.5x1x1),
# overlap = 0.12 * 1.2 * 1.0 = 0.144 mm^3 (> 0.05 mm^3) -> ratio = 0.144 / 1.5 = 9.6% (> 5%, and < 15%!).
core1 = cq.Solid.makeBox(20, 1.0, 1.0, V(0, 0, 0))
core2 = cq.Solid.makeBox(1.5, 1.0, 1.0, V(5.0, 0.88, 0.0))  # vol=1.5; overlap x=1.5, y=0.12, z=1.0 -> vol=0.18 mm^3 (>0.05, <=0.25), ratio=12% (>5%, <=15%)
plug_c = cq.Solid.makeBox(3, 4, 3, V(-1, -1, -1)).cut(core1)
a8 = cq.Assembly(name="WireOverlap")
a8.add(core1, name="WireRed", color=cq.Color(0.8, 0.2, 0.2))
a8.add(core2, name="WireBlue", color=cq.Color(0.2, 0.4, 0.8))
a8.add(plug_c, name="Housing", color=cq.Color(0.2, 0.2, 0.2))
write_case("negative_wire_overlap", a8, {
    "state": "published",
    "validation": {
        "solids": 3,
        "part_labels": {"WireRed": "红芯线绝缘", "WireBlue": "蓝芯线绝缘", "Housing": "胶壳"},
    },
})
"""


@pytest.fixture(scope="module")
def audit_fixtures(tmp_path_factory):
    if not CAD_PYTHON.is_file():
        pytest.skip("Local CadQuery venv not present")
    fix_dir = tmp_path_factory.mktemp("audit-fixtures")
    gen = fix_dir / "gen.py"
    gen.write_text(GENERATE_FIXTURES, encoding="utf-8")
    subprocess.run([str(CAD_PYTHON), str(gen), str(fix_dir)], check=True)
    return fix_dir


def run_cli_audit(step_path: Path, labels_path: Path | None = None, *extra: str) -> dict:
    cmd = [str(CAD_PYTHON), str(INTERNAL_AUDIT), str(step_path)]
    if labels_path is not None:
        cmd += ["--labels", str(labels_path)]
    cmd += list(extra)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, f"internal_audit failed: {proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout)


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_internal_audit_passes_positives_and_minor_overlaps_without_false_alarms(audit_fixtures):
    # 1. Wired plug with 1 NC empty pin must pass (whole group wired 2/3, 0 floating, 0 severe interference)
    res_plug = run_cli_audit(
        audit_fixtures / "positive_wired_nc.step",
        audit_fixtures / "positive_wired_nc_detail.json",
    )
    assert res_plug["schema"] == "internal-audit-v1"
    assert res_plug["status"] == "pass", res_plug
    assert res_plug["part_count"] == 4
    assert res_plug["solid_count"] == 8
    assert res_plug["floating_solids"] == []
    assert res_plug["disconnected_pin_parts"] == []
    assert res_plug["severe_interference"] == []
    assert res_plug["pin_conductor_summary"] == {"total_pins": 3, "connected_pins": 2}
    # NC pin reported cleanly in virtual_strip_isolated without falsely failing status
    assert len(res_plug["virtual_strip_isolated"]) == 1
    assert res_plug["virtual_strip_isolated"][0]["part"] == "Pins"
    assert res_plug["virtual_strip_isolated"][0]["solid_idx"] == 2

    # 2. Reasonable solder / interference fit -> minor_overlaps only, status pass
    res_minor = run_cli_audit(
        audit_fixtures / "positive_minor_overlap.step",
        audit_fixtures / "positive_minor_overlap_detail.json",
    )
    assert res_minor["status"] == "pass", res_minor
    assert res_minor["severe_interference"] == []
    assert len(res_minor["minor_overlaps"]) == 1
    assert 0.25 < res_minor["minor_overlaps"][0]["volume_mm3"] <= 0.5
    assert res_minor["minor_overlaps"][0]["ratio"] <= 0.05

    # 3. Pure board header (no conductors) -> no virtual strip alarm
    res_header = run_cli_audit(
        audit_fixtures / "positive_board_header.step",
        audit_fixtures / "positive_board_header_detail.json",
    )
    assert res_header["status"] == "pass", res_header
    assert res_header["virtual_strip_isolated"] == []
    assert res_header["floating_solids"] == []

    # 4. Single-solid non-assembly STEP -> supported cleanly
    res_plate = run_cli_audit(
        audit_fixtures / "positive_single_solid.step",
        audit_fixtures / "positive_single_solid_detail.json",
    )
    assert res_plate["status"] == "pass", res_plate
    assert res_plate["part_count"] == 1
    assert res_plate["solid_count"] == 1


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_internal_audit_catches_all_five_negative_failure_modes(audit_fixtures, tmp_path):
    # 1. Hidden floating pins after virtual overmold strip
    res_unwired = run_cli_audit(
        audit_fixtures / "negative_unwired_plug.step",
        audit_fixtures / "negative_unwired_plug_detail.json",
    )
    assert res_unwired["status"] == "fail", res_unwired
    assert "Pins" in res_unwired["disconnected_pin_parts"]
    assert res_unwired["pin_conductor_summary"] == {"total_pins": 3, "connected_pins": 0}
    assert len(res_unwired["virtual_strip_isolated"]) == 3
    assert all(item["gap_mm"] >= 1.9 for item in res_unwired["virtual_strip_isolated"])

    # 2. Floating single solid inside multi-solid compound (even when compound AABB touches Housing)
    res_float = run_cli_audit(
        audit_fixtures / "negative_compound_floating.step",
        audit_fixtures / "negative_compound_floating_detail.json",
    )
    assert res_float["status"] == "fail", res_float
    assert len(res_float["floating_solids"]) == 1
    assert res_float["floating_solids"][0]["part"] == "Pins"
    assert res_float["floating_solids"][0]["solid_idx"] == 2
    assert res_float["floating_solids"][0]["gap_mm"] >= 0.5

    # 3. Severe shell/metal interference (>0.25 mm^3 and >15%)
    res_shell = run_cli_audit(
        audit_fixtures / "negative_severe_shell.step",
        audit_fixtures / "negative_severe_shell_detail.json",
    )
    assert res_shell["status"] == "fail", res_shell
    assert len(res_shell["severe_interference"]) == 1
    assert res_shell["severe_interference"][0]["ratio"] > 0.15

    # 4. Wire-to-wire core interference (>0.05 mm^3 and >5%, stricter than ordinary parts!)
    res_wire = run_cli_audit(
        audit_fixtures / "negative_wire_overlap.step",
        audit_fixtures / "negative_wire_overlap_detail.json",
    )
    assert res_wire["status"] == "fail", res_wire
    assert len(res_wire["severe_interference"]) == 1
    assert 0.05 < res_wire["severe_interference"][0]["volume_mm3"] <= 0.25
    assert 0.05 < res_wire["severe_interference"][0]["ratio"] <= 0.15

    # 5. STEP part / solid count mismatch vs expected detail/manifest
    wrong_detail = tmp_path / "wrong_detail.json"
    wrong_detail.write_text(json.dumps({
        "state": "published",
        "validation": {
            "solids": 99,
            "part_labels": {"Housing": "针座", "Pins": "插针", "MissingPart": "漏建零件"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    res_manifest = run_cli_audit(audit_fixtures / "positive_board_header.step", wrong_detail)
    assert res_manifest["status"] == "fail", res_manifest
    assert len(res_manifest["manifest_issues"]) >= 1

    # 6. Budget exhaustion records skipped_pairs transparently without silent pass
    res_skipped = run_cli_audit(
        audit_fixtures / "negative_severe_shell.step",
        audit_fixtures / "negative_severe_shell_detail.json",
        "--max-intersect-pairs",
        "0",
    )
    assert res_skipped["skipped_pairs"] >= 1
    assert len(res_skipped["skipped_pair_details"]) >= 1


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_cad_runner_server_post_audit_endpoint(audit_fixtures):
    step_b64 = base64.b64encode((audit_fixtures / "negative_unwired_plug.step").read_bytes()).decode("ascii")
    labels = json.loads((audit_fixtures / "negative_unwired_plug_detail.json").read_text(encoding="utf-8"))["validation"]["part_labels"]
    probe_code = """
import json, threading, urllib.request
from http.server import ThreadingHTTPServer
import sys
sys.path.insert(0, r"cad_runner")
import server

srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
port = srv.server_port
try:
    health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health").read().decode())
    assert health["ok"] is True
    payload = json.loads(sys.stdin.read())
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/audit",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    resp = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
    print(json.dumps(resp, ensure_ascii=False))
finally:
    srv.shutdown()
    srv.server_close()
"""
    proc = subprocess.run(
        [str(CAD_PYTHON), "-c", probe_code],
        input=json.dumps({"step_b64": step_b64, "part_labels": labels}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )
    assert proc.returncode == 0, f"server /audit failed: {proc.stderr}\n{proc.stdout}"
    resp = json.loads(proc.stdout)
    assert resp["schema"] == "internal-audit-v1"
    assert resp["status"] == "fail"
    assert "Pins" in resp["disconnected_pin_parts"]


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_eval_audit_internal_batch_report(audit_fixtures, tmp_path):
    run_dir = tmp_path / "run"
    for name in ("positive_wired_nc", "positive_board_header", "negative_unwired_plug"):
        cdir = run_dir / name
        cdir.mkdir(parents=True)
        (cdir / "model.step").write_bytes((audit_fixtures / f"{name}.step").read_bytes())
        (cdir / "detail.json").write_bytes((audit_fixtures / f"{name}_detail.json").read_bytes())

    proc = subprocess.run(
        [str(CAD_PYTHON), str(AUDIT_BATCH_SCRIPT), str(run_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, f"audit_internal.py failed: {proc.stderr}\n{proc.stdout}"
    audit_json = json.loads((run_dir / "internal_audit.json").read_text(encoding="utf-8"))
    report_md = (run_dir / "internal_audit_report.md").read_text(encoding="utf-8")
    assert audit_json["summary"]["total_cases"] == 3
    assert audit_json["summary"]["passed"] == 2
    assert audit_json["summary"]["failed"] == 1
    assert "negative_unwired_plug" in report_md
    assert "positive_wired_nc" in report_md


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_role_priority_dual_thresholds_warnings_and_budget(tmp_path):
    script = r"""
import json
import sys
from pathlib import Path

import cadquery as cq

sys.path.insert(0, r"cad_runner/scripts")
import internal_audit as ia

roles = {
    "SocketWires": ia.infer_part_role("SocketWires", "插孔引线", (0.75, 0.45, 0.25), explicit_material="metal_copper"),
    "PlugWires": ia.infer_part_role("PlugWires", "插头引线", (0.75, 0.45, 0.25), explicit_material="metal_copper"),
    "P1Leads": ia.infer_part_role("P1Leads", "P1 引线", (0.75, 0.45, 0.25), explicit_material="metal_copper"),
    "PinLeads": ia.infer_part_role("PinLeads", "插针引线", (0.75, 0.45, 0.25), explicit_material="metal_copper"),
    "LeadSleeve": ia.infer_part_role("LeadSleeve", "引线热缩套", (0.15, 0.17, 0.19), explicit_material="plastic_dark"),
    "Sockets": ia.infer_part_role("Sockets", "母插孔", (0.85, 0.66, 0.27), explicit_material="metal_brass"),
    "Pins": ia.infer_part_role("Pins", "公插针", (0.85, 0.66, 0.27), explicit_material="metal_brass"),
}

def _export(asm, path: Path):
    asm.export(str(path))
    return path

# 1. Mechanical clearance 0.075 mm: should pass under MECHANICAL_CONTACT_GAP_MM=0.10
a_mech = cq.Assembly(name="mech_0075")
a_mech.add(cq.Workplane("XY").box(10, 10, 4, centered=(True, True, False)), name="Cap")
a_mech.add(cq.Workplane("XY", origin=(0, 0, 4.075)).box(6, 6, 3, centered=(True, True, False)), name="Clamp")
p_mech = _export(a_mech, tmp_path / "mech_0075.step")
r_mech = ia.audit_step(p_mech, materials={"Cap": "plastic_dark", "Clamp": "metal_steel"})

# 2. Electrical gap 0.075 mm inside hollowed overmold: must STILL fail under ELECTRICAL_CONTACT_GAP_MM=0.05
a_elec = cq.Assembly(name="elec_0075")
housing = cq.Workplane("XY").box(14, 10, 12, centered=(True, True, False)).cut(
    cq.Workplane("XY", origin=(0, 0, 2)).box(4, 4, 12, centered=(True, True, False))
)
pin = cq.Workplane("XY", origin=(0, 0, 6)).box(4, 4, 8, centered=(True, True, False))
copper = cq.Workplane("XY", origin=(0, 0, 0)).box(4, 4, 5.925, centered=(True, True, False))
a_elec.add(housing, name="Overmold")
a_elec.add(pin, name="Contacts")
a_elec.add(copper, name="Copper")
p_elec = _export(a_elec, tmp_path / "elec_0075.step")
r_elec = ia.audit_step(p_elec, materials={"Overmold": "plastic_dark", "Contacts": "metal_brass", "Copper": "metal_copper"})

# 3. 19.7% overlap (vol > 0.25 mm3, 0.15 < ratio <= 0.25) on non-wire parts -> interference_warnings (pass)
a_warn = cq.Assembly(name="warn_197")
jacket = cq.Workplane("XY").box(10, 10, 10, centered=(True, True, False))
lead = cq.Workplane("XY", origin=(0, 0, 8.03)).box(1, 1, 10, centered=(True, True, False))  # vol=10, overlap=1.97 (19.7%)
pin_w = cq.Workplane("XY", origin=(0, 0, 18.03)).box(2, 2, 4, centered=(True, True, False))
a_warn.add(jacket, name="Jacket")
a_warn.add(lead, name="P1Leads")
a_warn.add(pin_w, name="Pins")
p_warn = _export(a_warn, tmp_path / "warn_197.step")
r_warn = ia.audit_step(p_warn, materials={"Jacket": "plastic_dark", "P1Leads": "metal_copper", "Pins": "metal_brass"})

# 4. Zero-reload audit_restored parity + budget guardrail
restored_warn = ia._load_step_parts(p_warn)
r_restored = ia.audit_restored(
    restored_warn,
    materials={"Jacket": "plastic_dark", "P1Leads": "metal_copper", "Pins": "metal_brass"},
)
r_budget = ia.audit_restored(
    restored_warn,
    materials={"Jacket": "plastic_dark", "P1Leads": "metal_copper", "Pins": "metal_brass"},
    contact_time_budget_seconds=0.0,
)

print(json.dumps({
    "constants": {
        "electrical": ia.ELECTRICAL_CONTACT_GAP_MM,
        "mechanical": ia.MECHANICAL_CONTACT_GAP_MM,
        "severe_ratio": ia.SEVERE_GENERAL_MIN_RATIO,
        "warn_ratio": ia.WARN_GENERAL_MIN_RATIO,
    },
    "roles": roles,
    "r_mech": r_mech,
    "r_elec": r_elec,
    "r_warn": r_warn,
    "r_restored": r_restored,
    "r_budget": r_budget,
}, ensure_ascii=False))
"""
    proc = subprocess.run(
        [str(CAD_PYTHON), "-c", script.replace("tmp_path", f"Path(r'''{tmp_path}''')")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, f"CadQuery probe failed: {proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout)

    assert data["constants"]["electrical"] == 0.05
    assert data["constants"]["mechanical"] == 0.10
    assert data["constants"]["severe_ratio"] == 0.25
    assert data["constants"]["warn_ratio"] == 0.15

    assert data["roles"]["SocketWires"] == ["conductor", True]
    assert data["roles"]["PlugWires"] == ["conductor", True]
    assert data["roles"]["P1Leads"] == ["conductor", True]
    assert data["roles"]["PinLeads"] == ["conductor", True]
    assert data["roles"]["LeadSleeve"][0] == "cable_jacket"
    assert data["roles"]["Sockets"] == ["pin", False]
    assert data["roles"]["Pins"] == ["pin", False]

    assert data["r_mech"]["status"] == "pass"
    assert data["r_mech"]["floating_solids"] == []

    assert data["r_elec"]["status"] == "fail"
    assert "Contacts" in data["r_elec"]["disconnected_pin_parts"]

    assert data["r_warn"]["status"] == "pass"
    assert data["r_warn"]["severe_interference"] == []
    assert len(data["r_warn"]["interference_warnings"]) == 1
    assert data["r_warn"]["interference_warnings"][0]["ratio"] == pytest.approx(0.197, abs=0.005)

    for key in ("status", "floating_solids", "disconnected_pin_parts", "severe_interference", "interference_warnings"):
        assert data["r_restored"][key] == data["r_warn"][key]

    assert data["r_budget"]["contact_budget_exceeded"] is True
    assert data["r_budget"]["floating_solids"] == []
    assert data["r_budget"]["skipped_pairs"] > 0


@pytest.mark.skipif(not CAD_PYTHON.is_file(), reason="Local CadQuery venv not present")
def test_part_manifest_deterministic_roles_without_keywords(tmp_path):
    script = r"""
import json
import sys
from pathlib import Path

import cadquery as cq

sys.path.insert(0, r"cad_runner/scripts")
import internal_audit as ia
from part_contract import VALID_PART_ROLES

# 1. Verify all 13 roles map cleanly in infer_part_role
role_checks = {
    role: ia.infer_part_role("opaque_part", "未知件", (0.5, 0.5, 0.5), manifest_role=role)
    for role in sorted(VALID_PART_ROLES)
}

# 2. Keywordless IDs (part_gamma / part_alpha / part_beta) trigger deterministic virtual strip via part_manifest
def _build_opaque(wired: bool, path: Path):
    a = cq.Assembly(name="opaque")
    housing = (
        cq.Workplane("XY").box(14, 10, 16, centered=(True, True, False))
        .cut(cq.Workplane("XY", origin=(0, 0, 8)).box(3, 3, 10, centered=(True, True, False)))
        .cut(cq.Workplane("XY", origin=(0, 0, -1)).box(3, 3, 6 if not wired else 9, centered=(True, True, False)))
    )
    pin = cq.Workplane("XY", origin=(0, 0, 8)).box(3, 3, 10, centered=(True, True, False))
    cond = cq.Workplane("XY", origin=(0, 0, 0)).box(3, 3, 8.01 if wired else 5.0, centered=(True, True, False))
    a.add(housing, name="part_gamma", color=cq.Color(0.5, 0.5, 0.5))
    a.add(pin, name="part_alpha", color=cq.Color(0.5, 0.5, 0.5))
    a.add(cond, name="part_beta", color=cq.Color(0.5, 0.5, 0.5))
    a.export(str(path))

p_fail = tmp_path / "opaque_fail.step"
p_pass = tmp_path / "opaque_pass.step"
_build_opaque(False, p_fail)
_build_opaque(True, p_pass)

manifest = {
    "part_gamma": {"label": "件一", "role": "outer_shell", "expected_solids": 1},
    "part_alpha": {"label": "件二", "role": "pin", "expected_solids": 1},
    "part_beta": {"label": "件三", "role": "conductor", "expected_solids": 1},
}
res_fail = ia.audit_step(p_fail, part_labels={"part_gamma": "件一", "part_alpha": "件二", "part_beta": "件三"}, part_manifest=manifest)
res_pass = ia.audit_step(p_pass, part_labels={"part_gamma": "件一", "part_alpha": "件二", "part_beta": "件三"}, part_manifest=manifest)

# 3. cable_core vs cable_jacket: 8% (> 0.05 mm3) overlap fails ONLY when both are cable_core (is_wire_core=True)
a_ov = cq.Assembly(name="wire_ov")
a_ov.add(cq.Workplane("XY").box(1.0, 1.0, 1.0, centered=(True, True, False)), name="item_one")
a_ov.add(cq.Workplane("XY", origin=(0, 0, 0.92)).box(1.0, 1.0, 1.0, centered=(True, True, False)), name="item_two")
p_ov = tmp_path / "wire_ov.step"
a_ov.export(str(p_ov))

ov_core = ia.audit_step(
    p_ov,
    part_manifest={
        "item_one": {"label": "芯一", "role": "cable_core", "expected_solids": 1},
        "item_two": {"label": "芯二", "role": "cable_core", "expected_solids": 1},
    },
)
ov_jacket = ia.audit_step(
    p_ov,
    part_manifest={
        "item_one": {"label": "套一", "role": "cable_jacket", "expected_solids": 1},
        "item_two": {"label": "套二", "role": "sleeve", "expected_solids": 1},
    },
)

print(json.dumps({
    "role_checks": role_checks,
    "res_fail": res_fail,
    "res_pass": res_pass,
    "ov_core": ov_core,
    "ov_jacket": ov_jacket,
}, ensure_ascii=False))
"""
    proc = subprocess.run(
        [str(CAD_PYTHON), "-c", script.replace("tmp_path", f"Path(r'''{tmp_path}''')")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, f"CadQuery probe failed: {proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout)

    assert data["role_checks"]["cable_core"] == ["cable_jacket", True]
    assert data["role_checks"]["cable_jacket"] == ["cable_jacket", False]
    assert data["role_checks"]["sleeve"] == ["cable_jacket", False]
    assert data["role_checks"]["insulator"] == ["outer_shell", False]
    assert data["role_checks"]["outer_shell"] == ["outer_shell", False]
    assert data["role_checks"]["metal_shell"] == ["other", False]
    assert data["role_checks"]["pin"] == ["pin", False]
    assert data["role_checks"]["conductor"] == ["conductor", True]

    assert data["res_fail"]["status"] == "fail"
    assert data["res_fail"]["disconnected_pin_parts"] == ["part_alpha"]
    assert data["res_pass"]["status"] == "pass"
    assert data["res_pass"]["pin_conductor_summary"] == {"total_pins": 1, "connected_pins": 1}

    assert data["ov_core"]["status"] == "fail"
    assert len(data["ov_core"]["severe_interference"]) == 1
    assert data["ov_core"]["severe_interference"][0]["wire_pair"] is True

    assert data["ov_jacket"]["status"] == "pass"
    assert data["ov_jacket"]["severe_interference"] == []


