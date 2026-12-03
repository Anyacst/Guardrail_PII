"""Builds a test DOCX with visible and hidden content (synthetic values only)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from docx import Document as DocxDocument

FIXTURES = Path(__file__).parent / "fixtures"

BODY_PAN = "ABCPE1234F"
TABLE_PHONE = "9876543210"
TABLE_UPI = "priya@okhdfc"
HIDDEN_AADHAAR = "4918 2736 4507"
HEADER_EMAIL = "branch.office@gmail.com"
COMMENT_ACCOUNT = "50100987654321"
AUTHOR = "Priya Sharma"
DELETED_PHONE = "9988776655"
INSERTED_PAN = "XYZPK9876L"

_TRACKED = (
    '<w:p><w:del w:id="901" w:author="Reviewer" w:date="2026-12-01T10:00:00Z"><w:r>'
    f"<w:delText>Old phone {DELETED_PHONE}</w:delText></w:r></w:del>"
    '<w:ins w:id="902" w:author="Reviewer" w:date="2026-12-01T10:00:00Z"><w:r>'
    f"<w:t>Co-applicant PAN {INSERTED_PAN}</w:t></w:r></w:ins></w:p>"
)


def hidden_data_docx() -> bytes:
    d = DocxDocument()
    d.core_properties.author = AUTHOR
    d.core_properties.title = "Loan application"
    d.sections[0].header.paragraphs[0].text = f"Branch contact {HEADER_EMAIL}"
    p = d.add_paragraph(f"Loan application. Applicant PAN {BODY_PAN}.")
    d.add_comment(p.runs, text=f"Check account {COMMENT_ACCOUNT}", author="Reviewer")
    hidden = d.add_paragraph().add_run(f"Aadhaar {HIDDEN_AADHAAR}")
    hidden.font.hidden = True
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Phone", TABLE_PHONE
    table.cell(1, 0).text, table.cell(1, 1).text = "UPI", TABLE_UPI
    d.add_picture(str(FIXTURES / "id_card_specimen.png"))
    buf = io.BytesIO()
    d.save(buf)

    # Add a tracked deletion and a tracked insertion, as Word stores them.
    src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "word/document.xml":
                data = data.replace(b"<w:sectPr", _TRACKED.encode() + b"<w:sectPr", 1)
            dst.writestr(item, data)
    return out.getvalue()
