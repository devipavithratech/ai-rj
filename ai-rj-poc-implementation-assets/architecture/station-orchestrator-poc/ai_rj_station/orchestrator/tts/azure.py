"""Azure AI Speech via REST with full SSML (express-as styles, <phoneme>, <break>). Optional.

Needs AZURE_SPEECH_KEY and AZURE_SPEECH_REGION (or *_FILE secrets). Timeouts and HTTP errors raise
TTSUnavailable so the router fails over. Custom Neural Voice profiles (custom=True) need a consent_id.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

from paths import secret
from tts.base import EDGE_DEFAULT_VOICES, TTSEngine, TTSUnavailable
from tts.ssml import build_ssml

OUTPUT_FORMAT = "riff-44100hz-16bit-mono-pcm"


class AzureEngine(TTSEngine):
    name = "azure"
    supports_ssml = True

    def __init__(self, key: str | None = None, region: str | None = None, timeout: float = 20.0):
        self.key = key if key is not None else secret("AZURE_SPEECH_KEY")
        self.region = region if region is not None else secret("AZURE_SPEECH_REGION")
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.key and self.region)

    def default_voice(self, language: str) -> str:
        return EDGE_DEFAULT_VOICES.get(language, EDGE_DEFAULT_VOICES["en-IN"])  # same neural voice names

    def request(self, ssml: str) -> bytes:
        req = urllib.request.Request(
            f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1", data=ssml.encode("utf-8"),
            headers={"Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/ssml+xml",
                     "X-Microsoft-OutputFormat": OUTPUT_FORMAT, "User-Agent": "ai-rj-station"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TTSUnavailable(f"azure tts failed: {e}") from e

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        if not self.available():
            raise TTSUnavailable("AZURE_SPEECH_KEY / AZURE_SPEECH_REGION not set")
        if profile.custom:
            profile.require_consent()
        from dataclasses import replace
        prof = replace(profile, voice=self.voice_for(profile))
        # The router already applied emotion presets + jitter to `profile`: render it literally.
        ssml = build_ssml(text, prof, pauses_after_ms=pauses_after_ms or [], jitter=False)
        audio = self.request(ssml)
        if len(audio) < 100:
            raise TTSUnavailable("azure returned no audio")
        Path(out_wav).write_bytes(audio)
        return Path(out_wav)
