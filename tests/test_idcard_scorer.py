"""Phase 13: ID-card scorer with a toy template (synthetic values only)."""

import textwrap

import pytest

from guard.extract.idcard import (
    TEMPLATE_DIR,
    TemplateError,
    _Phrase,
    classify,
    load_templates,
)

AADHAAR = "4918 2736 4507"  # passes Verhoeff, synthetic
ICAO_LINE1 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
ICAO_LINE2 = "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
FUZZY = {"exact_up_to": 3, "short_up_to": 7, "short": 1, "long": 2}

TOY = r"""
document_type: toy_card
extends: base
label: Toy card
titles: {weight: 5, patterns: ["toy identity card"]}
issuers: {weight: 4, patterns: ["ministry of toys"]}
keywords: {weight: 2, patterns: ["toyland", 're:\btoy\s+no\b']}
id_numbers:
  - name: aadhaar
    pattern: '\b[2-9]\d{3}\s?\d{4}\s?\d{4}\b'
    validator: aadhaar
    weight: 4
  - name: toy_no
    pattern: '\bTY\d{6}\b'
    label: 'toy\s+no'
    verified: false
    weight: 3
fields:
  weight: 1
  max: 3
  items:
    dob: {label: 'date\s+of\s+birth|\bdob\b', value: date}
    gender: {label: '\bgender\b', value: gender}
    name: {label: '\bname\b', value: words}
    blood: {label: 'blood\s+group', value: '(?:a|b|ab|o)[+-]'}
mrz: {weight: 5, country: UTO, min_checks: 3}
visual:
  face: {count: 1, weight: 2}
  shape: {ratio: [1.45, 1.75], weight: 1}
  qr:
    id: {weight: 4, patterns: ['re:toyuid=']}
thresholds: {medium: 5, high: 8}   # fixed here: scorer tests must not depend on tuning
"""


def write(tmp_path, name: str, body: str):
    (tmp_path / f"{name}.yaml").write_text(textwrap.dedent(body), encoding="utf-8")


@pytest.fixture
def toy(tmp_path):
    write(tmp_path, "toy", TOY)
    return load_templates(tmp_path)


def test_title_and_issuer_is_a_card(toy):
    r = classify("TOY IDENTITY CARD\nMinistry of Toys", templates=toy)
    assert r.band == "high" and r.is_id and r.document_type == "toy_card"


def test_one_kind_of_evidence_never_decides(toy):
    assert classify("TOY IDENTITY CARD", templates=toy).band == "low"
    assert classify(f"Ref {AADHAAR}", templates=toy).band == "low"  # a bare valid number
    assert classify("x", qr=["toyuid=123"], templates=toy).band == "low"  # QR alone
    assert classify("x", faces=1, templates=toy).band == "low"  # face alone


def test_weak_evidence_alone_never_decides(toy):
    text = "Toyland\nToy No: TY123456\nName: Test Person\nDOB: 01/02/1990\nGender: Female"
    r = classify(text, size=(856, 540), faces=1, templates=toy)
    assert r.band == "low"  # many weak signals, nothing strong


def test_fuzzy_matching_tolerates_ocr_errors(toy):
    r = classify("TOY IDENTlTY CARD\nMINISTRV OF TOYS", templates=toy)
    assert r.band == "high"


def test_fuzzy_matching_is_whole_word():
    assert not _Phrase("male", FUZZY).search(["female"])
    assert _Phrase("income tax", FUZZY).search(["incomf", "tax"])
    assert not _Phrase("tax", FUZZY).search(["tox"])  # 3 letters: exact only


def test_label_needs_a_value(toy):
    r = classify("TOY IDENTITY CARD\nDate of Birth\nGender", templates=toy)
    assert not any(e.startswith("field:") for e in r.evidence)
    r = classify("TOY IDENTITY CARD\nDate of Birth: 12/03/1990\nGender: Male", templates=toy)
    assert {"field:dob", "field:gender"} <= set(r.evidence)


def test_validated_number_plus_field_is_medium(toy):
    r = classify(f"{AADHAAR}\nDOB: 12/03/1990", templates=toy)
    assert r.band == "medium" and "id:aadhaar" in r.evidence


def test_invalid_number_does_not_count(toy):
    r = classify("4918 2736 4508\nDOB: 12/03/1990", templates=toy)
    assert "id:aadhaar" not in r.evidence


def test_unverified_format_counts_only_after_its_label(toy):
    assert "id:toy_no" not in classify("TY123456", templates=toy).evidence
    assert "id:toy_no" in classify("Toy No: TY123456", templates=toy).evidence


def test_negatives_cancel_weak_evidence_only(toy):
    strong = "TOY IDENTITY CARD\nMinistry of Toys\nInvoice"
    assert classify(strong, templates=toy).band == "high"  # 9 strong, negative ignored
    weak = "TOY IDENTITY CARD\nName: Test Person\nDOB: 01/02/1990\nGender: Male"
    assert classify(weak, templates=toy).band == "high"  # 5 + 3
    assert classify(weak + "\nTax Invoice", templates=toy).band == "medium"  # 5 + max(0, 3-5)


def test_qr_payloads(toy):
    assert classify("TOY IDENTITY CARD", qr=["toyuid=42"], templates=toy).band == "high"
    weak = "TOY IDENTITY CARD\nName: Test Person\nDOB: 01/02/1990\nGender: Male"
    r = classify(weak, qr=["upi://pay?pa=shop@okicici"], templates=toy)
    assert r.band == "medium" and "negative:qr" in r.evidence


def test_passport_mrz_is_strong(toy):
    r = classify(f"TOY IDENTITY CARD\n{ICAO_LINE1}\n{ICAO_LINE2}", templates=toy)
    assert "mrz" in r.evidence and r.band == "high"


def test_face_and_shape(toy):
    base = "TOY IDENTITY CARD\nDOB: 01/02/1990"
    assert classify(base, faces=1, size=(856, 540), templates=toy).band == "high"  # 5+1+2+1
    r = classify(base, faces=2, size=(1000, 1000), templates=toy)
    assert "face" not in r.evidence and "shape" not in r.evidence


def test_evidence_never_holds_values(toy):
    r = classify(f"TOY IDENTITY CARD\nName: Test Person\n{AADHAAR}", templates=toy)
    joined = " ".join(r.evidence)
    assert "4918" not in joined and "test person" not in joined.lower()


def test_best_template_and_priority(tmp_path):
    write(tmp_path, "toy", TOY)
    write(
        tmp_path,
        "generic",
        """
        document_type: generic
        extends: base
        priority: -10
        titles: {weight: 5, patterns: ["toy identity card"]}
        issuers: {weight: 4, patterns: ["ministry of toys"]}
        """,
    )
    temps = load_templates(tmp_path)
    assert (
        classify("TOY IDENTITY CARD\nMinistry of Toys", templates=temps).document_type == "toy_card"
    )


def test_inheritance_and_negatives_remove(tmp_path):
    write(
        tmp_path,
        "letterish",
        """
        document_type: letterish
        extends: base
        titles: {weight: 5, patterns: ["identity certificate"]}
        fields: {weight: 1, items: {seal: {label: '\\bseal\\b'}}}
        negatives_remove: ["dear sir"]
        """,
    )
    (t,) = load_templates(tmp_path)
    assert t.thresholds == {"medium": 6.0, "high": 8.0}  # from base
    r = classify("Dear Sir\nIdentity Certificate\nSeal", templates=[t])
    assert "negative" not in r.evidence


@pytest.mark.parametrize(
    "body, message",
    [
        ("document_type: x\nextends: base\ntitels: {weight: 1, patterns: [a]}\n", "unknown keys"),
        (
            "document_type: x\nextends: base\nkeywords: {weight: 1, patterns: ['re:(']}\n",
            "bad pattern",
        ),
        (
            "document_type: x\nextends: base\nid_numbers: [{pattern: 'a', validator: nope}]\n",
            "unknown validator",
        ),
        ("document_type: x\nextends: base\nid_numbers: [{pattern: 'A\\d+'}]\n", "needs a 'label'"),
        ("document_type: x\nextends: y\n", "unknown template"),
        ("document_type: x\nextends: x\n", "loop"),
        ("document_type: x\nextends: base\ntitles: {weight: yes, patterns: [a]}\n", "weight"),
        ("document_type: [unclosed\n", "x.yaml"),
    ],
)
def test_broken_templates_raise(tmp_path, body, message):
    (tmp_path / "x.yaml").write_text(body, encoding="utf-8")
    with pytest.raises(TemplateError, match=message):
        load_templates(tmp_path)


def test_shipped_templates_load():
    assert (TEMPLATE_DIR / "base.yaml").is_file()
    types = {t.document_type for t in load_templates()}
    assert types == {
        "aadhaar", "pan", "passport", "driving_licence", "voter_id", "generic_govt_id",
        "transgender_id", "jan_aadhaar", "echs", "cghs", "central_ppo", "certificate_of_identity",
    }  # fmt: skip


def test_requires_and_negatives_add(tmp_path):
    write(
        tmp_path,
        "fallback",
        """
        document_type: fallback
        extends: base
        issuers: {weight: 4, patterns: ["ministry of toys"]}
        keywords: {weight: 2, patterns: ["identity card"]}
        fields: {weight: 1, items: {name: {label: '\\bname\\b', value: words}}}
        requires: {kinds: [issuer, face], fields: 1}
        negatives_add: ["toy shop"]
        visual: {face: {count: 1, weight: 2}}
        """,
    )
    (t,) = load_templates(tmp_path)
    text = "Ministry of Toys\nIdentity Card\nName: Test Person"
    assert classify(text, faces=1, templates=[t]).is_id
    assert not classify(text, faces=None, templates=[t]).is_id  # unknown face: missing
    assert not classify(text.replace("Name: Test Person", ""), faces=1, templates=[t]).is_id
    assert "negative" in classify(text + "\nToy Shop", faces=1, templates=[t]).evidence


def test_requires_rejects_unknown_kinds(tmp_path):
    (tmp_path / "x.yaml").write_text(
        "document_type: x\nextends: base\nrequires: {kinds: [smell]}\n", encoding="utf-8"
    )
    with pytest.raises(TemplateError, match="unknown kinds"):
        load_templates(tmp_path)
