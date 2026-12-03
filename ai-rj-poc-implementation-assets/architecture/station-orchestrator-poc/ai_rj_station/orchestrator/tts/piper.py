"""Piper: self-hosted neural TTS on CPU/GPU (ENG-104). `piper` CLI + an .onnx voice model.

Config: PIPER_BIN (default "piper"), PIPER_MODEL (path to <voice>.onnx with its .onnx.json beside it),
PIPER_MODEL_LICENSE (the voice's licence as read from its model card, e.g. "CC-BY-4.0").
Licences: the Piper runtime is open source, but every voice model has its own dataset licence and
some are NON-COMMERCIAL. The engine refuses to run until PIPER_MODEL_LICENSE is set, so a human has
to look at the model card before the voice goes on air. A profile with provider "piper" may set
`voice` to a model path instead of using PIPER_MODEL.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from tts.base import TTSEngine, TTSUnavailable, to_wav

NON_COMMERCIAL = ("nc", "non-commercial", "noncommercial", "cc-by-nc")


class PiperEngine(TTSEngine):
    name = "piper"

    def __init__(self, binary: str | None = None, model: str | None = None, licence: str | None = None,
                 timeout: float = 60.0):
        self.binary = binary or os.environ.get("PIPER_BIN", "piper")
        self.model = model or os.environ.get("PIPER_MODEL", "")
        self.licence = licence if licence is not None else os.environ.get("PIPER_MODEL_LICENSE", "")
        self.timeout = timeout

    def _model_for(self, profile) -> str:
        if profile.provider == self.name and str(profile.voice).endswith(".onnx"):
            return profile.voice
        return self.model

    def licence_ok(self) -> bool:
        lic = self.licence.strip().lower()
        return bool(lic) and not any(tag in lic for tag in NON_COMMERCIAL)

    def available(self) -> bool:
        return bool(shutil.which(self.binary)) and bool(self.model) and Path(self.model).exists() and self.licence_ok()

    def synth(self, text, profile, out_wav, *, emotion=None, pace=None, pauses_after_ms=None) -> Path:
        model = self._model_for(profile)
        if not shutil.which(self.binary) or not model or not Path(model).exists():
            raise TTSUnavailable("piper binary or model missing (set PIPER_BIN / PIPER_MODEL)")
        if not self.licence_ok():
            raise TTSUnavailable("PIPER_MODEL_LICENSE unset or non-commercial; check the voice's model card")
        if profile.custom:
            profile.require_consent()
        # length_scale > 1 is slower; pitch is not controllable in Piper (left to the voice).
        length_scale = f"{1.0 / max(0.5, profile.rate):.3f}"

        def one(sentence: str, wav: Path) -> Path:
            raw = wav.with_name(wav.stem + "_piper.wav")
            try:
                p = subprocess.run([self.binary, "--model", model, "--output_file", str(raw),
                                    "--length_scale", length_scale], input=sentence.encode("utf-8"),
                                   capture_output=True, timeout=self.timeout)
                if p.returncode != 0 or not raw.exists():
                    raise TTSUnavailable(f"piper failed: {p.stderr.decode(errors='replace')[-300:]}")
                return to_wav(raw, wav)
            except subprocess.TimeoutExpired as e:
                raise TTSUnavailable("piper timed out") from e
            finally:
                raw.unlink(missing_ok=True)
        return self.synth_pieces(text, Path(out_wav), pauses_after_ms, one)
