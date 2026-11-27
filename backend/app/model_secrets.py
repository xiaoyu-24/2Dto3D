import base64
import hashlib
import os
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    seed = os.environ.get("MODEL_SECRET_KEY") or os.environ.get("DB_PASSWORD") or "dev-local-drawing-key"
    digest = hashlib.sha256(f"drawing-model-config-v1:{seed}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> bytes:
    value = plaintext.strip()
    if not value:
        raise ValueError("API Key 不能为空")
    return _fernet().encrypt(value.encode("utf-8"))


def decrypt_secret(ciphertext: bytes | None) -> str:
    if not ciphertext:
        raise ValueError("未配置 API Key")
    try:
        return _fernet().decrypt(bytes(ciphertext)).decode("utf-8")
    except InvalidToken as error:
        raise ValueError("已保存的 API Key 无法解密，请管理员重新配置") from error


def mask_api_key(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    value = plaintext.strip()
    if not value:
        return None
    if len(value) < 8:
        return "****"
    return f"{value[:3]}****{value[-4:]}"


def validate_base_url(raw: str) -> str:
    value = (raw or "").strip().rstrip("/")
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("接口地址（Base URL）不能为空且不能包含空格")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("接口地址必须以 http:// 或 https:// 开头并包含有效主机名")
    return value
