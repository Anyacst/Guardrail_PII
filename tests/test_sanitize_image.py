"""Phase 16: sanitised JPG/PNG images (synthetic images only)."""

import io
import shutil
from collections import Counter
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from guard import Guard
from guard.extract.image import OcrConfig, ocr, read_qr
from guard.sanitize import SanitizeError, SanitizeOptions, sanitize_image
from guard.sanitize import common as sanitize_common
from guard.sanitize import image as image_module

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}
OCR = OcrConfig(tessdata_dir=CFG.get("tessdata_dir"))
FIXTURES = Path(__file__).parent / "fixtures"
PAN, PHONE, NAME = "ABCPE1234F", "9876543210", "Priya Sharma"


class NoFaces:
    """Stands in for YuNet: tests cannot use real faces."""

    boxes: list = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def detect(self, image, max_side=1280):
        w, h = image.size
        return [(int(a * w), int(b * h), int(c * w), int(d * h)) for a, b, c, d in self.boxes]


@pytest.fixture
def opts(monkeypatch, tmp_path):
    model = tmp_path / "face.onnx"
    model.write_bytes(b"fake")
    monkeypatch.setattr(sanitize_common, "FaceDetector", NoFaces)
    monkeypatch.setattr(NoFaces, "boxes", [])
    return SanitizeOptions(face_model=str(model))


def text_image(lines, size=(900, 300), mode="RGB", bg="white") -> Image.Image:
    img = Image.new(mode, size, bg)
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=30)
    for i, line in enumerate(lines):
        d.text((30, 30 + 60 * i), line, fill="black", font=font)
    return img


def encode(img: Image.Image, fmt="PNG", **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


RECEIPT = ["Product Delivery Receipt", f"PAN: {PAN}", f"Phone: {PHONE}", "Order: Laptop"]


def seen(data: bytes) -> str:
    return ocr(Image.open(io.BytesIO(data)), OCR).replace(" ", "")


def test_receipt_values_are_boxed(opts):
    r = sanitize_image(Guard(CFG), encode(text_image(RECEIPT)), options=opts)
    out = seen(r.data)
    assert PAN not in out and PHONE not in out
    assert "<PAN_1>" in out and "<PHONE_1>" in out
    assert "Laptop" in out and "Receipt" in out  # the rest stays readable
    assert r.masked == {"PAN": 1, "PHONE": 1} and r.format == "PNG"
    assert r.size == (900, 300)


def test_placeholders_restore_with_the_session(opts):
    g = Guard(CFG)
    r = sanitize_image(g, encode(text_image(RECEIPT)), options=opts)
    assert PAN in g.check_reply("PAN is <PAN_1>", session=r.session).text


def test_jpeg_metadata_is_removed(opts):
    exif = Image.Exif()
    exif[0x010E] = f"Photo of {NAME}"  # ImageDescription
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (12.0, 58.0, 0.0)
    src = encode(text_image(RECEIPT), "JPEG", exif=exif, comment=f"by {NAME}".encode())
    before = Image.open(io.BytesIO(src))
    assert before.getexif().get_ifd(0x8825)  # the test image really has GPS

    r = sanitize_image(Guard(CFG), src, options=opts)
    after = Image.open(io.BytesIO(r.data))
    assert r.format == "JPEG" and after.format == "JPEG"
    assert not after.getexif() and "comment" not in after.info
    assert NAME.encode() not in r.data
    assert r.removed["exif"] == 1 and r.removed["gps"] == 1 and r.removed["comments"] == 1


def test_exif_orientation_is_applied_before_boxing(opts):
    exif = Image.Exif()
    exif[0x0112] = 6  # viewer rotates 90 degrees
    sideways = text_image(RECEIPT).rotate(90, expand=True)  # stored sideways
    r = sanitize_image(Guard(CFG), encode(sideways, "JPEG", exif=exif), options=opts)
    assert r.size == (900, 300)  # upright, as a viewer shows it
    assert PAN not in seen(r.data)


def test_png_text_chunks_are_removed(opts):
    info = PngInfo()
    info.add_text("Author", NAME)
    r = sanitize_image(Guard(CFG), encode(text_image(["Hello"]), pnginfo=info), options=opts)
    assert NAME.encode() not in r.data
    assert not getattr(Image.open(io.BytesIO(r.data)), "text", {})
    assert r.removed["text_chunks"] == 1


def test_transparent_png_keeps_alpha(opts):
    img = text_image(RECEIPT, mode="RGBA", bg=(255, 255, 255, 0))
    r = sanitize_image(Guard(CFG), encode(img), options=opts)
    assert Image.open(io.BytesIO(r.data)).mode == "RGBA"


def test_qr_code_is_covered(opts):
    cv2 = pytest.importorskip("cv2")
    qr = cv2.QRCodeEncoder.create().encode("upi://pay?pa=priya@okhdfc&pn=Test")
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    canvas = Image.new("RGB", (600, 400), "white")
    canvas.paste(Image.fromarray(qr).convert("RGB"), (40, 40))
    r = sanitize_image(Guard(CFG), encode(canvas), options=opts)
    assert r.removed["qr_codes"] == 1
    assert read_qr(Image.open(io.BytesIO(r.data))) == []


def test_faces_are_covered(opts, monkeypatch):
    monkeypatch.setattr(NoFaces, "boxes", [(0.3, 0.2, 0.7, 0.8)])
    monkeypatch.setattr(image_module, "_self_check", lambda *a, **k: Counter())  # fake detector
    img = Image.new("RGB", (400, 400), (180, 150, 120))
    r = sanitize_image(Guard(CFG), encode(img), options=opts)
    assert r.removed["faces"] == 1
    px = Image.open(io.BytesIO(r.data)).getpixel((125, 85))  # box corner, clear of the label
    assert px[0] < 80  # the face area is a dark solid box


def test_id_card_is_covered_whole(opts):
    data = (FIXTURES / "id_card_specimen.png").read_bytes()
    r = sanitize_image(Guard(CFG), data, options=opts)
    assert r.removed["id_card_images"] == 1
    out = Image.open(io.BytesIO(r.data)).convert("L")
    assert out.getpixel((5, 5)) < 80 and out.getpixel((out.width - 5, out.height - 5)) < 80


def test_without_a_face_model_images_are_covered_whole(tmp_path):
    opts = SanitizeOptions(face_model=str(tmp_path / "missing.onnx"))
    r = sanitize_image(Guard(CFG), encode(text_image(RECEIPT)), options=opts)
    assert r.removed["images_dropped_no_face_model"] == 1


def test_drop_policy_covers_the_image(opts):
    drop = SanitizeOptions(images="drop", face_model=opts.face_model)
    r = sanitize_image(Guard(CFG), encode(text_image(["Quarterly chart"])), options=drop)
    assert r.removed["images_dropped"] == 1


def test_clean_image_is_left_readable(opts):
    r = sanitize_image(Guard(CFG), encode(text_image(["Quarterly sales went up"])), options=opts)
    assert r.masked == {} and r.removed == {}
    assert "Quarterly" in seen(r.data)


def test_self_check_failure_blocks_the_file(opts, monkeypatch):
    monkeypatch.setattr(image_module, "_self_check", lambda *a, **k: Counter(PAN=1))
    with pytest.raises(SanitizeError) as err:
        sanitize_image(Guard(CFG), encode(text_image(["Hello"])), options=opts)
    assert err.value.leaks == {"PAN": 1}


@pytest.mark.parametrize("fmt", ["GIF", "BMP"])
def test_other_formats_are_refused(opts, fmt):
    with pytest.raises(SanitizeError, match="unsupported"):
        sanitize_image(Guard(CFG), encode(text_image(["x"]), fmt), options=opts)


def test_unreadable_and_monitor_mode(opts):
    with pytest.raises(SanitizeError, match="not a readable image"):
        sanitize_image(Guard(CFG), b"not an image", options=opts)
    with pytest.raises(SanitizeError, match="monitor"):
        sanitize_image(Guard({**CFG, "monitor": True}), encode(text_image(["x"])), options=opts)


def test_cli_redact_image(opts, tmp_path, monkeypatch, capsys):
    from guard.cli import main

    monkeypatch.setattr(sanitize_common, "DEFAULT_FACE_MODEL", Path(opts.face_model))
    src = tmp_path / "receipt.png"
    src.write_bytes(encode(text_image(RECEIPT)))
    cfg = tmp_path / "guard.yaml"
    cfg.write_text(f"tessdata_dir: {CFG['tessdata_dir']}\n" if CFG else "{}\n")
    assert main(["--config", str(cfg), "redact", str(src)]) == 0
    out = tmp_path / "receipt.sanitized.png"
    assert PAN not in seen(out.read_bytes())
    assert PAN not in capsys.readouterr().err
    assert main(["--config", str(cfg), "redact", str(tmp_path / "x.gif")]) == 2


def test_placeholder_boxes_are_not_mistaken_for_a_qr_code(opts):
    form = [
        "Application form",
        "Email: test.user@example.org",
        "Mobile: 6123456789",
        "Aadhaar: 4918 2736 4507",
        f"PAN: {PAN}",
    ]  # these boxes once looked like a QR code to OpenCV
    r = sanitize_image(Guard(CFG), encode(text_image(form, size=(1000, 640))), options=opts)
    assert r.masked == {"EMAIL": 1, "PHONE": 1, "AADHAAR": 1, "PAN": 1}


def test_decodable_qr_in_output_is_a_leak():
    cv2 = pytest.importorskip("cv2")
    qr = cv2.QRCodeEncoder.create().encode("upi://pay?pa=priya@okhdfc")
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    canvas = Image.new("RGB", (600, 400), "white")
    canvas.paste(Image.fromarray(qr).convert("RGB"), (40, 40))
    everything = [(0, 0, 599, 399)]  # even inside a drawn box, a readable code counts
    leaks = image_module._self_check(Guard(CFG), "s", encode(canvas), OCR, None, False, everything)
    assert leaks["qr_codes"] == 1


# --- phase 17: label rule and low OCR confidence (lite mode: names are not detected) ---------

PATIENT = ["Patient record", f"Name: {NAME}", "Father's Name: Ramesh Kumar Verma"]
TINY = ["Patient record", f"Name: {NAME}", "DOB: 12/03/1994", f"Phone: {PHONE}  PAN: {PAN}"]


def tiny_image() -> Image.Image:
    return text_image_px(TINY, px=9, size=(360, 120))


def text_image_px(lines, px, size) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text(
            (10, 8 + int(px * 1.8) * i), line, fill="black", font=ImageFont.load_default(size=px)
        )
    return img


def test_names_after_labels_are_covered_in_lite_mode(opts):
    g = Guard({**CFG, "mode": "lite"})
    r = sanitize_image(g, encode(text_image(PATIENT, size=(1000, 260))), options=opts)
    out = seen(r.data)
    assert "Priya" not in out and "Sharma" not in out and "Ramesh" not in out
    assert "Name:" in out and "Patient" in out  # labels stay readable
    assert r.removed["label_rule_values"] == 2 and r.masked["PERSON"] == 2
    assert NAME in g.check_reply("Dear <PERSON_F_1>", session=r.session).text


def test_label_rule_off_leaves_names(opts):
    opts.label_rule = False
    g = Guard({**CFG, "mode": "lite"})
    r = sanitize_image(g, encode(text_image(PATIENT, size=(1000, 260))), options=opts)
    assert "Priya" in seen(r.data) and "label_rule_values" not in r.removed


def test_unsure_ocr_covers_the_whole_image(opts):
    g = Guard({**CFG, "mode": "lite"})
    r = sanitize_image(g, encode(tiny_image()), options=opts)
    assert r.removed["images_low_ocr_confidence"] == 1
    out = Image.open(io.BytesIO(r.data)).convert("L")
    assert out.getpixel((2, 2)) < 80 and out.getpixel((out.width - 3, out.height - 3)) < 80


def test_unsure_ocr_fallback_can_be_switched_off(opts):
    """Tesseract: Apple Vision misreads the tiny label, the self-check finds the date and the
    image is refused (fail closed), which hides the switch this test is about."""
    opts.low_conf_fallback = False
    g = Guard({**CFG, "mode": "lite", "ocr_engine": "tesseract"})
    r = sanitize_image(g, encode(tiny_image()), options=opts)
    assert "images_low_ocr_confidence" not in r.removed


# --- transparency (found with a downloaded grey+alpha QR code PNG) --------------------------


def test_qr_drawn_only_in_alpha_is_covered(opts):
    cv2 = pytest.importorskip("cv2")
    qr = cv2.QRCodeEncoder.create().encode("upi://pay?pa=priya@okhdfc&pn=Test")
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    # Grey+alpha, every pixel the same grey: the code exists only in the alpha channel.
    alpha = Image.new("L", (600, 400), 0)
    alpha.paste(Image.fromarray(255 - qr), (40, 40))
    img = Image.merge("LA", (Image.new("L", (600, 400), 0), alpha))
    r = sanitize_image(Guard(CFG), encode(img), options=opts)
    assert r.removed["qr_codes"] == 1
    out = Image.open(io.BytesIO(r.data))
    assert out.mode == "RGBA"
    assert read_qr(out) == [] and read_qr(out.convert("RGB")) == []  # both ways of viewing it


def test_black_text_on_transparent_background_is_read(opts):
    img = text_image([f"PAN {PAN}", f"Mobile {PHONE}"], mode="RGBA", bg=(0, 0, 0, 0))
    r = sanitize_image(Guard(CFG), encode(img), options=opts)
    assert r.masked.get("PAN") == 1 and r.masked.get("PHONE") == 1
    out = Image.open(io.BytesIO(r.data))
    for view in (out, out.convert("RGB")):  # alpha honoured, and alpha dropped
        text = ocr(view, OCR).replace(" ", "")
        assert PAN not in text and PHONE not in text


def test_comb_box_fields_are_read_and_covered(opts):
    """One letter per printed box: the box sides hide the letters from Tesseract."""
    img = Image.new("RGB", (1100, 260), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=30)
    for row, (label, value) in enumerate([("PAN", PAN), ("Mobile", PHONE)]):
        y = 40 + row * 100
        d.text((20, y + 8), label, fill="black", font=font)
        for i, ch in enumerate(value):
            x = 200 + i * 50
            d.rectangle((x, y, x + 44, y + 50), outline="black", width=2)
            d.text((x + 12, y + 8), ch, fill="black", font=font)
    r = sanitize_image(Guard(CFG), encode(img), options=opts)
    assert r.masked == {"PAN": 1, "PHONE": 1}
    out = Image.open(io.BytesIO(r.data))
    from guard.sanitize.images import ocr_words, words_to_text

    text = words_to_text(ocr_words(out, OCR))[0].replace(" ", "")
    assert PAN not in text and PHONE not in text


def test_plain_text_image_gets_no_second_pass():
    from guard.sanitize.images import without_box_lines

    assert without_box_lines(text_image(["Name Priya Sharma", "Phone 9876543210"])) is None


def test_label_rule_tolerates_one_ocr_slip_in_long_labels():
    from guard.sanitize.common import find_labels
    from guard.sanitize.images import Word

    def words(*texts):
        return [Word(t, (i * 50, 0, i * 50 + 40, 20), (1, 1, 1)) for i, t in enumerate(texts)]

    assert [h[2] for h in find_labels(words("Date", "of", "Barth:", "05/11/2001"))] == ["DOB"]
    assert find_labels(words("Contract:", "2024", "lease")) == []  # one-word labels: exact only
