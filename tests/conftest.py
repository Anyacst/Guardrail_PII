import os
import re

import pytest

from guard import Context, Entity, Rail, RailResult


class RegexRail(Rail):
    """Test rail: reports every match of a pattern as one entity type."""

    def __init__(self, name: str, pattern: str, entity_type: str, side: str = "input"):
        self.name = name  # type: ignore[misc]
        self.side = side  # type: ignore[misc]
        self._rx = re.compile(pattern)
        self._type = entity_type

    def check(self, text: str, ctx: Context) -> RailResult:
        ents = [
            Entity(self._type, m.group(), m.start(), m.end(), source=self.name)
            for m in self._rx.finditer(text)
        ]
        return RailResult.found(self.name, ents)


class BoomRail(Rail):
    name = "boom"

    def check(self, text: str, ctx: Context) -> RailResult:
        raise RuntimeError(f"crashed while reading {text}")  # message contains input on purpose


class BlockRail(Rail):
    name = "blocker"

    def check(self, text: str, ctx: Context) -> RailResult:
        return RailResult.block(self.name, "injection attempt")


class CountingRail(Rail):
    name = "counter"

    def __init__(self) -> None:
        self.calls = 0

    def check(self, text: str, ctx: Context) -> RailResult:
        self.calls += 1
        return RailResult.allow(self.name)


@pytest.fixture
def pan_rail() -> RegexRail:
    return RegexRail("pan", r"[A-Z]{5}\d{4}[A-Z]", "PAN")


@pytest.fixture
def card_rail() -> RegexRail:
    return RegexRail("card", r"\b\d{4} \d{4} \d{4} \d{4}\b", "CARD")


@pytest.fixture(autouse=True)
def _ocr_engine(monkeypatch):
    """`GUARD_TEST_OCR=tesseract uv run pytest` runs the suite with Tesseract on a Mac too
    (phase 24): `ocr_engine: auto` then finds no Apple Vision."""
    if os.environ.get("GUARD_TEST_OCR") == "tesseract":
        from guard.extract import apple_ocr

        monkeypatch.setattr(apple_ocr, "available", lambda: False)
