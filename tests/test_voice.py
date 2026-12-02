"""Mission 009: local voice interaction.

Real components are probed (arecord, whisper, vosk, espeak, piper, Termux) and their absence is
tested as an honest refusal. Recognition, VAD, synthesis, interruption and conversation are
exercised with deterministic backends that are explicitly labelled ``simulated`` — no audio device
or speech model exists in this environment, and no recognition accuracy is claimed.
"""
from __future__ import annotations

import json
import threading

import pytest

from jarvis.voice_io import (ArecordInput, EspeakTTS, ScriptedASR, ScriptedInput, ScriptedTTS,
                             Transcript, VADConfig, VoiceSession, VoiceUnavailable,
                             detect_speech, describe_voice, rms, speakable, tone_frames)


@pytest.fixture
def app(app_factory):
    return app_factory()


@pytest.fixture
def backends():
    audio = ScriptedInput(tone_frames(0.6) + tone_frames(1.0, silence=True))
    asr = ScriptedASR(["what time is it", "remember that the deploy is friday", "stop"])
    tts = ScriptedTTS()
    return audio, asr, tts


@pytest.fixture
def session(app, backends):
    audio, asr, tts = backends
    created = VoiceSession(app.store, app, audio=audio, asr=asr, tts=tts)
    yield created
    created.close()


# ------------------------------------------------------------------------------ VAD
def test_vad_detects_speech_and_trims_trailing_silence():
    frames = tone_frames(0.3) + tone_frames(0.9, silence=True)
    result = detect_speech(frames)
    assert result.reason == "trailing_silence"
    assert 250 <= result.speech_ms <= 400
    assert result.silence_tail_ms >= 600
    assert result.pcm()


def test_vad_reports_no_speech_and_caps_length():
    quiet = detect_speech(tone_frames(1.0, silence=True))
    assert quiet.reason == "no_speech" and quiet.speech_ms == 0
    long = detect_speech(tone_frames(60.0), VADConfig(max_utterance_ms=900,
                                                      trailing_silence_ms=900))
    assert long.truncated is True and long.reason == "max_length" and long.speech_ms >= 900


def test_vad_ignores_noise_below_threshold_and_handles_pauses():
    quiet_noise = [frame for frame in tone_frames(0.5, amplitude=200)]
    assert detect_speech(quiet_noise, VADConfig(threshold=0.012)).reason == "no_speech"
    paused = tone_frames(0.3) + tone_frames(0.3, silence=True) + tone_frames(0.3) + \
        tone_frames(0.9, silence=True)
    result = detect_speech(paused)
    assert result.reason == "trailing_silence" and result.speech_ms >= 500


def test_rms_is_deterministic():
    assert rms(b"\x00" * 640) == 0.0
    assert rms(tone_frames(0.03)[0]) > 0.2


# ------------------------------------------------------------------------------ availability
def test_absent_audio_components_are_reported_honestly(app):
    inventory = describe_voice(app.settings)
    assert inventory["privacy"]["local_only"] is True
    assert inventory["privacy"]["retain_audio_default"] is False
    assert set(inventory) >= {"microphone", "recognition", "synthesis", "vad"}
    if not inventory["any_microphone"]:
        with pytest.raises(VoiceUnavailable) as error:
            app.start_voice_session()
        assert "microphone" in str(error.value) or "recognition" in str(error.value)
    assert ArecordInput().available()[0] is False or ArecordInput().kind == "real_local"
    assert EspeakTTS().kind == "real_local"


def test_simulated_engines_are_labelled(backends):
    audio, asr, tts = backends
    assert audio.kind == asr.kind == tts.kind == "simulated"
    transcript = asr.transcribe(b"\x00" * 320)
    assert transcript.kind == "simulated"


# ------------------------------------------------------------------------------ session
def test_listen_transcribes_and_strips_the_wake_word(app):
    audio = ScriptedInput(tone_frames(0.6) + tone_frames(1.0, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR(["Jarvis, what time is it"]),
                           tts=ScriptedTTS())
    try:
        transcript = session.listen()
        assert transcript is not None and transcript.text == "what time is it"
        assert session.history()[0]["role"] == "owner"
    finally:
        session.close()


def test_no_speech_does_not_call_the_pipeline(app):
    audio = ScriptedInput(tone_frames(1.0, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR(["unused"]),
                           tts=ScriptedTTS())
    try:
        assert session.listen() is None
        assert session.run_once()["status"] == "no_speech"
    finally:
        session.close()


def test_voice_uses_the_same_pipeline_and_speaks_the_real_answer(session):
    result = session.run_once()
    assert result["status"] in {"completed", "needs_input"}
    assert result["spoken"]["engine"] == "scripted-tts"
    spoken = session.turns[-1]["text"]
    assert spoken and "scripted" not in spoken      # the real answer, shortened for speech
    assert session.history()[-1]["role"] == "jarvis"


def test_voice_can_create_a_real_memory(app):
    audio = ScriptedInput(tone_frames(0.6) + tone_frames(1.0, silence=True))
    session = VoiceSession(app.store, app, audio=audio,
                           asr=ScriptedASR(["remember that the deploy is on friday"]),
                           tts=ScriptedTTS())
    try:
        result = session.run_once()
        # A voice write is still a write: it is proposed and needs the owner's approval.
        assert result["status"] in {"completed", "needs_input"}
        proposed = app.store.operations.list(status="proposed", limit=5)
        if proposed:
            app.tools.approve(proposed[0]["id"], approved_by="user:test")
        items = app.store.memory.list(status="active", limit=10)
        assert any("friday" in item["value"].lower() for item in items)
    finally:
        session.close()


def test_voice_routes_an_objective_request(app):
    audio = ScriptedInput(tone_frames(0.6) + tone_frames(1.0, silence=True))
    session = VoiceSession(app.store, app, audio=audio,
                           asr=ScriptedASR(["add a task: review the deploy runbook"]),
                           tts=ScriptedTTS())
    try:
        result = session.run_once()
        assert result["route"] in {"objective", "deterministic"}
        assert result["answer"]
        assert session.turns[-1]["status"] == "spoken"
    finally:
        session.close()


def test_stop_phrase_ends_the_session(app):
    audio = ScriptedInput(tone_frames(0.5) + tone_frames(0.9, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR(["stop"]),
                           tts=ScriptedTTS())
    assert session.run_once()["status"] == "stopped"
    assert session.listen() is None
    with app.store.read() as db:
        status = db.execute("SELECT status FROM voice_sessions WHERE id=?",
                            (session.session_id,)).fetchone()["status"]
    assert status == "stopped_by_owner"


def test_interruption_stops_speech_and_keeps_objectives(app):
    audio = ScriptedInput(tone_frames(0.5) + tone_frames(0.9, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR(["continue that"]),
                           tts=ScriptedTTS())
    try:
        result = session.interrupt()
        assert result["interrupted"] is False and result["objective_cancelled"] is False
        event = [e for e in app.store.events.recent(10) if e["kind"] == "voice.interrupted"]
        assert event and event[-1]["payload"]["objective_kept"] is True
    finally:
        session.close()


def test_recognition_failure_is_recorded_not_hidden(app):
    audio = ScriptedInput(tone_frames(0.5) + tone_frames(0.9, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR([], fail="engine crashed"),
                           tts=ScriptedTTS())
    try:
        with pytest.raises(VoiceUnavailable):
            session.listen()
        assert any(turn["status"] == "error" for turn in session.history())
    finally:
        session.close()


def test_synthesis_failure_keeps_the_text_answer(app):
    audio = ScriptedInput(tone_frames(0.5) + tone_frames(0.9, silence=True))
    session = VoiceSession(app.store, app, audio=audio, asr=ScriptedASR(["what time is it"]),
                           tts=ScriptedTTS(fail="no audio device"))
    try:
        result = session.run_once()
        assert result["status"] in {"completed", "needs_input"}
        assert result["spoken"] is None and "no audio device" in result["speech_error"]
        assert session.turns[-1]["status"] == "text_only"
    finally:
        session.close()


def test_audio_is_not_retained_by_default(session):
    session.run_once()
    with session.store.read() as db:
        row = db.execute("SELECT audio_retained, capture_kind FROM voice_sessions WHERE id=?",
                         (session.session_id,)).fetchone()
    assert row["audio_retained"] == 0


def test_sessions_and_turns_persist(app_factory, backends):
    audio, asr, tts = backends
    first = app_factory()
    session = VoiceSession(first.store, first, audio=audio, asr=asr, tts=tts)
    session.run_once()
    session_id = session.session_id
    session.close()
    first.close()
    reopened = app_factory()
    with reopened.store.read() as db:
        turns = db.execute("SELECT role, text FROM voice_turns WHERE session_id=? ORDER BY id",
                           (session_id,)).fetchall()
    assert [turn["role"] for turn in turns][:2] == ["owner", "jarvis"]


def test_speakable_shortens_long_answers():
    text = "# Heading\n" + ("This is a sentence. " * 80)
    spoken = speakable(text)
    assert len(spoken) <= 720 and "The rest is on screen." in spoken
    assert "#" not in spoken


# ------------------------------------------------------------------------------ interfaces
def test_voice_api_and_cli(app):
    from http.server import ThreadingHTTPServer
    import http.client
    from jarvis.api import make_handler

    token = "voice-token-" + "w" * 24
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token=token))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        data = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=data,
                     headers={"Content-Type": "application/json",
                              "Authorization": f"Bearer {token}"})
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    try:
        status, inventory = call("GET", "/v1/voice/status")
        assert status == 200 and "microphone" in inventory
        status, _ = call("POST", "/v1/voice/speak", {"text": ""})
        assert status == 400
        status, payload = call("POST", "/v1/voice/speak", {"text": "hello"})
        assert status in {201, 422}
        if status == 422:
            assert payload["error"] in {"no_local_synthesiser", "synthesis_failed"}
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)
