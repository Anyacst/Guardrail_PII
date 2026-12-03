"""Generate the synthetic evaluation set (eval/data/synthetic.jsonl).

Every value is synthetic. Gold spans are recorded while each template is filled, so labels
are exact, never hand-counted. Gold includes PERSON and ADDRESS, which guard cannot detect
until Phase 5: their recall is expected to be 0 for now and shows the honest gap.

    uv run python eval/generate.py            # 450 samples, seed 7
"""

from __future__ import annotations

import argparse
import json
import random
import re
import string
from pathlib import Path

from guard.detect.validators import gstin_check_char, luhn_valid, verhoeff_check_digit

OUT = Path(__file__).parent / "data" / "synthetic.jsonl"
DEV = str.maketrans("0123456789", "०१२३४५६७८९")

FIRST = ["Priya", "Rahul", "Anjali", "Vikram", "Sneha", "Arjun", "Pooja", "Rohit", "Kavya", "Amit"]
LAST = ["Sharma", "Verma", "Patel", "Iyer", "Reddy", "Singh", "Gupta", "Nair", "Das", "Khan"]
FIRST_HI = ["प्रिया", "राहुल", "अंजलि", "विक्रम", "स्नेहा", "अर्जुन"]
LAST_HI = ["शर्मा", "वर्मा", "पटेल", "सिंह", "गुप्ता"]
CITIES = [("Pune", "411001"), ("Mumbai", "400050"), ("Delhi", "110024"), ("Bengaluru", "560034")]
UPI_HANDLES = ["okhdfcbank", "okicici", "oksbi", "okaxis", "ybl", "paytm", "ibl"]
BANKS = ["HDFC", "ICIC", "SBIN", "UTIB", "KKBK", "PUNB"]
STATES = ["MH", "DL", "KA", "TN", "UP", "GJ", "RJ", "WB"]
MONTHS = ["January", "March", "June", "August", "October", "December"]


class Values:
    """Synthetic value makers. `rng` keeps the whole set reproducible."""

    def __init__(self, rng: random.Random) -> None:
        self.r = rng

    def digits(self, n: int) -> str:
        return "".join(self.r.choice(string.digits) for _ in range(n))

    def aadhaar(self, fmt: str | None = None) -> str:
        base = self.r.choice("23456789") + self.digits(10)
        a = base + verhoeff_check_digit(base)
        fmt = fmt or self.r.choice(["space", "space", "hyphen"])
        sep = {"space": " ", "hyphen": "-", "plain": ""}[fmt]
        return f"{a[:4]}{sep}{a[4:8]}{sep}{a[8:]}"

    def pan(self, holder: str = "P") -> str:
        up = string.ascii_uppercase
        return (
            "".join(self.r.choice(up) for _ in range(3))
            + holder
            + self.r.choice(up)
            + self.digits(4)
            + self.r.choice(up)
        )

    def gstin(self) -> str:
        head = f"{self.r.randint(1, 37):02d}" + self.pan(self.r.choice("CF")) + "1Z"
        return head + gstin_check_char(head)

    def ifsc(self) -> str:
        tail = "".join(self.r.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        return self.r.choice(BANKS) + "0" + tail

    def upi(self) -> str:
        name = self.r.choice(FIRST).lower() + self.r.choice(["", ".", "_"]) + self.digits(2)
        return f"{name}@{self.r.choice(UPI_HANDLES)}"

    def email(self) -> str:
        f, last = self.r.choice(FIRST).lower(), self.r.choice(LAST).lower()
        dom = self.r.choice(["gmail.com", "yahoo.co.in", "outlook.com", "company.in"])
        return f"{f}.{last}{self.digits(2)}@{dom}"

    def phone(self, fmt: str | None = None) -> str:
        n = self.r.choice("6789") + self.digits(9)
        fmt = fmt or self.r.choice(["plain", "plain", "intl", "intl_dash", "split", "zero"])
        return {
            "plain": n,
            "intl": f"+91 {n[:5]} {n[5:]}",
            "intl_dash": f"+91-{n}",
            "split": f"{n[:5]} {n[5:]}",
            "zero": f"0{n}",
        }[fmt]

    def card(self) -> str:
        while True:
            prefix = self.r.choice(["4", "51", "52", "60"])
            n = prefix + self.digits(15 - len(prefix))
            for check in string.digits:
                if luhn_valid(n + check):
                    n += check
                    break
            if len(n) == 16:
                return " ".join(n[i : i + 4] for i in range(0, 16, 4))

    def account(self) -> str:
        return self.r.choice("123456789") + self.digits(self.r.randint(9, 15))

    def vehicle(self) -> str:
        st, d = self.r.choice(STATES), f"{self.r.randint(1, 50):02d}"
        letters = "".join(self.r.choice(string.ascii_uppercase) for _ in range(2))
        num = self.digits(4)
        return self.r.choice(
            [f"{st}{d}{letters}{num}", f"{st} {d} {letters} {num}", f"{st}-{d}-{letters}-{num}"]
        )

    def dob(self) -> str:
        d, m, y = self.r.randint(1, 28), self.r.randint(1, 12), self.r.randint(1960, 2005)
        return self.r.choice([f"{d:02d}/{m:02d}/{y}", f"{d} {self.r.choice(MONTHS)} {y}"])

    def person(self) -> str:
        return f"{self.r.choice(FIRST)} {self.r.choice(LAST)}"

    def person_hi(self) -> str:
        return f"{self.r.choice(FIRST_HI)} {self.r.choice(LAST_HI)}"

    def address(self) -> str:
        city, pin = self.r.choice(CITIES)
        return f"Flat {self.r.randint(1, 99)}, Shanti Apartments, MG Road, {city} {pin}"

    # Not personal data, used in negative samples.
    def order_id(self) -> str:
        return self.r.choice("23456789") + self.digits(11)

    def amount(self) -> str:
        return f"{self.r.randint(1000, 999999):,}"

    def plain_date(self) -> str:
        return f"{self.r.randint(1, 28):02d}/{self.r.randint(1, 12):02d}/2025"


# Slot -> (gold type or None for non-PII, value maker name)
SLOTS = {
    "AADHAAR": ("AADHAAR", "aadhaar"),
    "AADHAAR_PLAIN": ("AADHAAR", "aadhaar_plain"),
    "AADHAAR_DEV": ("AADHAAR", "aadhaar_dev"),
    "PAN": ("PAN", "pan"),
    "PAN_LOWER": ("PAN", "pan_lower"),
    "GSTIN": ("GSTIN", "gstin"),
    "IFSC": ("IFSC", "ifsc"),
    "UPI": ("UPI", "upi"),
    "EMAIL": ("EMAIL", "email"),
    "PHONE": ("PHONE", "phone"),
    "PHONE_DEV": ("PHONE", "phone_dev"),
    "CARD": ("CARD", "card"),
    "ACCOUNT": ("BANK_ACCOUNT", "account"),
    "VEHICLE": ("VEHICLE", "vehicle"),
    "DOB": ("DOB", "dob"),
    "PERSON": ("PERSON", "person"),
    "PERSON_HI": ("PERSON", "person_hi"),
    "ADDRESS": ("ADDRESS", "address"),
    "ORDER": (None, "order_id"),
    "AMOUNT": (None, "amount"),
    "DATE": (None, "plain_date"),
}

TEMPLATES: dict[str, list[str]] = {
    "en": [
        "My PAN is {PAN} and my Aadhaar number is {AADHAAR}.",
        "Please update my mobile number to {PHONE}.",
        "You can reach me at {PHONE} or {EMAIL}.",
        "Refund should go to UPI ID {UPI}.",
        "Account number {ACCOUNT}, IFSC {IFSC}, please credit the amount.",
        "My credit card {CARD} was charged twice.",
        "Company GSTIN is {GSTIN}, send the invoice there.",
        "Vehicle number {VEHICLE} was challaned wrongly.",
        "Date of birth: {DOB}",
        "I am {PERSON}, my PAN is {PAN}.",
        "Name: {PERSON}, Phone: {PHONE}, Address: {ADDRESS}",
        "Ship it to {ADDRESS}. Contact {PERSON} on {PHONE}.",
        "Aadhaar {AADHAAR} is linked to mobile {PHONE}.",
        "My email is {EMAIL} and DOB is {DOB}.",
        "Debit card {CARD}, expiry next year.",
        "Please verify PAN {PAN} against GSTIN {GSTIN}.",
        "Send the OTP to {PHONE}, not to {EMAIL}.",
        "Here is the number again: {AADHAAR_PLAIN}",
    ],
    "hinglish": [
        "Mera naam {PERSON} hai, Aadhaar {AADHAAR}, refund nahi aaya.",
        "Mera PAN {PAN_LOWER} hai, check kar do.",
        "Mera number {PHONE} hai, call karo.",
        "UPI {UPI} pe paise bhej do.",
        "Mera khata number {ACCOUNT} hai aur IFSC {IFSC}.",
        "Card {CARD} se do baar paisa kat gaya.",
        "Gaadi number {VEHICLE} ka challan galat hai.",
        "Meri janam tithi {DOB} hai.",
        "Email {EMAIL} pe bhej dena, phone {PHONE} band hai.",
        "Aadhaar card number {AADHAAR} update karna hai.",
        "{PERSON} ka address {ADDRESS} hai.",
        "Bhai mera PAN {PAN} aur Aadhaar {AADHAAR} dono verify kar do.",
        "GSTIN {GSTIN} wala bill chahiye.",
        "Ye wala {AADHAAR} check karo.",
        "Isko {PHONE} pe WhatsApp kar do.",
    ],
    "hi": [
        "मेरा आधार नंबर {AADHAAR_DEV} है।",
        "मेरा फ़ोन {PHONE_DEV} है, कॉल करें।",
        "मेरा नाम {PERSON_HI} है और मेरा PAN {PAN} है।",
        "मेरा खाता {ACCOUNT} है, IFSC {IFSC}.",
        "आधार {AADHAAR} से मोबाइल {PHONE} लिंक है।",
        "मेरी जन्म तिथि {DOB} है।",
        "UPI {UPI} पर पैसे भेजें।",
        "मेरा ईमेल {EMAIL} है।",
    ],
    "negative": [
        "Order ID {ORDER} has been shipped.",
        "Revenue grew to Rs {AMOUNT} this quarter.",
        "Invoice no {ORDER} is due on {DATE}.",
        "Meeting is scheduled on {DATE} at 5 pm.",
        "Total amount ₹{AMOUNT} credited for order {ORDER}.",
        "Our company in Japan hired 40 people.",
        "Please refer to page 12 of the report.",
        "Tracking number {ORDER} pe check karo.",
        "Bill {ORDER} ka amount Rs {AMOUNT} hai.",
        "Kal {DATE} ko meeting hai.",
    ],
}


def make_value(v: Values, maker: str) -> str:
    if maker == "aadhaar_plain":
        return v.aadhaar("plain")
    if maker == "aadhaar_dev":
        return v.aadhaar("space").translate(DEV)
    if maker == "pan_lower":
        return v.pan().lower()
    if maker == "phone_dev":
        return v.phone("plain").translate(DEV)
    return getattr(v, maker)()


def fill(template: str, v: Values) -> tuple[str, list[dict]]:
    text, entities, pos = "", [], 0
    for m in re.finditer(r"\{([A-Z_]+)\}", template):
        text += template[pos : m.start()]
        etype, maker = SLOTS[m.group(1)]
        value = make_value(v, maker)
        if etype:
            entities.append(
                {"type": etype, "start": len(text), "end": len(text) + len(value), "value": value}
            )
        text += value
        pos = m.end()
    return text + template[pos:], entities


def generate(n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    v = Values(rng)
    weights = {"en": 0.33, "hinglish": 0.33, "hi": 0.17, "negative": 0.17}
    samples = []
    for i in range(n):
        lang = rng.choices(list(weights), list(weights.values()))[0]
        template = rng.choice(TEMPLATES[lang])
        text, entities = fill(template, v)
        samples.append(
            {
                "id": f"syn-{i:04d}",
                "lang": lang,
                "source": "template",
                "text": text,
                "entities": entities,
            }
        )
    return samples


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=450)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    samples = generate(args.n, args.seed)
    with OUT.open("w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"wrote {len(samples)} samples to {OUT}")


if __name__ == "__main__":
    main()
