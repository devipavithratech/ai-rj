"""MUSIC_SOURCE=feed: songs come from an external stream, the orchestrator queues only RJ breaks."""
import datetime as dt
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
from feed import FeedWatcher, clean_title  # noqa: E402
from library import Clock, Selector, Store  # noqa: E402
from station import Config, Station  # noqa: E402
from weather import Weather  # noqa: E402

from test_station import LIB, FakePlayout  # noqa: E402


class SpokenRenderer:
    def __init__(self):
        self.calls = []

    def plain(self, track):
        raise AssertionError("feed mode must not queue library songs")

    def spoken(self, kind, ctx, *, verbatim=None, bed=False, stinger=False):
        self.calls.append((kind, ctx))
        return Path(f"/r/{kind}.flac"), 10.0, {"script": verbatim or f"{kind} line", "llm": "template"}


class Titles:
    """Scripted ICY reader: the test sets `.now` to what the stream is playing."""
    def __init__(self, now=None):
        self.now = now

    def __call__(self, url):
        return self.now


def make_station(tmp, titles, **cfg_kw):
    cfg = Config(data_dir=Path(tmp), music_source="feed", feed_url="http://feed.example/;",
                 feed_first_break_s=0, **cfg_kw)
    (Path(tmp) / "rendered").mkdir(exist_ok=True)
    feed = FeedWatcher(cfg.feed_url, every_s=0, reader=titles)
    return Station(cfg, FakePlayout(), Selector(LIB, rng=random.Random(3)), Store(Path(tmp) / "s.db"),
                   Clock(["plain"]), SpokenRenderer(), Weather(static="29 degrees and clear"), None,
                   now_fn=lambda: dt.datetime(2026, 11, 27, 9, 0, 0), feed=feed)


class CleanTitleTests(unittest.TestCase):
    def test_site_tags_are_removed(self):
        self.assertEqual(clean_title("Pradeep Kumar, Nithyashri - Masstamilan.In - Kodi Aruvi-Masstamilan.In"),
                         ("Kodi Aruvi", "Pradeep Kumar, Nithyashri"))
        self.assertEqual(clean_title("A.R. Rahman - Roja (www.starmusiq.com)"), ("Roja", "A.R. Rahman"))
        self.assertEqual(clean_title("Just A Title"), ("Just A Title", ""))


class FeedModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_break_airs_at_the_song_change_and_names_the_ended_song(self):
        titles = Titles("Ilaiyaraaja - Ilaya Nila")
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, titles, feed_break_kinds="back_announce,station_id")
            try:
                self.assertEqual(await st.tick(), "idle")        # due, rendered, waiting for the song to end
                self.assertEqual(st.playout.items, [])
                self.assertIsNotNone(st._feed_slot)
                titles.now = "A.R. Rahman - Roja"
                self.assertEqual(await st.tick(), "filled")
                kinds = [i.kind for i in st.playout.items]
                self.assertEqual(kinds, ["back_announce"])       # no library song queued
                kind, ctx = st.renderer.calls[-1]
                self.assertEqual(ctx["prev_track"]["title"], "Ilaya Nila")
                self.assertEqual(ctx["prev_track"]["artist"], "Ilaiyaraaja")
                self.assertEqual(await st.tick(), "idle")        # next break only after FEED_BREAK_EVERY_S
                self.assertEqual(len(st.playout.items), 1)
            finally:
                st.close()

    async def test_two_song_changes_while_waiting_re_render_for_the_right_song(self):
        titles = Titles("X - One")
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, titles, feed_break_kinds="back_announce")
            try:
                await st.tick()                                   # prepared for "One"
                titles.now = "X - Two"
                st.feed.poll()                                    # "One" ended unseen by tick
                titles.now = "X - Three"
                self.assertEqual(await st.tick(), "filled")
                self.assertEqual(st.renderer.calls[-1][1]["prev_track"]["title"], "Two")
            finally:
                st.close()

    async def test_no_song_change_airs_after_max_wait_without_back_announce(self):
        titles = Titles("X - Endless Mix")
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, titles, feed_break_kinds="back_announce,station_id", feed_max_wait_s=0)
            try:
                self.assertEqual(await st.tick(), "filled")
                kinds = [i.kind for i in st.playout.items]
                self.assertEqual(kinds, ["station_id"])          # "That was ..." would be wrong mid-song
                self.assertNotIn("prev_track", st.renderer.calls[-1][1])
            finally:
                st.close()

    async def test_safe_mode_queues_nothing(self):
        titles = Titles("X - One")
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, titles)
            try:
                (Path(tmp) / "SAFE_MODE").touch()
                for t in ("X - One", "X - Two", "X - Three"):
                    titles.now = t
                    self.assertEqual(await st.tick(), "idle")
                self.assertEqual(st.playout.items, [])
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main()
