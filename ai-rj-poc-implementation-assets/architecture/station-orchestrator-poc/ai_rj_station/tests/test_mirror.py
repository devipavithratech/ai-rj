"""Mirror mode (MUSIC_SOURCE=mirror): the live stream's state is only a signal - its RJ talking -> our AI RJ
talks (program script), a song on it -> one of our local songs plays. Program-driven fallback, song
precedence, restart, now-playing, the 0006 migration."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "tests"))

from feed import FeedWatcher, LiveSignal, is_rj_title  # noqa: E402
from library import Clock, Selector  # noqa: E402
from library_scan import scan  # noqa: E402
from models.store import Store  # noqa: E402
from programs.onair import OnAirRepo  # noqa: E402
from programs.registry import Program  # noqa: E402
from station import Config, Station  # noqa: E402
from weather import Weather  # noqa: E402

from test_onair import TalkRenderer, make_music  # noqa: E402
from test_station import LIB, FakePlayout  # noqa: E402

ALL = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Live:
    """A scripted live stream: `.title` is what its ICY metadata says; `.down` makes reads fail."""

    def __init__(self, title="Anirudh - Live Song"):
        self.title, self.down, self.t = title, False, 1000.0

    def reader(self, url):
        if self.down:
            raise OSError("unreachable")
        return self.title

    def clock(self):
        return self.t


def program(pid="kadhal_nila", name="Kadhal Nila", start="18:00", end="19:00", **kw):
    return Program.from_dict({"id": pid, "name": name, "persona": "rj_nila", "voice": "nila_ta",
                              "schedule": [{"days": ALL, "start": start, "end": end}], **kw})


class SignalTests(unittest.TestCase):
    def make(self, title):
        live = Live(title)
        sig = LiveSignal(FeedWatcher("http://live/;", every_s=0, reader=live.reader, clock=live.clock),
                         debounce_s=5, rj_min_s=20, songs_only_max_s=1800)
        return live, sig

    def step(self, live, sig, seconds, n=1):
        for _ in range(n):
            live.t += seconds
            sig.poll()

    def test_rj_titles(self):
        self.assertTrue(is_rj_title("RJ JanaaniShree"))
        self.assertTrue(is_rj_title("Rj Radhikka Anand"))
        self.assertFalse(is_rj_title("Anirudh - RJ Song"))
        self.assertFalse(is_rj_title("Megam Karukkuthu.mp3"))

    def test_debounce_and_states(self):
        live, sig = self.make("Anirudh - Song One")
        sig.poll()
        self.assertIsNone(sig.state)                       # not held long enough yet
        self.step(live, sig, 3, 2)
        self.assertEqual(sig.state, "song")
        self.assertTrue(sig.usable())
        live.title = "RJ JanaaniShree"
        self.step(live, sig, 2)
        self.assertEqual(sig.state, "song")                # a 2 s blip does not count
        self.step(live, sig, 3, 2)
        self.assertTrue(sig.rj_talking)
        live.title = ""                                    # empty title: still the RJ (already talking)
        self.step(live, sig, 5, 6)
        self.assertTrue(sig.rj_talking)

    def test_empty_title_for_long_means_rj(self):
        live, sig = self.make("Anirudh - Song One")
        self.step(live, sig, 3, 3)
        live.title = ""
        self.step(live, sig, 5, 3)
        self.assertEqual(sig.state, "song")                # 15 s of nothing: not yet
        self.step(live, sig, 5, 3)
        self.assertTrue(sig.rj_talking)

    def test_unusable_when_down_or_songs_only(self):
        live, sig = self.make("Anirudh - Song One")
        self.step(live, sig, 3, 3)
        self.assertTrue(sig.usable())
        live.down = True
        self.step(live, sig, 30, 3)
        self.assertFalse(sig.usable())                     # unreachable > 60 s
        live.down = False
        self.step(live, sig, 3, 2)
        self.assertTrue(sig.usable())
        self.step(live, sig, 600, 4)
        self.assertFalse(sig.usable())                     # only songs for > 30 min: no RJ breaks to follow


class MirrorFlowTests(unittest.IsolatedAsyncioTestCase):
    def make(self, renderer=None, prog=None, live=None, **cfg_kw):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp / "s.db")
        self.addCleanup(self.store.close)
        (self.tmp / "rendered").mkdir()
        scan(make_music(self.tmp / "music"), self.store.engine)
        self.onair = OnAirRepo.from_store(self.store)
        self.live = live or Live()
        self.prog = prog or program(music_folder="love")
        return self.station(renderer, **cfg_kw)

    def station(self, renderer=None, **cfg_kw):
        cfg = Config(data_dir=self.tmp, music_source="mirror", feed_url="http://live/;", **cfg_kw)
        sig = LiveSignal(FeedWatcher("http://live/;", every_s=0, reader=self.live.reader, clock=self.live.clock),
                         debounce_s=5, rj_min_s=20)
        self.now = dt.datetime(2026, 11, 27, 18, 5)
        st = Station(cfg, FakePlayout(), Selector(LIB, rng=random.Random(1)), self.store, Clock(["plain"]),
                     renderer or TalkRenderer(), Weather(static="29 degrees"), None, now_fn=lambda: self.now,
                     onair=self.onair, signal=sig)
        st._program = lambda t: self.prog
        return st

    async def tick(self, st, advance=3.0):
        self.live.t += advance
        r = await st.tick()
        if st._sel_task is not None:
            await asyncio.gather(st._sel_task, return_exceptions=True)
        return r

    async def next_item(self, st):
        """End what is on air, then tick until the next item is pushed; return it."""
        for i, it in enumerate(st.playout.items):
            st._off_air(i + 1, it)
        st.playout.items.clear()
        for _ in range(4):
            await self.tick(st)
            if st.playout.items:
                return st.playout.items[0]
        return None

    async def settle(self, st, ticks=3):
        """Let the live signal settle (no station decisions)."""
        for _ in range(ticks):
            self.live.t += 3.0
            st.signal.poll()

    async def test_live_signal_drives_talk_and_songs(self):
        st = self.make()
        await self.settle(st)                               # signal settles on "song"
        first = await self.next_item(st)
        self.assertEqual(first.kind, "program_intro")       # the intro always airs once at program start
        kind, ctx = st.renderer.calls[-1]
        self.assertEqual(kind, "program_intro")
        self.assertIn("script_guidance", ctx)
        self.assertEqual(ctx["emotion"], "warm")
        song = await self.next_item(st)
        self.assertEqual(song.kind, "plain")                # live song -> our local song
        self.assertEqual(song.info.get("auto_folder"), "love")
        self.live.title = "RJ JanaaniShree"                 # the live RJ starts talking
        await self.settle(st, 3)
        link = await self.next_item(st)
        self.assertEqual(link.kind, "program_link")         # -> our AI RJ talks after our song
        self.assertEqual(st.renderer.calls[-1][1]["prev_track"]["title"], song.title)   # back-announce ours
        second = await self.next_item(st)
        self.assertEqual(second.kind, "program_link")       # the same live break goes on: one more talk
        third = await self.next_item(st)
        self.assertEqual(third.kind, "plain")               # never more than 2 talks in a row
        self.live.title = "Ilaiyaraaja - Another"
        await self.settle(st, 3)
        self.assertEqual((await self.next_item(st)).kind, "plain")
        state = self.onair.get_state()
        self.assertEqual((state["flow"], state["signal_source"], state["live_rj_talking"]), ("mirror", "live", False))
        for it in [first, song, link, second, third]:       # the live stream's audio is never queued
            self.assertNotIn("shoutca", str(it.path))

    async def test_schedule_fallback_when_the_signal_is_down(self):
        live = Live()
        live.down = True
        st = self.make(live=live, prog=program(music_folder="love", talk_every_n_songs=2))
        kinds = []
        for _ in range(7):
            it = await self.next_item(st)
            kinds.append(it.kind)
        self.assertEqual(kinds, ["program_intro", "plain", "program_link", "plain", "plain", "program_link", "plain"])
        self.assertEqual(self.onair.get_state()["signal_source"], "schedule fallback")

    async def test_no_talk_every_n_means_songs_after_the_link(self):
        live = Live()
        live.down = True
        st = self.make(live=live)                           # talk_every_n_songs not set
        kinds = [(await self.next_item(st)).kind for _ in range(6)]
        self.assertEqual(kinds, ["program_intro", "plain", "program_link", "plain", "plain", "plain"])

    async def test_immediate_sync_skips_our_song_when_the_live_rj_starts(self):
        st = self.make(mirror_sync="immediate")
        await self.settle(st)
        await self.next_item(st)                            # intro
        song = await self.next_item(st)
        self.assertEqual(song.kind, "plain")
        skips = []

        async def skip():
            skips.append(1)
        st.playout.skip = skip
        st.playout.now_playing = lambda: song
        st.playout.queued_items = lambda: []
        self.live.title = "RJ JanaaniShree"
        for _ in range(5):                                  # prepare the link while our song plays, then
            await self.tick(st)                             # push it and skip our song
        self.assertEqual(skips, [1])
        self.assertEqual(st.playout.items[-1].kind, "program_link")

    async def test_program_change_mid_song_and_restart_keep_the_intro_once(self):
        st = self.make()
        await self.settle(st)
        self.assertEqual((await self.next_item(st)).kind, "program_intro")
        self.assertEqual((await self.next_item(st)).kind, "plain")
        # restart in the same slot: no second intro
        st2 = self.station()
        st2.playout.items.clear()
        await self.settle(st2)
        self.assertEqual((await self.next_item(st2)).kind, "plain")
        # the next program starts: its intro airs after the current song
        self.prog = program(pid="mayakkum_isai", name="Mayakkum Isai", start="19:00", end="20:00")
        self.now = dt.datetime(2026, 11, 27, 19, 1)
        self.assertEqual((await self.next_item(st2)).kind, "program_intro")
        self.assertEqual(st2.renderer.calls[-1][1]["program"]["name"], "Mayakkum Isai")

    async def test_song_precedence_and_no_repeats(self):
        live = Live()
        live.down = True
        st = self.make(live=live, prog=program(music_folder="love"))
        await self.next_item(st)                            # intro
        hit = self.onair.songs(folder="hits")[0]
        q = self.onair.add(hit["id"], program_slug="kadhal_nila", actor="rj")
        picked = await self.next_item(st)
        self.assertEqual(picked.info.get("queue_id"), q["id"])   # picked in the console comes first
        await self.next_item(st)                                  # link
        love = [(await self.next_item(st)) for _ in range(2)]
        self.assertEqual({i.info.get("auto_folder") for i in love}, {"love"})
        self.assertEqual(len({str(i.path) for i in love}), 2)     # both love songs, no repeat
        # a program without a folder plays from the default pool, never stuck on the bed
        self.prog = program(pid="no_folder", name="No folder", start="18:00", end="19:00")
        self.assertEqual((await self.next_item(st)).kind, "program_intro")
        self.assertEqual((await self.next_item(st)).info.get("auto_folder"), "default")

    async def test_mute_rj_plays_songs_only(self):
        st = self.make()
        (self.tmp / "MUTE_RJ").touch()
        await self.settle(st)
        kinds = [(await self.next_item(st)).kind for _ in range(3)]
        self.assertEqual(kinds, ["plain", "plain", "plain"])

    async def test_word_for_word_script_is_read_as_written_on_air(self):
        live = Live()
        live.down = True
        st = self.make(live=live, prog=program(music_folder="love", host="RJ S. USHA"))
        from programs.repo import ProgramRepo
        ProgramRepo.from_store(self.store).create({"id": "kadhal_nila", "name": "Kadhal Nila", "persona": "rj_nila",
                                                    "voice": "nila_ta", "schedule": []}, "t")
        self.onair.set_script("kadhal_nila", guidance="Hello! I'm your host, RJ {rj_name}.Welcome to **{program_name}**.",
                              read_as_written=True, kind="intro", actor="t")
        intro = await self.next_item(st)
        self.assertEqual(intro.kind, "program_intro")
        self.assertEqual(intro.script, "Hello! I'm your host, RJ S. USHA. Welcome to Kadhal Nila.")

    async def test_outro_in_the_last_minutes(self):
        live = Live()
        live.down = True
        st = self.make(live=live)
        for _ in range(4):
            await self.next_item(st)                        # intro, song, link, song
        self.now = dt.datetime(2026, 11, 27, 18, 57)
        self.assertEqual((await self.next_item(st)).kind, "program_outro")
        self.assertEqual((await self.next_item(st)).kind, "plain")


class MigrationAndApiTests(unittest.TestCase):
    def test_0006_backfills_music_folder_and_renames_talk(self):
        from alembic import command
        from alembic.config import Config as AConfig
        with tempfile.TemporaryDirectory() as tmp:
            url = f"sqlite:///{(Path(tmp) / 'mig.db').as_posix()}"
            cfg = AConfig(str(ROOT / "orchestrator" / "alembic.ini"))
            cfg.attributes["configure_logger"] = False
            with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                command.upgrade(cfg, "0005")
                eng = sa.create_engine(url)
                with eng.begin() as c:
                    c.execute(sa.text(
                        "INSERT INTO programs (slug, name, mode, music_source, enabled, priority, persona, voice, "
                        "approval, extra_json, created_at) VALUES ('p', 'P', 'ai_rj', 'library', 1, 10, 'rj_nila', "
                        "'nila_ta', 'auto', '{\"music_folder\": \"Love\", \"keep\": 1}', '2026-11-27 10:00:00')"))
                    c.execute(sa.text("INSERT INTO program_scripts (program_id, kind, template, enabled) "
                                      "VALUES (1, 'talk', 'Hello {program_name}', 1)"))
                command.upgrade(cfg, "head")
                command.upgrade(cfg, "head")                # idempotent
                with eng.connect() as c:
                    folder, extra = c.execute(sa.text("SELECT music_folder, extra_json FROM programs")).one()
                    kinds = [r[0] for r in c.execute(sa.text("SELECT kind FROM program_scripts"))]
                eng.dispose()
            self.assertEqual(folder, "love")
            self.assertNotIn("music_folder", extra)
            self.assertIn("keep", extra)
            self.assertEqual(kinds, ["intro"])

    def test_bed_never_reaches_now_playing(self):
        try:
            from api_state import NowPlayingHub
        except ImportError:
            self.skipTest("api deps missing")
        hub = NowPlayingHub()
        hub.update({"title": "Song", "artist": "A", "rj_kind": "plain", "rid": "1"})
        hub.update({"title": "", "artist": "", "rj_kind": "bed", "rid": "2"})
        hub.update({"title": "Kadhal Nila", "artist": "RJ Nila", "rj_kind": "program_link", "rid": "3"})
        self.assertEqual([h["rj_kind"] for h in hub.history], ["program_link", "plain"])
        self.assertTrue(hub.current["rj_talking"])


try:
    from test_api import AUTH, HAVE_API, ApiTestBase
except ImportError:                                         # pragma: no cover
    HAVE_API = False


@unittest.skipUnless(HAVE_API, "fastapi missing")
class ScriptKindsApiTests(ApiTestBase):
    def test_choose_the_ai_rj_per_program(self):
        d = self.c.get("/api/admin/program-scripts", headers=AUTH).json()
        self.assertEqual({a["id"] for a in d["personas"]}, {"rj_nila", "rj_arjun"})
        kn = next(p for p in d["programs"] if p["id"] == "kadhal_nila")
        self.assertEqual((kn["persona"], kn["voice"]), ("rj_nila", "nila_ta"))
        r = self.c.put("/api/admin/programs/kadhal_nila/airj", json={"persona": "rj_arjun"}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["persona"], r.json()["voice"], r.json()["ai_rj"]), ("rj_arjun", "arjun_ta", "RJ Arjun"))
        airjs = {a["id"]: a for a in self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"]}
        self.assertIn("kadhal_nila", [p["id"] for p in airjs["rj_arjun"]["programs"]])
        self.assertEqual(self.c.put("/api/admin/programs/kadhal_nila/airj", json={"persona": "rj_nobody"},
                                    headers=AUTH).status_code, 422)
        r = self.c.put("/api/admin/programs/kadhal_nila/airj", json={"persona": "rj_nila", "voice": "nila_en"}, headers=AUTH)
        self.assertEqual((r.json()["persona"], r.json()["voice"]), ("rj_nila", "nila_en"))

    def test_word_for_word_save_and_text_preview(self):
        body = {"guidance": "Hello lovely listeners! This is **{program_name}**.Stay tuned!", "tone": "warm",
                "language_style": "english", "emotion": "warm", "read_as_written": True}
        r = self.c.put("/api/admin/programs/kadhal_nila/script?kind=intro", json=body, headers=AUTH)
        self.assertEqual((r.status_code, r.json()["read_as_written"]), (200, True))
        self.assertIn(r.json()["ai_writer"], ("template", "anthropic"))
        p = self.c.post("/api/admin/programs/kadhal_nila/script/preview?kind=intro", json=body, headers=AUTH).json()
        self.assertEqual(p["llm"], "read as written")
        self.assertTrue(p["text"].startswith("Hello lovely listeners! This is "))
        self.assertTrue(p["text"].endswith(". Stay tuned!"))
        self.assertNotIn("**", p["text"])

    def test_script_kinds_emotion_and_now_playing_onair(self):
        r = self.c.get("/api/admin/programs/kadhal_nila/script?kind=link", headers=AUTH).json()
        self.assertEqual((r["kind"], r["source"]), ("link", "built-in"))
        self.assertIn("{song_title}", r["guidance"])
        body = {"guidance": "Back-announce {song_title} warmly for {program_name}.", "tone": "romantic",
                "language_style": "tanglish", "emotion": "calm"}
        r = self.c.put("/api/admin/programs/kadhal_nila/script?kind=link", json=body, headers=AUTH)
        self.assertEqual((r.status_code, r.json()["source"], r.json()["emotion"]), (200, "program", "calm"))
        self.assertEqual(self.c.get("/api/admin/programs/kadhal_nila/script?kind=intro", headers=AUTH)
                         .json()["source"], "built-in")      # the intro is separate
        self.assertEqual(self.c.put("/api/admin/programs/kadhal_nila/script?kind=bad", json=body,
                                    headers=AUTH).status_code, 422)
        self.assertEqual(self.c.put("/api/admin/programs/kadhal_nila/script?kind=link",
                                    json={**body, "emotion": "angry"}, headers=AUTH).status_code, 422)
        overview = self.c.get("/api/admin/program-scripts", headers=AUTH).json()["programs"]
        kn = next(p for p in overview if p["id"] == "kadhal_nila")
        self.assertEqual(kn["script_sources"], {"intro": "built-in", "link": "program", "outro": "built-in"})
        OnAirRepo.from_store(self.store).set_state({"flow": "mirror", "live_rj_talking": True, "phase": "songs",
                                                     "signal_source": "live", "program": {"id": "kadhal_nila"}})
        np_ = self.c.get("/api/now-playing").json()
        self.assertEqual((np_["onair"]["flow"], np_["onair"]["live_rj_talking"], np_["onair"]["phase"]),
                         ("mirror", True, "songs"))

    def test_listener_onair_matches_admin_card(self):
        repo = OnAirRepo.from_store(self.store)
        repo.set_state({"flow": "mirror", "state": "song", "phase": "songs",
                        "now": {"kind": "plain", "title": "One Name", "artist": "Anirudh", "queue_id": None}})
        admin = self.c.get("/api/admin/onair/state", headers=AUTH).json()
        pub = self.c.get("/api/now-playing").json()["onair"]
        self.assertEqual((pub["state"], pub["now"]["title"], pub["now"]["artist"]), ("song", "One Name", "Anirudh"))
        self.assertEqual(pub["program"], None if admin["program"] is None else
                         {k: admin["program"][k] for k in ("id", "name", "host", "start", "end")})
        self.assertFalse(pub["stale"])
        self.assertNotIn("signal", pub)                     # the live stream URL stays admin-only
        repo.set_state({"flow": "mirror", "state": "song", "live_rj_talking": False,
                        "signal": {"title": "Poo-Malai.mp3", "url": "http://secret.example/;", "raw": "x"}})
        live = self.c.get("/api/now-playing").json()["onair"]["live"]
        self.assertEqual((live["title"], live["rj_talking"]), ("Poo-Malai.mp3", False))
        self.assertNotIn("url", live)
        # RJ not available: switch listeners to our on-air item; the live row is no longer sent
        r = self.c.post("/api/admin/onair/source", json={"source": "onair"}, headers=AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/admin/onair/state", headers=AUTH).json()["listener_source"], "onair")
        pub = self.c.get("/api/now-playing").json()["onair"]
        self.assertEqual((pub["source"], pub["live"]), ("onair", None))
        self.assertEqual(self.c.post("/api/admin/onair/source", json={"source": "x"}, headers=AUTH).status_code, 422)
        self.c.post("/api/admin/onair/source", json={"source": "live"}, headers=AUTH)
        self.assertEqual(self.c.get("/api/now-playing").json()["onair"]["source"], "live")
        repo.set_state({"flow": "mirror", "state": "waiting", "now": None})
        pub = self.c.get("/api/now-playing").json()["onair"]
        self.assertEqual((pub["state"], pub["now"]), ("waiting", None))     # bed: no stale song
        repo.set_state({"flow": "mirror", "state": "song", "rj_talking": True,
                        "now": {"kind": "program_link", "title": "Show", "artist": "RJ Nila"}})
        pub = self.c.get("/api/now-playing").json()["onair"]
        self.assertEqual((pub["state"], pub["now"]["rj_talking"]), ("talking", True))


if __name__ == "__main__":
    unittest.main()
