# Architecture

How guard works end to end. Design source of truth for the code. For reasons behind each choice, see [decisions.md](decisions.md).

## Core rule

Only masked content leaves the machine: masked text (`send: text`, the default) or a sanitised copy of the file (`send: file`, opt-in). The original file and the vault that maps placeholders to real values stay local.

![Prompt flow: detect, mask, LLM, leak check, restore](architecture.png)

## Prompt flow

1. **Detect**: find PII in the prompt (regex + validators, then the NER model).
2. **Mask**: replace each value with a typed placeholder; save the mapping in the vault.
3. **LLM**: receives placeholders only.
4. **Leak check**: the LLM only saw placeholders, so a real ID in its raw reply (phone, PAN, Aadhaar, card, email…) is new. It becomes `[PHONE removed]`, or the reply is blocked (`output_leak: block`). Names are not checked here.
5. **Restore**: put real values back from the vault.
6. **Receipt**: record what was masked, blocked, found in files and removed from the reply, as counts only. `receipt.to_text()` gives a plain-language version (CLI: `guard scan --text`).

If any rail returns `block`, the pipeline stops and returns a safe message. If a detector raises, the pipeline blocks (fails closed).

## Document flow (long context)

1. Open the file locally. Digital pages are read from their text layer; scanned pages go to OCR (`eng+hin`).
2. Extract hidden parts too: metadata, form fields, annotations, attachments, text under drawn black boxes, older saved versions (incremental updates), hidden layers, QR codes, image EXIF.
3. Block detected ID-card images as a whole (see [ID-card detection](#id-card-detection)).
4. Chunk text: about 400 tokens, about 50 tokens overlap.
5. Detect: regex over the full text, NER over chunks in batches. Map hits back to page and position; merge duplicates from overlaps.
6. Mask the whole document with consistent placeholders; store the mapping in the vault; cache by file hash.
7. Send the full masked document plus the question to a long-context LLM, using prompt caching.
8. Leak check, restore, return the answer with its receipt.

The original file is never forwarded; in `send: file` the sanitised copy is sent instead (see [Send modes](#send-modes)). Upload runs as a background job because OCR is slow; later questions reuse the cached masked text.

Only what a reader sees is sent: page text, OCR of scanned pages, filled form fields, comments and attachments. Metadata, white or tiny text, text under black boxes or under any shape or image drawn on top of it, older saved versions, EXIF and QR payloads are scanned and counted in the receipt's `document` section, never sent. In DOCX the same rules apply to white text, text under 1.5 pt and text hidden directly or through a style. ID-card images are replaced by a "removed" note. The file name is masked like text before it goes into the `<document name=...>` tag.

```python
# or guard.submit_document(...) to prepare in the background
prepared = guard.prepare_document("loan.pdf", session="u42")
answer = guard.chat_with_document(prepared, "Summarise the loan history", llm=Anthropic())
answer.text, answer.receipt.to_dict()["document"]
```

## Send modes

v2, phases 18-19 (Gemini first, then Anthropic and OpenAI). `chat_with_document(..., send="text" | "file")`.

| Mode | What leaves the machine | Use |
| --- | --- | --- |
| `text` (default) | Extracted, masked text (the document flow above) | Fast and cheap; most questions |
| `file` (opt-in) | The sanitised PDF or image (sections below): uploaded with the Gemini Files API and deleted after the reply; a document or image block for Anthropic and OpenAI | Questions about tables, charts, layout or images |

- Only a sanitised copy whose self-check passed is sent. If sanitising fails, the request is blocked (fail closed); it never falls back to the original.
- `prepare_file()` sanitises once per session and file (PDF via `sanitize_pdf`, PNG/JPEG via `sanitize_image`, type taken from the file's first bytes) and caches the copy, so follow-up questions do not sanitise again. Without a session the file uses `doc:<hash>`, shared with the text flow, so placeholders match in both modes. The file name is masked before it is sent as the upload's display name.
- Adapters implement `complete_file(file, messages, system, warnings)`. An LLM without it fails before sanitising starts. Gemini (`GeminiAdapter`, default model `gemini-3.5-flash-lite`) uses `generate_content`, which keeps no conversation on Google's side; the Interactions API is not used because it stores conversations by default. The upload is deleted in a `finally` block; a failed delete is a receipt warning, not an error.
- Injection warnings found while sanitising (text, OCR words, form values) are carried into the receipt, as in text mode.
- Anthropic and OpenAI (phase 19) get the copy as base64 content blocks (Anthropic `document`/`image` with prompt caching; OpenAI `file`/`image_url` parts), so nothing is stored on their side. Each adapter checks its provider's limits before sending (`FileLimitError`).
- CLI: `guard ask FILE QUESTION --send text|file --llm gemini|anthropic|openai`. Demo: provider list includes Gemini; a send-mode toggle shows the sanitised copy before sending.
- The reply goes through `check_reply` as in text mode: leak check, then restore of the placeholders drawn in the file.
- Limits are checked before upload (Gemini: 50 MB and 1,000 pages per PDF); over the limit, the request is blocked.
- Measured in phase 20 (`eval/results/text_vs_file.md`): on visual questions file mode was right more often (16/18 vs 12/18) at about 6x the seconds and 2.4x the prompt tokens.
- The receipt states that the file was sent.
- Gemini's free tier may use what it receives for training. Only the sanitised copy is sent; the docs say so.
- `file` is less safe than `text`: anything the visual checks miss also leaves (signatures are not detected; a face, handwriting or faint text can be missed). It is therefore opt-in and never the default.

### Attacker check (phase 22)

`guard.audit.audit(guard, file, llm, send="text"|"file")` (demo button, `guard audit FILE`) shows whether an LLM can find personal data in what guard sends.

- It sends exactly what the chosen mode sends (masked text or the sanitised copy) with an auditor prompt: list every personal value you can read, as JSON; placeholders and markers do not count.
- Judged on the device: every real value in the session's vault is searched for in the raw reply (case and punctuation ignored); a part of a name counts as partial. Listed values that are not in the vault are scanned by guard's detectors and counted as possible misses.
- The raw reply never leaves the function: not shown, not returned, not logged. The result holds counts per type and pages.
- It is a second, independent attacker; the sanitiser's self-check stays the main check. A clean result is evidence for what this LLM could read, not proof that nothing leaked.

## Sanitised files (PDF)

A separate output: a copy of the user's PDF with personal data removed **in place**, using coordinates. The page is not rebuilt, so layout, fonts and images stay. `guard.sanitize.sanitize_pdf(guard, "x.pdf")` or `guard redact x.pdf`. It needs the `sanitize` extra (PyMuPDF, AGPL) and does not change the text flow above.

1. Open with PyMuPDF. Encrypted files need the empty password, otherwise refused. Old versions (incremental updates) are not carried over. Layers that are switched off are switched on first, so their content is checked like the rest.
2. Remove ActualText and alt text (dictionaries and marked content), before any text is read: MuPDF reads ActualText in place of the glyphs.
3. Delete comments, links and form widgets. Text form values are kept for step 7.
4. Classify every character (`get_texttrace`, `get_bboxlog`, `get_drawings`): visible, hidden (off layer, under 1.5 pt, transparent, off page, render mode 3 not over an image, white with nothing under it), covered (an opaque paint drawn later covers its centre), or OCR layer (invisible text over a scan: treated as visible).
5. Hidden and covered characters are removed without a box. Letter-spaced runs (comb-box form fields, one letter per box: "R A M E S H") are joined before detection (`extract/unspace.py`), and letters drawn one by one on the same baseline are kept on one line; the joined text maps back to each letter's box. The text flow (`send: text`) and the self-check join them too. Visible text of all pages is masked once, in one session, so placeholders match across pages. Each value's characters become a light-grey box with its placeholder; the text and the pixels under it are removed.
6. Images are rendered at their own resolution (at most 300 DPI) and checked in 4 threads: QR codes become `[QR]`, faces (YuNet detection) `[FACE]`, OCR words are masked like text. An ID card, a failed check, the `drop` policy, or an image of 64 px or more with no face model is covered whole (`[ID CARD]` / `[IMAGE]`).
7. Text form values are masked after their field's name as a label ("dob: 14/07/1993"; a bare date is no date of birth) and drawn flat in the field's place.
8. Page OCR at 200 DPI on pages with text or drawings catches glyphs whose text layer lies (edited ToUnicode) and text drawn as outlines. Boxes guard drew are skipped. Values learned this late (from OCR of images and pages) are then swept over the text layer once more, including text that now lies under an image guard covered whole, so every copy of a value in the vault is removed.
9. Document cleanup: metadata, XMP, attachments, bookmarks, JavaScript, open actions, names tree, structure tree, page labels, thumbnails, page actions. Saved as one new file with garbage collection and no encryption.
10. Self-check (fail closed): the output is read again with guard's pdfplumber/pypdf extractor (visible, hidden and covered text, metadata, old versions, attachments, annotations, fields) and scanned with the regex detectors and a sweep of every value already in the vault. Any hit raises `SanitizeError` and no file is returned. NER types (PERSON, ADDRESS) are left to the sweep: the model re-run on edited text makes new guesses that are not leaks.

### OCR engines (phase 24)

Every OCR call (scanned pages, page OCR of sanitised PDFs, images, the ID-card check, self-checks) goes through one engine chosen by `ocr_engine`:

| Value | Engine |
| --- | --- |
| `auto` (default) | Apple Vision on macOS when the `apple-ocr` extra is installed, otherwise Tesseract |
| `apple` | Apple Vision (`VNRecognizeTextRequest`, accurate level, language detected per image, language correction off); fails if unavailable instead of switching engines |
| `tesseract` | Tesseract (`eng+hin`), with the phase-23 steps (straightening, orientation check, second reading, comb strips) |

Apple Vision runs on the device (Neural Engine); nothing leaves the Mac. It reads tilted, rotated, blurred, noisy and small text that Tesseract misses (phase-24 comparison in `eval/results/robustness.md`), so with it the Tesseract-only repair steps are skipped. It returns lines with one confidence each; word boxes come from each word's character range. Language is detected per image: a fixed `en-US` + `hi-IN` list read Devanagari as Latin, and `hi-IN` first lost English on blurred text. Vision returns Cyrillic and Greek look-alikes inside Latin text (`АВСPE1234F`), so they are folded to Latin before detection. Vision's confidence stays at 1.0 even on misread tiny text, so a line counts as unsure (word confidence 0, otherwise 95) when it is under 12 px tall or its confidence is below 0.4; the low-OCR-confidence rule below then works unchanged. Comb fields still get their strip reading (Tesseract raw-line mode), whatever the engine. Tesseract is kept for other systems and as the fallback.

### Images (v2, phases 16-17)

Standalone JPG and PNG uploads get the same treatment as images inside PDFs, and are returned in the same format.

1. ID-card check first ([ID-card detection](#id-card-detection)): a detected government ID is covered whole as `[ID CARD]`. An image with a face, a QR code or little text that is not detected gets a second OCR pass for this check (grey, contrast-stretched, upscaled to 1600 px, sparse-text mode): photos of cards lose their titles to the guilloche background in the first pass.
   Transparent images are read as a viewer shows them (over white): text or a QR code drawn only in the alpha channel is otherwise invisible to guard. A PNG keeps its alpha channel, but its colour channels are replaced by that flattened view, so an app that ignores alpha sees exactly the pixels guard checked.
2. QR codes become `[QR]`; faces (YuNet) `[FACE]`. A QR code that is found but not decoded is covered only if a second detector (OpenCV's ArUco-based one) also finds it: the first detector alone boxed seals and guilloche patterns.
3. OCR words are masked like text; each value becomes a solid box with its placeholder (`<PHONE_1>`). Never blur or pixelation: both can be reversed. OCR is made robust first (phase 23, `eval/results/robustness.md`): tilted text (a phone photo, a skewed scan, up to 45 degrees) is straightened before reading and the word boxes mapped back; text on its side or upside down is turned upright by Tesseract's orientation check when the first reading is poor; a second reading of a cleaned copy (denoised, contrast stretched, upscaled, sparse mode) adds lines the first pass missed or read differently. Words inside a QR code or face box are ignored (covered anyway). Forms with letters written one per box (comb fields) defeat plain OCR: when an image has 8 or more short box sides, each row of boxes is found, its rules are removed (only straight runs longer than 1.5 letter heights), and the row is read again on its own (upscaled, English letters and digits only, raw-line mode `--psm 13`); those words replace the first pass inside the row.
4. Label rule: after a label such as "Name:", "Phone:", "Email:", "DOB:" or "Address:" (list in `sanitize/common.py`, a separator is needed except after S/O, D/O, W/O, C/O; in labels of two or more words one word may be off by OCR, 1 letter in 4-letter words and 2 in longer ones, "Date of beth:"; dots inside a label word are ignored, "DO.B:"), the rest of the line up to the next label is covered even if detection missed the value. When OCR put the value on a line of its own, the words to the label's right on the same row are taken. Words detection already covered are left to it; the rest get a typed placeholder (`<PERSON_1>`, `<DOB_1>`) stored in the vault, so the reply restores.
5. Low OCR confidence (handwriting, tiny or blurry text): when at least 3 words are below confidence 60 (Tesseract's scale; with Apple Vision, see [OCR engines](#ocr-engines-phase-24)) and they make up at least 15% of the words, the whole image is covered (`[IMAGE]`). Text too small for OCR to return any words is not caught.
6. A new file is written from the pixels: EXIF, GPS, XMP, comments, PNG text chunks and the embedded thumbnail (a small copy of the original) are dropped. EXIF orientation is applied first, so boxes land where a viewer shows the text. The ICC colour profile is kept.
7. Self-check: OCR the output and scan it, check for metadata, QR codes, an ID card and faces; any hit raises `SanitizeError` (fail closed). A QR code found but not decodable is ignored only where it overlaps a box guard drew.

`guard.sanitize.sanitize_image(guard, "x.jpg")` or `guard redact x.jpg`. Core install only (Pillow, OpenCV, Tesseract): no PyMuPDF. Steps 4-5 also apply to images inside PDFs, never to the PDF text layer. `SanitizeOptions(label_rule=False, low_conf_fallback=False)` switches them off.

Placeholders are drawn with guard's own embedded Helvetica under a random resource name: a page font named `helv` with a false ToUnicode map would otherwise garble them. Restore works with the same `session` (`guard.check_reply(text, session=result.session)`). Results hold counts only.

## Components

| Component | Job |
| --- | --- |
| `core/` | `Rail` interface and `RailResult`, pipeline (runs rails from config, fails closed, monitor mode), YAML config with zero-config defaults, events, receipt |
| `detect/` | Regex patterns, validators (Verhoeff, Luhn, PAN/GSTIN shape), NER model wrapper |
| `masking/` | Placeholder generator, `Vault` interface (`MemoryVault` now, `RedisVault` later), restore |
| `extract/` | PDF, DOCX, image, OCR, QR, EXIF; ID-card scoring and templates (`idcard.py`, `id_templates/`) |
| `sanitize/` | Sanitised copy of a PDF or image: in-place redaction (PyMuPDF), image checks (OCR boxes, QR, YuNet faces), self-check |
| `llm/` | Adapters for OpenAI, Anthropic, Gemini; `SentFile` and `complete_file` for `send="file"` |
| `sdk.py` | `Guard().chat()`, `chat_with_document()`, `wrap()`, `mask()`, `restore()` |
| `cli.py` | `guard scan`, `guard mask`, `guard explain`, `guard redact`, `guard ask`, `guard demo` |

```
src/guard/
  core/       rail.py, pipeline.py, config.py, events.py, receipt.py
  detect/     patterns.py, validators.py, ner.py
  masking/    placeholder.py, vault.py, restore.py
  extract/    pdf.py, docx.py, image.py, idcard.py, id_templates/
  sanitize/   pdf.py, images.py
  llm/        openai.py, anthropic.py, gemini.py
  sdk.py
  cli.py
eval/         data/, run_eval.py, baselines.py
tests/
```

## Rails

Every check is a `Rail` that returns a `RailResult` with an action: `mask`, `block`, `allow` or `warn`. The pipeline runs rails in the order set in config.

| Rail | Side | v1 |
| --- | --- | --- |
| PII | input | yes |
| Output leak | output | yes |
| Prompt injection | input | `full` mode: rules (block) + classifier (warn); in documents: warn |
| Toxicity | input and output | deferred |
| Topic policy | input | deferred |

New rails plug in without pipeline changes: `guard.register(MyRail())`, or a package entry point:

```toml
[project.entry-points."guard.rails"]
employee_id = "acme_rails:EmployeeIdRail"
```

## Detection

| Pass | Catches | How | Cost |
| --- | --- | --- | --- |
| Regex + validators | Aadhaar (Verhoeff), PAN, GSTIN, IFSC, UPI, phone (+91 and bare 10-digit starting 6 to 9), email, vehicle number, card (Luhn) | Patterns plus nearby context words | Microseconds |
| NER model | Names, addresses | Small quantized ONNX model on CPU, chunks in batches | About 100 to 300 MB RAM, free, local |

Modes: `lite` (regex only, the default), `standard` (+NER), `full` (+injection classifier). A model downloads only when its rail is on.

**Names and addresses (standard mode).** The NER rail runs Chitragupta through the standard `transformers` pipeline and keeps only PERSON and ADDRESS. Address rules (`detect/address.py`) then grow each address over neighbouring address words and attach PIN codes; a PIN code the model tags alone, or any PIN code found by pattern, becomes an address only when address words and an address keyword or city precede it (one line break may be crossed: an address can wrap before its PIN). The pattern anchor exists because the model's confidence in the same address changes with where it falls in a long document's windows. Person spans made only of Hinglish words ("Isko", "janamdin") are dropped.

**Hindi scope.** Limited to three things: names and addresses in Devanagari and Roman-script Hinglish; `eng+hin` OCR; gendered person placeholders so Hindi verbs agree. Frozen in v2: kept as is, no new Hindi work. Hinglish stays.

## ID-card detection

v2, phases 12-15 (first 5 types) and 21 (more types). Replaces the marker-word count in `id_card_reason()`; its callers stay unchanged.

Regex and validators **collect evidence**; a weighted score **decides**. Templates are YAML data files in `src/guard/extract/id_templates/`, one per document, extending a shared base.

| Evidence | Examples | Strength |
| --- | --- | --- |
| Validated ID number | Aadhaar (Verhoeff), passport MRZ (ICAO check digits) | Strong |
| Exact title, issuer | "Permanent Account Number Card", "Election Commission of India" | Strong |
| Structured ID number | PAN structure, DL state code and year, EPIC shape | Medium (weak kind) |
| Labelled field with a value of the right shape | "DOB: 12/03/1990", "Gender: Female" | Weak, each |
| Visual | one small face, card shape (ID-1 about 1.59, passport page about 1.42), ID QR payload | Weak to strong |
| Negative | invoice, receipt, application form, a UPI or URL QR code | Lowers the score |

Rules:

- At least 2 kinds of evidence, one of them strong (title, issuer or validated ID number). A QR code, a face, a bare number or "Government" alone never decides.
- A generic QR code is never sufficient on its own. A recognised Aadhaar QR payload (old XML or the secure QR's long number) is strong evidence and decisive on its own, equivalent to a validated identifier.
- The 600-character OCR limit applies only to weak, card-like evidence: on longer text weak evidence is dropped, while strong evidence still counts, so full-page documents such as e-Aadhaar are detected.
- One number counts once, even if several ID formats match it.
- Negatives cancel only weak evidence, never a validated ID number with its title.
- Keywords match fuzzily: 1 wrong character in short words, 2 in long words, whole words only.
- Bands: low = normal image (its PII words are still boxed); medium or high = government ID, **blocked whole**.
- Each number format cites an official source (`source:`). An unverified format is marked `verified: false` and counts only after its label.
- Weights and thresholds are tuned on synthetic SPECIMEN cards (blur levels 0-3) and a negative set; the chosen values are recorded in `eval/results/idcard.md`.

First types: Aadhaar (front, back, e-Aadhaar), PAN, Passport, Driving Licence, Voter ID. Phase 21 added transgender ID, Jan Aadhaar, ECHS, CGHS, Central PPO, certificate of identity, and a generic government ID.

- The generic government ID is a fallback (`priority: -10`, medium 8). Its `requires` key demands an issuer, a card word, a face and 2 labelled fields together; an unknown face count (text flow) counts as missing, so it fires only in the sanitisers. Any specific template that detects the image wins over it.
- Template keys `requires: {kinds: [...], fields: n}` and `negatives_add: [...]` (added to the base negatives) are available to every template.

## Placeholders and restore

- Typed and consistent per session or document: `<PERSON_F_1>`, `<PERSON_M_1>`, `<AADHAAR_1>`, `<UPI_1>`.
- Same normalized value maps to the same placeholder everywhere (page 3, page 90, metadata).
- Restore tolerates LLM changes: `PAN_1`, `pan 1`, `[PAN_1]`, `PAN-1`, `PAN1`, `PAN_1's`, markdown-escaped `PAN\_1`, and `Person 1` for `<PERSON_F_1>` when only one person has that number. Unknown or expired placeholders stay in place and are reported as misses (`restore_miss` event).
- Restore never puts a value inside a link or image address (`https://...`, a markdown `](...)` target, `src=`/`href=`); those placeholders stay and are counted as `withheld_in_links`. A bare spaced form used as a heading ("Email 1:") is left alone.
- Text in the user's message that already looks like a placeholder is not reused: new placeholders skip those names.
- Known-value sweep: once a value is found, every other copy of it is masked too, in any spelling, including copies in later messages of the same session.
- A blocked request raises `GuardBlocked`; its message carries reasons only, never the text.

## Sessions

`mask()`, `restore()` and `check_reply()` default to the session `"default"` (one user). `chat()`, `chat_with_document()`, `wrap()` and `@guarded` default to a fresh session per call, deleted afterwards: they re-send the whole history, so nothing is lost, and one user's reply can never restore another user's values. Pass `session=` to keep values across calls. A document prepared without a session gets its own session `doc:<hash>` holding only the file's values; each question copies them into a per-call session.

`wrap()` guards `messages.create`, `messages.count_tokens` and `beta.messages.create` (Anthropic), and `chat.completions.create` and `responses.create` (OpenAI). Any other endpoint raises `NotGuarded` instead of sending text raw; streaming is not supported yet. Message content may be dicts or SDK objects (`response.content`); unsupported block types raise.

## Public API (planned)

```python
from guard import Guard

guard = Guard()  # zero-config India defaults
reply = guard.chat(messages=[...], llm=Anthropic(), model="claude-sonnet-5-5")
reply.text, reply.receipt

client = Guard().wrap(OpenAI())  # existing code unchanged
safe = guard.mask(text, session="u42")  # MaskResult: .text, .receipt, .placeholders
final = guard.restore(answer, session="u42")  # RestoreResult: .text, .restored, .misses
guard.chat_with_document("loan.pdf", question="...", llm=..., model=...)
guard.on("mask", fn)
guard.on("block", fn)  # event hooks
```

Optional `guard.yaml`:

```yaml
mode: standard
rails:
  pii:
    actions: {AADHAAR: mask, PAN: mask, PERSON: mask, CARD: block}
  output_leak: {action: mask}
vault: {ttl_minutes: 30}
workers: 4
```

Built in from day one: zero-config defaults, monitor mode (log only, change nothing), `allow` list for false positives, light default install with no PyTorch.

## Scalability

Requests are independent, regex is cheap and models run only where needed, so throughput grows by adding server copies. Three choices keep that path open: the vault is behind an interface (Redis later), heavy models stay optional, and large files go to a background job queue.
