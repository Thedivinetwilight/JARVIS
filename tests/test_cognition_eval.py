"""Mission 004: the cognition evaluation suite itself (numbers must come from execution)."""
from __future__ import annotations

import json

from jarvis.cognition_eval import SCENARIOS, run_cognition_eval, write_report


def test_every_declared_scenario_runs_and_passes():
    report = run_cognition_eval()
    assert report["suite"] == "cognition_v1"
    assert len(report["scenarios"]) == len(SCENARIOS) >= 13
    failed = [s["id"] for s in report["scenarios"] if not s["passed"]]
    assert not failed, failed
    families = {s["family"] for s in report["scenarios"]}
    assert {"understanding", "reference", "objective", "planning", "context", "routing",
            "recovery", "verification", "safety"} <= families
    metrics = report["metrics"]
    assert metrics["scenarios"] == len(SCENARIOS)
    assert metrics["pass_rate"] == 1.0
    assert metrics["real_executions"] + metrics["simulated_executions"] == len(SCENARIOS)
    assert metrics["real_executions"] >= len(SCENARIOS) - 3
    assert metrics["total_ms"] > 0 and metrics["peak_rss_mb"] >= 0


def test_scenarios_declare_real_or_simulated_execution():
    assert all(s.execution in {"real", "simulated_model"} for s in SCENARIOS)
    simulated = [s.id for s in SCENARIOS if s.execution != "real"]
    assert simulated == ["routing_model", "model_failure_recovery"]


def test_report_is_written_as_json(tmp_path):
    report = run_cognition_eval()
    path = write_report(report, tmp_path / "reports" / "cognition.json")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["metrics"]["scenarios"] == len(SCENARIOS)
    assert loaded["scenarios"][0]["observations"]
