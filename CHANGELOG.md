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

### Fixed while verifying (Mission 013)

Verification of the 1.0.0rc1 tree found thirteen defects, none release-blocking; all are fixed here
with regression tests. Full evidence: [REPORT-013.md](docs/REPORT-013.md).

- **Self-contained "remember" statements were treated as unresolved references.** "Remember that the
  pump draws 2A" asked which objective/file the "that" referred to; it is now stored as stated
  (`intent.py`, `tests/test_pipeline.py`).
- **"Create a goal: …; steps: …" was routed to the objective planner** and answered "no capability …
  can pursue that objective", instead of creating the goal (`interpret.py`, `intent.py`).
- **Planner refusals claimed no capability existed** when the real reason was an unmatched phrasing
  (`objectives.py`).
- **The dashboard reported "verification n/a"** for runs whose verification was a `{state, evidence}`
  object (`ui/app.js`, `tests/test_ui.py`).
- **The Objectives "All" filter hid finished objectives** (`ui/app.js`).
- **The System view showed no failures/recovery panel** (new panel + `ui/index.html`).
- **Episodes were recorded as `-> running` forever**, because the pipeline recorded the status before
  the run was marked completed (`pipeline.py`).
- **`jarvis up` silently re-armed a paused runtime.** Starting the service is not an approval to
  resume proactive work; the persisted kill switch now wins, and `--runtime` re-arms explicitly
  (`cli.py`, `tests/test_lifecycle.py`).
- **`workspace.read` did not flag prompt-injection text in files** (web pages and OCR already did).
  Reads now return `injection_suspected`, the operations ledger journals the boolean, and an answer
  that touched such a file carries a warning (`workspace.py`, `tools.py`, `objectives.py`).
- **User errors printed tracebacks.** A corrupt/unreadable database, an unwritable home, a missing
  OCR engine, an unknown objective id and similar domain refusals now print one `error: …` line and
  exit non-zero (`cli.py`).
- **`jarvis restore` was unusable exactly when it was needed:** with a corrupt live database it
  raised `sqlite3.DatabaseError` and left a zero-byte "safety copy". It now quarantines the damaged
  file as `jarvis.sqlite3.corrupt-<stamp>` and restores the validated archive
  (`backup.py`, `tests/test_backup.py`).
- **Three SQLite connections were left to the garbage collector** (both backup/restore snapshot paths,
  the memory-evaluation read and one test that used `with sqlite3.connect(...)`). Python 3.13 reports
  those as `ResourceWarning`, which failed `tests/test_migrations.py` in CI while 3.10–3.12 stayed
  green; every connection is now closed explicitly (`backup.py`, `memory_eval.py`, `tests/test_backup.py`).
- **The acceptance credential check could not fail:** its fixture secret was 33 characters after
  `AIza`, but the pattern needs 35, so it never matched anything; the check now uses a real key shape
  and also scans stored memories (`final_acceptance.py`).

### Verification (Mission 013)

- `python3 -m pytest -q` — **694 passed, 0 failed, 0 skipped, 185 s** (Python 3.11.2, Linux x86_64).
- All twelve fixed evaluations pass (objectives 28 scenarios, integration 6/6, runtime acceptance
  9/9, monitor 18/18, voice 14/14, cognition/memory/vision 13/13, research 17/17, computer 14/14,
  acceptance 7/7); objective suite: completion 0.6071, verified completion 1.0, false completion 0.0.
- End-to-end lifecycle, six dashboard views and a 30/30 security audit were executed against a live
  service; details and the honest hardware labels are in [REPORT-013.md](docs/REPORT-013.md).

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
