# Command line reference

`jarvis` is the same application as the dashboard, without the browser. Every command opens the
local database directly (except `ui`, which only prints a link), so the CLI keeps working when the
service is not running.

Global: `jarvis --version`, `jarvis --help`. Configuration comes from the environment/`.env`.

## Running the product

| Command | What it does |
|---|---|
| `jarvis init` | Create/open the database, run migrations, print identity and schema |
| `jarvis up [--host H] [--port P] [--interval S] [--open] [--no-runtime] [--runtime]` | **Start everything**: API, dashboard, scheduler, runtime. Arms the runtime on a first start only; a paused runtime stays paused unless you pass `--runtime` (`jarvis runtime start` re-arms it). Graceful on Ctrl+C |
| `jarvis serve [--host H] [--port P] [--no-runtime]` | API + dashboard + scheduler; starts the runtime only if it is already enabled |
| `jarvis ui [--open]` | Print (or open) the dashboard link with the token, for a running service |
| `jarvis status` | Counts, schema, provider, identity |
| `jarvis diagnostics [--out F] [--full]` | Aggregated health across every subsystem |
| `jarvis doctor` | Integrity, schema, migration report, backups, file permissions |
| `jarvis capabilities [--registry] [--out F]` | Capability report; `--registry` lists all 54 with fields and live status |
| `jarvis state` / `jarvis identity` | Operational state / persistent identity |
| `jarvis --version` | `1.0.0rc1` |

## Conversation and cognition

| Command | What it does |
|---|---|
| `jarvis ask "…"` | One cognitive cycle |
| `jarvis think "…"` | Full pipeline: interpret, resolve, plan, execute, verify, remember |
| `jarvis chat` | Interactive session (`/help`, `/state`, `/trace`, `/resume`, `/capabilities`, `/quit`) |
| `jarvis resume` | "Where were we?" — unfinished work, approvals, last session |
| `jarvis trace [cycle_id]` | Cycle trace (default: last) |
| `jarvis context "…"` | The context that would be assembled |
| `jarvis models` / `jarvis runs` | Gateway health / recent pipeline runs |
| `jarvis voice status\|say\|listen\|loop` | Local voice (needs adapters; says what is missing) |

## Objectives, plans, schedules

| Command | What it does |
|---|---|
| `jarvis objective "request"` | Interpret, plan, execute, verify |
| `jarvis objective --list [--status S]` | List objectives |
| `jarvis objective --show ID` | One objective with evidence |
| `jarvis objective --resume ID` / `--cancel ID` | Continue / cancel |
| `jarvis objective "…" --plan-only` | Plan without executing |
| `jarvis objective "…" --json` | Full record |
| `jarvis plan list\|show\|execute` | Multi-step plans |
| `jarvis schedule add "request" --cadence daily --at …` | Persistent scheduled objective |
| `jarvis schedule list\|show\|pause\|resume\|cancel\|tick\|run` | Manage/run schedules |

## Memory

| Command | What it does |
|---|---|
| `jarvis memory save KEY VALUE [--category C]` | Remember with a key |
| `jarvis memory search "query"` | Lexical search |
| `jarvis memory brief [--project P]` | Project/session brief |
| `jarvis memory export [--out F]` | Export memories, goals, tasks as JSON |
| `jarvis memory forget ID` | Propose erasure (needs approval) |
| `jarvis memory correct ID VALUE` | Correct with history preserved |

## Activity, approvals, monitoring

| Command | What it does |
|---|---|
| `jarvis events [--limit N] [--observations] [--stats]` | Experience log / observed events |
| `jarvis ops [--status S]` | Operation journal |
| `jarvis approve ID` / `jarvis deny ID` | Decide a proposed operation |
| `jarvis runtime status\|start\|stop\|tick\|recover\|run` | Kill switch and daemon control |
| `jarvis notifications list\|inbox\|ack\|inventory\|deliver\|history` | Notification queue and channels |
| `jarvis monitors status\|enable NAME\|disable NAME\|interval NAME SECONDS` | Opt-in sources |
| `jarvis attention show\|set --quiet-hours … --hourly-budget N …` | Attention policy |

## Devices and reminders

| Command | What it does |
|---|---|
| `jarvis pair code [--scopes …]` / `list` / `revoke ID` | Scoped device tokens |
| `jarvis reminder add "title" DUE [--deliver-to ID]` | Reminder |
| `jarvis reminder list` / `due` | Reminders |

## Data protection

| Command | What it does |
|---|---|
| `jarvis backup [--out F]` | Consistent snapshot + JSON manifest (sha256, integrity) |
| `jarvis restore FILE --yes` | Validate and restore; keeps a pre-restore safety copy |

## Evaluation (fixed suites)

| Command | What it measures |
|---|---|
| `jarvis eval retrieval` | Lexical retrieval quality |
| `jarvis eval objectives` | Objective autonomy scenarios (28) |
| `jarvis eval cognition` | Understanding, references, routing, safety (13) |
| `jarvis eval memory` | Recall, integrity, isolation, deletion (13) |
| `jarvis eval research` | Grounding, sources, SSRF, integration (17) |
| `jarvis eval computer` | Controlled digital actions (14) |
| `jarvis eval vision` | Inspection, OCR, safety (13) |
| `jarvis eval voice` | Capture, recognition, conversation, privacy (14; 3 real) |
| `jarvis eval monitor` | Monitoring, attention, events, notifications, runtime (18) |
| `jarvis eval runtime-acceptance` | Integrated runtime scenarios A–I (9) |
| `jarvis eval acceptance` | Mission 003 acceptance A–G (7) |
| `jarvis eval integration` | Workflows A–F across subsystems (6) |

All accept `--out FILE` for a JSON report.

## Exit codes

`0` success; non-zero on a real failure (a refused objective, an invalid argument, a failed restore).
Commands print JSON (sometimes a summary object) unless they are interactive.

## Examples

```bash
jarvis up --port 9000
jarvis diagnostics
jarvis objective "review the deploy runbook and add follow-up tasks" --json
jarvis runtime stop          # kill switch: keeps the API/UI up, stops proactive work
jarvis up --runtime          # restart the product and deliberately re-arm a paused runtime
jarvis backup
jarvis eval integration --out /tmp/integration.json
```
