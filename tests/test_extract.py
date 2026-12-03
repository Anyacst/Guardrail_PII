"""Phase 6a: extraction of PDFs and images, including hidden content."""

import io
import shutil
from pathlib import Path

import pytest
from pdf_builder import (
    ATTACHED_ACCOUNT,
    AUTHOR,
    COMMENT_UPI,
    COVERED_PHONE,
    FIXTURES,
    FORM_EMAIL,
    OLD_PHONE,
    TINY_EMAIL,
    VISIBLE_PAN,
    hidden_data_pdf,
    incremental_pdf,
)
from PIL import Image

from guard.extract import OcrConfig, UnsupportedFile, extract_bytes, extract_file
from guard.extract.image import id_card_reason, read_exif

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
OCR = OcrConfig(tessdata_dir=str(TESSDATA) if TESSDATA.exists() else None)
HAS_HINDI = "hin" in OCR.resolved_languages()


@pytest.fixture(scope="module")
def loan():
    return extract_bytes(hidden_data_pdf(), "loan.pdf", OCR)


def texts(doc, kind):
    return "\n".join(s.text for s in doc.segments if s.kind == kind)


# --- what a reader sees goes to the LLM -------------------------------------------------


def test_visible_content_is_sent(loan):
    sent = loan.llm_text()
    assert VISIBLE_PAN in sent
    assert FORM_EMAIL in sent  # filled form field
    assert COMMENT_UPI in sent  # reviewer comment
    assert ATTACHED_ACCOUNT in sent  # attached text file
    assert "[Page 1]" in sent and "[Attachment bank_details.txt]" in sent


@pytest.mark.skipif(not HAS_HINDI, reason="needs Hindi tessdata")
def test_scanned_hindi_page_is_ocred(loan):
    ocr = texts(loan, "ocr")
    assert "9876543210" in ocr
    assert "प्रिया" in ocr
    assert "[Page 3, scanned]" in loan.llm_text()


# --- hidden content is found but never sent ---------------------------------------------


def test_hidden_content_found_and_not_sent(loan):
    sent = loan.llm_text()
    assert AUTHOR in texts(loan, "metadata") and AUTHOR not in sent
    assert TINY_EMAIL in texts(loan, "hidden_text") and TINY_EMAIL not in sent
    assert "4918 2736 4507" in texts(loan, "hidden_text")  # white text
    assert COVERED_PHONE in texts(loan, "covered_text") and COVERED_PHONE not in sent


def test_id_card_image_blocked_with_qr(loan):
    assert 'uid="491827364507"' in texts(loan, "qr")
    blocked = [s for s in loan.segments if s.kind == "blocked_image"]
    assert len(blocked) == 1 and blocked[0].page == 2
    assert "Aadhaar QR code" in blocked[0].label
    assert "SPECIMEN" not in loan.llm_text() and "uid=" not in loan.llm_text()


def test_old_saved_version_found_and_not_sent():
    doc = extract_bytes(incremental_pdf(), "record.pdf", OCR)
    assert OLD_PHONE in texts(doc, "old_version")
    assert OLD_PHONE not in doc.llm_text()
    assert "Phone removed on request" in doc.llm_text()


def test_findings_are_counts_only(loan):
    f = loan.findings()
    assert f["pages"] == 3
    for kind in (
        "metadata",
        "hidden_text",
        "covered_text",
        "blocked_image",
        "qr",
        "form",
        "annotation",
        "attachment",
        "ocr",
        "page",
    ):
        assert f.get(kind, 0) >= 1, kind
    assert all(isinstance(v, int) for v in f.values())


def test_progress_callback(loan):
    seen = []
    extract_bytes(hidden_data_pdf(), "loan.pdf", OCR, progress=lambda *a: seen.append(a))
    assert ("read", 3, 3) in seen and ("ocr", 1, 1) in seen


# --- images -------------------------------------------------------------------------------


def test_id_card_image_file_blocked():
    doc = extract_file(FIXTURES / "id_card_specimen.png", OCR)
    assert "ID document image removed" in doc.llm_text()
    assert "4918" not in doc.llm_text()


@pytest.mark.skipif(not HAS_HINDI, reason="needs Hindi tessdata")
def test_hindi_image_file_ocr():
    doc = extract_file(FIXTURES / "hindi_letter_scan.png", OCR)
    assert "4918 2736 4507" in doc.llm_text() and "9876543210" in doc.llm_text()


def test_exif_gps_found_and_not_sent():
    img = Image.new("RGB", (200, 100), "white")
    exif = img.getexif()
    exif[315] = "Priya Sharma"  # Artist
    gps = exif.get_ifd(34853)
    gps[1], gps[2], gps[3], gps[4] = "N", (18.0, 31.0, 12.0), "E", (73.0, 51.0, 5.0)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    assert "GPS" in read_exif(Image.open(io.BytesIO(buf.getvalue())))
    doc = extract_bytes(buf.getvalue(), "photo.jpg", OCR)
    assert "Priya Sharma" in texts(doc, "exif") and "GPS" in texts(doc, "exif")
    assert "Priya Sharma" not in doc.llm_text()


@pytest.mark.parametrize(
    ("text", "qr", "blocked"),
    [
        ("Government of India\nPriya Sharma\nDOB 12/03/1994\nFemale", [], True),
        ("Please attach a copy of your Aadhaar card.", [], False),  # one marker only
        ("Aadhaar, Government of India, DOB, Female. " + "Form text. " * 80, [], False),  # long
        ("", ['<PrintLetterBarcodeData uid="491827364507"/>'], True),
        ("", ["1" * 300], True),  # secure QR: very long number
        ("A family photo", [], False),
    ],
)
def test_id_card_rules(text, qr, blocked):
    assert (id_card_reason(text, qr) is not None) is blocked


# --- other files --------------------------------------------------------------------------


def test_text_file_and_unsupported():
    doc = extract_bytes(b"PAN ABCPE1234F", "notes.txt", OCR)
    assert doc.llm_text() == "[Page 1]\nPAN ABCPE1234F"
    with pytest.raises(UnsupportedFile):
        extract_bytes(b"\x00\x01binary", "data.bin", OCR)


def test_missing_language_falls_back():
    assert OcrConfig(languages="eng+xyz").resolved_languages() == "eng"
