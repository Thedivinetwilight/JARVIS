# Roadmap

## Completed
### M0 — Core foundation (v0.2, PR #1)
SQLite persistence, local-first config, Gemini adapter, permissioned tools, CLI and
loopback API. (Its tests first ran on 2026-10-17: 14 passed.)

### M1 — Genesis 0.1: persistent cognitive kernel (this milestone, v0.3.0)
Migrations + backups, experience log, identity/sessions, versioned memory with provenance
and corrections, goals/tasks with evidence, operation journal with crash recovery,
autonomy levels and approvals, deterministic interpreter and appraisal, observable cycle,
provider interface (Gemini header auth, OpenAI-compatible), CLI chat/resume, API
hardening, EXP-001. Pre-release audit (2026-10-17): erasure policy, journal minimisation,
API token; second-pass review (races, disclosure, private files): 162 tests. See STATUS.md and
PRE_RELEASE_AUDIT.md.

### M2 — Objective-driven autonomy (2026-11-26, schema 4)
Objectives are now first-class: deterministic rules planning (or a validated model plan),
dependency-aware execution through the unchanged policy layer, one sanctioned repair per failure
family, evidence-based verification, seven explicit outcomes surfaced in the API and CLI, and a
17-scenario evaluation suite with ten metrics. Record: `docs/MISSION-002.md`; ADR-0020/0021.
Known bound: planning is only as useful as the capabilities that exist, so web research and file
editing still end `blocked`.

### M3 — Grounding, durability and coordination (2026-11-26, schema 5)
Read-only workspace intelligence, one allow-listed GET behind the egress guard, structural
re-decomposition, a persistent scheduler, objective leases with fencing tokens and adversarial
injection fixtures. Record: `docs/MISSION-003.md`.

### M4 — Hybrid intelligence and model orchestration (2026-11-26, schema 6)
One cognitive pipeline with visible stages, a provider-agnostic model gateway with validated
output and recorded routing, state-grounded reference resolution and budgeted context assembly.
Record: `docs/MISSION-004.md`; ADR-0027/0028/0029.

### M5 — Persistent contextual memory (2026-11-26, schema 7)
Memory kinds and lifecycles, hybrid retrieval with optional embeddings, contradiction/correction
without silent overwrite, consolidation, sensitivity ceilings, transparency via CLI/API, and real
influence on intent, planning, context and answers. Record: `docs/MISSION-005.md`; ADR-0030.

### M6 — Research and information acquisition (2026-11-26, schema 8)
Provider-configured search, retrieval through the existing fetcher, per-claim attribution,
contradiction and gap reporting, honest failure without a provider, SSRF/injection/credential
defences, and integration into tools, planning, pipeline, memory, CLI and API. Record:
`docs/MISSION-006.md`; ADR-0031/0032.

### M7 — Computer and digital control (2026-11-26, schema 9)
One adapter-ordered control subsystem: real environment awareness, allow-listed argv-only
launches, allow-listed browser navigation, policy-gated actions with category refusals for
destructive/financial/communications/credentials, persisted observations, and honest refusal of
GUI/screenshot/clipboard/vision. Record: `docs/MISSION-007.md`; ADR-0033/0034.

### M8 — Perception and visual intelligence (2026-11-26, schema 10)
Real image inspection without a library, OCR behind a protocol (real engine or honest refusal),
lines/blocks/confidence, untrusted OCR text with injection flagging, resource caps and content-hash
caching, tools/planner/CLI/API integration, and an integrated acceptance suite A–G. Record:
`docs/MISSION-008.md`; ADR-0035; report: `docs/FINAL-REPORT.md`.

### M9 — Local voice as an interface (2026-11-26, schema 11)
Local ASR/VAD/TTS adapters behind availability probes, explicit microphone control, wake word /
push-to-talk / manual / session activation, immediate stop, interruption that keeps objectives
alive, no audio retention, and all turns through the existing pipeline. Record:
`docs/MISSION-009.md`; ADR-0036.

### M10 — Always-on proactive intelligence (2026-11-26, schema 12)
Persistent runtime with bounded ticks, permissioned monitoring, a 16-step event pipeline, attention
priorities with interruption cost and quiet hours, notification intelligence with honest channels
and at-least-once delivery, objective watch with backoff, and a model-free tick with a capped
escalation budget. Record: `docs/MISSION-010.md`; ADR-0037/0038.

## Proposed next: Missions 011–012
Integrated perception (image/screenshot understanding, OCR, UI perception, visual context,
regions, structured observations) within real hardware limits: OCR with text, positions, layout,
confidence and failure handling; inputs from user images and files; visual observations feeding
planning, computer control, research, context and verification; resource controls (model choice,
CPU/GPU, memory, timeouts, resolution, caching, fallback); visual content untrusted (OCR text never
grants authority); eval for accuracy, interpretation, structured extraction, integration,
availability, resources, security and recovery. Then Missions 009–012 (scheduled/reactive
autonomy, sandboxed execution, connector breadth and calibration), and the final integrated
acceptance run (scenarios A–G).

## Next, in priority order
Ordered by dependencies, usefulness, risk and cost.

| ID | Item | Why now | Exit criteria |
|---|---|---|---|
| R1 | **Reproducible verification**: restore GitHub Actions (billing — owner action), add a `-W error::ResourceWarning` 3.13 job, run the suite on Termux. | Compatibility claims for 3.10/3.13/Android are currently unverified. | CI green on 3.10–3.13; Termux run recorded in STATUS. |
| R2 | **Voice companion (Android)** — *implemented 2026-10-17, simulated-device tests only*: `jarvis voice` loop using Termux:API (`termux-speech-to-text` → kernel → `termux-tts-speak`) behind a capability probe. Remaining: real-device verification, wake word / push-to-talk, desktop speech backends. | Highest user value ("speak naturally"); no new Python dependencies; kernel unchanged. | Real-device transcript recorded in STATUS; recognition errors handled (confirmation before writes from low-quality transcripts). |
| R3 | **EXP-002 semantic retrieval**: build retrieval_v2 (more paraphrases, scope-sensitive queries); compare FTS5 vs a small local embedding model (via Ollama `/v1/embeddings` or similar) vs hybrid. | Paraphrase recall ≈0/3 is the measured weakness. | Adopt only if Recall@5 on paraphrases improves with no regression on retrieval_v1 and acceptable phone latency. |
| R4 | **Plans that survive failure** — *delivered by M2 + M3*: step records with preconditions, expected output, criteria, budget and stopping conditions; bounded in-place replanning (M2); structural re-decomposition with carried-over evidence (M3); resumption at the first unverified step. Remaining: automatic resumption of scheduled work after a restart without an operator poke, and a durable step journal that can prove a step ran. | Builds on the journal and evidence rules. | Met for re-decomposition; the journal work moves to Mission 004. |
| R11 | **Real capability expansion for objectives** — *delivered by Mission 003 (2026-11-26)*: read-only workspace intelligence (`stat`/`find`/`search`/`summarize`), one allow-listed GET reader behind the egress guard (`web.get`/`web.summarize`), structural re-decomposition, a persistent priority/deadline/recurrence scheduler, objective leases with fencing tokens, and adversarial injection fixtures proving external text is data. Remaining: a **search provider** (`web.search`) and live-network verification. | M2 was limited by what JARVIS could do, not by how it planned. | Met: six new tools, each with policy, verification and tests; no regression in the M2 metrics; 28-scenario evaluation. |
| R5 | **Sandboxed job runner**: subprocess execution with timeouts, resource limits, cancellation; git-worktree based code changes with test gates. | Enables coding assistance and true cancellation. | No in-process side effects for long jobs; cancel kills the job; outcome journaled. |
| R6 | **Reasoning strategy selector**: route problems to deterministic tools, search, or model drafting + independent verification, by risk and verifiability; record which strategy was used. | Spec §5.5/E1; reuses verification hooks. | Fixed problem set with independently checkable answers; per-strategy accuracy reported. |
| R7 | **Self-model calibration and resources**: track correction rates per source/kind to calibrate confidence labels; CPU/RAM/storage reporting; provider reachability probe on demand. | Makes uncertainty statements evidence-based. | Calibration table in STATUS; no fabricated precision. |
| R8 | **Consolidation**: periodic, evidence-preserving summaries of sessions and recurring facts; duplicate detection; obsolete-information flags; FTS5 `secure-delete` when SQLite ≥3.42. | Keeps memory useful as it grows. | Summaries never change epistemic status; originals recoverable. |
| R9 | **Interfaces**: browser dashboard with real status only (auth + CSRF already partly in place); daily briefing with notification limits. | Visibility for non-CLI use. | No fabricated indicators; same API contracts. |
| R10 | **Learning pipeline**: learning-candidate records, isolated experiments on branches/worktrees, fixed regression + safety suites, human approval, rollback. | Spec Part 6; only after R1–R7 make measurement trustworthy. | Pipeline demonstrated on one procedural improvement with baseline comparison. |

### Follow-ups from the pre-release audit (2026-10-17)
- Let the user resolve an `interrupted` operation's unknown outcome (record what actually
  happened as user-provided evidence), instead of it staying unknown forever.
- A command to erase or suppress conversation turns the user selects. The forget report
  lists the ids of unlinked messages that still mention the memory, so they could be
  offered for deletion.
- `jarvis doctor --fix-permissions` for data directories created before JARVIS tightened them.
- Backup retention and encryption; offer to remove pre-migration backups after a forget.
- Enable FTS5 `secure-delete` once SQLite ≥ 3.42 can be required (R8).

### M11 — Unified integration (2026-12-03, schema 12)
One capability registry (54 entries, live statuses), one aggregated diagnostics report, and the
owner interface that was missing: a six-view local dashboard served by the product. `jarvis up`
starts API + dashboard + scheduler + runtime; `serve` respects the kill switch. Six integrated
workflows A–F (`jarvis eval integration`). See `docs/MISSION-011.md`, `docs/PRODUCT.md`.

### M12 — Hardening, product experience and release (2026-12-03, schema 12)
Security audit against real paths (one honesty defect fixed, one 500 fixed, token no longer printed
to logs), twelve failure-injection tests, restart/persistence and kill-switch verification, measured
idle resources and a 5-minute soak, packaged wheel + per-user installer + systemd/Termux units,
backup/restore, and documentation. Released as **1.0.0rc1**, a release candidate. See
`docs/MISSION-012.md`, `docs/SECURITY-AUDIT.md`, `docs/SOAK-REPORT.md`.

### Remaining before 1.0.0
1. 24–72 h soak on the target host (tool: `python -m jarvis.soak`).
2. Voice verified with real microphone/ASR/TTS hardware.
3. Dashboard reviewed in a desktop browser (this environment has no browser binary).
4. systemd/Termux unit run as a service on the target host.
5. Owner decision on merging PR #3; publish an artifact if distribution is wanted.
6. Optional: vision model, semantic embeddings, native desktop shell (R9 remains partially open).

## Not planned without new justification
Training a foundation model; autonomy levels 4–5; arbitrary shell execution by the
model; financial or physical actuation; multi-agent decomposition.
