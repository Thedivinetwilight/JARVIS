"""The product lifecycle in real processes (Mission 011/012).

`jarvis up` must start the API, the dashboard, the scheduler and the proactive runtime in one
foreground process; SIGTERM must stop them cleanly; and the next start must find the same state.
The kill switch (`jarvis runtime stop`) must survive restarts instead of being silently re-armed.
"""
from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from conftest import ROOT, run_cli


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    env.update({"JARVIS_HOME": str(home), "JARVIS_WORKSPACE": str(home),
                "PYTHONPATH": str(ROOT / "src"), "JARVIS_LOG_LEVEL": "WARNING"})
    return env


def _call(port: int, path: str, token: str | None = None, method: str = "GET", body: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    response = conn.getresponse()
    payload = response.read()
    conn.close()
    return response.status, payload


def _wait_health(process: subprocess.Popen, port: int, timeout: float = 25) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise AssertionError(f"service exited during startup:\n{output}")
        try:
            if _call(port, "/health")[0] == 200:
                return
        except OSError:
            pass
        time.sleep(0.15)
    raise AssertionError("service did not become healthy in time")


def _start(home: Path, port: int, *extra: str) -> subprocess.Popen:
    home.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        [sys.executable, "-m", "jarvis", "up", "--port", str(port), "--interval", "3600", *extra],
        cwd=str(home), env=_env(home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _stop(process: subprocess.Popen) -> str:
    process.send_signal(signal.SIGTERM)
    try:
        output = process.communicate(timeout=20)[0]
    except subprocess.TimeoutExpired:
        process.kill()
        raise AssertionError("service did not stop within 20s of SIGTERM")
    assert process.returncode == 0, output
    return output


def test_start_serve_interact_stop_restart(tmp_path):
    home = tmp_path / "home"
    assert run_cli(home, "init").returncode == 0
    port = _free_port()

    service = _start(home, port)
    try:
        _wait_health(service, port)
        token = (home / "api_token").read_text().strip()
        assert _call(port, "/ui")[0] == 200
        assert _call(port, "/v1/status")[0] == 401  # the UI shell is public; data is not

        status, payload = _call(port, "/v1/pipeline", token, "POST",
                               {"message": "add a task: verify lifecycle restart"})
        assert status == 201, payload
        assert json.loads(payload)["status"] == "completed"

        runtime = json.loads(_call(port, "/v1/runtime/status", token)[1])
        assert runtime["enabled"] is True  # `up` starts proactive work explicitly
        diagnostics = json.loads(_call(port, "/v1/diagnostics", token)[1])
        assert diagnostics["health"]["status"] in {"ok", "warning"}
        assert diagnostics["runtime"]["enabled"] is True
    finally:
        output = _stop(service)
    assert "Stopped." in output
    assert "Dashboard" in output and "/ui" in output
    assert "token=" not in output  # stdout is a pipe, so the token never lands in a log

    # A new process finds the same database and the same completed work.
    service = _start(home, port)
    try:
        _wait_health(service, port)
        tasks = json.loads(_call(port, "/v1/tasks", token)[1])
        assert any("verify lifecycle restart" in task["title"] for task in tasks)
        objectives = json.loads(_call(port, "/v1/objectives", token)[1])
        assert objectives and objectives[0]["outcome"] == "completed"

        # The kill switch is persisted: stop it while the service runs, then check the status.
        stopped = run_cli(home, "runtime", "stop")
        assert stopped.returncode == 0, stopped.stderr
        assert json.loads(_call(port, "/v1/runtime/status", token)[1])["enabled"] is False
        assert json.loads(_call(port, "/v1/diagnostics", token)[1])["runtime"]["enabled"] is False
    finally:
        _stop(service)

    # `up` is explicit owner intent and re-arms the runtime; `serve` never overrides the switch.
    assert json.loads(run_cli(home, "runtime", "status").stdout)["enabled"] is False
    serve_port = _free_port()
    service = subprocess.Popen(
        [sys.executable, "-m", "jarvis", "serve", "--port", str(serve_port)],
        cwd=str(home), env=_env(home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        _wait_health(service, serve_port)
        assert json.loads(_call(serve_port, "/v1/runtime/status", token)[1])["enabled"] is False
    finally:
        _stop(service)


def test_up_reports_unavailable_hardware_honestly(tmp_path):
    home = tmp_path / "home"
    port = _free_port()
    service = _start(home, port)
    try:
        _wait_health(service, port)
        output = service.stdout.read(1) if False else ""
    finally:
        output = _stop(service)
    assert "Runtime    active" in output
    assert "AI model   none" in output  # no provider is configured in this environment


def test_the_kill_switch_survives_a_restart_of_the_product(tmp_path):
    """Mission 013 safety defect: `jarvis up` re-armed a paused runtime on every start.

    An owner who paused proactive work (and perhaps rebooted the machine) got monitoring and
    notifications resumed by the service manager without asking. The persisted flag must win:
    only a home where it was never written, or an explicit `--runtime`, arms the runtime.
    """
    home = tmp_path / "home"
    assert run_cli(home, "init").returncode == 0
    port = _free_port()

    service = _start(home, port)                    # first start: no flag yet -> armed
    try:
        _wait_health(service, port)
        token = (home / "api_token").read_text().strip()
        assert json.loads(_call(port, "/v1/runtime/status", token)[1])["enabled"] is True
    finally:
        output = _stop(service)
    assert "Runtime    active" in output

    assert run_cli(home, "runtime", "stop").returncode == 0
    service = _start(home, port)                    # restart must not re-arm
    try:
        _wait_health(service, port)
        assert json.loads(_call(port, "/v1/runtime/status", token)[1])["enabled"] is False
    finally:
        output = _stop(service)
    assert "paused (kill switch" in output

    service = _start(home, port, "--runtime")       # explicit re-arm is allowed
    try:
        _wait_health(service, port)
        assert json.loads(_call(port, "/v1/runtime/status", token)[1])["enabled"] is True
    finally:
        _stop(service)


def test_the_kill_switch_stops_scheduled_work_not_only_the_runtime_loop(tmp_path):
    """Mission 014 P1: a paused runtime still dispatched due schedules.

    The scheduler thread ran independently of the persisted kill switch, so a schedule due while
    the runtime was paused was dispatched and a read-only scheduled objective *completed*. Pausing
    must stop autonomous work; only an explicit owner action resumes it.
    """
    home = tmp_path / "home"
    assert run_cli(home, "init").returncode == 0
    port = _free_port()
    home.mkdir(parents=True, exist_ok=True)
    env = _env(home) | {"JARVIS_SCHEDULER_INTERVAL": "1"}
    service = subprocess.Popen([sys.executable, "-m", "jarvis", "up", "--port", str(port),
                                "--interval", "3600"],
                               cwd=str(home), env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
    try:
        _wait_health(service, port)
        token = (home / "api_token").read_text().strip()
        assert _call(port, "/v1/runtime/stop", token, "POST", {})[0] == 200
        # The kill switch is read once per tick, so a tick that was already running when the switch
        # flipped may finish (it cannot see a schedule that does not exist yet, but it can still be
        # mid-query while the schedule below is created). Let it drain before creating the schedule;
        # this test caught a real defect — the scheduler never consulted the switch at all — and CI
        # showed it could race an in-flight tick on a loaded runner.
        time.sleep(2.0)

        status, payload = _call(port, "/v1/schedules", token, "POST",
                                {"request": "what time is it", "cadence": "once",
                                 "first_run_at": "2020-01-01T00:00:00+00:00", "max_runs": 1})
        assert status == 201, payload
        schedule_id = json.loads(payload)["id"]

        time.sleep(3.5)                       # three scheduler intervals while paused
        paused = {s["id"]: s for s in json.loads(_call(port, "/v1/schedules", token)[1])}
        assert paused[schedule_id]["runs"] == 0 and paused[schedule_id]["status"] == "scheduled"
        objectives = json.loads(_call(port, "/v1/objectives", token)[1])
        assert not [o for o in objectives if o["request"] == "what time is it"]

        assert _call(port, "/v1/runtime/start", token, "POST", {})[0] == 200
        deadline = time.time() + 8
        while time.time() < deadline:
            current = {s["id"]: s for s in json.loads(_call(port, "/v1/schedules", token)[1])}
            if current[schedule_id]["runs"] == 1:
                break
            time.sleep(0.4)
        assert current[schedule_id]["runs"] == 1, "resuming the runtime did not restart scheduling"
    finally:
        _stop(service)


def test_twelve_simultaneous_connections_are_all_served(tmp_path):
    """Mission 014: the service must serve a burst of parallel dashboard fetches.

    Twelve sockets are opened at once against the real `jarvis up` process; every one must get an
    HTTP response. This is a behavioural check of the stdlib threaded server, not a fix: it passes
    with the default listen backlog, which is why the backlog change it was originally written for
    was withdrawn (see docs/REPORT-014.md).
    """
    home = tmp_path / "home"
    assert run_cli(home, "init").returncode == 0
    port = _free_port()
    process = subprocess.Popen([sys.executable, "-m", "jarvis", "up", "--port", str(port),
                                "--interval", "3600"], env=_env(home), cwd=str(ROOT),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    socks = []
    try:
        _wait_health(process, port)
        for _ in range(12):
            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            sock.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            socks.append(sock)
        replies = [sock.recv(64) for sock in socks]
        assert all(b"200" in reply for reply in replies), replies
    finally:
        for sock in socks:
            sock.close()
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(20)
        except subprocess.TimeoutExpired:
            process.kill()
