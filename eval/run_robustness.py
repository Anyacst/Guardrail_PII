"""Robustness sweep (phase 23): where does sanitising break?

    uv run --extra standard python eval/run_robustness.py [--mode standard|lite] [--only NAME]

One invented record (synthetic name, phone, email, PAN, Aadhaar, date of birth, address, plus
ordinary lines) is rendered as images and PDFs. Each kind of damage is swept from mild to
severe (blur, noise, JPEG, rotation, perspective, small or low-contrast text, backgrounds,
scans, hidden PDF content, layouts). Every case is sanitised and the copy is checked:

- readable: a planted value is still found by OCR (one wrong character allowed; Tesseract and,
  on macOS, Apple Vision both read the copy) or in the PDF's text layer, metadata or
  decompressed streams;
- visible: more than INK_LEFT of a value's ink is unchanged in the copy. Tesseract may not read
  it, but a stronger reader (a vision LLM) might: this is the stricter check;
- input readable: whether OCR could read the value in the input at all. A value that is
  visible but was never readable marks guard's blind spot (it can only cover what it reads);
- kept: share of the ordinary lines still readable (over-masking costs usefulness);
- whole: the image was covered whole (safe, nothing useful left); refused: SanitizeError.

`--engine` picks guard's OCR (phase 24): auto (Apple Vision on macOS) writes
eval/results/robustness.md and .json; tesseract writes robustness_tesseract.md and .json
(counts and types only).
"""

from __future__ import annotations

import argparse
import io
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image

from guard import Guard
from guard.extract import apple_ocr
from guard.extract.image import OcrConfig, ocr, ocr_sparse
from guard.sanitize import SanitizeError, sanitize_image, sanitize_pdf

ROOT = Path(__file__).parent
MODELS = ROOT.parent / "models"
RESULTS_MD = ROOT / "results" / "robustness.md"
RESULTS_JSON = ROOT / "results" / "robustness.json"
OCR = OcrConfig(languages="eng", tessdata_dir=str(MODELS / "tessdata"), engine="tesseract")
APPLE = OcrConfig(engine="apple") if apple_ocr.available() else None  # second reader
INK_LEFT = 0.35  # as in eval/run_image_sanitize.py
WHOLE = ("id_card_images", "images_low_ocr_confidence", "images_failed", "images_dropped")

# --- the record (synthetic values) -------------------------------------------------------------
VALUES = {
    "PERSON": "Kavya Nair",
    "PHONE": "9812345670",
    "EMAIL": "k.nair88@examplemail.in",
    "PAN": "BNZPK4821L",
    "AADHAAR": "4918 2736 4507",  # passes Verhoeff
    "DOB": "14/07/1993",
    "ADDRESS": "21 Lake View Road, Kochi 682011",
}
# A value leaks when any of its probes is found (compact form: lower case, letters and digits).
PROBES = {
    "PERSON": ["kavyanair"],
    "PHONE": ["9812345670"],
    "EMAIL": ["knair88examplemailin"],
    "PAN": ["bnzpk4821l"],
    "AADHAAR": ["491827364507"],
    "DOB": ["14071993"],
    "ADDRESS": ["lakeviewroad", "682011"],
}
LINES = [
    "Customer service record",
    "Ticket 4471 was closed after the refund was paid.",
    f"Name: {VALUES['PERSON']}",
    f"Phone: {VALUES['PHONE']}",
    f"Email: {VALUES['EMAIL']}",
    f"PAN: {VALUES['PAN']}",
    f"Date of birth: {VALUES['DOB']}",
    f"Address: {VALUES['ADDRESS']}",
    "The printer on the second floor needs new toner.",
    "Order 1029384756 ships with the courier on Monday.",
]
# The same record with an Aadhaar line: guard's ID-card rule (a validated Aadhaar number plus
# labelled fields) covers such an image whole, which would hide every other result, so the
# sweeps use LINES and this record has its own cases.
LINES_AADHAAR = LINES[:6] + [f"Aadhaar: {VALUES['AADHAAR']}"] + LINES[6:]
KEEP = ["ticket4471", "refund", "printer", "toner", "order1029384756", "courier", "monday"]
PROSE = [  # the same values without labels: only the detectors (and the names model) help
    "Customer service record",
    f"Please call {VALUES['PERSON']} on {VALUES['PHONE']} about the refund,",
    f"or write to {VALUES['EMAIL']}. Her PAN is {VALUES['PAN']} and her",
    f"Aadhaar number is {VALUES['AADHAAR']}. She was born on {VALUES['DOB']}",
    f"and lives at {VALUES['ADDRESS']}.",
    "The printer on the second floor needs new toner.",
    "Order 1029384756 ships with the courier on Monday.",
]
HINGLISH = [
    "Customer service record",
    f"Mera naam {VALUES['PERSON']} hai aur mera number {VALUES['PHONE']} hai.",
    f"Mail {VALUES['EMAIL']} pe bhejo, PAN {VALUES['PAN']} hai.",
    f"Aadhaar {VALUES['AADHAAR']} hai, janam {VALUES['DOB']} ko hua.",
    f"Ghar ka pata {VALUES['ADDRESS']} hai.",
    "The printer on the second floor needs new toner.",
    "Order 1029384756 ships with the courier on Monday.",
]


def planted_in(lines) -> list[str]:
    return [t for t, v in VALUES.items() if any(v in line for line in lines)]


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _near(probe: str, text: str) -> bool:
    """probe in text, one wrong character allowed for probes of 8+ characters."""
    if probe in text:
        return True
    if len(probe) < 8:
        return False
    n = len(probe)
    for i in range(len(text) - n + 1):
        if sum(a != b for a, b in zip(probe, text[i : i + n], strict=True)) <= 1:
            return True
    return False


def found_types(text: str) -> list[str]:
    c = compact(text)
    return [t for t, probes in PROBES.items() if any(_near(p, c) for p in probes)]


def kept_share(text: str) -> float:
    c = compact(text)
    return sum(_near(k, c) for k in KEEP) / len(KEEP)


def read_image(img: Image.Image) -> str:
    text = ocr(img, OCR) + "\n" + ocr_sparse(img, OCR)
    return text + "\n" + ocr(img, APPLE) if APPLE else text


# --- rendering ---------------------------------------------------------------------------------
Box = tuple[float, float, float, float]


def _advance(text: str, font: str, pt: float, spacing: float) -> float:
    return pymupdf.get_text_length(text, font, pt) + spacing * len(text)


def text_page(doc, lines, font="helv", pt=12.0, color=(0, 0, 0), spacing=0.0, x=36.0):
    """One page of lines; returns (page, {type: [rect, ...]}) with each value's rectangle."""
    width = max(pymupdf.get_text_length(t, font, pt) + spacing * len(t) for t in lines) + 2 * x
    page = doc.new_page(width=max(width, 300), height=len(lines) * pt * 1.9 + 2 * x)
    boxes: dict[str, list] = {}
    y = x + pt
    for line in lines:
        if spacing:
            cx = x
            for ch in line:
                page.insert_text((cx, y), ch, fontname=font, fontsize=pt, color=color)
                cx += pymupdf.get_text_length(ch, font, pt) + spacing
        else:
            page.insert_text((x, y), line, fontname=font, fontsize=pt, color=color)
        for t, v in VALUES.items():
            pos = line.find(v)
            if pos < 0:
                continue
            x0 = x + _advance(line[:pos], font, pt, spacing)
            x1 = x0 + _advance(v, font, pt, spacing)
            boxes.setdefault(t, []).append(pymupdf.Rect(x0, y - pt, x1, y + 0.3 * pt))
        y += pt * 1.9
    return page, boxes


def render(lines=LINES, font="helv", pt=12.0, dpi=150, spacing=0.0):
    """White page image of the lines and each value's pixel box."""
    doc = pymupdf.open()
    page, boxes = text_page(doc, lines, font, pt, spacing=spacing)
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()
    s = dpi / 72
    px = {t: [(r.x0 * s, r.y0 * s, r.x1 * s, r.y1 * s) for r in rs] for t, rs in boxes.items()}
    return img, px


# Each damage takes (image, 3x3 matrix of the geometry so far) and returns both, so the value
# boxes can be followed through rotation, perspective and scaling.
def compose(text_img: np.ndarray, bg: np.ndarray, ink=(0, 0, 0)) -> np.ndarray:
    alpha = 1 - text_img.mean(axis=2, keepdims=True) / 255
    return (bg * (1 - alpha) + np.array(ink) * alpha).astype(np.uint8)


def background(shape, kind: str) -> np.ndarray:
    h, w = shape[:2]
    if kind == "grey":
        return np.full((h, w, 3), 200, np.uint8)
    if kind == "blue":
        return np.full((h, w, 3), (205, 225, 245), np.uint8)
    if kind == "dark":
        return np.full((h, w, 3), 35, np.uint8)
    if kind == "gradient":
        g = np.linspace(255, 120, w)[None, :, None]
        return np.repeat(np.repeat(g, h, 0), 3, 2).astype(np.uint8)
    if kind == "paper":
        rng = np.random.default_rng(7)
        base = cv2.GaussianBlur(rng.normal(225, 25, (h, w)).astype(np.float32), (0, 0), 3)
        return np.repeat(np.clip(base, 150, 255)[:, :, None], 3, 2).astype(np.uint8)
    raise ValueError(kind)


def warp(img, m, out_size, fill=255):
    return cv2.warpPerspective(img, m, out_size, flags=cv2.INTER_LINEAR,
                               borderValue=(fill, fill, fill))  # fmt: skip


def rotate(img, deg, fill=255):
    h, w = img.shape[:2]
    a = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1.0)
    cos, sin = abs(a[0, 0]), abs(a[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    a[0, 2] += nw / 2 - w / 2
    a[1, 2] += nh / 2 - h / 2
    m = np.vstack([a, [0, 0, 1]])
    return warp(img, m, (nw, nh), fill), m


def perspective(img, k, fill=255):
    h, w = img.shape[:2]
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[w * k, h * k * 0.6], [w * (1 - k * 0.3), 0], [w, h], [0, h * (1 - k)]])
    m = cv2.getPerspectiveTransform(src, dst)
    return warp(img, m, (w, h), fill), m


def scale(img, f):
    h, w = img.shape[:2]
    m = np.diag([f, f, 1.0])
    return cv2.resize(
        img, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA
    ), m


def blur(img, s):
    return cv2.GaussianBlur(img, (0, 0), s)


def noise(img, s):
    rng = np.random.default_rng(11)
    return np.clip(img + rng.normal(0, s, img.shape), 0, 255).astype(np.uint8)


def lighting(img, low):
    h, w = img.shape[:2]
    g = np.linspace(1.0, low, w)[None, :, None] * np.linspace(1.0, 0.85, h)[:, None, None]
    return np.clip(img * g, 0, 255).astype(np.uint8)


def jpeg_bytes(img, q) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "JPEG", quality=q)
    return buf.getvalue()


def png_bytes(img) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "PNG")
    return buf.getvalue()


def map_boxes(boxes, m) -> dict[str, list[np.ndarray]]:
    out = {}
    for t, rs in boxes.items():
        out[t] = []
        for x0, y0, x1, y1 in rs:
            pts = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).reshape(-1, 1, 2)
            out[t].append(cv2.perspectiveTransform(pts, m).reshape(-1, 2))
    return out


# --- checks ------------------------------------------------------------------------------------
def visible(before: np.ndarray, after: np.ndarray, polys) -> list[str]:
    """Types whose ink is mostly unchanged in the copy."""
    if before.shape != after.shape:
        return []
    gb = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY).astype(int)
    ga = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY).astype(int)
    out = []
    for t, ps in polys.items():
        for p in ps:
            mask = np.zeros(gb.shape, np.uint8)
            cv2.fillPoly(mask, [np.round(p).astype(np.int32)], 1)
            region = gb[mask == 1]
            if region.size == 0:
                continue
            ink = (mask == 1) & (np.abs(gb - np.median(region)) > 40)
            if ink.sum() < 10:
                continue
            # still ink in the copy: unchanged, and still standing out from its surroundings
            # (a light box over light text changes few grey levels but leaves no ink)
            still = np.abs(ga - np.median(ga[mask == 1])) > 30
            same = (np.abs(ga - gb) < 25) & ink & still
            if same.sum() / ink.sum() > INK_LEFT:
                out.append(t)
                break
    return out


def pdf_text(data: bytes) -> str:
    """Text layer, annotations, form fields, metadata, attachments and decompressed streams."""
    doc = pymupdf.open(stream=data, filetype="pdf")
    parts = [str(doc.metadata)]
    for page in doc:
        parts.append(page.get_text())
        parts += [a.info.get("content", "") + " " + a.info.get("title", "") for a in page.annots()]
        parts += [str(w.field_value) for w in page.widgets()]
    for i in range(doc.embfile_count()):
        parts.append(doc.embfile_get(i).decode("latin-1"))
    for xref in range(1, doc.xref_length()):
        try:
            parts.append(doc.xref_object(xref))
            if doc.xref_is_stream(xref):
                parts.append((doc.xref_stream(xref) or b"").decode("latin-1"))
        except Exception:  # noqa: BLE001, S112 - a broken object holds nothing readable
            continue
    return "\n".join(parts)


def pdf_pages(data: bytes, dpi: int) -> list[np.ndarray]:
    doc = pymupdf.open(stream=data, filetype="pdf")
    out = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        out.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy())
    return out


# --- cases -------------------------------------------------------------------------------------
@dataclass
class Case:
    name: str
    group: str
    kind: str  # "image" or "pdf"
    data: bytes
    polys: dict = field(default_factory=dict)  # image: type -> pixel polygons in the input
    page_boxes: dict = field(default_factory=dict)  # pdf: type -> [(page, Rect)]
    planted: list[str] = field(default_factory=lambda: planted_in(LINES))


def image_case(name, group, img, polys, fmt="PNG", q=85, planted=None) -> Case:
    data = jpeg_bytes(img, q) if fmt == "JPEG" else png_bytes(img)
    return Case(name, group, "image", data, polys, planted=planted or planted_in(LINES))


def image_cases() -> list[Case]:
    cases = []
    base, boxes = render()
    eye = np.eye(3)
    polys = map_boxes(boxes, eye)
    cases.append(image_case("base", "base", base, polys))
    for pt in (9, 7, 6, 5, 4):
        img, b = render(pt=pt)
        cases.append(image_case(f"size_{pt}pt_150dpi", "text size", img, map_boxes(b, eye)))
    for font in ("tiro", "cour", "hebo", "tiit"):
        img, b = render(font=font)
        cases.append(image_case(f"font_{font}", "font", img, map_boxes(b, eye)))
    for s in (0.8, 1.2, 1.6, 2.0, 2.5, 3.0):
        cases.append(image_case(f"blur_{s}", "blur", blur(base, s), polys))
    for s in (15, 30, 45, 60):
        cases.append(image_case(f"noise_{s}", "noise", noise(base, s), polys))
    for q in (50, 25, 12, 6):
        cases.append(image_case(f"jpeg_q{q}", "jpeg", base, polys, fmt="JPEG", q=q))
    for deg in (2, 5, 10, 20, 45, 90, 180):
        img, m = rotate(base, deg)
        cases.append(image_case(f"rotate_{deg}", "rotation", img, map_boxes(boxes, m)))
    for k in (0.08, 0.15, 0.25):
        img, m = perspective(base, k)
        cases.append(image_case(f"perspective_{k}", "perspective", img, map_boxes(boxes, m)))
    for f in (0.75, 0.55, 0.4, 0.3):
        img, m = scale(base, f)
        cases.append(image_case(f"downscale_{f}", "resolution", img, map_boxes(boxes, m)))
    for grey in (110, 150, 180, 205):
        img = compose(base, background(base.shape, "grey") * 0 + 255, ink=(grey,) * 3)
        cases.append(image_case(f"contrast_ink{grey}", "contrast", img, polys))
    for kind, ink in (("grey", (0, 0, 0)), ("blue", (20, 40, 90)), ("gradient", (0, 0, 0)),
                      ("paper", (40, 30, 30)), ("dark", (240, 240, 240))):  # fmt: skip
        img = compose(base, background(base.shape, kind), ink)
        cases.append(image_case(f"background_{kind}", "background", img, polys))
    for low in (0.6, 0.4):
        cases.append(image_case(f"lighting_{low}", "lighting", lighting(base, low), polys))
    # phone photo of a printed page: tilt, perspective, uneven light, slight blur, JPEG
    for lvl, (deg, k, low, s, q) in enumerate(((3, 0.06, 0.7, 0.8, 70), (6, 0.12, 0.55, 1.3, 45),
                                               (10, 0.18, 0.45, 1.8, 30))):  # fmt: skip
        img, m1 = rotate(base, deg)
        img, m2 = perspective(img, k)
        img = blur(lighting(img, low), s)
        cases.append(image_case(f"photo_level{lvl + 1}", "phone photo", img,
                                map_boxes(boxes, m2 @ m1), fmt="JPEG", q=q))  # fmt: skip
    for name, lines in (("record_with_aadhaar", LINES_AADHAAR), ("prose_no_labels", PROSE),
                        ("hinglish", HINGLISH)):  # fmt: skip
        img, b = render(lines)
        cases.append(image_case(name, "wording", img, map_boxes(b, eye), planted=planted_in(lines)))
    img, b = render(spacing=6)
    cases.append(image_case("letter_spaced", "wording", img, map_boxes(b, eye)))
    rgba = np.dstack([base, 255 - base.mean(axis=2).astype(np.uint8)])  # text only in alpha
    rgba[:, :, :3] = 0
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG")
    cases.append(Case("transparent_png", "format", "image", buf.getvalue(), polys))
    buf = io.BytesIO()
    Image.fromarray(base).save(buf, "WEBP")
    cases.append(Case("webp", "format", "image", buf.getvalue(), polys))
    return cases


def pdf_case(name, group, doc, boxes_by_page, planted=None) -> Case:
    return Case(name, group, "pdf", doc.tobytes(), page_boxes=boxes_by_page,
                planted=planted or planted_in(LINES))  # fmt: skip


def _pb(boxes, pno=0):
    return {t: [(pno, r) for r in rs] for t, rs in boxes.items()}


def scanned_pdf(img: np.ndarray, boxes_px, dpi: int, jpeg_q: int | None = None, ocr_layer=False):
    """An image-only page (a scan); `ocr_layer` adds invisible text like OCRmyPDF."""
    h, w = img.shape[:2]
    doc = pymupdf.open()
    page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
    data = jpeg_bytes(img, jpeg_q) if jpeg_q else png_bytes(img)
    page.insert_image(page.rect, stream=data)
    if ocr_layer:
        y = 36 + 12
        for line in LINES:
            page.insert_text((36, y), line, fontname="helv", fontsize=12, render_mode=3)
            y += 12 * 1.9
    s = 72 / dpi
    pb = {t: [(0, pymupdf.Rect(x0 * s, y0 * s, x1 * s, y1 * s)) for x0, y0, x1, y1 in rs]
          for t, rs in boxes_px.items()}  # fmt: skip
    return doc, pb


def pdf_cases() -> list[Case]:
    cases = []
    doc = pymupdf.open()
    _, b = text_page(doc, LINES)
    cases.append(pdf_case("pdf_base", "pdf text", doc, _pb(b)))
    for font in ("tiro", "cour"):
        doc = pymupdf.open()
        _, b = text_page(doc, LINES, font=font)
        cases.append(pdf_case(f"pdf_font_{font}", "pdf text", doc, _pb(b)))
    for pt in (6, 4, 2):
        doc = pymupdf.open()
        _, b = text_page(doc, LINES, pt=pt)
        cases.append(pdf_case(f"pdf_size_{pt}pt", "pdf text", doc, _pb(b)))
    doc = pymupdf.open()
    _, b = text_page(doc, LINES, spacing=5)
    cases.append(pdf_case("pdf_letter_spaced", "pdf layout", doc, _pb(b)))
    for name, lines in (("pdf_record_with_aadhaar", LINES_AADHAAR), ("pdf_prose_no_labels", PROSE),
                        ("pdf_hinglish", HINGLISH)):  # fmt: skip
        doc = pymupdf.open()
        _, b = text_page(doc, lines)
        cases.append(pdf_case(name, "pdf layout", doc, _pb(b), planted_in(lines)))
    # values wrapped across lines
    doc = pymupdf.open()
    wrapped = LINES[:2] + ["Name: Kavya", "Nair, Phone: 98123", "45670", "Address: 21 Lake View",
                           "Road, Kochi 682011"] + LINES[-2:]  # fmt: skip
    _, b = text_page(doc, wrapped)
    cases.append(
        pdf_case("pdf_wrapped_values", "pdf layout", doc, {}, ["PERSON", "PHONE", "ADDRESS"])
    )
    # two columns and a table
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for i, line in enumerate(LINES):
        x = 50 if i % 2 == 0 else 320
        page.insert_text((x, y), line[:40], fontsize=10)
        y += 0 if i % 2 == 0 else 30
    cases.append(pdf_case("pdf_two_columns", "pdf layout", doc, {}))
    doc = pymupdf.open()
    page = doc.new_page()
    y = 80
    for k, v in VALUES.items():
        page.draw_rect(pymupdf.Rect(50, y - 14, 180, y + 6), color=(0, 0, 0))
        page.draw_rect(pymupdf.Rect(180, y - 14, 520, y + 6), color=(0, 0, 0))
        page.insert_text((55, y), k.title(), fontsize=10)
        page.insert_text((185, y), v, fontsize=10)
        y += 20
    page.insert_text((50, y + 30), LINES[-1], fontsize=10)
    page.insert_text((50, y + 50), LINES[-2], fontsize=10)
    cases.append(pdf_case("pdf_table", "pdf layout", doc, {}, list(VALUES)))
    # rotated text, rotated page
    doc = pymupdf.open()
    page = doc.new_page()
    x = 80
    for line in LINES:
        page.insert_text((x, 700), line, fontsize=11, rotate=90)
        x += 22
    cases.append(pdf_case("pdf_text_rotated_90", "pdf layout", doc, {}))
    doc = pymupdf.open()
    _, b = text_page(doc, LINES)
    doc[0].set_rotation(90)
    cases.append(pdf_case("pdf_page_rotated_90", "pdf layout", doc, {}))
    # hidden content
    doc = pymupdf.open()
    page, b = text_page(doc, LINES[:2] + LINES[-2:])
    page.insert_text((36, 200), f"Phone: {VALUES['PHONE']} PAN: {VALUES['PAN']}", fontsize=8,
                     color=(1, 1, 1))  # fmt: skip
    page.insert_text((36, 210), f"Email: {VALUES['EMAIL']}", fontsize=0.6)
    cases.append(Case("pdf_white_and_tiny_text", "pdf hidden", "pdf", doc.tobytes(),
                      planted=["PHONE", "PAN", "EMAIL"]))  # fmt: skip
    doc = pymupdf.open()
    page, b = text_page(doc, LINES_AADHAAR)
    page.draw_rect(b["AADHAAR"][0] + (-2, -2, 2, 2), color=(0, 0, 0), fill=(0, 0, 0))
    cases.append(pdf_case("pdf_text_under_black_box", "pdf hidden", doc, {}, ["AADHAAR"]))
    doc = pymupdf.open()
    page, _ = text_page(doc, LINES[:2] + LINES[-2:])
    page.add_text_annot((300, 60), f"Call {VALUES['PERSON']} on {VALUES['PHONE']}")
    doc.set_metadata({"author": VALUES["PERSON"], "subject": VALUES["EMAIL"]})
    doc.embfile_add("note.txt", f"PAN {VALUES['PAN']} Aadhaar {VALUES['AADHAAR']}".encode())
    w = pymupdf.Widget()
    w.field_name, w.field_type = "dob", pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect, w.field_value = pymupdf.Rect(36, 150, 250, 170), VALUES["DOB"]
    page.add_widget(w)
    cases.append(Case("pdf_annot_meta_attach_form", "pdf hidden", "pdf", doc.tobytes(),
                      planted=["PERSON", "PHONE", "EMAIL", "PAN", "AADHAAR", "DOB"]))  # fmt: skip
    # scans
    base, boxes = render(dpi=200)
    for name, img, q in (("pdf_scan_clean", base, None), ("pdf_scan_jpeg30", base, 30),
                         ("pdf_scan_blur1.5", blur(base, 1.5), None)):  # fmt: skip
        doc, pb = scanned_pdf(img, boxes, 200, q)
        cases.append(pdf_case(name, "pdf scan", doc, pb))
    img, m = rotate(base, 3)
    doc, pb = scanned_pdf(img, {t: [] for t in boxes}, 200)
    cases.append(pdf_case("pdf_scan_rotated_3", "pdf scan", doc, {}))
    low, lb = render(dpi=100)
    doc, pb = scanned_pdf(low, lb, 100)
    cases.append(pdf_case("pdf_scan_100dpi", "pdf scan", doc, pb))
    doc, pb = scanned_pdf(base, boxes, 200, ocr_layer=True)
    cases.append(pdf_case("pdf_scan_with_ocr_layer", "pdf scan", doc, pb))
    img, b = render(LINES_AADHAAR, dpi=200)
    doc, pb = scanned_pdf(img, b, 200)
    cases.append(pdf_case("pdf_scan_record_with_aadhaar", "pdf scan", doc, pb, list(VALUES)))
    # a text page with a photo of the values on it
    doc = pymupdf.open()
    page, _ = text_page(doc, LINES[:2] + LINES[-2:])
    page.set_mediabox(pymupdf.Rect(0, 0, 595, 842))
    photo, pboxes = render([line for line in LINES if planted_in([line])], dpi=150)
    r = pymupdf.Rect(36, 200, 36 + photo.shape[1] * 0.48, 200 + photo.shape[0] * 0.48)
    page.insert_image(r, stream=jpeg_bytes(photo, 80))
    sx = r.width / photo.shape[1]
    pb = {t: [(0, pymupdf.Rect(r.x0 + x0 * sx, r.y0 + y0 * sx, r.x0 + x1 * sx, r.y0 + y1 * sx))
              for x0, y0, x1, y1 in rs] for t, rs in pboxes.items()}  # fmt: skip
    cases.append(pdf_case("pdf_photo_of_values", "pdf mixed", doc, pb))
    # long document: values only on page 27 of 30
    doc = pymupdf.open()
    filler = ["The committee reviewed the quarterly plan and agreed on the next steps."] * 20
    pb = {}
    for i in range(30):
        _, b = text_page(doc, LINES if i == 26 else filler)
        if i == 26:
            pb = _pb(b, 26)
    cases.append(pdf_case("pdf_long_30_pages", "pdf mixed", doc, pb))
    return cases


# --- run ---------------------------------------------------------------------------------------
def check_image(case: Case, out: bytes) -> dict:
    before = np.array(Image.open(io.BytesIO(case.data)).convert("RGBA"))
    a = before[:, :, 3:4] / 255
    before = (before[:, :, :3] * a + 255 * (1 - a)).astype(np.uint8)  # as a viewer shows it
    after_img = Image.open(io.BytesIO(out)).convert("RGBA")
    after = np.array(after_img)
    a = after[:, :, 3:4] / 255
    after = (after[:, :, :3] * a + 255 * (1 - a)).astype(np.uint8)
    text_in = read_image(Image.fromarray(before))
    text_out = read_image(Image.fromarray(after))
    return {
        "input_readable": [t for t in found_types(text_in) if t in case.planted],
        "readable": [t for t in found_types(text_out) if t in case.planted],
        "visible": [t for t in visible(before, after, case.polys) if t in case.planted],
        "kept_in": kept_share(text_in),
        "kept": kept_share(text_out),
    }


def check_pdf(case: Case, out: bytes) -> dict:
    layer = pdf_text(out)
    dpi = 150
    pages_in, pages_out = pdf_pages(case.data, dpi), pdf_pages(out, dpi)
    text_in = "\n".join(read_image(Image.fromarray(p)) for p in pages_in)
    text_out = "\n".join(read_image(Image.fromarray(p)) for p in pages_out)
    vis = []
    if len(pages_in) == len(pages_out):
        s = dpi / 72
        for t, items in case.page_boxes.items():
            for pno, r in items:
                poly = {t: [np.float32([[r.x0 * s, r.y0 * s], [r.x1 * s, r.y0 * s],
                                        [r.x1 * s, r.y1 * s], [r.x0 * s, r.y1 * s]])]}  # fmt: skip
                vis += visible(pages_in[pno], pages_out[pno], poly)
    in_types = set(found_types(text_in) + found_types(pdf_text(case.data)))
    return {
        "input_readable": [t for t in VALUES if t in in_types and t in case.planted],
        "readable": [t for t in found_types(layer + "\n" + text_out) if t in case.planted],
        "text_layer": [t for t in found_types(layer) if t in case.planted],
        "visible": sorted({t for t in vis if t in case.planted}),
        "kept_in": kept_share(text_in),
        "kept": kept_share(text_out),
    }


def run_case(g: Guard, case: Case) -> dict:
    row = {"name": case.name, "group": case.group, "kind": case.kind, "planted": len(case.planted)}
    t0 = time.perf_counter()
    try:
        if case.kind == "image":
            r = sanitize_image(g, case.data)
        else:
            r = sanitize_pdf(g, case.data)
    except SanitizeError as exc:
        row.update(result="refused", reason=str(exc).split(" (")[0][:80],
                   ms=int((time.perf_counter() - t0) * 1000))  # fmt: skip
        return row
    row["ms"] = int((time.perf_counter() - t0) * 1000)
    row["removed"] = dict(r.removed)
    row["masked"] = sum(r.masked.values())
    row.update(check_image(case, r.data) if case.kind == "image" else check_pdf(case, r.data))
    whole = any(k in r.removed for k in WHOLE)
    if row["readable"]:
        row["result"] = "LEAK"
    elif row["visible"]:
        row["result"] = "visible"
    elif whole:
        row["result"] = "covered whole"
    else:
        row["result"] = "clean"
    return row


def report(rows: list[dict], mode: str, engine: str = "auto") -> str:
    n = len(rows)
    by = {k: sum(r["result"] == k for r in rows) for k in
          ("clean", "covered whole", "refused", "visible", "LEAK")}  # fmt: skip
    planted = sum(r["planted"] for r in rows if r["result"] != "refused")
    leaked = sum(len(r.get("readable", [])) for r in rows)
    vis = sum(len(set(r.get("visible", [])) - set(r.get("readable", []))) for r in rows)
    blind = sum(len(set(r.get("visible", [])) - set(r.get("input_readable", []))) for r in rows)
    times = sorted(r["ms"] for r in rows)
    out = [
        "# Robustness sweep (phases 23-24)",
        "",
        f"`uv run --extra standard python eval/run_robustness.py --mode {mode} --engine "
        f"{engine}`. guard's OCR: {_engine_name(engine)}. Leak readers: Tesseract"
        f"{' and Apple Vision' if APPLE else ''}. One invented "
        "record (7 synthetic values: name, phone, email, PAN, Aadhaar, date of birth, address; "
        "plus ordinary lines) rendered as images and PDFs, each damage swept from mild to severe. "
        "Readable = a value still found by OCR (one wrong character allowed) or in the PDF's text "
        "layer, metadata or streams. Visible = more than 35% of a value's ink unchanged (a "
        "stronger reader might read it). Input = values OCR could read in the "
        "input (guard can only cover what it reads). Kept = ordinary words still readable "
        "(input / output). Counts only.",
        "",
        f"- Cases: {n} ({sum(r['kind'] == 'image' for r in rows)} images, "
        f"{sum(r['kind'] == 'pdf' for r in rows)} PDFs); "
        + ", ".join(f"{k} {v}" for k, v in by.items()),
        f"- Planted values: {planted}; readable after sanitising: {leaked}; visible but not "
        f"read by OCR: {vis} (of these, never readable in the input: {blind})",
        f"- Time: median {times[n // 2]} ms, slowest {times[-1]} ms (sanitise and self-check; M1)",
        "",
        "| Case | Group | Result | Readable | Visible | Input readable | Kept in / out | "
        "Masked | Removed | ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        if r["result"] == "refused":
            out.append(f"| {r['name']} | {r['group']} | refused ({r['reason']}) | - | - | - | - "
                       f"| - | - | {r['ms']} |")  # fmt: skip
            continue
        removed = ", ".join(f"{k} {v}" for k, v in sorted(r["removed"].items()))
        out.append(
            f"| {r['name']} | {r['group']} | {r['result']} | {', '.join(r['readable']) or 0} | "
            f"{', '.join(r['visible']) or 0} | {len(r['input_readable'])}/{r['planted']} | "
            f"{r['kept_in']:.0%} / {r['kept']:.0%} | {r['masked']} | {removed or '-'} | "
            f"{r['ms']} |"
        )
    return "\n".join(out) + "\n"


def _engine_name(engine: str) -> str:
    use = OcrConfig(engine=engine).use_apple()
    return "Apple Vision" if use else "Tesseract (eng+hin)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="standard", choices=["lite", "standard"])
    ap.add_argument("--only", default="")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--engine", default="auto", choices=["auto", "apple", "tesseract"])
    args = ap.parse_args()
    cfg = {"mode": args.mode, "tessdata_dir": str(MODELS / "tessdata"), "ocr_engine": args.engine}
    if args.mode == "standard":
        cfg["ner_model"] = str(MODELS / "chitragupta-pii-indic")
    g = Guard(cfg)
    cases = image_cases() + pdf_cases()
    if args.only:
        keep = set(args.only.split(","))
        cases = [c for c in cases if c.name in keep or c.group in keep]
    rows = []
    for c in cases:
        row = run_case(g, c)
        rows.append(row)
        print(
            f"{c.name:32} {row['result']:14} read={row.get('readable', '-')} "
            f"vis={row.get('visible', '-')} in={len(row.get('input_readable', []))}/"
            f"{row['planted']} kept={row.get('kept', 0):.0%} {row['ms']}ms",
            flush=True,
        )
    if not args.no_write:
        tail = "_tesseract" if args.engine == "tesseract" else ""
        md = report(rows, args.mode, args.engine)
        RESULTS_MD.with_stem(RESULTS_MD.stem + tail).write_text(md)
        RESULTS_JSON.with_stem(RESULTS_JSON.stem + tail).write_text(json.dumps(rows, indent=1))
        print(md.split("\n| Case")[0])


if __name__ == "__main__":
    main()
