"""Prompt regression suite (ENG-131): 200 generated contexts -> script writer -> automated checks
(facts subset of context, length, banned words, entities, numbers, moderation, must-mention).

Offline (always): rj_poc.TemplateLLM for link/break and llm.template.StationTemplateLLM for every other
segment kind. Real LLM over the same contexts (RJ_REGRESSION_N limits how many):
  RUN_LLM_REGRESSION=1       Claude (needs ANTHROPIC_API_KEY)
  RUN_LLM_REGRESSION=ollama  local model via Ollama (OLLAMA_URL, OLLAMA_MODEL; default llama3)
python -m unittest test_prompt_regression -v

Tone / persona consistency (tools/tone_score.py) is scored for every script: persona banned phrases,
human claims, catchphrase overuse, sentence length, energy vs daypart, language mix. Thresholds:
item >= ITEM_MIN, suite mean >= SUITE_MEAN_MIN, p10 >= SUITE_P10_MIN. Set RJ_TONE_HISTORY=<file.jsonl>
to append each run's summary (tone scores tracked over time; `python tools/tone_score.py --history f`)."""
import datetime as dt
import json
import os
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import rj_poc as rj  # noqa: E402
from guardrails.blocklists import Blocklist  # noqa: E402
from guardrails.checker import allowed_facts, check_script, must_mention, wc  # noqa: E402
from guardrails.moderation import HeuristicModerator  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import tone_score  # noqa: E402

try:
    from context import builder
    from llm.template import StationTemplateLLM
except ImportError:  # lead's modules not present -> link/break only
    builder = StationTemplateLLM = None

ROOT = Path(__file__).resolve().parent.parent
BLOCKLIST = Blocklist.load(ROOT / "content" / "guardrails")
MODERATOR = HeuristicModerator()
N_CONTEXTS = 200
PERSONA_STYLES = tone_score.load_personas(ROOT / "content")
STATION_CATCHPHRASES = tone_score.load_station_catchphrases(ROOT / "content")
DEFAULT_PERSONA = "RJ Nila"

TITLES = ["Neon Monsoon", "Paper Lanterns", "22 Summers", "Highway Lights", "Marina Sunrise", "Velvet Rain",
          "Kaapi Morning", "Midnight Auto", "Mango Season", "Silk Road Dreams", "Coastal Drive", "Jasmine Nights",
          "மழை பாட்டு", "बारिश की धुन", "Ennodu Vaa", "Dil Se Dil Tak", "Static Hearts", "Golden Hour",
          "The Long Way Home", "Electric Kolam"]
ARTISTS = ["The Synthetic Sparrows", "Nila Collective", "Arjun and the Waves", "Lofi Lakshmi", "Bay of Bengal Band",
           "Meera K", "The Filter Coffee Club", "DJ Monsoon", "Kavya Raman", "The Night Bus"]
FACTS = ["It has a four-bar dreamy intro before the beat drops.", "It was recorded in Chennai in 2019.",
         "It runs at 120 beats per minute.", "The band formed in Bengaluru.", "It opens with soft pads.",
         "The chorus features a nadaswaram sample.", "It was composed by A. R. Rahman's former student.",
         "It is the title track of the album Monsoon Diaries.", "The video was shot on Marina Beach.",
         "It features a 12-string guitar."]
WEATHER = [None, "29 degrees, partly cloudy", "31 degrees and humid", "24 degrees with light rain",
           "27 degrees, clear skies", "33 degrees and sunny"]
DEDICATIONS = [None, None, ("Priya", "Happy birthday Anna!"), ("Ravi", "Love you Amma"), ("Kavya", "Good luck for the exam, Sam"),
               ("Meena", "Congratulations on the new job"), ("Arun", "Missing you, Chennai")]
NEWS = [[{"headline": "City opens new park", "source": "Wire"}],
        [{"headline": "Metro line extension approved by council", "source": "Metro Desk"},
         {"headline": "Rain expected across the coast this evening", "source": "Weather Desk"}]]
TRIVIA = ["Radio waves travel at the speed of light.", "The first FM broadcast in India was in 1977.",
          "Honey never spoils."]
STATIONS = [{"name": "AI-RJ Radio"}, {"name": "Nila FM", "frequency": "91.1"}, {"name": "Monsoon 104"}]
PERSONAS = ["RJ Nila", "RJ Arjun"]
EXTRA_KINDS = ["weather_time", "back_announce", "news", "trivia", "dedication", "station_id", "promo", "disclosure", "tease",
               "show_block"]
BLOCKS = ["back_announce", "topic", "listener_corner", "local_info", "trivia", "tease", "sponsor"]
TOPICS = ["Plans for a lazy Sunday", "Your favourite monsoon memory", "Best filter coffee in town"]
PROMOS = ["Send a dedication from our website.", "Request your favourite song on the app."]


class FakeWeather:
    def __init__(self, text): self.text = text
    def get(self): return self.text
    def get_info(self): return None


def _track(rng, title=None):
    return rj.Track(title or rng.choice(TITLES), rng.choice(ARTISTS), Path("x"), rng.choice([4000, 6000, 8000, 9600, 12000, 16000]),
                    facts=rng.sample(FACTS, rng.choice([0, 1, 2])), mood=rng.choice(["upbeat", "calm", "romantic"]))


def generate_contexts(n=N_CONTEXTS, seed=131):
    """Deterministic golden set: [(case_id, writer, ctx, max_words)]."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        at = dt.datetime(2026, 10, 1 + i % 28, rng.randrange(24), rng.randrange(60))
        nxt = _track(rng)
        use_station = StationTemplateLLM is not None and i % 2 == 1
        if not use_station:
            kind = rng.choice(["link", "break"])
            ctx = rj.build_context(nxt, at, rng.choice(WEATHER), rng.choice(DEDICATIONS), [])
            if kind == "break":
                ctx["kind"] = "break"
            max_words = rj.word_budget(nxt.intro_ms) if kind == "link" else 40
            out.append((f"{i:03d}-{kind}", rj.TemplateLLM(), ctx, max_words))
            continue
        kind = EXTRA_KINDS[(i // 2) % len(EXTRA_KINDS)]
        extra = {}
        if kind == "promo":
            extra["promo"] = {"text": rng.choice(PROMOS)}
        if kind == "disclosure":
            extra["disclosure_line"] = "Your host is an AI voice."
        if kind == "show_block":
            extra.update(block={"id": BLOCKS[i % len(BLOCKS)]}, topic=rng.choice(TOPICS),
                         promo={"text": rng.choice(PROMOS)})
        ded = rng.choice([d for d in DEDICATIONS if d]) if kind in ("dedication", "show_block") else None
        ctx = builder.build(kind, air_at=at, next_track=nxt if rng.random() < 0.7 or kind in ("tease", "show_block") else None,
                            prev_track=_track(rng), weather=FakeWeather(rng.choice(WEATHER)),
                            news=rng.choice(NEWS) if kind == "news" else None,
                            trivia=[rng.choice(TRIVIA)] if kind in ("trivia", "show_block") else None, dedication=ded,
                            station=rng.choice(STATIONS), persona_name=rng.choice(PERSONAS), extra=extra)
        out.append((f"{i:03d}-{kind}", StationTemplateLLM(), ctx, 50))
    return out


def audit(script, ctx, max_words):
    """Checker verdict plus independent assertions (so a lax checker cannot hide a regression)."""
    problems = check_script(script, ctx, max_words, blocklist=BLOCKLIST, moderator=MODERATOR)
    text = script.get("text", "")
    if wc(text) > max_words:
        problems.append("audit: over budget")
    facts = set(allowed_facts(ctx))
    if any(f not in facts for f in script.get("used_facts", [])):
        problems.append("audit: used_facts not a subset of context")
    if any(m.lower() not in text.lower() for m in must_mention(ctx)):
        problems.append("audit: must_mention missing")
    return problems


def tone(script, ctx):
    """Tone / persona-consistency score of one script; quoted listener text and song names are excluded."""
    persona = PERSONA_STYLES.get(ctx.get("persona_name") or DEFAULT_PERSONA, PERSONA_STYLES[DEFAULT_PERSONA])
    exclude = []
    for k in ("next_track", "prev_track"):
        tr = ctx.get(k) or {}
        exclude += [tr.get("title"), tr.get("artist")]
    ded = ctx.get("dedication")
    if isinstance(ded, dict):
        exclude += [ded.get("message"), ded.get("name")]
    return tone_score.score_tone(script.get("text", ""), persona, ctx.get("daypart"), language=ctx.get("language"),
                                 exclude=[e for e in exclude if e], station_catchphrases=STATION_CATCHPHRASES)


def record_tone(writer: str, summary: dict) -> None:
    path = os.environ.get("RJ_TONE_HISTORY")
    if path:
        tone_score.append_history(Path(path), writer, summary)


def ollama_writer():
    from llm.ollama import OllamaLLM
    return OllamaLLM("English", model=os.environ.get("OLLAMA_MODEL", "llama3"), timeout=180)


def ollama_reachable() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/tags", timeout=3):
            return True
    except Exception:
        return False


class PromptRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = generate_contexts()

    def test_golden_set_size_and_coverage(self):
        self.assertEqual(len(self.cases), N_CONTEXTS)
        kinds = {cid.split("-", 1)[1] for cid, *_ in self.cases}
        self.assertTrue({"link", "break"} <= kinds)
        if StationTemplateLLM is not None:
            self.assertTrue(set(EXTRA_KINDS) <= kinds, kinds)

    def test_offline_writers_pass_all_checks(self):
        failures = []
        for cid, writer, ctx, max_words in self.cases:
            script = writer.generate(ctx, max_words)
            problems = audit(script, ctx, max_words)
            if problems:
                failures.append((cid, script.get("text"), problems))
        self.assertEqual(failures, [], json.dumps(failures[:10], ensure_ascii=False, indent=1))

    def test_checker_catches_injected_hallucinations(self):
        """Mutate every passing line: an invented entity, an invented number and a fake fact must all be caught."""
        for cid, writer, ctx, max_words in self.cases:
            good = writer.generate(ctx, max_words)
            mutations = {
                "entities": {"text": good["text"] + " Beyonce Knowles loves it.", "used_facts": good.get("used_facts", [])},
                "numbers": {"text": good["text"] + " It went to number 7 in 1987.", "used_facts": good.get("used_facts", [])},
                "used_facts": {"text": good["text"], "used_facts": ["It won three Grammys."]},
            }
            for want, bad in mutations.items():
                with self.subTest(case=cid, mutation=want):
                    problems = check_script(bad, ctx, 10_000, blocklist=BLOCKLIST, moderator=MODERATOR)
                    self.assertTrue(any(want in p for p in problems), problems)

    def test_offline_writers_tone_scores(self):
        scores, low = [], []
        for cid, writer, ctx, max_words in self.cases:
            s = tone(writer.generate(ctx, max_words), ctx)
            scores.append(s)
            if not s.ok:
                low.append((cid, s.score, s.parts, s.problems))
        summary = tone_score.summarize(scores)
        record_tone("offline-templates", summary)
        self.assertEqual(low, [], json.dumps(low[:10], ensure_ascii=False))
        self.assertTrue(summary["pass"], summary)

    def test_tone_scorer_catches_off_persona_lines(self):
        nila, arjun = PERSONA_STYLES["rj_nila"], PERSONA_STYLES["rj_arjun"]
        good = tone_score.score_tone("Good morning, Chennai! Volume up for this one. Here's Neon Monsoon.", nila, "morning")
        self.assertTrue(good.ok, good)
        bad = {
            "banned": ("As an AI language model, I love this song.", nila, "afternoon", None),
            "human": ("I'm a real person, just like you! Here's Neon Monsoon.", nila, "afternoon", None),
            "catchphrase spam": ("Stay tuned, stay sunny! Volume up for this one! Stay tuned! Turn it up!", nila,
                                 "afternoon", None),
            "rambling": (" ".join(["and then the next thing we are going to play is a really lovely song"] * 4) + ".",
                         nila, "afternoon", None),
            "shouting at night": ("WAKE UP PARTY PEOPLE! Let's go! Turn it up! Amazing!", arjun, "night", None),
            "sleepy morning": ("Relax, take it easy, slow and soft, unwind and dream.", nila, "morning", None),
            "wrong language": ("இது ஒரு அருமையான பாடல் இப்போது கேளுங்கள் நண்பர்களே", nila, "afternoon", "English"),
            "markdown": ("**Up next:** Neon Monsoon 🎵", nila, "afternoon", None),
        }
        for name, (text, persona, daypart, lang) in bad.items():
            with self.subTest(name):
                s = tone_score.score_tone(text, persona, daypart, language=lang,
                                          station_catchphrases=STATION_CATCHPHRASES)
                self.assertFalse(s.ok, (name, s))
        ta = tone_score.score_tone("வணக்கம்! இது ஒரு அருமையான பாடல்.", nila, "afternoon", language="Tamil")
        self.assertTrue(ta.ok, ta)
        quoted = tone(  # a listener's words are not the RJ claiming a family
            {"text": "Ravi says: Love you my mother, happy birthday! Here's Neon Monsoon."},
            {"persona_name": "RJ Nila", "daypart": "afternoon",
             "dedication": {"name": "Ravi", "message": "Love you my mother, happy birthday!"}})
        self.assertTrue(quoted.ok, quoted)

    def test_tone_history_is_appended(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.jsonl"
            tone_score.append_history(path, "w1", {"n": 2, "mean": 0.9, "p10": 0.8, "min": 0.8, "item_fails": 0,
                                                   "pass": True})
            tone_score.append_history(path, "w2", {"n": 2, "mean": 0.7, "p10": 0.6, "min": 0.6, "item_fails": 1,
                                                   "pass": False})
            table = tone_score.history_table(path)
        self.assertEqual(len(table.splitlines()), 4)
        self.assertIn("| w2 |", table)

    def run_real_llm(self, llm, writer: str):
        n = int(os.environ.get("RJ_REGRESSION_N", N_CONTEXTS))
        failures, first_try, scores, low_tone = [], 0, [], []
        for cid, _, ctx, max_words in self.cases[:n]:
            feedback, problems, script = None, ["not run"], {}
            for attempt in range(3):
                try:
                    script = llm.generate(ctx, max_words, feedback)
                    problems = audit(script, ctx, max_words)
                except Exception as e:  # count API errors as failures
                    problems = [f"LLM error: {e}"]
                if not problems:
                    first_try += attempt == 0
                    break
                feedback = "; ".join(problems)
            if problems:
                failures.append((cid, script.get("text"), problems))
            if script.get("text"):
                s = tone(script, ctx)
                scores.append(s)
                if not s.ok:
                    low_tone.append((cid, s.score, s.parts, s.problems, script.get("text")))
        summary = tone_score.summarize(scores)
        record_tone(writer, {**summary, "checks_passed": n - len(failures), "first_try": first_try})
        print(f"\nreal LLM {writer}: {n - len(failures)}/{n} passed checks ({first_try} first try); tone {summary}")
        if os.environ.get("RJ_REGRESSION_OUT"):
            Path(os.environ["RJ_REGRESSION_OUT"]).write_text(json.dumps(
                {"writer": writer, "n": n, "checks_passed": n - len(failures), "first_try": first_try, "tone": summary,
                 "check_failures": failures, "tone_failures": low_tone}, ensure_ascii=False, indent=1), encoding="utf-8")
        self.assertEqual(failures, [], json.dumps(failures[:10], ensure_ascii=False, indent=1))
        self.assertTrue(summary.get("pass"), json.dumps([summary] + low_tone[:10], ensure_ascii=False, indent=1))

    @unittest.skipUnless(os.environ.get("RUN_LLM_REGRESSION") == "1" and os.environ.get("ANTHROPIC_API_KEY"),
                         "set RUN_LLM_REGRESSION=1 and ANTHROPIC_API_KEY to run the real LLM")
    def test_real_llm_passes_all_checks(self):
        self.run_real_llm(rj.make_llm("anthropic", "English"), "anthropic")

    @unittest.skipUnless(os.environ.get("RUN_LLM_REGRESSION") == "ollama" and ollama_reachable(),
                         "set RUN_LLM_REGRESSION=ollama (and run an Ollama server) to run a local model")
    def test_ollama_passes_all_checks(self):
        llm = ollama_writer()
        self.run_real_llm(llm, f"ollama:{llm.model}")


if __name__ == "__main__":
    unittest.main()
