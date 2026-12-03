"""Phase 7: output leak check on LLM replies and the readable privacy receipt."""

import pytest

from guard import Guard, GuardBlocked, Rail, RailResult
from guard.core.rail import Action
from guard.core.receipt import Receipt

PAN = "ABCPE1234F"


def masked_guard(cfg=None):
    g = Guard(cfg or {})
    g.mask(f"PAN {PAN}", "s")  # vault now holds <PAN_1>
    return g


def test_real_id_written_by_llm_is_removed_and_placeholders_restored():
    g = masked_guard()
    r = g.check_reply("Your <PAN_1> is fine. Call 9811122233 or mail agent@bank.in", "s")
    assert r.text == f"Your {PAN} is fine. Call [PHONE removed] or mail [EMAIL removed]"
    assert r.removed == {"PHONE": 1, "EMAIL": 1}
    assert r.output["new_pii_in_reply"] == {"EMAIL": 1, "PHONE": 1}
    assert r.output["restored"] == 1


def test_clean_reply_unchanged():
    g = masked_guard()
    r = g.check_reply("Your <PAN_1> is verified.", "s")
    assert r.text == f"Your {PAN} is verified." and r.removed == {}
    assert r.output["new_pii_in_reply"] == {}


def test_names_in_reply_are_not_leaks():
    r = masked_guard().check_reply("As Mahatma Gandhi said, keep <PAN_1> safe.", "s")
    assert r.removed == {} and "Mahatma Gandhi" in r.text


def test_block_policy_raises():
    g = masked_guard({"output_leak": "block"})
    with pytest.raises(GuardBlocked) as exc:
        g.check_reply("Call 9811122233", "s")
    assert "PHONE in reply" in str(exc.value) and "9811122233" not in str(exc.value)


def test_allow_policy_and_allow_list():
    assert masked_guard({"output_leak": "allow"}).check_reply("Call 9811122233", "s").text == (
        "Call 9811122233"
    )
    g = masked_guard({"allow": ["1800 425 3800", "support@bank.in"]})
    assert g.check_reply("Mail support@bank.in", "s").text == "Mail support@bank.in"


def test_monitor_mode_reports_only():
    g = masked_guard({"monitor": True})
    r = g.check_reply("Call 9811122233", "s")
    assert r.text == "Call 9811122233" and r.output["action"] == "report only"
    assert r.output["new_pii_in_reply"] == {"PHONE": 1}


def test_leak_event():
    g = masked_guard()
    seen = []
    g.on("leak", seen.append)
    g.check_reply("Call 9811122233", "s")
    assert seen == [{"session": "s", "counts": {"PHONE": 1}}]


def test_output_rail_crash_blocks():
    class Boom(Rail):
        name, side = "boom_out", "output"

        def check(self, text, ctx):
            raise RuntimeError("bug")

    g = masked_guard()
    g.register(Boom())
    with pytest.raises(GuardBlocked):
        g.check_reply("hello", "s")


def test_chat_receipt_has_output_section():
    llm = lambda messages, system: "Done for <PAN_1>; agent phone 9811122233"  # noqa: E731
    r = Guard().chat([{"role": "user", "content": f"PAN {PAN}"}], llm)
    assert r.text == f"Done for {PAN}; agent phone [PHONE removed]"
    assert r.receipt.to_dict()["output"]["new_pii_in_reply"] == {"PHONE": 1}


def test_wrap_and_decorator_check_replies():
    g = Guard()

    @g.guarded(session="d")
    def ask(prompt):
        return "ok <PAN_1>, call 9811122233"

    assert ask(f"PAN {PAN}") == f"ok {PAN}, call [PHONE removed]"


# --- readable receipt ------------------------------------------------------------------


def test_to_text_full_flow_has_no_values():
    llm = lambda messages, system: "Done for <PAN_1>; call 9811122233; see <PAN_7>"  # noqa: E731
    r = Guard().chat([{"role": "user", "content": f"PAN {PAN}, UPI priya@okhdfc"}], llm)
    text = r.receipt.to_text()
    assert "Hidden before sending to the AI: 2 (1 PAN, 1 UPI ID)" in text
    assert "AI reply: removed 1 phone number the AI wrote on its own." in text
    assert "Restored in the answer: 1 placeholder(s); 1 could not be restored" in text
    for secret in (PAN, "priya@okhdfc", "9811122233"):
        assert secret not in text


def test_to_text_blocked_monitor_errors_and_document():
    rc = Receipt(action=Action.BLOCK, block_reasons=["CARD not allowed"], errors=["x:E"])
    assert "Blocked: CARD not allowed" in rc.to_text()
    assert "Checks that failed" in rc.to_text()
    assert "Monitor mode" in Receipt(monitor=True).to_text()
    rc = Receipt(
        document={
            "pages": 3,
            "ocr": 1,
            "covered_text": 1,
            "blocked_image": 1,
            "hidden_pii": {"AADHAAR": 2},
        }
    )
    t = rc.to_text()
    assert "File: 3 page(s); 1 read by OCR" in t
    assert "1 text under black boxes" in t and "1 ID card images (blocked)" in t
    assert "Personal data inside those parts: 2 Aadhaar" in t


def test_rail_result_found_output():
    from guard.core.rail import Context
    from guard.detect.leak_rail import OutputLeakRail

    res = OutputLeakRail().check("PAN ABCPE1234F", Context(side="output"))
    assert isinstance(res, RailResult) and [e.type for e in res.entities] == ["PAN"]


def test_cli_scan_text_receipt(tmp_path, capsys):
    from guard.cli import main

    f = tmp_path / "n.txt"
    f.write_text(f"PAN {PAN}", encoding="utf-8")
    assert main(["scan", "--text", str(f)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Privacy receipt") and PAN not in out
