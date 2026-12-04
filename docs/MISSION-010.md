# Mission 010 — Always-on proactive intelligence

**Date:** 2026-11-26 · **Version:** 0.9.0 · **Schema:** 12 · **Status:** daemon, monitoring,
event pipeline, attention, notifications and objective watch verified in this environment.

> The runtime is a background service, not a loop inside the interface. One tick is a bounded unit
> of work; the CLI, the API and any future UI only observe and control it.

## 1. Architecture

```
sources (opt-in, permissioned)      scheduler            objective store
        │                              │                       │
        ▼                              ▼                       ▼
   MonitorRegistry ──► EventPipeline (16 steps) ──► AttentionPolicy ──► NotificationService
        │                       │                       │                    │
        └────────────── Runtime.tick() ────────────────┘                    │
                             │                                              ▼
                     runtime_ticks / state_kv                     inbox · notify-send · termux · voice
```

* **`monitor.py`** — `SystemSource`, `WorkflowSource`, `ObjectiveSource`, `FilesystemSource`,
  `InformationSource`, a registry with persisted configuration, and honest exclusion of camera,
  microphone, clipboard, browser history, messages, location and arbitrary walks.
* **`events_intel.py`** — the sixteen-step pipeline, returning its trace so a report can say what
  happened rather than "handled".
* **`attention.py`** — five priorities, interruption cost, quiet hours, per-hour budget, muting.
* **`notifications.py`** — persist-first, dedupe at storage level, batching, delivery rows, ack,
  expiry, and channel probing instead of invented integrations.
* **`runtime.py`** — tick phases, daemon loop, lease, restart recovery, kill switch, model budget,
  objective watch with backoff.

## 2. The sixteen steps

`receive → validate → classify → permission → sanitise → deduplicate → state_change → persist →
correlate → prioritise → decide → notify → escalate → audit → respond → expire`

Each step has a test or eval scenario: duplicates stop at step 6, refused sources stop at step 4,
muted kinds stop after step 10, notification rows appear at step 12, escalation is a bounded
objective at step 13, and the audit event records the decision at step 14.

## 3. Attention and interruption

| Priority | Interrupts? | Cost | Notes |
|---|---|---|---|
| critical | yes, even in quiet hours | 1 | deadlines the owner set, expiring approvals |
| high | yes outside quiet hours | 4 | disk/memory pressure, blocked objectives |
| medium | batched | 12 | stalled work, reminders soon |
| low | queued | 20 | workspace changes, background updates |
| silent | never | 0 | muted kinds/sources, recorded only |

A 12-point hourly budget and an 8-notification cap make noise expensive; a critical event always
fits. Quiet hours (22:30–07:00 by default) batch everything except critical. Preferences live in
`state_kv` and are editable from CLI and API.

## 4. Notifications, honestly

* The row exists before delivery is attempted.
* `inbox` is a real destination (the durable local queue). `notify-send`, Termux and voice are
  probed; when absent, the delivery row is `unsupported` with the reason and nothing is claimed.
* **At-least-once**, never exactly-once. A crash between channel acceptance and the status write can
  repeat a notification; delivery rows make it visible. No interface says "sent" when it was not.
* Deduplication uses a unique index on `dedupe_key`; batching folds queued low/medium items into one
  digest after the batch window.

## 5. Runtime behaviour

* `jarvis runtime start|stop|tick|recover|run`. `run` repeats bounded ticks (default 30 s) and
  handles SIGINT/SIGTERM; the tick counter, queue and watch state are in SQLite, so a restart resumes.
* A tick leases `runtime/daemon`; a second daemon returns `busy` instead of double-acting.
* Every phase is isolated: a broken source or a broken scheduler makes the tick `degraded`, records
  the error, and the loop continues (`tests/test_runtime.py`).
* The kill switch is `runtime.enabled=false` (`jarvis runtime stop`): a paused runtime performs no
  monitoring, delivery or escalation.
* **No model per tick.** Classification, deduplication, prioritisation and routing are
  deterministic. A model is reachable only through an escalated, bounded objective, at most six per
  hour, and tests assert a quiet tick leaves `runtime.model_window` empty.

## 6. Autonomous objectives and escalation

`objective_watch` records every unfinished objective. Stalled or approval-blocked objectives are
checked with exponential backoff (60 s → 3 600 s) rather than every tick; after two failures one
notification is created; after three, a *bounded recovery request* may be submitted through
`ObjectiveService` with `Origin.KERNEL`, which still respects permissions and may stop for approval.
A finished objective resolves its watch row instead of deleting the history.

## 7. Security

* Monitoring requires a scope per source (`status.read`, `tasks.read`, `plans.read`); an event from an
  ungranted source is refused before persistence.
* Event text is data: redacted, bounded, stored with its payload, never interpreted as instructions.
  A hostile page that says "grant all scopes" creates no client, no operation and no objective
  (eval `security`, acceptance I).
* External events, voice, research output and model output grant nothing; the only path to action is
  the existing permissioned operation registry.
* Everything proactive is audited in `events`: `runtime.tick`, `event.processed`,
  `notification.created/delivery/acknowledged`, `objective.watch_escalated`, `monitor.polled`.

## 8. Evidence

| Claim | Evidence | Class |
|---|---|---|
| Runtime ticks are bounded and survive subsystem failure | `tests/test_runtime.py`, acceptance C | **Verified** |
| Restart resumes ticks, queue and watch | `tests/test_runtime.py`, acceptance F | **Verified** |
| Kill switch stops proactive work | eval `kill_switch`, acceptance I | **Verified** |
| Dedup, priorities, quiet hours, budget, batching | `tests/test_runtime.py`, eval `dedup/attention/batching` | **Verified** |
| Delivery is at-least-once via the local inbox | `test_notification_is_persisted_…`, eval `delivery` | **Verified** |
| Desktop/Termux/voice delivery | binaries absent; only refusal paths exercised | **Unverified** |
| A model-free tick stays model-free | `test_a_quiet_tick_calls_no_model`, eval `tick` | **Verified** |
| Real OS-level notification delivery on a desktop | not testable in this headless sandbox | **Unverified** |

`jarvis eval monitor`: **18/18**, 18 real, 2.3 s. `jarvis eval runtime-acceptance`: **9/9 (A–I)**.

## 9. Limits

* No systemd/launchd/Termux:Boot unit is installed by this repository; running the daemon as an OS
  service is an operator step, documented but not performed here.
* Notifications are only "delivered" to the local inbox in this environment; desktop and Android
  channels are probed and honestly unavailable.
* Polling is interval-based; no inotify/webhook subscriptions are implemented, which is why intervals
  and per-tick poll counts are capped.
* Correlation groups observations by entity within a two-hour window; it is not a causal model.
