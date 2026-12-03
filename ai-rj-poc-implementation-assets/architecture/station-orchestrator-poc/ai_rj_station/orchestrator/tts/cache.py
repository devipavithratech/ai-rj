"""Rendered-voice cache (ENG-105 cost lever): the same final script text, spoken by the same voice with
the same delivery hints, is synthesized once and reused — station IDs, the AI disclosure, sponsor reads,
template lines and regenerated segments whose text did not change never pay for TTS twice.

    cache = TTSCache(data_dir / "cache" / "tts")
    key = cache.key(text, engine, voice, prosody)     # None = not cacheable
    meta = cache.get(key, dst_wav)                    # copies the wav to dst, or None on a miss
    cache.put(key, wav, meta)

Key = sha256(text + voice profile (every field, incl. lexicon) + emotion/pace/pauses + forced engine).
Only audio from the profile's own (first-choice) engine is stored, so a failover voice is never reused
after the primary vendor recovers. Entries are <key>.wav + <key>.json, written atomically.

Retention (janitor-safe): callers always COPY a cached wav into their work dir, so nothing on air or
queued ever points into the cache and prune() may delete any entry. prune() drops entries not used for
`keep_days` (a hit refreshes the mtime) and then the least recently used ones above `max_mb`.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

log = logging.getLogger("tts.cache")


class TTSCache:
    def __init__(self, root: Path, *, keep_days: float = 14.0, max_mb: float = 500.0):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.keep_days, self.max_mb = keep_days, max_mb
        self.hits = self.misses = 0
        self.hit_chars = 0
        self._lock = threading.Lock()

    @staticmethod
    def _voice_id(engine, voice) -> dict:
        if hasattr(engine, "synthesize"):                    # tts.router.TTSRouter + VoiceProfile
            prof = dataclasses.asdict(voice) if dataclasses.is_dataclass(voice) else {"voice": str(voice)}
            return {"router": True, "force": getattr(engine, "force", None), "profile": prof}
        return {"engine": str(engine), "voice": str(voice)}

    def key(self, text: str, engine, voice, prosody: dict | None = None) -> str | None:
        if not text or not text.strip():
            return None
        p = prosody or {}
        blob = json.dumps({"text": text.strip(), "voice": self._voice_id(engine, voice),
                           "emotion": p.get("emotion"), "pace": p.get("pace"),
                           "pauses": list(p.get("pauses_after_ms") or [])}, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def primary_engine(engine, voice) -> str | None:
        """Name the engine must have used for its audio to be cacheable."""
        if hasattr(engine, "chain"):
            chain = engine.chain(voice)
            return chain[0] if chain else None
        return "edge-tts" if str(engine) in ("auto", "edge") else str(engine)

    def get(self, key: str | None, dst: Path) -> dict | None:
        if not key:
            return None
        wav, meta_f = self.root / f"{key}.wav", self.root / f"{key}.json"
        try:
            meta = json.loads(meta_f.read_text(encoding="utf-8"))
            shutil.copyfile(wav, dst)
            now = time.time()
            os.utime(wav, (now, now))
            os.utime(meta_f, (now, now))
        except (OSError, ValueError):
            with self._lock:
                self.misses += 1
            return None
        with self._lock:
            self.hits += 1
            self.hit_chars += len(meta.get("text") or "")
        return meta

    def put(self, key: str | None, wav: Path, meta: dict) -> None:
        if not key:
            return
        try:
            tmp_wav = self.root / f"{key}.{os.getpid()}.tmp.wav"
            tmp_meta = self.root / f"{key}.{os.getpid()}.tmp.json"
            shutil.copyfile(wav, tmp_wav)
            tmp_meta.write_text(json.dumps({**meta, "stored_at": time.time()}, ensure_ascii=False, default=str),
                                encoding="utf-8")
            os.replace(tmp_wav, self.root / f"{key}.wav")      # wav first: a .json always has its wav
            os.replace(tmp_meta, self.root / f"{key}.json")
        except OSError as e:
            log.warning("tts cache write failed: %s", e)

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "hit_chars": self.hit_chars}

    def prune(self, now: float | None = None) -> int:
        """Delete stale / over-budget entries; returns how many were removed. Never raises."""
        now = now or time.time()
        removed = 0
        try:
            for tmp in self.root.glob("*.tmp.*"):              # leftovers of a crashed write
                if now - tmp.stat().st_mtime > 3600:
                    tmp.unlink(missing_ok=True)
            entries = []
            for wav in self.root.glob("*.wav"):
                if ".tmp." in wav.name:
                    continue
                st = wav.stat()
                entries.append((st.st_mtime, st.st_size, wav))
            entries.sort()                                     # least recently used first
            total = sum(s for _, s, _ in entries)
            for mtime, size, wav in entries:
                if now - mtime > self.keep_days * 86400 or total > self.max_mb * 1024 * 1024:
                    wav.with_suffix(".json").unlink(missing_ok=True)
                    wav.unlink(missing_ok=True)
                    total -= size
                    removed += 1
        except OSError as e:
            log.warning("tts cache prune failed: %s", e)
        return removed
