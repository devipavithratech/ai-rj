"""espeak-ng: robotic but fully offline last-resort engine."""
from __future__ import annotations

import shutil
from pathlib import Path

import rj_poc as rj
from tts.base import TTSEngine, TTSUnavailable, to_wav


class EspeakEngine(TTSEngine):
    name = "espeak"

    def __init__(self, binary: str = "espeak-ng", base_wpm: int = 160):
        self.binary, self.base_wpm = binary, base_wpm

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def default_voice(self, language: str) -> str:
        return f"{(language or 'en').split('-')[0].lower()}+f3"

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        if not self.available():
            raise TTSUnavailable(f"{self.binary} not installed")
        wpm = int(self.base_wpm * profile.rate)
        pitch = int(min(99, max(0, 50 + profile.pitch_st * 4)))   # espeak pitch 0..99, 50 = default

        def one(sentence: str, wav: Path) -> Path:
            tmp = wav.with_name(wav.stem + "_es.wav")
            try:
                rj.sh([self.binary, "-v", self.voice_for(profile), "-s", wpm, "-p", pitch, "-w", tmp, sentence])
                return to_wav(tmp, wav)
            except Exception as e:
                raise TTSUnavailable(f"espeak-ng failed: {e}") from e
            finally:
                tmp.unlink(missing_ok=True)
        return self.synth_pieces(text, Path(out_wav), pauses_after_ms, one)
