# Installation and first run

> **Operating JARVIS day to day** — configuration, start/stop, approvals, kill switch,
> backup/restore, maintenance and an owner-machine checklist: `docs/OPERATIONS-RUNBOOK.md`.
> Verified against the merged release (`main` at `6579bf7`); see `docs/REPORT-015.md`.

JARVIS is a per-user local service. Nothing runs as root, nothing is installed system-wide, and the
only runtime dependency is Python ≥ 3.10 (standard library only).

## 1. Requirements

| Requirement | Notes |
|---|---|
| Python 3.10–3.13 | CI matrix; 3.11.2 used for the release-candidate measurements |
| Linux, macOS or Termux | Tested here on Linux only |
| A browser on the same machine | For the dashboard; the CLI works without one |
| Optional: `arecord`/Termux API, `whisper`/`vosk`, `espeak-ng`/`piper` | Voice only; without them voice is reported unavailable |
| Optional: `notify-send` or Termux API | Desktop notifications; otherwise the in-app inbox |
| Optional: `tesseract` | OCR in image inspection |
| Optional: a model provider key | Free-form conversation; deterministic behaviour works without it |

## 2. Install (recommended: per-user script)

```bash
git clone https://github.com/Thedivinetwilight/JARVIS.git
cd JARVIS
bash scripts/install.sh
```

What it does: checks Python, creates `~/.local/share/jarvis/venv`, installs this checkout (no
dependencies), writes `~/.local/bin/jarvis`, and runs `jarvis init`. It never uses `sudo` and never
starts a background service. Re-run it to upgrade in place; your data is untouched.

Override locations with `JARVIS_INSTALL_DIR`, `JARVIS_BIN_DIR`, `JARVIS_HOME`.

### Alternative: run from a checkout

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
jarvis init
```

### Alternative: wheel

```bash
python3 -m build --wheel
python3 -m venv /tmp/jarvis-venv
/tmp/jarvis-venv/bin/pip install dist/jarvis_assistant-*.whl
/tmp/jarvis-venv/bin/jarvis init
```

The wheel includes the dashboard assets (`jarvis/ui/*`); this is checked by the CI `package` job and
was verified locally during the release candidate.

## 3. Configure (optional)

Configuration is environment-based; a `.env` file in the working directory is read automatically.
Secrets are never stored in the database. The full list is in [CONFIGURATION.md](CONFIGURATION.md).

Minimum to get started: nothing. Then:

```bash
# Free-form conversation (optional)
export JARVIS_NETWORK_ENABLED=true
export JARVIS_GEMINI_API_KEY=...            # or the OpenAI-compatible variables

# Web retrieval (optional)
export JARVIS_ALLOWLIST=example.com
export JARVIS_SEARCH_URL=http://127.0.0.1:8080/search

# Voice, if the host has the binaries
export JARVIS_WORKSPACE=~/notes
```

## 4. Start and open

```bash
jarvis up
```

This starts the API, the dashboard, the scheduler and the proactive runtime in one foreground
process, and prints:

```
JARVIS v1.0.0rc1 — local service
  Dashboard  http://127.0.0.1:8765/ui#token=…      # token shown only on a terminal
  API        http://127.0.0.1:8765/v1/status
  Data       /home/you/.jarvis
  Workspace  /home/you/notes
  AI model   none — deterministic responses only
  Runtime    active every 30s
  Scheduler  every 15s
  Token file /home/you/.jarvis/api_token
  Stop       Ctrl+C — leaves the runtime kill switch where you set it
```

Open the dashboard link, or paste the token from `~/.jarvis/api_token` into the login screen. The
token stays in that browser tab (`sessionStorage`).

`jarvis ui` reprints the link for an already-running service. `jarvis serve` runs the API without
enabling proactive work (and without overriding the kill switch). If you paused the runtime
(`jarvis runtime stop`, or System → Pause), the next `jarvis up` keeps it paused and says so in the
banner; re-arm it deliberately with `jarvis runtime start` or `jarvis up --runtime`.

## 5. Verify the installation

```bash
jarvis diagnostics          # aggregated health, issues, resources
jarvis doctor               # database integrity, schema, backups, file permissions
jarvis --version            # 1.0.0rc1
curl -s localhost:8765/health   # {"ok": true, "version": "1.0.0rc1"}
```

A healthy fresh install reports `"health": "ok"` with only `info` issues (no model provider, no voice
hardware, runtime paused until you run `up`).

## 6. Voice (optional)

Install at least one of each on the host:

* capture: `arecord` (alsa-utils) or Termux:API;
* recognition: `whisper`/whisper.cpp CLI or `pip install vosk`;
* synthesis: `espeak-ng`, `piper` or Termux:API.

Then `jarvis voice listen` or `jarvis voice loop`; the dashboard shows the inventory it can see. This
machine had none of them, so voice was exercised with deterministic stand-ins — no accuracy is
claimed.

## 7. Monitoring and permissions

Monitoring sources are **off by default** and opt-in:

```bash
jarvis monitors status
jarvis monitors enable workspace
jarvis attention set --quiet-hours 22:30-07:00 --hourly-budget 12
```

No camera, microphone, clipboard, browser history, messages or location is ever read. The runtime can
only act through the same permission-checked tools as conversation; writes still need approval.

## 8. Stop, update, back up, recover

```bash
# Stop everything (graceful)
Ctrl+C

# Stop only proactive work, keep API/UI alive (persisted kill switch)
jarvis runtime stop
jarvis runtime start

# Update: re-run the installer (data untouched; migrations run with a backup)
bash scripts/install.sh

# Back up / restore
jarvis backup
jarvis restore ~/.jarvis/backups/jarvis-YYYYMMDDTHHMMSSZ.sqlite3 --yes
```

Restore validates the archive, refuses a newer schema and keeps a `pre-restore-*.sqlite3` safety copy.

## 9. Autostart

**systemd (Linux, per user):**

```bash
mkdir -p ~/.config/systemd/user
cp scripts/jarvis.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now jarvis.service
journalctl --user -u jarvis.service -f
```

**Termux:** install `termux-services`, copy `scripts/termux-boot.sh` to
`~/.termux/service/jarvis/run`, make it executable and restart Termux.

*Verification status:* the systemd unit passed `systemd-analyze verify` (apart from the expected
"binary not installed at this path" check in the sandbox) and the Termux script is a two-line wrapper,
but **neither was run as a service in this environment** — there is no systemd user session and no
device here. Treat autostart as provided-but-unverified until you run it on your host.

## 10. Uninstall

```bash
bash scripts/uninstall.sh          # keeps ~/.jarvis
bash scripts/uninstall.sh --purge  # deletes data too
```

## 11. Platform notes

* **Linux**: fully supported path; installer, service and measurements verified here.
* **macOS**: the same Python/venv flow applies; voice adapters differ (`say`, `sox`), and the systemd
  unit does not apply. Not verified on macOS in this project.
* **Termux**: no systemd; use the runit script. Voice and notifications use Termux:API. Not verified
  on a device in this project.

## 12. Security expectations

The API has no TLS and refuses non-loopback binds. Anyone who can read `~/.jarvis/api_token` can act
as you, just as anyone who can read `jarvis.sqlite3` can read your memory. Keep the home directory
private. See [SECURITY.md](SECURITY.md) and [SECURITY-AUDIT.md](SECURITY-AUDIT.md).
