# arcfront-voice

> **Voice layer for Arcfront's Decision-Arc eval stack.**  
> Turns real *spoken* work — healthcare patient calls — into verifiable, per-turn training/eval data the way Arcfront already does for text/workflow records.

Arcfront captures **"every turn on the path from situation to outcome"** (Decision Arc Data) from real enterprise work and turns it into RL environments and evals. Today that record is **text / workflow based** — AttuneBench and LEAPBench are built on written multi-turn conversations.

`arcfront-voice` is the **voice capture + eval layer** that extends the same model to real-time speech—covering turn detection, interruption handling, telephony orchestration, and per-stage latency observability.

This repo is a working, config-driven, multi-tenant harness that:

1. Runs a **voice agent** (LiveKit / Pipecat in production, simulated offline) for a healthcare practice.
2. Drives it with a **synthetic patient caller** (LLM persona in prod, scripted offline).
3. Records the **Decision Arc** (every spoken turn) with per-stage latency.
4. Scores the call with a **Decision-Arc Scorecard** (task completion, workflow adherence, slot capture, interruption recovery, guardrail/PHI compliance, latency).
5. Exports **OpenTelemetry** traces and runs a **regression suite**.

## Quick start (no API keys, no audio hardware)

```bash
pip install -e ".[dev]"                # installs only pydantic + pyyaml + pytest
python examples/run_simulation.py      # runs every practice YAML in examples/practices/
python examples/run_regression.py
pytest tests/
```

The simulation runs the *full* conversation engine, tools, guardrails, barge-in recovery, handoff and scoring locally — only the audio I/O (STT/TTS/VAD) is stubbed. The production audio bridge (`arcfront_voice/runtime/pipeline_pipecat.py`) shows exactly where Deepgram / Cartesia / ElevenLabs / Pipecat / LiveKit plug in.

## Architecture

```text
                      ┌─────────────────────────────────────────────┐
Synthetic Caller ──►  │              ConversationEngine             │ ──► Decision Arc
(LLM persona /        │ - turn loop, VAD, endpointing, barge-in     │     (every turn)
 scripted offline)    │ - tool calls, state, guardrails (PHI)       │
                      │ - human handoff + escalation                │
Voice Agent      ◄──  │                                             │
(LiveKit/Pipecat      └───────────────┬───────────────┬─────────────┘
 in prod / rules                      │               │
 offline)                             ▼               ▼
                                  Scorecard       OTel Traces
                               (Decision Arc)   (per-stage latency)
                                      │
                                      ▼
                               Regression suite
                              (expected outcomes)
```

- `arcfront_voice/config/schema.py` — Pydantic `PracticeConfig` (practice, locale, workflow, tools, guardrails, escalation, languages). **This is the multi-tenant unit.**
- `arcfront_voice/runtime/` — agent policy, tools, guardrails, handoff, and the voice pipeline (sim + Pipecat/LiveKit adapter).
- `arcfront_voice/caller/synthetic.py` — synthetic patient caller (offline scripted + LLM persona interface).
- `arcfront_voice/eval/` — Decision-Arc scorecard + regression runner.
- `arcfront_voice/observability/tracing.py` — OTel spans + latency breakdown.
- `arcfront_voice/telephony/connector.py` — SIP/transfer/voicemail-detection abstraction.

## Scope & implementation map

| Capability | Where it lives in this repo |
| :--- | :--- |
| Build voice agents w/ LiveKit, Pipecat | `runtime/pipeline_pipecat.py` (adapter) + `runtime/agent.py` |
| Optimize latency, turn-detection, barge-in, interruptions | `observability/tracing.py` (per-stage ms) + `ConversationEngine` barge-in handling |
| Own telephony: SIP, transfers, voicemail | `telephony/connector.py` |
| Config-driven, multi-tenant runtime (practices, locations, languages) | `config/schema.py` + `examples/practices/*.yaml` (incl. `primary_care_es.yaml`) |
| LLM tool calls, state, guardrails, fallbacks, human handoff | `runtime/tools.py`, `runtime/guardrails.py`, `runtime/handoff.py` |
| Production reliability & observability | `observability/tracing.py`, `eval/scorecard.py` |
| Experiment with emerging voice tech | swappable `VoicePipeline` / `PatientPersona` interfaces |
| End-to-end regression gating & measurable improvements | `eval/regression.py` (regression gates) |

**Additional coverage:** synthetic callers + automated voice-eval regression, multilingual (`primary_care_es.yaml`), OpenTelemetry/SigNoz traces, and healthcare/PHI guardrails (redaction + handoff triggers).

## Why this fits Arcfront's stack

Arcfront already owns the **eval methodology** (Decision Arc, AttuneBench emotional intelligence, LEAPBench trajectory scoring) and the **enterprise record** (400+ partners, 50+ PB, 5,000+ RL envs). Extending that same record to live phone calls introduces speech-specific engineering constraints—VAD, endpointing, barge-in recovery, telephony handoffs, and strict latency budgets.

This repository provides a working, testable starting point for that voice capture and evaluation surface using the existing Decision-Arc model ("situation → outcome").
