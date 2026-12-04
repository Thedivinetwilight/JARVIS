"""Mission 005: contextual memory -- kinds, retrieval, consolidation, persistence, privacy."""
from __future__ import annotations

import threading

import pytest

from jarvis.contracts import MemoryKind, MemoryStatus
from jarvis.core import Jarvis
from jarvis.recall import (HashEmbedding, RecallService, RetrievalQuery, build_embeddings,
                           cosine)
from tests.conftest import make_settings


def _recall(app):
    return RecallService(app.store, embeddings=HashEmbedding())


def test_episodic_semantic_procedural_project_memories_have_kinds(app_factory):
    app = app_factory()
    recall = app.recall
    episode = recall.record_episode("Reviewed the release notes with the owner", session_id="s1")
    procedure = recall.record_procedure("release notes", ["workspace.find", "workspace.summarize"],
                                       trigger="summarise release notes")
    project = recall.record_project("Alpha", "release planned for Friday", project_id=None)
    semantic = recall.remember("deployments happen on Fridays", key="deploy_day", category="ops",
                               kind=MemoryKind.SEMANTIC.value, source="user")
    recall.remember("the release train is called Orion", key="release_train", category="ops")
    assert episode.item["kind"] == "episodic"
    assert procedure.item["kind"] == "procedure" and "workspace.find -> workspace.summarize" in procedure.item["value"]
    assert project.item["kind"] == "project" and "Alpha" in project.item["value"]
    assert semantic.item["kind"] == "semantic"
    kinds = {row["kind"] for row in app.store.memory.list(status="active", limit=50)}
    assert {"episodic", "procedure", "project", "semantic", "fact"} <= kinds


def test_retrieval_strategies_rank_differently_and_lexical_is_honest(app_factory):
    app = app_factory(embeddings="hash")
    recall = app.recall
    recall.remember("the deploy window is Friday 18:00", key="deploy_window", category="ops",
                    importance=0.9)
    recall.remember("lunch is at noon", key="lunch", category="personal", importance=0.1)
    lexical = recall.retrieve(RetrievalQuery("deploy window", strategy="lexical", limit=5))
    assert lexical.hits and "deploy" in lexical.hits[0].item["value"]
    assert lexical.hits[0].matched_by == ("lexical",)
    recent = recall.retrieve(RetrievalQuery("", strategy="recent", limit=5))
    assert len(recent.hits) == 2 and recent.hits[0].matched_by == ("recent",)
    important = recall.retrieve(RetrievalQuery("", strategy="important", limit=5))
    assert important.hits[0].id == lexical.hits[0].id
    hybrid = recall.retrieve(RetrievalQuery("deploy window", strategy="hybrid", limit=5))
    assert hybrid.hits[0].components["lexical"] > 0
    assert hybrid.embedding == "hash-ngram-v1"


def test_retrieval_works_without_embeddings_and_with_them(app_factory):
    app = app_factory()
    bare = RecallService(app.store, embeddings=None)
    bare.remember("scheduler runs every 15 seconds", key="interval", category="config")
    result = bare.retrieve(RetrievalQuery("scheduler interval", limit=3))
    assert result.hits and result.embedding is None
    assert result.hits[0].components["embedding"] == 0.0

    embedded = RecallService(app.store, embeddings=HashEmbedding())
    embedded.retrieve(RetrievalQuery("scheduler interval", limit=3))       # writes vectors for candidates
    stats = embedded.stats()
    assert stats["embedding_backend"]["kind"] == "lexical-feature-hashing"
    assert stats["embeddings"] >= 1


def test_entity_index_and_links_make_related_memories_reachable(app_factory):
    app = app_factory()
    recall = app.recall
    first = recall.remember("Project Alpha deploys via the Beta pipeline", key="alpha_pipeline",
                            category="projects")
    second = recall.remember("Beta pipeline needs the ops token rotated", key="beta_token",
                             category="ops")
    recall.link(first.item["id"], second.item["id"], "depends_on", confidence=0.9)
    entities = recall.item_entities(first.item["id"])
    assert any("alpha" in e for e in entities)
    by_entity = recall.retrieve(RetrievalQuery("", entities=("beta",), strategy="entity", limit=5))
    assert by_entity.hits and any("Beta" in h.item["value"] for h in by_entity.hits)
    related = recall.related(first.item["id"])
    assert related and related[0]["id"] == second.item["id"] and related[0]["relation"] == "depends_on"


def test_correction_supersedes_instead_of_overwriting(app_factory):
    app = app_factory()
    recall = app.recall
    original = recall.remember("the deploy window is Friday 18:00", key="deploy_window", category="ops")
    fixed = app.store.memory.correct(original.item["id"], "the deploy window is Thursday 17:00",
                                     reason="owner correction")
    item = app.recall.inspect(fixed.item["id"])
    assert item["item"]["value"].startswith("the deploy window is Thursday")
    old = app.store.memory.get(original.item["id"])
    assert old["status"] == "superseded" and old["superseded_by_id"] == fixed.item["id"]
    assert item["history"] and item["events"]


def test_cross_source_disagreement_opens_a_conflict_without_silent_overwrite(app_factory):
    app = app_factory()
    recall = app.recall
    user = recall.remember("the server is in Frankfurt", key="server_region", category="infra",
                           source="user")
    model = recall.remember("the server is in Dublin", key="server_region", category="infra",
                            source="model")
    conflicts = app.store.memory.open_conflicts(10)
    assert conflicts, "disagreement between sources must be visible"
    kept = app.store.memory.get(user.item["id"])
    other = app.store.memory.get(model.item["id"])
    assert kept["status"] == "active" and other["status"] == "active"
    resolved = app.store.memory.resolve_conflict(conflicts[0]["id"], keep_id=user.item["id"],
                                                 reason="owner confirmed Frankfurt")
    assert resolved["status"] == "resolved"
    assert app.store.memory.get(model.item["id"])["status"] in {"retracted", "superseded"}


def test_consolidation_archives_duplicates_but_keeps_history(app_factory):
    app = app_factory()
    recall = app.recall
    first = recall.remember("weekly report goes out Monday", key="report_day", category="ops")
    second = recall.remember("weekly report goes out Monday", key="report_day_2", category="ops")
    assert second.item["id"] != first.item["id"]
    report = recall.consolidate()
    archived = {entry["archived"] for entry in report["archived"]}
    assert archived and len(archived) == 1
    survivor = first.item["id"] if first.item["id"] not in archived else second.item["id"]
    assert app.store.memory.get(survivor)["status"] == "active"
    lost = next(iter(archived))
    row = app.store.memory.get(lost)
    assert row["status"] == "archived" and row["value"]                       # still readable
    assert recall.stats()["consolidations"] >= 1


def test_expiry_archives_old_episodes_rather_than_deleting_them(app_factory):
    app = app_factory()
    recall = app.recall
    episode = recall.record_episode("an old episode")
    with app.store.write() as db:
        db.execute("UPDATE memory_items SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?",
                   (episode.item["id"],))
    report = recall.expire(episode_max_age_days=30)
    assert report["archived_episodes"] == 1
    assert app.store.memory.get(episode.item["id"])["status"] == "archived"


def test_forget_removes_values_and_embeddings(app_factory):
    app = app_factory()
    recall = _recall(app)
    write = recall.remember("the gate code is 4471", key="gate", category="access",
                            sensitivity="sensitive")
    recall._maybe_embed(write.item["id"], "gate code")
    assert recall.embedding_info(write.item["id"]) is not None
    recall.forget(write.item["id"], reason="owner request")
    history = app.store.memory.history(write.item["id"])
    assert history and all(h["status"] == "forgotten" for h in history)
    assert all("4471" not in h["value"] for h in history)
    assert recall.embedding_info(write.item["id"]) is None
    assert recall.retrieve(RetrievalQuery("gate code")).hits == []


def test_project_isolation_and_privacy_bounds(app_factory):
    app = app_factory()
    recall = app.recall
    project = app.store.add_project("Alpha", "release work")
    other = app.store.add_project("Beta", "growth work")
    recall.remember("alpha uses postgres", key="stack", category="tech", project_id=project["id"])
    recall.remember("beta uses sqlite", key="stack_beta", category="tech", project_id=other["id"])
    recall.remember("token rotation notes for the deploy bot", key="token_notes", category="ops",
                    sensitivity="sensitive")
    alpha = recall.retrieve(RetrievalQuery("uses", project_id=project["id"], limit=5))
    values = [h.item["value"] for h in alpha.hits]
    assert any("postgres" in v for v in values)
    assert not any("sqlite" in v for v in values)
    safe = recall.retrieve(RetrievalQuery("token rotation", max_sensitivity="normal"))
    assert not any("token rotation notes" in h.item["value"] for h in safe.hits)


def test_memory_survives_restart_with_links_and_entities(app_factory, tmp_path):
    app = app_factory()
    recall = app.recall
    first = recall.remember("Project Atlas uses the Falcon deploy script", key="atlas_deploy",
                            category="projects")
    second = recall.remember("Falcon requires a two-person approval", key="falcon_approval",
                             category="ops")
    recall.link(first.item["id"], second.item["id"], "requires")
    home, workspace = app.settings.home, app.settings.workspace
    app.close()

    with Jarvis(make_settings(tmp_path, home=home, workspace=workspace)) as reopened:
        restored = reopened.recall
        item = restored.inspect(first.item["id"])
        assert item["item"]["value"].startswith("Project Atlas")
        assert item["related"] and item["related"][0]["id"] == second.item["id"]
        assert item["entities"]
        assert reopened.recall.retrieve(RetrievalQuery("Falcon approval")).hits


def test_concurrent_writers_do_not_corrupt_the_memory_store(app_factory):
    app = app_factory()
    errors: list[Exception] = []

    def worker(index: int) -> None:
        try:
            for round_ in range(5):
                app.recall.remember(f"worker {index} round {round_} fact", key=f"w{index}-{round_}",
                                    category="concurrency")
        except Exception as exc:  # noqa: BLE001 - collected for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not errors
    items = app.store.memory.list(status="active", limit=200, category="concurrency")
    assert len(items) == 20
    for item in items:
        assert item["importance"] is not None


def test_brief_and_context_use_memory_to_continue_work(app_factory):
    app = app_factory()
    app.recall.record_project("Alpha", "release planned for Friday; waiting on QA sign-off")
    app.recall.remember("QA sign-off comes from Priya", key="qa_owner", category="ops",
                        kind=MemoryKind.FACT.value, source="user", importance=0.8)
    app.recall.record_episode("Reviewed the release checklist", session_id="s1")
    brief = app.recall.brief()
    assert "Alpha" in brief["text"] and brief["counts"]["projects"] == 1
    assert "QA" in str(brief["sections"]["recent"]) or "QA" in str(brief["sections"]["projects"])

    assembled = app.pipeline.assembler.assemble("what is the alpha release status?", budget=4000,
                                               persist=False)
    memory = next((s for s in assembled.sections if s.name == "memory"), None)
    assert memory and "Alpha" in memory.text
    assert "relevance" in memory.text


def test_pipeline_writes_episodes_and_procedures_with_links(app_factory):
    app = app_factory()
    result = app.think("search my memory for the deploy notes")
    assert result["memory_writes"] >= 1
    episodes = app.store.memory.list(status="active", limit=50, category="episodes")
    assert episodes and "Request:" in episodes[0]["value"]
    if result["verification"].get("state") == "verified":
        procedures = app.store.memory.list(status="active", limit=50, category="procedures")
        assert procedures and "successful approach" in procedures[0]["value"]
        links = app.recall.related(episodes[0]["id"])
        assert any(link["relation"] == "used_procedure" for link in links)


def test_transparency_surfaces_provenance_and_stats(app_factory):
    app = app_factory()
    app.recall.remember("the offsite is in Kochi", key="offsite", category="travel",
                        source="user", importance=0.7)
    item = app.store.memory.find_active_by_key("offsite")[0]
    inspection = app.recall.inspect(item["id"])
    assert inspection["item"]["source"] == "user"
    assert inspection["entities"]
    assert inspection["embedding"] is None or inspection["embedding"]["model"]
    stats = app.recall.stats()
    assert stats["by_kind"]["fact"] >= 1 and "by_status" in stats


def test_embedding_backend_selection_is_explicit(settings_factory):
    assert build_embeddings(settings_factory()) is None
    assert isinstance(build_embeddings(settings_factory(embeddings="hash")), HashEmbedding)
    backend = build_embeddings(settings_factory(embeddings="ollama:embeddinggemma"))
    assert backend is not None and backend.name.startswith("ollama:")
    with pytest.raises(ValueError):
        build_embeddings(settings_factory(embeddings="magic"))


def test_cosine_and_hash_vectors_are_deterministic():
    backend = HashEmbedding()
    a, b = backend.embed(["scheduler interval policy", "scheduler interval rules"])
    c = backend.embed(["banana smoothie recipe"])[0]
    assert a == backend.embed(["scheduler interval policy"])[0]
    assert cosine(a, b) > cosine(a, c)
