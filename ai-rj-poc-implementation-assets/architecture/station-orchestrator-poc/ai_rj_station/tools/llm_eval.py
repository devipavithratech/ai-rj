#!/usr/bin/env python3
"""LLM selection harness (ENG-014): same N contexts through each script-writer adapter.

Per adapter: guardrail pass rate on the FIRST attempt (no retry - retries hide quality), error rate,
latency p50/p95, word-budget adherence and utilisation. Outputs (in --out):
  results.jsonl        one line per (context, adapter): text, problems, latency, words, budget
  summary.csv / .md    the table above
  ab_sheet.csv         blind A/B sheet for human raters (pairs of adapters, randomised sides)
  ab_key.csv           answer key (keep away from raters)
Score a filled sheet:  python tools/llm_eval.py --score-ab ab_sheet_filled.csv --key ab_key.csv

Adapters (--adapters, comma separated):
  template                     rj_poc.TemplateLLM (offline baseline)
  anthropic[:MODEL]            rj_poc.AnthropicLLM (needs ANTHROPIC_API_KEY; model default RJ_LLM_MODEL)
  ollama:MODEL                 local/self-hosted model via OLLAMA_URL (default http://localhost:11434)
  py:module:Class              any class with .generate(ctx, max_words, feedback=None) -> dict
                               (e.g. py:llm.template:StationTemplateLLM), constructed with no args

  python tools/llm_eval.py -n 50 --adapters template,anthropic,ollama:llama3.1 --out eval/2026-10-07
  python tools/llm_eval.py -n 30 --language "Tamil-English (Tanglish)" --adapters anthropic:claude-sonnet-4-5,template
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib
import json
import os
import random
import time
import urllib.request
from pathlib import Path

from _common import DEMO_MUSIC_DIR, mean, percentile, read_csv, use_orchestrator, write_csv

use_orchestrator()
import rj_poc as rj  # noqa: E402

WEATHER = [None, "29 degrees and partly cloudy", "31 degrees and sunny", "26 degrees with light rain"]
DEDICATIONS = [None, None, ("Priya", "Happy birthday Anna!"), ("Karthik", "Good luck for the exams, Meena"),
               ("Fathima", "Thanks to all the nurses on night shift")]


class OllamaLLM:
    """Ollama /api/generate with JSON mode. Same prompt as rj_poc.AnthropicLLM for a fair comparison."""

    def __init__(self, model: str, language: str = "English", url: str | None = None, timeout: float = 120):
        self.model, self.timeout = model, timeout
        self.url = (url or os.environ.get("OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        self.system = rj.SYSTEM_TMPL.format(persona=rj.PERSONA, language=language)
        self.name = f"ollama:{model}"

    def generate(self, ctx, max_words, feedback=None) -> dict:
        body = json.dumps({"model": self.model, "system": self.system, "stream": False, "format": "json",
                           "prompt": rj.build_user_prompt(ctx, max_words, feedback),
                           "options": {"temperature": 0.7}}).encode()
        req = urllib.request.Request(f"{self.url}/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return rj.parse_json(json.loads(r.read())["response"])


def make_adapter(spec: str, language: str):
    kind, _, arg = spec.partition(":")
    if kind == "template":
        a = rj.TemplateLLM()
    elif kind == "anthropic":
        a = rj.AnthropicLLM(language, model=arg or None)
        a.name = f"anthropic:{a.model}"
    elif kind == "ollama":
        if not arg:
            raise ValueError("ollama needs a model: ollama:MODEL")
        a = OllamaLLM(arg, language)
    elif kind == "py":
        mod, _, cls = arg.rpartition(":")
        a = getattr(importlib.import_module(mod), cls)()
    else:
        raise ValueError(f"unknown adapter {spec!r}")
    if not getattr(a, "name", None) or kind == "py":
        a.name = spec
    return a


def load_tracks(music_dir: Path = DEMO_MUSIC_DIR) -> list:
    tracks = []
    for meta in sorted(Path(music_dir).glob("*.json")):
        try:
            tracks.append(rj.load_track(meta.with_suffix(".flac"), meta))
        except Exception:
            continue
    if not tracks:
        tracks = [rj.Track(f"Synthetic Song {i}", f"Demo Artist {i % 3}", Path(f"/x/{i}.flac"), 6000 + 1500 * i,
                           facts=[f"Song {i} was made for the AI-RJ demo library."]) for i in range(6)]
    return tracks


def make_contexts(n: int, *, seed: int = 0, music_dir: Path = DEMO_MUSIC_DIR) -> list[tuple[dict, int]]:
    """n (ctx, max_words) pairs mixing links and breaks, dayparts, weather and dedications."""
    rng = random.Random(seed)
    tracks = load_tracks(music_dir)
    out = []
    for i in range(n):
        t = rng.choice(tracks)
        now = dt.datetime(2026, 10, 5) + dt.timedelta(hours=rng.randrange(24), minutes=rng.randrange(60))
        ded = rng.choice(DEDICATIONS)
        ctx = rj.build_context(t, now, rng.choice(WEATHER), ded, [])
        if i % 3 == 2 or t.intro_ms < 4000:
            ctx["kind"], budget = "break", 40
        else:
            ctx["kind"], budget = "link", rj.word_budget(t.intro_ms)
        out.append((ctx, budget))
    return out


def _checker():
    try:
        from guardrails.checker import check_script
        return lambda s, c, m: check_script(s, c, m)
    except Exception:
        return rj.check_script


def evaluate(adapters: list, contexts: list[tuple[dict, int]], checker=None) -> list[dict]:
    check = checker or _checker()
    rows = []
    for ci, (ctx, budget) in enumerate(contexts):
        for a in adapters:
            t0 = time.perf_counter()
            try:
                script, err = a.generate(ctx, budget), None
            except Exception as e:
                script, err = {}, f"{type(e).__name__}: {e}"[:300]
            latency = time.perf_counter() - t0
            text = script.get("text") if isinstance(script.get("text"), str) else ""
            if err:
                problems = [f"LLM error: {err}"]
            else:
                try:
                    problems = check(script, ctx, budget)
                except Exception:                            # checker incompatibility -> legacy check
                    problems = rj.check_script(script, ctx, budget)
            words = rj.wc(text)
            rows.append({"context": ci, "kind": ctx.get("kind"), "adapter": a.name, "text": text,
                         "emotion": script.get("emotion"), "used_facts": script.get("used_facts", []),
                         "error": err, "problems": problems, "passed": not problems,
                         "latency_s": round(latency, 4), "words": words, "max_words": budget,
                         "within_budget": bool(text) and words <= budget})
    return rows


def summarize(rows: list[dict]) -> list[dict]:
    out = []
    for name in dict.fromkeys(r["adapter"] for r in rows):
        rs = [r for r in rows if r["adapter"] == name]
        lat = [r["latency_s"] * 1000 for r in rs if not r["error"]]
        out.append({"adapter": name, "n": len(rs),
                    "pass_rate": round(sum(r["passed"] for r in rs) / len(rs), 3),
                    "error_rate": round(sum(bool(r["error"]) for r in rs) / len(rs), 3),
                    "budget_adherence": round(sum(r["within_budget"] for r in rs) / len(rs), 3),
                    "budget_utilisation": round(mean(r["words"] / r["max_words"] for r in rs if r["text"]), 2)
                    if any(r["text"] for r in rs) else 0.0,
                    "latency_p50_ms": round(percentile(lat, 50), 1), "latency_p95_ms": round(percentile(lat, 95), 1),
                    "mean_words": round(mean(r["words"] for r in rs), 1)})
    return out


def ab_sheet(rows: list[dict], contexts: list[tuple[dict, int]], *, seed: int = 0) -> tuple[list[dict], list[dict]]:
    """Blind pairwise sheet: every adapter pair x context, sides and order shuffled. Only outputs that
    passed guardrails are compared (a failing script would never air)."""
    rng = random.Random(seed)
    by = {(r["context"], r["adapter"]): r for r in rows}
    names = list(dict.fromkeys(r["adapter"] for r in rows))
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
    items = []
    for ci, (ctx, _) in enumerate(contexts):
        for a, b in pairs:
            ra, rb = by.get((ci, a)), by.get((ci, b))
            if not (ra and rb and ra["passed"] and rb["passed"]):
                continue
            if rng.random() < 0.5:
                ra, rb = rb, ra
            items.append((ci, ctx, ra, rb))
    rng.shuffle(items)
    sheet, key = [], []
    for k, (ci, ctx, ra, rb) in enumerate(items, start=1):
        item = f"AB{k:04d}"
        nt = ctx.get("next_track", {})
        sheet.append({"item": item, "segment": ctx.get("kind"), "daypart": ctx.get("daypart"),
                      "song": f"{nt.get('title')} - {nt.get('artist')}", "text_A": ra["text"], "text_B": rb["text"],
                      "preferred (A/B/tie)": "", "naturalness_A (1-5)": "", "naturalness_B (1-5)": "", "notes": ""})
        key.append({"item": item, "context": ci, "A": ra["adapter"], "B": rb["adapter"]})
    return sheet, key


def score_ab(sheet_rows: list[dict], key_rows: list[dict]) -> dict:
    key = {k["item"]: k for k in key_rows}
    wins, games, nat = {}, {}, {}
    for r in sheet_rows:
        k = key.get(r.get("item"))
        pref = (r.get("preferred (A/B/tie)") or "").strip().upper()
        if not k or pref not in ("A", "B", "TIE"):
            continue
        for side in ("A", "B"):
            name = k[side]
            games[name] = games.get(name, 0) + 1
            wins[name] = wins.get(name, 0) + (1.0 if pref == side else 0.5 if pref == "TIE" else 0.0)
            v = (r.get(f"naturalness_{side} (1-5)") or "").strip()
            if v:
                nat.setdefault(name, []).append(float(v))
    return {n: {"comparisons": games[n], "win_rate": round(wins[n] / games[n], 3),
                "naturalness": round(mean(nat.get(n, [])), 2) if nat.get(n) else None} for n in games}


def write_outputs(out: Path, rows, summary, sheet, key) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "results.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    write_csv(out / "summary.csv", summary)
    cols = list(summary[0].keys()) if summary else []
    md = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join(str(s[c]) for c in cols) + " |" for s in summary]
    (out / "summary.md").write_text("# LLM evaluation (ENG-014)\n\n" + "\n".join(md) + "\n", encoding="utf-8")
    if sheet:
        write_csv(out / "ab_sheet.csv", sheet)
        write_csv(out / "ab_key.csv", key)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", type=int, default=30, help="number of contexts")
    ap.add_argument("--adapters", default="template")
    ap.add_argument("--language", default="English")
    ap.add_argument("--music", type=Path, default=DEMO_MUSIC_DIR)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path("llm_eval_out"))
    ap.add_argument("--score-ab", type=Path, help="filled A/B sheet to score (with --key)")
    ap.add_argument("--key", type=Path)
    a = ap.parse_args(argv)
    if a.score_ab:
        if not a.key:
            ap.error("--score-ab needs --key")
        print(json.dumps(score_ab(read_csv(a.score_ab), read_csv(a.key)), indent=2))
        return 0
    adapters = []
    for spec in [s.strip() for s in a.adapters.split(",") if s.strip()]:
        try:
            adapters.append(make_adapter(spec, a.language))
        except Exception as e:
            print(f"skipping adapter {spec!r}: {e}")
    if not adapters:
        print("no usable adapters")
        return 2
    contexts = make_contexts(a.n, seed=a.seed, music_dir=a.music)
    rows = evaluate(adapters, contexts)
    summary = summarize(rows)
    sheet, key = ab_sheet(rows, contexts, seed=a.seed)
    write_outputs(a.out, rows, summary, sheet, key)
    for s in summary:
        print(s)
    print(f"outputs -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
