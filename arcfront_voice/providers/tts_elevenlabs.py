"""ElevenLabs text-to-speech adapter.

Requests 8 kHz mu-law audio, the format a phone leg uses, so no transcoding is needed.
"""

from __future__ import annotations

import httpx

API_BASE = "https://api.elevenlabs.io/v1"


class ElevenLabsTTS:
    def __init__(self, api_key: str, voice_id: str, model_id: str = "eleven_multilingual_v2",
                 client: httpx.AsyncClient | None = None, timeout_s: float = 10.0) -> None:
        if not api_key or not voice_id:
            raise RuntimeError("ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID are required")
        self.api_key = api_key
        self.voice_id = voice_id
        self.model_id = model_id
        self._client = client or httpx.AsyncClient(timeout=timeout_s)

    async def synthesize(self, text: str) -> bytes:
        resp = await self._client.post(
            f"{API_BASE}/text-to-speech/{self.voice_id}",
            params={"output_format": "ulaw_8000"},
            headers={"xi-api-key": self.api_key, "Accept": "audio/basic"},
            json={"text": text, "model_id": self.model_id},
        )
        resp.raise_for_status()
        return resp.content
