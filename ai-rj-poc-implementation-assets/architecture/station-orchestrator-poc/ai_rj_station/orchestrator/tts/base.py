"""TTS engine interface (ENG-031) and voice profiles (ENG-102 / ENG-112).

Every engine writes the same thing: a 44.1 kHz mono 16-bit WAV. Engines render a VoiceProfile
literally (rate / pitch / volume / style); emotion presets and micro-variation are applied once,
upstream, by the router (tts/prosody.py), so no engine double-applies them.
"""
from __future__ import annotations

import logging
import re
import tempfile
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Iterator

import numpy as np

import rj_poc as rj

log = logging.getLogger("tts")

SR = rj.SR
CHUNK_BYTES = 8192

# Stock voice per language, used when an engine is a fallback for a profile made for another vendor.
EDGE_DEFAULT_VOICES = {"en-IN": "en-IN-NeerjaNeural", "en-US": "en-US-AriaNeural", "en-GB": "en-GB-SoniaNeural",
                       "ta-IN": "ta-IN-PallaviNeural", "hi-IN": "hi-IN-SwaraNeural", "te-IN": "te-IN-ShrutiNeural",
                       "ml-IN": "ml-IN-SobhanaNeural", "kn-IN": "kn-IN-SapnaNeural"}


class TTSUnavailable(RuntimeError):
    """Engine missing, misconfigured, timed out or returned an error: the router tries the next one."""


class ConsentRequired(TTSUnavailable):
    """A custom (cloned / bespoke) voice was requested without a consent record (ENG-112)."""


@dataclass
class VoiceProfile:
    id: str
    provider: str = "edge"
    voice: str = "en-IN-NeerjaNeural"
    language: str = "en-IN"
    rate: float = 1.0               # multiplier, 1.0 = engine default
    pitch_st: float = 0.0           # semitones
    volume_db: float = 0.0
    style: str | None = None        # e.g. Azure express-as style; None = from emotion preset
    lexicon: dict = field(default_factory=dict)
    fallback: list[str] = field(default_factory=lambda: ["espeak"])
    consent_id: str | None = None   # consent_records id; mandatory when custom=True
    custom: bool = False            # cloned / bespoke voice (not a vendor stock voice)

    @classmethod
    def from_dict(cls, d: dict, base_dir: Path | None = None) -> "VoiceProfile":
        """Build from YAML/JSON. Unknown keys are ignored; `lexicon_file` is merged under `lexicon`."""
        known = {f.name for f in fields(cls)}
        kw = {k: v for k, v in d.items() if k in known}
        lex = {}
        if d.get("lexicon_file"):
            from tts.ssml import load_lexicon
            p = Path(d["lexicon_file"])
            lex.update(load_lexicon(p if p.is_absolute() or base_dir is None else base_dir / p))
        lex.update(kw.get("lexicon") or {})
        kw["lexicon"] = lex
        if isinstance(kw.get("fallback"), str):
            kw["fallback"] = [s.strip() for s in kw["fallback"].split(",") if s.strip()]
        return cls(**kw)

    def require_consent(self) -> None:
        if self.custom and not self.consent_id:
            raise ConsentRequired(f"voice profile {self.id!r} is a custom voice without a consent_id")


def load_profiles(path: Path) -> dict[str, VoiceProfile]:
    """Load every *.yaml / *.yml / *.json voice profile under `path` (a file or a directory).
    A file may hold one profile (mapping with `id`) or a list / `voices:` list of them."""
    import json
    path = Path(path)
    files = sorted(p for p in path.glob("*") if p.suffix in (".yaml", ".yml", ".json")) if path.is_dir() else [path]
    out: dict[str, VoiceProfile] = {}
    for f in files:
        text = f.read_text(encoding="utf-8")
        if f.suffix == ".json":
            data = json.loads(text)
        else:
            import yaml
            data = yaml.safe_load(text)
        if isinstance(data, dict) and "voices" in data:
            data = data["voices"]
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("id"):
                prof = VoiceProfile.from_dict(item, base_dir=f.parent)
                out[prof.id] = prof
    return out


# --------------------------------------------------------------------------- #
# WAV helpers shared by engines
# --------------------------------------------------------------------------- #

def to_wav(src: Path, dst: Path) -> Path:
    """Any audio file -> 44.1 kHz mono s16 wav."""
    rj.ffmpeg("-i", src, "-ar", SR, "-ac", 1, "-c:a", "pcm_s16le", dst)
    return dst


def write_wav(path: Path, samples: np.ndarray, sr: int = SR) -> Path:
    data = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(data.tobytes())
    return Path(path)


def join_with_pauses(pieces: list[tuple[Path, int]], out_wav: Path) -> Path:
    """Concatenate mono wavs, inserting `pause_ms` of silence after each piece."""
    parts = []
    for wav, pause_ms in pieces:
        x, sr = rj.read_wav_mono(wav)
        if sr != SR:
            x, _ = rj.read_wav_mono(to_wav(wav, wav.with_name(wav.stem + "_rs.wav")))
        parts += [x, np.zeros(int(SR * max(0, pause_ms) / 1000), dtype=np.float32)]
    return write_wav(out_wav, np.concatenate(parts) if parts else np.zeros(1, dtype=np.float32))


_SENT = re.compile(r"(?<=[.!?…])\s+")


def split_sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(text.strip()) if s]


def pieces_with_pauses(text: str, pauses_after_ms: list[int] | None) -> list[tuple[str, int]]:
    """Pair each sentence with the pause that follows it (missing entries -> 0 ms)."""
    sents = split_sentences(text) or [text]
    pauses = list(pauses_after_ms or [])
    return [(s, int(pauses[i]) if i < len(pauses) else 0) for i, s in enumerate(sents)]


CHUNK_CHARS = 400        # one engine call speaks up to this much text (~25-30 s; edge-tts call timeout is 25 s)
PARALLEL_CALLS = 4       # engine calls in flight at once for one segment


def group_pieces(pieces: list[tuple[str, int]], max_chars: int = CHUNK_CHARS) -> list[tuple[str, int]]:
    """Merge consecutive sentences that have no pause between them into chunks of up to `max_chars`,
    so a script costs a few engine calls instead of one per sentence. A pause always ends a chunk."""
    out: list[tuple[str, int]] = []
    for sent, pause in pieces:
        if out and out[-1][1] == 0 and len(out[-1][0]) + 1 + len(sent) <= max_chars:
            out[-1] = (out[-1][0] + " " + sent, pause)
        else:
            out.append((sent, pause))
    return out


def render_parallel(jobs: list, workers: int = PARALLEL_CALLS) -> list:
    """Run zero-argument callables concurrently (engine calls are network / process bound), results in
    order. The first exception is re-raised, so the router can fail over to the next engine."""
    if len(jobs) <= 1:
        return [j() for j in jobs]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
        futures = [pool.submit(j) for j in jobs]
        return [f.result() for f in futures]


# --------------------------------------------------------------------------- #
# Engine interface
# --------------------------------------------------------------------------- #

class TTSEngine(ABC):
    name = "base"
    supports_ssml = False      # True -> router hands lexicon/pauses to the engine as SSML
    stream_format = "wav"

    @abstractmethod
    def available(self) -> bool:
        """Cheap local check (binary / key / package present). No network."""

    @abstractmethod
    def synth(self, text: str, profile: VoiceProfile, out_wav: Path, *, emotion: str | None = None,
              pace: str | None = None, pauses_after_ms: list[int] | None = None) -> Path:
        """Write a 44.1 kHz mono s16 wav to out_wav and return it. Raise TTSUnavailable on failure."""

    def stream(self, text: str, profile: VoiceProfile, *, emotion: str | None = None, pace: str | None = None,
               pauses_after_ms: list[int] | None = None) -> Iterator[bytes]:
        """Default: synthesize fully, then yield the WAV in chunks. Engines with native streaming override."""
        with tempfile.TemporaryDirectory() as tmp:
            out = self.synth(text, profile, Path(tmp) / "stream.wav", emotion=emotion, pace=pace,
                             pauses_after_ms=pauses_after_ms)
            with open(out, "rb") as fh:
                while chunk := fh.read(CHUNK_BYTES):
                    yield chunk

    def voice_for(self, profile: VoiceProfile) -> str:
        """The profile's voice when it was made for this engine, else this engine's stock voice for the language."""
        return profile.voice if profile.provider == self.name else self.default_voice(profile.language)

    def default_voice(self, language: str) -> str:
        return ""

    def synth_pieces(self, text: str, out_wav: Path, pauses_after_ms: list[int] | None, synth_one) -> Path:
        """For engines without SSML: synthesize sentence by sentence and insert real silences.
        `synth_one(sentence, wav_path)` must write a 44.1 kHz mono wav. Sentences without a pause between
        them are spoken in one call (up to CHUNK_CHARS), and the calls run in parallel."""
        pieces = group_pieces(pieces_with_pauses(text, pauses_after_ms))
        if len(pieces) == 1 and pieces[0][1] == 0:
            return synth_one(pieces[0][0], out_wav)
        jobs = [lambda s=sent, i=i: synth_one(s, out_wav.with_name(f"{out_wav.stem}_p{i}.wav"))
                for i, (sent, _) in enumerate(pieces)]
        rendered = list(zip(render_parallel(jobs), [pause for _, pause in pieces]))
        out = join_with_pauses(rendered, out_wav)
        for p, _ in rendered:
            Path(p).unlink(missing_ok=True)
        return out

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name}>"
