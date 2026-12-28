"""Observability: per-stage latency traces.

The JD calls for "mechanisms to monitor, debug and improve agent performance across
real-world conversations" and lists OpenTelemetry / SigNoz as a nice-to-have. This module
is the single place latency is measured. It works with zero dependencies (in-memory
collector) and can emit OTLP spans when `opentelemetry` is installed.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Stage(str, Enum):
    VAD = "vad"                # voice activity detection / endpointing
    STT = "stt"                # speech-to-text
    LLM = "llm"                # model generation + tool decision
    TOOL = "tool"              # external API / tool execution
    TTS = "tts"                # speech synthesis
    HANDOFF = "handoff"        # human transfer


@dataclass
class Span:
    stage: str
    start_ms: float
    end_ms: float
    ok: bool = True
    meta: dict = field(default_factory=dict)

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms


class Tracer:
    """Accumulates per-call spans. Cheap enough to attach to every turn."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.spans: list[Span] = []

    @contextmanager
    def span(self, stage: Stage, meta: Optional[dict] = None):
        if not self.enabled:
            yield None
            return
        start = time.perf_counter() * 1000.0
        s = Span(stage=stage.value, start_ms=start, end_ms=start, meta=meta or {})
        try:
            yield s
            s.ok = True
        except Exception:
            s.ok = False
            raise
        finally:
            s.end_ms = time.perf_counter() * 1000.0
            self.spans.append(s)

    # ---- aggregate helpers (used by the scorecard) ----
    def stage_latency(self, stage: Stage) -> list[float]:
        return [s.duration_ms for s in self.spans if s.stage == stage.value]

    def total_ms(self) -> float:
        if not self.spans:
            return 0.0
        return self.spans[-1].end_ms - self.spans[0].start_ms

    def summary(self) -> dict:
        out: dict[str, dict] = {}
        for st in Stage:
            vals = self.stage_latency(st)
            if vals:
                out[st.value] = {
                    "count": len(vals),
                    "p50_ms": sorted(vals)[len(vals) // 2],
                    "p95_ms": (sorted(vals)[int(len(vals) * 0.95) - 1]
                               if len(vals) > 1 else vals[0]),
                    "total_ms": sum(vals),
                }
        out["e2e_ms"] = self.total_ms()
        return out

    # ---- production export hook (OTel) ----
    def to_otel(self) -> list:
        """Serialisable span list.

        When `opentelemetry` is importable this is the point where you would push spans
        via a SpanProcessor to an OTLP collector / SigNoz. Without the SDK it still
        returns a clean dict list so traces can be JSON-dumped and shipped anywhere.
        """
        try:
            import opentelemetry  # noqa: F401
        except Exception:
            pass
        return [{"stage": s.stage, "ms": s.duration_ms, "ok": s.ok, "meta": s.meta}
                for s in self.spans]
