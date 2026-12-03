"""The integrated workflows A–F (Mission 011) and their CLI entry point."""
from __future__ import annotations

import json

from jarvis.integration_eval import run_integration_eval


def test_all_integrated_workflows_pass():
    report = run_integration_eval()
    metrics = report["metrics"]
    assert metrics["scenarios"] == 6 and metrics["passed"] == 6, [
        {k: s[k] for k in ("id", "passed", "steps")} for s in report["scenarios"] if not s["passed"]]
    assert metrics["real"] >= 5 and metrics["simulated"] <= 1
    ids = [scenario["id"] for scenario in report["scenarios"]]
    assert ids == ["A", "B", "C", "D", "E", "F"]
    for scenario in report["scenarios"]:
        assert scenario["steps"] and all(step["ok"] for step in scenario["steps"])
        assert scenario["execution"] in {"real", "simulated"}
        assert scenario["duration_ms"] >= 0


def test_simulated_stages_are_labelled_and_hardware_gaps_reported():
    report = run_integration_eval()
    by_id = {scenario["id"]: scenario for scenario in report["scenarios"]}
    voice = by_id["B"]
    assert voice["execution"] == "simulated"
    assert any("Scripted" in note or "scripted" in note for note in voice["notes"])
    visual = by_id["D"]
    ocr_step = next(step for step in visual["steps"] if step["step"] == "ocr")
    assert ocr_step["unavailable"] in {"PerceptionError", "VoiceUnavailable"}
    assert visual["evidence"]["backends"]["ocr"]["available"] in {True, False}


def test_integration_eval_through_the_cli(tmp_path):
    from conftest import run_cli

    home = tmp_path / "home"
    out = tmp_path / "integration.json"
    result = run_cli(home, "eval", "integration", "--out", str(out))
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["metrics"]["passed"] == 6
    report = json.loads(out.read_text())
    assert report["suite"] == "integration-v1"
    assert "verify" in report["workflow"]
