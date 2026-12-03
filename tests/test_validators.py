import pytest

from guard.detect.validators import (
    aadhaar_valid,
    card_valid,
    gstin_check_char,
    gstin_valid,
    ifsc_valid,
    luhn_valid,
    normalize,
    pan_valid,
    verhoeff_check_digit,
    verhoeff_valid,
)


def test_verhoeff_known_value():
    assert verhoeff_check_digit("236") == "3"
    assert verhoeff_valid("2363")
    assert not verhoeff_valid("2364")


@pytest.mark.parametrize("base", ["23456789012", "98765432101", "50001234567"])
def test_verhoeff_generate_then_validate(base):
    assert verhoeff_valid(base + verhoeff_check_digit(base))


def test_aadhaar_rules():
    good = "23456789012" + verhoeff_check_digit("23456789012")
    assert aadhaar_valid(good)
    assert not aadhaar_valid("1" + good[1:])  # cannot start with 0 or 1
    assert not aadhaar_valid(good[:-1])  # 11 digits
    assert not aadhaar_valid("234567890123")  # checksum wrong


def test_luhn_and_card():
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert card_valid("4111111111111111")
    assert card_valid("378282246310005")  # Amex test number
    assert not card_valid("9111111111111110")  # Luhn-valid shape but unknown network prefix


def test_pan_holder_type():
    assert pan_valid("ABCPE1234F")  # P = person
    assert pan_valid("abcpe1234f")
    assert not pan_valid("ABCXE1234F")  # X is not a holder type
    assert not pan_valid("ABCP1234F")


def test_gstin():
    assert gstin_valid("27AAPFU0939F1ZV")
    assert gstin_valid("07AAGFF2194N1Z1")
    assert not gstin_valid("27AAPFU0939F1ZW")  # wrong check character
    assert not gstin_valid("45AAPFU0939F1ZV")  # no state 45
    assert gstin_check_char("27AAPFU0939F1Z") == "V"


def test_ifsc():
    assert ifsc_valid("HDFC0001234")
    assert not ifsc_valid("HDFC1001234")  # 5th character must be 0


def test_normalize_keeps_length():
    s = "आधार २३४५ ६७८९"
    assert normalize(s) == "आधार 2345 6789"
    assert len(normalize(s)) == len(s)
