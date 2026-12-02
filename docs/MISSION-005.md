# Mission 005 — Persistent contextual memory

**Date:** 2026-11-26 · **Version:** `0.5.0` · **Schema:** 7 · **Branch:** `arena/0680961f-jarvis`
**Base commit:** `3cdf80a` lineage (Mission 004 tip)

Mission 005 turns the memory table into a working cognitive memory: five kinds with lifecycles,
retrieval that combines lexical relevance, recency, importance, entities, project scope and
optional local embeddings, consolidation without silent overwrite, provenance for every value, and
real influence on conversation — references, planning, context, project continuation and answers.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| Local test suite | **555 passed** (`test_recall.py` 17, `test_memory_eval.py` 2, `test_memory_api.py` 4 added) |
| Evaluation | `jarvis eval memory` → **13/13** scenarios (12 real, 1 `lexical_embedding`) |
| Recall@1 / Recall@3 | 1.0 / 1.0 over a known corpus |
| Precision@3 | 0.333 (honest: small corpus, ties broken by recency/importance) |
| Contradiction / correction | 1.0 / 1.0 — corrections supersede, history retained, nothing overwritten in place |
| Project isolation | 1.0 — no cross-project leakage in the scenario set |
| Privacy ceiling | 1.0 — sensitive memories withheld at normal scope |
| Deletion | 1.0 — value, retrieval row and embedding erased; tombstone event kept |
| Persistence / consolidation / concurrency | 1.0 / 1.0 / 1.0 |
| Mean latency | 99 ms per scenario (eval, this machine) |
| Schema | 7 (`memory_links`, `memory_entities`, `memory_embeddings`, `memory_consolidations`, importance/archived/dedupe columns) |

---

## 2. What was built

### 2.1 Memory kinds and lifecycle (`recall.py`)
* **Episodic** — what happened (`record_episode`), with session and objective provenance.
* **Semantic** — what is generally true, with key, category, confidence and epistemic status.
* **Procedural** — `record_procedure(name, steps, trigger)`: how a task was done successfully;
  written by the pipeline after a verified plan.
* **Project** — `record_project(name, summary)`: where a body of work stands; drives briefs.
* **Preference** — `record_preference`-style semantics via `kind=preference`, consumed by intent.

Lifecycle: create → classify → persist → retrieve → update (supersede, never overwrite) →
consolidate/dedupe → expire → archive → forget. Every transition is an event; every value keeps
its source, session, objective and confidence.

### 2.2 Retrieval
`RecallService.retrieve(RetrievalQuery)` combines lexical overlap (FTS5 when available, a real
linear scan otherwise), recency decay, importance, entity match, project filter and optional
embeddings. Strategies: `hybrid`, `lexical`, `recent`, `important`, `entity`. **Embeddings are
optional**: `HashEmbedding` is lexical feature hashing and is labelled `lexical_embedding`
everywhere it appears (`embedding_info()` returns `None` with no backend rather than pretending).
An Ollama embedding endpoint is used only when genuinely reachable.

Project filtering and the sensitivity ceiling are applied **during scoring, before ranking** —
a sensitive memory cannot leak by being ranked first and filtered later.

### 2.3 Integrity
* **Contradiction detection** between sources on the same key/category, recorded as conflict rows.
* **Correction** supersedes the previous value and keeps the chain; nothing is silently overwritten.
* **Consolidation** archives duplicates/superseded material with a `memory_consolidations` record;
  dry-run available.
* **Forget** erases the value, the retrieval row and the embedding, keeps the tombstone event, and
  requires a reason at the API layer (`reason_required`).

### 2.4 Influence on behaviour
Memory is not a side ledger:
* **References** — "continue that", "the other one", "the usual" resolve through objectives,
  projects and preferences held in memory.
* **Intent** — preferences and unfinished objectives are signals with weights.
* **Context** — briefs and relevant memories are budgeted sections with provenance.
* **Planning** — project briefs and procedures inform tool selection and plan steps.
* **Execution** — the pipeline writes episodic records of every run and procedural summaries of
  verified plans.
* **Responses** — answers cite what memory contributed rather than hiding it.

### 2.5 Transparency
* CLI: `jarvis memory list|inspect|related|brief|consolidate|stats`.
* API: `GET /v1/memory/{items,brief,stats}`, `GET /v1/memory/items/<id>[/related]`,
  `POST /v1/memory/{consolidate,forget}` — scoped (`memory.read` / `memory.write`).
* Capabilities: `memory.brief`, `memory.inspect`, `memory.related`, `memory.consolidate`.

### 2.6 Evaluation (`memory_eval.py`, `jarvis eval memory`)
13 scenarios, each on a fresh real home (real SQLite, real erasure, real threads):
kinds, ranked recall, relevance honesty (off-topic queries return nothing), contradiction,
correction, persistence across restart, project isolation, privacy, deletion, consolidation,
usefulness (memory reaches context/intent/briefs), embedding-optional behaviour (labelled
`lexical_embedding`) and concurrent writers. Report: `memory_v1`.

---

## 3. Verified

* `pytest -o addopts="" -q` → 555 passed; the memory eval test asserts 13/13 and the failure list.
* `jarvis eval memory` → 13/13 with the metrics above.
* Values, links and entities survive restart; forgetting erases the embedding too.
* A normal-scope query never returns a sensitive item (enforced in scoring).
* Four concurrent writers produced 20 intact memories with no lost updates.

## 4. Not implemented / limits

* Precision@3 is 0.333 on a five-item corpus: the metric is honest but the corpus is small; it is
  not a claim about production precision.
* The hash embedding is lexical, not semantic. A real embedding model is used only via a reachable
  Ollama endpoint; without it, retrieval quality is lexical.
* No cross-device memory replication; memory is per-home SQLite.
* No automatic forgetting policy beyond explicit expire/archive calls and the episode age sweep.

## 5. Security

* Sensitivity ceiling enforced before ranking; `forget` demands a recorded reason over the API.
* Memory values are untrusted input and are fenced when placed in model context.
* Secrets are redacted before storage; credential-like values are rejected by the tool layer.
