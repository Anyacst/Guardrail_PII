"""What a file turns into after extraction: text segments, each tagged with where it came from.

Rule: the LLM gets only what a human reader would see (page text, filled form fields, comments).
Hidden content (metadata, white or tiny text, text under black boxes, older saved versions,
EXIF, QR payloads, text inside blocked ID-card images) is still extracted and scanned, so the
receipt can report it, but it is never sent.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

# Segment kinds that are part of what a reader sees, and so go to the LLM (after masking).
VISIBLE_KINDS = frozenset({"page", "ocr", "form", "annotation", "attachment"})


@dataclass(slots=True)
class Segment:
    kind: str  # page, ocr, form, annotation, attachment, metadata, hidden_text, covered_text,
    #          old_version, exif, qr, blocked_image
    text: str
    page: int | None = None  # 1-based page number when known
    label: str = ""  # e.g. form field name, attachment file name

    @property
    def visible(self) -> bool:
        return self.kind in VISIBLE_KINDS


@dataclass(slots=True)
class Document:
    name: str
    sha256: str
    pages: int = 0
    segments: list[Segment] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(self, kind: str, text: str, page: int | None = None, label: str = "") -> None:
        text = text.strip()
        if text:
            self.segments.append(Segment(kind, text, page, label))

    def llm_text(self) -> str:
        """Visible content, tagged by page so the LLM can cite pages."""
        parts: list[str] = []
        for s in self.segments:
            if not s.visible:
                continue
            where = f"Page {s.page}" if s.page else s.kind.capitalize()
            head = {
                "page": f"[Page {s.page}]" if s.page else f"[{s.label or 'Document text'}]",
                "ocr": f"[{where}, scanned]",
                "form": f"[Form field {s.label}]" if s.label else "[Form field]",
                "annotation": f"[Comment, page {s.page}]" if s.page else "[Comment]",
                "attachment": f"[Attachment {s.label}]",
            }[s.kind]
            parts.append(f"{head}\n{s.text}")
        return "\n\n".join(parts)

    def hidden_text(self) -> str:
        """Everything not sent, joined, for PII scanning and the receipt."""
        return "\n".join(s.text for s in self.segments if not s.visible)

    def findings(self) -> dict[str, int]:
        """Counts of what was found, by kind. Never values."""
        counts = Counter(s.kind for s in self.segments)
        return {"pages": self.pages, **dict(sorted(counts.items()))}
