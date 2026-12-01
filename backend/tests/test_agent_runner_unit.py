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


