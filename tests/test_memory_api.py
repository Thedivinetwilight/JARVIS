"""Mission 005: memory transparency over the real HTTP API."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from jarvis.api import make_handler, required_scope
from jarvis.manifests import SCOPE_MEMORY_READ, SCOPE_MEMORY_WRITE

TOKEN = "memory-token-" + "z" * 24


@pytest.fixture
def server(app_factory):
    app = app_factory()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token=TOKEN))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield app, httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def call(port, method, path, body=None, token=TOKEN):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
    conn.request(method, path, body=data, headers=headers)
    response = conn.getresponse()
    payload = json.loads(response.read())
    conn.close()
    return response.status, payload


def test_routes_require_memory_scopes():
    assert required_scope("GET", "/v1/memory/items") == SCOPE_MEMORY_READ
    assert required_scope("GET", "/v1/memory/items/3") == SCOPE_MEMORY_READ
    assert required_scope("GET", "/v1/memory/items/3/related") == SCOPE_MEMORY_READ
    assert required_scope("POST", "/v1/memory/consolidate") == SCOPE_MEMORY_WRITE
    assert required_scope("POST", "/v1/memory/forget") == SCOPE_MEMORY_WRITE


def test_transparency_endpoints(server):
    app, port = server
    write = app.recall.remember("the deploy window is Friday 18:00", key="deploy_window",
                                category="ops")
    app.recall.remember("deploy needs QA sign-off", key="deploy_qa", category="ops")
    with app.store.read() as db:
        second = db.execute("SELECT id FROM memory_items WHERE key='deploy_qa'").fetchone()["id"]
    app.recall.link(write.item["id"], second, "requires")

    status, items = call(port, "GET", "/v1/memory/items?kind=fact")
    assert status == 200 and any(item["key"] == "deploy_window" for item in items)
    status, inspection = call(port, "GET", f"/v1/memory/items/{write.item['id']}")
    assert status == 200 and inspection["item"]["key"] == "deploy_window"
    assert inspection["related"] and inspection["entities"]
    status, related = call(port, "GET", f"/v1/memory/items/{write.item['id']}/related")
    assert status == 200 and related[0]["id"] == second
    status, brief = call(port, "GET", "/v1/memory/brief")
    assert status == 200 and "sections" in brief and "text" in brief
    status, stats = call(port, "GET", "/v1/memory/stats")
    assert status == 200 and stats["by_kind"]["fact"] >= 2
    status, missing = call(port, "GET", "/v1/memory/items/99999")
    assert status == 404


def test_forget_requires_a_reason_and_erases(server):
    app, port = server
    write = app.recall.remember("temporary note about a secret plan", key="temp", category="ops")
    status, error = call(port, "POST", "/v1/memory/forget", {"memory_id": write.item["id"]})
    assert status == 400 and error["error"] == "reason_required"
    status, report = call(port, "POST", "/v1/memory/forget",
                          {"memory_id": write.item["id"], "reason": "no longer needed"})
    assert status == 200
    history = app.store.memory.history(write.item["id"])
    assert history and all(h["status"] == "forgotten" for h in history)


def test_consolidate_endpoint_reports_archived_duplicates(server):
    app, port = server
    app.recall.remember("weekly report goes out Monday", key="a", category="ops")
    app.recall.remember("weekly report goes out Monday", key="b", category="ops")
    status, dry = call(port, "POST", "/v1/memory/consolidate", {"dry_run": True})
    assert status == 200 and dry["archived"] and all(
        app.store.memory.get(entry["archived"])["status"] == "active" for entry in dry["archived"])
    status, real = call(port, "POST", "/v1/memory/consolidate", {})
    assert status == 200 and real["archived"]
    assert any(app.store.memory.get(entry["archived"])["status"] == "archived"
               for entry in real["archived"])
