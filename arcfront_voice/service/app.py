"""FastAPI service: the deployable product surface.

Routes
  GET  /health                       liveness (no auth, no PHI)
  GET  /                             practice console (static page, no data)
  POST /api/simulate/{practice_id}   run a synthetic call and persist it (auth)
  GET  /api/calls                    call list, no transcripts (auth)
  GET  /api/calls/{id}               decrypted transcript, audited (auth)
  GET  /api/queue                    open staff-queue items, minimum-necessary fields, audited (auth)
  POST /api/queue/{id}/resolve       mark a queue item done (auth)
  GET  /api/audit                    audit log (auth)
  POST /twilio/voice                 inbound webhook: signature-checked, returns <Connect><Stream>
  WS   /twilio/media                 Media Streams: live STT -> LiveSession -> TTS (token-checked)

Auth: /api/* needs `Authorization: Bearer <ARCFRONT_ADMIN_TOKEN>`. With no token configured,
the API refuses everything (fail closed).

The live pipeline is enabled only when its keys are configured (ElevenLabs + stream secret).
Without them, inbound calls get a holding message and are recorded as unanswered, so the
service still runs safely in a partial setup.
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

import time
from collections import defaultdict, deque

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from arcfront_voice.config.schema import PracticeConfig, load_practice
from arcfront_voice.eval.scorecard import score_conversation
from arcfront_voice.observability.tracing import Tracer
from arcfront_voice.runtime.factory import build_engine, scripted_caller_for
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession
from arcfront_voice.runtime.models import Conversation, ConversationState
from arcfront_voice.service.media_stream import VoiceDeps, run_call
from arcfront_voice.service.persistence import persist_conversation
from arcfront_voice.service.security import (
    FieldCipher, stream_token, tokens_equal, twilio_signature_valid,
)
from arcfront_voice.service.settings import Settings, load_settings
from arcfront_voice.service.store import Store

STATIC = Path(__file__).parent / "static"


class TokenRequest(BaseModel):
    passcode: str
    room: Optional[str] = None


def _build_voice_deps(settings: Settings, store: Store,
                      practices: dict[str, PracticeConfig]) -> Optional[VoiceDeps]:
    """Assemble the live pipeline from configured providers. Returns None if keys are missing."""
    if not (settings.elevenlabs_api_key and settings.elevenlabs_voice_id and settings.stream_secret):
        return None
    from arcfront_voice.providers.stt_elevenlabs import ElevenLabsRealtimeSTT
    from arcfront_voice.providers.tts_elevenlabs import ElevenLabsTTS
    from arcfront_voice.runtime.extraction import SlotExtractor
    from arcfront_voice.telephony.twilio_rest import TwilioTelephony

    extractor = None
    if settings.gemini_api_key or settings.gcp_project:
        from arcfront_voice.providers.llm_gemini import GeminiClient, adc_token_provider
        if settings.gemini_api_key:
            llm = GeminiClient(settings.gemini_model, api_key=settings.gemini_api_key)
        else:
            llm = GeminiClient(settings.gemini_model, project=settings.gcp_project,
                               location=settings.gcp_location, token_provider=adc_token_provider())
        extractor = SlotExtractor(llm)

    telephony = None
    if settings.twilio_account_sid and settings.twilio_auth_token:
        telephony = TwilioTelephony(settings.twilio_account_sid, settings.twilio_auth_token)

    key = settings.elevenlabs_api_key
    return VoiceDeps(
        stt_factory=lambda: ElevenLabsRealtimeSTT(key),
        tts=ElevenLabsTTS(key, settings.elevenlabs_voice_id),
        store=store,
        practices=practices,
        session_factory=lambda cfg: LiveSession(
            cfg,
            Guardrails(cfg.guardrails.phi_fields, redact_in_logs=cfg.guardrails.redact_in_logs),
            HandoffController(cfg.escalation),
            extractor=extractor,
        ),
        telephony=telephony,
    )


def create_app(settings: Optional[Settings] = None, voice_deps: Optional[VoiceDeps] = None) -> FastAPI:
    settings = settings or load_settings()
    injected_voice = voice_deps

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.encryption_key is None:
            raise RuntimeError("ARCFRONT_ENCRYPTION_KEY must be set")
        store = Store(settings.database_url, FieldCipher(settings.encryption_key), settings.phone_hash_secret)
        store.create_all()
        practices: dict[str, PracticeConfig] = {}
        for path in sorted(Path(settings.practices_dir).glob("*.yaml")):
            cfg = load_practice(str(path))
            practices[cfg.practice.id] = cfg
            store.upsert_practice(cfg.practice.id, cfg.practice.name, cfg.practice.phone_number,
                                  cfg.language.value)
        app.state.store = store
        app.state.practices = practices
        app.state.voice = injected_voice or _build_voice_deps(settings, store, practices)
        yield

    app = FastAPI(title="arcfront-voice", version="0.4.0", lifespan=lifespan)

    origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["POST", "GET"],
                           allow_headers=["Content-Type", "Authorization"])
    session_log: dict[str, deque] = defaultdict(deque)   # client IP -> recent session timestamps

    @app.post("/api/livekit/token")
    def livekit_token(body: TokenRequest, request: Request) -> dict:
        """Issue a short-lived room token for the browser demo. Requires the demo passcode."""
        if not (settings.demo_passcode and settings.livekit_url and settings.livekit_api_key
                and settings.livekit_api_secret):
            raise HTTPException(503, "demo disabled: passcode or LiveKit settings missing")
        if not tokens_equal(body.passcode, settings.demo_passcode):
            raise HTTPException(401, "wrong passcode")
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        recent = session_log[ip]
        while recent and now - recent[0] > 3600:
            recent.popleft()
        if len(recent) >= settings.demo_sessions_per_hour:
            raise HTTPException(429, "rate limit")
        recent.append(now)
        from arcfront_voice.livekit_agent.tokens import make_token, new_room_and_identity
        room, identity = new_room_and_identity()
        room = body.room if body.room and body.room.startswith("demo-") else room
        token = make_token(settings.livekit_api_key, settings.livekit_api_secret, room, identity)
        return {"url": settings.livekit_url, "token": token, "room": room}

    def store_of(request: Request) -> Store:
        return request.app.state.store

    def require_admin(authorization: Optional[str] = Header(default=None)) -> str:
        if not settings.admin_token:
            raise HTTPException(503, "API disabled: ARCFRONT_ADMIN_TOKEN not configured")
        token = authorization.removeprefix("Bearer ").strip() if authorization else None
        if not tokens_equal(token, settings.admin_token):
            raise HTTPException(401, "invalid or missing bearer token")
        return "admin"

    @app.get("/health")
    def health(request: Request) -> dict:
        return {"status": "ok", "version": app.version,
                "live_voice": request.app.state.voice is not None}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.post("/api/simulate/{practice_id}")
    async def simulate(practice_id: str, request: Request, actor: str = Depends(require_admin)) -> dict:
        store = store_of(request)
        cfg = request.app.state.practices.get(practice_id)
        if cfg is None:
            raise HTTPException(404, "unknown practice")
        tracer = Tracer()
        conv = await build_engine(cfg, tracer=tracer).run(cfg, scripted_caller_for(cfg))
        expect_handoff = bool((cfg.scenario or {}).get("expect_handoff", False))
        card = score_conversation(conv, cfg, tracer, expect_handoff=expect_handoff)
        call_id = store.create_call(practice_id, direction="simulated")
        persist_conversation(store, call_id, conv, card.to_dict())
        with store.session() as s:
            store.audit(s, actor, "simulate_call", call_id)
            s.commit()
        return {"call_id": call_id, "state": conv.state.value, "scorecard": card.to_dict(),
                "latency": tracer.summary()}

    @app.get("/api/calls")
    def calls(request: Request, practice_id: Optional[str] = None, actor: str = Depends(require_admin)):
        return store_of(request).list_calls(practice_id)

    @app.get("/api/calls/{call_id}")
    def call_detail(call_id: str, request: Request, actor: str = Depends(require_admin)):
        data = store_of(request).get_call(call_id, actor)
        if data is None:
            raise HTTPException(404, "not found")
        return data

    @app.get("/api/queue")
    def queue(request: Request, practice_id: Optional[str] = None, actor: str = Depends(require_admin)):
        return store_of(request).open_queue(actor, practice_id)

    @app.post("/api/queue/{queue_id}/resolve")
    def resolve(queue_id: int, request: Request, actor: str = Depends(require_admin)):
        if not store_of(request).resolve(queue_id, actor):
            raise HTTPException(404, "not found or already resolved")
        return {"ok": True}

    @app.get("/api/audit")
    def audit(request: Request, actor: str = Depends(require_admin)):
        return store_of(request).audit_log()

    def _public_url(request: Request) -> str:
        base = (settings.public_base_url or str(request.base_url)).rstrip("/")
        return base

    @app.post("/twilio/voice")
    async def twilio_voice(request: Request) -> Response:
        form = {k: str(v) for k, v in (await request.form()).items()}
        if settings.twilio_auth_token:
            url = _public_url(request) + request.url.path if settings.public_base_url else str(request.url)
            if not twilio_signature_valid(url, form, request.headers.get("X-Twilio-Signature"),
                                          settings.twilio_auth_token):
                raise HTTPException(403, "invalid Twilio signature")
        elif os.environ.get("ARCFRONT_ALLOW_UNSIGNED_TWILIO") != "1":
            raise HTTPException(503, "TWILIO_AUTH_TOKEN not set; refusing unsigned webhook")

        store = store_of(request)
        practice = store.practice_by_phone(form.get("To", ""))
        if practice is None:
            return _xml(_say("Sorry, this number is not configured."))
        call_id = store.create_call(practice.id, direction="inbound", caller_phone=form.get("From"))

        voice = request.app.state.voice
        if voice is None or not settings.stream_secret:
            # Live pipeline not configured: be honest with the caller and record the call.
            conv = Conversation(practice_id=practice.id)
            conv.state = ConversationState.ENDED
            conv.notes.append("realtime_pipeline_not_configured")
            persist_conversation(store, call_id, conv)
            return _xml(_say("Thanks for calling. Our assistant is not available on this line yet. "
                             "Please try again later."))

        ws_base = _public_url(request).replace("https://", "wss://").replace("http://", "ws://")
        token = stream_token(call_id, settings.stream_secret)
        return _xml(
            f'<Connect><Stream url="{escape(ws_base)}/twilio/media">'
            f'<Parameter name="call_id" value="{escape(call_id)}"/>'
            f'<Parameter name="stream_token" value="{escape(token)}"/>'
            "</Stream></Connect>"
        )

    @app.websocket("/twilio/media")
    async def twilio_media(ws: WebSocket) -> None:
        await ws.accept()
        voice: Optional[VoiceDeps] = ws.app.state.voice
        try:
            first = json.loads(await ws.receive_text())            # "connected"
            start = json.loads(await ws.receive_text())            # "start"
        except Exception:
            await ws.close(code=1002)
            return
        if first.get("event") != "connected" or start.get("event") != "start" or voice is None:
            await ws.close(code=1002)
            return
        meta = start.get("start", {})
        params = meta.get("customParameters", {})
        call_id = params.get("call_id", "")
        expected = stream_token(call_id, settings.stream_secret) if (call_id and settings.stream_secret) else None
        if not tokens_equal(params.get("stream_token"), expected):
            await ws.close(code=1008)
            return
        store = voice.store
        practice_id = store.call_practice_id(call_id)
        practice = voice.practices.get(practice_id) if practice_id else None
        if practice is None:
            await ws.close(code=1008)
            return
        await run_call(ws, voice, call_id=call_id, practice=practice,
                       stream_sid=start.get("streamSid", meta.get("streamSid", "")),
                       call_sid=meta.get("callSid"))

    return app


def _xml(inner: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{inner}</Response>',
                    media_type="text/xml")


def _say(text: str) -> str:
    return f"<Say>{escape(text)}</Say>"


def make_app() -> FastAPI:
    """Entry point for `uvicorn arcfront_voice.service.app:make_app --factory`."""
    from arcfront_voice.observability.debug_log import install
    install()
    return create_app()
