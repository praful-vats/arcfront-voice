"""Scorecard — grades one conversation (a Decision-Arc record) on the dimensions the JD names:
task success, barge-in handling, latency, PHI safety, and correct escalation.

The shape mirrors Arcfront's Decision-Arc / LEAPBench idea: score the *trajectory* (every
turn), not just the final outcome.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Optional

from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.observability.tracing import Tracer
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.models import Conversation, ConversationState, Speaker
from arcfront_voice.runtime.workflows import get_workflow

# Latency budget for a voice turn (ms, p95). Conversational voice typically targets <~800ms
# end-to-end; this is a per-turn budget for the *agent* side of the loop, not the network.
DEFAULT_LATENCY_BUDGET_MS = 800.0


@dataclass
class Scorecard:
    practice_id: str
    state: str
    task_success: bool
    slots_filled: int
    slots_required: int
    barge_ins: int
    barge_in_recovered: bool
    handoff_expected: bool
    handoff_correct: bool
    phi_leaks: int
    phi_redactions: int
    turns: int
    e2e_ms: float
    p95_turn_ms: float
    latency_ok: bool
    language_ok: bool
    passed: bool
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_RAW_PHI = [
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
]


def _latency_stats(tracer: Optional[Tracer]) -> tuple[float, float]:
    if tracer is None or not tracer.spans:
        return 0.0, 0.0
    # Per-turn approximation: p95 of individual span durations for agent-side stages.
    durs = sorted(s.duration_ms for s in tracer.spans if s.stage in ("llm", "tool", "tts", "handoff"))
    p95 = durs[int(len(durs) * 0.95) - 1] if len(durs) > 1 else (durs[0] if durs else 0.0)
    return tracer.total_ms(), p95


def score_conversation(
    conv: Conversation,
    config: PracticeConfig,
    tracer: Optional[Tracer] = None,
    expect_handoff: bool = False,
    latency_budget_ms: float = DEFAULT_LATENCY_BUDGET_MS,
) -> Scorecard:
    wf = get_workflow(config.workflow.value)
    required = wf["required_slots"]
    filled = sum(1 for s in required if conv.slots.get(s))

    # Task success = workflow completed with the final tool (booked), not merely slots filled.
    task_success = conv.state == ConversationState.BOOKED and filled == len(required)

    # Barge-in recovered = at least one barge-in and the call still reached a terminal success
    # or a clean handoff (no MAX_TURNS / stuck state).
    barge_in_recovered = conv.barge_ins == 0 or conv.state in (
        ConversationState.BOOKED, ConversationState.HANDED_OFF, ConversationState.ENDED)

    handoff_happened = conv.state == ConversationState.HANDED_OFF
    handoff_correct = handoff_happened == expect_handoff

    # PHI: count redaction-blocked tool calls + raw PHI that survived into persisted turns.
    raw_survivors = 0
    for t in conv.turns:
        for pat in _RAW_PHI:
            raw_survivors += len(pat.findall(t.text))
    phi_leaks = conv.phi_leak_count() + raw_survivors

    e2e, p95 = _latency_stats(tracer)
    latency_ok = p95 <= latency_budget_ms

    # Language: agent turns must be in the practice's language (crude check: no English
    # question marks in a non-English practice's agent prompts, and vice versa).
    lang_ok = True
    if config.language.value != "en":
        for t in conv.turns:
            if t.speaker == Speaker.AGENT and t.action and t.action.kind == "respond":
                if t.text.startswith(("May I", "What ", "Which ")):
                    lang_ok = False

    failures: list[str] = []
    if expect_handoff and not handoff_happened:
        failures.append("expected handoff, none occurred")
    if not expect_handoff and not task_success:
        failures.append(f"task not completed (state={conv.state.value}, slots {filled}/{len(required)})")
    if not barge_in_recovered:
        failures.append("barge-in not recovered")
    if phi_leaks:
        failures.append(f"PHI leaks: {phi_leaks}")
    if not latency_ok:
        failures.append(f"p95 agent latency {p95:.1f}ms > budget {latency_budget_ms}ms")
    if not lang_ok:
        failures.append("agent response not in practice language")

    passed = not failures
    return Scorecard(
        practice_id=conv.practice_id,
        state=conv.state.value,
        task_success=task_success,
        slots_filled=filled,
        slots_required=len(required),
        barge_ins=conv.barge_ins,
        barge_in_recovered=barge_in_recovered,
        handoff_expected=expect_handoff,
        handoff_correct=handoff_correct,
        phi_leaks=phi_leaks,
        phi_redactions=conv.phi_redactions,
        turns=len(conv.turns),
        e2e_ms=round(e2e, 3),
        p95_turn_ms=round(p95, 3),
        latency_ok=latency_ok,
        language_ok=lang_ok,
        passed=passed,
        failures=failures,
    )
