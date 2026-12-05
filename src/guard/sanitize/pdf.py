"""Sanitised PDF: the original PDF with personal data removed in place, by coordinates.

The pages, layout, fonts and vector art stay; personal data is truly removed (not covered):
PyMuPDF redactions delete the characters, image pixels and drawings under each box.

Steps:
1. Open; switch every layer on, so content in a hidden layer cannot escape the checks.
   Remove page rotation, comments, links and form widgets (field values are kept to redraw).
2. Classify every character: hidden (white on white, tiny, invisible, off the page, in a layer
   that was off) and covered (under a shape or image drawn later) are removed whole. Invisible
   text drawn over an image (the OCR layer of a scanned PDF) counts as visible.
3. Visible text of the whole document is masked in one `Guard.mask` call, so placeholders are
   consistent; each value is redacted and its placeholder drawn in its place.
4. Images (including scanned pages): QR codes and faces blacked out, ID-card images blanked
   whole, OCR words holding personal data covered by placeholder boxes, JPEG EXIF/XMP removed.
5. Form values are drawn back as masked text, each masked after its field name ("dob: ...").
6. Pages with text or drawings are rendered and OCRed, catching what the text layer hides:
   fonts whose glyphs differ from their text ("glyph tricks") and outlined text.
7. Remove attachments, JavaScript, metadata, XMP, thumbnails, bookmarks, page labels, tags,
   alt text and ActualText; save without old versions or unused objects.
8. Self-check: re-read the output with guard's own extractor (pdfplumber and pypdf, a second
   parser). Any personal data found raises SanitizeError: the file is not returned.

Only placeholders are added, never real values; restore the LLM's reply with
`guard.check_reply(reply, session=result.session)`.
"""

from __future__ import annotations

import html
import io
import re
import secrets
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from guard.extract.image import OcrConfig
from guard.extract.unspace import unspace
from guard.sanitize.common import (
    FACE_MIN_IMAGE_PX,
    SanitizeError,
    SanitizeOptions,
    add_warnings,
    check_options,
    load_face_detector,
    low_confidence,
    mask_word_groups,
    ocr_config,
    text_leaks,
)
from guard.sanitize.images import FaceDetector, ImageScan, Word, ocr_words, scan_image

if TYPE_CHECKING:
    from guard.sdk import Guard

LIGHT = (0.88, 0.88, 0.88)  # box behind a placeholder
DARK = (0.15, 0.15, 0.15)  # box over a face, QR code, ID card or dropped image
BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)

_CATALOG_KEYS = (
    "OpenAction", "AA", "Names", "Dests", "Outlines", "PageLabels", "StructTreeRoot",
    "MarkInfo", "Metadata", "AcroForm", "OCProperties", "PieceInfo", "Threads", "SpiderInfo",
    "URI", "Collection", "Perms", "Legal",
)  # fmt: skip
_PAGE_KEYS = (
    "AA", "Annots", "Thumb", "B", "PieceInfo", "Metadata", "StructParents", "SeparationInfo",
)  # fmt: skip


@dataclass(slots=True)
class SanitizedPdf:
    data: bytes
    session: str  # vault session holding the placeholders; pass it to check_reply
    sha256: str  # of the input file
    pages: int
    masked: dict[str, int] = field(default_factory=dict)  # placeholders drawn, by type
    removed: dict[str, int] = field(default_factory=dict)  # what was removed, counts only
    warnings: list[str] = field(default_factory=list)  # e.g. possible prompt injection

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_bytes(self.data)
        return path


def _import_pymupdf():
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise ImportError("sanitised PDFs need the `sanitize` extra (PyMuPDF)") from exc
    return pymupdf


def _is_white(color) -> bool:
    if not color:
        return False
    c = tuple(color)
    if len(c) == 4:  # CMYK
        return all(v <= 0.05 for v in c)
    return all(v >= 0.95 for v in c)


def _center(r):
    return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


def _inside(pt, r) -> bool:
    return r[0] <= pt[0] <= r[2] and r[1] <= pt[1] <= r[3]


def _field_label(name: str) -> str:
    """A form field's name as words: "dateOfBirth", "date_of_birth", "form1[0].DOB[0]" ->
    "date of birth", "dob". Empty when it has no letters."""
    last = re.split(r"[.]", re.sub(r"\[\d+\]", "", name))[-1]
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", last)
    words = re.sub(r"[^A-Za-z]+", " ", words).strip().casefold()
    return words if len(words) >= 2 else ""


def _merge_rects(rects: list, pymupdf) -> list:
    """Join character boxes into one box per line run."""
    out: list = []
    for r in rects:
        r = pymupdf.Rect(r)
        if out:
            last = out[-1]
            same_line = abs((last.y0 + last.y1) / 2 - (r.y0 + r.y1) / 2) < max(1.0, last.height / 2)
            if same_line and r.x0 >= last.x0 - 1 and r.x0 - last.x1 < max(2.0, last.height * 1.5):
                out[-1] = last | r
                continue
        out.append(r)
    return out


def _unspace(text: str, cmap: list) -> tuple[str, list]:
    """Join letter-spaced runs (comb-box form fields); the character map follows."""
    joined, index = unspace(text)
    return (text, cmap) if index is None else (joined, [cmap[i] for i in index])


def _covered_by(r, boxes) -> bool:
    c = _center(r)
    return any(_inside(c, b) for b in boxes)


def _shrink(r, pymupdf, fx: float = 0.2, fy: float = 0.2):
    """A box slightly inside the character, so the redaction does not touch its neighbours."""
    r = pymupdf.Rect(r)
    dx, dy = r.width * fx, r.height * fy
    return pymupdf.Rect(r.x0 + dx, r.y0 + dy, r.x1 - dx, r.y1 - dy)


def _font_size(label: str, rect, font) -> float:
    width = font.text_length(label, fontsize=1) or 1
    return max(2.0, min(rect.height / 1.2, (rect.width - 2) / width * 0.95, 12.0))


@dataclass(slots=True)
class _PagePlan:
    remove: list = field(default_factory=list)  # hidden/covered character boxes, no fill
    pii: list = field(default_factory=list)  # (rect, placeholder) from the text layer
    boxes: list = field(default_factory=list)  # (rect, label, style) from image checks
    hidden_art: list = field(default_factory=list)  # images/drawings in a layer that was off
    has_text_or_art: bool = False
    drawn: list = field(default_factory=list)  # boxes guard drew (placeholders, labels, forms)


class _Sanitizer:
    def __init__(self, guard: Guard, session: str, opts: SanitizeOptions, ocr: OcrConfig):
        self.pymupdf = _import_pymupdf()
        self.guard = guard
        self.session = session
        self.opts = opts
        self.ocr = ocr
        self.masked: Counter = Counter()
        self.removed: Counter = Counter()
        self.warnings: list[str] = []  # from the masking receipts (injection), no values
        self.faces = self._face_detector()
        # Labels are drawn with guard's own embedded font under a random resource name: a
        # page font called "helv" with a lying ToUnicode map would otherwise garble them.
        self.font = self.pymupdf.Font("helv")
        self.font_name = "GuardF" + secrets.token_hex(4)
        self._labels: list[tuple[Any, str, tuple]] = []

    # --- setup ----------------------------------------------------------------------------

    def _face_detector(self) -> FaceDetector | None:
        return load_face_detector(self.opts)

    def open(self, data: bytes):
        pymupdf = self.pymupdf
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise SanitizeError(f"not a readable PDF ({type(exc).__name__})") from exc
        if not doc.is_pdf:
            raise SanitizeError("not a PDF")
        if doc.needs_pass and not doc.authenticate(""):
            raise SanitizeError("encrypted PDF: a password is needed")
        if doc.version_count > 1:  # incremental updates: older versions are not saved
            self.removed["old_versions"] += doc.version_count - 1
        ocgs = doc.get_ocgs()
        self.off_layers = {v["name"] for v in ocgs.values() if not v["on"]}
        if ocgs:
            # With no layer configuration every layer is shown, so the checks see it all.
            doc.xref_set_key(doc.pdf_catalog(), "OCProperties", "null")
            self.removed["layers"] += len(ocgs)
        # MuPDF reads ActualText in place of the glyphs, so it must go before any text is read:
        # otherwise box positions would come from the replacement text, not the page.
        self.strip_alt_text(doc)
        # Reopen decrypted, with layers on, so later reads see the new state.
        doc = pymupdf.open(stream=doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE), filetype="pdf")
        return doc

    def strip_alt_text(self, doc) -> None:
        """Remove ActualText and alt text (dictionaries and marked content in streams)."""
        stripped = 0
        for xref in _live_xrefs(doc):
            for key in ("ActualText", "Alt"):
                if doc.xref_get_key(xref, key)[0] != "null":
                    doc.xref_set_key(xref, key, "null")
                    stripped += 1
        for xref in _content_xrefs(doc):
            new, n = _strip_marked_content(doc.xref_stream(xref) or b"")
            if n:
                doc.update_stream(xref, new)
                stripped += n
        if stripped:
            self.removed["alt_text"] += stripped

    def strip_interactive(self, doc) -> list[tuple[int, Any, str, str]]:
        """Remove comments, links and widgets; return form values (page, rect, value, field
        name)."""
        pymupdf = self.pymupdf
        text_fields = {
            pymupdf.PDF_WIDGET_TYPE_TEXT,
            pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
            pymupdf.PDF_WIDGET_TYPE_LISTBOX,
        }
        forms = []
        for page in doc:
            if page.rotation:
                page.remove_rotation()
            for w in page.widgets():
                value = w.field_value
                if w.field_type in text_fields and value not in (None, "", "Off"):
                    if isinstance(value, (list, tuple)):
                        value = ", ".join(map(str, value))
                    name = w.field_label or w.field_name or ""
                    forms.append((page.number, pymupdf.Rect(w.rect), str(value), name))
            while (w := page.first_widget) is not None:
                page.delete_widget(w)
            while (a := page.first_annot) is not None:
                if a.type[1] not in ("Popup", "Link"):
                    self.removed["comments"] += 1
                page.delete_annot(a)
            for link in page.get_links():
                page.delete_link(link)
                self.removed["links"] += 1
        self.removed["form_fields"] += len(forms)
        return forms

    # --- step 2 and 3: text layer -----------------------------------------------------------

    def classify(self, page, plan: _PagePlan):
        """Return {char key: [(state, rect)]} for every character the page draws."""
        pymupdf = self.pymupdf
        trace = page.get_texttrace()
        log = page.get_bboxlog(layers=True)
        drawings = page.get_drawings()
        plan.has_text_or_art = bool(trace or drawings)

        # Opaque things painted: (seqno, rect, is_white, is_image)
        paints: list[tuple[int, tuple, bool, bool]] = []
        for d in drawings:
            fill = d.get("fill")
            opacity = d.get("fill_opacity")
            if fill is None or "f" not in (d.get("type") or ""):
                continue
            if opacity is not None and opacity < 0.95:
                continue
            r = d["rect"]
            if r.width >= 3 and r.height >= 3:
                paints.append((d["seqno"], tuple(r), _is_white(fill), False))
        for i, (kind, r, layer) in enumerate(log):
            rr = pymupdf.Rect(r)
            if kind in ("fill-image", "fill-imgmask", "fill-shade") and rr.width >= 3:
                if rr.height >= 3:
                    paints.append((i, tuple(rr), False, True))
            if layer and layer in self.off_layers and not kind.endswith("text"):
                plan.hidden_art.append(rr)

        page_rect = tuple(page.rect)
        chars: dict[tuple, list] = defaultdict(list)
        hidden_spans = covered_spans = 0
        for span in trace:
            seq = span["seqno"]
            sb = span["bbox"]
            near = [p for p in paints if p[1][0] <= sb[2] and p[1][2] >= sb[0]
                    and p[1][1] <= sb[3] and p[1][3] >= sb[1]]  # fmt: skip
            span_hidden = (
                (span.get("layer") or "") in self.off_layers
                or span["size"] < 1.5
                or span.get("opacity", 1.0) < 0.05
            )
            invisible = span["type"] == 3
            white = _is_white(span["color"])
            any_hidden = any_covered = False
            for uc, _gid, origin, bbox in span["chars"]:
                c = _center(bbox)
                if span_hidden or not _inside(c, page_rect):
                    state = "hidden"
                elif any(p[0] > seq and _inside(c, p[1]) for p in near):
                    state = "covered"
                elif invisible:
                    under_image = any(p[0] < seq and p[3] and _inside(c, p[1]) for p in near)
                    state = "ocr_layer" if under_image else "hidden"
                elif white:
                    on_colour = any(p[0] < seq and not p[2] and _inside(c, p[1]) for p in near)
                    state = "visible" if on_colour else "hidden"
                else:
                    state = "visible"
                key = (round(origin[0], 1), round(origin[1], 1), chr(uc))
                chars[key].append((state, bbox))
                if state == "hidden":
                    any_hidden = True
                    plan.remove.append(bbox)
                elif state == "covered":
                    any_covered = True
                    plan.remove.append(bbox)
            hidden_spans += any_hidden
            covered_spans += any_covered
        self.removed["hidden_text"] += hidden_spans
        self.removed["covered_text"] += covered_spans
        if plan.hidden_art:
            self.removed["hidden_layer_art"] += len(plan.hidden_art)
        return chars

    def page_text(
        self, page, chars, text: list[str], cmap: list, keep=("visible", "ocr_layer")
    ) -> None:
        """Append the page's visible text, and one (page, rect) or None per character."""
        raw = page.get_text("rawdict")
        brk = ""  # line or block break owed before the next character
        last = None  # (baseline y, right edge x) of the last character written
        for block in raw["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                wrote = False
                for span in line["spans"]:
                    for ch in span["chars"]:
                        c = ch["c"]
                        if ch.get("synthetic"):
                            text.append(c)
                            cmap.append(None)
                            continue
                        key = (round(ch["origin"][0], 1), round(ch["origin"][1], 1), c)
                        found = chars.get(key)
                        state, bbox = found.pop(0) if found else ("visible", ch["bbox"])
                        if state not in keep:
                            continue
                        if brk:
                            # Letters drawn one by one (comb-box form fields) arrive as
                            # separate blocks on one baseline: keep them on one line.
                            y, x = ch["origin"][1], ch["origin"][0]
                            size = ch["bbox"][3] - ch["bbox"][1]
                            same = (
                                last is not None
                                and abs(y - last[0]) < 1.0
                                and last[1] - 0.5 <= x < last[1] + 2 * size
                            )
                            for b in " " if same else brk:
                                text.append(b)
                                cmap.append(None)
                            brk = ""
                        text.append(c)
                        cmap.append((page.number, bbox))
                        last = (ch["origin"][1], ch["bbox"][2])
                        wrote = True
                if wrote:
                    brk = "\n"
            if brk:
                brk = "\n\n"
        if brk or text:
            text.append("\n\n")
            cmap.extend([None, None])

    def mask_text(self, text: str, cmap: list, plans: dict[int, _PagePlan]) -> None:
        if not text.strip():
            return
        text, cmap = _unspace(text, cmap)
        m = self.guard.mask(text, self.session, source="document")
        add_warnings(self.warnings, m.receipt.warnings)
        for ent, name in zip(m.entities, m.placeholders, strict=True):
            self.masked[ent.type] += 1
            by_page: dict[int, list] = defaultdict(list)
            for k in range(ent.start, ent.end):
                if cmap[k] is not None:
                    by_page[cmap[k][0]].append(cmap[k][1])
            label = name
            for pno in sorted(by_page):
                for r in _merge_rects(by_page[pno], self.pymupdf):
                    plans[pno].pii.append((r, label))
                    label = ""  # the placeholder is drawn once, in the first box

    def late_sweep(self, doc) -> None:
        """Values learned after the text pass (OCR of images and scanned pages) are swept back
        over the text layer, so every copy of a value in the vault is covered."""
        from guard.masking.sweep import label_type, sweep

        known = [(label_type(p), v) for p, v in self.guard.vault.items(self.session).items()]
        if not known:
            return
        plans = {page.number: _PagePlan() for page in doc}
        text: list[str] = []
        cmap: list = []
        counted = Counter(self.removed)  # re-classifying must not count removals twice
        for page in doc:
            chars = self.classify(page, plans[page.number])
            # Covered too: text over an image guard covered whole now lies under guard's own
            # box, and a value learned late must still go from the text layer.
            self.page_text(page, chars, text, cmap, ("visible", "ocr_layer", "covered"))
        self.removed = counted
        joined, cmap = _unspace("".join(text), cmap)
        for ent in sweep(joined, known, []):
            name = self.guard.placeholders.placeholder_for(self.session, ent)
            self.masked[ent.type] += 1
            by_page: dict[int, list] = defaultdict(list)
            for k in range(ent.start, ent.end):
                if cmap[k] is not None:
                    by_page[cmap[k][0]].append(cmap[k][1])
            label = name
            for pno in sorted(by_page):
                for r in _merge_rects(by_page[pno], self.pymupdf):
                    plans[pno].pii.append((r, label))
                    label = ""
        for page in doc:
            plan = plans[page.number]
            if plan.pii:
                plan.remove = []  # hidden text went in the first pass
                self.apply_text(page, plan)

    def apply_text(self, page, plan: _PagePlan) -> None:
        pymupdf = self.pymupdf
        if plan.remove:
            for r in plan.remove:
                page.add_redact_annot(_shrink(r, pymupdf), fill=False, cross_out=False)
            self._apply(
                page,
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )
        if plan.pii:
            for r, label in plan.pii:
                box = _shrink(r, pymupdf, fx=0.0, fy=0.12)
                plan.drawn.append(box)
                self._redact_box(page, box, label, LIGHT, BLACK)
            # Pixels under the value go too: an OCR layer's image shows the same value.
            self._apply(
                page,
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )

    def _redact_box(self, page, rect, label: str, fill, color) -> None:
        page.add_redact_annot(rect, fill=fill, cross_out=False)
        if label:
            self._labels.append((self.pymupdf.Rect(rect), label, color))

    def _use_font(self, page) -> None:
        # Asked of the page, not remembered: a later redaction pass drops the font from the
        # page's resources when no text uses it any more (found in the phase-24 sweep).
        if not any(f[4] == self.font_name for f in page.get_fonts()):
            page.insert_font(fontname=self.font_name, fontbuffer=self.font.buffer)

    def _apply(self, page, **kwargs) -> None:
        """Apply the page's redactions, then draw the pending labels on top."""
        page.apply_redactions(**kwargs)
        labels, self._labels = self._labels, []
        if labels:
            self._use_font(page)
        for rect, label, color in labels:
            size = _font_size(label, rect, self.font)
            y = rect.y0 + (rect.height + size * 0.7) / 2
            page.insert_text(
                (rect.x0 + 1, y), label, fontname=self.font_name, fontsize=size, color=color
            )

    # --- step 4: images -------------------------------------------------------------------

    def image_jobs(self, doc) -> list[tuple[int, Any, int, int]]:
        """(page, clip rect, render dpi, native pixel size) for each placed image. Rendering
        waits for `image_boxes`, a few at a time: a 150-page scan rendered up front at 300 dpi
        held about 4 GB."""
        pymupdf = self.pymupdf
        jobs = []
        for page in doc:
            for info in page.get_image_info(xrefs=True):
                full = pymupdf.Rect(info["bbox"])
                clip = full & page.rect
                if clip.is_empty or clip.width < 4 or clip.height < 4:
                    continue
                native = info["width"] / max(full.width / 72, 1e-3)
                dpi = int(min(max(native, 72), self.opts.max_image_dpi))
                jobs.append((page.number, clip, dpi, min(info["width"], info["height"])))
        return jobs

    def image_boxes(self, doc, jobs, plans: dict[int, _PagePlan]) -> None:
        drop = self.opts.images == "drop"
        step = max(1, self.opts.workers * 2)  # bounded memory, as in verify_pages
        for start in range(0, len(jobs), step):
            part = jobs[start : start + step]
            if drop:
                scans: list[ImageScan | None] = [None] * len(part)
            else:
                imgs = []
                for pno, clip, dpi, _ in part:
                    pix = doc[pno].get_pixmap(clip=clip, dpi=dpi, alpha=False)
                    imgs.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
                    del pix
                with ThreadPoolExecutor(max_workers=self.opts.workers) as pool:
                    scans = list(pool.map(lambda im: scan_image(im, self.ocr, self.faces), imgs))
                del imgs
            for (pno, clip, _, native_px), res in zip(part, scans, strict=True):
                self._image_result(plans[pno], clip, native_px, res, drop)

    def _image_result(self, plan: _PagePlan, clip, native_px: int, res, drop: bool) -> None:
        """Boxes for one scanned image: the whole image, or its QR codes, faces and values."""
        pymupdf = self.pymupdf
        whole = None
        if drop:
            whole = ("[IMAGE]", "images_dropped")
        elif res is None or res.error:
            whole = ("[IMAGE]", "images_failed")
        elif res.id_card:
            whole = ("[ID CARD]", "id_card_images")
        elif self.opts.low_conf_fallback and low_confidence(res.words):
            whole = ("[IMAGE]", "images_low_ocr_confidence")
        elif self.faces is None and native_px >= FACE_MIN_IMAGE_PX:
            whole = ("[IMAGE]", "images_dropped_no_face_model")
        if whole:
            plan.boxes.append((clip, whole[0], "dark"))
            self.removed[whole[1]] += 1
            return
        sx, sy = clip.width / res.size[0], clip.height / res.size[1]

        def to_page(b, sx=sx, sy=sy, clip=clip):
            r = pymupdf.Rect(clip.x0 + b[0] * sx, clip.y0 + b[1] * sy,
                             clip.x0 + b[2] * sx, clip.y0 + b[3] * sy)  # fmt: skip
            return r & clip

        for b in res.qr_boxes:
            plan.boxes.append((to_page(b), "[QR]", "dark"))
            self.removed["qr_codes"] += 1
        for b in res.faces:
            plan.boxes.append((to_page(b), "[FACE]", "dark"))
            self.removed["faces"] += 1
        for r, label in self.mask_words(res.words, to_page, self.opts.label_rule):
            plan.boxes.append((r, label, "light"))
            self.removed["image_text_values"] += 1

    def mask_words(self, words: list[Word], to_page, labels: bool = False) -> list[tuple[Any, str]]:
        """Run the detectors on OCR words; return page boxes with their placeholders. `labels`
        adds the label rule (images only: page OCR must match the masked text layer)."""
        out = []
        groups = mask_word_groups(
            self.guard, self.session, words, self.masked, labels, self.warnings
        )
        for idx, name, rule in groups:
            if rule == "label":
                self.removed["label_rule_values"] += 1
            label = name
            for r in _merge_rects([to_page(words[i].box) for i in idx], self.pymupdf):
                out.append((r, label))
                label = ""
        return out

    def apply_boxes(self, page, plan: _PagePlan) -> None:
        pymupdf = self.pymupdf
        boxes, hidden_art = plan.boxes, plan.hidden_art
        if not boxes and not hidden_art:
            return
        plan.drawn += [r for r, _, _ in boxes]
        for r in hidden_art:
            page.add_redact_annot(r, fill=False, cross_out=False)
        for r, label, style in boxes:
            if style == "dark":
                self._redact_box(page, r, label, DARK, WHITE)
            else:
                self._redact_box(page, r, label, LIGHT, BLACK)
        self._apply(
            page,
            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
            text=pymupdf.PDF_REDACT_TEXT_NONE,
        )

    # --- step 5: forms ----------------------------------------------------------------------

    def draw_forms(self, doc, forms, plans: dict[int, _PagePlan]) -> None:
        for pno, rect, value, name in forms:
            # The field's name is the value's label: a bare "14/07/1993" is no date of birth,
            # "dob: 14/07/1993" is. Only the value is drawn back.
            label = _field_label(name)
            text = f"{label}: {value}" if label else value
            masked = self.guard.mask(text, self.session, source="document")
            add_warnings(self.warnings, masked.receipt.warnings)
            for e in masked.entities:
                self.masked[e.type] += 1
            shown = masked.text
            if label and shown.startswith(label + ": "):
                shown = shown[len(label) + 2 :]
            page = doc[pno]
            plans[pno].drawn.append(rect)
            self._use_font(page)
            try:
                shown.encode("latin-1")
                size = min(rect.height * 0.7, 11.0)
                while (
                    size >= 4
                    and page.insert_textbox(rect, shown, fontname=self.font_name, fontsize=size) < 0
                ):
                    size -= 1
            except UnicodeEncodeError:  # Helvetica cannot draw it; HTML boxes can (shaped)
                page.insert_htmlbox(rect, html.escape(shown))

    # --- step 6: page OCR -----------------------------------------------------------------

    def verify_pages(self, doc, plans: dict[int, _PagePlan], pages: list[int]) -> None:
        pymupdf = self.pymupdf
        dpi = self.opts.verify_dpi
        for start in range(0, len(pages), max(1, self.opts.workers * 2)):  # bounded memory
            chunk = pages[start : start + self.opts.workers * 2]
            imgs = []
            for pno in chunk:
                pix = doc[pno].get_pixmap(dpi=dpi, alpha=False)
                imgs.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            with ThreadPoolExecutor(max_workers=self.opts.workers) as pool:
                found = list(pool.map(lambda im: ocr_words(im, self.ocr, second_pass=False), imgs))
            for pno, words in zip(chunk, found, strict=True):
                page = doc[pno]
                scale = 72 / dpi

                def to_page(b, s=scale, page=page):
                    return pymupdf.Rect(b[0] * s, b[1] * s, b[2] * s, b[3] * s) & page.rect

                # Skip what guard drew itself: its placeholders must not be masked again.
                drawn = [r + (-1, -1, 1, 1) for r in plans[pno].drawn]
                words = [w for w in words if not _covered_by(to_page(w.box), drawn)]
                boxes = [(r, label, "light") for r, label in self.mask_words(words, to_page)]
                if not boxes:
                    continue
                self.removed["found_by_page_ocr"] += len(boxes)
                for r, label, _ in boxes:
                    self._redact_box(page, r, label, LIGHT, BLACK)
                self._apply(
                    page,
                    images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                    graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                    text=pymupdf.PDF_REDACT_TEXT_REMOVE,
                )

    # --- step 7: document-level cleanup -------------------------------------------------------

    def strip_jpeg_metadata(self, doc) -> None:
        for xref in _live_xrefs(doc):
            if doc.xref_get_key(xref, "Subtype")[1] != "/Image":
                continue
            if "DCTDecode" not in doc.xref_get_key(xref, "Filter")[1]:
                continue
            raw = doc.xref_stream_raw(xref)
            clean = _clean_jpeg(raw)
            if clean != raw:
                doc.update_stream(xref, clean, compress=False)
                doc.xref_set_key(xref, "Filter", "/DCTDecode")
                self.removed["image_metadata"] += 1

    def cleanup(self, doc) -> None:
        if doc.embfile_count():
            self.removed["attachments"] += doc.embfile_count()
        if doc.get_toc():
            self.removed["bookmarks"] += len(doc.get_toc())
        if any(v for k, v in (doc.metadata or {}).items() if k not in ("format", "encryption")):
            self.removed["metadata"] += 1
        if doc.get_xml_metadata():
            self.removed["xmp_metadata"] += 1
        doc.scrub(
            attached_files=True, clean_pages=True, embedded_files=True, hidden_text=True,
            javascript=True, metadata=True, redactions=True, remove_links=True,
            reset_fields=True, reset_responses=True, thumbnails=True, xml_metadata=True,
        )  # fmt: skip
        doc.set_toc([])
        _drop_keys(doc, doc.pdf_catalog(), _CATALOG_KEYS)
        for page in doc:
            _drop_keys(doc, page.xref, _PAGE_KEYS)

    # --- step 8: self-check -------------------------------------------------------------------

    def self_check(self, out: bytes) -> Counter:
        """Re-read the output with guard's extractor (a second parser) and look for leaks."""
        import pdfplumber
        from pypdf import PdfReader

        from guard.extract.pdf import _metadata, _old_versions, _page_text, _painted_over

        leaks: Counter = Counter()
        reader = PdfReader(io.BytesIO(out))
        texts = [("metadata", _metadata(reader))]
        visible = []
        with pdfplumber.open(io.BytesIO(out)) as pdf:
            for page in pdf.pages:
                painted = _painted_over(page)
                v = _page_text(page, "visible", painted)
                visible.append(v)
                texts.append(("page", v))
                texts.append(("hidden_text", _page_text(page, "hidden", painted)))
                texts.append(("covered_text", _page_text(page, "covered", painted)))
        texts += [("old_version", t) for t in _old_versions(out, "\n".join(visible))]
        if reader.attachments:
            leaks["attachments"] += len(reader.attachments)
        leaks["annotations"] += sum(1 for p in reader.pages if p.get("/Annots"))
        leaks["form_fields"] += len(reader.get_fields() or {})

        doc = self.pymupdf.open(stream=out, filetype="pdf")
        for xref in _live_xrefs(doc):
            obj = doc.xref_object(xref, compressed=True)
            if "/ActualText" in obj or "/JavaScript" in obj or "/EmbeddedFile" in obj:
                leaks["hidden_objects"] += 1
        for xref in _content_xrefs(doc):
            if b"/ActualText" in (doc.xref_stream(xref) or b""):
                leaks["hidden_objects"] += 1

        leaks += text_leaks(self.guard, self.session, texts)
        return +leaks


_NULL_KEY = re.compile(r"/[A-Za-z]+ ?null\b")


def _live_xrefs(doc):
    """Object numbers that can be loaded: a damaged file can list objects that are missing
    (an object that cannot be loaded cannot be shown either)."""
    for xref in range(1, doc.xref_length()):
        try:
            doc.xref_object(xref, compressed=True)
        except Exception:  # noqa: BLE001 - pymupdf raises its own format errors
            continue
        yield xref


def _drop_keys(doc, xref: int, keys: tuple[str, ...]) -> None:
    """Delete dictionary keys. `xref_set_key(.., "null")` alone leaves `/Key null` behind."""
    present = [k for k in keys if doc.xref_get_key(xref, k)[0] != "null"]
    if not present:
        return
    for key in present:
        doc.xref_set_key(xref, key, "null")
    doc.update_object(xref, _NULL_KEY.sub("", doc.xref_object(xref, compressed=True)))


def _content_xrefs(doc) -> set[int]:
    """Page content streams and form XObjects (both can hold marked content)."""
    xrefs = {x for page in doc for x in page.get_contents()}
    for xref in _live_xrefs(doc):
        if doc.xref_get_key(xref, "Subtype")[1] == "/Form" and doc.xref_is_stream(xref):
            xrefs.add(xref)
    return xrefs


_MC_DICT = re.compile(rb"<<((?:[^<>]|<[^<>]*>|<<(?:[^<>]|<[^<>]*>)*>>)*)>>(\s*BDC)")
_MC_KEYS = re.compile(
    rb"/(?:ActualText|Alt|E)\s*(?:\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>)"
)


def _strip_marked_content(data: bytes) -> tuple[bytes, int]:
    """Drop ActualText, Alt and E (expansion) entries from inline marked-content dicts."""
    count = 0

    def fix(m: re.Match) -> bytes:
        nonlocal count
        body, n = _MC_KEYS.subn(b"", m.group(1))
        count += n
        return b"<<" + body + b">>" + m.group(2)

    if b"BDC" not in data:
        return data, 0
    return _MC_DICT.sub(fix, data), count


def _clean_jpeg(data: bytes) -> bytes:
    """Drop EXIF/XMP (APP1), IPTC (APP13), comments and other APP segments from a JPEG.
    Keeps JFIF (APP0), ICC colour (APP2) and Adobe (APP14), which decoding needs."""
    if data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return _reencode_jpeg(data)
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0xDA:  # start of scan: the rest is image data
            out += data[i:]
            return bytes(out)
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            out += data[i : i + 2]
            i += 2
            continue
        seglen = int.from_bytes(data[i + 2 : i + 4], "big")
        drop = marker in (0xE1, 0xED, 0xFE) or (0xE3 <= marker <= 0xEF and marker != 0xEE)
        if not drop:
            out += data[i : i + 2 + seglen]
        i += 2 + seglen
    return _reencode_jpeg(data)


def _reencode_jpeg(data: bytes) -> bytes:
    """Malformed marker layout: decode and save again without metadata."""
    img = Image.open(io.BytesIO(data))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def sanitize_pdf(
    guard: Guard,
    data: bytes | str | Path,
    session: str | None = None,
    options: SanitizeOptions | None = None,
) -> SanitizedPdf:
    """Return a copy of the PDF with personal data removed in place (see module docstring).

    Raises GuardBlocked if policy blocks the document, SanitizeError if it cannot be cleaned
    safely (encrypted, unreadable, or personal data still found in the self-check)."""
    import hashlib

    opts = options or SanitizeOptions()
    check_options(guard, opts)
    if not isinstance(data, bytes):
        data = Path(data).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    session = session or f"doc:{sha}"
    ocr = ocr_config(guard, opts)
    s = _Sanitizer(guard, session, opts, ocr)

    doc = s.open(data)
    forms = s.strip_interactive(doc)
    s.strip_jpeg_metadata(doc)

    plans = {page.number: _PagePlan() for page in doc}
    text: list[str] = []
    cmap: list = []
    for page in doc:
        chars = s.classify(page, plans[page.number])
        s.page_text(page, chars, text, cmap)
    s.mask_text("".join(text), cmap, plans)
    for page in doc:
        s.apply_text(page, plans[page.number])

    s.image_boxes(doc, s.image_jobs(doc), plans)
    for page in doc:
        s.apply_boxes(page, plans[page.number])
    s.draw_forms(doc, forms, plans)

    if opts.verify_ocr:
        form_pages = {pno for pno, *_ in forms}
        pages = [n for n, p in plans.items() if p.has_text_or_art or n in form_pages]
        s.verify_pages(doc, plans, pages)
    s.late_sweep(doc)

    s.cleanup(doc)
    pages = doc.page_count
    out = doc.tobytes(garbage=4, deflate=True, clean=True, encryption=s.pymupdf.PDF_ENCRYPT_NONE)
    leaks = s.self_check(out)
    if leaks:
        raise SanitizeError("personal data still found after sanitising", leaks)
    return SanitizedPdf(
        out, session, sha, pages, dict(s.masked), dict(+s.removed), list(s.warnings)
    )


__all__ = ["SanitizeError", "SanitizeOptions", "SanitizedPdf", "sanitize_pdf"]
