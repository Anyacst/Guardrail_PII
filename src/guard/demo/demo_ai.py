"""An offline stand-in for an LLM, so the demo runs without an API key or internet.

It replies with the placeholders it was given, like a real model would, and writes one of
them in a changed form ("PAN_1" without brackets) to show tolerant restore. It can also
"leak" a made-up phone number to show the reply check.

In `send="file"` mode it reads the sanitised copy with guard's own extraction (text layer,
OCR) and describes what it received: file type, pages and the placeholders it can see.

Asked for the attacker check (`guard.audit`), it attacks offline: it reads what it received
(text, or the sanitised file through OCR) and lists every value guard's own detectors find.
"""

from __future__ import annotations

import json
import re
from typing import Any

from guard.audit import AUDIT_MARKER
from guard.extract.image import OcrConfig
from guard.llm.base import LLMAdapter, Messages, SentFile

PLACEHOLDER = re.compile(r"<([A-Z_]+?)_(\d+)>")
FAKE_AGENT_PHONE = "9811122233"
MARKERS = re.compile(r"\[(QR|FACE|IDCARD|IMAGE)\]")
KINDS = {"application/pdf": "PDF", "image/png": "PNG image", "image/jpeg": "JPEG image"}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))


class DemoAI(LLMAdapter):
    def __init__(self, simulate_leak: bool = False, ocr: OcrConfig | None = None) -> None:
        self.simulate_leak = simulate_leak
        self.ocr = ocr

    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        if AUDIT_MARKER in system:
            return self._attack(_text_of(messages[-1]["content"]))
        return self(messages, system)

    def _read(self, file: SentFile) -> str:
        from guard.extract.loader import extract_bytes

        doc = extract_bytes(file.data, file.name, self.ocr or OcrConfig(), workers=1)
        return doc.llm_text()

    @staticmethod
    def _attack(text: str) -> str:
        """Every personal value a regex attacker can read, as the JSON the audit asks for."""
        from guard.sdk import Guard

        found = Guard({"mode": "lite"}).scan(text, "demo-attacker").entities()
        items = [{"type": e.type, "value": e.value, "page": None} for e in found]
        return json.dumps({"found": items})

    def complete_file(
        self,
        file: SentFile,
        messages: Messages,
        system: str,
        warnings: list[str] | None = None,
        **kwargs: Any,
    ) -> str:
        """Describes the sanitised copy it received, as read by guard's own extraction."""
        text = self._read(file)
        if AUDIT_MARKER in system:
            return self._attack(text)
        seen = re.sub(r"\s+", "", text)  # OCR may split "<PAN_1>" into pieces
        found = list(dict.fromkeys(m.group(0) for m in PLACEHOLDER.finditer(seen)))
        removed = [m.replace("IDCARD", "ID CARD") for m in MARKERS.findall(seen)]
        pages = f", {file.pages} page(s)" if file.mime_type == "application/pdf" else ""
        lines = [
            f"I received one file: a {KINDS.get(file.mime_type, file.mime_type)}{pages}, "
            f'{max(1, len(file.data) // 1024)} KB, named "{file.name}".',
            f"Placeholders I can see in it: {', '.join(found) or 'none'}.",
            f"Parts removed on purpose: {', '.join(dict.fromkeys(removed)) or 'none'}.",
            f"Your question was: {_text_of(messages[-1]['content'])}",
        ]
        reply = "\n".join(lines)
        if self.simulate_leak:
            reply += f"\n\nP.S. For quick help, call our agent on {FAKE_AGENT_PHONE}."
        return reply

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
