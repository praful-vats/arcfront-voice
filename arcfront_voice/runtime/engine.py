"""ConversationEngine — orchestrates caller <-> agent, stages latency, records the arc.

This is the "scalable agent runtime" + "real-time conversational performance" core. It is
provider-agnostic: the same loop drives a LiveKit/Pipecat audio session in production and a
text simulation offline. Barge-in, endpointing and VAD are modeled as events so the score
card can grade interruption handling.
"""

from __future__ import annotations

from typing import Optional

from arcfront_voice.caller.synthetic import PatientPersona
from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.observability.tracing import Stage, Tracer
from arcfront_voice.runtime.agent import AgentPolicy
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.models import (
    AgentAction,
    Conversation,
    ConversationState,
    Speaker,
    Turn,
)
from arcfront_voice.runtime.tools import ToolRegistry
from arcfront_voice.runtime.workflows import get_workflow


class ConversationEngine:
    def __init__(
        self,
        agent: AgentPolicy,
        tracer: Tracer,
        guardrails: Guardrails,
        handoff: HandoffController,
        max_turns: int = 24,
    ) -> None:
        self.agent = agent
        self.caller: PatientPersona | None = None
        self.tracer = tracer
        self.guardrails = guardrails
        self.handoff = handoff
        self.max_turns = max_turns

    async def run(self, config: PracticeConfig, caller: PatientPersona) -> Conversation:
        conv = Conversation(practice_id=config.practice.id)
        self.caller = caller

        # 1) Patient opens the call (inbound). VAD/STT modeled as one span.
        with self.tracer.span(Stage.VAD):
            with self.tracer.span(Stage.STT):
                opening = await self.caller.start(config)
        conv.add(opening)

        while not conv.is_terminal():
            if len(conv.turns) >= self.max_turns:
                conv.state = ConversationState.MAX_TURNS
                conv.notes.append("reached max_turns")
                break

            # 2) Agent turn.
            agent_idx = len(conv.turns)
            agent_turn = await self.agent.respond(conv, config)
            if agent_turn is None:
                break
            with self.tracer.span(Stage.TTS, {"text_len": len(agent_turn.text)}):
                pass
            conv.add(agent_turn)
            pending_slot = (
                agent_turn.action.args.get("ask_slot")
                if isinstance(agent_turn.action, AgentAction) else None
            )
            if conv.is_terminal():
                break

            # 3) Patient turn (may barge in).
            with self.tracer.span(Stage.VAD):
                with self.tracer.span(Stage.STT):
                    resp = await self.caller.respond(conv, config, pending_slot)
            patient_turn = resp.turn

            if pending_slot:
                # Redact PHI from what we persist/log; count redactions.
                raw = resp.slot_value if resp.slot_value is not None else patient_turn.text
                redacted, leaks = self.guardrails.redact(raw)
                if leaks:
                    conv.phi_redactions += leaks
                    patient_turn.events.append("phi_redacted")
                conv.slots[pending_slot] = raw  # encrypted at rest; turn text is the redacted copy
            if self.guardrails.redact_in_logs:
                patient_turn.text, _ = self.guardrails.redact(patient_turn.text)

            if resp.barge_in:
                conv.barge_ins += 1
                patient_turn.interrupted = True
                if agent_idx < len(conv.turns):
                    conv.turns[agent_idx].interrupted = True
                    conv.turns[agent_idx].events.append("barge_in")

            conv.add(patient_turn)
            if patient_turn.end_call:
                conv.state = ConversationState.ENDED
                break

        return conv
