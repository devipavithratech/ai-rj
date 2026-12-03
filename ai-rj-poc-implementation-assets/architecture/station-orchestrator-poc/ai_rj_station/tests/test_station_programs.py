"""Programs, approval hold, urgent inserts, play log and real segment rendering:
python -m unittest test_station_programs   (no network; needs ffmpeg for the render tests)."""
import asyncio
import datetime as dt
import json
import math
import random
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "tests"))
from demo_content import demo_content  # noqa: E402
import rj_poc as rj  # noqa: E402
from clock.format_clock import FormatClock  # noqa: E402
from library import Requests, Selector, StoreRequests, match_track  # noqa: E402
from llm.template import StationTemplateLLM  # noqa: E402
from models.store import Store  # noqa: E402
from programs.registry import ContentRegistry  # noqa: E402
from station import Config, Guard, Renderer, Station  # noqa: E402
from tts.base import TTSEngine  # noqa: E402
from tts.router import TTSRouter  # noqa: E402
from weather import Weather  # noqa: E402

SAT_10 = dt.datetime(2026, 10, 10, 10, 0, 0)    # talk_hour (approval: required)
MON_14 = dt.datetime(2026, 10, 12, 14, 0, 0)    # all_day (approval: auto)


def T(title, artist, intro=8000, dur=240.0):
    return rj.Track(title, artist, Path(f"/music/{title}.flac"), intro, facts=["A fact."], duration_s=dur, tags=["A", "B", "C"])


LIB = [T("Neon Monsoon", "Sparrows"), T("Paper Lanterns", "Sparrows"), T("Midnight Metro", "Velvet"),
       T("Glass Horizons", "Velvet"), T("Tidal Static", "Aria"), T("Sunday Tangerine", "Aria")]


class FakePlayout:
    def __init__(self, preload_s=0.0):
        self.items, self.queues, self._rid, self.skips = [], [], 0, 0
        self.preload_s = preload_s
        self.on_start = self.on_end = None

    async def refresh(self): ...
    def buffered_seconds(self): return self.preload_s + sum(i.duration_s for i in self.items)
    def now_playing(self): return None
    def queued_items(self): return self.items
    def protected_paths(self): return set()
    aired_total = vanished_total = 0

    async def push(self, item, queue=None):
        self.items.append(item)
        self.queues.append(queue or "radio")
        self._rid += 1
        return self._rid

    async def skip(self):
        self.skips += 1
        return ["OK"]


class FakeRenderer:
    def __init__(self):
        self.calls = []

    def plain(self, track): return Path(f"/r/{track.title}.flac"), 240.0

    def link(self, track, ctx):
        self.calls.append(("link", ctx))
        return Path(f"/r/link_{track.title}.flac"), 240.0, {"script": f"Here's {track.title}.", "llm": "template"}

    def brk(self, ctx):
        self.calls.append(("break", ctx))
        return Path("/r/break.flac"), 12.0, {"script": "break line", "llm": "template"}

    def spoken(self, kind, ctx, *, verbatim=None, bed=False, stinger=False):
        self.calls.append((kind, ctx, verbatim))
        return Path(f"/r/{kind}.flac"), 10.0, {"script": verbatim or f"{kind} line", "llm": "template"}

    def show(self, blocks, make_ctx, ctx, target_s):
        texts = []
        for b in blocks:
            c = make_ctx(b, texts)
            if c is not None:
                texts.append(f"{b.id} text")
        self.calls.append(("show", ctx, target_s))
        return Path("/r/show.flac"), target_s, {"script": " ".join(texts), "llm": "template", "blocks": texts}

    def jingle(self): return Path("/r/jingle.flac"), 4.0
    def generic_fallback(self, kind): return None


def make(tmp, now, *, preload=300.0, target=900.0, renderer=None, requests=None):
    content = demo_content(Path(tmp) / "content")
    cfg = Config(data_dir=Path(tmp), content_dir=content, target_buffer_s=target, min_buffer_s=60,
                 review_horizon_s=1800)
    (Path(tmp) / "rendered").mkdir(exist_ok=True)
    store = Store(Path(tmp) / "s.db")
    reg = ContentRegistry.load(content)
    st = Station(cfg, FakePlayout(preload), Selector(LIB, rng=random.Random(3)), store,
                 FormatClock.from_dir(content / "clocks"), renderer or FakeRenderer(),
                 Weather(static="29 degrees and clear"), requests if requests is not None else StoreRequests(store),
                 now_fn=lambda: now, registry=reg)
    return st


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_required_program_holds_segments_until_approved(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, SAT_10)
            try:
                await st.tick()
                pushed = [i.kind for i in st.playout.items]
                self.assertNotIn("station_id", pushed)                       # held, not aired
                held = st.store.segments(status="pending_review")
                self.assertTrue(held)
                self.assertEqual(held[-1]["program"], "talk_hour")
                status = json.loads((Path(tmp) / "status.json").read_text())
                self.assertEqual(status["program"]["id"], "talk_hour")
                for seg in st.store.segments(status="pending_review"):
                    st.store.set_segment_status(seg["id"], "approved", actor="producer")
                await st.tick()
                pushed = [i.kind for i in st.playout.items]
                self.assertEqual(pushed[0], "station_id")                    # order preserved
                self.assertEqual(st.store.get_segment(held[0]["id"])["status"], "queued")
            finally:
                st.close()

    async def test_unapproved_content_becomes_music_when_buffer_runs_low(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, SAT_10, preload=0.0)
            try:
                await st.tick()
                kinds = [i.kind for i in st.playout.items]
                self.assertTrue(all(k == "plain" for k in kinds), kinds)    # nothing unapproved aired
                self.assertTrue(st.store.segments(status="expired"))
            finally:
                st.close()

    async def test_regenerate_with_producer_feedback_returns_to_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make(tmp, SAT_10, renderer=r)
            try:
                await st.tick()
                seg = st.store.segments(status="pending_review")[-1]
                st.store.update_segment(seg["id"], info={**seg["info"], "regenerate": True, "feedback": "say it warmer"})
                st.store.set_segment_status(seg["id"], "draft")
                await st.tick()
                again = st.store.get_segment(seg["id"])
                self.assertEqual(again["status"], "pending_review")
                self.assertFalse(again["info"].get("regenerate"))
                self.assertTrue(any(len(c) == 3 and c[1].get("producer_feedback") == "say it warmer" for c in r.calls))
            finally:
                st.close()

    async def test_rejected_slot_keeps_only_songs_and_edits_are_rerendered(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make(tmp, SAT_10, renderer=r)
            try:
                for _ in range(4):
                    await st.tick()
                segs = st.store.segments(status="pending_review", limit=100)[::-1]
                first, second = segs[0], segs[1]
                st.store.update_segment(first["id"], script="Edited by the producer.",
                                        info={**first["info"], "needs_render": True})
                st.store.set_segment_status(first["id"], "approved")
                st.store.set_segment_status(second["id"], "rejected")
                await st.tick()
                verbatims = [c[2] for c in r.calls if len(c) == 3 and c[2]]
                self.assertIn("Edited by the producer.", verbatims)
                self.assertEqual(st.store.get_segment(second["id"])["status"], "rejected")
                self.assertNotIn(second["file"], [str(i.path) for i in st.playout.items])
            finally:
                st.close()


class StationFeatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_program_airs_spoken_kinds_with_audit_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, MON_14, preload=0.0, target=3000)
            try:
                while await st.tick() != "idle":
                    pass
                kinds = {i.kind for i in st.playout.items}
                self.assertTrue({"station_id", "link", "plain"} <= kinds, kinds)
                queued = st.store.segments(status="queued", limit=200)
                self.assertTrue(queued)
                self.assertTrue(all(s["program"] == "all_day" for s in queued))
                status = json.loads((Path(tmp) / "status.json").read_text())
                self.assertIn("rendered_by_kind", status)
                self.assertTrue(status["rundown"])                             # ENG-047
            finally:
                st.close()

    async def test_show_segment_teases_the_next_song_and_aligns_to_hour(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = FakeRenderer()
            st = make(tmp, SAT_10, renderer=r, preload=0.0, target=4000)
            try:
                for _ in range(8):
                    await st.tick()
                shows = [c for c in r.calls if c[0] == "show"]
                self.assertTrue(shows)
                target = shows[0][2]
                self.assertTrue(210 <= target <= 390, target)                 # 300 s ± 30 %
                teased = shows[0][1]["next_track"]["title"]
                kinds = [(i.kind, i.title) for i in st.playout.items] +                     [(i.kind, i.title) for slot in st.pending for i in slot.items]   # held behind the show
                after = [t for k, t in kinds if k == "plain"]
                self.assertIn(teased, after)                                  # teased song actually airs
            finally:
                st.close()

    async def test_urgent_commands_and_play_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, MON_14, preload=1000.0)
            try:
                sid = st.store.create_segment("urgent", "Road closure on Anna Salai until 6 pm.", status="approved",
                                              info={"priority": "urgent"})
                cdir = Path(tmp) / "commands"
                cdir.mkdir(exist_ok=True)
                (cdir / "1_skip.json").write_text(json.dumps({"cmd": "skip"}))
                await st.tick()
                self.assertEqual(st.playout.skips, 1)
                self.assertFalse(list(cdir.glob("*.json")))
                self.assertEqual(st.playout.queues[0], "urgent")
                self.assertEqual(st.store.get_segment(sid)["status"], "queued")
                item = st.playout.items[0]
                st.playout.on_start(1, item)
                st.playout.on_end(1, item)
                self.assertEqual(st.store.get_segment(sid)["status"], "aired")
                plays = st.store.plays()
                self.assertEqual(plays[0]["kind"], "urgent")
                self.assertIsNotNone(plays[0].get("ended_at") or plays[0].get("duration_ms"))
            finally:
                st.close()

    async def test_song_request_is_matched_and_marked_aired(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, MON_14, preload=0.0)
            try:
                rid = st.store.add_request("Priya", "Happy birthday Anna!", song_query="tidal static please")
                st.store.set_request_status(rid, "approved")
                st.requests = Requests([StoreRequests(st.store)])
                st.clock = FormatClock.from_pattern("link")
                await st.tick()
                item = st.playout.items[0]
                self.assertEqual(item.title, "Tidal Static")
                st.playout.on_start(1, item)
                self.assertEqual(st.store.get_request(rid)["status"], "aired")
            finally:
                st.close()

    def test_match_track(self):
        self.assertEqual(match_track("neon monsoon by sparrows", LIB).title, "Neon Monsoon")
        self.assertIsNone(match_track("completely unknown tune", LIB))


class ProducedRenderer(FakeRenderer):
    """FakeRenderer + produced promos, outro back-announces and timed-slot fillers."""

    def __init__(self, promos=3):
        super().__init__()
        self.promos = [Path(f"/promos/house_promo_{i:02d}.flac") for i in range(1, promos + 1)]

    def promo_files(self, pool="house_promos"):
        self.calls.append(("promo_files", pool))
        return list(self.promos)

    def produced(self, src, kind): return Path(f"/r/{kind}_{src.stem}.flac"), 20.0

    def back_announce(self, track, ctx, verbatim=None):
        self.calls.append(("back_announce_outro", ctx, verbatim))
        return Path(f"/r/ba_{track.title}.flac"), 240.0, {
            "script": verbatim or f"That was {track.title}.", "llm": "template", "llm_model": "template",
            "tts_engine": "edge", "tts_voice": "edge:en-IN-NeerjaNeural", "ssml": "<speak>That was it.</speak>",
            "tts_cache": {"hits": 1, "chars": 14}, "llm_tokens": {"input": 900, "output": 60}}

    def trimmed(self, track, seconds):
        self.calls.append(("trimmed", seconds))
        return Path(f"/r/faded_{track.title}.flac"), seconds

    def filler(self, seconds):
        self.calls.append(("filler", seconds))
        return Path("/r/filler.flac"), seconds


class FakeNews:
    enabled = True

    def brief(self):
        return [{"headline": f"Headline {i} about the city", "source": "Wire"} for i in range(3)]


class SegmentTypeTests(unittest.IsolatedAsyncioTestCase):
    """ENG-036 / 037 / 045 / 056 / 105 and Mute RJ at the station level (fake audio)."""

    async def test_promo_slot_rotates_produced_pool_and_logs_ad(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer()
            st = make(tmp, MON_14, renderer=r)
            try:
                slots = [st.build_slot("promo", MON_14, {}, False) for _ in range(6)]
                files = [s[0].info["promo_file"] for s in slots]
                self.assertEqual(sorted(files[:3]), ["house_promo_01.flac", "house_promo_02.flac", "house_promo_03.flac"])
                self.assertTrue(all(a != b for a, b in zip(files, files[1:])), files)     # no back-to-back repeat
                self.assertTrue(all(s[0].kind == "promo" and s[0].info["produced"] for s in slots))
                self.assertFalse([c for c in r.calls if c[0] == "promo" and len(c) == 3])  # no TTS read
                st.playout.on_start(1, slots[0][0])
                self.assertEqual(st.store.plays()[0]["kind"], "ad")
            finally:
                st.close()

    def test_sponsor_on_air_text(self):
        from programs.registry import Sponsor
        paid = Sponsor("acme", "Acme Tea", "Fresh tea.")
        self.assertEqual(paid.on_air_text(), "Sponsored by Acme Tea. Fresh tea.")
        self.assertEqual(paid.on_air_text("Brought to you by {name}."), "Brought to you by Acme Tea. Fresh tea.")
        self.assertEqual(paid.on_air_text("Bad {label}"), "Sponsored by Acme Tea. Fresh tea.")   # bad template
        self.assertEqual(Sponsor("b", "B", "B is the sponsor of this hour.").on_air_text(),
                         "B is the sponsor of this hour.")                      # copy already says so
        self.assertEqual(Sponsor("h", "Us", "Send a dedication.", kind="house").on_air_text(), "Send a dedication.")

    async def test_paid_read_keeps_its_cap_and_empty_pool_falls_back_to_voiced_read(self):
        from programs.registry import Sponsor
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer()
            st = make(tmp, MON_14, renderer=r)
            try:
                st.registry.sponsors.append(Sponsor("acme", "Acme Tea", "Acme tea, brewed fresh every morning.",
                                                    kind="sponsor", max_per_hour=1))
                first = st.build_slot("promo", MON_14, {}, False)
                self.assertEqual((first[0].script, first[0].info.get("produced")),                 # ENG-102:
                                 ("Sponsored by Acme Tea. Acme tea, brewed fresh every morning.", None))  # labelled
                self.assertEqual((first[0].title, first[0].info["sponsored"]), ("Sponsored: Acme Tea", "acme"))
                second = st.build_slot("promo", MON_14, {}, False)               # cap reached -> produced
                self.assertTrue(second[0].info["produced"])
                st.playout.on_start(7, first[0])
                self.assertEqual(st.store.plays()[0]["kind"], "ad")
            finally:
                st.close()
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer(promos=0)
            st = make(tmp, MON_14, renderer=r)
            try:
                items = st.build_slot("promo", MON_14, {}, False)
                self.assertEqual(items[0].kind, "promo")
                self.assertTrue(any(c[0] == "promo" and c[2] for c in r.calls if len(c) == 3))   # voiced house read
                self.assertNotIn("sponsored", items[0].info)                     # house promos are not labelled
            finally:
                st.close()

    async def test_back_announce_is_voiced_over_the_outro_and_teases_the_next_song(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer()
            st = make(tmp, MON_14, renderer=r)
            try:
                st.selector.set_tracks([replace(t, outro_ms=6000) for t in LIB])
                items = st.build_slot("back_announce", MON_14, {}, True)
                self.assertEqual(len(items), 1)
                it = items[0]
                self.assertEqual(it.kind, "back_announce")
                self.assertTrue(it.track_path)                                    # the song itself carries the voice
                ctx = next(c[1] for c in r.calls if c[0] == "back_announce_outro")
                self.assertEqual(ctx["prev_track"]["title"], it.title)
                teased = ctx["next_track"]["title"]
                self.assertEqual(st.build_slot("plain", MON_14, {}, True)[0].title, teased)   # teased song airs next
                seg = st.store.get_segment(it.info["segment_id"])                 # ENG-045 audit columns
                self.assertEqual((seg["llm_model"], seg["tts_voice"], seg["ssml"]),
                                 ("template", "edge:en-IN-NeerjaNeural", "<speak>That was it.</speak>"))
                usage = st.store.usage_summary()["by_kind"]                       # ENG-105 cache hits metered
                self.assertEqual(usage["tts_cache_hit"]["units"], 1)
                self.assertEqual(usage["tts_chars_saved"]["units"], 14)
                self.assertEqual((usage["llm_tokens_input"]["units"], usage["llm_tokens_output"]["units"]),
                                 (900, 60))                                       # ENG-105 LLM tokens metered
            finally:
                st.close()
        with tempfile.TemporaryDirectory() as tmp:                                # no outro data -> standalone
            r = ProducedRenderer()
            st = make(tmp, MON_14, renderer=r)
            try:
                st.build_slot("plain", MON_14, {}, True)
                items = st.build_slot("back_announce", MON_14, {}, True)
                self.assertEqual([i.kind for i in items], ["back_announce", "plain"])
                self.assertIsNone(items[0].track_path)
                self.assertFalse([c for c in r.calls if c[0] == "back_announce_outro"])
            finally:
                st.close()

    async def test_news_airs_exactly_on_the_half_hour_and_clock_news_is_ignored(self):
        start = dt.datetime(2026, 10, 12, 7, 55, 0)
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer()
            st = make(tmp, start, preload=0.0, target=600, renderer=r)
            st.news = FakeNews()
            try:
                while await st.tick() != "idle":
                    pass
                t, airs = start, []
                for it in st.playout.items:
                    airs.append((it.kind, t))
                    t += dt.timedelta(seconds=it.duration_s)
                news_at = [a for k, a in airs if k == "news"]
                self.assertEqual(news_at, [dt.datetime(2026, 10, 12, 8, 0, 0)], airs)
                self.assertIn(("trimmed", 60.0), r.calls)                         # last song faded on the boundary
                ctx = next(c[1] for c in r.calls if c[0] == "news")
                self.assertEqual(len(ctx["news"]), 3)
                self.assertEqual([i.kind for i in st.build_slot("news", start, {}, True)], ["plain"])   # not timed
                self.assertEqual(st._fill(start, {"gap_s": 30.0, "until": start, "for": "news"})[0].kind, "filler")
            finally:
                st.close()
        with tempfile.TemporaryDirectory() as tmp:                                # news disabled: no fill, no news
            st = make(tmp, start, preload=0.0, target=600)
            try:
                while await st.tick() != "idle":
                    pass
                self.assertNotIn("news", [i.kind for i in st.playout.items])
            finally:
                st.close()

    async def test_mute_rj_keeps_music_jingles_and_produced_promos_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = ProducedRenderer()
            st = make(tmp, MON_14, preload=0.0, target=3000, renderer=r)
            st.clock = FormatClock.from_pattern("station_id,link,promo,break,weather_time,show,jingle,disclosure,"
                                                "back_announce,dedication,trivia,plain")
            st.cfg.disclosure_every_min = 1
            st.news = FakeNews()
            (Path(tmp) / "MUTE_RJ").touch()
            try:
                while await st.tick() != "idle":
                    pass
                kinds = {i.kind for i in st.playout.items}
                self.assertEqual(kinds, {"plain", "jingle", "promo"}, kinds)
                self.assertTrue(all(i.info.get("produced") for i in st.playout.items if i.kind == "promo"))
                self.assertEqual({c[0] for c in r.calls}, {"promo_files"})        # no LLM/TTS work at all
                status = json.loads((Path(tmp) / "status.json").read_text())
                self.assertTrue(status["mute_rj"])
                self.assertFalse(status["safe_mode"])
            finally:
                st.close()


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class QAGateTests(unittest.TestCase):
    """ENG-132: a segment failing audio QA is regenerated once, then replaced by music."""

    class SilentRenderer(FakeRenderer):
        def __init__(self, tmp):
            super().__init__()
            self.tmp, self.n = Path(tmp), 0

        def spoken(self, kind, ctx, *, verbatim=None, bed=False, stinger=False):
            self.calls.append((kind, ctx, verbatim))
            self.n += 1
            p = self.tmp / f"silent_{self.n}.wav"
            with wave.open(str(p), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(rj.SR)
                w.writeframes(b"\0\0" * rj.SR * 25)
            return p, 25.0, {"script": "It's 14:00.", "llm": "template"}

    def test_failing_segment_is_regenerated_once_then_not_aired(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.SilentRenderer(tmp)
            st = make(tmp, MON_14, renderer=r)
            try:
                with self.assertLogs("station", level="ERROR"):
                    items = st.build_slot("weather_time", MON_14, {}, True)
                self.assertEqual([i.kind for i in items], ["plain"])              # music instead
                self.assertEqual(len([c for c in r.calls if c[0] == "weather_time"]), 2)
                failed = st.store.segments(status="failed")
                self.assertEqual(len(failed), 1)
                self.assertTrue(any("dead air" in p or "loudness" in p for p in failed[0]["info"]["qa"]))
                self.assertEqual(st.qa_failures, 1)
            finally:
                st.close()

    def test_gate_off_only_records_the_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.SilentRenderer(tmp)
            st = make(tmp, MON_14, renderer=r)
            st.cfg.qa_gate = False
            try:
                items = st.build_slot("weather_time", MON_14, {}, True)
                self.assertEqual([i.kind for i in items], ["weather_time", "plain"])
                self.assertTrue(st.store.get_segment(items[0].info["segment_id"])["info"]["qa"])
                self.assertEqual(len(r.calls), 1)
            finally:
                st.close()


# --------------------------------------------------------------------------- #
# Real rendering (ffmpeg) with a fake TTS voice: words -> tone of matching length
# --------------------------------------------------------------------------- #

class ToneEngine(TTSEngine):
    name = "edge"

    def available(self): return True

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None):
        secs = max(0.6, rj.wc(text) / 2.6)
        n = int(secs * rj.SR)
        with wave.open(str(out_wav), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rj.SR)
            w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / rj.SR)
                                                         * (0.6 + 0.4 * math.sin(i / 900))))
                                   for i in range(n)))
        return Path(out_wav)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class RenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        data = Path(self.tmp)
        for sub in ("beds", "jingles"):
            src = ROOT / "data" / sub
            if src.exists():
                shutil.copytree(src, data / sub)
        self.reg = ContentRegistry.load(ROOT / "content")
        cfg = Config(data_dir=data, content_dir=ROOT / "content")
        self.r = Renderer(cfg, StationTemplateLLM(), self.reg, TTSRouter([ToneEngine()]), Guard(ROOT / "content"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ctx(self, kind, **kw):
        from context import builder
        prog = self.reg.program("talk_hour")
        return builder.build(kind, air_at=SAT_10, program=prog, station=self.reg.station, **kw)

    def test_long_form_show_hits_target_length(self):
        from programs.registry import ShowBlock
        prog = self.reg.program("talk_hour")
        target = 60.0
        scale = target / prog.show_target_s
        blocks = [ShowBlock(b.id, b.seconds * scale, b.optional, b.prompt) for b in prog.show_blocks]
        nxt, prev = LIB[0], LIB[1]

        def make_ctx(block, previous):
            if block.id in ("listener_corner", "sponsor"):
                return None
            return self._ctx("show_block", next_track=nxt, prev_track=prev,
                             trivia=["Radio waves travel at the speed of light."] if block.id == "trivia" else None,
                             extra={"block": {"id": block.id}, "previous_blocks": previous, "topic": "Rainy days"})
        path, dur, rep = self.r.show(blocks, make_ctx, self._ctx("show"), target)
        self.assertTrue(path.exists())
        self.assertLess(abs(dur - target), 1.5, rep["fit"])
        self.assertIn("Neon Monsoon", rep["script"])                      # closing tease
        self.assertEqual([b["id"] for b in rep["blocks"] if b.get("skipped")], ["listener_corner", "sponsor"])

    def test_spoken_segments_render_with_bed_and_pass_qa(self):
        from audio.qa import qa_problems
        ctx = self._ctx("weather_time", next_track=LIB[0], weather=Weather(static="29 degrees and clear"))
        path, dur, rep = self.r.spoken("weather_time", ctx, bed=True)
        self.assertTrue(path.exists() and dur > 2)
        self.assertIn("29 degrees", rep["script"])
        self.assertEqual(qa_problems(path, kind="weather_time"), [])
        promo = self._ctx("promo", extra={"promo": {"text": "Send a dedication from our website."}})
        path, dur, rep = self.r.spoken("promo", promo, verbatim="Send a dedication from our website.")
        self.assertEqual(rep["llm"], "verbatim")
        with self.assertRaises(ValueError):                                # verbatim text is still screened
            self.r.spoken("promo", promo, verbatim="Vote for the best party, damn it.")

    def test_length_rules_hold_after_tts_and_pass_qa(self):
        from audio.qa import qa_problems, report_problems
        from segments.spoken import LENGTH_RULES
        news = [{"headline": h, "source": "Wire"} for h in ("City opens a new metro line to the airport",
                                                            "Monsoon expected to arrive early this year",
                                                            "Local team wins the state cricket final")]
        cases = {"weather_time": dict(next_track=LIB[0], weather=Weather(static="29 degrees and clear")),
                 "dedication": dict(next_track=LIB[0], dedication=("Priya", "Happy birthday Anna!")),
                 "news": dict(news=news), "back_announce": dict(next_track=LIB[0], prev_track=LIB[1])}
        for kind, kw in cases.items():
            path, dur, rep = self.r.spoken(kind, self._ctx(kind, **kw), bed=kind == "news")
            lo, hi = LENGTH_RULES[kind]
            self.assertTrue(lo - 0.25 <= dur <= hi + 0.25, (kind, dur, rep.get("length")))
            self.assertEqual(qa_problems(path, kind=kind) + report_problems(rep), [], kind)
            self.assertTrue(rep["tts_voice"].startswith("edge:") and rep["ssml"].startswith("<speak"), kind)
        again = self.r.spoken("news", self._ctx("news", news=news), bed=True)[2]
        self.assertIn("According to Wire", again["script"])
        self.assertTrue(again.get("tts_cache", {}).get("hits"))   # same news line twice -> voice reused (ENG-105)

    def test_voiced_station_id_fits_the_station_id_length(self):
        """Render-soak bug: a voice on top of a voiced stinger (station_id_voice_*, 5-7.5 s) made 11.5 s IDs,
        outside QA's 2-10 s. Voiced IDs use voice-free stingers and budget the line around them (3-8 s)."""
        from audio.qa import qa_problems
        from segments.spoken import LENGTH_RULES, Voice, render_spoken
        jingles = Path(self.tmp) / "jingles"
        if not jingles.exists():
            self.skipTest("station jingles missing (scripts/make_station_assets.py)")
        for _ in range(10):
            sting = self.r.stinger_file()
            self.assertIsNotNone(sting)
            self.assertNotIn("voice", sting.stem)
        lo, hi = LENGTH_RULES["station_id"]
        for _ in range(3):
            path, dur, rep = self.r.spoken("station_id", self._ctx("station_id", next_track=LIB[0]), stinger=True)
            self.assertTrue(lo - 0.25 <= dur <= hi + 0.25, (dur, rep.get("length"), rep["script"]))
            self.assertEqual(qa_problems(path, kind="station_id"), [])
        # even a long stinger cannot push the item past the length: it is dropped, the line stays
        longest = max(jingles.glob("*.flac"), key=rj.duration_s)
        with tempfile.TemporaryDirectory() as w:
            out = Path(w) / "id.flac"
            rep = render_spoken(self._ctx("station_id", next_track=LIB[0]), StationTemplateLLM(),
                                Voice(TTSRouter([ToneEngine()]), self.reg.voice_for(self.reg.program("talk_hour"))),
                                Path(w) / "work", out, stinger=longest, length=(lo, hi), **self.r._checks())
            self.assertLessEqual(rep["seconds"], hi + 0.25, rep)

    def test_verbatim_reads_bypass_repetition_but_not_moderation(self):
        """Render-soak bug: the same sponsor/promo text twice scored similarity 1.0 against the
        anti-repetition window and the promo was skipped. Produced/verbatim copy airs as written."""
        text = "Send a dedication from our website, any time of day."
        ctx = self._ctx("promo", extra={"promo": {"text": text}})
        self.r.spoken("promo", ctx, verbatim=text)
        self.r.guard.accepted(text)                       # aired once: now in the repetition window
        generated = self.r.guard.check({"text": text, "used_facts": []}, ctx, 40)
        self.assertTrue(any("too similar" in p for p in generated), generated)   # RJ talk is still guarded
        path, dur, rep = self.r.spoken("promo", ctx, verbatim=text)              # the promo is not skipped
        self.assertEqual((rep["llm"], rep["script"]), ("verbatim", text))
        disclosure = self.reg.station["disclosure_line"]
        for _ in range(2):
            self.r.guard.accepted(disclosure)
            self.assertEqual(self.r.spoken("disclosure", self._ctx("disclosure", extra={"disclosure_line": disclosure}),
                                           verbatim=disclosure)[2]["llm"], "verbatim")
        bad = "Vote for the best party, damn it."
        self.r.guard.accepted(bad)
        with self.assertRaises(ValueError):               # moderation / blocklist still apply
            self.r.spoken("promo", ctx, verbatim=bad)

    def test_back_announce_over_outro_starts_after_the_vocals(self):
        from audio.qa import qa_problems, report_problems
        demo = ROOT / "data" / "music" / "neon_monsoon.flac"
        if not demo.exists():
            self.skipTest("demo library missing")
        track = rj.load_track(demo, demo.with_suffix(".json"))
        track.outro_ms = 6000
        ctx = self._ctx("back_announce", next_track=LIB[2], prev_track=track)
        path, dur, rep = self.r.back_announce(track, ctx)
        self.assertIn(track.title, rep["script"])
        self.assertTrue(rep["voice_in_outro"])
        self.assertGreaterEqual(rep["voice_start_s"], rep["outro_start_s"])
        self.assertTrue(5.0 <= rep["length"]["voice_s"] <= 10.0, rep["length"])
        self.assertGreater(rep["duck_depth_db"], 3)
        self.assertGreaterEqual(dur, rj.duration_s(demo) - 0.1)                 # the whole song is in the item
        self.assertEqual(qa_problems(path, kind="link") + report_problems(rep), [])
        track.outro_ms = 300
        with self.assertRaises(ValueError):                                      # no outro -> standalone instead
            self.r.back_announce(track, ctx)

    def test_link_uses_program_voice_router(self):
        demo = ROOT / "data" / "music" / "neon_monsoon.flac"
        if not demo.exists():
            self.skipTest("demo library missing")
        track = rj.load_track(demo, demo.with_suffix(".json"))
        ctx = self._ctx("link", next_track=track)
        path, dur, rep = self.r.link(track, ctx)
        self.assertTrue(path.exists())
        self.assertEqual(rep["tts_engine"], "edge")                        # went through the TTS router
        self.assertTrue(rep["voice_ends_before_vocals"])


if __name__ == "__main__":
    unittest.main()
