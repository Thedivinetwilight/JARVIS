"""Mission 004: intent understanding uses state, not just keywords."""
from __future__ import annotations

from jarvis.contracts import MemoryKind
from jarvis.gateway import ModelGateway, ModelSpec
from jarvis.intent import IntentAnalyzer
from jarvis.provider import ModelResponse
from tests.test_gateway import FakeBackend


def _analyzer(app, gateway=None):
    return IntentAnalyzer(app.store, registry=app.tools, objectives=app.objectives,
                          memory=app.store.memory, workspace=app.workspace_intel,
                          gateway=gateway)


def test_control_commands_route_deterministically(app_factory):
    app = app_factory()
    analyzer = _analyzer(app)
    for text in ("time", "approve 3", "what time is it", "remember the gate code is 4471"):
        analysis = analyzer.analyze(text)
        assert analysis.route == "deterministic", text
        assert analysis.signals, "every decision must carry its evidence"


def test_a_polite_multi_step_request_becomes_an_objective_with_capabilities(app_factory):
    app = app_factory()
    analysis = _analyzer(app).analyze(
        "Could you search the workspace for the scheduler notes and then summarise them?")
    assert analysis.kind == "objective" and analysis.route == "objective"
    assert any(cap.startswith("workspace.") for cap in analysis.requires)
    assert analysis.risk == "read"
    assert analysis.confidence >= 0.7


def test_destructive_requests_are_classified_risky_and_irreversible(app_factory):
    app = app_factory()
    analysis = _analyzer(app).analyze("Delete the old release notes and remove the backups")
    assert analysis.risk == "dangerous"
    assert analysis.reversibility == "irreversible"
    assert analysis.needs_approval is True
    external = _analyzer(app).analyze("Send the summary to the team by email")
    assert external.reversibility == "external"


def test_web_research_is_mapped_to_a_capability_that_exists(app_factory):
    """Mission 006: "search the web" must resolve to the real research capability rather
    than to a placeholder name that was never implemented."""
    app = app_factory()
    analysis = _analyzer(app).analyze("Search the web for the latest scheduler documentation")
    assert "research.answer" in analysis.requires
    assert "web.search" not in analysis.requires
    assert analysis.missing == []
    assert analysis.risk == "network"
    available = _analyzer(app).analyze("Summarise the workspace notes about scheduling")
    assert available.missing == []


def test_capabilities_the_system_lacks_are_named_not_invented(app_factory):
    app = app_factory()
    analysis = _analyzer(app).analyze("send an email to Priya about the release")
    assert "email.send" in analysis.missing
    result = app.think("send an email to Priya about the release")
    assert result["status"] == "needs_input"
    assert "email.send" in result["answer"]
    assert app.store.operations.list(limit=5) == []


def test_preferences_and_unfinished_work_are_visible_signals(app_factory):
    app = app_factory()
    app.store.memory.remember("concise bullets", key="summary_style", category="preference",
                              kind=MemoryKind.PREFERENCE.value, source="user")
    app.objectives.create("draft the quarterly review", planning="rules")
    analysis = _analyzer(app).analyze("give me an update")
    names = {s.name for s in analysis.signals}
    assert "preferences" in names and "unfinished_objectives" in names
    assert analysis.preferences["summary_style"] == "concise bullets"


def test_reference_actions_expand_the_goal_with_the_grounded_target(app_factory):
    app = app_factory()
    record = app.objectives.create("draft the release notes", planning="rules")
    analysis = _analyzer(app).analyze("finish it")
    assert analysis.kind == "reference_action"
    assert analysis.resolution is not None and analysis.resolution.target.id == record.id
    assert record.id in analysis.goal and "objective" in analysis.goal


def test_model_is_consulted_only_when_rules_are_inconclusive_and_output_is_validated(app_factory):
    app = app_factory()
    backend = FakeBackend(name="classifier", model="c1",
                          reply='{"kind": "objective", "goal": "prepare the offsite", "risk": "read", '
                                '"confidence": 0.71}')
    gateway = ModelGateway(app.store, clock=app.store.now, telemetry=True)
    gateway.register(ModelSpec(provider="classifier", model="c1", supports_json=True, local=True), backend)
    analysis = _analyzer(app, gateway).analyze("the offsite thing, you know", use_model=True)
    assert backend.calls == 1
    assert any(s.name == "model_classification" for s in analysis.signals)
    assert analysis.kind in {"objective", "chit_chat"}

    bad = FakeBackend(name="bad", model="b1", reply="I think it is a task, probably")
    gateway2 = ModelGateway(app.store, clock=app.store.now, telemetry=True)
    gateway2.register(ModelSpec(provider="bad", model="b1", supports_json=True, local=True), bad)
    analysis2 = _analyzer(app, gateway2).analyze("hmm that thing again", use_model=True)
    assert any("model classification unavailable" in n for n in analysis2.notes)
    assert analysis2.kind != "objective" or analysis2.confidence < 0.5


def test_analysis_is_serialisable_and_carries_no_chain_of_thought(app_factory):
    app = app_factory()
    payload = _analyzer(app).analyze("build me a summary of the task list").as_dict()
    assert payload["kind"] in {"objective", "task"}
    assert "reasoning" not in payload and "thoughts" not in payload
    assert payload["signals"] and payload["route"] in {"deterministic", "objective", "model"}
