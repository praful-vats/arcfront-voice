"""Shared runtime models: the spoken turn and the conversation record.

A `Turn` is one Decision-Arc node (situation -> action/observation -> outcome). The full
`Conversation` is the arc the scorecard grades.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class Speaker(str, Enum):
    PATIENT = "patient"
    AGENT = "agent"


class TurnEvent(str, Enum):
    VAD_START = "vad_start"
    ENDPOINT = "endpoint"          # silence detected -> user finished
    BARGE_IN = "barge_in"          # user interrupted the agent mid-utterance
    TOOL_CALL = "tool_call"
    HANDOFF = "handoff"
    PHI_REDACTED = "phi_redacted"


class AgentAction(BaseModel):
    kind: str                                  # "tool" | "handoff" | "respond"
    tool: Optional[str] = None
    args: dict[str, Any] = Field(default_factory=dict)
    result: Optional[Any] = None
    handoff_target: Optional[str] = None


class Turn(BaseModel):
    speaker: Speaker
    text: str
    interrupted: bool = False                  # this turn interrupted the other party
    events: list[str] = Field(default_factory=list)
    action: Optional[AgentAction] = None
    end_call: bool = False                      # caller hangs up after this turn
    # Per-turn stage timings (ms) captured by the Tracer.
    timings_ms: dict[str, float] = Field(default_factory=dict)


class ConversationState(str, Enum):
    ACTIVE = "active"
    BOOKED = "booked"
    HANDED_OFF = "handed_off"
    ENDED = "ended"
    MAX_TURNS = "max_turns"


class Conversation(BaseModel):
    practice_id: str
    turns: list[Turn] = Field(default_factory=list)
    slots: dict[str, Any] = Field(default_factory=dict)
    state: ConversationState = ConversationState.ACTIVE
    barge_ins: int = 0
    phi_redactions: int = 0
    phi_leaks: int = 0
    notes: list[str] = Field(default_factory=list)

    def add(self, t: Turn) -> None:
        self.turns.append(t)

    def last_agent_turn(self) -> Optional[Turn]:
        for t in reversed(self.turns):
            if t.speaker == Speaker.AGENT:
                return t
        return None

    def last_patient_turn(self) -> Optional[Turn]:
        for t in reversed(self.turns):
            if t.speaker == Speaker.PATIENT:
                return t
        return None

    def is_terminal(self) -> bool:
        return self.state != ConversationState.ACTIVE

    def phi_leak_count(self) -> int:
        return sum(1 for n in self.notes if n.startswith("PHI_LEAK"))
