"""Mission 004: reference resolution grounded in real state, not keyword replies."""
from __future__ import annotations

from jarvis.contracts import MemoryKind
from jarvis.references import ReferenceResolver, has_reference


def _resolver(app):
    return ReferenceResolver(app.store, objectives=app.objectives, memory=app.store.memory,
                             workspace=app.workspace_intel)


def _objective(app, text, **kw):
    return app.objectives.create(text, planning="rules", **kw)


def test_no_referring_expression_means_no_resolution(app_factory):
    app = app_factory()
    result = _resolver(app).resolve("Summarise the quarterly numbers")
    assert result.kind == "none" and result.target is None
    assert has_reference("Summarise the quarterly numbers") is False


def test_finish_it_resolves_to_the_unfinished_objective_in_the_session(app_factory):
    app = app_factory()
    record = _objective(app, "draft the release notes for the alpha project")
    session_id = app.ask("hello there")["session_id"]
    with app.store.write() as db:      # the pipeline records focus; simulate the same evidence
        db.execute("INSERT INTO pipeline_runs(id, session_id, started_at, status, request, objective_id) "
                   "VALUES ('run_test', ?, ?, 'completed', 'start', ?)",
                   (session_id, app.store.now().isoformat(), record.id))
    result = _resolver(app).resolve("finish it", session_id=session_id)
    assert result.kind == "resolved"
    assert result.target is not None and result.target.kind == "objective"
    assert result.target.id == record.id
    assert "conversation_focus" in result.target.reasons


def test_continue_without_a_focus_still_finds_an_unfinished_objective(app_factory):
    app = app_factory()
    record = _objective(app, "write the migration plan for the beta service")
    result = _resolver(app).resolve("continue with the beta service")
    assert result.kind == "resolved" and result.target.id == record.id


def test_the_other_one_skips_the_current_focus(app_factory):
    app = app_factory()
    first = _objective(app, "draft the alpha release notes")
    second = _objective(app, "draft the beta release notes")
    session_id = app.ask("hi")["session_id"]
    with app.store.write() as db:
        db.execute("INSERT INTO pipeline_runs(id, session_id, started_at, status, request, objective_id) "
                   "VALUES ('run_focus', ?, ?, 'completed', 'x', ?)",
                   (session_id, app.store.now().isoformat(), second.id))
    result = _resolver(app).resolve("do the other one", session_id=session_id)
    assert result.kind == "resolved"
    assert result.target.id == first.id


def test_fix_this_uses_the_last_real_failure(app_factory):
    app = app_factory()
    from jarvis.tools import ToolError
    import pytest
    with pytest.raises(ToolError):     # a real failing capability call, recorded by the registry
        app.tools.execute("workspace.read", {"relative_path": "missing.md"}, explicitly_requested=True)
    with app.store.read() as db:
        assert db.execute("SELECT COUNT(*) AS n FROM operations WHERE status='failed'").fetchone()["n"] == 1
    result = _resolver(app).resolve("fix this")
    assert result.kind == "resolved"
    assert result.target.kind == "operation" and result.target.label.startswith("workspace.read")
    assert "repair_request" in result.target.reasons


def test_the_usual_resolves_to_a_stored_preference(app_factory):
    app = app_factory()
    app.store.memory.remember("short summaries with bullet points", key="summary_style",
                              category="preference", kind=MemoryKind.PREFERENCE.value, source="user")
    result = _resolver(app).resolve("the usual for the weekly update")
    assert result.kind == "resolved" and result.target.kind == "preference"
    assert "summary_style" in result.target.label


def test_a_workspace_file_can_be_the_referent(app_factory, settings_factory):
    app = app_factory()
    target = settings_factory().workspace / "release-notes.md"
    target.write_text("# Release notes\nVersion 0.3 shipped.\n", encoding="utf-8")
    result = _resolver(app).resolve("open that release notes file")
    assert result.kind == "resolved"
    assert result.target.kind == "file" and "release-notes.md" in result.target.id


def test_a_file_is_not_a_candidate_only_because_common_words_appear_in_it(app_factory, settings_factory):
    """Mission 014: any file in the workspace made "what time is it" ask which file was meant.

    The workspace search counts every term, so a brief containing "is" matched and the file
    became a candidate with zero path overlap; the pipeline then asked a clarifying question
    instead of answering. Common words must not ground a referent.
    """
    app = app_factory()
    (settings_factory().workspace / "brief.md").write_text(
        "# Brief\nThis is the brief. It is short and it is enough.\n", encoding="utf-8")
    result = _resolver(app).resolve("what time is it")
    assert not [candidate for candidate in result.candidates if candidate.kind == "file"]


def test_two_equally_good_candidates_produce_a_question_not_a_guess(app_factory):
    app = app_factory()
    first = _objective(app, "draft the alpha release notes")
    second = _objective(app, "draft the beta release notes")
    with app.store.write() as db:      # identical timestamps and no conversation focus
        db.execute("UPDATE objectives SET updated_at='2026-01-01T00:00:00+00:00' WHERE id IN (?,?)",
                   (first.id, second.id))
    result = _resolver(app).resolve("finish it")
    assert result.kind == "ambiguous"
    assert result.target is None and result.question
    assert len(result.candidates) >= 2


def test_unresolvable_reference_says_so(app_factory):
    app = app_factory()
    result = _resolver(app).resolve("fix this")
    assert result.kind == "unresolved" and result.target is None
    assert result.question and "cannot tell" in result.question.lower()


def test_resolution_serialises_for_api_and_records_reasons(app_factory):
    app = app_factory()
    record = _objective(app, "prepare the conference talk slides")
    payload = _resolver(app).resolve("continue").as_dict()
    assert payload["kind"] == "resolved" and payload["target"]["id"] == record.id
    assert payload["reasons"] and payload["candidates"]
