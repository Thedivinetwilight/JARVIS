"""Loopback-only JSON HTTP API (standard library ``http.server``).

Security contract (single-user, local developer service; see docs/SECURITY.md):
- the server refuses to bind to non-loopback addresses (enforced in cli.py);
- every route except ``GET /health`` must carry ``Authorization: Bearer <token>``.
  Two token systems are accepted (consolidated from bbff):
  1. Legacy single static token in ``<JARVIS_HOME>/api_token`` (mode 0600) —
     maps to operator-equivalent access for backward compatibility.
  2. Scoped per-client tokens (``jvs_<id>.<body>``) via pairing — HMAC-digested,
     with expiry, revocation, and per-route scope enforcement.
  API access requires the same OS-level access as the database file itself.
  Loopback alone is not an access control: other local users and, on Android,
  other apps can connect to 127.0.0.1;
- ``Host`` must be a loopback name (defeats DNS-rebinding attacks);
- if an ``Origin`` header is present it must be a loopback origin (blocks
  cross-site requests from web pages the user happens to visit);
- POST bodies must be ``application/json`` (a cross-site "simple" request cannot
  send that content type without a CORS preflight, which this server never grants);
- request bodies are size-limited; responses are ``no-store``; request logging is
  disabled so URLs and bodies are not written to the console;
- model-proposed operations are never executed by ``/v1/ask``; they wait for
  ``POST /v1/operations/<id>/approve`` (which also requires the token).
There is no TLS: do not expose this service beyond the local machine.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from . import manifests
from .auth import AuthError
from .contracts import MemoryQuery, to_dict
from .manifests import manifests_dict
from .redact import redact_text
from .tools import ToolError, UnknownOperation

# --------------------------------------------------------------------------------------
# Route authorisation table: path -> required scope. Public routes carry no token.
# A scope that is absent from a client's manifest is refused with 403, so authentication
# alone grants nothing beyond the scopes that were paired.
# --------------------------------------------------------------------------------------
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("GET", "/health"),
    ("GET", "/"),                     # redirects to the dashboard shell
    ("GET", "/ui"),                   # static shell only; it renders no data without a token
    ("GET", "/ui/"),
    ("GET", "/ui/app.js"),
    ("GET", "/ui/styles.css"),
    ("GET", "/ui/favicon.svg"),
    ("POST", "/v1/pairing"),          # a device redeems a single-use code; throttled in auth.py
})

#: Fixed asset map for the owner dashboard. A whitelist (not a path join) is what makes directory
#: traversal impossible: a request for anything else is simply not public and needs a token.
UI_ROOT = Path(__file__).resolve().parent / "ui"
UI_ASSETS: dict[str, tuple[str, str]] = {
    "/ui": ("index.html", "text/html; charset=utf-8"),
    "/ui/": ("index.html", "text/html; charset=utf-8"),
    "/ui/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/ui/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/ui/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
UI_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
          "connect-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'")

_GET_SCOPES: dict[str, str] = {
    "/v1/status": manifests.SCOPE_STATUS_READ,
    "/v1/state": manifests.SCOPE_STATUS_READ,
    "/v1/capabilities": manifests.SCOPE_STATUS_READ,
    "/v1/diagnostics": manifests.SCOPE_STATUS_READ,
    "/v1/manifests": manifests.SCOPE_MANIFESTS_READ,
    "/v1/projects": manifests.SCOPE_TASKS_READ,
    "/v1/tasks": manifests.SCOPE_TASKS_READ,
    "/v1/goals": manifests.SCOPE_GOALS_READ,
    "/v1/operations": manifests.SCOPE_OPERATIONS_READ,
    "/v1/events": manifests.SCOPE_AUDIT_READ,
    "/v1/memory/search": manifests.SCOPE_MEMORY_READ,
    "/v1/reminders": manifests.SCOPE_REMINDERS_READ,
    "/v1/reminders/due": manifests.SCOPE_REMINDERS_READ,
    "/v1/reminders/inbox": manifests.SCOPE_REMINDERS_RECEIVE,
    "/v1/plans": manifests.SCOPE_PLANS_READ,
    "/v1/objectives": manifests.SCOPE_PLANS_READ,
    "/v1/schedules": manifests.SCOPE_PLANS_READ,
    "/v1/clients": manifests.SCOPE_CLIENTS_READ,
    "/v1/audio/capabilities": manifests.SCOPE_AUDIO_CAPTURE,
    "/v1/models": manifests.SCOPE_STATUS_READ,
    "/v1/pipeline/runs": manifests.SCOPE_STATUS_READ,
    "/v1/memory/items": manifests.SCOPE_MEMORY_READ,
    "/v1/memory/brief": manifests.SCOPE_MEMORY_READ,
    "/v1/memory/stats": manifests.SCOPE_MEMORY_READ,
    "/v1/research": manifests.SCOPE_STATUS_READ,
    "/v1/computer/env": manifests.SCOPE_STATUS_READ,
    "/v1/vision/observations": manifests.SCOPE_STATUS_READ,
    "/v1/vision/backends": manifests.SCOPE_STATUS_READ,
    "/v1/voice/status": manifests.SCOPE_STATUS_READ,
    "/v1/runtime/status": manifests.SCOPE_STATUS_READ,
    "/v1/monitors": manifests.SCOPE_STATUS_READ,
    "/v1/attention": manifests.SCOPE_STATUS_READ,
    "/v1/events/observations": manifests.SCOPE_AUDIT_READ,
    "/v1/events/stats": manifests.SCOPE_AUDIT_READ,
    "/v1/notifications": manifests.SCOPE_REMINDERS_READ,
    "/v1/notifications/inventory": manifests.SCOPE_REMINDERS_READ,
    "/v1/computer/sessions": manifests.SCOPE_STATUS_READ,
}

_GET_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"/v1/cycles/[A-Za-z0-9_]{1,80}", manifests.SCOPE_STATUS_READ),
    (r"/v1/plans/[A-Za-z0-9_]{1,80}", manifests.SCOPE_PLANS_READ),
    (r"/v1/objectives/[A-Za-z0-9_]{1,80}", manifests.SCOPE_PLANS_READ),
    (r"/v1/schedules/[A-Za-z0-9_]{1,80}", manifests.SCOPE_PLANS_READ),
    (r"/v1/audio/sessions/[A-Za-z0-9_]{1,80}", manifests.SCOPE_AUDIO_CAPTURE),
    (r"/v1/pipeline/runs/[A-Za-z0-9_]{1,80}", manifests.SCOPE_STATUS_READ),
    (r"/v1/memory/items/\d{1,12}", manifests.SCOPE_MEMORY_READ),
    (r"/v1/memory/items/\d{1,12}/related", manifests.SCOPE_MEMORY_READ),
    (r"/v1/research/[A-Za-z0-9_-]{1,80}", manifests.SCOPE_STATUS_READ),
    (r"/v1/computer/sessions/[A-Za-z0-9_-]{1,80}", manifests.SCOPE_STATUS_READ),
    (r"/v1/vision/observations/[A-Za-z0-9_-]{1,80}", manifests.SCOPE_STATUS_READ),
    (r"/v1/notifications/[A-Za-z0-9_-]{1,80}", manifests.SCOPE_REMINDERS_READ),
)

_POST_SCOPES: dict[str, str] = {
    "/v1/ask": manifests.SCOPE_CONVERSE,
    "/v1/reminders": manifests.SCOPE_REMINDERS_WRITE,
    "/v1/plans": manifests.SCOPE_PLANS_WRITE,
    "/v1/objectives": manifests.SCOPE_PLANS_WRITE,
    "/v1/schedules": manifests.SCOPE_PLANS_WRITE,
    "/v1/schedules/tick": manifests.SCOPE_PLANS_WRITE,
    "/v1/audio/sessions": manifests.SCOPE_AUDIO_CAPTURE,
    "/v1/clients/pairing": manifests.SCOPE_CLIENTS_PAIR,
    "/v1/pipeline": manifests.SCOPE_CONVERSE,
    "/v1/memory/consolidate": manifests.SCOPE_MEMORY_WRITE,
    "/v1/memory/forget": manifests.SCOPE_MEMORY_WRITE,
    "/v1/research": manifests.SCOPE_CONVERSE,
    "/v1/computer/run": manifests.SCOPE_PLANS_WRITE,
    "/v1/vision/ocr": manifests.SCOPE_MEMORY_WRITE,
    "/v1/voice/speak": manifests.SCOPE_CONVERSE,
    "/v1/runtime/tick": manifests.SCOPE_PLANS_WRITE,
    "/v1/runtime/start": manifests.SCOPE_PLANS_WRITE,
    "/v1/runtime/stop": manifests.SCOPE_PLANS_WRITE,
    "/v1/monitors": manifests.SCOPE_PLANS_WRITE,
    "/v1/attention": manifests.SCOPE_PLANS_WRITE,
    "/v1/notifications/deliver": manifests.SCOPE_REMINDERS_WRITE,
}

_POST_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"/v1/operations/\d{1,12}/(approve|deny)", manifests.SCOPE_OPERATIONS_WRITE),
    (r"/v1/reminders/inbox/[A-Za-z0-9_]{1,80}/ack", manifests.SCOPE_REMINDERS_WRITE),
    (r"/v1/plans/[A-Za-z0-9_]{1,80}/execute", manifests.SCOPE_PLANS_WRITE),
    (r"/v1/objectives/[A-Za-z0-9_]{1,80}/(cancel|resume)", manifests.SCOPE_PLANS_WRITE),
    (r"/v1/schedules/[A-Za-z0-9_]{1,80}/(pause|resume|cancel|run-now)", manifests.SCOPE_PLANS_WRITE),
    (r"/v1/audio/sessions/[A-Za-z0-9_]{1,80}/(audio|end)", manifests.SCOPE_AUDIO_CAPTURE),
    (r"/v1/clients/[A-Za-z0-9_]{1,80}/revoke", manifests.SCOPE_CLIENTS_REVOKE),
    (r"/v1/notifications/[A-Za-z0-9_-]{1,80}/ack", manifests.SCOPE_REMINDERS_WRITE),
)


class JarvisHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server sized for the dashboard's parallel fetches.

    The stdlib default listen backlog is 5. On a real machine a burst of six simultaneous
    connections was refused by the kernel ("Connection refused") while the service was healthy
    (Mission 014 soak, twice in 90 minutes, both in the same second as a 5-request burst). The
    socket still binds loopback only: this changes how many connections the kernel queues, not who
    is allowed to connect.
    """

    daemon_threads = True
    request_queue_size = 64


def required_scope(method: str, path: str) -> str | None:
    """The scope a route needs, or ``None`` for a public route. Unknown routes need the
    strictest read scope so that probing cannot reveal which paths exist."""
    if (method, path) in PUBLIC_ROUTES:
        return None
    table, patterns = ((_GET_SCOPES, _GET_PATTERNS) if method == "GET" else (_POST_SCOPES, _POST_PATTERNS))
    if path in table:
        return table[path]
    for pattern, scope in patterns:
        if re.fullmatch(pattern, path):
            return scope
    return manifests.SCOPE_STATUS_READ

if TYPE_CHECKING:  # pragma: no cover
    from .core import Jarvis

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
MAX_BODY = 16384
TOKEN_FILE_NAME = "api_token"
MIN_TOKEN_CHARS = 32


def read_api_token(home: Path) -> str | None:
    """The existing local API token, if any (never creates one)."""
    try:
        token = (Path(home) / TOKEN_FILE_NAME).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token if len(token) >= MIN_TOKEN_CHARS else None


def load_or_create_token(home: Path) -> tuple[str, Path]:
    """Return ``(token, path)``, creating a random token readable only by this OS user."""
    path = Path(home) / TOKEN_FILE_NAME
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = ""
    if len(token) < MIN_TOKEN_CHARS:
        token = secrets.token_urlsafe(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)  # also tightens a pre-existing file (best effort on non-POSIX systems)
    except OSError:
        pass
    return token, path


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):
        return value[: value.find("]") + 1] if "]" in value else value
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def make_handler(app: "Jarvis", *, token: str):
    if not isinstance(token, str) or len(token) < 16:
        raise ValueError("make_handler requires the local API token")
    expected = token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = f"JARVIS/{__version__}"

        def log_message(self, fmt, *args):  # noqa: D401 - avoid logging potentially sensitive URLs
            return

        def _send(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(payload, ensure_ascii=False, default=str).encode()
            # A client that disconnects mid-response is not a fault: there is nobody to answer.
            # The traceback it used to print (Mission 013 R6, reproduced in Mission 014) made a
            # normal disconnect look like a server error in the log.
            try:
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(raw)
            except ConnectionError:
                self.close_connection = True

        def _send_bytes(self, status: int, raw: bytes, content_type: str,
                        headers: dict[str, str] | None = None) -> None:
            try:
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(raw)
            except ConnectionError:
                self.close_connection = True

        def _serve_ui(self, path: str) -> bool:
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/ui")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return True
            asset = UI_ASSETS.get(path)
            if asset is None:
                return False
            name, content_type = asset
            try:
                raw = (UI_ROOT / name).read_bytes()
            except OSError:
                self._send(500, {"error": "ui_asset_missing"})
                return True
            self._send_bytes(200, raw, content_type, {
                "Content-Security-Policy": UI_CSP,
                "X-Frame-Options": "SAMEORIGIN",
                "Referrer-Policy": "no-referrer",
            })
            return True

        def _trusted_proxy_host(self, host: str) -> bool:
            """True for a Host explicitly allowed by JARVIS_TRUSTED_HOST_SUFFIXES.

            Off by default: the server is loopback-only. This exists so the owner can front the
            dashboard with a reverse proxy they control (for example a per-session preview URL)
            without weakening the loopback default or accepting arbitrary Host headers.
            """
            suffixes = tuple(getattr(app.settings, "trusted_host_suffixes", ()) or ())
            if not suffixes:
                return False
            bare = host.split(":")[0].strip("[]").lower()
            return any(bare.endswith(suffix.lower()) and len(bare) > len(suffix)
                       for suffix in suffixes)

        def _origin_ok(self) -> bool:
            host = _host_only(self.headers.get("Host", ""))
            allowed = host in LOOPBACK_HOSTS or self._trusted_proxy_host(host)
            if not allowed:
                self._send(403, {"error": "forbidden_host"})
                return False
            origin = self.headers.get("Origin")
            if origin is not None:
                parsed = urllib.parse.urlparse(origin)
                origin_host = (parsed.hostname or "")
                same_site = origin_host in LOOPBACK_HOSTS - {"[::1]"} or self._trusted_proxy_host(origin_host)
                if parsed.scheme not in {"http", "https"} or not same_site:
                    self._send(403, {"error": "forbidden_origin"})
                    return False
            return True

        def _authenticate(self) -> Any | None:
            """Return the authenticated Client, or None if unauthenticated.

            Accepts both the legacy static token (operator-equivalent) and
            scoped per-client tokens (jvs_...).
            """
            scheme, _, supplied = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer":
                return None
            supplied = supplied.strip()
            # Legacy static token
            if hmac.compare_digest(supplied.encode(), expected):
                return "operator"
            # Scoped client token
            try:
                return app.auth.authenticate(supplied)
            except AuthError:
                return None

        def _authorised(self, method: str, path: str) -> bool:
            """Host/Origin checks first (403), then the bearer token (401), then the scope (403).

            Public routes (``GET /health`` and pairing redemption) skip the token check but
            never the Host/Origin check.
            """
            if not self._origin_ok():
                return False
            if (method, path) in PUBLIC_ROUTES:
                self._client = None
                return True
            client = self._authenticate()
            if client is None:
                self._send(401, {"error": "unauthorized"}, {"WWW-Authenticate": 'Bearer realm="jarvis"'})
                return False
            self._client = client
            if client == "operator":          # legacy static token == operator
                return True
            scope = required_scope(method, path)
            if scope is not None and not client.has_scope(scope):
                self._send(403, {"error": "scope_denied", "scope": scope})
                return False
            return True

        def _read_json(self) -> Any:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._send(415, {"error": "content_type_must_be_application_json"})
                return None
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send(400, {"error": "invalid_content_length"})
                return None
            if not 0 < length <= MAX_BODY:
                self._send(413, {"error": "body_size_invalid"})
                return None
            try:
                return json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send(400, {"error": "invalid_json"})
                return None

        def do_GET(self):  # noqa: N802
            url = urllib.parse.urlparse(self.path)
            if not self._authorised("GET", url.path):
                return
            query = urllib.parse.parse_qs(url.query)
            path = url.path
            try:
                if self._serve_ui(path):
                    return
                if path == "/v1/diagnostics":
                    from .diagnostics import diagnose

                    return self._send(200, diagnose(app))
                if path == "/health":
                    return self._send(200, {"ok": True, "version": __version__, "mode": "local"})
                if path == "/v1/status":
                    return self._send(200, app.store.status())
                if path == "/v1/projects":
                    return self._send(200, app.store.list_projects())
                if path == "/v1/tasks":
                    return self._send(200, app.store.list_tasks())
                if path == "/v1/state":
                    return self._send(200, app.state())
                if path == "/v1/goals":
                    return self._send(200, [app.store.goals.progress(g["id"])
                                            for g in app.store.goals.list_goals(("active", "proposed"))])
                if path == "/v1/capabilities":
                    return self._send(200, app.capabilities())
                if path == "/v1/manifests":
                    return self._send(200, manifests_dict())
                if path == "/v1/operations":
                    status = (query.get("status") or [None])[0]
                    return self._send(200, app.store.operations.list(status=status, limit=100))
                if path == "/v1/events":
                    limit = int((query.get("limit") or ["50"])[0])
                    return self._send(200, app.store.events.recent(limit, include_sensitive=False))
                if path == "/v1/memory/search":
                    text = (query.get("q") or [""])[0]
                    if not text.strip():
                        return self._send(400, {"error": "q_required"})
                    return self._send(200, [to_dict(h) for h in app.store.memory.search(MemoryQuery(text=text[:500]))])
                if path == "/v1/reminders":
                    return self._send(200, [r.to_dict() for r in app.reminders.list_all()])
                if path == "/v1/reminders/due":
                    return self._send(200, [r.to_dict() for r in app.reminders.list_due()])
                if path == "/v1/reminders/inbox":
                    client = getattr(self, "_client", None)
                    client_id = client.id if client and client != "operator" else (query.get("client_id") or [""])[0]
                    if not client_id:
                        return self._send(400, {"error": "client_id_required"})
                    return self._send(200, [e.to_dict() for e in app.reminders.poll_inbox(client_id)])
                if path == "/v1/plans":
                    status = (query.get("status") or [None])[0]
                    return self._send(200, [p.to_dict() for p in app.plans.list_plans(status=status)])
                if path == "/v1/objectives":
                    status = (query.get("status") or [None])[0]
                    outcome = (query.get("outcome") or [None])[0]
                    return self._send(200, app.objectives.list(status=status, outcome=outcome))
                if path == "/v1/schedules":
                    status = (query.get("status") or [None])[0]
                    return self._send(200, [s.to_dict() for s in app.scheduler.schedules.list(status=status)])
                if path == "/v1/clients":
                    return self._send(200, [c.to_dict() for c in app.auth.list_clients()])
                if path == "/v1/audio/capabilities":
                    from .voice_io import summarise_voice

                    inventory = summarise_voice(app.settings)
                    return self._send(200, {
                        "asr": inventory["components"]["recognition"]["available"],
                        "tts": inventory["components"]["synthesis"]["available"],
                        "microphone": inventory["components"]["microphone"]["available"],
                        "engines": inventory.get("engines", {}),
                        "adapter": inventory["components"]["recognition"]["name"],
                        "reason": inventory.get("reason", ""),
                        "note": "local adapters only; nothing is uploaded",
                    })
                if path == "/v1/models":
                    gateway = getattr(app, "gateway", None)
                    if gateway is None:
                        return self._send(200, {"models": [], "metrics": {"telemetry": False},
                                                "reason": "no model provider is configured"})
                    return self._send(200, {"models": gateway.health(), "metrics": gateway.metrics(),
                                            "discovery": gateway.discovery})
                if path == "/v1/pipeline/runs":
                    limit = int((query.get("limit") or ["20"])[0])
                    session_id = (query.get("session") or [None])[0]
                    return self._send(200, app.pipeline.runs(session_id=session_id, limit=limit))
                if path == "/v1/memory/items":
                    kind = (query.get("kind") or [None])[0]
                    status = (query.get("status") or ["active"])[0]
                    limit = int((query.get("limit") or ["50"])[0])
                    items = app.store.memory.list(status=status, limit=min(limit, 200))
                    if kind:
                        items = [item for item in items if item["kind"] == kind]
                    return self._send(200, items)
                if path == "/v1/memory/brief":
                    project = (query.get("project") or [None])[0]
                    return self._send(200, app.recall.brief(
                        project_id=int(project) if project else None))
                if path == "/v1/memory/stats":
                    return self._send(200, app.recall.stats())
                if path == "/v1/runtime/status":
                    return self._send(200, app.runtime.status())
                if path == "/v1/monitors":
                    return self._send(200, app.monitors.configuration())
                if path == "/v1/attention":
                    from .attention import describe_attention

                    return self._send(200, describe_attention(app.store))
                if path == "/v1/events/observations":
                    limit = int((query.get("limit") or ["50"])[0])
                    return self._send(200, app.events_intel.observations(
                        limit=limit, entity=(query.get("entity") or [None])[0],
                        status=(query.get("status") or [None])[0]))
                if path == "/v1/events/stats":
                    return self._send(200, app.events_intel.stats())
                if path == "/v1/notifications":
                    limit = int((query.get("limit") or ["50"])[0])
                    return self._send(200, app.notifications.list(
                        status=(query.get("status") or [None])[0], limit=limit,
                        min_priority=(query.get("priority") or [None])[0]))
                if path == "/v1/notifications/inventory":
                    return self._send(200, app.notifications.inventory())
                match = re.fullmatch(r"/v1/notifications/([A-Za-z0-9_-]{1,80})", path)
                if match:
                    item = app.notifications.get(match.group(1))
                    if item is None:
                        return self._send(404, {"error": "notification_not_found"})
                    return self._send(200, item)
                if path == "/v1/voice/status":
                    return self._send(200, app.voice_backends)
                if path == "/v1/vision/backends":
                    return self._send(200, app.perception.backends())
                if path == "/v1/vision/observations":
                    return self._send(200, app.perception.observations(limit=50))
                match = re.fullmatch(r"/v1/vision/observations/([A-Za-z0-9_-]{1,80})", path)
                if match:
                    try:
                        return self._send(200, app.perception.observation(match.group(1)))
                    except KeyError:
                        return self._send(404, {"error": "observation_not_found"})
                if path == "/v1/computer/env":
                    return self._send(200, app.computer.environment().as_dict())
                if path == "/v1/computer/sessions":
                    return self._send(200, app.computer.sessions(limit=50))
                match = re.fullmatch(r"/v1/computer/sessions/([A-Za-z0-9_-]{1,80})", path)
                if match:
                    try:
                        return self._send(200, app.computer.observations(match.group(1)))
                    except KeyError:
                        return self._send(404, {"error": "computer_session_not_found"})
                if path == "/v1/research":
                    return self._send(200, app.research.list(limit=50))
                match = re.fullmatch(r"/v1/research/([A-Za-z0-9_-]{1,80})", path)
                if match:
                    try:
                        return self._send(200, app.research.show(match.group(1)))
                    except Exception:
                        return self._send(404, {"error": "research_session_not_found"})
                match = re.fullmatch(r"/v1/memory/items/(\d{1,12})/related", path)
                if match:
                    return self._send(200, app.recall.related(int(match.group(1))))
                match = re.fullmatch(r"/v1/memory/items/(\d{1,12})", path)
                if match:
                    try:
                        return self._send(200, app.recall.inspect(int(match.group(1))))
                    except Exception:
                        return self._send(404, {"error": "memory_not_found"})
                match = re.fullmatch(r"/v1/pipeline/runs/([A-Za-z0-9_]{1,80})", path)
                if match:
                    runs = app.pipeline.runs(limit=200)
                    found = [r for r in runs if r["run_id"] == match.group(1)]
                    if not found:
                        return self._send(404, {"error": "not_found"})
                    return self._send(200, found[0])
                match = re.fullmatch(r"/v1/cycles/([A-Za-z0-9_]{1,80})", path)
                if match:
                    cycle = app.store.cycle(match.group(1))
                    if not cycle:
                        return self._send(404, {"error": "not_found"})
                    return self._send(200, {"cycle": cycle, "events": [
                        {k: e[k] for k in ("id", "ts", "kind", "actor", "target", "decision", "operation_id",
                                           "memory_id", "task_id", "goal_id")}
                        for e in app.store.events.for_cycle(match.group(1))]})
                match = re.fullmatch(r"/v1/plans/([A-Za-z0-9_]{1,80})", path)
                if match:
                    try:
                        return self._send(200, app.plans.get_plan(match.group(1)).to_dict())
                    except Exception:
                        return self._send(404, {"error": "plan_not_found"})
                match = re.fullmatch(r"/v1/schedules/([A-Za-z0-9_]{1,80})", path)
                if match:
                    try:
                        schedule = app.scheduler.schedules.get(match.group(1))
                    except Exception:
                        return self._send(404, {"error": "schedule_not_found"})
                    objectives = [o for o in app.objectives.list(limit=50)
                                  if o.get("schedule_id") == schedule.id]
                    return self._send(200, {"schedule": schedule.to_dict(), "objectives": objectives})
                match = re.fullmatch(r"/v1/objectives/([A-Za-z0-9_]{1,80})", path)
                if match:
                    try:
                        return self._send(200, app.objectives.view(match.group(1)))
                    except LookupError:
                        return self._send(404, {"error": "objective_not_found"})
                match = re.fullmatch(r"/v1/audio/sessions/([A-Za-z0-9_]{1,80})", path)
                if match:
                    session = app.audio.get_session(match.group(1))
                    if not session:
                        return self._send(404, {"error": "session_not_found"})
                    return self._send(200, session.to_dict())
                return self._send(404, {"error": "not_found"})
            except ValueError as exc:
                return self._send(400, {"error": "bad_request", "detail": redact_text(str(exc))[:200]})
            except Exception as exc:  # noqa: BLE001
                return self._send(500, {"error": "internal_error", "type": type(exc).__name__})

        def do_POST(self):  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if not self._authorised("POST", path):
                return
            approve = re.fullmatch(r"/v1/operations/(\d{1,12})/(approve|deny)", path)
            ack_rem = re.fullmatch(r"/v1/reminders/inbox/([A-Za-z0-9_]{1,80})/ack", path)
            exec_plan = re.fullmatch(r"/v1/plans/([A-Za-z0-9_]{1,80})/execute", path)
            audio_end = re.fullmatch(r"/v1/audio/sessions/([A-Za-z0-9_]{1,80})/end", path)
            audio_chunk = re.fullmatch(r"/v1/audio/sessions/([A-Za-z0-9_]{1,80})/audio", path)
            revoke = re.fullmatch(r"/v1/clients/([A-Za-z0-9_]{1,80})/revoke", path)
            objective_action = re.fullmatch(
                r"/v1/objectives/([A-Za-z0-9_]{1,80})/(cancel|resume)", path)
            schedule_action = re.fullmatch(
                r"/v1/schedules/([A-Za-z0-9_]{1,80})/(pause|resume|cancel|run-now)", path)
            known = {"/v1/ask", "/v1/pairing", "/v1/reminders", "/v1/plans", "/v1/audio/sessions",
                     "/v1/clients/pairing", "/v1/objectives", "/v1/schedules",
                     "/v1/schedules/tick", "/v1/pipeline", "/v1/memory/consolidate",
                     "/v1/memory/forget", "/v1/research", "/v1/computer/run",
                     "/v1/vision/ocr", "/v1/voice/speak", "/v1/runtime/tick",
                     "/v1/runtime/start", "/v1/runtime/stop", "/v1/monitors",
                     "/v1/attention", "/v1/notifications/deliver"}
            notification_ack = re.fullmatch(
                r"/v1/notifications/([A-Za-z0-9_-]{1,80})/ack", path)
            if path not in known and not approve and not ack_rem and not exec_plan \
                    and not audio_end and not audio_chunk and not revoke and not objective_action \
                    and not schedule_action and not notification_ack:
                return self._send(404, {"error": "not_found"})
            data = self._read_json()
            if data is None:
                return
            try:
                if approve:
                    op_id = int(approve.group(1))
                    outcome = (app.tools.approve(op_id, approved_by="user:api") if approve.group(2) == "approve"
                               else app.tools.deny(op_id))
                    return self._send(200, to_dict(outcome))
                if path == "/v1/clients/pairing":
                    if not isinstance(data, dict):
                        return self._send(400, {"error": "invalid_body"})
                    try:
                        issued = app.auth.create_pairing_code(
                            label_hint=str(data.get("label") or "device")[:80],
                            platform=str(data.get("platform") or "unknown")[:40],
                            scopes=data.get("scopes"),
                            ttl_minutes=int(data.get("ttl_minutes") or 10))
                    except ValueError as exc:
                        return self._send(400, {"error": "invalid_scopes", "detail": str(exc)[:200]})
                    return self._send(201, issued)
                if path == "/v1/pairing":
                    code = data.get("code", "") if isinstance(data, dict) else ""
                    try:
                        client, token = app.auth.redeem_pairing_code(code)
                    except AuthError as exc:
                        return self._send(401, {"error": exc.code, "detail": str(exc)})
                    return self._send(200, {"client": client.to_dict(), "token": token})
                if path == "/v1/reminders":
                    if not isinstance(data, dict) or not data.get("title") or not data.get("due_at"):
                        return self._send(400, {"error": "title_and_due_at_required"})
                    reminder = app.reminders.create(
                        title=data["title"], due_at=data["due_at"],
                        notes=data.get("notes", ""),
                        created_by="api",
                        delivery_client_id=data.get("delivery_client_id"))
                    return self._send(201, reminder.to_dict())
                if ack_rem:
                    event = app.reminders.acknowledge(ack_rem.group(1))
                    return self._send(200, event.to_dict())
                if path == "/v1/schedules":
                    if not isinstance(data, dict) or not isinstance(data.get("request"), str) \
                            or not data["request"].strip():
                        return self._send(400, {"error": "request_required"})
                    try:
                        schedule = app.scheduler.schedules.create(
                            data["request"],
                            cadence=str(data.get("cadence") or "once"),
                            first_run_at=data.get("first_run_at"),
                            priority=int(data.get("priority", 3)),
                            deadline_minutes=(int(data["deadline_minutes"])
                                              if data.get("deadline_minutes") is not None else None),
                            budget_seconds=float(data.get("budget_seconds", 120)),
                            max_runs=(int(data["max_runs"]) if data.get("max_runs") is not None
                                      else None))
                    except ValueError as exc:
                        return self._send(400, {"error": "invalid_schedule",
                                                 "detail": redact_text(str(exc))[:200]})
                    return self._send(201, schedule.to_dict())
                if path == "/v1/schedules/tick":
                    return self._send(200, app.scheduler.tick())
                if schedule_action:
                    from .scheduler import ScheduleError
                    schedule_id, verb = schedule_action.group(1), schedule_action.group(2)
                    try:
                        if verb == "run-now":
                            schedule = app.scheduler.schedules.get(schedule_id)
                            with app.store.write() as db:
                                db.execute("UPDATE objective_schedules SET next_run_at = ? WHERE id = ?",
                                           (app.store.now().isoformat(), schedule_id))
                            return self._send(200, app.scheduler.tick(limit=1))
                        schedule = (app.scheduler.schedules.pause(schedule_id) if verb == "pause"
                                    else app.scheduler.schedules.resume(schedule_id) if verb == "resume"
                                    else app.scheduler.schedules.cancel(schedule_id))
                    except ScheduleError as exc:
                        return self._send(404, {"error": "schedule_not_found",
                                                 "detail": redact_text(str(exc))[:200]})
                    return self._send(200, schedule.to_dict())
                if notification_ack:
                    try:
                        return self._send(200, app.notifications.acknowledge(
                            notification_ack.group(1), by="user:api"))
                    except KeyError:
                        return self._send(404, {"error": "notification_not_found"})
                if path == "/v1/notifications/deliver":
                    return self._send(200, app.notifications.deliver_pending())
                if path == "/v1/runtime/tick":
                    return self._send(200, app.runtime.tick())
                if path == "/v1/runtime/start":
                    return self._send(200, app.runtime.start())
                if path == "/v1/runtime/stop":
                    return self._send(200, app.runtime.stop(reason="api request"))
                if path == "/v1/monitors":
                    if not isinstance(data, dict) or not str(data.get("name") or "").strip():
                        return self._send(400, {"error": "name_required"})
                    name = str(data["name"])[:60]
                    try:
                        if data.get("interval_seconds") is not None:
                            return self._send(200, app.monitors.set_interval(
                                name, int(data["interval_seconds"])))
                        return self._send(200, app.monitors.set_enabled(
                            name, bool(data.get("enabled", True))))
                    except KeyError:
                        return self._send(404, {"error": "monitor_not_found"})
                if path == "/v1/attention":
                    if not isinstance(data, dict):
                        return self._send(400, {"error": "invalid_body"})
                    changes = {k: v for k, v in data.items() if k in {
                        "quiet_hours", "interrupt_from", "hourly_budget", "voice_channel",
                        "dry_run", "muted_kinds", "muted_sources", "batch_window_seconds"}}
                    if not changes:
                        return self._send(400, {"error": "nothing_to_change"})
                    try:
                        return self._send(200, app.attention.update(**changes).to_dict())
                    except ValueError as exc:
                        return self._send(422, {"error": "invalid_preference",
                                                "detail": redact_text(str(exc))[:200]})
                if path == "/v1/voice/speak":
                    if not isinstance(data, dict) or not str(data.get("text") or "").strip():
                        return self._send(400, {"error": "text_required"})
                    from .voice_io import EspeakTTS, PiperTTS, TermuxTTS, VoiceUnavailable, speakable

                    tts = next((candidate for candidate in (
                        EspeakTTS(cache_dir=app.settings.home / "voice_cache"), PiperTTS(),
                        TermuxTTS()) if candidate.available()[0]), None)
                    if tts is None:
                        return self._send(422, {"error": "no_local_synthesiser",
                                                "detail": "install espeak-ng, piper or Termux:API"})
                    try:
                        speech = tts.synthesize(speakable(str(data["text"])[:800]))
                    except VoiceUnavailable as exc:
                        return self._send(422, {"error": "synthesis_failed",
                                                "detail": redact_text(str(exc))[:300]})
                    return self._send(201, speech.as_dict())
                if path == "/v1/vision/ocr":
                    if not isinstance(data, dict) or not str(data.get("path") or "").strip():
                        return self._send(400, {"error": "path_required"})
                    try:
                        observation = app.perception.ocr_image(str(data["path"])[:300])
                    except Exception as exc:  # noqa: BLE001 - unavailability is a real answer
                        return self._send(422, {"error": "ocr_unavailable",
                                                "detail": redact_text(str(exc))[:300]})
                    return self._send(201, observation)
                if path == "/v1/computer/run":
                    if not isinstance(data, dict) or not str(data.get("request") or "").strip():
                        return self._send(400, {"error": "request_required"})
                    report = app.computer.execute(str(data["request"])[:500])
                    return self._send(201 if report["status"] != "refused" else 200, report)
                if path == "/v1/research":
                    if not isinstance(data, dict) or not str(data.get("question") or "").strip():
                        return self._send(400, {"error": "question_required"})
                    report = app.research.answer(
                        str(data["question"])[:500],
                        max_sources=(int(data["max_sources"]) if data.get("max_sources") is not None
                                     else None))
                    return self._send(201, report.as_dict())
                if path == "/v1/memory/consolidate":
                    if not isinstance(data, dict):
                        return self._send(400, {"error": "body_required"})
                    project = data.get("project_id")
                    report = app.recall.consolidate(
                        project_id=int(project) if project is not None else None,
                        dry_run=bool(data.get("dry_run", False)))
                    return self._send(200, report)
                if path == "/v1/memory/forget":
                    if not isinstance(data, dict) or not isinstance(data.get("memory_id"), int):
                        return self._send(400, {"error": "memory_id_required"})
                    if not isinstance(data.get("reason"), str) or not data["reason"].strip():
                        return self._send(400, {"error": "reason_required",
                                                "detail": "irreversible erasure needs a recorded reason"})
                    try:
                        report = app.recall.forget(int(data["memory_id"]),
                                                   reason=data["reason"][:200])
                    except Exception as exc:
                        return self._send(404, {"error": "memory_not_found",
                                                "detail": type(exc).__name__})
                    return self._send(200, report)
                if path == "/v1/pipeline":
                    if not isinstance(data, dict) or not isinstance(data.get("message"), str) \
                            or not data["message"].strip():
                        return self._send(400, {"error": "message_required"})
                    try:
                        result = app.pipeline.handle(
                            data["message"], channel="api",
                            session_id=data.get("session_id") if isinstance(data.get("session_id"), str) else None,
                            use_model=bool(data.get("use_model", True)))
                    except ValueError as exc:
                        return self._send(400, {"error": "invalid_request", "detail": str(exc)[:200]})
                    return self._send(201, result.as_dict())
                if path == "/v1/objectives":
                    if not isinstance(data, dict) or not isinstance(data.get("request"), str) \
                            or not data["request"].strip():
                        return self._send(400, {"error": "request_required"})
                    try:
                        kwargs = {}
                        if data.get("budget_seconds") is not None:
                            kwargs["budget_seconds"] = float(data["budget_seconds"])
                        if data.get("priority") is not None:
                            kwargs["priority"] = int(data["priority"])
                        if isinstance(data.get("deadline"), str):
                            kwargs["deadline"] = data["deadline"][:80]
                        if data.get("execute", True):
                            view = app.objectives.submit(data["request"], **kwargs)
                        else:
                            record = app.objectives.create(data["request"], **kwargs)
                            view = app.objectives.view(record.id)
                    except ValueError as exc:
                        return self._send(400, {"error": "invalid_objective", "detail": str(exc)[:200]})
                    return self._send(201, view)
                if objective_action:
                    objective_id, action = objective_action.group(1), objective_action.group(2)
                    try:
                        view = (app.objectives.cancel(objective_id) if action == "cancel"
                                else app.objectives.resume(objective_id))
                    except LookupError:
                        return self._send(404, {"error": "objective_not_found"})
                    return self._send(200, view)
                if path == "/v1/plans":
                    if not isinstance(data, dict) or not data.get("steps"):
                        return self._send(400, {"error": "steps_required"})
                    plan = app.plans.create_plan(
                        title=data.get("title", "Untitled plan"),
                        steps=data["steps"], goal_id=data.get("goal_id"))
                    return self._send(201, plan.to_dict())
                if exec_plan:
                    plan = app.plan_executor.execute(exec_plan.group(1))
                    return self._send(200, plan.to_dict())
                if path == "/v1/audio/sessions":
                    client = getattr(self, "_client", None)
                    client_id = client.id if client and client != "operator" else "operator"
                    session = app.audio.open_session(client_id)
                    return self._send(201, session.to_dict())
                if audio_chunk:
                    # Audio chunks arrive as base64 in JSON (no binary body support)
                    import base64
                    raw = data.get("data", "") if isinstance(data, dict) else ""
                    try:
                        chunk_data = base64.b64decode(raw)
                    except Exception:
                        return self._send(400, {"error": "invalid_base64"})
                    result = app.audio.append_chunk(
                        audio_chunk.group(1), chunk_data,
                        mime_type=data.get("mime_type", "audio/wav") if isinstance(data, dict) else "audio/wav")
                    return self._send(201, result)
                if audio_end:
                    session = app.audio.close_session(audio_end.group(1))
                    return self._send(200, session.to_dict())
                if revoke:
                    client = app.auth.revoke(revoke.group(1))
                    app.reminders.cancel_for_client(client.id)
                    app.audio.purge_for_client(client.id)
                    return self._send(200, client.to_dict())
                if not isinstance(data, dict) or not isinstance(data.get("message"), str) or not data["message"].strip():
                    return self._send(400, {"error": "message_required"})
                if len(data["message"]) > 8000:
                    return self._send(413, {"error": "message_too_long"})
                session_id = data.get("session_id") if isinstance(data.get("session_id"), str) else None
                # The API never auto-executes model-proposed tools.
                return self._send(200, app.ask(data["message"], execute_proposed_tool=False, channel="api",
                                               session_id=session_id))
            except UnknownOperation:
                return self._send(404, {"error": "operation_not_found"})
            except ToolError as exc:
                return self._send(400, {"error": "bad_request", "detail": redact_text(str(exc))[:200]})
            except ValueError as exc:
                return self._send(400, {"error": "bad_request", "detail": redact_text(str(exc))[:200]})
            except Exception as exc:  # noqa: BLE001
                return self._send(500, {"error": "internal_error", "type": type(exc).__name__})

        def do_PUT(self):  # noqa: N802
            return self._send(405, {"error": "method_not_allowed"})

        def do_DELETE(self):  # noqa: N802
            return self._send(405, {"error": "method_not_allowed"})

        def do_OPTIONS(self):  # noqa: N802 - never grant CORS preflights
            return self._send(405, {"error": "method_not_allowed"})

    return Handler
