import json
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.auth import current_user, require_owner_if_own, require_workspace_access
from app.db import engine, one, rows
from app.external_research import summarize_external_research_for_api
from app.item_reviews import load_item_reviews, revision_token
from app.library import (
    compute_reading_spec_diff,
    extract_drawing_version,
    get_active_library_entry_for_task,
    record_correction_logs,
)
from app.m1_sample import checked_blob
from app.m2_versions import VERSION_SELECT, metadata
from app.model_config import detect_model_family, resolve_and_validate_reviewer_selection
from app.queue import event
from app.reading_spec import apply_user_confirmation_to_reading_spec, parse_confirmation_updates
from app.supplements import (
    MAX_ATTACHMENT_BYTES,
    SOURCE_KIND_MIME,
    insert_attachments,
    load_task_attachments,
    normalize_user_notes,
    serialize_attachment,
)

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]


class ConfirmAnswer(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)


class RerunRequest(BaseModel):
    profile_id: int | None = Field(default=None, gt=0)
    reviewer_profile_id: int | None = Field(default=None, gt=0)
    clear_reviewer: bool = False
    user_hint: str | None = Field(default=None, max_length=1000)
    user_notes: str | None = Field(default=None, max_length=4000)
    refresh_external: bool = False


class UpdateNotesRequest(BaseModel):
    user_notes: str | None = Field(default=None, max_length=4000)


def _load_dynamic_task(conn, task_id: int, user_id: int, *, write: bool = False):
    row = one(conn, """SELECT r.*, t.state AS task_state, s.filename, s.sha AS source_sha_bytes, LOWER(HEX(s.sha)) AS source_sha256,
        b.user_id AS owner_user_id,
        q.id AS stage_id, q.state AS stage_state, q.attempts, q.error_text AS stage_error, q.output_sha,
        u.login AS answered_by_login,
        mp.provider_type AS mp_provider_type, mp.base_url AS mp_base_url, mp.model_name AS mp_model_name,
        rp.provider_type AS rp_provider_type, rp.base_url AS rp_base_url, rp.model_name AS rp_model_name
        FROM dynamic_run r
        JOIN product_task t ON t.id=r.task_id
        JOIN source_file s ON s.id=t.source_id
        JOIN upload_batch b ON b.id=s.batch_id
        JOIN task_stage q ON q.task_id=t.id AND q.stage_name='dynamic_convert'
        LEFT JOIN app_user u ON u.id=r.answered_by
        LEFT JOIN project_model_profile mp ON mp.id=r.profile_id
        LEFT JOIN project_model_profile rp ON rp.id=r.reviewer_profile_id
        WHERE r.task_id=:task""", task=task_id)
    if not row:
        raise HTTPException(404, "动态转化任务不存在")
    access = require_workspace_access(conn, user_id, write=write)
    require_owner_if_own(access, row["owner_user_id"], user_id, detail="动态转化任务不存在")
    return row


def _read_blob(conn, sha: bytes | None) -> bytes | None:
    if not sha:
        return None
    item = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=sha)
    return checked_blob(item["body"], sha) if item else None


@router.get("/tasks/{task_id}/dynamic")
def dynamic_detail(task_id: int, user: User):
    with engine.connect() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"])
        manifest_raw = _read_blob(conn, row["output_sha"])
        manifest = json.loads(manifest_raw) if manifest_raw else None
        validation_raw = _read_blob(conn, row["validation_sha"])
        validation = json.loads(validation_raw) if validation_raw else None
        job_raw = _read_blob(conn, row["job_code_sha"])
        job_code = job_raw.decode("utf-8", errors="replace") if job_raw else None
        reading_raw = _read_blob(conn, row.get("reading_sha"))
        reading_spec = json.loads(reading_raw) if reading_raw else None
        review_diff_raw = _read_blob(conn, row.get("review_diff_sha"))
        review_diff = json.loads(review_diff_raw) if review_diff_raw else None
        ext_raw = _read_blob(conn, row.get("external_research_sha"))
        ext_snapshot = json.loads(ext_raw) if ext_raw else None
        attachments = [serialize_attachment(a) for a in load_task_attachments(conn, task_id)]
        ver = one(conn, VERSION_SELECT + " WHERE v.task_id=:task", task=task_id)
        reviews = load_item_reviews(conn, {ver["id"]: revision_token(ver)})[ver["id"]] if ver else {}
        lib_entry = get_active_library_entry_for_task(conn, task_id)

    modeling_name = row["model_name"] or row["mp_model_name"]
    modeling_family = (
        detect_model_family(modeling_name, row["mp_provider_type"], row["mp_base_url"]) if modeling_name else None
    )
    rev_name = row["reviewer_model_name"] or row["rp_model_name"]
    rev_family = (
        detect_model_family(rev_name, row["rp_provider_type"], row["rp_base_url"])
        if (rev_name or row["reviewer_profile_id"] is not None)
        else None
    )

    steps_list = json.loads(row["steps_json"]) if row["steps_json"] else []
    ext_summary = summarize_external_research_for_api(ext_snapshot)
    if ext_summary is not None and any(isinstance(s, dict) and s.get("kind") == "external_research_cached" for s in steps_list):
        ext_summary["cached"] = True

    return {
        "task_id": row["task_id"],
        "filename": row["filename"],
        "source_kind": row["source_kind"],
        "source_sha256": row["source_sha256"],
        "state": row["task_state"],
        "stage_state": row["stage_state"],
        "attempts": row["attempts"],
        "user_hint": row["user_hint"],
        "user_notes": row.get("user_notes"),
        "attachments": attachments,
        "part_number": row["part_number"],
        "title": row["title"],
        "profile_id": row["profile_id"],
        "provider_name": row["provider_name"],
        "model_protocol": row["model_protocol"],
        "model_name": row["model_name"],
        "model_family": modeling_family,
        "reviewer_profile_id": row["reviewer_profile_id"],
        "reviewer_provider_name": row["reviewer_provider_name"],
        "reviewer_model_protocol": row["reviewer_model_protocol"],
        "reviewer_model_name": rev_name,
        "reviewer_model_family": rev_family,
        "error_text": row["error_text"] or row["stage_error"],
        "pages": manifest.get("pages", []) if manifest else [],
        "image_keys": list((manifest.get("images") or {}).keys()) if manifest else [],
        "steps": steps_list,
        "pending_question": json.loads(row["pending_question"]) if row["pending_question"] else None,
        "answer_text": row["answer_text"],
        "answered_by": row["answered_by_login"],
        "answered_at": row["answered_at"].isoformat(timespec="seconds") + "Z" if row["answered_at"] else None,
        "usage": json.loads(row["usage_json"]) if row["usage_json"] else None,
        "validation": validation,
        "item_reviews": reviews,
        "reading_version": int(row.get("reading_version") or 0),
        "reading_spec": reading_spec,
        "review_diff": review_diff,
        "library_mode": row.get("library_mode"),
        "library_refs": json.loads(row["library_refs_json"]) if isinstance(row.get("library_refs_json"), (str, bytes)) else row.get("library_refs_json"),
        "bypass_library": bool(row.get("bypass_library")),
        "library_entry": lib_entry,
        "external_research": ext_summary,
        "refresh_external": bool(row.get("refresh_external")),
        "job_code": job_code,
        "version": metadata(ver) if ver else None,
    }


@router.get("/tasks/{task_id}/dynamic/images/{key}")
def dynamic_image(task_id: int, key: str, user: User):
    with engine.connect() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"])
        manifest_raw = _read_blob(conn, row["output_sha"])
        manifest = json.loads(manifest_raw) if manifest_raw else {}
        sha_hex = (manifest.get("images") or {}).get(key)
        if not sha_hex:
            raise HTTPException(404, "图像不存在")
        body = _read_blob(conn, bytes.fromhex(sha_hex))
        if not body:
            raise HTTPException(404, "图像内容缺失")
    return Response(body, media_type="image/png", headers={"X-Content-SHA256": sha_hex})


@router.post("/tasks/{task_id}/dynamic/confirm")
def confirm_dynamic(task_id: int, data: ConfirmAnswer, user: User):
    answer_text = data.answer.strip()
    if not answer_text:
        raise HTTPException(422, "请填写确认内容")
    with engine.begin() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"], write=True)
        stage = one(conn, "SELECT * FROM task_stage WHERE id=:id FOR UPDATE", id=row["stage_id"])
        if stage["state"] != "waiting" or not row["pending_question"]:
            raise HTTPException(409, "当前任务没有待确认项")
        conn.execute(text("""UPDATE dynamic_run SET
            answer_text=:answer, answered_by=:user, answered_at=UTC_TIMESTAMP(6),
            pending_question=NULL, error_text=NULL
            WHERE task_id=:task"""),
            {"answer": answer_text, "user": user["id"], "task": task_id})
        conn.execute(text("""UPDATE task_stage SET state='ready', ready_at=UTC_TIMESTAMP(6),
            error_code=NULL, error_text=NULL WHERE id=:id"""), {"id": stage["id"]})
        conn.execute(text("UPDATE product_task SET state='queued' WHERE id=:id"), {"id": task_id})
        event(conn, stage, "confirmation_resumed", {"operator_id": user["id"], "answer": answer_text[:200]})
        prev_spec_raw = _read_blob(conn, row.get("reading_sha"))
        prev_diff_raw = _read_blob(conn, row.get("review_diff_sha"))
        prev_spec = json.loads(prev_spec_raw) if prev_spec_raw else None
        prev_diff = json.loads(prev_diff_raw) if prev_diff_raw else None
        log_entries = []
        if isinstance(prev_spec, dict):
            updates = parse_confirmation_updates(answer_text, prev_spec, review_diff=prev_diff)
            try:
                next_spec = apply_user_confirmation_to_reading_spec(prev_spec, answer_text, updates, drawing=None)
                spec_diff = compute_reading_spec_diff(prev_spec, next_spec)
                for item in spec_diff["items"]:
                    log_entries.append({**item, "reason": answer_text})
            except ValueError:
                pass
        if not log_entries:
            log_entries.append({"field_path": "confirmation", "before": None, "after": {"answer": answer_text}, "reason": answer_text})
        record_correction_logs(
            conn,
            task_id=task_id,
            drawing_sha=bytes(row["source_sha_bytes"]),
            part_number=row.get("part_number") or ((prev_spec or {}).get("part_number") or {}).get("value"),
            drawing_version=extract_drawing_version(prev_spec),
            trigger="confirmation",
            entries=log_entries,
            operator_id=user["id"],
        )
    return {"task_id": task_id, "resumed": True}


@router.post("/tasks/{task_id}/dynamic/rerun")
def rerun_dynamic(
    task_id: int,
    data: RerunRequest,
    user: User,
    bypass_library: bool = False,
    refresh_external: bool = False,
):
    eff_refresh_external = bool(refresh_external or data.refresh_external)
    with engine.begin() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"], write=True)
        stage = one(conn, "SELECT * FROM task_stage WHERE id=:id FOR UPDATE", id=row["stage_id"])
        if stage["state"] == "running":
            raise HTTPException(409, "当前任务正在执行中，请等待本轮结束后再切换模型重跑")
        profile_id = data.profile_id
        provider_name = None
        if profile_id is not None:
            prof = one(
                conn,
                "SELECT id,name FROM project_model_profile WHERE id=:id AND project_id=:p AND enabled=TRUE",
                id=profile_id,
                p=row["project_id"],
            )
            if not prof:
                raise HTTPException(422, "所选模型供应商不存在或未启用")
            provider_name = prof["name"]
        reviewer_cfg = resolve_and_validate_reviewer_selection(
            conn,
            row["project_id"],
            modeling_profile_id=profile_id,
            reviewer_profile_id=data.reviewer_profile_id,
            disable_reviewer=data.clear_reviewer,
        )
        next_hint = row["user_hint"] if data.user_hint is None else (data.user_hint.strip() or None)
        next_notes = row.get("user_notes") if data.user_notes is None else normalize_user_notes(data.user_notes)

        # Check if user modified notes since last run (either via PUT /notes or inline in rerun)
        last_run_ev = one(
            conn,
            """SELECT COALESCE(MAX(id), 0) AS max_id FROM stage_event
               WHERE stage_id=:sid AND kind IN ('accepted', 'published', 'rerun_requested', 'dynamic_failed')""",
            sid=stage["id"],
        )
        last_run_ev_id = int(last_run_ev["max_id"] or 0) if last_run_ev else 0
        note_evs = rows(
            conn,
            """SELECT detail FROM stage_event
               WHERE stage_id=:sid AND kind='notes_updated' AND id>:min_id
               ORDER BY id ASC""",
            sid=stage["id"],
            min_id=last_run_ev_id,
        )
        notes_changed = bool(note_evs) or (next_notes != row.get("user_notes"))
        prev_notes_for_log = row.get("user_notes")
        if note_evs:
            try:
                first_det = json.loads(note_evs[0]["detail"]) if isinstance(note_evs[0]["detail"], (str, bytes)) else note_evs[0]["detail"]
                if isinstance(first_det, dict) and "before" in first_det:
                    prev_notes_for_log = first_det["before"]
            except ValueError:
                pass
        prev_reading_sha_hex = bytes(row["reading_sha"]).hex() if row.get("reading_sha") else None
        if notes_changed:
            prev_spec_raw = _read_blob(conn, row.get("reading_sha"))
            prev_spec = json.loads(prev_spec_raw) if prev_spec_raw else None
            record_correction_logs(
                conn,
                task_id=task_id,
                drawing_sha=bytes(row["source_sha_bytes"]),
                part_number=row.get("part_number"),
                drawing_version=extract_drawing_version(prev_spec),
                trigger="notes_rerun",
                entries=[
                    {
                        "field_path": "user_notes",
                        "before": {"user_notes": prev_notes_for_log},
                        "after": {"user_notes": next_notes},
                        "reason": next_notes or "修改补充描述后重跑",
                    }
                ],
                operator_id=user["id"],
            )

        conn.execute(text("""UPDATE dynamic_run SET
            profile_id=:pid, provider_name=:pname,
            reviewer_profile_id=:rpid, reviewer_provider_name=:rpname,
            reviewer_model_protocol=:rproto, reviewer_model_name=:rmodel,
            reading_sha=NULL, reading_version=0, review_diff_sha=NULL,
            external_research_sha=NULL, refresh_external=:refresh_ext,
            library_mode=NULL, library_refs_json=NULL, bypass_library=:bypass,
            answer_text=NULL, answered_by=NULL, answered_at=NULL,
            user_hint=:hint, user_notes=:notes, pending_question=NULL, error_text=NULL
            WHERE task_id=:task"""),
            {
                "pid": profile_id,
                "pname": provider_name,
                "rpid": reviewer_cfg.profile_id if reviewer_cfg else None,
                "rpname": (reviewer_cfg.provider_name or reviewer_cfg.model_name) if reviewer_cfg else None,
                "rproto": reviewer_cfg.protocol if reviewer_cfg else None,
                "rmodel": reviewer_cfg.model_name if reviewer_cfg else None,
                "refresh_ext": 1 if eff_refresh_external else 0,
                "bypass": 1 if bypass_library else 0,
                "hint": next_hint,
                "notes": next_notes,
                "task": task_id,
            })
        conn.execute(text("""UPDATE task_stage SET state='ready', ready_at=UTC_TIMESTAMP(6),
            error_code=NULL, error_text=NULL WHERE id=:id"""), {"id": stage["id"]})
        conn.execute(text("UPDATE product_task SET state='queued' WHERE id=:id"), {"id": task_id})
        event(
            conn,
            stage,
            "rerun_requested",
            {
                "operator_id": user["id"],
                "profile_id": profile_id,
                "provider_name": provider_name,
                "reviewer_profile_id": reviewer_cfg.profile_id if reviewer_cfg else None,
                "reviewer_provider_name": (reviewer_cfg.provider_name or reviewer_cfg.model_name) if reviewer_cfg else None,
                "bypass_library": bool(bypass_library),
                "refresh_external": eff_refresh_external,
                "notes_changed": bool(notes_changed),
                "prev_reading_sha": prev_reading_sha_hex if notes_changed else None,
            },
        )
    return {
        "task_id": task_id,
        "profile_id": profile_id,
        "provider_name": provider_name,
        "reviewer_profile_id": reviewer_cfg.profile_id if reviewer_cfg else None,
        "reviewer_provider_name": (reviewer_cfg.provider_name or reviewer_cfg.model_name) if reviewer_cfg else None,
        "reviewer_model_name": reviewer_cfg.model_name if reviewer_cfg else None,
        "reviewer_model_family": (
            detect_model_family(reviewer_cfg.model_name, reviewer_cfg.provider_type, reviewer_cfg.base_url)
            if reviewer_cfg
            else None
        ),
        "bypass_library": bool(bypass_library),
        "refresh_external": eff_refresh_external,
        "queued": True,
    }


@router.get("/tasks/{task_id}/attachments")
def list_task_attachments(task_id: int, user: User):
    with engine.connect() as conn:
        _load_dynamic_task(conn, task_id, user["id"], write=False)
        return [serialize_attachment(a) for a in load_task_attachments(conn, task_id)]


@router.post("/tasks/{task_id}/attachments")
def add_task_attachment(
    task_id: int,
    user: User,
    file: Annotated[UploadFile, File()],
    note: Annotated[str | None, Form(max_length=200)] = None,
):
    """Add a supplementary attachment (takes effect on the next run)."""
    body = file.file.read(MAX_ATTACHMENT_BYTES + 1)
    filename = (file.filename or "attachment").replace("\\", "/").rsplit("/", 1)[-1]
    with engine.begin() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"], write=True)
        stage = one(conn, "SELECT * FROM task_stage WHERE id=:id FOR UPDATE", id=row["stage_id"])
        if stage["state"] == "running":
            raise HTTPException(409, "当前任务正在执行中，请等待本轮结束后再添加补充附件")
        inserted = insert_attachments(conn, task_id, user["id"], [(filename, body, note)])
    return {
        **serialize_attachment(inserted[0]),
        "effect_note": "补充附件已保存，将在下次运行生效",
    }


@router.delete("/tasks/{task_id}/attachments/{attachment_id}")
def delete_task_attachment(task_id: int, attachment_id: int, user: User):
    """Remove a supplementary attachment association (takes effect on the next run)."""
    with engine.begin() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"], write=True)
        stage = one(conn, "SELECT * FROM task_stage WHERE id=:id FOR UPDATE", id=row["stage_id"])
        if stage["state"] == "running":
            raise HTTPException(409, "当前任务正在执行中，请等待本轮结束后再删除补充附件")
        res = conn.execute(
            text("DELETE FROM dynamic_attachment WHERE id=:aid AND task_id=:tid"),
            {"aid": attachment_id, "tid": task_id},
        )
        if res.rowcount == 0:
            raise HTTPException(404, "补充附件不存在")
    return {"deleted": True, "id": attachment_id, "effect_note": "补充附件已移除，将在下次运行生效"}


@router.get("/tasks/{task_id}/attachments/{attachment_id}/content")
def get_task_attachment_content(task_id: int, attachment_id: int, user: User):
    with engine.connect() as conn:
        _load_dynamic_task(conn, task_id, user["id"], write=False)
        att = one(
            conn,
            "SELECT id, sha, filename, source_kind FROM dynamic_attachment WHERE id=:aid AND task_id=:tid",
            aid=attachment_id,
            tid=task_id,
        )
        if not att:
            raise HTTPException(404, "补充附件不存在")
        body = _read_blob(conn, att["sha"])
        if body is None:
            raise HTTPException(404, "补充附件内容缺失")
        media_type = SOURCE_KIND_MIME.get(att["source_kind"], "application/octet-stream")
        sha_hex = att["sha"].hex()
    return Response(body, media_type=media_type, headers={"X-Content-SHA256": sha_hex})


@router.put("/tasks/{task_id}/dynamic/notes")
def update_dynamic_notes(task_id: int, data: UpdateNotesRequest, user: User):
    """Update per-task user description notes (takes effect on the next run)."""
    notes = normalize_user_notes(data.user_notes)
    with engine.begin() as conn:
        row = _load_dynamic_task(conn, task_id, user["id"], write=True)
        stage = one(conn, "SELECT * FROM task_stage WHERE id=:id FOR UPDATE", id=row["stage_id"])
        if stage["state"] == "running":
            raise HTTPException(409, "当前任务正在执行中，请等待本轮结束后再修改补充描述")
        conn.execute(
            text("UPDATE dynamic_run SET user_notes=:notes WHERE task_id=:task"),
            {"notes": notes, "task": task_id},
        )
        if notes != row.get("user_notes"):
            event(
                conn,
                stage,
                "notes_updated",
                {"before": row.get("user_notes"), "after": notes, "operator_id": user["id"]},
            )
    return {"task_id": task_id, "user_notes": notes, "effect_note": "补充描述已保存，将在下次运行生效"}
