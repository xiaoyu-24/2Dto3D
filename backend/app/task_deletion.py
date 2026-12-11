import json
from collections.abc import Iterable

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from app.auth import require_can_delete, require_workspace_access
from app.db import one, rows

_VERSION_SHA_FIELDS = (
    "basis_sha",
    "checklist_sha",
    "geometry_sha",
    "snapshot_sha",
    "html_sha",
    "step_sha",
    "report_sha",
)


def _in_exec(conn, sql: str, param_name: str, values: list[int]):
    if not values:
        return
    stmt = text(sql).bindparams(bindparam(param_name, expanding=True))
    conn.execute(stmt, {param_name: values})


def _in_rows(conn, sql: str, param_name: str, values: list[int]):
    if not values:
        return []
    stmt = text(sql).bindparams(bindparam(param_name, expanding=True))
    return list(conn.execute(stmt, {param_name: values}).mappings())


def _extract_manifest_image_shas(conn, output_shas: Iterable[bytes | None]) -> set[bytes]:
    found: set[bytes] = set()
    unique_outputs = {bytes(s) for s in output_shas if s}
    for out_sha in unique_outputs:
        row = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=out_sha)
        if not row or not row["body"]:
            continue
        try:
            payload = json.loads(bytes(row["body"]).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("images"), dict):
            for val in payload["images"].values():
                if isinstance(val, str) and len(val) == 64:
                    try:
                        found.add(bytes.fromhex(val))
                    except ValueError:
                        pass
    return found


def _all_live_manifest_image_shas(conn) -> set[bytes]:
    live: set[bytes] = set()
    manifests = rows(
        conn,
        """SELECT DISTINCT f.body FROM task_stage q
           JOIN file_bytes f ON f.sha=q.output_sha
           WHERE q.output_sha IS NOT NULL""",
    )
    for item in manifests:
        body = item["body"]
        if not body:
            continue
        try:
            payload = json.loads(bytes(body).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("images"), dict):
            for val in payload["images"].values():
                if isinstance(val, str) and len(val) == 64:
                    try:
                        live.add(bytes.fromhex(val))
                    except ValueError:
                        pass
    return live


def cleanup_orphan_blobs(conn, candidate_shas: Iterable[bytes | None]) -> int:
    candidates = {bytes(sha) for sha in candidate_shas if sha}
    if not candidates:
        return 0
    live_manifest_shas = _all_live_manifest_image_shas(conn)
    removed = 0
    ref_sql = text(
        """SELECT 1 FROM (
             SELECT 1 FROM source_file WHERE sha=:s
             UNION ALL SELECT 1 FROM task_stage WHERE input_sha=:s OR output_sha=:s
             UNION ALL SELECT 1 FROM m1_basis WHERE basis_sha=:s OR checklist_sha=:s
             UNION ALL SELECT 1 FROM m1_delivery WHERE basis_sha=:s OR checklist_sha=:s
                OR geometry_sha=:s OR step_sha=:s OR html_sha=:s OR report_sha=:s
             UNION ALL SELECT 1 FROM m2_version WHERE basis_sha=:s OR checklist_sha=:s
                OR geometry_sha=:s OR snapshot_sha=:s OR html_sha=:s OR step_sha=:s OR report_sha=:s
             UNION ALL SELECT 1 FROM dynamic_run
               WHERE job_code_sha=:s OR validation_sha=:s OR reading_sha=:s OR review_diff_sha=:s
                  OR external_research_sha=:s
             UNION ALL SELECT 1 FROM dynamic_attachment WHERE sha=:s
             UNION ALL SELECT 1 FROM external_evidence_cache WHERE snapshot_sha=:s
             UNION ALL SELECT 1 FROM external_archive_blob WHERE snapshot_sha=:s OR blob_sha=:s
             UNION ALL SELECT 1 FROM library_entry
               WHERE drawing_sha=:s OR reading_sha=:s OR job_code_sha=:s
                  OR html_sha=:s OR step_sha=:s OR report_sha=:s OR geometry_sha=:s OR validation_sha=:s
           ) refs LIMIT 1"""
    )
    # Release archive blob links for snapshots no longer referenced by dynamic_run or external_evidence_cache
    extra_blob_shas: set[bytes] = set()
    snap_ref_sql = text(
        """SELECT 1 FROM (
             SELECT 1 FROM dynamic_run WHERE external_research_sha=:s
             UNION ALL SELECT 1 FROM external_evidence_cache WHERE snapshot_sha=:s
           ) refs LIMIT 1"""
    )
    for sha in list(candidates):
        if sha in live_manifest_shas:
            continue
        arch_rows = list(
            conn.execute(
                text("SELECT blob_sha FROM external_archive_blob WHERE snapshot_sha=:s"),
                {"s": sha},
            ).mappings()
        )
        if arch_rows and conn.execute(snap_ref_sql, {"s": sha}).first() is None:
            for ar in arch_rows:
                if ar["blob_sha"]:
                    extra_blob_shas.add(bytes(ar["blob_sha"]))
            conn.execute(text("DELETE FROM external_archive_blob WHERE snapshot_sha=:s"), {"s": sha})
    candidates.update(extra_blob_shas)

    for sha in candidates:
        if sha in live_manifest_shas:
            continue
        if conn.execute(ref_sql, {"s": sha}).first() is None:
            res = conn.execute(text("DELETE FROM file_bytes WHERE sha=:s"), {"s": sha})
            removed += int(res.rowcount or 0)
    return removed


def _collect_task_shas(conn, task_ids: list[int], stage_ids: list[int]) -> set[bytes]:
    shas: set[bytes] = set()
    for s in _in_rows(conn, "SELECT input_sha, output_sha FROM task_stage WHERE task_id IN :tids", "tids", task_ids):
        if s["input_sha"]:
            shas.add(bytes(s["input_sha"]))
        if s["output_sha"]:
            shas.add(bytes(s["output_sha"]))
    shas.update(_extract_manifest_image_shas(conn, shas))

    for b in _in_rows(conn, "SELECT basis_sha, checklist_sha FROM m1_basis WHERE stage_id IN :sids", "sids", stage_ids):
        if b["basis_sha"]:
            shas.add(bytes(b["basis_sha"]))
        if b["checklist_sha"]:
            shas.add(bytes(b["checklist_sha"]))

    for d in _in_rows(
        conn,
        "SELECT basis_sha, checklist_sha, geometry_sha, step_sha, html_sha, report_sha FROM m1_delivery WHERE task_id IN :tids",
        "tids",
        task_ids,
    ):
        for col in ("basis_sha", "checklist_sha", "geometry_sha", "step_sha", "html_sha", "report_sha"):
            if d[col]:
                shas.add(bytes(d[col]))

    for v in _in_rows(
        conn,
        f"SELECT {', '.join(_VERSION_SHA_FIELDS)} FROM m2_version WHERE task_id IN :tids",
        "tids",
        task_ids,
    ):
        for col in _VERSION_SHA_FIELDS:
            if v[col]:
                shas.add(bytes(v[col]))

    for r in _in_rows(
        conn,
        "SELECT job_code_sha, validation_sha, reading_sha, review_diff_sha, external_research_sha FROM dynamic_run WHERE task_id IN :tids",
        "tids",
        task_ids,
    ):
        for col in ("job_code_sha", "validation_sha", "reading_sha", "review_diff_sha", "external_research_sha"):
            if r[col]:
                shas.add(bytes(r[col]))

    for a in _in_rows(conn, "SELECT sha FROM dynamic_attachment WHERE task_id IN :tids", "tids", task_ids):
        if a["sha"]:
            shas.add(bytes(a["sha"]))
    return shas


def _purge_tasks(conn, task_ids: list[int], source_id: int, batch_id: int) -> set[bytes]:
    stage_rows = _in_rows(conn, "SELECT id FROM task_stage WHERE task_id IN :tids", "tids", task_ids)
    stage_ids = [int(r["id"]) for r in stage_rows]
    version_rows = _in_rows(conn, "SELECT id FROM m2_version WHERE task_id IN :tids", "tids", task_ids)
    version_ids = [int(r["id"]) for r in version_rows]

    candidate_shas = _collect_task_shas(conn, task_ids, stage_ids)
    src = one(conn, "SELECT sha FROM source_file WHERE id=:sid", sid=source_id)
    if src and src["sha"]:
        candidate_shas.add(bytes(src["sha"]))

    _in_exec(conn, "DELETE FROM m3_publication WHERE version_id IN :vids", "vids", version_ids)
    _in_exec(conn, "DELETE FROM m3_publication WHERE stage_id IN :sids", "sids", stage_ids)
    _in_exec(conn, "DELETE FROM m3_revision WHERE version_id IN :vids", "vids", version_ids)
    _in_exec(conn, "DELETE FROM m2_version WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM m1_delivery WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM m2_confirmation WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM m2_product WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM dynamic_attachment WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM dynamic_run WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM m1_basis WHERE stage_id IN :sids", "sids", stage_ids)
    _in_exec(conn, "DELETE FROM m1_call WHERE stage_id IN :sids", "sids", stage_ids)
    _in_exec(conn, "DELETE FROM stage_event WHERE stage_id IN :sids", "sids", stage_ids)
    _in_exec(conn, "DELETE FROM task_stage WHERE task_id IN :tids", "tids", task_ids)
    _in_exec(conn, "DELETE FROM product_task WHERE id IN :tids", "tids", task_ids)

    remaining_tasks = one(conn, "SELECT 1 FROM product_task WHERE source_id=:sid LIMIT 1", sid=source_id)
    if not remaining_tasks:
        conn.execute(text("DELETE FROM source_file WHERE id=:sid"), {"sid": source_id})
        remaining_files = one(conn, "SELECT 1 FROM source_file WHERE batch_id=:bid LIMIT 1", bid=batch_id)
        if not remaining_files:
            conn.execute(text("DELETE FROM upload_batch WHERE id=:bid"), {"bid": batch_id})

    return candidate_shas


def delete_task(conn, task_id: int, user_id: int, *, delete_artifacts: bool = False) -> dict:
    task = one(
        conn,
        """SELECT t.id, t.source_id, t.scope_key, t.deleted_at, s.batch_id, b.project_id, b.user_id AS owner_user_id
           FROM product_task t
           JOIN source_file s ON s.id=t.source_id
           JOIN upload_batch b ON b.id=s.batch_id
           WHERE t.id=:id""",
        id=task_id,
    )
    if not task or task["deleted_at"] is not None:
        raise HTTPException(404, "任务不存在")
    access = require_workspace_access(conn, user_id, write=True)
    require_can_delete(access, task["owner_user_id"], user_id, detail="任务不存在")

    is_file_scope = task["scope_key"] in (b"file", "file")
    if is_file_scope:
        scope_rows = rows(
            conn,
            "SELECT id FROM product_task WHERE source_id=:sid AND deleted_at IS NULL FOR UPDATE",
            sid=task["source_id"],
        )
        task_ids = [int(r["id"]) for r in scope_rows]
    else:
        one(conn, "SELECT id FROM product_task WHERE id=:id FOR UPDATE", id=task_id)
        task_ids = [int(task_id)]

    if not task_ids:
        raise HTTPException(404, "任务不存在")

    stages = _in_rows(conn, "SELECT id, state FROM task_stage WHERE task_id IN :tids FOR UPDATE", "tids", task_ids)
    if any(s["state"] == "running" for s in stages):
        raise HTTPException(409, "任务正在建模执行中，请等待当前步骤结束后再删除")

    active_lib = _in_rows(
        conn,
        "SELECT id FROM library_entry WHERE source_task_id IN :tids AND status='active' LIMIT 1",
        "tids",
        task_ids,
    )
    if active_lib:
        raise HTTPException(409, "该任务已纳入正式库，请先撤回")

    if not delete_artifacts:
        _in_exec(
            conn,
            "UPDATE product_task SET deleted_at=UTC_TIMESTAMP(6) WHERE id IN :tids",
            "tids",
            task_ids,
        )
        _in_exec(
            conn,
            """UPDATE task_stage SET state='cancelled', lease_until=NULL
               WHERE task_id IN :tids AND state IN ('ready','waiting','failed')""",
            "tids",
            task_ids,
        )
        return {"deleted_task_ids": task_ids, "delete_artifacts": False, "removed_blobs": 0}

    candidate_shas = _purge_tasks(conn, task_ids, int(task["source_id"]), int(task["batch_id"]))
    removed_blobs = cleanup_orphan_blobs(conn, candidate_shas)
    return {"deleted_task_ids": task_ids, "delete_artifacts": True, "removed_blobs": removed_blobs}


def delete_version(conn, version_id: int, user_id: int) -> dict:
    ver = one(
        conn,
        """SELECT v.*, t.source_id, t.deleted_at, t.state AS task_state, s.batch_id, b.user_id AS owner_user_id
           FROM m2_version v
           JOIN product_task t ON t.id=v.task_id
           JOIN source_file s ON s.id=t.source_id
           JOIN upload_batch b ON b.id=s.batch_id
           WHERE v.id=:id FOR UPDATE""",
        id=version_id,
    )
    if not ver:
        raise HTTPException(404, "交付版本不存在")
    access = require_workspace_access(conn, user_id, write=True)
    require_can_delete(access, ver["owner_user_id"], user_id, detail="交付版本不存在")

    task_id = int(ver["task_id"])
    stages = rows(conn, "SELECT id, state FROM task_stage WHERE task_id=:tid FOR UPDATE", tid=task_id)
    if any(s["state"] == "running" for s in stages):
        raise HTTPException(409, "关联任务正在建模执行中，请等待当前步骤结束后再删除成品")

    active_lib = one(
        conn,
        "SELECT id FROM library_entry WHERE (version_id=:vid OR source_task_id=:tid) AND status='active' LIMIT 1",
        vid=version_id,
        tid=task_id,
    )
    if active_lib:
        raise HTTPException(409, "该任务已纳入正式库，请先撤回")

    candidate_shas = {bytes(ver[col]) for col in _VERSION_SHA_FIELDS if ver[col]}
    conn.execute(text("DELETE FROM m3_publication WHERE version_id=:vid"), {"vid": version_id})
    conn.execute(text("DELETE FROM m3_revision WHERE version_id=:vid"), {"vid": version_id})
    conn.execute(text("DELETE FROM m2_version WHERE id=:vid"), {"vid": version_id})

    if ver["deleted_at"] is None:
        if ver["task_state"] in ("published", "partial"):
            conn.execute(
                text("UPDATE product_task SET state='version_deleted' WHERE id=:tid"),
                {"tid": task_id},
            )
    else:
        candidate_shas.update(_purge_tasks(conn, [task_id], int(ver["source_id"]), int(ver["batch_id"])))

    removed_blobs = cleanup_orphan_blobs(conn, candidate_shas)
    return {"deleted_version_id": version_id, "removed_blobs": removed_blobs}
