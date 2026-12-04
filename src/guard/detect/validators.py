"""Checksum and structure tests for Indian identifiers and cards.

These cut false positives: a random 12-digit number passes the Aadhaar Verhoeff test only
about 1 time in 10, and a random 16-digit number passes Luhn about 1 time in 10.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# --- Verhoeff (Aadhaar) -------------------------------------------------------------------

_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_valid(digits: str) -> bool:
    if not digits.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(digits: str) -> str:
    """Check digit to append to `digits` (used to build valid synthetic test data)."""
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def aadhaar_valid(digits: str) -> bool:
    """12 digits, first digit 2-9, Verhoeff check digit correct."""
    return len(digits) == 12 and digits[0] in "23456789" and verhoeff_valid(digits)


# --- Luhn (cards) -------------------------------------------------------------------------


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) < 2:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


_CARD_PREFIX = re.compile(r"^(?:4|5[1-5]|2[2-7]|3[47]|6|8[12]|508)")


def card_valid(digits: str) -> bool:
    """13-19 digits, a known network prefix (Visa, Mastercard, Amex, RuPay...), Luhn correct."""
    return 13 <= len(digits) <= 19 and bool(_CARD_PREFIX.match(digits)) and luhn_valid(digits)


# --- PAN, GSTIN, IFSC ---------------------------------------------------------------------

# 4th character of a PAN is the holder type: P person, C company, H HUF, F firm, A AOP,
# T trust, B BOI, L local authority, J artificial juridical person, G government, E LLP.
_PAN_HOLDER = frozenset("PCHFATBLJGE")
_PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")


def pan_valid(pan: str) -> bool:
    pan = pan.upper()
    return bool(_PAN_RE.match(pan)) and pan[3] in _PAN_HOLDER


_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14.upper()):
        prod = _GST_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += prod // 36 + prod % 36
    return _GST_CHARS[(36 - total % 36) % 36]


def gstin_valid(gstin: str) -> bool:
    """15 chars: state code 01-38 (or 97/99), a PAN, entity code, 'Z', check character."""
    g = gstin.upper()
    if not _GSTIN_RE.match(g):
        return False
    state = int(g[:2])
    if not (1 <= state <= 38 or state in (97, 99)):
        return False
    return pan_valid(g[2:12]) and gstin_check_char(g[:14]) == g[14]


_IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def ifsc_valid(ifsc: str) -> bool:
    return bool(_IFSC_RE.match(ifsc))


# --- Vehicle registration -----------------------------------------------------------------

STATE_CODES = frozenset(
    "AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR "
    "PB PY RJ SK TN TR TS UK UP WB".split()
)


# --- Driving licence ----------------------------------------------------------------------

# Current national format: state code, RTO number, year of issue, 7 digits
# ("MH12 2015 0012345", "MH-12-2015-0012345", "MH1220150012345"). Older state formats
# are not checked here; they count only after a "DL No" label.
_DL_RE = re.compile(r"^([A-Z]{2})[ -]?(\d{2})[ -]?((?:19|20)\d{2})[ -]?(\d{7})$")
DL_STATE_CODES = STATE_CODES | {"UA"}  # UA: Uttarakhand's code on older licences


def dl_valid(number: str, current_year: int | None = None) -> bool:
    """State code is real and the year of issue is not in the future."""
    import datetime

    m = _DL_RE.match(number.strip().upper())
    if not m:
        return False
    year = current_year or datetime.date.today().year
    return m.group(1) in DL_STATE_CODES and int(m.group(3)) <= year


# --- Passport machine-readable zone (ICAO 9303, TD3) --------------------------------------

# Two lines of 44 characters at the foot of the passport data page:
#   P<IND<surname><<given<names<<<<<<<<<<<<<<<<<
#   <doc no 9><c><nat 3><birth 6><c><sex><expiry 6><c><personal no 14><c><composite c>
MRZ_LEN = 44
_MRZ_LINE1 = re.compile(r"^P[A-Z<][A-Z<]{3}[A-Z<]{39}$")
_MRZ_LINE2 = re.compile(
    r"^[A-Z0-9<]{9}[0-9<][A-Z<]{3}[0-9]{6}[0-9][MFX<][0-9]{6}[0-9][A-Z0-9<]{14}[0-9<][0-9]$"
)
_MRZ_WEIGHTS = (7, 3, 1)
# OCR confusions in fields that may only hold digits (dates and check digits).
_MRZ_DIGIT_FIX = str.maketrans("OQDILZSBG", "001112586")


@dataclass(frozen=True, slots=True)
class MrzCheck:
    country: str  # issuing state, e.g. "IND"
    checks_passed: int  # of `checks_total`: number, birth, expiry, personal number, composite
    checks_total: int = 5

    @property
    def all_passed(self) -> bool:
        return self.checks_passed == self.checks_total


def mrz_check_digit(field: str) -> str:
    """ICAO 9303: 0-9 keep their value, A-Z are 10-35, '<' is 0; weights 7, 3, 1."""
    total = 0
    for i, ch in enumerate(field):
        if ch.isdigit():
            value = int(ch)
        elif "A" <= ch <= "Z":
            value = ord(ch) - 55
        else:
            value = 0
        total += value * _MRZ_WEIGHTS[i % 3]
    return str(total % 10)


def _clean_mrz_line(line: str) -> str:
    line = re.sub(r"\s+", "", line.upper()).replace("«", "<")
    return line


def _fix_digits(line2: str) -> str:
    """Apply digit fixes only where the format allows digits alone."""
    chars = list(line2)
    for start, end in ((9, 10), (13, 20), (21, 28), (42, 44)):
        for i in range(start, end):
            if chars[i] != "<":
                chars[i] = chars[i].translate(_MRZ_DIGIT_FIX)
    return "".join(chars)


def mrz_valid(line1: str, line2: str) -> MrzCheck | None:
    """Check a TD3 (passport) MRZ. Returns None if the lines do not have the MRZ shape;
    otherwise how many of the 5 check digits are right (OCR noise can break some)."""
    line1, line2 = _clean_mrz_line(line1), _clean_mrz_line(line2)
    if line1.startswith("P") and 10 <= len(line1) < MRZ_LEN:
        # OCR often drops the trailing fillers of the name; line 2 stays strict (check digits).
        line1 = line1.ljust(MRZ_LEN, "<")
    if len(line1) != MRZ_LEN or len(line2) != MRZ_LEN or not _MRZ_LINE1.match(line1):
        return None
    line2 = _fix_digits(line2)
    if not _MRZ_LINE2.match(line2):
        return None

    def ok(field: str, check: str) -> bool:
        if check == "<":  # allowed only for an empty optional field
            return set(field) == {"<"}
        return mrz_check_digit(field) == check

    composite = line2[0:10] + line2[13:20] + line2[21:43]
    passed = sum(
        (
            ok(line2[0:9], line2[9]),
            ok(line2[13:19], line2[19]),
            ok(line2[21:27], line2[27]),
            ok(line2[28:42], line2[42]),
            ok(composite, line2[43]),
        )
    )
    return MrzCheck(country=line1[2:5].replace("<", ""), checks_passed=passed)


def find_mrz(text: str) -> MrzCheck | None:
    """Find a passport MRZ in OCR text: two neighbouring lines with the MRZ shape.
    Returns the best-scoring pair, or None."""
    lines = [_clean_mrz_line(x) for x in text.splitlines()]
    lines = [x for x in lines if x]
    best: MrzCheck | None = None
    for a, b in zip(lines, lines[1:], strict=False):
        found = mrz_valid(a, b)
        if found and (best is None or found.checks_passed > best.checks_passed):
            best = found
    return best


# --- Text normalisation -------------------------------------------------------------------

INVISIBLE = "\x00"  # placeholder for characters a reader cannot see (removed by `compact`)
_SPACES = frozenset("               　\t")
_DASHES = frozenset("‐‑‒–—―−﹘﹣－")


class _Fold(dict):
    """Per-character fold, built lazily and cached: always one character for one character.

    - digits of any script (Devanagari, Bengali, Gujarati, fullwidth...) -> 0-9
    - unusual spaces (no-break, thin, ideographic, tab) -> " "; dashes and minus -> "-"
    - invisible characters (zero-width, soft hyphen, NUL, tag characters...) -> INVISIBLE
    - compatibility forms (fullwidth letters) -> their plain letter
    """

    def __missing__(self, code: int) -> str:
        ch = chr(code)
        cat = unicodedata.category(ch)
        if cat == "Nd":
            out = str(unicodedata.digit(ch))
        elif ch in _SPACES:
            out = " "
        elif ch in _DASHES:
            out = "-"
        elif cat == "Cf" or ch == "\x00" or ch == "­":
            out = INVISIBLE
        else:
            nfkc = unicodedata.normalize("NFKC", ch)
            out = nfkc if len(nfkc) == 1 else ch
        if len(out.lower()) != 1:  # e.g. "İ".lower() is two characters: keep lengths stable
            out = out.lower()[0]
        self[code] = out
        return out


_FOLD = _Fold()


def normalize(text: str) -> str:
    """Same length as `text`; positions in the result map 1:1 onto the original.

    Invisible characters become INVISIBLE; use `compact` to drop them."""
    if text.isascii() and "\x00" not in text and "\t" not in text:
        return text
    return text.translate(_FOLD)


def compact(norm: str) -> tuple[str, list[int] | None]:
    """Drop INVISIBLE characters. Returns the text and, if anything was dropped, the original
    index of every remaining character (None means positions are unchanged)."""
    if INVISIBLE not in norm:
        return norm, None
    keep = [i for i, ch in enumerate(norm) if ch != INVISIBLE]
    return norm.replace(INVISIBLE, ""), keep


def fold(text: str) -> tuple[str, list[int] | None]:
    """`normalize` then `compact`: what the detectors read, plus the map back to `text`."""
    return compact(normalize(text))


def map_span(offsets: list[int] | None, start: int, end: int) -> tuple[int, int]:
    """Span in folded text -> span in the original text."""
    if offsets is None:
        return start, end
    return offsets[start], offsets[end - 1] + 1


_NUMBER_WORDS = {
    # English
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # Hinglish (romanised Hindi)
    "shunya": "0", "sunya": "0", "shoonya": "0", "ek": "1", "do": "2", "teen": "3",
    "char": "4", "chaar": "4", "chār": "4", "paanch": "5", "panch": "5", "pach": "5",
    "chhe": "6", "chhah": "6", "che": "6", "chah": "6", "cheh": "6", "saat": "7", "sat": "7",
    "aath": "8", "aat": "8", "ath": "8", "nau": "9", "no": "9",
}  # fmt: skip
NUMBER_WORD_RE = re.compile(
    r"(?<![a-z])(?:double |triple )?(?:"
    + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
    + r")(?:[\s,.-]+(?:double |triple )?(?:"
    + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
    + r")){6,}(?![a-z])"
)


def words_to_digits(text: str) -> str:
    """'nine eight double seven' -> '9877'. Non-number words are ignored."""
    out, repeat = [], 1
    for w in re.findall(r"[a-zā]+", text.lower()):
        if w == "double":
            repeat = 2
        elif w == "triple":
            repeat = 3
        elif w in _NUMBER_WORDS:
            out.append(_NUMBER_WORDS[w] * repeat)
            repeat = 1
    return "".join(out)


def digits_only(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())
