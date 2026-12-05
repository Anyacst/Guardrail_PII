"""NER rail: names and addresses from a token-classification model (Phase 5).

Uses the standard `transformers` pipeline only, so no code from the model repository runs.
The model loads on first use. Long texts are split into overlapping windows by the pipeline
(`stride`), and offsets come back relative to the full text.

Default model: LatentAILabs/chitragupta-pii-indic (Apache-2.0, XLM-RoBERTa-large, trained on
Indian languages including Devanagari Hindi and romanised Hinglish).
"""

from __future__ import annotations

import threading
from typing import Any

from guard.core.rail import Context, Entity, Rail, RailResult
from guard.detect.address import PIN_RE, complete_addresses
from guard.detect.names import is_not_name

DEFAULT_MODEL = "LatentAILabs/chitragupta-pii-indic"
PIN_ANCHOR_SCORE = 0.3
REGEX_PIN_SCORE = 0.6  # score of an address anchored on a PIN found by pattern

# Only names and addresses are taken from the model; the regex rules own the IDs.
# PINCODE spans are used as anchors to complete short addresses (see detect/address.py).


class NerRail(Rail):
    name = "ner"
    side = "input"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        min_score: float = 0.6,
        device: str | None = None,
        stride: int = 64,
        batch_size: int = 8,
    ) -> None:
        self.model_name = model
        self.min_score = min_score
        self.device = device
        self.stride = stride
        self.batch_size = batch_size
        self._pipe: Any = None
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        try:
            import torch  # noqa: F401
            import transformers  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self) -> Any:
        with self._lock:
            if self._pipe is None:
                import torch
                from transformers import pipeline

                device = self.device
                if device is None:
                    device = "mps" if torch.backends.mps.is_available() else "cpu"
                dtype = torch.float16 if device in ("mps", "cuda") else torch.float32
                self._pipe = pipeline(
                    "token-classification",
                    model=self.model_name,
                    aggregation_strategy="simple",
                    stride=self.stride,
                    device=device,
                    dtype=dtype,
                )
        return self._pipe

    def detect_batch(self, texts: list[str]) -> list[list[Entity]]:
        pipe = self._load()
        outputs = pipe(texts, batch_size=self.batch_size)
        if len(texts) == 1 and (not outputs or isinstance(outputs[0], dict)):
            outputs = [outputs]  # a single text may come back unwrapped (possibly empty)
        return [self._to_entities(text, out) for text, out in zip(texts, outputs, strict=True)]

    def detect(self, text: str) -> list[Entity]:
        return self.detect_batch([text])[0] if text.strip() else []

    def _to_entities(self, text: str, spans: list[dict]) -> list[Entity]:
        persons: list[tuple[int, int, float]] = []
        addresses: list[tuple[int, int, float]] = []
        pins: list[tuple[int, int, float]] = []
        stops: list[tuple[int, int]] = []  # every other model span: an address never crosses one
        for s in spans:
            label = str(s.get("entity_group", "")).upper()
            score = float(s["score"])
            start, end = _trim(text, int(s["start"]), int(s["end"]))
            # PIN codes are only anchors, checked again by the address rules: lower bar.
            bar = PIN_ANCHOR_SCORE if label == "PINCODE" else self.min_score
            if score < bar or end - start < 2 and label != "PINCODE":
                continue
            if label == "PERSON":
                if is_not_name(text[start:end]):
                    continue  # "Isko", "janamdin": Hinglish words, not people
                persons.append((start, end, score))
            elif label == "ADDRESS":
                addresses.append((start, end, score))
            elif label == "PINCODE":
                pins.append((start, end, score))
            if label not in ("ADDRESS", "PINCODE"):
                stops.append((start, end))

        # PIN codes found by pattern are anchors too: the model's confidence in an address
        # changes with where it falls in a long text's windows. The address rules still need
        # an address word or a city before the PIN.
        pins += [
            (m.start(), m.end(), REGEX_PIN_SCORE)
            for m in PIN_RE.finditer(text)
            if not any(s < m.end() and m.start() < e for s, e in stops)
        ]
        out = [Entity("PERSON", text[s:e], s, e, round(score, 3), "ner") for s, e, score in persons]
        for s, e, score in complete_addresses(text, addresses, pins, stops):
            out.append(Entity("ADDRESS", text[s:e], s, e, round(score, 3), "ner"))
        return sorted(out, key=lambda e: e.start)

    def check(self, text: str, ctx: Context) -> RailResult:
        return RailResult.found(self.name, self.detect(text))


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    """Drop spaces and edge punctuation the model includes in a span."""
    while start < end and (text[start].isspace() or text[start] in ",.;:-"):
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] in ",.;:-"):
        end -= 1
    return start, end
