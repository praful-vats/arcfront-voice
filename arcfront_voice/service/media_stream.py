"""One coroutine per phone call: Twilio media <-> STT -> LiveSession -> TTS -> Twilio media.

Concurrency model
  * receiver:      reads Twilio frames and forwards caller audio to speech-to-text.
  * stt_consumer:  reads transcript events. A caller speaking over agent audio clears playback
                   (barge-in) right away, before the turn is finished.
  * turn_worker:   processes one caller turn at a time, then speaks the reply.
  * playback:      streams the reply in 20 ms mu-law frames, so `clear` can cut it off mid-word.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from fastapi import WebSocket

from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.runtime.live_session import LiveSession
from arcfront_voice.service.persistence import persist_conversation

log = logging.getLogger("arcfront.media")

FRAME_BYTES = 160          # 20 ms of 8 kHz mu-law, Twilio's frame size
FRAME_SECONDS = 0.02
BARGE_MIN_WORDS = 2        # ignore one-word noise when judging a caller interruption


@dataclass
class VoiceDeps:
    stt_factory: Callable[[], Any]
    tts: Any                              # .synthesize(text) -> bytes (mu-law 8 kHz)
    store: Any
    practices: dict[str, PracticeConfig]  # practice_id -> config
    session_factory: Callable[[PracticeConfig], LiveSession]
    telephony: Optional[Any] = None       # .transfer(call_sid, number)


async def run_call(ws: WebSocket, deps: VoiceDeps, *, call_id: str, practice: PracticeConfig,
                   stream_sid: str, call_sid: Optional[str]) -> None:
    session = deps.session_factory(practice)
    stt = deps.stt_factory()
    send_lock = asyncio.Lock()
    turn_q: asyncio.Queue[str] = asyncio.Queue()
    st: dict[str, Any] = {"playback": None, "barge_pending": False, "finished": False}

    async def send(obj: dict) -> None:
        try:
            async with send_lock:
                await ws.send_text(json.dumps(obj))
        except Exception:
            log.info("send after close ignored (call %s)", call_id)

    async def playback(audio: bytes) -> None:
        for i in range(0, len(audio), FRAME_BYTES):
            frame = base64.b64encode(audio[i:i + FRAME_BYTES]).decode()
            await send({"event": "media", "streamSid": stream_sid, "media": {"payload": frame}})
            await asyncio.sleep(FRAME_SECONDS)
        await send({"event": "mark", "streamSid": stream_sid, "mark": {"name": "agent_done"}})

    async def speak(text: str) -> Optional[asyncio.Task]:
        if not text:
            return None
        try:
            audio = await deps.tts.synthesize(text)
        except Exception:
            log.exception("tts failed (call %s)", call_id)
            session.conv.notes.append("tts_failed")
            return None
        task = asyncio.create_task(playback(audio))
        st["playback"] = task
        return task

    def agent_speaking() -> bool:
        p = st["playback"]
        return p is not None and not p.done()

    async def barge_in() -> bool:
        if not agent_speaking():
            return False
        st["playback"].cancel()
        await send({"event": "clear", "streamSid": stream_sid})
        st["barge_pending"] = True
        return True

    def finish() -> None:
        if st["finished"]:
            return
        st["finished"] = True
        conv = session.finish()
        persist_conversation(deps.store, call_id, conv, None)

    async def transfer_to_staff() -> None:
        number = practice.escalation.transfer_number
        if not (deps.telephony and number and call_sid):
            session.conv.notes.append("transfer_unavailable")
            return
        try:
            await deps.telephony.transfer(call_sid, number)
        except Exception:
            log.exception("transfer failed (call %s)", call_id)
            session.conv.notes.append("transfer_failed")

    async def stt_consumer() -> None:
        while True:
            ev = await stt.events.get()
            if ev.kind == "partial":
                if len(ev.text.split()) >= BARGE_MIN_WORDS:
                    await barge_in()
            elif ev.kind == "final":
                if ev.text.strip():
                    await barge_in()
                    await turn_q.put(ev.text)
            elif ev.kind == "error":
                log.warning("stt error (call %s): %s", call_id, ev.text)
                session.conv.notes.append(f"stt_error:{ev.text[:40]}")

    async def turn_worker() -> None:
        while True:
            text = await turn_q.get()
            barged = st["barge_pending"]
            st["barge_pending"] = False
            reply = await session.on_patient(text, barged=barged)
            task = await speak(reply.text)
            if reply.handoff:
                if task:
                    await asyncio.wait([task])
                await transfer_to_staff()
                finish()
                return
            if reply.end_call:
                if task:
                    await asyncio.wait([task])
                finish()
                return

    async def receiver() -> None:
        while True:
            msg = json.loads(await ws.receive_text())
            event = msg.get("event")
            if event == "media" and msg.get("media", {}).get("track", "inbound") == "inbound":
                await stt.send_mulaw_b64(msg["media"]["payload"])
            elif event == "stop":
                return

    stt_task = asyncio.create_task(stt_consumer())
    worker_task = asyncio.create_task(turn_worker())
    recv_task = None
    try:
        await stt.start()
        await speak(session.greeting().text)
        recv_task = asyncio.create_task(receiver())
        await asyncio.wait({recv_task, worker_task}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in (stt_task, worker_task, recv_task, st["playback"]):
            if t is not None and not t.done():
                t.cancel()
        try:
            await stt.close()
        except Exception:
            pass
        finish()
        try:
            await ws.close()
        except Exception:
            pass
