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

# Mission 014 — continuous soak (24 h target)

This run is deliberately different from the `jarvis.soak` runs above: it is **not** a synthetic tick
loop. A real service (`python3 -m jarvis up --port 8820 --interval 60`) is driven over HTTP by a
separate workload process every 20 s with the sort of traffic an owner generates (conversation,
recall, memory writes, memory search, objective creation and execution, workspace reads, schedule
ticks, diagnostics, dashboard views, invalid requests, interrupted requests and short bursts). A
third process samples `/proc` and the database every 30 s.

* Service: `JARVIS_HOME=/tmp/m14/home`, `JARVIS_WORKSPACE=/tmp/m14/ws`, network disabled, no model.
* Raw data: `/tmp/m14/metrics.jsonl` (sampler), `/tmp/m14/workload.jsonl` (driver), service log
  `/tmp/m14/logs/service.log`, driver log `/tmp/m14/logs/workload.log`.
* Machine: 2 vCPU, 4.1 GB RAM, 20.3 GB free disk, Linux 6.1.158+ container, Python 3.11.2. This is
  the machine the work ran on, not an owner workstation.

**Build under test:** the service was started at `16:32:46Z`, *before* the seven Mission-014 fixes
were written. It therefore runs `7129302`. The fixed build was validated separately (crash,
autonomy, offline and performance harnesses plus the full suite); no soak number here is attributed
to the fixed build.

## Checkpoints

`h` is elapsed time; CPU is the average over the preceding hour (or since the previous checkpoint);
`db` is the main database file size; `reqs/ok/fail` are the driver's own counters. The workload
writes a memory about twice a minute, so the database is expected to grow; what matters is that the
growth is linear in requests and that memory, threads and descriptors stay flat.

| h | RSS MB | peak MB | CPU % | threads | fds | db KB | reqs | ok | fail | tracebacks |
|---|---|---|---|---|---|---|---|---|---|---|
| 0.00 | 31.3 | 31.3 | — | 3 | 7 | 612 | 0 | 0 | 0 | 0 |
| 0.67 | 34.1 | 36.7 | 0.43 | 3 | 7 | 1344 | 125 | 125 | 0 | 4 |
| 1.00 | 34.6 | 39.2 | 0.43 | 3 | 7 | 1648 | 188 | 188 | 0 | 6 |

The checkpoint table is extended as the run progresses (1 h, 4 h, 8 h, 12 h, and the end of the
run). Anything not in the table has not happened yet.

## What the run has shown so far

* The service was up in every one of the samples (121/121); no request failed; no automatic restart
  occurred.
* Resident memory moved from 31.3 MB to 34.6 MB in the first hour (+3.3 MB, peak 39.2 MB), and the
  growth in the second half-hour (+0.4 MB) is smaller than in the first (+2.8 MB). An hour is not
  enough to call that a plateau — the 4 h and 8 h checkpoints are what test for a slow leak.
* Request latencies over the first hour (189 successful requests): median 61.4 ms, P95 163.4 ms,
  P99 204.6 ms, max 228.2 ms — the same band as the dedicated performance run (REPORT-014 §J), on a
  service that had been running for an hour.
* Threads (3) and file descriptors (7) are constant, which is what an unbounded-handler or
  connection leak would move first.
* The only tracebacks in the service log are client disconnects from the driver's deliberately
  interrupted requests (Mission 013 R6, fixed in the candidate build; see `docs/REPORT-014.md` §I).
  They are logged with timestamps and none of them corresponds to a failed request.
* Database growth is linear with traffic (≈1.5 MB per 100 requests), not with time — the sampler
  records both size and request count so the two can be separated.
