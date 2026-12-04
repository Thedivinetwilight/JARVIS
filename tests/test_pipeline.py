"""Mission 004: the cognitive pipeline end to end -- routing, objectives, memory, records."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from jarvis.gateway import ModelGateway, ModelSpec
from tests.test_gateway import FakeBackend


def test_deterministic_control_request_completes_and_is_recorded(app_factory):
    app = app_factory()
    result = app.think("time")
    assert result["status"] == "completed"
    assert result["route"] == "deterministic"
    assert result["answer"]
    assert any(s["stage"] == "execute" for s in result["stages"])
    options = [s for s in result["stages"] if s["stage"] == "memory"]
    assert options and options[0]["detail"]["writes"] >= 1
    runs = app.pipeline.runs(limit=5)
    assert runs and runs[0]["run_id"] == result["run_id"]
    assert json.loads(json.dumps(result))                  # serialisable


def test_ambiguous_reference_stops_and_asks_instead_of_executing(app_factory):
    app = app_factory()
    before = len(app.objectives.list(limit=50))
    first = app.objectives.create("draft the alpha release notes", planning="rules")
    second = app.objectives.create("draft the beta release notes", planning="rules")
    with app.store.write() as db:
        db.execute("UPDATE objectives SET updated_at='2026-01-01T00:00:00+00:00'")
    result = app.think("finish it")
    assert result["status"] == "needs_input"
    assert "which one" in result["answer"].lower()
    assert result["objective_id"] is None
    assert len(app.objectives.list(limit=50)) == before + 2
    assert any(s["stage"] == "clarify" for s in result["stages"])


def test_unresolvable_reference_is_honest(app_factory):
    app = app_factory()
    result = app.think("fix this")
    assert result["status"] == "needs_input"
    assert "cannot tell" in result["answer"].lower()
    assert result["resolution"]["kind"] == "unresolved"


def test_an_objective_request_runs_through_the_real_executor(app_factory):
    app = app_factory()
    result = app.think("search my memory for the deploy notes")
    assert result["route"] == "objective"
    assert result["objective_id"], result["answer"]
    view = app.objectives.view(result["objective_id"])
    objective = view["objective"]
    assert objective["success_criteria"]
    # Honesty: the pipeline's verdict must match the stored evidence, not embellish it.
    expected_state = "verified" if objective["outcome"] == "completed" else objective["outcome"]
    assert result["verification"]["state"] == expected_state
    if objective["outcome"] == "completed":
        assert result["status"] == "completed" and result["verification"]["state"] == "verified"
    else:
        assert result["status"] in {"needs_input", "failed"}
        assert result["verification"]["state"] != "verified"


def test_a_blocked_objective_is_reported_as_needs_input_not_success(app_factory):
    app = app_factory()
    result = app.think("create a task to review the release notes")
    view = app.objectives.view(result["objective_id"])
    assert view["objective"]["outcome"] != "completed"
    assert result["status"] == "needs_input"
    assert "objective" in result["answer"].lower()


def test_missing_capabilities_block_honestly_without_executing(app_factory):
    app = app_factory()
    with app.store.read() as db:
        ops_before = db.execute("SELECT COUNT(*) AS n FROM operations").fetchone()["n"]
    # Mission 007 deliberately has no generic communications adapter, and saying so is the
    # only acceptable answer (web research and CLI control are real since Missions 006-007).
    result = app.think("send an email to Priya about the release")
    assert result["status"] == "needs_input"
    assert "email.send" in result["answer"]
    assert result["objective_id"] is None
    with app.store.read() as db:
        assert db.execute("SELECT COUNT(*) AS n FROM operations").fetchone()["n"] == ops_before


def test_reference_action_resumes_the_grounded_objective(app_factory):
    app = app_factory()
    objective = app.objectives.create("draft the release notes", planning="rules")
    result = app.think("continue that")
    assert result["objective_id"] == objective.id
    assert result["route"] == "objective"
    assert result["status"] in {"completed", "needs_input"}


def test_context_is_assembled_and_persisted_for_every_run(app_factory):
    app = app_factory()
    result = app.think("what do you remember about the deploy window?")
    assert result["context"]["sections"]
    assert result["context"]["digest"]
    recent = app.pipeline.assembler.recent(limit=1)
    assert recent and recent[0]["digest"] == result["context"]["digest"]


def test_pipeline_failure_is_reported_not_hidden(app_factory):
    app = app_factory()

    class Exploding:
        name, model, is_remote = "boom", "boom-1", False

        def generate(self, request):
            raise RuntimeError("backend bug")

    gateway = ModelGateway(app.store, clock=app.store.now)
    gateway.register(ModelSpec(provider="boom", model="boom-1", supports_json=True, local=True),
                     Exploding())
    app.pipeline.analyzer.gateway = gateway
    result = app.think("hmm, that thing from before, you know", use_model=True)
    # The gateway absorbs the backend failure into a structured error; the run still completes.
    assert result["status"] in {"completed", "needs_input"}
    assert any("model classification unavailable" in note for note in result["notes"])


def test_api_exposes_pipeline_models_and_runs(app_factory):
    import http.client
    from http.server import ThreadingHTTPServer

    from jarvis.api import make_handler

    app = app_factory()
    token = "pipeline-token-" + "y" * 24
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token=token))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    try:
        status, created = call("POST", "/v1/pipeline", {"message": "time"})
        assert status == 201 and created["status"] == "completed" and created["run_id"]
        status, runs = call("GET", "/v1/pipeline/runs?limit=5")
        assert status == 200 and runs and runs[0]["run_id"] == created["run_id"]
        status, one = call("GET", f"/v1/pipeline/runs/{created['run_id']}")
        assert status == 200 and one["run_id"] == created["run_id"]
        status, models = call("GET", "/v1/models")
        assert status == 200 and "models" in models and "metrics" in models
        status, error = call("POST", "/v1/pipeline", {})
        assert status == 400 and error["error"] == "message_required"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def test_remember_that_is_a_self_contained_statement_not_a_reference(app_factory):
    """Mission 013 defect: 'remember that ...' asked 'which earlier request do you mean?'.

    The dashboard's Conversation view uses this pipeline, so the most natural phrasing of a
    core command answered with a clarification question and stored no fact (only an episode).
    "that" is a complementizer here; a real pronoun must still be resolved.
    """
    app = app_factory()
    result = app.think("remember that the pump draws 2A at 12V")
    assert result["status"] == "completed", result["answer"]
    assert result["route"] == "deterministic"
    assert "Noted as memory" in result["answer"]
    values = [item["value"] for item in app.store.memory.list(limit=20)]
    assert "the pump draws 2A at 12V" in values
    assert any("12V" in value for value in values)

    for phrasing in ("note that the pump draws 2A at 12V",
                     "remember: the pump draws 2A at 12V"):
        again = app.think(phrasing)
        assert again["status"] == "completed", (phrasing, again["answer"])

    # A pronoun inside an explicit remember statement is stored as the owner stated it, exactly
    # as the kernel path (`jarvis ask`) does; the pipeline must not interrogate the owner about
    # a sentence they asked to be remembered.
    pronoun = app.think("remember that it was 12V")
    assert pronoun["status"] == "completed", pronoun["answer"]
    assert "it was 12V" in [item["value"] for item in app.store.memory.list(limit=30)]


def test_a_workspace_file_does_not_turn_a_common_question_into_a_clarification(app_factory):
    """Mission 014: on a real machine with files present, "what time is it" asked "which file?".

    The dashboard Conversation view posts to this pipeline, so a populated workspace made an
    everyday question unusable. A file must be a referent only when the request shares a
    content word with it.
    """
    app = app_factory()
    (app.settings.workspace / "brief.md").write_text(
        "# Brief\nThis is the brief. It is short.\n", encoding="utf-8")
    result = app.think("what time is it")
    assert result["status"] == "completed", result["answer"]
    assert "It is " in result["answer"]
    assert "which file" not in result["answer"].lower()


def test_forget_that_names_its_target_instead_of_asking_which_one(app_factory):
    """Mission 014: "forget that ..." asked "which one do you mean?" in the dashboard.

    "that" introduces the description; the resolver offered the memory and the request that
    created it. A core command must not need a disambiguation round. A bare "forget it" is
    still a reference and is left to the resolver.
    """
    app = app_factory()
    app.think("remember that the r14 probe is a temporary note")
    result = app.think("forget that the r14 probe is a temporary note")
    assert result["status"] == "completed", result["answer"]
    assert "approval" in result["answer"].lower()
    assert "which one" not in result["answer"].lower()
    proposed = app.store.operations.list(status="proposed")
    assert [op for op in proposed if op["capability"] == "memory.forget"]


def test_create_a_goal_phrasing_creates_the_goal_and_its_steps(app_factory):
    """Mission 013 defect: "create a goal: ..." was routed to the objective planner.

    It then answered "no capability in this build can pursue that objective as worded" although
    goal.create exists and the identical "goal: ..." phrasing worked. The explicit goal rule must
    stay deterministic even when the sentence contains an action verb ("create") or steps.
    """
    app = app_factory()
    result = app.think("create a goal: ship JARVIS v1; steps: run the suite; write notes")
    assert result["status"] == "completed", result["answer"]
    assert "Goal #1 created" in result["answer"]
    goals = app.store.goals.list(limit=5) if hasattr(app.store.goals, "list") else []
    titles = [g["title"] for g in goals] if goals else []
    assert "ship JARVIS v1" in titles or "ship JARVIS v1" in result["answer"]
    assert "run the suite" in result["answer"] and "write notes" in result["answer"]


def test_episode_records_the_final_status_not_running(app_factory, tmp_path):
    """Mission 013 defect: successful runs left episodes that said "-> running" forever.

    The episode is written before the pipeline flips "running" to "completed", so the stored
    summary must use the same final status the caller sees.
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "brief.md").write_text("# brief\n- pump draws 2A at 12V\n", encoding="utf-8")
    app = app_factory(workspace=workspace)
    result = app.think("read brief.md")
    assert result["status"] == "completed"
    episodes = [i["value"] for i in app.store.memory.list(limit=20)
                if str(i["value"]).startswith("Request: read brief.md")]
    assert episodes, "no episode was recorded"
    assert all("-> completed" in value for value in episodes), episodes
    assert not any("-> running" in value for value in episodes), episodes
