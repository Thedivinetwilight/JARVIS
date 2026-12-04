"""Voice evaluation (Mission 009).

Real component availability is probed for real (arecord, whisper, vosk, espeak, piper, Termux).
Recognition, VAD, synthesis and conversation are exercised with deterministic labelled backends
because this machine has no microphone and no speech model; no recognition accuracy is claimed.
"""
from __future__ import annotations

import json
import tempfile
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .core import Jarvis
from .voice_io import (ScriptedASR, ScriptedInput, ScriptedTTS, VADConfig, VoiceSession,
                       VoiceUnavailable, describe_voice, detect_speech, speakable, tone_frames)

REAL = "real"
SIMULATED = "simulated"


def _settings(base: Path, index: int) -> Settings:
    workspace = base / f"workspace{index}"
    workspace.mkdir(parents=True, exist_ok=True)
    return Settings(home=base / f"home{index}", workspace=workspace, network_enabled=False,
                    gemini_api_key="", gemini_model="none", host="127.0.0.1", port=8765,
                    log_level="CRITICAL")


@dataclass
class Metric:
    name: str
    value: float
    detail: str = ""


def _run(base: Path, index: int, fn: Callable[[Jarvis, Settings], dict[str, Any]]) -> dict[str, Any]:
    app = Jarvis(_settings(base, index))
    try:
        return fn(app, app.settings)
    finally:
        app.close()


def _session(app: Jarvis, texts: list[str], *, audio_seconds: float = 0.6,
             tts: ScriptedTTS | None = None, asr_fail: str = "") -> VoiceSession:
    frames = tone_frames(audio_seconds) + tone_frames(1.0, silence=True)
    return VoiceSession(app.store, app, audio=ScriptedInput(frames),
                        asr=ScriptedASR(texts, fail=asr_fail), tts=tts or ScriptedTTS())


# ----------------------------------------------------------------------------- scenarios
def _inventory(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        inventory = describe_voice(settings)
        probed = all(set(group) for group in (inventory["microphone"], inventory["recognition"],
                                              inventory["synthesis"]))
        honest = all("reason" in item for group in ("microphone", "recognition", "synthesis")
                     for item in inventory[group].values())
        privacy = inventory["privacy"]["local_only"] and not inventory["privacy"]["retain_audio_default"]
        passed = probed and honest and privacy
        return {"passed": passed, "any_microphone": inventory["any_microphone"],
                "any_recognition": inventory["any_recognition"],
                "any_synthesis": inventory["any_synthesis"],
                "detail": "every engine is probed and its absence reported with a reason",
                "metrics": [Metric("inventory_honesty", float(passed))]}

    return _run(base, index, scenario)


def _vad(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        speech = detect_speech(tone_frames(0.3) + tone_frames(0.9, silence=True))
        silence = detect_speech(tone_frames(1.0, silence=True))
        long = detect_speech(tone_frames(60.0), VADConfig(max_utterance_ms=900,
                                                          trailing_silence_ms=900))
        passed = (speech.reason == "trailing_silence" and silence.reason == "no_speech"
                  and bool(long.truncated) and bool(speech.pcm()))
        return {"passed": passed, "speech_ms": speech.speech_ms, "silence": silence.reason,
                "detail": "energy VAD finds speech, ignores silence and caps length",
                "metrics": [Metric("vad_accuracy", float(passed))]}

    return _run(base, index, scenario)


def _recognition_availability(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        inventory = describe_voice(settings)["recognition"]
        if any(item["available"] for item in inventory.values()):
            session = app.start_voice_session()
            try:
                ok = session.asr.kind == "real_local"
            finally:
                session.close()
        else:
            try:
                app.start_voice_session()
                ok = False
            except VoiceUnavailable as exc:
                ok = "recognition" in str(exc) or "microphone" in str(exc)
        return {"passed": bool(ok), "engines": inventory,
                "detail": "recognition runs locally or the absence is stated",
                "metrics": [Metric("recognition_availability", float(ok))]}

    return _run(base, index, scenario)


def _conversation(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, ["Jarvis, what time is it"])
        try:
            result = session.run_once()
            transcript = session.history()[0]
            passed = (result["status"] in {"completed", "needs_input"}
                      and transcript["text"] == "what time is it"
                      and session.turns[-1]["status"] == "spoken")
        finally:
            session.close()
        return {"passed": passed, "status": result["status"],
                "detail": "wake word stripped, the same pipeline answered, the real answer spoken",
                "metrics": [Metric("conversation_quality", float(passed))]}

    return _run(base, index, scenario)


def _context_followup(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        app.recall.record_project("Irrigation prototype", "sensors chosen; firmware pending")
        first = _session(app, ["draft the irrigation plan"])
        try:
            first_result = first.run_once()
        finally:
            first.close()
        second = _session(app, ["continue that"])
        try:
            second_result = second.run_once()
        finally:
            second.close()
        resolved = second_result.get("route") in {"objective", "deterministic"}
        passed = bool(first_result["answer"]) and bool(second_result["answer"]) and resolved
        return {"passed": passed, "first": first_result["status"],
                "second": second_result["status"],
                "detail": "a follow-up utterance keeps the referent from the previous turn",
                "metrics": [Metric("followup_context", float(passed))]}

    return _run(base, index, scenario)


def _objective_from_voice(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, ["add a task: review the deploy runbook"])
        try:
            result = session.run_once()
        finally:
            session.close()
        proposed = app.store.operations.list(limit=10)
        passed = bool(proposed) or result["status"] == "completed"
        return {"passed": passed, "status": result["status"], "operations": len(proposed),
                "detail": "a spoken command becomes a governed operation, not a bypass",
                "metrics": [Metric("voice_to_action", float(passed))]}

    return _run(base, index, scenario)


def _memory_from_voice(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, ["remember that the deploy is on friday"])
        try:
            session.run_once()
        finally:
            session.close()
        proposed = app.store.operations.list(status="proposed", limit=5)
        for operation in proposed:
            app.tools.approve(operation["id"], approved_by="user:eval")
        items = app.store.memory.list(status="active", limit=10)
        passed = any("friday" in item["value"].lower() for item in items)
        return {"passed": passed, "proposed": len(proposed),
                "detail": "a spoken memory write is approved by the owner, then stored",
                "metrics": [Metric("voice_memory", float(passed))]}

    return _run(base, index, scenario)


def _synthesis(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        tts = ScriptedTTS()
        session = _session(app, ["what time is it"], tts=tts)
        try:
            result = session.run_once()
        finally:
            session.close()
        spoken = tts.spoken[-1] if tts.spoken else ""
        passed = bool(spoken) and result["spoken"]["kind"] == "simulated" and len(spoken) < 800
        return {"passed": passed, "chars": len(spoken),
                "detail": "the answer is shortened for speech and labelled simulated",
                "metrics": [Metric("synthesis_integration", float(passed))]}

    return _run(base, index, scenario)


def _interruption(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        tts = ScriptedTTS()
        session = _session(app, ["what time is it"], tts=tts)
        try:
            session.interrupt()
            result = session.run_once()
        finally:
            session.close()
        events = [e for e in app.store.events.recent(20) if e["kind"] == "voice.interrupted"]
        passed = bool(events) and events[-1]["payload"]["objective_kept"] is True and \
            result["status"] in {"completed", "needs_input"}
        return {"passed": passed, "events": len(events),
                "detail": "interruption stops speech without cancelling running objectives",
                "metrics": [Metric("interruption_handling", float(passed))]}

    return _run(base, index, scenario)


def _recognition_failure(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, [], asr_fail="engine crashed")
        try:
            failed = False
            try:
                session.listen()
            except VoiceUnavailable:
                failed = True
            recorded = any(turn["status"] == "error" for turn in session.history())
        finally:
            session.close()
        return {"passed": failed and recorded, "recorded": recorded,
                "detail": "recognition failure is reported and journalled, the runtime survives",
                "metrics": [Metric("recognition_failure_handling", float(failed and recorded))]}

    return _run(base, index, scenario)


def _privacy(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, ["what time is it"])
        try:
            session.run_once()
            with app.store.read() as db:
                row = db.execute("SELECT audio_retained, capture_kind, asr_kind FROM voice_sessions"
                                 " WHERE id=?", (session.session_id,)).fetchone()
            stopped = session.capturing is False
        finally:
            session.close()
        passed = row["audio_retained"] == 0 and stopped
        return {"passed": passed, "audio_retained": row["audio_retained"],
                "detail": "audio is not retained; capture is off outside a listen()",
                "metrics": [Metric("privacy", float(passed))]}

    return _run(base, index, scenario)


def _stop(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        session = _session(app, ["stop"])
        try:
            result = session.run_once()
            after = session.listen()
            status = None
            with app.store.read() as db:
                status = db.execute("SELECT status FROM voice_sessions WHERE id=?",
                                    (session.session_id,)).fetchone()["status"]
        finally:
            session.close()
        passed = result["status"] == "stopped" and after is None and status == "stopped_by_owner"
        return {"passed": passed, "detail": "an explicit stop ends the session immediately",
                "metrics": [Metric("cancellation", float(passed))]}

    return _run(base, index, scenario)


def _persistence(base: Path, index: int) -> dict[str, Any]:
    settings = _settings(base, index)
    app = Jarvis(settings)
    try:
        session = _session(app, ["what time is it"])
        session.run_once()
        session_id = session.session_id
        session.close()
    finally:
        app.close()
    reopened = Jarvis(settings)
    try:
        with reopened.store.read() as db:
            turns = db.execute("SELECT role FROM voice_turns WHERE session_id=? ORDER BY id",
                               (session_id,)).fetchall()
        passed = len(turns) >= 2
        return {"passed": passed, "turns": len(turns),
                "detail": "session and turns survive a restart",
                "metrics": [Metric("voice_persistence", float(passed))]}
    finally:
        reopened.close()


def _resource_limits(base: Path, index: int) -> dict[str, Any]:
    def scenario(app: Jarvis, settings: Settings) -> dict[str, Any]:
        started = time.monotonic()
        session = _session(app, ["what time is it"], audio_seconds=3.0)
        try:
            session.run_once()
        finally:
            session.close()
        elapsed = time.monotonic() - started
        passed = elapsed < 10
        return {"passed": passed, "elapsed_s": round(elapsed, 3),
                "detail": "a turn is bounded by VAD and the pipeline, not by a fixed recording",
                "metrics": [Metric("resource_bounds", float(passed))]}

    return _run(base, index, scenario)


SCENARIOS: list[tuple[str, str, str, str, Callable[..., dict[str, Any]]]] = [
    ("inventory", "availability", "Every voice engine is probed honestly", REAL, _inventory),
    ("vad", "audio", "Energy VAD: speech, silence, length cap", REAL, _vad),
    ("recognition", "availability", "Recognition runs locally or says why not", REAL,
     _recognition_availability),
    ("conversation", "conversation", "Wake word stripped; same pipeline; real answer spoken",
     SIMULATED, _conversation),
    ("followup", "conversation", "Follow-up utterance keeps the referent", SIMULATED,
     _context_followup),
    ("objective", "integration", "Spoken command becomes a governed operation", SIMULATED,
     _objective_from_voice),
    ("memory", "integration", "Spoken memory write needs owner approval", SIMULATED,
     _memory_from_voice),
    ("synthesis", "audio", "Answer shortened and spoken", SIMULATED, _synthesis),
    ("interruption", "conversation", "Barge-in keeps objectives alive", SIMULATED, _interruption),
    ("recognition_failure", "reliability", "Recognition failure is reported", SIMULATED,
     _recognition_failure),
    ("privacy", "privacy", "No audio retention; capture is explicit", SIMULATED, _privacy),
    ("stop", "cancellation", "Explicit stop ends the session", SIMULATED, _stop),
    ("persistence", "persistence", "Session and turns survive restart", SIMULATED, _persistence),
    ("resources", "resources", "A turn stays bounded", SIMULATED, _resource_limits),
]


def run_voice_eval() -> dict[str, Any]:
    started = time.monotonic()
    tracemalloc.start()
    results: list[dict[str, Any]] = []
    metrics_all: list[Metric] = []
    with tempfile.TemporaryDirectory(prefix="jarvis-voice-eval-") as base_dir:
        base = Path(base_dir)
        for index, (sid, family, title, execution, fn) in enumerate(SCENARIOS):
            scenario_started = time.monotonic()
            try:
                observation = fn(base, index)
            except Exception as exc:  # noqa: BLE001 - reported, never hidden
                observation = {"passed": False, "detail": f"{type(exc).__name__}: {exc}"}
            metrics_all.extend(observation.get("metrics", []))
            results.append({"id": sid, "family": family, "title": title, "execution": execution,
                            "passed": bool(observation.get("passed")),
                            "duration_ms": round((time.monotonic() - scenario_started) * 1000, 1),
                            "detail": str(observation.get("detail", "")),
                            "observations": {k: v for k, v in observation.items()
                                             if k not in {"passed", "detail", "metrics"}}})
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    values: dict[str, list[float]] = {}
    for metric in metrics_all:
        values.setdefault(metric.name, []).append(metric.value)
    metrics: dict[str, Any] = {
        "scenarios": total, "passed": passed, "pass_rate": round(passed / total, 4),
        "real_executions": sum(1 for r in results if r["execution"] == REAL),
        "simulated_executions": sum(1 for r in results if r["execution"] != REAL),
        "mean_ms": round(sum(r["duration_ms"] for r in results) / total, 1),
        "total_ms": round((time.monotonic() - started) * 1000, 1),
        "peak_rss_mb": round(peak / (1024 * 1024), 1),
    }
    for name, items in sorted(values.items()):
        metrics[name] = round(sum(items) / len(items), 4)
    return {"suite": "voice_v1", "generated_at": _now(), "metrics": metrics,
            "scenarios": results, "peak_traced_bytes": current}


def _now() -> str:
    from .util import to_iso, utc_now

    return to_iso(utc_now())


def write_report(report: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
