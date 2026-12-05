"""Sanitised image (JPG, PNG): a new image file with personal data covered, same format.

Works with the core install (Pillow, OpenCV, Tesseract); no PyMuPDF.

Steps:
1. Open; apply the EXIF orientation first, so boxes land where a viewer shows the text.
2. Check the image (`scan_image`): QR codes, OCR words, ID-card score, faces (YuNet).
3. Cover: a detected government ID, a failed check, the `drop` policy, low OCR confidence
   (handwriting, tiny or blurry text) or (without a face model) any image of 64 px or more is
   covered whole. Otherwise QR codes become `[QR]`, faces `[FACE]`, and each value found in
   the OCR words becomes a solid box with its placeholder (`<PHONE_1>`). The label rule also
   covers the rest of the line after "Name:", "Phone:", "DOB:", "Address:" and similar labels.
   Never blur or pixelate: both can be reversed.
4. Write a new file from the pixels alone: EXIF (with GPS and the embedded thumbnail, a small
   copy of the original), XMP, comments and PNG text chunks are dropped. The ICC colour profile
   is kept.
5. Self-check: re-open the output, check it has no metadata, OCR it, scan the text (regex
   detectors and every value already in the vault), look for QR codes, an ID card and faces.
   Any hit raises SanitizeError: no file is returned. A QR code that decodes always counts; one
   found but not decodable is ignored only where it overlaps a box guard drew (OpenCV can
   mistake rows of placeholder boxes for a code).

Restore the LLM's reply with `guard.check_reply(reply, session=result.session)`.
"""

from __future__ import annotations

import hashlib
import io
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont, ImageOps

from guard.extract.image import flatten, id_card_reason
from guard.sanitize.common import (
    FACE_MIN_IMAGE_PX,
    SanitizeError,
    SanitizeOptions,
    check_options,
    load_face_detector,
    low_confidence,
    mask_word_groups,
    ocr_config,
    text_leaks,
)
from guard.sanitize.images import Box, Word, find_qr, ocr_words, scan_image, words_to_text

if TYPE_CHECKING:
    from guard.sdk import Guard

FORMATS = {"JPEG": "JPEG", "MPO": "JPEG", "PNG": "PNG"}  # MPO: phone JPEG with extra frames
LIGHT = (224, 224, 224)  # box behind a placeholder
DARK = (38, 38, 38)  # box over a face, QR code, ID card or dropped image
JPEG_QUALITY = 92


@dataclass(slots=True)
class SanitizedImage:
    data: bytes
    session: str  # vault session holding the placeholders; pass it to check_reply
    sha256: str  # of the input file
    format: str  # "JPEG" or "PNG", same as the input
    size: tuple[int, int]
    masked: dict[str, int] = field(default_factory=dict)  # placeholders drawn, by type
    removed: dict[str, int] = field(default_factory=dict)  # what was removed, counts only
    warnings: list[str] = field(default_factory=list)  # e.g. possible prompt injection

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_bytes(self.data)
        return path


def _open(data: bytes) -> tuple[Image.Image, str, Counter]:
    removed: Counter = Counter()
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError as exc:
        raise SanitizeError("image too large") from exc
    except Exception as exc:
        raise SanitizeError(f"not a readable image ({type(exc).__name__})") from exc
    fmt = FORMATS.get(img.format or "")
    if fmt is None:
        raise SanitizeError(f"unsupported image format: {img.format or 'unknown'} (JPG or PNG)")
    if getattr(img, "n_frames", 1) > 1:
        removed["extra_frames"] += img.n_frames - 1  # only the first frame is kept
    exif = img.getexif()
    if exif:
        removed["exif"] += 1
        if exif.get_ifd(0x8825):  # GPS
            removed["gps"] += 1
    info = img.info
    if "xmp" in info or "XML:com.adobe.xmp" in info:
        removed["xmp"] += 1
    if info.get("comment"):
        removed["comments"] += 1
    text_chunks = [k for k in getattr(img, "text", {}) if k != "XML:com.adobe.xmp"]
    if text_chunks:
        removed["text_chunks"] += len(text_chunks)
    return img, fmt, removed


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=max(8, size))
    except TypeError:  # pragma: no cover - Pillow without FreeType
        return ImageFont.load_default()


def _fill(draw: ImageDraw.ImageDraw, box: Box, label: str, fill, color) -> None:
    """Solid box; the label is drawn inside it, as large as fits."""
    x0, y0, x1, y1 = box
    draw.rectangle(box, fill=fill)
    if not label:
        return
    w, h = x1 - x0, y1 - y0
    size = max(8, int(h * 0.7))
    while True:
        font = _font(size)
        left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
        if right - left <= w - 4 or size <= 8:
            break
        size -= 1
    tx = x0 + max(2, (w - (right - left)) // 2) - left
    ty = y0 + (h - (bottom - top)) // 2 - top
    draw.text((tx, ty), label, fill=color, font=font)


def _merge(boxes: list[Box]) -> list[Box]:
    """Join word boxes on the same line into one box per run."""
    out: list[list[int]] = []
    for b in sorted(boxes, key=lambda b: (b[1], b[0])):
        if out:
            last = out[-1]
            h = last[3] - last[1]
            same_line = abs((last[1] + last[3]) / 2 - (b[1] + b[3]) / 2) < max(2, h / 2)
            if same_line and b[0] - last[2] < max(4, h * 1.5):
                last[:] = [min(last[0], b[0]), min(last[1], b[1]), max(last[2], b[2]),
                           max(last[3], b[3])]  # fmt: skip
                continue
        out.append(list(b))
    return [tuple(b) for b in out]  # type: ignore[misc]


def _pad(box: Box, size: tuple[int, int], fraction: float = 0.15) -> Box:
    """A little larger than the OCR box, so no edge of a letter is left showing."""
    x0, y0, x1, y1 = box
    p = max(2, int((y1 - y0) * fraction))
    return (max(0, x0 - p), max(0, y0 - p), min(size[0] - 1, x1 + p), min(size[1] - 1, y1 + p))


def _encode(img: Image.Image, fmt: str, icc: bytes | None) -> bytes:
    """A new file from the pixels alone: no EXIF, XMP, comments or text chunks."""
    clean = Image.frombytes(img.mode, img.size, img.tobytes())
    buf = io.BytesIO()
    kwargs = {"icc_profile": icc} if icc else {}
    if fmt == "JPEG":
        clean.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY, **kwargs)
    else:
        clean.save(buf, "PNG", **kwargs)
    return buf.getvalue()


def sanitize_image(
    guard: Guard,
    data: bytes | str | Path,
    session: str | None = None,
    options: SanitizeOptions | None = None,
) -> SanitizedImage:
    """Return a copy of the JPG or PNG with personal data covered (see module docstring).

    Raises GuardBlocked if policy blocks a value, SanitizeError if the image cannot be cleaned
    safely (unsupported, unreadable, or personal data still found in the self-check)."""
    opts = options or SanitizeOptions()
    check_options(guard, opts)
    if not isinstance(data, bytes):
        data = Path(data).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    session = session or f"img:{sha}"
    ocr = ocr_config(guard, opts)
    faces = load_face_detector(opts)

    original, fmt, removed = _open(data)
    icc = original.info.get("icc_profile")
    img = ImageOps.exif_transpose(original) or original
    # Guard reads the image as a viewer shows it (transparency over white), so text or a QR
    # code drawn only in the alpha channel is seen. A PNG keeps its alpha channel, but its
    # colour channels become that flattened view: an app that ignores alpha sees exactly the
    # pixels guard checked, and nothing stays hidden under transparent pixels.
    rgb = flatten(img)
    alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    if alpha and fmt == "PNG":
        work = rgb.convert("RGBA")
        work.putalpha(img.convert("RGBA").getchannel("A"))
    else:
        work = rgb.copy()
    masked: Counter = Counter()
    warnings: list[str] = []

    whole = None
    if opts.images == "drop":
        whole = ("[IMAGE]", "images_dropped")
        res = None
    else:
        res = scan_image(rgb, ocr, faces)
        if res.error:
            whole = ("[IMAGE]", "images_failed")
        elif res.id_card:
            whole = ("[ID CARD]", "id_card_images")
        elif opts.low_conf_fallback and low_confidence(res.words):
            whole = ("[IMAGE]", "images_low_ocr_confidence")
        elif faces is None and min(rgb.size) >= FACE_MIN_IMAGE_PX:
            whole = ("[IMAGE]", "images_dropped_no_face_model")

    draw = ImageDraw.Draw(work)
    drawn: list[Box] = []
    if whole:
        _fill(draw, (0, 0, work.width - 1, work.height - 1), whole[0], DARK, (255, 255, 255))
        removed[whole[1]] += 1
    else:
        assert res is not None
        for b in res.qr_boxes:
            drawn.append(_pad(b, work.size, 0))
            _fill(draw, drawn[-1], "[QR]", DARK, (255, 255, 255))
            removed["qr_codes"] += 1
        for b in res.faces:
            drawn.append(_pad(b, work.size, 0))
            _fill(draw, drawn[-1], "[FACE]", DARK, (255, 255, 255))
            removed["faces"] += 1
        groups = mask_word_groups(guard, session, res.words, masked, opts.label_rule, warnings)
        for idx, name, rule in groups:
            label = name
            for b in _merge([res.words[i].box for i in idx]):
                drawn.append(_pad(b, work.size))
                _fill(draw, drawn[-1], label, LIGHT, (0, 0, 0))
                label = ""
            removed["image_text_values"] += 1
            if rule == "label":
                removed["label_rule_values"] += 1

    out = _encode(work, fmt, icc)
    leaks = _self_check(guard, session, out, ocr, faces, bool(whole), drawn)
    if leaks:
        raise SanitizeError("personal data still found after sanitising", leaks)
    return SanitizedImage(
        data=out,
        session=session,
        sha256=sha,
        format=fmt,
        size=work.size,
        masked=dict(masked),
        removed=dict(+removed),
        warnings=warnings,
    )


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _self_check(
    guard, session, out: bytes, ocr, faces, covered_whole: bool, drawn: list[Box]
) -> Counter:
    leaks: Counter = Counter()
    img = Image.open(io.BytesIO(out))
    img.load()
    if img.getexif():
        leaks["exif"] += 1
    if any(k in img.info for k in ("xmp", "XML:com.adobe.xmp", "comment")):
        leaks["metadata"] += 1
    if getattr(img, "text", None):
        leaks["text_chunks"] += 1
    rgb = flatten(img)
    payloads, boxes = find_qr(rgb)
    if payloads:
        leaks["qr_codes"] += len(payloads)
    else:
        leaks["qr_codes"] += sum(not any(_overlaps(b, d) for d in drawn) for b in boxes)
    words: list[Word] = ocr_words(rgb, ocr)
    text = words_to_text(words)[0]
    leaks += text_leaks(guard, session, [("image_text", text)])
    if not covered_whole:
        if id_card_reason(text, payloads, size=rgb.size):
            leaks["id_card"] += 1
        if faces is not None:
            leaks["faces"] += len(faces.detect(rgb))
    return +leaks
