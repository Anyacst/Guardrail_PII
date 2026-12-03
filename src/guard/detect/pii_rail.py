"""The PII rail: runs every pattern detector and resolves overlapping detections."""

from __future__ import annotations

import bisect

from guard.core.rail import Context, Entity, Rail, RailResult
from guard.detect.patterns import DETECTORS, PRIORITY, Detector
from guard.detect.validators import normalize


def resolve_overlaps(entities: list[Entity]) -> list[Entity]:
    """Keep the best detection where spans overlap: higher score, then longer, then priority."""
    ranked = sorted(
        entities,
        key=lambda e: (-e.score, -(e.end - e.start), -PRIORITY.get(e.type, 0), e.start),
    )
    # Kept spans never overlap each other, so sorted by start they are also sorted by end:
    # only the neighbours either side of the insertion point can overlap a new span.
    starts: list[int] = []
    kept: list[Entity] = []
    for e in ranked:
        i = bisect.bisect_left(starts, e.start)
        if i < len(kept) and kept[i].overlaps(e):
            continue
        if i > 0 and kept[i - 1].overlaps(e):
            continue
        starts.insert(i, e.start)
        kept.insert(i, e)
    return kept


class PiiRail(Rail):
    name = "pii"
    side = "input"

    def __init__(self, detectors: tuple[Detector, ...] = DETECTORS) -> None:
        self.detectors = detectors

    def detect(self, text: str) -> list[Entity]:
        norm = normalize(text)
        low = norm.lower()
        found: list[Entity] = []
        for detector in self.detectors:
            found.extend(detector(norm, low))
        # Values come from the original text (normalisation keeps positions 1:1).
        return [
            Entity(e.type, text[e.start : e.end], e.start, e.end, e.score, e.source)
            for e in resolve_overlaps(found)
        ]

    def check(self, text: str, ctx: Context) -> RailResult:
        return RailResult.found(self.name, self.detect(text))
