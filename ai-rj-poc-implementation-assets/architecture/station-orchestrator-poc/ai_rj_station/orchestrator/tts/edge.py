"""Microsoft Edge neural voices via edge-tts (free, needs internet, no custom SSML).

Prosody is passed as Communicate(rate="+8%", pitch="+12Hz", volume="+0%") strings (see tts/prosody.py
for the semitone -> Hz mapping); pauses are real silences inserted between per-sentence renders.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from tts import prosody
from tts.base import EDGE_DEFAULT_VOICES, TTSEngine, TTSUnavailable, VoiceProfile, to_wav

log = logging.getLogger("tts.edge")


class EdgeEngine(TTSEngine):
    name = "edge"

    def __init__(self, timeout: float = 25.0):
        self.timeout = timeout

    def available(self) -> bool:
        try:
            import edge_tts  # noqa: F401
            return True
        except ImportError:
            return False

    def default_voice(self, language: str) -> str:
        return EDGE_DEFAULT_VOICES.get(language, EDGE_DEFAULT_VOICES["en-IN"])

    def _one(self, text: str, profile: VoiceProfile, out_wav: Path) -> Path:
        import edge_tts
        mp3 = out_wav.with_suffix(".mp3")
        comm = edge_tts.Communicate(text, self.voice_for(profile), rate=prosody.edge_rate(profile.rate),
                                    pitch=prosody.edge_pitch(profile.pitch_st),
                                    volume=prosody.edge_volume(profile.volume_db))

        async def go():
            await asyncio.wait_for(comm.save(str(mp3)), timeout=self.timeout)
        try:
            asyncio.run(go())
            if not mp3.exists() or mp3.stat().st_size == 0:
                raise TTSUnavailable("edge-tts returned no audio")
            return to_wav(mp3, out_wav)
        except TTSUnavailable:
            raise
        except Exception as e:  # network down, 4xx/5xx, timeout
            raise TTSUnavailable(f"edge-tts failed: {type(e).__name__}: {e}") from e
        finally:
            mp3.unlink(missing_ok=True)

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        return self.synth_pieces(text, Path(out_wav), pauses_after_ms, lambda s, p: self._one(s, profile, p))
