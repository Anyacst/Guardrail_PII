"""The PII rail: runs every pattern detector and resolves overlapping detections."""

from __future__ import annotations

import bisect
import re

from guard.core.rail import Context, Entity, Rail, RailResult
from guard.detect.patterns import _CTX_RX, BY_KIND, DETECTORS, PRIORITY, Detector
from guard.detect.validators import fold, map_span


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


# --- Tables: a column header labels every cell below it ------------------------------------

_DELIMS = (",", "\t", "|", ";")
_LINE = re.compile(r"[^\n]*")


def _cells(line: str, delim: str) -> list[tuple[int, int]]:
    """(start, end) of each cell in a line, trimmed of spaces."""
    out, pos = [], 0
    for part in line.split(delim):
        s, e = pos, pos + len(part)
        while s < e and line[s] == " ":
            s += 1
        while e > s and line[e - 1] == " ":
            e -= 1
        out.append((s, e))
        pos += len(part) + 1
    return out


def table_entities(text: str, low: str) -> list[Entity]:
    """CSV, TSV and markdown tables: the header names the column ("aadhaar", "phone"), so a
    cell 30 rows down still has its label. Each cell is checked as "<header>: <cell>"."""
    lines = [(m.start(), m.group()) for m in _LINE.finditer(text) if m.group()]
    found: list[Entity] = []
    i = 0
    while i < len(lines):
        start, line = lines[i]
        delim = next((d for d in _DELIMS if d in line), None)
        header_kinds: list[list[str]] = []
        if delim and not any(ch.isdigit() for ch in line):
            cells = _cells(line, delim)
            header_kinds = [
                [k for k in BY_KIND if _CTX_RX[k].search(low[start + s : start + e])]
                for s, e in cells
            ]
        if not any(header_kinds):
            i += 1
            continue
        width = len(header_kinds)
        j = i + 1
        while j < len(lines) and len(_cells(lines[j][1], delim)) == width:
            row_start, row = lines[j]
            for (s, e), kinds in zip(_cells(row, delim), header_kinds, strict=True):
                if not kinds or s == e:
                    continue
                for kind in kinds:
                    prefix = f"{kind.lower().replace('_', ' ')}: "
                    probe = prefix + row[s:e]
                    for ent in BY_KIND[kind](probe, probe.lower()):
                        if ent.start < len(prefix):
                            continue
                        a = row_start + s + ent.start - len(prefix)
                        b = row_start + s + ent.end - len(prefix)
                        found.append(Entity(ent.type, text[a:b], a, b, ent.score, ent.source))
            j += 1
        i = j
    return found


class PiiRail(Rail):
    name = "pii"
    side = "input"

    def __init__(self, detectors: tuple[Detector, ...] = DETECTORS) -> None:
        self.detectors = detectors

    def detect(self, text: str) -> list[Entity]:
        norm, offsets = fold(text)
        low = norm.lower()
        found: list[Entity] = []
        for detector in self.detectors:
            found.extend(detector(norm, low))
        if self.detectors is DETECTORS:
            found.extend(table_entities(norm, low))
        # Values come from the original text, through the map that folding returned.
        out = []
        for e in resolve_overlaps(found):
            s, t = map_span(offsets, e.start, e.end)
            out.append(Entity(e.type, text[s:t], s, t, e.score, e.source))
        return out

    def check(self, text: str, ctx: Context) -> RailResult:
        return RailResult.found(self.name, self.detect(text))
