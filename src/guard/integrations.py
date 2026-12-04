"""Drop-in protection for existing code: `guard.wrap(client)` and the `@guarded` decorator.

Fail closed: content or endpoints guard does not understand raise TypeError instead of being
sent unmasked.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from guard.core.receipt import Receipt
from guard.llm.base import provider_of

if TYPE_CHECKING:
    from guard.sdk import Guard

_TEXT_BLOCKS = ("text", "input_text", "output_text")


def _as_dict(block: Any) -> Any:
    """SDK objects (Anthropic TextBlock, OpenAI content parts) -> plain dicts."""
    if isinstance(block, dict) or isinstance(block, str):
        return block
    dump = getattr(block, "model_dump", None)
    if callable(dump):
        return dump(exclude_none=True)
    raise TypeError(f"content block of type {type(block).__name__!r} is not supported")


def mask_content(guard: Guard, content: Any, session: str, receipt: Receipt) -> Any:
    """Mask a message `content`: a string, or a list of blocks whose text blocks are masked.

    Blocks may be dicts or SDK objects (e.g. `response.content` appended to the history).
    Other block types (images, tool calls, documents) raise: they cannot be checked."""
    if content is None:
        return None
    if isinstance(content, str):
        m = guard.mask(content, session)
        receipt.merge(m.receipt)
        return m.text
    if isinstance(content, (list, tuple)):
        out = []
        for raw in content:
            block = _as_dict(raw)
            if isinstance(block, str):
                out.append(mask_content(guard, block, session, receipt))
                continue
            if block.get("type") in _TEXT_BLOCKS and isinstance(block.get("text"), str):
                block = {**block, "text": mask_content(guard, block["text"], session, receipt)}
                block.pop("citations", None)  # citations quote the source text
            else:
                raise TypeError(
                    f"content block type {block.get('type')!r} is not supported: only text "
                    "blocks can be checked (send files through chat_with_document)"
                )
            out.append(block)
        return out
    raise TypeError(f"message content of type {type(content).__name__!r} is not supported")


def mask_messages(guard: Guard, messages: list[dict[str, Any]], session: str, receipt: Receipt):
    """Mask every message, assistant turns too: earlier replies were restored and hold PII."""
    out = []
    for m in messages:
        m = _as_dict(m)
        if not isinstance(m, dict) or "content" not in m:
            raise TypeError("each message needs a 'content' field")
        out.append({**m, "content": mask_content(guard, m.get("content"), session, receipt)})
    return out


def mask_responses_input(guard: Guard, value: Any, session: str, receipt: Receipt) -> Any:
    """OpenAI Responses API `input`: a string or a list of message items."""
    if isinstance(value, str):
        return mask_content(guard, value, session, receipt)
    if isinstance(value, (list, tuple)):
        return mask_messages(guard, list(value), session, receipt)
    raise TypeError(f"input of type {type(value).__name__!r} is not supported")


class _Path:
    """Tiny attribute path so `wrapped.messages.create(...)` reaches our function."""

    def __init__(self, **attrs: Any) -> None:
        self.__dict__.update(attrs)


# Client attributes that do not send content anywhere and may be used as they are.
_SAFE_ATTRS = frozenset(
    {"api_key", "base_url", "organization", "project", "timeout", "max_retries", "auth_token"}
)


class NotGuarded(AttributeError):
    """An endpoint of a wrapped client that guard does not check (it would send text raw)."""


class GuardedClient:
    """Same calls as the original client; text is masked going in and restored coming back.

    Anthropic: `messages.create`, `messages.count_tokens`, `beta.messages.create`.
    OpenAI: `chat.completions.create`, `responses.create`.
    Any other endpoint raises NotGuarded: it would send text unchecked. Streaming is not
    supported yet (the reply could not be checked before it reaches you).
    """

    def __init__(self, guard: Guard, client: Any, session: str | None = None) -> None:
        self._guard, self._client, self._session = guard, client, session
        self.last_receipt: Receipt | None = None
        provider = provider_of(client)
        if provider == "anthropic":
            self.messages = _Path(create=self._anthropic_create, count_tokens=self._count_tokens)
            self.beta = _Path(messages=_Path(create=self._anthropic_beta_create))
        elif provider == "openai":
            self.chat = _Path(completions=_Path(create=self._openai_create))
            self.responses = _Path(create=self._openai_responses_create)
        else:
            raise TypeError("wrap() supports Anthropic and OpenAI clients")

    def __getattr__(self, name: str) -> Any:
        if name in _SAFE_ATTRS or name.startswith("_"):
            return getattr(self._client, name)
        raise NotGuarded(
            f"wrap() does not guard client.{name}; it could send text unmasked. Use the "
            "guarded endpoints, or the original client for calls that send no personal data."
        )

    @staticmethod
    def _no_stream(kwargs: dict[str, Any]) -> None:
        if kwargs.get("stream"):
            raise TypeError("streaming is not supported by wrap() yet")

    def _mask_anthropic(self, kwargs: dict[str, Any], sid: str, receipt: Receipt) -> None:
        kwargs["messages"] = mask_messages(self._guard, kwargs["messages"], sid, receipt)
        if "system" in kwargs:
            kwargs["system"] = mask_content(self._guard, kwargs["system"], sid, receipt)

    def _restore_anthropic(self, response: Any, sid: str) -> Any:
        for block in response.content:
            if block.type == "text":
                block.text = self._guard.check_reply(block.text, sid).text
        return response

    def _anthropic_create(self, **kwargs: Any) -> Any:
        self._no_stream(kwargs)
        with self._guard.call_session(self._session) as sid:
            receipt = Receipt()
            self._mask_anthropic(kwargs, sid, receipt)
            self.last_receipt = receipt
            return self._restore_anthropic(self._client.messages.create(**kwargs), sid)

    def _anthropic_beta_create(self, **kwargs: Any) -> Any:
        self._no_stream(kwargs)
        with self._guard.call_session(self._session) as sid:
            receipt = Receipt()
            self._mask_anthropic(kwargs, sid, receipt)
            self.last_receipt = receipt
            return self._restore_anthropic(self._client.beta.messages.create(**kwargs), sid)

    def _count_tokens(self, **kwargs: Any) -> Any:
        with self._guard.call_session(self._session) as sid:
            self._mask_anthropic(kwargs, sid, Receipt())
            return self._client.messages.count_tokens(**kwargs)

    def _openai_create(self, **kwargs: Any) -> Any:
        self._no_stream(kwargs)
        with self._guard.call_session(self._session) as sid:
            receipt = Receipt()
            kwargs["messages"] = mask_messages(self._guard, kwargs["messages"], sid, receipt)
            self.last_receipt = receipt
            response = self._client.chat.completions.create(**kwargs)
            for choice in response.choices:
                if choice.message.content:
                    choice.message.content = self._guard.check_reply(
                        choice.message.content, sid
                    ).text
            return response

    def _openai_responses_create(self, **kwargs: Any) -> Any:
        self._no_stream(kwargs)
        with self._guard.call_session(self._session) as sid:
            receipt = Receipt()
            if "input" in kwargs:
                kwargs["input"] = mask_responses_input(self._guard, kwargs["input"], sid, receipt)
            if kwargs.get("instructions"):
                kwargs["instructions"] = mask_content(
                    self._guard, kwargs["instructions"], sid, receipt
                )
            self.last_receipt = receipt
            response = self._client.responses.create(**kwargs)
            for item in getattr(response, "output", None) or []:
                for part in getattr(item, "content", None) or []:
                    if getattr(part, "type", None) == "output_text" and part.text:
                        part.text = self._guard.check_reply(part.text, sid).text
            return response


def _deep(value: Any, fn: Callable[[str], str]) -> Any:
    """Apply `fn` to every string inside lists, tuples and dict values."""
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_deep(v, fn) for v in value]
    if isinstance(value, tuple):
        return tuple(_deep(v, fn) for v in value)
    if isinstance(value, dict):
        return {k: _deep(v, fn) for k, v in value.items()}
    return value


def guarded(guard: Guard | None = None, session: str | None = None) -> Callable:
    """Decorator: strings in the arguments (also inside lists and dicts, such as a messages
    list) are masked before the call; strings in the result are checked and restored."""

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def inner(*args: Any, **kwargs: Any) -> Any:
            from guard.sdk import Guard

            g = guard or _default_guard(Guard)
            with g.call_session(session) as sid:

                def mask(s: str) -> str:
                    return g.mask(s, sid).text

                args = tuple(_deep(a, mask) for a in args)
                kwargs = {k: _deep(v, mask) for k, v in kwargs.items()}
                result = fn(*args, **kwargs)
                return _deep(result, lambda s: g.check_reply(s, sid).text)

        return inner

    return decorate


_DEFAULT: dict[str, Any] = {}


def _default_guard(cls: type) -> Any:
    if "guard" not in _DEFAULT:
        _DEFAULT["guard"] = cls()
    return _DEFAULT["guard"]
