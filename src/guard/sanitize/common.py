"""Parts shared by the PDF and image sanitisers: options, errors, face model, word masking and
the text leak check. Nothing here needs PyMuPDF."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from guard.core.rail import Action
from guard.extract.image import OcrConfig
from guard.masking.sweep import label_type, sweep
from guard.sanitize.images import FaceDetector, Word, words_to_text

if TYPE_CHECKING:
    from guard.sdk import Guard

DEFAULT_FACE_MODEL = Path("models/yunet/face_detection_yunet_2023mar.onnx")
FACE_MIN_IMAGE_PX = 64  # without a face model, images at least this big are dropped whole
MODEL_TYPES = {"PERSON", "ADDRESS"}  # found only by the NER rail (standard mode)


class SanitizeError(Exception):
    """The file could not be sanitised safely; nothing must be sent. Counts only, no values."""

    def __init__(self, message: str, leaks: dict[str, int] | None = None) -> None:
        self.leaks = dict(leaks or {})
        detail = ", ".join(f"{k}: {v}" for k, v in sorted(self.leaks.items()))
        super().__init__(f"{message} ({detail})" if detail else message)


@dataclass(slots=True)
class SanitizeOptions:
    images: str = "redact"  # "redact": cover faces, QR codes, PII words; "drop": blank all images
    face_model: str | None = None  # YuNet ONNX file; None = DEFAULT_FACE_MODEL if present
    verify_ocr: bool = True  # PDF: OCR rendered pages to catch glyph tricks and outlined text
    verify_dpi: int = 200
    max_image_dpi: int = 300
    workers: int = 4
    ocr: OcrConfig | None = None  # default: languages and tessdata from the guard config


def check_options(guard: Guard, opts: SanitizeOptions) -> None:
    if opts.images not in ("redact", "drop"):
        raise ValueError("images must be 'redact' or 'drop'")
    if guard.config.monitor:
        raise SanitizeError("monitor mode only reports; it cannot produce a sanitised file")


def ocr_config(guard: Guard, opts: SanitizeOptions) -> OcrConfig:
    cfg = guard.config
    return opts.ocr or OcrConfig(languages=cfg.ocr_languages, tessdata_dir=cfg.tessdata_dir)


def load_face_detector(opts: SanitizeOptions) -> FaceDetector | None:
    """The YuNet detector, or None (drop policy, missing or unusable model): images that could
    show a face are then covered whole (fail closed)."""
    if opts.images == "drop":
        return None
    path = Path(opts.face_model) if opts.face_model else DEFAULT_FACE_MODEL
    if not path.is_file():
        return None
    try:
        return FaceDetector(path)
    except Exception:  # noqa: BLE001 - unusable model: same as missing (fail closed)
        return None


def mask_word_groups(
    guard: Guard, session: str, words: list[Word], masked: Counter
) -> list[tuple[list[int], str]]:
    """Run the detectors on OCR words; return (word indexes, placeholder) per value found.
    Counts each value in `masked` by type."""
    text, owner = words_to_text(words)
    if not text.strip():
        return []
    m = guard.mask(text, session, source="document")
    out = []
    for ent, name in zip(m.entities, m.placeholders, strict=True):
        masked[ent.type] += 1
        idx = sorted({owner[k] for k in range(ent.start, ent.end) if owner[k] >= 0})
        if idx:
            out.append((idx, name))
    return out


def text_leaks(guard: Guard, session: str, texts: list[tuple[str, str]]) -> Counter:
    """Scan (kind, text) pairs re-read from a sanitised file: regex detectors and a sweep of
    every value already in the session's vault. The names model is left to the sweep: re-run
    on edited text (placeholders in place) it makes new guesses that are not leaks."""
    leaks: Counter = Counter()
    known = [(label_type(p), v) for p, v in guard.vault.items(session).items()]
    for kind, text in texts:
        if not text or not text.strip():
            continue
        result = guard.scan(text, session, source="document")
        for e in result.entities(Action.MASK) + result.entities(Action.BLOCK):
            if e.type not in MODEL_TYPES:
                leaks[f"{kind}:{e.type}"] += 1
        for e in sweep(text, known, []):
            leaks[f"{kind}:{e.type}"] += 1
    return leaks
