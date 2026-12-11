import json
import re
from tempfile import SpooledTemporaryFile
from typing import Annotated
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.auth import current_user, require_member_access, require_owner_if_own, require_workspace_access
from app.db import engine, one, rows
from app.external_research import summarize_external_research_for_api
from app.file_stream import archive_chunks, blob_chunks
from app.m1_delivery import ARTIFACTS
from app.m1_sample import checked_blob, encode_json
from app.task_deletion import delete_version

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]
VERSION_SELECT = """SELECT v.*,s.batch_id,b.user_id AS owner_user_id,b.is_eval,owner_u.login AS owner_login,
    b.created_at AS batch_created_at,s.filename,LOWER(HEX(s.sha)) AS source_sha256,
    html.byte_count AS html_bytes,step.byte_count AS step_bytes,report.byte_count AS report_bytes
    FROM m2_version v JOIN product_task t ON t.id=v.task_id JOIN source_file s ON s.id=t.source_id
    JOIN upload_batch b ON b.id=s.batch_id
    LEFT JOIN app_user owner_u ON owner_u.id=b.user_id
    LEFT JOIN file_bytes html ON html.sha=v.html_sha LEFT JOIN file_bytes step ON step.sha=v.step_sha
    LEFT JOIN file_bytes report ON report.sha=v.report_sha"""


class ZipInput(BaseModel):
    version_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=100)


def version_row(conn, version_id):
    row = one(conn, VERSION_SELECT + " WHERE v.id=:id", id=version_id)
    if not row:
        raise HTTPException(404, "交付版本不存在")
    return row


def filename(version, kind):
    stem = "-".join(version[key] for key in ("part_number", "version", "geometry_revision"))
    if version["state"] == "partial":
        stem += "-partial"
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("._-")
    return f"{clean[:160]}.{ARTIFACTS[kind][0]}"


def passed_check(version, kind):
    if not version[f"{kind}_check"] or not version[f"{kind}_sha"] or not version["geometry_sha"]:
        return False
    check = json.loads(version[f"{kind}_check"])
    return (
        (check.get("passed") is True or check.get("legacy_m1") in (True, 1))
        and check.get("geometry_sha256") == version["geometry_sha"].hex()
        and (check.get("legacy_m1") in (True, 1) or check.get(f"{kind}_sha256") == version[f"{kind}_sha"].hex())
    )


def passed_report(version):
    return bool(
        version["report_sha"]
        and version["step_check"]
        and json.loads(version["step_check"]).get("report_sha256") == version["report_sha"].hex()
    )


def metadata(version):
    result = {
        key: version[key]
        for key in (
            "id",
            "task_id",
            "project_id",
            "batch_id",
            "owner_user_id",
            "owner_login",
            "part_number",
            "version",
            "geometry_revision",
            "state",
            "filename",
            "source_sha256",
            "published_at",
        )
    }
    result["is_eval"] = bool(version.get("is_eval"))
    batch_dt = version.get("batch_created_at")
    result["batch_created_at"] = batch_dt.isoformat(timespec="seconds") + "Z" if hasattr(batch_dt, "isoformat") else batch_dt
    result["geometry_sha256"] = version["geometry_sha"].hex() if version["geometry_sha"] else None
    result["files"] = {}
    html_ready = passed_check(version, "html")
    published = version["state"] == "published" and html_ready and passed_check(version, "step") and passed_report(version)
    if (version["state"] == "published" and not published) or (version["state"] == "partial" and not html_ready):
        result["state"] = "rejected"
    eligible = ARTIFACTS if published else ("html",) if version["state"] == "partial" and html_ready else ()
    for kind in eligible:
        result["files"][kind] = {
            "id": f"{version['id']}-{kind}",
            "filename": filename(version, kind),
            "sha256": version[f"{kind}_sha"].hex(),
            "byte_count": version[f"{kind}_bytes"],
        }
    return result


def _list_versions(
    user_id: int,
    *,
    project_id: int | None = None,
    batch_id: int | None = None,
    part_number: str | None = None,
    version: str | None = None,
    include_eval: bool = False,
    eval_only: bool = False,
):
    with engine.connect() as conn:
        if project_id is None:
            access = require_workspace_access(conn, user_id)
            ws_id = access["workspace_id"]
        else:
            access = require_member_access(conn, project_id, user_id)
            ws_id = int(project_id)
        owner_clause = "AND b.user_id=:uid" if access["view_scope"] == "own" else ""
        if eval_only:
            eval_clause = "AND b.is_eval=TRUE"
        elif include_eval:
            eval_clause = ""
        else:
            eval_clause = "AND b.is_eval=FALSE"
        found = rows(
            conn,
            VERSION_SELECT
            + f""" WHERE v.project_id=:project {owner_clause} {eval_clause}
                AND (:batch IS NULL OR s.batch_id=:batch)
                AND (:part IS NULL OR v.part_number=:part) AND (:version IS NULL OR v.version=:version)
                ORDER BY v.id DESC LIMIT 100""",
            project=ws_id,
            uid=user_id,
            batch=batch_id,
            part=part_number,
            version=version,
        )
        return [metadata(row) for row in found]


@router.get("/versions")
def list_global_versions(
    user: User,
    batch_id: Annotated[int | None, Query(gt=0)] = None,
    part_number: Annotated[str | None, Query(max_length=160)] = None,
    version: Annotated[str | None, Query(max_length=192)] = None,
    include_eval: bool = False,
    eval_only: bool = False,
):
    return _list_versions(
        user["id"],
        batch_id=batch_id,
        part_number=part_number,
        version=version,
        include_eval=include_eval,
        eval_only=eval_only,
    )


@router.get("/projects/{project_id}/versions")
def versions(
    project_id: int,
    user: User,
    batch_id: Annotated[int | None, Query(gt=0)] = None,
    part_number: Annotated[str | None, Query(max_length=160)] = None,
    version: Annotated[str | None, Query(max_length=192)] = None,
    include_eval: bool = False,
    eval_only: bool = False,
):
    return _list_versions(
        user["id"],
        project_id=project_id,
        batch_id=batch_id,
        part_number=part_number,
        version=version,
        include_eval=include_eval,
        eval_only=eval_only,
    )


@router.get("/versions/{version_id}")
def version_detail(version_id: int, user: User):
    with engine.connect() as conn:
        row = version_row(conn, version_id)
        access = require_workspace_access(conn, user["id"])
        require_owner_if_own(access, row["owner_user_id"], user["id"], detail="交付版本不存在")
        return metadata(row)


def _read_checked_json(conn, sha: bytes | None):
    if not sha:
        return None
    item = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=sha)
    if not item:
        return None
    return json.loads(checked_blob(item["body"], sha))


def _drawing_items_from_dynamic(task_id: int, manifest: dict | None) -> list[dict]:
    if not manifest:
        return []
    images = manifest.get("images") or {}
    if not images:
        return []
    ordered_keys: list[str] = []
    for page in manifest.get("pages") or []:
        key = page.get("image_key")
        if key and key in images and key not in ordered_keys:
            ordered_keys.append(key)
    for key in images:
        if key not in ordered_keys:
            ordered_keys.append(key)

    items: list[dict] = []
    for key in ordered_keys:
        if key.startswith("page-"):
            page_no = key[5:]
            label = f"原图第 {page_no} 页"
            short_label = f"P{page_no}"
            kind = "page"
        elif key.startswith("att-"):
            parts = key.split("-")
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].startswith("p") and parts[2][1:].isdigit():
                att_no, page_no = parts[1], parts[2][1:]
                label = f"附件 {att_no} 第 {page_no} 页"
                short_label = f"附{att_no}-P{page_no}"
            else:
                label = f"附件 {key}"
                short_label = key[:8]
            kind = "attachment"
        elif key.startswith("zoom-"):
            label = f"局部放大 {key}"
            short_label = f"Z{key[5:]}"
            kind = "zoom"
        else:
            label = f"局部放大 {key}"
            short_label = key[:6]
            kind = "zoom"
        items.append(
            {
                "key": key,
                "label": label,
                "short_label": short_label,
                "kind": kind,
                "url": f"/api/tasks/{task_id}/dynamic/images/{key}",
            }
        )
    return items


def _drawing_items_from_evidence(task_id: int, evidence: dict | None, prefix: str) -> list[dict]:
    if not evidence:
        return []
    images = evidence.get("images") or {}
    if not images:
        return []
    regions = evidence.get("regions") or {}
    items: list[dict] = []
    seen: set[str] = set()

    for page in evidence.get("pages") or []:
        key = page.get("image_key")
        if not key or key not in images or key in seen:
            continue
        seen.add(key)
        num = page.get("number")
        items.append(
            {
                "key": key,
                "label": f"原图第 {num} 页" if num is not None else key,
                "short_label": f"P{num}" if num is not None else key[:6],
                "kind": "page",
                "url": f"/api/tasks/{task_id}/{prefix}/images/{key}",
            }
        )

    for key in images:
        if key in seen:
            continue
        seen.add(key)
        region = regions.get(key) or {}
        title = region.get("title") or key
        items.append(
            {
                "key": key,
                "label": str(title),
                "short_label": str(key)[:6],
                "kind": "zoom",
                "url": f"/api/tasks/{task_id}/{prefix}/images/{key}",
            }
        )
    return items


@router.get("/versions/{version_id}/drawing")
def version_drawing(version_id: int, user: User):
    with engine.connect() as conn:
        row = version_row(conn, version_id)
        access = require_workspace_access(conn, user["id"])
        require_owner_if_own(access, row["owner_user_id"], user["id"], detail="交付版本不存在")
        task_id = row["task_id"]
        workflow = "none"
        items: list[dict] = []
        validation = None
        reading_version = 0
        reading_spec = None
        review_diff = None
        external_research = None

        dyn = one(
            conn,
            """SELECT r.validation_sha, r.reading_sha, r.reading_version, r.review_diff_sha,
                      r.external_research_sha, q.output_sha
               FROM dynamic_run r
               LEFT JOIN task_stage q ON q.task_id=r.task_id AND q.stage_name='dynamic_convert'
               WHERE r.task_id=:task""",
            task=task_id,
        )
        if dyn:
            manifest = _read_checked_json(conn, dyn["output_sha"])
            items = _drawing_items_from_dynamic(task_id, manifest)
            reading_version = int(dyn["reading_version"] or 0)
            reading_spec = _read_checked_json(conn, dyn["reading_sha"])
            review_diff = _read_checked_json(conn, dyn["review_diff_sha"])
            external_research = summarize_external_research_for_api(
                _read_checked_json(conn, dyn.get("external_research_sha"))
            )
            val_raw = _read_checked_json(conn, dyn["validation_sha"])
            if isinstance(val_raw, dict):
                validation = {
                    "solids": val_raw.get("solids"),
                    "checks": val_raw.get("checks") or [],
                    "notes": val_raw.get("notes") or [],
                    "part_manifest": val_raw.get("part_manifest"),
                    "part_labels": val_raw.get("part_labels") or {},
                    "independent_verification": val_raw.get("independent_verification"),
                    "internal_audit": val_raw.get("internal_audit"),
                }
            if items:
                workflow = "dynamic"

        if not items:
            m2_stage = one(
                conn,
                """SELECT q.output_sha
                   FROM product_task t
                   JOIN product_task file_task ON file_task.source_id=t.source_id AND file_task.scope_key='file'
                   JOIN task_stage q ON q.task_id=file_task.id AND q.stage_name='m2_read'
                   WHERE t.id=:task""",
                task=task_id,
            )
            if m2_stage and m2_stage["output_sha"]:
                items = _drawing_items_from_evidence(task_id, _read_checked_json(conn, m2_stage["output_sha"]), "m2")
                if items:
                    workflow = "m2"

        if not items:
            m1_stage = one(
                conn,
                "SELECT output_sha FROM task_stage WHERE task_id=:task AND stage_name='vision_read'",
                task=task_id,
            )
            if m1_stage and m1_stage["output_sha"]:
                items = _drawing_items_from_evidence(task_id, _read_checked_json(conn, m1_stage["output_sha"]), "m1")
                if items:
                    workflow = "m1"

    return {
        "version_id": row["id"],
        "task_id": task_id,
        "filename": row["filename"],
        "source_sha256": row["source_sha256"],
        "workflow": workflow,
        "images": items,
        "validation": validation,
        "reading_version": reading_version,
        "reading_spec": reading_spec,
        "review_diff": review_diff,
        "external_research": external_research,
    }


@router.delete("/versions/{version_id}")
def remove_version(version_id: int, user: User):
    with engine.begin() as conn:
        return delete_version(conn, version_id, user["id"])


def attachment(name):
    return {"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"}


@router.get("/artifacts/{version_id}-{kind}/download")
def download(version_id: int, kind: str, user: User):
    with engine.connect() as conn:
        version = version_row(conn, version_id)
        access = require_workspace_access(conn, user["id"])
        require_owner_if_own(access, version["owner_user_id"], user["id"], detail="交付版本不存在")
        info = metadata(version)["files"].get(kind)
        if not info:
            raise HTTPException(404, "该文件当前不可下载")
        return StreamingResponse(
            blob_chunks(version[f"{kind}_sha"], info["byte_count"]),
            media_type=ARTIFACTS[kind][1],
            headers={
                **attachment(info["filename"]),
                "X-Content-SHA256": info["sha256"],
                "X-Delivery-State": version["state"],
                "Content-Length": str(info["byte_count"]),
            },
        )


@router.get("/artifacts/{version_id}-html/preview")
def preview_html(version_id: int, user: User):
    with engine.connect() as conn:
        version = version_row(conn, version_id)
        access = require_workspace_access(conn, user["id"])
        require_owner_if_own(access, version["owner_user_id"], user["id"], detail="交付版本不存在")
        info = metadata(version)["files"].get("html")
        if not info:
            raise HTTPException(404, "当前版本没有可预览的 3D HTML")
        return StreamingResponse(
            blob_chunks(version["html_sha"], info["byte_count"]),
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": f'inline; filename="{info["filename"]}"',
                "X-Content-SHA256": info["sha256"],
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none';",
                "Content-Length": str(info["byte_count"]),
            },
        )


def _package_zip(data: ZipInput, user_id: int, *, project_id: int | None = None):
    buffer = SpooledTemporaryFile(max_size=1024 * 1024)
    manifest = []
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn, ZipFile(
        buffer, "w", ZIP_DEFLATED
    ) as archive:
        if project_id is None:
            access = require_workspace_access(conn, user_id)
            ws_id = access["workspace_id"]
            zip_name = "deliveries.zip"
        else:
            access = require_member_access(conn, project_id, user_id)
            ws_id = int(project_id)
            zip_name = f"project-{project_id}-deliveries.zip"
        selected = [version_row(conn, version_id) for version_id in dict.fromkeys(data.version_ids)]
        if any(row["project_id"] != ws_id for row in selected):
            raise HTTPException(404, "交付版本不存在")
        for row in selected:
            require_owner_if_own(access, row["owner_user_id"], user_id, detail="交付版本不存在")
        for row in selected:
            entry = metadata(row)
            for kind, artifact in entry["files"].items():
                path = f"{row['id']}-{row['state']}/{artifact['filename']}"
                artifact["path"] = path
                with archive.open(path, "w") as member:
                    for chunk in blob_chunks(row[f"{kind}_sha"], artifact["byte_count"]):
                        member.write(chunk)
            if entry["files"]:
                manifest.append(entry)
        if not manifest:
            raise HTTPException(409, "所选版本没有可下载的文件")
        archive.writestr(
            "manifest.json",
            encode_json(
                {
                    "project_id": ws_id,
                    "versions": [
                        {
                            **entry,
                            "published_at": entry["published_at"].isoformat() + "Z" if entry["published_at"] else None,
                        }
                        for entry in manifest
                    ],
                }
            ),
        )
    return StreamingResponse(
        archive_chunks(buffer),
        media_type="application/zip",
        headers={**attachment(zip_name), "Content-Length": str(buffer.tell())},
    )


@router.post("/zip")
def package_global(data: ZipInput, user: User):
    return _package_zip(data, user["id"])


@router.post("/projects/{project_id}/zip")
def package(project_id: int, data: ZipInput, user: User):
    return _package_zip(data, user["id"], project_id=project_id)


def register_first_delivery(conn, task_id):
    conn.execute(
        text(
            """INSERT INTO m2_version
               (task_id,project_id,part_number,version,basis_sha,checklist_sha,geometry_sha,html_sha,step_sha,report_sha,
                html_check,step_check,state,published_at)
               SELECT d.task_id,b.project_id,'M12A04-03-301-M16',CONCAT('A0-M1.3-',d.task_id),
               d.basis_sha,d.checklist_sha,d.geometry_sha,d.html_sha,
               d.step_sha,d.report_sha,JSON_OBJECT('passed',true,'legacy_m1',true,'geometry_sha256',LOWER(HEX(d.geometry_sha))),
               JSON_OBJECT('passed',true,'legacy_m1',true,'geometry_sha256',LOWER(HEX(d.geometry_sha)),
                   'report_sha256',LOWER(HEX(d.report_sha))),'published',d.published_at
               FROM m1_delivery d JOIN product_task t ON t.id=d.task_id JOIN source_file s ON s.id=t.source_id
               JOIN upload_batch b ON b.id=s.batch_id WHERE d.task_id=:task ON DUPLICATE KEY UPDATE id=m2_version.id"""
        ),
        {"task": task_id},
    )
