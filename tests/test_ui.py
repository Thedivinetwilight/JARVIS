"""The owner dashboard and its HTTP surface (Mission 011).

The UI is static assets served by the same loopback server as the API. These tests use real HTTP
requests and assert the security properties that matter: the shell is public but contains no data
or token, every data route still needs the bearer token, the asset map is a whitelist (so path
traversal cannot reach source files), and the CSP forbids third-party scripts.
"""
from __future__ import annotations

import http.client
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

from conftest import make_settings
from jarvis.api import make_handler
from jarvis.core import Jarvis

TOKEN = "ui-test-token-" + "z" * 32


def _server(app):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token=TOKEN))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, httpd.server_address[1]


@pytest.fixture
def ui_server(app_factory):
    app = app_factory()
    httpd, port = _server(app)
    yield app, port
    httpd.shutdown()
    httpd.server_close()


def raw(port, path, *, method="GET", token=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = {"Authorization": f"Bearer {token}"} if token else {}
    hdrs.update(headers or {})
    conn.request(method, path, headers=hdrs)
    response = conn.getresponse()
    body = response.read()
    result = (response.status, body, dict(response.getheaders()))
    conn.close()
    return result


def test_root_redirects_to_the_dashboard(ui_server):
    _, port = ui_server
    status, body, headers = raw(port, "/")
    assert status == 302 and headers["Location"] == "/ui" and body == b""


def test_dashboard_shell_is_public_but_carries_no_data(ui_server):
    app, port = ui_server
    app.store.add_task("secret task title", None, "", 3)
    status, body, headers = raw(port, "/ui")
    text = body.decode()
    assert status == 200 and "text/html" in headers["Content-Type"]
    assert "<title>JARVIS</title>" in text and "/ui/app.js" in text
    assert "secret task title" not in text and TOKEN not in text
    assert app.identity["system_id"] not in text  # identity is only reachable through the API
    policy = headers["Content-Security-Policy"]
    assert "default-src 'self'" in policy and "script-src 'self'" in policy
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    assert headers["X-Frame-Options"] == "SAMEORIGIN"
    assert headers["Cache-Control"] == "no-store"


def test_assets_are_served_with_the_right_types(ui_server):
    _, port = ui_server
    expected = {"/ui/app.js": "text/javascript", "/ui/styles.css": "text/css",
                "/ui/favicon.svg": "image/svg+xml"}
    for path, content_type in expected.items():
        status, body, headers = raw(port, path)
        assert status == 200, path
        assert headers["Content-Type"].startswith(content_type), path
        assert body, path


def test_the_dashboard_only_calls_same_origin_endpoints(ui_server):
    _, port = ui_server
    script = raw(port, "/ui/app.js")[1].decode()
    assert "http://" not in script and "https://" not in script
    paths = set(re.findall(r'"(/v1/[a-z/]+)', script))
    for prefix in ("/v1/diagnostics", "/v1/pipeline", "/v1/objectives", "/v1/memory", "/v1/events"):
        assert any(path.startswith(prefix) for path in paths), prefix
    assert "sessionStorage.setItem(TOKEN_KEY" in script
    assert "localStorage.setItem(TOKEN_KEY" not in script  # the token is tab-scoped, not persistent


def test_unknown_ui_assets_need_a_token_and_never_reach_the_filesystem(ui_server):
    _, port = ui_server
    for path in ("/ui/secret.js", "/ui/../api.py", "/ui/%2e%2e/api.py", "/ui/app.js/../../api.py"):
        status, body, _ = raw(port, path)
        assert status in (401, 404), path
        assert b"def make_handler" not in body, path


def test_diagnostics_requires_the_token(ui_server):
    app, port = ui_server
    status, body, _ = raw(port, "/v1/diagnostics")
    assert status == 401
    status, body, headers = raw(port, "/v1/diagnostics", token=TOKEN)
    assert status == 200 and headers["Cache-Control"] == "no-store"
    import json

    report = json.loads(body)
    assert report["version"] and report["health"]["status"] in {"ok", "warning", "error"}
    assert report["runtime"]["delivery_guarantee"] == "at-least-once"
    assert report["capabilities"]["registry"]["counts"]["total"] > 0


def test_no_ui_write_route_bypasses_the_api(ui_server):
    _, port = ui_server
    status, _, _ = raw(port, "/ui", method="POST", token=TOKEN, headers={"Content-Type": "application/json"})
    assert status in (404, 405)


def test_trusted_proxy_hosts_are_opt_in_and_still_reject_foreign_origins(tmp_path):
    settings = make_settings(tmp_path, trusted_host_suffixes=(".preview.example",))
    app = Jarvis(settings)
    httpd, port = _server(app)
    try:
        status, body, _ = raw(port, "/ui", headers={"Host": "abc-123.preview.example"})
        assert status == 200 and b"JARVIS" in body
        status, _, _ = raw(port, "/ui", headers={"Host": "evil.example"})
        assert status == 403
        status, _, _ = raw(port, "/v1/status", token=TOKEN,
                           headers={"Host": "abc-123.preview.example",
                                    "Origin": "https://evil.example"})
        assert status == 403
        status, _, _ = raw(port, "/v1/status", token=TOKEN,
                           headers={"Host": "abc-123.preview.example",
                                    "Origin": "https://abc-123.preview.example"})
        assert status == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.close()

    # Off by default: the same host is refused without the explicit allow-list.
    app = Jarvis(make_settings(tmp_path))
    httpd, port = _server(app)
    try:
        assert raw(port, "/ui", headers={"Host": "abc-123.preview.example"})[0] == 403
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.close()


def test_dashboard_reads_the_verification_shape_the_api_returns(ui_server):
    """Mission 013: the dashboard read only ``verification.verified``.

    The API returns ``{state, evidence}` from /v1/pipeline and ``{met, checks}`` from
    /v1/objectives, so the badge always said "verification n/a" even when every check passed.
    A jsdom run against a live service confirmed the fix; this guard keeps the key names honest
    for environments without a browser toolchain.
    """
    from pathlib import Path
    import jarvis
    js = (Path(jarvis.__file__).parent / "ui" / "app.js").read_text(encoding="utf-8")
    assert "function verificationLabel(" in js
    assert "verification.met" in js or "verification.evidence" in js
    assert "verification.verified ===" not in js
    # "All" in the objective filter must include everything, not only finished objectives.
    assert 'if (filter === "all") return true;' in js
    # The System view must render the diagnostics it claims to show.
    assert '#failures-list' in js and '#recovery-panel' in js
