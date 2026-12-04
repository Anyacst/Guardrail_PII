"""Phase 14: the 5 shipped ID-card templates (synthetic OCR text only)."""

import pytest

from guard.detect.validators import mrz_check_digit
from guard.extract.idcard import classify
from guard.extract.image import id_card_reason

AADHAAR = "4918 2736 4507"  # passes Verhoeff, synthetic
CARD_SIZE = (856, 540)  # ID-1 shape: adds the weak "shape" evidence
FILLER = " The applicant agrees to the terms of the scheme and the rules of the office." * 12


def mrz() -> str:
    """Synthetic Indian passport MRZ with correct check digits."""
    line1 = "P<INDSPECIMEN<<TEST<PERSON".ljust(44, "<")
    number, birth, expiry, personal = "Z1234567<", "900115", "300114", "<" * 14
    body = (
        number + mrz_check_digit(number) + "IND" + birth + mrz_check_digit(birth) + "F"
        + expiry + mrz_check_digit(expiry) + personal + "<"
    )  # fmt: skip
    composite = body[0:10] + body[13:20] + body[21:43]
    return f"{line1}\n{body}{mrz_check_digit(composite)}"


CARDS = {
    "aadhaar front": (
        "aadhaar",
        f"Government of India\nTest Specimen\nDOB: 12/03/1994\nFemale\n{AADHAAR}\n"
        "मेरा आधार, मेरी पहचान",
    ),
    "aadhaar front, blurry, no issuer": ("aadhaar", f"{AADHAAR}\nDOB 12/03/1994\nFEMALE"),
    "aadhaar front, misread issuer": (
        "aadhaar",
        f"Govermnent of lndia\nDOB 12/03/1994\nFEMALE\n{AADHAAR}",
    ),
    "aadhaar back": (
        "aadhaar",
        "Unique Identification Authority of India\n"
        f"Address: S/O Test Father, 12 Test Lane, Pune 411001\n{AADHAAR}\nhelp@uidai.gov.in",
    ),
    "masked aadhaar": (
        "aadhaar",
        "Government of India\nYour Aadhaar No: XXXX XXXX 4507\nDOB: 12/03/1994",
    ),
    "pan": (
        "pan",
        "INCOME TAX DEPARTMENT GOVT. OF INDIA\nPermanent Account Number Card\nABCPE1234F\n"
        "Name\nTEST SPECIMEN\nDate of Birth\n01/01/1990",
    ),
    "pan, blurry (futurebug case)": ("pan", "INCOMF TAX DEPARTMFNT\nABCPE1234F\nRAHUL VFRMA"),
    "passport data page": (
        "passport",
        f"REPUBLIC OF INDIA\nPassport No. Z1234567\nSurname\nSPECIMEN\n{mrz()}",
    ),
    "passport, MRZ only": ("passport", f"Passport\n{mrz()}"),
    "passport address page": (
        "passport",
        "Name of Father / Legal Guardian\nTEST FATHER\nName of Mother: Test Mother\n"
        "File No. PA1234567890123",
    ),
    "driving licence": (
        "driving_licence",
        "Indian Union Driving Licence\nIssued by Government of Maharashtra\n"
        "DL No: MH12 2015 0012345\nDOB: 01/01/1990\nValid Till: 01/01/2035\nCOV: LMV MCWG",
    ),
    "driving licence, blurry": ("driving_licence", "DRIVlNG LICENCE\nMH12 2015 0012345"),
    "voter id": (
        "voter_id",
        "ELECTION COMMISSION OF INDIA\nELECTOR PHOTO IDENTITY CARD\nABC1234567\n"
        "Elector's Name: Test Specimen\nFather's Name: Test Father\nSex: Male",
    ),
    "voter id, blurry": ("voter_id", "ELECTI0N COMMISSl0N OF lNDIA\nABC1234567"),
    "e-aadhaar, full page": (
        "aadhaar",
        "Unique Identification Authority of India\nEnrolment No: 1234/12345/12345\n"
        f"Your Aadhaar No.: {AADHAAR}\n" + FILLER,
    ),
}


@pytest.mark.parametrize("case", list(CARDS))
def test_cards_are_detected(case):
    expected, text = CARDS[case]
    r = classify(text, size=CARD_SIZE)  # OCR text comes from an image of the card
    assert r.is_id, (case, r)
    assert r.document_type == expected, (case, r)


NOT_CARDS = {
    "mentions aadhaar": "Please attach a copy of your Aadhaar card.",
    "letter with a typed aadhaar": f"मेरा नाम प्रिया शर्मा है। मेरा आधार नंबर {AADHAAR} है।",
    "invoice": "TAX INVOICE\nInvoice No: 1234\nBill to: Test Person\nPhone 9876543210\nTotal 4500",
    "long form naming ids": "Aadhaar, Government of India, DOB, Female. PAN card. " + FILLER,
    "college id": (
        "XYZ Institute of Technology\nStudent Identity Card\nName: Test Student\n"
        "Roll No: 21BCS1234\nDOB: 01/01/2003\nValid upto: 2025"
    ),
    "business card": "Test Person\nSenior Engineer\nPhone: 9876543210\ntest@example.com",
    "pan in a sentence": "My PAN is ABCPE1234F, please update it.",
    "family photo": "A family photo",
}


@pytest.mark.parametrize("case", list(NOT_CARDS))
def test_other_images_are_not_cards(case):
    r = classify(NOT_CARDS[case], size=CARD_SIZE)  # even when card-shaped
    assert not r.is_id, (case, r)


def test_aadhaar_qr_decides_alone():
    xml = '<PrintLetterBarcodeData uid="491827364507" name="Test"/>'
    assert classify("", qr=[xml]).is_id
    assert classify("", qr=["1" * 300]).is_id  # secure QR: very long number


def test_generic_qr_never_decides():
    assert not classify("Scan & Pay\nTest Store", qr=["upi://pay?pa=shop@okicici"]).is_id
    assert not classify("", qr=["https://example.com/menu"]).is_id
    assert not classify("", qr=["12345"]).is_id


def test_face_and_card_shape_add_weak_evidence():
    weak = "Government of India\nDOB: 12/03/1994"  # issuer + 1 field = 5: below medium (6)
    assert classify(weak).band == "low"
    assert classify(weak, size=CARD_SIZE).band == "medium"  # + shape
    assert classify(weak, size=CARD_SIZE, faces=1).band == "high"  # + face


def test_reason_names_type_and_evidence_never_values():
    text = CARDS["pan"][1]
    reason = id_card_reason(text, [])
    assert reason.startswith("PAN card (")
    assert "ABCPE1234F" not in reason and "1990" not in reason
    assert id_card_reason(NOT_CARDS["invoice"], []) is None
