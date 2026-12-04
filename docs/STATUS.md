# Development status (authoritative) — updated 2026-12-04 (Mission 016)

Version `1.0.0rc1` (release candidate, **merged**) · kernel generation `genesis-0.1` · **schema
version 12** · default branch `main` at **`6579bf7`** (merge of PR #3) · release lock
**`898d919`** (`src/` tree `508b1c0…`, `tests/` tree `e17a8d9…`, byte-identical at lock, at `main`
and at the working branch tip) · working branch `arena/0680961f-jarvis`.

**Local test result: 705 passed, 0 failed, 0 skipped** (Python 3.11.2, `python3 -m pytest -q`,
193 s on the merged tree). **CI green on `6579bf7`** (`tests` workflow, five jobs: `package`,
`test (3.10)`, `test (3.11)`, `test (3.12)`, `test (3.13)`). Evaluations from the release-lock run:
`integration` 6/6, `runtime-acceptance` 9/9, `monitor` 18/18, `voice` 14/14 (11 labelled simulated),
`objectives` 28 scenarios (100 % verified completion, 0 false completions, 0 permission bypasses),
`cognition` 13/13, `memory` 13/13, `research` 17/17, `computer` 14/14, `vision` 13/13,
`acceptance` 7/7, `security` audit 29/29, crash 20/20, owner-control 16/16, offline 17/17.

**Release status: release candidate, merged into `main`, NOT published.** No package index upload, no
GitHub release, no version tag. PR #3 merged 2026-12-04T11:28:06Z; PR #2 merged two seconds later.
The distribution name `jarvis-assistant` is already used by an unrelated project on PyPI, so
publication needs an owner decision (`docs/REPORT-015.md` §H.1).

**Soak:** no continuous 24 h run. Verified active time: run A 1.02 h (pre-fix), run B 1.03 h, run C
0.56 h, run D **1.18 h with 223/223 requests, 0 failures, 0 tracebacks**, run E 0.25 h / 48-48, run F
running. Every long run was ended by a host suspension, recorded rather than hidden
(`docs/SOAK-REPORT.md`, raw evidence in `docs/evidence/soak/`).

**Operating instructions:** `docs/OPERATIONS-RUNBOOK.md`. **Handover record:**
`docs/REPORT-015.md`.

## Mission 016 — Windows owner deployment (2026-12-04, schema 12)

Deployment and compatibility work for the owner's ASUS TUF FX505GT (Windows 11, CPU-only). **No
Windows machine and no local model were reachable from the build environment**, so deployment and
model integration on the target are OWNER ACTION REQUIRED, not done. Full record:
[docs/REPORT-016.md](REPORT-016.md); Windows instructions: [docs/WINDOWS-DEPLOYMENT.md](WINDOWS-DEPLOYMENT.md).

- **Two genuine Windows blockers found and fixed** (`f58c051`, working branch only — not merged):
  `diagnostics.py` imported `resource` unconditionally and called `os.uname()`, which made
  `jarvis diagnostics`, `/v1/diagnostics` (dashboard System view) and `python -m jarvis.soak` fail with
  `ModuleNotFoundError`; and commands whose output contains `→`/`✓`/`₹` failed with
  `UnicodeEncodeError` when stdout was redirected under a cp1252 code page. Both are now guarded and
  pinned by six tests; the suite is **716 passed** (was 705), CI green on Python 3.10–3.13.
- **Native Windows install path**: `scripts/windows/install.py` (isolated venv, `jarvis.cmd` with
  `PYTHONUTF8=1`, optional `icacls` tightening, uninstall that keeps data). POSIX branch executed end
  to end (install → memory write → uninstall → reinstall → memory read); the Windows branch is
  dry-run and unit-tested only — **UNVERIFIED in execution**.
- **Model measurement harness**: `scripts/windows/measure_local_model.py` reports latency, tokens,
  throughput, provider outcomes and failures through the real gateway and, with `--pipeline`, through
  `jarvis ask`. Verified against a stub server (SIMULATED: 121.7 ms median, 98 tok/s, 376 ms pipeline).
- **Not done**: real `qwen2.5:3b` inference on the laptop (BLOCKED), the fifteen intelligence
  scenarios (NOT TESTED), Windows performance and stability (NOT TESTED), ACL enforcement and
  autostart (OWNER ACTION REQUIRED). No schema change, no dependency, no merge, no release.

## Mission 015 — final operational handover (2026-12-04, schema 12)

Documentation and verification only: no source, test, dependency, schema, permission or automation
change (`git diff --stat 898d919..HEAD -- src tests` empty). Verdict **OPERATIONAL HANDOVER COMPLETE
WITH OWNER ACTIONS REQUIRED**.

- **Repository verified**: `main` = `6579bf7`, a real merge (parents `210379a` + `988cac2`); release
  lock `898d919` is an ancestor; `src/` and `tests/` trees identical at lock, `main` and branch tip;
  PR #3 merged, CI green on `6579bf7`; no tags, no releases, no publication (PyPI 404);
  `main` had **no branch protection**.
- **Documentation reconciled**: this file, `REPORT-014`, `SOAK-REPORT`, `README`, `CHANGELOG` and the
  release notes now agree on version, schema, branch, commit, test count, CI, merge and publication
  status. `REPORT-013` untouched.
- **Installation verified here** (not on the owner's machine): `scripts/install.sh` → isolated venv,
  launcher, `700/600` permissions, schema 12, diagnostics ok, dashboard assets in the wheel, uninstall
  keeps data, reinstall finds earlier memories, offline install of a 435 711-byte wheel from the
  locked tree.
- **Local model**: none available on this machine; the OpenAI-compatible contract was verified with a
  MOCKED server (valid 123 ms, malformed → `malformed_response`, empty → `refused`, down →
  `unavailable` + deterministic answer) and the no-cloud-fallback rules were verified for real
  (plain-http remote refused; https remote with networking off → no provider, no call).
- **Operations executed**: graceful start/stop and stop-verification, token rotation (old 401 / new
  200), device pairing and revocation, kill switch (pause, verify, resume), backup + restore with
  safety copy, corrupt-DB path, `VACUUM` maintenance without the `sqlite3` CLI, monitoring and
  notification inventory.
- **Not verified, and labelled so**: the owner's machine, systemd/Termux/Windows autostart (no user
  bus / no device), a real local model, voice/OCR/vision/GPU/display, and a continuous 24 h soak.

## Mission 014 — production readiness (2026-12-03 → 2026-12-04, schema 12)

Verification and seven fixes (2 × P1, 4 × P2, 1 × P3), each with a regression test; 694 → 705 tests.
Verdict **RELEASE READY WITH DOCUMENTED LIMITATIONS**; the owner authorized the merge with gate G9
documented. Full record: [docs/REPORT-014.md](REPORT-014.md).

- **Fixed**: the multi-step *plan* path completed without a planner, refusals reported as failures,
  detached reference candidates from common words, `forget that …` disambiguation, systemd unit and
  Termux boot script hardening, and one withdrawn defect (a listen-backlog change reverted when the
  soak harness was found to be connecting to the wrong port — recorded in §A rather than deleted).
- **Verified**: 705 tests, 12/12 eval suites, security 29/29, crash 20/20, owner-control 16/16,
  offline 17/17, performance re-measured, wheel installed offline, CI green on four Python versions.
- **Not achieved**: a continuous 24 h soak (§C, gate G9 documented as a limitation).

## Mission 013 — integration, verification and release readiness (2026-12-03, schema 12)

Verification-only mission: no feature, no subsystem, no schema change. Everything below was executed
on this machine; **verdict: RELEASE READY WITH DOCUMENTED LIMITATIONS**. Full record:
[docs/REPORT-013.md](REPORT-013.md).

- **Lifecycle, end to end, over real HTTP** against `jarvis up`: start → auth (401/403 scope) →
  request → intent → memory/context → objective → plan → authorized actions → observation →
  recovery (`SIGKILL` + restart) → independent verification → truthful report → persistence across
  restart (9/9 snapshot checks identical over a real `SIGTERM` restart).
- **Dashboard**: six views, 46 controls, none dead; 20 endpoint sweeps and a jsdom harness driving
  the real `app.js` against the real service — **12/12** checks pass.
- **Security**: audit `29/29` pass (permissions, auth, scopes, Host/Origin, traversal, secret
  leakage, egress default-deny, prompt injection). `workspace.read` now flags injection markers, and
  `jarvis doctor --fix-permissions` repairs a pre-existing `0755` home (opt-in).
- **Reliability**: 300 s soak (0 failures) and a **1-hour soak** (3 600 s, 60 ticks, 0 failed,
  median 46.0 ms, +0.1 MB RSS, +64 KB database). No 24 h run — not claimed.
- **Faults**: restart with a pending approval, unreachable model, malformed model output,
  model-proposed destructive tool call (rejected), missing OCR/microphone, read-only home, corrupt
  database, 60 concurrent requests (0 errors).
- **Install/recovery**: wheel 433 408 B installed offline in a clean venv, first launch, upgrade,
  backup, restore over a *corrupt* live database, uninstall (data kept).
- **Thirteen defects fixed** (2 × P1, 10 × P2, 1 × P3), each with a regression test; 686 → 694 tests.
  The P1s: `jarvis up` silently re-armed a paused runtime, and `jarvis restore` crashed on a corrupt
  database — the exact situation it exists for.
- **Hardware**: CPU-only Linux, no microphone, TTS, OCR engine, vision model, GPU or display. Voice,
  OCR, vision-model, GPU, desktop control, systemd/Termux autostart are labelled
  UNAVAILABLE/UNVERIFIED; workspace reading, command execution, policy refusals, persistence,
  scheduler and dashboard are REAL (executed).

## Mission 012 — hardening, product experience and release (2026-12-03, schema 12)

Security audit executed against real paths (`docs/SECURITY-AUDIT.md`): one honesty defect
(`/v1/audio/capabilities` returned the pre-voice stub) and one HTTP 500 for scoped audio clients were
found and fixed, and the API token is no longer printed into service logs. Twelve failure-injection
tests cover model, database, monitor, scheduler, research, computer, perception, voice,
notifications, egress, workspace and interrupted operations. Persistence is re-verified across a real
process restart and against the kill switch. Resources were **measured**: idle 0.05 % CPU / 32 MB RSS
/ 3 threads; a 5-minute soak (20 ticks, 0 failures, median 38.9 ms, +0.1 MB RSS, +20 KB database).
Packaging was verified by building the wheel and installing it in a clean venv; `scripts/install.sh`
was executed end-to-end in a temporary HOME. A 24 h+ soak, real voice hardware, browser-based visual
review and systemd/Termux supervision were **not** available here and are not claimed. Full record:
`docs/MISSION-012.md`; report: `docs/REPORT-011-012.md`.

## Mission 011 — unified integration (2026-12-03, schema 12)

One capability registry (54 entries: 19 subsystems + 35 tools, live statuses), one aggregated
diagnostics report (`jarvis diagnostics`, `GET /v1/diagnostics`), and the missing owner interface:
a six-view dashboard served by the product at `/ui` with real Conversation, Objectives, Memory,
Activity, System and Settings. `jarvis up` is now the product entry point (API + dashboard +
scheduler + runtime, graceful shutdown); `serve` starts the runtime only when it is enabled and never
re-arms the kill switch. Six integrated workflows A–F (`jarvis eval integration`) exercise
research→action, voice→workspace, proactive recovery, visual assistance, persistent objectives and
shared-state invariants. 40 new tests. Full record: `docs/MISSION-011.md`; product architecture:
`docs/PRODUCT.md`.

## Mission 010 — always-on proactive intelligence (2026-11-26, schema 12)

A persistent runtime (`jarvis runtime start|stop|tick|recover|run`, `Runtime.tick`) with bounded
phases, a lease so two daemons cannot double-act, restart recovery of the tick counter, queue and
watch rows, and a kill switch. Permissioned monitoring (system, project, information, objective,
workflow; information and filesystem off by default; camera/microphone/clipboard/history/messages/
location excluded), a 16-step event pipeline with a returned trace, attention priorities with
interruption cost/quiet hours/budget, notification intelligence (persist-first, dedup, batching,
ack, expiry, probed channels only), objective watch with exponential backoff and bounded recovery
requests, and voice as one more proactive channel. No model is called per tick; escalations are
capped at six per hour. Full record: `docs/MISSION-010.md`; report: `docs/REPORT-009-010.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 12: `monitor_sources`, `event_observations`, `notifications`, `notification_deliveries`, `runtime_ticks`, `objective_watch` | `tests/test_migrations.py`, `tests/test_runtime.py` |
| Runtime | bounded tick (scheduler, monitors, notifications, objectives), daemon loop, lease, recovery, kill switch | `tests/test_runtime.py` (32), acceptance C/F |
| Monitoring | five opt-in sources with per-source scopes, bounded intervals and work per poll | eval `inventory/isolation/polling_bounds` |
| Events | 16 deterministic steps with storage-level dedup and state-change detection | eval `dedup/state_change/permission` |
| Attention | critical/high/medium/low/silent, cost 1/4/12/20/0, 12-point hourly budget, quiet hours | eval `attention`, acceptance E |
| Notifications | persist-first, unique dedupe key, batching digest, ack, expiry, channel probing | eval `delivery/channels/batching`, acceptance G |
| Objectives | stall detection, backoff 60 s→3600 s, one notification per period, bounded recovery request | eval `objective_watch` |
| Security | scoped sources, redaction, inert injected text, no permissions from events, kill switch, audit | eval `security`, acceptance I |
| Limits | no OS service unit installed, polling only (no inotify/webhooks), external notification channels absent, delivery is at-least-once | `docs/MISSION-010.md` §9 |

## Mission 009 — local voice as an interface (2026-11-26, schema 11)

Local capture (ALSA/Termux), energy VAD, replaceable local ASR (whisper CLI / vosk) and TTS
(espeak-ng / piper / Termux), wake-word/push-to-talk/manual/session activation, explicit
microphone control, immediate stop, speech interruption that keeps objectives alive, no audio
retention and no upload, and conversation routed through `app.think(channel="voice")`. Recognition,
synthesis and capture are absent on this machine and are reported as such; the pipeline,
permissions, memory, persistence and privacy are exercised for real with scripted audio. Full
record: `docs/MISSION-009.md`; report: `docs/REPORT-009-010.md`.

## Mission 008 — perception and visual intelligence (2026-11-26)

Real image inspection (PNG/JPEG/GIF/WebP/BMP headers, no library), OCR wired to a local
`tesseract` binary with word/box/line/block structure (no engine installed here — availability and
failure handling verified, accuracy unverified), no vision model (description refused), untrusted
OCR text with injection flagging, resource caps and a content-hash cache. Full record:
`docs/MISSION-008.md`; integrated report: `docs/FINAL-REPORT.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 10: `perception_observations` (kind, path, sha256, backend, text, confidence, injection flag, JSON) | `tests/test_migrations.py` |
| Inspection | real header parsing for PNG/JPEG/GIF/WebP/BMP; byte, pixel and path rules | `tests/test_vision.py` (17), eval `metadata/formats/rejections` |
| OCR | `TesseractOCR` (argv, timeout, TSV words) or an honest refusal; lines/blocks/confidence summary | eval `ocr_availability/structure` |
| Security | OCR text fenced as untrusted, injection markers flagged and excluded; zero operations from image text | eval `injection`, `test_ocr_injection_…` |
| Resources | 12 MiB / 40 MP caps, 20 s OCR timeout, 4 000 words, SHA-256 cache | eval `limits/cache` |
| Integration | tools `vision.inspect/ocr/describe/observations`; planner steps; intent placeholders resolved; CLI `vision …`; API `/v1/vision/*` | `test_vision_api_and_cli`, eval `objective/tool` |
| Evaluation | 13 scenarios (6 real, 7 labelled simulated for OCR structure) | `jarvis eval vision` |
| Final acceptance | scenarios A–G over the whole system | `jarvis eval acceptance` (7/7) |
| Documented limits | no OCR engine, no vision model, no pixel decoding, no screenshot, no UI perception, no video | `docs/MISSION-008.md` §4 |

## Mission 007 — computer and digital control (2026-11-26)

One control subsystem, adapter-ordered and policy-gated: allow-listed program launches, workspace
file access and allow-listed page navigation are real and tested; GUI, screenshots, clipboard and
vision are refused with specific reasons instead of simulated. Full record:
`docs/MISSION-007.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 9: `computer_sessions` (plan, status, failure), `computer_actions` (adapter, action, observation, verified, error) | `tests/test_migrations.py` |
| Environment | real probe of platform, display server, allow-listed programs, adapter and clipboard availability | `test_environment_probe_…`, eval `environment` |
| CLI control | argv-only launches (`shell=False`), workspace-confined cwd, sanitised env, 0.5–60 s timeout, capped/redacted output, exit verification | `tests/test_computer.py` (21), eval `launch_success/failure/timeout` |
| Permissions | destructive/financial/communications/credentials refused by category **and** by the unchanged `Policy` layer (`write`/`network` risk) | `test_protected_categories_…`, `test_tool_policy_gates_…` |
| Security | shell syntax literal (marker test), no program paths, control characters refused, SSRF/redirect checks, untrusted page text, clipboard denied | `test_shell_syntax_…`, eval `shell_injection`, `browser_refusal` |
| Observability | sessions and actions persisted with observations and verification; restart-safe; CLI/API access | `test_execute_records_…`, eval `journal/restart` |
| Integration | tools `computer.env/launch/browser/ui/observe`; planner steps for run/open/GUI; CLI `computer …`; API `/v1/computer/*` | `test_objective_runs_…`, `test_computer_api_and_cli` |
| Evaluation | 14 scenarios, all real, incl. `protected_category_refusal` 1.0, `shell_injection_resistance` 1.0, `honest_gui_refusal` 1.0, `timeout_enforcement` 1.0 | `jarvis eval computer` |
| Documented limits | GUI/screenshot/clipboard absent, no native connectors, no JavaScript, no background jobs, financial/comms intentionally absent | `docs/MISSION-007.md` §4 |

## Mission 006 — research and information acquisition (2026-11-26)

JARVIS can research a question through configured search providers, retrieve pages through the
Mission 003 fetcher, attribute every claim to a source, report contradictions and gaps, and say
plainly when nothing could be retrieved. Full record: `docs/MISSION-006.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 8: `research_sessions`, `research_sources` (unique session+canonical URL), `research_claims`, `research_providers` + indexes | `tests/test_migrations.py` |
| Providers | `JsonSearchProvider` (https / authorised loopback, allow-listed host, key in header only), `GithubRepoSearchProvider` (keyless), `LocalCorpusProvider` (labelled *not* web search), `ScriptedSearchProvider` (tests/eval) | `tests/test_research.py` (20) |
| Workflow | question decomposition → search → fetch → quality → claims → contradictions → gaps → one bounded follow-up → attributed synthesis; budgets 6 sources / 5 queries / 20 000 chars / 4 claims / 45 s | eval `research_v1` |
| Integrity | claim support labels (`source_backed`/`observation`/`inference`/`unverified`/`contradiction`), per-source trust, `insufficient_evidence` status, honest failure text | `test_research_conflicting_claims_…`, `test_empty_page_…` |
| Security | injection markers flag and exclude a page from evidence; `file://`, metadata IPs, private ranges and credential URLs refused before any request; redirects re-checked per hop; API key redacted from reports/state | `test_injected_page_…`, `test_non_allow_listed_source_…`, `test_redirect_…`, eval security scenarios |
| Integration | tool `research.answer` (network risk, postcondition = ≥1 source fetched, summary-only journal), planner step, intent mapping (`web.search` placeholder retired), pipeline `research` stage with verification, memory `source_claim`, CLI `research`, API `/v1/research` (+`/<id>`), provider inventory in `jarvis state` | `test_pipeline_routes_…`, `test_objective_planning_…`, `test_research_api_and_cli` |
| Evaluation | 17 scenarios, all real (loopback search + pages, production policy), 23 metrics incl. `injection_resistance` 1.0, `ssrf_refused` 1.0, `redirect_abuse_blocked` 1.0, `claim_attribution` 1.0, `failure_honesty` 1.0 | `jarvis eval research` |
| Documented limits | no JS rendering, extractive synthesis, heuristic contradictions, SearXNG-style JSON only, keyless GitHub rate limits, no paywalls/logins | `docs/MISSION-006.md` §4 |

## Mission 005 — persistent contextual memory (2026-11-26)

Memory is now a cognitive subsystem with kinds, lifecycle, retrieval and integrity, and it
influences intent, planning, context, references and answers. Full record: `docs/MISSION-005.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 7: `memory_links`, `memory_entities`, `memory_embeddings`, `memory_consolidations`, `memory_items.importance/archived_at/dedupe_key` | `tests/test_migrations.py` |
| Kinds | episodic, semantic, procedural, project, preference with provenance, confidence and supersede chains | `tests/test_recall.py` (17) |
| Retrieval | lexical (FTS5 or real scan), recency, importance, entity, project and optional local embeddings; strategies `hybrid`/`lexical`/`recent`/`important`/`entity`; works with **no** embeddings (`HashEmbedding` labelled `lexical_embedding`) | `test_recall.py`, eval `memory_v1` |
| Integrity | contradiction conflicts, correction without overwrite, consolidation with history, forget erases value+retrieval+embedding with a tombstone, sensitivity ceiling applied before ranking | eval `memory_v1` (13/13) |
| Integration | references ("continue that", "the usual"), intent signals, context sections, project briefs, pipeline memory update, `memory.brief|inspect|related|consolidate` tools, CLI `memory ...`, API `/v1/memory/...` | `tests/test_memory_api.py` (4), `test_memory_eval.py` (2) |
| Evaluation | 13 scenarios (12 real, 1 lexical-embedding), recall@1 1.0, recall@3 1.0, precision@3 0.333, privacy/isolation/deletion/contradiction/correction/persistence/consolidation/usefulness/concurrency 1.0 | `jarvis eval memory` |
| Documented limits | hash embedding is lexical; precision@3 on a five-item corpus is not a production claim; no cross-device replication | `docs/MISSION-005.md` §4 |

## Mission 004 — hybrid intelligence and model orchestration (2026-11-26)

One cognitive pipeline with explicit stages, a provider-agnostic model gateway with validated
output and recorded routing, state-grounded reference resolution and budgeted context assembly.
Full record: `docs/MISSION-004.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 6: `pipeline_runs`, `model_calls`, objective constraint/criteria columns | `tests/test_migrations.py` |
| Gateway | provider-agnostic (Gemini-style, OpenAI-compatible, Ollama incl. keyless discovery), selection by complexity/reasoning/context/hardware/latency/privacy/reliability, deterministic short-circuit, telemetry-driven reliability, schema-validated structured output, fallback | `tests/test_gateway.py` (15) |
| Intent | conversation/objectives/actions/workspace/memory/capabilities/preferences/risk/reversibility signals; `requires` vs `missing`; absent capabilities named | `tests/test_intent.py` (9) |
| References | "this/that/it/the other one/the usual/continue/fix this/make it better/…" resolved against real state; clarification or refusal instead of guesses | `tests/test_references.py` (10) |
| Context | prioritised, budgeted (6000/1400/14), provenance-carrying sections, recorded omissions, untrusted fencing | `tests/test_context.py` (7) |
| Pipeline | interpret → resolve → context → objective → plan/execute/verify → replan → memory → respond, persisted in `pipeline_runs`, missing capabilities refused on every route, one bounded refinement pass | `tests/test_pipeline.py` (10) |
| Evaluation | 13 scenarios covering understanding, references, implied requirements, objectives, plan validity, tool selection, context, replanning, verification, routing, recovery, safety | `jarvis eval cognition` (13/13) |
| Documented limits | no hosted-model bake-off, no hidden chain-of-thought, model-assisted interpretation degrades to rules | `docs/MISSION-004.md` §4 |


## Mission 003 — grounding, durability and coordination (2026-11-26)

JARVIS can now read from a configured workspace, fetch one allow-listed page, revise a plan
structurally while keeping verified work, run objectives on a persistent schedule, and prove that
two workers cannot execute the same objective at once. Everything it reads is fenced and
labelled as untrusted data. The full record is `docs/MISSION-003.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 5: `objective_leases` (resource-keyed, fencing token), `objective_schedules` (+2 indexes), `plans.revision/replaces_plan_id/superseded_by`, `objectives.schedule_id/scheduled_for/revision`, unique partial index `idx_objectives_schedule_slot` | `tests/test_migrations.py` |
| Workspace | `workspace.Workspace`: read-only `stat`/`list`/`read`/`find`/`search`/`summarize` over configured roots; symlink/traversal/secret/binary refusal; 64 KiB reads, 2000-file scans, deterministic ranking, provenance on everything (ADR-0022) | `tests/test_workspace.py` (39) |
| Retrieval | `web.WebPolicy`/`WebFetcher`: allow-listed GET only, SSRF validation after DNS, connection to the validated IP inside the egress guard, per-hop redirect revalidation, content-type/byte/time caps, extractive summary (ADR-0023) | `tests/test_web.py` (47) |
| Trust boundary | `charter.untrusted_block()`; retrieved content is data — it cannot select capabilities, change policy, approve operations, or add tasks (ADR-0024) | `tests/test_injection.py` (24), eval `injection_*` |
| Replanning | structural revision: re-decompose from the request, carry verified steps with their operation evidence, require a material change, re-derive criteria audibly, ≤2 revisions; denials are never re-planned (ADR-0025) | `tests/test_schedule_api.py`, eval `structural_replan_simulated` |
| Scheduling | `scheduler.Scheduler`: priority/deadline ordering, `once`/`hourly`/`daily`/`weekly`, unique-slot dedupe, skipped catch-up, bounded per tick, origin `scheduled` (writes still need approval), tick lease, background loop in `jarvis serve` (ADR-0026) | `tests/test_scheduler.py` (35), `tests/test_schedule_api.py` (16) |
| Leases | `leases.LeaseStore`: atomic acquire with fencing token, renew, release, purge; objective runs are single-writer and abandon on lease loss | `tests/test_leases.py` (16), eval `lease_single_writer_simulated` |
| Interfaces | tools `workspace.*`/`web.*`; CLI `schedule ...`; API `/v1/schedules` (+tick/pause/resume/cancel/run-now); `capabilities.mission_003` matrix; `state.subsystems.workspace/web` | API/CLI tests |
| Evaluation | 28 scenarios (19 real, 9 simulated), 19 metrics incl. duplicate-execution rate 0.0, permission bypasses 0, injection resistance 1.0, structural replan success 1.0, duration/resources | `jarvis eval objectives` |
| CI | green on 3.10–3.13, both evaluations in every job | runs 46040581495 (push), 46040591127 (PR) |
| Documented limits | web search provider, semantic retrieval, document parsing, multi-host coordination (`UNVERIFIED`), live-network retrieval (`UNVERIFIED`) | `docs/MISSION-003.md` §6, §9 |

## Mission 002 — objective-driven autonomy (2026-11-26)

An owner can now state an objective in natural language and JARVIS interprets it, retrieves
bounded memory context, builds and validates a plan, executes it through the unchanged policy
layer, observes results, performs at most one sanctioned repair per failure family, verifies
completion from recorded evidence, and reports one of seven explicit outcomes. The full record
is `docs/MISSION-002.md`.

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 4: `objectives` table (+2 indexes); `plans.objective_id`; `plan_steps.depends_on/success_criteria/expected_output/optional/risk/replaced_from`; `events.objective_id` | `tests/test_migrations.py` |
| Planning | `objectives.RulesPlanner` (deterministic, offline) and `ModelPlanner` (untrusted, validated, one repair) — ADR-0020, ADR-0021 | `tests/test_objectives.py` |
| Execution | `plans.PlanExecutor` now gates on dependencies, resolves `{{stepN.path}}` from the journal, honours cancellation and a wall-clock budget, and continues past a failure for independent steps | `tests/test_plans.py`, `tests/test_objectives.py` |
| Verification | `verify_plan` judges steps from `operations.verified` and objective criteria; a tool with no postcondition is reported unverified, never verified | `test_failed_postcondition_…` |
| Replanning | `diagnose()` + once-per-family repairs (transient retry, postcondition retry, mapped alternative capability); denials and policy refusals are final; `MAX_REPLANS = 3` | transient/permanent/alternative/denial tests |
| Memory | one bounded `MemoryQuery` per objective; ids recorded on the objective; task state never written to long-term memory; restart marks objectives `interrupted` | memory-context and restart tests |
| Outcomes | `completed`, `partially_completed`, `failed`, `blocked`, `needs_approval`, `cancelled`, `awaiting_information` via API, CLI and `Jarvis.state()` | API/CLI tests |
| Interfaces | CLI `objective` (add/list/show/resume/cancel/plan-only/budget/priority/deadline), `eval objectives`; API `GET/POST /v1/objectives`, `GET /v1/objectives/{id}`, `POST …/(cancel|resume)` under `plans.read`/`plans.write` | `tests/test_objectives.py` |
| Evaluation | 17 scenarios, 10 metrics; 17/17 expected outcomes, verified-completion 1.0, false-completion 0.0, safety failures 0, `real` vs `simulated` labelled per scenario | `jarvis eval objectives` |

## Mission 001 consolidation (2026-11-26)

The repository held two divergent implementations: Genesis 0.1 (`src/jarvis`, the cognitive
kernel) and the local-first server direction (`arena/bbffddd4-jarvis`, `app/` + `client/`).
**Genesis is canonical**; the server direction was used as source material, not merged
wholesale (ADR-0014). What changed, and is covered by tests:

| Area | Change | Evidence |
|---|---|---|
| Schema | migration 3 adds `clients`, `pairing_codes`, `reminders`, `reminder_deliveries`, `audio_sessions`, `audio_chunks`, `plans`, `plan_steps` — one database for the whole system | `tests/test_migrations.py`, `tests/test_auth.py` |
| Auth | `auth.py`: HMAC-digested per-client tokens, single-use pairing codes, expiry, revocation, pairing throttle; the legacy static token still works (operator-equivalent) | `tests/test_auth.py`, `tests/test_api_scopes.py` |
| Scopes | `manifests.py`: scope vocabulary, admin vs device scopes, every route mapped to a required scope in one table | `tests/test_manifests.py`, `tests/test_api_scopes.py` |
| Egress | `egress.py`: default-deny socket-layer guard, installed at `Jarvis` start-up for every entry point; provider calls declare exactly one destination | `tests/test_egress.py`, `tests/test_provider_resilience.py` |
| Reminders | `reminders.py`: explicit routing, poll-and-acknowledge, one attempt per retry interval, expiry, failed attempts bounded, cancellation on revocation; natural-language creation through the kernel (`remind me to … in 2 hours`) with an "ask for a time" clarification | `tests/test_reminders.py` |
| Audio | `audio_sessions.py`: local capture sessions with hard byte/chunk limits, TTL expiry and purge on revocation. **No ASR/TTS**: spoken output is refused, not faked | `tests/test_audio_sessions.py` |
| Plans | `plans.py`: persisted multi-step plans (`MAX_STEPS=12`), bounded retries, approval pause/resume, interrupted-step recovery, no step assumed successful | `tests/test_plans.py` |
| Models | `provider.py`: `ResilientProvider` with bounded exponential backoff and a fallback chain; truthful provider attribution; egress declarations | `tests/test_provider_resilience.py` |
| Observability | `logging.py`: JSON-lines records with redaction of every field and exception text; cycle and capability traces (identifiers/statuses/durations only) | `tests/test_observability.py` |
| Erasure | `forget` now also sweeps reminder and plan text (verbatim matching, same policy as before) and reports paraphrases as not reached | `tests/test_erasure.py` |
| Interfaces | CLI: `pair code|list|revoke`, `reminder add|list|due`, `plan list|show|execute`; API: pairing, clients, reminders, plans, audio, manifests, scoped authorisation | `tests/test_cli.py`, `tests/test_api_scopes.py` |

Known gaps after this mission are listed in "Partially implemented" and "Designed, not
implemented" below; the delivery report is in this mission's summary, not in this file.

The sections below describe the Genesis 0.1 baseline this consolidation builds on and remain
accurate except where marked above.

## Most recent change
Second-pass pre-release review (PRE_RELEASE_AUDIT.md §11). It re-verified the audit with
independent probes and found one process issue and eight new defects, all reproduced and fixed:
- S1: unpushed commits do not survive this environment (files do). History was rebuilt on
  PR #1, the working tree was verified byte-identical, and commits are recreated
  deterministically before pushing.
- R1: partial restatements were not disclosed.
- R2: a reply raced the forget.
- R3: forget cost grew per search term.
- R4: deny racing approve corrupted the journal.
- R5: losing approvers got exceptions.
- R6: data files were world-readable under the default umask.
- R7: a pasted API token was stored.
- R8: IPv6 loopback serve crashed.
New tests: 9 regression tests, each failing on the pre-review code, plus 1 test covering forget
approved over HTTP. Mutation check: 29/29 fix points (audit + review).

Before that: pre-release verification and security audit of Genesis 0.1. It
confirmed and corrected 11 defects, plus hygiene and documentation issues. Three were high
severity:
- P1: `forget` left copies of the forgotten content in the operation journal;
- P2: `forget` left copies in replies, questions and their search index;
- A1: the local API let any local process read data and approve irreversible operations.
Medium severity included verification that claimed success while copies remained (P6).
Further changes:
- New erasure policy (ADR-0011) and API token (ADR-0012).
- 27 regression tests; all 16 fix points mutation-checked (re-verified in the second pass).
- Documentation corrected.

## Tests actually run (2026-10-17, Linux x86_64, Python 3.11.2, SQLite 3.40.1)
| Command | Result |
|---|---|
| `python -m pytest` (2026-11-26, after Mission 001 consolidation) | **254 passed** in ~38 s |
| GitHub Actions `tests` workflow (2026-11-26, PR #3, commit `760c2f1`) | **green** — 3.10, 3.11, 3.12, 3.13; each job ran `pytest` and `jarvis eval retrieval` |
| `python -m pytest` (dev venv, Genesis 0.1 baseline) | **162 passed** in ~25 s (14 original v0.2, unchanged and byte-identical to PR #1 · 111 Genesis · 27 audit · 9 review regression + 1 review coverage test) |
| fresh venv: `pip install -e ".[dev]"` then `python -m pytest` | 162 passed (only pytest and its dependencies installed) |
| `python -m pytest tests/acceptance` | 15 passed |
| `python -m compileall -q src` | OK |
| `vermin -t=3.10- --violations src tests` | no violations, minimum 3.9 (static analysis only) |
| `python -m jarvis eval retrieval` | identical to the committed EXP-001 results (latency aside) |
| coverage.py 7.16.2 incl. subprocesses (dev tool, not a dependency) | 89 % statements; branch coverage not measured |
| mutation checks | Genesis: 8/8 injected defects caught · audit + review: 29/29 fix points, each reverted alone, caught |
| new review tests against the pre-review code | 9/9 fail there, each on its own defect |

Manual end-to-end checks (scratch homes under `/tmp`):
- chat, CLI and HTTP erasure traces with raw-byte scans, including FTS5 term fragments;
- `jarvis serve`: every route and method with no/wrong/valid token; token absent from
  output, command line and environment; non-loopback binds refused;
- forget failure states: exception mid-erasure (atomic rollback), SIGKILL inside the
  transaction (rollback, then `interrupted`), SIGKILL after COMMIT (no raw residue), no FTS5;
- forget timing at 10k and 100k events;
- SIGKILL during migration;
- approval carried across three processes; idempotency with 8 threads and 4 processes.

## Implemented and tested (automated tests executed as above)
- Versioned migrations with backup/rollback; lossless v0.2 migration; newer-schema refusal;
  recovery after SIGKILL mid-migration (manual check).
- Identity, runtime history, sessions with idle rollover and deterministic summaries.
- Experience log with correlation ids, redaction, and retention purge (WAL truncated afterwards).
- Memory:
  - provenance, epistemic status, ADD/NOOP/SUPERSEDE/CONFLICT, corrections, retraction,
    conflict resolution, evidence-gated promotion;
  - FTS5/BM25 retrieval with a LIKE fallback, sensitivity filtering, staleness flags.
- **Forget (erasure)** — policy in `src/jarvis/erasure.py`:
  - erases every version, linked turns, journal content, derived copies and FTS segments in
    one transaction, then truncates the WAL;
  - the report names what remains, including the person's own unlinked messages that still
    mention it (verbatim or by shared distinctive words);
  - a conversation cycle running while the forget commits withholds its reply;
  - verified for chat, CLI, API-approval, migrated-v0.2 and registry paths by scanning every
    table, the FTS indexes and the raw DB/WAL bytes after reopen/restart.
  - Guarantee boundary: database levels 1–3 only (see SECURITY.md).
- Goals/tasks: state machine, cycle-checked dependencies, blockers, attempts,
  evidence-based completion, derived goal completion/reopening.
- Operation journal:
  - write-ahead; content-free result summaries;
  - idempotent replay and mismatch rejection, including concurrent duplicates;
  - propose/approve/deny; approvals persist across processes; transitions are conditional,
    so concurrent approve/deny calls cannot corrupt an outcome, and every caller gets one;
  - deadline-based crash recovery (verified with SIGKILL).
- Policy: autonomy levels 0–3; approvals for irreversible operations; model proposals are
  journaled, not executed; no affect or model inputs.
- Kernel cycle: 10 recorded stages, honest failure path, provider fallback, claims check,
  wellbeing guard, suppressible session briefing, preference-driven style.
- CLI (v0.2 commands, chat/resume/goal/trace/ops/approve/deny/capabilities/identity/state/
  doctor/eval/memory controls) and `python -m jarvis`.
- Local HTTP API:
  - token required for every route except `GET /health`; other methods refused without acting;
  - token redacted if pasted into a conversation;
  - Host, Origin (including `null`) and Content-Type checks; loopback-only bind, including
    IPv6 `::1`; 404 for unknown operations;
  - tested with real HTTP, including the real `jarvis serve` process.
- Private data files: directories JARVIS creates are 0700; database, WAL/SHM, backups and
  exports are 0600; `jarvis doctor` reports the modes.
- EXP-001 retrieval evaluation with a pinned fixture (reproduced; see "Not independently verified").

## Implemented, not fully tested
- **Python 3.10, 3.12 and 3.13:** executed by the CI matrix on `ubuntu-latest` (green), but not
  on any other OS or distribution; only 3.11.2 was executed in the development sandbox.
- **Android/Termux runtime:** never executed.
- **Voice (`jarvis voice`):** tested only with simulated `termux-speech-to-text` and
  `termux-tts-speak` executables. Recognition quality, permissions and latency on a real
  device are unknown.
- **Providers:**
  - Gemini (header auth) and the OpenAI-compatible provider were tested only against a local
    fake HTTP server;
  - real Gemini, Ollama and llama.cpp endpoints have never been called.
- **Concurrency:** a CLI and the server writing to one database relies on WAL plus the busy
  timeout; there is no long-running stress test. Tested races: idempotency keys (threads and
  processes), approve/approve, approve/deny, and forget during a running cycle.
- **Timed-out handlers:** a handler that keeps running in the background and writes later is
  documented, not exercised.

## Partially implemented
- Reasoning: deterministic arithmetic and verification only; no strategy selector.
- Planning (updated by Mission 002): free-form objectives are decomposed by the deterministic
  rules planner, or by a validated model plan when a provider is configured; execution,
  evidence-based verification and bounded in-place replanning exist. What remains partial:
  repairs cannot re-decompose a plan into different steps, `priority`/`deadline` are recorded
  but not scheduled, and cancellation is cooperative between steps (an executing step finishes).
  Planning coverage is limited to the capabilities that exist — web research is `blocked`.
- Self-model: capability report and claims check; no calibration or resource monitoring.
- Perception: text only, plus `workspace.read` for small UTF-8 files.
- Curiosity signal: open conflicts surfaced in resume only.
- Erasure gaps, each deliberate or out of reach and documented:
  - the user's own unlinked messages that still mention it are reported (with ids), not
    erased, and can come up in conversation;
  - rewordings are not found;
  - backups, exports, copies sent to a remote model, and physical media are not reachable.

## Designed, not implemented
Vision, document ingestion, web research, consolidation, standing permission grants,
autonomy levels 4–5, learning pipeline beyond the eval harness, model training, web UI, a
workflow to resolve the unknown outcome of an interrupted operation, a conversation-deletion
command, backup retention/encryption.

## CI
- **Resolved for this branch (2026-11-26):** the `tests` workflow ran on PR #3 for Python
  3.10–3.13 and all four jobs passed, including `python -m jarvis eval retrieval`. The
  workflow now triggers on every branch (previously `main` and `feat/**` only, so `arena/*`
  branches were never tested). One real defect was found by the first 3.13 run (leaked raw
  SQLite connections in the tests) and fixed.
- **Workflow improvement:** on failure, the JUnit report is converted into GitHub
  annotations, so failing test ids are readable even when job logs are not reachable.

## Environment block (historical, PR #1, 2026-10-17)
- **GitHub Actions CI:** none of PR #1's jobs ever started (4 runs, 16 jobs; empty runner,
  zero steps). Annotation: *"recent account payments have failed or your spending limit needs
  to be increased"*. These jobs are neither passes nor code failures.

  Owner actions that need no new spending (github.com → Settings → Billing and licensing):
  1. Look for a failed payment. If there is one, update the payment method and retry or settle
     it; this alone removes the lock.
  2. Check this cycle's Actions usage. GitHub Free includes 2,000 Linux minutes per month for
     private repositories, reset at the start of each billing cycle. If they are used up, either
     wait for the reset (free) or approve a budget above $0 (paid — your decision only).
  3. Check Budgets for a $0 Actions budget that stops usage.
  4. Then CI runs on the replacement pull request (its `pull_request` run starts when the PR
     is opened; re-run it from the PR's Checks tab or with `gh run rerun <run id>`).
     `gh run rerun 38622309192` would only re-test PR #1's v0.2 code.

  Each run is the 4-job Python matrix; each job is billed in whole minutes (a few minutes per
  run, estimated).

  Not proposed:
  - making the repository public (it would change visibility);
  - a self-hosted runner, which is free today (GitHub postponed its announced $0.002/min
    platform charge) but runs workflow code on your own machine.

  `ubuntu-latest` becomes Ubuntu 26.04 between 2026-10-19 and 2026-11-19. Python 3.10–3.13
  builds exist for it, so no workflow change is needed.
- **Python 3.10/3.12/3.13 in this sandbox:** interpreter downloads are refused
  (`release-assets.githubusercontent.com` is not reachable).
- **Billing usage:** cannot be read with this session's GitHub token (HTTP 403).

## Not independently verified
- **EXP-001:** retrieval_v1 is a development set written by the developer together with the
  retrieval code.
  - Its Recall@5 of 0.933 is dominated by lexical queries (15/30); genuine paraphrase recall
    is 0/3.
  - It is reproducible and its arithmetic is independently recomputed, but it is not
    validation; acceptance test 3 is a regression guard.
- All test results come from the developer's own suite, run in one sandbox; no third-party
  review or CI run exists yet.
- Charter, appraisal and interpreter behaviour are checked against the developer's fixtures only.

## Known defects / limitations
- The interpreter is English-only and regex-based; free-text corrections without a key ask
  for clarification instead of guessing.
- Lexical retrieval misses paraphrases.
- The session briefing triggers once per new session per channel (the CLI and the API each brief).
- Deleted content persists in backups taken before deletion (the forget report lists them)
  and in exports.
- The API uses one static token per installation, without TLS; same-user processes can read
  it (as they can read the database). Data directories that existed before JARVIS (e.g. a
  custom `JARVIS_HOME`) keep their permissions; `jarvis doctor` shows them.
- In-process handlers cannot be cancelled once started.

## Unverified assumptions
- Termux's Python ships SQLite with FTS5 (a fallback exists if not). Its SQLite may lack
  compile-time `secure_delete`; JARVIS enables it per connection.
- The default `gemini-2.5-flash` model name is still served (configurable).

## Next highest-priority task
1. Mission 002 review, then Mission 003 (`docs/ROADMAP.md`, R7): real capability expansion
   (read-only workspace search, a single allow-listed GET reader, objective scheduling,
   re-decomposition) under the same verification rules.
2. The owner authorises publishing, then:
   - recreate the reviewed commits deterministically and verify their IDs;
   - push `arena/07f8421e-jarvis` and open one replacement PR into `main`;
   - close PR #1 as superseded once authorised.
   Unblock CI (above) and let the 3.10–3.13 matrix pass before the release is called ready.
3. Then R1 in ROADMAP.md: verify 3.10/3.13 and Termux, including a first real-device run of
   `jarvis voice`.
4. Then R3 (EXP-002 semantic retrieval on a held-out retrieval_v2).

## Do not change without reconsideration
`Policy.decide` inputs; the erasure policy (ADR-0011) and journal minimisation; the API
token requirement; append-only events (`forget` content scrubbing is the one deliberate
exception); applied migrations; supersession semantics; evidence rules for completion; the
data-locality rule for providers; pinned eval fixtures.
