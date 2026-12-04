"""send="file" measurements (phase 18).

    uv run python eval/run_file_mode.py                    # time sanitising a 200-page PDF
    uv run python eval/run_file_mode.py --live             # also ask Gemini (GEMINI_API_KEY)
    uv run --extra standard python eval/run_file_mode.py --mode standard --live

The PDF is synthetic: 200 pages of a loan statement, each with a name, PAN, phone and an
account table, and a small picture of text every 10 pages. `--mode lite` has no names model;
`--mode standard` uses the local names model (`models/chitragupta-pii-indic`). The script
checks locally whether the borrower's name is still in the sanitised copy. The live check asks
Gemini about a 2-page sanitised PDF and a sanitised receipt image and restores the replies;
without a key it is skipped. Results in `eval/results/file_mode[_standard].md` (counts only).
"""

from __future__ import annotations

import argparse
import io
import os
import time
from pathlib import Path

from guard import Guard
from guard.documents import prepare_file
from guard.llm.base import SentFile
from guard.llm.gemini_adapter import DEFAULT_MODEL, check_limits

ROOT = Path(__file__).parent
RESULTS = ROOT / "results" / "file_mode.md"
TESSDATA = ROOT.parent / "models" / "tessdata"
NER_MODEL = ROOT.parent / "models" / "chitragupta-pii-indic"
PAGES = 200
NAME, PAN, PHONE = "Priya Sharma", "ABCPE1234F", "9876543210"


def make_pdf(pages: int = PAGES) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for n in range(1, pages + 1):
        page = doc.new_page()
        page.insert_text((72, 72), f"Loan statement, page {n} of {pages}", fontsize=14)
        page.insert_text((72, 100), "Borrower: Priya Sharma", fontsize=11)
        page.insert_text((72, 118), "PAN: ABCPE1234F   Phone: 9876543210", fontsize=11)
        for row in range(12):
            y = 150 + row * 18
            page.insert_text(
                (72, y), f"2026-{(row % 12) + 1:02d}-05   EMI paid   12,500.00", fontsize=10
            )
        if n % 10 == 0:
            pic = pymupdf.open()
            p = pic.new_page(width=300, height=60)
            p.insert_text((10, 35), "Phone 9123456780", fontsize=18)
            png = p.get_pixmap(dpi=150).tobytes("png")
            page.insert_image(pymupdf.Rect(72, 420, 372, 480), stream=png)
    return doc.tobytes(garbage=3, deflate=True)


def make_receipt() -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (900, 320), "white")
    d = ImageDraw.Draw(img)
    lines = ["Delivery receipt", f"Customer Name: {NAME}", f"PAN: {PAN}", f"Phone: {PHONE}",
             "Item: Laptop   Total: 54,000"]  # fmt: skip
    for i, line in enumerate(lines):
        d.text((30, 25 + 55 * i), line, fill="black", font=ImageFont.load_default(size=30))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def name_left(prepared) -> str:
    """Is the borrower's or customer's name still in the sanitised copy? Checked locally."""
    if prepared.mime_type == "application/pdf":
        import pymupdf

        text = "".join(page.get_text() for page in pymupdf.open(stream=prepared.data))
    else:
        from PIL import Image

        from guard.extract.image import OcrConfig, ocr

        tess = str(TESSDATA) if TESSDATA.exists() else None
        text = ocr(Image.open(io.BytesIO(prepared.data)), OcrConfig(tessdata_dir=tess))
    return "yes (sent)" if "Priya" in text or "Sharma" in text else "no (covered)"


def ask_live(guard, prepared, question: str, model: str) -> str:
    from google import genai

    t = time.perf_counter()
    try:
        r = guard.chat_with_document(
            prepared, question, llm=genai.Client(), model=model, send="file"
        )
    except Exception as exc:  # noqa: BLE001 - report the provider error, counts only
        print(f"\nLive call failed: {exc}")
        return f"{model}: failed ({type(exc).__name__}: {str(exc)[:80]})"
    took = time.perf_counter() - t
    print("\nLive answer (restored, stays local):\n" + r.text)
    back = [v for v in (PAN, NAME) if v in r.text]
    return (
        f"{model}: {took:.1f} s; placeholders restored: {r.receipt.output.get('restored', 0)}; "
        f"real values in the answer: {', '.join(back) or 'none'}; name in the sent copy: "
        f"{name_left(prepared)}; reply PII: {r.receipt.output.get('new_pii_in_reply') or 'none'}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="ask Gemini (needs GEMINI_API_KEY)")
    ap.add_argument("--pages", type=int, default=PAGES)
    ap.add_argument("--model", default=DEFAULT_MODEL, help="Gemini model for --live")
    ap.add_argument("--mode", choices=["lite", "standard"], default="lite")
    args = ap.parse_args()

    tess = str(TESSDATA) if TESSDATA.exists() else None
    cfg = {"mode": args.mode, "tessdata_dir": tess}
    if args.mode == "standard" and NER_MODEL.exists():
        cfg["ner_model"] = str(NER_MODEL)
    guard = Guard(cfg)
    results = RESULTS.with_name(f"file_mode{'_standard' if args.mode == 'standard' else ''}.md")
    data = make_pdf(args.pages)
    t = time.perf_counter()
    prepared = prepare_file(guard, data, name="loan_statement.pdf")
    seconds = time.perf_counter() - t
    t = time.perf_counter()
    prepare_file(guard, data, name="loan_statement.pdf")
    cached = time.perf_counter() - t
    sent = SentFile(prepared.masked_name, prepared.mime_type, prepared.data, prepared.pages)
    check_limits(sent)  # raises if over Gemini's limits

    masked = {k.split(":")[0]: v for k, v in prepared.receipt.counts.items()}
    covered = ", ".join(f"{k} {v}" for k, v in sorted(masked.items()))
    removed = ", ".join(f"{k} {v}" for k, v in sorted(prepared.receipt.document["removed"].items()))
    per_page = seconds / prepared.pages
    lines = [
        '# send="file" (phase 18)',
        "",
        f"Generated by `eval/run_file_mode.py`. Synthetic PDF, {args.mode} mode, "
        "M1 (8 cores, 8 GB).",
        "",
        "| Measure | Value |",
        "| --- | --- |",
        f"| Pages | {prepared.pages} |",
        f"| Input size | {len(data) / 1024 / 1024:.1f} MB |",
        f"| Sanitised size | {len(prepared.data) / 1024 / 1024:.1f} MB (Gemini limit 50 MB) |",
        f"| Seconds to sanitise (incl. self-check) | {seconds:.0f} s ({per_page:.2f} s per page) |",
        f"| Second question (cached copy) | {cached * 1000:.0f} ms |",
        f"| Values covered | {sum(masked.values())} ({covered}) |",
        f"| Removed | {removed or '-'} |",
        f"| Borrower name in the sanitised copy | {name_left(prepared)} |",
    ]

    live_pdf = live_img = "skipped (no GEMINI_API_KEY)"
    if args.live and (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        small = prepare_file(guard, make_pdf(2), name="loan_statement.pdf")
        live_pdf = ask_live(
            guard, small, "Who is the borrower, what is their PAN, and how much is each EMI?",
            args.model,
        )  # fmt: skip
        receipt = prepare_file(guard, make_receipt(), name="receipt.png")
        live_img = ask_live(
            guard, receipt, "What is the customer's name, PAN and the total?", args.model
        )
    lines += [f"| Live Gemini, 2-page PDF | {live_pdf} |",
              f"| Live Gemini, receipt image | {live_img} |", ""]  # fmt: skip
    results.write_text("\n".join(lines), encoding="utf-8")
    print(results.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
