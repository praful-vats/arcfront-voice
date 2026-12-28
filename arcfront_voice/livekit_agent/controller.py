"""Transport-independent call controller used by the LiveKit worker.

This is the same LiveSession logic the phone and media-stream paths use. The LiveKit worker only
moves audio. Replies, slot capture, escalation and the booking-request rule all live here, so they
can be tested without a LiveKit server.
"""

from __future__ import annotations

import os
from typing import Optional

from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.runtime.extraction import SlotExtractor
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession, Reply
from arcfront_voice.runtime.models import Conversation


class CallController:
    def __init__(self, cfg: PracticeConfig, extractor: Optional[SlotExtractor] = None) -> None:
        self.session = LiveSession(
            cfg,
            Guardrails(cfg.guardrails.phi_fields, redact_in_logs=cfg.guardrails.redact_in_logs),
            HandoffController(cfg.escalation),
            extractor=extractor,
        )

    def greeting(self) -> str:
        return self.session.greeting().text

    async def on_final_transcript(self, text: str, barged: bool = False) -> Reply:
        return await self.session.on_patient(text, barged=barged)

    def conversation(self) -> Conversation:
        return self.session.finish()

    def drain_trace(self) -> list[dict]:
        return self.session.drain_trace()


def extractor_from_env() -> Optional[SlotExtractor]:
    """Build the Gemini slot extractor from environment variables, or None if no key is set.

    With no key, the controller falls back to scripted capture, so the agent still works.
    """
    from arcfront_voice.providers.llm_gemini import DEFAULT_MODEL, GeminiClient, adc_token_provider

    model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    if os.environ.get("GEMINI_API_KEY"):
        return SlotExtractor(GeminiClient(model, api_key=os.environ["GEMINI_API_KEY"]))
    if os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return SlotExtractor(GeminiClient(
            model, project=os.environ["GOOGLE_CLOUD_PROJECT"],
            location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
            token_provider=adc_token_provider()))
    return None
