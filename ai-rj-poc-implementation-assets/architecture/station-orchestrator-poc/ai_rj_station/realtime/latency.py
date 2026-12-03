"""Latency budget measurement for live calls (ENG-089).

Per turn the session marks (perf_counter seconds):
  speech_end -> asr_final -> llm_first_token -> first_chunk -> tts_first_audio -> playout
and the report gives p50/p95 per stage and for voice-to-voice (speech_end -> playout) against the
budget table in engineering_task.md §4.10 (ASR 200-500 ms, LLM TTFT 300-700 ms, TTS first chunk
200-400 ms). VAD end-of-speech hangover (200-400 ms) happens before `speech_end` is known to the
ASR adapter, so it is added from config, not measured.

Run the simulation:  python -m realtime.latency --turns 30   (from <POC>; fakes with realistic delays)

Real vendors (ENG-083 / ENG-082 / ENG-089):
  python -m realtime.latency --tts-bench --real --tts edge-keepalive --llm ollama:llama3.2:1b \
         --turns 10 --out docs/reports/latency_real
  --tts-bench   time-to-first-audio per sentence (EN + TA) for each TTS variant: edge-cold (new
                websocket per sentence), edge-keepalive (one socket per call), synth-then-chunk (the
                router's full-synthesis fallback).
  --real        CallSession end to end with the real streaming LLM (template | ollama[:model] |
                anthropic) and real streaming TTS. ASR has no vendor here: its delay is SIMULATED
                (--asr-ms) and labelled so in the report.
Every report records exactly what ran ("vendors").
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections import defaultdict

STAGES = [("asr", "speech_end", "asr_final"), ("llm_ttft", "asr_final", "llm_first_token"),
          ("chunker", "llm_first_token", "first_chunk"), ("tts_first_audio", "first_chunk", "tts_first_audio"),
          ("playout", "tts_first_audio", "playout"), ("voice_to_voice", "speech_end", "playout")]

DEFAULT_BUDGET_MS = {"asr": 500, "llm_ttft": 700, "chunker": 300, "tts_first_audio": 400, "playout": 100,
                     "voice_to_voice": 1500}


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank-with-interpolation percentile (p in 0..100)."""
    if not values:
        return float("nan")
    xs = sorted(values)
    k = (len(xs) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


class LatencyTracker:
    def __init__(self, clock=None):
        import time
        self.clock = clock or time.perf_counter
        self.turns: dict[str, dict[str, float]] = defaultdict(dict)

    def mark(self, turn: str, event: str, t: float | None = None) -> None:
        """First mark wins: later chunks of the same turn do not move 'first_*' events."""
        self.turns[turn].setdefault(event, self.clock() if t is None else t)

    def durations(self) -> dict[str, list[float]]:
        out: dict[str, list[float]] = defaultdict(list)
        for marks in self.turns.values():
            for stage, a, b in STAGES:
                if a in marks and b in marks:
                    out[stage].append((marks[b] - marks[a]) * 1000)
        return out

    def report(self, budget_ms: dict | None = None, vad_hangover_ms: float = 0.0) -> dict:
        budget = {**DEFAULT_BUDGET_MS, **(budget_ms or {})}
        d = self.durations()
        if vad_hangover_ms and d.get("voice_to_voice"):
            d["voice_to_voice"] = [x + vad_hangover_ms for x in d["voice_to_voice"]]
        stages = {}
        for stage, _, _ in STAGES:
            xs = d.get(stage, [])
            p50, p95 = percentile(xs, 50), percentile(xs, 95)
            stages[stage] = {"n": len(xs), "p50_ms": round(p50, 1), "p95_ms": round(p95, 1),
                             "budget_ms": budget.get(stage),
                             "within_budget": bool(xs) and budget.get(stage) is not None and p95 <= budget[stage]}
        v2v = stages["voice_to_voice"]
        return {"turns": len(self.turns), "stages": stages, "vad_hangover_ms": vad_hangover_ms,
                "pass": bool(v2v["n"]) and v2v["within_budget"]}


def format_report(rep: dict) -> str:
    lines = [f"{'stage':<16}{'n':>4}{'p50 ms':>10}{'p95 ms':>10}{'budget':>9}  ok"]
    for name, s in rep["stages"].items():
        lines.append(f"{name:<16}{s['n']:>4}{s['p50_ms']:>10}{s['p95_ms']:>10}{str(s['budget_ms']):>9}  "
                     f"{'yes' if s['within_budget'] else 'NO'}")
    lines.append(f"voice-to-voice p95 within budget: {'PASS' if rep['pass'] else 'FAIL'}"
                 + (f" (incl. {rep['vad_hangover_ms']:.0f} ms VAD hangover)" if rep["vad_hangover_ms"] else ""))
    return "\n".join(lines)


async def simulate(turns: int = 20, *, asr_s: float = 0.25, ttft_s: float = 0.45, token_s: float = 0.03,
                   tts_first_s: float = 0.25, jitter: float = 0.3, seed: int = 1) -> LatencyTracker:
    """Run CallSession end to end with fakes that sleep for the given (jittered) stage delays."""
    from .fakes import FakeASR, FakeStreamingLLM, FakeStreamingTTS, ListSink, caller_frames
    from .session import CallSession, SessionConfig
    import random
    rng = random.Random(seed)
    j = lambda x: max(0.0, x * (1 + rng.uniform(-jitter, jitter)))
    script = [(10 * (i + 1), f"Hi, this is caller turn {i}. How are you today?") for i in range(turns)]
    tracker = LatencyTracker()
    asr = FakeASR(script, asr_delay_s=asr_s, jitter_fn=j)
    llm = FakeStreamingLLM(ttft_s=ttft_s, token_delay_s=token_s, jitter_fn=j)
    tts = FakeStreamingTTS(first_audio_s=tts_first_s, jitter_fn=j)
    session = CallSession(asr, llm, tts, ListSink(), latency=tracker,
                          config=SessionConfig(barge_in=False, wait_for_reply=True))
    await session.run(caller_frames(10 * turns + 5))
    return tracker


# --------------------------------------------------------------------------- #
# Real-vendor measurement
# --------------------------------------------------------------------------- #

BENCH_SENTENCES = {
    "en": ("en-IN-NeerjaNeural", ["Thanks for calling in, Priya!", "Lovely to have you on the show tonight.",
                                  "That one is coming right up after the break.",
                                  "Stay tuned, stay sunny, and keep those requests coming.",
                                  "It's a warm evening in Chennai, so let's keep it easy."]),
    "ta": ("ta-IN-PallaviNeural", ["வணக்கம் பிரியா!", "நிகழ்ச்சிக்கு அழைத்ததற்கு மிக்க நன்றி.",
                                   "உங்கள் பாடல் அடுத்ததாக வருகிறது.", "இன்று மாலை சென்னையில் இதமான வானிலை.",
                                   "தொடர்ந்து கேளுங்கள், இசை நிற்காது."]),
}


def _make_tts(variant: str, voice: str):
    from .tts_stream import EdgeStreamingTTS, make_engine_stream
    if variant == "edge-cold":
        return EdgeStreamingTTS(voice)
    if variant == "edge-keepalive":
        return EdgeStreamingTTS(voice, keep_alive=True)
    if variant == "synth-then-chunk":
        from ._compat import ensure_orchestrator_path
        ensure_orchestrator_path()
        from tts.base import VoiceProfile
        return make_engine_stream("edge", VoiceProfile(id="bench", provider="edge", voice=voice,
                                                      language=voice[:5], fallback=[]))
    raise ValueError(f"unknown TTS variant {variant!r}")


async def time_first_audio(tts, text: str, clock=None) -> dict:
    """Milliseconds from calling tts.stream(text) to the first PCM frame, and to the last one."""
    import time
    clock = clock or time.perf_counter
    t0, first, nbytes = clock(), None, 0
    async for frame in tts.stream(text):
        if first is None:
            first = clock()
        nbytes += len(frame)
    end = clock()
    fmt = getattr(tts, "fmt", None)
    return {"first_audio_ms": round((first - t0) * 1000, 1) if first is not None else None,
            "total_ms": round((end - t0) * 1000, 1),
            "audio_s": round(fmt.seconds(nbytes), 2) if fmt is not None else None}


async def tts_bench(variants=("edge-cold", "edge-keepalive", "synth-then-chunk"), langs=("en", "ta"),
                    repeats: int = 2, budget_ms: float = 400, make_tts=_make_tts, sentences=None) -> dict:
    """Per variant x language: p50/p95 time-to-first-audio over len(sentences) x repeats utterances.
    edge-keepalive is warmed (socket opened) before timing, as a live call would do on connect."""
    sentences = sentences or BENCH_SENTENCES
    out = {"budget_ms": budget_ms, "variants": {}}
    for variant in variants:
        per_lang = {}
        for lang in langs:
            voice, texts = sentences[lang]
            tts = make_tts(variant, voice)
            rows, errors = [], []
            try:
                if hasattr(tts, "warm"):
                    await tts.warm()
                for _ in range(repeats):
                    for text in texts:
                        try:
                            rows.append({"text": text, **await time_first_audio(tts, text)})
                        except Exception as e:
                            errors.append(f"{type(e).__name__}: {e}")
            finally:
                if hasattr(tts, "aclose"):
                    await tts.aclose()
            xs = [r["first_audio_ms"] for r in rows if r["first_audio_ms"] is not None]
            totals = [r["total_ms"] for r in rows]
            per_lang[lang] = {"voice": voice, "n": len(xs), "errors": errors[:5], "n_errors": len(errors),
                              "first_audio_p50_ms": round(percentile(xs, 50), 1) if xs else None,
                              "first_audio_p95_ms": round(percentile(xs, 95), 1) if xs else None,
                              "total_p50_ms": round(percentile(totals, 50), 1) if totals else None,
                              "within_budget": bool(xs) and percentile(xs, 95) <= budget_ms, "rows": rows}
        out["variants"][variant] = per_lang
    return out


CALLERS = ["Hi, this is Priya from Adyar. Can you play something for my mother?",
           "Hello, I'm Ravi. What a lovely evening, the rain just stopped here.",
           "Hey, this is Kavya, I have my exam tomorrow, wish me luck!",
           "Hi, I'm Arun calling from Coimbatore, love the show.",
           "Hello, this is Meena. Can you say hello to my friends at work?"]


async def measure_real(turns: int = 10, *, llm="template", tts="edge-keepalive", voice="en-IN-NeerjaNeural",
                       asr_s: float = 0.25, language: str = "English", llm_obj=None, tts_obj=None) -> tuple:
    """CallSession end to end with real streaming LLM + TTS (ASR simulated). Returns (tracker, vendors)."""
    from .fakes import FakeASR, ListSink, caller_frames
    from .llm_stream import make_streaming_llm
    from .session import CallSession, SessionConfig
    script = [(10 * (i + 1), CALLERS[i % len(CALLERS)]) for i in range(turns)]
    llm_obj = llm_obj or make_streaming_llm(llm)
    tts_obj = tts_obj or _make_tts(tts, voice)
    if hasattr(llm_obj, "warm"):
        await llm_obj.warm()
    if hasattr(tts_obj, "warm"):
        await tts_obj.warm()
    tracker = LatencyTracker()
    session = CallSession(FakeASR(script, asr_delay_s=asr_s), llm_obj, tts_obj, ListSink(), latency=tracker,
                          config=SessionConfig(barge_in=False, wait_for_reply=True, language=language))
    try:
        await session.run(caller_frames(10 * turns + 5))
    finally:
        if hasattr(tts_obj, "aclose"):
            await tts_obj.aclose()
    vendors = {"asr": f"SIMULATED ({asr_s * 1000:.0f} ms fixed delay, no ASR vendor)",
               "llm": getattr(llm_obj, "name", str(llm)), "tts": getattr(tts_obj, "name", str(tts)),
               "llm_model": getattr(llm_obj, "model", None), "replies": session.spoken[:12]}
    return tracker, vendors


def bench_markdown(rep: dict) -> str:
    lines = []
    if rep.get("tts_bench"):
        b = rep["tts_bench"]
        lines += ["## TTS time-to-first-audio (ENG-083)", "",
                  f"Budget: p95 < {b['budget_ms']:.0f} ms. Each row = sentences x repeats real requests.", "",
                  "| variant | lang | voice | n | first audio p50 ms | p95 ms | full utterance p50 ms | within budget |",
                  "|---|---|---|---:|---:|---:|---:|---|"]
        for v, langs in b["variants"].items():
            for lang, r in langs.items():
                lines.append(f"| {v} | {lang} | {r['voice']} | {r['n']} | {r['first_audio_p50_ms']} | "
                             f"{r['first_audio_p95_ms']} | {r['total_p50_ms']} | {'yes' if r['within_budget'] else 'NO'}"
                             + (f" ({r['n_errors']} errors)" if r["n_errors"] else "") + " |")
        lines.append("")
    if rep.get("session"):
        s = rep["session"]
        lines += ["## Call session end to end (ENG-082 / ENG-089)", "", "Vendors that actually ran:", ""]
        lines += [f"- {k}: `{v}`" for k, v in s["vendors"].items() if k != "replies"]
        lines += ["", "```", format_report(s["report"]), "```", "", "Sample replies:", ""]
        lines += [f"> {t}" for t in s["vendors"].get("replies", [])[:6]]
        lines.append("")
    return "\n".join(lines)


def run_real(a) -> int:
    import datetime as _dt
    import platform
    rep = {"generated": _dt.datetime.now().isoformat(timespec="seconds"), "host": platform.node(),
           "python": platform.python_version()}
    ok = True
    if a.tts_bench:
        rep["tts_bench"] = asyncio.run(tts_bench(repeats=a.bench_repeats))
    if a.real:
        tracker, vendors = asyncio.run(measure_real(a.turns, llm=a.llm, tts=a.tts, asr_s=a.asr_ms / 1000))
        r = tracker.report({"voice_to_voice": a.budget_ms}, vad_hangover_ms=a.vad_ms)
        rep["session"] = {"vendors": vendors, "report": r}
        ok = r["pass"]
    md = (f"# Live latency, real vendors\n\nGenerated {rep['generated']} on `{rep['host']}` "
          f"(Python {rep['python']}).\n\n" + bench_markdown(rep))
    if a.out:
        from pathlib import Path
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        Path(str(out) + ".json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        Path(str(out) + ".md").write_text(md, encoding="utf-8")
    print(json.dumps(rep, indent=2, ensure_ascii=False) if a.json else md)
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Live-call latency budget report (ENG-089): simulated or real vendors")
    ap.add_argument("--turns", type=int, default=20)
    ap.add_argument("--asr-ms", type=float, default=250)
    ap.add_argument("--ttft-ms", type=float, default=450)
    ap.add_argument("--tts-ms", type=float, default=250)
    ap.add_argument("--vad-ms", type=float, default=300, help="VAD end-of-speech hangover added to voice-to-voice")
    ap.add_argument("--budget-ms", type=float, default=1500, help="voice-to-voice p95 budget")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--real", action="store_true", help="real streaming LLM + TTS through CallSession")
    ap.add_argument("--llm", default="template", help="--real: template | ollama[:model] | anthropic")
    ap.add_argument("--tts", default="edge-keepalive", help="--real: edge-keepalive | edge-cold | synth-then-chunk")
    ap.add_argument("--tts-bench", action="store_true", help="time-to-first-audio benchmark, EN + TA")
    ap.add_argument("--bench-repeats", type=int, default=2)
    ap.add_argument("--out", help="write <out>.json and <out>.md")
    a = ap.parse_args(argv)
    if a.real or a.tts_bench:
        return run_real(a)
    tracker = asyncio.run(simulate(a.turns, asr_s=a.asr_ms / 1000, ttft_s=a.ttft_ms / 1000,
                                   tts_first_s=a.tts_ms / 1000))
    rep = tracker.report({"voice_to_voice": a.budget_ms}, vad_hangover_ms=a.vad_ms)
    print(json.dumps(rep, indent=2) if a.json else format_report(rep))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
