"""Format clock, rule selector, rundown, similarity, track analysis and ingest
(ENG-021/022/023/024/047/103). Run: cd tests && python -m unittest test_clock_selector -v"""
from __future__ import annotations

import json
import random
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import rj_poc as rj  # noqa: E402
from audio.analysis import analyze_track  # noqa: E402
from clock.format_clock import DaypartMap, FormatClock, load_clocks, parse_slot  # noqa: E402
from ingest import MusicBrainzClient, ingest_file, main as ingest_main, merge_meta  # noqa: E402
from library import Clock, Selector  # noqa: E402
from selector.rules import RuleSelector, SelectorConfig, target_energy, tempo_flow  # noqa: E402
from selector.rundown import build_rundown  # noqa: E402
from selector.similarity import DIM, feature_vector, similar  # noqa: E402

POC = Path(__file__).resolve().parent.parent
CLOCKS = POC / "content" / "clocks"
MUSIC = POC / "data" / "music"
WED = datetime(2026, 10, 7)          # a Wednesday
SAT = datetime(2026, 10, 10)
NO_RANDOM = {"random": 0.0}


def T(title, artist, intro=8000, **kw):
    return rj.Track(title, artist, Path(f"/music/{title}.flac"), intro, **kw)


def cfg(**kw):
    w = kw.pop("weights", {})
    return SelectorConfig(weights={**SelectorConfig().weights, **w}, **kw)


def write_yaml(d: Path, name: str, text: str):
    (d / name).write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- #
# Format clock (ENG-022)
# --------------------------------------------------------------------------- #

class FormatClockTests(unittest.TestCase):
    def test_shipped_clocks_load_and_daypart_mapping(self):
        clock = FormatClock.from_dir(CLOCKS)
        self.assertTrue({"default_hour", "morning_drive", "night", "talk_hour"} <= set(clock.clocks))
        cases = [(WED.replace(hour=7), "morning_drive"), (SAT.replace(hour=7), "default_hour"),
                 (SAT.replace(hour=10, minute=30), "talk_hour"), (WED.replace(hour=23), "night"),
                 (WED.replace(hour=1, minute=30), "night"),        # wraps from Tuesday 22:00
                 (WED.replace(hour=2, minute=30), "default_hour"), (WED.replace(hour=14), "default_hour")]
        for now, cid in cases:
            self.assertEqual(clock.active_clock(now), cid, now)
        kinds = {s.kind for specs in clock.clocks.values() for s in specs} | {t.kind for t in clock.timed}
        self.assertTrue({"station_id", "jingle", "promo", "news", "trivia", "weather_time", "dedication",
                         "back_announce", "disclosure", "link", "plain", "show"} <= kinds)
        # ENG-056: news is a hard-timed slot at :00 and :30, never part of a cycle
        self.assertNotIn("news", {s.kind for specs in clock.clocks.values() for s in specs})
        self.assertEqual([(t.kind, t.at_minutes) for t in clock.timed], [("news", [0, 30])])

    def test_next_timed_returns_the_next_boundary(self):
        clock = FormatClock.from_dir(CLOCKS)
        slot, at = clock.next_timed(WED.replace(hour=7, minute=12, second=5))
        self.assertEqual((slot.kind, at), ("news", WED.replace(hour=7, minute=30)))
        self.assertTrue(slot.params["timed"])
        _, at = clock.next_timed(WED.replace(hour=7, minute=30))           # on the boundary itself
        self.assertEqual(at, WED.replace(hour=7, minute=30))
        _, at = clock.next_timed(WED.replace(hour=23, minute=45))          # crosses midnight
        self.assertEqual(at, WED.replace(hour=23, minute=45) + timedelta(minutes=15))
        self.assertIsNone(clock.next_timed(WED, kinds={"trivia"}))
        with self.assertRaises(ValueError):
            DaypartMap.from_dict({"timed": [{"kind": "news", "at_minutes": [75]}]})
        with self.assertRaises(ValueError):
            DaypartMap.from_dict({"timed": [{"kind": "show", "at_minutes": [0]}]})

    def test_validation_rejects_unknown_kinds_and_conditions(self):
        with self.assertRaises(ValueError):
            parse_slot({"kind": "banana"})
        with self.assertRaises(ValueError):
            parse_slot({"kind": "news", "when": {"full_moon": True}})
        with self.assertRaises(ValueError):
            parse_slot({"kind": "news", "when": {"minute_between": [0, 75]}})
        with self.assertRaises(ValueError):
            FormatClock.from_pattern("link,banana")
        with tempfile.TemporaryDirectory() as d:
            write_yaml(Path(d), "bad.yaml", "slots:\n  - {kind: news, when: {has_dedication: true}}\n")
            with self.assertRaises(ValueError):          # every slot conditional -> could air nothing
                load_clocks(d)
        with tempfile.TemporaryDirectory() as d:
            write_yaml(Path(d), "a.yaml", "slots: [plain]\n")
            write_yaml(Path(d), "schedule.yaml", "default: a\ndayparts:\n"
                       "  - {days: all, start: '06:00', end: '07:00', clock: missing}\n")
            with self.assertRaises(ValueError):
                FormatClock.from_dir(d)

    def test_engineering_plan_spelling_is_accepted(self):
        s = parse_slot({"type": "music", "slot": "A"})
        self.assertEqual((s.kind, s.params["category"]), ("plain", "A"))
        self.assertEqual(parse_slot({"type": "rj_break", "kind": "news_brief"}).kind, "news")
        self.assertEqual(parse_slot({"type": "ad_or_promo", "pool": "house"}).kind, "promo")
        self.assertEqual(parse_slot({"type": "jingle", "id": "station_id"}).params["id"], "station_id")
        self.assertEqual(parse_slot({"type": "rj_link", "kind": "intro_next"}).kind, "link")

    def test_pattern_cycles_and_legacy_next(self):
        c = FormatClock.from_pattern("link,plain,break")
        self.assertEqual([c.next_slot(WED).kind for _ in range(4)], ["link", "plain", "break", "link"])
        self.assertEqual(c.next(), "plain")

    def test_slot_params_and_needs_track(self):
        c = FormatClock.from_dir(CLOCKS)
        slots = [c.next_slot(SAT.replace(hour=10, minute=5)) for _ in range(6)]
        show = next(s for s in slots if s.kind == "show")
        self.assertEqual(show.params["duration_s"], 300)
        self.assertFalse(show.needs_track)
        self.assertTrue(next(s for s in slots if s.kind == "plain").needs_track)
        self.assertEqual(show.clock_id, "talk_hour")

    def _cond_clock(self, d: Path):
        write_yaml(d, "c.yaml", """id: c
slots:
  - {kind: plain}
  - {kind: dedication, when: {has_dedication: true}}
  - {kind: weather_time, when: {weather_available: true}}
  - {kind: news, when: {minute_between: [0, 10]}}
  - {kind: disclosure, when: {every_n_hours: 1}}
  - {kind: trivia, when: {dayparts: [night]}}
""")
        return FormatClock.from_dir(d)

    def test_conditional_slots_are_skipped_when_false(self):
        with tempfile.TemporaryDirectory() as d:
            c = self._cond_clock(Path(d))
            at = WED.replace(hour=14, minute=20)
            kinds = [c.next_slot(at).kind for _ in range(6)]
            # dedication/weather/news(:20)/trivia(afternoon) false; disclosure once this hour
            self.assertEqual(kinds, ["plain", "disclosure", "plain", "plain", "plain", "plain"])
        with tempfile.TemporaryDirectory() as d:
            c = self._cond_clock(Path(d))
            at = WED.replace(hour=23, minute=5)
            cond = {"has_dedication": True, "weather_available": True}
            kinds = [c.next_slot(at, cond).kind for _ in range(7)]
            self.assertEqual(kinds, ["plain", "dedication", "weather_time", "news", "disclosure", "trivia", "plain"])
            # next hour: disclosure allowed again
            later = [c.next_slot(at + timedelta(hours=1), cond).kind for _ in range(6)]
            self.assertIn("disclosure", later)

    def test_daypart_switch_restarts_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            write_yaml(p, "day.yaml", "slots: [link, plain, break]\n")
            write_yaml(p, "early.yaml", "slots: [station_id, plain]\n")
            write_yaml(p, "schedule.yaml", "default: day\ndayparts:\n"
                       "  - {days: weekdays, start: '06:00', end: '07:00', clock: early}\n")
            c = FormatClock.from_dir(p)
            self.assertEqual([c.next_slot(WED.replace(hour=5, minute=50)).kind for _ in range(2)], ["link", "plain"])
            s = c.next_slot(WED.replace(hour=6))
            self.assertEqual((s.kind, s.clock_id, s.index), ("station_id", "early", 0))
            self.assertEqual(c.next_slot(WED.replace(hour=7)).kind, "link")   # back to the start of `day`
            self.assertEqual(c.next_slot(SAT.replace(hour=6)).kind, "plain")  # weekend -> still `day`

    def test_daypart_map_unquoted_times(self):
        m = DaypartMap.from_dict({"default": "x", "dayparts": [{"days": "all", "start": 360, "end": 420,
                                                                 "clock": "y"}]})
        self.assertEqual(m.clock_for(WED.replace(hour=6, minute=30)), "y")


# --------------------------------------------------------------------------- #
# Rule selector (ENG-023 / ENG-024)
# --------------------------------------------------------------------------- #

def big_library(n_artists=70, per_artist=2):
    rnd = random.Random(0)
    return [T(f"s{a}_{k}", f"Artist {a}", duration_s=240, bpm=rnd.uniform(90, 130), energy=rnd.random(),
              language="en" if a % 3 else "ta") for a in range(n_artists) for k in range(per_artist)]


class RuleSelectorTests(unittest.TestCase):
    def test_duck_type_compatible_with_library_selector(self):
        lib = [T("a", "A"), T("b", "B", intro=0), T("c", "C"), T("d", "D"), T("e", "E")]
        sel = RuleSelector(lib, history=[("/music/a.flac", "A")], rng=random.Random(1))
        for _ in range(20):
            t = sel.pick(need_intro=True)
            self.assertGreaterEqual(t.intro_ms, 4000)
            self.assertNotEqual(t.title, "a")              # untimed history: item-count gap
        sel.record(t)
        self.assertEqual(sel.history[-1].path, str(t.path))
        self.assertIsNotNone(sel.history[-1].played_at)
        sel.set_tracks([T("z", "Z")])
        self.assertEqual(sel.pick().title, "z")
        with self.assertRaises(LookupError):
            RuleSelector([]).pick()

    def test_time_gaps_hold_over_a_simulated_day(self):
        lib = big_library()
        sel = RuleSelector(lib, rng=random.Random(5))
        t0 = WED.replace(hour=0)
        plays = []
        for i in range(360):                         # 24 h of 4-minute songs
            at = t0 + timedelta(minutes=4 * i)
            tr = sel.pick(air_at=at)
            self.assertEqual(sel.last_pick["relaxed"], [], at)
            sel.record(tr, air_at=at)
            plays.append((at, tr))
        last_song, last_artist = {}, {}
        for at, tr in plays:
            if tr.path in last_song:
                self.assertGreaterEqual(at - last_song[tr.path], timedelta(minutes=60))
            if tr.artist in last_artist:
                self.assertGreaterEqual(at - last_artist[tr.artist], timedelta(minutes=240))
            last_song[tr.path] = last_artist[tr.artist] = at

    def test_air_at_drives_song_gap(self):
        a, b = T("a", "A"), T("b", "B")
        sel = RuleSelector([a, b], config=cfg(song_gap_items=0, artist_gap_items=0, artist_gap_min=0))
        sel.record(a, air_at=WED.replace(hour=9))
        for _ in range(10):
            self.assertEqual(sel.pick(air_at=WED.replace(hour=9, minute=30)).title, "b")
        sel.history.clear()
        sel.record(b, air_at=WED.replace(hour=9))
        sel.record(a, air_at=WED.replace(hour=8))
        self.assertEqual(sel.pick(air_at=WED.replace(hour=9, minute=30)).title, "a")  # a: 90 min ago

    def test_item_count_fallback_for_untimed_history(self):
        lib = [T(x, x.upper()) for x in "abcde"]
        hist = [("/music/a.flac", "A"), ("/music/b.flac", "B"), ("/music/c.flac", "C")]
        sel = RuleSelector(lib, history=hist, rng=random.Random(2))
        for _ in range(30):
            self.assertIn(sel.pick(air_at=WED).title, {"d", "e"})

    def test_explicit_only_in_allowed_dayparts(self):
        lib = [T("clean", "A"), T("rude", "B", explicit=True)]
        sel = RuleSelector(lib, config=cfg(song_gap_items=0, artist_gap_items=0), rng=random.Random(3))
        self.assertEqual({sel.pick(air_at=WED.replace(hour=8)).title for _ in range(40)}, {"clean"})
        self.assertIn("rude", {sel.pick(air_at=WED.replace(hour=23)).title for _ in range(60)})
        only = RuleSelector([T("rude", "B", explicit=True)])
        with self.assertLogs("selector", "WARNING"):
            self.assertEqual(only.pick(air_at=WED.replace(hour=8)).title, "rude")   # never return nothing
        self.assertEqual(only.last_pick["relaxed"], ["protected"])

    def test_licence_rules(self):
        lib = [T("old", "A", licence="L1", licence_expires="2026-01-01"), T("none", "B"),
               T("ok", "C", licence="L2", licence_expires="2030-01-01")]
        loose = RuleSelector(lib, config=cfg(song_gap_items=0, artist_gap_items=0), rng=random.Random(4))
        self.assertNotIn("old", {loose.pick(air_at=WED).title for _ in range(60)})
        strict = RuleSelector(lib, config=cfg(require_licence=True, song_gap_items=0, artist_gap_items=0))
        self.assertEqual({strict.pick(air_at=WED).title for _ in range(30)}, {"ok"})

    def test_language_quota(self):
        lib = [T(f"en{i}", f"E{i}", language="en") for i in range(5)] + [T("ta0", "T0", language="ta")]
        sel = RuleSelector(lib, config=cfg(language_quota={"en": 0.6}), rng=random.Random(6))
        for i in range(4):
            sel.record(lib[i], air_at=WED.replace(hour=9, minute=10 * i))
        self.assertEqual(sel.pick(air_at=WED.replace(hour=9, minute=45)).language, "ta")
        # outside the 60-min window the quota is not binding
        self.assertIn("en", {sel.pick(air_at=WED.replace(hour=12)).language for _ in range(30)})

    def test_relaxation_never_returns_nothing(self):
        sel = RuleSelector([T("only", "X")])
        for i in range(5):
            at = WED + timedelta(minutes=i)
            t = sel.pick(air_at=at, category="A", need_intro=True)
            sel.record(t, air_at=at)
            self.assertEqual(t.title, "only")
        self.assertIn("song_gap_items", sel.last_pick["relaxed"])

    def test_relaxation_keeps_item_gap_before_dropping_it(self):
        lib = [T(x, "Same") for x in "abcd"]
        sel = RuleSelector(lib, rng=random.Random(7))
        seq = []
        for i in range(40):
            at = WED + timedelta(minutes=4 * i)
            t = sel.pick(air_at=at)
            sel.record(t, air_at=at)
            seq.append(t.title)
        for i in range(3, len(seq)):
            self.assertNotIn(seq[i], seq[i - 3:i])     # 4 songs, gap 3 items: still honoured

    def test_category_filter_with_fallback(self):
        lib = [T("hit", "A", tags=["A"]), T("recurrent", "B", tags=["B"]), T("lib", "C", tags=["c"])]
        sel = RuleSelector(lib, config=cfg(song_gap_items=0, artist_gap_items=0), rng=random.Random(8))
        self.assertEqual({sel.pick(air_at=WED, category="A").title for _ in range(20)}, {"hit"})
        self.assertEqual({sel.pick(air_at=WED, category="C").title for _ in range(20)}, {"lib"})
        self.assertIsNotNone(sel.pick(air_at=WED, category="Z"))
        self.assertEqual(sel.last_pick["relaxed"], ["category"])

    def test_bpm_jump_penalised(self):
        self.assertEqual(tempo_flow(100, 120), 1.0)
        self.assertLess(tempo_flow(100, 130), 1.0)
        self.assertEqual(tempo_flow(100, 160), 0.0)
        prev = T("prev", "P", bpm=100)
        lib = [prev, T("smooth", "S", bpm=110), T("jumpy", "J", bpm=150)]
        sel = RuleSelector(lib, config=cfg(top_k=1, weights=NO_RANDOM), rng=random.Random(9))
        sel.record(prev, air_at=WED)
        self.assertEqual(sel.pick(air_at=WED + timedelta(minutes=4)).title, "smooth")
        self.assertEqual(sel.last_pick["parts"]["tempo"], 1.0)

    def test_energy_curve_follows_daypart(self):
        curve = SelectorConfig().energy_curve
        self.assertLess(target_energy(curve, WED.replace(hour=5, minute=30)),
                        target_energy(curve, WED.replace(hour=10, minute=30)))       # morning ramps up
        self.assertGreater(target_energy(curve, WED.replace(hour=21, minute=30)),
                           target_energy(curve, WED.replace(hour=4)))                 # night ramps down
        lib = [T("calm", "A", energy=0.3), T("hype", "B", energy=0.85)]
        sel = RuleSelector(lib, config=cfg(top_k=1, weights=NO_RANDOM, song_gap_items=0, artist_gap_items=0))
        self.assertEqual(sel.pick(air_at=WED.replace(hour=3)).title, "calm")
        self.assertEqual(sel.pick(air_at=WED.replace(hour=10, minute=30)).title, "hype")

    def test_weighted_random_among_top_k(self):
        lib = [T(f"t{i}", f"A{i}", popularity=p) for i, p in enumerate([1.0, 0.95, 0.2, 0.1, 0.0])]
        sel = RuleSelector(lib, config=cfg(top_k=2, weights={"random": 0.0, "popularity": 1.0}),
                           rng=random.Random(10))
        picks = {sel.pick(air_at=WED).title for _ in range(200)}
        self.assertEqual(picks, {"t0", "t1"})

    def test_similarity_as_scoring_input(self):
        seed = T("seed", "S", mood="calm", bpm=80, energy=0.2, language="ta", genre="melody")
        twin = T("twin", "A", mood="calm", bpm=82, energy=0.25, language="ta", genre="melody")
        other = T("other", "B", mood="energetic", bpm=140, energy=0.9, language="en", genre="edm")
        sel = RuleSelector([twin, other], config=cfg(top_k=1, weights={"random": 0.0, "similarity": 5.0},
                                                     song_gap_items=0, artist_gap_items=0))
        self.assertEqual(sel.pick(air_at=WED.replace(hour=14), like=seed).title, "twin")

    def test_peek_and_snapshot_do_not_change_state(self):
        sel = RuleSelector([T(x, x) for x in "abcdef"], rng=random.Random(11))
        state = sel.snapshot()
        peeked = sel.peek(air_at=WED)
        self.assertEqual(sel.pick(air_at=WED).title, peeked.title)
        sel.restore(state)
        self.assertEqual(len(sel.history), 0)


# --------------------------------------------------------------------------- #
# Rundown (ENG-047)
# --------------------------------------------------------------------------- #

class RundownTests(unittest.TestCase):
    def setUp(self):
        self.lib = big_library(20, 2)

    def test_thirty_minute_rundown_from_yaml_clock(self):
        clock = FormatClock.from_dir(CLOCKS)
        sel = RuleSelector(self.lib, rng=random.Random(12))
        start = WED.replace(hour=8)
        before_clock, before_hist = clock.snapshot(), list(sel.history)
        rd = build_rundown(clock, sel, start, minutes=30, conditions={"weather_available": True})
        self.assertEqual(rd[0].air_at, start)
        self.assertTrue(all(a.air_at < b.air_at for a, b in zip(rd, rd[1:])))
        end = rd[-1].air_at + timedelta(seconds=rd[-1].duration_s)
        self.assertGreaterEqual(end, start + timedelta(minutes=30))
        self.assertLess(rd[-1].air_at, start + timedelta(minutes=30))
        for e in rd:
            if e.kind not in ("plain", "station_id", "jingle", "promo", "show"):
                self.assertIn("next_track", e.info, e)     # every link/break knows its next song
        self.assertEqual(rd[0].clock_id, "morning_drive")
        self.assertEqual(clock.snapshot(), before_clock)   # dry run: nothing consumed
        self.assertEqual(list(sel.history), before_hist)
        self.assertIsInstance(rd[0].to_dict()["air_at"], str)

    def test_n_items_and_legacy_objects(self):
        rd = build_rundown(Clock(["link", "plain", "break"]), Selector(self.lib, rng=random.Random(1)),
                           WED, minutes=600, items=7)
        self.assertEqual(len(rd), 7)
        self.assertEqual([e.kind for e in rd[:4]], ["link", "plain", "break", "plain"])


# --------------------------------------------------------------------------- #
# Similarity (ENG-103)
# --------------------------------------------------------------------------- #

class SimilarityTests(unittest.TestCase):
    def test_similar_ranks_closest_first(self):
        seed = T("seed", "S", mood="calm", bpm=80, energy=0.2, language="ta", genre="melody")
        lib = [seed, T("far", "B", mood="energetic", bpm=150, energy=0.95, language="en", genre="edm"),
               T("near", "A", mood="calm", bpm=84, energy=0.25, language="ta", genre="melody"),
               T("mid", "C", mood="calm", bpm=120, energy=0.6, language="en")]
        v = feature_vector(seed)
        self.assertEqual(v.shape, (DIM,))
        self.assertAlmostEqual(float((v ** 2).sum()), 1.0, places=6)
        res = similar(seed, lib, k=2)
        self.assertEqual([t.title for t, _ in res], ["near", "mid"])
        self.assertGreater(res[0][1], res[1][1])


# --------------------------------------------------------------------------- #
# Analysis + ingest (ENG-021)
# --------------------------------------------------------------------------- #

class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.wav = cls.tmp / "synth.wav"
        cls.meta = rj.synth_demo_song(cls.wav, cls.tmp / "synth.json", bpm=120, intro_bars=4, body_bars=8)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_synthetic_song(self):
        r = analyze_track(self.wav, bpm_backend="numpy")
        self.assertAlmostEqual(r["duration_s"], 12 * 2.0 + 0.1, delta=0.05)
        self.assertAlmostEqual(r["intro_ms"], self.meta["intro_ms"], delta=150)
        self.assertAlmostEqual(r["bpm"], 120, delta=2)
        self.assertTrue(0 <= r["energy"] <= 1)
        self.assertLess(r["outro_ms"], 2000)
        if shutil.which("ffmpeg"):
            self.assertLess(abs(r["lufs"] - (-14)), 12)

    def test_no_intro_when_song_starts_full(self):
        wav = self.tmp / "nointro.wav"
        rj.synth_demo_song(wav, self.tmp / "nointro.json", bpm=110, intro_bars=0, body_bars=8)
        self.assertEqual(analyze_track(wav, lufs=False)["intro_ms"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg") and MUSIC.exists() and any(MUSIC.glob("*.flac")), "needs demo flacs")
    def test_demo_library_intro_accuracy(self):
        for f in sorted(MUSIC.glob("*.flac")):
            want = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))["intro_ms"]
            got = analyze_track(f, lufs=False, bpm_backend="numpy")["intro_ms"]
            self.assertLess(abs(got - want), 150, f.name)


class FakeStore:
    def __init__(self):
        self.rows = []

    def upsert_track(self, meta):
        self.rows.append(meta)
        return len(self.rows)


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wav = self.tmp / "song.wav"
        rj.synth_demo_song(self.wav, self.tmp / "song.json", bpm=100, intro_bars=4, body_bars=6)
        side = json.loads((self.tmp / "song.json").read_text())
        side.update(intro_ms=1234, facts=["Operator fact."])
        (self.tmp / "song.json").write_text(json.dumps(side))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def side(self):
        return json.loads((self.tmp / "song.json").read_text())

    def test_human_fields_kept_unless_force(self):
        store = FakeStore()
        r = ingest_file(self.wav, write=True, store=store)
        s = self.side()
        self.assertEqual((s["intro_ms"], s["facts"]), (1234, ["Operator fact."]))
        self.assertAlmostEqual(s["analysis"]["intro_ms"], 9600, delta=150)
        self.assertIsNotNone(s["bpm"])
        self.assertGreater(s["duration_s"], 20)
        self.assertEqual(r["status"], "needs_licence")
        self.assertIn("missing licence reference", r["issues"])
        self.assertFalse(store.rows[0]["active"])
        self.assertEqual(store.rows[0]["path"], str(self.wav))
        ingest_file(self.wav, write=True, force=True)
        self.assertAlmostEqual(self.side()["intro_ms"], 9600, delta=150)
        self.assertEqual(self.side()["facts"], ["Operator fact."])

    def test_dry_run_writes_nothing_and_licence_allows(self):
        before = (self.tmp / "song.json").read_text()
        store = FakeStore()
        r = ingest_file(self.wav, store=store, allow_unlicensed=True)
        self.assertEqual((self.tmp / "song.json").read_text(), before)
        self.assertEqual(r["status"], "ok")
        self.assertTrue(store.rows[0]["active"])
        side = json.loads(before)
        side["licence"] = "IPRS-123"
        (self.tmp / "song.json").write_text(json.dumps(side))
        self.assertEqual(ingest_file(self.wav)["status"], "ok")

    def test_merge_meta_rules(self):
        m, changed = merge_meta({"bpm": 99, "intro_ms": 5000, "duration_s": 1.0},
                                {"bpm": 120, "intro_ms": 8000, "duration_s": 30.0, "energy": 0.5})
        self.assertEqual((m["bpm"], m["intro_ms"], m["duration_s"], m["energy"]), (99, 5000, 30.0, 0.5))
        self.assertEqual(set(changed), {"duration_s", "energy"})

    def test_musicbrainz_client_parses_and_rate_limits(self):
        calls = []

        def fake_fetch(url):
            calls.append((time.monotonic(), url))
            return {"recordings": [{"id": "mbid-1", "score": 100, "first-release-date": "1999-05-01",
                                    "releases": [{"title": "Album X"}]}]}
        mb = MusicBrainzClient(min_interval=0.2, fetch=fake_fetch)
        self.assertEqual(mb.lookup("Song", "Artist"), {"mbid": "mbid-1", "album": "Album X", "year": 1999})
        mb.lookup("Song 2", "Artist")
        self.assertGreaterEqual(calls[1][0] - calls[0][0], 0.19)
        self.assertIn("recording%3A%22Song%22", calls[0][1])
        low = MusicBrainzClient(min_interval=0, fetch=lambda u: {"recordings": [{"id": "x", "score": 40}]})
        self.assertIsNone(low.lookup("a", "b"))
        r = ingest_file(self.wav, mb=MusicBrainzClient(min_interval=0, fetch=fake_fetch), write=True)
        self.assertEqual(self.side()["mbid"], "mbid-1")
        self.assertIn("mbid", r["changed"])

    def test_musicbrainz_sends_user_agent(self):
        import urllib.request
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"recordings": []}'

        def fake_urlopen(req, timeout=None):
            seen["ua"] = req.get_header("User-agent")
            return Resp()
        orig = urllib.request.urlopen
        urllib.request.urlopen = fake_urlopen
        try:
            self.assertIsNone(MusicBrainzClient(min_interval=0).lookup("a", "b"))
        finally:
            urllib.request.urlopen = orig
        self.assertTrue(seen["ua"].startswith("AI-RJ-Station/"))

    def test_cli_dry_run(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ingest_main([str(self.tmp), "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())[0]["status"], "needs_licence")


if __name__ == "__main__":
    unittest.main()
