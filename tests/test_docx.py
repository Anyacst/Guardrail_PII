"""DOCX extraction: visible content sent, hidden content found and never sent."""

import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from docx_builder import (
    AUTHOR,
    BODY_PAN,
    COMMENT_ACCOUNT,
    DELETED_PHONE,
    HEADER_EMAIL,
    HIDDEN_AADHAAR,
    INSERTED_PAN,
    TABLE_PHONE,
    TABLE_UPI,
    hidden_data_docx,
)

from guard import Guard
from guard.extract import OcrConfig, extract_bytes
from guard.extract.docx import MAX_PART_BYTES, is_docx

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
OCR = OcrConfig(tessdata_dir=str(TESSDATA) if TESSDATA.exists() else None)
DOCX = hidden_data_docx()


@pytest.fixture(scope="module")
def doc():
    return extract_bytes(DOCX, "loan.docx", OCR)


def kind(doc, k):
    return "\n".join(s.text for s in doc.segments if s.kind == k)


def test_detects_docx():
    assert is_docx(DOCX) and not is_docx(b"PK\x03\x04 not a zip")


def test_visible_content_is_sent(doc):
    sent = doc.llm_text()
    for value in (BODY_PAN, TABLE_PHONE, TABLE_UPI, HEADER_EMAIL, COMMENT_ACCOUNT, INSERTED_PAN):
        assert value in sent, value
    assert "[Document text]" in sent and "[Header]" in sent


def test_hidden_content_found_not_sent(doc):
    sent = doc.llm_text()
    assert AUTHOR in kind(doc, "metadata") and AUTHOR not in sent
    assert HIDDEN_AADHAAR in kind(doc, "hidden_text") and HIDDEN_AADHAAR not in sent
    assert DELETED_PHONE in kind(doc, "old_version") and DELETED_PHONE not in sent
    assert any(s.kind == "blocked_image" for s in doc.segments)
    assert 'uid="491827364507"' in kind(doc, "qr") and "uid=" not in sent


def test_chat_with_docx_end_to_end():
    seen = []

    def llm(messages, system):
        seen.append(messages)
        return "Applicant <PAN_1>, phone <PHONE_1>."

    r = Guard({"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}).chat_with_document(
        DOCX, "Summarise", llm, session="s"
    )
    dumped = json.dumps(seen, ensure_ascii=False)
    for secret in (
        BODY_PAN,
        TABLE_PHONE,
        TABLE_UPI,
        HEADER_EMAIL,
        COMMENT_ACCOUNT,
        AUTHOR,
        HIDDEN_AADHAAR,
        DELETED_PHONE,
        INSERTED_PAN,
    ):
        assert secret not in dumped, secret
    assert r.text == f"Applicant {BODY_PAN}, phone {TABLE_PHONE}."
    assert r.receipt.to_dict()["document"]["old_version"] == 1


def test_zip_bomb_part_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"<a/>" + b" " * (MAX_PART_BYTES + 1))
    with pytest.raises(ValueError, match="too large"):
        extract_bytes(buf.getvalue(), "bomb.docx", OCR)
