# Mission 011 — Unified Integration

_Branch `arena/0680961f-jarvis` · version 1.0.0rc1 · schema 12 (unchanged) · carried out 2026-12-02/03_

## Why this mission existed

Missions 001–010 produced nineteen working subsystems. They shared a database, a policy engine and
a kernel, but there was no single answer to three owner questions:

1. *"What can this thing actually do right now?"* — three partial answers existed (tool descriptions,
   a hard-coded capability matrix, per-subsystem probes).
2. *"How is it doing?"* — `jarvis doctor` checked the database and configuration, not the runtime,
   the monitors, the queue or the failures.
3. *"How do I use it?"* — there was an API and a CLI, and no interface a person would choose to use.

Mission 011 delivered those three answers without adding a new intelligence, a new daemon or a new
database schema.

## What was built

### 1. One capability registry (`src/jarvis/registry.py`)

Every subsystem and every tool is now described with the same twelve fields: `name`, `kind`,
`description`, `input`, `output`, `permissions`, `resources`, `execution`, `failure`,
`verification`, `status`, `reason`.

* 19 subsystem entries (model gateway, kernel, objectives, memory, research, workspace, computer,
  perception, voice, monitoring, events/attention, notifications, scheduling, runtime, policy,
  storage, API, dashboard, CLI) plus all 35 executable tools = **54 entries**.
* Status is derived from the live process: `model.gateway`, `voice.session` and `perception` are
  `unavailable` here with the probe's own reason; everything else is `available` with observed
  counts.
* Exposed as `GET /v1/capabilities` → `registry`, `jarvis capabilities --registry`, and the System
  view of the dashboard.
* The old matrices (`mission_003` … `mission_008`) remain for history; the new registry is the
  single current answer.

### 2. One diagnostics report (`src/jarvis/diagnostics.py`)

`jarvis diagnostics`, `GET /v1/diagnostics`, and the System view all read the same aggregate:
runtime (kill switch, tick counts, delivery guarantee), scheduler, objectives (statuses, outcomes,
approvals), memory (active/archived/conflicts/FTS), monitors (enabled/failing/unavailable with
reasons), notifications (queue, channels, observations), attention (quiet hours, budget), voice
(per-component availability), capabilities (tools + registry), resources (RSS, threads, CPU seconds,
database bytes), recent failures, recovery at startup.

Issue severities are deliberately narrow: corruption, foreign-key violations and failing monitors
are `error`/`warning`; absent hardware and a missing model key are `info`, because they describe the
machine rather than a fault. The report takes ~30–55 ms.

### 3. The missing interface (`src/jarvis/ui/`)

A six-view dashboard served by the product itself at `/ui`:

| View | Reads | Writes |
|---|---|---|
| Conversation | `POST /v1/pipeline` | same |
| Objectives | `GET /v1/objectives` | create, cancel, resume |
| Memory | `/v1/memory/stats`, `/items`, `/search`, `/brief` | forget (reason required), consolidate |
| Activity | `/v1/notifications`, `/v1/events`, `/v1/events/observations` | acknowledge, deliver |
| System | `/v1/diagnostics`, monitors, runtime | enable/disable source, tick, pause/start |
| Settings | `/v1/attention`, `/v1/notifications/inventory` | attention preferences, stop runtime |

Design and security properties:

* vanilla ES2020, no framework, no build step, no third-party origin (CSP `default-src 'self'`);
* token in the URL fragment or pasted once, kept in `sessionStorage` (never `localStorage`);
* data is rendered with `textContent`/DOM nodes, never `innerHTML` from API data;
* the public shell contains no owner data and no token; static assets are served from a fixed
  whitelist so traversal cannot reach source files;
* dark/light theme, keyboard focus states, `aria-live` chat log, skip link, reduced-motion support,
  honest empty/loading/error states, and unavailable capabilities shown with their reasons.

### 4. One way to run it (`jarvis up`, `serve` changes)

* `jarvis up` starts API + dashboard + scheduler + runtime in one foreground process, enables the
  runtime (explicit owner intent), prints the dashboard link and a token file path.
* `jarvis serve` keeps the API-only behaviour but now also runs the runtime **only if it is already
  enabled**; `--no-runtime` disables that. The kill switch is never re-armed by `serve`.
* `jarvis ui` reprints the link for a running service.
* Graceful shutdown on `Ctrl+C`/SIGTERM: runtime loop → scheduler → HTTP server, leaving the
  persisted kill switch untouched.
* The token is only put in the printed URL when stdout is a terminal; under a service manager the
  URL stays clean and the owner pastes the token from the 0600 file.

### 5. Integrated workflows A–F (`src/jarvis/integration_eval.py`)

`jarvis eval integration` runs six end-to-end workflows and reports 5 real / 1 simulated:

| ID | Workflow | Result |
|---|---|---|
| A | research (loopback search + page) → objective → verified task creation | real, passed |
| B | voice turn (scripted ASR/TTS) → kernel → workspace read → verification | simulated front end, real cognition/execution |
| C | injected runtime phase fault → degraded tick recorded → next tick recovers → visible in events and diagnostics | real, passed |
| D | image inspection (real PNG) + OCR attempt with honest `unavailable` | real inspection, absent engine reported |
| E | objective created without execution → process restart → resume → single verified action | real, passed |
| F | duplicate notification dedupe, status consistency, no exactly-once claim | real, passed |

### 6. Lifecycle of a request (implemented, not aspirational)

`receive → interpret → resolve references → memory → context → objective → constraints →
capabilities → model → plan → validate → execute → observe → evaluate → replan → verify → memory
update → communicate → monitor`

This is the pipeline/kernel path, but it is not a rigid sequence: the kernel can answer
deterministically without a model, an objective can branch into a plan with parallel-safe steps, a
failed step can be replanned (bounded), a policy denial is never replanned, and the runtime can
escalate a stalled objective into a bounded objective instead of calling a model on a timer.

## Evidence

* New tests: `tests/test_ui.py` (8), `tests/test_diagnostics.py` (9), `tests/test_lifecycle.py` (2),
  `tests/test_integration_eval.py` (3), `tests/test_backup.py` (6, shared with Mission 012),
  `tests/test_failure_injection.py` (12, shared with Mission 012).
* Full suite: **686 passed** (see STATUS for the timestamped run).
* `jarvis eval integration` → 6/6, 5 real, 1 simulated.
* DOM smoke test (jsdom 24, outside the repo): every view switched, chat round-trip rendered,
  zero JS errors, 11 API calls observed. Screenshot not produced: no browser binary exists in this
  sandbox, so visual verification is limited to the DOM and the CSS review.
* HTTP checks against a live `jarvis up`: `/` → 302 `/ui`, shell 200 with CSP and
  `X-Frame-Options: SAMEORIGIN`, assets 200, traversal 401, `/v1/diagnostics` 401 without token and
  200 with it, foreign Host 403.

## Decisions

* **ADR-0039** — hybrid product: local web dashboard + CLI + one service; no native desktop app in
  1.0.0rc1.
* **ADR-0040** — one capability registry with live statuses, replacing partial matrices as the
  current answer.
* **ADR-0041** — the dashboard is served by the product (no separate web server, no build pipeline).
* **ADR-0042** — `up` starts proactive work, `serve` respects the persisted switch.

## Limits (honest)

* No browser binary in this environment: the UI was verified by HTTP tests and a jsdom DOM run, not
  by a human looking at pixels here. The owner can open it directly.
* Voice remains unavailable on this machine; workflow B is labelled simulated.
* No new migrations were required: Mission 011 added no persistent state. Schema stays at 12.
* The capability registry's `output` descriptions are declared shapes enforced by the route/tool
  validators, not generated JSON-Schema documents. That distinction is stated in the registry note.
