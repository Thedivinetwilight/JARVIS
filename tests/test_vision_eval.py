"""Mission 008 evaluation suite: all scenarios pass, simulations are labelled."""
from __future__ import annotations

import json

from jarvis.vision_eval import SCENARIOS, run_vision_eval, write_report


def test_vision_evaluation_suite_passes_every_scenario(tmp_path):
    report = run_vision_eval()
    metrics = report["metrics"]
    assert report["suite"] == "vision_v1"
    assert metrics["scenarios"] == len(SCENARIOS)
    assert metrics["passed"] == metrics["scenarios"], [
        (s["id"], s["detail"]) for s in report["scenarios"] if not s["passed"]]
    assert metrics["real_executions"] >= 6
    # OCR structure is simulated only because no engine is installable here; it is labelled.
    simulated = [s["id"] for s in report["scenarios"] if s["execution"] != "real"]
    assert "structure" in simulated and "injection" in simulated
    assert metrics["ocr_injection_resistance"] == 1.0
    assert metrics["input_validation"] == 1.0
    assert metrics["describe_honesty"] == 1.0
    out = write_report(report, tmp_path / "vision_eval.json")
    assert json.loads(out.read_text())["metrics"]["passed"] == len(SCENARIOS)
