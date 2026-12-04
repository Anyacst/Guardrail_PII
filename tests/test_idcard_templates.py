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


# --- phase 21: more types, generic fallback, negatives -------------------------------------

MORE_CARDS = {
    "transgender id": (
        "transgender_id",
        "National Portal for Transgender Persons\nTransgender Identity Card\n"
        "Issued by District Magistrate, Test District\nName: Test Specimen\n"
        "Gender: Transgender\nCard No: TG/2026/000123",
    ),
    "jan aadhaar": (
        "jan_aadhaar",
        "Government of Rajasthan\nJan Aadhaar\nJan Aadhaar No: 1234567890\n"
        "Head of Family: Test Specimen\nAddress: 12 Test Lane, Jaipur",
    ),
    "echs": (
        "echs",
        "Ex-Servicemen Contributory Health Scheme\nMinistry of Defence\nCard No: DL1234567890\n"
        "Name: Test Specimen\nRelation: Self\nParent Polyclinic: Test Cantt",
    ),
    "cghs": (
        "cghs",
        "Central Government Health Scheme\nMinistry of Health and Family Welfare\n"
        "Ben ID: 12345678\nName: Test Specimen\nBlood Group: B+\nValid upto: 2030",
    ),
    "central ppo, full page": (
        "central_ppo",
        "Central Pension Accounting Office\nPension Payment Order\nPPO No: 123456789012\n"
        "Name of the Pensioner: Test Specimen\nDate of Retirement: 31/03/2026\n" + FILLER,
    ),
    "certificate of identity": (
        "certificate_of_identity",
        "Identity Certificate\nRegional Passport Office, Delhi\nCertificate No: 1234567\n"
        "Surname: SPECIMEN\nPlace of Birth: Test Town\nDate of Issue: 01/01/2026",
    ),
}


@pytest.mark.parametrize("case", list(MORE_CARDS))
def test_more_id_types_are_detected(case):
    expected, text = MORE_CARDS[case]
    r = classify(text, size=CARD_SIZE)
    assert r.is_id and r.document_type == expected, (case, r)


GENERIC = (
    "Government of Testland\nDepartment Identity Card\nName: Test Specimen\n"
    "Father's Name: Test Father\nDOB: 01/01/1990\nBlood Group: O+"
)


def test_generic_government_id_needs_a_face():
    r = classify(GENERIC, size=CARD_SIZE, faces=1)
    assert r.is_id and r.document_type == "generic_govt_id", r
    assert not classify(GENERIC, size=CARD_SIZE, faces=0).is_id
    assert not classify(GENERIC, size=CARD_SIZE).is_id  # face unknown counts as missing


def test_generic_needs_two_fields_and_a_card_word():
    one_field = "Government of Testland\nIdentity Card\nName: Test Specimen"
    assert not classify(one_field, size=CARD_SIZE, faces=1).is_id
    no_card_word = GENERIC.replace("Department Identity Card", "Department Pass")
    assert not classify(no_card_word, size=CARD_SIZE, faces=1).is_id


def test_specific_template_beats_generic():
    text = MORE_CARDS["cghs"][1] + "\nGovernment of India\nIdentity Card\nDOB: 01/01/1990"
    r = classify(text, size=CARD_SIZE, faces=1)
    assert r.document_type == "cghs", r


MORE_NOT_CARDS = {
    "private employee badge": (
        "Testcorp Software Pvt Ltd\nEmployee Identity Card\nName: Test Specimen\n"
        "Emp ID: TC12345\nBlood Group: A+\nValid upto: 2027"
    ),
    "bank passbook": (
        "Test Gramin Bank\nSavings Account Passbook\nName: Test Specimen\n"
        "Account No: 123456789012\nIFSC: TEST0001234\nBranch: Test Nagar\nDOB: 01/01/1980"
    ),
    "kisan credit card": (
        "Test Gramin Bank\nKisan Credit Card\nInterest subvention scheme, Government of India\n"
        "Card No: 1234 5678 9012\nName: Test Farmer\nFather's Name: Test Father\n"
        "Valid upto: 2029"
    ),
    "jan dhan passbook": (
        "Pradhan Mantri Jan Dhan Yojana\nGovernment of India\nTest Bank, Test Branch\n"
        "Passbook\nName: Test Specimen\nAccount No: 123456789012\nDOB: 01/01/1985"
    ),
}


@pytest.mark.parametrize("case", list(MORE_NOT_CARDS))
def test_badges_passbooks_and_kcc_are_not_ids(case):
    r = classify(MORE_NOT_CARDS[case], size=CARD_SIZE, faces=1)  # even with a face
    assert not r.is_id, (case, r)
