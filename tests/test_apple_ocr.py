"""Phase 24: Apple Vision OCR engine. Synthetic data only; skipped off macOS or without the
apple-ocr extra (except the engine-choice tests)."""

import io
import os
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from guard import Guard
from guard.extract import apple_ocr
from guard.extract.image import OcrConfig, ocr
from guard.sanitize import SanitizeOptions, sanitize_image
from guard.sanitize import common as sanitize_common
from guard.sanitize.images import ocr_words

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}
PAN, PHONE = "ABCPE1234F", "9876543210"
LINES = ["Service record for the second floor", f"PAN: {PAN}", f"Phone: {PHONE}",
         "The printer needs new toner today"]  # fmt: skip
needs_vision = pytest.mark.skipif(
    not apple_ocr.available() or os.environ.get("GUARD_TEST_OCR") == "tesseract",
    reason="needs Apple Vision",
)


class NoFaces:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def detect(self, image, max_side=1280):
        return []


@pytest.fixture
def opts(monkeypatch, tmp_path):
    model = tmp_path / "face.onnx"
    model.write_bytes(b"fake")
    monkeypatch.setattr(sanitize_common, "FaceDetector", NoFaces)
    return SanitizeOptions(face_model=str(model))


def text_image(lines=LINES, px=30, size=(900, 300)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((30, 30 + 2 * px * i), line, fill="black", font=ImageFont.load_default(size=px))
    return img


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_apple_engine_without_vision_fails_instead_of_switching(monkeypatch):
    monkeypatch.setattr(apple_ocr, "available", lambda: False)
    assert OcrConfig(engine="auto").use_apple() is False
    assert OcrConfig(engine="tesseract").use_apple() is False
    with pytest.raises(RuntimeError, match="apple-ocr"):
        OcrConfig(engine="apple").use_apple()


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
def test_tesseract_engine_skips_vision(monkeypatch):
    def boom(image):
        raise AssertionError("Vision used")

    monkeypatch.setattr(apple_ocr, "read_lines", boom)
    words = ocr_words(text_image(), OcrConfig(tessdata_dir=CFG.get("tessdata_dir"),
                                              engine="tesseract"))  # fmt: skip
    assert PAN in " ".join(w.text for w in words)


@needs_vision
def test_words_have_boxes_in_image_pixels():
    words = ocr_words(text_image(), OcrConfig(engine="apple"))
    pan = next(w for w in words if w.text == PAN)
    x0, y0, x1, y1 = pan.box
    assert 80 < x0 < 200 and 80 < y0 < 110 and x1 - x0 > 120 and 20 < y1 - y0 < 50
    assert all(w.conf == 95.0 for w in words)


@needs_vision
def test_hindi_is_read_in_devanagari():
    img = Image.open(Path(__file__).parent / "fixtures" / "hindi_letter_scan.png")
    text = ocr(img, OcrConfig(engine="apple"))
    assert "प्रिया शर्मा" in text and "9876543210" in text and "4918 2736 4507" in text


@needs_vision
def test_turned_text_is_boxed_without_covering_the_image(opts):
    """45 degrees: Tesseract read no value and the image was covered whole."""
    img = text_image().rotate(45, expand=True, fillcolor="white")
    r = sanitize_image(Guard({**CFG, "ocr_engine": "apple"}), png(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1
    assert "images_low_ocr_confidence" not in r.removed


@needs_vision
def test_tiny_text_is_unsure(opts):
    """Vision reads 9 px text with confidence 1.0 but wrong digits: line height decides."""
    img = text_image(px=9, size=(360, 120))
    words = ocr_words(img, OcrConfig(engine="apple"))
    assert words and all(w.conf == 0.0 for w in words)
    r = sanitize_image(Guard({**CFG, "ocr_engine": "apple"}), png(img), options=opts)
    assert r.removed.get("images_low_ocr_confidence") == 1


def test_cyrillic_look_alikes_are_folded_to_latin():
    assert "АВСPE1234F ДOB".translate(apple_ocr._LATIN) == "ABCPE1234F DOB"
