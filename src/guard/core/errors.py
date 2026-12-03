"""Exceptions raised by guard."""

from __future__ import annotations

from guard.core.receipt import Receipt


class GuardBlocked(Exception):
    """The request was blocked by policy. The text must not be sent to the LLM.

    The message lists reasons only (entity types, rail names), never the text itself.
    """

    def __init__(self, receipt: Receipt) -> None:
        self.receipt = receipt
        reasons = "; ".join(receipt.block_reasons) or "blocked by policy"
        super().__init__(f"request blocked: {reasons}")
