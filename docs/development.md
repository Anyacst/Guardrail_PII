# Development

How to set up, run and develop guard. Setup, test and lint commands work now. `eval`, CLI and demo commands arrive in later phases.

## Requirements

| Tool | Version / note |
| --- | --- |
| Python | 3.12 through `uv`. The system `python3` is 3.15 and may lack wheels for onnxruntime and transformers. |
| uv | Installed at `~/.local/bin/uv` |
| git | Installed |
| Tesseract | Installed (`/opt/homebrew/bin/tesseract`); Hindi pack in `models/tessdata/` |
| poppler (`pdftoppm`) | Installed; used to render PDFs to images for scanned test docs |

## Setup

```bash
# run from the repository root
uv python install 3.12
uv sync --all-extras          # everything (what the tests expect)
uv sync                       # core only (lite mode)
uv sync --extra standard      # + names/addresses model libraries (transformers, torch)
uv sync --extra full          # + injection classifier (extra added in Phase 9)
uv sync --extra sanitize      # + PyMuPDF (AGPL) for sanitised PDFs (`guard redact`)
uv sync --extra gemini        # + google-genai: Gemini adapter, send="file" (key: GEMINI_API_KEY)
uv sync --extra apple-ocr     # + Apple Vision OCR on macOS (pyobjc); `ocr_engine: auto` then uses it

# Face detector for sanitised PDFs (OpenCV YuNet, 230 KB). Without it, images of 64 px or more
# are covered whole in sanitised PDFs.
mkdir -p models/yunet
curl -L -o models/yunet/face_detection_yunet_2023mar.onnx \
  https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx

# Names/addresses model (2.2 GB). Downloads automatically on first use in "standard" mode.
# If the Hugging Face download stalls, fetch it with resume into models/ (git-ignored):
mkdir -p models/chitragupta-pii-indic && cd models/chitragupta-pii-indic
for f in config.json tokenizer.json tokenizer_config.json model.safetensors; do
  curl -L -C - -o $f https://huggingface.co/LatentAILabs/chitragupta-pii-indic/resolve/main/$f
done; cd -
# then: Guard({"mode": "standard", "ner_model": "models/chitragupta-pii-indic"})
# Injection classifier (1.1 GB, "full" mode): same steps with raj625/llm-firewall-xlmr
# (files: config.json tokenizer.json tokenizer_config.json model.safetensors) into models/llm-firewall-xlmr

# OCR language packs, kept in the project (git-ignored), not in Homebrew's folder
mkdir -p models/tessdata
cp /opt/homebrew/share/tessdata/{eng,osd}.traineddata models/tessdata/
curl -L -o models/tessdata/hin.traineddata \
  https://github.com/tesseract-ocr/tessdata/raw/main/hin.traineddata
# then: Guard({"tessdata_dir": "models/tessdata"})

# Rebuild image test fixtures (needs Google Chrome):
uv run python tests/fixtures/make_fixtures.py
```

## Everyday commands

```bash
uv run pytest                                        # all tests
uv run pytest tests/path/test_file.py::test_name     # one test
uv run ruff check .                                  # lint
uv run ruff format .                                 # format
uv run python eval/generate.py                       # rebuild synthetic set (450, seed 7)
uv run python eval/handwritten.py                    # rebuild hand-written set (50)
uv run python eval/run_eval.py                       # score guard (lite)
uv run --group eval --extra standard python eval/run_eval.py --mode lite standard --baseline presidio
uv run python eval/injection.py && uv run --extra standard python eval/run_injection.py   # injection
uv run guard scan notes.txt                          # CLI: counts of PII found
uv run guard mask notes.txt -o clean.txt             # CLI: masked copy (- = stdin)
uv run python scripts/live_chat.py                   # one real, billed Anthropic call
uv run python eval/run_file_mode.py [--live]         # send="file": 200-page sanitise time; --live asks Gemini
uv run guard ask loan.pdf "Total EMI?" --send file   # ask an LLM (default Gemini; key from GEMINI_API_KEY)
uv run guard demo                                    # Streamlit demo (http://localhost:8501)
GUARD_DEMO_MODE=lite uv run guard demo               # demo without the names model
uv run guard explain "PAN ABCPE1234F"                # what was detected and why
```

## Work loop (every phase)

1. Write the code and its tests.
2. Run the tests and the eval; record the numbers in [progress.md](progress.md).
3. Review and try it.
4. Commit to git (ask first).
5. Update [progress.md](progress.md), then move to the next phase.

## Libraries

| Area | Use | Avoid |
| --- | --- | --- |
| Config, results | pydantic, PyYAML | |
| Models | transformers, onnxruntime (quantized, CPU) | PyTorch in the default install |
| PDF | pypdf, pdfplumber (pypdfium2 for rendering); PyMuPDF only in `sanitize/` (optional extra) | PyMuPDF anywhere else (AGPL) |
| OCR, QR | pytesseract (`eng+hin`), OpenCV QR detector | pyzbar (needs a system library) |
| Test document generation | reportlab + pypdf (PDFs), Chrome headless (Devanagari images), qrcode, Pillow | reportlab or Pillow for Hindi text (no shaping) |
| LLM providers | anthropic, openai, google-genai (`generate_content`, Files API) | Gemini Interactions API (stores conversations by default) |
| Demo | Streamlit | |
| Later | FastAPI, Redis | |

## Test data

- Synthetic only. No real person's documents.
- ID-card images: marked SPECIMEN / SYNTHETIC, no government emblem, no UIDAI logo, no real card layout.
- Aadhaar numbers pass the checksum but are never paired with names or addresses.
- Every test document has a ground-truth file listing each PII value and its position.

Planned test documents: loan application (English), KYC form (Hindi + English), bank statement (tables), Hinglish support chat, hidden-data PDF, scanned copies, ID-card-style image with QR, 150 to 200 page document, clean document with no PII.

## Hardware settings

Dev laptop: Apple M1, 8 cores (4 performance + 4 efficiency), 8 GB RAM.

- Default `workers: 4`. Measured: 1 worker 3.97 s, 4 workers 1.08 s, 8 workers 0.88 s on a 32-task regex job.
- Load the NER model in one process and send it batches. Copying it into 4 workers uses about 1.2 GB and can cause swapping.
- GPU via the ONNX CoreML provider is optional.
