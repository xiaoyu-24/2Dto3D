import base64
import io
import json
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import password_hash
from app.db import engine, one
from app.deepseek_client import ModelTurn, ToolCall
from app.dynamic_work import run_dynamic_stage
from app.main import app
from app.queue import claim


def _make_png() -> bytes:
    img = Image.new("RGB", (320, 240), color=(235, 240, 245))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_user_with_role(project_id: int, role: str, *, view_scope: str = "all"):
    suffix = uuid.uuid4().hex
    login = f"{role}-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        user_id = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:login,:hash,:admin)"),
            {"login": login, "hash": password_hash.hash(password), "admin": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,:r,:s)"),
            {"p": project_id, "u": user_id, "r": role, "s": view_scope},
        )
    return {"id": user_id, "login": login, "password": password}


def _login_client(login: str, password: str, *, with_csrf=True):
    headers = {"X-Requested-With": "drawing-web"} if with_csrf else {}
    client = TestClient(app, headers=headers)
    res = client.post("/api/login", json={"login": login, "password": password}, headers={"X-Requested-With": "drawing-web"})
    assert res.status_code == 200
    return client


def test_model_config_admin_only_and_masked(account, client, monkeypatch):
    project_id = account["project"]

    # Operator (default fixture) cannot PUT or test
    res_op = client.put(
        "/api/model-config",
        json={"protocol": "anthropic", "base_url": "https://api.deepseek.com/anthropic", "model_name": "deepseek-chat", "api_key": "sk-test-op-123456"},
    )
    assert res_op.status_code == 403

    res_op_test = client.post("/api/model-config/test", json={})
    assert res_op_test.status_code == 403

    # Reader sees only minimal non-sensitive status
    reader = _create_user_with_role(project_id, "reader")
    with _login_client(reader["login"], reader["password"]) as rc:
        r_get = rc.get("/api/model-config")
        assert r_get.status_code == 200
        assert r_get.json()["can_edit"] is False
        assert "base_url" not in r_get.json()
        assert "api_key_hint" not in r_get.json()

    # Admin can configure; raw API key never returned or stored in plaintext
    admin_user = _create_user_with_role(project_id, "admin")
    with _login_client(admin_user["login"], admin_user["password"], with_csrf=False) as no_csrf:
        bad = no_csrf.put(
            "/api/model-config",
            json={"protocol": "openai", "base_url": "https://api.deepseek.com/v1", "model_name": "deepseek-reasoner", "api_key": "sk-admin-secret-9988"},
        )
        assert bad.status_code == 403

    with _login_client(admin_user["login"], admin_user["password"]) as ac:
        saved = ac.put(
            "/api/model-config",
            json={
                "protocol": "openai",
                "base_url": "https://api.deepseek.com/v1/",
                "model_name": "deepseek-reasoner",
                "api_key": "sk-admin-secret-9988",
                "enable_thinking": True,
                "max_steps": 6,
                "timeout_seconds": 120,
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["configured"] is True
        assert body["can_edit"] is True
        assert body["protocol"] == "openai"
        assert body["base_url"] == "https://api.deepseek.com/v1"
        assert body["model_name"] == "deepseek-reasoner"
        assert body["api_key_hint"].endswith("9988")
        assert "sk-admin-secret-9988" not in saved.text

        with engine.connect() as conn:
            row = one(conn, "SELECT api_key_ciphertext FROM project_model_config WHERE project_id=:p", p=project_id)
            assert row["api_key_ciphertext"] is not None
            assert b"sk-admin-secret-9988" not in bytes(row["api_key_ciphertext"])

        # Updating model name without sending api_key keeps existing secret intact
        updated = ac.put(
            "/api/model-config",
            json={
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-flash",
                "enable_thinking": False,
                "max_steps": 8,
                "timeout_seconds": 180,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["has_api_key"] is True
        assert updated.json()["api_key_hint"].endswith("9988")

        # Connectivity test (mocked DeepSeekClient.test_connection)
        monkeypatch.setattr(
            "app.model_config.DeepSeekClient.test_connection",
            lambda self: {"ok": True, "protocol": self.config.protocol, "actual_model": self.config.model_name, "elapsed_ms": 123, "message": "连接通过"},
        )
        tested = ac.post("/api/model-config/test", json={})
        assert tested.status_code == 200
        assert tested.json()["ok"] is True


def test_dynamic_image_upload_convert_confirm_and_preview(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "shadow")
    project_id = account["project"]
    admin_user = _create_user_with_role(project_id, "admin")
    with _login_client(admin_user["login"], admin_user["password"]) as ac:
        res = ac.put(
            "/api/model-config",
            json={
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-vl-test",
                "api_key": "sk-dynamic-test-0001",
            },
        )
        assert res.status_code == 200

    batch = client.post("/api/batches", json={"request_key": f"dyn-{uuid.uuid4().hex[:8]}"})
    assert batch.status_code == 200
    batch_id = batch.json()["id"]

    png = _make_png()
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "img-key-01", "workflow": "dynamic", "user_hint": "生成安装板"},
        files={"file": ("plate.png", png, "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id = up.json()["task_id"]
    stage_id = up.json()["stage_id"]

    # First run: model asks a confirmation question
    class AskClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text="请确认板厚",
                thinking="图中未标注板厚",
                tool_calls=[ToolCall(id="q1", name="request_user_confirmation", arguments={"question": "板厚是 6mm 还是 8mm？", "page": 1, "choices": ["6mm", "8mm"]})],
                stop_reason="tool_use",
                actual_model="deepseek-vl-test",
                request_id="req-q1",
                response_id="res-q1",
                usage={"input_tokens": 300, "output_tokens": 60, "cache_read_input_tokens": 0},
                elapsed_ms=100,
                raw_assistant={"role": "assistant", "content": []},
            )

    stage = claim("test-worker-1", stage_id=stage_id)
    assert stage is not None
    assert run_dynamic_stage(stage, client_factory=lambda cfg: AskClient(), cad_executor=lambda code: {"ok": False}) is True

    detail = client.get(f"/api/tasks/{task_id}/dynamic")
    assert detail.status_code == 200
    assert detail.json()["state"] == "needs_confirmation"
    assert "6mm" in detail.json()["pending_question"]["question"]

    # Operator submits confirmation -> re-queues dynamic_convert
    ans = client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "6mm"})
    assert ans.status_code == 200
    assert ans.json()["resumed"] is True

    # Second run: model generates valid CadQuery job -> published
    class BuildClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text="按 6mm 生成模型",
                thinking="建模完成",
                tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "PRODUCT='Plate-6'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass", "part_number": "Plate-6", "title": "6mm安装板"})],
                stop_reason="tool_use",
                actual_model="deepseek-vl-test",
                request_id="req-b1",
                response_id="res-b1",
                usage={"input_tokens": 500, "output_tokens": 220, "cache_read_input_tokens": 0},
                elapsed_ms=250,
                raw_assistant={"role": "assistant", "content": []},
            )

    step_bytes = b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n"
    html_bytes = b"<!doctype html><html><body><canvas id='c'></canvas>Plate-6</body></html>"
    import hashlib
    step_sha = hashlib.sha256(step_bytes).hexdigest()
    html_sha = hashlib.sha256(html_bytes).hexdigest()

    def fake_cad(code: str):
        return {
            "ok": True,
            "product": "Plate-6",
            "step_filename": "Plate-6.step",
            "html_filename": "Plate-6.html",
            "step_sha256": step_sha,
            "html_sha256": html_sha,
            "step_b64": base64.b64encode(step_bytes).decode(),
            "html_b64": base64.b64encode(html_bytes).decode(),
            "validation": {
                "step": "Plate-6.step",
                "html": "Plate-6.html",
                "step_sha256": step_sha,
                "solids": 1,
                "part_labels": {"Plate": "安装板"},
                "triangles_by_part": {"Plate": 240},
                "checks": [{"label": "板厚 (mm)", "expected": 6, "measured": 6.0, "tolerance": 0.01}],
                "notes": ["按用户确认取 6mm"],
            },
            "elapsed_ms": 180,
        }

    stage2 = claim("test-worker-2", stage_id=stage_id)
    assert stage2 is not None
    assert run_dynamic_stage(stage2, client_factory=lambda cfg: BuildClient(), cad_executor=fake_cad) is True

    done = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert done["state"] == "published"
    assert done["part_number"] == "Plate-6"
    assert done["version"]["state"] == "published"
    assert set(done["version"]["files"]) == {"html", "step", "report"}
    ver_id = done["version"]["id"]

    # Online 3D HTML preview works with offline CSP
    preview = client.get(f"/api/artifacts/{ver_id}-html/preview")
    assert preview.status_code == 200
    assert b"Plate-6" in preview.content
    assert "connect-src 'none'" in preview.headers.get("content-security-policy", "")

    # Version drawing comparison endpoint returns drawing images & validation checks
    drawing = client.get(f"/api/versions/{ver_id}/drawing")
    assert drawing.status_code == 200, drawing.text
    drawing_body = drawing.json()
    assert drawing_body["version_id"] == ver_id
    assert drawing_body["task_id"] == task_id
    assert drawing_body["workflow"] == "dynamic"
    assert drawing_body["filename"] == "plate.png"
    assert len(drawing_body["images"]) >= 1
    assert drawing_body["images"][0]["key"] == "page-1"
    assert drawing_body["images"][0]["kind"] == "page"
    img_res = client.get(drawing_body["images"][0]["url"])
    assert img_res.status_code == 200
    assert img_res.headers["content-type"].startswith("image/png")
    assert drawing_body["validation"]["solids"] == 1
    assert len(drawing_body["validation"]["checks"]) == 1

    # Download STEP & Report & ZIP all work
    assert client.get(f"/api/artifacts/{ver_id}-step/download").status_code == 200
    assert client.get(f"/api/artifacts/{ver_id}-report/download").status_code == 200
    z = client.post("/api/zip", json={"version_ids": [ver_id]})
    assert z.status_code == 200


def test_cad_runner_build_enforces_require_part_manifest(monkeypatch):
    import httpx
    from app.dynamic_work import _cad_runner_build

    captured = []

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"ok": True}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            captured.append((url, json))
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    res = _cad_runner_build("print(1)")
    assert res["ok"] is True
    assert captured and captured[0][1]["require_part_manifest"] is True


def _setup_cross_family_profiles(ac):
    suffix = uuid.uuid4().hex[:6]
    p_mod = ac.post(
        "/api/model-profiles",
        json={
            "name": f"Mod3C-{suffix}",
            "provider_type": "openai",
            "protocol": "openai",
            "base_url": "https://api.openai.com/v1",
            "model_name": "gpt-6.2-astra",
            "api_key": "sk-mod-3c",
            "is_default": True,
        },
    ).json()["id"]
    p_rev = ac.post(
        "/api/model-profiles",
        json={
            "name": f"Rev3C-{suffix}",
            "provider_type": "deepseek",
            "protocol": "anthropic",
            "base_url": "https://api.deepseek.com/anthropic",
            "model_name": "deepseek-flash",
            "api_key": "sk-rev-3c",
            "is_default": False,
            "is_default_reviewer": True,
        },
    ).json()["id"]
    return p_mod, p_rev


def _sample_spec_args():
    return {
        "part_number": {"value": "PN-3C-01", "source": "drawing", "page": 1, "bbox": [0.5, 0.8, 0.7, 0.85]},
        "title": "3C 接插件",
        "unit": "mm",
        "parts": [{"part_id": "housing", "label": "胶壳主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.2, 0.2, 0.5, 0.4]}],
        "dimensions": [
            {
                "id": "D_BODY",
                "desc": "主体总长",
                "value": 48.0,
                "tol": [-0.5, 0.5],
                "measure": "extent",
                "rank": "max",
                "of": "housing",
                "source": "drawing",
                "page": 1,
                "bbox": [0.2, 0.1, 0.4, 0.16],
                "critical": True,
            }
        ],
        "technical_notes": [{"id": "N1", "text": "边缘去毛刺", "page": 1, "status_hint": "manual_required"}],
    }


def _fake_cad_payload(tag: str, mode: str, *, verified_pass: int = 1, verified_fail: int = 0):
    import hashlib
    step_b = f"ISO-10303-21;\n/* {tag} */\nEND-ISO-10303-21;\n".encode()
    html_b = f"<!doctype html><html><body>{tag}</body></html>".encode()
    step_sha = hashlib.sha256(step_b).hexdigest()
    return {
        "ok": True,
        "product": tag,
        "step_filename": f"{tag}.step",
        "html_filename": f"{tag}.html",
        "step_sha256": step_sha,
        "html_sha256": hashlib.sha256(html_b).hexdigest(),
        "step_b64": base64.b64encode(step_b).decode(),
        "html_b64": base64.b64encode(html_b).decode(),
        "validation": {
            "step": f"{tag}.step",
            "html": f"{tag}.html",
            "step_sha256": step_sha,
            "solids": 1,
            "part_labels": {"housing": "胶壳主体"},
            "part_manifest": {"housing": {"label": "胶壳主体", "role": "outer_shell", "expected_solids": 1}},
            "triangles_by_part": {"housing": 120},
            "checks": [{"label": "本体长", "expected": 48, "measured": 48.0, "tolerance": 0.1, "origin": "model_extra"}],
            "independent_verification": {
                "schema": "independent-verify-v1",
                "mode": mode,
                "reading_version": 1,
                "disclaimer": "覆盖率基于已识别标注清单，不代表原图全部标注均已检出。",
                "part_manifest_diff": {"missing_drawing_parts": [], "solid_count_mismatches": [], "extra_in_model": []},
                "counts": {"total": 2, "verified_pass": verified_pass, "verified_fail": verified_fail, "manual_required": 1, "unmatched": 0, "not_applicable": 0},
                "auto_checked_rate": 0.5,
                "auto_pass_rate": 1.0 if verified_fail == 0 else 0.0,
                "blocking_failures": verified_fail,
                "items": [{"id": "D_BODY", "desc": "主体总长", "measure": "extent", "of": "housing", "expected": 48.0, "tol": [-0.5, 0.5], "measured": 48.0 if verified_fail == 0 else 42.0, "status": "verified_pass" if verified_fail == 0 else "verified_fail", "source": "drawing", "page": 1, "bbox_confidence": "low_confidence_vision"}],
            },
            "notes": [],
        },
        "elapsed_ms": 40,
    }


def test_shadow_mode_three_phase_pipeline_and_rerun_resets_reading(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "shadow")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        p_mod, _ = _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"s3c-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "s3c-1", "workflow": "dynamic"},
        files={"file": ("s3c.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    seen_cad = []

    class _ThreePhaseFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1, "note": "ok"},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 52.0, "present": None, "page": 1, "note": "disputed"}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-1", response_id="rev-1", usage={"input_tokens": 30, "output_tokens": 15, "cache_read_input_tokens": 0},
                            elapsed_ms=20, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        return ModelTurn(
                            text="submit reading", thinking="",
                            tool_calls=[ToolCall(id="rs1", name="submit_reading_spec", arguments=_sample_spec_args())],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="r1", response_id="r1",
                            usage={"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=30,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "PRODUCT='PN-3C-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass", "part_number": "PN-3C-01", "title": "3C 接插件"})],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="m1", response_id="m1",
                        usage={"input_tokens": 200, "output_tokens": 80, "cache_read_input_tokens": 0}, elapsed_ms=40,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    def _cad_exec(code, *, reading_spec=None, independent_verify_mode="shadow"):
        seen_cad.append((reading_spec, independent_verify_mode))
        return _fake_cad_payload("PN-3C-01", independent_verify_mode, verified_pass=1, verified_fail=0)

    stage = claim("w-3c-shadow", stage_id=stage_id)
    assert run_dynamic_stage(stage, client_factory=_ThreePhaseFactory(), cad_executor=_cad_exec) is True

    # Shadow publishes cleanly even though blind review had a disputed item
    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "published"
    assert det["reading_version"] == 1
    assert det["reading_spec"]["schema"] == "reading-spec-v1"
    assert det["review_diff"]["status"] == "disputed"
    assert det["validation"]["independent_verification"]["mode"] == "shadow"
    assert det["usage"]["input_tokens"] == 330
    assert set(det["usage"]["phases"].keys()) == {"reading", "review", "modeling"}
    assert seen_cad and seen_cad[0][0]["version"] == 1 and seen_cad[0][1] == "shadow"
    assert any(k.startswith("review-crop-") for k in det["image_keys"])

    ver_id = det["version"]["id"]
    rep = client.get(f"/api/artifacts/{ver_id}-report/download").content.decode("utf-8")
    assert "读图规格" in rep
    assert "评审模型盲读结果" in rep
    assert "平台独立 STEP 校验" in rep

    # Rerun resets reading_version, reading_spec, and review_diff
    with _login_client(admin["login"], admin["password"]) as ac:
        rr = ac.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"profile_id": p_mod, "clear_reviewer": True})
        assert rr.status_code == 200
    det_after = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det_after["reading_version"] == 0
    assert det_after["reading_spec"] is None
    assert det_after["review_diff"] is None


def test_gate_mode_suspends_on_conflict_resumes_v2_and_honest_unreviewed_report(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"g3c-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "g3c-1", "workflow": "dynamic"},
        files={"file": ("g3c.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    phase_calls = []

    class _GateClientFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        phase_calls.append("review")
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1, "note": "ok"},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 52.0, "present": None, "page": 1, "note": "unclear"}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-g", response_id="rev-g", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        phase_calls.append("reading")
                        return ModelTurn(
                            text="spec", thinking="",
                            tool_calls=[ToolCall(id="rsg", name="submit_reading_spec", arguments=_sample_spec_args())],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="rg", response_id="rg",
                            usage={"input_tokens": 80, "output_tokens": 30, "cache_read_input_tokens": 0}, elapsed_ms=10,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    phase_calls.append("modeling")
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="mg", name="build_and_verify_cad", arguments={"code": "PRODUCT='PN-3C-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass", "part_number": "PN-3C-01", "title": "3C 接插件"})],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="mg", response_id="mg",
                        usage={"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-gate-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_GateClientFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert phase_calls == ["reading", "review"]  # Stopped before modeling!

    wait_det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert wait_det["state"] == "needs_confirmation"
    assert wait_det["reading_version"] == 1
    assert wait_det["pending_question"]["kind"] == "reading_review_conflict"
    assert len(wait_det["pending_question"]["conflicts"]) == 1

    # Confirm user resolution -> freeze v2 and run modeling directly without repeating reading/review
    assert client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "D_BODY=48"}).status_code == 200
    phase_calls.clear()
    st2 = claim("w-gate-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=_GateClientFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert phase_calls == ["modeling"]  # Skipped reading & review!

    pub_det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert pub_det["state"] == "published"
    assert pub_det["reading_version"] == 2
    assert pub_det["reading_spec"]["dimensions"][0]["source"] == "user_confirmed"

    # Separate upload with disable_reviewer=true in shadow mode -> acceptance report states no blind review ran
    monkeypatch.setenv("READING_PIPELINE_MODE", "shadow")
    up2 = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "norev-1", "workflow": "dynamic", "disable_reviewer": "true"},
        files={"file": ("norev.png", _make_png(), "image/png")},
    )
    assert up2.status_code == 202
    st3 = claim("w-norev", stage_id=up2.json()["stage_id"])
    assert run_dynamic_stage(st3, client_factory=_GateClientFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "shadow")) is True
    det3 = client.get(f"/api/tasks/{up2.json()['task_id']}/dynamic").json()
    rep3 = client.get(f"/api/artifacts/{det3['version']['id']}-report/download").content.decode("utf-8")
    assert "未执行二次盲读" in rep3
    assert "双读一致" not in rep3


def test_gate_mode_adopt_reviewer_reading_updates_v2_and_publishes(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"g3cv2-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "g3cv2-1", "workflow": "dynamic"},
        files={"file": ("g3cv2.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    phase_calls = []

    class _AdoptRevFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        phase_calls.append("review")
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-REV-99", "page": 1, "note": "clear title block"},
                                "items": [
                                    {"id": "D_BODY", "status": "ok", "value": 52.0, "present": None, "page": 1, "note": "52"},
                                    {"id": "D_PINS", "status": "ok", "value": 6, "present": None, "page": 1, "note": "6 pins"},
                                ],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-a", response_id="rev-a", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        phase_calls.append("reading")
                        args = {
                            "part_number": {"value": "PN-OLD-01", "source": "drawing", "page": 1, "bbox": [0.5, 0.8, 0.7, 0.85]},
                            "title": "3C-v2 连接器",
                            "unit": "mm",
                            "parts": [
                                {"part_id": "housing", "label": "胶壳主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.2, 0.2, 0.5, 0.4]},
                                {"part_id": "pins", "label": "插针组", "role": "pin", "expected_solids": 4, "source": "drawing", "page": 1, "bbox": [0.2, 0.2, 0.3, 0.3]},
                            ],
                            "dimensions": [
                                {"id": "D_BODY", "desc": "主体总长", "value": 48.0, "tol": [-0.5, 0.5], "measure": "extent", "rank": "max", "of": "housing", "source": "drawing", "page": 1, "bbox": [0.2, 0.1, 0.4, 0.16], "critical": True},
                                {"id": "D_PINS", "desc": "插针数量", "value": 4, "tol": 0, "measure": "count", "of": "pins", "source": "drawing", "page": 1, "bbox": [0.2, 0.2, 0.3, 0.3]},
                            ],
                            "technical_notes": [],
                        }
                        return ModelTurn(
                            text="spec", thinking="",
                            tool_calls=[ToolCall(id="rsv2", name="submit_reading_spec", arguments=args)],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="r2", response_id="r2",
                            usage={"input_tokens": 80, "output_tokens": 30, "cache_read_input_tokens": 0}, elapsed_ms=10,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    phase_calls.append("modeling")
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="mv2", name="build_and_verify_cad", arguments={"code": "PRODUCT='PN-REV-99'\nEXPECTED_SOLIDS=7\ndef build(): pass\ndef checks(p): pass", "part_number": "PN-REV-99", "title": "3C-v2 连接器"})],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="m2", response_id="m2",
                        usage={"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-gate-rev-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_AdoptRevFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-REV-99", "gate")) is True
    assert phase_calls == ["reading", "review"]

    wait_det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert wait_det["state"] == "needs_confirmation"

    assert client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "按评审读数修正"}).status_code == 200
    phase_calls.clear()
    st2 = claim("w-gate-rev-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=_AdoptRevFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-REV-99", "gate")) is True
    assert phase_calls == ["modeling"]

    pub_det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert pub_det["state"] == "published"
    assert pub_det["reading_version"] == 2
    spec_v2 = pub_det["reading_spec"]
    assert spec_v2["part_number"]["value"] == "PN-REV-99"
    assert spec_v2["part_number"]["source"] == "user_confirmed"
    dims = {d["id"]: d for d in spec_v2["dimensions"]}
    parts = {p["part_id"]: p for p in spec_v2["parts"]}
    assert dims["D_BODY"]["value"] == 52.0
    assert dims["D_BODY"]["source"] == "user_confirmed"
    assert dims["D_PINS"]["value"] == 6.0
    assert dims["D_PINS"]["source"] == "user_confirmed"
    assert parts["pins"]["expected_solids"] == 6
    assert parts["pins"]["source"] == "user_confirmed"
    assert spec_v2["conflicts"] == []


def _publish_stage6_3c_version(client, *, tag: str = "S6-3C-01"):
    batch_id = client.post("/api/batches", json={"request_key": f"s6-{uuid.uuid4().hex[:8]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": f"s6-{uuid.uuid4().hex[:6]}", "workflow": "dynamic"},
        files={"file": (f"{tag}.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    class _Factory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1, "note": "ok"},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 48.0, "present": None, "page": 1, "note": "match"}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-s6", response_id="rev-s6", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=15, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        return ModelTurn(
                            text="spec", thinking="",
                            tool_calls=[ToolCall(id="rs-s6", name="submit_reading_spec", arguments=_sample_spec_args())],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="r-s6", response_id="r-s6",
                            usage={"input_tokens": 80, "output_tokens": 30, "cache_read_input_tokens": 0}, elapsed_ms=20,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="b-s6", name="build_and_verify_cad", arguments={
                            "code": f"PRODUCT='{tag}'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                            "part_number": "PN-3C-01",
                            "title": "Stage 6 联动测试件",
                        })],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="m-s6", response_id="m-s6",
                        usage={"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=25,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    def _cad_exec(code, *, reading_spec=None, independent_verify_mode="gate"):
        payload = _fake_cad_payload(tag, independent_verify_mode, verified_pass=1, verified_fail=0)
        payload["validation"]["internal_audit"] = {
            "status": "pass",
            "floating_solids": [],
            "disconnected_pin_parts": [],
            "severe_interference": [],
        }
        payload["validation"]["independent_verification"]["items"][0]["bbox"] = [0.2, 0.1, 0.4, 0.16]
        payload["validation"]["independent_verification"]["items"][0]["detail"] = "实测 48.0 mm 在公差内"
        return payload

    stage = claim(f"w-s6-{uuid.uuid4().hex[:6]}", stage_id=stage_id)
    assert stage is not None
    assert run_dynamic_stage(stage, client_factory=_Factory(), cad_executor=_cad_exec) is True
    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "published", det
    return task_id, det["version"]["id"]


def test_version_drawing_returns_independent_verify_manifest_and_legacy_fallback(account, client, monkeypatch):
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    # 1. 3C gate task returns full linkage metadata
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    task_id, ver_id = _publish_stage6_3c_version(client, tag="S6-3C-FULL")
    resp = client.get(f"/api/versions/{ver_id}/drawing")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["version_id"] == ver_id
    assert body["task_id"] == task_id
    assert body["workflow"] == "dynamic"
    assert len(body["images"]) >= 1
    assert body["reading_version"] == 1
    assert body["reading_spec"]["schema"] == "reading-spec-v1"
    assert body["review_diff"]["status"] == "consistent"
    val = body["validation"]
    assert val["part_manifest"]["housing"]["role"] == "outer_shell"
    assert val["part_labels"]["housing"] == "胶壳主体"
    assert val["internal_audit"]["status"] == "pass"
    iv = val["independent_verification"]
    assert iv["schema"] == "independent-verify-v1"
    assert iv["items"][0]["id"] == "D_BODY"
    assert iv["items"][0]["bbox"] == [0.2, 0.1, 0.4, 0.16]
    assert iv["items"][0]["page"] == 1
    assert iv["items"][0]["source"] == "drawing"
    assert iv["items"][0]["of"] == "housing"
    assert iv["items"][0]["status"] == "verified_pass"
    assert iv["items"][0]["detail"] == "实测 48.0 mm 在公差内"
    assert len(val["checks"]) == 1

    # 2. Legacy task (no reading_spec / review_diff / independent_verification) degrades cleanly
    monkeypatch.setenv("READING_PIPELINE_MODE", "legacy")
    b_leg = client.post("/api/batches", json={"request_key": f"s6-leg-{uuid.uuid4().hex[:8]}"}).json()["id"]
    up_leg = client.post(
        f"/api/batches/{b_leg}/files",
        data={"client_file_key": "s6-leg-1", "workflow": "dynamic", "disable_reviewer": "true"},
        files={"file": ("legacy_plate.png", _make_png(), "image/png")},
    )
    assert up_leg.status_code == 202, up_leg.text
    leg_tid, leg_sid = up_leg.json()["task_id"], up_leg.json()["stage_id"]

    class _LegClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text="legacy", thinking="",
                tool_calls=[ToolCall(id="b-leg", name="build_and_verify_cad", arguments={
                    "code": "PRODUCT='LEG-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                    "part_number": "LEG-01",
                })],
                stop_reason="tool_use", actual_model="gpt-6.2-astra",
                request_id="leg-1", response_id="leg-1", usage={"input_tokens": 50, "output_tokens": 20, "cache_read_input_tokens": 0},
                elapsed_ms=20, raw_assistant={"role": "assistant", "content": []},
            )

    def _leg_cad(code):
        p = _fake_cad_payload("LEG-01", "legacy")
        p["validation"].pop("independent_verification", None)
        p["validation"].pop("part_manifest", None)
        return p

    st_leg = claim("w-s6-leg", stage_id=leg_sid)
    assert run_dynamic_stage(st_leg, client_factory=lambda c: _LegClient(), cad_executor=_leg_cad) is True
    leg_ver = client.get(f"/api/tasks/{leg_tid}/dynamic").json()["version"]["id"]
    leg_resp = client.get(f"/api/versions/{leg_ver}/drawing")
    assert leg_resp.status_code == 200, leg_resp.text
    leg_body = leg_resp.json()
    assert leg_body["reading_version"] == 0
    assert leg_body["reading_spec"] is None
    assert leg_body["review_diff"] is None
    assert leg_body["validation"]["independent_verification"] is None
    assert leg_body["validation"]["part_manifest"] is None
    assert leg_body["validation"]["part_labels"] == {"housing": "胶壳主体"}
    assert len(leg_body["validation"]["checks"]) == 1


def test_version_drawing_allows_global_reader_and_isolates_own_operator(account, client, monkeypatch):
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    _, ver_id = _publish_stage6_3c_version(client, tag="S6-RBAC-01")

    # Global read-only viewer (role="reader", view_scope="all") can access full linkage payload
    reader_all = _create_user_with_role(project_id, "reader", view_scope="all")
    with _login_client(reader_all["login"], reader_all["password"]) as rc:
        r_ok = rc.get(f"/api/versions/{ver_id}/drawing")
        assert r_ok.status_code == 200, r_ok.text
        r_body = r_ok.json()
        assert r_body["reading_version"] == 1
        assert r_body["validation"]["independent_verification"]["items"][0]["id"] == "D_BODY"
        assert r_body["validation"]["part_manifest"]["housing"]["role"] == "outer_shell"

    # Cross-owner own-scoped operator must still be isolated (404)
    other_own = _create_user_with_role(project_id, "operator", view_scope="own")
    with _login_client(other_own["login"], other_own["password"]) as oc:
        r_denied = oc.get(f"/api/versions/{ver_id}/drawing")
        assert r_denied.status_code == 404


def test_gate_budget_read_question_then_review_conflict_does_not_suspend_twice(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"bgt1-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "bgt1-1", "workflow": "dynamic"},
        files={"file": ("bgt1.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    seen_tools: list[tuple[str, list[str]]] = []
    ask_once = {"asked": False}

    class _ReadAskThenConflictFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1, "note": "ok"},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 55.0, "present": None, "page": 1, "note": "conflict"}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-b1", response_id="rev-b1", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        seen_tools.append(("reading", tool_names))
                        if not ask_once["asked"]:
                            ask_once["asked"] = True
                            return ModelTurn(
                                text="缺总高", thinking="",
                                tool_calls=[ToolCall(id="rq1", name="request_user_confirmation", arguments={
                                    "question": "图纸缺总高尺寸，请确认？",
                                    "page": 1,
                                    "choices": ["总高 48.0mm", "总高 52.0mm"],
                                })],
                                stop_reason="tool_use", actual_model=cfg.model_name, request_id="rq1", response_id="rq1",
                                usage={"input_tokens": 40, "output_tokens": 20, "cache_read_input_tokens": 0}, elapsed_ms=10,
                                raw_assistant={"role": "assistant", "content": []},
                            )
                        return ModelTurn(
                            text="spec", thinking="",
                            tool_calls=[ToolCall(id="rs-b1", name="submit_reading_spec", arguments=_sample_spec_args())],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="rs1", response_id="rs1",
                            usage={"input_tokens": 60, "output_tokens": 30, "cache_read_input_tokens": 0}, elapsed_ms=10,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    seen_tools.append(("modeling", tool_names))
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="mb1", name="build_and_verify_cad", arguments={
                            "code": "PRODUCT='PN-3C-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                            "part_number": "PN-3C-01",
                            "title": "预算测试件",
                        })],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="mb1", response_id="mb1",
                        usage={"input_tokens": 80, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-bgt1-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_ReadAskThenConflictFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert client.get(f"/api/tasks/{task_id}/dynamic").json()["state"] == "needs_confirmation"

    assert client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "总高 48.0mm"}).status_code == 200
    st2 = claim("w-bgt1-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=_ReadAskThenConflictFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True

    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "published"
    assert any(s["kind"] == "review_conflicts_unconfirmed" for s in det["steps"])
    assert det["reading_spec"]["confirmation_history"] == [
        {"round": 1, "question": "图纸缺总高尺寸，请确认？", "answer": "总高 48.0mm"}
    ]
    # Second reading & modeling calls must NOT carry request_user_confirmation
    assert "request_user_confirmation" in seen_tools[0][1]
    assert "request_user_confirmation" not in seen_tools[1][1]
    assert "request_user_confirmation" not in seen_tools[2][1]
    with engine.connect() as conn:
        cnt = one(conn, "SELECT COUNT(*) AS c FROM stage_event WHERE stage_id=:sid AND kind='needs_confirmation'", sid=stage_id)["c"]
        assert int(cnt) == 1


def test_gate_budget_modeling_question_blocked_after_review_confirmation(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"bgt2-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "bgt2-1", "workflow": "dynamic"},
        files={"file": ("bgt2.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    modeling_tools_seen: list[list[str]] = []

    class _RevConflictThenModelFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 52.0, "present": None, "page": 1}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-b2", response_id="rev-b2", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        return ModelTurn(
                            text="spec", thinking="",
                            tool_calls=[ToolCall(id="rs-b2", name="submit_reading_spec", arguments=_sample_spec_args())],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="rs2", response_id="rs2",
                            usage={"input_tokens": 50, "output_tokens": 20, "cache_read_input_tokens": 0}, elapsed_ms=10,
                            raw_assistant={"role": "assistant", "content": []},
                        )
                    modeling_tools_seen.append(tool_names)
                    return ModelTurn(
                        text="build", thinking="",
                        tool_calls=[ToolCall(id="mb2", name="build_and_verify_cad", arguments={
                            "code": "PRODUCT='PN-3C-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                            "part_number": "PN-3C-01",
                            "title": "建模预算测试件",
                        })],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="mb2", response_id="mb2",
                        usage={"input_tokens": 80, "output_tokens": 40, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-bgt2-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_RevConflictThenModelFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert client.get(f"/api/tasks/{task_id}/dynamic").json()["state"] == "needs_confirmation"

    assert client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "确认按建模读数执行"}).status_code == 200
    st2 = claim("w-bgt2-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=_RevConflictThenModelFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True

    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "published"
    assert modeling_tools_seen and "request_user_confirmation" not in modeling_tools_seen[0]
    assert det["reading_spec"]["confirmation_history"][0]["answer"] == "确认按建模读数执行"
    assert "分歧" in det["reading_spec"]["confirmation_history"][0]["question"]


def test_gate_first_conflict_still_suspends(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"bgt3-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "bgt3-1", "workflow": "dynamic"},
        files={"file": ("bgt3.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    class _FirstConflictFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "PN-3C-01", "page": 1},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 60.0, "present": None, "page": 1}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-b3", response_id="rev-b3", usage={"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    return ModelTurn(
                        text="spec", thinking="",
                        tool_calls=[ToolCall(id="rs-b3", name="submit_reading_spec", arguments=_sample_spec_args())],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="rs3", response_id="rs3",
                        usage={"input_tokens": 50, "output_tokens": 20, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-bgt3-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_FirstConflictFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "needs_confirmation"
    assert det["pending_question"]["choices"] == ["确认按建模读数执行", "按评审读数修正"]


def test_rerun_clears_answer_and_resets_budget(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_user_with_role(project_id, "admin")
    with _login_client(admin["login"], admin["password"]) as ac:
        p_mod, _ = _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"bgt4-{uuid.uuid4().hex[:6]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "bgt4-1", "workflow": "dynamic"},
        files={"file": ("bgt4.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    class _AlwaysAskInReadFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    assert "request_user_confirmation" in tool_names
                    return ModelTurn(
                        text="请确认", thinking="",
                        tool_calls=[ToolCall(id="rq-rr", name="request_user_confirmation", arguments={
                            "question": "请确认缺失关键尺寸？",
                            "page": 1,
                            "choices": ["10mm", "12mm"],
                        })],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="rq-rr", response_id="rq-rr",
                        usage={"input_tokens": 30, "output_tokens": 15, "cache_read_input_tokens": 0}, elapsed_ms=10,
                        raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    st1 = claim("w-bgt4-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=_AlwaysAskInReadFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert client.post(f"/api/tasks/{task_id}/dynamic/confirm", json={"answer": "10mm"}).status_code == 200
    assert client.get(f"/api/tasks/{task_id}/dynamic").json()["answer_text"] == "10mm"

    # Rerun must clear answer_text / answered_by / answered_at and restore 1 confirmation budget
    with _login_client(admin["login"], admin["password"]) as ac:
        rr = ac.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"profile_id": p_mod})
        assert rr.status_code == 200

    det_after = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det_after["answer_text"] is None
    assert det_after["answered_by"] is None
    assert det_after["answered_at"] is None

    st2 = claim("w-bgt4-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=_AlwaysAskInReadFactory(), cad_executor=lambda c, **kw: _fake_cad_payload("PN-3C-01", "gate")) is True
    assert client.get(f"/api/tasks/{task_id}/dynamic").json()["state"] == "needs_confirmation"




