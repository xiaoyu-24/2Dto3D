import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth import (
    DEFAULT_INITIAL_PASSWORD,
    change_own_password,
    current_user,
    current_user_allow_password_change,
    default_workspace_id,
    password_hash,
    require_system_admin,
)
from app.db import engine, one, rows, task_concurrency_limit
from app.external_research import (
    normalize_and_validate_domains,
    read_external_research_settings,
)
from app.queue import NON_CAD_STAGES

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]
PasswordChangeUser = Annotated[dict, Depends(current_user_allow_password_change)]
MULTI_PROJECT_GONE_DETAIL = "系统已合并为单一全局工作区，已取消多项目功能"


def _iso_utc(value):
    return value.isoformat(timespec="seconds") + "Z" if hasattr(value, "isoformat") else value


class ChangePasswordInput(BaseModel):
    old_password: str | None = Field(default=None, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class CreateUserInput(BaseModel):
    login: str = Field(pattern=r"^[A-Za-z0-9._@-]{2,80}$")
    display_name: str | None = Field(default=None, max_length=120)
    role: Literal["admin", "operator", "reader"] = "operator"
    view_scope: Literal["all", "own"] = "own"


class UpdateUserInput(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    role: Literal["admin", "operator", "reader"] | None = None
    view_scope: Literal["all", "own"] | None = None


class ConcurrencySettingsInput(BaseModel):
    max_concurrent_tasks: int = Field(ge=1, le=16)


class ExternalResearchSettingsInput(BaseModel):
    external_research_enabled: bool = False
    research_profile_id: int | None = Field(default=None, gt=0)
    research_allowed_domains: list[str] = Field(default_factory=list)
    research_max_searches: int = Field(default=3, ge=1, le=10)
    research_max_fetches: int = Field(default=5, ge=1, le=15)
    research_archive_fetch: bool = True
    research_cache_ttl_days: int = Field(default=180, ge=1, le=365)


def _read_concurrency_state(conn) -> dict:
    limit = task_concurrency_limit()
    setting = one(conn, "SELECT max_concurrent_tasks, updated_at FROM platform_setting WHERE id=1")
    running = one(
        conn,
        f"""SELECT COUNT(*) AS cnt FROM task_stage
            WHERE stage_name IN ({NON_CAD_STAGES})
              AND state='running' AND lease_until > UTC_TIMESTAMP(6)""",
    )
    queued = one(
        conn,
        f"""SELECT COUNT(*) AS cnt FROM task_stage
            WHERE stage_name IN ({NON_CAD_STAGES})
              AND state='ready' AND ready_at <= UTC_TIMESTAMP(6)""",
    )
    return {
        "max_concurrent_tasks": int(setting["max_concurrent_tasks"]) if setting else 1,
        "limit": limit,
        "running": int(running["cnt"]) if running else 0,
        "queued": int(queued["cnt"]) if queued else 0,
        "updated_at": _iso_utc(setting["updated_at"]) if setting else None,
    }


def _effective_scope(role: str, view_scope: str) -> str:
    return "all" if role == "admin" else view_scope


@router.post("/me/password")
def update_my_password(data: ChangePasswordInput, request: Request, _user: PasswordChangeUser):
    return change_own_password(request, data.old_password, data.new_password)


@router.get("/admin/users")
def list_users(user: User):
    require_system_admin(user)
    with engine.connect() as conn:
        ws_id = default_workspace_id(conn)
        user_rows = rows(
            conn,
            """SELECT u.id, u.login, u.display_name, u.is_admin, u.is_active,
                      u.must_change_password, u.created_at, m.role, m.view_scope
               FROM app_user u
               LEFT JOIN project_member m ON m.user_id=u.id AND m.project_id=:ws
               ORDER BY u.id""",
            ws=ws_id,
        )
    result = []
    for u in user_rows:
        role = "admin" if (bool(u["is_admin"]) or u.get("role") == "admin") else (u.get("role") or "reader")
        scope = _effective_scope(role, u.get("view_scope") or "own")
        result.append({
            "id": int(u["id"]),
            "login": u["login"],
            "display_name": u.get("display_name") or "",
            "is_admin": role == "admin",
            "role": role,
            "view_scope": scope,
            "is_active": bool(u["is_active"]),
            "must_change_password": bool(u["must_change_password"]),
            "created_at": _iso_utc(u.get("created_at")),
        })
    return result


@router.post("/admin/users", status_code=201)
def create_user(data: CreateUserInput, user: User):
    require_system_admin(user)
    login = data.login.strip()
    display_name = (data.display_name or "").strip() or None
    initial_hash = password_hash.hash(DEFAULT_INITIAL_PASSWORD)
    is_admin = data.role == "admin"
    scope = _effective_scope(data.role, data.view_scope)

    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        try:
            new_id = conn.execute(
                text(
                    """INSERT INTO app_user (login, display_name, password_hash, is_admin, must_change_password, is_active)
                       VALUES (:login, :name, :hash, :is_admin, TRUE, TRUE)"""
                ),
                {"login": login, "name": display_name, "hash": initial_hash, "is_admin": is_admin},
            ).lastrowid
        except IntegrityError as exc:
            raise HTTPException(409, f"账号「{login}」已存在") from exc

        conn.execute(
            text(
                """INSERT INTO project_member (project_id, user_id, role, view_scope)
                   VALUES (:pid, :uid, :role, :scope)"""
            ),
            {"pid": ws_id, "uid": new_id, "role": data.role, "scope": scope},
        )
    return {
        "id": int(new_id),
        "login": login,
        "display_name": display_name or "",
        "is_admin": is_admin,
        "role": data.role,
        "view_scope": scope,
        "is_active": True,
        "must_change_password": True,
        "initial_password": DEFAULT_INITIAL_PASSWORD,
    }


@router.patch("/admin/users/{target_id}")
def update_user(target_id: int, data: UpdateUserInput, user: User):
    require_system_admin(user)
    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        target = one(conn, "SELECT * FROM app_user WHERE id=:id FOR UPDATE", id=target_id)
        if not target:
            raise HTTPException(404, "用户不存在")
        member = one(
            conn,
            "SELECT role, view_scope FROM project_member WHERE project_id=:pid AND user_id=:uid FOR UPDATE",
            pid=ws_id,
            uid=target_id,
        )
        cur_role = "admin" if (bool(target["is_admin"]) or (member and member["role"] == "admin")) else (member["role"] if member else "reader")
        cur_scope = _effective_scope(cur_role, member["view_scope"] if member else "own")

        next_active = bool(target["is_active"]) if data.is_active is None else bool(data.is_active)
        next_role = cur_role if data.role is None else data.role
        next_admin = next_role == "admin"
        raw_scope = cur_scope if data.view_scope is None else data.view_scope
        next_scope = _effective_scope(next_role, raw_scope)
        next_name = target["display_name"] if data.display_name is None else (data.display_name.strip() or None)

        if target_id == user["id"]:
            if not next_active:
                raise HTTPException(409, "不能停用当前登录的管理员账号")
            if not next_admin:
                raise HTTPException(409, "不能撤销自己的管理员权限")

        if cur_role == "admin" and bool(target["is_active"]) and (not next_admin or not next_active):
            others = one(
                conn,
                "SELECT COUNT(*) AS cnt FROM app_user WHERE is_admin=TRUE AND is_active=TRUE AND id<>:id",
                id=target_id,
            )
            if int(others["cnt"]) < 1:
                raise HTTPException(409, "系统至少需要保留一名启用中的管理员")

        conn.execute(
            text("UPDATE app_user SET display_name=:name, is_active=:active, is_admin=:admin WHERE id=:id"),
            {"name": next_name, "active": next_active, "admin": next_admin, "id": target_id},
        )
        conn.execute(
            text(
                """INSERT INTO project_member (project_id, user_id, role, view_scope)
                   VALUES (:pid, :uid, :role, :scope)
                   ON DUPLICATE KEY UPDATE role=VALUES(role), view_scope=VALUES(view_scope)"""
            ),
            {"pid": ws_id, "uid": target_id, "role": next_role, "scope": next_scope},
        )
        if not next_active:
            conn.execute(text("DELETE FROM user_session WHERE user_id=:id"), {"id": target_id})

    return {
        "id": int(target_id),
        "login": target["login"],
        "display_name": next_name or "",
        "is_admin": next_admin,
        "role": next_role,
        "view_scope": next_scope,
        "is_active": next_active,
        "must_change_password": bool(target["must_change_password"]),
    }


@router.post("/admin/users/{target_id}/reset-password")
def reset_user_password(target_id: int, user: User):
    require_system_admin(user)
    if target_id == user["id"]:
        raise HTTPException(409, "请通过右上角账号菜单修改自己的密码")
    with engine.begin() as conn:
        target = one(conn, "SELECT id, login FROM app_user WHERE id=:id FOR UPDATE", id=target_id)
        if not target:
            raise HTTPException(404, "用户不存在")
        conn.execute(
            text("UPDATE app_user SET password_hash=:hash, must_change_password=TRUE WHERE id=:id"),
            {"hash": password_hash.hash(DEFAULT_INITIAL_PASSWORD), "id": target_id},
        )
        conn.execute(text("DELETE FROM user_session WHERE user_id=:id"), {"id": target_id})
    return {
        "id": int(target_id),
        "login": target["login"],
        "must_change_password": True,
        "initial_password": DEFAULT_INITIAL_PASSWORD,
    }


@router.get("/admin/settings/concurrency")
def get_concurrency_settings(user: User):
    require_system_admin(user)
    with engine.connect() as conn:
        return _read_concurrency_state(conn)


@router.put("/admin/settings/concurrency")
def update_concurrency_settings(data: ConcurrencySettingsInput, user: User):
    require_system_admin(user)
    limit = task_concurrency_limit()
    if data.max_concurrent_tasks > limit:
        raise HTTPException(422, f"超过服务器允许的上限 {limit}")
    with engine.begin() as conn:
        conn.execute(
            text(
                """INSERT INTO platform_setting (id, max_concurrent_tasks, updated_by)
                   VALUES (1, :val, :uid)
                   ON DUPLICATE KEY UPDATE
                     max_concurrent_tasks=VALUES(max_concurrent_tasks),
                     updated_by=VALUES(updated_by)"""
            ),
            {"val": data.max_concurrent_tasks, "uid": user["id"]},
        )
        return _read_concurrency_state(conn)


@router.get("/admin/settings/external-research")
def get_external_research_settings(user: User):
    require_system_admin(user)
    with engine.connect() as conn:
        return read_external_research_settings(conn)


@router.put("/admin/settings/external-research")
def update_external_research_settings(data: ExternalResearchSettingsInput, user: User):
    require_system_admin(user)
    try:
        domains = normalize_and_validate_domains(data.research_allowed_domains)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    with engine.begin() as conn:
        ws_id = default_workspace_id(conn)
        if data.research_profile_id is not None:
            prof = one(
                conn,
                "SELECT id, enabled FROM project_model_profile WHERE id=:id AND project_id=:ws",
                id=data.research_profile_id,
                ws=ws_id,
            )
            if not prof or not bool(prof["enabled"]):
                raise HTTPException(422, "指定的外部检索模型供应商不存在或未启用")
        conn.execute(
            text(
                """INSERT INTO platform_setting (
                       id, max_concurrent_tasks, updated_by,
                       external_research_enabled, research_profile_id,
                       research_allowed_domains_json, research_max_searches,
                       research_max_fetches, research_archive_fetch,
                       research_cache_ttl_days
                   )
                   VALUES (1, 2, :uid, :enabled, :pid, :domains, :max_s, :max_f, :arch, :ttl)
                   ON DUPLICATE KEY UPDATE
                     updated_by=VALUES(updated_by),
                     external_research_enabled=VALUES(external_research_enabled),
                     research_profile_id=VALUES(research_profile_id),
                     research_allowed_domains_json=VALUES(research_allowed_domains_json),
                     research_max_searches=VALUES(research_max_searches),
                     research_max_fetches=VALUES(research_max_fetches),
                     research_archive_fetch=VALUES(research_archive_fetch),
                     research_cache_ttl_days=VALUES(research_cache_ttl_days)"""
            ),
            {
                "uid": user["id"],
                "enabled": 1 if data.external_research_enabled else 0,
                "pid": data.research_profile_id,
                "domains": json.dumps(domains, ensure_ascii=False),
                "max_s": int(data.research_max_searches),
                "max_f": int(data.research_max_fetches),
                "arch": 1 if data.research_archive_fetch else 0,
                "ttl": int(data.research_cache_ttl_days),
            },
        )
        return read_external_research_settings(conn)


def _multi_project_gone():
    raise HTTPException(410, MULTI_PROJECT_GONE_DETAIL)


@router.get("/projects")
def decommissioned_list_projects(_user: User):
    _multi_project_gone()


@router.get("/admin/projects")
def decommissioned_admin_projects(_user: User):
    _multi_project_gone()


@router.post("/projects")
def decommissioned_create_project(_user: User):
    _multi_project_gone()


@router.patch("/projects/{project_id}")
def decommissioned_rename_project(project_id: int, _user: User):
    _multi_project_gone()


@router.get("/projects/{project_id}/members")
def decommissioned_list_members(project_id: int, _user: User):
    _multi_project_gone()


@router.put("/projects/{project_id}/members/{member_user_id}")
def decommissioned_upsert_member(project_id: int, member_user_id: int, _user: User):
    _multi_project_gone()


@router.delete("/projects/{project_id}/members/{member_user_id}")
def decommissioned_remove_member(project_id: int, member_user_id: int, _user: User):
    _multi_project_gone()
