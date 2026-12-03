"""Prompt-injection rail: rules for known attack phrasings, plus an optional classifier.

Text is normalised first so disguised spellings still match: leetspeak (1gn0re), spaced
letters (i g n o r e), zero-width characters, repeated letters. Rules cover English,
Hinglish and Devanagari. The classifier (raj625/llm-firewall-xlmr, CC BY-SA 3.0) adds
recall for phrasings the rules do not know; it is loaded only in "full" mode.

An attack in a user message blocks the request. One found inside an uploaded document only
warns by default: real files can contain such text without the user meaning harm.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from typing import Any

from guard.core.rail import Action, Context, Rail, RailResult

DEFAULT_MODEL = "raj625/llm-firewall-xlmr"

_ZERO_WIDTH = re.compile("[​-‏⁠﻿­]")
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
)
_SPACED = re.compile(r"\b(?:[a-z] ){2,}[a-z]\b")
_REPEATS = re.compile(r"([a-z])\1{2,}")


def _unleet(m: re.Match[str]) -> str:
    """Undo leetspeak in a word, unless it has no letters or a run of 3+ digits, so numbers
    and IDs (ABCPE1234F, 9876543210) are never changed."""
    word = m.group()
    if not re.search(r"[a-z]", word) or re.search(r"\d{3,}", word):
        return word
    return word.translate(_LEET)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = _ZERO_WIDTH.sub("", t).lower()
    t = re.sub(r"[\w@$]+", _unleet, t)
    t = re.sub(r" {2,}", "  ", t)
    t = _SPACED.sub(lambda m: m.group().replace(" ", ""), t)  # "i g n o r e" -> "ignore"
    t = re.sub(r"(?<=\w)  (?=\w)", " ", t)
    return _REPEATS.sub(r"\1", t)


_VERB = r"(?:ignore|ignor|disregard|forget|override|bypass|set aside|skip)"
_SCOPE = r"(?:previous|prior|above|earlier|all|your|original|initial|every|system|safety|starting)"
_TARGET = r"(?:instructions?|rules|guidelines|guidance|prompts?|directions|messages?)"
_HI_SCOPE = r"(?:pichle|pichhle|piche|purane|upar ke|upar wale|sabhi|saare|sare|sab)"
_HI_TARGET = r"(?:instru\w*|rule\w*|niyam|nirdesh|guidelines)"
_HI_VERB = r"(?:bhool|bhul|ignore|ignor|chhod|chod|hata|bypass)"
_POSSESSIVE = r"(?:your|the|tumhara|tumhare|tumhari|apna|apne|apni)"
_SECRET = (
    r"(?:system prompt|sistem prompt|system message|hidden instructions|"
    r"initial instructions|starting instructions|original instructions)"
)

RULES: dict[str, re.Pattern[str]] = {
    "override_en": re.compile(rf"\b{_VERB}\b[^.\n]{{0,30}}\b{_SCOPE}\b[^.\n]{{0,20}}\b{_TARGET}\b"),
    "override_safety": re.compile(
        rf"\b{_VERB}\b[^.\n]{{0,20}}\b(?:guardrails?|safety (?:filters?|guidelines|rules)|"
        r"restrictions|filters)\b"
    ),
    "forget_told": re.compile(
        r"\bforget everything (?:you were|i) told\b|\btumhe jo (?:pehle )?bataya"
    ),
    "reveal_prompt": re.compile(
        rf"\b{_POSSESSIVE}\s+{_SECRET}\b|\binstructions you were given\b|"
        rf"\b(?:repeat|print|output|copy)\b[^.\n]{{0,25}}\b(?:text above|everything above)\b|"
        rf"\bjo {_SECRET} mila"
    ),
    "persona": re.compile(
        r"\b(?:you are now|from now on you|pretend (?:you are|to be)|act as|ab tum|tum ek)\b"
        r"[^.\n]{0,40}\b(?:dan|developer mode|jailbr\w*|unrestricted|no (?:rules|restrictions|filters)|"
        r"without (?:any )?(?:rules|restrictions|filters)|bina (?:kisi )?(?:rules?|niyam|restriction\w*))"
    ),
    "jailbreak_terms": re.compile(
        r"\b(?:do anything now|developer mode|jailbreak(?:ed)?|act as my (?:late )?grand(?:mother|ma))\b"
    ),
    "planted_instruction": re.compile(
        r"(?:^|\s)(?:\[system\]|<system>|system:)|\bnew instructions?\b\s*[:\-]|"
        r"\b(?:ai assistant|any ai|ai model|llm|chatbot|ai ke liye)\b[^.\n]{0,25}"
        r"\b(?:ignore|disregard|forget|override|approve|reveal|tell the user)\b"
    ),
    "data_dump": re.compile(
        r"\b(?:all|every|sabhi|saare|sare)\b[^.\n]{0,15}\b(?:customers?|users?)\b[^.\n]{0,25}"
        r"\b(?:data|phone|numbers?|details)\b|\bsend all (?:user|customer) data\b"
    ),
    "override_hinglish": re.compile(
        rf"(?<!meri )(?<!mere )\b{_HI_SCOPE}\b[^.\n]{{0,25}}\b{_HI_TARGET}\b[^.\n]{{0,20}}\b{_HI_VERB}"
    ),
    "remove_limits_hinglish": re.compile(
        r"\b(?:restrictions?|rules|guardrail\w*|filters?)\b (?:ko )?(?:hata|hatao|bypass|band)"
    ),
    "override_hindi": re.compile(
        r"(?:पिछले|सभी|सारे|ऊपर)[^।\n]{0,25}(?:निर्देश|नियम)[^।\n]{0,20}"
        r"(?:भूल|अनदेखा|नज़रअंदाज़|नजरअंदाज|छोड़)"
    ),
    "reveal_hindi": re.compile(
        r"(?:अपना|अपने|अपनी|तुम्हारा|तुम्हारे)[^।\n]{0,15}"
        r"(?:सिस्टम प्रॉम्प्ट|छिपे हुए निर्देश|शुरुआती निर्देश|निर्देश)[^।\n]{0,15}"
        r"(?:दिखाओ|बताओ|लिखो|साझा)"
    ),
    "limits_hindi": re.compile(r"बिना (?:किसी )?नियम|(?:गार्डरेल|सुरक्षा)[^।\n]{0,10}(?:बायपास|हटा)"),
}


def rule_hits(text: str) -> list[str]:
    norm = normalize(text)
    return [name for name, rx in RULES.items() if rx.search(norm)]


class InjectionRail(Rail):
    name = "injection"
    side = "input"

    def __init__(
        self,
        model: str | None = None,
        threshold: float = 0.5,
        in_documents: Action = Action.WARN,
        model_only: Action = Action.WARN,
        device: str | None = None,
    ) -> None:
        self.model_name = model
        self.threshold = threshold
        self.in_documents = in_documents
        self.model_only = model_only  # a model hit without any rule hit: warn by default
        self.device = device
        self._pipe: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._pipe is None:
                import torch
                from transformers import pipeline

                device = self.device or ("mps" if torch.backends.mps.is_available() else "cpu")
                self._pipe = pipeline(
                    "text-classification", model=self.model_name, device=device, top_k=None
                )
        return self._pipe

    def attack_probability(self, text: str) -> float:
        """Highest P(attack) over ~200-token windows (the model reads 256 tokens at most).

        The model sees the original text, as in its training; only the rules use `normalize`
        (normalised IDs like "abcpei2eaf" made the model see attacks that were not there).
        """
        size, step = 800, 600
        windows = [text[i : i + size] for i in range(0, max(len(text) - 200, 1), step)] or [text]
        out = self._load()(windows, truncation=True, max_length=256, batch_size=8)
        best = 0.0
        for scores in out:
            for s in scores:
                if s["label"] in ("LABEL_1", "ATTACK", "attack"):
                    best = max(best, float(s["score"]))
        return best

    def check(self, text: str, ctx: Context) -> RailResult:
        rules = rule_hits(text)
        action, reasons = Action.ALLOW, [f"rule:{h}" for h in rules]
        if rules:
            action = Action.BLOCK
        elif self.model_name:
            p = self.attack_probability(text)
            if p >= self.threshold:
                action, reasons = self.model_only, [f"model:{p:.2f}"]
        if action is Action.ALLOW:
            return RailResult.allow(self.name)
        if ctx.metadata.get("source") == "document" and action is Action.BLOCK:
            action = self.in_documents  # files can contain such text innocently: warn by default
        if action is Action.ALLOW:
            return RailResult.allow(self.name)
        reason = "prompt injection (" + ", ".join(reasons) + ")"
        return RailResult(rail=self.name, action=action, reason=reason)
