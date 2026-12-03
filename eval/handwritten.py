"""Hand-written evaluation messages (eval/data/handwritten.jsonl).

Messy, realistic chat text written to be different from the generator's templates: typos,
missing labels, mixed scripts, phone-number UPI IDs and look-alike numbers. Values are
synthetic. Gold spans are found by locating each listed value, so offsets are never typed.

    uv run python eval/handwritten.py
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "data" / "handwritten.jsonl"

# (language, text, [(type, value), ...]); every occurrence of a value is labelled.
CASES: list[tuple[str, str, list[tuple[str, str]]]] = [
    # --- English -----------------------------------------------------------------------
    ("en", "hi my aadhar no is 491827364507 pls update", [("AADHAAR", "491827364507")]),
    ("en", "PAN- abcpe1234f", [("PAN", "abcpe1234f")]),
    ("en", "my no. is 98765 43210, call after 6", [("PHONE", "98765 43210")]),
    (
        "en",
        "Contact: +91-9123456780 / rahul.verma@Gmail.com",
        [("PHONE", "+91-9123456780"), ("EMAIL", "rahul.verma@Gmail.com")],
    ),
    ("en", "pay me on 9876543210@ybl", [("UPI", "9876543210@ybl")]),
    ("en", "Landline (022) 2345 6789, extension 12", [("PHONE", "(022) 2345 6789")]),
    ("en", "Card ending 4111 1111 1111 1111 got declined", [("CARD", "4111 1111 1111 1111")]),
    (
        "en",
        "acct 001234567890 ifsc SBIN0004321",
        [("BANK_ACCOUNT", "001234567890"), ("IFSC", "SBIN0004321")],
    ),
    ("en", "GST: 27AAPFU0939F1ZV", [("GSTIN", "27AAPFU0939F1ZV")]),
    ("en", "car no mh 12 ab 4567 hit my bike", [("VEHICLE", "mh 12 ab 4567")]),
    ("en", "born on 14th August 1994", [("DOB", "14th August 1994")]),
    (
        "en",
        "I'm Vikram Iyer, flat 7B Lake View Towers, Indiranagar, Bengaluru 560038",
        [
            ("PERSON", "Vikram Iyer"),
            ("ADDRESS", "flat 7B Lake View Towers, Indiranagar, Bengaluru 560038"),
        ],
    ),
    (
        "en",
        "adhaar 3057-1928-3648 and pan QWEPR5678T",
        [("AADHAAR", "3057-1928-3648"), ("PAN", "QWEPR5678T")],
    ),
    ("en", "Sending UPI to priya.sharma@okaxis now", [("UPI", "priya.sharma@okaxis")]),
    ("en", "Visa 4012 8888 8888 1881 exp 09/28", [("CARD", "4012 8888 8888 1881")]),
    (
        "en",
        "Mail anjali_p@yahoo.co.in or call 8800112233",
        [("EMAIL", "anjali_p@yahoo.co.in"), ("PHONE", "8800112233")],
    ),
    (
        "en",
        "The aadhaar on file is 8172 6354 0911, the old one was 8172 6354 0911 too",
        [("AADHAAR", "8172 6354 0911")],
    ),
    (
        "en",
        "Please call Sneha Reddy at 7012345678",
        [("PERSON", "Sneha Reddy"), ("PHONE", "7012345678")],
    ),
    # --- Hinglish ------------------------------------------------------------------------
    (
        "hinglish",
        "bhai mera adhar 5647 3829 1027 hai, link kar do",
        [("AADHAAR", "5647 3829 1027")],
    ),
    ("hinglish", "mera paytm 9988776655 hai usi pe bhejo", [("PHONE", "9988776655")]),
    ("hinglish", "paise rohit.k@oksbi pe daal do yaar", [("UPI", "rohit.k@oksbi")]),
    (
        "hinglish",
        "khata no. 50100987654321 hai HDFC0001234 branch",
        [("BANK_ACCOUNT", "50100987654321"), ("IFSC", "HDFC0001234")],
    ),
    ("hinglish", "pan card abcpe1234f wala hai mera", [("PAN", "abcpe1234f")]),
    ("hinglish", "gaadi ka number DL-3C-AB-1234 hai", [("VEHICLE", "DL-3C-AB-1234")]),
    (
        "hinglish",
        "Mera naam Pooja Gupta hai aur main Lajpat Nagar, Delhi 110024 mein rehti hoon",
        [("PERSON", "Pooja Gupta"), ("ADDRESS", "Lajpat Nagar, Delhi 110024")],
    ),
    ("hinglish", "janamdin 03/11/1998 hai mera", [("DOB", "03/11/1998")]),
    ("hinglish", "is number pe whatsapp karo +91 98111 22334", [("PHONE", "+91 98111 22334")]),
    ("hinglish", "card 5555 5555 5555 4444 se payment fail hua", [("CARD", "5555 5555 5555 4444")]),
    (
        "hinglish",
        "aadhaar 7291 0384 7562 aur phone 9090909090 dono same account se linked",
        [("AADHAAR", "7291 0384 7562"), ("PHONE", "9090909090")],
    ),
    ("hinglish", "email kar do arjun.nair@outlook.com pe", [("EMAIL", "arjun.nair@outlook.com")]),
    (
        "hinglish",
        "Amit bhai ka number 9812345670 hai",
        [("PERSON", "Amit"), ("PHONE", "9812345670")],
    ),
    # --- Devanagari ----------------------------------------------------------------------
    ("hi", "मेरा आधार ४९१८ २७३६ ४५०७ है", [("AADHAAR", "४९१८ २७३६ ४५०७")]),
    ("hi", "मेरा मोबाइल नंबर ९८७६५४३२१० है", [("PHONE", "९८७६५४३२१०")]),
    ("hi", "मेरा नाम राहुल वर्मा है", [("PERSON", "राहुल वर्मा")]),
    ("hi", "खाता संख्या 123456789012 है", [("BANK_ACCOUNT", "123456789012")]),
    ("hi", "पैन कार्ड ABCPE1234F है", [("PAN", "ABCPE1234F")]),
    ("hi", "यूपीआई आईडी sneha@ybl है", [("UPI", "sneha@ybl")]),
    ("hi", "जन्म तिथि 05/06/1990", [("DOB", "05/06/1990")]),
    # --- Negatives: look like PII but are not ----------------------------------------------
    ("negative", "PIN code 411001 and OTP 482913, do not share the OTP", []),
    ("negative", "Order #234567890123 will arrive Monday", []),
    ("negative", "Salary credited Rs 1,25,000 on 01/04/2025", []),
    ("negative", "Version 2.3.4.5 fixes the login bug", []),
    ("negative", "ISBN 9780306406157 is the book code", []),
    ("negative", "Call the toll free number 1800 425 3800", []),
    ("negative", "Team size grew from 1234 to 5678 people", []),
    ("negative", "Mail support@ourbank.com for help", []),
    ("negative", "Pancake recipe: 2 eggs, 1 cup flour", []),
    ("negative", "invoice 7890123456 ka payment pending hai", []),
    ("negative", "Room 1204, floor 12 pe meeting hai", []),
    ("negative", "UTR 123456789012 for the transfer", []),
]


def build() -> list[dict]:
    samples = []
    for i, (lang, text, labels) in enumerate(CASES):
        entities = []
        for etype, value in labels:
            start = text.find(value)
            if start < 0:
                raise ValueError(f"case {i}: {value!r} not in text")
            while start >= 0:
                entities.append(
                    {"type": etype, "start": start, "end": start + len(value), "value": value}
                )
                start = text.find(value, start + len(value))
        entities.sort(key=lambda e: e["start"])
        samples.append(
            {
                "id": f"hw-{i:03d}",
                "lang": lang,
                "source": "handwritten",
                "text": text,
                "entities": entities,
            }
        )
    return samples


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    samples = build()
    with OUT.open("w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"wrote {len(samples)} samples to {OUT}")


if __name__ == "__main__":
    main()
