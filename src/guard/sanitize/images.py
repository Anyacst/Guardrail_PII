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

from guard.extract.image import OcrConfig, id_card_reason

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


def ocr_words(image: Image.Image, config: OcrConfig) -> list[Word]:
    """Words with their boxes (`pytesseract.image_to_data`)."""
    import pytesseract

    d = pytesseract.image_to_data(
        image.convert("RGB"),
        lang=config.resolved_languages(),
        config=config.tesseract_config(),
        output_type=pytesseract.Output.DICT,
    )
    words = []
    for i, text in enumerate(d["text"]):
        if not text or not text.strip() or str(d["conf"][i]) == "-1":
            continue
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        line = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        conf = float(d["conf"][i])
        words.append(Word(text.strip(), (x, y, x + w, y + h), line, conf))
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


def find_qr(image: Image.Image) -> tuple[list[str], list[Box]]:
    """Decoded payloads and boxes of QR codes. A code that is found but cannot be decoded
    still gets a box: it is covered either way."""
    import cv2
    import numpy as np

    arr = np.array(image.convert("RGB"))
    det = cv2.QRCodeDetector()
    payloads: list[str] = []
    boxes: list[Box] = []

    def add_box(pts) -> None:
        pts = np.asarray(pts).reshape(-1, 2)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        pad = 0.08 * max(x1 - x0, y1 - y0)  # quiet zone
        boxes.append((int(x0 - pad), int(y0 - pad), int(x1 + pad), int(y1 + pad)))

    ok, decoded, points, _ = det.detectAndDecodeMulti(arr)
    if points is not None:
        for j, pts in enumerate(points):
            add_box(pts)
            if ok and j < len(decoded) and decoded[j]:
                payloads.append(decoded[j])
    if not boxes:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        for candidate in (arr, binary):
            text, pts, _ = det.detectAndDecode(candidate)
            if pts is not None:
                add_box(pts)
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
        img = image.convert("RGB")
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
        res.id_card = id_card_reason(
            words_to_text(res.words)[0],
            res.qr_payloads,
            size=image.size,
            faces=len(res.faces) if faces is not None else None,
        )
    except Exception as exc:  # noqa: BLE001 - any failure means the image is dropped
        res.error = type(exc).__name__
    return res
