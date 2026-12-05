"""Documents: extract a file, mask what a reader sees, ask an LLM about it, restore the answer.

The whole masked document goes to a long-context LLM (no retrieval). With Anthropic, the
document is a separate content block marked for prompt caching, so follow-up questions on
the same document reuse the cached prefix.

`send="file"` (opt-in) sends a sanitised copy of the PDF or image instead of text
(`guard.sanitize`): only a copy whose self-check passed, never the original. Sanitising fails =
the request is blocked (SanitizeError).
"""

from __future__ import annotations

import copy
import re
import threading
from collections import Counter, OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from guard.core.receipt import Receipt
from guard.extract.document import Document
from guard.extract.image import OcrConfig
from guard.extract.loader import extract_bytes
from guard.extract.pdf import Progress
from guard.extract.unspace import unspace_text
from guard.masking.placeholder import PLACEHOLDER_RE

if TYPE_CHECKING:
    from guard.sdk import ChatResult, Guard

FILE_NOTE = (
    "The user's file is attached. It is a sanitised copy: personal data is covered by boxes "
    "with placeholders such as <PHONE_1>, and [QR], [FACE], [ID CARD] or [IMAGE] mark parts "
    "removed on purpose; do not ask for them."
)
MIME_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpeg": "image/jpeg"}

DOCUMENT_NOTE = (
    "The user's document is between <document> tags. Markers like [Page 3] show where text "
    "comes from; cite them when useful. Parts marked as removed ID documents were withheld "
    "on purpose; do not ask for them."
)


@dataclass(slots=True)
class PreparedDocument:
    """A file ready to send. `masked_text` is safe to send; `document` holds real values and
    must stay local."""

    name: str
    sha256: str
    session: str
    masked_text: str
    receipt: Receipt
    document: Document
    placeholders: tuple[str, ...] = ()
    masked_name: str = ""  # file name as sent: names and IDs in it replaced


@dataclass(slots=True)
class PreparedFile:
    """A sanitised copy ready for `send="file"`. `data` is safe to send; the original file
    and the vault stay local."""

    name: str
    sha256: str  # of the original file
    session: str
    data: bytes  # the sanitised copy
    mime_type: str
    pages: int
    receipt: Receipt
    placeholders: tuple[str, ...] = ()
    masked_name: str = ""


class DocumentCache:
    """Prepared documents per (session, file hash), newest kept. Avoids repeat OCR/masking."""

    def __init__(self, size: int = 16) -> None:
        self.size = size
        self._items: OrderedDict[tuple[str, str], PreparedDocument] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, session: str, sha: str) -> PreparedDocument | None:
        with self._lock:
            item = self._items.get((session, sha))
            if item is not None:
                self._items.move_to_end((session, sha))
            return item

    def put(self, item: PreparedDocument) -> None:
        with self._lock:
            self._items[(item.session, item.sha256)] = item
            self._items.move_to_end((item.session, item.sha256))
            while len(self._items) > self.size:
                self._items.popitem(last=False)


def _read(source: bytes | str | Path, name: str | None) -> tuple[bytes, str]:
    if isinstance(source, bytes):
        return source, name or "document"
    p = Path(source)
    return p.read_bytes(), name or p.name


def _safe_name(guard: Guard, name: str, session: str) -> str:
    """Mask the file name like text ("Priya_Sharma_Aadhaar_2345....pdf" is personal data)
    and drop quotes and line breaks, which could close the <document> tag."""
    masked = guard.mask(re.sub(r"_+", " ", name), session, source="document").text
    return re.sub(r'["\n\r]|</?document', "", masked)


def prepare_document(
    guard: Guard,
    source: bytes | str | Path,
    session: str | None = None,
    name: str | None = None,
    progress: Progress | None = None,
) -> PreparedDocument:
    """Without `session`, the file gets its own session `doc:<hash>` holding only its values."""
    import hashlib

    data, name = _read(source, name)
    sha = hashlib.sha256(data).hexdigest()
    session = session or f"doc:{sha}"
    cached = guard.documents.get(session, sha)
    # Valid only while the vault still holds its values (the vault has a time limit).
    if cached is not None and all(guard.vault.get(session, p) for p in cached.placeholders):
        return cached

    cfg = guard.config
    ocr = OcrConfig(languages=cfg.ocr_languages, tessdata_dir=cfg.tessdata_dir)
    doc = extract_bytes(data, name, ocr, cfg.workers, progress)

    # raises GuardBlocked if policy blocks; an injection inside the file only warns
    # Letter-spaced form fields ("R A M E S H") are joined so the detectors can read them.
    masked = guard.mask(unspace_text(doc.llm_text()), session, source="document")
    receipt = copy.deepcopy(masked.receipt)
    # PII in hidden parts is not sent, but counted so the receipt shows what the file held.
    hidden = guard.scan(doc.hidden_text(), session) if doc.hidden_text() else None
    hidden_pii = Counter(d.entity.type for d in hidden.decisions) if hidden else Counter()
    receipt.document = {
        **doc.findings(),
        "hidden_pii": dict(sorted(hidden_pii.items())),
        "warnings": len(doc.warnings),
    }
    safe_name = _safe_name(guard, name, session)
    placeholders = [*masked.placeholders, *(m.group(0) for m in PLACEHOLDER_RE.finditer(safe_name))]
    prepared = PreparedDocument(
        name, sha, session, masked.text, receipt, doc, tuple(dict.fromkeys(placeholders)), safe_name
    )
    guard.documents.put(prepared)
    return prepared


def file_kind(data: bytes) -> str | None:
    """'pdf', 'png' or 'jpeg' from the first bytes (not the file name)."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    return None


def prepare_file(
    guard: Guard,
    source: bytes | str | Path,
    session: str | None = None,
    name: str | None = None,
) -> PreparedFile:
    """Sanitise a PDF, PNG or JPEG for `send="file"`. Without `session`, the file gets its own
    session `doc:<hash>` (shared with the text flow, so placeholders match). Cached per
    session and file, so follow-up questions do not sanitise again.

    Raises ValueError for other file types, SanitizeError if the copy cannot be made safely,
    GuardBlocked if policy blocks."""
    import hashlib

    from guard.core.rail import Action
    from guard.sanitize import SanitizeOptions, sanitize_image, sanitize_pdf

    data, name = _read(source, name)
    sha = hashlib.sha256(data).hexdigest()
    session = session or f"doc:{sha}"
    cached = guard.files.get(session, sha)
    if cached is not None and all(guard.vault.get(session, p) for p in cached.placeholders):
        return cached

    kind = file_kind(data)
    if kind is None:
        raise ValueError("send='file' takes a PDF, PNG or JPEG file; use send='text' for others")
    before = set(guard.vault.items(session))
    opts = SanitizeOptions(workers=guard.config.workers)
    if kind == "pdf":
        result = sanitize_pdf(guard, data, session=session, options=opts)
        pages = result.pages
    else:
        result = sanitize_image(guard, data, session=session, options=opts)
        pages = 1
    receipt = Receipt()
    for etype, n in result.masked.items():
        for _ in range(n):
            receipt.count(etype, Action.MASK)
    if result.masked:
        receipt.action = Action.MASK
    receipt.warnings += result.warnings
    receipt.document = {
        "sent": "file",
        "format": kind,
        "pages": pages,
        "removed": dict(sorted(result.removed.items())),
    }
    safe_name = _safe_name(guard, name, session)
    placeholders = [p for p in guard.vault.items(session) if p not in before]
    placeholders += [m.group(0) for m in PLACEHOLDER_RE.finditer(safe_name)]
    prepared = PreparedFile(
        name, sha, session, result.data, MIME_TYPES[kind], pages, receipt,
        tuple(dict.fromkeys(placeholders)), safe_name,
    )  # fmt: skip
    guard.files.put(prepared)
    return prepared


def _executor(guard: Guard) -> ThreadPoolExecutor:
    if guard._doc_executor is None:  # one background worker: OCR itself is parallel inside
        guard._doc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="guard-doc")
    return guard._doc_executor


def submit_document(
    guard: Guard,
    source: bytes | str | Path,
    session: str | None = None,
    name: str | None = None,
    progress: Progress | None = None,
) -> Future[PreparedDocument]:
    """Prepare a large file in the background; `.result()` waits for it."""
    return _executor(guard).submit(prepare_document, guard, source, session, name, progress)


def chat_with_document(
    guard: Guard,
    source: bytes | str | Path | PreparedDocument | PreparedFile,
    question: str,
    llm: Any,
    model: str | None = None,
    *,
    session: str | None = None,
    system: str | None = None,
    send: str = "text",
    **llm_kwargs: Any,
) -> ChatResult:
    """With `session`, the file and the question share it (values kept across calls).
    Without one, the file's values are copied into a fresh session for this call only, so
    the question's personal data never lands in the file's shared session.

    `send="text"` (default) sends the masked text; `send="file"` the sanitised copy."""
    if send not in ("text", "file"):
        raise ValueError("send must be 'text' or 'file'")
    if send == "file":
        from guard.llm.base import LLMAdapter, as_adapter

        llm = as_adapter(llm, model)  # check support before sanitising (can take minutes)
        if type(llm).complete_file is LLMAdapter.complete_file:
            llm.complete_file(None, [], "")  # raises NotImplementedError with the reason
        prepare, kind, ask = prepare_file, PreparedFile, _ask_file
    else:
        prepare, kind, ask = prepare_document, PreparedDocument, _ask
    if isinstance(source, (PreparedDocument, PreparedFile)) and not isinstance(source, kind):
        raise TypeError(f"send={send!r} needs a {kind.__name__}, got {type(source).__name__}")
    prepared = source if isinstance(source, kind) else prepare(guard, source, session)
    if session is None and prepared.session.startswith("doc:"):
        with guard.call_session(None) as sid:
            for ph, value in guard.vault.items(prepared.session).items():
                guard.placeholders.adopt(sid, ph, value)
            return ask(guard, prepared, sid, question, llm, model, system, llm_kwargs)
    return ask(guard, prepared, prepared.session, question, llm, model, system, llm_kwargs)


def _ask_file(guard, prepared, sid, question, llm, model, system, llm_kwargs) -> ChatResult:
    from guard.integrations import mask_content
    from guard.llm.base import SentFile, as_adapter
    from guard.sdk import PLACEHOLDER_NOTE, ChatResult

    receipt = copy.deepcopy(prepared.receipt)
    q = guard.mask(question, sid)
    receipt.merge(q.receipt)
    user_system = mask_content(guard, system, sid, receipt) if system else ""
    full_system = "\n\n".join(p for p in (user_system, FILE_NOTE, PLACEHOLDER_NOTE) if p)
    file = SentFile(
        prepared.masked_name or "document", prepared.mime_type, prepared.data, prepared.pages
    )
    adapter = as_adapter(llm, model)
    reply = adapter.complete_file(
        file, [{"role": "user", "content": q.text}], full_system, receipt.warnings, **llm_kwargs
    )
    restored = guard.check_reply(reply, sid)
    receipt.output = restored.output
    sent = [{"role": "user", "content": [
        {"type": "file", "name": file.name, "mime_type": file.mime_type,
         "bytes": len(file.data), "pages": file.pages},
        {"type": "text", "text": q.text},
    ]}]  # fmt: skip
    return ChatResult(restored.text, reply, sent, receipt, restored.misses)


def _ask(guard, prepared, sid, question, llm, model, system, llm_kwargs) -> ChatResult:
    from guard.integrations import mask_content
    from guard.llm.anthropic_adapter import AnthropicAdapter
    from guard.llm.base import as_adapter
    from guard.sdk import PLACEHOLDER_NOTE, ChatResult

    receipt = copy.deepcopy(prepared.receipt)
    q = guard.mask(question, sid)
    receipt.merge(q.receipt)
    user_system = mask_content(guard, system, sid, receipt) if system else ""
    full_system = "\n\n".join(p for p in (user_system, DOCUMENT_NOTE, PLACEHOLDER_NOTE) if p)

    name = prepared.masked_name or "document"
    doc_block = f'<document name="{name}">\n{prepared.masked_text}\n</document>'
    adapter = as_adapter(llm, model)
    if isinstance(adapter, AnthropicAdapter):
        content: Any = [
            {"type": "text", "text": doc_block, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": q.text},
        ]
    else:
        content = f"{doc_block}\n\n{q.text}"
    messages = [{"role": "user", "content": content}]

    reply = adapter.complete(messages, full_system, **llm_kwargs)
    restored = guard.check_reply(reply, sid)
    receipt.output = restored.output
    return ChatResult(restored.text, reply, messages, receipt, restored.misses)
