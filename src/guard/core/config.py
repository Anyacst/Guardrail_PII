"""Guard configuration: zero-config India defaults, overridable from a dict or a YAML file."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from guard.core.rail import Action

# Default action per entity type. Anything not listed falls back to `default_action`.
DEFAULT_ACTIONS: dict[str, Action] = {
    "AADHAAR": Action.MASK,
    "PAN": Action.MASK,
    "GSTIN": Action.MASK,
    "IFSC": Action.MASK,
    "UPI": Action.MASK,
    "PHONE": Action.MASK,
    "EMAIL": Action.MASK,
    "VEHICLE": Action.MASK,
    "CARD": Action.MASK,
    "BANK_ACCOUNT": Action.MASK,
    "PERSON": Action.MASK,
    "ADDRESS": Action.MASK,
    "DOB": Action.MASK,
}


class VaultConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_minutes: float = Field(default=30, gt=0)


class GuardConfig(BaseModel):
    """All settings. Unknown keys are rejected so typos in guard.yaml fail loudly."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["lite", "standard", "full"] = "lite"
    monitor: bool = False
    actions: dict[str, Action] = Field(default_factory=lambda: dict(DEFAULT_ACTIONS))
    default_action: Action = Action.MASK
    allow: list[str] = Field(default_factory=list)
    vault: VaultConfig = Field(default_factory=VaultConfig)
    workers: int = Field(default=4, ge=1)
    # Names and addresses model, used in "standard" and "full" modes.
    ner_model: str = "LatentAILabs/chitragupta-pii-indic"
    ner_min_score: float = Field(default=0.6, ge=0, le=1)
    # Prompt injection ("full" mode). Rule hits block; a model hit alone warns by default.
    injection_model: str = "raj625/llm-firewall-xlmr"
    injection_threshold: float = Field(default=0.5, ge=0, le=1)
    injection_model_only: Action = Action.WARN
    injection_in_documents: Action = Action.WARN
    # OCR for scanned pages and images. Missing language packs are skipped, not fatal.
    # Real IDs the LLM writes on its own (it only ever saw placeholders): mask, block or allow.
    output_leak: Action = Action.MASK
    ocr_languages: str = "eng+hin"
    tessdata_dir: str | None = None

    def action_for(self, entity_type: str, value: str | None = None) -> Action:
        """Policy for one entity: allow-listed values pass, else the per-type action."""
        if value is not None and value.strip().casefold() in self._allow_set:
            return Action.ALLOW
        return self.actions.get(entity_type, self.default_action)

    def is_allowed(self, value: str) -> bool:
        return value.strip().casefold() in self._allow_set

    @property
    def _allow_set(self) -> set[str]:
        return {v.strip().casefold() for v in self.allow}

    @classmethod
    def from_yaml(cls, path: str | Path) -> GuardConfig:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{path}: top level must be a mapping")
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GuardConfig:
        data = dict(data)
        # Per-type overrides merge onto the defaults instead of replacing them.
        overrides = data.pop("actions", None) or {}
        cfg = cls.model_validate(data)
        if overrides:
            merged = dict(cfg.actions)
            merged.update({k.upper(): Action(v) for k, v in overrides.items()})
            cfg = cfg.model_copy(update={"actions": merged})
        return cfg

    @classmethod
    def load(cls, source: GuardConfig | dict[str, Any] | str | Path | None) -> GuardConfig:
        if source is None:
            return cls()
        if isinstance(source, GuardConfig):
            return source
        if isinstance(source, dict):
            return cls.from_dict(source)
        return cls.from_yaml(source)
