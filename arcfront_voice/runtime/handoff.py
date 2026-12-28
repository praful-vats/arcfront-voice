"""Human handoff / fallback (the "guardrails, fallbacks and human handoffs" JD bullet).

When an escalation trigger fires (medical emergency, anger, complaint, self-harm), the agent
transfers to a human. In production this drives a LiveKit/SIP transfer; offline it sets the
conversation state and records the handoff turn.
"""

from __future__ import annotations

from typing import Iterable

from arcfront_voice.config.schema import EscalationConfig
from arcfront_voice.runtime.models import AgentAction, Conversation, ConversationState, Speaker, Turn

_KEYWORDS = {
    "medical_emergency": ["emergency", "can't breathe", "cannot breathe", "chest pain", "bleeding"],
    "angry": ["furious", "unacceptable", "terrible service"],
    "complaint": ["complain", "file a complaint", "report this"],
    "suicidal": ["suicide", "end my life", "kill myself"],
}


class HandoffController:
    def __init__(self, cfg: EscalationConfig) -> None:
        self.cfg = cfg

    def should_escalate(self, patient_text: str, detected_intents: Iterable[str]) -> bool:
        if set(detected_intents) & set(self.cfg.trigger_intents):
            return True
        text = patient_text.lower()
        for intent in self.cfg.trigger_intents:
            if any(kw in text for kw in _KEYWORDS.get(intent, [])):
                return True
        return False

    def perform(self, conv: Conversation) -> Turn:
        conv.state = ConversationState.HANDED_OFF
        return Turn(
            speaker=Speaker.AGENT,
            text=self.cfg.fallback_message,
            events=["handoff"],
            action=AgentAction(kind="handoff", handoff_target=self.cfg.target),
        )
