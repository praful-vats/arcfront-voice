"""Tools the agent can call — the "LLM tool calls, external APIs, state management"
JD bullet. In production these wrap real EHR / scheduling / telephony APIs; here they are
deterministic mocks with injected latency so the eval harness is reproducible offline.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any, Callable, Optional

from arcfront_voice.config.schema import ToolName


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any]
    latency_ms: float


# A pluggable backend lets you swap mocks for real APIs per environment.
ToolBackend = Callable[[ToolName, dict[str, Any]], Any]


class ToolRegistry:
    """Registers and executes agent tools with injected latency + guardrail hooks."""

    def __init__(self, backend: Optional[ToolBackend] = None, base_latency_ms: float = 40.0):
        self._backend = backend
        self._base_latency_ms = base_latency_ms

    async def execute(self, name: ToolName, args: dict[str, Any]) -> ToolResult:
        # Simulate network/API latency (real deployments see 20-200ms per call).
        await asyncio.sleep(self._base_latency_ms / 1000.0)
        if self._backend is not None:
            data = self._backend(name, args)
        else:
            data = self._mock(name, args)
        return ToolResult(ok=True, data=data, latency_ms=self._base_latency_ms)

    # ---- offline mocks (deterministic-ish) ----
    def _mock(self, name: ToolName, args: dict[str, Any]) -> dict[str, Any]:
        if name == ToolName.CHECK_AVAILABILITY:
            return {"slots": ["2026-01-12 09:30", "2026-01-12 14:00", "2026-01-13 11:15"]}
        if name == ToolName.BOOK_APPOINTMENT:
            return {"confirmation": f"APT-{random.randint(100000, 999999)}", "status": "confirmed"}
        if name == ToolName.LOOKUP_PATIENT:
            return {"found": True, "patient_id": "PT-44821", "active": True}
        if name == ToolName.REFILL_REQUEST:
            return {"refill_id": f"RX-{random.randint(1000, 9999)}", "status": "queued"}
        if name == ToolName.TRIAGE_ESCALATE:
            return {"escalated": True, "queue": "triage_nurse", "eta_min": 2}
        return {"ok": True}
