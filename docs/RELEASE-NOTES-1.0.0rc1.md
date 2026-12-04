# JARVIS 1.0.0rc1 — release notes

**This is a release candidate, and it is merged — not published.** The code is on `main` at merge
commit `6579bf7` (PR #3, 2026-12-04T11:28:06Z), release lock `898d919`. There is no package-index
upload, no GitHub release and no version tag, and no 1.0.0 claim is made. Operating instructions:
`docs/OPERATIONS-RUNBOOK.md`. Verification record: `docs/REPORT-015.md`.

## What is new for the owner

* **There is finally a real interface.** `jarvis up` prints a link; the dashboard shows six views —
  Conversation, Objectives, Memory, Activity, System, Settings — all backed by the same authenticated
  API. Dark and light themes. Nothing in it is decorative: every button calls a real route, and
  unavailable capabilities are shown with the probe's reason.
* **One answer to "what are you doing?"** `jarvis diagnostics` (or System) reports runtime state,
  objectives and approvals, memory health, monitor health, notification channels, voice inventory,
  all 54 capabilities, memory/CPU/database use, recent failures and recovery.
* **One process to run.** `jarvis up` starts the API, dashboard, scheduler and proactive runtime and
  stops them cleanly. `jarvis serve` is the API-only mode and respects the kill switch.
* **Backups you can trust.** `jarvis backup` takes a consistent snapshot; `jarvis restore` validates
  it, refuses corrupt/newer files and keeps a safety copy.
* **An installer that does not need root.** `scripts/install.sh` creates a private venv under
  `~/.local/share/jarvis`, installs the app, writes a launcher and initialises the database.
  Verified end-to-end, including uninstall that keeps your data and reinstall that keeps your memories.
* **An operating manual.** `docs/OPERATIONS-RUNBOOK.md` covers install, configuration, start/stop,
  dashboard and CLI, local-model setup, approvals (which never expire — read before approving), the
  kill switch, security, backup/restore, maintenance and troubleshooting, with a checklist to run on
  your own machine.

## What was verified in this environment

* **705 tests** (0 failed, 0 skipped) and 12 eval suites green, including six new integrated
  workflows (5 real, 1 with simulated voice); CI green on Python 3.10–3.13 plus a packaging job,
  including on the merged commit `6579bf7`.
* A full lifecycle over real HTTP (start → auth → request → intent → memory → objective → plan →
  authorized action → observation → recovery → verification → truthful report → persistence), the
  six dashboard views with every control wired (a jsdom harness driving the real `app.js`, 12/12), a
  29/29 security audit, and a **1-hour soak** (60 ticks, 0 failed, median 46.0 ms, +0.1 MB RSS).
  Thirteen defects were found and fixed while verifying; see `docs/REPORT-013.md`.
* A real `up` process over HTTP: start, create work, SIGTERM, restart, same state, kill switch
  preserved.
* Security audit executed against real paths; one honesty defect and one 500 fixed; token no longer
  printed to a journal.
* Wheel build + install into a clean venv; installer executed end-to-end in a temporary HOME.
* Measured idle: 0.05 % CPU, 32 MB RSS, 3 threads. Measured soaks: 5 minutes (20 ticks, 0
  failures, median 38.9 ms, +0.1 MB RSS) and 1 hour (60 ticks, 0 failures, median 46.0 ms).

## What was not verified (and is not claimed)

* Voice on real hardware (no microphone/ASR/TTS here; simulated in tests).
* OCR/vision (no tesseract, no vision model).
* systemd/Termux autostart as a running service.
* A human visual review in a browser (no browser binary in the build environment).
* A 24 h+ soak. One hour is the longest run measured; no multi-day claim is made.
* Any model-provider integration against a live vendor in this session (tested with a local fake).

## Upgrade notes

Schema is unchanged at 12. Re-run `scripts/install.sh` to upgrade; data and settings are preserved.
Back up first if you use a custom deployment: `jarvis backup`.

## Known limitations

At-least-once notification delivery (no exactly-once guarantee), lexical retrieval, no shell
execution, single-host leases, no TLS on loopback, local OS access equals API access, and the product
is a local web app plus CLI — not a desktop app.
