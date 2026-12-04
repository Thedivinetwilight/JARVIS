"""Backup and restore of the local database (Mission 012).

A backup is a real SQLite snapshot taken while the store is open. Restore is validated, keeps a
safety copy and refuses anything that would make the database worse (corrupt archive, newer schema,
missing confirmation).
"""
from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from conftest import make_settings, open_sqlite
from jarvis.backup import create_backup, restore_backup
from jarvis.core import Jarvis


def _open(tmp_path):
    app = Jarvis(make_settings(tmp_path))
    return app


def test_backup_is_consistent_and_documented(tmp_path):
    app = _open(tmp_path)
    try:
        app.store.memory.remember("the deploy freeze starts Friday", key="deploy_freeze")
        manifest = create_backup(app.store)
    finally:
        app.close()
    path = tmp_path / manifest["path"]
    assert path.exists() and manifest["bytes"] == path.stat().st_size
    assert manifest["integrity"]["quick_check"] == "ok"
    assert len(manifest["sha256"]) == 64
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    sidecar = json.loads(path.with_suffix(".json").read_text())
    assert sidecar["format"] == "jarvis-backup-v1" and sidecar["path"] == str(path)


def test_restore_brings_back_the_snapshot_and_keeps_a_safety_copy(tmp_path):
    app = _open(tmp_path)
    try:
        app.store.memory.remember("first fact", key="first")
        manifest = create_backup(app.store)
        app.store.memory.remember("second fact", key="second")
    finally:
        app.close()

    result = restore_backup(tmp_path / "home", tmp_path / manifest["path"], confirm=True)
    assert result["restored"] is True and result["integrity"]["quick_check"] == "ok"
    assert tmp_path / result["safety_copy"] in list((tmp_path / "home" / "backups").glob("pre-restore-*"))

    app = _open(tmp_path)
    try:
        values = [item["value"] for item in app.store.memory.list(limit=50)]
    finally:
        app.close()
    assert values == ["first fact"]


def test_restore_requires_explicit_confirmation(tmp_path):
    app = _open(tmp_path)
    try:
        manifest = create_backup(app.store)
    finally:
        app.close()
    with pytest.raises(ValueError, match="--yes"):
        restore_backup(tmp_path / "home", tmp_path / manifest["path"], confirm=False)


def test_restore_rejects_a_newer_schema(tmp_path):
    app = _open(tmp_path)
    try:
        manifest = create_backup(app.store)
    finally:
        app.close()
    archive = tmp_path / manifest["path"]
    with open_sqlite(archive) as db:
        db.execute("DELETE FROM schema_migrations")
        db.execute("INSERT INTO schema_migrations (version, name, applied_at) "
                   "VALUES (9999, 'future', '2099-01-01T00:00:00+00:00')")
        db.commit()
    with pytest.raises(ValueError, match="newer than this build"):
        restore_backup(tmp_path / "home", archive, confirm=True)


def test_restore_rejects_a_non_sqlite_file(tmp_path):
    app = _open(tmp_path)
    app.close()
    fake = tmp_path / "not-a-db.sqlite3"
    fake.write_text("this is not a database")
    with pytest.raises(ValueError, match="not a SQLite database"):
        restore_backup(tmp_path / "home", fake, confirm=True)


def test_cli_backup_and_restore_round_trip(tmp_path):
    from conftest import run_cli

    home = tmp_path / "home"
    assert run_cli(home, "memory", "save", "freeze", "Friday 18:00").returncode == 0
    created = run_cli(home, "backup")
    assert created.returncode == 0, created.stderr
    manifest = json.loads(created.stdout)
    assert (home / "jarvis.sqlite3").exists()

    assert run_cli(home, "memory", "save", "after", "this should disappear").returncode == 0
    restored = run_cli(home, "restore", manifest["path"], "--yes")
    assert restored.returncode == 0, restored.stderr
    report = json.loads(restored.stdout)
    assert report["restored"] is True

    hits = json.loads(run_cli(home, "memory", "search", "freeze").stdout)
    assert hits and hits[0]["value"] == "Friday 18:00"
    assert json.loads(run_cli(home, "memory", "search", "disappear").stdout) == []


def test_restore_recovers_a_corrupt_live_database(tmp_path):
    """Mission 013: `jarvis restore` crashed with a traceback when the live DB was unreadable.

    Losing the database is exactly when restore is needed, so a corrupt live file is kept as
    evidence (not a zero-byte "safety copy") and the validated archive is restored.
    """
    home = tmp_path / "home"
    app = _open(home)
    app.store.memory.remember("a fact worth keeping", source="test", kind="fact")
    manifest = create_backup(app.store, tmp_path / "snap.sqlite3")
    app.close()
    (home / "jarvis.sqlite3").write_bytes(b"not a database at all")

    result = restore_backup(home, tmp_path / manifest["path"], confirm=True)

    assert result["restored"] is True
    assert result["integrity"]["quick_check"] == "ok"
    assert result["safety_copy"] is None
    quarantined = Path(result["quarantined_corrupt_database"])
    assert quarantined.read_bytes() == b"not a database at all"
    assert not list((home / "backups").glob("pre-restore-*.sqlite3"))
    reopened = _open(home)
    try:
        assert any("a fact worth keeping" in (row.get("value") or row.get("text") or "") for row in reopened.store.memory.list())
    finally:
        reopened.close()
