"""Per-request audit record. Holds counts and names only, never raw personal data."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from guard.core.rail import Action


@dataclass(slots=True)
class Receipt:
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    action: Action = Action.ALLOW
    monitor: bool = False
    counts: Counter[str] = field(default_factory=Counter)  # "PAN:mask" -> 2
    rails_run: list[str] = field(default_factory=list)
    block_reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # "rail_name:ExceptionType"
    document: dict[str, Any] = field(default_factory=dict)  # file findings, counts only

    def count(self, entity_type: str, action: Action) -> None:
        self.counts[f"{entity_type}:{action.value}"] += 1

    def merge(self, other: Receipt) -> Receipt:
        """Combine another request's receipt into this one (e.g. every message of a chat)."""
        self.action = Action.strongest([self.action, other.action])
        self.monitor = self.monitor or other.monitor
        self.counts.update(other.counts)
        self.rails_run += [r for r in other.rails_run if r not in self.rails_run]
        self.block_reasons += other.block_reasons
        self.errors += other.errors
        self.document = self.document or dict(other.document)
        return self

    def to_dict(self) -> dict[str, Any]:
        by_action: dict[str, dict[str, int]] = {}
        for key, n in sorted(self.counts.items()):
            etype, action = key.rsplit(":", 1)
            by_action.setdefault(action, {})[etype] = n
        return {
            "request_id": self.request_id,
            "action": self.action.value,
            "monitor": self.monitor,
            "entities": by_action,
            "rails_run": list(self.rails_run),
            "block_reasons": list(self.block_reasons),
            "errors": list(self.errors),
            **({"document": dict(self.document)} if self.document else {}),
        }
