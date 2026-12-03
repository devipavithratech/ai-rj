"""Inline emotion tags ("[excited] வணக்கம் சென்னை! [calm] ..."), the larger emotion set, chunked parallel
rendering and the program emotion reaching word-for-word / template scripts. No network, no ffmpeg.
Run from <POC>/tests:  python -m unittest test_emotion_tags -v"""
from __future__ import annotations

import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import rj_poc as rj  # noqa: E402
from test_tts_audio import FakeEngine, tone  # noqa: E402
from tts import prosody  # noqa: E402
from tts.base import TTSEngine, VoiceProfile, group_pieces  # noqa: E402
from tts.router import TTSRouter  # noqa: E402

TA = "[excited] வணக்கம் சென்னை! [calm] இப்போ ஒரு மெலடி…"


class TagParsingTests(unittest.TestCase):
    def test_tamil_example_splits_into_two_emotions(self):
        runs = prosody.parse_tags(TA, "warm")
        self.assertEqual([(r.emotion, r.text) for r in runs],
                         [("excited", "வணக்கம் சென்னை!"), ("calm", "இப்போ ஒரு மெலடி…")])
        self.assertEqual(prosody.strip_tags(TA), "வணக்கம் சென்னை! இப்போ ஒரு மெலடி…")

    def test_text_before_first_tag_uses_the_default_emotion(self):
        runs = prosody.parse_tags("Good morning Chennai. [happy] Here we go!", "romantic")
        self.assertEqual([r.emotion for r in runs], ["romantic", "happy"])

    def test_aliases_english_and_tamil_any_case(self):
        runs = prosody.parse_tags("[Cheerful] a [சோகம்] b [பக்தி] c [LOVE] d", None)
        self.assertEqual([r.emotion for r in runs], ["happy", "sad", "devotional", "romantic"])

    def test_pause_tags_default_ms_seconds_and_cap(self):
        runs = prosody.parse_tags("One. [pause] Two. [pause 800ms] Three. [pause 1.2s] Four. [pause 9s] Five.")
        self.assertEqual([r.pause_after_ms for r in runs], [500, 800, 1200, prosody.PAUSE_MAX_MS, 0])
        self.assertNotIn("pause", prosody.strip_tags("One. [pause] Two."))

    def test_unknown_tag_is_dropped_not_read_and_emotion_kept(self):
        with self.assertLogs("tts.prosody", "WARNING"):
            runs = prosody.parse_tags("[excited] Hi! [grumpy] there.", "warm")
        self.assertEqual(len(runs), 1)                       # same emotion, no pause -> one run
        self.assertEqual((runs[0].emotion, runs[0].text), ("excited", "Hi! there."))

    def test_numbers_in_brackets_are_not_tags(self):
        self.assertFalse(prosody.has_tags("Top [10] songs"))
        self.assertTrue(prosody.has_tags("x [calm] y"))

    def test_every_emotion_has_a_distinct_preset(self):
        self.assertGreaterEqual(len(prosody.EMOTIONS), 15)
        sigs = {(p["rate"], p["pitch_st"], p["volume_db"], p["pause_ms"]) for p in prosody.EMOTION_PRESETS.values()}
        self.assertEqual(len(sigs), len(prosody.EMOTIONS))
        for a, target in prosody.EMOTION_ALIASES.items():
            self.assertIn(target, prosody.EMOTION_PRESETS, a)

    def test_emotion_lists_are_shared(self):
        from models.db import SCRIPT_EMOTIONS
        from programs.onair import EMOTIONS
        self.assertEqual(tuple(EMOTIONS), prosody.EMOTIONS)
        self.assertEqual(tuple(SCRIPT_EMOTIONS), prosody.EMOTIONS)
        self.assertEqual(rj.SCRIPT_SCHEMA["properties"]["emotion"]["enum"], list(prosody.EMOTIONS))


class ChunkingTests(unittest.TestCase):
    def test_sentences_without_pauses_merge_up_to_the_limit(self):
        pieces = [("a" * 150 + ".", 0), ("b" * 150 + ".", 0), ("c" * 150 + ".", 0)]
        out = group_pieces(pieces, max_chars=400)
        self.assertEqual(len(out), 2)
        self.assertEqual(group_pieces([("A.", 0), ("B.", 300), ("C.", 0)]), [("A. B.", 300), ("C.", 0)])

    def test_plain_engine_makes_one_call_per_chunk_not_per_sentence(self):
        class Plain(TTSEngine):
            name = "plain"

            def __init__(self):
                self.calls = []

            def available(self):
                return True

            def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None):
                def one(s, p):
                    self.calls.append(s)
                    return tone(Path(p), 0.2)
                return self.synth_pieces(text, Path(out_wav), pauses_after_ms, one)

        tmp = Path(tempfile.mkdtemp())
        try:
            e = Plain()
            e.synth("One. Two! Three? Four.", VoiceProfile("p"), tmp / "a.wav")
            self.assertEqual(e.calls, ["One. Two! Three? Four."])            # was 4 calls
            e.calls.clear()
            out = e.synth("One. Two. Three.", VoiceProfile("p"), tmp / "b.wav", pauses_after_ms=[400])
            self.assertEqual(sorted(e.calls), ["One.", "Two. Three."])      # the pause splits, rest merged
            self.assertAlmostEqual(rj.duration_s(out), 0.2 + 0.4 + 0.2, delta=0.02)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class RouterTagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.prof = VoiceProfile("nila_ta", provider="primary", fallback=["secondary"], voice="ta-IN-PallaviNeural")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def router(self, *engines):
        return TTSRouter(list(engines), fallback_dir=self.tmp / "fb", extra_fallback=(), rng=random.Random(1))

    def test_each_run_is_spoken_with_its_own_preset_and_pause_joined(self):
        eng = FakeEngine("primary")
        r = self.router(eng)
        wav, used = r.synthesize("[excited] வணக்கம் சென்னை! [pause 600ms] [sad] மழை வருது…", self.prof, self.tmp)
        self.assertEqual(used, "primary")
        by_text = {c["text"]: c["profile"] for c in eng.calls}
        self.assertEqual(set(by_text), {"வணக்கம் சென்னை!", "மழை வருது…"})   # tags never reach the engine
        self.assertGreater(by_text["வணக்கம் சென்னை!"].rate, 1.0)
        self.assertLess(by_text["மழை வருது…"].rate, 1.0)
        self.assertGreater(by_text["வணக்கம் சென்னை!"].pitch_st, by_text["மழை வருது…"].pitch_st)
        self.assertAlmostEqual(rj.duration_s(wav), 0.5 + 0.6 + 0.5, delta=0.02)
        self.assertEqual(r.last["emotions"], ["excited", "sad"])

    def test_untagged_text_before_a_tag_uses_the_script_emotion(self):
        eng = FakeEngine("primary")
        self.router(eng).synthesize("Hello. [happy] Party time!", self.prof, self.tmp, emotion="calm")
        rates = {c["text"]: c["profile"].rate for c in eng.calls}
        self.assertLess(rates["Hello."], 1.0)
        self.assertGreater(rates["Party time!"], 1.0)

    def test_tagged_script_fails_over_to_the_next_engine(self):
        bad, good = FakeEngine("primary", ok=False), FakeEngine("secondary")
        _, used = self.router(bad, good).synthesize(TA, self.prof, self.tmp)
        self.assertEqual(used, "secondary")
        self.assertEqual(len(good.calls), 2)


class ProgramEmotionTests(unittest.TestCase):
    def test_template_writer_uses_the_program_emotion(self):
        from llm.template import StationTemplateLLM
        ctx = {"kind": "weather_time", "daypart": "morning", "local_time": "07:00", "emotion": "energetic"}
        self.assertEqual(StationTemplateLLM().generate(ctx, 40)["emotion"], "energetic")
        self.assertEqual(StationTemplateLLM().generate({**ctx, "emotion": None}, 40)["emotion"], "warm")


if __name__ == "__main__":
    unittest.main()
