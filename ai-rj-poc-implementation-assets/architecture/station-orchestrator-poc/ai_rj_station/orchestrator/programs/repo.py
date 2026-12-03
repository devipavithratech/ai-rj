"""Programs in the database (platform phase 1; docs/platform/ARCHITECTURE.md).

ProgramRepo reads and writes `programs` + `program_slots` + `settings` (models/db.py, revision 0004).
Programs are exchanged as dicts in the legacy programs.yaml shape ({"id": slug, "name", "host",
"schedule": [{"days", "start", "end"}], "show", ...}), so the content registry builds Program objects
from either source with the same code (Program.from_dict).

Source of truth: once the YAML -> DB migration has run (settings `programs_source` = {"source": "db"}),
the registry, the schedule and the admin API use the DB; content/programs.yaml is read-only legacy.
Every write bumps settings `programs_rev`, which readers poll to hot-reload.

The migration (`migrate_from_yaml`) is idempotent (upsert by slug; unchanged programs are not touched),
runs in one transaction, and with apply=False rolls back and only reports the plan."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading

import sqlalchemy as sa

from models.db import MUSIC_SOURCES, PROGRAM_MODES, SCRIPT_EMOTIONS, program_slots, programs, settings

log = logging.getLogger("programs.repo")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MARKER = "programs_source"
REV = "programs_rev"
DEFAULT_PROGRAM = "default_program"

# YAML key -> column (values stored as they are)
_PLAIN = {"name": "name", "description": "description", "host": "host_name", "persona": "persona",
          "voice": "voice", "language": "language", "clock": "clock", "approval": "approval", "topics": "topics",
          "bed": "bed", "persona_version": "persona_version", "mode": "mode", "music_source": "music_source",
          "priority": "priority", "script_tone": "script_tone", "script_language": "script_language",
          "talk_every_n_songs": "talk_every_n_songs", "rj_user_id": "rj_user_id", "playlist_id": "playlist_id",
          "music_folder": "music_folder", "script_emotion": "script_emotion"}
_JSON = {"persona_ab": "persona_ab_json", "show": "show_json"}
_HANDLED = set(_PLAIN) | set(_JSON) | {"id", "enabled", "schedule"}
DEFAULTS = {"mode": "ai_rj", "music_source": "library", "approval": "auto", "priority": 0}


class ProgramError(ValueError):
    """A program the DB refuses (bad slug, time, day, mode...)."""


def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def _hhmm(v) -> str:
    s = str(v).strip()
    if len(s) == 4 and s[1] == ":":
        s = "0" + s
    if not HHMM.match(s):
        raise ProgramError(f"time {v!r} must be HH:MM (24-hour)")
    return s


def _days(v) -> list[str]:
    days = {str(d).strip().lower()[:3] for d in (v if v is not None else DAYS)}
    bad = days - set(DAYS)
    if bad:
        raise ProgramError(f"unknown day(s) {', '.join(sorted(bad))}; use {', '.join(DAYS)}")
    if not days:
        raise ProgramError("a schedule slot needs at least one day")
    return [d for d in DAYS if d in days]


def normalise(d: dict) -> dict:
    """A program dict with validated slug, days, times, mode and music source (raises ProgramError)."""
    out = {k: v for k, v in d.items() if v is not None}
    slug = str(out.get("id") or "").strip()
    if not SLUG.match(slug):
        raise ProgramError(f"program id {slug!r}: lowercase letters, digits, _ and - only")
    out["id"] = slug
    if not str(out.get("name") or "").strip():
        out["name"] = slug
    for k in ("persona", "voice"):
        if not str(out.get(k) or "").strip():
            raise ProgramError(f"program {slug}: {k} is required")
    for k, v in DEFAULTS.items():
        out.setdefault(k, v)
    if out["mode"] not in PROGRAM_MODES:
        raise ProgramError(f"program {slug}: mode must be one of {', '.join(PROGRAM_MODES)}")
    if out["music_source"] not in MUSIC_SOURCES:
        raise ProgramError(f"program {slug}: music_source must be one of {', '.join(MUSIC_SOURCES)}")
    out["enabled"] = out.get("enabled", True) is not False
    if out.get("music_folder") is not None:
        out["music_folder"] = str(out["music_folder"]).strip().lower()[:64] or None
        if out["music_folder"] is None:
            out.pop("music_folder")
    if out.get("script_emotion") and out["script_emotion"] not in SCRIPT_EMOTIONS:
        raise ProgramError(f"program {slug}: script_emotion must be one of {', '.join(SCRIPT_EMOTIONS)}")
    slots = []
    for w in out.get("schedule") or []:
        start, end = _hhmm(w.get("start")), _hhmm(w.get("end"))
        if start == end:
            raise ProgramError(f"program {slug}: slot start and end are both {start}")
        slots.append({"days": _days(w.get("days")), "start": start, "end": end})
    out["schedule"] = slots
    return out


def _row_values(d: dict) -> dict:
    vals = {col: d.get(key) for key, col in _PLAIN.items()}
    for key, col in _JSON.items():
        vals[col] = json.dumps(d[key], ensure_ascii=False) if d.get(key) not in (None, {}, []) else None
    extra = {k: v for k, v in d.items() if k not in _HANDLED}
    vals["extra_json"] = json.dumps(extra, ensure_ascii=False, default=str) if extra else None
    vals["enabled"] = bool(d.get("enabled", True))
    vals["slug"] = d["id"]
    return vals


def _loads(v):
    if v in (None, ""):
        return None
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return None


def _row_to_dict(r: dict, slots: list[dict]) -> dict:
    d = {"id": r["slug"]}
    for key, col in _PLAIN.items():
        if r.get(col) is not None:
            d[key] = r[col]
    for key, col in _JSON.items():
        v = _loads(r.get(col))
        if v not in (None, {}, []):
            d[key] = v
    if not r.get("enabled", True):
        d["enabled"] = False
    d["schedule"] = [{"days": s["days"].split(","), "start": s["start_time"], "end": s["end_time"]}
                     for s in sorted(slots, key=lambda s: (s["position"], s["id"]))]
    for k, v in (_loads(r.get("extra_json")) or {}).items():
        d.setdefault(k, v)
    d["_db_id"] = r["id"]
    return d


def _comparable(d: dict) -> dict:
    """What a migration compares: the program as stored, without DB-only bookkeeping."""
    out = {k: v for k, v in d.items() if not k.startswith("_") and v not in (None, "", {}, [])}
    out.setdefault("enabled", True)
    for k, v in DEFAULTS.items():
        out.setdefault(k, v)
    return out


class ProgramRepo:
    def __init__(self, engine: sa.engine.Engine, lock=None):
        self.engine = engine
        self.lock = lock or threading.RLock()

    @classmethod
    def from_store(cls, store) -> "ProgramRepo":
        return cls(store.engine, getattr(store, "lock", None))

    # ---- settings ------------------------------------------------------------ #

    def get_setting(self, key: str, default=None, conn=None):
        q = sa.select(settings.c.value_json).where(settings.c.key == key)
        if conn is not None:
            v = conn.execute(q).scalar()
        else:
            with self.engine.connect() as c:
                v = c.execute(q).scalar()
        out = _loads(v)
        return default if out is None else out

    def set_setting(self, conn, key: str, value, actor: str = "system") -> None:
        vals = {"value_json": json.dumps(value, ensure_ascii=False, default=str), "updated_at": _now(),
                "updated_by": actor}
        if conn.execute(sa.update(settings).where(settings.c.key == key).values(**vals)).rowcount == 0:
            conn.execute(settings.insert().values(key=key, **vals))

    def _bump(self, conn, actor: str) -> int:
        rev = int(self.get_setting(REV, 0, conn) or 0) + 1
        self.set_setting(conn, REV, rev, actor)
        return rev

    def migrated(self) -> bool:
        """True once programs live in the DB (the migration marker is set)."""
        try:
            return (self.get_setting(MARKER) or {}).get("source") == "db"
        except sa.exc.SQLAlchemyError:
            return False

    def rev(self) -> int:
        return int(self.get_setting(REV, 0) or 0)

    def default_program(self) -> str | None:
        return self.get_setting(DEFAULT_PROGRAM)

    # ---- reads --------------------------------------------------------------- #

    def _load(self, conn, where=None) -> list[dict]:
        q = sa.select(programs).order_by(programs.c.priority, programs.c.id)
        if where is not None:
            q = q.where(where)
        rows = [dict(r._mapping) for r in conn.execute(q)]
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        by_prog: dict[int, list[dict]] = {}
        for s in conn.execute(sa.select(program_slots).where(program_slots.c.program_id.in_(ids))):
            by_prog.setdefault(s.program_id, []).append(dict(s._mapping))
        return [_row_to_dict(r, by_prog.get(r["id"], [])) for r in rows]

    def load_dicts(self) -> list[dict]:
        """Every program (priority order), in the programs.yaml shape."""
        with self.lock, self.engine.connect() as c:
            return self._load(c)

    def get(self, slug: str) -> dict | None:
        with self.lock, self.engine.connect() as c:
            found = self._load(c, programs.c.slug == slug)
        return found[0] if found else None

    # ---- writes -------------------------------------------------------------- #

    def _write_slots(self, conn, pid: int, slots: list[dict]) -> None:
        conn.execute(sa.delete(program_slots).where(program_slots.c.program_id == pid))
        for i, w in enumerate(slots):
            conn.execute(program_slots.insert().values(program_id=pid, days=",".join(w["days"]),
                                                      start_time=w["start"], end_time=w["end"], position=i))

    def _insert(self, conn, d: dict, actor: str) -> int:
        vals = _row_values(d)
        res = conn.execute(programs.insert().values(**vals, created_at=_now(), updated_at=_now(), updated_by=actor))
        pid = res.inserted_primary_key[0]
        self._write_slots(conn, pid, d["schedule"])
        return pid

    def _update(self, conn, pid: int, d: dict, actor: str) -> None:
        conn.execute(sa.update(programs).where(programs.c.id == pid)
                     .values(**_row_values(d), updated_at=_now(), updated_by=actor))
        self._write_slots(conn, pid, d["schedule"])

    def create(self, d: dict, actor: str) -> dict:
        d = normalise(d)
        with self.lock, self.engine.begin() as c:
            if c.execute(sa.select(programs.c.id).where(programs.c.slug == d["id"])).first():
                raise ProgramError(f"a program with id {d['id']!r} already exists")
            self._insert(c, d, actor)
            self._bump(c, actor)
        return self.get(d["id"])

    def update(self, slug: str, changes: dict, actor: str) -> dict:
        """Merge `changes` into the stored program (None removes a key) and save it."""
        with self.lock, self.engine.begin() as c:
            found = self._load(c, programs.c.slug == slug)
            if not found:
                raise KeyError(slug)
            cur = found[0]
            merged = {k: v for k, v in cur.items() if not k.startswith("_")}
            for k, v in changes.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            merged["id"] = slug
            d = normalise(merged)
            self._update(c, cur["_db_id"], d, actor)
            self._bump(c, actor)
        return self.get(slug)

    def delete(self, slug: str, actor: str) -> bool:
        with self.lock, self.engine.begin() as c:
            pid = c.execute(sa.select(programs.c.id).where(programs.c.slug == slug)).scalar()
            if pid is None:
                return False
            c.execute(sa.delete(program_slots).where(program_slots.c.program_id == pid))
            c.execute(sa.delete(programs).where(programs.c.id == pid))
            self._bump(c, actor)
        return True

    def reorder(self, slugs: list[str], actor: str) -> None:
        """Priorities 10, 20, ... in the given order (overlaps: the earlier one airs)."""
        with self.lock, self.engine.begin() as c:
            for i, slug in enumerate(slugs):
                c.execute(sa.update(programs).where(programs.c.slug == slug).values(priority=(i + 1) * 10))
            self._bump(c, actor)

    # ---- YAML -> DB migration ------------------------------------------------- #

    def migrate_from_yaml(self, yaml_programs: list[dict], *, default_program: str | None = None,
                          apply: bool = False, actor: str = "migration", source_info: dict | None = None) -> dict:
        """Upsert the YAML programs by slug, keeping their order as priority (10, 20, ...).

        Returns {"apply", "created", "updated", "unchanged", "db_only", "errors"}; with errors nothing is
        written. Idempotent: a second run reports every program as unchanged."""
        report = {"apply": apply, "created": [], "updated": [], "unchanged": [], "db_only": [], "errors": []}
        wanted: list[dict] = []
        seen: set[str] = set()
        for i, raw in enumerate(yaml_programs):
            try:
                d = normalise({**raw, "priority": raw.get("priority", (i + 1) * 10)})
            except ProgramError as e:
                report["errors"].append(str(e))
                continue
            if d["id"] in seen:
                report["errors"].append(f"program {d['id']}: duplicate id")
                continue
            seen.add(d["id"])
            wanted.append(d)
        if report["errors"]:
            return report
        with self.lock, self.engine.connect() as c:
            tx = c.begin()
            try:
                current = {d["id"]: d for d in self._load(c)}
                for d in wanted:
                    cur = current.get(d["id"])
                    if cur is None:
                        self._insert(c, d, actor)
                        report["created"].append(d["id"])
                    elif _comparable(cur) != _comparable(d):
                        self._update(c, cur["_db_id"], d, actor)
                        report["updated"].append(d["id"])
                    else:
                        report["unchanged"].append(d["id"])
                report["db_only"] = sorted(set(current) - seen)
                changed = bool(report["created"] or report["updated"])
                if default_program and self.get_setting(DEFAULT_PROGRAM, None, c) != default_program:
                    self.set_setting(c, DEFAULT_PROGRAM, default_program, actor)
                    changed = True
                if (self.get_setting(MARKER, {}, c) or {}).get("source") != "db":
                    self.set_setting(c, MARKER, {"source": "db", "migrated_at": _now().isoformat(),
                                                 **(source_info or {})}, actor)
                    changed = True
                if changed:
                    self._bump(c, actor)
                if apply:
                    tx.commit()
                else:
                    tx.rollback()
            except Exception:
                tx.rollback()
                raise
        return report
