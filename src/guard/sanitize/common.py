"""Parts shared by the PDF and image sanitisers: options, errors, face model, word masking (with
the label rule), the low-OCR-confidence check and the text leak check. Nothing here needs
PyMuPDF."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from guard.core.rail import Action, Entity
from guard.extract.image import OcrConfig
from guard.extract.unspace import unspace, unspace_text
from guard.masking.placeholder import PLACEHOLDER_RE
from guard.masking.sweep import label_type, sweep
from guard.sanitize.images import (
    NEW_LINE_BLOCK,
    SECOND_BLOCK,
    FaceDetector,
    Word,
    words_to_text,
)

if TYPE_CHECKING:
    from guard.sdk import Guard

DEFAULT_FACE_MODEL = Path("models/yunet/face_detection_yunet_2023mar.onnx")
FACE_MIN_IMAGE_PX = 64  # without a face model, images at least this big are dropped whole
MODEL_TYPES = {"PERSON", "ADDRESS"}  # found only by the NER rail (standard mode)

# --- label rule ------------------------------------------------------------------------------
# After one of these labels and a separator (":" or "-"), the rest of the OCR line, up to the
# next label, is covered even when detection missed the value (names in lite mode, odd
# formats). Relation labels ("S/O Ram Kumar") need no separator.
LABELS: dict[str, tuple[str, ...]] = {
    "PERSON": (
        "name", "full name", "father's name", "fathers name", "father name", "mother's name",
        "mothers name", "mother name", "husband's name", "husband name", "spouse's name",
        "spouse name", "guardian's name", "guardian name", "applicant's name",
        "applicant name", "customer name", "patient name", "student name", "nominee",
        "nominee name",
    ),
    "PHONE": (
        "phone", "phone no", "phone number", "mobile", "mobile no", "mobile number", "mob",
        "mob no", "contact", "contact no", "contact number", "tel", "telephone", "ph",
    ),
    "DOB": ("dob", "d.o.b", "date of birth", "birth date"),
    # Phase 23: OCR misreads emails ("k.nair88@@examplemail in"), so the pattern misses them.
    "EMAIL": ("email", "e-mail", "email id", "email address", "mail id"),
    "PAN": ("pan", "pan no", "pan number", "pan card no"),
    "AADHAAR": ("aadhaar", "aadhaar no", "aadhaar number", "aadhar", "aadhar no", "uid"),
    "ADDRESS": (
        "address", "addr", "permanent address", "residential address", "present address",
        "current address",
    ),
}  # fmt: skip
RELATION_LABELS = {"s/o": "PERSON", "d/o": "PERSON", "w/o": "PERSON", "c/o": "PERSON"}
_SEPARATORS = ":;-\u2013\u2014"  # OCR often reads ":" as ";"
_LABEL_PHRASES = sorted(
    ((tuple(p.split()), t) for t, phrases in LABELS.items() for p in phrases),
    key=lambda x: -len(x[0]),
)

# --- low OCR confidence -----------------------------------------------------------------------
# Handwriting, tiny or blurry text: Tesseract still returns words, but with low confidence, and
# values it misreads cannot be detected. The whole image is then covered. Tuned in phase 17
# (eval/results/image_sanitize.md).
LOW_WORD_CONF = 60  # a word below this confidence is unsure
LOW_CONF_MIN_WORDS = 3  # at least this many unsure words ...
LOW_CONF_SHARE = 0.15  # ... making up at least this share of the words (sweep on hard A)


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
    label_rule: bool = True  # images: cover the rest of the line after "Name:", "Phone:", ...
    low_conf_fallback: bool = True  # images: cover the whole image when OCR is unsure


def check_options(guard: Guard, opts: SanitizeOptions) -> None:
    if opts.images not in ("redact", "drop"):
        raise ValueError("images must be 'redact' or 'drop'")
    if guard.config.monitor:
        raise SanitizeError("monitor mode only reports; it cannot produce a sanitised file")


def ocr_config(guard: Guard, opts: SanitizeOptions) -> OcrConfig:
    cfg = guard.config
    return opts.ocr or OcrConfig(cfg.ocr_languages, cfg.tessdata_dir, cfg.ocr_engine)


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


_QUOTES = "'\"\u2018\u2019\u201c\u201d`()[]|"  # OCR adds stray marks around words


def _norm(token: str) -> str:
    t = token.casefold().replace("\u2019", "'").strip(_QUOTES)
    return t.strip(_SEPARATORS).rstrip(".").strip(_QUOTES)


def _edits(a: str, b: str) -> int:
    """Levenshtein distance (labels are short)."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _matches(words: list[str], tokens: tuple[str, ...]) -> bool:
    """A label as OCR read it: exact, or, in a label of 2+ words, one word off: 1 character in
    words of 4 letters, 2 in longer ones ("Date of Barth", "Date of beth"). Single-word labels
    must be exact ("Contract" is not "contact"), dots aside ("DO.B" is "d.o.b"). The label
    still needs its separator."""
    off = [
        i
        for i, (w, t) in enumerate(zip(words, tokens, strict=True))
        if w.replace(".", "") != t.replace(".", "")
    ]
    if not off:
        return True
    if len(tokens) < 2 or len(off) > 1:
        return False
    w, t = words[off[0]], tokens[off[0]]
    return len(t) >= 4 and _edits(w, t) <= (1 if len(t) == 4 else 2)


def _ends_with_separator(token: str) -> bool:
    return token.rstrip(".")[-1:] in _SEPARATORS if token else False


def _is_separator(token: str) -> bool:
    return bool(token) and all(c in _SEPARATORS for c in token)


def find_labels(words: list[Word]) -> list[tuple[int, int, str]]:
    """(label start, value start, type) for each label in the OCR words. The value runs from
    `value start` to the next label or the end of the line."""
    found = []
    i, n = 0, len(words)
    while i < n:
        hit = None
        rel = RELATION_LABELS.get(_norm(words[i].text))
        if rel:
            hit = (i, i + 1, rel)
        for tokens, etype in [] if hit else _LABEL_PHRASES:
            k = len(tokens)
            span = words[i : i + k]
            if len(span) < k or any(w.line != words[i].line for w in span):
                continue
            last = span[-1].text
            head, colon, tail = last.partition(":")
            if colon and tail and _norm(head) == tokens[-1]:  # "Name:Priya" read as one word
                if _matches([_norm(w.text) for w in span[:-1]] + [tokens[-1]], tokens):
                    hit = (i, i + k - 1, etype)  # the value is in this word: cover it
                    break
                continue
            if not _matches([_norm(w.text) for w in span], tokens):
                continue
            if _ends_with_separator(last):
                hit = (i, i + k, etype)
            elif (
                i + k < n
                and words[i + k].line == words[i].line
                and _is_separator(words[i + k].text)
            ):
                hit = (i, i + k + 1, etype)
            if hit:
                break
        if hit:
            found.append(hit)
            i = max(hit[1], i + 1)
        else:
            i += 1
    return found


def label_values(words: list[Word], covered: set[int]) -> list[tuple[list[int], str]]:
    """Word runs after a label that detection left uncovered: (word indexes, type)."""
    labels = find_labels(words)
    out = []
    for j, (label_start, value_start, etype) in enumerate(labels):
        line = words[label_start].line
        stop = labels[j + 1][0] if j + 1 < len(labels) else len(words)
        run: list[int] = []
        for k in range(value_start, stop):
            if words[k].line != line or k in covered:
                if run:
                    out.append((run, etype))
                run = []
                if words[k].line != line:
                    break
                continue
            run.append(k)
        if run:
            out.append((run, etype))
        elif value_start == stop or words[min(value_start, len(words) - 1)].line != line:
            # nothing after the label on its OCR line: OCR put the value on a line of its own
            # (sparse reading, uneven light); take the words to its right on the same row
            row = _same_row(words, value_start - 1, covered, [lab[0] for lab in labels])
            if row:
                out.append((row, etype))
    return [(r, t) for r, t in out if any(c.isalnum() for k in r for c in words[k].text)]


def _same_row(
    words: list[Word], last: int, covered: set[int], label_starts: list[int]
) -> list[int]:
    """Words right of word `last` whose boxes share its row (more than half its height),
    up to the next label on that row."""
    x0, y0, x1, y1 = words[last].box
    h = max(1, y1 - y0)
    cand = []
    for k, w in enumerate(words):
        bx = w.box
        overlap = min(y1, bx[3]) - max(y0, bx[1])
        if k != last and bx[0] >= x1 - 2 and overlap > 0.5 * min(h, bx[3] - bx[1]):
            cand.append(k)
    cand.sort(key=lambda k: words[k].box[0])
    row = []
    for k in cand:
        if k in label_starts:
            break
        if k not in covered:
            row.append(k)
    return row


def low_confidence(words: list[Word]) -> bool:
    """True when OCR is unsure of enough of the text that missed values are likely. Judged on
    the first reading and on second-reading lines where the first read nothing (text it
    missed); second readings of lines the first pass read are left out, their noise would cover
    clean images whole. When the first reading found next to nothing, all words are judged."""
    first = [w for w in words if w.line[0] < SECOND_BLOCK or w.line[0] >= NEW_LINE_BLOCK]
    read = [w for w in first if w.line[0] < SECOND_BLOCK]
    if sum(1 for w in read if w.conf >= 60 and sum(c.isalnum() for c in w.text) >= 3) >= 5:
        words = first
    content = [w for w in words if sum(c.isalnum() for c in w.text) >= 2]
    unsure = [w for w in content if w.conf < LOW_WORD_CONF]
    return len(unsure) >= LOW_CONF_MIN_WORDS and len(unsure) >= LOW_CONF_SHARE * len(content)


def add_warnings(into: list[str], new: list[str]) -> None:
    into += [w for w in new if w not in into]


def mask_word_groups(
    guard: Guard,
    session: str,
    words: list[Word],
    masked: Counter,
    labels: bool = True,
    warnings: list[str] | None = None,
) -> list[tuple[list[int], str, str]]:
    """Run the detectors on OCR words; return (word indexes, placeholder, rule) per value,
    where rule is "detect" or "label" (the label rule, when `labels`). Counts each value in
    `masked` by type; receipt warnings (possible injection) go to `warnings`."""
    text, owner = words_to_text(words)
    if not text.strip():
        return []
    joined, index = unspace(text)  # letters OCR'd one per box: "B Q W P V 4 8 2 1 K"
    if index is not None:
        text, owner = joined, [owner[i] for i in index]
    m = guard.mask(text, session, source="document")
    if warnings is not None:
        add_warnings(warnings, m.receipt.warnings)
    out = []
    for ent, name in zip(m.entities, m.placeholders, strict=True):
        masked[ent.type] += 1
        idx = sorted({owner[k] for k in range(ent.start, ent.end) if owner[k] >= 0})
        if idx:
            out.append((idx, name, "detect"))
    if labels:
        covered = {k for idx, _, _ in out for k in idx}
        for idx, etype in label_values(words, covered):
            value = " ".join(words[k].text for k in idx)
            if guard.config.action_for(etype, value) in (Action.ALLOW, Action.WARN):
                continue
            entity = Entity(etype, value, 0, len(value), 1.0, "label_rule")
            out.append((idx, guard.placeholders.placeholder_for(session, entity), "label"))
            masked[etype] += 1
    return out


def text_leaks(guard: Guard, session: str, texts: list[tuple[str, str]]) -> Counter:
    """Scan (kind, text) pairs re-read from a sanitised file: regex detectors and a sweep of
    every value already in the session's vault. The names model is left to the sweep: re-run
    on edited text (placeholders in place) it makes new guesses that are not leaks."""
    leaks: Counter = Counter()
    # <LITERAL_n> values are placeholder-like text (guard's own labels read back by OCR),
    # not personal data.
    known = [
        (label_type(p), v)
        for p, v in guard.vault.items(session).items()
        if not p.startswith("<LITERAL")
    ]
    for kind, text in texts:
        if not text or not text.strip():
            continue
        # A placeholder's name is not evidence: "<PHONE_4>" next to "Version 9.876543210"
        # would count as a phone context word and turn the version number into a "leak".
        neutral = PLACEHOLDER_RE.sub(lambda m: "<" + "X" * (len(m.group(0)) - 2) + ">", text)
        neutral, text = unspace_text(neutral), unspace_text(text)  # comb-box form fields
        result = guard.scan(neutral, session, source="document")
        for e in result.entities(Action.MASK) + result.entities(Action.BLOCK):
            if e.type not in MODEL_TYPES:
                leaks[f"{kind}:{e.type}"] += 1
        for e in sweep(text, known, []):
            leaks[f"{kind}:{e.type}"] += 1
    return leaks
