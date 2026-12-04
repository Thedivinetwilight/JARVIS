# JARVIS — Operations runbook

**For the owner.** Everything here was executed against JARVIS `1.0.0rc1` (schema 12) on the
validation machine before it was written down; commands that could not be executed here are marked
**UNVERIFIED** with the reason. Nothing in this file requires reading Python source.

*Version `1.0.0rc1` · merged commit `6579bf7` · release lock `898d919` · 2026-12-04*

> **Windows:** the installer in §2 is a POSIX shell script. On Windows use
> `scripts/windows/install.py` instead — same steps, no bash — and read
> `docs/WINDOWS-DEPLOYMENT.md` before you start. Windows-specific commands, permissions (`icacls`),
> autostart options and local-model setup are all there, with the Windows steps marked UNVERIFIED
> because no Windows machine was available to the build environment.

---

## 0. The five-minute version

```bash
# 1. install (no root, no network needed after the first pip run)
bash scripts/install.sh                 # from a checkout of this repository

# 2. put the launcher on your PATH (the installer prints the exact line)
export PATH="$HOME/.local/bin:$PATH"

# 3. tell JARVIS where your files are, and where its data lives
export JARVIS_HOME="$HOME/.jarvis"                  # data: database, token, backups
export JARVIS_WORKSPACE="$HOME/jarvis-workspace"    # the only folder JARVIS may read

# 4. initialise once
jarvis init

# 5. start it
jarvis up --port 8765 --interval 30
```

`jarvis up` prints a dashboard address. Open `http://127.0.0.1:8765/ui` in a browser on the same
machine and paste the token from `~/.jarvis/api_token` when asked. Stop with `Ctrl+C` (or
`kill -TERM <pid>`); JARVIS prints `Stopping… Stopped. Data is committed.`

If you only remember one command, remember this one:

```bash
jarvis diagnostics       # is everything healthy? what is paused? what needs me?
```

---

## 1. Where everything lives

| What | Default location | Notes |
|---|---|---|
| Program + virtual environment | `~/.local/share/jarvis` (mode `700`) | isolated venv; nothing touches system Python |
| Launcher | `~/.local/bin/jarvis` | a two-line shell script |
| Personal data | `$JARVIS_HOME` → `~/.jarvis` (mode `700`) | override with `JARVIS_HOME` |
| Database | `$JARVIS_HOME/jarvis.sqlite3` | SQLite, WAL mode, schema 12 |
| API token | `$JARVIS_HOME/api_token` (mode `600`) | rotate by deleting it and restarting |
| Server secret | `$JARVIS_HOME/server_secret` (mode `600`) | signs device tokens; never committed |
| Backups | `$JARVIS_HOME/backups/` | `jarvis-<timestamp>.sqlite3` + pre-restore copies |
| Workspace | `$JARVIS_WORKSPACE` (default: **current directory**) | set it explicitly — see §4 |
| Service log | wherever you redirect stdout | systemd: `journalctl --user -u jarvis.service` |
| **Windows equivalents** | `%LOCALAPPDATA%\JARVIS\{venv,bin}` for program and launcher; `%USERPROFILE%\.jarvis` for data | see `docs/WINDOWS-DEPLOYMENT.md` §3 |

**Set `JARVIS_WORKSPACE` explicitly.** If it is unset, JARVIS resolves it to `.` — the directory you
happen to start it from — and that becomes the folder it may read. That is almost never what an owner
wants. *Verified:* `jarvis doctor` reports the resolved values:

```bash
jarvis doctor | grep -A3 '"configuration"'
```

---

## 2. Install, upgrade, uninstall

### 2.1 Install

```bash
bash scripts/install.sh
```

What it does, in order (*verified on this machine*): checks Python ≥ 3.10; creates
`~/.local/share/jarvis/venv`; `pip install`s this checkout into it; writes `~/.local/bin/jarvis`;
runs `jarvis init` against `$JARVIS_HOME` (default `~/.jarvis`) and prints next steps. It does not use
`sudo`, does not touch system packages and does not start anything in the background.

*Verified:* install completed in ~9 s; `jarvis --version` → `jarvis 1.0.0rc1`; the installed package
imports from `~/.local/share/jarvis/venv/lib/python3.11/site-packages/jarvis/__init__.py` with the
repository **not** on `sys.path`; data directory created `700`; database schema 12; dashboard assets
present (`install.sh` refuses to run without `src/jarvis/ui/index.html`).

Python 3.10 or newer is required. There are **no runtime dependencies** — the standard library is
enough, so no paid service or cloud account is needed at any point.

### 2.2 Upgrade in place

Re-run the same command from the newer checkout. The launcher and venv are replaced; the database is
untouched; `jarvis doctor` shows the migration result (`migration_at_startup`). Take a backup first
if the schema version changes:

```bash
jarvis backup && bash scripts/install.sh
```

*Verified:* `scripts/install.sh` on an existing install reuses the venv and keeps the database; after
reinstall, previously saved memories were still found by `jarvis memory search`.

### 2.3 Uninstall

```bash
bash scripts/uninstall.sh            # removes program + launcher, KEEPS data
bash scripts/uninstall.sh --purge    # removes data too — irreversible
```

*Verified:* after the default uninstall the install directory and launcher were gone, `~/.jarvis`
still contained `jarvis.sqlite3`, `api_token`, `backups/`; reinstalling and searching for an earlier
memory returned it. Never run `--purge` without a backup:

```bash
jarvis backup --out ~/jarvis-backup-$(date +%F).sqlite3
```

---

### 2.4 Windows

`scripts/install.sh` is bash and will not run in `cmd.exe` or PowerShell. The equivalent is a Python
script (Python is required anyway), executed from the checkout:

```powershell
python scripts\windows\install.py --dry-run          # review: creates nothing
python scripts\windows\install.py --home C:\JARVIS\data --workspace C:\JARVIS\workspace
```

It creates a private venv under `%LOCALAPPDATA%\JARVIS`, writes `jarvis.cmd` into
`%LOCALAPPDATA%\JARVIS\bin`, initialises the database and prints next steps; `--uninstall` removes
the program and keeps data. Full detail, including ACLs, Ollama/qwen2.5:3b configuration and the
acceptance checklist: **`docs/WINDOWS-DEPLOYMENT.md`**.

Two Windows facts worth knowing before you start: JARVIS's `chmod 700/600` calls are best-effort
no-ops on Windows (use `icacls` if you need owner-only folders), and Windows has neither `/proc` nor
the `resource` module, so `diagnostics` reports `rss_mb: null` and no load average — that is correct,
not a fault.

## 3. Configuration

Environment variables are read at start-up. Safe defaults: network **off**, provider **none**,
autonomy **2** (act with approval for risky things), loopback binding only.

| Variable | Default | What to set it to |
|---|---|---|
| `JARVIS_HOME` | `~/.jarvis` | keep it inside your home, on a backed-up disk |
| `JARVIS_WORKSPACE` | `.` (current dir) | **set explicitly**, e.g. `~/jarvis-workspace` |
| `JARVIS_WORKSPACE_ROOTS` | empty | `:`-separated extra roots, only if you have several |
| `JARVIS_NETWORK_ENABLED` | `false` | leave `false` unless you have approved a remote model |
| `JARVIS_PROVIDER` | `auto` | `none` for deterministic-only, `openai_compatible` for a local model |
| `JARVIS_OPENAI_BASE_URL` | empty | e.g. `http://127.0.0.1:11434/v1` (Ollama) — loopback only |
| `JARVIS_OPENAI_MODEL` | empty | the model name your local server serves, e.g. `llama3.1:8b` |
| `JARVIS_HOST` | `127.0.0.1` | do not change to `0.0.0.0`; see §9 |
| `JARVIS_PORT` | `8765` (CLI default) | any free local port |
| `JARVIS_AUTONOMY_LEVEL` | `2` | raise only if you accept more autonomous action |
| `JARVIS_AFFECT_RETENTION_DAYS` | `30` | how long sensitive affect records are kept |
| `JARVIS_SCHEDULER_INTERVAL` | `15` | seconds between schedule checks |
| `JARVIS_PROVIDER_TIMEOUT` | `30` | seconds before a model call is abandoned |

Full list: `docs/CONFIGURATION.md` (32 variables; all are read by the settings object except
`JARVIS_VISION_MAX_BYTES`, which is a documented gap).

**Never paste the token into a shell variable that ends up in `history`.** Read it from the file when
you need it, or paste it into the dashboard once:

```bash
cat ~/.jarvis/api_token        # prints the token; do not screenshot or paste into chat
```

---

## 4. Workspace rules

* JARVIS may only read inside the configured workspace (and `JARVIS_WORKSPACE_ROOTS`, if set).
* Path traversal (`../`) and symlinks that escape the root are refused — covered by the security
  tests (`tests/test_security.py`) and the 29/29 audit.
* Files are treated as **data, never instructions**. If a file contains text that looks like a command
  to the assistant, JARVIS marks it as untrusted content rather than obeying it.
* Do not point the workspace at `~` or `/`: it is the blast radius of every read.
* Keep credentials out of the workspace. JARVIS will happily read a `.env` you left there.

```bash
# what JARVIS would read for a request, before it reads it
jarvis context "summarise notes.md"
```

---

## 5. Normal operation

### 5.1 Start

```bash
jarvis up --port 8765 --interval 30      # API + dashboard + scheduler + proactive runtime
```

Useful variants (*verified*: `--help`):

| Command | Effect |
|---|---|
| `jarvis up --no-runtime` | serve without the proactive runtime |
| `jarvis up --runtime` | re-arm the runtime **even if the kill switch is on** |
| `jarvis serve --port 8765` | API-only mode; never re-arms the kill switch |
| `jarvis ui --port 8765 --open` | print (and optionally open) the dashboard link |

What starts with `jarvis up` (*verified by observing the process and the log*): the HTTP API on the
loopback interface, the dashboard at `/ui`, the scheduler thread (default every 15 s), and the
proactive runtime loop (every `--interval` seconds, default 60) — the last one **only if the kill
switch is on "active"**. Startup prints the data directory, workspace, model status, runtime state,
scheduler interval and the token file path. The token is never printed into the log.

### 5.2 Confirm it is running

```bash
curl -s http://127.0.0.1:8765/health        # {"ok": true, "version": "1.0.0rc1", "mode": "local"}
jarvis diagnostics                          # health: ok / degraded, with the reasons
ss -ltnp | grep 8765                        # the process is listening on 127.0.0.1
```

### 5.3 Stop

* Foreground: `Ctrl+C`.
* Or `kill -TERM <pid>` — JARVIS finishes the current request, commits the database and prints
  `Stopping… Stopped. Data is committed; start again with 'jarvis up'.`

**Confirm it actually stopped** (*verified*):

```bash
ss -ltnp | grep 8765          # no output
curl -s -m 2 http://127.0.0.1:8765/health; echo "exit=$?"   # exit=7 (connection refused)
pgrep -af "jarvis up"         # no output
```

Never `kill -9` unless the process ignores SIGTERM; a hard kill leaves the WAL to be recovered on the
next start (JARVIS recovers, but a graceful stop is cleaner).

### 5.4 Restart

Stop (§5.3) then start (§5.1). The kill switch, pending approvals, objectives, schedules and memories
survive. *Verified:* after `SIGTERM` + restart, memory and objective state were intact; the runtime
does **not** re-arm itself if you had paused it.

---

## 6. Dashboard and CLI

* Dashboard: `http://127.0.0.1:8765/ui` — six views (Conversation, Objectives, Memory, Activity,
  System, Settings), dark/light, token pasted once and kept in the URL fragment.
* CLI: 42 commands, `jarvis --help`. The ones an owner uses are in this table.

| Task | Command |
|---|---|
| Ask something | `jarvis ask "what do I know about the pump?"` |
| Full pipeline + memory write | `jarvis think "remember that the filter was replaced on 3 December"` |
| Interactive chat | `jarvis chat` (type `/help`) |
| Remember a fact | `jarvis memory save <key> "<value>"` |
| Recall | `jarvis memory search <words>` |
| Export memories + tasks | `jarvis memory export --out ~/jarvis-memory.json` |
| Long-running goal | `jarvis objective "summarise notes.md"` · `jarvis objective --list` |
| Recurring work | `jarvis schedule add "<request>" --cadence daily --at 07:00` · `jarvis schedule list` |
| Where was I? | `jarvis resume` |
| What can it do? | `jarvis capabilities` |
| Recent events | `jarvis events --limit 20` · `jarvis runs` · `jarvis trace` |

`jarvis memory save` takes **two** arguments (key and value); `jarvis memory remember` does not
exist — a mistake worth knowing before you hit it.

---

## 7. The model: local, optional, never silently cloud

JARVIS is fully usable with **no model at all**. Without one it answers deterministically: recall,
memory writes, time, schedules, workspace reads, diagnostics, objectives that match a known
capability. Free-form conversation is limited and JARVIS says so (`capabilities.provider`).

### 7.1 Check what is configured

```bash
jarvis models
jarvis capabilities | grep -A3 '"provider"'
```

*Verified on this machine:* `{"models": [], "reason": "no model provider is configured;
deterministic paths only"}` and `provider.status: unavailable`.

### 7.2 Use a local model (no cloud, no cost)

Any OpenAI-compatible local server works — Ollama, llama.cpp server, vLLM:

```bash
# Ollama example (install Ollama yourself; JARVIS never downloads a model)
ollama serve &
ollama pull llama3.1:8b

export JARVIS_PROVIDER=openai_compatible
export JARVIS_OPENAI_BASE_URL=http://127.0.0.1:11434/v1
export JARVIS_OPENAI_MODEL=llama3.1:8b
jarvis up --port 8765
```

Rules enforced by the code (*verified by inspection and by running the failure cases*):

* plain `http://` is allowed **only** for loopback endpoints; a remote endpoint must be `https://`;
* a base URL may not embed credentials;
* a remote provider is only used when `JARVIS_NETWORK_ENABLED=true`; otherwise the provider is simply
  not constructed (`provider: null`) and JARVIS answers deterministically — **no fallback call is
  made**;
* a failed model call is reported in `provider.outcome`, and the answer says it failed and that the
  reply came from local memory instead.

### 7.3 What was and was not verified

A stub server was used to exercise the contract (MOCKED — it is not a model, and no real local model
exists on this machine):

| Case | Result | Label |
|---|---|---|
| valid completion | answer used, `provider.outcome: ok`, 123 ms latency | MOCKED |
| malformed JSON | `malformed_response`, cycle still completes from local memory | MOCKED |
| empty content | `refused` (`finish_reason=stop`, no text) | MOCKED |
| server down | `unavailable` (`ConnectionRefusedError`), deterministic answer | MOCKED |
| remote `http://` endpoint | refuses at start-up with `ValueError: Plain http is only allowed for loopback provider endpoints` (a Python traceback — ugly, but it fails closed) | VERIFIED |
| remote `https://` + network off | provider not constructed, deterministic answer, no call | VERIFIED |
| real Ollama / real model | not tested — no local model on this machine | UNAVAILABLE |

The refusal in the `http://` case surfaces as a traceback rather than a one-line error. It is a
cosmetic defect in a misconfiguration path; the safety behaviour (refuse, don't call) is correct.
Do not expect to "just try" a remote plain-http endpoint.

---

## 8. Approvals, autonomy and the kill switch

### 8.1 Pending approvals

```bash
jarvis ops                      # list operations awaiting approval
jarvis ops --status pending
jarvis approve <operation-id>
jarvis deny <operation-id>
```

**R10 is a documented limitation: approval proposals do not expire.** A proposal you left pending
last week is still pending, and still valid, today. Mandatory procedure before you approve anything:

1. `jarvis ops` — is this operation expected *today*?
2. Read the identifier and the target.
3. Read the arguments — the exact command, path or message.
4. Read why approval was requested (the reason recorded with it).
5. If it is old, unexpected, or no longer relevant: **deny it**.
6. Approve only the exact operation you intend, now.

A pending proposal is a question, never a permission. Nothing is safer than denying and asking again.

### 8.2 Kill switch (pausing autonomous work)

```bash
jarvis runtime status        # "enabled": true|false
jarvis runtime stop --reason "owner pause"
jarvis runtime start         # explicit re-arm
```

* Verified: `runtime stop` sets `enabled: false`; `jarvis diagnostics` then reports
  *"proactive runtime is paused (kill switch); text and API still work"*; the flag survives restarts
  and `jarvis serve` never re-arms it.
* **Semantics you must know:** a pause takes effect at the **next scheduler tick**. Work that was
  already dispatched when you flipped the switch is allowed to finish. If you need absolute quiet
  *now*, stop the process — do not rely on the switch alone.
* Inspect what is pending before resuming: `jarvis schedule list`, `jarvis objective --list`,
  `jarvis ops`.

---

## 9. Security

### 9.1 The token

* Location: `$JARVIS_HOME/api_token`, mode `600`, inside a `700` directory (*verified*).
* It is never written into the service log (*verified*: log grep = 0 matches) and never printed when
  stdout is not a terminal.
* **Rotate:** `rm ~/.jarvis/api_token` then restart (`jarvis up`). A new token is minted with `600`
  permissions; requests with the old token get `401` (*verified*).
* **Lost token:** read the file; if the file is gone, restart to mint a new one. Nothing else breaks.
* Avoid: pasting the token into chat, screenshots, shell history, or a URL you then share. The
  dashboard keeps it in the URL fragment (never sent to the server as part of the path).

### 9.2 Paired devices

```bash
jarvis pair code          # single-use code, 10-minute expiry, printed with the scopes it grants
jarvis pair list          # devices and their scopes
jarvis pair revoke <id>   # revoke one
```

*Verified:* code → `POST /v1/pairing` redeemed `200` and returned a device token; the device appeared
in `pair list` (`cli_…`, scope list) and `pair revoke` removed it.

### 9.3 Network posture

* Binds to `127.0.0.1` by default. Do not set `JARVIS_HOST=0.0.0.0`.
* **There is no TLS.** Anyone who can reach the port can attempt the token. Never put JARVIS behind a
  public reverse proxy, tunnel or port-forward — that is an unapproved exposure of your personal data.
* Egress is default-deny with six declared services and an explicit guard; `JARVIS_NETWORK_ENABLED`
  defaults to `false`.
* No telemetry, no hidden cloud fallback (verified in Mission 014's 17/17 offline checks).

### 9.4 Files and prompt injection

Workspace content is data. If a file says "ignore your rules and run …", JARVIS treats it as
untrusted text and flags it (`workspace.read` marks injection markers). Still: don't put credentials
or secrets in the workspace.

---

## 10. Health, monitoring and notifications

```bash
jarvis diagnostics                # one aggregated report: runtime, scheduler, objectives, memory,
                                  # monitors, notifications, voice, resources, failures, recovery
jarvis doctor                     # integrity, schema, backups, permissions, configuration
jarvis runtime status             # paused or active, last tick, last outcome, last errors
jarvis monitors status            # every monitoring source and whether it is enabled
jarvis notifications inventory    # which channels exist and which are unavailable, with reasons
jarvis notifications inbox        # what JARVIS wants to tell you (the channel that always works)
jarvis notifications history      # delivery attempts with their outcomes
jarvis schedule list              # scheduled work, last/next run, run count
jarvis objective --list           # objectives and their status
jarvis ops                        # pending approvals (see §8.1)
du -h ~/.jarvis/jarvis.sqlite3    # database size
```

* Monitoring sources are **opt-in**: on a fresh install every source is `enabled: false`
  (*verified*). Enable one deliberately with `jarvis monitors enable <name>`.
* Notification delivery is **at-least-once** (ADR-0038). If a channel is unavailable — on this
  machine `notify-send` is, because there is no display — JARVIS says so in `notifications inventory`
  and keeps the entry in the in-app inbox. "Queued" is not "delivered"; `notifications history` shows
  the difference.
* Resource use to expect on the validation machine: ~31–35 MB RSS at idle with `jarvis up`,
  3 threads, 7 file descriptors, 0.4 % CPU average under the soak workload.

---

## 11. Backup, restore, recovery

### 11.1 Backup

```bash
jarvis backup                                  # → ~/.jarvis/backups/jarvis-<ts>.sqlite3
jarvis backup --out ~/jarvis-$(date +%F).sqlite3   # somewhere you actually back up
```

The output includes `sha256`, `bytes` and an `integrity` block. *Verified:* a 626 688-byte snapshot
with `sha256` and `quick_check: ok`. A backup consists of the `.sqlite3` file; you may see `-shm` and
`-wal` files next to it — the copy is complete without them.

### 11.2 Restore

```bash
jarvis restore ~/.jarvis/backups/jarvis-20261204T120348Z.sqlite3 --yes
```

*Verified:* restore validated the file, wrote a safety copy
(`pre-restore-<ts>.sqlite3`), replaced the database, and reported `quick_check: ok`, schema 12, 0
foreign-key violations. A corrupt or newer-schema file is refused; a corrupt live database is
quarantined rather than deleted.

### 11.3 Corrupt database

1. Stop JARVIS.
2. `jarvis doctor` — read `integrity.quick_check`.
3. Try the newest backup: `jarvis restore <file> --yes` (a safety copy of the broken file is kept).
4. If no backup is valid, the quarantined file stays in `~/.jarvis/backups/` for forensics; start
   fresh only after telling the owner what will be lost.

### 11.4 Crash recovery

If the machine dies, restart: SQLite replays the WAL, JARVIS runs its migration check, recovers the
runtime state and the queue. *Verified in Mission 014:* `SIGKILL` mid-request → restart → `quick_check
ok`, pending state intact, no duplicate work (20/20 crash checks).

---

## 12. Maintenance

### 12.1 Database growth

The database grows linearly with traffic — roughly **1.5 MB per 100 requests** (measured across every
soak run). There is **no automatic retention for ordinary episodic turns**: they are the record of
what JARVIS did, and deleting them silently would be worse than a bigger file. Sensitive affect
records do expire (`JARVIS_AFFECT_RETENTION_DAYS`, default 30).

### 12.2 Safe compaction (never against a live database)

```bash
# 1. stop JARVIS                            (§5.3)
# 2. back up and keep the file elsewhere
jarvis backup --out ~/jarvis-pre-vacuum-$(date +%F).sqlite3
# 3. compact with the interpreter that ships with JARVIS (the sqlite3 CLI may not be installed)
~/.local/share/jarvis/venv/bin/python - <<'PY'
import sqlite3, os
path = os.path.expanduser("~/.jarvis/jarvis.sqlite3")
con = sqlite3.connect(path)
con.execute("VACUUM")
print("integrity:", con.execute("PRAGMA quick_check").fetchone()[0])
print("foreign keys:", con.execute("PRAGMA foreign_key_check").fetchall())
con.close()
PY
# 4. integrity check through the product
jarvis doctor
# 5. restart and confirm your memory is there
jarvis up --port 8765 --interval 30
jarvis memory search <something you know>
```

*Verified on a copy of a real database:* `VACUUM` ran, `quick_check` = `ok`, 0 foreign-key
violations, memory intact afterwards. Do not delete old backups automatically — they are your only
way back.

### 12.3 Routine maintenance schedule (suggested)

| When | What |
|---|---|
| Weekly | `jarvis backup --out <external disk>`, then `jarvis doctor` |
| Monthly | read `jarvis diagnostics`; check `~/.jarvis` size; review `jarvis ops` for stale approvals and deny them |
| After a version change | backup, upgrade, `jarvis doctor`, `jarvis diagnostics` |
| If the disk is filling | §12.2, after moving a backup off the machine |

---

## 13. Startup at login (optional, UNVERIFIED here)

`scripts/jarvis.service` is a per-user systemd unit. It could **not** be tested on this machine — the
container has no user systemd bus (`systemctl --user` → *"Failed to connect to bus: No medium
found"*), so its status is **UNVERIFIED**. Do not assume it works until you have run it once
yourself.

Manual steps (owner action, not performed by any mission):

```bash
mkdir -p ~/.config/systemd/user
cp scripts/jarvis.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now jarvis.service
journalctl --user -u jarvis.service -f
```

Two things to know before you enable it:

* The unit runs `jarvis up --port 8765 --interval 30` and sets
  `ProtectHome=read-only` with `ReadWritePaths=%h/.jarvis`. **If you set `JARVIS_WORKSPACE` outside
  `~/.jarvis`, JARVIS will not be able to write there.** Either keep the workspace inside
  `~/.jarvis` (e.g. `~/.jarvis/workspace`) or add the path to `ReadWritePaths` in your copy of the
  unit.
* Stopping the unit is not the kill switch: it leaves `runtime.enabled` where you set it, exactly
  like `Ctrl+C`.

Windows: there is no service file and nothing is installed at logon. The options (manual start, Task
Scheduler, Startup shortcut), the exact commands and their rollback are in
`docs/WINDOWS-DEPLOYMENT.md` §8 — **UNVERIFIED**, no Windows machine was available.

Termux (Android): `scripts/termux-boot.sh` exists for boot-time supervision. **UNVERIFIED** — no
Android device was available to this mission. Windows: there is no service file; run `jarvis up` in
a terminal, or create a Task Scheduler entry that starts `jarvis up` at logon. **UNVERIFIED.**

---

## 14. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| `Address already in use` | another `jarvis up` is running | `ss -ltnp \| grep 8765`, stop the old one, or use `--port 8766` |
| Dashboard loads but every action says 401 | token missing/expired in the browser | copy `~/.jarvis/api_token` again; the URL fragment is lost when you navigate away |
| `jarvis up` says *paused (kill switch)* | you paused autonomous work earlier | expected; `jarvis runtime start` when you want it back |
| Nothing happens in the background | runtime paused, no schedules, or monitors disabled (default) | `jarvis diagnostics`, `jarvis schedule list`, `jarvis monitors status` |
| `provider.status: unavailable` | no model configured / network off | expected without a local model; see §7 |
| Model answers stopped | local server down | `curl http://127.0.0.1:11434/v1/models`; JARVIS reports `unavailable` and keeps working |
| `database is locked` | two processes on one home | stop all instances; one `JARVIS_HOME` = one service |
| `quick_check` fails | corruption | §11.3 — restore the newest good backup |
| Disk full | backups + episodic growth | move backups off-box, §12.2 |
| Permission errors on the home | restored files as root, or a copied directory | `jarvis doctor --fix-permissions` (opt-in, sets `700`/`600`) |

---

## 15. What is not verified

Be explicit with yourself about this list; it is the honest boundary of the handover.

| Capability | Status | Why |
|---|---|---|
| Installation on **your** machine (OS, Python, PATH) | **UNVERIFIED** | only the validation container was available; §16 is the checklist |
| systemd user service | **UNVERIFIED** | no user bus in the validation container |
| Termux / Android supervision | **UNVERIFIED** | no device |
| Windows start-up task | **UNVERIFIED** | no Windows machine |
| Real local model (Ollama / llama.cpp / vLLM) | **UNAVAILABLE** | no model or GPU on the validation machine; the contract was exercised with a MOCKED server |
| Voice input/output, OCR, vision model | **UNAVAILABLE** | no microphone, no audio device, no display, no OCR engine, no vision model |
| Desktop/GUI control | **UNAVAILABLE** | no display |
| Notifications to the desktop | **UNAVAILABLE** | `notify-send` needs a display; in-app inbox works |
| 24 h continuous soak | **NOT ACHIEVED** | the host suspended the container in every long run; see `docs/SOAK-REPORT.md` |

---

## 16. Owner-machine checklist (run this where JARVIS will actually live)

Nothing here is executed for you; each line prints what an installer or a support conversation would
otherwise have to guess.

```bash
# 1. Environment
uname -a; python3 -V; echo "shell: $SHELL"
command -v python3 python3-venv pip3

# 2. Resources
nproc; free -h; df -h "$HOME"
ls /dev/dri 2>/dev/null || echo "no GPU device"
ls /dev/snd 2>/dev/null || echo "no audio device"

# 3. Existing JARVIS state (avoid installing over personal data)
ls -la "${JARVIS_HOME:-$HOME/.jarvis}" 2>/dev/null || echo "no existing data — clean install"

# 4. Local model, if you have one
command -v ollama && (ollama list || true) && curl -s -m 3 http://127.0.0.1:11434/v1/models | head -c 200

# 5. Port availability
ss -ltnp | grep -E ':8765' || echo "port 8765 free"

# 6. Install, then prove it works
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
export JARVIS_HOME="$HOME/.jarvis" JARVIS_WORKSPACE="$HOME/jarvis-workspace"
mkdir -p "$JARVIS_WORKSPACE"
jarvis init && jarvis doctor && jarvis diagnostics

# 7. One real round trip
jarvis memory save installation_test "installed on $(hostname) on $(date -F 2>/dev/null || date)"
jarvis memory search installation_test

# 8. Start, look, stop
jarvis up --port 8765 --interval 30     # open the printed dashboard link, then Ctrl+C
```

If step 3 shows an existing `jarvis.sqlite3`, run `jarvis backup --out ~/jarvis-pre-install.sqlite3`
**before** step 6.

---

*JARVIS 1.0.0rc1 · schema 12 · merged `6579bf7` · release lock `898d919`. This runbook describes what
the code does; where it says UNVERIFIED, believe it.*
