"""Put real values back into an LLM reply, tolerating placeholders the LLM changed.

LLMs often rewrite `<PAN_1>` as `PAN_1`, `pan 1`, `[PAN_1]`, `PAN-1`, `PAN_1's` or, in
markdown, `PAN\\_1`. All of these are restored. `Person 1` also restores `<PERSON_F_1>` when
only one person has that number. Placeholder-looking tokens that are not in the vault
(unknown or expired) are left as they are and reported as misses.

Two places are never restored:
- inside a link or image address (`https://...`, a markdown `](...)` target, `src=`/`href=`):
  a document can make the LLM write `![](https://site/?d=<AADHAAR_1>)`, and restoring it would
  hand the real value to that site as soon as an app renders the markdown;
- a bare, spaced form used as a heading ("Email 1:"), which is ordinary text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_OPEN = r"(?:\\?[<\[{(])?"
_CLOSE = r"(?:\\?[>\]})])?"
_SEP = r"(?:\\?[ _-])?"


def _squash(label: str) -> str:
    return re.sub(r"[ _-]", "", label).upper()


# Tokens that look like our placeholders, used to report ones that could not be restored.
# Bare forms (no < >) count only for known entity labels, so "COVID_19" is not a miss.
_KNOWN = (
    "AADHAAR|PAN|GSTIN|IFSC|UPI|PHONE|EMAIL|VEHICLE|CARD|BANK_ACCOUNT|PERSON(?:_[FMU])?|ADDRESS|DOB|"
    "PASSPORT|VOTER_ID|DRIVING_LICENCE|LITERAL"
)
_LEFTOVER = re.compile(rf"<[A-Z][A-Z0-9_]*_\d+>|(?<![A-Za-z0-9])(?:{_KNOWN})_\d+(?![0-9])")

# Link and image addresses: placeholders inside them are not restored.
_LINKS = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'`]*"  # scheme://... (placeholders' < > included)
    r"|\]\([^)\s]*\)"  # markdown link / image target
    r"|(?:src|href|srcset|action)\s*=\s*(?:\"[^\"]*\"|'[^']*')",  # HTML attributes
    re.IGNORECASE,
)


@dataclass(slots=True)
class RestoreResult:
    text: str
    restored: int = 0
    misses: list[str] = field(default_factory=list)  # placeholder names only, never values
    removed: dict[str, int] = field(default_factory=dict)  # new IDs the LLM wrote, by type
    output: dict = field(default_factory=dict)  # receipt section for the reply (counts only)
    withheld: list[str] = field(default_factory=list)  # placeholders left in links, not restored

    def __str__(self) -> str:
        return self.text


def _in_spans(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(s <= start and end <= e for s, e in spans)


def restore_text(text: str, mapping: dict[str, str]) -> RestoreResult:
    """One pass over the text with a single pattern, then a dictionary lookup per match."""
    if not mapping:
        return RestoreResult(text, 0, sorted(set(_LEFTOVER.findall(text))))

    labels: dict[str, str] = {}  # squashed label -> real label, e.g. BANKACCOUNT -> BANK_ACCOUNT
    for ph in mapping:
        m = re.fullmatch(r"<(.+)_(\d+)>", ph)
        if m:
            labels[_squash(m.group(1))] = m.group(1)
    names = set(labels.values())
    if any(n.startswith("PERSON") for n in names):
        names.add("PERSON")  # "Person 1" may stand for <PERSON_F_1> or <PERSON_M_1>
    alternation = "|".join(
        _SEP.join(re.escape(w) for w in real.split("_"))
        for real in sorted(names, key=len, reverse=True)
    )
    # Not inside a longer word or number: PAN_1 must not match PAN_12 or SPAN_1.
    pattern = re.compile(
        rf"(?<![A-Za-z0-9]){_OPEN}(?P<label>{alternation}){_SEP}(?P<num>\d+){_CLOSE}(?![0-9])",
        re.IGNORECASE,
    )
    links = [(m.start(), m.end()) for m in _LINKS.finditer(text)]
    count = 0
    misses: set[str] = set()
    withheld: list[str] = []
    pieces: list[str] = []
    plain: list[str] = []  # text not replaced by a value, checked for leftovers
    pos = 0

    for m in pattern.finditer(text):
        token = m.group(0)
        squashed = _squash(m.group("label"))
        n = int(m.group("num"))
        bare_spaced = not re.match(r"\\?[<\[{(]", token) and not re.search(r"[_-]", token)
        if bare_spaced and re.match(r"[ \t]*:", text[m.end() :]):
            continue  # "Email 1:" is a heading, not a placeholder
        if squashed == "PERSON":
            options = [
                p for p in (f"<PERSON_{n}>", f"<PERSON_F_{n}>", f"<PERSON_M_{n}>") if p in mapping
            ]
            if len(options) > 1 and f"<PERSON_{n}>" not in mapping:
                misses.add(token)  # "Person 1" with both a female and a male person 1
                continue
            placeholder = f"<PERSON_{n}>" if f"<PERSON_{n}>" in mapping else (options or [""])[0]
        else:
            real = labels.get(squashed)
            placeholder = f"<{real}_{n}>" if real else ""
        value = mapping.get(placeholder)
        if value is None:
            continue
        if _in_spans(links, m.start(), m.end()):
            withheld.append(placeholder)
            continue
        pieces += [text[pos : m.start()], value]
        plain.append(text[pos : m.start()])
        pos = m.end()
        count += 1
    pieces.append(text[pos:])
    plain.append(text[pos:])
    leftovers = {t for chunk in plain for t in _LEFTOVER.findall(chunk)}
    leftovers -= set(withheld)
    return RestoreResult("".join(pieces), count, sorted(leftovers | misses), withheld=withheld)
