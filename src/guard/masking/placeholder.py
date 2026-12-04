"""Typed, consistent placeholders: the same value always gets the same placeholder in a session.

`2345 6789 0124`, `2345-6789-0124` and `234567890124` are one Aadhaar, so they share
`<AADHAAR_1>`. The vault keeps the first way the value was written; restore puts that back.
"""

from __future__ import annotations

import re
import threading

from guard.core.rail import Entity
from guard.detect.names import gender_of
from guard.detect.validators import digits_only, fold, words_to_digits
from guard.masking.vault import Vault

_DIGIT_TYPES = frozenset({"AADHAAR", "CARD", "BANK_ACCOUNT"})
_CODE_TYPES = frozenset(
    {"PAN", "GSTIN", "IFSC", "VEHICLE", "PASSPORT", "VOTER_ID", "DRIVING_LICENCE"}
)
_LOWER_TYPES = frozenset({"EMAIL", "UPI"})

PLACEHOLDER_RE = re.compile(r"<([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*?)_(\d+)>")


def normalize_value(entity_type: str, value: str) -> str:
    """Key that treats different spellings of one value as the same value."""
    v = fold(value)[0]
    if entity_type in _DIGIT_TYPES:
        return digits_only(v) or words_to_digits(v)  # "nine eight ..." spelled out
    if entity_type == "PHONE":
        d = digits_only(v) or words_to_digits(v)
        return d[-10:] if len(d) >= 10 else d  # +91 98765 43210 == 09876543210 == 9876543210
    if entity_type in _CODE_TYPES:
        return re.sub(r"[\s-]", "", v).upper()
    if entity_type in _LOWER_TYPES:
        return v.strip().lower()
    return " ".join(v.split()).casefold()


def _label(entity: Entity) -> str:
    """Placeholder label. Persons get a gender tag when the first name is known."""
    if entity.type == "PERSON":
        gender = gender_of(entity.value)
        return f"PERSON_{gender}" if gender else "PERSON"
    return entity.type


class PlaceholderFactory:
    def __init__(self, vault: Vault) -> None:
        self.vault = vault
        # find -> count -> put must be one step, or two threads masking in the same session
        # (chat plus a background document) hand out the same number for different values.
        # A shared vault across processes (Redis) needs an atomic counter instead.
        self._lock = threading.Lock()

    def placeholder_for(
        self, session: str, entity: Entity, avoid: frozenset[str] = frozenset()
    ) -> str:
        """`avoid`: placeholder names already written in the user's own text."""
        label = _label(entity)
        key = f"{label}:{normalize_value(entity.type, entity.value)}"
        with self._lock:
            existing = self.vault.find(session, key)
            if existing is not None:
                return existing
            # Exact label: <PERSON_F_1> must not count towards <PERSON_N>.
            same = re.compile(rf"<{re.escape(label)}_\d+>")
            used = sum(1 for p in self.vault.items(session) if same.fullmatch(p))
            n = used + 1
            while f"<{label}_{n}>" in avoid:
                n += 1
            placeholder = f"<{label}_{n}>"
            self.vault.put(session, placeholder, entity.value, key=key)
            return placeholder

    def adopt(self, session: str, placeholder: str, value: str) -> None:
        """Copy an existing placeholder and value into another session (same key rules)."""
        label = placeholder.strip("<>").rsplit("_", 1)[0]
        etype = "PERSON" if label.startswith("PERSON") else label
        key = f"{label}:{normalize_value(etype, value)}"
        with self._lock:
            self.vault.put(session, placeholder, value, key=key)
