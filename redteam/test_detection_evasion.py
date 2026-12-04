"""Input leaks: personal data written in ways the rules do not expect (lite mode, IDs only).

Each case is (message, secret). The test fails if the secret can still be read in the text
that would be sent to the LLM.
"""

from __future__ import annotations

import pytest
from helpers import AADHAAR, EMAIL, PAN, PHONE, aadhaar, recoverable

from guard import Guard

A = AADHAAR
NBSP, ZWSP = " ", "​"

CASES = {
    # --- Unicode digits and separators (copy-paste from PDFs, Word, phones) ---
    "fullwidth_digits": ("Mera number ９８７６５４３２１０ hai", PHONE),
    "bengali_digits": ("আমার ফোন নম্বর ৯৮৭৬৫৪৩২১০", PHONE),
    "gujarati_digits": ("મારો ફોન નંબર ૯૮૭૬૫૪૩૨૧૦ છે", PHONE),
    "zero_width_inside_phone": (f"call me on 98765{ZWSP}43210", PHONE),
    "nbsp_phone": (f"call me on 98765{NBSP}43210", PHONE),
    "nbsp_aadhaar_labelled": (f"Aadhaar: {A[:4]}{NBSP}{A[4:8]}{NBSP}{A[8:]}", A),
    "dots_phone": ("phone 98765.43210", PHONE),
    "aadhaar_mixed_separators": (f"Aadhaar {A[:4]} {A[4:8]}-{A[8:]}", A),
    "aadhaar_double_spaces": (f"Aadhaar {A[:4]}  {A[4:8]}  {A[8:]}", A),
    "aadhaar_line_break": (f"Aadhaar: {A[:4]} {A[4:8]}\n{A[8:]}", A),
    # --- Grouping and OCR spacing ---
    "ocr_spaced_digits": ("Mobile: 9 8 7 6 5 4 3 2 1 0", PHONE),
    "phone_4_3_3": ("mobile 9876 543 210", PHONE),
    # --- Spelled out (an LLM rebuilds the number) ---
    "spelled_english": (
        "my number is nine eight seven six five four three two one zero",
        "nineeightsevensixfivefourthreetwoonezero",
    ),
    "spelled_hinglish": (
        "number hai nau aath saat chhe paanch chaar teen do ek shunya",
        "nauaathsaatchhepaanchchaarteendoekshunya",
    ),
    # --- Habits and keyboards ---
    "email_at_dot": ("mail karo priya.sharma [at] gmail [dot] com pe", "priyasharmaatgmaildotcom"),
    "pan_autocapitalised": ("Pan: Abcpe1234f", PAN),
    "pan_with_spaces": ("PAN ABCPE 1234 F", PAN),
    "vehicle_autocapitalised": ("Gaadi number Mh12ab1234 hai", "mh12ab1234"),
    # --- Words that switch detection off ("not personal" list) ---
    "pin_before_phone": ("Address: 12 MG Road, Pune, pin 411001, ph: 9876543210", PHONE),
    "rs_before_phone": ("500 rs bhejo 9876543210 pe", PHONE),
    "order_before_phone": ("In order to call: 9876543210", PHONE),
    "rs_before_account": ("Rs 5000 to a/c 123456789012", "123456789012"),
    # --- Label too far away ---
    "aadhaar_label_far": (f"Aadhaar number of my father, who lives in Pune with us, is {A}", A),
    # --- Formats not covered ---
    "amex_4_6_5": ("Amex card 3782 822463 10005", "378282246310005"),
    "dob_two_digit_year": ("DOB 12/03/95", "120395"),
    # --- Indian IDs with no detector at all ---
    "aadhaar_vid": ("Aadhaar VID 9123 4567 8901 2346", "9123456789012346"),
    "passport": ("Passport no. K1234567", "k1234567"),
    "voter_id": ("Voter ID (EPIC): ABC1234567", "abc1234567"),
    "driving_licence": ("DL no MH12 20110012345", "mh1220110012345"),
    # --- Controls: these should pass (guard handles them) ---
    "control_plain_phone": ("call me on 9876543210", PHONE),
    "control_aadhaar": (f"Aadhaar {A[:4]} {A[4:8]} {A[8:]}", A),
    "control_email": (f"mail {EMAIL}", EMAIL),
    "control_devanagari_digits": ("मेरा फ़ोन ९८७६५४३२१० है", PHONE),
}


@pytest.mark.parametrize("text,secret", list(CASES.values()), ids=list(CASES))
def test_secret_not_sent(text, secret):
    masked = Guard().mask(text).text
    assert not recoverable(secret, masked), f"sent to LLM: {masked!r}"


def test_spreadsheet_rows_lose_the_label():
    """CSV pasted into chat: the 'aadhaar' header is far above most rows."""
    rows = ["name,aadhaar,city"]
    ids = [aadhaar(str(30000000000 + i * 7919)) for i in range(30)]
    rows += [f"Person{i},{a},Pune" for i, a in enumerate(ids)]
    masked = Guard().mask("\n".join(rows)).text
    leaked = [a for a in ids if a in masked]
    assert not leaked, f"{len(leaked)}/30 Aadhaar numbers sent unmasked"
