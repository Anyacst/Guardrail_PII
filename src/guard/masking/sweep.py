"""Known-value sweep: once a value is confirmed as personal data, hide every copy of it.

A user may write their Aadhaar with a label once ("Aadhaar 2345 6789 0124") and later without
one ("234567890124"). The second copy has no clue for the detectors, but it is the same value,
so it must be masked too. This also covers values seen in earlier messages of the session.
"""

from __future__ import annotations

import bisect
import re

from guard.core.rail import Entity
from guard.detect.validators import fold, map_span
from guard.masking.placeholder import normalize_value

_DIGIT_TYPES = frozenset({"AADHAAR", "CARD", "BANK_ACCOUNT", "PHONE"})
_CODE_TYPES = frozenset(
    {"PAN", "GSTIN", "IFSC", "VEHICLE", "PASSPORT", "VOTER_ID", "DRIVING_LICENCE"}
)
_GAP = r"[ -]?"


def value_pattern(entity_type: str, value: str) -> re.Pattern[str] | None:
    """Regex matching the value in any common spelling, on normalised text."""
    if entity_type in _DIGIT_TYPES:
        digits = normalize_value(entity_type, value)
        if len(digits) < 6:
            return None  # too short to sweep safely
        body = _GAP.join(digits)
        prefix = r"(?:(?:\+|00)?91[ -]?|0)?" if entity_type == "PHONE" else ""
        return re.compile(rf"(?<![\d+]){prefix}{body}(?!\d)")
    if entity_type in _CODE_TYPES:
        code = normalize_value(entity_type, value)
        body = _GAP.join(re.escape(c) for c in code)
        return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.I)
    v = " ".join(fold(value)[0].split())
    if len(v) < 3:
        return None
    body = r"\s+".join(re.escape(w) for w in v.split(" "))
    return re.compile(rf"(?<![\w.@-]){body}(?![\w@-]|\.[A-Za-z0-9])", re.I)


def _count_hint(etype: str, key: str, squashed_digits: str, squashed_codes: str, low: str) -> int:
    """Cheap upper bound on how often a value occurs (plain substring count, no regex)."""
    if etype in _DIGIT_TYPES:
        return squashed_digits.count(key)
    if etype in _CODE_TYPES:
        return squashed_codes.count(key)
    return low.count(key)


def sweep(text: str, known: list[tuple[str, str]], taken: list[Entity]) -> list[Entity]:
    """Extra entities for every copy of a known (type, value) not already covered by `taken`.

    Fast path: a substring count tells whether a value occurs more often than it was already
    detected. Only those values get a regex search, so the usual case stays one pass.
    """
    norm, offsets = fold(text)
    low = " ".join(norm.lower().split())  # a value may wrap onto the next line
    squashed_digits = re.sub(r"(?<=\d)[ -](?=\d)", "", norm)
    squashed_codes = re.sub(r"[ -]", "", norm).upper()

    taken_count: dict[tuple[str, str], int] = {}
    for e in taken:
        k = (e.type, normalize_value(e.type, e.value))
        taken_count[k] = taken_count.get(k, 0) + 1

    spans = sorted((e.start, e.end) for e in taken)
    starts = [s for s, _ in spans]
    found: list[Entity] = []
    seen: set[tuple[str, str]] = set()
    for etype, value in known:
        key = (etype, normalize_value(etype, value))
        if key in seen or not key[1]:
            continue
        seen.add(key)
        if _count_hint(etype, key[1], squashed_digits, squashed_codes, low) <= taken_count.get(
            key, 0
        ):
            continue
        rx = value_pattern(etype, value)
        if rx is None:
            continue
        for m in rx.finditer(norm):
            a, b = map_span(offsets, m.start(), m.end())  # back onto the original text
            i = bisect.bisect_left(starts, a)
            if i < len(spans) and spans[i][0] < b:
                continue
            if i > 0 and spans[i - 1][1] > a:
                continue
            spans.insert(i, (a, b))
            starts.insert(i, a)
            found.append(Entity(etype, text[a:b], a, b, 0.99, "known_value"))
    return found


def label_type(placeholder: str) -> str:
    """'<BANK_ACCOUNT_2>' -> 'BANK_ACCOUNT'; '<PERSON_F_1>' -> 'PERSON'."""
    label = placeholder.strip("<>").rsplit("_", 1)[0]
    return "PERSON" if label.startswith("PERSON") else label
