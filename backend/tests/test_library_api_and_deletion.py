import hashlib
import io
import json
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import password_hash
from app.db import engine, one
from app.ingest import put_bytes
from app.library import HOLDOUT_DRAWING_SHAS
from app.m1_sample import encode_json
from app.main import app


def _make_png(color=(210, 225, 240), size=(240, 180)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_member(project_id: int, role: str, *, view_scope: str = "all"):
    suffix = uuid.uuid4().hex[:8]
    login = f"{role}-lib-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        uid = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:l,:h,:a)"),
            {"l": login, "h": password_hash.hash(password), "a": role == "admin"},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,:r,:s)"),
            {"p": project_id, "u": uid, "r": role, "s": view_scope},
        )
    return {"id": uid, "login": login, "password": password}


def _login(login: str, password: str, *, with_csrf: bool = True) -> TestClient:
    headers = {"X-Requested-With": "drawing-web"} if with_csrf else {}
    c = TestClient(app, headers=headers)
    resp = c.post("/api/login", json={"login": login, "password": password}, headers={"X-Requested-With": "drawing-web"})
    assert resp.status_code == 200
    return c


def _seed_published_dynamic_task(
    client: TestClient,
    *,
    part_number: str = "0119-0595-001",
    state: str = "published",
    raw_drawing: bytes | None = None,
    override_sha_hex: str | None = None,
    reading_spec: dict | None = None,
    review_diff: dict | None = None,
    job_code: str = "PART_MANIFEST = {}\n",
    verification: dict | None = None,
):
    batch_id = client.post("/api/batches", json={"request_key": f"lib-seed-{uuid.uuid4().hex[:8]}"}).json()["id"]
    img = raw_drawing if raw_drawing is not None else _make_png()
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": f"k-{uuid.uuid4().hex[:8]}", "workflow": "dynamic"},
        files={"file": ("part.png", img, "image/png")},
    )
    assert up.status_code == 202, up.text
    task_id = int(up.json()["task_id"])
    source_id = int(up.json()["source_id"])

    spec = reading_spec or {
        "schema": "reading-spec-v1",
        "version": 1,
        "revision_reason": "initial_read",
        "part_number": {"value": part_number, "source": "drawing", "page": 1, "bbox": [0.1, 0.1, 0.2, 0.2], "bbox_confidence": "vector_calibrated"},
        "title": "测试线束",
        "unit": "mm",
        "views": [],
        "parts": [
            {"part_id": "p1_housing", "label": "胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "conductors", "label": "铜芯", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1},
        ],
        "dimensions": [
            {"id": "D1", "desc": "总长", "value": 450.0, "tol": [-5.0, 5.0], "unit": "mm", "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1}
        ],
        "technical_notes": [{"id": "N1", "text": "版次 V1.0", "page": 1}],
        "calibration_summary": {"vector_calibrated": 1, "low_confidence_vision": 0, "not_applicable": 0, "total": 1},
        "consistency_checks": [],
        "conflicts": [],
    }
    rdiff = review_diff if review_diff is not None else {
        "status": "consistent",
        "item_diffs": [{"id": "D1", "status": "consistent", "modeling_value": 450.0, "reviewer_value": 450.0}],
        "conflicts": [],
    }
    validation = {
        "solids": 5,
        "checks": [],
        "independent_verification": {
            "counts": {"total": 2, "verified_pass": 1, "verified_fail": 0, "manual_required": 1, "unmatched": 0, "not_applicable": 0},
            "items": [],
        },
    }

    if verification is not None:
        validation["independent_verification"] = verification

    with engine.begin() as conn:
        if override_sha_hex:
            fake_sha = bytes.fromhex(override_sha_hex)
            conn.execute(
                text("INSERT INTO file_bytes (sha,byte_count,body) VALUES (:sha,:sz,:body) ON DUPLICATE KEY UPDATE sha=file_bytes.sha"),
                {"sha": fake_sha, "sz": len(img), "body": img},
            )
            conn.execute(text("UPDATE source_file SET sha=:sha WHERE id=:sid"), {"sha": fake_sha, "sid": source_id})

        r_sha = put_bytes(conn, encode_json(spec))
        d_sha = put_bytes(conn, encode_json(rdiff))
        v_sha = put_bytes(conn, encode_json(validation))
        j_sha = put_bytes(conn, job_code.encode("utf-8"))
        html_sha = put_bytes(conn, f"<html>{part_number}-{uuid.uuid4().hex}</html>".encode("utf-8"))
        step_sha = put_bytes(conn, f"ISO-10303-21;{part_number}-{uuid.uuid4().hex}".encode("utf-8"))
        rep_sha = put_bytes(conn, f"# report {part_number}".encode("utf-8"))
        geo_sha = put_bytes(conn, encode_json({"part_number": part_number, "step_sha256": step_sha.hex(), "html_sha256": html_sha.hex()}))
        basis_sha = put_bytes(conn, encode_json({"schema": "dynamic-drawing-v1", "pages": [], "images": {}}))

        html_check = encode_json({"passed": True, "geometry_sha256": geo_sha.hex(), "html_sha256": html_sha.hex()}).decode()
        step_check = encode_json({"passed": True, "geometry_sha256": geo_sha.hex(), "step_sha256": step_sha.hex(), "report_sha256": rep_sha.hex()}).decode()

        conn.execute(
            text(
                """UPDATE dynamic_run
                   SET part_number=:pn, title='测试线束', reading_sha=:rsha, reading_version=1,
                       review_diff_sha=:dsha, validation_sha=:vsha, job_code_sha=:jsha
                   WHERE task_id=:tid"""
            ),
            {"pn": part_number, "rsha": r_sha, "dsha": d_sha, "vsha": v_sha, "jsha": j_sha, "tid": task_id},
        )
        conn.execute(
            text("UPDATE task_stage SET state=:st, output_sha=:out WHERE task_id=:tid"),
            {"st": "done" if state == "published" else "failed", "out": basis_sha, "tid": task_id},
        )
        conn.execute(text("UPDATE product_task SET state=:st WHERE id=:tid"), {"st": state, "tid": task_id})

        version_id = None
        if state == "published":
            proj_id = one(conn, "SELECT project_id FROM dynamic_run WHERE task_id=:tid", tid=task_id)["project_id"]
            version_id = int(
                conn.execute(
                    text(
                        """INSERT INTO m2_version
                           (task_id,project_id,part_number,version,geometry_revision,basis_sha,checklist_sha,
                            geometry_sha,snapshot_sha,html_sha,step_sha,report_sha,html_check,step_check,state,published_at)
                           VALUES (:tid,:pid,:pn,:ver,'G1',:basis,:chk,:geo,:snap,:html,:step,:rep,:hc,:sc,'published',UTC_TIMESTAMP(6))"""
                    ),
                    {
                        "tid": task_id,
                        "pid": proj_id,
                        "pn": part_number,
                        "ver": f"DYN-{task_id}-R1",
                        "basis": basis_sha,
                        "chk": v_sha,
                        "geo": geo_sha,
                        "snap": j_sha,
                        "html": html_sha,
                        "step": step_sha,
                        "rep": rep_sha,
                        "hc": html_check,
                        "sc": step_check,
                    },
                ).lastrowid
            )
    return {
        "task_id": task_id,
        "version_id": version_id,
        "reading_sha": r_sha,
        "job_code_sha": j_sha,
        "html_sha": html_sha,
        "step_sha": step_sha,
        "report_sha": rep_sha,
    }


def test_version_item_reviews_permissions_progress_and_revision(account, client):
    iv = {
        "counts": {"total": 4, "manual_required": 1, "verified_fail": 1, "verified_pass": 1,
                   "not_applicable": 1, "unmatched": 0},
        "items": [{"id": "D1", "status": "manual_required"},
                  {"id": "d1", "status": "verified_fail", "shadow": True},
                  {"id": "P", "status": "verified_pass"}, {"id": "N", "status": "not_applicable"}],
        "auto_pass_rate": 0.5, "auto_checked_rate": 0.5,
    }
    seed = _seed_published_dynamic_task(client, verification=iv, review_diff={"status": "disputed", "conflicts": [{"id": "D1"}]})
    vid = seed["version_id"]
    drawing = f"/api/versions/{vid}/drawing"
    preview = f"/api/tasks/{seed['task_id']}/library/preview"
    url = f"/api/versions/{vid}/item-reviews/D1"
    initial = client.get(drawing).json()
    token = initial["revision_token"]
    assert initial["item_reviews"] == {}
    assert initial["item_review_summary"]["pending"] == 2
    params = {"revision_token": token, "expected_reviewed_at": ""}
    confirm = {"decision": "confirmed"}
    def member(role, scope="all", csrf=True):
        user = _create_member(account["project"], role, view_scope=scope)
        return _login(user["login"], user["password"], with_csrf=csrf)

    reader = member("reader")
    admin = member("admin")
    own = member("operator", "own")
    assert own.get(drawing).status_code == 404
    for actor, status in [(reader, 403), (own, 404), (member("operator", csrf=False), 403)]:
        assert actor.put(url, params=params, json=confirm).status_code == status
        assert actor.delete(url, params=params).status_code == status
    assert client.put(url + "x", params=params, json=confirm).status_code == 404
    assert client.put(url, params=params, json={"decision": "verified_pass"}).status_code == 422
    assert client.put(url.replace("D1", "P"), params=params, json=confirm).status_code == 422
    saved = client.put(url, params=params, json=confirm)
    assert saved.status_code == 200, saved.text
    current = reader.get(drawing).json()
    review = current["item_reviews"]["D1"]
    assert review["reviewed_by"] == account["id"] and review["reviewed_by_login"] == account["login"]
    assert review["decision"] == "confirmed" and review["reviewed_at"].endswith("Z")
    assert current["validation"]["independent_verification"] == iv
    info = client.get(preview).json()
    assert info["manual_required_count"] == info["unconfirmed_conflict_count"] == 1
    assert info["can_approve"] and info["item_review_summary"]["manual_pending"] == 0
    assert info["item_review_summary"]["manual_confirmed"] == 1
    assert client.get("/api/versions").json()[0]["item_review_summary"] == current["item_review_summary"]
    flag = {"decision": "flagged", "note": "请核对倒角"}
    assert admin.put(url, params=params, json=flag).status_code == 409
    assert admin.delete(url, params=params).status_code == 409
    updated = admin.put(url, params={**params, "expected_reviewed_at": review["reviewed_at"]}, json=flag).json()
    assert updated["review"]["note"] == flag["note"]
    assert updated["item_review_summary"]["manual_flagged"] == 1
    assert updated["item_review_summary"]["confirmed"] == 0
    undo = {**params, "expected_reviewed_at": updated["review"]["reviewed_at"]}
    assert client.delete(url, params=undo).json()["review"] is None
    assert client.delete(url, params=undo).status_code == 200
    assert client.get(preview).json()["item_review_summary"]["manual_pending"] == 1
    shadow = url.replace("D1", "d1")
    assert client.put(shadow, params=params, json=confirm).status_code == 200
    assert client.get(preview).json()["item_review_summary"]["manual_pending"] == 1
    assert client.delete(shadow, params={"revision_token": token}).status_code == 200
    assert client.put(url, params=params, json=confirm).status_code == 200
    with engine.begin() as conn:
        conn.execute(text("UPDATE m2_version SET geometry_revision='G2' WHERE id=:id"), {"id": vid})
    new = client.get(drawing).json()
    assert new["revision_token"] != token and new["item_reviews"] == {}
    assert new["validation"]["independent_verification"] == iv
    assert client.get(preview).json()["item_review_summary"]["manual_pending"] == 1
    assert client.get("/api/versions").json()[0]["item_review_summary"]["confirmed"] == 0
    assert client.put(url, params=params, json=confirm).status_code == 409
    assert client.delete(url, params=params).status_code == 409
    assert client.put(url, params={**params, "revision_token": new["revision_token"]}, json=flag).status_code == 200
    assert client.delete(f"/api/versions/{vid}").status_code == 200
    with engine.connect() as conn:
        assert not one(conn, "SELECT 1 FROM version_item_review WHERE version_id=:vid", vid=vid)


def test_library_permissions_validations_and_same_origin(account, client):
    admin = _create_member(account["project"], "admin")
    reader = _create_member(account["project"], "reader")
    admin_c = _login(admin["login"], admin["password"])
    reader_c = _login(reader["login"], reader["password"])
    no_csrf_c = _login(admin["login"], admin["password"], with_csrf=False)

    # 1. Unpublished task -> 422
    unpub = _seed_published_dynamic_task(client, part_number="0119-0595-001", state="failed")
    assert client.post(f"/api/tasks/{unpub['task_id']}/library", json={}).status_code == 422

    # 2. Wildcard part number -> 422
    wild = _seed_published_dynamic_task(client, part_number="WLU3F0-181XXX190", state="published")
    assert client.post(f"/api/tasks/{wild['task_id']}/library", json={}).status_code == 422

    # 3. Holdout drawing SHA -> 422
    holdout_sha = next(iter(HOLDOUT_DRAWING_SHAS))
    holdout = _seed_published_dynamic_task(client, part_number="0119-0570-001", state="published", override_sha_hex=holdout_sha)
    assert client.post(f"/api/tasks/{holdout['task_id']}/library", json={}).status_code == 422

    # 4. Valid task: missing X-Requested-With -> 403, reader -> 403, operator -> 200
    ok_task = _seed_published_dynamic_task(client, part_number="0119-0595-001", state="published")
    assert no_csrf_c.post(f"/api/tasks/{ok_task['task_id']}/library", json={}).status_code == 403
    assert reader_c.post(f"/api/tasks/{ok_task['task_id']}/library", json={}).status_code == 403

    # Preview returns manual_required count & suggested version
    prev = client.get(f"/api/tasks/{ok_task['task_id']}/library/preview")
    assert prev.status_code == 200, prev.text
    assert prev.json()["manual_required_count"] == 1
    assert prev.json()["suggested_drawing_version"] == "V1.0"
    assert prev.json()["can_approve"] is True

    # Operator approves into library
    approved = client.post(
        f"/api/tasks/{ok_task['task_id']}/library",
        json={"drawing_version": "V1.1", "series_key": "0119-SERIES", "approval_note": "已核对全尺寸"},
    )
    assert approved.status_code == 200, approved.text
    entry = approved.json()
    assert entry["status"] == "active"
    assert entry["part_number"] == "0119-0595-001"
    assert entry["drawing_version"] == "V1.1"
    assert entry["series_key"] == "0119-SERIES"

    # Reader CAN list and view detail
    lst = reader_c.get("/api/library", params={"q": "0119-0595", "status": "active"})
    assert lst.status_code == 200
    assert len(lst.json()) == 1
    det = reader_c.get(f"/api/library/{entry['id']}")
    assert det.status_code == 200
    assert det.json()["id"] == entry["id"]

    # Duplicate active without replace_existing -> 422; with replace_existing=True -> 200 and old revoked
    dup = client.post(f"/api/tasks/{ok_task['task_id']}/library", json={})
    assert dup.status_code == 422
    rep = admin_c.post(f"/api/tasks/{ok_task['task_id']}/library", json={"replace_existing": True, "approval_note": "新版替换"})
    assert rep.status_code == 200, rep.text
    entry2 = rep.json()
    assert entry2["replaced_entry_id"] == entry["id"]

    # Reader cannot revoke -> 403; empty reason -> 422; operator can revoke -> 200
    assert reader_c.post(f"/api/library/{entry2['id']}/revoke", json={"reason": "bad"}).status_code == 403
    assert client.post(f"/api/library/{entry2['id']}/revoke", json={"reason": "   "}).status_code == 422
    rev = client.post(f"/api/library/{entry2['id']}/revoke", json={"reason": "发现尺寸有误"})
    assert rev.status_code == 200, rev.text
    assert rev.json()["status"] == "revoked"
    assert rev.json()["revoke_reason"] == "发现尺寸有误"

    # Series rules: admin only; operator/reader -> 403
    assert client.get("/api/admin/library/series-rules").status_code == 403
    assert reader_c.get("/api/admin/library/series-rules").status_code == 403
    bad_re = admin_c.post("/api/admin/library/series-rules", json={"pattern": "[invalid", "series_key": "BAD"})
    assert bad_re.status_code == 422
    r_add = admin_c.post(
        "/api/admin/library/series-rules",
        json={"pattern": "^WLDCF9-03", "series_key": "WLDCF9-03", "note": "测试系列"},
    )
    assert r_add.status_code == 200, r_add.text
    rid = r_add.json()["id"]
    assert len(admin_c.get("/api/admin/library/series-rules").json()) == 1
    assert admin_c.delete(f"/api/admin/library/series-rules/{rid}").status_code == 200
    assert admin_c.get("/api/admin/library/series-rules").json() == []


def test_task_deletion_409_when_in_library_and_gc_preserves_entry_blobs(account, client):
    seeded = _seed_published_dynamic_task(client, part_number="0119-DEL-001", state="published")
    approved = client.post(f"/api/tasks/{seeded['task_id']}/library", json={})
    assert approved.status_code == 200, approved.text
    entry_id = approved.json()["id"]

    # Deleting task (soft or hard) or version while active in library MUST return 409
    r_soft = client.delete(f"/api/tasks/{seeded['task_id']}")
    assert r_soft.status_code == 409
    assert "正式库" in r_soft.json()["detail"]

    r_hard = client.delete(f"/api/tasks/{seeded['task_id']}", params={"delete_artifacts": "true"})
    assert r_hard.status_code == 409
    assert "正式库" in r_hard.json()["detail"]

    r_ver = client.delete(f"/api/versions/{seeded['version_id']}")
    assert r_ver.status_code == 409
    assert "正式库" in r_ver.json()["detail"]

    # Revoke first, then hard delete task -> 200, AND blobs referenced by library_entry MUST remain in file_bytes!
    rev = client.post(f"/api/library/{entry_id}/revoke", json={"reason": "撤回后允许删除任务"})
    assert rev.status_code == 200

    r_del = client.delete(f"/api/tasks/{seeded['task_id']}", params={"delete_artifacts": "true"})
    assert r_del.status_code == 200, r_del.text

    with engine.connect() as conn:
        for key in ("reading_sha", "job_code_sha", "html_sha", "step_sha", "report_sha"):
            exists = one(conn, "SELECT 1 AS ok FROM file_bytes WHERE sha=:sha", sha=seeded[key])
            assert exists is not None, f"GC erroneously deleted {key} still referenced by library_entry!"
