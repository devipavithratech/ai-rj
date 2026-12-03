"""Unit tests: python -m unittest discover -s tests -v   (run from the repo root; no network, no Docker)."""
import asyncio
import time
import datetime as dt
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import rj_poc as rj  # noqa: E402
from library import Clock, RequestFile, Selector, Store  # noqa: E402
from playout import PlannedItem, Playout  # noqa: E402
from station import Config, Station  # noqa: E402
from weather import Weather, parse_open_meteo  # noqa: E402


def T(title, artist, intro=8000):
    return rj.Track(title, artist, Path(f"/music/{title}.flac"), intro, facts=["A fact."])


LIB = [T("a1", "A"), T("a2", "A"), T("b1", "B"), T("b2", "B"), T("c1", "C"), T("c2", "C", intro=0)]


class SelectorTests(unittest.TestCase):
    def test_no_back_to_back_artist_and_no_song_repeat_within_gap(self):
        sel = Selector(LIB, song_gap=3, artist_gap=1, rng=random.Random(1))
        seq = []
        for _ in range(300):
            t = sel.pick()
            sel.record(t)
            seq.append(t)
        for i in range(1, len(seq)):
            self.assertNotEqual(seq[i].artist, seq[i - 1].artist)
        for i in range(len(seq)):
            self.assertNotIn(seq[i].title, [t.title for t in seq[max(0, i - 3):i]])

    def test_need_intro_skips_tracks_without_intro(self):
        sel = Selector(LIB, rng=random.Random(2))
        for _ in range(100):
            self.assertNotEqual(sel.pick(need_intro=True).title, "c2")

    def test_rules_relax_instead_of_failing_on_tiny_library(self):
        sel = Selector([T("only", "X")], song_gap=3, artist_gap=1)
        sel.record(sel.tracks[0])
        self.assertEqual(sel.pick().title, "only")

    def test_empty_library_raises(self):
        with self.assertRaises(LookupError):
            Selector([]).pick()


class ClockTests(unittest.TestCase):
    def test_cycles(self):
        c = Clock(["link", "plain", "break"])
        self.assertEqual([c.next() for _ in range(5)], ["link", "plain", "break", "link", "plain"])

    def test_rejects_bad_pattern(self):
        with self.assertRaises(ValueError):
            Clock(["link", "banana"])


class FakeLiquidsoap:
    """Speaks just enough of the telnet protocol: <q>.push, <q>.queue, request.on_air."""

    def __init__(self):
        self.queue, self.on_air, self.next_rid = [], [], 1
        self.meta: dict[int, dict] = {}          # rid -> request.metadata (for Playout.adopt)

    async def handle(self, reader, writer):
        line = (await reader.readline()).decode().strip()
        if ".push " in line:
            self.queue.append(self.next_rid)
            out = str(self.next_rid)
            self.next_rid += 1
            self.last_push = line
        elif line.endswith(".queue"):
            out = " ".join(map(str, self.queue))
        elif line == "request.on_air":
            out = " ".join(map(str, self.on_air))
        elif line.startswith("airj.remove "):
            drop = {int(t) for t in line.split()[1:]}
            self.queue = [r for r in self.queue if r not in drop]
            out = "removed"
        elif line.startswith("request.metadata "):
            md = self.meta.get(int(line.split()[1]), {})
            esc = lambda v: str(v).replace("\\", "\\\\").replace('"', '\\"')   # as Liquidsoap escapes
            out = "\n".join(f'{k}="{esc(v)}"' for k, v in md.items())
        else:
            out = "ERROR"
        writer.write((out + "\nEND\n").encode())
        await writer.drain()
        writer.close()

    def advance(self):                       # what Liquidsoap does at a track boundary
        self.on_air = [self.queue.pop(0)] if self.queue else []


class PlayoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_buffer_accounting_follows_queue_and_on_air(self):
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        now = [1000.0]
        p = Playout("127.0.0.1", port, clock=lambda: now[0])
        mk = lambda title, d: PlannedItem(Path(f"/x/{title}.flac"), title, 'Ar"t', "plain", d)
        await p.push(mk("one", 30))
        await p.push(mk("two", 20))
        self.assertIn('artist="Ar t"', fake.last_push)            # quotes can't break the annotate URI
        self.assertIn('rj_kind="plain"', fake.last_push)
        await p.refresh()
        self.assertAlmostEqual(p.buffered_seconds(), 50)          # nothing on air yet
        fake.advance()                                            # "one" starts
        await p.refresh()
        now[0] += 10
        self.assertAlmostEqual(p.buffered_seconds(), 20 + 20)     # 20 left of one + full two
        self.assertEqual(p.now_playing().title, "one")
        fake.advance()                                            # "two" starts, "one" is done
        now[0] += 20
        await p.refresh()
        self.assertEqual(p.aired_total, 1)
        self.assertEqual(p.now_playing().title, "two")
        fake.advance()
        now[0] += 25
        await p.refresh()
        self.assertEqual((p.aired_total, p.buffered_seconds()), (2, 0.0))
        server.close()

    async def test_item_that_vanishes_without_airing_is_counted(self):
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        now = [0.0]
        p = Playout("127.0.0.1", server.sockets[0].getsockname()[1], clock=lambda: now[0])
        await p.push(PlannedItem(Path("/x/bad.flac"), "bad", "x", "plain", 30))
        fake.queue.clear()                                        # Liquidsoap dropped it (decode failure)
        now[0] += 5
        with self.assertLogs("playout", level="ERROR"):
            await p.refresh()
        self.assertEqual((p.vanished_total, p.buffered_seconds()), (1, 0.0))
        server.close()

    async def test_liquidsoap_restart_is_one_queue_loss_not_many_decode_errors(self):
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        now = [0.0]
        p = Playout("127.0.0.1", server.sockets[0].getsockname()[1], clock=lambda: now[0])
        lost = []
        p.on_lost = lambda rid, item: lost.append(item.title)
        for t in ("a", "b", "c"):
            await p.push(PlannedItem(Path(f"/x/{t}.flac"), t, "x", "plain", 30))
        fake.queue.clear()                                        # Liquidsoap restarted: empty queue
        now[0] += 5
        with self.assertLogs("playout", "WARNING") as logs:
            await p.refresh()
        self.assertEqual((p.lost_total, p.vanished_total, p.buffered_seconds()), (3, 0, 0.0))
        self.assertEqual(sorted(lost), ["a", "b", "c"])
        self.assertTrue(all("ERROR" not in m for m in logs.output), logs.output)
        server.close()

    async def test_restart_adopts_the_queue_left_by_the_previous_process(self):
        """Live chaos drill bug: a restarted orchestrator saw 0 s buffered while Liquidsoap still held
        ~10 min from the old process, queued another 10 min behind it and never play-logged the old
        items. adopt() takes them over (lookup first, request metadata as a fallback)."""
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        now = [500.0]
        p = Playout("127.0.0.1", server.sockets[0].getsockname()[1], clock=lambda: now[0])
        fake.on_air, fake.queue = [4, 9], [5, 6]
        fake.meta = {
            4: {"source": "radio", "filename": "/data/cache/a.flac", "title": "A", "artist": "X", "rj_kind": "plain",
                "on_air_timestamp": f"{time.time() - 10:.2f}"},
            5: {"source": "radio", "filename": "/data/rendered/link.flac", "title": "B", "rj_kind": "link"},
            6: {"source": "radio", "filename": "/data/rendered/gone.flac", "title": 'Say "hi"', "rj_kind": "trivia"},
            9: {"source": "safe", "filename": "/data/safe/s.flac"},            # safe playlist: not ours
        }
        known = {"/data/cache/a.flac": PlannedItem(Path("/data/cache/a.flac"), "A", "X", "plain", 40),
                 "/data/rendered/link.flac": PlannedItem(Path("/data/rendered/link.flac"), "B", "Y", "link", 25,
                                                         info={"segment_id": 7})}
        started = []
        p.on_start = lambda rid, item: started.append((rid, item.info.get("segment_id")))
        with self.assertLogs("playout", "WARNING"):                 # no duration for gone.flac + summary
            rids = await p.adopt(known.get)
        self.assertEqual(sorted(rids), [4, 5, 6])
        self.assertEqual(p.pending[6].item.title, 'Say "hi"')
        self.assertAlmostEqual(p.buffered_seconds(), 30 + 25 + 0, delta=1.5)   # 30 s left of A + B + unknown
        self.assertEqual(await p.adopt(known.get), [])              # idempotent
        await p.refresh()
        self.assertEqual(started, [])                               # A was play-logged by the old process
        fake.advance()                                              # B starts
        await p.refresh()
        self.assertEqual(started, [(5, 7)])                         # adopted items reach the play log
        server.close()

    async def test_unreachable_liquidsoap_raises_oserror(self):
        p = Playout("127.0.0.1", 1, timeout=1)
        with self.assertRaises((OSError, asyncio.TimeoutError)):
            await p.refresh()


class FakePlayout:
    def __init__(self):
        self.items, self._rid = [], 0

    async def refresh(self): ...
    def buffered_seconds(self): return sum(i.duration_s for i in self.items)
    def now_playing(self): return None
    def queued_items(self): return self.items
    def protected_paths(self): return set()
    aired_total = vanished_total = 0

    async def push(self, item):
        self.items.append(item)
        self._rid += 1
        return self._rid


class FakeRenderer:
    def __init__(self, fail_link=False):
        self.fail_link, self.ctxs = fail_link, []

    def plain(self, track): return Path(f"/r/{track.title}.flac"), 30.0

    def link(self, track, ctx):
        self.ctxs.append(("link", ctx))
        if self.fail_link:
            raise RuntimeError("TTS exploded")
        return Path(f"/r/link_{track.title}.flac"), 30.0, {"script": f"Here's {track.title}."}

    def brk(self, ctx):
        self.ctxs.append(("break", ctx))
        return Path("/r/break.flac"), 12.0, {"script": "break line"}


def make_station(tmp, renderer=None, pattern="link,plain,break,plain", target=100, requests=None):
    cfg = Config(data_dir=Path(tmp), target_buffer_s=target, min_buffer_s=10, clock_pattern=pattern)
    (Path(tmp) / "rendered").mkdir(exist_ok=True)
    fixed_now = dt.datetime(2026, 9, 24, 7, 30, 0)
    st = Station(cfg, FakePlayout(), Selector(LIB, rng=random.Random(3)), Store(Path(tmp) / "s.db"),
                 Clock(pattern.split(",")), renderer or FakeRenderer(), Weather(static="29 degrees and clear"),
                 requests, now_fn=lambda: fixed_now)
    return st


class StationTests(unittest.IsolatedAsyncioTestCase):
    async def test_fills_to_target_then_idles(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp)
            try:
                states = []
                for _ in range(10):
                    states.append(await st.tick())
                    if states[-1] == "idle":
                        break
                self.assertEqual(states[-1], "idle")
                self.assertGreaterEqual(st.playout.buffered_seconds(), 100)
                kinds = [i.kind for i in st.playout.items]
                self.assertEqual(kinds, ["link", "plain", "break", "plain"])   # 30+30+12+30 >= 100
                self.assertIn("link", kinds); self.assertIn("break", kinds)
                self.assertEqual(st.store.count(), len(kinds))          # every item is in the schedule log
            finally:
                st.close()

    async def test_restart_takes_over_the_liquidsoap_queue(self):
        """A restarted orchestrator adopts what Liquidsoap still holds (no second buffer on top), restores
        the items from the schedule log and play-logs the one that started while it was down."""
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, target=60)
            try:
                st.playout = Playout("127.0.0.1", server.sockets[0].getsockname()[1])
                st.playout.on_start, st.playout.on_end = st._on_air, st._off_air
                seg_live = st.store.create_segment("link", "Hello", status="approved")
                seg_gone = st.store.create_segment("trivia", "Lost one", status="approved")
                for sid in (seg_live, seg_gone):
                    st.store.set_segment_status(sid, "queued")
                link = PlannedItem(Path(tmp) / "rendered" / "link.flac", "Song", "Artist", "link", 40.0,
                                   script="Hello", info={"segment_id": seg_live, "play_kind": "link"})
                song = PlannedItem(Path(tmp) / "song.flac", "Next", "Band", "plain", 50.0)
                st.store.log(air_at=dt.datetime(2026, 9, 24, 7, 29), item=link)     # the old process pushed them
                st.store.log(air_at=dt.datetime(2026, 9, 24, 7, 30), item=song)
                fake.on_air, fake.queue, fake.next_rid = [7], [8], 9
                fake.meta = {7: {"source": "radio", "filename": str(link.path), "rj_kind": "link",
                                 "on_air_timestamp": f"{time.time() - 5:.2f}"},
                             8: {"source": "radio", "filename": str(song.path), "rj_kind": "plain"}}
                self.assertEqual(await st.tick(), "idle")                  # 35 s + 50 s >= 60 s target
                self.assertEqual(fake.next_rid, 9)                         # nothing pushed on top
                self.assertEqual(st.playout.pending[8].item.duration_s, 50.0)
                self.assertTrue(st.store.open_play(7))                     # started while we were down
                self.assertFalse(st.store.open_play(8))
                self.assertEqual(st.store.get_segment(seg_live)["status"], "aired")      # on air when adopted
                self.assertEqual(st.store.get_segment(seg_gone)["status"], "expired")    # not in Liquidsoap
            finally:
                st.close()
                server.close()

    async def test_safe_mode_and_mute_rj_remove_queued_rj_items(self):
        """Live drill: with 10 min queued, Safe mode only changed slots built afterwards, so RJ talk kept
        airing for the whole buffer. Switching it on now removes the queued RJ items (music stays, in
        order) and the buffer refills with music; switching off/on again repeats it."""
        fake = FakeLiquidsoap()
        server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, target=100)
            try:
                st.playout = Playout("127.0.0.1", server.sockets[0].getsockname()[1])
                while await st.tick() != "idle":
                    pass
                kinds = lambda: [st.playout.pending[r].item.kind for r in fake.queue]
                self.assertIn("link", kinds()); self.assertIn("break", kinds())
                songs_before = [st.playout.pending[r].item.title for r in fake.queue
                                if st.playout.pending[r].item.kind == "plain"]
                (Path(tmp) / "SAFE_MODE").touch()
                with self.assertLogs("station", "WARNING") as logs:
                    while await st.tick() != "idle":
                        pass
                self.assertTrue(any("safe mode: removed" in m for m in logs.output), logs.output)
                self.assertTrue(set(kinds()) <= {"plain", "jingle", "filler"}, kinds())
                titles = [st.playout.pending[r].item.title for r in fake.queue]
                self.assertEqual(titles[:len(songs_before)], songs_before)          # music kept, in order
                self.assertGreaterEqual(st.playout.buffered_seconds(), 100)          # refilled with music
                (Path(tmp) / "SAFE_MODE").unlink()
                await st.tick()
                self.assertIsNone(st._rj_off_mode)
            finally:
                st.close()
                server.close()

    async def test_every_break_is_followed_by_a_song(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, pattern="break", target=200)
            try:
                while await st.tick() != "idle":
                    pass
                kinds = [i.kind for i in st.playout.items]
                for i, k in enumerate(kinds):
                    if k == "break":
                        self.assertEqual(kinds[i + 1], "plain")
            finally:
                st.close()

    async def test_air_time_includes_look_ahead_buffer(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make_station(tmp, renderer=r, pattern="break,plain", target=400)
            try:
                await st.tick()                     # buffer 0s : break(12s) + song(30s) -> break airs 07:30:00
                await st.tick()                     # buffer 42s: song(30s)
                await st.tick()                     # buffer 72s: next break airs 07:31:12
                times = [c[1]["local_time"] for c in r.ctxs if c[0] == "break"]
                self.assertEqual(times, ["07:30", "07:31"])
            finally:
                st.close()

    async def test_render_failure_degrades_to_plain_song(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp, renderer=FakeRenderer(fail_link=True), pattern="link")
            try:
                with self.assertLogs("station", level="ERROR"):
                    await st.tick()
                self.assertEqual([i.kind for i in st.playout.items], ["plain"])
                self.assertEqual(st.errors, 1)
            finally:
                st.close()

    async def test_safe_mode_means_music_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make_station(tmp, renderer=r, pattern="link,break", target=200)
            try:
                (Path(tmp) / "SAFE_MODE").touch()
                while await st.tick() != "idle":
                    pass
                self.assertTrue(all(i.kind == "plain" for i in st.playout.items))
                self.assertEqual(r.ctxs, [])                            # no LLM/TTS work at all
            finally:
                st.close()

    async def test_track_without_intro_gets_a_break_instead_of_talk_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make_station(tmp, renderer=r, pattern="link")
            try:
                st.selector.set_tracks([T("nointro", "Z", intro=0)])
                await st.tick()
                self.assertEqual([c[0] for c in r.ctxs], ["break"])
            finally:
                st.close()

    async def test_status_file_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make_station(tmp)
            try:
                await st.tick()
                await st.tick()
                s = json.loads((Path(tmp) / "status.json").read_text())
                self.assertIn("buffered_s", s); self.assertIn("queued", s)
            finally:
                st.close()


class RequestAndWeatherTests(unittest.TestCase):
    def test_request_file_consumes_only_approved_and_rejects_banned(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "requests.jsonl"
            f.write_text("\n".join(json.dumps(r) for r in [
                {"name": "Eve", "message": "hello", "status": "pending"},
                {"name": "Bob", "message": "damn you all", "status": "approved"},
                {"name": "Priya", "message": "Happy birthday Anna!", "status": "approved"},
            ]) + "\n")
            rf = RequestFile(f)
            self.assertEqual(rf.next_approved(), ("Priya", "Happy birthday Anna!"))
            self.assertIsNone(rf.next_approved())
            states = [json.loads(l)["status"] for l in f.read_text().splitlines()]
            self.assertEqual(states, ["pending", "rejected", "aired"])

    def test_open_meteo_parsing(self):
        self.assertEqual(parse_open_meteo({"current": {"temperature_2m": 28.6, "weather_code": 2}}),
                         "29 degrees and partly cloudy")
        self.assertIsNone(parse_open_meteo({"oops": 1}))

    def test_weather_static_and_disabled(self):
        self.assertEqual(Weather(static="hot").get(), "hot")
        self.assertIsNone(Weather().get())


if __name__ == "__main__":
    unittest.main()
