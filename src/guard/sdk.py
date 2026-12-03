"""Public entry point: `Guard`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from guard.core.config import GuardConfig
from guard.core.events import EventBus, Handler
from guard.core.pipeline import Pipeline, PipelineResult
from guard.core.rail import Context, Rail
from guard.masking.vault import MemoryVault, Vault


def default_rails(config: GuardConfig) -> list[Rail]:
    """Rails enabled for a mode. Every mode has the PII rail; NER and injection come later."""
    from guard.detect.pii_rail import PiiRail

    return [PiiRail()]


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
        rails = default_rails(self.config) if rails is None else rails
        self.pipeline = Pipeline(rails, self.config, self.events)

    def on(self, event: str, handler: Handler) -> None:
        self.events.on(event, handler)

    def register(self, rail: Rail) -> None:
        self.pipeline.register(rail)

    def scan(self, text: str, session: str = "default") -> PipelineResult:
        """Run the input rails and report findings. Does not change the text."""
        return self.pipeline.run(text, Context(session_id=session, side="input"))
