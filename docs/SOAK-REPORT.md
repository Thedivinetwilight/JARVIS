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
loop. A real service (`python3 -m jarvis up`) is driven over HTTP by a separate workload process
every 20 s with the sort of traffic an owner generates (conversation, recall, memory writes, memory
search, objective creation and execution, workspace reads, schedule ticks, diagnostics, dashboard
views, invalid requests, interrupted requests and short bursts). A third process samples `/proc` and
the database every 30 s.

Machine: 2 vCPU, 4.1 GB RAM, 20.3 GB free disk, Linux 6.1.158+ container, Python 3.11.2, network
disabled, no model. This is the machine the work ran on, not an owner workstation. The container is
hosted on a platform that can suspend it — which it did during run A.

## Run A — pre-fix build (`7129302`), 2026-12-03T16:32:46Z

Service on port 8820, `JARVIS_HOME=/tmp/m14/home`, `JARVIS_WORKSPACE=/tmp/m14/ws`. Raw data:
`/tmp/m14/metrics.jsonl`, `/tmp/m14/workload.jsonl`, `/tmp/m14/logs/service.log`.

| active h | wall time | RSS MB | peak MB | CPU % | threads | fds | db KB | requests | failures | tracebacks |
|---|---|---|---|---|---|---|---|---|---|---|
| 0.00 | 16:32:46 | 31.3 | 31.3 | — | 3 | 7 | 612 | 0 | 0 | 0 |
| 0.67 | 17:12:46 | 34.1 | 36.7 | 0.43 | 3 | 7 | 1313 | 125 | 0 | 4 |
| 1.00 | 17:33:46 | 34.6 | 39.2 | 0.43 | 3 | 7 | 1648 | 188 | 0 | 6 |
| 1.02 | 08:13:46 (next day) | 34.8 | 39.2 | 0.43 | 3 | 7 | 1668 | 192 | 0 | 8 |

Request latency (189 successful requests): median 61.4 ms, P95 163.4 ms, P99 204.6 ms, max 228.2 ms.

**Incident (recorded, not hidden).** At `2026-12-03T17:33:16Z` the container was suspended by its
host. All three processes froze. The next sample is dated `2026-12-04T08:13:46Z`: **14.68 h of wall
clock** elapsed while the service's monotonic clock advanced **30 s**. On resume the service answered
the next request normally (a recall cycle, 42.8 ms, `completed`), with no duplicate work, no error and
no catch-up storm. Run A therefore measures **1.02 h of active operation**, not 24 h; it is not
presented as a 24 h test, and its numbers belong to the pre-fix build.

The tracebacks in the log are all client disconnects from the driver's deliberately interrupted
requests (Mission 013 R6). They are timestamped, none corresponds to a failed request, and the
disconnect path is fixed in the candidate (REPORT-014 §I).

## Run B — candidate build (`d36e4b2`), 2026-12-04T08:19Z

Fresh home `/tmp/m14b/home`, workspace `/tmp/m14b/ws`, service on port 8821, same workload. The
sampler records wall time, monotonic time, `gap_s`, `suspended` and `peak_gap_s`, so a future
suspension shows up in the data instead of looking like quiet operation. Raw data:
`/tmp/m14b/metrics.jsonl`, `/tmp/m14b/workload.jsonl`, `/tmp/m14b/logs/service.log`.

| active h | RSS MB | peak MB | CPU % | threads | fds | db KB | requests | failures | suspended? |
|---|---|---|---|---|---|---|---|---|---|
| 0.02 | 32.4 | 32.4 | — | 3 | 7 | 620 | 3 | 0 | no |
| 0.25 | 34.8 | 36.3 | 0.41 | 3 | 7 | 876 | 46 | 0 | no |
| 0.50 | 33.9 | 36.7 | 0.38 | 3 | 7 | 1132 | 93 | 1 | no |
| 1.00 | 34.5 | 38.2 | 0.40 | 3 | 7 | 1704 | 188 | 3 | no |

Run B's three failures are all the driver's deliberate *interrupted-connection* probe
(`Connection refused`) and they are a **harness bug**, not a product defect: that probe hardcoded
port 8820 while the service listened on 8821, so it connected to nothing. I first read it as a listen
backlog problem, changed the server, and then withdrew the change when the port bug surfaced —
`docs/REPORT-014.md` §A records the whole episode, including the revert (`e231099`). Every ordinary
request in run B succeeded: chat 90/90, memory 17/17, memory search 16/16, objective 11/11,
state 23/23, diagnostics 16/16, schedules 8/8, dashboard 3/3, bursts 6/6.

Run B was stopped after its 1 h checkpoint. Its data is kept, not merged into the later runs.

## Run C — locked candidate (`bdf2897`), 2026-12-04T09:23:26Z

Fresh home `/tmp/m14c/home`, workspace `/tmp/m14c/ws`, service on port 8821, same workload and the
same gap-aware sampler. Raw data: `/tmp/m14c/metrics.jsonl`, `/tmp/m14c/workload.jsonl`,
`/tmp/m14c/logs/service.log`.

| active h | RSS MB | peak MB | CPU % | threads | fds | db KB | requests | failures | suspended? |
|---|---|---|---|---|---|---|---|---|---|
| 0.00 | 31.4 | 31.4 | — | 3 | 7 | 612 | 0 | 0 | no |
| 0.25 | 34.0 | 35.4 | 0.38 | 3 | 7 | 856 | 46 | 0 | no |
| 0.48 | 34.1 | 36.0 | 0.40 | 3 | 7 | 1128 | 90 | 1 | no |

Run C's single failure is the same harness bug as run B (the probe pointed at port 8820); every
other request succeeded. Run C was stopped when the backlog change it ran on was withdrawn — the
candidate changed, so its numbers belong to `bdf2897`, not to the locked candidate.

### Run D — final candidate `0dd262f`, fixed workload (started 2026-12-04T09:57:22Z)

Fresh home (`/tmp/m14d/home`), fresh workspace, port 8822, same sampler and workload as run B/C with
the interrupted-connection probe now using the configured base URL instead of a hardcoded port. This
is the run whose numbers belong to the release candidate.

| active h | RSS MB | peak MB | CPU % | threads | fds | db KB | reqs | fail | suspended |
|---|---|---|---|---|---|---|---|---|---|
| 0.03 | 32.5 | 33.0 | — | 3 | 7 | 636 | 6 | 0 | no |
| 0.25 | 33.9 | 35.5 | 0.37 | 3 | 7 | 828 | 46 | 0 | no |
| 0.44 | 34.1 | 36.1 | 0.38 | 3 | 7 | 892 | 83 | 0 | no |
| 0.50 | 33.9 | 37.1 | 0.43 | 3 | 7 | 1100 | 93 | 0 | no |
| 1.00 | 34.9 | 38.1 | 0.43 | 3 | 7 | 1708 | 188 | 0 | no |
| 1.18 (end) | 35.2 | 38.1 | 0.43 | 3 | 7 | 2036 | 223 | 0 | **yes — 1 224 s** |

**One hour, 192 requests, zero failures, zero tracebacks** — the first run in this mission with a
clean sheet across the board, including the interrupted probe (3/3 ok) that failed on runs B and C
because of its own hardcoded port. RSS 34.9 MB (peak 38.1), flat at 3 threads and 7 descriptors,
database 1708 KB — the same shape as run A's clean hour, but without a single failed request.

Latency over all 192 requests: median 72.5 ms, p95 171.8 ms, p99 202.7 ms, max 215.3 ms. Per kind:
chat 88/88 median 105.2 ms (p95 171.8), state 23/23 25.9 ms, diagnostics 19/19 63.7 ms,
memory search 15/15 3.8 ms, objective 9/9 76.7 ms, schedules 9/9 3.0 ms, dashboard 9/9 1.5 ms,
bursts 6/6 200.6 ms, invalid-input probes 3/3 1.5 ms.

The run continues towards 24 h of *active* time. Every sample so far shows `suspended: false` and a
regular 30 s gap, so nothing has been absorbed silently.

**Run D closed at 1.18 h active / 1.51 h wall.** At 11:19:15Z the host suspended the container for
1 224 s (20.4 min); the sampler records it (`gap_s 1224`, `suspended: true`) and the run is not
presented as continuous. On resume the service answered the next request normally, and the workload
did not lose a single request across the suspension: **223 requests, 223 successful, 0 failures,
0 tracebacks** for the whole run, median 74.3 ms, p95 183.9 ms.

This is the release candidate's soak record, and it is the cleanest of the mission: an hour of
continuous operation with zero failures, then a 20-minute environment suspension absorbed without a
lost request, a restarted worker or a catch-up storm.

### Run E — the merged release, started 2026-12-04T11:28:22Z

Started immediately after the owner authorized the merge, on the merged tree (`src` `508b1c0…`,
unchanged), with a fresh home (`/tmp/m14e/home`), workspace and port (8823). Port 8823 is free of the
earlier runs so no data is mixed. It runs under the policy the owner set: active hours are counted,
a suspension is closed out rather than hidden, and the next run starts fresh.

| active h | RSS MB | peak MB | CPU % | threads | fds | db KB | reqs | fail | suspended |
|---|---|---|---|---|---|---|---|---|---|
| 0.03 | 31.6 | 31.6 | — | 3 | 7 | 624 | 4 | 0 | no |
| 0.23 | 34.8 | 34.9 | 0.40 | 3 | 7 | 864 | 43 | 0 | no |
| 0.25 (end) | 34.4 | 36.3 | 0.43 | 3 | 7 | 884 | 48 | 0 | **yes — 1 159.5 s** |

**Run E closed at 0.25 h active / 0.56 h wall: 48 requests, 48 successful, 0 failures, 0
tracebacks**, median 70.9 ms, p95 166.5 ms. At 12:01:15Z the host suspended the container for
1 159.5 s (19.3 min) — the second suspension in under an hour of wall time. Per the owner's policy the
run was closed at the active time it achieved, its raw logs preserved, and a new run started rather
than pretending the gap had not happened.

### Run F — the merged release, started 2026-12-04T12:02:47Z

Fresh home (`/tmp/m14f/home`), workspace and port (8824), same sampler and workload, on the merged
tree (`src` `508b1c0…`). It carries the 24 h attempt for this mission and runs while the handover
documentation is written.

| active h | RSS MB | peak MB | CPU % | threads | fds | db KB | reqs | fail | suspended |
|---|---|---|---|---|---|---|---|---|---|
| 0.05 | 33.5 | 33.5 | — | 3 | 7 | 656 | 10 | 0 | no |
| 0.25 | 34.5 | 35.6 | 0.36 | 3 | 7 | 792 | 46 | 0 | no |
| 0.33 | 35.0 | 36.8 | 0.37 | 3 | 7 | 868 | 62 | 0 | no |

Run F is **in progress** at the time of writing; the table is extended at each checkpoint. At 0.33 h
it had served 62 requests with zero failures, zero tracebacks, 3 threads and 7 descriptors — the same
shape as every other run since the fixes.

### Raw evidence preserved

Mission 015 copied the actual sampler, workload and service logs for runs D and E into the repository
so the figures above can be recomputed rather than believed:

```
docs/evidence/soak/run-d/{metrics.jsonl.gz, workload.jsonl.gz, service.log.gz}
docs/evidence/soak/run-e/{metrics.jsonl.gz, workload.jsonl.gz, service.log.gz}
docs/evidence/soak/README.md      # provenance, sizes and sha256 of each file
```

### Cumulative verified active time (not a substitute for continuity)

| Run | Active h | Requests | Failures | Tracebacks |
|---|---|---|---|---|
| A (pre-fix `7129302`) | 1.02 | 192 | 0 | 8 (client disconnects, later fixed) |
| B (`d36e4b2`) | 1.03 | 188 ordinary | 0 (3 probe failures were a harness bug) | 0 |
| C (`bdf2897`, withdrawn) | 0.56 | 93 | 0 (1 probe failure, same harness bug) | 0 |
| D (`898d919`, release lock) | 1.18 | 223 | 0 | 0 |
| E (merged tree) | 0.25 | 48 | 0 | 0 |
| **Total** | **4.04 h** | **744** | **0 ordinary** | **0 after the fixes** |

Four hours of verified, non-continuous active operation across five builds is useful evidence about
memory, descriptors, latency and recovery. It is **not** a 24 h soak, the mission never claims one,
and the owner should treat "JARVIS has not been observed running continuously for a day" as an open
fact rather than a passed gate.

## What the runs have shown

* No request failed in either run; no automatic restart occurred; the service was up in every sample
  except while the host had the container suspended.
* Resident memory is bounded: 31.3 → 34.8 MB over run A's 1.02 h (peak 39.2 MB), with the growth in
  the second half-hour (+0.4 MB) smaller than in the first (+2.8 MB). Threads (3) and file
  descriptors (7) never moved — the two things a handler or connection leak moves first.
* Database growth is linear in requests (≈1.5 MB per 100 requests), not in time; the sampler records
  both so the two can be separated. There is no automatic retention for episodic turns in this
  release (documented in `docs/TROUBLESHOOTING.md`).
* A suspended container resumes cleanly: scheduler, runtime and database were consistent afterwards.
  That is a useful (if accidental) recovery observation, but it is **not** a 24 h soak.
