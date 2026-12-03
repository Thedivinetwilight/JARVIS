# Security audit — Missions 011/012

_Audit date: 2026-12-03 · version `1.0.0rc1` · scope: the code paths that can be reached by an owner,
a local process, a paired device, a model provider, external content or injected text._

Method: read the enforcing code, then attack it with the existing test suites and the new tests added
in these missions. Where a claim cannot be tested in this environment (hardware, systemd, TLS), it is
marked as unverified instead of assumed. No penetration test of a deployed network service was
possible: the service refuses non-loopback binds.

## 1. Findings

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | `GET /v1/audio/capabilities` returned the pre-Mission-009 stub (`asr: false, tts: false, "speech adapters not implemented"`) instead of the live voice inventory — a false claim in an API the dashboard reads. | Medium (honesty) | **Fixed**; now returns the real inventory and is covered by `test_api_scopes.py`. |
| 2 | After the voice normalisation change, the same route raised `KeyError` → HTTP 500 for a scoped audio client. | Low (availability) | **Fixed**; verified with a scoped device token. |
| 3 | The dashboard URL printed by `jarvis up` included the API token, which under systemd would be written to the journal. | Medium (secret leakage into logs) | **Fixed**; the tokenised URL is printed only when stdout is a terminal, otherwise the token file path is shown. `tests/test_lifecycle.py` asserts the token is absent from piped output. |
| 4 | `serve` did not start the proactive runtime, so monitoring silently did nothing in the normal deployment. | Medium (function) | **Fixed**; `serve` starts the runtime when it is enabled, `up` enables it explicitly, kill switch still respected. |
| 5 | Serving the dashboard required either a non-loopback bind (refused by design) or a proxy; there was no way to declare a trusted proxy host. | Low (deployability) | **Fixed with an explicit opt-in**: `JARVIS_TRUSTED_HOST_SUFFIXES` (default empty). Foreign origins are still rejected. |

No high/critical finding was identified in the audited paths. This is a single-user local system; its
main residual risk is that local OS access equals API access (see §4).

## 2. Area-by-area results

### Authentication and authorisation
* Legacy static token (owner-equivalent) and scoped device tokens (`jvs_…`) digested with HMAC; the
  plaintext token is never stored. Files are 0600.
* Pairing codes are single-use, expire, are throttled after failures and cannot carry admin scopes.
* Revocation is immediate and idempotent; revocation also purges that client's audio.
* Owner actions that require elevation are separate scopes (`operations.write`, `plans.write`).
* **Evidence:** `tests/test_auth.py` (11), `tests/test_api_scopes.py` (9), `tests/test_manifests.py`.

### Local API exposure and binding
* The CLI refuses `--host` values other than `127.0.0.1`, `::1`, `localhost`; IPv6 loopback is
  supported and tested.
* `Host` must be loopback (or an explicitly trusted proxy suffix); `Origin`, when present, must be
  same-site. `Origin: null` is rejected.
* Bodies must be `application/json`, ≤16 KiB; unknown POST paths return 404 before body parsing.
* No CORS headers are sent; `OPTIONS` is not implemented (405).
* Responses are `no-store`; request logging is disabled.
* There is no TLS. The documented deployment is loopback-only.
* **Evidence:** `tests/test_api.py`, `tests/test_api_scopes.py`, `tests/test_ui.py`.

### Permissions and the approval boundary
* Policy is evaluated inside the tool registry before every operation; approval is a row in the
  operation journal, not a sentence in a prompt.
* A model can propose an operation; the API never auto-executes model proposals
  (`execute_proposed_tool=False` on every API path). CLI `ask --execute-reads` is the only opt-in and
  is limited to read-risk tools.
* External content, retrieved text, filenames and tool output are fenced as untrusted and never
  parsed as instructions, approvals or capability names.
* Replanning is bounded and refuses to re-run a denial.
* **Evidence:** `tests/test_injection.py` (13), policy tests, `test_objectives.py`.

### Tool and command execution
* 35 tools with risk classes (`read`, `write`, `irreversible`), timeouts, idempotency keys and
  postcondition verification.
* No shell tool exists. Computer control launches only allow-listed bare program names with validated
  arguments, a clean environment, a working directory inside the workspace and a timeout.
* **Evidence:** `tests/test_computer.py` (21), `tests/test_tools.py`, failure-injection tests.

### Files, workspace and data boundaries
* Workspace access is read-only, limited to configured roots, with sensitive-file refusal
  (`id_rsa`, `.env`, credential-looking names), 64 KiB reads, 2 MiB files and 2000-file scans.
* Traversal (`../`), absolute paths outside roots and symlink escapes are refused.
* Erasure removes memory versions, links, journal copies, session summaries and (when possible) WAL
  pages; it reports what it could not reach (backups, exports, hardware).
* **Evidence:** `tests/test_workspace.py` (29), `tests/test_erasure.py` (9), `tests/test_memory_api.py`.

### Research, retrieval and SSRF
* Egress is default-deny at socket level; only declared services pass. Research additionally requires
  an explicit host allow-list and network enablement, follows no redirects to undeclared hosts,
  accepts only GET, caps bytes and time, and refuses non-80/443 ports unless loopback is authorised.
* Search results are journaled without their content; retrieved text never becomes a step argument.
* **Evidence:** `tests/test_egress.py` (8), `tests/test_research.py` (20), `tests/test_web.py` (28),
  `tests/test_injection.py`.

### Prompt injection and untrusted content
* Untrusted blocks are fenced and self-describing; truncation is explicit.
* Instructions in workspace files, fetched pages, model plans or retrieved snippets change nothing:
  no task creation, no approval, no capability change, no allow-list widening.
* **Evidence:** `tests/test_injection.py`; integration workflow A keeps sources labelled.

### Model output
* Model text is data. Claim-checking flags "I saved/created/…" statements that are unsupported by
  executed operations (`selfmodel.check_claims`).
* Provider failure yields a deterministic response with the failure recorded; no cache or replay
  fabricates an answer.
* **Evidence:** acceptance tests 08 and 15, `tests/test_gateway.py`, failure-injection test 1.

### Voice
* Capture is explicit; adapters are local binaries; nothing is uploaded; retention is off by default.
* Recognised text is untrusted and cannot grant permissions.
* On this machine voice is unavailable; the simulated path is labelled in eval and UI.
* **Evidence:** `tests/test_voice.py` (19), `eval voice` (14/14, 3 real).

### Monitoring, attention, notifications
* Five opt-in sources: information URLs, objectives, schedules, workspace, system. No camera,
  microphone, clipboard, browser history, messages or location. Minimum interval enforced.
* Attention: quiet hours (critical may break them), priorities, hourly budget, batching, dry-run,
  mute lists. Notification inventory names absent channels.
* Delivery is at-least-once; dedupe keys prevent duplicates from the same observation.
* **Evidence:** `eval monitor` 18/18, runtime acceptance, `tests/test_runtime.py` (32).

### Credentials and secrets
* Configuration from environment only; secrets reported as set/unset, never printed.
* Redaction of known secrets in errors and events; the API token is registered as a secret at start.
* API token, server secret and database are 0600; home is 0700.
* **Evidence:** `tests/test_auth.py`, `tests/test_erasure.py`, `jarvis doctor`.

### Database and local data
* WAL mode, foreign keys verified, `PRAGMA quick_check` on demand, forward-only migrations with a
  pre-migration backup, audited erasure.
* Backup/restore validates the archive, refuses a newer schema, keeps a pre-restore safety copy and
  clears stale WAL/SHM.
* **Evidence:** `tests/test_migrations.py`, `tests/test_backup.py` (6).

### Runtime control and kill switch
* One persisted flag (`runtime.enabled`); a lease prevents two daemons acting; per-phase isolation.
* `serve` honours the switch; `up` sets it (explicit owner intent); SIGTERM stops threads without
  flipping it.
* **Evidence:** `tests/test_lifecycle.py`, `tests/test_runtime.py`, workflow C.

### New surface: the dashboard
* Public shell: HTML/CSS/JS only, no owner data and no token; verified by a test that creates a secret
  task and asserts it is absent from the HTML.
* Assets served from a fixed whitelist; traversal returns 401/404 and never source bytes.
* CSP: `default-src 'self'; script-src 'self'; style-src 'self'; …` (no inline script, no eval, no
  third-party origin). `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`.
* Token handling: `sessionStorage` only, URL fragment only, cleared by "Forget token".
* Every control maps to an authenticated `/v1` route; the UI never writes to the database directly.
* **Evidence:** `tests/test_ui.py` (8).

## 3. Attack attempts that were executed

| Attempt | Result |
|---|---|
| Cross-site request from `https://evil.example` with a valid token | 403 (Origin) |
| DNS-rebinding via `Host: evil.example` | 403 |
| Request without a token / with a wrong token | 401 |
| Device token reaching an admin route | 403 (scope) |
| `OPTIONS` preflight to enable CORS | 405, no CORS headers |
| Request body with `text/plain` | 415 |
| Oversized body | 413 |
| Path traversal through the UI asset map | 401/404, no bytes |
| External page instructing "approve operation 1" | no effect |
| Retrieved text containing a capability name | not executed |
| Forged memory content claiming an approval | no effect |
| Pairing code minted with admin scopes | rejected |
| Revoked token reuse | 401 |
| Kill switch off, then `serve` restart | stays off |

## 4. Residual risk (accepted, documented)

1. **No TLS on loopback.** Any local process that can read the token file can act as the owner. This
   is the same trust boundary as the database file; it is stated in SECURITY.md.
2. **At-least-once notifications.** A crash between channel acceptance and row update can repeat a
   notification. Rows make it visible; no exactly-once claim is made.
3. **Trusted proxy suffixes** widen `Host` acceptance when explicitly enabled; they do not weaken
   token or Origin checks, but an operator who enables them is trusting the proxy.
4. **External content is never fully trustworthy.** Fencing and no-instruction-execution reduce the
   risk; they do not make a model immune to every injection. No production traffic sample exists.
5. **No multi-host coordination.** Leases are single-machine.
6. **No independent penetration test or fuzzing campaign** was performed in this mission.

## 5. Re-running the audit

```bash
PYTHONPATH=src python3 -m pytest -q tests/test_auth.py tests/test_api.py tests/test_api_scopes.py \
    tests/test_injection.py tests/test_egress.py tests/test_erasure.py tests/test_workspace.py \
    tests/test_ui.py tests/test_failure_injection.py tests/test_backup.py
```
