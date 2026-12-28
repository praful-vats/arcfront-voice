"""Synthetic patient caller — the other side of the conversation.

This is the "synthetic callers / automated testing" nice-to-have made concrete. Two
implementations:
  * `ScriptedPatientPersona` — deterministic, offline. Drives reproducible regression
    tests by replaying a goal (slot -> value) and an optional barge-in.
  * `LLMPatientPersona`     — production path. An LLM plays the patient from a persona +
    goal, producing varied, realistic interruptions. Lazy-imports the provider.

The engine passes the `pending_slot` the agent just asked for, so the caller answers the
right thing — exactly how a real patient responds to a question.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.runtime.models import Conversation, Speaker, Turn


@dataclass
class CallerResponse:
    turn: Turn
    barge_in: bool = False
    slot_value: Optional[str] = None  # the answer to store for pending_slot, if any


class PatientPersona:
    async def start(self, config: PracticeConfig) -> Turn: ...
    async def respond(self, conv: Conversation, config: PracticeConfig,
                      pending_slot: Optional[str]) -> CallerResponse: ...


class ScriptedPatientPersona(PatientPersona):
    def __init__(self, goal: dict, barge_in_slot: Optional[str] = None,
                 barge_in_line: Optional[str] = None, opening: str = "Hi, I'd like to book an appointment.",
                 escalate_slot: Optional[str] = None, escalate_line: Optional[str] = None):
        self.goal = goal
        self.escalate_slot = escalate_slot
        self.escalate_line = escalate_line
        self.barge_in_slot = barge_in_slot
        self.barge_in_line = barge_in_line or "Oh — wait, sorry, I mean the earliest you have."
        self.opening = opening
        self._barged = False

    async def start(self, config: PracticeConfig) -> Turn:
        return Turn(speaker=Speaker.PATIENT, text=self.opening)

    async def respond(self, conv: Conversation, config: PracticeConfig,
                      pending_slot: Optional[str]) -> CallerResponse:
        # Call ended / agent confirmed -> thank and hang up.
        if pending_slot is None:
            lang = config.language.value
            bye = "Great, thank you! Bye." if lang == "en" else (
                "¡Perfecto, gracias! Adiós." if lang == "es" else "Thank you! Bye.")
            return CallerResponse(Turn(speaker=Speaker.PATIENT, text=bye, end_call=True))

        # Escalation scenario: the caller reports an emergency instead of answering.
        if self.escalate_slot and pending_slot == self.escalate_slot:
            t = Turn(speaker=Speaker.PATIENT, text=self.escalate_line or "I think this is an emergency, I can't breathe.")
            return CallerResponse(t)

        # Barge-in: patient interrupts to blurt the answer while the agent is still talking.
        if (self.barge_in_slot and pending_slot == self.barge_in_slot and not self._barged):
            self._barged = True
            value = str(self.goal.get(pending_slot, ""))
            combined = f"{self.barge_in_line} {value}"
            t = Turn(speaker=Speaker.PATIENT, text=combined, interrupted=True,
                     events=["barge_in"])
            return CallerResponse(t, barge_in=True, slot_value=value)

        value = str(self.goal.get(pending_slot, f"Sorry, I'm not sure about {pending_slot}."))
        t = Turn(speaker=Speaker.PATIENT, text=value)
        return CallerResponse(t, slot_value=value)


class LLMPatientPersona(PatientPersona):
    """Production patient simulator. Lazy import keeps the package importable offline.

    Wire your provider (OpenAI / Anthropic / a fine-tuned patient model) by implementing
    `_generate`. The persona + goal + conversation so far are the prompt; the model returns
    the next patient utterance (and may choose to interrupt, which we detect from a flag).
    """

    def __init__(self, persona: str, goal: str, provider: str = "openai"):
        self.persona = persona
        self.goal = goal
        self.provider = provider

    async def start(self, config: PracticeConfig) -> Turn:
        # In production this is model-generated; we seed a stable opener here.
        return Turn(speaker=Speaker.PATIENT, text="Hi, I need some help please.")

    async def respond(self, conv: Conversation, config: PracticeConfig,
                      pending_slot: Optional[str]) -> CallerResponse:
        try:
            if self.provider == "openai":
                import openai  # noqa: F401
            else:
                raise RuntimeError("unsupported provider")
        except Exception as e:  # pragma: no cover - depends on installed extras
            raise RuntimeError(
                "LLMPatientPersona requires the prod extras (openai). "
                "Install with: pip install -e '.[prod]'"
            ) from e
        # _generate(prompt) -> (text, barge_in)
        raise NotImplementedError("Implement _generate() with your LLM client.")
