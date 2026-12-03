# Resource and soak measurements — 2026-12-03

Environment: headless Linux sandbox, 2 vCPU, Python 3.11.2, SQLite in WAL mode, no model provider,
no microphone/ASR/TTS, no notification channels. All numbers are measured on this machine; nothing is
extrapolated.

## Idle service

Method: `jarvis up --port 8801 --interval 3600` (one tick at start, then idle), sampled for 60 s from
`/proc/<pid>/stat` and `/proc/<pid>/status`.

| Metric | Value |
|---|---|
| Wall time sampled | 60 s |
| CPU | 3 clock ticks / 100 Hz = 0.03 CPU-s = **0.05 %** |
| Resident memory | **32 MB** (32 764 kB) |
| Threads | **3** |
| Runtime ticks in the window | 1 (the startup tick) |
| Database size | 0.6 MB |

## Runtime soak

Command: `PYTHONPATH=src python3 -m jarvis.soak --seconds 300 --interval 15 --monitors --out /tmp/soak-300.json`

| Metric | Value |
|---|---|
| Requested / actual duration | 300 s / **300.0 s** |
| Ticks | 20 |
| Failed ticks | 0 |
| Tick latency | min 27.5 ms · median **38.9 ms** · p95 **52.6 ms** · max 55.7 ms |
| Memory at start / end / max | 30.4 MB / 30.5 MB / 30.5 MB (**+0.1 MB**) |
| Database start / end | 626 688 B / 647 168 B (**+20 480 B** over 20 ticks) |
| Monitors enabled | workspace + system |

The database growth is tick bookkeeping (tick rows, events), not a leak of unbounded objects; the
report and the `runtime_ticks` table make it inspectable.

## 1-hour soak (Mission 013)

Command: `PYTHONPATH=src python3 -m jarvis.soak --seconds 3600 --interval 60 --monitors --home /tmp/soak-1h --out /tmp/soak-3600.json`

| Metric | Value |
|---|---|
| Requested / actual duration | 3 600 s / **3 600.0 s** (`08:09:17Z` → `13:31:52Z`) |
| Ticks | 60, **all `ok`** |
| Failed ticks | 0 |
| Tick latency | min 36.3 ms · median **46.0 ms** · p95 **68.8 ms** · max 114.0 ms |
| Memory at start / end / max | 30.6 MB / 30.7 MB / 30.7 MB (**+0.1 MB**) |
| Threads | 1 throughout |
| Database start / end | 626 688 B / 692 224 B (**+65 536 B** over 60 ticks) |
| Monitors | enabled (objectives, system, workflow) |

Sixty ticks in one hour is a light continuous load, not a stress test: it shows the loop, the
scheduler, monitor polling and the database stay flat in memory and bounded in growth while idle-ish
work runs. It is not evidence of multi-day stability.

## What was not measured

* **No 24 h, 48 h or 72 h soak.** One hour is the longest run measured (above). This environment does
  not allow a multi-day unbroken session, and no such result is claimed. The tool accepts any duration:
  `python -m jarvis.soak --seconds 86400 --interval 30 --out soak-24h.json`.
* No load test with a model provider (no key here).
* No browser/UI memory profile (no browser binary here).
* No multi-process contention benchmark beyond the lease and idempotency tests.

## Interpretation

For the intended deployment (one owner, one machine, intermittent conversation, a 30-second tick),
the service is idle almost all the time: 0.05 % CPU and 32 MB RSS at rest, ~40 ms of work per tick.
The next measurement that matters is a multi-day run on the target host, including its notification
channels and (if configured) model provider.
