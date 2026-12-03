"""Voice-agent call session (ENG-080): one live caller talking to the AI RJ.

    caller PCM --> ASR (partials / finals) --> [consent gate] --> live moderation (caller)
       --> streaming LLM --> sentence chunker --> live moderation (each RJ chunk)
       --> streaming TTS --> sink (caller hears it)  +  air sink (delay line) when allowed

Turn-taking: a final transcript ends the caller's turn and starts a reply. Barge-in: a partial
transcript while the RJ is speaking cancels the reply (LLM + TTS) and flushes the caller sink.
Air gating (ENG-088): nothing - neither the caller's audio nor the RJ's answers - is written to the
air sink unless consent was granted and stored (or `require_consent=False` with no consent flow).

Vendor-neutral by design: ASR / LLM / TTS / sinks are small protocols (see asr.py, llm_stream.py,
tts_stream.py). `livekit_agent.py` shows how the same pieces map onto a LiveKit room.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator

from .asr import Transcript
from .audio import CALLER_FORMAT, AudioFormat, resample_mono, write_wav
from .chunker import SentenceChunker
from .consent import ConsentFlow
from .llm_stream import caller_system
from .moderation import LiveModerator

log = logging.getLogger("realtime.session")
_END = object()


@dataclass
class SessionConfig:
    persona: str = "RJ Nila"
    station: str = "the station"
    language: str = "English"
    system_prompt: str | None = None            # default: llm_stream.caller_system(persona, station, language)
    max_history_messages: int = 12
    barge_in: bool = True
    barge_in_min_chars: int = 4                 # ignore "mm"/noise partials
    rj_unsafe_policy: str = "skip"              # skip the unsafe sentence | "abort" the whole reply
    deflection_text: str = "Let's keep it friendly on air. Thanks so much for calling!"
    escalation_text: str = "Thank you for telling me. Someone from our team will reach out to you off air."
    error_text: str = "Sorry, the line is a little crackly. Let's get back to the music!"
    require_consent: bool = True                # with no consent flow and True -> nothing airs
    air_caller_audio: bool = True
    caller_fmt: AudioFormat = CALLER_FORMAT
    consent_dir: Path | None = None             # where consent answers are saved as WAV (audio_ref)
    wait_for_reply: bool = False                # simulation/tests: finish each reply before the next turn


class CallSession:
    def __init__(self, asr, llm, tts, sink, *, moderator: LiveModerator | None = None, latency=None,
                 consent: ConsentFlow | None = None, air_sink=None, store=None, caller_id: str = "caller",
                 config: SessionConfig | None = None, chunker_factory=SentenceChunker):
        self.asr, self.llm, self.tts, self.sink = asr, llm, tts, sink
        self.cfg = config or SessionConfig()
        self.moderator = moderator or LiveModerator(store=store)
        self.latency, self.consent, self.air_sink, self.store = latency, consent, air_sink, store
        self.caller_id, self.chunker_factory = caller_id, chunker_factory
        self.system = self.cfg.system_prompt or caller_system(self.cfg.persona, self.cfg.station, self.cfg.language)
        self.history: list[dict] = []
        self.events: list[dict] = []
        self.spoken: list[str] = []           # RJ chunks actually sent to TTS
        self.blocked: list[str] = []          # RJ chunks dropped by moderation
        self.ended = False
        self._turns = 0
        self._reply: asyncio.Task | None = None
        self._consent_audio = bytearray()

    # ---- air gating -------------------------------------------------------- #

    @property
    def on_air(self) -> bool:
        if self.air_sink is None:
            return False
        if self.consent is not None:
            return self.consent.granted
        return not self.cfg.require_consent

    @property
    def speaking(self) -> bool:
        return self._reply is not None and not self._reply.done()

    def _event(self, kind: str, **kw) -> None:
        self.events.append({"t": time.time(), "type": kind, **kw})

    def _mark(self, turn: str | None, ev: str, t: float | None = None) -> None:
        if turn is not None and self.latency is not None:
            self.latency.mark(turn, ev, t)

    def _emit(self, pcm: bytes, turn: str | None) -> None:
        self._mark(turn, "playout")
        self.sink.write(pcm)
        if self.on_air:
            self.air_sink.write(pcm)

    async def _tee(self, frames: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """Caller audio passes through to ASR; recorded during the consent question; aired once allowed."""
        air_fmt = getattr(self.air_sink, "fmt", None)
        async for f in frames:
            if self.consent is not None and self.consent.state == ConsentFlow.AWAITING:
                self._consent_audio += f
            if self.on_air and self.cfg.air_caller_audio:
                self.air_sink.write(resample_mono(f, self.cfg.caller_fmt, air_fmt) if air_fmt else f)
            yield f

    # ---- main loop --------------------------------------------------------- #

    async def run(self, frames: AsyncIterator[bytes]) -> None:
        self._event("call_start", caller=self.caller_id)
        if self.consent is not None:
            await self.say(self.consent.start())
        async for t in self.asr.stream(self._tee(frames)):
            await self.on_transcript(t)
            if self.ended and not self.speaking:
                break
        if self._reply is not None:
            try:
                await self._reply
            except asyncio.CancelledError:
                pass
        self._event("call_end", caller=self.caller_id)

    async def on_transcript(self, t: Transcript) -> None:
        text = t.text.strip()
        if not t.is_final:
            if self.cfg.barge_in and self.speaking and len(text) >= self.cfg.barge_in_min_chars:
                await self.barge_in(text)
            return
        if not text or self.ended:
            return
        self._event("caller_final", text=text)
        if self.consent is not None and self.consent.state == ConsentFlow.AWAITING:
            line = self.consent.on_answer(text, self._save_consent_audio())
            if self.consent.done:
                self._event("consent", granted=self.consent.granted)
                self.ended = not self.consent.granted
            await self._start(self.say(line))
            return
        self._turns += 1
        turn = f"turn{self._turns}"
        now = time.perf_counter()
        self._mark(turn, "speech_end", t.speech_end_at if t.speech_end_at is not None else now)
        self._mark(turn, "asr_final", now)
        await self._start(self._respond(text, turn))

    async def _start(self, coro) -> None:
        if self.speaking:
            await self.barge_in(None)
        self._reply = asyncio.create_task(coro)
        if self.cfg.wait_for_reply:
            try:
                await self._reply
            except asyncio.CancelledError:
                pass

    async def barge_in(self, partial: str | None) -> None:
        """Caller started talking (partial) or a new turn arrived: stop the RJ immediately."""
        if self._reply is not None and not self._reply.done():
            self._reply.cancel()
            try:
                await self._reply
            except asyncio.CancelledError:
                pass
        if hasattr(self.sink, "flush"):
            self.sink.flush()
        self._event("barge_in", partial=partial)

    def _save_consent_audio(self) -> str | None:
        if self.cfg.consent_dir is None or not self._consent_audio:
            return None
        stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", self.caller_id)[:40]
        path = Path(self.cfg.consent_dir) / f"consent_{safe}_{stamp}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_wav(path, bytes(self._consent_audio), self.cfg.caller_fmt)
        self._consent_audio.clear()
        return str(path)

    # ---- speaking ---------------------------------------------------------- #

    async def say(self, text: str, turn: str | None = None) -> None:
        """Speak a fixed, trusted line (consent prompt, deflection) - no LLM, no moderation."""
        chunker = self.chunker_factory()
        for chunk in chunker.feed(text) + chunker.flush():
            await self._tts(chunk, turn)

    async def _tts(self, chunk: str, turn: str | None) -> None:
        self.spoken.append(chunk)
        async for pcm in self.tts.stream(chunk):
            self._mark(turn, "tts_first_audio")
            self._emit(pcm, turn)

    async def _speak_chunk(self, chunk: str, turn: str) -> str:
        """Moderate then speak one chunk. Returns "spoken", "skipped" or "abort"."""
        self._mark(turn, "first_chunk")
        v = self.moderator.check_rj(chunk)
        if not v.ok:
            self.blocked.append(chunk)
            self._event("rj_chunk_blocked", text=chunk, reasons=v.reasons)
            log.warning("RJ chunk blocked (%s): %r", "; ".join(v.reasons), chunk)
            return "abort" if self.cfg.rj_unsafe_policy == "abort" else "skipped"
        await self._tts(chunk, turn)
        return "spoken"

    async def _respond(self, user_text: str, turn: str) -> None:
        v = self.moderator.check_caller(user_text)
        if not v.ok:
            self._event("caller_blocked", text=user_text, reasons=v.reasons, escalation=v.escalation)
            if v.escalation and self.store is not None and hasattr(self.store, "add_escalation"):
                try:
                    self.store.add_escalation(v.escalation, user_text, source="live_call", ref_id=None)
                except Exception as e:
                    log.error("could not store escalation: %s", e)
            await self.say(self.cfg.escalation_text if v.escalation else self.cfg.deflection_text, turn)
            return
        self.history.append({"role": "user", "content": user_text})
        messages = self.history[-self.cfg.max_history_messages:]
        if messages[0]["role"] != "user":
            messages = messages[1:]
        q: asyncio.Queue = asyncio.Queue()
        said: list[str] = []

        async def produce():
            chunker = self.chunker_factory()
            try:
                async for tok in self.llm.stream(messages, self.system):
                    self._mark(turn, "llm_first_token")
                    for c in chunker.feed(tok):
                        await q.put(c)
                for c in chunker.flush():
                    await q.put(c)
            finally:
                q.put_nowait(_END)

        producer = asyncio.create_task(produce())
        try:
            aborted = False
            while (chunk := await q.get()) is not _END:
                result = await self._speak_chunk(chunk, turn)
                if result == "spoken":
                    said.append(chunk)
                elif result == "abort":
                    aborted = True
                    break
            if aborted:
                producer.cancel()
            else:
                await producer                       # re-raises an LLM error
        except asyncio.CancelledError:
            producer.cancel()
            raise
        except Exception as e:
            log.error("live reply failed: %s", e)
            self._event("reply_error", error=str(e))
            if not said:
                await self.say(self.cfg.error_text, turn)
        finally:
            if not producer.done():
                producer.cancel()
            if said:
                self.history.append({"role": "assistant", "content": " ".join(said)})
