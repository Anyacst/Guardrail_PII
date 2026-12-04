"""Anthropic Messages API adapter (`anthropic` SDK), text chat and `send="file"`.

In file mode the sanitised PDF goes as a base64 `document` block and a PNG/JPEG as a base64
`image` block, before the question, marked for prompt caching so follow-up questions on the
same file reuse the cached prefix. Nothing is uploaded or stored with the Files API.

Block shapes checked against anthropic 2.17.0 (`types/document_block_param.py`,
`types/image_block_param.py`); limits against the Claude docs (PDF support, Vision) on
2026-12-04.
"""

from __future__ import annotations

import base64
import io
from typing import Any

from guard.llm.base import FileLimitError, LLMAdapter, LLMRefusal, Messages, SentFile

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

FILE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
REQUEST_MAX_BYTES = 128 * 1024 * 1024  # whole request, first-party Claude API
PDF_MAX_PAGES = 600  # per request
PDF_MAX_PAGES_SMALL_CONTEXT = 100  # when the model's context window is under 1M tokens
IMAGE_MAX_BYTES = 10 * 1024 * 1024  # per image, base64-encoded
IMAGE_MAX_SIDE = 8000  # px, each side
# Models with a context window under 1M tokens (older generations); all current ones have 1M.
_SMALL_CONTEXT = (
    "claude-haiku-4-5", "claude-sonnet-4-5", "claude-sonnet-4-0", "claude-sonnet-4-2025",
    "claude-opus-4-5", "claude-opus-4-1", "claude-opus-4-0", "claude-opus-4-2025", "claude-3",
)  # fmt: skip
_TEXT_MARGIN = 1024 * 1024  # room for the question and system prompt in the request


def _b64_size(n: int) -> int:
    return 4 * ((n + 2) // 3)


def check_limits(file: SentFile, model: str = DEFAULT_MODEL) -> None:
    """Raise FileLimitError before anything is sent if Claude would reject the file."""
    if file.mime_type not in FILE_TYPES:
        raise FileLimitError(f"Claude file mode takes PDF, PNG or JPEG, not {file.mime_type}")
    encoded = _b64_size(len(file.data))
    if file.mime_type == "application/pdf":
        if encoded > REQUEST_MAX_BYTES - _TEXT_MARGIN:
            mb = encoded / 1024 / 1024
            raise FileLimitError(
                f"sanitised PDF is {mb:.0f} MB as base64; a Claude request takes up to 128 MB"
            )
        small = model.startswith(_SMALL_CONTEXT)
        max_pages = PDF_MAX_PAGES_SMALL_CONTEXT if small else PDF_MAX_PAGES
        if file.pages > max_pages:
            raise FileLimitError(f"PDF has {file.pages} pages; {model} takes up to {max_pages}")
        return
    if encoded > IMAGE_MAX_BYTES:
        mb = encoded / 1024 / 1024
        raise FileLimitError(f"sanitised image is {mb:.1f} MB as base64; Claude takes up to 10 MB")
    from PIL import Image

    with Image.open(io.BytesIO(file.data)) as img:
        width, height = img.size
    if max(width, height) > IMAGE_MAX_SIDE:
        raise FileLimitError(
            f"image is {width}x{height} px; Claude takes up to {IMAGE_MAX_SIDE} px per side"
        )


def file_block(file: SentFile) -> dict[str, Any]:
    """The sanitised file as a base64 content block, marked for prompt caching."""
    data = base64.standard_b64encode(file.data).decode("ascii")
    source = {"type": "base64", "media_type": file.mime_type, "data": data}
    if file.mime_type == "application/pdf":
        return {
            "type": "document",
            "source": source,
            "title": file.name,  # already masked by guard
            "cache_control": {"type": "ephemeral"},
        }
    return {"type": "image", "source": source, "cache_control": {"type": "ephemeral"}}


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

    def complete_file(
        self,
        file: SentFile,
        messages: Messages,
        system: str,
        warnings: list[str] | None = None,
        **kwargs: Any,
    ) -> str:
        check_limits(file, self.model)
        if not messages or messages[-1]["role"] != "user":
            raise ValueError("file mode needs a final user message")
        last = messages[-1]["content"]
        if not isinstance(last, str):
            raise TypeError("file mode takes text for the final user message")
        content = [file_block(file), {"type": "text", "text": last}]
        return self.complete(
            [*messages[:-1], {"role": "user", "content": content}], system, **kwargs
        )
