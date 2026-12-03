"""Script generator (programs/script_gen.py) and per-program script isolation (programs/onair.py)."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orchestrator"))

from programs import script_gen as sg  # noqa: E402
from programs.onair import spoken_text  # noqa: E402
from tts import prosody  # noqa: E402

VALUES = {"program_name": "தென்றல் கானம்", "rj_name": "Nila", "time": "9:00 PM", "day": "Monday", "mood": "melody",
          "song_title": "Song", "artist": "Artist", "station_name": "Arffy FM", "live_title": ""}


class DraftScriptTests(unittest.TestCase):
    def test_every_kind_style_length_gives_clean_taggable_text(self):
        for kind in sg.KINDS:
            for style in sg.STYLES:
                for length in sg.LENGTHS:
                    text = sg.draft_script(kind, topic="stars and old memories", language_style=style,
                                           emotion="excited", length=length, seed=1)
                    self.assertTrue(text.strip(), (kind, style, length))
                    self.assertTrue(text.startswith("[excited]"))
                    runs = prosody.parse_tags(text, "warm")
                    self.assertTrue(all(r.emotion in prosody.EMOTIONS for r in runs))
                    filled = spoken_text(prosody.strip_tags(text), VALUES)
                    self.assertNotIn("{", filled, (kind, style, length))

    def test_topic_is_woven_in_and_sanitised(self):
        text = sg.draft_script("intro", topic="  [calm] rain {x} songs. ", language_style="english", seed=3)
        self.assertIn("rain x songs", text)
        self.assertNotIn("[calm] rain", text)

    def test_no_topic_skips_topic_lines(self):
        text = sg.draft_script("intro", topic="", language_style="english", length="short", seed=2)
        self.assertNotIn("talking about", text)
        self.assertNotIn("special today", text)

    def test_soft_emotion_stays_soft_and_seed_is_repeatable(self):
        a = sg.draft_script("intro", topic="night", emotion="calm", length="long", seed=7)
        self.assertEqual(a, sg.draft_script("intro", topic="night", emotion="calm", length="long", seed=7))
        self.assertEqual({r.emotion for r in prosody.parse_tags(a, "warm") if r.text}, {"calm"})
        self.assertIn("[pause]", a)

    def test_guidance_mentions_topic_mood_and_language(self):
        g = sg.draft_guidance("link", topic="friendship", emotion="happy", language_style="tanglish")
        self.assertIn("friendship", g)
        self.assertIn("Mood: happy", g)
        self.assertIn("Chennai", g)
        self.assertNotIn("[", g)


class BriefAndLanguageTests(unittest.TestCase):
    BRIEF = "late-night melodies; no talk about stars, rain and old memories"

    def test_split_brief(self):
        cases = {
            self.BRIEF: ("late-night melodies", "stars, rain and old memories"),
            "friendship but don't mention breakups": ("friendship", "breakups"),
            "avoid politics. monsoon songs": ("monsoon songs", "politics"),
            "talk about the stars": ("the stars", ""),
            "no stars": ("", "stars"),
            "Do not discuss cricket; festival songs": ("festival songs", "cricket"),
            "": ("", ""),
            "nostalgia": ("nostalgia", ""),          # a word starting with "no" is not a negation
        }
        for brief, want in cases.items():
            with self.subTest(brief=brief):
                self.assertEqual(sg.split_brief(brief), want)

    def test_guidance_keeps_avoid_out_of_the_topic(self):
        g = sg.draft_guidance("intro", topic=self.BRIEF, language_style="english")
        self.assertIn("The main topic is: late-night melodies.", g)
        self.assertIn("Do not talk about: stars, rain and old memories.", g)
        self.assertNotIn("no stars", g)

    def test_guidance_is_written_in_the_chosen_language(self):
        from programs.tamil_style import tamil_ratio
        en = sg.draft_guidance("intro", topic=self.BRIEF, language_style="english")
        ta = sg.draft_guidance("intro", topic=self.BRIEF, language_style="tamil")
        tg = sg.draft_guidance("intro", topic=self.BRIEF, language_style="tanglish")
        self.assertEqual(tamil_ratio(en), 0.0)
        self.assertGreater(tamil_ratio(ta, ["late-night melodies", "stars, rain and old memories"]), 0.85)
        self.assertTrue(0.3 < tamil_ratio(tg, ["late-night melodies", "stars, rain and old memories"]) < 0.9)
        self.assertIn("இதைப் பத்தி பேச வேண்டாம்: stars, rain and old memories.", ta)
        self.assertIn("தமிழ் எழுத்தில் மட்டும்", ta)

    def test_every_kind_style_and_length_keeps_variables(self):
        for kind in sg.KINDS:
            for style in sg.STYLES:
                for length in sg.LENGTHS:
                    with self.subTest(kind=kind, style=style, length=length):
                        g = sg.draft_guidance(kind, topic="", language_style=style, length=length)
                        self.assertNotIn("{t}", g)
                        self.assertNotIn("{a}", g)
                        self.assertNotIn("[", g)
                        self.assertIn(sg.SECONDS[kind], g)
                        self.assertIn("{program_name}" if kind != "intro" or style else "", g)

    def test_word_for_word_script_never_reads_the_avoid_list(self):
        for seed in range(10):
            text = sg.draft_script("intro", topic=self.BRIEF, language_style="tamil", seed=seed)
            self.assertNotIn("stars", text)
            self.assertNotIn("rain", text)


class TopicContentTests(unittest.TestCase):
    """Generate writes what the RJ says ABOUT the topic, in the chosen language (not instructions)."""

    @staticmethod
    def _tamil_share(text):
        letters = [c for c in re.sub(r"\{\w+\}", "", prosody.strip_tags(text)) if c.isalpha()]
        return sum("஀" <= c <= "௿" for c in letters) / max(1, len(letters))

    def test_tamil_script_talks_about_the_topic_in_tamil(self):
        text = sg.draft_script("intro", topic="The Magic of Childhood Memories", language_style="tamil", seed=1)
        self.assertIn("குழந்தைப் பருவ நினைவுகள்", text)          # the topic said in Tamil
        self.assertNotIn("Magic", text)
        self.assertNotIn("பழைய நினைவுகள், குழந்தை", text)
        self.assertGreater(self._tamil_share(text), 0.9)
        body = [sg_line for th in sg.match_themes("childhood memories") for sg_line in th["tamil"]]
        self.assertTrue(any(line in text for line in body))       # real content, not just the title
        self.assertNotIn("வரவேற்கவும்", text)                    # not instructions ("welcome the listeners")

    def test_english_and_tanglish_keep_the_producers_words(self):
        for style in ("english", "tanglish"):
            text = sg.draft_script("intro", topic="The Magic of Childhood Memories", language_style=style, seed=1)
            self.assertIn("The Magic of Childhood Memories", text, style)

    def test_avoid_list_skips_those_themes(self):
        for seed in range(10):
            text = sg.draft_script("intro", topic="late-night melodies; no talk about stars, rain and old memories",
                                   language_style="tamil", length="long", seed=seed)
            for th in sg.THEMES:
                if th["title"]["tamil"] in ("மழை", "பழைய நினைவுகள்"):
                    self.assertFalse(any(line in text for line in th["tamil"]), seed)

    def test_unknown_topic_still_gets_talk_and_lengths_grow(self):
        text = sg.draft_script("intro", topic="cricket world cup", language_style="english", seed=2)
        self.assertGreaterEqual(text.count("cricket world cup"), 2)
        n = [len(sg.draft_script("intro", topic="rain songs", language_style="tamil", length=L, seed=3)) for L in sg.LENGTHS]
        self.assertLess(n[0], n[1]); self.assertLess(n[1], n[2])

    def test_at_most_one_question_and_it_comes_last(self):
        for seed in range(20):
            for length in ("medium", "long"):
                lines = sg.topic_lines("childhood memories", style="tamil", n=sg.BODY_LINES["intro"][sg.LENGTHS[length]],
                                       rng=sg.random.Random(seed))
                self.assertLessEqual(sum("?" in s for s in lines), 1)
                self.assertTrue(all("?" not in s for s in lines[:-1]))

    def test_every_theme_has_three_lines_per_style(self):
        for th in sg.THEMES:
            for style in sg.STYLES:
                self.assertEqual(len(th[style]), 3, (th["keys"], style))
                self.assertTrue(all("{" not in line for line in th[style]))
            self.assertGreater(self._tamil_share(th["title"]["tamil"]), 0.99)


class ScriptIsolationTests(unittest.TestCase):
    def setUp(self):
        import sqlalchemy as sa
        from models.db import metadata, programs
        from programs.onair import OnAirRepo
        self.engine = sa.create_engine("sqlite://")
        metadata.create_all(self.engine)
        with self.engine.begin() as c:
            for slug in ("a", "b"):
                c.execute(programs.insert().values(slug=slug, name=slug.upper(), mode="ai_rj", music_source="library",
                                                   enabled=True, priority=0, persona="rj_nila", voice="nila_ta",
                                                   approval="auto", created_at=sa.func.now()))
        self.repo = OnAirRepo(self.engine)

    def test_program_script_does_not_leak_and_default_can_be_removed(self):
        self.repo.set_script("a", guidance="Only for program A, please.", kind="intro")
        self.assertEqual(self.repo.get_script("a")["source"], "program")
        self.assertEqual(self.repo.get_script("b")["source"], "built-in")
        self.repo.set_script(None, guidance="Station-wide default text.", kind="intro")
        self.assertEqual(self.repo.get_script("b")["source"], "default")
        self.assertEqual(self.repo.get_script("a")["guidance"], "Only for program A, please.")
        self.repo.reset_default_script("intro")
        self.assertEqual(self.repo.get_script("b")["source"], "built-in")
        self.assertEqual(self.repo.get_script("a")["source"], "program")


if __name__ == "__main__":
    unittest.main()
