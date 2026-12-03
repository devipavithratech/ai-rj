"""TTS router: vendor failover, lexicon + prosody, pre-recorded fallback clips (ENG-031/032/033).

Order tried: force (or the router's mode) -> profile.provider -> profile.fallback -> extra_fallback.
An engine is skipped when `available()` is False; any exception from `synth()` (timeout, 5xx,
consent refusal, empty audio) moves on to the next one. If every engine fails, TTSUnavailable is
raised and the caller airs `generic_fallback(kind)` (a pre-recorded clip) or plain music.
"""
from __future__ import annotations

import dataclasses
import logging
import os
import random
from pathlib import Path
from typing import Callable, Iterator

from tts import prosody
import numpy as np

from tts.base import (ConsentRequired, TTSEngine, TTSUnavailable, VoiceProfile, join_with_pauses, render_parallel,
                      split_sentences, write_wav)
from tts.ssml import apply_lexicon, build_ssml

log = logging.getLogger("tts.router")

MODES = ("auto", "edge", "espeak", "azure", "piper", "elevenlabs", "sarvam")
AUDIO_EXT = (".wav", ".flac", ".mp3")
MIN_WAV_BYTES = 1000


def default_engines() -> dict[str, TTSEngine]:
    from tts.azure import AzureEngine
    from tts.edge import EdgeEngine
    from tts.elevenlabs import ElevenLabsEngine
    from tts.espeak import EspeakEngine
    from tts.piper import PiperEngine
    from tts.sarvam import SarvamEngine
    return {e.name: e for e in (EdgeEngine(), AzureEngine(), PiperEngine(), ElevenLabsEngine(), SarvamEngine(),
                                EspeakEngine())}


def prepare_tamil(text: str, profile: VoiceProfile) -> str:
    """AIRJ-132: for a Tamil voice, the pronunciation lexicon first (names win), then the Tamil text normaliser
    (digits, times, dates, RJ/FM, symbols -> spoken Tamil). [tags] and {variables} pass through. Other
    languages are returned unchanged."""
    if not str(profile.language or "").lower().startswith("ta"):
        return text
    text = apply_lexicon(text, profile.lexicon or {})
    try:
        from tts.normalize_ta import normalize_ta
    except ImportError:                               # normaliser not installed: lexicon only
        return text
    try:
        return normalize_ta(text, "tamil")
    except Exception as e:                            # never lose a segment over text prep
        log.warning("tamil normaliser failed (%s); speaking the text as written", e)
        return text


class TTSRouter:
    def __init__(self, engines: dict[str, TTSEngine] | list[TTSEngine] | None = None,
                 fallback_dir: Path | None = None, *, force: str | None = None,
                 extra_fallback: tuple[str, ...] = ("edge", "espeak"), rng: random.Random | None = None,
                 consent_validator: Callable[[str], bool] | None = None):
        if engines is None:
            engines = default_engines()
        self.engines = engines if isinstance(engines, dict) else {e.name: e for e in engines}
        self.fallback_dir = Path(fallback_dir) if fallback_dir else None
        self.force = force
        self.extra_fallback = tuple(extra_fallback)
        self.rng = rng or random.Random()
        self.consent_validator = consent_validator
        self.last: dict = {}

    def chain(self, profile: VoiceProfile, force: str | None = None) -> list[str]:
        order, seen = [], set()
        for name in [force or self.force, profile.provider, *profile.fallback, *self.extra_fallback]:
            if name and name not in seen and name != "auto":
                seen.add(name)
                order.append(name)
        return order

    def with_tier(self, profile: VoiceProfile, spec: dict | None, tier: str = "") -> VoiceProfile:
        """The profile as spoken in a voice tier (ENG-105). `spec` overrides profile fields (provider,
        voice, rate, fallback, ...); an empty spec keeps the profile. Moving to another provider without
        naming a voice uses that engine's stock voice for the profile's language, and drops the custom /
        consent flags (a stock voice needs no consent)."""
        if not spec:
            return profile
        known = {f.name for f in dataclasses.fields(VoiceProfile)} - {"id", "lexicon"}
        kw = {k: v for k, v in spec.items() if k in known}
        if isinstance(kw.get("fallback"), str):
            kw["fallback"] = [s.strip() for s in kw["fallback"].split(",") if s.strip()]
        provider = kw.get("provider", profile.provider)
        if provider != profile.provider:
            if "voice" not in kw:
                engine = self.engines.get(provider)
                kw["voice"] = (engine.default_voice(profile.language) if engine else "") or profile.voice
            kw.setdefault("custom", False)
            kw.setdefault("consent_id", None)
        return dataclasses.replace(profile, id=f"{profile.id}@{tier}" if tier else profile.id, **kw)

    def _consent_ok(self, profile: VoiceProfile) -> bool:
        if not profile.custom:
            return True
        if not profile.consent_id:
            return False
        return self.consent_validator(profile.consent_id) if self.consent_validator else True

    def plan(self, text: str, profile: VoiceProfile, *, emotion=None, pace=None, pauses_after_ms=None):
        """Effective profile (presets + jitter applied), varied pauses and the SSML for the segment record."""
        n = len(split_sentences(text)) or 1
        eff, pauses = prosody.apply(profile, emotion, pace, pauses_after_ms, n, self.rng)
        ssml = build_ssml(text, eff, pauses_after_ms=pauses, jitter=False)
        explicit = pauses if pauses_after_ms else []   # only what the script asked for (already varied)
        return eff, pauses, explicit, ssml

    def synthesize(self, text: str, profile: VoiceProfile, workdir: Path, *, emotion: str | None = None,
                   pace: str | None = None, pauses_after_ms: list[int] | None = None,
                   force: str | None = None) -> tuple[Path, str]:
        """Return (wav 44.1 kHz mono, engine name). Raises TTSUnavailable when every engine failed.
        Details of the attempt (ssml, rate, pitch, voice, errors) are left in `self.last`."""
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        text = prepare_tamil(text, profile)
        errors: list[str] = []
        runs = None
        if prosody.has_tags(text):
            # "[excited] ... [pause] [calm] ...": each run gets its own emotion preset (planned once here,
            # so every engine in the failover chain renders the same delivery)
            runs = [(r, *self.plan(r.text, profile, emotion=r.emotion, pace=pace, pauses_after_ms=None))
                    for r in prosody.parse_tags(text, emotion)]
            spoken = [x for x in runs if x[0].text] or runs
            eff = spoken[0][1]
            self.last = {"ssml": " ".join(x[4] for x in spoken if x[0].text), "rate": eff.rate,
                         "pitch_st": eff.pitch_st, "style": eff.style, "pauses_ms": [x[0].pause_after_ms for x in runs],
                         "emotions": [x[0].emotion for x in spoken], "errors": errors, "engine": None, "voice": None}
        else:
            eff, pauses, explicit, ssml = self.plan(text, profile, emotion=emotion, pace=pace,
                                                    pauses_after_ms=pauses_after_ms)
            self.last = {"ssml": ssml, "rate": eff.rate, "pitch_st": eff.pitch_st, "style": eff.style,
                         "pauses_ms": pauses, "errors": errors, "engine": None, "voice": None}
        for name in self.chain(profile, force):
            engine = self.engines.get(name)
            if engine is None:
                errors.append(f"{name}: not configured")
                continue
            if name == profile.provider and not self._consent_ok(profile):
                errors.append(f"{name}: custom voice {profile.id!r} has no valid consent record")
                log.warning("refusing custom voice %s without consent; failing over", profile.id)
                continue
            if not engine.available():
                errors.append(f"{name}: unavailable")
                continue
            out = workdir / f"voice_raw_{name}.wav"
            try:
                # SSML engines get lexicon + all pauses inside SSML; plain engines get substituted
                # text and only the pauses the script asked for (each one costs an extra render).
                if runs is not None:
                    wav = self._render_runs(engine, runs, out, pace)
                elif engine.supports_ssml:
                    wav = engine.synth(text, eff, out, emotion=emotion, pace=pace, pauses_after_ms=pauses)
                else:
                    wav = engine.synth(apply_lexicon(text, eff.lexicon), eff, out, emotion=emotion, pace=pace,
                                       pauses_after_ms=explicit)
                wav = Path(wav)
                if not wav.exists() or wav.stat().st_size < MIN_WAV_BYTES:
                    raise TTSUnavailable("engine produced no audio")
            except ConsentRequired as e:
                errors.append(f"{name}: {e}")
                log.warning("tts %s refused: %s", name, e)
                continue
            except Exception as e:
                errors.append(f"{name}: {type(e).__name__}: {e}")
                log.warning("tts %s failed (%s); trying next engine", name, e)
                continue
            try:
                voice = engine.voice_for(eff)
            except Exception:
                voice = eff.voice
            self.last.update(engine=name, voice=voice)
            return wav, name
        raise TTSUnavailable("all TTS engines failed: " + "; ".join(errors))

    @staticmethod
    def _render_runs(engine: TTSEngine, runs: list, out: Path, pace) -> Path:
        """Render emotion runs (from prosody.parse_tags + plan) with one engine, in parallel, and join
        them with each run's pause. Any failure raises, so the caller fails over to the next engine."""
        jobs, pauses = [], []
        for i, (run, eff, rpauses, _explicit, _ssml) in enumerate(runs):
            part = out.with_name(f"{out.stem}_r{i}.wav")
            if not run.text:                                   # a pause with no words (e.g. leading [pause])
                jobs.append(lambda p=part: write_wav(p, np.zeros(1, dtype=np.float32)))
            else:
                body = run.text if engine.supports_ssml else apply_lexicon(run.text, eff.lexicon)
                jobs.append(lambda p=part, b=body, e=eff, r=run, ps=rpauses: engine.synth(
                    b, e, p, emotion=r.emotion, pace=pace, pauses_after_ms=ps if engine.supports_ssml else []))
            pauses.append(run.pause_after_ms)
        wavs = [Path(w) for w in render_parallel(jobs)]
        if len(wavs) == 1 and not pauses[0]:
            return wavs[0]
        joined = join_with_pauses(list(zip(wavs, pauses)), out)
        for w in wavs:
            w.unlink(missing_ok=True)
        return joined

    def stream(self, text: str, profile: VoiceProfile, *, emotion=None, pace=None, pauses_after_ms=None,
               force: str | None = None) -> Iterator[bytes]:
        """Chunks from the first engine that yields audio (failover happens before the first chunk).
        Inline [tags] are not split here (live replies): they are removed and the first one sets the emotion."""
        text = prepare_tamil(text, profile)
        if prosody.has_tags(text):
            first = next((r for r in prosody.parse_tags(text, emotion) if r.text), None)
            emotion = first.emotion if first else emotion
            text = prosody.strip_tags(text)
        eff, pauses, explicit, _ = self.plan(text, profile, emotion=emotion, pace=pace,
                                             pauses_after_ms=pauses_after_ms)
        errors = []
        for name in self.chain(profile, force):
            engine = self.engines.get(name)
            if engine is None or not engine.available() or (name == profile.provider and not self._consent_ok(profile)):
                continue
            body = text if engine.supports_ssml else apply_lexicon(text, eff.lexicon)
            gen = engine.stream(body, eff, emotion=emotion, pace=pace,
                                pauses_after_ms=pauses if engine.supports_ssml else explicit)
            try:
                first = next(gen)
            except StopIteration:
                continue
            except Exception as e:
                errors.append(f"{name}: {e}")
                continue
            yield first
            yield from gen
            return
        raise TTSUnavailable("no TTS engine could stream: " + "; ".join(errors))

    def generic_fallback(self, kind: str) -> Path | None:
        """A pre-recorded clip from fallback_dir/<kind>/ (then fallback_dir/generic/), or None."""
        if not self.fallback_dir:
            return None
        for k in (kind, "generic"):
            d = self.fallback_dir / k
            clips = sorted(p for p in d.glob("*") if p.suffix.lower() in AUDIO_EXT) if d.is_dir() else []
            if clips:
                return self.rng.choice(clips)
        return None


def make_router(mode: str = "auto", fallback_dir: Path | None = None, **kw) -> TTSRouter:
    """mode auto|edge|espeak|azure|piper|elevenlabs; a non-auto mode is tried first for every profile.
    fallback_dir defaults to $TTS_FALLBACK_DIR or <DATA_DIR>/fallback."""
    if mode not in MODES:
        raise ValueError(f"unknown TTS mode {mode!r}; expected one of {MODES}")
    if fallback_dir is None:
        from paths import data_dir
        fallback_dir = Path(os.environ.get("TTS_FALLBACK_DIR", str(data_dir() / "fallback")))
    return TTSRouter(fallback_dir=fallback_dir, force=None if mode == "auto" else mode, **kw)
