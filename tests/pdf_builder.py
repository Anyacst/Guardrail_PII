"""Builds test PDFs with every kind of hidden data (synthetic values only)."""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import black, white
from reportlab.pdfgen import canvas

FIXTURES = Path(__file__).parent / "fixtures"

VISIBLE_PAN = "ABCPE1234F"
WHITE_AADHAAR = "4918 2736 4507"
TINY_EMAIL = "hidden.person@gmail.com"
COVERED_PHONE = "9123456780"
COMMENT_UPI = "priya@okhdfc"
FORM_EMAIL = "rahul.verma@gmail.com"
ATTACHED_ACCOUNT = "50100987654321"
OLD_PHONE = "9988776655"
AUTHOR = "Priya Sharma"


def _page(text_lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 780
    for line in text_lines:
        c.drawString(72, y, line)
        y -= 20
    c.save()
    return buf.getvalue()


def hidden_data_pdf() -> bytes:
    """Page 1: visible + hidden text. Page 2: embedded ID card. Page 3: scanned Hindi letter."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setAuthor(AUTHOR)
    c.setTitle("Loan application")
    c.drawString(72, 780, f"Loan application. Applicant PAN {VISIBLE_PAN}.")
    c.drawString(72, 760, "Please process the refund for the order.")
    c.setFillColor(white)
    c.drawString(72, 740, f"Aadhaar {WHITE_AADHAAR}")  # white on white
    c.setFillColor(black)
    c.setFont("Helvetica", 1)
    c.drawString(72, 730, f"email {TINY_EMAIL}")  # 1 pt text
    c.setFont("Helvetica", 12)
    c.drawString(72, 700, f"Phone {COVERED_PHONE}")
    c.rect(68, 696, 200, 16, fill=1, stroke=0)  # black box drawn over the phone
    c.drawString(72, 670, "Applicant email:")
    c.acroForm.textfield(
        name="applicant_email", x=180, y=662, width=220, height=18, value=FORM_EMAIL
    )
    c.textAnnotation(f"Reviewer note: refund to UPI {COMMENT_UPI}", Rect=(400, 760, 560, 800))
    c.showPage()
    c.drawString(72, 780, "Identity proof attached below.")
    c.drawImage(str(FIXTURES / "id_card_specimen.png"), 72, 450, width=450, height=210)
    c.showPage()
    c.drawImage(str(FIXTURES / "hindi_letter_scan.png"), 0, 300, width=595, height=280)
    c.showPage()
    c.save()

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(buf.getvalue())))
    writer.add_attachment("bank_details.txt", f"Account number {ATTACHED_ACCOUNT}".encode())
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def incremental_pdf() -> bytes:
    """Version 1 shows an old phone number; an incremental update replaces the page text.
    The old version stays inside the file, as it does in many edited PDFs."""
    v1 = _page(["Customer record", f"Phone {OLD_PHONE}"])
    v2 = _page(["Customer record", "Phone removed on request"])
    writer = PdfWriter(io.BytesIO(v1), incremental=True)
    new_contents = PdfReader(io.BytesIO(v2)).pages[0].get_contents()
    writer.pages[0].replace_contents(new_contents)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()  # incremental: the original bytes plus an appended update
