"""Phase 23: fixes from the robustness sweep (eval/run_robustness.py). Synthetic data only."""

import io
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from guard import Guard
from guard.extract.image import OcrConfig
from guard.sanitize import SanitizeOptions, sanitize_image
from guard.sanitize import common as sanitize_common
from guard.sanitize.images import ocr_words, skew_angle, words_to_text

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}
OCR = OcrConfig(tessdata_dir=CFG.get("tessdata_dir"))
PAN, PHONE = "ABCPE1234F", "9876543210"
LINES = ["Service record for the second floor", f"PAN: {PAN}", f"Phone: {PHONE}",
         "The printer needs new toner today"]  # fmt: skip
WHOLE = ("images_low_ocr_confidence", "images_failed", "id_card_images")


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


def text_image(lines=LINES, size=(900, 300)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=30)
    for i, line in enumerate(lines):
        d.text((30, 30 + 60 * i), line, fill="black", font=font)
    return img


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def boxed(r) -> bool:
    """Values boxed one by one, not the whole image covered."""
    return not any(k in r.removed for k in WHOLE)


@pytest.mark.parametrize("deg", [-8, 12, 25])
def test_skew_angle_is_found(deg):
    img = text_image().rotate(deg, expand=True, fillcolor="white")
    assert abs(skew_angle(img) + deg) <= 1.0


def test_no_skew_on_straight_text_or_a_plain_picture():
    assert skew_angle(text_image()) == 0.0
    rng = np.random.default_rng(3)
    noise = Image.fromarray(rng.integers(0, 255, (300, 400, 3), dtype=np.uint8))
    assert skew_angle(noise) == 0.0


def test_tilted_text_is_read_and_boxed(opts):
    """10 degrees: Tesseract alone read 2 of 6 values and the image went out unmasked."""
    img = text_image().rotate(12, expand=True, fillcolor="white")
    r = sanitize_image(Guard(CFG), png(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1 and boxed(r)
    out = Image.open(io.BytesIO(r.data)).rotate(-12, fillcolor="white")
    text = words_to_text(ocr_words(out, OCR))[0].replace(" ", "")
    assert PAN not in text and PHONE not in text


@pytest.mark.parametrize("deg", [90, 180])
def test_sideways_and_upside_down_text_is_turned_upright(opts, deg):
    """These were covered whole (low OCR confidence): now each value is boxed."""
    img = text_image().rotate(deg, expand=True, fillcolor="white")
    r = sanitize_image(Guard(CFG), png(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1 and boxed(r)


def test_noisy_image_values_are_found_by_the_second_pass(opts):
    """Heavy noise: the first pass read nothing, the low-confidence check had too few words,
    and the image went out unmasked."""
    rng = np.random.default_rng(11)
    arr = np.asarray(text_image(), float) + rng.normal(0, 60, (300, 900, 3))
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    r = sanitize_image(Guard(CFG), png(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1


def test_phone_wrapped_after_its_label_is_masked():
    g = Guard({"mode": "lite"})
    assert g.mask("Phone: 98123\n45670", "s").text == "Phone: <PHONE_1>"
    assert g.mask("Order 98123\n45670 items", "s").text == "Order 98123\n45670 items"


pymupdf = pytest.importorskip("pymupdf")


def test_form_field_name_is_the_values_label():
    """A bare date in a form field named "dob" stayed in the sanitised copy."""
    from guard.sanitize import sanitize_pdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Registration form", fontsize=12)
    w = pymupdf.Widget()
    w.field_name, w.field_type = "dateOfBirth", pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect, w.field_value = pymupdf.Rect(72, 100, 300, 120), "14/07/1993"
    page.add_widget(w)
    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    assert r.masked.get("DOB") == 1
    out = pymupdf.open(stream=r.data)
    assert "14/07/1993" not in out[0].get_text() and "date of birth" not in out[0].get_text()


def test_sideways_pdf_text_is_read_in_its_own_direction():
    """pdfplumber read bottom-to-top text reversed: "1029384756" became "6574839201", a phone
    number, and the self-check refused a correctly sanitised file."""
    import pdfplumber

    from guard.extract.pdf import _page_text
    from guard.sanitize import sanitize_pdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((200, 600), "Order 1029384756 ships Monday", fontsize=12, rotate=90)
    page.insert_text((240, 600), f"Phone: {PHONE}", fontsize=12, rotate=90)
    page.insert_text((400, 200), "Order 1029384756 ships Monday", fontsize=12, rotate=270)
    data = doc.tobytes()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        text = _page_text(pdf.pages[0], "visible")
    assert text.count("1029384756") == 2 and "6574839201" not in text
    r = sanitize_pdf(Guard(CFG), data)
    assert r.masked.get("PHONE") == 1


def _w(text, x, line, y=0):
    from guard.sanitize.images import Word

    return Word(text, (x, y, x + 10 * len(text), y + 20), line)


def test_long_label_words_may_be_two_letters_off():
    from guard.sanitize.common import find_labels

    ws = [_w("Date", 0, (1, 1, 1)), _w("of", 50, (1, 1, 1)), _w("beth:", 80, (1, 1, 1)),
          _w("1407/1993", 140, (1, 1, 1))]  # fmt: skip
    assert [h[2] for h in find_labels(ws)] == ["DOB"]
    near = [_w("Date", 0, (1, 1, 1)), _w("of", 50, (1, 1, 1)), _w("bath:", 80, (1, 1, 1))]
    assert [h[2] for h in find_labels(near)] == ["DOB"]
    far = [_w("Data", 0, (1, 1, 1)), _w("of", 50, (1, 1, 1)), _w("beth:", 80, (1, 1, 1))]
    assert find_labels(far) == []  # only one word may be off


def test_label_value_read_as_its_own_line_is_taken_from_the_same_row():
    """Sparse OCR put "Date of birth:" and "14/07/1993" on different lines: the label had no
    value and the date stayed visible."""
    from guard.sanitize.common import label_values

    ws = [_w("Date", 0, (1, 1, 1)), _w("of", 50, (1, 1, 1)), _w("birth:", 80, (1, 1, 1)),
          _w("14/07/1993", 150, (2, 1, 1), y=2), _w("Order", 0, (3, 1, 1), y=40)]  # fmt: skip
    assert label_values(ws, set()) == [([3], "DOB")]


def test_uneven_light_photo_values_are_found(opts):
    """A shadow across a phone photo made Tesseract's layout give up: no words at all."""
    img = text_image().rotate(4, expand=True, fillcolor="white")
    arr = np.asarray(img, float)
    h, w = arr.shape[:2]
    shade = np.linspace(1.0, 0.45, w)[None, :, None] * np.linspace(1.0, 0.85, h)[:, None, None]
    img = Image.fromarray(np.clip(arr * shade, 0, 255).astype(np.uint8))
    r = sanitize_image(Guard(CFG), png(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1


def test_label_font_is_added_again_after_a_redaction_dropped_it():
    """A late sweep redacted the only text in guard's font; PyMuPDF dropped the font from the
    page and drawing the next label raised "need font file or buffer"."""
    from guard.extract.image import OcrConfig as Ocr
    from guard.sanitize.pdf import _Sanitizer

    s = _Sanitizer(Guard(CFG), "s", SanitizeOptions(), Ocr())
    page = pymupdf.open().new_page()
    s._labels = [(pymupdf.Rect(72, 60, 200, 80), "<PAN_1>", (1, 1, 1))]
    s._apply(page)
    page.add_redact_annot(pymupdf.Rect(60, 50, 220, 90))
    s._apply(page)  # removes the label: nothing uses guard's font now
    s._labels = [(pymupdf.Rect(72, 120, 200, 140), "<PHONE_1>", (1, 1, 1))]
    s._apply(page)
    assert "<PHONE_1>" in page.get_text()


def test_dark_background_is_not_read_as_letter_boxes():
    """Light text on a dark background: the gaps between lines were taken for comb-field box
    sides and the words there (a name after its label) were replaced by a poor strip reading."""
    from guard.sanitize.images import box_strips

    lines = ["Customer service record", "Ticket 4471 was closed after the refund was paid.",
             "Name: Kavya Nair", "Phone: 9812345670", "Email: k.nair88@examplemail.in",
             f"PAN: {PAN}", "Date of birth: 14/07/1993", "Address: 21 Lake View Road, Kochi",
             "The printer on the second floor needs new toner.",
             "Order 1029384756 ships with the courier on Monday."]  # fmt: skip
    img = Image.new("RGB", (740, 625), (35, 35, 35))
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=28)
    for i, line in enumerate(lines):
        d.text((75, 80 + 50 * i), line, fill=(235, 235, 235), font=font)
    assert box_strips(img, ocr_words(img, OCR)) is None


def test_dob_label_with_a_stray_dot_is_a_label():
    """A script font read "D.O.B" as "DO.B:": the date after it stayed visible."""
    from guard.sanitize.common import label_values

    ws = [_w("DO.B:", 0, (1, 1, 1)), _w("12/03/1994", 70, (1, 1, 1))]
    assert label_values(ws, set()) == [([1], "DOB")]
    assert label_values([_w("Dot:", 0, (1, 1, 1)), _w("12/03/1994", 70, (1, 1, 1))], set()) == []
