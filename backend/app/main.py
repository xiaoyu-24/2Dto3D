import json
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.admin_routes import router as admin_router
from app.auth import (
    current_user,
    current_user_allow_password_change,
    login_user,
    logout_user,
    require_member_access,
    require_owner_if_own,
    require_workspace_access,
)
from app.db import engine, one, rows
from app.dynamic_routes import router as dynamic_router
from app.ingest import MAX_PDF_BYTES, accept_file, create_batch
from app.library_routes import router as library_router
from app.supplements import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS_PER_TASK
from app.m1_routes import router as m1_router
from app.m2_routes import router as m2_router
from app.m2_versions import router as version_router
from app.model_config import router as model_config_router
from app.task_deletion import delete_task

app = FastAPI(title="图纸任务平台")
app.include_router(admin_router)
app.include_router(m1_router)
app.include_router(m2_router)
app.include_router(version_router)
app.include_router(model_config_router)
app.include_router(dynamic_router)
app.include_router(library_router)
User = Annotated[dict, Depends(current_user)]
SessionUser = Annotated[dict, Depends(current_user_allow_password_change)]


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get("X-Requested-With") != "drawing-web":
        return JSONResponse({"detail": "请求缺少同源校验头"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(request: Request, error: SQLAlchemyError):
    return JSONResponse({"detail": "数据库暂不可用，请重试原请求以核对接收结果"}, status_code=503)


class LoginInput(BaseModel):
    login: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=1024)


class BatchInput(BaseModel):
    request_key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")
    is_eval: bool = False


@app.get("/api/health")
def health():
    with engine.connect() as conn:
        one(conn, "SELECT 1")
    return {"ok": True}


@app.post("/api/login")
def login(data: LoginInput, response: Response):
    return login_user(data.login, data.password, response)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    return logout_user(request, response)


@app.get("/api/me")
def me(user: SessionUser):
    return user


def _iso_utc(value):
    return value.isoformat(timespec="seconds") + "Z" if hasattr(value, "isoformat") else value


def _list_batches(
    user_id: int,
    *,
    project_id: int | None = None,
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
        owner_clause = "AND upload_batch.user_id=:uid" if access["view_scope"] == "own" else ""
        if eval_only:
            eval_clause = "AND upload_batch.is_eval=TRUE"
        elif include_eval:
            eval_clause = ""
        else:
            eval_clause = "AND upload_batch.is_eval=FALSE"
        items = rows(
            conn,
            f"""SELECT id,user_id,is_eval,created_at FROM upload_batch
                WHERE project_id=:project {owner_clause} {eval_clause}
                  AND EXISTS (
                    SELECT 1 FROM source_file f
                    JOIN product_task t ON t.source_id=f.id AND t.scope_key='file'
                    WHERE f.batch_id=upload_batch.id AND t.deleted_at IS NULL
                  )
                ORDER BY id DESC LIMIT 100""",
            project=ws_id,
            uid=user_id,
        )
    return [
        {
            "id": row["id"],
            "user_id": row["user_id"],
            "is_eval": bool(row["is_eval"]),
            "created_at": _iso_utc(row["created_at"]),
        }
        for row in items
    ]


@app.post("/api/batches")
def new_global_batch(data: BatchInput, user: User):
    return create_batch(None, user["id"], data.request_key, is_eval=data.is_eval)


@app.get("/api/batches")
def global_batches(user: User, include_eval: bool = False, eval_only: bool = False):
    return _list_batches(user["id"], include_eval=include_eval, eval_only=eval_only)


@app.post("/api/projects/{project_id}/batches")
def new_batch(project_id: int, data: BatchInput, user: User):
    return create_batch(project_id, user["id"], data.request_key, is_eval=data.is_eval)


@app.get("/api/projects/{project_id}/batches")
def batches(project_id: int, user: User, include_eval: bool = False, eval_only: bool = False):
    return _list_batches(user["id"], project_id=project_id, include_eval=include_eval, eval_only=eval_only)


@app.post("/api/batches/{batch_id}/files", status_code=202)
def upload(
    batch_id: int,
    user: User,
    client_file_key: Annotated[str, Form(pattern=r"^[A-Za-z0-9_-]{1,96}$")],
    file: Annotated[UploadFile, File()],
    workflow: Annotated[Literal["m1", "m2", "dynamic"], Form()] = "m1",
    user_hint: Annotated[str | None, Form(max_length=1000)] = None,
    user_notes: Annotated[str | None, Form(max_length=4000)] = None,
    attachments: Annotated[list[UploadFile] | None, File()] = None,
    attachment_notes: Annotated[str | None, Form(max_length=2000)] = None,
    profile_id: Annotated[int | None, Form(gt=0)] = None,
    reviewer_profile_id: Annotated[int | None, Form(gt=0)] = None,
    disable_reviewer: Annotated[bool, Form()] = False,
    bypass_library: Annotated[bool, Form()] = False,
):
    filename = (file.filename or "drawing.pdf").replace("\\", "/").rsplit("/", 1)[-1]
    if not filename or len(filename) > 255:
        raise HTTPException(422, "文件名长度须为 1–255 个字符")

    parsed_att_notes: list[str | None] = []
    if attachment_notes and attachment_notes.strip():
        import json as _json

        try:
            raw_notes = _json.loads(attachment_notes)
        except ValueError as exc:
            raise HTTPException(422, "attachment_notes 必须为合法 JSON 数组") from exc
        if not isinstance(raw_notes, list):
            raise HTTPException(422, "attachment_notes 必须为 JSON 字符串数组")
        parsed_att_notes = [None if x is None else str(x) for x in raw_notes]

    att_files = list(attachments or [])
    if len(att_files) > MAX_ATTACHMENTS_PER_TASK:
        raise HTTPException(422, f"每个任务最多附加 {MAX_ATTACHMENTS_PER_TASK} 个补充附件")

    att_items: list[tuple[str, bytes, str | None]] = []
    for idx, att in enumerate(att_files):
        att_name = (att.filename or f"attachment-{idx + 1}").replace("\\", "/").rsplit("/", 1)[-1]
        att_body = att.file.read(MAX_ATTACHMENT_BYTES + 1)
        att_note = parsed_att_notes[idx] if idx < len(parsed_att_notes) else None
        att_items.append((att_name, att_body, att_note))

    return accept_file(
        batch_id,
        user["id"],
        client_file_key,
        filename,
        file.file.read(MAX_PDF_BYTES + 1),
        workflow,
        user_hint=user_hint,
        user_notes=user_notes,
        attachments=att_items,
        profile_id=profile_id,
        reviewer_profile_id=reviewer_profile_id,
        disable_reviewer=disable_reviewer,
        bypass_library=bypass_library,
    )


@app.get("/api/batches/{batch_id}")
def batch_detail(batch_id: int, user: User):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        batch = one(
            conn,
            "SELECT id,project_id,user_id,is_eval,created_at FROM upload_batch WHERE id=:id",
            id=batch_id,
        )
        if not batch:
            raise HTTPException(404, "批次不存在")
        access = require_workspace_access(conn, user["id"])
        require_owner_if_own(access, batch["user_id"], user["id"], detail="批次不存在")
        files = rows(
            conn,
            """SELECT f.id,f.filename,LOWER(HEX(f.sha)) AS sha256,f.state AS receipt,
               JSON_UNQUOTE(JSON_EXTRACT(f.selection_json,'$.workflow')) AS workflow,
               JSON_UNQUOTE(JSON_EXTRACT(f.selection_json,'$.source_kind')) AS source_kind,
               t.id AS task_id,t.state,r.part_number,r.provider_name,r.model_name,s.state AS stage_state,s.attempts,s.error_text,
               v.id AS version_id,v.version
               FROM source_file f JOIN product_task t ON t.source_id=f.id AND t.scope_key='file'
               JOIN task_stage s ON s.id=(SELECT MAX(id) FROM task_stage WHERE task_id=t.id)
               LEFT JOIN dynamic_run r ON r.task_id=t.id
               LEFT JOIN m2_version v ON v.task_id=t.id
               WHERE f.batch_id=:id AND t.deleted_at IS NULL ORDER BY f.id""",
            id=batch_id,
        )
        products = rows(
            conn,
            """SELECT t.source_id,t.id AS task_id,p.part_number,t.state,q.state AS stage_state,q.error_text,
               v.id AS version_id,v.version FROM m2_product p JOIN product_task t ON t.id=p.task_id
               JOIN source_file f ON f.id=t.source_id LEFT JOIN m2_version v ON v.task_id=t.id
               JOIN task_stage q ON q.id=(SELECT MAX(id) FROM task_stage WHERE task_id=t.id)
               WHERE f.batch_id=:id AND t.deleted_at IS NULL ORDER BY t.id""",
            id=batch_id,
        )
    grouped = {file["id"]: [] for file in files}
    for product in products:
        if product["source_id"] in grouped:
            grouped[product["source_id"]].append(product)
    batch_dict = dict(batch)
    batch_dict["is_eval"] = bool(batch_dict.get("is_eval"))
    batch_dict["created_at"] = _iso_utc(batch_dict.get("created_at"))
    return {**batch_dict, "files": [{**file, "products": grouped[file["id"]]} for file in files]}


def authorized_task(conn, task_id: int, user_id: int):
    task = one(
        conn,
        """SELECT t.id,t.state,f.filename,b.project_id,b.user_id AS owner_user_id,s.id AS stage_id,s.state AS stage_state,
           s.attempts,s.error_text,LOWER(HEX(s.input_sha)) AS sha256,s.output_sha,
           JSON_UNQUOTE(JSON_EXTRACT(f.selection_json,'$.workflow')) AS workflow,
           COALESCE(p.part_number, r.part_number) AS part_number
           FROM product_task t JOIN source_file f ON f.id=t.source_id
           JOIN upload_batch b ON b.id=f.batch_id LEFT JOIN m2_product p ON p.task_id=t.id
           LEFT JOIN dynamic_run r ON r.task_id=t.id
           JOIN product_task shared ON shared.source_id=f.id AND shared.scope_key='file'
           JOIN task_stage s ON s.id=(SELECT MIN(id) FROM task_stage WHERE task_id=shared.id)
           WHERE t.id=:id AND t.deleted_at IS NULL""",
        id=task_id,
    )
    if not task:
        raise HTTPException(404, "任务不存在")
    access = require_workspace_access(conn, user_id)
    require_owner_if_own(access, task["owner_user_id"], user_id, detail="任务不存在")
    return dict(task)


@app.get("/api/tasks/{task_id}")
def task_detail(task_id: int, user: User):
    with engine.connect() as conn:
        task = authorized_task(conn, task_id, user["id"])
        output_sha = task.pop("output_sha")
        task["checkpoint"] = None
        if output_sha:
            result = one(conn, "SELECT body FROM file_bytes WHERE sha=:sha", sha=output_sha)
            task["checkpoint"] = json.loads(result["body"])
    return task


@app.get("/api/tasks/{task_id}/events")
def task_events(task_id: int, user: User, after: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        authorized_task(conn, task_id, user["id"])
        events = rows(
            conn,
            """SELECT e.id,e.kind,e.fence,e.detail,e.created_at,s.stage_name FROM stage_event e
               JOIN task_stage s ON s.id=e.stage_id WHERE s.task_id=:task AND e.id>:after ORDER BY e.id LIMIT 100""",
            task=task_id,
            after=after,
        )
    return [{**row, "detail": json.loads(row["detail"])} for row in events]


@app.delete("/api/tasks/{task_id}")
def remove_task(task_id: int, user: User, delete_artifacts: bool = False):
    with engine.begin() as conn:
        return delete_task(conn, task_id, user["id"], delete_artifacts=delete_artifacts)
