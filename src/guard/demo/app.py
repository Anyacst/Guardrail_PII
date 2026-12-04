"""guard demo: see what the AI receives, what it writes, and what you get back.

uv run --extra demo guard demo          # or: uv run streamlit run src/guard/demo/app.py
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import uuid
from pathlib import Path

import streamlit as st

from guard import Guard, GuardBlocked, LLMRefusal
from guard.demo.demo_ai import DemoAI
from guard.documents import prepare_file
from guard.extract.image import OcrConfig
from guard.llm.base import FileLimitError
from guard.llm.gemini_adapter import DEFAULT_MODEL as GEMINI_MODEL
from guard.sanitize import SanitizeError

ROOT = Path.cwd()
LOCAL_MODEL = ROOT / "models" / "chitragupta-pii-indic"
LOCAL_TESSDATA = ROOT / "models" / "tessdata"
LOCAL_INJECTION = ROOT / "models" / "llm-firewall-xlmr"

EXAMPLE = (
    "Mera naam Priya Sharma hai, Aadhaar 4918 2736 4507, PAN ABCPE1234F, UPI priya@okhdfc. "
    "Main Lajpat Nagar, Delhi 110024 mein rehti hoon. Refund 10 din se nahi aaya, "
    "bank ko complaint likh do."
)

COLOURS = {
    "PERSON": "#f6c28b",
    "ADDRESS": "#f6c28b",
    "PHONE": "#a8e6a3",
    "EMAIL": "#a8e6a3",
    "UPI": "#a8e6a3",
    "REMOVED": "#ff9b9b",
}
DEFAULT_COLOUR = "#9cc8ff"  # IDs
PH = re.compile(r"<([A-Z_]+?)_\d+>|\[([A-Z_]+) removed\]")


def mark(text: str, label: str) -> str:
    colour = COLOURS.get(
        label.split("_")[0] if label.startswith("PERSON") else label, DEFAULT_COLOUR
    )
    return (
        f'<mark style="background:{colour};padding:0 3px;border-radius:4px" '
        f'title="{label}">{html.escape(text)}</mark>'
    )


def highlight_spans(text: str, spans: list[tuple[int, int, str]]) -> str:
    out, pos = [], 0
    for s, e, label in sorted(spans):
        out += [html.escape(text[pos:s]), mark(text[s:e], label)]
        pos = e
    return "".join(out) + html.escape(text[pos:])


def highlight_placeholders(text: str) -> str:
    out, pos = [], 0
    for m in PH.finditer(text):
        label = m.group(1) or "REMOVED"
        out += [html.escape(text[pos : m.start()]), mark(m.group(0), label)]
        pos = m.end()
    return "".join(out) + html.escape(text[pos:])


def panel(title: str, body_html: str, caption: str = "") -> None:
    st.markdown(f"**{title}**")
    if caption:
        st.caption(caption)
    st.markdown(
        f'<div style="border:1px solid #ddd;border-radius:8px;padding:10px;'
        f'white-space:pre-wrap;min-height:160px;max-height:420px;overflow:auto">{body_html}</div>',
        unsafe_allow_html=True,
    )


@st.cache_resource(show_spinner="Starting guard (the names model loads once, about 15 s)...")
def get_guard(mode: str, output_leak: str, monitor: bool) -> Guard:
    cfg: dict = {"mode": mode, "output_leak": output_leak, "monitor": monitor}
    if LOCAL_TESSDATA.exists():
        cfg["tessdata_dir"] = str(LOCAL_TESSDATA)
    if mode in ("standard", "full") and (LOCAL_MODEL / "model.safetensors").exists():
        cfg["ner_model"] = str(LOCAL_MODEL)
    if mode == "full" and (LOCAL_INJECTION / "model.safetensors").exists():
        cfg["injection_model"] = str(LOCAL_INJECTION)
    g = Guard(cfg)
    if mode in ("standard", "full"):
        g.scan("warm up")  # load the model now, not on the first message
    return g


PROVIDERS = ["Demo AI (offline, no key)", "Gemini (Google)", "Anthropic (Claude)", "OpenAI"]
SEND_MODES = {"Masked text": "text", "Sanitised file": "file"}
PREVIEW_PAGES = 3


def make_llm(provider: str, simulate_leak: bool):
    if provider.startswith("Demo"):
        tessdata = str(LOCAL_TESSDATA) if LOCAL_TESSDATA.exists() else None
        return DemoAI(simulate_leak, OcrConfig(tessdata_dir=tessdata))
    if provider.startswith("Gemini"):
        from google import genai

        return genai.Client()
    if provider.startswith("Anthropic"):
        import anthropic

        return anthropic.Anthropic()
    import openai

    return openai.OpenAI()


def preview_pages(data: bytes, limit: int = PREVIEW_PAGES) -> list:
    """First pages of the sanitised PDF as images (pdfplumber, core install: no PyMuPDF)."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.to_image(resolution=100).original for p in pdf.pages[:limit]]


def show_sent_file(prepared) -> None:
    """Exactly what leaves the device in file mode: the sanitised copy, never the original."""
    st.markdown("**What the AI receives**")
    st.caption(
        f'The sanitised copy, sent as "{prepared.masked_name}". Personal data is covered by '
        "solid boxes with placeholders; the original file stays on this device."
    )
    if prepared.mime_type == "application/pdf":
        pages = preview_pages(prepared.data)
        for i, img in enumerate(pages, 1):
            st.image(img, caption=f"Page {i} of {prepared.pages}")
        if prepared.pages > len(pages):
            st.caption(f"{prepared.pages - len(pages)} more page(s) not shown.")
    else:
        st.image(prepared.data, caption="Sanitised image")


def show_receipt(receipt) -> None:
    st.markdown("**Privacy receipt**")
    st.code(receipt.to_text(), language=None)
    with st.expander("Receipt as JSON (for logs / audit)"):
        st.code(json.dumps(receipt.to_dict(), indent=2), language="json")


def main() -> None:
    st.set_page_config(page_title="guard demo", layout="wide")
    st.title("guard: India-first PII guardrail for LLMs")
    st.caption(
        "Personal data is hidden before the AI sees it and put back in the answer. "
        "All examples use made-up data."
    )

    if "session" not in st.session_state:
        st.session_state.session = uuid.uuid4().hex[:12]
    session = st.session_state.session

    with st.sidebar:
        st.header("Settings")
        names_ok = (LOCAL_MODEL / "model.safetensors").exists()
        if os.environ.get("GUARD_DEMO_MODE") == "lite":
            names_ok = False
        mode = st.radio(
            "Detection",
            ["lite", "standard", "full"],
            index=1 if names_ok else 0,
            format_func=lambda m: {
                "lite": "lite: ID rules only",
                "standard": "standard: + names & addresses model",
                "full": "full: + prompt-injection check",
            }[m],
        )
        provider = st.selectbox("AI", PROVIDERS)
        model = None
        if provider.startswith("Gemini"):
            model = st.text_input("Model", GEMINI_MODEL)
        elif provider.startswith("Anthropic"):
            model = st.text_input("Model", "claude-opus-5-5")
        elif provider.startswith("OpenAI"):
            model = st.text_input("Model (required)", "")
        simulate_leak = st.checkbox(
            "Demo AI writes a made-up phone number",
            value=False,
            disabled=not provider.startswith("Demo"),
        )
        output_leak = st.selectbox("Real IDs in the AI's reply", ["mask", "block", "allow"])
        monitor = st.checkbox("Monitor mode (report only, change nothing)")
        if st.button("New session (forget values)"):
            st.session_state.session = uuid.uuid4().hex[:12]
            st.rerun()
        st.caption(f"Session {session}")

    try:
        guard = get_guard(mode, output_leak, monitor)
    except ImportError as exc:
        st.error(str(exc))
        return
    try:
        llm = make_llm(provider, simulate_leak)
    except Exception as exc:  # noqa: BLE001 - e.g. missing API key
        st.error(f"Could not start {provider}: {exc}")
        return

    chat_tab, doc_tab = st.tabs(["Chat", "Document"])

    with chat_tab:
        text = st.text_area("Your message", EXAMPLE, height=110, key="chat_text")
        if st.button("Send through guard", type="primary", key="send"):
            try:
                masked = guard.mask(text, session)
                result = guard.chat(
                    [{"role": "user", "content": text}], llm, model, session=session
                )
            except GuardBlocked as exc:
                if any("in reply" in r for r in exc.receipt.block_reasons):
                    st.error(f"Blocked: the AI's reply contained new personal data. {exc}")
                else:
                    st.error(f"Blocked before reaching the AI: {exc}")
                show_receipt(exc.receipt)
                return
            except LLMRefusal as exc:
                st.error(str(exc))
                return
            except Exception as exc:  # noqa: BLE001 - show provider/key errors in the page
                st.error(f"AI call failed: {type(exc).__name__}: {exc}")
                return
            spans = [(e.start, e.end, e.type) for e in masked.entities]
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                panel("1. You typed", highlight_spans(text, spans), "Personal data highlighted")
            with c2:
                panel(
                    "2. AI received",
                    highlight_placeholders(result.messages_masked[0]["content"]),
                    "Only placeholders leave this device",
                )
            with c3:
                panel(
                    "3. AI wrote",
                    highlight_placeholders(result.reply_masked),
                    "Raw reply, before guard's check",
                )
            with c4:
                panel("4. You see", html.escape(result.text), "Checked and restored")
            show_receipt(result.receipt)

    with doc_tab:
        send_label = st.radio(
            "What to send to the AI",
            list(SEND_MODES),
            horizontal=True,
            key="send_mode",
            help="Masked text: extracted text with personal data replaced (default). "
            "Sanitised file: a copy of the PDF or image with personal data covered by boxes, "
            "for questions about tables, charts or layout. Less safe: anything the visual "
            "checks miss (signatures, faint text) also leaves.",
        )
        send = SEND_MODES[send_label]
        if send == "file":
            st.caption("File mode takes a PDF, JPG or PNG. Only the sanitised copy is sent.")
        up = st.file_uploader(
            "PDF, Word (DOCX), image or text file",
            type=["pdf", "docx", "png", "jpg", "jpeg", "txt", "md"],
            key="doc_file",
        )
        if up is not None and send == "file":
            file_mode(guard, up, session, llm, model)
        elif up is not None:
            bar = st.progress(0.0, text="Reading the file...")

            def progress(stage: str, done: int, total: int) -> None:
                label = {"read": "Reading pages", "ocr": "Reading scanned pages (OCR)"}.get(
                    stage, stage
                )
                bar.progress(done / max(total, 1), text=f"{label}: {done}/{total}")

            try:
                prepared = guard.prepare_document(
                    up.getvalue(), session, name=up.name, progress=progress
                )
            except GuardBlocked as exc:
                bar.empty()
                st.error(f"File blocked: {exc}")
                show_receipt(exc.receipt)
                return
            bar.empty()
            left, right = st.columns(2)
            with left:
                panel(
                    "What the AI receives",
                    highlight_placeholders(prepared.masked_text),
                    "Visible content only, personal data replaced",
                )
            with right:
                st.markdown("**Found in the file**")
                st.code(prepared.receipt.to_text(), language=None)
            question = st.text_input(
                "Question about the file", "Summarise this document", key="doc_q"
            )
            if st.button("Ask", type="primary", key="ask"):
                try:
                    ans = guard.chat_with_document(prepared, question, llm, model, session=session)
                except (GuardBlocked, LLMRefusal) as exc:
                    st.error(str(exc))
                    return
                except Exception as exc:  # noqa: BLE001
                    st.error(f"AI call failed: {type(exc).__name__}: {exc}")
                    return
                show_answer(ans)


def show_answer(ans) -> None:
    a, b = st.columns(2)
    with a:
        panel("AI wrote", highlight_placeholders(ans.reply_masked))
    with b:
        panel("You see", html.escape(ans.text))
    show_receipt(ans.receipt)


def file_mode(guard: Guard, up, session: str, llm, model) -> None:
    """send="file": sanitise the upload, show the copy that will be sent, then ask."""
    try:
        with st.spinner("Making a sanitised copy (OCR, faces, QR codes)..."):
            prepared = prepare_file(guard, up.getvalue(), session, name=up.name)
    except GuardBlocked as exc:
        st.error(f"File blocked: {exc}")
        show_receipt(exc.receipt)
        return
    except SanitizeError as exc:
        st.error(f"Blocked: the file could not be sanitised safely, nothing was sent. {exc}")
        return
    except ImportError:
        st.error("Sanitised PDFs need PyMuPDF: pip install 'guard-pii[sanitize]'")
        return
    except ValueError as exc:  # not a PDF, PNG or JPEG
        st.error(str(exc))
        return
    left, right = st.columns(2)
    with left:
        show_sent_file(prepared)
    with right:
        st.markdown("**Found in the file**")
        st.code(prepared.receipt.to_text(), language=None)
    question = st.text_input("Question about the file", "Summarise this document", key="file_q")
    if st.button("Ask", type="primary", key="ask_file"):
        try:
            ans = guard.chat_with_document(
                prepared, question, llm, model, session=session, send="file"
            )
        except (GuardBlocked, LLMRefusal, FileLimitError, NotImplementedError) as exc:
            st.error(str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            st.error(f"AI call failed: {type(exc).__name__}: {exc}")
            return
        show_answer(ans)


main()
