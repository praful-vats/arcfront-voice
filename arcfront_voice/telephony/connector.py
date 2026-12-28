"""Telephony connector — the "SIP, call transfers, voicemail detection" JD bullet.

`TelephonyConnector` is the interface the runtime calls. Production implementations sit on
LiveKit SIP (SIP trunk <-> room) or a carrier API: `transfer` is a SIP REFER (blind) or a
bridged transfer (warm), and voicemail is detected from the greeting (answering-machine
detection) before the agent speaks to a machine.

`SimulatedTelephony` is the offline implementation used by the harness and tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol


class TransferMode(str, Enum):
    BLIND = "blind"      # SIP REFER, caller is handed off without the agent staying on
    WARM = "warm"        # agent briefs the human, then bridges the call


class CallOutcome(str, Enum):
    ANSWERED = "answered"
    VOICEMAIL = "voicemail"
    TRANSFERRED = "transferred"
    HUNG_UP = "hung_up"


_VOICEMAIL_MARKERS = (
    "leave a message", "after the tone", "after the beep", "not available",
    "deje un mensaje", "después del tono", "no está disponible",
)


def is_voicemail_greeting(text: str) -> bool:
    """Heuristic answering-machine detection on the first inbound utterance/transcript."""
    t = text.lower()
    return any(m in t for m in _VOICEMAIL_MARKERS)


class TelephonyConnector(Protocol):
    def transfer(self, call_id: str, target: str, mode: TransferMode) -> bool: ...
    def hang_up(self, call_id: str) -> None: ...
    def leave_voicemail(self, call_id: str, message: str) -> bool: ...


@dataclass
class SimulatedTelephony:
    """In-memory connector recording every action so tests can assert on them."""
    log: list[tuple[str, str, str]] = field(default_factory=list)

    def transfer(self, call_id: str, target: str, mode: TransferMode) -> bool:
        self.log.append((call_id, "transfer", f"{target}:{mode.value}"))
        return True

    def hang_up(self, call_id: str) -> None:
        self.log.append((call_id, "hangup", ""))

    def leave_voicemail(self, call_id: str, message: str) -> bool:
        self.log.append((call_id, "voicemail", message[:80]))
        return True
