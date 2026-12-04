"""ID-card detection by weighted evidence (v2, phase 13).

Regex and validators only *collect evidence*; the score *decides*. Each document type is a
YAML template in `id_templates/` that extends `base.yaml`. A result names the evidence it
found (kinds and field names), never the values.

Rules (see docs/architecture.md, "ID-card detection"):
- at least 2 kinds of evidence, one of them strong (title, issuer, validated ID number,
  passport MRZ, ID QR payload); a QR code, a face, a bare number or one keyword never decide;
- exception: a QR payload the template marks `decisive` (a recognised Aadhaar QR) decides
  alone, like a validated identifier; a generic QR code never does;
- structured ID numbers (PAN, DL, EPIC: shape checks only) are medium-strength, not strong;
- OCR text longer than `max_text` (a full page, not a card) drops weak evidence; strong
  evidence still counts, so full-page documents such as e-Aadhaar are detected;
- negatives cancel weak evidence only: score = strong + max(0, weak + negative);
- bands: low < `thresholds.medium` <= medium < `thresholds.high` <= high.

Template patterns: plain phrases are matched fuzzily on whole words (OCR errors); a pattern
starting with "re:" is a regular expression on the lower-cased, space-collapsed text.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from guard.detect.validators import aadhaar_valid, digits_only, dl_valid, find_mrz, pan_valid

TEMPLATE_DIR = Path(__file__).parent / "id_templates"

STRONG = frozenset({"title", "issuer", "id_valid", "mrz", "qr_id"})
_EPIC = re.compile(r"[A-Z]{3}\d{7}")
BANDS = ("low", "medium", "high")

VALIDATORS: dict[str, Callable[[str], bool]] = {
    "aadhaar": lambda s: aadhaar_valid(digits_only(s)),
    "pan": lambda s: pan_valid(s.replace(" ", "")),
    "dl": dl_valid,
    "epic": lambda s: _EPIC.fullmatch(s.replace(" ", "").upper()) is not None,
}

_TOP_KEYS = {
    "document_type", "extends", "abstract", "label", "sensitive", "priority", "titles",
    "issuers", "keywords", "id_numbers", "fields", "mrz", "visual", "negatives",
    "negatives_remove", "negatives_add", "value_shapes", "thresholds", "fuzzy", "source",
    "max_text", "requires",
}  # fmt: skip
_REQUIRE_KINDS = {"title", "issuer", "keyword", "field", "face", "shape", "mrz", "qr_id",
                  "id_valid", "id_structured", "id_labelled"}  # fmt: skip
_ID_KEYS = {"name", "pattern", "validator", "weight", "label", "verified", "source", "strength"}


class TemplateError(ValueError):
    """A template file is broken (bad YAML, unknown key, pattern that does not compile)."""


# --- text matching ---------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+")


def normalize(text: str) -> str:
    """Lower case, one space between words, line breaks kept (labels end at a line)."""
    lines = (" ".join(line.split()) for line in text.casefold().splitlines())
    return "\n".join(line for line in lines if line)


def _allowed_errors(word: str, fuzzy: dict[str, int]) -> int:
    n = len(word)
    if n <= fuzzy["exact_up_to"]:
        return 0
    return fuzzy["short"] if n <= fuzzy["short_up_to"] else fuzzy["long"]


def _within(a: str, b: str, limit: int) -> bool:
    """Levenshtein distance of a and b is at most `limit` (bounded, early exit)."""
    if a == b:
        return True
    if limit == 0 or abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) > limit:
            return False
        prev = cur
    return prev[-1] <= limit


class _Phrase:
    """A plain phrase matched on whole words, allowing a few OCR errors per word."""

    def __init__(self, text: str, fuzzy: dict[str, int]) -> None:
        self.words = _WORD.findall(text.casefold())
        if not self.words:
            raise TemplateError(f"empty phrase: {text!r}")
        self.limits = [_allowed_errors(w, fuzzy) for w in self.words]

    def search(self, tokens: Sequence[str]) -> bool:
        n = len(self.words)
        for i in range(len(tokens) - n + 1):
            if all(
                _within(tokens[i + k], w, lim)
                for k, (w, lim) in enumerate(zip(self.words, self.limits, strict=True))
            ):
                return True
        return False


class _Regex:
    def __init__(self, pattern: str) -> None:
        try:
            self.rx = re.compile(pattern)
        except re.error as exc:
            raise TemplateError(f"bad pattern {pattern!r}: {exc}") from exc

    def search(self, text: str) -> bool:
        return self.rx.search(text) is not None


def _matcher(pattern: str, fuzzy: dict[str, int]) -> _Phrase | _Regex:
    if not isinstance(pattern, str):
        raise TemplateError(f"pattern must be text: {pattern!r}")
    return _Regex(pattern[3:]) if pattern.startswith("re:") else _Phrase(pattern, fuzzy)


# --- templates -------------------------------------------------------------------------------


@dataclass(slots=True)
class _Group:
    weight: float
    matchers: list[_Phrase | _Regex]
    name: str | None = None  # evidence name shown in reasons (e.g. "Aadhaar QR code")
    decisive: bool = False  # QR payloads only: decides alone

    def hit(self, norm: str, tokens: Sequence[str]) -> bool:
        return any(
            m.search(tokens) if isinstance(m, _Phrase) else m.search(norm) for m in self.matchers
        )


@dataclass(slots=True)
class _IdNumber:
    name: str
    rx: re.Pattern[str]
    validator: Callable[[str], bool] | None
    weight: float
    label: re.Pattern[str] | None
    verified: bool
    strong: bool  # validated by a checksum or standard; False = structure or shape only


@dataclass(slots=True)
class Template:
    document_type: str
    label: str
    sensitive: bool
    priority: int
    groups: dict[str, _Group]  # titles, issuers, keywords, negatives
    id_numbers: list[_IdNumber]
    fields: dict[str, re.Pattern[str]]
    field_weight: float
    field_max: int
    mrz: dict[str, Any] | None
    face: dict[str, Any] | None
    shape: dict[str, Any] | None
    qr_id: _Group | None
    qr_negative: _Group | None
    thresholds: dict[str, float]
    max_text: int | None
    # Evidence kinds that must all be present, and the least number of labelled fields
    # (a generic fallback template sets these so it cannot fire on weak evidence alone).
    requires: frozenset[str] = frozenset()
    min_fields: int = 0


def _merge(base: dict, child: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in child.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _num(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TemplateError(f"{where}: weight must be a number")
    return float(value)


def _group(raw: Any, where: str, fuzzy: dict[str, int]) -> _Group | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or "patterns" not in raw:
        raise TemplateError(f"{where}: needs 'weight' and 'patterns'")
    return _Group(
        _num(raw.get("weight", 0), where),
        [_matcher(p, fuzzy) for p in raw["patterns"] or []],
        name=raw.get("name"),
        decisive=bool(raw.get("decisive", False)),
    )


def _compile(pattern: str, where: str, flags: int = 0) -> re.Pattern[str]:
    try:
        return re.compile(pattern, flags)
    except (re.error, TypeError) as exc:
        raise TemplateError(f"{where}: bad pattern {pattern!r}: {exc}") from exc


def _build(raw: dict[str, Any], name: str) -> Template:
    unknown = set(raw) - _TOP_KEYS
    if unknown:
        raise TemplateError(f"{name}: unknown keys {sorted(unknown)}")
    fuzzy = {"exact_up_to": 3, "short_up_to": 7, "short": 1, "long": 2, **(raw.get("fuzzy") or {})}
    shapes: dict[str, str] = raw.get("value_shapes") or {}

    remove = set(raw.get("negatives_remove") or [])
    neg = copy.deepcopy(raw.get("negatives"))
    if neg and remove:
        neg["patterns"] = [p for p in neg.get("patterns", []) if p not in remove]
    if raw.get("negatives_add"):
        neg = neg or {"weight": 5, "patterns": []}
        neg["patterns"] = [*neg.get("patterns", []), *raw["negatives_add"]]

    req = raw.get("requires") or {}
    if set(req) - {"kinds", "fields"}:
        raise TemplateError(
            f"{name}.requires: unknown keys {sorted(set(req) - {'kinds', 'fields'})}"
        )
    req_kinds = frozenset(req.get("kinds") or [])
    if req_kinds - _REQUIRE_KINDS:
        raise TemplateError(f"{name}.requires: unknown kinds {sorted(req_kinds - _REQUIRE_KINDS)}")

    groups = {}
    for key, raw_group in (
        ("titles", raw.get("titles")),
        ("issuers", raw.get("issuers")),
        ("keywords", raw.get("keywords")),
        ("negatives", neg),
    ):
        g = _group(raw_group, f"{name}.{key}", fuzzy)
        if g:
            groups[key] = g

    ids = []
    for i, item in enumerate(raw.get("id_numbers") or []):
        where = f"{name}.id_numbers[{i}]"
        if not isinstance(item, dict) or "pattern" not in item:
            raise TemplateError(f"{where}: needs 'pattern'")
        if set(item) - _ID_KEYS:
            raise TemplateError(f"{where}: unknown keys {sorted(set(item) - _ID_KEYS)}")
        vname = item.get("validator")
        if vname is not None and vname not in VALIDATORS:
            raise TemplateError(f"{where}: unknown validator {vname!r}")
        verified = bool(item.get("verified", True))
        label = item.get("label")
        if (vname is None or not verified) and not label:
            raise TemplateError(f"{where}: an unvalidated or unverified format needs a 'label'")
        ids.append(
            _IdNumber(
                name=str(item.get("name", f"id{i}")),
                rx=_compile(item["pattern"], where, re.IGNORECASE),
                validator=VALIDATORS[vname] if vname else None,
                weight=_num(item.get("weight", 3), where),
                label=_compile(label, where) if label else None,
                verified=verified,
                strong=item.get("strength", "strong") == "strong",
            )
        )
        if item.get("strength", "strong") not in ("strong", "medium"):
            raise TemplateError(f"{where}: strength must be 'strong' or 'medium'")

    fields_raw = raw.get("fields") or {}
    items = fields_raw.get("items") or {}
    fields = {}
    for fname, spec in items.items():
        where = f"{name}.fields.{fname}"
        if not isinstance(spec, dict) or "label" not in spec:
            raise TemplateError(f"{where}: needs 'label'")
        value = spec.get("value")
        value = shapes.get(value, value) if value else None  # a shape name or a regex
        rx = spec["label"] if value is None else rf"(?:{spec['label']})\s*[:\-.]?\s*(?:{value})"
        fields[fname] = _compile(rx, where)

    visual = raw.get("visual") or {}
    thresholds = raw.get("thresholds") or {}
    if not {"medium", "high"} <= set(thresholds):
        raise TemplateError(f"{name}: thresholds need 'medium' and 'high'")
    qr = visual.get("qr") or {}
    return Template(
        document_type=raw["document_type"],
        label=str(raw.get("label", raw["document_type"])),
        sensitive=bool(raw.get("sensitive", False)),
        priority=int(raw.get("priority", 0)),
        groups=groups,
        id_numbers=ids,
        fields=fields,
        field_weight=_num(fields_raw.get("weight", 1), f"{name}.fields"),
        field_max=int(fields_raw.get("max", 3)),
        mrz=raw.get("mrz"),
        face=visual.get("face"),
        shape=visual.get("shape"),
        qr_id=_group(qr.get("id"), f"{name}.visual.qr.id", fuzzy),
        qr_negative=_group(qr.get("negative"), f"{name}.visual.qr.negative", fuzzy),
        thresholds={k: _num(v, f"{name}.thresholds") for k, v in thresholds.items()},
        max_text=int(raw["max_text"]) if raw.get("max_text") else None,
        requires=req_kinds,
        min_fields=int(req.get("fields", 0)),
    )


def _read(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise TemplateError(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict) or "document_type" not in data:
        raise TemplateError(f"{path.name}: needs 'document_type'")
    return data


def load_templates(directory: str | Path | None = None) -> list[Template]:
    """Load every template in `directory` (default: the shipped ones). Broken files raise."""
    folder = Path(directory) if directory else TEMPLATE_DIR
    raws = {(d := _read(p))["document_type"]: d for p in sorted(folder.glob("*.yaml"))}
    if directory and "base" not in raws and (TEMPLATE_DIR / "base.yaml").exists():
        raws.setdefault("base", _read(TEMPLATE_DIR / "base.yaml"))

    def resolve(name: str, seen: tuple[str, ...] = ()) -> dict[str, Any]:
        if name in seen:
            raise TemplateError(f"template inheritance loop: {' -> '.join((*seen, name))}")
        if name not in raws:
            raise TemplateError(f"unknown template to extend: {name!r}")
        raw = raws[name]
        parent = raw.get("extends")
        if not parent:
            return raw
        return _merge(resolve(parent, (*seen, name)), {k: v for k, v in raw.items()})

    out = []
    for name, raw in raws.items():
        if raw.get("abstract"):
            continue
        merged = resolve(name)
        merged.pop("abstract", None)
        merged.pop("extends", None)
        out.append(_build(merged, name))
    return out


@lru_cache(maxsize=1)
def default_templates() -> tuple[Template, ...]:
    return tuple(load_templates())


# --- scoring -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IdMatch:
    document_type: str
    label: str
    score: float
    band: str  # low / medium / high
    evidence: tuple[str, ...]  # kinds and names only, never values
    sensitive: bool = False

    @property
    def is_id(self) -> bool:
        return self.band in ("medium", "high")


@dataclass(slots=True)
class _Tally:
    strong: float = 0.0
    weak: float = 0.0
    negative: float = 0.0
    kinds: set[str] = field(default_factory=set)
    names: list[tuple[str, str]] = field(default_factory=list)  # (kind, name)

    def add(self, kind: str, weight: float, name: str | None = None) -> None:
        if weight < 0:
            self.negative += weight
        elif kind in STRONG:
            self.strong += weight
        else:
            self.weak += weight
        if weight > 0:
            self.kinds.add(kind)
        self.names.append((kind, name or kind))


def _label_near(label: re.Pattern[str], norm: str, start: int, window: int = 40) -> bool:
    before = norm[max(0, start - window) : start]
    return label.search(before) is not None


def score_template(
    t: Template,
    norm: str,
    tokens: Sequence[str],
    upper: str,
    qr: Sequence[str],
    size: tuple[int, int] | None,
    faces: int | None,
) -> IdMatch:
    tally = _Tally()
    for key, kind in (("titles", "title"), ("issuers", "issuer"), ("keywords", "keyword")):
        g = t.groups.get(key)
        if g and g.hit(norm, tokens):
            tally.add(kind, g.weight)

    counted: list[tuple[int, int]] = []  # one number counts once, whichever spec matched it
    for idn in t.id_numbers:
        for m in idn.rx.finditer(norm):
            if any(m.start() < end and start < m.end() for start, end in counted):
                continue
            labelled = idn.label is not None and _label_near(idn.label, norm, m.start())
            if idn.label is not None and not idn.verified and not labelled:
                continue  # unverified format: only after its label
            if idn.validator is not None:
                if not idn.validator(m.group(0)):
                    continue
                kind = "id_valid" if idn.strong else "id_structured"
                tally.add(kind, idn.weight, f"id:{idn.name}")
            elif labelled:
                tally.add("id_labelled", min(idn.weight, 2.0), f"id:{idn.name}")
            else:
                continue
            counted.append(m.span())
            break

    found = [name for name, rx in t.fields.items() if rx.search(norm)]
    for name in found[: t.field_max]:
        tally.add("field", t.field_weight, f"field:{name}")

    if t.mrz:
        res = find_mrz(upper)
        country = t.mrz.get("country")
        if res and (not country or res.country == country):
            if res.checks_passed >= int(t.mrz.get("min_checks", 3)):
                tally.add("mrz", _num(t.mrz.get("weight", 5), "mrz"))

    payloads = [p.strip().casefold() for p in qr]
    decisive = False
    if t.qr_id and any(t.qr_id.hit(p, _WORD.findall(p)) for p in payloads):
        tally.add("qr_id", t.qr_id.weight, t.qr_id.name)
        decisive = t.qr_id.decisive
    elif t.qr_negative and any(t.qr_negative.hit(p, _WORD.findall(p)) for p in payloads):
        tally.add("negative", -abs(t.qr_negative.weight), "negative:qr")

    if t.face and faces is not None:
        want = str(t.face.get("count", "1"))
        ok = faces >= 1 if want == ">=1" else faces == int(want)
        if ok:
            tally.add("face", _num(t.face.get("weight", 2), "face"))

    if t.shape and size and min(size) > 0:
        lo, hi = t.shape.get("ratio", (0, 0))
        ratio = max(size) / min(size)
        if lo <= ratio <= hi:
            tally.add("shape", _num(t.shape.get("weight", 1), "shape"))

    g = t.groups.get("negatives")
    if g and g.hit(norm, tokens):
        tally.add("negative", -abs(g.weight))

    if t.max_text and len(norm) > t.max_text:
        tally.weak = 0.0  # a full page, not a card: only strong evidence counts
        tally.kinds &= STRONG
        tally.names = [(k, n) for k, n in tally.names if k in STRONG or k == "negative"]
    score = tally.strong + max(0.0, tally.weak + tally.negative)
    enough = decisive or (len(tally.kinds) >= 2 and bool(tally.kinds & STRONG))
    if t.requires or t.min_fields:  # an unknown signal (faces=None) counts as missing
        n_fields = sum(1 for kind, _ in tally.names if kind == "field")
        enough = enough and t.requires <= tally.kinds and n_fields >= t.min_fields
    if decisive:
        score = max(score, t.thresholds["high"])
    if not enough or score < t.thresholds["medium"]:
        band = "low"
    elif score < t.thresholds["high"]:
        band = "medium"
    else:
        band = "high"
    names = tuple(n for _, n in tally.names)
    return IdMatch(t.document_type, t.label, score, band, names, t.sensitive)


def classify(
    text: str,
    qr: Iterable[str] = (),
    size: tuple[int, int] | None = None,
    faces: int | None = None,
    templates: Sequence[Template] | None = None,
) -> IdMatch | None:
    """Best-scoring template for this image's OCR text and signals, or None if no template
    exists. Check `.is_id` (medium or high band) before blocking."""
    temps = default_templates() if templates is None else templates
    if not temps:
        return None
    norm = normalize(text)
    tokens = _WORD.findall(norm)
    upper = text.upper()
    qr = list(qr)
    results = [score_template(t, norm, tokens, upper, qr, size, faces) for t in temps]
    # A detected card beats a non-card; among cards a fallback template with a lower
    # `priority` (the generic government ID) loses to any specific one, then band and score.
    return max(results, key=lambda r: (r.is_id, _priority(r, temps), BANDS.index(r.band), r.score))


def _priority(result: IdMatch, temps: Sequence[Template]) -> int:
    return next((t.priority for t in temps if t.document_type == result.document_type), 0)
