import base64
import io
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


def _create_user_with_role(project_id: int, role: str):
    suffix = uuid.uuid4().hex
    login = f"{role}-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        user_id = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:login,:hash,:admin)"),
            {"login": login, "hash": password_hash.hash(password), "admin": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role) VALUES (:p,:u,:r)"),
            {"p": project_id, "u": user_id, "r": role},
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
        f"/api/projects/{project_id}/model-config",
        json={"protocol": "anthropic", "base_url": "https://api.deepseek.com/anthropic", "model_name": "deepseek-chat", "api_key": "sk-test-op-123456"},
    )
    assert res_op.status_code == 403

    res_op_test = client.post(f"/api/projects/{project_id}/model-config/test", json={})
    assert res_op_test.status_code == 403

    # Reader sees only minimal non-sensitive status
    reader = _create_user_with_role(project_id, "reader")
    with _login_client(reader["login"], reader["password"]) as rc:
        r_get = rc.get(f"/api/projects/{project_id}/model-config")
        assert r_get.status_code == 200
        assert r_get.json()["can_edit"] is False
        assert "base_url" not in r_get.json()
        assert "api_key_hint" not in r_get.json()

    # Admin can configure; raw API key never returned or stored in plaintext
    admin_user = _create_user_with_role(project_id, "admin")
    with _login_client(admin_user["login"], admin_user["password"], with_csrf=False) as no_csrf:
        bad = no_csrf.put(
            f"/api/projects/{project_id}/model-config",
            json={"protocol": "openai", "base_url": "https://api.deepseek.com/v1", "model_name": "deepseek-reasoner", "api_key": "sk-admin-secret-9988"},
        )
        assert bad.status_code == 403

    with _login_client(admin_user["login"], admin_user["password"]) as ac:
        saved = ac.put(
            f"/api/projects/{project_id}/model-config",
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
            f"/api/projects/{project_id}/model-config",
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
        tested = ac.post(f"/api/projects/{project_id}/model-config/test", json={})
        assert tested.status_code == 200
        assert tested.json()["ok"] is True


def test_dynamic_image_upload_convert_confirm_and_preview(account, client):
    project_id = account["project"]
    admin_user = _create_user_with_role(project_id, "admin")
    with _login_client(admin_user["login"], admin_user["password"]) as ac:
        res = ac.put(
            f"/api/projects/{project_id}/model-config",
            json={
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-vl-test",
                "api_key": "sk-dynamic-test-0001",
            },
        )
        assert res.status_code == 200

    batch = client.post(f"/api/projects/{project_id}/batches", json={"request_key": f"dyn-{uuid.uuid4().hex[:8]}"})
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
    z = client.post(f"/api/projects/{project_id}/zip", json={"version_ids": [ver_id]})
    assert z.status_code == 200
