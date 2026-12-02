"""The always-on runtime (Mission 010).

The runtime is a background service, not an infinite loop inside the interface. One ``tick`` is
a bounded unit of work: dispatch due schedules, poll sources that are due, run events through the
sixteen-step pipeline, deliver and batch notifications, watch objectives, then persist what
happened. ``run_forever`` simply repeats ticks with a sleep between them, leasing the runtime so
two daemons cannot both act.

What a tick does *not* do
-------------------------
It does not call a language model on every pass. Classification, filtering, deduplication,
prioritisation and routing are deterministic. A model is reached only when a high-severity event
(or a stalled objective that has failed to progress repeatedly) justifies a bounded objective,
and only while the model budget lasts. Tests assert that a quiet tick performs zero model calls.

Reliability
-----------
* A source failure, a broken channel or a raised exception inside one phase is caught, recorded,
  and does not stop the tick or the loop.
* Tick state and the paused flag live in ``state_kv`` and ``runtime_ticks``, so a restart resumes
  the same queue, the same objective watch and the same tick number.
* The runtime lease makes a second daemon a no-op rather than a duplicate actor.

Honesty
-------
Delivery is at-least-once. A crash after a channel accepted a notification can repeat it; the
delivery rows make that visible, and no interface claims exactly-once.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable

from .attention import AttentionPolicy, describe_attention
from .events_intel import EventPipeline
from .leases import LeaseError, LeaseStore
from .monitor import MonitorRegistry, PollContext, describe_monitoring
from .notifications import NotificationService, default_channels
from .util import bounded, loads, parse_iso, to_iso

LEASE_NAMESPACE = "runtime/daemon"
LEASE_TTL_SECONDS = 120
DEFAULT_INTERVAL = 30.0
MIN_INTERVAL = 5.0
MAX_INTERVAL = 3600.0
MAX_MODEL_ESCALATIONS_PER_HOUR = 6
DEFAULT_STALL_MINUTES = 30
MAX_BACKOFF_SECONDS = 3600
MAX_POLLS_PER_TICK = 6
MAX_TICKS_PER_DAY = 86_400


class RuntimeError_(RuntimeError):
    """Raised when the runtime cannot honour a request (e.g. it is paused)."""


@dataclass
class TickReport:
    tick_no: int
    outcome: str
    started_at: str
    finished_at: str = ""
    phases: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"tick_no": self.tick_no, "outcome": self.outcome,
                "started_at": self.started_at, "finished_at": self.finished_at,
                "phases": self.phases, "errors": self.errors}


def describe_runtime(store) -> dict[str, Any]:
    """The runtime inventory: what exists, what is simulated, what is unavailable."""
    state = store.state.get("runtime.daemon", {}) or {}
    return {
        "enabled": bool(store.state.get("runtime.enabled", False)),
        "daemon": state,
        "scheduling": {"scheduler": "persistent, lease-protected", "tick": "bounded"},
        "model_policy": {
            "tick_calls_model": False,
            "escalation_cap_per_hour": MAX_MODEL_ESCALATIONS_PER_HOUR,
            "note": "a model is reached only through an escalated, bounded objective",
        },
        "delivery_guarantee": "at-least-once",
        "restart_recovery": "tick number, queue, objective watch persisted in SQLite",
        "kill_switch": "runtime.enabled=false; `jarvis runtime stop`",
    }


class Runtime:
    def __init__(self, store, *, settings=None, scheduler=None, app=None,
                 monitors: MonitorRegistry | None = None,
                 attention: AttentionPolicy | None = None,
                 notifications: NotificationService | None = None,
                 pipeline: EventPipeline | None = None, tts: Any = None) -> None:
        self.store = store
        self.settings = settings
        self.app = app
        self.scheduler = scheduler
        self.attention = attention or AttentionPolicy(store)
        self.notifications = notifications or NotificationService(
            store, policy=self.attention, channels=default_channels(tts=tts))
        self.monitors = monitors or MonitorRegistry(store)
        self.pipeline = pipeline or EventPipeline(
            store, attention=self.attention, notifications=self.notifications,
            app=app, settings=settings)
        self.leases = LeaseStore(store)
        self._stop = threading.Event()

    # ------------------------------------------------------------------- control
    @property
    def enabled(self) -> bool:
        return bool(self.store.state.get("runtime.enabled", False))

    def start(self) -> dict[str, Any]:
        self.store.state.set("runtime.enabled", True)
        self.store.state.set("runtime.daemon", {
            **(self._daemon_state() or {}), "pid": os.getpid(), "started_at": to_iso(self.store.now()),
            "status": "running"})
        self.store.events.append("runtime.started", actor="system", target="runtime",
                                 decision="enabled")
        return self.status()

    def stop(self, *, reason: str = "owner request") -> dict[str, Any]:
        self.store.state.set("runtime.enabled", False)
        state = self._daemon_state() or {}
        state["status"] = "stopped"
        state["stopped_at"] = to_iso(self.store.now())
        state["stop_reason"] = bounded(reason, 200)
        self.store.state.set("runtime.daemon", state)
        self._stop.set()
        self.store.events.append("runtime.stopped", actor="user", target="runtime",
                                 decision="stopped", text=bounded(reason, 200))
        return self.status()

    def recover(self) -> dict[str, Any]:
        """Resume after a restart: keep the queue, the watch rows and the tick counter."""
        state = self._daemon_state() or {}
        previous_status = state.get("status")
        if not self.enabled:
            return {"recovered": False, "reason": "runtime is paused"}
        state.update({"status": "running", "pid": os.getpid(),
                      "started_at": to_iso(self.store.now()),
                      "recoveries": int(state.get("recoveries", 0)) + 1})
        self.store.state.set("runtime.daemon", state)
        queued = len(self.notifications.pending())
        watching = len(self._watching())
        self.store.events.append(
            "runtime.recovered", actor="system", target="runtime", decision="resumed",
            payload={"previous_status": previous_status, "tick_no": state.get("tick_no", 0),
                     "queued_notifications": queued, "watched_objectives": watching})
        return {"recovered": True, "previous_status": previous_status, "queued": queued,
                "watching": watching, "tick_no": state.get("tick_no", 0)}

    def _daemon_state(self) -> dict[str, Any] | None:
        state = self.store.state.get("runtime.daemon")
        return dict(state) if isinstance(state, dict) else None

    # -------------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        state = self._daemon_state() or {}
        with self.store.read() as db:
            last = db.execute("SELECT * FROM runtime_ticks ORDER BY id DESC LIMIT 1").fetchone()
            ticks = db.execute("SELECT COUNT(*) AS n FROM runtime_ticks").fetchone()["n"]
            errors = db.execute("SELECT COUNT(*) AS n FROM runtime_ticks WHERE outcome='failed'"
                                ).fetchone()["n"]
        return {
            "enabled": self.enabled,
            "daemon": state,
            "ticks": {"total": ticks, "failed": errors,
                      "last": dict(last) if last else None},
            "monitoring": describe_monitoring(self.store),
            "attention": describe_attention(self.store),
            "notifications": {
                "pending": len(self.notifications.pending()),
                "inventory": self.notifications.inventory(),
            },
            "objectives": {"watched": len(self._watching())},
            "budget": self.model_budget(),
            "guarantees": {"delivery": "at-least-once", "exactly_once": False,
                           "tick_calls_model": False},
        }

    # -------------------------------------------------------------------- budget
    def model_budget(self, now=None) -> dict[str, Any]:
        now = now or self.store.now()
        window = self.store.state.get("runtime.model_window", {}) or {}
        fresh = (window.get("hour") == to_iso(now)[:13] and int(window.get("called", 0))
                 <= MAX_MODEL_ESCALATIONS_PER_HOUR)
        called = int(window.get("called", 0)) if fresh else 0
        return {"hour": to_iso(now)[:13], "called": called,
                "remaining": max(0, MAX_MODEL_ESCALATIONS_PER_HOUR - called),
                "cap": MAX_MODEL_ESCALATIONS_PER_HOUR}

    def _spend_model_budget(self, now) -> bool:
        budget = self.model_budget(now)
        if budget["remaining"] <= 0:
            self.store.events.append("runtime.budget_exhausted", actor="system",
                                     target="runtime", decision="skipped")
            return False
        self.store.state.set("runtime.model_window",
                             {"hour": budget["hour"], "called": budget["called"] + 1})
        return True

    # ---------------------------------------------------------------------- tick
    def tick(self, *, now=None, allow_actions: bool = True, deliver: bool = True,
             poll: bool = True) -> dict[str, Any]:
        """One bounded pass. Never raises for a subsystem failure; records it instead."""
        now = now or self.store.now()
        if not self.enabled:
            return {"outcome": "paused", "reason": "runtime is paused (kill switch)",
                    "phases": {}, "errors": []}
        lease = self.leases.acquire(LEASE_NAMESPACE, owner=f"runtime-{os.getpid()}",
                                    ttl=LEASE_TTL_SECONDS)
        if lease is None:
            return {"outcome": "busy", "reason": "another runtime holds the lease",
                    "phases": {}, "errors": []}
        state = self._daemon_state() or {}
        tick_no = int(state.get("tick_no", 0)) + 1
        report = TickReport(tick_no=tick_no, outcome="running", started_at=to_iso(now))
        with self.store.write() as db:
            cursor = db.execute(
                "INSERT INTO runtime_ticks(tick_no, started_at, outcome) VALUES (?,?,'running')",
                (tick_no, report.started_at))
            tick_id = int(cursor.lastrowid)
        try:
            self._phase(report, "scheduler", self._phase_scheduler)
            if poll:
                self._phase(report, "monitors", lambda: self._phase_monitors(now, allow_actions))
            if deliver:
                self._phase(report, "notifications", lambda: self._phase_notifications(now))
            self._phase(report, "objectives", lambda: self._phase_objectives(now, allow_actions))
            report.outcome = "ok" if not report.errors else "degraded"
        except Exception as exc:  # noqa: BLE001 - a tick must never kill the daemon
            report.outcome = "failed"
            report.errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            report.finished_at = to_iso(self.store.now())
            with self.store.write() as db:
                db.execute("UPDATE runtime_ticks SET finished_at=?, outcome=?, details_json=? "
                           "WHERE id=?", (report.finished_at, report.outcome,
                                          _dumps(report.phases), tick_id))
            state = self._daemon_state() or {}
            state.update({"tick_no": tick_no, "last_tick_at": report.finished_at,
                          "status": "running" if self.enabled else "stopped",
                          "last_outcome": report.outcome,
                          "last_errors": report.errors[-3:], "pid": os.getpid()})
            self.store.state.set("runtime.daemon", state)
            self.store.events.append(
                "runtime.tick", actor="system", target="runtime", decision=report.outcome,
                payload={"tick_no": tick_no, "errors": report.errors,
                         "events_processed": report.phases.get("monitors", {}).get("processed", 0)})
            try:
                self.leases.release(lease)
            except LeaseError:
                pass
        return report.as_dict()

    def _phase(self, report: TickReport, name: str, fn: Callable[[], Any]) -> None:
        started = time.monotonic()
        try:
            value = fn()
            report.phases[name] = value
        except Exception as exc:  # noqa: BLE001 - isolation per phase
            message = f"{name}: {type(exc).__name__}: {exc}"
            report.errors.append(message)
            report.phases[name] = {"error": bounded(str(exc), 300)}
            self.store.events.append("runtime.phase_failed", actor="system", target=name,
                                     decision="failed", text=bounded(message, 400))
        finally:
            report.phases.setdefault(name, {})
            if isinstance(report.phases[name], dict):
                report.phases[name]["duration_ms"] = round((time.monotonic() - started) * 1000, 2)

    # ------------------------------------------------------------------- phases
    def _phase_scheduler(self) -> dict[str, Any]:
        if self.scheduler is None:
            return {"skipped": "no scheduler"}
        result = self.scheduler.tick()
        return {"dispatched": len(result.get("dispatched", [])),
                "skipped": result.get("skipped", []), "outcome": result.get("outcome", "ok")}

    def _phase_monitors(self, now, allow_actions: bool) -> dict[str, Any]:
        names = self.monitors.due(now)[:MAX_POLLS_PER_TICK]
        context = PollContext(store=self.store, settings=self.settings, app=self.app, now=now)
        processed = accepted = duplicates = errors = 0
        results: list[dict[str, Any]] = []
        for name in names:
            try:
                observations = self.monitors.poll(name, context)
            except Exception as exc:  # noqa: BLE001 - a broken source is isolated
                errors += 1
                results.append({"source": name, "error": bounded(str(exc), 200)})
                continue
            for observation in observations:
                processed += 1
                investigate = (self.app is not None and allow_actions
                               and self._spend_model_budget(now))
                outcome = self.pipeline.process(
                    observation, now=now, allow_actions=allow_actions,
                    investigate=bool(investigate))
                accepted += 1 if outcome.accepted else 0
                duplicates += 1 if outcome.duplicate else 0
                results.append({"source": name, "kind": observation.kind,
                                "observation_id": outcome.observation_id,
                                "duplicate": outcome.duplicate,
                                "priority": (outcome.attention.priority if outcome.attention else None),
                                "notification_id": outcome.notification_id,
                                "objective_id": outcome.objective_id})
        return {"sources": names, "processed": processed, "accepted": accepted,
                "duplicates": duplicates, "errors": errors, "results": results[:20]}

    def _phase_notifications(self, now) -> dict[str, Any]:
        digest = self.notifications.batch(now=now)
        delivery = self.notifications.deliver_pending(now=now)
        expired = self.notifications.expire(now=now)
        self.pipeline.expire(now=now)
        return {"batched": bool(digest), "delivery": delivery, "expired": expired}

    # ----------------------------------------------------------- objective watch
    def _watching(self) -> list[dict[str, Any]]:
        with self.store.read() as db:
            rows = db.execute("SELECT * FROM objective_watch ORDER BY objective_id").fetchall()
        return [dict(row) for row in rows]

    def _phase_objectives(self, now, allow_actions: bool) -> dict[str, Any]:
        objectives = getattr(getattr(self.app, "objectives", None), "objectives", None)
        if objectives is None:
            return {"skipped": "no objective store"}
        unfinished = objectives.unfinished(limit=100)
        seen, escalated, checked, failed = [], 0, 0, 0
        for objective in unfinished:
            item = objective.to_dict()
            seen.append(item["id"])
            with self.store.read() as db:
                row = db.execute("SELECT * FROM objective_watch WHERE objective_id=?",
                                 (item["id"],)).fetchone()
            watch = dict(row) if row else None
            if watch is None:
                with self.store.write() as db:
                    db.execute(
                        "INSERT INTO objective_watch(objective_id, status, next_check_at, "
                        "last_check_at) VALUES (?,?,?,?)",
                        (item["id"], "watching", to_iso(now), to_iso(now)))
                continue
            next_check = parse_iso(watch.get("next_check_at"))
            if next_check is not None and next_check > now:
                continue
            checked += 1
            updated = parse_iso(item.get("updated_at"))
            stalled_minutes = ((now - updated).total_seconds() / 60.0) if updated else 0.0
            stalled = stalled_minutes >= DEFAULT_STALL_MINUTES
            outcome = item.get("outcome")
            if outcome == "needs_approval" or stalled:
                failures = int(watch.get("consecutive_failures", 0)) + 1
                backoff = min(MAX_BACKOFF_SECONDS,
                              max(60, int(watch.get("backoff_seconds", 60)) * 2))
                note = ("needs_approval" if outcome == "needs_approval"
                        else f"stalled {int(stalled_minutes)}m")
                with self.store.write() as db:
                    db.execute(
                        "UPDATE objective_watch SET consecutive_failures=?, backoff_seconds=?, "
                        "next_check_at=?, last_check_at=?, note=? WHERE objective_id=?",
                        (failures, backoff, to_iso(now + timedelta(seconds=backoff)),
                         to_iso(now), note, item["id"]))
                # Escalate only when it matters: a stalled objective gets one reminder per
                # backoff period, not one per tick.
                if failures >= 2 and allow_actions:
                    priority = "high" if outcome == "needs_approval" else "medium"
                    note_row = self.notifications.create(
                        priority=priority,
                        title=f"Objective needs attention: {bounded(item['objective'], 120)}",
                        body=f"{note}; status {item['status']}",
                        context={"objective_id": item["id"], "note": note,
                                 "stalled_minutes": int(stalled_minutes)},
                        dedupe_key=f"objective-watch:{item['id']}:{failures // 2}")
                    with self.store.write() as db:
                        db.execute("UPDATE objective_watch SET status='escalated' WHERE objective_id=?",
                                   (item["id"],))
                    self.store.events.append("objective.watch_escalated", actor="system",
                                             target=item["id"], decision=note,
                                             objective_id=item["id"],
                                             payload={"notification_id": note_row.get("id"),
                                                      "failures": failures})
                    escalated += 1
                    # A model may be reached for a genuinely stuck objective, within budget.
                    if (failures >= 3 and allow_actions and self.app is not None
                            and self._spend_model_budget(now)):
                        self._request_recovery(item)
            else:
                if watch.get("status") != "watching":
                    with self.store.write() as db:
                        db.execute("UPDATE objective_watch SET status='watching', "
                                   "consecutive_failures=0, backoff_seconds=60, note='' "
                                   "WHERE objective_id=?", (item["id"],))
                with self.store.write() as db:
                    db.execute("UPDATE objective_watch SET next_check_at=?, last_check_at=? "
                               "WHERE objective_id=?", (to_iso(now + timedelta(seconds=60)),
                                                        to_iso(now), item["id"]))
        # A watch row whose objective finished is resolved, not deleted: the history matters.
        with self.store.write() as db:
            rows = db.execute("SELECT objective_id FROM objective_watch WHERE status!='resolved'"
                              ).fetchall()
            for row in rows:
                if row["objective_id"] not in seen:
                    db.execute("UPDATE objective_watch SET status='resolved', next_check_at=NULL "
                               "WHERE objective_id=?", (row["objective_id"],))
                    failed += 1
        return {"watching": len(seen), "checked": checked, "escalated": escalated,
                "resolved": failed}

    def _request_recovery(self, item: dict[str, Any]) -> None:
        """Bounded autonomous retry: a request, not a command, and never an unbounded loop."""
        objectives = self.app.objectives
        request = (f"Continue and finish the objective '{bounded(item['objective'], 160)}' "
                   f"if it is still safe, otherwise explain precisely what blocks it")[:500]
        try:
            from .contracts import Origin

            objectives.submit(request, origin=Origin.KERNEL, priority=2, budget_seconds=60)
        except Exception as exc:  # noqa: BLE001
            self.store.events.append("objective.recovery_failed", actor="system",
                                     target=item["id"], decision="failed",
                                     text=bounded(f"{type(exc).__name__}: {exc}", 300))

    # ------------------------------------------------------------------- daemon
    def run_forever(self, *, interval: float = DEFAULT_INTERVAL, max_ticks: int | None = None,
                    stop: threading.Event | None = None,
                    sleeper: Callable[[float], None] = time.sleep) -> dict[str, Any]:
        """Repeat ticks until stopped. This is the daemon; the UI is only an observer."""
        stop = stop or self._stop
        interval = max(MIN_INTERVAL, min(float(interval), MAX_INTERVAL))
        ticks = 0
        started = to_iso(self.store.now())
        if not self.enabled:
            self.start()
        self.recover()
        while not stop.is_set():
            if not self.enabled:
                break
            self.tick()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            if isinstance(stop, threading.Event):
                if stop.wait(interval):
                    break
            else:
                sleeper(interval)
        state = self._daemon_state() or {}
        state.update({"status": "stopped" if (stop.is_set() or not self.enabled) else "idle",
                      "stopped_at": to_iso(self.store.now()), "ticks_run": ticks})
        self.store.state.set("runtime.daemon", state)
        return {"ticks": ticks, "started_at": started, "stopped_at": to_iso(self.store.now()),
                "outcome": state["status"]}

    def request_stop(self) -> None:
        self._stop.set()


def _dumps(value: Any) -> str:
    from .util import dumps

    return dumps(value)


def _loads(value: str | None, default: Any = None) -> Any:
    return loads(value, default)
