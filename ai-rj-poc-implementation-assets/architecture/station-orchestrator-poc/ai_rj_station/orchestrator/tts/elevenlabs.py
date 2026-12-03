"""ElevenLabs (optional; custom / designed voices). Needs ELEVENLABS_API_KEY.

Voice rights (ENG-112): a profile marked custom=True (a cloned or bespoke voice) is REFUSED unless it
carries a consent_id pointing at a signed consent record. Stock library voices need no consent_id.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from paths import secret
from tts.base import TTSEngine, TTSUnavailable, join_with_pauses, pieces_with_pauses, write_wav

API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_44100"
EMOTION_STABILITY = {"excited": 0.30, "playful": 0.35, "warm": 0.50, "calm": 0.70}


class ElevenLabsEngine(TTSEngine):
    name = "elevenlabs"

    def __init__(self, key: str | None = None, model_id: str = "eleven_multilingual_v2", timeout: float = 30.0):
        self.key = key if key is not None else secret("ELEVENLABS_API_KEY")
        self.model_id, self.timeout = model_id, timeout

    def available(self) -> bool:
        return bool(self.key)

    def voice_for(self, profile) -> str:
        if profile.provider != self.name:
            raise TTSUnavailable("elevenlabs has no stock mapping for other vendors' voices")
        return profile.voice

    def request(self, text: str, voice: str, emotion: str | None) -> bytes:
        body = {"text": text, "model_id": self.model_id,
                "voice_settings": {"stability": EMOTION_STABILITY.get(emotion or "", 0.5), "similarity_boost": 0.75}}
        req = urllib.request.Request(API.format(voice=voice), data=json.dumps(body).encode(),
                                     headers={"xi-api-key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TTSUnavailable(f"elevenlabs failed: {e}") from e

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        profile.require_consent()          # before any network call
        if not self.available():
            raise TTSUnavailable("ELEVENLABS_API_KEY not set")
        import numpy as np
        out_wav = Path(out_wav)
        pieces = []
        for i, (sent, pause) in enumerate(pieces_with_pauses(text, pauses_after_ms)):
            pcm = self.request(sent, self.voice_for(profile), emotion)     # raw s16le mono 44.1 kHz
            wav = write_wav(out_wav.with_name(f"{out_wav.stem}_p{i}.wav"),
                            np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768)
            pieces.append((wav, pause))
        join_with_pauses(pieces, out_wav)
        for p, _ in pieces:
            p.unlink(missing_ok=True)
        return out_wav
