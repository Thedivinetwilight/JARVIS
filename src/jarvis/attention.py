"""Attention: deciding what deserves the owner's interruption (Mission 010).

An event is not a notification. This module turns a classified observation into one of five
attention levels and a *route*:

* ``critical`` — interrupt now, even during quiet hours (an approval that expires, an overdue
  deadline that the owner set).
* ``high``     — deliver now unless quiet hours are active; then queue for the next window.
* ``medium``   — deliver in the next batch, never interrupt.
* ``low``      — queue silently; visible in history and the inbox.
* ``silent``   — record only. No notification row is created.

Interruption is expensive, so it is rationed: a per-hour budget, deduplication, quiet periods,
and a cost model that makes a routine event expensive to interrupt with and a genuinely
critical one cheap. Preferences live in ``state_kv`` under ``attention.preferences`` and are
editable through the CLI/API like every other setting.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from .util import parse_iso, to_iso, utc_now

PRIORITIES = ("critical", "high", "medium", "low", "silent")
RANK = {name: index for index, name in enumerate(PRIORITIES)}   # lower is louder
ROUTES = ("interrupt", "deliver", "batch", "queue", "silent")

#: Interruption cost per priority, in "attention points". Spent against a per-hour budget.
INTERRUPTION_COST = {"critical": 1, "high": 4, "medium": 12, "low": 20, "silent": 0}
#: Points an hour of the owner's attention has. A critical event always fits; noise cannot fit.
HOURLY_BUDGET = 12
DEFAULT_QUIET_HOURS = ("22:30", "07:00")


@dataclass
class AttentionPreferences:
    quiet_hours: tuple[str, str] | None = DEFAULT_QUIET_HOURS
    critical_breaks_quiet: bool = True
    interrupt_from: str = "high"          # never interrupt for anything quieter than this
    batch_window_seconds: int = 180
    hourly_budget: int = HOURLY_BUDGET
    max_notifications_per_hour: int = 8
    muted_kinds: list[str] = field(default_factory=list)
    muted_sources: list[str] = field(default_factory=list)
    voice_channel: bool = False           # opt-in: speak proactive notifications
    dry_run: bool = False                 # decide and record, never deliver

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["quiet_hours"] = list(self.quiet_hours) if self.quiet_hours else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AttentionPreferences":
        data = dict(data or {})
        quiet = data.pop("quiet_hours", DEFAULT_QUIET_HOURS)
        known = {f for f in cls.__dataclass_fields__}
        kwargs = {k: v for k, v in data.items() if k in known}
        prefs = cls(**kwargs)
        prefs.quiet_hours = tuple(quiet) if quiet else None
        return prefs

    @property
    def interrupt_threshold(self) -> int:
        return RANK.get(self.interrupt_from, RANK["high"])


@dataclass
class Attention:
    priority: str
    route: str
    score: float
    reason: str
    quiet: bool = False
    budget_exhausted: bool = False
    batch: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_clock(value: str) -> time | None:
    try:
        hour, minute = value.split(":")
        return time(int(hour) % 24, int(minute) % 60)
    except (AttributeError, ValueError):
        return None


def in_quiet_hours(preferences: AttentionPreferences, now: datetime) -> bool:
    if not preferences.quiet_hours:
        return False
    start = parse_clock(str(preferences.quiet_hours[0]))
    end = parse_clock(str(preferences.quiet_hours[1]))
    if start is None or end is None or start == end:
        return False
    current = now.timetz().replace(tzinfo=None)
    if start < end:
        return start <= current < end
    return current >= start or current < end          # spans midnight


class AttentionPolicy:
    def __init__(self, store, preferences: AttentionPreferences | None = None) -> None:
        self.store = store
        self._preferences = preferences

    @property
    def preferences(self) -> AttentionPreferences:
        if self._preferences is None:
            self._preferences = AttentionPreferences.from_dict(
                self.store.state.get("attention.preferences"))
        return self._preferences

    def update(self, **changes: Any) -> AttentionPreferences:
        prefs = self.preferences
        for key, value in changes.items():
            if key not in AttentionPreferences.__dataclass_fields__:
                raise ValueError(f"unknown attention preference: {key}")
            if key in {"quiet_hours", "muted_kinds", "muted_sources"} and value is not None:
                value = tuple(value) if key == "quiet_hours" else list(value)
            setattr(prefs, key, value)
        self.store.state.set("attention.preferences", prefs.to_dict())
        self.store.events.append("attention.configured", actor="user:cli", target="preferences",
                                 payload=prefs.to_dict())
        return prefs

    # ------------------------------------------------------------------ budget
    def spent_last_hour(self, now: datetime | None = None) -> int:
        now = now or self.store.now()
        since = to_iso(now - timedelta(hours=1))
        with self.store.read() as db:
            rows = db.execute(
                "SELECT priority, COUNT(*) AS n FROM notifications WHERE created_at >= ? "
                "AND status IN ('queued','delivered','acknowledged') GROUP BY priority",
                (since,)).fetchall()
        return sum(INTERRUPTION_COST.get(row["priority"], 0) * row["n"] for row in rows)

    def delivered_last_hour(self, now: datetime | None = None) -> int:
        now = now or self.store.now()
        with self.store.read() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n FROM notifications WHERE created_at >= ? "
                "AND status IN ('delivered','acknowledged')",
                (to_iso(now - timedelta(hours=1)),)).fetchone()
        return int(row["n"])

    # ----------------------------------------------------------------- decide
    def decide(self, *, severity: str, kind: str, source: str,
               now: datetime | None = None) -> Attention:
        now = now or self.store.now()
        prefs = self.preferences
        priority = severity if severity in PRIORITIES else "low"
        if kind in prefs.muted_kinds or source in prefs.muted_sources:
            return Attention("silent", "silent", 0.0, "muted by preference")
        quiet = in_quiet_hours(prefs, now)
        cost = INTERRUPTION_COST[priority]
        budget = prefs.hourly_budget
        spent = self.spent_last_hour(now)
        threshold = prefs.interrupt_threshold
        may_interrupt = RANK[priority] <= threshold

        if priority == "silent":
            return Attention(priority, "silent", 0.0, "silent by classification", quiet=quiet)
        if priority == "critical":
            if not prefs.critical_breaks_quiet and quiet:
                return Attention(priority, "deliver", float(cost), "quiet hours hold critical",
                                 quiet=True, batch=True)
            return Attention(priority, "interrupt", float(cost), "critical: always interrupts",
                             quiet=quiet)
        if quiet:
            return Attention(priority, "batch", float(cost + 2),
                             "quiet hours: batched for the next window", quiet=True, batch=True)
        if cost and spent + cost > budget:
            return Attention(priority, "queue", float(cost), "hourly attention budget spent",
                             budget_exhausted=True)
        if not may_interrupt:
            return Attention(priority, "batch" if priority == "medium" else "queue", float(cost),
                             f"{priority} never interrupts (threshold {prefs.interrupt_from})")
        if self.delivered_last_hour(now) >= prefs.max_notifications_per_hour:
            return Attention(priority, "queue", float(cost), "hourly notification cap reached",
                             budget_exhausted=True)
        return Attention(priority, "interrupt", float(cost), "allowed by preferences")


def describe_attention(store) -> dict[str, Any]:
    policy = AttentionPolicy(store)
    prefs = policy.preferences
    now = store.now()
    return {
        "preferences": prefs.to_dict(),
        "quiet_now": in_quiet_hours(prefs, now),
        "hourly_budget": prefs.hourly_budget,
        "spent_last_hour": policy.spent_last_hour(now),
        "delivered_last_hour": policy.delivered_last_hour(now),
        "priorities": list(PRIORITIES),
        "interruption_cost": dict(INTERRUPTION_COST),
        "default_quiet_hours": list(DEFAULT_QUIET_HOURS),
    }
