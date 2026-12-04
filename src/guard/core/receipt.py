"""Per-request audit record. Holds counts and names only, never raw personal data."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from guard.core.rail import Action

NAMES = {
    "AADHAAR": "Aadhaar",
    "PAN": "PAN",
    "GSTIN": "GSTIN",
    "IFSC": "IFSC",
    "UPI": "UPI ID",
    "PHONE": "phone number",
    "EMAIL": "email",
    "CARD": "card number",
    "BANK_ACCOUNT": "bank account",
    "VEHICLE": "vehicle number",
    "DOB": "date of birth",
    "PERSON": "name",
    "ADDRESS": "address",
}
DOC_PARTS = {
    "metadata": "file metadata (author, title)",
    "hidden_text": "hidden text (white, tiny, off-page or formatted as hidden)",
    "covered_text": "text under black boxes",
    "old_version": "older versions or tracked deletions",
    "exif": "photo details (EXIF, GPS)",
    "qr": "QR codes",
    "blocked_image": "ID card images (blocked)",
}


def _list(counts: dict[str, int]) -> str:
    return ", ".join(f"{n} {NAMES.get(k, k.lower())}" for k, n in sorted(counts.items()))


@dataclass(slots=True)
class Receipt:
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    action: Action = Action.ALLOW
    monitor: bool = False
    counts: Counter[str] = field(default_factory=Counter)  # "PAN:mask" -> 2
    rails_run: list[str] = field(default_factory=list)
    block_reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # "rail_name:ExceptionType"
    warnings: list[str] = field(default_factory=list)  # e.g. possible prompt injection
    document: dict[str, Any] = field(default_factory=dict)  # file findings, counts only
    output: dict[str, Any] = field(default_factory=dict)  # reply check, counts only

    def count(self, entity_type: str, action: Action) -> None:
        self.counts[f"{entity_type}:{action.value}"] += 1

    def merge(self, other: Receipt) -> Receipt:
        """Combine another request's receipt into this one (e.g. every message of a chat)."""
        self.action = Action.strongest([self.action, other.action])
        self.monitor = self.monitor or other.monitor
        self.counts.update(other.counts)
        self.rails_run += [r for r in other.rails_run if r not in self.rails_run]
        self.block_reasons += other.block_reasons
        self.errors += other.errors
        self.warnings += [w for w in other.warnings if w not in self.warnings]
        self.document = self.document or dict(other.document)
        self.output = self.output or dict(other.output)
        return self

    def to_text(self) -> str:
        """Plain-language summary for the person whose data it is. Counts only, no values."""
        d = self.to_dict()
        ents = d["entities"]
        lines = [f"Privacy receipt (request {self.request_id[:8]})"]
        if self.monitor:
            lines.append("Monitor mode: nothing was changed, this only shows what would happen.")
        if self.action is Action.BLOCK:
            lines.append("Blocked: " + "; ".join(self.block_reasons or ["policy"]))
        masked = ents.get("mask", {})
        if masked:
            lines.append(
                f"Hidden before sending to the AI: {sum(masked.values())} ({_list(masked)})"
            )
            lines.append(
                "The real values stayed on this device; the AI saw placeholders such as <PAN_1>."
            )
        elif self.action is not Action.BLOCK:
            lines.append("No personal data found in what was sent.")
        if ents.get("allow"):
            lines.append(f"Sent as is (allowed by settings): {_list(ents['allow'])}")
        doc = self.document
        if doc.get("sent") == "file":
            removed = doc.get("removed") or {}
            lines.append(
                f"File: a sanitised copy was sent ({doc.get('pages', 1)} page(s), "
                f"{doc.get('format', 'file')}); personal data in it is covered by boxes"
                + (f"; removed: {_list(removed)}" if removed else "")
            )
        elif doc:
            not_sent = [f"{doc[k]} {label}" for k, label in DOC_PARTS.items() if doc.get(k)]
            pages = f"{doc['pages']} page(s)" if doc.get("pages") else "read"
            ocr_part = f"; {doc['ocr']} read by OCR" if doc.get("ocr") else ""
            lines.append(f"File: {pages}{ocr_part}")
            if not_sent:
                lines.append("Found in the file but not sent: " + "; ".join(not_sent))
            if doc.get("hidden_pii"):
                lines.append(f"Personal data inside those parts: {_list(doc['hidden_pii'])}")
        out = self.output
        if out:
            new = out.get("new_pii_in_reply") or {}
            if not new:
                lines.append("AI reply: no new personal data found.")
            elif out.get("action") == "mask":
                lines.append(f"AI reply: removed {_list(new)} the AI wrote on its own.")
            else:
                lines.append(f"AI reply: contained {_list(new)} ({out.get('action')}).")
            lines.append(
                f"Restored in the answer: {out.get('restored', 0)} placeholder(s)"
                + (
                    f"; {out['restore_misses']} could not be restored"
                    if out.get("restore_misses")
                    else ""
                )
            )
        for w in self.warnings:
            lines.append(f"Warning: {w}")
        if self.errors:
            lines.append(f"Checks that failed (request blocked to be safe): {len(self.errors)}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        by_action: dict[str, dict[str, int]] = {}
        for key, n in sorted(self.counts.items()):
            etype, action = key.rsplit(":", 1)
            by_action.setdefault(action, {})[etype] = n
        return {
            "request_id": self.request_id,
            "action": self.action.value,
            "monitor": self.monitor,
            "entities": by_action,
            "rails_run": list(self.rails_run),
            "block_reasons": list(self.block_reasons),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            **({"document": dict(self.document)} if self.document else {}),
            **({"output": dict(self.output)} if self.output else {}),
        }
