#!/usr/bin/env python3
"""Tone / persona-consistency scorer for RJ scripts (ENG-131).

Lexical, deterministic, no model needed, so it runs in CI next to the prompt regression suite and on
real-LLM output. Features are derived from the persona file (content/personas/*.yaml):

  banned       persona `banned_phrases` + human claims                       -> hard fail
  spoken       no markdown, lists, emojis or URLs (this is audio)             -> hard fail
  catchphrase  persona + station catchphrases: at most one per line           (0..1)
  length       mean words per sentence vs the persona's limit (`tone` says
               "short spoken sentences" -> 16, else 22)                        (0..1)
  energy       energy words / exclamations vs `energy_by_daypart` (bright
               morning vs hushed night); only the OPPOSITE register is
               penalised, a neutral line is fine                             (0..1)
  language     Tamil-script share (song titles excluded) fits the requested
               language: English <= 50 %, Tamil >= 30 %                       (0..1)

score = weighted mean (0..1); any feature at 0 is also a hard fail. Item threshold ITEM_MIN, suite thresholds SUITE_MEAN_MIN / SUITE_P10_MIN.
"Tracked over time": `append_history()` appends one JSONL row per run (RJ_TONE_HISTORY in the test);
`python tools/tone_score.py --history tone_history.jsonl` prints the trend.

    python tools/tone_score.py --text "Good morning, Chennai! Volume up for this one." --persona rj_nila --daypart morning
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ITEM_MIN = 0.7
SUITE_MEAN_MIN = 0.8
SUITE_P10_MIN = 0.7
WEIGHTS = {"catchphrase": 1.0, "length": 1.0, "energy": 2.0, "language": 1.0}

HUMAN_CLAIMS = [r"\bi am (a )?human\b", r"\bi'?m (a )?(real )?(human|person)\b", r"\bas an ai language model\b",
                r"\bmy (mom|mother|dad|father|wife|husband|kids?)\b"]
HIGH_ENERGY = ["good morning", "let's go", "volume up", "turn it up", "amazing", "fantastic", "awesome", "brilliant",
               "bright", "sunshine", "sunny", "rise and shine", "wake up", "party", "energy", "pumped", "big one",
               "get moving", "woo", "yay", "hey there", "banger", "exciting", "excited"]
CALM = ["easy", "slow", "soft", "gentle", "relax", "unwind", "calm", "quiet", "hush", "dream", "sleep", "cosy", "cozy",
        "breathe", "take it easy", "pull up a chair", "night owls", "keep the night company", "unhurried", "mellow",
        "late night", "wind down", "settle in"]
HIGH_DAYPART = ["bright", "encouraging", "gets people moving", "energetic", "upbeat", "lively", "high energy"]
LOW_DAYPART = ["calm", "soft", "intimate", "hushed", "unhurried", "quiet", "mellow"]
_TA = re.compile(r"[஀-௿]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_SENT = re.compile(r"(?<=[.!?…।])\s+")
_MARKUP = re.compile(r"(\*\*|__|^#|^\s*[-*•]\s|https?://|www\.|[\U0001F300-\U0001FAFF☀-➿])", re.M)


@dataclass
class PersonaStyle:
    id: str
    name: str
    catchphrases: list[str] = field(default_factory=list)
    banned: list[str] = field(default_factory=list)
    energy_by_daypart: dict[str, int] = field(default_factory=dict)     # daypart -> +1 high, 0 neutral, -1 low
    max_sentence_words: int = 22
    languages: list[str] = field(default_factory=lambda: ["English"])

    @classmethod
    def from_dict(cls, d: dict) -> "PersonaStyle":
        def level(desc: str) -> int:
            desc = (desc or "").lower()
            if any(w in desc for w in HIGH_DAYPART):
                return 1
            if any(w in desc for w in LOW_DAYPART):
                return -1
            return 0
        tone = str(d.get("tone", "")).lower()
        return cls(id=d.get("id", ""), name=d.get("name", d.get("id", "")),
                   catchphrases=[str(c) for c in d.get("catchphrases") or []],
                   banned=[str(b) for b in d.get("banned_phrases") or []],
                   energy_by_daypart={k: level(v) for k, v in (d.get("energy_by_daypart") or {}).items()},
                   max_sentence_words=16 if "short" in tone else 22,
                   languages=list(d.get("languages") or ["English"]))


def load_personas(content_dir: Path) -> dict[str, PersonaStyle]:
    """{id and display name -> PersonaStyle} from content/personas/*.yaml."""
    import yaml
    out = {}
    for f in sorted((Path(content_dir) / "personas").glob("*.y*ml")):
        p = PersonaStyle.from_dict(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        out[p.id] = out[p.name] = p
    return out


def load_station_catchphrases(content_dir: Path) -> list[str]:
    import yaml
    f = Path(content_dir) / "guardrails" / "catchphrases.yaml"
    return [str(p) for p in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("phrases") or []] if f.exists() else []


@dataclass
class ToneScore:
    score: float
    parts: dict
    features: dict
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems and self.score >= ITEM_MIN


def _count(text: str, phrases) -> int:
    t = text.lower()
    return sum(len(re.findall(r"(?<!\w)" + re.escape(p.lower()) + r"(?!\w)", t)) for p in phrases)


def sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(text.strip()) if s.strip()]


def score_tone(text: str, persona: PersonaStyle, daypart: str | None = None, *, language: str | None = None,
               exclude: list[str] | None = None, station_catchphrases: list[str] | None = None) -> ToneScore:
    """`exclude`: strings (song titles, artists, quoted messages) ignored for the language-mix feature."""
    problems, parts = [], {}
    low = text.lower()
    scrub = text
    for e in exclude or []:                               # quoted listener text / titles are not the RJ's words
        if e:
            scrub = scrub.replace(e, " ")
    for b in persona.banned:
        if b.lower() in low:
            problems.append(f"banned phrase: {b!r}")
    for pat in HUMAN_CLAIMS:
        if re.search(pat, scrub.lower()):
            problems.append(f"human claim / invented backstory: /{pat}/")
    if _MARKUP.search(text):
        problems.append("not spoken text (markdown, list, emoji or URL)")

    sents = sentences(text) or [text]
    words = [len(s.split()) for s in sents]
    mean_words = sum(words) / len(words)
    n_catch = _count(text, persona.catchphrases) + _count(text, station_catchphrases or [])
    parts["catchphrase"] = 1.0 if n_catch <= 1 else 0.5 if n_catch == 2 else 0.0

    limit = persona.max_sentence_words
    parts["length"] = 1.0 if mean_words <= limit else max(0.0, 1 - (mean_words - limit) / limit)

    high, calm = _count(text, HIGH_ENERGY), _count(text, CALM)
    excl = text.count("!")
    index = (high + 0.5 * excl - calm) / len(sents)
    observed = max(-1.0, min(1.0, index))
    expected = persona.energy_by_daypart.get(daypart or "", 0)
    if expected and observed * expected < 0:              # opposite register (shouting at night, sleepy morning)
        parts["energy"] = max(0.0, 1 - abs(observed))
    else:
        parts["energy"] = 1.0

    letters = _LETTER.findall(scrub)
    ta_share = sum(1 for c in letters if _TA.match(c)) / len(letters) if letters else 0.0
    lang = (language or "English").lower()
    if lang.startswith("tamil") and "english" not in lang:
        parts["language"] = 1.0 if ta_share >= 0.3 else ta_share / 0.3
    elif "tanglish" in lang or "tamil-english" in lang:
        parts["language"] = 1.0
    else:
        parts["language"] = 1.0 if ta_share <= 0.5 else max(0.0, 1 - (ta_share - 0.5) * 2)

    for k, v in parts.items():                            # one feature fully off-persona fails the line
        if v <= 0.0:
            problems.append(f"{k} off-persona")
    score = 0.0 if problems else sum(WEIGHTS[k] * v for k, v in parts.items()) / sum(WEIGHTS.values())
    feats = {"sentences": len(sents), "mean_sentence_words": round(mean_words, 1), "max_sentence_words": max(words),
             "catchphrases": n_catch, "high_energy_hits": high, "calm_hits": calm, "exclamations": excl,
             "energy_index": round(index, 2), "energy_expected": expected, "tamil_share": round(ta_share, 2)}
    return ToneScore(round(score, 3), {k: round(v, 3) for k, v in parts.items()}, feats, problems)


def summarize(scores: list[ToneScore]) -> dict:
    xs = sorted(s.score for s in scores)
    if not xs:
        return {"n": 0}
    p10 = xs[max(0, int(len(xs) * 0.1) - 1)] if len(xs) >= 10 else xs[0]
    mean = sum(xs) / len(xs)
    fails = sum(1 for s in scores if not s.ok)
    return {"n": len(xs), "mean": round(mean, 3), "p10": round(p10, 3), "min": round(xs[0], 3), "item_fails": fails,
            "pass": fails == 0 and mean >= SUITE_MEAN_MIN and p10 >= SUITE_P10_MIN}


def append_history(path: Path, writer: str, summary: dict, extra: dict | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"at": dt.datetime.now().isoformat(timespec="seconds"), "writer": writer, **summary, **(extra or {})}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def history_table(path: Path) -> str:
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    out = ["| at | writer | n | mean | p10 | min | item fails | pass |", "|---|---|---:|---:|---:|---:|---:|---|"]
    out += [f"| {r['at']} | {r['writer']} | {r['n']} | {r.get('mean')} | {r.get('p10')} | {r.get('min')} | "
            f"{r.get('item_fails')} | {r.get('pass')} |" for r in rows]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text")
    ap.add_argument("--persona", default="rj_nila")
    ap.add_argument("--daypart")
    ap.add_argument("--language")
    ap.add_argument("--content", type=Path, default=Path(__file__).resolve().parent.parent / "content")
    ap.add_argument("--history", type=Path, help="print the trend table from a tone history JSONL")
    a = ap.parse_args(argv)
    if a.history:
        print(history_table(a.history))
        return 0
    if not a.text:
        ap.error("--text or --history is required")
    personas = load_personas(a.content)
    s = score_tone(a.text, personas[a.persona], a.daypart, language=a.language,
                   station_catchphrases=load_station_catchphrases(a.content))
    print(json.dumps({"score": s.score, "ok": s.ok, "parts": s.parts, "features": s.features, "problems": s.problems},
                     indent=2, ensure_ascii=False))
    return 0 if s.ok else 1


if __name__ == "__main__":
    sys.exit(main())
