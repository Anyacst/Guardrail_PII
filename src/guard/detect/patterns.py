"""Pattern detectors for Indian identifiers, phones, email, cards, bank accounts and dates of birth.

Each detector combines four clues: shape (regex), checksum (validators), nearby words
(context, in English, Hinglish and Devanagari) and negative words (invoice, order, amount...).
Detectors run on folded text (`validators.fold`): digits of any script become 0-9, unusual
spaces and dashes become plain ones, invisible characters are dropped. The rail maps spans back
onto the user's text.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from guard.core.rail import Entity
from guard.detect.validators import (
    NUMBER_WORD_RE,
    STATE_CODES,
    aadhaar_valid,
    card_valid,
    digits_only,
    gstin_valid,
    ifsc_valid,
    pan_valid,
    verhoeff_valid,
    words_to_digits,
)

# --- Context words ------------------------------------------------------------------------

BEFORE = 40  # characters of context looked at before a match
AFTER = 25  # and after it
# Longer look-back where a label often sits further away ("Aadhaar number of my father, who
# lives in Pune, is ..."). The checksum still has to pass.
BEFORE_BY_KIND = {"AADHAAR": 100, "BANK_ACCOUNT": 60}

CONTEXT: dict[str, tuple[str, ...]] = {
    "AADHAAR": ("aadhaar", "aadhar", "adhaar", "adhar", "uid", "uidai", "आधार"),
    "VID": ("vid", "virtual id", "virtual aadhaar"),
    "PASSPORT": ("passport", "passport no", "पासपोर्ट"),
    "VOTER_ID": (
        "voter",
        "voter id",
        "epic",
        "election card",
        "election id",
        "matdata",
        "मतदाता",
        "वोटर",
    ),
    "DRIVING_LICENCE": ("dl", "licence", "license", "driving", "ड्राइविंग", "लाइसेंस"),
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
    before = BEFORE_BY_KIND.get(kind, BEFORE)
    window = low[max(0, start - before) : start] + " " + low[end : end + AFTER]
    return bool(_CTX_RX[kind].search(window))


# Between a "not personal" word and the number only filler may sit: "order no. 123",
# "Rs 500", "invoice #123", "txn id: 123". "500 rs bhejo 98765..." or "pin 411001, ph: 98765..."
# have other words in between, so the word does not describe this number.
_NEG_GAP = re.compile(r"[\s:#.\-/]*(?:(?:no|num|number|id|code|amt)(?![a-z])[\s:#.\-/]*)?")


def has_negative(low: str, start: int) -> bool:
    window = low[max(0, start - 25) : start]
    last = None
    for m in _NEG_RX.finditer(window):
        last = m
    return last is not None and bool(_NEG_GAP.fullmatch(window[last.end() :]))


def _ent(text: str, etype: str, start: int, end: int, score: float, source: str) -> Entity:
    return Entity(etype, text[start:end], start, end, score, source)


# --- Detectors ----------------------------------------------------------------------------
# Each takes (normalised text, lower-cased normalised text) and returns entities.

_SEP12 = r"([ \-\r\n]{0,3})"  # mixed, doubled or line-break separators all count
_AADHAAR = re.compile(
    rf"(?<!\d)(?<!\d\.)([2-9]\d{{3}}){_SEP12}(\d{{4}}){_SEP12}(\d{{4}})(?!\d|\.\d)"
)


def find_aadhaar(t: str, low: str) -> list[Entity]:
    out = []
    for m in _AADHAAR.finditer(t):
        digits = m.group(1) + m.group(3) + m.group(5)
        ctx = has_context(low, m.start(), m.end(), "AADHAAR")
        grouped = m.group(2) != "" or m.group(4) != ""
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


_PAN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{5})([ -]?)(\d{4})([ -]?)([A-Za-z])(?![A-Za-z0-9])")


def find_pan(t: str, low: str) -> list[Entity]:
    out = []
    for m in _PAN.finditer(t):
        s = m.group(1) + m.group(3) + m.group(5)
        if not pan_valid(s):
            continue
        ctx = has_context(low, m.start(), m.end(), "PAN")
        spaced = bool(m.group(2) or m.group(4))
        # Mixed case like "Hello1234x" is not a PAN; accept all-upper or all-lower. A phone
        # keyboard's capital first letter ("Abcpe1234f") and spaced writing need a PAN label.
        plain_case = s.isupper() or s.islower()
        title_case = s[0].isupper() and s[1:].islower()
        if spaced and not ctx:
            continue
        if not plain_case and not (title_case and ctx):
            continue
        score = 0.97 if ctx else 0.88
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


# Written out to dodge spam bots: "priya [at] gmail [dot] com", "priya at gmail dot com".
_AT = r"(?:\s*[\[({<]\s*at\s*[\])}>]\s*|\s+at\s+)"
_DOT = r"(?:\s*[\[({<]\s*dot\s*[\])}>]\s*|\s+dot\s+|\.)"
_TLDS = r"(?:com|in|org|net|co|edu|gov|io|me|info|ac|biz|us|uk|ai|dev|app)"
_EMAIL_OBF = re.compile(
    rf"(?<![\w.@])([a-z0-9][a-z0-9._%+-]*){_AT}([a-z0-9-]+(?:{_DOT}[a-z0-9-]+)*?){_DOT}{_TLDS}"
    r"(?![a-z0-9])"
)
MAIL_PROVIDERS = frozenset(
    "gmail yahoo ymail outlook hotmail live rediffmail rediff protonmail proton icloud zoho "
    "aol gmx yandex".split()
)


def find_email(t: str, low: str) -> list[Entity]:
    out = [_ent(t, "EMAIL", m.start(), m.end(), 0.99, "email") for m in _EMAIL.finditer(t)]
    for m in _EMAIL_OBF.finditer(low):
        bracketed = any(c in m.group(0) for c in "[({<")
        provider = re.split(r"\W+", m.group(2).strip())[0]
        if "@" in m.group(0) or not (bracketed or provider in MAIL_PROVIDERS):
            continue  # "look at google dot com" is not an address
        out.append(_ent(t, "EMAIL", m.start(), m.end(), 0.9, "email_spelled"))
    return out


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
    r"([6-9]\d{4}[ .-]?\d{5}|[6-9]\d{2}[ .-]?\d{3}[ .-]?\d{4})(?!\d)"
)
# Any other grouping ("9876 543 210", OCR's "9 8 7 6 5 4 3 2 1 0", a number wrapped onto the
# next line of a narrow PDF column): only with a phone label.
_MOBILE_LOOSE = re.compile(
    r"(?<![\d+])((?:(?:\+|00)91[ .-]{0,2}|0)?)([6-9](?:(?:[ .-]{1,2}|\r?\n)\d|\d){9})(?!\d)"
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
    for m in _MOBILE_LOOSE.finditer(t):
        if has_negative(low, m.start()):
            continue
        if m.group(1).strip() or has_context(low, m.start(), m.end(), "PHONE"):
            out.append(_ent(t, "PHONE", m.start(), m.end(), 0.9, "phone_loose"))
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
        plate = m.group(0)
        compact_title = plate[0].isupper() and plate[1:].islower() and not re.search(r"[ -]", plate)
        if not (plate.isupper() or plate.islower() or compact_title):
            continue  # "Up 2 Me 1234"-style mixed case is prose; "Mh12ab1234" is a phone keyboard
        out.append(_ent(t, "VEHICLE", m.start(), m.end(), 0.9, "vehicle"))
    for m in _VEHICLE_BH.finditer(t):
        out.append(_ent(t, "VEHICLE", m.start(), m.end(), 0.92, "vehicle_bh"))
    return out


_CARD = re.compile(
    r"(?<!\d)(?<!\d\.)(\d{4}(?:[ -]?\d{4}){2}[ -]?\d{1,7}|\d{4}[ -]?\d{6}[ -]?\d{4,5})(?!\d|\.\d)"
)  # second form: Amex 4-6-5 and Diners 4-6-4


def find_card(t: str, low: str) -> list[Entity]:
    out = []
    for m in _CARD.finditer(t):
        raw = m.group(1)
        digits = digits_only(raw)
        if not card_valid(digits):
            continue
        ctx = has_context(low, m.start(), m.end(), "CARD")
        grouped = bool(
            re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}([ -])\d{6}\2\d{4,5}", raw)
        )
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
    rf"|(?:19|20)\d{{2}}-\d{{2}}-\d{{2}}"
    rf"|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2}}"  # two-digit year: only with a birth label
    rf"|\d{{1,2}}[/. -](?:{_MONTHS})[/. -](?:(?:19|20)\d{{2}}|\d{{2}}))(?!\d)",
    re.I,
)


def find_dob(t: str, low: str) -> list[Entity]:
    return [
        _ent(t, "DOB", m.start(), m.end(), 0.95, "dob")
        for m in _DATE.finditer(t)
        if has_context(low, m.start(), m.end(), "DOB")
    ]


# --- Indian IDs that need a label (their shapes are too common on their own) -------------

_PASSPORT = re.compile(r"(?<![A-Za-z0-9])([A-PR-WYa-pr-wy][1-9]\d ?\d{4}[1-9])(?![A-Za-z0-9])")
_VOTER = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{3}\d{7})(?![A-Za-z0-9])")
_DL = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2})[ -]?(\d{2})[ -]?((?:19|20)\d{2})[ -]?(\d{7})(?![A-Za-z0-9])"
)
_VID = re.compile(r"(?<!\d)(\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4})(?!\d)")


def find_passport(t: str, low: str) -> list[Entity]:
    return [
        _ent(t, "PASSPORT", m.start(), m.end(), 0.95, "passport")
        for m in _PASSPORT.finditer(t)
        if has_context(low, m.start(), m.end(), "PASSPORT")
    ]


def find_voter_id(t: str, low: str) -> list[Entity]:
    return [
        _ent(t, "VOTER_ID", m.start(), m.end(), 0.95, "voter_id")
        for m in _VOTER.finditer(t)
        if has_context(low, m.start(), m.end(), "VOTER_ID")
    ]


def find_driving_licence(t: str, low: str) -> list[Entity]:
    out = []
    for m in _DL.finditer(t):
        if m.group(1).upper() not in STATE_CODES:
            continue
        score = 0.95 if has_context(low, m.start(), m.end(), "DRIVING_LICENCE") else 0.85
        out.append(_ent(t, "DRIVING_LICENCE", m.start(), m.end(), score, "driving_licence"))
    return out


def find_vid(t: str, low: str) -> list[Entity]:
    """Aadhaar Virtual ID: 16 digits with a Verhoeff check digit, labelled VID."""
    return [
        _ent(t, "AADHAAR", m.start(), m.end(), 0.96, "aadhaar_vid")
        for m in _VID.finditer(t)
        if verhoeff_valid(digits_only(m.group(1))) and has_context(low, m.start(), m.end(), "VID")
    ]


def find_spelled_number(t: str, low: str) -> list[Entity]:
    """Numbers written as words: 'nine eight seven ...', 'nau aath saat ...'."""
    out = []
    for m in NUMBER_WORD_RE.finditer(low):
        d = words_to_digits(m.group())
        s, e = m.start(), m.end()
        if len(d) == 12 and (aadhaar_valid(d) or has_context(low, s, e, "AADHAAR")):
            etype = "AADHAAR"
        elif (
            len(d) == 10
            and d[0] in "6789"
            or 10 <= len(d) <= 12
            and has_context(low, s, e, "PHONE")
        ):
            etype = "PHONE"
        elif 9 <= len(d) <= 18 and has_context(low, s, e, "BANK_ACCOUNT"):
            etype = "BANK_ACCOUNT"
        else:
            continue
        out.append(_ent(t, etype, s, e, 0.9, "spelled"))
    return out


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
    find_passport,
    find_voter_id,
    find_driving_licence,
    find_vid,
    find_spelled_number,
)

# Detectors per context kind, used when a table column header supplies the label.
BY_KIND: dict[str, Detector] = {
    "AADHAAR": find_aadhaar,
    "PAN": find_pan,
    "PHONE": find_phone,
    "BANK_ACCOUNT": find_bank_account,
    "UPI": find_upi,
    "CARD": find_card,
    "DOB": find_dob,
    "IFSC": find_ifsc,
    "PASSPORT": find_passport,
    "VOTER_ID": find_voter_id,
    "DRIVING_LICENCE": find_driving_licence,
}

# Tie-break order when two detections overlap with the same score (higher wins).
PRIORITY = {
    "EMAIL": 11,
    "PASSPORT": 5,
    "VOTER_ID": 5,
    "DRIVING_LICENCE": 5,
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
