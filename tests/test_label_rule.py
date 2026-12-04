"""Phase 17: label rule and low-OCR-confidence check on OCR words (no Tesseract needed)."""

from collections import Counter

import pytest

from guard import Guard
from guard.sanitize.common import (
    find_labels,
    label_values,
    low_confidence,
    mask_word_groups,
)
from guard.sanitize.images import Word, words_to_text


def words(*lines: str, conf: float = 95.0) -> list[Word]:
    """One Word per space-separated token; each argument is one OCR line."""
    out = []
    for n, line in enumerate(lines):
        for k, token in enumerate(line.split()):
            out.append(Word(token, (k * 50, n * 40, k * 50 + 40, n * 40 + 30), (1, 1, n), conf))
    return out


def covered_text(ws: list[Word], covered: set[int] = frozenset()) -> list[tuple[str, str]]:
    return [(" ".join(ws[k].text for k in idx), t) for idx, t in label_values(ws, set(covered))]


@pytest.mark.parametrize(
    "line, value, etype",
    [
        ("Name: Priya Sharma", "Priya Sharma", "PERSON"),
        ("Name : Priya Sharma", "Priya Sharma", "PERSON"),
        ("Name - Priya Sharma", "Priya Sharma", "PERSON"),
        ("Name; Priya Sharma", "Priya Sharma", "PERSON"),  # OCR reads ":" as ";"
        ("name: priya sharma", "priya sharma", "PERSON"),
        ("Father's Name: Ramesh Kumar", "Ramesh Kumar", "PERSON"),
        ("Father’s Name: Ramesh Kumar", "Ramesh Kumar", "PERSON"),
        ("Anil S/O Suresh Verma", "Suresh Verma", "PERSON"),  # relation: no separator needed
        ("DOB: 12/03/1994", "12/03/1994", "DOB"),
        ("D.O.B. : 12/03/1994", "12/03/1994", "DOB"),
        ("Date of Birth: 12/03/1994", "12/03/1994", "DOB"),
        ("‘Address: 14 Test Lane, Pune", "14 Test Lane, Pune", "ADDRESS"),  # stray quote
        ("Mobile No: 98765 43210", "98765 43210", "PHONE"),
        ("Name:Priya Sharma", "Name:Priya Sharma", "PERSON"),  # read as one word: cover it
    ],
)
def test_value_after_a_label_is_covered(line, value, etype):
    assert covered_text(words(line)) == [(value, etype)]


def test_value_stops_at_the_next_label_and_the_line_end():
    ws = words("Customer Name: Rohan Gupta Phone: 9123456780", "Rohan Gupta again")
    assert covered_text(ws) == [("Rohan Gupta", "PERSON"), ("9123456780", "PHONE")]


def test_no_separator_no_label():
    assert covered_text(words("Name Priya Sharma")) == []
    assert covered_text(words("Your name is Priya")) == []
    assert covered_text(words("Phone 9123456780")) == []


def test_label_at_line_end_covers_nothing():
    assert covered_text(words("Name:", "Priya Sharma")) == []  # value on the next line


def test_detected_words_are_not_covered_twice():
    ws = words("Phone: 9876543210 (home)")
    assert covered_text(ws, covered={1}) == [("(home)", "PHONE")]
    ws = words("Phone: 9876543210 /")
    assert covered_text(ws, covered={1}) == []  # punctuation alone is not a value


def test_any_name_label_counts():
    # Over-covering is accepted: "Product Name: Laptop" loses "Laptop" in the image.
    assert find_labels(words("Product Name: Laptop"))[0][2] == "PERSON"


def test_label_value_gets_a_placeholder_that_restores():
    g = Guard({"mode": "lite"})
    ws = words("Name: Priya Sharma", "DOB: 12/03/1994")
    masked = Counter()
    groups = mask_word_groups(g, "s", ws, masked)
    rules = {name: rule for _, name, rule in groups}
    (person,) = [n for n, rule in rules.items() if rule == "label"]  # lite mode misses names
    assert person.startswith("<PERSON") and "detect" in rules.values()  # DOB: regex
    assert masked["PERSON"] == 1 and masked["DOB"] == 1
    assert g.check_reply(f"Hello {person}", session="s").text == "Hello Priya Sharma"


def test_label_rule_can_be_switched_off_and_respects_allow():
    g = Guard({"mode": "lite"})
    ws = words("Name: Priya Sharma")
    assert mask_word_groups(g, "s", ws, Counter(), labels=False) == []
    allowed = Guard({"mode": "lite", "allow": ["Priya Sharma"]})
    assert mask_word_groups(allowed, "s", ws, Counter()) == []


def test_low_confidence():
    sure = words("Quarterly sales went up by twelve percent this year")
    assert not low_confidence(sure)
    shaky = sure[:7] + words("smudge blot scrawl", conf=30)
    assert low_confidence(shaky)  # 3 unsure of 10 words
    one_bad = words("Quarterly sales went up by twelve percent this year now") + words(
        "xq kz", conf=20
    )
    assert not low_confidence(one_bad)  # only 2 unsure words
    assert not low_confidence(words("| ~ .", conf=10))  # marks, not words
    assert not low_confidence([])  # no text at all (a photo)


def test_ocr_split_at_at_sign_is_joined():
    text, owner = words_to_text(words("Paid to teststore @okicici"))
    assert text == "Paid to teststore@okicici"
    assert owner[-1] == 3 and owner[text.index("@") - 1] == 2
