import io
import os
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

HAS_POPPLER = bool(shutil.which("pdftotext") and shutil.which("pdftoppm"))


def _build_minimal_vector_pdf(items: list[tuple[float, float, str]], *, width: int = 800, height: int = 500, rotate: int = 0) -> bytes:
    """Create a minimal single-page vector PDF with explicit Helvetica text placements at (x, y) PDF points."""
    stream_lines = ["BT", "/F1 18 Tf"]
    for x, y, txt in items:
        escaped = txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_lines.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm ({escaped}) Tj")
    stream_lines.append("ET")
    content = "\n".join(stream_lines).encode("latin-1")

    objs: list[bytes] = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
        f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode("ascii")
    )
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj_body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode("ascii"))
        out.write(obj_body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))

    if rotate % 360 == 0:
        return out.getvalue()

    reader = PdfReader(io.BytesIO(out.getvalue()))
    writer = PdfWriter()
    page = reader.pages[0]
    page.rotate(rotate)
    writer.add_page(page)
    rotated_buf = io.BytesIO()
    writer.write(rotated_buf)
    return rotated_buf.getvalue()


def _build_blank_graphic_pdf(*, width: int = 400, height: int = 300) -> bytes:
    content = b"0.5 w 40 40 200 120 re S"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Contents 4 0 R >>".encode("ascii"),
        f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj_body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode("ascii"))
        out.write(obj_body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return out.getvalue()


@pytest.mark.skipif(not HAS_POPPLER, reason="Poppler pdftotext/pdftoppm required in container")
def test_vector_pdf_rotation_0_90_180_270_bbox_alignment():
    from app.drawing_input import calibrate_bbox, prepare_drawing

    # Put distinct numeric anchor near top-left in unrotated page (x=80, y=430 of 800x500),
    # plus 4 extra vector tokens so page text_kind is classified as "vector".
    words = [
        (80, 430, "WL-B21-672"),
        (80, 390, "848"),
        (130, 390, "+/-20"),
        (560, 120, "48.00"),
        (560, 80, "REV-A1"),
    ]
    for rot in (0, 90, 180, 270):
        pdf_bytes = _build_minimal_vector_pdf(words, width=800, height=500, rotate=rot)
        prepared = prepare_drawing(pdf_bytes, filename=f"rot_{rot}.pdf", source_kind="pdf")
        page = prepared.pages[0]
        assert page["rotation"] == rot
        assert page["text_kind"] == "vector"
        assert len(page["text_boxes"]) >= 5

        for tb in page["text_boxes"]:
            x0, y0, x1, y1 = tb["b"]
            assert 0.0 <= x0 < x1 <= 1.0, (rot, tb)
            assert 0.0 <= y0 < y1 <= 1.0, (rot, tb)

        # Calibrate WL-B21-672 without approx_bbox (unique hit on page), then verify dark ink pixels exist inside calibrated box on rendered page image
        cal_box, conf, matched = calibrate_bbox("WL-B21-672", None, page["text_boxes"], text_kind="vector")
        assert conf == "vector_calibrated", (rot, cal_box, conf, matched)
        assert matched == "WL-B21-672"

        with Image.open(io.BytesIO(prepared.page_images["page-1"])) as img:
            w, h = img.size
            crop = img.crop((
                max(0, int((cal_box[0] - 0.01) * w)),
                max(0, int((cal_box[1] - 0.01) * h)),
                min(w, int((cal_box[2] + 0.01) * w) + 1),
                min(h, int((cal_box[3] + 0.01) * h) + 1),
            )).convert("L")
            dark_pixels = sum(1 for px in crop.getdata() if px < 200)
            assert dark_pixels > 10, f"Calibrated bbox misaligned with rendered pixels at rotate={rot}: {cal_box}"


@pytest.mark.skipif(not HAS_POPPLER, reason="Poppler pdftotext/pdftoppm required in container")
def test_raster_pdf_and_png_marked_low_confidence():
    from app.drawing_input import calibrate_bbox, prepare_drawing

    img_buf = io.BytesIO()
    Image.new("RGB", (600, 400), color=(255, 255, 255)).save(img_buf, format="PNG")
    prep_img = prepare_drawing(img_buf.getvalue(), filename="scan.png", source_kind="image")
    assert prep_img.pages[0]["text_kind"] == "raster_or_outlined"
    assert prep_img.pages[0]["text_boxes"] == []
    box, conf, matched = calibrate_bbox(848.0, [0.1, 0.2, 0.3, 0.4], prep_img.pages[0]["text_boxes"], text_kind="raster_or_outlined")
    assert conf == "low_confidence_vision"
    assert matched is None
    assert box == [0.1, 0.2, 0.3, 0.4]

    blank_pdf = _build_blank_graphic_pdf()
    prep_blank = prepare_drawing(blank_pdf, filename="blank.pdf", source_kind="pdf")
    assert prep_blank.pages[0]["text_kind"] == "raster_or_outlined"


def test_calibrate_bbox_numeric_variants_disambiguation_and_annotated_crop():
    from app.drawing_input import PreparedDrawing, calibrate_bbox

    boxes = [
        {"t": "48.00", "b": [0.10, 0.10, 0.16, 0.14]},
        {"t": "φ6.7±0.1", "b": [0.25, 0.20, 0.34, 0.24]},
        {"t": "45", "b": [0.40, 0.40, 0.44, 0.44]},
        {"t": "800", "b": [0.50, 0.15, 0.56, 0.19]},
        {"t": "±20", "b": [0.565, 0.15, 0.61, 0.19]},
        # Duplicate 12.0 at two corners for spatial disambiguation
        {"t": "12.0", "b": [0.10, 0.80, 0.15, 0.84]},
        {"t": "12.0", "b": [0.80, 0.80, 0.85, 0.84]},
    ]

    # Exact & tolerance-variant matches
    b48, c48, m48 = calibrate_bbox(48, [0.11, 0.11, 0.15, 0.13], boxes, text_kind="vector")
    assert c48 == "vector_calibrated" and b48 == [0.10, 0.10, 0.16, 0.14] and m48 == "48.00"

    b67, c67, _ = calibrate_bbox(6.7, [0.27, 0.21, 0.33, 0.23], boxes, text_kind="vector")
    assert c67 == "vector_calibrated" and b67 == [0.25, 0.20, 0.34, 0.24]

    # Strict: 4.5 must NOT match 45
    b45, c45, m45 = calibrate_bbox(4.5, [0.40, 0.40, 0.44, 0.44], boxes, text_kind="vector")
    assert c45 == "low_confidence_vision" and m45 is None and b45 == [0.40, 0.40, 0.44, 0.44]

    # Adjacent two-word merge ("800" + "±20")
    b800, c800, m800 = calibrate_bbox("800±20", [0.52, 0.15, 0.60, 0.19], boxes, text_kind="vector")
    assert c800 == "vector_calibrated" and "800" in m800 and b800[2] >= 0.60

    # Spatial disambiguation picks nearest corner for duplicate 12.0
    b12_r, c12_r, _ = calibrate_bbox(12.0, [0.78, 0.79, 0.87, 0.85], boxes, text_kind="vector")
    assert c12_r == "vector_calibrated" and b12_r == [0.80, 0.80, 0.85, 0.84]

    # Exceeds max normalized center distance (0.25) -> fallback low confidence
    _, c_far, _ = calibrate_bbox(48, [0.85, 0.85, 0.90, 0.90], boxes, text_kind="vector")
    assert c_far == "low_confidence_vision"

    # render_annotated_crop draws red highlight pixels around target bbox
    raw = io.BytesIO()
    Image.new("RGB", (800, 600), color=(255, 255, 255)).save(raw, format="PNG")
    drw = PreparedDrawing(
        filename="p.png",
        source_kind="image",
        source_sha256="0" * 64,
        source_bytes=raw.getvalue(),
        pages=[{"number": 1, "width": 800, "height": 600, "rotation": 0, "text": "", "image_key": "page-1", "text_kind": "raster_or_outlined", "text_boxes": []}],
        page_images={"page-1": raw.getvalue()},
        _hi_res_images={1: raw.getvalue()},
    )
    crop_bytes = drw.render_annotated_crop(1, [0.4, 0.4, 0.6, 0.6], pad=0.06)
    with Image.open(io.BytesIO(crop_bytes)) as crop_img:
        red_pixels = sum(1 for r, g, b in crop_img.getdata() if r > 180 and g < 80 and b < 80)
        assert red_pixels > 20
