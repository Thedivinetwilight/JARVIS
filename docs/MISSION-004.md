# Mission 004 — Hybrid intelligence and model orchestration

**Date:** 2026-11-26 · **Version:** `0.4.0` · **Schema:** 7 (see Mission 005 for the memory tables) ·
**Branch:** `arena/0680961f-jarvis`
**Base commit:** `64739fe` (Mission 003 tip)

Mission 004 replaces the "one prompt in, one reply out" path with a single cognitive pipeline in
which the model is one replaceable component. Interpretation, reference resolution, context
assembly, objective construction, planning, execution, observation, verification and memory
update are explicit stages with visible outputs; the language model is consulted only where
rules cannot decide, and its output is schema-checked before anything uses it.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| Local test suite | **555 passed** (Mission 004 added 45 tests: gateway 15, context 7, references 10, intent 9, pipeline 10, cognition eval 3) |
| Evaluation | `jarvis eval cognition` → **13/13** scenarios (understanding, references, implied requirements, objective generation, plan validity, tool selection, context retrieval, replanning, verification, routing, recovery, safety) |
| Deterministic routing | Control requests ("what time is it", "approve 3", "remember …") never reach a model |
| Invented models | 0 — a model exists only if a backend is registered or discovered on a reachable Ollama endpoint |
| Structured output | Validated (JSON parse + validator/schema subset); invalid output retried/fallen back, never returned as success |
| New modules | `gateway.py`, `context.py`, `references.py`, `intent.py`, `pipeline.py`, `cognition_eval.py` |
| Schema | 6 (`pipeline_runs`, `model_calls`, objective constraints/criteria columns) |

---

## 2. What was built

### 2.1 Model gateway (`gateway.py`)
One place decides *which* model answers a request and records why:

* **Provider-agnostic** — Gemini-style HTTP, OpenAI-compatible HTTP and local Ollama (including
  keyless loopback discovery) share one interface; a provider is a configuration, not an assumption.
* **Task profiles** — complexity, reasoning depth, context size, latency tolerance, hardware
  constraints, privacy (`any` / `local_only`) and reliability weighting feed the selection score.
* **Determinism first** — `TaskProfile.deterministic` short-circuits to `routed="deterministic"`;
  no provider is called and the decision is recorded (`attempts: skipped/deterministic_task`).
* **Telemetry as evidence** — every attempt lands in `model_calls`; the reliability component of
  routing is computed from those rows. With telemetry disabled the gateway still works but says
  it cannot learn.
* **Validation and fallback** — `complete_json` parses and validates the reply; a failure is
  retried against the next candidate and, if all fail, reported as an error rather than passed on.
* **Honest absence** — with no provider configured `select()` returns `None` and callers must use
  deterministic paths; `jarvis state` and `/v1/models` report the model inventory as empty.

### 2.2 Intent subsystem (`intent.py`)
Interpretation uses conversation, active objectives, recent actions, workspace state, memory,
capabilities, preferences, risk and reversibility — not keyword matching into a canned reply:

* `IntentAnalysis` carries `kind`, `route`, `requires`, `missing`, `risk`, `reversible`, signals
  (with weights), preferences, unfinished objectives and the constructed goal.
* **Capabilities the system lacks are named** (`missing`), and the pipeline refuses honestly
  instead of pretending (`computer.ui` today; `web.search` before Mission 006 mapped it to the
  real `research.answer` capability).
* Model-assisted interpretation is optional and schema-checked; when no model exists the rules
  path is used and the pipeline says so.

### 2.3 Reference resolution (`references.py`)
"This", "that", "it", "the other one", "the usual", "continue", "finish it", "fix this",
"do the rest", "make it better", "sort this out", "optimize it" are resolved as *queries against
real state*: the conversation, unfinished objectives, the last failed action, workspace files,
memory-known projects and preferences. Outcomes are one grounded target, a clarification question
when candidates genuinely tie, or an explicit "I cannot tell what 'this' is".

### 2.4 Context assembly (`context.py`)
Sections carry source, trust level and priority. A fixed budget (6000 chars default, 1400 per
section, 14 sections) forces compression/dropping of the lowest-priority material, and omissions
are recorded so a reply built from truncated context can say what it did not see. External
content is fenced with the untrusted-data boundary.

### 2.5 Pipeline (`pipeline.py`)
```
USER INPUT → interpret → resolve → assemble context → construct objective
           → plan/execute/observe/evaluate/verify (ObjectiveService) → replan when evidence
           → memory update → respond → record
```
* Stages are data (`PipelineResult.stages`) and each run is persisted in `pipeline_runs`.
* Simple control intents go to the kernel (deterministic, no model).
* Missing capabilities end `needs_input` on every route, with nothing executed.
* One bounded refinement pass when an objective ends blocked on something the pipeline can fix;
  repeated identical failures are not retried blindly.
* Verification is explicit (`verification.state` ∈ verified / unverified / failed) and
  false completion is never reported as success.

### 2.6 Evaluation (`cognition_eval.py`, `jarvis eval cognition`)
13 scenarios measured against real state: control routing, understanding, reference resolution,
implied requirements, objective generation, plan validity, tool selection, context retrieval,
replanning, verification, model routing/validation, recovery and safety. Report: `cognition_v1`.

---

## 3. Verified

* `pytest -o addopts="" -q` → 555 passed.
* `jarvis eval cognition` → 13/13.
* Deterministic requests make zero model calls (asserted in the gateway tests).
* Invalid structured output is never returned as success (gateway tests).
* A request needing an absent capability is refused with the capability named and zero operations
  recorded (pipeline and intent tests).
* Pipeline runs and model calls are persisted and inspectable (`/v1/pipeline/runs`, `/v1/models`).

## 4. Not implemented / limits

* No hidden chain-of-thought is stored or produced; plans are structured data (`PlanRecord`,
  `StepSpec`) without private reasoning transcripts.
* Ollama discovery is a real HTTP probe; no hosted model is bundled or assumed.
* Routing quality is measured on deterministic scenarios and gateway unit behaviour; a large
  hosted-model bake-off was not run in this sandbox.
* Model-assisted interpretation degrades to rules when no provider is configured.

## 5. Security

* A model proposal is never an authorisation: every capability call still passes the policy and
  journal in `tools.py`.
* Model output used for planning is schema-checked; free-form text cannot add capabilities.
* Credentials are read from configuration/environment, never from model output, and are redacted
  in events and operation records.
