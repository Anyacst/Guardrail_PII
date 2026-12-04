"""Phase 19: send="file" for Anthropic and OpenAI (fake clients: no key, no network) and the
`guard ask` command."""

import base64
import io
import shutil
from types import SimpleNamespace

import anthropic
import openai
import pytest
from anthropic.types import Message, TextBlock
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
from PIL import Image
from test_file_mode import CFG, PAN, PHONE, faces, ocr_of, receipt_png  # noqa: F401

from guard import Guard, LLMRefusal
from guard.cli import main as cli_main
from guard.documents import FILE_NOTE
from guard.llm import FileLimitError, LLMAdapter, SentFile
from guard.llm import anthropic_adapter as anth
from guard.llm import openai_adapter as oai
from guard.llm.anthropic_adapter import AnthropicAdapter
from guard.llm.openai_adapter import OpenAIAdapter

needs_ocr = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

PDF = SentFile("Loan <PAN_1>.pdf", "application/pdf", b"%PDF-1.4 sanitised", pages=2)
USER = [{"role": "user", "content": "What is the loan amount?"}]


def png(width=40, height=30) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buf, "PNG")
    return buf.getvalue()


# --- fake clients -----------------------------------------------------------------------------


class FakeCreate:
    def __init__(self, response):
        self.response, self.calls = response, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def anthropic_reply(text="ok", stop_reason="end_turn", stop_details=None):
    blocks = [TextBlock.model_construct(type="text", text=text, citations=None)] if text else []
    return Message.model_construct(
        id="msg_test", type="message", role="assistant", model=anth.DEFAULT_MODEL,
        content=blocks, stop_reason=stop_reason, stop_details=stop_details, usage=None,
    )  # fmt: skip


def anthropic_client(response):
    client = anthropic.Anthropic(api_key="test-key")
    client.messages = FakeCreate(response)
    client.beta = SimpleNamespace(messages=FakeCreate(response))
    return client


def openai_reply(text):
    msg = ChatCompletionMessage.model_construct(role="assistant", content=text)
    choice = Choice.model_construct(index=0, finish_reason="stop", message=msg)
    return ChatCompletion.model_construct(
        id="c", choices=[choice], created=0, model="m", object="chat.completion"
    )


def openai_client(response):
    client = openai.OpenAI(api_key="test-key")
    fake = FakeCreate(response)
    client.chat = SimpleNamespace(completions=fake)
    return client, fake


# --- Anthropic adapter ------------------------------------------------------------------------


def test_anthropic_pdf_is_a_cached_document_block_before_the_question():
    client = anthropic_client(anthropic_reply("Rs 5 lakh"))
    assert AnthropicAdapter(client).complete_file(PDF, USER, "sys") == "Rs 5 lakh"
    (call,) = client.beta.messages.calls  # default model keeps the refusal fallback path
    assert call["fallbacks"] == "default" and call["system"] == "sys"
    (msg,) = call["messages"]
    doc, text = msg["content"]
    assert doc == {
        "type": "document",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.standard_b64encode(PDF.data).decode(),
        },
        "title": "Loan <PAN_1>.pdf",
        "cache_control": {"type": "ephemeral"},
    }
    assert text == {"type": "text", "text": "What is the loan amount?"}


def test_anthropic_image_block_and_plain_create_for_other_models():
    client = anthropic_client(anthropic_reply())
    image = SentFile("photo.png", "image/png", png())
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        *USER,
    ]
    AnthropicAdapter(client, model="claude-haiku-5-5").complete_file(image, history, "")
    (call,) = client.messages.calls
    assert client.beta.messages.calls == []
    assert call["messages"][:2] == history[:2]  # earlier turns unchanged
    block = call["messages"][-1]["content"][0]
    assert block["type"] == "image" and block["cache_control"] == {"type": "ephemeral"}
    assert block["source"]["media_type"] == "image/png"
    assert base64.b64decode(block["source"]["data"]) == image.data
    assert "title" not in block


def test_anthropic_refusal_in_file_mode():
    details = SimpleNamespace(category="cyber")
    client = anthropic_client(anthropic_reply("", "refusal", details))
    with pytest.raises(LLMRefusal) as exc:
        AnthropicAdapter(client).complete_file(PDF, USER, "")
    assert exc.value.category == "cyber"


def test_anthropic_limits_are_checked_before_sending(monkeypatch):
    with pytest.raises(FileLimitError, match="600"):
        anth.check_limits(SentFile("x.pdf", "application/pdf", b"%PDF", pages=601))
    anth.check_limits(SentFile("x.pdf", "application/pdf", b"%PDF", pages=600))
    with pytest.raises(FileLimitError, match="100"):  # 200k-context model
        anth.check_limits(SentFile("x.pdf", "application/pdf", b"%PDF", 101), "claude-haiku-4-5")
    with pytest.raises(FileLimitError, match="PDF, PNG or JPEG"):
        anth.check_limits(SentFile("x.gif", "image/gif", b"GIF89a"))
    with pytest.raises(FileLimitError, match="8000 px"):
        anth.check_limits(SentFile("x.png", "image/png", png(8001, 10)))
    anth.check_limits(SentFile("x.png", "image/png", png(8000, 10)))
    monkeypatch.setattr(anth, "IMAGE_MAX_BYTES", 100)
    with pytest.raises(FileLimitError, match="10 MB"):
        anth.check_limits(SentFile("x.png", "image/png", png()))
    monkeypatch.setattr(anth, "REQUEST_MAX_BYTES", anth._TEXT_MARGIN + 10)
    with pytest.raises(FileLimitError, match="128 MB"):
        anth.check_limits(SentFile("x.pdf", "application/pdf", b"%PDF-1.4 " * 10))
    client = anthropic_client(anthropic_reply())
    with pytest.raises(FileLimitError):
        AnthropicAdapter(client).complete_file(PDF.__class__("x", "image/gif", b"G"), USER, "")
    assert client.beta.messages.calls == [] and client.messages.calls == []


@needs_ocr
def test_anthropic_gets_only_the_sanitised_image(faces):  # noqa: F811
    client = anthropic_client(anthropic_reply("Your PAN is <PAN_1>."))
    original = receipt_png()
    r = Guard(CFG).chat_with_document(original, f"Call {PHONE}?", llm=client, send="file")
    (call,) = client.beta.messages.calls
    block, question = call["messages"][0]["content"]
    sent = base64.b64decode(block["source"]["data"])
    assert sent != original and block["type"] == "image"
    seen = ocr_of(sent)
    assert PAN not in seen and "<PAN_1>" in seen
    assert PHONE not in question["text"]
    assert FILE_NOTE in call["system"]
    assert r.text == f"Your PAN is {PAN}." and r.receipt.document["sent"] == "file"


def test_pdf_file_mode_with_anthropic(faces):  # noqa: F811
    pymupdf = pytest.importorskip("pymupdf")
    if shutil.which("tesseract") is None:
        pytest.skip("needs tesseract")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), f"Applicant PAN {PAN}.", fontsize=12)
    client = anthropic_client(anthropic_reply("PAN <PAN_1>"))
    r = Guard(CFG).chat_with_document(doc.tobytes(), "PAN?", llm=client, send="file")
    block = client.beta.messages.calls[0]["messages"][0]["content"][0]
    sent = base64.b64decode(block["source"]["data"])
    assert block["type"] == "document" and PAN.encode() not in sent
    assert r.text == f"PAN {PAN}"


# --- OpenAI adapter ---------------------------------------------------------------------------


def test_openai_pdf_is_a_file_part_with_data_url_and_masked_name():
    client, fake = openai_client(openai_reply("Rs 5 lakh"))
    assert OpenAIAdapter(client, "some-model").complete_file(PDF, USER, "sys") == "Rs 5 lakh"
    (call,) = fake.calls
    system, user = call["messages"]
    assert system == {"role": "system", "content": "sys"}
    part, text = user["content"]
    data_url = "data:application/pdf;base64," + base64.b64encode(PDF.data).decode()
    assert part == {
        "type": "file",
        "file": {"filename": "Loan <PAN_1>.pdf", "file_data": data_url},
    }
    assert text == {"type": "text", "text": "What is the loan amount?"}


def test_openai_image_is_an_image_url_part():
    client, fake = openai_client(openai_reply("ok"))
    image = SentFile("photo.jpg", "image/jpeg", b"\xff\xd8\xff sanitised")
    OpenAIAdapter(client, "m").complete_file(image, USER, "")
    part = fake.calls[0]["messages"][1]["content"][0]
    assert part == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(image.data).decode()},
    }


def test_openai_limits(monkeypatch):
    with pytest.raises(FileLimitError, match="PDF, PNG or JPEG"):
        oai.check_limits(SentFile("x.webp", "image/webp", b"RIFF"))
    monkeypatch.setattr(oai, "FILE_MAX_BYTES", 10)
    with pytest.raises(FileLimitError, match="50 MB"):
        oai.check_limits(PDF)
    client, fake = openai_client(openai_reply("ok"))
    with pytest.raises(FileLimitError):
        OpenAIAdapter(client, "m").complete_file(PDF, USER, "")
    assert fake.calls == []


@needs_ocr
def test_openai_gets_only_the_sanitised_image(faces):  # noqa: F811
    client, fake = openai_client(openai_reply("PAN is <PAN_1>"))
    original = receipt_png()
    r = Guard(CFG).chat_with_document(original, "PAN?", client, "some-model", send="file")
    url = fake.calls[0]["messages"][1]["content"][0]["image_url"]["url"]
    sent = base64.b64decode(url.split(",", 1)[1])
    assert url.startswith("data:image/png;base64,") and sent != original
    assert PAN not in ocr_of(sent)
    assert r.text == f"PAN is {PAN}"


# --- guard ask --------------------------------------------------------------------------------


class RecordingLLM(LLMAdapter):
    """Fake provider for the CLI: records what it was sent, replies with a fixed text."""

    def __init__(self, reply):
        self.reply, self.text_calls, self.file_calls = reply, [], []

    def complete(self, messages, system, **kwargs):
        self.text_calls.append(messages)
        return self.reply

    def complete_file(self, file, messages, system, warnings=None, **kwargs):
        self.file_calls.append((file, messages))
        return self.reply


@pytest.fixture
def fake_llm(monkeypatch):
    llm, made = RecordingLLM("Your PAN is <PAN_1>."), []

    def make(provider):
        made.append(provider)
        return llm

    monkeypatch.setattr("guard.cli._make_client", make)
    llm.made = made
    return llm


def test_ask_text_mode(fake_llm, tmp_path, capsys):
    note = tmp_path / "note.txt"
    note.write_text(f"Customer PAN {PAN}, phone {PHONE}.")
    assert cli_main(["ask", str(note), "What is the PAN?"]) == 0
    out, err = capsys.readouterr()
    assert out.strip() == f"Your PAN is {PAN}."  # restored answer on stdout
    assert fake_llm.made == ["gemini"]  # default provider
    sent = str(fake_llm.text_calls)
    assert PAN not in sent and PHONE not in sent and "<PAN_1>" in sent
    assert "Privacy receipt" in err
    assert PAN not in err and PHONE not in err  # receipt: counts only


@needs_ocr
def test_ask_file_mode(fake_llm, faces, tmp_path, capsys):  # noqa: F811
    path = tmp_path / "receipt.png"
    path.write_bytes(receipt_png())
    args = ["ask", str(path), "PAN?", "--send", "file", "--llm", "anthropic"]
    assert cli_main(args) == 0
    out, err = capsys.readouterr()
    assert out.strip() == f"Your PAN is {PAN}."
    assert fake_llm.made == ["anthropic"]
    ((file, _),) = fake_llm.file_calls
    assert file.data != path.read_bytes() and file.mime_type == "image/png"
    assert "sanitised copy was sent" in err and PAN not in err


def test_ask_errors_are_clear_and_non_zero(fake_llm, monkeypatch, tmp_path, capsys):
    note = tmp_path / "note.txt"
    note.write_text("hello")
    assert cli_main(["ask", str(tmp_path / "missing.pdf"), "?"]) == 2
    assert "no such file" in capsys.readouterr().err

    # file mode on a text file: refused before anything is sent
    assert cli_main(["ask", str(note), "?", "--send", "file"]) == 2
    assert "PDF, PNG or JPEG" in capsys.readouterr().err
    assert fake_llm.file_calls == []

    def no_sdk(provider):
        raise ImportError("no module")

    monkeypatch.setattr("guard.cli._make_client", no_sdk)
    assert cli_main(["ask", str(note), "?", "--llm", "openai"]) == 1
    assert "guard-pii[openai]" in capsys.readouterr().err


def test_ask_blocked_and_limit_errors(monkeypatch, tmp_path, capsys):
    note = tmp_path / "note.txt"
    note.write_text(f"PAN {PAN}")

    class Over(RecordingLLM):
        def complete(self, messages, system, **kwargs):
            raise FileLimitError("PDF has 700 pages; claude takes up to 600")

    monkeypatch.setattr("guard.cli._make_client", lambda p: Over("x"))
    assert cli_main(["ask", str(note), "?"]) == 2
    assert "over the provider's limits" in capsys.readouterr().err

    monkeypatch.setattr("guard.cli._make_client", lambda p: RecordingLLM("Call 9811122233"))
    cfg = tmp_path / "guard.yaml"
    cfg.write_text("output_leak: block\n")
    assert cli_main(["--config", str(cfg), "ask", str(note), "?"]) == 2
    err = capsys.readouterr().err
    assert "blocked" in err and "9811122233" not in err and PAN not in err


def test_ask_needs_a_file_capable_llm(monkeypatch, tmp_path, capsys):
    path = tmp_path / "x.pdf"
    path.write_bytes(b"%PDF-1.4")

    class TextOnly(LLMAdapter):
        def complete(self, messages, system, **kwargs):
            return ""

    monkeypatch.setattr("guard.cli._make_client", lambda p: TextOnly())
    assert cli_main(["ask", str(path), "?", "--send", "file"]) == 2
    assert "send='file' is not supported" in capsys.readouterr().err
