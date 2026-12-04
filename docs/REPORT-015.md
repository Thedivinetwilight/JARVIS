# Mission 015 — Final operational handover and release preparation

**Date:** 2026-12-04 · **Version:** `1.0.0rc1` · **Schema:** 12
**Repository:** `Thedivinetwilight/JARVIS` · **Default branch:** `main`
**Merged commit:** `6579bf7` (`6579bf70f7102559d9fdf1915f2af079b5fd2194`)
**Release lock:** `898d919` (`898d919c613a2d4072b5ae5ef81dd27126485ab0`)
**Mission type:** operational handover. No feature, no schema change, no change to the merged
executable code or tests.

**Verdict: OPERATIONAL HANDOVER COMPLETE WITH OWNER ACTIONS REQUIRED** — see §14.

---

## A. Repository verification (Phase 1)

Every value below was read from the repository and the GitHub API during this mission, not carried
over from an earlier report.

| Item | Value | How it was checked | Label |
|---|---|---|---|
| Default branch | `main` | `gh repo view --json defaultBranchRef` | VERIFIED |
| `main` HEAD | `6579bf7` — *Merge pull request #3* | `gh api repos/…/commits/main` | VERIFIED |
| Merge commit exists, is a real merge | parents `210379a` + `988cac2` | `git log -1 --format='%p' 6579bf7` | VERIFIED |
| Release lock | `898d919` — ancestor of `main` | `git merge-base --is-ancestor` | VERIFIED |
| `src/` tree at lock and at `main` | `508b1c0…` (identical) | `git rev-parse 898d919:src main:src` | VERIFIED |
| `tests/` tree at lock and at `main` | `e17a8d9…` (identical) | same | VERIFIED |
| Code/test drift since the lock | none (`git diff --stat 898d919..origin/main -- src tests` empty) | git | VERIFIED |
| Working tree | clean on `arena/0680961f-jarvis` at `8719246` before this mission's documentation | `git status --porcelain` | VERIFIED |
| PR #3 | **MERGED** 2026-12-04T11:28:06Z | `gh pr list --state all` | VERIFIED |
| PR #2 | MERGED 2026-12-04T11:28:08Z, recorded merge commit `64739fe` | same | VERIFIED |
| CI on `main` | `tests` workflow on `6579bf7`, event `push`, **success** | `gh run list --branch main` | VERIFIED |
| Version | `1.0.0rc1` in `pyproject.toml` and `jarvis.__version__` | grep | VERIFIED |
| Schema | 12 (`LATEST_VERSION`; `doctor` reports `12/12`, no pending migration) | `jarvis doctor` | VERIFIED |
| GitHub releases | none (`gh release list` → empty) | gh | VERIFIED |
| Tags | none (`git tag` → empty; API tags → 0) | git + API | VERIFIED |
| Branch protection on `main` | **none** (`protected: false`, no required checks) | `gh api …/branches/main` | VERIFIED |
| Package publication | **not published** — `pypi.org/pypi/jarvis-assistant/1.0.0rc1` → **404** | HTTPS GET to PyPI | VERIFIED |

### A.0 The identifiers in the mission brief were checked, not assumed

| Brief says | Repository says | Match |
|---|---|---|
| merged commit `6579bf70f7102559d9fdf1915f2af079b5fd2194` | `git rev-parse origin/main` → `6579bf70f7102559d9fdf1915f2af079b5fd2194` | **exact** |
| release lock `898d919c613a2d4072b5ae5ef81dd27126485ab0` | `git rev-parse 898d919` → `898d919c613a2d4072b5ae5ef81dd27126485ab0` | **exact** |

### A.1 Two history facts worth knowing

1. **`main`'s first-parent line is trivial.** Its only pre-merge content is `210379a` *"Initial
   commit"* — two files (`README.md`, `.gitignore`). The entire product arrived through the PR #3
   merge (`6579bf7`), whose second parent `988cac2` descends from the orphan root `64739fe`
   ("Genesis 0.1", 62 files). Nothing is missing; the shape is simply unusual, and it is why
   `git diff 64739fe..6579bf7` shows 151 files / +37 638 lines.
2. **PR #2's recorded merge commit is that orphan root**, and its merge added no commit to `main`'s
   first-parent chain. Both PRs were merged within two seconds of each other. This is recorded rather
   than interpreted: the merged *content* on `main` is what the audit above verifies, and it matches
   the release lock exactly.

### A.2 Post-merge commits

After the merge, this branch received documentation commits only (`d2b3f88`, `8719246`, and this
mission's). `git diff --stat 898d919..HEAD -- src tests` is empty, and it will be re-checked at the end
of the mission (§13).

---

## B. Documentation reconciliation (Phase 2)

### B.1 What was wrong

| Document | Old statement | Corrected to |
|---|---|---|
| `docs/STATUS.md` | "PR #3 is open and unmerged by instruction"; **694 passed**; CI green on `5843d2e`; last update 2026-12-03 | merged state, **705 passed**, CI on `6579bf7`, Mission 014/015 sections |
| `docs/REPORT-014.md` | written before the merge — recommendation only, no merge event, run D "in progress" | owner-authorization, merge event and commit, post-merge CI, run D/E/F status; §A keeps the withdrawn defect #8 episode |
| `docs/SOAK-REPORT.md` | run D in progress, run E at 0.23 h with owner-reported figures | runs D and E closed with verified figures, run F started on the merged tree |
| `README.md` | `pytest  # 686 tests` | `# 705 tests` |
| `CHANGELOG.md` | 1.0.0rc1 listed Missions 011–012 only | Missions 013–015 added, merge and publication status set |
| `docs/RELEASE-NOTES-1.0.0rc1.md` | "not published … the repository at branch `arena/…` is the artifact"; 694 tests | merged on `main` at `6579bf7`, 705 tests, soak record, limitations |

### B.2 What was preserved

History is not rewritten. `docs/REPORT-013.md` is untouched. Mission 014's report keeps its
chronology, including the defect it withdrew, and gains a post-merge section rather than a rewrite.
Every superseded statement is marked as historical where it is left in place.

### B.3 Consistency check (final)

All documents now agree on: version `1.0.0rc1`, schema 12, branch `arena/0680961f-jarvis` (working) /
`main` (merged), merged commit `6579bf7`, release lock `898d919`, **705 tests**, CI green on 3.10–3.13
plus the package job, merge status **merged**, publication status **not published, no tag, no
release**, and the limitation list in §12.

---

## C. Release-lock integrity

* `898d919` is the last commit that changed executable code or tests. `src/` tree `508b1c0…` and
  `tests/` tree `e17a8d9…` are byte-identical at the lock, at `main`, and at this branch's tip.
* The wheel rebuilt from the current tree during this mission is **435 711 bytes** — the same size as
  the artifact built from the lock in Mission 014, from the same source tree.
* Wheel contents inspected: 79 files, dashboard assets present (`jarvis/ui/{index.html,app.js,styles.css,favicon.svg}`),
  **no `tests/` and no data files inside**, `Requires-Python: >=3.10`, single console script
  `jarvis = jarvis.cli:main`, one optional extra (`dev` → pytest). No runtime dependencies.
* Local suite on the merged tree: **705 passed, 0 failed, 0 skipped in 193.08 s**.

---

## D. Soak status — verified, not reported (Phase 2.2)

Raw evidence for every run is now preserved in the repository:
`docs/evidence/soak/run-d/` and `docs/evidence/soak/run-e/` (sampler metrics, workload requests and
the service log, gzipped, with a provenance file in `docs/evidence/soak/README.md`). The figures below
were recomputed from those files with the Mission 014 analyser, not copied from a message.

| Run | Build | Start (UTC) | End (UTC) | Active | Wall | Suspension | Requests | Failures | Tracebacks | Disposition |
|---|---|---|---|---|---|---|---|---|---|---|
| D | `898d919` (lock) | 2026-12-04 09:57:20 | 11:28 | **1.18 h** | 1.51 h | 1 224 s | **223/223** | **0** | **0** | closed — host suspension |
| E | merged tree (`508b1c0…`) | 11:28:25 | 12:02 | **0.25 h** | 0.56 h | 1 159.5 s | **48/48** | **0** | **0** | closed — host suspension |
| F | merged tree (`508b1c0…`) | 12:02:47 | running | counting | — | none so far | — | — | — | running |

Run D detail (verified): RSS 35.2 MB, peak 38.1 MB, 3 threads, 7 descriptors, database 2 036 KB,
median 74.3 ms, p95 183.9 ms, p99 205.3 ms, max 224.2 ms. Every request kind succeeded, including
the interrupted-connection probes (4/4) that failed in runs B and C because of a harness port bug now
fixed.

Run E detail (verified): RSS 34.4 MB, peak 36.3 MB, 3 threads, 7 descriptors, database 884 KB, median
70.9 ms, p95 166.5 ms. Two suspensions in the same hour of wall time: the container is guaranteed
neither continuous CPU nor continuous wall clock.

**What this does and does not establish.** It establishes that the release candidate ran for 1.18 h
of *active* time with zero failed requests, zero tracebacks, flat threads/descriptors and bounded
memory, and that a 20-minute host suspension cost no request, no restart and no catch-up storm. It
does **not** establish a 24 h continuous soak, and no aggregate of active hours is presented as one.
Gate **G9 remains "limitation documented"**. Cumulative verified active time across runs A–E is
recorded in `docs/SOAK-REPORT.md`; it is not a substitute for continuity.

---

## E. Owner-machine readiness (Phase 3)

**The owner's machine was not accessible to this mission, and no claim is made about it.** Everything
below was executed on the validation container: Linux 6.1.158+ x86_64, **2 vCPU**, 3.9 GB RAM,
19 GB free disk, Python 3.11.2, **no GPU** (`/dev/dri` absent), **no audio device** (`/dev/snd`
absent), **no display** (`DISPLAY` unset), no local model server. A container install is not an
install on the owner's computer; §16 of the runbook is the owner-run checklist that closes the gap.

### E.1 Installation (verified here)

| Check | Result | Label |
|---|---|---|
| `bash scripts/install.sh` from a checkout | success in ~9 s; venv at `~/.local/share/jarvis/venv`, launcher at `~/.local/bin/jarvis` | VERIFIED |
| Virtual environment isolated | `jarvis.__file__` inside the venv's `site-packages`; repository not on `sys.path` | VERIFIED |
| Executable available | `jarvis --version` → `jarvis 1.0.0rc1` (PATH note printed by the installer) | VERIFIED |
| Data directory created, permissions | `~/.jarvis` mode `700`; `api_token` and `server_secret` mode `600` | VERIFIED |
| Database initialises | `jarvis init` → schema 12; `jarvis doctor` → `quick_check ok`, 0 FK violations, FTS5 available | VERIFIED |
| Diagnostics work | `jarvis diagnostics` → `health: ok` with two informational issues (runtime paused by kill switch; no provider) | VERIFIED |
| Dashboard assets present | installed package carries `jarvis/ui/*`; `/ui` served | VERIFIED |
| No paid service required | zero runtime dependencies; deterministic mode works with no provider | VERIFIED |
| Uninstall preserves data by default | launcher and venv removed, `~/.jarvis` intact; reinstall → earlier memory still found | VERIFIED |
| Install over existing data | not performed on owner data; the runbook mandates `jarvis backup` first (§2.2, §16) | N/A |

---

## F. Local-model operation (Phase 4)

No local inference server exists on this machine (`ollama`, `llama-server`, `llamafile`, `vllm` absent;
nothing listening on 11434/8080/8000/5000). `jarvis models` → `{"models": [], "reason": "no model
provider is configured; deterministic paths only"}`; `capabilities.provider.status` → `unavailable`.

The gateway contract was exercised with a **MOCKED** OpenAI-compatible stub (never shipped, in
`/tmp` only):

| Check | Result | Label |
|---|---|---|
| Detection | no local server found; documented Ollama/llama.cpp/vLLM configuration path | VERIFIED |
| Endpoint configuration | `JARVIS_OPENAI_BASE_URL=http://127.0.0.1:8899/v1`, `JARVIS_OPENAI_MODEL=stub-model` accepted; model listed as `local: true` | MOCKED |
| Real inference through the stub | answer carried the stub's text; `provider.outcome: ok`; 123 ms | MOCKED |
| Latency measurement | 123.3 / 123.4 ms recorded in the cycle payload | MOCKED |
| Malformed response | `outcome: malformed_response` ("unexpected response shape"), cycle still completes from local memory | MOCKED |
| Empty content | `outcome: refused` ("returned no text (finish_reason=stop)") | MOCKED |
| Unavailability | `outcome: unavailable` ("Model server unreachable: ConnectionRefusedError"); answer states the failure and that it answered from local memory | MOCKED |
| Recovery after failure | next cycle without the server answers deterministically; configuring the server again restores model answers | MOCKED |
| No silent cloud fallback | remote `http://` endpoint refused at start-up (`ValueError: Plain http is only allowed for loopback provider endpoints`, exit 1); remote `https://` with `JARVIS_NETWORK_ENABLED=false` → `provider: null`, deterministic answer, **no call made** | VERIFIED |
| Real local model inference | not possible here | UNAVAILABLE |

**Capabilities without a model** (VERIFIED by use): memory save/search/export, recall, time, workspace
reads, objectives that match a known capability, schedules, reminders, diagnostics, backup/restore,
dashboard, kill switch, pairing. **Requires a model:** free-form conversation, research synthesis,
open-ended planning, vision narration. JARVIS states this rather than pretending.

The misconfiguration path prints a Python traceback instead of a one-line error. Safety is correct
(it fails closed before any call); the presentation is a cosmetic defect, recorded in §12, not fixed
(code changes require owner authorization).

---

## G. Operational readiness (Phases 5–8)

Full procedures are in **`docs/OPERATIONS-RUNBOOK.md`**; this section records what was *executed*.

### G.1 Commands verified by running them

`init` · `status` · `doctor` · `diagnostics` · `up` · `serve` · `ui` · `ask` · `think` (via pipeline) ·
`memory save|search|export` · `objective` · `schedule add|list` · `runtime status|start|stop` ·
`monitors status` · `notifications inbox|list|inventory` · `ops` · `pair code|list|revoke` ·
`capabilities` · `identity` · `state` · `events` · `resume` · `attention` · `backup` · `restore` ·
`models` — all against the **installed** copy in a throwaway `HOME`, not against the checkout.

### G.2 Lifecycle

| Check | Result | Label |
|---|---|---|
| `jarvis up` starts API + dashboard + scheduler + runtime | listening on `127.0.0.1`; startup banner lists data, workspace, model, runtime, scheduler, egress, token file | VERIFIED |
| `/health` | `{"ok": true, "version": "1.0.0rc1", "mode": "local"}` | VERIFIED |
| Graceful stop (`SIGTERM`) | prints `Stopping…` / `Stopped. Data is committed.`; port released; `curl` exit 7; no process left | VERIFIED |
| Confirm stopped | `ss -ltnp` empty, `curl` refused, `pgrep` empty — all three documented | VERIFIED |
| Restart preserves state | memory, schedule, kill-switch flag intact after stop/start | VERIFIED |

### G.3 Security procedures

| Check | Result | Label |
|---|---|---|
| Token file permissions | `600` inside a `700` home | VERIFIED |
| Token absent from logs | grep for the token prefix in the service log → 0 matches | VERIFIED |
| Token rotation | delete `api_token` → restart → new token `600`; **old token 401**, new token 200 | VERIFIED |
| Pairing | `pair code` → `POST /v1/pairing` → 200 with device token → appears in `pair list` → `pair revoke` removes it | VERIFIED |
| Loopback-only default | service binds `127.0.0.1`; `JARVIS_HOST` documented as "do not change" | VERIFIED |
| No TLS claim | runbook states plainly that there is no TLS and no proxy may be placed in front | VERIFIED |
| Egress default-deny | `network_enabled: false`; 6 declared services; offline harness 17/17 (Mission 014) | VERIFIED |
| Approval procedure (R10) | six-step mandatory owner procedure written; **no expiry implemented**, as instructed | VERIFIED (documented) |
| Kill switch | `runtime stop` → `enabled:false`; diagnostics says paused; survives restart; `serve` never re-arms | VERIFIED |
| Kill-switch semantics | *a pause takes effect at the next scheduler tick; already-dispatched work may finish* — stated in the runbook and in `REPORT-014` §K | VERIFIED |

### G.4 Backup and recovery

| Check | Result | Label |
|---|---|---|
| `jarvis backup` | snapshot with `sha256`, `bytes`, `integrity.quick_check: ok` (626 688 B test DB) | VERIFIED |
| `jarvis restore <file> --yes` | validated, wrote `pre-restore-<ts>.sqlite3`, replaced, `quick_check ok`, schema 12, 0 FK violations | VERIFIED |
| Corrupt-database path | quarantine + refuse-on-invalid behaviour verified in Mission 014 (20/20 crash checks); not re-run against live owner data | VERIFIED (harness) |
| Crash recovery | SIGKILL → restart → integrity ok, state intact (Mission 014) | VERIFIED |
| Data location documented | `$JARVIS_HOME/jarvis.sqlite3`, backups in `$JARVIS_HOME/backups/` | VERIFIED |
| Export | `jarvis memory export --out <file>` → JSON, no token inside | VERIFIED |
| Retention | no automatic pruning of episodic turns; affect records expire after `JARVIS_AFFECT_RETENTION_DAYS` (30) | VERIFIED |
| Maintenance (VACUUM) | stop → backup → `VACUUM` via the shipped interpreter → `quick_check ok`, 0 FK violations, memory intact → restart | VERIFIED |
| `sqlite3` CLI availability | **not installed** in this container; procedure uses the venv's Python instead | VERIFIED |

### G.5 Monitoring and notifications

| Check | Result | Label |
|---|---|---|
| `jarvis diagnostics` | aggregated report; identifies pause state and missing provider as informational issues | VERIFIED |
| `jarvis doctor` | integrity, schema, backups, configuration, permissions; `--fix-permissions` available | VERIFIED |
| Monitor inventory | every source `enabled: false` on a fresh install — monitoring is opt-in | VERIFIED |
| Notification channels | `inbox` available; `notify-send` unavailable with the reason recorded — inbox remains the path | VERIFIED |
| Delivery semantics | at-least-once (ADR-0038); `notifications history` distinguishes queued from delivered | VERIFIED (documented + code) |
| Resource visibility | RSS/CPU/threads/fds/database size observable from the sampler; documented expectations (~31–35 MB, 3 threads, 7 fds) | VERIFIED |

### G.6 Services at login (Phase 5.2)

| Platform | Status | Why |
|---|---|---|
| Linux systemd user unit (`scripts/jarvis.service`) | **UNVERIFIED** | container has systemd as PID 1 but no user bus (`systemctl --user` → "Failed to connect to bus"); no service was installed or enabled, per mission rule |
| Termux supervision (`scripts/termux-boot.sh`) | **UNVERIFIED** | no Android device |
| Windows start-up | **UNVERIFIED** | no Windows machine; no file exists, manual Task Scheduler steps documented |

Documented caveat found by reading the unit: `ProtectHome=read-only` + `ReadWritePaths=%h/.jarvis`
means a `JARVIS_WORKSPACE` outside `~/.jarvis` will be read-only under that unit. The runbook tells the
owner how to work with it.

---

## H. Release governance (Phase 9)

| Item | State | Label |
|---|---|---|
| Branch protection on `main` | **none**; no required status checks | VERIFIED |
| Force-push protection | none (follows from no protection) | VERIFIED |
| Rulesets | none observed | VERIFIED |
| Tags | none | VERIFIED |
| GitHub releases | none | VERIFIED |
| Package published | **no** — `pypi.org/pypi/jarvis-assistant/1.0.0rc1` → 404 | VERIFIED |
| Unreviewed changes since the lock | none in `src/` or `tests/` | VERIFIED |
| Merged ≠ released | stated in release notes and here: merging is not publication | VERIFIED |

### H.1 A publication problem the owner must decide on

The distribution name **`jarvis-assistant` is already taken on PyPI** by an unrelated project
(version 0.1.3, author Michał Kacprzak, GitHub `MichalKacprzak99/jarvis`). JARVIS `1.0.0rc1` is not
published; if the owner ever asks to publish, an upload under this name would be rejected as a name
conflict. The options — rename the distribution (release-metadata change), publish to a private index,
or do not publish at all — are decisions for the owner, not for this mission. **No metadata was
changed.**

### H.2 Recommendations (no settings changed)

1. Require the `tests` workflow (all four Python versions + package job) on `main`.
2. Require a pull request before merging, and disallow force pushes and deletions on `main` and on any
   release branch.
3. Protect release tags (`v*`) so a tag can only be created by an owner-approved flow.
4. Attach the built wheel's `sha256` to any release, and record which commit produced it (the
   provenance chain used in this mission: lock commit → tree hash → wheel size/hash).
5. Decide the package name before any publication attempt.

---

## I. Documentation deliverables

| File | Purpose |
|---|---|
| `docs/REPORT-015.md` | this report |
| `docs/OPERATIONS-RUNBOOK.md` | the owner's manual: install, config, run, approvals, kill switch, security, backup, maintenance, troubleshooting, owner-machine checklist |
| `docs/evidence/soak/` | raw sampler/workload/log evidence for runs D and E, with provenance and hashes |
| `docs/STATUS.md` | authoritative status, updated to the merged state and 705 tests |
| `docs/REPORT-014.md` | Mission 014 record + post-merge reconciliation section |
| `docs/SOAK-REPORT.md` | runs A–F, verified figures, suspensions recorded |
| `README.md` | test count corrected |
| `CHANGELOG.md` | Missions 013–015, merge and publication status |
| `docs/RELEASE-NOTES-1.0.0rc1.md` | owner-facing release notes for the merged candidate |

---

## J. Changes made in this mission

Documentation only. `git diff --stat 898d919..HEAD -- src tests` is empty (re-checked at §13).

* New: `docs/REPORT-015.md`, `docs/OPERATIONS-RUNBOOK.md`, `docs/evidence/soak/**` (small, gzipped).
* Updated: `docs/STATUS.md`, `docs/REPORT-014.md`, `docs/SOAK-REPORT.md`, `README.md`,
  `CHANGELOG.md`, `docs/RELEASE-NOTES-1.0.0rc1.md`.
* No source file, test file, dependency, schema, permission or automation was changed. No service was
  installed or enabled. No tag, release or package was created. No branch protection was changed.

---

## K. Defects observed but not fixed (per the change policy)

| # | Observation | Severity | Impact | Disposition |
|---|---|---|---|---|
| 1 | Remote plain-`http` provider URL fails with a Python traceback instead of a one-line error | P3 | cosmetic; fails closed before any network call | documented with workaround |
| 2 | `jarvis backup` leaves `-shm`/`-wal` sidecar files beside the snapshot | P3 | cosmetic; the `.sqlite3` file is complete | documented |
| 3 | `jarvis runtime start` output shows a nested `"enabled": false` from the previous daemon record alongside the new `"enabled": true` | P3 | confusing at first glance; state is correct (`runtime status` is unambiguous) | documented |
| 4 | No automatic retention/compaction for episodic turns; no `jarvis vacuum` command | P3 | database grows ~1.5 MB/100 requests | documented maintenance procedure (§12.2 runbook) |
| 5 | Distribution name `jarvis-assistant` is taken on PyPI | governance | blocks publication as-is | owner decision (§H.1) |

None is a P0/P1, none justifies touching the merged candidate, and all are recorded rather than
silently tolerated.

---

## L. Remaining limitations

1. **No continuous 24 h soak.** Every long run was ended by a host suspension (run A 14.68 h gap, run
   D 1 224 s, run E 1 159.5 s). Gate G9 remains "limitation documented".
2. **Owner hardware unverified.** Only a 2 vCPU / 3.9 GB container without GPU, audio or display was
   available. Installation on the owner's machine is UNVERIFIED until §16 of the runbook is run there.
3. **No real local model tested.** The gateway contract was verified against a MOCKED server; real
   Ollama/llama.cpp latency and output quality are UNAVAILABLE here.
4. **Voice, OCR, vision model, desktop control, desktop notifications** UNAVAILABLE (no microphone,
   audio device, display, OCR engine or vision model).
5. **systemd/Termux/Windows autostart** UNVERIFIED; no service installed.
6. **R10 deferred** — approval proposals do not expire; mandatory manual procedure documented.
7. **R11 accepted** (`args_digest` not re-compared at execution) and **R12 accepted** (stale vision
   reason string), as recorded in Mission 014.
8. **Rule-based planner** — objectives that do not match a known capability are honestly reported as
   `blocked`, not simulated.
9. **Publication blocked by name conflict** (§H.1).

---

## M. Release recommendation

**The merged candidate is fit for owner-operated use, within these limits:** local-only, deterministic
without a model, one process, documented backup/restore, an approval workflow that requires the owner
to read before approving, and a kill switch that means what it says.

**Not authorized by this mission, and not done:** publishing 1.0.0, uploading packages, creating a
release or tag, installing a persistent service, changing branch protection, enabling paid APIs,
exposing the service publicly, deleting data, or modifying approval logic or the merged executable
code.

---

## N. Owner actions required

1. **Run the owner-machine checklist** (`docs/OPERATIONS-RUNBOOK.md` §16) on the computer where JARVIS
   will live, and send back the output if anything differs from this report.
2. **Set `JARVIS_WORKSPACE` explicitly** — the default is the current directory.
3. **Decide about autostart** (systemd user unit / Termux / Windows). Nothing was installed; the
   runbook has the manual steps and the `ReadWritePaths` caveat.
4. **Take a first backup** after your real data is in place, and keep a copy off the machine.
5. **Decide the publication question** (§H.1) — the package name is taken; decide rename, private
   index, or no publication.
6. **Decide on branch protection** (§H.2) — recommendations only, nothing changed.
7. **Read the R10 approval procedure** (§8.1 of the runbook) before approving anything. Approval
   proposals never expire.
8. **Accept or reject the P3 observations** in §K; none was fixed without authorization.
9. **Authorise a local model** if you want free-form conversation: install Ollama or llama.cpp
   yourself, tell this project which model, and the runbook's §7.2 makes it a configuration change,
   not a code change.

---

## O. Final verdict

**OPERATIONAL HANDOVER COMPLETE WITH OWNER ACTIONS REQUIRED.**

The repository is verified at the merged commit with the release lock intact and CI green; the
documentation agrees with itself and with the code; the soak evidence is preserved and honestly
bounded; installation, backup, restore, security procedures and the kill switch were executed here and
written down; and the parts that could not be verified — the owner's machine, a real local model,
autostart, and a 24 h continuous run — are labelled as unverified rather than assumed.
