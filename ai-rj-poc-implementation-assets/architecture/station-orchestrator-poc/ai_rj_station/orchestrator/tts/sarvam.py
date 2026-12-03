"""Sarvam AI Bulbul TTS (optional; Indian-language stock voices). Needs SARVAM_API_KEY (or SARVAM_API_KEY_FILE).

API (checked against docs.sarvam.ai, Dec 2026):
  POST https://api.sarvam.ai/text-to-speech, header `api-subscription-key`, JSON body
  {text (1-2500 chars), language_code (e.g. ta-IN), model (bulbul:v3 default | bulbul:v4-flash),
   speaker (lowercase, model-specific), pace 0.5-2.0, pitch -0.5..0.5, loudness 0.1-2.5,
   speech_sample_rate (REST: 8000..48000 incl. 44100), output_audio_codec (wav default)}
  -> 200 {"request_id": ..., "audios": ["<base64 wav>", ...]}
Bulbul does not take SSML, so pauses are rendered as real silences between calls.

Env:
  SARVAM_API_KEY / SARVAM_API_KEY_FILE   subscription key (required; never logged)
  SARVAM_MODEL           default bulbul:v3 (API default; bulbul:v4-flash is the docs' pick for new integrations)
  SARVAM_VOICE           speaker when the profile is not a sarvam profile (default: ishita on v3,
                         gokul_ta_narration on v4-flash; both shown with Tamil samples in the Voices guide)
  SARVAM_API_URL         default https://api.sarvam.ai/text-to-speech
  SARVAM_LANGUAGE_FIELD  default language_code (older API versions used target_language_code)
  SARVAM_MAX_CHARS       default 2500 (documented REST limit per request)
  SARVAM_SAMPLE_RATE     default 44100 (requested rate; the reply is resampled to 44.1 kHz anyway)
  SARVAM_TIMEOUT         default 30 seconds
  SARVAM_PREPROCESS      default 1 (enable_preprocessing: normalises numbers / English words in Indic text)
"""
from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np

from paths import secret
from tts.base import (SR, TTSEngine, TTSUnavailable, group_pieces, join_with_pauses, pieces_with_pauses,
                      split_sentences, write_wav)

API = "https://api.sarvam.ai/text-to-speech"
DEFAULT_MODEL = "bulbul:v3"
DEFAULT_VOICES = {"bulbul:v3": "ishita", "bulbul:v4-flash": "gokul_ta_narration"}
SUPPORTED_LANGUAGES = {"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}
MAX_CHARS = 2500
PACE_RANGE = (0.5, 2.0)
PITCH_RANGE = (-0.5, 0.5)
LOUDNESS_RANGE = (0.1, 2.5)
# Not verified: the docs give pitch's range but not its unit, so semitones are mapped linearly
# (12 st -> the full +0.5) as a heuristic.
PITCH_PER_SEMITONE = 0.5 / 12

_CLAUSE = re.compile(r"(?<=[,;:])\s+")


def _clamp(x: float, lo_hi: tuple[float, float]) -> float:
    return max(lo_hi[0], min(lo_hi[1], float(x)))


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    try:
        from audio.analysis import _resample as rs      # the orchestrator's numpy linear resampler
        return rs(x, src, dst)
    except ImportError:
        if src == dst or len(x) == 0:
            return x.astype(np.float32)
        n = int(round(len(x) * dst / src))
        return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def split_text(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """Pack sentences into chunks of at most max_chars. A longer sentence is cut at clause marks, then
    at spaces, then hard."""
    parts: list[str] = []
    for sent in split_sentences(text) or [text.strip()]:
        if len(sent) <= max_chars:
            parts.append(sent)
            continue
        for clause in _CLAUSE.split(sent):
            while len(clause) > max_chars:
                cut = clause.rfind(" ", 0, max_chars + 1)
                cut = cut if cut > 0 else max_chars
                parts.append(clause[:cut].strip())
                clause = clause[cut:].strip()
            if clause:
                parts.append(clause)
    out: list[str] = []
    for p in parts:
        if out and len(out[-1]) + 1 + len(p) <= max_chars:
            out[-1] += " " + p
        else:
            out.append(p)
    return [p for p in out if p]


def decode_wav(data: bytes) -> np.ndarray:
    """Base64-decoded WAV bytes -> mono float32 at SR (44.1 kHz)."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            ch, width, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise TTSUnavailable(f"sarvam returned audio that is not a WAV: {e}") from e
    if width == 2:
        x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768
    elif width == 4:
        x = np.frombuffer(raw[: len(raw) // 4 * 4], dtype=np.int32).astype(np.float32) / 2147483648
    elif width == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    else:
        raise TTSUnavailable(f"sarvam returned unsupported sample width {width}")
    if ch > 1:
        x = x[: len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
    return _resample(x, sr, SR)


class SarvamEngine(TTSEngine):
    name = "sarvam"
    supports_ssml = False

    def __init__(self, key: str | None = None, model: str | None = None, timeout: float | None = None):
        self.key = key if key is not None else secret("SARVAM_API_KEY")
        self.model = model or os.environ.get("SARVAM_MODEL", DEFAULT_MODEL)
        self.timeout = timeout if timeout is not None else float(os.environ.get("SARVAM_TIMEOUT", "30"))
        self.url = os.environ.get("SARVAM_API_URL", API)
        self.language_field = os.environ.get("SARVAM_LANGUAGE_FIELD", "language_code")
        self.max_chars = max(1, min(MAX_CHARS, int(os.environ.get("SARVAM_MAX_CHARS", MAX_CHARS))))
        self.sample_rate = int(os.environ.get("SARVAM_SAMPLE_RATE", SR))
        self.preprocess = os.environ.get("SARVAM_PREPROCESS", "1").lower() not in ("0", "false", "no")

    def available(self) -> bool:
        return bool(self.key)

    def default_voice(self, language: str) -> str:
        return os.environ.get("SARVAM_VOICE") or DEFAULT_VOICES.get(self.model, DEFAULT_VOICES[DEFAULT_MODEL])

    def voice_for(self, profile) -> str:
        voice = profile.voice if profile.provider == self.name and profile.voice else self.default_voice(profile.language)
        return voice.lower()                 # speaker ids are case-sensitive lowercase

    @staticmethod
    def language_for(profile) -> str:
        lang = profile.language or "ta-IN"
        if lang not in SUPPORTED_LANGUAGES:
            raise TTSUnavailable(f"sarvam does not speak {lang!r}")
        return lang

    def body(self, text: str, profile) -> dict:
        return {"text": text, self.language_field: self.language_for(profile), "model": self.model,
                "speaker": self.voice_for(profile),
                "pace": round(_clamp(profile.rate or 1.0, PACE_RANGE), 3),
                "pitch": round(_clamp((profile.pitch_st or 0.0) * PITCH_PER_SEMITONE, PITCH_RANGE), 3),
                "loudness": round(_clamp(10 ** ((profile.volume_db or 0.0) / 20), LOUDNESS_RANGE), 3),
                "speech_sample_rate": self.sample_rate, "output_audio_codec": "wav",
                "enable_preprocessing": self.preprocess}

    def request(self, text: str, profile) -> np.ndarray:
        req = urllib.request.Request(self.url, data=json.dumps(self.body(text, profile)).encode("utf-8"),
                                     headers={"api-subscription-key": self.key, "Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                status = getattr(r, "status", 200)
                payload = r.read()
        except urllib.error.HTTPError as e:
            raise TTSUnavailable(f"sarvam HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TTSUnavailable(f"sarvam failed: {e}") from e
        if not 200 <= int(status) < 300:
            raise TTSUnavailable(f"sarvam HTTP {status}")
        try:
            audios = json.loads(payload)["audios"]
            chunks = [decode_wav(base64.b64decode(a)) for a in audios if a]
        except (ValueError, KeyError, TypeError, binascii.Error) as e:
            raise TTSUnavailable(f"sarvam returned an unexpected response: {type(e).__name__}") from e
        if not chunks or not sum(len(c) for c in chunks):
            raise TTSUnavailable("sarvam returned no audio")
        return np.concatenate(chunks)

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        profile.require_consent()
        if not self.available():
            raise TTSUnavailable("SARVAM_API_KEY not set")
        out_wav = Path(out_wav)
        pieces = []
        try:
            for i, (sent, pause) in enumerate(group_pieces(pieces_with_pauses(text, pauses_after_ms),
                                                                self.max_chars)):
                audio = [self.request(chunk, profile) for chunk in split_text(sent, self.max_chars)]
                if not audio:
                    continue
                wav = write_wav(out_wav.with_name(f"{out_wav.stem}_p{i}.wav"), np.concatenate(audio))
                pieces.append((wav, pause))
            if not pieces:
                raise TTSUnavailable("nothing to say")
            join_with_pauses(pieces, out_wav)
        finally:
            for p, _ in pieces:
                if p != out_wav:
                    p.unlink(missing_ok=True)
        return out_wav
