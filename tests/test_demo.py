"""Phase 8: the Streamlit demo runs headless; the offline demo AI behaves like an LLM."""

import os
import shutil
from pathlib import Path

import pytest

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
