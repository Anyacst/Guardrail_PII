# guard

**India-first PII guardrail for LLMs.** guard hides Indian personal data (Aadhaar, PAN, UPI, phone numbers, names, addresses and more) before your prompt or file reaches an LLM, and puts the real values back in the answer. The LLM provider never sees the real data; the user still gets a personal answer.

```
You type   : Mera naam Priya Sharma hai, Aadhaar 4918 2736 4507, UPI priya@okhdfc. Complaint likh do.
LLM sees   : Mera naam <PERSON_F_1> hai, Aadhaar <AADHAAR_1>, UPI <UPI_1>. Complaint likh do.
LLM writes : Dear Sir, I, <PERSON_F_1> (UPI <UPI_1>), have not received my refund...
You see    : Dear Sir, I, Priya Sharma (UPI priya@okhdfc), have not received my refund...
```

College major project. Status, results and design: see [docs/](docs/).

## What it does

- **Detects** Indian IDs with checksums (Aadhaar Verhoeff, card Luhn, PAN, GSTIN, IFSC, UPI, phone, email, vehicle number, bank account, date of birth) in English, Hinglish and Devanagari; names and addresses with a local model (`standard` mode).
- **Masks** with typed placeholders, the same value always gets the same placeholder; every copy of a found value is hidden.
- **Restores** the real values in the reply, even when the LLM changes `<PAN_1>` to `PAN_1` or `pan 1`.
- **Checks replies**: a real ID the LLM writes on its own becomes `[PHONE removed]`.
- **Files**: PDFs, Word (DOCX) and images, including hidden parts (metadata, white or hidden text, text under black boxes, old saved versions and tracked deletions, EXIF, QR codes). Only what a reader sees is sent. ID-card images are blocked.
- **Privacy receipt**: what was hidden, found and removed, as counts, never values.
- **Prompt injection** (`full` mode): known attack phrasings in English, Hinglish and Devanagari are blocked, even when disguised (`1gn0re`, `i g n o r e`); a classifier adds warnings.
- Runs locally. Fails closed: if a check crashes, the request is blocked.

## Install

```bash
uv sync                      # core: ID rules (lite mode)
uv sync --extra standard     # + names/addresses model (2.2 GB), also needed for "full" mode (+1.1 GB)
uv sync --extra anthropic    # or --extra openai: LLM clients
uv sync --extra demo         # Streamlit demo
```

OCR for scanned files needs Tesseract (`brew install tesseract`) and, for Hindi, the `hin` language pack; see [docs/development.md](docs/development.md).

## Quick start

```python
from guard import Guard
import anthropic

guard = Guard()  # lite: ID rules, no download
# guard = Guard({"mode": "standard"})             # + names and addresses

reply = guard.chat(
    [{"role": "user", "content": "Mera PAN ABCPE1234F hai, refund nahi aaya. Complaint likh do."}],
    llm=anthropic.Anthropic(),
)
print(reply.text)  # answer with real values
print(reply.receipt.to_text())  # privacy receipt

answer = guard.chat_with_document(
    "loan.pdf", "Summarise the loan history", llm=anthropic.Anthropic()
)
```

Other ways in: `guard.mask()` / `guard.restore()` around your own LLM call, `guard.wrap(client)` for existing Anthropic or OpenAI code, the `@guarded()` decorator, or any function `(messages, system) -> str` as the LLM.

## Command line

```bash
guard scan notes.txt --text        # privacy receipt for a file (txt, pdf, docx, image)
guard mask loan.pdf -o clean.txt   # masked copy, safe to paste into any AI tool
guard explain "PAN ABCPE1234F"     # what was detected and why (shows values: local use)
guard demo                         # Streamlit demo, works offline with a built-in demo AI
```

## Results (synthetic + hand-written test sets)

| System | F1 | Leak rate |
| --- | --- | --- |
| guard `standard` | 99.5% / 99.0% | 1.0% / 0% |
| guard `lite` | 93.2% / 91.3% | 12.8% / 14.3% |
| Microsoft Presidio (baseline) | 48.8% / 43.5% | 24.4% / 32.7% |

The same author wrote the detectors and the test sets, so these numbers are optimistic. Details and caveats: [docs/progress.md](docs/progress.md).

## Develop

```bash
uv run pytest                                   # tests (no network)
uv run ruff check .
uv run python eval/run_eval.py                  # accuracy
```

Docs: [architecture](docs/architecture.md) · [development](docs/development.md) · [decisions](docs/decisions.md) · [progress](docs/progress.md) · [overview](docs/PROJECT.md)

All test data in this repository is synthetic.
