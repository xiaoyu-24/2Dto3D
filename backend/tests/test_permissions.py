import base64
import hashlib
import io
import os
from unittest import mock
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import DEFAULT_INITIAL_PASSWORD, default_workspace_id, password_hash
from app.db import engine
from app.deepseek_client import ModelTurn, ToolCall
from app.dynamic_work import run_dynamic_stage
from app.main import app
from app.queue import claim


def _make_png(color=(230, 238, 246)) -> bytes:
    img = Image.new("RGB", (240, 180), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _login(login: str, password: str) -> TestClient:
    c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    res = c.post("/api/login", json={"login": login, "password": password})
    assert res.status_code == 200, res.text
    return c


def _make_global_admin():
    login = f"sysadmin-{uuid.uuid4().hex[:8]}"
    pwd = "Strong-SysAdmin-2026!"
    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        uid = conn.execute(
            text(
                "INSERT INTO app_user (login, display_name, password_hash, is_admin, must_change_password, is_active) "
                "VALUES (:l, '管理员', :h, TRUE, FALSE, TRUE)"
            ),
            {"l": login, "h": password_hash.hash(pwd)},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id, user_id, role, view_scope) VALUES (:p, :u, 'admin', 'all')"),
            {"p": ws_id, "u": uid},
        )
    return {"id": uid, "login": login, "password": pwd}


def _upload_and_publish_dynamic(client: TestClient, part_number: str, filename: str, *, is_eval: bool = False):
    batch = client.post("/api/batches", json={"request_key": f"b-{uuid.uuid4().hex[:10]}", "is_eval": is_eval})
    assert batch.status_code == 200, batch.text
    batch_id = batch.json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": f"f-{uuid.uuid4().hex[:8]}", "workflow": "dynamic"},
        files={"file": (filename, _make_png(), "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id = up.json()["task_id"]
    stage_id = up.json()["stage_id"]

    class FakeClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text="ok",
                thinking="ok",
                tool_calls=[
                    ToolCall(
                        id="b1",
                        name="build_and_verify_cad",
                        arguments={"code": f"PRODUCT='{part_number}'", "part_number": part_number, "title": part_number},
                    )
                ],
                stop_reason="tool_use",
                actual_model="deepseek-vl-test",
                request_id="req-1",
                response_id="res-1",
                usage={"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0},
                elapsed_ms=50,
                raw_assistant={"role": "assistant", "content": []},
            )

    step_bytes = f"ISO-10303-21;\n/* {part_number} */\nEND-ISO-10303-21;\n".encode()
    html_bytes = f"<!doctype html><html><body>{part_number}</body></html>".encode()
    step_sha = hashlib.sha256(step_bytes).hexdigest()
    html_sha = hashlib.sha256(html_bytes).hexdigest()

    def fake_cad(code: str):
        return {
            "ok": True,
            "product": part_number,
            "step_filename": f"{part_number}.step",
            "html_filename": f"{part_number}.html",
            "step_sha256": step_sha,
            "html_sha256": html_sha,
            "step_b64": base64.b64encode(step_bytes).decode(),
            "html_b64": base64.b64encode(html_bytes).decode(),
            "validation": {
                "step": f"{part_number}.step",
                "html": f"{part_number}.html",
                "step_sha256": step_sha,
                "solids": 1,
                "part_labels": {"Body": "本体"},
                "triangles_by_part": {"Body": 100},
                "checks": [{"label": "长度 (mm)", "expected": 10, "measured": 10.0, "tolerance": 0.01}],
                "notes": [],
            },
            "elapsed_ms": 80,
        }

    stage = claim("perm-worker", stage_id=stage_id)
    assert stage is not None
    with mock.patch.dict(os.environ, {"READING_PIPELINE_MODE": "shadow"}):
        assert run_dynamic_stage(stage, client_factory=lambda cfg: FakeClient(), cad_executor=fake_cad) is True
    detail = client.get(f"/api/tasks/{task_id}/dynamic").json()
    return {"batch_id": batch_id, "task_id": task_id, "version_id": detail["version"]["id"]}


def test_admin_creates_user_forces_password_change_and_manages_global_roles(account):
    sys_admin = _make_global_admin()

    with _login(sys_admin["login"], sys_admin["password"]) as admin_c:
        me_admin = admin_c.get("/api/me").json()
        assert me_admin["role"] == "admin"
        assert me_admin["view_scope"] == "all"
        assert me_admin["is_admin"] is True

        # Multi-project endpoints are decommissioned (410 Gone negative regression)
        assert admin_c.get("/api/projects").status_code == 410
        assert admin_c.post("/api/projects", json={"name": "不允许新建"}).status_code == 410
        assert admin_c.patch("/api/projects/1", json={"name": "不允许改名"}).status_code == 410
        assert admin_c.get("/api/admin/projects").status_code == 410
        assert admin_c.get("/api/projects/1/members").status_code == 410
        assert admin_c.put("/api/projects/1/members/1", json={"role": "operator", "view_scope": "all"}).status_code == 410
        assert admin_c.delete("/api/projects/1/members/1").status_code == 410

        new_login = f"alice-{uuid.uuid4().hex[:6]}"
        created = admin_c.post(
            "/api/admin/users",
            json={
                "login": new_login,
                "display_name": "爱丽丝",
                "role": "operator",
                "view_scope": "own",
            },
        )
        assert created.status_code == 201, created.text
        cbody = created.json()
        assert cbody["must_change_password"] is True
        assert cbody["initial_password"] == DEFAULT_INITIAL_PASSWORD
        assert cbody["role"] == "operator"
        assert cbody["view_scope"] == "own"
        assert cbody["is_admin"] is False
        alice_id = cbody["id"]

        listed = admin_c.get("/api/admin/users").json()
        alice_row = next(u for u in listed if u["id"] == alice_id)
        assert "projects" not in alice_row
        assert alice_row["role"] == "operator" and alice_row["view_scope"] == "own"

        # Duplicate login rejected
        dup = admin_c.post("/api/admin/users", json={"login": new_login})
        assert dup.status_code == 409

        # Promote to admin (forces view_scope='all') & demote back
        promoted = admin_c.patch(f"/api/admin/users/{alice_id}", json={"role": "admin"})
        assert promoted.status_code == 200
        assert promoted.json()["is_admin"] is True
        assert promoted.json()["role"] == "admin"
        assert promoted.json()["view_scope"] == "all"

        demoted = admin_c.patch(f"/api/admin/users/{alice_id}", json={"role": "operator", "view_scope": "own"})
        assert demoted.status_code == 200
        assert demoted.json()["is_admin"] is False
        assert demoted.json()["role"] == "operator"
        assert demoted.json()["view_scope"] == "own"

        # Cannot deactivate or demote self / last admin
        assert admin_c.patch(f"/api/admin/users/{sys_admin['id']}", json={"is_active": False}).status_code == 409
        assert admin_c.patch(f"/api/admin/users/{sys_admin['id']}", json={"role": "operator"}).status_code == 409

        # With a second active admin, one admin may demote & restore the other cleanly
        admin2 = _make_global_admin()
        try:
            with _login(admin2["login"], admin2["password"]) as admin2_c:
                assert admin2_c.patch(f"/api/admin/users/{sys_admin['id']}", json={"role": "operator"}).status_code == 200
                assert admin2_c.patch(f"/api/admin/users/{sys_admin['id']}", json={"role": "admin"}).status_code == 200
            assert admin_c.patch(f"/api/admin/users/{admin2['id']}", json={"is_active": False}).status_code == 200
        finally:
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE app_user SET is_active=FALSE, is_admin=FALSE WHERE id=:id"),
                    {"id": admin2["id"]},
                )

    # Alice logs in with initial password 888888 -> must change password before calling business APIs
    with _login(new_login, "888888") as alice_c:
        me = alice_c.get("/api/me")
        assert me.status_code == 200
        assert me.json()["must_change_password"] is True
        assert me.json()["role"] == "operator"
        assert me.json()["view_scope"] == "own"

        # Blocked on all business routes until password changed
        assert alice_c.get("/api/batches").status_code == 403
        assert alice_c.get("/api/versions").status_code == 403
        assert alice_c.get("/api/model-profiles").status_code == 403

        # Reject weak or default password (no old_password required during forced first-login change)
        assert alice_c.post("/api/me/password", json={"new_password": "1234567"}).status_code == 422
        assert alice_c.post("/api/me/password", json={"new_password": "888888"}).status_code == 422

        # Change password without old_password -> now unlocked & immediately usable in global workspace
        changed = alice_c.post("/api/me/password", json={"new_password": "Alice-New-2026"})
        assert changed.status_code == 200, changed.text
        assert changed.json()["must_change_password"] is False
        assert changed.json()["role"] == "operator"
        assert changed.json()["view_scope"] == "own"

        # Once must_change_password is False, voluntary password change MUST still require valid old_password
        assert alice_c.post("/api/me/password", json={"new_password": "Alice-Second-2026"}).status_code == 422
        assert alice_c.post("/api/me/password", json={"old_password": "wrong-password", "new_password": "Alice-Second-2026"}).status_code == 400
        voluntary = alice_c.post("/api/me/password", json={"old_password": "Alice-New-2026", "new_password": "Alice-Second-2026"})
        assert voluntary.status_code == 200, voluntary.text

        assert alice_c.get("/api/batches").status_code == 200
        # Non-admin cannot access admin user list or create projects
        assert alice_c.get("/api/admin/users").status_code == 403
        assert alice_c.post("/api/projects", json={"name": "非法项目"}).status_code == 410

    # Admin resets password -> forces 888888 login + must_change_password again; deactivation blocks login
    with _login(sys_admin["login"], sys_admin["password"]) as admin_c:
        rst = admin_c.post(f"/api/admin/users/{alice_id}/reset-password")
        assert rst.status_code == 200
        assert rst.json()["initial_password"] == "888888"

        dis = admin_c.patch(f"/api/admin/users/{alice_id}", json={"is_active": False})
        assert dis.status_code == 200 and dis.json()["is_active"] is False

    blocked = TestClient(app, headers={"X-Requested-With": "drawing-web"}).post(
        "/api/login", json={"login": new_login, "password": "888888"}
    )
    assert blocked.status_code == 403


def test_global_permissions_view_scope_own_vs_all_delete_and_is_eval(account):
    sys_admin = _make_global_admin()

    with _login(sys_admin["login"], sys_admin["password"]) as admin_c:
        mc = admin_c.put(
            "/api/model-config",
            json={
                "protocol": "anthropic",
                "base_url": "https://api.deepseek.com/anthropic",
                "model_name": "deepseek-vl-test",
                "api_key": "sk-perm-test-123456",
            },
        )
        assert mc.status_code == 200, mc.text

        def make_active_user(prefix: str, role: str, scope: str):
            u_login = f"{prefix}-{uuid.uuid4().hex[:6]}"
            r = admin_c.post(
                "/api/admin/users",
                json={
                    "login": u_login,
                    "display_name": prefix,
                    "role": role,
                    "view_scope": scope,
                },
            )
            assert r.status_code == 201, r.text
            uid = r.json()["id"]
            with _login(u_login, "888888") as uc:
                assert uc.post("/api/me/password", json={"old_password": "888888", "new_password": f"{prefix}-Pass-2026"}).status_code == 200
            return {"id": uid, "login": u_login, "password": f"{prefix}-Pass-2026"}

        u_own = make_active_user("opown", "operator", "own")
        u_all = make_active_user("opall", "operator", "all")
        u_read = make_active_user("rdall", "reader", "all")
        u_read_own = make_active_user("rdown", "reader", "own")

        # Admin uploads normal model A and eval model E
        item_admin = _upload_and_publish_dynamic(admin_c, "PART-ADMIN", "admin.png", is_eval=False)
        item_eval = _upload_and_publish_dynamic(admin_c, "PART-EVAL", "eval.png", is_eval=True)

        # Default lists hide is_eval=True; include_eval=true shows both; eval_only=true shows only eval
        def_batches = {b["id"]: b for b in admin_c.get("/api/batches").json()}
        assert item_admin["batch_id"] in def_batches
        assert item_eval["batch_id"] not in def_batches
        assert def_batches[item_admin["batch_id"]]["is_eval"] is False

        inc_batches = {b["id"]: b for b in admin_c.get("/api/batches?include_eval=true").json()}
        assert item_admin["batch_id"] in inc_batches and item_eval["batch_id"] in inc_batches
        assert inc_batches[item_eval["batch_id"]]["is_eval"] is True

        only_batches = {b["id"] for b in admin_c.get("/api/batches?eval_only=true").json()}
        assert item_eval["batch_id"] in only_batches and item_admin["batch_id"] not in only_batches

        def_vers = {v["id"]: v for v in admin_c.get("/api/versions").json()}
        assert item_admin["version_id"] in def_vers and item_eval["version_id"] not in def_vers
        inc_vers = {v["id"]: v for v in admin_c.get("/api/versions?include_eval=true").json()}
        assert item_admin["version_id"] in inc_vers and item_eval["version_id"] in inc_vers
        assert inc_vers[item_eval["version_id"]]["is_eval"] is True
        only_vers = {v["id"] for v in admin_c.get("/api/versions?eval_only=true").json()}
        assert item_eval["version_id"] in only_vers and item_admin["version_id"] not in only_vers

        # Invalid project_id in legacy compatibility routes returns 404
        assert admin_c.get("/api/projects/99999/batches").status_code == 404
        assert admin_c.get("/api/projects/99999/versions").status_code == 404

    with _login(u_own["login"], u_own["password"]) as c_own:
        item_own = _upload_and_publish_dynamic(c_own, "PART-OWN", "own.png")

        # u_own ONLY sees own batches & versions
        own_batches = [b["id"] for b in c_own.get("/api/batches").json()]
        assert own_batches == [item_own["batch_id"]]
        own_versions = [v["id"] for v in c_own.get("/api/versions").json()]
        assert own_versions == [item_own["version_id"]]

        # u_own CANNOT access admin's batch, task, dynamic detail, drawing, preview, download, zip, or delete
        assert c_own.get(f"/api/batches/{item_admin['batch_id']}").status_code == 404
        assert c_own.get(f"/api/tasks/{item_admin['task_id']}").status_code == 404
        assert c_own.get(f"/api/tasks/{item_admin['task_id']}/dynamic").status_code == 404
        assert c_own.get(f"/api/tasks/{item_admin['task_id']}/dynamic/images/page-1").status_code == 404
        assert c_own.get(f"/api/versions/{item_admin['version_id']}").status_code == 404
        assert c_own.get(f"/api/versions/{item_admin['version_id']}/drawing").status_code == 404
        assert c_own.get(f"/api/artifacts/{item_admin['version_id']}-html/preview").status_code == 404
        assert c_own.get(f"/api/artifacts/{item_admin['version_id']}-step/download").status_code == 404
        assert c_own.post("/api/zip", json={"version_ids": [item_admin["version_id"]]}).status_code == 404
        assert c_own.delete(f"/api/tasks/{item_admin['task_id']}").status_code == 404
        assert c_own.delete(f"/api/versions/{item_admin['version_id']}").status_code == 404

        # u_own CAN view/preview/download/zip own artifacts
        assert c_own.get(f"/api/artifacts/{item_own['version_id']}-html/preview").status_code == 200
        assert c_own.get(f"/api/versions/{item_own['version_id']}/drawing").status_code == 200
        assert c_own.post("/api/zip", json={"version_ids": [item_own["version_id"]]}).status_code == 200

    with _login(u_all["login"], u_all["password"]) as c_all:
        # u_all (operator + all) sees BOTH models & can preview/download both
        all_versions = {v["id"] for v in c_all.get("/api/versions").json()}
        assert {item_admin["version_id"], item_own["version_id"]}.issubset(all_versions)
        assert c_all.get(f"/api/artifacts/{item_admin['version_id']}-html/preview").status_code == 200
        assert c_all.get(f"/api/artifacts/{item_own['version_id']}-html/preview").status_code == 200

        # u_all CANNOT delete someone else's task or version (403)
        assert c_all.delete(f"/api/tasks/{item_admin['task_id']}").status_code == 403
        assert c_all.delete(f"/api/versions/{item_own['version_id']}").status_code == 403

        # u_all CAN upload and delete their own version
        item_all = _upload_and_publish_dynamic(c_all, "PART-ALL", "all.png")
        assert c_all.delete(f"/api/versions/{item_all['version_id']}").status_code == 200

    with _login(u_read["login"], u_read["password"]) as c_read:
        # Reader sees both, can preview/download, cannot create batch or delete
        read_versions = {v["id"] for v in c_read.get("/api/versions").json()}
        assert {item_admin["version_id"], item_own["version_id"]}.issubset(read_versions)
        assert c_read.get(f"/api/artifacts/{item_admin['version_id']}-html/preview").status_code == 200
        assert c_read.post("/api/batches", json={"request_key": "rd-nope"}).status_code == 403
        assert c_read.delete(f"/api/versions/{item_own['version_id']}").status_code == 403

    with _login(u_read_own["login"], u_read_own["password"]) as c_rdown:
        # Reader with scope='own' sees nothing from others and cannot write
        assert c_rdown.get("/api/batches").json() == []
        assert c_rdown.get("/api/versions").json() == []
        assert c_rdown.get(f"/api/versions/{item_admin['version_id']}").status_code == 404
        assert c_rdown.post("/api/batches", json={"request_key": "rdo-nope"}).status_code == 403

    # Admin CAN delete u_own's version & update global user role/scope (but cannot demote last admin)
    with _login(sys_admin["login"], sys_admin["password"]) as admin_c:
        assert admin_c.delete(f"/api/versions/{item_own['version_id']}").status_code == 200
        upd = admin_c.patch(f"/api/admin/users/{u_own['id']}", json={"role": "operator", "view_scope": "all"})
        assert upd.status_code == 200 and upd.json()["view_scope"] == "all"
