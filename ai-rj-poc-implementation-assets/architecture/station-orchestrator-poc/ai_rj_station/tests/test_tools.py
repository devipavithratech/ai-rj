"""Evaluation / test harness tests (tools/): python -m unittest test_tools -v   (from tests/)."""
import asyncio
import contextlib
import csv
import io
import random
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

POC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC / "orchestrator"))
sys.path.insert(0, str(POC / "tools"))

import rj_poc as rj  # noqa: E402
import listening_panel  # noqa: E402
import llm_eval  # noqa: E402
import load_test  # noqa: E402
import make_demo_clip  # noqa: E402
import soak  # noqa: E402
import tts_bakeoff  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def write_tone(path, seconds, *, silence_from=None, silence_to=None, sr=44100):
    t = np.arange(int(seconds * sr)) / sr
    x = 0.3 * np.sin(2 * np.pi * 440 * t)
    if silence_from is not None:
        x[int(silence_from * sr):int(silence_to * sr)] = 0
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    return Path(path)


# --------------------------------------------------------------------------- #

class SoakTests(unittest.TestCase):
    def test_simulated_two_hours_has_no_dead_air_and_bounded_growth(self):
        import logging
        logging.getLogger("station").setLevel(logging.CRITICAL)
        rep = asyncio.run(soak.simulate(2.0, fail_rate=0.05, seed=3))
        self.assertTrue(rep["pass"], rep["checks"])
        self.assertEqual(rep["underrun_s"], 0)
        self.assertGreater(rep["items_aired"], 20)
        self.assertEqual(rep["db_rows"], rep["items_pushed"])       # one row per item, not per tick
        self.assertLess(rep["real_seconds"], 30)

    def test_sim_liquidsoap_counts_underruns(self):
        clock = soak.SimClock()
        ls = soak.SimLiquidsoap(clock, {})
        ls.queue.append((1, 10.0))
        ls._start_next(0.0)
        ls.advance_to(25.0)
        clock.t = 25.0
        self.assertEqual((ls.aired, ls.underrun_s), (1, 15.0))
        ls.advance_to(30.0)
        self.assertEqual(ls.underruns, [(10.0, 20.0)])              # contiguous gap merged

    def test_sim_liquidsoap_ground_truth_buffer(self):
        clock = soak.SimClock()
        ls = soak.SimLiquidsoap(clock, {})
        ls.queue += [(1, 10.0), (2, 5.0)]
        ls._start_next(0.0)
        clock.t = 4.0
        self.assertAlmostEqual(ls.buffered(), 6.0 + 5.0)

    def test_qa_pushed_dedupes_and_maps_songs(self):
        seen = []

        def qa(path, kind):
            seen.append((Path(path).name, kind))
            return ["too loud"] if kind == "link" else []
        rows = soak.qa_pushed([{"path": "/a/s.flac", "kind": "plain", "duration_s": 3},
                               {"path": "/a/s.flac", "kind": "plain", "duration_s": 3},
                               {"path": "/a/l.flac", "kind": "link", "duration_s": 3}], qa_fn=qa)
        self.assertEqual(seen, [("s.flac", "song"), ("l.flac", "link")])
        self.assertEqual([r["problems"] for r in rows], [[], ["too loud"]])

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_render_mode_runs_real_station_on_real_files(self):
        """--render plumbing: real Station + Playout + telnet stand-in, real WAV files probed for length,
        clock jumps while idle. The renderer is a fast stand-in (the real one needs network TTS)."""
        import logging
        logging.getLogger("station").setLevel(logging.CRITICAL)
        soak.use_orchestrator()
        from library import Clock, Selector, Store
        from playout import Playout
        from station import Station
        from weather import Weather

        class FileRenderer:
            def __init__(self, d):
                self.d, self.n = Path(d), 0

            def _wav(self, kind, seconds):
                self.n += 1
                return write_tone(self.d / f"{self.n}_{kind}.wav", seconds), seconds

            def plain(self, track):
                return self._wav("song", 12.0)

            def link(self, track, ctx):
                return (*self._wav("link", 12.0), {"script": f"Here's {track.title}."})

            def brk(self, ctx):
                return (*self._wav("break", 4.0), {"script": "Break."})

            def generic_fallback(self, kind):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            def factory(cfg):
                cfg.clock_pattern = "link,plain,break,plain"
                if hasattr(cfg, "qa_gate"):
                    cfg.qa_gate = False                 # synthetic tones are not broadcast-loud
                return Station(cfg, Playout("127.0.0.1", 1), Selector(soak.sim_library(), rng=random.Random(1)),
                               Store(Path(tmp) / "s.db"), Clock(cfg.clock_pattern.split(",")), FileRenderer(tmp),
                               Weather(static="29 degrees"), None)
            rep = asyncio.run(soak.render_soak(0.05, workdir=Path(tmp) / "data", target_buffer_s=60, min_buffer_s=10,
                                               qa=False, station_factory=factory, assets_from=Path(tmp) / "none"))
        self.assertTrue(rep["checks"]["air_time_reached"], rep)
        self.assertEqual(rep["underrun_s"], 0)
        self.assertTrue(rep["checks"]["no_unknown_pushes"])        # durations came from the real files
        self.assertGreaterEqual(rep["min_buffer_s_observed"], 10)
        self.assertEqual(set(rep["items_by_kind"]), {"link", "plain", "break"})
        self.assertIn("Render soak", soak.format_render_report(rep))

    def test_parse_silencedetect(self):
        err = ("[silencedetect @ 0x1] silence_start: 4.5\n"
               "[silencedetect @ 0x1] silence_end: 7.5 | silence_duration: 3.0\n"
               "[silencedetect @ 0x1] silence_start: 55\n")
        self.assertEqual(soak.parse_silencedetect(err, 60), [
            {"start": 4.5, "duration": 3.0}, {"start": 55.0, "duration": 5.0, "open": True}])

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_monitor_detects_silence_in_a_real_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav = write_tone(Path(tmp) / "s.wav", 8, silence_from=3, silence_to=6.5)
            w = soak.monitor_window(str(wav), 8, min_silence_s=2.0)
            self.assertFalse(w["ok"])
            self.assertEqual(len(w["silences"]), 1)
            self.assertAlmostEqual(w["silences"][0]["duration"], 3.5, delta=0.3)
            rep = soak.monitor(str(wav), 1, Path(tmp) / "r.jsonl", window_s=8, max_windows=1)
            self.assertEqual((rep["windows"], rep["bad_windows"]), (1, 1))
            self.assertEqual(len((Path(tmp) / "r.jsonl").read_text().splitlines()), 1)


# --------------------------------------------------------------------------- #

async def stream_server(mode="ok", rate=32000):
    """Tiny HTTP 'Icecast': streams `rate` bytes/s; mode 'drop' closes after 0.2 s, '404' refuses."""
    async def handle(reader, writer):
        try:
            while (await reader.readline()) not in (b"\r\n", b""):
                pass
            if mode == "404":
                writer.write(b"HTTP/1.0 404 Not Found\r\n\r\n")
                await writer.drain()
                return
            writer.write(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\n\r\n")
            loop = asyncio.get_running_loop()
            start, sent = loop.time(), 0
            t_end = start + (0.2 if mode == "drop" else 30)
            while loop.time() < t_end:
                # pace by elapsed time, not by sleep count: Windows timers are ~15.6 ms coarse, so
                # "chunk + sleep(0.05)" delivered well under `rate` and the load test flaked
                due = int(rate * (loop.time() - start + 0.05)) - sent
                if due > 0:
                    writer.write(bytes(due))
                    sent += due
                    await writer.drain()
                await asyncio.sleep(0.05)
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/live.mp3"


class LoadTestTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_listeners_receive_audio(self):
        server, url = await stream_server()
        try:
            res = await load_test.run(url, 25, ramp_s=0.2, duration_s=1.0)
        finally:
            server.close()
        s = load_test.summarize(res, expected_bps=16000)   # test server paces loosely (~24-32 kB/s)
        self.assertEqual((s["connected"], s["failed"], s["dropped"]), (25, 0, 0))
        self.assertGreater(s["mean_bytes_per_s"], 16000)
        self.assertTrue(s["pass"], s)

    async def test_drops_and_http_errors_are_reported(self):
        server, url = await stream_server("drop")
        bad, bad_url = await stream_server("404")
        try:
            dropped = await load_test.run(url, 3, ramp_s=0, duration_s=1.0)
            refused = await load_test.run(bad_url, 2, ramp_s=0, duration_s=0.5)
        finally:
            server.close(); bad.close()
        self.assertEqual(load_test.summarize(dropped)["dropped"], 3)
        s = load_test.summarize(refused)
        self.assertEqual((s["failed"], s["pass"]), (2, False))
        self.assertIn("HTTP 404", s["errors"])

    async def test_unreachable_host(self):
        res = await load_test.run("http://127.0.0.1:1/x", 1, ramp_s=0, duration_s=0.2, timeout=1)
        self.assertEqual(load_test.summarize(res)["failed"], 1)


# --------------------------------------------------------------------------- #

class ListeningPanelTests(unittest.TestCase):
    def test_aggregates_and_reports_against_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "w.csv"
            rng = random.Random(0)
            with open(p, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["week", "date", "listener_id", "segment_id", "segment_type", "voice", "language",
                            "naturalness", "repetitiveness", "annoyance", "pronunciation", "comments"])
                for week, base in (("2026-W40", 3), ("2026-W41", 4)):
                    for lid in range(10):
                        for seg, typ in (("s1", "link"), ("s2", "break")):
                            nat = base + (1 if typ == "link" and rng.random() < 0.5 else 0)
                            w.writerow([week, "", f"L{lid}", f"{week}-{seg}", typ, "edge-ta", "ta", nat, 2, 1, 4,
                                        "too fast" if typ == "break" else ""])
                w.writerow(["2026-W41", "", "L99", "x", "link", "edge-ta", "ta", "9", "", "", "", ""])
            rows, problems = listening_panel.load_rows([p])
            self.assertEqual(len(problems), 1)                         # naturalness=9 rejected
            agg = listening_panel.aggregate([r for r in rows if r["week"] == "2026-W41"], "segment_type")
            self.assertEqual(agg["break"]["naturalness"], 4.0)
            self.assertEqual(agg["link"]["listeners"], 11)
            md = listening_panel.report(rows)
            self.assertIn("## Week 2026-W41", md)
            self.assertIn("target MET", md)
            self.assertIn("target NOT MET", md)                        # W40 averages < 4
            self.assertIn("### By segment type", md)
            self.assertIn("too fast", md)

    def test_template_has_expected_columns(self):
        header = listening_panel.TEMPLATE.read_text(encoding="utf-8").splitlines()[0].split(",")
        for col in ("week", "listener_id", "segment_type", "voice", *listening_panel.METRICS):
            self.assertIn(col, header)


# --------------------------------------------------------------------------- #

class FlakyLLM:
    name = "flaky"

    def __init__(self):
        self.n = 0

    def generate(self, ctx, max_words, feedback=None):
        self.n += 1
        if self.n % 2:
            raise RuntimeError("timeout")
        return {"text": "Here is a lovely song with 99 balloons and no title.", "used_facts": []}


class LlmEvalTests(unittest.TestCase):
    def test_contexts_metrics_and_blind_sheet(self):
        ctxs = llm_eval.make_contexts(12, seed=1)
        self.assertEqual(len(ctxs), 12)
        self.assertEqual({c["kind"] for c, _ in ctxs}, {"link", "break"})
        rows = llm_eval.evaluate([rj.TemplateLLM(), FlakyLLM()], ctxs, checker=rj.check_script)
        summ = {s["adapter"]: s for s in llm_eval.summarize(rows)}
        self.assertEqual(summ["template"]["pass_rate"], 1.0)
        self.assertEqual(summ["template"]["budget_adherence"], 1.0)
        self.assertEqual(summ["flaky"]["pass_rate"], 0.0)
        self.assertEqual(summ["flaky"]["error_rate"], 0.5)
        # only guardrail-passing outputs go to raters -> template vs flaky gives no pairs
        self.assertEqual(llm_eval.ab_sheet(rows, ctxs)[0], [])

    def test_ab_sheet_is_blind_and_scorable(self):
        class Other(rj.TemplateLLM):
            name = "other"
        ctxs = llm_eval.make_contexts(8, seed=2)
        rows = llm_eval.evaluate([rj.TemplateLLM(), Other()], ctxs, checker=rj.check_script)
        sheet, key = llm_eval.ab_sheet(rows, ctxs, seed=3)
        self.assertEqual(len(sheet), 8)
        self.assertNotIn("adapter", " ".join(sheet[0].keys()))
        self.assertEqual({k["A"] for k in key} | {k["B"] for k in key}, {"template", "other"})
        for s in sheet:
            s["preferred (A/B/tie)"] = "A"
        scores = llm_eval.score_ab(sheet, key)
        self.assertAlmostEqual(sum(v["win_rate"] * v["comparisons"] for v in scores.values()), 8)

    def test_make_adapter(self):
        self.assertEqual(llm_eval.make_adapter("template", "English").name, "template")
        self.assertEqual(llm_eval.make_adapter("ollama:llama3", "English").name, "ollama:llama3")
        with self.assertRaises(ValueError):
            llm_eval.make_adapter("nope", "English")
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = llm_eval.main(["-n", "4", "--adapters", "template", "--out", tmp])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "summary.md").exists())


# --------------------------------------------------------------------------- #

class BakeoffTests(unittest.TestCase):
    def test_bakeoff_outputs_blind_sheet_and_metrics(self):
        cfg = {"seed": 5, "scripts": [{"id": "s1", "text": "Good morning, Coimbatore!"},
                                      {"id": "s2", "text": "It's 7:42 and 29 degrees, here's a song."}],
               "voices": [{"id": "fast", "provider": "synthetic", "wpm": 180},
                          {"id": "slow", "provider": "synthetic", "wpm": 120},
                          {"id": "broken", "provider": "nonexistent"}]}

        def synth(voice, text, out_wav, work):
            if voice["provider"] == "nonexistent":
                raise RuntimeError("engine missing")
            return tts_bakeoff.synth_synthetic(text, out_wav, voice["wpm"]), "synthetic"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rep = tts_bakeoff.run(cfg, out, synth=synth)
            self.assertEqual((rep["clips"], rep["ok"]), (6, 4))
            sheet = tts_bakeoff.read_csv(out / "listening_sheet.csv")
            key = tts_bakeoff.read_csv(out / "answer_key.csv")
            self.assertEqual(len(sheet), 4)
            self.assertNotIn("voice_id", sheet[0])                        # blind
            for row in sheet:
                self.assertTrue((out / row["file"]).exists())
                self.assertNotIn("fast", row["file"]); self.assertNotIn("slow", row["file"])
            summ = {s["voice_id"]: s for s in rep["summary"]}
            self.assertAlmostEqual(summ["fast"]["mean_wpm"], 180, delta=15)
            self.assertIn("engine missing", summ["broken"]["first_error"])
            for row in sheet:                                              # two raters fill the sheet
                v = next(k["voice_id"] for k in key if k["clip_id"] == row["clip_id"])
                for c in tts_bakeoff.RATING_COLS:
                    row[c] = "5" if v == "fast" else "3"
            tts_bakeoff.write_csv(out / "r1.csv", sheet)
            tts_bakeoff.write_csv(out / "r2.csv", sheet)
            scores = tts_bakeoff.score([out / "r1.csv", out / "r2.csv"], out / "answer_key.csv")
            self.assertEqual(scores[0]["voice_id"], "fast")
            self.assertEqual((scores[0]["overall"], scores[0]["raters"]), (5.0, 2))

    def test_example_config_loads(self):
        cfg = tts_bakeoff.load_config(POC / "tools" / "templates" / "tts_bakeoff.example.yaml")
        self.assertEqual(len(cfg["scripts"]), 20)


# --------------------------------------------------------------------------- #

class DemoClipTests(unittest.TestCase):
    def test_plan_reaches_target_without_back_to_back_repeats(self):
        tracks = [rj.Track(f"t{i}", "A", Path(f"/x/{i}"), 8000 if i % 2 else 0, duration_s=60) for i in range(5)]
        plan = make_demo_clip.plan_sequence(tracks, 10, ["link", "plain", "break", "plain"], random.Random(1))
        est = sum(t.duration_s + (12 if k == "break" else 0) for k, t in plan)
        self.assertGreaterEqual(est, 600)
        self.assertTrue(all(t.intro_ms >= 4000 for k, t in plan if k == "link"))
        self.assertTrue(all(plan[i][1] is not plan[i + 1][1] for i in range(len(plan) - 1)))

    def test_missing_tts_gives_clear_error_and_exit_code_2(self):
        with mock.patch.object(rj, "synthesize", side_effect=FileNotFoundError("espeak-ng")):
            with self.assertRaises(make_demo_clip.NoTTS) as cm:
                make_demo_clip.check_tts("auto", "v", Path("."))
            self.assertIn("espeak-ng", str(cm.exception))
            with mock.patch.object(make_demo_clip, "load_library", return_value=[object()]):
                self.assertEqual(make_demo_clip.main(["--minutes", "1"]), 2)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_render_small_clip_end_to_end_with_fake_voice(self):
        def fake_synth(text, engine, voice, workdir, **prosody):
            return write_tone(Path(workdir) / "voice_raw.wav", 1.2), "fake"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for i in range(2):
                rj.synth_demo_song(tmp / f"song{i}.wav", tmp / f"song{i}.json", title=f"Song {i}", intro_bars=2,
                                   body_bars=1, seed=i)
            tracks = make_demo_clip.load_library(tmp)
            plan = [("link", tracks[0]), ("break", tracks[1])]
            with mock.patch.object(rj, "synthesize", side_effect=fake_synth):
                sheet = make_demo_clip.render(plan, tmp / "out" / "demo.mp3", llm=rj.TemplateLLM(), engine="auto",
                                              voice="v", start=rj.dt.datetime(2026, 1, 1, 7, 30), weather=None,
                                              log=lambda *_: None)
            self.assertEqual([c["kind"] for c in sheet["cues"]], ["link", "break", "plain"])
            self.assertTrue(all(c.get("script") for c in sheet["cues"] if c["kind"] != "plain"))
            total = sum(c["seconds"] for c in sheet["cues"])
            self.assertAlmostEqual(sheet["duration_s"], total, delta=1.0)
            self.assertTrue((tmp / "out" / "demo.cues.json").exists())


if __name__ == "__main__":
    unittest.main()
