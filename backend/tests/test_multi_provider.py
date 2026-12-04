import base64
import hashlib
import io
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import default_workspace_id, password_hash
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


def _create_member(role: str):
    suffix = uuid.uuid4().hex[:8]
    login = f"{role}-mp-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        uid = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:l,:h,:a)"),
            {"l": login, "h": password_hash.hash(password), "a": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,:r,'all')"),
            {"p": ws_id, "u": uid, "r": role},
        )
    return {"id": uid, "login": login, "password": password}


def _login(login: str, password: str):
    c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    assert c.post("/api/login", json={"login": login, "password": password}).status_code == 200
    return c


def test_multi_provider_crud_switch_rbac_and_rerun(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "shadow")
    suffix = uuid.uuid4().hex[:6]
    admin = _create_member("admin")
    reader = _create_member("reader")
    p1_name = f"OpenAI 主力-{suffix}"
    p2_name = f"Claude Sonnet-{suffix}"

    # Operator cannot create/activate/delete global profiles
    assert (
        client.post(
            "/api/model-profiles",
            json={
                "name": f"OpAttempt-{suffix}",
                "provider_type": "openai",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4.1",
                "api_key": "sk-op-123456",
            },
        ).status_code
        == 403
    )

    with _login(admin["login"], admin["password"]) as ac:
        p1 = ac.post(
            "/api/model-profiles",
            json={
                "name": p1_name,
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
            "/api/model-profiles",
            json={
                "name": p2_name,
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
        act = ac.post(f"/api/model-profiles/{p2_id}/activate")
        assert act.status_code == 200
        assert act.json()["is_default"] is True

        listed = ac.get("/api/model-profiles").json()
        defaults = [item["id"] for item in listed if item["is_default"]]
        assert defaults == [p2_id]

    # Operator & reader can list non-sensitive profile metadata (no base_url / api_key_hint)
    with _login(reader["login"], reader["password"]) as rc:
        r_list = rc.get("/api/model-profiles")
        assert r_list.status_code == 200
        for item in r_list.json():
            assert "base_url" not in item
            assert "api_key_hint" not in item
            assert item["can_edit"] is False

    # Operator uploads a drawing explicitly choosing p1 instead of default p2
    batch_id = client.post("/api/batches", json={"request_key": f"mp-{uuid.uuid4().hex[:8]}"}).json()["id"]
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
                    tool_calls=[
                        ToolCall(
                            id="b1",
                            name="build_and_verify_cad",
                            arguments={
                                "code": "PRODUCT='MP1'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                                "part_number": f"MP-{cfg.protocol}",
                            },
                        )
                    ],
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
            "ok": True,
            "product": "MP1",
            "step_filename": "MP1.step",
            "html_filename": "MP1.html",
            "step_sha256": s_sha,
            "html_sha256": h_sha,
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {
                "step": "MP1.step",
                "html": "MP1.html",
                "step_sha256": s_sha,
                "solids": 1,
                "part_labels": {"P": "件"},
                "triangles_by_part": {"P": 12},
                "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
                "notes": [],
            },
            "elapsed_ms": 40,
        }

    st1 = claim("worker-mp-1", stage_id=stage_id)
    assert run_dynamic_stage(st1, client_factory=fake_factory, cad_executor=fake_cad) is True
    assert used_configs[-1] == (p1_name, "openai", "gpt-4.1", "sk-openai-secret-1111")
    d1 = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert d1["provider_name"] == p1_name
    assert d1["model_name"] == "gpt-4.1"

    # Now operator switches model and reruns the SAME task with Claude Sonnet (p2)
    rerun = client.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"profile_id": p2_id})
    assert rerun.status_code == 200, rerun.text
    st2 = claim("worker-mp-2", stage_id=stage_id)
    assert run_dynamic_stage(st2, client_factory=fake_factory, cad_executor=fake_cad) is True
    assert used_configs[-1] == (p2_name, "anthropic", "claude-sonnet-4-20250514", "sk-ant-secret-2222")
    d2 = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert d2["provider_name"] == p2_name
    assert d2["model_name"] == "claude-sonnet-4-20250514"
    assert d2["state"] == "published"


def test_reviewer_profile_activation_cross_family_and_worker_guard(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "shadow")
    suffix = uuid.uuid4().hex[:6]
    admin = _create_member("admin")
    reader = _create_member("reader")

    with _login(admin["login"], admin["password"]) as ac:
        gpt = ac.post(
            "/api/model-profiles",
            json={
                "name": f"MainGPT-{suffix}",
                "provider_type": "openai",
                "protocol": "openai",
                "base_url": "https://cdn.shuaiapi.com/v1",
                "model_name": "gpt-6.2-astra",
                "api_key": "sk-gpt-1111",
                "is_default": True,
            },
        )
        assert gpt.status_code == 200, gpt.text
        gpt_id = gpt.json()["id"]
        assert gpt.json()["model_family"] == "openai"
        assert gpt.json()["is_default_reviewer"] is False

        o4 = ac.post(
            "/api/model-profiles",
            json={
                "name": f"MiniGPT-{suffix}",
                "provider_type": "openai",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4.1",
                "api_key": "sk-gpt-2222",
                "is_default": False,
            },
        )
        assert o4.status_code == 200, o4.text
        o4_id = o4.json()["id"]

        ds = ac.post(
            "/api/model-profiles",
            json={
                "name": f"DeepSeekRev-{suffix}",
                "provider_type": "deepseek",
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-flash",
                "api_key": "sk-ds-3333",
                "is_default": False,
            },
        )
        assert ds.status_code == 200, ds.text
        ds_id = ds.json()["id"]
        assert ds.json()["model_family"] == "deepseek"

        unk = ac.post(
            "/api/model-profiles",
            json={
                "name": f"PrivateCustom-{suffix}",
                "provider_type": "custom",
                "protocol": "openai",
                "base_url": "https://relay.example.com/v1",
                "model_name": "my-private-model",
                "api_key": "sk-unk-4444",
                "is_default": False,
            },
        )
        assert unk.status_code == 200, unk.text
        unk_id = unk.json()["id"]
        assert unk.json()["model_family"] == "unknown"

        # Non-admin blocked from reviewer management endpoints
        assert client.post(f"/api/model-profiles/{ds_id}/activate-reviewer").status_code == 403
        assert client.delete("/api/model-profiles/default-reviewer").status_code == 403
        with _login(reader["login"], reader["password"]) as rc:
            assert rc.post(f"/api/model-profiles/{ds_id}/activate-reviewer").status_code == 403
            r_cfg = rc.get("/api/model-config").json()
            assert "base_url" not in r_cfg

        # Setting same-family o4 as default reviewer succeeds for transition, but surfaces conflict warning
        act_same = ac.post(f"/api/model-profiles/{o4_id}/activate-reviewer")
        assert act_same.status_code == 200, act_same.text
        assert act_same.json()["is_default_reviewer"] is True
        cfg_warn = ac.get("/api/model-config").json()
        assert cfg_warn["model_family"] == "openai"
        assert cfg_warn["default_reviewer"]["profile_id"] == o4_id
        assert cfg_warn["default_reviewer"]["cross_family_ok"] is False

        # Implicit upload while default reviewer is same-family must fail 422
        b1 = ac.post("/api/batches", json={"request_key": f"rev-conflict-{suffix}"}).json()["id"]
        r_conflict = ac.post(
            f"/api/batches/{b1}/files",
            data={"client_file_key": "f-conflict", "workflow": "dynamic"},
            files={"file": ("part.png", _make_png(), "image/png")},
        )
        assert r_conflict.status_code == 422, r_conflict.text

        # Explicit disable_reviewer=true bypasses conflict cleanly and leaves reviewer empty
        r_disabled = ac.post(
            f"/api/batches/{b1}/files",
            data={"client_file_key": "f-disabled", "workflow": "dynamic", "disable_reviewer": "true"},
            files={"file": ("part.png", _make_png(), "image/png")},
        )
        assert r_disabled.status_code == 202, r_disabled.text
        d_dis = ac.get(f"/api/tasks/{r_disabled.json()['task_id']}/dynamic").json()
        assert d_dis["reviewer_profile_id"] is None
        assert d_dis["reviewer_model_name"] is None
        assert d_dis["reviewer_model_family"] is None

        # Switching default reviewer to DeepSeek clears o4 (mutually exclusive) and turns cross_family_ok=True
        act_ds = ac.post(f"/api/model-profiles/{ds_id}/activate-reviewer")
        assert act_ds.status_code == 200
        assert act_ds.json()["is_default_reviewer"] is True
        all_p = {p["id"]: p for p in ac.get("/api/model-profiles").json()}
        assert all_p[o4_id]["is_default_reviewer"] is False
        assert all_p[ds_id]["is_default_reviewer"] is True
        cfg_ok = ac.get("/api/model-config").json()
        assert cfg_ok["default_reviewer"]["cross_family_ok"] is True
        assert cfg_ok["default_reviewer"]["model_family"] == "deepseek"

        # Disabling default reviewer clears its is_default_reviewer flag automatically
        dis_ds = ac.put(
            f"/api/model-profiles/{ds_id}",
            json={
                "name": f"DeepSeekRev-{suffix}",
                "provider_type": "deepseek",
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-flash",
                "is_default": False,
                "is_default_reviewer": True,
                "enabled": False,
            },
        )
        assert dis_ds.status_code == 200
        assert dis_ds.json()["is_default_reviewer"] is False
        assert ac.get("/api/model-config").json()["default_reviewer"] is None

        # Re-activate ds as default reviewer, then test DELETE /default-reviewer clears it
        assert ac.post(f"/api/model-profiles/{ds_id}/activate-reviewer").status_code == 200
        cleared = ac.delete("/api/model-profiles/default-reviewer")
        assert cleared.status_code == 200
        assert ac.get("/api/model-config").json()["default_reviewer"] is None

        # Re-activate ds as default reviewer for implicit operator upload + rerun checks
        assert ac.post(f"/api/model-profiles/{ds_id}/activate-reviewer").status_code == 200

        # Explicit same-family / unknown rejected 422 on upload
        assert (
            ac.post(
                f"/api/batches/{b1}/files",
                data={"client_file_key": "f-same-exp", "workflow": "dynamic", "profile_id": str(gpt_id), "reviewer_profile_id": str(o4_id)},
                files={"file": ("part.png", _make_png(), "image/png")},
            ).status_code
            == 422
        )
        assert (
            ac.post(
                f"/api/batches/{b1}/files",
                data={"client_file_key": "f-unk-exp", "workflow": "dynamic", "profile_id": str(gpt_id), "reviewer_profile_id": str(unk_id)},
                files={"file": ("part.png", _make_png(), "image/png")},
            ).status_code
            == 422
        )

    # Operator upload without reviewer_profile_id automatically inherits default reviewer (ds)
    b_op = client.post("/api/batches", json={"request_key": f"rev-op-{suffix}"}).json()["id"]
    up_op = client.post(
        f"/api/batches/{b_op}/files",
        data={"client_file_key": "f-op-inherit", "workflow": "dynamic"},
        files={"file": ("part.png", _make_png(), "image/png")},
    )
    assert up_op.status_code == 202, up_op.text
    tid = up_op.json()["task_id"]
    sid = up_op.json()["stage_id"]
    det = client.get(f"/api/tasks/{tid}/dynamic").json()
    assert det["model_family"] == "openai" or det["model_family"] is None  # populated after worker or before if resolved
    assert det["reviewer_profile_id"] == ds_id
    assert det["reviewer_provider_name"] == f"DeepSeekRev-{suffix}"
    assert det["reviewer_model_protocol"] == "anthropic"
    assert det["reviewer_model_name"] == "deepseek-flash"
    assert det["reviewer_model_family"] == "deepseek"

    # Same-family rerun fails 422; clear_reviewer succeeds; cross-family rerun succeeds
    with _login(admin["login"], admin["password"]) as ac:
        assert ac.post(f"/api/tasks/{tid}/dynamic/rerun", json={"profile_id": gpt_id, "reviewer_profile_id": o4_id}).status_code == 422
        assert ac.post(f"/api/tasks/{tid}/dynamic/rerun", json={"profile_id": gpt_id, "clear_reviewer": True}).status_code == 200
        det_clr = ac.get(f"/api/tasks/{tid}/dynamic").json()
        assert det_clr["reviewer_profile_id"] is None
        assert det_clr["reviewer_model_name"] is None
        assert ac.post(f"/api/tasks/{tid}/dynamic/rerun", json={"profile_id": gpt_id, "reviewer_profile_id": ds_id}).status_code == 200

        # Deleting a non-bound profile? Wait: test deleting default reviewer clears flag and does NOT auto-promote same-family o4
        # First verify queued task fails in Worker if reviewer profile is tampered to same-family while queued
        tamper = ac.put(
            f"/api/model-profiles/{ds_id}",
            json={
                "name": f"DeepSeekRev-{suffix}",
                "provider_type": "openai",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4.1",
                "is_default": False,
                "is_default_reviewer": True,
                "enabled": True,
            },
        )
        assert tamper.status_code == 200

    called_llm = []

    def fail_if_called(cfg):
        called_llm.append(cfg)
        raise AssertionError("Worker must reject same-family reviewer BEFORE invoking LLM")

    st = claim("worker-guard-1", stage_id=sid)
    assert st is not None
    assert run_dynamic_stage(st, client_factory=fail_if_called, cad_executor=lambda c: {"ok": False}) is True
    assert called_llm == []
    det_fail = client.get(f"/api/tasks/{tid}/dynamic").json()
    assert det_fail["state"] == "failed"
    assert "同源" in (det_fail["error_text"] or "")

    # Restore DeepSeek reviewer -> rerun succeeds and snapshots reviewer metadata alongside modeling metadata
    with _login(admin["login"], admin["password"]) as ac:
        assert (
            ac.put(
                f"/api/model-profiles/{ds_id}",
                json={
                    "name": f"DeepSeekRev-{suffix}",
                    "provider_type": "deepseek",
                    "protocol": "anthropic",
                    "base_url": "https://api.deepseek.com/anthropic",
                    "model_name": "deepseek-flash",
                    "is_default": False,
                    "is_default_reviewer": True,
                    "enabled": True,
                },
            ).status_code
            == 200
        )
        assert ac.post(f"/api/tasks/{tid}/dynamic/rerun", json={"profile_id": gpt_id, "reviewer_profile_id": ds_id}).status_code == 200

    def _ok_cad(code):
        step = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
        html = b"<html><body>3D</body></html>"
        return {
            "ok": True,
            "product": "MP-REV",
            "step_filename": "MP-REV.step",
            "html_filename": "MP-REV.html",
            "step_sha256": hashlib.sha256(step).hexdigest(),
            "html_sha256": hashlib.sha256(html).hexdigest(),
            "step_b64": base64.b64encode(step).decode(),
            "html_b64": base64.b64encode(html).decode(),
            "validation": {
                "step": "MP-REV.step",
                "html": "MP-REV.html",
                "step_sha256": hashlib.sha256(step).hexdigest(),
                "solids": 1,
                "part_labels": {"housing": "壳体"},
                "triangles_by_part": {"housing": 12},
                "checks": [{"label": "L", "expected": 10, "measured": 10.0, "tolerance": 0.1}],
                "notes": [],
            },
            "elapsed_ms": 30,
        }

    def _ok_client_factory(cfg):
        class _Client:
            def create_turn(self, **kwargs):
                return ModelTurn(
                    text="done",
                    thinking="",
                    tool_calls=[
                        ToolCall(
                            id="b_rev",
                            name="build_and_verify_cad",
                            arguments={"code": "PRODUCT='MP-REV'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass", "part_number": "MP-REV"},
                        )
                    ],
                    stop_reason="tool_use",
                    actual_model=cfg.model_name,
                    request_id="req-rev",
                    response_id="res-rev",
                    usage={"input_tokens": 50, "output_tokens": 20, "cache_read_input_tokens": 0},
                    elapsed_ms=20,
                    raw_assistant={"role": "assistant", "content": []},
                )

        return _Client()

    st2 = claim("worker-guard-2", stage_id=sid)
    assert st2 is not None
    assert run_dynamic_stage(st2, client_factory=_ok_client_factory, cad_executor=_ok_cad) is True
    det_done = client.get(f"/api/tasks/{tid}/dynamic").json()
    assert det_done["state"] == "published"
    assert det_done["model_name"] == "gpt-6.2-astra"
    assert det_done["model_family"] == "openai"
    assert det_done["reviewer_provider_name"] == f"DeepSeekRev-{suffix}"
    assert det_done["reviewer_model_name"] == "deepseek-flash"
    assert det_done["reviewer_model_family"] == "deepseek"

    # Deleting default reviewer sets dynamic_run.reviewer_profile_id=NULL while preserving snapshot text,
    # and does NOT auto-promote remaining same-family profile (o4)
    with _login(admin["login"], admin["password"]) as ac:
        assert ac.delete(f"/api/model-profiles/{ds_id}").status_code == 200
        assert ac.get("/api/model-config").json()["default_reviewer"] is None
    det_after_del = client.get(f"/api/tasks/{tid}/dynamic").json()
    assert det_after_del["reviewer_profile_id"] is None
    assert det_after_del["reviewer_provider_name"] == f"DeepSeekRev-{suffix}"
    assert det_after_del["reviewer_model_name"] == "deepseek-flash"
    assert det_after_del["reviewer_model_family"] == "deepseek"


def test_create_and_update_default_reviewer_require_explicit_api_key_even_with_env_fallback(
    account, client, monkeypatch
):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-fallback-only")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "gpt-env")

    admin = _create_member("admin")
    suffix = uuid.uuid4().hex[:6]

    with _login(admin["login"], admin["password"]) as ac:
        res_create = ac.post(
            "/api/model-profiles",
            json={
                "name": f"EnvOnlyRev-{suffix}",
                "provider_type": "anthropic",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "model_name": "claude-sonnet-4",
                "is_default_reviewer": True,
                "enabled": True,
            },
        )
        assert res_create.status_code == 422, res_create.text

        res_plain = ac.post(
            "/api/model-profiles",
            json={
                "name": f"EnvOnlyPlain-{suffix}",
                "provider_type": "anthropic",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "model_name": "claude-sonnet-4",
                "is_default_reviewer": False,
                "enabled": True,
            },
        )
        assert res_plain.status_code == 200, res_plain.text
        pid = res_plain.json()["id"]

        res_upd = ac.put(
            f"/api/model-profiles/{pid}",
            json={
                "name": f"EnvOnlyPlain-{suffix}",
                "provider_type": "anthropic",
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "model_name": "claude-sonnet-4",
                "is_default_reviewer": True,
                "enabled": True,
            },
        )
        assert res_upd.status_code == 422, res_upd.text

