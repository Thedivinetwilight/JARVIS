# Soak evidence — runs D and E (Mission 014/015)

These are the **raw** files produced by the soak harness while JARVIS `1.0.0rc1` was running. They are
committed so that every figure in `docs/SOAK-REPORT.md` and `docs/REPORT-015.md` §D can be recomputed
instead of believed. They contain no personal data, no API tokens and no request bodies — only
timings, counters and process/resource measurements.

## What produced them

| Piece | File (not shipped, `/tmp` only) | What it does |
|---|---|---|
| Service | `python3 -m jarvis up --port 88xx --interval 60` | the product under test: API, dashboard, scheduler, runtime |
| Sampler | `/tmp/m14b/sample.py` | every 30 s: wall clock, monotonic clock, gap, pid, listening state, tracebacks in the log, DB/WAL sizes, request counters, `/proc` CPU ticks, threads (`/proc/<pid>/status`), RSS, file descriptors |
| Workload | `/tmp/m14/workload.py` | one realistic HTTP request every 20 s: conversation, state, diagnostics, memory write/search, objective, schedules, workspace read, dashboard, invalid input, 5-request bursts every 10 min, and an interrupted-connection probe every 10 min |
| Analyser | `/tmp/m14b/analyze.py` | gap-aware aggregation used to fill the tables (active hours, not wall hours) |

**Suspension detection:** the sampler records `gap_s` (wall time between samples). A gap above 90 s
means the container was frozen by its host; the run's *active* duration is computed from monotonic
time, so suspended time is never counted as runtime.

## Runs

| Directory | Build | Started (UTC) | Closed | Active | Requests | Failures |
|---|---|---|---|---|---|---|
| `run-d/` | `898d919` (release lock) | 2026-12-04T09:57:20 | 11:28 by host suspension (1 224 s) | 1.18 h | 223 | 0 |
| `run-e/` | merged tree (`508b1c0…`) | 2026-12-04T11:28:25 | 12:02 by host suspension (1 159.5 s) | 0.25 h | 48 | 0 |

Runs A, B and C (Missions 013/014) are described in `docs/SOAK-REPORT.md` but their raw files were
not preserved in the repository; that is stated there rather than implied.

## Files and hashes

```
fa2e6ea1a076cf4a606cc08691c2a1969d8f4324046dc8e83c4362df5fc8e83d  run-d/metrics.jsonl.gz   (143 samples)
1bb3c2986281aadb15c592b75e9f48cf2f499affc34f247428b57d6e58c9b3b9  run-d/workload.jsonl.gz  (238 lines: 223 requests + summaries)
3e3cf34056a02cbeaa356f4a6488387e5db82e1814488ba7426050305c690d7b  run-d/service.log.gz     (101 lines)
ccfa91eed73d267106bf22db128be8b648e7502f01b7d3515bf3b9d954e44601  run-e/metrics.jsonl.gz   (31 samples)
c1745fa746062bda3d830b4dfa2bdbdf4d539abff12035e3899a7a5095dcced9  run-e/workload.jsonl.gz  (52 lines: 48 requests + summaries)
51ceb4ed07db0bba844e8f1bfa2812ffb0395048cacb4bbdbc40985bc0d1ce18  run-e/service.log.gz     (36 lines)
```

## How to recompute

```bash
zcat docs/evidence/soak/run-d/metrics.jsonl.gz | python3 -c "
import json,sys
rows=[json.loads(l) for l in sys.stdin]
print('samples', len(rows))
print('active h', round(rows[-1]['t']/3600, 2))
print('suspensions', [(r['at'], round(r['gap_s'])) for r in rows if r['suspended']])
print('last rss MB', round(rows[-1]['rss_kb']/1024, 1), 'peak', round(max(r['peak_rss_kb'] for r in rows)/1024, 1))
print('tracebacks', rows[-1]['tracebacks_in_logs'])"

zcat docs/evidence/soak/run-d/workload.jsonl.gz | python3 -c "
import json,sys
rows=[json.loads(l) for l in sys.stdin if l.strip()]
reqs=[r for r in rows if 'kind' in r]
print('requests', len(reqs), 'failures', sum(1 for r in reqs if not r['ok']))"
```

## Honest boundary

Two runs totalling 1.43 h of active time, each ending in a host suspension, plus the earlier runs
described in `docs/SOAK-REPORT.md`, are **not** a 24 h continuous soak. No document claims otherwise.
