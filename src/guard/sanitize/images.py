"""Image checks for sanitised files: OCR word boxes, QR codes, faces and ID cards.

Everything here works on a PIL image and returns pixel boxes; the caller maps them to page
coordinates. No personal data is decided here: OCR words go back to the caller, which runs the
same detectors (and vault session) as for text.
"""

from __future__ import annotations

import re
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
    image: Image.Image,
    config: OcrConfig,
    block_offset: int = 0,
    strip: bool = False,
    sparse: bool = False,
) -> list[Word]:
    import pytesseract

    cfg = config.tesseract_config()
    if sparse:
        cfg += " --psm 11"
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
    paper = 255
    if ink.mean() > 127:  # light text on a dark background: the gaps looked like box sides
        ink, paper = 255 - ink, 0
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
    grey[rules > 0] = paper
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


def _read(image: Image.Image, config: OcrConfig, second_pass: bool) -> list[Word]:
    words = _words(image, config)
    found = box_strips(image, words)
    strips: list[Box] = []
    if found:
        cleaned, strips = found
        boxed = [w for n, st in enumerate(strips) for w in _strip_words(cleaned, st, config, n)]
        words = [w for w in words if not any(_inside(w.box, st) for st in strips)] + boxed
    if second_pass:  # rows of letter boxes have their own reading above
        extra = [
            w for w in _second_pass(image, config) if not any(_inside(w.box, st) for st in strips)
        ]
        words += _new_lines(words, extra)
    return words


def _new_lines(first: list[Word], second: list[Word]) -> list[Word]:
    """Second-pass lines that add something: lines where the first pass read nothing, and lines
    it read differently ("Date of beth: 1407/1993" against "Date of birth: 14/07/1993"). Both
    readings then go to the detectors; a line read the same is dropped."""
    lines: dict[tuple, list[Word]] = {}
    for w in second:
        lines.setdefault(w.line, []).append(w)
    out = []
    for line in lines.values():
        under = [v for v in first if any(_overlaps(w.box, v.box) for w in line)]
        if not under:  # a line the first pass missed: its own block, judged by low_confidence
            out += [Word(w.text, w.box, (w.line[0] + NEW_LINE_SHIFT, *w.line[1:]), w.conf)
                    for w in line]  # fmt: skip
        elif _letters(line) != _letters(under):
            out += line
    return out


def _letters(words: list[Word]) -> str:
    return "".join(c for w in sorted(words, key=lambda w: w.box[0]) for c in w.text if c.isalnum())


def ocr_words(image: Image.Image, config: OcrConfig, second_pass: bool = True) -> list[Word]:
    """Words with their boxes (`pytesseract.image_to_data`), in the image's own pixels.

    - Tilted text (a phone photo, a skewed scan) is straightened first: Tesseract reads little
      beyond a few degrees, and a value it cannot read cannot be covered.
    - Text on its side or upside down is turned upright when the first reading is poor.
    - Letters written one per box (comb fields) are read again with the box rules removed.
    - `second_pass` reads a cleaned copy too (denoised, light evened out, contrast stretched,
      upscaled, sparse mode) and adds the lines the first pass missed or read differently:
      noise, small text and uneven light lose values in the first pass alone.
    """
    flat = flatten(image)
    if config.use_apple():
        return _apple_words(flat, config)
    angle = skew_angle(flat)
    work, back = flat, None
    if angle:
        work, back = _rotated(flat, angle)
    words = _read(work, config, second_pass)
    if _poor(words):
        turned = _orientation(work, config)
        if turned:
            work2, back2 = _rotated(
                work, -turned
            )  # OSD says clockwise; OpenCV turns anti-clockwise
            words2 = _read(work2, config, second_pass)
            if _content(words2) > _content(words):
                words = [_moved(w, back2, work.size) for w in words2]
    if back is not None:
        words = [_moved(w, back, flat.size) for w in words]
    return words


def _apple_words(image: Image.Image, config: OcrConfig) -> list[Word]:
    """Apple Vision words (phase 24). Vision reads tilted, turned, blurred and noisy text
    itself, so the Tesseract repair steps are skipped. Vision's confidence does not show
    misreads of tiny text, so a word gets confidence 0 when its line is unsure (too low or in
    the wrong script, `apple_ocr.unsure`) and 95 otherwise; `low_confidence` then works as with
    Tesseract. Rows of letter boxes still get their strip reading."""
    from guard.extract.apple_ocr import read_lines, unsure

    words = [
        Word(text, box, (n, 1, 1), 0.0 if unsure(line) else 95.0)
        for n, line in enumerate(read_lines(image))
        for text, box in line.words
    ]
    found = box_strips(image, words)
    if found:
        cleaned, strips = found
        boxed = [w for n, st in enumerate(strips) for w in _strip_words(cleaned, st, config, n)]
        words = [w for w in words if not any(_inside(w.box, st) for st in strips)] + boxed
    return words


# --- tilted and turned text ---------------------------------------------------------------------
SKEW_MIN = 1.0  # degrees: below this Tesseract reads fine
SKEW_MAX = 45.0
SKEW_GAIN = 1.15  # the best angle must sharpen the row profile this much over 0 degrees
SKEW_SIDE = 800  # the angle is searched on a copy at most this big
SKEW_LINES = 0.6  # row ink density must vary this much (std / mean): text lines and gaps
POOR_WORDS = 5  # fewer confident content words than this: try other orientations


def _ink(image: Image.Image, side: int):
    """Binary mask of the text ink, on a copy at most `side` px: pixels clearly darker (or, for
    light text on a dark ground, lighter) than their surroundings. A local threshold, so a
    shadow or uneven light is not taken for ink."""
    import cv2
    import numpy as np

    g = np.asarray(image.convert("L"))
    k = min(1.0, side / max(g.shape))
    if k < 1:
        size = (round(g.shape[1] * k), round(g.shape[0] * k))
        g = cv2.resize(g, size, interpolation=cv2.INTER_AREA)
    block = 31
    dark = cv2.adaptiveThreshold(g, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, 15)
    light = cv2.adaptiveThreshold(255 - g, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
                                  block, 15)  # fmt: skip
    return dark if dark.mean() <= light.mean() else light


def skew_angle(image: Image.Image) -> float:
    """Angle (degrees, counter-clockwise) that makes text lines horizontal, or 0. Found by
    rotating the ink and keeping the angle whose rows alternate most sharply between ink and
    gaps (text lines). Rows are compared by ink density, so the empty corners a rotation
    leaves do not count; a picture without text lines gives 0."""
    import cv2
    import numpy as np

    ink = _ink(image, SKEW_SIDE).astype(np.float32)
    if ink.sum() < 200:
        return 0.0
    h, w = ink.shape
    centre = (w / 2, h / 2)
    ones = np.ones_like(ink)

    def density(a: float):
        m = cv2.getRotationMatrix2D(centre, a, 1.0)
        rows = cv2.warpAffine(ink, m, (w, h), flags=cv2.INTER_NEAREST).sum(axis=1)
        cover = cv2.warpAffine(ones, m, (w, h), flags=cv2.INTER_NEAREST).sum(axis=1)
        keep = cover > 0.5 * w * min(1.0, h / w)
        return rows[keep] / cover[keep]

    def score(a: float) -> float:
        d = density(a)
        return float(np.var(d)) if d.size else 0.0

    flat = score(0.0)
    angles = np.arange(-SKEW_MAX, SKEW_MAX + 0.1, 1.0)
    best = max(angles, key=score)
    best = max(np.arange(best - 0.8, best + 0.81, 0.2), key=score)
    d = density(best)
    lines = d.size > 0 and float(d.std()) >= SKEW_LINES * float(d.mean())
    if not lines or abs(best) < SKEW_MIN or abs(best) > SKEW_MAX - 1:
        return 0.0
    if score(best) < SKEW_GAIN * flat:
        return 0.0
    cols = ink.T.sum(axis=1) / h  # text in columns (sideways): leave it to the orientation check
    if float(np.var(cols)) > score(best):
        return 0.0
    return float(round(best, 1))


def _rotated(image: Image.Image, angle: float):
    """The image rotated by `angle` (canvas grown, white corners) and the 2x3 matrix that
    maps its pixels back to the input."""
    import cv2
    import numpy as np

    a = np.asarray(image.convert("RGB"))
    h, w = a.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos + 0.5), int(h * cos + w * sin + 0.5)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    out = cv2.warpAffine(a, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
    return Image.fromarray(out), cv2.invertAffineTransform(m)


def _moved(w: Word, back, size: tuple[int, int]) -> Word:
    """A word box from a rotated copy, as the axis-aligned box around it in the input."""
    import numpy as np

    x0, y0, x1, y1 = w.box
    pts = np.array([[x0, y0, 1], [x1, y0, 1], [x1, y1, 1], [x0, y1, 1]], float) @ back.T
    bx = (
        max(0, int(pts[:, 0].min())),
        max(0, int(pts[:, 1].min())),
        min(size[0], int(np.ceil(pts[:, 0].max()))),
        min(size[1], int(np.ceil(pts[:, 1].max()))),
    )
    return Word(w.text, bx, w.line, w.conf)


def _content(words: list[Word]) -> int:
    return sum(1 for w in words if w.conf >= 60 and sum(c.isalnum() for c in w.text) >= 3)


def _poor(words: list[Word]) -> bool:
    """Little read, or many unsure words (the same share as the low-confidence fallback in
    `sanitize.common`): sideways text gives Tesseract's Hindi model confident-looking noise."""
    content = [w for w in words if sum(c.isalnum() for c in w.text) >= 2]
    unsure = [w for w in content if w.conf < 60]
    return _content(words) < POOR_WORDS or (len(unsure) >= 3 and len(unsure) >= 0.15 * len(content))


def _orientation(image: Image.Image, config: OcrConfig) -> int:
    """Degrees (90, 180, 270) to turn the image upright, per Tesseract's orientation check
    (`osd.traineddata`), or 0 when unknown."""
    import pytesseract

    try:
        osd = pytesseract.image_to_osd(
            image, config=f"--psm 0 -c min_characters_to_try=10 {config.tesseract_config()}"
        )
    except Exception:  # noqa: BLE001 - no osd data or too little text: keep as is
        return 0
    found = re.search(r"Rotate: (\d+)", osd)
    turn = int(found.group(1)) if found else 0
    return turn if turn in (90, 180, 270) else 0


# --- second pass --------------------------------------------------------------------------------
SECOND_BLOCK = 20_000  # line ids of second-pass words start here (no clash)
NEW_LINE_SHIFT = 10_000  # second-pass lines where the first pass read nothing: 30_000 and up
NEW_LINE_BLOCK = SECOND_BLOCK + NEW_LINE_SHIFT
SECOND_SIDE = 1600  # small images are upscaled to this long side for the second pass


def _even_light(grey: Image.Image) -> Image.Image:
    """Divide out the background (a heavy blur of the image): shadows and uneven light from a
    phone photo make Tesseract's page layout give up on the whole image."""
    import cv2
    import numpy as np

    g = np.asarray(grey).astype(np.float32)
    bg = cv2.GaussianBlur(g, (0, 0), max(15.0, max(g.shape) / 40))
    return Image.fromarray(np.clip(g / np.maximum(bg, 1.0) * 235, 0, 255).astype(np.uint8))


def _second_pass(image: Image.Image, config: OcrConfig) -> list[Word]:
    from PIL import ImageFilter, ImageOps

    grey = _even_light(image.convert("L").filter(ImageFilter.MedianFilter(3)))
    grey = ImageOps.autocontrast(grey, cutoff=1)
    k = max(1.0, SECOND_SIDE / max(grey.size))
    if k > 1:
        grey = grey.resize((round(grey.width * k), round(grey.height * k)), Image.LANCZOS)
    words = _words(grey, config, SECOND_BLOCK, sparse=True)
    if k == 1:
        return words
    return [
        Word(w.text, tuple(int(v / k) for v in w.box), w.line, w.conf)  # type: ignore[arg-type]
        for w in words
    ]


def _overlaps(a: Box, b: Box) -> bool:
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return False
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1
    return ix * iy / small > 0.3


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
        # Words inside a QR code or face are covered anyway; read from QR modules they are
        # noise that would trip the low-confidence fallback.
        covered = res.qr_boxes + res.faces
        res.words = [w for w in res.words if not any(_inside(w.box, b) for b in covered)]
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
