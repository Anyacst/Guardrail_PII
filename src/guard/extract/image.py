"""Images: OCR (English + Hindi), QR codes, EXIF, and ID-card detection.

An image that looks like an identity document (Aadhaar, PAN, voter ID, passport, licence) is
blocked whole (scored by the `guard.extract.idcard` templates): OCR can miss the photo,
signature and QR payload, so masking its text is not enough. Its text is extracted only to
report what was blocked, and never sent.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import ExifTags, Image


@dataclass(slots=True)
class OcrConfig:
    languages: str = "eng+hin"
    tessdata_dir: str | None = None

    def resolved_languages(self) -> str:
        """Drop languages whose data files are missing instead of failing."""
        import pytesseract

        cfg = f'--tessdata-dir "{self.tessdata_dir}"' if self.tessdata_dir else ""
        have = set(pytesseract.get_languages(config=cfg))
        wanted = [lang for lang in self.languages.split("+") if lang in have]
        return "+".join(wanted) or "eng"

    def tesseract_config(self) -> str:
        return f'--tessdata-dir "{self.tessdata_dir}"' if self.tessdata_dir else ""


@dataclass(slots=True)
class ImageResult:
    text: str = ""
    qr: list[str] = field(default_factory=list)
    exif: str = ""
    id_card: str | None = None  # why it was blocked, or None


def ocr(image: Image.Image, config: OcrConfig) -> str:
    import pytesseract

    return pytesseract.image_to_string(
        image.convert("RGB"), lang=config.resolved_languages(), config=config.tesseract_config()
    )


def read_qr(image: Image.Image) -> list[str]:
    """Decode QR codes. Several OpenCV calls are tried: the multi-code decoder sometimes
    finds a code but returns it empty, which the single-code decoder reads fine."""
    import cv2
    import numpy as np

    arr = np.array(image.convert("RGB"))
    det = cv2.QRCodeDetector()
    found: list[str] = []
    ok, payloads, _, _ = det.detectAndDecodeMulti(arr)
    if ok:
        found = [p for p in payloads if p]
    if not found:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        for candidate in (arr, binary):
            text = det.detectAndDecode(candidate)[0]
            if text:
                found = [text]
                break
    return found


_GPS_TAG = 34853


def read_exif(image: Image.Image) -> str:
    exif = image.getexif()
    if not exif:
        return ""
    parts = []
    for tag, value in exif.items():
        name = ExifTags.TAGS.get(tag, str(tag))
        if tag == _GPS_TAG or name in ("Make", "Model", "DateTime", "Artist", "Software"):
            parts.append(f"{name}: {value}")
    gps = exif.get_ifd(_GPS_TAG)
    if gps:
        named = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps.items()}
        parts.append(
            f"GPS: {named.get('GPSLatitude')} {named.get('GPSLatitudeRef', '')}, "
            f"{named.get('GPSLongitude')} {named.get('GPSLongitudeRef', '')}"
        )
    return "\n".join(parts)


def id_card_reason(
    text: str,
    qr: list[str],
    size: tuple[int, int] | None = None,
    faces: int | None = None,
) -> str | None:
    """Why this image counts as a government ID (medium or high band), or None.

    Scored by the templates in `id_templates/` (see `guard.extract.idcard`). The reason names
    the document type and the kinds of evidence found, never the values."""
    from guard.extract.idcard import classify

    match = classify(text, qr, size=size, faces=faces)
    if match is None or not match.is_id:
        return None
    return f"{match.label} ({', '.join(dict.fromkeys(match.evidence))})"


def analyze_image(image: Image.Image, config: OcrConfig, do_ocr: bool = True) -> ImageResult:
    res = ImageResult()
    res.exif = read_exif(image)
    res.qr = read_qr(image)
    if do_ocr:
        res.text = ocr(image, config)
    res.id_card = id_card_reason(res.text, res.qr, size=image.size)
    return res


def open_image(data: bytes | str | Path) -> Image.Image:
    img = Image.open(io.BytesIO(data) if isinstance(data, bytes) else data)
    img.load()
    return img
