# JARVIS on Windows — deployment, model configuration and acceptance

**Target:** ASUS TUF FX505GT, Windows 11, CPU-only inference · JARVIS `1.0.0rc1`, schema 12
**Merged release:** `main` at `6579bf7` · **release lock:** `898d919`
**Status of this document:** written from a Linux container. Nothing here has been executed on
Windows. Every Windows-only step is marked **UNVERIFIED** and must be confirmed on the laptop; the
commands that *were* executed are named in `docs/REPORT-016.md`.

---

## 0. Read this first

JARVIS was developed and verified on Linux. Mission 016 checked what would break on Windows, fixed
two things that genuinely did, and wrote this path down. What it could **not** do is run on Windows:
no Windows machine was reachable from the build environment. So:

* the installer's Windows branch, the `.cmd` launcher, `icacls` permissions and Task Scheduler steps
  are **UNVERIFIED** — review them, run the dry run, then run them yourself;
* a real local model has **never** been connected to JARVIS by this project — Ollama, `qwen2.5:3b`
  and the numbers you will produce are **OWNER ACTION REQUIRED**;
* no CPU-only performance figure is quoted here, because quoting one would be inventing it. §7 gives
  you the harness that produces real ones.

Everything else — the package, the gateway, memory, approvals, the kill switch, backup/restore — is
the same code that passed 716 tests and the operational checks in `docs/REPORT-015.md`.

---

## 1. What was checked for Windows compatibility

The audit covered every place where the code could depend on Linux. Results are from reading the code
and from `scripts/windows/platform_probe.py`, which makes the POSIX-only modules and `os` functions
unimportable and then runs the real CLI (SIMULATED platform, real import machinery — see
`docs/REPORT-016.md` §C).

| Area | Finding | Effect on Windows |
|---|---|---|
| `fcntl`, `termios`, `pwd`, `grp`, `syslog`, `crypt` | not imported anywhere in `src/jarvis` | none |
| `os.fork`, `os.setsid`, `os.killpg`, `os.geteuid`, `os.chroot` | not used | none |
| `resource` module | imported **unconditionally** by `diagnostics.py` | **was fatal**: `jarvis diagnostics`, `/v1/diagnostics` (dashboard System view) and `python -m jarvis.soak` failed with `ModuleNotFoundError` |
| `os.uname()` | called in `diagnostics._rss_mb()` | **was fatal** on the same paths (`AttributeError`) |
| `os.getloadavg()` | used by the system monitor, guarded | reports `null` on Windows (correct: Windows has no load average) |
| `shutil.disk_usage` | used by the system monitor | works on Windows (stdlib branches internally) |
| `os.chmod(0o600/0o700)` | best-effort, never raises | **no-op-ish on Windows**; ACLs are the real control — see §4 |
| `os.open(..., 0o600)` for token/secret files | mode ignored by Windows | files are created with default ACLs; use §4 to tighten |
| `signal.SIGTERM` handler | registered in `jarvis up` | registration is legal on Windows; `Ctrl+C` (SIGINT) is the real stop path |
| shell scripts (`install.sh`, `uninstall.sh`) | bash | **do not run on Windows** — use `scripts/windows/install.py` (§3) |
| systemd unit, Termux boot script | POSIX supervisors | not applicable — §8 |
| `/proc/*` reads | guarded by existence checks | skipped on Windows; memory/CPU come back `null` |
| Non-ASCII output (`→`, `✓`, `₹`) | printed by several commands | **was fatal when stdout is redirected** under cp1252/cp437 (`'charmap' codec can't encode character '\u2192'`); fixed + documented in §2 |
| SQLite WAL | stdlib, cross-platform | works; do not put `JARVIS_HOME` on a network share |
| Long paths (>260 chars) | not handled specially | keep `JARVIS_HOME` and the workspace short (`C:\JARVIS\data`) |

### 1.1 What Mission 016 fixed (minimal, and only what was broken)

| File | Change | Why it is a deployment blocker, not a preference |
|---|---|---|
| `src/jarvis/diagnostics.py` | `import resource` guarded (`None` on Windows); `os.uname()` replaced with `sys.platform`; `_cpu_seconds`/`_rss_mb` return `None` where the platform cannot answer | without it, three operator-facing paths fail on Windows, including the health endpoint the dashboard uses |
| `src/jarvis/cli.py` | `_use_utf8_stdio_on_windows()` reconfigures stdout/stderr to UTF-8 (`errors="replace"`) on `win32` only | without it, `jarvis capabilities > out.txt` dies on any Windows machine using a non-UTF-8 code page |
| `tests/test_windows_compat.py` | six tests that reproduce both failures | so neither can come back silently |

No schema change, no dependency added, no behaviour changed on Linux (the new code paths are
`platform == "win32"` or `resource is None`). The full suite is **716 passed** after the change
(705 before it).

---

## 2. Encoding, console and logging

* The `.cmd` launcher sets `PYTHONUTF8=1` before starting Python. Keep it if you write your own
  launcher: it makes redirected output UTF-8 regardless of the console code page.
* `jarvis up >> service.log 2>&1` in `cmd.exe` writes ASCII-safe JSON log lines; the human banner is
  ASCII plus an em dash, which is fine in every Windows code page.
* If you see `'charmap' codec can't encode character ...` from any command, that command is older
  than the launcher's environment: set `set PYTHONUTF8=1` in that shell (or `chcp 65001`).
* The API token is never written to the log, and with redirected stdout the dashboard URL is printed
  without the token fragment — read the token from `%USERPROFILE%\.jarvis\api_token` instead.

---

## 3. Install (native Windows, no WSL)

Requirements: Windows 10/11, **Python 3.10+ from python.org** (tick *Add python.exe to PATH*),
~1 GB free on the drive that will hold the data, and no administrator rights.

```powershell
# 1. get the code (git is optional: a ZIP from GitHub works too)
git clone https://github.com/Thedivinetwilight/JARVIS.git C:\JARVIS\src
cd C:\JARVIS\src

# 2. review what the installer will do — this creates nothing
python scripts\windows\install.py --dry-run

# 3. install: private venv + launcher + initialised database
python scripts\windows\install.py --home C:\JARVIS\data --workspace C:\JARVIS\workspace
```

What it does, in order (same as the POSIX installer): checks Python ≥ 3.10 and the checkout; creates
`%LOCALAPPDATA%\JARVIS\venv`; `pip install`s the checkout into it; writes
`%LOCALAPPDATA%\JARVIS\bin\jarvis.cmd`; creates the data and workspace directories; runs
`jarvis init`. It never elevates, never touches system Python, never starts anything in the
background and never deletes data.

**Add the launcher to your PATH** (once, then open a new terminal):

```powershell
setx PATH "$env:PATH;$env:LOCALAPPDATA\JARVIS\bin"
```

Verify:

```powershell
jarvis --version                  # jarvis 1.0.0rc1
jarvis doctor                     # integrity ok, schema 12
jarvis diagnostics                # health, with the reasons for anything missing
```

If `python` is not found, re-run the installer with the full interpreter path, e.g.
`py -3.12 scripts\windows\install.py ...`.

**Data locations (Windows defaults):**

| What | Where |
|---|---|
| Program + venv | `%LOCALAPPDATA%\JARVIS\venv` |
| Launcher | `%LOCALAPPDATA%\JARVIS\bin\jarvis.cmd` |
| Data (override with `JARVIS_HOME`) | `%USERPROFILE%\.jarvis` |
| Database | `%USERPROFILE%\.jarvis\jarvis.sqlite3` |
| API token / server secret | `%USERPROFILE%\.jarvis\api_token`, `server_secret` |
| Backups | `%USERPROFILE%\.jarvis\backups\` |
| Workspace (override with `JARVIS_WORKSPACE`) | `%USERPROFILE%\jarvis-workspace` by default here; **set it explicitly** |

---

## 4. Permissions (the Windows equivalent of `chmod 700`)

JARVIS calls `os.chmod(0o700/0o600)`, which on Windows only clears a read-only bit: it is not a
security control. Windows uses ACLs. By default a folder under `%USERPROFILE%` is readable by you,
`SYSTEM` and `Administrators` — acceptable for a single-user laptop, but tighten it if you share the
machine:

```powershell
# owner-only data directory (run once; "inheritance:r" removes inherited entries)
icacls "$env:USERPROFILE\.jarvis" /inheritance:r /grant:r "$env:USERNAME:(OI)(CI)F"
icacls "$env:USERPROFILE\.jarvis\api_token" /inheritance:r /grant:r "$env:USERNAME:F"

# or let the installer do it, explicitly:
python scripts\windows\install.py --home C:\JARVIS\data --tighten-acl
```

`icacls` is **UNVERIFIED** here (no Windows). Read the command before running it; the second form is
what the installer runs for you with `--tighten-acl`.

Verify:

```powershell
icacls "$env:USERPROFILE\.jarvis"
jarvis doctor          # reports the mode it sees; on Windows expect 0o666/0o777 — that is the
                       # POSIX view of an ACL-protected folder, not a problem
```

Never place `JARVIS_HOME` in `C:\ProgramData`, a OneDrive-synced folder, or a network share.

---

## 5. Start, stop, restart

```powershell
jarvis up --port 8765 --interval 30      # API + dashboard + scheduler + runtime, in this console
```

* Dashboard: `http://127.0.0.1:8765/ui` — paste the token from `%USERPROFILE%\.jarvis\api_token`.
* Stop: **Ctrl+C** (Windows also honours a console close/`SIGBREAK`). JARVIS prints
  `Stopping… Stopped. Data is committed.`
* If the window is gone and the process is not: `Get-Process python | Where-Object {$_.Path -like "*JARVIS*"}`,
  then `Stop-Process -Id <pid>`. `Stop-Process` is a hard kill; prefer Ctrl+C.
* Confirm it is down:

```powershell
Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue     # no rows
try { Invoke-WebRequest http://127.0.0.1:8765/health -TimeoutSec 2 } catch { "refused (good)" }
```

* `jarvis up` re-arms nothing: if you paused autonomous work, it stays paused. `--runtime` overrides
  that deliberately; `jarvis serve` never re-arms.

Run it **in a console you can see** for the first weeks. If you want it to survive a closed window,
that is an autostart decision — §8 — not something a mission should do for you.

---

## 6. Local model on CPU (Ollama, `qwen2.5:3b`)

JARVIS ships with **no** model and works without one (deterministic replies, memory, schedules,
diagnostics). To get free-form conversation on CPU:

```powershell
# 1. install Ollama for Windows yourself (https://ollama.com/download) — JARVIS never installs it
ollama --version

# 2. fetch a small quantised model (≈2 GB on disk; CPU-friendly)
ollama pull qwen2.5:3b
ollama list

# 3. confirm the OpenAI-compatible endpoint answers
curl.exe http://127.0.0.1:11434/v1/models
```

Then point JARVIS at it — environment variables, set once per shell (or with `setx` for the user):

```powershell
$env:JARVIS_PROVIDER        = "openai_compatible"
$env:JARVIS_OPENAI_BASE_URL = "http://127.0.0.1:11434/v1"
$env:JARVIS_OPENAI_MODEL    = "qwen2.5:3b"
$env:JARVIS_NETWORK_ENABLED = "false"     # keep it false: the endpoint is loopback

jarvis models            # the model appears, local: true
jarvis ask "in one sentence, what can you do for me?"
```

Rules the code enforces (verified on Linux, platform-independent): plain `http://` is allowed **only**
for loopback endpoints; a remote endpoint must be `https://`; a remote provider is only constructed
when `JARVIS_NETWORK_ENABLED=true`; a failed model call is reported in `provider.outcome` and never
silently replaced by a cloud call.

**Measure it, do not guess it:**

```powershell
python scripts\windows\measure_local_model.py `
    --base-url http://127.0.0.1:11434/v1 --model qwen2.5:3b --runs 5 --pipeline `
    --out model-bench-qwen25-3b.json
```

It reports per-request latency (first/median/p95/max), completion tokens, tokens/second, provider
outcomes and failures, and — with `--pipeline` — the full `jarvis ask` cycle. Send that JSON back and
it becomes real evidence; without it, CPU-only performance is **NOT TESTED**.

Model memory on CPU: `qwen2.5:3b` in 4-bit needs roughly 2–3 GB of RAM for the model plus the
runtime. Watch it with:

```powershell
Get-Process ollama* | Select-Object Name, @{n='RAM_MB';e={[int]($_.WorkingSet64/1MB)}}
```

Background/streaming behaviour: JARVIS's gateway is request/response (no token streaming); it applies
the timeout `JARVIS_PROVIDER_TIMEOUT` (default 30 s) and runs the call outside the scheduler, so a slow
model delays an answer but does not stop schedules, monitors or the dashboard.

---

## 7. Performance and stability on this machine

Nothing in this document quotes a Windows figure. The measurements that exist are from the Linux
validation container and are in `docs/SOAK-REPORT.md` and `docs/REPORT-014.md` §J; they describe the
software, not your laptop.

Produce your own with:

```powershell
Measure-Command { jarvis up --port 8765 --interval 30 }        # cold start (Ctrl+C after the banner)
Measure-Command { jarvis doctor }                              # warm command
python scripts\windows\measure_local_model.py ... --runs 5 --pipeline --out model-bench.json
# then, while a request is running:
Get-Process python,ollama* | Select-Object Name, CPU, @{n='RAM_MB';e={[int]($_.WorkingSet64/1MB)}}
Get-Counter '\Processor(_Total)\% Processor Time' -SampleInterval 1 -MaxSamples 10
```

Stability: run `jarvis up` for as long as you can with the dashboard open and the model loaded, and
note the time it was actually running — a laptop that sleeps is not a continuous soak. `jarvis
diagnostics` shows threads, memory and database size; `docs/SOAK-REPORT.md` documents what a healthy
profile looks like (≈31–36 MB RSS, 3 threads, 7 descriptors, DB growth ≈1.5 MB per 100 requests).

---

## 8. Autostart — decide, do not drift

Nothing is installed by default, and no mission will install it for you. Three honest options:

1. **Manual (recommended to start):** open a terminal and run `jarvis up`. Nothing survives a logout.
2. **Task Scheduler at logon** — *UNVERIFIED steps:*
   ```powershell
   $action  = New-ScheduledTaskAction -Execute "$env:LOCALAPPDATA\JARVIS\bin\jarvis.cmd" `
              -Argument "up --port 8765 --interval 30"
   $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
   $set     = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd
   Register-ScheduledTask -TaskName "JARVIS" -Action $action -Trigger $trigger -Settings $set
   # rollback:
   Unregister-ScheduledTask -TaskName "JARVIS" -Confirm:$false
   ```
   Keep the task's working directory in mind: `JARVIS_WORKSPACE` must be set explicitly, or JARVIS
   will treat the task's working directory as the workspace. Prefer setting both variables with `setx`.
3. **Startup shortcut** in `shell:startup` — simplest, least controlled; same environment caveat.

Whichever you choose, the kill switch is not the service: stopping the task leaves `runtime.enabled`
where you set it. A paused JARVIS that relaunches is still paused.

---

## 9. Backup, restore, maintenance

Identical commands to Linux — the paths differ only:

```powershell
jarvis backup --out "$env:USERPROFILE\Desktop\jarvis-$(Get-Date -Format yyyy-MM-dd).sqlite3"
jarvis restore "C:\path\to\jarvis-backup.sqlite3" --yes     # keeps a pre-restore safety copy
jarvis memory export --out "$env:USERPROFILE\Desktop\jarvis-memory.json"
jarvis doctor
```

Stop JARVIS before a restore. For compaction (no `VACUUM` command exists; no `sqlite3` CLI needed):

```powershell
$py = "$env:LOCALAPPDATA\JARVIS\venv\Scripts\python.exe"
& $py -c "import sqlite3,os; p=os.path.expanduser('~/.jarvis/jarvis.sqlite3'); c=sqlite3.connect(p); c.execute('VACUUM'); print(c.execute('PRAGMA quick_check').fetchone()[0]); c.close()"
```

Do this only with JARVIS stopped, only after a verified backup. Keep copies of backups on another
disk; nothing deletes them for you.

---

## 10. Uninstall

```powershell
python scripts\windows\install.py --uninstall          # program + launcher; DATA IS KEPT
```

To remove data as well, delete `%USERPROFILE%\.jarvis` yourself — after a backup. The installer will
not do it, by design.

---

## 11. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `python` not recognised | Python not on PATH | reinstall Python, tick *Add to PATH*, or use `py -3.12` |
| `jarvis` not recognised | launcher dir not on PATH | `setx PATH "$env:PATH;$env:LOCALAPPDATA\JARVIS\bin"`, new terminal |
| `jarvis up` refuses: *Refusing non-loopback bind* | `JARVIS_HOST` set to a LAN address | set it back to `127.0.0.1`; there is no TLS |
| Dashboard loads, every action 401 | token not pasted / wrong file | copy `%USERPROFILE%\.jarvis\api_token` again |
| `'charmap' codec can't encode` | old shell / command without the launcher | `set PYTHONUTF8=1` or use `jarvis.cmd` |
| `jarvis diagnostics` shows `rss_mb: null` | Windows has no `/proc` and no `resource` module | expected; use Task Manager / `Get-Process` for memory |
| `provider.status: unavailable` | no model configured | §6, or accept deterministic mode |
| Model answers take many seconds | CPU inference of a 3B model | expected; measure with §6, try a smaller quantisation (`qwen2.5:1.5b`) |
| Port 8765 busy | another instance, or another program | `Get-NetTCPConnection -LocalPort 8765`; choose `--port 8766` |
| Antivirus quarantines `jarvis.cmd` | unsigned launcher | allow the folder, or run `python -m jarvis up` directly from the venv |
| `database is locked` | two instances on one `JARVIS_HOME` | stop both, start one |
| OneDrive/network share syncs the DB | data on a synced path | move `JARVIS_HOME` to a local disk |

---

## 12. Owner acceptance checklist (run on the laptop, keep the output)

```powershell
# 1. hardware and OS  (paste the output back; nothing here is measured by the project)
Get-ComputerInfo | Select-Object WindowsProductName, WindowsBuildLabEx, OsHardwareAbstractionLayer
Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors
Get-CimInstance Win32_PhysicalMemory | Measure-Object -Property Capacity -Sum | Select-Object Sum
Get-PSDrive C | Select-Object Used, Free
Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM, DriverVersion
python --version; py --list
ollama --version; ollama list

# 2. existing JARVIS state (back it up before installing over it)
Test-Path "$env:USERPROFILE\.jarvis"; Get-ChildItem "$env:USERPROFILE\.jarvis" -ErrorAction SilentlyContinue

# 3. install and prove it
python scripts\windows\install.py --dry-run
python scripts\windows\install.py --home C:\JARVIS\data --workspace C:\JARVIS\workspace
jarvis doctor
jarvis diagnostics

# 4. one real round trip, then a restart to prove persistence
jarvis memory save acceptance "installed on $env:COMPUTERNAME on $(Get-Date -Format u)"
jarvis memory search acceptance
# Ctrl+C the service, start it again, and repeat the search

# 5. kill switch
jarvis runtime stop --reason "acceptance"; jarvis runtime status; jarvis runtime start

# 6. backup + restore
jarvis backup --out "$env:USERPROFILE\Desktop\jarvis-acceptance.sqlite3"

# 7. model (if you installed one)
ollama pull qwen2.5:3b
python scripts\windows\measure_local_model.py --base-url http://127.0.0.1:11434/v1 `
       --model qwen2.5:3b --runs 5 --pipeline --out model-bench-qwen25-3b.json
```

Gates this checklist closes, when you send the output back: G3 (native deployment), G4 (data and
permissions), G5 (real local model), G6–G7 (intelligence and memory persistence), G11 (recovery),
G12 (performance on the target), G13 (stability) and G14 (handover confirmed on hardware).

---

*This document describes what the code does and what was actually executed. Where it says
UNVERIFIED, nothing was executed — believe that, not the tone.*
