"""DOCX extraction, read straight from the file's XML (no extra library).

Visible (sent after masking): body paragraphs and tables, headers, footers, footnotes,
endnotes, and comments. Hidden (scanned and counted, never sent): author/company metadata,
text formatted as hidden, tracked deletions (still stored in the file), and images (checked
for ID cards, QR codes and EXIF like images in PDFs).
"""

from __future__ import annotations

import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree as ET

from guard.extract.document import Document
from guard.extract.image import OcrConfig, analyze_image, open_image

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_PART_BYTES = 50_000_000  # refuse parts that expand beyond this (zip-bomb guard)
_EXTRA_PARTS = (
    (re.compile(r"word/header\d*\.xml"), "Header"),
    (re.compile(r"word/footer\d*\.xml"), "Footer"),
    (re.compile(r"word/footnotes\.xml"), "Footnotes"),
    (re.compile(r"word/endnotes\.xml"), "Endnotes"),
)


def is_docx(data: bytes) -> bool:
    if data[:2] != b"PK":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return "word/document.xml" in z.namelist()
    except zipfile.BadZipFile:
        return False


def _read(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > MAX_PART_BYTES:
        raise ValueError(f"{name}: part too large ({info.file_size} bytes)")
    return z.read(name)


def _run_hidden(run: ET.Element) -> bool:
    rpr = run.find(f"{W}rPr")
    if rpr is None:
        return False
    vanish = rpr.find(f"{W}vanish")
    return vanish is not None and vanish.get(f"{W}val", "true") not in ("0", "false")


def _paragraphs(root: ET.Element) -> tuple[list[str], list[str], list[str]]:
    """(visible lines, hidden-formatted lines, tracked-deleted lines) in document order."""
    visible, hidden, deleted = [], [], []
    for p in root.iter(f"{W}p"):
        vis, hid, dele = [], [], []
        for run in p.iter(f"{W}r"):
            texts = [t.text or "" for t in run.iter(f"{W}t")]
            dtexts = [t.text or "" for t in run.iter(f"{W}delText")]
            if dtexts:
                dele += dtexts
            elif _run_hidden(run):
                hid += texts
            else:
                vis += texts
        for bucket, parts in ((visible, vis), (hidden, hid), (deleted, dele)):
            line = "".join(parts).strip()
            if line:
                bucket.append(line)
    return visible, hidden, deleted


def _metadata(z: zipfile.ZipFile) -> str:
    parts = []
    for name in ("docProps/core.xml", "docProps/app.xml"):
        if name not in z.namelist():
            continue
        for el in ET.fromstring(_read(z, name)):
            tag = el.tag.split("}")[-1]
            if (
                el.text
                and el.text.strip()
                and tag
                in (
                    "creator",
                    "lastModifiedBy",
                    "title",
                    "subject",
                    "description",
                    "keywords",
                    "Company",
                    "Manager",
                )
            ):
                parts.append(f"{tag}: {el.text.strip()}")
    return "\n".join(parts)


def extract_docx(data: bytes, name: str, sha256: str, ocr: OcrConfig, workers: int = 4) -> Document:
    doc = Document(name=name, sha256=sha256, pages=0)  # Word files store no page breaks
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        doc.add("metadata", _metadata(z))

        body = ET.fromstring(_read(z, "word/document.xml"))
        visible, hidden, deleted = _paragraphs(body)
        doc.add("page", "\n".join(visible), label="Document text")
        doc.add("hidden_text", "\n".join(hidden))
        doc.add("old_version", "\n".join(deleted), label="tracked deletions")

        for part in sorted(names):
            for rx, label in _EXTRA_PARTS:
                if rx.fullmatch(part):
                    v, h, d = _paragraphs(ET.fromstring(_read(z, part)))
                    doc.add("page", "\n".join(v), label=label)
                    doc.add("hidden_text", "\n".join(h))
                    doc.add("old_version", "\n".join(d), label="tracked deletions")

        if "word/comments.xml" in names:
            for c in ET.fromstring(_read(z, "word/comments.xml")).iter(f"{W}comment"):
                v, _, _ = _paragraphs(c)
                doc.add("annotation", " ".join(v))
                author = c.get(f"{W}author")
                if author:
                    doc.add("metadata", f"comment author: {author}")

        media = [(n, _read(z, n)) for n in names if n.startswith("word/media/")]

    def run(item):
        media_name, blob = item
        try:
            return media_name, analyze_image(open_image(blob), ocr)
        except Exception:  # noqa: BLE001 - e.g. EMF/WMF drawings Pillow cannot open
            return media_name, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for media_name, res in pool.map(run, media):
            short = media_name.rsplit("/", 1)[-1]
            if res is None:
                doc.warnings.append(f"image {short} could not be analysed")
                continue
            if res.exif:
                doc.add("exif", res.exif, label=short)
            for payload in res.qr:
                doc.add("qr", payload, label=short)
            if res.id_card:
                doc.add("blocked_image", res.text or res.id_card, label=f"{short}: {res.id_card}")
    return doc
