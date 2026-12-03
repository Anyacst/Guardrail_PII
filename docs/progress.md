# Progress

What is done and what is being worked on. Update at the end of every phase.

**Current:** Phase 3 done on branch `phase-3-sdk-llm` (awaiting review, live check and commit). Next: Phase 4 (evaluation).

## Phases

| # | Phase | Done when | Status | Eval numbers |
| --- | --- | --- | --- | --- |
| 0 | Setup and core interfaces | pytest passes; `Guard()` runs with zero config | Done (commit e9b12cb) | 32 tests pass; no eval yet |
| 1 | ID detection with validators | All IDs caught in English, Hinglish and Hindi test sentences; known negatives not flagged | Done (commit 7213ffc) | 87 tests pass; 100 pages with 10,000 entities in 0.30 s |
| 2 | Mask, vault, restore | Mask then restore returns the original exactly; changed placeholders still restored | Done (commit 0e58040) | 141 tests pass; round trip exact on 25 random mixes; mask 100 pages 0.35 s |
| 3 | SDK and LLM adapters | Real LLM call works end to end with a Hinglish prompt | Done, live check pending | 159 tests pass (fake LLMs, real SDK objects) |
| 4 | Evaluation | Results table generated, with Presidio baseline | Not started | |
| 5 | Names and addresses (NER) | Measured recall gain in the eval | Not started | |
| 6 | Files and long-context flow | `chat_with_document("x.pdf")` works on all test documents | Not started | |
| 7 | Output leak check and receipt | Reply PII caught; receipt shown | Not started | |
| 8 | Demo and CLI | Demo ready for presentation | Not started | |
| 9 | Injection rail (optional) | Hinglish attacks blocked | Not started | |

## Phase breakdown

### Phase 0: Setup and core interfaces
- [x] git repo, `.gitignore`
- [x] `pyproject.toml`: uv, Python 3.12, src layout, pytest, ruff
- [x] `core/rail.py`: `Action`, `Entity`, `Context`, `RailResult`, `Rail` interface
- [x] `core/config.py`: `GuardConfig` with zero-config India defaults, YAML/dict loading, validation
- [x] `core/events.py`: `on()` / `emit()` event bus; a failing handler never breaks the pipeline
- [x] `core/pipeline.py`: runs rails in order, stops on `block`, fails closed on rail errors, monitor mode
- [x] `core/receipt.py`: per-request counts only, never raw values
- [x] `masking/vault.py`: `Vault` interface, `MemoryVault` with TTL and session isolation
- [x] `sdk.py`: `Guard()` with zero config, `scan()`, `on()`, `register()`
- [x] Tests for all of the above

### Phase 1: ID detection
- [x] Validators: Verhoeff (Aadhaar), Luhn (cards), PAN structure, GSTIN check character, IFSC shape
- [x] Normalise Devanagari digits (०-९) and mixed separators before matching
- [x] Patterns: Aadhaar, PAN, GSTIN, IFSC, UPI, phone (+91, 0-prefix, bare 10-digit 6-9, 5+5 spaced), email, vehicle number, card
- [x] Context words in English, Hinglish and Devanagari ("aadhaar", "आधार", "UPI", "phone", "mobile no", ...)
- [x] Fix known traps: trailing punctuation on UPI, 12-digit non-Aadhaar numbers, dates and amounts
- [x] `PiiRail` combining all patterns, with overlap resolution by priority
- [x] Tests: positive sentences in all three languages, negatives (revenue figures, invoice numbers, dates)

### Phase 2: Mask, vault, restore
- [x] Value normalisation so the same value in different formats gets one placeholder
- [x] Placeholder generator: typed, counter per session (`<AADHAAR_1>`), slot for gender on persons
- [x] `guard.mask(text, session)` returning masked text plus receipt
- [x] `guard.restore(text, session)`: exact match plus tolerant variants ("Person 1", "PERSON_1's", lower case); `restore_miss` event
- [x] Per-entity actions: `mask`, `block` (raise `GuardBlocked`), `allow`; `allow` list; monitor mode
- [x] Round-trip tests: `restore(mask(x)) == x`
- [x] Known-value sweep: unlabelled copies of a found value, in this message or earlier ones in the session, are masked too
- [x] Speed: 100 pages mask in 0.35 s, 2,000 placeholders restore in under 0.01 s

### Phase 3: SDK and LLM adapters
- [x] Adapter interface; Anthropic and OpenAI adapters as optional extras; any function `(messages, system) -> str` also works
- [ ] Gemini adapter (deferred: its SDK was not verified; a function adapter covers it meanwhile)
- [x] `guard.chat(messages, llm, model)`: masks every message (assistant history too) and the system prompt, adds a note to keep placeholders unchanged, restores the reply
- [x] Anthropic: default model `claude-opus-5-5`, server-side refusal fallback on by default, thinking blocks skipped, refusal raises `LLMRefusal`
- [x] `guard.wrap(client)` for existing Anthropic / OpenAI code; `@guard.guarded()` and `@guarded()` decorators
- [x] CLI: `guard scan FILE`, `guard mask FILE [-o OUT]` (`-` = stdin)
- [x] Tests with fake LLMs and real SDK objects (no network)
- [ ] Manual real-call check: `scripts/live_chat.py` written; not run yet (needs credentials, makes one billed call)

### Phase 4: Evaluation
- [ ] Dataset format: JSONL with text, language and gold spans
- [ ] 300 to 500 samples: templated plus hand-written, English / Hinglish / Devanagari, with negatives
- [ ] `eval/run_eval.py`: precision, recall, F1 per entity and language; leak rate; restore accuracy
- [ ] Presidio baseline (optional dependency)
- [ ] Results written to `eval/results/` and copied into this file

### Phase 5: Names and addresses (NER)
- [ ] Compare Chitragupta and GLiNER on the eval set; pick one
- [ ] ONNX export and INT8 quantization; download only when the rail is on
- [ ] Chunker: about 400 tokens, about 50 overlap, offsets mapped back
- [ ] One model process with batching
- [ ] Gender tag for person placeholders (name lists; unknown falls back to a neutral tag)
- [ ] Re-run eval; record recall gain

### Phase 6: Files and long-context flow
- [ ] Synthetic test document generator (WeasyPrint, qrcode, Pillow) with ground-truth files
- [ ] PDF extraction: text layer, metadata, annotations, form fields, attachments, incremental versions, hidden and covered text
- [ ] Scanned-page detection and OCR (`eng+hin`), 4 parallel workers
- [ ] Images: OCR, QR decoding, EXIF; ID-card detection and whole-image block
- [ ] Page-tagged text; cache by file hash
- [ ] `guard.chat_with_document()`: whole masked document to a long-context LLM with prompt caching
- [ ] Background job with progress for large files

### Phase 7: Output leak check and receipt
- [ ] Scan LLM replies for real PII that did not come from the user's placeholders
- [ ] Mask or block per config
- [ ] Final receipt format; readable "privacy receipt" output

### Phase 8: Demo and CLI
- [ ] Streamlit demo: user text, what the LLM saw, final answer, receipt; file upload
- [ ] CLI: `guard scan`, `guard mask`, `guard demo`, `guard explain`
- [ ] README with install and quick start

### Phase 9: Injection rail (optional)
- [ ] Hinglish and Hindi injection classifier using the published dataset plus own samples
- [ ] Eval and integration as a `Rail`

## Done

- 2026-12-03: Scope, features and architecture decided.
- 2026-12-03: Related-work check (MaskFlow, kavach-pii, Presidio, LLM Guard, Chitragupta).
- 2026-12-03: Laptop checked for parallel processing (M1, 8 cores, 8 GB; 4 workers best).
- 2026-12-03: Documentation written (`docs/`, `CLAUDE.md`, online doc).
- 2026-12-03: Phases broken down into tasks.
- 2026-12-03: Phase 0 built: core interfaces, pipeline (fail closed, monitor mode), config, events, receipt, MemoryVault, `Guard()`; 32 tests, ruff clean. Committed to `main` (e9b12cb).
- 2026-12-04: Phase 1 built: validators (Verhoeff, Luhn, PAN, GSTIN, IFSC), 11 detectors with English/Hinglish/Devanagari context words, Devanagari digit support, overlap resolution, `PiiRail` on by default; 87 tests. Committed and merged to `main` (7213ffc).
- 2026-12-04: Phase 2 built: `guard.mask()` / `guard.restore()`, typed consistent placeholders, value normalisation, known-value sweep, tolerant restore with miss reporting, `GuardBlocked`; 141 tests. Committed and merged to `main` (0e58040).
- 2026-12-04: Phase 3 built: `guard.chat()`, Anthropic and OpenAI adapters, `wrap()`, `@guarded`, CLI; 159 tests. Live API check pending.

## Open questions

- Add a `strict` mode (mask any unknown 8+ digit number)? Discussed, not yet decided.

- Keep the prompt-injection rail in v1, or drop it until after the core?
- Publish to PyPI as `guard-pii`, or install from GitHub only?
- Which NER model for names and addresses: Chitragupta or GLiNER? Decide in Phase 5 by eval.
