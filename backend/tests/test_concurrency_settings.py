import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import default_workspace_id, password_hash
from app.db import engine, one
from app.ingest import accept_file, create_batch
from app.main import app
from app.queue import claim


def _make_user(role: str, view_scope: str = "all"):
    login = f"{role}-{uuid.uuid4().hex[:8]}"
    pwd = "Strong-Concurrency-2026!"
    is_admin = role == "admin"
    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        uid = conn.execute(
            text(
                "INSERT INTO app_user (login, display_name, password_hash, is_admin, must_change_password, is_active) "
                "VALUES (:l, :n, :h, :a, FALSE, TRUE)"
            ),
            {"l": login, "n": role, "h": password_hash.hash(pwd), "a": is_admin},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id, user_id, role, view_scope) VALUES (:p, :u, :r, :s)"),
            {"p": ws_id, "u": uid, "r": role, "s": "all" if is_admin else view_scope},
        )
    return {"id": int(uid), "login": login, "password": pwd, "project": ws_id}


def _login(login: str, password: str, *, include_csrf: bool = True) -> TestClient:
    headers = {"X-Requested-With": "drawing-web"} if include_csrf else {}
    c = TestClient(app, headers=headers)
    res = c.post(
        "/api/login",
        json={"login": login, "password": password},
        headers={"X-Requested-With": "drawing-web"},
    )
    assert res.status_code == 200, res.text
    return c


def test_concurrency_settings_permissions_validation_and_csrf(account, monkeypatch):
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "3")

    admin = _make_user("admin")
    operator = _make_user("operator")
    reader = _make_user("reader")

    admin_client = _login(admin["login"], admin["password"])
    op_client = _login(operator["login"], operator["password"])
    reader_client = _login(reader["login"], reader["password"])
    no_csrf_admin = _login(admin["login"], admin["password"], include_csrf=False)

    # Admin can GET
    res = admin_client.get("/api/admin/settings/concurrency")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["max_concurrent_tasks"] == 2
    assert data["limit"] == 3
    assert data["running"] == 0
    assert data["queued"] == 0
    assert data["updated_at"] is not None

    # Operator and reader are forbidden on GET & PUT
    for forbidden_client in (op_client, reader_client):
        assert forbidden_client.get("/api/admin/settings/concurrency").status_code == 403
        assert forbidden_client.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 1}).status_code == 403

    # Missing X-Requested-With on PUT is rejected with 403
    missing_csrf = no_csrf_admin.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 1})
    assert missing_csrf.status_code == 403

    # Validation: 0, 17, or > limit (4 > 3) return 422
    assert admin_client.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 0}).status_code == 422
    assert admin_client.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 17}).status_code == 422
    over_limit = admin_client.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 4})
    assert over_limit.status_code == 422
    assert "3" in over_limit.json()["detail"]


def test_concurrency_settings_put_persists_updated_by_and_reports_running_and_queued_counts(account, m12, monkeypatch):
    monkeypatch.setenv("TASK_CONCURRENCY_LIMIT", "4")
    admin = _make_user("admin")
    admin_client = _login(admin["login"], admin["password"])

    # Update concurrency setting to 3
    put_res = admin_client.put("/api/admin/settings/concurrency", json={"max_concurrent_tasks": 3})
    assert put_res.status_code == 200, put_res.text
    assert put_res.json()["max_concurrent_tasks"] == 3
    assert put_res.json()["limit"] == 4

    # Subsequent GET reflects new value and DB stores updated_by
    get_res = admin_client.get("/api/admin/settings/concurrency")
    assert get_res.status_code == 200
    assert get_res.json()["max_concurrent_tasks"] == 3
    with engine.connect() as conn:
        row = one(conn, "SELECT max_concurrent_tasks, updated_by FROM platform_setting WHERE id=1")
    assert int(row["max_concurrent_tasks"]) == 3
    assert int(row["updated_by"]) == admin["id"]

    # Enqueue normal + eval tasks and set varied states to verify exact running/queued counts
    normal_batch = create_batch(admin["project"], admin["id"], uuid.uuid4().hex, is_eval=False)
    eval_batch = create_batch(admin["project"], admin["id"], uuid.uuid4().hex, is_eval=True)
    r_running = accept_file(normal_batch["id"], admin["id"], "f1", "a.pdf", m12)
    r_eval_running = accept_file(eval_batch["id"], admin["id"], "f2", "b.pdf", m12)
    r_expired = accept_file(normal_batch["id"], admin["id"], "f3", "c.pdf", m12)
    r_waiting = accept_file(normal_batch["id"], admin["id"], "f4", "d.pdf", m12)
    r_queued = accept_file(normal_batch["id"], admin["id"], "f5", "e.pdf", m12)
    r_eval_queued = accept_file(eval_batch["id"], admin["id"], "f6", "f.pdf", m12)

    assert claim("w1", stage_id=r_running["stage_id"]) is not None
    assert claim("w2", stage_id=r_eval_running["stage_id"]) is not None
    assert claim("w3", stage_id=r_expired["stage_id"]) is not None
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE task_stage SET lease_until=DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 5 SECOND) WHERE id=:id"),
            {"id": r_expired["stage_id"]},
        )
        conn.execute(
            text("UPDATE task_stage SET state='waiting', lease_until=NULL WHERE id=:id"),
            {"id": r_waiting["stage_id"]},
        )

    counts = admin_client.get("/api/admin/settings/concurrency").json()
    # running: r_running + r_eval_running = 2 (r_expired is expired, r_waiting is waiting)
    assert counts["running"] == 2
    # queued: r_queued + r_eval_queued = 2
    assert counts["queued"] == 2
