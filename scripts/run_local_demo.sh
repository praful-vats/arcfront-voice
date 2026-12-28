#!/usr/bin/env bash
# Local end-to-end test: token server + agent worker + web page.
# Secrets come from your shell environment only. Nothing is written to disk.
#   export LIVEKIT_URL=wss://<project>.livekit.cloud LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=...
#   export ELEVENLABS_API_KEY=... GEMINI_API_KEY=... ARCFRONT_DEMO_PASSCODE=...
#   bash scripts/run_local_demo.sh
# Then open http://localhost:8080 in Chrome, enter the passcode, and press Start call.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -x "venv/Scripts/python.exe" ]; then
  PYTHON="$PWD/venv/Scripts/python.exe"
elif [ -x "venv/bin/python" ]; then
  PYTHON="$PWD/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PYTHON="$(command -v python)"
else
  echo "Python was not found. Activate the project's virtual environment first." >&2
  exit 1
fi

missing=0
for v in LIVEKIT_URL LIVEKIT_API_KEY LIVEKIT_API_SECRET ELEVENLABS_API_KEY GEMINI_API_KEY ARCFRONT_DEMO_PASSCODE; do
  if [ -z "${!v:-}" ]; then echo "missing: $v"; missing=1; fi
done
[ "$missing" = 1 ] && exit 1

export ARCFRONT_ALLOWED_ORIGINS="http://localhost:8080,http://127.0.0.1:8080"
export ARCFRONT_PRACTICES_DIR="${ARCFRONT_PRACTICES_DIR:-examples/practices}"

cleanup() { kill $(jobs -p) 2>/dev/null || true; }
trap cleanup EXIT

echo "token server  -> http://localhost:8000"
"$PYTHON" -m uvicorn arcfront_voice.service.app:make_app --factory --host 127.0.0.1 --port 8000 &
echo "web page      -> http://localhost:8080"
(cd web && "$PYTHON" -m http.server 8080 --bind 127.0.0.1) &
echo "agent worker  -> LiveKit Cloud (dev mode)"
"$PYTHON" -m arcfront_voice.livekit_agent.worker dev &
wait
