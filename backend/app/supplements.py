"""Validation and persistence helpers for per-task user notes and supplementary attachments."""

from __future__ import annotations

import io
from typing import Any

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import text

from app.drawing_input import detect_source_kind

MAX_ATTACHMENTS_PER_TASK = 5
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
MAX_ATTACHMENT_PDF_PAGES = 4
MAX_USER_NOTES_CHARS = 4000
MAX_ATTACHMENT_NOTE_CHARS = 200

SOURCE_KIND_MIME: dict[str, str] = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


def normalize_user_notes(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if len(cleaned) > MAX_USER_NOTES_CHARS:
        raise HTTPException(422, f"补充描述不能超过 {MAX_USER_NOTES_CHARS} 个字符")
    return cleaned or None


def normalize_attachment_note(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if len(cleaned) > MAX_ATTACHMENT_NOTE_CHARS:
        raise HTTPException(422, f"附件说明不能超过 {MAX_ATTACHMENT_NOTE_CHARS} 个字符")
    return cleaned or None


def sanitize_attachment_filename(filename: str | None) -> str:
    clean = str(filename or "").replace("\\", "/").split("/")[-1].strip()
    return (clean or "attachment")[:255]


def validate_attachment(body: bytes, filename: str) -> str:
    """Validate attachment bytes & filename, returning normalized source_kind (pdf/png/jpeg/webp)."""
    safe_name = sanitize_attachment_filename(filename)
    if not body:
        raise HTTPException(422, f"附件「{safe_name}」内容为空")
    if len(body) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(413, f"附件「{safe_name}」超过 32 MiB 大小限制")
    try:
        base_kind = detect_source_kind(body)
    except ValueError as exc:
        raise HTTPException(422, f"附件「{safe_name}」格式不支持：仅支持 PDF、PNG、JPG 或 WEBP") from exc

    if base_kind == "pdf":
        return "pdf"

    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif body.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        kind = "webp"
    else:
        raise HTTPException(422, f"附件「{safe_name}」格式不支持：仅支持 PDF、PNG、JPG 或 WEBP")

    try:
        with Image.open(io.BytesIO(body)) as img:
            img.verify()
    except Exception as exc:
        raise HTTPException(422, f"附件「{safe_name}」图片已损坏或无法解析") from exc
    return kind


def serialize_attachment(row: dict[str, Any]) -> dict[str, Any]:
    created_at = row.get("created_at")
    sha = row.get("sha")
    sha_hex = sha.hex() if isinstance(sha, (bytes, bytearray)) else str(row.get("sha256") or "")
    return {
        "id": int(row["id"]),
        "filename": row["filename"],
        "source_kind": row["source_kind"],
        "note": row.get("note"),
        "sort_order": int(row.get("sort_order") or 0),
        "byte_count": int(row["byte_count"]) if row.get("byte_count") is not None else None,
        "sha256": sha_hex,
        "created_at": created_at.isoformat(timespec="seconds") + "Z" if hasattr(created_at, "isoformat") else created_at,
    }


def load_task_attachments(conn, task_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            text(
                """SELECT a.id, a.task_id, a.sha, a.filename, a.source_kind, a.note,
                          a.sort_order, a.created_by, a.created_at, f.byte_count
                   FROM dynamic_attachment a
                   LEFT JOIN file_bytes f ON f.sha = a.sha
                   WHERE a.task_id = :task_id
                   ORDER BY a.sort_order ASC, a.id ASC"""
            ),
            {"task_id": task_id},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def insert_attachments(
    conn,
    task_id: int,
    user_id: int | None,
    items: list[tuple[str, bytes, str | None]],
) -> list[dict[str, Any]]:
    """Validate and insert supplementary attachments atomically inside caller's transaction."""
    if not items:
        return []

    validated: list[tuple[str, bytes, str, str | None]] = []
    for raw_filename, body, raw_note in items:
        safe_name = sanitize_attachment_filename(raw_filename)
        kind = validate_attachment(body, safe_name)
        note = normalize_attachment_note(raw_note)
        validated.append((safe_name, body, kind, note))

    existing = (
        conn.execute(
            text(
                """SELECT COUNT(*) AS cnt, COALESCE(MAX(sort_order), -1) AS max_sort
                   FROM dynamic_attachment
                   WHERE task_id = :task_id
                   FOR UPDATE"""
            ),
            {"task_id": task_id},
        )
        .mappings()
        .first()
    )
    existing_cnt = int(existing["cnt"] or 0) if existing else 0
    next_sort = (int(existing["max_sort"]) + 1) if existing and existing_cnt > 0 else 0
    if existing_cnt + len(validated) > MAX_ATTACHMENTS_PER_TASK:
        raise HTTPException(
            422,
            f"每个任务最多附加 {MAX_ATTACHMENTS_PER_TASK} 个补充附件（当前已有 {existing_cnt} 个，本次尝试新增 {len(validated)} 个）",
        )

    from app.ingest import put_bytes

    inserted_ids: list[int] = []
    for offset, (safe_name, body, kind, note) in enumerate(validated):
        sha = put_bytes(conn, body)
        att_id = int(
            conn.execute(
                text(
                    """INSERT INTO dynamic_attachment
                       (task_id, sha, filename, source_kind, note, sort_order, created_by)
                       VALUES (:task_id, :sha, :filename, :kind, :note, :sort_order, :user_id)"""
                ),
                {
                    "task_id": task_id,
                    "sha": sha,
                    "filename": safe_name,
                    "kind": kind,
                    "note": note,
                    "sort_order": next_sort + offset,
                    "user_id": user_id,
                },
            ).lastrowid
        )
        inserted_ids.append(att_id)

    all_rows = load_task_attachments(conn, task_id)
    id_set = set(inserted_ids)
    return [r for r in all_rows if int(r["id"]) in id_set]
