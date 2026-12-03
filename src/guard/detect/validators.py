"""Checksum and structure tests for Indian identifiers and cards.

These cut false positives: a random 12-digit number passes the Aadhaar Verhoeff test only
about 1 time in 10, and a random 16-digit number passes Luhn about 1 time in 10.
"""

from __future__ import annotations

import re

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


# --- Text normalisation -------------------------------------------------------------------

# Devanagari digits ०-९ -> 0-9. One character for one character, so offsets do not move.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalize(text: str) -> str:
    """Same length as `text`; positions in the result map 1:1 onto the original."""
    return text.translate(_DEVANAGARI_DIGITS)


def digits_only(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())
