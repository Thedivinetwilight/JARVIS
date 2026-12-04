"""Versioned SQLite schema migrations.

Contract
--------
* The schema version is stored in ``PRAGMA user_version``.
* Version 0 is either an empty file or a JARVIS v0.2 database (created before
  versioning existed). Migration 1 recreates the v0.2 baseline idempotently, so
  both cases converge.
* Before migrating a database that already contains tables, a consistent copy is
  written with the SQLite backup API to ``<home>/backups/``.
* Each migration runs inside one ``BEGIN IMMEDIATE`` transaction together with
  its ``user_version`` update. If any statement fails the transaction is rolled
  back and the file keeps its previous schema and data (tested).
* A database whose version is newer than this code refuses to open
  (:class:`SchemaTooNewError`) instead of being silently modified.
* Data-moving migrations verify row counts and abort on mismatch.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .util import PRIVATE_DIR_MODE, Clock, make_private, to_iso, utc_now


class MigrationError(RuntimeError):
    def __init__(self, message: str, *, version: int, backup: Path | None):
        super().__init__(message)
        self.version = version
        self.backup = backup


class SchemaTooNewError(RuntimeError):
    pass


class DatabaseIntegrityError(RuntimeError):
    pass


def fts5_available() -> bool:
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(x)")
            return True
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def split_script(script: str) -> list[str]:
    """Split SQL into complete statements (trigger bodies containing ';' stay intact)."""
    statements, buffer = [], ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise ValueError("Incomplete SQL statement in migration script")
    return statements


def _run(conn: sqlite3.Connection, script: str) -> None:
    for statement in split_script(script):
        conn.execute(statement)


# --------------------------------------------------------------------------------------
# Migration 1: the JARVIS v0.2 baseline (exact DDL from the v0.2 Store, idempotent).
# --------------------------------------------------------------------------------------
V02_BASELINE = """
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'todo', priority INTEGER NOT NULL DEFAULT 3,
  due_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, priority);
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY, category TEXT NOT NULL DEFAULT 'general',
  key TEXT NOT NULL, value TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 1.0,
  source TEXT NOT NULL DEFAULT 'user', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(category, key)
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL, decision TEXT NOT NULL,
  details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit(timestamp);
"""


def _migration_1(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, V02_BASELINE)


# --------------------------------------------------------------------------------------
# Migration 2: Genesis 0.1 persistent cognitive kernel.
# --------------------------------------------------------------------------------------
GENESIS_CORE = """
CREATE TABLE schema_migrations (
  version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL, backup_path TEXT
);
CREATE TABLE identity (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  system_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT 'JARVIS',
  principal TEXT NOT NULL, charter_version TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE runtime_instances (
  id TEXT PRIMARY KEY, version TEXT NOT NULL, schema_version INTEGER NOT NULL,
  pid INTEGER, started_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  ended_at TEXT, end_reason TEXT
);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY, channel TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
  started_at TEXT NOT NULL, last_active_at TEXT NOT NULL, ended_at TEXT,
  end_reason TEXT, turn_count INTEGER NOT NULL DEFAULT 0, summary_json TEXT
);
CREATE INDEX idx_sessions_channel ON sessions(channel, status, last_active_at);
CREATE TABLE state_kv (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '', decision TEXT NOT NULL DEFAULT '',
  session_id TEXT, cycle_id TEXT, caused_by INTEGER REFERENCES events(id) ON DELETE SET NULL,
  goal_id INTEGER, task_id INTEGER, memory_id INTEGER, operation_id INTEGER,
  text TEXT, payload_json TEXT NOT NULL DEFAULT '{}',
  sensitivity TEXT NOT NULL DEFAULT 'normal', expires_at TEXT
);
CREATE INDEX idx_events_session ON events(session_id, id);
CREATE INDEX idx_events_cycle ON events(cycle_id);
CREATE INDEX idx_events_kind ON events(kind, id);
CREATE INDEX idx_events_expiry ON events(expires_at) WHERE expires_at IS NOT NULL;

CREATE TABLE memory_items (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL DEFAULT 'fact', category TEXT NOT NULL DEFAULT 'general',
  key TEXT, value TEXT NOT NULL,
  epistemic TEXT NOT NULL DEFAULT 'source_claim', confidence TEXT NOT NULL DEFAULT 'medium',
  source TEXT NOT NULL DEFAULT 'user', source_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL, goal_id INTEGER,
  sensitivity TEXT NOT NULL DEFAULT 'normal', status TEXT NOT NULL DEFAULT 'active',
  supersedes_id INTEGER REFERENCES memory_items(id), superseded_by_id INTEGER REFERENCES memory_items(id),
  change_reason TEXT, volatility TEXT NOT NULL DEFAULT 'stable',
  valid_from TEXT, valid_to TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  last_verified_at TEXT, last_accessed_at TEXT, access_count INTEGER NOT NULL DEFAULT 0, expires_at TEXT
);
CREATE INDEX idx_memory_key ON memory_items(category, key, status);
CREATE INDEX idx_memory_status ON memory_items(status, updated_at);
CREATE TABLE memory_conflicts (
  id INTEGER PRIMARY KEY,
  item_a INTEGER NOT NULL REFERENCES memory_items(id), item_b INTEGER NOT NULL REFERENCES memory_items(id),
  detected_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  resolution TEXT, resolved_at TEXT, resolved_event_id INTEGER
);
CREATE INDEX idx_conflicts_status ON memory_conflicts(status);

CREATE TABLE goals (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  origin TEXT NOT NULL DEFAULT 'user', authorised INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'active', priority INTEGER NOT NULL DEFAULT 3,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  success_criteria TEXT NOT NULL DEFAULT '', due_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT,
  completion_evidence_json TEXT, source_event_id INTEGER
);
CREATE INDEX idx_goals_status ON goals(status, priority);
ALTER TABLE tasks ADD COLUMN goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN blocker TEXT;
ALTER TABLE tasks ADD COLUMN completion_evidence_json TEXT;
ALTER TABLE tasks ADD COLUMN completed_at TEXT;
ALTER TABLE tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN last_error TEXT;
ALTER TABLE tasks ADD COLUMN origin TEXT NOT NULL DEFAULT 'user';
CREATE INDEX idx_tasks_goal ON tasks(goal_id, position);
CREATE TABLE task_dependencies (
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  depends_on INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  PRIMARY KEY (task_id, depends_on), CHECK (task_id <> depends_on)
);

CREATE TABLE operations (
  id INTEGER PRIMARY KEY, correlation_id TEXT, session_id TEXT,
  capability TEXT NOT NULL, arguments_json TEXT NOT NULL, args_digest TEXT NOT NULL,
  idempotency_key TEXT UNIQUE, origin TEXT NOT NULL, risk TEXT NOT NULL,
  status TEXT NOT NULL, decision_reason TEXT NOT NULL DEFAULT '',
  requested_at TEXT NOT NULL, approved_at TEXT, approved_by TEXT,
  started_at TEXT, finished_at TEXT, timeout_s REAL NOT NULL,
  result_json TEXT, error_type TEXT, error_message TEXT,
  verified INTEGER, verification_note TEXT, runtime_instance TEXT
);
CREATE INDEX idx_operations_status ON operations(status, requested_at);
CREATE INDEX idx_operations_correlation ON operations(correlation_id);

CREATE TABLE cycles (
  id TEXT PRIMARY KEY, session_id TEXT, runtime_instance TEXT,
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
  intent TEXT, mode TEXT, input_event_id INTEGER, response_event_id INTEGER,
  stages_json TEXT NOT NULL DEFAULT '[]', memory_ids_json TEXT NOT NULL DEFAULT '[]',
  operation_ids_json TEXT NOT NULL DEFAULT '[]', provider TEXT, provider_outcome TEXT,
  validation_json TEXT NOT NULL DEFAULT '{}', error_stage TEXT, error_type TEXT
);
CREATE INDEX idx_cycles_session ON cycles(session_id, started_at);
"""

GENESIS_FTS = """
CREATE VIRTUAL TABLE memory_fts USING fts5(key, value, category, tokenize='porter unicode61');
CREATE TRIGGER memory_items_fts_insert AFTER INSERT ON memory_items WHEN new.status = 'active' BEGIN
  INSERT INTO memory_fts(rowid, key, value, category) VALUES (new.id, coalesce(new.key, ''), new.value, new.category);
END;
CREATE TRIGGER memory_items_fts_update AFTER UPDATE ON memory_items BEGIN
  DELETE FROM memory_fts WHERE rowid = old.id;
  INSERT INTO memory_fts(rowid, key, value, category)
    SELECT new.id, coalesce(new.key, ''), new.value, new.category WHERE new.status = 'active';
END;
CREATE TRIGGER memory_items_fts_delete AFTER DELETE ON memory_items BEGIN
  DELETE FROM memory_fts WHERE rowid = old.id;
END;
CREATE VIRTUAL TABLE episode_fts USING fts5(text, tokenize='porter unicode61');
CREATE TRIGGER events_fts_insert AFTER INSERT ON events
  WHEN new.kind = 'observation.received' AND new.text IS NOT NULL BEGIN
  INSERT INTO episode_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER events_fts_update AFTER UPDATE OF text ON events BEGIN
  DELETE FROM episode_fts WHERE rowid = old.id;
  INSERT INTO episode_fts(rowid, text)
    SELECT new.id, new.text WHERE new.kind = 'observation.received' AND new.text IS NOT NULL;
END;
CREATE TRIGGER events_fts_delete AFTER DELETE ON events BEGIN
  DELETE FROM episode_fts WHERE rowid = old.id;
END;
"""

_LEGACY_CONFIDENCE = "CASE WHEN confidence >= 0.8 THEN 'high' WHEN confidence >= 0.5 THEN 'medium' ELSE 'low' END"


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _migration_2(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, GENESIS_CORE)
    if ctx.fts5:
        _run(conn, GENESIS_FTS)
    stamp = to_iso(ctx.clock())

    # 1. Legacy audit rows become events (the unified experience log).
    audit_rows = _count(conn, "audit")
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) "
        "SELECT timestamp, action, actor, target, decision, details_json FROM audit ORDER BY id")
    if _count(conn, "events") != audit_rows:
        raise RuntimeError("audit -> events row count mismatch")
    conn.execute("DROP TABLE audit")

    # 2. Legacy memories become versioned memory items (history starts here).
    memory_rows = _count(conn, "memories")
    conn.execute(
        "INSERT INTO memory_items(kind, category, key, value, epistemic, confidence, source, status, "
        "change_reason, created_at, updated_at) "
        f"SELECT 'fact', category, key, value, 'source_claim', {_LEGACY_CONFIDENCE}, source, 'active', "
        "'migrated_from_v0.2', created_at, updated_at FROM memories ORDER BY id")
    if _count(conn, "memory_items") != memory_rows:
        raise RuntimeError("memories -> memory_items row count mismatch")
    conn.execute("DROP TABLE memories")

    # 3. Tasks marked done in v0.2 had no completion evidence; say so explicitly.
    conn.execute(
        "UPDATE tasks SET completion_evidence_json = ?, completed_at = updated_at WHERE status = 'done'",
        ('{"type":"legacy_unverified","note":"completed before evidence tracking (v0.2)"}',))

    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (stamp, "system.migrated", "system", "schema", "success",
         f'{{"to_version":2,"audit_rows":{audit_rows},"memory_rows":{memory_rows},"fts5":{str(ctx.fts5).lower()}}}'))


# --------------------------------------------------------------------------------------
# Migration 3: Mission 001 consolidation — scoped clients, reminders, audio sessions, plans.
#
# These tables were first written by the bbff local-first server (migrations
# 0001_core.sql .. 0003_reminder_delivery.sql) and are now part of the canonical
# schema so that a single database holds the whole system.
# --------------------------------------------------------------------------------------
INFRASTRUCTURE = """
CREATE TABLE clients (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, platform TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('operator','device')),
  scopes TEXT NOT NULL, token_digest TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  revoked_at TEXT, last_seen_at TEXT, token_prefix TEXT NOT NULL
);
CREATE INDEX idx_clients_kind ON clients(kind, revoked_at);

CREATE TABLE pairing_codes (
  code_digest TEXT PRIMARY KEY, label_hint TEXT NOT NULL, platform TEXT NOT NULL,
  scopes TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  redeemed_at TEXT, created_by TEXT NOT NULL
);

CREATE TABLE reminders (
  id TEXT PRIMARY KEY, task_id TEXT, title TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '', due_at TEXT NOT NULL,
  created_at TEXT NOT NULL, created_by TEXT NOT NULL,
  delivery_client_id TEXT, status TEXT NOT NULL DEFAULT 'pending',
  acknowledged_at TEXT
);
CREATE INDEX idx_reminders_due ON reminders(status, due_at);

CREATE TABLE reminder_deliveries (
  id TEXT PRIMARY KEY, reminder_id TEXT NOT NULL REFERENCES reminders(id) ON DELETE CASCADE,
  client_id TEXT NOT NULL,           -- a paired client id, or 'operator' (legacy token)
  status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
  last_attempt_at TEXT, delivered_at TEXT, acknowledged_at TEXT, created_at TEXT NOT NULL,
  UNIQUE (reminder_id, client_id)
);
CREATE INDEX idx_deliveries_client ON reminder_deliveries(client_id, status, created_at);

CREATE TABLE audio_sessions (
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,           -- a paired client id, or 'operator' (legacy token)
  status TEXT NOT NULL DEFAULT 'open',
  chunk_count INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, closed_at TEXT, expires_at TEXT NOT NULL
);
CREATE INDEX idx_audio_client ON audio_sessions(client_id, status);

CREATE TABLE audio_chunks (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES audio_sessions(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL, mime_type TEXT NOT NULL, data BLOB NOT NULL,
  size_bytes INTEGER NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (session_id, seq)
);

CREATE TABLE plans (
  id TEXT PRIMARY KEY, goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
  title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'proposed',
  replans INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  completed_at TEXT, failure_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_plans_status ON plans(status, created_at);

CREATE TABLE plan_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL, capability TEXT NOT NULL,
  arguments TEXT NOT NULL, purpose TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0, operation_id INTEGER,
  result_summary TEXT NOT NULL DEFAULT '',
  error_type TEXT NOT NULL DEFAULT '', error_message TEXT NOT NULL DEFAULT '',
  UNIQUE (plan_id, seq)
);
CREATE INDEX idx_plan_steps_plan ON plan_steps(plan_id, seq);
"""


def _migration_3(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, INFRASTRUCTURE)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":3,"tables":["clients","pairing_codes","reminders",'
         '"reminder_deliveries","audio_sessions","audio_chunks","plans","plan_steps"]}'))


# --------------------------------------------------------------------------------------
# Migration 4: Mission 002 objective-driven autonomy.
#
# An objective is the owner's request plus everything needed to judge it: the desired
# outcome, constraints, success criteria, the plan that pursues it and the recorded outcome.
# Plans gain per-step dependencies, success criteria and expected output so a step can be
# judged instead of assumed; events gain objective_id so every trace stays attributable.
# --------------------------------------------------------------------------------------
OBJECTIVES = """
CREATE TABLE objectives (
  id TEXT PRIMARY KEY,
  request TEXT NOT NULL,
  objective TEXT NOT NULL,
  desired_outcome TEXT NOT NULL DEFAULT '',
  constraints_json TEXT NOT NULL DEFAULT '[]',
  success_criteria_json TEXT NOT NULL DEFAULT '[]',
  memory_ids_json TEXT NOT NULL DEFAULT '[]',
  plan_id TEXT REFERENCES plans(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'planned',
  outcome TEXT,
  outcome_reason TEXT NOT NULL DEFAULT '',
  priority INTEGER NOT NULL DEFAULT 3,
  deadline TEXT,
  budget_json TEXT NOT NULL DEFAULT '{}',
  verification_json TEXT NOT NULL DEFAULT '{}',
  planner TEXT NOT NULL DEFAULT 'rules',
  origin TEXT NOT NULL DEFAULT 'user_command',
  attempts INTEGER NOT NULL DEFAULT 0,
  replans INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX idx_objectives_status ON objectives(status, created_at);
CREATE INDEX idx_objectives_outcome ON objectives(outcome);

ALTER TABLE plans ADD COLUMN objective_id TEXT;
ALTER TABLE plan_steps ADD COLUMN depends_on TEXT NOT NULL DEFAULT '[]';
ALTER TABLE plan_steps ADD COLUMN success_criteria TEXT NOT NULL DEFAULT '';
ALTER TABLE plan_steps ADD COLUMN expected_output TEXT NOT NULL DEFAULT '';
ALTER TABLE plan_steps ADD COLUMN optional INTEGER NOT NULL DEFAULT 0;
ALTER TABLE plan_steps ADD COLUMN risk TEXT NOT NULL DEFAULT '';
ALTER TABLE plan_steps ADD COLUMN replaced_from TEXT NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN objective_id TEXT;
CREATE INDEX idx_events_objective ON events(objective_id);
"""


def _migration_4(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, OBJECTIVES)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":4,"tables":["objectives"],'
         '"columns":["plans.objective_id","plan_steps.depends_on","plan_steps.success_criteria",'
         '"plan_steps.expected_output","plan_steps.optional","plan_steps.risk","plan_steps.replaced_from",'
         '"events.objective_id"]}'))



MISSION_003 = """
-- A lease fences one single-writer resource: an objective id, or a coarse namespace such as
-- 'scheduler:tick'. It is deliberately *not* foreign-keyed to objectives: namespaces are rows
-- too, and a lease must be able to outlive an objective without cascading away.
CREATE TABLE objective_leases (
  resource TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  token INTEGER NOT NULL DEFAULT 1,
  acquired_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX idx_objective_leases_expiry ON objective_leases(expires_at);

CREATE TABLE objective_schedules (
  id TEXT PRIMARY KEY,
  request TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 3,
  interval_seconds INTEGER,
  next_run_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'scheduled',
  deadline_minutes INTEGER,
  budget_seconds REAL NOT NULL DEFAULT 120,
  max_runs INTEGER,
  runs INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_run_at TEXT,
  last_objective_id TEXT,
  last_outcome TEXT
);
CREATE INDEX idx_schedules_due ON objective_schedules(status, next_run_at);
CREATE INDEX idx_schedules_priority ON objective_schedules(status, priority, next_run_at);

ALTER TABLE plans ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE plans ADD COLUMN replaces_plan_id TEXT;
ALTER TABLE plans ADD COLUMN superseded_by TEXT;
ALTER TABLE objectives ADD COLUMN schedule_id TEXT;
ALTER TABLE objectives ADD COLUMN scheduled_for TEXT;
ALTER TABLE objectives ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;

-- One objective per (schedule, scheduled slot): a second worker racing the same due slot
-- cannot create a duplicate objective even if it wins a different code path.
CREATE UNIQUE INDEX idx_objectives_schedule_slot ON objectives(schedule_id, scheduled_for)
  WHERE schedule_id IS NOT NULL;
"""


def _migration_5(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_003)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":5,"tables":["objective_leases","objective_schedules"],'
         '"columns":["plans.revision","plans.replaces_plan_id","plans.superseded_by",'
         '"objectives.schedule_id","objectives.scheduled_for","objectives.revision"]}'))

MISSION_004 = """
-- Mission 004: the model gateway's telemetry, the cognitive pipeline's run records and
-- the context assemblies it produced. Everything here is operational evidence: nothing
-- in these tables influences policy except reliability statistics read back by the gateway.
CREATE TABLE model_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  purpose TEXT NOT NULL DEFAULT 'respond',
  task_class TEXT NOT NULL DEFAULT 'general',
  outcome TEXT NOT NULL,
  latency_ms REAL NOT NULL DEFAULT 0,
  prompt_chars INTEGER NOT NULL DEFAULT 0,
  output_chars INTEGER NOT NULL DEFAULT 0,
  usage_json TEXT NOT NULL DEFAULT '{}',
  attempts INTEGER NOT NULL DEFAULT 1,
  fallback_from TEXT,
  validated INTEGER,
  error_kind TEXT,
  request_hash TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_model_calls_ts ON model_calls(ts);
CREATE INDEX idx_model_calls_provider ON model_calls(provider, model, ts);

CREATE TABLE pipeline_runs (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  request TEXT NOT NULL,
  intent TEXT,
  route TEXT,
  objective_id TEXT,
  resolution_json TEXT NOT NULL DEFAULT '{}',
  stages_json TEXT NOT NULL DEFAULT '[]',
  gateway_calls INTEGER NOT NULL DEFAULT 0,
  memory_writes INTEGER NOT NULL DEFAULT 0,
  answer TEXT,
  error_type TEXT
);
CREATE INDEX idx_pipeline_runs_session ON pipeline_runs(session_id, started_at);
CREATE INDEX idx_pipeline_runs_status ON pipeline_runs(status);

CREATE TABLE context_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  session_id TEXT,
  objective_id TEXT,
  purpose TEXT NOT NULL DEFAULT 'respond',
  budget_chars INTEGER NOT NULL,
  used_chars INTEGER NOT NULL,
  digest TEXT NOT NULL,
  sections_json TEXT NOT NULL DEFAULT '[]',
  omitted_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_context_snapshots_created ON context_snapshots(created_at);
"""


def _migration_6(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_004)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":6,"tables":["model_calls","pipeline_runs","context_snapshots"]}'))

MISSION_005 = """
ALTER TABLE memory_items ADD COLUMN importance REAL NOT NULL DEFAULT 0.5;
ALTER TABLE memory_items ADD COLUMN archived_at TEXT;
ALTER TABLE memory_items ADD COLUMN dedupe_key TEXT;

CREATE TABLE memory_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_id INTEGER NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
  to_id INTEGER NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
  relation TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0.5,
  created_at TEXT NOT NULL,
  UNIQUE(from_id, to_id, relation)
);
CREATE INDEX idx_memory_links_from ON memory_links(from_id, relation);
CREATE INDEX idx_memory_links_to ON memory_links(to_id, relation);

CREATE TABLE memory_entities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
  entity TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'term',
  created_at TEXT NOT NULL,
  UNIQUE(item_id, entity)
);
CREATE INDEX idx_memory_entities_entity ON memory_entities(entity);

CREATE TABLE memory_embeddings (
  item_id INTEGER PRIMARY KEY REFERENCES memory_items(id) ON DELETE CASCADE,
  model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  vector BLOB NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE memory_consolidations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy TEXT NOT NULL,
  target_id INTEGER,
  source_ids_json TEXT NOT NULL DEFAULT '[]',
  detail_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_memory_consolidations_created ON memory_consolidations(created_at);
"""


def _migration_7(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_005)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":7,"tables":["memory_links","memory_entities","memory_embeddings",'
         '"memory_consolidations"],"columns":["memory_items.importance","memory_items.archived_at",'
         '"memory_items.dedupe_key"]}'))


MISSION_006 = """
CREATE TABLE research_sessions (
  id TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'running',
  started_at TEXT NOT NULL,
  finished_at TEXT,
  queries_json TEXT NOT NULL DEFAULT '[]',
  subquestions_json TEXT NOT NULL DEFAULT '[]',
  sources_fetched INTEGER NOT NULL DEFAULT 0,
  sources_failed INTEGER NOT NULL DEFAULT 0,
  claims INTEGER NOT NULL DEFAULT 0,
  contradictions INTEGER NOT NULL DEFAULT 0,
  gaps_json TEXT NOT NULL DEFAULT '[]',
  answer TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'low',
  metrics_json TEXT NOT NULL DEFAULT '{}',
  objective_id TEXT,
  error_type TEXT
);
CREATE INDEX idx_research_sessions_started ON research_sessions(started_at);

CREATE TABLE research_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES research_sessions(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT '',
  rank INTEGER NOT NULL DEFAULT 0,
  quality REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'fetched',
  http_status INTEGER,
  content_sha256 TEXT,
  content_chars INTEGER NOT NULL DEFAULT 0,
  trust TEXT NOT NULL DEFAULT 'untrusted',
  injection_suspected INTEGER NOT NULL DEFAULT 0,
  failure TEXT,
  retrieved_at TEXT NOT NULL,
  UNIQUE(session_id, canonical_url)
);
CREATE INDEX idx_research_sources_session ON research_sources(session_id);

CREATE TABLE research_claims (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES research_sessions(id) ON DELETE CASCADE,
  source_id INTEGER REFERENCES research_sources(id) ON DELETE SET NULL,
  subquestion TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  support TEXT NOT NULL DEFAULT 'source_backed',
  confidence TEXT NOT NULL DEFAULT 'medium',
  contradiction_group TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_research_claims_session ON research_claims(session_id);

CREATE TABLE research_providers (
  name TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0,
  last_ok_at TEXT,
  last_error TEXT,
  calls INTEGER NOT NULL DEFAULT 0,
  failures INTEGER NOT NULL DEFAULT 0
);
"""


def _migration_8(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_006)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":8,"tables":["research_sessions","research_sources","research_claims",'
         '"research_providers"]}'))



MISSION_007 = """
CREATE TABLE computer_sessions (
  id TEXT PRIMARY KEY,
  request TEXT NOT NULL,
  plan_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'running',
  adapter_count INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  failure TEXT
);
CREATE INDEX idx_computer_sessions_started ON computer_sessions(started_at);

CREATE TABLE computer_actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT REFERENCES computer_sessions(id) ON DELETE CASCADE,
  adapter TEXT NOT NULL,
  action TEXT NOT NULL,
  detail_hash TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  started_at TEXT NOT NULL,
  finished_at TEXT,
  observation_json TEXT NOT NULL DEFAULT '{}',
  verified INTEGER NOT NULL DEFAULT 0,
  error_message TEXT
);
CREATE INDEX idx_computer_actions_session ON computer_actions(session_id);
"""


def _migration_9(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_007)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":9,"tables":["computer_sessions","computer_actions"]}'))


MISSION_008 = """
CREATE TABLE perception_observations (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  path TEXT NOT NULL DEFAULT '',
  sha256 TEXT,
  backend TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL DEFAULT '',
  confidence REAL NOT NULL DEFAULT 0,
  injection_suspected INTEGER NOT NULL DEFAULT 0,
  observation_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_perception_created ON perception_observations(created_at);
CREATE INDEX idx_perception_sha ON perception_observations(sha256);
"""


def _migration_10(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_008)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":10,"tables":["perception_observations"]}'))


MISSION_009 = """
CREATE TABLE voice_sessions (
  id TEXT PRIMARY KEY,
  mode TEXT NOT NULL DEFAULT 'session',
  status TEXT NOT NULL DEFAULT 'active',
  capture_kind TEXT NOT NULL DEFAULT '',
  asr_kind TEXT NOT NULL DEFAULT '',
  tts_kind TEXT NOT NULL DEFAULT '',
  audio_retained INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  error TEXT
);
CREATE INDEX idx_voice_sessions_started ON voice_sessions(started_at);

CREATE TABLE voice_turns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT REFERENCES voice_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '',
  confidence REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'transcribed',
  interrupted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_voice_turns_session ON voice_turns(session_id);
"""


def _migration_11(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_009)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":11,"tables":["voice_sessions","voice_turns"]}'))


MISSION_010 = """
CREATE TABLE monitor_sources (
  name TEXT PRIMARY KEY,
  kind TEXT NOT NULL,                    -- system | project | information | objective | workflow
  permission TEXT NOT NULL,              -- the scope an operator must grant to poll it
  enabled INTEGER NOT NULL DEFAULT 1,
  interval_seconds INTEGER NOT NULL DEFAULT 60,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_polled_at TEXT,
  last_error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE event_observations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  kind TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'low',      -- critical | high | medium | low | silent
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  entity TEXT NOT NULL DEFAULT '',
  correlation_id TEXT,
  observed_at TEXT NOT NULL,
  expires_at TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'new',        -- new | notified | suppressed | investigated | expired
  sees INTEGER NOT NULL DEFAULT 1,
  notification_id TEXT,
  UNIQUE (source, fingerprint)               -- dedup is a storage guarantee, not a Python check
);
CREATE INDEX idx_event_observations_time ON event_observations(observed_at);
CREATE INDEX idx_event_observations_entity ON event_observations(entity, observed_at);

CREATE TABLE notifications (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  priority TEXT NOT NULL,                -- critical | high | medium | low | silent
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  context_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'queued', -- queued | delivered | acknowledged | suppressed | expired
  dedupe_key TEXT,
  observation_id INTEGER,
  correlation_id TEXT,
  scheduled_for TEXT,
  delivered_at TEXT,
  acknowledged_at TEXT,
  expires_at TEXT
);
CREATE UNIQUE INDEX idx_notifications_dedupe ON notifications(dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX idx_notifications_status ON notifications(status, created_at);

CREATE TABLE notification_deliveries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  notification_id TEXT NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
  channel TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | delivered | failed | unsupported
  attempts INTEGER NOT NULL DEFAULT 0,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  delivered_at TEXT
);
CREATE INDEX idx_notification_deliveries_notification ON notification_deliveries(notification_id);

CREATE TABLE runtime_ticks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tick_no INTEGER NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  outcome TEXT NOT NULL DEFAULT 'running',
  details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_runtime_ticks_started ON runtime_ticks(started_at);

CREATE TABLE objective_watch (
  objective_id TEXT PRIMARY KEY REFERENCES objectives(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'watching',  -- watching | escalated | resolved
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  backoff_seconds INTEGER NOT NULL DEFAULT 60,
  next_check_at TEXT,
  last_check_at TEXT,
  note TEXT NOT NULL DEFAULT ''
);
"""


def _migration_12(conn: sqlite3.Connection, ctx: "MigrationContext") -> None:
    _run(conn, MISSION_010)
    conn.execute(
        "INSERT INTO events(ts, kind, actor, target, decision, payload_json) VALUES (?,?,?,?,?,?)",
        (to_iso(ctx.clock()), "system.migrated", "system", "schema", "success",
         '{"to_version":12,"tables":["monitor_sources","event_observations","notifications",'
         '"notification_deliveries","runtime_ticks","objective_watch"]}'))


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[sqlite3.Connection, "MigrationContext"], None]


@dataclass(frozen=True)
class MigrationContext:
    clock: Clock
    fts5: bool


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "v0.2 baseline", _migration_1),
    Migration(2, "genesis-0.1 persistent cognitive kernel", _migration_2),
    Migration(3, "mission-001 scoped clients, reminders, audio, plans", _migration_3),
    Migration(4, "mission-002 objective-driven autonomy", _migration_4),
    Migration(5, "mission-003 capabilities, leases and scheduling", _migration_5),
    Migration(6, "mission-004 model gateway and cognitive pipeline", _migration_6),
    Migration(7, "mission-005 contextual memory: kinds, links, entities, embeddings", _migration_7),
    Migration(8, "mission-006 research sessions, sources and claims", _migration_8),
    Migration(9, "mission-007 computer sessions and actions", _migration_9),
    Migration(10, "mission-008 perception observations", _migration_10),
    Migration(11, "mission-009 voice sessions and turns", _migration_11),
    Migration(12, "mission-010 runtime, monitoring, events, notifications", _migration_12),
)
LATEST_VERSION = MIGRATIONS[-1].version


@dataclass(frozen=True)
class MigrationReport:
    from_version: int
    to_version: int
    applied: tuple[int, ...]
    backup: Path | None
    fts5: bool


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=10000")
    # Migration 2 copies v0.2 rows and DROPs the old tables. Without secure_delete the freed
    # pages keep the old content on SQLite builds that do not enable it at compile time
    # (it is a per-connection setting), so a later `forget` could not erase those copies.
    conn.execute("PRAGMA secure_delete=ON")
    return conn


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]


def _backup(conn: sqlite3.Connection, backup_dir: Path, version: int, clock: Clock) -> Path:
    backup_dir.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    stamp = clock().strftime("%Y%m%dT%H%M%S")
    target = backup_dir / f"jarvis-schema{version}-{stamp}.sqlite3"
    n = 1
    while target.exists():
        target = backup_dir / f"jarvis-schema{version}-{stamp}-{n}.sqlite3"
        n += 1
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    make_private(target)          # a full copy of personal data: owner-only
    return target


def database_has_fts(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_fts'").fetchone() is not None


def apply_migrations(path: Path, *, backup_dir: Path, clock: Clock = utc_now,
                     use_fts5: bool | None = None,
                     migrations: tuple[Migration, ...] = MIGRATIONS) -> MigrationReport:
    """Bring the database at ``path`` to the latest schema. See module docstring."""
    fts5 = fts5_available() if use_fts5 is None else (use_fts5 and fts5_available())
    latest = migrations[-1].version
    conn = _open(path)
    try:
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise DatabaseIntegrityError(f"{path.name} is not a readable SQLite database: {exc}") from None
        if not result or result[0] != "ok":
            raise DatabaseIntegrityError(f"{path.name} failed integrity check: {result[0] if result else 'unknown'}")
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > latest:
            raise SchemaTooNewError(
                f"Database schema version {current} is newer than this JARVIS build supports ({latest}). "
                "Refusing to open it to avoid corrupting data; upgrade JARVIS instead.")
        if current >= 2 and database_has_fts(conn) and not fts5_available():
            raise DatabaseIntegrityError("This database uses SQLite FTS5, which this Python build lacks.")
        if current == latest:
            return MigrationReport(current, current, (), None, database_has_fts(conn))
        conn.execute("PRAGMA journal_mode=WAL")
        backup = _backup(conn, backup_dir, current, clock) if _user_tables(conn) else None
        ctx = MigrationContext(clock=clock, fts5=fts5)
        applied: list[int] = []
        for migration in migrations:
            if migration.version <= current:
                continue
            try:
                conn.execute("BEGIN IMMEDIATE")
                migration.apply(conn, ctx)
                conn.execute(f"PRAGMA user_version = {int(migration.version)}")
                if migration.version >= 2:
                    conn.execute(
                        "INSERT INTO schema_migrations(version, name, applied_at, backup_path) VALUES (?,?,?,?)",
                        (migration.version, migration.name, to_iso(clock()), str(backup) if backup else None))
                conn.execute("COMMIT")
            except Exception as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise MigrationError(
                    f"Migration {migration.version} ({migration.name}) failed and was rolled back: "
                    f"{type(exc).__name__}: {exc}", version=migration.version, backup=backup) from exc
            applied.append(migration.version)
        problems = [tuple(r) for r in conn.execute("PRAGMA foreign_key_check")]
        if problems:
            raise DatabaseIntegrityError(f"Foreign key check failed after migration: {problems[:5]}")
        return MigrationReport(current, latest, tuple(applied), backup, database_has_fts(conn))
    finally:
        conn.close()
