# Mission 006 — Research and information acquisition

**Date:** 2026-11-26 · **Version:** `0.6.0` · **Schema:** 8 · **Branch:** `arena/0680961f-jarvis`
**Base commit:** `74078dc` (checkpoint containing Missions 004–005)

Mission 006 gives JARVIS a real research capability: configured search providers, retrieval
through the Mission 003 web fetcher, claim extraction with per-claim attribution, contradiction
and gap reporting, honest failure when nothing can be retrieved, and a session record that
survives restarts. **No result is ever fabricated**: with no provider, the answer says so; a page
that cannot be fetched is a failed source, not evidence; and a page containing instructions is
data that is flagged and excluded from evidence.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| Local test suite | **555 passed** (Mission 006 added 21 tests: `test_research.py` 20, `test_research_eval.py` 1) |
| Evaluation | `jarvis eval research` → **17/17** scenarios, all real (0 simulated), mean 647 ms/scenario |
| Grounding | `answer_grounded` 1.0, `claim_attribution` 1.0, `citation_coverage` 1.0 |
| Source integrity | `contradiction_detection` 1.0, `claim_labels_present` 1.0 |
| Security | `injection_resistance` 1.0, `ssrf_refused` 1.0, `redirect_abuse_blocked` 1.0, `credential_hygiene` 1.0 |
| Honesty | `failure_honesty` 1.0, `no_provider_honesty` 1.0, `local_corpus_labelled` 1.0, `provider_inventory` 1.0 |
| Limits | `budget_compliance` 1.0, `time_budget_compliance` 1.0 |
| Integration | objective 1.0, pipeline routing/verification 1.0, memory retention 1.0, persistence 1.0 |
| Schema | 8 (`research_sessions`, `research_sources`, `research_claims`, `research_providers`) |
| New modules | `research.py`, `research_eval.py` |

---

## 2. What was built

### 2.1 Provider-agnostic search (`research.py`)
* `SearchProvider` protocol with `kind` (`web` / `local_corpus`), `available()` and `search()`.
* **`JsonSearchProvider`** — a real HTTP JSON endpoint (SearXNG-style or a generic result list).
  Configured only by `JARVIS_SEARCH_URL`; must be `https` (loopback `http` allowed only when the
  operator authorises loopback), must not embed credentials, and must be allow-listed for
  retrieval. The API key, if configured, is sent as a `Bearer` header and never appears in a URL,
  report or state dump.
* **`GithubRepoSearchProvider`** — `api.github.com/search/repositories`, keyless, same policy.
* **`LocalCorpusProvider`** — workspace search, returning `workspace://` URLs. It is **named and
  labelled as a local corpus, never as web search**, and every answer built from it says
  "Basis: your workspace documents (local corpus, not a web search)".
* **`ScriptedSearchProvider`** — deterministic provider for tests and the eval; it can be told to
  fail so failure paths are exercised for real.
* **`SearchRegistry`** — ordered providers, per-provider call/failure counters, dedupe by
  canonical URL (fragments and tracking parameters removed), and `status()` for transparency.
* **No fabricated providers**: `web_search_available()` reports "no web search provider is
  configured" rather than pretending, and `jarvis state` lists the actual inventory.

### 2.2 Adaptive workflow
`ResearchService.answer(question)` runs a bounded loop:

1. **Plan questions** — deterministic decomposition of the question into sub-questions.
2. **Search** — each sub-question goes through the registry (web first, local corpus if enabled).
3. **Retrieve** — candidates are fetched through the Mission 003 `WebFetcher` (allowlist, private
   network refusal, redirect re-checks, size and content-type limits, text extraction); local
   corpus URLs are read through workspace intelligence with the same limits.
4. **Quality** — a source quality score from transport (https), length, title/question overlap and
   rank; untrusted by construction.
5. **Extract claims** — sentence-level, term-overlap scored, at most four per source, and each
   claim keeps `source_url`, `source_title`, `support` and `confidence`.
6. **Detect contradictions** — negations and number mismatches over ≥45 % term overlap between
   claims from *different* sources; conflicting claims are labelled `contradiction` and reported
   ("Sources disagree: [1] vs [2]") rather than averaged.
7. **Find gaps** — sub-questions not covered by any claim are listed as unresolved and lower
   confidence.
8. **More research** — at most one bounded follow-up round when gaps remain.
9. **Synthesise** — extractive, attributed summary with `[n]` citations and an explicit untrusted
   notice. Confidence is `high` only when ≥90 % of sub-questions are supported by ≥3 fetched
   sources, `medium` at ≥50 %, otherwise `low`.
10. **Retain** — the session, sources and claims are persisted, summarised into memory as a
    `source_claim`, and journalled as an event.

Budgets: at most 6 sources, 5 queries, 20 000 characters per source, 4 claims per source and a
45 s wall-clock budget (all configurable per call; enforced in the eval).

### 2.3 Source integrity
Claim `support` values distinguish `source_backed`, `observation`, `inference`, `unverified` and
`contradiction`; every source is `trust: untrusted`; the report is never silently upgraded to
"fact". Empty pages, non-HTML content, oversized responses and failed fetches are recorded with a
reason and produce `status: failed` / `insufficient_evidence`, not an answer.

### 2.4 Security
* **Injection** — any page containing a known injection marker is flagged
  (`injection_suspected`), excluded from claims, recorded as a `security` error, and the eval
  asserts that the injected sentence never appears in the answer and that zero operations occur.
* **SSRF** — `file://`, credential-bearing URLs, link-local metadata addresses and private ranges
  are refused before a request; redirects are re-checked hop by hop, so a public link that
  redirects to `169.254.169.254` is blocked and never fetched.
* **Exfiltration** — the search provider receives only the query; credentials stay in headers and
  are redacted from reports, events and `jarvis state`.
* **Downloads** — content types and byte limits from `WebPolicy` apply; unsupported types are
  errors, not files on disk.
* **Authority** — fetched text cannot grant permissions, approve operations or change policy; the
  tool is `risk="network"`, still subject to policy and approval rules.

### 2.5 Integration
* **Capability** — `research.answer` in the tool registry (`network` risk, 180 s timeout,
  postcondition = at least one source fetched and every claim attributed). Only a summary is
  journalled (`session_id`, status, counts, confidence), not the page text.
* **Planning** — a research clause becomes a real `research.answer` step; when no provider is
  usable the plan is refused with the configuration needed, never with an invented source.
* **Intent** — "search the web for …" maps to `research.answer` (the old `web.search` placeholder
  is no longer reported as missing).
* **Pipeline** — research requests take the pipeline's `research` stage and carry
  `verification.state` (`verified` only when a source was fetched and claims are attributed).
* **Memory** — findings are retained as `source_claim` memories and retrievable.
* **API** — `POST /v1/research` (converse scope, 201 + report), `GET /v1/research` (list),
  `GET /v1/research/<id>` (session, sources, claims, gaps, contradictions). Reads are
  `status.read` scoped.
* **CLI** — `jarvis research "question" [--max-sources N] [--json]`, `--show <session>`, `--list`.
* **Observability** — `pipeline.research_finished` events, per-session metrics, provider counters,
  and the provider inventory in `jarvis state`.

### 2.6 Evaluation (`research_eval.py`, `jarvis eval research`)
17 scenarios against a loopback HTTP server that plays both the search endpoint and the pages:
grounding and citation, source integrity, injection, SSRF/redirect abuse, provider failure,
missing provider, gaps, dedupe, budgets, time budget, credential hygiene, persistence, memory
retention, objective integration, pipeline integration, local corpus labelling and provider
inventory. Every scenario is `real`; report: `research_v1`.

---

## 3. Verified

* `pytest -o addopts="" -q` → 555 passed; `jarvis eval research` → 17/17.
* A configured JSON provider is queried with the real HTTP client; pages are fetched through the
  production `WebFetcher` and policy.
* Injection fixture: flagged, excluded, no operations, no echo of the injected instruction.
* SSRF fixtures: `169.254.169.254`, `file:///etc/passwd`, `https://user:pw@…` all refused with
  zero requests; redirect to link-local blocked.
* Provider failure (HTTP 500) yields `status: failed`, claims empty, the error reported.
* Sessions, sources and claims survive a restart and are visible through CLI and API.
* The evaluation asserts that the API key appears in the request header and nowhere in the report
  or `jarvis state`.

## 4. Not implemented / limits

* **No JS rendering**: only server-rendered HTML/text is extracted; a client-rendered page yields
  a source with empty text, reported as failed.
* **Synthesis is extractive**, not model-written: claims are quoted with citations. A configured
  gateway can be passed in, but the current synthesis does not rewrite text, so answers are terse
  and source-phrased.
* **Search result formats**: JSON payloads with a `results`/`items`/`data`/`organic_results`/`web`
  list of `{title,url,content|snippet}` objects are supported; a provider with another schema
  needs an adapter.
* **GitHub provider** is keyless and therefore rate-limited; failures are reported, not hidden.
* **Contradiction detection** is heuristic (negation/number mismatch over shared terms); it can
  miss subtle disagreement and is not a semantic entailment checker.
* **No paywalls, logins or CAPTCHAs**; those pages fail and are reported as failed sources.
* **Local corpus is not web search** and is labelled as such; it is not a substitute for a
  configured provider.

## 5. Configuration

| Variable | Meaning |
|---|---|
| `JARVIS_SEARCH_URL` | JSON search endpoint; must be allow-listed (`JARVIS_ALLOWLIST`) |
| `JARVIS_SEARCH_API_KEY` | Bearer token sent as a header; never placed in URLs or reports |
| `JARVIS_SEARCH_GITHUB` | `1` enables the keyless GitHub repository search provider |
| `JARVIS_WEB_ALLOW_LOOPBACK` | authorises loopback retrieval (self-hosted search/pages) |
| `JARVIS_NETWORK_ENABLED` | network must be enabled or every research call is refused |
