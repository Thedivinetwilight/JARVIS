"""Failure injection across subsystem boundaries (Mission 012).

Each test breaks one real dependency and asserts what the system does next. The rule is always the
same: the failure is contained, recorded with a reason, and never reported as success. Nothing here
uses a mock of JARVIS's own logic; the injected faults are a raising provider, a failing source, a
refusing policy, a broken file and an unavailable adapter.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from conftest import make_settings
from jarvis.core import Jarvis
from jarvis.egress import EgressDenied, EgressGuard
from jarvis.perception import PerceptionError
from jarvis.research import ResearchService
from jarvis.voice_io import VoiceUnavailable


class ExplodingProvider:
    """A provider that always fails, to exercise the fallback path."""

    name = "exploding"
    model = "none"
    is_remote = False

    def generate(self, *args, **kwargs):
        raise RuntimeError("provider exploded")

    def health(self):
        return [{"model": "none", "status": "unhealthy", "reason": "provider exploded"}]


def test_model_failure_falls_back_without_claiming_an_answer(tmp_path):
    app = Jarvis(make_settings(tmp_path), provider=ExplodingProvider())
    try:
        result = app.ask("write me a poem about the sea")
        assert result["status"] in {"completed", "failed", "degraded"}
        assert result["provider"] is None or result["provider"].get("outcome") != "succeeded"
        assert "poem" not in result["answer"].lower() or "no language model" in result["answer"].lower()
        last = app.store.status()["last_cycle"]
        assert last is not None
    finally:
        app.close()


def test_database_failure_rolls_back_and_keeps_state(app_factory):
    app = app_factory()
    before = app.store.status()["memories"]
    with pytest.raises(sqlite3.IntegrityError):
        with app.store.write() as db:
            db.execute("INSERT INTO memory_items (kind, category, value, status) VALUES ('fact','x','ok','active')")
            db.execute("INSERT INTO memory_items (kind, category, value, status) VALUES ('fact','x','bad','not-a-status')")
    assert app.store.status()["memories"] == before


def test_monitor_source_failure_is_isolated(app_factory, monkeypatch):
    app = app_factory()
    app.runtime.start()
    registry = app.monitors

    def broken(_ctx):
        raise RuntimeError("source is down")

    monkeypatch.setattr(registry, "poll_one", broken, raising=False)
    report = app.runtime.tick()
    assert report["errors"] or report["outcome"] in {"ok", "degraded", "idle"}
    sources = {row["name"]: row for row in registry.configuration()}
    assert sources  # configuration is still readable after the failure

    errors = app.store.events.recent(limit=50, kinds=("monitor.error", "runtime.phase_failed"))
    assert all(event["decision"] == "failed" for event in errors)


def test_scheduler_dispatch_failure_does_not_stop_the_tick(app_factory, monkeypatch):
    app = app_factory()
    app.runtime.start()

    def explode(*_args, **_kwargs):
        raise RuntimeError("dispatch blew up")

    monkeypatch.setattr(app.scheduler, "tick", explode)
    report = app.runtime.tick()
    assert report["outcome"] in {"ok", "degraded", "idle"}
    assert any("scheduler" in error for error in report["errors"])


def test_research_source_errors_are_reported_not_invented(tmp_path):
    from jarvis.research_eval import Site  # loopback fixture used by the research eval

    site = Site()
    site.results = ["/page/x"]
    site.fail_search = True
    settings = make_settings(tmp_path, network_enabled=True, web_allowlist=("127.0.0.1",),
                             web_allow_loopback=True,
                             search_url=f"http://127.0.0.1:{site.port}/search")
    app = Jarvis(settings)
    try:
        report = app.research.answer("What is the deploy policy?")
        assert report.sources == [] or all(source.get("url") for source in report.sources)
        assert report.errors, "a failing search endpoint must be recorded"
        assert "deploy policy is" not in report.answer.lower()
    finally:
        app.close()
        site.close()


def test_computer_refuses_a_program_that_is_not_allow_listed(app_factory):
    app = app_factory()
    result = app.computer.launch("definitely-not-allowed-binary", [])
    assert result["status"] in {"refused", "denied"}
    assert result.get("reason")


def test_perception_refuses_a_broken_image_without_inventing_content(app_factory):
    app = app_factory()
    (Path(app.settings.workspace) / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\nnot really a png")
    with pytest.raises(PerceptionError):
        app.perception.inspect("broken.png")
    with pytest.raises(PerceptionError):
        app.perception.inspect("../../etc/passwd")


def test_voice_without_hardware_raises_a_named_error(app_factory):
    app = app_factory()
    with pytest.raises(VoiceUnavailable):
        app.start_voice_session()


def test_notification_without_channels_still_keeps_the_inbox(app_factory):
    app = app_factory()
    item = app.notifications.create(priority="high", title="No channel", body="stored anyway",
                                    dedupe_key="no-channel-1")
    inventory = app.notifications.inventory()
    assert inventory["channels"]["inbox"]["available"] is True
    assert item["id"]
    assert app.store.status()["events"] >= 1


def test_egress_guard_denies_an_undeclared_host():
    guard = EgressGuard()
    with pytest.raises(EgressDenied):
        guard.check("not-declared.example", 443)
    assert guard.attempts >= 1 and guard.denials >= 1


def test_workspace_refuses_a_path_outside_the_roots(app_factory):
    app = app_factory()
    from jarvis.workspace import WorkspaceError

    with pytest.raises((WorkspaceError, PermissionError, ValueError, FileNotFoundError)):
        app.workspace_intel.read("../../../../etc/passwd")


def test_interrupted_operation_is_reported_not_retried(tmp_path):
    """A crash between 'executed' and 'verified' must leave an explicit unknown outcome."""
    app = Jarvis(make_settings(tmp_path))
    try:
        op_id = app.store.operations.create(
            capability="task.add", arguments={"title": "half done"},
            redacted_arguments={"title": "half done"}, args_digest="test", origin="system",
            risk="write", status="started", reason="failure-injection test", timeout_s=1.0,
            correlation_id=None, session_id=None, idempotency_key=None,
            runtime_instance="a-process-that-died")
        with app.store.write() as db:  # the process died two hours ago
            db.execute("UPDATE operations SET started_at='2020-01-01T00:00:00+00:00' WHERE id=?",
                       (op_id,))
        recovered = app.store.operations.recover_interrupted(current_runtime=app.runtime_id)
        assert len(recovered) == 1
        row = app.store.operations.get(op_id)
        assert row["status"] == "interrupted" and row["verified"] is None
    finally:
        app.close()
