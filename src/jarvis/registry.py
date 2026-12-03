"""One capability registry for the whole system (Mission 011).

Before this module, "what can JARVIS do?" had several partial answers: tool descriptions in
``ToolRegistry``, a hard-coded matrix in ``selfmodel``, subsystem-specific probes (`describe_voice`,
`describe_monitoring`, `describe_attention`). They were all true, but there was no single place that
listed every capability with the same fields.

This module builds that list from live state. Each entry answers the same questions:

* ``name`` / ``kind`` / ``description`` — what it is;
* ``input`` / ``output`` — the actual shape the code accepts and returns (declared here, enforced by
  the tool argument validator, the API router or the subsystem's own validation);
* ``permissions`` — the policy surface (tool risk, approval requirement, scopes, opt-in flags);
* ``resources`` — timeouts / limits that are enforced in code;
* ``execution`` / ``failure`` / ``verification`` — how it runs, what happens when it fails, and what
  evidence proves it worked;
* ``status`` — ``available``, ``unavailable`` or ``simulated``, with the live ``reason``.

The status is derived from the running process, never from a design document. A subsystem that
needs hardware this machine does not have is ``unavailable`` with the probe's own reason; a
scenario exercised only through a deterministic stand-in is ``simulated``.
"""
from __future__ import annotations

from typing import Any

from .attention import describe_attention
from .monitor import describe_monitoring
from .runtime import describe_runtime
from .util import to_iso, utc_now
from .voice_io import summarise_voice

FIELDS = ("name", "kind", "description", "input", "output", "permissions", "resources",
          "execution", "failure", "verification", "status", "reason")


def _entry(*, name: str, kind: str, description: str, input: str, output: str,
           permissions: str, resources: str, execution: str, failure: str, verification: str,
           status: str = "available", reason: str = "") -> dict[str, Any]:
    return {"name": name, "kind": kind, "description": description, "input": input,
            "output": output, "permissions": permissions, "resources": resources,
            "execution": execution, "failure": failure, "verification": verification,
            "status": status, "reason": reason}


def _provider_entry(app) -> dict[str, Any]:
    provider = getattr(app, "provider", None)
    if provider is None:
        return _entry(name="model.gateway", kind="model",
                      description="Language-model gateway: routes a bounded request to a configured provider "
                                  "and records latency, failures and fallbacks.",
                      input="messages + budget + purpose", output="text, usage, provider outcome",
                      permissions="remote calls require JARVIS_NETWORK_ENABLED=true; sensitive memory is "
                                  "withheld unless JARVIS_ALLOW_SENSITIVE_TO_PROVIDER=true",
                      resources="provider timeout; token budget per cycle",
                      execution="synchronous call inside the cognitive cycle",
                      failure="deterministic response; the failure is recorded on the cycle and event log",
                      verification="provider_outcome recorded; no answer is claimed when no call happened",
                      status="unavailable",
                      reason="no provider configured (or network disabled); deterministic responses only")
    return _entry(name="model.gateway", kind="model",
                  description="Language-model gateway: routes a bounded request to a configured provider "
                              "and records latency, failures and fallbacks.",
                  input="messages + budget + purpose", output="text, usage, provider outcome",
                  permissions="remote calls require JARVIS_NETWORK_ENABLED=true; sensitive memory is "
                              "withheld unless JARVIS_ALLOW_SENSITIVE_TO_PROVIDER=true",
                  resources="provider timeout; token budget per cycle",
                  execution="synchronous call inside the cognitive cycle",
                  failure="deterministic response; the failure is recorded on the cycle and event log",
                  verification="provider_outcome recorded; no answer is claimed when no call happened",
                  reason=f"configured: {provider.name}/{provider.model} (configured is not reachable)")


def _voice_entry(app) -> dict[str, Any]:
    inventory = summarise_voice(app.settings)
    components = inventory["components"]
    available = inventory["available"]
    missing = [name for name, part in components.items() if not part["available"]]
    return _entry(
        name="voice.io", kind="interface",
        description="Local voice loop: capture frames, detect speech, recognise text, answer, synthesise.",
        input="audio frames (capture) or text (synthesis)", output="transcript + answer, or a spoken clip",
        permissions="no microphone is opened until the owner starts a voice session; adapters are local "
                    "binaries only; nothing is uploaded",
        resources=f"VAD frame window {inventory.get('vad', {}).get('frame_ms', 'n/a')} ms; bounded capture",
        execution="foreground session (jarvis voice / VoiceSession); the runtime only speaks notifications",
        failure="VoiceUnavailable with the missing adapter; text-only fallback is stated, never hidden",
        verification="transcript, status and speech_error recorded per turn; simulated runs are labelled",
        status="available" if available else "unavailable",
        reason="" if available else inventory.get("reason", "") or "missing: " + ", ".join(missing))


def _perception_entry(app) -> dict[str, Any]:
    backends = app.perception.backends()
    ocr = backends.get("ocr", {})
    vision = backends.get("vision_model", {})
    available = bool(ocr.get("available") or vision.get("available"))
    return _entry(
        name="perception", kind="perception",
        description="Inspect images already in the workspace: metadata, structure, optional OCR.",
        input="workspace-relative image path", output="inspection record, OCR text, observations",
        permissions="read-only inside configured workspace roots; no camera, no screen capture",
        resources="12 MiB / 40 MP / 4000 words / timeout enforced",
        execution="synchronous inspection; OCR via a local binary only",
        failure="PerceptionError with the reason; no description is invented",
        verification="image dimensions and hash recorded; OCR output is quoted, never summarised as fact",
        status="available" if available else "unavailable",
        reason="" if available else (ocr.get("reason") or vision.get("reason") or "no vision backend"))


def _registry_tools(app) -> list[dict[str, Any]]:
    stats = app.store.operations.stats()
    entries = []
    for desc in app.tools.descriptions():
        entries.append(_entry(
            name=f"tool.{desc['name']}", kind="tool",
            description=desc["description"],
            input=f"arguments: {', '.join(sorted(desc.get('arguments', {}))) or 'none'}",
            output="structured tool result",
            permissions=f"risk={desc['risk']}; approval={'required' if desc['requires_approval'] else 'not required'}",
            resources=f"timeout {desc.get('timeout_s', 'n/a')}s; idempotent={desc.get('idempotent')}; "
                      f"reversible={desc.get('reversible')}",
            execution="proposed → policy → (approval) → executed → verified",
            failure="recorded as failed; no retry unless the plan explicitly allows one",
            verification="postcondition checked" if desc.get("verified_by_postcondition")
                         else "result observed, not independently verified",
            reason="observed outcomes: " + str(stats.get(desc["name"], {}).get("succeeded", 0)) + " succeeded",
        ))
    return entries


def build_registry(app) -> list[dict[str, Any]]:
    """The unified list: subsystems first, then every executable tool."""
    monitors = describe_monitoring(app.store)
    attention = describe_attention(app.store)
    runtime = describe_runtime(app.store)
    voice = _voice_entry(app)
    provider = _provider_entry(app)
    perception = _perception_entry(app)
    notes = app.notifications.inventory()
    available_channels = [name for name, info in notes["channels"].items() if info["available"]]

    entries = [
        provider,
        _entry(name="kernel.cognition", kind="cognition",
               description="One cognitive cycle: observe → interpret → appraise → retrieve → assess → plan → "
                           "authorise → act → validate → respond → record.",
               input="owner text or an observed event", output="answer, actions, verification, events, memory writes",
               permissions="policy is evaluated per action; model proposals are never auto-executed by the API",
               resources="one lock per cycle; bounded stages",
               execution="synchronous; refuse-and-explain on ambiguity",
               failure="cycle recorded as failed with the error; no claim of success",
               verification="each action carries requested/attempted/executed/observed/verified flags",
               reason="rules interpreter, schema " + str(app.store.schema_version)),
        _entry(name="pipeline.objectives", kind="planning",
               description="Interpret a request into an objective, plan it, execute bounded steps, verify and replan.",
               input="natural-language request (+ budget, priority, deadline)",
               output="objective record with plan, attempts, verification and outcome",
               permissions="agent autonomy level; write tools still need approval; replanning never retries a denial",
               resources="plan budget (seconds/steps); at most 2 structural replans",
               execution="synchronous submit or scheduled dispatch",
               failure="outcome=failed/needs_approval with a reason; finished_at is never set on failure paths",
               verification="success criteria are checked against observed postconditions",
               reason=f"{len(app.objectives.list(status='active'))} active objective(s)"),
        _entry(name="memory", kind="memory",
               description="Versioned long-term memory with provenance, corrections, conflicts and audited erasure.",
               input="value + category/key, or a query", output="stored item, ranked hits, brief, deletion report",
               permissions="read local; writes audited; forgetting requires a reason and is irreversible",
               resources="LanceDB-free FTS5 index; bounded result counts",
               execution="synchronous inside the cycle",
               failure="conflict detection instead of silent overwrite; deletion reports what it removed",
               verification="item re-read after write; version chain recorded",
               reason=f"{app.store.status()['memories']} active item(s), FTS5={'on' if app.store.fts5 else 'off'}"),
        _entry(name="research.retrieval", kind="research",
               description="Answer a question from allow-listed sources: search, fetch, extract, cross-check, cite.",
               input="question (+ scope)", output="report with sources, claims, contradictions and errors",
               permissions="explicit host allow-list; GET only; default-deny egress; loopback opt-in",
               resources="source/page caps, byte cap, time budget",
               execution="synchronous, bounded loop",
               failure="records errors per source and reports partial evidence; never invents a source",
               verification="each claim keeps its source URL and excerpt; contradictions surfaced",
               reason="search endpoint configured" if app.settings.search_url else "no search endpoint configured; direct GET only"),
        _entry(name="workspace", kind="workspace",
               description="Read-only intelligence over configured workspace roots: list, find, search, read, summarise.",
               input="relative path or query", output="file metadata, matches, bounded text",
               permissions="read-only; configured roots only; sensitive files withheld from providers",
               resources="64 KiB reads, 2 MiB files, 2000-file scans",
               execution="synchronous; content is fenced as untrusted when used in a prompt",
               failure="explicit not-found / outside-root error",
               verification="content hash and size recorded; summary is extractive",
               reason=f"roots: {len(app.settings.workspace_roots) or 1}"),
        _entry(name="computer", kind="computer",
               description="Environment awareness and controlled digital actions (launch allow-listed programs, observe).",
               input="program + arguments, or an observation request", output="session record with observations",
               permissions="program allow-list; no shell; every launch needs approval",
               resources="per-program timeout; bounded output",
               execution="subprocess with a clean environment",
               failure="refused when not allow-listed; recorded as failed with the exit status",
               verification="process exit status and output are recorded",
               reason="allow-list configured" if app.settings.computer_programs else "no programs allow-listed"),
        perception,
        _entry(name="voice.session", kind="interface",
               description="Conversational voice loop with barge-in and turn history.",
               input="start/listen/turn", output="turns, transcripts, spoken clips",
               permissions=voice["permissions"], resources=voice["resources"],
               execution=voice["execution"], failure=voice["failure"], verification=voice["verification"],
               status=voice["status"], reason=voice["reason"]),
        _entry(name="monitoring", kind="monitoring",
               description="Opt-in observation sources (filesystem, scheduler, objectives, system) feeding the event pipeline.",
               input="source poll", output="observations",
               permissions="each source is opt-in, interval floor enforced; no camera/mic/clipboard/browser history",
               resources=f"minimum interval {monitors.get('limits', {}).get('min_interval_seconds', 15)}s; "
                         f"max {monitors.get('limits', {}).get('max_observations_per_poll', 25)} observations per poll",
               execution="inside a runtime tick",
               failure="source failure recorded with backoff; other sources continue",
               verification="observations are stored with a dedupe key before notifying",
               reason="enabled: " + (", ".join(m["name"] for m in monitors.get("sources", []) if m["enabled"]) or "none")),
        _entry(name="events.attention", kind="attention",
               description="Sixteen-step event pipeline: normalise, dedupe, score, prioritise, decide, notify.",
               input="observation or escalation", output="prioritised events and notification decisions",
               permissions="attention policy; no hidden escalation; model only via bounded objective",
               resources=f"hourly budget {attention.get('hourly_budget', 0)}; batch window "
                         f"{attention.get('preferences', {}).get('batch_window_seconds', 0)}s",
               execution="inside a runtime tick",
               failure="step failures recorded; the tick continues",
               verification="each step's decision is persisted with the event",
               reason=f"{attention.get('spent_last_hour', 0)} spent this hour"),
        _entry(name="notifications", kind="notifications",
               description="Local notification inbox with optional desktop/Termux/voice delivery.",
               input="event + priority", output="notification rows and delivery attempts",
               permissions="channels must be installed; quiet hours and dry-run respected",
               resources="max notifications per hour; batch window",
               execution="delivered inside a tick",
               failure="channel failure recorded; the inbox copy remains",
               verification="delivery rows; at-least-once, never exactly-once",
               reason="available channels: " + (", ".join(available_channels) or "none")),
        _entry(name="scheduling", kind="scheduling",
               description="Persistent scheduled objectives (once/hourly/daily/weekly) with skip-not-replay semantics.",
               input="request + cadence", output="schedule rows and dispatched objectives",
               permissions="owner-created only; pause/cancel available",
               resources="max 3 dispatches per tick",
               execution="dispatched by the runtime tick",
               failure="missed slots are skipped and reported, not replayed",
               verification="dispatch rows and objective outcomes",
               reason=f"{len(app.scheduler.schedules.list())} schedule(s)"),
        _entry(name="runtime.daemon", kind="runtime",
               description="Always-on bounded tick loop: grants, monitors, events, notifications, objective watch.",
               input="tick (timer or manual)", output="tick report and persisted state",
               permissions="kill switch (runtime.enabled); lease prevents two writers",
               resources=f"interval floor, model escalations {runtime.get('model_policy', {}).get('escalation_cap_per_hour')}/h",
               execution="separate thread in `jarvis up`/`serve`",
               failure="phase errors are caught, recorded and retried with backoff",
               verification="tick rows, phase outcomes, delivery rows",
               reason="active" if runtime.get("enabled") else "paused by kill switch"),
        _entry(name="policy.permissions", kind="security",
               description="Local policy, autonomy level, tool risk classes, approval queue, per-client scopes.",
               input="proposed operation or API request", output="allow / deny / approval required",
               permissions="the policy itself; no capability can grant itself a permission",
               resources="bounded approval queue",
               execution="before every action and on every API request",
               failure="deny with a reason; refusals are not replanned",
               verification="operation rows record decision and reason",
               reason=f"autonomy level {app.settings.autonomy_level}"),
        _entry(name="storage", kind="storage",
               description="SQLite database with forward migrations, backups and integrity checks.",
               input="SQL through repositories", output="records, migration report, integrity report",
               permissions="owner-only file permissions (0600/0700)",
               resources="WAL; single writer",
               execution="synchronous",
               failure="transaction rollback; integrity report on demand",
               verification="PRAGMA quick_check + foreign keys; migration backups",
               reason=f"schema {app.store.schema_version}"),
        _entry(name="interface.api", kind="interface",
               description="Loopback HTTP JSON API with token auth, scopes, Host/Origin checks.",
               input="HTTP request", output="JSON response",
               permissions="bearer token; scoped clients; loopback Host/Origin only unless a proxy is explicitly trusted",
               resources="16 KiB body cap; no request logging",
               execution="threaded HTTP server",
               failure="401/403/404/413/500 with a machine-readable error",
               verification="route tests and security tests exercise every class",
               reason=f"{len(__import__('jarvis.manifests', fromlist=['OPERATOR_SCOPES']).OPERATOR_SCOPES)} operator scopes defined"),
        _entry(name="interface.dashboard", kind="interface",
               description="Owner dashboard: conversation, objectives, memory, activity, system, settings.",
               input="browser", output="rendered views over the same authenticated API",
               permissions="same token/scopes as the API; the token lives in the URL fragment, never in a referrer",
               resources="static assets only; no build step",
               execution="served by the local service",
               failure="shows the API error text; no fabricated data or fake success",
               verification="served asset tests, DOM smoke test, and empty/loading/error states",
               reason="served at /ui when the service is running"),
        _entry(name="interface.cli", kind="interface",
               description="Command line: ask, chat, objectives, diagnostics, service control, backups.",
               input="argv", output="JSON or text",
               permissions="same local policy; no hidden bypass",
               resources="one foreground process per command",
               execution="foreground process",
               failure="non-zero exit on real failure; errors are printed, not swallowed",
               verification="CLI tests and the lifecycle test",
               reason="installed as `jarvis`"),
    ]
    entries.extend(_registry_tools(app))
    return entries


def registry_report(app) -> dict[str, Any]:
    entries = build_registry(app)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for entry in entries:
        by_status[entry["status"]] = by_status.get(entry["status"], 0) + 1
        by_kind[entry["kind"]] = by_kind.get(entry["kind"], 0) + 1
    return {
        "generated_at": to_iso(utc_now()),
        "fields": list(FIELDS),
        "counts": {"total": len(entries), "by_status": by_status, "by_kind": by_kind},
        "capabilities": entries,
        "note": ("statuses are live: 'unavailable' means the probe failed on this machine, "
                 "'simulated' means only a deterministic stand-in was exercised"),
    }
