"""Public entry point: `Guard`."""

from __future__ import annotations

import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from guard.core.config import GuardConfig
from guard.core.errors import GuardBlocked
from guard.core.events import EventBus, Handler
from guard.core.pipeline import Pipeline, PipelineResult
from guard.core.rail import Action, Context, Entity, Rail
from guard.core.receipt import Receipt
from guard.masking.placeholder import PLACEHOLDER_RE, PlaceholderFactory
from guard.masking.restore import RestoreResult, restore_text
from guard.masking.sweep import label_type, sweep
from guard.masking.vault import MemoryVault, Vault


def default_rails(config: GuardConfig) -> list[Rail]:
    """Rails for a mode: `lite` = ID rules only; `standard` / `full` add the names model."""
    from guard.detect.leak_rail import OutputLeakRail
    from guard.detect.pii_rail import PiiRail

    rails: list[Rail] = [PiiRail(), OutputLeakRail()]
    if config.mode in ("standard", "full"):
        from guard.detect.ner import NerRail

        if not NerRail.available():
            raise ImportError(
                f"mode {config.mode!r} needs the names model: pip install 'guard-pii[standard]'"
            )
        rails.append(NerRail(model=config.ner_model, min_score=config.ner_min_score))
    if config.mode == "full":
        from guard.detect.injection import InjectionRail

        injection = InjectionRail(
            model=config.injection_model,
            threshold=config.injection_threshold,
            model_only=config.injection_model_only,
            in_documents=config.injection_in_documents,
        )
        rails.insert(0, injection)  # first: an attack is stopped before other checks run
    return rails


@dataclass(slots=True)
class MaskResult:
    text: str  # what may be sent to the LLM
    session: str
    receipt: Receipt
    placeholders: list[str] = field(default_factory=list)  # placeholder names used, in order
    entities: list[Entity] = field(default_factory=list)  # what was masked, original spans

    def __str__(self) -> str:
        return self.text


PLACEHOLDER_NOTE = (
    "Some personal data in this conversation was replaced with placeholders such as "
    "<PAN_1> or <PHONE_2>. When you refer to that data, write the placeholder exactly as it "
    "appears, including the angle brackets. Do not guess, invent or ask for the real values."
)


@dataclass(slots=True)
class ChatResult:
    text: str  # final answer with real values restored
    reply_masked: str  # what the LLM actually wrote (placeholders, no real values)
    messages_masked: list[dict[str, Any]]  # what was sent to the LLM
    receipt: Receipt
    restore_misses: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return self.text


class Guard:
    """Works with zero config: `Guard()`. Pass a dict, a GuardConfig or a path to guard.yaml."""

    def __init__(
        self,
        config: GuardConfig | dict[str, Any] | str | Path | None = None,
        *,
        rails: list[Rail] | None = None,
        vault: Vault | None = None,
    ) -> None:
        self.config = GuardConfig.load(config)
        self.events = EventBus()
        self.vault = vault or MemoryVault(ttl_seconds=self.config.vault.ttl_minutes * 60)
        self.placeholders = PlaceholderFactory(self.vault)
        from guard.documents import DocumentCache

        self.documents = DocumentCache()
        self.files = DocumentCache()  # sanitised copies for send="file"
        self._doc_executor = None
        rails = default_rails(self.config) if rails is None else rails
        self.pipeline = Pipeline(rails, self.config, self.events)

    def on(self, event: str, handler: Handler) -> None:
        self.events.on(event, handler)

    def register(self, rail: Rail) -> None:
        self.pipeline.register(rail)

    def scan(self, text: str, session: str = "default", source: str = "message") -> PipelineResult:
        """Run the input rails and report findings. Does not change the text.

        `source` is "message" or "document" (an attack inside a document only warns)."""
        ctx = Context(session_id=session, side="input", metadata={"source": source})
        return self.pipeline.run(text, ctx)

    def mask(self, text: str, session: str = "default", source: str = "message") -> MaskResult:
        """Replace personal data with placeholders and remember the real values.

        Raises GuardBlocked if policy blocks the text. In monitor mode the text is returned
        unchanged and the receipt shows what would have happened.
        """
        result = self.scan(text, session, source)
        if result.blocked:
            raise GuardBlocked(result.receipt)
        if self.config.monitor:
            return MaskResult(text, session, result.receipt)

        to_mask = _non_overlapping(result.entities(Action.MASK), text)
        # Known-value sweep: other copies of values found now or earlier in this session.
        known = [(e.type, e.value) for e in to_mask]
        known += [(label_type(p), v) for p, v in self.vault.items(session).items()]
        extra = [
            e
            for e in sweep(text, known, result.entities())
            if self.config.action_for(e.type, e.value) is Action.MASK
        ]
        for e in extra:
            result.receipt.count(e.type, Action.MASK)
        to_mask = _non_overlapping(to_mask + extra, text)
        # Text that already looks like a placeholder ("<PHONE_1>" in a template the user
        # pasted) must not collide with ours: new placeholders skip those names, and one that
        # already means a real value in this session is itself hidden as <LITERAL_n>.
        literal = {m.group(0) for m in PLACEHOLDER_RE.finditer(text)}
        if literal:
            known_now = self.vault.items(session)
            clash = [
                Entity("LITERAL", m.group(0), m.start(), m.end(), 1.0, "literal")
                for m in PLACEHOLDER_RE.finditer(text)
                if m.group(0) in known_now
            ]
            to_mask = _non_overlapping(to_mask + clash, text)
        avoid = frozenset(literal)
        # Assign placeholders left to right so numbering follows reading order.
        names = [self.placeholders.placeholder_for(session, e, avoid) for e in to_mask]
        pieces, pos = [], 0
        for ent, name in zip(to_mask, names, strict=True):
            pieces += [text[pos : ent.start], name]
            pos = ent.end
        out = "".join(pieces) + text[pos:]

        if to_mask:
            counts = Counter(e.type for e in to_mask)
            self.events.emit("mask", {"session": session, "counts": dict(counts)})
        return MaskResult(out, session, result.receipt, names, to_mask)

    def check_reply(self, reply: str, session: str = "default") -> RestoreResult:
        """Check the LLM's raw reply, then restore it.

        Real IDs the LLM wrote on its own are removed ("[PHONE removed]") or the reply is
        blocked (GuardBlocked), per `output_leak` in config. Then placeholders are restored.
        """
        policy_action = self.config.output_leak

        def policy(e: Entity) -> Action:
            return Action.ALLOW if self.config.is_allowed(e.value, e.type) else policy_action

        out = self.pipeline.run(reply, Context(session_id=session, side="output"), policy)
        if out.blocked:
            raise GuardBlocked(out.receipt)
        text, removed = reply, Counter()
        if not self.config.monitor:
            leaks = _non_overlapping(out.entities(Action.MASK), reply)
            pieces, pos = [], 0
            for e in leaks:
                pieces += [reply[pos : e.start], f"[{e.type} removed]"]
                pos = e.end
            text = "".join(pieces) + reply[pos:]
            removed = Counter(e.type for e in leaks)
        found = Counter(d.entity.type for d in out.decisions if d.action is not Action.ALLOW)
        if found:
            self.events.emit("leak", {"session": session, "counts": dict(found)})
        result = self.restore(text, session)
        result.removed = dict(removed)
        result.output = {
            "new_pii_in_reply": dict(sorted(found.items())),
            "action": "report only" if self.config.monitor else policy_action.value,
            "restored": result.restored,
            "restore_misses": len(result.misses),
        }
        if result.withheld:
            result.output["withheld_in_links"] = len(result.withheld)
        return result

    def restore(self, text: str, session: str = "default") -> RestoreResult:
        """Put the real values back. Unknown or expired placeholders are reported as misses."""
        result = restore_text(text, self.vault.items(session))
        if result.misses:
            self.events.emit("restore_miss", {"session": session, "placeholders": result.misses})
        return result

    @contextmanager
    def call_session(self, session: str | None):
        """The given session, or a fresh one for this call only, deleted afterwards.

        One-call helpers (chat, chat_with_document, wrap, @guarded) re-send the whole history
        each time, so they need no session across calls. Sharing a fixed "default" would let
        one user's reply restore another user's values."""
        if session is not None:
            yield session
            return
        temp = f"call-{uuid.uuid4().hex}"
        try:
            yield temp
        finally:
            self.vault.drop(temp)

    def chat(
        self,
        messages: list[dict[str, Any]],
        llm: Any,
        model: str | None = None,
        *,
        session: str | None = None,
        system: str | None = None,
        **llm_kwargs: Any,
    ) -> ChatResult:
        """Mask every message, call the LLM, check and restore its reply.

        `llm` is an Anthropic or OpenAI client, an `LLMAdapter`, or a function
        `(messages, system) -> str`. Raises GuardBlocked before any call if policy blocks.
        Without `session`, values live only for this call (pass one to keep them).
        """
        from guard.integrations import mask_content, mask_messages
        from guard.llm.base import as_adapter

        adapter = as_adapter(llm, model)
        with self.call_session(session) as sid:
            receipt = Receipt()
            masked = mask_messages(self, messages, sid, receipt)
            user_system = mask_content(self, system, sid, receipt) if system else ""
            full_system = f"{user_system}\n\n{PLACEHOLDER_NOTE}".strip()

            reply = adapter.complete(masked, full_system, **llm_kwargs)
            restored = self.check_reply(reply, sid)
            receipt.output = restored.output
            return ChatResult(restored.text, reply, masked, receipt, restored.misses)

    def wrap(self, client: Any, session: str | None = None) -> Any:
        """Guard an existing Anthropic or OpenAI client without changing the calling code."""
        from guard.integrations import GuardedClient

        return GuardedClient(self, client, session)

    def guarded(self, session: str | None = None):
        """Decorator using this guard: `@guard.guarded()`."""
        from guard.integrations import guarded

        return guarded(self, session)

    def prepare_document(self, source, session: str | None = None, name=None, progress=None):
        """Extract and mask a file (PDF, image, text) once; cached per session and file.

        Without `session`, the file gets its own session (holding only the file's values)."""
        from guard.documents import prepare_document

        return prepare_document(self, source, session, name, progress)

    def submit_document(self, source, session: str | None = None, name=None, progress=None):
        """Same as prepare_document, in the background: returns a Future."""
        from guard.documents import submit_document

        return submit_document(self, source, session, name, progress)

    def chat_with_document(
        self,
        source,
        question: str,
        llm: Any,
        model: str | None = None,
        *,
        session: str | None = None,
        system: str | None = None,
        send: str = "text",
        **llm_kwargs: Any,
    ) -> ChatResult:
        """Ask an LLM about a file; the answer is restored. `send="text"` (default) sends only
        masked, visible text; `send="file"` (opt-in) a sanitised copy of the PDF or image."""
        from guard.documents import chat_with_document

        return chat_with_document(
            self, source, question, llm, model, session=session, system=system, send=send,
            **llm_kwargs,
        )  # fmt: skip


def _non_overlapping(entities: list[Entity], text: str | None = None) -> list[Entity]:
    """Entities from different rails may overlap. Contained spans are dropped; spans that
    only partly overlap are merged, so the part sticking out is hidden too. The merged span
    takes the type of the longer entity."""
    kept: list[Entity] = []
    for e in sorted(entities, key=lambda e: (e.start, -(e.end - e.start))):
        if not kept or e.start >= kept[-1].end:
            kept.append(e)
        elif e.end > kept[-1].end:
            k = kept[-1]
            longer = k if k.end - k.start >= e.end - e.start else e
            value = (
                text[k.start : e.end] if text is not None else k.value + e.value[k.end - e.start :]
            )
            kept[-1] = Entity(longer.type, value, k.start, e.end, max(k.score, e.score), "merged")
    return kept
