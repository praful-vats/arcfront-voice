"""Security primitives: field encryption, phone pseudonymisation, Twilio signatures, token checks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any, Mapping

from cryptography.fernet import Fernet, InvalidToken


class FieldCipher:
    """Encrypts PHI-bearing fields (transcripts, slot values) at rest with Fernet (AES-128-CBC + HMAC)."""

    def __init__(self, key: str | None) -> None:
        if not key:
            raise RuntimeError("ARCFRONT_ENCRYPTION_KEY is required (generate with Fernet.generate_key())")
        self._f = Fernet(key.encode() if isinstance(key, str) else key)

    def encrypt_json(self, obj: Any) -> str:
        return self._f.encrypt(json.dumps(obj).encode()).decode()

    def decrypt_json(self, token: str) -> Any:
        try:
            return json.loads(self._f.decrypt(token.encode()).decode())
        except InvalidToken as e:
            raise ValueError("ciphertext could not be decrypted with the configured key") from e


def pseudonymise_phone(phone: str, secret: str | None) -> str:
    """Store a keyed hash, never the raw caller number. Same caller -> same hash for callback matching."""
    if not secret:
        raise RuntimeError("ARCFRONT_PHONE_HASH_SECRET is required")
    return hmac.new(secret.encode(), phone.strip().encode(), hashlib.sha256).hexdigest()


def twilio_signature_valid(url: str, params: Mapping[str, str], signature: str | None, auth_token: str) -> bool:
    """Validate X-Twilio-Signature (HMAC-SHA1 over URL + sorted POST params)."""
    if not signature:
        return False
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature)


def tokens_equal(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode(), b.encode())


def stream_token(call_id: str, secret: str | None) -> str:
    """Per-call token embedded in the <Stream> TwiML. Stops anyone who guesses a call id from
    opening a media socket. Twilio does not sign WebSocket connections, so this is the check."""
    if not secret:
        raise RuntimeError("ARCFRONT_STREAM_SECRET is required for media streams")
    return hmac.new(secret.encode(), f"stream:{call_id}".encode(), hashlib.sha256).hexdigest()
