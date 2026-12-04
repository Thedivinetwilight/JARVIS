"""Unified diagnostics: one honest health report over live state (Mission 011)."""
from __future__ import annotations

import json

from jarvis.diagnostics import diagnose, summarise
from jarvis.registry import FIELDS, registry_report


def _issues(report):
    return {issue["area"]: issue for issue in report["health"]["issues"]}


def test_report_covers_every_subsystem(app_factory):
    app = app_factory()
    report = diagnose(app)
    for key in ("runtime", "scheduler", "objectives", "memory", "monitors", "notifications",
                "attention", "voice", "capabilities", "resources", "failures", "recovery"):
        assert key in report, key
    assert report["version"] and report["schema_version"] >= 1
    assert report["runtime"]["delivery_guarantee"] == "at-least-once"
    assert report["elapsed_ms"] >= 0
    assert report["resources"]["database"]["total_bytes"] > 0
    assert report["resources"]["rss_mb"] and report["resources"]["threads"] >= 1


def test_absent_hardware_is_information_not_an_error(app_factory):
    app = app_factory()  # no provider, no microphone, no speech engine in this environment
    report = diagnose(app)
    issues = _issues(report)
    assert report["health"]["status"] == "ok"
    assert issues["model"]["severity"] == "info"
    assert "voice" not in issues or issues["voice"]["severity"] == "info"
    assert report["voice"]["available"] is False and report["voice"]["reason"]
    assert report["capabilities"]["provider"]["status"] != "configured"


def test_a_corrupt_database_is_an_error(app_factory, monkeypatch):
    app = app_factory()
    monkeypatch.setattr(app.store, "integrity", lambda: {
        "quick_check": "database disk image is malformed", "foreign_key_violations": 2,
        "schema_version": app.store.schema_version, "journal_mode": "wal", "fts5": True})
    report = diagnose(app)
    assert report["health"]["status"] == "error"
    messages = " ".join(issue["message"] for issue in report["health"]["issues"])
    assert "integrity" in messages or "malformed" in messages
    assert "foreign-key" in messages


def test_paused_runtime_and_pending_approvals_are_explained(app_factory):
    app = app_factory()
    report = diagnose(app)
    assert report["runtime"]["enabled"] is False
    assert "kill switch" in _issues(report)["runtime"]["message"]
    assert summarize_runtime(report) == "at-least-once"


def summarize_runtime(report):
    return summarise(report)["runtime"]["delivery"]


def test_summary_is_json_serialisable_and_small(app_factory):
    app = app_factory()
    summary = summarise(diagnose(app))
    encoded = json.dumps(summary)
    assert len(encoded) < 20000
    assert summary["health"] == "ok"
    assert summary["monitoring"]["enabled"] is not None
    assert summary["resources"]["database"]["total_mb"] >= 0


def test_registry_entries_all_share_the_same_fields(app_factory):
    app = app_factory()
    report = registry_report(app)
    assert report["counts"]["total"] >= 19
    for entry in report["capabilities"]:
        for field in FIELDS:
            assert field in entry, (entry.get("name"), field)
            assert isinstance(entry[field], str)
        assert entry["status"] in {"available", "unavailable", "simulated"}
        if entry["status"] != "available":
            assert entry["reason"], entry["name"]
    names = [entry["name"] for entry in report["capabilities"]]
    assert len(names) == len(set(names))
    tools = [name for name in names if name.startswith("tool.")]
    assert len(tools) == len(app.tools.descriptions())


def test_registry_status_is_live_not_declared(app_factory):
    app = app_factory()
    report = registry_report(app)
    by_name = {entry["name"]: entry for entry in report["capabilities"]}
    assert by_name["model.gateway"]["status"] == "unavailable"  # no provider configured
    assert by_name["interface.dashboard"]["status"] == "available"  # the asset set was tested
    assert by_name["runtime.daemon"]["reason"] == "paused by kill switch"
    assert by_name["storage"]["status"] == "available"


def test_diagnostics_is_json_through_the_api(app_factory):
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from jarvis.api import make_handler

    token = "diagnostics-token-" + "d" * 32
    app = app_factory()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token=token))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        conn.request("GET", "/v1/diagnostics", headers={"Authorization": f"Bearer {token}"})
        response = conn.getresponse()
        body = json.loads(response.read())
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert response.status == 200 and body["schema_version"] >= 12
    assert body["capabilities"]["registry"]["counts"]["total"] >= 19


def test_cli_diagnostics_writes_a_report(tmp_path):
    from conftest import run_cli

    home = tmp_path / "home"
    out = tmp_path / "diagnostics.json"
    result = run_cli(home, "diagnostics", "--out", str(out))
    assert result.returncode == 0, result.stderr
    report = json.loads(out.read_text())
    assert report["health"]["status"] == "ok"
    assert report["resources"]["database"]["path"].startswith(str(home))
    summary = json.loads(result.stdout)
    assert summary["health"] == "ok" and summary["schema_version"] >= 12
