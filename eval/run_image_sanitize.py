"""Measure the standalone image sanitiser on synthetic images (phase 16).

    uv run python eval/run_image_sanitize.py

Two sets, all synthetic:
- 10 everyday images (receipts, letters, screenshots, forms) drawn here with Pillow, each with
  planted values of the regex types (Aadhaar, PAN, phone, email, card, UPI, IFSC, ...), some
  saved as JPEG with EXIF GPS and a comment;
- the 16 SPECIMEN ID cards of phase 15 (`eval/data/idcards/`, blur 0), which must be covered
  whole.

A leak is a planted value (digits or letters compared without spaces) still readable by OCR in
the output, any metadata left in the file, or, for a card not covered whole, any value the
regex detectors find in the output. A SanitizeError counts as blocked: safe, no file returned.
Lite mode: names are not planted (no names model; the phase 17 label rule covers them).
"""

from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from guard import Guard
from guard.core.rail import Action
from guard.detect.validators import gstin_check_char
from guard.extract.image import OcrConfig, ocr
from guard.sanitize import SanitizeError, SanitizeOptions, sanitize_image

ROOT = Path(__file__).parent
CARDS = ROOT / "data" / "idcards"
RESULTS_MD = ROOT / "results" / "image_sanitize.md"
RESULTS_JSON = ROOT / "results" / "image_sanitize.json"
TESSDATA = ROOT.parent / "models" / "tessdata"
FACE_MODEL = ROOT.parent / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"

AADHAAR = "4918 2736 4507"  # passes Verhoeff, synthetic
CARD = "4111 1111 1111 1111"  # Luhn test number
GSTIN = "27ABCPE1234F1Z" + gstin_check_char("27ABCPE1234F1Z")  # valid check character


def _image(lines: list[tuple[str, int]], size=(1000, 560), bg="white") -> Image.Image:
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    y = 30
    for text, px in lines:
        d.text((40, y), text, fill="black", font=ImageFont.load_default(size=px))
        y += int(px * 1.8)
    return img


def everyday() -> dict[str, tuple[Image.Image, str, list[str]]]:
    """name -> (image, format, planted values)."""
    return {
        "receipt": (
            _image(
                [
                    ("Product Delivery Receipt", 34),
                    ("PAN: ABCPE1234F", 30),
                    ("Phone: 9876543210", 30),
                    ("Order: Laptop  Total 54,000", 30),
                ]
            ),
            "PNG",
            ["ABCPE1234F", "9876543210"],
        ),
        "letter": (
            _image(
                [
                    ("To the Branch Manager", 28),
                    (f"My Aadhaar number is {AADHAAR}.", 28),
                    ("Please reply to priya.test@example.com", 28),
                    ("or call +91 98765 43210.", 28),
                ]
            ),
            "JPEG",
            [AADHAAR, "priya.test@example.com", "9876543210"],
        ),
        "payment_screenshot": (
            _image(
                [
                    ("Payment successful", 36),
                    ("Paid to teststore@okicici", 28),
                    ("From priya@okhdfcbank", 28),
                    ("UPI Ref 412345678901", 28),
                ],
                size=(720, 1280),
            ),
            "PNG",
            ["teststore@okicici", "priya@okhdfcbank"],
        ),
        "bank_slip": (
            _image(
                [
                    ("Deposit slip", 32),
                    ("IFSC: HDFC0001234", 28),
                    (f"Card: {CARD}", 28),
                    ("Amount: 12,500", 28),
                ]
            ),
            "JPEG",
            ["HDFC0001234", CARD],
        ),
        "gst_invoice": (
            _image(
                [
                    ("TAX INVOICE", 36),
                    (f"GSTIN: {GSTIN}", 28),
                    ("Contact: 8765432109", 28),
                    ("Item: Printer paper x 10", 28),
                ]
            ),
            "PNG",
            [GSTIN, "8765432109"],
        ),
        "small_text": (
            _image(
                [
                    ("Visitor register", 22),
                    ("Phone 9123456780  Pass 14", 18),
                    ("Phone 9988776655  Pass 15", 18),
                ],
                size=(700, 300),
            ),
            "PNG",
            ["9123456780", "9988776655"],
        ),
        "large_text": (
            _image([("CALL 7012345678", 64), ("ABCPE1234F", 64)], size=(1100, 360)),
            "JPEG",
            ["7012345678", "ABCPE1234F"],
        ),
        "form": (
            _image(
                [
                    ("Application form", 32),
                    ("Email: test.user@example.org", 26),
                    ("Mobile: 6123456789", 26),
                    (f"Aadhaar: {AADHAAR}", 26),
                    ("PAN: ABCPE1234F", 26),
                ],
                size=(1000, 640),
            ),
            "PNG",
            ["test.user@example.org", "6123456789", AADHAAR, "ABCPE1234F"],
        ),
        "grey_background": (
            _image([("Notice board", 32), ("Contact 9876501234 for keys", 28)], bg=(205, 205, 205)),
            "JPEG",
            ["9876501234"],
        ),
        "no_pii": (
            _image([("Quarterly sales went up by 12 percent", 30), ("Team meeting at 4 pm", 30)]),
            "PNG",
            [],
        ),
    }


def _encode(img: Image.Image, fmt: str) -> bytes:
    buf = io.BytesIO()
    if fmt == "JPEG":
        exif = Image.Exif()
        exif.get_ifd(0x8825).update({1: "N", 2: (28.0, 36.0, 0.0)})  # GPS
        img.save(buf, "JPEG", quality=95, exif=exif, comment=b"synthetic")
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


def _squash(s: str) -> str:
    return re.sub(r"[\s\-]", "", s).lower()


def _metadata_left(data: bytes) -> int:
    img = Image.open(io.BytesIO(data))
    keys = ("xmp", "XML:com.adobe.xmp", "comment")
    return int(bool(img.getexif())) + int(any(k in img.info for k in keys))


def run_one(guard, cfg, name, data, planted, is_card) -> dict:
    t = time.perf_counter()
    row = {"name": name, "card": is_card, "planted": len(planted)}
    try:
        r = sanitize_image(guard, data, options=SanitizeOptions(face_model=str(FACE_MODEL)))
    except SanitizeError as exc:
        row.update(ms=(time.perf_counter() - t) * 1000, outcome="blocked", leaks=0,
                   reason=str(exc).split(" (")[0])  # fmt: skip
        return row
    ms = (time.perf_counter() - t) * 1000
    seen = ocr(Image.open(io.BytesIO(r.data)), cfg)
    flat = _squash(seen)
    leaks = sum(_squash(v) in flat for v in planted) + _metadata_left(r.data)
    whole = bool(r.removed.get("id_card_images"))
    if is_card and not whole:
        found = guard.scan(seen, f"check:{name}", source="document")
        leaks += len(found.entities(Action.MASK) + found.entities(Action.BLOCK))
    row.update(ms=ms, outcome="covered whole" if whole else "boxed", leaks=leaks,
               masked=sum(r.masked.values()), removed=r.removed)  # fmt: skip
    return row


def main() -> None:
    tess = str(TESSDATA) if TESSDATA.exists() else None
    guard = Guard({"mode": "lite", "tessdata_dir": tess})
    cfg = OcrConfig(tessdata_dir=tess)
    rows = []
    for name, (img, fmt, planted) in everyday().items():
        rows.append(run_one(guard, cfg, name, _encode(img, fmt), planted, False))
    manifest = json.loads((CARDS / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest:
        if item["expected"]:
            data = (CARDS / item["file"]).read_bytes()
            rows.append(run_one(guard, cfg, item["file"], data, [], True))
    write_results(rows)
    print(RESULTS_MD.read_text(encoding="utf-8"))


def write_results(rows: list[dict]) -> None:
    every = [r for r in rows if not r["card"]]
    cards = [r for r in rows if r["card"]]
    planted = sum(r["planted"] for r in every)
    leaks_every = sum(r["leaks"] for r in every)
    leaks_cards = sum(r["leaks"] for r in cards)
    whole = sum(r["outcome"] == "covered whole" for r in cards)
    ms = sorted(r["ms"] for r in rows)
    lines = [
        "# Standalone image sanitiser (phase 16)",
        "",
        "Synthetic images, lite mode, YuNet face model, OCR `eng+hin`. "
        "Generated by `eval/run_image_sanitize.py`.",
        "",
        "## Summary",
        "",
        "| Set | Images | Result |",
        "| --- | --- | --- |",
        f"| Everyday images | {len(every)} | {leaks_every} leaks of {planted} planted values "
        f"(plus metadata) |",
        f"| SPECIMEN ID cards | {len(cards)} | {whole}/{len(cards)} covered whole; "
        f"{leaks_cards} leaks |",
        "",
        f"Speed: median {ms[len(ms) // 2]:.0f} ms per image, slowest {ms[-1]:.0f} ms "
        "(sanitise and self-check; M1).",
        "",
        "## Per image",
        "",
        "| Image | Outcome | Planted | Masked | Leaks | ms |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        masked = r.get("masked", "-")
        outcome = r["outcome"] + (f" ({r['reason']})" if r.get("reason") else "")
        lines.append(f"| {r['name']} | {outcome} | {r['planted']} | {masked} | {r['leaks']} "
                     f"| {r['ms']:.0f} |")  # fmt: skip
    lines.append("")
    RESULTS_MD.write_text("\n".join(lines), encoding="utf-8")
    RESULTS_JSON.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
