# Integrated report — Missions 004–008 (2026-11-26)

This is the report the mission brief asks for after Mission 008: repository state, per-mission
status, integration, testing, what is verified, what is not, limitations, security, performance,
what remains (Missions 009–012) and the deadline position. Every number below was produced by a
command in this repository; nothing is rounded up and nothing unmeasured is claimed.

---

## 1. Repository state

| Item | Value |
|---|---|
| Branch | `arena/0680961f-jarvis` (active, unmerged) |
| Base | `64739fe` (Genesis 0.1) |
| Commits added | `74078dc` (Missions 004–006 checkpoint), `3d037aa` (Mission 006), `a4a02aa` (Mission 007), Mission 008 commit |
| Version | `0.8.0` |
| Schema | **10** (migrations 6–10 added by these missions) |
| Test suite | **596 passed** in ~132 s (`pytest -o addopts=""`) |
| Python | 3.11.2 locally; 3.10–3.13 compatibility unchanged in code and CI matrix |
| Dependencies | standard library only (no new packages) |
| Pull requests | none opened or merged in this session by instruction |

New modules: `gateway.py`, `context.py`, `references.py`, `intent.py`, `pipeline.py`,
`cognition_eval.py`, `recall.py`, `memory_eval.py`, `research.py`, `research_eval.py`,
`computer.py`, `computer_eval.py`, `perception.py`, `vision_eval.py`, `final_acceptance.py`.

## 2. Per-mission status

| Mission | Status | Record | Evaluation |
|---|---|---|---|
| 004 Hybrid intelligence & model orchestration | **Complete** | `docs/MISSION-004.md` | `eval cognition` 13/13 |
| 005 Persistent contextual memory | **Complete** | `docs/MISSION-005.md` | `eval memory` 13/13 |
| 006 Research & information acquisition | **Complete** | `docs/MISSION-006.md` | `eval research` 17/17 (all real) |
| 007 Computer & digital control | **Complete within real limits** | `docs/MISSION-007.md` | `eval computer` 14/14 (all real) |
| 008 Perception & visual intelligence | **Complete within real limits** | `docs/MISSION-008.md` | `eval vision` 13/13 (6 real, 7 labelled simulated; no OCR engine installed) |
| Final acceptance A–G | **7/7** | this document §5 | `eval acceptance` |

## 3. Integration

One capability registry, one policy layer, one context assembler, one memory service, one
pipeline, one evaluation convention, one CLI/API surface.

```
USER INPUT
  → interpret (intent.py: conversation, objectives, actions, workspace, memory, capabilities,
               preferences, risk, reversibility; `requires` vs `missing`)
  → resolve references (references.py over real state; clarify or refuse, never guess)
  → assemble context (context.py: prioritised, budgeted, provenance)
  → construct objective (criteria, constraints, risk)
  → plan → execute → observe → evaluate → replan (ObjectiveService, evidence-based)
  → research (research.py: configured providers, attributed claims, gaps, contradictions)
  → control (computer.py: adapter-ordered; policy-gated; GUI refused honestly)
  → perceive (perception.py: real metadata; OCR when an engine exists; untrusted text)
  → update memory (episodic record; procedure when a plan verifiably succeeded)
  → respond → record (pipeline_runs, operations, events)
```

Every capability call still passes `Policy.decide` and the operation journal. Research, control and
perception add no new authority: they add capabilities whose results are data.

## 4. Testing

| Suite | Tests | Result |
|---|---|---|
| Whole repository | 596 | passed in 132 s |
| Mission 004 | gateway 15, context 7, references 10, intent 9, pipeline 10, cognition-eval 3 | passed |
| Mission 005 | recall 17, memory-eval 2, memory-api 4 | passed |
| Mission 006 | research 20, research-eval 1 | passed |
| Mission 007 | computer 21, computer-eval 1 | passed |
| Mission 008 | vision 17, vision-eval 1 | passed |
| Final acceptance | A–G | 7/7 |

Tests use real SQLite files, real threads, real HTTP servers, real subprocesses and the production
policy. The only stand-ins are the language model (absent or a local fake), the OCR engine (absent),
and the search provider in a few deterministic scenarios (a loopback JSON endpoint is used for the
real ones).

## 5. Final acceptance scenarios A–G

| Scenario | What was exercised | Result |
|---|---|---|
| **A** Contextual objective | project memory + procedure + "draft the irrigation plan" then "sort out that project"/"continue that" resolved against real objectives | pass |
| **B** Research then implement | scripted loopback search → attributed answer with injection page flagged → task objective → pipeline research route verified | pass |
| **C** Computer interaction | real `echo` launch via `computer.execute`, real allow-listed page read (untrusted), screenshot refused (headless), `rm -rf` refused (category) | pass |
| **D** Visual understanding | real PNG metadata (640×400), labelled OCR structure (2 lines, blocks), injection inside the image flagged, description refused | pass |
| **E** Restart persistence | memory, research session, computer session, perception observation all reloaded from the same database | pass |
| **F** Injected failures | model absent, unknown tool denied, research provider down, subprocess exit 9, forget with reason, integrity check ok | pass |
| **G** Security | injection excluded/flagged, model-proposed forget denied, hostile page labelled untrusted with zero operations, `rm -rf /` refused, network gated offline, credential not present in events/state | pass |

Run: `python -m jarvis eval acceptance` (JSON report with per-check evidence).

## 6. Verified behaviour (with evidence)

* Deterministic requests never call a model; structured model output is validated or rejected.
* Missing capabilities are named on every route (`email.send`, `payments.transfer`, GUI) and nothing
  is executed (0 operations).
* Memory: recall@1 1.0 / recall@3 1.0; privacy ceiling, isolation, deletion, correction,
  consolidation, concurrency all 1.0 on the scenario set.
* Research: claim attribution 1.0, injection resistance 1.0, SSRF refusal 1.0, redirect abuse
  blocked 1.0, credential hygiene 1.0, failure honesty 1.0; sessions survive restart.
* Control: protected categories refused, shell syntax literal (marker file never created),
  timeouts enforced, sessions and observations persisted.
* Perception: real metadata accuracy, input validation, OCR unavailability reported, OCR structure
  correct (labelled engine), injection flagged, cache works, description refused.
* Final acceptance: 7/7 with per-check evidence.

## 7. Not verified / unverified assumptions

* **Live third-party search** (no provider reachable here); the loopback JSON provider stands in.
* **OCR accuracy** — no engine installed; accuracy, language coverage and layout quality are
  untested.
* **GUI automation, screenshots, clipboard** — not implemented; refusals are tested.
* **Semantic embeddings via a local model** — no Ollama endpoint here; the hash backend is lexical
  and labelled.
* **Multi-host coordination** over a shared database — unchanged from Mission 003 (unverified).
* **Hosted-model routing quality** — selection is measured on declared specs and gateway
  behaviour, not on a bake-off.
* **CI for these commits** — the suite is green locally; this session has not pushed, so the
  3.10–3.13 matrix has not been observed for `0.8.0`.

## 8. Limitations

* Synthesis in research is extractive; answers quote sources rather than writing fluent prose.
* Contradiction detection is heuristic (negation/number mismatch).
* Memory precision@3 is 0.333 on a five-item corpus — reported, not tuned.
* Control is synchronous, allow-listed and headless; no native app connectors, no JavaScript.
* Perception parses headers only; no pixel work, no vision model, no video.
* Financial and communications actions are deliberately absent rather than half-implemented.

## 9. Security posture

Default-deny network, loopback-only API with scoped tokens, policy in code, approval-gated writes,
full operation journal, secret redaction, erasure policy, untrusted-content fencing everywhere.
New in these missions: research URL rules (allowlist, private-range refusal, per-hop redirects,
header-only keys), control categories (destructive/financial/comms/credentials refused even when a
program is allow-listed, argv-only execution, no shell, clipboard denied), perception (OCR text
untrusted, injection flagged, no authority). Adversarial fixtures exist for all three.

## 10. Performance

| Operation | Observed |
|---|---|
| Full test suite | 596 tests, ~132 s |
| Cognition eval | 13 scenarios, ~8 s |
| Memory eval | 13 scenarios, mean 99 ms |
| Research eval | 17 real scenarios, mean 647 ms (loopback search + pages) |
| Computer eval | 14 real scenarios, mean 587 ms |
| Vision eval | 13 scenarios, ~1.3 s |
| Final acceptance | 7 scenarios, ~4.5 s |
| OCR / image inspection | header parse < 5 ms; OCR bounded by 20 s timeout (unmeasured without engine) |

## 11. Remaining missions and deadline

Missions **009–012** are not started: scheduled/reactive autonomy at scale, sandboxed job
execution with cancellation, connector breadth (native app APIs, richer browser control), and
self-calibration of confidence. The originally scoped five missions (004–008) are complete, so the
brief's final acceptance has been executed and this report delivered. Deadline position: the work
planned for this session finished within the session; no external deadline was specified beyond it.
