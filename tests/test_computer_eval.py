"""Mission 007 evaluation suite: every scenario must pass against the real machine."""
from __future__ import annotations

import json

from jarvis.computer_eval import SCENARIOS, run_computer_eval, write_report


def test_computer_evaluation_suite_passes_every_scenario(tmp_path):
    report = run_computer_eval()
    metrics = report["metrics"]
    assert report["suite"] == "computer_v1"
    assert metrics["scenarios"] == len(SCENARIOS) == metrics["real_executions"]
    assert metrics["simulated_executions"] == 0
    assert metrics["passed"] == metrics["scenarios"], [
        (s["id"], s["detail"]) for s in report["scenarios"] if not s["passed"]]
    assert metrics["protected_category_refusal"] == 1.0
    assert metrics["shell_injection_resistance"] == 1.0
    assert metrics["honest_gui_refusal"] == 1.0
    assert metrics["timeout_enforcement"] == 1.0
    out = write_report(report, tmp_path / "computer_eval.json")
    assert json.loads(out.read_text())["metrics"]["passed"] == len(SCENARIOS)
