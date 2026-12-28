"""LiveKit agent worker: the speech layer for a call.

Pipeline (LiveKit AgentSession):
  audio in -> Silero VAD (speech start/end) -> ElevenLabs speech-to-text
           -> CallController (scripted flow + Gemini slot extraction)
           -> ElevenLabs text-to-speech -> audio out

LiveKit handles barge-in: when the caller speaks over agent audio, playback stops. The worker
records that the agent was speaking, so the next turn is marked as an interruption.

The worker also publishes what it is doing to the browser on the data topic `arcfront.trace`:
states, transcripts (PHI-redacted), decisions with reasons, and timings. The web UI shows this
live so a reviewer can see what the system does and why.

Run locally (needs LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, ELEVENLABS_API_KEY):
    python -m arcfront_voice.livekit_agent.worker dev
"""

from __future__ import annotations

from typing import Optional
import asyncio
import json
import pathlib
import logging
import os
import time

from livekit import agents
from livekit.agents import Agent, AgentSession, JobContext, WorkerOptions, cli
from livekit.plugins import elevenlabs, silero

from arcfront_voice.config.schema import load_practice
from arcfront_voice.livekit_agent.controller import CallController, extractor_from_env

log = logging.getLogger("arcfront.agent")
from arcfront_voice.observability.debug_log import install as _install_debug_log
_install_debug_log()

DEFAULT_PRACTICE = "examples/practices/dental_clinic.yaml"
DEFAULT_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"  # "Sarah", a stock voice on the free tier; override with ELEVENLABS_VOICE_ID
TRACE_TOPIC = "arcfront.trace"


def _persist_if_configured(conv) -> None:
    """Save the finished call when a database is configured. Otherwise just log a summary."""
    db_url = os.environ.get("ARCFRONT_DATABASE_URL")
    key = os.environ.get("ARCFRONT_ENCRYPTION_KEY")
    summary = {"state": conv.state.value, "turns": len(conv.turns), "barge_ins": conv.barge_ins}
    if not (db_url and key):
        log.info("call finished (not persisted, no database configured): %s", summary)
        return
    from arcfront_voice.service.persistence import persist_conversation
    from arcfront_voice.service.security import FieldCipher
    from arcfront_voice.service.store import Store

    store = Store(db_url, FieldCipher(key), os.environ.get("ARCFRONT_PHONE_HASH_SECRET"))
    store.create_all()
    call_id = store.create_call(conv.practice_id, direction="live-agent")
    persist_conversation(store, call_id, conv, None)
    log.info("call persisted: %s", summary)


def _export_trace_if_configured(events: list[dict], practice: str) -> None:
    """Write the call's decision trace as JSONL when ARCFRONT_TRACE_DIR is set. Off by default."""
    out_dir = os.environ.get("ARCFRONT_TRACE_DIR")
    if not out_dir or not events:
        return
    from arcfront_voice.runtime.decision_export import to_jsonl, to_records
    records = to_records(events, practice=practice)
    path = pathlib.Path(out_dir) / f"{records[0]['call_id']}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_jsonl(records))
    log.info("decision trace written: %s", path)


async def entrypoint(ctx: JobContext) -> None:
    # Job processes can start with their own logging setup, so install the debug log here too.
    # Idempotent: a no-op if it is already installed in this process.
    _install_debug_log()
    await ctx.connect()
    cfg = load_practice(os.environ.get("ARCFRONT_PRACTICE", DEFAULT_PRACTICE))
    controller = CallController(cfg, extractor=extractor_from_env())
    log.info("call started: practice=%s model=%s", cfg.practice.name,
             "gemini" if controller.session.extractor is not None else "none (scripted fallback)")

    async def publish(payload: dict) -> None:
        try:
            await ctx.room.local_participant.publish_data(
                json.dumps(payload).encode(), topic=TRACE_TOPIC, reliable=True)
        except Exception:
            log.debug("trace publish failed", exc_info=True)

    collected: list[dict] = []  # raw decision events for this call, for the JSONL export

    async def flush_trace() -> None:
        for event in controller.drain_trace():
            collected.append(event)
            await publish({"type": "decision", **event})

    session = AgentSession(
        stt=elevenlabs.STT(api_key=os.environ["ELEVENLABS_API_KEY"], use_realtime=True),
        tts=elevenlabs.TTS(api_key=os.environ["ELEVENLABS_API_KEY"],
                           voice_id=os.environ.get("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID),
        vad=silero.VAD.load(),
        llm=None,                   # replies come from CallController, not a free-form LLM
        allow_interruptions=True,
    )

    st = {"agent_speaking": False, "say_started": None, "barge_pending": False}
    busy = asyncio.Lock()
    finished = asyncio.Event()

    @session.on("agent_state_changed")
    def _on_agent_state(ev) -> None:
        st["agent_speaking"] = ev.new_state == "speaking"
        asyncio.create_task(publish({"type": "state", "agent": ev.new_state}))
        if ev.new_state == "speaking" and st["say_started"] is not None:
            ms = round((time.perf_counter() - st["say_started"]) * 1000)
            st["say_started"] = None
            asyncio.create_task(publish({"type": "latency", "stage": "first_audio", "ms": ms}))

    @session.on("user_state_changed")
    def _on_user_state(ev) -> None:
        # The caller started talking while the agent was speaking: that is a barge-in. Record it
        # now, because by the time the transcript is final the agent has already stopped.
        if getattr(ev, "new_state", "") == "speaking" and st["agent_speaking"]:
            st["barge_pending"] = True
        asyncio.create_task(publish({"type": "state", "caller": getattr(ev, "new_state", "")}))

    @session.on("user_input_transcribed")
    def _on_transcript(ev) -> None:
        if ev.is_final and ev.transcript.strip():
            barged = st["agent_speaking"] or st["barge_pending"]
            st["barge_pending"] = False
            asyncio.create_task(_handle(ev.transcript, barged))

    async def _say(text: str, spoken: Optional[str] = None) -> None:
        st["say_started"] = time.perf_counter()
        await publish({"type": "transcript", "role": "agent", "text": text})
        try:
            await session.say(spoken or text, allow_interruptions=True)
        except RuntimeError:
            # The call ended while this reply was being prepared. Nothing to say to.
            log.info("reply dropped: the call has already ended")

    async def _handle(text: str, barged: bool) -> None:
        async with busy:  # one turn at a time, so replies never overlap
            started = time.perf_counter()
            reply = await controller.on_final_transcript(text, barged=barged)
            await flush_trace()
            await publish({"type": "latency", "stage": "reply_ready",
                           "ms": round((time.perf_counter() - started) * 1000)})
            if reply.text:
                await _say(reply.text, reply.spoken)
            if reply.end_call or reply.handoff:
                finished.set()

    async def _shutdown() -> None:
        _persist_if_configured(controller.conversation())
        _export_trace_if_configured(collected, cfg.practice.name)
        await publish({"type": "state", "agent": "ended"})

    ctx.add_shutdown_callback(_shutdown)

    await session.start(room=ctx.room, agent=Agent(instructions="Scripted clinic front desk."))
    await publish({"type": "session", "practice": cfg.practice.name,
                   "language": cfg.language.value, "workflow": cfg.workflow.value})
    greeting = controller.greeting()
    await flush_trace()
    await _say(greeting)
    await finished.wait()
    await asyncio.sleep(0.5)  # let the last reply finish playing
    ctx.shutdown(reason="call completed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
