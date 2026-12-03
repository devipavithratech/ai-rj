"""Content registry, script writers and context builder: python -m unittest test_content_llm (no network)."""
import datetime as dt
import json
import random
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
import rj_poc as rj  # noqa: E402
from context import builder  # noqa: E402
from context.news import NewsFeed, parse_feed  # noqa: E402
from context.trivia import Trivia  # noqa: E402
from llm.factory import PersonaLLM, make_script_llm  # noqa: E402
from llm.template import StationTemplateLLM  # noqa: E402
from programs.registry import ContentRegistry  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from demo_content import shared_demo_content  # noqa: E402

CONTENT = shared_demo_content()     # demo program set (tests/data/programs_demo.yaml)
NEXT = rj.Track("Neon Monsoon", "The Synthetic Sparrows", Path("x"), 9600, facts=["It runs at 120 beats per minute."])
PREV = rj.Track("Paper Lanterns", "The Synthetic Sparrows", Path("y"), 8000, facts=["It opens with soft pads."])
AT = dt.datetime(2026, 10, 10, 10, 15)   # a Saturday


class FakeWeather:
    def get(self): return "29 degrees and partly cloudy"
    def get_info(self): return {"temp_c": 29, "condition": "partly cloudy", "rain_chance": 20}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.reg = ContentRegistry.load(CONTENT)

    def test_shipped_content_is_valid(self):
        errs = [e for e in ContentRegistry.load(ROOT / "content").validate() if "custom voice" not in e]
        self.assertEqual(errs, [])
        errs = [e for e in self.reg.validate() if "custom voice" not in e]
        self.assertEqual(errs, [])

    def test_program_schedule_resolution(self):
        self.assertEqual(self.reg.active_program(AT).id, "talk_hour")                       # Sat 10:15
        self.assertEqual(self.reg.active_program(dt.datetime(2026, 10, 12, 7, 0)).id, "morning_magic")
        self.assertEqual(self.reg.active_program(dt.datetime(2026, 10, 13, 1, 30)).id, "night_owls")   # after midnight
        self.assertEqual(self.reg.active_program(dt.datetime(2026, 10, 12, 14, 0)).id, "all_day")

    def test_each_program_has_its_own_voice_and_persona(self):
        talk, night = self.reg.program("talk_hour"), self.reg.program("night_owls")
        self.assertEqual(self.reg.voice_for(talk).voice, "ta-IN-PallaviNeural")
        self.assertEqual(self.reg.voice_for(night).voice, "ta-IN-ValluvarNeural")
        self.assertIn("RJ Arjun", self.reg.system_prompt(night))
        self.assertIn("Speak in: Tamil", self.reg.system_prompt(talk))
        self.assertIn("Nila", self.reg.voice_for(talk).lexicon)                             # persona pronunciation merged

    def test_custom_voice_without_consent_is_refused(self):
        prof = self.reg.voice_profile("signature_nila")
        self.assertEqual(prof.id, "nila_en")                                                # fell back to default voice

    def test_custom_voice_with_consent_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(CONTENT, tmp, dirs_exist_ok=True)
            v = (Path(tmp) / "voices.yaml").read_text().replace("consent_id: null", "consent_id: c1")
            (Path(tmp) / "voices.yaml").write_text(v)
            (Path(tmp) / "consent.yaml").write_text("consents:\n  - {id: c1, subject: X, expires: 2099-01-01}\n")
            reg = ContentRegistry.load(Path(tmp))
            self.assertEqual(reg.voice_profile("signature_nila").id, "signature_nila")
            (Path(tmp) / "consent.yaml").write_text("consents:\n  - {id: c1, subject: X, expires: 2001-01-01}\n")
            reg.reload_if_changed()
            self.assertEqual(reg.voice_profile("signature_nila").id, "nila_en")              # expired consent

    def test_show_blocks_and_hot_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(CONTENT, tmp, dirs_exist_ok=True)
            reg = ContentRegistry.load(Path(tmp))
            talk = reg.program("talk_hour")
            self.assertEqual(sum(b.seconds for b in talk.show_blocks), 300)
            self.assertTrue(talk.needs_approval)
            p = Path(tmp) / "programs.yaml"
            p.write_text(p.read_text().replace("approval: required", "approval: auto"))
            self.assertTrue(reg.reload_if_changed())
            self.assertFalse(reg.program("talk_hour").needs_approval)
            p.write_text("programs: [ {broken")                                             # bad edit keeps old content
            self.assertFalse(reg.reload_if_changed())
            self.assertIsNotNone(reg.program("talk_hour"))

    def test_sponsor_rotation_respects_hourly_cap(self):
        picks = [self.reg.next_sponsor(AT, "talk_hour") for _ in range(4)]
        ids = [p.id for p in picks if p]
        self.assertEqual(sorted(ids), ["house_app", "house_requests", "house_requests"])
        self.assertIsNone(picks[-1])


class ContextAndTemplateTests(unittest.TestCase):
    def ctx(self, kind, **kw):
        base = dict(air_at=AT, next_track=NEXT, prev_track=PREV, weather=FakeWeather(), station={"name": "AI-RJ Radio"})
        base.update(kw)
        return builder.build(kind, **base)

    def test_builder_fields(self):
        c = self.ctx("back_announce", trivia=["Radio waves travel at the speed of light."],
                     news=[{"headline": "City opens new park", "source": "Wire"}], dedication=("Priya", "Hi Anna"))
        self.assertEqual(c["must_mention"], ["Paper Lanterns"])
        self.assertEqual(c["weather_info"]["temp_c"], 29)
        self.assertIn("City opens new park", c["allowed_facts"])
        self.assertIn("It opens with soft pads.", c["allowed_facts"])
        self.assertEqual(c["weekday"], "Saturday")
        self.assertEqual(self.ctx("link")["must_mention"], ["Neon Monsoon"])

    def test_template_covers_every_kind_and_passes_guardrails(self):
        t = StationTemplateLLM()
        cases = {
            "link": {}, "break": {}, "weather_time": {}, "back_announce": {},
            "news": {"news": [{"headline": "City opens new park", "source": "Wire"}]},
            "trivia": {"trivia": ["Radio waves travel at the speed of light."]},
            "dedication": {"dedication": ("Priya", "Happy birthday Anna!")},
            "station_id": {}, "promo": {"extra": {"promo": {"text": "Send a dedication from our website."}}},
            "disclosure": {"extra": {"disclosure_line": "Your host is an AI voice."}},
        }
        for kind, kw in cases.items():
            c = self.ctx(kind, **kw)
            s = t.generate(c, 40)
            self.assertTrue(s["text"], kind)
            self.assertLessEqual(rj.wc(s["text"]), 40, kind)
            for m in c["must_mention"]:
                self.assertIn(m, s["text"], kind)
            try:
                from guardrails.checker import check_script
            except ImportError:
                continue
            self.assertEqual(check_script(s, c, 40), [], f"{kind}: {s['text']}")

    def test_short_lines_are_extended_only_with_context_facts(self):
        from segments.spoken import extend_script, extension_lines
        try:
            from guardrails.checker import check_script
        except ImportError:
            check_script = rj.check_script
        c = self.ctx("weather_time")
        short = StationTemplateLLM().generate(c, 15)
        ext = extend_script(short, c, 25, 80, check_script)
        self.assertGreaterEqual(rj.wc(ext["text"]), rj.wc(short["text"]) + 20)
        self.assertTrue(ext["text"].startswith(short["text"].rstrip()))
        self.assertEqual(check_script(ext, c, 80), [])
        self.assertIn("The chance of rain is 20 percent.", ext["text"])                     # from weather_info
        self.assertLessEqual(ext["text"].count("29 degrees"), 1)                            # no repeated facts
        lines = [l for l, _ in extension_lines(self.ctx("news", news=[{"headline": "City opens new park", "source": "Wire"}]))]
        self.assertTrue(any("City opens new park" in l for l in lines))                    # headline recap
        nothing = {"kind": "station_id", "must_mention": [], "next_track": {"title": "x", "facts": []}}
        self.assertIsNone(extend_script({"text": "Hi."}, nothing, 10, 20, lambda s, c, w: ["blocked"]))

    def test_show_blocks_template(self):
        t = StationTemplateLLM()
        for block in ("back_announce", "topic", "listener_corner", "local_info", "trivia", "tease"):
            c = self.ctx("show_block", trivia=["Radio waves travel at the speed of light."],
                         dedication=("Priya", "Hi Anna"),
                         extra={"block": {"id": block}, "topic": "Plans for a lazy Sunday"})
            s = t.generate(c, 60)
            for m in c["must_mention"]:
                self.assertIn(m, s["text"], block)

    def test_user_prompt_has_kind_and_block_instructions(self):
        p = rj.build_user_prompt(self.ctx("news", news=[{"headline": "City opens new park", "source": "Wire"}]), 50, None)
        self.assertIn("attributed to its source", p)
        c = self.ctx("show_block", extra={"block": {"id": "topic", "prompt": "keep it light"}, "topic": "Rain",
                                          "previous_blocks": ["Welcome back."]})
        p = rj.build_user_prompt(c, 120, "too long")
        self.assertIn("Producer brief for this block: keep it light", p)
        self.assertIn("Welcome back.", p)
        self.assertIn("FIX THESE PROBLEMS", p)


class SourcesTests(unittest.TestCase):
    RSS = """<?xml version="1.0"?><rss><channel><title>Wire</title>
      <item><title>City opens a new public library downtown</title></item>
      <item><title>Rain expected across the coast this evening</title></item>
      <item><title>&lt;b&gt;Short&lt;/b&gt;</title></item></channel></rss>"""

    def test_parse_rss_and_atom(self):
        items = parse_feed(self.RSS, "Wire")
        self.assertEqual([i["headline"] for i in items],
                         ["City opens a new public library downtown", "Rain expected across the coast this evening"])
        atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><title>X</title>'
                '<entry><title>Metro line extension approved by council</title></entry></feed>')
        self.assertEqual(parse_feed(atom, "X")[0]["headline"], "Metro line extension approved by council")
        self.assertEqual(parse_feed("not xml", "X"), [])

    def test_newsfeed_disabled_and_cached(self):
        calls = []
        feed = NewsFeed([{"name": "Wire", "url": "u"}], enabled=True, fetch=lambda u: calls.append(u) or self.RSS)
        self.assertEqual(len(feed.headlines()), 2)
        feed.headlines()
        self.assertEqual(len(calls), 1)                                                     # cached
        self.assertEqual(NewsFeed([{"name": "Wire", "url": "u"}], enabled=False).headlines(), [])
        boom = NewsFeed([{"name": "Wire", "url": "u"}], enabled=True, fetch=lambda u: 1 / 0)
        self.assertEqual(boom.headlines(), [])                                              # failures -> no news

    def test_news_brief_needs_3_to_5_headlines_and_keeps_feed_summaries(self):
        rss = ("<rss><channel>" + "".join(
            f"<item><title>Headline number {i} about the city council</title>"
            f"<description>&lt;p&gt;Summary {i}: the council met on Monday to discuss parks.&lt;/p&gt;</description></item>"
            for i in range(7)) + "</channel></rss>")
        items = parse_feed(rss, "Wire", limit=7)
        self.assertEqual(items[0]["summary"], "Summary 0: the council met on Monday to discuss parks.")   # tags stripped
        feed = NewsFeed([{"name": "Wire", "url": "u"}], enabled=True, max_items=9, fetch=lambda u: rss)
        self.assertEqual((feed.min_items, feed.max_items), (3, 5))                          # clamped to 3..5
        self.assertEqual(len(feed.brief()), 5)
        two = NewsFeed([{"name": "Wire", "url": "u"}], enabled=True, fetch=lambda u: self.RSS)
        self.assertEqual(len(two.headlines()), 2)
        self.assertEqual(two.brief(), [])                                                   # < 3 -> no brief
        c = builder.build("news", air_at=AT, news=feed.brief())
        self.assertIn(items[0]["summary"], c["allowed_facts"])

    def test_trivia_prefers_today_and_avoids_repeats(self):
        tv = Trivia({"general": ["g1", "g2"], "on_this_day": {"10-10": ["today fact"]}}, rng=random.Random(1))
        self.assertEqual(tv.pick(AT.date()), ["today fact"])
        self.assertIn(tv.pick(AT.date())[0], ["g1", "g2"])                                  # today used -> general


class AdapterTests(unittest.TestCase):
    def test_anthropic_adapter_uses_schema_fallbacks_and_handles_refusal(self):
        sent = {}

        def create(**kw):
            sent.update(kw)
            if kw["messages"][0]["content"].count("REFUSE"):
                return types.SimpleNamespace(stop_reason="refusal", stop_details=types.SimpleNamespace(category="x"), content=[])
            text = json.dumps({"text": "Here's Neon Monsoon.", "emotion": "warm", "pace": "normal",
                               "pauses_after_ms": [], "used_facts": []})
            return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text=text)],
                                         usage=types.SimpleNamespace(input_tokens=700, output_tokens=40,
                                                                     cache_read_input_tokens=300))
        llm = rj.AnthropicLLM.__new__(rj.AnthropicLLM)
        llm.client = types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(create=create)))
        llm.model, llm.effort, llm.system = "claude-opus-5-5", "low", "SYS"
        ctx = builder.build("link", air_at=AT, next_track=NEXT)
        out = llm.generate(ctx, 20, None, system="PERSONA SYS")
        self.assertEqual(out["text"], "Here's Neon Monsoon.")
        self.assertEqual(sent["system"], "PERSONA SYS")
        self.assertEqual(sent["output_config"]["format"]["schema"], rj.SCRIPT_SCHEMA)
        self.assertEqual(sent["fallbacks"], "default")
        with self.assertRaises(RuntimeError):
            llm.generate({**ctx, "weather": "REFUSE"}, 20)
        self.assertEqual(rj.token_totals(PersonaLLM(llm)), (1000, 40))   # ENG-105, seen through the wrapper

    def test_persona_wrapper_passes_program_system_prompt(self):
        reg = ContentRegistry.load(CONTENT)
        seen = {}

        class Inner:
            name = "anthropic"
            def generate(self, ctx, mw, fb=None, system=None):
                seen["system"] = system
                return {"text": "x"}
        PersonaLLM(Inner(), reg).generate({"program": {"id": "night_owls"}}, 10)
        self.assertIn("RJ Arjun", seen["system"])
        self.assertEqual(make_script_llm("template").name, "template")


if __name__ == "__main__":
    unittest.main()
