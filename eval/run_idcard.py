"""Measure ID-card detection on the synthetic card set (phase 15).

    uv run python eval/run_idcard.py

Images come from `eval/make_idcards.py` (SPECIMEN layouts, fake data). Each image is blurred
at 4 levels, OCR'd (eng+hin) and scored by:
- new: the template scorer (`guard.extract.idcard`), as `id_card_reason` uses it;
- old: the marker-word count that phase 14 replaced (copied below for comparison only).

Split A tunes the medium threshold (the one that blocks); split B is reported. Faces are not
used: the text flow has no face detector, and the cards carry a silhouette, not a face.
"""

from __future__ import annotations

import dataclasses
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageFilter

from guard.extract.idcard import classify, default_templates
from guard.extract.image import OcrConfig, ocr, read_qr

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "idcards"
RESULTS_MD = ROOT / "results" / "idcard.md"
RESULTS_JSON = ROOT / "results" / "idcard.json"
ENGINE = "auto"
TESSDATA = ROOT.parent / "models" / "tessdata"
BLUR = (0, 1, 2, 3)  # Gaussian radius in pixels
SWEEP = (3, 4, 5, 6, 7, 8, 9)
KNOWN_OVERBLOCK = {"govt_form_with_aadhaar"}

# --- old method (before phase 14), for comparison only ---------------------------------------
_OLD_MARKERS = (
    ("aadhaar", "aadhar", "आधार"),
    ("government of india", "govt of india", "govt. of india", "भारत सरकार"),
    ("unique identification", "uidai"),
    ("income tax department", "आयकर विभाग"),
    ("permanent account number",),
    ("election commission", "elector", "निर्वाचन"),
    ("year of birth", "date of birth", "dob", "जन्म तिथि", "जन्म वर्ष"),
    ("enrolment no", "vid"),
    ("republic of india", "passport"),
    ("driving licence", "driving license"),
    ("male", "female", "पुरुष", "महिला"),
)


def old_method(text: str, qr: list[str]) -> bool:
    for payload in qr:
        p = payload.strip().lower()
        if "uid=" in p or "printletterbarcodedata" in p or (p.isdigit() and len(p) > 100):
            return True
    low = text.casefold()
    if len(low.strip()) > 600:
        return False

    def has(word: str) -> bool:
        if word.isascii():
            return re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low) is not None
        return word in low

    return sum(1 for g in _OLD_MARKERS if any(has(w) for w in g)) >= 2


# --- run -----------------------------------------------------------------------------------


def analyse(item: dict, blur: int, cfg: OcrConfig) -> dict:
    img = Image.open(DATA / item["file"]).convert("RGB")
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    t0 = time.perf_counter()
    text, qr = ocr(img, cfg), read_qr(img)
    ocr_ms = 1000 * (time.perf_counter() - t0)
    t1 = time.perf_counter()
    match = classify(text, qr, size=img.size)
    score_ms = 1000 * (time.perf_counter() - t1)
    # Sanitiser path: the face detector's count is known (here taken from the generator).
    with_face = classify(text, qr, size=img.size, faces=item.get("faces", 0))
    return {
        **item,
        "name": Path(item["file"]).stem,
        "blur": blur,
        "text": text,
        "qr": qr,
        "size": img.size,
        "new": bool(match and match.is_id),
        "new_type": match.document_type if match and match.is_id else None,
        "band": match.band if match else "low",
        "score": match.score if match else 0.0,
        "evidence": list(match.evidence) if match else [],
        "newf": bool(with_face and with_face.is_id),
        "newf_type": with_face.document_type if with_face and with_face.is_id else None,
        "old": old_method(text, qr),
        "ocr_ms": ocr_ms,
        "score_ms": score_ms,
    }


def with_medium(medium: float):
    return [
        dataclasses.replace(t, thresholds={**t.thresholds, "medium": medium})
        if t.priority >= 0
        else t  # the generic fallback keeps its own threshold
        for t in default_templates()
    ]


def rate(rows: list[dict], key: str) -> str:
    if not rows:
        return "-"
    hit = sum(1 for r in rows if r[key])
    return f"{hit}/{len(rows)}"


def pct(rows: list[dict], key: str) -> float:
    return 100 * sum(1 for r in rows if r[key]) / len(rows) if rows else 0.0


def main() -> None:
    global RESULTS_MD, RESULTS_JSON, ENGINE
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="auto", choices=["auto", "apple", "tesseract"])
    ENGINE = ap.parse_args().engine
    if ENGINE == "tesseract":
        RESULTS_MD = RESULTS_MD.with_stem("idcard_tesseract")
        RESULTS_JSON = RESULTS_JSON.with_stem("idcard_tesseract")
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    cfg = OcrConfig(tessdata_dir=str(TESSDATA) if TESSDATA.exists() else None, engine=ENGINE)
    jobs = [(item, b) for item in manifest for b in BLUR]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda j: analyse(j[0], j[1], cfg), jobs))

    for r in rows:  # correct = right type for cards, nothing for other images
        r["new_ok"] = r["new_type"] == r["expected"] if r["expected"] else not r["new"]
        r["newf_ok"] = r["newf_type"] == r["expected"] if r["expected"] else not r["newf"]

    # Medium-threshold sweep (split A tunes; B is reported at the chosen value).
    sweep = []
    for m in SWEEP:
        temps = with_medium(m)
        for split in ("A", "B"):
            cards = [r for r in rows if r["split"] == split and r["expected"]]
            others = [r for r in rows if r["split"] == split and not r["expected"]]
            others = [r for r in others if r["name"] not in KNOWN_OVERBLOCK]
            det = sum(
                1 for r in cards if (c := classify(r["text"], r["qr"], r["size"], templates=temps))
                and c.is_id
            )  # fmt: skip
            fp = sum(
                1 for r in others if (c := classify(r["text"], r["qr"], r["size"], templates=temps))
                and c.is_id
            )  # fmt: skip
            sweep.append({"medium": m, "split": split, "detected": det, "cards": len(cards),
                          "false_pos": fp, "others": len(others)})  # fmt: skip

    write_results(rows, sweep)


def write_results(rows: list[dict], sweep: list[dict]) -> None:
    medium = default_templates()[0].thresholds["medium"]
    lines = [
        "# ID-card detection (phases 15 and 21)",
        "",
        "Synthetic SPECIMEN cards (`eval/make_idcards.py`), 2 layout variants: A tunes, B reports.",
        f"Each image at Gaussian blur 0-3, OCR: "
        f"{'Apple Vision' if OcrConfig(engine=ENGINE).use_apple() else 'Tesseract eng+hin'} "
        f"(`--engine {ENGINE}`). Blocks at medium = {medium:g}.",
        "Text flow: face count unknown. Sanitiser flow (`with face`): the face count comes "
        "from the generator, standing in for the face detector (tested in phase 16). The "
        "generic government ID needs a face, so it is detected only in the sanitiser flow. "
        "Generated by `eval/run_idcard.py`.",
        "",
        "## Cards detected (right type), by blur",
        "",
        "| Split | Card | "
        + " | ".join(f"blur {b}" for b in BLUR)
        + " | with face (all blurs) | old method (all blurs) |",
        "| --- | --- |" + " --- |" * (len(BLUR) + 2),
    ]
    for split in ("A", "B"):
        names = sorted({r["name"] for r in rows if r["split"] == split and r["expected"]})
        for name in names:
            cells = []
            for b in BLUR:
                (r,) = [
                    x for x in rows if x["split"] == split and x["name"] == name and x["blur"] == b
                ]
                cells.append(f"yes ({r['score']:g})" if r["new_ok"] else f"**no** ({r['score']:g})")
            olds = [x for x in rows if x["split"] == split and x["name"] == name]
            lines.append(
                f"| {split} | {name} | "
                + " | ".join(cells)
                + f" | {rate(olds, 'newf_ok')} | {rate(olds, 'old')} |"
            )

    lines += ["", "## Summary", "", "| Split | Set | new | new, with face | old |",
              "| --- | --- | --- | --- | --- |"]  # fmt: skip
    summary = {}
    for split in ("A", "B"):
        cards = [r for r in rows if r["split"] == split and r["expected"]]
        others = [r for r in rows if r["split"] == split and not r["expected"]
                  and r["name"] not in KNOWN_OVERBLOCK]  # fmt: skip
        for label, subset, key_new, key_face in (
            ("cards detected", cards, "new_ok", "newf_ok"),
            ("other images flagged (false positives)", others, "new", "newf"),
        ):
            new, face, old = rate(subset, key_new), rate(subset, key_face), rate(subset, "old")
            lines.append(
                f"| {split} | {label} | {new} ({pct(subset, key_new):.0f}%) "
                f"| {face} ({pct(subset, key_face):.0f}%) | {old} ({pct(subset, 'old'):.0f}%) |"
            )
            summary[f"{split}:{label}"] = {
                "new": pct(subset, key_new), "with_face": pct(subset, key_face),
                "old": pct(subset, "old"),
            }  # fmt: skip
        for b in BLUR:
            sub = [r for r in cards if r["blur"] == b]
            summary[f"{split}:cards blur {b}"] = {"new": pct(sub, "new_ok"), "old": pct(sub, "old")}

    over = [r for r in rows if r["name"] in KNOWN_OVERBLOCK]
    lines += [
        "",
        f"Known over-block (long government form with a valid Aadhaar): flagged "
        f"{rate(over, 'new')} times by the new method, {rate(over, 'old')} by the old one.",
        "",
        "## Other images (should not be flagged)",
        "",
        "| Split | Image | flagged at blur 0-3 (new) | with face | old |",
        "| --- | --- | --- | --- | --- |",
    ]
    for split in ("A", "B"):
        for name in sorted({r["name"] for r in rows if r["split"] == split and not r["expected"]}):
            sub = [r for r in rows if r["split"] == split and r["name"] == name]
            lines.append(
                f"| {split} | {name} | {rate(sub, 'new')} | {rate(sub, 'newf')} "
                f"| {rate(sub, 'old')} |"
            )

    lines += [
        "",
        "## Medium-threshold sweep",
        "",
        "| medium | A cards | A false pos. | B cards | B false pos. |",
        "| --- | --- | --- | --- | --- |",
    ]
    for m in SWEEP:
        a = next(s for s in sweep if s["medium"] == m and s["split"] == "A")
        b = next(s for s in sweep if s["medium"] == m and s["split"] == "B")
        cells = [f"{s['detected']}/{s['cards']} | {s['false_pos']}/{s['others']}" for s in (a, b)]
        lines.append(f"| {m} | {cells[0]} | {cells[1]} |")

    ocr_ms = sum(r["ocr_ms"] for r in rows) / len(rows)
    score_ms = sum(r["score_ms"] for r in rows) / len(rows)
    speed = f"Speed: OCR + QR {ocr_ms:.0f} ms per image; scoring {score_ms:.1f} ms per image."
    lines += ["", speed, ""]
    RESULTS_MD.write_text("\n".join(lines), encoding="utf-8")
    slim = [{k: v for k, v in r.items() if k not in ("text", "qr")} for r in rows]
    RESULTS_JSON.write_text(
        json.dumps({"summary": summary, "sweep": sweep, "rows": slim}, indent=1) + "\n",
        encoding="utf-8",
    )
    print("\n".join(lines))


if __name__ == "__main__":
    main()
