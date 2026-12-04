"""Measure a real local model through JARVIS's own gateway (Mission 016, Stage C/G).

Run this **on the owner's machine** with the model server already running. It is the tool that turns
"a model is installed" into measurements: latency, tokens, throughput, failures and what JARVIS
actually returned.

It talks to the same code path JARVIS uses (``jarvis.provider.OpenAICompatibleProvider``) and, with
``--pipeline``, through the full ``jarvis ask`` cycle as well, so the numbers describe the product and
not a toy HTTP client.

Nothing is uploaded. The JSON result file is written where you point ``--out``.

Example (Ollama serving qwen2.5:3b)::

    ollama serve
    ollama pull qwen2.5:3b
    python scripts/windows/measure_local_model.py \
        --base-url http://127.0.0.1:11434/v1 --model qwen2.5:3b --runs 5 \
        --out model-bench-qwen25-3b.json

Labels: results produced against a real server are REAL; results produced against a stub server are
SIMULATED. The script prints which one it thinks it used and never guesses on your behalf.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

PROMPTS = [
    "Reply with exactly one short sentence about the weather.",
    "List three uses for a paperclip, one per line.",
    "What is 17 * 23? Answer with the number only.",
    "Summarise in one sentence: a pump filter was replaced on 3 December.",
    "Say OK.",
]


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def measure_provider(base_url: str, model: str, runs: int, timeout: float) -> dict:
    from jarvis.provider import ModelMessage, ModelRequest, OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(base_url=base_url, model=model, timeout=timeout)
    latencies: list[float] = []
    tokens: list[int] = []
    answers: list[dict] = []
    failures: list[dict] = []
    for i in range(runs):
        prompt = PROMPTS[i % len(PROMPTS)]
        request = ModelRequest(system="You are a terse assistant.", messages=(ModelMessage("user", prompt),),
                               max_output_tokens=200, temperature=0.2)
        started = time.perf_counter()
        try:
            response = provider.generate(request)
            elapsed = (time.perf_counter() - started) * 1000
            latencies.append(elapsed)
            usage = response.usage or {}
            completion_tokens = int(usage.get("completion_tokens") or 0)
            if completion_tokens:
                tokens.append(completion_tokens)
            answers.append({"prompt": prompt, "chars": len(response.text), "text": response.text[:300],
                            "latency_ms": round(elapsed, 1), "completion_tokens": completion_tokens,
                            "provider_latency_ms": response.latency_ms,
                            "finish_reason": response.finish_reason})
        except Exception as exc:                        # noqa: BLE001 - record, do not hide
            failures.append({"prompt": prompt, "error": f"{type(exc).__name__}: {exc}"})
    tokens_per_second = None
    if tokens and latencies:
        seconds = sum(latencies) / 1000.0
        tokens_per_second = round(sum(tokens) / seconds, 2) if seconds else None
    return {
        "mode": "provider",
        "base_url": base_url,
        "model": model,
        "runs": runs,
        "succeeded": len(answers),
        "failed": len(failures),
        "latency_ms": {
            "first": round(latencies[0], 1) if latencies else None,
            "median": round(statistics.median(latencies), 1) if latencies else None,
            "p95": round(_percentile(latencies, 0.95), 1) if latencies else None,
            "max": round(max(latencies), 1) if latencies else None,
        },
        "completion_tokens": sum(tokens) if tokens else None,
        "tokens_per_second": tokens_per_second,
        "answers": answers,
        "failures": failures,
    }


def measure_pipeline(home: str, runs: int) -> dict:
    """End-to-end: the real CLI cycle, with whatever provider the environment configures."""
    results = []
    failures = []
    for i in range(runs):
        prompt = PROMPTS[i % len(PROMPTS)]
        started = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "jarvis", "ask", prompt], capture_output=True,
                              text=True, timeout=300,
                              env={**__import__("os").environ, "JARVIS_HOME": home, "PYTHONUTF8": "1"})
        elapsed = (time.perf_counter() - started) * 1000
        payload = None
        try:
            payload = json.loads(proc.stdout[proc.stdout.index("{"):])
        except Exception:                               # noqa: BLE001
            pass
        if proc.returncode != 0 or payload is None:
            failures.append({"prompt": prompt, "returncode": proc.returncode,
                             "stderr": proc.stderr[-400:]})
            continue
        provider = payload.get("provider") or {}
        results.append({
            "prompt": prompt,
            "latency_ms": round(elapsed, 1),
            "provider_outcome": provider.get("outcome"),
            "provider_latency_ms": provider.get("latency_ms"),
            "answer_chars": len(payload.get("answer") or ""),
            "status": payload.get("status"),
        })
    latencies = [r["latency_ms"] for r in results]
    return {
        "mode": "pipeline",
        "runs": runs,
        "succeeded": len(results),
        "failed": len(failures),
        "latency_ms": {
            "median": round(statistics.median(latencies), 1) if latencies else None,
            "p95": round(_percentile(latencies, 0.95), 1) if latencies else None,
            "max": round(max(latencies), 1) if latencies else None,
        },
        "results": results,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure a local model through JARVIS.")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1",
                        help="OpenAI-compatible base URL (default: Ollama)")
    parser.add_argument("--model", required=True, help="model name as the server reports it")
    parser.add_argument("--runs", type=int, default=5, help="number of requests (default 5)")
    parser.add_argument("--timeout", type=float, default=120.0, help="per-request timeout in seconds")
    parser.add_argument("--home", help="JARVIS home for --pipeline (default: %JARVIS_HOME% or ~/.jarvis)")
    parser.add_argument("--pipeline", action="store_true", help="also measure the full jarvis ask cycle")
    parser.add_argument("--out", default="model-bench.json", help="where to write the JSON result")
    args = parser.parse_args(argv)

    report: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "host_platform": sys.platform, "python": sys.version.split()[0]}
    say = lambda m: print(m, flush=True)            # noqa: E731
    say(f"measuring {args.model} at {args.base_url} ({args.runs} runs)")
    report["provider"] = measure_provider(args.base_url, args.model, args.runs, args.timeout)
    say(f"  provider: {report['provider']['succeeded']} ok / {report['provider']['failed']} failed, "
        f"median {report['provider']['latency_ms']['median']} ms, "
        f"{report['provider']['tokens_per_second']} tok/s")
    if args.pipeline:
        import os

        home = args.home or os.environ.get("JARVIS_HOME") or str(Path.home() / ".jarvis")
        report["pipeline_home"] = home
        report["pipeline"] = measure_pipeline(home, args.runs)
        say(f"  pipeline: {report['pipeline']['succeeded']} ok / {report['pipeline']['failed']} failed, "
            f"median {report['pipeline']['latency_ms']['median']} ms")
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    say(f"written to {args.out}")
    say("label: REAL if the server really served a model; SIMULATED if you pointed it at a stub.")
    return 0 if report["provider"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
