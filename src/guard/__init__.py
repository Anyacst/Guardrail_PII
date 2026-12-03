"""guard: India-first PII guardrail for LLMs."""

from guard.core.config import GuardConfig
from guard.core.errors import GuardBlocked
from guard.core.pipeline import PipelineResult
from guard.core.rail import Action, Context, Entity, Rail, RailResult
from guard.core.receipt import Receipt
from guard.documents import PreparedDocument
from guard.integrations import guarded
from guard.llm.base import LLMAdapter, LLMRefusal
from guard.masking.restore import RestoreResult
from guard.sdk import ChatResult, Guard, MaskResult

__all__ = [
    "Action",
    "ChatResult",
    "Context",
    "Entity",
    "Guard",
    "GuardBlocked",
    "GuardConfig",
    "LLMAdapter",
    "LLMRefusal",
    "MaskResult",
    "PipelineResult",
    "PreparedDocument",
    "Rail",
    "RailResult",
    "Receipt",
    "RestoreResult",
    "guarded",
]
__version__ = "0.1.0"
