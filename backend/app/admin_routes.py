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
    password_hash,
    require_project_manager,
    require_system_admin,
)
from app.db import engine, one, rows

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]
PasswordChangeUser = Annotated[dict, Depends(current_user_allow_password_change)]


def _iso_utc(value):
    return value.isoformat(timespec="seconds") + "Z" if hasattr(value, "isoformat") else value


class ChangePasswordInput(BaseModel):
    old_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class MembershipAssignment(BaseModel):
    project_id: int = Field(gt=0)
    role: Literal["reader", "operator", "admin"] = "operator"
    view_scope: Literal["all", "own"] = "own"


class CreateUserInput(BaseModel):
    login: str = Field(pattern=r"^[A-Za-z0-9._@-]{2,80}$")
    display_name: str | None = Field(default=None, max_length=120)
    is_admin: bool = False
    memberships: list[MembershipAssignment] = Field(default_factory=list, max_length=50)


class UpdateUserInput(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    is_admin: bool | None = None


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class MemberUpsertInput(BaseModel):
    role: Literal["reader", "operator", "admin"] = "operator"
    view_scope: Literal["all", "own"] = "all"


def _effective_scope(role: str, view_scope: str) -> str:
    return "all" if role == "admin" else view_scope


@router.post("/me/password")
def update_my_password(data: ChangePasswordInput, request: Request, _user: PasswordChangeUser):
    return change_own_password(request, data.old_password, data.new_password)


@router.get("/admin/users")
def list_users(user: User):
    require_system_admin(user)
    with engine.connect() as conn:
        user_rows = rows(
            conn,
            """SELECT id, login, display_name, is_admin, is_active, must_change_password, created_at
               FROM app_user ORDER BY id""",
        )
        member_rows = rows(
            conn,
            """SELECT m.user_id, m.project_id, p.name AS project_name, m.role, m.view_scope
               FROM project_member m
               JOIN project p ON p.id=m.project_id
               ORDER BY m.project_id""",
        )
    by_user: dict[int, list[dict]] = {}
    for m in member_rows:
        uid = int(m["user_id"])
        role = m["role"]
        by_user.setdefault(uid, []).append({
            "project_id": int(m["project_id"]),
            "project_name": m["project_name"],
            "role": role,
            "view_scope": _effective_scope(role, m["view_scope"]),
        })
    return [
        {
            "id": int(u["id"]),
            "login": u["login"],
            "display_name": u.get("display_name") or "",
            "is_admin": bool(u["is_admin"]),
            "is_active": bool(u["is_active"]),
            "must_change_password": bool(u["must_change_password"]),
            "created_at": _iso_utc(u.get("created_at")),
            "projects": by_user.get(int(u["id"]), []),
        }
        for u in user_rows
    ]


@router.post("/admin/users", status_code=201)
def create_user(data: CreateUserInput, user: User):
    require_system_admin(user)
    login = data.login.strip()
    display_name = (data.display_name or "").strip() or None
    initial_hash = password_hash.hash(DEFAULT_INITIAL_PASSWORD)
    with engine.begin() as conn:
        for item in data.memberships:
            exists = one(conn, "SELECT id FROM project WHERE id=:pid", pid=item.project_id)
            if not exists:
                raise HTTPException(422, f"项目 #{item.project_id} 不存在")
        try:
            new_id = conn.execute(
                text("""INSERT INTO app_user (login, display_name, password_hash, is_admin, must_change_password, is_active)
                    VALUES (:login, :name, :hash, :is_admin, TRUE, TRUE)"""),
                {"login": login, "name": display_name, "hash": initial_hash, "is_admin": bool(data.is_admin)},
            ).lastrowid
        except IntegrityError as exc:
            raise HTTPException(409, f"账号「{login}」已存在") from exc

        seen_projects: set[int] = set()
        for item in data.memberships:
            if item.project_id in seen_projects:
                continue
            seen_projects.add(item.project_id)
            conn.execute(
                text("""INSERT INTO project_member (project_id, user_id, role, view_scope)
                    VALUES (:pid, :uid, :role, :scope)"""),
                {
                    "pid": item.project_id,
                    "uid": new_id,
                    "role": item.role,
                    "scope": _effective_scope(item.role, item.view_scope),
                },
            )
    return {
        "id": int(new_id),
        "login": login,
        "display_name": display_name or "",
        "is_admin": bool(data.is_admin),
        "is_active": True,
        "must_change_password": True,
        "initial_password": DEFAULT_INITIAL_PASSWORD,
    }


@router.patch("/admin/users/{target_id}")
def update_user(target_id: int, data: UpdateUserInput, user: User):
    require_system_admin(user)
    with engine.begin() as conn:
        target = one(conn, "SELECT * FROM app_user WHERE id=:id FOR UPDATE", id=target_id)
        if not target:
            raise HTTPException(404, "用户不存在")
        next_active = target["is_active"] if data.is_active is None else bool(data.is_active)
        next_admin = target["is_admin"] if data.is_admin is None else bool(data.is_admin)
        next_name = target["display_name"] if data.display_name is None else (data.display_name.strip() or None)

        if target_id == user["id"]:
            if not next_active:
                raise HTTPException(409, "不能停用当前登录的管理员账号")
            if not next_admin:
                raise HTTPException(409, "不能撤销自己的系统管理员权限")

        if bool(target["is_admin"]) and bool(target["is_active"]) and (not next_admin or not next_active):
            others = one(
                conn,
                "SELECT COUNT(*) AS cnt FROM app_user WHERE is_admin=TRUE AND is_active=TRUE AND id<>:id",
                id=target_id,
            )
            if int(others["cnt"]) < 1:
                raise HTTPException(409, "系统至少需要保留一名启用中的系统管理员")

        conn.execute(
            text("UPDATE app_user SET display_name=:name, is_active=:active, is_admin=:admin WHERE id=:id"),
            {"name": next_name, "active": next_active, "admin": next_admin, "id": target_id},
        )
        if not next_active:
            conn.execute(text("DELETE FROM user_session WHERE user_id=:id"), {"id": target_id})

    return {
        "id": int(target_id),
        "login": target["login"],
        "display_name": next_name or "",
        "is_admin": bool(next_admin),
        "is_active": bool(next_active),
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


@router.get("/admin/projects")
def list_managed_projects(user: User):
    with engine.connect() as conn:
        if user.get("is_admin"):
            items = rows(
                conn,
                """SELECT p.id, p.name,
                          (SELECT COUNT(*) FROM project_member m WHERE m.project_id=p.id) AS member_count,
                          my.role AS my_role, my.view_scope AS my_view_scope
                   FROM project p
                   LEFT JOIN project_member my ON my.project_id=p.id AND my.user_id=:uid
                   ORDER BY p.id""",
                uid=user["id"],
            )
        else:
            items = rows(
                conn,
                """SELECT p.id, p.name,
                          (SELECT COUNT(*) FROM project_member m WHERE m.project_id=p.id) AS member_count,
                          my.role AS my_role, my.view_scope AS my_view_scope
                   FROM project p
                   JOIN project_member my ON my.project_id=p.id AND my.user_id=:uid AND my.role='admin'
                   ORDER BY p.id""",
                uid=user["id"],
            )
    return [
        {
            "id": int(row["id"]),
            "name": row["name"],
            "member_count": int(row["member_count"]),
            "my_role": row["my_role"],
            "my_view_scope": _effective_scope(row["my_role"], row["my_view_scope"]) if row["my_role"] else None,
        }
        for row in items
    ]


@router.post("/projects", status_code=201)
def create_project(data: ProjectInput, user: User):
    require_system_admin(user)
    name = data.name.strip()
    if not name:
        raise HTTPException(422, "项目名称不能为空")
    with engine.begin() as conn:
        pid = conn.execute(text("INSERT INTO project (name) VALUES (:name)"), {"name": name}).lastrowid
        conn.execute(
            text("""INSERT INTO project_member (project_id, user_id, role, view_scope)
                VALUES (:pid, :uid, 'admin', 'all')"""),
            {"pid": pid, "uid": user["id"]},
        )
    return {"id": int(pid), "name": name, "role": "admin", "view_scope": "all"}


@router.patch("/projects/{project_id}")
def rename_project(project_id: int, data: ProjectInput, user: User):
    name = data.name.strip()
    if not name:
        raise HTTPException(422, "项目名称不能为空")
    with engine.begin() as conn:
        require_project_manager(conn, project_id, user)
        conn.execute(text("UPDATE project SET name=:name WHERE id=:id"), {"name": name, "id": project_id})
    return {"id": int(project_id), "name": name}


@router.get("/projects/{project_id}/members")
def list_project_members(project_id: int, user: User):
    with engine.connect() as conn:
        proj = require_project_manager(conn, project_id, user)
        members = rows(
            conn,
            """SELECT u.id AS user_id, u.login, u.display_name, u.is_admin, u.is_active, m.role, m.view_scope
               FROM project_member m
               JOIN app_user u ON u.id=m.user_id
               WHERE m.project_id=:pid
               ORDER BY FIELD(m.role, 'admin', 'operator', 'reader'), u.id""",
            pid=project_id,
        )
        candidates = rows(
            conn,
            """SELECT u.id AS user_id, u.login, u.display_name, u.is_admin
               FROM app_user u
               WHERE u.is_active=TRUE
                 AND NOT EXISTS (SELECT 1 FROM project_member m WHERE m.project_id=:pid AND m.user_id=u.id)
               ORDER BY u.id""",
            pid=project_id,
        )
    return {
        "project": proj,
        "members": [
            {
                "user_id": int(m["user_id"]),
                "login": m["login"],
                "display_name": m.get("display_name") or "",
                "is_admin": bool(m["is_admin"]),
                "is_active": bool(m["is_active"]),
                "role": m["role"],
                "view_scope": _effective_scope(m["role"], m["view_scope"]),
            }
            for m in members
        ],
        "candidates": [
            {
                "user_id": int(c["user_id"]),
                "login": c["login"],
                "display_name": c.get("display_name") or "",
                "is_admin": bool(c["is_admin"]),
            }
            for c in candidates
        ],
    }


@router.put("/projects/{project_id}/members/{member_user_id}")
def upsert_project_member(project_id: int, member_user_id: int, data: MemberUpsertInput, user: User):
    scope = _effective_scope(data.role, data.view_scope)
    with engine.begin() as conn:
        require_project_manager(conn, project_id, user)
        target_user = one(conn, "SELECT id, login, display_name, is_active FROM app_user WHERE id=:id", id=member_user_id)
        if not target_user:
            raise HTTPException(404, "用户不存在")
        existing = one(
            conn,
            "SELECT role, view_scope FROM project_member WHERE project_id=:pid AND user_id=:uid FOR UPDATE",
            pid=project_id,
            uid=member_user_id,
        )
        if existing and existing["role"] == "admin" and data.role != "admin":
            others = one(
                conn,
                """SELECT COUNT(*) AS cnt FROM project_member m
                   JOIN app_user u ON u.id=m.user_id
                   WHERE m.project_id=:pid AND m.role='admin' AND u.is_active=TRUE AND m.user_id<>:uid""",
                pid=project_id,
                uid=member_user_id,
            )
            if int(others["cnt"]) < 1:
                raise HTTPException(409, "项目至少需要保留一名启用中的项目管理员")
        conn.execute(
            text("""INSERT INTO project_member (project_id, user_id, role, view_scope)
                VALUES (:pid, :uid, :role, :scope)
                ON DUPLICATE KEY UPDATE role=VALUES(role), view_scope=VALUES(view_scope)"""),
            {"pid": project_id, "uid": member_user_id, "role": data.role, "scope": scope},
        )
    return {
        "project_id": int(project_id),
        "user_id": int(member_user_id),
        "login": target_user["login"],
        "display_name": target_user.get("display_name") or "",
        "role": data.role,
        "view_scope": scope,
    }


@router.delete("/projects/{project_id}/members/{member_user_id}")
def remove_project_member(project_id: int, member_user_id: int, user: User):
    with engine.begin() as conn:
        require_project_manager(conn, project_id, user)
        existing = one(
            conn,
            "SELECT role FROM project_member WHERE project_id=:pid AND user_id=:uid FOR UPDATE",
            pid=project_id,
            uid=member_user_id,
        )
        if not existing:
            raise HTTPException(404, "该用户不是本项目成员")
        if existing["role"] == "admin":
            others = one(
                conn,
                """SELECT COUNT(*) AS cnt FROM project_member m
                   JOIN app_user u ON u.id=m.user_id
                   WHERE m.project_id=:pid AND m.role='admin' AND u.is_active=TRUE AND m.user_id<>:uid""",
                pid=project_id,
                uid=member_user_id,
            )
            if int(others["cnt"]) < 1:
                raise HTTPException(409, "项目至少需要保留一名启用中的项目管理员")
        conn.execute(
            text("DELETE FROM project_member WHERE project_id=:pid AND user_id=:uid"),
            {"pid": project_id, "uid": member_user_id},
        )
    return {"removed": True, "project_id": int(project_id), "user_id": int(member_user_id)}
