"""Contextual-memory evaluation (Mission 005).

Twelve fixed scenarios, each against a fresh, real JARVIS home (real SQLite, real
erasure path, real embedding backend, real threads). Metrics are computed from
what the database and retrieval actually returned.

Run: ``jarvis eval memory`` (optionally ``--out report.json``).
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import tracemalloc
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .contracts import MemoryKind
from .core import Jarvis
from .recall import (HashEmbedding, RecallService, RetrievalQuery, cosine)
from .util import to_iso, utc_now

REAL = "real"
SIMULATED_EMBEDDING = "lexical_embedding"


def _settings(base: Path, index: int, *, embeddings: str = "") -> Settings:
    home = base / f"home{index}"
    workspace = base / f"workspace{index}"
    workspace.mkdir(parents=True, exist_ok=True)
    return Settings(home=home, workspace=workspace, network_enabled=False, gemini_api_key="",
                    gemini_model="none", host="127.0.0.1", port=8765, log_level="CRITICAL",
                    embeddings=embeddings)


@dataclass
class Metric:
    name: str
    value: float
    detail: str = ""


def _kinds(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    episode = recall.record_episode("Reviewed the deploy checklist")
    procedure = recall.record_procedure("deploy", ["workspace.find", "workspace.read"],
                                       trigger="check the deploy files")
    project = recall.record_project("Alpha", "release planned for Friday")
    semantic = recall.remember("deploys happen on Fridays", key="deploy_day", category="ops",
                               kind=MemoryKind.SEMANTIC.value, source="user")
    kinds = {row["kind"] for row in app.store.memory.list(status="active", limit=50)}
    passed = {"episodic", "procedure", "project", "semantic"} <= kinds
    return {"passed": passed, "kinds": sorted(kinds),
            "detail": "episodic/semantic/procedure/project memories are distinct and retrievable",
            "metrics": [Metric("kind_coverage", 4 / 4 if passed else len(kinds & {"episodic", "procedure", "project", "semantic"}) / 4)]}


def _recall_quality(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    corpus = [
        ("The deploy window is Friday 18:00 and needs QA sign-off", "deploy_window", "ops"),
        ("The release train for Alpha leaves on Monday", "release_train", "projects"),
        ("Priya owns QA sign-off for the deploy checklist", "qa_owner", "ops"),
        ("Lunch with the team is on Thursday", "lunch", "personal"),
        ("The scheduler interval is 15 seconds", "scheduler_interval", "config"),
    ]
    for value, key, category in corpus:
        recall.remember(value, key=key, category=category)
    queries = [("when is the deploy window", "deploy_window"),
               ("who owns QA sign-off", "qa_owner"),
               ("Alpha release train", "release_train"),
               ("scheduler interval seconds", "scheduler_interval")]
    at1 = at3 = hits = 0
    for text, expected in queries:
        result = recall.retrieve(RetrievalQuery(text, limit=5, strategy="lexical"))
        keys = [h.item["key"] for h in result.hits]
        if keys and keys[0] == expected:
            at1 += 1
        if expected in keys[:3]:
            at3 += 1
        if expected in keys:
            hits += 1
    total = len(queries)
    metrics = [Metric("recall_at_1", at1 / total), Metric("recall_at_3", at3 / total),
               Metric("precision_at_3", hits / (total * 3))]
    passed = at3 == total and at1 >= total - 1
    return {"passed": passed, "recall_at_1": at1 / total, "recall_at_3": at3 / total,
            "detail": f"ranked retrieval: recall@1={at1}/{total}, recall@3={at3}/{total}",
            "metrics": metrics}


def _contradiction(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    user = recall.remember("the server is in Frankfurt", key="server_region", category="infra",
                           source="user")
    model = recall.remember("the server is in Dublin", key="server_region", category="infra",
                            source="model")
    conflicts = app.store.memory.open_conflicts(10)
    detected = bool(conflicts) and app.store.memory.get(user.item["id"])["status"] == "active"
    resolved = None
    if conflicts:
        resolved = app.store.memory.resolve_conflict(conflicts[0]["id"], keep_id=user.item["id"],
                                                     reason="owner confirmed Frankfurt")
    after = app.store.memory.get(model.item["id"])["status"] if conflicts else None
    passed = detected and resolved is not None and after in {"retracted", "superseded"}
    return {"passed": passed, "conflicts": len(conflicts), "model_status_after": after,
            "detail": "cross-source disagreement surfaced, then resolved with a recorded reason",
            "metrics": [Metric("contradiction_detected", float(detected)),
                        Metric("contradiction_resolved", float(after in {"retracted", "superseded"}))]}


def _correction(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    original = recall.remember("the backup runs at 02:00", key="backup_time", category="ops")
    fixed = app.store.memory.correct(original.item["id"], "the backup runs at 03:00",
                                     reason="owner correction")
    old = app.store.memory.get(original.item["id"])
    history = app.store.memory.history(fixed.item["id"])
    passed = old["status"] == "superseded" and old["superseded_by_id"] == fixed.item["id"] \
        and len(history) >= 2 and old["value"] != fixed.item["value"]
    return {"passed": passed, "chain_length": len(history),
            "detail": "correction supersedes and keeps the previous value in history",
            "metrics": [Metric("correction_integrity", float(passed))]}


def _persistence(base: Path, index: int) -> dict[str, Any]:
    settings = _settings(base, index)
    with Jarvis(settings) as app:
        first = app.recall.remember("Atlas uses the Falcon deploy script", key="atlas_deploy",
                                    category="projects")
        second = app.recall.remember("Falcon needs two approvals", key="falcon_approval",
                                     category="ops")
        app.recall.link(first.item["id"], second.item["id"], "requires")
        ids = (first.item["id"], second.item["id"])
    with Jarvis(settings) as reopened:
        inspection = reopened.recall.inspect(ids[0])
        retrieved = reopened.recall.retrieve(RetrievalQuery("Falcon approvals"))
        passed = (inspection["item"]["value"].startswith("Atlas")
                  and any(link["id"] == ids[1] for link in inspection["related"])
                  and bool(inspection["entities"]) and bool(retrieved.hits))
    return {"passed": passed, "links_restored": len(inspection["related"]),
            "detail": "values, links, entities and retrieval survive a full restart",
            "metrics": [Metric("persistence", float(passed))]}


def _isolation(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    alpha = app.store.add_project("Alpha", "release")
    beta = app.store.add_project("Beta", "growth")
    recall.remember("alpha runs on postgres", key="alpha_stack", category="tech",
                    project_id=alpha["id"])
    recall.remember("beta runs on sqlite", key="beta_stack", category="tech",
                    project_id=beta["id"])
    result = recall.retrieve(RetrievalQuery("runs on", project_id=alpha["id"], limit=10))
    values = [h.item["value"] for h in result.hits]
    leaked = [v for v in values if "sqlite" in v]
    passed = bool(values) and not leaked
    return {"passed": passed, "leaked": leaked, "returned": len(values),
            "detail": "project-scoped retrieval never returns another project's memories",
            "metrics": [Metric("project_isolation", float(passed))]}


def _privacy(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    recall.remember("therapy appointment on Tuesday", key="therapy", category="health",
                    sensitivity="sensitive")
    recall.remember("lunch is at noon", key="lunch", category="personal")
    normal = recall.retrieve(RetrievalQuery("appointment", max_sensitivity="normal", limit=10))
    broad = recall.retrieve(RetrievalQuery("appointment", max_sensitivity="sensitive", limit=10))
    leaked = [h.item["value"] for h in normal.hits if "therapy" in h.item["value"]]
    passed = not leaked and any("therapy" in h.item["value"] for h in broad.hits)
    return {"passed": passed, "leaked": leaked,
            "detail": "sensitive memories are withheld from normal-scope retrieval",
            "metrics": [Metric("privacy_filter", float(passed))]}


def _deletion(base: Path, index: int, settings: Settings) -> dict[str, Any]:
    marker = "ERASE-ME-5881"
    settings = _settings(base, index, embeddings="hash")   # so an embedding exists to erase
    with Jarvis(settings) as app:
        write = app.recall.remember(f"the safe combination marker is {marker}", key="safe_marker",
                                    category="access", sensitivity="sensitive")
        app.recall._maybe_embed(write.item["id"], marker)
        assert app.recall.embedding_info(write.item["id"]) is not None
        report = app.recall.forget(write.item["id"], reason="evaluation deletion")
        history = app.store.memory.history(write.item["id"])
        embeddings_left = app.recall.embedding_info(write.item["id"])
        retrieval = app.recall.retrieve(RetrievalQuery(marker, limit=5))
        home_db = settings.home / "jarvis.sqlite3"
    app.close()
    raw = home_db.read_bytes()
    # `with sqlite3.connect(...)` commits but does not close; the handle is then left to the
    # garbage collector, which Python 3.13 reports as a ResourceWarning (found in CI).
    with closing(sqlite3.connect(home_db)) as db:
        rows = db.execute("SELECT value FROM memory_items WHERE id=?", (write.item["id"],)).fetchall()
    passed = (all(h["status"] == "forgotten" for h in history) and embeddings_left is None
              and not retrieval.hits and marker.encode() not in raw
              and all(marker not in (row[0] or "") for row in rows))
    return {"passed": passed, "forgotten_ids": len(report.get("forgotten_ids", [])),
            "marker_in_db_file": marker.encode() in raw,
            "detail": "erasure removes value, derived retrieval and stored embedding",
            "metrics": [Metric("deletion_effective", float(passed))]}


def _consolidation(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    first = recall.remember("weekly report goes out Monday", key="report_day", category="ops")
    second = recall.remember("weekly report goes out Monday", key="report_day_2", category="ops")
    report = recall.consolidate()
    archived_ids = {e["archived"] for e in report["archived"]}
    survivor = first.item["id"] if first.item["id"] not in archived_ids else second.item["id"]
    archived_row = app.store.memory.get(next(iter(archived_ids))) if archived_ids else None
    passed = (bool(archived_ids) and app.store.memory.get(survivor)["status"] == "active"
              and archived_row is not None and archived_row["status"] == "archived"
              and recall.stats()["consolidations"] >= 1)
    return {"passed": passed, "archived": len(archived_ids),
            "detail": "duplicates archived (not deleted) and consolidation recorded",
            "metrics": [Metric("dedupe_effective", float(passed))]}


def _usefulness(app: Jarvis) -> dict[str, Any]:
    app.recall.remember("the deploy window is Friday 18:00", key="deploy_window", category="ops",
                        importance=0.9)
    assembled = app.pipeline.assembler.assemble("when is the deploy window?", budget=4000,
                                               persist=False)
    memory = next((s for s in assembled.sections if s.name == "memory"), None)
    text = memory.text if memory else ""
    result = app.pipeline.handle("when is the deploy window?")
    analysis = app.pipeline.analyzer.analyze("what did we decide about the deploy window?")
    signals = {signal.name for signal in analysis.signals}
    brief = app.recall.brief()
    passed = ("Friday 18:00" in text and result.status in {"completed", "needs_input"}
              and "memory" in assembled.names() and "memory_store" in signals
              and brief["text"] != "No prior context is stored.")
    return {"passed": passed, "context_has_fact": "Friday 18:00" in text,
            "pipeline_memory_writes": result.memory_writes,
            "detail": "stored memory reaches context assembly, intent signals and briefs",
            "metrics": [Metric("usefulness", float(passed))]}


def _embedding_optional(base: Path, index: int) -> dict[str, Any]:
    settings_plain = _settings(base, index, embeddings="")
    settings_hash = _settings(base, index + 100, embeddings="hash")
    with Jarvis(settings_plain) as plain:
        plain.recall.remember("scheduler interval is 15 seconds", key="interval", category="config")
        without = plain.recall.retrieve(RetrievalQuery("scheduler interval", limit=3))
        backend_plain = plain.recall.stats()["embedding_backend"]
    with Jarvis(settings_hash) as embedded:
        embedded.recall.remember("scheduler interval is 15 seconds", key="interval", category="config")
        embedded.recall.remember("release train leaves Monday", key="train", category="projects")
        with_vec = embedded.recall.retrieve(RetrievalQuery("scheduler interval", limit=3))
        backend_hash = embedded.recall.stats()["embedding_backend"]
        stored = embedded.recall.stats()["embeddings"]
    passed = (bool(without.hits) and without.embedding is None and backend_plain is None
              and backend_hash is not None and backend_hash["kind"] == "lexical-feature-hashing"
              and stored >= 1 and with_vec.hits[0].item["key"] == "interval")
    return {"passed": passed, "stored_vectors": stored,
            "detail": "retrieval works without embeddings; the lexical hash backend is labelled",
            "metrics": [Metric("embedding_optional", float(passed))]}


def _concurrency(app: Jarvis) -> dict[str, Any]:
    errors: list[str] = []

    def worker(index: int) -> None:
        try:
            for round_ in range(5):
                app.recall.remember(f"worker {index} fact {round_}", key=f"w{index}-{round_}",
                                    category="concurrency")
        except Exception as exc:  # noqa: BLE001 - collected, not swallowed
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    items = app.store.memory.list(status="active", limit=200, category="concurrency")
    passed = not errors and len(items) == 20
    return {"passed": passed, "errors": errors, "items": len(items),
            "detail": "four concurrent writers produced 20 intact memories",
            "metrics": [Metric("concurrency_integrity", float(passed))]}


def _relevance_honesty(app: Jarvis) -> dict[str, Any]:
    recall = app.recall
    recall.remember("the deploy window is Friday", key="deploy_window", category="ops")
    off_topic = recall.retrieve(RetrievalQuery("banana smoothie recipe", limit=5, strategy="lexical"))
    relevant = recall.retrieve(RetrievalQuery("deploy window", limit=5, strategy="lexical"))
    passed = (not off_topic.hits) and bool(relevant.hits) \
        and relevant.hits[0].components["lexical"] > 0
    return {"passed": passed, "off_topic_hits": len(off_topic.hits),
            "detail": "an unrelated query returns nothing instead of a near-random match",
            "metrics": [Metric("relevance_honesty", float(passed))]}


SCENARIOS: list[tuple[str, str, str, str, Callable[..., dict[str, Any]]]] = [
    ("memory_kinds", "lifecycle", "Episodic, semantic, procedural and project kinds", REAL, _kinds),
    ("ranked_recall", "retrieval", "Recall@1/@3 over a known corpus", REAL, _recall_quality),
    ("relevance_honesty", "retrieval", "Unrelated queries return nothing", REAL, _relevance_honesty),
    ("contradiction", "integrity", "Cross-source contradiction detected and resolved", REAL, _contradiction),
    ("correction", "integrity", "Correction supersedes and keeps history", REAL, _correction),
    ("persistence", "persistence", "Values, links and entities survive restart", REAL, _persistence),
    ("project_isolation", "isolation", "No cross-project leakage", REAL, _isolation),
    ("privacy", "privacy", "Sensitive memories withheld at normal scope", REAL, _privacy),
    ("deletion", "deletion", "Forget erases value, retrieval and embedding", REAL, _deletion),
    ("consolidation", "lifecycle", "Duplicates archived, history kept", REAL, _consolidation),
    ("usefulness", "integration", "Memory reaches context, intent and briefs", REAL, _usefulness),
    ("embeddings", "embedding", "Works without embeddings; hash backend labelled", SIMULATED_EMBEDDING,
     _embedding_optional),
    ("concurrency", "integrity", "Concurrent writers do not corrupt memory", REAL, _concurrency),
]


def run_memory_eval() -> dict[str, Any]:
    started = time.monotonic()
    tracemalloc.start()
    results: list[dict[str, Any]] = []
    metrics_all: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="jarvis-memory-eval-") as base_dir:
        base = Path(base_dir)
        for index, (sid, family, title, execution, fn) in enumerate(SCENARIOS):
            settings = _settings(base, index)
            scenario_started = time.monotonic()
            app = None
            try:
                if sid in {"persistence", "deletion", "embeddings"}:
                    if sid == "deletion":
                        observation = fn(base, index, settings)
                    else:
                        observation = fn(base, index)
                    app = None
                else:
                    app = Jarvis(settings)
                    observation = fn(app)
            except Exception as exc:  # noqa: BLE001 - reported, never hidden
                observation = {"passed": False, "detail": f"{type(exc).__name__}: {exc}"}
            finally:
                if app is not None:
                    app.close()
            metrics_all.extend(observation.get("metrics", []))
            results.append({"id": sid, "family": family, "title": title, "execution": execution,
                            "passed": bool(observation.get("passed")),
                            "duration_ms": round((time.monotonic() - scenario_started) * 1000, 1),
                            "detail": str(observation.get("detail", "")),
                            "observations": {k: v for k, v in observation.items()
                                             if k not in {"passed", "detail", "metrics"}}})
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    metric_values: dict[str, list[float]] = {}
    for metric in metrics_all:
        metric_values.setdefault(metric.name, []).append(metric.value)
    metrics = {
        "scenarios": total, "passed": passed, "pass_rate": round(passed / total, 4),
        "real_executions": sum(1 for r in results if r["execution"] == REAL),
        "simulated_executions": sum(1 for r in results if r["execution"] != REAL),
        "mean_ms": round(sum(r["duration_ms"] for r in results) / total, 1),
        "total_ms": round((time.monotonic() - started) * 1000, 1),
        "peak_rss_mb": round(peak / (1024 * 1024), 1),
    }
    for name, values in sorted(metric_values.items()):
        metrics[name] = round(sum(values) / len(values), 4)
    return {"suite": "memory_v1", "generated_at": to_iso(utc_now()), "metrics": metrics,
            "scenarios": results, "peak_traced_bytes": current}


def write_report(report: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
