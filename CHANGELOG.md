# Changelog

## 1.0.0rc1 — 2026-12-03 (release candidate)

Missions 011 (unified integration) and 012 (hardening, product experience, release).

### Added
- **Owner dashboard** (`/ui`): Conversation, Objectives, Memory, Activity, System, Settings; dark/light;
  CSP; token in the URL fragment or pasted once; honest empty/loading/error states.
- **One capability registry** (`jarvis capabilities --registry`, `GET /v1/capabilities`): 54 entries
  (19 subsystems + 35 tools) with input/output, permissions, resources, execution, failure,
  verification, live status and reason.
- **Aggregated diagnostics** (`jarvis diagnostics`, `GET /v1/diagnostics`, System view): runtime,
  scheduler, objectives, memory, monitors, notifications, attention, voice, registry, resources,
  failures, recovery, with issue severities.
- **`jarvis up`** — one foreground process for API, dashboard, scheduler and runtime; graceful
  SIGTERM; prints a terminal-only token link.
- **`jarvis ui`**, **`jarvis backup`**, **`jarvis restore`**.
- **Integrated workflows A–F** and `jarvis eval integration` (research→action, voice→workspace,
  proactive recovery, visual assistance, persistent objective, shared-state invariants).
- **Backup/restore** with manifest, sha256, integrity check, newer-schema refusal and a pre-restore
  safety copy.
- **Packaging and installation**: wheel carries `ui/`; `scripts/install.sh`, `scripts/uninstall.sh`,
  `scripts/jarvis.service` (user unit), `scripts/termux-boot.sh`.
- **Soak tool** (`python -m jarvis.soak`) and measured resource report.
- Docs: PRODUCT, INSTALLATION, TROUBLESHOOTING, API, CLI, SECURITY-AUDIT, SOAK-REPORT, MISSION-011,
  MISSION-012, REPORT-011-012, release notes.
- 40 new tests: ui (8), diagnostics (9), lifecycle (2), integration eval (3), backup (6),
  failure injection (12).

### Changed
- `jarvis serve` starts the proactive runtime when it is enabled (previously only the scheduler ran);
  `--no-runtime` opts out. `serve` never re-arms the kill switch.
- `/v1/audio/capabilities` reports the live voice inventory instead of the old stub, and requires
  `audio.capture` (the natural scope for that client).
- `selfmodel` interfaces report the dashboard, runtime, and the real voice components.
- Version `1.0.0rc1`; schema stays **12** (no new persistent state).

### Fixed
- `GET /v1/audio/capabilities` → HTTP 500 for scoped audio tokens (stale key after voice inventory
  normalisation).
- API token no longer printed in the service URL when stdout is not a terminal (journal leakage).
- Intermittent CI failure in the erasure suite: the residue check used bare five-digit markers that
  can occur incidentally in timestamps/session ids. Markers are now anchored (`k91357q`, `k24680q`);
  the product's forget/checkpoint behaviour was correct and is unchanged.

### Security
- New opt-in `JARVIS_TRUSTED_HOST_SUFFIXES` for a reverse proxy the owner controls; default empty,
  foreign origins still rejected.
- Dashboard assets served from a fixed whitelist; CSP without inline script or eval.
- Full audit in `docs/SECURITY-AUDIT.md`.

### Known limitations
- Voice not verified on real hardware; no OCR engine or vision model here.
- No 24 h+ soak (5 minutes measured); no systemd/Termux service run in this environment.
- No published artifact; PR open by instruction.

## 0.9.0 — Missions 009–010
Local voice interface and always-on proactive runtime (schema 12).

## Earlier
See `docs/STATUS.md` and `docs/MISSION-001.md` … `docs/MISSION-010.md`.
