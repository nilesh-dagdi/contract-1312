from __future__ import annotations

from pathlib import Path

PDF_MAGIC = b"%PDF-"
IMAGE_MAGIC = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"II*\x00",
    b"MM\x00*",
    b"RIFF",
    b"BM",
)


def validate_upload(path: Path, suffix: str) -> str | None:
    suffix = suffix.lower()
    try:
        with path.open("rb") as fh:
            head = fh.read(32)
    except OSError as exc:
        return f"Could not read upload: {exc}"
    if suffix == ".pdf":
        if not head.startswith(PDF_MAGIC):
            return "File content is not a PDF"
        return None
    if suffix in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
        if suffix == ".webp":
            if not (head.startswith(b"RIFF") and head[8:12] == b"WEBP"):
                return "File content is not a WebP image"
            return None
        if not any(head.startswith(sig) for sig in IMAGE_MAGIC):
            return "File content is not a supported image"
        return None
    return "Unsupported file type (PDF or image required)"
