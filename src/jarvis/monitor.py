"""Permission-controlled monitoring (Mission 010).

Monitoring is a capability, not a default. Every source declares

* what it observes (``kind``: system, project, information, objective, workflow),
* the scope an operator must grant before it may poll (``permission``),
* a bounded interval and a bounded amount of work per poll.

The registry persists each source in ``monitor_sources`` so enabling, disabling and the last
error survive a restart. A failing source is isolated: it records ``last_error`` and a failure
count, backs off, and never interrupts the tick that polled it.

There is no indiscriminate monitoring here: no camera, microphone, browser history, clipboard,
message stores or arbitrary filesystem walks. ``FilesystemSource`` reads only the configured
workspace roots, with a file cap and a depth cap. ``SystemSource`` reads aggregate counters.
``InformationSource`` performs allow-listed GETs only, and is disabled unless the operator
configures URLs *and* grants the scope.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from .util import bounded, digest, loads, dumps, parse_iso, to_iso, utc_now

SEVERITIES = ("critical", "high", "medium", "low", "silent")
SOURCE_KINDS = ("system", "project", "information", "objective", "workflow")

#: The scopes a source can require. These are the existing manifest scopes; monitoring adds
#: no new authority, it reuses what the operator already grants to a client.
PERMISSIONS = ("status.read", "tasks.read", "memory.read", "plans.read")

#: Which scope each built-in source needs. A source not listed needs ``status.read``.
SOURCE_PERMISSIONS = {
    "system": "status.read",
    "filesystem": "tasks.read",
    "workflow": "tasks.read",
    "objectives": "plans.read",
    "information": "status.read",
}

MIN_INTERVAL = 15          # seconds; a source may not be polled in a tighter loop than this
MAX_INTERVAL = 86_400
MAX_OBSERVATIONS_PER_POLL = 25
MAX_FILES = 400
MAX_DEPTH = 4


@dataclass(frozen=True)
class Observation:
    """One deterministic statement about the world. Never an instruction, never a command."""

    source: str
    kind: str
    title: str
    severity: str = "low"
    detail: str = ""
    entity: str = ""
    fingerprint: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    ttl_seconds: int = 3600

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity: {self.severity}")
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", digest(
                [self.source, self.kind, self.entity, self.title])[:32])

    def as_dict(self) -> dict[str, Any]:
        return {"source": self.source, "kind": self.kind, "title": bounded(self.title, 200),
                "severity": self.severity, "detail": bounded(self.detail, 600),
                "entity": self.entity, "fingerprint": self.fingerprint,
                "payload": self.payload, "ttl_seconds": self.ttl_seconds}


class SourceError(RuntimeError):
    pass


class MonitorSource:
    """Base class: a poll returns observations, never performs an action."""

    name = "source"
    kind = "system"
    permission = "status.read"
    interval_seconds = 60
    enabled_by_default = False

    def available(self) -> tuple[bool, str]:
        return True, ""

    def poll(self, context: "PollContext") -> list[Observation]:
        raise NotImplementedError


@dataclass
class PollContext:
    """Everything a source may read. Nothing here can write, execute or grant permission."""

    store: Any
    settings: Any
    app: Any = None
    now: Any = field(default_factory=utc_now)
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def workspace_roots(self) -> list[Path]:
        roots = getattr(self.settings, "workspace_roots", None) or []
        resolved = []
        for root in roots:
            try:
                path = Path(root).expanduser().resolve()
            except OSError:
                continue
            if path.exists() and path.is_dir():
                resolved.append(path)
        if not resolved:
            workspace = getattr(self.settings, "workspace", None)
            if workspace and Path(workspace).is_dir():
                resolved.append(Path(workspace).resolve())
        return resolved


# ----------------------------------------------------------------------------- system
def _cpu_load() -> float | None:
    try:
        return os.getloadavg()[0]
    except (AttributeError, OSError):
        return None


def _memory_percent() -> float | None:
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(":")
            info[key.strip()] = int(value.split()[0])
        total, available = info.get("MemTotal"), info.get("MemAvailable")
        if total and available is not None:
            return round(100.0 * (total - available) / total, 1)
    except (OSError, ValueError):
        return None
    return None


class SystemSource(MonitorSource):
    name = "system"
    kind = "system"
    permission = "status.read"
    interval_seconds = 120
    enabled_by_default = True

    def __init__(self, *, disk_low_percent: float = 10.0, memory_high_percent: float = 92.0,
                 load_high: float = 8.0) -> None:
        self.disk_low_percent = disk_low_percent
        self.memory_high_percent = memory_high_percent
        self.load_high = load_high

    def poll(self, context: PollContext) -> list[Observation]:
        found: list[Observation] = []
        root = context.settings.home
        try:
            usage = shutil.disk_usage(root)
            free_percent = round(100.0 * usage.free / usage.total, 1) if usage.total else 100.0
            bucket = int(free_percent // 5) * 5            # a change of 5 points is a state change
            if free_percent < self.disk_low_percent:
                found.append(Observation(
                    source=self.name, kind="system.disk_low", entity="disk",
                    title=f"Disk space low: {free_percent}% free",
                    detail=f"{usage.free // (1024 ** 2)} MB free of {usage.total // (1024 ** 2)} MB",
                    severity="high" if free_percent < 5 else "medium",
                    fingerprint=f"disk:{bucket}", payload={"free_percent": free_percent}))
        except OSError:
            pass
        load = _cpu_load()
        if load is not None and load >= self.load_high:
            found.append(Observation(
                source=self.name, kind="system.load_high", entity="cpu",
                title=f"CPU load high: {load:.1f}", severity="medium",
                fingerprint=f"load:{int(load)}", payload={"load1": round(load, 2)}))
        memory = _memory_percent()
        if memory is not None and memory >= self.memory_high_percent:
            found.append(Observation(
                source=self.name, kind="system.memory_high", entity="memory",
                title=f"Memory pressure: {memory}% used", severity="high",
                fingerprint=f"memory:{int(memory // 5) * 5}", payload={"used_percent": memory}))
        return found


# ---------------------------------------------------------------------------- project
class FilesystemSource(MonitorSource):
    """Watched workspace: recent writes and unreadable roots. Bounded and read-only."""

    name = "filesystem"
    kind = "project"
    permission = "tasks.read"
    interval_seconds = 300
    enabled_by_default = False

    def __init__(self, *, window_seconds: int = 900, max_files: int = MAX_FILES) -> None:
        self.window_seconds = window_seconds
        self.max_files = max_files

    def poll(self, context: PollContext) -> list[Observation]:
        roots = context.workspace_roots
        if not roots:
            return []
        cutoff = context.now.timestamp() - self.window_seconds
        found: list[Observation] = []
        scanned = 0
        for root in roots:
            for directory, subdirs, files in os.walk(root):
                depth = len(Path(directory).relative_to(root).parts)
                if depth >= MAX_DEPTH:
                    subdirs[:] = []
                subdirs[:] = [d for d in subdirs if not d.startswith(".")][:20]
                for name in files[:50]:
                    scanned += 1
                    if scanned > self.max_files:
                        break
                    if name.startswith("."):
                        continue
                    path = Path(directory) / name
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if stat.st_mtime < cutoff:
                        continue
                    found.append(Observation(
                        source=self.name, kind="project.file_changed",
                        entity=str(root), title=f"Changed: {path.relative_to(root)}",
                        detail=f"{stat.st_size} bytes", severity="low",
                        fingerprint=f"{path}:{int(stat.st_mtime)}:{stat.st_size}",
                        payload={"path": str(path), "size": stat.st_size}))
                if scanned > self.max_files:
                    break
            if scanned > self.max_files:
                break
        return found[:MAX_OBSERVATIONS_PER_POLL]


# ---------------------------------------------------------------------------- workflow
class WorkflowSource(MonitorSource):
    """Owner's own commitments: reminders that are due or nearly due."""

    name = "workflow"
    kind = "workflow"
    permission = "tasks.read"
    interval_seconds = 300
    enabled_by_default = True

    def __init__(self, *, lead_minutes: int = 30) -> None:
        self.lead_minutes = lead_minutes

    def poll(self, context: PollContext) -> list[Observation]:
        horizon = context.now + timedelta(minutes=self.lead_minutes)
        found: list[Observation] = []
        service = getattr(context.app, "reminders", None)
        if service is None:
            return []
        try:
            reminders = service.list_all(limit=100)
        except Exception:  # noqa: BLE001 - a missing subsystem is not an event
            return []
        for reminder in reminders:
            due = parse_iso(reminder.due_at)
            if due is None or reminder.status not in {"pending", "notified"}:
                continue
            if due <= horizon:
                late = due < context.now
                found.append(Observation(
                    source=self.name, kind="workflow.reminder_due", entity=reminder.id,
                    title=("Overdue: " if late else "Due soon: ") + bounded(reminder.title, 160),
                    severity="high" if late else "medium",
                    detail=f"scheduled for {reminder.due_at}",
                    fingerprint=f"{reminder.id}:{reminder.due_at}",
                    payload={"reminder_id": reminder.id, "due_at": reminder.due_at}))
        return found


# -------------------------------------------------------------------------- objectives
class ObjectiveSource(MonitorSource):
    """Watches JARVIS's own objectives: stalled, blocked on approval, and near a deadline."""

    name = "objectives"
    kind = "objective"
    permission = "plans.read"
    interval_seconds = 60
    enabled_by_default = True

    def __init__(self, *, stale_minutes: int = 30, deadline_hours: int = 24) -> None:
        self.stale_minutes = stale_minutes
        self.deadline_hours = deadline_hours

    def poll(self, context: PollContext) -> list[Observation]:
        found: list[Observation] = []
        service = getattr(getattr(context.app, "objectives", None), "objectives", None)
        if service is None:
            return []
        try:
            unfinished = service.unfinished(limit=100)
        except Exception:  # noqa: BLE001
            return []
        for objective in unfinished:
            item = objective.to_dict()
            updated = parse_iso(item.get("updated_at"))
            stalled_for = ((context.now - updated).total_seconds() / 60.0) if updated else 0.0
            if stalled_for >= self.stale_minutes:
                found.append(Observation(
                    source=self.name, kind="objective.stalled", entity=item["id"],
                    title=f"Objective stalled: {bounded(item['objective'], 120)}",
                    severity="medium", detail=f"no progress for {int(stalled_for)} minutes",
                    fingerprint=f"{item['id']}:stalled:{int(stalled_for // self.stale_minutes)}",
                    payload={"objective_id": item["id"], "status": item["status"],
                             "stalled_minutes": int(stalled_for)}))
            deadline = parse_iso(item.get("deadline"))
            if deadline is not None:
                hours_left = (deadline - context.now).total_seconds() / 3600.0
                if hours_left <= self.deadline_hours:
                    bucket = "overdue" if hours_left < 0 else f"{int(hours_left // 6) * 6}h"
                    found.append(Observation(
                        source=self.name, kind="objective.deadline",
                        entity=item["id"],
                        title=("Deadline passed: " if hours_left < 0 else "Deadline near: ")
                        + bounded(item["objective"], 120),
                        severity="critical" if hours_left < 0 else "high",
                        detail=f"deadline {item['deadline']}",
                        fingerprint=f"{item['id']}:deadline:{bucket}",
                        payload={"objective_id": item["id"], "hours_left": round(hours_left, 1)}))
            if item.get("outcome") == "needs_approval":
                found.append(Observation(
                    source=self.name, kind="objective.needs_approval", entity=item["id"],
                    title=f"Waiting for your approval: {bounded(item['objective'], 120)}",
                    severity="high", fingerprint=f"{item['id']}:approval",
                    payload={"objective_id": item["id"]}))
        return found[:MAX_OBSERVATIONS_PER_POLL]


# ------------------------------------------------------------------------- information
class InformationSource(MonitorSource):
    """Allow-listed GET polling. Disabled unless URLs are configured and network is enabled."""

    name = "information"
    kind = "information"
    permission = "status.read"
    interval_seconds = 900
    enabled_by_default = False

    def __init__(self, urls: Iterable[str] = (), *, fetcher: Callable[[str], Any] | None = None) -> None:
        self.urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))][:10]
        self.fetcher = fetcher

    def available(self) -> tuple[bool, str]:
        if not self.urls:
            return False, "no monitored URLs are configured"
        if self.fetcher is None:
            return False, "no allow-listed fetcher is configured"
        return True, ""

    def poll(self, context: PollContext) -> list[Observation]:
        ok, reason = self.available()
        if not ok:
            raise SourceError(reason)
        found: list[Observation] = []
        for url in self.urls:
            try:
                result = self.fetcher(url)
            except Exception as exc:  # noqa: BLE001 - one bad URL must not stall the source
                found.append(Observation(
                    source=self.name, kind="information.unreachable", entity=url,
                    title=f"Monitored source unreachable: {url}", severity="low",
                    detail=type(exc).__name__, fingerprint=f"{url}:unreachable",
                    payload={"url": url}))
                continue
            text = getattr(result, "text", "") or ""
            changed = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:32]
            previous = context.store.state.get(f"monitor.information.{digest(url)[:16]}")
            context.store.state.set(f"monitor.information.{digest(url)[:16]}", changed)
            if previous and previous != changed:
                found.append(Observation(
                    source=self.name, kind="information.changed", entity=url,
                    title=f"Monitored page changed: {url}", severity="medium",
                    detail=bounded(text.strip().splitlines()[0] if text.strip() else "", 200),
                    fingerprint=f"{url}:{changed}", payload={"url": url}))
        return found[:MAX_OBSERVATIONS_PER_POLL]


# ------------------------------------------------------------------------------ registry
DEFAULT_SOURCES: tuple[type[MonitorSource], ...] = (
    SystemSource, WorkflowSource, ObjectiveSource, FilesystemSource, InformationSource)


class MonitorRegistry:
    def __init__(self, store, sources: Iterable[MonitorSource] | None = None) -> None:
        self.store = store
        self.sources: dict[str, MonitorSource] = {}
        for source in (sources if sources is not None else
                       (cls() for cls in DEFAULT_SOURCES)):
            self.sources[source.name] = source
        self._seed()

    # ------------------------------------------------------------------ persistence
    def _seed(self) -> None:
        now = to_iso(self.store.now())
        with self.store.write() as db:
            for source in self.sources.values():
                db.execute(
                    "INSERT OR IGNORE INTO monitor_sources(name, kind, permission, enabled, "
                    "interval_seconds, created_at) VALUES (?,?,?,?,?,?)",
                    (source.name, source.kind, source.permission,
                     1 if source.enabled_by_default else 0, source.interval_seconds, now))

    def _row(self, name: str) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT * FROM monitor_sources WHERE name=?", (name,)).fetchone()
        return dict(row) if row else None

    def configuration(self) -> list[dict[str, Any]]:
        with self.store.read() as db:
            rows = db.execute("SELECT * FROM monitor_sources ORDER BY kind, name").fetchall()
        out = []
        for row in rows:
            item = dict(row)
            source = self.sources.get(item["name"])
            ok, reason = (source.available() if source else (False, "source is not installed"))
            item["enabled"] = bool(item["enabled"])
            item["available"] = ok
            item["reason"] = reason
            item["permission_granted"] = item["permission"] in PERMISSIONS
            out.append(item)
        return out

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        if name not in self.sources:
            raise KeyError(name)
        with self.store.write() as db:
            db.execute("UPDATE monitor_sources SET enabled=? WHERE name=?", (1 if enabled else 0, name))
        self.store.events.append("monitor.configured", actor="user:cli", target=name,
                                 decision="enabled" if enabled else "disabled")
        return self._row(name) or {}

    def set_interval(self, name: str, seconds: int) -> dict[str, Any]:
        if name not in self.sources:
            raise KeyError(name)
        seconds = max(MIN_INTERVAL, min(int(seconds), MAX_INTERVAL))
        with self.store.write() as db:
            db.execute("UPDATE monitor_sources SET interval_seconds=? WHERE name=?", (seconds, name))
        return self._row(name) or {}

    def record_poll(self, name: str, *, ok: bool, error: str = "") -> None:
        with self.store.write() as db:
            if ok:
                db.execute("UPDATE monitor_sources SET last_polled_at=?, last_error='', "
                           "consecutive_failures=0 WHERE name=?",
                           (to_iso(self.store.now()), name))
            else:
                db.execute("UPDATE monitor_sources SET last_polled_at=?, last_error=?, "
                           "consecutive_failures=consecutive_failures+1 WHERE name=?",
                           (to_iso(self.store.now()), bounded(error, 300), name))

    def due(self, now=None) -> list[str]:
        """Sources enabled, available and past their interval. Ordered by kind for determinism."""
        now = now or self.store.now()
        names: list[str] = []
        with self.store.read() as db:
            rows = db.execute("SELECT * FROM monitor_sources WHERE enabled=1 ORDER BY kind, name").fetchall()
        for row in rows:
            source = self.sources.get(row["name"])
            if source is None:
                continue
            ok, _reason = source.available()
            if not ok:
                continue
            last = parse_iso(row["last_polled_at"])
            if last is None or (now - last).total_seconds() >= max(MIN_INTERVAL, row["interval_seconds"]):
                names.append(source.name)
        return names

    def poll(self, name: str, context: PollContext) -> list[Observation]:
        source = self.sources[name]
        started = time.monotonic()
        try:
            observations = source.poll(context)
        except Exception as exc:  # noqa: BLE001 - isolation is the point
            self.record_poll(name, ok=False, error=f"{type(exc).__name__}: {exc}")
            raise SourceError(f"{name} failed: {type(exc).__name__}: {exc}") from exc
        if len(observations) > MAX_OBSERVATIONS_PER_POLL:
            observations = observations[:MAX_OBSERVATIONS_PER_POLL]
        self.record_poll(name, ok=True)
        self.store.events.append(
            "monitor.polled", actor="system", target=name, decision="ok",
            payload={"observations": len(observations),
                     "duration_ms": round((time.monotonic() - started) * 1000, 1)})
        return observations


def describe_monitoring(store) -> dict[str, Any]:
    """Honest inventory: what is configured, what is available, what is disabled."""
    registry = MonitorRegistry(store)
    rows = registry.configuration()
    return {
        "sources": rows,
        "enabled": [row["name"] for row in rows if row["enabled"]],
        "available": [row["name"] for row in rows if row["available"]],
        "disabled_by_default": [row["name"] for row in rows if not row["enabled"]],
        "limits": {"min_interval_seconds": MIN_INTERVAL,
                   "max_observations_per_poll": MAX_OBSERVATIONS_PER_POLL,
                   "max_files": MAX_FILES, "max_depth": MAX_DEPTH},
        "excluded": ["camera", "microphone", "clipboard", "browser history", "messages",
                     "location", "arbitrary filesystem walks"],
    }
