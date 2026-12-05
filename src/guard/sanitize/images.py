"""Image checks for sanitised files: OCR word boxes, QR codes, faces and ID cards.

Everything here works on a PIL image and returns pixel boxes; the caller maps them to page
coordinates. No personal data is decided here: OCR words go back to the caller, which runs the
same detectors (and vault session) as for text.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from guard.extract.image import OcrConfig, card_like, flatten, id_card_reason, ocr_sparse

Box = tuple[int, int, int, int]  # x0, y0, x1, y1 in pixels

MIN_FACE_PX = 24  # an image smaller than this on its short side cannot show a usable face
FACE_PAD = (0.2, 0.25)  # widen face boxes so hair, ears and chin are covered too


@dataclass(slots=True)
class Word:
    text: str
    box: Box
    line: tuple[int, int, int]  # Tesseract (block, paragraph, line)
    conf: float = 100.0  # Tesseract word confidence, 0-100


@dataclass(slots=True)
class ImageScan:
    size: tuple[int, int]
    words: list[Word] = field(default_factory=list)
    faces: list[Box] = field(default_factory=list)
    qr_boxes: list[Box] = field(default_factory=list)
    qr_payloads: list[str] = field(default_factory=list)
    id_card: str | None = None
    error: str | None = None  # analysis failed: the caller must drop the image whole


MIN_BOX_SIDES = 8  # short vertical rules before an image counts as a boxed form
STRIP_BLOCK = 10_000  # line ids of words read from box strips start here (no clash)
STRIP_SCALE = 2  # box strips are upscaled before their own OCR pass


STRIP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@.-/,"


def _words(
    image: Image.Image, config: OcrConfig, block_offset: int = 0, strip: bool = False
) -> list[Word]:
    import pytesseract

    cfg = config.tesseract_config()
    if strip:  # one line of boxed letters; leftovers of the removed rules are not letters
        cfg += f" --psm 13 -c tessedit_char_whitelist={STRIP_CHARS}"
    d = pytesseract.image_to_data(
        image,
        lang="eng" if strip else config.resolved_languages(),
        config=cfg.strip(),
        output_type=pytesseract.Output.DICT,
    )
    words = []
    for i, text in enumerate(d["text"]):
        if not text or not text.strip() or str(d["conf"][i]) == "-1":
            continue
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        line = (d["block_num"][i] + block_offset, d["par_num"][i], d["line_num"][i])
        conf = float(d["conf"][i])
        words.append(Word(text.strip(), (x, y, x + w, y + h), line, conf))
    return words


def _text_height(words: list[Word], ink) -> int:
    """Typical letter height: from the first OCR pass, else from the ink's small blobs."""
    import statistics

    import cv2

    tall = [w.box[3] - w.box[1] for w in words if sum(c.isalnum() for c in w.text) >= 2]
    if tall:
        return int(statistics.median(tall))
    blobs = [
        s[3] for s in cv2.connectedComponentsWithStats(ink)[2][1:] if 6 <= s[3] < ink.shape[0] / 4
    ]
    return int(sorted(blobs)[len(blobs) * 3 // 10]) if blobs else 20


def box_strips(image: Image.Image, words: list[Word] | None = None):
    """Rows of letter boxes (comb fields) and the image with all form rules removed, or
    None if the image has few boxes. Only straight runs longer than 1.5 letter heights are
    removed, so letters keep their strokes."""
    import cv2
    import numpy as np

    grey = np.array(image.convert("L"))
    ink = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    h = ink.shape[0]
    k = max(12, int(1.5 * _text_height(words or [], ink)) + 1)
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((k, 1), np.uint8))
    sides = [s for s in cv2.connectedComponentsWithStats(vertical)[2][1:] if s[3] < h / 3]
    if len(sides) < MIN_BOX_SIDES:  # box sides, not page borders
        return None
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, k), np.uint8))
    rules = cv2.dilate(vertical | horizontal, np.ones((3, 3), np.uint8))
    # A strip: neighbouring box sides of the same height on one row.
    sides = sorted((int(x), int(y), int(x + w), int(y + hh)) for x, y, w, hh, _ in sides)
    strips: list[list[int]] = []
    for x0, y0, x1, y1 in sorted(sides, key=lambda b: (b[1] // max(1, k), b[0])):
        for st in strips:
            same_row = abs(st[1] - y0) < k / 2 and abs(st[3] - y1) < k / 2
            if same_row and x0 - st[2] < 3 * (y1 - y0):
                st[2], st[1], st[3] = max(st[2], x1), min(st[1], y0), max(st[3], y1)
                break
        else:
            strips.append([x0, y0, x1, y1])
    strips = [st for st in strips if st[2] - st[0] > 2 * (st[3] - st[1])]  # 3+ boxes wide
    grey[rules > 0] = 255
    return Image.fromarray(grey), [tuple(st) for st in strips]


def without_box_lines(image: Image.Image, words: list[Word] | None = None) -> Image.Image | None:
    found = box_strips(image, words)
    return found[0] if found else None


def _strip_words(cleaned: Image.Image, strip: Box, config: OcrConfig, n: int) -> list[Word]:
    """OCR one strip alone, rules removed, upscaled, as one raw line (`--psm 13`): the
    letter gaps of comb fields break the usual modes into fragments ("AK TPS661 2L"), while
    the raw-line mode reads "AKTPS6612L" and still splits words at an empty box."""
    x0, y0, x1, y1 = strip
    crop = cleaned.crop((x0, y0, x1, y1))
    crop = crop.resize((crop.width * STRIP_SCALE, crop.height * STRIP_SCALE), Image.LANCZOS)
    out = []
    for w in _words(crop, config, STRIP_BLOCK + n, strip=True):
        bx = [v // STRIP_SCALE for v in w.box]
        box = (bx[0] + x0, bx[1] + y0, bx[2] + x0, bx[3] + y0)
        out.append(Word(w.text, box, (STRIP_BLOCK + n, 1, 1), w.conf))
    return out


def _inside(box: Box, area: Box) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def ocr_words(image: Image.Image, config: OcrConfig) -> list[Word]:
    """Words with their boxes (`pytesseract.image_to_data`). Letters written one per box
    (comb fields) are lost to Tesseract while the box sides are there: in an image with box
    strips, each strip is read again without its rules and replaces the first pass there."""
    flat = flatten(image)
    words = _words(flat, config)
    found = box_strips(flat, words)
    if found:
        cleaned, strips = found
        boxed = [w for n, st in enumerate(strips) for w in _strip_words(cleaned, st, config, n)]
        words = [w for w in words if not any(_inside(w.box, st) for st in strips)] + boxed
    return words


def words_to_text(words: list[Word]) -> tuple[str, list[int]]:
    """One text line per Tesseract line, and for each character the index of its word
    (-1 for the spaces and newlines put between words)."""
    parts: list[str] = []
    owner: list[int] = []
    prev = None
    for i, w in enumerate(words):
        if prev is not None:
            # OCR often splits "name@bank" at the "@": join it back so UPI and email match.
            joined = w.line == prev and (w.text.startswith("@") or words[i - 1].text.endswith("@"))
            if not joined:
                parts.append(" " if w.line == prev else "\n")
                owner.append(-1)
        parts.append(w.text)
        owner.extend([i] * len(w.text))
        prev = w.line
    return "".join(parts), owner


def _confirmed(arr, box: Box) -> bool:
    """A second detector (OpenCV's ArUco-based one) also sees a QR code at `box`. The first
    detector alone sometimes boxes seals and guilloche patterns: covering those hid real
    content (a "phantom" QR on a scanned letter, a seal on a card)."""
    import cv2

    x0, y0, x1, y1 = box
    m = int(0.15 * max(x1 - x0, y1 - y0))
    h, w = arr.shape[:2]
    crop = arr[max(0, y0 - m) : min(h, y1 + m), max(0, x0 - m) : min(w, x1 + m)]
    if crop.size == 0:
        return False
    ok, _ = cv2.QRCodeDetectorAruco().detect(crop)
    return bool(ok)


def find_qr(image: Image.Image) -> tuple[list[str], list[Box]]:
    """Decoded payloads and boxes of QR codes. A code that is found but cannot be decoded
    still gets a box when a second detector confirms it: it is covered either way."""
    import cv2
    import numpy as np

    arr = np.array(flatten(image))
    det = cv2.QRCodeDetector()
    payloads: list[str] = []
    boxes: list[Box] = []

    def add_box(pts, decoded: bool = True) -> None:
        pts = np.asarray(pts).reshape(-1, 2)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        pad = 0.08 * max(x1 - x0, y1 - y0)  # quiet zone
        box = (int(x0 - pad), int(y0 - pad), int(x1 + pad), int(y1 + pad))
        if decoded or _confirmed(arr, box):
            boxes.append(box)

    ok, decoded, points, _ = det.detectAndDecodeMulti(arr)
    if points is not None:
        for j, pts in enumerate(points):
            text = decoded[j] if ok and j < len(decoded) else ""
            add_box(pts, bool(text))
            if text:
                payloads.append(text)
    if not boxes:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        for candidate in (arr, binary):
            text, pts, _ = det.detectAndDecode(candidate)
            if pts is not None:
                add_box(pts, bool(text))
                if text:
                    payloads.append(text)
                break
    return payloads, boxes


class FaceDetector:
    """OpenCV YuNet face *detection* (where a face is, never whose face it is).

    One network per thread: OpenCV detector objects must not be shared between threads."""

    def __init__(self, model_path: str | Path, score: float = 0.5) -> None:
        self.model_path = str(model_path)
        self.score = score
        self._local = threading.local()
        self._net()  # fail now, not on the first image, if the model cannot load

    def _net(self):
        net = getattr(self._local, "net", None)
        if net is None:
            import cv2

            net = cv2.FaceDetectorYN.create(self.model_path, "", (320, 320), self.score, 0.3)
            self._local.net = net
        return net

    def detect(self, image: Image.Image, max_side: int = 1280) -> list[Box]:
        import cv2
        import numpy as np

        w, h = image.size
        scale = min(1.0, max_side / max(w, h))
        img = flatten(image)
        if scale < 1.0:
            img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))))
        arr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        net = self._net()
        net.setInputSize((arr.shape[1], arr.shape[0]))
        _, faces = net.detect(arr)
        boxes: list[Box] = []
        for f in faces if faces is not None else []:
            x, y, fw, fh = (float(v) / scale for v in f[:4])
            px, py = fw * FACE_PAD[0], fh * FACE_PAD[1]
            boxes.append((int(x - px), int(y - py), int(x + fw + px), int(y + fh + py)))
        return boxes


def scan_image(
    image: Image.Image, config: OcrConfig, faces: FaceDetector | None = None
) -> ImageScan:
    """QR codes, OCR words, ID-card check and faces. Never raises: a failure is reported in
    `error` so the caller can drop the image (fail closed)."""
    res = ImageScan(size=image.size)
    try:
        res.qr_payloads, res.qr_boxes = find_qr(image)
        res.words = ocr_words(image, config)
        if faces is not None and min(image.size) >= MIN_FACE_PX:
            res.faces = faces.detect(image)
        text = words_to_text(res.words)[0]
        n_faces = len(res.faces) if faces is not None else None
        res.id_card = id_card_reason(text, res.qr_payloads, size=image.size, faces=n_faces)
        if res.id_card is None and card_like(text, len(res.qr_boxes), n_faces):
            res.id_card = id_card_reason(
                ocr_sparse(image, config), res.qr_payloads, size=image.size, faces=n_faces
            )
    except Exception as exc:  # noqa: BLE001 - any failure means the image is dropped
        res.error = type(exc).__name__
    return res
