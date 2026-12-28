"""Run all practice scenarios and diff against the committed baseline.

    python examples/run_regression.py              # compare against baseline, exit 1 on regression
    python examples/run_regression.py --update     # rewrite the baseline
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arcfront_voice.eval.regression import (  # noqa: E402
    compare_to_baseline, run_suite_sync, summarize, write_report,
)

BASELINE = ROOT / "examples" / "baseline.json"
REPORT = ROOT / "examples" / "out" / "regression_report.json"


def main() -> int:
    paths = sorted(str(p) for p in (ROOT / "examples" / "practices").glob("*.yaml"))
    results = run_suite_sync(paths)
    write_report(results, str(REPORT))
    print(json.dumps(summarize(results), indent=2))
    if "--update" in sys.argv or not BASELINE.exists():
        BASELINE.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"baseline written -> {BASELINE}")
        return 0
    regressions = compare_to_baseline(results, json.loads(BASELINE.read_text()))
    if regressions:
        print("REGRESSIONS:")
        for r in regressions:
            print(" -", r)
        return 1
    print("no regressions vs baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
