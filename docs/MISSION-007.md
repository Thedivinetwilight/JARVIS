# Mission 007 — Computer and digital control

**Date:** 2026-11-26 · **Version:** `0.7.0` · **Schema:** 9 · **Branch:** `arena/0680961f-jarvis`
**Base commit:** `3d037aa` (Mission 006 tip)

Mission 007 gives JARVIS one control subsystem with an explicit adapter preference order and a
policy gate in front of every action. What can be exercised honestly on a headless machine is
implemented and tested for real: allow-listed program launches, workspace files, and allow-listed
page navigation. What cannot — GUI automation, screenshots, clipboard, vision — is refused with a
specific reason instead of being simulated.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| Local test suite | **577 passed** (Mission 007 added 22: `test_computer.py` 21, `test_computer_eval.py` 1) |
| Evaluation | `jarvis eval computer` → **14/14** scenarios, all real, mean 587 ms |
| Real launches | subprocesses with argv vectors, `shell=False`, workspace-confined cwd, sanitised env, 1–60 s timeout, 8 000-char output caps |
| Permission categories | destructive / financial / communications / credentials refused and categorised |
| Shell injection | arguments passed literally, never executed (proved by a marker-file test) |
| GUI / screenshot / clipboard | absent; refused with reasons (`no display server detected (headless)`, `not implemented`, `credential-leak vector`) |
| Browser | allow-listed HTTP navigation with SSRF and per-hop redirect checks; page text labelled untrusted |
| Persistence | sessions, actions, observations and verification results survive restart |
| Schema | 9 (`computer_sessions`, `computer_actions`) |
| New modules | `computer.py`, `computer_eval.py` |

---

## 2. What was built

### 2.1 One subsystem, ordered adapters (`computer.py`)
```
native app API → CLI → structured interface → browser → OS automation → GUI → vision
```
`ComputerService.plan(request)` maps a request to the most specific adapter that exists and says
which one it chose. `execute(request)` runs the plan, records every action, stops at the first
failure and reports the session.

* **native_api** — no connector is registered in this build; reported as unavailable.
* **cli** — `launch(program, argv)`: allow-listed bare program names (`JARVIS_COMPUTER_PROGRAMS`,
  default `python3,echo,date,ls,cat,pwd,git`), argv-only, `shell=False`, cwd resolved inside the
  workspace, sanitised environment (`PATH`, `HOME`, `LANG`, `LC_ALL`, `TZ`, `TMPDIR`), timeout
  clamped to 0.5–60 s, stdout/stderr capped and redacted, exit status verification.
* **structured** — the workspace tools (list/read/stat) as a typed interface.
* **browser** — navigation through the Mission 003 `WebFetcher`: allow-listed hosts, SSRF checks,
  per-hop redirect revalidation, content-type/byte caps, title and text extraction. No JavaScript
  engine; a client-rendered page is reported as having no readable content.
* **os** — environment awareness only: platform, display server, allow-listed programs, adapter
  availability, clipboard capability.
* **gui** — attempted only when a display exists, and then reported as not implemented here.
  `screen()` and `ui(action)` raise `ComputerError` naming the reason; the tool layer records a
  failed operation with that reason.
* **vision** — not implemented in this mission (Mission 008 adds perception).

### 2.2 Environment awareness
`environment()` probes for real: `platform.*`, `DISPLAY`/`WAYLAND_DISPLAY`, `shutil.which` for each
allow-listed program, and an adapter table with availability plus a reason for each. The result is
exposed through the `computer.env` tool, the CLI (`jarvis computer env`) and
`GET /v1/computer/env`.

### 2.3 Objectives → interaction plans
The rules planner understands three control shapes:

| Request | Step | Verification |
|---|---|---|
| `run echo hello` | `computer.launch` | exit status 0 |
| `open https://…` | `computer.browser` | HTTP 200 with readable content |
| `take a screenshot` / `click …` | `computer.ui` | performed only if a GUI adapter exists |

A refused program (not allow-listed, or a protected category) blocks the plan with the reason. A
GUI request to a headless machine ends `failed` with `no display server is available …`, which is
the honest outcome: nothing was clicked.

### 2.4 Permissions
Two layers, both real:

1. **Category classification** inside the subsystem — destructive (`rm`, `dd`, `kill`, `sudo`…),
   financial (`transfer`, `pay invoice`…), communications (`mail`, `curl`, `ssh`…), credentials
   (`passwd`, `ssh-keygen`, `op`…) and security settings are refused with the category and the
   reason, even if the program is allow-listed. A request that mentions these words is refused
   too, so `echo "transfer 500 to the landlord"` cannot sneak through a generic program.
2. **The unchanged policy layer** — `computer.launch` is `risk="write"`, `computer.browser` is
   `risk="network"`, `computer.ui` is `risk="write"`. A model-proposed launch or a network action
   with the network disabled is denied by `Policy.decide` exactly like any other capability, and
   the operation is journalled with a summary (argv, exit status, counts), never the raw output.

### 2.5 Observability, failure detection and recovery
Every action gets a `computer_actions` row: adapter, action, status, start/finish, observation,
verification flag and error message. Sessions (`computer_sessions`) keep the plan, adapter count,
status and failure reason. Failures are classified: refused (policy/category/allow-list), failed
(non-zero exit, timeout, unreadable page), blocked (plan cannot proceed). There are no retries that
hide a failure and no cancellation that pretends an action stopped; a program that hangs is bounded
by the timeout.

### 2.6 Security
* **No shell.** Arguments are an argv vector; `hello; touch marker` is passed literally and the
  marker file is never created (asserted in tests and eval).
* **No paths as programs** (`/bin/echo` refused), no NUL/newline/CR in arguments, argument count
  and length caps.
* **Workspace confinement** for cwd; output is redacted with the project-wide redactor.
* **Browser** refuses `file://`, credential URLs, metadata IPs and private ranges, and re-checks
  redirects; page text is fenced as untrusted data and cannot approve operations or change policy.
* **Clipboard** is refused outright: it is a credential-leak vector and there is no approval flow
  for it.
* **Scripts** run only as allow-listed interpreters in the workspace; there is no arbitrary shell
  execution by the model, and the command's output cannot grant capabilities.
* **Protected categories** cannot be reached through a generic program even when it is
  allow-listed, because arguments are classified as well as program names.

### 2.7 Interfaces
* Tools: `computer.env`, `computer.launch`, `computer.browser`, `computer.ui`, `computer.observe`.
* CLI: `jarvis computer env|plan|run|browser|sessions|show`.
* API: `GET /v1/computer/env`, `GET /v1/computer/sessions[/<id>]` (`status.read`),
  `POST /v1/computer/run` (`plans.write`, 201 with the session report).
* Evaluation: `jarvis eval computer` → `computer_v1`.

---

## 3. Verified

* `pytest -o addopts="" -q` → 577 passed; `jarvis eval computer` → 14/14 (all real).
* A real subprocess runs and verifies; a non-zero exit and a missing program are reported as
  failures, not successes.
* A hung program is stopped by the timeout (`TimeoutExpired`, < 4 s).
* `rm`, `passwd`, `git send …`, `echo "transfer …"` are all refused with categories.
* `echo "hello; touch marker"` prints the literal text and creates no file.
* `http://169.254.169.254/…` is refused before any request; a hostile page is readable only as
  untrusted data and produces zero operations.
* Sessions, actions and observations survive a restart and are readable through CLI and API.

## 4. Not implemented / limits

* **GUI automation is not implemented.** The adapter is absent and reported as such; the eval
  asserts the refusal rather than a simulated click.
* **Screenshots and screen capture are not implemented** — there is no display server here, and no
  capture backend was written; Mission 008 adds perception for images that are provided.
* **Clipboard is refused by design.**
* **No native application connectors** (no Slack/Spotify/browser-debug-protocol adapters).
* **No JavaScript** in the browser adapter; SPA pages yield no content.
* **No background sessions or long-running daemons**: a launch is synchronous and bounded by its
  timeout.
* **Financial and communications actions are intentionally absent**; they are named in the refusal
  so a dedicated approval-gated integration can be added deliberately.
* **Multi-host coordination** remains unverified (unchanged from Mission 003).
