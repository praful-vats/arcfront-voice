"""Typed, config-driven configuration — the multi-tenant unit of the runtime.

One `PracticeConfig` == one healthcare tenant (a practice, location, language and
operational workflow). Swapping a YAML file swaps the entire agent behaviour, which is
exactly the "config-driven, multi-tenant infrastructure that supports different healthcare
practices, locations, languages and operational workflows" requirement in the JD.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

import yaml
from pydantic import BaseModel, Field


class Language(str, Enum):
    EN = "en"
    ES = "es"
    HI = "hi"
    ZH = "zh"


class ToolName(str, Enum):
    CHECK_AVAILABILITY = "check_availability"
    BOOK_APPOINTMENT = "book_appointment"
    LOOKUP_PATIENT = "lookup_patient"
    REFILL_REQUEST = "refill_request"
    TRIAGE_ESCALATE = "triage_escalate"


class WorkflowName(str, Enum):
    APPOINTMENT_SCHEDULING = "appointment_scheduling"
    REFILL = "refill"
    INTAKE = "intake"


class GuardrailConfig(BaseModel):
    """PHI handling + safety. Maps to the healthcare/HIPAA nice-to-have."""

    phi_fields: list[str] = Field(
        default_factory=lambda: ["name", "dob", "ssn", "insurance_id", "address"]
    )
    redact_in_logs: bool = True
    allow_human_handoff: bool = True
    block_tools_on_phi_leak: bool = True
    max_barge_ins: int = 5


class EscalationConfig(BaseModel):
    """Human handoff triggers — the 'fallbacks and human handoffs' JD bullet."""

    trigger_intents: list[str] = Field(
        default_factory=lambda: ["medical_emergency", "angry", "complaint", "suicidal"]
    )
    target: str = "triage_nurse"
    transfer_number: Optional[str] = None   # E.164 staff line for a warm transfer
    fallback_message: str = "Let me connect you with a human who can help right away."


class PracticeMeta(BaseModel):
    id: str
    name: str
    location: str = "San Francisco, CA"
    timezone: str = "America/Los_Angeles"
    phone_number: Optional[str] = None      # E.164 number the clinic's calls arrive on


class PracticeConfig(BaseModel):
    practice: PracticeMeta
    workflow: WorkflowName
    language: Language = Language.EN
    locale: str = "en-US"
    tools: list[ToolName] = Field(default_factory=list)
    required_slots: list[str] = Field(default_factory=list)
    guardrails: GuardrailConfig = Field(default_factory=GuardrailConfig)
    escalation: EscalationConfig = Field(default_factory=EscalationConfig)
    max_turns: int = 24
    # Scenario knobs for the synthetic caller / eval harness.
    scenario: dict[str, Any] = Field(default_factory=dict)


def load_practice(path: str) -> PracticeConfig:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return PracticeConfig(**data)


def dump_practice(cfg: PracticeConfig, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg.model_dump(mode="json"), fh, sort_keys=False)
