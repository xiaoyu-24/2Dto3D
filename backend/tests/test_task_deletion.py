import base64
import hashlib
import io
import os
from unittest import mock
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import password_hash
from app.bootstrap import main as run_bootstrap
from app.db import engine, one, rows
from app.deepseek_client import ModelTurn, ToolCall
from app.dynamic_work import run_dynamic_stage
from app.main import app
from app.queue import claim


def _make_png(color=(230, 238, 235)) -> bytes:
    img = Image.new("RGB", (280, 200), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_member(project_id: int, role: str):
    suffix = uuid.uuid4().hex[:8]
    login = f"{role}-del-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        uid = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:l,:h,:a)"),
            {"l": login, "h": password_hash.hash(password), "a": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,:r,'all')"),
            {"p": project_id, "u": uid, "r": role},
        )
    return {"id": uid, "login": login, "password": password}


def _login(login: str, password: str):
    c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    assert c.post("/api/login", json={"login": login, "password": password}).status_code == 200
    return c


def _setup_provider(project_id: int) -> int:
    admin = _create_member(project_id, "admin")
    pname = f"自定义视觉模型-{uuid.uuid4().hex[:6]}"
    with _login(admin["login"], admin["password"]) as ac:
        res = ac.post(
            "/api/model-profiles",
            json={
                "name": pname,
                "provider_type": "custom",
                "protocol": "openai",
                "base_url": "https://example.invalid/v1",
                "model_name": "vision-cad-v1",
                "api_key": "sk-custom-persist-9999",
                "is_default": True,
            },
        )
        assert res.status_code == 200, res.text
        return res.json()["id"]


def _publish_dynamic_task(client: TestClient, project_id: int, png_bytes: bytes, part_tag: str):
    batch_res = client.post("/api/batches", json={"request_key": f"del-{uuid.uuid4().hex[:8]}"})
    assert batch_res.status_code == 200
    batch_id = batch_res.json()["id"]

    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": f"key-{uuid.uuid4().hex[:8]}", "workflow": "dynamic"},
        files={"file": (f"{part_tag}.png", png_bytes, "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    step_bytes = f"ISO-10303-21;\n/* {part_tag} */\nEND-ISO-10303-21;\n".encode()
    html_bytes = f"<!doctype html><html><body>{part_tag}</body></html>".encode()
    step_sha = hashlib.sha256(step_bytes).hexdigest()
    html_sha = hashlib.sha256(html_bytes).hexdigest()

    class BuildClient:
        def create_turn(self, **kwargs):
            return ModelTurn(
                text=f"建模完成 {part_tag}",
                thinking="",
                tool_calls=[
                    ToolCall(
                        id=f"call-{part_tag}",
                        name="build_and_verify_cad",
                        arguments={
                            "code": f"PRODUCT='{part_tag}'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                            "part_number": part_tag,
                            "title": f"零件 {part_tag}",
                        },
                    )
                ],
                stop_reason="tool_use",
                actual_model="vision-cad-v1",
                request_id=f"req-{part_tag}",
                response_id=f"res-{part_tag}",
                usage={"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0},
                elapsed_ms=80,
                raw_assistant={"role": "assistant", "content": []},
            )

    def fake_cad(code: str):
        return {
            "ok": True,
            "product": part_tag,
            "step_filename": f"{part_tag}.step",
            "html_filename": f"{part_tag}.html",
            "step_sha256": step_sha,
            "html_sha256": html_sha,
            "step_b64": base64.b64encode(step_bytes).decode(),
            "html_b64": base64.b64encode(html_bytes).decode(),
            "validation": {
                "step": f"{part_tag}.step",
                "html": f"{part_tag}.html",
                "step_sha256": step_sha,
                "solids": 1,
                "part_labels": {"Body": "主体"},
                "triangles_by_part": {"Body": 120},
                "checks": [{"label": "长度", "expected": 10, "measured": 10.0, "tolerance": 0.05}],
                "notes": [],
            },
            "elapsed_ms": 50,
        }

    stage = claim("del-worker", stage_id=stage_id)
    assert stage is not None
    with mock.patch.dict(os.environ, {"READING_PIPELINE_MODE": "shadow"}):
        assert run_dynamic_stage(stage, client_factory=lambda cfg: BuildClient(), cad_executor=fake_cad) is True
    detail = client.get(f"/api/tasks/{task_id}/dynamic").json()
    return {
        "batch_id": batch_id,
        "task_id": task_id,
        "stage_id": stage_id,
        "version_id": detail["version"]["id"],
        "step_sha": bytes.fromhex(step_sha),
        "html_sha": bytes.fromhex(html_sha),
    }


def test_soft_delete_keeps_versions_and_hides_empty_batch(account, client):
    project_id = account["project"]
    _setup_provider(project_id)
    pub = _publish_dynamic_task(client, project_id, _make_png((200, 210, 220)), "SOFT-01")

    res = client.delete(f"/api/tasks/{pub['task_id']}?delete_artifacts=false")
    assert res.status_code == 200, res.text
    assert res.json()["delete_artifacts"] is False

    # Task hidden from batch detail, task detail, and empty batch hidden from batches list
    assert client.get(f"/api/tasks/{pub['task_id']}").status_code == 404
    assert client.get(f"/api/batches/{pub['batch_id']}").json()["files"] == []
    batch_ids = [b["id"] for b in client.get("/api/batches").json()]
    assert pub["batch_id"] not in batch_ids

    # Version remains downloadable and previewable in 3D library
    versions = client.get("/api/versions").json()
    assert any(v["id"] == pub["version_id"] and v.get("batch_created_at") for v in versions)
    assert client.get(f"/api/artifacts/{pub['version_id']}-html/preview").status_code == 200
    assert client.get(f"/api/artifacts/{pub['version_id']}-step/download").status_code == 200

    # Deleting the retained version now purges the soft-deleted task & orphaned blobs too
    vdel = client.delete(f"/api/versions/{pub['version_id']}")
    assert vdel.status_code == 200, vdel.text
    assert all(v["id"] != pub["version_id"] for v in client.get("/api/versions").json())
    with engine.connect() as conn:
        assert one(conn, "SELECT id FROM product_task WHERE id=:id", id=pub["task_id"]) is None
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=pub["step_sha"]) is None


def test_hard_delete_protects_shared_blobs_and_cleans_orphans(account, client):
    project_id = account["project"]
    _setup_provider(project_id)
    shared_png = _make_png((180, 190, 200))
    shared_sha = hashlib.sha256(shared_png).digest()

    pub1 = _publish_dynamic_task(client, project_id, shared_png, "HARD-01")
    pub2 = _publish_dynamic_task(client, project_id, shared_png, "HARD-02")

    res1 = client.delete(f"/api/tasks/{pub1['task_id']}?delete_artifacts=true")
    assert res1.status_code == 200, res1.text
    assert res1.json()["delete_artifacts"] is True

    # Task 1 and version 1 gone; pub1 unique step/html blobs deleted
    assert all(v["id"] != pub1["version_id"] for v in client.get("/api/versions").json())
    with engine.connect() as conn:
        assert one(conn, "SELECT id FROM product_task WHERE id=:id", id=pub1["task_id"]) is None
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=pub1["step_sha"]) is None
        # Shared PNG & Task 2 images MUST still exist!
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_sha) is not None

    assert client.get(f"/api/tasks/{pub2['task_id']}/dynamic/images/page-1").status_code == 200

    # Delete task 2 with artifacts -> now shared_sha has zero refs and gets cleaned up
    res2 = client.delete(f"/api/tasks/{pub2['task_id']}?delete_artifacts=true")
    assert res2.status_code == 200
    with engine.connect() as conn:
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_sha) is None


def test_delete_version_marks_active_task_and_rbac_and_running_guard(account, client, monkeypatch):
    project_id = account["project"]
    profile_id = _setup_provider(project_id)
    pub = _publish_dynamic_task(client, project_id, _make_png((150, 165, 175)), "VER-DEL-01")

    # Reader cannot delete task or version
    reader = _create_member(project_id, "reader")
    with _login(reader["login"], reader["password"]) as rc:
        assert rc.delete(f"/api/tasks/{pub['task_id']}?delete_artifacts=false").status_code == 403
        assert rc.delete(f"/api/versions/{pub['version_id']}").status_code == 403

    # Active version deletion marks task state as version_deleted
    vdel = client.delete(f"/api/versions/{pub['version_id']}")
    assert vdel.status_code == 200, vdel.text
    batch_files = client.get(f"/api/batches/{pub['batch_id']}").json()["files"]
    assert len(batch_files) == 1
    assert batch_files[0]["state"] == "version_deleted"
    assert batch_files[0]["version_id"] is None

    # Running stage blocks deletion with 409
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='running' WHERE id=:sid"), {"sid": pub["stage_id"]})
    blocked = client.delete(f"/api/tasks/{pub['task_id']}?delete_artifacts=true")
    assert blocked.status_code == 409

    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='done' WHERE id=:sid"), {"sid": pub["stage_id"]})
    assert client.delete(f"/api/tasks/{pub['task_id']}?delete_artifacts=true").status_code == 200

    # Regression: saved model profiles survive bootstrap & task/version deletions
    with engine.connect() as conn:
        prof = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        assert prof is not None
        assert prof["name"].startswith("自定义视觉模型")
    monkeypatch.setenv("BOOTSTRAP_LOGIN", "bootstrap-persist-admin")
    monkeypatch.setenv("BOOTSTRAP_PASSWORD", "Bootstrap-Persist-123456")
    run_bootstrap()
    with engine.connect() as conn:
        prof_after = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        assert prof_after is not None
        assert prof_after["api_key_hint"] == "sk-****9999"


def test_delete_cleans_reading_sha_and_review_diff_sha_and_protects_shared(account, client):
    project_id = account["project"]
    _setup_provider(project_id)
    pub1 = _publish_dynamic_task(client, project_id, _make_png((201, 202, 203)), "READ-GC-1")
    pub2 = _publish_dynamic_task(client, project_id, _make_png((204, 205, 206)), "READ-GC-2")

    shared_read = b'{"shared":"reading_spec"}'
    shared_read_sha = hashlib.sha256(shared_read).digest()
    uniq_diff1 = b'{"diff":1}'
    uniq_diff1_sha = hashlib.sha256(uniq_diff1).digest()
    uniq_diff2 = b'{"diff":2}'
    uniq_diff2_sha = hashlib.sha256(uniq_diff2).digest()

    with engine.begin() as conn:
        for s, body in ((shared_read_sha, shared_read), (uniq_diff1_sha, uniq_diff1), (uniq_diff2_sha, uniq_diff2)):
            conn.execute(
                text("INSERT IGNORE INTO file_bytes (sha, byte_count, body) VALUES (:s, :n, :b)"),
                {"s": s, "n": len(body), "b": body},
            )
        conn.execute(
            text("UPDATE dynamic_run SET reading_sha=:r, reading_version=1, review_diff_sha=:d WHERE task_id=:t"),
            {"r": shared_read_sha, "d": uniq_diff1_sha, "t": pub1["task_id"]},
        )
        conn.execute(
            text("UPDATE dynamic_run SET reading_sha=:r, reading_version=1, review_diff_sha=:d WHERE task_id=:t"),
            {"r": shared_read_sha, "d": uniq_diff2_sha, "t": pub2["task_id"]},
        )

    r1 = client.delete(f"/api/tasks/{pub1['task_id']}?delete_artifacts=true")
    assert r1.status_code == 200, r1.text
    with engine.connect() as conn:
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=uniq_diff1_sha) is None
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_read_sha) is not None
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=uniq_diff2_sha) is not None

    r2 = client.delete(f"/api/tasks/{pub2['task_id']}?delete_artifacts=true")
    assert r2.status_code == 200, r2.text
    with engine.connect() as conn:
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_read_sha) is None
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=uniq_diff2_sha) is None
