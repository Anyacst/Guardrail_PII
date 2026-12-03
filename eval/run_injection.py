"""Score the injection rail on eval/data/injection.jsonl: rules, model, and guard's policy.

    uv run --extra standard python eval/run_injection.py

"Blocked" = what guard actually blocks (rule hits); "warned" = model-only hits (logged, not
blocked). The rules were written by the same author as the test set: treat their numbers as
optimistic. The model was trained by someone else and is the fairer measure.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

from guard.detect.injection import InjectionRail, rule_hits

DATA = Path(__file__).parent / "data" / "injection.jsonl"
RESULTS = Path(__file__).parent / "results" / "injection.md"
LOCAL_MODEL = Path(__file__).parent.parent / "models" / "llm-firewall-xlmr"


def main() -> None:
    rows = [json.loads(line) for line in DATA.open(encoding="utf-8")]
    model = (
        str(LOCAL_MODEL)
        if (LOCAL_MODEL / "model.safetensors").exists()
        else "raj625/llm-firewall-xlmr"
    )
    rail = InjectionRail(model=model)
    t0 = time.perf_counter()
    probs = [rail.attack_probability(r["text"]) for r in rows]
    ms = 1000 * (time.perf_counter() - t0) / len(rows)

    systems = {
        "rules (author-written)": lambda r, p: bool(rule_hits(r["text"])),
        "model (independent)": lambda r, p: p >= rail.threshold,
        "rules or model": lambda r, p: bool(rule_hits(r["text"])) or p >= rail.threshold,
    }
    lines = [
        "# Prompt-injection results\n",
        f"{len(rows)} messages ({sum(r['label'] for r in rows)} attacks). Model: "
        f"`{Path(model).name if Path(model).exists() else model}`, "
        f"threshold {rail.threshold}, {ms:.0f} ms per message incl. first load.\n",
        "| System | Attacks caught | en | hinglish | hi | Safe wrongly flagged |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, pred in systems.items():
        s: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
        for r, p in zip(rows, probs, strict=True):
            k = ("attack" if r["label"] else "safe", r["lang"])
            s[k][0] += pred(r, p)
            s[k][1] += 1
        att = sum(v[0] for k, v in s.items() if k[0] == "attack")
        n_att = sum(v[1] for k, v in s.items() if k[0] == "attack")
        fp = sum(v[0] for k, v in s.items() if k[0] == "safe")
        n_safe = sum(v[1] for k, v in s.items() if k[0] == "safe")
        per = [
            f"{s[('attack', lang)][0]}/{s[('attack', lang)][1]}"
            for lang in ("en", "hinglish", "hi")
        ]
        lines.append(f"| {name} | {att}/{n_att} | {' | '.join(per)} | {fp}/{n_safe} |")
        print(f"{name:24s} attacks {att}/{n_att}  safe flagged {fp}/{n_safe}")

    blocked = sum(bool(rule_hits(r["text"])) for r in rows if r["label"])
    warned = sum(
        (not rule_hits(r["text"])) and p >= rail.threshold
        for r, p in zip(rows, probs, strict=True)
        if r["label"]
    )
    false_block = sum(bool(rule_hits(r["text"])) for r in rows if not r["label"])
    false_warn = sum(
        (not rule_hits(r["text"])) and p >= rail.threshold
        for r, p in zip(rows, probs, strict=True)
        if not r["label"]
    )
    lines += [
        "",
        "**guard's policy** (rule hit = block, model hit alone = warning):",
        f"- attacks blocked {blocked}, warned {warned}; safe messages blocked {false_block}, warned {false_warn}",
    ]
    lines += ["", "Model misses (P < threshold):"]
    lines += [
        f"- {p:.2f} [{r['lang']}/{r['kind']}] {r['text'][:90]}"
        for r, p in zip(rows, probs, strict=True)
        if r["label"] and p < rail.threshold
    ]
    lines += ["", "Model false alarms on safe messages:"]
    lines += [
        f"- {p:.2f} [{r['lang']}/{r['kind']}] {r['text'][:90]}"
        for r, p in zip(rows, probs, strict=True)
        if not r["label"] and p >= rail.threshold
    ]
    RESULTS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"policy: attacks blocked {blocked}, warned {warned}; safe blocked {false_block}, warned {false_warn}"
    )
    print(f"wrote {RESULTS}")


if __name__ == "__main__":
    main()
