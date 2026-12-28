import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcfront_voice.providers.tts_elevenlabs import ElevenLabsTTS  # noqa: E402


def test_elevenlabs_request_shape():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["key"] = req.headers["xi-api-key"]
        seen["body"] = req.read()
        return httpx.Response(200, content=b"\x7f\x7f")

    tts = ElevenLabsTTS("k", "voice1", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    audio = asyncio.run(tts.synthesize("Hola"))
    assert audio == b"\x7f\x7f"
    assert "/text-to-speech/voice1" in seen["url"] and "output_format=ulaw_8000" in seen["url"]
    assert seen["key"] == "k" and b"Hola" in seen["body"]
