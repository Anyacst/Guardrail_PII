"""Synthetic documents and questions for the text vs file eval (phase 20).

    uv run python eval/make_text_vs_file.py

Writes 6 documents to `eval/data/text_vs_file/` and `questions.json` (3 questions each, with
gold answers and a scoring rule). Every value is fake; layouts are plain and made up, with no
real bank, logo or government emblem. Each document carries a name, a PAN and a phone number,
so masking and restore run in both modes. The questions need layout or visuals:

- bank_statement.pdf: text PDF with a ruled table (find a row by date, sum a column);
- sales_chart.pdf: bar chart drawn as a picture, values only readable from bar heights;
- scanned_letter.pdf: a page rendered to an image (no text layer: text mode needs OCR);
- receipt.png: a shop receipt photo-style image;
- invoice.pdf: a table whose header spans columns ("Amount (Rs)" over Taxable, GST, Total);
- account_form.pdf: a form whose ticks are drawn lines (only visible, not in the text).

Scoring rules (see `score()` in `eval/run_text_vs_file.py`): `number` (any number in the
answer within `tol` of `value`), `exact` (the value appears as whole words, case ignored),
`any_of` (one of `values` appears), `all_of` (all of `values` appear and none of `none_of`).

PDFs are made with PyMuPDF (eval only, not the core install); images with Pillow.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "text_vs_file"
FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"
ONLY_NUMBER = " Reply with only the number."


def font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default(size=size)


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def new_pdf():
    import pymupdf

    return pymupdf, pymupdf.open()


def table(page, x0: float, y0: float, widths: list[float], rows: list[list[str]], h=20.0, fs=10):
    """Ruled table: lines drawn, amounts right-aligned, date and description left-aligned."""
    import pymupdf

    total = sum(widths)
    for r, row in enumerate(rows):
        y = y0 + r * h
        page.draw_line((x0, y), (x0 + total, y), width=0.6)
        x = x0
        for c, cell in enumerate(row):
            tx = x + 4
            if c > 1:  # right-aligned
                tx = x + widths[c] - 4 - pymupdf.get_text_length(cell, fontsize=fs)
            page.insert_text((tx, y + h - 6), cell, fontsize=fs)
            x += widths[c]
    bottom = y0 + len(rows) * h
    page.draw_line((x0, bottom), (x0 + total, bottom), width=0.6)
    x = x0
    for w in [0, *widths]:
        x += w
        page.draw_line((x, y0), (x, bottom), width=0.6)


def money(v: float) -> str:
    return f"{v:,.2f}"


# --- 1. bank statement -----------------------------------------------------------------------


def bank_statement() -> tuple[bytes, list[dict]]:
    pymupdf, doc = new_pdf()
    page = doc.new_page()
    page.insert_text((60, 60), "SPECIMEN Bank - Account statement", fontsize=15)
    page.insert_text((60, 88), "Account holder: Rohan Verma", fontsize=11)
    page.insert_text((60, 104), "PAN: BNRPV4821K     Mobile: 9812345670", fontsize=11)
    page.insert_text((60, 120), "Period: 01-03-2026 to 31-03-2026", fontsize=11)
    page.insert_text((60, 136), "Opening balance: 50,000.00", fontsize=11)
    entries = [
        ("05-03-2026", "Salary", 0, 85000.00),
        ("07-03-2026", "Rent transfer", 22000.00, 0),
        ("09-03-2026", "Electricity bill", 1840.00, 0),
        ("12-03-2026", "Grocery store", 3275.50, 0),
        ("15-03-2026", "Refund", 0, 1200.00),
        ("18-03-2026", "Mobile recharge", 599.00, 0),
        ("21-03-2026", "Insurance premium", 12450.00, 0),
        ("24-03-2026", "Interest", 0, 342.75),
        ("27-03-2026", "Restaurant", 2180.00, 0),
        ("30-03-2026", "ATM withdrawal", 10000.00, 0),
    ]
    balance, rows = 50000.00, [["Date", "Description", "Debit", "Credit", "Balance"]]
    for date, desc, debit, credit in entries:
        balance += credit - debit
        rows.append([date, desc, money(debit) if debit else "", money(credit) if credit else "",
                     money(balance)])  # fmt: skip
    table(page, 60, 160, [80, 150, 90, 90, 100], rows)
    credits = sum(e[3] for e in entries)
    qs = [
        q("q1", "What amount was debited on 12-03-2026?" + ONLY_NUMBER, "table row",
          number(3275.50, 0.01)),
        q("q2", "What is the sum of all credits in the statement?" + ONLY_NUMBER, "table sum",
          number(credits, 0.01)),
        q("q3", "What is the account holder's PAN? Reply with only the PAN.", "PII restore",
          {"type": "exact", "value": "BNRPV4821K"}),
    ]  # fmt: skip
    return doc.tobytes(garbage=3, deflate=True), qs


# --- 2. bar chart inside a PDF ---------------------------------------------------------------

CHART = [("Jan", 42), ("Feb", 67), ("Mar", 35), ("Apr", 88), ("May", 54), ("Jun", 71)]


def chart_png() -> bytes:
    """Bars with a labelled y axis and grid lines; no value labels on the bars."""
    w, h, left, bottom, top = 1000, 640, 110, 560, 70
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.text((left, 15), "Monthly sales (Rs lakh)", fill="black", font=font(30))
    scale = (bottom - top) / 100
    for tick in range(0, 101, 20):
        y = bottom - tick * scale
        d.line((left, y, w - 40, y), fill=(200, 200, 200), width=2)
        d.text((left - 15, y), str(tick), fill="black", font=font(26), anchor="rm")
    d.line((left, top, left, bottom), fill="black", width=3)
    d.line((left, bottom, w - 40, bottom), fill="black", width=3)
    slot = (w - 40 - left) / len(CHART)
    for i, (month, value) in enumerate(CHART):
        x0 = left + i * slot + slot * 0.2
        x1 = left + (i + 1) * slot - slot * 0.2
        d.rectangle((x0, bottom - value * scale, x1, bottom), fill=(70, 110, 180))
        d.text(((x0 + x1) / 2, bottom + 12), month, fill="black", font=font(26), anchor="mt")
    return png(img)


def sales_chart() -> tuple[bytes, list[dict]]:
    pymupdf, doc = new_pdf()
    page = doc.new_page()
    page.insert_text((60, 60), "SPECIMEN Traders - Half-year sales report", fontsize=15)
    page.insert_text((60, 88), "Prepared by: Ananya Iyer", fontsize=11)
    page.insert_text((60, 104), "PAN: CQAPI7350M     Phone: 9898765432", fontsize=11)
    page.insert_text(
        (60, 130), "The chart below shows sales for January to June 2026.", fontsize=11
    )
    page.insert_image(pymupdf.Rect(60, 150, 540, 457), stream=chart_png())
    best = max(CHART, key=lambda c: c[1])
    over = sum(1 for _, v in CHART if v > 60)
    qs = [
        q("q1", "In the bar chart, which month has the highest sales? Reply with only the month.",
          "chart", {"type": "any_of", "values": [best[0], "April"]}),
        q("q2", "Reading the bar chart, about how much were the sales in February, in Rs lakh?"
          + ONLY_NUMBER, "chart", number(67, 5)),
        q("q3", "In the bar chart, how many months have sales above 60 lakh?" + ONLY_NUMBER,
          "chart", number(over, 0)),
    ]  # fmt: skip
    return doc.tobytes(garbage=3, deflate=True), qs


# --- 3. scanned letter -----------------------------------------------------------------------


def scanned_letter() -> tuple[bytes, list[dict]]:
    pymupdf, src = new_pdf()
    page = src.new_page()
    lines = [
        ("SPECIMEN Finance - Loan sanction letter", 15),
        ("", 11),
        ("Dear Vikram Singh,", 12),
        ("PAN: DKSPS2468L     Mobile: 9765432109", 12),
        ("", 11),
        ("We are pleased to sanction your home improvement loan.", 12),
        ("Sanctioned amount: Rs 3,40,000", 12),
        ("Interest rate: 9.25% per year", 12),
        ("Tenure: 60 months", 12),
        ("Monthly instalment: Rs 7,099", 12),
        ("First instalment due on 10-05-2026", 12),
    ]
    for i, (line, size) in enumerate(lines):
        page.insert_text((70, 80 + 24 * i), line, fontsize=size)
    scan = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY).tobytes("png")
    doc = pymupdf.open()
    out = doc.new_page(width=page.rect.width, height=page.rect.height)
    out.insert_image(out.rect, stream=scan)  # image only: no text layer
    qs = [
        q("q1", "What is the sanctioned loan amount in rupees?" + ONLY_NUMBER, "scan (OCR)",
          number(340000, 0)),
        q("q2", "What is the interest rate in percent per year?" + ONLY_NUMBER, "scan (OCR)",
          number(9.25, 0.001)),
        q("q3", "On what date is the first instalment due? Reply in DD-MM-YYYY format.",
          "scan (OCR)", {"type": "exact", "value": "10-05-2026"}),
    ]  # fmt: skip
    return doc.tobytes(garbage=3, deflate=True), qs


# --- 4. receipt image ------------------------------------------------------------------------

ITEMS = [("Basmati rice 5kg", 1, 640), ("Toor dal 1kg", 2, 165), ("Sunflower oil 1L", 3, 182),
         ("Tea 500g", 1, 280), ("Bath soap", 4, 45)]  # fmt: skip


def receipt() -> tuple[bytes, list[dict]]:
    img = Image.new("RGB", (900, 1100), (250, 248, 240))
    d = ImageDraw.Draw(img)
    f, big = font(28), font(36)
    d.text((40, 30), "SPECIMEN STORE - Receipt", fill="black", font=big)
    d.text((40, 100), "Customer name: Meera Nair", fill="black", font=f)
    d.text((40, 145), "Phone: 9123498765", fill="black", font=f)
    d.text((40, 190), "PAN: EMNPN9135Q", fill="black", font=f)
    y = 260
    for col, x in (("Item", 40), ("Qty", 470), ("Rate", 600), ("Amount", 860)):
        d.text((x, y), col, fill="black", font=f, anchor="ra" if x > 800 else "la")
    d.line((40, y + 40, 860, y + 40), fill="black", width=2)
    subtotal = 0
    for name, qty, rate in ITEMS:
        y += 55
        amount = qty * rate
        subtotal += amount
        d.text((40, y), name, fill="black", font=f)
        d.text((470, y), str(qty), fill="black", font=f)
        d.text((600, y), f"{rate:.2f}", fill="black", font=f)
        d.text((860, y), f"{amount:.2f}", fill="black", font=f, anchor="ra")
    gst = round(subtotal * 0.05, 2)
    total = subtotal + gst
    y += 70
    d.line((40, y - 10, 860, y - 10), fill="black", width=2)
    for label, value in (("Subtotal", subtotal), ("GST 5%", gst), ("Total", total)):
        d.text((470, y), label, fill="black", font=f)
        d.text((860, y), f"{value:,.2f}", fill="black", font=f, anchor="ra")
        y += 50
    oil = next(qty * rate for name, qty, rate in ITEMS if name.startswith("Sunflower"))
    qs = [
        q("q1", "What was the amount charged for the sunflower oil line?" + ONLY_NUMBER,
          "receipt row", number(oil, 0.01)),
        q("q2", "What is the total amount on the receipt, including GST?" + ONLY_NUMBER,
          "receipt total", number(total, 0.01)),
        q("q3", "What is the customer's name? Reply with only the name.", "PII restore",
          {"type": "exact", "value": "Meera Nair"}),
    ]  # fmt: skip
    return png(img), qs


# --- 5. invoice with a header spanning columns -----------------------------------------------

LINES = [("Office chair", 2, 4500), ("Desk lamp", 5, 850), ("Printer paper", 10, 280),
         ("Whiteboard", 1, 3600)]  # fmt: skip


def invoice() -> tuple[bytes, list[dict]]:
    pymupdf, doc = new_pdf()
    page = doc.new_page()
    page.insert_text((60, 60), "SPECIMEN Office Supplies - Tax invoice", fontsize=15)
    page.insert_text((60, 88), "Bill to: Arjun Mehta", fontsize=11)
    page.insert_text((60, 104), "PAN: FTAPM5072R     Phone: 9988776655", fontsize=11)
    page.insert_text((60, 120), "Invoice no. INV-2026-0412     GST rate 18%", fontsize=11)
    x0, y0, h = 60, 150, 22
    widths = [150, 50, 90, 90, 90]
    xs = [x0]
    for w in widths:
        xs.append(xs[-1] + w)

    def cell(c0, c1, r0, r1, text, align=1):
        rect = pymupdf.Rect(xs[c0], y0 + r0 * h, xs[c1], y0 + r1 * h)
        page.draw_rect(rect, width=0.6)
        inner = pymupdf.Rect(rect.x0 + 4, rect.y0 + 5, rect.x1 - 4, rect.y1)
        page.insert_textbox(inner, text, fontsize=10, align=align)

    # Header: Item and Qty span two rows; "Amount (Rs)" spans three columns.
    cell(0, 1, 0, 2, "Item")
    cell(1, 2, 0, 2, "Qty")
    cell(2, 5, 0, 1, "Amount (Rs)")
    for c, name in enumerate(("Taxable", "GST", "Total"), start=2):
        cell(c, c + 1, 1, 2, name)
    sums = [0.0, 0.0, 0.0]
    gst_of = {}
    for r, (name, qty, rate) in enumerate(LINES, start=2):
        taxable = qty * rate
        gst = round(taxable * 0.18, 2)
        gst_of[name] = gst
        for i, v in enumerate((taxable, gst, taxable + gst)):
            sums[i] += v
        cell(0, 1, r, r + 1, name, 0)
        cell(1, 2, r, r + 1, str(qty), 2)
        for c, v in enumerate((taxable, gst, taxable + gst), start=2):
            cell(c, c + 1, r, r + 1, money(v), 2)
    r = len(LINES) + 2
    cell(0, 2, r, r + 1, "Grand total", 0)
    for c, v in enumerate(sums, start=2):
        cell(c, c + 1, r, r + 1, money(v), 2)
    qs = [
        q("q1", "What is the GST amount on the Desk lamp line?" + ONLY_NUMBER, "spanning header",
          number(gst_of["Desk lamp"], 0.01)),
        q("q2", "What is the taxable value of the Whiteboard line?" + ONLY_NUMBER,
          "spanning header", number(3600, 0.01)),
        q("q3", "What is the grand total including GST?" + ONLY_NUMBER, "table total",
          number(sums[2], 0.01)),
    ]  # fmt: skip
    return doc.tobytes(garbage=3, deflate=True), qs


# --- 6. form with drawn checkboxes ----------------------------------------------------------

GROUPS = [
    ("Account type", [("Savings", False), ("Current", True), ("Fixed deposit", False)]),
    ("Services", [("Debit card", True), ("Cheque book", False), ("SMS alerts", True),
                  ("Net banking", False), ("Passbook", True)]),
    ("Nominee required", [("Yes", False), ("No", True)]),
]  # fmt: skip


def account_form() -> tuple[bytes, list[dict]]:
    pymupdf, doc = new_pdf()
    page = doc.new_page()
    page.insert_text((60, 60), "SPECIMEN Bank - Account opening form", fontsize=15)
    page.insert_text((60, 92), "Applicant name: Kavya Reddy", fontsize=11)
    page.insert_text((60, 110), "PAN: GHRPR3141S     Mobile: 9345678120", fontsize=11)
    page.insert_text((60, 136), "Tick the boxes that apply.", fontsize=11)
    y = 170
    for title, options in GROUPS:
        page.insert_text((60, y), f"{title}:", fontsize=11)
        y += 22
        x = 80
        for label, ticked in options:
            box = pymupdf.Rect(x, y - 10, x + 12, y + 2)
            page.draw_rect(box, width=0.8)
            if ticked:  # the tick is two drawn lines, not a character
                page.draw_line((x + 2, y - 4), (x + 5, y), width=1.4)
                page.draw_line((x + 5, y), (x + 11, y - 9), width=1.4)
            page.insert_text((x + 18, y), label, fontsize=11)
            x += 18 + pymupdf.get_text_length(label, fontsize=11) + 30
        y += 40
    qs = [
        q("q1", "Which account type is ticked on the form? Reply with only the option.",
          "checkbox", {"type": "all_of", "values": ["Current"],
                       "none_of": ["Savings", "Fixed deposit"]}),
        q("q2", "Which services are ticked on the form? List them separated by commas.",
          "checkbox", {"type": "all_of", "values": ["Debit card", "SMS alerts", "Passbook"],
                       "none_of": ["Cheque book", "Net banking"]}),
        q("q3", "Is a nominee required according to the ticked box? Reply Yes or No.",
          "checkbox", {"type": "all_of", "values": ["No"], "none_of": ["Yes"]}),
    ]  # fmt: skip
    return doc.tobytes(garbage=3, deflate=True), qs


# --- assembly --------------------------------------------------------------------------------


def q(qid: str, question: str, needs: str, rule: dict) -> dict:
    return {"id": qid, "question": question, "needs": needs, "score": rule}


def number(value: float, tol: float) -> dict:
    return {"type": "number", "value": round(value, 2), "tol": tol}


DOCUMENTS = [
    ("bank_statement", "bank_statement.pdf", "text PDF, ruled table", bank_statement),
    ("sales_chart", "sales_chart.pdf", "bar chart as a picture in a PDF", sales_chart),
    ("scanned_letter", "scanned_letter.pdf", "scanned page, no text layer", scanned_letter),
    ("receipt", "receipt.png", "receipt image", receipt),
    ("invoice", "invoice.pdf", "table with a header spanning columns", invoice),
    ("account_form", "account_form.pdf", "form with drawn tick boxes", account_form),
]


def build(out: Path = OUT, only: list[str] | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    docs = []
    for doc_id, file, kind, make in DOCUMENTS:
        if only and doc_id not in only:
            continue
        data, questions = make()
        (out / file).write_bytes(data)
        docs.append({"id": doc_id, "file": file, "kind": kind, "questions": questions})
    spec = {"note": "Synthetic documents; every value is fake.", "documents": docs}
    (out / "questions.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return spec


def main() -> None:
    spec = build()
    n_q = sum(len(d["questions"]) for d in spec["documents"])
    print(f"{len(spec['documents'])} documents, {n_q} questions -> {OUT}")
    print(f"A full run needs {n_q * 2} Gemini requests (text and file mode).")


if __name__ == "__main__":
    main()
