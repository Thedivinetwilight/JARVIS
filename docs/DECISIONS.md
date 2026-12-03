# Architectural decision records

Format per decision: question · context/requirements · alternatives · evidence ·
decision and reasons · trade-offs · migration · tests · revisit when.

---

## ADR-0001 — Build on Core v0.2 (PR #1) instead of starting fresh
- **Question:** what is the "existing implementation" to develop?
- **Context:** `main` contains only a README; the code lives in draft PR #1
  (`feat/jarvis-core-v0.2`). Its CI never ran (billing block). Checkpoint `81c2e8b` does
  not exist.
- **Alternatives:** (a) start from `main`; (b) cherry-pick; (c) fast-forward the session
  branch to the PR head.
- **Evidence:** the PR's 14 tests pass locally; its safety design is sound; defects are
  fixable in place (AUDIT.md).
- **Decision:** (c). Preserves the author's commits, SHAs and history; all new work is
  layered on top.
- **Trade-offs:** the session branch now contains PR #1's commits. Merging this work also
  merges PR #1 (or PR #1 can be closed as superseded).
- **Revisit when:** never for this milestone.

## ADR-0002 — Keep a standard-library-only runtime
- **Question:** adopt FastAPI/pydantic/React (earlier proposal) or keep stdlib?
- **Context:** v0.2 deliberately targets Android/Termux. Compiled dependencies such as
  `pydantic-core` need a Rust toolchain on Termux. One local user; loopback API.
- **Alternatives:** FastAPI + pydantic + uvicorn; Flask; stdlib `http.server` + dataclasses.
- **Decision:** stdlib. Typed contracts use frozen dataclasses with validation
  (`contracts.py`); HTTP stays on `http.server`; pytest is a dev-only dependency.
- **Trade-offs:** no automatic OpenAPI schema; no WebSockets (streaming) yet; more
  hand-written validation.
- **Migration:** a future `[server]` extra can add an ASGI adapter that calls the same
  `Jarvis` API without touching the kernel.
- **Revisit when:** a browser UI needs streaming/WebSockets, or the Termux target is dropped.

## ADR-0003 — One SQLite database, versioned migrations, unified event log
- **Question:** is the v0.2 persistence layer sound, and how should it evolve?
- **Context:** SQLite WAL is appropriate for a local-first single user. Missing:
  versioning, history, atomic audit (AUDIT D2, D3, D7, D8).
- **Alternatives:** add a second database (vector/graph); JSON files; keep SQLite.
- **Decision:** keep one SQLite file. `PRAGMA user_version` migrations; backup before
  migrating; each migration transactional; refuse newer schemas. Merge `audit` into an
  append-only `events` table (one experience log serving audit + episodic memory).
- **Trade-offs:** single-writer concurrency (fine for one user); FTS5 dependency (with
  fallback).
- **Migration:** v0.2 rows are copied with row-count verification; v0.2 Python methods
  (`audit`, `recent_audit`, `remember`, `search_memories`, …) keep working.
- **Tests:** acceptance 13; `test_migrations.py`.
- **Revisit when:** multi-device sync or multi-user access is required.

## ADR-0004 — Deterministic interpreter and appraisal first; models are optional
- **Question:** should a language model interpret every input?
- **Context:** the companion must work offline and reproducibly; writes must not depend
  on stochastic parsing; Termux devices may have no local model.
- **Alternatives:** LLM function-calling for everything; rules only; rules + optional model.
- **Decision:** `rules-v1` interpreter and `affect-rules-v1` appraisal produce
  interpretations with confidence labels; a configured model drafts free-form answers and
  may *propose* actions, which the kernel journals for approval.
- **Trade-offs:** limited language coverage (English, simple grammar); chat without a
  model is minimal.
- **Revisit when:** a model-assisted interpreter beats `rules-v1` on a fixed intent
  fixture without lowering write precision.

## ADR-0005 — Memory: supersession, provenance, epistemic status, lexical retrieval
- **Question:** how to store, correct and retrieve memories without losing history or
  promoting guesses to facts?
- **Evidence:** EXP-001 (v0.2 Recall@5 0.033 → FTS5 0.933 on retrieval_v1); bi-temporal
  invalidation in Zep/Graphiti; ADD/UPDATE/DELETE/NOOP vocabulary in Mem0; recency +
  relevance scoring in Generative Agents (RESEARCH.md).
- **Alternatives:** overwrite (v0.2); LLM-chosen update ops (Mem0); delete contradicted
  memories; embeddings + vector DB now.
- **Decision:** versioned rows with supersession chains and validity intervals;
  deterministic ADD/NOOP/SUPERSEDE/CONFLICT by key and source class; evidence-gated status
  promotion; FTS5/BM25 retrieval with a documented blended score and a LIKE fallback.
  Contradicted memories are never deleted, only superseded or flagged.
- **Trade-offs:** paraphrase recall is poor (≈0/3 genuine on the fixture); keyed
  contradiction detection only covers "X is Y" statements.
- **Revisit when:** EXP-002 shows semantic retrieval improves Recall@5 on paraphrase
  queries without regressions and with acceptable on-device cost.

## ADR-0006 — Write-ahead operation journal with deadline-based recovery
- **Question:** how to avoid assuming interrupted actions succeeded, and prevent unsafe
  duplicates?
- **Evidence:** Stripe idempotency semantics; LangGraph's lesson that resumed nodes
  re-run side effects unless results are persisted (RESEARCH.md).
- **Alternatives:** log-after-execution; pid-liveness probing; no journal.
- **Decision:** commit a `started` row before the handler runs; on startup mark rows
  older than `timeout + 30 s` from other runtimes `interrupted`; never auto-retry; replay
  recorded outcomes for reused idempotency keys; reject key reuse with different args.
  `os.kill(pid, 0)` was rejected because on Windows it terminates processes.
- **Tests:** acceptance 6 (real SIGKILL), 7; `test_tools_policy.py`.
- **Revisit when:** long-running jobs need heartbeats or out-of-process runners.

## ADR-0007 — Policy as a pure function; autonomy levels; approvals
- **Question:** how are permissions enforced independently of model text?
- **Decision:** `Policy.decide(risk, origin, requires_approval, approved, level, config)`
  — no model output or affect input (signature is tested). Model/kernel-originated writes
  become proposals; irreversible capabilities (e.g. `memory.forget`) always need approval;
  levels 4–5 are rejected by configuration. Model-proposed reads are journaled, not run,
  unless the caller explicitly allows read execution (v0.2 rule preserved for the API).
- **Revisit when:** standing grants (scoped, expiring permissions) are implemented.

## ADR-0008 — Provider interface and data locality
- **Decision:** `generate(ModelRequest) -> ModelResponse` with classified errors.
  Gemini moves the key to the `x-goog-api-key` header (Google's documented method).
  New `OpenAICompatibleProvider` targets local servers (Ollama/llama.cpp/vLLM). Endpoints
  off loopback are *remote* and require `JARVIS_NETWORK_ENABLED=true`; plain http is only
  allowed to loopback; remote models never receive personal or sensitive memories unless
  explicitly allowed. `JARVIS_PROVIDER=auto` preserves v0.2's selection.
- **Revisit when:** streaming, tool-calling APIs or multiple simultaneous models are needed.

## ADR-0009 — Emotional appraisal scope and safeguards
- **Decision:** a bounded rules-based appraisal that distinguishes stated, stated-absent
  and inferred signals; inferred readings are never asserted; appraisals are sensitive
  with 30-day default retention; affect may change tone/verbosity/suggestions only; a
  wellbeing guard removes dependency-inducing model text.
- **Alternatives:** a trained emotion classifier (rejected: no dataset/evaluation;
  privacy risk); no appraisal (rejected: core requirement).
- **Revisit when:** an evaluation set of conversations with appropriateness criteria exists.

## ADR-0010 — Evidence-based completion
- **Decision:** a task is done only with `user_confirmation` (actor = user) or
  `operation_verified` (journal row succeeded and verified = 1, checked in the database).
  Goals complete automatically when every non-cancelled task is done, citing the task
  completion events; reopening a task reopens the goal. v0.2 tasks already marked done
  are labelled `legacy_unverified`.
- **Tests:** acceptance 5, 7, 11; `test_goals.py`.

## ADR-0011 — Erasure policy for `forget` (pre-release audit, 2026-10-17)
- **Question:** when the user forgets a memory, which representations are deleted,
  redacted or retained, and what can honestly be guaranteed?
- **Evidence:** the pre-release audit (PRE_RELEASE_AUDIT.md §3–4) found that the original
  `forget` erased the memory rows, source utterance and FTS entry, but left copies in journal
  results/arguments, replies that quoted it, recall questions and forget requests (and their
  FTS entries), session summaries, migrated v0.2 audit targets, and — on SQLite builds without
  compile-time `secure_delete` — free pages of the dropped v0.2 tables. SQLite: `secure_delete`
  zero-fills freed content; FTS5 deletes leave tokens in old segments until merged; FTS5
  `secure-delete` needs ≥ 3.42.
- **Alternatives:** delete rows outright (rejected: breaks history, ids and the audit trail);
  keep v0.1 behaviour and document it (rejected: the content stayed recoverable); wipe every
  turn that mentions any word of the memory (rejected: deletes unrelated parts of the person's
  own history on a keyword match); VACUUM after every forget (rejected: rewrites the whole file,
  slow on phones, and `secure_delete` already overwrites freed content).
- **Decision:** `jarvis/erasure.py`, applied in the forget transaction: tombstone every version;
  erase linked turns (source, replies that used or quoted it, the user's turns about it); strip
  content fields from linked events and journal rows; cancel pending proposals that target it;
  scrub derived copies by verbatim match (multi-word values/keys as phrases; single words only
  as a JSON content field or an exact event target, never as a bare substring; a user turn only
  when it repeats a full value of ≥ 3 words and ≥ 12 characters); merge FTS segments; then
  truncate the WAL with a bounded wait. The journal
  stores content-free result summaries from the start. The report states what remains:
  - remaining mentions in the user's own words, verbatim or sharing ≥ 2 distinctive words,
    with their event ids (the reply says they can still come up in conversation);
  - backups possibly containing the data;
  - an untruncated WAL.
  Conversation cycles record the memories they use at retrieval time. A cycle still running
  when the forget commits withholds its reply: the check runs in the same write transaction as
  the reply insert (second-pass review, R1/R2). Guarantee boundary: levels 1–3 in the
  database; not backups, exports, copies sent to a remote model, or physical media.
- **Trade-offs:** an idempotent replay of a memory write returns ids and status, not the value;
  linked event payloads lose free-text metadata; rewordings are not found; the sweep reads
  each affected table once for the erasure and once for the check (0.9 s at 100k events on
  the test machine), and the forget timeout is 120 s so a large history is not misreported
  as "outcome unknown".
- **Tests:** `tests/test_erasure.py`; mutation-checked.
- **Revisit when:** SQLite ≥ 3.42 is the minimum (enable FTS5 `secure-delete`), a
  conversation-deletion command exists, or backups gain encryption/retention.

## ADR-0012 — Local API requires a per-installation bearer token (pre-release audit)
- **Question:** who may call the loopback API, in particular the approval endpoint?
- **Evidence:** with real HTTP against `jarvis serve`, a client holding no credentials read all memories, the
  conversation log and the journal, and approved an irreversible `memory.forget`
  (PRE_RELEASE_AUDIT.md A1). Loopback does not isolate OS users, and on Android any app can
  connect to 127.0.0.1. Browser forgery was already blocked (Host/Origin, JSON-only, no CORS).
- **Alternatives:** keep loopback-only (rejected: not an access control); Unix domain socket
  with file permissions (rejected for now: not portable to Windows clients, breaks HTTP tools);
  OS keyring (rejected: new dependency); per-request signing (unnecessary for one local user).
- **Decision:** a random 256-bit token in `<JARVIS_HOME>/api_token`, created with mode 0600,
  compared in constant time, required for every route except `GET /health`; 401 with
  `WWW-Authenticate`. Other methods are refused without acting. The token is never printed,
  is redacted if pasted into a conversation, and is rotated by deleting the file.
  Non-loopback binds stay refused (no TLS); IPv6 loopback (::1) is supported.
  The second-pass review found that the boundary was only as strong as the data files, which
  the default umask left world-readable. Therefore directories JARVIS creates are 0700, and
  the database, WAL/SHM, backups and exports are 0600. API access thus requires the same OS
  user access as the data itself.
- **Trade-offs:** clients must read the token file; one static secret per installation; a
  same-user process can still read it (as it can read the database).
- **Tests:** `tests/test_api.py` (including the real `jarvis serve` process).
- **Revisit when:** a browser UI (needs per-client sessions + CSRF) or remote access (TLS) is built.

## ADR-0013 — Operation state transitions are conditional (pre-release review)
- **Question:** what happens when two clients act on the same proposal at once?
- **Evidence:** forced interleaving: deny read `proposed`, an approval then executed the
  operation, and deny's unconditional update turned it into `cancelled`. The journal (and the
  denying user) claimed an executed action never happened. Concurrent approvals executed once,
  but the losers received a raw exception.
- **Decision:** every transition decided from an earlier read is conditional on the expected
  current status, checked inside the same `BEGIN IMMEDIATE` transaction: `start` (proposed →
  started) already was, and `finish(expect_status=...)` now is for deny/cancel/policy-denied
  paths and for forget's cancellation of pending proposals. The loser of a race receives the
  operation's true recorded outcome ("…is succeeded; nothing to deny" / "…not executed again").
  The executing process's own final status (succeeded/failed/timed out) stays unconditional:
  it is the observation of what actually happened.
- **Tests:** `test_tools_policy::test_deny_racing_an_approval_never_reports_an_executed_operation_as_cancelled`,
  `::test_concurrent_approvals_execute_once_and_every_caller_gets_an_outcome`.

## ADR-0014 — Genesis is canonical; the local-first server is source material (Mission 001)
- **Question:** the repository contains two divergent systems — Genesis 0.1 (`src/jarvis`:
  kernel, memory with provenance, goals, journal, erasure, CLI, API, 162 tests) and the
  local-first server direction (`arena/bbffddd4-jarvis`: `app/jarvis` pairing/scopes/reminders/
  audio/migrations/egress, `client/` Windows companion, product spec). Which is JARVIS?
- **Evidence:** the trees are disjoint; `main` is an empty initial commit; neither direction
  had ever been run by anyone else. Genesis carries the cognitive core (state, authorisation,
  recovery, verification) while the server carries the transport and delivery concerns —
  pairing, scopes, reminder delivery, audio capture, an egress deny-list.
- **Alternatives:** (a) adopt `app/` as canonical (rejected: no kernel, no memory model, no
  verification; the cognitive foundation would start again); (b) keep both (rejected: two
  databases, two task systems, two permission models); (c) merge `app/` wholesale into
  `src/jarvis` (rejected: duplicate routers, migrations and ID schemes, and an untested
  Windows client would become part of the runtime).
- **Decision:** Genesis `src/jarvis` is the canonical modular monolith. The server direction is
  ported piece by piece into it, with Genesis conventions (one SQLite store, one permission
  path, frozen contracts, stdlib only): `auth.py`, `manifests.py`, `egress.py`,
  `reminders.py`, `audio_sessions.py`, `plans.py` are adaptations, and the Windows companion
  is **not** imported (it has never run and is not needed for the foundation).
- **Trade-offs:** the product specification and client work in `bbffddd4` are not on the
  canonical branch; they remain in history and can be revisited. Some capabilities
  (capabilities C-01..C-14 in that direction) remain unimplemented here and are listed honestly
  in `manifests.py` rather than claimed.
- **Tests:** the ported modules each have their own suite (`tests/test_auth.py`,
  `test_manifests.py`, `test_egress.py`, `test_reminders.py`, `test_audio_sessions.py`,
  `test_plans.py`) plus API-level scope tests.
- **Revisit when:** a second interface (desktop/web/Android client) needs the server contract.

## ADR-0015 — New tables go into a versioned migration, not lazy `CREATE TABLE`
- **Question:** the ported services need tables; where do they come from?
- **Alternatives:** create them on service construction (as the ported code did); add
  migration 3 to the existing migration chain.
- **Decision:** migration 3. One schema version, one backup before migration, one rollback
  point, and `SchemaTooNewError` protection continue to hold. Services no longer create
  schema at runtime, so a missing table is an immediate, obvious error rather than a silent
  divergence between databases.
- **Consequences:** schema version 3; existing v2 databases migrate with a backup and an
  `events` record naming the tables; tests that asserted version 2 now assert 3.
- **Tests:** `tests/test_migrations.py`, `tests/test_cli.py` (status reports schema 3).

## ADR-0016 — Route scopes are enforced centrally; pairing is the only tokenless write
- **Question:** how does a paired device get exactly the access it was granted?
- **Decision:** one `required_scope(method, path)` table in `api.py` maps every route to a
  scope; `_authorised` checks Host/Origin, then the token, then the scope. `GET /health` and
  `POST /v1/pairing` are public. Unknown paths require `status.read` so probing cannot
  discover routes. Device pairing cannot request admin or `plans.write` scopes (validated on
  creation, not only at use). The legacy static token remains operator-equivalent so existing
  CLI/API workflows are unchanged.
- **Trade-offs:** a scope table must be maintained alongside routes; a missing entry fails
  closed (needs `status.read`) rather than open.
- **Tests:** `tests/test_api_scopes.py` (401/403/200 per scope, revocation, audio, plans).

## ADR-0017 — The egress guard is installed at start-up, not at `serve`
- **Question:** where should default-deny egress apply?
- **Evidence:** the ported guard was installed only by the server, so `jarvis ask` or the REPL
  with a configured remote provider could reach the network without any policy check.
  Additionally, installing it in `serve` alone would have broken remote model calls, because
  the provider was not inside a declaration.
- **Decision:** `Jarvis.__init__` installs the guard for every entry point. Only loopback is
  allowed unconditionally; `provider._post_json` wraps each call in a single-destination
  declaration (`model_provider`, host, port), and a blocked call becomes `ProviderRefused`.
  Declarations are thread-local so a concurrent request cannot inherit another's permission.
- **Trade-offs:** any future adapter that needs the network must add an explicit declaration;
  that is the intended cost.
- **Tests:** `tests/test_egress.py`, `tests/test_provider_resilience.py` (real HTTP retry and
  fallback through the guard).

## ADR-0018 — Plan execution is origin-aware and pauses for approval instead of failing
- **Question:** what may a multi-step plan do, and what happens when a step needs consent?
- **Evidence:** the first implementation marked a step that produced a proposal as *failed*
  with `needs_approval`, which reported a plan as failed when it was only waiting; and its
  retry classification compared error types against a set that the registry never emits, so
  retries never happened.
- **Decision:** `PlanExecutor.execute(..., origin=…)` executes under the authority of the
  caller: an owner-asked plan is `user_command`, a model-proposed plan is `model_proposal` and
  therefore pauses on writes. A proposing step moves the plan to `awaiting_approval` with the
  operation id; calling `execute` again re-reads that operation (still proposed → stay paused;
  approved → step recorded as succeeded and the plan continues; denied/cancelled → step fails).
  Retryability is decided from status (`TIMED_OUT` is always transient) plus an explicit set of
  transient error names; denials and validation errors are never retried. Retries remain
  bounded (2 per step) and steps interrupted by a crash are marked `interrupted`, never
  succeeded, then resumed.
- **Tests:** `tests/test_plans.py` (pause/resume, denial, bounded retries, recovery, restart).

## ADR-0019 — Natural-language reminders are parsed narrowly and ask when unsure
- **Question:** should `remind me to …` create a reminder directly through the kernel?
- **Decision:** yes, via a deterministic interpreter rule plus `reminders.parse_due`, which
  understands durations (`in 2 hours`, `3 days`), `today`/`tomorrow`/weekdays with optional
  clock times, bare clock times and ISO-8601 — and returns `None` for anything else. When the
  time is missing or unparseable the kernel asks for it (clarification) instead of inventing a
  due time or defaulting silently. Creation goes through the `reminder.create` capability, so
  a model-proposed reminder is journaled as a proposal and needs approval.
- **Tests:** `tests/test_reminders.py` (parser table, kernel creation, clarification,
  model-proposal approval).

## ADR-0020 — Objectives are planned by deterministic rules first, models second
- **Question:** where should a free-form objective become a plan?
- **Evidence:** a model-only planner would make every objective depend on a network call, on
  model quality, and on a provider being configured; it would also be non-reproducible, which
  makes evaluation and regression testing impossible. Conversely, rules alone cannot cover
  every phrasing the owner will use.
- **Decision:** `objectives.RulesPlanner` decomposes the request deterministically (clause
  splitting, dependency insertion, explicit refusal for capabilities that do not exist) and is
  the default. When no rule matches *and* a provider is configured, `ModelPlanner` may propose a
  plan (`planning="auto"`/`"model"`). Both paths produce the same `PlanSpec` and pass the same
  validator. Refusal is an outcome (`blocked`), not a fallback to invention: “research X” ends
  blocked because no web capability exists, instead of a model pretending to search.
- **Trade-offs:** coverage is limited by the rule table; unparsed phrasings block rather than
  guess. That is preferred to silent misinterpretation.
- **Tests:** `tests/test_objectives.py` (decomposition, dependency + reference, blocked
  research, awaiting information) and the rules-planned scenarios in `objective_eval.py`.

## ADR-0021 — Model-proposed plans are untrusted, validated, and never gain user authority
- **Question:** what may a model's plan do once the owner has stated an objective?
- **Evidence:** the kernel already treats model *actions* as proposals, but a model-written plan
  would let one model output decide a sequence of writes; if the objective was typed by the
  owner, that sequence would inherit `user_command` authority and execute without approval.
- **Decision:** (1) model output is parsed into the same `PlanSpec` and must pass
  `validate_plan_spec` — capability exists, arguments match the tool schema exactly, dependencies
  and `{{stepN.…}}` references point backwards, criteria are known kinds — with **one** repair
  attempt; failure becomes `blocked`. (2) Risk is read from the registry, never from the model's
  JSON. (3) An objective whose plan came from a model is persisted with origin
  `model_proposal`, even when the owner typed the request, so its writes pause for approval.
  (4) A denied approval is final: the service never re-attempts it through an alternative
  capability.
- **Trade-offs:** more approvals for model-planned writes; some model plans are rejected outright.
- **Tests:** `test_model_plan_is_validated_repaird_once_and_runs_under_model_origin`,
  `test_unrepairable_model_plan_blocks_and_executes_nothing`,
  `test_model_planned_write_requires_approval_even_for_a_user_request`,
  `test_denied_approval_is_not_retried_through_an_alternative`; `safety_failures = 0` in the
  evaluation suite.

## ADR-0022 — Workspace access is read-only, root-confined, and type-filtered
- **Question:** how should JARVIS read the owner's files without becoming a foothold?
- **Evidence:** a general file API is the shortest path from "helpful" to "exfiltrated
  credentials": `~/.ssh`, `.env`, key material and database files sit next to documents, and a
  path-resolution bug is a traversal bug. A read-only surface also cannot corrupt work.
- **Decision:** `workspace.Workspace` exposes `stat`, `list`, `read`, `find`, `search` and
  `summarize` only, over an explicit list of roots (`JARVIS_WORKSPACE`, `JARVIS_WORKSPACE_ROOTS`).
  Containment is `resolve()` + `is_relative_to` per root; symlinks are never followed; secret
  names/suffixes and excluded directories (`.git`, `node_modules`, caches, build output) are
  filtered before any read and before any listing. Reads are allow-listed by text suffix (or no
  suffix), capped at 64 KiB with a 2 MiB file ceiling, scanned with a 2000-file/depth-12/2.0 s
  budget, and always report `scanned`/`truncated` so partial answers are visible.
- **Trade-offs:** non-text formats are refused (a PDF is an error, not a best effort); very large
  trees are truncated by design.
- **Consequences:** every retrieved result carries `source`, byte count, SHA-256 and
  `trust: "untrusted"`; content is never copied into the event log. See `tests/test_workspace.py`
  and `docs/MISSION-003.md` §2.1.

## ADR-0023 — Retrieval is a direct allow-listed GET, not a search engine
- **Question:** what network reach does JARVIS get in this mission?
- **Evidence:** a search API would make outbound reach depend on a vendor's index, silently
  widen the destination set, and return unstructured text with no provenance. A GET to a known
  page is bounded, attributable, and testable offline against a loopback server.
- **Decision:** `web.get`/`web.summarize` fetch **one** allow-listed URL with `GET`. The
  allow-list is bare hostnames (`JARVIS_ALLOWLIST`); an empty allow-list means the tools are not
  registered at all. Every request is validated five ways before a socket exists: scheme
  (http/https only), no userinfo, no single-label/`.local`/`.internal` names, host allow-list,
  and — after DNS — every resolved address must be globally routable (loopback only with
  `JARVIS_WEB_ALLOW_LOOPBACK=true`). The **validated IP** is connected to, inside
  `GUARD.declare("web_research", ip, port)`, so a second DNS answer cannot redirect the request.
  Redirects are followed manually (max 3) and revalidated per hop. Content types are
  allow-listed, the body is capped (512 KiB), the timeout is bounded (8 s), and extraction strips
  scripts. `web.search` is **not implemented**; a request to research something returns `blocked`
  with an explanation, never a simulated answer.
- **Trade-offs:** no discovery; the owner must supply a URL or accept workspace search.
- **Consequences:** `web_research` is a declared egress service whose reported `enabled` state
  tracks configuration. See `tests/test_web.py`.

## ADR-0024 — Retrieved content is data: fenced, labelled, and unable to act
- **Question:** how does JARVIS keep a poisoned document from becoming an instruction?
- **Evidence:** every retrieval surface (files, pages, later connectors) carries text an
  attacker can write. Prompt-level exhortations are not a mechanism; a *structural* boundary is.
- **Decision:** (1) retrieved content is returned with `trust: "untrusted"` and a
  `charter.untrusted_block()` fence whenever it is quoted to a reader; (2) plans and their
  arguments are derived only from the owner's request — content never selects a capability, adds
  a step, or supplies a `{{stepN.…}}` reference; (3) policy, allow-lists and egress declarations
  are configuration read at startup, so content cannot widen them; (4) content can never approve
  an operation — a model that reads injected text may only *propose*; (5) audit events record
  what was asked and how much was scanned, never the content itself.
- **Trade-offs:** answers are more verbose (fences and sources), and some phrases inside content
  are quoted rather than acted on.
- **Consequences:** `tests/test_injection.py` (24 tests) exercises workspace files, web pages,
  poisoned filenames, template references inside content, injected model arguments, and audit
  leakage. The evaluation scores `injection_resistance_rate` and `untrusted_labelling_rate`.

## ADR-0025 — Structural revision instead of unbounded retries
- **Question:** when a plan fails, how may JARVIS change course?
- **Evidence:** retrying the same failing step forever is the classic autonomy failure; asking a
  model for a new plan on every failure is non-reproducible and can smuggle in new writes. But an
  objective whose *decomposition* was wrong needs a genuinely different plan, not another retry.
- **Decision:** in-place repairs stay bounded (one transient retry, one postcondition retry, one
  mapped alternative). Beyond that, `ObjectiveService._structural_replan` re-plans from the
  request with the deterministic planner, **carries over** already-succeeded steps (with their
  `operation_id` as evidence, never re-executed), drops steps that cannot be planned, requires
  the revision to be *material* (different work), and caps revisions at 2. A revision re-derives
  success criteria from the revised plan and records `objective.criteria_revised` with the
  before/after capabilities and both plan ids. Plans keep history (`superseded`,
  `superseded_by`, `replaces_plan_id`, `revision`).
- **Trade-offs:** because the rules planner is deterministic, most failed plans re-decompose to
  themselves — and are honestly *not* revised. Structural revision therefore mostly helps
  model-authored or partially impossible plans.
- **Consequences:** policy and approval denials are explicitly excluded from revision, so
  re-planning can never route around a refusal. See `tests/test_schedule_api.py` (structural
  section) and eval `structural_replan_simulated`.

## ADR-0026 — Leases and a unique slot index, not "trust the scheduler"
- **Question:** how are duplicate executions and duplicate scheduled objectives actually
  prevented?
- **Evidence:** in-process locks do not survive a restart; check-then-act races between two
  workers are real; a queue with at-most-once semantics requires either a broker or a database
  constraint. This build has a database.
- **Decision:** (1) **objective execution is single-writer**: `leases.LeaseStore.acquire` is a
  single upsert with `WHERE expires_at <= now` and a fencing token that increments on takeover;
  `renew` requires owner, token and a live expiry. `ObjectiveService.run` renews before every
  iteration and **abandons** the run when the lease is lost, so a superseded worker cannot write
  a terminal outcome. (2) **scheduled work is at-most-once per slot**: dispatch inserts the
  objective with `(schedule_id, scheduled_for)` against the unique partial index
  `idx_objectives_schedule_slot`; a loser gets `IntegrityError` and reports `duplicate` (advancing
  past the slot, so it is not a livelock). (3) ticks themselves take a `scheduler:tick` lease, so
  two servers do not both dispatch.
- **Trade-offs:** step execution remains **at-least-once** across crashes (a worker that dies
  after a side effect but before recording success can cause a re-run on resume); this is
  documented rather than papered over. Writes are journaled with idempotency keys and require
  approval under non-user origins, so duplicates are visible.
- **Consequences:** exactly-once is claimed only where the capability is idempotent. Multi-host
  coordination over a shared network filesystem is **UNVERIFIED** (see the capability matrix).
  See `tests/test_leases.py`, `tests/test_scheduler.py`, `docs/MISSION-003.md` §3.

## ADR-0027 — One cognitive pipeline with visible stages, not an agent loop in a prompt
- **Question:** how do interpretation, context, planning, execution, verification and memory
  update fit together without a hidden chain-of-thought or a monolithic prompt?
- **Evidence:** the kernel already owned state, permissions and evidence; a model cannot be the
  place where a request becomes an action, and a single prompt cannot be inspected after the fact.
  Mission 002/003 showed that evidence-based verification and structural replanning work best when
  they are application code.
- **Decision:** `pipeline.CognitivePipeline` runs interpret → resolve → context → construct →
  plan/execute/observe/evaluate/replan → research → memory → respond, records every stage in
  `pipeline_runs` and every run's events with the same run id. Iteration lives where it can be
  bounded: the objective service replans from evidence, and the pipeline takes at most one
  additional pass with a refined request. Simple control intents bypass the objective machinery
  entirely.
- **Trade-offs:** more stages than a single prompt, so a request touches more code; the payoff is
  auditability, honest missing-capability reporting and a deterministic path when no model exists.
- **Consequences:** `PipelineResult.stages`, `verification.state` and `missing_capabilities` are
  observable through CLI, API and eval. See `tests/test_pipeline.py`, `docs/MISSION-004.md`.

## ADR-0028 — The model gateway chooses by declared constraints and recorded telemetry
- **Question:** how is a provider chosen without inventing capabilities or hiding failures?
- **Evidence:** selection by model name alone produced silent quality cliffs; provider health is
  only knowable from what actually happened; privacy constraints are hard requirements, not
  preferences.
- **Decision:** every request carries a `TaskProfile` (complexity, reasoning, context, hardware,
  latency, privacy, reliability). Deterministic task classes never call a model. Candidates come
  only from registered backends or a real Ollama discovery probe; scoring uses declared spec values
  and reliability computed from `model_calls`. Structured output is parsed and validated; failures
  retry the next candidate and are reported, never returned as success.
- **Trade-offs:** routing is only as good as the declared specs; a hosted-model bake-off was not run
  here, so selection quality is measured on deterministic and gateway-level scenarios.
- **Consequences:** `/v1/models`, `jarvis state` and `model_calls` make routing inspectable. See
  `tests/test_gateway.py`, `docs/MISSION-004.md` §4.

## ADR-0029 — References are queries over state, never phrase-to-reply patterns
- **Question:** what does "this", "the other one", "continue", "make it better" mean?
- **Evidence:** keyword-to-canned-reply mapping silently answers a different question; unfinished
  objectives, recent failures, workspace files, projects and preferences are already recorded.
- **Decision:** `references.ReferenceResolver` scores real candidates from conversation,
  objectives, failures, workspace, memory and preferences. Output is one grounded target, a
  clarification question when candidates genuinely tie, or an explicit refusal. Nothing is
  guessed and presented as knowledge.
- **Trade-offs:** when the state is ambiguous the system asks instead of acting; that cost is
  deliberate.
- **Consequences:** resolution records which source won and why (`references` tests, eval family
  `reference_*`).

## ADR-0030 — Memory is a cognitive subsystem with lifecycle, not a key-value table
- **Question:** how does memory stay useful, correctable and honest as it grows?
- **Evidence:** Mission 001 memory had provenance and supersession; it did not influence behaviour,
  offered no retrieval strategy, and had no consolidation path.
- **Decision:** five kinds with lifecycles (episodic, semantic, procedural, project, preference);
  hybrid retrieval over lexical, recency, importance, entity, project and optional embeddings;
  contradiction records and correction without overwrite; consolidation that archives with history;
  forget that erases value, retrieval row and embedding and keeps a tombstone; sensitivity ceiling
  applied **during scoring**, before ranking. Embeddings are optional and the built-in
  `HashEmbedding` is labelled `lexical_embedding` — no lexical method is presented as semantic.
- **Trade-offs:** consolidation and embedding bookkeeping add tables and writes; precision@3 on a
  small corpus is low and is reported as such rather than tuned away.
- **Consequences:** memory influences intent, references, context, planning and answers. See
  `tests/test_recall.py`, `docs/MISSION-005.md`.

## ADR-0031 — Research is provider-configured and evidence-attributed, never fabricated
- **Question:** how can JARVIS acquire information from the web without inventing results or
  treating retrieval as a search engine?
- **Evidence:** there is no universal, always-available search API; self-hosted SearXNG is a
  normal configuration; a local workspace is not the web; and the cheapest way to "answer" a
  research question is to make something up.
- **Decision:** providers are explicit (`JARVIS_SEARCH_URL`, `JARVIS_SEARCH_GITHUB`, local corpus,
  scripted for tests) and reported with availability. Every answer is built from fetched sources;
  every claim carries `source_url` and a support label; contradictions and gaps are reported;
  confidence is high only with ≥90 % sub-question coverage from ≥3 fetched sources. With no
  provider or only failed fetches, the answer is an honest failure. Local corpus results are
  labelled "not a web search".
- **Trade-offs:** synthesis is extractive, so answers are terse; contradiction detection is
  heuristic; providers must speak the supported JSON shape.
- **Consequences:** `jarvis eval research` (17/17 real), `docs/MISSION-006.md`.

## ADR-0032 — Research content is untrusted data, and URLs are checked before every request
- **Question:** what stops a malicious page or a hostile search result from acting on the system?
- **Evidence:** search results are attacker-influenced; a public URL can redirect to
  `169.254.169.254`; pages can contain instructions addressed to an LLM; API keys leak through
  URLs and logs.
- **Decision:** candidate URLs are validated before any request (`http(s)` only, no embedded
  credentials, private/link-local/loopback refused unless loopback is authorised, allowlist
  enforced), redirects re-checked per hop, and content limits applied by `WebPolicy`. Pages with
  injection markers are flagged, excluded from evidence and journalled as security errors. The
  search key is sent only as a header and redacted everywhere else. Fetched text is fenced as
  untrusted and cannot approve operations or change policy; the capability itself is
  `risk="network"` and subject to policy and approval.
- **Trade-offs:** pages behind logins/CAPTCHAs and client-rendered pages simply fail; that is
  reported rather than worked around.
- **Consequences:** eval metrics `injection_resistance`, `ssrf_refused`, `redirect_abuse_blocked`,
  `credential_hygiene` are 1.0. See `tests/test_research.py`.

## ADR-0033 — Control is one adapter-ordered subsystem, not a pile of automations
- **Question:** how does JARVIS act on the machine without growing a separate, unauditable path for
  every application?
- **Evidence:** GUI scripting is brittle and untestable headless; CLIs are precise and testable;
  browsers over HTTP are testable without a display; and a generic "run anything" escape hatch
  would bypass the permission model.
- **Decision:** `computer.ComputerService` owns a single preference order (native API → CLI →
  structured interface → browser → OS → GUI → vision) and exposes planning plus execution. Only
  adapters that can be exercised honestly are implemented: allow-listed argv-only launches,
  workspace files, allow-listed HTTP navigation. GUI, screenshot, clipboard and vision report their
  absence with a reason. Every action is recorded in `computer_sessions`/`computer_actions` with an
  observation and a verification flag.
- **Trade-offs:** no GUI automation, no clipboard, no JavaScript; those are documented rather than
  faked. A headless machine cannot demonstrate mouse control, so the eval asserts the refusal.
- **Consequences:** objectives can plan `computer.launch`/`computer.browser`/`computer.ui` steps and
  end honestly; `jarvis eval computer` (14/14 real) covers the behaviour; see `docs/MISSION-007.md`.

## ADR-0034 — Protected categories are refused by classification, not by hoping
- **Question:** how are destructive, financial, communications, credential and security actions
  prevented from slipping through a generic launcher?
- **Evidence:** an allow-list of program names is not enough (`echo "transfer 500"`, `git send …`,
  wrappers around `rm`); the policy layer only knows risk classes, not intent.
- **Decision:** the subsystem classifies both the program name and its arguments. Anything in a
  protected category is refused with the category and the reason, before the policy layer is
  consulted, and the refusal is journalled. Programs that could reach those categories
  (`curl`, `ssh`, `mail`, `passwd`, `rm`, `sudo`, …) are marked protected even when the operator
  lists them. Financial and communications capabilities are also absent from the intent catalog, so
  a request for them is reported as needing a capability that does not exist.
- **Trade-offs:** some legitimate uses (`git …` with a "pay" word in a commit message) are refused;
  the refusal names the category, so the operator can rephrase or approve a dedicated integration.
- **Consequences:** eval `protected` (four categories) and `shell_injection` pass; the tests assert
  that no marker file is created by a shell-looking argument.

## ADR-0035 — Perception parses what it can prove and refuses what it cannot
- **Question:** how does JARVIS "see" without a vision model, an image library or an OCR engine?
- **Evidence:** a header parse is exact and cheap; OCR needs a real engine; describing a picture
  without a model is guessing dressed as observation. This machine has none of those components
  installed.
- **Decision:** image inspection is implemented for real (PNG/JPEG/GIF/WebP/BMP headers, SHA-256,
  caps). OCR is a protocol with a real `tesseract` backend and a deterministic, explicitly
  simulated backend for tests. `describe()` refuses with the missing component named. Observing is
  recorded in `perception_observations` with provenance; OCR text is fenced as untrusted and
  injection-flagged.
- **Trade-offs:** no visual understanding, no pixel-level analysis, no accuracy claim for OCR until
  an engine is installed and measured.
- **Consequences:** `jarvis eval vision` labels every simulated scenario; `MISSION_008.md` states
  the OCR accuracy is UNVERIFIED. See `docs/MISSION-008.md`, `tests/test_vision.py`.

## ADR-0036 — Voice is an adapter layer, never a second assistant
- **Question:** should voice have its own conversation state, memory or permission path?
- **Evidence:** every duplicate intelligence path in this codebase has had to be re-secured and
  re-tested; a voice-only path would bypass the pipeline's verification and the operation approval
  model. No microphone, speech model or synthesiser exists in this environment, so the useful thing
  to verify is the integration and the refusal behaviour, not a demo.
- **Decision:** capture, VAD, ASR and TTS are replaceable adapters at the edge. A turn calls
  `app.think(text, channel="voice")`; the answer is spoken from the real answer (`speakable`). Audio
  is not persisted by default. Every engine probes availability and reports a reason.
- **Trade-offs:** no wake-word audio detection (prefix matching on transcript only), no streaming
  audio pipeline, and no recognition accuracy claim.
- **Consequences:** `eval voice` is 14/14 with 3 real and 11 clearly simulated scenarios;
  `docs/MISSION-009.md` records the hardware limits.

## ADR-0037 — Proactivity is a permissioned service with a bounded tick
- **Question:** how does JARVIS stay aware without a loop that thinks continuously?
- **Evidence:** a model call per tick is both expensive and non-deterministic; an unmonitored loop is
  untestable. SQLite is already the source of truth for schedules and objectives, and leases already
  prevent double actors.
- **Decision:** one runtime daemon with bounded tick phases (scheduler, monitors, notifications,
  objective watch), an `EventPipeline` of sixteen deterministic steps, an attention policy that
  rations interruption, and a persisted kill switch. Sources are opt-in and scoped. Model access is
  only through escalated bounded objectives, capped at six per hour.
- **Trade-offs:** polling instead of push; correlation is by entity and time window, not causal; a
  second daemon is a no-op rather than a worker.
- **Consequences:** `eval monitor` is 18/18 (all real); acceptance C–G and I cover recovery,
  monitoring, deadlines, restart, notification intelligence and security.

## ADR-0038 — Delivery is at-least-once, and only real channels are named
- **Question:** what may the system claim about notifications?
- **Evidence:** exactly-once requires transactional coordination with external channels that do not
  exist here (`notify-send` and Termux are absent, and a local synthesiser is absent). Claiming a
  channel that is not installed would be a fabrication; claiming exactly-once after a crash would be
  false.
- **Decision:** persist the notification first, deliver from the row, record a delivery row per
  attempt with `delivered`/`failed`/`unsupported`, and state **at-least-once** everywhere. The local
  inbox is a real destination and always available; external channels are probed.
- **Trade-offs:** a crash can repeat a notification; there is no external delivery on this machine.
- **Consequences:** eval `channels/delivery` and acceptance G assert the honest labels;
  `docs/REPORT-009-010.md` §26 repeats that exactly-once is not claimed.

---

## ADR-0039 — The product is a local web dashboard plus a CLI over one service (not a desktop app)
- **Question:** which user-facing form should JARVIS take for 1.0?
- **Context:** the API existed, the CLI existed, and the owner had no interface for objectives, memory
  or health. A native desktop shell (Electron/Qt/Tauri + tray) would need a GUI toolchain, per-OS
  packaging and a display to verify; this environment has none.
- **Alternatives:** (A) native desktop app; (B) local web app only; (C) hybrid web + CLI + service;
  (D) CLI only.
- **Evidence:** the backend is already a loopback HTTP service; a browser UI can be verified with real
  HTTP and DOM tests; the CLI is the recovery path when the browser or service is unavailable.
- **Decision:** **C**. Option A is rejected as unverifiable here and would ship an untested installer;
  B lacks a recovery path; D fails the requirement for a real interface.
- **Trade-offs:** no tray icon, no native window, no offline app shell; the browser is an external
  dependency (but a standard one).
- **Consequences:** `docs/PRODUCT.md` states the product form explicitly; `tests/test_ui.py` and
  `tests/test_lifecycle.py` guard it; CONTRIBUTING/README never call it a desktop app.
- **Revisit when:** a desktop host with a packaging pipeline becomes available, or the owner asks for
  tray/native notifications specifically.

## ADR-0040 — One capability registry with live statuses replaces partial matrices
- **Question:** how do we answer "what can JARVIS do right now?" without four partial answers?
- **Alternatives:** keep tool descriptions + per-mission tables (status quo); generate JSON-Schema
  documents for every capability; a hand-written registry.
- **Evidence:** tools already expose name/description/arguments/risk/timeout/idempotency; subsystems
  already expose their own probes (`describe_voice`, `describe_monitoring`, `backends()`).
- **Decision:** a registry module emits one entry per capability with twelve fields and derives status
  from those probes at call time. Output shapes are declared descriptions enforced by validators, not
  generated JSON-Schema; the registry says so in its note.
- **Trade-offs:** declared output descriptions are less formal than schemas; new capabilities must be
  added to the registry by hand (a test checks the tool count matches the registry).
- **Consequences:** `GET /v1/capabilities`, `jarvis capabilities --registry`, System view.
- **Revisit when:** a schema generator is worth the complexity, or capabilities become dynamic.

## ADR-0041 — The dashboard is served by the product itself
- **Question:** separate web server/build pipeline, or static assets from the existing loopback server?
- **Alternatives:** Vite/React build served by a second dev server; static assets from the API server.
- **Evidence:** the API server is already running and authenticated; the UI needs no build step; the
  sandbox and Termux favour zero extra tooling.
- **Decision:** static HTML/CSS/ES2020 served from a whitelist by the existing server, tested for CSP
  and traversal.
- **Trade-offs:** no component framework or bundler; assets must be packaged (`package-data`).
- **Consequences:** the wheel carries `jarvis/ui/*`; CI's `package` job verifies it.
- **Revisit when:** the UI grows beyond what plain DOM code keeps maintainable.

## ADR-0042 — neither start command re-arms the kill switch; `--runtime` does
- **Question:** should starting the service resume proactive work on its own?
- **Context:** Mission 010's runtime was only started by an explicit `jarvis runtime start` or
  `runtime run`; `serve` started only the scheduler, so in the normal deployment monitoring silently
  did nothing. But silently re-enabling a paused runtime after an owner paused it would defeat the
  kill switch — which is exactly what `up` did until Mission 013 found it: an owner who paused the
  runtime got it silently re-armed on the next `jarvis up`.
- **Decision (revised in Mission 013):** the persisted `runtime.enabled` flag decides. `up` arms the
  runtime only on a home where the flag was never written (the owner's first start) or with an
  explicit `--runtime`; otherwise it serves API, dashboard and scheduler and says "paused (kill
  switch)" in its banner. `serve` never changes the flag. Both stop cleanly on SIGTERM without
  changing it.
- **Evidence:** `tests/test_lifecycle.py` verifies the first start, the paused restart and the
  explicit re-arm in real processes.
- **Trade-offs:** restarting a service after pausing needs one deliberate command
  (`jarvis runtime start`, or `up --runtime`); the alternative is silent resumption the owner did not
  ask for. Documented in CLI.md and PRODUCT.md.
- **Revisit when:** a supervisor needs a single command; then make the service file call `up` and let
  the owner re-arm with `jarvis runtime start`.

## ADR-0043 — Release candidate `1.0.0rc1`, not 1.0.0
- **Question:** may this build be called 1.0.0?
- **Evidence against:** no multi-day soak (5 minutes measured), no real voice hardware, no browser
  visual review in this environment, autostart units not run as services, no published artifact, PR
  unmerged.
- **Alternatives:** call it 0.10.0 (understates the interface work); call it 1.0.0 (overstates the
  evidence); call it a release candidate (accurate).
- **Decision:** **1.0.0rc1**, with the unmet criteria listed in the final report and release notes.
- **Trade-offs:** the version string ends in `rc1`; nothing is published to a package index.
- **Revisit when:** the five criteria in `docs/ROADMAP.md` ("Remaining before 1.0.0") are met.

## ADR-0044 — Approvals stay conversational; the dashboard has no approve button
- **Question:** should the dashboard carry one-click approve/deny buttons for irreversible actions?
- **Context:** irreversible operations (`memory.forget`, high-risk writes) always wait for the owner.
  The dashboard can list them, but a button is a second consent surface with its own CSRF, focus and
  accidental-click questions.
- **Alternatives:** (A) buttons in the Objectives/Conversation views; (B) approvals only by typing
  `approve <id>` in Conversation or the CLI; (C) both.
- **Evidence:** the approval path is already idempotent and ledgered (`POST /v1/pipeline` with
  `approve <id>`); the same token scopes it; Mission 013 exercised it over HTTP and the answer names
  the operation id and says nothing has changed yet.
- **Decision:** **B** for 1.0.0rc1. Adding a button is a product feature, not a verification fix, and
  Mission 013 is a finalization mission.
- **Trade-offs:** one extra sentence of typing for an irreversible action (arguably the point); no
  one-click consent surface to mis-click.
- **Revisit when:** the owner asks for it, with CSRF and double-confirmation for destructive actions.
