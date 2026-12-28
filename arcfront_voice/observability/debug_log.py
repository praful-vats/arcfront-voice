"""Debug log file that is safe to share.

Installs one file handler on the root logger (default `logs/arcfront-debug.log`, override with
ARCFRONT_LOG_FILE). Every line passes through a redactor first, so the file never holds:
  * the value of any environment variable whose name suggests a secret (KEY, SECRET, TOKEN, ...)
  * anything matching well-known key formats (ElevenLabs, Google, JWT)
  * phone numbers, dates of birth, SSNs, emails, insurance IDs (the same patterns as the guardrails)

Safe to call more than once and from child processes: installation is idempotent per process.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from arcfront_voice.runtime.guardrails import Guardrails

DEFAULT_PATH = "logs/arcfront-debug.log"
_SECRET_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|PASSCODE|ENCRYPTION|SALT", re.IGNORECASE)
_KEY_FORMATS = [
    re.compile(r"sk_[A-Za-z0-9]{16,}"),                         # ElevenLabs
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),                     # Google API keys
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT
    re.compile(r"(?i)(authorization|x-goog-api-key|xi-api-key)[\"']?\s*[:=]\s*[^\s,'\"]+"),
]
_installed = False


def secret_values(environ=None) -> list[str]:
    env = os.environ if environ is None else environ
    return sorted({v for k, v in env.items() if _SECRET_NAME.search(k) and len(v) >= 6}, key=len, reverse=True)


def redact(text: str, secrets: list[str] | None = None) -> str:
    out = text
    for value in (secret_values() if secrets is None else secrets):
        out = out.replace(value, "[SECRET]")
    for pat in _KEY_FORMATS:
        out = pat.sub("[SECRET]", out)
    out, _ = Guardrails(["all"]).redact(out)
    return out


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def install(path: str | None = None) -> str:
    """Attach the redacted file handler to the root logger. Returns the log path."""
    global _installed
    target = path or os.environ.get("ARCFRONT_LOG_FILE") or DEFAULT_PATH
    if _installed:
        return target
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(target, encoding="utf-8")
    handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    _installed = True
    logging.getLogger("arcfront.debug").info("debug log started at %s", target)
    return target
