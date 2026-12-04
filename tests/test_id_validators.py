"""Phase 12: ID-number checks for the ID-card scorer (synthetic values only)."""

import pytest

from guard.detect.validators import (
    aadhaar_valid,
    dl_valid,
    find_mrz,
    mrz_check_digit,
    mrz_valid,
    pan_valid,
)

# ICAO 9303 specimen (fictional state "Utopia"): every check digit is published.
ICAO_LINE1 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
ICAO_LINE2 = "L898902C36UTO7408122F1204159ZE184226B<<<<<10"


def make_mrz(number: str, birth: str, sex: str, expiry: str, personal: str = "") -> tuple[str, str]:
    """A synthetic Indian passport MRZ with correct check digits."""
    line1 = "P<INDSPECIMEN<<TEST<PERSON".ljust(44, "<")
    number = number.ljust(9, "<")
    personal = personal.ljust(14, "<")
    pcheck = mrz_check_digit(personal) if personal.strip("<") else "<"
    body = (
        number
        + mrz_check_digit(number)
        + "IND"
        + birth
        + mrz_check_digit(birth)
        + sex
        + expiry
        + mrz_check_digit(expiry)
        + personal
        + pcheck
    )
    composite = body[0:10] + body[13:20] + body[21:43]
    return line1, body + mrz_check_digit(composite)


def test_icao_check_digits():
    assert mrz_check_digit("L898902C3") == "6"
    assert mrz_check_digit("740812") == "2"
    assert mrz_check_digit("120415") == "9"
    assert mrz_check_digit("ZE184226B<<<<<") == "1"


def test_icao_specimen_passes_all_checks():
    result = mrz_valid(ICAO_LINE1, ICAO_LINE2)
    assert result is not None and result.all_passed
    assert result.country == "UTO"


def test_synthetic_indian_passport():
    line1, line2 = make_mrz("Z1234567", "900115", "F", "300114")
    assert len(line2) == 44
    result = mrz_valid(line1, line2)
    assert result is not None and result.all_passed and result.country == "IND"


def test_one_wrong_digit_fails_its_checks():
    line1, line2 = make_mrz("Z1234567", "900115", "F", "300114")
    broken = line2[:13] + "910115" + line2[19:]  # birth date changed, check digit not
    result = mrz_valid(line1, broken)
    assert result is not None
    assert result.checks_passed == 3  # birth and composite fail; number, expiry, personal pass


def test_ocr_confusions_in_digit_fields_are_fixed():
    line1, line2 = make_mrz("Z1234567", "900115", "F", "300114")
    noisy = line2[:13] + "9OO1I5" + line2[19:]  # O for 0, I for 1 in the birth date
    result = mrz_valid(line1, noisy)
    assert result is not None and result.all_passed


def test_spaces_and_dropped_fillers_are_tolerated():
    line1, line2 = make_mrz("Z1234567", "900115", "M", "300114", personal="ABC123")
    spaced = " ".join(line2[i : i + 11] for i in range(0, 44, 11))
    result = mrz_valid(line1.rstrip("<") + "<<", spaced)
    assert result is not None and result.all_passed


@pytest.mark.parametrize(
    "line1, line2",
    [
        (ICAO_LINE1, ICAO_LINE2[:-1]),  # too short
        (ICAO_LINE1.replace("P<", "V<", 1), ICAO_LINE2),  # visa, not passport
        ("Republic of India passport", ICAO_LINE2),  # not an MRZ line
        (ICAO_LINE1, "Date of birth 12/03/1990 Place of issue Delhi<"),
    ],
)
def test_not_an_mrz(line1, line2):
    assert mrz_valid(line1, line2) is None


def test_find_mrz_in_ocr_text():
    line1, line2 = make_mrz("Z1234567", "900115", "F", "300114")
    text = f"REPUBLIC OF INDIA\nPassport No. Z1234567\nSurname SPECIMEN\n\n{line1}\n{line2}\n"
    result = find_mrz(text)
    assert result is not None and result.all_passed
    assert find_mrz("Invoice 12345\nTotal 4500\n") is None


@pytest.mark.parametrize(
    "number",
    [
        "MH12 2015 0012345",
        "MH-12-2015-0012345",
        "MH1220150012345",
        "dl04 2009 0123456",
        "UA07 2010 0000123",
    ],
)
def test_dl_valid(number):
    assert dl_valid(number, current_year=2026)


@pytest.mark.parametrize(
    "number",
    [
        "ZZ12 2015 0012345",  # no such state code
        "MH12 2030 0012345",  # year in the future
        "MH12 1850 0012345",  # year before 1900
        "MH12 2015 001234",  # 6 digits
        "MH12/2015/0012345",  # wrong separator
    ],
)
def test_dl_invalid(number):
    assert not dl_valid(number, current_year=2026)


def test_existing_aadhaar_and_pan_checks_unchanged():
    assert aadhaar_valid("491827364507")
    assert not aadhaar_valid("491827364508")
    assert pan_valid("ABCPE1234F")
    assert not pan_valid("ABCXE1234F")  # X is not a holder type
