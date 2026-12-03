"""Score guard (and the Presidio baseline) on the evaluation sets.

    uv run python eval/run_eval.py                      # guard only
    uv run --group eval python eval/run_eval.py --baseline presidio

Metrics
- Precision / recall / F1 per entity type and per language. A prediction matches a gold
  entity when the type is the same and the spans overlap ("lenient"); exact-span numbers
  are reported too ("strict").
- Leak rate: share of gold entities not fully hidden by the predicted spans, whatever type
  they were given. This is the privacy number: a mislabelled but hidden value did not leak.
- False-mask rate: share of negative samples (no PII) where anything was flagged.
- Round trip (guard only): share of samples where restore(mask(text)) == text.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

DATA = Path(__file__).parent / "data"
RESULTS = Path(__file__).parent / "results"

Span = tuple[str, int, int]  # (type, start, end)


def load(names: list[str]) -> list[dict]:
    rows = []
    for name in names:
        with (DATA / f"{name}.jsonl").open(encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows


# --- systems -----------------------------------------------------------------------------


LOCAL_MODEL = Path(__file__).parent.parent / "models" / "chitragupta-pii-indic"


def guard_system(mode: str = "lite") -> tuple[str, Callable[[str], list[Span]]]:
    from guard import Guard, GuardConfig
    from guard.sdk import default_rails

    cfg = {"mode": mode}
    if mode != "lite" and (LOCAL_MODEL / "model.safetensors").exists():
        cfg["ner_model"] = str(LOCAL_MODEL)
    config = GuardConfig.from_dict(cfg)
    rails = default_rails(config)  # built once: the model loads once, not per sample

    def predict(text: str) -> list[Span]:
        m = Guard(config, rails=rails).mask(text, "eval")  # fresh vault per sample
        return [(e.type, e.start, e.end) for e in m.entities]

    return f"guard ({mode})", predict


PRESIDIO_MAP = {
    "IN_AADHAAR": "AADHAAR",
    "IN_PAN": "PAN",
    "IN_GSTIN": "GSTIN",
    "IN_VEHICLE_REGISTRATION": "VEHICLE",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "CREDIT_CARD": "CARD",
    "PERSON": "PERSON",
    "LOCATION": "ADDRESS",
    "DATE_TIME": "DOB",
    "US_BANK_NUMBER": "BANK_ACCOUNT",
}


def presidio_system(threshold: float = 0.5) -> tuple[str, Callable[[str], list[Span]]]:
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_analyzer.predefined_recognizers import (
        InAadhaarRecognizer,
        InGstinRecognizer,
        InPanRecognizer,
        InPassportRecognizer,
        InVehicleRegistrationRecognizer,
        InVoterRecognizer,
    )

    nlp = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        }
    ).create_engine()
    analyzer = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
    for rec in (
        InAadhaarRecognizer,
        InGstinRecognizer,
        InPanRecognizer,
        InPassportRecognizer,
        InVehicleRegistrationRecognizer,
        InVoterRecognizer,
    ):
        analyzer.registry.add_recognizer(rec())

    def predict(text: str) -> list[Span]:
        res = analyzer.analyze(text=text, language="en", score_threshold=threshold)
        # Unmapped types (URL, ORGANIZATION...) still hide text, so they count for leaks.
        return [(PRESIDIO_MAP.get(r.entity_type, "OTHER"), r.start, r.end) for r in res]

    return f"presidio (threshold {threshold})", predict


# --- scoring -----------------------------------------------------------------------------


def match(gold: list[Span], pred: list[Span], strict: bool) -> tuple[list, list, list]:
    """Greedy one-to-one matching. Returns (tp pairs, unmatched gold, unmatched pred)."""
    used: set[int] = set()
    tp, fn = [], []
    for g in gold:
        hit = None
        for i, p in enumerate(pred):
            if i in used or p[0] != g[0]:
                continue
            ok = (p[1], p[2]) == (g[1], g[2]) if strict else p[1] < g[2] and g[1] < p[2]
            if ok:
                hit = i
                break
        if hit is None:
            fn.append(g)
        else:
            used.add(hit)
            tp.append((g, pred[hit]))
    fp = [p for i, p in enumerate(pred) if i not in used and p[0] != "OTHER"]
    return tp, fn, fp


def covered(g: Span, pred: list[Span]) -> bool:
    need = set(range(g[1], g[2]))
    for _, s, e in pred:
        need -= set(range(s, e))
    return not need


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f}


def evaluate(rows: list[dict], name: str, predict: Callable[[str], list[Span]]) -> dict:
    by_type: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    by_lang: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    strict_all = [0, 0, 0]
    leaked = total_gold = neg_flagged = neg_total = 0
    misses: list[dict] = []
    t0 = time.perf_counter()
    for row in rows:
        gold = [(e["type"], e["start"], e["end"]) for e in row["entities"]]
        pred = predict(row["text"])
        tp, fn, fp = match(gold, pred, strict=False)
        for counts, key in ((by_type, None), (by_lang, row["lang"])):
            for g, _ in tp:
                counts[key or g[0]][0] += 1
            for p in fp:
                counts[key or p[0]][1] += 1
            for g in fn:
                counts[key or g[0]][2] += 1
        stp, sfn, sfp = match(gold, pred, strict=True)
        strict_all[0] += len(stp)
        strict_all[1] += len(sfp)
        strict_all[2] += len(sfn)
        for g in gold:
            total_gold += 1
            if not covered(g, pred):
                leaked += 1
                misses.append({"id": row["id"], "type": g[0], "text": row["text"][g[1] : g[2]]})
        if row["lang"] == "negative":
            neg_total += 1
            neg_flagged += bool(pred)
    elapsed = time.perf_counter() - t0

    all_counts = [sum(v[i] for v in by_type.values()) for i in range(3)]
    return {
        "system": name,
        "samples": len(rows),
        "gold_entities": total_gold,
        "overall_lenient": prf(*all_counts),
        "overall_strict": prf(*strict_all),
        "by_type": {k: prf(*v) for k, v in sorted(by_type.items())},
        "by_language": {k: prf(*v) for k, v in sorted(by_lang.items())},
        "leak_rate": leaked / total_gold if total_gold else 0.0,
        "leaked": leaked,
        "false_mask_rate": neg_flagged / neg_total if neg_total else 0.0,
        "ms_per_sample": 1000 * elapsed / len(rows),
        "leak_examples": misses[:40],
    }


def round_trip(rows: list[dict]) -> float:
    from guard import Guard

    ok = 0
    for row in rows:
        g = Guard()
        ok += g.restore(g.mask(row["text"], "rt").text, "rt").text == row["text"]
    return ok / len(rows)


# --- report ------------------------------------------------------------------------------


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def to_markdown(dataset: str, results: list[dict], rt: float) -> str:
    out = [f"### {dataset}\n"]
    out.append(
        "| System | Precision | Recall | F1 | Strict F1 | Leak rate | False-mask rate | ms/sample |"
    )
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in results:
        o, s = r["overall_lenient"], r["overall_strict"]
        out.append(
            f"| {r['system']} | {pct(o['precision'])} | {pct(o['recall'])} | {pct(o['f1'])} | "
            f"{pct(s['f1'])} | {pct(r['leak_rate'])} ({r['leaked']}/{r['gold_entities']}) | "
            f"{pct(r['false_mask_rate'])} | {r['ms_per_sample']:.1f} |"
        )
    out.append(f"\nguard round trip (restore(mask(x)) == x): {pct(rt)}\n")
    types = sorted({t for r in results for t in r["by_type"]})
    head = " | ".join(f"{r['system']} P / R" for r in results)
    out.append(f"| Type | {head} |")
    out.append("| --- | " + " | ".join("---" for _ in results) + " |")
    for t in types:
        cells = []
        for r in results:
            m = r["by_type"].get(t)
            cells.append(f"{pct(m['precision'])} / {pct(m['recall'])}" if m else "-")
        out.append(f"| {t} | " + " | ".join(cells) + " |")
    langs = sorted({lang for r in results for lang in r["by_language"]})
    out.append(f"\n| Language | {head} |")
    out.append("| --- | " + " | ".join("---" for _ in results) + " |")
    for lang in langs:
        cells = []
        for r in results:
            m = r["by_language"].get(lang)
            cells.append(f"{pct(m['precision'])} / {pct(m['recall'])}" if m else "-")
        out.append(f"| {lang} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", choices=["presidio"], action="append", default=[])
    ap.add_argument("--sets", nargs="+", default=["synthetic", "handwritten"])
    ap.add_argument("--mode", nargs="+", default=["lite"], choices=["lite", "standard"])
    args = ap.parse_args()

    systems = [guard_system(m) for m in args.mode]
    if "presidio" in args.baseline:
        systems.append(presidio_system())

    RESULTS.mkdir(parents=True, exist_ok=True)
    md = [
        "# Evaluation results\n",
        "Generated by `eval/run_eval.py`. Matching: same type and "
        "overlapping span (strict = exact span). Leak rate counts gold entities not fully "
        "hidden by any prediction.\n",
    ]
    everything = {}
    for dataset in args.sets:
        rows = load([dataset])
        results = [evaluate(rows, name, fn) for name, fn in systems]
        rt = round_trip(rows)
        everything[dataset] = {"results": results, "guard_round_trip": rt}
        md.append(to_markdown(f"{dataset} ({len(rows)} samples)", results, rt))
        for r in results:
            o = r["overall_lenient"]
            print(
                f"{dataset:12s} {r['system']:28s} P {pct(o['precision']):>6} "
                f"R {pct(o['recall']):>6} F1 {pct(o['f1']):>6} leak {pct(r['leak_rate']):>6} "
                f"false-mask {pct(r['false_mask_rate']):>6}"
            )
        print(f"{dataset:12s} guard round trip {pct(rt)}")

    (RESULTS / "results.json").write_text(json.dumps(everything, indent=2, ensure_ascii=False))
    (RESULTS / "results.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nwrote {RESULTS / 'results.md'}")


if __name__ == "__main__":
    main()
