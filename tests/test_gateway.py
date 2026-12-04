"""Mission 004: the model gateway -- routing, telemetry, timeouts, cancellation, fallback."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis.gateway import (DETERMINISTIC_TASKS, ModelGateway, ModelSpec, TaskProfile,
                            build_gateway, gateway_provider, parse_json_reply, validate_schema)
from jarvis.provider import (ModelResponse, ProviderMalformedResponse, ProviderTimeout,
                             ProviderUnavailable, ScriptedProvider)

REQUEST_KW = dict(system="system", messages=(__import__("jarvis.provider", fromlist=["ModelMessage"])
                                             .ModelMessage("user", "hello"),))


def _req(purpose: str = "respond", text: str = "hello"):
    from jarvis.provider import ModelMessage, ModelRequest
    return ModelRequest(system="You are JARVIS.", messages=(ModelMessage("user", text),),
                        purpose=purpose)


class FakeBackend:
    def __init__(self, name="fake", model="fake-1", *, reply="ok", delay=0.0,
                 fail: Exception | None = None, is_remote=False):
        self.name, self.model, self.reply, self.delay = name, model, reply, delay
        self.fail, self.is_remote = fail, is_remote
        self.calls = 0
        self.lock = threading.Lock()

    def generate(self, request):
        with self.lock:
            self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail is not None:
            raise self.fail
        return ModelResponse(text=self.reply, provider=self.name, model=self.model, latency_ms=1.0)


@pytest.fixture
def gateway(app_factory):
    app = app_factory()
    return ModelGateway(app.store, clock=app.store.now, backoff=0.0, timeout=2.0)


def _spec(provider="fake", model="fake-1", **kw) -> ModelSpec:
    base = dict(provider=provider, model=model, quality=0.6, reasoning=0.5, speed=0.5,
                context_window=8192, local=True, supports_json=True)
    base.update(kw)
    return ModelSpec(**base)


# ----------------------------------------------------------------- correct JSON parsing
def test_parse_json_reply_accepts_fences_prose_and_rejects_junk():
    assert parse_json_reply('{"a": 1}') == {"a": 1}
    assert parse_json_reply("```json\n{\"a\": 2}\n```") == {"a": 2}
    assert parse_json_reply('Sure: {"a": 3} done') == {"a": 3}
    assert parse_json_reply("[1, 2]") == [1, 2]
    with pytest.raises(ProviderMalformedResponse):
        parse_json_reply("no json here")
    with pytest.raises(ProviderMalformedResponse):
        parse_json_reply("   ")


def test_validate_schema_checks_required_types_enum_and_bounds():
    schema = {"type": "object", "required": ["kind", "score"],
              "properties": {"kind": {"type": "string", "enum": ["a", "b"]},
                             "score": {"type": "number", "minimum": 0, "maximum": 1}},
              "additionalProperties": False}
    assert validate_schema({"kind": "a", "score": 0.5}, schema) == []
    problems = validate_schema({"kind": "c", "score": 2, "extra": 1}, schema)
    assert any("enum" in p for p in problems)
    assert any("maximum" in p for p in problems)
    assert any("unexpected property" in p for p in problems)
    assert any("required" in p for p in validate_schema({"kind": "a"}, schema))
    assert any("expected number" in p for p in
               validate_schema({"kind": "a", "score": "high"}, schema))


# ------------------------------------------------------------------------- routing
def test_deterministic_tasks_never_reach_a_model(gateway):
    backend = FakeBackend()
    gateway.register(_spec(), backend)
    result = gateway.generate(_req(), profile=TaskProfile.for_task("time"))
    assert result.routed == "deterministic" and backend.calls == 0
    assert "time" in DETERMINISTIC_TASKS


def test_selection_prefers_json_capability_when_required(gateway):
    plain = FakeBackend(name="plain", model="plain-1")
    structured = FakeBackend(name="structured", model="json-1")
    gateway.register(_spec("plain", "plain-1", supports_json=False, quality=0.9), plain)
    gateway.register(_spec("structured", "json-1", supports_json=True, quality=0.6), structured)
    selection = gateway.select(TaskProfile.for_task("extract", needs_json=True))
    assert selection is not None and selection.spec.model == "json-1"
    assert "json" in selection.reasons


def test_selection_respects_privacy_context_window_and_hardware(gateway):
    remote = FakeBackend(name="cloud", model="cloud-1", is_remote=True)
    local = FakeBackend(name="local", model="local-1") 
    gateway.register(_spec("cloud", "cloud-1", local=False, quality=0.99), remote)
    gateway.register(_spec("local", "local-1", local=True, min_ram_mb=10 ** 7), local)
    selection = gateway.select(TaskProfile.for_task("chat", privacy="local_only"))
    assert selection is None or selection.spec.local           # remote filtered
    selection = gateway.select(TaskProfile.for_task("chat", context_chars=400_000))
    assert selection is None or selection.spec.context_window >= 100_000


def test_telemetry_is_written_and_feeds_reliability(gateway):
    good = FakeBackend(name="good", model="m1")
    bad = FakeBackend(name="bad", model="m2", fail=ProviderUnavailable("down"))
    gateway.register(_spec("good", "m1", quality=0.5), good)
    gateway.register(_spec("bad", "m2", quality=0.9), bad)
    for _ in range(3):
        result = gateway.generate(_req())
        assert result.ok
    # 'bad' accumulates failures
    with gateway.store.write() as db:
        rows = db.execute("SELECT provider, model, outcome FROM model_calls ORDER BY id").fetchall()
    assert any(r["provider"] == "good" and r["outcome"] == "ok" for r in rows)
    metrics = gateway.metrics()
    # Each request tries the higher-quality backend twice (one retry), then falls back.
    by_model = {row["model"]: row for row in metrics["by_model"]}
    assert metrics["calls"] == 9 and metrics["telemetry"] is True
    assert by_model["good:m1"]["ok"] == 3 and by_model["good:m1"]["fallbacks"] == 3
    assert by_model["bad:m2"]["errors"] == 6
    assert result.provider == "good"


def test_successful_call_is_bounded_by_timeout_and_falls_back(gateway):
    slow = FakeBackend(name="slow", model="s1", delay=0.4)
    fast = FakeBackend(name="fast", model="f1", reply="from fast")
    gateway.register(_spec("slow", "s1", quality=0.9), slow)
    gateway.register(_spec("fast", "f1", quality=0.5), fast)
    result = gateway.generate(_req(), timeout=0.05)
    assert result.ok and result.text == "from fast"
    assert any(a["outcome"] == "timeout" for a in result.attempts)
    assert result.model == "f1"


def test_structured_output_validation_falls_back_then_reports_failure(gateway):
    liar = FakeBackend(name="liar", model="l1", reply="not json")
    honest = FakeBackend(name="honest", model="h1", reply='{"answer": "yes"}')
    gateway.register(_spec("liar", "l1", quality=0.9), liar)
    gateway.register(_spec("honest", "h1", quality=0.5), honest)
    schema = {"type": "object", "required": ["answer"],
              "properties": {"answer": {"type": "string"}}}
    result = gateway.complete_json(_req("extract"), schema=schema)
    assert result.ok and result.validated is True and result.value == {"answer": "yes"}
    assert any(a["outcome"] == "invalid_output" for a in result.attempts)

    liar_only = ModelGateway(gateway.store, clock=gateway.store.now, telemetry=False)
    liar_only.register(_spec("liar", "l1"), FakeBackend(name="liar", model="l1", reply="nope"))
    failed = liar_only.complete_json(_req("extract"), schema=schema)
    assert not failed.ok and failed.error.startswith("invalid_output")


def test_cancellation_stops_an_inflight_call(gateway):
    backend = FakeBackend(name="slow", model="s1", delay=0.3)
    gateway.register(_spec("slow", "s1"), backend, )
    box = {}

    def run():
        box["result"] = gateway.generate(_req(), cancel_token="tok-1")

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.05)
    assert gateway.cancel("tok-1") is True
    thread.join(3)
    assert not thread.is_alive()
    assert box["result"].error is not None
    assert any(a["outcome"] == "unavailable" for a in box["result"].attempts)
    assert gateway.cancel("tok-1") is False       # token is gone after the call


def test_no_registered_model_is_reported_not_invented(gateway):
    result = gateway.generate(_req(), profile=TaskProfile.for_task("plan"))
    assert result.routed == "none" and result.error == "no_model_available"
    assert gateway.health() == []


def test_health_and_metrics_expose_observed_state(gateway):
    gateway.register(_spec("good", "m1"), FakeBackend(name="good", model="m1"))
    assert gateway.generate(_req()).ok
    health = gateway.health()
    assert health[0]["available"] is True and health[0]["calls"] == 1
    assert 0.0 <= health[0]["success_rate"] <= 1.0


# ------------------------------------------------------------------ local discovery
class _OllamaServer:
    def __init__(self, models=("qwen2.5:3b", "llama3.2:1b")):
        self.models = models
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):  # noqa: N802
                if self.path != "/api/tags":
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps({"models": [{"name": m} for m in server.models]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_discovery_registers_real_local_models(gateway):
    with _OllamaServer() as server:
        found = gateway.discover_ollama(server.url, timeout=2)
    assert {s.model for s in found} == {"qwen2.5:3b", "llama3.2:1b"}
    assert gateway.discovery["error"] is None
    assert all(s.local for s in found)
    assert {s.model for s in gateway.specs} == {"qwen2.5:3b", "llama3.2:1b"}
    # a discovered model is selectable and reports its backend as available
    selection = gateway.select(TaskProfile.for_task("chat", privacy="local_only"))
    assert selection is not None and selection.spec.provider == "ollama"


def test_discovery_failure_is_recorded_and_returns_nothing(gateway):
    found = gateway.discover_ollama("http://127.0.0.1:9", timeout=0.2)
    assert found == [] and gateway.specs == []
    assert gateway.discovery["error"] is not None
    refused = gateway.discover_ollama("http://example.com", timeout=0.2)
    assert refused == [] and "loopback" in gateway.discovery["error"]


# --------------------------------------------------------------------- wiring
def test_build_gateway_wraps_the_configured_chain_and_is_optional(app_factory, settings_factory):
    app = app_factory()
    scripted = ScriptedProvider(["a", "b"])
    built = build_gateway(app.store, scripted, settings_factory())
    assert built is not None and [s.model for s in built.specs] == [scripted.model]
    assert build_gateway(app.store, None, settings_factory()) is None
    adapter = gateway_provider(built)
    response = adapter.generate(_req())
    assert response.text == "a" and response.provider == scripted.name


def test_gateway_respects_task_profile_from_kernel_purposes(gateway):
    gateway.register(_spec("m", "m1"), FakeBackend(name="m", model="m1", reply="x"))
    profile = TaskProfile.for_task("respond", context_chars=1200)
    assert profile.deterministic is False
    assert TaskProfile.for_task("status").deterministic is True
