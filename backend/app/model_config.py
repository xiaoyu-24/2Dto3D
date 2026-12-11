import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth import current_user, default_workspace_id, require_member_access, require_workspace_access
from app.db import engine, one, rows
from app.deepseek_client import (
    VALID_WEB_SEARCH_MODES,
    DeepSeekAPIError,
    DeepSeekClient,
    RuntimeModelConfig,
    normalize_web_search_mode,
)
from app.model_family import assert_cross_family, check_cross_family, detect_model_family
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
    is_default_reviewer: bool = False
    enabled: bool = True
    web_search_mode: str | None = Field(default=None, max_length=32)


class ModelConfigTestRequest(BaseModel):
    profile_id: int | None = Field(default=None, gt=0)
    provider_type: str | None = Field(default=None, max_length=48)
    protocol: Literal["anthropic", "openai"] | None = None
    base_url: str | None = Field(default=None, max_length=512)
    model_name: str | None = Field(default=None, max_length=160)
    api_key: str | None = Field(default=None, max_length=512)
    enable_thinking: bool | None = None
    timeout_seconds: int | None = Field(default=None, ge=15, le=600)
    probe_web_search: bool = False
    web_search_mode: str | None = Field(default=None, max_length=32)


def _validate_web_search_mode_input(raw: str | None) -> str:
    if raw is None or not str(raw).strip():
        return "none"
    val = str(raw).strip().lower()
    if val not in VALID_WEB_SEARCH_MODES:
        raise HTTPException(422, f"不支持的联网搜索模式：{val}，允许值为 {', '.join(sorted(VALID_WEB_SEARCH_MODES))}")
    return val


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
        web_search_mode=normalize_web_search_mode(row.get("web_search_mode")),
    )


def resolve_runtime_config(
    conn, project_id: int | None = None, *, profile_id: int | None = None
) -> RuntimeModelConfig | None:
    ws_id = default_workspace_id(conn) if project_id is None else int(project_id)
    env = _env_fallback()
    if profile_id is not None:
        selected = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project AND enabled=TRUE",
            id=profile_id,
            project=ws_id,
        )
        if not selected:
            return None
        return _profile_to_runtime(selected, env)

    default_profile = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND enabled=TRUE
           ORDER BY is_default DESC, id DESC LIMIT 1""",
        project=ws_id,
    )
    if default_profile:
        return _profile_to_runtime(default_profile, env)

    legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:project", project=ws_id)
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


def resolve_reviewer_config(
    conn, project_id: int | None = None, *, reviewer_profile_id: int | None = None
) -> RuntimeModelConfig | None:
    """Resolve explicit or default reviewer config without falling back to DEEPSEEK_API_KEY."""
    ws_id = default_workspace_id(conn) if project_id is None else int(project_id)
    if reviewer_profile_id is not None:
        selected = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project AND enabled=TRUE",
            id=reviewer_profile_id,
            project=ws_id,
        )
    else:
        selected = one(
            conn,
            """SELECT * FROM project_model_profile
               WHERE project_id=:project AND is_default_reviewer=TRUE AND enabled=TRUE
               ORDER BY id DESC LIMIT 1""",
            project=ws_id,
        )
    if not selected:
        return None
    return _profile_to_runtime(selected, None)


def resolve_and_validate_reviewer_selection(
    conn,
    project_id: int,
    *,
    modeling_profile_id: int | None,
    reviewer_profile_id: int | None = None,
    disable_reviewer: bool = False,
) -> RuntimeModelConfig | None:
    """Validate optional per-run modeling + reviewer pair (cross-family HTTP 422 guard)."""
    ws_id = int(project_id)
    if modeling_profile_id is not None:
        m_row = one(
            conn,
            "SELECT id,name FROM project_model_profile WHERE id=:id AND project_id=:project AND enabled=TRUE",
            id=modeling_profile_id,
            project=ws_id,
        )
        if not m_row:
            raise HTTPException(422, "所选模型供应商不存在或未启用")
        modeling_cfg = resolve_runtime_config(conn, ws_id, profile_id=modeling_profile_id)
    else:
        modeling_cfg = resolve_runtime_config(conn, ws_id, profile_id=None)

    if disable_reviewer:
        return None

    if reviewer_profile_id is not None:
        rev_row = one(
            conn,
            "SELECT id FROM project_model_profile WHERE id=:id AND project_id=:project AND enabled=TRUE",
            id=reviewer_profile_id,
            project=ws_id,
        )
        if not rev_row:
            raise HTTPException(422, "所选评审模型供应商不存在或未启用")
        reviewer_cfg = resolve_reviewer_config(conn, ws_id, reviewer_profile_id=reviewer_profile_id)
        if not reviewer_cfg:
            raise HTTPException(422, "所选评审模型供应商尚未配置 API Key，无法作为评审模型")
        if not modeling_cfg:
            raise HTTPException(422, "当前尚未配置可用的建模模型，无法校验评审模型是否不同源")
        try:
            assert_cross_family(
                modeling_cfg.model_name,
                reviewer_cfg.model_name,
                modeling_provider=modeling_cfg.provider_type,
                reviewer_provider=reviewer_cfg.provider_type,
                modeling_base_url=modeling_cfg.base_url,
                reviewer_base_url=reviewer_cfg.base_url,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return reviewer_cfg

    rev_row = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND is_default_reviewer=TRUE AND enabled=TRUE
           ORDER BY id DESC LIMIT 1""",
        project=ws_id,
    )
    if not rev_row:
        return None
    reviewer_cfg = _profile_to_runtime(rev_row, None)
    if not reviewer_cfg:
        raise HTTPException(422, "全局默认评审模型尚未配置 API Key，请补充密钥、改选其他评审模型或选择不指定评审模型")
    if not modeling_cfg:
        raise HTTPException(422, "当前尚未配置可用的默认建模模型，无法与默认评审模型校验不同源；请先配置建模模型或取消默认评审")
    ok, reason = check_cross_family(
        modeling_cfg.model_name,
        reviewer_cfg.model_name,
        modeling_provider=modeling_cfg.provider_type,
        reviewer_provider=reviewer_cfg.provider_type,
        modeling_base_url=modeling_cfg.base_url,
        reviewer_base_url=reviewer_cfg.base_url,
    )
    if not ok:
        raise HTTPException(422, f"当前建模模型与默认评审模型同源，请改选不同源的评审模型或选择不指定评审模型（{reason}）")
    return reviewer_cfg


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
        "model_family": detect_model_family(row["model_name"], row["provider_type"], row["base_url"]),
        "enable_thinking": bool(row["enable_thinking"]),
        "max_steps": int(row["max_steps"]),
        "timeout_seconds": int(row["timeout_seconds"]),
        "is_default": bool(row["is_default"]),
        "is_default_reviewer": bool(row["is_default_reviewer"]),
        "enabled": bool(row["enabled"]),
        "configured": has_key,
        "can_edit": is_admin,
        "last_test_status": row["last_test_status"],
        "last_test_message": row["last_test_message"],
        "last_tested_at": row["last_tested_at"].isoformat(timespec="seconds") + "Z" if row["last_tested_at"] else None,
    }
    if is_admin:
        probed_at = row.get("web_search_probed_at")
        item.update(
            base_url=row["base_url"],
            has_api_key=bool(row["api_key_ciphertext"]),
            api_key_hint=row["api_key_hint"] or (mask_api_key(env.api_key) if env else None),
            using_env_key=not bool(row["api_key_ciphertext"]) and bool(env),
            web_search_mode=normalize_web_search_mode(row.get("web_search_mode")),
            web_search_probed_at=probed_at.isoformat(timespec="seconds") + "Z" if probed_at else None,
        )
    return item


def _build_default_reviewer_summary(
    conn,
    ws_id: int,
    *,
    modeling_configured: bool,
    modeling_model: str | None,
    modeling_provider: str | None,
    modeling_base_url: str | None,
) -> dict | None:
    rev_row = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND is_default_reviewer=TRUE AND enabled=TRUE
           ORDER BY id DESC LIMIT 1""",
        project=ws_id,
    )
    if not rev_row:
        return None
    r_family = detect_model_family(rev_row["model_name"], rev_row["provider_type"], rev_row["base_url"])
    if not rev_row["api_key_ciphertext"]:
        cross_ok = False
        cross_msg = "默认评审模型尚未配置独立 API Key，请在编辑页补充后启用"
    elif not modeling_configured:
        cross_ok = False
        cross_msg = "系统尚未配置可用的默认建模供应商"
    else:
        cross_ok, cross_msg = check_cross_family(
            modeling_model,
            rev_row["model_name"],
            modeling_provider=modeling_provider,
            reviewer_provider=rev_row["provider_type"],
            modeling_base_url=modeling_base_url,
            reviewer_base_url=rev_row["base_url"],
        )
    return {
        "profile_id": int(rev_row["id"]),
        "provider_name": rev_row["name"],
        "provider_type": rev_row["provider_type"],
        "protocol": rev_row["protocol"],
        "model_name": rev_row["model_name"],
        "model_family": r_family,
        "cross_family_ok": cross_ok,
        "cross_family_message": cross_msg,
    }


def _serialize_default_config(conn, ws_id: int, role: str) -> dict:
    env = _env_fallback()
    is_admin = role == "admin"
    profile = one(
        conn,
        """SELECT * FROM project_model_profile
           WHERE project_id=:project AND enabled=TRUE
           ORDER BY is_default DESC, id DESC LIMIT 1""",
        project=ws_id,
    )
    if profile:
        data = _serialize_profile(profile, role)
        data["default_reviewer"] = _build_default_reviewer_summary(
            conn,
            ws_id,
            modeling_configured=bool(data["configured"]),
            modeling_model=profile["model_name"],
            modeling_provider=profile["provider_type"],
            modeling_base_url=profile["base_url"],
        )
        return {**data, "source": "global", "profile_id": data["id"], "provider_name": data["name"]}

    legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:project", project=ws_id)
    if legacy:
        has_key = bool(legacy["api_key_ciphertext"]) or bool(env and env.api_key)
        ptype = "deepseek" if "deepseek" in legacy["base_url"].lower() else "custom"
        base = {
            "configured": has_key,
            "source": "global",
            "profile_id": None,
            "provider_name": legacy["model_name"],
            "provider_type": ptype,
            "can_edit": is_admin,
            "protocol": legacy["protocol"],
            "model_name": legacy["model_name"],
            "model_family": detect_model_family(legacy["model_name"], ptype, legacy["base_url"]),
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
        base["default_reviewer"] = _build_default_reviewer_summary(
            conn,
            ws_id,
            modeling_configured=has_key,
            modeling_model=legacy["model_name"],
            modeling_provider=ptype,
            modeling_base_url=legacy["base_url"],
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
            "model_family": detect_model_family(env.model_name, env.provider_type, env.base_url),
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
        base["default_reviewer"] = _build_default_reviewer_summary(
            conn,
            ws_id,
            modeling_configured=True,
            modeling_model=env.model_name,
            modeling_provider=env.provider_type,
            modeling_base_url=env.base_url,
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
        "model_family": "unknown",
        "enable_thinking": True,
        "max_steps": 10,
        "timeout_seconds": 180,
        "last_test_status": None,
        "last_test_message": None,
        "last_tested_at": None,
    }
    if is_admin:
        base.update(base_url=DEFAULT_BASE_URL, has_api_key=False, api_key_hint=None, using_env_key=False)
    base["default_reviewer"] = _build_default_reviewer_summary(
        conn,
        ws_id,
        modeling_configured=False,
        modeling_model=None,
        modeling_provider=None,
        modeling_base_url=None,
    )
    return base


def _sync_legacy_config(conn, ws_id: int, profile_row, user_id: int):
    if not profile_row:
        return
    conn.execute(
        text(
            """INSERT INTO project_model_config
               (project_id,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
                enable_thinking,max_steps,timeout_seconds,updated_by)
               VALUES (:project,:protocol,:base_url,:model,:cipher,:hint,:thinking,:steps,:timeout,:user)
               ON DUPLICATE KEY UPDATE
                protocol=VALUES(protocol),base_url=VALUES(base_url),model_name=VALUES(model_name),
                api_key_ciphertext=VALUES(api_key_ciphertext),api_key_hint=VALUES(api_key_hint),
                enable_thinking=VALUES(enable_thinking),max_steps=VALUES(max_steps),
                timeout_seconds=VALUES(timeout_seconds),updated_by=VALUES(updated_by)"""
        ),
        {
            "project": ws_id,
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


def _resolve_access(conn, user_id: int, project_id: int | None, *, admin: bool = False) -> tuple[int, str]:
    if project_id is None:
        acc = require_workspace_access(conn, user_id, admin=admin)
        return acc["workspace_id"], acc["role"]
    acc = require_member_access(conn, project_id, user_id, admin=admin)
    return int(project_id), acc["role"]


def _list_profiles(user_id: int, project_id: int | None = None) -> list[dict]:
    with engine.connect() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id)
        items = rows(
            conn,
            "SELECT * FROM project_model_profile WHERE project_id=:project ORDER BY is_default DESC, id ASC",
            project=ws_id,
        )
    return [_serialize_profile(row, role) for row in items]


def _create_profile(data: ModelProfileInput, user_id: int, project_id: int | None = None) -> dict:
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
    web_search_mode = _validate_web_search_mode_input(data.web_search_mode)
    with engine.begin() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        existing_count = one(
            conn,
            "SELECT COUNT(*) AS cnt FROM project_model_profile WHERE project_id=:project FOR UPDATE",
            project=ws_id,
        )["cnt"]
        make_default = bool(data.is_default) or existing_count == 0
        make_reviewer = bool(data.is_default_reviewer) and bool(data.enabled)
        if make_reviewer and not ciphertext:
            raise HTTPException(422, "该供应商尚未配置独立 API Key，无法设为默认评审模型")
        if make_default:
            conn.execute(text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p"), {"p": ws_id})
        if make_reviewer:
            conn.execute(text("UPDATE project_model_profile SET is_default_reviewer=FALSE WHERE project_id=:p"), {"p": ws_id})
        try:
            new_id = conn.execute(
                text(
                    """INSERT INTO project_model_profile
                       (project_id,name,provider_type,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
                        enable_thinking,max_steps,timeout_seconds,is_default,is_default_reviewer,enabled,
                        web_search_mode,updated_by)
                       VALUES (:project,:name,:ptype,:protocol,:base_url,:model,:cipher,:hint,
                               :thinking,:steps,:timeout,:is_default,:is_default_reviewer,:enabled,
                               :wsmode,:user)"""
                ),
                {
                    "project": ws_id,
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
                    "is_default_reviewer": make_reviewer,
                    "enabled": data.enabled,
                    "wsmode": web_search_mode,
                    "user": user_id,
                },
            ).lastrowid
        except IntegrityError as error:
            raise HTTPException(409, f"已存在同名模型配置「{name}」，请换一个名称") from error
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=new_id)
        if make_default:
            _sync_legacy_config(conn, ws_id, row, user_id)
    return _serialize_profile(row, role)


def _update_profile(profile_id: int, data: ModelProfileInput, user_id: int, project_id: int | None = None) -> dict:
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
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        existing = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=ws_id,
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
        if "is_default_reviewer" in data.model_fields_set:
            make_reviewer = bool(data.is_default_reviewer) and bool(data.enabled)
        else:
            make_reviewer = bool(existing["is_default_reviewer"]) and bool(data.enabled)
        if make_reviewer and not ciphertext:
            raise HTTPException(422, "该供应商尚未配置独立 API Key，无法设为默认评审模型")
        if make_default:
            conn.execute(
                text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p AND id<>:id"),
                {"p": ws_id, "id": profile_id},
            )
        if make_reviewer:
            conn.execute(
                text("UPDATE project_model_profile SET is_default_reviewer=FALSE WHERE project_id=:p AND id<>:id"),
                {"p": ws_id, "id": profile_id},
            )
        if "web_search_mode" in data.model_fields_set and data.web_search_mode is not None:
            next_ws_mode = _validate_web_search_mode_input(data.web_search_mode)
        else:
            next_ws_mode = normalize_web_search_mode(existing.get("web_search_mode"))
        try:
            conn.execute(
                text(
                    """UPDATE project_model_profile SET
                       name=:name,provider_type=:ptype,protocol=:protocol,base_url=:base_url,model_name=:model,
                       api_key_ciphertext=:cipher,api_key_hint=:hint,enable_thinking=:thinking,
                       max_steps=:steps,timeout_seconds=:timeout,is_default=:is_default,
                       is_default_reviewer=:is_default_reviewer,enabled=:enabled,
                       web_search_mode=:wsmode,updated_by=:user
                       WHERE id=:id AND project_id=:project"""
                ),
                {
                    "id": profile_id,
                    "project": ws_id,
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
                    "is_default_reviewer": make_reviewer,
                    "enabled": data.enabled,
                    "wsmode": next_ws_mode,
                    "user": user_id,
                },
            )
        except IntegrityError as error:
            raise HTTPException(409, f"已存在同名模型配置「{name}」，请换一个名称") from error
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        if make_default:
            _sync_legacy_config(conn, ws_id, row, user_id)
    return _serialize_profile(row, role)


def _activate_profile(profile_id: int, user_id: int, project_id: int | None = None) -> dict:
    with engine.begin() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        target = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=ws_id,
        )
        if not target:
            raise HTTPException(404, "模型供应商配置不存在")
        conn.execute(text("UPDATE project_model_profile SET is_default=FALSE WHERE project_id=:p"), {"p": ws_id})
        conn.execute(
            text("UPDATE project_model_profile SET is_default=TRUE,enabled=TRUE,updated_by=:u WHERE id=:id"),
            {"u": user_id, "id": profile_id},
        )
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
        _sync_legacy_config(conn, ws_id, row, user_id)
    return _serialize_profile(row, role)


def _activate_reviewer(profile_id: int, user_id: int, project_id: int | None = None) -> dict:
    with engine.begin() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        target = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=ws_id,
        )
        if not target:
            raise HTTPException(404, "模型供应商配置不存在")
        if not target["api_key_ciphertext"]:
            raise HTTPException(422, "该供应商尚未配置独立 API Key，无法设为默认评审模型")
        conn.execute(text("UPDATE project_model_profile SET is_default_reviewer=FALSE WHERE project_id=:p"), {"p": ws_id})
        conn.execute(
            text("UPDATE project_model_profile SET is_default_reviewer=TRUE,enabled=TRUE,updated_by=:u WHERE id=:id"),
            {"u": user_id, "id": profile_id},
        )
        row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
    return _serialize_profile(row, role)


def _clear_default_reviewer(user_id: int, project_id: int | None = None) -> dict:
    with engine.begin() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        conn.execute(text("UPDATE project_model_profile SET is_default_reviewer=FALSE WHERE project_id=:p"), {"p": ws_id})
        return _serialize_default_config(conn, ws_id, role)


def _delete_profile(profile_id: int, user_id: int, project_id: int | None = None) -> dict:
    with engine.begin() as conn:
        ws_id, _ = _resolve_access(conn, user_id, project_id, admin=True)
        target = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project FOR UPDATE",
            id=profile_id,
            project=ws_id,
        )
        if not target:
            raise HTTPException(404, "模型供应商配置不存在")
        was_default = bool(target["is_default"])
        conn.execute(
            text("UPDATE platform_setting SET research_profile_id=NULL WHERE id=1 AND research_profile_id=:id"),
            {"id": profile_id},
        )
        conn.execute(text("DELETE FROM project_model_profile WHERE id=:id"), {"id": profile_id})
        if was_default:
            replacement = one(
                conn,
                "SELECT * FROM project_model_profile WHERE project_id=:p AND enabled=TRUE ORDER BY id DESC LIMIT 1",
                p=ws_id,
            )
            if replacement:
                conn.execute(text("UPDATE project_model_profile SET is_default=TRUE WHERE id=:id"), {"id": replacement["id"]})
                _sync_legacy_config(conn, ws_id, replacement, user_id)
    return {"deleted": profile_id}


def _run_probe(ws_id: int, data: ModelConfigTestRequest) -> dict:
    with engine.connect() as conn:
        saved = resolve_runtime_config(conn, ws_id, profile_id=data.profile_id)
        has_legacy = bool(one(conn, "SELECT project_id FROM project_model_config WHERE project_id=:project", project=ws_id))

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
        web_search_mode=normalize_web_search_mode(
            data.web_search_mode if data.web_search_mode is not None else (saved.web_search_mode if saved else "none")
        ),
    )

    client = DeepSeekClient(runtime)
    try:
        result = client.test_connection()
        status_text, message = "passed", result["message"]
    except (DeepSeekAPIError, ValueError) as error:
        result = {"ok": False, "protocol": protocol, "actual_model": model_name, "message": str(error)}
        status_text, message = "failed", str(error)

    ws_probe: dict | None = None
    if data.probe_web_search and result.get("ok"):
        ws_probe = client.probe_web_search(timeout_seconds=min(int(data.timeout_seconds or 30), 45))
        result["web_search_probe"] = ws_probe
        result["web_search_mode"] = ws_probe["web_search_mode"]

    target_profile_id = data.profile_id or (saved.profile_id if saved else None)
    with engine.begin() as conn:
        if target_profile_id:
            if ws_probe is not None:
                conn.execute(
                    text(
                        """UPDATE project_model_profile
                           SET last_test_status=:status,last_test_message=:message,last_tested_at=UTC_TIMESTAMP(6),
                               web_search_mode=:wsmode,web_search_probed_at=UTC_TIMESTAMP(6)
                           WHERE id=:id AND project_id=:project"""
                    ),
                    {
                        "status": status_text,
                        "message": message[:1000],
                        "wsmode": ws_probe["web_search_mode"],
                        "id": target_profile_id,
                        "project": ws_id,
                    },
                )
            else:
                conn.execute(
                    text(
                        """UPDATE project_model_profile
                           SET last_test_status=:status,last_test_message=:message,last_tested_at=UTC_TIMESTAMP(6)
                           WHERE id=:id AND project_id=:project"""
                    ),
                    {"status": status_text, "message": message[:1000], "id": target_profile_id, "project": ws_id},
                )
        if has_legacy and (not data.profile_id or (saved and saved.profile_id == data.profile_id)):
            conn.execute(
                text(
                    """UPDATE project_model_config
                       SET last_test_status=:status,last_test_message=:message,last_tested_at=UTC_TIMESTAMP(6)
                       WHERE project_id=:project"""
                ),
                {"status": status_text, "message": message[:1000], "project": ws_id},
            )
    return result


def _probe_profile_web_search(profile_id: int, user_id: int, project_id: int | None = None) -> dict:
    with engine.connect() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        row = one(
            conn,
            "SELECT * FROM project_model_profile WHERE id=:id AND project_id=:project",
            id=profile_id,
            project=ws_id,
        )
        if not row:
            raise HTTPException(404, "模型供应商配置不存在")
        runtime = _profile_to_runtime(row, _env_fallback())
        if not runtime:
            raise HTTPException(422, "该模型供应商尚未配置 API Key，无法探测联网能力")
        setting = one(conn, "SELECT research_allowed_domains_json FROM platform_setting WHERE id=1")
    allowed_domains = None
    if setting and setting.get("research_allowed_domains_json"):
        raw_d = setting["research_allowed_domains_json"]
        try:
            parsed_d = raw_d if isinstance(raw_d, list) else __import__("json").loads(raw_d)
            if isinstance(parsed_d, list) and parsed_d:
                allowed_domains = [str(d) for d in parsed_d[:5]]
        except Exception:
            pass
    probe = DeepSeekClient(runtime).probe_web_search(allowed_domains=allowed_domains, timeout_seconds=35)
    with engine.begin() as conn:
        conn.execute(
            text(
                """UPDATE project_model_profile
                   SET web_search_mode=:wsmode, web_search_probed_at=UTC_TIMESTAMP(6), updated_by=:u
                   WHERE id=:id AND project_id=:project"""
            ),
            {"wsmode": probe["web_search_mode"], "u": user_id, "id": profile_id, "project": ws_id},
        )
        updated = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=profile_id)
    return {
        "ok": bool(probe.get("supported")),
        "supported": bool(probe.get("supported")),
        "web_search_mode": probe["web_search_mode"],
        "sources_count": int(probe.get("sources_count") or 0),
        "message": probe["message"],
        "profile": _serialize_profile(updated, role),
    }


def _test_profile(data: ModelConfigTestRequest, user_id: int, project_id: int | None = None) -> dict:
    with engine.connect() as conn:
        ws_id, _ = _resolve_access(conn, user_id, project_id, admin=True)
    return _run_probe(ws_id, data)


def _get_default_config(user_id: int, project_id: int | None = None) -> dict:
    with engine.connect() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id)
        return _serialize_default_config(conn, ws_id, role)


def _update_default_config(data: ModelConfigUpdate, user_id: int, project_id: int | None = None) -> dict:
    try:
        base_url = validate_base_url(data.base_url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    model_name = data.model_name.strip()
    if not model_name:
        raise HTTPException(422, "模型名称不能为空")

    with engine.begin() as conn:
        ws_id, role = _resolve_access(conn, user_id, project_id, admin=True)
        existing_profile = one(
            conn,
            "SELECT * FROM project_model_profile WHERE project_id=:p ORDER BY is_default DESC, id ASC LIMIT 1 FOR UPDATE",
            p=ws_id,
        )
        existing_legacy = one(conn, "SELECT * FROM project_model_config WHERE project_id=:p FOR UPDATE", p=ws_id)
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
                text(
                    """UPDATE project_model_profile SET
                       provider_type=:ptype,protocol=:protocol,base_url=:base_url,model_name=:model,
                       api_key_ciphertext=:cipher,api_key_hint=:hint,enable_thinking=:thinking,
                       max_steps=:steps,timeout_seconds=:timeout,is_default=TRUE,enabled=TRUE,updated_by=:user
                       WHERE id=:id"""
                ),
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
                    "user": user_id,
                },
            )
            profile_row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=existing_profile["id"])
        else:
            pid = conn.execute(
                text(
                    """INSERT INTO project_model_profile
                       (project_id,name,provider_type,protocol,base_url,model_name,api_key_ciphertext,api_key_hint,
                        enable_thinking,max_steps,timeout_seconds,is_default,enabled,updated_by)
                       VALUES (:project,:name,:ptype,:protocol,:base_url,:model,:cipher,:hint,
                               :thinking,:steps,:timeout,TRUE,TRUE,:user)"""
                ),
                {
                    "project": ws_id,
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
                    "user": user_id,
                },
            ).lastrowid
            profile_row = one(conn, "SELECT * FROM project_model_profile WHERE id=:id", id=pid)
        _sync_legacy_config(conn, ws_id, profile_row, user_id)
        return _serialize_default_config(conn, ws_id, role)


# Global workspace endpoints
@router.get("/model-profiles")
def list_global_model_profiles(user: User):
    return _list_profiles(user["id"])


@router.post("/model-profiles")
def create_global_model_profile(data: ModelProfileInput, user: User):
    return _create_profile(data, user["id"])


@router.put("/model-profiles/{profile_id}")
def update_global_model_profile(profile_id: int, data: ModelProfileInput, user: User):
    return _update_profile(profile_id, data, user["id"])


@router.post("/model-profiles/{profile_id}/activate")
def activate_global_model_profile(profile_id: int, user: User):
    return _activate_profile(profile_id, user["id"])


@router.post("/model-profiles/{profile_id}/activate-reviewer")
def activate_global_reviewer_profile(profile_id: int, user: User):
    return _activate_reviewer(profile_id, user["id"])


@router.delete("/model-profiles/default-reviewer")
def clear_global_default_reviewer(user: User):
    return _clear_default_reviewer(user["id"])


@router.delete("/model-profiles/{profile_id}")
def delete_global_model_profile(profile_id: int, user: User):
    return _delete_profile(profile_id, user["id"])


@router.post("/model-profiles/test")
def test_global_model_profile(data: ModelConfigTestRequest, user: User):
    return _test_profile(data, user["id"])


@router.post("/model-profiles/{profile_id}/probe-web-search")
def probe_global_model_profile_web_search(profile_id: int, user: User):
    return _probe_profile_web_search(profile_id, user["id"])


@router.get("/model-config")
def get_global_model_config(user: User):
    return _get_default_config(user["id"])


@router.put("/model-config")
def update_global_model_config(data: ModelConfigUpdate, user: User):
    return _update_default_config(data, user["id"])


@router.post("/model-config/test")
def test_global_model_config(data: ModelConfigTestRequest, user: User):
    return _test_profile(data, user["id"])


# Legacy project-scoped compatibility wrappers (only default workspace ID allowed)
@router.get("/projects/{project_id}/model-profiles")
def list_model_profiles(project_id: int, user: User):
    return _list_profiles(user["id"], project_id=project_id)


@router.post("/projects/{project_id}/model-profiles")
def create_model_profile(project_id: int, data: ModelProfileInput, user: User):
    return _create_profile(data, user["id"], project_id=project_id)


@router.put("/projects/{project_id}/model-profiles/{profile_id}")
def update_model_profile(project_id: int, profile_id: int, data: ModelProfileInput, user: User):
    return _update_profile(profile_id, data, user["id"], project_id=project_id)


@router.post("/projects/{project_id}/model-profiles/{profile_id}/activate")
def activate_model_profile(project_id: int, profile_id: int, user: User):
    return _activate_profile(profile_id, user["id"], project_id=project_id)


@router.delete("/projects/{project_id}/model-profiles/{profile_id}")
def delete_model_profile(project_id: int, profile_id: int, user: User):
    return _delete_profile(profile_id, user["id"], project_id=project_id)


@router.post("/projects/{project_id}/model-profiles/test")
def test_model_profile(project_id: int, data: ModelConfigTestRequest, user: User):
    return _test_profile(data, user["id"], project_id=project_id)


@router.get("/projects/{project_id}/model-config")
def get_model_config(project_id: int, user: User):
    return _get_default_config(user["id"], project_id=project_id)


@router.put("/projects/{project_id}/model-config")
def update_model_config(project_id: int, data: ModelConfigUpdate, user: User):
    return _update_default_config(data, user["id"], project_id=project_id)


@router.post("/projects/{project_id}/model-config/test")
def test_model_config(project_id: int, data: ModelConfigTestRequest, user: User):
    return _test_profile(data, user["id"], project_id=project_id)
