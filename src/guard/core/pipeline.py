"""Runs rails in order and turns their findings into one decision.

Rules:
- Each entity's action comes from config policy (per type, allow list).
- A `block` from any rail or entity stops the remaining rails.
- A rail that raises blocks the request (fail closed). Only the exception type is recorded,
  because exception messages can contain the input text.
- In monitor mode everything is computed and reported, but the effective action is `allow`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from guard.core.config import GuardConfig
from guard.core.events import EventBus
from guard.core.rail import Action, Context, Entity, Rail, RailResult
from guard.core.receipt import Receipt


@dataclass(slots=True)
class Decision:
    entity: Entity
    action: Action


@dataclass(slots=True)
class PipelineResult:
    action: Action  # effective action (allow in monitor mode)
    decided_action: Action  # what policy decided, before monitor mode
    decisions: list[Decision] = field(default_factory=list)
    results: list[RailResult] = field(default_factory=list)
    receipt: Receipt = field(default_factory=Receipt)

    @property
    def blocked(self) -> bool:
        return self.action is Action.BLOCK

    def entities(self, action: Action | None = None) -> list[Entity]:
        return [d.entity for d in self.decisions if action is None or d.action is action]


class Pipeline:
    def __init__(
        self,
        rails: list[Rail] | None = None,
        config: GuardConfig | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.rails: list[Rail] = list(rails or [])
        self.config = config or GuardConfig()
        self.events = events or EventBus()

    def register(self, rail: Rail) -> None:
        if any(r.name == rail.name for r in self.rails):
            raise ValueError(f"a rail named {rail.name!r} is already registered")
        self.rails.append(rail)

    def run(
        self,
        text: str,
        ctx: Context | None = None,
        policy: Callable[[Entity], Action] | None = None,
    ) -> PipelineResult:
        """`policy` overrides the per-type config actions (used for LLM replies)."""
        ctx = ctx or Context()
        receipt = Receipt(monitor=self.config.monitor)
        decisions: list[Decision] = []
        results: list[RailResult] = []
        decided = Action.ALLOW

        for rail in (r for r in self.rails if r.side == ctx.side):
            receipt.rails_run.append(rail.name)
            try:
                result = rail.check(text, ctx)
                if not isinstance(result, RailResult):  # a plugin bug: fail closed as well
                    raise TypeError(f"{rail.name}.check returned {type(result).__name__}")
            except Exception as exc:  # noqa: BLE001 - fail closed on any rail error
                err = f"{rail.name}:{type(exc).__name__}"
                receipt.errors.append(err)
                receipt.block_reasons.append(f"rail {rail.name!r} failed")
                self.events.emit("error", {"rail": rail.name, "error": type(exc).__name__})
                decided = Action.BLOCK
                break

            results.append(result)
            rail_action = (
                result.action if result.action in (Action.BLOCK, Action.WARN) else Action.ALLOW
            )
            if rail_action is Action.BLOCK:
                receipt.block_reasons.append(result.reason or f"blocked by {rail.name!r}")
            elif rail_action is Action.WARN:
                receipt.warnings.append(result.reason or f"warning from {rail.name!r}")

            for ent in result.entities:
                act = policy(ent) if policy else self.config.action_for(ent.type, ent.value)
                decisions.append(Decision(ent, act))
                receipt.count(ent.type, act)
                if act is Action.BLOCK:
                    where = "in reply" if ctx.side == "output" else "not allowed"
                    receipt.block_reasons.append(f"{ent.type} {where}")

            decided = Action.strongest([decided, rail_action, *(d.action for d in decisions)])
            if decided is Action.BLOCK:
                break

        effective = Action.ALLOW if self.config.monitor else decided
        receipt.action = effective
        if effective is Action.BLOCK:
            self.events.emit("block", {"reasons": list(receipt.block_reasons)})
        return PipelineResult(effective, decided, decisions, results, receipt)
