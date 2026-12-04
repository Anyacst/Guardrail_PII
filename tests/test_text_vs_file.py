"""Phase 20: text vs file eval runner (fake Gemini client: no key, no network)."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from guard import Guard

EVAL = Path(__file__).parent.parent / "eval"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EVAL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tvf = _load("run_text_vs_file")
PAN = "ABCPE1234F"
MODEL = "gemini-test"


class ApiError(Exception):
    """Looks like google.genai.errors.APIError: code, status, details."""

    def __init__(self, code, status, details=""):
        self.code, self.status, self.details = code, status, details
        super().__init__(f"{code} {status}")


DAILY = ApiError(429, "RESOURCE_EXHAUSTED",
                 "{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', "
                 "'retryDelay': '20s'}")  # fmt: skip
PER_MINUTE = ApiError(429, "RESOURCE_EXHAUSTED",
                      "{'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier', "
                      "'retryDelay': '5s'}")  # fmt: skip
BUSY = ApiError(503, "UNAVAILABLE")


@pytest.fixture
def setup(tmp_path):
    """A tiny text document: text mode works; file mode is blocked (not a PDF or image), so
    nothing is sanitised or sent for it."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "note.txt").write_text(
        f"Customer: Priya Sharma\nPAN: {PAN}\nGrand total: 2,074.80\n", encoding="utf-8"
    )
    spec = {"documents": [{"id": "note", "file": "note.txt", "kind": "text", "questions": [
        {"id": "q1", "question": "What is the PAN?", "needs": "PII restore",
         "score": {"type": "exact", "value": PAN}},
        {"id": "q2", "question": "What is the grand total?", "needs": "total",
         "score": {"type": "number", "value": 2074.8, "tol": 0.01}},
    ]}]}  # fmt: skip
    return Guard({"mode": "lite"}), spec, data, tmp_path / "results" / "tvf_fake.jsonl"


def _run(setup, client, sleeps=None, **kw):
    guard, spec, data, results = setup
    sleeps = [] if sleeps is None else sleeps
    return tvf.run(guard, client, spec, results, model=MODEL, guard_mode="lite", data=data,
                   sleep=sleeps.append, log=lambda *_: None, **kw)  # fmt: skip


def _lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


# --- scoring ----------------------------------------------------------------------------------


def test_number_rule_reads_indian_commas_and_tolerance():
    rule = {"type": "number", "value": 340000, "tol": 0}
    assert tvf.score("The sanctioned amount is Rs 3,40,000.", rule)
    assert not tvf.score("Rs 3,50,000", rule)
    assert tvf.score("about 65", {"type": "number", "value": 67, "tol": 5})
    assert not tvf.score("about 60", {"type": "number", "value": 67, "tol": 5})
    assert tvf.score("9.25%", {"type": "number", "value": 9.25, "tol": 0.001})
    assert not tvf.score("no number", rule)


def test_string_rules_match_whole_words():
    assert tvf.score("Due on 10-05-2026.", {"type": "exact", "value": "10-05-2026"})
    assert not tvf.score("110-05-2026", {"type": "exact", "value": "10-05-2026"})
    assert tvf.score("meera nair", {"type": "exact", "value": "Meera Nair"})
    assert tvf.score("April", {"type": "any_of", "values": ["Apr", "April"]})
    assert not tvf.score("Aprils", {"type": "any_of", "values": ["Apr", "April"]})
    ticks = {"type": "all_of", "values": ["Debit card", "Passbook"], "none_of": ["Cheque book"]}
    assert tvf.score("Debit card, Passbook", ticks)
    assert not tvf.score("Debit card, Passbook, Cheque book", ticks)
    assert not tvf.score("Debit card", ticks)
    no = {"type": "all_of", "values": ["No"], "none_of": ["Yes"]}
    assert tvf.score("No, a nominee is not required.", no)
    assert not tvf.score("Nominee: required", no)  # "No" inside "Nominee" does not count
    with pytest.raises(ValueError):
        tvf.score("x", {"type": "fuzzy"})


def test_provider_errors_are_classified():
    assert tvf.classify(DAILY) == ("quota", None)
    assert tvf.classify(PER_MINUTE) == ("rate", 6.0)
    long_wait = ApiError(429, "RESOURCE_EXHAUSTED", "{'retryDelay': '3600s'}")
    assert tvf.classify(long_wait) == ("quota", None)
    assert tvf.classify(ApiError(429, "RESOURCE_EXHAUSTED")) == ("quota", None)
    assert tvf.classify(BUSY) == ("retry", None)
    assert tvf.classify(ValueError("x")) == (None, None)


def test_real_sdk_quota_error_is_recognised():
    errors = pytest.importorskip("google.genai.errors")
    body = {
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "quota",
            "details": [{"violations": [{"quotaId": "GenerateRequestsPerDay"}]}],
        }
    }
    assert tvf.classify(errors.ClientError(429, body)) == ("quota", None)
    busy = {"error": {"code": 503, "status": "UNAVAILABLE", "message": "overloaded"}}
    assert tvf.classify(errors.ServerError(503, busy)) == ("retry", None)


# --- runner -----------------------------------------------------------------------------------


def test_fake_run_scores_restored_answers_and_blocks_file_mode(setup):
    client = tvf.FakeGemini()
    summary = _run(setup, client)
    rows = {(r["question"], r["send"]): r for r in _lines(setup[3])}
    q1 = rows[("q1", "text")]
    assert q1["status"] == "ok" and q1["correct"] and PAN in q1["answer"]  # restored locally
    assert q1["restored"] == 1 and q1["prompt_tokens"] > 0 and q1["fake"] is True
    # A .txt cannot be sanitised: file mode is blocked before anything is sent.
    assert rows[("q1", "file")]["status"] == "blocked" and client.calls == 2
    assert summary == {"asked": 2, "stopped": False, "pending": 2}  # blocked = retried later


def test_rerun_skips_answered_items(setup):
    _run(setup, tvf.FakeGemini())
    again = tvf.FakeGemini()
    summary = _run(setup, again)
    assert again.calls == 0 and summary["asked"] == 0
    assert sum(r["status"] == "ok" for r in _lines(setup[3])) == 2  # no duplicate answers


def test_limit_asks_only_n_items(setup):
    client = tvf.FakeGemini()
    _run(setup, client, limit=1)
    assert client.calls == 1 and len(_lines(setup[3])) == 1


def test_quota_stops_cleanly_and_resumes(setup):
    client = tvf.FakeGemini(errors=[None, DAILY])
    summary = _run(setup, client)
    assert summary["stopped"] and summary["pending"] == 3
    assert [r["question"] for r in _lines(setup[3])] == ["q1"]  # nothing recorded for q2
    later = tvf.FakeGemini()
    _run(setup, later, limit=1)
    assert later.calls == 1 and _lines(setup[3])[-1]["question"] == "q2"


def test_busy_server_is_retried_then_recorded_as_failed(setup):
    sleeps = []
    client = tvf.FakeGemini(errors=[BUSY, BUSY, BUSY, None])
    _run(setup, client, sleeps, limit=2)
    first, second = _lines(setup[3])
    assert first["status"] == "failed" and first["error"] == "ApiError 503" and first["tries"] == 3
    assert second["status"] == "ok"  # the run went on
    assert sleeps == list(tvf.BACKOFF)
    retry = tvf.FakeGemini()
    _run(setup, retry, limit=1)  # failed items are asked again on the next run
    assert retry.calls == 1 and _lines(setup[3])[-1]["status"] == "ok"


def test_per_minute_limit_is_waited_out(setup):
    sleeps = []
    _run(setup, tvf.FakeGemini(errors=[PER_MINUTE]), sleeps, limit=1)
    assert sleeps == [6.0] and _lines(setup[3])[0]["tries"] == 2


def test_fake_and_real_results_never_mix(setup, tmp_path):
    guard, spec, data, fake_path = setup
    real_path = tmp_path / "results" / "tvf.jsonl"
    with pytest.raises(ValueError, match="fake"):
        tvf.run(guard, tvf.FakeGemini(), spec, real_path, model=MODEL, guard_mode="lite",
                data=data, log=lambda *_: None)  # fmt: skip

    class RealLooking:  # no `fake` attribute, like google.genai.Client
        pass

    with pytest.raises(ValueError, match="fake"):
        tvf.run(guard, RealLooking(), spec, fake_path, model=MODEL, guard_mode="lite",
                data=data, log=lambda *_: None)  # fmt: skip
    real_path.parent.mkdir(parents=True, exist_ok=True)
    real_path.write_text(json.dumps({"document": "note", "question": "q1", "send": "text",
                                     "model": MODEL, "guard_mode": "lite", "fake": True,
                                     "status": "ok"}) + "\n")  # fmt: skip
    with pytest.raises(ValueError, match="never mix"):
        tvf.load_results(real_path, fake=False)
    assert tvf.REAL_JSONL.name == "text_vs_file.jsonl" != tvf.FAKE_JSONL.name


def test_report_counts_per_mode_and_pending(setup, tmp_path):
    guard, spec, data, results = setup
    _run(setup, tvf.FakeGemini(), limit=1)
    md = tmp_path / "report.md"
    text = tvf.report(spec, tvf.load_results(results, True), MODEL, "lite", True, md)
    assert "FAKE" in text and "| text | 1 / 1 |" in text
    assert "Pending: 3 of 4 requests" in text and md.read_text() == text
    assert PAN not in text  # counts only


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
def test_generated_documents_run_in_both_modes(tmp_path):
    """One generated PDF through both modes, sanitising included."""
    pytest.importorskip("pymupdf")
    make = _load("make_text_vs_file")
    spec = make.build(tmp_path / "data", only=["invoice"])
    assert len(spec["documents"]) == 1 and len(spec["documents"][0]["questions"]) == 3
    spec["documents"][0]["questions"] = spec["documents"][0]["questions"][:1]
    results = tmp_path / "out_fake.jsonl"
    client = tvf.FakeGemini()
    summary = tvf.run(Guard({"mode": "lite"}), client, spec, results, model=MODEL,
                      guard_mode="lite", data=tmp_path / "data", log=lambda *_: None)  # fmt: skip
    rows = {r["send"]: r for r in _lines(results)}
    assert rows["text"]["status"] == rows["file"]["status"] == "ok"
    assert rows["text"]["correct"]  # the fake picks the Desk lamp row: GST 765.00
    assert rows["file"]["answer"] == tvf.FAKE_FILE_ANSWER.replace("<PAN_1>", "FTAPM5072R")
    assert summary["pending"] == 0 and client.files.live == set()  # upload deleted
