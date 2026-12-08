"""FastAPI routes for the Approved Library, revocation, export, and admin series rules."""

from __future__ import annotations

import json
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.auth import current_user, require_owner_if_own, require_workspace_access
from app.db import engine, one, rows
from app.library import (
    approve_task_to_library,
    build_approval_preview,
    export_active_library_cases,
    list_series_rules,
    revoke_library_entry,
    serialize_library_entry,
)

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]


class ApproveLibraryRequest(BaseModel):
    drawing_version: str | None = Field(default=None, max_length=64)
    series_key: str | None = Field(default=None, max_length=160)
    approval_note: str | None = Field(default=None, max_length=2000)
    replace_existing: bool = False


class RevokeLibraryRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class SeriesRuleCreate(BaseModel):
    pattern: str = Field(min_length=1, max_length=160)
    series_key: str = Field(min_length=1, max_length=160)
    note: str | None = Field(default=None, max_length=255)


def _check_task_access(conn, task_id: int, user_id: int, *, write: bool = False):
    row = one(
        conn,
        """SELECT t.id, b.user_id AS owner_user_id
           FROM product_task t
           JOIN source_file s ON s.id = t.source_id
           JOIN upload_batch b ON b.id = s.batch_id
           WHERE t.id = :tid AND t.deleted_at IS NULL""",
        tid=int(task_id),
    )
    if not row:
        raise HTTPException(404, "任务不存在")
    access = require_workspace_access(conn, user_id, write=write)
    require_owner_if_own(access, row["owner_user_id"], user_id, detail="任务不存在")
    return access


@router.get("/tasks/{task_id}/library/preview")
def library_approval_preview(task_id: int, user: User):
    with engine.connect() as conn:
        _check_task_access(conn, task_id, user["id"], write=False)
        return build_approval_preview(conn, task_id)


@router.post("/tasks/{task_id}/library")
def approve_to_library(task_id: int, data: ApproveLibraryRequest, user: User):
    with engine.begin() as conn:
        _check_task_access(conn, task_id, user["id"], write=True)
        return approve_task_to_library(
            conn,
            task_id,
            user["id"],
            drawing_version=data.drawing_version,
            series_key=data.series_key,
            approval_note=data.approval_note,
            replace_existing=data.replace_existing,
        )


@router.get("/library")
def list_library(
    user: User,
    q: Annotated[str | None, Query(max_length=160)] = None,
    series: Annotated[str | None, Query(max_length=160)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
):
    with engine.connect() as conn:
        access = require_workspace_access(conn, user["id"], write=False)
        clauses = ["1=1"]
        params: dict = {}
        if access["view_scope"] == "own":
            clauses.append("(b.user_id = :uid OR e.approved_by = :uid)")
            params["uid"] = user["id"]
        if status and status in ("active", "revoked"):
            clauses.append("e.status = :status")
            params["status"] = status
        if series and series.strip():
            clauses.append("e.series_key = :series")
            params["series"] = series.strip()
        if q and q.strip():
            clauses.append("(e.part_number LIKE :q OR e.series_key LIKE :q OR s.filename LIKE :q OR r.title LIKE :q)")
            params["q"] = f"%{q.strip()}%"

        found = rows(
            conn,
            f"""SELECT e.*, au.login AS approved_by_login, ru.login AS revoked_by_login,
                       v.published_at, s.filename, r.title
                FROM library_entry e
                LEFT JOIN app_user au ON au.id = e.approved_by
                LEFT JOIN app_user ru ON ru.id = e.revoked_by
                LEFT JOIN m2_version v ON v.id = e.version_id
                LEFT JOIN product_task t ON t.id = e.source_task_id
                LEFT JOIN source_file s ON s.id = t.source_id
                LEFT JOIN upload_batch b ON b.id = s.batch_id
                LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
                WHERE {' AND '.join(clauses)}
                ORDER BY e.id DESC
                LIMIT 200""",
            **params,
        )
        return [serialize_library_entry(dict(item)) for item in found]


@router.get("/library/export")
def export_library(user: User):
    with engine.connect() as conn:
        require_workspace_access(conn, user["id"], write=False)
        return {"cases": export_active_library_cases(conn)}


@router.get("/library/{entry_id}")
def library_entry_detail(entry_id: int, user: User):
    with engine.connect() as conn:
        access = require_workspace_access(conn, user["id"], write=False)
        row = one(
            conn,
            """SELECT e.*, au.login AS approved_by_login, ru.login AS revoked_by_login,
                      v.published_at, s.filename, r.title, b.user_id AS owner_user_id
               FROM library_entry e
               LEFT JOIN app_user au ON au.id = e.approved_by
               LEFT JOIN app_user ru ON ru.id = e.revoked_by
               LEFT JOIN m2_version v ON v.id = e.version_id
               LEFT JOIN product_task t ON t.id = e.source_task_id
               LEFT JOIN source_file s ON s.id = t.source_id
               LEFT JOIN upload_batch b ON b.id = s.batch_id
               LEFT JOIN dynamic_run r ON r.task_id = e.source_task_id
               WHERE e.id = :id""",
            id=int(entry_id),
        )
        if not row:
            raise HTTPException(404, "正式库条目不存在")
        if access["view_scope"] == "own":
            owner_id = row.get("owner_user_id")
            if int(row["approved_by"]) != int(user["id"]) and (owner_id is None or int(owner_id) != int(user["id"])):
                raise HTTPException(404, "正式库条目不存在")

        owner_clause = "AND b.user_id = :uid" if access["view_scope"] == "own" else ""
        ref_rows = rows(
            conn,
            f"""SELECT dr.task_id, dr.part_number, dr.library_mode, dr.library_refs_json,
                       t.state AS task_state, s.filename, b.created_at
                FROM dynamic_run dr
                JOIN product_task t ON t.id = dr.task_id
                JOIN source_file s ON s.id = t.source_id
                JOIN upload_batch b ON b.id = s.batch_id
                WHERE dr.library_mode IS NOT NULL
                  AND dr.library_refs_json IS NOT NULL
                  AND t.deleted_at IS NULL
                  {owner_clause}
                ORDER BY dr.task_id DESC
                LIMIT 200""",
            uid=user["id"],
        )
        referencing_tasks = []
        for rr in ref_rows:
            raw_refs = rr.get("library_refs_json")
            try:
                refs = json.loads(raw_refs) if isinstance(raw_refs, (str, bytes)) else raw_refs
            except ValueError:
                continue
            if not isinstance(refs, dict):
                continue
            ref_ids = [int(e["id"]) for e in (refs.get("entries") or []) if isinstance(e, dict) and e.get("id") is not None]
            if int(entry_id) in ref_ids:
                referencing_tasks.append(
                    {
                        "task_id": int(rr["task_id"]),
                        "part_number": rr["part_number"],
                        "filename": rr["filename"],
                        "state": rr["task_state"],
                        "library_mode": rr["library_mode"],
                        "created_at": rr["created_at"].isoformat(timespec="seconds") + "Z" if hasattr(rr["created_at"], "isoformat") else rr["created_at"],
                    }
                )
        result = serialize_library_entry(dict(row))
        result["referencing_tasks"] = referencing_tasks
        return result


@router.post("/library/{entry_id}/revoke")
def revoke_entry(entry_id: int, data: RevokeLibraryRequest, user: User):
    with engine.begin() as conn:
        access = require_workspace_access(conn, user["id"], write=True)
        row = one(
            conn,
            """SELECT e.id, e.approved_by, b.user_id AS owner_user_id
               FROM library_entry e
               LEFT JOIN product_task t ON t.id = e.source_task_id
               LEFT JOIN source_file s ON s.id = t.source_id
               LEFT JOIN upload_batch b ON b.id = s.batch_id
               WHERE e.id = :id""",
            id=int(entry_id),
        )
        if not row:
            raise HTTPException(404, "正式库条目不存在")
        if access["view_scope"] == "own":
            owner_id = row.get("owner_user_id")
            if int(row["approved_by"]) != int(user["id"]) and (owner_id is None or int(owner_id) != int(user["id"])):
                raise HTTPException(404, "正式库条目不存在")
        return revoke_library_entry(conn, entry_id, user["id"], data.reason)


@router.get("/admin/library/series-rules")
def get_series_rules(user: User):
    with engine.connect() as conn:
        require_workspace_access(conn, user["id"], admin=True)
        return list_series_rules(conn)


@router.post("/admin/library/series-rules")
def create_series_rule(data: SeriesRuleCreate, user: User):
    pattern = data.pattern.strip()
    series_key = data.series_key.strip()
    note = (data.note or "").strip() or None
    if not pattern or not series_key:
        raise HTTPException(422, "正则与系列键均不能为空")
    try:
        re.compile(pattern)
    except re.error as err:
        raise HTTPException(422, f"正则表达式无效：{err}") from err
    with engine.begin() as conn:
        require_workspace_access(conn, user["id"], admin=True)
        rid = conn.execute(
            text(
                """INSERT INTO library_series_rule (pattern, series_key, note, created_by, created_at)
                   VALUES (:pat, :skey, :note, :uid, UTC_TIMESTAMP(6))"""
            ),
            {"pat": pattern, "skey": series_key, "note": note, "uid": user["id"]},
        ).lastrowid
        created = one(
            conn,
            """SELECT r.id, r.pattern, r.series_key, r.note, r.created_by, r.created_at,
                      u.login AS created_by_login
               FROM library_series_rule r
               LEFT JOIN app_user u ON u.id = r.created_by
               WHERE r.id = :id""",
            id=int(rid),
        )
        return {
            "id": int(created["id"]),
            "pattern": created["pattern"],
            "series_key": created["series_key"],
            "note": created["note"],
            "created_by": int(created["created_by"]),
            "created_by_login": created.get("created_by_login") or "",
            "created_at": created["created_at"].isoformat(timespec="seconds") + "Z" if hasattr(created["created_at"], "isoformat") else created["created_at"],
        }


@router.delete("/admin/library/series-rules/{rule_id}")
def delete_series_rule(rule_id: int, user: User):
    with engine.begin() as conn:
        require_workspace_access(conn, user["id"], admin=True)
        res = conn.execute(text("DELETE FROM library_series_rule WHERE id = :id"), {"id": int(rule_id)})
        if res.rowcount == 0:
            raise HTTPException(404, "系列规则不存在")
    return {"deleted": True, "id": int(rule_id)}
