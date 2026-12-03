"""Tamil / Tanglish evaluation (AIRJ-132): write (and voice) every case of the golden set, run the Tamil QA,
and write an HTML review sheet for a native speaker.

    python ops/tamil_eval.py                                  # writer + voice as configured (LLM, TTS env)
    python ops/tamil_eval.py --voice nila_ta_sarvam           # compare the premium voice (needs SARVAM_API_KEY)
    python ops/tamil_eval.py --llm template --no-audio        # offline: no API calls at all
    docker compose cp ops/tamil_eval.py orchestrator:/tmp/tamil_eval.py
    docker compose cp tests/data/tamil_golden.yaml orchestrator:/tmp/tamil_golden.yaml
    docker compose exec orchestrator python /tmp/tamil_eval.py --out /data/tamil_eval.html

Per case the sheet shows: the writer used (AI or template fallback), the script, what the voice is sent after
the lexicon + Tamil normaliser, the QA result (Tamil-letter share, romanised Tamil, digits left, length), the
audio with its duration against the slot, the engine that spoke, and what the reviewer should listen for.
It calls the configured writer and voice once per case (paid APIs when they are configured); unit tests
never run it with a paid writer. Exit code 1 when any case fails the QA."""
from __future__ import annotations

import argparse
import html
import os
import shutil
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# repo checkout: <root>/orchestrator; inside the orchestrator container the code is /app (copy this script and
# the golden set in with `docker compose cp`, see docs/runbooks/tamil-voice.md)
ORCH = next((p for p in (ROOT / "orchestrator", Path("/app")) if (p / "rj_poc.py").exists()), ROOT / "orchestrator")
sys.path.insert(0, str(ORCH))
CONTENT = Path(os.environ.get("CONTENT_DIR") or ROOT / "content")

import yaml  # noqa: E402

import rj_poc as rj  # noqa: E402
from programs import tamil_style as ts  # noqa: E402
from tts.router import prepare_tamil  # noqa: E402

GOLDEN = next((p for p in (ROOT / "tests" / "data" / "tamil_golden.yaml", HERE / "tamil_golden.yaml") if p.exists()),
              ROOT / "tests" / "data" / "tamil_golden.yaml")
CTX_KEYS = ("kind", "language_style", "program", "persona_name", "daypart", "local_time", "weather",
            "prev_track", "next_track", "script_guidance", "station_name")


def load_cases(path: Path = GOLDEN) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = data.get("defaults") or {}
    return [{**defaults, **c} for c in data.get("cases") or []]


def case_ctx(case: dict) -> dict:
    ctx = {k: case[k] for k in CTX_KEYS if k in case}
    ctx["station"] = {"name": case.get("station_name", "")}
    prog = dict(ctx.get("program") or {})
    prog.setdefault("id", case["id"])
    ctx["program"] = prog
    for k in ("prev_track", "next_track"):
        if ctx.get(k):
            ctx[k] = {"facts": [], **ctx[k]}
    return ctx


def allowed_names(ctx: dict) -> list[str]:
    names = [ctx.get("station_name"), ctx.get("persona_name"), (ctx.get("program") or {}).get("name"),
             (ctx.get("program") or {}).get("host")]
    for k in ("prev_track", "next_track"):
        t = ctx.get(k) or {}
        names += [t.get("title"), t.get("artist")]
    return [str(n) for n in names if n]


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def make_writer(kind: str):
    from llm.factory import make_script_llm
    from station import Guard
    guard = Guard(CONTENT)
    return make_script_llm(kind, "Tamil", None), guard


def make_voice(voice_id: str, tts_mode: str):
    from programs.registry import ContentRegistry
    from tts.router import make_router
    reg = ContentRegistry(CONTENT)
    profile = reg.voice_profile(voice_id)
    router = make_router(tts_mode, consent_validator=reg.consent_valid)
    return profile, router


def evaluate(cases: list[dict], *, llm_kind: str, voice_id: str, tts_mode: str, audio_dir: Path | None,
             writer=None, voice=None) -> list[dict]:
    from tts.normalize_ta import normalize_ta
    llm, guard = writer or make_writer(llm_kind)
    if guard is None:
        from llm.template import StationTemplateLLM
        guard = type("NoGuard", (), {"check": None, "fallback": StationTemplateLLM()})()
    profile, router = voice or (make_voice(voice_id, tts_mode) if audio_dir else (None, None))
    if profile is None:
        from programs.registry import ContentRegistry
        profile = ContentRegistry(CONTENT).voice_profile(voice_id)
    rows = []
    for case in cases:
        ctx = case_ctx(case)
        max_words = int(case.get("max_words", 45))
        script, source = rj.generate_script(llm, ctx, max_words, log=lambda *_: None,
                                            check=guard.check if guard else None,
                                            fallback=guard.fallback if guard else None)
        text = script.get("text", "")
        style = ctx.get("language_style")
        names = allowed_names(ctx)
        problems = ts.check(text, style, allowed=names, max_words=max_words, normalizer=normalize_ta)
        seconds_budget, chars_budget = ts.budget(max_words)
        row = {"id": case["id"], "kind": ctx["kind"], "style": style, "writer": source, "text": text,
               "spoken": prepare_tamil(text, profile), "ratio": ts.tamil_ratio(text, names),
               "chars": ts.tamil_chars(text), "chars_budget": chars_budget, "seconds_budget": seconds_budget,
               "problems": problems, "listen_for": case.get("listen_for", ""), "audio": None, "seconds": None,
               "engine": None}
        if audio_dir is not None and router is not None:
            audio_dir.mkdir(parents=True, exist_ok=True)
            work = audio_dir / "_work"
            try:
                wav, engine = router.synthesize(text, profile, work, emotion=script.get("emotion"))
                dest = audio_dir / f"{case['id']}.wav"
                shutil.copyfile(wav, dest)
                row.update(audio=dest, seconds=round(wav_seconds(dest), 1), engine=engine)
                if row["seconds"] > seconds_budget * 1.3 + 2:
                    row["problems"] = problems + [f"duration: {row['seconds']}s, the slot allows about {seconds_budget}s"]
            except Exception as e:                        # report it; one bad case must not stop the sheet
                row["problems"] = problems + [f"voice: {type(e).__name__}: {str(e)[:160]}"]
            shutil.rmtree(work, ignore_errors=True)
        rows.append(row)
    return rows


def write_html(rows: list[dict], out: Path, *, voice_id: str, llm_kind: str) -> Path:
    e = html.escape
    passed = sum(1 for r in rows if not r["problems"])
    body = []
    for r in rows:
        audio = ""
        if r["audio"]:
            rel = os.path.relpath(r["audio"], out.parent).replace(os.sep, "/")
            audio = f'<audio controls preload="none" src="{e(rel)}"></audio><br><small>{r["seconds"]}s / ' \
                    f'~{r["seconds_budget"]}s · {e(str(r["engine"]))}</small>'
        probs = "<br>".join(e(p) for p in r["problems"]) or "OK"
        body.append(
            f'<tr class="{"bad" if r["problems"] else "ok"}"><td><b>{e(r["id"])}</b><br><small>{e(r["kind"])} · '
            f'{e(str(r["style"]))}<br>writer: {e(r["writer"])}</small></td>'
            f'<td lang="ta">{e(r["text"])}</td><td lang="ta"><small>{e(r["spoken"])}</small></td>'
            f'<td>{probs}<br><small>Tamil {r["ratio"]:.0%} · {r["chars"]}/{r["chars_budget"]} chars</small></td>'
            f'<td>{audio}</td><td><small>{e(r["listen_for"])}</small></td>'
            f'<td class="score">1 2 3 4 5<br><small>notes:</small></td></tr>')
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tamil evaluation</title>
<style>
body {{ font-family: system-ui, "Noto Sans Tamil", sans-serif; margin: 16px; color: #1b1f24; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #dfe3ea; padding: 6px 8px; vertical-align: top; text-align: left; }}
th {{ background: #f5f6f8; position: sticky; top: 0; }}
tr.bad td:nth-child(4) {{ color: #b42318; }}
tr.ok td:nth-child(4) {{ color: #067647; }}
td[lang=ta] {{ font-size: 1.05rem; line-height: 1.6; max-width: 32ch; }}
audio {{ width: 220px; }}
.score {{ white-space: nowrap; color: #5f6b7a; }}
</style></head><body>
<h1>Tamil / Tanglish evaluation</h1>
<p>{passed} of {len(rows)} cases pass the automatic QA · writer: {e(llm_kind)} · voice: {e(voice_id)}.
Score each line 1-5 for naturalness and pronunciation; note any word said wrong (add it to Content → Pronunciation).</p>
<table><thead><tr><th>Case</th><th>Script</th><th>Sent to the voice</th><th>QA</th><th>Audio</th>
<th>Listen for</th><th>Score</th></tr></thead><tbody>
{''.join(body)}
</tbody></table></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cases", type=Path, default=GOLDEN)
    ap.add_argument("--out", type=Path, default=Path(os.environ.get("DATA_DIR", ROOT / "data")) / "tamil_eval.html")
    ap.add_argument("--llm", default=os.environ.get("LLM", "auto"), help="auto | anthropic | template | ollama | adk")
    ap.add_argument("--voice", default="nila_ta", help="voice id from content/voices.yaml")
    ap.add_argument("--tts", default=os.environ.get("TTS", "auto"))
    ap.add_argument("--no-audio", action="store_true", help="scripts and QA only (no TTS)")
    ap.add_argument("--only", help="comma-separated case ids")
    a = ap.parse_args(argv)
    cases = load_cases(a.cases)
    if a.only:
        keep = set(a.only.split(","))
        cases = [c for c in cases if c["id"] in keep]
    audio_dir = None if a.no_audio else a.out.parent / (a.out.stem + "_audio")
    rows = evaluate(cases, llm_kind=a.llm, voice_id=a.voice, tts_mode=a.tts, audio_dir=audio_dir)
    out = write_html(rows, a.out, voice_id=a.voice, llm_kind=a.llm)
    bad = [r for r in rows if r["problems"]]
    for r in rows:
        print(f"{'FAIL' if r['problems'] else 'ok  '} {r['id']:<26} {r['writer']:<18} "
              f"{(str(r['seconds']) + 's') if r['seconds'] else '':>6} {'; '.join(r['problems'])[:120]}")
    print(f"{len(rows) - len(bad)}/{len(rows)} pass · sheet: {out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
