import io
from pathlib import Path
from PIL import Image
import pytest
from fastapi import HTTPException


def _png_bytes(w: int = 120, h: int = 80) -> bytes:
    img = Image.new("RGB", (w, h), color=(220, 230, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_bytes(w: int = 120, h: int = 80) -> bytes:
    img = Image.new("RGB", (w, h), color=(200, 210, 220))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _webp_bytes(w: int = 120, h: int = 80) -> bytes:
    img = Image.new("RGB", (w, h), color=(210, 220, 230))
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def test_validate_attachment_types_and_size_limits():
    from app.supplements import MAX_ATTACHMENT_BYTES, validate_attachment

    assert validate_attachment(b"%PDF-1.7\n%%EOF\n", "spec.pdf") == "pdf"
    assert validate_attachment(_png_bytes(), "photo.png") == "png"
    assert validate_attachment(_jpeg_bytes(), "photo.jpg") == "jpeg"
    assert validate_attachment(_webp_bytes(), "photo.webp") == "webp"

    # Empty file -> 422
    with pytest.raises(HTTPException) as exc_empty:
        validate_attachment(b"", "empty.png")
    assert exc_empty.value.status_code == 422

    # Unsupported format -> 422
    with pytest.raises(HTTPException) as exc_bad:
        validate_attachment(b"plain text not pdf or image", "notes.txt")
    assert exc_bad.value.status_code == 422

    # Corrupted PNG header -> 422
    with pytest.raises(HTTPException) as exc_corrupt:
        validate_attachment(b"\x89PNG\r\n\x1a\ncorrupt", "bad.png")
    assert exc_corrupt.value.status_code == 422

    # Oversized (>32 MiB) -> 413
    oversized = b"%PDF-1.7\n" + (b"0" * MAX_ATTACHMENT_BYTES)
    with pytest.raises(HTTPException) as exc_big:
        validate_attachment(oversized, "huge.pdf")
    assert exc_big.value.status_code == 413


def test_nginx_body_limit_fits_drawing_plus_attachments():
    import re

    nginx_conf = (Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    m = re.search(r"client_max_body_size\s+(\d+)\s*([mMgG])\s*;", nginx_conf)
    assert m is not None, "client_max_body_size missing from frontend/nginx.conf"
    size_mb = int(m.group(1)) * (1024 if m.group(2).lower() == "g" else 1)
    assert size_mb >= 200, f"client_max_body_size={size_mb}m < 200m"

