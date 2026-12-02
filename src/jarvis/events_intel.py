"""The event intelligence pipeline (Mission 010).

Every observation — a filesystem change, a disk warning, an objective stalling, a monitored page
changing, a reminder falling due — passes the same sixteen steps. The trace of those steps is
returned with every event, so the eval and the report can say exactly what happened rather than
"the agent handled it".

1. receive          accept an Observation (not free text)
2. validate         type, source, size, severity, required fields
3. classify         map kind -> family, apply a severity floor
4. permission       the source's scope must be granted; monitoring is not implicit
5. sanitise         redact, bound, mark the content untrusted data
6. deduplicate      storage-level unique (source, fingerprint); a repeat bumps ``sees``
7. state-change     drop a repeated value that is not a change worth reporting
8. persist          the observation is a row before any action is considered
9. correlate        relate it to earlier observations of the same entity
10. prioritise      attention policy -> critical/high/medium/low/silent and a route
11. decide           notify / investigate / objective / record-only
12. notify           create a notification with a stable dedupe key
13. escalate         bounded, permissioned objective or investigation (never a raw tool call)
14. audit            append to the event log with the decision and its reason
15. respond          return the structured outcome to the caller
16. expire           clear observations past their TTL so tables stay bounded

Security properties
-------------------
Observation text is data. It is redacted, bounded and stored as data; it never becomes a command,
a permission, or an instruction to the model. Classification and routing are deterministic. The
only escalation is a *request* through ``ObjectiveService``, which applies the same permissions as
an owner request and can still stop for approval.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from .attention import Attention, AttentionPolicy
from .monitor import PERMISSIONS, SEVERITIES, SOURCE_PERMISSIONS, Observation
from .redact import redact_text
from .util import bounded, digest, dumps, loads, to_iso

MAX_TITLE = 200
MAX_DETAIL = 1000
MAX_PAYLOAD_CHARS = 4000
CORRELATION_WINDOW_MINUTES = 120

#: Families give the report and the UI a small vocabulary without inventing semantics.
FAMILIES = {
    "system.disk_low": "reliability",
    "system.load_high": "reliability",
    "system.memory_high": "reliability",
    "project.file_changed": "project",
    "information.changed": "information",
    "information.unreachable": "information",
    "objective.stalled": "objective",
    "objective.deadline": "objective",
    "objective.needs_approval": "objective",
    "workflow.reminder_due": "workflow",
}
#: A severity floor per kind: classification can raise a severity, never silently lower it.
SEVERITY_FLOOR = {
    "objective.needs_approval": "high",
    "objective.deadline": "high",
    "workflow.reminder_due": "medium",
    "system.memory_high": "high",
}
#: Kinds worth investigating (or turning into an objective) rather than only reporting.
INVESTIGATE = {"information.changed", "project.file_changed", "system.disk_low"}
#: How long the same (entity, kind) state is considered already reported. A changed fingerprint
#: with the same state inside this window is noise; outside it, it is news again.
KIND_DEDUPE_WINDOW_MINUTES = {"project.file_changed": 30, "information.changed": 60}
DEFAULT_STATE_WINDOW_MINUTES = 30


class EventRejected(ValueError):
    """The observation was refused before persistence. The reason is in the message."""

    def __init__(self, step: str, reason: str) -> None:
        super().__init__(f"{step}: {reason}")
        self.step = step
        self.reason = reason


@dataclass
class PipelineResult:
    accepted: bool
    observation_id: int | None = None
    duplicate: bool = False
    reason: str = ""
    steps: list[str] = field(default_factory=list)
    attention: Attention | None = None
    notification_id: str | None = None
    objective_id: str | None = None
    correlated: list[int] = field(default_factory=list)
    stopped_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"accepted": self.accepted, "observation_id": self.observation_id,
                "duplicate": self.duplicate, "reason": self.reason, "steps": self.steps,
                "stop": self.stopped_at,
                "attention": self.attention.as_dict() if self.attention else None,
                "notification_id": self.notification_id, "objective_id": self.objective_id,
                "correlated": self.correlated}


class EventPipeline:
    def __init__(self, store, *, attention: AttentionPolicy, notifications,
                 permissions: frozenset[str] | set[str] | None = None,
                 app: Any = None, settings: Any = None) -> None:
        self.store = store
        self.attention = attention
        self.notifications = notifications
        self.permissions = frozenset(permissions or PERMISSIONS)
        self.app = app
        self.settings = settings

    # ------------------------------------------------------------------ helpers
    def _seen(self, source: str, fingerprint: str) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT * FROM event_observations WHERE source=? AND fingerprint=?",
                             (source, fingerprint)).fetchone()
        return dict(row) if row else None

    def _correlate(self, entity: str, kind: str, now) -> list[int]:
        if not entity:
            return []
        since = to_iso(now - timedelta(minutes=CORRELATION_WINDOW_MINUTES))
        with self.store.read() as db:
            rows = db.execute(
                "SELECT id FROM event_observations WHERE entity=? AND observed_at >= ? "
                "ORDER BY id DESC LIMIT 10", (entity, since)).fetchall()
        return [int(row["id"]) for row in rows]

    def _correlation_id(self, entity: str, kind: str) -> str:
        return "cor_" + digest([entity or "", kind])[:20]

    # ------------------------------------------------------------------- process
    def process(self, observation: Observation, *, now=None, allow_actions: bool = True,
                notify: bool = True, investigate: bool = False) -> PipelineResult:
        now = now or self.store.now()
        result = PipelineResult(accepted=False)
        steps = result.steps

        # 1. receive
        steps.append("receive")
        if not isinstance(observation, Observation):
            raise EventRejected("receive", "an event must be an Observation, not free text")

        # 2. validate
        steps.append("validate")
        if not observation.source or not observation.source.strip():
            raise EventRejected("validate", "missing source")
        if not observation.kind or not observation.kind.strip():
            raise EventRejected("validate", "missing kind")
        if observation.severity not in SEVERITIES:
            raise EventRejected("validate", f"unknown severity {observation.severity!r}")
        if not observation.title.strip():
            raise EventRejected("validate", "missing title")
        if len(observation.title) > MAX_TITLE or len(observation.detail) > MAX_DETAIL:
            raise EventRejected("validate", "event text exceeds the limit")

        # 3. classify
        steps.append("classify")
        family = FAMILIES.get(observation.kind, "unclassified")
        severity = observation.severity
        floor = SEVERITY_FLOOR.get(observation.kind)
        order = list(SEVERITIES)
        if floor and order.index(severity) > order.index(floor):
            severity = floor

        # 4. permission
        steps.append("permission")
        permission = SOURCE_PERMISSIONS.get(observation.source, "status.read")
        if permission not in self.permissions:
            raise EventRejected("permission", f"scope {permission} is not granted")

        # 5. sanitise
        steps.append("sanitise")
        title = bounded(redact_text(observation.title), MAX_TITLE)
        detail = bounded(redact_text(observation.detail), MAX_DETAIL)
        payload = {str(k)[:60]: bounded(str(v), 300)
                   for k, v in list(observation.payload.items())[:20]}
        if len(dumps(payload)) > MAX_PAYLOAD_CHARS:
            raise EventRejected("sanitise", "payload exceeds the limit")

        # 6. deduplicate
        steps.append("deduplicate")
        fingerprint = observation.fingerprint or digest([observation.source, observation.kind,
                                                         observation.entity, title])[:32]
        prior = self._seen(observation.source, fingerprint)
        if prior is not None:
            with self.store.write() as db:
                db.execute("UPDATE event_observations SET sees=sees+1, observed_at=?, "
                           "status=CASE WHEN status='expired' THEN 'new' ELSE status END WHERE id=?",
                           (to_iso(now), prior["id"]))
            result.duplicate = True
            result.observation_id = int(prior["id"])
            result.reason = "already observed"
            result.stopped_at = "deduplicate"
            steps.append("respond")
            self.store.events.append(
                "event.duplicate", actor="system", target=observation.source,
                decision="duplicate", payload={"observation_id": prior["id"],
                                               "kind": observation.kind})
            return result

        # 7. state change: a repeated "low" observation of the same entity inside the window is
        # noise unless its fingerprint changed (fingerprints encode the state bucket).
        steps.append("state_change")
        window = KIND_DEDUPE_WINDOW_MINUTES.get(observation.kind, DEFAULT_STATE_WINDOW_MINUTES)
        already_notified = False
        if window and observation.entity:
            since = to_iso(now - timedelta(minutes=window))
            with self.store.read() as db:
                row = db.execute(
                    "SELECT COUNT(*) AS n FROM event_observations WHERE entity=? AND kind=? "
                    "AND observed_at >= ? AND status IN ('notified','investigated')",
                    (observation.entity, observation.kind, since)).fetchone()
            already_notified = bool(row and row["n"])

        # 8. persist
        steps.append("persist")
        expires = to_iso(now + timedelta(seconds=max(60, observation.ttl_seconds)))
        correlation_id = self._correlation_id(observation.entity, observation.kind)
        with self.store.write() as db:
            cursor = db.execute(
                "INSERT INTO event_observations(source, fingerprint, kind, severity, title, detail, "
                "entity, correlation_id, observed_at, expires_at, payload_json, status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,'new')",
                (observation.source, fingerprint, observation.kind, severity, title, detail,
                 bounded(observation.entity, 200), correlation_id, to_iso(now), expires,
                 dumps(payload)))
            observation_id = int(cursor.lastrowid)
        result.observation_id = observation_id

        # 9. correlate
        steps.append("correlate")
        result.correlated = [i for i in self._correlate(observation.entity, observation.kind, now)
                             if i != observation_id]

        # 10. prioritise
        steps.append("prioritise")
        attention = self.attention.decide(severity=severity, kind=observation.kind,
                                          source=observation.source, now=now)
        result.attention = attention

        # 11. decide
        steps.append("decide")
        action = "record"
        if attention.route == "silent" or severity == "silent":
            action = "record"
        elif already_notified:
            action = "record"
            result.reason = "same state reported recently"
        elif attention.route in {"interrupt", "deliver"}:
            action = "notify"
        elif attention.route in {"batch", "queue"}:
            action = "notify"
        if investigate and allow_actions and observation.kind in INVESTIGATE and attention.route != "silent":
            action = "notify+investigate"

        # 12. notify
        steps.append("notify")
        if notify and allow_actions and action != "record":
            dedupe = f"{observation.kind}:{observation.entity or fingerprint}:{to_iso(now)[:16]}"
            scheduled = None
            if attention.batch:
                scheduled = to_iso(now + timedelta(seconds=self.attention.preferences.batch_window_seconds))
            note = self.notifications.create(
                priority=attention.priority, title=title,
                body=self._body(observation, detail, attention),
                context={"kind": observation.kind, "family": family, "source": observation.source,
                         "entity": observation.entity, "observation_id": observation_id,
                         "correlated": len(result.correlated), "severity": severity,
                         "route": attention.route, "reason": attention.reason},
                dedupe_key=dedupe, observation_id=observation_id, correlation_id=correlation_id,
                scheduled_for=scheduled)
            result.notification_id = note.get("id")
            with self.store.write() as db:
                db.execute("UPDATE event_observations SET status='notified', notification_id=? "
                           "WHERE id=?", (result.notification_id, observation_id))
            if attention.route == "interrupt" and allow_actions and action != "record":
                self.notifications.deliver(note, now=now)

        # 13. escalate (a request through the objective service, never a raw capability)
        steps.append("escalate")
        if action == "notify+investigate" and allow_actions:
            objective_id = self._escalate(observation, severity, title, result.correlated)
            result.objective_id = objective_id
            if objective_id:
                with self.store.write() as db:
                    db.execute("UPDATE event_observations SET status='investigated' WHERE id=?",
                               (observation_id,))

        # 14. audit
        steps.append("audit")
        self.store.events.append(
            "event.processed", actor="system", target=observation.source,
            decision=action, payload={"observation_id": observation_id, "kind": observation.kind,
                                      "family": family, "severity": severity,
                                      "priority": attention.priority, "route": attention.route,
                                      "attention_reason": attention.reason,
                                      "notification_id": result.notification_id,
                                      "objective_id": result.objective_id,
                                      "correlated": len(result.correlated)})

        # 15. respond
        steps.append("respond")
        result.accepted = True
        result.reason = result.reason or attention.reason

        # 16. expire
        steps.append("expire")
        self.expire(now=now)
        return result

    # ------------------------------------------------------------------ actions
    def _body(self, observation: Observation, detail: str, attention: Attention) -> str:
        parts = [detail or observation.title]
        parts.append(f"source: {observation.source} · kind: {observation.kind}")
        if attention.reason:
            parts.append(f"why now: {attention.reason}")
        if attention.quiet:
            parts.append("quiet hours: held for the next window")
        return "\n".join(part for part in parts if part)

    def _escalate(self, observation: Observation, severity: str, title: str,
                  correlated: list[int]) -> str | None:
        """Ask the objective service for a bounded investigation. Permissions still apply."""
        if self.app is None:
            return None
        objectives = getattr(self.app, "objectives", None)
        if objectives is None:
            return None
        if severity not in {"critical", "high", "medium"}:
            return None
        entity = bounded(observation.entity, 120)
        request = (f"Investigate the {observation.kind} event for {entity or 'the workspace'} "
                   f"and report what changed, without making changes")[:500]
        try:
            from .contracts import Origin

            record = objectives.submit(request, origin=Origin.KERNEL, priority=2,
                                       budget_seconds=60)
        except Exception as exc:  # noqa: BLE001 - escalation must never break the pipeline
            self.store.events.append("event.escalation_failed", actor="system",
                                     target=observation.source, decision="failed",
                                     text=bounded(f"{type(exc).__name__}: {exc}", 300))
            return None
        objective_id = (record.get("objective") or {}).get("id")
        self.store.events.append("event.escalated", actor="system", target=observation.source,
                                 decision="objective", objective_id=objective_id,
                                 payload={"kind": observation.kind, "correlated": len(correlated)})
        return objective_id

    # ---------------------------------------------------------------- maintenance
    def expire(self, *, now=None) -> int:
        now = now or self.store.now()
        with self.store.write() as db:
            cursor = db.execute(
                "UPDATE event_observations SET status='expired' WHERE status='new' "
                "AND expires_at IS NOT NULL AND expires_at <= ?", (to_iso(now),))
            return int(cursor.rowcount or 0)

    def observations(self, *, limit: int = 50, entity: str | None = None,
                     status: str | None = None) -> list[dict[str, Any]]:
        clauses, args = [], []
        if entity:
            clauses.append("entity=?")
            args.append(entity)
        if status:
            clauses.append("status=?")
            args.append(status)
        sql = "SELECT * FROM event_observations"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self.store.read() as db:
            rows = db.execute(sql, args).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["payload"] = loads(item.pop("payload_json", "{}"), {})
            out.append(item)
        return out

    def get(self, observation_id: int) -> dict[str, Any] | None:
        with self.store.read() as db:
            row = db.execute("SELECT * FROM event_observations WHERE id=?",
                             (observation_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["payload"] = loads(item.pop("payload_json", "{}"), {})
        return item

    def stats(self) -> dict[str, Any]:
        with self.store.read() as db:
            by_status = {row["status"]: row["n"] for row in db.execute(
                "SELECT status, COUNT(*) AS n FROM event_observations GROUP BY status")}
            by_kind = {row["kind"]: row["n"] for row in db.execute(
                "SELECT kind, COUNT(*) AS n FROM event_observations GROUP BY kind ORDER BY n DESC LIMIT 20")}
            total = db.execute("SELECT COUNT(*) AS n FROM event_observations").fetchone()["n"]
            dupes = db.execute("SELECT COUNT(*) AS n FROM event_observations WHERE sees > 1").fetchone()["n"]
        return {"total": total, "by_status": by_status, "by_kind": by_kind,
                "repeated": dupes, "steps": 16}
