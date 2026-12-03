"""Output leak rail: real IDs in the LLM's raw reply.

The LLM only ever saw placeholders, so a real Aadhaar, PAN, phone or card number in its raw
reply did not come from the user's (masked) message: the model made it up, remembered it, or
the input check missed it. Only the ID rules run here, not the names model, so a famous name
in an answer ("Mahatma Gandhi") is not treated as a leak.
"""

from __future__ import annotations

from guard.core.rail import Context, Rail, RailResult
from guard.detect.pii_rail import PiiRail


class OutputLeakRail(Rail):
    name = "output_leak"
    side = "output"

    def __init__(self) -> None:
        self._ids = PiiRail()

    def check(self, text: str, ctx: Context) -> RailResult:
        return RailResult.found(self.name, self._ids.detect(text))
