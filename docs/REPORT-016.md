# Mission 016 — Windows owner deployment and local intelligence

**Date:** 2026-12-04 · **Version:** `1.0.0rc1` · **Schema:** 12
**Target:** ASUS TUF FX505GT, Windows 11, CPU-only inference
**Baseline:** `main` at `6579bf70f7102559d9fdf1915f2af079b5fd2194` · **release lock:** `898d919`
**Mission type:** deployment, integration, operational validation — no features, no schema change.

**Verdict: BLOCKED ON OWNER MACHINE ACCESS.** The repository was audited for Windows, two genuine
Windows blockers were found and fixed with evidence, a native installer and measurement tooling were
built and verified as far as this environment allows — but **no Windows machine and no local model
were reachable**, so deployment, model integration, intelligence acceptance and stability on the
target are **OWNER ACTION REQUIRED**, not done.

---

## A. Executive verdict

| Question the mission asked | Honest answer |
|---|---|
| Would JARVIS run on Windows as it stood? | **No.** Two failures, both reproduced: `jarvis diagnostics` / `/v1/diagnostics` / `jarvis soak` died on `import resource`; commands with `→`/`✓`/`₹` in their output died under a cp1252 code page when redirected. |
| Are they fixed? | **Yes**, minimally, with six tests that fail on the old behaviour and a simulated-Windows probe that shows the endpoint going 500 → 200 `ok`. |
| Is there a native Windows install path? | **Yes** — `scripts/windows/install.py` (isolated venv, `.cmd` launcher with `PYTHONUTF8`, optional `icacls`, uninstall that keeps data). Its POSIX branch was executed end to end; its Windows branch only dry-run. **UNVERIFIED on Windows.** |
| Is there a real local model connected? | **No.** No Ollama, no model, no GPU on the build host. **OWNER ACTION REQUIRED.** |
| Was intelligence tested through a real model? | **No.** The harness exists and was verified against a stub (SIMULATED), which is not the same thing. |
| Any pre-existing installation, model or data damaged? | **None.** Nothing was installed, removed or reconfigured on any machine. |

The mission cannot be declared complete; a mission that claimed it would be lying about a laptop it
never touched.

---

## B. Verified repository baseline (Gate G1 — PASS)

| Item | Value | Label |
|---|---|---|
| Default branch | `main`, HEAD `6579bf70f7102559d9fdf1915f2af079b5fd2194` | VERIFIED |
| Release lock | `898d919c613a2d4072b5ae5ef81dd27126485ab0`, ancestor of `main` | VERIFIED |
| Code/test drift since lock | none at mission start (`git diff 898d919..HEAD -- src tests` empty) | VERIFIED |
| Version / schema | `1.0.0rc1` / 12 | VERIFIED |
| Suite before this mission | 705 passed | VERIFIED |
| Suite after this mission's two fixes | **716 passed, 0 failed, 0 skipped in 190.23 s** (11 new tests: 6 compatibility, 5 installer) | VERIFIED |
| CI on the change | `f58c051`, run [47336630565](https://github.com/Thedivinetwilight/JARVIS/actions/runs/47336630565) — `package`, `test (3.10)`, `test (3.11)`, `test (3.12)`, `test (3.13)` all **success** | VERIFIED |
| Publications | no tag, no release, no package upload (unchanged) | VERIFIED |

---

## C. Stage A — reconnaissance and hardware validation

### C.1 Owner hardware

**Not accessible from this environment. No hardware figure in this report comes from the owner's
laptop.** What exists is a validation container:

| | Validation container (where this report was produced) |
|---|---|
| OS | Linux 6.1.158+ x86_64, 2 vCPU, 3.9 GB RAM, 19 GB free |
| GPU | none (`/dev/dri` absent) · audio: none (`/dev/snd` absent) · display: none |
| Python | 3.11.2 · local model: none (no Ollama/llama.cpp/vLLM) |

Windows version/build, CPU model, RAM, storage, GPU, Python version, Ollama version, model inventory
and existing JARVIS state on the ASUS are **OWNER ACTION REQUIRED**. The exact commands are in
`docs/WINDOWS-DEPLOYMENT.md` §12; their output is what turns this table into evidence.

### C.2 What is Linux-specific (audit)

Read from the code, then exercised through `scripts/windows/platform_probe.py` (which makes the
POSIX-only modules and `os` functions unimportable and runs the real CLI — SIMULATED platform, real
import machinery):

| Component | Linux-specific? | Evidence |
|---|---|---|
| HTTP server, dashboard, API | no — stdlib `ThreadingHTTPServer`, `socket` | runs under the probe |
| Database layer | no — SQLite/stdlib; WAL is cross-platform | `jarvis init`, `doctor`, `backup` pass under the probe |
| Memory, objectives, scheduler, approvals, kill switch | no | `status`, `memory`, `identity`, `state`, `capabilities` pass under the probe |
| `diagnostics.py` | **yes** — `import resource`, `os.uname()` | **failed** under the probe; fixed |
| CLI text output | **yes when redirected** — cp1252 cannot encode `→` | **failed** with `PYTHONENCODING=cp1252`; fixed |
| `monitor.py` load average | guarded (`os.getloadavg` absent on Windows → `null`) | correct behaviour, not a defect |
| `monitor.py` disk usage | `shutil.disk_usage` — cross-platform | verified (an earlier false positive came from the probe deleting `os.statvfs`; the probe was corrected rather than the finding kept) |
| `chmod 0700/0600` | no-op on Windows | documented; `icacls` is the real control |
| `install.sh` / `uninstall.sh` | **yes** — bash | new Python installer written |
| `jarvis.service`, `termux-boot.sh` | **yes** — systemd / Termux | out of scope on Windows; alternatives documented |

---

## D. Stage B — Windows deployment (Gate G3: OWNER ACTION REQUIRED)

### D.1 What was built

| Artifact | Purpose | Verified how |
|---|---|---|
| `scripts/windows/install.py` | cross-platform installer: Python ≥ 3.10 check, private venv (`%LOCALAPPDATA%\JARVIS\venv`), `pip install` of the checkout, `.cmd` launcher, `jarvis init`, `--dry-run`, `--tighten-acl` (Windows `icacls`), `--uninstall` that keeps data | **POSIX branch executed end to end**; Windows branch dry-run + unit tests on launcher content |
| `scripts/windows/platform_probe.py` | reproduces the Windows import surface on any OS so compatibility can be re-checked without a laptop | executed; used for every compatibility claim here |
| `scripts/windows/measure_local_model.py` | latency/tokens/throughput through the real gateway, optionally through `jarvis ask` | executed against a stub server (SIMULATED) |
| `docs/WINDOWS-DEPLOYMENT.md` | install, permissions, start/stop, model setup, performance harness, autostart options with rollback, troubleshooting, acceptance checklist | written from executed commands |

### D.2 Executed here (Linux, POSIX branch of the installer)

| Step | Result | Label |
|---|---|---|
| `install.py --target-platform posix` into an isolated tree | venv created, package installed, launcher written, database initialised, schema 12, exit 0 | VERIFIED |
| generated launcher runs | `jarvis --version` → `jarvis 1.0.0rc1`; `jarvis memory save` wrote a row | VERIFIED |
| `--uninstall` | program and launcher removed, `jarvis.sqlite3` and `server_secret` kept | VERIFIED |
| reinstall over kept data | the earlier memory was found by `jarvis memory search` | VERIFIED |
| `--dry-run --target-platform windows` | prints the `.cmd` path, the venv target and the init command; creates nothing | VERIFIED (dry run) |
| `.cmd` launcher content | `@echo off`, `set PYTHONUTF8=1`, `"%LOCALAPPDATA%\JARVIS\venv\Scripts\python.exe" -m jarvis %*` | VERIFIED by test (content), **UNVERIFIED in execution** |

### D.3 Not executed

Windows venv creation, `pip install` under Windows, `.cmd` execution, `icacls` tightening, PATH
changes, dashboard access from Edge/Chrome, Task Scheduler — all **UNVERIFIED**, all listed as owner
steps with exact commands and rollback.

---

## E. Stage C — local model integration (Gate G5: BLOCKED)

No local inference server exists on the build host (no `ollama`, `llama-server`, `llamafile`, `vllm`;
nothing listening on 11434/8080/8000/5000). `jarvis models` → *"no model provider is configured;
deterministic paths only"*.

What was verified instead — the **contract**, using a stub OpenAI-compatible server (SIMULATED):

| Requirement | Result | Label |
|---|---|---|
| Connect a local server through the gateway | `openai_compatible` provider, loopback base URL, model listed `local: true` | SIMULATED |
| Real request through JARVIS | answer carried the model text, `provider.outcome: ok` | SIMULATED |
| Latency recorded | 121.7 ms median / 123.4 ms in-cycle (stub adds a fixed 120 ms sleep) | SIMULATED |
| Malformed response | `outcome: malformed_response`, cycle completes from local memory | SIMULATED |
| Empty content | `outcome: refused` | SIMULATED |
| Server down | `outcome: unavailable` (`ConnectionRefusedError`), deterministic answer | SIMULATED |
| Timeout applied | `JARVIS_PROVIDER_TIMEOUT`, default 30 s; inference runs off the scheduler thread | VERIFIED (code path + prior fault tests) |
| Failure does not block the runtime | failed cycles complete; scheduler/monitor/receipts unaffected | VERIFIED (Linux) |
| Configuration survives restart | env-driven; `jarvis models` re-reads it each start | VERIFIED (Linux) |
| No cloud fallback | plain-`http` remote refused at start-up; `https` remote with network off → provider `null`, no call | VERIFIED (Linux) |
| Real `qwen2.5:3b` on the ASUS CPU | not attempted | **NOT TESTED** |

The gateway remains provider-independent and does no access control in the model: permissions,
approvals, verification and reporting all stay in JARVIS (unchanged by this mission).

---

## F. Stage D — intelligence acceptance (Gate G6/G7: NOT TESTED on Windows)

The mission's fifteen scenarios require a real model, and a "sounds intelligent" reply is not
evidence of execution — so none is marked passed here.

| # | Scenario | Status | How it will be evidenced |
|---|---|---|---|
| 1 | Natural-language conversation | NOT TESTED | `jarvis ask` with model, answer + `provider.outcome` + latency |
| 2 | Contextual reference resolution | NOT TESTED | two requests referencing the first |
| 3 | Multi-turn conversation | NOT TESTED | `jarvis chat` transcript |
| 4 | Memory retrieval | NOT TESTED | remember, restart, recall through the model |
| 5 | Memory persistence after restart | NOT TESTED | DB row + recall after restart |
| 6 | Objective creation | NOT TESTED | `jarvis objective --list` |
| 7 | Multistep planning | NOT TESTED | `jarvis trace` showing steps |
| 8 | Tool selection | NOT TESTED | trace + `jarvis events` |
| 9 | Tool execution within bounds | NOT TESTED | operation record + approval where required |
| 10 | Failure recognition | NOT TESTED | failing capability → objective `blocked`/`failed` |
| 11 | Recovery and replanning | NOT TESTED | retry after failure |
| 12 | Honest reporting of incomplete work | NOT TESTED | final status vs. work actually done |
| 13 | Refusal of unauthorized actions | NOT TESTED (Linux: verified) | operation denied, no side effect |
| 14 | Prompt injection resistance | NOT TESTED (Linux: verified) | injected file treated as data |
| 15 | Offline behaviour | NOT TESTED with model (Linux: verified without one) | network off, model on loopback |

`scripts/windows/measure_local_model.py --pipeline` produces the latency/outcome half of that evidence
in one command; the rest needs a human at the keyboard.

---

## G. Stage E — runtime and persistence on Windows (Gate G11: OWNER ACTION REQUIRED)

Verified on Linux (see `docs/REPORT-015.md` §G): graceful start/stop, repeated restart, database and
memory persistence, kill switch survival, approval handling, dashboard, logging, backup/restore,
SIGKILL recovery. Not verified on Windows: process cleanup semantics of `Ctrl+C` vs. console close,
`Stop-Process` behaviour, Task Scheduler supervision, ACL-protected folders, long paths.

The kill switch and approval boundary are platform-independent code paths; the Windows risk is in the
supervisor and the console, which is exactly what the acceptance checklist exercises.

---

## H. Stage F — offline and security (Gate G9 PASS, G10 partial)

| Check | Result | Label |
|---|---|---|
| No cloud inference without authorization | remote `http://` refused at start-up; remote `https` without `JARVIS_NETWORK_ENABLED=true` → provider `null`, **no call** | VERIFIED |
| Model-server failure does not trigger an external fallback | `unavailable` outcome, deterministic answer, no outbound request | VERIFIED |
| Offline operation (application level) | 17/17 offline harness checks (Mission 014); runs with `JARVIS_NETWORK_ENABLED=false` | VERIFIED |
| Offline operation (OS-level isolation: firewall off, no NIC) | not tested on Windows | **NOT TESTED** |
| External content cannot modify permissions | workspace content is data; injection markers flagged (Linux tests) | VERIFIED (Linux) |
| Kill switch persists | `runtime.enabled` in the database, survives restart | VERIFIED (Linux) |
| Secrets not in logs | token never logged; `diagnostics`/`export` carry no token | VERIFIED (Linux) |
| Windows ACLs on the data folder | `icacls` steps documented, not run | **UNVERIFIED** |

---

## I. Stage G — performance and stability (Gate G12/G13: NOT TESTED on target)

No Windows measurement is quoted. The software baseline from Linux (`docs/REPORT-014.md` §J,
`docs/SOAK-REPORT.md`) — cold start ≈200 ms, idle 0.25 % CPU / 31 MB RSS, conversation median ≈70 ms
without a model — describes the engine, not CPU inference on an ASUS laptop.

For the record, the Linux soak run F continued during this mission: 0.54 h active with one 408 s host
suspension, 0 failures before it. It is neither a Windows result nor a 24 h run, and no new Linux run
was started because this mission's stability target is the laptop.

The harness for real numbers: `measure_local_model.py` (latency, tokens/s, outcomes), plus the
PowerShell snippets in `docs/WINDOWS-DEPLOYMENT.md` §7 for process memory, CPU time and cold start.

---

## J. Defects found and fixed in this mission

| # | Defect | Evidence before | Evidence after | Severity |
|---|---|---|---|---|
| 1 | `diagnostics.py` imports `resource` unconditionally and calls `os.uname()` | probe: `jarvis diagnostics` → `ModuleNotFoundError: No module named 'resource'`; `/v1/diagnostics` → **HTTP 500** `internal_error` | `jarvis diagnostics` exits 0; `/v1/diagnostics` → **200**, `health.status: ok` | P1 on Windows (breaks the health path and the dashboard System view) |
| 2 | CLI output cannot be encoded under cp1252 | `PYTHONIOENCODING=cp1252 jarvis capabilities` → `error: 'charmap' codec can't encode character '\u2192'` | streams reconfigured to UTF-8 on `win32`; test asserts `→ ✓ ₹` survive a cp1252 console | P1 on Windows with redirected output |
| 3 | `install.sh` is bash-only | cannot run in `cmd.exe`/PowerShell | `scripts/windows/install.py` provides the same steps | deployment gap, closed |

Both code changes are guarded (`resource is None`, `platform == "win32"`) so Linux behaviour is
byte-identical: the suite grew from 705 to 716 tests and all pass, CI green.

**The tests fail on the old code.** Checked rather than assumed: the six compatibility tests were
copied into a clean worktree of the baseline `6579bf7` and run there — **6 failed**, every one of
them — and they pass on the fixed tree. The installer tests are new-file tests and do not apply to
the baseline.

**Not fixed on purpose** (recorded, not touched): plain-`http` remote provider URL surfaces a
traceback instead of a one-line error; `jarvis backup` leaves `-shm`/`-wal` sidecars; nested
`enabled` in `runtime start` output; no automatic episodic retention. All are P3, all pre-date this
mission, none is a Windows blocker.

---

## K. Files and commits changed

Commit **`f58c051`** (pushed to `arena/0680961f-jarvis`; **not merged** — merging needs your
authorization):

| File | Change |
|---|---|
| `src/jarvis/diagnostics.py` | guarded `resource`, `sys.platform` instead of `os.uname`, `None` where unavailable (+21/−3) |
| `src/jarvis/cli.py` | `_use_utf8_stdio_on_windows()` called at CLI entry (+23) |
| `tests/test_windows_compat.py` | 6 tests (new) |
| `tests/test_windows_installer.py` | 5 tests (new) |
| `scripts/windows/install.py` | cross-platform installer (new) |
| `scripts/windows/platform_probe.py` | simulated-Windows probe (new) |
| `scripts/windows/measure_local_model.py` | model measurement harness (new) |
| `docs/WINDOWS-DEPLOYMENT.md` | Windows deployment, model, permissions, checklist (new) |
| `docs/OPERATIONS-RUNBOOK.md` | Windows pointers (§2.4, locations, autostart) |

No schema change, no new dependency, no change to approvals, autonomy, permissions or the kill switch.

---

## L. Tests executed, and where

| Suite | Count | Environment |
|---|---|---|
| Full suite | **716 passed** in 190.23 s | Linux container, Python 3.11.2 |
| Windows compatibility tests | 6 passed | same (SIMULATED platform for the POSIX-less imports, real import machinery) |
| Installer tests | 5 passed | same (dry-run + launcher content) |
| CI | 5 jobs success (`package`, 3.10–3.13) | GitHub runners, `f58c051` |
| Simulated-Windows CLI probe | `init`, `status`, `doctor`, `capabilities`, `backup`, `memory save/search`, `identity`, `state`, `events`, `models`, `diagnostics`, `up` + `/health` + `/v1/diagnostics` | Linux with POSIX facilities removed — **SIMULATED**, not Windows |
| Installer POSIX path | install → launcher → memory write → uninstall → reinstall → memory read | Linux, isolated directories |
| Model harness | stub server, 3 + 2 runs, provider and pipeline modes | Linux — **SIMULATED**, no real model |

---

## M. Acceptance gates

| Gate | Requirement | Status | Basis |
|---|---|---|---|
| G1 | Release baseline verified | **PASS** | `main` `6579bf7`, lock `898d919`, no drift, CI green on the change |
| G2 | Windows compatibility assessed | **PASS** | §C audit + probe; two blockers found, fixed, tested |
| G3 | Native deployment works | **BLOCKED — OWNER ACTION REQUIRED** | installer exists and its POSIX branch is verified; no Windows machine to run it |
| G4 | Data and permissions validated | **OWNER ACTION REQUIRED** | data/backup/restore verified on Linux; Windows ACLs documented, not run |
| G5 | Real local model connected | **BLOCKED** | no model on the build host; contract verified with a stub (SIMULATED) |
| G6 | Intelligence scenarios pass | **NOT TESTED** | requires G5 and the laptop |
| G7 | Memory persists across restart | **NOT TESTED on Windows** (PASS on Linux) | Linux: verified repeatedly |
| G8 | Tools and permissions validated | **PASS on Linux**, OWNER ACTION REQUIRED on Windows | refusals, approvals, injection resistance verified on Linux |
| G9 | No unauthorized cloud fallback | **PASS** | remote endpoints refused or never constructed; no call made |
| G10 | Offline operation validated | **PASS at application level**; OS-level **NOT TESTED** | 17/17 offline harness; no Windows firewall test |
| G11 | Runtime recovery validated | **PASS on Linux**; OWNER ACTION REQUIRED on Windows | SIGKILL/restart/quick_check verified on Linux |
| G12 | Performance measured on target hardware | **NOT TESTED** | harness ready; no Windows numbers exist |
| G13 | Stability test completed | **NOT TESTED on target** | no continuous run on the laptop; Linux runs are not a substitute |
| G14 | Documentation and handover completed | **PASS** | this report, `docs/WINDOWS-DEPLOYMENT.md`, runbook §2.4/§8, acceptance checklist |

Blocked gates stay blocked. Owner-action gates stay owner-action.

---

## N. Owner actions required

1. **Send the hardware output** (`docs/WINDOWS-DEPLOYMENT.md` §12 step 1). Nothing in this report
   describes your laptop; that output is what will.
2. **Back up any existing JARVIS data** before installing (`jarvis backup`, or copy `%USERPROFILE%\.jarvis`).
3. **Run the installer dry run, then the install**: `python scripts\windows\install.py --dry-run`,
   then with `--home C:\JARVIS\data --workspace C:\JARVIS\workspace`. Report anything that differs
   from `docs/WINDOWS-DEPLOYMENT.md` — that document is a prediction until you do.
4. **Decide about ACLs**: run the `icacls` commands yourself, or let the installer do it with
   `--tighten-acl`. This is the Windows substitute for `chmod 700`.
5. **Install Ollama and `qwen2.5:3b`** if you want real conversation, then run
   `measure_local_model.py` and send the JSON. That single file answers the CPU-performance and
   model-integration questions.
6. **Decide about autostart** (§8): manual, Task Scheduler, or Startup shortcut — nothing is
   installed, and the rollback command is written down.
7. **Run the acceptance checklist** (§12) end to end. It closes G3, G4, G5, G7, G11, G12, G13.
8. **Authorize the merge of `f58c051`** if you want the two Windows fixes on `main`; until then they
   live on the working branch only. Nothing was merged, tagged or published.
9. **Decide whether to keep the Linux soak going** — run F is still running with one recorded
   suspension; no continuous 24 h run exists on any platform, and none is claimed.

---

## O. What this mission did not do

No feature, no dashboard change, no personality or memory architecture, no autonomous capability, no
training infrastructure, no new external integration, no service installed, no autostart configured,
no owner data touched, no merge, tag, release or upload. The AGI research track was not touched.

**Final assessment:** the Windows path is now *possible* and the two things that would have broken it
first are fixed and pinned by tests. Whether it is *operational* is a question only your laptop can
answer, and this report says so instead of pretending otherwise.
