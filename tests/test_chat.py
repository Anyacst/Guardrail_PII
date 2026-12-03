"""Phase 3: chat(), adapters, wrap(), @guarded and the CLI. No network: SDK calls are faked."""

import json
from types import SimpleNamespace

import anthropic
import openai
import pytest
from anthropic.types import Message, TextBlock, ThinkingBlock
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice

from guard import ChatResult, Guard, GuardBlocked, LLMRefusal, guarded
from guard.cli import main as cli_main
from guard.detect.validators import verhoeff_check_digit
from guard.integrations import mask_content
from guard.llm.anthropic_adapter import DEFAULT_MODEL, AnthropicAdapter
from guard.llm.openai_adapter import OpenAIAdapter
from guard.sdk import PLACEHOLDER_NOTE

BASE = "23456789012"
AADHAAR = BASE + verhoeff_check_digit(BASE)
AADHAAR_SP = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"
USER = f"Mera Aadhaar {AADHAAR_SP}, PAN ABCPE1234F, UPI priya@okhdfc. Complaint likh do."
SECRETS = [AADHAAR_SP, AADHAAR, "ABCPE1234F", "priya@okhdfc"]


class FakeLLM:
    """Records what it was sent; replies with a fixed text."""

    def __init__(self, reply: str) -> None:
        self.reply, self.calls = reply, []

    def __call__(self, messages, system):
        self.calls.append({"messages": messages, "system": system})
        return self.reply


def assert_no_secrets(obj) -> None:
    dumped = json.dumps(obj, default=str)
    for s in SECRETS:
        assert s not in dumped, f"real value {s!r} reached the LLM"


# --- chat() --------------------------------------------------------------------------------


def test_chat_masks_calls_and_restores():
    llm = FakeLLM("Dear Sir, I (PAN <PAN_1>, UPI <UPI_1>) have not received my refund.")
    r = Guard().chat([{"role": "user", "content": USER}], llm, session="priya")
    assert isinstance(r, ChatResult)
    assert r.text == "Dear Sir, I (PAN ABCPE1234F, UPI priya@okhdfc) have not received my refund."
    assert r.reply_masked == llm.reply
    assert r.messages_masked[0]["content"] == (
        "Mera Aadhaar <AADHAAR_1>, PAN <PAN_1>, UPI <UPI_1>. Complaint likh do."
    )
    assert r.receipt.to_dict()["entities"] == {"mask": {"AADHAAR": 1, "PAN": 1, "UPI": 1}}
    assert PLACEHOLDER_NOTE in llm.calls[0]["system"]
    assert_no_secrets(llm.calls)


def test_chat_restores_changed_placeholders_and_reports_unknown():
    llm = FakeLLM("PAN_1 verified; [upi_1] ok; <PAN_9> unknown")
    r = Guard().chat([{"role": "user", "content": USER}], llm)
    assert r.text == "ABCPE1234F verified; priya@okhdfc ok; <PAN_9> unknown"
    assert r.restore_misses == ["<PAN_9>"]


def test_multi_turn_history_is_masked_again_with_same_placeholders():
    g = Guard()
    first = g.chat([{"role": "user", "content": USER}], FakeLLM("Got <PAN_1>."), session="s")
    history = [
        {"role": "user", "content": USER},
        {"role": "assistant", "content": first.text},  # restored: contains the real PAN
        {"role": "user", "content": "Is ABCPE1234F linked to my Aadhaar?"},
    ]
    llm = FakeLLM("Yes, <PAN_1> is linked to <AADHAAR_1>.")
    r = g.chat(history, llm, session="s")
    assert [m["content"] for m in llm.calls[0]["messages"]][1:] == [
        "Got <PAN_1>.",
        "Is <PAN_1> linked to my Aadhaar?",
    ]
    assert r.text == f"Yes, ABCPE1234F is linked to {AADHAAR_SP}."
    assert_no_secrets(llm.calls)


def test_system_prompt_is_masked_and_kept():
    llm = FakeLLM("ok")
    Guard().chat([{"role": "user", "content": "hi"}], llm, system="Customer PAN ABCPE1234F.")
    assert llm.calls[0]["system"].startswith("Customer PAN <PAN_1>.")
    assert_no_secrets(llm.calls)


def test_blocked_request_never_reaches_llm():
    llm = FakeLLM("should not be called")
    g = Guard({"actions": {"CARD": "block"}})
    with pytest.raises(GuardBlocked):
        g.chat([{"role": "user", "content": "card 4111 1111 1111 1111"}], llm)
    assert llm.calls == []


def test_unsupported_llm_type():
    with pytest.raises(TypeError):
        Guard().chat([{"role": "user", "content": "hi"}], llm=42)


def test_mask_content_blocks_and_rejects_files():
    from guard.core.receipt import Receipt

    out = mask_content(Guard(), [{"type": "text", "text": "PAN ABCPE1234F"}], "s", Receipt())
    assert out == [{"type": "text", "text": "PAN <PAN_1>"}]
    with pytest.raises(TypeError):
        mask_content(Guard(), [{"type": "image", "source": {}}], "s", Receipt())


# --- Anthropic adapter ---------------------------------------------------------------------


def anthropic_message(*blocks, stop_reason="end_turn", stop_details=None):
    return Message.model_construct(
        id="msg_test",
        type="message",
        role="assistant",
        model=DEFAULT_MODEL,
        content=list(blocks),
        stop_reason=stop_reason,
        stop_details=stop_details,
        usage=None,
    )


def text_block(t):
    return TextBlock.model_construct(type="text", text=t, citations=None)


class FakeCreate:
    def __init__(self, response):
        self.response, self.calls = response, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def anthropic_client(response):
    client = anthropic.Anthropic(api_key="test-key")
    client.messages = FakeCreate(response)
    client.beta = SimpleNamespace(messages=FakeCreate(response))
    return client


def test_anthropic_default_model_uses_refusal_fallback_and_skips_thinking():
    reply = anthropic_message(
        ThinkingBlock.model_construct(type="thinking", thinking="", signature="sig"),
        text_block("Your PAN <PAN_1> is valid."),
    )
    client = anthropic_client(reply)
    r = Guard().chat([{"role": "user", "content": USER}], client)
    call = client.beta.messages.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["fallbacks"] == "default"
    assert call["betas"] == ["server-side-fallback-2026-07-01"]
    assert call["max_tokens"] == 16000
    assert client.messages.calls == []
    assert r.text == "Your PAN ABCPE1234F is valid."
    assert_no_secrets(call["messages"])


def test_anthropic_model_without_fallback_uses_plain_create():
    client = anthropic_client(anthropic_message(text_block("ok")))
    Guard().chat([{"role": "user", "content": "hi"}], client, model="claude-haiku-5-5")
    assert client.messages.calls[0]["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in client.messages.calls[0]
    assert client.beta.messages.calls == []


def test_anthropic_refusal_raises():
    details = SimpleNamespace(category="cyber")
    client = anthropic_client(anthropic_message(stop_reason="refusal", stop_details=details))
    with pytest.raises(LLMRefusal) as exc:
        AnthropicAdapter(client).complete([{"role": "user", "content": "x"}], "sys")
    assert exc.value.category == "cyber"


# --- OpenAI adapter ------------------------------------------------------------------------


def openai_completion(text):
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


def test_openai_adapter_needs_model_and_sends_system_first():
    client, fake = openai_client(openai_completion("Got <UPI_1>"))
    with pytest.raises(ValueError):
        OpenAIAdapter(client)
    r = Guard().chat([{"role": "user", "content": USER}], client, model="some-model")
    sent = fake.calls[0]["messages"]
    assert sent[0]["role"] == "system" and PLACEHOLDER_NOTE in sent[0]["content"]
    assert r.text == "Got priya@okhdfc"
    assert_no_secrets(sent)


# --- wrap() --------------------------------------------------------------------------------


def test_wrap_anthropic_client():
    client = anthropic_client(anthropic_message(text_block("Hello <PAN_1>")))
    wrapped = Guard().wrap(client, session="u1")
    resp = wrapped.messages.create(
        model="claude-opus-5-5",
        max_tokens=100,
        system="PAN on file: ABCPE1234F",
        messages=[{"role": "user", "content": [{"type": "text", "text": USER}]}],
    )
    sent = client.messages.calls[0]
    assert_no_secrets(sent)
    assert sent["system"] == "PAN on file: <PAN_1>"
    assert resp.content[0].text == "Hello ABCPE1234F"
    assert wrapped.api_key == "test-key"  # everything else passes through
    assert wrapped.last_receipt.to_dict()["entities"]["mask"]["PAN"] == 2


def test_wrap_openai_client():
    client, fake = openai_client(openai_completion("Refund to <UPI_1>"))
    wrapped = Guard().wrap(client)
    resp = wrapped.chat.completions.create(
        model="some-model", messages=[{"role": "user", "content": USER}]
    )
    assert_no_secrets(fake.calls[0])
    assert resp.choices[0].message.content == "Refund to priya@okhdfc"


def test_wrap_rejects_unknown_client():
    with pytest.raises(TypeError):
        Guard().wrap(object())


# --- @guarded ------------------------------------------------------------------------------


def test_guarded_decorator():
    seen = []
    g = Guard()

    @g.guarded(session="d")
    def ask(prompt: str) -> str:
        seen.append(prompt)
        return "Noted <PAN_1>"

    assert ask("PAN ABCPE1234F") == "Noted ABCPE1234F"
    assert seen == ["PAN <PAN_1>"]


def test_module_level_guarded_uses_default_guard():
    @guarded()
    def echo(text: str) -> str:
        return text

    assert echo("PAN ABCPE1234F") == "PAN ABCPE1234F"  # masked in, restored out


# --- CLI -----------------------------------------------------------------------------------


def test_cli_scan_and_mask(tmp_path, capsys):
    f = tmp_path / "notes.txt"
    f.write_text(USER, encoding="utf-8")
    assert cli_main(["scan", str(f)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["entities"] == {"mask": {"AADHAAR": 1, "PAN": 1, "UPI": 1}}

    out = tmp_path / "clean.txt"
    assert cli_main(["mask", str(f), "-o", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == (
        "Mera Aadhaar <AADHAAR_1>, PAN <PAN_1>, UPI <UPI_1>. Complaint likh do."
    )


def test_cli_mask_blocked(tmp_path, capsys):
    cfg = tmp_path / "guard.yaml"
    cfg.write_text("actions:\n  CARD: block\n", encoding="utf-8")
    f = tmp_path / "t.txt"
    f.write_text("card 4111 1111 1111 1111", encoding="utf-8")
    assert cli_main(["--config", str(cfg), "mask", str(f)]) == 2
    assert "4111" not in capsys.readouterr().err
