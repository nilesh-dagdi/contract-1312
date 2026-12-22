from __future__ import annotations

import io
import threading
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image

from .config import get_settings

_render_lock = threading.Lock()


def page_png(pdf_path: Path, page_no: int, dpi: int | None = None) -> Image.Image:
    cfg = get_settings()
    dpi = dpi or cfg.pdf_render_dpi
    with _render_lock:
        doc = fitz.open(pdf_path)
        try:
            page = doc[page_no - 1]
            zoom = dpi / 72.0
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            return img
        finally:
            doc.close()


def webp_path(doc_dir: Path, page_no: int) -> Path:
    return doc_dir / "pages" / f"page-{page_no:04d}.webp"


def ensure_page_webp(doc_dir: Path, pdf_path: Path, page_no: int) -> Path:
    cfg = get_settings()
    out = webp_path(doc_dir, page_no)
    if out.exists() and out.stat().st_size > 0:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    img = page_png(pdf_path, page_no)
    img.save(out, "WEBP", quality=cfg.webp_quality, method=4)
    return out


def thumb_path(doc_dir: Path, page_no: int) -> Path:
    return doc_dir / "pages" / f"thumb-{page_no:04d}.webp"


def ensure_thumb(doc_dir: Path, pdf_path: Path, page_no: int) -> Path:
    cfg = get_settings()
    out = thumb_path(doc_dir, page_no)
    if out.exists() and out.stat().st_size > 0:
        return out
    img = page_png(pdf_path, page_no)
    w = cfg.thumb_width
    h = max(1, int(img.height * w / max(1, img.width)))
    img.resize((w, h), Image.LANCZOS).save(out, "WEBP", quality=75, method=4)
    return out


def crop_webp(doc_dir: Path, pdf_path: Path, page_no: int, bbox_norm: tuple[float, float, float, float],
              pad: float = 0.01) -> bytes:
    img = page_png(pdf_path, page_no)
    x0, y0, x1, y1 = bbox_norm
    x0 = max(0.0, x0 - pad)
    y0 = max(0.0, y0 - pad)
    x1 = min(1.0, x1 + pad)
    y1 = min(1.0, y1 + pad)
    box = (int(x0 * img.width), int(y0 * img.height), int(x1 * img.width), int(y1 * img.height))
    if box[2] <= box[0] or box[3] <= box[1]:
        box = (0, 0, img.width, img.height)
    crop = img.crop(box)
    max_side = 1600
    if max(crop.width, crop.height) > max_side:
        scale = max_side / max(crop.width, crop.height)
        crop = crop.resize((max(1, int(crop.width * scale)), max(1, int(crop.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    crop.convert("RGB").save(buf, "JPEG", quality=85, optimize=True)
    return buf.getvalue()


def crop_b64(pdf_path: Path, page_no: int, bbox_norm: tuple[float, float, float, float],
             pad: float = 0.01) -> str:
    """Crop an evidence region and return raw base64 (no data-URL prefix) for the VLM."""
    import base64

    return base64.b64encode(crop_webp(pdf_path.parent, pdf_path, page_no, bbox_norm, pad)).decode("ascii")


def page_data_url(doc_dir: Path, pdf_path: Path, page_no: int, max_side: int = 1600) -> str:
    import base64

    img = page_png(pdf_path, page_no)
    if max(img.width, img.height) > max_side:
        scale = max_side / max(img.width, img.height)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def expire_renders(doc_dir: Path, ttl_hours: int) -> int:
    import time

    pages_dir = doc_dir / "pages"
    if not pages_dir.exists():
        return 0
    cutoff = time.time() - ttl_hours * 3600
    removed = 0
    for p in pages_dir.glob("*.webp"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed
