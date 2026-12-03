"""Store: the station's single state facade over models/db.py (SQLite locally, PostgreSQL in prod).

Drop-in replacement for the original library.Store (`log`, `recent_tracks`, `count`, `close`) plus
segments with a review lifecycle, aired-time play log, listener requests, moderation/escalation,
analytics, listen sessions, audit, consent, usage/cost, track embeddings and privacy purge. All
methods are thread-safe; dict results use plain JSON-friendly values (timestamps as ISO strings,
*_json columns decoded)."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from models import db
from models.db import (analytics_samples, audit_log, consent_records, escalations, listen_sessions,
                       listener_requests, moderation_events, play_log, schedule, segments, track_embeddings, tracks,
                       usage_events)

log = logging.getLogger("store")

# Segment review lifecycle (ENG-045/054). "rendered" = audio produced but not yet pushed.
SEGMENT_STATUSES = ("draft", "pending_review", "approved", "rendered", "queued", "aired",
                    "rejected", "failed", "expired")
SEGMENT_TERMINAL = {"aired", "rejected", "failed", "expired"}
SEGMENT_TRANSITIONS = {
    "draft": {"pending_review", "approved"},
    "pending_review": {"approved", "draft"},          # draft = sent back for edits
    "approved": {"rendered", "queued"},
    "rendered": {"queued"},
    "queued": {"aired"},
}
# Listener requests. "escalated" = held for a human (ENG-075); never aired unless a moderator approves.
REQUEST_STATUSES = ("pending", "approved", "scheduled", "aired", "rejected", "escalated", "failed", "expired")
REQUEST_TERMINAL = {"aired", "rejected", "failed", "expired"}
REQUEST_TRANSITIONS = {
    "pending": {"approved", "escalated"},
    "escalated": {"approved"},
    "approved": {"scheduled"},
    "scheduled": {"aired", "approved"},               # approved = put back (e.g. slot dropped)
}
_ANY_TO = {"rejected", "failed", "expired"}           # reachable from every non-terminal status

# Listener consents are personal data and follow the listener retention period (ENG-113).
# Voice-talent / contract consents (voice:...) are kept until they have been expired that long.
LISTENER_CONSENT_SCOPES = ("air_listener_message", "live_call_broadcast")
CONSENT_AUDIO_EXT = {".wav", ".ogg", ".webm", ".mp3", ".m4a", ".flac", ".opus"}

# Player session events (ENG-074). Play time accrues from start/play/resume/heartbeat until pause/stop.
LISTEN_EVENTS = ("start", "play", "resume", "heartbeat", "pause", "skip", "stop")
LISTEN_IDLE_S = 300           # no event for this long = the player is gone (tab closed without "stop")


def _allowed(cur: str, new: str, transitions: dict, terminal: set) -> bool:
    if cur in terminal:
        return False
    return new in transitions.get(cur, set()) or new in _ANY_TO


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _ts(v) -> datetime | None:
    """Accept datetime / ISO string / None -> naive station-local datetime."""
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    if v.tzinfo is not None:
        v = v.astimezone().replace(tzinfo=None)
    return v


def _short(v, n: int = 64) -> str | None:
    """llm_model / tts_voice are VARCHAR(64): coerce and clip instead of failing on PostgreSQL."""
    return None if v is None else str(v)[:n]


def _vec_literal(vec) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


_UA_FAMILIES = [("Edge", r"Edg(e|A|iOS)?/"), ("Opera", r"OPR/|Opera"), ("Samsung Internet", r"SamsungBrowser"),
                ("Chrome", r"Chrome/|CriOS/"), ("Firefox", r"Firefox/|FxiOS/"), ("Safari", r"Safari/"),
                ("VLC", r"VLC|LibVLC"), ("curl", r"^curl/"), ("okhttp", r"okhttp")]


def ua_family(user_agent: str | None) -> str | None:
    """Coarse browser/player family from a User-Agent: only this is stored, never the raw string."""
    if not user_agent:
        return None
    for name, pat in _UA_FAMILIES:
        if re.search(pat, user_agent):
            return name
    return "other"


def _dumps(v) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False, default=str)


def _loads(s):
    if s is None:
        return None
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return s


def _row(r) -> dict:
    out = {}
    for k, v in r._mapping.items():
        if k.endswith("_json"):
            out[k[:-5]] = _loads(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat(timespec="seconds")
        else:
            out[k] = v
    return out


def _engine_for(path_or_url) -> sa.Engine:
    if path_or_url is None:
        url = db.default_url()
    elif isinstance(path_or_url, Path) or "://" not in str(path_or_url):
        url = f"sqlite:///{Path(path_or_url).as_posix()}"
    else:
        url = str(path_or_url)
    if url.startswith("sqlite"):
        kw: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kw["poolclass"] = StaticPool
        return sa.create_engine(url, **kw)
    return sa.create_engine(url, pool_pre_ping=True)


_TRACK_FIELDS = {"title", "artist", "album", "year", "language", "genre", "mood", "bpm", "energy", "valence",
                 "popularity", "explicit", "intro_ms", "outro_ms", "lufs", "mbid", "active"}
_SEGMENT_FIELDS = {"kind": "kind", "program": "program", "script": "script_text", "script_text": "script_text",
                   "ssml": "ssml", "context": "context_json", "info": "info_json", "moderation": "moderation_json",
                   "file": "audio_path", "audio_path": "audio_path", "duration_s": "duration_s", "air_at": "air_at",
                   "llm_model": "llm_model", "tts_voice": "tts_voice"}
_JSON_COLS = {"context_json", "info_json", "moderation_json"}


class Store:
    def __init__(self, path_or_url=None):
        self.engine = _engine_for(path_or_url)
        self.lock = threading.RLock()
        if self.engine.dialect.name == "postgresql" and os.environ.get("DB_AUTO_MIGRATE", "1") != "0":
            self._migrate_postgres()
        with self.lock:
            db.metadata.create_all(self.engine)     # SQLite works without running Alembic
        self.vector_backend = "python"              # "pgvector" once track_embeddings.embedding exists
        self.last_purge: dict = {}
        if self.engine.dialect.name == "postgresql":
            self._check_postgres()

    def _migrate_postgres(self) -> None:
        """`alembic upgrade head` on start (ENG-003/020), so a new release's schema changes (e.g. 0002:
        TEXT[] genre, JSONB, pgvector) apply without a manual step. Serialised with an advisory lock
        (orchestrator, API and workers start together). A database that earlier releases built with
        create_all (tables, no alembic_version) is stamped first: 0001 when tracks.genre is still TEXT,
        head when it already has the current types. DB_AUTO_MIGRATE=0 turns this off."""
        try:
            from alembic import command
            from alembic.config import Config
        except ImportError:
            log.warning("alembic not installed: schema not migrated (run `alembic upgrade head`)")
            return
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.attributes["configure_logger"] = False
        cfg.cmd_opts = type("Opts", (), {"x": [f"url={self.engine.url.render_as_string(hide_password=False)}"]})()
        try:
            with self.engine.connect() as lock:
                lock.execute(sa.text("SELECT pg_advisory_lock(hashtext('airj-alembic'))"))
                try:
                    tables = set(sa.inspect(lock).get_table_names())
                    if "alembic_version" not in tables and tables & set(db.metadata.tables):
                        genre = lock.execute(sa.text(
                            "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() "
                            "AND table_name = 'tracks' AND column_name = 'genre'")).scalar()
                        base = "head" if genre == "ARRAY" else "0001"
                        log.warning("database has tables but no alembic_version (built with create_all): "
                                    "stamping %s before upgrading", base)
                        command.stamp(cfg, base)
                    command.upgrade(cfg, "head")
                finally:
                    lock.execute(sa.text("SELECT pg_advisory_unlock(hashtext('airj-alembic'))"))
                    lock.commit()
        except Exception:
            log.exception("schema migration failed: run `alembic upgrade head` (orchestrator/alembic.ini)")

    def _check_postgres(self) -> None:
        q = sa.text("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = "
                    "current_schema() AND ((table_name = 'track_embeddings' AND column_name = 'embedding') "
                    "OR (table_name = 'tracks' AND column_name = 'genre'))")
        with self.engine.connect() as c:
            types = dict(c.execute(q).all())
        if "embedding" in types:
            self.vector_backend = "pgvector"
        if types.get("genre") != "ARRAY":
            log.error("tracks.genre is %s, not TEXT[]: run `alembic upgrade head` (orchestrator/alembic.ini)",
                      types.get("genre"))

    # ---- original library.Store API ----------------------------------------- #

    def log(self, *, air_at: datetime, item) -> None:
        with self.lock, self.engine.begin() as c:
            c.execute(schedule.insert().values(
                scheduled_at=datetime.now().isoformat(timespec="seconds"),
                air_at=air_at.isoformat(timespec="seconds"), kind=item.kind, track_path=item.track_path,
                title=item.title, artist=item.artist, duration_s=round(item.duration_s, 2), file=str(item.path),
                script=item.script, info=json.dumps(item.info, ensure_ascii=False, default=str)))

    def last_scheduled(self, file: str) -> dict | None:
        """The newest schedule-log row that pushed `file` (restores items after an orchestrator restart)."""
        with self.engine.connect() as c:
            r = c.execute(sa.select(schedule).where(schedule.c.file == str(file))
                          .order_by(schedule.c.id.desc()).limit(1)).first()
        if r is None:
            return None
        out = dict(r._mapping)
        out["info"] = _loads(out.get("info")) or {}
        return out

    def recent_tracks(self, n: int = 100) -> list[tuple]:
        """(track_path, artist) of the last `n` library songs, oldest first, for selector separation.

        Source is `play_log` (what actually aired, ENG-045). The `schedule` log (what was pushed) is
        used only while play_log has no song rows (fresh install, or on-air callbacks not wired)."""
        aired = (sa.select(play_log.c.track_path, play_log.c.artist).where(play_log.c.track_path.is_not(None))
                 .order_by(play_log.c.aired_at.desc(), play_log.c.id.desc()).limit(n))
        pushed = (sa.select(schedule.c.track_path, schedule.c.artist).where(schedule.c.track_path.is_not(None))
                  .order_by(schedule.c.id.desc()).limit(n))
        with self.lock, self.engine.connect() as c:
            rows = [tuple(r) for r in c.execute(aired)] or [tuple(r) for r in c.execute(pushed)]
        return list(reversed(rows))

    def count(self) -> int:
        with self.lock, self.engine.connect() as c:
            return c.execute(sa.select(sa.func.count()).select_from(schedule)).scalar_one()

    def close(self) -> None:
        with self.lock:
            self.engine.dispose()

    # ---- helpers -------------------------------------------------------------- #

    def _select(self, q) -> list[dict]:
        with self.lock, self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    @staticmethod
    def _audit(c, actor: str, action: str, details: dict) -> None:
        c.execute(audit_log.insert().values(at=_now(), actor=actor, action=action, details_json=_dumps(details)))

    # ---- tracks ----------------------------------------------------------------- #

    def upsert_track(self, meta: dict) -> int:
        """Insert or update a track keyed by `path`. Accepts rj_poc.Track field names
        (duration_s, licence, licence_expires, facts, tags); unknown keys go to `extra`."""
        meta = dict(meta)
        path = str(meta.pop("path"))
        vals: dict[str, Any] = {}
        for k in list(meta):
            if k in _TRACK_FIELDS:
                vals[k] = meta.pop(k)
        if "duration_s" in meta:
            d = meta.pop("duration_s")
            vals["duration_ms"] = None if d is None else int(round(float(d) * 1000))
        if "duration_ms" in meta:
            vals["duration_ms"] = meta.pop("duration_ms")
        for src, col in (("licence", "license_ref"), ("license_ref", "license_ref"),
                         ("licence_expires", "license_expires"), ("license_expires", "license_expires")):
            if src in meta:
                v = meta.pop(src)
                vals[col] = v.isoformat() if isinstance(v, date) else v
        for src in ("facts", "tags"):
            if src in meta:
                vals[f"{src}_json"] = _dumps(meta.pop(src))
        if isinstance(vals.get("genre"), (list, tuple)):
            vals["genre"] = ",".join(vals["genre"])
        if meta:
            vals["extra_json"] = _dumps(meta)
        now = _now()
        with self.lock, self.engine.begin() as c:
            tid = c.execute(sa.select(tracks.c.id).where(tracks.c.path == path)).scalar()
            if tid is None:
                vals.setdefault("title", Path(path).stem)
                vals.setdefault("artist", "Unknown")
                return c.execute(tracks.insert().values(path=path, created_at=now, updated_at=now, **vals)
                                 ).inserted_primary_key[0]
            c.execute(tracks.update().where(tracks.c.id == tid).values(updated_at=now, **vals))
            return tid

    def tracks(self, active_only: bool = False) -> list[dict]:
        q = sa.select(tracks).order_by(tracks.c.id)
        if active_only:
            q = q.where(tracks.c.active.is_(True))
        return [self._track_out(t) for t in self._select(q)]

    @staticmethod
    def _track_out(t: dict) -> dict:
        t["duration_s"] = None if t["duration_ms"] is None else t["duration_ms"] / 1000.0
        t["licence"], t["licence_expires"] = t["license_ref"], t["license_expires"]
        t["genres"] = db.TextList.split(t["genre"]) if t["genre"] else []
        return t

    def tracks_by_genre(self, genre: str, active_only: bool = True) -> list[dict]:
        """Tracks tagged `genre`. PostgreSQL: `genre @> ARRAY[...]` (GIN index); SQLite: match in the list text."""
        g = str(genre).strip()
        if self.engine.dialect.name == "postgresql":
            cond = sa.text("tracks.genre @> ARRAY[CAST(:g AS text)]").bindparams(g=g)
        else:
            cond = (sa.literal(",") + tracks.c.genre + sa.literal(",")).like(f"%,{g},%")
        q = sa.select(tracks).where(cond).order_by(tracks.c.id)
        if active_only:
            q = q.where(tracks.c.active.is_(True))
        return [self._track_out(t) for t in self._select(q)]

    # ---- track embeddings (ENG-103) ------------------------------------------------- #

    @staticmethod
    def _track_id(c, track) -> int | None:
        if isinstance(track, int):
            return track
        return c.execute(sa.select(tracks.c.id).where(tracks.c.path == str(getattr(track, "path", track)))).scalar()

    def upsert_embedding(self, track, vector, *, model: str = "meta-v1") -> int:
        """Store a track's embedding (track = id, path or Track). Always writes the portable `vector_json`;
        with pgvector also `embedding vector(EMBEDDING_DIM)` (NULL for other dimensions). Returns track id."""
        vec = [float(x) for x in vector]
        vals = {"model": model, "dim": len(vec), "vector_json": json.dumps(vec), "updated_at": _now()}
        with self.lock, self.engine.begin() as c:
            tid = self._track_id(c, track)
            if tid is None:
                raise KeyError(f"track {track!r} not found")
            if c.execute(sa.select(track_embeddings.c.track_id).where(track_embeddings.c.track_id == tid)).first():
                c.execute(track_embeddings.update().where(track_embeddings.c.track_id == tid).values(**vals))
            else:
                c.execute(track_embeddings.insert().values(track_id=tid, **vals))
            if self.vector_backend == "pgvector":
                c.execute(sa.text("UPDATE track_embeddings SET embedding = CAST(:v AS vector) WHERE track_id = :t"),
                          {"v": _vec_literal(vec) if len(vec) == db.EMBEDDING_DIM else None, "t": tid})
        return tid

    def embedding(self, track) -> list[float] | None:
        with self.lock, self.engine.connect() as c:
            tid = self._track_id(c, track)
            raw = None if tid is None else c.execute(
                sa.select(track_embeddings.c.vector_json).where(track_embeddings.c.track_id == tid)).scalar()
        return None if raw is None else json.loads(raw)

    def similar_tracks(self, track=None, k: int = 5, *, vector=None, active_only: bool = True) -> list[tuple[str, float]]:
        """Top-k (path, cosine similarity) for a stored track (id / path / Track) or a query `vector`;
        the query track itself is excluded. PostgreSQL + pgvector: `ORDER BY embedding <=> :q` (HNSW
        index). Otherwise (SQLite, no extension, other dimensions): cosine over `vector_json` in Python."""
        import numpy as np
        with self.lock, self.engine.connect() as c:
            qid = None if track is None else self._track_id(c, track)
            if vector is None:
                if qid is None:
                    raise KeyError(f"track {track!r} not found")
                raw = c.execute(sa.select(track_embeddings.c.vector_json)
                                .where(track_embeddings.c.track_id == qid)).scalar()
                if raw is None:
                    return []
                vector = json.loads(raw)
            vec = [float(x) for x in vector]
            if self.vector_backend == "pgvector" and len(vec) == db.EMBEDDING_DIM:
                sql = ("SELECT t.path, 1 - (e.embedding <=> CAST(:q AS vector)) FROM track_embeddings e "
                       "JOIN tracks t ON t.id = e.track_id WHERE e.embedding IS NOT NULL AND e.track_id <> :qid"
                       + (" AND t.active" if active_only else "")
                       + " ORDER BY e.embedding <=> CAST(:q AS vector) LIMIT :k")
                rows = c.execute(sa.text(sql), {"q": _vec_literal(vec), "qid": -1 if qid is None else qid,
                                                "k": int(k)}).all()
                return [(p, round(float(s), 4)) for p, s in rows]
            q = sa.select(tracks.c.path, track_embeddings.c.vector_json).join(
                tracks, tracks.c.id == track_embeddings.c.track_id)
            if qid is not None:
                q = q.where(track_embeddings.c.track_id != qid)
            if active_only:
                q = q.where(tracks.c.active.is_(True))
            rows = [(p, json.loads(v)) for p, v in c.execute(q)]
        rows = [(p, v) for p, v in rows if len(v) == len(vec)]
        if not rows:
            return []
        qv = np.asarray(vec, dtype=np.float64)
        mat = np.asarray([v for _, v in rows], dtype=np.float64)
        norms = np.linalg.norm(mat, axis=1) * (np.linalg.norm(qv) or 1.0)
        scores = (mat @ qv) / np.where(norms == 0, 1.0, norms)
        order = np.argsort(-scores, kind="stable")[:k]
        return [(rows[i][0], round(float(scores[i]), 4)) for i in order]

    # ---- segments --------------------------------------------------------------- #

    def create_segment(self, kind: str, script: str, *, program=None, context=None, status: str = "draft",
                       info=None, file=None, duration_s=None, air_at=None, ssml=None, llm_model=None,
                       tts_voice=None) -> int:
        """New segment row. `ssml`, `llm_model`, `tts_voice` are the ENG-045 audit columns: the markup sent
        to TTS, the model that wrote the script and the voice that read it (also settable later with
        update_segment)."""
        if status not in SEGMENT_STATUSES:
            raise ValueError(f"unknown segment status {status!r}")
        now = _now()
        with self.lock, self.engine.begin() as c:
            sid = c.execute(segments.insert().values(
                kind=kind, program=program, status=status, script_text=script or "", ssml=ssml,
                context_json=_dumps(context or {}), info_json=_dumps(info), audio_path=None if file is None else str(file),
                duration_s=duration_s, air_at=_ts(air_at), llm_model=_short(llm_model), tts_voice=_short(tts_voice),
                created_at=now, updated_at=now)).inserted_primary_key[0]
            self._audit(c, "system", "segment.create", {"segment_id": sid, "kind": kind, "status": status})
        return sid

    def get_segment(self, id: int) -> dict | None:
        rows = self._select(sa.select(segments).where(segments.c.id == id))
        return self._seg_out(rows[0]) if rows else None

    @staticmethod
    def _seg_out(d: dict) -> dict:
        d["script"], d["file"] = d["script_text"], d["audio_path"]
        return d

    def update_segment(self, id: int, *, actor: str = "system", **fields) -> None:
        """Edit content fields (script, context, info, file, ...). Status changes go through set_segment_status."""
        if "status" in fields:
            raise ValueError("use set_segment_status() to change status")
        vals = {}
        for k, v in fields.items():
            col = _SEGMENT_FIELDS.get(k)
            if col is None:
                raise ValueError(f"unknown segment field {k!r}")
            if col in _JSON_COLS:
                v = _dumps(v)
            elif col == "air_at":
                v = _ts(v)
            elif col == "audio_path" and v is not None:
                v = str(v)
            elif col in ("llm_model", "tts_voice"):
                v = _short(v)
            vals[col] = v
        if not vals:
            return
        with self.lock, self.engine.begin() as c:
            n = c.execute(segments.update().where(segments.c.id == id).values(updated_at=_now(), **vals)).rowcount
            if not n:
                raise KeyError(f"segment {id} not found")
            self._audit(c, actor, "segment.edit", {"segment_id": id, "fields": sorted(fields)})

    def set_segment_status(self, id: int, status: str, *, actor: str = "system", note=None) -> None:
        if status not in SEGMENT_STATUSES:
            raise ValueError(f"unknown segment status {status!r}")
        with self.lock, self.engine.begin() as c:
            cur = c.execute(sa.select(segments.c.status).where(segments.c.id == id)).scalar()
            if cur is None:
                raise KeyError(f"segment {id} not found")
            if cur == status:
                return
            if not _allowed(cur, status, SEGMENT_TRANSITIONS, SEGMENT_TERMINAL):
                raise ValueError(f"illegal segment transition {cur} -> {status}")
            c.execute(segments.update().where(segments.c.id == id).values(status=status, updated_at=_now()))
            self._audit(c, actor, "segment.status",
                        {"segment_id": id, "from": cur, "to": status, "note": note})

    def segments(self, status=None, limit: int = 100) -> list[dict]:
        q = sa.select(segments).order_by(segments.c.id.desc()).limit(limit)
        if status is not None:
            q = q.where(segments.c.status.in_([status] if isinstance(status, str) else list(status)))
        return [self._seg_out(d) for d in self._select(q)]

    # ---- play log (aired time) ---------------------------------------------------- #

    def log_play(self, *, rid, kind: str, title, artist, track_path=None, segment_id=None, started_at=None) -> int:
        with self.lock, self.engine.begin() as c:
            track_id = None
            if track_path is not None:
                track_id = c.execute(sa.select(tracks.c.id).where(tracks.c.path == str(track_path))).scalar()
            return c.execute(play_log.insert().values(
                rid=None if rid is None else str(rid), kind=kind, title=title, artist=artist,
                track_path=None if track_path is None else str(track_path), track_id=track_id,
                segment_id=segment_id, aired_at=_ts(started_at) or _now())).inserted_primary_key[0]

    def open_play(self, rid) -> bool:
        """True when play_log has an open (not ended) row for `rid` (see Station adopting the queue)."""
        with self.engine.connect() as c:
            return c.execute(sa.select(play_log.c.id).where(play_log.c.rid == str(rid), play_log.c.ended_at.is_(None))
                             .limit(1)).first() is not None

    def end_play(self, rid, ended_at=None) -> None:
        """Close the latest open play_log row for `rid` and compute duration_ms."""
        ended = _ts(ended_at) or _now()
        with self.lock, self.engine.begin() as c:
            row = c.execute(sa.select(play_log.c.id, play_log.c.aired_at)
                            .where(play_log.c.rid == str(rid), play_log.c.ended_at.is_(None))
                            .order_by(play_log.c.id.desc()).limit(1)).first()
            if row is None:
                log.debug("end_play: no open play for rid=%s", rid)
                return
            ms = max(0, int((ended - row.aired_at).total_seconds() * 1000))
            c.execute(play_log.update().where(play_log.c.id == row.id).values(ended_at=ended, duration_ms=ms))

    def plays(self, limit: int = 50) -> list[dict]:
        return self._select(sa.select(play_log).order_by(play_log.c.id.desc()).limit(limit))

    # ---- listener requests ----------------------------------------------------------- #

    def add_request(self, name, message, *, channel: str = "web", song_query=None, status: str = "pending",
                    contact=None) -> int:
        if status not in REQUEST_STATUSES:
            raise ValueError(f"unknown request status {status!r}")
        now = _now()
        with self.lock, self.engine.begin() as c:
            return c.execute(listener_requests.insert().values(
                channel=channel, display_name=name, message=message, song_query=song_query, contact=contact,
                status=status, created_at=now, updated_at=now)).inserted_primary_key[0]

    @staticmethod
    def _req_out(d: dict) -> dict:
        d["name"] = d["display_name"]
        return d

    def get_request(self, id: int) -> dict | None:
        rows = self._select(sa.select(listener_requests).where(listener_requests.c.id == id))
        return self._req_out(rows[0]) if rows else None

    def requests(self, status=None, limit: int = 100) -> list[dict]:
        q = sa.select(listener_requests).order_by(listener_requests.c.id.desc()).limit(limit)
        if status is not None:
            q = q.where(listener_requests.c.status.in_([status] if isinstance(status, str) else list(status)))
        return [self._req_out(d) for d in self._select(q)]

    def _set_request_status(self, c, id, status, actor, note) -> None:
        if status not in REQUEST_STATUSES:
            raise ValueError(f"unknown request status {status!r}")
        cur = c.execute(sa.select(listener_requests.c.status).where(listener_requests.c.id == id)).scalar()
        if cur is None:
            raise KeyError(f"request {id} not found")
        if cur == status:
            return
        if not _allowed(cur, status, REQUEST_TRANSITIONS, REQUEST_TERMINAL):
            raise ValueError(f"illegal request transition {cur} -> {status}")
        n = c.execute(listener_requests.update()
                      .where(listener_requests.c.id == id, listener_requests.c.status == cur)
                      .values(status=status, updated_at=_now())).rowcount
        if not n:      # changed under us (another process)
            raise ValueError(f"request {id} changed concurrently")
        self._audit(c, actor, "request.status", {"request_id": id, "from": cur, "to": status, "note": note})

    def set_request_status(self, id: int, status: str, *, actor: str = "system", note=None) -> None:
        with self.lock, self.engine.begin() as c:
            self._set_request_status(c, id, status, actor, note)

    def next_approved_request(self) -> dict | None:
        """Oldest approved request, atomically marked 'scheduled' (FOR UPDATE SKIP LOCKED on Postgres)."""
        q = (sa.select(listener_requests.c.id).where(listener_requests.c.status == "approved")
             .order_by(listener_requests.c.id).limit(1).with_for_update(skip_locked=True))
        with self.lock, self.engine.begin() as c:
            rid = c.execute(q).scalar()
            if rid is None:
                return None
            self._set_request_status(c, rid, "scheduled", "system", None)
            row = c.execute(sa.select(listener_requests).where(listener_requests.c.id == rid)).first()
        return self._req_out(_row(row))

    # ---- moderation / escalation ------------------------------------------------------- #

    def log_moderation(self, target_type: str, target_id, *, flagged: bool, categories: dict, provider: str,
                       text=None) -> int:
        """Record a verdict; for segments/requests it is also stored on the row (latest verdict wins)."""
        verdict = {"flagged": bool(flagged), "categories": categories or {}, "provider": provider}
        with self.lock, self.engine.begin() as c:
            mid = c.execute(moderation_events.insert().values(
                target_type=target_type, target_id=None if target_id is None else str(target_id),
                flagged=bool(flagged), categories_json=_dumps(categories or {}), provider=provider, text=text,
                created_at=_now())).inserted_primary_key[0]
            table = {"segment": segments, "request": listener_requests}.get(target_type)
            if table is not None and target_id is not None:
                c.execute(table.update().where(table.c.id == int(target_id)).values(moderation_json=_dumps(verdict)))
        return mid

    def moderation_events(self, target_type=None, target_id=None, limit: int = 100) -> list[dict]:
        q = sa.select(moderation_events).order_by(moderation_events.c.id.desc()).limit(limit)
        if target_type is not None:
            q = q.where(moderation_events.c.target_type == target_type)
        if target_id is not None:
            q = q.where(moderation_events.c.target_id == str(target_id))
        return self._select(q)

    def add_escalation(self, category: str, text, *, source: str, ref_id=None) -> int:
        with self.lock, self.engine.begin() as c:
            eid = c.execute(escalations.insert().values(
                category=category, text=text, source=source, ref_id=None if ref_id is None else str(ref_id),
                status="open", created_at=_now())).inserted_primary_key[0]
            self._audit(c, "system", "escalation.open",
                        {"escalation_id": eid, "category": category, "source": source, "ref_id": ref_id})
        return eid

    def escalations(self, open_only: bool = True) -> list[dict]:
        q = sa.select(escalations).order_by(escalations.c.id.desc())
        if open_only:
            q = q.where(escalations.c.status == "open")
        return self._select(q)

    def resolve_escalation(self, id: int, actor: str, note=None) -> None:
        with self.lock, self.engine.begin() as c:
            n = c.execute(escalations.update().where(escalations.c.id == id, escalations.c.status == "open")
                          .values(status="resolved", resolved_at=_now(), resolved_by=actor, note=note)).rowcount
            if not n:
                raise KeyError(f"no open escalation {id}")
            self._audit(c, actor, "escalation.resolve", {"escalation_id": id, "note": note})

    # ---- analytics ------------------------------------------------------------------------ #

    def record_listeners(self, count: int, *, mount: str = "live.mp3", at=None) -> None:
        with self.lock, self.engine.begin() as c:
            c.execute(analytics_samples.insert().values(at=_ts(at) or _now(), mount=mount, listeners=int(count)))

    def listener_stats(self, hours: float = 24, *, mount=None) -> dict:
        since = _now() - timedelta(hours=hours)
        cond = [analytics_samples.c.at >= since]
        if mount is not None:
            cond.append(analytics_samples.c.mount == mount)
        agg = sa.select(sa.func.max(analytics_samples.c.listeners), sa.func.avg(analytics_samples.c.listeners),
                        sa.func.count()).where(*cond)
        last = (sa.select(analytics_samples.c.listeners).where(*cond)
                .order_by(analytics_samples.c.at.desc(), analytics_samples.c.id.desc()).limit(1))
        with self.lock, self.engine.connect() as c:
            peak, avg, n = c.execute(agg).one()
            current = c.execute(last).scalar()
        return {"current": current or 0, "peak": peak or 0, "avg": round(float(avg or 0), 2), "samples": n,
                "hours": hours}

    def request_stats(self, hours=None, top: int = 10) -> dict:
        cond = []
        if hours is not None:
            cond.append(listener_requests.c.created_at >= _now() - timedelta(hours=hours))
        by_status = (sa.select(listener_requests.c.status, sa.func.count()).where(*cond)
                     .group_by(listener_requests.c.status))
        n = sa.func.count().label("n")
        songs = (sa.select(listener_requests.c.song_query, n)
                 .where(listener_requests.c.song_query.is_not(None), *cond)
                 .group_by(listener_requests.c.song_query).order_by(n.desc()).limit(top))
        with self.lock, self.engine.connect() as c:
            counts = {s: k for s, k in c.execute(by_status)}
            top_songs = [{"song": s, "count": k} for s, k in c.execute(songs)]
        return {"total": sum(counts.values()), "by_status": counts, "top_songs": top_songs}

    # ---- listen sessions (ENG-074) --------------------------------------------------------- #

    def record_listen_event(self, session_id: str, event: str, ts=None, **fields) -> dict:
        """Apply one player event to the session row (created on first sight) and return the row.

        event: start | play | resume | heartbeat (playing; heartbeat banks time so far) | pause | skip |
        stop. fields (all optional): client_type ("web", "mobile", ...), ua_family, or user_agent (reduced
        to a family by ua_family(); the raw string is not stored). Play time between two events is capped
        at LISTEN_IDLE_S so a player that vanished without "stop" does not count forever."""
        if event not in LISTEN_EVENTS:
            raise ValueError(f"unknown listen event {event!r}; expected one of {LISTEN_EVENTS}")
        sid = str(session_id or "").strip()[:64]
        if not sid:
            raise ValueError("session_id is required")
        unknown = set(fields) - {"client_type", "ua_family", "user_agent"}
        if unknown:
            raise ValueError(f"unknown listen event fields: {sorted(unknown)}")
        at = _ts(ts) or _now()
        family = fields.get("ua_family") or ua_family(fields.get("user_agent"))
        t = listen_sessions
        with self.lock, self.engine.begin() as c:
            row = c.execute(sa.select(t).where(t.c.session_id == sid)).first()
            if row is None:
                c.execute(t.insert().values(
                    session_id=sid, client_type=_short(fields.get("client_type"), 16), ua_family=_short(family, 32),
                    started_at=at, last_event_at=at, seconds_listened=0.0, skip_count=int(event == "skip"),
                    pause_count=int(event == "pause"), playing_since=None if event in ("pause", "stop") else at,
                    ended_at=at if event == "stop" else None))
            else:
                vals: dict[str, Any] = {"last_event_at": max(at, row.last_event_at)}
                if row.playing_since is not None:
                    end = min(at, row.last_event_at + timedelta(seconds=LISTEN_IDLE_S))
                    vals["seconds_listened"] = row.seconds_listened + max(0.0, (end - row.playing_since).total_seconds())
                    vals["playing_since"] = at
                if event in ("start", "play", "resume", "heartbeat"):
                    vals["playing_since"] = at
                    vals["ended_at"] = None
                elif event == "pause":
                    vals["playing_since"] = None
                    vals["pause_count"] = row.pause_count + 1
                elif event == "skip":
                    vals["skip_count"] = row.skip_count + 1
                elif event == "stop":
                    vals["playing_since"] = None
                    vals["ended_at"] = at
                if fields.get("client_type") and not row.client_type:
                    vals["client_type"] = _short(fields["client_type"], 16)
                if family and not row.ua_family:
                    vals["ua_family"] = _short(family, 32)
                c.execute(t.update().where(t.c.id == row.id).values(**vals))
            out = c.execute(sa.select(t).where(t.c.session_id == sid)).first()
        return _row(out)

    def listen_stats(self, since=None, *, until=None, limit: int = 100) -> dict:
        """Per-session listening for sessions started in [since, until) (default: the last 24 h).

        Returns {since, until, sessions, total_listen_s, avg_session_s, median_session_s, skips,
        skips_per_session, skip_rate (share of sessions with >= 1 skip), pauses, by_client,
        per_session: newest first, at most `limit`}. A session still playing counts up to now (capped
        at LISTEN_IDLE_S after its last event)."""
        now = _now()
        start = _ts(since) or now - timedelta(hours=24)
        end = _ts(until) or now + timedelta(seconds=1)   # _now() is whole seconds; include this second
        t = listen_sessions
        q = (sa.select(t).where(t.c.started_at >= start, t.c.started_at < end)
             .order_by(t.c.started_at.desc(), t.c.id.desc()))
        with self.lock, self.engine.connect() as c:
            rows = c.execute(q).all()
        per = []
        for r in rows:
            secs = r.seconds_listened or 0.0
            if r.playing_since is not None:
                stop = min(now, r.last_event_at + timedelta(seconds=LISTEN_IDLE_S))
                secs += max(0.0, (stop - r.playing_since).total_seconds())
            per.append({"session_id": r.session_id, "client_type": r.client_type, "ua_family": r.ua_family,
                        "started_at": r.started_at.isoformat(timespec="seconds"),
                        "ended_at": r.ended_at.isoformat(timespec="seconds") if r.ended_at else None,
                        "seconds_listened": round(secs, 1), "skip_count": r.skip_count, "pause_count": r.pause_count,
                        "active": r.ended_at is None and r.playing_since is not None})
        n = len(per)
        lengths = sorted(p["seconds_listened"] for p in per)
        skips = sum(p["skip_count"] for p in per)
        by_client: dict[str, int] = {}
        for p in per:
            by_client[p["client_type"] or "unknown"] = by_client.get(p["client_type"] or "unknown", 0) + 1
        return {
            "since": start.isoformat(timespec="seconds"), "until": end.isoformat(timespec="seconds"),
            "sessions": n, "total_listen_s": round(sum(lengths), 1),
            "avg_session_s": round(sum(lengths) / n, 1) if n else 0.0,
            "median_session_s": (lengths[n // 2] if n % 2 else round((lengths[n // 2 - 1] + lengths[n // 2]) / 2, 1))
            if n else 0.0,
            "skips": skips, "skips_per_session": round(skips / n, 3) if n else 0.0,
            "skip_rate": round(sum(1 for p in per if p["skip_count"]) / n, 3) if n else 0.0,
            "pauses": sum(p["pause_count"] for p in per), "by_client": by_client, "per_session": per[:limit],
        }

    # ---- audit ------------------------------------------------------------------------------ #

    def audit(self, actor: str, action: str, details: dict) -> None:
        with self.lock, self.engine.begin() as c:
            self._audit(c, actor, action, details)

    def audit_log(self, limit: int = 100) -> list[dict]:
        return self._select(sa.select(audit_log).order_by(audit_log.c.id.desc()).limit(limit))

    # ---- consent ------------------------------------------------------------------------------ #

    def add_consent(self, subject: str, scope: str, *, document_ref: str, granted_by: str, expires=None) -> int:
        if isinstance(expires, datetime):
            expires = expires.date()
        if isinstance(expires, date):
            expires = expires.isoformat()
        with self.lock, self.engine.begin() as c:
            cid = c.execute(consent_records.insert().values(
                subject=subject, scope=scope, document_ref=document_ref, granted_by=granted_by,
                granted_at=_now(), expires=expires)).inserted_primary_key[0]
            self._audit(c, granted_by, "consent.add", {"consent_id": cid, "subject": subject, "scope": scope})
        return cid

    def consents(self, subject=None) -> list[dict]:
        q = sa.select(consent_records).order_by(consent_records.c.id)
        if subject is not None:
            q = q.where(consent_records.c.subject == subject)
        today = date.today().isoformat()
        out = self._select(q)
        for r in out:
            r["valid"] = r["expires"] is None or r["expires"] >= today
        return out

    # ---- usage / cost --------------------------------------------------------------------------- #

    def record_usage(self, kind: str, provider: str, units: float, *, cost_usd: float = 0.0) -> None:
        with self.lock, self.engine.begin() as c:
            c.execute(usage_events.insert().values(at=_now(), kind=kind, provider=provider, units=float(units),
                                                   cost_usd=float(cost_usd)))

    def usage_summary(self, hours: float = 24) -> dict:
        since = _now() - timedelta(hours=hours)
        q = (sa.select(usage_events.c.kind, usage_events.c.provider, sa.func.sum(usage_events.c.units),
                       sa.func.sum(usage_events.c.cost_usd), sa.func.count())
             .where(usage_events.c.at >= since)
             .group_by(usage_events.c.kind, usage_events.c.provider)
             .order_by(usage_events.c.kind, usage_events.c.provider))
        with self.lock, self.engine.connect() as c:
            items = [{"kind": k, "provider": p, "units": float(u or 0), "cost_usd": round(float(cost or 0), 6),
                      "events": n} for k, p, u, cost, n in c.execute(q)]
        by_kind: dict[str, dict] = {}
        for it in items:
            b = by_kind.setdefault(it["kind"], {"units": 0.0, "cost_usd": 0.0})
            b["units"] += it["units"]
            b["cost_usd"] = round(b["cost_usd"] + it["cost_usd"], 6)
        return {"since": since.isoformat(timespec="seconds"), "hours": hours, "items": items, "by_kind": by_kind,
                "total_cost_usd": round(sum(i["cost_usd"] for i in items), 6)}

    # ---- privacy ---------------------------------------------------------------------------------- #

    def purge_listener_data(self, older_than_days: float, *, consent_audio_dir=None) -> int:
        """Retention purge (ENG-113): deletes, older than `older_than_days`,
          * listener requests with their voice-note audio, moderation records and consent records;
          * resolved escalations;
          * listener consent records (scopes in LISTENER_CONSENT_SCOPES, e.g. realtime call consent) and
            their recorded consent audio (document_ref pointing at a local audio file);
          * any consent record whose `expires` date passed more than `older_than_days` ago;
          * when `consent_audio_dir` is given, files in it older than the cutoff (realtime consent WAVs
            whose record was never stored).
        Returns the number of rows deleted; `self.last_purge` holds the breakdown."""
        now = _now()
        cutoff = now - timedelta(days=older_than_days)
        expired_before = (now - timedelta(days=older_than_days)).date().isoformat()
        with self.lock, self.engine.begin() as c:
            old = c.execute(sa.select(listener_requests.c.id, listener_requests.c.audio_path)
                            .where(listener_requests.c.created_at < cutoff)).all()
            ids = [r.id for r in old]
            n = 0
            if ids:
                n += c.execute(moderation_events.delete().where(
                    moderation_events.c.target_type == "request",
                    moderation_events.c.target_id.in_([str(i) for i in ids]))).rowcount
                n += c.execute(listener_requests.delete().where(listener_requests.c.id.in_(ids))).rowcount
            n += c.execute(escalations.delete().where(escalations.c.status == "resolved",
                                                      escalations.c.created_at < cutoff)).rowcount
            cr = consent_records.c
            consent_cond = sa.or_(
                sa.and_(cr.scope.in_(LISTENER_CONSENT_SCOPES), cr.granted_at < cutoff),
                sa.and_(cr.expires.is_not(None), cr.expires < expired_before),
                *([cr.subject.in_([f"request:{i}" for i in ids])] if ids else []))
            consents = c.execute(sa.select(cr.id, cr.document_ref).where(consent_cond)).all()
            if consents:
                n += c.execute(consent_records.delete().where(cr.id.in_([r.id for r in consents]))).rowcount
            self.last_purge = {"older_than_days": older_than_days, "requests": len(ids), "consents": len(consents),
                               "rows": n, "files": 0}
            self._audit(c, "system", "privacy.purge", dict(self.last_purge))
        files = [r.audio_path for r in old if r.audio_path]
        files += [r.document_ref for r in consents if Path(r.document_ref or "").suffix.lower() in CONSENT_AUDIO_EXT]
        if consent_audio_dir is not None and Path(consent_audio_dir).is_dir():
            ts_cut = cutoff.timestamp()
            files += [str(f) for f in Path(consent_audio_dir).iterdir() if f.is_file() and f.stat().st_mtime < ts_cut]
        for f in files:
            try:
                p = Path(f)
                if p.is_file():
                    p.unlink()
                    self.last_purge["files"] += 1
            except OSError as e:
                log.warning("purge: could not delete %s: %s", f, e)
        return n
