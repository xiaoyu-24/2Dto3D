import base64
import hashlib
import io
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import password_hash
from app.db import engine
from app.deepseek_client import ModelTurn, ToolCall
from app.dynamic_work import run_dynamic_stage
from app.main import app
from app.queue import claim


def _make_png() -> bytes:
    img = Image.new("RGB", (300, 200), color=(240, 245, 242))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_member(project_id: int, role: str):
    suffix = uuid.uuid4().hex[:8]
    login = f"{role}-mp-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        uid = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:l,:h,:a)"),
            {"l": login, "h": password_hash.hash(password), "a": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role) VALUES (:p,:u,:r)"),
            {"p": project_id, "u": uid, "r": role},
        )
    return {"id": uid, "login": login, "password": password}


def _login(login: str, password: str):
    c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    assert c.post("/api/login", json={"login": login, "password": password}).status_code == 200
    return c


def test_multi_provider_crud_switch_rbac_and_rerun(account, client):
    project_id = account["project"]
    admin = _create_member(project_id, "admin")
    reader = _create_member(project_id, "reader")

    # Operator cannot create/activate/delete profiles
    assert client.post(
        f"/api/projects/{project_id}/model-profiles",
        json={"name": "OpAttempt", "provider_type": "openai", "protocol": "openai", "base_url": "https://api.openai.com/v1", "model_name": "gpt-4.1", "api_key": "sk-op-123456"},
    ).status_code == 403

    with _login(admin["login"], admin["password"]) as ac:
        p1 = ac.post(
            f"/api/projects/{project_id}/model-profiles",
            json={
                "name": "OpenAI 主力",
                "provider_type": "openai",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4.1",
                "api_key": "sk-openai-secret-1111",
                "is_default": True,
            },
        )
        assert p1.status_code == 200, p1.text
        p1_id = p1.json()["id"]
        assert p1.json()["is_default"] is True
        assert "sk-openai-secret-1111" not in p1.text

        p2 = ac.post(
            f"/api/projects/{project_id}/model-profiles",
            json={
                "name": "Claude Sonnet",
                "provider_type": "anthropic",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "model_name": "claude-sonnet-4-20250514",
                "api_key": "sk-ant-secret-2222",
                "is_default": False,
            },
        )
        assert p2.status_code == 200, p2.text
        p2_id = p2.json()["id"]
        assert p2.json()["is_default"] is False

        # Switch default to Claude Sonnet
        act = ac.post(f"/api/projects/{project_id}/model-profiles/{p2_id}/activate")
        assert act.status_code == 200
        assert act.json()["is_default"] is True

        listed = ac.get(f"/api/projects/{project_id}/model-profiles").json()
        defaults = [item["id"] for item in listed if item["is_default"]]
        assert defaults == [p2_id]

    # Operator & reader can list non-sensitive profile metadata (no base_url / api_key_hint)
    with _login(reader["login"], reader["password"]) as rc:
        r_list = rc.get(f"/api/projects/{project_id}/model-profiles")
        assert r_list.status_code == 200
        for item in r_list.json():
            assert "base_url" not in item
            assert "api_key_hint" not in item
            assert item["can_edit"] is False

    # Operator uploads a drawing explicitly choosing p1 (OpenAI 主力) instead of default p2
    batch_id = client.post(f"/api/projects/{project_id}/batches", json={"request_key": f"mp-{uuid.uuid4().hex[:8]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "mp-img-1", "workflow": "dynamic", "profile_id": str(p1_id)},
        files={"file": ("part.png", _make_png(), "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    used_configs = []

    def fake_factory(cfg):
        used_configs.append((cfg.provider_name, cfg.protocol, cfg.model_name, cfg.api_key))

        class _Client:
            def create_turn(self, **kwargs):
                return ModelTurn(
                    text="done",
                    thinking="",
                    tool_calls=[ToolCall(id="b1", name="build_and_verify_cad", arguments={"code": "PRODUCT='MP1'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass", "part_number": f"MP-{cfg.protocol}"})],
                    stop_reason="tool_use",
                    actual_model=cfg.model_name,
                    request_id="req-mp",
                    response_id="res-mp",
                    usage={"input_tokens": 100, "output_tokens": 80, "cache_read_input_tokens": 0},
                    elapsed_ms=50,
                    raw_assistant={"role": "assistant", "content": []},
                )

        return _Client()

    def fake_cad(code):
        step = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
        html = b"<html><body>3D</body></html>"
        s_sha = hashlib.sha256(step).hexdigest()
        h_sha = hashlib.sha256(html).hexdigest()
        return {
            "ok": True, "product": "MP1", "step_filename": "MP1.step", "html_filename": "MP1.html",
            "step_sha256": s_sha, "html_sha256": h_sha,
            "step_b64": base64.b64encode(step).decode(), "html_b64": base64.b64encode(html).decode(),
            "validation": {"step": "MP1.step", "html": "MP1.html", "step_sha256": s_sha, "solids": 1,
                           "part_labels": {"P": "件"}, "triangles_by_part": {"P": 12},
                           "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}], "notes": []},
            "elapsed_ms": 40,
        }

    st1 = claim("worker-mp-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=fake_factory, cad_executor=fake_cad) is True
    assert used_configs[-1] == ("OpenAI 主力", "openai", "gpt-4.1", "sk-openai-secret-1111")
    d1 = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert d1["provider_name"] == "OpenAI 主力"
    assert d1["model_name"] == "gpt-4.1"

    # Now operator switches model and reruns the SAME task with Claude Sonnet (p2)
    rerun = client.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"profile_id": p2_id})
    assert rerun.status_code == 200, rerun.text
    st2 = claim("worker-mp-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=fake_factory, cad_executor=fake_cad) is True
    assert used_configs[-1] == ("Claude Sonnet", "anthropic", "claude-sonnet-4-20250514", "sk-ant-secret-2222")
    d2 = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert d2["provider_name"] == "Claude Sonnet"
    assert d2["model_name"] == "claude-sonnet-4-20250514"
    assert d2["state"] == "published"
