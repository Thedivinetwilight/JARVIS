# What JARVIS is, as a product

_Status: Mission 011 deliverable. Every statement below is tied to code that exists in this
repository and, where marked, to a test that exercises it. Nothing in this document describes a
native desktop app, because one was not built._

## 1. The product in one paragraph

JARVIS is a **local personal cognitive service** for one owner. It runs on the owner's machine as a
single foreground process (`jarvis up`) that serves an authenticated HTTP API and a web dashboard,
and runs the scheduler and the proactive runtime in the same process. The owner talks to it through
the dashboard (`http://127.0.0.1:8765/ui`), the CLI (`jarvis chat`), or the API. It remembers things
with provenance, turns multi-step requests into objectives that are planned, executed, verified and
recorded, watches only the sources the owner explicitly enabled, and reports what it actually did.
It has no cloud account of its own, no telemetry, and no ability to grant itself permissions.

It is **not** a native desktop application, not a mobile app with an app-store install, not a
cloud assistant, and not a general-purpose autonomous agent. Those are separate products.

## 2. Architecture at a glance

```
                        owner (single user, single machine)
                          │                 │
             ┌────────────┴───┐      ┌──────┴─────────┐
             │ Web dashboard  │      │ CLI / terminal │
             │ /ui (static)   │      │ `jarvis …`     │
             └───────┬────────┘      └──────┬─────────┘
                     │  fetch + Bearer token│  in-process calls
                     ▼                      ▼
        ┌──────────────────────────────────────────────────────┐
        │  Local HTTP API (127.0.0.1, stdlib http.server)      │
        │  token auth · per-client scopes · Host/Origin checks │
        │  /v1/diagnostics · /v1/ask|pipeline · /v1/objectives │
        │  /v1/memory · /v1/events · /v1/notifications · …     │
        └───────────────┬──────────────────────────────────────┘
                        │ (same process)
        ┌───────────────▼──────────────────────────────────────┐
        │  One cognitive runtime                               │
        │  kernel cycle · pipeline · objectives/plans           │
        │  memory · research · workspace · computer            │
        │  perception · voice · notifications · attention      │
        │  policy/permissions · operations journal · events    │
        └───────┬─────────────┬──────────────┬─────────────────┘
                │             │              │
        SQLite database   local adapters   optional model provider
        (schema 12, WAL)  (arecord/espeak/ (Gemini / OpenAI-compatible;
        owner-only 0600)   tesseract/…,     network must be enabled)
                            notify-send,
                            Termux API)
```

The proactive runtime is a **thread inside the same process**, not a second service:

```
jarvis up ──► HTTP server thread(s)  ──► /ui + /v1/*
          ├─► scheduler thread       ──► due schedules (persistent)
          └─► runtime thread loop    ──► tick: scheduler → monitors → events →
                                          notifications → objective watch
```

## 3. What the owner actually gets

| Capability | Classification | What that means here |
|---|---|---|
| Local web dashboard (`/ui`) | **Fully implemented** | Six views over the real API: Conversation, Objectives, Memory, Activity, System, Settings. Served by the same process; token pasted once per tab; dark/light; empty/loading/error states. Tests: `tests/test_ui.py`, DOM smoke test in the mission record. |
| Local HTTP API | **Fully implemented** | 60+ routes, bearer token, scoped device tokens, Host/Origin defences, size limits. Tests: `tests/test_api.py`, `tests/test_api_scopes.py`. |
| CLI | **Fully implemented** | `jarvis init|up|ui|ask|chat|objective|memory|events|runtime|diagnostics|doctor|backup|restore|eval|serve|…`. Tests: `tests/test_cli.py`, `tests/test_lifecycle.py`. |
| Text conversation | **Fully implemented** | Deterministic interpreter always; free-form replies when a model provider is configured. |
| Voice conversation | **Partial** | Full local loop exists (`jarvis voice`, `VoiceSession`). This machine has no microphone, recogniser or synthesiser, so end-to-end voice was exercised with deterministic stand-ins. On a host with `arecord` + `whisper`/`vosk` + `espeak`/`piper` it runs for real; not verified on such a host here. |
| Proactive runtime (monitoring, notifications, scheduling, objective watch) | **Fully implemented** | Bounded ticks, persisted kill switch, at-least-once delivery, dedupe, ≤6 model escalations/hour. Tests: `tests/test_runtime.py`, `tests/test_scheduler.py`, runtime acceptance. |
| Desktop notifications | **Partial** | `notify-send`, Termux:API and voice channels are used when installed; on this machine none are, so the local inbox is the only channel and the inventory says so. |
| Background service / autostart | **Partial** | Runs as one foreground process; a systemd user unit and Termux runit script are provided. The unit was syntax-checked (`systemd-analyze verify`) but not run under systemd in this headless sandbox. |
| Research from the web | **Partial** | Allow-listed GET and a search endpoint when configured; no search engine bundled, no JavaScript rendering, network off by default. |
| Workspace intelligence | **Fully implemented** | Read-only list/find/search/read/summarise within configured roots. |
| Computer control | **Partial** | Launch allow-listed programs and observe; no shell, no arbitrary command execution. |
| Vision | **Partial** | Real image inspection (format, size, pixels, hash). OCR needs `tesseract` (not installed here) and there is no vision model; both are reported as unavailable. |
| Native desktop app (Electron/Qt/tray) | **Not built** | Explicitly rejected for 0.9/0.10: it would add a GUI toolchain and an installer without adding capability. See §7. |
| Mobile app | **Not built** | Termux adapters exist for voice and notifications; nothing has been run on a phone in this project. |
| Wake-word / always-listening | **Not built** | Deliberately excluded by the privacy boundary (no always-on microphone). |
| Cloud sync / multi-device | **Not built** | Single local database; no sync service. |

## 4. Startup, state and shutdown (§11.8 answers)

1. **Startup order.** `jarvis up` → configuration is loaded and validated (`.env`, `JARVIS_*`) →
   database opens, forward migrations run (a backup is taken if a migration is needed) → the
   application object is built (policy, tools, memory, research, perception, voice inventory,
   runtime) → the API token is loaded/created (0600) → the HTTP server binds loopback → the
   scheduler thread starts → the runtime is enabled (explicit `up` intent) and its thread starts →
   the dashboard URL is printed.
2. **What stays running.** One process, three kinds of threads: HTTP request threads, one scheduler
   thread, one runtime thread. No cron job, no separate daemon, no external queue.
3. **What the owner opens.** A browser at `http://127.0.0.1:8765/ui` (printed by `jarvis up`), or
   `jarvis chat` in a terminal. `jarvis ui` reprints the link.
4. **How the UI talks to the backend.** Static assets are served by the same server; the page calls
   `/v1/*` with `Authorization: Bearer <token>` and `Content-Type: application/json`. The token is
   pasted once, kept in `sessionStorage` for that tab, and can be delivered in the URL fragment
   (`#token=…`) which browsers never send to the server or in a `Referer`.
5. **How voice reaches cognition.** A voice turn is just a text turn with an audio front end:
   capture → VAD → ASR → the same kernel/pipeline → optional TTS of the answer. It cannot grant a
   permission; recognised text is treated as untrusted input. On this machine the front end is
   unavailable and reported as such.
6. **How notifications arrive.** The runtime classifies an event, the attention policy decides
   whether to interrupt, and the notification service writes an inbox row then tries installed
   channels (`notify-send`, Termux API, voice). The dashboard Activity view lists the inbox and
   allows acknowledgement. Delivery is at-least-once; no exactly-once claim is made.
7. **What happens when the UI closes.** Nothing. The browser is a client; the service keeps
   running, the runtime keeps ticking, and reopening the dashboard re-reads live state.
8. **What happens after a reboot.** The process is not running unless a service manager starts it.
   With the provided user unit it starts at login (`systemctl --user enable jarvis.service`). After
   any restart, the database is re-opened, interrupted operations are marked with unknown outcome
   (never retried silently), the runtime resumes the same queue, and the same tick counter
   continues. This is tested in `tests/test_lifecycle.py` and the runtime acceptance suite.
9. **How to stop it.** `Ctrl+C` in the terminal (graceful: runtime loop stops, scheduler stops,
   server closes), or `systemctl --user stop jarvis.service`. To stop *proactive work* while keeping
   the API and UI alive, use the persisted kill switch: `jarvis runtime stop` or System → Pause.
10. **How to check health.** `jarvis diagnostics` (or System view, or `GET /v1/diagnostics`):
    runtime, scheduler, objectives, memory, monitors, notifications, attention, voice, capability
    registry, resources, recent failures, recovery state, with issue severities.
11. **How to configure it.** Environment variables / `.env` for configuration (documented in
    CONFIGURATION.md), CLI flags for `up`/`serve`, and the Settings view for attention preferences
    that are stored in the database. There is no configuration UI for secrets: keys stay in the
    environment.
12. **Where data lives.** `$JARVIS_HOME` (default `~/.jarvis`), owner-only (`0700`, database
    `0600`): `jarvis.sqlite3` (+ WAL/SHM), `api_token`, `server_secret`, `voice_cache/`,
    `backups/`. The workspace (`$JARVIS_WORKSPACE`) holds owner files and is only read.

## 5. Honest states in the interface

Every control maps to a route. Unavailable things are shown as unavailable with the probe's reason:

* no model provider → "deterministic responses only";
* no microphone/ASR/TTS → Voice components listed with per-adapter reasons, capture never started;
* no OCR/vision model → OCR reported unavailable (System → Voice and models; `/v1/vision/backends`);
* no notification channel → inbox only, inventory lists each channel and why it is off;
* paused runtime → chip says "runtime paused" and diagnostics says the kill switch is on;
* failed request → the API error text is shown, with a collapsed evidence block (route, status,
  verification, stage list), never a fabricated success.

## 6. Quality gates for this product surface

* `tests/test_ui.py` — assets, CSP, no data in the public shell, traversal refusal, token requirement,
  opt-in proxy host, foreign-origin refusal.
* `tests/test_lifecycle.py` — real `up` process over HTTP, graceful SIGTERM, restart persistence,
  kill switch persistence, `serve` never overriding the switch.
* `tests/test_diagnostics.py` — every subsystem reported, absent hardware is `info`, corruption is
  `error`, registry fields complete and statuses live.
* `tests/test_backup.py` — snapshot, restore, safety copy, refusals.
* DOM smoke test (jsdom, recorded in `docs/MISSION-011.md`) — every view renders, chat round-trip
  works, no JS errors.

## 7. Interface options considered (Mission 011 requirement)

| Option | What it would mean | Cost | Verdict for 1.0.0rc1 |
|---|---|---|---|
| **A. Native desktop app** (Electron/Qt/Tauri + tray) | True app window, tray icon, native notifications, auto-update | A GUI toolchain, a build/release pipeline per OS, a much larger install, new security surface (renderer privileges, update feed). Cannot be tested in this headless sandbox (no display, no browser). | **Rejected** — cannot be built *and verified* here; shipping an unverified installer would violate the honesty rule. Kept as a possibility once a desktop host and packaging pipeline exist. |
| **B. Local web app only** | Browser-only dashboard | Smallest surface; no offline shell; no tray | **Chosen as the primary UI** (implemented), because the backend is already a local HTTP service and the UI can be verified with real HTTP tests. |
| **C. Hybrid: local web + CLI + service** | One service, two front ends, optional supervisor | Slightly more documentation; two front ends to keep consistent | **Chosen overall.** The CLI is the recovery path when the browser or the service is unavailable, and it is what the tests can drive end-to-end. |
| **D. CLI-first only** | No graphical interface | Cheapest, but the directive explicitly requires a real user interface and it is a worse product for memory/objective browsing | **Rejected as the only interface**; the CLI remains a first-class front end (Option C). |

The decision is recorded as ADR-0039. What was **not** chosen is stated in the product itself: the
dashboard is a local web app, not a desktop app, and the README says so.
