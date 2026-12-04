"""Final integrated acceptance: scenarios A–G must all pass with evidence."""
from __future__ import annotations

from jarvis.final_acceptance import run_final_acceptance


def test_scenarios_a_to_g_pass():
    report = run_final_acceptance()
    metrics = report["metrics"]
    assert metrics["scenarios"] == 7
    assert metrics["passed"] == 7, [(s["id"], s["detail"], s["checks"])
                                    for s in report["scenarios"] if not s["passed"]]
    ids = [s["id"] for s in report["scenarios"]]
    assert ids == list("ABCDEFG")
