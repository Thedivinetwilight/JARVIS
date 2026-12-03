"""Bounded soak and resource measurement (Mission 012).

This is a measurement tool, not a benchmark claim. It runs the real runtime loop in-process for a
requested wall-clock duration, ticking at the requested interval, and records what the operating
system reports: resident memory, thread count, database size, tick latency and failures. The JSON
report says how long it actually ran — a 5-minute run is reported as 5 minutes, never as 24 hours.

Usage::

    PYTHONPATH=src python3 -m jarvis.soak --seconds 300 --interval 15 --out /tmp/soak.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .core import Jarvis
from .diagnostics import _rss_mb, _threads
from .util import to_iso, utc_now


def _db_bytes(path: Path) -> int:
    total = 0
    for candidate in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if candidate.exists():
            total += candidate.stat().st_size
    return total


def measure(*, seconds: float = 300.0, interval: float = 15.0, home: Path | None = None,
            enable_monitors: bool = False) -> dict[str, Any]:
    if seconds <= 0:
        raise ValueError("seconds must be positive")
    directory = tempfile.TemporaryDirectory() if home is None else None
    base = Path(home) if home else Path(directory.name)  # type: ignore[union-attr]
    base.mkdir(parents=True, exist_ok=True)
    workspace = base / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    settings = Settings(home=base / "home", workspace=workspace, network_enabled=False,
                        gemini_api_key="", gemini_model="none", host="127.0.0.1", port=8765,
                        log_level="CRITICAL", workspace_roots=(str(workspace),))
    app = Jarvis(settings)
    samples: list[dict[str, Any]] = []
    latencies: list[float] = []
    started_at = utc_now()
    wall_start = time.monotonic()
    try:
        if enable_monitors:
            for source in ("workspace", "system"):
                try:
                    app.monitors.set_enabled(source, True)
                except KeyError:
                    pass
        app.runtime.start()
        baseline_rss = _rss_mb()
        baseline_db = _db_bytes(Path(app.store.path))
        ticks = 0
        failed = 0
        while time.monotonic() - wall_start < seconds:
            tick_start = time.monotonic()
            report = app.runtime.tick()
            elapsed_ms = (time.monotonic() - tick_start) * 1000
            latencies.append(elapsed_ms)
            ticks += 1
            if report.get("outcome") == "failed":
                failed += 1
            samples.append({
                "at": to_iso(utc_now()), "tick": ticks, "outcome": report.get("outcome"),
                "errors": len(report.get("errors") or []), "tick_ms": round(elapsed_ms, 1),
                "rss_mb": _rss_mb(), "threads": _threads(),
                "db_bytes": _db_bytes(Path(app.store.path)),
            })
            remaining = seconds - (time.monotonic() - wall_start)
            time.sleep(max(0.0, min(interval, remaining)))
    finally:
        app.close()
        duration = time.monotonic() - wall_start
        if directory is not None:
            directory.cleanup()

    rss_values = [sample["rss_mb"] for sample in samples if sample["rss_mb"]]
    db_values = [sample["db_bytes"] for sample in samples]
    return {
        "suite": "soak-v1",
        "started_at": to_iso(started_at),
        "finished_at": to_iso(utc_now()),
        "requested_seconds": seconds,
        "actual_seconds": round(duration, 1),
        "interval_seconds": interval,
        "ticks": ticks,
        "failed_ticks": failed,
        "latency_ms": {
            "min": round(min(latencies), 1) if latencies else None,
            "median": round(statistics.median(latencies), 1) if latencies else None,
            "p95": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1) if latencies else None,
            "max": round(max(latencies), 1) if latencies else None,
        },
        "memory_mb": {
            "baseline": baseline_rss,
            "final": rss_values[-1] if rss_values else None,
            "max": max(rss_values) if rss_values else None,
            "growth": round((rss_values[-1] - baseline_rss), 1)
            if rss_values and baseline_rss and rss_values[-1] else None,
        },
        "database_bytes": {
            "baseline": baseline_db,
            "final": db_values[-1] if db_values else None,
            "growth": (db_values[-1] - baseline_db) if db_values else None,
        },
        "monitors_enabled": enable_monitors,
        "samples": samples,
        "honest_note": ("this is a bounded local soak on a headless CPU-only machine; it does not "
                        "substitute for a multi-day run, and no multi-day claim is made"),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run a bounded runtime soak and write a JSON report")
    parser.add_argument("--seconds", type=float, default=300.0)
    parser.add_argument("--interval", type=float, default=15.0)
    parser.add_argument("--home", default=None, help="Use this home directory instead of a temporary one")
    parser.add_argument("--monitors", action="store_true", help="Enable workspace and system sources")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    report = measure(seconds=args.seconds, interval=args.interval,
                     home=Path(args.home) if args.home else None,
                     enable_monitors=args.monitors)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {key: report[key] for key in ("actual_seconds", "ticks", "failed_ticks", "latency_ms",
                                            "memory_mb", "database_bytes", "honest_note")}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
