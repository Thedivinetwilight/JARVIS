"""Local voice interaction (Mission 009).

Voice is an interface to the same intelligence: an utterance is transcribed, then handed to
``Jarvis.think`` on the ``voice`` channel, so intent, memory, planning, permissions, research,
control and perception are unchanged. Spoken output is the *actual* system answer, shortened for
speech — never a separately generated chat reply.

Backends are protocols with a real implementation and an explicit availability probe:

* capture — ``arecord`` (ALSA) or ``termux-microphone-record``/Termux:API, else unavailable;
* VAD — pure-Python frame energy over 16-bit PCM (no model needed);
* recognition — ``whisper``/``whisper.cpp`` CLI, ``vosk`` when importable, or Termux STT;
* synthesis — ``espeak-ng``/``espeak``, ``piper``, or Termux TTS.

Nothing is assumed to be installed. When a component is missing the session reports it and the
text interface still works. Simulated backends exist for tests and are labelled ``simulated``.

Privacy: audio is never written to disk by default, only the transcript is kept (and only as a
conversation turn), capture is explicit, ``stop`` cancels immediately, and audio is untrusted
input — it can request an action, never authorise one.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, Sequence

from .util import bounded, new_id, to_iso

SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 2
FRAME_MS = 30
FRAME_BYTES = SAMPLE_RATE * SAMPLE_WIDTH * FRAME_MS // 1000
MAX_UTTERANCE_S = 45.0
MIN_SPEECH_MS = 180
TRAILING_SILENCE_MS = 700
MAX_SPOKEN_CHARS = 700
WAKE_WORDS = ("jarvis", "hey jarvis", "ok jarvis")


class VoiceUnavailable(RuntimeError):
    """A component is not available on this machine (reported, never hidden)."""


@dataclass
class Transcript:
    text: str
    confidence: float
    engine: str
    kind: str = "real"          # real | simulated
    duration_ms: float = 0.0
    words: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "confidence": round(self.confidence, 3), "engine": self.engine,
                "kind": self.kind, "duration_ms": round(self.duration_ms, 1),
                "words": self.words[:50]}


@dataclass
class Speech:
    text: str
    engine: str
    kind: str = "real"
    bytes_out: int = 0
    cached: bool = False
    path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"text": bounded(self.text, 120), "engine": self.engine, "kind": self.kind,
                "bytes": self.bytes_out, "cached": self.cached}


# ----------------------------------------------------------------------------- VAD
@dataclass
class VADConfig:
    threshold: float = 0.012       # RMS of normalised int16
    min_speech_ms: int = MIN_SPEECH_MS
    trailing_silence_ms: int = TRAILING_SILENCE_MS
    max_utterance_ms: int = int(MAX_UTTERANCE_S * 1000)
    frame_ms: int = FRAME_MS

    def as_dict(self) -> dict[str, Any]:
        return {"threshold": self.threshold, "min_speech_ms": self.min_speech_ms,
                "trailing_silence_ms": self.trailing_silence_ms,
                "max_utterance_ms": self.max_utterance_ms, "frame_ms": self.frame_ms}


@dataclass
class VADResult:
    frames: list[bytes]
    speech_ms: int
    silence_tail_ms: int
    truncated: bool
    reason: str

    def pcm(self) -> bytes:
        return b"".join(self.frames)


def rms(frame: bytes) -> float:
    if not frame:
        return 0.0
    count = len(frame) // 2
    samples = struct.unpack(f"<{count}h", frame[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count) / 32768.0


def detect_speech(frames: Iterable[bytes], config: VADConfig | None = None) -> VADResult:
    """Frame-energy VAD: waits for speech, ends after sustained silence, hard-caps length."""
    config = config or VADConfig()
    collected: list[bytes] = []
    speech_ms = silence_ms = 0
    started = False
    reason = "end_of_stream"
    truncated = False
    for frame in frames:
        level = rms(frame)
        voiced = level >= config.threshold
        collected.append(frame)
        if voiced:
            started = True
            speech_ms += config.frame_ms
            silence_ms = 0
        elif started:
            silence_ms += config.frame_ms
        if silence_ms >= config.trailing_silence_ms:
            reason = "trailing_silence"
            break
        if speech_ms >= config.max_utterance_ms:
            truncated = True
            reason = "max_length"
            break
    if not started:
        reason = "no_speech"
    return VADResult(collected, speech_ms, silence_ms, truncated, reason)


# ----------------------------------------------------------------------------- audio devices
class AudioInput(Protocol):
    name: str
    kind: str

    def available(self) -> tuple[bool, str]: ...
    def frames(self, *, max_seconds: float, stop: Callable[[], bool] | None = None) -> Iterable[bytes]: ...


class ArecordInput:
    """ALSA capture via ``arecord`` (Linux). Real subprocess, bounded and cancellable."""

    name = "arecord"
    kind = "real_local"

    def __init__(self, device: str = "default") -> None:
        self.device = device
        self.binary = shutil.which("arecord") or ""

    def available(self) -> tuple[bool, str]:
        if not self.binary:
            return False, "arecord is not installed (install alsa-utils) or no ALSA device exists"
        return True, f"arecord at {self.binary}"

    def frames(self, *, max_seconds: float, stop: Callable[[], bool] | None = None) -> Iterable[bytes]:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        process = subprocess.Popen([self.binary, "-q", "-f", "S16_LE", "-r", str(SAMPLE_RATE),
                                    "-c", "1", "-t", "raw", "-D", self.device],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + max(0.5, float(max_seconds))
        try:
            while time.monotonic() < deadline:
                if stop is not None and stop():
                    return
                chunk = process.stdout.read(FRAME_BYTES) if process.stdout else b""
                if not chunk:
                    return
                yield chunk
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:      # pragma: no cover - defensive
                    process.kill()


class TermuxInput:
    name = "termux-mic"
    kind = "real_local"

    def __init__(self) -> None:
        self.start = shutil.which("termux-microphone-record") or ""
        self.stop = shutil.which("termux-microphone-record") or ""
        self.reader = shutil.which("termux-audio-record") or ""

    def available(self) -> tuple[bool, str]:
        if not (self.start and self.reader):
            return False, "Termux:API microphone commands are not installed"
        return True, "Termux:API microphone"

    def frames(self, *, max_seconds: float, stop: Callable[[], bool] | None = None) -> Iterable[bytes]:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            name = handle.name
        subprocess.run([self.start, "-f", name, "-l", str(int(max_seconds)), "-r", str(SAMPLE_RATE)],
                       check=False, capture_output=True, timeout=max_seconds + 5)
        try:
            with wave.open(name, "rb") as audio:
                while True:
                    if stop is not None and stop():
                        return
                    chunk = audio.readframes(FRAME_BYTES // SAMPLE_WIDTH)
                    if not chunk:
                        return
                    yield chunk
        finally:
            try:
                os.unlink(name)
            except OSError:
                pass


class ScriptedInput:
    """Feeds prepared PCM frames; used by tests and the evaluation (labelled simulated)."""

    name = "scripted-input"
    kind = "simulated"

    def __init__(self, frames: Sequence[bytes]) -> None:
        self._frames = list(frames)
        self.stop_after: int | None = None

    def available(self) -> tuple[bool, str]:
        return True, "simulated microphone (tests/evaluation only)"

    def frames(self, *, max_seconds: float, stop: Callable[[], bool] | None = None) -> Iterable[bytes]:
        for index, frame in enumerate(self._frames):
            if stop is not None and stop():
                return
            if self.stop_after is not None and index >= self.stop_after:
                return
            yield frame


def tone_frames(seconds: float, *, amplitude: int = 8000, silence: bool = False) -> list[bytes]:
    """Deterministic PCM frames (a square-ish tone, or silence) for VAD tests."""
    frames = []
    per_frame = FRAME_BYTES // SAMPLE_WIDTH
    total = max(1, int(seconds * 1000 / FRAME_MS))
    for index in range(total):
        if silence:
            frames.append(b"\x00" * FRAME_BYTES)
            continue
        value = amplitude if index % 2 == 0 else -amplitude
        frames.append(struct.pack(f"<{per_frame}h", *([value] * per_frame)))
    return frames


# ----------------------------------------------------------------------------- recognition
class ASR(Protocol):
    name: str
    kind: str

    def available(self) -> tuple[bool, str]: ...
    def transcribe(self, pcm: bytes, *, sample_rate: int = SAMPLE_RATE) -> Transcript: ...


def _write_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> str:
    handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    handle.close()
    with wave.open(handle.name, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(SAMPLE_WIDTH)
        audio.setframerate(sample_rate)
        audio.writeframes(pcm)
    return handle.name


class WhisperCliASR:
    """``whisper`` (OpenAI CLI) or ``whisper.cpp`` ``main`` binary, run locally with a timeout."""

    name = "whisper-cli"
    kind = "real_local"

    def __init__(self, binary: str | None = None, model: str = "base", language: str = "en",
                 timeout: float = 60.0) -> None:
        self.binary = binary or shutil.which("whisper") or shutil.which("whisper-cpp") or ""
        self.model = model
        self.language = language
        self.timeout = timeout
        self.last_error = ""

    def available(self) -> tuple[bool, str]:
        if not self.binary:
            return False, ("no local speech recogniser found (install `whisper` or whisper.cpp, "
                           "or `pip install vosk`)")
        return True, f"local binary {self.binary} (model {self.model})"

    def transcribe(self, pcm: bytes, *, sample_rate: int = SAMPLE_RATE) -> Transcript:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        started = time.monotonic()
        name = _write_wav(pcm, sample_rate)
        try:
            completed = subprocess.run(
                [self.binary, name, "--model", self.model, "--language", self.language,
                 "--output_format", "json", "--output_dir", os.path.dirname(name)],
                capture_output=True, text=True, timeout=self.timeout, shell=False)
        except subprocess.TimeoutExpired:
            raise VoiceUnavailable(f"recognition exceeded {self.timeout:g}s") from None
        finally:
            for candidate in (name, name.replace(".wav", ".json")):
                try:
                    os.unlink(candidate)
                except OSError:
                    pass
        if completed.returncode != 0:
            self.last_error = (completed.stderr or "").strip()[:200]
            raise VoiceUnavailable(f"recognition failed: {self.last_error}")
        text = ""
        try:
            payload = json.loads(completed.stdout or "{}")
            text = str(payload.get("text") or "").strip()
        except ValueError:
            text = (completed.stdout or "").strip()
        if not text:
            raise VoiceUnavailable("no speech was recognised in the audio")
        return Transcript(text, 0.6, self.name, "real",
                          (time.monotonic() - started) * 1000)


class VoskASR:
    """`vosk` if it is importable and a model directory is configured (fully offline)."""

    name = "vosk"
    kind = "real_local"

    def __init__(self, model_path: str = "") -> None:
        self.model_path = model_path or os.environ.get("JARVIS_VOSK_MODEL", "")
        try:
            import vosk  # type: ignore  # noqa: F401
            self._vosk = vosk
        except Exception:  # noqa: BLE001 - absence is normal
            self._vosk = None

    def available(self) -> tuple[bool, str]:
        if self._vosk is None:
            return False, "the vosk package is not installed"
        if not self.model_path or not Path(self.model_path).is_dir():
            return False, "no vosk model directory configured (JARVIS_VOSK_MODEL)"
        return True, f"offline vosk model at {self.model_path}"

    def transcribe(self, pcm: bytes, *, sample_rate: int = SAMPLE_RATE) -> Transcript:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        started = time.monotonic()
        model = self._vosk.Model(self.model_path)
        recogniser = self._vosk.KaldiRecognizer(model, sample_rate)
        recogniser.AcceptWaveform(pcm)
        payload = json.loads(recogniser.FinalResult())
        text = str(payload.get("text") or "").strip()
        if not text:
            raise VoiceUnavailable("no speech was recognised in the audio")
        return Transcript(text, 0.7, self.name, "real", (time.monotonic() - started) * 1000)


class ScriptedASR:
    name = "scripted-asr"
    kind = "simulated"

    def __init__(self, texts: Sequence[str] | str, *, confidence: float = 0.95,
                 fail: str = "") -> None:
        self.texts = [texts] if isinstance(texts, str) else list(texts)
        self.confidence = confidence
        self.fail = fail
        self.calls = 0

    def available(self) -> tuple[bool, str]:
        return (not self.fail, "simulated recogniser (tests/evaluation only)" if not self.fail
                else self.fail)

    def transcribe(self, pcm: bytes, *, sample_rate: int = SAMPLE_RATE) -> Transcript:
        if self.fail:
            raise VoiceUnavailable(self.fail)
        index = min(self.calls, len(self.texts) - 1) if self.texts else 0
        self.calls += 1
        text = self.texts[index] if self.texts else ""
        if not text:
            raise VoiceUnavailable("no speech was recognised in the audio")
        return Transcript(text, self.confidence, self.name, "simulated", 120.0)


# ----------------------------------------------------------------------------- synthesis
class TTS(Protocol):
    name: str
    kind: str

    def available(self) -> tuple[bool, str]: ...
    def synthesize(self, text: str) -> Speech: ...


class EspeakTTS:
    """``espeak-ng``/``espeak`` writing a WAV file — fully local."""

    name = "espeak"
    kind = "real_local"

    def __init__(self, binary: str | None = None, voice: str = "en", speed: int = 165,
                 cache_dir: Path | None = None) -> None:
        self.binary = binary or shutil.which("espeak-ng") or shutil.which("espeak") or ""
        self.voice = voice
        self.speed = speed
        self.cache_dir = cache_dir
        self.last_error = ""

    def available(self) -> tuple[bool, str]:
        if not self.binary:
            return False, "espeak/espeak-ng is not installed (install espeak-ng)"
        return True, f"local binary {self.binary}"

    def synthesize(self, text: str) -> Speech:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        spoken = bounded(text, MAX_SPOKEN_CHARS)
        digest = hashlib.sha256(f"{self.voice}|{self.speed}|{spoken}".encode()).hexdigest()[:24]
        if self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cached = self.cache_dir / f"{digest}.wav"
            if cached.exists():
                return Speech(spoken, self.name, "real", cached.stat().st_size, True, str(cached))
        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        name = handle.name
        handle.close()
        completed = subprocess.run([self.binary, "-v", self.voice, "-s", str(self.speed),
                                    "-w", name, spoken], capture_output=True, timeout=30)
        if completed.returncode != 0:
            self.last_error = (completed.stderr or "").decode(errors="ignore")[:200]
            try:
                os.unlink(name)
            except OSError:
                pass
            raise VoiceUnavailable(f"synthesis failed: {self.last_error}")
        size = os.path.getsize(name)
        target = None
        if self.cache_dir is not None:
            target = self.cache_dir / f"{digest}.wav"
            shutil.move(name, target)
            name = str(target)
        return Speech(spoken, self.name, "real", size, False, name)


class PiperTTS:
    name = "piper"
    kind = "real_local"

    def __init__(self, binary: str | None = None, model: str = "") -> None:
        self.binary = binary or shutil.which("piper") or ""
        self.model = model or os.environ.get("JARVIS_PIPER_MODEL", "")

    def available(self) -> tuple[bool, str]:
        if not self.binary:
            return False, "piper is not installed"
        if not self.model or not Path(self.model).exists():
            return False, "no piper voice model configured (JARVIS_PIPER_MODEL)"
        return True, f"piper with {self.model}"

    def synthesize(self, text: str) -> Speech:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        name = handle.name
        handle.close()
        completed = subprocess.run([self.binary, "--model", self.model, "--output_file", name],
                                   input=bounded(text, MAX_SPOKEN_CHARS).encode(),
                                   capture_output=True, timeout=60)
        if completed.returncode != 0:
            raise VoiceUnavailable("piper synthesis failed")
        return Speech(bounded(text, MAX_SPOKEN_CHARS), self.name, "real",
                      os.path.getsize(name), False, name)


class TermuxTTS:
    name = "termux-tts"
    kind = "real_local"

    def __init__(self) -> None:
        self.binary = shutil.which("termux-tts-speak") or ""

    def available(self) -> tuple[bool, str]:
        return (bool(self.binary), "Termux:API TTS" if self.binary else
                "termux-tts-speak is not installed")

    def synthesize(self, text: str) -> Speech:
        ok, reason = self.available()
        if not ok:
            raise VoiceUnavailable(reason)
        completed = subprocess.run([self.binary, "-r", "1.0", bounded(text, MAX_SPOKEN_CHARS)],
                                   capture_output=True, timeout=120, input=b"")
        if completed.returncode != 0:
            raise VoiceUnavailable("termux-tts-speak failed")
        return Speech(bounded(text, MAX_SPOKEN_CHARS), self.name, "real", 0, False, None)


class ScriptedTTS:
    name = "scripted-tts"
    kind = "simulated"

    def __init__(self, *, fail: str = "") -> None:
        self.fail = fail
        self.spoken: list[str] = []
        self.interrupted = False

    def available(self) -> tuple[bool, str]:
        return (not self.fail, "simulated synthesiser (tests/evaluation only)" if not self.fail
                else self.fail)

    def synthesize(self, text: str) -> Speech:
        if self.fail:
            raise VoiceUnavailable(self.fail)
        self.spoken.append(bounded(text, MAX_SPOKEN_CHARS))
        if self.interrupted:
            self.interrupted = False
            raise VoiceUnavailable("speech was interrupted")
        return Speech(bounded(text, MAX_SPOKEN_CHARS), self.name, "simulated", len(text) * 2)


def speakable(text: str, limit: int = MAX_SPOKEN_CHARS) -> str:
    """Make a response suitable for speech: no markup, bounded, honest about truncation."""
    import re

    cleaned = re.sub(r"[#*_`>\[\]]", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        cut = cleaned[:limit].rsplit(". ", 1)[0]
        cleaned = cut.rstrip(".") + ". The rest is on screen."
    return cleaned


# ----------------------------------------------------------------------------- session
class VoiceSession:
    """One conversational voice session: capture → recognise → think → speak, with barge-in."""

    def __init__(self, store: Any, jarvis: Any, *, audio: AudioInput, asr: ASR, tts: TTS,
                 vad: VADConfig | None = None, clock: Any = None, retain_audio: bool = False,
                 max_utterance_s: float = MAX_UTTERANCE_S) -> None:
        self.store = store
        self.jarvis = jarvis
        self.audio = audio
        self.asr = asr
        self.tts = tts
        self.vad = vad or VADConfig()
        self.clock = clock or store.now
        self.retain_audio = bool(retain_audio)
        self.max_utterance_s = max_utterance_s
        self._capturing = False
        self._stopped = False
        self._speaking = False
        self._interrupted = False
        self.session_id = new_id("voi")
        self.turns: list[dict[str, Any]] = []
        self._open()

    # ---------------------------------------------------------------- lifecycle
    def _open(self) -> None:
        with self.store.write() as db:
            db.execute("INSERT INTO voice_sessions(id, mode, started_at, status, capture_kind,"
                       " asr_kind, tts_kind, audio_retained) VALUES (?,?,?,?,?,?,?,?)",
                       (self.session_id, "session", to_iso(self.clock()), "active",
                        self.audio.kind, self.asr.kind, self.tts.kind, int(self.retain_audio)))
        self.store.events.append("voice.session_started", actor="user", target=self.session_id,
                                 payload={"audio": self.audio.kind, "asr": self.asr.kind,
                                          "tts": self.tts.kind})

    def close(self, status: str = "closed") -> None:
        self._stopped = True
        with self.store.write() as db:
            db.execute("UPDATE voice_sessions SET status=?, finished_at=? WHERE id=?",
                       (status, to_iso(self.clock()), self.session_id))
        self.store.events.append("voice.session_finished", actor="system",
                                 target=self.session_id, payload={"status": status,
                                                                  "turns": len(self.turns)})

    @property
    def capturing(self) -> bool:
        return self._capturing

    @property
    def speaking(self) -> bool:
        return self._speaking

    def stop(self) -> None:
        """Immediate cancellation: capture and speech both stop; the session closes."""
        self._stopped = True
        self._capturing = False
        if self._speaking:
            self._interrupted = True
        self.close("stopped")

    # ---------------------------------------------------------------- one turn
    def listen(self, *, interruptible: bool = True) -> Transcript | None:
        if self._stopped:
            return None
        ok, reason = self.audio.available()
        if not ok:
            raise VoiceUnavailable(reason)
        self._capturing = True
        started = time.monotonic()
        try:
            frames = self.audio.frames(max_seconds=self.max_utterance_s,
                                       stop=lambda: self._stopped)
            result = detect_speech(frames, self.vad)
        finally:
            self._capturing = False
        if result.reason == "no_speech":
            return None
        if result.speech_ms < self.vad.min_speech_ms:
            return None
        try:
            transcript = self.asr.transcribe(result.pcm())
        except VoiceUnavailable as exc:
            self._record_turn("system", f"recognition failed: {exc}", 0.0, "error")
            raise
        transcript.duration_ms = transcript.duration_ms or (time.monotonic() - started) * 1000
        transcript.text = self.strip_wake_word(transcript.text)
        self._record_turn("owner", transcript.text, transcript.confidence, "transcribed")
        return transcript

    @staticmethod
    def strip_wake_word(text: str) -> str:
        lowered = text.strip().lower()
        for wake in sorted(WAKE_WORDS, key=len, reverse=True):
            if lowered == wake:
                return ""
            if lowered.startswith(wake + " ") or lowered.startswith(wake + ","):
                return text.strip()[len(wake):].lstrip(" ,:")
        return text.strip()

    def respond(self, text: str, *, channel: str = "voice") -> dict[str, Any]:
        """Run the *same* pipeline and speak the real answer."""
        if not text.strip():
            return {"status": "empty", "spoken": None}
        result = self.jarvis.think(text, channel=channel)
        answer = speakable(result["answer"])
        speech = None
        error = None
        try:
            speech = self._speak(answer)
        except VoiceUnavailable as exc:
            error = str(exc)
        self._record_turn("jarvis", answer, 1.0, "spoken" if speech else "text_only",
                          interrupted=self._interrupted)
        self._interrupted = False
        return {"status": result["status"], "route": result.get("route"),
                "answer": result["answer"], "spoken": speech.as_dict() if speech else None,
                "speech_error": error, "objective_id": result.get("objective_id")}

    def _speak(self, text: str) -> Speech | None:
        if not text:
            return None
        ok, reason = self.tts.available()
        if not ok:
            raise VoiceUnavailable(reason)
        self._speaking = True
        try:
            return self.tts.synthesize(text)
        finally:
            self._speaking = False

    def interrupt(self) -> dict[str, Any]:
        """Barge-in: stop speech, keep the objective unless an instruction cancels it."""
        was_speaking = self._speaking
        self._interrupted = True
        if isinstance(self.tts, ScriptedTTS):
            self.tts.interrupted = True
        self.store.events.append("voice.interrupted", actor="user", target=self.session_id,
                                 payload={"was_speaking": was_speaking,
                                          "objective_kept": True})
        return {"interrupted": was_speaking, "objective_cancelled": False}

    def run_once(self) -> dict[str, Any]:
        try:
            transcript = self.listen()
        except VoiceUnavailable as exc:
            return {"status": "unavailable", "reason": str(exc)}
        if transcript is None:
            return {"status": "no_speech"}
        if not transcript.text:
            return {"status": "wake_word_only"}
        if transcript.text.lower().strip(" .!") in {"stop", "stop listening", "goodbye"}:
            self.close("stopped_by_owner")
            return {"status": "stopped"}
        return self.respond(transcript.text)

    # ---------------------------------------------------------------- records
    def _record_turn(self, role: str, text: str, confidence: float, status: str,
                     interrupted: bool = False) -> None:
        turn = {"role": role, "text": bounded(text, 2000), "confidence": round(confidence, 3),
                "status": status, "interrupted": interrupted,
                "at": to_iso(self.clock())}
        self.turns.append(turn)
        with self.store.write() as db:
            db.execute("INSERT INTO voice_turns(session_id, role, text, confidence, status,"
                       " interrupted, created_at) VALUES (?,?,?,?,?,?,?)",
                       (self.session_id, role, turn["text"], turn["confidence"], status,
                        int(interrupted), turn["at"]))

    def history(self) -> list[dict[str, Any]]:
        return list(self.turns)

    def as_dict(self) -> dict[str, Any]:
        return {"session_id": self.session_id, "status": "active" if not self._stopped else "closed",
                "capturing": self._capturing, "speaking": self._speaking,
                "audio": {"name": getattr(self.audio, "name", "?"),
                          "kind": self.audio.kind},
                "asr": {"name": getattr(self.asr, "name", "?"), "kind": self.asr.kind},
                "tts": {"name": getattr(self.tts, "name", "?"), "kind": self.tts.kind},
                "retain_audio": self.retain_audio, "turns": len(self.turns)}


def describe_voice(settings: Any = None) -> dict[str, Any]:
    """Honest inventory of what is installed; never claims a component that is absent."""
    inputs = {"arecord": ArecordInput(), "termux": TermuxInput()}
    asrs = {"whisper": WhisperCliASR(), "vosk": VoskASR()}
    ttss = {"espeak": EspeakTTS(), "piper": PiperTTS(), "termux": TermuxTTS()}

    def inventory(items: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for name, backend in items.items():
            ok, reason = backend.available()
            out[name] = {"available": ok, "kind": backend.kind, "reason": reason}
        return out

    microphone = inventory(inputs)
    recognition = inventory(asrs)
    synthesis = inventory(ttss)
    return {"microphone": microphone, "recognition": recognition, "synthesis": synthesis,
            "any_microphone": any(item["available"] for item in microphone.values()),
            "any_recognition": any(item["available"] for item in recognition.values()),
            "any_synthesis": any(item["available"] for item in synthesis.values()),
            "vad": VADConfig().as_dict(),
            "privacy": {"local_only": True, "retain_audio_default": False,
                        "capture_is_explicit": True, "audio_is_untrusted": True},
            "note": "voice is an input modality; it never grants permissions"}


def summarise_voice(settings: Any) -> dict[str, Any]:
    """A flat, comparable view of the voice stack for diagnostics, the registry and the API.

    ``describe_voice`` deliberately keeps every adapter (so a user can see *which* binary is
    missing). Callers that need one boolean per component use this view instead, and the reason
    names the adapters that are absent rather than hiding them.
    """
    inventory = describe_voice(settings)
    components: dict[str, dict[str, Any]] = {}
    for group in ("microphone", "recognition", "synthesis"):
        adapters = inventory[group]
        chosen = next((name for name, info in adapters.items() if info["available"]), None)
        reasons = [f"{name}: {info['reason']}" for name, info in adapters.items() if not info["available"]]
        components[group] = {
            "available": chosen is not None,
            "name": chosen or next(iter(adapters), "none"),
            "adapters": adapters,
            "reason": "" if chosen else "; ".join(reasons),
        }
    available = all(part["available"] for part in components.values())
    missing = [name for name, part in components.items() if not part["available"]]
    return {
        "available": available,
        "reason": "" if available else "voice is unavailable: " + ", ".join(missing) + " not found",
        "components": components,
        "engines": {group: {name: info["available"] for name, info in inventory[group].items()}
                    for group in ("microphone", "recognition", "synthesis")},
        "vad": inventory["vad"],
        "privacy": inventory["privacy"],
        "activation": {"capture": "explicit owner action", "wake_word": "not implemented",
                       "runtime_voice": "notification delivery only, when a synthesiser exists"},
        "note": inventory["note"],
    }
