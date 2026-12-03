"""Anthropic Messages API adapter (`anthropic` SDK)."""

from __future__ import annotations

from typing import Any

from guard.llm.base import LLMAdapter, LLMRefusal, Messages

DEFAULT_MODEL = "claude-opus-5-5"

# Models that accept the server-side refusal fallback (beta). On a policy decline the API
# re-runs the request on a fallback model inside the same call.
_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicAdapter(LLMAdapter):
    def __init__(
        self,
        client: Any,
        model: str | None = None,
        max_tokens: int = 16000,
        fallbacks: str | None = "default",
    ) -> None:
        self.client = client
        self.model = model or DEFAULT_MODEL
        self.max_tokens = max_tokens
        self.fallbacks = fallbacks if self.model in _FALLBACK_MODELS else None

    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": messages,
            **kwargs,
        }
        if self.fallbacks:
            response = self.client.beta.messages.create(
                betas=[_FALLBACK_BETA], fallbacks=self.fallbacks, **params
            )
        else:
            response = self.client.messages.create(**params)

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise LLMRefusal(getattr(details, "category", None))
        # Thinking and fallback blocks carry no answer text; keep only text blocks.
        return "".join(b.text for b in response.content if b.type == "text")
