"""Public entry point: `Guard`."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from guard.core.config import GuardConfig
from guard.core.errors import GuardBlocked
from guard.core.events import EventBus, Handler
from guard.core.pipeline import Pipeline, PipelineResult
from guard.core.rail import Action, Context, Entity, Rail
from guard.core.receipt import Receipt
from guard.masking.placeholder import PlaceholderFactory
from guard.masking.restore import RestoreResult, restore_text
from guard.masking.sweep import label_type, sweep
from guard.masking.vault import MemoryVault, Vault


def default_rails(config: GuardConfig) -> list[Rail]:
    """Rails enabled for a mode. Every mode has the PII rail; NER and injection come later."""
    from guard.detect.pii_rail import PiiRail

    return [PiiRail()]


@dataclass(slots=True)
class MaskResult:
    text: str  # what may be sent to the LLM
    session: str
    receipt: Receipt
    placeholders: list[str] = field(default_factory=list)  # placeholder names used, in order

    def __str__(self) -> str:
        return self.text


class Guard:
    """Works with zero config: `Guard()`. Pass a dict, a GuardConfig or a path to guard.yaml."""

    def __init__(
        self,
        config: GuardConfig | dict[str, Any] | str | Path | None = None,
        *,
        rails: list[Rail] | None = None,
        vault: Vault | None = None,
    ) -> None:
        self.config = GuardConfig.load(config)
        self.events = EventBus()
        self.vault = vault or MemoryVault(ttl_seconds=self.config.vault.ttl_minutes * 60)
        self.placeholders = PlaceholderFactory(self.vault)
        rails = default_rails(self.config) if rails is None else rails
        self.pipeline = Pipeline(rails, self.config, self.events)

    def on(self, event: str, handler: Handler) -> None:
        self.events.on(event, handler)

    def register(self, rail: Rail) -> None:
        self.pipeline.register(rail)

    def scan(self, text: str, session: str = "default") -> PipelineResult:
        """Run the input rails and report findings. Does not change the text."""
        return self.pipeline.run(text, Context(session_id=session, side="input"))

    def mask(self, text: str, session: str = "default") -> MaskResult:
        """Replace personal data with placeholders and remember the real values.

        Raises GuardBlocked if policy blocks the text. In monitor mode the text is returned
        unchanged and the receipt shows what would have happened.
        """
        result = self.scan(text, session)
        if result.blocked:
            raise GuardBlocked(result.receipt)
        if self.config.monitor:
            return MaskResult(text, session, result.receipt)

        to_mask = _non_overlapping(result.entities(Action.MASK))
        # Known-value sweep: other copies of values found now or earlier in this session.
        known = [(e.type, e.value) for e in to_mask]
        known += [(label_type(p), v) for p, v in self.vault.items(session).items()]
        extra = [
            e
            for e in sweep(text, known, result.entities())
            if self.config.action_for(e.type, e.value) is Action.MASK
        ]
        for e in extra:
            result.receipt.count(e.type, Action.MASK)
        to_mask = _non_overlapping(to_mask + extra)
        # Assign placeholders left to right so numbering follows reading order.
        names = [self.placeholders.placeholder_for(session, e) for e in to_mask]
        pieces, pos = [], 0
        for ent, name in zip(to_mask, names, strict=True):
            pieces += [text[pos : ent.start], name]
            pos = ent.end
        out = "".join(pieces) + text[pos:]

        if to_mask:
            counts = Counter(e.type for e in to_mask)
            self.events.emit("mask", {"session": session, "counts": dict(counts)})
        return MaskResult(out, session, result.receipt, names)

    def restore(self, text: str, session: str = "default") -> RestoreResult:
        """Put the real values back. Unknown or expired placeholders are reported as misses."""
        result = restore_text(text, self.vault.items(session))
        if result.misses:
            self.events.emit("restore_miss", {"session": session, "placeholders": result.misses})
        return result


def _non_overlapping(entities: list[Entity]) -> list[Entity]:
    """Entities from different rails may overlap; keep the first-starting, longest one."""
    kept: list[Entity] = []
    for e in sorted(entities, key=lambda e: (e.start, -(e.end - e.start))):
        if not kept or e.start >= kept[-1].end:
            kept.append(e)
    return kept
