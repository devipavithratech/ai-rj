"""News headlines from RSS/Atom feeds (ENG-056). Only sources listed in content/news_sources.yaml,
cached for ttl_s, sanitised, attributed. Disabled unless `enabled: true` (licensed FM stations may not
be allowed to carry their own news — see the note in news_sources.yaml).

A brief carries MIN_ITEMS..MAX_ITEMS (3-5) headlines; with fewer available the brief is skipped. Each
item may carry the feed's own short `summary` (description, tags stripped, <= 200 chars) as an allowed
fact the RJ may paraphrase with attribution — article text itself is never fetched."""
from __future__ import annotations

import html
import logging
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

log = logging.getLogger("news")


MIN_ITEMS, MAX_ITEMS = 3, 5
SUMMARY_MAX = 200


def _clean(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", html.unescape(t or ""))
    return re.sub(r"\s+", " ", t).strip()


def parse_feed(xml_text: str, source: str, limit: int = 5) -> list[dict]:
    """RSS 2.0 <item><title> or Atom <entry><title>; returns [{"headline", "source"[, "summary"]}]."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    titles = [e.text or "" for e in root.iter() if e.tag.split("}")[-1] == "title"]
    items = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    summaries: list[str | None] = [None] * len(titles)
    if items:
        titles, summaries = [], []
        for it in items:
            t = next((c.text for c in it if c.tag.split("}")[-1] == "title"), None)
            d = next((c.text for c in it if c.tag.split("}")[-1] in ("description", "summary")), None)
            if t:
                titles.append(t)
                summaries.append(d)
    out = []
    for t, d in zip(titles, summaries):
        t = re.sub(r"<[^>]+>", "", html.unescape(t))
        t = re.sub(r"\s+", " ", t).strip()
        if 12 <= len(t) <= 160 and not re.search(r"https?://", t):
            item = {"headline": t, "source": source}
            d = _clean(d or "")
            if 20 <= len(d) and not re.search(r"https?://", d) and d.rstrip(".") != t.rstrip("."):
                item["summary"] = d if len(d) <= SUMMARY_MAX else d[:SUMMARY_MAX].rsplit(" ", 1)[0] + "..."
            out.append(item)
        if len(out) >= limit:
            break
    return out


class NewsFeed:
    def __init__(self, sources: list[dict], *, enabled: bool = False, max_items: int = MAX_ITEMS, ttl_s: float = 900,
                 fetch=None, min_items: int = MIN_ITEMS):
        self.min_items = max(1, min(int(min_items), MAX_ITEMS))
        self.max_items = max(self.min_items, min(int(max_items), MAX_ITEMS))
        self.sources, self.enabled, self.ttl_s = sources, enabled, ttl_s
        self._fetch = fetch or self._http_get
        self._cache: list[dict] = []
        self._at = 0.0

    @classmethod
    def from_file(cls, path: Path) -> "NewsFeed":
        cfg = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
        return cls(cfg.get("sources") or [], enabled=bool(cfg.get("enabled")),
                   max_items=int(cfg.get("max_items", MAX_ITEMS)), min_items=int(cfg.get("min_items", MIN_ITEMS)),
                   ttl_s=float(cfg.get("ttl_s", 900)))

    @staticmethod
    def _http_get(url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": "AI-RJ/1.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.read().decode("utf-8", errors="replace")

    def brief(self) -> list[dict]:
        """Headlines for one news brief: min_items..max_items of them, or [] (skip the brief)."""
        items = self.headlines()
        return items[: self.max_items] if len(items) >= self.min_items else []

    def headlines(self) -> list[dict]:
        if not self.enabled or not self.sources:
            return []
        if time.time() - self._at < self.ttl_s:
            return self._cache
        items: list[dict] = []
        for src in self.sources:
            try:
                items += parse_feed(self._fetch(src["url"]), src.get("name", "our news desk"), self.max_items)
            except Exception as e:
                log.warning("news feed %s failed: %s", src.get("name"), e)
        self._cache, self._at = items[: self.max_items], time.time()
        return self._cache
