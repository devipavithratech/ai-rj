"""Shared API state: settings, lazily-opened Store, station files (status.json, SAFE_MODE, command
drop-box), the now-playing hub (memory + optional Redis pub/sub) and the per-IP rate limiter."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

API_DIR = Path(__file__).resolve().parent
PROJECT_DIR = API_DIR.parent


def ensure_paths() -> None:
    """Make the flat orchestrator modules (and the realtime package) importable without PYTHONPATH."""
    for p in (os.environ.get("ORCHESTRATOR_DIR"), PROJECT_DIR / "orchestrator", PROJECT_DIR):
        if p and Path(p).exists() and str(p) not in sys.path:
            sys.path.append(str(p))


ensure_paths()

from paths import content_dir as _content_dir, data_dir as _data_dir, secret  # noqa: E402

log = logging.getLogger("api")


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    data_dir: Path
    content_dir: Path
    music_dir: Path
    admin_token: str = ""
    internal_token: str = ""
    icecast_status_url: str = "http://icecast:8000/status-json.xsl"
    redis_url: str = ""
    purge_days: float = 30.0
    purge_interval_s: float = 86400.0
    analytics_poll: bool = True
    analytics_interval_s: float = 60.0
    stream_kbps_default: float = 128.0   # bitrate used for the bandwidth estimate when Icecast reports none
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    requests_per_hour: int = 5
    trust_proxy_headers: bool = True
    telegram_secret: str = ""
    turnstile_secret: str = ""
    turnstile_sitekey: str = ""
    # ENG-100: REQUIRE_CAPTCHA=1 makes web/voice submissions fail closed without a verified Turnstile
    # token (also when TURNSTILE_SECRET is missing). Off by default for local dev; turn it on in production.
    require_captcha: bool = False
    turnstile_verify_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    voice_max_bytes: int = 2 * 1024 * 1024
    voice_asr: str = ""                    # "" = moderator types the transcript; "faster-whisper" | "auto"
    stream_mp3: str = "/live.mp3"
    stream_aac: str = "/live.aac"
    stream_hls: str = "/hls/live.m3u8"
    ls_host: str = "liquidsoap"            # Liquidsoap telnet (operator controls: emergency, dump)
    ls_port: int = 1234
    ls_timeout_s: float = 3.0
    public_url: str = ""                   # https://radio.example.com (absolute URLs in playlists/directories)
    library_upload_max_bytes: int = 200 * 1024 * 1024
    listen_events_per_min: int = 30        # per IP, player session beacons (ENG-074)
    sentry_dsn_web: str = ""               # browser DSN handed to the player/admin via /api/station
    # Admin accounts (AIRJ-107..110, api/auth.py). ADMIN_TOKEN is kept as a break-glass Super Admin
    # login while ADMIN_TOKEN_ENABLED=1; set 0 once named accounts exist.
    admin_token_enabled: bool = True
    session_idle_min: float = 720.0        # sign out after this much inactivity (12 h)
    session_max_hours: float = 24.0        # absolute session lifetime
    max_failed_logins: int = 5             # per account, then locked for lock_minutes
    lock_minutes: float = 15.0
    login_per_ip_per_15min: int = 20       # per IP, all accounts together
    password_min_length: int = 10
    cookie_secure: str = "auto"            # auto = Secure when the request came in over https
    bootstrap_email: str = ""              # first start with no accounts: create this Super Admin
    bootstrap_password: str = ""
    bootstrap_name: str = "Station Admin"

    @classmethod
    def from_env(cls, data_dir=None, content_dir=None) -> "Settings":
        d = Path(data_dir) if data_dir else _data_dir()
        return cls(
            data_dir=d, content_dir=Path(content_dir) if content_dir else _content_dir(),
            music_dir=Path(_env("MUSIC_DIR", str(d / "music"))),
            admin_token=secret("ADMIN_TOKEN"), internal_token=secret("INTERNAL_TOKEN"),
            icecast_status_url=_env("ICECAST_STATUS_URL", cls.icecast_status_url),
            redis_url=_env("REDIS_URL", ""), purge_days=float(_env("PURGE_LISTENER_DATA_DAYS", "30")),
            purge_interval_s=float(_env("PURGE_INTERVAL_S", "86400")),
            analytics_poll=_env("ANALYTICS_POLL", "1") != "0",
            analytics_interval_s=float(_env("ANALYTICS_INTERVAL_S", "60")),
            stream_kbps_default=float(_env("STREAM_KBPS_DEFAULT", "128")),
            cors_origins=[o.strip() for o in _env("CORS_ORIGINS", "*").split(",") if o.strip()],
            requests_per_hour=int(_env("REQUESTS_PER_HOUR", "5")),
            trust_proxy_headers=_env("TRUST_PROXY_HEADERS", "1") != "0",
            telegram_secret=secret("TELEGRAM_WEBHOOK_SECRET"), turnstile_secret=secret("TURNSTILE_SECRET"),
            turnstile_sitekey=_env("TURNSTILE_SITEKEY", ""),
            require_captcha=_env("REQUIRE_CAPTCHA", "0").strip().lower() in ("1", "true", "yes", "on"),
            turnstile_verify_url=_env("TURNSTILE_VERIFY_URL", cls.turnstile_verify_url),
            voice_max_bytes=int(_env("VOICE_NOTE_MAX_BYTES", str(2 * 1024 * 1024))),
            voice_asr=_env("VOICE_NOTE_ASR", ""),
            stream_mp3=_env("STREAM_MP3_URL", cls.stream_mp3), stream_aac=_env("STREAM_AAC_URL", cls.stream_aac),
            stream_hls=_env("STREAM_HLS_URL", cls.stream_hls),
            ls_host=_env("LS_HOST", cls.ls_host), ls_port=int(_env("LS_PORT", str(cls.ls_port))),
            ls_timeout_s=float(_env("LS_TIMEOUT_S", str(cls.ls_timeout_s))),
            public_url=_env("PUBLIC_URL", "").rstrip("/"),
            library_upload_max_bytes=int(float(_env("LIBRARY_UPLOAD_MAX_MB", "200")) * 1024 * 1024),
            listen_events_per_min=int(_env("LISTEN_EVENTS_PER_MIN", "30")),
            sentry_dsn_web=_env("SENTRY_DSN_WEB", ""),
            admin_token_enabled=_env("ADMIN_TOKEN_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on"),
            session_idle_min=float(_env("AUTH_SESSION_IDLE_MIN", "720")),
            session_max_hours=float(_env("AUTH_SESSION_MAX_HOURS", "24")),
            max_failed_logins=int(_env("AUTH_MAX_FAILED_LOGINS", "5")),
            lock_minutes=float(_env("AUTH_LOCK_MINUTES", "15")),
            login_per_ip_per_15min=int(_env("AUTH_LOGIN_PER_IP_PER_15MIN", "20")),
            password_min_length=max(8, int(_env("AUTH_PASSWORD_MIN_LENGTH", "10"))),
            cookie_secure=_env("AUTH_COOKIE_SECURE", "auto").strip().lower(),
            bootstrap_email=_env("ADMIN_BOOTSTRAP_EMAIL", "").strip(),
            bootstrap_password=secret("ADMIN_BOOTSTRAP_PASSWORD"),
            bootstrap_name=_env("ADMIN_BOOTSTRAP_NAME", "Station Admin").strip() or "Station Admin",
        )


def token_ok(given: str | None, expected: str) -> bool:
    return bool(expected) and given is not None and hmac.compare_digest(given.encode(), expected.encode())


# --------------------------------------------------------------------------- #
# Now playing (ENG-093)
# --------------------------------------------------------------------------- #

# Site tags download portals stamp into ICY titles ("Kodi Aruvi-Masstamilan.In"); same rule as orchestrator/feed.py.
_ICY_SITE = re.compile(r"\s*[-|:(\[]?\s*\b(?:www\.)?\w+\.(?:in|com|net|org|fm|co|info|me|io|cc|to|mobi|xyz)\b[)\]]?",
                       re.IGNORECASE)


def _split_icy(title: str, artist: str) -> tuple[str, str]:
    """(title, artist) of an external feed song whose metadata is one "Artist - Title" string."""
    text = _ICY_SITE.sub("", title or "")
    parts = [p.strip(" -_|") for p in re.split(r"\s+-\s+|\s*-\s*$", text) if p.strip(" -_|")]
    if not artist and len(parts) >= 2:
        return " - ".join(parts[1:])[:200], parts[0][:200]
    return (" - ".join(parts) or title)[:200], artist


ALERT_KINDS = ("emergency", "safe", "live")   # rj_kind values station.liq tags on its fallback / live sources


class NowPlayingHub:
    """Latest item + 50-item history in memory; fans out to SSE/WebSocket subscribers. With Redis the
    update is also published so every API replica (and anything else) sees it."""
    CHANNEL = "airj:now_playing"

    def __init__(self, history: int = 50, now_fn: Callable[[], datetime] = datetime.now):
        self.current: dict | None = None
        self.history: deque[dict] = deque(maxlen=history)
        self.subscribers: set[asyncio.Queue] = set()
        self.now_fn = now_fn
        # Items aired per rj_kind (airj_now_playing_total). Kinds that alerts watch with increase() start
        # at 0: a series that first appears at 1 (or 2) has no increase, so EmergencyJingleOnAir would
        # never fire for the first emergency after an API start.
        self.counts: Counter = Counter({k: 0 for k in ALERT_KINDS})
        self.instance = uuid.uuid4().hex
        self.redis = None

    def normalise(self, data: dict) -> dict:
        kind = str(data.get("rj_kind") or data.get("kind") or "plain")
        item = {"title": str(data.get("title") or "")[:200], "artist": str(data.get("artist") or "")[:200],
                "rj_kind": kind, "rid": data.get("rid"),
                "at": data.get("at") or self.now_fn().isoformat(timespec="seconds")}
        if kind == "client":                         # external feed song: raw ICY "Artist - Title"
            item["title"], item["artist"] = _split_icy(item["title"], item["artist"])
        item["rj_talking"] = kind not in ("plain", "", "none", "song", "client", "bed", "safe")
        return item

    def update(self, data: dict, *, publish: bool = True) -> dict:
        item = self.normalise(data)
        if item["rj_kind"] == "bed":                   # the waiting bed is not "now playing" (and floods history)
            return self.current or item
        if self.current and self.current.get("rid") is not None and self.current.get("rid") == item["rid"] \
                and self.current.get("title") == item["title"]:
            return self.current                     # duplicate hook call for the same item
        self.current = item
        self.counts[item["rj_kind"]] += 1
        self.history.appendleft(item)
        for q in list(self.subscribers):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                pass                                # slow client: it will get the next one
        if publish and self.redis is not None:
            try:
                self.redis.publish(self.CHANNEL, json.dumps({"src": self.instance, "item": item}))
                self.redis.set(self.CHANNEL + ":current", json.dumps(item))
            except Exception as e:                  # Redis down must never break the hook
                log.warning("redis publish failed: %s", e)
        return item

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=20)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    def connect_redis(self, url: str) -> bool:
        try:
            import redis  # optional dependency
        except ImportError:
            log.info("REDIS_URL set but the redis package is not installed; now-playing stays in memory")
            return False
        try:
            self.redis = redis.Redis.from_url(url, socket_timeout=2, decode_responses=True)
            self.redis.ping()
            cur = self.redis.get(self.CHANNEL + ":current")
            if cur and self.current is None:
                self.current = json.loads(cur)
                self.history.appendleft(self.current)
            return True
        except Exception as e:
            log.warning("redis unavailable (%s); now-playing stays in memory", e)
            self.redis = None
            return False

    def listen_redis(self, loop: asyncio.AbstractEventLoop, stop: threading.Event) -> None:
        """Blocking: forward other replicas' updates into this hub (run in a thread)."""
        if self.redis is None:
            return
        try:
            ps = self.redis.pubsub(ignore_subscribe_messages=True)
            ps.subscribe(self.CHANNEL)
            while not stop.is_set():
                msg = ps.get_message(timeout=1.0)
                if not msg:
                    continue
                data = json.loads(msg["data"])
                if data.get("src") != self.instance:
                    loop.call_soon_threadsafe(lambda d=data["item"]: self.update(d, publish=False))
        except Exception as e:
            log.warning("redis listener stopped: %s", e)


# --------------------------------------------------------------------------- #
# Rate limiting (ENG-100)
# --------------------------------------------------------------------------- #

class RateLimiter:
    """Token bucket per key: `capacity` requests, refilled evenly over `period_s`. Uses a Redis
    fixed window instead when a Redis client is attached (shared across replicas)."""

    def __init__(self, capacity: int, period_s: float = 3600.0, clock: Callable[[], float] = time.monotonic):
        self.capacity, self.period_s, self.clock = capacity, period_s, clock
        self.buckets: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()
        self.redis = None

    def allow(self, key: str) -> bool:
        if self.capacity <= 0:
            return True
        if self.redis is not None:
            try:
                k = f"airj:rl:{key}:{int(time.time() // self.period_s)}"
                n = self.redis.incr(k)
                if n == 1:
                    self.redis.expire(k, int(self.period_s) + 5)
                return n <= self.capacity
            except Exception as e:
                log.warning("redis rate limit failed (%s); using memory", e)
        now = self.clock()
        rate = self.capacity / self.period_s
        with self.lock:
            tokens, last = self.buckets.get(key, (float(self.capacity), now))
            tokens = min(self.capacity, tokens + (now - last) * rate)
            if tokens < 1:
                self.buckets[key] = (tokens, now)
                return False
            self.buckets[key] = (tokens - 1, now)
            if len(self.buckets) > 50000:                  # bound memory under a flood
                self.buckets.pop(next(iter(self.buckets)))
            return True


# --------------------------------------------------------------------------- #
# Context
# --------------------------------------------------------------------------- #

class Ctx:
    """Everything a route needs; hung on app.state.ctx."""

    def __init__(self, settings: Settings, store=None, now_fn: Callable[[], datetime] | None = None):
        self.settings = settings
        self._store = store
        self._store_lock = threading.Lock()
        self.now_fn = now_fn or datetime.now
        self.hub = NowPlayingHub(now_fn=self.now_fn)
        self.limiter = RateLimiter(settings.requests_per_hour)
        self.listen_limiter = RateLimiter(settings.listen_events_per_min, period_s=60.0)
        self.login_limiter = RateLimiter(settings.login_per_ip_per_15min, period_s=900.0)
        self.last_poll: dict = {}
        self._art_ids: dict[tuple[str, str], tuple[float, int | None]] = {}

    @property
    def store(self):
        if self._store is None:
            with self._store_lock:
                if self._store is None:
                    from models.db import default_url
                    from models.store import Store
                    from paths import secret
                    url = secret("DATABASE_URL").strip()
                    if not url:
                        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
                        url = (self.settings.data_dir / "station.db").as_posix()
                    self._store = Store(url or default_url())
        return self._store

    # ---- station files ------------------------------------------------------ #

    @property
    def data_dir(self) -> Path:
        return self.settings.data_dir

    def safe_mode_file(self) -> Path:
        return self.data_dir / "SAFE_MODE"

    def safe_mode(self) -> bool:
        return self.safe_mode_file().exists()

    def set_safe_mode(self, on: bool, actor: str) -> bool:
        return self._set_flag(self.safe_mode_file(), "safe_mode", on, actor)

    def mute_rj_file(self) -> Path:
        return self.data_dir / "MUTE_RJ"

    def mute_rj(self) -> bool:
        """MUTE_RJ: music, jingles and produced promos keep playing; no spoken RJ items (read by the
        orchestrator each tick, like SAFE_MODE)."""
        return self.mute_rj_file().exists()

    def set_mute_rj(self, on: bool, actor: str) -> bool:
        return self._set_flag(self.mute_rj_file(), "mute_rj", on, actor)

    def _set_flag(self, f: Path, name: str, on: bool, actor: str) -> bool:
        if on:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            f.write_text(f"{actor} {self.now_fn().isoformat(timespec='seconds')}\n", encoding="utf-8")
        else:
            f.unlink(missing_ok=True)
        self.store.audit(actor, f"{name}.on" if on else f"{name}.off", {})
        return on

    async def liquidsoap(self, op: str, *args):
        """Operator command on Liquidsoap's telnet through the orchestrator's playout client (`op` is
        a Playout method: emergency, dump, rearm, operator_status). Raises OSError / TimeoutError when
        Liquidsoap is unreachable."""
        from playout import Playout
        p = Playout(self.settings.ls_host, self.settings.ls_port, timeout=self.settings.ls_timeout_s)
        return await getattr(p, op)(*args)

    def track_id_for(self, title, artist) -> int | None:
        """Library track id for a now-playing title/artist (album art, ENG-092). Cached for 5 min."""
        key = (str(title or "").strip().lower(), str(artist or "").strip().lower())
        if not key[0]:
            return None
        hit = self._art_ids.get(key)
        if hit and time.monotonic() - hit[0] < 300:
            return hit[1]
        tid = None
        try:
            import sqlalchemy as sa
            from models.db import tracks as t
            q = sa.select(t.c.id).where(sa.func.lower(t.c.title) == key[0])
            if key[1]:
                q = q.where(sa.func.lower(t.c.artist) == key[1])
            with self.store.lock, self.store.engine.connect() as c:
                tid = c.execute(q.order_by(t.c.id).limit(1)).scalar()
        except Exception as e:
            log.debug("track lookup failed: %s", e)
        if len(self._art_ids) > 2000:
            self._art_ids.clear()
        self._art_ids[key] = (time.monotonic(), tid)
        return tid

    def with_art(self, item: dict | None) -> dict | None:
        """Add `track_id` + `art` (URL path) to a now-playing item: songs found in the library get
        /api/art/<id>, everything else a generated placeholder keyed by title + kind."""
        if not item:
            return item
        item = dict(item)
        tid = None if item.get("rj_talking") else self.track_id_for(item.get("title"), item.get("artist"))
        item["track_id"] = tid
        if tid is not None:
            item["art"] = f"/api/art/{tid}"
        else:
            item["art"] = "/api/art/placeholder.svg?" + urlencode(
                {"seed": item.get("title") or item.get("rj_kind") or "", "kind": item.get("rj_kind") or ""})
        return item

    def command(self, cmd: str, actor: str, **extra) -> Path:
        """Drop a command file for the orchestrator (it consumes and deletes it)."""
        d = self.data_dir / "commands"
        d.mkdir(parents=True, exist_ok=True)
        body = {"cmd": cmd, "actor": actor, "at": self.now_fn().isoformat(timespec="seconds"), **extra}
        path = d / f"{int(time.time() * 1000)}_{cmd}.json"
        while path.exists():                              # two clicks within the same millisecond
            path = d / f"{int(time.time() * 1000) + 1}_{cmd}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(body), encoding="utf-8")
        os.replace(tmp, path)
        self.store.audit(actor, f"command.{cmd}", {"file": path.name, **extra})
        return path

    def read_json(self, name: str) -> tuple[dict | None, float | None]:
        """(parsed $DATA_DIR/<name>, age in seconds by mtime) or (None, None)."""
        p = self.data_dir / name
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data, max(0.0, time.time() - p.stat().st_mtime)
        except (OSError, ValueError):
            return None, None

    def status(self) -> tuple[dict | None, float | None]:
        return self.read_json("status.json")

    def now_playing(self) -> dict:
        res = self._now_playing()
        res["current"] = self.with_art(res["current"])
        res["onair"] = self.onair_snapshot(res["current"])
        return res

    def onair_snapshot(self, current: dict | None = None) -> dict | None:
        """What clients key on: `rj_talking` (our AI RJ on air now) and, in mirror mode, `live_rj_talking`
        (the live stream's signal), the phase and the program. None when the station runs no select/mirror flow."""
        try:
            from programs.onair import OnAirRepo
            st = OnAirRepo.from_store(self.store).get_state()
        except Exception:
            return None
        if not st:
            return None
        cur = current if current is not None else self.hub.current
        snap = {"flow": st.get("flow"), "rj_talking": bool(cur.get("rj_talking")) if cur else bool(st.get("rj_talking")),
                "live_rj_talking": st.get("live_rj_talking"), "signal_source": st.get("signal_source"),
                "phase": st.get("phase") or st.get("state"), "program": st.get("program"),
                "program_start": st.get("program_start"), "program_end": st.get("program_end")}
        snap.update(self._console_view(st))
        return snap

    def _console_view(self, st: dict) -> dict:
        """The same "what is on air" the admin On-air card shows (GET /api/admin/onair/state), minus the
        operator-only parts (live stream URL, queue, controls), so the listener page shows the same
        program, RJ, time slot, state and item. `state`: song | talking | preparing_talk | waiting | unknown;
        `now`: the item on air ({title, artist, kind, art}) or None while the instrumental bed plays."""
        out: dict = {"state": st.get("state") or "unknown", "now": None, "stale": True}
        if st.get("state_updated_at"):
            try:
                out["stale"] = (datetime.now() - datetime.fromisoformat(st["state_updated_at"])).total_seconds() > 90
            except ValueError:
                pass
        if st.get("rj_talking"):
            out["state"] = "talking"
        sig = st.get("signal") or {}
        try:
            from programs.onair import OnAirRepo
            import onair_routes as orr
            out["source"] = orr.listener_source(OnAirRepo.from_store(self.store))
        except Exception:
            out["source"] = "live"
        if out["source"] == "live" and st.get("flow") == "mirror" and (sig.get("title") or st.get("live_rj_talking")):
            # the admin card's "Live stream" row (no URL / raw ICY text: those stay admin-only)
            talking = bool(st.get("live_rj_talking"))
            out["live"] = {"title": sig.get("title") or "", "artist": sig.get("artist") or "",
                           "rj_talking": talking, "state": "rj" if talking else "song", "since_s": sig.get("since_s")}
        else:
            out["live"] = None
        playing = st.get("now")
        if playing and out["state"] != "waiting":
            item = {"title": playing.get("title") or "", "artist": playing.get("artist") or "",
                    "kind": playing.get("kind") or "plain"}
            item["rj_talking"] = item["kind"] not in ("plain", "", "none", "song", "client", "bed", "safe")
            out["now"] = {k: v for k, v in (self.with_art(item) or {}).items() if k != "track_id"}
        try:                                       # the program exactly as the admin card resolves it
            import admin_programs as ap
            import onair_routes as orr
            prog, row = orr._program_now(self)
            if row is not None:
                start, end = orr._slot(prog, ap._station_now(self))
                out["program"] = {"id": prog.id, "name": prog.name, "host": prog.host, "start": start, "end": end}
                out["program_start"], out["program_end"] = start, end
            else:
                out["program"] = None
        except Exception as e:                     # keep the orchestrator's own program
            log.debug("program lookup for the on-air view failed: %s", e)
        return out

    def onair_view(self, max_age_s: float = 2.0) -> dict | None:
        """onair_snapshot() cached for `max_age_s`: the SSE stream checks it every few seconds per listener."""
        hit = getattr(self, "_onair_cache", None)
        if hit and time.monotonic() - hit[0] < max_age_s:
            return hit[1]
        snap = self.onair_snapshot()
        self._onair_cache = (time.monotonic(), snap)
        return snap

    def _now_playing(self) -> dict:
        if self.hub.current is not None:
            return {"current": self.hub.current, "history": list(self.hub.history), "source": "liquidsoap"}
        st, _ = self.status()
        np_ = (st or {}).get("now_playing")
        cur = None
        if np_:
            cur = self.hub.normalise({"title": np_.get("title"), "artist": np_.get("artist"),
                                      "rj_kind": np_.get("kind"), "at": st.get("updated")})
        hist = []
        try:            # aired-time play log (status.json's recent_scheduled is queued, not aired)
            for p in self.store.plays(limit=20):
                h = self.hub.normalise({"title": p.get("title"), "artist": p.get("artist"), "rj_kind": p.get("kind"),
                                        "rid": p.get("rid"), "at": p.get("aired_at")})
                hist.append(h)
        except Exception as e:
            log.debug("play log unavailable: %s", e)
        return {"current": cur, "history": hist, "source": "status.json" if st else "none"}

    def inside_data_dir(self, path) -> Path | None:
        if not path:
            return None
        try:
            p = Path(path).resolve()
            p.relative_to(self.data_dir.resolve())
        except (OSError, ValueError):
            return None
        return p if p.is_file() else None
