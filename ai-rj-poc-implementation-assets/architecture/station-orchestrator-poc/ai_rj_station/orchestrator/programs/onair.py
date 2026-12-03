"""Select flow data: AI RJ talk scripts per program, the play queue, and the song library view.

Select flow (MUSIC_SOURCE=select, docs/platform/ARCHITECTURE.md): when a program starts the AI RJ talks
for 1-2 minutes, guided by the program's script; then the songs the admin or the program's RJ picked
(play_queue) play in order; while nothing is picked an instrumental bed loops; when the queue runs out
after a song the AI RJ talks again.

Scripts are *guidance* for the AI writer (topics, tone, lines to include), not text read verbatim. They
live in `program_scripts` (kind "talk"; program_id NULL = the default used by programs without one);
tone and language style are on `programs` (script_tone / script_language)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading

import sqlalchemy as sa

from models.db import play_queue, program_scripts, programs, settings, tracks

TALK_KINDS = ("intro", "link", "outro")
SCRIPT_KINDS = {"talk": "intro", "program_talk": "intro", "program_intro": "intro", "program_link": "link",
                "program_outro": "outro"}           # segment kinds / the old name -> script kind
LANGUAGE_STYLES = ("tamil", "english", "tanglish")
from tts.prosody import EMOTIONS                    # noqa: E402  = the LLM script "emotion" / TTS preset
DEFAULT_EMOTION = "warm"
VARIABLES = ("program_name", "rj_name", "time", "day", "mood", "song_title", "artist", "station_name")
DEFAULT_GUIDANCE = (
    "Welcome the listeners to {program_name} on {station_name}. Greet them for the time of day and say the "
    "time ({time}). Talk warmly about what this program is about and what listeners can expect, share one "
    "relatable thought or question for the audience, and invite them to stay. Finish by saying that a song "
    "is coming up next.")
DEFAULT_LINK_GUIDANCE = (
    "Back-announce the song that just played ({song_title} by {artist}) in a line, share one quick thought "
    "with the listeners of {program_name}, and say another song is coming up.")
DEFAULT_OUTRO_GUIDANCE = (
    "Thank the listeners for spending this time with {program_name}, mention that {station_name} continues "
    "with more music, and sign off warmly.")
DEFAULT_GUIDANCE_BY_KIND = {"intro": DEFAULT_GUIDANCE, "link": DEFAULT_LINK_GUIDANCE, "outro": DEFAULT_OUTRO_GUIDANCE}
DEFAULT_TONE = "warm, friendly"
DEFAULT_STYLE = "tamil"
TALK_SECONDS = (60.0, 120.0)            # the AI RJ talks for 1-2 minutes (intro)
LINK_SECONDS = float(os.environ.get("LINK_SECONDS", "20"))
TALK_SECONDS_BY_KIND = {"intro": TALK_SECONDS, "link": (max(8.0, LINK_SECONDS - 5), LINK_SECONDS + 10),
                        "outro": (20.0, 40.0)}


def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def render_guidance(template: str, values: dict) -> str:
    """Fill {variables}; unknown or empty ones are left out cleanly ("{mood}" -> "")."""
    def sub(m):
        key = m.group(1)
        v = values.get(key)
        return str(v) if v not in (None, "") else ""
    out = re.sub(r"\{([a-z_]+)\}", sub, template or "")
    out = re.sub(r"\bRJ\s+(RJ\b\.?)", r"\1", out, flags=re.IGNORECASE)     # "RJ {rj_name}" with "RJ Usha"
    return re.sub(r"\(\s*\)", "", re.sub(r"[ \t]+", " ", out)).strip()


def spoken_text(template: str, values: dict) -> str:
    """A script read word for word: variables filled, markdown emphasis / headings / bullets removed,
    a space after sentence ends that lost it ("Saturday.Take"), paragraphs joined into one read."""
    text = render_guidance(template, values)
    text = re.sub(r"(\*\*|__|\*|`)", "", text)
    text = re.sub(r"^\s*(#+|[-*•]\s)\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"([.!?])(?=[A-Z\u0B80-\u0BFF])", r"\1 ", text)
    text = re.sub(r"\s*\n+\s*", " ", text)
    return re.sub(r"\s{2,}", " ", text).strip()


class OnAirRepo:
    def __init__(self, engine: sa.engine.Engine, lock=None):
        self.engine = engine
        self.lock = lock or threading.RLock()

    @classmethod
    def from_store(cls, store) -> "OnAirRepo":
        return cls(store.engine, getattr(store, "lock", None))

    # ---- scripts --------------------------------------------------------------- #

    def _program_row(self, conn, slug: str):
        return conn.execute(sa.select(programs).where(programs.c.slug == slug)).first()

    def get_script(self, slug: str | None, kind: str = "intro") -> dict:
        """The script of `kind` (intro | link | outro) for a program: its own, else the default of that kind,
        else the built-in one. Tone / emotion / language style come from the program."""
        kind = SCRIPT_KINDS.get(kind, kind)
        if kind not in TALK_KINDS:
            raise ValueError(f"script kind must be one of {', '.join(TALK_KINDS)}")
        with self.engine.connect() as c:
            row = self._program_row(c, slug) if slug else None
            own = None
            if row is not None:
                own = c.execute(sa.select(program_scripts).where(
                    program_scripts.c.program_id == row.id, program_scripts.c.kind == kind)).first()
            default = c.execute(sa.select(program_scripts).where(
                program_scripts.c.program_id.is_(None), program_scripts.c.kind == kind)).first()
        rj_default = None
        if own is None and row is not None and getattr(row, "rj_user_id", None):
            rj_default = self.get_rj_default(row.rj_user_id, kind)
        if rj_default is not None:
            src = type("RjDefault", (), {
                "template": rj_default["guidance"], "enabled": True, "read_as_written": rj_default["read_as_written"],
                "updated_at": dt.datetime.fromisoformat(rj_default["updated_at"]) if rj_default.get("updated_at") else None,
                "updated_by": rj_default.get("updated_by")})()
        else:
            src = own or default
        return {
            "program": slug if row is not None else None, "kind": kind,
            "guidance": src.template if src is not None else DEFAULT_GUIDANCE_BY_KIND[kind],
            "enabled": bool(src.enabled) if src is not None else True,
            "read_as_written": bool(getattr(src, "read_as_written", False)) if src is not None else False,
            "rj_user_id": getattr(row, "rj_user_id", None) if row is not None else None,
            "tone": (row.script_tone if row is not None and row.script_tone else DEFAULT_TONE),
            "language_style": (row.script_language if row is not None and row.script_language else DEFAULT_STYLE),
            "emotion": (row.script_emotion if row is not None and getattr(row, "script_emotion", None) else DEFAULT_EMOTION),
            "seconds": list(TALK_SECONDS_BY_KIND[kind]),
            "source": ("program" if own is not None else "rj-default" if rj_default is not None
                       else "default" if default is not None else "built-in"),
            "updated_at": (src.updated_at.isoformat() if src is not None and src.updated_at else None),
            "updated_by": src.updated_by if src is not None else None,
        }

    def set_script(self, slug: str | None, *, guidance: str, tone: str | None = None,
                   language_style: str | None = None, emotion: str | None = None, enabled: bool = True,
                   kind: str = "intro", read_as_written: bool = False, actor: str = "system") -> dict:
        """Save a program's script of `kind` (slug=None: the default for programs without their own).
        Tone, emotion and language style are per program (they apply to all its talks)."""
        kind = SCRIPT_KINDS.get(kind, kind)
        if kind not in TALK_KINDS:
            raise ValueError(f"script kind must be one of {', '.join(TALK_KINDS)}")
        if language_style and language_style not in LANGUAGE_STYLES:
            raise ValueError(f"language_style must be one of {', '.join(LANGUAGE_STYLES)}")
        if emotion and emotion not in EMOTIONS:
            raise ValueError(f"emotion must be one of {', '.join(EMOTIONS)}")
        with self.lock, self.engine.begin() as c:
            pid = None
            if slug:
                row = self._program_row(c, slug)
                if row is None:
                    raise KeyError(slug)
                pid = row.id
                c.execute(sa.update(programs).where(programs.c.id == pid).values(
                    script_tone=tone or None, script_language=language_style or None,
                    script_emotion=emotion or None, updated_at=_now(), updated_by=actor))
            cond = (program_scripts.c.program_id == pid) if pid is not None else program_scripts.c.program_id.is_(None)
            vals = {"template": guidance, "enabled": enabled, "read_as_written": bool(read_as_written),
                    "updated_at": _now(), "updated_by": actor}
            if c.execute(sa.update(program_scripts).where(cond, program_scripts.c.kind == kind)
                         .values(**vals)).rowcount == 0:
                c.execute(program_scripts.insert().values(program_id=pid, kind=kind, **vals))
        return self.get_script(slug, kind)

    def reset_script(self, slug: str, actor: str = "system", kind: str = "intro") -> dict:
        """Drop a program's own script of `kind` (it uses the default again)."""
        kind = SCRIPT_KINDS.get(kind, kind)
        with self.lock, self.engine.begin() as c:
            row = self._program_row(c, slug)
            if row is None:
                raise KeyError(slug)
            c.execute(sa.delete(program_scripts).where(program_scripts.c.program_id == row.id,
                                                       program_scripts.c.kind == kind))
        return self.get_script(slug, kind)

    def reset_default_script(self, kind: str = "intro") -> None:
        """Drop the station default script of `kind` (programs without their own use the built-in text)."""
        kind = SCRIPT_KINDS.get(kind, kind)
        if kind not in TALK_KINDS:
            raise ValueError(f"script kind must be one of {', '.join(TALK_KINDS)}")
        with self.lock, self.engine.begin() as c:
            c.execute(sa.delete(program_scripts).where(program_scripts.c.program_id.is_(None),
                                                       program_scripts.c.kind == kind))

    # ---- an RJ's own default scripts (settings rj_default_script:<user id>:<kind>) ------------------ #

    def get_rj_default(self, user_id: int, kind: str = "intro") -> dict | None:
        """The default script an RJ set for all programs assigned to them (None when not set)."""
        kind = SCRIPT_KINDS.get(kind, kind)
        v = self.get_setting(f"rj_default_script:{int(user_id)}:{kind}")
        return v if isinstance(v, dict) and v.get("guidance") else None

    def set_rj_default(self, user_id: int, *, guidance: str, read_as_written: bool = False, kind: str = "intro",
                       actor: str = "system") -> dict:
        kind = SCRIPT_KINDS.get(kind, kind)
        if kind not in TALK_KINDS:
            raise ValueError(f"script kind must be one of {', '.join(TALK_KINDS)}")
        self.set_setting(f"rj_default_script:{int(user_id)}:{kind}",
                         {"guidance": guidance, "read_as_written": bool(read_as_written),
                          "updated_at": _now().isoformat(), "updated_by": actor}, actor)
        return self.get_rj_default(user_id, kind)

    def clear_rj_default(self, user_id: int, kind: str = "intro") -> None:
        kind = SCRIPT_KINDS.get(kind, kind)
        with self.lock, self.engine.begin() as c:
            c.execute(sa.delete(settings).where(settings.c.key == f"rj_default_script:{int(user_id)}:{kind}"))

    def script_sources(self, slug: str) -> dict:
        """{kind: "program" | "default" | "built-in"} for the overview tables."""
        return {k: self.get_script(slug, k)["source"] for k in TALK_KINDS}

    # ---- songs ----------------------------------------------------------------- #

    @staticmethod
    def _song(r) -> dict:
        m = r._mapping
        return {"id": m["id"], "title": m["title"], "artist": m["artist"], "folder": m["folder"] or "unsorted",
                "duration_s": round((m["duration_ms"] or 0) / 1000, 1), "path": m["path"]}

    def songs(self, q: str = "", folder: str | None = None, limit: int = 500) -> list[dict]:
        sel = sa.select(tracks).where(tracks.c.active.is_(True))
        if folder:
            sel = sel.where(sa.func.coalesce(tracks.c.folder, "unsorted") == folder)
        if q:
            like = f"%{q.strip().lower()}%"
            sel = sel.where(sa.or_(sa.func.lower(tracks.c.title).like(like), sa.func.lower(tracks.c.artist).like(like)))
        sel = sel.order_by(sa.func.coalesce(tracks.c.folder, "unsorted"), sa.func.lower(tracks.c.title)).limit(limit)
        with self.engine.connect() as c:
            return [self._song(r) for r in c.execute(sel)]

    def folders(self) -> list[dict]:
        f = sa.func.coalesce(tracks.c.folder, "unsorted")
        q = sa.select(f.label("folder"), sa.func.count().label("songs")).where(tracks.c.active.is_(True)) \
            .group_by(f).order_by(f)
        with self.engine.connect() as c:
            return [{"folder": r.folder, "songs": r.songs} for r in c.execute(q)]

    def song(self, track_id: int) -> dict | None:
        with self.engine.connect() as c:
            r = c.execute(sa.select(tracks).where(tracks.c.id == track_id, tracks.c.active.is_(True))).first()
        return self._song(r) if r is not None else None

    def playlist_songs(self, playlist_id: int) -> list[dict]:
        """Active songs of a playlist, in order (a mood_folder playlist = every song in that folder)."""
        from models.db import playlist_songs, playlists
        with self.engine.connect() as c:
            pl = c.execute(sa.select(playlists).where(playlists.c.id == playlist_id)).first()
            if pl is None:
                return []
            if not pl.mood_folder:
                q = (sa.select(tracks).join(playlist_songs, playlist_songs.c.track_id == tracks.c.id)
                     .where(playlist_songs.c.playlist_id == playlist_id, tracks.c.active.is_(True))
                     .order_by(playlist_songs.c.position))
                return [self._song(r) for r in c.execute(q)]
        return self.songs(folder=pl.mood_folder, limit=5000)

    def match_song(self, title: str, artist: str = "", cutoff: float = 0.75) -> dict | None:
        """The local song that best matches a title (+ artist) reported by the live stream, or None."""
        import difflib
        want = f"{title} {artist}".strip().lower()
        if not want:
            return None
        best, score = None, 0.0
        for s_ in self.songs(limit=5000):
            for cand in (f"{s_['title']} {s_['artist']}".lower(), s_["title"].lower()):
                r = difflib.SequenceMatcher(None, want, cand).ratio()
                if r > score:
                    best, score = s_, r
        return best if score >= cutoff else None

    def get_setting(self, key: str, default=None):
        with self.engine.connect() as c:
            v = c.execute(sa.select(settings.c.value_json).where(settings.c.key == key)).scalar()
        if v in (None, ""):
            return default
        try:
            return json.loads(v) if isinstance(v, str) else v
        except ValueError:
            return default

    def set_setting(self, key: str, value, actor: str = "system") -> None:
        vals = {"value_json": json.dumps(value, ensure_ascii=False, default=str), "updated_at": _now(),
                "updated_by": actor}
        with self.lock, self.engine.begin() as c:
            if c.execute(sa.update(settings).where(settings.c.key == key).values(**vals)).rowcount == 0:
                c.execute(settings.insert().values(key=key, **vals))

    def default_pool(self) -> list[dict]:
        """Songs for programs without their own source: settings default_music_folder, else every song."""
        folder = self.get_setting("default_music_folder")
        songs = self.songs(folder=folder, limit=5000) if folder else []
        return songs or self.songs(limit=5000)

    # ---- play queue ------------------------------------------------------------- #

    def queue(self, include_playing: bool = True) -> list[dict]:
        statuses = ["queued", "playing"] if include_playing else ["queued"]
        q = (sa.select(play_queue, tracks.c.title, tracks.c.artist, tracks.c.folder, tracks.c.duration_ms,
                       tracks.c.path)
             .join(tracks, tracks.c.id == play_queue.c.track_id)
             .where(play_queue.c.status.in_(statuses))
             .order_by(sa.case((play_queue.c.status == "playing", 0), else_=1), play_queue.c.position, play_queue.c.id))
        with self.engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(q)]
        return [{"id": r["id"], "track_id": r["track_id"], "status": r["status"], "title": r["title"],
                 "artist": r["artist"], "folder": r["folder"] or "unsorted",
                 "duration_s": round((r["duration_ms"] or 0) / 1000, 1), "path": r["path"],
                 "program": r["program_slug"], "requested_by": r["requested_by"],
                 "created_at": r["created_at"].isoformat() if r["created_at"] else None} for r in rows]

    def add(self, track_id: int, *, program_slug: str | None, actor: str, next_up: bool = False) -> dict:
        """Queue a song (at the end, or first in line with next_up)."""
        with self.lock, self.engine.begin() as c:
            if c.execute(sa.select(tracks.c.id).where(tracks.c.id == track_id, tracks.c.active.is_(True))).first() is None:
                raise KeyError(track_id)
            bound = sa.func.min if next_up else sa.func.max
            edge = c.execute(sa.select(bound(play_queue.c.position)).where(play_queue.c.status == "queued")).scalar()
            pos = ((edge or 0) - 1) if next_up else ((edge or 0) + 1)
            qid = c.execute(play_queue.insert().values(
                track_id=track_id, program_slug=program_slug, status="queued", position=pos, requested_by=actor,
                created_at=_now())).inserted_primary_key[0]
        return next(x for x in self.queue() if x["id"] == qid)

    def remove(self, queue_id: int, actor: str) -> bool:
        with self.lock, self.engine.begin() as c:
            return c.execute(sa.update(play_queue).where(play_queue.c.id == queue_id, play_queue.c.status == "queued")
                             .values(status="removed", ended_at=_now())).rowcount > 0

    def move(self, queue_id: int, direction: int) -> bool:
        """Swap a queued song with its neighbour (-1 = earlier, +1 = later)."""
        with self.lock, self.engine.begin() as c:
            rows = [dict(r._mapping) for r in c.execute(
                sa.select(play_queue.c.id, play_queue.c.position).where(play_queue.c.status == "queued")
                .order_by(play_queue.c.position, play_queue.c.id))]
            ids = [r["id"] for r in rows]
            if queue_id not in ids:
                return False
            i = ids.index(queue_id)
            j = i + (1 if direction > 0 else -1)
            if j < 0 or j >= len(ids):
                return False
            ids[i], ids[j] = ids[j], ids[i]
            for pos, qid in enumerate(ids):
                c.execute(sa.update(play_queue).where(play_queue.c.id == qid).values(position=pos))
        return True

    def next_queued(self) -> dict | None:
        items = self.queue(include_playing=False)
        return items[0] if items else None

    def mark(self, queue_id: int, status: str) -> None:
        vals: dict = {"status": status}
        if status == "playing":
            vals["started_at"] = _now()
        elif status in ("played", "skipped", "removed"):
            vals["ended_at"] = _now()
        with self.lock, self.engine.begin() as c:
            c.execute(sa.update(play_queue).where(play_queue.c.id == queue_id).values(**vals))

    def finish_stale_playing(self) -> int:
        """Songs left 'playing' by an earlier run are over."""
        with self.lock, self.engine.begin() as c:
            return c.execute(sa.update(play_queue).where(play_queue.c.status == "playing")
                             .values(status="played", ended_at=_now())).rowcount

    # ---- shared flow state (orchestrator -> API) -------------------------------- #

    def set_state(self, state: dict) -> None:
        vals = {"value_json": json.dumps(state, ensure_ascii=False, default=str), "updated_at": _now(),
                "updated_by": "orchestrator"}
        with self.lock, self.engine.begin() as c:
            if c.execute(sa.update(settings).where(settings.c.key == "onair_state").values(**vals)).rowcount == 0:
                c.execute(settings.insert().values(key="onair_state", **vals))

    def get_state(self) -> dict:
        with self.engine.connect() as c:
            row = c.execute(sa.select(settings.c.value_json, settings.c.updated_at)
                            .where(settings.c.key == "onair_state")).first()
        if row is None:
            return {}
        try:
            out = json.loads(row.value_json) if isinstance(row.value_json, str) else (row.value_json or {})
        except ValueError:
            out = {}
        out["state_updated_at"] = row.updated_at.isoformat() if row.updated_at else None
        return out
