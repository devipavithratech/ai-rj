"""OPTIONAL LiveKit Agents worker for WebRTC / SIP callers (ENG-080, ENG-086).

STATUS: scaffolding, NOT run in this repository (no LiveKit server, no vendor keys in CI). Written
against the livekit-agents 1.x API (AgentSession / Agent / tts_node / on_user_turn_completed);
pin the version you test with and adjust if the API moved.

It reuses this package's vendor-neutral pieces where LiveKit lets us hook in:
  * SentenceChunker + LiveModerator on every RJ sentence before TTS   (Agent.tts_node override)
  * LiveModerator on every caller turn before the LLM answers         (on_user_turn_completed)
  * ConsentFlow before the caller is put on air                        (first turns of the call)
VAD (Silero), turn-taking and barge-in are LiveKit's (AgentSession handles interruptions).

Run (see realtime/README.md):
  pip install "livekit-agents[silero,deepgram,anthropic]~=1.0"   (+ a TTS plugin, e.g. azure / elevenlabs)
  export LIVEKIT_URL=wss://... LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=... DEEPGRAM_API_KEY=... ANTHROPIC_API_KEY=your_anthropic_api_key_here...
  python -m realtime.livekit_agent dev        # from <POC>
"""
from __future__ import annotations

import logging
import os
import sys

from .chunker import SentenceChunker
from .consent import ConsentFlow
from .llm_stream import caller_system
from .moderation import LiveModerator

log = logging.getLogger("realtime.livekit")

try:
    from livekit.agents import Agent, AgentSession, JobContext, WorkerOptions, cli
    from livekit.plugins import anthropic as lk_anthropic
    from livekit.plugins import deepgram, silero
    LIVEKIT_AVAILABLE = True
except ImportError:                                     # optional dependency
    LIVEKIT_AVAILABLE = False


def _make_tts():
    kind = os.environ.get("RJ_LIVEKIT_TTS", "azure")
    if kind == "azure":
        from livekit.plugins import azure
        return azure.TTS(voice=os.environ.get("TTS_VOICE", "en-IN-NeerjaNeural"))
    if kind == "elevenlabs":
        from livekit.plugins import elevenlabs
        return elevenlabs.TTS(voice_id=os.environ["ELEVENLABS_VOICE_ID"])
    raise RuntimeError(f"unsupported RJ_LIVEKIT_TTS={kind!r}")


if LIVEKIT_AVAILABLE:
    class RJCallAgent(Agent):
        def __init__(self, caller_id: str, language: str = "en"):
            super().__init__(instructions=caller_system(os.environ.get("RJ_PERSONA", "RJ Nila"),
                                                        os.environ.get("STATION_NAME", "the station"),
                                                        os.environ.get("RJ_LANGUAGE", "English")))
            self.moderator = LiveModerator(lang=language)
            self.consent = ConsentFlow(caller_id, language=language)   # pass a Store to persist consent

        async def on_enter(self):
            await self.session.say(self.consent.start(), allow_interruptions=False)

        async def on_user_turn_completed(self, turn_ctx, new_message):
            from livekit.agents import StopResponse
            text = new_message.text_content or ""
            if not self.consent.done:
                # NOTE: audio_ref must point at the recorded answer (LiveKit egress / track recorder);
                # without a store, ConsentFlow grants on the transcript alone - wire a Store before going live.
                await self.session.say(self.consent.on_answer(text, audio_ref=None))
                raise StopResponse()
            verdict = self.moderator.check_caller(text)
            if not verdict.ok:
                await self.session.say("Let's keep it friendly on air. Thanks for calling!")
                raise StopResponse()

        async def tts_node(self, text, model_settings):
            async def moderated():
                chunker = SentenceChunker()
                async for delta in text:
                    for chunk in chunker.feed(delta):
                        if self.moderator.check_rj(chunk).ok:
                            yield chunk + " "
                for chunk in chunker.flush():
                    if self.moderator.check_rj(chunk).ok:
                        yield chunk
            return Agent.default.tts_node(self, moderated(), model_settings)

    async def entrypoint(ctx: "JobContext"):
        await ctx.connect()
        session = AgentSession(
            vad=silero.VAD.load(),
            stt=deepgram.STT(model=os.environ.get("RJ_ASR_MODEL", "nova-2"),
                             language=os.environ.get("RJ_ASR_LANGUAGE", "en-IN")),
            llm=lk_anthropic.LLM(model=os.environ.get("RJ_REALTIME_MODEL", "claude-haiku-4-5")),
            tts=_make_tts(),
        )
        caller = next(iter(ctx.room.remote_participants), "caller")
        await session.start(room=ctx.room, agent=RJCallAgent(str(caller)))


def main() -> int:
    if not LIVEKIT_AVAILABLE:
        print("livekit-agents is not installed. Install with:\n"
              '  pip install "livekit-agents[silero,deepgram,anthropic,azure]~=1.0"\n'
              "then set LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET and run:\n"
              "  python -m realtime.livekit_agent dev\n"
              "See realtime/README.md. The vendor-neutral pipeline (realtime.session.CallSession) runs without it.",
              file=sys.stderr)
        return 2
    # agent_name must match room_config.agents[].agentName in sip/livekit_dispatch_rule.json
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, agent_name=os.environ.get("RJ_AGENT_NAME", "ai-rj-caller")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
