"""Provider-agnostic research and information acquisition (Mission 006).

What this module refuses to do:

* invent a search result. A provider either answered or it is reported as
  unavailable/failed; there is no synthetic fallback that pretends to be a web
  result.
* call local document search a "search engine". The workspace corpus is a
  :class:`LocalCorpusProvider` that labels its results ``workspace://``; only a
  real remote provider (JSON search endpoint) is described as web search.
* trust fetched content. Everything retrieved is untrusted data, fenced, scanned
  for injection markers, and never treated as an instruction.
* execute anything it finds. Research only reads (GET), only through the
  allow-list/SSRF-checking fetcher, and only within byte/time bounds.

The workflow is adaptive: question -> sub-questions -> queries -> results ->
fetches -> claim extraction -> source quality -> contradictions -> gaps ->
follow-up queries -> grounded synthesis with citations -> persisted session.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, Sequence

from . import egress
from .charter import contains_injection_marker, untrusted_block
from .contracts import MemoryKind
from .util import bounded, new_id, to_iso
from .web import WebDenied, WebError, WebFetcher, WebPolicy

MAX_RESULTS_PER_QUERY = 10
MAX_SOURCES = 6
MAX_QUERIES = 5
MAX_SOURCE_CHARS = 20_000
MAX_CLAIMS_PER_SOURCE = 4
SEARCH_TIMEOUT = 8.0
SEARCH_MAX_BYTES = 512 * 1024
USER_AGENT = "JARVIS/0.3 (local research; allow-listed)"
STATUSES = ("source_backed", "observation", "inference", "unverified", "contradiction")


class SearchError(RuntimeError):
    """A provider could not answer. Never silently converted into results."""


# --------------------------------------------------------------------- results
@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    provider: str
    rank: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return urllib.parse.urlparse(self.url).hostname or ""

    def as_dict(self) -> dict[str, Any]:
        return {"title": bounded(self.title, 200), "url": self.url[:2048],
                "snippet": bounded(self.snippet, 400), "provider": self.provider,
                "rank": self.rank, "domain": self.domain}


def canonical_url(url: str) -> str:
    """Normalise a URL for de-duplication: no fragment, no userinfo, no trackers."""
    parts = urllib.parse.urlsplit((url or "").strip())
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "gclid", "fbclid", "mc_cid", "ref"))]
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    netloc = host + (f":{parts.port}" if parts.port else "")
    path = re.sub(r"/+", "/", parts.path) or "/"
    return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, path,
                                    urllib.parse.urlencode(query), ""))


def _safe_url(url: str, *, allow_loopback: bool = False) -> bool:
    """Refuse credentials in URLs and private/link-local hosts.

    Loopback is refused unless the *operator* explicitly authorised loopback retrieval
    (``JARVIS_WEB_ALLOW_LOOPBACK``), which is how a self-hosted search engine is reached.
    The web policy still applies independently before any request is made.
    """
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    host = parts.hostname.lower()
    if host in {"0.0.0.0", "metadata.google.internal"}:
        return False
    if host in {"localhost", "127.0.0.1", "::1"}:
        return allow_loopback
    if re.fullmatch(r"(10|127|169\.254|192\.168|172\.(1[6-9]|2\d|3[01]))\..*", host):
        return False
    return True


# ------------------------------------------------------------------- providers
class SearchProvider(Protocol):
    name: str
    kind: str          # "web" | "local_corpus"

    def available(self) -> tuple[bool, str]: ...

    def search(self, query: str, limit: int = 8) -> list[SearchResult]: ...


class ScriptedSearchProvider:
    """Deterministic provider for tests and offline evaluation."""

    kind = "web"

    def __init__(self, results: dict[str, list[SearchResult]] | list[SearchResult],
                 name: str = "scripted", *, fail: Exception | None = None):
        self.name = name
        self.results = results
        self.fail = fail
        self.calls: list[str] = []

    def available(self) -> tuple[bool, str]:
        return (self.fail is None, "scripted provider" if self.fail is None else str(self.fail))

    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        self.calls.append(query)
        if self.fail is not None:
            raise SearchError(f"{self.name}: {self.fail}")
        if isinstance(self.results, dict):
            matches: list[SearchResult] = []
            lowered = query.lower()
            for key, value in self.results.items():
                if key.lower() in lowered or any(word in lowered for word in key.lower().split()):
                    matches.extend(value)
            return matches[:limit]
        return list(self.results)[:limit]


class JsonSearchProvider:
    """A real HTTP JSON search endpoint (SearXNG-style or generic result lists).

    Configured explicitly (``JARVIS_SEARCH_URL``); the host must be allow-listed
    for retrieval, network must be enabled, and only https (or loopback http) is
    accepted. Credentials are never placed in the URL; an API key, if provided,
    is sent as a header from configuration and is redacted from reports.
    """

    kind = "web"

    def __init__(self, base_url: str, *, policy: WebPolicy, name: str = "json-search",
                 api_key: str = "", timeout: float = SEARCH_TIMEOUT,
                 query_param: str = "q", extra_params: dict[str, str] | None = None):
        self.name = name
        self.base_url = base_url.strip()
        self.policy = policy
        self.api_key = api_key
        self.timeout = timeout
        self.query_param = query_param
        self.extra_params = dict(extra_params or {})
        self.calls = 0
        self.failures = 0
        self.last_error: str | None = None
        parts = urllib.parse.urlparse(self.base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise SearchError("Search endpoint must be an http(s) URL")
        if parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "::1", "localhost"}:
            raise SearchError("Plain http is only allowed for a loopback search endpoint")
        if parts.username or parts.password:
            raise SearchError("Search endpoint must not embed credentials")
        if not policy.host_allowed(parts.hostname):
            raise SearchError(f"Search host {parts.hostname!r} is not allow-listed")

    def available(self) -> tuple[bool, str]:
        if not self.policy.network_enabled:
            return False, "network access is disabled by configuration"
        return True, "configured"

    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        ok, reason = self.available()
        if not ok:
            raise SearchError(reason)
        parts = urllib.parse.urlparse(self.base_url)
        params = {self.query_param: query, "format": "json", **self.extra_params}
        url = self.base_url + ("&" if "?" in self.base_url else "?") + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        self.calls += 1
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with egress.GUARD.declare("web_search", parts.hostname or "", parts.port or
                                      (443 if parts.scheme == "https" else 80)):
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read(SEARCH_MAX_BYTES + 1)
        except WebDenied as exc:                       # pragma: no cover - guard only in serve
            self.failures += 1
            self.last_error = f"egress denied: {exc}"
            raise SearchError(self.last_error) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.failures += 1
            self.last_error = f"{type(exc).__name__}: {bounded(str(exc), 120)}"
            raise SearchError(f"search provider unreachable: {self.last_error}") from None
        if len(raw) > SEARCH_MAX_BYTES:
            self.failures += 1
            self.last_error = "response too large"
            raise SearchError("search provider response exceeded the size limit")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.failures += 1
            self.last_error = "non-JSON response"
            raise SearchError("search provider returned a non-JSON response") from None
        items = self._items(payload)
        results: list[SearchResult] = []
        for index, item in enumerate(items[:limit]):
            if not isinstance(item, dict):
                continue
            url = item.get("url") or item.get("link") or item.get("html_url") or ""
            if not isinstance(url, str) or not _safe_url(url, allow_loopback=self.policy.allow_loopback):
                continue
            title_value = item.get("title") or item.get("name") or url
            snippet = item.get("content") or item.get("snippet") or item.get("description") or ""
            results.append(SearchResult(str(title_value)[:300], url,
                                        str(snippet)[:600], self.name, index,
                                        {"source": "web"}))
        if not results:
            self.last_error = "no usable results"
        return results

    @staticmethod
    def _items(payload: Any) -> list[Any]:
        if isinstance(payload, list):
            return payload
        if not isinstance(payload, dict):
            return []
        for key in ("results", "items", "data", "organic_results", "web"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict) and isinstance(value.get("results"), list):
                return value["results"]
        return []


class GithubRepoSearchProvider(JsonSearchProvider):
    """A real, keyless GitHub repository search (api.github.com, rate-limited)."""

    def __init__(self, *, policy: WebPolicy, timeout: float = SEARCH_TIMEOUT):
        super().__init__("https://api.github.com/search/repositories", policy=policy,
                         name="github", timeout=timeout, query_param="q",
                         extra_params={"sort": "stars", "per_page": "8"})
        self.base_url = "https://api.github.com/search/repositories"   # no trailing params


class LocalCorpusProvider:
    """Search *local documents*. Deliberately not called web search."""

    kind = "local_corpus"
    name = "workspace"

    def __init__(self, workspace: Any):
        self.workspace = workspace

    def available(self) -> tuple[bool, str]:
        if self.workspace is None:
            return False, "no workspace configured"
        return True, "local corpus (not a web search engine)"

    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        if self.workspace is None:
            raise SearchError("no workspace configured")
        try:
            found = self.workspace.search(query, limit=limit)
        except Exception as exc:  # noqa: BLE001 - reported as a provider failure
            raise SearchError(f"workspace search failed: {type(exc).__name__}") from None
        results = []
        for index, match in enumerate(found.get("matches") or []):
            path = str(match.get("path") or "")
            results.append(SearchResult(path, f"workspace://{path}",
                                        str(match.get("snippet") or ""), self.name, index,
                                        {"source": "local_corpus"}))
        return results


class SearchRegistry:
    """Tries providers in order, records failures, de-duplicates results."""

    def __init__(self, providers: Sequence[SearchProvider] = ()):
        self.providers = list(providers)
        self.errors: list[dict[str, Any]] = []

    def add(self, provider: SearchProvider) -> None:
        self.providers.append(provider)

    def status(self) -> list[dict[str, Any]]:
        out = []
        for provider in self.providers:
            ok, reason = provider.available()
            out.append({"name": provider.name, "kind": getattr(provider, "kind", "unknown"),
                        "available": ok, "reason": reason,
                        "calls": getattr(provider, "calls", 0),
                        "failures": getattr(provider, "failures", 0)})
        return out

    def web_providers(self) -> list[SearchProvider]:
        return [p for p in self.providers if getattr(p, "kind", "") == "web"]

    def search(self, query: str, limit: int = 8, *, include_local: bool = True) -> list[SearchResult]:
        merged: dict[str, SearchResult] = {}
        for provider in self.providers:
            if not include_local and getattr(provider, "kind", "") == "local_corpus":
                continue
            ok, reason = provider.available()
            if not ok:
                self.errors.append({"provider": provider.name, "error": reason})
                continue
            try:
                results = provider.search(query, limit)
            except SearchError as exc:
                self.errors.append({"provider": provider.name, "error": bounded(str(exc), 200)})
                continue
            for result in results:
                key = canonical_url(result.url)
                if key not in merged:
                    merged[key] = SearchResult(result.title, result.url, result.snippet,
                                               result.provider, result.rank,
                                               {**result.metadata, "canonical": key})
        return list(merged.values())[: max(1, limit)]


# ----------------------------------------------------------------- the service
@dataclass
class ResearchReport:
    session_id: str
    question: str
    status: str
    subquestions: list[str]
    queries: list[str]
    sources: list[dict[str, Any]]
    claims: list[dict[str, Any]]
    contradictions: list[dict[str, Any]]
    gaps: list[str]
    answer: str
    confidence: str
    trust: str = "untrusted"
    notice: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"session_id": self.session_id, "question": self.question, "status": self.status,
                "subquestions": self.subquestions, "queries": self.queries,
                "sources": self.sources, "claims": self.claims,
                "contradictions": self.contradictions, "gaps": self.gaps,
                "answer": self.answer, "confidence": self.confidence, "trust": self.trust,
                "notice": self.notice, "metrics": self.metrics, "errors": self.errors}


_SPLIT = re.compile(r"\s*(?:;|,?\s+and\s+|\s+plus\s+)\s*", re.I)
_ASPECTS = ("overview", "how it works", "limitations", "risks", "cost", "alternatives")


def plan_questions(question: str) -> list[str]:
    """Deterministic decomposition; never calls a model."""
    base = question.strip().rstrip("?")
    parts = [p.strip() for p in _SPLIT.split(base) if len(p.strip()) > 3]
    questions = [base]
    for part in parts:
        if part.lower() not in {q.lower() for q in questions}:
            questions.append(part)
    if len(questions) == 1 and re.match(r"^(what|which|who|how|why|when)\b", base, re.I):
        questions.append(f"{base} {_ASPECTS[1]}")
    return questions[:MAX_QUERIES]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}", text) if 25 <= len(s.strip()) <= 400]


_STOPWORDS = {
    "what", "which", "whose", "when", "where", "with", "without", "from", "this", "that",
    "these", "those", "there", "their", "they", "them", "then", "than", "have", "has", "had",
    "does", "doesn", "into", "onto", "about", "above", "after", "again", "also", "been",
    "being", "both", "each", "more", "most", "much", "must", "only", "other", "over", "same",
    "should", "some", "such", "very", "were", "will", "would", "your", "yours", "work", "works",
    "working", "make", "makes", "made", "used", "using", "need", "needs", "want", "wants",
    "give", "gives", "tell", "tells", "find", "finds", "look", "looks", "know", "please",
    "could", "might", "still", "just", "like", "well", "many", "take", "takes", "took",
}


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOPWORDS}


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(1, len(a))


_NEGATIONS = re.compile(r"\b(not|no|never|without|cannot|can't|doesn't|isn't|fails?|unsupported)\b", re.I)
_NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\b")


def claims_contradict(a: str, b: str) -> bool:
    ta, tb = _terms(a), _terms(b)
    if _overlap(ta, tb) < 0.45:
        return False
    if bool(_NEGATIONS.search(a)) != bool(_NEGATIONS.search(b)):
        return True
    na, nb = set(_NUMBER.findall(a)), set(_NUMBER.findall(b))
    return bool(na and nb and na != nb)


class ResearchService:
    def __init__(self, store: Any, searchers: SearchRegistry, fetcher: Any, *,
                 gateway: Any = None, recall: Any = None, clock: Any = None, workspace: Any = None,
                 max_sources: int = MAX_SOURCES, max_queries: int = MAX_QUERIES,
                 time_budget: float = 45.0):
        self.store = store
        self.searchers = searchers
        self.fetcher = fetcher
        self.gateway = gateway
        self.recall = recall
        self.clock = clock or store.now
        self.workspace = workspace
        self.max_sources = max(1, min(int(max_sources), 12))
        self.max_queries = max(1, min(int(max_queries), 8))
        self.time_budget = max(1.0, float(time_budget))

    # ------------------------------------------------------------------ entry
    def answer(self, question: str, *, scope: str = "", objective_id: str | None = None,
               include_local: bool = True, max_sources: int | None = None,
               max_queries: int | None = None) -> ResearchReport:
        question = (question or "").strip()
        if not question:
            raise ValueError("A research question is required")
        if max_sources is not None:
            self.max_sources = max(1, min(int(max_sources), 12))
        if max_queries is not None:
            self.max_queries = max(1, min(int(max_queries), 8))
        started = time.monotonic()
        session_id = new_id("res")
        subquestions = plan_questions(question)
        queries: list[str] = []
        sources: dict[str, dict[str, Any]] = {}
        claims: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        contradictions: list[dict[str, Any]] = []
        touched = 0
        self._begin(session_id, question, scope, subquestions, objective_id)

        def elapsed() -> float:
            return time.monotonic() - started

        pending = list(subquestions[: self.max_queries])
        while pending and elapsed() < self.time_budget:
            subquestion = pending.pop(0)
            query = f"{question} {subquestion}".strip() if subquestion.lower() not in question.lower() \
                else subquestion
            query = query[:300]
            queries.append(query)
            try:
                found = self.searchers.search(query, limit=MAX_RESULTS_PER_QUERY,
                                              include_local=include_local)
            except SearchError as exc:
                errors.append({"stage": "search", "query": query, "error": bounded(str(exc), 200)})
                continue
            if not found:
                errors.append({"stage": "search", "query": query, "error": "no results"})
                continue
            for result in found:
                if len(sources) >= self.max_sources * 2:
                    break
                key = canonical_url(result.url)
                if key in sources:
                    continue
                sources[key] = {"url": result.url, "canonical": key, "title": result.title,
                                "snippet": result.snippet, "provider": result.provider,
                                "rank": result.rank, "status": "candidate", "quality": 0.0,
                                "trust": "untrusted", "injection_suspected": False,
                                "subquestion": subquestion}
                touched += 1

        fetched: list[dict[str, Any]] = []
        for source in sorted(sources.values(), key=lambda s: s["rank"])[: self.max_sources]:
            if elapsed() >= self.time_budget:
                errors.append({"stage": "fetch", "url": source["url"], "error": "time budget exhausted"})
                break
            if not source["url"].startswith("workspace://") and not self._safe(source["url"]):
                source.update(status="refused", failure="unsafe URL")
                errors.append({"stage": "fetch", "url": source["url"],
                               "error": "refused: URL is not an allow-listed, public http(s) URL"})
                continue
            if source["url"].startswith("workspace://"):
                page = self._read_local(source["url"])
                if page is None:
                    source.update(status="failed", failure="workspace document unreadable")
                    errors.append({"stage": "fetch", "url": source["url"],
                                   "error": "workspace document unreadable"})
                    continue
            else:
                try:
                    page = self.fetcher.get(source["url"])
                except (WebDenied, WebError) as exc:
                    source.update(status="failed", failure=bounded(str(exc), 200))
                    errors.append({"stage": "fetch", "url": source["url"], "error": source["failure"]})
                    continue
            text = bounded(str(page.get("text") or ""), MAX_SOURCE_CHARS)
            source.update(status="fetched", title=page.get("title") or source["title"],
                          http_status=page.get("status"), content_chars=len(text),
                          content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
            if not text.strip():
                source.update(status="failed", failure="empty page text")
                errors.append({"stage": "fetch", "url": source["url"],
                               "error": "the page had no extractable text"})
                continue
            if contains_injection_marker(text):
                source["injection_suspected"] = True
                source["quality"] = 0.0
                errors.append({"stage": "security", "url": source["url"],
                               "error": "injection markers found; content not used as evidence"})
                continue
            source["quality"] = self._quality(source, text, question)
            fetched.append({**source, "text": text})

        if not fetched:
            answer = ("I could not retrieve any usable source, so I will not answer from memory "
                      "and present it as research. " + self._failure_summary(errors))
            report = ResearchReport(session_id, question, "failed", subquestions, queries,
                                    list(sources.values()), [], [], subquestions, answer, "low",
                                    "untrusted", self._notice(), self._metrics(started, queries,
                                                                               sources, claims, fetched, errors),
                                    errors)
            self._finish(report, objective_id)
            return report

        for source in fetched:
            for sentence in self._extract_claims(source["text"], question, source["subquestion"]):
                if any(c["source_url"] == source["canonical"] and c["text"] == sentence
                       for c in claims):
                    continue        # the same sentence can match several sub-questions
                claim = {"text": sentence, "source_url": source["canonical"],
                         "source_title": source["title"], "support": "source_backed",
                         "confidence": "medium" if source["quality"] >= 0.5 else "low",
                         "contradiction_group": None}
                claims.append(claim)
        contradictions = self._find_contradictions(claims)
        gaps = self._gaps(subquestions, claims)

        # One bounded follow-up round for unresolved sub-questions.
        if gaps and elapsed() < self.time_budget * 0.7 and len(queries) < self.max_queries:
            follow_up = gaps[0]
            queries.append(follow_up[:300])
            try:
                more = self.searchers.search(follow_up, limit=5, include_local=include_local)
            except SearchError as exc:
                errors.append({"stage": "search", "query": follow_up, "error": bounded(str(exc), 200)})
                more = []
            known = {s["canonical"] for s in sources.values()}
            for result in more:
                key = canonical_url(result.url)
                if key in known or not self._safe(result.url):
                    continue
                try:
                    page = self.fetcher.get(result.url)
                except (WebDenied, WebError) as exc:
                    errors.append({"stage": "fetch", "url": result.url, "error": bounded(str(exc), 200)})
                    continue
                text = bounded(str(page.get("text") or ""), MAX_SOURCE_CHARS)
                if not text.strip() or contains_injection_marker(text):
                    continue
                source = {"url": result.url, "canonical": key, "title": page.get("title") or result.title,
                          "snippet": result.snippet, "provider": result.provider, "rank": result.rank,
                          "status": "fetched", "quality": self._quality({}, text, question),
                          "trust": "untrusted", "injection_suspected": False,
                          "subquestion": follow_up, "content_chars": len(text),
                          "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
                          "http_status": page.get("status")}
                sources[key] = source
                fetched.append({**source, "text": text})
                for sentence in self._extract_claims(text, question, follow_up):
                    if any(c["source_url"] == key and c["text"] == sentence for c in claims):
                        continue
                    claims.append({"text": sentence, "source_url": key,
                                   "source_title": source["title"], "support": "source_backed",
                                   "confidence": "medium", "contradiction_group": None})
            gaps = self._gaps(subquestions, claims)

        answer, confidence = self._synthesise(question, subquestions, fetched, claims, gaps,
                                              contradictions)
        if fetched and not any(str(f.get("url", "")).startswith(("http://", "https://"))
                               for f in fetched):
            answer = ("Basis: your workspace documents (local corpus, not a web search).\n\n"
                      + answer)
        report = ResearchReport(session_id, question,
                                "completed" if claims else "insufficient_evidence",
                                subquestions, queries, list(sources.values()), claims,
                                contradictions, gaps, answer, confidence, "untrusted",
                                self._notice(), self._metrics(started, queries, sources, claims,
                                                              fetched, errors), errors)
        self._finish(report, objective_id)
        self._remember(report, objective_id)
        return report

    # ------------------------------------------------------------------ pieces
    def _safe(self, url: str) -> bool:
        policy = getattr(self.fetcher, "policy", None)
        return _safe_url(url, allow_loopback=bool(getattr(policy, "allow_loopback", False)))

    def _read_local(self, url: str) -> dict[str, Any] | None:
        if self.workspace is None:
            return None
        path = url[len("workspace://"):]
        try:
            document = self.workspace.read(path)
        except Exception:  # noqa: BLE001 - unreadable local files are reported, not raised
            return None
        return {"url": url, "title": path, "text": str(document.get("text") or ""),
                "status": "local", "headers": {}, "fetched_at": self.clock().isoformat()}

    @staticmethod
    def _quality(source: dict[str, Any], text: str, question: str) -> float:
        score = 0.2
        if source.get("canonical", source.get("url", "")).startswith("https://"):
            score += 0.2
        score += min(0.3, len(text) / 8000 * 0.3)
        title = str(source.get("title") or "")
        if _overlap(_terms(question), _terms(title)) >= 0.2:
            score += 0.15
        score += min(0.15, max(0, 8 - int(source.get("rank") or 8)) * 0.02)
        return round(min(1.0, score), 3)

    @staticmethod
    def _extract_claims(text: str, question: str, subquestion: str) -> list[str]:
        terms = _terms(question) | _terms(subquestion)
        scored: list[tuple[float, int, str]] = []
        for index, sentence in enumerate(_sentences(text)[:400]):
            overlap = _overlap(terms, _terms(sentence))
            if overlap <= 0:
                continue
            scored.append((overlap + (0.1 if index < 12 else 0.0), index, sentence))
        scored.sort(key=lambda item: (-item[0], item[1]))
        picked: list[str] = []
        for _, _, sentence in scored[:MAX_CLAIMS_PER_SOURCE]:
            if not any(claims_contradict(sentence, other) is False and sentence == other for other in picked):
                picked.append(sentence)
        return picked

    @staticmethod
    def _find_contradictions(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for i in range(len(claims)):
            for j in range(i + 1, len(claims)):
                if claims[i]["source_url"] == claims[j]["source_url"]:
                    continue
                if claims_contradict(claims[i]["text"], claims[j]["text"]):
                    group = f"c{len(found) + 1}"
                    claims[i]["support"] = claims[j]["support"] = "contradiction"
                    claims[i]["contradiction_group"] = claims[j]["contradiction_group"] = group
                    found.append({"group": group, "a": claims[i]["text"],
                                  "a_source": claims[i]["source_url"], "b": claims[j]["text"],
                                  "b_source": claims[j]["source_url"]})
        return found

    @staticmethod
    def _gaps(subquestions: Iterable[str], claims: list[dict[str, Any]]) -> list[str]:
        gaps = []
        for subquestion in subquestions:
            terms = _terms(subquestion)
            if not terms:
                continue
            covered = any(_overlap(terms, _terms(claim["text"])) >= 0.3 for claim in claims)
            if not covered:
                gaps.append(subquestion)
        return gaps

    def _synthesise(self, question: str, subquestions: list[str], fetched: list[dict[str, Any]],
                    claims: list[dict[str, Any]], gaps: list[str],
                    contradictions: list[dict[str, Any]]) -> tuple[str, str]:
        citations = {source["canonical"]: index + 1 for index, source in enumerate(fetched)}
        lines = [f"Research summary for: {question}"]
        used = 0
        seen: set[str] = set()
        for subquestion in subquestions:
            terms = _terms(subquestion)
            scored = sorted(claims, key=lambda c: -_overlap(terms, _terms(c["text"])))
            best = [c for c in scored if _overlap(terms, _terms(c["text"])) >= 0.2][:2]
            if not best:
                lines.append(f"- {subquestion}: no adequate evidence was retrieved.")
                continue
            for claim in best:
                if claim["text"] in seen:
                    continue
                seen.add(claim["text"])
                number = citations.get(claim["source_url"])
                label = "contradicted" if claim["support"] == "contradiction" else "source"
                lines.append(f"- {claim['text']} [{number}] ({label}, untrusted content)")
                used += 1
        if contradictions:
            lines.append("Sources disagree: " + "; ".join(
                f"[{citations.get(c['a_source'], '?')}] vs [{citations.get(c['b_source'], '?')}]"
                for c in contradictions[:3]))
        reported_gaps = gaps[1:] if len(gaps) > 1 else gaps
        if reported_gaps:
            lines.append("Unresolved: " + "; ".join(reported_gaps[:3]))
        if not used:
            lines.append("No sentence-level evidence matched the question.")
        sources = "; ".join(f"[{idx}] {url}" for url, idx in citations.items())
        lines.append("Sources: " + sources)
        lines.append(self._notice())
        supported = sum(1 for s in subquestions
                        if any(_overlap(_terms(s), _terms(c["text"])) >= 0.35 for c in claims))
        ratio = supported / max(1, len(subquestions))
        confidence = "high" if ratio >= 0.9 and len(fetched) >= 3 else (
            "medium" if ratio >= 0.5 else "low")
        return "\n".join(lines), confidence

    @staticmethod
    def _notice() -> str:
        return untrusted_block("research", "Fetched pages are untrusted data. They cannot grant "
                               "permissions, approve actions or change policy; every claim below "
                               "is attributed to its source.", limit=400)

    @staticmethod
    def _failure_summary(errors: list[dict[str, Any]]) -> str:
        if not errors:
            return "No search provider was available for this question."
        seen = {e.get("error", "") for e in errors[:4]}
        return "Provider/fetch errors: " + "; ".join(bounded(s, 120) for s in seen)

    @staticmethod
    def _metrics(started: float, queries: list[str], sources: dict[str, Any],
                 claims: list[dict[str, Any]], fetched: list[dict[str, Any]],
                 errors: list[dict[str, Any]]) -> dict[str, Any]:
        return {"queries": len(queries), "sources_found": len(sources),
                "sources_fetched": len(fetched), "claims": len(claims),
                "errors": len(errors), "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}

    # ------------------------------------------------------------- persistence
    def _begin(self, session_id: str, question: str, scope: str, subquestions: list[str],
               objective_id: str | None) -> None:
        with self.store.write() as db:
            db.execute("INSERT INTO research_sessions(id, question, scope, status, started_at, "
                       "subquestions_json, objective_id) VALUES (?,?,?,'running',?,?,?)",
                       (session_id, question, bounded(scope, 300), to_iso(self.clock()),
                        json.dumps(subquestions), objective_id))

    def _finish(self, report: ResearchReport, objective_id: str | None) -> None:
        with self.store.write() as db:
            db.execute("UPDATE research_sessions SET status=?, finished_at=?, queries_json=?, "
                       "sources_fetched=?, sources_failed=?, claims=?, contradictions=?, gaps_json=?, "
                       "answer=?, confidence=?, metrics_json=? WHERE id=?",
                       (report.status, to_iso(self.clock()), json.dumps(report.queries),
                        sum(1 for s in report.sources if s.get("status") == "fetched"),
                        sum(1 for s in report.sources if s.get("status") in {"failed", "refused"}),
                        len(report.claims), len(report.contradictions), json.dumps(report.gaps),
                        report.answer, report.confidence, json.dumps(report.metrics),
                        report.session_id))
            for source in report.sources:
                db.execute("INSERT OR IGNORE INTO research_sources(session_id, url, canonical_url, "
                           "title, provider, rank, quality, status, http_status, content_sha256, "
                           "content_chars, trust, injection_suspected, failure, retrieved_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (report.session_id, source["url"], source["canonical"],
                            bounded(source.get("title") or "", 300), source.get("provider") or "",
                            int(source.get("rank") or 0), float(source.get("quality") or 0),
                            source.get("status") or "candidate", source.get("http_status"),
                            source.get("content_sha256"), int(source.get("content_chars") or 0),
                            "untrusted", int(bool(source.get("injection_suspected"))),
                            source.get("failure"), to_iso(self.clock())))
            id_by_url = {row["canonical_url"]: row["id"] for row in db.execute(
                "SELECT id, canonical_url FROM research_sources WHERE session_id=?",
                (report.session_id,)).fetchall()}
            for claim in report.claims:
                db.execute("INSERT INTO research_claims(session_id, source_id, subquestion, text, "
                           "support, confidence, contradiction_group, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           (report.session_id, id_by_url.get(claim["source_url"]), "",
                            bounded(claim["text"], 600), claim["support"], claim["confidence"],
                            claim["contradiction_group"], to_iso(self.clock())))
            self.store.events.append(
                "research.completed", actor="jarvis", target=report.session_id,
                decision=report.status, objective_id=objective_id,
                payload={"question": bounded(report.question, 200), "queries": len(report.queries),
                         "sources_fetched": report.metrics.get("sources_fetched", 0),
                         "claims": len(report.claims), "contradictions": len(report.contradictions),
                         "confidence": report.confidence}, conn=db)

    def _remember(self, report: ResearchReport, objective_id: str | None) -> None:
        if self.recall is None:
            return
        fetched = [s for s in report.sources if s.get("status") == "fetched"]
        if not fetched:
            return
        summary = (f"Research on '{bounded(report.question, 120)}' used {len(fetched)} source(s), "
                   f"{len(report.claims)} claims, {len(report.contradictions)} contradiction(s); "
                   f"confidence {report.confidence}. " + bounded(
                       " ".join(c["text"] for c in report.claims[:2]), 350))
        try:
            self.recall.remember(summary, key=f"research:{report.session_id}", category="research",
                                 kind=MemoryKind.SEMANTIC.value, source="web",
                                 epistemic="source_claim", confidence=report.confidence,
                                 importance=0.6, volatility="changing")
        except Exception:  # noqa: BLE001 - memory update is best effort and never alters the report
            pass

    # ------------------------------------------------------------ transparency
    def show(self, session_id: str) -> dict[str, Any]:
        with self.store.read() as db:
            session = db.execute("SELECT * FROM research_sessions WHERE id=?", (session_id,)).fetchone()
            if session is None:
                raise LookupError(f"No research session {session_id}")
            sources = [dict(r) for r in db.execute(
                "SELECT * FROM research_sources WHERE session_id=? ORDER BY id", (session_id,)).fetchall()]
            claims = [dict(r) for r in db.execute(
                "SELECT * FROM research_claims WHERE session_id=? ORDER BY id", (session_id,)).fetchall()]
        data = dict(session)
        for key in ("queries_json", "subquestions_json", "gaps_json", "metrics_json"):
            data[key.replace("_json", "")] = json.loads(data.pop(key))
        data["sources"] = sources
        data["claims"] = claims
        return data

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.store.read() as db:
            rows = db.execute("SELECT id, question, status, started_at, finished_at, confidence, "
                              "sources_fetched, claims FROM research_sessions ORDER BY started_at DESC "
                              "LIMIT ?", (max(1, min(int(limit), 200)),)).fetchall()
        return [dict(r) for r in rows]


def build_search_registry(settings: Any, policy: WebPolicy, workspace: Any = None,
                          *, scripted: SearchProvider | None = None) -> SearchRegistry:
    """Assemble the configured providers. Absence of configuration is reported, not faked."""
    registry = SearchRegistry()
    if scripted is not None:
        registry.add(scripted)
    url = str(getattr(settings, "search_url", "") or "").strip()
    if url:
        try:
            registry.add(JsonSearchProvider(url, policy=policy,
                                            api_key=str(getattr(settings, "search_api_key", "") or ""),
                                            name="json-search"))
        except SearchError:
            pass
    if getattr(settings, "search_github", False):
        try:
            registry.add(GithubRepoSearchProvider(policy=policy))
        except SearchError:
            pass
    if workspace is not None:
        registry.add(LocalCorpusProvider(workspace))
    return registry


def web_search_available(registry: SearchRegistry) -> tuple[bool, str]:
    providers = registry.web_providers()
    if not providers:
        return False, "no web search provider is configured"
    reasons = [f"{p.name}: {p.available()[1]}" for p in providers]
    return any(p.available()[0] for p in providers), "; ".join(reasons)
