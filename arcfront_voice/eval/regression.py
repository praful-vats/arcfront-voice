"""Regression harness — runs scenarios across practices/languages and diffs against a baseline.

This is the "synthetic callers, automated testing and evaluation" loop: every practice YAML
carries a scenario; CI runs them all, writes a report, and fails when a metric regresses
versus the committed baseline (task success, PHI leaks, latency budget).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from arcfront_voice.config.schema import PracticeConfig, load_practice
from arcfront_voice.observability.tracing import Tracer
from arcfront_voice.eval.scorecard import Scorecard, score_conversation
from arcfront_voice.runtime.factory import build_engine, scripted_caller_for


async def run_one(cfg: PracticeConfig) -> tuple[Scorecard, Tracer]:
    tracer = Tracer()
    engine = build_engine(cfg, tracer=tracer)
    conv = await engine.run(cfg, scripted_caller_for(cfg))
    expect_handoff = bool((cfg.scenario or {}).get("expect_handoff", False))
    card = score_conversation(conv, cfg, tracer, expect_handoff=expect_handoff)
    return card, tracer


async def run_suite(paths: list[str]) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for p in paths:
        cfg = load_practice(p)
        card, _ = await run_one(cfg)
        results[cfg.practice.id] = card.to_dict()
    return results


def summarize(results: dict[str, Any]) -> dict[str, Any]:
    n = len(results)
    return {
        "scenarios": n,
        "passed": sum(1 for r in results.values() if r["passed"]),
        "task_success_rate": round(sum(r["task_success"] or r["handoff_correct"] for r in results.values()) / max(n, 1), 3),
        "phi_leaks": sum(r["phi_leaks"] for r in results.values()),
    }


def compare_to_baseline(results: dict[str, Any], baseline: dict[str, Any],
                        p95_tolerance_ms: float = 50.0) -> list[str]:
    """Return human-readable regressions. Empty list == no regression."""
    regressions: list[str] = []
    for pid, cur in results.items():
        base = baseline.get(pid)
        if base is None:
            continue
        if base["passed"] and not cur["passed"]:
            regressions.append(f"{pid}: now failing ({'; '.join(cur['failures'])})")
        if base["task_success"] and not cur["task_success"] and not cur["handoff_expected"]:
            regressions.append(f"{pid}: task success regressed")
        if cur["phi_leaks"] > base["phi_leaks"]:
            regressions.append(f"{pid}: PHI leaks increased {base['phi_leaks']} -> {cur['phi_leaks']}")
        if cur["p95_turn_ms"] > base["p95_turn_ms"] + p95_tolerance_ms:
            regressions.append(
                f"{pid}: p95 latency {base['p95_turn_ms']}ms -> {cur['p95_turn_ms']}ms")
    return regressions


def write_report(results: dict[str, Any], out_path: str) -> None:
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps({"summary": summarize(results), "results": results},
                                         indent=2), encoding="utf-8")


def run_suite_sync(paths: list[str]) -> dict[str, Any]:
    return asyncio.run(run_suite(paths))
