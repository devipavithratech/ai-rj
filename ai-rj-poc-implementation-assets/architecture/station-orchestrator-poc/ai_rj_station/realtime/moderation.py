"""Live moderation for the streaming path (ENG-087).

Two checkpoints, both synchronous and fast (they sit on the latency-critical path):
  * caller transcript BEFORE the RJ answers  -> check_caller()
  * every RJ chunk BEFORE it reaches TTS     -> check_rj()

Uses the shared `guardrails` package when it is importable (Blocklist + HeuristicModerator +
escalation.detect_sensitive); otherwise falls back to `rj_poc.BANNED`. A slower LLM moderator
must not be used per chunk - it would add hundreds of ms per sentence.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from ._compat import ensure_orchestrator_path

log = logging.getLogger("realtime.moderation")

_FALLBACK_BANNED = re.compile(
    r"\b(damn|hell|shit|fuck|bastard|election|vote for|prime minister|cure|invest(?:ment)?)\b", re.I)


@dataclass
class Verdict:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    escalation: str | None = None          # e.g. "self_harm" -> route to a human, never answer on air
    provider: str = "fallback"


class LiveModerator:
    def __init__(self, lang: str = "en", *, use_guardrails: bool = True, blocklist=None, moderator=None,
                 store=None):
        self.lang, self.store = lang, store
        self.blocklist, self.moderator, self._detect = blocklist, moderator, None
        self.provider = "fallback"
        self._banned = _FALLBACK_BANNED
        ensure_orchestrator_path()
        try:
            import rj_poc
            self._banned = rj_poc.BANNED
        except Exception:                                      # numpy/anthropic missing -> keep copy
            pass
        if use_guardrails:
            self._load_guardrails()

    def _load_guardrails(self) -> None:
        try:
            if self.blocklist is None:
                from guardrails.blocklists import Blocklist
                from paths import content_dir
                self.blocklist = Blocklist.load(content_dir() / "guardrails")
            if self.moderator is None:
                from guardrails.moderation import HeuristicModerator
                self.moderator = HeuristicModerator()
            self.provider = "guardrails"
        except Exception as e:
            log.info("guardrails package not usable (%s); live moderation uses rj_poc.BANNED", e)
        try:
            from guardrails.escalation import detect_sensitive
            self._detect = detect_sensitive
        except Exception:
            self._detect = None

    def _check(self, text: str) -> Verdict:
        reasons = []
        if self._banned.search(text):
            reasons.append("banned word/topic")
        if self.blocklist is not None:
            try:
                hits = self.blocklist.find(text, lang=self.lang)
                if hits:
                    reasons.append(f"blocklist: {', '.join(map(str, hits[:3]))}")
            except Exception as e:
                log.warning("blocklist check failed: %s", e)
        if self.moderator is not None:
            try:
                res = self.moderator.classify(text)
                if getattr(res, "flagged", False):
                    cats = getattr(res, "categories", {}) or {}
                    reasons.append("moderation: " + (",".join(k for k, v in cats.items() if v) or "flagged"))
            except Exception as e:
                log.warning("moderator failed: %s", e)
        return Verdict(not reasons, reasons, provider=self.provider)

    def check_caller(self, text: str) -> Verdict:
        v = self._check(text)
        if self._detect is not None:
            try:
                hit = self._detect(text)
                if hit:
                    v.escalation, v.ok = hit[0], False
                    v.reasons.append(f"sensitive: {hit[0]}")
            except Exception as e:
                log.warning("escalation detector failed: %s", e)
        self._log("caller_utterance", text, v)
        return v

    def check_rj(self, text: str) -> Verdict:
        v = self._check(text)
        if re.search(r"https?://|[<>{}\[\]*#]", text):
            v.ok = False
            v.reasons.append("markup or URL")
        self._log("rj_chunk", text, v)
        return v

    def _log(self, target_type: str, text: str, v: Verdict) -> None:
        if v.ok or self.store is None or not hasattr(self.store, "log_moderation"):
            return
        try:
            self.store.log_moderation(target_type, None, flagged=True, categories={r: 1.0 for r in v.reasons},
                                      provider=f"live-{v.provider}", text=text)
        except Exception as e:
            log.warning("could not log moderation event: %s", e)
