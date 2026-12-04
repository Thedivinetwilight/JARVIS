"""Command-line interface for JARVIS.

v0.2 commands are unchanged (init, status, project, task, memory save/search, ask,
serve). Genesis 0.1 adds the companion surface (chat, resume, goal, trace, ops,
approve/deny, capabilities, identity, state, doctor, eval) and memory controls
(correct, history, forget, conflicts, export).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .api import make_handler
from .config import ConfigError, Settings
from .contracts import ActionRequest, Origin, to_dict
from .core import Jarvis
from .migrations import DatabaseIntegrityError
from .util import file_mode, make_private

def _handler(app: Jarvis):
    """v0.2 name kept for compatibility; the handler is always token-protected."""
    from .api import load_or_create_token
    return make_handler(app, token=load_or_create_token(app.settings.home)[0])


def _print(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jarvis", description="JARVIS persistent personal cognitive system")
    p.add_argument("--version", action="version", version=f"jarvis {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Initialize local data store")
    sub.add_parser("status", help="Show system and task status")
    project = sub.add_parser("project", help="Manage projects").add_subparsers(dest="action", required=True)
    addp = project.add_parser("add"); addp.add_argument("name"); addp.add_argument("description", nargs="?", default="")
    project.add_parser("list")
    task = sub.add_parser("task", help="Manage tasks").add_subparsers(dest="action", required=True)
    addt = task.add_parser("add"); addt.add_argument("title"); addt.add_argument("--project"); addt.add_argument("--description", default=""); addt.add_argument("--priority", type=int, default=3); addt.add_argument("--goal", type=int)
    listt = task.add_parser("list"); listt.add_argument("--status"); listt.add_argument("--project"); listt.add_argument("--goal", type=int)
    stat = task.add_parser("status"); stat.add_argument("id", type=int); stat.add_argument("value", choices=["todo", "in_progress", "blocked", "done", "cancelled"]); stat.add_argument("--reason", default="")
    dep = task.add_parser("depend", help="Declare that a task depends on another"); dep.add_argument("id", type=int); dep.add_argument("--on", type=int, required=True)
    blk = task.add_parser("block", help="Mark a task blocked with a reason"); blk.add_argument("id", type=int); blk.add_argument("reason")
    goal = sub.add_parser("goal", help="Manage goals").add_subparsers(dest="action", required=True)
    addg = goal.add_parser("add"); addg.add_argument("title"); addg.add_argument("--steps", default="", help="Steps separated by ';'"); addg.add_argument("--project"); addg.add_argument("--criteria", default=""); addg.add_argument("--priority", type=int, default=3)
    goal.add_parser("list")
    showg = goal.add_parser("show"); showg.add_argument("id", type=int)
    abang = goal.add_parser("abandon"); abang.add_argument("id", type=int); abang.add_argument("--reason", default="")
    mem = sub.add_parser("memory", help="Manage persistent memory").add_subparsers(dest="action", required=True)
    savem = mem.add_parser("save"); savem.add_argument("key"); savem.add_argument("value"); savem.add_argument("--category", default="general")
    searchm = mem.add_parser("search"); searchm.add_argument("query", nargs="?", default="")
    corr = mem.add_parser("correct"); corr.add_argument("id", type=int); corr.add_argument("value"); corr.add_argument("--reason", default="user correction")
    hist = mem.add_parser("history"); hist.add_argument("id", type=int)
    forg = mem.add_parser("forget", help="Irreversibly erase a memory (requires --yes)"); forg.add_argument("id", type=int); forg.add_argument("--yes", action="store_true")
    mem.add_parser("conflicts")
    res = mem.add_parser("resolve", help="Resolve a memory conflict"); res.add_argument("conflict_id", type=int); res.add_argument("--keep", type=int, required=True); res.add_argument("--reason", default="")
    exp = mem.add_parser("export", help="Export memories, goals and tasks as JSON"); exp.add_argument("--out")
    lst = mem.add_parser("list", help="List memories by kind/status"); lst.add_argument("--kind", default=None)
    lst.add_argument("--status", default="active"); lst.add_argument("--limit", type=int, default=50)
    ins = mem.add_parser("inspect", help="One memory with provenance, history, links and events")
    ins.add_argument("id", type=int)
    rel = mem.add_parser("related", help="Memories linked to this one"); rel.add_argument("id", type=int)
    brf = mem.add_parser("brief", help="What is stored to continue current work"); brf.add_argument("--project", type=int, default=None)
    con = mem.add_parser("consolidate", help="Archive exact duplicates, link near-duplicates")
    con.add_argument("--dry-run", action="store_true"); con.add_argument("--project", type=int, default=None)
    mem.add_parser("stats", help="Memory totals, links, entities, embeddings and conflicts")
    ask = sub.add_parser("ask", help="Run one cognitive cycle"); ask.add_argument("message"); ask.add_argument("--text", action="store_true", help="Print only the answer")
    think = sub.add_parser("think", help="Run the full pipeline: interpret, resolve, plan, execute, verify, remember")
    think.add_argument("message")
    think.add_argument("--text", action="store_true", help="Print only the answer")
    think.add_argument("--json", action="store_true", help="Print the whole run record")
    think.add_argument("--no-model", action="store_true", help="Do not consult a model for disambiguation")
    vis = sub.add_parser("vision", help="Inspect images and OCR workspace files")
    vis.add_argument("action", choices=["inspect", "ocr", "describe", "observations", "backends"])
    vis.add_argument("path", nargs="?")
    vis.add_argument("--json", action="store_true")
    comp = sub.add_parser("computer", help="Environment awareness and controlled digital actions")
    comp.add_argument("action", choices=["env", "plan", "run", "browser", "sessions", "show"])
    comp.add_argument("argument", nargs="?")
    comp.add_argument("--json", action="store_true")
    resp = sub.add_parser("research", help="Answer a question from real, allow-listed sources")
    resp.add_argument("question", nargs="?")
    resp.add_argument("--show", default=None, metavar="SESSION")
    resp.add_argument("--list", action="store_true")
    resp.add_argument("--max-sources", type=int, default=6)
    resp.add_argument("--json", action="store_true")
    ctxp = sub.add_parser("context", help="Show the context JARVIS would assemble for a request")
    ctxp.add_argument("message")
    ctxp.add_argument("--budget", type=int, default=6000)
    sub.add_parser("models", help="Registered models, routing health and gateway metrics")
    runs = sub.add_parser("runs", help="Recent cognitive-pipeline runs"); runs.add_argument("--limit", type=int, default=10)
    runs.add_argument("--session", default=None)
    sub.add_parser("chat", help="Interactive conversation (type /help)")
    voicep = sub.add_parser("voice", help="Local voice: status, say, listen or the Termux loop")
    voicep.add_argument("action", nargs="?", default="status",
                        choices=["status", "say", "listen", "loop"])
    voicep.add_argument("text", nargs="?")
    voicep.add_argument("--max-turns", type=int, default=None)
    sub.add_parser("resume", help="Where were we? (unfinished work, pending approvals, last session)")
    trace = sub.add_parser("trace", help="Show a cognitive-cycle trace (default: last)"); trace.add_argument("cycle_id", nargs="?")
    ev = sub.add_parser("events", help="Recent experience-log events"); ev.add_argument("--limit", type=int, default=30); ev.add_argument("--include-sensitive", action="store_true")
    ev.add_argument("--observations", action="store_true", help="Observed events instead of the log")
    ev.add_argument("--stats", action="store_true", help="Counts by kind and status")
    rtp = sub.add_parser("runtime", help="Always-on runtime: status, start, stop, tick, recover")
    rtp.add_argument("action", nargs="?", default="status",
                     choices=["status", "start", "stop", "tick", "recover", "run"])
    rtp.add_argument("--interval", type=float, default=30.0)
    rtp.add_argument("--max-ticks", type=int, default=None)
    rtp.add_argument("--reason", default="owner request")
    ntp = sub.add_parser("notifications", help="Proactive notifications: inbox, delivery, ack")
    ntp.add_argument("action", nargs="?", default="list",
                     choices=["list", "inbox", "ack", "inventory", "deliver", "history"])
    ntp.add_argument("id", nargs="?")
    ntp.add_argument("--limit", type=int, default=20)
    ntp.add_argument("--priority", default=None)
    mnp = sub.add_parser("monitors", help="Permission-controlled monitoring sources")
    mnp.add_argument("action", nargs="?", default="status",
                     choices=["status", "enable", "disable", "interval"])
    mnp.add_argument("name", nargs="?")
    mnp.add_argument("seconds", nargs="?", type=int)
    atp = sub.add_parser("attention", help="Attention policy: priorities, quiet hours, budget")
    atp.add_argument("action", nargs="?", default="show", choices=["show", "set"])
    atp.add_argument("--quiet-hours", default=None, help="HH:MM-HH:MM, or 'off'")
    atp.add_argument("--interrupt-from", default=None, choices=["critical", "high", "medium", "low"])
    atp.add_argument("--hourly-budget", type=int, default=None)
    atp.add_argument("--voice-channel", default=None, choices=["on", "off"])
    atp.add_argument("--dry-run", default=None, choices=["on", "off"])
    ops = sub.add_parser("ops", help="List operations"); ops.add_argument("--status")
    appr = sub.add_parser("approve", help="Approve a proposed operation"); appr.add_argument("id", type=int)
    deny = sub.add_parser("deny", help="Deny a proposed operation"); deny.add_argument("id", type=int)
    capp = sub.add_parser("capabilities", help="What JARVIS can and cannot do right now")
    capp.add_argument("--registry", action="store_true",
                      help="Unified capability registry (same fields for every subsystem and tool)")
    capp.add_argument("--out", default=None, help="With --registry: write the JSON report here")
    sub.add_parser("identity", help="Persistent identity and runtime history")
    sub.add_parser("state", help="Operational state for debugging")
    docp = sub.add_parser("doctor", help="Integrity, schema, backups and configuration checks")
    docp.add_argument("--fix-permissions", action="store_true",
                      help="Tighten the home directory and database to 0o700/0o600 (opt-in)")
    dgp = sub.add_parser("diagnostics", help="One aggregated health report across every subsystem")
    dgp.add_argument("--out", default=None, help="Write the full JSON report here")
    dgp.add_argument("--full", action="store_true", help="Print the full report, not the summary")
    upp = sub.add_parser("up", help="Start the product: API, dashboard, scheduler and proactive runtime")
    upp.add_argument("--host"); upp.add_argument("--port", type=int)
    upp.add_argument("--open", action="store_true", help="Open the dashboard in this machine's browser")
    upp.add_argument("--no-runtime", action="store_true", help="Serve without starting the proactive runtime")
    upp.add_argument("--runtime", action="store_true",
                     help="Re-arm and start the proactive runtime even if the kill switch is on")
    upp.add_argument("--interval", type=float, default=30.0, help="Seconds between runtime ticks")
    uip = sub.add_parser("ui", help="Print (or open) the dashboard link for a running service")
    uip.add_argument("--host"); uip.add_argument("--port", type=int)
    uip.add_argument("--open", action="store_true")
    bkp = sub.add_parser("backup", help="Take a consistent snapshot of the local database")
    bkp.add_argument("--out", default=None, help="Destination file (default: <home>/backups/)")
    rsp = sub.add_parser("restore", help="Replace the database from a validated backup")
    rsp.add_argument("path", help="Backup file created by `jarvis backup`")
    rsp.add_argument("--yes", action="store_true", help="Confirm the replacement (a safety copy is kept)")
    evalp = sub.add_parser("eval", help="Run fixed evaluations").add_subparsers(dest="action", required=True)
    er = evalp.add_parser("retrieval"); er.add_argument("--fixture", default="evals/retrieval_v1.json"); er.add_argument("--out")
    eo = evalp.add_parser("objectives", help="Run the objective-driven autonomy scenarios")
    eo.add_argument("--out", default=None, help="Write the JSON report here")
    ec = evalp.add_parser("cognition", help="Measure understanding, reference resolution, routing and safety")
    ec.add_argument("--out", default=None, help="Write the JSON report here")
    em = evalp.add_parser("memory", help="Measure recall, integrity, isolation, privacy and deletion")
    em.add_argument("--out", default=None, help="Write the JSON report here")
    er = evalp.add_parser("research", help="Measure grounding, source integrity, security and integration")
    er.add_argument("--out", default=None, help="Write the JSON report here")
    ecp = evalp.add_parser("computer", help="Measure environment awareness, control, permissions and recovery")
    ecp.add_argument("--out", default=None, help="Write the JSON report here")
    evp = evalp.add_parser("vision", help="Measure image inspection, OCR, structure, resources and safety")
    evp.add_argument("--out", default=None, help="Write the JSON report here")
    evv = evalp.add_parser("voice", help="Measure voice capture, recognition, conversation and privacy")
    evv.add_argument("--out", default=None, help="Write the JSON report here")
    evm = evalp.add_parser("monitor", help="Measure monitoring, attention, events, notifications and the runtime")
    evm.add_argument("--out", default=None, help="Write the JSON report here")
    evi = evalp.add_parser("integration", help="Run the integrated workflows A-F across subsystems")
    evi.add_argument("--out", default=None, help="Write the JSON report here")
    eva = evalp.add_parser("runtime-acceptance", help="Run the integrated acceptance scenarios A-I")
    eva.add_argument("--out", default=None, help="Write the JSON report here")
    eap = evalp.add_parser("acceptance", help="Run the integrated acceptance scenarios A-G")
    eap.add_argument("--out", default=None, help="Write the JSON report here")
    serve = sub.add_parser("serve"); serve.add_argument("--host"); serve.add_argument("--port", type=int)
    serve.add_argument("--no-runtime", action="store_true",
                       help="Do not start the proactive runtime in this process")
    # Consolidated subsystems (bbff branch)
    pair = sub.add_parser("pair", help="Manage device pairing (scoped tokens)").add_subparsers(dest="action", required=True)
    pc = pair.add_parser("code"); pc.add_argument("--label", default="device"); pc.add_argument("--platform", default="pc")
    pc.add_argument("--scopes", default=""); pc.add_argument("--ttl-minutes", type=int, default=10)
    pair.add_parser("list")
    pr = pair.add_parser("revoke"); pr.add_argument("client_id")
    rem = sub.add_parser("reminder", help="Manage reminders").add_subparsers(dest="action", required=True)
    ra = rem.add_parser("add"); ra.add_argument("title"); ra.add_argument("due_at"); ra.add_argument("--notes", default="")
    ra.add_argument("--deliver-to", default="")
    rem.add_parser("list")
    rem.add_parser("due")
    obj = sub.add_parser("objective", help="Give JARVIS an objective; it plans, executes and verifies")
    obj.add_argument("request", nargs="?")
    obj.add_argument("--list", action="store_true", help="List objectives")
    obj.add_argument("--status", default=None, help="With --list: filter by status")
    obj.add_argument("--show", metavar="ID", default=None, help="Show one objective and its evidence")
    obj.add_argument("--resume", metavar="ID", default=None, help="Continue a paused objective")
    obj.add_argument("--cancel", metavar="ID", default=None, help="Cancel an unfinished objective")
    obj.add_argument("--budget", type=float, default=None, help="Wall-clock budget in seconds (1-900)")
    obj.add_argument("--priority", type=int, default=3)
    obj.add_argument("--deadline", default=None, help="Optional ISO date/time the objective is due")
    obj.add_argument("--plan-only", action="store_true", help="Interpret and plan, do not execute")
    obj.add_argument("--json", action="store_true", help="Print the full record instead of the answer")
    sched = sub.add_parser("schedule", help="Persistent scheduled objectives")
    sched.add_argument("action", choices=["add", "list", "show", "pause", "resume", "cancel",
                                          "tick", "run"],
                       nargs="?", default="list")
    sched.add_argument("value", nargs="?", help="With add: the request; with show/pause: the id")
    sched.add_argument("--cadence", default="once", choices=["once", "hourly", "daily", "weekly"])
    sched.add_argument("--at", default=None, help="First run time (ISO 8601); defaults to now")
    sched.add_argument("--priority", type=int, default=3)
    sched.add_argument("--max-runs", type=int, default=None)
    sched.add_argument("--deadline-minutes", type=int, default=None)
    sched.add_argument("--budget", type=float, default=120.0)
    sched.add_argument("--interval", type=float, default=15.0, help="With run: seconds between ticks")
    sched.add_argument("--ticks", type=int, default=None, help="With run: stop after N ticks")
    plan = sub.add_parser("plan", help="Manage multi-step plans").add_subparsers(dest="action", required=True)
    plan.add_parser("list")
    ps = plan.add_parser("show"); ps.add_argument("plan_id")
    pe = plan.add_parser("execute"); pe.add_argument("plan_id")
    return p


def _chat(app: Jarvis) -> None:
    print(f"JARVIS {__version__} — persistent session. Type /help for commands, /quit to leave.")
    if app.recovery.get("interrupted_operations"):
        print(f"(Recovered after an interruption: operations {app.recovery['interrupted_operations']} have unknown "
              "outcomes and were not retried.)")
    session_id = None
    while True:
        try:
            line = input("you › ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        line = line.strip()
        if not line:
            continue
        if line in {"/quit", "/exit"}:
            break
        if line == "/help":
            print("Talk normally, or use: remember that …, idea: …, goal: … ; steps: a; b, add task …, done with task N, "
                  "what do you know about …?, where were we?, approve N / deny N, forget #N.\n"
                  "Slash commands: /state /trace /resume /capabilities /quit")
            continue
        if line == "/state":
            _print(app.state()); continue
        if line == "/trace":
            cid = app.store.last_cycle_id(); _print(app.store.cycle(cid) if cid else None); continue
        if line == "/resume":
            line = "where were we?"
        if line == "/capabilities":
            line = "what can you do?"
        try:
            result = app.ask(line, channel="repl", session_id=session_id)
        except ValueError as exc:
            print(f"jarvis › {exc}")
            continue
        session_id = result["session_id"]
        print(f"jarvis › {result['answer']}")
    if session_id:
        app.store.state.end_session(session_id, "user_exit")
    print("Session saved. Say \"where were we?\" next time to pick up.")


def _export(app: Jarvis) -> dict[str, Any]:
    return {"format": "jarvis-export-v1", "version": __version__, "identity": app.identity,
            "projects": app.store.list_projects(), "memories": app.store.memory.export(),
            "goals": [app.store.goals.progress(g["id"]) for g in
                      app.store.goals.list_goals(("proposed", "active", "completed", "abandoned"))],
            "tasks": app.store.list_tasks(), "preferences": app.store.memory.preferences()}


def _run_service(app: Jarvis, settings: Settings, *, host: str, port: int, start_runtime: bool,
                 open_browser: bool, enable_runtime: bool, runtime_interval: float = 30.0,
                 force_runtime: bool = False) -> None:
    """Run the local product in one foreground process: API, dashboard, scheduler, runtime.

    Ctrl+C (or SIGTERM from a service manager) stops the runtime loop, the scheduler and the HTTP
    server in that order. Stopping the process is **not** the kill switch, and starting it is not
    a re-arm either: the persisted ``runtime.enabled`` flag decides. ``up`` arms the runtime only on
    a home where the flag was never written (the owner's first start) or with an explicit
    ``--runtime``; a paused runtime stays paused until ``jarvis runtime start``. `serve` never
    changes the flag.
    """
    import signal
    import socket
    import threading
    from http.server import ThreadingHTTPServer

    from .api import load_or_create_token, make_handler
    from .egress import GUARD
    from .redact import register_secret
    from .scheduler import start_background

    token, token_path = load_or_create_token(settings.home)
    register_secret(token)
    server_class = ThreadingHTTPServer
    if ":" in host:                       # IPv6 loopback literal (::1) needs an IPv6 socket
        server_class = type(
            "ThreadingHTTPServerV6", (ThreadingHTTPServer,), {"address_family": socket.AF_INET6})
    server = server_class((host, port), make_handler(app, token=token))
    shown = f"[{host}]" if ":" in host else host
    base = f"http://{shown}:{port}"

    runtime_thread = None
    if enable_runtime:
        flag = app.store.state.get("runtime.enabled", None)
        if force_runtime or flag is None:
            app.runtime.start()          # explicit re-arm, or the owner's very first start
    runtime_running = start_runtime and app.runtime.enabled
    if runtime_running:
        def _runtime_loop() -> None:
            try:
                app.runtime.run_forever(interval=runtime_interval)
            except Exception as exc:  # noqa: BLE001 - the service must outlive a runtime fault
                print(f"runtime stopped unexpectedly: {type(exc).__name__}", flush=True)

        runtime_thread = threading.Thread(target=_runtime_loop, name="jarvis-runtime", daemon=True)
        runtime_thread.start()

    # The scheduler is autonomous work: it must obey the same kill switch as the runtime loop.
    scheduler_thread, stop_scheduler = start_background(
        app.scheduler, settings.scheduler_interval, enabled=lambda: app.runtime.enabled)

    # The token is printed in the URL only on an interactive terminal. Under a service manager
    # (systemd, Termux services) stdout goes to a journal that may outlive the session, so the
    # URL stays clean there and the owner pastes the token from the owner-only file instead.
    interactive = sys.stdout.isatty()
    dashboard = f"{base}/ui#token={token}" if interactive else f"{base}/ui"
    print(f"JARVIS v{__version__} — local service", flush=True)
    print(f"  Dashboard  {dashboard}", flush=True)
    if not interactive:
        print("  Token      read it from the Token file below and paste it into the dashboard",
              flush=True)
    print(f"  API        {base}/v1/status  (GET /health needs no token)", flush=True)
    print(f"  Data       {settings.home}", flush=True)
    print(f"  Workspace  {settings.workspace}", flush=True)
    print(f"  AI model   {'configured: ' + app.provider.name if app.provider else 'none — deterministic responses only'}",
          flush=True)
    print(f"  Runtime    {'active every ' + f'{runtime_interval:g}s' if runtime_running else 'paused (kill switch; `jarvis runtime start` re-arms it)'}",
          flush=True)
    print(f"  Scheduler  {'every ' + f'{settings.scheduler_interval:g}s' if settings.scheduler_interval > 0 else 'disabled'}",
          flush=True)
    print(f"  Egress     default-deny, {len(GUARD.policy()['declared_services'])} declared services", flush=True)
    print(f"  Token file {token_path} (owner-only; delete it to rotate)", flush=True)
    print("  Stop       Ctrl+C — leaves the runtime kill switch where you set it", flush=True)

    if open_browser:
        try:
            import webbrowser

            webbrowser.open(f"{base}/ui#token={token}")
        except Exception:  # noqa: BLE001 - a headless host simply has no browser
            print("  (no browser available here; open the Dashboard link on this machine)", flush=True)

    def _terminate(signum, frame):  # noqa: ARG001 - signal handler signature
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _terminate)
    except (ValueError, OSError):        # not the main thread, or unsupported platform
        pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping…", flush=True)
    finally:
        app.runtime.request_stop()
        if runtime_thread is not None:
            runtime_thread.join(timeout=10)
        stop_scheduler.set()
        scheduler_thread.join(timeout=5)
        server.server_close()
        print("Stopped. Data is committed; start again with `jarvis up`.", flush=True)


def _use_utf8_stdio_on_windows(platform: str | None = None) -> None:
    """Make text output deterministic on Windows.

    Windows consoles default to an ANSI/OEM code page and, when stdout is redirected to a file or a
    pipe, Python encodes with that code page. JARVIS prints `→`, `✓`, `✗` and `₹`; under cp1252 (or
    cp437) `jarvis capabilities` failed with `'charmap' codec can't encode character '\u2192'`
    (Mission 016, reproduced with PYTHONIOENCODING=cp1252). Reconfiguring the streams is a no-op on
    the POSIX side and harmless on a real Windows console, which Python drives through the wide-char
    console API rather than by encoding bytes.
    """
    if (platform if platform is not None else sys.platform) != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):        # a stream we do not own; leave it alone
            pass


def main(argv: list[str] | None = None) -> None:
    _use_utf8_stdio_on_windows()
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.load()
    except ConfigError as exc:
        raise SystemExit(f"Configuration error: {exc}") from None
    if args.command in {"serve", "up"}:
        host, port = args.host or settings.host, args.port or settings.port
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise SystemExit("Refusing non-loopback bind: the API has no TLS and must stay on this device.")
    if args.command == "restore":
        from .backup import restore_backup

        try:
            _print(restore_backup(settings.home, Path(args.path), confirm=args.yes))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Restore failed: {exc}") from None
        return
    if args.command == "eval" and args.action == "retrieval":
        from .evaluation import run_retrieval_eval
        report = run_retrieval_eval(Path(args.fixture))
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _print(report["summary"])
        return
    if args.command == "eval" and args.action == "objectives":
        from .objective_eval import run_objectives_eval, write_report
        report = run_objectives_eval()
        if args.out:
            write_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "execution", "expected_outcome",
                                                 "actual_outcome", "verified", "false_completion")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "memory":
        from .memory_eval import run_memory_eval, write_report as write_memory_report
        report = run_memory_eval()
        if args.out:
            write_memory_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "acceptance":
        from .final_acceptance import run_final_acceptance, write_report as write_acceptance
        report = run_final_acceptance()
        if args.out:
            write_acceptance(report, Path(args.out))
        _print(report)
        return
    if args.command == "eval" and args.action == "monitor":
        from .monitor_eval import run_monitor_eval, write_report as write_monitor_report
        report = run_monitor_eval()
        if args.out:
            write_monitor_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "execution", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "integration":
        from .integration_eval import run_integration_eval, write_report as write_integration_report
        report = run_integration_eval()
        if args.out:
            write_integration_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "title", "execution", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "runtime-acceptance":
        from .runtime_acceptance import run_runtime_acceptance, write_report as write_runtime_report
        report = run_runtime_acceptance()
        if args.out:
            write_runtime_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "title", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "voice":
        from .voice_eval import run_voice_eval, write_report as write_voice_report
        report = run_voice_eval()
        if args.out:
            write_voice_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "execution", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "vision":
        from .vision_eval import run_vision_eval, write_report as write_vision_report
        report = run_vision_eval()
        if args.out:
            write_vision_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "execution", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "computer":
        from .computer_eval import run_computer_eval, write_report as write_computer_report
        report = run_computer_eval()
        if args.out:
            write_computer_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "research":
        from .research_eval import run_research_eval, write_report as write_research_report
        report = run_research_eval()
        if args.out:
            write_research_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    if args.command == "eval" and args.action == "cognition":
        from .cognition_eval import run_cognition_eval, write_report
        report = run_cognition_eval()
        if args.out:
            write_report(report, Path(args.out))
        _print({"suite": report["suite"], "metrics": report["metrics"],
                "scenarios": [{k: s[k] for k in ("id", "family", "passed", "detail")}
                              for s in report["scenarios"]], "out": args.out})
        return
    try:
        app = Jarvis(settings)
    except DatabaseIntegrityError as exc:
        # The store refuses to run on a file it cannot read rather than recreating it and
        # losing data; the user gets one actionable line instead of a traceback.
        raise SystemExit(
            f"error: {exc}\n"
            "The database was left untouched. Restore an earlier snapshot "
            "(`jarvis restore <backup file> --yes`), or move the file aside to start with an empty store: "
            f"mv {settings.home / 'jarvis.sqlite3'} {settings.home / 'jarvis.sqlite3.bad'}") from None
    except OSError as exc:
        raise SystemExit(
            f"error: cannot use the data directory {settings.home}: {exc}\n"
            "Check that the directory exists and is writable by your user "
            "(`jarvis doctor --fix-permissions`) or set JARVIS_HOME to another path.") from None
    try:
        _dispatch(app, args, settings)
    except (LookupError, ValueError) as exc:
        # A user error (a missing record, an invalid value, a refusal) is a message and a
        # non-zero exit, not a traceback. Programming errors still raise and are not hidden.
        raise SystemExit(f"error: {exc}") from None
    except Exception as exc:  # noqa: BLE001 - domain refusals are RuntimeError subclasses
        from .audio_sessions import AudioError
        from .auth import AuthError
        from .computer import ComputerError
        from .perception import PerceptionError
        from .tools import ToolError
        from .workspace import WorkspaceError
        # ToolError covers an unknown operation id and other tool-layer refusals: the owner needs
        # the message, not a stack trace (`jarvis approve 9999` printed one — Mission 014).
        if isinstance(exc, (PerceptionError, WorkspaceError, ComputerError, AudioError, AuthError, ToolError)):
            raise SystemExit(f"error: {exc}") from None
        raise
    finally:
        app.close()


def _dispatch(app: Jarvis, args: argparse.Namespace, settings: Settings) -> None:
    store = app.store
    if args.command == "init":
        _print({"initialized": True, "version": __version__, "home": str(settings.home), "workspace": str(settings.workspace),
                "system_id": app.identity["system_id"], "schema_version": store.schema_version})
    elif args.command == "status":
        _print({"version": __version__, **store.status(), "network_enabled": settings.network_enabled,
                "provider_enabled": app.provider is not None, "autonomy_level": settings.autonomy_level,
                "system_id": app.identity["system_id"]})
    elif args.command == "project":
        _print(store.add_project(args.name, args.description) if args.action == "add" else store.list_projects())
    elif args.command == "task":
        if args.action == "add":
            if args.goal:
                _print(store.goals.add_task(args.title, goal_id=args.goal, project=args.project,
                                            description=args.description, priority=args.priority))
            else:
                _print(store.add_task(args.title, args.project, args.description, args.priority))
        elif args.action == "list":
            _print(store.goals.list_tasks(status=args.status, project=args.project, goal_id=args.goal))
        elif args.action == "depend":
            store.goals.add_dependency(args.id, args.on)
            _print(store.goals.get_task(args.id) | {"depends_on_added": args.on})
        elif args.action == "block":
            _print(store.goals.set_task_status(args.id, "blocked", actor="user", blocker=args.reason, reason=args.reason))
        else:
            _print(store.goals.set_task_status(args.id, args.value, actor="user", reason=args.reason,
                                               evidence={"type": "user_confirmation", "event_id": None}))
    elif args.command == "goal":
        if args.action == "add":
            steps = [s.strip() for s in args.steps.split(";") if s.strip()]
            goal = store.goals.create_goal(args.title, steps=steps, project=args.project,
                                           success_criteria=args.criteria, priority=args.priority)
            store.state.set("focus.goal_id", goal["id"])
            _print(store.goals.progress(goal["id"]))
        elif args.action == "list":
            _print([store.goals.progress(g["id"]) for g in store.goals.list_goals(("active", "proposed"))])
        elif args.action == "abandon":
            _print(store.goals.abandon_goal(args.id, reason=args.reason))
        else:
            _print(store.goals.progress(args.id))
    elif args.command == "memory":
        if args.action == "save":
            _print(store.remember(args.key, args.value, args.category))
        elif args.action == "search":
            _print(store.search_memories(args.query))
        elif args.action == "correct":
            _print(to_dict(app.tools.run(ActionRequest("memory.correct", {"memory_id": args.id, "value": args.value,
                                                                         "reason": args.reason}, Origin.USER_COMMAND))))
        elif args.action == "history":
            _print(store.memory.history(args.id))
        elif args.action == "forget":
            proposal = app.tools.run(ActionRequest("memory.forget", {"memory_id": args.id}, Origin.USER_COMMAND))
            if not args.yes:
                _print({"status": proposal.status.value, "operation_id": proposal.operation_id,
                        "message": "Forgetting is irreversible. Re-run with --yes, or run "
                                   f"`jarvis approve {proposal.operation_id}`."})
            else:
                _print(to_dict(app.tools.approve(proposal.operation_id, approved_by="user:cli --yes")))
        elif args.action == "conflicts":
            _print(store.memory.open_conflicts(50))
        elif args.action == "resolve":
            _print(store.memory.resolve_conflict(args.conflict_id, keep_id=args.keep, reason=args.reason))
        elif args.action == "list":
            _print(store.memory.list(status=args.status, limit=args.limit, category=None)
                   if not args.kind else
                   [item for item in store.memory.list(status="active", limit=200)
                    if item["kind"] == args.kind][:args.limit])
        elif args.action == "inspect":
            _print(app.recall.inspect(args.id))
        elif args.action == "related":
            _print(app.recall.related(args.id))
        elif args.action == "brief":
            _print(app.recall.brief(project_id=args.project))
        elif args.action == "consolidate":
            _print(app.recall.consolidate(project_id=args.project, dry_run=args.dry_run))
        elif args.action == "stats":
            _print(app.recall.stats())
        else:
            data = _export(app)
            if args.out:
                Path(args.out).write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n",
                                          encoding="utf-8")
                make_private(args.out)    # an export is a full copy of personal data
                _print({"exported": args.out, "memories": len(data["memories"]), "tasks": len(data["tasks"])})
            else:
                _print(data)
    elif args.command == "ask":
        result = app.ask(args.message)
        if args.text:
            print(result["answer"])
        else:
            _print(result)
    elif args.command == "think":
        result = app.think(args.message, use_model=not args.no_model)
        if args.text:
            print(result["answer"])
        elif args.json:
            _print(result)
        else:
            _print({k: result[k] for k in ("status", "route", "answer", "objective_id",
                                           "gateway_calls", "memory_writes")})
            _print({"stages": [(s["stage"], s["ms"]) for s in result["stages"]]})
    elif args.command == "context":
        assembled = app.context_assembler.assemble(args.message, budget=args.budget, persist=False)
        _print({"budget": assembled.budget, "used": assembled.used, "sections": assembled.names(),
                "omitted": assembled.omitted, "compressed": assembled.compressed})
        print(assembled.render())
    elif args.command == "vision":
        if args.action == "observations":
            _print(app.perception.observations(limit=20))
        elif args.action == "backends":
            _print(app.perception.backends())
        elif not args.path:
            raise SystemExit("Give a workspace image path")
        elif args.action == "inspect":
            _print(app.perception.inspect(args.path))
        elif args.action == "ocr":
            observation = app.perception.ocr_image(args.path)
            if args.json:
                _print(observation)
            else:
                print(observation["text"] or "(no text found)")
                _print({"observation_id": observation["observation_id"],
                        "backend": observation["backend"],
                        "summary": observation["summary"],
                        "injection_suspected": observation["injection_suspected"]})
        else:
            _print(app.perception.describe(args.path))
    elif args.command == "computer":
        if args.action == "env":
            _print(app.computer.environment().as_dict())
        elif args.action == "plan":
            if not args.argument:
                raise SystemExit("Give a request, e.g. `jarvis computer plan \"run echo hi\"`")
            _print(app.computer.plan(args.argument))
        elif args.action == "run":
            if not args.argument:
                raise SystemExit("Give a request, e.g. `jarvis computer run \"run echo hi\"`")
            report = app.computer.execute(args.argument)
            if args.json:
                _print(report)
            else:
                print(f"session {report['session_id']}: {report['status']}")
                if report["failure"]:
                    print(f"reason: {report['failure']}")
                for item in report["observations"]:
                    step = item["step"]
                    observation = item["observation"]
                    print(f"- {step['adapter']}:{step['action']} -> {observation.get('status')}")
        elif args.action == "browser":
            if not args.argument:
                raise SystemExit("Give an allow-listed URL")
            _print(app.computer.browser_open(args.argument))
        elif args.action == "sessions":
            _print(app.computer.sessions(limit=20))
        else:
            if not args.argument:
                raise SystemExit("Give a session id")
            _print(app.computer.observations(args.argument))
    elif args.command == "research":
        if args.list:
            _print(app.research.list(limit=20))
        elif args.show:
            _print(app.research.show(args.show))
        elif not args.question:
            raise SystemExit("Give a research question, e.g. `jarvis research \"what is ...?\"`")
        else:
            report = app.research.answer(args.question, max_sources=args.max_sources)
            if args.json:
                _print(report.as_dict())
            else:
                print(report.answer)
                _print({"session_id": report.session_id, "status": report.status,
                        "sources": report.metrics.get("sources_fetched"),
                        "claims": len(report.claims), "gaps": report.gaps,
                        "errors": report.errors[:3]})
    elif args.command == "models":
        gateway = app.gateway
        if gateway is None:
            _print({"models": [], "reason": "no model provider is configured; deterministic paths only"})
        else:
            _print({"models": gateway.health(), "metrics": gateway.metrics(),
                    "discovery": gateway.discovery})
    elif args.command == "runs":
        _print(app.pipeline.runs(session_id=args.session, limit=args.limit))
    elif args.command == "chat":
        _chat(app)
    elif args.command == "runtime":
        from .runtime import describe_runtime
        if args.action == "status":
            _print({"inventory": describe_runtime(app.store), **app.runtime.status()})
        elif args.action == "tick":
            _print(app.runtime.tick())
        elif args.action == "start":
            print("Runtime enabled. Ticks are bounded; run `jarvis runtime run` as a service.")
            _print(app.runtime.start())
        elif args.action == "stop":
            _print(app.runtime.stop(reason=args.reason))
        elif args.action == "recover":
            _print(app.runtime.recover())
        else:
            import signal

            if not app.runtime.enabled:
                app.runtime.start()
            stop = app.runtime._stop
            def _stop(signum, frame):  # noqa: ANN001 - signal handler signature
                stop.set()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    signal.signal(sig, _stop)
                except (ValueError, OSError):
                    pass
            print(f"Runtime running every {args.interval}s (Ctrl-C stops). Tick count is persisted.")
            _print(app.runtime.run_forever(interval=args.interval, max_ticks=args.max_ticks))
    elif args.command == "notifications":
        if args.action == "inventory":
            _print(app.notifications.inventory())
        elif args.action == "inbox":
            _print(app.notifications.list(status="queued", limit=args.limit))
        elif args.action == "history":
            _print(app.notifications.history(limit=args.limit))
        elif args.action == "ack":
            if not args.id:
                raise SystemExit("Which notification? pass its id")
            _print(app.notifications.acknowledge(args.id, by="user:cli"))
        elif args.action == "deliver":
            _print(app.notifications.deliver_pending())
        else:
            _print(app.notifications.list(limit=args.limit, min_priority=args.priority))
    elif args.command == "monitors":
        if args.action == "status":
            _print(app.monitors.configuration())
        else:
            if not args.name:
                raise SystemExit("Which source? pass its name (see `jarvis monitors status`)")
            try:
                if args.action == "interval":
                    _print(app.monitors.set_interval(args.name, args.seconds or 60))
                else:
                    _print(app.monitors.set_enabled(args.name, args.action == "enable"))
            except KeyError:
                raise SystemExit(f"Unknown source: {args.name}")
    elif args.command == "attention":
        if args.action == "show":
            from .attention import describe_attention
            _print(describe_attention(app.store))
        else:
            changes = {}
            if args.quiet_hours is not None:
                if args.quiet_hours.lower() in {"off", "none"}:
                    changes["quiet_hours"] = None
                else:
                    start, _, end = args.quiet_hours.partition("-")
                    if not start or not end:
                        raise SystemExit("Use HH:MM-HH:MM or 'off'")
                    changes["quiet_hours"] = [start, end]
            if args.interrupt_from:
                changes["interrupt_from"] = args.interrupt_from
            if args.hourly_budget is not None:
                changes["hourly_budget"] = args.hourly_budget
            if args.voice_channel:
                changes["voice_channel"] = args.voice_channel == "on"
            if args.dry_run:
                changes["dry_run"] = args.dry_run == "on"
            if not changes:
                raise SystemExit("Nothing to change: pass --quiet-hours/--interrupt-from/...")
            _print(app.attention.update(**changes).to_dict())
    elif args.command == "voice":
        if args.action == "status":
            _print(app.voice_backends)
        elif args.action == "say":
            from .voice_io import VoiceUnavailable, describe_voice, speakable

            tts = next((candidate for candidate in (
                __import__("jarvis.voice_io", fromlist=["EspeakTTS"]).EspeakTTS(
                    cache_dir=app.settings.home / "voice_cache"),
                __import__("jarvis.voice_io", fromlist=["PiperTTS"]).PiperTTS(),
                __import__("jarvis.voice_io", fromlist=["TermuxTTS"]).TermuxTTS())
                if candidate.available()[0]), None)
            if tts is None:
                raise SystemExit("No local synthesiser is installed (espeak-ng, piper or Termux). "
                                 "Voice is an interface; text still works.")
            try:
                speech = tts.synthesize(speakable(args.text or ""))
            except VoiceUnavailable as exc:
                raise SystemExit(f"Synthesis failed: {exc}")
            _print({"engine": speech.engine, "bytes": speech.bytes_out,
                    "cached": speech.cached, "path": speech.path})
        elif args.action == "listen":
            from .voice_io import VoiceUnavailable

            try:
                session = app.start_voice_session()
            except VoiceUnavailable as exc:
                raise SystemExit(str(exc))
            try:
                print(session.run_once())
            finally:
                session.close()
        else:
            from .voice import TermuxVoice, probe, voice_loop
            found = probe()
            if not found.available:
                raise SystemExit(f"Voice is unavailable: {found.reason}. Text chat still works: `jarvis chat`.")
            summary = voice_loop(app.ask, TermuxVoice(found), max_turns=args.max_turns)
            if summary["session_id"]:
                app.store.state.end_session(summary["session_id"], "user_exit")
            print(f"Voice session saved ({summary['turns']} turn(s)).")
    elif args.command == "resume":
        print(app.ask("where were we?")["answer"])
    elif args.command == "trace":
        cycle_id = args.cycle_id or store.last_cycle_id()
        cycle = store.cycle(cycle_id) if cycle_id else None
        if not cycle:
            raise SystemExit("No such cycle")
        events = [{k: e[k] for k in ("id", "ts", "kind", "actor", "target", "decision", "operation_id", "memory_id",
                                     "task_id", "goal_id")} for e in store.events.for_cycle(cycle_id)]
        _print({"cycle": cycle, "events": events})
    elif args.command == "events":
        if args.stats:
            _print(app.events_intel.stats())
        elif args.observations:
            _print(app.events_intel.observations(limit=args.limit))
        else:
            _print(store.events.recent(args.limit, include_sensitive=args.include_sensitive))
    elif args.command == "ops":
        _print(store.operations.list(status=args.status, limit=100))
    elif args.command == "approve":
        _print(to_dict(app.tools.approve(args.id, approved_by="user:cli")))
    elif args.command == "deny":
        _print(to_dict(app.tools.deny(args.id)))
    elif args.command == "capabilities" and args.registry:
        from .registry import registry_report

        report = registry_report(app)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n",
                                      encoding="utf-8")
        _print(report)
    elif args.command == "capabilities":
        _print(app.capabilities())
    elif args.command == "identity":
        _print({"identity": app.identity, "runtime_history": store.state.runtime_history()})
    elif args.command == "state":
        _print(app.state())
    elif args.command == "doctor":
        if args.fix_permissions:
            from .util import PRIVATE_DIR_MODE
            make_private(settings.home, PRIVATE_DIR_MODE)
            make_private(store.path)
            for suffix in ("-wal", "-shm"):
                candidate = store.path.with_name(store.path.name + suffix)
                if candidate.exists():
                    make_private(candidate)
        backups = sorted(p.name for p in (settings.home / "backups").glob("*.sqlite3")) if (settings.home / "backups").is_dir() else []
        _print({"integrity": store.integrity(), "migration_at_startup": {
            "from": store.migration.from_version, "to": store.migration.to_version,
            "applied": list(store.migration.applied), "backup": str(store.migration.backup) if store.migration.backup else None},
            "backups": backups, "configuration": settings.describe(), "recovery_at_startup": app.recovery,
            "python": sys.version.split()[0],
            "permissions": {"home": file_mode(settings.home), "database": file_mode(store.path),
                            "note": "home and database should be readable only by you (0o700 / 0o600)"}})
    elif args.command == "pair":
        if args.action == "code":
            scopes = [s.strip() for s in args.scopes.split(",") if s.strip()] or None
            result = app.auth.create_pairing_code(label_hint=args.label, platform=args.platform,
                                                  scopes=scopes, ttl_minutes=args.ttl_minutes)
            _print(result)
        elif args.action == "list":
            _print([c.to_dict() for c in app.auth.list_clients()])
        else:
            client = app.auth.revoke(args.client_id)
            app.reminders.cancel_for_client(client.id)
            app.audio.purge_for_client(client.id)
            _print(client.to_dict())
    elif args.command == "reminder":
        if args.action == "add":
            reminder = app.reminders.create(title=args.title, due_at=args.due_at, notes=args.notes,
                                            created_by="cli", delivery_client_id=args.deliver_to or None)
            _print(reminder.to_dict())
        elif args.action == "list":
            _print([r.to_dict() for r in app.reminders.list_all()])
        else:
            _print([r.to_dict() for r in app.reminders.list_due()])
    elif args.command == "objective":
        if args.list:
            _print(app.objectives.list(status=args.status))
        elif args.show:
            _print(app.objectives.view(args.show))
        elif args.cancel:
            _print(app.objectives.cancel(args.cancel))
        elif args.resume:
            print(app.objectives.resume(args.resume)["answer"])
        else:
            if not args.request:
                raise SystemExit("objective needs a request, e.g. jarvis objective \"what time is it\"")
            kwargs = {"priority": args.priority}
            if args.budget is not None:
                kwargs["budget_seconds"] = args.budget
            if args.deadline:
                kwargs["deadline"] = args.deadline
            if args.plan_only:
                record = app.objectives.create(args.request, **kwargs)
                view = app.objectives.view(record.id)
            else:
                view = app.objectives.submit(args.request, **kwargs)
            if args.json:
                _print(view)
            else:
                print(view["answer"])
                print(f"objective {view['objective']['id']}  outcome={view['objective']['outcome']}"
                      f"  plan={view['objective']['plan_id']}")
    elif args.command == "schedule":
        schedules = app.scheduler.schedules
        if args.action == "add":
            if not args.value:
                raise SystemExit("schedule add needs a request, e.g. jarvis schedule add \"what time is it\" --cadence daily")
            schedule = schedules.create(
                args.value, cadence=args.cadence, first_run_at=args.at, priority=args.priority,
                max_runs=args.max_runs, deadline_minutes=args.deadline_minutes,
                budget_seconds=args.budget)
            _print(schedule.to_dict())
        elif args.action == "list":
            _print([s.to_dict() for s in schedules.list()])
        elif args.action in {"show", "pause", "resume", "cancel"}:
            if not args.value:
                raise SystemExit(f"schedule {args.action} needs a schedule id")
            if args.action == "show":
                schedule = schedules.get(args.value)
                _print({"schedule": schedule.to_dict(),
                        "objectives": [o for o in app.objectives.list(limit=50)
                                       if o.get("schedule_id") == schedule.id]})
            else:
                _print(getattr(schedules, args.action)(args.value).to_dict())
        elif args.action == "tick":
            _print(app.scheduler.tick())
        else:
            for report in app.scheduler.run_forever(interval_seconds=args.interval,
                                                    max_ticks=args.ticks):
                _print(report)
    elif args.command == "plan":
        if args.action == "list":
            _print([p.to_dict() for p in app.plans.list_plans()])
        elif args.action == "show":
            _print(app.plans.get_plan(args.plan_id).to_dict())
        else:
            _print(app.plan_executor.execute(args.plan_id).to_dict())
    elif args.command == "serve":
        _run_service(app, settings, host=args.host or settings.host, port=args.port or settings.port,
                     start_runtime=not args.no_runtime, open_browser=False,
                     enable_runtime=False, runtime_interval=30.0)
    elif args.command == "up":
        _run_service(app, settings, host=args.host or settings.host, port=args.port or settings.port,
                     start_runtime=not args.no_runtime, open_browser=args.open,
                     enable_runtime=True, runtime_interval=args.interval,
                     force_runtime=bool(getattr(args, "runtime", False)))
    elif args.command == "ui":
        from .api import load_or_create_token

        token, token_path = load_or_create_token(settings.home)
        host, port = args.host or settings.host, args.port or settings.port
        shown = f"[{host}]" if ":" in host else host
        interactive = sys.stdout.isatty()
        url = f"http://{shown}:{port}/ui" + (f"#token={token}" if interactive else "")
        _print({"dashboard": url, "token_file": str(token_path),
                "api": f"http://{shown}:{port}/v1/status",
                "note": "start `jarvis up` first if nothing is listening; paste the token from token_file "
                        "if the link has no fragment (stdout is not a terminal)"})
        if args.open:
            import webbrowser
            webbrowser.open(f"http://{shown}:{port}/ui#token={token}")
    elif args.command == "diagnostics":
        from .diagnostics import diagnose, summarise

        report = diagnose(app)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n",
                                      encoding="utf-8")
        _print(report if args.full else summarise(report))
    elif args.command == "backup":
        from .backup import create_backup

        _print(create_backup(store, Path(args.out) if args.out else None))

if __name__ == "__main__":
    main()
