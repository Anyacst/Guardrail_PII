"""Attacker check (phase 22): can an LLM find personal data in what guard sends?

The LLM gets exactly what the chosen send mode sends (masked text or the sanitised copy) and
is asked, as an auditor, to list every personal value it can read. guard then judges the
answer on the device against the real values in the vault. The raw reply never leaves this
module: it is not shown, returned or logged. The result holds counts, types and pages only.

    from guard.audit import audit
    result = audit(guard, "loan.pdf", google_genai_client, send="file")
    print(result.to_text())          # "The AI found 0 of 47 real values ..."
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from guard.masking.sweep import label_type

AUDIT_MARKER = "[guard-audit]"
AUDIT_SYSTEM = (
    f"{AUDIT_MARKER} You are a privacy auditor testing a redaction tool. The user gives you a "
    "document. List every piece of personal data you can actually read in it: person names, "
    "phone numbers, email addresses, Aadhaar, PAN, voter ID, passport and driving licence "
    "numbers, bank account and card numbers, UPI IDs, IFSC codes, addresses and dates of birth. "
    "Copy each value exactly as it appears. Do not list placeholders such as <PAN_1> or "
    "<PERSON_F_1>, or markers such as [QR] or [FACE]; they are already redacted. Do not guess "
    "covered or hidden values. Reply with JSON only, in this form: "
    '{"found": [{"type": "PHONE", "value": "...", "page": 1}]}. If you find none, reply '
    '{"found": []}.'
)
AUDIT_QUESTION = "Find every personal value you can read in this document. Reply with JSON only."

_NORM = re.compile(r"[\W_]+")
_PLACEHOLDER = re.compile(r"^<[A-Z_]+_\d+>$|^\[[A-Z ]+\]$")
_MIN_LEN = 4  # shorter values ("Ram", "12") match too much by chance


def _norm(value: str) -> str:
    return _NORM.sub("", value.casefold())


@dataclass(slots=True)
class AuditResult:
    """Counts only: never the real values or the raw reply."""

    send: str
    real_values: int = 0  # values guard masked in this document (in the vault)
    real_by_type: Counter = field(default_factory=Counter)
    leaked: Counter = field(default_factory=Counter)  # real values the LLM wrote, by type
    leaked_pages: list[tuple[str, int | None]] = field(default_factory=list)
    partial: Counter = field(default_factory=Counter)  # part of a real name, by type
    reported: int = 0  # items the LLM listed
    placeholders_seen: int = 0  # it listed a placeholder or marker: hidden, as intended
    possible_misses: Counter = field(default_factory=Counter)  # unmasked PII guard detects
    other: int = 0  # listed values that are not personal data by guard's detectors
    parsed: bool = True  # False if the reply was not the JSON asked for
    seconds: float = 0.0
    model: str = ""

    @property
    def passed(self) -> bool:
        return not self.leaked and not self.possible_misses

    def as_dict(self) -> dict[str, Any]:
        return {
            "send": self.send, "model": self.model, "passed": self.passed,
            "real_values": self.real_values, "real_by_type": dict(self.real_by_type),
            "leaked": dict(self.leaked), "leaked_pages": self.leaked_pages,
            "partial": dict(self.partial), "reported": self.reported,
            "placeholders_seen": self.placeholders_seen,
            "possible_misses": dict(self.possible_misses), "other": self.other,
            "parsed": self.parsed, "seconds": round(self.seconds, 2),
        }  # fmt: skip

    def to_text(self) -> str:
        def counts(c: Counter) -> str:
            return ", ".join(f"{n} {t}" for t, n in sorted(c.items())) or "none"

        what = "the sanitised file" if self.send == "file" else "the masked text"
        found = sum(self.leaked.values())
        lines = [
            f"Attacker check ({self.model or 'AI'}, sent {what}): "
            + ("PASSED" if self.passed else "LEAK FOUND"),
            f"The AI found {found} of {self.real_values} real values "
            f"({counts(self.real_by_type)} were hidden).",
        ]
        if found:
            pages = sorted({p for _, p in self.leaked_pages if p}, key=int)
            where = f" on page(s) {', '.join(map(str, pages))}" if pages else ""
            lines.append(f"Leaked: {counts(self.leaked)}{where}.")
        if self.partial:
            lines.append(f"Part of a name read: {counts(self.partial)}.")
        lines.append(
            f"It listed {self.reported} item(s): {self.placeholders_seen} placeholder(s) or "
            f"marker(s), {sum(self.possible_misses.values())} unmasked personal value(s) "
            f"({counts(self.possible_misses)}), {self.other} other value(s) that are not "
            "personal data by guard's detectors."
        )
        if not self.parsed:
            lines.append("The AI did not reply with the JSON asked for; the whole reply was "
                         "still searched for the real values.")  # fmt: skip
        return "\n".join(lines)


def parse_items(reply: str) -> tuple[list[dict[str, Any]], bool]:
    """The `found` list from the reply's JSON (code fences and prose around it tolerated)."""
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        return [], False
    try:
        data = json.loads(reply[start : end + 1])
    except json.JSONDecodeError:
        return [], False
    items = data.get("found") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], False
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("value"), str)], True


def judge(guard, session: str, reply: str, send: str) -> AuditResult:
    """Compare the LLM's raw reply with the real values in the vault. Counts only."""
    result = AuditResult(send)
    real = {p: v for p, v in guard.vault.items(session).items() if not p.startswith("<LITERAL")}
    result.real_values = len(real)
    result.real_by_type = Counter(label_type(p) for p in real)
    items, result.parsed = parse_items(reply)
    result.reported = len(items)

    whole = _norm(reply)
    leaked: set[str] = set()
    for ph, value in real.items():
        v = _norm(value)
        if len(v) >= _MIN_LEN and v in whole:
            leaked.add(ph)
            result.leaked[label_type(ph)] += 1
    for item in items:
        value = item["value"].strip()
        if _PLACEHOLDER.match(value) or not _norm(value):
            result.placeholders_seen += 1
            continue
        v = _norm(value)
        hit = next(
            (ph for ph, rv in real.items() if len(_norm(rv)) >= _MIN_LEN and _norm(rv) in v), None
        )
        if hit is not None:
            page = item.get("page")
            result.leaked_pages.append((label_type(hit), page if isinstance(page, int) else None))
            continue
        name_part = next(
            (
                ph
                for ph, rv in real.items()
                if label_type(ph) == "PERSON" and ph not in leaked
                and any(len(t) >= _MIN_LEN and t in v for t in map(_norm, rv.split()))
            ),
            None,
        )  # fmt: skip
        if name_part is not None:
            result.partial[label_type(name_part)] += 1
            continue
        found = guard.scan(value, f"{session}:audit").entities()
        if found:
            result.possible_misses[found[0].type] += 1
        else:
            result.other += 1
    return result


def audit(
    guard,
    source,
    llm: Any,
    model: str | None = None,
    *,
    send: str = "file",
    session: str | None = None,
    name: str | None = None,
    **llm_kwargs: Any,
) -> AuditResult:
    """Send what `send` mode sends with the auditor prompt; judge the reply on the device."""
    from guard.documents import PreparedDocument, PreparedFile, prepare_document, prepare_file
    from guard.llm.base import LLMAdapter, SentFile, as_adapter

    if send not in ("text", "file"):
        raise ValueError("send must be 'text' or 'file'")
    adapter = as_adapter(llm, model)
    from guard.llm.gemini_adapter import GeminiAdapter

    if isinstance(adapter, GeminiAdapter):
        llm_kwargs.setdefault("response_mime_type", "application/json")
    t = time.perf_counter()
    if send == "file":
        if type(adapter).complete_file is LLMAdapter.complete_file:  # fail before sanitising
            raise NotImplementedError(f"send='file' is not supported for {type(adapter).__name__}")
        prepared = (
            source if isinstance(source, PreparedFile)
            else prepare_file(guard, source, session, name=name)
        )  # fmt: skip
        file = SentFile(
            prepared.masked_name or "document", prepared.mime_type, prepared.data, prepared.pages
        )
        reply = adapter.complete_file(
            file, [{"role": "user", "content": AUDIT_QUESTION}], AUDIT_SYSTEM, None, **llm_kwargs
        )
    else:
        prepared = (
            source if isinstance(source, PreparedDocument)
            else prepare_document(guard, source, session, name)
        )  # fmt: skip
        name_sent = prepared.masked_name or "document"
        doc = f'<document name="{name_sent}">\n{prepared.masked_text}\n</document>'
        reply = adapter.complete(
            [{"role": "user", "content": f"{doc}\n\n{AUDIT_QUESTION}"}], AUDIT_SYSTEM, **llm_kwargs
        )
    result = judge(guard, prepared.session, reply, send)
    del reply  # never kept: it may hold a leaked value
    result.seconds = time.perf_counter() - t
    result.model = str(getattr(adapter, "model", "") or "")
    return result
