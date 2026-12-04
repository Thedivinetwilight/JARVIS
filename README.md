# JARVIS

**A persistent, permissioned personal cognitive system** — it remembers what you tell it
(with provenance and corrections), tracks goals and tasks with evidence, keeps an auditable
record of everything it does, and picks up where you left off. Standard library only;
Python 3.10–3.13 (CI matrix green); designed to run on a laptop or Android/Termux (not yet run
there — see STATUS).

> Release: **1.0.0rc1 — Genesis 0.1**, built on Core v0.2, with Missions 001–012 (consolidation,
> objectives, grounding, cognitive pipeline, persistent memory, research, digital control,
> perception, local voice, always-on proactive runtime, unified integration and hardening),
> schema version 12. **This is a release candidate, not a 1.0.0 claim** — see
> [docs/REPORT-011-012.md](docs/REPORT-011-012.md) for what is verified and what is not.
> Without a language model JARVIS still works (deterministically); with one configured it
> can also hold free-form conversation. See [docs/STATUS.md](docs/STATUS.md).

## What it does today
- **Continuity:** persistent identity, sessions, and an experience log; `where were we?`
  rebuilds context after a restart (goals, progress, blockers, pending approvals,
  interrupted work, last session, recent ideas).
- **Memory you control:** `remember that …`, `idea: …`, corrections (`actually, …`,
  `correct #3 to …`) that keep history, conflicts kept visible, export, and `forget #N` /
  `forget my …` (with approval), which erases the memory and the copies JARVIS made of it
  from the database. Backups made earlier, exports and the storage hardware are outside its
  reach, and it says so — see [SECURITY](docs/SECURITY.md).
- **Goals and tasks:** `goal: … ; steps: a; b; c`, dependencies, blockers; a task is done
  only with your confirmation or a verified tool result.
- **Honest actions:** every operation is journaled before it runs and reported as
  requested / attempted / executed / observed / verified; crashes never turn into "success".
- **Safety:** network off by default; model suggestions wait for approval; irreversible
  operations need approval; secrets are redacted; the local API requires a token and
  rejects cross-site requests.
- **Emotional context:** stated feelings shape tone; guesses from wording are never
  asserted as facts; appraisals are private and expire.
- **Reminders:** `remind me to call mom in 2 hours` creates a persisted reminder; if you give
  no time it asks for one instead of guessing. Devices poll their own queue
  (`GET /v1/reminders/inbox`) and acknowledge; nothing is pushed.
- **Plans:** persisted multi-step plans (`jarvis plan list|show|execute`) run through the same
  permission-checked registry, retry transient failures a bounded number of times, pause for
  approval when a step is not allowed yet, and recover interrupted steps after a crash.
- **Objectives:** `jarvis objective "remember that the release is on friday; create a goal
  called launch"` — JARVIS interprets the request, retrieves a little relevant memory, plans
  (deterministically, or with a validated model plan), executes with dependencies, repairs a
  failure once, verifies completion from recorded evidence, and reports one of seven explicit
  outcomes (`completed`, `partially_completed`, `failed`, `blocked`, `needs_approval`,
  `cancelled`, `awaiting_information`). It says `blocked` for things it cannot do — web
  research, for example — instead of pretending. `jarvis eval objectives` runs the 28-scenario
  suite.
- **Workspace intelligence:** `jarvis objective "find documents about the release and summarize
  them"` searches *your* files — read-only, inside configured roots, with credentials, binaries
  and symlinks refused, bounded scans, and provenance on every result.
- **Allow-listed retrieval:** `jarvis objective "summarize https://example.com/notes"` fetches one
  page from a host you allow-listed (`JARVIS_ALLOWLIST`) as `text`, with SSRF checks after DNS,
  per-hop redirect revalidation, byte/time caps and an untrusted-data label. Nothing it reads can
  become an instruction.
- **Research:** configure a search endpoint (`JARVIS_SEARCH_URL`, or `JARVIS_SEARCH_GITHUB`) and
  `jarvis research "when does the deploy window open?"` decomposes the question, searches, fetches
  pages through the same allow-listed fetcher, attributes every claim to a source, reports
  contradictions and gaps, and stores the session. With no provider it says so instead of
  inventing an answer; local workspace documents are used only when labelled as *not* web search.
  `jarvis eval research` runs the 17-scenario suite.
- **Cognitive pipeline:** every request is interpreted against conversation, objectives, actions,
  workspace, memory, capabilities, preferences and risk; "this"/"continue"/"the usual" are
  resolved from real state (or clarified, never guessed); context is assembled under a budget with
  provenance; a provider-agnostic gateway picks the model or decides that rules suffice.
- **Digital control:** `jarvis computer env` reports the real machine (platform, display,
  allow-listed programs, which adapters exist); `jarvis computer run "run echo hi"` launches an
  allow-listed program with an argv vector (no shell, workspace-confined, timeout, capped output);
  `jarvis computer browser URL` reads an allow-listed page. Destructive, financial, communications
  and credential actions are refused by category, GUI/screenshot/clipboard are refused with
  reasons in a headless build, and every action is journalled with its observation and
  verification. `jarvis eval computer` runs the 14-scenario suite.
- **Perception:** `jarvis vision inspect shots/screen.png` reports real image metadata (format,
  dimensions, hash) parsed from the file; `jarvis vision ocr …` runs a local `tesseract` engine when
  it is installed (and says so when it is not); `describe` refuses because no vision model is
  configured. OCR text is untrusted: it is fenced, injection markers are flagged, and no image can
  approve an operation. `jarvis eval vision` runs the 13-scenario suite.
- **Memory that is used:** five memory kinds with provenance, hybrid retrieval (lexical, recency,
  importance, entity, project, optional local embeddings), contradiction and correction without
  silent overwrite, consolidation, briefs, and `jarvis memory inspect|related|stats|forget`.
  `jarvis eval memory` runs the 13-scenario suite.
- **Scheduling:** `jarvis schedule add "what time is it" --cadence daily --max-runs 7` stores a
  schedule; `jarvis schedule tick` (or `jarvis serve`, which ticks every 15 s) dispatches due work
  by priority and deadline. One objective per slot is enforced by a database index, and a
  scheduled write still waits for your approval.
- **Scoped devices:** pair a phone or another machine with a single-use code; it receives a
  token limited to the scopes in its manifest, revocable immediately, stored only as a digest.
- **Default-deny egress:** every non-loopback socket connection is refused unless the code
  path declared exactly that destination (model providers are the only such path).
- **Models are optional and replaceable:** Gemini (opt-in, header auth) or any local
  OpenAI-compatible server such as Ollama.

## Quick start
```bash
python -m venv .venv && . .venv/bin/activate      # Termux can use its own Python
python -m pip install -e ".[dev]"
cp .env.example .env                               # optional; defaults are local + offline
jarvis up                                          # API + dashboard + scheduler + runtime
```
`jarvis up` prints a dashboard link such as `http://127.0.0.1:8765/ui#token=…` (the token is
printed only on a terminal; otherwise read `~/.jarvis/api_token`). The dashboard has Conversation,
Objectives, Memory, Activity, System and Settings views, all driven by the same API. Prefer the
terminal? `jarvis chat` gives the same agent without a browser. See
[docs/INSTALLATION.md](docs/INSTALLATION.md) and [docs/PRODUCT.md](docs/PRODUCT.md).

```bash
```
you › goal: build the irrigation prototype; steps: choose sensors; design power budget; write firmware
jarvis › Goal #1 created: "build the irrigation prototype". Steps: #1 choose sensors; #2 design power budget; #3 write firmware.
you › remember that the irrigation pump draws 2A at 12V
jarvis › Noted as memory #2 (recorded as your statement; I haven't verified it independently).
you › done with task 1
jarvis › Marked task #1 done — your confirmation is recorded as the evidence. Goal #1: 1/3 done. Next: task #2 "design power budget".
you › task 2 is blocked by waiting for the pump datasheet
jarvis › Task #2 marked blocked (waiting for the pump datasheet). Goal #1: 1/3 done. Next: task #3 "write firmware".
--- next day, new process ---
you › where were we?
jarvis › Goal #1: "build the irrigation prototype" — 1/3 tasks done (33.3%).
  ✓ task #1 choose sensors (you confirmed)
  ✗ task #2 design power budget (blocked: waiting for the pump datasheet)
  · task #3 write firmware
Next: task #3 "write firmware".
```
(Transcript from a real run, lightly trimmed.)

Voice (Android/Termux with the Termux:API app): `jarvis voice` — listens, runs the same cycle,
speaks the answer (tested with simulated Termux commands; not yet on a real device).

Other commands: `jarvis ask "…"`, `resume`, `goal add|list|show`, `task add|list|status|depend|block`,
`memory save|search|correct|history|forget|conflicts|resolve|export|list|inspect|related|brief|consolidate|stats`,
`ops`, `approve N`, `deny N`, `trace`, `events`, `state`, `capabilities`, `identity`, `doctor`,
`eval retrieval|objectives|cognition|memory|research|computer|vision|acceptance`, `pair code|list|revoke`, `reminder add|list|due`,
`plan list|show|execute`, `objective "…"` (`--list`, `--show ID`, `--resume ID`, `--cancel ID`,
`--plan-only`, `--budget`, `--priority`, `--deadline`), `research "question"` (`--show`, `--list`,
`--max-sources`, `--json`), `computer env|plan|run|browser|sessions|show`, `vision inspect|ocr|describe|observations|backends`,
`context "…"`, `serve`.

The loopback API (`jarvis up` / `jarvis serve`) also serves the dashboard at `/ui` and exposes
`GET /health`, `/v1/diagnostics`, `/v1/status`, `/v1/state`, `/v1/goals`,
`/v1/tasks`, `/v1/operations`, `/v1/events`, `/v1/capabilities`, `/v1/manifests`, `/v1/clients`,
`/v1/memory/search?q=`, `/v1/reminders`, `/v1/reminders/due`, `/v1/reminders/inbox`,
`/v1/plans`, `/v1/plans/<id>`, `/v1/objectives`, `/v1/objectives/<id>` (objective, plan,
verification, answer, events), `/v1/audio/capabilities`, `/v1/audio/sessions/<id>`,
`/v1/cycles/<id>`, `POST /v1/ask`, `POST /v1/pairing`, `POST /v1/clients/pairing`,
`POST /v1/clients/<id>/revoke`, `POST /v1/reminders`, `POST /v1/reminders/inbox/<id>/ack`,
`POST /v1/plans`, `POST /v1/plans/<id>/execute`, `POST /v1/objectives`,
`POST /v1/objectives/<id>/cancel|resume`, `POST /v1/audio/sessions`,
`POST /v1/audio/sessions/<id>/audio|end`, `POST /v1/operations/<id>/approve|deny`,
`/v1/memory/{items,brief,stats}`, `/v1/memory/items/<id>[/related]`,
`POST /v1/memory/{consolidate,forget}`, `/v1/pipeline/runs[/<id>]`, `/v1/models`,
`POST /v1/pipeline`, `/v1/research`, `/v1/research/<id>`, `POST /v1/research`,
`/v1/computer/env`, `/v1/computer/sessions[/<id>]`, `POST /v1/computer/run`,
`/v1/vision/backends`, `/v1/vision/observations[/<id>]` and `POST /v1/vision/ocr`.
Full reference: [docs/API.md](docs/API.md).

Two kinds of bearer token are accepted: the operator token in `~/.jarvis/api_token`, and
scoped per-client tokens obtained by pairing. Every route except `GET /health` and
`POST /v1/pairing` needs a token; every route also needs the matching scope. JARVIS keeps its
data directory and files readable only by you.

Using a model: set `JARVIS_OPENAI_BASE_URL=http://127.0.0.1:11434/v1` and
`JARVIS_OPENAI_MODEL=<model>` for a local Ollama server, or `JARVIS_NETWORK_ENABLED=true`
plus `JARVIS_GEMINI_API_KEY` for Gemini. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Development
```bash
python -m pytest                     # 705 tests (acceptance tests in tests/acceptance)
python -m jarvis eval retrieval      # EXP-001 on the pinned evaluation set
python -m jarvis eval objectives     # 28-scenario objective suite
python -m jarvis eval cognition      # 13-scenario cognition suite
python -m jarvis eval memory         # 13-scenario memory suite
python -m jarvis eval research       # 17-scenario research suite (real search + pages)
python -m jarvis eval computer       # 14-scenario control suite (real subprocesses, policy)
python -m jarvis eval vision         # 13-scenario perception suite (labels simulated OCR)
python -m jarvis eval runtime-acceptance  # runtime scenarios A-I
python -m jarvis eval integration    # end-to-end workflows A-F across subsystems
python -m jarvis eval acceptance     # integrated scenarios A-G
python -m jarvis eval voice          # 14-scenario voice suite (3 real, 11 simulated)
python -m jarvis eval monitor        # 18-scenario monitoring/attention/runtime suite
python -m compileall -q src
```

## Documentation

- **Operating JARVIS** — installation, configuration, start/stop, approvals, kill switch,
  backup/restore and troubleshooting: [docs/OPERATIONS-RUNBOOK.md](docs/OPERATIONS-RUNBOOK.md).
- **Handover record** — repository, merge, CI, soak and limitation verification:
  [docs/REPORT-015.md](docs/REPORT-015.md).

[STATUS](docs/STATUS.md) · [AUDIT](docs/AUDIT.md) · [COGNITIVE ARCHITECTURE](docs/COGNITIVE_ARCHITECTURE.md) ·
[ARCHITECTURE](docs/ARCHITECTURE.md) · [DECISIONS](docs/DECISIONS.md) · [ACCEPTANCE](docs/ACCEPTANCE.md) ·
[EXP-001](docs/experiments/EXP-001-retrieval.md) · [RESEARCH](docs/RESEARCH.md) ·
[SECURITY](docs/SECURITY.md) · [CONFIGURATION](docs/CONFIGURATION.md) · [ROADMAP](docs/ROADMAP.md) ·
[PRODUCT](docs/PRODUCT.md) · [INSTALLATION](docs/INSTALLATION.md) · [TROUBLESHOOTING](docs/TROUBLESHOOTING.md) ·
[API](docs/API.md) · [CLI](docs/CLI.md) · [SECURITY AUDIT](docs/SECURITY-AUDIT.md) ·
[SOAK REPORT](docs/SOAK-REPORT.md) · [REPORT 011–012](docs/REPORT-011-012.md) ·
[CHANGELOG](CHANGELOG.md) · [PRE-RELEASE AUDIT](docs/PRE_RELEASE_AUDIT.md)
