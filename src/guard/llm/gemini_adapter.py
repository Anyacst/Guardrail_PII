"""Gemini adapter (`google-genai` SDK, `gemini` extra), text chat and `send="file"`.

Uses `client.models.generate_content`, which keeps no conversation on Google's side (the newer
Interactions API stores conversations unless told not to). In file mode the sanitised copy is
uploaded with the Files API and deleted after the reply; Gemini would otherwise keep it for
48 hours. The key comes from GEMINI_API_KEY (or GOOGLE_API_KEY), read by the SDK.

Checked against google-genai 3.7.0 and the Gemini API docs on 2026-12-04.
"""

from __future__ import annotations

import io
import time
from typing import Any

from guard.llm.base import FileLimitError, LLMAdapter, LLMRefusal, Messages, SentFile

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # stable, free tier; 3.8 Flash was overloaded (503)
PDF_MAX_BYTES = 50 * 1024 * 1024  # Gemini: 50 MB per PDF
PDF_MAX_PAGES = 1000  # Gemini: 1,000 pages per PDF
FILE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
# Stopped without an answer for a policy reason: reported as a refusal, not as an empty reply.
_REFUSED = frozenset(
    {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY",
     "IMAGE_PROHIBITED_CONTENT", "MODEL_ARMOR", "JAILBREAK"}
)  # fmt: skip


def _name(value: Any) -> str:
    """Enum member or string -> its name ("STOP")."""
    return str(getattr(value, "name", value) or "")


def check_limits(file: SentFile) -> None:
    if file.mime_type not in FILE_TYPES:
        raise FileLimitError(f"Gemini file mode takes PDF, PNG or JPEG, not {file.mime_type}")
    if file.mime_type == "application/pdf":
        if len(file.data) > PDF_MAX_BYTES:
            mb = len(file.data) / 1024 / 1024
            raise FileLimitError(f"sanitised PDF is {mb:.0f} MB; Gemini takes up to 50 MB")
        if file.pages > PDF_MAX_PAGES:
            raise FileLimitError(f"PDF has {file.pages} pages; Gemini takes up to 1,000")


class GeminiAdapter(LLMAdapter):
    def __init__(
        self,
        client: Any = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
        poll_seconds: float = 1.0,
        poll_timeout: float = 300.0,
    ) -> None:
        if client is None:  # pragma: no cover - needs the SDK and a key
            from google import genai

            client = genai.Client()
        self.client = client
        self.model = model or DEFAULT_MODEL
        self.max_output_tokens = max_output_tokens
        self.poll_seconds = poll_seconds
        self.poll_timeout = poll_timeout
        # Token counts of the last request ({"prompt", "candidates", "total"}), None if unknown.
        self.last_usage: dict[str, int | None] | None = None

    # --- requests ---------------------------------------------------------------------------

    def _config(self, system: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        config: dict[str, Any] = {"system_instruction": system} if system else {}
        if self.max_output_tokens:
            config["max_output_tokens"] = self.max_output_tokens
        return {**config, **kwargs}

    @staticmethod
    def _contents(messages: Messages) -> list[dict[str, Any]]:
        out = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            content = m["content"]
            if not isinstance(content, str):
                raise TypeError("the Gemini adapter takes text message content")
            out.append({"role": role, "parts": [{"text": content}]})
        return out

    def _generate(self, contents: list[dict[str, Any]], system: str, kwargs) -> str:
        self.last_usage = None
        response = self.client.models.generate_content(
            model=self.model, contents=contents, config=self._config(system, kwargs)
        )
        self.last_usage = self._usage(response)
        return self._text(response)

    @staticmethod
    def _usage(response: Any) -> dict[str, int | None] | None:
        meta = getattr(response, "usage_metadata", None)
        if meta is None:
            return None
        return {
            "prompt": getattr(meta, "prompt_token_count", None),
            "candidates": getattr(meta, "candidates_token_count", None),
            "total": getattr(meta, "total_token_count", None),
        }

    @staticmethod
    def _text(response: Any) -> str:
        feedback = getattr(response, "prompt_feedback", None)
        blocked = _name(getattr(feedback, "block_reason", None))
        if blocked and blocked != "BLOCKED_REASON_UNSPECIFIED":
            raise LLMRefusal(blocked)
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise LLMRefusal("no answer")
        first = candidates[0]
        parts = getattr(getattr(first, "content", None), "parts", None) or []
        # Thought parts are the model's reasoning, not the answer.
        text = "".join(
            p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", None)
        )
        reason = _name(getattr(first, "finish_reason", None))
        if not text and reason in _REFUSED:
            raise LLMRefusal(reason)
        return text

    def complete(self, messages: Messages, system: str, **kwargs: Any) -> str:
        return self._generate(self._contents(messages), system, kwargs)

    # --- file mode ---------------------------------------------------------------------------

    def _wait_active(self, uploaded: Any) -> Any:
        deadline = time.monotonic() + self.poll_timeout
        while _name(getattr(uploaded, "state", None)) == "PROCESSING":
            if time.monotonic() > deadline:
                raise TimeoutError("Gemini is still processing the uploaded file")
            time.sleep(self.poll_seconds)
            uploaded = self.client.files.get(name=uploaded.name)
        state = _name(getattr(uploaded, "state", None))
        if state not in ("ACTIVE", "", "STATE_UNSPECIFIED"):
            raise RuntimeError(f"Gemini could not process the uploaded file ({state})")
        return uploaded

    def complete_file(
        self,
        file: SentFile,
        messages: Messages,
        system: str,
        warnings: list[str] | None = None,
        **kwargs: Any,
    ) -> str:
        check_limits(file)
        contents = self._contents(messages)
        if not contents or contents[-1]["role"] != "user":
            raise ValueError("file mode needs a final user message")
        uploaded = self.client.files.upload(
            file=io.BytesIO(file.data),
            config={"mime_type": file.mime_type, "display_name": file.name},
        )
        try:
            uploaded = self._wait_active(uploaded)
            part = {"file_data": {"file_uri": uploaded.uri, "mime_type": file.mime_type}}
            contents[-1]["parts"].insert(0, part)
            return self._generate(contents, system, kwargs)
        finally:
            try:
                self.client.files.delete(name=uploaded.name)
            except Exception as exc:  # noqa: BLE001 - the answer is kept; the receipt says so
                if warnings is not None:
                    warnings.append(
                        f"the uploaded sanitised file could not be deleted ({type(exc).__name__});"
                        " Gemini deletes it after 48 hours"
                    )
