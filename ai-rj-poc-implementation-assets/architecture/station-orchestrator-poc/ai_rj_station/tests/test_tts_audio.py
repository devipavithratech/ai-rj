"""TTS router / SSML / prosody / audio chain / QA tests. No network, no API keys, no espeak-ng.
Run from <POC>/tests:  python -m unittest test_tts_audio -v"""
from __future__ import annotations

import random
import shutil
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
import rj_poc as rj  # noqa: E402
from tts import prosody  # noqa: E402
from tts.base import ConsentRequired, TTSEngine, TTSUnavailable, VoiceProfile, load_profiles, write_wav  # noqa: E402
from tts.elevenlabs import ElevenLabsEngine  # noqa: E402
from tts.piper import PiperEngine  # noqa: E402
from tts.router import TTSRouter, make_router  # noqa: E402
from tts.ssml import apply_lexicon, build_ssml, load_lexicon  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
NS = "{http://www.w3.org/2001/10/synthesis}"


def tone(path: Path, seconds: float = 1.0, freq: float = 220.0, amp: float = 0.3) -> Path:
    t = np.arange(int(rj.SR * seconds)) / rj.SR
    return write_wav(path, amp * np.sin(2 * np.pi * freq * t))


class FakeEngine(TTSEngine):
    def __init__(self, name, *, ok=True, avail=True, ssml=False):
        self.name, self.ok, self.avail, self.supports_ssml = name, ok, avail, ssml
        self.calls = []

    def available(self):
        return self.avail

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None):
        self.calls.append({"text": text, "profile": profile, "pauses": pauses_after_ms})
        if not self.ok:
            raise TimeoutError(f"{self.name} timed out")
        return tone(Path(out_wav), 0.5)


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.prof = VoiceProfile("nila", provider="primary", fallback=["secondary", "tertiary"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def router(self, *engines, **kw):
        return TTSRouter(list(engines), fallback_dir=self.tmp / "fb", extra_fallback=(), rng=random.Random(1), **kw)

    def test_primary_used_when_healthy(self):
        p, s = FakeEngine("primary"), FakeEngine("secondary")
        wav, used = self.router(p, s).synthesize("Hello.", self.prof, self.tmp)
        self.assertEqual(used, "primary")
        self.assertTrue(wav.exists())
        self.assertEqual(len(s.calls), 0)

    def test_primary_timeout_fails_over_in_order(self):
        p, s, t = FakeEngine("primary", ok=False), FakeEngine("secondary", ok=False), FakeEngine("tertiary")
        r = self.router(p, s, t)
        _, used = r.synthesize("Hello.", self.prof, self.tmp)
        self.assertEqual(used, "tertiary")
        self.assertEqual((len(p.calls), len(s.calls), len(t.calls)), (1, 1, 1))
        self.assertEqual(len(r.last["errors"]), 2)
        self.assertEqual(r.last["engine"], "tertiary")

    def test_unavailable_engine_is_skipped_without_calling(self):
        p, s = FakeEngine("primary", avail=False), FakeEngine("secondary")
        _, used = self.router(p, s).synthesize("Hi.", self.prof, self.tmp)
        self.assertEqual(used, "secondary")
        self.assertEqual(p.calls, [])

    def test_force_and_mode_go_first(self):
        p, s, t = FakeEngine("primary"), FakeEngine("secondary"), FakeEngine("tertiary")
        self.assertEqual(self.router(p, s, t).synthesize("Hi.", self.prof, self.tmp, force="tertiary")[1], "tertiary")
        r = TTSRouter([p, s, t], force="secondary", extra_fallback=())
        self.assertEqual(r.chain(self.prof), ["secondary", "primary", "tertiary"])

    def test_all_fail_raises_and_generic_fallback_is_used(self):
        r = self.router(FakeEngine("primary", ok=False), FakeEngine("secondary", avail=False))
        with self.assertRaises(TTSUnavailable):
            r.synthesize("Hi.", self.prof, self.tmp)
        self.assertIsNone(r.generic_fallback("link"))
        (self.tmp / "fb" / "generic").mkdir(parents=True)
        g = tone(self.tmp / "fb" / "generic" / "g1.wav")
        self.assertEqual(r.generic_fallback("link"), g)          # falls back to generic/
        (self.tmp / "fb" / "link").mkdir()
        l1 = tone(self.tmp / "fb" / "link" / "l1.wav")
        self.assertEqual(r.generic_fallback("link"), l1)          # kind-specific preferred

    def test_plain_engine_gets_lexicon_text_and_only_explicit_pauses(self):
        plain = FakeEngine("primary")
        prof = VoiceProfile("p", provider="primary", fallback=[], lexicon={"Ilaiyaraaja": "Ilaiya raaja"})
        r = self.router(plain)
        r.synthesize("Music by Ilaiyaraaja. Enjoy.", prof, self.tmp)
        self.assertEqual(plain.calls[-1]["text"], "Music by Ilaiya raaja. Enjoy.")
        self.assertEqual(plain.calls[-1]["pauses"], [])               # no extra renders unless asked
        self.assertIn("<sub", r.last["ssml"])                         # SSML still recorded for the segment
        r.synthesize("One. Two.", prof, self.tmp, pauses_after_ms=[500])
        self.assertTrue(425 <= plain.calls[-1]["pauses"][0] <= 575)   # +/-15 %

    def test_ssml_engine_gets_raw_text_and_default_pauses(self):
        eng = FakeEngine("primary", ssml=True)
        prof = VoiceProfile("p", provider="primary", fallback=[])
        self.router(eng).synthesize("One. Two. Three.", prof, self.tmp, emotion="calm")
        self.assertEqual(eng.calls[0]["text"], "One. Two. Three.")
        self.assertEqual(len(eng.calls[0]["pauses"]), 2)
        self.assertLess(eng.calls[0]["profile"].rate, 1.0)            # calm preset is slower

    def test_effective_profile_carries_emotion_preset(self):
        eng = FakeEngine("primary")
        self.router(eng).synthesize("Hi.", VoiceProfile("p", provider="primary", fallback=[]), self.tmp,
                                    emotion="excited", pace="fast")
        eff = eng.calls[0]["profile"]
        self.assertTrue(1.08 * 1.08 * 0.97 <= eff.rate <= 1.08 * 1.08 * 1.03)
        self.assertAlmostEqual(eff.pitch_st, 1.5)
        self.assertEqual(eff.style, "excited")

    def test_custom_voice_without_consent_is_refused_and_fails_over(self):
        clone, stock = FakeEngine("clone"), FakeEngine("stock")
        prof = VoiceProfile("guest", provider="clone", voice="v123", custom=True, fallback=["stock"])
        r = self.router(clone, stock)
        _, used = r.synthesize("Hi.", prof, self.tmp)
        self.assertEqual(used, "stock")
        self.assertEqual(clone.calls, [])
        self.assertTrue(any("consent" in e for e in r.last["errors"]))
        prof.consent_id = "consent-7"
        self.assertEqual(r.synthesize("Hi.", prof, self.tmp)[1], "clone")
        r2 = self.router(clone, stock, consent_validator=lambda cid: False)   # revoked / unknown record
        self.assertEqual(r2.synthesize("Hi.", prof, self.tmp)[1], "stock")

    def test_elevenlabs_refuses_custom_without_consent_before_network(self):
        eng = ElevenLabsEngine(key="dummy")
        eng.request = lambda *a, **k: self.fail("must not call the API")
        with self.assertRaises(ConsentRequired):
            eng.synth("Hi.", VoiceProfile("x", provider="elevenlabs", voice="v1", custom=True), self.tmp / "o.wav")

    def test_piper_requires_commercial_licence(self):
        self.assertFalse(PiperEngine(binary="piper", model="", licence="").available())
        nc = PiperEngine(model=str(tone(self.tmp / "m.onnx")), licence="CC-BY-NC-4.0")
        self.assertFalse(nc.licence_ok())
        self.assertTrue(PiperEngine(licence="MIT").licence_ok())
        with self.assertRaises(TTSUnavailable):
            nc.synth("Hi.", VoiceProfile("p", provider="piper"), self.tmp / "o.wav")

    def test_stream_default_yields_wav_bytes_and_router_streams(self):
        data = b"".join(FakeEngine("primary").stream("Hi.", self.prof))
        self.assertTrue(data.startswith(b"RIFF"))
        r = self.router(FakeEngine("primary", avail=False), FakeEngine("secondary"))
        self.assertTrue(b"".join(r.stream("Hi.", self.prof)).startswith(b"RIFF"))

    def test_make_router_modes(self):
        self.assertIsNone(make_router("auto", fallback_dir=self.tmp).force)
        self.assertEqual(make_router("piper", fallback_dir=self.tmp).force, "piper")
        with self.assertRaises(ValueError):
            make_router("nope", fallback_dir=self.tmp)


class CostLeverTests(unittest.TestCase):
    """ENG-105: rendered-voice cache and voice tiers."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @unittest.skipUnless(HAS_FFMPEG, "needs ffmpeg")
    def test_identical_line_is_synthesized_once_and_cache_prunes(self):
        from tts.cache import TTSCache
        eng = FakeEngine("primary")
        r = TTSRouter([eng], extra_fallback=(), rng=random.Random(1))
        prof = VoiceProfile("nila", provider="primary", fallback=[])
        cache = TTSCache(self.tmp / "cache")
        for i in range(2):
            w = self.tmp / f"w{i}"
            w.mkdir()
            wav, used = rj.synthesize("You're listening to AI-RJ Radio.", r, prof, w, cache=cache, emotion="warm")
            self.assertTrue(wav.exists())
            self.assertEqual(used, "primary")
        self.assertEqual(len(eng.calls), 1)                                   # second time from the cache
        self.assertEqual((cache.hits, cache.hit_chars), (1, len("You're listening to AI-RJ Radio.")))
        self.assertTrue(r.last.get("cached") and r.last.get("ssml"))            # details survive a hit (ENG-045)
        rj.synthesize("You're listening to AI-RJ Radio.", r, prof, self.tmp, cache=cache, emotion="excited")
        self.assertEqual(len(eng.calls), 2)                                   # other prosody -> new render
        other = VoiceProfile("arjun", provider="primary", fallback=[])
        self.assertNotEqual(cache.key("x", r, prof, {}), cache.key("x", r, other, {}))
        self.assertIsNone(cache.key("  ", r, prof, {}))
        # a failover voice is never cached (the primary would be stuck on the backup's audio)
        down = TTSRouter([FakeEngine("primary", ok=False), FakeEngine("secondary")], extra_fallback=())
        prof2 = VoiceProfile("n2", provider="primary", fallback=["secondary"])
        rj.synthesize("Backup line.", down, prof2, self.tmp, cache=cache)
        self.assertIsNone(cache.get(cache.key("Backup line.", down, prof2, {}), self.tmp / "x.wav"))
        self.assertEqual(len(list((self.tmp / "cache").glob("*.wav"))), 2)
        import time as _t
        self.assertEqual(cache.prune(now=_t.time() + 15 * 86400), 2)          # unused for > keep_days
        self.assertEqual(list((self.tmp / "cache").glob("*")), [])

    def test_voice_tier_overrides_provider_with_stock_voice(self):
        from tts.edge import EdgeEngine
        from tts.tiers import VoiceTiers
        r = TTSRouter([EdgeEngine(), FakeEngine("elevenlabs")], extra_fallback=())
        prem = VoiceProfile("sig", provider="elevenlabs", voice="XYZ", language="ta-IN", custom=True, consent_id="c1")
        eco = r.with_tier(prem, {"provider": "edge", "fallback": "piper, espeak"}, "economy")
        self.assertEqual((eco.id, eco.provider, eco.voice, eco.fallback), ("sig@economy", "edge", "ta-IN-PallaviNeural",
                                                                             ["piper", "espeak"]))
        self.assertFalse(eco.custom)                                          # stock voice: no consent needed
        self.assertIs(r.with_tier(prem, {}, "premium"), prem)
        tiers = VoiceTiers.from_dict({"tiers": {"premium": {}, "economy": {"provider": "edge"}},
                                      "tier_by_kind": {"default": "premium", "news": "economy"},
                                      "tier_by_program": {"talk_hour": "premium", "night": {"link": "economy"}}})
        self.assertEqual([tiers.tier_for("news"), tiers.tier_for("link"), tiers.tier_for("news", "talk_hour"),
                          tiers.tier_for("link", "night"), tiers.tier_for("news", "night")],
                         ["economy", "premium", "premium", "economy", "economy"])
        shipped = VoiceTiers.from_dict(__import__("yaml").safe_load(
            (Path(__file__).resolve().parent.parent / "content" / "voices.yaml").read_text(encoding="utf-8")))
        self.assertEqual((shipped.tier_for("link"), shipped.tier_for("station_id")), ("premium", "economy"))


class ProfileTests(unittest.TestCase):
    def test_from_dict_and_load_profiles_with_lexicon_file(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "lex.yaml").write_text('Chennai: {phoneme: "tʃɛnnaɪ", alphabet: ipa}\nAR Rahman: "A. R. Rahman"\n',
                                      encoding="utf-8")
        (tmp / "voices.yaml").write_text(
            "voices:\n  - {id: morning, provider: edge, voice: en-IN-PrabhatNeural, rate: 1.05, lexicon_file: lex.yaml}\n"
            "  - {id: night, provider: azure, fallback: 'edge, espeak', pitch_st: -1}\n", encoding="utf-8")
        profs = load_profiles(tmp)
        self.assertEqual(set(profs), {"morning", "night"})
        self.assertIn("Chennai", profs["morning"].lexicon)
        self.assertEqual(profs["night"].fallback, ["edge", "espeak"])
        self.assertEqual(load_lexicon(tmp / "missing.yaml"), {})
        shutil.rmtree(tmp, ignore_errors=True)


class SSMLTests(unittest.TestCase):
    LEX = {"Chennai": {"phoneme": "ˈtʃɛnnaɪ", "alphabet": "ipa"}, "AR Rahman": "A. R. Rahman",
           "AR": {"sub": "A R"}}

    def test_apply_lexicon_whole_words_longest_first(self):
        self.assertEqual(apply_lexicon("AR Rahman in Chennai, ARt.", self.LEX), "A. R. Rahman in Chennai, ARt.")
        self.assertEqual(apply_lexicon("AR plays", self.LEX), "A R plays")

    def test_ssml_is_valid_xml_with_phoneme_sub_break_and_escaping(self):
        prof = VoiceProfile("p", lexicon=self.LEX)
        ssml = build_ssml("Rock & roll <live> from Chennai! Next, AR Rahman.", prof, emotion="excited",
                          pauses_after_ms=[300], rng=random.Random(3), emphasis=("Next",))
        root = ET.fromstring(ssml)
        self.assertEqual(root.tag, NS + "speak")
        self.assertEqual(root.find(f"{NS}voice").get("name"), "en-IN-NeerjaNeural")
        ph = root.find(f".//{NS}phoneme")
        self.assertEqual((ph.text, ph.get("alphabet")), ("Chennai", "ipa"))
        self.assertEqual(root.find(f".//{NS}sub").get("alias"), "A. R. Rahman")
        brk = root.find(f".//{NS}break").get("time")
        self.assertTrue(255 <= int(brk[:-2]) <= 345)
        self.assertIsNotNone(root.find(f".//{NS}emphasis"))
        self.assertIn("&amp;", ssml)
        self.assertIn("&lt;live&gt;", ssml)
        self.assertIsNotNone(root.find(".//{https://www.w3.org/2001/mstts}express-as"))

    def test_literal_render_without_emotion_or_jitter(self):
        prof = VoiceProfile("p", rate=1.1, pitch_st=2.0, style=None)
        ssml = build_ssml("Hello.", prof, jitter=False)
        pr = ET.fromstring(ssml).find(f".//{NS}prosody")
        self.assertEqual((pr.get("rate"), pr.get("pitch")), ("110%", "+2.0st"))
        self.assertNotIn("express-as", ssml)


class ProsodyTests(unittest.TestCase):
    def test_each_emotion_and_pace_is_distinct(self):
        presets = {(p["rate"], p["pitch_st"], p["style"]) for p in prosody.EMOTION_PRESETS.values()}
        self.assertEqual(len(presets), len(prosody.EMOTION_PRESETS))
        self.assertEqual(len(set(prosody.PACE_RATES.values())), 3)

    def test_micro_variation_within_ranges_and_actually_varies(self):
        rng, prof = random.Random(42), VoiceProfile("p")
        for emo, pre in prosody.EMOTION_PRESETS.items():
            rates = [prosody.prosody_for(prof, emo, "normal", rng)[0] for _ in range(200)]
            self.assertTrue(all(pre["rate"] * 0.97 - 1e-4 <= r <= pre["rate"] * 1.03 + 1e-4 for r in rates), emo)
            self.assertGreater(len(set(rates)), 50)
        pauses = [prosody.vary_pauses([400], rng)[0] for _ in range(200)]
        self.assertTrue(all(340 <= p <= 460 for p in pauses))
        self.assertGreater(len(set(pauses)), 20)
        self.assertEqual(prosody.prosody_for(prof, "warm", None, jitter=0), (1.0, 0.5))

    def test_edge_strings(self):
        self.assertEqual(prosody.edge_rate(1.08), "+8%")
        self.assertEqual(prosody.edge_rate(0.93), "-7%")
        self.assertEqual(prosody.edge_pitch(1.5), "+18Hz")
        self.assertEqual(prosody.edge_volume(0.0), "+0%")


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
class AudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        t = np.arange(int(rj.SR * 3)) / rj.SR
        rng = np.random.default_rng(0)
        # "speech-like": 180 Hz buzz with syllable envelope plus bursts of 6-8 kHz hiss (sibilants)
        env = 0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)
        sib = np.convolve(rng.standard_normal(len(t)), [1, -1], "same") * (np.sin(2 * np.pi * 1.5 * t) > 0.8)
        cls.voice_raw = write_wav(cls.tmp / "raw.wav", 0.3 * env * np.sin(2 * np.pi * 180 * t) + 0.08 * sib)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_voice_chain_with_deesser_hits_target_loudness(self):
        from audio.fx import voice_chain
        from audio.qa import analyze
        out = self.tmp / "voice.wav"
        rep = voice_chain(self.voice_raw, out, target_lufs=-16.0)
        self.assertTrue(any(c.startswith("deesser") for c in rep["chain"]))
        a = analyze(out)
        self.assertLessEqual(abs(a["lufs"] + 16.0), 0.5)
        self.assertEqual(a["clipped_samples"], 0)
        self.assertFalse(any(c.startswith("deesser") for c in voice_chain(self.voice_raw, self.tmp / "v2.wav",
                                                                          deess=False)["chain"]))

    def test_voice_chain_strips_edge_silence_only(self):
        from audio.fx import voice_chain
        x, _ = rj.read_wav_mono(self.voice_raw)
        z = np.zeros(int(0.8 * rj.SR), dtype=np.float32)
        padded = write_wav(self.tmp / "padded.wav", np.concatenate([z, x, z]))
        voice_chain(padded, self.tmp / "trimmed.wav", target_lufs=-16.0)
        self.assertLess(rj.duration_s(self.tmp / "trimmed.wav"), rj.duration_s(padded) - 1.3)

    def test_bed_mix_durations_and_level(self):
        from audio.jingles import make_bed
        from audio.loudness import measure_lufs
        from audio.mix import bed_mix
        bed = make_bed(self.tmp / "bed.flac", seconds=4, seed=2, mood="warm")
        vd = rj.duration_s(self.voice_raw)
        d = bed_mix(self.voice_raw, bed, self.tmp / "mix.wav", pre_roll_s=0.8, tail_s=1.5)
        self.assertAlmostEqual(d, 0.8 + vd + 1.5, delta=0.05)
        self.assertLessEqual(abs(measure_lufs(self.tmp / "mix.wav") + 16.0), 0.6)
        d2 = bed_mix(self.voice_raw, None, self.tmp / "plain.flac", pre_roll_s=0.3, tail_s=0.5)
        self.assertAlmostEqual(d2, 0.3 + vd + 0.5, delta=0.05)

    def test_bed_ducking_is_measured_on_the_output(self):
        from audio.jingles import make_bed
        from audio.mix import bed_mix
        from audio.qa import bed_ducking, report_problems
        bed = make_bed(self.tmp / "bed2.flac", seconds=4, seed=3, mood="warm")
        bed_mix(self.voice_raw, bed, self.tmp / "ok.wav", pre_roll_s=0.8, tail_s=1.5)
        good = bed_ducking(self.tmp / "ok.wav", self.voice_raw, pre_roll_s=0.8)
        self.assertGreater(good["voice_over_bed_db"], 14)                     # bed sits ~18 dB under the voice
        self.assertGreater(good["bed_duck_db"], 9)                            # and drops ~12 dB when it starts
        self.assertEqual(report_problems({"ducking": good}), [])
        bed_mix(self.voice_raw, bed, self.tmp / "loud.wav", pre_roll_s=0.8, tail_s=1.5, bed_db=-3.0)
        bad = bed_ducking(self.tmp / "loud.wav", self.voice_raw, pre_roll_s=0.8)
        probs = report_problems({"ducking": bad})
        self.assertTrue(any("above the bed" in p for p in probs), (bad, probs))
        self.assertEqual(len(report_problems({"duck_depth_db": 0.5, "voice_ends_before_vocals": False})), 2)
        self.assertTrue(report_problems({"length": {"ok": False, "min_s": 20, "max_s": 40}}))

    def test_concat_and_pad(self):
        from audio.mix import concat, pad_to
        a, b = tone(self.tmp / "a.wav", 1.0), tone(self.tmp / "b.wav", 2.0, 330)
        self.assertAlmostEqual(concat([a, b], self.tmp / "c1.wav"), 3.0, delta=0.05)
        self.assertAlmostEqual(concat([a, b], self.tmp / "c2.wav", gap_s=0.5), 3.5, delta=0.05)
        self.assertAlmostEqual(concat([a, b], self.tmp / "c3.flac", crossfade_s=0.4), 2.6, delta=0.05)
        self.assertAlmostEqual(pad_to(a, self.tmp / "p.wav", 2.5), 2.5, delta=0.02)
        self.assertAlmostEqual(pad_to(b, self.tmp / "t.wav", 1.2), 1.2, delta=0.02)

    def test_qa_flags_clipping_dead_air_and_passes_good_file(self):
        from audio.jingles import make_stinger
        from audio.qa import qa_problems, spectral_distance, spectrogram_png
        t = np.arange(rj.SR * 4) / rj.SR
        clipped = self.tmp / "clipped.wav"
        with wave.open(str(clipped), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rj.SR)
            w.writeframes((np.clip(3 * np.sin(2 * np.pi * 200 * t), -1, 1) * 32767).astype(np.int16).tobytes())
        probs = qa_problems(clipped, kind="promo")
        self.assertTrue(any("clipped" in p for p in probs), probs)
        self.assertTrue(any("true peak" in p for p in probs), probs)

        gap = np.concatenate([0.2 * np.sin(2 * np.pi * 200 * t[: rj.SR * 2]), np.zeros(rj.SR * 4),
                              0.2 * np.sin(2 * np.pi * 200 * t[: rj.SR * 2])])
        silent = write_wav(self.tmp / "gap.wav", gap)
        probs = qa_problems(silent, kind="break")
        self.assertTrue(any("dead air 4.0s at 2.0s" in p for p in probs), probs)

        good = make_stinger(self.tmp / "sting.flac", seed=1)
        self.assertEqual(qa_problems(good, kind="station_id"), [])
        self.assertTrue(any("duration" in p for p in qa_problems(good, kind="promo")))
        self.assertTrue(spectrogram_png(good, self.tmp / "s.png"))
        self.assertLess(spectral_distance(good, good), 1e-6)
        self.assertGreater(spectral_distance(good, clipped), 1.0)

    def test_filler_song_length_and_metadata(self):
        from audio.jingles import make_filler_song
        meta = make_filler_song(self.tmp / "f.flac", seed=5, target_s=40)
        self.assertTrue(25 <= meta["duration_s"] <= 60)
        self.assertEqual(meta["licence"], "synthetic-original")


if __name__ == "__main__":
    unittest.main()
