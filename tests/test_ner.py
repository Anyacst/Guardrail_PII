"""Phase 5: names and addresses rail. A fake pipeline stands in for the model (no download)."""

import pytest

from guard import Guard
from guard.core.config import GuardConfig
from guard.detect.names import gender_of
from guard.detect.ner import NerRail
from guard.detect.pii_rail import PiiRail
from guard.sdk import default_rails


class FakePipe:
    """Mimics transformers' token-classification pipeline with aggregation."""

    def __init__(self, spans_for):
        self.spans_for, self.calls = spans_for, []

    def __call__(self, texts, batch_size=8):
        self.calls.append(list(texts))
        out = [self.spans_for(t) for t in texts]
        return out[0] if len(out) == 1 else out  # real pipeline unwraps a single input


def find_spans(*pairs):
    """Build pipeline output by locating each (label, value, score) in the text."""

    def spans(text):
        res = []
        for label, value, score in pairs:
            i = text.find(value)
            if i >= 0:
                res.append(
                    {"entity_group": label, "score": score, "start": i, "end": i + len(value)}
                )
        return res

    return spans


def rail_with(*pairs, min_score=0.6):
    r = NerRail(min_score=min_score)
    r._pipe = FakePipe(find_spans(*pairs))
    return r


def test_maps_person_and_address_only():
    r = rail_with(
        ("PERSON", "Priya Sharma", 0.99),
        ("ADDRESS", "MG Road, Pune 411001", 0.9),
        ("AADHAAR", "2345 6789 0124", 0.99),
    )
    ents = r.detect("Priya Sharma, MG Road, Pune 411001, Aadhaar 2345 6789 0124")
    assert [(e.type, e.value) for e in ents] == [
        ("PERSON", "Priya Sharma"),
        ("ADDRESS", "MG Road, Pune 411001"),
    ]


def test_low_score_dropped():
    r = rail_with(("PERSON", "Kiran", 0.4))
    assert r.detect("Kiran called") == []


def test_spaces_and_punctuation_trimmed():
    r = NerRail()
    r._pipe = FakePipe(lambda t: [{"entity_group": "PERSON", "score": 0.9, "start": 4, "end": 17}])
    ents = r.detect("Hi, Rahul Verma, ok")
    assert [(e.value, e.start, e.end) for e in ents] == [("Rahul Verma", 4, 15)]


def test_touching_spans_of_same_type_are_merged():
    def spans(t):
        a, b = t.find("Flat 7"), t.find("Indiranagar")
        return [
            {"entity_group": "ADDRESS", "score": 0.9, "start": a, "end": a + 6},
            {"entity_group": "ADDRESS", "score": 0.8, "start": b, "end": b + 11},
        ]

    r = NerRail()
    r._pipe = FakePipe(spans)
    ents = r.detect("at Flat 7, Indiranagar today")
    assert [(e.type, e.value, e.score) for e in ents] == [("ADDRESS", "Flat 7, Indiranagar", 0.8)]


def test_batch_returns_one_list_per_text():
    r = rail_with(("PERSON", "Amit Singh", 0.95))
    out = r.detect_batch(["Amit Singh here", "nobody here"])
    assert [[e.value for e in ents] for ents in out] == [["Amit Singh"], []]


def test_empty_text_skips_model():
    r = rail_with(("PERSON", "x", 0.9))
    assert r.detect("   ") == []
    assert r._pipe.calls == []


# --- gender tags -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "gender"),
    [
        ("Priya Sharma", "F"),
        ("rahul verma", "M"),
        ("प्रिया शर्मा", "F"),
        ("Xyz Abc", None),
        ("Kiran Rao", None),
    ],  # Kiran is not in either list (used for both genders)
)
def test_gender_of(name, gender):
    assert gender_of(name) == gender


def test_person_placeholders_carry_gender():
    rail = rail_with(
        ("PERSON", "Priya Sharma", 0.99),
        ("PERSON", "Rahul Verma", 0.99),
        ("PERSON", "Kiran Rao", 0.99),
    )
    g = Guard(rails=[PiiRail(), rail])
    m = g.mask("Priya Sharma, Rahul Verma aur Kiran Rao", "s")
    assert m.text == "<PERSON_F_1>, <PERSON_M_1> aur <PERSON_1>"
    reply = "<PERSON_F_1> ne complaint likhi, PERSON_M_1 ne sign kiya, <person_1> absent"
    assert g.restore(reply, "s").text == (
        "Priya Sharma ne complaint likhi, Rahul Verma ne sign kiya, Kiran Rao absent"
    )


def test_name_repeated_later_is_swept():
    rail = rail_with(("PERSON", "Pooja Gupta", 0.99))
    g = Guard(rails=[PiiRail(), rail])
    g.mask("Mera naam Pooja Gupta hai", "s")
    rail._pipe = FakePipe(lambda t: [])  # model misses it in the next message
    assert g.mask("pooja gupta ko call karo", "s").text == "<PERSON_F_1> ko call karo"


def test_names_and_ids_together():
    rail = rail_with(
        ("PERSON", "Vikram Iyer", 0.97), ("ADDRESS", "Lake View Towers, Bengaluru 560038", 0.85)
    )
    m = Guard(rails=[PiiRail(), rail]).mask(
        "I'm Vikram Iyer, PAN ABCPE1234F, Lake View Towers, Bengaluru 560038", "s"
    )
    assert m.text == "I'm <PERSON_M_1>, PAN <PAN_1>, <ADDRESS_1>"


# --- modes -----------------------------------------------------------------------------


def test_lite_mode_has_no_model():
    assert [r.name for r in default_rails(GuardConfig())] == ["pii", "output_leak"]


@pytest.mark.skipif(not NerRail.available(), reason="needs the `standard` extra")
def test_standard_mode_adds_names_rail_without_loading_it():
    rails = default_rails(GuardConfig(mode="standard", ner_min_score=0.7))
    assert [r.name for r in rails] == ["pii", "output_leak", "ner"]
    assert rails[2].min_score == 0.7
    assert rails[2]._pipe is None  # lazy: nothing downloaded or loaded yet


def test_ner_crash_fails_closed():
    class Boom:
        def __call__(self, *a, **k):
            raise RuntimeError("model failed")

    rail = NerRail()
    rail._pipe = Boom()
    assert Guard(rails=[PiiRail(), rail]).scan("Priya here").blocked


# --- address completion (rules only, no model) -----------------------------------------

from guard.detect.address import complete_addresses  # noqa: E402


def _addr(text, addresses=(), pins=(), stops=()):
    return [
        text[s:e] for s, e, _ in complete_addresses(text, list(addresses), list(pins), list(stops))
    ]


def _at(text, value, score=0.9):
    i = text.find(value)
    return (i, i + len(value), score)


def test_pin_anchor_grows_back_over_address_words():
    t = "Mera naam Priya hai aur main Lajpat Nagar, Delhi 110024 mein rehti hoon"
    assert _addr(t, pins=[_at(t, "24")]) == ["Lajpat Nagar, Delhi 110024"]  # partial PIN fixed


def test_address_stops_at_person_label_and_ids():
    t = "I'm Vikram Iyer, flat 7B Lake View Towers, Indiranagar, Bengaluru 560038"
    person = _at(t, "Vikram Iyer")[:2]
    assert _addr(t, pins=[_at(t, "560038")], stops=[person]) == [
        "flat 7B Lake View Towers, Indiranagar, Bengaluru 560038"
    ]
    t2 = "PAN ABCPE1234F, Lake View Towers, Bengaluru 560038"
    assert _addr(t2, pins=[_at(t2, "560038")]) == ["Lake View Towers, Bengaluru 560038"]
    t3 = "Phone: 9876543210, Address: Flat 12, MG Road, Pune 411001"
    assert _addr(t3, pins=[_at(t3, "411001")]) == ["Flat 12, MG Road, Pune 411001"]


def test_model_address_gets_following_pin():
    t = "Ship to Flat 10, Shanti Apartments, MG Road, Pune 411001 today"
    assert _addr(t, addresses=[_at(t, "Flat 10, Shanti Apartments, MG Road, Pune")]) == [
        "Flat 10, Shanti Apartments, MG Road, Pune 411001"
    ]


@pytest.mark.parametrize(
    "text", ["PIN code 411001 and OTP 482913", "Tracking ID 560038 pe check karo"]
)
def test_lone_pin_without_address_words_is_not_an_address(text):
    pin = next(w for w in text.split() if w.isdigit() and len(w) == 6)
    assert _addr(text, pins=[_at(text, pin)]) == []


def test_model_address_grows_forward_to_city_and_pin():
    t = "Ship it to Flat 10, Shanti Apartments, MG Road, Pune 411001. Contact Vikram Khan."
    assert _addr(t, addresses=[_at(t, "Flat 10, Shanti Apartments, MG Road")]) == [
        "Flat 10, Shanti Apartments, MG Road, Pune 411001"
    ]


def test_hinglish_words_are_not_names():
    rail = rail_with(("PERSON", "Isko", 0.9), ("PERSON", "Amit", 0.99))
    assert [e.value for e in rail.detect("Isko Amit ko bhej do")] == ["Amit"]
