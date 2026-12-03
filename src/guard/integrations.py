"""Drop-in protection for existing code: `guard.wrap(client)` and the `@guarded` decorator."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from guard.core.receipt import Receipt
from guard.llm.base import provider_of

if TYPE_CHECKING:
    from guard.sdk import Guard


def mask_content(guard: Guard, content: Any, session: str, receipt: Receipt) -> Any:
    """Mask a message `content`: a string, or a list of blocks whose text blocks are masked."""
    if isinstance(content, str):
        m = guard.mask(content, session)
        receipt.merge(m.receipt)
        return m.text
    if isinstance(content, list):
        out = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                block = {**block, "text": mask_content(guard, block["text"], session, receipt)}
            elif isinstance(block, dict) and block.get("type") not in ("text", None):
                raise TypeError(
                    f"content block type {block.get('type')!r} is not supported yet "
                    "(files and images arrive in Phase 6)"
                )
            out.append(block)
        return out
    return content


def mask_messages(guard: Guard, messages: list[dict[str, Any]], session: str, receipt: Receipt):
    """Mask every message, assistant turns too: earlier replies were restored and hold PII."""
    return [
        {**m, "content": mask_content(guard, m.get("content"), session, receipt)} for m in messages
    ]


class _Path:
    """Tiny attribute path so `wrapped.messages.create(...)` reaches our function."""

    def __init__(self, **attrs: Any) -> None:
        self.__dict__.update(attrs)


class GuardedClient:
    """Same calls as the original client; text is masked going in and restored coming back.

    Anthropic: `wrapped.messages.create(...)`. OpenAI: `wrapped.chat.completions.create(...)`.
    Anything else passes through to the original client unchanged.
    """

    def __init__(self, guard: Guard, client: Any, session: str = "default") -> None:
        self._guard, self._client, self._session = guard, client, session
        self.last_receipt: Receipt | None = None
        provider = provider_of(client)
        if provider == "anthropic":
            self.messages = _Path(create=self._anthropic_create)
        elif provider == "openai":
            self.chat = _Path(completions=_Path(create=self._openai_create))
        else:
            raise TypeError("wrap() supports Anthropic and OpenAI clients")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def _anthropic_create(self, **kwargs: Any) -> Any:
        receipt = Receipt()
        kwargs["messages"] = mask_messages(self._guard, kwargs["messages"], self._session, receipt)
        if "system" in kwargs:
            kwargs["system"] = mask_content(self._guard, kwargs["system"], self._session, receipt)
        self.last_receipt = receipt
        response = self._client.messages.create(**kwargs)
        for block in response.content:
            if block.type == "text":
                block.text = self._guard.check_reply(block.text, self._session).text
        return response

    def _openai_create(self, **kwargs: Any) -> Any:
        receipt = Receipt()
        kwargs["messages"] = mask_messages(self._guard, kwargs["messages"], self._session, receipt)
        self.last_receipt = receipt
        response = self._client.chat.completions.create(**kwargs)
        for choice in response.choices:
            if choice.message.content:
                choice.message.content = self._guard.check_reply(
                    choice.message.content, self._session
                ).text
        return response


def guarded(guard: Guard | None = None, session: str = "default") -> Callable:
    """Decorator: string arguments are masked before the call, a string result is restored."""

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def inner(*args: Any, **kwargs: Any) -> Any:
            from guard.sdk import Guard

            g = guard or _default_guard(Guard)
            args = tuple(g.mask(a, session).text if isinstance(a, str) else a for a in args)
            kwargs = {
                k: g.mask(v, session).text if isinstance(v, str) else v for k, v in kwargs.items()
            }
            result = fn(*args, **kwargs)
            return g.check_reply(result, session).text if isinstance(result, str) else result

        return inner

    return decorate


_DEFAULT: dict[str, Any] = {}


def _default_guard(cls: type) -> Any:
    if "guard" not in _DEFAULT:
        _DEFAULT["guard"] = cls()
    return _DEFAULT["guard"]
