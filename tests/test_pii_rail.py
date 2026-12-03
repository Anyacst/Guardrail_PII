import pytest

from guard import Action, Guard
from guard.detect.pii_rail import PiiRail
from guard.detect.validators import verhoeff_check_digit

BASE = "23456789012"
AADHAAR = BASE + verhoeff_check_digit(BASE)  # synthetic, checksum-valid
AADHAAR_SP = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"
DEV = str.maketrans("0123456789", "०१२३४५६७८९")

rail = PiiRail()


def found(text):
    return [(e.type, e.value) for e in rail.detect(text)]


# --- Positives in English, Hinglish and Devanagari --------------------------------------

POSITIVES = [
    # Hinglish chat
    (f"Mera Aadhaar {AADHAAR_SP} hai", ("AADHAAR", AADHAAR_SP)),
    ("UPI priya@okhdfc pe bhej do", ("UPI", "priya@okhdfc")),
    ("mera number 9876543210 hai, call karo", ("PHONE", "9876543210")),
    ("mera khata number 123456789012 hai", ("BANK_ACCOUNT", "123456789012")),
    ("gaadi number MH12AB1234 hai", ("VEHICLE", "MH12AB1234")),
    ("janam tithi 3 March 1990 hai", ("DOB", "3 March 1990")),
    # English
    ("PAN: ABCPE1234F", ("PAN", "ABCPE1234F")),
    ("my pan is abcpe1234f", ("PAN", "abcpe1234f")),
    ("GSTIN 27AAPFU0939F1ZV", ("GSTIN", "27AAPFU0939F1ZV")),
    ("IFSC HDFC0001234", ("IFSC", "HDFC0001234")),
    ("Call +91 98765 43210", ("PHONE", "+91 98765 43210")),
    ("reach me at +919876543210", ("PHONE", "+919876543210")),
    ("Office: +91 20 4505 3237", ("PHONE", "+91 20 4505 3237")),
    ("email priya.sharma@gmail.com", ("EMAIL", "priya.sharma@gmail.com")),
    ("credit card 4111 1111 1111 1111", ("CARD", "4111 1111 1111 1111")),
    ("A/c no 50100234567891", ("BANK_ACCOUNT", "50100234567891")),
    ("DOB: 15/08/1995", ("DOB", "15/08/1995")),
    ("vehicle 22 BH 1234 AA", ("VEHICLE", "22 BH 1234 AA")),
    # Devanagari
    (f"मेरा आधार {AADHAAR_SP.translate(DEV)} है", ("AADHAAR", AADHAAR_SP.translate(DEV))),
    ("मेरा फ़ोन ९८७६५४३२१० है", ("PHONE", "९८७६५४३२१०")),
    ("मेरा खाता 123456789012 है", ("BANK_ACCOUNT", "123456789012")),
]


@pytest.mark.parametrize(("text", "expected"), POSITIVES)
def test_positive(text, expected):
    assert expected in found(text)


# --- Negatives: things that look like PII but are not ------------------------------------

NEGATIVES = [
    "Revenue grew to 1234 5678 9012 units in FY24.",  # starts with 1, fails checksum
    "Order ID 234567890123 shipped",  # 12 digits, no Aadhaar label, fails checksum
    "amount Rs 9876543210 credited",  # money, not a phone
    "Our company in Japan hired 5 people",  # "pan" inside other words
    "meeting on 15/08/2024",  # a date without birth context
    "The meeting is Up 2 Me 1234",  # mixed case prose, not a vehicle plate
    "card 4111 1111 1111 1112",  # fails Luhn
    "Hello1234x and ABCXE1234F",  # mixed case; invalid PAN holder type
    "invoice 123456789012345",  # bare long number, no bank word
    "page 12 of 40, total 9000",
]


@pytest.mark.parametrize("text", NEGATIVES)
def test_negative(text):
    assert found(text) == []


# --- Specific traps ----------------------------------------------------------------------


def test_upi_trailing_full_stop_not_included():
    assert found("pay to priya@okhdfc.") == [("UPI", "priya@okhdfc")]


def test_email_is_not_reported_as_upi():
    assert found("mail rahul@company.co.in") == [("EMAIL", "rahul@company.co.in")]


def test_pan_inside_gstin_is_one_entity():
    assert found("GSTIN 27AAPFU0939F1ZV") == [("GSTIN", "27AAPFU0939F1ZV")]


def test_labelled_aadhaar_with_bad_checksum_still_caught():
    ents = rail.detect("Aadhaar 2345 6789 0123")  # labelled, but a typo breaks the checksum
    assert [(e.type, e.score) for e in ents] == [("AADHAAR", 0.75)]


def test_unlabelled_grouped_aadhaar_caught_with_lower_score():
    ents = rail.detect(f"ye wala {AADHAAR_SP} check karo")
    assert [(e.type, e.score) for e in ents] == [("AADHAAR", 0.85)]


def test_negative_word_suppresses_unlabelled_aadhaar_shape():
    assert found(f"ref {AADHAAR_SP}") == []


def test_unlabelled_ungrouped_aadhaar_not_caught():
    assert found(f"code {AADHAAR}") == []


def test_card_without_label_or_grouping_not_caught():
    assert found("id 4111111111111111") == []


def test_bank_word_beats_unlabelled_aadhaar_shape():
    assert found(f"A/c no {AADHAAR_SP}") == [("BANK_ACCOUNT", AADHAAR_SP)]


def test_spans_match_original_text():
    text = f"मेरा आधार {AADHAAR_SP.translate(DEV)} और PAN ABCPE1234F, UPI raj@ybl"
    for e in rail.detect(text):
        assert text[e.start : e.end] == e.value


def test_full_example_sentence():
    text = (
        f"Mera naam Priya Sharma hai, Aadhaar {AADHAAR_SP}, UPI priya@okhdfc. "
        "Refund nahi aaya, complaint likh do."
    )
    assert found(text) == [("AADHAAR", AADHAAR_SP), ("UPI", "priya@okhdfc")]


# --- Through the Guard ---------------------------------------------------------------------


def test_guard_zero_config_masks_pii():
    r = Guard().scan(f"Aadhaar {AADHAAR_SP}, PAN ABCPE1234F")
    assert r.action is Action.MASK
    assert r.receipt.to_dict()["entities"] == {"mask": {"AADHAAR": 1, "PAN": 1}}


def test_guard_block_policy():
    r = Guard({"actions": {"CARD": "block"}}).scan("card 4111 1111 1111 1111")
    assert r.blocked


def test_guard_plain_text_allowed():
    assert Guard().scan("Hello, how are you?").action is Action.ALLOW


# --- Regressions found by the Phase 4 eval -------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            f"My Aadhaar number is {AADHAAR[:4]}-{AADHAAR[4:8]}-{AADHAAR[8:]}.",
            ("AADHAAR", f"{AADHAAR[:4]}-{AADHAAR[4:8]}-{AADHAAR[8:]}"),
        ),  # full stop after number
        ("Charged on credit card 4111 1111 1111 1111.", ("CARD", "4111 1111 1111 1111")),
        ("Send the OTP to 78737 16786, thanks", ("PHONE", "78737 16786")),  # "OTP" nearby
        ("Landline (022) 2345 6789, extension 12", ("PHONE", "(022) 2345 6789")),
        ("gaadi ka number DL-3C-AB-1234 hai", ("VEHICLE", "DL-3C-AB-1234")),  # Delhi district
        ("janamdin 03/11/1998 hai mera", ("DOB", "03/11/1998")),
    ],
)
def test_eval_regressions(text, expected):
    assert expected in found(text)


def test_decimal_numbers_still_ignored():
    assert found("value 2345.6789.0124 and 12.5") == []
