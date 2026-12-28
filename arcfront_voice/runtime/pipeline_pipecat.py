"""Production audio bridge boundary (Pipecat / LiveKit Agents).

The conversation logic is independent of audio. A `VoicePipeline` turns a live audio session
into (a) VAD + endpointing events, (b) transcripts for the policy, and (c) TTS audio back to
the caller, and reports barge-in when the caller speaks over TTS. This module is the only
place that imports the audio stack, so the rest of the package stays importable and testable.

The Pipecat pipeline shape this targets:
    transport.input -> VAD -> STT -> [policy: ConversationEngine] -> TTS -> transport.output
with `allow_interruptions=True` so caller speech cancels in-flight TTS (barge-in).
"""

from __future__ import annotations

from typing import Protocol


class VoicePipeline(Protocol):
    async def start(self, room_or_call_id: str) -> None: ...
    async def stop(self) -> None: ...


class PipecatPipeline:
    """Thin adapter. Requires the `prod` extra: pip install -e '.[prod]'."""

    def __init__(self, stt: str = "deepgram", tts: str = "cartesia", vad: str = "silero",
                 allow_interruptions: bool = True) -> None:
        self.stt, self.tts, self.vad = stt, tts, vad
        self.allow_interruptions = allow_interruptions

    def _require(self) -> None:
        try:
            import pipecat  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("PipecatPipeline needs the prod extra: pip install -e '.[prod]'") from e

    async def start(self, room_or_call_id: str) -> None:  # pragma: no cover - needs audio stack
        self._require()
        raise NotImplementedError("Wire transport + services in your deployment entrypoint.")

    async def stop(self) -> None:  # pragma: no cover
        return None
