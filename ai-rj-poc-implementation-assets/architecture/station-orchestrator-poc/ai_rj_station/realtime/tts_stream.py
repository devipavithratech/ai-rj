"""Streaming TTS for live calls (ENG-083): text chunk -> raw PCM frames.

Contract: `async for pcm in tts.stream(text)` yields raw s16 PCM in `tts.fmt`.

`EngineStreamAdapter` wraps any `tts.base.TTSEngine` (whose `stream(text, profile)` is a SYNC
iterator of WAV bytes, header in the first chunk): it runs the engine in a worker thread, strips the
WAV header and re-frames to fixed-size frames (default 20 ms). An engine with native streaming
(override of TTSEngine.stream) gets first audio in ~200-400 ms; the default synth-then-chunk
implementation only delivers after the whole chunk is synthesized - which is why the chunker keeps
chunks to one sentence.

`EdgeStreamingTTS` is the native streaming path for edge-tts: MP3 chunks from
`edge_tts.Communicate.stream()` go through an ffmpeg pipe and PCM frames are yielded as they decode.
With `keep_alive=True` one websocket is reused for the whole call (`EdgeWarmSocket`), which removes
the per-sentence connection setup; measured first audio p50 ~190-230 ms (EN/TA) vs ~860-900 ms with a
new socket per sentence and ~1.4-1.6 s for synth-then-chunk (realtime/README.md). `FallbackStreamingTTS`
keeps synth-then-chunk (`EngineStreamAdapter` over the TTS router) as the fallback before first audio.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import AsyncIterator, Protocol

from .audio import TTS_FORMAT, AudioFormat, Reframer, strip_wav_header

log = logging.getLogger("realtime.tts")
_DONE = object()


class StreamingTTS(Protocol):
    name: str
    fmt: AudioFormat

    def stream(self, text: str) -> AsyncIterator[bytes]: ...


class EngineStreamAdapter:
    def __init__(self, engine, profile, *, frame_ms: float = 20, emotion: str | None = None,
                 pace: str | None = None, fmt: AudioFormat = TTS_FORMAT):
        self.engine, self.profile, self.emotion, self.pace = engine, profile, emotion, pace
        self.fmt, self.frame_ms = fmt, frame_ms
        self.name = f"stream:{getattr(engine, 'name', type(engine).__name__)}"

    def _call(self, text: str):
        kw = {k: v for k, v in (("emotion", self.emotion), ("pace", self.pace)) if v is not None}
        return self.engine.stream(text, self.profile, **kw)

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()

        def worker():
            try:
                for chunk in self._call(text):
                    if stop.is_set():
                        break
                    loop.call_soon_threadsafe(q.put_nowait, chunk)
                loop.call_soon_threadsafe(q.put_nowait, _DONE)
            except BaseException as e:                     # surfaced in the consumer
                loop.call_soon_threadsafe(q.put_nowait, e)

        threading.Thread(target=worker, daemon=True, name="tts-stream").start()
        reframer = Reframer(self.fmt.frame_bytes(self.frame_ms))
        first = True
        try:
            while True:
                item = await q.get()
                if item is _DONE:
                    break
                if isinstance(item, BaseException):
                    raise item
                if first:
                    item, fmt = strip_wav_header(item)
                    first = False
                    if fmt and fmt != self.fmt:
                        log.warning("engine produced %s, expected %s - audio will be mis-rated", fmt, self.fmt)
                for frame in reframer.push(item):
                    yield frame
            for frame in reframer.flush():
                yield frame
        finally:
            stop.set()                                      # barge-in / cancel: let the worker stop early


class Mp3PipeDecoder:
    """Incremental MP3 -> s16le PCM via a long-running `ffmpeg` pipe (one per utterance).

    Probing is disabled (`-probesize 32 -analyzeduration 0 -fflags nobuffer`), so ffmpeg emits PCM as
    soon as it has a few MP3 frames instead of waiting for megabytes of input."""

    def __init__(self, fmt: AudioFormat = TTS_FORMAT, ffmpeg: str = "ffmpeg", in_format: str = "mp3"):
        self.fmt, self.ffmpeg, self.in_format = fmt, ffmpeg, in_format
        self.proc = None

    def cmd(self) -> list[str]:
        return [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-probesize", "32", "-analyzeduration", "0", "-fflags", "nobuffer", "-f", self.in_format,
                "-i", "pipe:0", "-f", "s16le", "-acodec", "pcm_s16le", "-ac", str(self.fmt.channels),
                "-ar", str(self.fmt.sample_rate), "pipe:1"]

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(*self.cmd(), stdin=asyncio.subprocess.PIPE,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.DEVNULL)
        return self.proc

    async def close(self):
        p = self.proc
        if p is None:
            return
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(p.wait(), 5)
        except asyncio.TimeoutError:
            pass


class EdgeWarmSocket:
    """One kept-open edge-tts websocket reused for every utterance of a call (ENG-083).

    A fresh `edge_tts.Communicate` pays DNS + TCP + TLS + websocket upgrade (~0.7 s measured here) on
    every sentence. The service accepts several speech.config + ssml turns on one socket, so
    `connect()` it when the call starts and each sentence only pays the service's own time to first
    byte. Uses edge_tts internals (tested with edge-tts 7.2.x); `EdgeStreamingTTS` falls back to a
    plain Communicate when these imports or the socket fail."""

    def __init__(self, voice: str, *, rate: str = "+0%", pitch: str = "+0Hz", volume: str = "+0%",
                 connect_timeout: float = 10):
        self.voice, self.rate, self.pitch, self.volume = voice, rate, pitch, volume
        self.connect_timeout = connect_timeout
        self.session = self.ws = None
        self.lock = asyncio.Lock()
        self.connects = 0

    @property
    def connected(self) -> bool:
        return self.ws is not None and not self.ws.closed

    async def connect(self) -> None:
        import aiohttp
        from edge_tts.communicate import (DRM, SEC_MS_GEC_VERSION, WSS_HEADERS, WSS_URL, _SSL_CTX,
                                          connect_id)
        await self.close()
        self.session = aiohttp.ClientSession(trust_env=True)
        self.ws = await asyncio.wait_for(self.session.ws_connect(
            f"{WSS_URL}&ConnectionId={connect_id()}&Sec-MS-GEC={DRM.generate_sec_ms_gec()}"
            f"&Sec-MS-GEC-Version={SEC_MS_GEC_VERSION}", compress=15,
            headers=DRM.headers_with_muid(WSS_HEADERS), ssl=_SSL_CTX), self.connect_timeout)
        self.connects += 1

    async def close(self) -> None:
        ws, session, self.ws, self.session = self.ws, self.session, None, None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        if session is not None:
            await session.close()

    async def _turn(self, text: str):
        import aiohttp
        from edge_tts.communicate import TTSConfig, connect_id, date_to_string, mkssml, ssml_headers_plus_data
        cfg = ('X-Timestamp:' + date_to_string() + '\r\nContent-Type:application/json; charset=utf-8\r\n'
               'Path:speech.config\r\n\r\n{"context":{"synthesis":{"audio":{"metadataoptions":{'
               '"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},'
               '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n')
        await self.ws.send_str(cfg)
        tc = TTSConfig(self.voice, self.rate, self.volume, self.pitch, "SentenceBoundary")
        await self.ws.send_str(ssml_headers_plus_data(connect_id(), date_to_string(), mkssml(tc, text)))
        async for msg in self.ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                hl = int.from_bytes(msg.data[:2], "big")
                data = msg.data[2 + hl:]
                if data:
                    yield {"type": "audio", "data": data}
            elif msg.type == aiohttp.WSMsgType.TEXT:
                if "Path:turn.end" in msg.data:
                    return
            else:                                          # closed / error mid-turn
                raise ConnectionError(f"edge websocket {msg.type.name}")
        raise ConnectionError("edge websocket closed before turn.end")

    async def stream_text(self, text: str):
        """Yields {"type": "audio", "data": mp3 bytes}. Reconnects once if the kept socket went stale
        (idle timeout) before any audio arrived."""
        async with self.lock:
            for attempt in (0, 1):
                if not self.connected:
                    await self.connect()
                got = False
                try:
                    async for chunk in self._turn(text):
                        got = True
                        yield chunk
                    return
                except (ConnectionError, OSError, RuntimeError) as e:
                    await self.close()
                    if got or attempt:
                        raise
                    log.info("edge websocket stale (%s), reconnecting", e)
                except BaseException:                      # cancelled mid-turn: socket state unknown
                    await self.close()
                    raise

    def communicate(self, text: str):
        sock = self

        class _C:
            def stream(self_inner):
                return sock.stream_text(text)
        return _C()


class EdgeStreamingTTS:
    """True streaming for edge-tts (ENG-083): `edge_tts.Communicate.stream()` MP3 chunks are fed to an
    ffmpeg pipe as they arrive and PCM frames are yielded as soon as ffmpeg decodes them, so the first
    audio is out after ~one network round trip + a few MP3 frames instead of after the whole sentence.

    `timings` keeps per-utterance marks (seconds from the call): first MP3 byte, first PCM frame, end.
    `communicate` is injectable for tests (a callable returning an object with an async `stream()`)."""

    def __init__(self, voice: str = "en-IN-NeerjaNeural", *, rate: str = "+0%", pitch: str = "+0Hz",
                 volume: str = "+0%", frame_ms: float = 20, fmt: AudioFormat = TTS_FORMAT,
                 connect_timeout: float = 10, communicate=None, decoder_factory=None, keep_alive: bool = False):
        self.voice, self.rate, self.pitch, self.volume = voice, rate, pitch, volume
        self.frame_ms, self.fmt, self.connect_timeout = frame_ms, fmt, connect_timeout
        self._communicate = communicate
        self._decoder_factory = decoder_factory or (lambda: Mp3PipeDecoder(self.fmt))
        self.socket = EdgeWarmSocket(voice, rate=rate, pitch=pitch, volume=volume,
                                     connect_timeout=connect_timeout) if keep_alive and communicate is None else None
        self.name = "stream:edge-native" + ("+keepalive" if self.socket else "")
        self.timings: list[dict] = []

    async def warm(self) -> None:
        """Open the kept-alive socket now (call when the caller connects / starts speaking)."""
        if self.socket is not None and not self.socket.connected:
            await self.socket.connect()

    async def aclose(self) -> None:
        if self.socket is not None:
            await self.socket.close()

    @classmethod
    def from_profile(cls, profile, **kw) -> "EdgeStreamingTTS":
        """VoiceProfile (tts.base) -> edge voice + prosody strings (same mapping as tts/edge.py)."""
        from ._compat import ensure_orchestrator_path
        ensure_orchestrator_path()
        from tts import prosody
        from tts.base import EDGE_DEFAULT_VOICES
        voice = profile.voice if profile.provider == "edge" else EDGE_DEFAULT_VOICES.get(profile.language, EDGE_DEFAULT_VOICES["en-IN"])
        return cls(voice, rate=prosody.edge_rate(profile.rate), pitch=prosody.edge_pitch(profile.pitch_st),
                   volume=prosody.edge_volume(profile.volume_db), **kw)

    def _comm(self, text: str):
        if self._communicate is not None:
            return self._communicate(text)
        if self.socket is not None:
            return self.socket.communicate(text)
        import edge_tts
        return edge_tts.Communicate(text, self.voice, rate=self.rate, pitch=self.pitch, volume=self.volume,
                                    connect_timeout=int(self.connect_timeout))

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        import time
        t0 = time.perf_counter()
        marks = {"text_chars": len(text)}
        self.timings.append(marks)
        dec = self._decoder_factory()
        proc = await dec.start()
        fed = {"bytes": 0}

        async def feed():
            try:
                async for chunk in self._comm(text).stream():
                    if chunk.get("type") != "audio" or not chunk.get("data"):
                        continue
                    if fed["bytes"] == 0:
                        marks["first_mp3_s"] = time.perf_counter() - t0
                    fed["bytes"] += len(chunk["data"])
                    proc.stdin.write(chunk["data"])
                    await proc.stdin.drain()
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        feeder = asyncio.create_task(feed())
        reframer = Reframer(self.fmt.frame_bytes(self.frame_ms))
        try:
            while True:
                data = await proc.stdout.read(self.fmt.frame_bytes(self.frame_ms) * 2)
                if not data:
                    break
                for frame in reframer.push(data):
                    if "first_audio_s" not in marks:
                        marks["first_audio_s"] = time.perf_counter() - t0
                    yield frame
            await feeder                                   # re-raises a network / vendor error
            if fed["bytes"] == 0:
                raise RuntimeError("edge-tts returned no audio")
            for frame in reframer.flush():
                marks.setdefault("first_audio_s", time.perf_counter() - t0)
                yield frame
            marks["end_s"] = time.perf_counter() - t0
            marks["mp3_bytes"] = fed["bytes"]
        finally:
            if not feeder.done():
                feeder.cancel()                            # barge-in: stop downloading
                try:
                    await feeder
                except BaseException:
                    pass
            await dec.close()


class FallbackStreamingTTS:
    """Try `primary` (e.g. EdgeStreamingTTS); if it fails BEFORE the first frame, use `fallback`
    (e.g. EngineStreamAdapter = synth-then-chunk through the TTS router). Once audio has been sent a
    failure is re-raised (we cannot splice two voices mid-sentence)."""

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback
        self.fmt = getattr(primary, "fmt", TTS_FORMAT)
        self.name = f"{primary.name}|{fallback.name}"
        self.fallbacks = 0

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        sent = False
        try:
            async for frame in self.primary.stream(text):
                sent = True
                yield frame
            return
        except Exception as e:
            if sent:
                raise
            log.warning("streaming TTS %s failed before first audio (%s) -> %s", self.primary.name, e,
                        self.fallback.name)
        self.fallbacks += 1
        async for frame in self.fallback.stream(text):
            yield frame


def make_streaming_tts(kind: str = "auto", profile=None, **kw):
    """kind: edge (native streaming, fallback to the router's synth-then-chunk) | router (synth-then-chunk
    only) | auto (= edge when the edge-tts package and ffmpeg are installed, else router)."""
    import shutil
    if kind in ("auto", "edge"):
        try:
            import edge_tts  # noqa: F401
            have = shutil.which("ffmpeg") is not None
        except ImportError:
            have = False
        if have:
            from ._compat import ensure_orchestrator_path
            ensure_orchestrator_path()
            from tts.base import VoiceProfile
            prof = profile or VoiceProfile(id="live")
            return FallbackStreamingTTS(EdgeStreamingTTS.from_profile(prof, **kw), make_engine_stream("auto", prof))
        if kind == "edge":
            raise RuntimeError("edge streaming needs the edge-tts package and ffmpeg on PATH")
    return make_engine_stream("auto", profile)


def make_engine_stream(mode: str = "auto", profile=None, **kw) -> EngineStreamAdapter:
    """Adapter over Agent C's TTSRouter: router.stream(text, profile) has the same shape as
    TTSEngine.stream() and fails over between engines before the first chunk."""
    from ._compat import ensure_orchestrator_path
    ensure_orchestrator_path()
    from tts.base import VoiceProfile
    from tts.router import make_router
    return EngineStreamAdapter(make_router(mode), profile or VoiceProfile(id="live"), **kw)
