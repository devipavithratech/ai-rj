#!/usr/bin/env python3
"""Streaming ASR benchmark (ENG-081 / ENG-104): faster-whisper through realtime.asr.FasterWhisperASR.

Test speech is synthesised with edge-tts (EN + TA, two voices each), converted to 16 kHz mono PCM and
optionally mixed with noise at a given SNR. Each utterance is fed to `FasterWhisperASR.stream()` in
REAL TIME (20 ms frames on a wall-clock schedule, 0.4 s lead-in, 1.2 s trailing silence), exactly like a
caller's audio, and the bench records against the ground-truth speech end (known from the audio):

  first_partial_ms   speech onset -> first partial transcript
  final_ms           true end of speech -> final transcript (VAD hangover + remaining decode)
  WER (EN) / CER (EN + TA) of the final vs the reference text
  decode ms per kind (partial / spec_final / final) and the real-time factor

  python tools/asr_bench.py --models tiny,base,small --noise clean,snr10 --out docs/reports/asr_bench_2026-10-09
Needs: pip install faster-whisper edge-tts; ffmpeg; internet once (edge-tts, model download).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import platform
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from realtime.asr import FasterWhisperASR, load_whisper, make_vad  # noqa: E402
from realtime.audio import CALLER_FORMAT  # noqa: E402

FMT = CALLER_FORMAT
FRAME_MS = 20
CORPUS = {
    "en": (["en-IN-NeerjaNeural", "en-IN-PrabhatNeural"], [
        "Hi, this is Priya from Adyar. Can you play something for my mother?",
        "Hello, I'm Ravi. What a lovely evening, the rain just stopped here.",
        "Hey, this is Kavya, I have my exam tomorrow, wish me luck!",
        "Hi, I'm Arun calling from Coimbatore, love the show.",
        "Hello, this is Meena. Can you say hello to my friends at work?",
        "Please dedicate the next song to my brother, he just got a new job.",
        "Good morning! I listen to you every day on my way to the office.",
        "Can you play an old melody tonight? My parents are celebrating their anniversary.",
        "The traffic on the bridge is terrible, so thank you for the music.",
        "I just wanted to say the morning show makes my day better.",
        "Is it going to rain again this evening in Chennai?",
        "My daughter is learning to sing, she loves your station.",
    ]),
    "ta": (["ta-IN-PallaviNeural", "ta-IN-ValluvarNeural"], [
        "வணக்கம், நான் சென்னையிலிருந்து பிரியா பேசுகிறேன்.",
        "என் அம்மாவுக்கு ஒரு பாடல் போடுங்கள்.",
        "இன்று மாலை மழை பெய்யுமா?",
        "உங்கள் நிகழ்ச்சி எனக்கு மிகவும் பிடிக்கும்.",
        "நாளை எனக்கு தேர்வு இருக்கிறது, வாழ்த்துங்கள்.",
        "என் நண்பர்களுக்கு வணக்கம் சொல்லுங்கள்.",
        "காலையில் அலுவலகம் போகும் போது உங்களைக் கேட்கிறேன்.",
        "என் தம்பிக்கு புதிய வேலை கிடைத்தது.",
        "ஒரு பழைய பாடல் போட முடியுமா?",
        "போக்குவரத்து நெரிசலில் உங்கள் இசை தான் துணை.",
        "என் மகள் பாட்டு கற்றுக்கொள்கிறாள்.",
        "இன்று காலை நிகழ்ச்சி மிகவும் அருமையாக இருந்தது.",
    ]),
}


# --------------------------------------------------------------------------- #
# corpus
# --------------------------------------------------------------------------- #

async def _tts(text: str, voice: str, mp3: Path) -> None:
    import edge_tts
    await edge_tts.Communicate(text, voice).save(str(mp3))


def synth_corpus(work: Path, langs=("en", "ta")) -> list[dict]:
    """[{id, lang, voice, text, pcm_path}] - cached in `work`."""
    work.mkdir(parents=True, exist_ok=True)
    items = []
    for lang in langs:
        voices, texts = CORPUS[lang]
        for i, text in enumerate(texts):
            voice = voices[i % len(voices)]
            uid = f"{lang}{i:02d}"
            pcm = work / f"{uid}.pcm"
            if not pcm.exists():
                mp3 = work / f"{uid}.mp3"
                asyncio.run(_tts(text, voice, mp3))
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(mp3), "-ac", "1", "-ar",
                                str(FMT.sample_rate), "-f", "s16le", str(pcm)], check=True)
            items.append({"id": uid, "lang": lang, "voice": voice, "text": text, "pcm_path": str(pcm)})
    return items


def trim_silence(pcm, thresh: float = 0.01):
    """Ground-truth speech span of a clean TTS clip: first/last sample above `thresh` (float)."""
    import numpy as np
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    idx = np.flatnonzero(np.abs(x) > thresh)
    return x[idx[0]: idx[-1] + 1] if len(idx) else x


def build_signal(speech, noise: str, seed: int, lead_s: float = 0.4, tail_s: float = 1.2):
    """lead silence + speech + tail silence (+ noise at SNR over the whole signal). Returns (pcm bytes,
    speech_start_s, speech_end_s)."""
    import numpy as np
    sr = FMT.sample_rate
    sig = np.concatenate([np.zeros(int(lead_s * sr), np.float32), speech, np.zeros(int(tail_s * sr), np.float32)])
    if noise != "clean":
        snr = float(noise.replace("snr", ""))
        rng = np.random.default_rng(seed)
        white = rng.standard_normal(len(sig)).astype(np.float32)
        brown = np.cumsum(white)                      # mix of white + low-frequency "street" rumble
        brown = (brown - np.convolve(brown, np.ones(400) / 400, mode="same")).astype(np.float32)
        n = white / white.std() + brown / (brown.std() + 1e-9)
        p_speech = float(np.mean(speech ** 2))
        n *= np.sqrt(p_speech / (10 ** (snr / 10)) / float(np.mean(n ** 2)))
        sig = sig + n
    sig = np.clip(sig, -1, 1)
    pcm = (sig * 32767).astype(np.int16).tobytes()
    return pcm, lead_s, lead_s + len(speech) / sr


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).casefold()
    s = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch.isspace()) else " " for ch in s)
    return re.sub(r"\s+", " ", s).strip()


def _edits(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> float:
    r, h = _norm(ref).split(), _norm(hyp).split()
    return _edits(r, h) / max(1, len(r))


def cer(ref: str, hyp: str) -> float:
    r, h = list(_norm(ref).replace(" ", "")), list(_norm(hyp).replace(" ", ""))
    return _edits(r, h) / max(1, len(r))


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


# --------------------------------------------------------------------------- #
# one utterance in real time
# --------------------------------------------------------------------------- #

async def run_utterance(asr: FasterWhisperASR, pcm: bytes, start_s: float, end_s: float) -> dict:
    fb = FMT.frame_bytes(FRAME_MS)
    t0 = [0.0]

    async def frames():
        t0[0] = time.perf_counter()
        for k, i in enumerate(range(0, len(pcm) - fb + 1, fb)):
            due = t0[0] + (k + 1) * FRAME_MS / 1000          # a frame is available once it has been spoken
            delay = due - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            yield pcm[i:i + fb]

    asr.vad.reset()
    n_dec = len(asr.decodes)
    partials, final, final_at, first_partial_at = [], "", None, None
    async for t in asr.stream(frames()):
        now = time.perf_counter()
        if t.is_final:
            final, final_at = (final + " " + t.text).strip(), final_at or now
        else:
            partials.append(t.text)
            first_partial_at = first_partial_at or now
    speech_start, speech_end = t0[0] + start_s, t0[0] + end_s
    return {"final": final, "n_partials": len(partials),
            "first_partial_ms": round((first_partial_at - speech_start) * 1000, 1) if first_partial_at else None,
            "final_ms": round((final_at - speech_end) * 1000, 1) if final_at else None,
            "decodes": asr.decodes[n_dec:]}


def bench(models, noises, items, *, hangover_ms: float, spec_ms: float, partial_every_s: float,
          threads: int, vad_kind: str) -> list[dict]:
    rows = []
    import numpy as np  # noqa: F401
    for size in models:
        t = time.perf_counter()
        model = load_whisper(size, "cpu", "int8", threads)
        load_s = round(time.perf_counter() - t, 2)
        for noise in noises:
            for k, it in enumerate(items):
                speech = trim_silence(Path(it["pcm_path"]).read_bytes())
                pcm, s0, s1 = build_signal(speech, noise, seed=k)
                asr = FasterWhisperASR(size, model=model, language=it["lang"], partial_every_s=partial_every_s,
                                       spec_ms=spec_ms, vad=make_vad(vad_kind, hangover_ms=hangover_ms))
                r = asyncio.run(run_utterance(asr, pcm, s0, s1))
                row = {"model": size, "noise": noise, "id": it["id"], "lang": it["lang"], "voice": it["voice"],
                       "ref": it["text"], **r, "speech_s": round(s1 - s0, 2), "model_load_s": load_s,
                       "wer": round(wer(it["text"], r["final"]), 3), "cer": round(cer(it["text"], r["final"]), 3)}
                rows.append(row)
                print(f"{size:6} {noise:6} {it['id']} final {row['final_ms']} ms  wer {row['wer']:.2f} "
                      f"cer {row['cer']:.2f}  {r['final'][:60]!r}", flush=True)
    return rows


def summarize(rows: list[dict]) -> list[dict]:
    out = []
    keys = dict.fromkeys((r["model"], r["noise"], r["lang"]) for r in rows)
    for m, n, lang in keys:
        rs = [r for r in rows if (r["model"], r["noise"], r["lang"]) == (m, n, lang)]
        dec = [d for r in rs for d in r["decodes"]]
        rtf = [d["ms"] / 1000 / d["audio_s"] for d in dec if d["audio_s"]]
        tot_ref_w = sum(len(_norm(r["ref"]).split()) for r in rs)
        tot_ref_c = sum(len(_norm(r["ref"]).replace(" ", "")) for r in rs)
        out.append({
            "model": m, "noise": n, "lang": lang, "n": len(rs), "missed": sum(not r["final"] for r in rs),
            "wer": round(sum(r["wer"] * len(_norm(r["ref"]).split()) for r in rs) / max(1, tot_ref_w), 3),
            "cer": round(sum(r["cer"] * len(_norm(r["ref"]).replace(" ", "")) for r in rs) / max(1, tot_ref_c), 3),
            "final_p50_ms": pct([r["final_ms"] for r in rs], 50), "final_p95_ms": pct([r["final_ms"] for r in rs], 95),
            "first_partial_p50_ms": pct([r["first_partial_ms"] for r in rs], 50),
            "first_partial_p95_ms": pct([r["first_partial_ms"] for r in rs], 95),
            "decode_final_p50_ms": pct([d["ms"] for d in dec if d["kind"] != "partial"], 50),
            "spec_hit_rate": round(sum(any(d["kind"] == "spec_final" for d in r["decodes"])
                                       and not any(d["kind"] == "final" for d in r["decodes"]) for r in rs) / len(rs), 2),
            "rtf_p50": round(pct(rtf, 50) or 0, 3), "model_load_s": rs[0]["model_load_s"],
        })
    return out


def markdown(rep: dict) -> str:
    cols = ["model", "noise", "lang", "n", "missed", "wer", "cer", "first_partial_p50_ms", "first_partial_p95_ms",
            "final_p50_ms", "final_p95_ms", "decode_final_p50_ms", "spec_hit_rate", "rtf_p50", "model_load_s"]
    lines = [f"# Streaming ASR benchmark (faster-whisper, CPU int8)", "",
             f"Generated {rep['generated']} on `{rep['host']}` ({rep['cpu']}), Python {rep['python']}, "
             f"faster-whisper {rep['faster_whisper']}, ctranslate2 {rep['ctranslate2']}.", "",
             f"Settings: VAD `{rep['settings']['vad']}`, hangover {rep['settings']['hangover_ms']} ms, speculative "
             f"final after {rep['settings']['spec_ms']} ms of silence, partial every {rep['settings']['partial_every_s']} s, "
             f"beam 1, language given per utterance, audio fed in real time (20 ms frames).", "",
             "final_ms = TRUE end of speech (from the audio) -> final transcript, i.e. VAD hangover + the decode "
             "time not hidden by the speculative decode. WER/CER are corpus-level (word/char weighted).", "",
             "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for s in rep["summary"]:
        lines.append("| " + " | ".join(str(s[c]) for c in cols) + " |")
    lines += ["", "## Worst transcripts per model (by CER)", ""]
    for m in dict.fromkeys(r["model"] for r in rep["rows"]):
        rs = sorted((r for r in rep["rows"] if r["model"] == m), key=lambda r: -r["cer"])[:4]
        for r in rs:
            lines.append(f"- `{m}` {r['noise']} {r['id']} CER {r['cer']}: ref \"{r['ref']}\" -> \"{r['final']}\"")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="tiny,base,small")
    ap.add_argument("--noise", default="clean,snr10", help="clean and/or snrNN (white + rumble noise)")
    ap.add_argument("--langs", default="en,ta")
    ap.add_argument("-n", type=int, default=0, help="utterances per language (0 = all 12)")
    ap.add_argument("--hangover-ms", type=float, default=300)
    ap.add_argument("--spec-ms", type=float, default=120)
    ap.add_argument("--partial-every", type=float, default=0.6)
    ap.add_argument("--threads", type=int, default=int(os.environ.get("RJ_ASR_THREADS", "0")))
    ap.add_argument("--vad", default="silero")
    ap.add_argument("--work", type=Path, default=Path.home() / ".cache" / "ai-rj" / "asr_bench")
    ap.add_argument("--out", help="write <out>.json and <out>.md")
    a = ap.parse_args(argv)
    items = synth_corpus(a.work, [l.strip() for l in a.langs.split(",")])
    if a.n:
        items = [it for lang in a.langs.split(",") for it in [x for x in items if x["lang"] == lang.strip()][:a.n]]
    rows = bench([m.strip() for m in a.models.split(",")], [n.strip() for n in a.noise.split(",")], items,
                 hangover_ms=a.hangover_ms, spec_ms=a.spec_ms, partial_every_s=a.partial_every, threads=a.threads,
                 vad_kind=a.vad)
    import ctranslate2
    import faster_whisper
    rep = {"generated": dt.datetime.now().isoformat(timespec="seconds"), "host": platform.node(),
           "cpu": platform.processor(), "python": platform.python_version(),
           "faster_whisper": faster_whisper.__version__, "ctranslate2": ctranslate2.__version__,
           "settings": {"vad": a.vad, "hangover_ms": a.hangover_ms, "spec_ms": a.spec_ms,
                        "partial_every_s": a.partial_every, "threads": a.threads},
           "summary": summarize(rows), "rows": rows}
    md = markdown(rep)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out + ".json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
        Path(a.out + ".md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
