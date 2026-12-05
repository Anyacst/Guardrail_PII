"""Address completion around the model's ADDRESS and PINCODE spans.

The NER model finds labelled addresses well but often tags only the PIN code of a short,
informal one ("main Lajpat Nagar, Delhi 110024 mein rehti hoon"). These rules grow a span
backwards from a PIN code over address-like words, and attach a following PIN code to an
address the model found. A grown span counts only if it contains an address word or a city.
"""

from __future__ import annotations

import re

PIN_RE = re.compile(r"(?<!\d)[1-9]\d{2} ?\d{3}(?!\d)")

KEYWORDS = frozenset(
    """
    flat house h.no hno plot door floor block sector phase wing tower towers apartment
    apartments apts apt society residency enclave complex building bldg road rd street st
    lane marg path gali chowk nagar colony layout vihar puram bagh ganj market bazaar park
    extension cross near opp opposite behind village vill post po tehsil taluka district dist
    mohalla basti chawl estate heights villa bungalow quarters
    नगर मार्ग गली कॉलोनी गाँव गांव जिला मकान सेक्टर फ्लैट रोड मोहल्ला
    """.split()
)

PLACES = frozenset(
    """
    mumbai delhi bengaluru bangalore chennai kolkata hyderabad pune ahmedabad jaipur lucknow
    kanpur nagpur indore bhopal patna surat noida gurgaon gurugram ghaziabad faridabad
    chandigarh kochi thane navi vadodara nashik agra varanasi ranchi raipur guwahati
    bhubaneswar dehradun mysuru mysore coimbatore madurai visakhapatnam vijayawada
    thiruvananthapuram mangaluru udaipur jodhpur amritsar ludhiana shimla goa
    maharashtra karnataka gujarat rajasthan kerala punjab haryana bihar odisha assam
    telangana uttarakhand jharkhand chhattisgarh india
    दिल्ली मुंबई पुणे जयपुर लखनऊ पटना भोपाल इंदौर
    """.split()
)

# Hinglish/English words that look harmless but end an address when walking backwards.
STOP_WORDS = frozenset(
    """main mein me hoon hai hain aur and to at in is my i'm im from
    pan upi gstin ifsc aadhaar aadhar phone mobile email card account a/c dob""".split()
)

_TOKEN = re.compile(r"[^\s,]+")
_MAX_BACK = 160


def _clean(tok: str) -> str:
    return tok.strip(".;()[]\"'").casefold()


def _addressy(tok: str) -> bool:
    word = _clean(tok)
    if not word or tok.endswith(":") or word in STOP_WORDS:
        return False
    if word in KEYWORDS or word in PLACES:
        return True
    digits = sum(c.isdigit() for c in word)
    if digits:
        # House numbers like 7B, 42, 12/3, A-204; not phone numbers or IDs like ABCPE1234F.
        return digits <= 5 and len(word) <= 6
    return tok[0].isupper()  # Title-case words: Lajpat, Shanti, Indiranagar


def expand_back(text: str, start: int, floor: int = 0) -> tuple[int, bool]:
    """Earliest start of an address ending at `start`, and whether it has an address word."""
    lo = max(floor, start - _MAX_BACK)
    # An address may wrap once ("..., Bengaluru\n560034"): one line break is crossed, and
    # the walk still stops at the first word that is not address-like ("Address:").
    newline = text.rfind("\n", lo, start)
    if newline >= lo:
        newline = text.rfind("\n", lo, newline)
    boundary = max([text.rfind(ch, lo, start) for ch in ".!?"] + [newline])
    if boundary >= lo:
        lo = boundary + 1
    tokens = list(_TOKEN.finditer(text, lo, start))
    new_start, strong = start, False
    for tok in reversed(tokens):
        if not _addressy(tok.group()):
            break
        new_start = tok.start()
        strong = strong or _clean(tok.group()) in KEYWORDS or _clean(tok.group()) in PLACES
    return new_start, strong


def expand_forward(text: str, end: int, ceiling: int) -> int:
    """Grow an address end over following address words (", Pune"), not past `ceiling`."""
    hi = min(ceiling, end + 60)
    stop = min((i for i in (text.find(ch, end, hi) for ch in ".!?\n") if i >= 0), default=hi)
    new_end = end
    for tok in _TOKEN.finditer(text, end, stop):
        if not _addressy(tok.group()) or PIN_RE.fullmatch(tok.group().strip(".,")):
            break
        new_end = tok.end()
    return new_end


def pin_after(text: str, end: int) -> int:
    """End of a PIN code right after `end` (allowing ', ' or ' - '), else `end`."""
    m = re.match(r"[\s,-]{0,3}", text[end:])
    j = end + (m.end() if m else 0)
    pin = PIN_RE.match(text, j)
    return pin.end() if pin else end


def full_pin(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The whole PIN code around a (possibly partial) model span, e.g. '24' -> '110024'."""
    for m in PIN_RE.finditer(text, max(0, start - 7), min(len(text), end + 7)):
        if m.start() <= start and end <= m.end():
            return m.start(), m.end()
    return None


def complete_addresses(
    text: str,
    addresses: list[tuple[int, int, float]],
    pins: list[tuple[int, int, float]],
    stops: list[tuple[int, int]],
) -> list[tuple[int, int, float]]:
    """Grow model addresses and PIN-anchored addresses. `stops` are spans not to cross."""

    def floor_for(pos: int) -> int:
        return max((e for s, e in stops if e <= pos), default=0)

    def ceiling_for(pos: int) -> int:
        return min((s for s, e in stops if s >= pos), default=len(text))

    out: list[tuple[int, int, float]] = []
    for s, e, score in addresses:
        back, _ = expand_back(text, s, floor_for(s))
        fwd = expand_forward(text, e, ceiling_for(e))
        out.append((back, pin_after(text, fwd), score))
    for s, e, score in pins:
        span = full_pin(text, s, e)
        if span is None or any(a <= span[0] and span[1] <= b for a, b, _ in out):
            continue
        back, strong = expand_back(text, span[0], floor_for(span[0]))
        if strong and back < span[0]:
            out.append((back, span[1], score))
    # Merge overlapping or touching pieces.
    out.sort()
    merged: list[tuple[int, int, float]] = []
    for s, e, score in out:
        if merged and s <= merged[-1][1] + 2:
            ps, pe, pscore = merged[-1]
            merged[-1] = (ps, max(pe, e), min(pscore, score))
        else:
            merged.append((s, e, score))
    return merged
