"""Core types shared by every rail: actions, detected entities, results and the Rail interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, Literal

Side = Literal["input", "output"]


class Action(StrEnum):
    """What the pipeline should do. Ordered by severity: allow < warn < mask < block."""

    ALLOW = "allow"
    WARN = "warn"
    MASK = "mask"
    BLOCK = "block"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]

    @classmethod
    def strongest(cls, actions: list[Action]) -> Action:
        return max(actions, key=lambda a: a.severity, default=cls.ALLOW)


_SEVERITY = {Action.ALLOW: 0, Action.WARN: 1, Action.MASK: 2, Action.BLOCK: 3}


@dataclass(frozen=True, slots=True)
class Entity:
    """One piece of detected personal data, as a half-open span [start, end) of the input text."""

    type: str
    value: str
    start: int
    end: int
    score: float = 1.0
    source: str = ""

    def __post_init__(self) -> None:
        if self.start < 0 or self.end < self.start:
            raise ValueError(f"invalid span [{self.start}, {self.end})")

    def overlaps(self, other: Entity) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(slots=True)
class Context:
    """Per-request information passed to every rail."""

    session_id: str = "default"
    side: Side = "input"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RailResult:
    """What one rail found. `action` is the rail's own verdict; config policy is applied later."""

    rail: str
    action: Action = Action.ALLOW
    entities: list[Entity] = field(default_factory=list)
    reason: str | None = None

    @classmethod
    def allow(cls, rail: str) -> RailResult:
        return cls(rail=rail)

    @classmethod
    def block(cls, rail: str, reason: str) -> RailResult:
        return cls(rail=rail, action=Action.BLOCK, reason=reason)

    @classmethod
    def found(cls, rail: str, entities: list[Entity]) -> RailResult:
        """Entities found; the pipeline decides the action per entity type from config."""
        return cls(rail=rail, action=Action.MASK if entities else Action.ALLOW, entities=entities)


class Rail(ABC):
    """A single check. Subclasses set `name` and `side`, and implement `check`."""

    name: ClassVar[str] = "rail"
    side: ClassVar[Side] = "input"

    @abstractmethod
    def check(self, text: str, ctx: Context) -> RailResult:
        raise NotImplementedError
