import hashlib
import os
import secrets

from fastapi import HTTPException, Request, Response
from pwdlib import PasswordHash
from sqlalchemy import text

from app.db import engine, one

password_hash = PasswordHash.recommended()
dummy_hash = password_hash.hash(secrets.token_urlsafe(32))
COOKIE = "drawing_session"
DEFAULT_INITIAL_PASSWORD = "888888"
MIN_NEW_PASSWORD_LENGTH = 8
DEFAULT_WORKSPACE_NAME = "默认工作区"


def default_workspace_id(conn) -> int:
    row = one(conn, "SELECT id FROM project ORDER BY id ASC LIMIT 1")
    if not row:
        raise HTTPException(500, "默认工作区未初始化")
    return int(row["id"])


def _resolve_access(conn, user_row) -> dict:
    ws_id = default_workspace_id(conn)
    member = one(
        conn,
        "SELECT role, view_scope FROM project_member WHERE project_id=:pid AND user_id=:uid",
        pid=ws_id,
        uid=user_row["id"],
    )
    if bool(user_row.get("is_admin")) or (member and member["role"] == "admin"):
        return {"role": "admin", "view_scope": "all", "has_membership": bool(member)}
    if not member:
        return {"role": "reader", "view_scope": "own", "has_membership": False}
    role = member["role"]
    view_scope = member.get("view_scope") or "all"
    return {"role": role, "view_scope": view_scope, "has_membership": True}


def _serialize_user(conn, row) -> dict:
    access = _resolve_access(conn, row)
    role = access["role"]
    return {
        "id": int(row["id"]),
        "login": row["login"],
        "display_name": row.get("display_name") or "",
        "is_admin": role == "admin",
        "role": role,
        "view_scope": access["view_scope"],
        "must_change_password": bool(row.get("must_change_password")),
    }


def login_user(login: str, password: str, response: Response):
    with engine.connect() as conn:
        user = one(conn, "SELECT * FROM app_user WHERE login=:login", login=login)
        valid = password_hash.verify(password, user["password_hash"] if user else dummy_hash)
        if not user or not valid:
            raise HTTPException(401, "账号或密码错误")
        if not user.get("is_active", True):
            raise HTTPException(403, "该账号已被停用，请联系管理员")
        serialized = _serialize_user(conn, user)
    token = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        conn.execute(
            text(
                """INSERT INTO user_session (token_sha,user_id,expires_at)
                   VALUES (:sha,:user_id,DATE_ADD(UTC_TIMESTAMP(6), INTERVAL 8 HOUR))"""
            ),
            {"sha": hashlib.sha256(token.encode()).digest(), "user_id": user["id"]},
        )
    response.set_cookie(
        COOKIE,
        token,
        max_age=8 * 3600,
        httponly=True,
        samesite="lax",
        secure=os.environ.get("COOKIE_SECURE") == "1",
        path="/api",
    )
    return serialized


def current_user_allow_password_change(request: Request) -> dict:
    token = request.cookies.get(COOKIE, "")
    token_sha = hashlib.sha256(token.encode()).digest()
    with engine.connect() as conn:
        user = one(
            conn,
            """SELECT u.id,u.login,u.display_name,u.is_admin,u.must_change_password,u.is_active
               FROM user_session s
               JOIN app_user u ON u.id=s.user_id
               WHERE s.token_sha=:sha AND s.expires_at>UTC_TIMESTAMP(6)""",
            sha=token_sha,
        )
        if not user or not user.get("is_active", True):
            raise HTTPException(401, "请先登录")
        return _serialize_user(conn, user)


def current_user(request: Request) -> dict:
    user = current_user_allow_password_change(request)
    if user["must_change_password"]:
        raise HTTPException(403, "首次登录或密码已重置，请先修改初始密码")
    return user


def logout_user(request: Request, response: Response):
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM user_session WHERE token_sha=:sha"),
            {"sha": hashlib.sha256(request.cookies.get(COOKIE, "").encode()).digest()},
        )
    response.delete_cookie(COOKIE, path="/api")
    return {"ok": True}


def change_own_password(request: Request, old_password: str | None, new_password: str) -> dict:
    token = request.cookies.get(COOKIE, "")
    token_sha = hashlib.sha256(token.encode()).digest()
    session_user = current_user_allow_password_change(request)
    if len(new_password) < MIN_NEW_PASSWORD_LENGTH:
        raise HTTPException(422, f"新密码长度至少为 {MIN_NEW_PASSWORD_LENGTH} 位")
    if new_password == DEFAULT_INITIAL_PASSWORD:
        raise HTTPException(422, f"新密码不能为初始密码 {DEFAULT_INITIAL_PASSWORD}")
    with engine.begin() as conn:
        row = one(conn, "SELECT * FROM app_user WHERE id=:id FOR UPDATE", id=session_user["id"])
        if not row or not row.get("is_active", True):
            raise HTTPException(401, "请先登录")
        if bool(row.get("must_change_password")):
            if password_hash.verify(new_password, row["password_hash"]):
                raise HTTPException(422, "新密码不能与原密码相同")
        else:
            if not old_password:
                raise HTTPException(422, "请输入原密码")
            if not password_hash.verify(old_password, row["password_hash"]):
                raise HTTPException(400, "原密码不正确")
            if new_password == old_password:
                raise HTTPException(422, "新密码不能与原密码相同")
        conn.execute(
            text(
                """UPDATE app_user
                   SET password_hash=:hash, must_change_password=FALSE
                   WHERE id=:id"""
            ),
            {"hash": password_hash.hash(new_password), "id": session_user["id"]},
        )
        conn.execute(
            text("DELETE FROM user_session WHERE user_id=:uid AND token_sha<>:sha"),
            {"uid": session_user["id"], "sha": token_sha},
        )
        updated = one(
            conn,
            "SELECT id,login,display_name,is_admin,must_change_password FROM app_user WHERE id=:id",
            id=session_user["id"],
        )
        return _serialize_user(conn, updated)


def require_system_admin(user: dict):
    if user.get("role") != "admin" and not user.get("is_admin"):
        raise HTTPException(403, "仅管理员可执行此操作")


def require_workspace_access(conn, user_id: int, *, write: bool = False, admin: bool = False) -> dict:
    user_row = one(conn, "SELECT id, is_admin, is_active FROM app_user WHERE id=:uid", uid=user_id)
    if not user_row or not user_row.get("is_active", True):
        raise HTTPException(401, "请先登录")
    access = _resolve_access(conn, user_row)
    if not access["has_membership"] and not bool(user_row.get("is_admin")):
        raise HTTPException(403, "当前账号尚未分配工作区权限")
    role = access["role"]
    if admin and role != "admin":
        raise HTTPException(403, "仅管理员可执行此操作")
    if write and role == "reader":
        raise HTTPException(403, "当前账号只有查看权限")
    return {"role": role, "view_scope": access["view_scope"], "workspace_id": default_workspace_id(conn)}


def require_member_access(conn, project_id: int, user_id: int, *, write: bool = False, admin: bool = False) -> dict:
    ws_id = default_workspace_id(conn)
    if int(project_id) != ws_id:
        raise HTTPException(404, "工作区不存在")
    return require_workspace_access(conn, user_id, write=write, admin=admin)


def require_member(conn, project_id: int, user_id: int, write: bool = False, admin: bool = False) -> str:
    return require_member_access(conn, project_id, user_id, write=write, admin=admin)["role"]


def require_owner_if_own(access: dict, owner_user_id: int, current_user_id: int, *, detail: str = "资源不存在"):
    if access["view_scope"] == "own" and int(owner_user_id) != int(current_user_id):
        raise HTTPException(404, detail)


def require_can_delete(access: dict, owner_user_id: int, current_user_id: int, *, detail: str = "资源不存在"):
    if access["role"] == "admin":
        return
    if int(owner_user_id) == int(current_user_id):
        return
    if access["view_scope"] == "own":
        raise HTTPException(404, detail)
    raise HTTPException(403, "仅本人或管理员可删除该记录")
