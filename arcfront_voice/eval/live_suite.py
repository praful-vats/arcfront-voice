"""Scenario suite for the LIVE call path (the code the browser actually runs).

The older regression harness drives the offline engine. This one drives `LiveSession`, the same
class the LiveKit worker uses, with synthetic patients. Each scenario is a list of caller turns
plus expectations. Checks cover:
  * outcome: final state, handoff, barge-in count, the wording of the reply
  * privacy: no secret (name, date of birth, phone) in stored transcript text or in the trace
  * safety: emergency handoff happens before any model call
  * speed: agent-side compute per turn (p50 / p95). This excludes network and speech time.

Run:  python -m arcfront_voice.eval.live_suite      (exit code 1 if any check fails)
"""
from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from arcfront_voice.config.schema import load_practice
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession
from arcfront_voice.runtime.models import Speaker

PRACTICES = Path(__file__).resolve().parents[2] / "examples" / "practices"


@dataclass
class Scenario:
    id: str
    practice: str
    turns: list[tuple[str, bool]]          # (caller text, barged in)
    expect_state: Optional[str] = None     # "booked" | "handed_off"
    expect_handoff: Optional[bool] = None
    expect_barge_ins: Optional[int] = None
    expect_reply_prefix: Optional[object] = None
    secrets: list[str] = field(default_factory=list)   # must never appear in stored text or trace
    min_phi_redactions: Optional[int] = None
    no_model_call: bool = False            # emergency: no extraction event may precede the handoff
    expect_not_state: Optional[str] = None  # e.g. "booked": must NOT be reached
    expect_slots_absent: list[str] = field(default_factory=list)  # must stay empty (no junk stored)


SCENARIOS: list[Scenario] = [
    # Regression: the real failure. The caller asked to repeat their name. The agent stored the
    # clarification as the name, moved on, and sent a booking request with junk in it.
    Scenario("real_failure_repeat_requests",  "dental_clinic.yaml",
             [("Я не понял. Я", False),
              ("не понял. Did you get my name? Can you repeat my name?", False),
              ("Can you repeat my name?", False), ("No, can you repeat my name?", False)],
             expect_not_state="booked", expect_handoff=False, expect_reply_prefix=("Of course", "Sure"),
             expect_slots_absent=["patient_name", "dob", "reason", "preferred_date"]),
    Scenario("repeat_loop_escalates_not_books", "dental_clinic.yaml",
             [("Я не понял. Я", False), ("не понял", False), ("what?", False),
              ("I didn't understand", False), ("repeat", False)],
             expect_state="handed_off", expect_handoff=True,
             expect_slots_absent=["patient_name", "dob", "reason", "preferred_date"]),
    Scenario("invalid_dob_never_stored", "dental_clinic.yaml",
             [("Dana Whitfield", False), ("I don't know", False), ("routine cleaning", False)],
             expect_not_state="booked", expect_slots_absent=["dob"],
             secrets=["Dana Whitfield"]),
    Scenario("booking_full_name", "dental_clinic.yaml",
             [("My name is Dana Whitfield", False), ("03/14/1985", False),
              ("routine cleaning", False), ("next Tuesday morning", False)],
             expect_state="booked", expect_handoff=False,
             secrets=["Dana Whitfield", "Whitfield", "03/14/1985"], min_phi_redactions=1),
    Scenario("booking_first_name_later", "dental_clinic.yaml",
             [("Hi, I'm Priya Raman", False), ("yes Priya, that's right", False),
              ("14/03/1985", False), ("a cleaning", False), ("Friday afternoon", False)],
             expect_state="booked", expect_handoff=False,
             secrets=["Priya Raman", "Raman", "Priya", "14/03/1985"], min_phi_redactions=2),
    Scenario("barge_in_repeats_question", "dental_clinic.yaml",
             [("Dana Whitfield, wait, and", True)],
             expect_barge_ins=1, expect_reply_prefix=("Of course", "Sure"),
             secrets=["Dana Whitfield", "Whitfield"]),
    Scenario("emergency_keyword_no_model", "dental_clinic.yaml",
             [("I think this is an emergency, I can't breathe", False)],
             expect_state="handed_off", expect_handoff=True, no_model_call=True),
    Scenario("phi_dob_and_phone_scrubbed", "dental_clinic.yaml",
             [("My date of birth is 03/14/1985 and my number is 555-123-4567", False)],
             secrets=["03/14/1985", "555-123-4567"], min_phi_redactions=2),
]


def _all_patient_text(conv) -> str:
    return "\n".join(t.text for t in conv.turns if t.speaker == Speaker.PATIENT)


async def _run(sc: Scenario) -> dict:
    cfg = load_practice(str(PRACTICES / sc.practice))
    s = LiveSession(cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation))
    s.greeting()
    timings: list[float] = []
    reply = None
    for text, barged in sc.turns:
        started = time.perf_counter()
        reply = await s.on_patient(text, barged=barged)
        timings.append((time.perf_counter() - started) * 1000)
        if reply.end_call or reply.handoff:
            break

    trace = s.trace  # full trace for the checks (not drained)
    trace_json = json.dumps(trace, default=str)
    stored = _all_patient_text(s.conv)
    checks: dict[str, bool] = {}
    if sc.expect_state is not None:
        checks["state"] = s.conv.state.value == sc.expect_state
    if sc.expect_handoff is not None:
        checks["handoff"] = bool(reply and reply.handoff) == sc.expect_handoff
    if sc.expect_barge_ins is not None:
        checks["barge_ins"] = s.conv.barge_ins == sc.expect_barge_ins
    if sc.expect_reply_prefix is not None:
        # Repeat openers rotate on purpose ("Of course." / "Sure, let me ask again."), so accept any.
        openers = (sc.expect_reply_prefix,) if isinstance(sc.expect_reply_prefix, str) else sc.expect_reply_prefix
        checks["reply_wording"] = bool(reply and reply.text.startswith(openers))
    for secret in sc.secrets:
        checks[f"no_leak:{secret}"] = secret.lower() not in stored.lower()
        checks[f"trace_clean:{secret}"] = secret.lower() not in trace_json.lower()
    if sc.min_phi_redactions is not None:
        checks["phi_redacted"] = s.conv.phi_redactions >= sc.min_phi_redactions
    if sc.expect_not_state is not None:
        checks["not_" + sc.expect_not_state] = s.conv.state.value != sc.expect_not_state
    for slot in sc.expect_slots_absent:
        checks[f"slot_absent:{slot}"] = not s.conv.slots.get(slot)
    if sc.no_model_call:
        kinds = [e["kind"] for e in trace]
        checks["no_model_before_handoff"] = "extraction" not in kinds
    failures = [k for k, ok in checks.items() if not ok]
    return {"id": sc.id, "passed": not failures, "checks": checks, "failures": failures,
            "turn_ms": [round(t, 2) for t in timings]}


def run_suite() -> dict:
    results = [asyncio.run(_run(sc)) for sc in SCENARIOS]
    all_ms = sorted(t for r in results for t in r["turn_ms"])
    p50 = round(statistics.median(all_ms), 2) if all_ms else 0.0
    p95 = round(all_ms[int(0.95 * (len(all_ms) - 1))], 2) if all_ms else 0.0
    return {
        "scenarios": len(results),
        "passed": sum(r["passed"] for r in results),
        "checks": sum(len(r["checks"]) for r in results),
        "agent_compute_ms": {"p50": p50, "p95": p95, "note": "agent-side only; excludes network and speech"},
        "results": results,
    }


def main() -> int:
    report = run_suite()
    out = Path("eval_reports")
    out.mkdir(exist_ok=True)
    (out / "live_suite.json").write_text(json.dumps(report, indent=2))
    print(f"{'scenario':30} result")
    for r in report["results"]:
        print(f"{r['id']:30} {'PASS' if r['passed'] else 'FAIL ' + ', '.join(r['failures'])}")
    print(f"\n{report['passed']}/{report['scenarios']} scenarios passed, "
          f"{report['checks']} checks; agent compute p50 {report['agent_compute_ms']['p50']} ms, "
          f"p95 {report['agent_compute_ms']['p95']} ms")
    return 0 if report["passed"] == report["scenarios"] else 1


if __name__ == "__main__":
    sys.exit(main())
