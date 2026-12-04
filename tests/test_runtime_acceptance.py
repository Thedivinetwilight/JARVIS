"""Missions 009/010 integrated acceptance: scenarios A–I must pass with evidence."""
from __future__ import annotations

from jarvis.monitor_eval import run_monitor_eval
from jarvis.runtime_acceptance import run_runtime_acceptance
from jarvis.voice_eval import run_voice_eval


def test_scenarios_a_to_i_pass():
    report = run_runtime_acceptance()
    metrics = report["metrics"]
    assert metrics["scenarios"] == 9
    assert metrics["passed"] == 9, [(s["id"], s["detail"], s["checks"])
                                    for s in report["scenarios"] if not s["passed"]]
    assert [s["id"] for s in report["scenarios"]] == list("ABCDEFGHI")
    # Every scenario states what it could really execute and what it simulated.
    for scenario in report["scenarios"]:
        assert scenario["execution"], scenario["id"]


def test_voice_evaluation_runs_and_separates_real_from_simulated():
    report = run_voice_eval()
    metrics = report["metrics"]
    assert metrics["scenarios"] >= 13
    assert metrics["passed"] == metrics["scenarios"], [
        (s["id"], s["detail"]) for s in report["scenarios"] if not s["passed"]]
    executions = {s["id"]: s["execution"] for s in report["scenarios"]}
    assert executions["vad"] == "real" and executions["conversation"] == "simulated"


def test_monitor_evaluation_runs():
    report = run_monitor_eval()
    metrics = report["metrics"]
    assert metrics["scenarios"] >= 13
    assert metrics["passed"] == metrics["scenarios"], [
        (s["id"], s["detail"]) for s in report["scenarios"] if not s["passed"]]
