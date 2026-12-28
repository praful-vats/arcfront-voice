"""Standalone ElevenLabs TTS check. Reads ELEVENLABS_API_KEY from the environment and writes tts_check.mp3.

    python scripts/tts_check.py
"""
import os
import sys

import httpx

VOICE_ID = os.environ.get("ELEVENLABS_VOICE_ID", "EXAVITQu4vr4xnSDxMaL")  # Sarah (stock)
TEXT = "Hello, thank you for calling. How can I help you today?"


def main() -> int:
    key = os.environ.get("ELEVENLABS_API_KEY", "")
    if not key:
        print("ELEVENLABS_API_KEY is not set")
        return 1
    r = httpx.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE_ID}",
        headers={"xi-api-key": key, "Accept": "audio/mpeg"},
        json={"text": TEXT, "model_id": "eleven_flash_v2_5"},
        timeout=30,
    )
    if r.status_code != 200:
        print(f"ElevenLabs returned HTTP {r.status_code}: {r.text[:200]}")
        return 2
    with open("tts_check.mp3", "wb") as f:
        f.write(r.content)
    print(f"ok: wrote tts_check.mp3 ({len(r.content)} bytes) with voice {VOICE_ID}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
