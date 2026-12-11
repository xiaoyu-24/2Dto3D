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


def _make_png(color=(210, 225, 240), size=(240, 180)) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _setup_admin_and_profiles(project_id: int):
    suffix = uuid.uuid4().hex[:8]
    login = f"admin-pipe-{suffix}"
    password = "Strong-Password-2026!"
    with engine.begin() as conn:
        uid = conn.execute(
            text("INSERT INTO app_user (login,password_hash,is_admin) VALUES (:l,:h,TRUE)"),
            {"l": login, "h": password_hash.hash(password)},
        ).lastrowid
        conn.execute(
            text("INSERT INTO project_member (project_id,user_id,role,view_scope) VALUES (:p,:u,'admin','all')"),
            {"p": project_id, "u": uid},
        )
    admin_c = TestClient(app, headers={"X-Requested-With": "drawing-web"})
    assert admin_c.post("/api/login", json={"login": login, "password": password}).status_code == 200
    m = admin_c.post(
        "/api/model-profiles",
        json={
            "name": "GPT 建模",
            "provider_type": "openai",
            "protocol": "openai",
            "base_url": "https://api.openai.com/v1",
            "model_name": "gpt-6.2-astra",
            "api_key": "sk-lib-model-1111",
            "is_default": True,
        },
    )
    assert m.status_code == 200, m.text
    r = admin_c.post(
        "/api/model-profiles",
        json={
            "name": "DeepSeek 盲读",
            "provider_type": "deepseek",
            "protocol": "anthropic",
            "base_url": "https://api.deepseek.com/anthropic",
            "model_name": "deepseek-flash",
            "api_key": "sk-lib-rev-2222",
            "is_default_reviewer": True,
        },
    )
    assert r.status_code == 200, r.text
    return admin_c, m.json()["id"], r.json()["id"]


def _fake_cad_executor_factory(captured_specs: list | None = None, step_tag: str = "step-v1"):
    def _exec(code: str, *, reading_spec=None, independent_verify_mode="shadow"):
        if captured_specs is not None:
            captured_specs.append({"code": code, "reading_spec": reading_spec, "mode": independent_verify_mode})
        step_b = f"ISO-10303-21;{step_tag};{hashlib.sha256(code.encode()).hexdigest()[:12]}".encode("utf-8")
        html_b = f"<!doctype html><html><body>{step_tag}</body></html>".encode("utf-8")
        return {
            "ok": True,
            "product": (reading_spec or {}).get("part_number", {}).get("value") or "PART-001",
            "elapsed_ms": 12,
            "step_b64": base64.b64encode(step_b).decode(),
            "html_b64": base64.b64encode(html_b).decode(),
            "step_sha256": hashlib.sha256(step_b).hexdigest(),
            "html_sha256": hashlib.sha256(html_b).hexdigest(),
            "validation": {
                "solids": 5,
                "step_sha256": hashlib.sha256(step_b).hexdigest(),
                "part_labels": {"p1_housing": "P1 胶壳", "conductors": "铜芯"},
                "triangles_by_part": {"p1_housing": 100, "conductors": 80},
                "checks": [{"label": "总长", "expected": 450.0, "measured": 450.0, "tolerance": 5.0}],
                "notes": ["ok"],
                "independent_verification": {
                    "schema": "independent-verify-v1",
                    "mode": independent_verify_mode,
                    "reading_version": (reading_spec or {}).get("version", 1),
                    "counts": {"total": 1, "verified_pass": 1, "verified_fail": 0, "manual_required": 0, "unmatched": 0, "not_applicable": 0},
                    "auto_checked_rate": 1.0,
                    "auto_pass_rate": 1.0,
                    "blocking_failures": 0,
                    "items": [],
                },
            },
        }
    return _exec


def _make_stub_client_factory(
    *,
    reading_spec_arg: dict,
    review_json: dict | None = None,
    job_code: str = "PART_MANIFEST = {'p1_housing': {'label': 'P1 胶壳', 'role': 'outer_shell', 'expected_solids': 1}}\n",
    recorded_calls: list | None = None,
):
    def _factory(config):
        class _Client:
            def create_turn(self, *, system, messages, tools=None, max_tokens=4096):
                tool_names = [t.get("name") for t in (tools or [])]
                prompt_text = json.dumps(messages, ensure_ascii=False)
                if recorded_calls is not None:
                    recorded_calls.append({"model": config.model_name, "tools": tool_names, "system": system, "messages_text": prompt_text})

                if not tools:
                    # Blind reviewer call
                    payload = review_json or {
                        "part_number": {"status": "ok", "value": reading_spec_arg["part_number"]["value"], "page": 1, "note": "ok"},
                        "items": [
                            {"id": d["id"], "status": "ok", "value": d["value"], "present": None, "page": 1, "note": "ok"}
                            for d in reading_spec_arg.get("dimensions", [])
                            if d.get("source") == "drawing" and d.get("measure") in ("extent", "count", "pitch", "single_solid_extent")
                        ],
                    }
                    return ModelTurn(
                        text=json.dumps(payload, ensure_ascii=False),
                        thinking="",
                        tool_calls=[],
                        stop_reason="end_turn",
                        usage={"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0},
                        actual_model=config.model_name,
                        request_id="rev-1",
                        response_id="resp-rev-1",
                        elapsed_ms=5,
                        raw_assistant={"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)},
                    )

                if "submit_reading_spec" in tool_names:
                    return ModelTurn(
                        text="提交读图规格",
                        thinking="",
                        tool_calls=[ToolCall(id="tc-read-1", name="submit_reading_spec", arguments=reading_spec_arg)],
                        stop_reason="tool_use",
                        usage={"input_tokens": 200, "output_tokens": 80, "cache_read_input_tokens": 0},
                        actual_model=config.model_name,
                        request_id="read-1",
                        response_id="resp-read-1",
                        elapsed_ms=8,
                        raw_assistant={"role": "assistant", "content": "reading"},
                    )

                return ModelTurn(
                    text="提交建模脚本",
                    thinking="",
                    tool_calls=[
                        ToolCall(
                            id="tc-cad-1",
                            name="build_and_verify_cad",
                            arguments={
                                "part_number": reading_spec_arg["part_number"]["value"],
                                "title": reading_spec_arg.get("title") or "测试件",
                                "summary": "建模并验证",
                                "code": job_code,
                            },
                        )
                    ],
                    stop_reason="tool_use",
                    usage={"input_tokens": 300, "output_tokens": 120, "cache_read_input_tokens": 0},
                    actual_model=config.model_name,
                    request_id="mod-1",
                    response_id="resp-mod-1",
                    elapsed_ms=10,
                    raw_assistant={"role": "assistant", "content": "modeling"},
                )

        return _Client()

    return _factory


def _upload_and_claim(client: TestClient, img: bytes, *, filename="draw.png", user_hint=None, user_notes=None, attachments=None):
    batch_id = client.post("/api/batches", json={"request_key": f"b-{uuid.uuid4().hex[:8]}"}).json()["id"]
    data = {"client_file_key": f"f-{uuid.uuid4().hex[:8]}", "workflow": "dynamic"}
    if user_hint is not None:
        data["user_hint"] = user_hint
    if user_notes is not None:
        data["user_notes"] = user_notes
    files = [("file", (filename, img, "image/png"))]
    for idx, att_bytes in enumerate(attachments or [], 1):
        files.append(("attachments", (f"att-{idx}.png", att_bytes, "image/png")))
    up = client.post(f"/api/batches/{batch_id}/files", data=data, files=files)
    assert up.status_code == 202, up.text
    task_id = int(up.json()["task_id"])
    stage = claim("test-worker")
    assert stage is not None and int(stage["task_id"]) == task_id
    return task_id, stage


def _sample_spec(pn="0119-0595-001", length=450.0, parts=None):
    return {
        "part_number": {"value": pn, "source": "drawing", "page": 1, "bbox": [0.7, 0.8, 0.9, 0.88]},
        "title": "DC 电源控制线",
        "unit": "mm",
        "views": [],
        "parts": parts
        or [
            {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "conductors", "label": "内部铜芯", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1},
        ],
        "dimensions": [
            {
                "id": "D1",
                "desc": f"总长 {length}",
                "value": length,
                "tol": 5.0,
                "unit": "mm",
                "measure": "extent",
                "rank": "max",
                "of": "*",
                "source": "drawing",
                "page": 1,
            }
        ],
        "technical_notes": [],
    }


def test_l1_exact_reuse_zero_model_calls_and_bypass_conditions(account, client):
    admin_c, _, _ = _setup_admin_and_profiles(account["project"])
    img_a = _make_png((200, 210, 220))
    spec_a = _sample_spec("0119-0595-001", 450.0)

    # First run: normal full pipeline -> ZERO correction logs from pure LLM run!
    calls_1: list = []
    t1, st1 = _upload_and_claim(client, img_a, user_hint="0119-0595-001")
    assert run_dynamic_stage(
        st1,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, job_code="# baseline v1\n", recorded_calls=calls_1),
        cad_executor=_fake_cad_executor_factory(step_tag="orig-v1"),
    )
    assert len(calls_1) >= 2  # reading + review + modeling
    d1 = client.get(f"/api/tasks/{t1}/dynamic").json()
    assert d1["state"] == "published"
    with engine.connect() as conn:
        log_cnt = one(conn, "SELECT COUNT(*) AS c FROM reading_correction_log WHERE task_id=:tid", tid=t1)["c"]
        assert int(log_cnt) == 0  # pure model output must NOT write correction log!

    # Approve task 1 into library
    app_res = client.post(f"/api/tasks/{t1}/library", json={"drawing_version": "V1.0", "series_key": "SER-0119"})
    assert app_res.status_code == 200, app_res.text
    entry = app_res.json()

    # 1. L1 HIT: re-upload same drawing & part_number -> 0 model calls, 0 CAD calls, identical STEP & HTML SHAs!
    calls_l1: list = []
    cad_l1: list = []
    t2, st2 = _upload_and_claim(client, img_a, user_hint="0119-0595-001")
    assert run_dynamic_stage(
        st2,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_l1),
        cad_executor=_fake_cad_executor_factory(captured_specs=cad_l1, step_tag="should-not-run"),
    )
    assert calls_l1 == []
    assert cad_l1 == []
    d2 = client.get(f"/api/tasks/{t2}/dynamic").json()
    assert d2["state"] == "published"
    assert d2["library_mode"] == "l1"
    assert d2["library_refs"]["entries"][0]["id"] == entry["id"]
    assert d2["usage"]["input_tokens"] == 0
    assert d2["usage"]["output_tokens"] == 0
    assert d2["version"]["files"]["step"]["sha256"] == d1["version"]["files"]["step"]["sha256"]
    assert d2["version"]["files"]["html"]["sha256"] == d1["version"]["files"]["html"]["sha256"]
    rep_resp = client.get(f"/api/artifacts/{d2['version']['files']['report']['id']}/download")
    assert rep_resp.status_code == 200
    assert f"复用正式库条目 #{entry['id']}" in rep_resp.text.splitlines()[0]

    # Entry detail lists t2 in referencing_tasks
    lib_det = client.get(f"/api/library/{entry['id']}").json()
    assert any(rt["task_id"] == t2 and rt["library_mode"] == "l1" for rt in lib_det["referencing_tasks"])

    # 2. Bypass L1 via rerun?bypass_library=1 -> runs model!
    rr = client.post(f"/api/tasks/{t2}/dynamic/rerun", params={"bypass_library": "1"}, json={})
    assert rr.status_code == 200, rr.text
    st2_rerun = claim("test-worker")
    calls_bypass: list = []
    assert run_dynamic_stage(
        st2_rerun,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_bypass),
        cad_executor=_fake_cad_executor_factory(step_tag="bypass-v2"),
    )
    assert len(calls_bypass) >= 2

    # 3. With user_notes -> does NOT hit L1
    calls_notes: list = []
    t3, st3 = _upload_and_claim(client, img_a, user_hint="0119-0595-001", user_notes="把颜色改成红色")
    assert run_dynamic_stage(
        st3,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_notes),
        cad_executor=_fake_cad_executor_factory(step_tag="notes-run"),
    )
    assert len(calls_notes) >= 2
    assert client.get(f"/api/tasks/{t3}/dynamic").json()["library_mode"] != "l1"

    # 4. With attachment -> does NOT hit L1
    calls_att: list = []
    t4, st4 = _upload_and_claim(client, img_a, user_hint="0119-0595-001", attachments=[_make_png((50, 50, 50))])
    assert run_dynamic_stage(
        st4,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_att),
        cad_executor=_fake_cad_executor_factory(step_tag="att-run"),
    )
    assert len(calls_att) >= 2
    assert client.get(f"/api/tasks/{t4}/dynamic").json()["library_mode"] != "l1"

    # 5. Incompatible pipeline_signature -> does NOT hit L1
    with engine.begin() as conn:
        conn.execute(text("UPDATE library_entry SET pipeline_signature='d2d-v99.0' WHERE id=:id"), {"id": entry["id"]})
    calls_sig: list = []
    t5, st5 = _upload_and_claim(client, img_a, user_hint="0119-0595-001")
    assert run_dynamic_stage(
        st5,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_sig),
        cad_executor=_fake_cad_executor_factory(step_tag="sig-run"),
    )
    assert len(calls_sig) >= 2
    assert client.get(f"/api/tasks/{t5}/dynamic").json()["library_mode"] != "l1"

    # Restore signature, run one L1 task t6, then REVOKE entry -> t6 keeps snapshot, new t7 does NOT hit L1
    with engine.begin() as conn:
        conn.execute(text("UPDATE library_entry SET pipeline_signature='d2d-v1.0' WHERE id=:id"), {"id": entry["id"]})
    t6, st6 = _upload_and_claim(client, img_a, user_hint="0119-0595-001")
    assert run_dynamic_stage(st6, client_factory=_make_stub_client_factory(reading_spec_arg=spec_a), cad_executor=_fake_cad_executor_factory())
    assert client.get(f"/api/tasks/{t6}/dynamic").json()["library_mode"] == "l1"
    rep_t6_before = client.get(f"/api/artifacts/{client.get(f'/api/tasks/{t6}/dynamic').json()['version']['files']['report']['id']}/download").text

    assert admin_c.post(f"/api/library/{entry['id']}/revoke", json={"reason": "旧版作废"}).status_code == 200
    # Historical task t6 remains intact!
    d6_after = client.get(f"/api/tasks/{t6}/dynamic").json()
    assert d6_after["library_mode"] == "l1"
    assert d6_after["library_refs"]["entries"][0]["id"] == entry["id"]
    rep_t6_after = client.get(f"/api/artifacts/{d6_after['version']['files']['report']['id']}/download").text
    assert rep_t6_after == rep_t6_before

    # New task t7 does NOT hit revoked entry
    calls_rev: list = []
    t7, st7 = _upload_and_claim(client, img_a, user_hint="0119-0595-001")
    assert run_dynamic_stage(
        st7,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_a, recorded_calls=calls_rev),
        cad_executor=_fake_cad_executor_factory(step_tag="post-revoke"),
    )
    assert len(calls_rev) >= 2
    assert client.get(f"/api/tasks/{t7}/dynamic").json()["library_mode"] != "l1"


def test_l2_diff_and_old_script_injection_and_l3_inferred_only_with_conflict(account, client):
    admin_c, _, _ = _setup_admin_and_profiles(account["project"])
    # Create admin series rule for WLDCF9-03
    assert admin_c.post(
        "/api/admin/library/series-rules",
        json={"pattern": r"^WLDCF9-03\d+", "series_key": "WLDCF9-03"},
    ).status_code == 200

    # Baseline drawing #1 -> approve into library
    img_1 = _make_png((180, 190, 200))
    spec_1 = _sample_spec(
        "WLDCF9-031110059",
        450.0,
        parts=[
            {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "conductors", "label": "内部铜芯", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1},
            {"part_id": "inner_sleeve", "label": "内部护套", "role": "sleeve", "expected_solids": 1, "source": "inferred", "page": 1},
        ],
    )
    old_script = "# UNIQUE_OLD_BASELINE_SCRIPT_TOKEN_450\nPART_MANIFEST = {}\n"
    t1, st1 = _upload_and_claim(client, img_1, user_hint="WLDCF9-031110059")
    assert run_dynamic_stage(
        st1,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_1, job_code=old_script),
        cad_executor=_fake_cad_executor_factory(step_tag="base-1"),
    )
    entry1 = client.post(f"/api/tasks/{t1}/library", json={"drawing_version": "V1.0"}).json()
    assert entry1["series_key"] == "WLDCF9-03"

    # L2: Same part_number, DIFFERENT drawing_sha, length changed 450 -> 520
    img_2 = _make_png((190, 200, 210))
    spec_2 = _sample_spec("WLDCF9-031110059", 520.0)
    calls_l2: list = []
    cad_l2: list = []
    t2, st2 = _upload_and_claim(client, img_2, user_hint="WLDCF9-031110059")
    assert run_dynamic_stage(
        st2,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_2, recorded_calls=calls_l2),
        cad_executor=_fake_cad_executor_factory(captured_specs=cad_l2, step_tag="l2-mod"),
    )
    # Reading, blind review, modeling, and CAD verification ALL executed!
    assert any(not c["tools"] for c in calls_l2)  # blind review ran
    modeling_call = next(c for c in calls_l2 if "build_and_verify_cad" in c["tools"])
    assert "UNIQUE_OLD_BASELINE_SCRIPT_TOKEN_450" in modeling_call["messages_text"]
    assert "450" in modeling_call["messages_text"] and "520" in modeling_call["messages_text"]
    assert len(cad_l2) == 1
    d2 = client.get(f"/api/tasks/{t2}/dynamic").json()
    assert d2["library_mode"] == "l2"
    assert "D1" in d2["library_refs"]["changed_item_ids"]
    rep2 = client.get(f"/api/artifacts/{d2['version']['files']['report']['id']}/download").text
    assert f"相对正式库 #{entry1['id']} 的变化项" in rep2

    # L3: Different part_number in SAME series WLDCF9-03; current drawing explicitly declares conductors=6 (conflicts with library's 4!)
    img_3 = _make_png((150, 170, 190))
    spec_3 = _sample_spec(
        "WLDCF9-031110060",
        300.0,
        parts=[
            {"part_id": "p1_housing", "label": "P1 胶壳", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "conductors", "label": "图纸明示 6 芯", "role": "conductor", "expected_solids": 6, "source": "drawing", "page": 1},
        ],
    )
    calls_l3: list = []
    t3, st3 = _upload_and_claim(client, img_3, user_hint="WLDCF9-031110060")
    assert run_dynamic_stage(
        st3,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_3, recorded_calls=calls_l3),
        cad_executor=_fake_cad_executor_factory(step_tag="l3-mod"),
    )
    d3 = client.get(f"/api/tasks/{t3}/dynamic").json()
    assert d3["library_mode"] == "l3"
    # inner_sleeve (inferred) injected with basis=library:entry1.id; drawing dimension 450 NOT injected!
    injected_ids = [p["part_id"] for p in d3["library_refs"]["injected_parts"]]
    assert injected_ids == ["inner_sleeve"]
    assert d3["library_refs"]["injected_parts"][0]["basis"] == f"library:{entry1['id']}"
    # Conflict on conductors recorded and drawing wins!
    assert len(d3["library_refs"]["conflicts"]) == 1
    assert d3["library_refs"]["conflicts"][0]["part_id"] == "conductors"
    modeling_call_l3 = next(c for c in calls_l3 if "build_and_verify_cad" in c["tools"])
    assert "inner_sleeve" in modeling_call_l3["messages_text"]
    assert "450" not in modeling_call_l3["messages_text"]
    rep3 = client.get(f"/api/artifacts/{d3['version']['files']['report']['id']}/download").text
    assert "## 正式库" in rep3
    assert "冲突" in rep3 and "以本次图纸为准" in rep3


def test_correction_logs_on_confirmation_and_notes_rerun(account, client):
    _setup_admin_and_profiles(account["project"])
    img = _make_png((230, 210, 190))
    spec_v1 = _sample_spec("0119-CORR-001", 450.0)
    # Blind reviewer disagrees on D1 (reads 480) -> triggers needs_confirmation
    disputed_review = {
        "part_number": {"status": "ok", "value": "0119-CORR-001", "page": 1, "note": "ok"},
        "items": [{"id": "D1", "status": "ok", "value": 480.0, "present": None, "page": 1, "note": "reads 480"}],
    }
    t1, st1 = _upload_and_claim(client, img, user_hint="0119-CORR-001")
    assert run_dynamic_stage(
        st1,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_v1, review_json=disputed_review),
        cad_executor=_fake_cad_executor_factory(),
    )
    assert client.get(f"/api/tasks/{t1}/dynamic").json()["state"] == "needs_confirmation"

    # Confirm D1=480 -> must log trigger='confirmation'
    cf = client.post(f"/api/tasks/{t1}/dynamic/confirm", json={"answer": "D1=480"})
    assert cf.status_code == 200, cf.text
    st1_resume = claim("test-worker")
    assert run_dynamic_stage(
        st1_resume,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_v1),
        cad_executor=_fake_cad_executor_factory(),
    )
    with engine.connect() as conn:
        conf_logs = rows(
            conn,
            "SELECT * FROM reading_correction_log WHERE task_id=:tid AND `trigger`='confirmation'",
            tid=t1,
        )
        assert len(conf_logs) >= 1
        assert any("D1" in r["field_path"] for r in conf_logs)

    # Modify notes via PUT /dynamic/notes + POST /dynamic/rerun -> must log trigger='notes_rerun'
    assert client.put(f"/api/tasks/{t1}/dynamic/notes", json={"user_notes": "总长改为 500 mm"}).status_code == 200
    assert client.post(f"/api/tasks/{t1}/dynamic/rerun", json={}).status_code == 200
    st1_rerun = claim("test-worker")
    spec_after_notes = _sample_spec("0119-CORR-001", 500.0)
    assert run_dynamic_stage(
        st1_rerun,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_after_notes),
        cad_executor=_fake_cad_executor_factory(),
    )
    with engine.connect() as conn:
        note_logs = rows(
            conn,
            "SELECT * FROM reading_correction_log WHERE task_id=:tid AND `trigger`='notes_rerun'",
            tid=t1,
        )
        assert len(note_logs) >= 2  # user_notes diff + reading_spec D1 diff!
        paths = [r["field_path"] for r in note_logs]
        assert "user_notes" in paths
        assert any("D1" in p for p in paths)


def test_l3_manifest_extraction_l2_naming_hint_and_upload_bypass_library(account, client):
    admin_c, _, _ = _setup_admin_and_profiles(account["project"])
    # Series rule ^M08-TEST -> M08-TEST-SERIES
    assert (
        admin_c.post(
            "/api/admin/library/series-rules",
            json={"pattern": r"^M08-TEST", "series_key": "M08-TEST-SERIES", "note": "test rule"},
        ).status_code
        == 200
    )

    # 1. Seed task where reading_spec.parts has ONLY drawing parts, while validation.part_manifest adds 4 internal parts
    img_seed = _make_png((201, 202, 203))
    spec_seed = {
        "part_number": {"value": "M08-TEST-010", "source": "drawing", "page": 1},
        "title": "M8 连接器",
        "unit": "mm",
        "parts": [
            {"part_id": "metal_shell", "label": "金属壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "sockets", "label": "插孔", "role": "pin", "expected_solids": 3, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {"id": "shell_len", "desc": "总长", "value": 42.0, "tol": 0.5, "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1, "bbox": [0.1, 0.1, 0.5, 0.2]},
            {"id": "mount_bores", "desc": "安装孔直径", "value": 6.0, "tol": 0.0, "measure": "hole_diameter", "of": "metal_shell", "axis": "z", "count": 4, "source": "drawing", "page": 1, "bbox": [0.2, 0.6, 0.6, 0.7]},
        ],
        "technical_notes": [],
    }

    def _cad_with_extra_manifest(code: str, *, reading_spec=None, independent_verify_mode="shadow"):
        res = _fake_cad_executor_factory(step_tag="seed-m08")(
            code, reading_spec=reading_spec, independent_verify_mode=independent_verify_mode
        )
        res["validation"]["part_manifest"] = {
            "metal_shell": {"label": "金属壳", "role": "metal_shell", "expected_solids": 1},
            "sockets": {"label": "插孔", "role": "pin", "expected_solids": 3},
            "conductors": {"label": "内部铜芯", "role": "conductor", "expected_solids": 3},
            "cable_jacket": {"label": "电缆外被 Ø5.6", "role": "cable_jacket", "expected_solids": 1},
            "core_sleeves": {"label": "芯线绝缘", "role": "cable_core", "expected_solids": 3},
            "screws": {"label": "压线螺钉", "role": "fastener", "expected_solids": 3},
        }
        res["validation"]["notes"] = [
            "图纸未示，按常识补全：压线螺钉、内部0.20 mm²铜芯及Ø5.6电缆样段为装配示意。",
        ]
        return res

    t_seed, st_seed = _upload_and_claim(client, img_seed, user_hint="M08-TEST-010")
    assert run_dynamic_stage(
        st_seed,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_seed),
        cad_executor=_cad_with_extra_manifest,
    )
    ap = client.post(f"/api/tasks/{t_seed}/library", json={"series_key": "M08-TEST-SERIES"})
    assert ap.status_code == 200, ap.text
    entry_id = ap.json()["id"]

    # 2. Same-series new drawing hits L3 and extracts all 4 extra PART_MANIFEST internal parts (zero dims!)
    img_sib = _make_png((204, 205, 206))
    spec_sib = {
        "part_number": {"value": "M08-TEST-020", "source": "drawing", "page": 1},
        "title": "M8 同系列连接器",
        "unit": "mm",
        "parts": [
            {"part_id": "metal_shell", "label": "金属壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "pins", "label": "公针", "role": "pin", "expected_solids": 3, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {"id": "shell_len", "desc": "总长", "value": 45.0, "tol": 0.5, "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1},
        ],
        "technical_notes": [],
    }
    calls_sib: list = []
    t_sib, st_sib = _upload_and_claim(client, img_sib)
    assert run_dynamic_stage(
        st_sib,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_sib, recorded_calls=calls_sib),
        cad_executor=_fake_cad_executor_factory(step_tag="sib-m08"),
    )
    d_sib = client.get(f"/api/tasks/{t_sib}/dynamic").json()
    assert d_sib["library_mode"] == "l3"
    assert {p["part_id"] for p in d_sib["library_refs"]["injected_parts"]} == {
        "conductors", "cable_jacket", "core_sleeves", "screws",
    }
    assert all(p["basis"] == f"library:{entry_id}" for p in d_sib["library_refs"]["injected_parts"])
    mod_call = next(c for c in calls_sib if "build_and_verify_cad" in c["tools"])
    assert "conductors" in mod_call["messages_text"]
    assert "压线螺钉" in mod_call["messages_text"]
    assert "42.0" not in mod_call["messages_text"]
    assert "5.6" not in mod_call["messages_text"]

    # 3. L2 new revision receives naming hint ONLY in reading phase (NOT blind review) and detects rename
    img_l2 = _make_png((207, 208, 209))
    spec_l2 = {
        "part_number": {"value": "M08-TEST-010", "source": "drawing", "page": 1},
        "title": "M8 连接器新版",
        "unit": "mm",
        "parts": [
            {"part_id": "metal_shell", "label": "金属壳", "role": "metal_shell", "expected_solids": 1, "source": "drawing", "page": 1},
            {"part_id": "sockets", "label": "插孔", "role": "pin", "expected_solids": 3, "source": "drawing", "page": 1},
        ],
        "dimensions": [
            {"id": "shell_len", "desc": "总长", "value": 48.0, "tol": 0.5, "measure": "extent", "rank": "max", "of": "*", "source": "drawing", "page": 1, "bbox": [0.1, 0.1, 0.5, 0.2]},
            {"id": "mounting_bores", "desc": "安装孔直径", "value": 6.0, "tol": 0.0, "measure": "hole_diameter", "of": "metal_shell", "axis": "z", "count": 4, "source": "drawing", "page": 1, "bbox": [0.2, 0.6, 0.6, 0.7]},
        ],
        "technical_notes": [],
    }
    calls_l2: list = []
    t_l2, st_l2 = _upload_and_claim(client, img_l2, user_hint="M08-TEST-010")
    assert run_dynamic_stage(
        st_l2,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_l2, recorded_calls=calls_l2),
        cad_executor=_fake_cad_executor_factory(step_tag="l2-m08"),
    )
    read_call = next(c for c in calls_l2 if "submit_reading_spec" in c["tools"])
    rev_call = next(c for c in calls_l2 if not c["tools"])
    assert "mount_bores" in read_call["messages_text"]
    assert "正式库 L2 尺寸命名提示" in read_call["messages_text"]
    assert "正式库 L2 尺寸命名提示" not in rev_call["messages_text"]
    d_l2 = client.get(f"/api/tasks/{t_l2}/dynamic").json()
    assert d_l2["library_mode"] == "l2"
    assert d_l2["library_refs"]["diff"]["renamed"][0]["label"] == "改名：mount_bores → mounting_bores"
    assert d_l2["library_refs"]["changed_item_ids"] == ["shell_len"]

    # 4. Upload with bypass_library=true bypasses L1/L2/L3 completely
    b_resp = client.post("/api/batches", json={"request_key": f"bypass-{uuid.uuid4().hex[:8]}"})
    assert b_resp.status_code == 200
    u_resp = client.post(
        f"/api/batches/{b_resp.json()['id']}/files",
        data={"client_file_key": "bp1", "workflow": "dynamic", "user_hint": "M08-TEST-010", "bypass_library": "true"},
        files={"file": ("M08-TEST-010.png", img_seed, "image/png")},
    )
    assert u_resp.status_code == 202, u_resp.text
    t_bp = u_resp.json()["task_id"]
    st_bp = claim("test-worker")
    calls_bp: list = []
    assert run_dynamic_stage(
        st_bp,
        client_factory=_make_stub_client_factory(reading_spec_arg=spec_seed, recorded_calls=calls_bp),
        cad_executor=_fake_cad_executor_factory(step_tag="bp-m08"),
    )
    assert len(calls_bp) >= 2
    assert client.get(f"/api/tasks/{t_bp}/dynamic").json()["library_mode"] is None

