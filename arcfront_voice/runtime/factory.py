"""Wire a PracticeConfig into a ready-to-run engine. One call per tenant/config."""

from __future__ import annotations

from typing import Optional

from arcfront_voice.caller.synthetic import PatientPersona, ScriptedPatientPersona
from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.observability.tracing import Tracer
from arcfront_voice.runtime.agent import RuleBasedAgentPolicy
from arcfront_voice.runtime.engine import ConversationEngine
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.tools import ToolBackend, ToolRegistry


def build_engine(cfg: PracticeConfig, tool_backend: Optional[ToolBackend] = None,
                 tracer: Optional[Tracer] = None) -> ConversationEngine:
    tracer = tracer or Tracer()
    guardrails = Guardrails(cfg.guardrails.phi_fields, redact_in_logs=cfg.guardrails.redact_in_logs)
    handoff = HandoffController(cfg.escalation)
    tools = ToolRegistry(backend=tool_backend)
    agent = RuleBasedAgentPolicy(tools, guardrails, handoff, tracer)
    return ConversationEngine(agent, tracer, guardrails, handoff, max_turns=cfg.max_turns)


def scripted_caller_for(cfg: PracticeConfig) -> PatientPersona:
    """Build the synthetic caller from the practice's `scenario` block."""
    sc = cfg.scenario or {}
    return ScriptedPatientPersona(
        goal=sc.get("goal", {}),
        barge_in_slot=sc.get("barge_in_slot"),
        opening=sc.get("opening", "Hi, I'd like to book an appointment."),
        escalate_slot=sc.get("escalate_slot"),
        escalate_line=sc.get("escalate_line"),
    )
