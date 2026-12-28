import json
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arcfront_voice.service.app import create_app  # noqa: E402
from arcfront_voice.service.security import (  # noqa: E402
    FieldCipher, pseudonymise_phone, twilio_signature_valid,
)
from arcfront_voice.service.settings import Settings  # noqa: E402

TOKEN = "test-admin-token"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCFRONT_ALLOW_UNSIGNED_TWILIO", "1")
    settings = Settings(
        database_url=f"sqlite:///{tmp_path}/t.db",
        encryption_key=Fernet.generate_key().decode(),
        phone_hash_secret="secret",
        admin_token=TOKEN,
        practices_dir=str(ROOT / "examples" / "practices"),
        twilio_auth_token=None,
    )
    with TestClient(create_app(settings)) as c:
        yield c


H = {"Authorization": f"Bearer {TOKEN}"}


def test_health_is_public(client):
    assert client.get("/health").status_code == 200


def test_api_requires_token(client):
    assert client.get("/api/calls").status_code == 401
    assert client.get("/api/calls", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_api_fails_closed_without_token(tmp_path):
    s = Settings(database_url=f"sqlite:///{tmp_path}/x.db", encryption_key=Fernet.generate_key().decode(),
                 phone_hash_secret="s", admin_token=None, practices_dir=str(ROOT / "examples" / "practices"))
    with TestClient(create_app(s)) as c:
        assert c.get("/api/calls", headers=H).status_code == 503


def test_simulate_books_and_queues_for_staff(client):
    r = client.post("/api/simulate/dental-sf-001", headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "booked"
    q = client.get("/api/queue", headers=H).json()
    assert len(q) == 1 and q[0]["kind"] == "booking_request"
    # Staff only see the minimum necessary fields for a booking request.
    assert set(q[0]["slots"]) <= {"patient_name", "reason", "preferred_date"}
    assert "dob" not in q[0]["slots"]


def test_escalation_goes_to_triage_queue(client):
    client.post("/api/simulate/dental-sf-001-emergency", headers=H)
    kinds = [i["kind"] for i in client.get("/api/queue", headers=H).json()]
    assert "escalation" in kinds


def test_transcript_is_encrypted_at_rest_and_audited(client, tmp_path):
    cid = client.post("/api/simulate/dental-sf-001", headers=H).json()["call_id"]
    detail = client.get(f"/api/calls/{cid}", headers=H).json()
    assert detail["transcript"] and detail["slots"]["patient_name"] == "Dana Whitfield"
    import sqlite3
    raw = sqlite3.connect(tmp_path / "t.db").execute("select transcript_enc from calls").fetchone()[0]
    assert "Dana Whitfield" not in raw and "Dana" not in raw
    actions = [a["action"] for a in client.get("/api/audit", headers=H).json()]
    assert "read_transcript" in actions and "simulate_call" in actions


def test_resolve_queue_item(client):
    client.post("/api/simulate/dental-sf-001", headers=H)
    qid = client.get("/api/queue", headers=H).json()[0]["id"]
    assert client.post(f"/api/queue/{qid}/resolve", headers=H).status_code == 200
    assert client.get("/api/queue", headers=H).json() == []
    assert client.post(f"/api/queue/{qid}/resolve", headers=H).status_code == 404


def test_inbound_voice_webhook_creates_call_and_holds(client):
    r = client.post("/twilio/voice", data={"To": "+15555550101", "From": "+15551234567"})
    assert r.status_code == 200 and "<Say>" in r.text
    calls = client.get("/api/calls", headers=H).json()
    assert calls[0]["direction"] == "inbound" and calls[0]["state"] == "ended"


def test_caller_phone_never_stored_raw(client, tmp_path):
    client.post("/twilio/voice", data={"To": "+15555550101", "From": "+15551234567"})
    import sqlite3
    hashes = sqlite3.connect(tmp_path / "t.db").execute("select caller_hash from calls").fetchall()
    assert hashes[0][0] and "15551234567" not in hashes[0][0]
    assert hashes[0][0] == pseudonymise_phone("+15551234567", "secret")


def test_twilio_signature_check():
    url = "https://example.com/twilio/voice"
    params = {"To": "+15555550101", "From": "+15551234567"}
    import base64, hashlib, hmac
    payload = url + "".join(k + params[k] for k in sorted(params))
    sig = base64.b64encode(hmac.new(b"tok", payload.encode(), hashlib.sha1).digest()).decode()
    assert twilio_signature_valid(url, params, sig, "tok")
    assert not twilio_signature_valid(url, params, sig, "wrong")
    assert not twilio_signature_valid(url, params, None, "tok")


def test_forged_webhook_rejected_when_token_set(tmp_path):
    s = Settings(database_url=f"sqlite:///{tmp_path}/y.db", encryption_key=Fernet.generate_key().decode(),
                 phone_hash_secret="s", admin_token=TOKEN, practices_dir=str(ROOT / "examples" / "practices"),
                 twilio_auth_token="tok")
    with TestClient(create_app(s)) as c:
        r = c.post("/twilio/voice", data={"To": "+15555550101", "From": "+1"})
        assert r.status_code == 403


def test_cipher_requires_key():
    with pytest.raises(RuntimeError):
        FieldCipher(None)
