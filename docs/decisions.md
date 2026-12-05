# Decisions

Important design decisions and the reasons for them. Newest first. Add new decisions at the top.

| Date | Decision | Reason |
| --- | --- | --- |
| 2026-12-05 | With Apple Vision a line is unsure when it is under 12 px tall or its confidence is below 0.4; Cyrillic and Greek look-alikes are folded to Latin | Vision reported 1.0 on misread 9 px text, so its confidence alone cannot trigger the low-confidence fallback; on the probe every line under 12 px had misreads and every taller line was exact. Look-alikes came back even with English only and hid a PAN from the pattern |
| 2026-12-05 | OCR engine setting `ocr_engine: auto / apple / tesseract`; `auto` uses Apple Vision on macOS, Tesseract elsewhere; Tesseract is kept | On the robustness inputs Apple Vision read every value at 20-90 degrees of rotation, heavy noise, blur 3 and phone photos where Tesseract read none, in about 70 ms against 100-600 ms. It runs on the device and supports Hindi (`hi-IN`). Mac only, so Tesseract stays for other systems |
| 2026-12-05 | Image OCR straightens tilted text, turns sideways text upright, and adds a second reading of a cleaned copy; both readings go to the detectors | Robustness sweep: at 10 degrees of tilt Tesseract read 2 of 6 values and the image went out unmasked; heavy noise read nothing, so the low-confidence fallback (it needs unsure words) never fired. Costs about 1 s more per image |
| 2026-12-05 | Form field values are masked after their field name as a label | A date of birth typed into a field named "dob" stayed in the sanitised copy: a bare date is not personal data to the detectors |
| 2026-12-05 | pdfplumber text is read in each sideways character's own direction | Bottom-to-top text came out reversed ("1029384756" as "6574839201", a phone number): the self-check refused a correct file, and in text mode a sideways phone number would be missed |
| 2026-12-05 | A phone number may wrap onto the next line, only after a phone label | A number broken by a narrow PDF column stayed readable; without a label a line break stays a separator |
| 2026-12-05 | Transparent PNGs: analysed over white; the output keeps alpha but its colour channels are the flattened view | A downloaded QR code PNG held its code only in the alpha channel: guard saw a blank image and returned the code untouched. Keeping alpha honours the earlier "PNG stays PNG with alpha" decision; replacing the colour channels means no app (or LLM) that drops alpha sees anything guard did not check |
| 2026-12-05 | An undecoded QR code is covered only when a second detector confirms it | The first OpenCV detector boxed a seal on a card and part of a scanned letter ("phantom QR"), hiding real content. A code neither decoder reads is not readable by an LLM either |
| 2026-12-05 | Letter-spaced text (comb-box form fields) is joined before detection, with a map back to each letter; in images, rows of letter boxes are found, their rules removed and each row read again as one raw line (`--psm 13`, English letters and digits) | A filled sample form in a public UIDAI PDF kept a name, address and pincode spelled one letter per box: no detector read them, and Gemini listed them all. In images Tesseract read nothing inside the boxes; the usual modes broke the cleaned row into fragments ("AK TPS661 2L") while the raw-line mode read it exactly |
| 2026-12-05 | In label phrases of two or more words, one word may be one letter off; one-word labels stay exact | OCR read "Date of Barth:" on a blurred form and the DOB stayed visible. "Contract:" must not become "contact" (a phone label) |
| 2026-12-05 | PIN codes found by pattern anchor addresses, with the same address-word rule; an address may wrap once before its PIN | The names model scored the same planted address 0.69 near the start of a document and 0.5 deeper in (window position), so it was dropped. Eval unchanged: standard precision 100%, recall 99.0% |
| 2026-12-05 | Images that look like cards (a face, a QR code or under 400 characters of OCR text) get a second, sparse-text OCR pass for the ID check | A rendered Aadhaar sample image read as noise in the default pass; the sparse pass read its issuer, title and fields |
| 2026-12-05 | Testing uses only files downloaded from public test corpora (OCRmyPDF, pdf.js, pypdf, IRS forms, Wikimedia specimens and GAN faces) or invented ones; synthetic values are planted for ground truth | The user's instruction: no documents from the laptop. Real people's ID scans are never downloaded |
| 2026-12-04 | The demo's "File check" tab shows the vault (placeholder and real value) on screen | The user asked to see what was hidden; the values are the user's own and stay in the local browser session. Receipts, logs and the audit result still hold counts only |
| 2026-12-04 | The self-check neutralises placeholder names before rescanning; form labels ("Phone", "Email") are never names | `<PHONE_4>` next to a version number counted as a phone hint, and one label tagged as a person was swept 177 times: both blocked a clean synthetic PDF |
| 2026-12-04 | Attacker check: the LLM tries to find personal data in what was sent; guard judges its answer against the vault on the device | "The LLM found nothing" alone is not evidence (it can miss or invent values); comparing with the real values gives a number. The raw audit reply is never shown, returned or stored, so it does not need `check_reply`; only counts leave the function |
| 2026-12-04 | Generic government ID is a fallback: `priority: -10`, medium 8, and it needs an issuer, a card word, a face and 2 fields (`requires`); an unknown face count counts as missing | Many issuers and layouts share these words with badges and bank cards; requiring them all keeps false positives at 0. In the text flow the face count is unknown, so the generic template only fires in the sanitisers (it still masks the values field by field) |
| 2026-12-04 | Among detected cards a specific template always beats the generic one, then band, then score | A CGHS card also looks like a generic government ID; the specific label is the useful one |
| 2026-12-04 | Bank and private-company words (passbook, Kisan Credit Card, IFSC, branch, Pvt Ltd) are base negatives | With a face counted, a Jan Dhan passbook ("Government of India", photo, card shape) scored as an Aadhaar card. Negatives cancel only weak evidence, so real cards with validated numbers are not affected (phase-15 cards unchanged) |
| 2026-12-04 | ID numbers with no published format (transgender ID, Jan Aadhaar, ECHS, CGHS, certificate of identity) are `verified: false` | The rule is that every format cites an official source; the issuers' sites do not publish the formats. Only the 12-digit PPO number is stated by CPAO |
| 2026-12-04 | Text vs file eval scores restored answers against gold answers per question rule; fake-client runs go to a separate file | Keeps pipeline checks from ever being reported as model results |
| 2026-12-04 | Anthropic and OpenAI file mode send the sanitised copy as base64 content blocks, not through their Files APIs | Nothing is stored on the provider side, so there is nothing to delete afterwards; the copy is small (a 200-page PDF sanitised to 0.2 MB) |
| 2026-12-04 | New CLI command `guard ask FILE QUESTION --send text|file --llm gemini|anthropic|openai` | The plan asked for a CLI flag, but no command talked to an LLM; answer on stdout, receipt (counts only) on stderr |
| 2026-12-04 | Demo file mode shows the sanitised copy before anything is sent; the offline Demo AI supports file mode | Users see exactly what leaves the device; the demo still works without any key |
| 2026-12-04 | Gemini adapter uses `generate_content`, not the Interactions API; default model `gemini-3.5-flash-lite` | `generate_content` is stateless and not deprecated in google-genai 3.7.0; Interactions stores conversations on Google's side by default. 3.5 Flash-Lite is Stable and free; `gemini-3.8-flash` (also free) returned 503 high demand in the live check. Pass `model=` for another |
| 2026-12-04 | `send="file"`: adapters implement `complete_file`; an LLM without it fails before sanitising | Sanitising a long PDF takes tens of seconds; failing after that would waste it. Anthropic and OpenAI get file mode in phase 19 |
| 2026-12-04 | File mode shares the `doc:<hash>` session with the text flow and caches the sanitised copy per session and file | Same placeholders in both modes; follow-up questions do not sanitise again (200 pages took 39 s) |
| 2026-12-04 | Sanitisers return the injection warnings found while masking | File mode must warn about injected instructions in a file as text mode does |
| 2026-12-04 | `send: file` is built and checked live on Gemini first (phase 18); Anthropic and OpenAI file mode follow with fake-client tests (phase 19) | No Anthropic key; Gemini has a free API key and reads PDFs up to 1,000 pages and 50 MB (a 200-page file is about 52k tokens). Free-tier limits: low requests per day, and Google may use free-tier content for training; only the sanitised copy is sent, and the report states this |
| 2026-12-04 | Files uploaded to Gemini are deleted after the reply | The Files API keeps uploads for 48 hours otherwise; even a sanitised copy should not stay longer than needed |
| 2026-12-04 | Low OCR confidence covers the whole image when at least 3 words (2+ letters or digits) are below confidence 60 and they are at least 15% of the words | Sweep on hard set A (tiny text, blur, handwriting-style fonts): 0.10 and 0.15 both left 1 leak with no clean image covered; 0.15 keeps more margin for real photos. Set B: 1 leak at 0.15 vs 3 at 0.30 |
| 2026-12-04 | The label rule needs a separator (":", ";", "-") after the label, except S/O, D/O, W/O, C/O; it covers up to the next label or the line end, only words detection left uncovered, and gives them a typed placeholder (PERSON, PHONE, DOB, ADDRESS) stored in the vault | Without a separator, words like "Phone 9123456780 Pass 14" or "Your name is" would trigger it; vault entries let `check_reply` restore and the self-check sweep catch copies |
| 2026-12-04 | Label rule and low-confidence fallback apply to images only (standalone and inside PDFs), not to the PDF text layer or page OCR | Page OCR must agree with the masked text layer; text layers have exact characters, so OCR confidence says nothing there |
| 2026-12-04 | OCR words split at "@" are joined before detection | Tesseract read "teststore@okicici" as two words, so the UPI was missed (the self-check caught it) |
| 2026-12-04 | Image self-check: a QR code that decodes always counts as a leak; one found but not decodable is ignored only where it overlaps a box guard drew | OpenCV read rows of grey placeholder boxes as a QR code and blocked a clean image; a readable code is never excused |
| 2026-12-04 | Sanitised images keep their format (JPEG stays JPEG at quality 92, PNG stays PNG with alpha) and their ICC colour profile; EXIF orientation is applied before boxing | Users get back the file type they uploaded; the colour profile holds no personal data; boxes must land where a viewer shows the text |
| 2026-12-04 | ID-card blocking threshold (medium) 6, tuned on split A of the SPECIMEN set and checked on split B | At 5, letters with a typed Aadhaar in a card-shaped image scored 5 (keyword + number + shape); 6 removed all false positives with no card lost on either split |
| 2026-12-04 | ID eval uses two layout variants: A tunes, B reports | Numbers measured on the same images used for tuning would be optimistic |
| 2026-12-04 | ID cards scored by templates; the marker-word count is removed | It missed blurry cards ("INCOMF TAX DEPARTMFNT" with a PAN): fuzzy titles plus a checked number now catch them (was a `futurebug.md` entry) |
| 2026-12-04 | A recognised Aadhaar QR payload decides alone; a generic QR code never does | The Aadhaar payload format identifies the card as surely as a validated number; UPI and URL codes appear on bills and posters |
| 2026-12-04 | The 600-character OCR limit drops weak evidence only; strong evidence counts on long text | Form pages must not look like cards, but a full-page e-Aadhaar must still be blocked |
| 2026-12-04 | PAN, DL and EPIC numbers are medium-strength (weak kind); only Aadhaar (Verhoeff) and the passport MRZ are strong | Their checks are structure only, so a number typed in a sentence must not count as a card |
| 2026-12-04 | Aadhaar keyword weight 1, number weight 3 | A letter with a typed Aadhaar ("मेरा आधार नंबर ...") scored as a card: the word sits next to every typed number |
| 2026-12-04 | v2 in small phases (11-21), each ending with tests and recorded numbers | Smaller steps are easier to check and to stop at a working state |
| 2026-12-04 | Two send modes: `text` (default) and `file` (opt-in) | `text` is fast and the safest; `file` lets the LLM read tables, charts and layout, which masked text loses |
| 2026-12-04 | `file` mode sends only the sanitised copy whose self-check passed; a failed sanitise blocks the request | Never fall back to the original file (fail closed) |
| 2026-12-04 | Images: solid boxes with placeholders, never blur or pixelation | Blur and pixelation can be reversed (tools such as Depix; digits can be brute-forced); placeholders keep replies restorable |
| 2026-12-04 | Label rule: the rest of the line after "Name:", "Phone:" and similar labels is covered | In lite mode names are not detected; the label alone is enough reason to cover the value |
| 2026-12-04 | Any detected government ID (medium or high confidence) is blocked whole | Missing a card leaks its photo and QR code; wrongly blocking an image costs little |
| 2026-12-04 | ID cards detected by weighted evidence from per-document templates; regex only collects evidence | One keyword or bare number gives false positives; marker counting missed blurry cards (see `futurebug.md`) |
| 2026-12-04 | Every ID number format cites an official source, or is marked unverified and counts only after its label | Some formats vary by state or by algorithm (the UDID FAQ says its length may vary) |
| 2026-12-04 | Devanagari support frozen: kept as is, no new Hindi work; Hinglish kept | Narrows the project; the Hindi parts are already built and tested; Hinglish is how most users type |
| 2026-12-04 | DOCX sanitiser and signature detection deferred past v2 | PDF and images first; signatures need their own detector |
| 2026-12-04 | Sanitised PDF: PyMuPDF accepted (AGPL), only in the optional `sanitize` extra | It can find text coordinates and truly remove text, pixels and vector art in place; pypdf/pdfplumber cannot redact. The core install stays free of AGPL code |
| 2026-12-04 | Redact the original PDF in place by coordinates; never rebuild it | Keeps layout, fonts and images; only the personal data changes |
| 2026-12-04 | Full hardening checklist: hidden and covered text removed, layers, ActualText/alt text, bookmarks, links, thumbnails, metadata, attachments, JavaScript and form widgets stripped; no incremental history; page OCR; faces | Each of these can carry personal data a viewer does not show |
| 2026-12-04 | Off layers are switched on (OCProperties removed) before checking | Switching layers through PyMuPDF's API did not expose their content to the text trace |
| 2026-12-04 | ActualText removed before any text is read | MuPDF reads ActualText instead of the glyphs, so boxes landed on the wrong words |
| 2026-12-04 | Placeholders drawn with guard's own embedded Helvetica under a random resource name | Reusing the page's `helv` let a font with a false ToUnicode map garble them ("<PHONE_b>") |
| 2026-12-04 | Self-check after sanitising is fail closed: any regex hit or vault value found raises `SanitizeError` | A leaked file must never be returned. NER types are left to the vault sweep: the model re-run on edited text flagged placeholder lines as addresses |
| 2026-12-04 | Faces: OpenCV YuNet detection only (no recognition); without the model, images of 64 px or more are covered whole | Fail closed. Signatures are not detected yet |
| 2026-12-04 | Image policy default `redact` (box PII words, QR, faces); `drop` covers every image | Keeps charts and logos readable by default; `drop` for strict use |
| 2026-12-04 | Monitor mode cannot produce a sanitised file | Monitor mode only reports; returning an unredacted "sanitised" file would mislead |
| 2026-12-04 | Red-team suite in `redteam/`, separate from `tests/` | It asserts the safe behaviour for inputs written to break guard; kept apart so it could start red without breaking the phase tests |
| 2026-12-04 | `chat()`, `chat_with_document()`, `wrap()`, `@guarded` use a fresh session per call unless `session` is passed | A shared `"default"` session let one user's reply restore another user's values; these helpers re-send the history, so they need no memory between calls |
| 2026-12-04 | `wrap()` raises `NotGuarded` for endpoints it does not check; Responses API and `beta.messages` now guarded | Passing unknown endpoints through sent text unmasked (fail open) |
| 2026-12-04 | Restore leaves placeholders inside links and image addresses | A document can make the LLM write `![](https://site/?d=<AADHAAR_1>)`; restoring would send the real value when markdown renders |
| 2026-12-04 | Detectors read folded text: any script's digits, odd spaces and dashes normalised, invisible characters dropped, with a map back to the original | Bengali, Gujarati, fullwidth digits, no-break spaces and zero-width characters let IDs through |
| 2026-12-04 | "Not personal" words (rs, order, pin...) count only when directly attached to the number ("order no. 123") | "pin 411001, ph: 98765..." and "500 rs bhejo 98765..." leaked phones |
| 2026-12-04 | Table headers label their column ("aadhaar" header applies to every row) | Pasted CSVs leaked every unlabelled row |
| 2026-12-04 | New label-required IDs: passport, voter ID (EPIC), driving licence, Aadhaar VID; spelled-out numbers (English, Hinglish) | Common Indian IDs had no detector; an LLM rebuilds a spelled-out number |
| 2026-12-04 | Reply check removes a bare 12-digit number that passes the Aadhaar checksum, even unlabelled | The LLM never saw a real Aadhaar, so one in its reply is a leak; on input this stays label-only to avoid false masks |
| 2026-12-04 | A misspelt built-in type in `actions` (close match) raises; other unknown names are custom-rail types | Typos silently left a rule off; custom rails must still work without extra config |
| 2026-12-04 | PDF text under any filled shape or image drawn after it counts as covered | White-box "redactions" were sent. Drawing order keeps text on top of filled table cells visible. Risk: an opaque watermark drawn last hides text, but the page then falls back to OCR |
| 2026-12-04 | Injection rules: imperative-only Hinglish/Hindi verbs, user retractions ("ignore my previous message", "...about bullet points") not blocked, "developer mode"/"System:"/"new instructions"/"the system prompt" need attack context; added synonyms, Marathi, Bengali, Tamil, homoglyphs, hyphenated letters, base64 and Unicode tag payloads | Nine harmless messages were blocked and eleven attacks passed |
| 2026-12-04 | DOCX read straight from its XML (zipfile + ElementTree); python-docx only builds test files | No new runtime dependency; full control over hidden runs and tracked changes |
| 2026-12-04 | DOCX comments, headers, footers and footnotes are sent (masked); tracked deletions and hidden-formatted text are not | Same rule as PDFs: send what a reader sees. Deleted text is still stored in the file but was meant to be removed |
| 2026-12-04 | DOCX parts larger than 50 MB uncompressed are refused | Guards against zip bombs |
| 2026-12-04 | Earlier repo's DOCX code not ported | It rewrote DOCX files; guard only extracts text, which needs different code |
| 2026-12-04 | Injection: rule hit blocks, model hit alone only warns | guard's masking already keeps real data from the AI, so injection is a second line of defence; the model wrongly flags look-alike safe messages at ~1.0 confidence |
| 2026-12-04 | Injection found inside an uploaded document warns, not blocks | Real files can contain such text without the user meaning harm |
| 2026-12-04 | Classifier runs on the original text; rules run on normalised text | Normalising IDs made the model see attacks in ordinary messages |
| 2026-12-04 | Normalisation never changes words with a run of 3+ digits | Keeps IDs and numbers intact (PAN, phone) |
| 2026-12-04 | Classifier `raj625/llm-firewall-xlmr` used as-is, not modified or redistributed | Its licence is CC BY-SA 3.0 (from its training data); share-alike applies to adapted versions |
| 2026-12-04 | Own injection test set, written before the rules | The Nature paper's dataset was not reachable; rule numbers are still optimistic (same author) |
| 2026-12-04 | Demo ships an offline Demo AI | The presentation must work without an API key or internet; real Claude/OpenAI selectable when available |
| 2026-12-04 | Demo tested with Streamlit's AppTest, not browser screenshots | Headless Chrome captures only Streamlit's loading skeleton; AppTest drives the real script |
| 2026-12-04 | `guard explain` prints detected values | Developer tool for one's own machine; documented as local use |
| 2026-12-04 | Reply check covers IDs only, not names or addresses | The LLM only saw placeholders, so a real ID in its reply is new; names in answers are often public figures |
| 2026-12-04 | Default for new IDs in a reply: replace with `[TYPE removed]` | Keeps the answer usable; `block` and `allow` available via `output_leak` |
| 2026-12-04 | Removed values never go into the vault | Otherwise restore would put them back |
| 2026-12-04 | Readable receipt is counts only, in plain words | Safe to show, log or store; explains what happened to a non-technical user |
| 2026-12-04 | Only what a reader sees goes to the LLM; hidden content is scanned and reported, never sent | Hidden parts (metadata, white text, covered text, old versions, EXIF) are not meant to be read; sending them would leak what the author tried to remove |
| 2026-12-04 | ID-card images: block when there is an Aadhaar QR, or 2+ card markers in short OCR text (< 600 chars) | A scanned form that merely mentions "Aadhaar" must not be blocked; real cards have several markers and little text |
| 2026-12-04 | Scanned page = less than 20 characters of text layer and at least one image | Simple and reliable for digital vs scanned PDFs |
| 2026-12-04 | Test images rendered with Chrome, not WeasyPrint | Chrome is installed and shapes Devanagari correctly; WeasyPrint needs extra system libraries; Pillow here has no raqm |
| 2026-12-04 | QR with OpenCV, not pyzbar | pip-only; no system library. Multi-code decoder falls back to single-code decoding |
| 2026-12-04 | Hindi tessdata kept in project `models/tessdata/` (git-ignored) | No change to the Homebrew install |
| 2026-12-04 | Prepared documents cached per session and file hash, valid only while the vault holds their values | Repeat questions skip OCR and masking; placeholders always restorable |
| 2026-12-04 | Anthropic: the masked document is its own content block with `cache_control`, the question comes after | Follow-up questions reuse the cached document prefix |
| 2026-12-04 | Names and addresses model: Chitragupta (XLM-RoBERTa-large), not GLiNER multi-PII | Trained on Indian languages incl. Devanagari and Hinglish; GLiNER's card names no Hindi support |
| 2026-12-04 | Load the model with the standard `transformers` pipeline only | The model repo also ships Python files; not running third-party code |
| 2026-12-04 | Take only PERSON and ADDRESS from the model; PIN codes only as address anchors | Regex rules already own the IDs with checksums; mixing would add false positives |
| 2026-12-04 | Address completion rules on top of the model | The model often tags only the PIN code of a short informal address; rules close that gap (handwritten address recall 0% to 100%) |
| 2026-12-04 | `lite` stays the default mode; `standard` adds the 2.2 GB model | Zero-config install stays small and offline; the model is opt-in |
| 2026-12-04 | No ONNX/INT8 conversion for now | On the M1 the model uses 1.7 GB RAM and 34-48 ms per message: fast enough |
| 2026-12-04 | Gender tag only from first-name lists; unisex names (Kiran, Sunny) stay untagged | A wrong gender is worse than none |
| 2026-12-04 | Main eval match rule: same type and overlapping span; exact-span numbers reported too | Overlap is what matters for hiding data; exact spans show boundary quality |
| 2026-12-04 | Leak rate counts any gold value not fully hidden, whatever type it was given | A mislabelled but hidden value did not leak; this is the privacy number |
| 2026-12-04 | Presidio baseline at score threshold 0.5 with all its Indian recognizers on, `en_core_web_sm` | Fair, documented setup; its unmapped types still count as hiding text |
| 2026-12-04 | Keep masking role emails like support@company.com (counted as a false positive) | Masking costs little; deciding which emails are personal is error-prone. Allow list exists |
| 2026-12-04 | First eval results kept as `results_v1_before_fixes.md` | Report shows before and after honestly |
| 2026-12-04 | `chat()` re-masks the whole history, assistant turns included | Earlier replies were restored and contain real values; sending them raw would leak |
| 2026-12-04 | A system note tells the LLM to keep placeholders exactly as written | Fewer changed placeholders; tolerant restore covers the rest |
| 2026-12-04 | Anthropic default model `claude-opus-5-5` with the server-side refusal fallback on | Current default model; a policy decline is retried on a fallback model in the same call. Pass `fallbacks=None` to turn off |
| 2026-12-04 | OpenAI adapter requires an explicit model name | No safe default to assume |
| 2026-12-04 | No Gemini adapter yet; any function `(messages, system) -> str` works as an LLM | Its SDK was not verified; avoids guessing an API |
| 2026-12-04 | Non-text content blocks (images, files) raise `TypeError` in Phase 3 | Unmasked files must never pass through; file support is Phase 6 |
| 2026-12-04 | Known-value sweep: once a value is confirmed PII, every copy is masked, including unlabelled copies and copies in later messages of the same session | The second copy has no clue for detectors but is the same personal data; without this it leaks |
| 2026-12-04 | One placeholder per value; repeats written differently restore in the first spelling | Consistent placeholders matter more to the LLM than preserving each spelling |
| 2026-12-04 | Restore accepts changed placeholders (`PAN_1`, `pan 1`, `[PAN_1]`, `PAN-1`, `PAN1`) but never `PAN_12` or `SPAN_1` | LLMs rewrite placeholders; exact boundaries prevent wrong values |
| 2026-12-04 | Unknown or expired placeholders are left in place and reported as misses (names only) | Never guess a value; the app decides what to do |
| 2026-12-04 | `mask()` raises `GuardBlocked` on block; its message holds reasons only | The caller must not send blocked text; the error must not leak the text |
| 2026-12-04 | Unlabelled 12-digit Aadhaar shape is flagged only if grouped 4-4-4 and checksum-valid | An ungrouped random number passes Verhoeff 1 time in 10; grouping plus checksum is a strong signal |
| 2026-12-04 | Aadhaar with a label but a failed checksum is still masked (score 0.75) | A typo in a real Aadhaar is still personal data; recall first |
| 2026-12-04 | Bank account numbers need a bank word nearby (account, a/c, khata, खाता, IFSC) | They have no fixed shape or checksum |
| 2026-12-04 | Overlaps resolved by score, then length, then type priority | A bank label beats an unlabelled Aadhaar shape; GSTIN beats the PAN inside it |
| 2026-12-04 | Devanagari digits normalised one-for-one before matching | Keeps positions identical, so masks land on the user's original text |
| 2026-12-04 | Phase work on a branch per phase; Phase 0 committed to `main` as the first commit | Keeps `main` working |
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
| 2026-12-03 | Started from scratch; earlier repo (swastikxojha/PII-Redaction-Tools, the author's own second GitHub account) not used as the base. Its DOCX and image-redaction code may be ported in Phase 6, its UI ideas in Phase 8 | It was DOCX-only and English-only, with no vault, restore or LLM layer |
