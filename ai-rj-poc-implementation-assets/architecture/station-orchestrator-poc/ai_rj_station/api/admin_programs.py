"""Programs: admin CRUD (/api/admin/programs*), the YAML -> DB migration endpoints, and the public weekly
schedule (/api/schedule).

The database is the source of truth for programs (platform phase 1, docs/platform/ARCHITECTURE.md):
`programs` + `program_slots` via programs.repo.ProgramRepo. content/programs.yaml is read-only legacy:
it is migrated into the DB once (automatically on first use, or explicitly with
orchestrator/migrate_programs.py / POST /api/admin/programs/migration) and the content editor then
refuses to save it. Every write bumps the `programs_rev` setting; the orchestrator's registry polls it
and reloads, and a reload command is sent as well.

Overlapping programs are allowed (the station's real schedule has some) and reported as warnings; on
air the program with the lower priority wins. The fallback program (`default_program`) covers the gaps
and is never listed or edited here."""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import threading

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from admin_routes import get_ctx, require_admin
from api_state import Ctx
from tts.prosody import EMOTIONS   # emotion presets (orchestrator/tts/prosody.py)

log = logging.getLogger("api.programs")

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])
public_router = APIRouter(tags=["public"])

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_LABELS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
              "sat": "Saturday", "sun": "Sunday"}
WEEK_ORDER = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]       # as the station's schedule page shows it
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PROGRAM_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DEFAULTS = {"persona": "rj_nila", "voice": "nila_ta", "language": "Tamil", "clock": "default_hour",
            "approval": "auto", "topics": "general", "bed": "warm"}


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

class Window(BaseModel):
    days: list[str] = Field(..., min_length=1, max_length=7)
    start: str
    end: str

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[str]) -> list[str]:
        days = {str(d).strip().lower()[:3] for d in v}
        bad = days - set(DAYS)
        if bad:
            raise ValueError(f"unknown day(s) {', '.join(sorted(bad))}; use {', '.join(DAYS)}")
        return [d for d in DAYS if d in days]

    @field_validator("start", "end")
    @classmethod
    def _time(cls, v: str) -> str:
        v = str(v).strip()
        if len(v) == 4 and v[1] == ":":
            v = "0" + v
        if not HHMM.match(v):
            raise ValueError("time must be HH:MM (24-hour), e.g. 06:00 or 22:30")
        return v


class ProgramIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    host: str = Field("", max_length=80)
    description: str = Field("", max_length=500)
    enabled: bool = True
    schedule: list[Window] = Field(..., min_length=1, max_length=14)
    id: str | None = Field(None, max_length=64)              # create only; default: from the name
    persona: str | None = Field(None, max_length=64)
    voice: str | None = Field(None, max_length=64)
    language: str | None = Field(None, max_length=60)
    mode: str | None = Field(None, pattern="^(ai_rj|manual|default)$")
    music_source: str | None = Field(None, pattern="^(library|feed)$")
    rj_user_id: int | None = None                      # RJ account for the On air console (role rj)
    music_folder: str | None = Field(None, max_length=64)   # select flow: random songs from this folder ("" = none)
    talk_every_n_songs: int | None = Field(None, ge=1, le=20)  # select flow + folder: AI talk every N songs
    script_emotion: str | None = Field(None, pattern="^(" + "|".join(EMOTIONS) + ")?$")   # AI RJ emotion

    @field_validator("name", "host", "description")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(str(v).split()) if v else ""

    @field_validator("schedule")
    @classmethod
    def _windows(cls, v: list[Window]) -> list[Window]:
        for w in v:
            if w.start == w.end:
                raise ValueError(f"start and end are both {w.start}")
        return v


# --------------------------------------------------------------------------- #
# Repository + migration
# --------------------------------------------------------------------------- #

_migrate_lock = threading.Lock()


def _station(ctx: Ctx) -> dict:
    try:
        cfg = yaml.safe_load((ctx.settings.content_dir / "station.yaml").read_text(encoding="utf-8")) or {}
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def ensure_programs_in_db(ctx: Ctx):
    """The ProgramRepo, after migrating programs.yaml into an empty DB (PROGRAMS_AUTO_MIGRATE, default on).
    A failed validation is logged and leaves the station on programs.yaml."""
    from programs.repo import ProgramRepo
    repo = ProgramRepo.from_store(ctx.store)
    if repo.migrated() or os.environ.get("PROGRAMS_AUTO_MIGRATE", "1") == "0":
        return repo
    with _migrate_lock:
        if repo.migrated() or not (ctx.settings.content_dir / "programs.yaml").exists():
            return repo
        from migrate_programs import migrate
        report = migrate(ctx.settings.content_dir, repo, apply=True, actor="auto-migration")
        if report["errors"]:
            log.error("programs.yaml was not migrated to the database: %s", "; ".join(report["errors"]))
        else:
            log.info("programs migrated to the database: %d created, %d updated, %d unchanged",
                     len(report["created"]), len(report["updated"]), len(report["unchanged"]))
            ctx.store.audit("system", "programs.migrate", {k: report[k] for k in ("created", "updated", "unchanged")})
            ctx.command("reload_content", "system", reason="programs migrated to the database")
    return repo


def _repo(ctx: Ctx):
    repo = ensure_programs_in_db(ctx)
    if not repo.migrated():
        raise HTTPException(409, "programs are not in the database yet: run the migration "
                                 "(POST /api/admin/programs/migration?apply=true or orchestrator/migrate_programs.py)")
    return repo


def _fallback_id(ctx: Ctx, repo, progs: list[dict]) -> str | None:
    """The program that covers the hours nothing else does (registry.active_program's default)."""
    want = repo.default_program() or _station(ctx).get("default_program")
    if want and any(d.get("id") == want for d in progs):
        return want
    return progs[-1].get("id") if progs else None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48]


def _new_id(body: ProgramIn, progs: list[dict]) -> str:
    taken = {d.get("id") for d in progs}
    if body.id:
        pid = body.id.strip().lower()
        if not PROGRAM_ID.match(pid):
            raise HTTPException(422, "id: lowercase letters, digits, _ and - only")
        if pid in taken:
            raise HTTPException(409, f"a program with id {pid!r} already exists")
        return pid
    base = _slug(body.name) or "program"
    pid, n = base, 2
    while pid in taken:
        pid, n = f"{base}_{n}", n + 1
    return pid


def _view(d: dict, fallback: str | None = None) -> dict:
    return {"id": d.get("id"), "name": d.get("name") or d.get("id"), "host": d.get("host") or "",
            "description": d.get("description") or "", "enabled": d.get("enabled", True) is not False,
            "schedule": [{"days": [x for x in DAYS if x in {str(y).lower()[:3] for y in (w.get("days") or DAYS)}],
                          "start": str(w.get("start")), "end": str(w.get("end"))}
                         for w in d.get("schedule") or [] if isinstance(w, dict)],
            "persona": d.get("persona"), "voice": d.get("voice"), "language": d.get("language"),
            "mode": d.get("mode", "ai_rj"), "music_source": d.get("music_source", "library"),
            "priority": d.get("priority", 0), "rj_user_id": d.get("rj_user_id"),
            "music_folder": d.get("music_folder") or "", "talk_every_n_songs": d.get("talk_every_n_songs"),
            "script_emotion": d.get("script_emotion") or "",
            "fallback": d.get("id") == fallback}


def _minutes(hhmm: str) -> int:
    h, m = str(hhmm).split(":")
    return int(h) % 24 * 60 + int(m)


def _intervals(prog: dict) -> list[tuple[int, int]]:
    """Week minutes [start, end) a program covers, Monday 00:00 = 0; overnight windows wrap."""
    week = 7 * 1440
    out = []
    for w in prog["schedule"]:
        a, b = _minutes(w["start"]), _minutes(w["end"])
        length = (b - a) % 1440 or 1440
        for day in w["days"]:
            s = DAYS.index(day) * 1440 + a
            e = s + length
            if e <= week:
                out.append((s, e))
            else:                                              # Sunday night into Monday morning
                out += [(s, week), (0, e - week)]
    return out


def _fmt(minute: int) -> str:
    d, m = divmod(minute % (7 * 1440), 1440)
    return f"{DAY_LABELS[DAYS[d]][:3]} {m // 60:02d}:{m % 60:02d}"


def overlaps(progs: list[dict], only: str | None = None) -> list[str]:
    """Human-readable overlaps between enabled scheduled programs (optionally only those involving `only`).
    `progs` are views in priority order, so the first of a pair is the one that airs."""
    views = [p for p in progs if p["enabled"] and p["schedule"] and not p.get("fallback")]
    out = []
    for i, a in enumerate(views):
        for b in views[i + 1:]:
            if only and only not in (a["id"], b["id"]):
                continue
            for s1, e1 in _intervals(a):
                for s2, e2 in _intervals(b):
                    s, e = max(s1, s2), min(e1, e2)
                    if s < e:
                        out.append(f"{_fmt(s)}-{_fmt(e)[4:]}: \"{a['name']}\" and \"{b['name']}\" overlap "
                                   f"(\"{a['name']}\" airs, it has priority)")
    return out


def _content_registry(ctx: Ctx):
    from programs.registry import ContentRegistry
    return ContentRegistry.load(ctx.settings.content_dir)


def _validate_refs(ctx: Ctx, values: dict) -> None:
    reg = _content_registry(ctx)
    if values.get("persona") and values["persona"] not in reg.personas:
        raise HTTPException(422, f"unknown persona {values['persona']!r} (have {', '.join(sorted(reg.personas))})")
    if values.get("voice") and values["voice"] not in reg.voices:
        raise HTTPException(422, f"unknown voice {values['voice']!r} (have {', '.join(sorted(reg.voices))})")


def _changes(body: ProgramIn) -> dict:
    """The fields this API edits; None removes a key (an empty description)."""
    out = {"name": body.name, "host": body.host, "description": body.description or None, "enabled": body.enabled,
           "schedule": [{"days": w.days, "start": w.start, "end": w.end} for w in body.schedule]}
    for k in ("persona", "voice", "language", "mode", "music_source"):
        v = getattr(body, k)
        if v:
            out[k] = v.strip()
    if "rj_user_id" in body.model_fields_set:          # sent: set it (null clears the assignment)
        out["rj_user_id"] = body.rj_user_id
    if "music_folder" in body.model_fields_set:
        out["music_folder"] = (body.music_folder or "").strip().lower() or None
    if "talk_every_n_songs" in body.model_fields_set:
        out["talk_every_n_songs"] = body.talk_every_n_songs
    if "script_emotion" in body.model_fields_set:
        out["script_emotion"] = body.script_emotion or None
    return out


def _rj_users(ctx: Ctx) -> list[dict]:
    """Active accounts with the RJ role (assignable to programs)."""
    import sqlalchemy as sa
    from models.db import admin_users as u
    q = sa.select(u.c.id, u.c.name, u.c.email).where(u.c.role == "rj", u.c.is_active.is_(True)).order_by(u.c.name)
    with ctx.store.engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(q)]


def _folders(ctx: Ctx) -> list[dict]:
    try:
        from programs.onair import OnAirRepo
        return OnAirRepo.from_store(ctx.store).folders()
    except Exception:
        return []


def _check_rj(ctx: Ctx, values: dict) -> None:
    rid = values.get("rj_user_id")
    if rid is not None and rid not in {r["id"] for r in _rj_users(ctx)}:
        raise HTTPException(422, "rj_user_id must be an active account with the RJ role")


def _written(ctx: Ctx, actor: str, action: str, pid: str) -> None:
    ctx.command("reload_content", actor, reason=f"{action} {pid}")


# --------------------------------------------------------------------------- #
# Admin CRUD
# --------------------------------------------------------------------------- #

@router.get("/programs")
def list_programs(ctx: Ctx = Depends(get_ctx)):
    repo = _repo(ctx)
    progs = repo.load_dicts()
    fb = _fallback_id(ctx, repo, progs)
    views = [_view(d, fb) for d in progs]
    reg = _content_registry(ctx)
    return {"programs": [v for v in views if not v["fallback"]], "overlaps": overlaps(views),
            "fallback": next((v for v in views if v["fallback"]), None), "source": "db",
            "personas": sorted(reg.personas), "voices": sorted(reg.voices), "days": DAYS,
            "rj_users": _rj_users(ctx), "music_folders": _folders(ctx),
            "timezone": _station(ctx).get("timezone")}


@router.get("/programs/migration")
def migration_status(ctx: Ctx = Depends(get_ctx)):
    """Where programs come from, and whether programs.yaml changed since it was migrated."""
    from programs.repo import MARKER, ProgramRepo
    repo = ProgramRepo.from_store(ctx.store)
    marker = repo.get_setting(MARKER) or {}
    from migrate_programs import yaml_sha256
    yaml_sha = yaml_sha256(ctx.settings.content_dir) if (ctx.settings.content_dir / "programs.yaml").exists() else None
    return {"source": "db" if repo.migrated() else "yaml", "marker": marker or None, "rev": repo.rev(),
            "programs_in_db": len(repo.load_dicts()),
            "yaml_changed_since_migration": bool(marker and yaml_sha and marker.get("yaml_sha256") != yaml_sha)}


@router.post("/programs/migration")
def run_migration(apply: bool = Query(False), ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """Migrate programs.yaml into the DB: a dry run unless apply=true. Idempotent; Super Admin only."""
    from migrate_programs import migrate
    from programs.repo import ProgramRepo
    repo = ProgramRepo.from_store(ctx.store)
    report = migrate(ctx.settings.content_dir, repo, apply=apply, actor=actor)
    if report["errors"]:
        raise HTTPException(422, {"message": "programs.yaml has errors; nothing was migrated", **report})
    if apply:
        ctx.store.audit(actor, "programs.migrate", {k: report[k] for k in ("created", "updated", "unchanged", "db_only")})
        _written(ctx, actor, "migrate", "programs")
    return report


@router.get("/programs/{prog_id}")
def get_program(prog_id: str, ctx: Ctx = Depends(get_ctx)):
    repo = _repo(ctx)
    d = repo.get(prog_id)
    if d is None:
        raise HTTPException(404, f"unknown program {prog_id!r}")
    return _view(d, _fallback_id(ctx, repo, repo.load_dicts()))


@router.post("/programs", status_code=201)
def create_program(body: ProgramIn, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    from programs.repo import ProgramError
    repo = _repo(ctx)
    progs = repo.load_dicts()
    pid = _new_id(body, progs)
    d = {"id": pid, **DEFAULTS, **{k: v for k, v in _changes(body).items() if v is not None},
         "priority": max([p.get("priority", 0) for p in progs] or [0]) + 10}
    _validate_refs(ctx, d)
    _check_rj(ctx, d)
    try:
        created = repo.create(d, actor)
    except ProgramError as e:
        raise HTTPException(409 if "already exists" in str(e) else 422, str(e))
    progs = repo.load_dicts()
    fb = _fallback_id(ctx, repo, progs)
    ctx.store.audit(actor, "program.create", {"id": pid, "name": body.name})
    _written(ctx, actor, "create", pid)
    return {"program": _view(created, fb), "overlaps": overlaps([_view(x, fb) for x in progs], only=pid)}


@router.put("/programs/{prog_id}")
def update_program(prog_id: str, body: ProgramIn, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    from programs.repo import ProgramError
    repo = _repo(ctx)
    progs = repo.load_dicts()
    fb = _fallback_id(ctx, repo, progs)
    if not any(p["id"] == prog_id for p in progs):
        raise HTTPException(404, f"unknown program {prog_id!r}")
    if prog_id == fb:
        raise HTTPException(409, "the fallback program covers the unscheduled hours and is not edited here")
    changes = _changes(body)
    _validate_refs(ctx, changes)
    _check_rj(ctx, changes)
    try:
        updated = repo.update(prog_id, changes, actor)
    except ProgramError as e:
        raise HTTPException(422, str(e))
    progs = repo.load_dicts()
    ctx.store.audit(actor, "program.update", {"id": prog_id, "name": body.name})
    _written(ctx, actor, "update", prog_id)
    return {"program": _view(updated, fb), "overlaps": overlaps([_view(x, fb) for x in progs], only=prog_id)}


@router.delete("/programs/{prog_id}")
def delete_program(prog_id: str, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    repo = _repo(ctx)
    progs = repo.load_dicts()
    d = next((p for p in progs if p["id"] == prog_id), None)
    if d is None:
        raise HTTPException(404, f"unknown program {prog_id!r}")
    if prog_id == _fallback_id(ctx, repo, progs):
        raise HTTPException(409, "the fallback program covers the unscheduled hours and cannot be deleted")
    repo.delete(prog_id, actor)
    ctx.store.audit(actor, "program.delete", {"id": prog_id, "name": d.get("name")})
    _written(ctx, actor, "delete", prog_id)
    return {"deleted": prog_id}


# --------------------------------------------------------------------------- #
# Public weekly schedule
# --------------------------------------------------------------------------- #

_reg_lock = threading.Lock()
_reg_cache: dict[str, object] = {}


def _registry(ctx: Ctx):
    """A content registry whose programs come from the DB (hot-reloaded on programs_rev)."""
    from programs.registry import ContentRegistry
    repo = ensure_programs_in_db(ctx)
    key = f"{ctx.settings.content_dir}|{ctx.store.engine.url}"
    with _reg_lock:
        reg = _reg_cache.get(key)
        if reg is None:
            reg = _reg_cache[key] = ContentRegistry.load(ctx.settings.content_dir, repo)
        else:
            reg.reload_if_changed()
        return reg


def _station_now(ctx: Ctx) -> dt.datetime:
    """Local station time (station.yaml `timezone`), naive like the schedule windows."""
    tz = _station(ctx).get("timezone")
    if tz:
        try:
            from zoneinfo import ZoneInfo
            return dt.datetime.now(ZoneInfo(str(tz))).replace(tzinfo=None)
        except Exception:
            pass
    return ctx.now_fn() if hasattr(ctx, "now_fn") else dt.datetime.now()


def window_progress(w, now: dt.datetime) -> tuple[int, int]:
    """(seconds since this airing of window `w` started, its length in seconds), in station time.
    An overnight window (end <= start) seen after midnight started yesterday."""
    day = now.date() if now.time() >= w.start else now.date() - dt.timedelta(days=1)
    start = dt.datetime.combine(day, w.start)
    end = dt.datetime.combine(day + dt.timedelta(days=1 if w.end <= w.start else 0), w.end)
    duration = int((end - start).total_seconds())
    return max(0, min(duration, int((now - start).total_seconds()))), duration


def build_schedule(reg, now: dt.datetime, timezone: str | None = None) -> dict:
    fallback = reg.station.get("default_program")
    live = reg.active_program(now)
    live_window = None
    if live is not None and live.id != fallback:
        live_window = next((w for w in live.schedule if w.contains(now)), None)
    days = []
    for day in WEEK_ORDER:
        items = []
        for p in reg.programs:
            if not p.enabled or p.id == fallback:
                continue
            for w in p.schedule:
                if day not in w.days:
                    continue
                # an overnight window that started yesterday is listed on its start day
                is_live = (w is live_window and p is live
                           and (DAYS[now.weekday()] == day if now.time() >= w.start
                                else DAYS[(now.weekday() - 1) % 7] == day))
                items.append({"id": p.id, "name": p.name, "host": p.host, "description": p.description,
                              "mode": p.mode, "start": f"{w.start:%H:%M}", "end": f"{w.end:%H:%M}",
                              "live": bool(is_live)})
        items.sort(key=lambda x: (x["start"], x["end"]))
        days.append({"day": day, "label": DAY_LABELS[day], "programs": items})
    now_prog = None
    if live_window is not None:
        elapsed_s, duration_s = window_progress(live_window, now)
        now_prog = {"id": live.id, "name": live.name, "host": live.host, "mode": live.mode,
                    "start": f"{live_window.start:%H:%M}", "end": f"{live_window.end:%H:%M}",
                    "elapsed_s": elapsed_s, "duration_s": duration_s}
    return {"timezone": timezone, "now": now_prog, "today": DAYS[now.weekday()], "days": days,
            "updated": now.isoformat(timespec="seconds")}


def next_change_s(reg, now: dt.datetime, horizon_h: int = 48) -> int | None:
    """Seconds until the next program boundary (any enabled program starts or ends), within `horizon_h`.
    Clients refresh "what is on air" then instead of polling."""
    fallback = reg.station.get("default_program")
    best = None
    for p in reg.programs:
        if not p.enabled or p.id == fallback:
            continue
        for w in p.schedule:
            for offset in range(-1, horizon_h // 24 + 1):
                day = (now + dt.timedelta(days=offset)).date()
                if DAYS[day.weekday()] not in w.days:
                    continue
                start = dt.datetime.combine(day, w.start)
                end = dt.datetime.combine(day + dt.timedelta(days=1 if w.end <= w.start else 0), w.end)
                for t in (start, end):
                    if t > now and (best is None or t < best):
                        best = t
    return None if best is None else max(1, int((best - now).total_seconds()))


@public_router.get("/api/schedule")
def schedule(view: str = Query("week", pattern="^(week|now)$"), ctx: Ctx = Depends(get_ctx)):
    """The week's schedule, or with view=now only the program on air and when that changes next."""
    reg, now, tz = _registry(ctx), _station_now(ctx), _station(ctx).get("timezone")
    if view == "now":
        full = build_schedule(reg, now, tz)
        return {"timezone": tz, "now": full["now"], "today": full["today"], "next_change_s": next_change_s(reg, now),
                "updated": full["updated"]}
    return {**build_schedule(reg, now, tz), "next_change_s": next_change_s(reg, now)}
