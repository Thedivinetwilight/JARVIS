# Mission 009 — Local voice as an interface to the same intelligence

**Date:** 2026-11-26 · **Version:** 0.9.0 · **Schema:** 11 (voice) → 12 (Mission 010) ·
**Status:** architecture and deterministic paths verified; hardware paths probed, absent here.

> Voice is an interface, not a second assistant. Every spoken turn goes through
> `app.think(text, channel="voice")` — the same interpretation, context, memory, permissions,
> planner, tools, objectives and verification as text. There is no voice-only brain, no voice-only
> memory, and no voice-only permission path.

## 1. Why this shape

A voice assistant that keeps its own state is a second product that happens to share a name. This
mission therefore starts from the constraint *"voice is a channel"* and builds capture, recognition
and synthesis as replaceable adapters at the edges. The centre is unchanged: one pipeline, one
memory, one permission layer. That is also what makes the mission testable without a microphone.

## 2. Components

| Layer | Real adapters | Probed here | Failure mode |
|---|---|---|---|
| Capture | `ArecordInput` (ALSA), `TermuxInput` (Termux:API) | absent | honest `VoiceUnavailable` with the missing component named |
| VAD | `detect_speech` (frame energy) | **works** (deterministic frames) | silence → `no_speech`, overlong speech → truncated at 45 s |
| Recognition | `WhisperCliASR`, `VoskASR` | absent | refusal naming the missing engine, recorded as an `error` turn |
| Synthesis | `EspeakTTS` (with cache), `PiperTTS`, `TermuxTTS` | absent | text answer is kept; the turn is `text_only` with `speech_error` |
| Deterministic doubles | `ScriptedInput`, `ScriptedASR`, `ScriptedTTS` | used by tests/eval | labelled `kind="simulated"` in data, tables and reports |

No engine is mandatory, no cloud is contacted, and no GPU is assumed. Each adapter exposes
`available() -> (bool, reason)`, and `describe_voice()` returns the whole inventory so the CLI,
API and reports can state exactly what exists.

## 3. Conversation behaviour

* **Activation** — `session` (explicit start), `push_to_talk`, `manual` and `wake_word`
  (`"jarvis …"` stripped before routing). The microphone is only opened inside `listen()`;
  `capturing` is `False` otherwise and the tests assert it.
* **Stop** — a spoken "stop" (or "stop listening", "cancel") ends the session immediately and
  persists `status='stopped_by_owner'`. `interrupt()` raises the barge-in flag and keeps any
  running objective alive: `voice.interrupted` carries `objective_kept: true`.
* **Follow-ups** — the same pipeline resolves references ("continue that") against memory and
  objectives, because it is the same context assembler as text.
* **Answers** — the owner hears `speakable(real answer)`: markup removed, bounded to ~700
  characters, with "The rest is on screen." appended when truncated. A failed synthesis never
  corrupts the answer; it is reported.

## 4. Privacy and security

* Audio is **not** persisted: `audio_retained = 0` for every session, verified by test and eval.
  Only transcripts and turn status are stored in `voice_sessions` / `voice_turns`.
* Nothing is uploaded. Recognition and synthesis are local subprocesses; there is no remote path.
* Transcripts are untrusted input. They reach permissions exactly like typed text, so a spoken
  "approve operation 4" does not approve anything by itself; operations still need the owner.
* Speech cannot impersonate the owner: there is no voiceprint and no "verified by voice" path, so
  voice grants no authority that text does not.

## 5. Interfaces

```
jarvis voice status                 # engine inventory with reasons
jarvis voice say "text"             # local synthesis, real or an honest refusal
jarvis voice listen                 # one bounded turn
jarvis voice loop                   # Termux loop (pre-existing adapter)
jarvis eval voice                   # 14 scenarios, real vs simulated labelled
GET  /v1/voice/status               # scope status.read
POST /v1/voice/speak                # scope converse; 201 with audio, 422 when no engine
```

Configuration stays in the existing settings/home layout (cache under `<home>/voice_cache`),
with no new configuration surface.

## 6. Evidence

| Claim | Evidence | Class |
|---|---|---|
| VAD detects speech, trims trailing silence, caps length | `tests/test_voice.py`, eval `vad` (real) | **Verified** |
| Each engine's absence is reported with a reason | eval `inventory`, `recognition` (real) | **Verified** |
| A spoken turn uses the same pipeline and memory | eval `conversation`, `followup`, `memory`, acceptance A | **Verified (scripted audio)** |
| Audio is not retained | `test_audio_is_not_retained_by_default`, eval `privacy` | **Verified** |
| Interruption stops speech and keeps objectives | eval `interruption`, acceptance H | **Verified (scripted audio)** |
| Recognition/synthesis work with real hardware | not exercised — no mic, no model, no speaker | **Unverified** |
| Recognition accuracy / WER on real speech | no measurement is possible here | **Unreported** |

`jarvis eval voice`: **14/14**, 3 real, 11 explicitly simulated, 2.2 s total.

## 7. Limits, stated plainly

* No audio device, no speech model and no synthesiser exist in this environment, so the real
  capture→recognise→speak chain has never run end to end here. What is verified is the architecture,
  the VAD, the failure handling, the pipeline integration, persistence and privacy.
* Wake-word detection is prefix matching on the transcript, not audio keyword spotting. There is no
  always-listening mode by default.
* Streaming synthesis is approximated by sentence-chunked synthesis with a cache; it is not a true
  audio stream.
