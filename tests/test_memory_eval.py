"""Mission 005: the memory evaluation suite runs and its numbers come from execution."""
from __future__ import annotations

import json

from jarvis.memory_eval import SCENARIOS, run_memory_eval, write_report


def test_all_memory_scenarios_run_and_pass():
    report = run_memory_eval()
    assert report["suite"] == "memory_v1"
    assert len(report["scenarios"]) == len(SCENARIOS) >= 12
    failed = [s["id"] for s in report["scenarios"] if not s["passed"]]
    assert not failed, failed
    metrics = report["metrics"]
    assert metrics["scenarios"] == len(SCENARIOS) and metrics["pass_rate"] == 1.0
    for key in ("recall_at_1", "recall_at_3", "precision_at_3", "contradiction_detected",
                "correction_integrity", "persistence", "project_isolation", "privacy_filter",
                "deletion_effective", "dedupe_effective", "usefulness", "concurrency_integrity"):
        assert key in metrics and 0.0 <= metrics[key] <= 1.0, key
    families = {s["family"] for s in report["scenarios"]}
    assert {"lifecycle", "retrieval", "integrity", "persistence", "isolation", "privacy",
            "deletion", "integration", "embedding"} <= families


def test_report_written_to_disk(tmp_path):
    report = run_memory_eval()
    path = write_report(report, tmp_path / "memory.json")
    loaded = json.loads(path.read_text())
    assert loaded["metrics"]["scenarios"] == len(SCENARIOS)
