# Architecture (runtime overview)

The detailed specification is [COGNITIVE_ARCHITECTURE.md](COGNITIVE_ARCHITECTURE.md);
decisions are in [DECISIONS.md](DECISIONS.md).

## Design principle
JARVIS is one local-first cognitive system. Deterministic application code — the
cognitive kernel — owns state, authorization, persistence, validation and the cycle.
Language models are optional, replaceable components that draft language or propose
actions; they are never the source of truth for whether something happened.

## Modules (`src/jarvis/`)

| Layer | Module | Responsibility |
|---|---|---|
| Interfaces | `cli.py`, `api.py`, `__main__.py` | CLI/REPL and loopback JSON API (adapters only), including pairing, clients, reminders, plans and audio routes |
| Composition | `core.py` | `Jarvis`: builds store, identity, policy, registry, provider, kernel; start-up recovery |
| Kernel | `kernel.py` | the 10-stage cycle, workspace, planning, responses, cycle records |
| Interpretation | `interpret.py`, `affect.py` | deterministic intents; emotional appraisal and style |
| Contracts | `contracts.py`, `charter.py` | shared typed records; versioned mission/principles |
| Persistence | `db.py`, `migrations.py` | SQLite facade, connections/transactions, schema versions |
| State | `events.py`, `memory.py`, `goals.py`, `state.py`, `operations.py`, `search.py` | experience log, memory, goals/tasks, identity/sessions, operation journal, lexical search |
| Control | `security.py`, `tools.py`, `selfmodel.py` | policy, capability registry/execution, capability report and claims check |
| Models | `provider.py` | provider contract, Gemini, OpenAI-compatible, scripted, `ResilientProvider` (bounded retry + fallback) |
| Access control | `auth.py`, `manifests.py` | scoped per-client tokens (pairing, expiry, revocation) and the scope vocabulary routes are checked against |
| Network | `egress.py` | default-deny socket-layer egress guard, installed at start-up |
| Delivery | `reminders.py` | reminder queue with poll-and-acknowledge delivery, retry interval, expiry and revocation cancellation |
| Capture | `audio_sessions.py` | local audio capture sessions with hard limits, TTL and purge (no ASR/TTS) |
| Planning | `plans.py` | persisted multi-step plans, dependency gating, result references, bounded retries, cancellation/budget hooks, approval pause/resume, interrupted-step recovery |
| Objectives | `objectives.py` | objective records and criteria, rules planner, validated model planner, execution service, failure diagnosis, structural revision, evidence-based verification, outcome reporting |
| Grounding | `workspace.py`, `web.py` | read-only workspace intelligence over configured roots; allow-listed GET with SSRF checks, per-hop redirect revalidation and extraction |
| Cognition | `intent.py`, `references.py`, `context.py`, `gateway.py`, `pipeline.py` | intent signals and routing; state-grounded reference resolution; budgeted context assembly; provider-agnostic model gateway; the unified pipeline with persisted stages |
| Memory | `recall.py` | memory kinds/lifecycle, hybrid retrieval (lexical, recency, importance, entity, project, optional embeddings), consolidation, briefs, transparency |
| Perception | `perception.py` | image header inspection, OCR (real engine or honest refusal), lines/blocks/confidence, untrusted text, resource caps and cache |
| Control | `computer.py` | adapter-ordered digital control: environment awareness, argv-only allow-listed launches, browser navigation over the fetch path, policy-gated actions, persisted observations |
| Research | `research.py` | search providers (JSON endpoint, GitHub, local corpus, scripted), fetch → extract → claims → contradictions → gaps → attributed synthesis with budgets |
| Durability | `scheduler.py`, `leases.py` | persistent priority/deadline/recurrence schedules with unique-slot dedupe; single-writer leases with fencing tokens |
| Evaluation | `objective_eval.py`, `cognition_eval.py`, `memory_eval.py`, `research_eval.py`, `computer_eval.py`, `vision_eval.py`, `final_acceptance.py` | 28-scenario objective suite, 13-scenario cognition suite, 13-scenario memory suite, 17-scenario research suite (real vs simulated labelled per scenario) |
| Diagnostics | `logging.py` | JSON-lines structured logging with redaction |
| Evaluation | `evaluation.py`, `evals/` | pinned experiments (EXP-001), retrieval fixture |
| Utilities | `util.py`, `redact.py`, `config.py` | time/JSON helpers, secret redaction, settings |

## One interaction
`jarvis chat` / `POST /v1/ask` → `Jarvis.ask` → `CognitiveKernel.process`:
observe → interpret → appraise → retrieve → assess → plan → act → validate → respond →
record. Each stage is recorded in the `cycles` table and linked events share the cycle id
(`jarvis trace`).

## Data model (schema version 12)
`identity`, `runtime_instances`, `sessions`, `state_kv`, `events` (+`episode_fts`),
`memory_items` (+`memory_fts`), `memory_conflicts`, `projects`, `goals`, `tasks`,
`task_dependencies`, `operations`, `cycles`, `schema_migrations`; from migration 3:
`clients`, `pairing_codes`, `reminders`, `reminder_deliveries`, `audio_sessions`,
`audio_chunks`, `plans`, `plan_steps`; from migration 4: `objectives`, plus `plans.objective_id`,
plan-step dependency/criteria/risk/`replaced_from` columns and `events.objective_id`; from
migration 5: `objective_leases` (resource-keyed lease with fencing token), `objective_schedules`,
`plans.revision/replaces_plan_id/superseded_by`, `objectives.schedule_id/scheduled_for/revision`,
and the unique partial index `idx_objectives_schedule_slot` that makes a duplicate scheduled
objective impossible; from migration 6: `pipeline_runs`, `model_calls` and objective
constraint/criteria columns; from migration 7: `memory_links`, `memory_entities`,
`memory_embeddings`, `memory_consolidations` and `memory_items.importance/archived_at/dedupe_key`;
from migration 8: `research_sessions`, `research_sources` (unique per session+canonical URL),
`research_claims`, `research_providers` and their indexes; from migration 9: `computer_sessions`
and `computer_actions` (adapter, status, observation, verification); from migration 10:
`perception_observations` (kind, path, sha256, backend, text, confidence, injection flag).

## The cognitive pipeline (schema 6+)
`Jarvis.think` / `Jarvis.pipeline.handle` runs one pipeline whose stages are recorded:

```
USER INPUT
  → interpret (intent.py: conversation, objectives, actions, workspace, memory, capabilities,
               preferences, risk, reversibility; `requires` vs `missing`)
  → resolve references (references.py over real state; clarification or refusal, never a guess)
  → assemble context (context.py: prioritised, budgeted, provenance-carrying sections)
  → construct objective (outcome, criteria, constraints, capabilities, risk)
  → plan → execute → observe → evaluate → replan (ObjectiveService, evidence-based)
  → research (research.py when the request needs external evidence)
  → update memory (episodic record; procedure when a verified plan succeeded)
  → respond → record (pipeline_runs, events, operations)
```

Simple control intents bypass the objective machinery (kernel path, no model call). A missing
capability ends `needs_input` on every route with nothing executed. Verification state is explicit
(`verified` / `unverified` / `failed`); completion is never reported without evidence.

## Memory (schema 7)
`Jarvis.recall` gives memory kinds and lifecycles, retrieval with an optional embedding backend
(`HashEmbedding` is lexical and labelled as such), consolidation without silent overwrite,
contradiction records, sensitivity ceilings applied before ranking, and transparency through
`inspect`/`related`/`stats`/`forget`. Memory influences intent signals, references, context
sections, project briefs, planning and the pipeline's memory update.

## Research (schema 8)
`Jarvis.research` answers a question from configured providers only. Providers are `web` (a
configured JSON endpoint, GitHub, or a scripted provider in tests) or `local_corpus` (workspace
documents, labelled *not* web search). Retrieval reuses `WebFetcher` and its policy: allowlist,
private-network refusal, per-hop redirect re-checks, content-type and size caps. Claims are
sentence-level with per-source attribution; contradictions and gaps are reported, never averaged;
injected pages are flagged and excluded from evidence. Without a usable provider the answer is an
honest failure.

## Objective-driven autonomy (schema 4, extended in 5)

`Jarvis.objectives` (`objectives.ObjectiveService`) is the owner-facing path from a sentence to
a verified outcome. It reuses everything below it:

1. **Interpret and plan.** `RulesPlanner` decomposes the request deterministically; when no rule
   applies and a provider is configured, `ModelPlanner` may propose a plan (ADR-0021). Every
   plan is validated against the registry before it is persisted.
2. **Persist.** The objective row carries the request, criteria, constraints, memory ids,
   budget, origin and planner; steps are persisted through `PlanStore` with dependencies,
   criteria and registry-derived risk.
3. **Execute.** `PlanExecutor` runs steps through `ToolRegistry.run` under the objective's
   origin, so `Policy` decides per capability exactly as for any other action. Dependencies gate
   execution; `{{stepN.path}}` placeholders are resolved from the operation journal.
4. **Verify and report.** `verify_plan` judges each step from `operations.verified` and the
   objective from its criteria. The outcome (seven values) and a deterministic answer are stored
   and exposed through the API, the CLI and `Jarvis.state()`. Model prose is never evidence.

A model-authored plan always executes with origin `model_proposal`, even when the owner typed
the objective, so its writes pause for approval. Approvals, denials, policy refusals and scopes
are the same mechanisms as every other action; this layer adds no new authority.

### Grounding and durability (schema 5)

* `workspace.Workspace` is built once from the configured roots and handed to the registry; the
  tools are read-only and refuse anything outside a root, anything secret-looking, and anything
  that is not text.
* `web.WebPolicy`/`WebFetcher` are constructed only when an allow-list exists; the tools are
  registered only then, so an unconfigured build cannot even plan a fetch. Every connection is
  declared to `GUARD` by validated IP.
* `Scheduler` never executes a capability: it submits through `ObjectiveService.submit` with
  origin `scheduled`, so a scheduled write pauses for approval exactly like a model proposal.
  Dispatch relies on the unique `(schedule_id, scheduled_for)` index instead of a check.
* `LeaseStore` makes an objective single-writer; `run()` renews before every iteration and
  abandons the run if the lease is lost, so a superseded worker cannot write an outcome.
* `objectives._structural_replan` revises a plan only when the revision is *material*, carries
  already-succeeded steps with their operation evidence, re-derives criteria (audited), and never
  re-plans a policy or approval denial.

## Two authorisation layers, one execution path
1. **Transport**: `auth.py` authenticates a bearer token (legacy operator token or a
   scoped `jvs_…` client token) and `api.py` checks the route's scope from a single table.
2. **Execution**: `security.Policy` decides per capability, at the registry, from risk,
   origin, approval state and autonomy level. Plans and tools go through the registry, so a
   scope or a model proposal can never skip the policy check.

Egress is a third, independent layer: `egress.GUARD` refuses every non-loopback socket
connection unless the calling code is inside an explicit declaration for that host and port
(the model provider is the only such path in this build).

## Voice (schema 11)

`voice_io.py` is an adapter layer at the edge of the same pipeline: capture (`arecord`, Termux),
energy VAD, local ASR (whisper CLI, vosk) and local TTS (espeak-ng, piper, Termux). A turn calls
`app.think(text, channel="voice")`, so memory, references, objectives, tools and permissions are
identical to text. Audio is never stored by default; sessions and turns are.

## Proactive runtime (schema 12)

`sources → EventPipeline (16 steps) → AttentionPolicy → NotificationService` runs inside
`Runtime.tick()`, alongside the scheduler and the objective watch. The runtime is a separate daemon
with a lease, persisted tick state and a kill switch. Classification, dedup, priority and routing are
deterministic; a model is reachable only through an escalated bounded objective, capped per hour.

## Owner interface and service model (Mission 011, schema 12)

`jarvis up` is one foreground process with three kinds of threads:

```
HTTP server threads ── /ui (static shell) + /v1/* (authenticated JSON)
scheduler thread   ── due schedules → objectives
runtime thread     ── tick: scheduler → monitors → events → notifications → objective watch
```

* The dashboard (`src/jarvis/ui/`: HTML, CSS, ES2020, no build step) is served from a **fixed asset
  whitelist**; the public shell contains no owner data and no token. Every view calls the same
  authenticated API as the CLI.
* `serve` runs the runtime only when `runtime.enabled` is true; `up` enables it (explicit owner
  intent). SIGTERM stops the runtime loop, then the scheduler, then the server, and does **not**
  change the kill switch.
* The token is printed in the dashboard URL only when stdout is a terminal; under a service manager
  the URL is clean and the owner pastes the token from the 0600 file.

## Capability registry and diagnostics (Mission 011)

`src/jarvis/registry.py` builds one list of 54 capabilities (19 subsystems + 35 tools) with the same
twelve fields and a **live** status; `src/jarvis/diagnostics.py` aggregates runtime, scheduler,
objectives, memory, monitors, notifications, attention, voice, registry, resources, failures and
recovery into one report with issue severities. Both are exposed through the CLI, the API and the
dashboard, so there is one answer rather than four partial ones.

## Deliberate non-goals in this milestone
No arbitrary shell execution, browser automation, background self-modification, financial
actions, actuator commands or autonomy levels 4–5. In the objective layer specifically: no web
research (it ends `blocked`), no deadline scheduling, no automatic resumption of interrupted
objectives, and no structural re-planning (repairs are in-place).
