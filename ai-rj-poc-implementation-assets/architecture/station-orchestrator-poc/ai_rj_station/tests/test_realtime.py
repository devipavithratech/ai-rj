"""Real-time pipeline tests (ENG-080 - ENG-089): python -m unittest test_realtime -v   (from tests/)."""
import asyncio
import sys
import tempfile
import unittest
import wave
from pathlib import Path

POC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC / "orchestrator"))
sys.path.insert(0, str(POC))

from realtime.asr import EnergyVAD, Transcript  # noqa: E402
from realtime.audio import (CALLER_FORMAT, TTS_FORMAT, AudioFormat, Reframer, resample_mono,  # noqa: E402
                            silence, strip_wav_header, tone, wav_bytes)
from realtime.chunker import SentenceChunker, chunk_text, sentence_ends  # noqa: E402
from realtime.consent import ConsentFlow, parse_yes_no  # noqa: E402
from realtime.delay import DelayControl, DelayLine  # noqa: E402
from realtime.fakes import (FakeASR, FakeStreamingLLM, FakeStreamingTTS, ListSink, MemoryStore,  # noqa: E402
                            caller_frames)
from realtime.latency import LatencyTracker, percentile, simulate  # noqa: E402
from realtime.llm_stream import AnthropicStreamingLLM, TemplateStreamingLLM  # noqa: E402
from realtime.moderation import LiveModerator  # noqa: E402
from realtime.session import CallSession, SessionConfig  # noqa: E402
from realtime.tts_stream import (EdgeStreamingTTS, EngineStreamAdapter, FallbackStreamingTTS,  # noqa: E402
                                 Mp3PipeDecoder)


def tokens(text, size=3):
    return [text[i:i + size] for i in range(0, len(text), size)]


class ChunkerTests(unittest.TestCase):
    def test_streamed_tokens_give_whole_sentences(self):
        text = "Good evening, Chennai! That was a lovely track. Up next is something special for you."
        self.assertEqual(chunk_text(tokens(text)), ["Good evening, Chennai!", "That was a lovely track.",
                                                    "Up next is something special for you."])

    def test_first_chunk_is_emitted_before_the_stream_ends(self):
        ch = SentenceChunker()
        out = []
        for t in tokens("Hi there! This sentence is still being written and"):
            out += ch.feed(t)
        self.assertEqual(out, ["Hi there!"])

    def test_abbreviations_initials_and_decimals_do_not_split(self):
        text = "Dr. Rao met A. R. Rahman at 7.30 p.m. near the beach. It was 3.5 degrees cooler, e.g. nice."
        chunks = chunk_text(tokens(text, 2))
        self.assertEqual(chunks, ["Dr. Rao met A. R. Rahman at 7.30 p.m. near the beach.",
                                  "It was 3.5 degrees cooler, e.g. nice."])

    def test_danda_and_tamil_text(self):
        text = "यह गाना बहुत सुंदर है। अगला गाना आ रहा है। வணக்கம் சென்னை! அடுத்த பாடல் வருகிறது."
        chunks = chunk_text(tokens(text), min_chars=5)
        self.assertEqual(chunks, ["यह गाना बहुत सुंदर है।", "अगला गाना आ रहा है।", "வணக்கம் சென்னை!",
                                  "அடுத்த பாடல் வருகிறது."])
        self.assertEqual(sentence_ends("एक।दो"), [3])            # danda needs no following space

    def test_short_sentences_are_merged_after_the_first(self):
        chunks = chunk_text(tokens("Hello! Yes. Ok. That is the plan for tonight, friends."), min_chars=20)
        self.assertEqual(chunks, ["Hello!", "Yes. Ok. That is the plan for tonight, friends."])

    def test_long_run_splits_at_clause_then_max(self):
        clause = "and the rain kept falling over the old harbour town, " * 3
        chunks = chunk_text(tokens(clause + "x " * 200), max_chars=120, clause_chars=60)
        self.assertTrue(all(len(c) <= 120 for c in chunks))
        self.assertTrue(chunks[0].endswith(","))
        self.assertEqual("".join(chunks).replace(" ", ""), (clause + "x " * 200).replace(" ", ""))

    def test_invalid_limits(self):
        with self.assertRaises(ValueError):
            SentenceChunker(min_chars=50, clause_chars=40)


class AudioTests(unittest.TestCase):
    def test_strip_wav_header_and_reframe(self):
        pcm = tone(440, 0.1, TTS_FORMAT)
        data, fmt = strip_wav_header(wav_bytes(pcm, TTS_FORMAT))
        self.assertEqual((data, fmt), (pcm, TTS_FORMAT))
        self.assertEqual(strip_wav_header(b"rawpcm"), (b"rawpcm", None))
        r = Reframer(100)
        frames = r.push(b"x" * 250) + r.flush()
        self.assertEqual([len(f) for f in frames], [100, 100, 100])

    def test_resample(self):
        pcm = tone(300, 0.5, CALLER_FORMAT)
        out = resample_mono(pcm, CALLER_FORMAT, TTS_FORMAT)
        self.assertAlmostEqual(len(out) / TTS_FORMAT.bytes_per_second, 0.5, places=2)

    def test_energy_vad_detects_end_of_speech_after_hangover(self):
        vad = EnergyVAD(hangover_ms=300)
        speech, quiet = tone(300, 0.02, CALLER_FORMAT, amp=0.3), silence(0.02, CALLER_FORMAT)
        events = [vad.push(speech, 20) for _ in range(20)] + [vad.push(quiet, 20) for _ in range(20)]
        self.assertEqual(events.index("start"), 5)                 # after min_speech 120 ms
        self.assertEqual(events.index("end"), 20 + 14)             # 300 ms of quiet = 15 frames


class ModerationTests(unittest.TestCase):
    def test_fallback_blocks_banned_words(self):
        m = LiveModerator(use_guardrails=False)
        self.assertTrue(m.check_rj("What a lovely evening in Madurai.").ok)
        self.assertFalse(m.check_rj("You should invest in this stock.").ok)
        self.assertFalse(m.check_rj("See https://x.example for more").ok)
        self.assertFalse(m.check_caller("damn this show").ok)

    def test_guardrails_mode_still_blocks(self):
        m = LiveModerator()                                         # guardrails if importable, else fallback
        self.assertFalse(m.check_rj("vote for my party").ok)

    def test_self_harm_escalates_when_guardrails_available(self):
        m = LiveModerator()
        if m._detect is None:
            self.skipTest("guardrails.escalation not importable")
        v = m.check_caller("I want to kill myself")
        self.assertEqual((v.ok, v.escalation), (False, "self_harm"))

    def test_flagged_events_are_logged_to_store(self):
        store = MemoryStore()
        LiveModerator(use_guardrails=False, store=store).check_rj("damn")
        self.assertEqual(store.moderation[0]["target_type"], "rj_chunk")


class ConsentTests(unittest.TestCase):
    def test_yes_no_parsing_multilingual(self):
        for t in ["Yes, sure", "okay", "ஆம்", "சரி", "हाँ जी", "haan bilkul", "seri seri"]:
            self.assertTrue(parse_yes_no(t), t)
        for t in ["No thanks", "இல்லை", "வேண்டாம்", "नहीं", "illa"]:
            self.assertFalse(parse_yes_no(t), t)
        for t in ["hmm", "what?", "no problem, go ahead", "करना है"]:
            self.assertIsNone(parse_yes_no(t), t)

    def test_grant_is_stored_with_audio_ref(self):
        store = MemoryStore()
        f = ConsentFlow("+91-caller-1", store=store)
        self.assertIn("aired", f.start())
        f.on_answer("yes go ahead", audio_ref="/consent/a.wav")
        self.assertTrue(f.granted)
        self.assertEqual(store.consents[0]["document_ref"], "/consent/a.wav")
        self.assertEqual(f.record.record_id, 1)

    def test_unclear_then_reprompt_then_fail_closed(self):
        f = ConsentFlow("c", max_attempts=2)
        f.start()
        self.assertIn("didn't catch", f.on_answer("hmm"))
        f.on_answer("errr")
        self.assertEqual(f.state, ConsentFlow.DENIED)

    def test_store_failure_or_missing_audio_means_no_consent(self):
        f = ConsentFlow("c", store=MemoryStore(fail_consent=True))
        f.start()
        f.on_answer("yes", audio_ref="/a.wav")
        self.assertFalse(f.granted)
        g = ConsentFlow("c", store=MemoryStore())
        g.start()
        g.on_answer("yes", audio_ref=None)
        self.assertFalse(g.granted)

    def test_tamil_prompt(self):
        f = ConsentFlow("c", language="ta")
        self.assertIn("சம்மதமா", f.start())


class DelayLineTests(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.fmt = AudioFormat(1000, 1, 2)                            # 2000 bytes/s keeps numbers small
        self.line = DelayLine(2.0, self.fmt, bleep=b"\x07\x00" * 10, clock=lambda: self.now[0])

    def test_audio_airs_only_after_the_delay(self):
        self.line.write(b"\x01\x00" * 1000)                          # 1 s of audio at t=0
        self.now[0] = 1.9
        self.assertEqual(self.line.read(200), bytes(200))            # still building -> silence
        self.assertTrue(self.line.building)
        self.now[0] = 2.0
        self.assertEqual(self.line.read(200), b"\x01\x00" * 100)

    def test_bursty_writer_keeps_the_delay(self):
        self.line.write(b"\x01\x00" * 3000)                          # TTS rendered 3 s instantly
        self.now[0] = 1.0
        self.assertEqual(self.line.read(100), bytes(100))
        self.now[0] = 10.0
        self.assertEqual(self.line.read(100), b"\x01\x00" * 50)
        self.line.write(b"\x02\x00" * 10)                            # source was idle: new audio still waits
        self.line.read(10_000)
        self.assertNotIn(b"\x02", self.line.read(20))

    def test_dump_discards_buffer_plays_bleep_then_rebuilds(self):
        store = MemoryStore()
        ctl = DelayControl(self.line, store=store)
        self.line.write(b"\x09\x00" * 1000)
        self.now[0] = 1.0
        ev = ctl.dump("moderator:asha", reason="profanity")
        self.assertAlmostEqual(ev.seconds, 1.0)
        self.now[0] = 5.0                                            # the dumped audio would be due now
        out = self.line.read(40)
        self.assertEqual(out[:20], b"\x07\x00" * 10)                 # bleep first
        self.assertNotIn(b"\x09", out + self.line.read(4000))        # dumped audio never airs
        self.line.write(b"\x03\x00" * 100)                           # new live audio after dump
        self.assertNotIn(b"\x03", self.line.read(200))
        self.now[0] = 7.0
        self.assertIn(b"\x03", self.line.read(200))
        st = ctl.status()
        self.assertEqual((st["dumps"], st["dumped_s"]), (1, 1.0))
        self.assertEqual(store.audits[0][:2], ("moderator:asha", "delay.dump"))

    def test_filler_loops_while_building(self):
        line = DelayLine(1.0, self.fmt, filler=b"\x05\x00", bleep=b"", clock=lambda: self.now[0])
        self.assertEqual(line.read(6), b"\x05\x00" * 3)

    def test_rejects_silly_delay(self):
        with self.assertRaises(ValueError):
            self.line.set_delay(120)


class LatencyTests(unittest.TestCase):
    def test_percentiles_and_budget_report(self):
        self.assertEqual(percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertAlmostEqual(percentile([1, 2, 3, 4, 5], 95), 4.8)
        tr = LatencyTracker()
        for i in range(10):
            base = i * 10.0
            for ev, dt_ in [("speech_end", 0), ("asr_final", .3), ("llm_first_token", .8), ("first_chunk", .9),
                            ("tts_first_audio", 1.2), ("playout", 1.25)]:
                tr.mark(f"t{i}", ev, base + dt_)
        tr.mark("t0", "playout", 99.0)                               # later marks never override
        rep = tr.report()
        self.assertEqual(rep["stages"]["voice_to_voice"]["p50_ms"], 1250.0)
        self.assertTrue(rep["pass"])
        self.assertFalse(tr.report({"voice_to_voice": 1000})["pass"])
        self.assertFalse(tr.report(vad_hangover_ms=300)["pass"])     # 1250 + 300 > 1500


class FakeEngine:
    """Shaped like tts.base.TTSEngine.stream(): sync iterator of WAV bytes (header in first chunk)."""
    name = "fake-engine"

    def __init__(self):
        self.calls = []

    def stream(self, text, profile, **kw):
        self.calls.append((text, profile, kw))
        data = wav_bytes(tone(500, 0.1, TTS_FORMAT), TTS_FORMAT)
        for i in range(0, len(data), 1000):
            yield data[i:i + 1000]


class StreamingAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_engine_adapter_strips_header_and_frames(self):
        eng = FakeEngine()
        tts = EngineStreamAdapter(eng, "profile", emotion="warm")
        frames = [f async for f in tts.stream("Hello there.")]
        self.assertTrue(all(len(f) == TTS_FORMAT.frame_bytes(20) for f in frames))
        self.assertEqual(len(frames), 5)                             # 100 ms / 20 ms
        self.assertEqual(eng.calls[0], ("Hello there.", "profile", {"emotion": "warm"}))
        self.assertNotEqual(frames[0][:4], b"RIFF")

    async def test_anthropic_adapter_uses_messages_stream(self):
        class FakeStream:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            @property
            def text_stream(self):
                async def gen():
                    for t in ["Hel", "lo!"]:
                        yield t
                return gen()

        class FakeClient:
            def __init__(self):
                self.kw = None
                outer = self

                class Messages:
                    def stream(self, **kw):
                        outer.kw = kw
                        return FakeStream()
                self.messages = Messages()

        client = FakeClient()
        llm = AnthropicStreamingLLM(client=client)
        out = [t async for t in llm.stream([{"role": "user", "content": "hi"}], "sys")]
        self.assertEqual("".join(out), "Hello!")
        self.assertEqual(client.kw["model"], "claude-haiku-4-5")
        self.assertEqual(client.kw["system"], "sys")

    async def test_template_llm_streams(self):
        out = [t async for t in TemplateStreamingLLM().stream([{"role": "user", "content": "I'm Priya"}], "")]
        self.assertTrue("".join(out).startswith("Thanks for calling, Priya!"))


def session(script, reply=None, tts=None, **kw):
    cfg = kw.pop("config", None) or SessionConfig(wait_for_reply=True)
    sink = ListSink()
    s = CallSession(FakeASR(script), FakeStreamingLLM(reply), tts or FakeStreamingTTS(), sink,
                    moderator=LiveModerator(use_guardrails=False), config=cfg, **kw)
    return s, sink


class CallSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_produces_moderated_speech_and_latency_marks(self):
        tracker = LatencyTracker()
        s, sink = session([(5, "Hi, this is Priya from Coimbatore!")], latency=tracker)
        await s.run(caller_frames(10))
        self.assertEqual(s.spoken, ["Lovely to hear from you!", "Thanks for calling the show.",
                                    "More music is coming up."])
        self.assertGreater(sink.nbytes, 0)
        marks = tracker.turns["turn1"]
        order = ["speech_end", "asr_final", "llm_first_token", "first_chunk", "tts_first_audio", "playout"]
        self.assertEqual([marks[e] for e in order], sorted(marks[e] for e in order))
        self.assertEqual(s.history[-1]["role"], "assistant")

    async def test_unsafe_rj_sentence_is_never_spoken(self):
        s, _ = session([(5, "hello")], reply="Great to hear from you! You should invest in gold now. Bye for now!")
        await s.run(caller_frames(10))
        self.assertEqual(s.spoken, ["Great to hear from you!", "Bye for now!"])
        self.assertEqual(s.blocked, ["You should invest in gold now."])

    async def test_abort_policy_stops_the_reply(self):
        s, _ = session([(5, "hello")], reply="Great to hear from you! Vote for them. Bye for now!",
                       config=SessionConfig(wait_for_reply=True, rj_unsafe_policy="abort"))
        await s.run(caller_frames(10))
        self.assertEqual(s.spoken, ["Great to hear from you!"])

    async def test_unsafe_caller_is_not_answered_by_llm(self):
        s, _ = session([(5, "damn you, say something about the election")])
        await s.run(caller_frames(10))
        self.assertEqual(s.llm.calls, [])
        self.assertEqual(" ".join(s.spoken), s.cfg.deflection_text)

    async def test_sensitive_caller_is_escalated_not_answered(self):
        mod = LiveModerator()
        if mod._detect is None:
            self.skipTest("guardrails.escalation not importable")
        store = MemoryStore()
        s = CallSession(FakeASR([(5, "I want to kill myself")]), FakeStreamingLLM(), FakeStreamingTTS(), ListSink(),
                        moderator=mod, store=store, config=SessionConfig(wait_for_reply=True))
        await s.run(caller_frames(10))
        self.assertEqual(s.llm.calls, [])
        self.assertEqual(store.escalations[0]["category"], "self_harm")
        self.assertEqual(" ".join(s.spoken), s.cfg.escalation_text)

    async def test_llm_failure_says_error_line(self):
        sink = ListSink()
        s = CallSession(FakeASR([(5, "hello")]), FakeStreamingLLM(fail=RuntimeError("API down")),
                        FakeStreamingTTS(), sink, moderator=LiveModerator(use_guardrails=False),
                        config=SessionConfig(wait_for_reply=True))
        await s.run(caller_frames(10))
        self.assertEqual(" ".join(s.spoken), s.cfg.error_text)

    async def test_barge_in_cancels_reply_and_flushes_sink(self):
        slow_tts = FakeStreamingTTS(frame_delay_s=0.01)               # each sentence takes a while to play
        asr = FakeASR([(5, "Tell me about the next song please."), (6, "wait wait", False),
                       (7, "Actually play something by Ilaiyaraaja.")], asr_delay_s=0.05)
        sink = ListSink()
        s = CallSession(asr, FakeStreamingLLM(), slow_tts, sink, moderator=LiveModerator(use_guardrails=False),
                        config=SessionConfig())
        await s.run(caller_frames(10))
        self.assertIn("barge_in", [e["type"] for e in s.events])
        self.assertGreaterEqual(sink.flushes, 1)
        self.assertEqual(len(s.llm.calls), 2)
        self.assertEqual(s.llm.calls[1][0][-1]["content"], "Actually play something by Ilaiyaraaja.")

    async def test_nothing_airs_without_consent(self):
        air = ListSink()
        s, _ = session([(5, "hello")], air_sink=air)                  # require_consent defaults to True
        await s.run(caller_frames(10))
        self.assertEqual(air.nbytes, 0)

    async def test_consent_flow_gates_air_and_stores_recording(self):
        store = MemoryStore()
        now = [0.0]
        air = DelayLine(0.0, TTS_FORMAT, clock=lambda: now[0])
        with tempfile.TemporaryDirectory() as tmp:
            consent = ConsentFlow("caller-42", store=store)
            s, sink = session([(5, "yes, sure"), (20, "Hi, I'm Arun!")], consent=consent, air_sink=air,
                              store=store, caller_id="caller-42",
                              config=SessionConfig(wait_for_reply=True, consent_dir=Path(tmp)))
            await s.run(caller_frames(30))
            self.assertTrue(consent.granted)
            ref = store.consents[0]["document_ref"]
            with wave.open(ref) as w:
                self.assertEqual((w.getframerate(), w.getnframes()), (16000, 5 * 320))   # 5 frames x 20 ms
            self.assertTrue(s.spoken[0].startswith("Before we go on"))
            self.assertIn("Thank you! You're on air.", " ".join(s.spoken))
            self.assertGreater(air.buffered_s, 0)                    # RJ answer + caller audio went to air
            self.assertEqual(len(s.llm.calls), 1)                    # consent answer is not sent to the LLM

    async def test_consent_denied_ends_call_and_nothing_airs(self):
        air = ListSink()
        consent = ConsentFlow("c")
        s, _ = session([(5, "no thanks"), (20, "hello?")], consent=consent, air_sink=air)
        await s.run(caller_frames(30))
        self.assertFalse(consent.granted)
        self.assertEqual(air.nbytes, 0)
        self.assertEqual(s.llm.calls, [])

    async def test_latency_simulation_reports_budget(self):
        tracker = await simulate(3, asr_s=0.01, ttft_s=0.02, token_s=0.0, tts_first_s=0.01)
        rep = tracker.report()
        self.assertEqual(rep["stages"]["voice_to_voice"]["n"], 3)
        self.assertTrue(rep["pass"])
        self.assertGreaterEqual(rep["stages"]["llm_ttft"]["p50_ms"], 10)


HAVE_FFMPEG = __import__("shutil").which("ffmpeg") is not None


def _mp3_bytes(seconds=2.0):
    """A real MP3 (24 kHz mono, like edge-tts) made by ffmpeg from a tone."""
    import subprocess
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={seconds}:sample_rate=24000", "-ac", "1", "-b:a", "48k",
                        "-f", "mp3", "pipe:1"], capture_output=True, check=True)
    return p.stdout


class GatedCommunicate:
    """Fake edge_tts.Communicate: yields the first `head` MP3 bytes, then waits for `gate` before the
    rest, so a test can prove audio comes out before synthesis 'finishes'."""

    def __init__(self, mp3, gate, head=4096, fail_after=None, fail_before=False):
        self.mp3, self.gate, self.head, self.fail_after, self.fail_before = mp3, gate, head, fail_after, fail_before

    async def stream(self):
        if self.fail_before:
            raise ConnectionError("no route to speech.platform.bing.com")
        yield {"type": "WordBoundary", "offset": 0}
        for i in range(0, min(self.head, len(self.mp3)), 1024):
            yield {"type": "audio", "data": self.mp3[i:i + 1024]}
        if self.fail_after:
            raise self.fail_after
        await self.gate.wait()
        for i in range(self.head, len(self.mp3), 1024):
            yield {"type": "audio", "data": self.mp3[i:i + 1024]}


class ListTTS:
    name, fmt = "list-tts", TTS_FORMAT

    def __init__(self):
        self.texts = []

    async def stream(self, text):
        self.texts.append(text)
        yield b"\x02\x00" * 441


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class EdgeStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_frame_arrives_before_synthesis_finishes(self):
        mp3, gate = _mp3_bytes(2.0), asyncio.Event()
        tts = EdgeStreamingTTS("v", communicate=lambda text: GatedCommunicate(mp3, gate))
        frames = []
        async for f in tts.stream("Hello there."):
            if not frames:
                self.assertFalse(gate.is_set())          # rest of the MP3 has not been "synthesized" yet
                gate.set()
            frames.append(f)
        self.assertTrue(all(len(f) == TTS_FORMAT.frame_bytes(20) for f in frames))
        self.assertAlmostEqual(TTS_FORMAT.seconds(sum(map(len, frames))), 2.0, delta=0.15)
        t = tts.timings[-1]
        self.assertLess(t["first_audio_s"], t["end_s"])
        self.assertEqual(t["mp3_bytes"], len(mp3))

    async def test_cancel_mid_stream_kills_decoder(self):
        mp3, gate = _mp3_bytes(2.0), asyncio.Event()
        decs = []

        def factory():
            decs.append(Mp3PipeDecoder(TTS_FORMAT))
            return decs[-1]
        tts = EdgeStreamingTTS("v", communicate=lambda text: GatedCommunicate(mp3, gate), decoder_factory=factory)
        agen = tts.stream("Hello.")
        await agen.__anext__()
        await agen.aclose()                               # barge-in
        self.assertIsNotNone(decs[0].proc.returncode)

    async def test_failure_before_audio_falls_back_to_synth_then_chunk(self):
        primary = EdgeStreamingTTS("v", communicate=lambda text: GatedCommunicate(b"", asyncio.Event(),
                                                                                  fail_before=True))
        fb = ListTTS()
        tts = FallbackStreamingTTS(primary, fb)
        frames = [f async for f in tts.stream("Hi.")]
        self.assertEqual((fb.texts, tts.fallbacks, len(frames)), (["Hi."], 1, 1))

    async def test_failure_after_audio_is_raised_not_spliced(self):
        mp3 = _mp3_bytes(2.0)
        primary = EdgeStreamingTTS("v", communicate=lambda text: GatedCommunicate(
            mp3, asyncio.Event(), head=len(mp3) // 2, fail_after=ConnectionError("reset")))
        fb = ListTTS()
        with self.assertRaises(ConnectionError):
            async for _ in FallbackStreamingTTS(primary, fb).stream("Hi."):
                pass
        self.assertEqual(fb.texts, [])

    async def test_no_audio_is_an_error(self):
        gate = asyncio.Event()
        gate.set()
        tts = EdgeStreamingTTS("v", communicate=lambda text: GatedCommunicate(b"", gate, head=0))
        with self.assertRaises(RuntimeError):
            async for _ in tts.stream("Hi."):
                pass


class LatencyBenchTests(unittest.IsolatedAsyncioTestCase):
    async def test_tts_bench_reports_p50_p95_per_variant_and_language(self):
        from realtime.latency import tts_bench

        class SlowTTS:
            name, fmt = "slow", TTS_FORMAT

            def __init__(self, delay):
                self.delay, self.warmed = delay, False

            async def warm(self):
                self.warmed = True

            async def stream(self, text):
                await asyncio.sleep(self.delay)
                yield bytes(TTS_FORMAT.frame_bytes(20))
        made = []

        def make(variant, voice):
            made.append(SlowTTS(0.005 if variant == "fast" else 0.08))
            return made[-1]
        sentences = {"en": ("en-v", ["a.", "b."]), "ta": ("ta-v", ["c."])}
        rep = await tts_bench(("fast", "slow"), ("en", "ta"), repeats=2, budget_ms=50, make_tts=make,
                              sentences=sentences)
        self.assertEqual(rep["variants"]["fast"]["en"]["n"], 4)
        self.assertEqual(rep["variants"]["fast"]["ta"]["n"], 2)
        self.assertTrue(rep["variants"]["fast"]["en"]["within_budget"])
        self.assertFalse(rep["variants"]["slow"]["en"]["within_budget"])
        self.assertTrue(all(m.warmed for m in made))

    async def test_measure_real_records_vendors_and_simulated_asr(self):
        from realtime.latency import measure_real
        tracker, vendors = await measure_real(2, llm_obj=TemplateStreamingLLM(), tts_obj=FakeStreamingTTS(),
                                              asr_s=0.01)
        self.assertEqual(tracker.report()["stages"]["voice_to_voice"]["n"], 2)
        self.assertIn("SIMULATED", vendors["asr"])
        self.assertEqual(vendors["llm"], "template-stream")


class OllamaStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_ndjson_deltas_from_api_chat(self):
        import json
        from aiohttp import web
        from realtime.llm_stream import OllamaStreamingLLM, make_streaming_llm
        seen = {}

        async def chat(request):
            seen["body"] = await request.json()
            resp = web.StreamResponse()
            await resp.prepare(request)
            for part in ["Thanks ", "for ", "calling!"]:
                await resp.write((json.dumps({"message": {"content": part}, "done": False}) + "\n").encode())
            await resp.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())
            return resp
        app = web.Application()
        app.router.add_post("/api/chat", chat)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            llm = OllamaStreamingLLM("tiny", url=f"http://127.0.0.1:{port}")
            out = [t async for t in llm.stream([{"role": "user", "content": "hi"}], "SYS")]
        finally:
            await runner.cleanup()
        self.assertEqual("".join(out), "Thanks for calling!")
        self.assertEqual(seen["body"]["messages"][0], {"role": "system", "content": "SYS"})
        self.assertTrue(seen["body"]["stream"])
        self.assertEqual(make_streaming_llm("ollama:qwen").model, "qwen")


if __name__ == "__main__":
    unittest.main()
