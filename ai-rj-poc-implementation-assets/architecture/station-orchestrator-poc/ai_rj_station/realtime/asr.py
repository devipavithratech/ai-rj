"""Streaming ASR interface (ENG-081) + VADs and two optional vendor adapters.

Contract: `async for t in asr.stream(frames)` where `frames` is an async iterator of 16-bit mono
PCM (CALLER_FORMAT, 16 kHz) and `t` is a Transcript. Partials (`is_final=False`) drive barge-in;
a final ends the caller's turn. `speech_end_at` (perf_counter seconds) is when the caller stopped
talking, so the latency report can measure the true voice-to-voice delay.

Adapters:
  * FasterWhisperASR - self-hosted, pseudo-streaming (re-decodes the growing utterance every
    `partial_every_s`, speculative final decode during the VAD hangover, finalises on end of speech).
    Needs `pip install faster-whisper`. Measured with tools/asr_bench.py (docs/reports/asr_bench_*).
  * DeepgramASR      - managed streaming over websocket. Needs `pip install websockets` and
    DEEPGRAM_API_KEY. UNTESTED here (no key).
VADs: SileroVAD (streaming Silero v6 ONNX bundled with faster-whisper; works in noise) and EnergyVAD
(no dependencies; quiet rooms only). Tests use realtime.fakes.FakeASR.
"""
from __future__ import annotations

import array
import asyncio
import json
import logging
import math
import os
import time
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

from .audio import CALLER_FORMAT, AudioFormat

log = logging.getLogger("realtime.asr")


@dataclass
class Transcript:
    text: str
    is_final: bool
    speech_end_at: float | None = None     # perf_counter() when the caller stopped speaking (finals)
    confidence: float | None = None
    language: str | None = None


class StreamingASR(Protocol):
    name: str

    def stream(self, frames: AsyncIterator[bytes]) -> AsyncIterator[Transcript]: ...


def rms_dbfs(pcm: bytes) -> float:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if not a:
        return -120.0
    return 20 * math.log10(math.sqrt(sum(x * x for x in a) / len(a)) / 32768 + 1e-9)


class EnergyVAD:
    """Minimal end-of-speech detector: speech while frame level > threshold; end of speech after
    `hangover_ms` of quiet (task budget: 200-400 ms). Breaks down in noise (a noise floor above the
    threshold is "speech" forever): use SileroVAD for real callers."""

    def __init__(self, threshold_db: float = -40.0, hangover_ms: float = 300, min_speech_ms: float = 120):
        self.threshold_db, self.hangover_ms, self.min_speech_ms = threshold_db, hangover_ms, min_speech_ms
        self.in_speech = False
        self.voiced = False                     # was the last pushed frame voiced?
        self._speech_ms = self._quiet_ms = 0.0

    @property
    def quiet_ms(self) -> float:
        """Silence so far inside the current utterance (0 while the caller is talking)."""
        return self._quiet_ms if self.in_speech else 0.0

    def is_speech(self, frame: bytes) -> bool:
        return rms_dbfs(frame) > self.threshold_db

    def push(self, frame: bytes, frame_ms: float) -> str | None:
        """Returns "start", "end" or None for this frame."""
        loud = self.voiced = self.is_speech(frame)
        if loud:
            self._speech_ms += frame_ms
            self._quiet_ms = 0.0
            if not self.in_speech and self._speech_ms >= self.min_speech_ms:
                self.in_speech = True
                return "start"
        else:
            self._quiet_ms += frame_ms
            if not self.in_speech:
                self._speech_ms = 0.0
            elif self._quiet_ms >= self.hangover_ms:
                self.in_speech, self._speech_ms = False, 0.0
                return "end"
        return None

    def reset(self) -> None:
        self.in_speech = self.voiced = False
        self._speech_ms = self._quiet_ms = 0.0


class SileroVAD(EnergyVAD):
    """Streaming Silero VAD (v6 ONNX model bundled with faster-whisper, CPU, well under 1 ms per 32 ms
    window). Same start/end/hangover logic as EnergyVAD, but "voiced" = speech probability, so it works
    in noise. Hysteresis: once an utterance started a window stays voiced down to `threshold - 0.15`."""

    WINDOW, CONTEXT = 512, 64           # samples at 16 kHz (the model's fixed input)

    def __init__(self, threshold: float = 0.5, hangover_ms: float = 300, min_speech_ms: float = 120,
                 sample_rate: int = 16000):
        super().__init__(hangover_ms=hangover_ms, min_speech_ms=min_speech_ms)
        if sample_rate != 16000:
            raise ValueError("SileroVAD expects 16 kHz audio")
        import numpy as np
        from faster_whisper.vad import get_vad_model     # needs faster-whisper + onnxruntime
        self._np, self._session = np, get_vad_model().session
        self.threshold = threshold
        self.prob = 0.0
        self._reset_state()

    def _reset_state(self) -> None:
        np = self._np
        self._h = np.zeros((1, 1, 128), dtype="float32")
        self._c = np.zeros((1, 1, 128), dtype="float32")
        self._ctx = np.zeros(self.CONTEXT, dtype="float32")
        self._buf = np.zeros(0, dtype="float32")

    def is_speech(self, frame: bytes) -> bool:
        np = self._np
        x = np.frombuffer(frame[: len(frame) - len(frame) % 2], dtype=np.int16).astype(np.float32) / 32768
        self._buf = np.concatenate([self._buf, x])
        while len(self._buf) >= self.WINDOW:
            win, self._buf = self._buf[: self.WINDOW], self._buf[self.WINDOW:]
            inp = np.concatenate([self._ctx, win])[None, :].astype(np.float32)
            out, self._h, self._c = self._session.run(None, {"input": inp, "h": self._h, "c": self._c})
            self.prob, self._ctx = float(out[0]), win[-self.CONTEXT:]
        return self.prob >= (self.threshold - 0.15 if self.in_speech else self.threshold)

    def reset(self) -> None:
        super().reset()
        self.prob = 0.0
        self._reset_state()


def make_vad(kind: str | None = None, **kw):
    """RJ_ASR_VAD=silero (default; falls back to energy if faster-whisper/onnxruntime are missing) | energy."""
    kind = (kind or os.environ.get("RJ_ASR_VAD", "silero")).lower()
    if kind == "silero":
        try:
            return SileroVAD(**kw)
        except Exception as e:
            log.warning("Silero VAD unavailable (%s); using the energy VAD", e)
    kw.pop("threshold", None)
    return EnergyVAD(**kw)


_MODELS: dict[tuple, object] = {}


def load_whisper(model_size: str | None = None, device: str | None = None, compute_type: str | None = None,
                 cpu_threads: int | None = None):
    """Cached faster-whisper WhisperModel (loaded once per process, so voice notes do not pay load time).
    RJ_ASR_MODEL (default "base"), RJ_ASR_DEVICE (default "cpu": on a station box the GPU belongs to the
    LLM), RJ_ASR_COMPUTE (default "int8"), RJ_ASR_THREADS (0 = CTranslate2 default). A CUDA load failure
    (missing cuBLAS/cuDNN DLLs) falls back to CPU int8."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("faster-whisper is not installed (pip install faster-whisper)") from e
    size = model_size or os.environ.get("RJ_ASR_MODEL", "base")
    device = device or os.environ.get("RJ_ASR_DEVICE", "cpu")
    compute = compute_type or os.environ.get("RJ_ASR_COMPUTE", "int8")
    threads = int(cpu_threads if cpu_threads is not None else os.environ.get("RJ_ASR_THREADS", "0"))
    key = (size, device, compute, threads)
    if key not in _MODELS:
        try:
            _MODELS[key] = WhisperModel(size, device=device, compute_type=compute, cpu_threads=threads)
        except Exception as e:
            if device == "cpu":
                raise
            log.warning("faster-whisper on %s failed (%s); using CPU int8", device, e)
            _MODELS[key] = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=threads)
    return _MODELS[key]


class FasterWhisperASR:
    """Self-hosted pseudo-streaming ASR (ENG-081): VAD endpointing + faster-whisper decodes.

    * partials: the growing utterance is re-decoded in the background every `partial_every_s` (frame
      intake never blocks; one decode at a time);
    * speculative final: after `spec_ms` of silence the utterance is decoded once; if the VAD then
      confirms end of speech (`hangover_ms`) with no new speech, that decode IS the final, so most of
      the decode time hides inside the hangover;
    * `speech_end_at` = arrival time of the last voiced frame, so with real-time audio the "asr" latency
      stage measures VAD hangover + remaining decode for real (do not add a VAD constant on top).
    """
    name = "faster-whisper"

    def __init__(self, model_size: str | None = None, *, language: str | None = None, device: str | None = None,
                 compute_type: str | None = None, fmt: AudioFormat = CALLER_FORMAT, partial_every_s: float = 0.6,
                 vad=None, spec_ms: float = 120, hangover_ms: float = 300, model=None,
                 initial_prompt: str | None = None):
        self.model = model if model is not None else load_whisper(model_size, None if device == "auto" else device,
                                                                  compute_type)
        self.model_size = model_size or os.environ.get("RJ_ASR_MODEL", "base")
        self.name = f"faster-whisper:{self.model_size}"
        self.language, self.fmt, self.partial_every_s = language, fmt, partial_every_s
        self.vad = vad if vad is not None else make_vad(hangover_ms=hangover_ms)
        self.spec_ms, self.initial_prompt = spec_ms, initial_prompt
        self.decodes: list[dict] = []           # per decode: kind, audio_s, ms (benchmarks)
        self._lock = asyncio.Lock()

    def _decode(self, pcm: bytes) -> str:
        import numpy as np
        audio = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16).astype(np.float32) / 32768
        segments, _ = self.model.transcribe(audio, language=self.language, beam_size=1, vad_filter=False,
                                            without_timestamps=True, condition_on_previous_text=False,
                                            initial_prompt=self.initial_prompt)
        return " ".join(s.text.strip() for s in segments).strip()

    def transcribe(self, pcm: bytes) -> str:
        """Offline decode of a whole recording (voice notes, ENG-073)."""
        return self._decode(pcm)

    async def _timed(self, kind: str, pcm: bytes) -> str:
        async with self._lock:
            t0 = time.perf_counter()
            text = await asyncio.to_thread(self._decode, pcm)
            self.decodes.append({"kind": kind, "audio_s": round(self.fmt.seconds(len(pcm)), 2),
                                 "ms": round((time.perf_counter() - t0) * 1000, 1)})
            return text

    @staticmethod
    def _discard(task: asyncio.Task | None) -> None:
        if task is not None and not task.done():
            task.add_done_callback(lambda t: t.cancelled() or t.exception())

    async def stream(self, frames: AsyncIterator[bytes]) -> AsyncIterator[Transcript]:
        utter = bytearray()
        partial: asyncio.Task | None = None
        spec: asyncio.Task | None = None
        last_partial = last_voiced = 0.0
        async for frame in frames:
            now = time.perf_counter()
            ev = self.vad.push(frame, self.fmt.seconds(len(frame)) * 1000)
            if ev == "start":
                last_partial = now
            if self.vad.in_speech or ev == "end":
                utter += frame
            if self.vad.voiced:
                last_voiced = now                   # real-time audio: arrival of a frame ~ its end
                if spec is not None:                # caller kept talking: the speculation is void
                    self._discard(spec)
                    spec = None
            if ev == "end":
                text = await spec if spec is not None else await self._timed("final", bytes(utter))
                self._discard(partial)
                partial = spec = None
                utter.clear()
                if text:
                    yield Transcript(text, True, speech_end_at=last_voiced or now, language=self.language)
                continue
            if not self.vad.in_speech:
                if not self.vad.voiced:
                    utter.clear()                   # pre-roll noise before the VAD confirmed speech
                else:
                    utter += frame                  # keep onset frames (min_speech_ms) for the decode
                continue
            if spec is None and self.vad.quiet_ms >= self.spec_ms:
                spec = asyncio.create_task(self._timed("spec_final", bytes(utter)))
            if partial is not None and partial.done():
                ok = not partial.cancelled() and partial.exception() is None
                text = partial.result() if ok else ""
                partial = None
                if text:
                    yield Transcript(text, False, language=self.language)
            if partial is None and spec is None and now - last_partial >= self.partial_every_s:
                last_partial = now
                partial = asyncio.create_task(self._timed("partial", bytes(utter)))
        if self.vad.in_speech and utter:            # audio ended mid-utterance
            text = await spec if spec is not None else await self._timed("final", bytes(utter))
            self._discard(partial)
            self.vad.reset()
            if text:
                yield Transcript(text, True, speech_end_at=last_voiced or time.perf_counter(),
                                 language=self.language)


class DeepgramASR:
    """Deepgram live transcription (interim results + endpointing). Message format per Deepgram's
    /v1/listen websocket API; verify against the current docs before production use."""
    name = "deepgram"

    def __init__(self, *, language: str = "en-IN", model: str = "nova-2", endpointing_ms: int = 300,
                 fmt: AudioFormat = CALLER_FORMAT, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("DEEPGRAM_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("DEEPGRAM_API_KEY not set")
        try:
            import websockets  # noqa: F401
        except ImportError as e:
            raise RuntimeError("websockets is not installed (pip install websockets)") from e
        self.url = (f"wss://api.deepgram.com/v1/listen?encoding=linear16&sample_rate={fmt.sample_rate}"
                    f"&channels={fmt.channels}&language={language}&model={model}&interim_results=true"
                    f"&endpointing={endpointing_ms}&smart_format=true")

    async def stream(self, frames: AsyncIterator[bytes]) -> AsyncIterator[Transcript]:
        import websockets
        async with websockets.connect(self.url, extra_headers={"Authorization": f"Token {self.api_key}"}) as ws:
            async def sender():
                async for f in frames:
                    await ws.send(f)
                await ws.send(json.dumps({"type": "CloseStream"}))
            task = asyncio.create_task(sender())
            done: list[str] = []        # is_final segments of the current utterance
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    alts = (msg.get("channel") or {}).get("alternatives") or []
                    text = (alts[0].get("transcript") or "").strip() if alts else ""
                    if msg.get("is_final") and text:
                        done.append(text)
                    if msg.get("speech_final") and done:
                        yield Transcript(" ".join(done), True, speech_end_at=time.perf_counter(),
                                         confidence=alts[0].get("confidence") if alts else None)
                        done = []
                    elif text and not msg.get("is_final"):
                        yield Transcript(" ".join(done + [text]), False)
            finally:
                task.cancel()


def make_asr(kind: str = "auto", **kw):
    """auto: Deepgram if a key is set, else faster-whisper if installed, else raise."""
    if kind in ("deepgram", "auto") and (kind == "deepgram" or os.environ.get("DEEPGRAM_API_KEY")):
        return DeepgramASR(**kw)
    if kind in ("faster-whisper", "auto"):
        return FasterWhisperASR(**kw)
    raise ValueError(f"unknown ASR kind {kind!r}")
