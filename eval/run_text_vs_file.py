"""Text vs file on Gemini (phase 20): answer accuracy, seconds per answer and tokens.

    uv run python eval/make_text_vs_file.py                  # documents + questions (once)
    uv run python eval/run_text_vs_file.py                   # real run (GEMINI_API_KEY)
    uv run --extra standard python eval/run_text_vs_file.py --mode standard
    uv run python eval/run_text_vs_file.py --fake            # pipeline check, no key

Each (document, question, send mode) goes through `guard.chat_with_document(..., send=mode)`
with a fresh session per document and mode, so only masked text or the sanitised copy leaves
the machine. The answer is restored locally and scored against the synthetic gold answer.

Results are appended one JSON line per answer as soon as it arrives
(`eval/results/text_vs_file.jsonl`), keyed by (document, question, send mode, model, guard
mode). A rerun skips keys already answered, so a run stopped by the free tier's daily quota
resumes the next day. On a quota error (429 / RESOURCE_EXHAUSTED) the run stops cleanly and
says how many items remain; a per-minute limit with a short retry delay is waited out once or
twice first. On 500/503 it retries with backoff, then records the item as failed (retried on the
next run) and goes on. Blocked items (sanitising failed: nothing was sent) are retried too.

`--fake` uses a fake Gemini client: in text mode it answers with the line of the masked text
that shares most words with the question; in file mode it returns a fixed placeholder answer.
It only proves the pipeline. Fake results go to `text_vs_file_fake.*` and are never mixed with
real ones. The report (`text_vs_file[_fake].md`) holds counts, times, token counts and the
comparison with the synthetic gold answers; no API key is written anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from guard import Guard
from guard.documents import prepare_document, prepare_file
from guard.llm.base import LLMRefusal
from guard.llm.gemini_adapter import DEFAULT_MODEL, GeminiAdapter

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "text_vs_file"
RESULTS = ROOT / "results"
REAL_JSONL = RESULTS / "text_vs_file.jsonl"
FAKE_JSONL = RESULTS / "text_vs_file_fake.jsonl"
TESSDATA = ROOT.parent / "models" / "tessdata"
NER_MODEL = ROOT.parent / "models" / "chitragupta-pii-indic"
MODES = ("text", "file")
DONE = ("ok", "refused")  # a request was answered (or refused): never asked again
RETRIES = 2  # extra tries on 500/503 and on a short per-minute limit
BACKOFF = (10.0, 30.0)  # seconds before each 500/503 retry
MAX_RATE_WAIT = 120.0  # a 429 asking to wait longer than this is treated as the daily quota


class QuotaExhausted(Exception):
    """The free tier's quota ran out: stop and resume after the reset."""


# --- scoring ----------------------------------------------------------------------------------

_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> list[float]:
    """Numbers in an answer: "Rs 3,40,000" -> 340000, "9.25%" -> 9.25. Dates count too."""
    out = []
    for m in _NUMBER.finditer(text):
        raw = m.group(0).replace(",", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\-]+", " ", text.lower()).split())


def _has(answer: str, value: str) -> bool:
    """`value` appears in the answer as whole words (case and punctuation ignored)."""
    return re.search(rf"(?<![\w-]){re.escape(_norm(value))}(?![\w-])", _norm(answer)) is not None


def score(answer: str, rule: dict[str, Any]) -> bool:
    kind = rule["type"]
    if kind == "number":
        return any(abs(n - rule["value"]) <= rule["tol"] + 1e-9 for n in numbers(answer))
    if kind == "exact":
        return _has(answer, rule["value"])
    if kind == "any_of":
        return any(_has(answer, v) for v in rule["values"])
    if kind == "all_of":
        return all(_has(answer, v) for v in rule["values"]) and not any(
            _has(answer, v) for v in rule.get("none_of", ())
        )
    raise ValueError(f"unknown scoring rule {kind!r}")


# --- provider errors --------------------------------------------------------------------------

_DELAY = re.compile(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s")


def classify(exc: BaseException) -> tuple[str | None, float | None]:
    """("quota", None) for the daily quota, ("rate", seconds) for a short per-minute limit,
    ("retry", None) for 500/503/504, (None, None) otherwise. google-genai's APIError carries
    `code`, `status` and `details`; checked by attribute so tests need no SDK."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "")
    detail = str(getattr(exc, "details", "") or "") + " " + str(exc)
    if code == 429 or status == "RESOURCE_EXHAUSTED":
        m = _DELAY.search(detail)
        if "PerDay" in detail or m is None or float(m.group(1)) > MAX_RATE_WAIT:
            return "quota", None
        return "rate", float(m.group(1)) + 1
    if code in (500, 503, 504) or status in ("UNAVAILABLE", "INTERNAL", "DEADLINE_EXCEEDED"):
        return "retry", None
    return None, None


def error_name(exc: BaseException) -> str:
    """Type and code only: provider messages are not stored."""
    code = getattr(exc, "code", None)
    return f"{type(exc).__name__}{f' {code}' if code else ''}"


# --- fake Gemini client (pipeline check only) ---------------------------------------------------

_STOP = set(
    "what which the is on in of a an reply with only number how much many was were and to for "
    "about are".split()
)
FAKE_FILE_ANSWER = "Fake answer from the file: <PAN_1>"


class _FakeModels:
    def __init__(self, owner: FakeGemini) -> None:
        self.owner = owner

    def generate_content(self, *, model, contents, config):
        self.owner.calls += 1
        if self.owner.errors:
            exc = self.owner.errors.pop(0)
            if exc is not None:
                raise exc
        parts = contents[-1]["parts"]
        text = " ".join(p.get("text", "") for p in parts)
        has_file = any("file_data" in p for p in parts)
        answer = FAKE_FILE_ANSWER if has_file else self._from_text(text)
        prompt = len(str(config.get("system_instruction", "")) + text) // 4 + (
            258 if has_file else 0
        )
        cand = SimpleNamespace(
            content=SimpleNamespace(parts=[SimpleNamespace(text=answer, thought=None)]),
            finish_reason="STOP",
        )
        usage = SimpleNamespace(
            prompt_token_count=prompt,
            candidates_token_count=len(answer) // 4,
            total_token_count=prompt + len(answer) // 4,
        )
        return SimpleNamespace(candidates=[cand], prompt_feedback=None, usage_metadata=usage)

    @staticmethod
    def _from_text(text: str) -> str:
        doc, _, question = text.rpartition("</document>")
        words = {w for w in re.findall(r"\w+", question.lower()) if w not in _STOP and len(w) > 2}
        lines = [ln.strip() for ln in doc.splitlines() if ln.strip() and "<document" not in ln]
        best = max(lines, key=lambda ln: len(words & set(re.findall(r"\w+", ln.lower()))),
                   default="")  # fmt: skip
        return best or "I cannot find that."


class _FakeFiles:
    def __init__(self) -> None:
        self.n, self.live = 0, set()

    def upload(self, *, file, config):
        self.n += 1
        name = f"files/fake-{self.n}"
        self.live.add(name)
        return SimpleNamespace(name=name, uri=f"https://fake/{name}", state="ACTIVE")

    def get(self, *, name):
        return SimpleNamespace(name=name, uri=f"https://fake/{name}", state="ACTIVE")

    def delete(self, *, name):
        self.live.discard(name)


class FakeGemini:
    """Stands in for `google.genai.Client`. `errors`: exceptions raised by the next calls
    (None = answer normally), for tests."""

    fake = True

    def __init__(self, errors: list[BaseException | None] | None = None) -> None:
        self.errors = list(errors or [])
        self.calls = 0
        self.models = _FakeModels(self)
        self.files = _FakeFiles()


# --- results ----------------------------------------------------------------------------------


def key_of(r: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (r["document"], r["question"], r["send"], r["model"], r["guard_mode"])


def load_results(path: Path, fake: bool) -> dict[tuple, dict[str, Any]]:
    """Latest record per key. Refuses a file that mixes fake and real results."""
    records: dict[tuple, dict[str, Any]] = {}
    if not path.exists():
        return records
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if bool(r.get("fake")) != fake:
            kind = "fake" if r.get("fake") else "real"
            raise ValueError(f"{path.name} line {n} is a {kind} result; fake and real never mix")
        records[key_of(r)] = r
    return records


def append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_spec(data: Path = DATA) -> dict[str, Any]:
    path = data / "questions.json"
    if not path.exists():
        sys.exit(f"{path} is missing: run `uv run python eval/make_text_vs_file.py` first")
    return json.loads(path.read_text(encoding="utf-8"))


def all_items(spec: dict[str, Any]) -> list[tuple[dict, dict, str]]:
    """(document, question, send mode), grouped by document and mode."""
    return [(d, q, mode) for d in spec["documents"] for mode in MODES for q in d["questions"]]


# --- run --------------------------------------------------------------------------------------


def run(
    guard: Guard,
    client: Any,
    spec: dict[str, Any],
    results: Path,
    *,
    model: str,
    guard_mode: str,
    data: Path = DATA,
    limit: int | None = None,
    pause: float = 0.0,
    sleep=time.sleep,
    log=print,
) -> dict[str, Any]:
    """Ask every pending item; returns {"asked", "stopped", "pending"}. Only
    `guard.chat_with_document` talks to the LLM."""
    fake = bool(getattr(client, "fake", False))
    if fake != (results.name.endswith("_fake.jsonl")):
        raise ValueError("fake results go to *_fake.jsonl, real results never do")
    records = load_results(results, fake)

    def key(d, q, mode):
        return (d["id"], q["id"], mode, model, guard_mode)

    pending = [it for it in all_items(spec) if records.get(key(*it), {}).get("status") not in DONE]
    todo = pending[:limit] if limit else pending
    adapter = GeminiAdapter(client, model, poll_seconds=0 if fake else 1.0)
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for d, q, mode in todo:
        groups[(d["id"], mode)].append((d, q, mode))

    asked, stopped = 0, False
    for (doc_id, mode), items in groups.items():
        path = data / items[0][0]["file"]
        session = f"tvf:{doc_id}:{mode}:{guard_mode}"
        prep = prepare_document if mode == "text" else prepare_file
        t = time.perf_counter()
        try:
            prepared = prep(guard, path, session=session)
            prep_error = None
        except Exception as exc:  # noqa: BLE001 - fail closed: nothing is sent, item blocked
            prepared, prep_error = None, error_name(exc)
        prepare_s = round(time.perf_counter() - t, 3)
        log(
            f"{doc_id} [{mode}] prepared in {prepare_s:.1f} s"
            + (f" ({prep_error})" if prep_error else "")
        )
        for _, q, _ in items:
            base = {"document": doc_id, "question": q["id"], "send": mode, "model": model,
                    "guard_mode": guard_mode, "fake": fake, "needs": q["needs"],
                    "prepare_seconds": prepare_s}  # fmt: skip
            if prepared is None:
                append(results, {**base, "status": "blocked", "error": prep_error,
                                 "at": _now()})  # fmt: skip
                continue
            try:
                record = ask(guard, adapter, prepared, q, mode, session, sleep)
            except QuotaExhausted:
                stopped = True
                break
            append(results, {**base, **record, "at": _now()})
            asked += 1
            mark = {True: "correct", False: "wrong", None: record["status"]}[record.get("correct")]
            log(f"  {q['id']} {mark} ({record.get('answer_seconds', 0):.1f} s)")
            if pause:
                sleep(pause)
        if stopped:
            break

    records = load_results(results, fake)
    left = sum(1 for it in all_items(spec) if records.get(key(*it), {}).get("status") not in DONE)
    if stopped:
        log(f"Quota reached: stopped cleanly. {left} item(s) remain; rerun the same command after "
            "the daily reset (midnight Pacific time) to resume.")  # fmt: skip
    return {"asked": asked, "stopped": stopped, "pending": left}


def ask(guard, adapter, prepared, q, mode, session, sleep) -> dict[str, Any]:
    """One question with retries. Raises QuotaExhausted on the daily quota."""
    tries = 0
    while True:
        t = time.perf_counter()
        try:
            r = guard.chat_with_document(
                prepared, q["question"], llm=adapter, send=mode, session=session
            )
        except LLMRefusal as exc:
            return {"status": "refused", "error": f"LLMRefusal {str(exc)[:40]}", "correct": False}
        except Exception as exc:  # noqa: BLE001 - provider errors: classified below
            kind, delay = classify(exc)
            if kind == "quota":
                raise QuotaExhausted from exc
            if kind in ("rate", "retry") and tries < RETRIES:
                sleep(delay if kind == "rate" else BACKOFF[min(tries, len(BACKOFF) - 1)])
                tries += 1
                continue
            if kind == "rate":
                raise QuotaExhausted from exc
            return {"status": "failed", "error": error_name(exc), "tries": tries + 1}
        seconds = time.perf_counter() - t
        usage = adapter.last_usage or {}
        return {
            "status": "ok",
            "answer": r.text[:300],
            "correct": score(r.text, q["score"]),
            "answer_seconds": round(seconds, 3),
            "prompt_tokens": usage.get("prompt"),
            "candidates_tokens": usage.get("candidates"),
            "total_tokens": usage.get("total"),
            "restored": r.receipt.output.get("restored", 0),
            "restore_misses": len(r.restore_misses),
            "tries": tries + 1,
        }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- report -----------------------------------------------------------------------------------


def _mean(xs: list[float]) -> str:
    return f"{statistics.fmean(xs):.0f}" if xs else "-"


def _median(xs: list[float]) -> str:
    return f"{statistics.median(xs):.2f}" if xs else "-"


def report(spec: dict, records: dict, model: str, guard_mode: str, fake: bool, out: Path) -> str:
    rows = {
        (k[0], k[1], k[2]): r for k, r in records.items() if k[3] == model and k[4] == guard_mode
    }
    total = sum(len(d["questions"]) for d in spec["documents"])
    title = "Text vs file on Gemini (phase 20)" + (
        " - FAKE client, pipeline check only" if fake else ""
    )
    lines = [f"# {title}", ""]
    if fake:
        lines += ["**Fake run: the answers come from a fake client, not Gemini. The accuracy and "
                  "token numbers below mean nothing about the modes; they only show that the "
                  "pipeline works.**", ""]  # fmt: skip
    lines += [
        f"Generated by `eval/run_text_vs_file.py`. Model `{model}`, guard mode `{guard_mode}`, "
        f"{len(spec['documents'])} synthetic documents x {total // len(spec['documents'])} "
        f"questions x 2 send modes ({total * 2} requests). Every value is fake.",
        "",
        "Correct = the restored answer matches the synthetic gold answer (rule per question in "
        "`eval/data/text_vs_file/questions.json`). Seconds = one `chat_with_document` call "
        "(mask, request, leak check, restore), after the document was prepared. Prepare = "
        "extract and mask (text) or sanitise (file), once per document and mode.",
        "",
        "| Send mode | Correct / answered | Median s per answer | Mean prompt tokens | "
        "Mean total tokens | Failed | Blocked | Pending |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode in MODES:
        mine = [
            rows.get((d["id"], q["id"], mode)) for d in spec["documents"] for q in d["questions"]
        ]
        ok = [r for r in mine if r and r["status"] in DONE]
        correct = sum(1 for r in ok if r.get("correct"))
        secs = [r["answer_seconds"] for r in ok if r.get("answer_seconds") is not None]
        prompt = [r["prompt_tokens"] for r in ok if r.get("prompt_tokens") is not None]
        tot = [r["total_tokens"] for r in ok if r.get("total_tokens") is not None]
        failed = sum(1 for r in mine if r and r["status"] == "failed")
        blocked = sum(1 for r in mine if r and r["status"] == "blocked")
        pend = sum(1 for r in mine if not r or r["status"] not in DONE)
        lines.append(
            f"| {mode} | {correct} / {len(ok)} | {_median(secs)} | {_mean(prompt)} | {_mean(tot)} "
            f"| {failed} | {blocked} | {pend} |"
        )
    lines += ["", "## Per document", "",
              "| Document | Kind | Text correct | File correct | Text prepare s | File prepare s "
              "| Text prompt tokens | File prompt tokens |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    for d in spec["documents"]:
        cells = []
        by_mode = {}
        for mode in MODES:
            mine = [rows.get((d["id"], q["id"], mode)) for q in d["questions"]]
            by_mode[mode] = [r for r in mine if r]
        for mode in MODES:
            ok = [r for r in by_mode[mode] if r["status"] in DONE]
            cells.append(f"{sum(1 for r in ok if r.get('correct'))} / {len(d['questions'])}")
        for mode in MODES:
            prep = [r["prepare_seconds"] for r in by_mode[mode] if r.get("prepare_seconds")]
            cells.append(f"{max(prep):.1f}" if prep else "-")
        for mode in MODES:
            cells.append(_mean([r["prompt_tokens"] for r in by_mode[mode]
                                if r.get("prompt_tokens") is not None]))  # fmt: skip
        lines.append(f"| {d['id']} | {d['kind']} | " + " | ".join(cells) + " |")
    lines += ["", "## Per question", "", "| Document | Question | Needs | Text | File |",
              "| --- | --- | --- | --- | --- |"]  # fmt: skip
    for d in spec["documents"]:
        for q in d["questions"]:
            marks = []
            for mode in MODES:
                r = rows.get((d["id"], q["id"], mode))
                if not r or r["status"] not in DONE:
                    marks.append(r["status"] if r else "pending")
                else:
                    marks.append("correct" if r.get("correct") else "wrong")
            lines.append(f"| {d['id']} | {q['id']} | {q['needs']} | {marks[0]} | {marks[1]} |")
    pending = sum(
        1 for d in spec["documents"] for q in d["questions"] for m in MODES
        if (rows.get((d["id"], q["id"], m)) or {}).get("status") not in DONE
    )  # fmt: skip
    lines += ["", f"Pending: {pending} of {total * 2} requests not answered yet"
              + (" (rerun the same command to resume)." if pending else "."), ""]  # fmt: skip
    text = "\n".join(lines)
    out.write_text(text, encoding="utf-8")
    return text


# --- CLI --------------------------------------------------------------------------------------


def make_guard(mode: str) -> Guard:
    cfg: dict[str, Any] = {"mode": mode}
    if TESSDATA.exists():
        cfg["tessdata_dir"] = str(TESSDATA)
    if mode == "standard":
        if not NER_MODEL.exists():
            sys.exit(f"standard mode needs the names model in {NER_MODEL}")
        cfg["ner_model"] = str(NER_MODEL)
    return Guard(cfg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--mode", choices=["lite", "standard"], default="lite", help="guard mode")
    ap.add_argument("--fake", action="store_true", help="fake Gemini client (pipeline check)")
    ap.add_argument("--limit", type=int, default=None, help="ask at most N pending items")
    ap.add_argument("--pause", type=float, default=None,
                    help="seconds between requests (default 6 real, 0 fake)")  # fmt: skip
    args = ap.parse_args(argv)

    spec = load_spec()
    if args.fake:
        client, results = FakeGemini(), FAKE_JSONL
    else:
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            print("Set GEMINI_API_KEY in your terminal first (or use --fake).")
            return 2
        from google import genai

        client, results = genai.Client(), REAL_JSONL
    pause = args.pause if args.pause is not None else (0.0 if args.fake else 6.0)
    guard = make_guard(args.mode)
    t = time.perf_counter()
    summary = run(guard, client, spec, results, model=args.model, guard_mode=args.mode,
                  limit=args.limit, pause=pause)  # fmt: skip
    took = time.perf_counter() - t
    md = results.with_suffix(".md")
    if args.mode == "standard":
        md = md.with_name(md.stem + "_standard.md")
    text = report(spec, load_results(results, args.fake), args.model, args.mode, args.fake, md)
    print("\n" + text)
    print(f"Asked {summary['asked']} item(s) in {took:.1f} s; {summary['pending']} pending. "
          f"Results: {results}, report: {md}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
