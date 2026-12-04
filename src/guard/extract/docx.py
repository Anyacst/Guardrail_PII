"""DOCX extraction, read straight from the file's XML (no extra library).

Visible (sent after masking): body paragraphs and tables, headers, footers, footnotes,
endnotes, and comments. Hidden (scanned and counted, never sent): author/company metadata,
text formatted as hidden (directly or through a style), white text on no background, text
under 1.5 pt (the same rules as PDFs), tracked deletions (still stored in the file), and
images (checked for ID cards, QR codes and EXIF like images in PDFs).
"""

from __future__ import annotations

import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree as ET

from guard.extract.document import Document
from guard.extract.image import OcrConfig, analyze_image, open_image

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_PART_BYTES = 50_000_000  # refuse parts that expand beyond this (zip-bomb guard)
MAX_TOTAL_BYTES = 200_000_000  # and files whose parts add up to more than this
MAX_PARTS = 5_000
_EXTRA_PARTS = (
    (re.compile(r"word/header\d*\.xml"), "Header"),
    (re.compile(r"word/footer\d*\.xml"), "Footer"),
    (re.compile(r"word/footnotes\.xml"), "Footnotes"),
    (re.compile(r"word/endnotes\.xml"), "Endnotes"),
)


def is_docx(data: bytes) -> bool:
    if data[:2] != b"PK":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return "word/document.xml" in z.namelist()
    except zipfile.BadZipFile:
        return False


def _read(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > MAX_PART_BYTES:
        raise ValueError(f"{name}: part too large ({info.file_size} bytes)")
    return z.read(name)


def _on(el: ET.Element | None) -> bool | None:
    if el is None:
        return None
    return el.get(f"{W}val", "true") not in ("0", "false", "off")


def _props(rpr: ET.Element | None) -> dict:
    """The run properties that decide whether a reader can see text."""
    if rpr is None:
        return {}
    out: dict = {}
    vanish = _on(rpr.find(f"{W}vanish"))
    if vanish is not None:
        out["vanish"] = vanish
    color = rpr.find(f"{W}color")
    if color is not None:
        out["white"] = _is_white(color.get(f"{W}val", "")) or (
            color.get(f"{W}themeColor", "") in ("background1", "light1")
        )
    sz = rpr.find(f"{W}sz")
    if sz is not None and (sz.get(f"{W}val") or "").isdigit():
        out["sz"] = int(sz.get(f"{W}val"))  # half-points
    if _has_background(rpr):
        out["background"] = True
    return out


def _is_white(hex_color: str) -> bool:
    h = hex_color.strip().lstrip("#")
    if len(h) != 6:
        return False
    try:
        return all(int(h[i : i + 2], 16) >= 0xF2 for i in (0, 2, 4))
    except ValueError:
        return False


def _has_background(pr: ET.Element) -> bool:
    shd = pr.find(f"{W}shd")
    fill = shd.get(f"{W}fill", "auto") if shd is not None else "auto"
    hl = pr.find(f"{W}highlight")
    return (fill not in ("auto", "") and not _is_white(fill)) or (
        hl is not None and hl.get(f"{W}val", "none") not in ("none", "white")
    )


class Styles:
    """Run properties from word/styles.xml: defaults, paragraph and character styles,
    following `basedOn` chains."""

    def __init__(self, xml: bytes | None = None) -> None:
        self.defaults: dict = {}
        self._raw: dict[str, tuple[str | None, dict]] = {}
        self._cache: dict[str, dict] = {}
        if not xml:
            return
        root = ET.fromstring(xml)
        d = root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
        self.defaults = _props(d)
        for st in root.iter(f"{W}style"):
            sid = st.get(f"{W}styleId")
            based = st.find(f"{W}basedOn")
            if sid:
                parent = based.get(f"{W}val") if based is not None else None
                self._raw[sid] = (parent, _props(st.find(f"{W}rPr")))

    def get(self, sid: str | None, depth: int = 0) -> dict:
        if not sid or sid not in self._raw or depth > 20:
            return {}
        if sid not in self._cache:
            parent, own = self._raw[sid]
            self._cache[sid] = {**self.get(parent, depth + 1), **own}
        return self._cache[sid]


def _val(el: ET.Element | None, path: str) -> str | None:
    found = el.find(path) if el is not None else None
    return found.get(f"{W}val") if found is not None else None


def _run_hidden(run: ET.Element, para_props: dict, styles: Styles) -> bool:
    rpr = run.find(f"{W}rPr")
    props = {**para_props, **styles.get(_val(rpr, f"{W}rStyle")), **_props(rpr)}
    if props.get("vanish"):
        return True
    if props.get("white") and not props.get("background"):
        return True
    return props.get("sz", 24) < 3  # under 1.5 pt


def _paragraphs(
    root: ET.Element, styles: Styles | None = None
) -> tuple[list[str], list[str], list[str]]:
    """(visible lines, hidden lines, tracked-deleted lines) in document order."""
    styles = styles or Styles()
    visible, hidden, deleted = [], [], []
    for p in root.iter(f"{W}p"):
        vis, hid, dele = [], [], []
        ppr = p.find(f"{W}pPr")
        para_props = {**styles.defaults, **styles.get(_val(ppr, f"{W}pStyle"))}
        if ppr is not None and _has_background(ppr):
            para_props["background"] = True
        for run in p.iter(f"{W}r"):
            texts = [t.text or "" for t in run.iter(f"{W}t")]
            dtexts = [t.text or "" for t in run.iter(f"{W}delText")]
            if dtexts:
                dele += dtexts
            elif _run_hidden(run, para_props, styles):
                hid += texts
            else:
                vis += texts
        for bucket, parts in ((visible, vis), (hidden, hid), (deleted, dele)):
            line = "".join(parts).strip()
            if line:
                bucket.append(line)
    return visible, hidden, deleted


def _metadata(z: zipfile.ZipFile) -> str:
    parts = []
    for name in ("docProps/core.xml", "docProps/app.xml"):
        if name not in z.namelist():
            continue
        for el in ET.fromstring(_read(z, name)):
            tag = el.tag.split("}")[-1]
            if (
                el.text
                and el.text.strip()
                and tag
                in (
                    "creator",
                    "lastModifiedBy",
                    "title",
                    "subject",
                    "description",
                    "keywords",
                    "Company",
                    "Manager",
                )
            ):
                parts.append(f"{tag}: {el.text.strip()}")
    return "\n".join(parts)


def extract_docx(data: bytes, name: str, sha256: str, ocr: OcrConfig, workers: int = 4) -> Document:
    doc = Document(name=name, sha256=sha256, pages=0)  # Word files store no page breaks
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise ValueError(f"{name}: file expands too much (zip-bomb guard)")
        names = z.namelist()
        doc.add("metadata", _metadata(z))
        styles = Styles(_read(z, "word/styles.xml") if "word/styles.xml" in names else None)

        body = ET.fromstring(_read(z, "word/document.xml"))
        visible, hidden, deleted = _paragraphs(body, styles)
        doc.add("page", "\n".join(visible), label="Document text")
        doc.add("hidden_text", "\n".join(hidden))
        doc.add("old_version", "\n".join(deleted), label="tracked deletions")

        for part in sorted(names):
            for rx, label in _EXTRA_PARTS:
                if rx.fullmatch(part):
                    v, h, d = _paragraphs(ET.fromstring(_read(z, part)), styles)
                    doc.add("page", "\n".join(v), label=label)
                    doc.add("hidden_text", "\n".join(h))
                    doc.add("old_version", "\n".join(d), label="tracked deletions")

        if "word/comments.xml" in names:
            for c in ET.fromstring(_read(z, "word/comments.xml")).iter(f"{W}comment"):
                v, _, _ = _paragraphs(c, styles)
                doc.add("annotation", " ".join(v))
                author = c.get(f"{W}author")
                if author:
                    doc.add("metadata", f"comment author: {author}")

        media = [(n, _read(z, n)) for n in names if n.startswith("word/media/")]

    def run(item):
        media_name, blob = item
        try:
            return media_name, analyze_image(open_image(blob), ocr)
        except Exception:  # noqa: BLE001 - e.g. EMF/WMF drawings Pillow cannot open
            return media_name, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for media_name, res in pool.map(run, media):
            short = media_name.rsplit("/", 1)[-1]
            if res is None:
                doc.warnings.append(f"image {short} could not be analysed")
                continue
            if res.exif:
                doc.add("exif", res.exif, label=short)
            for payload in res.qr:
                doc.add("qr", payload, label=short)
            if res.id_card:
                doc.add("blocked_image", res.text or res.id_card, label=f"{short}: {res.id_card}")
    return doc
