"""Turn any supported file into a `Document`: PDF, image, or plain text."""

from __future__ import annotations

import hashlib
from pathlib import Path

from guard.extract.document import Document
from guard.extract.docx import extract_docx, is_docx
from guard.extract.image import OcrConfig, analyze_image, open_image
from guard.extract.pdf import Progress, extract_pdf

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TEXT_TYPES = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".log", ".xml", ".html", ".htm", ".yaml", ".yml",
}  # fmt: skip


def decode_text(data: bytes) -> str:
    """UTF-8, UTF-16 (Windows Notepad's "Unicode") with or without a byte-order mark, else
    Windows-1252. Read as UTF-8, UTF-16 digits hide behind NUL bytes."""
    import codecs

    for bom, enc in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(enc, errors="replace")
    sample = data[:4000]
    if sample and sample.count(0) > len(sample) // 4:  # many NULs: UTF-16 without a mark
        even_nuls = sample[0::2].count(0)
        return data.decode(
            "utf-16-be" if even_nuls > sample[1::2].count(0) else "utf-16-le", errors="replace"
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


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
        doc.add("page", decode_text(data), 1)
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
