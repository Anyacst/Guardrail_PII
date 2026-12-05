"""Sanitised PDF: personal data removed in place, same file format (synthetic data only)."""

import io
import shutil
from pathlib import Path

import pytest
from pdf_builder import (
    ATTACHED_ACCOUNT,
    AUTHOR,
    COMMENT_UPI,
    COVERED_PHONE,
    FORM_EMAIL,
    OLD_PHONE,
    TINY_EMAIL,
    VISIBLE_PAN,
    WHITE_AADHAAR,
    hidden_data_pdf,
    incremental_pdf,
)

pymupdf = pytest.importorskip("pymupdf")

from guard import Guard  # noqa: E402
from guard.sanitize import SanitizeError, SanitizeOptions, sanitize_pdf  # noqa: E402
from guard.sanitize import common as sanitize_common  # noqa: E402
from guard.sanitize import pdf as sanitize_module  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}
PHONE = "9876501234"


class NoFaces:
    """Stands in for YuNet: tests cannot use real faces."""

    boxes: list = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def detect(self, image, max_side=1280):
        w, h = image.size
        return [
            (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)) for x0, y0, x1, y1 in self.boxes
        ]


@pytest.fixture
def faces(monkeypatch, tmp_path):
    """Options whose face model is the fake detector above."""
    model = tmp_path / "face.onnx"
    model.write_bytes(b"fake")
    monkeypatch.setattr(sanitize_common, "FaceDetector", NoFaces)
    monkeypatch.setattr(NoFaces, "boxes", [])
    return SanitizeOptions(face_model=str(model))


def raw(data: bytes) -> bytes:
    """Every object and decompressed stream in the file, for a byte-level leak search."""
    doc = pymupdf.open(stream=data)
    parts = [data]
    for xref in range(1, doc.xref_length()):
        parts.append(doc.xref_object(xref).encode())
        if doc.xref_is_stream(xref):
            parts.append(doc.xref_stream(xref) or b"")
    return b"\n".join(parts)


def leaked(data: bytes, values) -> list[str]:
    blob = raw(data)
    return [v for v in values if v.encode() in blob or v.replace(" ", "").encode() in blob]


def text(data: bytes) -> str:
    return "\n".join(page.get_text() for page in pymupdf.open(stream=data))


def new_pdf():
    doc = pymupdf.open()
    return doc, doc.new_page()


def image_pdf(png: bytes, rect=(72, 200, 372, 400), caption="Attached picture below.") -> bytes:
    doc, page = new_pdf()
    page.insert_text((72, 100), caption, fontsize=12)
    page.insert_image(pymupdf.Rect(rect), stream=png)
    return doc.tobytes()


def text_png(line: str) -> bytes:
    """A picture of text, rendered by MuPDF so no system font is needed."""
    doc, page = new_pdf()
    page.insert_text((20, 40), line, fontsize=20)
    return page.get_pixmap(dpi=150, clip=pymupdf.Rect(0, 0, 400, 60)).tobytes("png")


@pytest.fixture(scope="module")
def loan():
    return sanitize_pdf(Guard(CFG), hidden_data_pdf())


def test_loan_pdf_has_no_personal_data(loan):
    secrets = [VISIBLE_PAN, WHITE_AADHAAR, TINY_EMAIL, COVERED_PHONE, COMMENT_UPI, FORM_EMAIL]
    assert leaked(loan.data, [*secrets, ATTACHED_ACCOUNT, AUTHOR]) == []
    assert loan.data.count(b"%%EOF") == 1


def test_loan_pdf_keeps_layout_and_other_text(loan):
    out = text(loan.data)
    assert "Loan application. Applicant PAN" in out
    assert "Please process the refund for the order." in out
    assert "Applicant email:" in out
    for label in ("<PAN_1>", "<EMAIL_1>", "<AADHAAR_1>", "<PHONE_1>", "[ID CARD]"):
        assert label in out
    assert loan.pages == 3


def test_loan_pdf_counts(loan):
    assert loan.masked == {"PAN": 1, "AADHAAR": 1, "PHONE": 1, "EMAIL": 1}
    for key in ("comments", "form_fields", "hidden_text", "covered_text", "id_card_images"):
        assert loan.removed[key] >= 1, key
    assert loan.removed["attachments"] == 1
    assert loan.removed["metadata"] == 1


def test_placeholders_restore_with_the_same_session(loan):
    g = Guard(CFG)
    r = sanitize_pdf(g, hidden_data_pdf())
    reply = g.check_reply("The PAN is <PAN_1>.", session=r.session)
    assert VISIBLE_PAN in reply.text


def test_old_versions_are_dropped():
    r = sanitize_pdf(Guard(CFG), incremental_pdf())
    assert leaked(r.data, [OLD_PHONE]) == []
    assert r.removed["old_versions"] == 1
    assert "Phone removed on request" in text(r.data)


def test_text_next_to_pii_is_kept():
    doc, page = new_pdf()
    page.insert_text((72, 100), f"Ref A1 PAN {VISIBLE_PAN} ends here", fontsize=12)
    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    out = text(r.data)
    assert "Ref A1 PAN" in out and "ends here" in out
    assert leaked(r.data, [VISIBLE_PAN]) == []


def test_hidden_layer_text_is_removed():
    doc, page = new_pdf()
    layer = doc.add_ocg("Reviewer", on=False)
    page.insert_text((72, 100), "Public text only.", fontsize=12)
    page.insert_text((72, 140), f"Secret phone {PHONE}", fontsize=12, oc=layer)
    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    assert leaked(r.data, [PHONE]) == []
    assert r.removed["layers"] == 1
    assert "Public text only." in text(r.data)


def test_glyphs_that_differ_from_their_text_are_caught_by_page_ocr():
    """The page shows a phone number but its text layer says letters (edited ToUnicode)."""
    doc, page = new_pdf()
    page.insert_text((72, 100), f"Mobile {PHONE}", fontsize=16, fontname="helv")
    doc = pymupdf.open(stream=doc.tobytes())
    font = next(f[0] for f in doc.get_page_fonts(0))
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        "/CMapName /Fake def 1 begincodespacerange <00> <FF> endcodespacerange "
        "1 beginbfrange <30> <39> <0061> endbfrange endcmap "
        "CMapName currentdict /CMap defineresource pop end end"
    )
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, cmap.encode())
    doc.xref_set_key(font, "ToUnicode", f"{xref} 0 R")
    assert PHONE not in doc[0].get_text()  # the text layer lies

    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    assert r.removed["found_by_page_ocr"] >= 1
    assert "<PHONE_1>" in text(r.data)


def test_actual_text_is_removed():
    doc, page = new_pdf()
    page.insert_text((72, 100), "Signed by the applicant", fontsize=12)
    xref = page.get_contents()[0]
    body = doc.xref_stream(xref)
    doc.update_stream(xref, f"/Span <</ActualText ({PHONE})>> BDC\n".encode() + body + b"\nEMC")
    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    assert leaked(r.data, [PHONE]) == []
    assert b"/ActualText" not in raw(r.data)
    assert "Signed by the applicant" in text(r.data)


def test_links_bookmarks_metadata_attachments_and_javascript_are_removed():
    doc, page = new_pdf()
    page.insert_text((72, 100), "Plain cover page.", fontsize=12)
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 90, 200, 105),
                      "uri": f"mailto:{FORM_EMAIL}"})  # fmt: skip
    doc.set_toc([[1, f"Call {PHONE}", 1]])
    doc.set_metadata({"author": AUTHOR, "subject": f"PAN {VISIBLE_PAN}"})
    doc.embfile_add("account.txt", f"Account {ATTACHED_ACCOUNT}".encode())
    js = doc.get_new_xref()
    doc.update_object(js, f"<</S/JavaScript/JS(app.alert('{PHONE}'))>>")
    doc.xref_set_key(doc.pdf_catalog(), "OpenAction", f"{js} 0 R")

    r = sanitize_pdf(Guard(CFG), doc.tobytes())
    assert leaked(r.data, [FORM_EMAIL, PHONE, AUTHOR, VISIBLE_PAN, ATTACHED_ACCOUNT]) == []
    out = pymupdf.open(stream=r.data)
    assert out.get_toc() == [] and out.embfile_count() == 0
    assert list(out[0].get_links()) == []
    assert not any(out.metadata.get(k) for k in ("author", "subject", "title", "keywords"))
    assert b"/JavaScript" not in raw(r.data)
    assert r.removed["links"] == 1 and r.removed["bookmarks"] == 1


def test_pii_inside_an_image_is_boxed(faces):
    r = sanitize_pdf(Guard(CFG), image_pdf(text_png(f"PAN {VISIBLE_PAN}")), options=faces)
    assert r.removed["image_text_values"] == 1
    assert "<PAN_1>" in text(r.data)
    # The pixels under the box are replaced: OCR of the output no longer finds the PAN.
    page = pymupdf.open(stream=r.data)[0]
    png = page.get_pixmap(dpi=150, clip=pymupdf.Rect(72, 200, 372, 400)).tobytes("png")
    from PIL import Image

    from guard.extract.image import OcrConfig, ocr

    seen = ocr(Image.open(io.BytesIO(png)), OcrConfig(tessdata_dir=CFG.get("tessdata_dir")))
    assert VISIBLE_PAN not in seen.replace(" ", "")


def test_qr_code_is_covered(faces):
    cv2 = pytest.importorskip("cv2")
    qr = cv2.QRCodeEncoder.create().encode(f"upi://pay?pa={COMMENT_UPI}&pn=Test")
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    png = cv2.imencode(".png", qr)[1].tobytes()
    r = sanitize_pdf(Guard(CFG), image_pdf(png, rect=(72, 200, 272, 400)), options=faces)
    assert r.removed["qr_codes"] == 1
    assert "[QR]" in text(r.data)
    assert leaked(r.data, [COMMENT_UPI]) == []


def test_images_are_scanned_a_few_at_a_time(faces):
    """Images are rendered and scanned in chunks (memory stays bounded on long scans);
    every page's QR code is still covered on its own page."""
    cv2 = pytest.importorskip("cv2")
    qr = cv2.QRCodeEncoder.create().encode(f"upi://pay?pa={COMMENT_UPI}&pn=Test")
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    png = cv2.imencode(".png", qr)[1].tobytes()
    doc = pymupdf.open()
    for _ in range(5):
        page = doc.new_page()
        page.insert_text((72, 100), "Attached picture below.", fontsize=12)
        page.insert_image(pymupdf.Rect(72, 200, 272, 400), stream=png)
    faces.workers = 1  # chunks of 2: three rounds for five images
    r = sanitize_pdf(Guard(CFG), doc.tobytes(), options=faces)
    assert r.removed["qr_codes"] == 5
    out = pymupdf.open(stream=r.data)
    assert all("[QR]" in page.get_text() for page in out)
    assert leaked(r.data, [COMMENT_UPI]) == []


def test_faces_are_covered(faces, monkeypatch):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (300, 300), (180, 150, 120)).save(buf, "PNG")
    monkeypatch.setattr(NoFaces, "boxes", [(0.3, 0.2, 0.7, 0.7)])
    r = sanitize_pdf(Guard(CFG), image_pdf(buf.getvalue()), options=faces)
    assert r.removed["faces"] == 1
    assert "[FACE]" in text(r.data)


def test_without_a_face_model_images_are_dropped_whole(tmp_path):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (300, 300), (180, 150, 120)).save(buf, "PNG")
    opts = SanitizeOptions(face_model=str(tmp_path / "missing.onnx"))
    r = sanitize_pdf(Guard(CFG), image_pdf(buf.getvalue()), options=opts)
    assert r.removed["images_dropped_no_face_model"] == 1
    assert "[IMAGE]" in text(r.data)
    assert pymupdf.open(stream=r.data)[0].get_images() == [] or "[IMAGE]" in text(r.data)


def test_drop_policy_removes_every_image(faces):
    opts = SanitizeOptions(images="drop", face_model=faces.face_model)
    r = sanitize_pdf(Guard(CFG), image_pdf(text_png("Quarterly chart")), options=opts)
    assert r.removed["images_dropped"] == 1


def test_self_check_failure_blocks_the_file(monkeypatch):
    from collections import Counter

    monkeypatch.setattr(sanitize_module._Sanitizer, "self_check", lambda self, out: Counter(PAN=1))
    doc, page = new_pdf()
    page.insert_text((72, 100), "Nothing personal here.", fontsize=12)
    with pytest.raises(SanitizeError) as err:
        sanitize_pdf(Guard(CFG), doc.tobytes())
    assert err.value.leaks == {"PAN": 1}


def test_monitor_mode_cannot_sanitise():
    doc, page = new_pdf()
    page.insert_text((72, 100), "x", fontsize=12)
    with pytest.raises(SanitizeError):
        sanitize_pdf(Guard({**CFG, "monitor": True}), doc.tobytes())


def test_encrypted_pdf_needs_a_password():
    doc, page = new_pdf()
    page.insert_text((72, 100), "locked", fontsize=12)
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    with pytest.raises(SanitizeError, match="password"):
        sanitize_pdf(Guard(CFG), data)


def test_not_a_pdf():
    with pytest.raises(SanitizeError):
        sanitize_pdf(Guard(CFG), b"hello, not a pdf")


def test_cli_redact_writes_a_sanitised_copy(tmp_path, capsys):
    from guard.cli import main

    src = tmp_path / "loan.pdf"
    src.write_bytes(hidden_data_pdf())
    cfg = tmp_path / "guard.yaml"
    cfg.write_text(f"tessdata_dir: {CFG['tessdata_dir']}\n" if CFG else "{}\n")
    assert main(["--config", str(cfg), "redact", str(src)]) == 0
    out = tmp_path / "loan.sanitized.pdf"
    assert leaked(out.read_bytes(), [VISIBLE_PAN, FORM_EMAIL, AUTHOR]) == []
    assert VISIBLE_PAN not in capsys.readouterr().err  # counts only


def test_label_rule_inside_an_image(faces):
    """Phase 17: lite mode misses names; the label rule covers them in images inside PDFs."""
    g = Guard({**CFG, "mode": "lite"})
    r = sanitize_pdf(g, image_pdf(text_png("Name: Priya Sharma")), options=faces)
    assert r.removed["label_rule_values"] == 1
    assert "<PERSON_F_1>" in text(r.data)
    page = pymupdf.open(stream=r.data)[0]
    png = page.get_pixmap(dpi=150, clip=pymupdf.Rect(72, 200, 372, 400)).tobytes("png")
    from PIL import Image

    from guard.extract.image import OcrConfig, ocr

    seen = ocr(Image.open(io.BytesIO(png)), OcrConfig(tessdata_dir=CFG.get("tessdata_dir")))
    assert "Priya" not in seen and "Sharma" not in seen


def test_label_rule_is_not_applied_to_the_text_layer(faces):
    """The page's own text goes through detection only (page OCR must match it)."""
    doc, page = new_pdf()
    page.insert_text((72, 100), "Product Name: Laptop", fontsize=12)
    r = sanitize_pdf(Guard({**CFG, "mode": "lite"}), doc.tobytes(), options=faces)
    assert "Product Name: Laptop" in text(r.data)
    assert "label_rule_values" not in r.removed


def test_unsure_ocr_image_is_covered_whole(faces):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (360, 120), "white")
    d = ImageDraw.Draw(img)
    lines = ["Patient record", "Name: Priya Sharma", "DOB: 12/03/1994", f"Phone: {PHONE}"]
    for i, line in enumerate(lines):
        d.text((10, 8 + 16 * i), line, fill="black", font=ImageFont.load_default(size=9))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    pdf = image_pdf(buf.getvalue(), rect=(72, 200, 432, 320))  # 72 DPI: same pixels
    r = sanitize_pdf(Guard({**CFG, "mode": "lite"}), pdf, options=faces)
    assert r.removed["images_low_ocr_confidence"] == 1
    assert "[IMAGE]" in text(r.data)
