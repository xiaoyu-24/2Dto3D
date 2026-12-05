from dataclasses import dataclass, field
import hashlib
import io
import math
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw, ImageOps

MAX_OVERVIEW_EDGE = 1600
MAX_ZOOM_EDGE = 1400
MAX_TEXT_BOXES_PER_PAGE = 1500
_UNIT_OR_SYMBOL_STRIP_RE = re.compile(r"(?:φ|Φ|Ø|ø|□|\*|#|±.*$|mm|MM|cm|m|PCS|pcs|OD|ID|REF|ref|[():\[\],;，；]+)")
_PURE_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _clamp01(v: float) -> float:
    return round(max(0.0, min(1.0, float(v))), 4)


def _normalize_bbox(bbox: Any) -> list[float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        vals = [float(x) for x in bbox]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    x0, y0, x1, y1 = (_clamp01(v) for v in vals)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _extract_numeric_value(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    s = str(raw).strip()
    if not s:
        return None
    # Do not treat alphanumeric identifiers / part numbers (e.g. WL-B21-672, M8, REV-A1) as numeric dimensions.
    cleaned = _UNIT_OR_SYMBOL_STRIP_RE.sub("", s).replace(" ", "")
    if not _PURE_NUMBER_RE.fullmatch(cleaned):
        return None
    val = float(cleaned)
    return val if math.isfinite(val) else None


def _normalize_part_token(raw: str) -> str:
    return re.sub(r"\s+", "", str(raw or "")).upper()


def _merge_boxes(a: list[float], b: list[float]) -> list[float]:
    return [
        min(a[0], b[0]),
        min(a[1], b[1]),
        max(a[2], b[2]),
        max(a[3], b[3]),
    ]


def _word_matches_target(word_text: str, target_num: float | None, target_str_norm: str) -> bool:
    if target_num is not None:
        w_num = _extract_numeric_value(word_text)
        if w_num is not None and math.isclose(w_num, target_num, rel_tol=0.0, abs_tol=1e-6):
            return True
    if not target_str_norm:
        return False
    w_norm = _normalize_part_token(word_text)
    if not w_norm:
        return False
    if target_num is not None:
        # Avoid matching e.g. "4.5" as a substring inside "14.5" or "45"
        return w_norm == target_str_norm
    return target_str_norm == w_norm or (len(target_str_norm) >= 4 and target_str_norm in w_norm)


def calibrate_bbox(
    target_text: Any,
    approx_bbox: Any,
    page_text_boxes: list[dict[str, Any]] | None,
    *,
    text_kind: str = "raster_or_outlined",
    max_center_dist: float = 0.25,
) -> tuple[list[float] | None, str, str | None]:
    """Snap a vision-estimated bbox to an extracted vector PDF text bbox when unambiguous."""
    norm_approx = _normalize_bbox(approx_bbox)
    if text_kind != "vector" or not page_text_boxes or target_text is None:
        return norm_approx, "low_confidence_vision", None

    target_num = _extract_numeric_value(target_text)
    target_str_norm = _normalize_part_token(str(target_text))
    if target_num is None and not target_str_norm:
        return norm_approx, "low_confidence_vision", None

    exact_candidates: list[tuple[list[float], str]] = []
    numeric_candidates: list[tuple[list[float], str]] = []
    n = len(page_text_boxes)
    for idx, entry in enumerate(page_text_boxes):
        w_txt = str(entry.get("t") or "").strip()
        w_box = _normalize_bbox(entry.get("b"))
        if not w_txt or not w_box:
            continue
        w_norm = _normalize_part_token(w_txt)
        w_exact = bool(target_str_norm) and (
            w_norm == target_str_norm
            or (target_num is None and len(target_str_norm) >= 4 and target_str_norm in w_norm)
        )
        w_matched = w_exact or _word_matches_target(w_txt, target_num, target_str_norm)
        if w_exact:
            exact_candidates.append((w_box, w_txt))
        elif w_matched:
            numeric_candidates.append((w_box, w_txt))

        if not w_exact and idx + 1 < n:
            nxt = page_text_boxes[idx + 1]
            n_txt = str(nxt.get("t") or "").strip()
            n_box = _normalize_bbox(nxt.get("b"))
            if n_txt and n_box:
                n_norm = _normalize_part_token(n_txt)
                n_exact = bool(target_str_norm) and (
                    n_norm == target_str_norm
                    or (target_num is None and len(target_str_norm) >= 4 and target_str_norm in n_norm)
                )
                n_matched = n_exact or _word_matches_target(n_txt, target_num, target_str_norm)
                if not n_exact:
                    cy_a = (w_box[1] + w_box[3]) / 2.0
                    cy_b = (n_box[1] + n_box[3]) / 2.0
                    if abs(cy_a - cy_b) <= 0.04 and -0.01 <= (n_box[0] - w_box[2]) <= 0.06:
                        merged_txt = f"{w_txt}{n_txt}"
                        m_norm = _normalize_part_token(merged_txt)
                        m_exact = bool(target_str_norm) and m_norm == target_str_norm
                        if m_exact:
                            exact_candidates.append((_merge_boxes(w_box, n_box), merged_txt))
                        elif not w_matched and not n_matched and _word_matches_target(merged_txt, target_num, target_str_norm):
                            numeric_candidates.append((_merge_boxes(w_box, n_box), merged_txt))

    candidates = exact_candidates or numeric_candidates
    if not candidates:
        return norm_approx, "low_confidence_vision", None

    if norm_approx is None:
        if len(candidates) == 1:
            return candidates[0][0], "vector_calibrated", candidates[0][1]
        return None, "low_confidence_vision", None

    ax = (norm_approx[0] + norm_approx[2]) / 2.0
    ay = (norm_approx[1] + norm_approx[3]) / 2.0
    best_box, best_txt = min(
        candidates,
        key=lambda c: math.hypot(((c[0][0] + c[0][2]) / 2.0) - ax, ((c[0][1] + c[0][3]) / 2.0) - ay),
    )
    dist = math.hypot(((best_box[0] + best_box[2]) / 2.0) - ax, ((best_box[1] + best_box[3]) / 2.0) - ay)
    if dist <= max_center_dist:
        return best_box, "vector_calibrated", best_txt
    return norm_approx, "low_confidence_vision", None


def extract_pdf_text_boxes(
    source_bytes: bytes,
    *,
    page_rotations: dict[int, int] | None = None,
    rendered_sizes: dict[int, tuple[int, int]] | None = None,
) -> dict[int, dict[str, Any]]:
    """Run Poppler `pdftotext -bbox-layout -cropbox -r 72` and normalize rotated coordinates."""
    if not source_bytes:
        return {}
    try:
        with TemporaryDirectory(prefix="bbox-pdf-") as tmp:
            pdf_path = Path(tmp, "source.pdf")
            pdf_path.write_bytes(source_bytes)
            proc = subprocess.run(
                ["pdftotext", "-bbox-layout", "-cropbox", "-r", "72", str(pdf_path), "-"],
                check=True,
                capture_output=True,
                timeout=30,
            )
            xml_bytes = proc.stdout
    except (subprocess.SubprocessError, OSError):
        return {}

    try:
        root = ET.fromstring(xml_bytes.decode("utf-8", errors="replace"))
    except ET.ParseError:
        return {}

    results: dict[int, dict[str, Any]] = {}
    page_idx = 0
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "page":
            continue
        page_idx += 1
        try:
            page_w = float(elem.attrib.get("width") or 0.0)
            page_h = float(elem.attrib.get("height") or 0.0)
        except (TypeError, ValueError):
            page_w, page_h = 0.0, 0.0
        if page_w <= 0 or page_h <= 0:
            results[page_idx] = {"text_kind": "raster_or_outlined", "text_boxes": []}
            continue

        rot = int((page_rotations or {}).get(page_idx) or 0)
        img_size = (rendered_sizes or {}).get(page_idx)
        vis_w, vis_h = page_w, page_h
        # Poppler 22.12 keeps unswapped MediaBox <page width/height> on 90/270 rotated pages
        # even though <word> coordinates are emitted in the rotated visual space.
        if img_size and rot % 180 == 90:
            img_w, img_h = img_size
            if (page_w - page_h) * (img_w - img_h) < 0:
                vis_w, vis_h = page_h, page_w

        boxes: list[dict[str, Any]] = []
        digit_words = 0
        for child in elem.iter():
            if child.tag.rsplit("}", 1)[-1] != "word":
                continue
            txt = "".join(child.itertext()).strip()
            if not txt:
                continue
            try:
                x0 = float(child.attrib["xMin"]) / vis_w
                y0 = float(child.attrib["yMin"]) / vis_h
                x1 = float(child.attrib["xMax"]) / vis_w
                y1 = float(child.attrib["yMax"]) / vis_h
            except (KeyError, TypeError, ValueError):
                continue
            norm_b = [_clamp01(x0), _clamp01(y0), _clamp01(x1), _clamp01(y1)]
            if norm_b[2] <= norm_b[0] or norm_b[3] <= norm_b[1]:
                continue
            if any(ch.isdigit() for ch in txt):
                digit_words += 1
            if len(boxes) < MAX_TEXT_BOXES_PER_PAGE:
                boxes.append({"t": txt, "b": norm_b})

        text_kind = "vector" if (len(boxes) >= 5 and digit_words >= 1) else "raster_or_outlined"
        results[page_idx] = {"text_kind": text_kind, "text_boxes": boxes}

    return results

MAX_OVERVIEW_EDGE = 1600
MAX_ZOOM_EDGE = 1400


def encode_vision_image(raw_bytes: bytes, *, max_edge: int = 1400) -> tuple[str, str]:
    import base64

    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        longest = max(img.size)
        if longest > max_edge:
            scale = max_edge / longest
            img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=90, subsampling=0, optimize=True)
        return "image/jpeg", base64.b64encode(out.getvalue()).decode("ascii")


def detect_source_kind(body: bytes) -> str:
    if body.startswith(b"%PDF-"):
        return "pdf"
    if body.startswith(b"\x89PNG\r\n\x1a\n") or body.startswith(b"\xff\xd8\xff"):
        return "image"
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image"
    raise ValueError("仅支持 PDF、PNG、JPG 或 WEBP 格式的机械图纸")


def _resize_png(raw_png: bytes, max_edge: int) -> tuple[bytes, int, int]:
    with Image.open(io.BytesIO(raw_png)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        width, height = img.size
        longest = max(width, height)
        if longest > max_edge:
            scale = max_edge / longest
            width = max(1, round(width * scale))
            height = max(1, round(height * scale))
            img = img.resize((width, height), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        return out.getvalue(), width, height


@dataclass
class PreparedDrawing:
    filename: str
    source_kind: str
    source_sha256: str
    source_bytes: bytes
    pages: list[dict[str, Any]]
    page_images: dict[str, bytes]
    _hi_res_images: dict[int, bytes] = field(default_factory=dict, repr=False)

    def get_page_text(self, page: int) -> str:
        if page < 1 or page > len(self.pages):
            raise ValueError(f"页码超出范围（有效页码 1..{len(self.pages)}）")
        text_val = (self.pages[page - 1].get("text") or "").strip()
        if not text_val:
            return "此页没有可提取的 PDF 矢量文字（扫描件或纯图像，请结合视觉与 zoom_region 放大读取）。"
        return text_val[:12000]

    def zoom_region(self, *, page: int, left: float, top: float, right: float, bottom: float) -> bytes:
        if page < 1 or page > len(self.pages):
            raise ValueError(f"页码超出范围（有效页码 1..{len(self.pages)}）")
        left_c = max(0.0, min(1.0, float(left)))
        top_c = max(0.0, min(1.0, float(top)))
        right_c = max(0.0, min(1.0, float(right)))
        bottom_c = max(0.0, min(1.0, float(bottom)))
        if right_c <= left_c + 0.01 or bottom_c <= top_c + 0.01:
            raise ValueError("裁剪区域过小或坐标无效，需满足 0 <= left < right <= 1 且 0 <= top < bottom <= 1")

        if self.source_kind == "pdf":
            try:
                return self._zoom_pdf(page, left_c, top_c, right_c, bottom_c)
            except (subprocess.SubprocessError, OSError, ValueError):
                pass

        raw = self._hi_res_images.get(page) or self.page_images[f"page-{page}"]
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            w, h = img.size
            x0 = int(left_c * w)
            y0 = int(top_c * h)
            x1 = max(x0 + 1, min(w, round(right_c * w)))
            y1 = max(y0 + 1, min(h, round(bottom_c * h)))
            cropped = img.crop((x0, y0, x1, y1))
            if max(cropped.size) > MAX_ZOOM_EDGE:
                scale = MAX_ZOOM_EDGE / max(cropped.size)
                cropped = cropped.resize(
                    (max(1, round(cropped.width * scale)), max(1, round(cropped.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            out = io.BytesIO()
            cropped.save(out, format="PNG", optimize=True)
            return out.getvalue()

    def render_annotated_crop(
        self,
        page: int,
        bbox: list[float] | tuple[float, float, float, float] | None,
        *,
        pad: float = 0.06,
    ) -> bytes:
        """Render a zoomed region crop around `bbox` with a crisp red outline box for review/UI."""
        if page < 1 or page > len(self.pages):
            raise ValueError(f"页码超出范围（有效页码 1..{len(self.pages)}）")
        norm = _normalize_bbox(bbox)
        if norm is None:
            return self.page_images[f"page-{page}"]

        c_left = max(0.0, norm[0] - pad)
        c_top = max(0.0, norm[1] - pad)
        c_right = min(1.0, norm[2] + pad)
        c_bottom = min(1.0, norm[3] + pad)

        raw = None
        if self.source_kind == "pdf":
            try:
                with TemporaryDirectory(prefix="rev-pdf-") as tmp:
                    pdf_path = Path(tmp, "source.pdf")
                    pdf_path.write_bytes(self.source_bytes)
                    raw = subprocess.run(
                        ["pdftoppm", "-f", str(page), "-l", str(page), "-cropbox", "-singlefile", "-r", "300", "-png", str(pdf_path)],
                        check=True,
                        capture_output=True,
                        timeout=40,
                    ).stdout
            except (subprocess.SubprocessError, OSError):
                raw = None
        if raw is None:
            raw = self._hi_res_images.get(page) or self.page_images[f"page-{page}"]

        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            w, h = img.size
            x0 = int(c_left * w)
            y0 = int(c_top * h)
            x1 = max(x0 + 2, min(w, round(c_right * w)))
            y1 = max(y0 + 2, min(h, round(c_bottom * h)))
            cropped = img.crop((x0, y0, x1, y1))

            # Map original bbox to crop pixel coordinates before optional downscaling
            cw, ch = cropped.size
            if cw > 0 and ch > 0:
                rx0 = max(0, int((norm[0] * w - x0)))
                ry0 = max(0, int((norm[1] * h - y0)))
                rx1 = min(cw - 1, max(rx0 + 2, round(norm[2] * w - x0)))
                ry1 = min(ch - 1, max(ry0 + 2, round(norm[3] * h - y0)))
                draw = ImageDraw.Draw(cropped)
                stroke = max(2, round(min(cw, ch) * 0.008))
                draw.rectangle([rx0, ry0, rx1, ry1], outline=(225, 38, 38), width=stroke)

            if max(cropped.size) > MAX_ZOOM_EDGE:
                scale = MAX_ZOOM_EDGE / max(cropped.size)
                cropped = cropped.resize(
                    (max(1, round(cropped.width * scale)), max(1, round(cropped.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            out = io.BytesIO()
            cropped.save(out, format="PNG", optimize=True)
            return out.getvalue()

    def _zoom_pdf(self, page: int, left: float, top: float, right: float, bottom: float) -> bytes:
        dpi = 300
        with TemporaryDirectory(prefix="zoom-pdf-") as tmp:
            pdf_path = Path(tmp, "source.pdf")
            pdf_path.write_bytes(self.source_bytes)
            full_png = subprocess.run(
                ["pdftoppm", "-f", str(page), "-l", str(page), "-cropbox", "-singlefile", "-r", str(dpi), "-png", str(pdf_path)],
                check=True,
                capture_output=True,
                timeout=40,
            ).stdout
        with Image.open(io.BytesIO(full_png)) as img:
            img = img.convert("RGB")
            w, h = img.size
            x0 = int(left * w)
            y0 = int(top * h)
            x1 = max(x0 + 1, min(w, round(right * w)))
            y1 = max(y0 + 1, min(h, round(bottom * h)))
            cropped = img.crop((x0, y0, x1, y1))
            if max(cropped.size) > MAX_ZOOM_EDGE:
                scale = MAX_ZOOM_EDGE / max(cropped.size)
                cropped = cropped.resize(
                    (max(1, round(cropped.width * scale)), max(1, round(cropped.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            out = io.BytesIO()
            cropped.save(out, format="PNG", optimize=True)
            return out.getvalue()


def prepare_drawing(source_bytes: bytes, *, filename: str, source_kind: str | None = None) -> PreparedDrawing:
    kind = source_kind or detect_source_kind(source_bytes)
    sha = hashlib.sha256(source_bytes).hexdigest()

    if kind == "image":
        try:
            with Image.open(io.BytesIO(source_bytes)) as img:
                img.verify()
        except Exception as error:
            raise ValueError("无法解析上传的图片文件，请检查图片是否损坏") from error
        overview, width, height = _resize_png(source_bytes, MAX_OVERVIEW_EDGE)
        pages = [{
            "number": 1,
            "width": width,
            "height": height,
            "rotation": 0,
            "text": "",
            "image_key": "page-1",
            "text_kind": "raster_or_outlined",
            "word_count": 0,
            "text_boxes": [],
        }]
        return PreparedDrawing(
            filename=filename,
            source_kind="image",
            source_sha256=sha,
            source_bytes=source_bytes,
            pages=pages,
            page_images={"page-1": overview},
            _hi_res_images={1: source_bytes},
        )

    from app.pdf import extract_pdf

    checkpoint = extract_pdf(source_bytes)
    pages: list[dict[str, Any]] = []
    page_images: dict[str, bytes] = {}
    rotations: dict[int, int] = {}
    rendered_sizes: dict[int, tuple[int, int]] = {}
    with TemporaryDirectory(prefix="prep-pdf-") as tmp:
        pdf_path = Path(tmp, "source.pdf")
        pdf_path.write_bytes(source_bytes)
        for item in checkpoint["pages"]:
            num = int(item["number"])
            raw_png = subprocess.run(
                ["pdftoppm", "-f", str(num), "-l", str(num), "-cropbox", "-singlefile", "-r", "180", "-png", str(pdf_path)],
                check=True,
                capture_output=True,
                timeout=45,
            ).stdout
            overview, width, height = _resize_png(raw_png, MAX_OVERVIEW_EDGE)
            key = f"page-{num}"
            page_images[key] = overview
            rot = int(item.get("rotation") or 0)
            rotations[num] = rot
            rendered_sizes[num] = (width, height)
            pages.append({
                "number": num,
                "width": width,
                "height": height,
                "rotation": rot,
                "text": (item.get("text") or "")[:12000],
                "image_key": key,
            })

    text_box_map = extract_pdf_text_boxes(
        source_bytes,
        page_rotations=rotations,
        rendered_sizes=rendered_sizes,
    )
    for page in pages:
        info = text_box_map.get(int(page["number"])) or {}
        boxes = info.get("text_boxes") or []
        page["text_kind"] = info.get("text_kind") or "raster_or_outlined"
        page["word_count"] = len(boxes)
        page["text_boxes"] = boxes

    return PreparedDrawing(
        filename=filename,
        source_kind="pdf",
        source_sha256=sha,
        source_bytes=source_bytes,
        pages=pages,
        page_images=page_images,
    )


MAX_ATTACHMENT_PDF_PAGES = 4
MAX_ATTACHMENT_TEXT_CHARS = 6000


@dataclass
class PreparedAttachment:
    index: int
    attachment_id: int
    filename: str
    note: str | None
    page_images: dict[str, bytes]
    text: str
    truncated_pages: int


def prepare_attachments(
    items: list[dict[str, Any]],
    bodies: dict[bytes, bytes],
    *,
    skipped: list[dict[str, Any]] | None = None,
    max_pdf_pages: int = MAX_ATTACHMENT_PDF_PAGES,
) -> list[PreparedAttachment]:
    """Render supplementary attachments (PDF first N pages / resized images); skip corrupt ones safely."""
    prepared: list[PreparedAttachment] = []
    for idx, item in enumerate(items or [], 1):
        att_id = int(item.get("id") or 0)
        filename = str(item.get("filename") or f"attachment-{idx}")
        note_raw = item.get("note")
        note = str(note_raw).strip() if note_raw is not None and str(note_raw).strip() else None
        sha = item.get("sha")
        sha_key = bytes(sha) if isinstance(sha, (bytes, bytearray)) else None
        raw_bytes = bodies.get(sha_key) if sha_key is not None else None
        if not raw_bytes:
            if skipped is not None:
                skipped.append({"index": idx, "attachment_id": att_id, "filename": filename, "reason": "附件字节内容缺失"})
            continue

        try:
            source_kind = str(item.get("source_kind") or "").strip().lower()
            is_pdf = source_kind == "pdf" or raw_bytes.startswith(b"%PDF-")
            if is_pdf:
                from app.pdf import extract_pdf

                checkpoint = extract_pdf(raw_bytes)
                all_pages = checkpoint.get("pages") or []
                kept_pages = all_pages[: max(1, int(max_pdf_pages))]
                truncated = max(0, len(all_pages) - len(kept_pages))
                page_images: dict[str, bytes] = {}
                text_parts: list[str] = []
                with TemporaryDirectory(prefix="prep-att-pdf-") as tmp:
                    pdf_path = Path(tmp, "attachment.pdf")
                    pdf_path.write_bytes(raw_bytes)
                    for page_entry in kept_pages:
                        pnum = int(page_entry["number"])
                        raw_png = subprocess.run(
                            [
                                "pdftoppm",
                                "-f",
                                str(pnum),
                                "-l",
                                str(pnum),
                                "-cropbox",
                                "-singlefile",
                                "-r",
                                "180",
                                "-png",
                                str(pdf_path),
                            ],
                            check=True,
                            capture_output=True,
                            timeout=45,
                        ).stdout
                        overview, _, _ = _resize_png(raw_png, MAX_OVERVIEW_EDGE)
                        page_images[f"att-{idx}-p{pnum}"] = overview
                        ptxt = str(page_entry.get("text") or "").strip()
                        if ptxt:
                            text_parts.append(ptxt)
                if not page_images:
                    raise ValueError("PDF 附件未能渲染出页面")
                combined_text = "\n\n".join(text_parts)[:MAX_ATTACHMENT_TEXT_CHARS]
                prepared.append(
                    PreparedAttachment(
                        index=idx,
                        attachment_id=att_id,
                        filename=filename,
                        note=note,
                        page_images=page_images,
                        text=combined_text,
                        truncated_pages=truncated,
                    )
                )
            else:
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    img.verify()
                overview, _, _ = _resize_png(raw_bytes, MAX_OVERVIEW_EDGE)
                prepared.append(
                    PreparedAttachment(
                        index=idx,
                        attachment_id=att_id,
                        filename=filename,
                        note=note,
                        page_images={f"att-{idx}-p1": overview},
                        text="",
                        truncated_pages=0,
                    )
                )
        except Exception as exc:
            if skipped is not None:
                skipped.append({"index": idx, "attachment_id": att_id, "filename": filename, "reason": str(exc)[:300]})
            continue

    return prepared

