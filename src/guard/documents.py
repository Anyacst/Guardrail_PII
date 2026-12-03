"""Documents: extract a file, mask what a reader sees, ask an LLM about it, restore the answer.

The whole masked document goes to a long-context LLM (no retrieval). With Anthropic, the
document is a separate content block marked for prompt caching, so follow-up questions on
the same document reuse the cached prefix.
"""

from __future__ import annotations

import copy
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

if TYPE_CHECKING:
    from guard.sdk import ChatResult, Guard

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


def prepare_document(
    guard: Guard,
    source: bytes | str | Path,
    session: str = "default",
    name: str | None = None,
    progress: Progress | None = None,
) -> PreparedDocument:
    import hashlib

    data, name = _read(source, name)
    sha = hashlib.sha256(data).hexdigest()
    cached = guard.documents.get(session, sha)
    # Valid only while the vault still holds its values (the vault has a time limit).
    if cached is not None and all(guard.vault.get(session, p) for p in cached.placeholders):
        return cached

    cfg = guard.config
    ocr = OcrConfig(languages=cfg.ocr_languages, tessdata_dir=cfg.tessdata_dir)
    doc = extract_bytes(data, name, ocr, cfg.workers, progress)

    # raises GuardBlocked if policy blocks; an injection inside the file only warns
    masked = guard.mask(doc.llm_text(), session, source="document")
    receipt = copy.deepcopy(masked.receipt)
    # PII in hidden parts is not sent, but counted so the receipt shows what the file held.
    hidden = guard.scan(doc.hidden_text(), session) if doc.hidden_text() else None
    hidden_pii = Counter(d.entity.type for d in hidden.decisions) if hidden else Counter()
    receipt.document = {
        **doc.findings(),
        "hidden_pii": dict(sorted(hidden_pii.items())),
        "warnings": len(doc.warnings),
    }
    prepared = PreparedDocument(
        name, sha, session, masked.text, receipt, doc, tuple(dict.fromkeys(masked.placeholders))
    )
    guard.documents.put(prepared)
    return prepared


def _executor(guard: Guard) -> ThreadPoolExecutor:
    if guard._doc_executor is None:  # one background worker: OCR itself is parallel inside
        guard._doc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="guard-doc")
    return guard._doc_executor


def submit_document(
    guard: Guard,
    source: bytes | str | Path,
    session: str = "default",
    name: str | None = None,
    progress: Progress | None = None,
) -> Future[PreparedDocument]:
    """Prepare a large file in the background; `.result()` waits for it."""
    return _executor(guard).submit(prepare_document, guard, source, session, name, progress)


def chat_with_document(
    guard: Guard,
    source: bytes | str | Path | PreparedDocument,
    question: str,
    llm: Any,
    model: str | None = None,
    *,
    session: str = "default",
    system: str | None = None,
    **llm_kwargs: Any,
) -> ChatResult:
    from guard.integrations import mask_content
    from guard.llm.anthropic_adapter import AnthropicAdapter
    from guard.llm.base import as_adapter
    from guard.sdk import PLACEHOLDER_NOTE, ChatResult

    prepared = (
        source if isinstance(source, PreparedDocument) else prepare_document(guard, source, session)
    )
    receipt = copy.deepcopy(prepared.receipt)
    q = guard.mask(question, prepared.session)
    receipt.merge(q.receipt)
    user_system = mask_content(guard, system, prepared.session, receipt) if system else ""
    full_system = "\n\n".join(p for p in (user_system, DOCUMENT_NOTE, PLACEHOLDER_NOTE) if p)

    doc_block = f'<document name="{prepared.name}">\n{prepared.masked_text}\n</document>'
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
    restored = guard.check_reply(reply, prepared.session)
    receipt.output = restored.output
    return ChatResult(restored.text, reply, messages, receipt, restored.misses)
