"""An offline stand-in for an LLM, so the demo runs without an API key or internet.

It replies with the placeholders it was given, like a real model would, and writes one of
them in a changed form ("PAN_1" without brackets) to show tolerant restore. It can also
"leak" a made-up phone number to show the reply check.
"""

from __future__ import annotations

import re
from typing import Any

PLACEHOLDER = re.compile(r"<([A-Z_]+?)_(\d+)>")
FAKE_AGENT_PHONE = "9811122233"


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))


class DemoAI:
    def __init__(self, simulate_leak: bool = False) -> None:
        self.simulate_leak = simulate_leak

    def __call__(self, messages: list[dict], system: str) -> str:
        text = _text_of(messages[-1]["content"])
        found = list(dict.fromkeys(m.group(0) for m in PLACEHOLDER.finditer(text)))
        by_type: dict[str, str] = {}
        for ph in found:
            by_type.setdefault(PLACEHOLDER.fullmatch(ph).group(1), ph)  # type: ignore[union-attr]

        person = next((v for k, v in by_type.items() if k.startswith("PERSON")), "the customer")
        details = [ph for ph in found if not ph.startswith("<PERSON")]
        if "<document" in text:
            lines = [
                "Summary of the document:",
                f"- It concerns {person}.",
                f"- Personal details mentioned: {', '.join(details) or 'none'}.",
                "- Request: process the pending refund.",
            ]
        else:
            lines = [
                "Dear Sir/Madam,",
                "",
                f"I, {person}, am writing about a refund that has not reached me.",
            ]
            if details:
                lines.append("My details: " + ", ".join(details) + ".")
            lines += ["", "Please look into this at the earliest.", "", "Regards,", person]
        reply = "\n".join(lines)
        # Write one placeholder the way models sometimes do: without the angle brackets.
        if "<PAN_1>" in reply:
            reply = reply.replace("<PAN_1>", "PAN_1", 1)
        if self.simulate_leak:
            reply += f"\n\nP.S. For quick help, call our agent on {FAKE_AGENT_PHONE}."
        return reply
