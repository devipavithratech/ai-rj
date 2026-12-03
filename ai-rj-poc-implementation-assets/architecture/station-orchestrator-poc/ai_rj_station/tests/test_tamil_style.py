"""AIRJ-132: Tamil / Tanglish script writing and speaking. No network and no paid APIs: the LLM and the TTS
engines are fakes.
Run: cd tests && python -m unittest test_tamil_style -v"""
from __future__ import annotations

import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))

import rj_poc as rj  # noqa: E402
from programs import tamil_style as ts  # noqa: E402
from tts.base import TTSEngine, VoiceProfile, write_wav  # noqa: E402
from tts.normalize_ta import normalize_ta  # noqa: E402
from tts.router import TTSRouter, prepare_tamil  # noqa: E402

from test_api import AUTH, HAVE_API, ApiTestBase  # noqa: E402

EXAMPLE_NAMES = ["மாலை மெட்டுகள்", "Nila", "Nenjukkul Peidhidum", "Harris Jayaraj"]
GOOD_TA = "வணக்கம் நண்பர்களே! இது மாலை மெட்டுகள், நான் உங்க நிலா. இன்னைக்கு சாயங்காலம் ரொம்ப அழகா இருக்கு."


def tamil_ctx(kind="program_intro", style="tamil", **extra):
    return {"kind": kind, "language_style": style, "program": {"id": "p1", "name": "மாலை மெட்டுகள்", "host": "Nila"},
            "persona_name": "Nila", "station_name": "AI-RJ Radio", "daypart": "evening", "local_time": "7:00 PM",
            **extra}


class PromptBlockTests(unittest.TestCase):
    def test_none_for_english_and_other_kinds(self):
        self.assertIsNone(ts.prompt_block("program_intro", "english", 40))
        self.assertIsNone(ts.prompt_block("program_intro", None, 40))
        self.assertIsNone(ts.prompt_block("link", "tamil", 40))          # music links keep their own prompt

    def test_tamil_block_has_guide_length_and_examples(self):
        b = ts.prompt_block("program_intro", "tamil", 26)
        self.assertIn("LANGUAGE: spoken Tamil", b)
        self.assertIn("LENGTH: about 10 seconds", b)
        self.assertIn(f"about {int(10 * ts.TA_CHARS_PER_SEC)} Tamil-script characters", b)
        self.assertIn("GOOD 1:", b)
        self.assertIn("BAD 1:", b)
        self.assertIn("WHY BAD:", b)

    def test_tanglish_and_every_program_kind(self):
        for kind in ("program_intro", "program_link", "program_outro", "program_talk"):
            for style in ("tamil", "tanglish"):
                with self.subTest(kind=kind, style=style):
                    b = ts.prompt_block(kind, style, 40)
                    self.assertIn("LANGUAGE:", b)
                    self.assertIn("GOOD 1:", b)            # program_talk borrows the intro examples
        self.assertIn("Tanglish", ts.prompt_block("program_link", "tanglish", 40))

    def test_style_case_insensitive(self):
        self.assertIsNotNone(ts.prompt_block("program_outro", "Tamil", 40))
        self.assertTrue(ts.is_tamil_style("TANGLISH"))
        self.assertFalse(ts.is_tamil_style("english"))

    def test_build_user_prompt_adds_the_block_only_for_tamil(self):
        ta = rj.build_user_prompt(tamil_ctx(), 40, None)
        en = rj.build_user_prompt(tamil_ctx(style="english"), 40, None)
        self.assertIn("LANGUAGE: spoken Tamil", ta)
        self.assertNotIn("LANGUAGE: spoken Tamil", en)
        self.assertIn("language style CONTEXT.language_style", ta)
        fb = rj.build_user_prompt(tamil_ctx(), 40, "tamil: romanised Tamil ['vanakkam']")
        self.assertIn("FIX THESE PROBLEMS FROM YOUR PREVIOUS ATTEMPT: tamil: romanised", fb)


class BudgetTests(unittest.TestCase):
    def test_budget_in_seconds_and_tamil_characters(self):
        self.assertEqual(ts.budget(26), (10, int(10 * ts.TA_CHARS_PER_SEC)))
        self.assertEqual(ts.budget(1)[0], 3)                       # floor of 3 seconds
        s, c = ts.budget(78)
        self.assertEqual(s, 30)
        self.assertEqual(c, int(30 * ts.TA_CHARS_PER_SEC))

    def test_measured_rate_default(self):
        self.assertAlmostEqual(ts.TA_CHARS_PER_SEC, 10.0, delta=3.0)


class RatioAndRomanisedTests(unittest.TestCase):
    def test_ratio(self):
        self.assertEqual(ts.tamil_ratio(GOOD_TA), 1.0)
        self.assertEqual(ts.tamil_ratio("Hello there friends"), 0.0)
        self.assertEqual(ts.tamil_ratio(""), 1.0)
        mixed = ts.tamil_ratio("இப்போ Nenjukkul Peidhidum பாட்டு")
        self.assertLess(mixed, 0.5)
        self.assertEqual(ts.tamil_ratio("இப்போ Nenjukkul Peidhidum பாட்டு", ["Nenjukkul Peidhidum"]), 1.0)

    def test_ratio_ignores_tags_and_variables(self):
        self.assertEqual(ts.tamil_ratio("[excited] வணக்கம்! {program_name} [pause 500ms]"), 1.0)

    def test_tamil_chars_counts_letters_only(self):
        self.assertEqual(ts.tamil_chars("நிலா நிலா"), 2 * len("நிலா"))
        self.assertEqual(ts.tamil_chars("Nila 123"), 0)

    def test_romanised_list_and_suffix(self):
        self.assertEqual(ts.romanised_words("Vanakkam nanbargale, romba nalla song"), ["vanakkam", "nanbargale", "romba", "nalla"])
        self.assertIn("sollunga", ts.romanised_words("ungal request sollunga"))
        self.assertIn("paakalaanga", ts.romanised_words("ellarum paakalaanga"))      # Tamil ending heuristic

    def test_english_and_allowed_names_are_fine(self):
        self.assertEqual(ts.romanised_words("Stay tuned, thanks for the love and the vibe"), [])
        self.assertEqual(ts.romanised_words("Kadhal Rojave by A.R. Rahman", ["Kadhal Rojave", "A.R. Rahman"]), [])
        self.assertEqual(ts.romanised_words("[calm] {rj_name}"), [])


class CheckTests(unittest.TestCase):
    def test_english_is_never_checked(self):
        self.assertEqual(ts.check("vanakkam 9:30", "english"), [])
        self.assertEqual(ts.check("", "tamil"), [])

    def test_good_examples_pass(self):
        for (kind, style), triples in ts.EXAMPLES.items():
            for i, (good, _bad, _why) in enumerate(triples):
                with self.subTest(kind=kind, style=style, i=i):
                    self.assertEqual(ts.check(good, style, allowed=EXAMPLE_NAMES, normalizer=normalize_ta), [])

    def test_bad_romanised_examples_fail(self):
        for (kind, style), triples in ts.EXAMPLES.items():
            for good, bad, why in triples:
                if "romanised" in why:
                    with self.subTest(kind=kind, style=style):
                        self.assertTrue(ts.check(bad, style, allowed=EXAMPLE_NAMES), bad)

    def test_ratio_thresholds(self):
        english = "Good evening everyone, welcome to the evening show with lovely melodies"
        self.assertTrue(any("Tamil script" in p for p in ts.check(english, "tamil")))
        self.assertTrue(any("Tamil script" in p for p in ts.check(english, "tanglish")))
        half = "இன்னைக்கு evening ரொம்ப special, அடுத்த song உங்களுக்காக"
        self.assertFalse(any("Tamil script" in p for p in ts.check(half, "tanglish")))   # >= 40 %
        self.assertTrue(any("Tamil script" in p for p in ts.check(half, "tamil")))       # < 70 %

    def test_digits_after_normalisation(self):
        self.assertEqual(ts.check("இப்போ 9:30 PM, 98.3 FM கேக்குறீங்க", "tamil", normalizer=normalize_ta), [])
        probs = ts.check("இப்போ 5G வேகத்துல பாட்டு", "tamil", normalizer=normalize_ta)
        self.assertTrue(any("digits" in p for p in probs), probs)
        self.assertFalse(any("digits" in p for p in ts.check("இப்போ 5G பாட்டு", "tamil")))  # no normaliser: skipped

    def test_too_long(self):
        long_text = GOOD_TA * 6
        self.assertTrue(any("too long" in p for p in ts.check(long_text, "tamil", max_words=26)))
        self.assertFalse(any("too long" in p for p in ts.check(GOOD_TA, "tamil", max_words=26)))

    def test_problems_are_prefixed(self):
        probs = ts.check("vanakkam friends 5G", "tamil", max_words=1, normalizer=normalize_ta)
        self.assertTrue(probs)
        self.assertTrue(all(p.startswith("tamil:") for p in probs))


class GuardrailIntegrationTests(unittest.TestCase):
    def check(self, text, ctx):
        from guardrails.checker import check_script
        return check_script({"text": text, "emotion": "warm", "used_facts": []}, ctx, 60, moderator=False)

    def test_tamil_script_passes_and_romanised_fails(self):
        self.assertEqual([p for p in self.check(GOOD_TA, tamil_ctx()) if p.startswith("tamil:")], [])
        probs = self.check("Vanakkam nanbargale! Inniku romba nalla paattu irukku.", tamil_ctx())
        self.assertTrue(any(p.startswith("tamil:") for p in probs), probs)

    def test_program_and_station_names_are_allowed(self):
        ctx = tamil_ctx(program={"id": "p", "name": "Kadhal Nila", "host": "RJ Nila"})
        probs = self.check("வணக்கம்! இது Kadhal Nila, நான் RJ Nila. இன்னைக்கு ரொம்ப அழகான பாட்டுகள் இருக்கு.", ctx)
        self.assertEqual([p for p in probs if p.startswith("tamil:")], [])

    def test_english_program_unaffected(self):
        probs = self.check("Good evening! Welcome to the show, lovely songs tonight.", tamil_ctx(style="english"))
        self.assertEqual([p for p in probs if p.startswith("tamil:")], [])


class RegenerateOnceThenTemplateTests(unittest.TestCase):
    class Llm:
        name = "fake"

        def __init__(self, replies):
            self.replies, self.calls = list(replies), []

        def generate(self, ctx, max_words, feedback=None):
            self.calls.append(feedback)
            return {"text": self.replies.pop(0), "emotion": "warm", "used_facts": []}

    class Template:
        def generate(self, ctx, max_words):
            return {"text": "வணக்கம்! அடுத்த பாட்டு.", "emotion": "warm", "used_facts": []}

    def run_gen(self, replies):
        from guardrails.checker import check_script
        llm = self.Llm(replies)
        chk = lambda s, c, m: check_script(s, c, m, moderator=False)    # noqa: E731
        script, source = rj.generate_script(llm, tamil_ctx(), 60, attempts=3, log=lambda *_: None, check=chk,
                                            fallback=self.Template())
        return llm, script, source

    def test_fixed_on_the_rewrite(self):
        llm, script, source = self.run_gen(["Vanakkam nanbargale! romba nalla paattu.", GOOD_TA])
        self.assertEqual(source, "fake")
        self.assertEqual(script["text"], GOOD_TA)
        self.assertIsNone(llm.calls[0])
        self.assertIn("tamil:", llm.calls[1])                         # the reason goes back to the writer

    def test_two_misses_then_template(self):
        bad = "Vanakkam nanbargale! romba nalla paattu."
        llm, script, source = self.run_gen([bad, bad, GOOD_TA])
        self.assertEqual(source, "template-fallback")
        self.assertEqual(len(llm.calls), 2)                           # one rewrite only, not three attempts
        self.assertEqual(script["text"], "வணக்கம்! அடுத்த பாட்டு.")


class Recorder(TTSEngine):
    name = "rec"

    def __init__(self):
        self.texts = []

    def available(self):
        return True

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None):
        self.texts.append(text)
        t = np.arange(int(rj.SR * 0.3)) / rj.SR
        return write_wav(Path(out_wav), 0.2 * np.sin(2 * np.pi * 220 * t))


class PrepareTamilTests(unittest.TestCase):
    LEX = {"AI-RJ Radio": "ஏ.ஐ ஆர்.ஜே ரேடியோ", "Nila": "நிலா"}

    def test_lexicon_then_normaliser_for_tamil_voices(self):
        prof = VoiceProfile("nila_ta", provider="rec", language="ta-IN", lexicon=self.LEX)
        out = prepare_tamil("[excited] AI-RJ Radio, 9:30 PM, RJ Nila", prof)
        self.assertEqual(out, "[excited] ஏ.ஐ ஆர்.ஜே ரேடியோ, இரவு ஒன்பது முப்பது, ஆர்.ஜே நிலா")

    def test_other_languages_untouched(self):
        prof = VoiceProfile("nila_en", provider="rec", language="en-IN", lexicon=self.LEX)
        self.assertEqual(prepare_tamil("AI-RJ Radio at 9:30 PM", prof), "AI-RJ Radio at 9:30 PM")

    def test_router_sends_spoken_tamil_to_the_engine(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        eng = Recorder()
        router = TTSRouter([eng], fallback_dir=tmp / "fb", extra_fallback=(), rng=random.Random(1))
        prof = VoiceProfile("nila_ta", provider="rec", language="ta-IN", fallback=[], lexicon=self.LEX)
        router.synthesize("வணக்கம்! இப்போ 98.3 FM, Nila.", prof, tmp)
        spoken = " ".join(eng.texts)
        self.assertNotRegex(spoken, r"\d")
        self.assertIn("தொண்ணூற்றி எட்டு புள்ளி மூன்று", spoken)
        self.assertIn("நிலா", spoken)

    def test_station_lexicon_file_loads_and_is_tamil(self):
        import yaml
        lex = yaml.safe_load((ROOT / "content" / "lexicon" / "ta.yaml").read_text(encoding="utf-8"))
        self.assertIn("AI-RJ Radio", lex)
        for k, v in lex.items():
            spoken = v if isinstance(v, str) else v.get("sub", "")
            self.assertGreaterEqual(ts.tamil_ratio(spoken), 0.9, k)

    def test_tamil_voices_reference_the_lexicon(self):
        import yaml
        voices = yaml.safe_load((ROOT / "content" / "voices.yaml").read_text(encoding="utf-8"))["voices"]
        for vid in ("nila_ta", "arjun_ta", "nila_ta_sarvam", "arjun_ta_sarvam"):
            with self.subTest(vid=vid):
                self.assertEqual(voices[vid].get("lexicon"), "ta")
        self.assertEqual(voices["nila_ta_sarvam"]["provider"], "sarvam")
        self.assertEqual(voices["nila_ta_sarvam"]["fallback"][0], "edge")


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class LexiconApiTests(ApiTestBase):
    def test_get_returns_station_lexicon(self):
        r = self.c.get("/api/admin/lexicon?name=ta", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertTrue(d["exists"])
        self.assertIn("ta", d["names"])
        self.assertIn("AI-RJ Radio", d["entries"])

    def test_missing_lexicon_is_empty(self):
        d = self.c.get("/api/admin/lexicon?name=xx", headers=AUTH).json()
        self.assertEqual((d["exists"], d["entries"]), (False, {}))

    def test_put_saves_backs_up_audits_and_reloads(self):
        orig = (self.content / "lexicon" / "ta.yaml").read_text(encoding="utf-8")
        r = self.c.put("/api/admin/lexicon?name=ta", json={"entries": {"Usha": "உஷா", " ": "x", "Blank": " "}},
                       headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["entries"], {"Usha": "உஷா"})            # empty keys / values dropped
        import yaml
        saved = yaml.safe_load((self.content / "lexicon" / "ta.yaml").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"Usha": "உஷா"})
        backups = list((self.data / "content_history").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), orig)
        self.assertIn("lexicon.save", [a["action"] for a in self.store.audit_log()])
        self.assertTrue(any(json.loads(p.read_text())["cmd"] == "reload_content"
                            for p in (self.data / "commands").glob("*.json")))
        self.assertEqual(self.c.get("/api/admin/lexicon?name=ta", headers=AUTH).json()["entries"], {"Usha": "உஷா"})

    def test_put_rejects_bad_input(self):
        bad = [{"entries": {"a\nb": "x"}}, {"entries": {"a": "x" * 201}}, {"entries": {"k" * 81: "x"}}, {}]
        for body in bad:
            with self.subTest(body=str(body)[:40]):
                self.assertEqual(self.c.put("/api/admin/lexicon?name=ta", json=body, headers=AUTH).status_code, 422)
        self.assertEqual(self.c.put("/api/admin/lexicon?name=../x", json={"entries": {}}, headers=AUTH).status_code, 422)

    def test_permissions(self):
        import auth
        from test_onair import CSRF
        from fastapi.testclient import TestClient
        for role, get_ok, put_ok in (("viewer", 200, 403), ("rj", 403, 403), ("program_manager", 200, 200)):
            email = f"{role}@radio.fm"
            auth.create_user(self.ctx, email=email, name=role.title(), role=role, password="Passw0rd-long!",
                             actor="test", must_change_password=False)
            cl = TestClient(self.app)
            self.addCleanup(cl.close)
            self.assertEqual(cl.post("/api/auth/login", json={"email": email, "password": "Passw0rd-long!"},
                                     headers=CSRF).status_code, 200)
            with self.subTest(role=role):
                self.assertEqual(cl.get("/api/admin/lexicon?name=ta", headers=CSRF).status_code, get_ok)
                self.assertEqual(cl.put("/api/admin/lexicon?name=ta", json={"entries": {"A": "ஏ"}},
                                        headers=CSRF).status_code, put_ok)


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class VoiceChoiceApiTests(ApiTestBase):
    def test_airjs_lists_every_voice_with_ready_flag(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"SARVAM_API_KEY": "", "SARVAM_API_KEY_FILE": ""}):
            d = self.c.get("/api/admin/airjs", headers=AUTH).json()
        v = {x["id"]: x for x in d["voices"]}
        self.assertIn("nila_ta_sarvam", v)
        self.assertFalse(v["nila_ta_sarvam"]["ready"])
        self.assertTrue(v["nila_ta"]["ready"])
        with mock.patch.dict(os.environ, {"SARVAM_API_KEY": "test-not-a-real-key"}):
            d = self.c.get("/api/admin/airjs", headers=AUTH).json()
        self.assertTrue({x["id"]: x for x in d["voices"]}["nila_ta_sarvam"]["ready"])
        progs = [p for a in d["airjs"] for p in a["programs"]]
        self.assertTrue(progs and all("voice" in p for p in progs))

    def test_program_voice_can_be_set_to_sarvam(self):
        a = next(a for a in self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"] if a["programs"])
        prog = a["programs"][0]
        r = self.c.put(f"/api/admin/programs/{prog['id']}/airj", json={"persona": a["id"], "voice": "nila_ta_sarvam"},
                       headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["voice"], "nila_ta_sarvam")

    def test_preview_rejects_unknown_voice(self):
        a = next(a for a in self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"] if a["programs"])
        prog = a["programs"][0]
        r = self.c.post(f"/api/admin/programs/{prog['id']}/script/preview?kind=intro",
                        json={"guidance": "Welcome listeners to the show.", "voice": False, "voice_id": "nope"},
                        headers=AUTH)
        self.assertEqual(r.status_code, 422, r.text)


class RendererVoiceOverrideTests(unittest.TestCase):
    def test_voice_override_picks_that_profile(self):
        from programs.registry import ContentRegistry
        from station import Config, Renderer
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copytree(ROOT / "content", tmp / "content")
        shutil.copyfile(ROOT / "tests" / "data" / "programs_station.yaml", tmp / "content" / "programs.yaml")
        reg = ContentRegistry(tmp / "content")
        prog = next(p for p in reg.programs if (p.voice or "").endswith("_ta"))
        cfg = Config.from_env()
        r = Renderer(cfg, None, reg, TTSRouter([Recorder()], extra_fallback=()), None)
        base = r.voice({"program": {"id": prog.id}, "kind": "program_intro"})
        over = r.voice({"program": {"id": prog.id}, "kind": "program_intro", "voice_override": "nila_ta_sarvam"})
        unknown = r.voice({"program": {"id": prog.id}, "kind": "program_intro", "voice_override": "nope"})
        self.assertNotEqual(base.voice.id, "nila_ta_sarvam")
        self.assertEqual(over.voice.id, "nila_ta_sarvam")
        self.assertEqual(over.voice.provider, "sarvam")
        self.assertEqual(unknown.voice.id, base.voice.id)


class TamilTemplateTests(unittest.TestCase):
    def test_tamil_program_templates_pass_the_tamil_qa(self):
        from llm.template import StationTemplateLLM
        t = StationTemplateLLM()
        prev = {"title": "Munbe Vaa", "artist": "A.R. Rahman", "facts": []}
        for kind in ("program_intro", "program_talk", "program_link", "program_outro"):
            for style in ("tamil", "tanglish"):
                with self.subTest(kind=kind, style=style):
                    ctx = tamil_ctx(kind, style, station={"name": "AI-RJ Radio"},
                                    prev_track=prev if kind == "program_link" else None)
                    text = t.generate(ctx, 45)["text"]
                    allowed = ["மாலை மெட்டுகள்", "AI-RJ Radio", "Munbe Vaa"]
                    self.assertEqual(ts.check(text, style, allowed=allowed, max_words=45, normalizer=normalize_ta), [], text)
        link = t.generate(tamil_ctx("program_link", station={"name": "X"}, prev_track=prev), 45)["text"]
        self.assertIn("Munbe Vaa", link)

    def test_english_programs_keep_the_english_template(self):
        from llm.template import StationTemplateLLM
        text = StationTemplateLLM().generate(tamil_ctx("program_intro", "english", station={"name": "X"}), 45)["text"]
        self.assertIn("Welcome to", text)


class TamilEvalTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import tamil_eval
        self.te = tamil_eval
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_golden_set_has_20_valid_cases(self):
        cases = self.te.load_cases()
        self.assertEqual(len(cases), 20)
        self.assertEqual(len({c["id"] for c in cases}), 20)
        kinds = {c["kind"] for c in cases}
        self.assertTrue({"program_intro", "program_link", "program_outro"} <= kinds)
        self.assertEqual({c["language_style"] for c in cases}, {"tamil", "tanglish"})
        for c in cases:
            with self.subTest(case=c["id"]):
                self.assertTrue(c["program"]["name"] and c.get("listen_for"))
                if c["kind"] == "program_link":
                    self.assertTrue(c["prev_track"]["title"])

    def test_offline_run_writes_the_sheet(self):
        rows = self.te.evaluate(self.te.load_cases(), llm_kind="template", voice_id="nila_ta", tts_mode="auto",
                                audio_dir=None)
        self.assertEqual(len(rows), 20)
        self.assertEqual([r["id"] for r in rows if r["problems"]], [])
        self.assertTrue(all(not __import__("re").search(r"\d", r["spoken"]) for r in rows))
        out = self.te.write_html(rows, self.tmp / "sheet.html", voice_id="nila_ta", llm_kind="template")
        page = out.read_text(encoding="utf-8")
        self.assertIn("20 of 20 cases pass", page)
        self.assertIn("link_arr_tamil", page)

    def test_failing_writer_and_mocked_voice(self):
        class Bad:
            name = "fake"

            def generate(self, ctx, max_words, feedback=None):
                return {"text": "Vanakkam nanbargale! romba nalla paattu.", "emotion": "warm", "used_facts": []}

        eng = Recorder()
        router = TTSRouter([eng], extra_fallback=(), rng=random.Random(1))
        prof = VoiceProfile("nila_ta", provider="rec", language="ta-IN", fallback=[])
        case = self.te.load_cases()[0]
        class PassGuard:                                      # lets the bad script through, so the QA sees it
            fallback = None

            @staticmethod
            def check(script, ctx, max_words):
                return []

        rows = self.te.evaluate([case], llm_kind="fake", voice_id="nila_ta", tts_mode="auto",
                                audio_dir=self.tmp / "audio", writer=(Bad(), PassGuard()), voice=(prof, router))
        r = rows[0]
        self.assertEqual(r["writer"], "fake")
        self.assertTrue(any("romanised" in p for p in r["problems"]))
        self.assertEqual(r["engine"], "rec")
        self.assertTrue(r["audio"].exists())
        self.assertGreater(r["seconds"], 0)
        self.assertEqual(self.te.main(["--llm", "template", "--no-audio", "--out", str(self.tmp / "m.html"),
                                       "--only", "link_arr_tamil"]), 0)


class TamilPaddingTests(unittest.TestCase):
    def test_tamil_talk_is_padded_in_tamil(self):
        from segments.spoken import extend_script, extension_lines
        ctx = tamil_ctx("program_link", station={"name": "AI-RJ Radio"}, local_time="10:56 AM",
                        prev_track={"title": "Ala Bolelo", "artist": "Anirudh Ravichander", "facts": ["An English fact."]})
        lines = [l for l, _ in extension_lines(ctx)]
        self.assertTrue(lines)
        self.assertFalse(any("The time is" in l or "Stay with us" in l or "English fact" in l for l in lines))
        from guardrails.checker import check_script
        chk = lambda s, c, m: check_script(s, c, m, moderator=False)    # noqa: E731
        out = extend_script({"text": "இப்போ கேட்டது Ala Bolelo. அடுத்த பாட்டு இதோ.", "used_facts": []}, ctx, 20, 80, check=chk)
        self.assertIsNotNone(out)
        self.assertNotIn("The time is", out["text"])
        self.assertIn("நேரம்", out["text"])
        self.assertNotRegex(normalize_ta(out["text"]), r"\d")

    def test_english_talk_keeps_english_padding(self):
        from segments.spoken import extension_lines
        lines = [l for l, _ in extension_lines(tamil_ctx("program_link", "english", local_time="10:56 AM"))]
        self.assertIn("The time is 10:56 AM.", lines)


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class GenerateGuidanceApiTests(ApiTestBase):
    def test_generate_returns_language_topic_and_avoid(self):
        a = next(a for a in self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"] if a["programs"])
        prog = a["programs"][0]["id"]
        brief = "late-night melodies; no talk about stars, rain and old memories"
        for style in ("english", "tamil", "tanglish"):
            with self.subTest(style=style):
                r = self.c.post(f"/api/admin/programs/{prog}/script/generate?kind=intro", headers=AUTH,
                                json={"brief": brief, "language_style": style, "read_as_written": False, "length": "medium"})
                self.assertEqual(r.status_code, 200, r.text)
                d = r.json()
                self.assertEqual((d["mode"], d["language_style"]), ("guidance", style))
                self.assertEqual((d["topic"], d["avoid"]), ("late-night melodies", "stars, rain and old memories"))
                if style == "english":
                    self.assertIn("Do not talk about: stars, rain and old memories.", d["text"])
                else:
                    self.assertIn("இதைப் பத்தி பேச வேண்டாம்", d["text"])
        r = self.c.post(f"/api/admin/programs/{prog}/script/generate?kind=intro", headers=AUTH,
                        json={"brief": brief, "language_style": "tamil", "read_as_written": True, "seed": 3})
        d = r.json()
        self.assertEqual(d["mode"], "script")
        self.assertNotIn("stars", d["text"])


if __name__ == "__main__":
    unittest.main()
