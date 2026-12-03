"""Backup and restore (Mission 012).

A backup is a consistent SQLite snapshot taken with ``Connection.backup`` while the service keeps
running (WAL readers are not blocked), plus a small JSON manifest so the owner can tell what a file
is without opening it. Restore is deliberately conservative:

* the archive is validated (SQLite header, integrity check, schema version) **before** anything on
  disk is touched;
* the current database is copied aside as a pre-restore backup, so a bad restore is reversible;
* stale ``-wal``/``-shm`` files are removed, otherwise SQLite could replay transactions that do not
  belong to the restored file;
* the restored file keeps owner-only permissions (0600).

Restore runs from the CLI before the application opens the database, so no process holds it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from .migrations import LATEST_VERSION
from .util import to_iso, utc_now

if TYPE_CHECKING:  # pragma: no cover
    from .db import Store

DATABASE_NAME = "jarvis.sqlite3"
BACKUP_DIR = "backups"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp() -> str:
    return utc_now().strftime("%Y%m%dT%H%M%SZ")


def create_backup(store: "Store", destination: Path | None = None) -> dict[str, Any]:
    """Take a consistent snapshot of the live database and write a manifest next to it."""
    source = Path(store.path)
    target = Path(destination) if destination else source.parent / BACKUP_DIR / f"jarvis-{_stamp()}.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.exists():
        raise FileExistsError(f"{target} already exists; refusing to overwrite a backup")
    # Connections are closed explicitly: a connection left to the garbage collector can emit a
    # ResourceWarning, and Python 3.13 surfaces those where 3.11 does not (CI found this).
    with store.read() as db, closing(sqlite3.connect(target)) as copy:
        db.backup(copy)
    os.chmod(target, 0o600)
    integrity = _check_backup(target)
    manifest = {
        "format": "jarvis-backup-v1",
        "created_at": to_iso(utc_now()),
        "version": __version__,
        "schema_version": LATEST_VERSION,
        "source": str(source),
        "path": str(target),
        "bytes": target.stat().st_size,
        "sha256": _sha256(target),
        "integrity": integrity,
    }
    target.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _check_backup(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(str(path))
    with path.open("rb") as handle:
        header = handle.read(16)
    if header != b"SQLite format 3\x00":
        raise ValueError(f"{path} is not a SQLite database")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        quick = db.execute("PRAGMA quick_check").fetchone()[0]
        row = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone() if _has_table(db, "schema_migrations") else None
        foreign = db.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        db.close()
    return {"quick_check": quick, "schema_version": int(row[0]) if row and row[0] is not None else None,
            "foreign_key_violations": len(foreign)}


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def restore_backup(home: Path, archive: Path, *, confirm: bool = False) -> dict[str, Any]:
    """Replace the database in ``home`` with ``archive`` after validating it."""
    home = Path(home)
    archive = Path(archive).expanduser().resolve()
    if not confirm:
        raise ValueError("restore replaces the live database; pass --yes after taking your own copy")
    database = home / DATABASE_NAME
    if not database.exists():
        raise FileNotFoundError(f"no database at {database}; run `jarvis init` first")
    if archive == database:
        raise ValueError("refusing to restore a file onto itself")
    integrity = _check_backup(archive)
    if integrity["quick_check"] != "ok":
        raise ValueError(f"backup failed its integrity check: {integrity['quick_check']!r}")
    schema = integrity["schema_version"]
    if schema is not None and schema > LATEST_VERSION:
        raise ValueError(f"backup schema {schema} is newer than this build ({LATEST_VERSION}); upgrade first")

    backup_dir = home / BACKUP_DIR
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    safety = backup_dir / f"pre-restore-{_stamp()}.sqlite3"
    quarantined: Path | None = None
    try:
        with closing(sqlite3.connect(database)) as live, closing(sqlite3.connect(safety)) as copy:
            live.backup(copy)
    except sqlite3.DatabaseError:
        # A corrupt live database is the common reason to restore. Failing here would make
        # the documented recovery path unusable, and a zero-byte file is not a safety copy:
        # keep the damaged file as evidence and carry on with the validated archive.
        safety.unlink(missing_ok=True)
        quarantined = database.with_name(f"{database.name}.corrupt-{_stamp()}")
        shutil.move(str(database), str(quarantined))
        os.chmod(quarantined, 0o600)
    else:
        os.chmod(safety, 0o600)

    for suffix in ("-wal", "-shm"):
        stale = database.with_name(database.name + suffix)
        if stale.exists():
            stale.unlink()
    shutil.copyfile(archive, database)
    os.chmod(database, 0o600)
    return {
        "restored": True,
        "from": str(archive),
        "to": str(database),
        "schema_version": schema,
        "safety_copy": str(safety) if quarantined is None else None,
        "quarantined_corrupt_database": str(quarantined) if quarantined else None,
        "sha256": _sha256(database),
        "integrity": _check_backup(database),
        "note": "start JARVIS normally; migrations run forward if the backup is older",
    }
