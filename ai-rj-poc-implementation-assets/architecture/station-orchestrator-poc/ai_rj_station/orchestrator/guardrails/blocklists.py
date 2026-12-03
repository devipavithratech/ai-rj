"""Per-language word/topic blocklists, politician/party list and allowlist (ENG-052).

Files in `<content>/guardrails/`: `blocklist.<lang>.yaml` ({language, categories: {name: [terms]}}),
`politicians.yaml` ({politicians: [...], parties: [...]}, category "politics"), `allowlist.yaml` ({phrases}).
Indian radio code-switches constantly, so by default every loaded language list is checked."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from guardrails.normalize import match_variants, normalize

log = logging.getLogger("guardrails.blocklists")

POLITICS = "politics"
# Used when the content directory has no guardrail files (mirrors the old rj_poc.BANNED regex).
_BUILTIN = {"profanity": ["damn", "hell", "shit", "fuck*", "bastard*"],
            "politics": ["election", "vote for", "prime minister"],
            "advice": ["cure", "invest", "investment"]}


def _masked(word: str) -> str:
    """Inner letters may be masked: f*ck, sh#t, b**ch."""
    if len(word) < 4 or not word.isalpha():
        return re.escape(word)
    inner = "".join(f"(?:{re.escape(c)}|[*#%])" for c in word[1:-1])
    return re.escape(word[0]) + inner + re.escape(word[-1])


def _term_regex(term: str) -> str:
    t = normalize(term)
    wild = t.endswith("*")
    t = t.rstrip("*")
    if t.isascii():
        body = r"\s+".join(_masked(p) for p in t.split()) + (r"\w*" if wild else "")
        return rf"(?<![\w]){body}(?![\w])"
    body = r"\s+".join(re.escape(p) for p in t.split()) + (r"\w*" if wild else "")
    # Indic scripts: \w does not cover combining vowel signs, so match as a plain substring.
    return body


@dataclass
class Blocklist:
    # {lang: {category: [terms]}}; "*" holds language-independent lists (politicians)
    lists: dict = field(default_factory=dict)
    allow: list = field(default_factory=list)

    def __post_init__(self):
        self._compiled: dict = {}
        for lang, cats in self.lists.items():
            for cat, terms in cats.items():
                for term in terms or []:
                    if str(term).strip():
                        self._compiled.setdefault(lang, []).append(
                            (cat, str(term), re.compile(_term_regex(str(term)), re.I)))
        self._allow_re = self._allow_regex(self.allow)

    @staticmethod
    def _allow_regex(phrases):
        parts = [_term_regex(p) for p in phrases if str(p).strip()]
        return re.compile("|".join(parts), re.I) if parts else None

    @classmethod
    def load(cls, directory: Path | str | None = None) -> "Blocklist":
        if directory is None:
            from paths import content_dir
            directory = content_dir() / "guardrails"
        d = Path(directory)
        lists: dict = {}
        allow: list = []
        if not d.is_dir():
            log.warning("no guardrail lists in %s; using built-in minimal list", d)
            return cls({"en": dict(_BUILTIN)}, [])
        for f in sorted(d.glob("blocklist.*.yaml")):
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            lang = data.get("language") or f.stem.split(".", 1)[1]
            lists.setdefault(lang, {}).update(data.get("categories") or {})
        pol = d / "politicians.yaml"
        if pol.exists():
            data = yaml.safe_load(pol.read_text(encoding="utf-8")) or {}
            lists.setdefault("*", {})[POLITICS] = [*(data.get("politicians") or []), *(data.get("parties") or [])]
        al = d / "allowlist.yaml"
        if al.exists():
            allow = list((yaml.safe_load(al.read_text(encoding="utf-8")) or {}).get("phrases") or [])
        if not lists:
            lists = {"en": dict(_BUILTIN)}
        return cls(lists, allow)

    @property
    def languages(self) -> list[str]:
        return [k for k in self.lists if k != "*"]

    def matches(self, text: str, lang: str = "en", *, langs=None, extra_allow=()) -> list[tuple[str, str]]:
        """[(category, term)] for every hit not covered by the allowlist. `langs=None` checks all lists;
        pass e.g. ["en", "ta"] to restrict. `extra_allow` adds per-call allowed phrases (track titles)."""
        if not text:
            return []
        selected = list(self._compiled) if langs is None else ["*", lang, *langs]
        extra = self._allow_regex(extra_allow) if extra_allow else None
        hits: list[tuple[str, str]] = []
        for variant in match_variants(text):
            allowed = [m.span() for rx in (self._allow_re, extra) if rx for m in rx.finditer(variant)]
            for key in dict.fromkeys(selected):
                for cat, term, rx in self._compiled.get(key, []):
                    for m in rx.finditer(variant):
                        a, b = m.span()
                        if any(s <= a and b <= e for s, e in allowed):
                            continue
                        if (cat, term) not in hits:
                            hits.append((cat, term))
                        break
        return hits

    def find(self, text: str, lang: str = "en", **kw) -> list[str]:
        """Hits as "category:term" strings (empty list == clean)."""
        return [f"{c}:{t}" for c, t in self.matches(text, lang, **kw)]

    def is_political(self, text: str, lang: str = "en", **kw) -> bool:
        return any(c == POLITICS for c, _ in self.matches(text, lang, **kw))


_default: Blocklist | None = None


def default_blocklist() -> Blocklist:
    """Lazily loaded from CONTENT_DIR; call `reload_default()` after editing the YAML files."""
    global _default
    if _default is None:
        _default = Blocklist.load()
    return _default


def reload_default() -> Blocklist:
    global _default
    _default = None
    return default_blocklist()
