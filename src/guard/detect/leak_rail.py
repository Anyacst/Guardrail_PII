"""Output leak rail: real IDs in the LLM's raw reply.

The LLM only ever saw placeholders, so a real Aadhaar, PAN, phone or card number in its raw
reply did not come from the user's (masked) message: the model made it up, remembered it, or
the input check missed it. Only the ID rules run here, not the names model, so a famous name
in an answer ("Mahatma Gandhi") is not treated as a leak.

The reply check is stricter than the input check in one place: a bare 12-digit number that
passes the Aadhaar checksum is removed even without a label, because nothing the LLM was
given could have produced it.
"""

from __future__ import annotations

import re

from guard.core.rail import Context, Entity, Rail, RailResult
from guard.detect.pii_rail import PiiRail
from guard.detect.validators import aadhaar_valid, fold, map_span

_BARE_AADHAAR = re.compile(r"(?<![\d.])[2-9]\d{11}(?![\d]|\.\d)")


class OutputLeakRail(Rail):
    name = "output_leak"
    side = "output"

    def __init__(self) -> None:
        self._ids = PiiRail()

    def check(self, text: str, ctx: Context) -> RailResult:
        found = self._ids.detect(text)
        norm, offsets = fold(text)
        for m in _BARE_AADHAAR.finditer(norm):
            if not aadhaar_valid(m.group()):
                continue
            s, e = map_span(offsets, m.start(), m.end())
            if not any(f.start < e and s < f.end for f in found):
                found.append(Entity("AADHAAR", text[s:e], s, e, 0.8, "aadhaar_bare_reply"))
        return RailResult.found(self.name, sorted(found, key=lambda x: x.start))
