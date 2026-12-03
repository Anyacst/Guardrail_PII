# Decisions

Important design decisions and the reasons for them. Newest first. Add new decisions at the top.

| Date | Decision | Reason |
| --- | --- | --- |
| 2026-12-03 | Docs split into architecture, development, decisions and progress files | Keeps design, setup, reasoning and status separate and easy to update |
| 2026-12-03 | Name: `guard` (import name). Publish as `guard-pii` if needed | `guard`, `guardrail` and `guardrails` are taken on PyPI |
| 2026-12-03 | Toxicity rail deferred | Weakest and most crowded part; time goes to PII instead |
| 2026-12-03 | Prompt-injection rail optional, after the core | Core project is the PII flow: extract, mask, restore |
| 2026-12-03 | Large documents: whole masked document in a long-context LLM, with prompt caching | RAG fails on whole-document questions (summaries, counts, cross-page facts). RAG, map-reduce and verified citations come later. |
| 2026-12-03 | Never forward the original file; send extracted, masked text only | One missed hidden layer in a forwarded PDF would leak everything |
| 2026-12-03 | Block detected ID-card images whole | OCR can miss photos, signatures and QR payloads |
| 2026-12-03 | Hindi scope limited to name/address detection, `eng+hin` OCR and gendered placeholders | Names and addresses depend on language; ID numbers do not. Main difference from English-only tools. |
| 2026-12-03 | Typed placeholders (`<PERSON_F_1>`) over fake values | Reliable restore; gender tag keeps Hindi grammar correct; no risk of real-looking IDs |
| 2026-12-03 | Python SDK first, HTTP gateway later | Fastest to build and test; gateway is a thin layer on top |
| 2026-12-03 | Regex fast path first, small local models only where needed | Regex is free and instant; models are 10 to 100 times slower and only needed for names and addresses |
| 2026-12-03 | Models are small quantized ONNX classifiers on CPU, not LLMs | No cost to the user, runs offline, about 100 to 300 MB each |
| 2026-12-03 | Pipeline fails closed | A guard that silently fails open sends unmasked data |
| 2026-12-03 | Vault behind an interface (`MemoryVault` now, `RedisVault` later) | Lets the service scale out without code changes |
| 2026-12-03 | `workers: 4`, NER model in one process | Measured on the M1: 4 workers give 3.7 times speed-up, 8 add little; 8 GB RAM cannot hold a model copy per worker |
| 2026-12-03 | Python 3.12 via uv | System 3.15 may lack ML library wheels |
| 2026-12-03 | pypdf and pdfplumber, not PyMuPDF | PyMuPDF is AGPL |
| 2026-12-03 | WeasyPrint for Devanagari test PDFs | reportlab renders Hindi matras wrong |
| 2026-12-03 | Synthetic test data only | Real Aadhaar or PAN scans are personal data |
| 2026-12-03 | Recall is the main metric | A missed Aadhaar is a leak; an extra mask only costs a little answer quality |
| 2026-12-03 | Position as an integrated India-first PII guardrail, not "the first" | MaskFlow, kavach-pii, Presidio and LLM Guard already do parts of this |
| 2026-12-03 | Started from scratch; earlier repo (swastikxojha/PII-Redaction-Tools) not reused | It was DOCX-only and English-only, with no vault, restore or LLM layer |
