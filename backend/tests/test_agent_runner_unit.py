import base64
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def _sample_png(width=400, height=300) -> bytes:
    img = Image.new("RGB", (width, height), color=(240, 244, 248))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_detect_and_prepare_image_with_zoom():
    from app.drawing_input import detect_source_kind, prepare_drawing

    png = _sample_png(400, 300)
    assert detect_source_kind(png) == "image"
    assert detect_source_kind(b"%PDF-1.7\n") == "pdf"
    with pytest.raises(ValueError):
        detect_source_kind(b"not-a-drawing")

    doc = prepare_drawing(png, filename="plate.png", source_kind="image")
    assert doc.source_kind == "image"
    assert len(doc.pages) == 1
    assert doc.pages[0]["width"] == 400
    assert doc.pages[0]["height"] == 300

    cropped = doc.zoom_region(page=1, left=0.25, top=0.25, right=0.75, bottom=0.75)
    cropped_img = Image.open(io.BytesIO(cropped))
    assert 190 <= cropped_img.width <= 210
    assert 140 <= cropped_img.height <= 160


def test_agent_runner_zoom_retry_and_succeed():
    from app.agent_runner import run_drawing_agent
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="bracket.png", source_kind="image")

    turns = iter([
        ModelTurn(
            text="先放大左下角尺寸区",
            thinking="查看孔径标注",
            tool_calls=[ToolCall(id="t1", name="zoom_region", arguments={"page": 1, "left": 0.0, "top": 0.5, "right": 0.5, "bottom": 1.0, "label": "孔径区"})],
            stop_reason="tool_use",
            actual_model="deepseek-vl",
            request_id="req-1",
            response_id="res-1",
            usage={"input_tokens": 500, "output_tokens": 80, "cache_read_input_tokens": 0},
            elapsed_ms=420,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "zoom_region", "arguments": {"page": 1, "left": 0.0, "top": 0.5, "right": 0.5, "bottom": 1.0, "label": "孔径区"}}]},
        ),
        ModelTurn(
            text="首次尝试建模",
            thinking="写 CadQuery 脚本",
            tool_calls=[ToolCall(id="t2", name="build_and_verify_cad", arguments={"code": "BROKEN_CODE", "part_number": "BRK-01", "summary": "初版"})],
            stop_reason="tool_use",
            actual_model="deepseek-vl",
            request_id="req-2",
            response_id="res-2",
            usage={"input_tokens": 900, "output_tokens": 300, "cache_read_input_tokens": 200},
            elapsed_ms=650,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "t2", "name": "build_and_verify_cad", "arguments": {"code": "BROKEN_CODE", "part_number": "BRK-01", "summary": "初版"}}]},
        ),
        ModelTurn(
            text="根据报错修正厚度后重跑",
            thinking="修正厚度参数",
            tool_calls=[ToolCall(id="t3", name="build_and_verify_cad", arguments={"code": "GOOD_CODE", "part_number": "BRK-01", "summary": "修正版"})],
            stop_reason="tool_use",
            actual_model="deepseek-vl",
            request_id="req-3",
            response_id="res-3",
            usage={"input_tokens": 1100, "output_tokens": 350, "cache_read_input_tokens": 600},
            elapsed_ms=700,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "t3", "name": "build_and_verify_cad", "arguments": {"code": "GOOD_CODE", "part_number": "BRK-01", "summary": "修正版"}}]},
        ),
    ])

    class FakeClient:
        def create_turn(self, **kwargs):
            return next(turns)

    cad_calls = []

    def fake_cad(code: str):
        cad_calls.append(code)
        if code == "BROKEN_CODE":
            return {"ok": False, "error": "厚度 (mm): expected 6 +/- 0.01, got 8", "stderr": "ValueError", "elapsed_ms": 120}
        step = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
        html = b"<!doctype html><html><body>3D</body></html>"
        return {
            "ok": True,
            "product": "BRK-01",
            "step_filename": "BRK-01.step",
            "html_filename": "BRK-01.html",
            "step_sha256": "a" * 64,
            "html_sha256": "b" * 64,
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {"step": "BRK-01.step", "html": "BRK-01.html", "step_sha256": "a" * 64, "solids": 1,
                           "part_labels": {"Body": "支架"}, "triangles_by_part": {"Body": 120},
                           "checks": [{"label": "厚度 (mm)", "expected": 6, "measured": 6.0, "tolerance": 0.01}],
                           "notes": []},
            "elapsed_ms": 340,
        }

    outcome = run_drawing_agent(
        drawing=doc,
        client=FakeClient(),
        cad_executor=fake_cad,
        max_steps=6,
    )
    assert outcome["status"] == "succeeded"
    assert cad_calls == ["BROKEN_CODE", "GOOD_CODE"]
    assert outcome["part_number"] == "BRK-01"
    assert outcome["job_code"] == "GOOD_CODE"
    assert outcome["usage"]["input_tokens"] == 2500
    assert outcome["usage"]["output_tokens"] == 730
    assert len(outcome["zooms"]) == 1
    assert any(step["kind"] == "cad_failed" for step in outcome["steps"])
    assert any(step["kind"] == "cad_succeeded" for step in outcome["steps"])


def test_agent_runner_requests_user_confirmation():
    from app.agent_runner import run_drawing_agent
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="multi.png", source_kind="image")

    class FakeClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text="图纸包含两个可选型号",
                thinking="需要用户确认具体型号",
                tool_calls=[ToolCall(id="c1", name="request_user_confirmation", arguments={
                    "question": "图纸包含 4 针与 5 针两个型号，请确认需要转化哪一个？",
                    "page": 1,
                    "rect": [0.1, 0.1, 0.9, 0.4],
                    "choices": ["4针版", "5针版"],
                })],
                stop_reason="tool_use",
                actual_model="deepseek-vl",
                request_id="req-c1",
                response_id="res-c1",
                usage={"input_tokens": 400, "output_tokens": 90, "cache_read_input_tokens": 0},
                elapsed_ms=300,
                raw_assistant={"role": "assistant", "content": []},
            )

    outcome = run_drawing_agent(
        drawing=doc,
        client=FakeClient(),
        cad_executor=lambda code: {"ok": False, "error": "should not run"},
        max_steps=4,
    )
    assert outcome["status"] == "needs_confirmation"
    assert "4 针" in outcome["pending_question"]["question"]
    assert outcome["pending_question"]["choices"] == ["4针版", "5针版"]
    assert outcome["pending_question"]["image_key"] in outcome["zooms"]


def test_agent_runner_uses_high_max_tokens_and_recovers_from_max_tokens_truncation():
    from app.agent_runner import run_drawing_agent
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="complex.png", source_kind="image")
    seen_max_tokens = []

    turns = iter([
        ModelTurn(
            text="",
            thinking="very long thinking truncated...",
            tool_calls=[],
            stop_reason="max_tokens",
            actual_model="deepseek-flash",
            request_id="req-trunc",
            response_id="res-trunc",
            usage={"input_tokens": 2000, "output_tokens": 8192, "cache_read_input_tokens": 0},
            elapsed_ms=900,
            raw_assistant={"role": "assistant", "content": [{"type": "thinking", "thinking": "very long thinking truncated..."}]},
        ),
        ModelTurn(
            text="精简思考并直接提交建模脚本",
            thinking="concise",
            tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "GOOD_CODE", "part_number": "CPLX-01"})],
            stop_reason="tool_use",
            actual_model="deepseek-flash",
            request_id="req-ok",
            response_id="res-ok",
            usage={"input_tokens": 2200, "output_tokens": 600, "cache_read_input_tokens": 1500},
            elapsed_ms=500,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "b1", "name": "build_and_verify_cad", "arguments": {"code": "GOOD_CODE", "part_number": "CPLX-01"}}]},
        ),
    ])

    class FakeClient:
        def create_turn(self, **kwargs):
            seen_max_tokens.append(kwargs.get("max_tokens"))
            return next(turns)

    def fake_cad(code: str):
        step = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
        html = b"<!doctype html><html><body>3D</body></html>"
        return {
            "ok": True,
            "product": "CPLX-01",
            "step_filename": "CPLX-01.step",
            "html_filename": "CPLX-01.html",
            "step_sha256": "c" * 64,
            "html_sha256": "d" * 64,
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {"step": "CPLX-01.step", "html": "CPLX-01.html", "step_sha256": "c" * 64, "solids": 1,
                           "part_labels": {"Body": "本体"}, "triangles_by_part": {"Body": 80},
                           "checks": [{"label": "长度 (mm)", "expected": 10, "measured": 10.0, "tolerance": 0.01}],
                           "notes": []},
            "elapsed_ms": 100,
        }

    outcome = run_drawing_agent(drawing=doc, client=FakeClient(), cad_executor=fake_cad, max_steps=6)
    assert seen_max_tokens[0] >= 32768
    assert outcome["status"] == "succeeded"
    assert any(s["kind"] == "truncated_retry" for s in outcome["steps"])


def test_agent_runner_caps_excessive_zoom_calls():
    from app.agent_runner import MAX_ZOOMS, run_drawing_agent
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="zoomy.png", source_kind="image")
    seen_messages = []

    def zoom_turn(i):
        calls = [ToolCall(id=f"z{i}a", name="zoom_region", arguments={"page": 1, "left": 0.0, "top": 0.0, "right": 0.5, "bottom": 0.5, "label": f"z{i}a"}),
                 ToolCall(id=f"z{i}b", name="zoom_region", arguments={"page": 1, "left": 0.5, "top": 0.0, "right": 1.0, "bottom": 0.5, "label": f"z{i}b"})]
        return ModelTurn(
            text="", thinking="", tool_calls=calls, stop_reason="tool_use",
            actual_model="deepseek-flash", request_id=f"r{i}", response_id=f"r{i}",
            usage={"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0}, elapsed_ms=100,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": c.id, "name": c.name, "arguments": c.arguments} for c in calls]},
        )

    turns = iter([
        zoom_turn(1),
        zoom_turn(2),
        zoom_turn(3),
        ModelTurn(
            text="建模", thinking="", tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "OK", "part_number": "Z1"})],
            stop_reason="tool_use", actual_model="deepseek-flash", request_id="rb", response_id="rb",
            usage={"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0}, elapsed_ms=100,
            raw_assistant={"role": "assistant", "content": []},
        ),
    ])

    class FakeClient:
        def create_turn(self, **kwargs):
            seen_messages.append(kwargs["messages"][-1])
            return next(turns)

    def fake_cad(code):
        step, html = b"ISO-10303-21;\n", b"<html></html>"
        return {
            "ok": True, "product": "Z1", "step_filename": "Z1.step", "html_filename": "Z1.html",
            "step_sha256": "1" * 64, "html_sha256": "2" * 64,
            "step_b64": base64.b64encode(step).decode(), "html_b64": base64.b64encode(html).decode(),
            "validation": {"step": "Z1.step", "html": "Z1.html", "step_sha256": "1" * 64, "solids": 1,
                           "part_labels": {"P": "P"}, "triangles_by_part": {"P": 10},
                           "checks": [{"label": "L", "expected": 1, "measured": 1.0, "tolerance": 0.1}], "notes": []},
            "elapsed_ms": 50,
        }

    outcome = run_drawing_agent(drawing=doc, client=FakeClient(), cad_executor=fake_cad, max_steps=6)
    assert outcome["status"] == "succeeded"
    assert len(outcome["zooms"]) == MAX_ZOOMS


def test_system_prompt_enforces_full_length_harness_and_omit_button():
    from app.agent_runner import SYSTEM_PROMPT

    assert "HARNESS" in SYSTEM_PROMPT
    assert "省略" in SYSTEM_PROMPT
    assert "真实全长" in SYSTEM_PROMPT
    assert "break_style" in SYSTEM_PROMPT
    assert "continuous" in SYSTEM_PROMPT
    assert "broken" in SYSTEM_PROMPT
    assert "80–200 mm" not in SYSTEM_PROMPT
    assert "缩短中间纯直线缆" not in SYSTEM_PROMPT


def test_system_prompt_requires_internal_wiring_completion():
    from app.agent_runner import SYSTEM_PROMPT

    assert "图纸未示的内部结构按行业常识补全" in SYSTEM_PROMPT
    assert "内部自查" in SYSTEM_PROMPT
    assert "导电连通门禁" in SYSTEM_PROMPT
    assert "图纸未示，按常识补全" in SYSTEM_PROMPT
    assert "plug_wires" in SYSTEM_PROMPT
    assert "从接头出线根部一直贯通延伸到线缆末端全长" not in SYSTEM_PROMPT


def test_system_prompt_requires_part_manifest_and_snake_case_ids():
    from app.agent_runner import SYSTEM_PROMPT

    assert "PART_MANIFEST" in SYSTEM_PROMPT
    assert "expected_solids" in SYSTEM_PROMPT
    assert "小写蛇形" in SYSTEM_PROMPT
    for std_id in ("housing", "plug_body", "coupling_nut", "pins", "conductors", "cable_jacket", "flange_plate"):
        assert std_id in SYSTEM_PROMPT
    assert "PlugWires" not in SYSTEM_PROMPT
    assert '"Plate"' not in SYSTEM_PROMPT


def test_acceptance_report_lists_internal_audit_and_warnings():
    from app.agent_runner import render_acceptance_report

    def report(validation):
        return render_acceptance_report(
            part_number="P",
            title="T",
            filename="f.pdf",
            source_sha256="0" * 64,
            model_name="m",
            validation=validation,
            step_sha256="1" * 64,
            html_sha256="2" * 64,
            job_sha256="3" * 64,
            usage={},
        ).decode("utf-8")

    ok_text = report(
        {
            "internal_audit": {
                "status": "pass",
                "floating_solids": [],
                "disconnected_pin_parts": [],
                "pin_conductor_summary": {"total_pins": 3, "connected_pins": 2},
                "severe_interference": [],
                "interference_warnings": [
                    {"a": "Jacket#1", "b": "P1Leads#1", "volume_mm3": 0.3123, "ratio": 0.197}
                ],
                "skipped_pairs": 0,
                "contact_budget_exceeded": False,
                "elapsed_ms": 120,
            }
        }
    )
    assert "几何内部自查：通过（无实体级悬空、无严重穿插；耗时 120 ms）" in ok_text
    assert "导电连通校验：通过（已确认 2/3 个插脚实体接到导体）" in ok_text
    assert "几何重叠预警（未阻断）" in ok_text
    assert "Jacket#1" in ok_text

    partial_text = report(
        {
            "internal_audit": {
                "status": "pass",
                "floating_solids": [],
                "disconnected_pin_parts": [],
                "pin_conductor_summary": {"total_pins": 0, "connected_pins": 0},
                "severe_interference": [],
                "interference_warnings": [],
                "skipped_pairs": 4,
                "contact_budget_exceeded": True,
                "elapsed_ms": 5100,
            }
        }
    )
    assert "跳过 4 对" in partial_text
    assert "接触图达到时间预算上限" in partial_text
    assert "导电连通校验" not in partial_text

    empty_text = report({})
    assert "几何内部自查" not in empty_text
    assert "导电连通校验" not in empty_text


def test_acceptance_report_renders_part_manifest_roles_and_legacy_fallback():
    from app.agent_runner import render_acceptance_report

    def report(validation):
        return render_acceptance_report(
            part_number="P",
            title="T",
            filename="f.pdf",
            source_sha256="0" * 64,
            model_name="m",
            validation=validation,
            step_sha256="1" * 64,
            html_sha256="2" * 64,
            job_sha256="3" * 64,
            usage={},
        ).decode("utf-8")

    with_manifest = report(
        {
            "part_labels": {"housing": "塑胶本体", "pins": "镀金插针组 (4针)"},
            "part_manifest": {
                "housing": {"label": "塑胶本体", "role": "outer_shell", "expected_solids": 1},
                "pins": {"label": "镀金插针组 (4针)", "role": "pin", "expected_solids": 4},
            },
            "triangles_by_part": {"housing": 120, "pins": 48},
        }
    )
    assert "部件角色" in with_manifest and "实体数" in with_manifest
    assert "| `housing` | 塑胶本体 | `outer_shell` | 1 | 120 |" in with_manifest
    assert "| `pins` | 镀金插针组 (4针) | `pin` | 4 | 48 |" in with_manifest

    legacy = report(
        {
            "part_labels": {"Housing": "胶壳"},
            "triangles_by_part": {"Housing": 64},
        }
    )
    assert "| STEP 部件名 | 显示名称 | 显示三角面数 |" in legacy
    assert "| `Housing` | 胶壳 | 64 |" in legacy


def test_acceptance_report_3c_sections_and_honest_unreviewed_label():
    from app.agent_runner import render_acceptance_report

    rep_unrev = render_acceptance_report(
        part_number="P-3C",
        title="接插件",
        filename="p.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation={
            "solids": 1,
            "part_labels": {"housing": "壳体"},
            "triangles_by_part": {"housing": 10},
            "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1, "origin": "model_extra"}],
            "independent_verification": {
                "schema": "independent-verify-v1",
                "mode": "shadow",
                "reading_version": 1,
                "disclaimer": "覆盖率基于已识别标注清单，不代表原图全部标注均已检出。",
                "counts": {"total": 2, "verified_pass": 1, "verified_fail": 0, "manual_required": 1, "unmatched": 0, "not_applicable": 0},
                "auto_checked_rate": 0.5,
                "auto_pass_rate": 1.0,
                "items": [
                    {"id": "D1", "desc": "总长", "source": "drawing", "page": 1, "bbox_confidence": "vector_calibrated", "of": "housing", "expected": 10.0, "measured": 10.0, "status": "verified_pass"}
                ],
            },
        },
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
        reading_spec={
            "version": 1,
            "revision_reason": "initial_read",
            "part_number": {"value": "P-3C", "source": "drawing"},
            "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 0, "total": 1},
            "parts": [{"source": "drawing"}],
            "dimensions": [{"source": "drawing"}],
        },
        review_diff=None,
    ).decode("utf-8")
    assert "读图 v1" in rep_unrev
    assert "未执行二次盲读" in rep_unrev
    assert "双读一致" not in rep_unrev
    assert "平台独立 STEP 校验" in rep_unrev
    assert "model_extra" in rep_unrev


def test_prompt_part_id_vocabulary_shared_and_single_solid_extent_schema():
    from app.agent_runner import (
        READING_SYSTEM_PROMPT,
        STANDARD_PART_ID_VOCABULARY,
        SUBMIT_READING_SPEC_TOOL,
        SYSTEM_PROMPT,
    )

    assert STANDARD_PART_ID_VOCABULARY.strip()
    assert STANDARD_PART_ID_VOCABULARY in SYSTEM_PROMPT
    assert STANDARD_PART_ID_VOCABULARY in READING_SYSTEM_PROMPT
    measure_enum = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["dimensions"]["items"]["properties"]["measure"]["enum"]
    assert "single_solid_extent" in measure_enum
    assert "single_solid_extent" in READING_SYSTEM_PROMPT
    assert "manual" in READING_SYSTEM_PROMPT


def test_reading_prompt_auto_selects_variant_and_no_multi_spec_question():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL

    assert "主视图所绘规格" in READING_SYSTEM_PROMPT
    assert "规格表首个" in READING_SYSTEM_PROMPT
    assert "多规格无法裁决" not in READING_SYSTEM_PROMPT
    assert "variant_selection" in READING_SYSTEM_PROMPT
    vs_schema = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"].get("variant_selection")
    assert isinstance(vs_schema, dict)
    assert set(vs_schema["properties"].keys()) == {"mode", "selected", "candidates", "basis"}
    assert vs_schema["properties"]["mode"]["enum"] == ["auto", "user_hint"]


def test_modeling_prompt_no_multi_model_confirmation_trigger():
    from app.agent_runner import SYSTEM_PROMPT

    assert "多型号冲突" not in SYSTEM_PROMPT
    assert "致命缺失尺寸" in SYSTEM_PROMPT


def test_confirmation_tool_removed_when_budget_used():
    from app.agent_runner import run_drawing_agent, run_modeling_phase, run_reading_phase
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="budget.png", source_kind="image")
    expected_line = "本任务已完成一次人工确认，不得再向用户提问；仍不确定之处请按最合理的工程值试建，并在 NOTES 中逐条写明「未经确认的试建假设：…」。"

    def _intro_text(messages):
        first = messages[0]["content"]
        if isinstance(first, str):
            return first
        return "\n".join(str(b.get("text") or "") for b in first if isinstance(b, dict) and b.get("type") == "text")

    def _fake_cad(code, **kwargs):
        step, html = b"ISO-10303-21;\n", b"<html></html>"
        return {
            "ok": True,
            "product": "B1",
            "step_filename": "B1.step",
            "html_filename": "B1.html",
            "step_sha256": "1" * 64,
            "html_sha256": "2" * 64,
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {
                "step": "B1.step",
                "html": "B1.html",
                "step_sha256": "1" * 64,
                "solids": 1,
                "part_labels": {"housing": "壳体"},
                "triangles_by_part": {"housing": 10},
                "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
                "notes": [],
            },
            "elapsed_ms": 20,
        }

    # 1. Reading phase
    read_calls = []

    class _ReadClient:
        def create_turn(self, **kwargs):
            read_calls.append(kwargs)
            return ModelTurn(
                text="spec",
                thinking="",
                tool_calls=[
                    ToolCall(
                        id="rs1",
                        name="submit_reading_spec",
                        arguments={
                            "part_number": {"value": "B1", "source": "drawing", "page": 1},
                            "title": "测试件",
                            "unit": "mm",
                            "parts": [{"part_id": "housing", "label": "壳体", "role": "outer_shell", "expected_solids": 1}],
                            "dimensions": [{"id": "D1", "desc": "长", "value": 10, "tol": 0.1, "measure": "extent", "rank": "max", "of": "housing"}],
                        },
                    )
                ],
                stop_reason="tool_use",
                actual_model="gpt-6.2-astra",
                request_id="r1",
                response_id="r1",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": []},
            )

    res_read = run_reading_phase(drawing=doc, client=_ReadClient(), allow_confirmation=False)
    assert res_read["status"] == "succeeded"
    assert "request_user_confirmation" not in [t["name"] for t in read_calls[0]["tools"]]
    assert expected_line in _intro_text(read_calls[0]["messages"])

    # 2. Modeling phase
    mod_calls = []

    class _ModClient:
        def create_turn(self, **kwargs):
            mod_calls.append(kwargs)
            return ModelTurn(
                text="build",
                thinking="",
                tool_calls=[ToolCall(id="m1", name="build_and_verify_cad", arguments={"code": "OK", "part_number": "B1"})],
                stop_reason="tool_use",
                actual_model="gpt-6.2-astra",
                request_id="m1",
                response_id="m1",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": []},
            )

    res_mod = run_modeling_phase(
        drawing=doc,
        reading_spec=res_read["reading_spec"],
        client=_ModClient(),
        cad_executor=_fake_cad,
        allow_confirmation=False,
    )
    assert res_mod["status"] == "succeeded"
    assert "request_user_confirmation" not in [t["name"] for t in mod_calls[0]["tools"]]
    assert expected_line in _intro_text(mod_calls[0]["messages"])

    # 3. Legacy drawing agent
    leg_calls = []

    class _LegClient:
        def create_turn(self, **kwargs):
            leg_calls.append(kwargs)
            return ModelTurn(
                text="build",
                thinking="",
                tool_calls=[ToolCall(id="l1", name="build_and_verify_cad", arguments={"code": "OK", "part_number": "B1"})],
                stop_reason="tool_use",
                actual_model="gpt-6.2-astra",
                request_id="l1",
                response_id="l1",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": []},
            )

    res_leg = run_drawing_agent(drawing=doc, client=_LegClient(), cad_executor=_fake_cad, allow_confirmation=False)
    assert res_leg["status"] == "succeeded"
    assert "request_user_confirmation" not in [t["name"] for t in leg_calls[0]["tools"]]
    assert expected_line in _intro_text(leg_calls[0]["messages"])


def test_hallucinated_confirmation_call_does_not_suspend():
    from app.agent_runner import run_modeling_phase, run_reading_phase
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import prepare_drawing

    doc = prepare_drawing(_sample_png(300, 200), filename="halluc.png", source_kind="image")

    # 1. Reading phase hallucination
    read_seen = []
    read_turns = iter([
        ModelTurn(
            text="想再问一次",
            thinking="",
            tool_calls=[ToolCall(id="hc1", name="request_user_confirmation", arguments={"question": "再问？", "choices": ["A", "B"]})],
            stop_reason="tool_use",
            actual_model="gpt-6.2-astra",
            request_id="hr1",
            response_id="hr1",
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
            elapsed_ms=10,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "hc1", "name": "request_user_confirmation", "arguments": {"question": "再问？"}}]},
        ),
        ModelTurn(
            text="直接提交",
            thinking="",
            tool_calls=[
                ToolCall(
                    id="hrs2",
                    name="submit_reading_spec",
                    arguments={
                        "part_number": {"value": "H1", "source": "drawing", "page": 1},
                        "title": "测试件",
                        "unit": "mm",
                        "parts": [{"part_id": "housing", "label": "壳体", "role": "outer_shell", "expected_solids": 1}],
                        "dimensions": [{"id": "D1", "desc": "长", "value": 10, "tol": 0.1, "measure": "extent", "rank": "max", "of": "housing"}],
                    },
                )
            ],
            stop_reason="tool_use",
            actual_model="gpt-6.2-astra",
            request_id="hr2",
            response_id="hr2",
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
            elapsed_ms=10,
            raw_assistant={"role": "assistant", "content": []},
        ),
    ])

    class _ReadHallucClient:
        def create_turn(self, **kwargs):
            read_seen.append(list(kwargs["messages"]))
            return next(read_turns)

    res_read = run_reading_phase(drawing=doc, client=_ReadHallucClient(), allow_confirmation=False)
    assert res_read["status"] == "succeeded"
    assert len(read_seen) == 2
    last_tool_res = read_seen[1][-1]["content"][0]
    assert last_tool_res["is_error"] is True
    assert "本任务确认次数已用完" in last_tool_res["content"]
    assert "submit_reading_spec" in last_tool_res["content"]

    # 2. Modeling phase hallucination
    mod_seen = []
    mod_turns = iter([
        ModelTurn(
            text="建模还想问",
            thinking="",
            tool_calls=[ToolCall(id="hm1", name="request_user_confirmation", arguments={"question": "还想问？", "choices": ["A", "B"]})],
            stop_reason="tool_use",
            actual_model="gpt-6.2-astra",
            request_id="hm1",
            response_id="hm1",
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
            elapsed_ms=10,
            raw_assistant={"role": "assistant", "content": [{"type": "tool_use", "id": "hm1", "name": "request_user_confirmation", "arguments": {"question": "还想问？"}}]},
        ),
        ModelTurn(
            text="试建提交",
            thinking="",
            tool_calls=[ToolCall(id="hb2", name="build_and_verify_cad", arguments={"code": "OK", "part_number": "H1"})],
            stop_reason="tool_use",
            actual_model="gpt-6.2-astra",
            request_id="hm2",
            response_id="hm2",
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
            elapsed_ms=10,
            raw_assistant={"role": "assistant", "content": []},
        ),
    ])

    class _ModHallucClient:
        def create_turn(self, **kwargs):
            mod_seen.append(list(kwargs["messages"]))
            return next(mod_turns)

    def _fake_cad(code, **kwargs):
        step, html = b"ISO-10303-21;\n", b"<html></html>"
        return {
            "ok": True,
            "product": "H1",
            "step_filename": "H1.step",
            "html_filename": "H1.html",
            "step_sha256": "1" * 64,
            "html_sha256": "2" * 64,
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {
                "step": "H1.step",
                "html": "H1.html",
                "step_sha256": "1" * 64,
                "solids": 1,
                "part_labels": {"housing": "壳体"},
                "triangles_by_part": {"housing": 10},
                "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
                "notes": [],
            },
            "elapsed_ms": 20,
        }

    res_mod = run_modeling_phase(
        drawing=doc,
        reading_spec=res_read["reading_spec"],
        client=_ModHallucClient(),
        cad_executor=_fake_cad,
        allow_confirmation=False,
    )
    assert res_mod["status"] == "succeeded"
    assert len(mod_seen) == 2
    mod_tool_res = mod_seen[1][-1]["content"][0]
    assert mod_tool_res["is_error"] is True
    assert "本任务确认次数已用完" in mod_tool_res["content"]
    assert "build_and_verify_cad" in mod_tool_res["content"]


def test_confirmation_choices_required_in_schema():
    from app.agent_runner import READING_SYSTEM_PROMPT, SYSTEM_PROMPT, TOOLS

    confirm_tool = next(t for t in TOOLS if t["name"] == "request_user_confirmation")
    schema = confirm_tool["input_schema"]
    assert "choices" in schema["required"]
    assert schema["properties"]["choices"]["minItems"] == 2
    assert "可直接采用的完整答复" in schema["properties"]["choices"]["description"]
    assert "choices" in READING_SYSTEM_PROMPT
    assert "choices" in SYSTEM_PROMPT


def test_acceptance_report_auto_variant_and_unconfirmed_conflicts():
    from app.agent_runner import render_acceptance_report

    base_val = {
        "solids": 1,
        "part_labels": {"housing": "壳体"},
        "triangles_by_part": {"housing": 10},
        "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
        "notes": [],
    }

    # 1. Auto variant + unconfirmed review conflict + user_specified PN + confirmation_history
    rep = render_acceptance_report(
        part_number="B200528F0-23211A101",
        title="双排母座",
        filename="b200528f0.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation=base_val,
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
        reading_spec={
            "version": 1,
            "revision_reason": "initial_read",
            "part_number": {"value": "B200528F0-23211A101", "source": "inferred"},
            "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 0, "total": 1},
            "parts": [{"part_id": "housing", "source": "drawing"}],
            "dimensions": [{"id": "D1", "desc": "总长", "source": "drawing"}],
            "variant_selection": {
                "mode": "auto",
                "selected": "B200528F0-23211A101",
                "candidates": ["B200528F0-23211A101", "B200528F0-21611A101"],
                "basis": "主视图绘制双排 32 针",
            },
            "confirmation_history": [
                {"round": 1, "question": "缺本体高度，请确认？", "answer": "本体高 2.8mm"}
            ],
        },
        review_diff={
            "status": "disputed",
            "reviewer_model": "deepseek-flash",
            "reviewer_family": "deepseek",
            "part_number_diff": {
                "modeling_value": "B200528F0-23211A101",
                "reviewer_value": "B200528F0-2XX1XXX01",
                "status": "user_specified",
            },
            "item_diffs": [
                {"id": "D1", "desc": "总长", "modeling_value": 32.0, "reviewer_value": 34.0, "status": "disputed"}
            ],
            "conflicts": [
                {"id": "D1", "desc": "总长", "modeling_value": 32.0, "reviewer_value": 34.0, "note": "读数差异"}
            ],
        },
    ).decode("utf-8")
    assert "系列图自动选型" in rep
    assert "B200528F0-23211A101" in rep
    assert "主视图绘制双排 32 针" in rep
    assert "B200528F0-21611A101" in rep
    assert "改选型号重跑" in rep
    assert "用户指定型号（未参与双读判定）" in rep
    assert "以下 1 项双读分歧未经人工确认，按建模读数执行" in rep
    assert "D1" in rep
    assert "缺本体高度，请确认？" in rep and "本体高 2.8mm" in rep

    # 2. When conflict IS user_confirmed, do NOT claim unconfirmed
    rep_confirmed = render_acceptance_report(
        part_number="P-OK",
        title="测试件",
        filename="ok.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation=base_val,
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
        reading_spec={
            "version": 2,
            "revision_reason": "user_confirmed",
            "part_number": {"value": "P-OK", "source": "drawing"},
            "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 0, "total": 1},
            "parts": [{"part_id": "housing", "source": "drawing"}],
            "dimensions": [{"id": "D1", "desc": "总长", "source": "user_confirmed"}],
        },
        review_diff={
            "status": "disputed",
            "reviewer_model": "deepseek-flash",
            "reviewer_family": "deepseek",
            "item_diffs": [
                {"id": "D1", "desc": "总长", "modeling_value": 32.0, "reviewer_value": 34.0, "status": "disputed"}
            ],
            "conflicts": [
                {"id": "D1", "desc": "总长", "modeling_value": 32.0, "reviewer_value": 34.0}
            ],
        },
    ).decode("utf-8")
    assert "未经人工确认" not in rep_confirmed

    # 3. Negative regression: no reviewer still shows 未执行二次盲读
    rep_no_rev = render_acceptance_report(
        part_number="P-NOREV",
        title="无评审件",
        filename="norev.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation=base_val,
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
        reading_spec={
            "version": 1,
            "revision_reason": "initial_read",
            "part_number": {"value": "P-NOREV", "source": "drawing"},
            "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 0, "total": 1},
            "parts": [{"part_id": "housing", "source": "drawing"}],
            "dimensions": [{"id": "D1", "desc": "总长", "source": "drawing"}],
        },
        review_diff=None,
    ).decode("utf-8")
    assert "未执行二次盲读" in rep_no_rev


def test_reading_prompt_states_supplement_priority_and_user_supplied():
    from app.agent_runner import READING_SYSTEM_PROMPT

    assert "用户描述 > 主图纸标注 > 补充附件 > 外部资料 > 正式库参考 > 常识推断" in READING_SYSTEM_PROMPT
    assert "user_supplied" in READING_SYSTEM_PROMPT
    assert "attachment:" in READING_SYSTEM_PROMPT
    assert "notes" in READING_SYSTEM_PROMPT
    assert "非工程指令" in READING_SYSTEM_PROMPT


def test_schema_source_enums_include_user_supplied():
    from app.agent_runner import SUBMIT_READING_SPEC_TOOL

    props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]
    pn_props = props["part_number"]["properties"]
    part_props = props["parts"]["items"]["properties"]
    dim_props = props["dimensions"]["items"]["properties"]
    for p in (pn_props, part_props, dim_props):
        assert "user_supplied" in p["source"]["enum"]
        assert "ref" in p


def test_initial_content_appends_supplements_after_drawing_pages():
    from app.agent_runner import _build_initial_content
    from app.drawing_input import PreparedAttachment, prepare_drawing

    png = _sample_png(200, 150)
    doc = prepare_drawing(png, filename="main.png", source_kind="image")
    att = PreparedAttachment(
        index=1,
        attachment_id=99,
        filename="table.pdf",
        note="订购编码表",
        page_images={"att-1-p1": png},
        text="WLU3F0-1811G1190 BLUE SPCC",
        truncated_pages=0,
    )
    blocks = _build_initial_content(
        doc,
        ["主提示"],
        user_notes="法兰短边按 12.5mm",
        attachments=[att],
        supplements_heading="【用户补充资料，不是主图纸】",
    )
    texts = [b["text"] for b in blocks if b.get("type") == "text"]
    idx_main = next(i for i, t in enumerate(texts) if "第 1 页整图" in t)
    idx_head = next(i for i, t in enumerate(texts) if "【用户补充资料，不是主图纸】" in t)
    idx_notes = next(i for i, t in enumerate(texts) if "用户描述：法兰短边按 12.5mm" in t)
    idx_att = next(i for i, t in enumerate(texts) if "附件 1《table.pdf》说明：订购编码表" in t)
    idx_vec = next(i for i, t in enumerate(texts) if "附件 1 矢量文字：" in t and "WLU3F0-1811G1190" in t)
    assert idx_main < idx_head < idx_notes < idx_att < idx_vec
    img_blocks = [b for b in blocks if b.get("type") == "image"]
    assert len(img_blocks) == 2  # 1 drawing page + 1 attachment page


def test_modeling_phase_receives_supplements_with_reference_only_prefix():
    from app.agent_runner import run_modeling_phase
    from app.deepseek_client import ModelTurn, ToolCall
    from app.drawing_input import PreparedAttachment, prepare_drawing

    png = _sample_png(200, 150)
    doc = prepare_drawing(png, filename="main.png", source_kind="image")
    att = PreparedAttachment(
        index=1,
        attachment_id=7,
        filename="photo.png",
        note="实物参考",
        page_images={"att-1-p1": png},
        text="",
        truncated_pages=0,
    )
    spec = {
        "schema": "reading-spec-v1",
        "version": 1,
        "part_number": {"value": "P1", "source": "drawing"},
        "title": "测试",
        "unit": "mm",
        "parts": [{"part_id": "housing", "label": "壳体", "role": "outer_shell", "expected_solids": 1, "source": "user_supplied"}],
        "dimensions": [],
    }
    captured = []

    class _FakeClient:
        def create_turn(self, **kwargs):
            captured.append(kwargs["messages"])
            return ModelTurn(
                text="ok",
                thinking="",
                tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "OK", "part_number": "P1"})],
                stop_reason="tool_use",
                actual_model="gpt-6.2-astra",
                request_id="m1",
                response_id="m1",
                usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
                elapsed_ms=10,
                raw_assistant={"role": "assistant", "content": []},
            )

    def _fake_cad(code, **kwargs):
        return {
            "ok": True,
            "product": "P1",
            "step_filename": "P1.step",
            "html_filename": "P1.html",
            "step_sha256": "1" * 64,
            "html_sha256": "2" * 64,
            "step_b64": base64.b64encode(b"ISO-10303-21;\n").decode(),
            "html_b64": base64.b64encode(b"<html></html>").decode(),
            "validation": {
                "step": "P1.step",
                "html": "P1.html",
                "step_sha256": "1" * 64,
                "solids": 1,
                "part_labels": {"housing": "壳体"},
                "triangles_by_part": {"housing": 10},
                "checks": [],
                "notes": [],
            },
            "elapsed_ms": 10,
        }

    res = run_modeling_phase(
        drawing=doc,
        reading_spec=spec,
        client=_FakeClient(),
        cad_executor=_fake_cad,
        user_notes="外被为黑色 PVC",
        attachments=[att],
    )
    assert res["status"] == "succeeded"
    first_content = captured[0][0]["content"]
    joined = "\n".join(b["text"] for b in first_content if isinstance(b, dict) and b.get("type") == "text")
    assert "【用户补充资料，仅作外观与结构参考，尺寸以冻结读图规格为准】" in joined
    assert "外被为黑色 PVC" in joined
    assert "附件 1《photo.png》说明：实物参考" in joined
    assert "source=drawing/user_confirmed/user_supplied" in joined
    assert sum(1 for b in first_content if isinstance(b, dict) and b.get("type") == "image") == 2


def test_acceptance_report_lists_supplements_and_unreviewed_user_items():
    from app.agent_runner import render_acceptance_report
    from app.drawing_input import PreparedAttachment

    base_val = {
        "solids": 1,
        "part_labels": {"housing": "壳体"},
        "triangles_by_part": {"housing": 10},
        "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
        "notes": [],
    }
    long_note = "安装法兰短边总宽按 12.5 mm 建模（图纸 1.25 为笔误）。" + ("补充说明" * 90)
    att_pdf = PreparedAttachment(
        index=1,
        attachment_id=101,
        filename="spec_table.pdf",
        note="订购编码表",
        page_images={f"att-1-p{i}": b"png" for i in range(1, 5)},
        text="code table",
        truncated_pages=2,
    )
    reading_spec = {
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": "WLDBF0-1561G1208", "source": "drawing"},
        "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 1, "total": 2},
        "parts": [
            {"part_id": "housing", "label": "本体", "expected_solids": 1, "source": "drawing"},
            {"part_id": "flange_bracket", "label": "附加法兰", "expected_solids": 1, "source": "user_supplied", "ref": "attachment:1"},
        ],
        "dimensions": [
            {"id": "D1", "desc": "法兰短边总宽", "value": 12.5, "unit": "mm", "source": "user_supplied", "ref": "notes"},
            {"id": "D2", "desc": "本体长度", "value": 48.0, "unit": "mm", "source": "drawing"},
        ],
    }

    rep = render_acceptance_report(
        part_number="WLDBF0-1561G1208",
        title="连接器",
        filename="sample.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation=base_val,
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
        reading_spec=reading_spec,
        review_diff=None,
        reviewer_model_name=None,
        user_notes=long_note,
        attachments=[att_pdf],
    ).decode("utf-8")

    assert "## 用户补充资料" in rep
    assert "安装法兰短边总宽按 12.5 mm 建模" in rep
    assert len(long_note) > 300 and (long_note[:300] + "…") in rep
    assert "spec_table.pdf" in rep
    assert "订购编码表" in rep
    assert "| 4 | 2 |" in rep
    assert "以下 2 项来自用户资料，未参与盲读" in rep
    assert "flange_bracket" in rep and "attachment:1" in rep
    assert "D1" in rep and "notes" in rep
    # Negative regression: unconfigured reviewer still states 未执行二次盲读
    assert "未执行二次盲读" in rep


def test_reading_prompt_and_schema_support_four_new_measures_and_manual_category():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL

    dim_props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["dimensions"]["items"]["properties"]
    measure_enum = dim_props["measure"]["enum"]
    for m in ("face_offset", "gap", "hole_diameter", "hole_pitch"):
        assert m in measure_enum
        assert m in READING_SYSTEM_PROMPT

    for field in ("of_face", "to_face", "axis", "mode", "count", "direction", "manual_category"):
        assert field in dim_props

    assert {v for v in dim_props["manual_category"]["enum"] if v is not None} == {
        "geometry",
        "wiring",
        "pcb_reference",
        "test",
        "compliance",
        "revision",
        "other",
    }
    assert "manual_category" in READING_SYSTEM_PROMPT


def test_acceptance_report_groups_manual_items_without_changing_counts_or_denominator():
    from app.agent_runner import render_acceptance_report

    iv = {
        "schema": "independent-verify-v1",
        "mode": "gate",
        "new_measures_mode": "shadow",
        "reading_version": 1,
        "disclaimer": "覆盖率基于已识别标注清单。",
        "counts": {
            "total": 8,
            "verified_pass": 2,
            "verified_fail": 1,
            "manual_required": 4,
            "unmatched": 0,
            "not_applicable": 1,
        },
        "auto_checked_rate": 0.375,
        "auto_pass_rate": 0.6667,
        "blocking_failures": 0,
        "items": [
            {"id": "D1", "desc": "总长", "measure": "extent", "source": "drawing", "page": 1, "bbox_confidence": "vector_calibrated", "of": "*", "expected": 100.0, "measured": 100.0, "status": "verified_pass"},
            {"id": "D2", "desc": "端面距", "measure": "face_offset", "source": "drawing", "page": 1, "bbox_confidence": "vector_calibrated", "of": "p1", "expected": 45.0, "measured": 45.0, "status": "verified_pass", "shadow": True},
            {"id": "D3", "desc": "孔径", "measure": "hole_diameter", "source": "drawing", "page": 1, "bbox_confidence": "vector_calibrated", "of": "plate", "expected": 6.0, "measured": 7.0, "status": "verified_fail", "shadow": True},
            {"id": "D4", "desc": "针尖至安装面", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": "pins", "expected": 3.5, "measured": None, "status": "manual_required", "manual_category": "geometry", "reason": "局部几何细节"},
            {"id": "N1", "desc": "1→1 2→2 线序", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "wiring", "reason": "核对线序"},
            {"id": "N2", "desc": "中性盐雾12H", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "test", "reason": "试验报告"},
            {"id": "N3", "desc": "符合RoHS2.0", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "compliance", "reason": "环保文件"},
            {"id": "D5", "desc": "电性能说明", "measure": "not_applicable", "source": "drawing", "page": 1, "bbox_confidence": "not_applicable", "of": None, "expected": None, "measured": None, "status": "not_applicable", "reason": "非几何项"},
        ],
    }

    rep = render_acceptance_report(
        part_number="GRP-01",
        title="分组报告测试",
        filename="grp.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation={
            "solids": 2,
            "part_labels": {"p1": "壳体"},
            "triangles_by_part": {"p1": 10},
            "checks": [{"label": "L", "expected": 100, "measured": 100.0, "tolerance": 0.1}],
            "independent_verification": iv,
        },
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
    ).decode("utf-8")

    # Counts and denominator are strictly unchanged
    assert "自动可测覆盖率：37.5% | 自动项通过率：66.7%" in rep
    assert "通过 2 / 未通过 1 / 人工确认 4 / 未匹配零件 0 / 不适用 1" in rep
    # Grouped manual subsections appear
    assert "### 人工核对项分组（共 4 项，均保持 `manual_required`，不计入自动通过率分母）" in rep
    assert "几何疑点（1 项）" in rep
    assert "接线与针位（1 项）" in rep
    assert "非 3D 几何范畴（2 项" in rep
    assert "N2" in rep and "N3" in rep and "D4" in rep and "N1" in rep


def test_acceptance_report_pcb_reference_group_keeps_counts_and_denominator_unchanged():
    from app.agent_runner import render_acceptance_report

    iv = {
        "schema": "independent-verify-v1",
        "mode": "gate",
        "new_measures_mode": "shadow",
        "reading_version": 1,
        "disclaimer": "覆盖率基于已识别标注清单。",
        "counts": {
            "total": 5,
            "verified_pass": 1,
            "verified_fail": 0,
            "manual_required": 4,
            "unmatched": 0,
            "not_applicable": 0,
        },
        "auto_checked_rate": 0.2,
        "auto_pass_rate": 1.0,
        "blocking_failures": 0,
        "items": [
            {"id": "D1", "desc": "总长", "measure": "extent", "source": "drawing", "page": 1, "bbox_confidence": "vector_calibrated", "of": "*", "expected": 20.0, "measured": 20.0, "status": "verified_pass"},
            {"id": "D2", "desc": "针尖至安装面", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": "pins", "expected": 3.5, "measured": None, "status": "manual_required", "manual_category": "geometry", "reason": "局部几何细节"},
            {"id": "P1", "desc": "推荐 PCB 布局：孔径 / 节距 / 焊盘宽见图", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "pcb_reference", "reason": "非模型实体参考"},
            {"id": "N1", "desc": "1→1 线序", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "wiring", "reason": "核对线序"},
            {"id": "N2", "desc": "符合RoHS2.0", "measure": "manual", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision", "of": None, "expected": None, "measured": None, "status": "manual_required", "manual_category": "compliance", "reason": "环保文件"},
        ],
    }

    rep = render_acceptance_report(
        part_number="PCB-01",
        title="PCB分组测试",
        filename="pcb.pdf",
        source_sha256="0" * 64,
        model_name="gpt-6.2-astra",
        validation={
            "solids": 2,
            "part_labels": {"pins": "引脚"},
            "triangles_by_part": {"pins": 10},
            "checks": [],
            "independent_verification": iv,
        },
        step_sha256="1" * 64,
        html_sha256="2" * 64,
        job_sha256="3" * 64,
        usage={},
    ).decode("utf-8")

    # Counts and denominator remain strictly unchanged
    assert "自动可测覆盖率：20.0% | 自动项通过率：100.0%" in rep
    assert "通过 1 / 未通过 0 / 人工确认 4 / 未匹配零件 0 / 不适用 0" in rep
    assert "### 人工核对项分组（共 4 项，均保持 `manual_required`，不计入自动通过率分母）" in rep
    assert "推荐 PCB 布局 / 焊盘（非模型实体）（1 项）" in rep
    assert "P1" in rep and "D2" in rep and "N1" in rep and "N2" in rep


def test_reading_prompt_and_schema_support_hole_to_face_and_solid_span():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL

    dim_props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["dimensions"]["items"]["properties"]
    measure_enum = dim_props["measure"]["enum"]
    assert "hole_to_face" in measure_enum
    assert "solid_span" in measure_enum
    assert "select" in dim_props
    assert {v for v in dim_props["select"]["enum"] if v is not None} == {"nearest", "farthest", "all"}
    assert "+x" in dim_props["axis"]["enum"] and "+x" in dim_props["direction"]["enum"]
    assert "hole_to_face" in READING_SYSTEM_PROMPT
    assert "solid_span" in READING_SYSTEM_PROMPT


def test_new_measures_prompt_and_schema_positive_negative_examples_and_pcb_guidance():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL

    # 1. Prompt includes positive + negative examples for gap, solid_span, face_offset, hole_to_face
    for term in ("gap", "solid_span", "face_offset", "hole_to_face"):
        assert term in READING_SYSTEM_PROMPT
    assert READING_SYSTEM_PROMPT.count("正例") >= 4
    assert READING_SYSTEM_PROMPT.count("反例") >= 4
    # Distinctions vs extent and pitch
    assert "与 `extent`" in READING_SYSTEM_PROMPT or "与 extent" in READING_SYSTEM_PROMPT
    assert "与 `pitch`" in READING_SYSTEM_PROMPT or "与 pitch" in READING_SYSTEM_PROMPT
    # Non-modeled PCB / pad reference dimensions -> manual + manual_category=pcb_reference + merge guidance
    assert "焊盘" in READING_SYSTEM_PROMPT
    assert "PCB" in READING_SYSTEM_PROMPT
    assert 'manual_category="pcb_reference"' in READING_SYSTEM_PROMPT or "manual_category=pcb_reference" in READING_SYSTEM_PROMPT
    assert "合并成一条" in READING_SYSTEM_PROMPT
    # Generic examples only: must NOT leak concrete eval drawing numbers or part numbers
    for leaked in ("15.84", "4.8", "WL-B21", "0119-0595", "B200528F0", "FLG-8050", "PSB-10"):
        assert leaked not in READING_SYSTEM_PROMPT, f"Found eval-specific token {leaked!r} in READING_SYSTEM_PROMPT"

    # 2. Schema carries descriptive guidance on measure and preserves all original fields
    dim_props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["dimensions"]["items"]["properties"]
    measure_desc = dim_props["measure"].get("description") or ""
    for term in ("gap", "solid_span", "face_offset", "hole_to_face", "manual"):
        assert term in measure_desc
    assert "正例" in measure_desc and "反例" in measure_desc
    assert "PCB" in measure_desc or "焊盘" in measure_desc

    expected_measures = {
        "extent", "single_solid_extent", "count", "pitch", "exists", "touch",
        "face_offset", "gap", "hole_diameter", "hole_pitch", "hole_to_face", "solid_span",
        "manual", "not_applicable",
    }
    assert set(dim_props["measure"]["enum"]) == expected_measures
    for orig_field in (
        "id", "desc", "value", "tol", "unit", "measure", "rank", "of", "of_face",
        "to", "to_face", "axis", "mode", "direction", "select", "count",
        "source", "ref", "page", "bbox", "segment_ids", "derived_from", "critical", "reason", "manual_category",
    ):
        assert orig_field in dim_props


def test_reading_prompt_and_schema_exclude_asymmetric_local_subset_from_hole_pitch():
    from app.agent_runner import READING_SYSTEM_PROMPT, SUBMIT_READING_SPEC_TOOL

    dim_props = SUBMIT_READING_SPEC_TOOL["input_schema"]["properties"]["dimensions"]["items"]["properties"]
    measure_desc = dim_props["measure"].get("description") or ""
    assert "错排" in READING_SYSTEM_PROMPT
    assert "非对称" in READING_SYSTEM_PROMPT and "局部" in READING_SYSTEM_PROMPT
    assert "错排" in measure_desc and "非对称" in measure_desc














