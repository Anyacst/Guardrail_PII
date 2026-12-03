"""Put real values back into an LLM reply, tolerating placeholders the LLM changed.

LLMs often rewrite `<PAN_1>` as `PAN_1`, `pan 1`, `[PAN_1]`, `PAN-1` or `PAN_1's`. All of these
are restored. Placeholder-looking tokens that are not in the vault (unknown or expired) are
left as they are and reported as misses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_OPEN = r"[<\[{(]?"
_CLOSE = r"[>\]})]?"
_SEP = r"[ _-]?"


def _squash(label: str) -> str:
    return re.sub(r"[ _-]", "", label).upper()


# Tokens that look like our placeholders, used to report ones that could not be restored.
# Bare forms (no < >) count only for known entity labels, so "COVID_19" is not a miss.
_KNOWN = (
    "AADHAAR|PAN|GSTIN|IFSC|UPI|PHONE|EMAIL|VEHICLE|CARD|BANK_ACCOUNT|PERSON(?:_[FMU])?|ADDRESS|DOB"
)
_LEFTOVER = re.compile(rf"<[A-Z][A-Z0-9_]*_\d+>|(?<![A-Za-z0-9])(?:{_KNOWN})_\d+(?![0-9])")


@dataclass(slots=True)
class RestoreResult:
    text: str
    restored: int = 0
    misses: list[str] = field(default_factory=list)  # placeholder names only, never values
    removed: dict[str, int] = field(default_factory=dict)  # new IDs the LLM wrote, by type
    output: dict = field(default_factory=dict)  # receipt section for the reply (counts only)

    def __str__(self) -> str:
        return self.text


def restore_text(text: str, mapping: dict[str, str]) -> RestoreResult:
    """One pass over the text with a single pattern, then a dictionary lookup per match."""
    if not mapping:
        return RestoreResult(text, 0, sorted(set(_LEFTOVER.findall(text))))

    labels: dict[str, str] = {}  # squashed label -> real label, e.g. BANKACCOUNT -> BANK_ACCOUNT
    for ph in mapping:
        m = re.fullmatch(r"<(.+)_(\d+)>", ph)
        if m:
            labels[_squash(m.group(1))] = m.group(1)
    alternation = "|".join(
        _SEP.join(re.escape(w) for w in real.split("_"))
        for real in sorted(set(labels.values()), key=len, reverse=True)
    )
    # Not inside a longer word or number: PAN_1 must not match PAN_12 or SPAN_1.
    pattern = re.compile(
        rf"(?<![A-Za-z0-9]){_OPEN}(?P<label>{alternation}){_SEP}(?P<num>\d+){_CLOSE}(?![0-9])",
        re.IGNORECASE,
    )
    count = 0

    def swap(m: re.Match[str]) -> str:
        nonlocal count
        real = labels.get(_squash(m.group("label")))
        value = mapping.get(f"<{real}_{int(m.group('num'))}>") if real else None
        if value is None:
            return m.group(0)
        count += 1
        return value

    out = pattern.sub(swap, text)
    return RestoreResult(out, count, sorted(set(_LEFTOVER.findall(out))))
