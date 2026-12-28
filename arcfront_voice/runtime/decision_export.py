"""Export a call's decision trace as JSONL: one record per decision, situation -> decision -> outcome.

Privacy rules, enforced here rather than trusted to callers:
- Caller text is never exported. Names are not yet redacted from transcripts, so text stays out entirely.
- Only allow-listed data keys are kept. Field *values* never appear; field *names* can.
- Records carry no patient identifiers. Call ids are random, not derived from the patient.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

EXPORTED_DATA_KEYS = ("field", "fields_found", "barged", "trigger", "latency_ms")
SCHEMA = "arcfront.decision/v1"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds")


def to_records(events: Iterable[dict], call_id: Optional[str] = None,
               practice: Optional[str] = None) -> list[dict]:
    """Turn raw trace events into export records. `outcome` is the next decision in the same call."""
    events = list(events)
    call_id = call_id or uuid.uuid4().hex[:12]
    records: list[dict] = []
    for i, ev in enumerate(events):
        data = ev.get("data") or {}
        kept = {k: data[k] for k in EXPORTED_DATA_KEYS if k in data}
        records.append({
            "schema": SCHEMA,
            "call_id": call_id,
            "practice": practice,
            "seq": i,
            "ts": _iso(ev["ts"]) if "ts" in ev else None,
            "situation": events[i - 1]["kind"] if i > 0 else "call_start",
            "decision": ev["kind"],
            "reason": ev.get("why", ""),
            "data": kept,
            "outcome": events[i + 1]["kind"] if i + 1 < len(events) else "call_end",
        })
    return records


def to_jsonl(records: Iterable[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records)
