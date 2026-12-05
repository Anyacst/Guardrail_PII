# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**guard** is an India-first PII guardrail for LLMs, built as a college major project. Code lives in `src/guard/`, tests in `tests/`, evaluation in `eval/`. Phase status is in `docs/progress.md`.

Docs in `docs/`:

- `architecture.md`: how the system works; the design source of truth for the code.
- `development.md`: setup, commands and libraries.
- `decisions.md`: design decisions and their reasons. Add new decisions at the top.
- `progress.md`: phase status and open questions. Update it at the end of every phase, including the eval numbers.
- `PROJECT.md`: overview, problem, related work, scope, evaluation plan and limitations.

There is also a live online copy at https://claude.ai/artifact/Usy3wkZidzo1kaHRQerUWY, which does not update automatically.

Build follows the phase table in `docs/progress.md`. Do not skip ahead: each phase must end with passing tests and recorded eval numbers. Ask before every git commit.

## Commands

- Environment: `uv` with **Python 3.12** (pinned in `.python-version`). The system `python3` is 3.15; do not use it for the project venv.
- Install: `uv sync --all-extras` (extras: `standard` = transformers + torch for the names model, `anthropic`, `openai`, `gemini` = google-genai, `demo` = Streamlit, `sanitize` = PyMuPDF for sanitised PDFs, `apple-ocr` = Apple Vision OCR on macOS). OCR engine: `ocr_engine: auto` uses Apple Vision on a Mac, Tesseract elsewhere; `GUARD_TEST_OCR=tesseract uv run pytest` runs the tests with Tesseract. A plain `uv sync` removes the extras.
- Tests: `uv run pytest`; a single test: `uv run pytest tests/test_masking.py::test_restore_exact`. Tests need no network; OCR tests skip without `tesseract`.
- Lint / format: `uv run ruff check .` and `uv run ruff format .`
- Eval: `uv run python eval/run_eval.py`; with the model and baseline: `uv run --group eval --extra standard python eval/run_eval.py --mode lite standard --baseline presidio`
- Local, git-ignored assets: names model in `models/chitragupta-pii-indic/`, injection classifier in `models/llm-firewall-xlmr/`, OCR packs (eng, hin) in `models/tessdata/`, YuNet face detector in `models/yunet/` (sanitised PDFs). Pass them via config (`ner_model`, `injection_model`, `tessdata_dir`).
- Demo: `uv run guard demo` (Streamlit; `GUARD_DEMO_MODE=lite` skips the model). CLI: `guard scan|mask|explain|redact|ask`.

## Architecture (the big picture)

Core flow: **extract → detect → mask (vault) → LLM → output leak check → restore → receipt**. Only masked content may leave the machine: masked text (`send: text`, the default) or a sanitised file (`send: file`, opt-in). The original file and the placeholder-to-value vault never leave it.

- **Rails** (`src/guard/core/rail.py`): every check implements one `Rail` interface returning a `RailResult` with an action (`mask` / `block` / `allow` / `warn`). The pipeline runs rails from YAML config. New rails (toxicity and topic later) must plug in without changing the pipeline, including through the `guard.rails` entry point.
- **Fail closed**: if a detector raises, block the request. Never swallow the exception and send unmasked text.
- **Replies**: `check_reply()` runs the output rails on the raw LLM reply (real IDs become `[TYPE removed]`), then restores placeholders. Every reply path (`chat`, `chat_with_document` in both send modes, `wrap`, `@guarded`) must go through it.
- **Detection is two-pass**: regex plus validators on the full text (Aadhaar uses Verhoeff, cards use Luhn, phones accept bare 10-digit numbers starting 6–9), then (in `standard` mode) the Chitragupta NER model through the standard `transformers` pipeline (overlapping windows via `stride`), PERSON and ADDRESS only, plus address-completion rules in `detect/address.py`. Overlaps are resolved by score, length, priority.
- **Placeholders** are typed and consistent per session or document. Gendered person tags (`<PERSON_F_1>`) keep Hindi verb agreement right. Restore must tolerate LLM-mangled variants ("Person 1", "PERSON_1's") and flag misses.
- **Vault** sits behind an interface: `MemoryVault` now, `RedisVault` later. Keep it swappable.
- **Documents**: send the whole masked document to a long-context LLM. RAG, map-reduce and citations are deferred. Never forward the original file. `send: text` sends extracted, masked text; `send: file` sends only the sanitised copy made by `guard.sanitize` (its self-check must pass). Extraction must cover hidden PDF content: metadata, text under black boxes, incremental-update versions, form fields, annotations, attachments, QR codes and EXIF.
- **ID cards**: any detected government ID image (medium or high confidence) is blocked whole. Detection scores evidence from per-document templates (titles, issuers, labelled fields, validated ID numbers, face, QR, shape); regex only collects evidence, it never decides alone.
- **Sanitised images**: personal data is covered with solid boxes carrying placeholders, never blurred or pixelated. Output images are re-encoded without metadata.
- **Hindi scope** is limited to detecting names and addresses in Devanagari and Hinglish, `eng+hin` OCR, and gendered placeholders. Nothing more. Devanagari support is frozen in v2: kept as is, no new Hindi work. Hinglish stays.

## Constraints

- v1 scope is the PII flow plus the injection rail (`full` mode). Toxicity, topic rail, gateway, RAG and streaming are deferred.
- v2 scope is phases 11-21 in `docs/progress.md`: send modes, standalone image sanitiser, ID-card templates. DOCX sanitiser and signature detection are deferred.
- Every ID number format in a template cites an official source (`source:`). An unverified format is marked `verified: false` and counts only after its label.
- Injection: rule hits block, model-only hits warn, hits inside documents warn. The classifier must see original text, never normalised or masked text (both cause false alarms).
- Receipts and logs hold counts only, never raw PII values.
- Test data must be synthetic. ID-card images are marked SPECIMEN, with no government emblems or real layouts.
- PDF libraries: `pypdf` and `pdfplumber` for extraction. PyMuPDF (AGPL) is allowed only in `src/guard/sanitize/` and the optional `sanitize` extra; the core install must not import it. Devanagari test images are rendered with Chrome (`tests/fixtures/make_fixtures.py`); reportlab and this Pillow build cannot shape Devanagari.
- Dev laptop: M1, 8 cores, 8 GB RAM. Default `workers: 4`. Load the NER model in one process and send it batches; don't copy it into every worker.
- The package name `guard` is taken on PyPI. Publish as `guard-pii` if needed; the import name stays `guard`.

## Working rules

- Before implementing a phase, read the relevant sections of `docs/architecture.md`,
  `docs/decisions.md`, and `docs/progress.md`. Do not implement from assumptions when
  the design is documented.
- Keep changes scoped to the current phase. Do not refactor unrelated code or add
  deferred features unless explicitly asked.
- When code and documentation disagree, stop and ask rather than silently choosing
  one or changing the architecture.
