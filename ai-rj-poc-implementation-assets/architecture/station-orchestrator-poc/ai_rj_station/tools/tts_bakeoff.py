#!/usr/bin/env python3
"""TTS bake-off harness (ENG-013): the same scripts x every engine/voice, blind listening sheet.

  python tools/tts_bakeoff.py tools/templates/tts_bakeoff.example.yaml --out bakeoff/2026-10
  python tools/tts_bakeoff.py --score bakeoff/2026-10/ratings_filled.csv --key bakeoff/2026-10/answer_key.csv

Config (YAML):
  scripts: [{id, text, language?}]            # ENG-013 asks for 20 scripts
  voices:  [{id, provider, voice, language, rate?, pitch_st?, style?}]   # tts.base.VoiceProfile fields
  seed: 7                                      # randomises clip ids / sheet order

Synthesis per voice: provider "synthetic" = built-in tone generator (pipeline test only, never a
candidate); otherwise Agent C's tts.router (forced to that provider, no fallback chain, so a
failure is recorded instead of silently using another engine); if the tts package is missing,
rj_poc.synthesize for edge/espeak.

Outputs in --out:
  clips/<clip_id>.wav     44.1 kHz mono, named by random id only
  listening_sheet.csv     clip_id, script text, empty 1-5 columns: naturalness, warmth,
                          pronunciation, stamina, comments  (give to 10+ listeners)
  answer_key.csv          clip_id -> voice/provider/script (keep away from raters)
  metrics.csv             per clip: duration_s, words, wpm, synth_s, rtf, engine_used, error
  summary.csv             per voice: success rate, mean wpm, mean/max RTF
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import tempfile
import time
import wave
from pathlib import Path

from _common import mean, read_csv, use_orchestrator, write_csv

RATING_COLS = ["naturalness (1-5)", "warmth (1-5)", "pronunciation (1-5)", "stamina (1-5)"]


def load_config(path: Path) -> dict:
    import yaml
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not cfg.get("scripts") or not cfg.get("voices"):
        raise ValueError("config needs non-empty 'scripts' and 'voices'")
    ids = [v["id"] for v in cfg["voices"]]
    if len(ids) != len(set(ids)):
        raise ValueError("voice ids must be unique")
    return cfg


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / w.getframerate()
    except wave.Error:
        use_orchestrator()
        import rj_poc as rj
        return rj.duration_s(path)


def synth_synthetic(text: str, out_wav: Path, wpm: float = 150) -> Path:
    """Deterministic stand-in: a soft tone whose length follows the word count."""
    import numpy as np
    use_orchestrator()
    import rj_poc as rj
    secs = max(0.5, rj.wc(text) / wpm * 60)
    t = np.arange(int(secs * rj.SR)) / rj.SR
    x = (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rj.SR)
        w.writeframes(x.tobytes())
    return out_wav


class Synth:
    """Resolves one voice config to a synth function; caches the router."""

    def __init__(self):
        self._router = None
        self._router_error = None

    def router(self):
        if self._router is None and self._router_error is None:
            try:
                use_orchestrator()
                from tts.router import make_router
                try:
                    self._router = make_router("auto", extra_fallback=())   # no silent engine substitution
                except TypeError:
                    self._router = make_router("auto")
            except Exception as e:
                self._router_error = e
        return self._router

    def __call__(self, voice: dict, text: str, out_wav: Path, work: Path) -> tuple[Path, str]:
        provider = voice.get("provider", "edge")
        if provider == "synthetic":
            return synth_synthetic(text, out_wav, float(voice.get("wpm", 150))), "synthetic"
        router = self.router()
        if router is not None:
            from tts.base import VoiceProfile
            prof = VoiceProfile.from_dict({**voice, "fallback": []})
            path, used = router.synthesize(text, prof, work, force=provider)
            shutil.copyfile(path, out_wav)
            return out_wav, used
        use_orchestrator()
        import rj_poc as rj
        if provider not in ("edge", "espeak"):
            raise RuntimeError(f"tts package unavailable ({self._router_error}); rj_poc only has edge/espeak")
        path, used = rj.synthesize(text, provider, voice.get("voice", ""), work)
        shutil.copyfile(path, out_wav)
        return out_wav, used


def run(cfg: dict, out: Path, synth=None) -> dict:
    use_orchestrator()
    import rj_poc as rj
    synth = synth or Synth()
    rng = random.Random(cfg.get("seed", 7))
    out.mkdir(parents=True, exist_ok=True)
    clips_dir = out / "clips"
    clips_dir.mkdir(exist_ok=True)
    jobs = [(v, s) for v in cfg["voices"] for s in cfg["scripts"]]
    ids = rng.sample(range(1000, 10000), len(jobs))
    metrics, key, sheet = [], [], []
    for (voice, script), num in zip(jobs, ids):
        clip_id = f"C{num}"
        dst = clips_dir / f"{clip_id}.wav"
        row = {"clip_id": clip_id, "voice_id": voice["id"], "provider": voice.get("provider", "edge"),
               "script_id": script["id"], "words": rj.wc(script["text"]), "error": ""}
        with tempfile.TemporaryDirectory() as tmp:
            t0 = time.perf_counter()
            try:
                _, used = synth(voice, script["text"], dst, Path(tmp))
                row["synth_s"] = round(time.perf_counter() - t0, 3)
                row["engine_used"] = used
                d = wav_duration(dst)
                row.update(duration_s=round(d, 2), wpm=round(row["words"] / d * 60, 1) if d else 0,
                           rtf=round(row["synth_s"] / d, 3) if d else None)
            except Exception as e:
                row.update(synth_s=round(time.perf_counter() - t0, 3), engine_used="", error=f"{type(e).__name__}: {e}"[:300])
                dst.unlink(missing_ok=True)
        metrics.append(row)
        if not row["error"]:
            key.append({k: row[k] for k in ("clip_id", "voice_id", "provider", "script_id", "engine_used")}
                       | {"voice": voice.get("voice", ""), "language": voice.get("language", "")})
            sheet.append({"clip_id": clip_id, "file": f"clips/{clip_id}.wav", "script_id": script["id"],
                          "script_text": script["text"], **{c: "" for c in RATING_COLS}, "comments": ""})
    rng.shuffle(sheet)
    summary = []
    for v in cfg["voices"]:
        rs = [m for m in metrics if m["voice_id"] == v["id"]]
        okr = [m for m in rs if not m["error"]]
        summary.append({"voice_id": v["id"], "provider": v.get("provider", "edge"), "clips": len(rs),
                        "ok": len(okr), "mean_wpm": round(mean(m["wpm"] for m in okr), 1) if okr else None,
                        "mean_rtf": round(mean(m["rtf"] for m in okr), 3) if okr else None,
                        "max_rtf": max((m["rtf"] for m in okr), default=None),
                        "fallback_used": sum(1 for m in okr if m["engine_used"] and v.get("provider", "edge") not in m["engine_used"]),
                        "first_error": next((m["error"] for m in rs if m["error"]), "")})
    write_csv(out / "metrics.csv", metrics, ["clip_id", "voice_id", "provider", "script_id", "words", "duration_s",
                                              "wpm", "synth_s", "rtf", "engine_used", "error"])
    write_csv(out / "answer_key.csv", key, ["clip_id", "voice_id", "provider", "voice", "language", "script_id",
                                             "engine_used"])
    write_csv(out / "listening_sheet.csv", sheet, ["clip_id", "file", "script_id", "script_text", *RATING_COLS,
                                                    "comments"])
    write_csv(out / "summary.csv", summary)
    return {"clips": len(metrics), "ok": len(key), "summary": summary}


def score(sheets: list[Path], key_path: Path) -> list[dict]:
    """Aggregate filled listening sheets (one per rater) against the answer key, per voice."""
    key = {r["clip_id"]: r for r in read_csv(key_path)}
    acc: dict[str, dict[str, list[float]]] = {}
    raters: dict[str, int] = {}
    for sp in sheets:
        rated = False
        for r in read_csv(sp):
            k = key.get(r.get("clip_id", ""))
            if not k:
                continue
            for c in RATING_COLS:
                v = (r.get(c) or "").strip()
                if v:
                    acc.setdefault(k["voice_id"], {}).setdefault(c, []).append(float(v))
                    rated = True
        if rated:
            for vid in {key[r["clip_id"]]["voice_id"] for r in read_csv(sp) if r.get("clip_id") in key}:
                raters[vid] = raters.get(vid, 0) + 1
    out = []
    for vid, cols in acc.items():
        row = {"voice_id": vid, "raters": raters.get(vid, 0)}
        row.update({c.split(" ")[0]: round(mean(cols.get(c, [])), 2) if cols.get(c) else None for c in RATING_COLS})
        vals = [row[c.split(" ")[0]] for c in RATING_COLS if row[c.split(" ")[0]] is not None]
        row["overall"] = round(mean(vals), 2) if vals else None
        out.append(row)
    return sorted(out, key=lambda r: -(r["overall"] or 0))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", nargs="?", type=Path)
    ap.add_argument("--out", type=Path, default=Path("tts_bakeoff_out"))
    ap.add_argument("--score", type=Path, nargs="+", help="filled listening sheet(s)")
    ap.add_argument("--key", type=Path, help="answer_key.csv for --score")
    a = ap.parse_args(argv)
    if a.score:
        if not a.key:
            ap.error("--score needs --key")
        print(json.dumps(score(a.score, a.key), indent=2))
        return 0
    if not a.config:
        ap.error("config is required")
    rep = run(load_config(a.config), a.out)
    for s in rep["summary"]:
        print(s)
    print(f"{rep['ok']}/{rep['clips']} clips -> {a.out}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
