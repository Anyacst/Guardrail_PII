import random

import pytest

from guard import Guard, GuardBlocked, RestoreResult
from guard.detect.validators import verhoeff_check_digit
from guard.masking.placeholder import normalize_value
from guard.masking.restore import restore_text
from guard.masking.vault import MemoryVault

BASE = "23456789012"
AADHAAR = BASE + verhoeff_check_digit(BASE)
AADHAAR_SP = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"
DEV = str.maketrans("0123456789", "०१२३४५६७८९")


# --- mask ----------------------------------------------------------------------------------


def test_mask_replaces_with_typed_placeholders():
    m = Guard().mask(f"Aadhaar {AADHAAR_SP}, PAN ABCPE1234F, UPI priya@okhdfc", "s")
    assert m.text == "Aadhaar <AADHAAR_1>, PAN <PAN_1>, UPI <UPI_1>"
    assert m.placeholders == ["<AADHAAR_1>", "<PAN_1>", "<UPI_1>"]
    assert m.receipt.to_dict()["entities"] == {"mask": {"AADHAAR": 1, "PAN": 1, "UPI": 1}}


def test_same_value_same_placeholder_different_values_counted():
    m = Guard().mask("phone 9876543210, phone 9123456780, again 9876543210", "s")
    assert m.text == "phone <PHONE_1>, phone <PHONE_2>, again <PHONE_1>"


def test_different_spellings_share_a_placeholder():
    g = Guard()
    m = g.mask("call +91 98765 43210 or 09876543210 or 9876543210", "s")
    assert m.text == "call <PHONE_1> or <PHONE_1> or <PHONE_1>"


def test_unlabelled_copy_of_known_value_is_swept():
    m = Guard().mask(f"Aadhaar {AADHAAR_SP} hai, dobara {AADHAAR}", "s")
    assert m.text == "Aadhaar <AADHAAR_1> hai, dobara <AADHAAR_1>"
    assert m.receipt.to_dict()["entities"] == {"mask": {"AADHAAR": 2}}


def test_value_from_earlier_message_is_swept_in_same_session_only():
    g = Guard()
    g.mask("A/c no 50100234567891", "u1")
    assert g.mask("wahi 50100234567891 wala", "u1").text == "wahi <BANK_ACCOUNT_1> wala"
    assert g.mask("wahi 50100234567891 wala", "u2").text == "wahi 50100234567891 wala"


def test_counters_continue_across_messages_and_are_per_session():
    g = Guard()
    g.mask("PAN ABCPE1234F", "a")
    assert g.mask("PAN XYZPK9876L", "a").text == "PAN <PAN_2>"
    assert g.mask("PAN XYZPK9876L", "b").text == "PAN <PAN_1>"


def test_block_raises_without_leaking_text():
    g = Guard({"actions": {"CARD": "block"}})
    with pytest.raises(GuardBlocked) as exc:
        g.mask("card 4111 1111 1111 1111", "s")
    assert "4111" not in str(exc.value)
    assert exc.value.receipt.block_reasons == ["CARD not allowed"]


def test_monitor_mode_leaves_text_unchanged():
    text = f"Aadhaar {AADHAAR_SP}"
    m = Guard({"monitor": True}).mask(text, "s")
    assert m.text == text
    assert m.receipt.to_dict()["entities"] == {"mask": {"AADHAAR": 1}}


def test_allow_list_and_allow_action_keep_values():
    g = Guard({"allow": ["support@bank.com"], "actions": {"IFSC": "allow"}})
    m = g.mask("mail support@bank.com or priya@gmail.com, IFSC HDFC0001234", "s")
    assert m.text == "mail support@bank.com or <EMAIL_1>, IFSC HDFC0001234"


def test_mask_event_has_counts_not_values():
    g = Guard()
    seen = []
    g.on("mask", seen.append)
    g.mask("PAN ABCPE1234F", "s")
    assert seen == [{"session": "s", "counts": {"PAN": 1}}]


def test_nothing_to_mask_returns_text():
    assert Guard().mask("Hello, how are you?", "s").text == "Hello, how are you?"


# --- restore -------------------------------------------------------------------------------


def test_restore_exact():
    g = Guard()
    g.mask("PAN ABCPE1234F", "s")
    r = g.restore("Your <PAN_1> is verified", "s")
    assert isinstance(r, RestoreResult)
    assert r.text == "Your ABCPE1234F is verified"
    assert (r.restored, r.misses) == (1, [])


@pytest.mark.parametrize(
    "variant",
    ["PAN_1", "<pan_1>", "[PAN_1]", "{PAN_1}", "(PAN_1)", "PAN-1", "Pan 1", "pan_1", "PAN1"],
)
def test_restore_tolerates_changed_placeholders(variant):
    g = Guard()
    g.mask("PAN ABCPE1234F", "s")
    assert g.restore(f"Your {variant} is verified", "s").text == "Your ABCPE1234F is verified"


def test_restore_possessive_and_multiword_labels():
    g = Guard()
    g.mask("A/c no 50100234567891", "s")
    r = g.restore("BANK_ACCOUNT_1's balance; Bank Account 1 is active", "s")
    assert r.text == "50100234567891's balance; 50100234567891 is active"


def test_restore_does_not_touch_longer_numbers_or_words():
    g = Guard()
    g.mask("PAN ABCPE1234F", "s")
    r = g.restore("PAN_12 and SPAN_1 and COVID_19", "s")
    assert r.text == "PAN_12 and SPAN_1 and COVID_19"
    assert r.misses == ["PAN_12"]


def test_restore_miss_event_for_unknown_and_expired():
    clock = [0.0]
    g = Guard(vault=MemoryVault(ttl_seconds=10, clock=lambda: clock[0]))
    seen = []
    g.on("restore_miss", seen.append)
    g.mask("PAN ABCPE1234F", "s")
    clock[0] = 60  # session expired
    r = g.restore("Your <PAN_1> is verified", "s")
    assert r.text == "Your <PAN_1> is verified"
    assert r.misses == ["<PAN_1>"]
    assert seen == [{"session": "s", "placeholders": ["<PAN_1>"]}]


def test_restore_other_session_cannot_read_values():
    g = Guard()
    g.mask("PAN ABCPE1234F", "a")
    assert g.restore("<PAN_1>", "b").text == "<PAN_1>"


def test_restore_text_with_empty_mapping():
    assert restore_text("hello <PAN_1>", {}).misses == ["<PAN_1>"]


# --- round trip ----------------------------------------------------------------------------

PARTS = [
    f"Aadhaar {AADHAAR_SP}",
    "PAN ABCPE1234F",
    "GSTIN 27AAPFU0939F1ZV",
    "UPI priya@okhdfc",
    "email priya.sharma@gmail.com",
    "phone 9876543210",
    "card 4111 1111 1111 1111",
    "A/c no 50100234567891",
    "IFSC HDFC0001234",
    "gaadi MH12AB1234",
    "DOB: 15/08/1995",
    "refund nahi aaya",
    "complaint likh do",
    "मेरा फ़ोन ९१२३४५६७८० है",
]


@pytest.mark.parametrize("seed", range(25))
def test_round_trip_restores_original_exactly(seed):
    rng = random.Random(seed)
    text = ", ".join(rng.sample(PARTS, k=rng.randint(1, len(PARTS))))
    g = Guard()
    masked = g.mask(text, "s")
    assert masked.text != text or not any(c.isdigit() for c in text)
    assert g.restore(masked.text, "s").text == text


def test_round_trip_devanagari():
    text = f"मेरा आधार {AADHAAR_SP.translate(DEV)} है"
    g = Guard()
    m = g.mask(text, "s")
    assert m.text == "मेरा आधार <AADHAAR_1> है"
    assert g.restore(m.text, "s").text == text


def test_mixed_spellings_restore_to_first_spelling():
    """Known limitation: one placeholder per value, so repeats come back in the first spelling."""
    g = Guard()
    m = g.mask("call 98765 43210 or 9876543210", "s")
    assert g.restore(m.text, "s").text == "call 98765 43210 or 98765 43210"


def test_normalize_value_rules():
    assert normalize_value("PHONE", "+91 98765 43210") == "9876543210"
    assert normalize_value("AADHAAR", "२३४५-६७८९-०१२४") == "234567890124"
    assert normalize_value("PAN", "abcpe 1234f") == "ABCPE1234F"
    assert normalize_value("EMAIL", " Priya@Gmail.com ") == "priya@gmail.com"
