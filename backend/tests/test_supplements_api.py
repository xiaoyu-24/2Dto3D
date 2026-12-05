import base64
import hashlib
import io
import json
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.auth import password_hash
from app.db import engine, one, rows
from app.deepseek_client import ModelTurn, ToolCall
from app.dynamic_work import run_dynamic_stage
from app.main import app
from app.queue import claim


def _make_png(color=(230, 238, 245), size=(320, 240)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_member(project_id: int, role: str, *, view_scope: str = "all"):
    suffix = uuid.uuid4().hex[:8]
    login = f"{role}-sup-{suffix}"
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


def _login(login: str, password: str) -> TestClient:
    c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    assert c.post("/api/login", json={"login": login, "password": password}).status_code == 200
    return c


def _setup_cross_family_profiles(admin_client: TestClient):
    m = admin_client.post(
        "/api/model-profiles",
        json={
            "name": "GPT 建模",
            "provider_type": "openai",
            "protocol": "openai",
            "base_url": "https://api.openai.com/v1",
            "model_name": "gpt-6.2-astra",
            "api_key": "sk-sup-model-1111",
            "is_default": True,
        },
    )
    assert m.status_code == 200, m.text
    r = admin_client.post(
        "/api/model-profiles",
        json={
            "name": "DeepSeek 盲读",
            "provider_type": "deepseek",
            "protocol": "anthropic",
            "base_url": "https://api.deepseek.com/anthropic",
            "model_name": "deepseek-flash",
            "api_key": "sk-sup-rev-2222",
            "is_default_reviewer": True,
        },
    )
    assert r.status_code == 200, r.text
    return m.json()["id"], r.json()["id"]


def test_upload_with_notes_and_attachments_atomic(account, client):
    batch_id = client.post("/api/batches", json={"request_key": f"sup-atom-{uuid.uuid4().hex[:8]}"}).json()["id"]
    main_png = _make_png((220, 230, 240))
    att1 = _make_png((200, 180, 160), (200, 150))
    att2 = _make_png((160, 200, 180), (220, 160))

    # 1. Valid upload with notes + 2 attachments succeeds atomically
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "atom-ok-1",
            "workflow": "dynamic",
            "user_hint": "WLDBF0-1561G1208",
            "user_notes": "安装法兰短边总宽按 12.5 mm 建模",
            "attachment_notes": json.dumps(["订购编码表", "实物照片"], ensure_ascii=False),
        },
        files=[
            ("file", ("main.png", main_png, "image/png")),
            ("attachments", ("table.png", att1, "image/png")),
            ("attachments", ("photo.png", att2, "image/png")),
        ],
    )
    assert up.status_code == 202, up.text
    body = up.json()
    task_id = body["task_id"]
    assert body["attachment_count"] == 2
    assert body["reused"] is False

    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["user_notes"] == "安装法兰短边总宽按 12.5 mm 建模"
    assert len(det["attachments"]) == 2
    assert [a["filename"] for a in det["attachments"]] == ["table.png", "photo.png"]
    assert [a["note"] for a in det["attachments"]] == ["订购编码表", "实物照片"]

    # 2. Invalid attachment type rejects entire file with 422 and leaves ZERO partial rows
    with engine.connect() as conn:
        before_tasks = one(conn, "SELECT COUNT(*) AS c FROM product_task")["c"]
        before_sources = one(conn, "SELECT COUNT(*) AS c FROM source_file")["c"]
        before_atts = one(conn, "SELECT COUNT(*) AS c FROM dynamic_attachment")["c"]

    bad_up = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "atom-bad-1",
            "workflow": "dynamic",
            "user_notes": "不应落库的描述",
        },
        files=[
            ("file", ("main2.png", _make_png((110, 120, 130)), "image/png")),
            ("attachments", ("bad.txt", b"plain text not allowed", "text/plain")),
        ],
    )
    assert bad_up.status_code == 422, bad_up.text
    with engine.connect() as conn:
        assert one(conn, "SELECT COUNT(*) AS c FROM product_task")["c"] == before_tasks
        assert one(conn, "SELECT COUNT(*) AS c FROM source_file")["c"] == before_sources
        assert one(conn, "SELECT COUNT(*) AS c FROM dynamic_attachment")["c"] == before_atts

    # 3. Non-dynamic workflow rejects notes/attachments with 422
    non_dyn = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "atom-nondyn-1",
            "workflow": "standard",
            "user_notes": "标准流不支持描述",
        },
        files=[("file", ("std.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf"))],
    )
    assert non_dyn.status_code == 422, non_dyn.text


def test_upload_attachment_limit_and_reused_upload_ignores_supplements(account, client):
    batch_id = client.post("/api/batches", json={"request_key": f"sup-lim-{uuid.uuid4().hex[:8]}"}).json()["id"]
    main_png = _make_png((215, 225, 235))

    # 1. More than 5 attachments -> 422
    six_files = [("file", ("main.png", main_png, "image/png"))] + [
        ("attachments", (f"a{i}.png", _make_png((10 * i, 100, 150)), "image/png"))
        for i in range(1, 7)
    ]
    too_many = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "lim-six", "workflow": "dynamic"},
        files=six_files,
    )
    assert too_many.status_code == 422, too_many.text

    # 2. First upload with 1 attachment succeeds
    first = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "lim-reuse-1",
            "workflow": "dynamic",
            "user_notes": "初始描述",
            "attachment_notes": json.dumps(["初始附件"], ensure_ascii=False),
        },
        files=[
            ("file", ("reuse.png", main_png, "image/png")),
            ("attachments", ("init.png", _make_png((50, 60, 70)), "image/png")),
        ],
    )
    assert first.status_code == 202, first.text
    task_id = first.json()["task_id"]

    # 3. Duplicate upload with same client_file_key reuses task and ignores new supplements
    dup = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "lim-reuse-1",
            "workflow": "dynamic",
            "user_notes": "重复上传的新描述不应覆盖",
            "attachment_notes": json.dumps(["新附件不应追加"], ensure_ascii=False),
        },
        files=[
            ("file", ("reuse.png", main_png, "image/png")),
            ("attachments", ("extra.png", _make_png((90, 80, 70)), "image/png")),
        ],
    )
    assert dup.status_code == 202, dup.text
    dup_body = dup.json()
    assert dup_body["reused"] is True
    assert dup_body["task_id"] == task_id
    assert dup_body["supplements_ignored"] is True

    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["user_notes"] == "初始描述"
    assert len(det["attachments"]) == 1
    assert det["attachments"][0]["filename"] == "init.png"


def test_attachment_crud_permissions_and_running_conflict(account, client):
    project_id = account["project"]
    batch_id = client.post("/api/batches", json={"request_key": f"sup-rbac-{uuid.uuid4().hex[:8]}"}).json()["id"]
    att_bytes = _make_png((140, 150, 160))
    att_sha_hex = hashlib.sha256(att_bytes).hexdigest()

    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "rbac-1", "workflow": "dynamic", "user_notes": "初始说明"},
        files=[
            ("file", ("main.png", _make_png((200, 200, 200)), "image/png")),
            ("attachments", ("ref1.png", att_bytes, "image/png")),
        ],
    )
    assert up.status_code == 202, up.text
    task_id = up.json()["task_id"]
    stage_id = up.json()["stage_id"]

    # List & content download work for owner
    listed = client.get(f"/api/tasks/{task_id}/attachments")
    assert listed.status_code == 200
    att_id = listed.json()[0]["id"]
    content_res = client.get(f"/api/tasks/{task_id}/attachments/{att_id}/content")
    assert content_res.status_code == 200
    assert content_res.headers["content-type"].startswith("image/png")
    assert content_res.headers["x-content-sha256"] == att_sha_hex
    assert content_res.content == att_bytes

    # Reader can GET list/content, but POST/DELETE/PUT return 403
    reader = _create_member(project_id, "reader", view_scope="all")
    with _login(reader["login"], reader["password"]) as rc:
        assert rc.get(f"/api/tasks/{task_id}/attachments").status_code == 200
        assert rc.get(f"/api/tasks/{task_id}/attachments/{att_id}/content").status_code == 200
        assert rc.put(f"/api/tasks/{task_id}/dynamic/notes", json={"user_notes": "nope"}).status_code == 403
        assert rc.post(
            f"/api/tasks/{task_id}/attachments",
            files={"file": ("x.png", _make_png(), "image/png")},
        ).status_code == 403
        assert rc.delete(f"/api/tasks/{task_id}/attachments/{att_id}").status_code == 403

    # Another operator with view_scope='own' gets 404 on someone else's task
    other_op = _create_member(project_id, "operator", view_scope="own")
    with _login(other_op["login"], other_op["password"]) as oc:
        assert oc.get(f"/api/tasks/{task_id}/attachments").status_code == 404
        assert oc.get(f"/api/tasks/{task_id}/attachments/{att_id}/content").status_code == 404
        assert oc.put(f"/api/tasks/{task_id}/dynamic/notes", json={"user_notes": "nope"}).status_code == 404
        assert oc.post(
            f"/api/tasks/{task_id}/attachments",
            files={"file": ("x.png", _make_png(), "image/png")},
        ).status_code == 404
        assert oc.delete(f"/api/tasks/{task_id}/attachments/{att_id}").status_code == 404

    # Running stage blocks PUT notes / POST attachment / DELETE attachment with 409
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='running' WHERE id=:sid"), {"sid": stage_id})
    assert client.put(f"/api/tasks/{task_id}/dynamic/notes", json={"user_notes": "running edit"}).status_code == 409
    assert client.post(
        f"/api/tasks/{task_id}/attachments",
        files={"file": ("run.png", _make_png(), "image/png")},
    ).status_code == 409
    assert client.delete(f"/api/tasks/{task_id}/attachments/{att_id}").status_code == 409

    # Idle stage allows PUT notes, POST attachment, DELETE attachment
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='done' WHERE id=:sid"), {"sid": stage_id})
    upd_notes = client.put(f"/api/tasks/{task_id}/dynamic/notes", json={"user_notes": "更新后的描述"})
    assert upd_notes.status_code == 200, upd_notes.text
    assert upd_notes.json()["user_notes"] == "更新后的描述"

    added = client.post(
        f"/api/tasks/{task_id}/attachments",
        data={"note": "新增局部图"},
        files={"file": ("extra.png", _make_png((80, 90, 100)), "image/png")},
    )
    assert added.status_code == 200, added.text
    new_att_id = added.json()["id"]
    assert added.json()["note"] == "新增局部图"
    assert len(client.get(f"/api/tasks/{task_id}/attachments").json()) == 2

    deleted = client.delete(f"/api/tasks/{task_id}/attachments/{new_att_id}")
    assert deleted.status_code == 200, deleted.text
    assert len(client.get(f"/api/tasks/{task_id}/attachments").json()) == 1


def test_rerun_with_notes_updates_and_resets_budget(account, client):
    project_id = account["project"]
    admin = _create_member(project_id, "admin")
    with _login(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"sup-rerun-{uuid.uuid4().hex[:8]}"}).json()["id"]
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "rerun-1", "workflow": "dynamic", "user_notes": "初版描述"},
        files=[("file", ("main.png", _make_png(), "image/png"))],
    )
    assert up.status_code == 202, up.text
    task_id = up.json()["task_id"]
    stage_id = up.json()["stage_id"]

    # Simulate previous confirmation used & completed stage
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE dynamic_run SET answer_text='已确认一次' WHERE task_id=:tid"),
            {"tid": task_id},
        )
        conn.execute(text("UPDATE task_stage SET state='done' WHERE id=:sid"), {"sid": stage_id})

    # Rerun with new user_notes updates notes and resets answer_text (confirmation budget)
    r1 = client.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"user_notes": "重跑新版描述"})
    assert r1.status_code == 200, r1.text
    with engine.connect() as conn:
        dr1 = one(conn, "SELECT user_notes, answer_text FROM dynamic_run WHERE task_id=:tid", tid=task_id)
        assert dr1["user_notes"] == "重跑新版描述"
        assert dr1["answer_text"] is None

    # Rerun omitting user_notes preserves existing user_notes
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='done' WHERE id=:sid"), {"sid": stage_id})
    r2 = client.post(f"/api/tasks/{task_id}/dynamic/rerun", json={})
    assert r2.status_code == 200, r2.text
    with engine.connect() as conn:
        dr2 = one(conn, "SELECT user_notes FROM dynamic_run WHERE task_id=:tid", tid=task_id)
        assert dr2["user_notes"] == "重跑新版描述"

    # Rerun with empty user_notes clears user_notes to NULL
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='done' WHERE id=:sid"), {"sid": stage_id})
    r3 = client.post(f"/api/tasks/{task_id}/dynamic/rerun", json={"user_notes": "   "})
    assert r3.status_code == 200, r3.text
    with engine.connect() as conn:
        dr3 = one(conn, "SELECT user_notes FROM dynamic_run WHERE task_id=:tid", tid=task_id)
        assert dr3["user_notes"] is None


def test_pipeline_injects_supplements_and_review_untouched(account, client, monkeypatch):
    monkeypatch.setenv("READING_PIPELINE_MODE", "gate")
    project_id = account["project"]
    admin = _create_member(project_id, "admin")
    with _login(admin["login"], admin["password"]) as ac:
        _setup_cross_family_profiles(ac)

    batch_id = client.post("/api/batches", json={"request_key": f"sup-pipe-{uuid.uuid4().hex[:8]}"}).json()["id"]
    secret_note = "安装法兰短边总宽按 12.5 mm 建模（SECRET_NOTE_TOKEN）"
    up = client.post(
        f"/api/batches/{batch_id}/files",
        data={
            "client_file_key": "pipe-1",
            "workflow": "dynamic",
            "user_notes": secret_note,
            "attachment_notes": json.dumps(["订购编码表附图"], ensure_ascii=False),
        },
        files=[
            ("file", ("main.png", _make_png((230, 230, 230)), "image/png")),
            ("attachments", ("spec_crop.png", _make_png((180, 210, 240)), "image/png")),
        ],
    )
    assert up.status_code == 202, up.text
    task_id, stage_id = up.json()["task_id"], up.json()["stage_id"]

    recorded: dict[str, list[dict]] = {"reading": [], "review": [], "modeling": []}

    class _PipeFactory:
        def __call__(self, cfg):
            class _C:
                def create_turn(self_inner, **kwargs):
                    if cfg.model_name == "deepseek-flash":
                        recorded["review"].append(kwargs)
                        return ModelTurn(
                            text=json.dumps({
                                "part_number": {"status": "ok", "value": "SUP-PN-01", "page": 1, "note": "ok"},
                                "items": [{"id": "D_BODY", "status": "ok", "value": 48.0, "present": None, "page": 1, "note": "ok"}],
                            }),
                            thinking="", tool_calls=[], stop_reason="end_turn", actual_model="deepseek-flash",
                            request_id="rev-sup", response_id="rev-sup",
                            usage={"input_tokens": 25, "output_tokens": 12, "cache_read_input_tokens": 0},
                            elapsed_ms=10, raw_assistant={"role": "assistant", "content": ""},
                        )
                    tool_names = [t["name"] for t in (kwargs.get("tools") or [])]
                    if "submit_reading_spec" in tool_names:
                        recorded["reading"].append(kwargs)
                        spec_args = {
                            "part_number": {"value": "SUP-PN-01", "source": "drawing", "page": 1, "bbox": [0.5, 0.8, 0.7, 0.85]},
                            "title": "补充资料测试件",
                            "unit": "mm",
                            "parts": [
                                {"part_id": "housing", "label": "胶壳主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.2, 0.2, 0.5, 0.4]},
                            ],
                            "dimensions": [
                                {"id": "D_BODY", "desc": "主体总长", "value": 48.0, "tol": [-0.5, 0.5], "measure": "extent", "rank": "max", "of": "housing", "source": "drawing", "page": 1, "bbox": [0.2, 0.1, 0.4, 0.16], "critical": True},
                                {"id": "D_FLANGE", "desc": "安装法兰短边总宽", "value": 12.5, "tol": [-0.2, 0.2], "measure": "extent", "rank": "mid", "of": "housing", "source": "user_supplied", "ref": "notes", "page": 1},
                            ],
                            "technical_notes": [],
                        }
                        return ModelTurn(
                            text="reading done", thinking="",
                            tool_calls=[ToolCall(id="rs-sup", name="submit_reading_spec", arguments=spec_args)],
                            stop_reason="tool_use", actual_model=cfg.model_name, request_id="r-sup", response_id="r-sup",
                            usage={"input_tokens": 90, "output_tokens": 40, "cache_read_input_tokens": 0},
                            elapsed_ms=15, raw_assistant={"role": "assistant", "content": []},
                        )
                    recorded["modeling"].append(kwargs)
                    return ModelTurn(
                        text="modeling done", thinking="",
                        tool_calls=[ToolCall(id="m-sup", name="build_and_verify_cad", arguments={
                            "code": "PRODUCT='SUP-PN-01'\nEXPECTED_SOLIDS=1\ndef build(): pass\ndef checks(p): pass",
                            "part_number": "SUP-PN-01",
                            "title": "补充资料测试件",
                        })],
                        stop_reason="tool_use", actual_model=cfg.model_name, request_id="m-sup", response_id="m-sup",
                        usage={"input_tokens": 110, "output_tokens": 50, "cache_read_input_tokens": 0},
                        elapsed_ms=20, raw_assistant={"role": "assistant", "content": []},
                    )
            return _C()

    step_bytes = b"ISO-10303-21;\n/* SUP-PN-01 */\nEND-ISO-10303-21;\n"
    html_bytes = b"<!doctype html><html><body>SUP-PN-01</body></html>"

    def _fake_cad(code, *, reading_spec=None, independent_verify_mode="gate"):
        return {
            "ok": True,
            "product": "SUP-PN-01",
            "step_filename": "SUP-PN-01.step",
            "html_filename": "SUP-PN-01.html",
            "step_sha256": hashlib.sha256(step_bytes).hexdigest(),
            "html_sha256": hashlib.sha256(html_bytes).hexdigest(),
            "step_b64": base64.b64encode(step_bytes).decode(),
            "html_b64": base64.b64encode(html_bytes).decode(),
            "validation": {
                "step": "SUP-PN-01.step",
                "html": "SUP-PN-01.html",
                "step_sha256": hashlib.sha256(step_bytes).hexdigest(),
                "solids": 1,
                "part_manifest": {"housing": {"label": "胶壳主体", "role": "outer_shell", "expected_solids": 1}},
                "part_labels": {"housing": "胶壳主体"},
                "triangles_by_part": {"housing": 120},
                "checks": [],
                "independent_verification": {
                    "schema": "independent-verify-v1",
                    "mode": independent_verify_mode,
                    "reading_version": 1,
                    "items": [
                        {"id": "D_BODY", "desc": "主体总长", "measure": "extent", "of": "housing", "expected": 48.0, "measured": 48.0, "status": "verified_pass", "source": "drawing", "page": 1, "bbox": [0.2, 0.1, 0.4, 0.16], "bbox_confidence": "low_confidence_vision"},
                        {"id": "D_FLANGE", "desc": "安装法兰短边总宽", "measure": "extent", "of": "housing", "expected": 12.5, "measured": 12.5, "status": "verified_pass", "source": "user_supplied", "ref": "notes", "page": 1, "bbox": None, "bbox_confidence": "not_applicable"},
                    ],
                    "counts": {"total": 2, "verified_pass": 2, "verified_fail": 0, "manual_required": 0, "unmatched": 0, "not_applicable": 0},
                    "auto_checked_rate": 1.0,
                    "auto_pass_rate": 1.0,
                    "blocking_failures": 0,
                    "disclaimer": "覆盖率基于已识别标注清单。",
                },
                "notes": [],
            },
            "elapsed_ms": 20,
        }

    st = claim("w-sup-pipe", stage_id=stage_id)
    assert st is not None
    assert run_dynamic_stage(st, client_factory=_PipeFactory(), cad_executor=_fake_cad) is True

    # Reading & modeling both received notes and attachment images
    read_content = recorded["reading"][0]["messages"][0]["content"]
    read_text = "\n".join(b["text"] for b in read_content if isinstance(b, dict) and b.get("type") == "text")
    assert "SECRET_NOTE_TOKEN" in read_text
    assert "spec_crop.png" in read_text
    assert sum(1 for b in read_content if isinstance(b, dict) and b.get("type") == "image") == 2

    mod_content = recorded["modeling"][0]["messages"][0]["content"]
    mod_text = "\n".join(b["text"] for b in mod_content if isinstance(b, dict) and b.get("type") == "text")
    assert "SECRET_NOTE_TOKEN" in mod_text
    assert "仅作外观与结构参考" in mod_text
    assert sum(1 for b in mod_content if isinstance(b, dict) and b.get("type") == "image") == 2

    # Blind reviewer received NEITHER user_notes NOR attachment image NOR user_supplied item
    rev_content = recorded["review"][0]["messages"][0]["content"]
    rev_text = "\n".join(b["text"] for b in rev_content if isinstance(b, dict) and b.get("type") == "text")
    assert "SECRET_NOTE_TOKEN" not in rev_text
    assert "spec_crop.png" not in rev_text
    assert "D_FLANGE" not in rev_text
    assert "att-1-p1" not in rev_text

    # Task published, manifest has att-1-p1 image, acceptance report has 用户补充资料 & 未参与盲读
    det = client.get(f"/api/tasks/{task_id}/dynamic").json()
    assert det["state"] == "published", det
    assert "att-1-p1" in det["image_keys"]
    assert client.get(f"/api/tasks/{task_id}/dynamic/images/att-1-p1").status_code == 200
    rep = client.get(f"/api/artifacts/{det['version']['id']}-report/download").content.decode("utf-8")
    assert "## 用户补充资料" in rep
    assert "SECRET_NOTE_TOKEN" in rep
    assert "spec_crop.png" in rep
    assert "以下 1 项来自用户资料，未参与盲读" in rep
    assert "D_FLANGE" in rep


def test_task_deletion_gc_keeps_shared_attachment_bytes(account, client):
    batch_id = client.post("/api/batches", json={"request_key": f"sup-gc-{uuid.uuid4().hex[:8]}"}).json()["id"]
    shared_att = _make_png((77, 88, 99), (160, 120))
    shared_att_sha = hashlib.sha256(shared_att).digest()

    up1 = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "gc-1", "workflow": "dynamic"},
        files=[
            ("file", ("m1.png", _make_png((10, 20, 30)), "image/png")),
            ("attachments", ("shared.png", shared_att, "image/png")),
        ],
    )
    up2 = client.post(
        f"/api/batches/{batch_id}/files",
        data={"client_file_key": "gc-2", "workflow": "dynamic"},
        files=[
            ("file", ("m2.png", _make_png((40, 50, 60)), "image/png")),
            ("attachments", ("shared.png", shared_att, "image/png")),
        ],
    )
    assert up1.status_code == 202 and up2.status_code == 202
    t1, t2 = up1.json()["task_id"], up2.json()["task_id"]

    # Mark both stages done so deletion is allowed
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_stage SET state='done' WHERE task_id IN (:t1, :t2)"), {"t1": t1, "t2": t2})

    # Delete task 1 with artifacts -> shared_att_sha MUST survive because task 2 still references it
    del1 = client.delete(f"/api/tasks/{t1}?delete_artifacts=true")
    assert del1.status_code == 200, del1.text
    with engine.connect() as conn:
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_att_sha) is not None
        assert len(rows(conn, "SELECT id FROM dynamic_attachment WHERE task_id=:t", t=t1)) == 0
        assert len(rows(conn, "SELECT id FROM dynamic_attachment WHERE task_id=:t", t=t2)) == 1

    # Task 2 attachment content still readable
    t2_atts = client.get(f"/api/tasks/{t2}/attachments").json()
    assert len(t2_atts) == 1
    assert client.get(f"/api/tasks/{t2}/attachments/{t2_atts[0]['id']}/content").status_code == 200

    # Delete task 2 with artifacts -> now zero references, shared_att_sha MUST be garbage-collected
    del2 = client.delete(f"/api/tasks/{t2}?delete_artifacts=true")
    assert del2.status_code == 200, del2.text
    with engine.connect() as conn:
        assert one(conn, "SELECT sha FROM file_bytes WHERE sha=:s", s=shared_att_sha) is None
