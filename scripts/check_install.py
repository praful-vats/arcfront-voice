"""Check that this folder has every file and fix the demo needs. Run from the project root:

    python scripts/check_install.py

Prints OK or the exact file to replace. Nothing is changed. Read-only.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# (file, text that must be present, why it matters)
REQUIRED = [
    ("arcfront_voice/runtime/decision_export.py", None, "decision trace export (JSONL)"),
    ("arcfront_voice/runtime/slot_rules.py", "def answer_for_slot", "slot cleaning and validation"),
    ("arcfront_voice/runtime/live_session.py", "def _respond", "turn reading and replies"),
    ("arcfront_voice/runtime/extraction.py", "PROMPT_VERSION = \"intent-v3\"", "model prompt with memory"),
    ("arcfront_voice/providers/llm_gemini.py", "gemini-3.5-flash-lite", "current Gemini model (2.5 is retired)"),
    ("arcfront_voice/livekit_agent/worker.py", "barge_pending", "barge-in detection"),
    ("arcfront_voice/observability/debug_log.py", None, "debug log"),
    ("tests/test_turn_reading.py", None, "regression tests for the call failures"),
    ("web/app.js", "model_attempted", "model-call counter on the page"),
]


def main() -> int:
    problems = []
    for rel, marker, why in REQUIRED:
        path = ROOT / rel
        if not path.exists():
            problems.append(f"MISSING  {rel}  ({why})")
        elif marker and marker not in path.read_text(encoding="utf-8", errors="replace"):
            problems.append(f"OUTDATED {rel}  ({why}; replace with the version in the update)")
    model = os.environ.get("GEMINI_MODEL")
    if model is None:
        m = re.search(r'DEFAULT_MODEL = "([^"]+)"', (ROOT / "arcfront_voice/providers/llm_gemini.py").read_text()
                      if (ROOT / "arcfront_voice/providers/llm_gemini.py").exists() else "")
        model = m.group(1) if m else "unknown"
        source = "default in llm_gemini.py"
    else:
        source = "GEMINI_MODEL environment variable"
    if model.startswith("gemini-2.5"):
        problems.append(f"MODEL    {model} is retired for new projects (404). Set GEMINI_MODEL=gemini-3.5-flash-lite")
    print(f"Gemini model in use: {model} ({source})")
    if problems:
        print("\n".join(problems))
        print(f"\n{len(problems)} problem(s). Fix these, then run this check again.")
        return 1
    print("OK: every required file is present and current.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
