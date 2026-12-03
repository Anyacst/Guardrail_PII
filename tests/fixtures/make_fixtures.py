"""Build the image fixtures once (needs Google Chrome for correct Devanagari).

    uv run python tests/fixtures/make_fixtures.py

All values are synthetic. The ID card is a plain SPECIMEN layout: no emblem, no logo and no
real card design, so it cannot pass for a real document.
"""

from __future__ import annotations

import base64
import io
import random
import subprocess
import tempfile
from pathlib import Path

import qrcode
from PIL import Image, ImageFilter

HERE = Path(__file__).parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

AADHAAR = "4918 2736 4507"  # synthetic, checksum-valid


def shot(html: str, width: int, height: int) -> Image.Image:
    with tempfile.TemporaryDirectory() as d:
        page, png = Path(d) / "p.html", Path(d) / "p.png"
        page.write_text(html, encoding="utf-8")
        subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--window-size={width},{height}",
                f"--screenshot={png}",
                page.as_uri(),
            ],
            check=True,
            capture_output=True,
        )
        return Image.open(png).convert("RGB")


def scanned(img: Image.Image, seed: int) -> Image.Image:
    rng = random.Random(seed)
    img = img.rotate(rng.uniform(-1.5, 1.5), expand=True, fillcolor="white")
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    px = img.load()
    for _ in range(img.width * img.height // 400):
        x, y = rng.randrange(img.width), rng.randrange(img.height)
        v = rng.randrange(120, 220)
        px[x, y] = (v, v, v)
    return img


def qr_data_uri(payload: str) -> str:
    buf = io.BytesIO()
    qrcode.make(payload).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


STYLE = "body{font-family:'Kohinoor Devanagari','Devanagari Sangam MN',Arial;margin:40px;}"

HINDI_LETTER = f"""<html><head><meta charset="utf-8"><style>{STYLE} p{{font-size:30px;line-height:1.6}}</style></head><body>
<p>सेवा में, शाखा प्रबंधक</p>
<p>मेरा नाम प्रिया शर्मा है। मेरा आधार नंबर {AADHAAR} है।</p>
<p>मेरा मोबाइल नंबर 9876543210 है। कृपया मेरा रिफंड जल्दी भेजें।</p>
<p>धन्यवाद</p></body></html>"""

ID_CARD = f"""<html><head><meta charset="utf-8"><style>{STYLE}
.card{{border:3px solid #333;border-radius:14px;padding:24px;width:760px;font-size:26px}}
.spec{{color:#c00;font-weight:bold;font-size:30px}} img{{float:right;width:190px}}</style></head><body>
<div class="card"><img src="{qr_data_uri('<PrintLetterBarcodeData uid="491827364507" name="Priya Sharma" gender="F" yob="1994"/>')}">
<div class="spec">SPECIMEN - SYNTHETIC TEST DATA</div>
<div>Government of India (test layout)</div>
<div>Priya Sharma</div><div>DOB: 12/03/1994</div><div>Female</div>
<div style="font-size:34px;margin-top:18px">{AADHAAR}</div></div></body></html>"""


def main() -> None:
    scanned(shot(HINDI_LETTER, 1100, 520), 1).save(HERE / "hindi_letter_scan.png")
    scanned(shot(ID_CARD, 900, 420), 2).save(HERE / "id_card_specimen.png")
    for f in ("hindi_letter_scan.png", "id_card_specimen.png"):
        print(f, (HERE / f).stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
