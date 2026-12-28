"""Build one plain-text report you can paste or attach: logs/arcfront-debug-report.txt

    python scripts/collect_debug.py

It contains: versions, which config and secret variables are set (names only, never values), the
token server's /health answer, the last lines of the debug log, and the newest decision traces.
Every part is passed through the same redactor as the log, so secrets and personal data are removed.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import platform
import sys
import urllib.request
from importlib import metadata

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arcfront_voice.observability.debug_log import _SECRET_NAME, redact, secret_values  # noqa: E402

LOG = pathlib.Path(os.environ.get("ARCFRONT_LOG_FILE", ROOT / "logs" / "arcfront-debug.log"))
REPORT = ROOT / "logs" / "arcfront-debug-report.txt"
TRACE_DIR = pathlib.Path(os.environ.get("ARCFRONT_TRACE_DIR", ROOT / "logs" / "traces"))
SHOW_VALUES = ["ARCFRONT_PRACTICES_DIR", "ELEVENLABS_VOICE_ID", "GEMINI_MODEL", "LIVEKIT_URL",
               "ARCFRONT_ALLOWED_ORIGINS", "ARCFRONT_TRACE_DIR", "ARCFRONT_LOG_FILE"]
PACKAGES = ["livekit-agents", "livekit", "livekit-plugins-elevenlabs", "livekit-plugins-silero",
            "fastapi", "uvicorn", "httpx", "pydantic", "pytest"]


def _versions() -> list[str]:
    out = []
    for name in PACKAGES:
        try:
            out.append(f"  {name} {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            out.append(f"  {name} NOT INSTALLED")
    return out


def _env_lines() -> list[str]:
    out = []
    for name in sorted(os.environ):
        if _SECRET_NAME.search(name):
            out.append(f"  {name} = set (hidden)")
    for name in SHOW_VALUES:
        out.append(f"  {name} = {os.environ[name]}" if name in os.environ else f"  {name} = not set")
    return out


def _health() -> str:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2) as r:
            return r.read().decode()
    except Exception as exc:  # the token server may simply not be running
        return f"unreachable ({type(exc).__name__})"


def _tail(path: pathlib.Path, lines: int) -> str:
    if not path.exists():
        return f"(no log file at {path})"
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def _traces(count: int = 2, lines: int = 60) -> str:
    files = sorted(TRACE_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-count:] if TRACE_DIR.exists() else []
    if not files:
        return f"(no decision traces in {TRACE_DIR}; set ARCFRONT_TRACE_DIR and run a call)"
    return "\n\n".join(f"--- {f.name}\n" + "\n".join(f.read_text().splitlines()[:lines]) for f in files)


def build() -> str:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    parts = [
        "ARCFRONT VOICE · DEBUG REPORT (redacted)",
        f"generated: {now}",
        f"python: {sys.version.split()[0]} on {platform.system()} {platform.release()}",
        "",
        "== packages", *_versions(),
        "",
        "== configuration (names and set/not set only; secrets hidden)", *_env_lines(),
        "",
        "== token server /health", _health(),
        "",
        "== debug log, last 400 lines", _tail(LOG, 400),
        "",
        "== newest decision traces (no caller text, no field values)", _traces(),
        "",
    ]
    text = "\n".join(parts)
    return redact(text, secrets=secret_values())


if __name__ == "__main__":
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(build(), encoding="utf-8")
    print(f"wrote {REPORT.relative_to(ROOT)} ({REPORT.stat().st_size // 1024} KB). Attach that file.")
