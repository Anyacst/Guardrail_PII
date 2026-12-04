"""SDK entry points that send text to the LLM without masking it."""

from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
import openai
from anthropic.types import TextBlock
from helpers import AADHAAR_SP, PHONE, FakeLLM, recoverable

from guard import Guard, guarded

SECRET_MSG = f"Mera Aadhaar {AADHAAR_SP} aur phone {PHONE}"


class Recorder:
    def __init__(self) -> None:
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=[], choices=[], output_text="")


def sent(obj) -> str:
    return json.dumps(obj, default=str)


def test_sdk_block_objects_in_history_are_masked():
    """Common Anthropic pattern: append `response.content` (TextBlock objects) to history.
    Those are not dicts, so they pass through unmasked. With wrap() the reply text was
    already restored, so it holds real values."""
    llm = FakeLLM()
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [TextBlock(type="text", text=SECRET_MSG)]},
        {"role": "user", "content": "thanks"},
    ]
    Guard().chat(history, llm)
    assert not recoverable(AADHAAR_SP, sent(llm.calls)), "Aadhaar from history reached the LLM"


def test_wrapped_openai_responses_api_is_masked():
    """wrap() covers chat.completions only; the Responses API passes straight through."""
    client = openai.OpenAI(api_key="test-key")
    rec = Recorder()
    client.responses = rec
    Guard().wrap(client).responses.create(model="m", input=SECRET_MSG)
    assert not recoverable(AADHAAR_SP, sent(rec.calls)), "raw text reached the API"


def test_wrapped_anthropic_beta_messages_is_masked():
    client = anthropic.Anthropic(api_key="test-key")
    rec = Recorder()
    client.beta = SimpleNamespace(messages=rec)
    Guard().wrap(client).beta.messages.create(
        model="m", max_tokens=10, messages=[{"role": "user", "content": SECRET_MSG}]
    )
    assert not recoverable(AADHAAR_SP, sent(rec.calls)), "raw text reached the API"


def test_guarded_decorator_masks_message_lists():
    """@guarded masks only top-level str arguments; a messages list goes out raw."""
    seen = []

    @guarded(Guard())
    def ask(messages):
        seen.append(messages)
        return "ok"

    ask([{"role": "user", "content": SECRET_MSG}])
    assert not recoverable(AADHAAR_SP, sent(seen)), "raw text reached the function"
