# Mission 012 — Hardening, Product Experience & Release

_Branch `arena/0680961f-jarvis` · version 1.0.0rc1 (release candidate) · schema 12 · 2026-12-03_

## 1. Security audit

The full table — area, control, evidence, residual risk — is in [SECURITY-AUDIT.md](SECURITY-AUDIT.md).
It was executed against the real code paths, not a design checklist. Summary of the areas audited
and the outcome:

| Area | Outcome |
|---|---|
| Authentication (static token, scoped device tokens, pairing) | Sound; single-use codes, digest storage, revocation, throttling. Tests: `test_auth.py`. |
| Local API exposure / binding | Loopback-only enforced in the CLI; Host/Origin checks; no TLS, therefore no non-loopback bind. New: opt-in `JARVIS_TRUSTED_HOST_SUFFIXES` for a proxy the owner controls. |
| Permissions / approval | Policy evaluated per operation; model and external content cannot approve, widen scopes or add capabilities. Tests: `test_injection.py`, `test_api_scopes.py`. |
| Tool / command execution | 35 tools, risk classes, writes need approval, no shell, computer program allow-list. |
| File & workspace boundaries | Read-only, configured roots, sensitive-file refusal, traversal refusal (tested). |
| Research retrieval / SSRF | Egress default-deny, allow-list, loopback opt-in, GET only, redirect handling, body caps. |
| Prompt injection / external content | Fenced untrusted blocks, no instruction execution, answer assertions. Tests: `test_injection.py`. |
| Model output | Proposals are data, never approvals; read-only auto-execution only via an explicit flag the API never sets. |
| Voice | Local adapters only, explicit capture, no upload, transcript treated as untrusted. |
| Monitoring | Five opt-in sources; no camera, microphone, clipboard, browser history, messages or location. Interval floor. |
| Notifications | Local channels only; quiet hours, budgets, dry-run, dedupe, at-least-once stated. |
| Credentials / secrets | Env-only, redaction, token file 0600, server secret 0600, no secrets in logs or events. Tests: `test_redact`, `test_erasure`. |
| Database / local data | Owner-only modes, WAL, integrity checks, audited erasure, backups. |
| Runtime control / kill switch | Persisted flag; `serve` never re-arms it; graceful shutdown tested in a real process. |
| New surface: dashboard | Public shell with no data; fixed asset whitelist; CSP; same-origin only; token never in `localStorage`; every control authenticated. |

One real issue was found and fixed during the audit: `GET /v1/audio/capabilities` still returned the
pre-Mission-009 stub ("speech adapters not implemented") and, after the voice normalisation change,
raised a `KeyError` for a scoped audio client (HTTP 500). It now reports the live inventory and is
covered by `test_api_scopes.py`.

## 2. Failure injection

`tests/test_failure_injection.py` (12 tests) breaks real dependencies one at a time:

| Injected failure | Observed behaviour |
|---|---|
| Model provider raises | deterministic fallback; provider outcome recorded; no answer claimed |
| SQLite constraint violation mid-transaction | rollback; state unchanged |
| Monitor source raises | tick continues; error recorded; configuration still readable |
| Scheduler tick raises | tick completes as degraded; error names the scheduler |
| Research search endpoint 500 | errors recorded; no invented answer or source |
| Computer program not allow-listed | refused with a reason, nothing launched |
| Broken PNG / path outside workspace | `PerceptionError`; no invented description |
| No microphone/ASR/TTS | `VoiceUnavailable` naming the missing components |
| No notification channel | inbox row still stored; channel inventory says unavailable |
| Undeclared egress host | `EgressDenied` |
| Workspace traversal | refused |
| Process died mid-operation | marked interrupted with unknown outcome; recoverable, not retried as success |

Runtime phase failure + recovery is also workflow C of `jarvis eval integration` (degraded tick,
next tick recovers, failure visible in events and diagnostics).

## 3. Persistence and restart

* Objectives, plans, schedules, memory, events, notifications, runtime ticks and the kill switch all
  survive a process restart (schema 12, WAL).
* `tests/test_lifecycle.py` starts the real service, creates work, stops it with SIGTERM, starts it
  again and finds the same task and completed objective; it then verifies the kill switch persists
  and that `serve` does not re-arm it.
* Interrupted operations are marked with an unknown outcome, never silently retried
  (`test_failure_injection.py`, acceptance test 06).

## 4. Measured resources (not estimated)

| Measurement | Value | How |
|---|---|---|
| Idle service CPU | **0.05 %** over 60 s (3 CPU ticks / 100 Hz / 60 s) | real `jarvis up`, interval 3600 s, `/proc/<pid>/stat` delta |
| Idle service RSS | **32 MB** (32 764 kB) | `/proc/<pid>/status` |
| Threads at idle | **3** (HTTP, scheduler, runtime) | `/proc/<pid>/status` |
| Tick latency (5-minute soak) | median **38.9 ms**, p95 **52.6 ms**, max 55.7 ms | `python -m jarvis.soak --seconds 300 --interval 15 --monitors` |
| Memory growth in 5-minute soak | **+0.1 MB** (30.4 → 30.5 MB) | same run |
| Database growth in 5-minute soak | **+20 KB** (626 688 → 647 168 bytes, 20 ticks) | same run |
| Failed ticks in soak | **0 / 20** | same run |
| Diagnostics cost | ~30–55 ms | `elapsed_ms` in the report |

**Soak duration actually run: 5 minutes.** No 24/48/72-hour run was performed; the environment does
not allow a multi-day unbroken session, and no multi-day result is claimed. The soak tool is in the
repository (`src/jarvis/soak.py`) so a longer run can be reproduced
(`python -m jarvis.soak --seconds 86400 --interval 30 --out soak.json`).

## 5. Packaging, install, upgrade, uninstall

* Wheel builds with setuptools and carries the dashboard assets (`package-data`); verified locally by
  building `jarvis_assistant-1.0.0rc1-py3-none-any.whl`, installing it into a fresh venv, running
  `jarvis init`, `jarvis diagnostics` and listing the packaged `ui/` files.
* `scripts/install.sh` (per-user, no sudo) was executed end-to-end in a temporary `HOME`: venv,
  install, launcher, `jarvis init`, correct PATH advice, working `jarvis --version` and diagnostics.
* Upgrade = re-run the installer (in-place venv update); the database is untouched and migrations run
  forward at startup (with a backup if a migration is needed).
* Uninstall = `scripts/uninstall.sh` (keeps data) or `--purge`.
* Autostart: `scripts/jarvis.service` (systemd user unit) and `scripts/termux-boot.sh` (runit) are
  provided. The unit passed `systemd-analyze verify` except for the expected "binary not installed
  at that path in this sandbox" check; **it was not started under systemd here** — no systemd user
  session exists in this environment. That limitation is stated in INSTALLATION.md.
* Backup/restore: `jarvis backup`, `jarvis restore <file> --yes`, validated in
  `tests/test_backup.py` (snapshot, manifest, permissions, safety copy, newer-schema refusal,
  corrupt-file refusal, CLI round-trip).

## 6. Documentation

New: `PRODUCT.md`, `INSTALLATION.md`, `TROUBLESHOOTING.md`, `API.md`, `CLI.md`, `SECURITY-AUDIT.md`,
`SOAK-REPORT.md`, `MISSION-011.md`, `MISSION-012.md`, `REPORT-011-012.md`, release notes and
changelog. Updated: README, STATUS, ROADMAP, ARCHITECTURE, CONFIGURATION, SECURITY, DECISIONS
(ADRs 0039–0043).

## 7. Release decision

**Release candidate `1.0.0rc1`, not 1.0.0.** The following 1.0 criteria are not met:

1. A multi-day soak (24 h+) was not run; only 5 minutes was measured here.
2. Voice was not verified end-to-end on hardware that has a microphone and a speech engine.
3. The dashboard was verified by HTTP and DOM tests, not by a human/browser on this machine (no
   browser binary).
4. The systemd/Termux autostart units were written and syntax-checked, but not run as services here.
5. No published artifact (no package index upload, no GitHub release). This repository is the
   artifact.
6. PR #3 remains open by instruction; nothing is merged to `main`.

Everything else in the 1.0 scope is implemented and green: 686 tests, 12 eval suites (retrieval reports metrics), integrated
workflows, security audit, backup/restore, installer, diagnostics and the interface.
