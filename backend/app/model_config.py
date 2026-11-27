import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth import current_user, require_member
from app.db import engine, one, rows
from app.deepseek_client import DeepSeekAPIError, DeepSeekClient, RuntimeModelConfig
from app.model_secrets import decrypt_secret, encrypt_secret, mask_api_key, validate_base_url

router = APIRouter(prefix="/api")
User = Annotated[dict, Depends(current_user)]

DEFAULT_PROTOCOL = "anthropic"
DEFAULT_BASE_URL = "https://api.deepseek.com/anthropic"
DEFAULT_MODEL = "deepseek-flash"
ALLOWED_PROVIDER_TYPES = frozenset({"openai", "anthropic", "deepseek", "qwen", "openrouter", "custom"})


class ModelConfigUpdate(BaseModel):
    protocol: Literal["anthropic", "openai"] = DEFAULT_PROTOCOL
    base_url: str = Field(min_length=8, max_length=512)
    model_name: str = Field(min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=512)
    enable_thinking: bool = True
    max_steps: int = Field(default=10, ge=1, le=20)
    timeout_seconds: int = Field(default=180, ge=15, le=600)


class ModelProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider_type: str = Field(default="custom", min_length=1, max_length=48)
    protocol: Literal["anthropic", "openai"] = "openai"
    base_url: str = Field(min_length=8, max_length=512)
    model_name: str = Field(min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=512)
    enable_thinking: bool = True
    max_steps: int = Field(default=10, ge=1, le=20)
    timeout_seconds: int = Field(default=180, ge=15, le=600)
    is_default: bool = False
    enabled: bool = True


class ModelConfigTestRequest(BaseModel):
    profile_id: int | None = Field(default=None, gt=0)
    provider_type: str | None = Field(default=None, max_length=48)
    protocol: Literal["anthropic", "openai"] | None = None
    base_url: str | None = Field(default=None, max_length=512)
    model_name: str | None = Field(default=None, max_length=160)
    api_key: str | None = Field(default=None, max_length=512)
    enable_thinking: bool | None = None
    timeout_seconds: int | None = Field(default=None, ge=15, le=600)


def _normalize_provider_type(raw: str | None) -> str:
    value = (raw or "custom").strip().lower()
    return value if value in ALLOWED_PROVIDER_TYPES else "custom"


def _env_fallback() -> RuntimeModelConfig | None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return None
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/") or DEFAULT_BASE_URL
    model_name = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    protocol = os.environ.get("DEEPSEEK_PROTOCOL", DEFAULT_PROTOCOL).strip().lower()
    if protocol not in ("anthropic", "openai"):
        protocol = "openai" if base_url.endswith("/v1") else "anthropic"
    return RuntimeModelConfig(
        protocol=protocol,
        base_url=base_url,
        model_name=model_name,
        api_key=key,
        enable_thinking=True,
        max_steps=10,
        timeout_seconds=180,
        source="env",
        profile_id=None,
        provider_type="deepseek" if "deepseek" in base_url.lower() else "custom",
        provider_name=f"环境变量 · {model_name}",
    )


def _profile_to_runtime(row, env: RuntimeModelConfig | None) -> RuntimeModelConfig | None:
    api_key = decrypt_secret(row["api_key_ciphertext"]) if row["api_key_ciphertext"] else (env.api_key if env else "")
    if not api_key:
        return None
    return RuntimeModelConfig(
        protocol=row["protocol"],
        base_url=row["base_url"],
        model_name=row["model_name"],
        api_key=api_key,
        enable_thinking=bool(row["enable_thinking"]),
        max_steps=int(row["max_steps"]),
        timeout_seconds=int(row["timeout_seconds"]),
        source="project",
        profile_id=int(row["id"]),
        provider_type=row["provider_type"],
        provider_name=row["name"],
    )


def resolve_runtime_config(conn, project_id: int, *, profile_id: int | None = None) -> RuntimeModelConfig | None:
    env = _env_fallback()
    if profile_id is not None:
        selected = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project AND enabled=TRUE",
            id=profile_id,
            project=project_id,
        )
        if not selected:
            return None
        return _profile_to_runtime(selected, env)

    default_profile = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND enabled=TRUE
           ORDER BY is_default DESC, id DESC LIMIT 1""",
        project=project_id,
    )
    if default_profile:
        return _profile_to_runtime(default_profile, env)

    legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:project", project=project_id)
    if legacy:
        api_key = decrypt_secret(legacy["api_key_ciphertext"]) if legacy["api_key_ciphertext"] else (env.api_key if env else "")
        if not api_key:
            return None
        return RuntimeModelConfig(
            protocol=legacy["protocol"],
            base_url=legacy["base_url"],
            model_name=legacy["model_name"],
            api_key=api_key,
            enable_thinking=bool(legacy["enable_thinking"]),
            max_steps=int(legacy["max_steps"]),
            timeout_seconds=int(legacy["timeout_seconds"]),
            source="project",
            provider_type="deepseek" if "deepseek" in legacy["base_url"].lower() else "custom",
            provider_name=legacy["model_name"],
        )
    return env


def _serialize_profile(row, role: str) -> dict:
    env = _env_fallback()
    is_admin = role == "admin"
    has_key = bool(row["api_key_ciphertext"]) or bool(env and env.api_key)
    item = {
        "id": int(row["id"]),
        "name": row["name"],
        "provider_type": row["provider_type"],
        "protocol": row["protocol"],
        "model_name": row["model_name"],
        "enable_thinking": bool(row["enable_thinking"]),
        "max_steps": int(row["max_steps"]),
        "timeout_seconds": int(row["timeout_seconds"]),
        "is_default": bool(row["is_default"]),
        "enabled": bool(row["enabled"]),
        "configured": has_key,
        "can_edit": is_admin,
        "last_test_status": row["last_test_status"],
        "last_test_message": row["last_test_message"],
        "last_tested_at": row["last_tested_at"].isoformat(timespec="seconds") + "Z" if row["last_tested_at"] else None,
    }
    if is_admin:
        item.update(
            base_url=row["base_url"],
            has_api_key=bool(row["api_key_ciphertext"]),
            api_key_hint=row["api_key_hint"] or (mask_api_key(env.api_key) if env else None),
            using_env_key=not bool(row["api_key_ciphertext"]) and bool(env),
        )
    return item


def _serialize_default_config(conn, project_id: int, role: str) -> dict:
    env = _env_fallback()
    is_admin = role == "admin"
    profile = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND enabled=TRUE
           ORDER BY is_default DESC, id DESC LIMIT 1""",
        project=project_id,
    )
    if profile:
        data = _serialize_profile(profile, role)
        return {**data, "source": "project", "profile_id": data["id"], "provider_name": data["name"]}

    legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:project", project=project_id)
    if legacy:
        has_key = bool(legacy["api_key_ciphertext"]) or bool(env and env.api_key)
        base = {
            "configured": has_key,
            "source": "project",
            "profile_id": None,
            "provider_name": legacy["model_name"],
            "provider_type": "deepseek" if "deepseek" in legacy["base_url"].lower() else "custom",
            "can_edit": is_admin,
            "protocol": legacy["protocol"],
            "model_name": legacy["model_name"],
            "enable_thinking": bool(legacy["enable_thinking"]),
            "max_steps": int(legacy["max_steps"]),
            "timeout_seconds": int(legacy["timeout_seconds"]),
            "last_test_status": legacy["last_test_status"],
            "last_test_message": legacy["last_test_message"],
            "last_tested_at": legacy["last_tested_at"].isoformat(timespec="seconds") + "Z" if legacy["last_tested_at"] else None,
        }
        if is_admin:
            base.update(
                base_url=legacy["base_url"],
                has_api_key=bool(legacy["api_key_ciphertext"]),
                api_key_hint=legacy["api_key_hint"] or (mask_api_key(env.api_key) if env else None),
                using_env_key=not bool(legacy["api_key_ciphertext"]) and bool(env),
            )
        return base

    if env:
        base = {
            "configured": True,
            "source": "env",
            "profile_id": None,
            "provider_name": env.provider_name,
            "provider_type": env.provider_type,
            "can_edit": is_admin,
            "protocol": env.protocol,
            "model_name": env.model_name,
            "enable_thinking": env.enable_thinking,
            "max_steps": env.max_steps,
            "timeout_seconds": env.timeout_seconds,
            "last_test_status": None,
            "last_test_message": None,
            "last_tested_at": None,
        }
        if is_admin:
            base.update(
                base_url=env.base_url,
                has_api_key=False,
                api_key_hint=mask_api_key(env.api_key),
                using_env_key=True,
            )
        return base

    base = {
        "configured": False,
        "source": "none",
        "profile_id": None,
        "provider_name": None,
        "provider_type": "custom",
        "can_edit": is_admin,
        "protocol": DEFAULT_PROTOCOL,
        "model_name": DEFAULT_MODEL,
        "enable_thinking": True,
        "max_steps": 10,
        "timeout_seconds": 180,
        "last_test_status": None,
        "last_test_message": None,
        "last_tested_at": None,
    }
    if is_admin:
        base.update(base_url=DEFAULT_BASE_URL, has_api_key=False, api_key_hint=None, using_env_key=False)
    return base


def _sync_legacy_config(conn, project_id: int, profile_row, user_id: int):
    if not profile_row:
        return
    conn.execute(
        text("""INSERT INTO project_model_config
            (project_id,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
             enable_thinking,max_steps,timeout_seconds,updated_by)
            VALUES (:project,:protocol,:base_url,:model,:cipher,:hint,:thinking,:steps,:timeout,:user)
            ON DUPLICATE KEY UPDATE
             protocol=VALUES(protocol),base_url=VALUES(base_url),model_name=VALUES(model_name),
             api_key_ciphertext=VALUES(api_key_ciphertext),api_key_hint=VALUES(api_key_hint),
             enable_thinking=VALUES(enable_thinking),max_steps=VALUES(max_steps),
             timeout_seconds=VALUES(timeout_seconds),updated_by=VALUES(updated_by)"""),
        {
            "project": project_id,
            "protocol": profile_row["protocol"],
            "base_url": profile_row["base_url"],
            "model": profile_row["model_name"],
            "cipher": profile_row["api_key_ciphertext"],
            "hint": profile_row["api_key_hint"],
            "thinking": bool(profile_row["enable_thinking"]),
            "steps": int(profile_row["max_steps"]),
            "timeout": int(profile_row["timeout_seconds"]),
            "user": user_id,
        },
    )


@router.get("/projects/{project_id}/model-profiles")
def list_model_profiles(project_id: int, user: User):
    with engine.connect() as conn:
        role = require_member(conn, project_id, user["id"])
        items = rows(
            conn,
            """SELECT * FROM project_model_profile
               WHERE project_id=:project
               ORDER BY is_default DESC, id ASC""",
            project=project_id,
        )
    return [_serialize_profile(row, role) for row in items]


@router.post("/projects/{project_id}/model-profiles")
def create_model_profile(project_id: int, data: ModelProfileInput, user: User):
    try:
        base_url = validate_base_url(data.base_url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    name = data.name.strip()
    model_name = data.model_name.strip()
    if not name or not model_name:
        raise HTTPException(422, "配置名称和模型名称均不能为空")
    raw_key = (data.api_key or "").strip()
    if raw_key:
        ciphertext = encrypt_secret(raw_key)
        hint = mask_api_key(raw_key)
    else:
        ciphertext = None
        hint = None
    if not ciphertext and not _env_fallback():
        raise HTTPException(422, "请填写该供应商的 API Key")

    provider_type = _normalize_provider_type(data.provider_type)
    with engine.begin() as conn:
        role = require_member(conn, project_id, user["id"], admin=True)
        existing_count = one(
            conn,
            "SELECT COUNT(*) AS cnt FROM project_model_profile WHERE project_id=:project FOR UPDATE",
            project=project_id,
        )["cnt"]
        make_default = bool(data.is_default) or existing_count == 0
        if make_default:
            conn.execute(text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p"), {"p": project_id})
        try:
            new_id = conn.execute(
                text("""INSERT INTO project_model_profile
                    (project_id,name,provider_type,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
                     enable_thinking,max_steps,timeout_seconds,is_default,enabled,updated_by)
                    VALUES (:project,:name,:ptype,:protocol,:base_url,:model,:cipher,:hint,
                            :thinking,:steps,:timeout,:is_default,:enabled,:user)"""),
                {
                    "project": project_id,
                    "name": name,
                    "ptype": provider_type,
                    "protocol": data.protocol,
                    "base_url": base_url,
                    "model": model_name,
                    "cipher": ciphertext,
                    "hint": hint,
                    "thinking": data.enable_thinking,
                    "steps": data.max_steps,
                    "timeout": data.timeout_seconds,
                    "is_default": make_default,
                    "enabled": data.enabled,
                    "user": user["id"],
                },
            ).lastrowid
        except IntegrityError as error:
            raise HTTPException(409, f"已存在同名模型配置「{name}」，请换一个名称") from error
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=new_id)
        if make_default:
            _sync_legacy_config(conn, project_id, row, user["id"])
    return _serialize_profile(row, role)


@router.put("/projects/{project_id}/model-profiles/{profile_id}")
def update_model_profile(project_id: int, profile_id: int, data: ModelProfileInput, user: User):
    try:
        base_url = validate_base_url(data.base_url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    name = data.name.strip()
    model_name = data.model_name.strip()
    if not name or not model_name:
        raise HTTPException(422, "配置名称和模型名称均不能为空")

    provider_type = _normalize_provider_type(data.provider_type)
    with engine.begin() as conn:
        role = require_member(conn, project_id, user["id"], admin=True)
        existing = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=project_id,
        )
        if not existing:
            raise HTTPException(404, "模型供应商配置不存在")
        raw_key = (data.api_key or "").strip()
        if raw_key:
            ciphertext = encrypt_secret(raw_key)
            hint = mask_api_key(raw_key)
        else:
            ciphertext = existing["api_key_ciphertext"]
            hint = existing["api_key_hint"]
        if not ciphertext and not _env_fallback():
            raise HTTPException(422, "请填写 API Key")

        make_default = bool(data.is_default) or bool(existing["is_default"])
        if make_default:
            conn.execute(text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p AND id<>:id"),
                         {"p": project_id, "id": profile_id})
        try:
            conn.execute(
                text("""UPDATE project_model_profile SET
                    name=:name,provider_type=:ptype,protocol=:protocol,base_url=:base_url,model_name=:model,
                    api_key_ciphertext=:cipher,api_key_hint=:hint,enable_thinking=:thinking,
                    max_steps=:steps,timeout_seconds=:timeout,is_default=:is_default,enabled=:enabled,updated_by=:user
                    WHERE id=:id AND project_id=:project"""),
                {
                    "id": profile_id,
                    "project": project_id,
                    "name": name,
                    "ptype": provider_type,
                    "protocol": data.protocol,
                    "base_url": base_url,
                    "model": model_name,
                    "cipher": ciphertext,
                    "hint": hint,
                    "thinking": data.enable_thinking,
                    "steps": data.max_steps,
                    "timeout": data.timeout_seconds,
                    "is_default": make_default,
                    "enabled": data.enabled,
                    "user": user["id"],
                },
            )
        except IntegrityError as error:
            raise HTTPException(409, f"已存在同名模型配置「{name}」，请换一个名称") from error
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        if make_default:
            _sync_legacy_config(conn, project_id, row, user["id"])
    return _serialize_profile(row, role)


@router.post("/projects/{project_id}/model-profiles/{profile_id}/activate")
def activate_model_profile(project_id: int, profile_id: int, user: User):
    with engine.begin() as conn:
        role = require_member(conn, project_id, user["id"], admin=True)
        target = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=project_id,
        )
        if not target:
            raise HTTPException(404, "模型供应商配置不存在")
        conn.execute(text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p"), {"p": project_id})
        conn.execute(
            text("UPDATE project_model_profile SET is_default=TRUE,enabled=TRUE,updated_by=:u WHERE id=:id"),
            {"u": user["id"], "id": profile_id},
        )
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        _sync_legacy_config(conn, project_id, row, user["id"])
    return _serialize_profile(row, role)


@router.delete("/projects/{project_id}/model-profiles/{profile_id}")
def delete_model_profile(project_id: int, profile_id: int, user: User):
    with engine.begin() as conn:
        require_member(conn, project_id, user["id"], admin=True)
        target = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=project_id,
        )
        if not target:
            raise HTTPException(404, "模型供应商配置不存在")
        was_default = bool(target["is_default"])
        conn.execute(text("DELETE FROM project_model_profile WHERE id=:id"), {"id": profile_id})
        if was_default:
            replacement = one(
                conn,
                "SELECT * FROM project_model_profile WHERE project_id=:p AND enabled=TRUE ORDER BY id DESC LIMIT 1",
                p=project_id,
            )
            if replacement:
                conn.execute(text("UPDATE project_model_profile SET is_default=TRUE WHERE id=:id"), {"id": replacement["id"]})
                _sync_legacy_config(conn, project_id, replacement, user["id"])
    return {"deleted": profile_id}


def _run_probe(project_id: int, data: ModelConfigTestRequest) -> dict:
    with engine.connect() as conn:
        saved = resolve_runtime_config(conn, project_id, profile_id=data.profile_id)
        has_legacy = bool(one(conn, "SELECT project_id FROM project_model_config WHERE project_id=:project", project=project_id))

    protocol = data.protocol or (saved.protocol if saved else DEFAULT_PROTOCOL)
    try:
        base_url = validate_base_url(data.base_url) if data.base_url else (saved.base_url if saved else DEFAULT_BASE_URL)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    model_name = (data.model_name or (saved.model_name if saved else DEFAULT_MODEL)).strip()
    api_key = (data.api_key or "").strip() or (saved.api_key if saved else "")
    if not api_key:
        raise HTTPException(422, "请先填写或保存 API Key")

    runtime = RuntimeModelConfig(
        protocol=protocol,
        base_url=base_url,
        model_name=model_name,
        api_key=api_key,
        enable_thinking=data.enable_thinking if data.enable_thinking is not None else (saved.enable_thinking if saved else True),
        timeout_seconds=min(int(data.timeout_seconds or 45), 60),
        profile_id=data.profile_id or (saved.profile_id if saved else None),
        provider_type=_normalize_provider_type(data.provider_type or (saved.provider_type if saved else "custom")),
    )

    try:
        result = DeepSeekClient(runtime).test_connection()
        status_text, message = "passed", result["message"]
    except (DeepSeekAPIError, ValueError) as error:
        result = {"ok": False, "protocol": protocol, "actual_model": model_name, "message": str(error)}
        status_text, message = "failed", str(error)

    target_profile_id = data.profile_id or (saved.profile_id if saved else None)
    with engine.begin() as conn:
        if target_profile_id:
            conn.execute(
                text("""UPDATE project_model_profile
                    SET last_test_status=:status,last_test_message=:message,last_tested_at=UTC_TIMESTAMP(6)
                    WHERE id=:id AND project_id=:project"""),
                {"status": status_text, "message": message[:1000], "id": target_profile_id, "project": project_id},
            )
        if has_legacy and (not data.profile_id or (saved and saved.profile_id == data.profile_id)):
            conn.execute(
                text("""UPDATE project_model_config
                    SET last_test_status=:status,last_test_message=:message,last_tested_at=UTC_TIMESTAMP(6)
                    WHERE project_id=:project"""),
                {"status": status_text, "message": message[:1000], "project": project_id},
            )
    return result


@router.post("/projects/{project_id}/model-profiles/test")
def test_model_profile(project_id: int, data: ModelConfigTestRequest, user: User):
    with engine.connect() as conn:
        require_member(conn, project_id, user["id"], admin=True)
    return _run_probe(project_id, data)


# Backward-compatible default-config endpoints
@router.get("/projects/{project_id}/model-config")
def get_model_config(project_id: int, user: User):
    with engine.connect() as conn:
        role = require_member(conn, project_id, user["id"])
        return _serialize_default_config(conn, project_id, role)


@router.put("/projects/{project_id}/model-config")
def update_model_config(project_id: int, data: ModelConfigUpdate, user: User):
    try:
        base_url = validate_base_url(data.base_url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    model_name = data.model_name.strip()
    if not model_name:
        raise HTTPException(422, "模型名称不能为空")

    with engine.begin() as conn:
        role = require_member(conn, project_id, user["id"], admin=True)
        existing_profile = one(
            conn,
            "SELECT * FROM project_model_profile WHERE project_id=:p ORDER BY is_default DESC, id ASC LIMIT 1 FOR UPDATE",
            p=project_id,
        )
        existing_legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:p FOR UPDATE", p=project_id)
        raw_key = (data.api_key or "").strip()
        if raw_key:
            ciphertext = encrypt_secret(raw_key)
            hint = mask_api_key(raw_key)
        elif existing_profile and existing_profile["api_key_ciphertext"]:
            ciphertext = existing_profile["api_key_ciphertext"]
            hint = existing_profile["api_key_hint"]
        elif existing_legacy and existing_legacy["api_key_ciphertext"]:
            ciphertext = existing_legacy["api_key_ciphertext"]
            hint = existing_legacy["api_key_hint"]
        else:
            ciphertext = None
            hint = None
        if not ciphertext and not _env_fallback():
            raise HTTPException(422, "请填写模型 API Key")

        ptype = "deepseek" if "deepseek" in base_url.lower() else ("anthropic" if data.protocol == "anthropic" else "openai")
        if existing_profile:
            conn.execute(
                text("""UPDATE project_model_profile SET
                    provider_type=:ptype,protocol=:protocol,base_url=:base_url,model_name=:model,
                    api_key_ciphertext=:cipher,api_key_hint=:hint,enable_thinking=:thinking,
                    max_steps=:steps,timeout_seconds=:timeout,is_default=TRUE,enabled=TRUE,updated_by=:user
                    WHERE id=:id"""),
                {
                    "id": existing_profile["id"],
                    "ptype": ptype,
                    "protocol": data.protocol,
                    "base_url": base_url,
                    "model": model_name,
                    "cipher": ciphertext,
                    "hint": hint,
                    "thinking": data.enable_thinking,
                    "steps": data.max_steps,
                    "timeout": data.timeout_seconds,
                    "user": user["id"],
                },
            )
            profile_row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=existing_profile["id"])
        else:
            pid = conn.execute(
                text("""INSERT INTO project_model_profile
                    (project_id,name,provider_type,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
                     enable_thinking,max_steps,timeout_seconds,is_default,enabled,updated_by)
                    VALUES (:project,:name,:ptype,:protocol,:base_url,:model,:cipher,:hint,
                            :thinking,:steps,:timeout,TRUE,TRUE,:user)"""),
                {
                    "project": project_id,
                    "name": f"默认 · {model_name}"[:120],
                    "ptype": ptype,
                    "protocol": data.protocol,
                    "base_url": base_url,
                    "model": model_name,
                    "cipher": ciphertext,
                    "hint": hint,
                    "thinking": data.enable_thinking,
                    "steps": data.max_steps,
                    "timeout": data.timeout_seconds,
                    "user": user["id"],
                },
            ).lastrowid
            profile_row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=pid)
        _sync_legacy_config(conn, project_id, profile_row, user["id"])
        return _serialize_default_config(conn, project_id, role)


@router.post("/projects/{project_id}/model-config/test")
def test_model_config(project_id: int, data: ModelConfigTestRequest, user: User):
    with engine.connect() as conn:
        require_member(conn, project_id, user["id"], admin=True)
    return _run_probe(project_id, data)
