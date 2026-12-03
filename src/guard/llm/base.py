"""Common interface for LLM providers, so `Guard.chat()` works the same with any of them."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

Messages = list[dict[str, str]]  # [{"role": "user" | "assistant", "content": "..."}]


class LLMRefusal(Exception):
    """The model declined the request (Anthropic `stop_reason == "refusal"`)."""

    def __init__(self, category: str | None = None) -> None:
        self.category = category
        super().__init__(f"model refused the request (category: {category or 'unknown'})")


class LLMAdapter(ABC):
    """Takes masked messages and a system prompt, returns the model's reply text."""

    @abstractmethod
    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        raise NotImplementedError


class CallableAdapter(LLMAdapter):
    """Any function `fn(messages, system) -> str` works as an LLM (other providers, tests)."""

    def __init__(self, fn: Callable[[Messages, str], str]) -> None:
        self.fn = fn

    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        return self.fn(messages, system)


def provider_of(client: object) -> str | None:
    """'anthropic' or 'openai' from the client's package name, without importing either SDK."""
    root = type(client).__module__.split(".", 1)[0]
    return root if root in ("anthropic", "openai") else None


def as_adapter(llm: object, model: str | None = None, **options: Any) -> LLMAdapter:
    if isinstance(llm, LLMAdapter):
        return llm
    provider = provider_of(llm)
    if provider == "anthropic":
        from guard.llm.anthropic_adapter import AnthropicAdapter

        return AnthropicAdapter(llm, model=model, **options)
    if provider == "openai":
        from guard.llm.openai_adapter import OpenAIAdapter

        return OpenAIAdapter(llm, model=model, **options)
    if callable(llm):
        return CallableAdapter(llm)  # type: ignore[arg-type]
    raise TypeError(
        f"unsupported llm {type(llm).__name__!r}: pass an Anthropic or OpenAI client, "
        "an LLMAdapter, or a function (messages, system) -> str"
    )
