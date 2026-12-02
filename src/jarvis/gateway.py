"""Provider-agnostic model gateway (Mission 004).

One place decides *which* model answers a request, enforces timeouts and
cancellation, validates structured output, falls back when a model fails and
records what actually happened.

Design constraints that follow from the rest of JARVIS:

* **Determinism first.** Requests whose task class is handled by rules never
  reach a model (``TaskProfile.deterministic``). The gateway reports that
  decision instead of silently calling a provider.
* **No invented models.** A model is usable only when a caller registered a
  backend for it (``ModelGateway.register``) or it was discovered on a reachable
  local Ollama endpoint. Discovery is a real HTTP probe; when it fails the
  gateway reports the models as absent rather than pretending they exist.
* **Telemetry is evidence.** Every attempt is written to ``model_calls``; the
  reliability component of routing is computed from those rows. With
  ``telemetry=False`` (used by small unit tests) the gateway still works but
  cannot learn.
* **Structured output is checked, not assumed.** ``complete_json`` parses the
  reply, validates it with a caller-supplied validator (or JSON-Schema subset)
  and retries/falls back on failure; a validation failure is never returned as
  success.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Sequence

from . import egress
from .provider import (ModelProvider, ModelRequest, ModelResponse, ProviderError,
                       ProviderMalformedResponse, ProviderTimeout, ProviderUnavailable,
                       ProviderHTTPError, is_loopback_url)
from .util import bounded

MAX_JSON_CHARS = 60_000
DETERMINISTIC_TASKS = frozenset({
    "time", "status", "recall", "list", "calculate", "approve", "deny", "forget",
    "remember", "correct", "remind", "schedule", "capabilities", "workspace_search",
})

_TASK_WEIGHTS: dict[str, dict[str, float]] = {
    # quality, reasoning, speed, cost
    "general":   {"quality": 1.0, "reasoning": 0.6, "speed": 0.4, "cost": 0.2},
    "chat":      {"quality": 0.8, "reasoning": 0.4, "speed": 0.6, "cost": 0.3},
    "interpret": {"quality": 0.8, "reasoning": 1.0, "speed": 0.5, "cost": 0.2},
    "plan":      {"quality": 1.0, "reasoning": 1.0, "speed": 0.2, "cost": 0.1},
    "synthesize": {"quality": 1.0, "reasoning": 0.9, "speed": 0.3, "cost": 0.2},
    "vision":    {"quality": 1.0, "reasoning": 0.5, "speed": 0.3, "cost": 0.2},
    "extract":   {"quality": 0.7, "reasoning": 0.3, "speed": 0.7, "cost": 0.5},
}


@dataclass(frozen=True)
class ModelSpec:
    """What a model is good at, and what running it costs locally."""

    provider: str
    model: str
    quality: float = 0.6           # expected answer quality, 0..1
    reasoning: float = 0.5
    speed: float = 0.5             # 1.0 = fast/interactive
    context_window: int = 8192
    local: bool = False
    supports_json: bool = False
    cost_per_1k: float = 0.0
    min_ram_mb: int = 0
    tags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.provider or not self.model:
            raise ValueError("ModelSpec needs provider and model")
        for name in ("quality", "reasoning", "speed"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"ModelSpec.{name} must be within 0-1")
        if self.context_window < 512:
            raise ValueError("ModelSpec.context_window must be >= 512")
        if self.cost_per_1k < 0:
            raise ValueError("ModelSpec.cost_per_1k cannot be negative")

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"

    def as_dict(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "quality": self.quality,
                "reasoning": self.reasoning, "speed": self.speed,
                "context_window": self.context_window, "local": self.local,
                "supports_json": self.supports_json, "cost_per_1k": self.cost_per_1k,
                "min_ram_mb": self.min_ram_mb, "tags": sorted(self.tags)}


@dataclass(frozen=True)
class TaskProfile:
    """The routing question: what does *this* request need?"""

    task_class: str = "general"
    complexity: float = 0.5           # 0..1
    needs_reasoning: bool = False
    needs_json: bool = False
    context_chars: int = 0
    privacy: str = "any"              # "any" | "local_only"
    latency_budget_ms: int = 20_000
    min_quality: float = 0.0
    required_tags: frozenset[str] = frozenset()
    deterministic: bool = False

    def __post_init__(self) -> None:
        if self.privacy not in {"any", "local_only"}:
            raise ValueError("TaskProfile.privacy must be 'any' or 'local_only'")
        if not 0.0 <= self.complexity <= 1.0:
            raise ValueError("TaskProfile.complexity must be within 0-1")
        if self.latency_budget_ms <= 0:
            raise ValueError("TaskProfile.latency_budget_ms must be positive")

    @classmethod
    def for_task(cls, task_class: str, *, context_chars: int = 0, **kwargs: Any) -> "TaskProfile":
        if task_class in DETERMINISTIC_TASKS:
            return cls(task_class=task_class, deterministic=True, **kwargs)
        base = {"plan": dict(complexity=0.8, needs_reasoning=True),
                "interpret": dict(complexity=0.5, needs_reasoning=True),
                "synthesize": dict(complexity=0.7, needs_reasoning=True),
                "vision": dict(complexity=0.7),
                "extract": dict(complexity=0.3)}.get(task_class, {})
        merged = {"task_class": task_class, "context_chars": max(0, context_chars), **base}
        merged.update(kwargs)
        return cls(**merged)


@dataclass(frozen=True)
class Selection:
    spec: ModelSpec
    score: float
    reasons: tuple[str, ...]
    fallbacks: tuple[ModelSpec, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"model": self.spec.key, "score": round(self.score, 3), "reasons": list(self.reasons),
                "fallbacks": [s.key for s in self.fallbacks]}


@dataclass
class GatewayResult:
    text: str = ""
    value: Any = None
    provider: str | None = None
    model: str | None = None
    latency_ms: float = 0.0
    attempts: list[dict[str, Any]] = field(default_factory=list)
    selected: Selection | None = None
    routed: str = "model"             # "model" | "deterministic" | "none"
    validated: bool | None = None
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None and self.text != "" or self.value is not None

    def as_dict(self) -> dict[str, Any]:
        return {"routed": self.routed, "provider": self.provider, "model": self.model,
                "latency_ms": round(self.latency_ms, 1), "attempts": self.attempts,
                "selected": self.selected.as_dict() if self.selected else None,
                "validated": self.validated, "error": self.error,
                "chars": len(self.text), "usage": self.usage}


def _ram_mb() -> int | None:
    """Best-effort physical memory of this machine (``None`` when unknown)."""
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        return int(pages * size / (1024 * 1024))
    except (ValueError, OSError, AttributeError):
        return None


def parse_json_reply(text: str) -> Any:
    """Parse a model reply that should be JSON, tolerating fences and prose padding."""
    body = (text or "").strip()
    if not body:
        raise ProviderMalformedResponse("model returned an empty reply where JSON was required")
    if len(body) > MAX_JSON_CHARS:
        raise ProviderMalformedResponse("model reply too large to be a structured answer")
    fence = re.search(r"```(?:json)?\s*(.+?)```", body, re.S)
    if fence:
        body = fence.group(1).strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        pass
    start, end = body.find("{"), body.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(body[start:end + 1])
        except json.JSONDecodeError:
            pass
    start, end = body.find("["), body.rfind("]")
    if start != -1 and end > start:
        try:
            return json.loads(body[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise ProviderMalformedResponse("model reply was not valid JSON")


def validate_schema(value: Any, schema: dict[str, Any], *, path: str = "$") -> list[str]:
    """Validate a small, explicitly supported JSON-Schema subset.

    Supported: ``type`` (object/array/string/number/integer/boolean/null),
    ``required``, ``properties``, ``items``, ``enum``, ``additionalProperties:
    false``, ``minItems``/``maxItems``, ``minLength``/``maxLength``,
    ``minimum``/``maximum``. Unsupported keywords are ignored deliberately --
    the gateway never claims more validation than it performs.
    """
    errors: list[str] = []
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
    expected = schema.get("type")
    if expected == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            errors.append(f"{path}: expected number")
    elif expected == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{path}: expected integer")
    elif expected in types and not isinstance(value, types[expected]):
        errors.append(f"{path}: expected {expected}")
    if errors:
        return errors
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: value not in enum")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}.{name}: required")
        if schema.get("additionalProperties") is False:
            for name in value:
                if name not in props:
                    errors.append(f"{path}.{name}: unexpected property")
        for name, sub in props.items():
            if name in value:
                errors.extend(validate_schema(value[name], sub, path=f"{path}.{name}"))
    if isinstance(value, list):
        items = schema.get("items")
        if items:
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, items, path=f"{path}[{i}]"))
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum")
    return errors


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, (ProviderTimeout, ProviderUnavailable, ProviderMalformedResponse)):
        return True
    if isinstance(exc, ProviderHTTPError):
        return exc.status >= 500 or exc.status == 429
    return False


class ModelGateway:
    """Routes model work across registered backends and records every attempt."""

    def __init__(self, store: Any = None, *, clock: Callable[[], Any] | None = None,
                 telemetry: bool = True, max_retries: int = 1, backoff: float = 0.0,
                 timeout: float = 30.0, available_ram_mb: int | None = None):
        self.store = store
        self.clock = clock or (store.now if store is not None else None)
        self.telemetry = bool(telemetry and store is not None)
        self.max_retries = max(0, int(max_retries))
        self.backoff = max(0.0, float(backoff))
        self.timeout = float(timeout)
        self.available_ram_mb = _ram_mb() if available_ram_mb is None else available_ram_mb
        self._specs: dict[str, ModelSpec] = {}
        self._backends: dict[str, ModelProvider] = {}
        self._lock = threading.Lock()
        self._inflight: dict[str, threading.Event] = {}
        self.discovery: dict[str, Any] = {"attempted": 0, "found": [], "error": None}

    # ------------------------------------------------------------- registration
    def register(self, spec: ModelSpec, provider: ModelProvider) -> ModelSpec:
        with self._lock:
            self._specs[spec.key] = spec
            self._backends[spec.key] = provider
        return spec

    def register_provider(self, provider: ModelProvider, **overrides: Any) -> ModelSpec:
        """Wrap an existing provider with a default spec (local unless marked remote)."""
        local = not bool(getattr(provider, "is_remote", False))
        defaults = {"provider": provider.name, "model": provider.model,
                    "local": local,
                    "supports_json": local,
                    "quality": 0.55 if local else 0.8,
                    "reasoning": 0.45 if local else 0.7,
                    "speed": 0.7 if local else 0.5,
                    "context_window": 8192 if local else 32_768,
                    "cost_per_1k": 0.0 if local else 0.02}
        defaults.update(overrides)
        return self.register(ModelSpec(**defaults), provider)

    def unregister(self, spec: ModelSpec) -> None:
        with self._lock:
            self._specs.pop(spec.key, None)
            self._backends.pop(spec.key, None)

    @property
    def specs(self) -> list[ModelSpec]:
        with self._lock:
            return sorted(self._specs.values(), key=lambda s: s.key)

    # -------------------------------------------------------- local discovery
    def discover_ollama(self, base_url: str = "http://127.0.0.1:11434", *, timeout: float = 1.5,
                        register: bool = True) -> list[ModelSpec]:
        """Probe a local Ollama daemon (``/api/tags``) and optionally register its models.

        This is a real HTTP request to loopback. Failure is reported in
        ``self.discovery`` and yields an empty list -- never a fabricated model.
        """
        self.discovery = {"attempted": 1, "found": [], "error": None}
        url = base_url.rstrip("/") + "/api/tags"
        if not is_loopback_url(url):
            self.discovery["error"] = "refused: discovery is limited to loopback endpoints"
            return []
        found: list[ModelSpec] = []
        try:
            with egress.GUARD.declare("local_model", "127.0.0.1", 11434):
                with urllib.request.urlopen(url, timeout=timeout) as response:
                    raw = response.read(256 * 1024)
            payload = json.loads(raw.decode("utf-8"))
            names = [m.get("name") or m.get("model") for m in payload.get("models", [])
                     if isinstance(m, dict)]
        except (urllib.error.URLError, OSError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            self.discovery["error"] = f"{type(exc).__name__}: {bounded(str(exc), 120)}"
            return []
        for name in names:
            if not isinstance(name, str) or not name.strip():
                continue
            spec = ModelSpec(provider="ollama", model=name.strip(), local=True,
                             supports_json=True, quality=0.55, reasoning=0.5,
                             speed=0.6, context_window=8192,
                             tags=frozenset({"local", "ollama"}))
            found.append(spec)
            if register:
                from .provider import OpenAICompatibleProvider
                backend = OpenAICompatibleProvider(base_url.rstrip("/") + "/v1", spec.model,
                                                   timeout=self.timeout)
                self.register(spec, backend)
        self.discovery["found"] = [s.key for s in found]
        return found

    # ------------------------------------------------------------- reliability
    def _stats(self) -> dict[str, dict[str, Any]]:
        if not self.telemetry:
            return {}
        try:
            with self.store.read() as db:
                rows = db.execute(
                    "SELECT provider, model, COUNT(*) AS n, "
                    "SUM(CASE WHEN outcome='ok' THEN 1 ELSE 0 END) AS ok, "
                    "AVG(latency_ms) AS latency FROM model_calls "
                    "WHERE ts >= datetime('now', '-30 days') GROUP BY provider, model").fetchall()
        except Exception:  # noqa: BLE001 - telemetry must never break a request
            return {}
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            n = int(row["n"] or 0)
            ok = int(row["ok"] or 0)
            # Laplace smoothing: one imaginary success and failure, so a single lucky
            # call cannot outrank a model with a long, good record.
            out[f"{row['provider']}:{row['model']}"] = {
                "calls": n, "success_rate": (ok + 1) / (n + 2),
                "mean_latency_ms": float(row["latency"] or 0)}
        return out

    # ---------------------------------------------------------------- routing
    def select(self, profile: TaskProfile, *, exclude: Iterable[str] = ()) -> Selection | None:
        if profile.deterministic:
            return None
        stats = self._stats()
        excluded = set(exclude)
        weights = _TASK_WEIGHTS.get(profile.task_class, _TASK_WEIGHTS["general"])
        candidates: list[Selection] = []
        for spec in self.specs:
            if spec.key in excluded:
                continue
            reasons: list[str] = []
            if spec.context_window < profile.context_chars // 3 + 512:
                continue
            if profile.privacy == "local_only" and not spec.local:
                continue
            if profile.needs_json and not spec.supports_json:
                continue
            if spec.quality < profile.min_quality:
                continue
            if spec.min_ram_mb and self.available_ram_mb is not None \
                    and spec.min_ram_mb > self.available_ram_mb:
                continue
            if not profile.required_tags.issubset(spec.tags):
                continue
            stat = stats.get(spec.key, {})
            reliability = float(stat.get("success_rate", 0.75))
            observed = float(stat.get("mean_latency_ms") or 0)
            speed = spec.speed
            if observed:
                speed = min(1.0, max(0.05, 1500.0 / max(observed, 50.0)))
            latency_fit = 1.0 if profile.latency_budget_ms >= 8000 else 0.7
            score = (weights["quality"] * spec.quality
                     + weights["reasoning"] * (spec.reasoning if profile.needs_reasoning else 0.4)
                     + weights["speed"] * speed
                     + 0.5 * reliability
                     + weights["cost"] * (1.0 - min(1.0, spec.cost_per_1k / 0.05))
                     + 0.2 * latency_fit)
            score /= (sum(weights.values()) + 1.7)
            if profile.privacy == "local_only":
                score += 0.15
                reasons.append("privacy:local_only")
            if spec.local:
                reasons.append("local")
            if spec.supports_json and profile.needs_json:
                reasons.append("json")
            if observed:
                reasons.append(f"latency_observed:{int(observed)}ms")
            reasons.append(f"success_rate:{reliability:.2f}")
            candidates.append(Selection(spec, round(score, 4), tuple(reasons)))
        if not candidates:
            return None
        candidates.sort(key=lambda s: (-s.score, s.spec.key))
        best = candidates[0]
        return replace(best, fallbacks=tuple(c.spec for c in candidates[1:]))

    # ------------------------------------------------------------ enforcement
    def cancel(self, token: str) -> bool:
        event = self._inflight.get(token)
        if event is None:
            return False
        event.set()
        return True

    def cancel_all(self) -> int:
        n = 0
        for event in list(self._inflight.values()):
            event.set()
            n += 1
        return n

    def _call(self, provider: ModelProvider, request: ModelRequest, timeout: float,
              cancel: threading.Event | None, token: str | None) -> ModelResponse:
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["result"] = provider.generate(request)
            except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
                box["error"] = exc

        worker = threading.Thread(target=target, name="jarvis-model-call", daemon=True)
        worker.start()
        deadline = time.monotonic() + timeout
        while worker.is_alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderTimeout(f"model call exceeded {timeout:g}s")
            if cancel is not None and cancel.is_set():
                raise ProviderUnavailable("model call cancelled")
            worker.join(min(0.05, max(0.001, remaining)))
        if "error" in box:
            exc = box["error"]
            if isinstance(exc, ProviderError):
                raise exc
            raise ProviderUnavailable(f"model backend failed: {type(exc).__name__}") from exc
        response = box.get("result")
        if not isinstance(response, ModelResponse):
            raise ProviderMalformedResponse("provider returned an unexpected object")
        return response

    # ------------------------------------------------------------- completion
    def generate(self, request: ModelRequest, *, profile: TaskProfile | None = None,
                 expect_json: bool = False, validator: Callable[[Any], list[str]] | None = None,
                 timeout: float | None = None, cancel_token: str | None = None) -> GatewayResult:
        profile = profile or TaskProfile.for_task(request.purpose)
        if profile.deterministic:
            return GatewayResult(routed="deterministic", error=None,
                                 attempts=[{"outcome": "skipped", "reason": "deterministic_task"}])
        selection = self.select(profile)
        if selection is None:
            return GatewayResult(routed="none", error="no_model_available",
                                 attempts=[{"outcome": "unavailable", "reason": "no_candidate"}])
        chain = [selection.spec, *selection.fallbacks]
        cancel = threading.Event()
        token = cancel_token or hashlib.sha1(str(time.time()).encode()).hexdigest()[:12]
        if cancel_token:
            self._inflight[cancel_token] = cancel
        attempts: list[dict[str, Any]] = []
        started = time.monotonic()
        last_error: str | None = None
        first_key: str | None = None
        try:
            for spec in chain:
                backend = self._backends.get(spec.key)
                if backend is None:                      # pragma: no cover - defensive
                    continue
                for attempt in range(self.max_retries + 1):
                    call_started = time.monotonic()
                    try:
                        response = self._call(backend, request, timeout or self.timeout,
                                              cancel, cancel_token)
                    except ProviderError as exc:
                        latency = (time.monotonic() - call_started) * 1000
                        self._record(spec, request, "error", latency,
                                     error_kind=exc.kind, attempt=attempt + 1,
                                     fallback_from=first_key)
                        attempts.append({"model": spec.key, "attempt": attempt + 1,
                                         "outcome": exc.kind, "latency_ms": round(latency, 1),
                                         "detail": bounded(str(exc), 200)})
                        last_error = f"{exc.kind}: {bounded(str(exc), 200)}"
                        if _retryable(exc) and attempt < self.max_retries:
                            if self.backoff:
                                time.sleep(min(self.backoff * (2 ** attempt), 4.0))
                            continue
                        break
                    latency = (time.monotonic() - call_started) * 1000
                    value = None
                    validated: bool | None = None
                    if expect_json:
                        try:
                            value = parse_json_reply(response.text)
                            problems = validator(value) if validator else []
                        except ProviderMalformedResponse as exc:
                            problems = [str(exc)]
                        validated = not problems
                        if problems:
                            self._record(spec, request, "invalid_output", latency,
                                         error_kind="validation", attempt=attempt + 1,
                                         fallback_from=first_key, validated=False)
                            attempts.append({"model": spec.key, "attempt": attempt + 1,
                                             "outcome": "invalid_output",
                                             "problems": problems[:4],
                                             "latency_ms": round(latency, 1)})
                            last_error = "invalid_output: " + "; ".join(problems[:3])
                            break                      # a different model may do better
                    self._record(spec, request, "ok", latency, attempt=attempt + 1,
                                 fallback_from=first_key, validated=validated,
                                 usage=response.usage, output_chars=len(response.text))
                    attempts.append({"model": spec.key, "attempt": attempt + 1,
                                     "outcome": "ok", "latency_ms": round(latency, 1)})
                    first_key = first_key or spec.key
                    return GatewayResult(
                        text=response.text, value=value, provider=spec.provider,
                        model=spec.model, latency_ms=(time.monotonic() - started) * 1000,
                        attempts=attempts, selected=selection, routed="model",
                        validated=validated, usage=response.usage)
                first_key = first_key or spec.key
        finally:
            if cancel_token:
                self._inflight.pop(cancel_token, None)
        return GatewayResult(routed="model", attempts=attempts, selected=selection,
                             error=last_error or "model_call_failed",
                             latency_ms=(time.monotonic() - started) * 1000)

    def complete_json(self, request: ModelRequest, *, schema: dict[str, Any] | None = None,
                      profile: TaskProfile | None = None, timeout: float | None = None) -> GatewayResult:
        validator = (lambda value: validate_schema(value, schema)) if schema else None
        profile = profile or TaskProfile.for_task("extract", needs_json=True)
        if not profile.needs_json:
            profile = replace(profile, needs_json=True)
        return self.generate(request, profile=profile, expect_json=True, validator=validator,
                             timeout=timeout)

    # -------------------------------------------------------------- telemetry
    def _record(self, spec: ModelSpec, request: ModelRequest, outcome: str, latency_ms: float,
                *, error_kind: str | None = None, attempt: int = 1,
                fallback_from: str | None = None, validated: bool | None = None,
                usage: dict[str, Any] | None = None, output_chars: int = 0) -> None:
        if not self.telemetry:
            return
        prompt = request.system + " " + " ".join(m.content for m in request.messages)
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        ts = self.clock() if self.clock else None
        try:
            with self.store.write() as db:
                db.execute(
                    "INSERT INTO model_calls(ts, provider, model, purpose, task_class, outcome, "
                    "latency_ms, prompt_chars, output_chars, usage_json, attempts, fallback_from, "
                    "validated, error_kind, request_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
                     spec.provider, spec.model, request.purpose, "general", outcome,
                     round(latency_ms, 1), len(prompt), output_chars,
                     json.dumps(usage or {}, sort_keys=True), attempt, fallback_from,
                     None if validated is None else int(validated), error_kind, digest))
        except Exception:  # noqa: BLE001 - observability must never break a request
            pass

    def health(self) -> list[dict[str, Any]]:
        stats = self._stats()
        out = []
        for spec in self.specs:
            stat = stats.get(spec.key, {})
            out.append({**spec.as_dict(), "calls": stat.get("calls", 0),
                        "success_rate": round(float(stat.get("success_rate", 0.75)), 3),
                        "observed_latency_ms": round(float(stat.get("mean_latency_ms", 0)), 1),
                        "available": spec.key in self._backends})
        return out

    def metrics(self, *, limit: int = 500) -> dict[str, Any]:
        if not self.telemetry:
            return {"telemetry": False, "calls": 0, "by_model": []}
        with self.store.read() as db:
            rows = db.execute(
                "SELECT provider, model, COUNT(*) AS n, "
                "SUM(CASE WHEN outcome='ok' THEN 1 ELSE 0 END) AS ok, "
                "SUM(CASE WHEN outcome='error' THEN 1 ELSE 0 END) AS err, "
                "SUM(CASE WHEN outcome='invalid_output' THEN 1 ELSE 0 END) AS invalid, "
                "SUM(CASE WHEN fallback_from IS NOT NULL THEN 1 ELSE 0 END) AS fallbacks, "
                "AVG(latency_ms) AS mean_ms, MAX(latency_ms) AS max_ms, "
                "SUM(output_chars) AS out_chars "
                "FROM (SELECT * FROM model_calls ORDER BY id DESC LIMIT ?) GROUP BY provider, model",
                (limit,)).fetchall()
            total = int(db.execute("SELECT COUNT(*) AS n FROM model_calls").fetchone()["n"])
        by_model = []
        for row in rows:
            n = int(row["n"] or 0)
            by_model.append({"model": f"{row['provider']}:{row['model']}", "calls": n,
                             "ok": int(row["ok"] or 0), "errors": int(row["err"] or 0),
                             "invalid_output": int(row["invalid"] or 0),
                             "fallbacks": int(row["fallbacks"] or 0),
                             "mean_latency_ms": round(float(row["mean_ms"] or 0), 1),
                             "max_latency_ms": round(float(row["max_ms"] or 0), 1),
                             "output_chars": int(row["out_chars"] or 0)})
        return {"telemetry": True, "calls": total, "by_model": by_model,
                "discovery": self.discovery, "models": len(self.specs)}


def build_gateway(store: Any, provider: ModelProvider | None, settings: Any = None, *,
                  register_local: bool = True) -> ModelGateway | None:
    """Build the runtime gateway around the configured provider chain.

    ``None`` means "no model at all": the deterministic paths must then carry the
    whole load, and the capability report says so.
    """
    if provider is None:
        return None
    gateway = ModelGateway(store, clock=store.now if store is not None else None,
                          timeout=float(getattr(settings, "provider_timeout", 30.0)))
    chain = list(getattr(provider, "providers", [provider]))
    for item in chain:
        gateway.register_provider(item)
    # Local discovery is an explicit choice: probing a daemon on every start-up would
    # add latency to every process and make tests depend on the developer's machine.
    endpoint = os.environ.get("JARVIS_OLLAMA_URL", "").strip()
    if register_local and endpoint:
        gateway.discover_ollama(endpoint, register=True)
    elif register_local and getattr(settings, "provider", "") == "ollama":
        gateway.discover_ollama(register=True)
    return gateway


def gateway_provider(gateway: ModelGateway) -> ModelProvider | None:
    """Adapt a gateway to the ``ModelProvider`` protocol used by older subsystems."""
    if gateway is None:
        return None
    return _GatewayProvider(gateway)


class _GatewayProvider:
    """Thin ``ModelProvider`` adapter: the kernel keeps working, routing moves inside."""

    def __init__(self, gateway: ModelGateway):
        self.gateway = gateway
        self.name = "gateway"
        self.model = "+".join(s.model for s in gateway.specs) or "none"
        self.is_remote = any(not s.local for s in gateway.specs)

    def generate(self, request: ModelRequest) -> ModelResponse:
        result = self.gateway.generate(request)
        if result.error and not result.text:
            raise ProviderUnavailable(f"gateway: {result.error}")
        return ModelResponse(text=result.text, provider=result.provider or "gateway",
                             model=result.model or self.model, latency_ms=result.latency_ms,
                             usage={"gateway": result.as_dict()})


def profile_from_text(text: str, purpose: str = "respond", *, context_chars: int = 0,
                      privacy: str = "any") -> TaskProfile:
    """Heuristic routing profile for an ad-hoc request (short text -> cheap/fast)."""
    words = len((text or "").split())
    complexity = min(1.0, words / 120.0)
    needs_reasoning = bool(re.search(r"\b(plan|design|compare|why|analyse|analyze|debug|strategy)\b",
                                     text or "", re.I))
    return TaskProfile(task_class=purpose, complexity=complexity,
                       needs_reasoning=needs_reasoning, context_chars=context_chars,
                       privacy=privacy)
