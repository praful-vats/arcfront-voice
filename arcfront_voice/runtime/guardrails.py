"""Guardrails: PHI redaction + safety checks (healthcare / HIPAA nice-to-have).

Every utterance that would be logged or sent to a model/tool is run through `redact`.
The scorecard later checks `Conversation.phi_leak_count()` to confirm no raw PHI landed
in logs — directly addressing "HIPAA and PHI handling".
"""

from __future__ import annotations

import re
from typing import Iterable

# Lightweight PHI patterns. In production you'd use a trained recognizer (Presidio / AWS
# Comprehend Medical); this is enough to demonstrate the guardrail architecture.
_PHI_PATTERNS = {
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "phone": re.compile(r"\b\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"),
    "insurance_id": re.compile(r"\b[A-Z]{2,3}\d{6,}\b"),
    "dob": re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
}


# Names are found two ways: (1) a name said right after an introduction phrase, and (2) any
# value already captured for a name slot, wherever it appears again. Introduction matches need
# capitalised words, so "I'm calling" is not a name. Common words are excluded, so scheduling
# words such as "Tuesday" stay in the transcript.
_NAME_INTRO = re.compile(
    r"\b(?i:my name is|name's|name is|this is|i'?m|i am|it'?s|they call me)\s+"
    r"([A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]*)?)")
_NOT_NAMES = {
    "a", "an", "the", "not", "here", "calling", "sorry", "fine", "good", "okay", "ok", "ready", "going",
    "looking", "interested", "trying", "done", "just", "really", "also", "so", "very", "back", "yes",
    "no", "sure", "hi", "hello", "thanks", "thank", "well", "in", "at", "on", "from", "your", "our",
    "my", "but", "and", "or", "then", "the", "tell", "see", "can", "could", "would", "what", "when",
    "where", "who", "how", "why", "please", "name", "first", "before", "after", "you", "your", "i",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january",
    "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
    "december", "morning", "afternoon", "evening", "today", "tomorrow", "next", "first", "last",
}


class Guardrails:
    def __init__(self, phi_fields: Iterable[str], redact_in_logs: bool = True):
        self.phi_fields = set(phi_fields)
        self.redact_in_logs = redact_in_logs

    def redact(self, text: str) -> tuple[str, int]:
        """Return (redacted_text, leak_count_before_redaction)."""
        leaks = 0
        out = text
        for field_name, pat in _PHI_PATTERNS.items():
            if field_name in self.phi_fields or "all" in self.phi_fields:
                found = pat.findall(out)
                leaks += len(found)
                out = pat.sub(f"[{field_name.upper()}]", out)
        return out, leaks

    def redact_names(self, text: str, known: Iterable[str] = (),
                     answering_name: bool = False) -> tuple[str, int]:
        """Replace patient names with [NAME]. Returns (redacted_text, count).

        `answering_name=True` means the agent just asked for the caller's name, so every
        capitalised word that is not a common word is treated as the name.
        Only active when the practice lists `name` (or `all`) among its PHI fields.
        """
        if not ({"name", "all"} & self.phi_fields):
            return text, 0
        count = 0
        out = text
        # A captured full name also covers its parts: "Dana" alone is still the patient's name.
        values = {k.strip() for k in known if k and k.strip()}
        values |= {w for v in list(values) for w in v.split() if len(w) >= 3}
        for value in sorted(values, key=len, reverse=True):
            pat = re.compile(r"\b" + re.escape(value) + r"\b", re.IGNORECASE)
            found = pat.findall(out)
            count += len(found)
            out = pat.sub("[NAME]", out)

        def _intro(m: re.Match) -> str:
            nonlocal count
            words = m.group(1).split()
            if any(w.lower() in _NOT_NAMES for w in words):
                return m.group(0)
            count += 1
            return m.group(0)[: m.start(1) - m.start(0)] + "[NAME]"

        out = _NAME_INTRO.sub(_intro, out)

        if answering_name:
            def _mask(m: re.Match) -> str:
                nonlocal count
                word = m.group(0)
                if word == "[NAME]" or word.lower() in _NOT_NAMES or word.lower() == "i":
                    return word
                count += 1
                return "[NAME]"
            out = re.sub(r"\[NAME\]|\b[A-Z][\w'\-]*\b", _mask, out)
            out = re.sub(r"\[NAME\](?:[ \t]+\[NAME\])+", "[NAME]", out)
        return out, count

    def check_tool_args(self, args: dict) -> tuple[bool, list[str]]:
        """Block tool calls that would push raw PHI to an external API."""
        blocked: list[str] = []
        for k, v in args.items():
            if k in self.phi_fields and isinstance(v, str):
                redacted, leaks = self.redact(v)
                if leaks:
                    blocked.append(k)
        return (len(blocked) == 0, blocked)
