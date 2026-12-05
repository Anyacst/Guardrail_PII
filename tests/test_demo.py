"""Phase 8: the Streamlit demo runs headless; the offline demo AI behaves like an LLM."""

import os
import shutil
from pathlib import Path

import pytest
from test_file_mode import faces  # noqa: F401 - fixture: fake face model

from guard import Guard
from guard.demo.demo_ai import FAKE_AGENT_PHONE, DemoAI

APP = Path(__file__).parent.parent / "src" / "guard" / "demo" / "app.py"


def test_demo_ai_uses_placeholders_and_can_leak():
    msgs = [{"role": "user", "content": "Mera naam <PERSON_F_1> hai, PAN <PAN_1>, UPI <UPI_1>"}]
    reply = DemoAI()(msgs, "")
    assert "<PERSON_F_1>" in reply and "PAN_1" in reply and "<PAN_1>" not in reply
    assert FAKE_AGENT_PHONE not in reply
    assert FAKE_AGENT_PHONE in DemoAI(simulate_leak=True)(msgs, "")


def test_demo_ai_end_to_end_through_guard():
    g = Guard()
    r = g.chat(
        [{"role": "user", "content": "PAN ABCPE1234F, UPI priya@okhdfc"}],
        DemoAI(simulate_leak=True),
    )
    assert "ABCPE1234F" in r.text and "priya@okhdfc" in r.text
    assert "[PHONE removed]" in r.text and FAKE_AGENT_PHONE not in r.text


@pytest.fixture
def app():
    from streamlit.testing.v1 import AppTest

    os.environ["GUARD_DEMO_MODE"] = "lite"
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    yield at
    os.environ.pop("GUARD_DEMO_MODE", None)


def _page_text(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.code])


def test_demo_chat_flow(app):
    assert not app.exception
    app.sidebar.checkbox[0].check().run()  # demo AI leaks a phone number
    app.button(key="send").click().run()
    assert not app.exception
    page = _page_text(app)
    assert "&lt;AADHAAR_1&gt;" in page  # AI received placeholders (HTML-escaped in panels)
    assert "ABCPE1234F" in page  # restored in "You see"
    assert "[PHONE removed]" in page
    assert "Privacy receipt" in page and "removed 1 phone number" in page


def test_demo_blocked_message(app):
    app.sidebar.selectbox[1].select("block").run()
    app.text_area(key="chat_text").input("Call 9876543210").run()
    app.sidebar.checkbox[0].check().run()
    app.button(key="send").click().run()
    assert any("Blocked" in e.value for e in app.error)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
def test_demo_document_flow(app, tmp_path):
    # AppTest has no file-upload simulation; check the document path the tab uses instead.
    g = Guard({"tessdata_dir": "models/tessdata"} if Path("models/tessdata").exists() else {})
    prepared = g.prepare_document(b"PAN ABCPE1234F, UPI priya@okhdfc", "s", name="note.txt")
    ans = g.chat_with_document(prepared, "Summarise", DemoAI(), session="s")
    assert "ABCPE1234F" in ans.text and "Summary of the document" in ans.text


# --- phase 19: send mode toggle and Gemini --------------------------------------------------


def test_demo_lists_gemini_with_its_default_model(app):
    from guard.llm.gemini_adapter import DEFAULT_MODEL

    provider = app.sidebar.selectbox[0]
    assert provider.value.startswith("Demo AI")  # offline AI stays the default
    assert any(o.startswith("Gemini") for o in provider.options)
    provider.select(next(o for o in provider.options if o.startswith("Gemini"))).run()
    assert not app.exception
    assert app.sidebar.text_input[0].value == DEFAULT_MODEL


def test_demo_send_mode_toggle_defaults_to_masked_text(app):
    toggle = app.radio(key="send_mode")
    assert toggle.value == "Masked text"
    toggle.set_value("Sanitised file").run()
    assert not app.exception
    assert any("Only the sanitised copy is sent" in c.value for c in app.caption)


def test_demo_file_mode_refuses_other_file_types(app):
    app.radio(key="send_mode").set_value("Sanitised file").run()
    app.file_uploader(key="doc_file").upload("note.txt", b"PAN ABCPE1234F", "text/plain").run()
    assert not app.exception
    assert any("PDF, PNG or JPEG" in e.value for e in app.error)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
@pytest.mark.usefixtures("faces")
def test_demo_file_mode_shows_the_sanitised_copy_and_answers_offline(app):
    from test_file_mode import PAN, receipt_png

    original = receipt_png()
    app.radio(key="send_mode").set_value("Sanitised file").run()
    app.file_uploader(key="doc_file").upload("receipt.png", original, "image/png").run()
    assert not app.exception and not app.error
    assert app.get("image"), "the sanitised image is shown before sending"
    page = _page_text(app)
    assert "sanitised copy was sent" in page and PAN not in page

    app.button(key="ask_file").click().run()
    assert not app.exception and not app.error
    page = _page_text(app)
    assert "&lt;PAN_1&gt;" in page  # the demo AI saw the placeholder in the sanitised copy
    assert f"Placeholders I can see in it: {PAN}" in page  # restored for the user
    assert "PNG image" in page


# --- phase 22: attacker check ----------------------------------------------------------------


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
@pytest.mark.usefixtures("faces")
def test_demo_attacker_check_offline_finds_nothing(app):
    from test_file_mode import receipt_png

    app.radio(key="send_mode").set_value("Sanitised file").run()
    app.file_uploader(key="doc_file").upload("receipt.png", receipt_png(), "image/png").run()
    app.button(key="audit_file").click().run()
    assert not app.exception and not app.error
    assert any("Your personal data is hidden" in s.value for s in app.success)
    assert "PASSED" in _page_text(app)


def test_demo_attacker_check_in_text_mode(app):
    app.file_uploader(key="doc_file").upload(
        "note.txt", b"PAN ABCPE1234F, mobile 9876543210", "text/plain"
    ).run()
    app.button(key="audit_text").click().run()
    assert not app.exception and not app.error
    assert any("found 0 of 2 real values" in s.value for s in app.success)


# --- v2 file check tab -----------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
@pytest.mark.usefixtures("faces")
def test_file_check_tab_shows_copy_vault_and_offline_attack(app):
    from test_file_mode import PAN, receipt_png

    app.file_uploader(key="check_file").upload("receipt.png", receipt_png(), "image/png").run()
    assert not app.exception and not app.error
    assert len(app.get("image")) >= 2  # original and sanitised copy
    vault = app.dataframe[0].value
    assert PAN in set(vault["Real value"]) and "<PAN_1>" in set(vault["Placeholder"])
    app.radio(key="check_attacker").set_value("Demo AI (offline, no key)").run()
    app.button(key="check_attack").click().run()
    assert not app.exception and not app.error
    assert any("personal data is hidden from it" in s.value for s in app.success)


def test_file_check_tab_gemini_needs_consent(app):
    app.file_uploader(key="check_file").upload(
        "note.txt", b"PAN ABCPE1234F, mobile 9876543210", "text/plain"
    ).run()
    assert not app.exception and not app.error
    assert app.button(key="check_attack").disabled  # Gemini chosen, box not ticked
    app.radio(key="check_attacker").set_value("Demo AI (offline, no key)").run()
    app.button(key="check_attack").click().run()
    assert any("found 0 of 2 real values" in s.value for s in app.success)
