"""Common interface for LLM providers, so `Guard.chat()` works the same with any of them."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Messages = list[dict[str, str]]  # [{"role": "user" | "assistant", "content": "..."}]


class LLMRefusal(Exception):
    """The model declined the request (Anthropic `stop_reason == "refusal"`)."""

    def __init__(self, category: str | None = None) -> None:
        self.category = category
        super().__init__(f"model refused the request (category: {category or 'unknown'})")


class FileLimitError(Exception):
    """The sanitised file is over the provider's limits (size or pages); nothing was sent."""


@dataclass(frozen=True, slots=True)
class SentFile:
    """The sanitised copy that `send="file"` gives the LLM. Never the user's original file."""

    name: str  # masked file name
    mime_type: str  # application/pdf, image/png or image/jpeg
    data: bytes
    pages: int = 1


class LLMAdapter(ABC):
    """Takes masked messages and a system prompt, returns the model's reply text."""

    @abstractmethod
    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        raise NotImplementedError

    def complete_file(
        self,
        file: SentFile,
        messages: Messages,
        system: str,
        warnings: list[str] | None = None,
        **kwargs: Any,
    ) -> str:
        """Like `complete`, with the sanitised file attached to the last user message.
        `warnings` collects notes for the receipt (counts and facts, never values)."""
        raise NotImplementedError(
            f"send='file' is not supported for {type(self).__name__}; use Gemini, Anthropic, "
            "OpenAI or send='text'"
        )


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


def is_gemini_client(client: object) -> bool:
    """A `google.genai.Client`, recognised without importing the SDK."""
    return type(client).__module__.startswith("google.genai")


def as_adapter(llm: object, model: str | None = None, **options: Any) -> LLMAdapter:
    if isinstance(llm, LLMAdapter):
        return llm
    if is_gemini_client(llm):
        from guard.llm.gemini_adapter import GeminiAdapter

        return GeminiAdapter(llm, model=model, **options)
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
        f"unsupported llm {type(llm).__name__!r}: pass an Anthropic, OpenAI or Gemini client, "
        "an LLMAdapter, or a function (messages, system) -> str"
    )
