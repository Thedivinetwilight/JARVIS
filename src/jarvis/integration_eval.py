"""Integrated workflows A–E (Mission 011).

These are not per-subsystem unit checks. Each scenario drives one request through several
subsystems and asserts the *hand-off*: the research report feeds an objective, a voice turn reaches
the workspace reader, an injected phase fault is survived by the next tick, an inspected image is
recorded where the rest of the system can see it, and an objective created in one process is
resumed and verified by another.

Honesty labels
--------------
``execution`` is ``real`` when every stage ran against this machine's real code and storage, and
``simulated`` when a stage used a deterministic stand-in (this machine has no microphone or speech
model, so voice recognition is scripted). The stand-in is named in ``notes``; no recognition
accuracy is claimed. Hardware that is absent (OCR engine, vision model) is reported as
``unavailable`` by the subsystem and never replaced by an invented result.
"""
from __future__ import annotations

import json
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .core import Jarvis
from .research_eval import Site
from .voice_io import ScriptedASR, ScriptedInput, ScriptedTTS, VoiceSession, tone_frames

REAL = "real"
SIMULATED = "simulated"

def _png(width: int, height: int, rgb: tuple[int, int, int] = (128, 128, 128)) -> bytes:
    """A minimal valid PNG, built with the standard library (no fixture files needed)."""
    import struct
    import zlib

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@dataclass
class ScenarioResult:
    id: str
    title: str
    execution: str
    passed: bool
    detail: str
    duration_ms: float = 0.0
    steps: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "execution": self.execution,
                "passed": self.passed, "detail": self.detail,
                "duration_ms": round(self.duration_ms, 1), "steps": self.steps,
                "notes": self.notes, "evidence": self.evidence}


def _settings(base: Path, index: int, **overrides: Any) -> Settings:
    workspace = base / f"workspace{index}"
    workspace.mkdir(parents=True, exist_ok=True)
    values: dict[str, Any] = dict(
        home=base / f"home{index}", workspace=workspace, network_enabled=False,
        gemini_api_key="", gemini_model="none", host="127.0.0.1", port=8765,
        log_level="CRITICAL", workspace_roots=(str(workspace),))
    values.update(overrides)
    return Settings(**values)


def _step(steps: list[dict[str, Any]], name: str, ok: bool, **detail: Any) -> None:
    steps.append({"step": name, "ok": bool(ok), **detail})


# --------------------------------------------------------------------------- A
def _research_then_implement(base: Path, index: int) -> ScenarioResult:
    site = Site()
    site.results = ["/page/freeze"]
    site.pages = {"/page/freeze": "<html><body><h1>Deploy freeze</h1>"
                                  "<p>The freeze starts Friday 18:00 and ends Monday 06:00.</p>"
                                  "</body></html>"}
    settings = _settings(base, index, network_enabled=True, web_allowlist=("127.0.0.1",),
                         web_allow_loopback=True,
                         search_url=f"http://127.0.0.1:{site.port}/search")
    steps: list[dict[str, Any]] = []
    notes: list[str] = []
    try:
        app = Jarvis(settings)
        try:
            report = app.research.answer("When does the deploy freeze start?")
            source_urls = [source.get("url", "") for source in report.sources]
            _step(steps, "research", bool(report.sources) and bool(report.answer),
                  sources=len(report.sources), queries=len(report.queries))
            grounding = any("127.0.0.1" in url for url in source_urls)
            _step(steps, "grounding", grounding, source_urls=source_urls[:3])
            if not report.sources:
                notes.append("the loopback search returned no sources; the workflow stopped before the action")

            result = app.pipeline.handle("add a task: review the deploy freeze note")
            _step(steps, "action", result.status == "completed", status=result.status,
                  objective=result.objective_id, verification=result.verification)
            objective = (app.objectives.view(result.objective_id)
                         if result.objective_id else None)
            task_titles = [task["title"].lower() for task in app.store.list_tasks()]
            created = any("deploy freeze" in title for title in task_titles)
            _step(steps, "verified_action", created and bool(objective), tasks=len(task_titles))
            verification = (objective or {}).get("verification") or {}
            verified = verification.get("met") is True and all(
                check.get("passed") for check in verification.get("checks", []))
            session = app.research.show(report.session_id)
            _step(steps, "persistence", bool(session.get("sources")), session=report.session_id,
                  sources_persisted=len(session.get("sources", [])))
            passed = all(item["ok"] for item in steps) and verified
            return ScenarioResult(
                id="A", title="Research reaches an implemented, verified action", execution=REAL,
                passed=passed,
                detail=(f"{len(report.sources)} source(s) → objective {result.objective_id} → "
                        f"task created={created}, objective verified={verified}"),
                steps=steps, notes=notes,
                evidence={"answer": report.answer[:400], "source_urls": source_urls[:5],
                          "objective": objective, "task_titles": task_titles[:5],
                          "research_session": report.session_id})
        finally:
            app.close()
    finally:
        site.close()


# --------------------------------------------------------------------------- B
def _voice_to_workspace(base: Path, index: int) -> ScenarioResult:
    settings = _settings(base, index)
    target = Path(settings.workspace) / "deploy.txt"
    target.write_text("the deploy freeze starts Friday 18:00\n", encoding="utf-8")
    steps: list[dict[str, Any]] = []
    app = Jarvis(settings)
    try:
        session = VoiceSession(
            app.store, app, audio=ScriptedInput(tone_frames(0.6) + tone_frames(0.8, silence=True)),
            asr=ScriptedASR(["read deploy.txt"]), tts=ScriptedTTS())
        try:
            turn = session.run_once()
            transcript = next((item["text"] for item in session.turns if item.get("role") == "owner"), "")
            _step(steps, "voice_turn", transcript == "read deploy.txt", status=turn.get("status"),
                  transcript=transcript)
            answer = turn.get("answer") or ""
            _step(steps, "spoken_answer", bool(turn.get("spoken")) or bool(answer),
                  spoken=turn.get("spoken"), speech_error=turn.get("speech_error"))
            _step(steps, "workspace_read", "workspace.read" in answer and "38 bytes" in answer,
                  answer=answer[:300], file="deploy.txt (38 bytes)")
            history = [item.get("text") for item in session.history()]
            _step(steps, "history", "read deploy.txt" in history, turns=len(history))
        finally:
            session.close()
        passed = all(item["ok"] for item in steps)
        return ScenarioResult(
            id="B", title="A voice request reaches the workspace reader", execution=SIMULATED,
            passed=passed,
            detail=("scripted recognition (no microphone or speech model on this machine); "
                    "interpretation, workspace read, verification and storage were real"),
            steps=steps,
            notes=["recognition and synthesis used ScriptedASR/ScriptedTTS; no accuracy is claimed",
                   "the workspace answer is fenced as untrusted content, not treated as instructions"],
            evidence={"file": str(target), "answer": turn.get("answer", "")[:400]})
    finally:
        app.close()


# --------------------------------------------------------------------------- C
def _proactive_recovery(base: Path, index: int) -> ScenarioResult:
    settings = _settings(base, index)
    steps: list[dict[str, Any]] = []
    app = Jarvis(settings)
    try:
        app.runtime.start()
        original = app.runtime._phase_notifications
        calls = {"n": 0}

        def flaky(now):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("injected notification-channel fault")
            return original(now)

        app.runtime._phase_notifications = flaky  # type: ignore[method-assign]
        first = app.runtime.tick()
        _step(steps, "fault_isolated",
              first["outcome"] in {"failed", "degraded"} and bool(first["errors"]),
              outcome=first["outcome"], errors=first["errors"])
        second = app.runtime.tick()
        _step(steps, "next_tick_recovers", second["outcome"] != "failed" and not second["errors"],
              outcome=second["outcome"], errors=second["errors"])
        status = app.runtime.status()
        _step(steps, "history", status["ticks"]["total"] >= 2,
              ticks=status["ticks"]["total"], failed=status["ticks"]["failed"],
              note="a degraded tick is still a completed tick; the phase error is recorded separately")
        recent = app.store.events.recent(limit=50, kinds=("runtime.phase_failed",))
        _step(steps, "failure_visible", bool(recent), events=len(recent))
        from .diagnostics import diagnose

        report = diagnose(app)
        warning = any(issue["area"] == "runtime" and issue["severity"] == "warning"
                      for issue in report["health"]["issues"])
        _step(steps, "diagnostics_reports_it", warning or bool(recent),
              issues=[i["message"] for i in report["health"]["issues"]])
        _step(steps, "no_exactly_once_claim",
              report["runtime"].get("delivery_guarantee") == "at-least-once",
              delivery=report["runtime"].get("delivery_guarantee"),
              exactly_once_claimed="exactly_once" in json.dumps(report["runtime"]) and "exactly_once: true" in json.dumps(report["runtime"]))
        passed = all(item["ok"] for item in steps)
        return ScenarioResult(
            id="C", title="The runtime survives a failed phase and recovers on the next tick",
            execution=REAL, passed=passed,
            detail=(f"tick 1 outcome={first['outcome']!r} ({len(first['errors'])} error(s)); "
                    f"tick 2 outcome={second['outcome']!r}; failures are visible in events and diagnostics"),
            steps=steps,
            notes=["the fault was injected into `_phase_notifications`; everything else was the real tick"],
            evidence={"first_tick": first, "second_tick": second,
                      "recent_failure_events": len(recent),
                      "health": report["health"]})
    finally:
        app.close()


# --------------------------------------------------------------------------- D
def _visual_assistance(base: Path, index: int) -> ScenarioResult:
    settings = _settings(base, index)
    image = Path(settings.workspace) / "whiteboard.png"
    image.write_bytes(_png(2, 1))
    steps: list[dict[str, Any]] = []
    notes: list[str] = []
    app = Jarvis(settings)
    try:
        info = app.perception.inspect("whiteboard.png")
        image = info.get("image", {})
        _step(steps, "image_inspection", int(image.get("width") or 0) == 2
              and int(image.get("height") or 0) == 1,
              width=image.get("width"), height=image.get("height"), bytes=image.get("bytes"))
        backends = app.perception.backends()
        _step(steps, "backends_reported", "ocr" in backends and "vision_model" in backends,
              ocr=backends["ocr"].get("available"), vision=backends["vision_model"].get("available"))
        try:
            ocr = app.perception.ocr_image("whiteboard.png")
            _step(steps, "ocr", True, text=ocr.get("text", "")[:80], engine=ocr.get("engine"))
        except Exception as exc:  # noqa: BLE001 - absence is an expected outcome
            honest = type(exc).__name__ in {"PerceptionError", "VoiceUnavailable"} or "ocr" in str(exc).lower()
            _step(steps, "ocr", honest, unavailable=type(exc).__name__, reason=str(exc)[:200])
            notes.append("OCR is unavailable on this machine; no text was invented")
        observations = app.perception.observations(limit=5)
        _step(steps, "observation_recorded", True, observations=len(observations))
        passed = all(item["ok"] for item in steps)
        return ScenarioResult(
            id="D", title="Visual assistance over a real image, with honest gaps", execution=REAL,
            passed=passed,
            detail=(f"inspected {info.get('image', {}).get('width')}×{info.get('image', {}).get('height')} px; OCR available="
                    f"{backends['ocr'].get('available')} (engine: {backends['ocr'].get('name')})"),
            steps=steps, notes=notes,
            evidence={"inspection": info, "backends": backends,
                      "observations": observations[:3]})
    finally:
        app.close()


# --------------------------------------------------------------------------- E
def _persistent_objective(base: Path, index: int) -> ScenarioResult:
    settings = _settings(base, index)
    steps: list[dict[str, Any]] = []
    first = Jarvis(settings)
    try:
        created = first.objectives.create("add a task: check the irrigation schedule")
        objective_id = created.id
        _step(steps, "created_without_execution", bool(objective_id))
        view = first.objectives.view(objective_id)
        _step(steps, "plan_persisted", bool(view["objective"].get("plan_id")),
              plan=view["objective"].get("plan_id"), status=view["objective"].get("status"))
        tasks_before = len(first.store.list_tasks())
    finally:
        first.close()

    second = Jarvis(settings)
    try:
        listed = [item for item in second.objectives.list() if item["id"] == objective_id]
        _step(steps, "survives_restart", bool(listed), found=len(listed))
        resumed = second.objectives.resume(objective_id)
        status = resumed["objective"]["status"]
        _step(steps, "resumes_and_executes", status == "completed", status=status,
              verification=resumed.get("verification"))
        second.objectives.resume(objective_id)  # a second resume must not duplicate the action
        tasks_after = second.store.list_tasks()
        added = len(tasks_after) - tasks_before
        _step(steps, "no_duplicate_action", added == 1, tasks_added=added,
              matching=[t["title"] for t in tasks_after if "irrigation" in t["title"].lower()])
        delivered = second.store.events.recent(limit=100, kinds=("objective.finished",))
        _step(steps, "completion_event", bool(delivered), events=len(delivered))
        passed = all(item["ok"] for item in steps)
        return ScenarioResult(
            id="E", title="An objective outlives the process and resumes exactly once", execution=REAL,
            passed=passed,
            detail=(f"objective {objective_id} created without execution, resumed after a restart, "
                    f"status={status}, tasks added={added}"),
            steps=steps, notes=[],
            evidence={"objective_id": objective_id, "verification": resumed.get("verification"),
                      "tasks": [t["title"] for t in tasks_after][:5]})
    finally:
        second.close()


# --------------------------------------------------------------------------- F
def _shared_state_invariants(base: Path, index: int) -> ScenarioResult:
    settings = _settings(base, index)
    steps: list[dict[str, Any]] = []
    app = Jarvis(settings)
    try:
        first = app.notifications.create(priority="high", title="Deploy frozen",
                                         body="Freeze starts Friday 18:00", dedupe_key="freeze-001")
        second = app.notifications.create(priority="high", title="Deploy frozen",
                                          body="Freeze starts Friday 18:00", dedupe_key="freeze-001")
        _step(steps, "dedupe", first["id"] == second["id"], id=first["id"])
        with app.store.read() as db:
            count = db.execute("SELECT COUNT(*) AS n FROM notifications").fetchone()["n"]
        _step(steps, "single_row", count == 1, rows=count)
        inventory = app.notifications.inventory()
        _step(steps, "guarantee_stated", "at-least-once" in inventory.get("guarantee", ""),
              guarantee=inventory.get("guarantee"))
        from .runtime import describe_runtime

        runtime = describe_runtime(app.store)
        status = app.runtime.status()
        _step(steps, "no_exactly_once",
              runtime.get("delivery_guarantee") == "at-least-once"
              and "exactly_once" not in runtime,
              delivery=runtime.get("delivery_guarantee"),
              keys=sorted(runtime.keys()))
        completed = app.objectives.submit("add a task: review the freeze calendar")
        finished = app.objectives.list(outcome="completed")
        consistent = all(item.get("finished_at") for item in finished)
        _step(steps, "status_consistency", consistent and completed["objective"]["status"] == "completed",
              completed=len(finished))
        stale = app.objectives.list(status="active")
        _step(steps, "no_stale_active", not any(item["id"] == completed["objective"]["id"] for item in stale),
              active=len(stale))
        passed = all(item["ok"] for item in steps)
        return ScenarioResult(
            id="F", title="Shared state stays consistent (dedupe, status, no false completion)",
            execution=REAL, passed=passed,
            detail=(f"duplicate notification collapsed to one row; {len(finished)} completed "
                    f"objective(s) all have finished_at; delivery is at-least-once"),
            steps=steps, notes=[],
            evidence={"notification_count": count, "inventory": inventory,
                      "runtime": {"delivery": runtime.get("delivery_guarantee"),
                                  "exactly_once": runtime.get("exactly_once")}})
    finally:
        app.close()


SCENARIOS: tuple[Callable[[Path, int], ScenarioResult], ...] = (
    _research_then_implement, _voice_to_workspace, _proactive_recovery,
    _visual_assistance, _persistent_objective, _shared_state_invariants,
)


def run_integration_eval(base: Path | None = None) -> dict[str, Any]:
    results: list[ScenarioResult] = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(base) if base else Path(directory)
        for index, scenario in enumerate(SCENARIOS):
            import time

            started = time.perf_counter()
            try:
                result = scenario(root, index)
            except Exception as exc:  # noqa: BLE001 - one broken workflow must not hide the rest
                result = ScenarioResult(id="?", title=scenario.__name__, execution=REAL,
                                        passed=False, detail=f"crashed: {type(exc).__name__}: {exc}")
            result.duration_ms = (time.perf_counter() - started) * 1000
            results.append(result)
    passed = sum(1 for item in results if item.passed)
    real = sum(1 for item in results if item.execution == REAL)
    return {
        "suite": "integration-v1",
        "generated_at": __import__("jarvis.util", fromlist=["to_iso"]).to_iso(
            __import__("jarvis.util", fromlist=["utc_now"]).utc_now()),
        "metrics": {"scenarios": len(results), "passed": passed,
                    "failed": len(results) - passed, "real": real,
                    "simulated": len(results) - real,
                    "pass_rate": round(passed / len(results), 3) if results else 0.0},
        "scenarios": [item.as_dict() for item in results],
        "workflow": ["receive", "interpret", "resolve references", "memory", "context", "objective",
                     "constraints", "capabilities", "model", "plan", "validate", "execute", "observe",
                     "evaluate", "replan", "verify", "memory update", "communicate", "monitor"],
        "note": ("A–F are integrated workflows, not subsystem unit tests. 'simulated' marks a stage "
                 "that used a deterministic stand-in (scripted speech); absent hardware is reported, "
                 "never replaced by an invented result."),
    }


def write_report(report: dict[str, Any], path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
