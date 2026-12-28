"""All runtime configuration comes from environment variables (12-factor). No secrets in code."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value if value not in ("", None) else default


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: _env("ARCFRONT_DATABASE_URL", "sqlite:///./arcfront.db"))
    # Fernet key for encrypting transcripts and slot values at rest.
    encryption_key: str | None = field(default_factory=lambda: _env("ARCFRONT_ENCRYPTION_KEY"))
    # HMAC secret used to pseudonymise caller phone numbers.
    phone_hash_secret: str | None = field(default_factory=lambda: _env("ARCFRONT_PHONE_HASH_SECRET"))
    # Bearer token required for every /api/* route. Unset = API disabled (fail closed).
    admin_token: str | None = field(default_factory=lambda: _env("ARCFRONT_ADMIN_TOKEN"))
    # Secret for per-call media-stream tokens (required once the live pipeline is enabled).
    stream_secret: str | None = field(default_factory=lambda: _env("ARCFRONT_STREAM_SECRET"))
    practices_dir: str = field(default_factory=lambda: _env("ARCFRONT_PRACTICES_DIR", "examples/practices"))
    public_base_url: str | None = field(default_factory=lambda: _env("ARCFRONT_PUBLIC_BASE_URL"))
    # Telephony: Twilio
    twilio_account_sid: str | None = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID"))
    twilio_auth_token: str | None = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN"))
    # Speech: ElevenLabs (speech-to-text and text-to-speech)
    elevenlabs_api_key: str | None = field(default_factory=lambda: _env("ELEVENLABS_API_KEY"))
    elevenlabs_voice_id: str | None = field(default_factory=lambda: _env("ELEVENLABS_VOICE_ID"))
    # LLM: Gemini. Express mode uses GEMINI_API_KEY; standard mode (PHI) uses project + ADC.
    gemini_api_key: str | None = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    gcp_project: str | None = field(default_factory=lambda: _env("GOOGLE_CLOUD_PROJECT"))
    gcp_location: str = field(default_factory=lambda: _env("GOOGLE_CLOUD_LOCATION", "us-central1"))
    # LiveKit (browser demo): the API secret stays on the server; browsers get short-lived tokens.
    livekit_url: str | None = field(default_factory=lambda: _env("LIVEKIT_URL"))
    livekit_api_key: str | None = field(default_factory=lambda: _env("LIVEKIT_API_KEY"))
    livekit_api_secret: str | None = field(default_factory=lambda: _env("LIVEKIT_API_SECRET"))
    # Demo gate: anyone with the passcode can start a session. Unset = endpoint disabled.
    demo_passcode: str | None = field(default_factory=lambda: _env("ARCFRONT_DEMO_PASSCODE"))
    # Comma-separated origins allowed to call the token endpoint, e.g. https://you.github.io
    allowed_origins: str = field(default_factory=lambda: _env("ARCFRONT_ALLOWED_ORIGINS", ""))
    demo_sessions_per_hour: int = field(default_factory=lambda: int(_env("ARCFRONT_DEMO_SESSIONS_PER_HOUR", "20")))


def load_settings() -> Settings:
    return Settings()
