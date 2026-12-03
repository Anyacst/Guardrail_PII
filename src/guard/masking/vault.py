"""Placeholder <-> real value store, scoped per session, with a sliding time limit.

The vault holds real personal data, so it never leaves the machine and entries expire.
`MemoryVault` is for one process; a Redis-backed vault can implement the same interface later.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field


class Vault(ABC):
    @abstractmethod
    def put(self, session: str, placeholder: str, value: str, key: str | None = None) -> None:
        """Store a mapping. `key` is the normalised value used for lookups (defaults to value)."""

    @abstractmethod
    def get(self, session: str, placeholder: str) -> str | None:
        """Real value for a placeholder, or None if unknown or expired."""

    @abstractmethod
    def find(self, session: str, key: str) -> str | None:
        """Existing placeholder for a normalised value, so repeats reuse it."""

    @abstractmethod
    def items(self, session: str) -> dict[str, str]:
        """All placeholder -> value pairs of a session."""

    @abstractmethod
    def drop(self, session: str) -> None:
        """Delete a session now."""


@dataclass(slots=True)
class _Session:
    by_placeholder: dict[str, str] = field(default_factory=dict)
    by_key: dict[str, str] = field(default_factory=dict)
    touched: float = 0.0


class MemoryVault(Vault):
    def __init__(self, ttl_seconds: float = 1800, clock: Callable[[], float] = time.monotonic):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl = ttl_seconds
        self._clock = clock
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    def _live(self, session: str, create: bool = False) -> _Session | None:
        """Session if not expired (refreshing its timer); expired sessions are deleted."""
        now = self._clock()
        s = self._sessions.get(session)
        if s is not None and now - s.touched > self.ttl:
            del self._sessions[session]
            s = None
        if s is None and create:
            s = self._sessions[session] = _Session()
        if s is not None:
            s.touched = now
        return s

    def put(self, session: str, placeholder: str, value: str, key: str | None = None) -> None:
        with self._lock:
            s = self._live(session, create=True)
            assert s is not None
            s.by_placeholder[placeholder] = value
            s.by_key[key if key is not None else value] = placeholder

    def get(self, session: str, placeholder: str) -> str | None:
        with self._lock:
            s = self._live(session)
            return s.by_placeholder.get(placeholder) if s else None

    def find(self, session: str, key: str) -> str | None:
        with self._lock:
            s = self._live(session)
            return s.by_key.get(key) if s else None

    def items(self, session: str) -> dict[str, str]:
        with self._lock:
            s = self._live(session)
            return dict(s.by_placeholder) if s else {}

    def drop(self, session: str) -> None:
        with self._lock:
            self._sessions.pop(session, None)

    def purge_expired(self) -> int:
        """Delete all expired sessions; returns how many were removed."""
        with self._lock:
            now = self._clock()
            dead = [k for k, s in self._sessions.items() if now - s.touched > self.ttl]
            for k in dead:
                del self._sessions[k]
            return len(dead)
