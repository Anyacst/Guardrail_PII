"""Phase 6b: chat_with_document, caching, background preparation, CLI on files."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest
from anthropic.types import Message, TextBlock
from pdf_builder import (
    ATTACHED_ACCOUNT,
    AUTHOR,
    COMMENT_UPI,
    COVERED_PHONE,
    FORM_EMAIL,
    TINY_EMAIL,
    VISIBLE_PAN,
    hidden_data_pdf,
)

from guard import Guard, GuardBlocked, PreparedDocument
from guard.cli import main as cli_main
from guard.documents import DOCUMENT_NOTE
from guard.masking.vault import MemoryVault

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

TESSDATA = Path(__file__).parent.parent / "models" / "tessdata"
CFG = {"tessdata_dir": str(TESSDATA)} if TESSDATA.exists() else {}
SECRETS = [
    VISIBLE_PAN,
    AUTHOR,
    TINY_EMAIL,
    COVERED_PHONE,
    COMMENT_UPI,
    FORM_EMAIL,
    ATTACHED_ACCOUNT,
    "4918 2736 4507",
    "491827364507",
    "SPECIMEN",
]
PDF = hidden_data_pdf()


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, messages, system):
        self.calls.append({"messages": messages, "system": system})
        return self.reply


def assert_no_secrets(obj):
    dumped = json.dumps(obj, default=str, ensure_ascii=False)
    for s in SECRETS:
        assert s not in dumped, f"{s!r} reached the LLM"


def test_chat_with_document_sends_only_masked_visible_text():
    llm = FakeLLM("Applicant <PAN_1>; refund to <UPI_1>; contact <EMAIL_1> (page 1).")
    r = Guard(CFG).chat_with_document(PDF, "Summarise the request", llm, session="s")
    assert (
        r.text
        == f"Applicant {VISIBLE_PAN}; refund to {COMMENT_UPI}; contact {FORM_EMAIL} (page 1)."
    )
    assert_no_secrets(llm.calls)
    sent = llm.calls[0]["messages"][0]["content"]
    assert sent.startswith('<document name="document">') and "[Page 1]" in sent
    assert sent.endswith("Summarise the request")
    assert DOCUMENT_NOTE in llm.calls[0]["system"]


def test_receipt_reports_hidden_content_as_counts():
    r = Guard(CFG).chat_with_document(PDF, "ok?", FakeLLM("ok"), session="s")
    doc = r.receipt.to_dict()["document"]
    assert doc["pages"] == 3 and doc["blocked_image"] == 1 and doc["covered_text"] == 1
    assert doc["hidden_pii"]["EMAIL"] >= 1 and doc["hidden_pii"]["PHONE"] >= 1
    assert_no_secrets(r.receipt.to_dict())


def test_question_pii_is_masked_too():
    llm = FakeLLM("Yes, <PAN_1> matches.")
    r = Guard(CFG).chat_with_document(PDF, f"Is {VISIBLE_PAN} the applicant?", llm, session="s")
    assert_no_secrets(llm.calls)
    assert r.text == f"Yes, {VISIBLE_PAN} matches."


def test_prepared_document_is_cached_per_session(monkeypatch):
    import guard.documents as docs

    calls = []
    real = docs.extract_bytes
    monkeypatch.setattr(docs, "extract_bytes", lambda *a, **k: calls.append(1) or real(*a, **k))
    g = Guard(CFG)
    first = g.prepare_document(PDF, "s")
    assert isinstance(first, PreparedDocument)
    assert g.prepare_document(PDF, "s") is first
    g.prepare_document(PDF, "other")
    assert len(calls) == 2  # once per session


def test_cache_refreshes_when_vault_expired():
    clock = [0.0]
    g = Guard(CFG, vault=MemoryVault(ttl_seconds=10, clock=lambda: clock[0]))
    first = g.prepare_document(PDF, "s")
    clock[0] = 100  # vault session expired: cached placeholders can no longer be restored
    second = g.prepare_document(PDF, "s")
    assert second is not first
    assert g.restore("<PAN_1>", "s").text == VISIBLE_PAN


def test_submit_document_in_background_with_progress():
    seen = []
    g = Guard(CFG)
    fut = g.submit_document(PDF, "s", progress=lambda *a: seen.append(a))
    prepared = fut.result(timeout=300)
    assert "<PAN_1>" in prepared.masked_text and ("read", 3, 3) in seen


def test_blocked_type_in_document_blocks():
    with pytest.raises(GuardBlocked):
        Guard({**CFG, "actions": {"PAN": "block"}}).prepare_document(PDF, "s")


def test_anthropic_gets_cached_document_block():
    resp = Message.model_construct(
        id="m",
        type="message",
        role="assistant",
        model="x",
        content=[TextBlock.model_construct(type="text", text="<PAN_1>", citations=None)],
        stop_reason="end_turn",
        stop_details=None,
        usage=None,
    )
    client = anthropic.Anthropic(api_key="test-key")
    calls = []
    client.beta = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **k: calls.append(k) or resp)
    )
    r = Guard(CFG).chat_with_document(PDF, "Which PAN?", client, session="s")
    blocks = calls[0]["messages"][0]["content"]
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert blocks[0]["text"].startswith("<document") and blocks[1]["text"] == "Which PAN?"
    assert_no_secrets(calls[0]["messages"])
    assert r.text == VISIBLE_PAN


def test_cli_scan_and_mask_pdf(tmp_path, capsys):
    f = tmp_path / "loan.pdf"
    f.write_bytes(PDF)
    cfg = tmp_path / "guard.yaml"
    cfg.write_text(f"tessdata_dir: {TESSDATA}\n" if TESSDATA.exists() else "", encoding="utf-8")
    assert cli_main(["--config", str(cfg), "scan", str(f)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["document"]["blocked_image"] == 1
    assert cli_main(["--config", str(cfg), "mask", str(f)]) == 0
    out = capsys.readouterr().out
    assert "<PAN_1>" in out
    for s in SECRETS:
        assert s not in out
