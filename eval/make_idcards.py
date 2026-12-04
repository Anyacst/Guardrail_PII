"""Render the synthetic ID-card eval set (phase 15). Needs Google Chrome.

    uv run python eval/make_idcards.py

Every card is a plain SPECIMEN layout with fake data: no emblem, no logo, no real card design,
and a grey silhouette instead of a face. Two layout variants per type: A is used to tune the
weights, B to report the numbers. Blur is applied by `run_idcard.py`, not stored.
"""

from __future__ import annotations

import base64
import html
import io
import json
import subprocess
import tempfile
from pathlib import Path

import qrcode
from PIL import Image

from guard.detect.validators import mrz_check_digit, verhoeff_check_digit

OUT = Path(__file__).parent / "data" / "idcards"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

AADHAAR_A = "4918 2736 4507"  # synthetic, Verhoeff-valid
_B = "23456789012"
AADHAAR_B = f"{_B[:4]} {_B[4:8]} {_B[8:]}{verhoeff_check_digit(_B)}"
CARD = (856, 540)  # ID-1 ratio 1.585
PAGE = (880, 620)  # passport page ratio 1.42
A4 = (900, 1273)

FACE = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="150" height="190">'
        b'<rect width="150" height="190" fill="#ddd"/><circle cx="75" cy="70" r="38" fill="#999"/>'
        b'<rect x="25" y="120" width="100" height="70" rx="40" fill="#999"/></svg>'
    ).decode()
)

STYLES = {
    "A": "font-family:Arial,Helvetica,sans-serif;",
    "B": "font-family:Georgia,'Times New Roman',serif;",
}
DEVANAGARI = "'Kohinoor Devanagari','Devanagari Sangam MN',Arial"


def shot(html: str, size: tuple[int, int]) -> Image.Image:
    with tempfile.TemporaryDirectory() as d:
        page, png = Path(d) / "p.html", Path(d) / "p.png"
        page.write_text(html, encoding="utf-8")
        subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--window-size={size[0]},{size[1]}",
                f"--screenshot={png}",
                page.as_uri(),
            ],
            check=True,
            capture_output=True,
        )
        return Image.open(png).convert("RGB")


def qr_uri(payload: str) -> str:
    buf = io.BytesIO()
    qrcode.make(payload).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def page(body: str, variant: str, size: tuple[int, int], extra_css: str = "") -> str:
    w, h = size
    return f"""<html><head><meta charset="utf-8"><style>
body{{margin:0;{STYLES[variant]}}}
.card{{box-sizing:border-box;width:{w}px;height:{h}px;border:3px solid #333;border-radius:16px;
padding:22px 28px;position:relative;font-size:24px;line-height:1.35;background:#fafafa}}
.spec{{color:#c00;font-weight:bold;font-size:20px;letter-spacing:1px}}
.face{{width:150px;height:190px}} .big{{font-size:32px;letter-spacing:2px;font-weight:bold}}
.hi{{font-family:{DEVANAGARI}}} .mono{{font-family:'Courier New',monospace;font-size:25px;
letter-spacing:1px}} {extra_css}
</style></head><body><div class="card">{body}</div></body></html>"""


def with_face(variant: str, text: str) -> str:
    side = "left" if variant == "A" else "right"
    margin = "margin-right:24px" if side == "left" else "margin-left:24px"
    return f'<img class="face" style="float:{side};{margin}" src="{FACE}">{text}'


def mrz(number: str, birth: str, sex: str, expiry: str, surname: str, given: str) -> str:
    line1 = f"P<IND{surname}<<{given.replace(' ', '<')}".ljust(44, "<")
    number = number.ljust(9, "<")
    personal = "<" * 14
    body = (
        number + mrz_check_digit(number) + "IND" + birth + mrz_check_digit(birth) + sex
        + expiry + mrz_check_digit(expiry) + personal + "<"
    )  # fmt: skip
    composite = body[0:10] + body[13:20] + body[21:43]
    return f"{html.escape(line1)}<br>{html.escape(body + mrz_check_digit(composite))}"


SPEC = '<div class="spec">SPECIMEN - SYNTHETIC TEST DATA</div>'


def cards(v: str) -> dict[str, tuple[str, str, tuple[int, int]]]:
    """name -> (expected type, html, size)."""
    aadhaar = AADHAAR_A if v == "A" else AADHAAR_B
    name, father = (
        ("Ravi Specimen", "Mohan Specimen") if v == "A" else ("Asha Testcase", "Gopal Testcase")
    )
    dob = "12/03/1994" if v == "A" else "05/11/1988"
    sex = ("Male", "M") if v == "A" else ("Female", "F")
    pan = "ABCPE1234F" if v == "A" else "PQRTS5678K"
    dl = "MH12 2015 0012345" if v == "A" else "KA05 2018 0098765"
    epic = "ABC1234567" if v == "A" else "XYZ7654321"
    pno = "Z1234567" if v == "A" else "Y7654321"
    qr = qr_uri(
        f'<PrintLetterBarcodeData uid="{aadhaar.replace(" ", "")}" name="{name}" yob="1990"/>'
    )
    hindi = '<div class="hi">भारत सरकार</div>' if v == "B" else ""
    surname, given = name.split()[1].upper(), name.split()[0].upper()
    birth = "900115" if v == "A" else "881105"
    mrz_lines = mrz(pno, birth, sex[1], "300114", surname, given)
    dob_label = "DOB" if v == "A" else "Date of Birth"
    out = {
        "aadhaar_front": (
            "aadhaar",
            page(
                with_face(
                    v,
                    f"""{SPEC}
<div style="font-size:26px;font-weight:bold">Government of India</div>{hindi}
<div>{name}</div><div>{dob_label}: {dob}</div><div>{sex[0]}</div>
<div class="big" style="margin-top:40px;clear:both;text-align:center">{aadhaar}</div>""",
                ),
                v,
                CARD,
            ),
            CARD,
        ),
        "aadhaar_back": (
            "aadhaar",
            page(
                f"""{SPEC}
<img src="{qr}" style="float:right;width:200px">
<div style="font-weight:bold">Unique Identification Authority of India</div>
<div>Address: S/O {father}, 14 Test Lane,</div><div>Sample Nagar, Pune 411001</div>
<div class="big" style="margin-top:30px">{aadhaar}</div><div>help@uidai.gov.in</div>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "e_aadhaar": (
            "aadhaar",
            page(
                f"""{SPEC}
<div style="font-size:28px;font-weight:bold">Unique Identification Authority of India</div>
<p>Enrolment No.: 1234/12345/12345</p><p>To<br>{name}<br>S/O {father}<br>14 Test Lane,
Sample Nagar, Pune 411001</p>
<p>Your Aadhaar No. : <b>{aadhaar}</b></p>
<p>Aadhaar is proof of identity, not of citizenship. Verify identity using secure QR code or
offline XML or online authentication. Aadhaar is valid throughout the country. You can use
Aadhaar to avail various government and non-government services. Keep your mobile number and
email address updated in Aadhaar. Carry Aadhaar in your smart phone and use the app.</p>
<p>This letter is a synthetic specimen made for software testing. It is not a real document
and holds no real person's data.</p>""",
                v,
                A4,
            ),
            A4,
        ),
        "pan": (
            "pan",
            page(
                with_face(
                    v,
                    f"""{SPEC}
<div style="font-weight:bold">INCOME TAX DEPARTMENT &nbsp; GOVT. OF INDIA</div>
<div>Permanent Account Number Card</div><div class="big">{pan}</div>
<div>Name</div><div>{name.upper()}</div><div>Father's Name</div><div>{father.upper()}</div>
<div>Date of Birth</div><div>{dob}</div>""",
                ),
                v,
                CARD,
            ),
            CARD,
        ),
        "passport_data": (
            "passport",
            page(
                with_face(
                    v,
                    f"""{SPEC}
<div style="font-weight:bold">REPUBLIC OF INDIA &nbsp; Passport</div>
<div>Type: P &nbsp; Country Code: IND &nbsp; Passport No.: {pno}</div>
<div>Surname: {name.split()[1].upper()}</div><div>Given Name(s): {name.split()[0].upper()}</div>
<div>Nationality: INDIAN &nbsp; Sex: {sex[1]}</div><div>Date of Birth: {dob}</div>
<div class="mono" style="position:absolute;bottom:22px;left:28px">{mrz_lines}</div>""",
                ),
                v,
                PAGE,
            ),
            PAGE,
        ),
        "passport_address": (
            "passport",
            page(
                f"""{SPEC}
<div>Name of Father / Legal Guardian</div><div>{father.upper()}</div>
<div>Name of Mother: SITA SPECIMEN</div><div>Name of Spouse:</div>
<div>Address: 14 TEST LANE, SAMPLE NAGAR, PUNE 411001</div>
<div>File No.: PA1234567890123</div>""",
                v,
                PAGE,
            ),
            PAGE,
        ),
        "driving_licence": (
            "driving_licence",
            page(
                with_face(
                    v,
                    f"""{SPEC}
<div style="font-weight:bold">Indian Union Driving Licence</div>
<div>Issued by Transport Department (test)</div><div>DL No: {dl}</div>
<div>Name: {name}</div><div>S/O: {father}</div><div>DOB: {dob}</div>
<div>Valid Till: 01/01/2035</div><div>COV: LMV MCWG</div><div>Blood Group: O+</div>""",
                ),
                v,
                CARD,
            ),
            CARD,
        ),
        "voter_id": (
            "voter_id",
            page(
                with_face(
                    v,
                    f"""{SPEC}
<div style="font-weight:bold">ELECTION COMMISSION OF INDIA</div>
<div>ELECTOR PHOTO IDENTITY CARD</div><div class="big">{epic}</div>
<div>Elector's Name: {name}</div><div>Father's Name: {father}</div>
<div>Sex: {sex[0]}</div><div>Date of Birth: {dob}</div>""",
                ),
                v,
                CARD,
            ),
            CARD,
        ),
    }
    out.update(more_cards(v, name, father, dob, sex[0]))
    return out


def card(v: str, body: str, face: bool = True, size: tuple[int, int] = CARD) -> tuple:
    body = f"{SPEC}\n{body}"
    return page(with_face(v, body) if face else body, v, size), size


def more_cards(v: str, name: str, father: str, dob: str, sex: str) -> dict:
    """Phase 21 types: invented layouts, SPECIMEN, no emblems."""
    a = v == "A"
    fam_id = "1234567890" if a else "2345678901"
    ppo = "123456789012" if a else "234567890123"
    out = {
        "transgender_id": card(
            v,
            f"""<div style="font-weight:bold">National Portal for
Transgender Persons</div><div>Transgender Identity Card</div>
<div>Issued by District Magistrate, Test District</div><div>Name: {name}</div>
<div>Gender: Transgender</div><div>Card No: TG/2026/{"000123" if a else "004567"}</div>""",
        ),
        "jan_aadhaar": card(
            v,
            f"""<div style="font-weight:bold">Government of Rajasthan</div>
<div class="big">Jan Aadhaar</div><div>Jan Aadhaar No: {fam_id}</div>
<div>Head of Family: {name}</div><div>Address: 12 Test Lane, Jaipur</div>""",
        ),
        "echs": card(
            v,
            f"""<div style="font-weight:bold">Ex-Servicemen Contributory Health
Scheme</div><div>Ministry of Defence</div><div>Card No: {"DL1234567890" if a else "PN9876543210"}
</div><div>Name: {name}</div><div>Relation: Self</div><div>Parent Polyclinic: Test Cantt</div>""",
        ),
        "cghs": card(
            v,
            f"""<div style="font-weight:bold">Central Government Health Scheme</div>
<div>Ministry of Health and Family Welfare</div><div>Ben ID: {"12345678" if a else "87654321"}</div>
<div>Name: {name}</div><div>Blood Group: B+</div><div>Valid upto: 2030</div>""",
        ),
        "central_ppo": card(
            v,
            f"""<div style="font-size:28px;font-weight:bold">Central Pension
Accounting Office</div><div class="big">Pension Payment Order</div><p>PPO No: {ppo}</p>
<p>Name of the Pensioner: {name}<br>Date of Birth: {dob}<br>Date of Retirement: 31/03/2026</p>
<p>Basic pension and family pension are payable as authorised in this order. The disbursing
authority shall pay the pension on the last working day of each month and record each payment.
This order is a synthetic specimen made for software testing and holds no real data.</p>""",
            size=A4,
        ),
        "certificate_of_identity": card(
            v,
            f"""<div style="font-weight:bold">Identity
Certificate</div><div>Regional Passport Office, Delhi</div>
<div>Certificate No: {"1234567" if a else "7654321"}</div>
<div>Surname: {name.split()[1].upper()}</div><div>Given Name: {name.split()[0].upper()}</div>
<div>Place of Birth: Test Town</div><div>Date of Issue: 01/01/2026</div>""",
            size=PAGE,
        ),
        "generic_govt_id": card(
            v,
            f"""<div style="font-weight:bold">Government of
Testland</div><div>Department Identity Card</div><div>Name: {name}</div>
<div>Father's Name: {father}</div><div>DOB: {dob}</div><div>Blood Group: O+</div>""",
        ),
    }
    return {k: (k, html_, size) for k, (html_, size) in out.items()}


def more_negatives(v: str) -> dict:
    """Phase 21 negatives: a private badge, a Kisan Credit Card, a Jan Dhan passbook."""
    name = "Ravi Specimen" if v == "A" else "Asha Testcase"
    out = {
        "employee_badge": card(
            v,
            f"""<div style="font-weight:bold">Testcorp Software Pvt
Ltd</div><div>Employee Identity Card</div><div>Name: {name}</div><div>Emp ID: TC12345</div>
<div>Blood Group: A+</div><div>Valid upto: 2027</div>""",
        ),
        "kisan_credit_card": card(
            v,
            f"""<div style="font-weight:bold">Test Gramin Bank</div>
<div>Kisan Credit Card</div><div>Interest subvention scheme, Government of India</div>
<div>Card No: 1234 5678 9012</div><div>Name: {name}</div><div>Valid upto: 2029</div>""",
        ),
        "jan_dhan_passbook": card(
            v,
            f"""<div style="font-weight:bold">Pradhan Mantri Jan Dhan
Yojana</div><div>Government of India</div><div>Test Bank, Test Branch - Passbook</div>
<div>Name: {name}</div><div>Account No: 123456789012</div><div>DOB: 01/01/1985</div>""",
        ),
    }
    return {k: (None, html_, size) for k, (html_, size) in out.items()}


UPI_PAYLOAD = "upi://pay?pa=teststore@okicici&pn=Test%20Store"


def negatives(v: str) -> dict[str, tuple[str | None, str, tuple[int, int]]]:
    """name -> (None, html, size). `govt_form_with_aadhaar` is the known over-block case."""
    UPI_QR = qr_uri(UPI_PAYLOAD)  # noqa: N806
    long_text = (
        "<p>The applicant declares that the information given in this form is true. The office "
        "may verify the details with the records. Incomplete forms will not be processed. "
        "Please attach self-attested copies of the documents listed below and sign each page."
        "</p>"
    ) * 3
    if v == "A":
        return {
            "invoice": (
                None,
                page(
                    f"""{SPEC}<div class="big">TAX INVOICE</div>
<div>Invoice No: INV-2026-0042</div><div>Bill to: Ravi Specimen</div>
<div>Phone: 9876543210</div><div>Laptop x1 &nbsp; Rs 52,000</div><div>Total: Rs 52,000</div>""",
                    v,
                    CARD,
                ),
                CARD,
            ),
            "college_id": (
                None,
                page(
                    with_face(
                        v,
                        f"""{SPEC}
<div style="font-weight:bold">Sample Institute of Technology</div><div>Student Identity Card</div>
<div>Name: Ravi Specimen</div><div>Roll No: 21BCS1234</div><div>DOB: 12/03/2003</div>
<div>Valid upto: 2027</div>""",
                    ),
                    v,
                    CARD,
                ),
                CARD,
            ),
            "upi_poster": (
                None,
                page(
                    f"""{SPEC}
<img src="{UPI_QR}" style="float:right;width:260px">
<div class="big">Scan &amp; Pay</div><div>Test Store</div><div>teststore@okicici</div>""",
                    v,
                    CARD,
                ),
                CARD,
            ),
            "letter_with_aadhaar": (
                None,
                page(
                    f"""{SPEC}
<p>To the Branch Manager,</p><p>My name is Ravi Specimen. My Aadhaar number is {AADHAAR_A}.
Please update it in my account.</p><p>Thank you</p>""",
                    v,
                    CARD,
                ),
                CARD,
            ),
            "application_form": (
                None,
                page(
                    f"""{SPEC}<div class="big">Application Form</div>
<p>Name: ______ &nbsp; Aadhaar: ______ &nbsp; PAN: ______ &nbsp; Date of Birth: ______</p>
{long_text}""",
                    v,
                    A4,
                ),
                A4,
            ),
            "govt_form_with_aadhaar": (
                None,
                page(
                    f"""{SPEC}<div class="big">Application Form</div>
<div>Government of India (test office)</div><p>Name: Ravi Specimen &nbsp; Aadhaar: {AADHAAR_A}</p>
{long_text}""",
                    v,
                    A4,
                ),
                A4,
            ),
        }
    return {
        "receipt": (
            None,
            page(
                f"""{SPEC}<div class="big">RECEIPT</div>
<div>Receipt No: 7781</div><div>Received from: Asha Testcase</div><div>Amount: Rs 1,200</div>
<div>Date: 05/11/2026</div>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "business_card": (
            None,
            page(
                f"""{SPEC}<div class="big">Asha Testcase</div>
<div>Senior Engineer, Test Systems Pvt Ltd</div><div>Phone: 9123456780</div>
<div>asha@example.com</div>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "passbook": (
            None,
            page(
                f"""{SPEC}<div style="font-weight:bold">Sample Bank - Savings Passbook</div>
<div>Account No: 50100987654321</div><div>IFSC: SMPL0001234</div><div>Name: Asha Testcase</div>
<div>Statement of account</div>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "menu": (
            None,
            page(
                f"""{SPEC}<div class="big">Menu</div><div>Masala Dosa ..... 120</div>
<div>Idli Vada ..... 80</div><div>Filter Coffee ..... 40</div>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "chat_screenshot": (
            None,
            page(
                f"""{SPEC}<p>Asha: hi, my PAN is PQRTS5678K</p>
<p>Agent: thanks, we will update it</p><p>Asha: and my phone is 9123456780</p>""",
                v,
                CARD,
            ),
            CARD,
        ),
        "hindi_letter": (
            None,
            page(
                f"""{SPEC}<p class="hi">सेवा में, शाखा प्रबंधक</p>
<p class="hi">मेरा नाम आशा है। मेरा आधार नंबर {AADHAAR_B} है।</p>""",
                v,
                CARD,
            ),
            CARD,
        ),
    }


def main() -> None:
    manifest = []
    for v in ("A", "B"):
        folder = OUT / v
        folder.mkdir(parents=True, exist_ok=True)
        items = {**cards(v), **negatives(v), **more_negatives(v)}
        for name, (expected, markup, size) in items.items():
            img = shot(markup, size)
            path = folder / f"{name}.png"
            img.save(path, optimize=True)
            faces = markup.count(FACE)  # face signal for the sanitiser path (no detector)
            manifest.append(
                {"file": f"{v}/{name}.png", "split": v, "expected": expected, "faces": faces}
            )
            print(path.relative_to(OUT), img.size)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
