"""Whole program, word for word: intro, a talk of about a minute after every song (carrying the topic on) and a
thank-you outro (programs/script_gen.draft_show, station._next_part, /script/generate-show and /script/show)."""
from __future__ import annotations

import datetime as dt
import re
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator"))

from programs import script_gen as sg  # noqa: E402
from programs import tamil_style as ts  # noqa: E402
from tts import prosody  # noqa: E402

from test_api import AUTH, HAVE_API, ApiTestBase  # noqa: E402

TOPIC = "The Magic of Childhood Memories"


def _letters(text: str) -> str:
    return re.sub(r"\{\w+\}", "", prosody.strip_tags(text))


class DraftShowTests(unittest.TestCase):
    def test_talk_count_follows_the_slot(self):
        self.assertEqual(sg.talks_for_slot(60), 10)               # (60 - 3) / (4.5 + 1)
        self.assertEqual(sg.talks_for_slot(120), 21)
        self.assertEqual(sg.talks_for_slot(60, every=2), 6)
        self.assertEqual(sg.talks_for_slot(5), 1)
        self.assertEqual(sg.talks_for_slot(1000), 24)              # capped

    def test_show_has_intro_one_talk_per_song_and_thank_you(self):
        for style, thanks in (("tamil", "நன்றி"), ("english", "Thank"), ("tanglish", "thanks")):
            with self.subTest(style=style):
                show = sg.draft_show(topic=TOPIC, language_style=style, count=10, seed=4)
                self.assertEqual(len(show["links"]), 10)
                self.assertIn(thanks, show["outro"])
                self.assertEqual(len(set(show["links"])), 10)       # every talk is different
                for talk in show["links"]:
                    self.assertIn("{song_title}", talk)             # names the song that just played
                    self.assertNotIn("\n---", talk)

    def test_tamil_talks_continue_the_topic_in_tamil_for_about_a_minute(self):
        show = sg.draft_show(topic=TOPIC, language_style="tamil", count=10, seed=4)
        for talk in show["links"]:
            self.assertIn("குழந்தைப் பருவ நினைவுகள்", talk)       # the topic, said in Tamil
            letters = [c for c in _letters(talk) if c.isalpha()]
            self.assertGreater(sum("஀" <= c <= "௿" for c in letters) / len(letters), 0.95)
            seconds = ts.tamil_chars(talk) / ts.TA_CHARS_PER_SEC   # + the song and station names at air time
            self.assertTrue(30 <= seconds <= 70, seconds)

    def test_lines_do_not_repeat_until_the_banks_are_used_up(self):
        talks = sg.draft_link_series(topic="rain", language_style="english", count=4, seed=9)
        sentences = [s for t in talks for s in re.split(r"(?<=[.!?])\s+", prosody.strip_tags(t)) if s]
        self.assertGreater(len(set(sentences)), len(sentences) * 0.85)

    def test_avoid_list_and_lengths(self):
        talks = sg.draft_link_series(topic="late-night melodies; no talk about rain", language_style="english",
                                     count=10, seed=1)
        self.assertFalse(any("rain" in t.lower() for t in talks))
        n = [len(sg.draft_link_series(topic="rain", language_style="tamil", length=L, count=1, seed=2)[0])
             for L in ("short", "medium", "long")]
        self.assertLess(n[0], n[1])
        self.assertLess(n[1], n[2])

    def test_parts_round_trip(self):
        self.assertEqual(sg.split_parts(sg.join_parts(["one talk", " two ", ""])), ["one talk", "two"])
        self.assertEqual(sg.split_parts("a\n---\nb\n-----\nc"), ["a", "b", "c"])
        self.assertEqual(sg.split_parts("no separators - a dash in text --- is fine"),
                         ["no separators - a dash in text --- is fine"])


class StationNextPartTests(unittest.TestCase):
    def setUp(self):
        from station import Station
        self.next_part = Station._next_part
        self.st = types.SimpleNamespace(slot="p@20:00")
        self.st._slot_key = lambda program, now: self.st.slot
        self.at = dt.datetime(2026, 12, 3, 20, 5)

    def test_links_read_the_next_talk_in_order_and_wrap(self):
        text = sg.join_parts(["talk one", "talk two", "talk three"])
        got = [self.next_part(self.st, None, "program_link", text, self.at) for _ in range(4)]
        self.assertEqual(got, ["talk one", "talk two", "talk three", "talk one"])

    def test_a_new_slot_starts_from_the_first_talk(self):
        text = sg.join_parts(["talk one", "talk two"])
        self.next_part(self.st, None, "program_link", text, self.at)
        self.st.slot = "p@next-day"
        self.assertEqual(self.next_part(self.st, None, "program_link", text, self.at), "talk one")

    def test_single_scripts_and_intro_are_read_whole(self):
        self.assertEqual(self.next_part(self.st, None, "program_link", "just one talk", self.at), "just one talk")
        text = sg.join_parts(["a", "b"])
        self.assertEqual(self.next_part(self.st, None, "program_intro", text, self.at), text)


@unittest.skipUnless(HAVE_API, "api dependencies not installed")
class ShowApiTests(ApiTestBase):
    def _prog(self):
        a = next(a for a in self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"] if a["programs"])
        return a["programs"][0]["id"]

    def test_generate_show(self):
        prog = self._prog()
        r = self.c.post(f"/api/admin/programs/{prog}/script/generate-show", headers=AUTH,
                        json={"brief": TOPIC, "language_style": "tamil", "length": "medium", "seed": 2})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(len(d["links"]), d["count"])
        self.assertEqual(d["count"], sg.talks_for_slot(d["slot_minutes"], talk_s=60))
        self.assertEqual((d["talk_seconds"], d["talk_every"], d["language_style"]), (60, 1, "tamil"))
        self.assertIn("நன்றி", d["outro"])

    def test_save_show_stores_three_scripts_and_talks_after_every_song(self):
        prog = self._prog()
        body = {"intro": "[warm] வணக்கம், இது {program_name} நிகழ்ச்சி.", "links": ["talk one about it", "talk two about it"],
                "outro": "Thank you for listening to {program_name}.", "language_style": "tamil", "talk_every": 1}
        r = self.c.put(f"/api/admin/programs/{prog}/script/show", headers=AUTH, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["talks"], 2)
        link = self.c.get(f"/api/admin/programs/{prog}/script?kind=link", headers=AUTH).json()
        self.assertEqual((link["source"], link["read_as_written"]), ("program", True))
        self.assertEqual(sg.split_parts(link["guidance"]), ["talk one about it", "talk two about it"])
        outro = self.c.get(f"/api/admin/programs/{prog}/script?kind=outro", headers=AUTH).json()
        self.assertIn("Thank you", outro["guidance"])
        if r.json()["talk_every_saved"]:
            progs = self.c.get("/api/admin/programs", headers=AUTH).json()
            items = progs if isinstance(progs, list) else progs.get("programs", [])
            self.assertEqual(next(p for p in items if p["id"] == prog)["talk_every_n_songs"], 1)

    def test_save_show_rejects_empty_talks(self):
        prog = self._prog()
        r = self.c.put(f"/api/admin/programs/{prog}/script/show", headers=AUTH,
                       json={"intro": "an intro long enough", "links": ["  ", "short"], "outro": "an outro long enough"})
        self.assertEqual(r.status_code, 422)

    def test_overview_lists_every_program_with_its_scripts_and_the_defaults(self):
        prog = self._prog()
        self.c.put(f"/api/admin/programs/{prog}/script/show", headers=AUTH,
                   json={"intro": "an intro long enough", "links": ["talk one about it", "talk two about it"],
                         "outro": "Thank you, an outro long enough"})
        d = self.c.get("/api/admin/program-scripts", headers=AUTH).json()
        self.assertEqual(set(d["defaults"]), {"intro", "link", "outro"})
        for p in d["programs"]:
            self.assertEqual(set(p["scripts"]), {"intro", "link", "outro"})
        mine = next(p for p in d["programs"] if p["id"] == prog)["scripts"]
        self.assertEqual({k: v["source"] for k, v in mine.items()}, dict.fromkeys(("intro", "link", "outro"), "program"))
        self.assertEqual((mine["link"]["talks"], mine["link"]["parts"]), (2, ["talk one about it", "talk two about it"]))
        self.assertTrue(mine["intro"]["read_as_written"])
        self.assertGreater(mine["intro"]["seconds_each"], 0)
        other = next((p for p in d["programs"] if p["id"] != prog), None)
        if other is not None:                                  # another program is untouched: not its own script
            self.assertNotEqual(other["scripts"]["link"]["source"], "program")

    def test_preview_reads_the_chosen_part(self):
        prog = self._prog()
        text = sg.join_parts(["This is the first talk.", "This is the second talk."])
        for part, want in ((None, "first"), (2, "second"), (9, "second")):
            with self.subTest(part=part):
                r = self.c.post(f"/api/admin/programs/{prog}/script/preview?kind=link", headers=AUTH,
                                json={"guidance": text, "read_as_written": True, "language_style": "english", "part": part})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIn(want, r.json()["text"])
                self.assertNotIn("---", r.json()["text"])


if __name__ == "__main__":
    unittest.main()
