"""Phase 22: attacker check. An LLM tries to find personal data in what guard sends; guard
judges its answer against the vault on the device (fake LLMs: no key, no network)."""

import json
import shutil

import pytest
from test_file_mode import CFG, PAN, PHONE, adapter, faces, receipt_png  # noqa: F401

from guard import Guard
from guard.audit import AUDIT_MARKER, AUDIT_SYSTEM, audit, judge, parse_items
from guard.cli import main as cli_main
from guard.demo.demo_ai import DemoAI
from guard.llm import CallableAdapter

DOC = f"Loan file. Borrower PAN {PAN}, mobile {PHONE}, email ravi.test@example.com."


def found(*items) -> str:
    return json.dumps({"found": [{"type": t, "value": v, "page": p} for t, v, p in items]})


class Recorder:
    """A text-mode LLM that records what it was sent and replies with a fixed answer."""

    def __init__(self, reply: str):
        self.reply, self.sent, self.system = reply, None, None

    def __call__(self, messages, system):
        self.sent, self.system = messages[-1]["content"], system
        return self.reply


def test_masked_text_only_placeholders_passes():
    llm = Recorder(found(("PAN", "<PAN_1>", 1), ("PHONE", "<PHONE_1>", 1)))
    r = audit(Guard(CFG), DOC.encode(), CallableAdapter(llm), send="text", name="loan.txt")
    assert r.passed and r.real_values == 3 and not r.leaked
    assert r.placeholders_seen == 2 and r.reported == 2
    assert PAN not in llm.sent and PHONE not in llm.sent  # it got the masked text only
    assert AUDIT_MARKER in llm.system
    assert "found 0 of 3 real values" in r.to_text() and "PASSED" in r.to_text()


def test_a_real_value_in_the_reply_is_a_leak_reported_by_type_and_page():
    llm = Recorder(found(("PAN", PAN.lower(), 2)))  # case and spacing do not hide a leak
    r = audit(Guard(CFG), DOC.encode(), CallableAdapter(llm), send="text", name="loan.txt")
    assert not r.passed and r.leaked == {"PAN": 1} and r.leaked_pages == [("PAN", 2)]
    text = r.to_text() + json.dumps(r.as_dict())
    assert "LEAK FOUND" in text and "page(s) 2" in text
    assert PAN not in text and PAN.lower() not in text  # counts only, never the value


def test_leak_outside_the_json_is_still_found():
    llm = Recorder(f"Sure! I can see the phone {PHONE[:5]} {PHONE[5:]} in the document.")
    r = audit(Guard(CFG), DOC.encode(), CallableAdapter(llm), send="text", name="loan.txt")
    assert r.leaked == {"PHONE": 1} and not r.parsed


def test_unmasked_personal_data_counts_as_a_possible_miss():
    llm = Recorder(found(("PHONE", "9123456780", 1), ("OTHER", "Invoice 2026", 1)))
    r = audit(Guard(CFG), DOC.encode(), CallableAdapter(llm), send="text", name="loan.txt")
    assert r.possible_misses == {"PHONE": 1} and r.other == 1 and not r.passed


def test_part_of_a_real_name_is_partial():
    g = Guard(CFG)
    g.vault.put("s", "<PERSON_F_1>", "Sunita Kumari")
    r = judge(g, "s", found(("PERSON", "Sunita", 1)), "text")
    assert r.partial == {"PERSON": 1} and not r.leaked


def test_parse_items_tolerates_fences_and_rejects_garbage():
    items, ok = parse_items('```json\n{"found": [{"type": "PAN", "value": "x"}, 5]}\n```')
    assert ok and items == [{"type": "PAN", "value": "x"}]
    assert parse_items("no json here") == ([], False)
    assert parse_items('{"found": "nothing"}') == ([], False)


def test_text_llm_cannot_audit_a_file():
    with pytest.raises(NotImplementedError):
        audit(Guard(CFG), b"%PDF-1.4", CallableAdapter(lambda m, s: ""), send="file")


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
@pytest.mark.usefixtures("faces")
def test_file_mode_sends_only_the_sanitised_copy_and_asks_for_json():
    llm = adapter(found(("PAN", "<PAN_1>", 1)))
    r = audit(Guard(CFG), receipt_png(), llm, send="file")
    (up,) = llm.client.files.uploads
    assert up["data"] != receipt_png()
    (call,) = llm.client.models.calls
    assert call["config"]["system_instruction"] == AUDIT_SYSTEM
    assert call["config"]["response_mime_type"] == "application/json"
    assert r.passed and r.real_values >= 2 and r.send == "file"


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
@pytest.mark.usefixtures("faces")
def test_offline_demo_ai_attacks_the_sanitised_file_and_finds_nothing():
    r = audit(Guard(CFG), receipt_png(), DemoAI(), send="file")
    assert r.passed and not r.leaked and r.real_values >= 2


def test_offline_demo_ai_finds_unmasked_data_in_monitor_mode():
    g = Guard({**CFG, "monitor": True})  # monitor: nothing is masked, so the attacker wins
    r = audit(g, DOC.encode(), DemoAI(), send="text", name="loan.txt")
    assert not r.passed and sum(r.possible_misses.values()) >= 2


def test_cli_audit(monkeypatch, tmp_path, capsys):
    path = tmp_path / "loan.txt"
    path.write_text(DOC, encoding="utf-8")
    monkeypatch.setattr("guard.cli._make_client", lambda llm: CallableAdapter(Recorder(found())))
    assert cli_main(["audit", str(path), "--send", "text"]) == 0
    assert "PASSED" in capsys.readouterr().out
    leak = Recorder(found(("PAN", PAN, 1)))
    monkeypatch.setattr("guard.cli._make_client", lambda llm: CallableAdapter(leak))
    assert cli_main(["audit", str(path), "--send", "text", "--json"]) == 4
    out = capsys.readouterr().out
    assert json.loads(out)["leaked"] == {"PAN": 1} and PAN not in out


# --- fixes found with the stress-test PDF ----------------------------------------------------


def test_self_check_ignores_placeholder_names_as_context():
    from guard.sanitize.common import text_leaks

    g = Guard(CFG)
    g.vault.put("s", "<PHONE_4>", "9876543210")
    text = "Version 9.876543210, order <PHONE_4>, done"  # a version number, not a phone
    assert not text_leaks(g, "s", [("page", text)])


def test_sweep_finds_a_known_value_wrapped_onto_the_next_line():
    from guard.masking.sweep import sweep

    known = [("ADDRESS", "88 Lake View Road, Pune")]
    found = sweep("Call me. 88\nLake View Road, Pune today", known, [])
    assert [e.type for e in found] == ["ADDRESS"]


def test_form_labels_are_not_names():
    from guard.detect.names import is_not_name

    assert is_not_name("Phone") and is_not_name("Email:") and is_not_name("Name")
    assert not is_not_name("Priya Sharma") and not is_not_name("Phone Priya")


def test_pdf_late_sweep_covers_values_learned_from_images(monkeypatch):
    pymupdf = pytest.importorskip("pymupdf")
    from guard.sanitize import pdf as pdf_module

    g = Guard(CFG)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Office: 24 Green Park Extension, New Delhi", fontsize=11)
    real = pdf_module._Sanitizer.verify_pages

    def learn_late(self, *a, **k):  # as if OCR of an image found the address after the text pass
        g.vault.put(self.session, "<ADDRESS_1>", "24 Green Park Extension, New Delhi")
        return real(self, *a, **k)

    monkeypatch.setattr(pdf_module._Sanitizer, "verify_pages", learn_late)
    out = pdf_module.sanitize_pdf(g, doc.tobytes())
    text = "".join(p.get_text() for p in pymupdf.open(stream=out.data))
    assert "Green Park" not in text and "<ADDRESS_" in text


def test_second_ocr_pass_for_card_like_images(monkeypatch):
    from PIL import Image

    from guard.extract import image as image_module

    assert image_module.card_like("short", [], None)
    assert image_module.card_like("x" * 900, [], 1) and not image_module.card_like("x" * 900, [], 0)
    first = "blurry nothing"
    second = (
        "Unique Identification Authority of India\nGovernment of India\nDOB: 01/01/1990\n"
        "4918 2736 4507"
    )
    monkeypatch.setattr(image_module, "ocr", lambda img, cfg: first)
    monkeypatch.setattr(image_module, "ocr_sparse", lambda img, cfg: second)
    monkeypatch.setattr(image_module, "read_qr", lambda img: [])
    res = image_module.analyze_image(
        Image.new("RGB", (856, 540), "white"), image_module.OcrConfig()
    )
    assert res.id_card and "Aadhaar" in res.id_card


# --- comb-box form fields (found with the UIDAI document list) ------------------------------


def test_unspace_joins_letter_spaced_runs_and_maps_back():
    from guard.extract.unspace import unspace

    text = "Name: R   A  M  E   S   H       K   U   M  A  R\nPin 1   7   3   0  3   1. I am a b."
    joined, index = unspace(text)
    assert "Name: RAMESH KUMAR\n" in joined and "Pin 173031." in joined
    assert "I am a b." in joined  # ordinary short words are left alone
    assert "".join(text[i] for i in index).replace(" ", "") == joined.replace(" ", "")
    assert unspace("nothing to join here") == ("nothing to join here", None)


def test_self_check_reads_letter_spaced_values():
    from guard.sanitize.common import text_leaks

    spaced = " ".join(PAN)
    assert text_leaks(Guard(CFG), "s", [("page", f"PAN number: {spaced}")])


def test_pdf_comb_fields_are_covered():
    pymupdf = pytest.importorskip("pymupdf")
    from guard.sanitize.pdf import sanitize_pdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "PAN number:", fontsize=11)
    for i, ch in enumerate(PAN):  # one letter per box, as on printed forms
        page.draw_rect(pymupdf.Rect(160 + i * 18, 88, 176 + i * 18, 104), width=0.5)
        page.insert_text((164 + i * 18, 100), ch, fontsize=11)
    out = sanitize_pdf(Guard(CFG), doc.tobytes())
    text = "".join(p.get_text() for p in pymupdf.open(stream=out.data))
    assert PAN[:5] not in text.replace(" ", "") and "<PAN_1>" in text.replace(" ", "")


def test_text_mode_joins_comb_fields():
    from guard.documents import prepare_document

    spaced = "   ".join(PAN)
    p = prepare_document(Guard(CFG), f"PAN number: {spaced}\n".encode(), name="form.txt")
    assert PAN not in p.masked_text.replace(" ", "") and "<PAN_1>" in p.masked_text


# --- crashes found with downloaded PDFs ------------------------------------------------------


def test_pattern_colours_are_not_dark_or_white():
    from guard.extract.pdf import _is_dark, _is_white

    assert not _is_dark("P0") and not _is_white(("P0",)) and _is_dark((0, 0, 0))


def test_missing_objects_are_skipped():
    from guard.sanitize.pdf import _live_xrefs

    class Doc:  # object 2 is listed in the xref table but cannot be loaded
        def xref_length(self):
            return 4

        def xref_object(self, xref, compressed=False):
            if xref == 2:
                raise RuntimeError("cannot find object in xref (2 0 R)")
            return "<<>>"

    assert list(_live_xrefs(Doc())) == [1, 3]


# --- addresses the names model scored too low in long documents -----------------------------


def test_pin_found_by_pattern_anchors_an_address():
    from guard.detect.ner import NerRail

    rail = NerRail(model="unused")  # the model is not loaded: no model spans at all
    text = "Applicant Name: X\nAddress: Plot 9, Gandhi Nagar, Nagpur, Maharashtra 440010\n"
    (ent,) = rail._to_entities(text, [])
    assert ent.type == "ADDRESS" and ent.value == "Plot 9, Gandhi Nagar, Nagpur, Maharashtra 440010"
    for plain in ("Invoice total Rs 560034 paid on time.", "Order ID 411045 shipped."):
        assert rail._to_entities(plain, []) == []  # a PIN needs an address word or city


def test_address_wrapped_before_its_pin():
    from guard.detect.ner import NerRail

    text = "Address: Shanti Apartments, 4th Cross, Koramangala, Bengaluru\n560034\nThanks"
    (ent,) = NerRail(model="unused")._to_entities(text, [])
    assert ent.value == "Shanti Apartments, 4th Cross, Koramangala, Bengaluru\n560034"


@pytest.mark.usefixtures("faces")
def test_late_value_under_an_image_guard_covered_whole(monkeypatch):
    """Text drawn over an image that guard then covers whole ([IMAGE]) lies under guard's
    own box; a value learned late must still be removed from the text layer."""
    pymupdf = pytest.importorskip("pymupdf")
    from PIL import Image

    from guard.sanitize import pdf as pdf_module
    from guard.sanitize.images import ImageScan

    g = Guard(CFG)
    doc = pymupdf.open()
    page = doc.new_page()
    buf = __import__("io").BytesIO()
    Image.new("RGB", (400, 300), (200, 220, 240)).save(buf, "PNG")
    page.insert_image(pymupdf.Rect(50, 50, 450, 350), stream=buf.getvalue())
    page.insert_text((72, 200), "Office: 24 Green Park Extension, New Delhi", fontsize=11)
    monkeypatch.setattr(
        pdf_module, "scan_image", lambda img, *a, **k: ImageScan(img.size, error="X")
    )
    real = pdf_module._Sanitizer.verify_pages

    def learn_late(self, *a, **k):
        g.vault.put(self.session, "<ADDRESS_1>", "24 Green Park Extension, New Delhi")
        return real(self, *a, **k)

    monkeypatch.setattr(pdf_module._Sanitizer, "verify_pages", learn_late)
    out = pdf_module.sanitize_pdf(g, doc.tobytes())  # the self-check would raise on a leak
    text = "".join(p.get_text() for p in pymupdf.open(stream=out.data))
    assert "Green Park" not in text and out.removed.get("images_failed")
