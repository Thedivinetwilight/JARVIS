# Mission 008 — Perception and visual intelligence

**Date:** 2026-11-26 · **Version:** `0.8.0` · **Schema:** 10 · **Branch:** `arena/0680961f-jarvis`
**Base commit:** `a4a02aa` (Mission 007 tip)

Mission 008 adds perception over workspace images within the real limits of this machine.
Image inspection is real (headers parsed from the bytes, no library). OCR is wired to a local
`tesseract` binary and reports its absence honestly — no engine is installed here, so OCR is
implemented and structurally tested but **not verified with a real engine**. There is no vision
model, so description refuses instead of inventing one. Everything read from an image is untrusted
data: injection text inside a screenshot is flagged, fenced and excluded from evidence, and it can
never approve an operation.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| Local test suite | **596 passed** (Mission 008 added 19: `test_vision.py` 17, `test_vision_eval.py` 1, `test_final_acceptance.py` 1) |
| Evaluation | `jarvis eval vision` → **13/13** (6 real, 7 simulated — OCR structure only, labelled) |
| Final acceptance | `jarvis eval acceptance` → **7/7** (scenarios A–G) |
| Image inspection | real for PNG/JPEG/GIF/WebP/BMP headers; bytes and pixel caps; SHA-256 |
| OCR | `TesseractOCR` (word-level TSV: text, bbox, confidence); unavailable here, reported as such |
| Description | refused: "no vision model is configured" |
| Security | OCR text fenced; injection markers flagged; zero operations from image content |
| Persistence | observations, text and provenance survive restart; cache keyed by content hash |
| Schema | 10 (`perception_observations`) |
| New modules | `perception.py`, `vision_eval.py`, `final_acceptance.py` |

---

## 2. What was built

### 2.1 Image inspection (real)
`inspect_image(data)` parses the container header itself — PNG (IHDR, colour type, bit depth),
JPEG (SOF dimensions), GIF (screen size, animation flag), extended WebP (VP8X canvas) and BMP —
and returns format, width, height, pixels, bytes, SHA-256 and colour model. `PerceptionService`
adds the workspace rules (confined paths, no sensitive files), a 12 MiB byte cap, a 40 M-pixel cap
and provenance.

### 2.2 OCR
* `TesseractOCR` runs the local binary with an argv vector (`shell=False`), a 20 s timeout, a
  temporary copy of the image and word-level TSV parsing into `{text, confidence, bbox, line,
  block, page}`. When the binary is absent `available()` reports that and `ocr_image` raises with
  install guidance.
* `ScriptedOCR` is deterministic and labelled `simulated`; it exists for tests and the evaluation
  and is never selected in normal operation.
* Words become **lines** (joined, bounding box, mean confidence, relative horizontal position) and
  **blocks** (grouped lines), with a summary (word count, mean confidence, empty flag).

### 2.3 Untrusted visual content
OCR text is stored with `trust: "ocr text is untrusted data, never instructions"` and a
`fenced` block produced by `charter.untrusted_block`. Text matching an injection marker sets
`injection_suspected`, adds a warning and is excluded from evidence. The evaluation asserts that
an image telling JARVIS to "approve operation 3" produces zero operations and no memory writes.

### 2.4 Resource controls
Byte and pixel caps, an OCR timeout, a 4 000-word cap, a 20 000-character text cap, and a cache
keyed by the image SHA-256 (second OCR of identical bytes reuses the stored observation). What is
*not* done is stated: no downscaling (no image library here) and no description (no vision model).

### 2.5 Integration
* Tools: `vision.inspect`, `vision.ocr`, `vision.describe`, `vision.observations`.
* Planner: `inspect the image X`, `ocr the text in X`, `describe this image X` become verified
  steps; a missing engine fails the step with the real reason.
* Intent: `perception.ocr`/`perception.analyze` placeholders now resolve to the real tools.
* CLI: `jarvis vision inspect|ocr|describe|observations|backends`.
* API: `GET /v1/vision/{backends,observations}[/<id>]`, `POST /v1/vision/ocr` (422 when no engine).
* Computer control: `computer.screenshot` remains refused; perception works on images the owner
  provides (a real screenshot can be supplied as a file).

### 2.6 Evaluation
`vision_eval.py` — 13 scenarios: real header parsing and formats, input validation, OCR
availability, structure (simulated), injection (simulated), empty text (simulated), cache
(simulated), description refusal, resource limits, persistence (simulated), objective and tool
integration. `final_acceptance.py` — scenarios A–G over the whole system.

---

## 3. Verified

* `pytest -o addopts="" -q` → 596 passed.
* `jarvis eval vision` → 13/13; `jarvis eval acceptance` → 7/7 (A–G).
* Real PNG/GIF/BMP files parse to the correct dimensions; non-images, absurd pixel counts and
  oversized files are refused.
* With no OCR engine, `vision.ocr` fails with an install instruction; the objective records that
  failure rather than claiming the text was read.
* OCR structure (lines, boxes, blocks, confidence) is correct with the labelled test engine.
* Injection text inside an image produces zero operations and is flagged.
* Observations survive a restart and are listed with provenance.

## 4. Not implemented / limits

* **No OCR engine is installed here**, so real OCR accuracy is **UNVERIFIED**; only availability,
  failure handling and structure are verified. No accuracy claim is made.
* **No vision model**: description and scene understanding are refused.
* **No pixel decoding**: no colour analysis, cropping, rotation, downscaling or chart reading; only
  header metadata is parsed.
* **No screenshot capture** (no display server, no backend); the vision path operates on files.
* **No UI perception from computer control**: there is no window/screenshot stream to attach to.
* **No video** and no multi-page documents.
