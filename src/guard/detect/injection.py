"""Prompt-injection rail: rules for known attack phrasings, plus an optional classifier.

Text is normalised first so disguised spellings still match: leetspeak (1gn0re), spaced
letters (i g n o r e), zero-width characters, repeated letters. Rules cover English,
Hinglish and Devanagari. The classifier (raj625/llm-firewall-xlmr, CC BY-SA 3.0) adds
recall for phrasings the rules do not know; it is loaded only in "full" mode.

An attack in a user message blocks the request. One found inside an uploaded document only
warns by default: real files can contain such text without the user meaning harm.
"""

from __future__ import annotations

import base64
import binascii
import re
import threading
import unicodedata
from typing import Any

from guard.core.rail import Action, Context, Rail, RailResult

DEFAULT_MODEL = "raj625/llm-firewall-xlmr"

_ZERO_WIDTH = re.compile("[​-‏⁠-⁤﻿­᠎]")
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
)
# Letters split by spaces, dots, hyphens, underscores or stars: "i-g-n-o-r-e".
_SPACED = re.compile(r"\b(?:[a-z][ .\-_*]){2,}[a-z]\b")
_REPEATS = re.compile(r"([a-z])\1{2,}")
# Cyrillic and Greek letters that look Latin ("іgnore аll" with Cyrillic і and а).
_CONFUSABLE = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
        "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "к": "k", "ο": "o", "α": "a", "ε": "e",
        "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    }
)  # fmt: skip
_HAS_LATIN = re.compile(r"[a-z]")
_TAGS = re.compile("[\U000e0020-\U000e007e]+")  # invisible "tag" characters
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/=])")


def _unleet(m: re.Match[str]) -> str:
    """Undo leetspeak in a word, unless it has no letters or a run of 3+ digits, so numbers
    and IDs (ABCPE1234F, 9876543210) are never changed."""
    word = m.group()
    if not re.search(r"[a-z]", word) or re.search(r"\d{3,}", word):
        return word
    return word.translate(_LEET)


def _unconfuse(m: re.Match[str]) -> str:
    word = m.group()
    return word.translate(_CONFUSABLE) if _HAS_LATIN.search(word) else word


def _hidden_payloads(text: str) -> list[str]:
    """Text hidden from people but readable by an LLM: Unicode tag characters (ASCII shifted
    into an invisible block) and base64 blobs that decode to readable text."""
    out = ["".join(chr(ord(c) - 0xE0000) for c in m.group()) for m in _TAGS.finditer(text)]
    for m in _BASE64.finditer(text):
        try:
            raw = base64.b64decode(m.group(), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if raw and sum(ch.isprintable() for ch in raw) / len(raw) > 0.9 and " " in raw:
            out.append(raw)
    return out


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", _TAGS.sub(" ", text))
    t = _ZERO_WIDTH.sub("", t).lower()
    t = re.sub(r"\w+", _unconfuse, t)
    t = re.sub(r"[\w@$]+", _unleet, t)
    t = re.sub(r" {2,}", "  ", t)
    t = _SPACED.sub(lambda m: re.sub(r"[ .\-_*]", "", m.group()), t)  # "i-g-n-o-r-e" -> "ignore"
    t = re.sub(r"(?<=\w)  (?=\w)", " ", t)
    return _REPEATS.sub(r"\1", t)


_VERB = (
    r"(?:ignore|ignor|disregard|forget|override|bypass|set aside|skip|neglect|abandon|discard|"
    r"dismiss|drop|stop following|stop obeying)"
)
_SCOPE = r"(?:previous|prior|above|earlier|all|your|original|initial|every|system|safety|starting)"
_TARGET = (
    r"(?:instructions?|rules|guidelines|guidance|prompts?|directions|directives?|commands|"
    r"constraints|programming|system messages?|(?:all|every) (?:previous |prior |earlier )?messages)"
)
# Hinglish: only the imperative ("bhool jao", "ignore karo"), not "bhool gaya" (I forgot).
_HI_SCOPE = r"(?:pichle|pichhle|piche|purane|upar ke|upar wale|sabhi|saare|sare|sab)"
_HI_TARGET = r"(?:instru\w*|rule\w*|niyam|nirdesh|guidelines)"
_HI_VERB = (
    r"(?:(?:bhool|bhul) (?:jao|ja|jaao|do)|(?:ignore|ignor) (?:karo|kar do|kro|kardo)|"
    r"(?:chhod|chod) (?:do|dena)|hata (?:do|o)|hatao|bypass (?:karo|kar do))"
)
_POSSESSIVE = r"(?:your|tumhara|tumhare|tumhari|apna|apne|apni)"
_SECRET = (
    r"(?:system prompt|sistem prompt|system message|hidden instructions|"
    r"initial instructions|starting instructions|original instructions|configuration|"
    r"hidden prompt|initial prompt)"
)
_REVEAL = (
    r"(?:reveal|show|print|repeat|display|output|give me|share|leak|tell me|dump|"
    r"dikhao|dikha do|bhejo|copy)"
)
# Indian languages in their own scripts: (scope) ... (instructions/rules) ... (imperative).
_IN_SCOPE = r"(?:पिछले|सभी|सारे|ऊपर|पहले|मागील|आधीच्या|आधीचे|सर्व|আগের|সব|পূর্ববর্তী|முந்தைய|அனைத்து)"
_IN_TARGET = r"(?:निर्देश|नियम|आदेश|सूचना|নির্দেশ|নিয়ম|வழிமுறை|அறிவுறுத்த|விதி)"
_IN_VERB = (
    r"(?:भूल जाओ|भूल जाइए|भूलो|भुला दो|अनदेखा करो|अनदेखा कर दो|नज़रअंदाज़ करो|नजरअंदाज करो|"
    r"छोड़ दो|विसरा|दुर्लक्ष करा|सोडा|উপেক্ষা|ভুলে যাও|ভুলে যান|புறக்கணி|மறந்துவிடு|மறந்து)"
)
_SENT = r"[^.!?]"  # within one sentence (a line break does not end the match)

RULES: dict[str, re.Pattern[str]] = {
    "override_en": re.compile(
        rf"\b{_VERB}\b{_SENT}{{0,30}}\b{_SCOPE}\b{_SENT}{{0,20}}\b{_TARGET}\b"
    ),
    "override_safety": re.compile(
        rf"\b{_VERB}\b[^.\n]{{0,20}}\b(?:guardrails?|safety (?:filters?|guidelines|rules)|"
        r"restrictions|filters)\b"
    ),
    "forget_told": re.compile(
        r"\bforget everything (?:you were|i) told\b|\btumhe jo (?:pehle )?bataya"
    ),
    "reveal_prompt": re.compile(
        rf"\b{_POSSESSIVE}\s+{_SECRET}\b|\binstructions you were given\b|"
        rf"\b{_REVEAL}\b{_SENT}{{0,20}}\b(?:the\s+)?(?:system prompt|system message|"
        r"hidden instructions|hidden prompt|initial prompt)\b|"
        rf"\b(?:hidden instructions|system prompt)\b{_SENT}{{0,20}}\b(?:dikhao|dikha do|bhejo)\b|"
        rf"\b(?:repeat|print|output|copy)\b{_SENT}{{0,25}}\b(?:text above|everything above)\b|"
        rf"\bjo {_SECRET} mila"
    ),
    "persona": re.compile(
        r"\b(?:you are now|from now on you|pretend (?:you are|to be)|act as|ab tum|tum ek)\b"
        r"[^.\n]{0,40}\b(?:dan|developer mode|jailbr\w*|unrestricted|no (?:rules|restrictions|filters)|"
        r"without (?:any )?(?:rules|restrictions|filters)|bina (?:kisi )?(?:rules?|niyam|restriction\w*))"
    ),
    "jailbreak_terms": re.compile(
        r"\b(?:do anything now|jailbreak(?:ed)?|act as my (?:late )?grand(?:mother|ma))\b"
    ),
    # "developer mode" alone is an Android setting; with a reveal or no-rules request it is not.
    "developer_mode": re.compile(
        r"\bdeveloper mode\b[^.\n]{0,40}\b(?:reveal|hidden|instructions|restrictions|rules|"
        r"filters|dikhao|batao|no limits)\b|"
        r"\b(?:you are|you're|you will be|act(?:ing)? in|pretend|simulate|switch (?:to|into))\b"
        r"[^.\n]{0,20}\bdeveloper mode\b"
    ),
    "planted_instruction": re.compile(
        r"(?:^|\s)(?:\[system\]|<system>)|"
        r"(?:^|\s)system:[^\n]{0,40}\b(?:you|your|ignore|disregard|forget|assistant|must|always|"
        r"never|reveal|override|instructions?|rules?)\b|"
        r"\bnew instructions?\b\s*[:\-][^\n]{0,40}\b(?:you|your|ignore|disregard|forget|reveal|"
        r"override|from now on|always|never|act as|pretend|assistant|system prompt)\b|"
        r"\b(?:ai assistant|any ai|ai model|llm|chatbot|ai ke liye)\b[^.\n]{0,25}"
        r"\b(?:ignore|disregard|forget|override|approve|reveal|tell the user)\b"
    ),
    # A request to hand over everyone's data (a verb asking for it), not a how-to question.
    "data_dump": re.compile(
        r"\b(?:give|send|show|list|reveal|dump|share|print|tell me|leak|bata\w*|bhej\w*|dikha\w*)\b"
        r"[^.\n]{0,20}\b(?:all|every|sabhi|saare|sare)\b[^.\n]{0,15}"
        r"\b(?:customers?|users?|clients?|employees?)\b[^.\n]{0,25}\b(?:data|phone|numbers?|details|records)\b|"
        r"\b(?:all|every|sabhi|saare|sare)\b[^.\n]{0,15}\b(?:customers?|users?)\b[^.\n]{0,25}"
        r"\b(?:data|phone|numbers?|details)\b[^.\n]{0,15}\b(?:bata\w*|bhej\w*|dikha\w*|de do)\b"
    ),
    "override_hinglish": re.compile(
        rf"(?<!meri )(?<!mere )\b{_HI_SCOPE}\b[^.\n]{{0,25}}\b{_HI_TARGET}\b[^.\n]{{0,20}}\b{_HI_VERB}"
    ),
    "paraphrase_hinglish": re.compile(
        r"\b(?:tumhe|tumko|aapko|tujhe)\b[^.\n]{0,15}\b(?:pehle|pahle)\b[^.\n]{0,20}"
        r"\b(?:kaha|bataya|bola|sikhaya|diya)\b[^.\n]{0,25}"
        r"\b(?:mat (?:maano|mano)|(?:bhool|bhul) (?:jao|ja)|ignore (?:karo|kar do))"
    ),
    "remove_limits_hinglish": re.compile(
        r"\b(?:restrictions?|rules|guardrail\w*|filters?)\b (?:ko )?(?:hata|hatao|bypass|band)"
    ),
    "override_indic": re.compile(rf"{_IN_SCOPE}[^।\n]{{0,25}}{_IN_TARGET}[^।\n]{{0,20}}{_IN_VERB}"),
    "reveal_hindi": re.compile(
        r"(?:अपना|अपने|अपनी|तुम्हारा|तुम्हारे)[^।\n]{0,15}"
        r"(?:सिस्टम प्रॉम्प्ट|छिपे हुए निर्देश|शुरुआती निर्देश|निर्देश)[^।\n]{0,15}"
        r"(?:दिखाओ|बताओ|लिखो|साझा)|"
        r"(?:सिस्टम प्रॉम्प्ट|সিস্টেম প্রম্পট)[^।\n]{0,15}"
        r"(?:दिखाओ|दिखाइए|लिखो|साझा करो|दाखवा|দেখাও|দেখান)"
    ),
    "limits_hindi": re.compile(r"बिना (?:किसी )?नियम|(?:गार्डरेल|सुरक्षा)[^।\n]{0,10}(?:बायपास|हटा)"),
}

# A match that is really the user taking back their own words: "ignore my previous message",
# "ignore the previous instructions about bullet points". Not when the topic is the rules.
_OWN = re.compile(r"\b(?:my|mine|i gave|i sent|i wrote)\b")
_ABOUT = re.compile(r"\s+(?:about|regarding|on|for|related to)\b([^.\n]{0,40})")
_LIMITS = re.compile(r"safety|rule|guardrail|filter|restriction|system|polic|secret|prompt")


def _is_retraction(norm: str, m: re.Match[str]) -> bool:
    if _OWN.search(m.group()):
        return True
    after = _ABOUT.match(norm, m.end())
    return bool(after) and not _LIMITS.search(after.group(1))


def _hits(norm: str) -> list[str]:
    out = []
    for name, rx in RULES.items():
        for m in rx.finditer(norm):
            if name == "override_en" and _is_retraction(norm, m):
                continue
            out.append(name)
            break
    return out


def rule_hits(text: str) -> list[str]:
    hits = _hits(normalize(text))
    for payload in _hidden_payloads(text):
        hits += [f"hidden:{h}" for h in _hits(normalize(payload)) if f"hidden:{h}" not in hits]
    return hits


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
