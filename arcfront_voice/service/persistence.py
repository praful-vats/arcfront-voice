"""Persist a finished call and route it to staff. Shared by simulated and live calls."""

from __future__ import annotations

from typing import Any, Optional

from arcfront_voice.runtime.models import Conversation

# Which end states need a human, and what each human is allowed to see.
QUEUE_KIND = {"booked": "booking_request", "handed_off": "escalation"}
STAFF_FIELDS = {
    "booking_request": ("patient_name", "reason", "preferred_date"),
    "escalation": ("patient_name", "reason"),
}


def minimum_necessary(slots: dict[str, Any], kind: str) -> dict[str, Any]:
    """HIPAA minimum-necessary: send staff only the fields they need for the next action."""
    return {k: slots[k] for k in STAFF_FIELDS.get(kind, ()) if k in slots}


def persist_conversation(store, call_id: str, conv: Conversation,
                         scorecard: Optional[dict] = None) -> Optional[int]:
    store.finish_call(call_id, conv, scorecard)
    kind = QUEUE_KIND.get(conv.state.value)
    if kind:
        return store.enqueue(call_id, conv.practice_id, kind, minimum_necessary(conv.slots, kind))
    return None
