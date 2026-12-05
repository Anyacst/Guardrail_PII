"""Letter-spaced text: forms with one box per letter ("comb fields") come out of PDFs as
"R   A  M  E   S   H       K   U   M  A  R". No detector reads that as a name or a number,
so runs of single characters are joined before detection: "RAMESH KUMAR".

`unspace` returns the joined text and, for every character in it, its index in the input,
so spans found in the joined text map back to the original characters (and their boxes).
"""

from __future__ import annotations

import re
import statistics

MIN_RUN = 4  # single characters in a row before a run counts as letter-spaced
# One character standing alone (a trailing comma or full stop allowed), then 3+ more, each
# after 1-12 spaces on the same line.
_SP = "[ \\u00a0]"
_ONE = r"\S[,.;:)]?(?!\S)"
_RUN = re.compile(rf"(?<!\S){_ONE}(?:{_SP}{{1,12}}{_ONE}){{{MIN_RUN - 1},}}")
_GAP = re.compile(_SP + "+")


def _word_gap(gaps: list[int]) -> int:
    """Smallest gap that separates words: clearly wider than the usual gap between letters."""
    return max(2, round(2 * statistics.median(gaps)))


def unspace(text: str) -> tuple[str, list[int] | None]:
    """Join letter-spaced runs. Returns (text, None) when nothing changed."""
    runs = list(_RUN.finditer(text))
    if not runs:
        return text, None
    out: list[str] = []
    index: list[int] = []
    pos = 0
    for m in runs:
        out.append(text[pos : m.start()])
        index.extend(range(pos, m.start()))
        gaps = list(_GAP.finditer(m.group()))
        wide = _word_gap([len(g.group()) for g in gaps])
        last = m.start()
        for g in gaps:
            a, b = m.start() + g.start(), m.start() + g.end()
            out.append(text[last:a])
            index.extend(range(last, a))
            if b - a >= wide:
                out.append(" ")
                index.append(a)
            last = b
        out.append(text[last : m.end()])
        index.extend(range(last, m.end()))
        pos = m.end()
    out.append(text[pos:])
    index.extend(range(pos, len(text)))
    return "".join(out), index


def unspace_text(text: str) -> str:
    return unspace(text)[0]
