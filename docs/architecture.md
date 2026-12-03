# Architecture

How guard works end to end. Design source of truth for the code. For reasons behind each choice, see [decisions.md](decisions.md).

## Core rule

Only masked text leaves the machine. The vault that maps placeholders to real values stays local.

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
3. Block detected ID-card images (Aadhaar, PAN) as a whole.
4. Chunk text: about 400 tokens, about 50 tokens overlap.
5. Detect: regex over the full text, NER over chunks in batches. Map hits back to page and position; merge duplicates from overlaps.
6. Mask the whole document with consistent placeholders; store the mapping in the vault; cache by file hash.
7. Send the full masked document plus the question to a long-context LLM, using prompt caching.
8. Leak check, restore, return the answer with its receipt.

The original file is never forwarded. Upload runs as a background job because OCR is slow; later questions reuse the cached masked text.

Only what a reader sees is sent: page text, OCR of scanned pages, filled form fields, comments and attachments. Metadata, white or tiny text, text under black boxes, older saved versions, EXIF and QR payloads are scanned and counted in the receipt's `document` section, never sent. ID-card images are replaced by a "removed" note.

```python
# or guard.submit_document(...) to prepare in the background
prepared = guard.prepare_document("loan.pdf", session="u42")
answer = guard.chat_with_document(prepared, "Summarise the loan history", llm=Anthropic())
answer.text, answer.receipt.to_dict()["document"]
```

## Components

| Component | Job |
| --- | --- |
| `core/` | `Rail` interface and `RailResult`, pipeline (runs rails from config, fails closed, monitor mode), YAML config with zero-config defaults, events, receipt |
| `detect/` | Regex patterns, validators (Verhoeff, Luhn, PAN/GSTIN shape), NER model wrapper |
| `masking/` | Placeholder generator, `Vault` interface (`MemoryVault` now, `RedisVault` later), restore |
| `extract/` | PDF, image, OCR, QR, EXIF, chunker |
| `llm/` | Adapters for OpenAI, Anthropic, Gemini |
| `sdk.py` | `Guard().chat()`, `chat_with_document()`, `wrap()`, `mask()`, `restore()` |
| `cli.py` | `guard scan`, `guard mask`, `guard demo` |

```
src/guard/
  core/       rail.py, pipeline.py, config.py, events.py, receipt.py
  detect/     patterns.py, validators.py, ner.py
  masking/    placeholder.py, vault.py, restore.py
  extract/    pdf.py, image.py, chunker.py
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

**Names and addresses (standard mode).** The NER rail runs Chitragupta through the standard `transformers` pipeline and keeps only PERSON and ADDRESS. Address rules (`detect/address.py`) then grow each address over neighbouring address words and attach PIN codes; a PIN code the model tags alone becomes an address only when address words precede it. Person spans made only of Hinglish words ("Isko", "janamdin") are dropped.

**Hindi scope.** Limited to three things: names and addresses in Devanagari and Roman-script Hinglish; `eng+hin` OCR; gendered person placeholders so Hindi verbs agree.

## Placeholders and restore

- Typed and consistent per session or document: `<PERSON_F_1>`, `<PERSON_M_1>`, `<AADHAAR_1>`, `<UPI_1>`.
- Same normalized value maps to the same placeholder everywhere (page 3, page 90, metadata).
- Restore tolerates LLM changes: `PAN_1`, `pan 1`, `[PAN_1]`, `PAN-1`, `PAN1`, `PAN_1's`. Unknown or expired placeholders stay in place and are reported as misses (`restore_miss` event).
- Known-value sweep: once a value is found, every other copy of it is masked too, in any spelling, including copies in later messages of the same session.
- A blocked request raises `GuardBlocked`; its message carries reasons only, never the text.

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
