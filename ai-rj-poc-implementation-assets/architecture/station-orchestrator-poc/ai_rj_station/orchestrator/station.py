#!/usr/bin/env python3
"""AI-RJ station orchestrator.

Keeps ~TARGET_BUFFER_S seconds of finished audio queued in Liquidsoap so the station never
depends on an LLM/TTS call finishing "just in time".

Each loop:  admin commands + urgent inserts -> refresh on-air state -> release approved items ->
            if buffer < target: next clock slot (YAML format clock, per program) -> select track ->
            render (plain | link | break | spoken segment | long-form show) in the program's voice ->
            hold for producer approval when the program requires it -> push to Liquidsoap -> audit.

Safety: any render failure degrades to a plain song (or a pre-recorded generic clip);
`touch $DATA_DIR/SAFE_MODE` disables all LLM/TTS work (music only); `touch $DATA_DIR/MUTE_RJ` keeps
AI-selected music, jingles and produced promos but generates no spoken items; every rendered segment
passes audio QA before it is queued (AUDIO_QA_GATE: a failing one is regenerated once, then replaced
by music / a fallback clip); unapproved content is never aired (it is replaced by music when the
buffer runs low); Liquidsoap's safe playlist covers a dead orchestrator.

Hard-timed slots (schedule.yaml `timed:`, e.g. news at :00/:30) start on their boundary: inside
TIMED_FILL_S before it, the clock cycle pauses and the gap is filled with a song chosen for its length
(faded out at the boundary when longer) and, for the last few seconds, an instrumental bed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import random
import re
import signal
import sys
import tempfile
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import rj_poc as rj
from context import builder
from library import MIN_INTRO_MS, Clock, RequestFile, Requests, Selector, Store, StoreRequests, match_track,     scan_library_storage
from playout import PlannedItem, Playout
from segments.spoken import LENGTH_RULES, Voice, jingle_only, render_spoken
from weather import Weather

log = logging.getLogger("station")

# Slot kinds that are a voice item on their own (followed by a song unless the slot says otherwise).
SPOKEN_KINDS = {"weather_time", "back_announce", "news", "trivia", "dedication", "station_id", "promo", "disclosure"}
NON_TRACK_KINDS = {"station_id", "jingle", "promo", "show"}
# Target seconds for kinds without an AC length rule (LENGTH_RULES covers weather_time, back_announce,
# news and dedication: those are fitted into their min..max range, see segments/spoken.py).
SPOKEN_SECONDS = {"weather_time": 30, "back_announce": 7.5, "news": 65, "trivia": 22, "dedication": 22,
                  "station_id": 6, "promo": 25, "disclosure": 12, "program_talk": 90, "program_intro": 90,
                  "program_link": 20, "program_outro": 30}
DEFAULT_SHOW_BLOCKS = [("back_announce", 20), ("topic", 60), ("trivia", 30), ("tease", 20)]
# play_log kind per item kind where they differ (ENG-037: promos and sponsor reads are logged as `ad`).
PLAY_KINDS = {"promo": "ad"}
# Under MUTE_RJ only these item kinds air (produced promos are kind "promo" with info.produced).
MUSIC_KINDS = {"plain", "jingle", "filler"}
TIMED_FILL_S = 420          # within this many seconds of a hard-timed slot, fill music up to it
TIMED_ON_TIME_S = 5         # a timed item whose air time is this close to its boundary airs now
MIN_FILL_SONG_S = 45        # shorter gaps are filled with an instrumental bed, not a faded song
DEFAULT_PROMO_POOL = "house_promos"
SELECT_TALK_EVERY = int(os.environ.get("SELECT_TALK_EVERY", "3"))   # select flow + music folder: talk every N songs
TALK_ITEM_KINDS = {"program_talk", "program_intro", "program_link", "program_outro"}
MIRROR_OUTRO_WINDOW_S = 240          # mirror / schedule fallback: the outro airs in the last minutes of a slot
MIRROR_MAX_TALKS_IN_ROW = 2


class QAFailed(RuntimeError):
    """A rendered segment failed the audio QA hard checks twice (ENG-132)."""


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

def _env(name, default):
    return os.environ.get(name, default)


def _flag(v: str) -> bool:
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


@dataclass
class Config:
    data_dir: Path = Path("/data")
    music_dir: Path | None = None
    content_dir: Path | None = None
    database_url: str = ""
    ls_host: str = "liquidsoap"
    ls_port: int = 1234
    target_buffer_s: float = 600
    min_buffer_s: float = 60
    poll_s: float = 3
    clock_source: str = "auto"         # auto (YAML clocks if present) | yaml | pattern
    clock_pattern: str = "link,plain,break,plain,plain"
    selector: str = "rules"            # rules (time-based, ENG-023/024) | simple
    llm: str = "auto"
    tts: str = "auto"
    tts_voice: str = "en-IN-NeerjaNeural"
    language: str = "English"
    weather_lat: str = ""
    weather_lon: str = ""
    weather_text: str = ""
    song_gap: int = 3
    artist_gap: int = 1
    keep_hours: float = 2.0
    library_rescan_s: float = 300
    review_horizon_s: float = 1800     # how far ahead approval-required programs are rendered for review
    disclosure_every_min: float = 0    # >0: insert the AI disclosure at least this often (ENG-111)
    urgent_queue: str = "urgent"
    rundown_every_s: float = 60
    qa_gate: bool = True               # AUDIO_QA_GATE: failing segments are regenerated once, then not aired
    tts_cache: bool = True             # TTS_CACHE: reuse voice audio for identical text + voice (ENG-105)
    tts_cache_days: float = 14         # TTS_CACHE_DAYS: unused cache entries are pruned after this
    tts_cache_mb: float = 500          # TTS_CACHE_MB: size cap (least recently used pruned first)
    storage_cache_mb: float = 20000    # STORAGE_CACHE_MAX_MB: S3/MinIO local cache cap (queued files kept)
    # MUSIC_SOURCE=feed: songs come from an external live stream (CLIENT_FEED_URL, relayed by Liquidsoap);
    # the orchestrator queues no library songs, only an RJ break every FEED_BREAK_EVERY_S, at a song change.
    music_source: str = "library"      # library | feed | select | mirror (live stream state drives AI talk / songs)
    feed_url: str = ""                 # CLIENT_FEED_URL: read for song titles / song changes
    feed_break_every_s: float = 600    # FEED_BREAK_EVERY_S: minimum time between RJ breaks
    feed_first_break_s: float = 60     # FEED_FIRST_BREAK_S: first break this long after start
    feed_max_wait_s: float = 300       # FEED_MAX_WAIT_S: a due break waits this long for a song change
    feed_break_kinds: str = "back_announce,weather_time,station_id,trivia,dedication,promo"
    # MUSIC_SOURCE=mirror: the live stream (CLIENT_FEED_URL) is only a signal - its RJ talking -> our AI RJ
    # talks, a song on it -> one of our local songs plays. Liquidsoap relays its audio only while the console
    # says "Live stream" (listener_source); "On air" or an AI takeover (takeover.py) airs our station.
    feed_debounce_s: float = 5.0       # FEED_DEBOUNCE_S: a live state must hold this long to count
    feed_rj_min_s: float = 20.0        # FEED_RJ_MIN_S: an empty live title this long = the RJ is talking
    mirror_sync: str = "boundary"      # MIRROR_SYNC: boundary (finish our item) | immediate (skip our song)
    mirror_match_titles: bool = False  # MIRROR_MATCH_TITLES: play the live song when we have it locally
    mirror_songs_only_max_s: float = 1800   # live stream showing only songs this long -> schedule fallback

    @classmethod
    def from_env(cls) -> "Config":
        d = Path(_env("DATA_DIR", "/data"))
        from paths import content_dir, secret
        return cls(
            data_dir=d, music_dir=Path(_env("MUSIC_DIR", str(d / "music"))), content_dir=content_dir(),
            database_url=secret("DATABASE_URL"),
            ls_host=_env("LS_HOST", "liquidsoap"), ls_port=int(_env("LS_PORT", "1234")),
            target_buffer_s=float(_env("TARGET_BUFFER_S", "600")), min_buffer_s=float(_env("MIN_BUFFER_S", "60")),
            poll_s=float(_env("POLL_S", "3")), clock_source=_env("CLOCK_SOURCE", "auto"),
            clock_pattern=_env("CLOCK_PATTERN", cls.clock_pattern), selector=_env("SELECTOR", "rules"),
            llm=_env("LLM", "auto"), tts=_env("TTS", "auto"), tts_voice=_env("TTS_VOICE", cls.tts_voice),
            language=_env("RJ_LANGUAGE", "English"), weather_lat=_env("WEATHER_LAT", ""),
            weather_lon=_env("WEATHER_LON", ""), weather_text=_env("WEATHER_TEXT", ""),
            song_gap=int(_env("SONG_GAP", "3")), artist_gap=int(_env("ARTIST_GAP", "1")),
            keep_hours=float(_env("KEEP_HOURS", "2")), review_horizon_s=float(_env("REVIEW_HORIZON_S", "1800")),
            disclosure_every_min=float(_env("DISCLOSURE_EVERY_MIN", "0")),
            qa_gate=_flag(_env("AUDIO_QA_GATE", "1")), tts_cache=_flag(_env("TTS_CACHE", "1")),
            tts_cache_days=float(_env("TTS_CACHE_DAYS", "14")), tts_cache_mb=float(_env("TTS_CACHE_MB", "500")),
            storage_cache_mb=float(_env("STORAGE_CACHE_MAX_MB", "20000")),
            music_source=_env("MUSIC_SOURCE", "library").strip().lower(), feed_url=_env("CLIENT_FEED_URL", ""),
            feed_break_every_s=float(_env("FEED_BREAK_EVERY_S", "600")),
            feed_first_break_s=float(_env("FEED_FIRST_BREAK_S", "60")),
            feed_max_wait_s=float(_env("FEED_MAX_WAIT_S", "300")),
            feed_break_kinds=_env("FEED_BREAK_KINDS", cls.feed_break_kinds),
            feed_debounce_s=float(_env("FEED_DEBOUNCE_S", "5")), feed_rj_min_s=float(_env("FEED_RJ_MIN_S", "20")),
            mirror_sync=_env("MIRROR_SYNC", "boundary").strip().lower(),
            mirror_match_titles=_flag(_env("MIRROR_MATCH_TITLES", "0")),
            mirror_songs_only_max_s=float(_env("MIRROR_SONGS_ONLY_MAX_S", "1800")),
        )


# --------------------------------------------------------------------------- #
# Guardrails bundle
# --------------------------------------------------------------------------- #

class Guard:
    """Script checks + repetition memory + moderation for every generated line (ENG-030/050-053)."""

    def __init__(self, content_dir: Path | None = None):
        self.repetition = self.moderator = self.blocklist = None
        self._check = rj.check_script
        try:
            from guardrails.blocklists import Blocklist
            from guardrails.checker import check_script
            from guardrails.moderation import make_moderator
            from guardrails.normalize import normalize
            from guardrails.repetition import RepetitionGuard
            gdir = (content_dir / "guardrails") if content_dir else None
            self.blocklist = Blocklist.load(gdir) if gdir and gdir.exists() else None
            self.moderator = make_moderator("heuristic")
            self.repetition = RepetitionGuard.from_content(gdir / "catchphrases.yaml") if gdir else RepetitionGuard()
            # persona catchphrases get the same cooldown as the station-wide ones
            for f in sorted((content_dir / "personas").glob("*.yaml")) if content_dir and (content_dir / "personas").exists() else []:
                for phrase in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("catchphrases") or []:
                    self.repetition.catchphrases.append(normalize(phrase))
            self._check = lambda s, c, w: check_script(s, c, w, blocklist=self.blocklist, moderator=self.moderator,
                                                       repetition=self.repetition)
        except ImportError:
            log.warning("guardrails package unavailable -> basic rj_poc checks only")
        from llm.template import StationTemplateLLM
        self.fallback = StationTemplateLLM()

    def seed(self, store) -> None:
        """Repetition memory survives restarts: seed it with the latest aired/queued scripts."""
        if self.repetition is None or not hasattr(store, "segments"):
            return
        try:
            rows = store.segments(status=["queued", "aired"], limit=50)
            self.repetition.seed([r.get("script") or "" for r in reversed(rows)])
        except Exception:
            log.exception("could not seed repetition memory")

    def check(self, script, ctx, max_words) -> list[str]:
        return self._check(script, ctx, max_words)

    def accepted(self, text: str) -> None:
        if self.repetition is not None and text:
            self.repetition.record(text)

    def moderate(self, text: str):
        return self.moderator.classify(text) if self.moderator is not None else None


# --------------------------------------------------------------------------- #
# Renderer: turns (track, context) into a finished audio file
# --------------------------------------------------------------------------- #

def _call_stats() -> dict | None:
    """LLM/TTS latency + error-rate window for /metrics (ENG-063); None if unavailable."""
    try:
        import call_stats
        return call_stats.snapshot()
    except Exception:
        return None


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40] or "item"


class Renderer:
    def __init__(self, cfg: Config, llm, registry=None, router=None, guard: Guard | None = None):
        self.cfg, self.llm, self.registry, self.router = cfg, llm, registry, router
        self.guard = guard
        self.rendered = cfg.data_dir / "rendered"
        self.cache = cfg.data_dir / "cache"
        self.tmp = cfg.data_dir / "tmp"
        for d in (self.rendered, self.cache, self.tmp):
            d.mkdir(parents=True, exist_ok=True)
        self.rng = random.Random()
        self.tts_cache = None
        if cfg.tts_cache:
            from tts.cache import TTSCache
            self.tts_cache = TTSCache(self.cache / "tts", keep_days=cfg.tts_cache_days, max_mb=cfg.tts_cache_mb)
        from tts.tiers import TierFile
        self.tiers = TierFile(cfg.content_dir / "voices.yaml" if cfg.content_dir else None)

    def _out(self, kind: str, name: str) -> Path:
        return self.rendered / f"{int(time.time() * 1000)}_{kind}_{_slug(name)}.flac"

    def _checks(self) -> dict:
        return {"check": self.guard.check, "fallback": self.guard.fallback} if self.guard else {}

    def voice(self, ctx: dict) -> Voice:
        """The program's voice (ENG-102) in the tier configured for this kind (ENG-105) when a registry +
        TTS router are configured, else the global one."""
        prog_id = (ctx.get("program") or {}).get("id")
        if self.registry is not None and self.router is not None and prog_id:
            program = self.registry.program(prog_id)
            if program is not None:
                voice_id = program.voice
                override = ctx.get("voice_override")       # admin "Preview in this voice" (AIRJ-132)
                if override and override in (self.registry.voices or {}):
                    voice_id = override
                    profile = self.registry.voice_profile(override, persona=self.registry.persona_for(program))
                else:
                    profile = self.registry.voice_for(program)
                tiers = self.tiers.get()
                tier = tiers.tier_for(ctx.get("kind"), prog_id)
                if hasattr(self.router, "with_tier"):
                    profile = self.router.with_tier(profile, tiers.spec(tier), tier)
                return Voice(self.router, profile, self.registry.words_per_second(voice_id), self.tts_cache, tier)
        return Voice(self.cfg.tts, self.cfg.tts_voice, cache=self.tts_cache)

    def _llm_model(self, source: str) -> str:
        """segments.llm_model: the model id when a real LLM wrote the line, else template/verbatim."""
        model = getattr(self.llm, "model", None)
        if model and source and not str(source).startswith(("template", "verbatim")):
            return f"{source}:{model}"[:64]
        return str(source or "unknown")[:64]

    def _metered(self, fn):
        """Run a render; add TTS-cache hits (ENG-105) and llm_model (ENG-045) to its report."""
        c = self.tts_cache
        h0, ch0 = (c.hits, c.hit_chars) if c else (0, 0)
        i0, o0 = rj.token_totals(self.llm)
        path, dur, rep = fn()
        if c and c.hits > h0:
            rep["tts_cache"] = {"hits": c.hits - h0, "chars": c.hit_chars - ch0}
        i1, o1 = rj.token_totals(self.llm)
        if i1 > i0 or o1 > o0:           # every attempt, including ones the guardrails rejected
            rep["llm_tokens"] = {"input": i1 - i0, "output": o1 - o0}
        rep.setdefault("llm_model", self._llm_model(rep.get("llm", "")))
        return path, dur, rep

    def plain(self, track: rj.Track) -> tuple[Path, float]:
        """Loudness-normalised copy, cached, so every item on air sits at the same level."""
        st = track.path.stat()
        key = hashlib.sha1(f"{track.path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:16]
        dst = self.cache / f"{key}.flac"
        if not dst.exists():
            part = self.cache / f"{key}.part.flac"
            rj.normalize_music(track.path, part, lufs=rj.FINAL_LUFS)
            os.replace(part, dst)
        return dst, rj.duration_s(dst)

    def trimmed(self, track: rj.Track, seconds: float, fade_s: float = 4.0) -> tuple[Path, float]:
        """The song faded out to end exactly at `seconds` (music before a hard-timed slot)."""
        src, _ = self.plain(track)
        out = self._out("plain", f"{track.title}_faded")
        fade_s = min(fade_s, seconds / 3)
        rj.ffmpeg("-i", src, "-t", f"{seconds:.3f}", "-af", f"afade=t=out:st={seconds - fade_s:.3f}:d={fade_s:.3f}",
                  "-ar", rj.SR, *rj._codec_args(out), out)
        return out, rj.duration_s(out)

    def filler(self, seconds: float) -> tuple[Path, float]:
        """Instrumental bed exactly `seconds` long (the last seconds before a hard-timed slot)."""
        beds = self._assets("beds")
        if not beds:
            raise FileNotFoundError("no beds in data/beds (run scripts/make_station_assets.py)")
        out = self._out("filler", "bed")
        with tempfile.TemporaryDirectory(dir=self.tmp) as w:
            tmp = Path(w) / "filler.wav"
            fade = min(1.5, seconds / 3)
            rj.ffmpeg("-stream_loop", "-1", "-i", self.rng.choice(beds), "-t", f"{seconds:.3f}", "-af",
                      f"afade=t=in:d={min(0.5, seconds / 4):.3f},afade=t=out:st={seconds - fade:.3f}:d={fade:.3f}",
                      "-ar", rj.SR, "-ac", 2, "-c:a", "pcm_s16le", tmp)
            rj.final_level(tmp, out)
        return out, rj.duration_s(out)

    def link(self, track: rj.Track, ctx: dict) -> tuple[Path, float, dict]:
        out = self._out("link", track.title)
        v = self.voice(ctx)

        def go():
            with tempfile.TemporaryDirectory(dir=self.tmp) as w:
                rep, _ = rj.render_link(track, ctx, self.llm, v.engine, v.voice, Path(w), out, log=log.debug,
                                        cache=v.cache, **self._checks())
            return out, rj.duration_s(out), {**rep, "voice_tier": v.tier}
        return self._metered(go)

    def brk(self, ctx: dict) -> tuple[Path, float, dict]:
        out = self._out("break", ctx["next_track"]["title"])
        v = self.voice(ctx)

        def go():
            with tempfile.TemporaryDirectory(dir=self.tmp) as w:
                rep = rj.render_break(ctx, self.llm, v.engine, v.voice, Path(w), out, log=log.debug, cache=v.cache,
                                      **self._checks())
            return out, rj.duration_s(out), {**rep, "voice_tier": v.tier}
        return self._metered(go)

    def back_announce(self, track: rj.Track, ctx: dict, verbatim: str | None = None) -> tuple[Path, float, dict]:
        """`track` with the back-announce voiced over its outro (ENG-036)."""
        from segments.back_announce import render_back_announce
        out = self._out("back_announce", track.title)

        def go():
            with tempfile.TemporaryDirectory(dir=self.tmp) as w:
                rep = render_back_announce(track, ctx, self.llm, self.voice(ctx), Path(w), out, verbatim=verbatim,
                                           **self._checks())
            return out, rj.duration_s(out), rep
        return self._metered(go)

    def spoken(self, kind: str, ctx: dict, *, verbatim: str | None = None, bed: bool = False,
               stinger: bool = False) -> tuple[Path, float, dict]:
        """Voice segment; kinds with an AC length (LENGTH_RULES) are fitted into it, padded with a bed
        when the line is short (verbatim reads are aired as written)."""
        out = self._out(kind, kind)
        length = LENGTH_RULES.get(kind) if verbatim is None else None
        bed_file = self.bed(ctx) if bed else None
        pad_bed = self.bed(ctx) if length and bed_file is None else None

        def go():
            with tempfile.TemporaryDirectory(dir=self.tmp) as w:
                rep = render_spoken(ctx, self.llm, self.voice(ctx), Path(w), out, seconds=SPOKEN_SECONDS.get(kind, 20),
                                    verbatim=verbatim, bed=bed_file, stinger=self.stinger_file() if stinger else None,
                                    length=length, pad_bed=pad_bed, **self._checks())
            return out, rep["seconds"], rep
        return self._metered(go)

    def show(self, blocks, make_ctx, ctx: dict, target_s: float) -> tuple[Path, float, dict]:
        from segments.show import render_show
        out = self._out("show", (ctx.get("program") or {}).get("id", "show"))

        def go():
            with tempfile.TemporaryDirectory(dir=self.tmp) as w:
                rep = render_show(blocks, make_ctx, self.llm, self.voice(ctx), Path(w), out, target_s=target_s,
                                  bed=self.bed(ctx), **self._checks())
            return out, rep["seconds"], rep
        return self._metered(go)

    def _assets(self, sub: str, prefix: str = "") -> list[Path]:
        d = self.cfg.data_dir / sub
        return sorted(p for p in d.glob(f"{prefix}*") if p.suffix.lower() in (".flac", ".wav", ".mp3")) if d.exists() else []

    def jingle_file(self) -> Path | None:
        files = self._assets("jingles")
        return self.rng.choice(files) if files else None

    def stinger_file(self) -> Path | None:
        """Stinger in front of a voiced station ID: a jingle without its own voice. The produced
        station_id_voice_* assets already contain an ID read (5-7.5 s), so a voice on top would make a
        double ID that overruns the 3-8 s station ID length (ENG-037)."""
        files = [p for p in self._assets("jingles") if "voice" not in p.stem.lower()]
        return self.rng.choice(files) if files else None

    def promo_files(self, pool: str = DEFAULT_PROMO_POOL) -> list[Path]:
        """Produced promos (ENG-037): data/promos/<pool>/ when that folder exists, else data/promos/."""
        sub = Path("promos") / pool
        return self._assets(str(sub)) if (self.cfg.data_dir / sub).is_dir() else self._assets("promos")

    def produced(self, src: Path, kind: str) -> tuple[Path, float]:
        """A produced asset (promo, jingle) copied as-is for air."""
        out = self._out(kind, Path(src).stem)
        return out, jingle_only(Path(src), out)

    def bed(self, ctx: dict) -> Path | None:
        mood = "warm"
        prog_id = (ctx.get("program") or {}).get("id")
        if self.registry is not None and prog_id and self.registry.program(prog_id):
            mood = self.registry.program(prog_id).bed
        files = self._assets("beds", mood) or self._assets("beds")
        return self.rng.choice(files) if files else None

    def jingle(self) -> tuple[Path, float]:
        src = self.jingle_file()
        if src is None:
            raise FileNotFoundError("no jingles in data/jingles (run scripts/make_station_assets.py)")
        out = self._out("jingle", src.stem)
        return out, jingle_only(src, out)

    def generic_fallback(self, kind: str) -> Path | None:
        """Pre-recorded generic clip when TTS is down (ENG-031)."""
        if self.router is None:
            return None
        try:
            return self.router.generic_fallback(kind)
        except Exception:
            return None


# --------------------------------------------------------------------------- #
# Station
# --------------------------------------------------------------------------- #

@dataclass
class PendingSlot:
    """Items of one clock slot, released to Liquidsoap in order. Approval-required programs keep
    a slot here until every segment in it is approved (ENG-054)."""
    items: list[PlannedItem]
    needs_approval: bool = False
    created: float = field(default_factory=time.time)

    @property
    def duration_s(self) -> float:
        return sum(i.duration_s for i in self.items)

    def segment_ids(self) -> list[int]:
        return [i.info["segment_id"] for i in self.items if i.info.get("segment_id")]


class Station:
    def __init__(self, cfg: Config, playout, selector: Selector, store: Store, clock: Clock, renderer,
                 weather: Weather | None = None, requests: RequestFile | None = None, now_fn=dt.datetime.now,
                 *, registry=None, news=None, trivia=None, guard: Guard | None = None, storage=None, feed=None,
                 onair=None, signal=None):
        self.cfg, self.playout, self.selector, self.store = cfg, playout, selector, store
        if storage is None:
            from storage import get_storage
            storage = get_storage()
        self.storage = storage            # media storage for rendered segments (ENG-098)
        self.published = 0
        self.publish_failures = 0
        self.clock, self.renderer, self.weather, self.requests = clock, renderer, weather, requests
        self.registry, self.news, self.trivia, self.guard = registry, news, trivia, guard
        self.now_fn = now_fn
        self.recent_lines: deque[str] = deque(maxlen=5)
        self.recent_items: deque[dict] = deque(maxlen=12)
        self.pending: deque[PendingSlot] = deque()
        self.errors = 0
        self.template_fallbacks = 0
        self.rendered_by_kind: Counter = Counter()
        self.started = time.time()
        self._low_warned = 0.0
        self._last_scan = 0.0
        self._last_janitor = 0.0
        self._adopted = False             # Liquidsoap queue from a previous run taken over (Playout.adopt)
        self._rj_off_mode: str | None = None   # safe mode / RJ muted last enforced on the queue
        self._last_rundown = 0.0
        self._rundown: list[dict] = []
        self._last_disclosure: dt.datetime | None = None
        self.last_track: rj.Track | None = None       # last song scheduled (for back-announces)
        self._reserved: rj.Track | None = None        # song already teased by a show segment
        self.liquidsoap_ok = True      # last known result of talking to Liquidsoap (shown in status.json)
        self.qa_failures = 0
        self._promo_history: deque[str] = deque(maxlen=50)   # produced promos, most recent last
        self._timed_done: set[dt.datetime] = set()            # hard-timed boundaries already served
        self._timed_now: set[dt.datetime] = set()             # boundaries to serve now (could not fill)
        # MUSIC_SOURCE=feed (see feed.py): FeedWatcher, next break due (epoch s), the prepared break
        self.feed = feed
        self._feed_due: float | None = None
        self._feed_slot: PendingSlot | None = None
        self._feed_prev: str | None = None       # raw feed title the prepared break back-announces
        self._feed_kind_i = 0
        self._feed_kinds = [k.strip() for k in cfg.feed_break_kinds.split(",")
                            if k.strip() in SPOKEN_KINDS | {"jingle"} and k.strip() != "news"]
        # MUSIC_SOURCE=select (programs/onair.py): AI talk -> picked songs -> bed while waiting
        self.onair = onair
        self._sel_last_kind: str | None = None          # "program_talk" | "song" (last item we pushed)
        self._sel_talk_program: str | None = "__start__"  # program the last talk was for (start: none yet)
        self._sel_force_talk = False                    # admin/RJ pressed "AI talk now"
        self._sel_task: asyncio.Task | None = None      # talk being rendered in the background
        self._sel_task_pid: str | None = None
        self._sel_prepared: tuple[str | None, PendingSlot, float] | None = None   # (program, slot, made at)
        self._sel_published: dict = {}
        self._sel_published_at = 0.0
        self._sel_songs_since_talk = 0                  # songs aired since the last AI talk
        self._sel_task_kind = "program_talk"
        # MUSIC_SOURCE=mirror (feed.LiveSignal): per-program state, reset when the program slot changes
        self.signal = signal
        self._mx_slot: str | None = None                # "<program>@<date>T<start>" of the slot in progress
        self._mx_phase = "intro"                        # intro | first_song | link | songs (schedule fallback)
        self._mx_talks_in_row = 0
        self._mx_last_talk_at: float | None = None
        self._mx_played: set[int] = set()                # track ids played in this slot (no repeats)
        self._mx_last_song: dict | None = None
        self._mx_outro_done = False
        self._mx_seen_changes = 0
        self._mx_flip_pending = False                   # MIRROR_SYNC=immediate: live RJ started, talk not yet in
        self._mx_intro_done_slot: str | None = None
        # AIRJ-127: automatic AI-RJ takeover (takeover.py), persisted in settings `takeover_state`
        from takeover import Takeover, TakeoverConfig
        self.takeover = Takeover(TakeoverConfig.from_env())
        self._to_restored = False
        self._to_saved: dict | None = None
        self._to_last_desired: str | None = None
        self._bridge: dict | None = None                # {"slot", "task", "items"}: bridge line rendered ahead
        self._to_clock = time.time                      # epoch seconds for the takeover (tests inject a clock)
        if onair is not None and signal is not None:
            try:
                self._mx_intro_done_slot = onair.get_setting("mirror_intro_done")
            except Exception:
                log.exception("could not read the mirror intro marker")
        self._sel_recent: deque[int] = deque(maxlen=40)  # recently auto-picked track ids (no quick repeats)
        if onair is not None:
            try:
                onair.finish_stale_playing()
            except Exception:
                log.exception("could not tidy the play queue")
        if hasattr(playout, "on_start"):
            playout.on_start, playout.on_end = self._on_air, self._off_air
            playout.on_lost = self._lost

    # ---- helpers ------------------------------------------------------------ #

    def safe_mode(self) -> bool:
        return (self.cfg.data_dir / "SAFE_MODE").exists()

    def mute_rj(self) -> bool:
        """`touch $DATA_DIR/MUTE_RJ`: music, jingles and produced promos keep playing; no spoken items
        are generated (no LLM/TTS calls). Already-queued items still play (skip them if needed)."""
        return (self.cfg.data_dir / "MUTE_RJ").exists()

    def _db(self, method: str, *args, **kw):
        """Call an optional Store method; audit failures never stop the music."""
        fn = getattr(self.store, method, None)
        if fn is None:
            return None
        try:
            return fn(*args, **kw)
        except Exception:
            log.exception("store.%s failed", method)
            return None

    def _create_takes(self, param: str) -> bool:
        """Whether Store.create_segment accepts `param` (the ENG-045 audit columns)."""
        try:
            import inspect
            return param in inspect.signature(self.store.create_segment).parameters
        except (AttributeError, TypeError, ValueError):
            return False

    def _item(self, kind, path, dur, title, artist, track=None, script=None, info=None) -> PlannedItem:
        return PlannedItem(path=path, title=title, artist=artist, kind=kind, duration_s=dur, script=script,
                           track_path=str(track.path) if track else None, info=info or {})

    def _program(self, air_at: dt.datetime):
        return self.registry.active_program(air_at) if self.registry is not None else None

    def _host(self, program) -> str:
        if self.registry is not None and program is not None:
            return self.registry.persona_for(program).name
        return "RJ Nila"

    def _pick(self, need_intro: bool, air_at: dt.datetime, params: dict | None = None, request: dict | None = None):
        """Requested song if it matches the catalogue (ENG-071), else the song a show teased, else the selector."""
        params = params or {}
        track = None
        if request and request.get("song_query"):
            track = match_track(request["song_query"], self.selector.tracks)
            if track is not None and need_intro and track.intro_ms < MIN_INTRO_MS:
                track = None
        if track is None and self._reserved is not None:
            track, self._reserved = self._reserved, None
        if track is None:
            kw = {"air_at": air_at}
            if params.get("category"):
                kw["category"] = params["category"]
            if params.get("target_duration_s"):
                kw["target_duration_s"] = params["target_duration_s"]
            track = self.selector.pick(need_intro=need_intro, **kw)
        self.selector.record(track, air_at=air_at)
        return track

    def _ctx(self, kind, air_at, program, *, next_track=None, prev_track=None, dedication=None, news=None,
             trivia=None, extra=None) -> dict:
        station = self.registry.station if self.registry is not None else None
        # persona version for this script (ENG-061): pinned or A/B-assigned per program + air time
        ver = (self.registry.persona_version_for(program, air_at.isoformat(timespec="seconds"))
               if self.registry is not None and program is not None and hasattr(self.registry, "persona_version_for")
               else None)
        host = (self.registry.persona_for(program, ver).name if ver else self._host(program)) if program else None
        ctx = builder.build(kind, air_at=air_at, next_track=next_track, prev_track=prev_track, weather=self.weather,
                            news=news, trivia=trivia, dedication=dedication, recent_lines=list(self.recent_lines),
                            station=station, program=program, persona_name=host, extra=extra)
        if ver and isinstance(ctx.get("program"), dict):
            ctx["program"]["persona_version"] = ver      # PersonaLLM + the segment audit row read it
        self._persona_version = ver                      # also on a QA-failed row (_render has no ctx)
        return ctx

    def _note_script(self, rep: dict, kind: str) -> None:
        self.rendered_by_kind[kind] += 1
        if "template-fallback" in str(rep.get("llm", "")):
            self.template_fallbacks += 1
        text = rep.get("script")
        if text:
            self.recent_lines.append(text)
            if self.guard:
                self.guard.accepted(text)
        self._db("record_usage", "script", str(rep.get("llm", "unknown")), 1)
        tokens = rep.get("llm_tokens") or {}
        model = str(getattr(getattr(self.renderer, "llm", None), "model", None) or rep.get("llm", "unknown"))
        for k in ("input", "output"):     # ENG-105: LLM tokens per model
            if tokens.get(k):
                self._db("record_usage", f"llm_tokens_{k}", model, tokens[k])
        engine = str(rep.get("tts_engine", "unknown"))
        hit = rep.get("tts_cache") or {}
        if hit.get("hits"):               # ENG-105: voice reused from the TTS cache, no vendor characters
            self._db("record_usage", "tts_cache_hit", engine, hit["hits"])
            self._db("record_usage", "tts_chars_saved", engine, hit.get("chars", 0))
        if text:
            self._db("record_usage", "tts_chars", engine, max(0, len(text) - hit.get("chars", 0)))

    def _qa(self, path: Path, kind: str, rep: dict | None = None) -> list[str]:
        """Audio QA hard checks (ENG-132): loudness, peaks, clipping, dead air, length, ducking."""
        if not Path(path).exists():          # nothing rendered here (test doubles); nothing to measure
            return []
        try:
            from audio.qa import qa_problems, report_problems
            problems = qa_problems(path, kind=kind) + report_problems(rep)
        except Exception as e:
            problems = [f"QA could not measure the audio: {e}"]
        if problems:
            log.warning("audio QA %s %s: %s", kind, Path(path).name, problems)
        return problems

    def _render(self, kind: str, fn, *, qa_kind: str | None = None, program=None) -> tuple[Path, float, dict]:
        """Render + QA gate (ENG-132). With AUDIO_QA_GATE on (default) a segment failing a hard check is
        rendered once more; a second failure is audited as a `failed` segment and raises QAFailed, so the
        caller airs music or a pre-recorded fallback clip instead. With the gate off, problems are only
        recorded in the segment's info."""
        path, dur, rep = fn()
        problems = self._qa(path, qa_kind or kind, rep)
        if problems and self.cfg.qa_gate:
            log.warning("%s failed audio QA (%s) -> regenerating once", kind, "; ".join(problems))
            first = problems
            path, dur, rep = fn()
            problems = self._qa(path, qa_kind or kind, rep)
            if problems:
                self.qa_failures += 1
                self._db("create_segment", kind, rep.get("script", ""), program=program.id if program else None,
                         status="failed", info={**rep, "qa": problems, "qa_first_attempt": first,
                                                **({"persona_version": v} if (v := getattr(self, "_persona_version", None))
                                                   else {})},
                         file=str(path), duration_s=dur)
                raise QAFailed(f"{kind} failed audio QA twice: {'; '.join(problems)}")
            rep = {**rep, "qa_regenerated": first}
        return path, dur, {**rep, "qa": problems}

    def _segment(self, kind: str, path: Path, dur: float, rep: dict, ctx: dict, program, air_at, request=None) -> dict:
        """Audit row for a spoken item (ENG-045) + moderation verdict; returns extra item info."""
        status = "pending_review" if program is not None and program.needs_approval else "approved"
        ver = (ctx.get("program") or {}).get("persona_version") if isinstance(ctx, dict) else None
        if ver and "persona_version" not in rep:
            rep = {**rep, "persona_version": ver}         # ENG-061: compare A/B results per version
        if "qa" not in rep:
            rep = {**rep, "qa": self._qa(path, kind, rep)}
        audit = {k: rep[k] for k in ("llm_model", "tts_voice", "ssml") if rep.get(k)}
        direct = audit if self._create_takes("ssml") else {}
        seg_id = self._db("create_segment", kind, rep.get("script", ""), program=program.id if program else None,
                          context=ctx, status=status, info=rep, file=str(path), duration_s=dur, air_at=air_at,
                          **direct)
        if seg_id and audit and not direct:          # older Store: fill the audit columns afterwards
            self._db("update_segment", seg_id, **audit)
        if seg_id and self.guard is not None and rep.get("script"):
            res = self.guard.moderate(rep["script"])
            if res is not None:
                self._db("log_moderation", "segment", seg_id, flagged=res.flagged, categories=res.categories,
                         provider=res.provider, text=rep["script"])
        info = dict(rep)
        if seg_id:
            info["segment_id"] = seg_id
        if request:
            info["request_id"] = request.get("id")
        return info

    def _next_dedication(self):
        if self.requests is None:
            return None, None
        ded = self.requests.next_approved()
        return ded, (getattr(self.requests, "last", None) if ded else None)

    def _next_slot(self, air_at: dt.datetime) -> tuple[str, dict, bool]:
        """(kind, params, needs_track): a hard-timed slot when one is due, else the YAML clock or the
        legacy pattern clock."""
        timed = self._timed_slot(air_at)
        if timed is not None:
            return timed
        if (self.cfg.disclosure_every_min and self.registry is not None and not self.safe_mode()
                and not self.mute_rj()
                and (self._last_disclosure is None
                     or (air_at - self._last_disclosure).total_seconds() >= self.cfg.disclosure_every_min * 60)):
            self._last_disclosure = air_at
            return "disclosure", {}, False
        if hasattr(self.clock, "next_slot"):
            cond = {"weather_available": bool(self.weather and self.weather.get()), "has_dedication": self._has_dedication()}
            slot = self.clock.next_slot(air_at, cond)
            return slot.kind, dict(slot.params or {}), slot.needs_track
        kind = self.clock.next()
        return kind, {}, kind not in NON_TRACK_KINDS

    def _has_dedication(self) -> bool:
        reqs = self._db("requests", "approved", 1)
        return bool(reqs)

    def _timed_kinds(self) -> set[str]:
        """Hard-timed kinds that can air now: news only when the feed is enabled (ENG-056)."""
        if self.safe_mode() or self.mute_rj():
            return set()
        return {"news"} if self.news is not None and getattr(self.news, "enabled", False) else set()

    def _timed_slot(self, air_at: dt.datetime):
        """A hard-timed slot (schedule.yaml `timed:`) due at air_at, or a `fill` slot that brings the
        music up to its boundary, or None."""
        kinds = self._timed_kinds()
        if not kinds or not hasattr(self.clock, "next_timed"):
            return None
        due = self.clock.next_timed(air_at - dt.timedelta(seconds=TIMED_ON_TIME_S), kinds=kinds)
        if due is None:
            return None
        slot, at = due
        self._timed_done = {t for t in self._timed_done if t > air_at - dt.timedelta(hours=2)}
        if at in self._timed_done:
            return None
        gap = (at - air_at).total_seconds()
        if gap <= TIMED_ON_TIME_S or at in self._timed_now:
            self._timed_done.add(at)
            self._timed_now.discard(at)
            return slot.kind, dict(slot.params), bool(slot.params.get("track", True))
        if gap <= TIMED_FILL_S:
            return "fill", {"until": at, "gap_s": gap, "for": slot.kind}, True
        return None

    # ---- slot building (blocking; runs in a worker thread) ---------------- #

    def build_slot(self, kind: str, air_at: dt.datetime, params: dict | None = None,
                   needs_track: bool | None = None) -> list[PlannedItem]:
        return self._build(kind, air_at, params or {}, needs_track).items

    def _build(self, kind: str, air_at: dt.datetime, params: dict, needs_track: bool | None) -> PendingSlot:
        """Items for one clock slot. Never raises because of LLM/TTS trouble."""
        if needs_track is None:
            needs_track = kind not in NON_TRACK_KINDS
        if self.safe_mode():
            kind, needs_track = "plain", True
        program = self._program(air_at)
        approval = bool(program is not None and program.needs_approval)
        if self.mute_rj() and kind not in ("plain", "jingle", "fill"):
            # Mute RJ: produced audio only. Station IDs become a jingle, promos a produced promo, every
            # other spoken / show slot a song (or nothing when the slot carried no song).
            if kind == "station_id":
                kind = "jingle"
            elif kind == "promo":
                item = self._produced_promo(params)
                return PendingSlot(([item] if item else []) + self._song_only(air_at, params, needs_track))
            else:
                kind = "plain" if needs_track or kind in ("show", "link", "break") else "none"
            if kind == "none":
                return PendingSlot([])
        if kind == "plain":
            track = self._pick(False, air_at, params)
            self.last_track = track
            return PendingSlot([self._song(track)])
        if kind == "fill":
            return PendingSlot(self._fill(air_at, params))
        if kind in ("link", "break"):
            return PendingSlot(self._link_or_break(kind, air_at, params, program), approval)
        if kind == "jingle":
            try:
                p, d = self.renderer.jingle()
                return PendingSlot([self._item("jingle", p, d, "Station jingle", self._station_name())])
            except Exception as e:
                log.warning("jingle unavailable: %s", e)
                return PendingSlot([])
        if kind == "show":
            return PendingSlot(self._show(air_at, params, program), approval)
        if kind in SPOKEN_KINDS:
            return PendingSlot(self._spoken(kind, air_at, params, program, needs_track), approval)
        log.warning("unknown slot kind %r -> plain song", kind)
        return self._build("plain", air_at, {}, True)

    def _station_name(self) -> str:
        return self.registry.station_name if self.registry is not None else "AI-RJ Radio"

    def _song(self, track) -> PlannedItem:
        p, d = self.renderer.plain(track)
        return self._item("plain", p, d, track.title, track.artist, track)

    def _link_or_break(self, kind, air_at, params, program) -> list[PlannedItem]:
        dedication, request = self._next_dedication()
        track = self._pick(kind == "link", air_at, params, request)
        prev, self.last_track = self.last_track, track
        if kind == "link" and track.intro_ms < MIN_INTRO_MS:
            kind = "break"                      # not enough intro to talk over
        ctx = self._ctx(kind, air_at, program, next_track=track, prev_track=prev, dedication=dedication)
        try:
            if kind == "link":
                path, dur, rep = self._render("link", lambda: self.renderer.link(track, ctx), program=program)
                self._note_script(rep, kind)
                info = self._segment(kind, path, dur, rep, ctx, program, air_at, request)
                return [self._item("link", path, dur, track.title, track.artist, track, rep["script"], info)]
            bpath, bdur, rep = self._render("break", lambda: self.renderer.brk(ctx), program=program)
            self._note_script(rep, kind)
            info = self._segment("break", bpath, bdur, rep, ctx, program, air_at, request)
            return [self._item("break", bpath, bdur, "On-air break", self._host(program), None, rep["script"], info),
                    self._song(track)]
        except Exception:
            self.errors += 1
            log.exception("render failed for %s slot (%s) -> falling back", kind, track.title)
            if request:
                self._db("set_request_status", request["id"], "approved", note="render failed; retry later")
        clip = self.renderer.generic_fallback("break") if hasattr(self.renderer, "generic_fallback") else None
        items = []
        if clip:
            items.append(self._item("break", clip, rj.duration_s(clip), "On-air break", self._host(program), None,
                                    None, {"generic_fallback": True}))
        return items + [self._song(track)]

    # ---- promos (ENG-037) ------------------------------------------------------ #

    def _sponsor_text(self, sponsor) -> str:
        """Sponsor copy as aired: paid reads carry the spoken 'sponsored by' label (ENG-102)."""
        label = self.registry.station.get("sponsor_label") if self.registry is not None else None
        return sponsor.on_air_text(label) if hasattr(sponsor, "on_air_text") else sponsor.text

    def _paid_sponsor(self, air_at, program):
        """A paid sponsor read (sponsors.yaml kind != house) due this hour within its cap, sharing the
        registry's per-hour play counter (so show sponsor blocks and promo slots respect one cap)."""
        reg = self.registry
        plays = getattr(reg, "_sponsor_plays", None) if reg is not None else None
        if plays is None:
            return None
        hour, pid = air_at.strftime("%Y-%m-%d %H"), program.id if program else None
        due = [s for s in reg.sponsors if s.kind != "house" and s.active(air_at.date(), pid)
               and plays.get((s.id, hour), 0) < s.max_per_hour]
        if not due:
            return None
        pick = min(due, key=lambda s: plays.get((s.id, hour), 0))
        plays[(pick.id, hour)] = plays.get((pick.id, hour), 0) + 1
        return pick

    def _produced_promo(self, params: dict) -> PlannedItem | None:
        """Next produced promo from the pool (data/promos[/<pool>]): never-played files first, then the
        one played longest ago, so the pool rotates without back-to-back repeats."""
        if not hasattr(self.renderer, "promo_files"):
            return None
        pool = str(params.get("pool") or DEFAULT_PROMO_POOL)
        files = self.renderer.promo_files(pool)
        if not files:
            return None
        hist = list(self._promo_history)
        last_seen = {name: i for i, name in enumerate(hist)}
        fresh = [f for f in files if f.name not in last_seen]
        src = random.choice(fresh) if fresh else min(files, key=lambda f: last_seen[f.name])
        try:
            path, dur = self.renderer.produced(src, "promo")
        except Exception:
            log.exception("produced promo %s unavailable", src.name)
            return None
        self._promo_history.append(src.name)
        return self._item("promo", path, dur, "House promo", self._station_name(), None, None,
                          {"produced": True, "pool": pool, "promo_file": src.name, "play_kind": "ad"})

    # ---- hard-timed slots ----------------------------------------------------- #

    def _fill(self, air_at, params) -> list[PlannedItem]:
        """Music up to a hard-timed boundary: a song chosen for the gap (faded out on the boundary when
        longer), or an instrumental bed for a short gap. If nothing fits, the timed item airs now."""
        gap, until = float(params["gap_s"]), params["until"]
        try:
            if gap >= MIN_FILL_SONG_S:
                track = self._pick(False, air_at, {"target_duration_s": gap})
                self.last_track = track
                item = self._song(track)
                if item.duration_s > gap + 0.5 and hasattr(self.renderer, "trimmed"):
                    p, d = self.renderer.trimmed(track, gap)
                    item = self._item("plain", p, d, track.title, track.artist, track,
                                      info={"faded_for": params.get("for"), "full_s": round(item.duration_s, 1)})
                return [item]
            if hasattr(self.renderer, "filler"):
                p, d = self.renderer.filler(gap)
                return [self._item("filler", p, d, "Station music", self._station_name(), None, None,
                                   {"filler_for": params.get("for")})]
        except Exception:
            log.exception("could not fill %.0fs before the %s slot", gap, params.get("for"))
        self._timed_now.add(until)                # nothing fits: air the timed item a little early
        return []

    # ---- spoken slots ----------------------------------------------------------- #

    def _spoken(self, kind, air_at, params, program, needs_track) -> list[PlannedItem]:
        request = dedication = news = trivia = None
        extra: dict = {}
        verbatim = None
        if kind == "dedication":
            dedication, request = self._next_dedication()
            if not dedication:
                return self._song_only(air_at, params, needs_track)
        if kind == "news":
            if not params.get("timed"):
                log.info("news slot in the clock cycle ignored: news only airs at its timed slot")
                return self._song_only(air_at, params, needs_track)
            feed = self.news
            news = (feed.brief() if hasattr(feed, "brief") else feed.headlines()) if feed else []
            if not news:
                return self._song_only(air_at, params, needs_track)
        if kind == "promo":
            sponsor = self._paid_sponsor(air_at, program)
            if sponsor is None:
                item = self._produced_promo(params)
                if item is not None:
                    return [item] + self._song_only(air_at, params, needs_track)
                # empty pool: voice a house read instead (sponsors.yaml, capped per hour)
                sponsor = self.registry.next_sponsor(air_at, program.id if program else None) if self.registry else None
            if sponsor is None:
                return self._song_only(air_at, params, needs_track)
            extra["promo"] = {"name": sponsor.name, "text": self._sponsor_text(sponsor), "id": sponsor.id,
                              "sponsored": sponsor.paid}
            verbatim = extra["promo"]["text"]
        if kind == "disclosure":
            line = (self.registry.station.get("disclosure_line") if self.registry else None) or \
                f"You're listening to {self._station_name()}. Your host is an AI voice."
            extra["disclosure_line"] = verbatim = line
            self._last_disclosure = air_at
        track = None
        if needs_track:
            track = self._pick(False, air_at, params, request)
        if kind == "trivia":
            trivia = self.trivia.pick(air_at.date(), track) if self.trivia else (track.facts[:1] if track else [])
            if not trivia:
                return [self._song(track)] if track else []
        prev = self.last_track
        if track is not None:
            self.last_track = track
        if kind == "back_announce" and track is not None and self._outro_ok(track):
            return self._outro_back_announce(track, air_at, program)
        if kind == "back_announce" and prev is None:
            return [self._song(track)] if track else []
        ctx = self._ctx(kind, air_at, program, next_track=track, prev_track=prev, dedication=dedication, news=news,
                        trivia=trivia, extra=extra)
        items: list[PlannedItem] = []
        try:
            path, dur, rep = self._render(kind, lambda: self.renderer.spoken(
                kind, ctx, verbatim=verbatim, bed=kind in ("news", "promo", "trivia"), stinger=kind == "station_id"),
                program=program)
            self._note_script(rep, kind)
            info = self._segment(kind, path, dur, rep, ctx, program, air_at, request)
            promo = extra.get("promo") or {}
            if kind == "promo":
                info["play_kind"] = "ad"
                if promo.get("sponsored"):
                    info["sponsored"] = promo.get("id")      # paid read: labelled in play_log / now-playing
            title = {"station_id": self._station_name(),
                     "promo": (f"Sponsored: {promo.get('name')}" if promo.get("sponsored")
                               else promo.get("name", "Promo"))}.get(kind, kind.replace("_", " ").title())
            items.append(self._item(kind, path, dur, title, self._host(program), None, rep["script"], info))
        except Exception:
            self.errors += 1
            log.exception("render failed for %s segment -> skipped", kind)
            if request:
                self._db("set_request_status", request["id"], "approved", note="render failed; retry later")
            if kind == "station_id":
                try:
                    p, d = self.renderer.jingle()
                    items.append(self._item("jingle", p, d, "Station jingle", self._station_name()))
                except Exception:
                    pass
        if track is not None:
            items.append(self._song(track))
        return items

    def _outro_ok(self, track) -> bool:
        from segments.back_announce import MIN_OUTRO_MS
        return hasattr(self.renderer, "back_announce") and (getattr(track, "outro_ms", 0) or 0) >= MIN_OUTRO_MS

    def _outro_back_announce(self, track, air_at, program) -> list[PlannedItem]:
        """ENG-036: `track` airs with the back-announce voiced over its own outro; the song it teases is
        chosen now and plays in the next song slot (like a show's closing tease)."""
        song_s = float(getattr(track, "duration_s", 0) or 240.0)
        talk_at = air_at + dt.timedelta(seconds=max(0.0, song_s - track.outro_ms / 1000))
        nxt_at = air_at + dt.timedelta(seconds=song_s)
        nxt = self.selector.pick(need_intro=False, air_at=nxt_at)
        ctx = self._ctx("back_announce", talk_at, program, next_track=nxt, prev_track=track)
        try:
            path, dur, rep = self._render("back_announce", lambda: self.renderer.back_announce(track, ctx),
                                          qa_kind="link", program=program)
        except Exception:
            self.errors += 1
            log.exception("back-announce over the outro of %s failed -> plain song", track.title)
            return [self._song(track)]
        self._reserved = nxt
        self.selector.record(nxt, air_at=nxt_at)
        self._note_script(rep, "back_announce")
        info = self._segment("back_announce", path, dur, rep, ctx, program, air_at)
        return [self._item("back_announce", path, dur, track.title, track.artist, track, rep["script"], info)]

    def _song_only(self, air_at, params, needs_track) -> list[PlannedItem]:
        if not needs_track:
            return []
        track = self._pick(False, air_at, params)
        self.last_track = track
        return [self._song(track)]

    def _show_target(self, air_at: dt.datetime, target: float) -> float:
        """Stretch/shrink show segments so the hour ends on the hour (each show ±30 %)."""
        durs = [t.duration_s for t in self.selector.tracks if getattr(t, "duration_s", 0)] or [240.0]
        song = sum(durs) / len(durs)
        top = (air_at + dt.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        remaining = (top - air_at).total_seconds()
        pairs = max(1, round(remaining / (target + song)))
        return max(0.7 * target, min(1.3 * target, remaining / pairs - song))

    def _show(self, air_at, params, program) -> list[PlannedItem]:
        """Long-form RJ segment (ENG-077): blocks from the program's show format, over a bed, fitted to time.
        The next song is chosen now so the closing tease names it; it airs in the following slot."""
        if program is not None and params.get("program") and self.registry is not None:
            program = self.registry.program(params["program"]) or program
        target = float(params.get("duration_s") or (program.show_target_s if program else 300))
        if params.get("align_to_hour", True):
            target = self._show_target(air_at, target)
        from programs.registry import ShowBlock
        blocks = (program.show_blocks if program and program.show_blocks
                  else [ShowBlock(b, s) for b, s in DEFAULT_SHOW_BLOCKS])
        scale = target / max(1.0, sum(b.seconds for b in blocks))
        blocks = [ShowBlock(b.id, b.seconds * scale, b.optional, b.prompt) for b in blocks]
        prev = self.last_track
        nxt = self.selector.pick(need_intro=False, air_at=air_at + dt.timedelta(seconds=target))
        topics = self.registry.topics_for(program) if (self.registry is not None and program) else []
        topic = random.choice(topics) if topics else "Music that makes your day"
        state = {"request": None}

        def make_ctx(block, previous):
            extra = {"block": {"id": block.id, "prompt": block.prompt}, "previous_blocks": previous, "topic": topic}
            dedication = trivia = None
            if block.id == "listener_corner":
                if "dedication" not in state:          # a QA re-render reuses the same request
                    state["dedication"], state["request"] = self._next_dedication()
                dedication = state["dedication"]
                if not dedication:
                    return None
            if block.id == "sponsor":
                if "sponsor" not in state:             # ... and the same sponsor (counted once)
                    state["sponsor"] = (self.registry.next_sponsor(air_at, program.id if program else None)
                                        if self.registry else None)
                sp = state["sponsor"]
                if sp is None:
                    return None
                extra["promo"] = {"name": sp.name, "text": self._sponsor_text(sp), "id": sp.id, "sponsored": sp.paid}
            if block.id == "trivia":
                trivia = self.trivia.pick(air_at.date(), nxt) if self.trivia else list(nxt.facts[:1])
                if not trivia:
                    return None
            return self._ctx("show_block", air_at, program, next_track=nxt, prev_track=prev, dedication=dedication,
                             trivia=trivia, extra=extra)

        base = self._ctx("show", air_at, program, next_track=nxt, prev_track=prev)
        try:
            path, dur, rep = self._render("show", lambda: self.renderer.show(blocks, make_ctx, base, target),
                                          program=program)
        except Exception:
            self.errors += 1
            log.exception("show segment failed -> music instead")
            if state["request"]:
                self._db("set_request_status", state["request"]["id"], "approved", note="render failed")
            return []
        self._reserved = nxt                      # the next song slot plays the teased song
        self.selector.record(nxt, air_at=air_at + dt.timedelta(seconds=dur))
        self._note_script(rep, "show")
        info = self._segment("show", path, dur, rep, base, program, air_at, state["request"])
        title = f"{program.name}" if program else "RJ segment"
        return [self._item("show", path, dur, title, self._host(program), None, rep["script"], info)]

    # ---- approval hold + release (ENG-054) --------------------------------- #

    def _approval(self, slot: PendingSlot) -> str:
        """ready | wait | rejected for a held slot."""
        if not slot.needs_approval:
            return "ready"
        states = []
        for sid in slot.segment_ids():
            seg = self._db("get_segment", sid)
            states.append(seg["status"] if seg else "approved")
        if any(s in ("rejected", "failed", "expired") for s in states):
            return "rejected"
        return "ready" if all(s in ("approved", "rendered", "queued") for s in states) else "wait"

    def _regenerate(self, item: PlannedItem) -> PlannedItem:
        """Producer sent a segment back with feedback (admin "regenerate"): rewrite it with the feedback
        in the prompt and return it to the review queue."""
        sid = item.info.get("segment_id")
        seg = self._db("get_segment", sid)
        info = (seg or {}).get("info") or {}
        if not seg or seg["status"] != "draft" or not info.get("regenerate"):
            return item
        ctx = {**(seg.get("context") or {}), "producer_feedback": info.get("feedback", "")}
        if item.kind == "back_announce" and item.track_path:        # voiced over the song's outro
            src = Path(item.track_path)
            path, dur, rep = self.renderer.back_announce(rj.load_track(src, src.with_suffix(".json")), ctx)
        elif item.kind in SPOKEN_KINDS:
            path, dur, rep = self.renderer.spoken(item.kind, ctx)
        elif item.kind == "break":
            path, dur, rep = self.renderer.brk(ctx)
        elif item.kind == "link" and item.track_path:
            src = Path(item.track_path)
            track = rj.load_track(src, src.with_suffix(".json"))
            path, dur, rep = self.renderer.link(track, ctx)
        else:                       # a long-form show is re-planned as a whole, not regenerated in place
            self._db("set_segment_status", sid, "rejected", note="regenerate not supported for this kind")
            return item
        new_info = {k: v for k, v in {**info, **rep}.items() if k != "regenerate"}
        self._db("update_segment", sid, script=rep["script"], file=str(path), duration_s=dur, info=new_info)
        self._db("set_segment_status", sid, "pending_review", note="regenerated with producer feedback")
        return PlannedItem(path=path, title=item.title, artist=item.artist, kind=item.kind, duration_s=dur,
                           script=rep["script"], track_path=item.track_path, info=dict(item.info))

    async def _regenerate_held(self) -> None:
        if self.mute_rj():
            return
        for slot in self.pending:
            if slot.needs_approval:
                for i, it in enumerate(slot.items):
                    if it.info.get("segment_id"):
                        try:
                            slot.items[i] = await asyncio.to_thread(self._regenerate, it)
                        except Exception:
                            log.exception("regenerate failed for segment %s", it.info.get("segment_id"))

    def _rerender_edited(self, item: PlannedItem) -> PlannedItem:
        """A producer edited the script: re-voice it exactly as written (still safety-checked)."""
        seg = self._db("get_segment", item.info.get("segment_id"))
        if not seg or not (seg.get("info") or {}).get("needs_render") or item.kind not in SPOKEN_KINDS | {"show", "break"}:
            return item
        ctx = seg.get("context") or {}
        text = seg.get("script") or seg.get("script_text")
        if item.kind == "back_announce" and item.track_path:
            src = Path(item.track_path)
            path, dur, rep = self.renderer.back_announce(rj.load_track(src, src.with_suffix(".json")), ctx,
                                                         verbatim=text)
        else:
            path, dur, rep = self.renderer.spoken(item.kind if item.kind in SPOKEN_KINDS else "promo", ctx,
                                                  verbatim=text)
        self._db("update_segment", item.info["segment_id"], file=str(path), duration_s=dur,
                 info={**(seg.get("info") or {}), "needs_render": False, "rerendered": True})
        return PlannedItem(path=path, title=item.title, artist=item.artist, kind=item.kind, duration_s=dur,
                           script=rep["script"], track_path=item.track_path, info=dict(item.info))

    async def _release(self, buffered: float) -> float:
        """Push held slots in order while they are approved; when the buffer runs low, an unapproved
        slot loses its spoken items (music only) so dead air never waits on a human."""
        while self.pending:
            slot = self.pending[0]
            state = self._approval(slot)
            if state == "wait":
                if buffered >= self.cfg.min_buffer_s:
                    break
                state = "expired"
            if state in ("rejected", "expired"):
                for sid in slot.segment_ids():
                    seg = self._db("get_segment", sid)
                    if seg and seg["status"] not in ("rejected", "failed", "expired"):
                        self._db("set_segment_status", sid, "expired", note="not approved before air time")
                slot.items = [i for i in slot.items if i.kind == "plain"]
                log.warning("held slot %s -> music only", state)
            if self.mute_rj() or self.safe_mode():
                note = "safe mode" if self.safe_mode() else "RJ muted"
                keep = [i for i in slot.items if self._keeps_airing(i, note)]
                for it in slot.items:
                    if it not in keep and it.info.get("segment_id"):
                        self._db("set_segment_status", it.info["segment_id"], "expired", note=note)
                slot.items = keep
            for it in slot.items:
                if it.info.get("segment_id") and slot.needs_approval:
                    it = await asyncio.to_thread(self._rerender_edited, it)
                await self._push(it)
                buffered += it.duration_s
            self.pending.popleft()
        return buffered

    async def _publish(self, it: PlannedItem) -> None:
        """Store a rendered file in media storage (ENG-098) before it is queued. Local backend: nothing to
        do. S3/MinIO: upload, then push the cached copy. Never blocks air: an upload failure is logged
        and the local render is pushed as it is."""
        if self.storage is None or self.storage.name == "local" or it.info.get("object_key"):
            return
        data = self.cfg.data_dir.resolve()
        try:
            src = Path(it.path).resolve()
            if data / "rendered" not in src.parents:
                return                                   # library song or produced asset: already stored
            key = src.relative_to(data).as_posix()       # "rendered/<file>", the DATA_DIR layout
            it.path = await asyncio.to_thread(self.storage.publish, it.path, key)
            it.info["object_key"] = key
            self.published += 1
        except Exception as e:
            self.publish_failures += 1
            log.warning("could not publish %s to %s storage (%s: %s); queuing the local file",
                        Path(it.path).name, self.storage.name, type(e).__name__, e)

    async def _push(self, it: PlannedItem, queue: str | None = None) -> int:
        await self._publish(it)
        rid = await (self.playout.push(it, queue=queue) if queue else self.playout.push(it))
        air_at = self.now_fn() + dt.timedelta(seconds=self.playout.buffered_seconds() - it.duration_s)
        self.store.log(air_at=air_at, item=it)
        if it.info.get("segment_id"):
            self._db("set_segment_status", it.info["segment_id"], "queued")
        self.recent_items.append({"rid": rid, "kind": it.kind, "title": it.title, "artist": it.artist,
                                  "duration_s": round(it.duration_s, 1), "script": it.script})
        log.info("queued rid=%s %-5s %-22s %5.1fs%s", rid, it.kind, it.title[:22], it.duration_s,
                 f'  "{it.script}"' if it.script else "")
        return rid

    # ---- playout callbacks (play log, ENG-045) ------------------------------ #

    def _queue_mark(self, item: PlannedItem, status: str) -> None:
        qid = item.info.get("queue_id")
        if qid and self.onair is not None:
            try:
                self.onair.mark(int(qid), status)
            except Exception:
                log.exception("play queue %s -> %s failed", qid, status)

    def _on_air(self, rid: int, item: PlannedItem) -> None:
        self._queue_mark(item, "playing")
        kind = item.info.get("play_kind") or PLAY_KINDS.get(item.kind, item.kind)
        self._db("log_play", rid=rid, kind=kind, title=item.title, artist=item.artist,
                 track_path=item.track_path, segment_id=item.info.get("segment_id"))
        if item.info.get("segment_id"):
            self._db("set_segment_status", item.info["segment_id"], "aired")
        if item.info.get("request_id"):
            self._db("set_request_status", item.info["request_id"], "aired")

    def _off_air(self, rid: int, item: PlannedItem) -> None:
        self._queue_mark(item, "played")
        self._db("end_play", rid)

    def _lost(self, rid: int, item: PlannedItem) -> None:
        """Pushed but never aired (undecodable, or dropped when Liquidsoap restarted): its segment must
        not stay "queued" forever."""
        self._queue_mark(item, "skipped")
        if item.info.get("segment_id"):
            self._db("set_segment_status", item.info["segment_id"], "expired", note="never aired (lost from the playout queue)")

    # ---- admin commands + urgent inserts ------------------------------------ #

    async def process_commands(self) -> None:
        cdir = self.cfg.data_dir / "commands"
        if not cdir.exists():
            return
        for f in sorted(cdir.glob("*.json")):
            try:
                body = json.loads(f.read_text(encoding="utf-8"))
                cmd = body.get("cmd")
            except Exception:
                body, cmd = {}, None
            f.unlink(missing_ok=True)
            if cmd == "skip" and hasattr(self.playout, "skip"):
                await self.playout.skip()
            elif cmd == "reload_content" and self.registry is not None:
                self.registry.reload()
            elif cmd == "talk_now":
                self._sel_force_talk = True
            elif cmd == "takeover":
                self._takeover_command(body)
            log.info("admin command: %s", cmd)
            self._db("audit", "orchestrator", f"command.{cmd}", {"file": f.name})

    async def process_urgent(self) -> None:
        """Approved urgent announcements from the admin console -> Liquidsoap's priority queue. Under
        SAFE_MODE / MUTE_RJ they stay approved and air once the RJ is back."""
        if self.safe_mode() or self.mute_rj():
            return
        for seg in self._db("segments", "approved", 20) or []:
            if seg.get("kind") != "urgent":
                continue
            now = self.now_fn()
            ctx = self._ctx("promo", now, self._program(now), extra={"promo": {"text": seg.get("script", "")}})
            try:
                path, dur, rep = await asyncio.to_thread(
                    self._render, "urgent", lambda: self.renderer.spoken("promo", ctx, verbatim=seg.get("script")))
            except Exception as e:
                log.error("urgent announcement %s failed: %s", seg["id"], e)
                self._db("set_segment_status", seg["id"], "failed", note=str(e)[:200])
                continue
            self._db("update_segment", seg["id"], file=str(path), duration_s=dur)
            item = self._item("urgent", path, dur, "Announcement", self._station_name(), None, rep["script"],
                              {"segment_id": seg["id"]})
            await self._push(item, queue=self.cfg.urgent_queue)

    # ---- async loop -------------------------------------------------------- #

    def lookahead_s(self) -> float:
        return self.playout.buffered_seconds() + sum(s.duration_s for s in self.pending)

    async def fill_once(self, buffered: float) -> list[PlannedItem]:
        air_at = self.now_fn() + dt.timedelta(seconds=buffered + sum(s.duration_s for s in self.pending))
        kind, params, needs_track = self._next_slot(air_at)    # the RJ announces the time it will AIR
        t0 = time.time()
        slot = await asyncio.to_thread(self._build, kind, air_at, params, needs_track)
        self.pending.append(slot)
        await self._release(buffered)
        log.debug("slot %s built in %.1fs", kind, time.time() - t0)
        return slot.items

    async def tick(self) -> str:
        await self.process_commands()
        if self.registry is not None:
            self.registry.reload_if_changed()
        await self._enforce_rj_off()
        if not self._adopted:
            if hasattr(self.playout, "adopt"):
                adopted = await self.playout.adopt(self._scheduled_item)   # OSError -> run() retries next tick
                self._log_adopted_on_air(adopted)
                self._expire_orphaned_segments()
            self._adopted = True
        await self.playout.refresh()
        await self.process_urgent()
        await self._regenerate_held()
        buffered = self.playout.buffered_seconds()
        buffered = await self._release(buffered)
        self.write_status(buffered)
        if self.feed is not None:
            return await self._feed_tick(buffered)
        if self.signal is not None and self.onair is not None:
            return await self._mirror_tick(buffered)
        if self.onair is not None:
            return await self._select_tick(buffered)
        if buffered < self.cfg.min_buffer_s and time.time() - self._low_warned > 30:
            self._low_warned = time.time()
            log.warning("LOW BUFFER: %.0fs of audio queued (min %.0fs)", buffered, self.cfg.min_buffer_s)
        held = sum(s.duration_s for s in self.pending)
        horizon = self.cfg.target_buffer_s + (self.cfg.review_horizon_s if self.pending else 0)
        if buffered >= self.cfg.target_buffer_s and not (self.pending and buffered + held < horizon):
            return "idle"
        if self.pending and buffered + held >= horizon:
            return "idle"
        self.maybe_rescan()
        await self.fill_once(buffered)
        return "filled"

    # ---- external music feed (MUSIC_SOURCE=feed) ------------------------------ #

    def _build_feed_break(self, air_at: dt.datetime, prev_raw: str | None) -> PendingSlot:
        """One RJ break with no song attached: the next kind of FEED_BREAK_KINDS that yields audio
        (a dedication with nothing approved, or a back-announce with no title, is skipped)."""
        self.last_track = self.feed.track(prev_raw)
        for _ in range(len(self._feed_kinds)):
            kind = self._feed_kinds[self._feed_kind_i % len(self._feed_kinds)]
            self._feed_kind_i += 1
            slot = self._build(kind, air_at, {}, False)
            if slot.items:
                return slot
        return PendingSlot([])

    def _drop_feed_slot(self, note: str) -> None:
        if self._feed_slot is not None:
            for sid in self._feed_slot.segment_ids():
                self._db("set_segment_status", sid, "expired", note=note)
        self._feed_slot = self._feed_prev = None

    async def _feed_tick(self, buffered: float) -> str:
        """Feed mode: Liquidsoap relays the feed whenever its queue is empty and cuts to a queued item
        at once, so an RJ break is queued only when it should air: FEED_BREAK_EVERY_S after the last
        one, at the next song change of the feed (or after FEED_MAX_WAIT_S when no change comes)."""
        now = time.time()
        if self._feed_due is None:
            self._feed_due = now + self.cfg.feed_first_break_s
        await asyncio.to_thread(self.feed.poll)
        if self.safe_mode() or self.mute_rj() or not self._feed_kinds:
            self._drop_feed_slot("safe mode / RJ muted")
            return "idle"
        if buffered > 0.5 or now < self._feed_due:
            return "idle"                        # an RJ item is still queued / on air, or not due yet
        if self._feed_slot is None:              # due: render now, air it at the next song change
            self._feed_prev = self.feed.raw
            self._feed_slot = await asyncio.to_thread(self._build_feed_break, self.now_fn(), self._feed_prev)
        changed = self.feed.changed_since(self._feed_due)
        timed_out = now >= self._feed_due + self.cfg.feed_max_wait_s or not self.feed.has_titles
        if not changed and not timed_out:
            return "idle"
        # The prepared break names the song that was on when it was rendered: re-render when that is
        # not the song that just ended (two changes while waiting), or when no change came at all.
        ended = self.feed.previous if changed else None
        if self._feed_prev != ended and (self._feed_prev or ended):
            self._drop_feed_slot("re-rendered for the song that just ended")
            self._feed_slot = await asyncio.to_thread(self._build_feed_break, self.now_fn(), ended)
        slot = self._feed_slot
        state = self._approval(slot)
        if state == "wait" and not timed_out:
            return "idle"
        if state != "ready":
            self._drop_feed_slot("not approved before air time")
        else:
            for it in slot.items:
                if it.info.get("segment_id") and slot.needs_approval:
                    it = await asyncio.to_thread(self._rerender_edited, it)
                await self._push(it)
            self._feed_slot = self._feed_prev = None
        self._feed_due = time.time() + self.cfg.feed_break_every_s
        return "filled"

    # ---- select flow (MUSIC_SOURCE=select) ------------------------------------- #

    def _build_talk(self, air_at: dt.datetime, program, kind: str = "program_talk") -> PendingSlot:
        """An AI RJ talk for `program`, written by the LLM from the program's script of that kind
        (program_talk / program_intro: 1-2 min; program_link: a short break; program_outro: sign-off)."""
        from programs.onair import render_guidance, spoken_text
        script = self.onair.get_script(program.id if program else None, kind)
        last = self._mx_last_song or {}
        live_title = ""
        if self.signal is not None and self.signal.state == "song":
            live_title = " - ".join(x for x in reversed(self.signal.song()) if x)
        values = {"program_name": program.name if program else self._station_name(),
                  "rj_name": (program.host if program and program.host else self._host(program)),
                  "time": air_at.strftime("%I:%M %p").lstrip("0"), "day": air_at.strftime("%A"),
                  "station_name": self._station_name(), "mood": last.get("folder") or "",
                  "song_title": last.get("title") or "", "artist": last.get("artist") or "", "live_title": live_title}
        extra = {"script_guidance": render_guidance(script["guidance"], values), "tone": script["tone"],
                 "language_style": script["language_style"], "emotion": script.get("emotion") or "warm"}
        prev = None
        if kind == "program_link" and last.get("title"):
            prev = rj.Track(title=last["title"], artist=last.get("artist") or "", path=Path(last.get("path") or "song"),
                            intro_ms=0)
        ctx = self._ctx(kind, air_at, program, prev_track=prev, extra=extra)
        verbatim = None
        if script.get("read_as_written"):
            verbatim = spoken_text(self._next_part(program, kind, script["guidance"], air_at), values)
        # a script read word for word has its own length: QA it as plain voice, not against the talk range
        path, dur, rep = self._render(kind, lambda: self.renderer.spoken(kind, ctx, verbatim=verbatim,
                                                                       bed=kind != "program_link"),
                                      qa_kind="script_read" if verbatim else None, program=program)
        self._note_script(rep, kind)
        info = self._segment(kind, path, dur, rep, ctx, program, air_at)
        title = program.name if program else self._station_name()
        return PendingSlot([self._item(kind, path, dur, title, self._host(program), None, rep["script"], info)])

    def _next_part(self, program, kind: str, text: str, air_at: dt.datetime) -> str:
        """A word-for-word link script can hold several talks separated by a "---" line: each link of a slot
        reads the next one in order (from the first again when they run out). Intro / outro: the whole text."""
        from programs.script_gen import split_parts
        parts = split_parts(text) if kind == "program_link" else []
        if len(parts) < 2:
            return text
        key = self._slot_key(program, air_at) or "station"
        seen = getattr(self, "_link_parts", None)
        if seen is None or seen.get("key") != key:
            seen = self._link_parts = {"key": key, "n": 0}
        part = parts[seen["n"] % len(parts)]
        seen["n"] += 1
        return part

    def _sel_start_talk(self, air_at: dt.datetime, program, kind: str = "program_talk") -> None:
        """Render the next talk in a worker thread; the tick never waits for the LLM / TTS."""
        if self._sel_task is not None:
            return
        self._sel_task_pid = program.id if program else None
        self._sel_task_kind = kind
        self._sel_task = asyncio.create_task(asyncio.to_thread(self._build_talk, air_at, program, kind))

    def _sel_collect(self) -> None:
        if self._sel_task is None or not self._sel_task.done():
            return
        task, pid, kind, self._sel_task = self._sel_task, self._sel_task_pid, self._sel_task_kind, None
        try:
            self._sel_prepared = (pid, task.result(), time.time(), kind)
        except Exception:
            self.errors += 1
            log.exception("AI RJ %s for %s failed -> songs / bed instead", kind, pid)
            # never retry in a loop: count it as done for this program (fallback: play the next song)
            self._sel_last_kind, self._sel_talk_program, self._sel_force_talk = "program_talk", pid, False
            self._sel_songs_since_talk = 0
            if self.signal is not None:
                self._mx_after_talk(kind, failed=True)

    def _sel_take(self, pid: str | None, kind: str | None = None) -> PendingSlot | None:
        """The prepared talk when it is for `pid` (and `kind`) and fresh (its time check is still right)."""
        if self._sel_prepared is None:
            return None
        ppid, slot, made, pkind = self._sel_prepared
        if ppid == pid and (kind is None or pkind == kind) and time.time() - made < 600:
            self._sel_prepared = None
            return slot
        for sid in slot.segment_ids():
            self._db("set_segment_status", sid, "expired", note="talk prepared for another program / too old")
        self._sel_prepared = None
        return None

    @staticmethod
    def _talk_every(program) -> int:
        n = getattr(program, "talk_every_n_songs", None) if program is not None else None
        return max(1, int(n)) if n else SELECT_TALK_EVERY

    def _auto_song(self, program) -> dict | None:
        """A random song from the program's mood folder, avoiding the ones played recently."""
        folder = getattr(program, "music_folder", None) if program is not None else None
        if not folder:
            return None
        songs = self.onair.songs(folder=folder, limit=2000)
        if not songs:
            return None
        recent = set(list(self._sel_recent)[-max(1, len(songs) // 2):])
        pool = [s for s in songs if s["id"] not in recent] or songs
        pick = random.choice(pool)
        self._sel_recent.append(pick["id"])
        return {**pick, "requested_by": f"auto:{folder}"}

    def _song_item(self, q: dict) -> PlannedItem:
        dur = float(q.get("duration_s") or 0)
        if dur <= 0:
            try:
                dur = rj.duration_s(Path(q["path"]))
            except Exception:
                dur = 240.0
        info = {"select": True, "requested_by": q.get("requested_by")}
        if not str(q.get("requested_by") or "").startswith("auto:"):
            info["queue_id"] = q["id"]                   # picked in the console (play_queue row)
        else:
            info["auto_folder"] = q["requested_by"][5:]
        return PlannedItem(path=Path(q["path"]), title=q["title"], artist=q.get("artist") or "", kind="plain",
                           duration_s=dur, track_path=q["path"], info=info)

    def _sel_publish(self, state: str, program, playing: PlannedItem | None, extra: dict | None = None) -> None:
        """Flow state for the API / consoles (settings `onair_state`), written on change or every 30 s."""
        talking = bool(playing and playing.kind in TALK_ITEM_KINDS)
        st = {"flow": "select", "state": state, "rj_talking": talking,
              "program": ({"id": program.id, "name": program.name, "host": program.host} if program else None),
              "now": ({"kind": playing.kind, "title": playing.title, "artist": playing.artist,
                       "queue_id": playing.info.get("queue_id")} if playing else None),
              "talk_ready": self._sel_prepared is not None, "talk_rendering": self._sel_task is not None,
              "songs_since_talk": self._sel_songs_since_talk,
              "talk_every": self._talk_every(program),
              "music_folder": getattr(program, "music_folder", None) if program is not None else None,
              "force_talk": self._sel_force_talk, "safe_mode": self.safe_mode(), "mute_rj": self.mute_rj(),
              **(extra or {})}
        if st != self._sel_published or time.time() - self._sel_published_at > 30:
            try:
                self.onair.set_state({**st, "at": self.now_fn().isoformat(timespec="seconds")})
                self._sel_published, self._sel_published_at = st, time.time()
            except Exception:
                log.exception("could not publish the on-air state")

    async def _select_tick(self, buffered: float) -> str:
        """Select flow. Decision when nothing of ours is on air or queued in Liquidsoap:
        1. a new program (or "talk now")             -> AI RJ talk for it
        2. program with a music folder:
           N songs since the last talk               -> AI RJ talk (N = talk_every_n_songs, default 3)
           songs picked in the play queue            -> the next one
           otherwise                                 -> a random song from the folder
        3. program without a folder:
           songs picked in the play queue            -> the next one
           the last item was a song                  -> AI RJ talk again
           otherwise                                 -> wait (Liquidsoap loops the instrumental bed)
        While the last song before a talk plays, the talk is rendered ahead of time."""
        self._sel_collect()
        now = self.now_fn()
        program = self._program(now)
        pid = program.id if program else None
        allow_talk = not (self.safe_mode() or self.mute_rj())
        playing = self.playout.now_playing()
        if buffered > 0.5 or self.playout.queued_items():
            ahead = now + dt.timedelta(seconds=buffered)
            prog_ahead = self._program(ahead)
            if allow_talk and playing is not None and playing.kind == "plain" and not self.playout.queued_items() \
                    and self._sel_prepared is None:
                folder = getattr(prog_ahead, "music_folder", None) if prog_ahead is not None else None
                talk_next = (self._sel_songs_since_talk >= self._talk_every(prog_ahead) if folder
                             else self.onair.next_queued() is None)
                if talk_next or (prog_ahead.id if prog_ahead else None) != self._sel_talk_program:
                    self._sel_start_talk(ahead, prog_ahead)
            self._sel_publish("talking" if playing and playing.kind == "program_talk" else "song", program, playing)
            return "idle"

        nxt = self.onair.next_queued()
        folder = getattr(program, "music_folder", None) if program is not None else None
        if folder:
            talk_due = allow_talk and (self._sel_force_talk or self._sel_talk_program != pid
                                       or self._sel_songs_since_talk >= self._talk_every(program))
        else:
            talk_due = allow_talk and (self._sel_force_talk or self._sel_talk_program != pid
                                       or (nxt is None and self._sel_last_kind == "song"))
        if talk_due:
            slot = self._sel_take(pid)
            if slot is None:
                self._sel_start_talk(now, program)
                self._sel_publish("preparing_talk", program, None)
                return "idle"                                  # the bed plays while the talk renders
            for it in slot.items:
                await self._push(it)
            self._sel_last_kind, self._sel_talk_program, self._sel_force_talk = "program_talk", pid, False
            self._sel_songs_since_talk = 0
            self._sel_publish("talking", program, slot.items[0] if slot.items else None)
            return "filled"
        if nxt is None:
            nxt = self._auto_song(program)                 # the program's mood folder, if it has one
        if nxt is not None:
            item = self._song_item(nxt)
            if "queue_id" in item.info:
                self.onair.mark(nxt["id"], "playing")
            await self._push(item)
            self._sel_last_kind = "song"
            self._sel_songs_since_talk += 1
            self._sel_publish("song", program, item)
            return "filled"
        self._sel_publish("waiting", program, None)
        return "idle"

    # ---- mirror flow (MUSIC_SOURCE=mirror) ------------------------------------------- #

    def _slot_window(self, program, now: dt.datetime) -> tuple[dt.datetime, dt.datetime] | None:
        """(start, end) of the program's schedule window that contains `now`."""
        for w in getattr(program, "schedule", []) or []:
            if not w.contains(now):
                continue
            day = now.date() if now.time() >= w.start else now.date() - dt.timedelta(days=1)
            start = dt.datetime.combine(day, w.start)
            end = dt.datetime.combine(day + dt.timedelta(days=1 if w.end <= w.start else 0), w.end)
            return start, end
        return None

    def _slot_key(self, program, now: dt.datetime) -> str | None:
        if program is None:
            return None
        win = self._slot_window(program, now)
        return f"{program.id}@{win[0].isoformat(timespec='minutes')}" if win else f"{program.id}@{now:%Y-%m-%d}"

    def _mx_enter_slot(self, key: str | None) -> None:
        """A new program slot: reset the per-program state (the intro airs once per slot, also across restarts)."""
        self._mx_slot = key
        self._mx_phase = "first_song" if key and key == self._mx_intro_done_slot else "intro"
        self._mx_talks_in_row, self._mx_played, self._mx_outro_done = 0, set(), False
        self._sel_songs_since_talk = 0
        log.info("mirror: program slot %s (phase %s)", key, self._mx_phase)

    def _mx_decide(self, program, now: dt.datetime, live: bool, allow_talk: bool) -> str:
        """What airs next: program_intro | program_link | program_outro | song."""
        if allow_talk and self._mx_phase == "intro":
            return "program_intro"
        if allow_talk and self._sel_force_talk:
            return "program_link"
        win = self._slot_window(program, now) if program is not None else None
        if (allow_talk and win and not self._mx_outro_done and self._mx_phase == "songs"
                and (win[1] - now).total_seconds() <= MIRROR_OUTRO_WINDOW_S):
            return "program_outro"
        if live:
            if allow_talk and self.signal.rj_talking and self._mx_talks_in_row < MIRROR_MAX_TALKS_IN_ROW:
                if self._mx_talks_in_row == 0:
                    return "program_link"
                # a second talk only while the same live RJ break that started before our talk goes on
                if self._mx_last_talk_at is not None and self.signal.since is not None \
                        and self.signal.since <= self._mx_last_talk_at:
                    return "program_link"
            return "song"
        # schedule fallback: intro -> one song -> link -> songs (talk every N songs when the program sets N)
        if allow_talk and self._mx_phase == "link":
            return "program_link"
        n = getattr(program, "talk_every_n_songs", None) if program is not None else None
        if not n and self.takeover.active:
            n = SELECT_TALK_EVERY                   # AI takeover: links from the program's script every N songs
        if allow_talk and self._mx_phase == "songs" and n and self._sel_songs_since_talk >= int(n):
            return "program_link"
        return "song"

    def _mx_after_talk(self, kind: str, failed: bool = False) -> None:
        self._mx_talks_in_row += 0 if failed else 1
        self._mx_last_talk_at = time.time()
        self._sel_force_talk = False
        self._sel_songs_since_talk = 0
        if kind == "program_intro":
            self._mx_phase = "first_song"
            self._mx_intro_done_slot = self._mx_slot
            try:
                self.onair.set_setting("mirror_intro_done", self._mx_slot, "orchestrator")
            except Exception:
                log.exception("could not store the mirror intro marker")
        elif kind == "program_link" and self._mx_phase == "link":
            self._mx_phase = "songs"
        elif kind == "program_outro":
            self._mx_outro_done = True
        if failed and kind == "program_link" and self._mx_phase == "link":
            self._mx_phase = "songs"

    def _mx_pick_song(self, program) -> dict | None:
        """Next local song: picked in the console > the live song if we have it (MIRROR_MATCH_TITLES) >
        the program's music folder > its playlist > the default pool; no repeat within the slot."""
        q = self.onair.next_queued()
        if q is not None:
            return q
        if self.cfg.mirror_match_titles and self.signal.state == "song":
            title, artist = self.signal.song()
            hit = self.onair.match_song(title, artist) if title else None
            if hit is not None and hit["id"] not in self._mx_played:
                return {**hit, "requested_by": "auto:live-match"}
        pools: list[tuple[str, list[dict]]] = []
        folder = getattr(program, "music_folder", None) if program is not None else None
        if folder:
            pools.append((folder, self.onair.songs(folder=folder, limit=5000)))
        pid = getattr(program, "playlist_id", None) if program is not None else None
        if pid:
            pools.append(("playlist", self.onair.playlist_songs(int(pid))))
        pools.append(("default", self.onair.default_pool()))
        for name, songs in pools:
            if not songs:
                continue
            fresh = [s_ for s_ in songs if s_["id"] not in self._mx_played]
            if not fresh:                                  # all played this slot: start over, but not the last one
                last = (self._mx_last_song or {}).get("id")
                self._mx_played = {last} if last else set()
                fresh = [s_ for s_ in songs if s_["id"] not in self._mx_played] or songs
            pick = random.choice(fresh)
            return {**pick, "requested_by": f"auto:{name}"}
        return None

    def _mx_extra(self, program, now: dt.datetime, live: bool) -> dict:
        win = self._slot_window(program, now) if program is not None else None
        return {"flow": "mirror", "phase": self._mx_phase, "slot": self._mx_slot,
                "signal": self.signal.snapshot(), "live_rj_talking": self.signal.rj_talking,
                "signal_source": "live" if live else "schedule fallback", "sync": self.cfg.mirror_sync,
                "talks_in_row": self._mx_talks_in_row,
                "program_start": win[0].strftime("%H:%M") if win else None,
                "program_end": win[1].strftime("%H:%M") if win else None,
                "last_song": ({k: self._mx_last_song.get(k) for k in ("title", "artist", "folder")}
                              if self._mx_last_song else None)}

    # ---- automatic AI-RJ takeover (AIRJ-127, takeover.py) ----------------------------- #

    BRIDGE_LINES = {
        "tamil": "வணக்கம்! நீங்க {program_name} கேட்டுக்கிட்டு இருக்கீங்க. நம்ம RJ சீக்கிரமே திரும்ப வருவாங்க, "
                 "அதுவரைக்கும் நான் உங்களோட இருக்கேன். இதோ அடுத்த பாடல்!",
        "english": "Hi, you're still listening to {program_name}. Our RJ will be back soon, and till then "
                   "I'll keep you company. Here's the next song!",
        "tanglish": "Hey, {program_name} continue aagudhu! Namma RJ seekiram back varuvaanga, adhuvaraikkum "
                    "naan unga kooda irukken. Idho next song!",
    }

    def _takeover_signals(self, inputs: dict, buffered: float):
        """The human RJ as seen this tick: the studio (harbor) input when connected, else the live stream."""
        from takeover import Signals
        at_boundary = buffered <= 0.5 and not self.playout.queued_items()
        if inputs.get("live_connected"):
            silent = bool(inputs.get("live_silent"))
            return Signals(reachable=True, silent=silent, rj_talking=not silent,
                           last_rj_at=None if silent else self._to_clock(), at_boundary=at_boundary)
        sig = self.signal
        if sig is None:                              # select flow: only the studio input exists
            return Signals(reachable=False, at_boundary=at_boundary)
        w = sig.watcher
        # unreachable as soon as reads fail for two polls (LiveSignal's own 60 s window is for its "usable")
        reachable = w.last_ok is not None and sig.clock() - w.last_ok <= max(10.0, 2 * w.every_s)
        if inputs.get("relay_ready") is False:
            reachable = False
        last_rj = getattr(sig, "_last_rj", None)
        last_rj_at = self._to_clock() - (sig.clock() - last_rj) if last_rj is not None else None
        return Signals(reachable=reachable, silent=bool(inputs.get("relay_silent")), rj_talking=sig.rj_talking,
                       last_rj_at=last_rj_at, at_boundary=at_boundary)

    async def _takeover_tick(self, program, now: dt.datetime, buffered: float) -> None:
        """Run the takeover state machine for the slot on air and act on it: listener_source (the existing
        Live stream / On air switch), the bridge line, audit + alert, persistence."""
        to = self.takeover
        if not self._to_restored:
            self._to_restored = True
            try:
                from takeover import TakeoverState
                saved = self.onair.get_setting("takeover_state")
                if isinstance(saved, dict):
                    to.st = TakeoverState.from_dict(saved)
                    self._to_saved = to.st.to_dict()
                    log.info("takeover state restored: %s (%s)", to.st.state, to.st.slot)
            except Exception:
                log.exception("could not restore the takeover state")
        key = self._slot_key(program, now)
        win = self._slot_window(program, now) if program is not None else None
        t = self._to_clock()
        start = t - (now - win[0]).total_seconds() if win else None
        end = t + (win[1] - now).total_seconds() if win else None
        events = to.enter_slot(key, t, start=start, end=end, program=program.name if program else None)
        inputs = {}
        if hasattr(self.playout, "inputs"):
            try:
                inputs = await self.playout.inputs()
            except Exception as e:
                log.debug("liquidsoap inputs unavailable: %s", e)
        events += to.step(self._takeover_signals(inputs, buffered), t)
        self._takeover_prerender(program, key)
        await self._takeover_events(events, program)

    def _takeover_command(self, body: dict) -> None:
        """Console actions (POST /api/admin/onair/takeover, /onair/source) via the command drop-box."""
        action, actor, t = body.get("action"), body.get("actor") or "console", self._to_clock()
        to = self.takeover
        try:
            if action == "emergency":
                events = to.emergency(t, actor)
            elif action == "handback":
                events = to.handback_now(t, actor)
            elif action == "keep":
                events = to.keep_until_end(actor)
            elif action == "manual":
                events = to.manual(str(body.get("source")), t, actor)
            else:
                log.warning("unknown takeover action %r", action)
                return
        except ValueError:
            log.warning("bad takeover command %r", body)
            return
        self._to_pending_events = getattr(self, "_to_pending_events", []) + events

    def _takeover_prerender(self, program, key: str | None) -> None:
        """Render the bridge line for this slot ahead of time (no LLM/TTS wait when the RJ goes missing)."""
        if program is None or key is None:
            return
        b = self._bridge
        if b and b["slot"] == key:
            task = b.get("task")
            if task is not None and task.done():
                try:
                    b["items"] = task.result().items
                except Exception as e:
                    log.warning("bridge line for %s failed (takeover will start without it): %s", key, e)
                    b["items"] = []
                b["task"] = None
                if b.get("wanted") and b["items"] and self.takeover.active:
                    b["wanted"] = False                  # takeover began while it rendered: air it now
                    asyncio.create_task(self._takeover_bridge())
            return
        self._bridge = {"slot": key, "items": None,
                        "task": asyncio.create_task(asyncio.to_thread(self._build_bridge, program))}

    def _build_bridge(self, program) -> PendingSlot:
        """'Our RJ will be back soon' in the program's language, read as written by the AI RJ voice."""
        script = self.onair.get_script(program.id, "program_intro") if self.onair is not None else {}
        style = (script or {}).get("language_style") or "tamil"
        text = self.BRIDGE_LINES.get(style, self.BRIDGE_LINES["tamil"]).format(program_name=program.name)
        now = self.now_fn()
        ctx = self._ctx("promo", now, program, extra={"promo": {"text": text}})
        path, dur, rep = self._render("program_link", lambda: self.renderer.spoken("promo", ctx, verbatim=text),
                                      qa_kind="script_read", program=program)
        info = {"takeover_bridge": True}
        return PendingSlot([self._item("program_link", path, dur, program.name, self._host(program), None,
                                       rep.get("script", text), info)])

    async def _takeover_events(self, events: list, program) -> None:
        to = self.takeover
        events = getattr(self, "_to_pending_events", []) + list(events)
        self._to_pending_events = []
        for action, details in events:
            (log.warning if action == "takeover.start" else log.info)(
                "TAKEOVER %s: %s", action, details.get("reason_text") or details.get("source") or "")
            self._db("audit", "orchestrator", action, details)
        if to.st.bridge_pending:
            to.st.bridge_pending = False
            await self._takeover_bridge()
        desired = to.desired_source()
        if desired != self._to_last_desired:
            self._to_last_desired = desired
            try:
                if self.onair.get_setting("listener_source", "live") != desired:
                    self.onair.set_setting("listener_source", desired, "takeover")
                    await self._mx_apply_relay(force=True)
            except Exception:
                log.exception("could not switch listener_source to %s", desired)
        state = to.st.to_dict()
        if state != self._to_saved:
            try:
                self.onair.set_setting("takeover_state", state, "orchestrator")
                self._to_saved = state
            except Exception:
                log.exception("could not store the takeover state")

    async def _takeover_bridge(self) -> None:
        """Takeover starts: the bridge line first (urgent queue), and drop our item left paused under the relay."""
        b = self._bridge
        items = (b or {}).get("items") if b and b.get("slot") == self.takeover.st.slot else None
        stale = [rid for rid, p in self.playout.pending.items() if p.queue == self.playout.queue_id] \
            if hasattr(self.playout, "pending") else []
        if items:
            for it in items:
                await self._push(it, queue=self.cfg.urgent_queue)
            self._bridge = None                      # used: render a fresh one for a second takeover
            log.info("takeover: bridge line queued")
        elif b and b.get("slot") == self.takeover.st.slot and b.get("task") is not None:
            b["wanted"] = True                       # still rendering (e.g. right after a restart): air it when done
            log.info("takeover: bridge line still rendering, it airs as soon as it is ready")
        else:
            log.warning("takeover: no bridge line ready, starting with the program's next item")
        if stale and hasattr(self.playout, "skip"):
            try:
                queued = [rid for rid in stale if self.playout.pending[rid].started_at is None]
                if queued and hasattr(self.playout, "remove"):
                    await self.playout.remove(queued)
                await self.playout.skip()
            except Exception as e:
                log.debug("could not drop the paused item: %s", e)
        if self._mx_phase == "intro":                # the bridge is the hello; go on with one song, then a link
            self._mx_phase = "first_song"

    async def _mx_apply_relay(self, force: bool = False) -> None:
        """The console's "Listeners & RJ see" switch (setting listener_source): "live" puts the live stream
        itself on air in Liquidsoap (airj.relay on), "onair" our own station. Sent on change and every 60 s
        (a restarted Liquidsoap starts from RELAY_DEFAULT)."""
        if self.onair is None or not hasattr(self.playout, "relay"):
            return
        try:
            src = await asyncio.to_thread(self.onair.get_setting, "listener_source", "live")
        except Exception:
            return
        on = src != "onair"
        last = getattr(self, "_mx_relay", None)
        if not force and last is not None and last[0] == on and time.time() - last[1] < 60:
            return
        try:
            await self.playout.relay(on)
            self._mx_relay = (on, time.time())
            if last is None or last[0] != on:
                log.info("listeners now hear %s", "the live stream" if on else "our station (on air)")
        except Exception as e:                       # Liquidsoap restarting / no relay built
            log.debug("relay switch not applied: %s", e)

    async def _mirror_tick(self, buffered: float) -> str:
        """Mirror flow: the live stream's state (feed.LiveSignal) decides WHEN our AI RJ talks and when our
        local songs play; the program on air (programs + program_slots) decides WHAT is said and played.
        Decisions are taken at our item boundaries (MIRROR_SYNC=immediate also skips our song when the
        live RJ starts). Without a usable signal the schedule sequence runs: intro -> one song -> link -> songs."""
        self._sel_collect()
        await asyncio.to_thread(self.signal.poll)
        now = self.now_fn()
        program = self._program(now)
        pid = program.id if program else None
        key = self._slot_key(program, now)
        if key != self._mx_slot:
            self._mx_enter_slot(key)
        await self._takeover_tick(program, now, buffered)
        await self._mx_apply_relay()
        allow_talk = not (self.safe_mode() or self.mute_rj())
        # while the AI holds the slot there is no live RJ to follow: run the program's own sequence
        live = self.signal.usable() and not self.takeover.active
        if self.signal.changes != self._mx_seen_changes:
            self._mx_seen_changes = self.signal.changes
            self._mx_flip_pending = self.signal.rj_talking    # a flip to the live RJ waits until our talk is ready
        if not self.signal.rj_talking:
            self._mx_flip_pending = False
        playing = self.playout.now_playing()
        extra = self._mx_extra(program, now, live)

        from takeover import HANDBACK
        if self.takeover.st.state == HANDBACK and buffered <= 0.5 and not self.playout.queued_items():
            # the RJ is back: our last item has ended, queue nothing more (the next tick hands back)
            self._sel_publish("handback", program, None, extra)
            return "idle"
        relay = getattr(self, "_mx_relay", None)
        if relay is not None and relay[0] and buffered <= 0.5 and not self.playout.queued_items():
            # listeners hear the live stream: Liquidsoap is not pulling our queue, so queue nothing more
            # (it would pile up and air late); our flow carries on where it was when switched to "On air"
            self._sel_publish("relaying", program, None, extra)
            return "idle"
        if buffered > 0.5 or self.playout.queued_items():
            # our item is on air: get the next talk ready, and follow a live RJ break at once if asked to
            ahead = now + dt.timedelta(seconds=buffered)
            prog_ahead = self._program(ahead)
            if self._slot_key(prog_ahead, ahead) != self._mx_slot:
                nxt = "program_intro"
            else:
                nxt = self._mx_decide(prog_ahead, ahead, live, allow_talk)
            if nxt in TALK_ITEM_KINDS and allow_talk and self._sel_prepared is None and not self.playout.queued_items():
                self._sel_start_talk(ahead, prog_ahead, nxt)
            if (self.cfg.mirror_sync == "immediate" and live and self._mx_flip_pending and allow_talk
                    and playing is not None and playing.kind == "plain" and not self.playout.queued_items()):
                slot = self._sel_take(pid, "program_link")
                if slot is not None and hasattr(self.playout, "skip"):
                    for it in slot.items:
                        await self._push(it)
                    await self.playout.skip()
                    self._mx_flip_pending = False
                    self._mx_after_talk("program_link")
                    log.info("mirror: live RJ started -> our song skipped, AI talk now")
            self._sel_publish("talking" if playing and playing.kind in TALK_ITEM_KINDS else "song", program,
                              playing, extra)
            return "idle"

        action = self._mx_decide(program, now, live, allow_talk)
        if action in TALK_ITEM_KINDS:
            slot = self._sel_take(pid, action)
            if slot is None:
                self._sel_start_talk(now, program, action)
                self._sel_publish("preparing_talk", program, None, extra)
                return "idle"                              # a few seconds of bed while the talk renders
            for it in slot.items:
                await self._push(it)
            self._mx_after_talk(action)
            self._sel_publish("talking", program, slot.items[0] if slot.items else None, self._mx_extra(program, now, live))
            return "filled"
        song = self._mx_pick_song(program)
        if song is None:
            self._sel_publish("waiting", program, None, extra)
            return "idle"
        item = self._song_item(song)
        if "queue_id" in item.info:
            self.onair.mark(song["id"], "playing")
        await self._push(item)
        self._mx_talks_in_row = 0
        self._sel_songs_since_talk += 1
        self._mx_played.add(song.get("track_id") or song["id"])
        self._mx_last_song = song
        if self._mx_phase in ("intro", "first_song"):
            self._mx_phase = "link"
        self._sel_publish("song", program, item, self._mx_extra(program, now, live))
        return "filled"

    @staticmethod
    def _keeps_airing(item: PlannedItem, mode: str) -> bool:
        """Safe mode airs music and station jingles only; Mute RJ also keeps produced promos."""
        return item.kind in MUSIC_KINDS or (mode == "RJ muted" and bool(item.info.get("produced")))

    async def _enforce_rj_off(self) -> None:
        """Safe mode / Mute RJ switched on: besides generating no new spoken items, remove the RJ items
        already queued in Liquidsoap (`airj.remove`), so RJ talk stops after the item on air instead of
        after the whole TARGET_BUFFER_S (ENG-058). Music stays queued in order; the buffer refills with
        music. Runs once per switch-on (and at start when a flag is already set)."""
        mode = "safe mode" if self.safe_mode() else "RJ muted" if self.mute_rj() else None
        if mode == self._rj_off_mode:
            return
        self._rj_off_mode = mode
        pending = getattr(self.playout, "pending", None)
        if mode is None or not pending or not hasattr(self.playout, "remove"):
            return
        drop = [rid for rid, p in pending.items()
                if p.started_at is None and p.queue == self.playout.queue_id and not self._keeps_airing(p.item, mode)]
        if not drop:
            return
        removed = await self.playout.remove(drop)
        for _rid, item in removed:
            if item.info.get("segment_id"):
                self._db("set_segment_status", item.info["segment_id"], "expired", note=f"{mode}: removed from queue")
        log.warning("%s: removed %d of %d queued RJ item(s) from Liquidsoap (%.0fs)", mode, len(removed), len(drop),
                    sum(i.duration_s for _r, i in removed))

    def _expire_orphaned_segments(self) -> None:
        """Segments still "queued" from an earlier run that are not in Liquidsoap's queue any more (the
        stack was stopped, or Liquidsoap restarted while no orchestrator ran) will never air."""
        live = {p.item.info.get("segment_id") for p in getattr(self.playout, "pending", {}).values()}
        stale = [s["id"] for s in self._db("segments", "queued", 1000) or [] if s.get("id") not in live]
        for sid in stale:
            self._db("set_segment_status", sid, "expired", note="not in the playout queue at orchestrator start")
        if stale:
            log.info("expired %d queued segment(s) left over from an earlier run", len(stale))

    def _log_adopted_on_air(self, rids) -> None:
        """An adopted item that went on air while no orchestrator was running has no play_log row yet."""
        for rid in rids:
            p = self.playout.pending.get(rid)
            if p is None or p.started_at is None or self._db("open_play", rid) is not False:
                continue
            started = dt.datetime.now() - dt.timedelta(seconds=max(0.0, self.playout.clock() - p.started_at))
            item = p.item
            self._db("log_play", rid=rid, kind=item.info.get("play_kind") or PLAY_KINDS.get(item.kind, item.kind),
                     title=item.title, artist=item.artist, track_path=item.track_path,
                     segment_id=item.info.get("segment_id"), started_at=started)
            if item.info.get("segment_id"):
                self._db("set_segment_status", item.info["segment_id"], "aired")

    def _scheduled_item(self, path: str) -> PlannedItem | None:
        """Rebuild a pushed item from the schedule log (orchestrator restart, see Playout.adopt)."""
        row = self._db("last_scheduled", path)
        if not row:
            return None
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        return PlannedItem(path=Path(path), title=row.get("title") or "", artist=row.get("artist") or "",
                           kind=row.get("kind") or "plain", duration_s=float(row.get("duration_s") or 0),
                           script=row.get("script"), track_path=row.get("track_path"), info=info)

    def maybe_rescan(self):
        if time.time() - self._last_scan > self.cfg.library_rescan_s and self.cfg.music_dir:
            self._last_scan = time.time()
            tracks = scan_library_storage(music_dir=self.cfg.music_dir)
            if tracks:
                self.selector.set_tracks(tracks)
                sim = getattr(self.selector, "similarity_fn", None)
                if hasattr(sim, "invalidate"):
                    sim.invalidate()

    def janitor(self):
        """Delete rendered files nobody needs any more (never files still queued/on air/held)."""
        if time.time() - self._last_janitor < 600:
            return
        self._last_janitor = time.time()
        keep = self.playout.protected_paths() | {str(i.path) for s in self.pending for i in s.items}
        cutoff = time.time() - self.cfg.keep_hours * 3600
        cache = getattr(self.renderer, "tts_cache", None)
        if cache is not None:
            cache.prune()            # safe at any time: rendered items never point into the cache
        prune = getattr(self.storage, "prune_cache", None)
        if prune is not None and self.cfg.storage_cache_mb > 0:
            try:                     # S3/MinIO cache: queued / on-air / held files are never evicted
                prune(int(self.cfg.storage_cache_mb * 1024 * 1024), keep=keep)
            except Exception as e:
                log.warning("storage cache prune failed: %s", e)
        rendered = self.cfg.data_dir / "rendered"
        if not rendered.exists():
            return
        for p in rendered.iterdir():
            if str(p) not in keep and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)

    def rundown(self) -> list[dict]:
        """Planned next ~30 minutes (ENG-047), refreshed at most every rundown_every_s."""
        if time.time() - self._last_rundown < self.cfg.rundown_every_s:
            return self._rundown
        self._last_rundown = time.time()
        try:
            from selector.rundown import build_rundown
            start = self.now_fn() + dt.timedelta(seconds=self.lookahead_s())
            self._rundown = [e.to_dict() for e in build_rundown(self.clock, self.selector, start, minutes=30)]
        except Exception as e:
            log.debug("rundown unavailable: %s", e)
            self._rundown = []
        return self._rundown

    def write_status(self, buffered: float):
        now_item = self.playout.now_playing()
        program = self._program(self.now_fn())
        status = {
            "updated": self.now_fn().isoformat(timespec="seconds"),
            "buffered_s": round(buffered, 1), "target_buffer_s": self.cfg.target_buffer_s,
            "safe_mode": self.safe_mode(), "mute_rj": self.mute_rj(), "errors": self.errors,
            "liquidsoap_reachable": self.liquidsoap_ok, "qa_failures": self.qa_failures,
            "storage": {"backend": self.storage.name, "published": self.published,
                        "publish_failures": self.publish_failures},
            "qa_gate": self.cfg.qa_gate,
            "tts_cache": (self.renderer.tts_cache.stats() if getattr(self.renderer, "tts_cache", None) else None),
            "aired_total": self.playout.aired_total, "vanished_total": self.playout.vanished_total,
            "lost_total": getattr(self.playout, "lost_total", 0),
            "template_fallbacks": self.template_fallbacks, "rendered_by_kind": dict(self.rendered_by_kind),
            "queued": [{"kind": i.kind, "title": i.title, "s": round(i.duration_s, 1)} for i in self.playout.queued_items()],
            "held_for_review": [{"kind": i.kind, "title": i.title, "segment_id": i.info.get("segment_id"),
                                 "s": round(i.duration_s, 1)} for s in self.pending for i in s.items],
            "now_playing": ({"kind": now_item.kind, "title": now_item.title, "artist": now_item.artist,
                             "script": now_item.script} if now_item else None),
            "program": ({"id": program.id, "name": program.name, "host": self._host(program), "voice": program.voice,
                         "approval": program.approval} if program else None),
            "rundown": self.rundown(),
            "recent_scheduled": list(self.recent_items), "uptime_s": round(time.time() - self.started),
            "call_stats": _call_stats(),
            "music_source": self.cfg.music_source,
            "select": (dict(self._sel_published) if self.onair is not None else None),
            "feed": ({**self.feed.status(),
                      "next_break_in_s": (round(self._feed_due - time.time()) if self._feed_due else None),
                      "break_ready": self._feed_slot is not None} if self.feed is not None else None),
        }
        path = self.cfg.data_dir / "status.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, path)

    def heartbeat(self) -> None:
        """Refresh status.json even when a tick failed. Health probes (healthcheck.py) treat a stale
        status.json as "orchestrator loop is stuck" — so a Liquidsoap outage, an empty library or an
        unexpected exception must NOT make the file go stale, or Kubernetes would restart a perfectly
        healthy orchestrator over a problem a restart cannot fix. Never raises."""
        try:
            self.write_status(self.playout.buffered_seconds())
        except Exception:
            log.exception("heartbeat: could not write status.json")

    def close(self) -> None:
        if hasattr(self.store, "close"):
            self.store.close()

    async def run(self, stop: asyncio.Event):
        backoff = 1.0
        while not stop.is_set():
            wait = self.cfg.poll_s
            try:
                state = await self.tick()
                self.liquidsoap_ok = True
                backoff = 1.0
                self.janitor()
                if state == "filled":
                    wait = 0                      # keep filling until we reach the target
            except (OSError, asyncio.TimeoutError, ConnectionError) as e:
                log.error("liquidsoap unreachable (%s: %s) - retry in %.0fs", type(e).__name__, e, backoff)
                self.liquidsoap_ok = False
                self.heartbeat()
                wait, backoff = backoff, min(30.0, backoff * 2)
            except LookupError as e:
                log.error("%s - put tracks + .json sidecars in the music dir", e)
                self.heartbeat()
                wait = 10
            except Exception:
                self.errors += 1
                log.exception("tick failed")
                self.heartbeat()
                wait = 5
            if wait:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass
        log.info("stopped")


def make_clock(cfg: Config):
    clocks = (cfg.content_dir / "clocks") if cfg.content_dir else None
    use_yaml = cfg.clock_source == "yaml" or (cfg.clock_source == "auto" and clocks and (clocks / "schedule.yaml").exists())
    if use_yaml:
        from clock.format_clock import FormatClock
        return FormatClock.from_dir(clocks)
    return Clock(cfg.clock_pattern.split(","))


def create_station(cfg: Config) -> Station:
    from worker import make_render_client
    for d in ("rendered", "cache", "tmp", "commands"):
        (cfg.data_dir / d).mkdir(parents=True, exist_ok=True)
    music_dir = cfg.music_dir or cfg.data_dir / "music"
    tracks = scan_library_storage(music_dir=music_dir)
    store = Store(cfg.database_url or (cfg.data_dir / "station.db"))
    registry = None
    if cfg.content_dir and (cfg.content_dir / "programs.yaml").exists():
        from programs.registry import ContentRegistry
        from programs.repo import ProgramRepo
        registry = ContentRegistry.load(cfg.content_dir, ProgramRepo.from_store(store))   # DB once migrated
        for problem in registry.validate():
            log.warning("content: %s", problem)
    if cfg.selector == "rules":
        from selector.rules import RuleSelector, SelectorConfig
        selector = RuleSelector(tracks, store.recent_tracks(),
                                SelectorConfig(song_gap_min=240, artist_gap_min=60,   # ENG-023: song >= 4 h, artist >= 60 min
                                               song_gap_items=cfg.song_gap, artist_gap_items=cfg.artist_gap))
        from selector.similarity import StoreSimilarity
        selector.similarity_fn = StoreSimilarity(store)       # embeddings from the store (pgvector / cosine)
    else:
        selector = Selector(tracks, store.recent_tracks(), cfg.song_gap, cfg.artist_gap)
    from llm.factory import make_script_llm
    llm = make_script_llm(cfg.llm, cfg.language, registry)
    router = None
    try:
        from tts.router import make_router
        router = make_router(cfg.tts if cfg.tts != "auto" else "auto", fallback_dir=cfg.data_dir / "fallback",
                             consent_validator=(registry.consent_valid if registry is not None else None))
    except Exception as e:
        log.warning("TTS router unavailable (%s) -> global voice only", e)
    # ENG-063/064: llm/tts p95 latency + error rate over the last 15 min, via status.json -> /metrics
    import call_stats
    call_stats.instrument_llm(llm)
    call_stats.instrument_tts(router)
    guard = Guard(cfg.content_dir)
    guard.seed(store)
    news = trivia = None
    if cfg.content_dir:
        from context.news import NewsFeed
        from context.trivia import Trivia
        news = NewsFeed.from_file(cfg.content_dir / "news_sources.yaml")
        trivia = Trivia(registry.trivia if registry is not None else {})
    clock = make_clock(cfg)
    escalator = None
    try:
        from guardrails.escalation import Escalator
        escalator = Escalator.from_env(store)
    except ImportError:
        pass
    requests = Requests([StoreRequests(store, escalator), RequestFile(cfg.data_dir / "requests.jsonl")])
    feed = None
    if cfg.music_source == "feed":
        if not cfg.feed_url:
            log.error("MUSIC_SOURCE=feed needs CLIENT_FEED_URL -> playing the music library instead")
        else:
            from feed import FeedWatcher
            feed = FeedWatcher(cfg.feed_url)
            log.info("music source: external feed %s | RJ break every %.0fs (%s)", cfg.feed_url,
                     cfg.feed_break_every_s, cfg.feed_break_kinds)
    onair = signal = None
    if cfg.music_source == "mirror":
        from feed import FeedWatcher, LiveSignal
        from programs.onair import OnAirRepo
        onair = OnAirRepo.from_store(store)
        if not cfg.feed_url:
            log.error("MUSIC_SOURCE=mirror needs CLIENT_FEED_URL (the live stream to follow) -> schedule only")
        signal = LiveSignal(FeedWatcher(cfg.feed_url or "http://invalid.local/", every_s=cfg.poll_s),
                            debounce_s=cfg.feed_debounce_s, rj_min_s=cfg.feed_rj_min_s,
                            songs_only_max_s=cfg.mirror_songs_only_max_s)
        log.info("music source: mirror (live signal %s, sync %s; our AI RJ + local songs)", cfg.feed_url,
                 cfg.mirror_sync)
    if cfg.music_source == "select":
        from programs.onair import OnAirRepo
        onair = OnAirRepo.from_store(store)
        log.info("music source: select flow (AI RJ talk, then songs picked in the admin / RJ console)")
    log.info("library: %d tracks | llm=%s tts=%s | clock=%s | programs=%s | target buffer %.0fs",
             len(tracks), llm.name, cfg.tts, type(clock).__name__,
             [p.id for p in registry.programs] if registry else "-", cfg.target_buffer_s)
    return Station(cfg, Playout(cfg.ls_host, cfg.ls_port), selector, store, clock,
                   make_render_client(Renderer(cfg, llm, registry, router, guard)),   # RENDER_MODE inline | queue
                   Weather(cfg.weather_lat, cfg.weather_lon, cfg.weather_text), requests,
                   registry=registry, news=news, trivia=trivia, guard=guard, feed=feed, onair=onair,
                   signal=signal)


async def amain():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), stream=sys.stdout,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    from error_tracking import init_sentry
    init_sentry("orchestrator")
    station = create_station(Config.from_env())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:      # Windows dev machines
            pass
    try:
        await station.run(stop)
    finally:
        # AdkLLM owns a background thread + MCP subprocesses; close() joins/kills them so the
        # container/process actually exits instead of hanging on daemon threads or zombie procs.
        close = getattr(station.renderer.llm, "close", None)
        if close:
            await asyncio.to_thread(close)


if __name__ == "__main__":
    asyncio.run(amain())
