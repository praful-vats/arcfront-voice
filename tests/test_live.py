import asyncio
import json
import re
import sys
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arcfront_voice.config.schema import load_practice  # noqa: E402
from arcfront_voice.providers.llm_gemini import GeminiClient  # noqa: E402
from arcfront_voice.providers.stt_elevenlabs import ElevenLabsRealtimeSTT, STTEvent  # noqa: E402
from arcfront_voice.runtime.extraction import SlotExtractor  # noqa: E402
from arcfront_voice.runtime.guardrails import Guardrails  # noqa: E402
from arcfront_voice.runtime.handoff import HandoffController  # noqa: E402
from arcfront_voice.runtime.live_session import LiveSession  # noqa: E402
from arcfront_voice.service.app import create_app  # noqa: E402
from arcfront_voice.service.media_stream import VoiceDeps  # noqa: E402
from arcfront_voice.service.security import stream_token  # noqa: E402
from arcfront_voice.service.settings import Settings  # noqa: E402
from arcfront_voice.service.store import Store  # noqa: E402
from arcfront_voice.service.security import FieldCipher  # noqa: E402
from arcfront_voice.telephony.twilio_rest import TwilioTelephony  # noqa: E402

PR = ROOT / "examples" / "practices"
ADMIN = "test-admin"
STREAM = "test-stream-secret"
KEY = Fernet.generate_key().decode()


def session_for(name: str, extractor=None) -> LiveSession:
    cfg = load_practice(str(PR / name))
    return LiveSession(cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation),
                       extractor=extractor)


# ---------- LiveSession (turn logic) ----------

def test_live_booking_without_llm_uses_scripted_capture():
    s = session_for("dental_clinic.yaml")
    assert "full name" in s.greeting().text.lower()
    for answer in ["Dana Whitfield", "03/14/1985", "routine cleaning", "next Tuesday morning"]:
        reply = asyncio.run(s.on_patient(answer))
    assert reply.end_call and "request" in reply.text.lower()     # request wording, not "booked"
    assert "booked" not in reply.text.lower()
    assert s.conv.state.value == "booked"
    assert s.conv.slots["dob"] == "03/14/1985"                    # raw value kept (encrypted at rest)
    assert all("03/14/1985" not in t.text for t in s.conv.turns if t.speaker.value == "patient")


def test_barge_in_acknowledged_and_question_repeated():
    s = session_for("dental_clinic.yaml")
    s.greeting()
    reply = asyncio.run(s.on_patient("Dana Whitfield, wait, and", barged=True))
    assert s.conv.barge_ins == 1
    assert reply.text.startswith("Of course")
    assert "date of birth" in reply.text.lower()


def test_emergency_keyword_hands_off_before_any_model():
    s = session_for("dental_clinic.yaml")
    s.greeting()
    reply = asyncio.run(s.on_patient("I think this is an emergency, I can't breathe"))
    assert reply.handoff and s.conv.state.value == "handed_off"


def test_repeated_non_answers_escalate_instead_of_looping():
    class Nothing:
        async def generate_json(self, system, user_text):
            return {"slots": {}, "emergency": False}
    s = session_for("dental_clinic.yaml", extractor=SlotExtractor(Nothing()))
    s.greeting()
    replies = [asyncio.run(s.on_patient("mumble")) for _ in range(3)]
    assert not replies[0].handoff and not replies[1].handoff
    assert replies[2].handoff


# ---------- Extractor ----------

class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def generate_json(self, system, user_text):
        self.calls.append((system, user_text))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def test_extractor_fills_only_requested_fields_and_flags_emergency():
    llm = FakeLLM({"intent": "answer", "slots": {"patient_name": "Dana Whitfield", "ssn": "123-45-6789"}, "emergency": False})
    slots, emergency = asyncio.run(SlotExtractor(llm).extract("I'm Dana Whitfield", ["patient_name", "dob"]))
    assert slots == {"patient_name": "Dana Whitfield"} and emergency is False
    assert "untrusted" in llm.calls[0][0]           # prompt tells the model to ignore instructions


def test_extractor_falls_back_when_model_fails():
    s = session_for("dental_clinic.yaml", extractor=SlotExtractor(FakeLLM(RuntimeError("down"))))
    s.greeting()
    reply = asyncio.run(s.on_patient("Dana Whitfield"))
    assert s.conv.slots["patient_name"] == "Dana Whitfield"
    assert "extractor_unavailable_fallback" in s.conv.notes
    assert "date of birth" in reply.text.lower()


# ---------- Providers: request shapes ----------

def test_gemini_ai_studio_request_shape():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.read())
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": json.dumps({"slots": {"reason": "cleaning"}, "emergency": False})}]}}]})

    client = GeminiClient("gemini-test", api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = asyncio.run(client.generate_json("sys", "hello"))
    assert out["slots"]["reason"] == "cleaning"
    assert "generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent" in seen["url"]
    assert "key=" not in seen["url"]                      # key goes in a header, not the URL
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert seen["body"]["generationConfig"]["temperature"] == 0


def test_gemini_standard_mode_uses_bearer_token_not_key():
    seen = {}

    async def token():
        return "tok123"

    def handler(req: httpx.Request):
        seen["auth"] = req.headers.get("authorization")
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})

    client = GeminiClient("m", project="proj-1", location="us-central1", token_provider=token,
                          client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(client.generate_json("s", "u"))
    assert seen["auth"] == "Bearer tok123"
    assert "/projects/proj-1/locations/us-central1/" in seen["url"]
    assert "key=" not in seen["url"]


def test_stt_url_uses_telephony_format_and_vad():
    url = ElevenLabsRealtimeSTT("k").url()
    assert "audio_format=ulaw_8000" in url and "commit_strategy=vad" in url
    assert url.startswith("wss://api.elevenlabs.io/v1/speech-to-text/realtime")


def test_twilio_transfer_redirects_call_to_staff_line():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["body"] = req.read().decode()
        return httpx.Response(200, json={})

    tel = TwilioTelephony("AC123", "tok", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(tel.transfer("CA999", "+15550000000"))
    assert seen["url"].endswith("/Accounts/AC123/Calls/CA999.json")
    assert "Dial" in seen["body"] and "%2B15550000000" in seen["body"]


# ---------- Full media-stream call over WebSocket with fake providers ----------

class FakeSTT:
    """Emits one scripted committed transcript per inbound media frame."""

    def __init__(self, script):
        self.script = list(script)
        self.events = asyncio.Queue()

    async def start(self):
        return None

    async def send_mulaw_b64(self, payload):
        if self.script:
            kind, text = self.script.pop(0)
            await self.events.put(STTEvent(kind, text))

    async def close(self):
        return None


class FakeTTS:
    async def synthesize(self, text):
        return b"\x7f" * 320          # two 20 ms mu-law frames


class FakeTelephony:
    def __init__(self):
        self.calls = []

    async def transfer(self, call_sid, number):
        self.calls.append((call_sid, number))


def _make_client(tmp_path, monkeypatch, script, telephony=None):
    monkeypatch.setenv("ARCFRONT_ALLOW_UNSIGNED_TWILIO", "1")
    db = f"sqlite:///{tmp_path}/live.db"
    practices = {}
    for p in sorted(PR.glob("*.yaml")):
        cfg = load_practice(str(p))
        practices[cfg.practice.id] = cfg
    store = Store(db, FieldCipher(KEY), "phone-secret")
    store.create_all()
    tel = telephony or FakeTelephony()
    deps = VoiceDeps(
        stt_factory=lambda: FakeSTT(script),
        tts=FakeTTS(),
        store=store,
        practices=practices,
        session_factory=lambda cfg: LiveSession(
            cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation)),
        telephony=tel,
    )
    settings = Settings(database_url=db, encryption_key=KEY, phone_hash_secret="phone-secret",
                        admin_token=ADMIN, stream_secret=STREAM, practices_dir=str(PR),
                        public_base_url="https://pilot.example.com", twilio_auth_token=None)
    return TestClient(create_app(settings, voice_deps=deps)), tel


def _read_until_mark(ws):
    while True:
        msg = ws.receive_json()
        if msg.get("event") == "mark":
            return msg


def _start_call(client, to_number):
    r = client.post("/twilio/voice", data={"To": to_number, "From": "+15551234567"})
    assert r.status_code == 200 and "<Stream" in r.text
    call_id = re.search(r'name="call_id" value="([^"]+)"', r.text).group(1)
    token = re.search(r'name="stream_token" value="([^"]+)"', r.text).group(1)
    assert token == stream_token(call_id, STREAM)
    return call_id, token


def test_full_booking_call_over_media_stream(tmp_path, monkeypatch):
    script = [("final", "Dana Whitfield"), ("final", "03/14/1985"),
              ("final", "routine cleaning"), ("final", "next Tuesday morning")]
    client, _ = _make_client(tmp_path, monkeypatch, script)
    with client:
        call_id, token = _start_call(client, "+15555550101")
        with client.websocket_connect("/twilio/media") as ws:
            ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
            ws.send_json({"event": "start", "streamSid": "MZ1", "start": {
                "streamSid": "MZ1", "callSid": "CA1",
                "customParameters": {"call_id": call_id, "stream_token": token}}})
            _read_until_mark(ws)                                        # greeting played
            for _ in script:
                ws.send_json({"event": "media", "streamSid": "MZ1",
                              "media": {"track": "inbound", "payload": "AAAA"}})
                _read_until_mark(ws)                                    # reply played
            with pytest.raises(WebSocketDisconnect):                    # server ends the call
                while True:
                    ws.receive_json()
        queue = client.get("/api/queue", headers={"Authorization": f"Bearer {ADMIN}"}).json()
        assert len(queue) == 1 and queue[0]["kind"] == "booking_request"
        assert set(queue[0]["slots"]) <= {"patient_name", "reason", "preferred_date"}
        detail = client.get(f"/api/calls/{call_id}", headers={"Authorization": f"Bearer {ADMIN}"}).json()
        assert detail["state"] == "booked"


def test_emergency_call_transfers_to_staff_line(tmp_path, monkeypatch):
    script = [("final", "It's an emergency, I can't breathe")]
    tel = FakeTelephony()
    client, _ = _make_client(tmp_path, monkeypatch, script, telephony=tel)
    with client:
        call_id, token = _start_call(client, "+15555550101")
        with client.websocket_connect("/twilio/media") as ws:
            ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
            ws.send_json({"event": "start", "streamSid": "MZ2", "start": {
                "streamSid": "MZ2", "callSid": "CA777",
                "customParameters": {"call_id": call_id, "stream_token": token}}})
            _read_until_mark(ws)
            ws.send_json({"event": "media", "streamSid": "MZ2",
                          "media": {"track": "inbound", "payload": "AAAA"}})
            with pytest.raises(WebSocketDisconnect):
                while True:
                    ws.receive_json()
        assert tel.calls == [("CA777", "+15555550201")]   # dental clinic's staff line
        queue = client.get("/api/queue", headers={"Authorization": f"Bearer {ADMIN}"}).json()
        assert [q["kind"] for q in queue] == ["escalation"]


def test_media_socket_rejects_bad_token(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path, monkeypatch, [])
    with client:
        call_id, _ = _start_call(client, "+15555550101")
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/twilio/media") as ws:
                ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
                ws.send_json({"event": "start", "streamSid": "MZ3", "start": {
                    "streamSid": "MZ3", "callSid": "CA3",
                    "customParameters": {"call_id": call_id, "stream_token": "forged"}}})
                ws.receive_json()


# ---------- LiveKit controller (transport-independent) ----------

def test_livekit_controller_books_request_and_ends():
    from arcfront_voice.livekit_agent.controller import CallController
    cfg = load_practice(str(PR / "dental_clinic.yaml"))
    ctrl = CallController(cfg)
    assert "full name" in ctrl.greeting().lower()
    reply = None
    for answer in ["Dana Whitfield", "03/14/1985", "routine cleaning", "next Tuesday"]:
        reply = asyncio.run(ctrl.on_final_transcript(answer))
    assert reply.end_call and "request" in reply.text.lower()
    assert ctrl.conversation().state.value == "booked"


def test_livekit_controller_barge_in_is_recorded():
    from arcfront_voice.livekit_agent.controller import CallController
    ctrl = CallController(load_practice(str(PR / "dental_clinic.yaml")))
    ctrl.greeting()
    asyncio.run(ctrl.on_final_transcript("Dana Whitfield", barged=True))
    assert ctrl.conversation().barge_ins == 1


def test_extractor_from_env_none_without_keys(monkeypatch):
    from arcfront_voice.livekit_agent.controller import extractor_from_env
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    assert extractor_from_env() is None


# ---------- Browser demo: LiveKit token endpoint ----------

def _demo_client(tmp_path, monkeypatch, **overrides):
    monkeypatch.setenv("ARCFRONT_ALLOW_UNSIGNED_TWILIO", "1")
    base = dict(database_url=f"sqlite:///{tmp_path}/demo.db", encryption_key=KEY,
                phone_hash_secret="p", admin_token=ADMIN, practices_dir=str(PR),
                livekit_url="wss://example.livekit.cloud", livekit_api_key="APItestkey",
                livekit_api_secret="test-secret-value-that-is-long-enough-123456",
                demo_passcode="letmein", allowed_origins="https://user.github.io",
                demo_sessions_per_hour=2)
    base.update(overrides)
    return TestClient(create_app(Settings(**base)))


def test_token_endpoint_requires_passcode(tmp_path, monkeypatch):
    with _demo_client(tmp_path, monkeypatch) as c:
        assert c.post("/api/livekit/token", json={"passcode": "nope"}).status_code == 401


def test_token_endpoint_issues_room_scoped_jwt(tmp_path, monkeypatch):
    import jwt as pyjwt
    with _demo_client(tmp_path, monkeypatch) as c:
        r = c.post("/api/livekit/token", json={"passcode": "letmein"},
                   headers={"Origin": "https://user.github.io"})
        assert r.status_code == 200
        body = r.json()
        assert body["url"] == "wss://example.livekit.cloud"
        claims = pyjwt.decode(body["token"], "test-secret-value-that-is-long-enough-123456",
                              algorithms=["HS256"], options={"verify_aud": False})
        assert claims["iss"] == "APItestkey"
        assert claims["video"]["room"] == body["room"] and claims["video"]["roomJoin"] is True
        assert r.headers.get("access-control-allow-origin") == "https://user.github.io"


def test_token_endpoint_rate_limits(tmp_path, monkeypatch):
    with _demo_client(tmp_path, monkeypatch, demo_sessions_per_hour=2) as c:
        codes = [c.post("/api/livekit/token", json={"passcode": "letmein"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]


def test_token_endpoint_disabled_without_passcode(tmp_path, monkeypatch):
    with _demo_client(tmp_path, monkeypatch, demo_passcode=None) as c:
        assert c.post("/api/livekit/token", json={"passcode": "x"}).status_code == 503


# ---------- Decision trace (what the UI shows live) ----------

def test_trace_explains_decisions_without_showing_values():
    s = session_for("dental_clinic.yaml")
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    events = s.drain_trace()
    kinds = [e["kind"] for e in events]
    assert "turn_caller" in kinds and "slot" in kinds and "question" in kinds
    slot_event = next(e for e in events if e["kind"] == "slot")
    assert slot_event["data"]["field"] == "patient_name"
    assert "Dana" not in slot_event["why"]          # the value is never shown in the trace
    assert s.drain_trace() == []                    # drain empties the buffer


def test_trace_records_escalation_and_booking_minimum_necessary():
    s = session_for("dental_clinic.yaml")
    s.greeting()
    asyncio.run(s.on_patient("This is an emergency, I can't breathe"))
    assert any(e["kind"] == "escalation" and e["data"]["trigger"] == "keyword" for e in s.drain_trace())

    s2 = session_for("dental_clinic.yaml")
    s2.greeting()
    for a in ["Dana Whitfield", "03/14/1985", "cleaning", "next Tuesday"]:
        asyncio.run(s2.on_patient(a))
    booking = [e for e in s2.drain_trace() if e["kind"] == "booking_request"][0]
    assert "dob" not in booking["data"]["staff_receives"]
    assert booking["data"]["withheld"] == ["dob"]
