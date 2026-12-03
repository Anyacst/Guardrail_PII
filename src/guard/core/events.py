"""Tiny event bus so apps can react to what the guard does (metrics, alerts)."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

log = logging.getLogger("guard")

EVENTS = frozenset({"mask", "block", "restore_miss", "error", "leak"})

Handler = Callable[[dict[str, Any]], None]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def on(self, event: str, handler: Handler) -> None:
        if event not in EVENTS:
            raise ValueError(f"unknown event {event!r}; choose from {sorted(EVENTS)}")
        self._handlers[event].append(handler)

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        """Call every handler. A failing handler is logged and never breaks the request."""
        for handler in self._handlers.get(event, ()):
            try:
                handler(payload)
            except Exception:  # noqa: BLE001 - user callbacks must not break guarding
                log.exception("guard event handler for %r failed", event)
