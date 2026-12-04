# Local HTTP API

Loopback-only JSON API served by `jarvis up` (or `jarvis serve`). Default:
`http://127.0.0.1:8765`. There is **no TLS** and the CLI refuses non-loopback binds.

## Authentication

```
Authorization: Bearer <token>
```

Two kinds of token are accepted:

1. the **owner token** in `$JARVIS_HOME/api_token` (0600, created on first start, delete to rotate);
2. **scoped device tokens** (`jvs_<id>.<secret>`) issued through pairing.

`GET /health` and the dashboard shell (`/`, `/ui`, `/ui/*.js|css|svg`) need no token; they carry no
owner data. Every other route needs one. A scoped token is checked against the route's scope
(`status.read`, `converse`, `plans.write`, `memory.write`, `audio.capture`, …); a missing scope is
`403 {"error":"scope_denied","scope":"…"}`.

Security headers and limits: `Host` must be loopback (or an explicitly trusted proxy suffix), `Origin`
must be same-site when present, bodies must be `application/json` and ≤ 16 KiB, responses are
`no-store`, request logging is disabled, no CORS is granted.

## Errors

| Status | Meaning |
|---|---|
| 400 | Invalid request body or value (`{"error":"bad_request","detail":"…"}`) |
| 401 | Missing/invalid token (`WWW-Authenticate: Bearer`) |
| 403 | Host/Origin refused, or scope denied |
| 404 | Unknown route/object |
| 413 | Body too large / message too long |
| 415 | Body is not `application/json` |
| 422 | Valid JSON but rejected by policy (e.g. invalid attention preference) |
| 500 | Unexpected error (`{"error":"internal_error","type":"…"}`); details are not leaked |

## Routes

### Conversation and cognition
| Method | Path | Body / query | Scope |
|---|---|---|---|
| POST | `/v1/ask` | `{"message": "...", "session_id": "?"}` | `converse` |
| POST | `/v1/pipeline` | `{"message": "...", "use_model": true}` | `converse` |
| GET | `/v1/pipeline/runs?limit=20&session=` | — | `status.read` |
| GET | `/v1/pipeline/runs/{run_id}` | — | `status.read` |
| GET | `/v1/cycles/{cycle_id}` | — | `status.read` |

`/v1/pipeline` returns the richer record: route, intent, resolution, context, objective id,
verification, answer, stages, gateway calls, memory writes, notes, error.

### Status, capabilities and diagnostics
| Method | Path | Notes |
|---|---|---|
| GET | `/health` | public: `{"ok":true,"version":"1.0.0rc1","mode":"local"}` |
| GET | `/v1/status` | counts, schema, retrieval, last cycle |
| GET | `/v1/state` | operational state (approvals, interrupted work, focus) |
| GET | `/v1/capabilities` | tools, interfaces, provider, **registry** (54 entries) |
| GET | `/v1/diagnostics` | aggregated health, resources, failures, recovery |
| GET | `/v1/manifests` | scopes and capability manifests |
| GET | `/v1/models` | registered models, health, gateway metrics |

### Objectives, plans, schedules
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/objectives?status=&outcome=` | list |
| GET | `/v1/objectives/{id}` | one objective with plan/verification/events |
| POST | `/v1/objectives` | `{"request":"…","execute":true,"budget_seconds":?,"priority":?,"deadline":?}` |
| POST | `/v1/objectives/{id}/cancel` \| `/resume` | `{}` required |
| GET | `/v1/plans?status=` · `/v1/plans/{id}` | plans |
| POST | `/v1/plans` · `/v1/plans/{id}/execute` | create/execute |
| GET | `/v1/schedules?status=` · `/v1/schedules/{id}` | schedules |
| POST | `/v1/schedules` · `/v1/schedules/tick` · `/v1/schedules/{id}/{pause\|resume\|cancel\|run-now}` | |

### Memory
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/memory/items?status=&kind=&limit=` | list |
| GET | `/v1/memory/items/{id}` · `/{id}/related` | inspect |
| GET | `/v1/memory/search?q=` | lexical ranked search |
| GET | `/v1/memory/brief?project=` · `/v1/memory/stats` | brief, counts |
| POST | `/v1/memory/forget` | `{"memory_id": 1, "reason": "required"}` — irreversible |
| POST | `/v1/memory/consolidate` | merge duplicates |

### Activity, events, notifications, attention
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/events?limit=` · `/v1/events/stats` · `/v1/events/observations` | audit |
| GET | `/v1/notifications?status=&priority=&limit=` · `/v1/notifications/{id}` | inbox |
| GET | `/v1/notifications/inventory` | channel availability + guarantee |
| POST | `/v1/notifications/{id}/ack` · `/v1/notifications/deliver` | |
| GET | `/v1/attention` | policy, quiet hours, budget |
| POST | `/v1/attention` | subset of `quiet_hours`, `interrupt_from`, `hourly_budget`, `voice_channel`, `dry_run`, `muted_kinds`, `muted_sources`, `batch_window_seconds` |

### Runtime and monitoring
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/runtime/status` | kill switch, ticks, monitoring, budget, delivery guarantee |
| POST | `/v1/runtime/tick` · `/v1/runtime/start` · `/v1/runtime/stop` | `{}`. Stop is the persisted kill switch |
| GET | `/v1/monitors` | sources with availability and failures |
| POST | `/v1/monitors` | `{"name":"workspace","enabled":true}` or `{"name":"…","interval_seconds":60}` |

### Operations and approvals
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/operations?status=` | journal |
| POST | `/v1/operations/{id}/approve` · `/deny` | `operations.write` scope |

### Tools: workspace, research, computer, vision, voice, reminders, devices
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/research` · `/v1/research/{id}` | sessions and sources |
| POST | `/v1/research` | `{"question":"…"}` |
| GET | `/v1/computer/env` · `/v1/computer/sessions` · `/{id}` | environment/sessions |
| POST | `/v1/computer/run` | allow-listed program only |
| GET | `/v1/vision/backends` · `/v1/vision/observations` · `/{id}` | |
| POST | `/v1/vision/ocr` | workspace image |
| GET | `/v1/voice/status` · `/v1/audio/capabilities` | live inventory |
| POST | `/v1/voice/speak` | `{"text":"…"}`; 422 when no synthesiser |
| POST | `/v1/audio/sessions` · `/{id}/audio` · `/{id}/end` | audio capture sessions |
| GET | `/v1/reminders` · `/due` · `/inbox?client_id=` | |
| POST | `/v1/reminders` · `/inbox/{id}/ack` | |
| POST | `/v1/pairing` | public redemption of a single-use code |
| GET | `/v1/clients` · POST `/v1/clients/pairing` · POST `/v1/clients/{id}/revoke` | |

### Dashboard
| Method | Path | Notes |
|---|---|---|
| GET | `/` | 302 → `/ui` |
| GET | `/ui` | HTML shell, CSP, no data |
| GET | `/ui/app.js` · `/ui/styles.css` · `/ui/favicon.svg` | static assets |

## Examples

```bash
TOKEN=$(cat ~/.jarvis/api_token)

curl -s localhost:8765/health

curl -s -H "Authorization: Bearer $TOKEN" localhost:8765/v1/diagnostics | jq .health

curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"message":"add a task: review the runbook"}' localhost:8765/v1/pipeline | jq .verification

curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{}' localhost:8765/v1/runtime/tick | jq '{outcome, errors}'
```

## What the API does not offer

* No non-loopback binding, no TLS, no CORS, no cookie auth, no OAuth.
* No route that bypasses policy; model-proposed operations are never auto-executed.
* No bulk export of memory over HTTP (use `jarvis memory export` / `jarvis backup` on the host).
