"""ElevenLabs realtime speech-to-text (Scribe) over WebSocket.

Twilio Media Streams send 8 kHz mu-law audio, which ElevenLabs accepts natively as `ulaw_8000`,
so caller audio is forwarded without transcoding. Commits use server-side VAD, so a segment is
finalized when the caller pauses.

Event names come from the ElevenLabs realtime event reference (`partial_transcript`,
`committed_transcript`, and error events whose names contain "error"). The audio-chunk field
names follow the documented `input_audio_chunk` message; verify them against a live key in the
pilot checklist before go-live.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Optional

WS_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"


@dataclass
class STTEvent:
    kind: str          # "partial" | "final" | "error"
    text: str = ""


class ElevenLabsRealtimeSTT:
    def __init__(self, api_key: str, model_id: str = "scribe_v3_live",
                 vad_silence_secs: float = 0.8, connect: Optional[Callable[..., Any]] = None) -> None:
        if not api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is required for speech-to-text")
        self.api_key = api_key
        self.model_id = model_id
        self.vad_silence_secs = vad_silence_secs
        self._connect = connect
        self._ws: Any = None
        self._reader: Optional[asyncio.Task] = None
        self.events: asyncio.Queue[STTEvent] = asyncio.Queue()

    def url(self) -> str:
        params = {
            "model_id": self.model_id,
            "audio_format": "ulaw_8000",
            "commit_strategy": "vad",
            "vad_silence_threshold_secs": str(self.vad_silence_secs),
            "no_verbatim": "true",
        }
        return WS_URL + "?" + urllib.parse.urlencode(params)

    async def start(self) -> None:
        connect = self._connect
        if connect is None:
            import websockets
            connect = websockets.connect
        self._ws = await connect(self.url(), additional_headers={"xi-api-key": self.api_key})
        self._reader = asyncio.create_task(self._read())

    async def send_mulaw_b64(self, payload: str) -> None:
        """Forward one Twilio media payload (already base64 mu-law)."""
        await self._ws.send(json.dumps({
            "message_type": "input_audio_chunk",
            "audio_base_64": payload,
            "commit": False,
            "sample_rate": 8000,
        }))

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                kind = str(msg.get("message_type", ""))
                if kind == "partial_transcript":
                    await self.events.put(STTEvent("partial", msg.get("text", "")))
                elif kind == "committed_transcript":
                    await self.events.put(STTEvent("final", msg.get("text", "")))
                elif "error" in kind.lower():
                    await self.events.put(STTEvent("error", kind))
        except Exception as e:  # connection dropped: surface it to the call handler
            await self.events.put(STTEvent("error", f"stt_connection:{type(e).__name__}"))

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
