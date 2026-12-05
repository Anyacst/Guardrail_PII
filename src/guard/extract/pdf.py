"""PDF extraction: the text a reader sees, plus everything hidden in the file.

Visible: page text (scanned pages through OCR), filled form fields, comments, attachments.
Hidden (reported, never sent): metadata, white / tiny / off-page text, text under filled
black boxes (a "fake redaction"), older saved versions, EXIF and QR codes in images, and
text inside images that look like identity documents (those images are blocked).
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pdfplumber
from pypdf import PdfReader

from guard.extract.document import Document
from guard.extract.image import ImageResult, OcrConfig, analyze_image, open_image

Progress = Callable[[str, int, int], None]  # (stage, done, total)

MIN_TEXT_CHARS = 20  # a page with less text than this and an image is treated as scanned


def _is_white(color) -> bool:
    if color is None:
        return False
    c = tuple(color) if isinstance(color, (list, tuple)) else (color,)
    if not all(isinstance(v, (int, float)) for v in c):  # a pattern name such as "P0"
        return False
    if len(c) == 1:
        return c[0] >= 0.95
    if len(c) == 3:
        return all(v >= 0.95 for v in c)
    if len(c) == 4:  # CMYK: no ink
        return all(v <= 0.05 for v in c)
    return False


def _is_dark(color) -> bool:
    if color is None:
        return False
    c = tuple(color) if isinstance(color, (list, tuple)) else (color,)
    if not all(isinstance(v, (int, float)) for v in c):  # a pattern name such as "P0"
        return False
    if len(c) == 1:
        return c[0] <= 0.2
    if len(c) == 3:
        return all(v <= 0.2 for v in c)
    if len(c) == 4:
        return c[3] >= 0.8
    return False


def _char_key(x0: float, y0: float, text: str) -> tuple:
    return (round(x0, 1), round(y0, 1), text)


def _painted_over(page) -> set[tuple]:
    """Characters with a filled shape or an image drawn after them, on top: a box of any
    colour (a white box is a common fake redaction) or a picture hides the text below it.
    Uses drawing order from the page's content stream, so text written on top of a filled
    table cell stays visible."""
    from pdfminer.layout import LTChar, LTContainer, LTCurve, LTImage

    seq: list = []

    def walk(objs) -> None:
        for o in objs:
            if isinstance(o, LTChar):
                seq.append(("c", o))
            elif isinstance(o, LTImage) or (isinstance(o, LTCurve) and o.fill):
                if o.width >= 3 and o.height >= 3:  # thin lines and borders hide nothing
                    seq.append(("s", o))
            if isinstance(o, LTContainer) and not isinstance(o, LTChar):
                walk(o)

    try:
        walk(page.layout)
    except Exception:  # noqa: BLE001 - layout problems: fall back to the colour rules only
        return set()
    if not any(kind == "s" for kind, _ in seq):
        return set()
    covered: set[tuple] = set()
    shapes_after: list = []  # shapes later in the stream, built walking backwards
    for kind, o in reversed(seq):
        if kind == "s":
            shapes_after.append(o)
            continue
        cx, cy = (o.x0 + o.x1) / 2, (o.y0 + o.y1) / 2
        if any(s.x0 <= cx <= s.x1 and s.y0 <= cy <= s.y1 for s in shapes_after):
            covered.add(_char_key(o.x0, o.y0, o.get_text()))
    return covered


def _char_state(ch: dict, page, boxes: list[dict], painted: set[tuple] = frozenset()) -> str:
    """'visible', 'hidden' (white, tiny or off-page) or 'covered' (under a dark filled box,
    or under any shape or image drawn on top of it)."""
    if _is_white(ch.get("non_stroking_color")) or ch.get("size", 10) < 1.5:
        return "hidden"
    if ch["x1"] < 0 or ch["x0"] > page.width or ch["bottom"] < 0 or ch["top"] > page.height:
        return "hidden"
    cx, cy = (ch["x0"] + ch["x1"]) / 2, (ch["top"] + ch["bottom"]) / 2
    for b in boxes:
        if b["x0"] <= cx <= b["x1"] and b["top"] <= cy <= b["bottom"]:
            return "covered"
    if painted and _char_key(ch["x0"], ch["y0"], ch["text"]) in painted:
        return "covered"
    return "visible"


def _page_text(page, keep: str, painted: set[tuple] | None = None) -> str:
    boxes = [r for r in page.rects if r.get("fill") and _is_dark(r.get("non_stroking_color"))]
    painted = _painted_over(page) if painted is None else painted

    def want(obj) -> bool:
        return obj.get("object_type") != "char" or _char_state(obj, page, boxes, painted) == keep

    return _directed_text(page.filter(want))


# Sideways text: pdfplumber reads every rotated character top to bottom, so text running bottom
# to top came out reversed ("1029384756" as "6574839201", a phone number to the detectors).
# Each character's matrix says which way it runs: b > 0 bottom to top, b < 0 top to bottom.
_SIDEWAYS = ((1, "btt", "ltr"), (-1, "ttb", "rtl"))


def _turn(obj) -> int:
    m = obj.get("matrix") or (1, 0, 0, 1, 0, 0)
    return 1 if m[1] > 0 else -1


def _directed_text(page) -> str:
    def upright(obj) -> bool:
        return obj.get("object_type") != "char" or obj.get("upright", True)

    parts = [page.filter(upright).extract_text() or ""]
    if any(not c.get("upright", True) for c in page.chars):
        for sign, char_dir, line_dir in _SIDEWAYS:
            side = page.filter(lambda o, s=sign: not upright(o) and _turn(o) == s)
            if side.chars:
                parts.append(
                    side.extract_text(char_dir_rotated=char_dir, line_dir_rotated=line_dir) or ""
                )
    return "\n".join(p for p in parts if p)


def _old_versions(data: bytes, current: str) -> list[str]:
    """Text from earlier saved versions (incremental updates) that is no longer in the file."""
    ends = [m.end() for m in re.finditer(rb"%%EOF", data)]
    current_lines = {line.strip() for line in current.splitlines() if line.strip()}
    found: list[str] = []
    for end in ends[:-1]:
        try:
            old = PdfReader(io.BytesIO(data[:end]))
            text = "\n".join(p.extract_text() or "" for p in old.pages)
        except Exception:  # noqa: BLE001 - a damaged older revision is skipped, not fatal
            continue
        gone = [
            ln.strip() for ln in text.splitlines() if ln.strip() and ln.strip() not in current_lines
        ]
        if gone:
            found.append("\n".join(gone))
    return found


def _metadata(reader: PdfReader) -> str:
    parts = []
    for key, value in (reader.metadata or {}).items():
        if value:
            parts.append(f"{str(key).lstrip('/')}: {value}")
    try:
        xmp = reader.xmp_metadata
        if xmp is not None:
            for attr in ("dc_creator", "dc_title", "dc_description", "pdf_keywords"):
                val = getattr(xmp, attr, None)
                if val:
                    parts.append(f"xmp {attr}: {val}")
    except Exception:  # noqa: BLE001 - malformed XMP is skipped
        pass
    return "\n".join(parts)


def _add_image_result(doc: Document, res: ImageResult, page: int | None, where: str) -> None:
    if res.exif:
        doc.add("exif", res.exif, page, where)
    for payload in res.qr:
        doc.add("qr", payload, page, where)
    if res.id_card:
        doc.add("blocked_image", res.text or res.id_card, page, f"{where}: {res.id_card}")


def extract_pdf(
    data: bytes,
    name: str,
    sha256: str,
    ocr: OcrConfig,
    workers: int = 4,
    progress: Progress | None = None,
    depth: int = 0,
) -> Document:
    doc = Document(name=name, sha256=sha256)
    reader = PdfReader(io.BytesIO(data))
    doc.pages = len(reader.pages)
    doc.add("metadata", _metadata(reader))

    scanned: list[tuple[int, object]] = []  # (page number, PIL image) to OCR
    images: list[tuple[int, str, bytes]] = []
    visible_all: list[str] = []

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            painted = _painted_over(page)
            visible = _page_text(page, "visible", painted)
            doc.add("hidden_text", _page_text(page, "hidden", painted), i)
            doc.add("covered_text", _page_text(page, "covered", painted), i)
            if len(visible.strip()) < MIN_TEXT_CHARS and page.images:
                scanned.append((i, page.to_image(resolution=300).original))
            else:
                doc.add("page", visible, i)
                visible_all.append(visible)
                try:
                    for img in reader.pages[i - 1].images:
                        images.append((i, img.name, img.data))
                except Exception:  # noqa: BLE001 - an unreadable image is reported, not fatal
                    doc.warnings.append(f"page {i}: could not read an embedded image")
            if progress:
                progress("read", i, doc.pages)

    # Scanned pages: OCR in parallel (Tesseract runs as a separate process per call).
    def run_scan(item):
        page_no, img = item
        return page_no, analyze_image(img, ocr)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (page_no, res) in enumerate(pool.map(run_scan, scanned), start=1):
            if res.id_card:
                _add_image_result(doc, res, page_no, f"page {page_no}")
                doc.add("ocr", f"[ID document image removed: {res.id_card}]", page_no)
            else:
                doc.add("ocr", res.text, page_no)
                _add_image_result(doc, res, page_no, f"page {page_no}")
            if progress:
                progress("ocr", n, len(scanned))

    # Images embedded in text pages: QR, EXIF, ID-card check (OCR only to detect ID cards).
    def run_img(item):
        page_no, img_name, blob = item
        try:
            return page_no, img_name, analyze_image(open_image(blob), ocr)
        except Exception:  # noqa: BLE001
            return page_no, img_name, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for page_no, img_name, res in pool.map(run_img, images):
            if res is None:
                doc.warnings.append(f"page {page_no}: image {img_name} could not be analysed")
            else:
                _add_image_result(doc, res, page_no, f"page {page_no} image {img_name}")

    # Comments and form fields.
    for i, page in enumerate(reader.pages, start=1):
        for annot in page.get("/Annots") or []:
            a = annot.get_object()
            if a.get("/Subtype") in ("/Widget", "/Link"):
                continue
            text = " ".join(str(a.get(k, "")) for k in ("/T", "/Contents") if a.get(k))
            doc.add("annotation", text, i)
    for fname, fld in (reader.get_fields() or {}).items():
        value = fld.get("/V")
        if value not in (None, "", "/Off"):
            doc.add("form", str(value), None, str(fname))

    # Older saved versions and attachments.
    for old in _old_versions(data, "\n".join(visible_all)):
        doc.add("old_version", old)
    if depth < 2:
        from guard.extract.loader import UnsupportedFile, extract_bytes

        for att_name, blobs in (reader.attachments or {}).items():
            for blob in blobs:
                try:
                    sub = extract_bytes(blob, att_name, ocr, workers, depth=depth + 1)
                except UnsupportedFile:
                    # Not readable, so not sent; reported so the user knows it was skipped.
                    doc.warnings.append(f"attachment {att_name} not read (unsupported type)")
                    continue
                doc.add("attachment", sub.llm_text(), None, att_name)
                for s in sub.segments:
                    if not s.visible:
                        doc.segments.append(s)
                doc.warnings += sub.warnings
    return doc
