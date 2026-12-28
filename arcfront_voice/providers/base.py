"""Provider interfaces. Concrete STT/LLM adapters are added once the vendor choice is confirmed."""

from __future__ import annotations

from typing import Protocol


class TextToSpeech(Protocol):
    async def synthesize(self, text: str) -> bytes:
        """Return audio encoded for the telephony leg (8 kHz mu-law for phone calls)."""
        ...


class SpeechToText(Protocol):
    async def transcribe_stream(self, audio_chunks) -> str: ...


class LanguageModel(Protocol):
    async def complete(self, system: str, messages: list[dict]) -> str: ...
