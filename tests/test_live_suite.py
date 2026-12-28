from arcfront_voice.eval.live_suite import SCENARIOS, run_suite


def test_every_live_scenario_passes():
    report = run_suite()
    failing = [r for r in report["results"] if not r["passed"]]
    assert not failing, failing
    assert report["passed"] == len(SCENARIOS)


def test_suite_reports_latency_budget_fields():
    ms = run_suite()["agent_compute_ms"]
    assert set(ms) >= {"p50", "p95"}
