"""Voice tiers (ENG-105 cost lever): which TTS quality each segment kind / program pays for.

Configured in content/voices.yaml next to the voice profiles:

    tiers:                       # tier -> profile overrides (empty = the program's own voice)
      premium: {}
      economy: {provider: edge, fallback: [piper, espeak]}
    tier_by_kind:                # segment kind -> tier; `default` for everything else
      default: premium
      news: economy
    tier_by_program:             # optional: program id -> tier (all kinds) or {kind: tier}
      talk_hour: premium

Resolution order: tier_by_program[program][kind] / tier_by_program[program] -> tier_by_kind[kind] ->
tier_by_kind.default -> "premium". The TTS router applies the tier (TTSRouter.with_tier). The file is
re-read when it changes, so producers can move a kind between tiers without a restart.
"""
from __future__ import annotations

import logging
from pathlib import Path

import yaml

log = logging.getLogger("tts.tiers")
DEFAULT_TIER = "premium"


class VoiceTiers:
    def __init__(self, tiers: dict | None = None, by_kind: dict | None = None, by_program: dict | None = None):
        self.tiers = {str(k): dict(v or {}) for k, v in (tiers or {}).items()}
        self.by_kind = {str(k): str(v) for k, v in (by_kind or {}).items()}
        self.by_program = dict(by_program or {})

    @classmethod
    def from_dict(cls, data: dict | None) -> "VoiceTiers":
        data = data or {}
        return cls(data.get("tiers"), data.get("tier_by_kind"), data.get("tier_by_program"))

    def tier_for(self, kind: str | None, program_id: str | None = None) -> str:
        prog = self.by_program.get(program_id) if program_id else None
        if isinstance(prog, dict) and kind in prog:
            return str(prog[kind])
        if isinstance(prog, str):
            return prog
        return self.by_kind.get(kind or "", self.by_kind.get("default", DEFAULT_TIER))

    def spec(self, tier: str) -> dict:
        if tier not in self.tiers and tier != DEFAULT_TIER:
            log.warning("unknown voice tier %r -> program voice", tier)
        return self.tiers.get(tier, {})


class TierFile:
    """VoiceTiers from a voices.yaml, reloaded when the file's mtime changes."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._stamp = None
        self.tiers = VoiceTiers()

    def get(self) -> VoiceTiers:
        if self.path is None or not self.path.exists():
            return self.tiers
        stamp = self.path.stat().st_mtime_ns
        if stamp != self._stamp:
            try:
                self.tiers = VoiceTiers.from_dict(yaml.safe_load(self.path.read_text(encoding="utf-8")))
            except Exception:
                log.exception("could not read voice tiers from %s; keeping the previous ones", self.path)
            self._stamp = stamp
        return self.tiers
