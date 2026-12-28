"""Agent policy — the brain behind each turn.

Two implementations:
  * `RuleBasedAgentPolicy` — deterministic, runs offline with zero API keys. Drives the
    eval harness and proves the full loop (slots, tools, guardrails, handoff, barge-in).
  * `LLMAgentPolicy`     — production path (see README). Builds a system prompt from the
    `PracticeConfig` and calls an LLM for generation + tool selection.

A `VoicePipeline` (see pipeline_pipecat.py) sits *under* this policy: it converts audio to
the text the policy sees, and the policy's text back to audio.
"""

from __future__ import annotations

from typing import Optional, Protocol

from arcfront_voice.config.schema import PracticeConfig, ToolName
from arcfront_voice.observability.tracing import Stage, Tracer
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

FINAL_TOOL = {
    "appointment_scheduling": ToolName.BOOK_APPOINTMENT,
    "refill": ToolName.REFILL_REQUEST,
    "intake": ToolName.LOOKUP_PATIENT,
}


class AgentPolicy(Protocol):
    async def respond(self, conv: Conversation, config: PracticeConfig) -> Optional[Turn]:
        """Produce the agent's next turn, or None if the call is already over."""
        ...


def _txt(config: PracticeConfig, d: dict) -> str:
    """Pick the localized string, falling back to English."""
    return d.get(config.language.value, d["en"])


class RuleBasedAgentPolicy:
    def __init__(
        self,
        tools: ToolRegistry,
        guardrails: Guardrails,
        handoff: HandoffController,
        tracer: Tracer,
    ) -> None:
        self.tools = tools
        self.guardrails = guardrails
        self.handoff = handoff
        self.tracer = tracer

    def _next_slot(self, conv: Conversation, config: PracticeConfig) -> Optional[str]:
        for slot in get_workflow(config.workflow.value)["required_slots"]:
            if not conv.slots.get(slot):
                return slot
        return None

    def _question(self, slot: str, config: PracticeConfig) -> str:
        wf = get_workflow(config.workflow.value)
        return _txt(config, wf["questions"][slot])

    async def respond(self, conv: Conversation, config: PracticeConfig) -> Optional[Turn]:
        if conv.is_terminal():
            return None
        wf = get_workflow(config.workflow.value)

        # 1) Safety / fallback: escalate to a human when a trigger fires.
        last_p = conv.last_patient_turn()
        if last_p and self.handoff.should_escalate(last_p.text, []):
            with self.tracer.span(Stage.HANDOFF, {"target": self.handoff.cfg.target}):
                return self.handoff.perform(conv)

        # 2) Barge-in recovery: acknowledge AND re-ask the pending question so the
        #    caller's next utterance answers something the agent actually asked.
        if conv.turns and conv.turns[-1].interrupted and conv.turns[-1].speaker == Speaker.PATIENT:
            ack = _txt(config, wf["bargein_ack"])
            slot = self._next_slot(conv, config)
            text = f"{ack} {self._question(slot, config)}" if slot else ack
            return Turn(
                speaker=Speaker.AGENT,
                text=text,
                events=["barge_in_recovery"],
                action=AgentAction(kind="respond", args={"ask_slot": slot}),
            )

        # 3) All slots collected -> call the workflow's final tool, then confirm.
        slot = self._next_slot(conv, config)
        if slot is None:
            final_tool = FINAL_TOOL.get(config.workflow.value)
            action = AgentAction(kind="respond")
            events: list[str] = []
            if final_tool and final_tool in config.tools:
                # Minimum necessary: identifiers stay out of external tool calls.
                args = {k: v for k, v in conv.slots.items() if k not in ("dob", "insurance_id", "ssn")}
                ok, blocked = self.guardrails.check_tool_args(args)
                if not ok and config.guardrails.block_tools_on_phi_leak:
                    conv.notes.append(f"PHI_LEAK blocked_tool_args={blocked}")
                else:
                    with self.tracer.span(Stage.TOOL, {"tool": final_tool.value}):
                        result = await self.tools.execute(final_tool, args)
                    action = AgentAction(kind="tool", tool=final_tool.value,
                                         args=args, result=result.data)
                    events.append("tool_call")
            conv.state = ConversationState.BOOKED
            return Turn(speaker=Speaker.AGENT, text=_txt(config, wf["confirm"]),
                        events=events, action=action)

        # 4) Ask for the next missing slot.
        with self.tracer.span(Stage.LLM, {"ask_slot": slot}):
            question = self._question(slot, config)
        redacted, _ = self.guardrails.redact(question)  # agent output is also scrubbed
        return Turn(
            speaker=Speaker.AGENT,
            text=redacted,
            action=AgentAction(kind="respond", args={"ask_slot": slot}),
        )
