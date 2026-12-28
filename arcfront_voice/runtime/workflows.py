"""Workflow definitions: the operational logic per practice type.

A workflow lists the slots the agent must collect and the localized prompts. Swapping the
workflow and practice YAML changes the agent's behavior without code changes.

Wording rule: a booking is a *request* that the front desk confirms. The agent never tells a
caller their appointment is confirmed, because a human has not confirmed it yet.
"""

from __future__ import annotations

from typing import Dict

GREETINGS: Dict[str, str] = {
    "en": "Hi, you've reached {practice}. I'm the automated assistant.",
    "es": "Hola, ha llamado a {practice}. Soy el asistente automático.",
}

WORKFLOWS: Dict[str, dict] = {
    "appointment_scheduling": {
        "required_slots": ["patient_name", "dob", "reason", "preferred_date"],
        "questions": {
            "patient_name": {
                "en": "May I get your full name, please?",
                "es": "¿Me puede dar su nombre completo, por favor?",
            },
            "dob": {
                "en": "And your date of birth?",
                "es": "¿Y su fecha de nacimiento?",
            },
            "reason": {
                "en": "What's the reason for your visit today?",
                "es": "¿Cuál es el motivo de su visita hoy?",
            },
            "preferred_date": {
                "en": "What day works best for you?",
                "es": "¿Qué día le viene mejor?",
            },
        },
        "bargein_ack": {
            "en": "Of course, go ahead.",
            "es": "Claro, adelante.",
        },
        "confirm": {
            "en": "Thanks. I've sent your appointment request to our front desk, and they will confirm it with you shortly.",
            "es": "Gracias. He enviado su solicitud de cita a recepción, y le confirmarán pronto.",
        },
        "done": {
            "en": "Take care, goodbye!",
            "es": "¡Cuídese, adiós!",
        },
    },
    "refill": {
        "required_slots": ["patient_name", "medication", "pharmacy"],
        "questions": {
            "patient_name": {"en": "May I get your name, please?"},
            "medication": {"en": "Which medication needs a refill?"},
            "pharmacy": {"en": "Which pharmacy should we send it to?"},
        },
        "bargein_ack": {"en": "Sure, go ahead."},
        "confirm": {"en": "Thanks. I've sent your refill request to the clinic for review."},
        "done": {"en": "Take care, goodbye!"},
    },
    "intake": {
        "required_slots": ["patient_name", "dob", "insurance_id", "reason"],
        "questions": {
            "patient_name": {"en": "Welcome. What's your name?"},
            "dob": {"en": "Date of birth?"},
            "insurance_id": {"en": "Your insurance ID, please?"},
            "reason": {"en": "Reason for the visit?"},
        },
        "bargein_ack": {"en": "No problem, continue."},
        "confirm": {"en": "Thanks. A coordinator will follow up to finish your intake."},
        "done": {"en": "Take care, goodbye!"},
    },
}


def get_workflow(name: str) -> dict:
    if name not in WORKFLOWS:
        raise KeyError(f"Unknown workflow: {name}")
    return WORKFLOWS[name]


def get_greeting(language: str) -> str:
    return GREETINGS.get(language, GREETINGS["en"])
