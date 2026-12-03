"""Pattern detectors for Indian identifiers, phones, email, cards, bank accounts and dates of birth.

Each detector combines four clues: shape (regex), checksum (validators), nearby words
(context, in English, Hinglish and Devanagari) and negative words (invoice, order, amount...).
Detectors run on `normalize(text)`, which has the same length as the original text, so spans
map straight back onto the user's text.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from guard.core.rail import Entity
from guard.detect.validators import (
    STATE_CODES,
    aadhaar_valid,
    card_valid,
    digits_only,
    gstin_valid,
    ifsc_valid,
    pan_valid,
)

# --- Context words ------------------------------------------------------------------------

BEFORE = 40  # characters of context looked at before a match
AFTER = 25  # and after it

CONTEXT: dict[str, tuple[str, ...]] = {
    "AADHAAR": ("aadhaar", "aadhar", "adhaar", "adhar", "uid", "uidai", "आधार"),
    "PAN": ("pan", "pan card", "pan no", "permanent account number", "पैन"),
    "PHONE": (
        "phone",
        "mobile",
        "mob",
        "cell",
        "contact",
        "call",
        "whatsapp",
        "ph",
        "tel",
        "telephone",
        "landline",
        "ext",
        "extension",
        "office",
        "number",
        "no",
        "फ़ोन",
        "फोन",
        "मोबाइल",
        "नंबर",
        "कॉल",
    ),
    "BANK_ACCOUNT": (
        "account",
        "a/c",
        "ac",
        "acct",
        "acc",
        "khata",
        "bank",
        "savings",
        "current account",
        "ifsc",
        "खाता",
        "बैंक",
    ),
    "UPI": ("upi", "vpa", "gpay", "google pay", "phonepe", "paytm", "bhim", "यूपीआई"),
    "CARD": ("card", "credit", "debit", "visa", "mastercard", "rupay", "amex", "कार्ड"),
    "DOB": (
        "dob",
        "d.o.b",
        "date of birth",
        "birth",
        "born",
        "birthday",
        "janm",
        "janam",
        "janamdin",
        "janmdin",
        "जन्म",
        "जन्मदिन",
    ),
    "IFSC": ("ifsc",),
}

# Words that mean "this number is not personal" when they sit right before it.
NEGATIVE = (
    "invoice",
    "order",
    "ref",
    "reference",
    "txn",
    "transaction",
    "utr",
    "amount",
    "rs",
    "inr",
    "total",
    "revenue",
    "units",
    "qty",
    "quantity",
    "page",
    "pin",
    "pincode",
    "tracking",
    "awb",
    "bill",
    "₹",
    "रुपये",
)

_LATIN = re.compile(r"[a-z0-9/.]")


def _kw_regex(words: Iterable[str]) -> re.Pattern[str]:
    parts = []
    for w in sorted(set(words), key=len, reverse=True):
        esc = re.escape(w)
        # Latin keywords need word boundaries ("pan" must not match "company" or "japan").
        parts.append(rf"(?<![a-z]){esc}(?![a-z])" if _LATIN.match(w) else esc)
    return re.compile("|".join(parts))


_CTX_RX = {k: _kw_regex(v) for k, v in CONTEXT.items()}
_NEG_RX = _kw_regex(NEGATIVE)


def has_context(low: str, start: int, end: int, kind: str) -> bool:
    window = low[max(0, start - BEFORE) : start] + " " + low[end : end + AFTER]
    return bool(_CTX_RX[kind].search(window))


def has_negative(low: str, start: int) -> bool:
    return bool(_NEG_RX.search(low[max(0, start - 20) : start]))


def _ent(text: str, etype: str, start: int, end: int, score: float, source: str) -> Entity:
    return Entity(etype, text[start:end], start, end, score, source)


# --- Detectors ----------------------------------------------------------------------------
# Each takes (normalised text, lower-cased normalised text) and returns entities.

_AADHAAR = re.compile(r"(?<!\d)(?<!\d\.)([2-9]\d{3})([ -]?)(\d{4})\2(\d{4})(?!\d|\.\d)")


def find_aadhaar(t: str, low: str) -> list[Entity]:
    out = []
    for m in _AADHAAR.finditer(t):
        digits = m.group(1) + m.group(3) + m.group(4)
        ctx = has_context(low, m.start(), m.end(), "AADHAAR")
        grouped = m.group(2) != ""
        valid = aadhaar_valid(digits)
        if ctx and valid:
            score = 0.98
        elif ctx:
            score = 0.75  # labelled as Aadhaar but checksum fails: likely a typo, still personal
        elif valid and grouped and not has_negative(low, m.start()):
            score = 0.85  # 4-4-4 grouping plus checksum, no label
        else:
            continue
        out.append(_ent(t, "AADHAAR", m.start(), m.end(), score, "aadhaar"))
    return out


_PAN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{5}\d{4}[A-Za-z])(?![A-Za-z0-9])")


def find_pan(t: str, low: str) -> list[Entity]:
    out = []
    for m in _PAN.finditer(t):
        s = m.group(1)
        # Mixed case like "Hello1234x" is not a PAN; accept all-upper or all-lower.
        if not (s.isupper() or s.islower()) or not pan_valid(s):
            continue
        score = 0.97 if has_context(low, m.start(), m.end(), "PAN") else 0.88
        out.append(_ent(t, "PAN", m.start(), m.end(), score, "pan"))
    return out


_GSTIN = re.compile(
    r"(?<![A-Za-z0-9])(\d{2}[A-Za-z]{5}\d{4}[A-Za-z][1-9A-Za-z][Zz][0-9A-Za-z])"
    r"(?![A-Za-z0-9])"
)


def find_gstin(t: str, low: str) -> list[Entity]:
    return [
        _ent(t, "GSTIN", m.start(), m.end(), 0.98, "gstin")
        for m in _GSTIN.finditer(t)
        if gstin_valid(m.group(1))
    ]


_IFSC = re.compile(r"(?<![A-Za-z0-9])([A-Z]{4}0[A-Z0-9]{6})(?![A-Za-z0-9])")


def find_ifsc(t: str, low: str) -> list[Entity]:
    out = []
    for m in _IFSC.finditer(t):
        if not ifsc_valid(m.group(1)):
            continue
        score = 0.97 if has_context(low, m.start(), m.end(), "IFSC") else 0.9
        out.append(_ent(t, "IFSC", m.start(), m.end(), score, "ifsc"))
    return out


_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
    r"\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
)


def find_email(t: str, low: str) -> list[Entity]:
    return [_ent(t, "EMAIL", m.start(), m.end(), 0.99, "email") for m in _EMAIL.finditer(t)]


# UPI handle: no dot after "@" (that would be an email). A trailing full stop is not part of it.
_UPI = re.compile(
    r"(?<![A-Za-z0-9._-])([A-Za-z0-9][A-Za-z0-9._-]{1,255}@[A-Za-z][A-Za-z0-9]{1,63})"
    r"(?![A-Za-z0-9@]|\.[A-Za-z0-9])"
)
KNOWN_UPI_HANDLES = frozenset(
    "okhdfcbank okhdfc okicici oksbi okaxis ybl ibl axl apl upi paytm pthdfc ptsbi ptyes "
    "ptaxis ybl axisbank icici sbi hdfcbank kotak indus yesbank fbl federal rbl aubank "
    "idfcbank barodampay pnb boi cnrb unionbank ikwik freecharge airtel jio slc waaxis "
    "wahdfcbank waicici wasbi abfspay axisb".split()
)


def find_upi(t: str, low: str) -> list[Entity]:
    out = []
    for m in _UPI.finditer(t):
        handle = m.group(1).rsplit("@", 1)[1].lower()
        ctx = has_context(low, m.start(), m.end(), "UPI")
        if handle in KNOWN_UPI_HANDLES:
            score = 0.98 if ctx else 0.93
        elif ctx:
            score = 0.85
        else:
            score = 0.6  # name@something with no dot: likely UPI, kept for recall
        out.append(_ent(t, "UPI", m.start(), m.end(), score, "upi"))
    return out


_MOBILE = re.compile(
    r"(?<![\d+])((?:(?:\+|00)91[ -]?|91[ -]|0)?)"
    r"([6-9]\d{4}[ -]?\d{5}|[6-9]\d{2}[ -]?\d{3}[ -]?\d{4})(?!\d)"
)
_LANDLINE = re.compile(
    r"(?<![\d+])((?:\+|00)91[ -]?\(?0?|\(?0)(\d{2,4})\)?[ -]?(\d{3,4})[ -]?(\d{4})(?!\d)"
)


def find_phone(t: str, low: str) -> list[Entity]:
    out = []
    for m in _MOBILE.finditer(t):
        if has_negative(low, m.start()):
            continue
        prefixed = m.group(1).strip() != ""
        ctx = has_context(low, m.start(), m.end(), "PHONE")
        score = 0.97 if (ctx or prefixed) else 0.85
        out.append(_ent(t, "PHONE", m.start(), m.end(), score, "phone"))
    for m in _LANDLINE.finditer(t):
        digits = m.group(2) + m.group(3) + m.group(4)
        if len(digits) != 10 or m.group(2)[0] in "06789":
            continue  # STD codes start 1-5; 6-9 is a mobile, handled above
        intl = m.group(1).startswith(("+", "00"))
        if not (intl or has_context(low, m.start(), m.end(), "PHONE")):
            continue
        if has_negative(low, m.start()):
            continue
        out.append(_ent(t, "PHONE", m.start(), m.end(), 0.92, "landline"))
    return out


_VEHICLE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2})[ -]?(\d{1,2}[A-Za-z]?)[ -]?([A-Za-z]{1,3})[ -]?(\d{4})"
    r"(?![A-Za-z0-9])"
)
_VEHICLE_BH = re.compile(
    r"(?<![A-Za-z0-9])(\d{2})[ -]?BH[ -]?(\d{4})[ -]?([A-Z]{1,2})(?![A-Za-z0-9])", re.I
)


def find_vehicle(t: str, low: str) -> list[Entity]:
    out = []
    for m in _VEHICLE.finditer(t):
        if m.group(1).upper() not in STATE_CODES:
            continue
        if not (m.group(0).isupper() or m.group(0).islower()):
            continue  # "Up 2 Me 1234"-style mixed case is prose, not a plate
        out.append(_ent(t, "VEHICLE", m.start(), m.end(), 0.9, "vehicle"))
    for m in _VEHICLE_BH.finditer(t):
        out.append(_ent(t, "VEHICLE", m.start(), m.end(), 0.92, "vehicle_bh"))
    return out


_CARD = re.compile(r"(?<!\d)(?<!\d\.)(\d{4}(?:[ -]?\d{4}){2}[ -]?\d{1,7})(?!\d|\.\d)")


def find_card(t: str, low: str) -> list[Entity]:
    out = []
    for m in _CARD.finditer(t):
        raw = m.group(1)
        digits = digits_only(raw)
        if not card_valid(digits):
            continue
        ctx = has_context(low, m.start(), m.end(), "CARD")
        grouped = bool(re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}", raw))
        if ctx:
            score = 0.98
        elif grouped and not has_negative(low, m.start()):
            score = 0.85
        else:
            continue
        out.append(_ent(t, "CARD", m.start(), m.end(), score, "card"))
    return out


_ACCOUNT = re.compile(r"(?<!\d)(?<!\d\.)(\d(?:[ -]?\d){8,17})(?!\d|\.\d)")


def find_bank_account(t: str, low: str) -> list[Entity]:
    out = []
    for m in _ACCOUNT.finditer(t):
        if not 9 <= len(digits_only(m.group(1))) <= 18:
            continue
        if not has_context(low, m.start(), m.end(), "BANK_ACCOUNT"):
            continue  # account numbers have no fixed shape: a bank word nearby is required
        if has_negative(low, m.start()):
            continue
        out.append(_ent(t, "BANK_ACCOUNT", m.start(), m.end(), 0.9, "bank_account"))
    return out


_MONTHS = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|"
    "july|august|september|october|november|december"
)
_DATE = re.compile(
    rf"(?<!\d)(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-](?:19|20)\d{{2}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})\.?,?\s+(?:19|20)\d{{2}}"
    rf"|(?:{_MONTHS})\.?\s+\d{{1,2}},?\s+(?:19|20)\d{{2}}"
    rf"|(?:19|20)\d{{2}}-\d{{2}}-\d{{2}})(?!\d)",
    re.I,
)


def find_dob(t: str, low: str) -> list[Entity]:
    return [
        _ent(t, "DOB", m.start(), m.end(), 0.95, "dob")
        for m in _DATE.finditer(t)
        if has_context(low, m.start(), m.end(), "DOB")
    ]


Detector = Callable[[str, str], list[Entity]]

DETECTORS: tuple[Detector, ...] = (
    find_email,
    find_upi,
    find_gstin,
    find_pan,
    find_ifsc,
    find_card,
    find_aadhaar,
    find_vehicle,
    find_phone,
    find_bank_account,
    find_dob,
)

# Tie-break order when two detections overlap with the same score (higher wins).
PRIORITY = {
    "EMAIL": 11,
    "UPI": 10,
    "GSTIN": 9,
    "CARD": 8,
    "AADHAAR": 7,
    "PAN": 6,
    "IFSC": 5,
    "VEHICLE": 4,
    "BANK_ACCOUNT": 3,
    "PHONE": 2,
    "DOB": 1,
}
