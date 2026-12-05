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

    nginx_path = Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf"
    if not nginx_path.is_file():
        pytest.skip("frontend/nginx.conf not mounted in backend-only test container")
    nginx_conf = nginx_path.read_text(encoding="utf-8")
    m = re.search(r"client_max_body_size\s+(\d+)\s*([mMgG])\s*;", nginx_conf)
    assert m is not None, "client_max_body_size missing from frontend/nginx.conf"
    size_mb = int(m.group(1)) * (1024 if m.group(2).lower() == "g" else 1)
    assert size_mb >= 200, f"client_max_body_size={size_mb}m < 200m"


def test_prepare_attachments_pdf_truncation_image_resize_and_skip_corrupt(monkeypatch):
    import hashlib
    import subprocess
    from pypdf import PdfWriter
    from app.drawing_input import MAX_OVERVIEW_EDGE, PreparedAttachment, prepare_attachments

    # Build a 6-page PDF in memory
    writer = PdfWriter()
    for _ in range(6):
        writer.add_blank_page(width=200, height=150)
    pdf_buf = io.BytesIO()
    writer.write(pdf_buf)
    pdf_bytes = pdf_buf.getvalue()
    pdf_sha = hashlib.sha256(pdf_bytes).digest()

    # Large image (2400x1200) -> should be resized to max_edge <= MAX_OVERVIEW_EDGE
    big_png = _png_bytes(2400, 1200)
    big_sha = hashlib.sha256(big_png).digest()

    # Corrupted bytes -> should be skipped without aborting valid siblings
    bad_bytes = b"\x89PNG\r\n\x1a\ncorrupt-payload"
    bad_sha = hashlib.sha256(bad_bytes).digest()

    fake_page_png = _png_bytes(300, 200)
    orig_run = subprocess.run

    def _fake_pdftoppm(cmd, *args, **kwargs):
        if isinstance(cmd, list) and cmd and cmd[0] == "pdftoppm":
            return subprocess.CompletedProcess(cmd, 0, stdout=fake_page_png, stderr=b"")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _fake_pdftoppm)
    # Also simulate long vector text (>6000 chars) on PDF pages
    monkeypatch.setattr(
        "app.pdf.extract_pdf",
        lambda b: {
            "pages": [{"number": i, "rotation": 0, "text": f"PAGE{i}-" + ("X" * 2000)} for i in range(1, 7)]
        },
    )

    items = [
        {"id": 10, "filename": "multi.pdf", "source_kind": "pdf", "note": "规格书", "sha": pdf_sha},
        {"id": 11, "filename": "broken.png", "source_kind": "png", "note": "损坏图", "sha": bad_sha},
        {"id": 12, "filename": "photo.png", "source_kind": "png", "note": "外观照", "sha": big_sha},
    ]
    bodies = {pdf_sha: pdf_bytes, bad_sha: bad_bytes, big_sha: big_png}
    skipped: list[dict] = []

    prepared = prepare_attachments(items, bodies, skipped=skipped)
    assert len(prepared) == 2
    assert len(skipped) == 1
    assert skipped[0]["filename"] == "broken.png"

    att_pdf, att_img = prepared
    assert isinstance(att_pdf, PreparedAttachment)
    assert att_pdf.index == 1
    assert att_pdf.attachment_id == 10
    assert att_pdf.truncated_pages == 2
    assert list(att_pdf.page_images.keys()) == ["att-1-p1", "att-1-p2", "att-1-p3", "att-1-p4"]
    assert len(att_pdf.text) == 6000
    assert "PAGE1-" in att_pdf.text

    assert att_img.index == 3
    assert att_img.attachment_id == 12
    assert att_img.truncated_pages == 0
    assert att_img.text == ""
    assert list(att_img.page_images.keys()) == ["att-3-p1"]
    with Image.open(io.BytesIO(att_img.page_images["att-3-p1"])) as resized:
        assert max(resized.size) == MAX_OVERVIEW_EDGE


