"""Sarvam (Bulbul) TTS engine tests. urllib is mocked: no network, no API key.
Run from the project root:  python -m pytest -q tests/test_sarvam.py"""
from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
from tts.base import TTSEngine, TTSUnavailable, VoiceProfile  # noqa: E402
from tts.router import MODES, TTSRouter, make_router  # noqa: E402
from tts.sarvam import MAX_CHARS, SarvamEngine, split_text  # noqa: E402

FAKE_KEY = "test-key-not-real"
ENV_KEYS = ("SARVAM_API_KEY", "SARVAM_API_KEY_FILE", "SARVAM_VOICE", "SARVAM_MODEL", "SARVAM_API_URL",
            "SARVAM_LANGUAGE_FIELD", "SARVAM_MAX_CHARS", "SARVAM_SAMPLE_RATE", "SARVAM_TIMEOUT", "VAULT_ADDR")


def wav_b64(seconds: float = 0.3, sr: int = 22050, channels: int = 1) -> str:
    t = np.arange(int(sr * seconds)) / sr
    x = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    if channels > 1:
        x = np.repeat(x, channels)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(x.tobytes())
    return base64.b64encode(buf.getvalue()).decode()


class FakeResponse:
    def __init__(self, payload: bytes, status: int = 200):
        self.payload, self.status = payload, status

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok_urlopen(calls: list, **wav_kw):
    def fake(req, timeout=None):
        calls.append((req, timeout))
        return FakeResponse(json.dumps({"request_id": "r1", "audios": [wav_b64(**wav_kw)]}).encode())
    return fake


def ta_profile(**kw) -> VoiceProfile:
    base = dict(id="nila_sarvam", provider="sarvam", voice="ishita", language="ta-IN", fallback=["edge", "espeak"])
    base.update(kw)
    return VoiceProfile(**base)


def read_wav(path: Path):
    with wave.open(str(path)) as w:
        return w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()


class Base(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict("os.environ", {}, clear=False)
        self.env.start()
        import os
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class SarvamEngineTests(Base):
    def test_unavailable_without_key(self):
        eng = SarvamEngine()
        self.assertFalse(eng.available())
        with mock.patch("urllib.request.urlopen") as uo:
            with self.assertRaises(TTSUnavailable):
                eng.synth("வணக்கம்", ta_profile(), self.dir / "o.wav")
            uo.assert_not_called()

    def test_key_from_file(self):
        f = self.dir / "key"
        f.write_text(FAKE_KEY + "\n", encoding="utf-8")
        with mock.patch.dict("os.environ", {"SARVAM_API_KEY_FILE": str(f)}):
            self.assertTrue(SarvamEngine().available())
        self.assertFalse(SarvamEngine().supports_ssml)

    def test_request_body_and_headers(self):
        calls = []
        eng = SarvamEngine(key=FAKE_KEY)
        with mock.patch("urllib.request.urlopen", ok_urlopen(calls)):
            eng.synth("வணக்கம் நண்பர்களே!", ta_profile(voice="Ishita", rate=3.0, pitch_st=-24, volume_db=40),
                      self.dir / "o.wav")
        self.assertEqual(len(calls), 1)
        req, timeout = calls[0]
        self.assertEqual(req.full_url, "https://api.sarvam.ai/text-to-speech")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Api-subscription-key"), FAKE_KEY)
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(timeout, 30.0)
        body = json.loads(req.data)
        self.assertEqual(body["text"], "வணக்கம் நண்பர்களே!")
        self.assertEqual(body["language_code"], "ta-IN")
        self.assertEqual(body["speaker"], "ishita")
        self.assertEqual(body["model"], "bulbul:v3")
        self.assertEqual(body["pace"], 2.0)            # clamped from 3.0
        self.assertEqual(body["pitch"], -0.5)          # clamped
        self.assertEqual(body["loudness"], 2.5)        # clamped
        self.assertEqual(body["speech_sample_rate"], 44100)
        self.assertEqual(body["output_audio_codec"], "wav")

    def test_pace_clamped_low_and_env_defaults(self):
        calls = []
        with mock.patch.dict("os.environ", {"SARVAM_VOICE": "shubh", "SARVAM_MODEL": "bulbul:v4-flash"}):
            eng = SarvamEngine(key=FAKE_KEY)
            prof = VoiceProfile(id="nila_ta", provider="edge", voice="ta-IN-PallaviNeural", language="ta-IN", rate=0.2)
            with mock.patch("urllib.request.urlopen", ok_urlopen(calls)):
                eng.synth("Hello.", prof, self.dir / "o.wav")
        body = json.loads(calls[0][0].data)
        self.assertEqual(body["pace"], 0.5)
        self.assertEqual(body["speaker"], "shubh")      # non-sarvam profile -> SARVAM_VOICE
        self.assertEqual(body["model"], "bulbul:v4-flash")

    def test_default_voice_per_model(self):
        self.assertEqual(SarvamEngine(key=FAKE_KEY).default_voice("ta-IN"), "ishita")
        self.assertEqual(SarvamEngine(key=FAKE_KEY, model="bulbul:v4-flash").default_voice("ta-IN"),
                         "gokul_ta_narration")

    def test_base64_audio_decoded_to_44k_wav(self):
        calls = []
        out = self.dir / "o.wav"
        with mock.patch("urllib.request.urlopen", ok_urlopen(calls, seconds=0.5, sr=22050, channels=2)):
            SarvamEngine(key=FAKE_KEY).synth("வணக்கம்.", ta_profile(), out)
        sr, ch, width, frames = read_wav(out)
        self.assertEqual((sr, ch, width), (44100, 1, 2))
        self.assertAlmostEqual(frames / sr, 0.5, delta=0.02)

    def test_pauses_inserted(self):
        calls = []
        out = self.dir / "o.wav"
        with mock.patch("urllib.request.urlopen", ok_urlopen(calls, seconds=0.2, sr=44100)):
            SarvamEngine(key=FAKE_KEY).synth("ஒன்று. இரண்டு.", ta_profile(), out, pauses_after_ms=[500, 0])
        self.assertEqual(len(calls), 2)
        sr, _, _, frames = read_wav(out)
        self.assertAlmostEqual(frames / sr, 0.9, delta=0.02)

    def test_long_text_split(self):
        sent = "இது ஒரு நீண்ட வாக்கியம் " * 10 + "."
        text = " ".join([sent] * 30)                   # ~7500 chars, no pauses
        chunks = split_text(text, MAX_CHARS)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(len(c) <= MAX_CHARS for c in chunks))
        calls = []
        with mock.patch("urllib.request.urlopen", ok_urlopen(calls, seconds=0.1)):
            SarvamEngine(key=FAKE_KEY).synth(text, ta_profile(), self.dir / "o.wav")
        self.assertGreater(len(calls), 2)
        self.assertTrue(all(len(json.loads(r.data)["text"]) <= MAX_CHARS for r, _ in calls))

    def test_unbroken_text_hard_split(self):
        chunks = split_text("a" * 6000, 2500)
        self.assertEqual([len(c) for c in chunks], [2500, 2500, 1000])

    def test_http_error_raises_unavailable(self):
        err = urllib.error.HTTPError("https://api.sarvam.ai/text-to-speech", 429, "quota", {}, io.BytesIO(b"{}"))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(TTSUnavailable):
                SarvamEngine(key=FAKE_KEY).synth("வணக்கம்.", ta_profile(), self.dir / "o.wav")

    def test_url_error_and_timeout_raise_unavailable(self):
        for exc in (urllib.error.URLError("dns"), TimeoutError("slow")):
            with mock.patch("urllib.request.urlopen", side_effect=exc):
                with self.assertRaises(TTSUnavailable):
                    SarvamEngine(key=FAKE_KEY).synth("வணக்கம்.", ta_profile(), self.dir / "o.wav")

    def test_non_2xx_and_bad_payload_raise_unavailable(self):
        for resp in (FakeResponse(b"{}", status=500), FakeResponse(b"not json"), FakeResponse(b'{"audios": []}'),
                     FakeResponse(json.dumps({"audios": [base64.b64encode(b"junk").decode()]}).encode())):
            with mock.patch("urllib.request.urlopen", return_value=resp):
                with self.assertRaises(TTSUnavailable):
                    SarvamEngine(key=FAKE_KEY).synth("வணக்கம்.", ta_profile(), self.dir / "o.wav")

    def test_unsupported_language(self):
        with mock.patch("urllib.request.urlopen") as uo:
            with self.assertRaises(TTSUnavailable):
                SarvamEngine(key=FAKE_KEY).synth("Hi.", ta_profile(language="en-US"), self.dir / "o.wav")
            uo.assert_not_called()


class StubEngine(TTSEngine):
    def __init__(self, name):
        self.name, self.calls = name, 0

    def available(self):
        return True

    def synth(self, text, profile, out_wav, **kw):
        from tts.base import write_wav
        self.calls += 1
        return write_wav(out_wav, 0.1 * np.ones(4410, dtype=np.float32))


class RouterTests(Base):
    def test_mode_registered(self):
        self.assertIn("sarvam", MODES)
        router = make_router("sarvam", fallback_dir=self.dir)
        self.assertIn("sarvam", router.engines)
        prof = VoiceProfile(id="nila_ta", provider="edge", voice="ta-IN-PallaviNeural", language="ta-IN")
        self.assertEqual(router.chain(prof)[0], "sarvam")

    def test_falls_back_when_sarvam_fails(self):
        edge = StubEngine("edge")
        router = TTSRouter([SarvamEngine(key=FAKE_KEY), edge, StubEngine("espeak")], force="sarvam",
                           fallback_dir=self.dir)
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            wav, name = router.synthesize("வணக்கம்.", ta_profile(fallback=[]), self.dir / "w")
        self.assertEqual(name, "edge")
        self.assertEqual(edge.calls, 1)
        self.assertTrue(any(e.startswith("sarvam:") for e in router.last["errors"]))

    def test_skipped_without_key(self):
        router = TTSRouter([SarvamEngine(key=""), StubEngine("edge")], force="sarvam", fallback_dir=self.dir)
        _, name = router.synthesize("வணக்கம்.", ta_profile(fallback=[]), self.dir / "w")
        self.assertEqual(name, "edge")
        self.assertIn("sarvam: unavailable", router.last["errors"])

    def test_router_uses_sarvam(self):
        calls = []
        router = TTSRouter([SarvamEngine(key=FAKE_KEY), StubEngine("edge")], fallback_dir=self.dir)
        with mock.patch("urllib.request.urlopen", ok_urlopen(calls, seconds=0.3)):
            wav, name = router.synthesize("வணக்கம்.", ta_profile(), self.dir / "w")
        self.assertEqual(name, "sarvam")
        self.assertEqual(router.last["voice"], "ishita")
        self.assertEqual(read_wav(wav)[0], 44100)


if __name__ == "__main__":
    unittest.main()
