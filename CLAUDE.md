# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**guard** is an India-first PII guardrail for LLMs, built as a college major project. As of 3 Dec 2026 the repo holds only design docs and no code.

Docs in `docs/`:

- `architecture.md`: how the system works; the design source of truth for the code.
- `development.md`: setup, commands and libraries.
- `decisions.md`: design decisions and their reasons. Add new decisions at the top.
- `progress.md`: phase status and open questions. Update it at the end of every phase, including the eval numbers.
- `PROJECT.md`: overview, problem, related work, scope, evaluation plan and limitations.

There is also a live online copy at https://claude.ai/artifact/Usy3wkZidzo1kaHRQerUWY, which does not update automatically.

Build follows the phase table in `docs/progress.md`. Do not skip ahead: each phase must end with passing tests and recorded eval numbers. Ask before every git commit.

## Commands (planned toolchain; valid once `pyproject.toml` exists)

- Environment: `uv` with **Python 3.12**. The system `python3` is 3.15, which may lack wheels for onnxruntime and transformers. Do not use it for the project venv.
- Install: `uv sync` (extras: `[standard]` adds the NER model, `[full]` adds the injection classifier)
- Tests: `uv run pytest`; a single test: `uv run pytest tests/path/test_file.py::test_name`
- Lint: `uv run ruff check .`
- Eval: `uv run python eval/run_eval.py`
- OCR needs Tesseract with Hindi: `eng` is installed under `/opt/homebrew/share/tessdata/`, but `hin.traineddata` must be added there.

## Architecture (the big picture)

Core flow: **extract → detect → mask (vault) → LLM → output leak check → restore → receipt**. Only masked text may leave the machine. The placeholder-to-value vault never leaves it.

- **Rails** (`src/guard/core/rail.py`): every check implements one `Rail` interface returning a `RailResult` with an action (`mask` / `block` / `allow` / `warn`). The pipeline runs rails from YAML config. New rails (toxicity and topic later) must plug in without changing the pipeline, including through the `guard.rails` entry point.
- **Fail closed**: if a detector raises, block the request. Never swallow the exception and send unmasked text.
- **Detection is two-pass**: regex plus validators on the full text (Aadhaar uses Verhoeff, cards use Luhn, phones accept bare 10-digit numbers starting 6–9), then a small quantized ONNX NER model on ~400-token chunks with ~50-token overlap. Hits are mapped back to document positions and merged.
- **Placeholders** are typed and consistent per session or document. Gendered person tags (`<PERSON_F_1>`) keep Hindi verb agreement right. Restore must tolerate LLM-mangled variants ("Person 1", "PERSON_1's") and flag misses.
- **Vault** sits behind an interface: `MemoryVault` now, `RedisVault` later. Keep it swappable.
- **Documents**: send the whole masked document to a long-context LLM. RAG, map-reduce and citations are deferred. Never forward the original PDF; send extracted, masked text only. Extraction must cover hidden PDF content: metadata, text under black boxes, incremental-update versions, form fields, annotations, attachments, QR codes and EXIF. Detected ID-card images are blocked whole.
- **Hindi scope** is limited to detecting names and addresses in Devanagari and Hinglish, `eng+hin` OCR, and gendered placeholders. Nothing more.

## Constraints

- v1 scope is the PII flow only. Toxicity, topic rail, gateway, RAG and streaming are deferred. The injection rail is optional, after the core.
- Receipts and logs hold counts only, never raw PII values.
- Test data must be synthetic. ID-card images are marked SPECIMEN, with no government emblems or real layouts.
- PDF libraries: `pypdf` and `pdfplumber`. Avoid PyMuPDF (AGPL). Generate Devanagari test PDFs with WeasyPrint; reportlab breaks the matras.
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
