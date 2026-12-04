"""Unified diagnostics (Mission 011).

One place to answer "how is JARVIS doing right now?" without guessing. Everything here is read
from live state: the runtime's own status, the objective store, the scheduler, memory, the monitor
registry, the notification queue, the voice inventory, the capability report and the process/database
resources. Nothing is estimated and nothing is invented; an unavailable subsystem appears with the
reason it gave.

``health.issues`` is deliberately conservative: only things that are actually wrong (integrity
failure, a source that keeps failing, a stuck runtime) are ``error``/``warning``. Absent hardware
(no microphone, no model provider) is reported as ``info`` because it is a property of this machine,
not a fault in JARVIS.
"""
from __future__ import annotations

import os
import sys
import time

try:                                    # POSIX only: Windows CPython ships no `resource` module
    import resource
except ImportError:                     # pragma: no cover - Windows
    resource = None                      # type: ignore[assignment]
from pathlib import Path
from typing import Any

from .attention import PRIORITIES, describe_attention
from .runtime import describe_runtime
from .util import parse_iso, to_iso, utc_now
from .voice_io import summarise_voice

FAILURE_EVENT_KINDS = (
    "runtime.phase_failed", "event.escalation_failed", "objective.recovery_failed",
    "tool.failed", "operation.failed", "provider.error", "voice.error", "monitor.error",
    "pipeline.failed", "notification.delivery_failed",
)


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _rss_mb() -> float | None:
    """Resident memory in MiB, or ``None`` where the platform does not expose it.

    Linux reads VmRSS; macOS reports bytes from ``ru_maxrss``; Windows has neither /proc nor the
    ``resource`` module, so it returns ``None`` and diagnostics reports the field as unavailable
    instead of inventing a number. (Mission 016: this file used to import ``resource`` unconditionally
    and call ``os.uname()``, which made `jarvis diagnostics` and `/v1/diagnostics` fail on Windows.)
    """
    status = Path("/proc/self/status")
    if status.exists():
        try:
            for line in status.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
        except OSError:
            pass
    if resource is None:                    # Windows
        return None
    peak = getattr(resource.getrusage(resource.RUSAGE_SELF), "ru_maxrss", None)
    if peak is None:
        return None
    return round(peak / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 1)


def _threads() -> int | None:
    for path in (Path("/proc/self/status"),):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("Threads:"):
                    return int(line.split()[1])
        except (OSError, ValueError):
            continue
    return None


def _cpu_seconds() -> float | None:
    if resource is None:                    # Windows
        return None
    try:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return round(usage.ru_utime + usage.ru_stime, 2)
    except (OSError, ValueError):
        return None


def _db_bytes(path: Path) -> dict[str, Any]:
    sizes = {}
    if path.exists():
        sizes["main"] = path.stat().st_size
    for suffix in ("-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            sizes[suffix.lstrip("-")] = candidate.stat().st_size
    return {"files": {k: v for k, v in sizes.items()},
            "total_bytes": sum(sizes.values()),
            "total_mb": round(sum(sizes.values()) / (1024 * 1024), 2),
            "path": str(path)}


def _objective_summary(app) -> dict[str, Any]:
    statuses: dict[str, int] = {}
    outcomes: dict[str, int] = {}
    with app.store.read() as db:
        for row in db.execute("SELECT status, COUNT(*) AS n FROM objectives GROUP BY status"):
            statuses[row["status"]] = row["n"]
        for row in db.execute("SELECT outcome, COUNT(*) AS n FROM objectives WHERE outcome IS NOT NULL "
                              "GROUP BY outcome"):
            outcomes[row["outcome"]] = row["n"]
        stalled = db.execute(
            "SELECT COUNT(*) AS n FROM objectives WHERE outcome IS NULL AND updated_at <= ?",
            (to_iso(app.store.now().replace(microsecond=0)),)).fetchone()["n"]
        total = db.execute("SELECT COUNT(*) AS n FROM objectives").fetchone()["n"]
    return {"total": total, "by_status": statuses, "by_outcome": outcomes,
            "unfinished": [o.to_dict() for o in app.objectives.objectives.unfinished(limit=20)],
            "needs_approval": outcomes.get("needs_approval", 0),
            "stalled_candidates": stalled}


def _scheduler_summary(app) -> dict[str, Any]:
    schedules = app.scheduler.schedules.list(limit=200)
    counts: dict[str, int] = {}
    for schedule in schedules:
        counts[schedule.status] = counts.get(schedule.status, 0) + 1
    due = []
    try:
        due = [s.id for s in app.scheduler.schedules.due(limit=10)]
    except Exception:  # noqa: BLE001 - diagnostics must never fail the caller
        due = []
    return {"schedules": counts, "total": len(schedules), "due_now": len(due),
            "interval_seconds": getattr(app.settings, "scheduler_interval", None)}


def _memory_summary(app) -> dict[str, Any]:
    with app.store.read() as db:
        active = db.execute("SELECT COUNT(*) AS n FROM memory_items WHERE status='active'").fetchone()["n"]
        archived = db.execute("SELECT COUNT(*) AS n FROM memory_items WHERE status='archived'").fetchone()["n"]
        conflicts = db.execute("SELECT COUNT(*) AS n FROM memory_conflicts").fetchone()["n"] \
            if _has_table(db, "memory_conflicts") else 0
        entities = db.execute("SELECT COUNT(*) AS n FROM memory_entities").fetchone()["n"] \
            if _has_table(db, "memory_entities") else 0
    return {"active": active, "archived": archived, "conflicts": conflicts, "entities": entities,
            "fts5": bool(app.store.fts5), "embeddings": getattr(app.recall, "embeddings", None) is not None}


def _has_table(db, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _notifications_summary(app) -> dict[str, Any]:
    with app.store.read() as db:
        counts: dict[str, int] = {}
        for row in db.execute("SELECT status, COUNT(*) AS n FROM notifications GROUP BY status"):
            counts[row["status"]] = row["n"]
        deliveries = {row["status"]: row["n"] for row in db.execute(
            "SELECT status, COUNT(*) AS n FROM notification_deliveries GROUP BY status")}
        observations = {row["status"]: row["n"] for row in db.execute(
            "SELECT status, COUNT(*) AS n FROM event_observations GROUP BY status")}
        events_recent = db.execute(
            "SELECT COUNT(*) AS n FROM event_observations WHERE observed_at >= ?",
            (to_iso(app.store.now().replace(microsecond=0)),)).fetchone()["n"]
    return {"by_status": counts, "deliveries": deliveries, "observations": observations,
            "inventory": app.notifications.inventory(),
            "pending": counts.get("queued", 0), "events_recent": events_recent}


def _monitors_summary(app) -> dict[str, Any]:
    rows = app.monitors.configuration()
    return {
        "sources": [{"name": row["name"], "kind": row["kind"], "enabled": row["enabled"],
                     "available": row["available"], "last_error": row["last_error"],
                     "failures": row["consecutive_failures"], "interval": row["interval_seconds"],
                     "permission": row["permission"]} for row in rows],
        "enabled": [row["name"] for row in rows if row["enabled"]],
        "failing": [row["name"] for row in rows if row["consecutive_failures"] > 0],
        "unavailable": [row["name"] for row in rows if not row["available"]],
    }


def _voice_summary(app) -> dict[str, Any]:
    inventory = summarise_voice(app.settings)
    session = None
    try:
        session = app.start_voice_session()
        available = True
        reason = ""
    except Exception as exc:  # noqa: BLE001 - absence is a valid answer
        available = False
        reason = str(exc)
    finally:
        if session is not None:
            session.close()
    return {"available": available, "reason": reason,
            "components": inventory["components"],
            "engines": inventory["engines"],
            "privacy": inventory.get("privacy", {}),
            "activation": inventory.get("activation", {})}


def _capabilities_summary(app) -> dict[str, Any]:
    report = app.capabilities()
    tools = report.get("tools", [])
    registry = report.get("registry", {})
    return {"tools": len(tools), "tool_names": [t["name"] for t in tools],
            "unavailable": report.get("not_implemented", {}),
            "interfaces": report.get("interfaces", {}),
            "provider": report.get("provider", {}),
            "risk_counts": _count_by(tools, "risk"),
            "registry": {"counts": registry.get("counts", {}),
                         "unavailable": [c["name"] for c in registry.get("capabilities", [])
                                         if c.get("status") != "available"]}}


def _count_by(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(key, ""))
        counts[value] = counts.get(value, 0) + 1
    return counts


def _recent_failures(app, limit: int = 10) -> list[dict[str, Any]]:
    events = app.store.events.recent(limit=200, kinds=FAILURE_EVENT_KINDS)
    return [{"ts": event["ts"], "kind": event["kind"], "target": event["target"],
             "decision": event["decision"], "text": event["text"]} for event in events[:limit]]


def diagnose(app) -> dict[str, Any]:
    """Aggregate health across every subsystem, with honest issue severities."""
    started = time.perf_counter()
    runtime_status = app.runtime.status()
    integrity = app.store.integrity()
    db = _db_bytes(Path(app.store.path))
    recovery = getattr(app, "recovery", {}) or {}
    failures = _recent_failures(app)
    monitors = _monitors_summary(app)
    objectives = _objective_summary(app)
    notifications = _notifications_summary(app)
    voice = _voice_summary(app)
    scheduler = _scheduler_summary(app)
    memory = _memory_summary(app)

    issues: list[dict[str, str]] = []

    def issue(severity: str, area: str, message: str) -> None:
        issues.append({"severity": severity, "area": area, "message": message})

    if integrity.get("quick_check") not in {"ok", None}:
        issue("error", "database", f"integrity check reports {integrity.get('quick_check')!r}")
    if integrity.get("foreign_key_violations"):
        issue("error", "database", f"{integrity['foreign_key_violations']} foreign-key violation(s)")
    if not runtime_status.get("enabled"):
        issue("info", "runtime", "proactive runtime is paused (kill switch); text and API still work")
    failing = [row for row in monitors["sources"] if row["failures"] > 0 and row["enabled"]]
    for row in failing:
        issue("warning", "monitoring", f"source {row['name']} failed {row['failures']} time(s): {row['last_error']}")
    if objectives["needs_approval"]:
        issue("info", "objectives", f"{objectives['needs_approval']} objective(s) waiting for owner approval")
    interrupted = len(app.store.operations.list(status="interrupted", limit=20))
    if interrupted:
        issue("warning", "operations", f"{interrupted} operation(s) were interrupted by a crash; outcomes unknown")
    if not voice["available"]:
        issue("info", "voice", voice["reason"] or "voice is unavailable on this machine")
    provider = _capabilities_summary(app)["provider"]
    if provider.get("status") != "configured":
        issue("info", "model", "no model provider configured: deterministic responses only")
    if db["total_mb"] > 512:
        issue("warning", "database", f"database is {db['total_mb']} MB; consider `jarvis memory consolidate`")
    recently_failed = [f for f in failures if f["kind"] == "runtime.phase_failed"]
    if recently_failed:
        issue("warning", "runtime", f"{len(recently_failed)} runtime phase failure(s) in the recent event log")

    severities = {item["severity"] for item in issues}
    overall = "error" if "error" in severities else ("warning" if "warning" in severities else "ok")
    result = {
        "generated_at": to_iso(utc_now()),
        "version": __import__("jarvis").__version__,
        "schema_version": app.store.schema_version,
        "health": {"status": overall, "issues": issues},
        "runtime": {**describe_runtime(app.store), **runtime_status},
        "scheduler": scheduler,
        "objectives": objectives,
        "memory": memory,
        "monitors": monitors,
        "notifications": notifications,
        "attention": describe_attention(app.store),
        "voice": voice,
        "capabilities": _capabilities_summary(app),
        "resources": {
            "rss_mb": _rss_mb(), "threads": _threads(), "cpu_seconds": _cpu_seconds(),
            "load1": round(os.getloadavg()[0], 2) if hasattr(os, "getloadavg") else None,
            "database": db, "pid": os.getpid(),
            "home": str(app.settings.home), "workspace": str(app.settings.workspace),
        },
        "failures": {"recent": failures,
                     "interrupted_operations": interrupted,
                     "failed_ticks": runtime_status.get("ticks", {}).get("failed", 0)},
        "recovery": recovery,
        "priorities": list(PRIORITIES),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    return result


def summarise(report: dict[str, Any]) -> dict[str, Any]:
    """The short form printed by ``jarvis diagnostics``."""
    runtime = report["runtime"]
    return {
        "version": report["version"],
        "schema_version": report["schema_version"],
        "health": report["health"]["status"],
        "issues": report["health"]["issues"],
        "runtime": {"enabled": runtime.get("enabled"),
                    "ticks": (runtime.get("ticks") or {}).get("total"),
                    "failed_ticks": (runtime.get("ticks") or {}).get("failed"),
                    "delivery": runtime.get("delivery_guarantee", runtime.get("delivery"))},
        "objectives": {"total": report["objectives"]["total"],
                       "needs_approval": report["objectives"]["needs_approval"]},
        "memory": report["memory"],
        "monitoring": {"enabled": report["monitors"]["enabled"],
                       "failing": report["monitors"]["failing"]},
        "notifications": {"pending": report["notifications"]["pending"],
                          "inventory": report["notifications"]["inventory"]},
        "voice": {"available": report["voice"]["available"], "reason": report["voice"]["reason"]},
        "resources": {k: report["resources"][k] for k in ("rss_mb", "threads", "database")},
        "recent_failures": len(report["failures"]["recent"]),
        "generated_at": report["generated_at"],
    }
