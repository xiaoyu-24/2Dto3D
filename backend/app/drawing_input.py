from dataclasses import dataclass, field
import hashlib
import io
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image, ImageOps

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
        pages = [{"number": 1, "width": width, "height": height, "rotation": 0, "text": "", "image_key": "page-1"}]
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
            pages.append({
                "number": num,
                "width": width,
                "height": height,
                "rotation": int(item.get("rotation") or 0),
                "text": (item.get("text") or "")[:12000],
                "image_key": key,
            })

    return PreparedDrawing(
        filename=filename,
        source_kind="pdf",
        source_sha256=sha,
        source_bytes=source_bytes,
        pages=pages,
        page_images=page_images,
    )
