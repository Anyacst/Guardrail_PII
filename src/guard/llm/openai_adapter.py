"""OpenAI Chat Completions adapter (`openai` SDK), text chat and `send="file"`.

In file mode the sanitised PDF goes as a `file` content part (base64 data URL plus the masked
file name) and a PNG/JPEG as an `image_url` part (base64 data URL), before the question.
Nothing is uploaded with the Files API.

Part shapes checked against openai 2.17.0 (`types/chat/chat_completion_content_part_param.py`,
`chat_completion_content_part_image_param.py`); limits against the OpenAI file-inputs and
images-vision guides on 2026-12-04.
"""

from __future__ import annotations

import base64
from typing import Any

from guard.llm.base import FileLimitError, LLMAdapter, Messages, SentFile

FILE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
# 50 MB per file and for all files in one request (file-inputs guide). The guide states no
# page limit. No per-image size is stated (only 512 MB per request), so images get the same
# conservative 50 MB.
FILE_MAX_BYTES = 50 * 1024 * 1024


def check_limits(file: SentFile) -> None:
    """Raise FileLimitError before anything is sent if OpenAI would reject the file."""
    if file.mime_type not in FILE_TYPES:
        raise FileLimitError(f"OpenAI file mode takes PDF, PNG or JPEG, not {file.mime_type}")
    if len(file.data) > FILE_MAX_BYTES:
        mb = len(file.data) / 1024 / 1024
        raise FileLimitError(f"sanitised file is {mb:.0f} MB; OpenAI takes up to 50 MB")


def file_part(file: SentFile) -> dict[str, Any]:
    url = f"data:{file.mime_type};base64,{base64.b64encode(file.data).decode('ascii')}"
    if file.mime_type == "application/pdf":
        return {"type": "file", "file": {"filename": file.name, "file_data": url}}
    return {"type": "image_url", "image_url": {"url": url}}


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

    def complete_file(
        self,
        file: SentFile,
        messages: Messages,
        system: str,
        warnings: list[str] | None = None,
        **kwargs: Any,
    ) -> str:
        check_limits(file)
        if not messages or messages[-1]["role"] != "user":
            raise ValueError("file mode needs a final user message")
        last = messages[-1]["content"]
        if not isinstance(last, str):
            raise TypeError("file mode takes text for the final user message")
        content = [file_part(file), {"type": "text", "text": last}]
        return self.complete(
            [*messages[:-1], {"role": "user", "content": content}], system, **kwargs
        )
