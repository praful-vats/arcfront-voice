"""Run one synthetic call per practice config, fully offline (no API keys, no audio).

    python examples/run_simulation.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arcfront_voice.config.schema import load_practice  # noqa: E402
from arcfront_voice.eval.regression import run_one  # noqa: E402


def main() -> None:
    practices = sorted((ROOT / "examples" / "practices").glob("*.yaml"))
    for path in practices:
        cfg = load_practice(str(path))
        card, tracer = asyncio.run(run_one(cfg))
        print(f"\n=== {cfg.practice.name} [{cfg.language.value}] ({path.name}) ===")
        print(f"passed={card.passed} state={card.state} turns={card.turns} "
              f"barge_ins={card.barge_ins} phi_leaks={card.phi_leaks}")
        if card.failures:
            print("failures:", "; ".join(card.failures))
        print("latency:", json.dumps(tracer.summary(), indent=None))


if __name__ == "__main__":
    main()
