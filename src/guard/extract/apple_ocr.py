"""Apple Vision OCR (phase 24): on-device text recognition on macOS.

Optional: needs the `apple-ocr` extra (`pyobjc-framework-Vision`). Nothing leaves the Mac; the
model runs on the Neural Engine. `ocr_engine: auto` uses it when `available()` is true, and
Tesseract otherwise (see `guard.extract.image.OcrConfig`).

Vision returns text lines with one confidence each (0-1). Word boxes come from each word's
character range in its line, so callers get the same word-level boxes as from Tesseract.
Vision's confidence is 1.0 even on misread tiny text, so `unsure()` also uses the line height:
on the phase-24 probe every line under 12 px had misreads and every line of 12 px or more
was read exactly.
"""

from __future__ import annotations

import io
import math
import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image

_WORD = re.compile(r"\S+")
# Vision returns Cyrillic and Greek look-alikes inside Latin text, even with English only
# ("АВСPE1234F" with Cyrillic А, В, С): the PAN pattern then misses it. guard's scripts are
# Latin and Devanagari, so look-alikes are always folded, with Д read for a script D ("ДOB:").
# One letter for one letter: word offsets in the line stay valid.
_LATIN = str.maketrans(
    "АВСЕНІЈКМОРЅТХУДаеорсухіјѕһԁΑΒΕΖΗΙΚΜΝΟΡΤΥΧαεικνορτυχ",
    "ABCEHIJKMOPSTXYDaeopcyxijshdABEZHIKMNOPTYXaeikvoptux",
)

Box = tuple[int, int, int, int]


@dataclass(slots=True)
class AppleLine:
    text: str
    conf: float  # Vision's confidence for the line, 0-1
    box: Box
    height: float  # line height in pixels, measured across the (possibly tilted) line
    words: list[tuple[str, Box]] = field(default_factory=list)


@lru_cache(maxsize=1)
def available() -> bool:
    """True on macOS with the Vision bindings installed."""
    if sys.platform != "darwin":
        return False
    try:
        import Foundation  # noqa: F401
        import Vision  # noqa: F401
    except Exception:  # noqa: BLE001 - missing or broken bindings: use Tesseract
        return False
    return True


def _utf16(text: str, i: int) -> int:
    """Python index -> NSString (UTF-16) index."""
    return len(text[:i].encode("utf-16-le")) // 2


def _box(rect_obs, w: int, h: int) -> Box:
    """A Vision quadrilateral (normalised, origin bottom left) as a pixel box."""
    pts = [rect_obs.topLeft(), rect_obs.topRight(), rect_obs.bottomRight(), rect_obs.bottomLeft()]
    xs = [p.x * w for p in pts]
    ys = [(1 - p.y) * h for p in pts]
    return (
        max(0, int(min(xs))),
        max(0, int(min(ys))),
        min(w, math.ceil(max(xs))),
        min(h, math.ceil(max(ys))),
    )


def _height(obs, w: int, h: int) -> float:
    tl, bl = obs.topLeft(), obs.bottomLeft()
    return math.hypot((tl.x - bl.x) * w, (tl.y - bl.y) * h)


def read_lines(image: Image.Image) -> list[AppleLine]:
    """Text lines in reading order, with word boxes in the image's pixels. Raises when Vision
    fails (the caller fails closed)."""
    import objc
    import Vision
    from Foundation import NSData

    buf = io.BytesIO()
    image.convert("RGB").save(buf, "PNG")
    data = buf.getvalue()
    w, h = image.size
    lines: list[AppleLine] = []
    with objc.autorelease_pool():
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        # Detected per image: an en-US + hi-IN list read Devanagari as Latin, hi-IN first
        # lost English on blurred text; detection matched the better of both (phase 24 probe).
        req.setAutomaticallyDetectsLanguage_(True)
        req.setUsesLanguageCorrection_(False)  # IDs and numbers must not be "corrected"
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
            NSData.dataWithBytes_length_(data, len(data)), None
        )
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError("Apple Vision text recognition failed")
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            cand = cands[0]
            raw = str(cand.string())
            text = raw.translate(_LATIN)
            line = AppleLine(text, float(cand.confidence()), _box(obs, w, h), _height(obs, w, h))
            for m in _WORD.finditer(text):
                start = _utf16(raw, m.start())
                length = _utf16(raw, m.end()) - start
                rect, _ = cand.boundingBoxForRange_error_((start, length), None)
                line.words.append((m.group(), _box(rect, w, h) if rect is not None else line.box))
            lines.append(line)
    return lines


MIN_HEIGHT = 12.0  # px: lower lines were misread with full confidence (phase-24 probe)
MIN_CONF = 0.4  # Vision gives 0.3 to text read in the wrong script, 0.5 to correct Hindi


def unsure(line: AppleLine) -> bool:
    return line.height < MIN_HEIGHT or line.conf < MIN_CONF


def read_text(image: Image.Image) -> str:
    return "\n".join(line.text for line in read_lines(image))
