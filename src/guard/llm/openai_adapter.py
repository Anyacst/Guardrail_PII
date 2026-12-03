"""OpenAI Chat Completions adapter (`openai` SDK)."""

from __future__ import annotations

from typing import Any

from guard.llm.base import LLMAdapter, Messages


class OpenAIAdapter(LLMAdapter):
    def __init__(self, client: Any, model: str | None = None) -> None:
        if not model:
            raise ValueError("OpenAI needs a model name, e.g. guard.chat(..., model='...')")
        self.client = client
        self.model = model

    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, *messages],
            **kwargs,
        )
        return response.choices[0].message.content or ""
