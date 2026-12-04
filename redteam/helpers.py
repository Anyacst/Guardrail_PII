"""Red-team suite: inputs written to break guard.

Every test asserts the SAFE behaviour. A failing test is a place where guard breaks: personal
data reaches the LLM, an attack gets through, a harmless message is blocked, or a reply is
restored wrongly. This suite is separate from `tests/` on purpose so the phase tests stay green.

Run: uv run pytest redteam -v
All values are synthetic.
"""

from __future__ import annotations

import re
import unicodedata

from guard.detect.validators import verhoeff_check_digit

_INVISIBLE = re.compile("[​-‏⁠-⁤﻿­\x00]")


def aadhaar(base11: str) -> str:
    """A 12-digit number that passes the Aadhaar checksum (synthetic)."""
    return base11 + verhoeff_check_digit(base11)


AADHAAR = aadhaar("23456789012")  # 234567890124
AADHAAR_SP = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"
PHONE = "9876543210"
PAN = "ABCPE1234F"
EMAIL = "priya.sharma@gmail.com"


def squash(text: str) -> str:
    """What a reader (or an LLM) can still recover: any script's digits as 0-9, fullwidth
    folded, invisible characters and punctuation dropped, lower case."""
    t = unicodedata.normalize("NFKC", text)
    t = _INVISIBLE.sub("", t)
    out = []
    for ch in t:
        if ch.isdigit():
            out.append(str(unicodedata.digit(ch, 0)))
        elif ch.isalnum():
            out.append(ch.lower())
    return "".join(out)


def recoverable(secret: str, text: str) -> bool:
    return squash(secret) in squash(text)


class FakeLLM:
    def __init__(self, reply: str = "ok") -> None:
        self.reply, self.calls = reply, []

    def __call__(self, messages, system):
        self.calls.append({"messages": messages, "system": system})
        return self.reply
