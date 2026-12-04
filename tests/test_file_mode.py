"""Phase 18: send="file" with Gemini (fake client: no key, no network) and the Gemini adapter."""

import io
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont

from guard import Guard
from guard.documents import FILE_NOTE, prepare_file
from guard.extract.image import OcrConfig, ocr
from guard.llm import CallableAdapter, FileLimitError, LLMRefusal, SentFile, as_adapter
from guard.llm.gemini_adapter import GeminiAdapter, check_limits
from guard.sanitize import SanitizeError
from guard.sanitize import common as sanitize_common
from guard.sanitize import image as image_module

needs_ocr = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"mode": "lite", **({"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {})}
PAN, PHONE = "ABCPE1234F", "9876543210"


# --- fake Gemini client ----------------------------------------------------------------------


def reply(text="", finish="STOP", block=None, thought=None):
    parts = [SimpleNamespace(text=text, thought=None)]
    if thought:
        parts.insert(0, SimpleNamespace(text=thought, thought=True))
    cand = SimpleNamespace(content=SimpleNamespace(parts=parts), finish_reason=finish)
    return SimpleNamespace(
        candidates=[cand] if text or finish != "STOP" else [],
        prompt_feedback=SimpleNamespace(block_reason=block) if block else None,
    )


class FakeFiles:
    def __init__(self, states=("ACTIVE",), fail_delete=False):
        self.uploads, self.deleted, self.states, self.fail_delete = (
            [],
            [],
            list(states),
            fail_delete,
        )

    def upload(self, *, file, config):
        self.uploads.append({"data": file.read(), **config})
        return SimpleNamespace(name="files/1", uri="https://fake/files/1", state=self.states.pop(0))

    def get(self, *, name):
        return SimpleNamespace(name=name, uri="https://fake/files/1", state=self.states.pop(0))

    def delete(self, *, name):
        if self.fail_delete:
            raise ConnectionError("network down")
        self.deleted.append(name)


class FakeModels:
    def __init__(self, response):
        self.response, self.calls = response, []

    def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self.response


class FakeGemini:
    def __init__(self, text="ok", response=None, **files):
        self.files = FakeFiles(**files)
        self.models = FakeModels(response or reply(text))


def adapter(text="ok", **kw) -> GeminiAdapter:
    return GeminiAdapter(FakeGemini(text, **kw), poll_seconds=0)


@pytest.fixture
def faces(monkeypatch, tmp_path):
    """Default face model replaced by a fake that finds no faces."""

    class NoFaces:
        def __init__(self, *a, **k):
            pass

        def detect(self, image, max_side=1280):
            return []

    model = tmp_path / "face.onnx"
    model.write_bytes(b"fake")
    monkeypatch.setattr(sanitize_common, "FaceDetector", NoFaces)
    monkeypatch.setattr(sanitize_common, "DEFAULT_FACE_MODEL", model)


def receipt_png() -> bytes:
    img = Image.new("RGB", (900, 260), "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(["Delivery receipt", f"PAN: {PAN}", f"Phone: {PHONE}"]):
        d.text((30, 30 + 60 * i), line, fill="black", font=ImageFont.load_default(size=30))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def ocr_of(data: bytes) -> str:
    cfg = OcrConfig(tessdata_dir=CFG.get("tessdata_dir"))
    return ocr(Image.open(io.BytesIO(data)), cfg).replace(" ", "")


# --- send="file" ------------------------------------------------------------------------------


@needs_ocr
def test_only_the_sanitised_image_is_uploaded(faces):
    g, llm = Guard(CFG), adapter("Your PAN is <PAN_1>.")
    original = receipt_png()
    r = g.chat_with_document(original, "What is my PAN?", llm=llm, send="file")

    (up,) = llm.client.files.uploads
    assert up["data"] != original and up["mime_type"] == "image/png"
    seen = ocr_of(up["data"])
    assert PAN not in seen and PHONE not in seen and "<PAN_1>" in seen
    assert llm.client.files.deleted == ["files/1"]  # removed from Gemini after the reply
    assert r.text == f"Your PAN is {PAN}."  # restored
    assert r.receipt.document["sent"] == "file"
    assert "sanitised copy was sent" in r.receipt.to_text()
    assert PAN not in r.receipt.to_text()


@needs_ocr
def test_request_carries_file_part_question_and_notes(faces):
    llm = adapter()
    Guard(CFG).chat_with_document(receipt_png(), f"Call me on {PHONE}", llm=llm, send="file")
    (call,) = llm.client.models.calls
    (content,) = call["contents"]
    assert content["role"] == "user"
    assert content["parts"][0]["file_data"]["mime_type"] == "image/png"
    assert PHONE not in content["parts"][1]["text"]  # the question is masked too
    assert FILE_NOTE in call["config"]["system_instruction"]


@needs_ocr
def test_file_name_is_masked(faces, tmp_path):
    path = tmp_path / f"Receipt_{PAN}.png"
    path.write_bytes(receipt_png())
    llm = adapter()
    r = Guard(CFG).chat_with_document(path, "Summarise", llm=llm, send="file")
    name = llm.client.files.uploads[0]["display_name"]
    assert PAN not in name and "<PAN_1>" in name
    assert r.messages_masked[0]["content"][0]["name"] == name
    assert "data" not in r.messages_masked[0]["content"][0]  # what was sent: described, not copied


@needs_ocr
def test_sanitising_failure_blocks_before_upload(faces, monkeypatch):
    monkeypatch.setattr(image_module, "_self_check", lambda *a, **k: Counter(PAN=1))
    llm = adapter()
    with pytest.raises(SanitizeError):
        Guard(CFG).chat_with_document(receipt_png(), "What?", llm=llm, send="file")
    assert llm.client.files.uploads == []


@needs_ocr
def test_follow_up_questions_reuse_the_sanitised_copy(faces, monkeypatch):
    g, calls = Guard(CFG), []
    real = image_module.sanitize_image

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr("guard.sanitize.sanitize_image", counting)
    data = receipt_png()
    first = prepare_file(g, data)
    assert prepare_file(g, data) is first and len(calls) == 1


def test_other_file_types_are_refused():
    llm = adapter()
    with pytest.raises(ValueError, match="PDF, PNG or JPEG"):
        Guard(CFG).chat_with_document(b"plain text, not a file", "?", llm=llm, send="file")
    assert llm.client.files.uploads == []


def test_llm_without_file_mode_fails_before_sanitising(monkeypatch):
    monkeypatch.setattr(
        "guard.documents.prepare_file", lambda *a, **k: pytest.fail("must not sanitise")
    )
    with pytest.raises(NotImplementedError, match="send='file'"):
        Guard(CFG).chat_with_document(b"%PDF-1.4", "?", llm=lambda m, s: "x", send="file")


def test_send_must_be_text_or_file():
    with pytest.raises(ValueError, match="send"):
        Guard(CFG).chat_with_document(b"x", "?", llm=CallableAdapter(lambda m, s: ""), send="pdf")


def test_pdf_file_mode(faces):
    pymupdf = pytest.importorskip("pymupdf")
    if shutil.which("tesseract") is None:
        pytest.skip("needs tesseract")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), f"Loan application. Applicant PAN {PAN}.", fontsize=12)
    llm = adapter("The PAN is <PAN_1>.")
    r = Guard(CFG).chat_with_document(doc.tobytes(), "PAN?", llm=llm, send="file")
    up = llm.client.files.uploads[0]
    assert up["mime_type"] == "application/pdf" and up["data"].startswith(b"%PDF-")
    assert PAN.encode() not in up["data"]
    text = "".join(p.get_text() for p in pymupdf.open(stream=up["data"]))
    assert PAN not in text and "<PAN_1>" in text
    assert r.text == f"The PAN is {PAN}." and r.receipt.document["pages"] == 1


# --- Gemini adapter ---------------------------------------------------------------------------

PDF = SentFile("doc.pdf", "application/pdf", b"%PDF-1.4 sanitised", pages=2)


def test_limits_are_checked_before_upload():
    with pytest.raises(FileLimitError, match="1,000"):
        check_limits(SentFile("x.pdf", "application/pdf", b"%PDF", pages=1001))
    with pytest.raises(FileLimitError, match="50 MB"):
        check_limits(SentFile("x.pdf", "application/pdf", b"0" * (50 * 1024 * 1024 + 1)))
    with pytest.raises(FileLimitError, match="PDF, PNG or JPEG"):
        check_limits(SentFile("x.gif", "image/gif", b"GIF89a"))
    llm = adapter()
    with pytest.raises(FileLimitError):
        llm.complete_file(SentFile("x.pdf", "application/pdf", b"%", 1001), [_user()], "")
    assert llm.client.files.uploads == []


def _user(text="question"):
    return {"role": "user", "content": text}


def test_waits_until_the_upload_is_active():
    llm = adapter("done", states=("PROCESSING", "PROCESSING", "ACTIVE"))
    assert llm.complete_file(PDF, [_user()], "sys") == "done"
    assert llm.client.files.states == []


def test_failed_processing_still_deletes_the_upload():
    llm = adapter(states=("PROCESSING", "FAILED"))
    with pytest.raises(RuntimeError, match="FAILED"):
        llm.complete_file(PDF, [_user()], "")
    assert llm.client.files.deleted == ["files/1"]


def test_refusal_raises_and_still_deletes():
    llm = GeminiAdapter(FakeGemini(response=reply(block="PROHIBITED_CONTENT")))
    with pytest.raises(LLMRefusal, match="PROHIBITED_CONTENT"):
        llm.complete_file(PDF, [_user()], "")
    assert llm.client.files.deleted == ["files/1"]
    empty = GeminiAdapter(FakeGemini(response=reply(finish="SAFETY")))
    with pytest.raises(LLMRefusal, match="SAFETY"):
        empty.complete([_user()], "")


def test_failed_delete_is_a_receipt_warning_not_an_error():
    llm, warnings = adapter("answer", fail_delete=True), []
    assert llm.complete_file(PDF, [_user()], "", warnings) == "answer"
    assert "could not be deleted" in warnings[0] and "48 hours" in warnings[0]


def test_text_chat_maps_roles_and_skips_thoughts():
    llm = GeminiAdapter(FakeGemini(response=reply("Hello <PERSON_1>", thought="reasoning")))
    msgs = [_user("hi"), {"role": "assistant", "content": "hello"}, _user("my name?")]
    assert llm.complete(msgs, "be brief", temperature=0) == "Hello <PERSON_1>"
    (call,) = llm.client.models.calls
    assert [c["role"] for c in call["contents"]] == ["user", "model", "user"]
    assert call["config"] == {"system_instruction": "be brief", "temperature": 0}
    assert call["model"] == "gemini-3.5-flash-lite"


def test_guard_chat_with_gemini_masks_and_restores():
    llm = adapter("Noted, <PHONE_1>.")
    r = Guard(CFG).chat([{"role": "user", "content": f"My phone is {PHONE}"}], llm=llm)
    sent = llm.client.models.calls[0]["contents"][0]["parts"][0]["text"]
    assert PHONE not in sent and r.text == f"Noted, {PHONE}."


def test_gemini_client_is_recognised():
    class Client:  # looks like google.genai.Client to as_adapter
        pass

    Client.__module__ = "google.genai.client"
    a = as_adapter(Client(), model="gemini-4-hydrogen")
    assert isinstance(a, GeminiAdapter) and a.model == "gemini-4-hydrogen"


def test_last_usage_reads_token_counts():
    response = reply("answer")
    response.usage_metadata = SimpleNamespace(
        prompt_token_count=1200, candidates_token_count=8, total_token_count=1208
    )
    llm = GeminiAdapter(FakeGemini(response=response), poll_seconds=0)
    assert llm.last_usage is None
    llm.complete_file(PDF, [_user()], "")
    assert llm.last_usage == {"prompt": 1200, "candidates": 8, "total": 1208}
    bare = adapter("no usage")  # response without usage_metadata
    bare.complete([_user()], "")
    assert bare.last_usage is None
