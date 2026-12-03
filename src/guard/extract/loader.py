"""Turn any supported file into a `Document`: PDF, image, or plain text."""

from __future__ import annotations

import hashlib
from pathlib import Path

from guard.extract.document import Document
from guard.extract.docx import extract_docx, is_docx
from guard.extract.image import OcrConfig, analyze_image, open_image
from guard.extract.pdf import Progress, extract_pdf

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TEXT_TYPES = {".txt", ".md", ".csv", ".json", ".log"}


class UnsupportedFile(ValueError):
    pass


def _kind(data: bytes, name: str) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if is_docx(data):
        return "docx"
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_TYPES or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff":
        return "image"
    if suffix in TEXT_TYPES:
        return "text"
    raise UnsupportedFile(f"{name}: unsupported file type (PDF, DOCX, images and text files only)")


def extract_bytes(
    data: bytes,
    name: str,
    ocr: OcrConfig | None = None,
    workers: int = 4,
    progress: Progress | None = None,
    depth: int = 0,
) -> Document:
    ocr = ocr or OcrConfig()
    sha = hashlib.sha256(data).hexdigest()
    kind = _kind(data, name)
    if kind == "pdf":
        return extract_pdf(data, name, sha, ocr, workers, progress, depth)
    if kind == "docx":
        doc = extract_docx(data, name, sha, ocr, workers)
        if progress:
            progress("read", 1, 1)
        return doc
    doc = Document(name=name, sha256=sha, pages=1)
    if kind == "text":
        doc.add("page", data.decode("utf-8", errors="replace"), 1)
        return doc
    res = analyze_image(open_image(data), ocr)
    if res.exif:
        doc.add("exif", res.exif, 1)
    for payload in res.qr:
        doc.add("qr", payload, 1)
    if res.id_card:
        doc.add("blocked_image", res.text or res.id_card, 1, f"{name}: {res.id_card}")
        doc.add("ocr", f"[ID document image removed: {res.id_card}]", 1)
    else:
        doc.add("ocr", res.text, 1)
    if progress:
        progress("ocr", 1, 1)
    return doc


def extract_file(
    path: str | Path,
    ocr: OcrConfig | None = None,
    workers: int = 4,
    progress: Progress | None = None,
) -> Document:
    p = Path(path)
    return extract_bytes(p.read_bytes(), p.name, ocr, workers, progress)
