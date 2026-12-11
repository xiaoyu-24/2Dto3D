import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import text

from app.auth import require_member_access, require_owner_if_own, require_workspace_access
from app.db import engine, one
from app.drawing_input import detect_source_kind
from app.model_config import resolve_and_validate_reviewer_selection
from app.supplements import (
    MAX_ATTACHMENTS_PER_TASK,
    insert_attachments,
    normalize_attachment_note,
    normalize_user_notes,
    validate_attachment,
)

MAX_PDF_BYTES = 32 * 1024 * 1024


def put_bytes(conn, body: bytes):
    sha = hashlib.sha256(body).digest()
    conn.execute(
        text(
            """INSERT INTO file_bytes (sha,byte_count,body) VALUES (:sha,:size,:body)
               ON DUPLICATE KEY UPDATE sha=file_bytes.sha"""
        ),
        {"sha": sha, "size": len(body), "body": body},
    )
    return sha


def create_batch(project_id: int | None, user_id: int, request_key: str, *, is_eval: bool = False):
    with engine.begin() as conn:
        if project_id is None:
            access = require_workspace_access(conn, user_id, write=True)
            ws_id = access["workspace_id"]
        else:
            access = require_member_access(conn, project_id, user_id, write=True)
            ws_id = int(project_id)
        conn.execute(
            text(
                """INSERT INTO upload_batch (project_id,user_id,request_key,is_eval)
                   VALUES (:project,:user,:key,:is_eval)
                   ON DUPLICATE KEY UPDATE id=upload_batch.id"""
            ),
            {"project": ws_id, "user": user_id, "key": request_key.encode(), "is_eval": bool(is_eval)},
        )
        batch = one(
            conn,
            """SELECT id,project_id,user_id,is_eval FROM upload_batch
               WHERE project_id=:project AND request_key=:key""",
            project=ws_id,
            key=request_key.encode(),
        )
        require_owner_if_own(access, batch["user_id"], user_id, detail="批次不存在")
    return {"id": batch["id"], "project_id": batch["project_id"], "is_eval": bool(batch["is_eval"])}


def accept_file(
    batch_id: int,
    user_id: int,
    client_file_key: str,
    filename: str,
    body: bytes,
    workflow="m1",
    user_hint: str | None = None,
    user_notes: str | None = None,
    attachments: list[tuple[str, bytes, str | None]] | None = None,
    profile_id: int | None = None,
    reviewer_profile_id: int | None = None,
    disable_reviewer: bool = False,
    bypass_library: bool = False,
):
    if len(body) > MAX_PDF_BYTES:
        raise HTTPException(413, "上传文件不能超过 32 MiB")
    notes = normalize_user_notes(user_notes)
    att_list = list(attachments or [])
    if workflow != "dynamic" and (notes or att_list):
        raise HTTPException(422, "仅动态转化工作流支持补充描述和附件")
    if len(att_list) > MAX_ATTACHMENTS_PER_TASK:
        raise HTTPException(422, f"每个任务最多附加 {MAX_ATTACHMENTS_PER_TASK} 个补充附件")
    for att_name, att_body, att_note in att_list:
        validate_attachment(att_body, att_name)
        normalize_attachment_note(att_note)

    if workflow == "dynamic":
        try:
            source_kind = detect_source_kind(body)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
    else:
        if not body.startswith(b"%PDF-"):
            raise HTTPException(422, "请选择有效的 PDF 文件")
        source_kind = "pdf"

    hint = (user_hint or "").strip()[:1000] or None
    sha = hashlib.sha256(body).digest()
    initial_stage = "dynamic_convert" if workflow == "dynamic" else "pdf_extract"
    supplements_ignored = False
    attachment_count = 0
    with engine.begin() as conn:
        batch = one(conn, "SELECT project_id, user_id FROM upload_batch WHERE id=:id", id=batch_id)
        if not batch:
            raise HTTPException(404, "批次不存在")
        access = require_workspace_access(conn, user_id, write=True)
        require_owner_if_own(access, batch["user_id"], user_id, detail="批次不存在")
        provider_name = None
        reviewer_cfg = None
        if workflow == "dynamic":
            if profile_id is not None:
                prof = one(
                    conn,
                    "SELECT id,name FROM project_model_profile WHERE id=:id AND project_id=:p AND enabled=TRUE",
                    id=profile_id,
                    p=batch["project_id"],
                )
                if not prof:
                    raise HTTPException(422, "所选模型供应商不存在或未启用")
                provider_name = prof["name"]
            reviewer_cfg = resolve_and_validate_reviewer_selection(
                conn,
                batch["project_id"],
                modeling_profile_id=profile_id,
                reviewer_profile_id=reviewer_profile_id,
                disable_reviewer=disable_reviewer,
            )
        # Serialize only this batch. No source or queue row can escape this transaction.
        one(conn, "SELECT id FROM upload_batch WHERE id=:id FOR UPDATE", id=batch_id)
        source = one(
            conn,
            "SELECT id,sha FROM source_file WHERE batch_id=:batch AND client_file_key=:key",
            batch=batch_id,
            key=client_file_key.encode(),
        )
        reused = source is not None
        if source:
            if source["sha"] != sha:
                raise HTTPException(409, "文件键已用于另一份内容，请为新文件使用新的文件键")
            source_id = source["id"]
            if notes or att_list:
                supplements_ignored = True
        else:
            put_bytes(conn, body)
            selection = {"workflow": workflow} if workflow in ("m2", "dynamic") else {}
            if workflow == "dynamic":
                selection["source_kind"] = source_kind
            source_id = conn.execute(
                text(
                    """INSERT INTO source_file
                       (batch_id,client_file_key,filename,sha,selection_json,state)
                       VALUES (:batch,:key,:filename,:sha,:selection,'accepted')"""
                ),
                {
                    "batch": batch_id,
                    "key": client_file_key.encode(),
                    "filename": filename,
                    "sha": sha,
                    "selection": json.dumps(selection, ensure_ascii=False),
                },
            ).lastrowid
            task_id = conn.execute(
                text(
                    """INSERT INTO product_task (source_id,scope_key,state,budget_cny)
                       SELECT :source,'file','queued',p.version_budget_cny FROM project p WHERE p.id=:project"""
                ),
                {"source": source_id, "project": batch["project_id"]},
            ).lastrowid
            if workflow == "dynamic":
                conn.execute(
                    text(
                        """INSERT INTO dynamic_run
                           (task_id,project_id,profile_id,provider_name,
                            reviewer_profile_id,reviewer_provider_name,reviewer_model_protocol,reviewer_model_name,
                            source_kind,user_hint,user_notes,bypass_library,steps_json)
                           VALUES (:task,:project,:profile_id,:provider_name,
                                   :r_profile_id,:r_provider_name,:r_protocol,:r_model_name,
                                   :kind,:hint,:notes,:bypass_library,'[]')"""
                    ),
                    {
                        "task": task_id,
                        "project": batch["project_id"],
                        "profile_id": profile_id,
                        "provider_name": provider_name,
                        "r_profile_id": reviewer_cfg.profile_id if reviewer_cfg else None,
                        "r_provider_name": (reviewer_cfg.provider_name or reviewer_cfg.model_name) if reviewer_cfg else None,
                        "r_protocol": reviewer_cfg.protocol if reviewer_cfg else None,
                        "r_model_name": reviewer_cfg.model_name if reviewer_cfg else None,
                        "kind": source_kind,
                        "hint": hint,
                        "notes": notes,
                        "bypass_library": 1 if bypass_library else 0,
                    },
                )
                if att_list:
                    inserted = insert_attachments(conn, int(task_id), user_id, att_list)
                    attachment_count = len(inserted)
            gen = "dynamic-v1" if workflow == "dynamic" else "pypdf-v1"
            idem = hashlib.sha256(f"{task_id}:{initial_stage}:{sha.hex()}:{gen}".encode()).digest()
            stage_id = conn.execute(
                text(
                    """INSERT INTO task_stage
                       (task_id,stage_name,idem_key,input_sha,state)
                       VALUES (:task,:stage_name,:idem,:sha,'ready')"""
                ),
                {"task": task_id, "stage_name": initial_stage, "idem": idem, "sha": sha},
            ).lastrowid
            conn.execute(
                text(
                    """INSERT INTO stage_event (stage_id,fence,kind,detail)
                       VALUES (:stage,0,'accepted',JSON_OBJECT('source_id',:source,'workflow',:workflow))"""
                ),
                {"stage": stage_id, "source": source_id, "workflow": workflow},
            )
        task = one(
            conn,
            """SELECT t.id AS task_id,s.id AS stage_id FROM product_task t
               JOIN task_stage s ON s.id=(SELECT MIN(id) FROM task_stage WHERE task_id=t.id)
               WHERE t.source_id=:source AND t.scope_key='file'""",
            source=source_id,
        )
        if reused:
            att_cnt_row = one(
                conn,
                "SELECT COUNT(*) AS cnt FROM dynamic_attachment WHERE task_id=:tid",
                tid=task["task_id"],
            )
            attachment_count = int(att_cnt_row["cnt"] or 0) if att_cnt_row else 0
    # Leaving engine.begin() has committed; a failed commit never creates a receipt.
    receipt = {
        "status": "accepted",
        "message": "已接收",
        "batch_id": batch_id,
        "source_id": source_id,
        **dict(task),
        "sha256": sha.hex(),
        "reused": reused,
        "attachment_count": attachment_count,
    }
    if supplements_ignored:
        receipt["supplements_ignored"] = True
    return receipt
