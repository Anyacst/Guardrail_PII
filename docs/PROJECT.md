# guard — India-first PII Guardrail for LLMs

Project documentation · 3 Dec 2026

Live version: https://claude.ai/artifact/Usy3wkZidzo1kaHRQerUWY

| File | Contents |
| --- | --- |
| [architecture.md](architecture.md) | How the whole system works: flows, components, rails, detection, API |
| [development.md](development.md) | Setup, commands, libraries, test data, hardware settings |
| [decisions.md](decisions.md) | Design decisions and reasons |
| [progress.md](progress.md) | Phase status, what is done, open questions |

## Overview

**guard** is a Python library that sits between an application and any LLM (GPT, Claude, Gemini). It finds Indian personal data in prompts and files, sends the LLM only cleaned text with typed placeholders (or, if the user opts in, a sanitised copy of the file), and puts the real values back into the reply. The LLM provider never sees real personal data, and the user still gets a personalised answer.

It is built as a college major project, so a working demo, measured accuracy and a clear architecture come first. Production infrastructure comes later.

| Step | Text |
| --- | --- |
| User types | Mera naam Priya Sharma hai, Aadhaar 2345 6789 0123, UPI priya@okhdfc. Refund nahi aaya, complaint likh do. |
| LLM receives | Mera naam `<PERSON_F_1>` hai, Aadhaar `<AADHAAR_1>`, UPI `<UPI_1>`. Refund nahi aaya, complaint likh do. |
| LLM replies | Dear Sir, I, `<PERSON_F_1>` (UPI: `<UPI_1>`), have not received my refund... |
| User sees | Dear Sir, I, Priya Sharma (UPI: priya@okhdfc), have not received my refund... |

## Problem and motivation

Indian users and companies send personal data to foreign LLM APIs every day, and most guardrails cannot see it. Support chats, KYC files and loan documents carry Aadhaar, PAN, UPI IDs and names. These go straight into prompts and into provider logs.

- **Indian identifiers.** Most guardrails are built for US data such as SSNs and US phone formats. UPI, GSTIN and IFSC are often missed.
- **Language.** Indian users write in Hinglish and Devanagari. An English-only detector misses "Mera naam Priya Sharma hai" and "मेरा नाम प्रिया शर्मा है".
- **Useful answers.** One-way redaction to [REDACTED] breaks the LLM's reply. Consistent placeholders that are restored afterwards keep the answer personal.
- **Regulation.** The Digital Personal Data Protection (DPDP) Act 2023 and the DPDP Rules 2025 name masking and virtual tokens as security safeguards. Core duties apply from about May 2027.

## Related work and gaps

Indian PII masking with restore already exists in several open-source tools, so guard does not claim to be first. Its contribution is strong Hinglish and Devanagari detection, hidden-data extraction from files, and a measured comparison against these tools. Capability claims below come from each project's own README and are not independently verified.

| Project | What it does | Gap for guard to fill |
| --- | --- | --- |
| [MaskFlow](https://github.com/maskflow/maskflow) | 17 Indian ID types, Aadhaar Verhoeff check, UPI handles checked against NPCI list, reversible masking, LiteLLM guardrail | Focus is ID numbers, not Hinglish names and addresses |
| [kavach-pii](https://pypi.org/project/kavach-pii/) | Masks Indian PII with placeholders and restores after the LLM | Rule-based, deterministic |
| [bharat-pii](https://pypi.org/project/bharat-pii/) | Regex for PAN, Aadhaar, UPI, IFSC (v0.1.2) | Early stage |
| [Chitragupta](https://huggingface.co/LatentAILabs/chitragupta-pii-indic) | NER model: 18 PII types, 13 languages plus Hinglish | A model, not a pipeline; candidate component for guard |
| [Microsoft Presidio](https://microsoft.github.io/presidio/supported_entities) | IN_AADHAAR, IN_PAN, IN_VEHICLE_REGISTRATION, IN_VOTER recognizers | Misses UPI, IFSC, GSTIN; English NER |
| [LLM Guard](https://protectai.github.io/llm-guard/input_scanners/anonymize) | Anonymize and Deanonymize with a vault | Detection is English-only |

**Gaps guard targets:**

1. Names and addresses in Roman-script Hinglish and in Devanagari, not just ID numbers.
2. Hidden personal data inside PDFs and images: metadata, text under black boxes, old versions, QR codes.
3. Placeholders that keep Hindi grammar correct, such as `<PERSON_F_1>`.
4. One benchmark across English, Hinglish and Devanagari, with existing tools as baselines.

## Scope and features

Version 1 does one job well: extract PII from prompts and files, send cleaned text, and restore the real values. Everything else waits until that core works and is measured.

**In v1**

| Feature | What it does |
| --- | --- |
| Detect | Indian IDs, phones, email, cards, names, addresses and dates of birth in English, Hinglish and Devanagari |
| Mask | Typed placeholders, consistent for the whole session or document (`<PERSON_F_1>`, `<AADHAAR_1>`) |
| Vault | Stores placeholder-to-value mapping per session, with a time limit; in memory for v1 |
| Restore | Puts real values back, tolerating changed placeholders ("Person 1", "PERSON_1's"); flags misses |
| Output leak check | Scans the reply for real PII that did not come from the user |
| Files | PDF and images, including hidden parts; whole masked document sent to a long-context LLM |
| Receipt | Per-request record of what was masked or blocked, as counts only |
| Policy | Per entity action in a YAML file: mask, block or allow |
| Monitor mode | Logs what would be masked without changing anything |

**Modes**

- `lite`: regex and validators only. A few MB, no models.
- `standard`: adds a small NER model for names and addresses.
- `full`: adds the optional prompt-injection classifier.

**In v2**

| Feature | What it does |
| --- | --- |
| Send modes | `text` (default): masked text only. `file` (opt-in): the sanitised PDF or image is sent, so the LLM can read tables, charts and layout |
| Sanitised files | Copy of the PDF or image with personal data removed in place: solid boxes with placeholders, never blur; metadata removed |
| Standalone images | JPG and PNG uploads sanitised the same way |
| ID-card detection | Per-document templates and an evidence score; any detected government ID is blocked whole |
| Hindi | Devanagari support kept as is, no new work; Hinglish stays |

**Deferred to later phases:** RAG, map-reduce and verified page citations for very large documents; toxicity rail; topic policy rail; HTTP gateway; Redis vault; streaming; more Indian languages. The prompt-injection rail is optional for v1 and built only after the core.

## Evaluation plan and test documents

guard is judged on precision, recall and F1 per entity type, in English, Hinglish and Devanagari, against Presidio and LLM Guard as baselines. Recall matters most: a missed Aadhaar is a leak, while an extra mask only costs a little answer quality.

**Metrics**

- Entity-level precision, recall and F1 per type and per language.
- Restore accuracy: share of placeholders correctly restored in LLM replies.
- Leak rate: share of real PII values that reached the LLM.
- Latency per request and per 100 pages, on the development laptop.

**Test documents.** All test data is synthetic; no real person's documents are used. Each document has a ground-truth file listing every PII value and its position.

| # | Document | Tests |
| --- | --- | --- |
| 1 | Loan application, English, 3 to 5 pages | Names, PAN, Aadhaar, phone, address, bank account, IFSC |
| 2 | KYC form, Hindi and English | Devanagari names and addresses, filled form fields |
| 3 | Bank statement, 10+ pages of tables | UPI IDs and account numbers in tables |
| 4 | Support chat export, Hinglish | "Mera naam..." style text |
| 5 | Hidden-data PDF | Metadata author, white text, text under a black box, comments, attachment, old version |
| 6 | Scanned copies of 1 and 2 (blur, tilt, noise) | OCR path |
| 7 | ID-card-style image with QR code | ID-card blocking, QR decoding |
| 8 | Large document, 150 to 200 pages | Speed, chunking, long-context flow |
| 9 | Clean document with no PII | False positives |

**Safety rules for synthetic data.** ID-card images are marked SPECIMEN / SYNTHETIC and carry no government emblem, UIDAI logo or real card layout. Aadhaar numbers pass the checksum but are never linked to a real name or address. Training and eval sets for the optional injection rail can reuse the published Hindi and Hinglish injection prompt dataset ([Nature, 2026](https://www.nature.com/articles/s41598-026-43883-0)).

## Limitations, risks and future work

No guardrail catches 100% of personal data; guard reports its measured recall and fails closed when a detector errors.

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Names that are also common words (Pooja, Kiran, Raja) | Missed or extra masks | NER model plus context; measure per entity |
| LLM rewrites a placeholder | Value not restored | Fuzzy restore; flag misses in the receipt |
| OCR misses blurry text, handwriting, signatures | Leak from scans | Block detected ID-card images whole |
| Context can identify someone without PII ("the only cardiologist in Shimla") | Re-identification | Out of scope for v1; stated openly |
| Vault holds real values | Sensitive store on the server | Time limit, encryption later, no raw values in logs |
| Masking is pseudonymisation, not anonymisation | Data is still personal data under DPDP | Documented; vault stays local |
| Random valid Aadhaar numbers in test data | Could match a real number | Never paired with names or addresses |
| `send: file` sends page images | Signatures (not detected), missed faces, handwriting or faint text can leave | Opt-in only, `text` is the default; whole image covered when OCR is unsure; receipt says images were sent |
| ID-card templates built from public descriptions | A card format not covered, or a number format that differs | Each format cites its source or is marked unverified; weighted evidence instead of one regex; measured on SPECIMEN cards |

**Future work**

- RAG, map-reduce and a router for very large documents, with verified page citations on masked text.
- Toxicity rail and topic policy rail.
- OpenAI-compatible HTTP gateway, Redis vault, streaming restore.
- More Indian languages: Tamil, Telugu, Bengali, Marathi.
- Agent and RAG guarding: tool-call arguments and retrieved documents.
- Presets, auto-patching, a Docker image and an online playground.
- Sanitised DOCX files and signature detection in images.
