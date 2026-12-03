"""The unified cognitive pipeline (Mission 004).

    USER INPUT
      -> interpret (rules + state-grounded signals, optional schema-checked model)
      -> resolve references (conversation / objectives / failures / workspace / memory)
      -> assemble context (budgeted, prioritised, provenance-carrying)
      -> construct objective (outcome, criteria, constraints, risk, capabilities)
      -> plan, execute, observe, evaluate, replan (ObjectiveService owns the loop)
      -> update memory (episodic record + procedure when a plan worked)
      -> respond -> record

The stages are deliberately visible as data (``PipelineResult.stages``) and the
run is persisted in ``pipeline_runs``. Iteration happens where it belongs: the
objective service replans from evidence, and this pipeline may take exactly one
additional pass with a refined request when an objective ends blocked on
something it can fix.

Simple intents do not travel through the objective machinery: a deterministic
control request ("time", "approve 3", "remember ...") is handed to the kernel,
which already owns approvals, tool policy and response composition.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .context import AssembledContext, ContextAssembler
from .intent import IntentAnalysis, IntentAnalyzer
from .references import ReferenceResolver, Resolution
from .util import bounded, new_id

MAX_REQUEST_CHARS = 8000
MAX_PIPELINE_SECONDS = 90.0
TERMINAL_OUTCOMES = {"completed", "failed", "cancelled", "blocked", "expired"}


@dataclass
class StageRecord:
    name: str
    ms: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"stage": self.name, "ms": round(self.ms, 1), "detail": self.detail}


@dataclass
class PipelineResult:
    run_id: str
    session_id: str
    status: str = "running"
    route: str = ""
    intent: dict[str, Any] | None = None
    resolution: dict[str, Any] | None = None
    context: dict[str, Any] | None = None
    objective_id: str | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    answer: str = ""
    stages: list[StageRecord] = field(default_factory=list)
    gateway_calls: int = 0
    memory_writes: int = 0
    notes: list[str] = field(default_factory=list)
    error: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"run_id": self.run_id, "session_id": self.session_id, "status": self.status,
                "route": self.route, "intent": self.intent, "resolution": self.resolution,
                "context": self.context, "objective_id": self.objective_id,
                "verification": self.verification, "answer": self.answer,
                "stages": [s.as_dict() for s in self.stages],
                "gateway_calls": self.gateway_calls, "memory_writes": self.memory_writes,
                "notes": self.notes, "error": self.error}


class CognitivePipeline:
    """One entry point that decides what kind of cognition a request needs."""

    def __init__(self, store: Any, *, kernel: Any, objectives: Any, plans: Any = None,
                 registry: Any = None, gateway: Any = None, workspace: Any = None,
                 settings: Any = None, clock: Any = None, recall: Any = None,
                 research: Any = None):
        self.store = store
        self.kernel = kernel
        self.objectives = objectives
        self.plans = plans
        self.registry = registry
        self.gateway = gateway
        self.workspace = workspace
        self.settings = settings
        self.clock = clock or store.now
        self.recall = recall
        self.research = research
        self.resolver = ReferenceResolver(store, objectives=objectives, memory=store.memory,
                                          workspace=workspace, recall=recall)
        self.analyzer = IntentAnalyzer(store, registry=registry, objectives=objectives,
                                       memory=store.memory, workspace=workspace,
                                       gateway=gateway, resolver=self.resolver, recall=recall)
        self.assembler = ContextAssembler(store, objectives=objectives, memory=store.memory,
                                          workspace=workspace, registry=registry, clock=self.clock,
                                          recall=recall)
        self.last: PipelineResult | None = None

    # ============================================================== entry point
    def handle(self, text: str, *, channel: str = "cli", session_id: str | None = None,
               use_model: bool = True, budget: int = 6000,
               execute_model_reads: bool = False) -> PipelineResult:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Request cannot be empty")
        if len(text) > MAX_REQUEST_CHARS:
            raise ValueError(f"Request is too long (max {MAX_REQUEST_CHARS} characters)")
        started = time.monotonic()
        idle = int(getattr(self.settings, "session_idle_minutes", 30) or 30)
        opened = self.store.state.open_session(channel, idle_minutes=idle)
        session = opened["session"]
        run_id = new_id("run")
        result = PipelineResult(run_id=run_id, session_id=session["id"])
        self._begin_run(run_id, session["id"], text)
        self.last = result
        try:
            analysis, context = self._understand(text, session["id"], result, use_model=use_model,
                                                 budget=budget)
            self._construct(analysis, result, session["id"])
            if analysis.resolution is not None and analysis.resolution.kind in {"ambiguous", "unresolved"}:
                result.status = "needs_input"
                result.answer = analysis.resolution.question or (
                    "I need a little more detail about what you are referring to.")
                self._stage(result, "clarify", started, candidates=len(analysis.resolution.candidates))
            elif analysis.missing:
                # A named but absent capability is stated honestly on every route -- not only
                # when the request happened to be classified as an objective.
                self._block_missing(analysis, result, started)
            elif "research.answer" in analysis.requires and not analysis.missing \
                    and self.research is not None:
                self._research(analysis, result, session["id"], started)
            elif analysis.route == "objective" or analysis.kind == "reference_action":
                self._run_objective(text, analysis, result, session["id"], started)
            else:
                self._delegate(text, analysis, result, session["id"], started, execute_model_reads,
                               channel=channel)
            self._consolidate(analysis, context, result, session["id"])
            self._stage(result, "respond", started, chars=len(result.answer))
            result.status = "completed" if result.status == "running" else result.status
        except Exception as exc:  # noqa: BLE001 - reported, never hidden
            result.status = "failed"
            result.error = {"type": type(exc).__name__, "message": bounded(str(exc), 300)}
            result.answer = ("I hit an internal error while handling this request "
                             f"({type(exc).__name__}). Nothing was silently marked done.")
            self._stage(result, "failed", started, error=result.error["type"])
            try:
                self.store.events.append("pipeline.failed", actor="system", target=result.route or "unknown",
                                         session_id=session["id"], decision="error",
                                         payload={"run_id": run_id, **result.error})
            except Exception:  # noqa: BLE001
                pass
        total_ms = (time.monotonic() - started) * 1000
        self._finish_run(result, total_ms)
        return result

    # --------------------------------------------------------------- stage 1-2
    def _understand(self, text: str, session_id: str, result: PipelineResult, *,
                    use_model: bool, budget: int) -> tuple[IntentAnalysis, AssembledContext]:
        with self._timed(result, "interpret") as detail:
            analysis = self.analyzer.analyze(text, session_id=session_id, use_model=use_model)
            result.intent = analysis.as_dict()
            result.route = analysis.route
            result.notes.extend(analysis.notes)
            detail.update(kind=analysis.kind, route=analysis.route,
                          confidence=round(analysis.confidence, 2),
                          signals=len(analysis.signals))
        with self._timed(result, "resolve") as detail:
            resolution = analysis.resolution
            result.resolution = resolution.as_dict() if resolution else None
            detail.update(kind=resolution.kind if resolution else "none",
                          target=resolution.target.kind if resolution and resolution.target else None)
        with self._timed(result, "context") as detail:
            context = self.assembler.assemble(
                text, session_id=session_id, purpose=analysis.kind, budget=budget,
                objective_id=resolution.target.id if resolution and resolution.target
                and resolution.target.kind == "objective" else None)
            result.context = {**context.as_dict(), "names": context.names()}
            detail.update(budget=context.budget, used=context.used,
                          sections=context.names(), omitted=len(context.omitted))
        return analysis, context

    # --------------------------------------------------------------- stage 3-4
    def _construct(self, analysis: IntentAnalysis, result: PipelineResult, session_id: str) -> None:
        """Record the objective *as understood*: outcome, criteria, constraints, risk, budget."""
        with self._timed(result, "construct") as detail:
            objective = {
                "request": analysis.text,
                "goal": analysis.goal,
                "outcome": _desired_outcome(analysis),
                "success_criteria": _criteria(analysis),
                "constraints": _constraints(analysis, self.settings),
                "risk": analysis.risk,
                "reversibility": analysis.reversibility,
                "required_capabilities": analysis.requires,
                "missing_capabilities": analysis.missing,
                "approval_required": analysis.needs_approval,
                "priority": 2 if analysis.risk == "dangerous" else 3,
                "budget": {"max_seconds": MAX_PIPELINE_SECONDS, "attempts": 2},
                "verification": _verification_plan(analysis),
            }
            result.verification = {"plan": objective["verification"], "state": "planned"}
            detail.update(risk=analysis.risk, approvals=analysis.needs_approval,
                          requires=analysis.requires, missing=analysis.missing)
            self.store.events.append(
                "pipeline.objective_constructed", actor="jarvis", target=analysis.kind,
                session_id=session_id, payload={k: v for k, v in objective.items()
                                                if k in {"risk", "reversibility", "priority",
                                                         "approval_required", "required_capabilities",
                                                         "missing_capabilities"}})

    # ---------------------------------------------------------------- research
    def _research(self, analysis: IntentAnalysis, result: PipelineResult, session_id: str,
                  started: float) -> None:
        with self._timed(result, "research") as detail:
            result.route = "research"
            report = self.research.answer(analysis.text, objective_id=None)
            result.answer = report.answer
            fetched = int(report.metrics.get("sources_fetched") or 0)
            state = "verified" if fetched and report.claims else "unverified"
            result.verification = {
                "plan": result.verification.get("plan"),
                "state": state,
                "evidence": {"session_id": report.session_id, "sources_fetched": fetched,
                             "claims": len(report.claims),
                             "contradictions": len(report.contradictions),
                             "gaps": report.gaps, "confidence": report.confidence,
                             "provider_errors": report.errors[:3]},
                "criteria": [{"kind": "evidence", "description": "at least one source fetched",
                              "met": fetched > 0},
                             {"kind": "attribution", "description": "claims carry source URLs",
                              "met": all(c.get("source_url") for c in report.claims)}]}
            result.status = "completed" if state == "verified" else "needs_input"
            result.notes.append(f"research session {report.session_id} ({report.status}); "
                                f"untrusted content was never treated as instruction")
            detail.update(session_id=report.session_id, sources=fetched,
                          claims=len(report.claims), confidence=report.confidence,
                          contradictions=len(report.contradictions), gaps=len(report.gaps))
            self.store.events.append("pipeline.research_finished", actor="jarvis",
                                     target=report.session_id, session_id=session_id,
                                     payload={"status": report.status, "sources": fetched,
                                              "claims": len(report.claims)})

    # ---------------------------------------------------------------- stage 5-8
    def _block_missing(self, analysis: IntentAnalysis, result: PipelineResult,
                       started: float) -> None:
        with self._timed(result, "plan") as detail:
            detail.update(blocked=True, missing=analysis.missing)
        result.status = "needs_input"
        result.answer = ("I understand the request, but I do not have the capabilities it needs: "
                         + ", ".join(analysis.missing)
                         + ". I am not going to pretend to do it. Available capabilities are listed "
                           "by `jarvis capabilities`.")

    def _run_objective(self, text: str, analysis: IntentAnalysis, result: PipelineResult,
                       session_id: str, started: float) -> None:
        if analysis.missing:
            self._block_missing(analysis, result, started)
            return
        request = analysis.goal
        if analysis.resolution is not None and analysis.resolution.target is not None:
            target = analysis.resolution.target
            if target.kind == "objective":
                existing = self.objectives.view(target.id)
                state = existing["objective"]["status"]
                if state not in TERMINAL_OUTCOMES:
                    with self._timed(result, "plan") as detail:
                        detail.update(resumed=target.id, previous_status=state)
                    resumed = self.objectives.run(target.id)
                    self._absorb_objective(resumed, result, session_id)
                    return
                if existing["objective"].get("outcome") in {"blocked", "awaiting_information", "failed"}:
                    # The owner pointed at an objective that cannot be advanced as it stands.
                    # Say so instead of quietly starting a new one under the same words.
                    result.objective_id = target.id
                    result.status = "needs_input"
                    reason = existing["objective"].get("outcome_reason") or state
                    result.answer = (f"{target.id} is {state}: {bounded(reason, 300)} "
                                     "Tell me how you would like to proceed, or start a new request.")
                    result.verification = {"plan": result.verification.get("plan"),
                                           "state": existing["objective"].get("outcome") or state,
                                           "evidence": existing.get("verification", {}),
                                           "criteria": existing["objective"].get("success_criteria", [])}
                    self._stage(result, "resume", started, refused=target.id, state=state)
                    return
            request = f"{text} (context: {target.kind} {target.label})"
        with self._timed(result, "plan+execute+verify") as detail:
            view = self.objectives.submit(request, priority=2 if analysis.risk == "dangerous" else 3,
                                          memory_limit=5)
            self._absorb_objective(view, result, session_id)
            detail.update(objective_id=view["objective"]["id"], status=view["objective"]["status"],
                          outcome=view["objective"].get("outcome"))
        state = self.objectives.view(result.objective_id) if result.objective_id else None
        if state and state["objective"].get("outcome") == "blocked" and not analysis.missing:
            self._stage(result, "replan", started, reason="objective_blocked")
            result.notes.append("The objective ended blocked; the plan and its evidence were kept for review.")

    def _absorb_objective(self, view: dict[str, Any], result: PipelineResult,
                          session_id: str) -> None:
        objective = view["objective"]
        result.objective_id = objective["id"]
        outcome = objective.get("outcome")
        status = objective["status"]
        result.verification = {"plan": result.verification.get("plan"),
                               "state": "verified" if outcome == "completed" else (outcome or status),
                               "evidence": view.get("verification", {}),
                               "criteria": objective.get("success_criteria", [])}
        answer = view.get("answer") or ""
        if not answer and view.get("plan"):
            steps = view["plan"].get("steps") or []
            answer = f"Objective {objective['id']} is {status}." + (
                f" Executed {sum(1 for s in steps if s.get('status') == 'succeeded')}/{len(steps)} steps." )
        result.answer = answer
        if status == "awaiting_approval":
            result.status = "needs_input"
            result.notes.append("An approval is required before this objective can continue.")
        elif outcome == "completed":
            result.status = "completed"
        elif outcome in {"blocked", "awaiting_information"} or status == "interrupted":
            result.status = "needs_input"
        elif outcome in {"failed", "cancelled", "expired"}:
            result.status = "failed"
        elif status in TERMINAL_OUTCOMES:
            result.status = "completed"
        result.gateway_calls += 1 if (view.get("objective", {}).get("planner") == "model") else 0
        self.store.events.append("pipeline.objective_finished", actor="jarvis",
                                 target=objective["id"], session_id=session_id,
                                 objective_id=objective["id"],
                                 payload={"status": status, "outcome": outcome})

    # ----------------------------------------------------------------- stage 9
    def _delegate(self, text: str, analysis: IntentAnalysis, result: PipelineResult,
                  session_id: str, started: float, execute_model_reads: bool,
                  channel: str = "cli") -> None:
        with self._timed(result, "execute") as detail:
            cycle = self.kernel.process(text, channel=channel, session_id=session_id,
                                        execute_model_reads=execute_model_reads)
            detail.update(intent=cycle.intent, mode=cycle.mode, operations=len(cycle.actions))
        result.answer = cycle.answer
        result.verification = {"plan": result.verification.get("plan"),
                               "state": "verified" if cycle.status == "completed" else cycle.status,
                               "evidence": {"mode": cycle.mode, "actions": cycle.actions}}
        result.gateway_calls += 1 if cycle.provider and cycle.provider.get("called") else 0
        if cycle.status == "failed":
            result.status = "failed"
            result.error = cycle.error
        result.notes.extend(cycle.notes)

    # ---------------------------------------------------------------- stage 10
    def _consolidate(self, analysis: IntentAnalysis, context: AssembledContext,
                     result: PipelineResult, session_id: str) -> None:
        """Episodic record of what happened, plus a procedure when a plan actually worked."""
        with self._timed(result, "memory") as detail:
            writes = 0
            # The pipeline marks a successful run "completed" only after this stage, so recording
            # result.status verbatim wrote episodes that said "-> running" forever (Mission 013).
            episode_status = "completed" if result.status == "running" else result.status
            summary = (bounded(f"Request: {analysis.text} -> {episode_status}"
                               + (f" (objective {result.objective_id})" if result.objective_id else ""),
                               400))
            try:
                if self.recall is not None:
                    episode = self.recall.record_episode(
                        summary, session_id=session_id, project_id=getattr(analysis, "project_id", None),
                        outcome=episode_status, importance=0.45 + 0.1 * bool(result.objective_id))
                else:
                    episode = self.store.memory.remember(summary, category="episodic", kind="note",
                                                         source="jarvis", confidence="medium",
                                                         session_id=session_id)
                writes += 1
            except Exception as exc:  # noqa: BLE001 - memory is best effort, but visible
                episode = None
                result.notes.append(f"episodic memory not written: {type(exc).__name__}")
            if result.objective_id and result.verification.get("state") == "verified":
                try:
                    view = self.objectives.view(result.objective_id)
                    plan = view.get("plan") or {}
                    steps = [s.get("capability") or s.get("tool") for s in plan.get("steps", [])]
                    steps = [str(s) for s in steps if s]
                    if steps and self.recall is not None:
                        procedure = self.recall.record_procedure(
                            _procedure_key(analysis.text), steps, trigger=analysis.text,
                            success=True, session_id=session_id)
                        writes += 1
                        if episode is not None:
                            self.recall.link(int(episode.item["id"]), int(procedure.item["id"]),
                                             "used_procedure", confidence=0.8)
                    elif steps:
                        self.store.memory.remember(
                            "For a request like this, the successful plan used: " + " -> ".join(steps),
                            key=f"procedure:{_procedure_key(analysis.text)}", category="procedures",
                            kind="procedure", source="jarvis", confidence="medium",
                            session_id=session_id)
                        writes += 1
                except Exception as exc:  # noqa: BLE001
                    result.notes.append(f"procedure not written: {type(exc).__name__}")
            result.memory_writes = writes
            detail.update(writes=writes, context_digest=context.digest)

    # ------------------------------------------------------------- persistence
    def _begin_run(self, run_id: str, session_id: str, text: str) -> None:
        with self.store.write() as db:
            db.execute("INSERT INTO pipeline_runs(id, session_id, started_at, status, request) "
                       "VALUES (?,?,?,'running',?)",
                       (run_id, session_id, self.clock().isoformat(), bounded(text, MAX_REQUEST_CHARS)))

    def _finish_run(self, result: PipelineResult, total_ms: float) -> None:
        try:
            with self.store.write() as db:
                db.execute(
                    "UPDATE pipeline_runs SET finished_at=?, status=?, intent=?, route=?, objective_id=?, "
                    "resolution_json=?, stages_json=?, gateway_calls=?, memory_writes=?, answer=?, "
                    "error_type=? WHERE id=?",
                    (self.clock().isoformat(), result.status, (result.intent or {}).get("kind"),
                     result.route, result.objective_id,
                     json.dumps(result.resolution or {}),
                     json.dumps([s.as_dict() for s in result.stages] + [
                         {"stage": "total", "ms": round(total_ms, 1), "detail": {}}]),
                     result.gateway_calls, result.memory_writes, bounded(result.answer, 4000),
                     (result.error or {}).get("type"), result.run_id))
        except Exception as exc:  # noqa: BLE001
            result.notes.append(f"run record not written: {type(exc).__name__}")

    # ------------------------------------------------------------------ stage
    class _Timed:
        def __init__(self, pipeline: "CognitivePipeline", result: PipelineResult, name: str):
            self.pipeline, self.result, self.name = pipeline, result, name

        def __enter__(self) -> dict[str, Any]:
            self.started = time.monotonic()
            self.detail: dict[str, Any] = {}
            return self.detail

        def __exit__(self, exc_type, exc, tb) -> bool:
            self.result.stages.append(StageRecord(self.name, (time.monotonic() - self.started) * 1000,
                                                  self.detail))
            return False

    def _timed(self, result: PipelineResult, name: str) -> "CognitivePipeline._Timed":
        return CognitivePipeline._Timed(self, result, name)

    def _stage(self, result: PipelineResult, name: str, started: float, **detail: Any) -> None:
        result.stages.append(StageRecord(name, (time.monotonic() - started) * 1000, detail))

    # ------------------------------------------------------------ diagnostics
    def runs(self, *, session_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        sql = "SELECT * FROM pipeline_runs"
        args: list[Any] = []
        if session_id:
            sql += " WHERE session_id=?"
            args.append(session_id)
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self.store.read() as db:
            rows = db.execute(sql, args).fetchall()
        return [{"run_id": r["id"], "session_id": r["session_id"], "status": r["status"],
                 "intent": r["intent"], "route": r["route"], "objective_id": r["objective_id"],
                 "started_at": r["started_at"], "finished_at": r["finished_at"],
                 "gateway_calls": r["gateway_calls"], "memory_writes": r["memory_writes"],
                 "stages": json.loads(r["stages_json"]),
                 "resolution": json.loads(r["resolution_json"]),
                 "answer": bounded(r["answer"] or "", 400), "error_type": r["error_type"]}
                for r in rows]


# --------------------------------------------------------------------- helpers
def _desired_outcome(analysis: IntentAnalysis) -> str:
    if analysis.kind in {"control", "question"}:
        return "The owner's question is answered from real state, or the control action is applied."
    return f"The request is completed and verified: {bounded(analysis.goal, 240)}"


def _criteria(analysis: IntentAnalysis) -> list[dict[str, Any]]:
    criteria: list[dict[str, Any]] = [{"kind": "outcome", "description": "goal reached, not merely attempted"}]
    if analysis.requires:
        criteria.append({"kind": "capability", "description": "required capabilities executed successfully",
                         "capabilities": analysis.requires})
    if analysis.kind == "question":
        criteria.append({"kind": "grounding", "description": "answer cites stored state or says it cannot"})
    if analysis.needs_approval:
        criteria.append({"kind": "approval", "description": "owner approval recorded before side effects"})
    return criteria


def _constraints(analysis: IntentAnalysis, settings: Any) -> list[str]:
    out = ["policy: no action outside the capability registry", "honesty: no fabricated results"]
    if getattr(settings, "network_enabled", False) is False:
        out.append("network disabled by configuration")
    if analysis.risk == "dangerous":
        out.append("destructive action: approval required, dry-run first where supported")
    if analysis.reversibility == "external":
        out.append("external side effect: cannot be undone once sent")
    return out


def _verification_plan(analysis: IntentAnalysis) -> dict[str, Any]:
    return {"method": "postconditions" if analysis.kind in {"task", "objective"} else "evidence_review",
            "requires_evidence": True,
            "fail_closed": True}


def _procedure_key(text: str) -> str:
    words = re.findall(r"[a-z]{3,}", text.lower())
    stop = {"the", "and", "for", "with", "this", "that", "from", "into", "please", "could", "would", "you"}
    picked = [w for w in words if w not in stop][:5]
    return "-".join(picked) or uuid.uuid4().hex[:8]
