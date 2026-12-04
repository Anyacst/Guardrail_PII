"""Config mistakes and rail-plugin edge cases."""

from __future__ import annotations

import re

import pytest
from helpers import PHONE

from guard import Context, Entity, Guard, GuardBlocked, GuardConfig, Rail, RailResult


def test_typo_in_action_type_fails_loudly():
    """GuardConfig says unknown keys fail loudly; a misspelt type is silently ignored, so
    the user believes Aadhaar is blocked while it is only masked."""
    with pytest.raises(ValueError):
        GuardConfig.from_dict({"actions": {"ADHAAR": "block"}})


def test_allow_list_matches_other_spellings():
    """Company helpline allow-listed as 9876543210, written +91 98765 43210."""
    g = Guard({"allow": [PHONE]})
    text = "Helpline: +91 98765 43210"
    assert g.mask(text).text == text


class SpanRail(Rail):
    def __init__(self, name, pattern, etype):
        self.name, self._rx, self._t = name, re.compile(pattern), etype  # type: ignore[misc]

    def check(self, text, ctx):
        return RailResult.found(
            self.name,
            [Entity(self._t, m.group(), m.start(), m.end()) for m in self._rx.finditer(text)],
        )


def test_partially_overlapping_spans_from_two_rails_are_both_masked():
    """One rail finds a phone, another an address that starts inside it. The second span is
    dropped whole, so the rest of the address is sent."""
    text = "Deliver to 9876543210 Flat 4B Lajpat Nagar Delhi"
    g = Guard(
        rails=[
            SpanRail("ids", r"\d{10}", "PHONE"),
            SpanRail("addr", r"3210 Flat 4B Lajpat Nagar Delhi", "ADDRESS"),
        ]
    )
    masked = g.mask(text).text
    assert "Lajpat" not in masked, masked


class NoneRail(Rail):
    name = "broken"

    def check(self, text: str, ctx: Context):
        return None  # a plugin bug


def test_broken_plugin_rail_blocks_cleanly():
    """Fail closed should mean GuardBlocked with a receipt, not a stray AttributeError."""
    with pytest.raises(GuardBlocked):
        Guard(rails=[NoneRail()]).mask("hello")
