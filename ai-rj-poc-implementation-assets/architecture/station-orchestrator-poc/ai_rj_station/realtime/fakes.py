"""Deterministic fakes for the real-time pipeline: used by tests and by the latency simulation
(`python -m realtime.latency`). They sleep for configurable stage delays, so the latency
report reflects the simulated budget, not any real vendor."""
from __future__ import annotations

import asyncio
import time
from typing import AsyncIterator

from .asr import Transcript
from .audio import CALLER_FORMAT, TTS_FORMAT, AudioFormat, tone

_ident = lambda x: x


async def caller_frames(n: int, *, frame_ms: float = 20, fmt: AudioFormat = CALLER_FORMAT,
                        realtime: bool = False) -> AsyncIterator[bytes]:
    """n frames of a quiet 300 Hz tone standing in for a caller's voice."""
    frame = tone(300, frame_ms / 1000, fmt, amp=0.1)
    for _ in range(n):
        if realtime:
            await asyncio.sleep(frame_ms / 1000)
        else:
            await asyncio.sleep(0)
        yield frame


class FakeASR:
    """script: list of (at_frame, text) or (at_frame, text, is_final). When the caller audio reaches
    `at_frame`, waits `asr_delay_s` and emits the transcript (finals carry speech_end_at)."""
    name = "fake-asr"

    def __init__(self, script, asr_delay_s: float = 0.0, jitter_fn=_ident):
        self.script = sorted((tuple(s) + (True,))[:3] for s in script)
        self.asr_delay_s, self.jitter_fn = asr_delay_s, jitter_fn
        self.frames_seen = 0

    async def stream(self, frames: AsyncIterator[bytes]) -> AsyncIterator[Transcript]:
        pending = list(self.script)
        async for _ in frames:
            self.frames_seen += 1
            while pending and pending[0][0] <= self.frames_seen:
                _, text, final = pending.pop(0)
                speech_end = time.perf_counter()
                if self.asr_delay_s:
                    await asyncio.sleep(self.jitter_fn(self.asr_delay_s))
                yield Transcript(text, final, speech_end_at=speech_end if final else None)
        for _, text, final in pending:                    # audio ended early: flush the rest
            yield Transcript(text, final, speech_end_at=time.perf_counter() if final else None)


class FakeStreamingLLM:
    """Streams `reply` (str, or fn(user_text) -> str) word by word after `ttft_s`."""
    name = "fake-llm"

    def __init__(self, reply=None, *, ttft_s: float = 0.0, token_delay_s: float = 0.0, jitter_fn=_ident,
                 fail: Exception | None = None):
        self.reply = reply or "Lovely to hear from you! Thanks for calling the show. More music is coming up."
        self.ttft_s, self.token_delay_s, self.jitter_fn, self.fail = ttft_s, token_delay_s, jitter_fn, fail
        self.calls: list[tuple[list[dict], str]] = []

    async def stream(self, messages: list[dict], system: str) -> AsyncIterator[str]:
        self.calls.append((list(messages), system))
        if self.fail:
            raise self.fail
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        text = self.reply(user) if callable(self.reply) else self.reply
        if self.ttft_s:
            await asyncio.sleep(self.jitter_fn(self.ttft_s))
        for i, w in enumerate(text.split(" ")):
            if i and self.token_delay_s:
                await asyncio.sleep(self.jitter_fn(self.token_delay_s))
            else:
                await asyncio.sleep(0)
            yield w if i == 0 else " " + w


class FakeStreamingTTS:
    """`first_audio_s` before the first frame, then `ms_per_char` of PCM per character in 20 ms frames."""
    name = "fake-tts"

    def __init__(self, *, first_audio_s: float = 0.0, ms_per_char: float = 60, fmt: AudioFormat = TTS_FORMAT,
                 frame_delay_s: float = 0.0, jitter_fn=_ident):
        self.first_audio_s, self.ms_per_char, self.fmt = first_audio_s, ms_per_char, fmt
        self.frame_delay_s, self.jitter_fn = frame_delay_s, jitter_fn
        self.texts: list[str] = []

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        self.texts.append(text)
        if self.first_audio_s:
            await asyncio.sleep(self.jitter_fn(self.first_audio_s))
        frame = self.fmt.frame_bytes(20)
        total = self.fmt.frame_bytes(len(text) * self.ms_per_char)
        sent = 0
        while sent < total:
            yield b"\x01\x00" * (frame // 2)
            sent += frame
            await asyncio.sleep(self.frame_delay_s)


class ListSink:
    """Collects PCM; `flush()` (barge-in) is counted."""

    def __init__(self):
        self.frames: list[bytes] = []
        self.flushes = 0
        self.first_write_at: float | None = None

    def write(self, pcm: bytes) -> None:
        if self.first_write_at is None:
            self.first_write_at = time.perf_counter()
        self.frames.append(pcm)

    def flush(self) -> None:
        self.flushes += 1

    @property
    def nbytes(self) -> int:
        return sum(len(f) for f in self.frames)


class MemoryStore:
    """Duck-typed subset of models.store.Store used by the realtime package."""

    def __init__(self, fail_consent: bool = False):
        self.consents, self.moderation, self.escalations, self.audits = [], [], [], []
        self.fail_consent = fail_consent

    def add_consent(self, subject, scope, *, document_ref, granted_by, expires=None):
        if self.fail_consent:
            raise RuntimeError("db down")
        self.consents.append(dict(subject=subject, scope=scope, document_ref=document_ref, granted_by=granted_by,
                                  expires=expires))
        return len(self.consents)

    def log_moderation(self, target_type, target_id, *, flagged, categories, provider, text=None):
        self.moderation.append(dict(target_type=target_type, flagged=flagged, categories=categories,
                                    provider=provider, text=text))

    def add_escalation(self, category, text, *, source, ref_id=None):
        self.escalations.append(dict(category=category, text=text, source=source))
        return len(self.escalations)

    def audit(self, actor, action, details):
        self.audits.append((actor, action, details))
