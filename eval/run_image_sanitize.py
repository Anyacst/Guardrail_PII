"""Measure the standalone image sanitiser on synthetic images (phases 16-17).

    uv run python eval/run_image_sanitize.py

Sets, all synthetic, lite mode (no names model):
- everyday: 10 images (receipts, letters, screenshots, forms) with planted values of the regex
  types (Aadhaar, PAN, phone, email, card, UPI, IFSC, GSTIN); JPEGs carry EXIF GPS and a
  comment;
- labelled: names, dates of birth and addresses after labels ("Name:", "S/O", "Address -"),
  which lite mode cannot detect: the label rule (phase 17) must cover them;
- hard A and hard B: tiny text, blur and handwriting-style fonts (macOS fonts; missing ones
  are skipped): the values must be boxed, or the image covered whole when OCR is unsure.
  A tunes the low-OCR-confidence share (sweep below), B (other text and sizes) is reported;
- cards: the 16 SPECIMEN ID cards of phase 15 (`eval/data/idcards/`), covered whole.

A planted value leaks when it is still readable by OCR in the output, or when more than
INK_LEFT of its ink (dark pixels where it was drawn) is unchanged in the output (a placeholder
drawn over it covers less than that). Metadata left in the file also counts. An image covered
whole has no leaks; a SanitizeError counts as blocked (safe, no file). The sweep reruns the
images with the fallback off and reports, per share, the leaks left and the clean images
(everyday, labelled) that would be covered whole.
"""

from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from guard import Guard
from guard.core.rail import Action
from guard.detect.validators import gstin_check_char
from guard.extract import apple_ocr
from guard.extract.image import OcrConfig, ocr
from guard.sanitize import SanitizeError, SanitizeOptions, common, sanitize_image
from guard.sanitize.images import ocr_words

ROOT = Path(__file__).parent
CARDS = ROOT / "data" / "idcards"
RESULTS_MD = ROOT / "results" / "image_sanitize.md"
RESULTS_JSON = ROOT / "results" / "image_sanitize.json"
ENGINE = "auto"
TESSDATA = ROOT.parent / "models" / "tessdata"
FACE_MODEL = ROOT.parent / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"
FONTS = [
    Path("/System/Library/Fonts/Supplemental") / f
    for f in ("Bradley Hand Bold.ttf", "SnellRoundhand.ttc", "Zapfino.ttf", "Savoye LET.ttc",
              "Apple Chancery.ttf", "Chalkduster.ttf")
] + [Path("/System/Library/Fonts") / f for f in ("Noteworthy.ttc", "MarkerFelt.ttc")]  # fmt: skip
INK_LEFT = 0.35
WHOLE = ("id_card_images", "images_low_ocr_confidence", "images_failed", "images_dropped")

AADHAAR = "4918 2736 4507"  # passes Verhoeff, synthetic
CARD = "4111 1111 1111 1111"  # Luhn test number
GSTIN = "27ABCPE1234F1Z" + gstin_check_char("27ABCPE1234F1Z")  # valid check character

Box = tuple[int, int, int, int]


def _image(lines, planted, size=(1000, 560), bg="white", font=None, blur=0.0):
    """Draw text lines; return (image, [(value, box)]) with the pixel box of every planted
    value. `lines` holds (text, px) pairs; `font` (a path) replaces Pillow's default font."""
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    boxes: list[tuple[str, Box]] = []
    y = 30
    for text, px in lines:
        f = ImageFont.truetype(str(font), px) if font else ImageFont.load_default(size=px)
        d.text((40, y), text, fill="black", font=f)
        for value in planted:
            pos = text.find(value)
            if pos >= 0:
                x0 = 40 + d.textlength(text[:pos], font=f)
                _, top, _, bottom = d.textbbox((40, y), text, font=f)
                boxes.append((value, (int(x0), top, int(x0 + d.textlength(value, font=f)), bottom)))
        y += int(px * (2.2 if font else 1.8))
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    return img, boxes


def everyday() -> dict:
    return {
        "receipt": (["Product Delivery Receipt", "PAN: ABCPE1234F", "Phone: 9876543210",
                     "Order: Laptop  Total 54,000"], ["ABCPE1234F", "9876543210"], {}, "PNG"),
        "letter": (["To the Branch Manager", f"My Aadhaar number is {AADHAAR}.",
                    "Please reply to priya.test@example.com", "or call +91 98765 43210."],
                   [AADHAAR, "priya.test@example.com", "+91 98765 43210"], {}, "JPEG"),
        "payment_screenshot": (["Payment successful", "Paid to teststore@okicici",
                                "From priya@okhdfcbank", "UPI Ref 412345678901"],
                               ["teststore@okicici", "priya@okhdfcbank"],
                               {"size": (720, 1280)}, "PNG"),
        "bank_slip": (["Deposit slip", "IFSC: HDFC0001234", f"Card: {CARD}", "Amount: 12,500"],
                      ["HDFC0001234", CARD], {}, "JPEG"),
        "gst_invoice": (["TAX INVOICE", f"GSTIN: {GSTIN}", "Contact: 8765432109",
                         "Item: Printer paper x 10"], [GSTIN, "8765432109"], {}, "PNG"),
        "small_text": (["Visitor register", "Phone 9123456780  Pass 14",
                        "Phone 9988776655  Pass 15"], ["9123456780", "9988776655"],
                       {"size": (700, 300), "px": 18}, "PNG"),
        "large_text": (["CALL 7012345678", "ABCPE1234F"], ["7012345678", "ABCPE1234F"],
                       {"size": (1100, 360), "px": 64}, "JPEG"),
        "form": (["Application form", "Email: test.user@example.org", "Mobile: 6123456789",
                  f"Aadhaar: {AADHAAR}", "PAN: ABCPE1234F"],
                 ["test.user@example.org", "6123456789", AADHAAR, "ABCPE1234F"],
                 {"size": (1000, 640)}, "PNG"),
        "grey_background": (["Notice board", "Contact 9876501234 for keys"], ["9876501234"],
                            {"bg": (205, 205, 205)}, "JPEG"),
        "no_pii": (["Quarterly sales went up by 12 percent", "Team meeting at 4 pm"], [], {},
                   "PNG"),
    }  # fmt: skip


LABELLED_FORM = [
    "Patient record",
    "Name: Priya Sharma",
    "Father's Name: Ramesh Kumar Verma",
    "DOB: 12/03/1994",
    "Address: 14 Test Lane, Sample Nagar, Pune",
]
LABELLED_VALUES = ["Priya Sharma", "Ramesh Kumar Verma", "12/03/1994",
                   "14 Test Lane, Sample Nagar, Pune"]  # fmt: skip


def labelled() -> dict:
    return {
        "patient_record": (LABELLED_FORM, LABELLED_VALUES, {"size": (1000, 600)}, "PNG"),
        "relation_label": (["Certificate", "Anil Verma S/O Suresh Verma", "Village Test"],
                           ["Suresh Verma"], {}, "PNG"),
        "dash_separator": (["Name - Kavita Joshi", "Mobile - 98765 01234"],
                           ["Kavita Joshi", "98765 01234"], {}, "JPEG"),
        "two_labels_one_line": (["Customer Name: Rohan Gupta   Phone: 9123456780"],
                                ["Rohan Gupta", "9123456780"], {"size": (1100, 200)}, "PNG"),
        "address_with_pin": (["Delivery to", "Address: 22 Example Road, Jaipur 302001"],
                             ["22 Example Road, Jaipur 302001"], {}, "PNG"),
        "lowercase_labels": (["name: meena iyer", "date of birth: 01/01/1990"],
                             ["meena iyer", "01/01/1990"], {}, "PNG"),
        "value_on_next_line": (["Name", "Sunita Rao", "Phone", "9012345678"],
                               ["Sunita Rao", "9012345678"], {}, "PNG"),
    }  # fmt: skip


ADMISSION_FORM = [
    "Admission form",
    "Student Name: Arjun Mehta",
    "Mother's Name: Lata Mehta",
    "Date of Birth: 05/11/2001",
    "Address: 9 Sample Street, Test Colony, Nagpur",
    "Mobile: 9123456780  Email: arjun.test@example.com",
]
ADMISSION_VALUES = ["Arjun Mehta", "Lata Mehta", "05/11/2001",
                    "9 Sample Street, Test Colony, Nagpur", "9123456780",
                    "arjun.test@example.com"]  # fmt: skip


def hard(variant: str) -> dict:
    if variant == "A":
        form = LABELLED_FORM + ["Phone: 9876543210  PAN: ABCPE1234F"]
        values = LABELLED_VALUES + ["9876543210", "ABCPE1234F"]
        tiny, blurs, px = ((12, (460, 160)), (10, (400, 130)), (9, (360, 120))), (2, 3), 34
    else:
        form, values = ADMISSION_FORM, ADMISSION_VALUES
        tiny, blurs, px = ((11, (440, 150)), (10, (420, 140)), (9, (380, 125))), (2.5, 3.5), 32
    out = {}
    for size_px, size in tiny:
        out[f"tiny_{size_px}px"] = (form, values, {"size": size, "px": size_px}, "PNG")
    for blur in blurs:
        out[f"blur_{blur}"] = (form, values, {"size": (1100, 720), "blur": blur}, "PNG")
    for font in FONTS:
        if font.is_file():
            name = "font_" + font.stem.split()[0].lower()
            out[name] = (form, values, {"size": (1300, 900), "font": font, "px": px}, "PNG")
    return out


SWEEP = (0.1, 0.15, 0.2, 0.25, 0.3, 0.4)
GROUPS = ("everyday", "labelled", "hard A", "hard B", "cards")


def read_all(img: Image.Image, cfg: OcrConfig) -> str:
    """The copy as Tesseract and (on macOS) Apple Vision read it: a value either reads leaks."""
    text = ocr(img, OcrConfig(cfg.languages, cfg.tessdata_dir, "tesseract"))
    return text + "\n" + ocr(img, OcrConfig(engine="apple")) if apple_ocr.available() else text


def unsure_stats(data: bytes, cfg) -> tuple[int, int]:
    """(unsure words, content words) of the input, as `common.low_confidence` counts them."""
    words = ocr_words(Image.open(io.BytesIO(data)).convert("RGB"), cfg)
    content = [w for w in words if sum(c.isalnum() for c in w.text) >= 2]
    return sum(w.conf < common.LOW_WORD_CONF for w in content), len(content)


def build(spec) -> tuple[bytes, list[tuple[str, Box]]]:
    lines, planted, kw, fmt = spec
    kw = dict(kw)
    px = kw.pop("px", 30)
    img, boxes = _image([(t, px) for t in lines], planted, **kw)
    buf = io.BytesIO()
    if fmt == "JPEG":
        exif = Image.Exif()
        exif.get_ifd(0x8825).update({1: "N", 2: (28.0, 36.0, 0.0)})  # GPS
        img.save(buf, "JPEG", quality=95, exif=exif, comment=b"synthetic")
    else:
        img.save(buf, "PNG")
    return buf.getvalue(), boxes


def _squash(s: str) -> str:
    return re.sub(r"[\s\-,./]", "", s).lower()


def _metadata_left(data: bytes) -> int:
    img = Image.open(io.BytesIO(data))
    keys = ("xmp", "XML:com.adobe.xmp", "comment")
    return int(bool(img.getexif())) + int(any(k in img.info for k in keys))


def ink_left(before: bytes, after: bytes, box: Box) -> float:
    """Share of the value's ink (dark pixels) still unchanged in the output."""
    a = np.asarray(Image.open(io.BytesIO(before)).convert("L"), dtype=np.int16)
    b = np.asarray(Image.open(io.BytesIO(after)).convert("L"), dtype=np.int16)
    x0, y0, x1, y1 = box
    a, b = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    ink = a < 128
    if not ink.any():
        return 0.0
    return float((ink & (np.abs(a - b) < 40)).sum() / ink.sum())


def run_one(
    guard, cfg, group, name, data, planted, is_card=False, fallback=True, labels=True
) -> dict:
    t = time.perf_counter()
    row = {"group": group, "name": name, "planted": len(planted), "leaks": 0, "leaked": []}
    opts = SanitizeOptions(
        face_model=str(FACE_MODEL), low_conf_fallback=fallback, label_rule=labels
    )
    try:
        # One session per variant: the vault sweep must not reuse values from another run.
        session = f"{group}:{name}:fallback={fallback}:labels={labels}"
        r = sanitize_image(guard, data, session=session, options=opts)
    except SanitizeError as exc:
        row.update(ms=(time.perf_counter() - t) * 1000, outcome="blocked",
                   reason=str(exc).split(" (")[0])  # fmt: skip
        return row
    ms = (time.perf_counter() - t) * 1000
    whole = next((k for k in WHOLE if r.removed.get(k)), None)
    seen = read_all(Image.open(io.BytesIO(r.data)), cfg)
    flat = _squash(seen)
    leaked = []
    if not whole:
        for value, box in planted:
            left = ink_left(data, r.data, box)
            if _squash(value) in flat or left > INK_LEFT:
                leaked.append(f"{value[:4]}... ({left:.0%} ink)")  # counts and a prefix only
    if is_card and not whole:
        found = guard.scan(seen, f"check:{name}", source="document")
        leaked += ["card value"] * len(found.entities(Action.MASK) + found.entities(Action.BLOCK))
    row.update(
        ms=ms, outcome=f"covered whole ({whole})" if whole else "boxed",
        leaks=len(leaked) + _metadata_left(r.data), leaked=leaked,
        masked=sum(r.masked.values()), label_rule=r.removed.get("label_rule_values", 0),
    )  # fmt: skip
    return row


def main() -> None:
    global RESULTS_MD, RESULTS_JSON, ENGINE
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="auto", choices=["auto", "apple", "tesseract"])
    ENGINE = ap.parse_args().engine
    if ENGINE == "tesseract":
        RESULTS_MD = RESULTS_MD.with_stem("image_sanitize_tesseract")
        RESULTS_JSON = RESULTS_JSON.with_stem("image_sanitize_tesseract")
    tess = str(TESSDATA) if TESSDATA.exists() else None
    guard = Guard({"mode": "lite", "tessdata_dir": tess, "ocr_engine": ENGINE})
    cfg = OcrConfig(tessdata_dir=tess, engine=ENGINE)
    rows, sweep_rows, base_rows = [], [], []
    sets = (("everyday", everyday()), ("labelled", labelled()), ("hard A", hard("A")),
            ("hard B", hard("B")))  # fmt: skip
    for group, specs in sets:
        for name, spec in specs.items():
            data, planted = build(spec)
            rows.append(run_one(guard, cfg, group, name, data, planted))
            off = run_one(guard, cfg, group, name, data, planted, fallback=False)
            off["unsure"], off["content"] = unsure_stats(data, cfg)
            sweep_rows.append(off)
            base = run_one(guard, cfg, group, name, data, planted, fallback=False, labels=False)
            base_rows.append(base)
    manifest = json.loads((CARDS / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest:
        if item["expected"]:
            data = (CARDS / item["file"]).read_bytes()
            rows.append(run_one(guard, cfg, "cards", item["file"], data, [], is_card=True))
    write_results(rows, sweep_rows, base_rows)
    print(RESULTS_MD.read_text(encoding="utf-8"))


def sweep_lines(sweep_rows: list[dict]) -> list[str]:
    lines = [
        "",
        f"## Low-OCR-confidence sweep (word confidence < {common.LOW_WORD_CONF}, "
        f"at least {common.LOW_CONF_MIN_WORDS} unsure words)",
        "",
        "Leaks left with the fallback at each share of unsure words; clean images = everyday "
        "and labelled images that would be covered whole.",
        "",
        "| share | hard A leaks | hard B leaks | clean images covered whole |",
        "| --- | --- | --- | --- |",
    ]
    for share in SWEEP:

        def covered(r, share=share):
            return r["unsure"] >= common.LOW_CONF_MIN_WORDS and r["unsure"] >= share * max(
                r["content"], 1
            )

        cells = []
        for group in ("hard A", "hard B"):
            cells.append(sum(r["leaks"] for r in sweep_rows if r["group"] == group
                             and not covered(r)))  # fmt: skip
        clean = [r for r in sweep_rows if r["group"] in ("everyday", "labelled")]
        lines.append(f"| {share:g} | {cells[0]} | {cells[1]} | {sum(map(covered, clean))}/"
                     f"{len(clean)} |")  # fmt: skip
    return lines


def write_results(rows: list[dict], sweep_rows: list[dict], base_rows: list[dict]) -> None:
    ms = sorted(r["ms"] for r in rows)
    lines = [
        "# Standalone image sanitiser (phases 16-17)",
        "",
        "Synthetic images, lite mode (no names model), YuNet face model. guard's OCR: "
        f"{'Apple Vision' if OcrConfig(engine=ENGINE).use_apple() else 'Tesseract eng+hin'} "
        f"(`--engine {ENGINE}`). Generated by `eval/run_image_sanitize.py`.",
        f"A value leaks if OCR (Tesseract{', Apple Vision' if apple_ocr.available() else ''}) "
        f"still reads it or more than {INK_LEFT:.0%} of its ink is left.",
        "",
        "## Summary",
        "",
        "| Set | Images | Planted values | Leaks | Covered whole | Label rule values "
        "| Leaks, phase 16 behaviour (both rules off) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for group in GROUPS:
        sub = [r for r in rows if r["group"] == group]
        whole = sum(r["outcome"].startswith("covered whole") for r in sub)
        base = [r for r in base_rows if r["group"] == group]
        base_leaks = sum(r["leaks"] for r in base) if base else "-"
        lines.append(
            f"| {group} | {len(sub)} | {sum(r['planted'] for r in sub)} "
            f"| {sum(r['leaks'] for r in sub)} | {whole} | "
            f"{sum(r.get('label_rule', 0) for r in sub)} | {base_leaks} |"
        )
    lines += sweep_lines(sweep_rows)
    lines += [
        "",
        f"Speed: median {ms[len(ms) // 2]:.0f} ms per image, slowest {ms[-1]:.0f} ms "
        "(sanitise and self-check; M1).",
        "",
        "## Per image",
        "",
        "| Set | Image | Outcome | Planted | Masked | Label rule | Leaks | ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        outcome = r["outcome"] + (f" ({r['reason']})" if r.get("reason") else "")
        if r["leaked"]:
            outcome += ": " + "; ".join(r["leaked"])
        lines.append(f"| {r['group']} | {r['name']} | {outcome} | {r['planted']} "
                     f"| {r.get('masked', '-')} | {r.get('label_rule', '-')} | {r['leaks']} "
                     f"| {r['ms']:.0f} |")  # fmt: skip
    lines.append("")
    RESULTS_MD.write_text("\n".join(lines), encoding="utf-8")
    data = {"rows": rows, "sweep_rows": sweep_rows, "phase16_rows": base_rows}
    RESULTS_JSON.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
