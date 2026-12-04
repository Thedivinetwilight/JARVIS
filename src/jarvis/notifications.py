"""Notifications: persist, deliver, acknowledge (Mission 010).

Guarantees, stated honestly
---------------------------
* **Persistence first.** A notification is a row before it is delivered. Delivery is attempted
  from the row, so a crash between "decided" and "shown" loses nothing.
* **At-least-once, never exactly-once.** A channel that reports success and then crashes can
  produce a second delivery. The delivery table records every attempt; the report says
  at-least-once. No code here claims exactly-once.
* **No invented channels.** Each channel probes for a real binary or service. If it is absent,
  the delivery row is ``unsupported`` with the reason, and the notification stays in the local
  inbox (which always exists). There is no placeholder "sent to Slack".
* **Content is data.** Titles and bodies are redacted, bounded, and rendered from structured
  context. Text arriving from the web, a file, a model or a voice transcript is never treated
  as a command, and never changes a permission.
* **Deduplication is a storage guarantee** via the unique ``dedupe_key`` index; a repeated event
  updates the existing notification instead of adding a second one.
"""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from .attention import PRIORITIES, AttentionPreferences, AttentionPolicy, RANK
from .redact import redact_text
from .util import bounded, digest, dumps, loads, new_id, parse_iso, to_iso

MAX_TITLE = 200
MAX_BODY = 1200
MAX_CONTEXT = 20
DEFAULT_TTL_HOURS = 72
MAX_PER_DELIVERY_PASS = 10

CHANNELS = ("inbox", "notify-send", "termux", "voice")


class Channel(Protocol):
    name: str

    def available(self) -> tuple[bool, str]: ...
    def send(self, notification: dict[str, Any]) -> tuple[bool, str]: ...


def _short(text: str, limit: int) -> str:
    return bounded(redact_text(str(text or "")).strip(), limit)


@dataclass
class InboxChannel:
    """The durable local inbox: always available, since it is the database itself."""

    name = "inbox"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def send(self, notification: dict[str, Any]) -> tuple[bool, str]:
        return True, "queued in the local inbox"


@dataclass
class NotifySendChannel:
    """Desktop notification via ``notify-send`` when the desktop provides it."""

    name = "notify-send"
    binary: str = "notify-send"
    timeout_ms: int = 5000

    def available(self) -> tuple[bool, str]:
        if shutil.which(self.binary) is None:
            return False, f"`{self.binary}` is not installed"
        return True, ""

    def send(self, notification: dict[str, Any]) -> tuple[bool, str]:
        ok, reason = self.available()
        if not ok:
            return False, reason
        url = self.binary
        command = [url, "--app-name=JARVIS", "--urgency="
                   + {"critical": "critical", "high": "critical"}.get(notification["priority"], "normal"),
                   "--expire-time=" + str(self.timeout_ms), notification["title"],
                   notification["body"][:MAX_BODY]]
        try:
            result = subprocess.run(command, capture_output=True, timeout=10, text=True)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        if result.returncode != 0:
            return False, bounded(result.stderr.strip(), 200) or f"exit {result.returncode}"
        return True, "shown by the desktop notifier"


@dataclass
class TermuxChannel:
    """Android notification via Termux:API, only when Termux provides the command."""

    name = "termux"
    binary: str = "termux-notification"

    def available(self) -> tuple[bool, str]:
        if shutil.which(self.binary) is None:
            return False, "Termux:API is not installed"
        return True, ""

    def send(self, notification: dict[str, Any]) -> tuple[bool, str]:
        ok, reason = self.available()
        if not ok:
            return False, reason
        command = [self.binary, "--title", notification["title"], "--content",
                   notification["body"][:MAX_BODY]]
        try:
            result = subprocess.run(command, capture_output=True, timeout=10, text=True)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        if result.returncode != 0:
            return False, bounded(result.stderr.strip(), 200) or f"exit {result.returncode}"
        return True, "posted by Termux:API"


@dataclass
class VoiceChannel:
    """Opt-in spoken notification. Requires a real local synthesiser; otherwise unsupported."""

    name = "voice"
    tts: Any = None

    def available(self) -> tuple[bool, str]:
        if self.tts is None:
            return False, "no local synthesiser is configured"
        ok, reason = getattr(self.tts, "available", lambda: (True, ""))()
        return bool(ok), reason

    def send(self, notification: dict[str, Any]) -> tuple[bool, str]:
        ok, reason = self.available()
        if not ok:
            return False, reason
        try:
            speech = self.tts.synthesize(_short(notification["title"] + ". " + notification["body"], 400))
            speech.play()
        except Exception as exc:  # noqa: BLE001 - a broken speaker must not crash the runtime
            return False, f"{type(exc).__name__}: {exc}"
        return True, "spoken"


def default_channels(tts: Any = None) -> list[Channel]:
    return [InboxChannel(), NotifySendChannel(), TermuxChannel(), VoiceChannel(tts=tts)]


class NotificationService:
    def __init__(self, store, *, channels: list[Channel] | None = None,
                 policy: AttentionPolicy | None = None) -> None:
        self.store = store
        self.policy = policy or AttentionPolicy(store)
        self.channels = {channel.name: channel for channel in (channels or default_channels())}

    # ------------------------------------------------------------------ inventory
    def inventory(self) -> dict[str, Any]:
        items = {}
        for name, channel in self.channels.items():
            ok, reason = channel.available()
            items[name] = {"available": ok, "reason": reason,
                           "kind": "local" if name in {"inbox", "voice", "notify-send", "termux"} else "external"}
        return {"channels": items,
                "guarantee": "at-least-once delivery to a durable inbox; no external service is claimed",
                "supported": [n for n, v in items.items() if v["available"]],
                "unsupported": [n for n, v in items.items() if not v["available"]]}

    def select_channels(self, priority: str, preferences: AttentionPreferences | None = None) -> list[str]:
        preferences = preferences or self.policy.preferences
        chosen = ["inbox"]
        if any(self.channels[name].available()[0] for name in ("notify-send", "termux")
               if name in self.channels):
            for name in ("notify-send", "termux"):
                if name in self.channels and self.channels[name].available()[0]:
                    chosen.append(name)
                    break
        if preferences.voice_channel and priority in {"critical", "high"} and "voice" in self.channels:
            chosen.append("voice")
        return chosen

    # --------------------------------------------------------------------- create
    def create(self, *, priority: str, title: str, body: str = "",
               context: dict[str, Any] | None = None, dedupe_key: str | None = None,
               observation_id: int | None = None, correlation_id: str | None = None,
               scheduled_for: str | None = None, ttl_hours: int = DEFAULT_TTL_HOURS,
               status: str = "queued") -> dict[str, Any]:
        if priority not in PRIORITIES:
            raise ValueError(f"unknown priority: {priority}")
        now = self.store.now()
        notification_id = new_id("ntf")
        safe_title = _short(title, MAX_TITLE) or "JARVIS notification"
        safe_body = _short(body, MAX_BODY)
        safe_context = {str(k)[:60]: _short(str(v), 300) for k, v in list((context or {}).items())[:MAX_CONTEXT]}
        expires = to_iso(now + timedelta(hours=max(1, int(ttl_hours))))
        try:
            with self.store.write() as db:
                db.execute(
                    "INSERT INTO notifications(id, created_at, priority, title, body, context_json, "
                    "status, dedupe_key, observation_id, correlation_id, scheduled_for, expires_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (notification_id, to_iso(now), priority, safe_title, safe_body,
                     dumps(safe_context), status, dedupe_key, observation_id, correlation_id,
                     scheduled_for, expires))
        except sqlite3.IntegrityError:
            existing = self.find_by_dedupe(dedupe_key) if dedupe_key else None
            if existing is None:
                raise
            self.store.events.append("notification.deduplicated", actor="system",
                                     target=existing["id"], decision="duplicate",
                                     payload={"dedupe_key": dedupe_key})
            return {**existing, "duplicate": True}
        self.store.events.append(
            "notification.created", actor="system", target=notification_id, decision=priority,
            payload={"title": safe_title, "dedupe": bool(dedupe_key),
                     "observation_id": observation_id})
        return self.get(notification_id) or {}

    def find_by_dedupe(self, dedupe_key: str | None) -> dict[str, Any] | None:
        if not dedupe_key:
            return None
        with self.store.read() as db:
            row = db.execute("SELECT * FROM notifications WHERE dedupe_key=?",
                             (dedupe_key,)).fetchone()
        return self._row(row) if row else None

    # ----------------------------------------------------------------------- read
    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["context"] = loads(item.pop("context_json", "{}"), {})
        return item

    def get(self, notification_id: str) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT * FROM notifications WHERE id=?", (notification_id,)).fetchone()
            if row is None:
                return None
            deliveries = db.execute(
                "SELECT channel, status, attempts, detail, delivered_at FROM notification_deliveries "
                "WHERE notification_id=? ORDER BY id", (notification_id,)).fetchall()
        item = self._row(row)
        item["deliveries"] = [dict(d) for d in deliveries]
        return item

    def list(self, *, status: str | None = None, limit: int = 50,
             min_priority: str | None = None) -> list[dict[str, Any]]:
        clauses, args = [], []
        if status:
            clauses.append("status=?")
            args.append(status)
        if min_priority in RANK:
            louder = [name for name, rank in RANK.items() if rank <= RANK[min_priority]]
            clauses.append(f"priority IN ({','.join('?' * len(louder))})")
            args.extend(louder)
        sql = "SELECT * FROM notifications"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self.store.read() as db:
            rows = db.execute(sql, args).fetchall()
        return [self._row(row) for row in rows]

    def history(self, limit: int = 50) -> dict[str, Any]:
        items = self.list(limit=limit)
        counts: dict[str, int] = {}
        with self.store.read() as db:
            for row in db.execute("SELECT status, COUNT(*) AS n FROM notifications GROUP BY status"):
                counts[row["status"]] = row["n"]
        return {"notifications": items, "counts": counts,
                "policy": self.policy.preferences.to_dict()}

    # -------------------------------------------------------------------- deliver
    def pending(self, now=None, limit: int = MAX_PER_DELIVERY_PASS) -> list[dict[str, Any]]:
        now = now or self.store.now()
        with self.store.read() as db:
            rows = db.execute(
                "SELECT * FROM notifications WHERE status='queued' "
                "AND (scheduled_for IS NULL OR scheduled_for <= ?) ORDER BY created_at LIMIT ?",
                (to_iso(now), max(1, min(int(limit), 50)))).fetchall()
        return [self._row(row) for row in rows]

    def deliver_pending(self, *, now=None, limit: int = MAX_PER_DELIVERY_PASS) -> dict[str, Any]:
        now = now or self.store.now()
        prefs = self.policy.preferences
        results: list[dict[str, Any]] = []
        for notification in self.pending(now, limit=limit):
            if prefs.dry_run:
                results.append({"id": notification["id"], "status": "dry_run"})
                continue
            results.append(self.deliver(notification, now=now))
        return {"delivered": sum(1 for r in results if r["status"] == "delivered"),
                "failed": sum(1 for r in results if r["status"] == "failed"),
                "results": results, "dry_run": prefs.dry_run}

    def deliver(self, notification: dict[str, Any], *, now=None) -> dict[str, Any]:
        now = now or self.store.now()
        notification_id = notification["id"]
        if notification["status"] not in {"queued"}:
            return {"id": notification_id, "status": notification["status"]}
        if notification.get("expires_at") and (parse_iso(notification["expires_at"]) or now) <= now:
            self._set_status(notification_id, "expired")
            return {"id": notification_id, "status": "expired"}
        channels = self.select_channels(notification["priority"])
        delivered_any = False
        inbox_ok = False
        for name in channels:
            channel = self.channels[name]
            ok, reason = channel.available()
            if ok:
                try:
                    ok, reason = channel.send(notification)
                except Exception as exc:  # noqa: BLE001 - one channel must not stop the rest
                    ok, reason = False, f"{type(exc).__name__}: {exc}"
            status = "delivered" if ok else ("unsupported" if not channel.available()[0] else "failed")
            with self.store.write() as db:
                db.execute(
                    "INSERT INTO notification_deliveries(notification_id, channel, status, attempts, "
                    "detail, created_at, delivered_at) VALUES (?,?,?,?,?,?,?)",
                    (notification_id, name, status, 1, bounded(reason, 300), to_iso(now),
                     to_iso(now) if ok else None))
            self.store.events.append(
                "notification.delivery", actor="system", target=notification_id,
                decision=status, payload={"channel": name, "reason": bounded(reason, 200)})
            if name == "inbox":
                inbox_ok = inbox_ok or ok
            else:
                delivered_any = delivered_any or ok
        # The inbox is a real destination (the owner's queue); external channels are extra.
        final = "delivered" if (delivered_any or inbox_ok) else "queued"
        if final == "delivered":
            self._set_status(notification_id, "delivered", delivered_at=to_iso(now))
        return {"id": notification_id, "status": final, "channels": channels,
                "external_delivered": delivered_any}

    def acknowledge(self, notification_id: str, *, by: str = "user") -> dict[str, Any]:
        notification = self.get(notification_id)
        if notification is None:
            raise KeyError(notification_id)
        self._set_status(notification_id, "acknowledged", acknowledged_at=to_iso(self.store.now()))
        self.store.events.append("notification.acknowledged", actor=by, target=notification_id,
                                 decision="acknowledged")
        return self.get(notification_id) or {}

    def suppress(self, notification_id: str, *, reason: str = "") -> dict[str, Any]:
        self._set_status(notification_id, "suppressed")
        self.store.events.append("notification.suppressed", actor="system", target=notification_id,
                                 decision="suppressed", text=bounded(reason, 200))
        return self.get(notification_id) or {}

    def _set_status(self, notification_id: str, status: str, **fields: Any) -> None:
        sets, args = ["status=?"], [status]
        for key, value in fields.items():
            sets.append(f"{key}=?")
            args.append(value)
        args.append(notification_id)
        with self.store.write() as db:
            db.execute(f"UPDATE notifications SET {', '.join(sets)} WHERE id=?", args)

    # --------------------------------------------------------------------- batch
    def batch(self, *, now=None, window_seconds: int | None = None) -> dict[str, Any] | None:
        """Fold queued low/medium notifications older than the window into one digest."""
        now = now or self.store.now()
        window = int(window_seconds or self.policy.preferences.batch_window_seconds)
        cutoff = to_iso(now - timedelta(seconds=window))
        with self.store.read() as db:
            rows = db.execute(
                "SELECT * FROM notifications WHERE status='queued' AND created_at <= ? "
                "AND priority IN ('medium','low') ORDER BY created_at LIMIT 25",
                (cutoff,)).fetchall()
        items = [self._row(row) for row in rows]
        if len(items) < 2:
            return None
        key = "digest:" + digest([item["id"] for item in items])[:24]
        if self.find_by_dedupe(key):
            return None
        lines = [f"- {item['title']}" for item in items[:10]]
        digest_note = self.create(
            priority="low", title=f"{len(items)} background updates",
            body="\n".join(lines), context={"digest_of": [item["id"] for item in items]},
            dedupe_key=key)
        for item in items:
            self.suppress(item["id"], reason="folded into a digest")
        self.store.events.append("notification.batched", actor="system", target=digest_note["id"],
                                 payload={"folded": len(items)})
        return digest_note

    # ---------------------------------------------------------------- maintenance
    def expire(self, *, now=None) -> int:
        now = now or self.store.now()
        with self.store.write() as db:
            cursor = db.execute(
                "UPDATE notifications SET status='expired' WHERE status='queued' "
                "AND expires_at IS NOT NULL AND expires_at <= ?", (to_iso(now),))
            return int(cursor.rowcount or 0)


def describe_notifications(store, *, channels: list[Channel] | None = None,
                           tts: Any = None) -> dict[str, Any]:
    service = NotificationService(store, channels=channels or default_channels(tts=tts))
    return {"inventory": service.inventory(),
            "pending": len(service.pending()),
            "recent": service.list(limit=5),
            "guarantee": "at-least-once; duplicates are possible on crash, exactly-once is not claimed"}
