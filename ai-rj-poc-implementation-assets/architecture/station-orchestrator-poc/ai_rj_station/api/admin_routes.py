"""Admin API (/api/admin/*): live controls, script review, request moderation, escalations, content
editor, library/clocks, analytics, audit and privacy (ENG-042/054/059-062, 074/075/105/113).
Access: a signed-in admin account whose role grants the route's permission (api/auth.py
ROUTE_PERMISSIONS), or the break-glass Bearer ADMIN_TOKEN. Every state change is written to the
audit log with the acting operator."""
from __future__ import annotations

import asyncio
import bisect
import dataclasses
import json
import logging
import os
import re
import shutil
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
import yaml
from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api_intake import sanitize, update_request_fields
from api_metrics import count_by
from api_state import Ctx
from auth import require_admin  # noqa: F401  (re-exported: admin_personas imports it from here)

log = logging.getLogger("api.admin")


def get_ctx(request: Request) -> Ctx:
    return request.app.state.ctx


router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class Note(BaseModel):
    note: str | None = Field(None, max_length=500)


class SafeMode(BaseModel):
    on: bool


class Urgent(BaseModel):
    text: str = Field(..., min_length=3, max_length=600)


class ScriptEdit(BaseModel):
    script: str = Field(..., min_length=1, max_length=2000)


class Feedback(BaseModel):
    feedback: str = Field(..., min_length=1, max_length=500)


class RequestEdit(BaseModel):
    name: str | None = Field(None, max_length=80)
    message: str | None = Field(None, max_length=600)
    song: str | None = Field(None, max_length=200)


class ContentBody(BaseModel):
    content: str = Field(..., max_length=500_000)


class Purge(BaseModel):
    older_than_days: float | None = Field(None, ge=0)


def _status_error(e: Exception):
    if isinstance(e, KeyError):
        raise HTTPException(404, str(e).strip("'\""))
    raise HTTPException(409, str(e))


# --------------------------------------------------------------------------- #
# Live monitor + controls (ENG-042, ENG-059)
# --------------------------------------------------------------------------- #

@router.get("/status")
def status(ctx: Ctx = Depends(get_ctx)):
    from models.db import escalations, listener_requests, segments
    st, age = ctx.status()
    store = ctx.store
    return {
        "status": st, "status_age_s": None if age is None else round(age, 1),
        "orchestrator_stale": age is None or age > 60,
        "safe_mode": ctx.safe_mode(),
        "mute_rj": ctx.mute_rj(),
        "now_playing": ctx.now_playing()["current"],
        "counts": {"segments": count_by(store, segments, segments.c.status),
                   "requests": count_by(store, listener_requests, listener_requests.c.status),
                   "escalations_open": count_by(store, escalations, escalations.c.status).get("open", 0)},
        "listeners": store.listener_stats(hours=0.25, mount="all")["current"],
        "pending_commands": sorted(p.name for p in (ctx.data_dir / "commands").glob("*.json"))
        if (ctx.data_dir / "commands").exists() else [],
    }


@router.post("/safe-mode")
def safe_mode(body: SafeMode, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    return {"safe_mode": ctx.set_safe_mode(body.on, actor)}


@router.post("/skip")
def skip(ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    return {"command": ctx.command("skip", actor).name}


@router.post("/reload-content")
def reload_content(ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    return {"command": ctx.command("reload_content", actor).name}


@router.post("/urgent")
def urgent(body: Urgent, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    text = re.sub(r"[<>{}\[\]`\x00-\x1f]", " ", body.text)
    text = re.sub(r"\s+", " ", text).strip()
    sid = ctx.store.create_segment("urgent", text, status="approved",
                                   info={"priority": "urgent", "created_by": actor})
    ctx.store.audit(actor, "urgent.insert", {"segment_id": sid})
    return {"id": sid, "status": "approved"}


@router.post("/mute-rj")
def mute_rj(body: SafeMode, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """MUTE_RJ flag file: music, jingles and produced promos keep playing, no spoken RJ items."""
    return {"mute_rj": ctx.set_mute_rj(body.on, actor)}


async def _liquidsoap(ctx: Ctx, actor: str, action: str, op: str, *args):
    """Run a Liquidsoap operator command; audit success and failure (the operator must know)."""
    try:
        resp = await ctx.liquidsoap(op, *args)
    except (OSError, asyncio.TimeoutError) as e:
        ctx.store.audit(actor, action + ".failed", {"error": str(e)[:200] or type(e).__name__})
        raise HTTPException(502, f"Liquidsoap not reachable ({type(e).__name__}): the command was not applied")
    ctx.store.audit(actor, action, {"liquidsoap": resp})
    return resp


@router.post("/emergency")
async def emergency(body: SafeMode | None = Body(None), ctx: Ctx = Depends(get_ctx),
                    actor: str = Depends(require_admin)):
    """Emergency jingle: force Liquidsoap's emergency rotation (station-ID jingles + safe playlist)
    now (`airj.emergency on`); {"on": false} hands back to normal programming."""
    on = True if body is None else body.on
    resp = await _liquidsoap(ctx, actor, "emergency.on" if on else "emergency.off", "emergency", on)
    return {"emergency": resp == "on" if resp in ("on", "off") else on, "liquidsoap": resp}


@router.post("/dump")
async def dump(ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """Broadcast-delay dump button (ENG-085): the delayed live audio is cut before it airs and stays
    off air until /rearm (wait at least BROADCAST_DELAY_S before re-arming)."""
    return {"dumped": True, "liquidsoap": await _liquidsoap(ctx, actor, "live.dump", "dump")}


@router.post("/rearm")
async def rearm(ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    return {"dumped": False, "liquidsoap": await _liquidsoap(ctx, actor, "live.rearm", "rearm")}


@router.get("/playout")
async def playout_state(ctx: Ctx = Depends(get_ctx)):
    """Liquidsoap operator state (`airj.status`): emergency, live_dumped, delay_s, harbor, ..."""
    try:
        return {"reachable": True, **await ctx.liquidsoap("operator_status")}
    except (OSError, asyncio.TimeoutError) as e:
        return {"reachable": False, "error": str(e)[:200] or type(e).__name__}


# --------------------------------------------------------------------------- #
# Script review (ENG-054, ENG-060)
# --------------------------------------------------------------------------- #

def _segment_out(ctx: Ctx, s: dict) -> dict:
    s = dict(s)
    s["has_audio"] = ctx.inside_data_dir(s.get("file")) is not None
    s.pop("script_text", None)
    s.pop("audio_path", None)
    return s


def _segment(ctx: Ctx, sid: int) -> dict:
    s = ctx.store.get_segment(sid)
    if s is None:
        raise HTTPException(404, f"segment {sid} not found")
    return s


@router.get("/segments")
def segments(status: str | None = None, limit: int = Query(100, ge=1, le=500), ctx: Ctx = Depends(get_ctx)):
    st = status.split(",") if status and "," in status else status
    return [_segment_out(ctx, s) for s in ctx.store.segments(status=st, limit=limit)]


@router.get("/segments/{sid}")
def segment(sid: int, ctx: Ctx = Depends(get_ctx)):
    return _segment_out(ctx, _segment(ctx, sid))


def _set_segment(ctx: Ctx, sid: int, status: str, actor: str, note=None) -> dict:
    try:
        ctx.store.set_segment_status(sid, status, actor=actor, note=note)
    except (KeyError, ValueError) as e:
        _status_error(e)
    return _segment_out(ctx, _segment(ctx, sid))


@router.post("/segments/{sid}/approve")
def approve_segment(sid: int, body: Note | None = None, ctx: Ctx = Depends(get_ctx),
                    actor: str = Depends(require_admin)):
    return _set_segment(ctx, sid, "approved", actor, body.note if body else None)


@router.post("/segments/{sid}/reject")
def reject_segment(sid: int, body: Note | None = None, ctx: Ctx = Depends(get_ctx),
                   actor: str = Depends(require_admin)):
    return _set_segment(ctx, sid, "rejected", actor, body.note if body else None)


EDITABLE_SEGMENT = {"draft", "pending_review", "approved"}


@router.post("/segments/{sid}/edit")
def edit_segment(sid: int, body: ScriptEdit, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """Operator rewrites the script; the orchestrator re-renders it verbatim (info.needs_render)."""
    s = _segment(ctx, sid)
    if s["status"] not in EDITABLE_SEGMENT:
        raise HTTPException(409, f"segment {sid} is {s['status']}; only {sorted(EDITABLE_SEGMENT)} can be edited")
    info = dict(s.get("info") or {})
    info.update(needs_render=True, edited_by=actor, edited_at=ctx.now_fn().isoformat(timespec="seconds"),
                original_script=info.get("original_script") or s["script"])
    ctx.store.update_segment(sid, actor=actor, script=body.script.strip(), info=info)
    return _segment_out(ctx, _segment(ctx, sid))


@router.post("/segments/{sid}/regenerate")
def regenerate_segment(sid: int, body: Feedback, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """Send back to the writer with feedback: status -> draft, info.regenerate + info.feedback."""
    s = _segment(ctx, sid)
    if s["status"] != "pending_review":
        raise HTTPException(409, f"segment {sid} is {s['status']}; only pending_review can be regenerated")
    info = dict(s.get("info") or {})
    info.update(regenerate=True, feedback=body.feedback.strip(), feedback_by=actor)
    ctx.store.update_segment(sid, actor=actor, info=info)
    return _set_segment(ctx, sid, "draft", actor, f"regenerate: {body.feedback[:200]}")


@router.get("/segments/{sid}/audio")
def segment_audio(sid: int, ctx: Ctx = Depends(get_ctx)):
    s = _segment(ctx, sid)
    p = ctx.inside_data_dir(s.get("file"))
    if p is None:
        raise HTTPException(404, "no audio for this segment")
    return FileResponse(p)


# --------------------------------------------------------------------------- #
# Requests moderation (ENG-062) + escalations (ENG-075)
# --------------------------------------------------------------------------- #

def _req(ctx: Ctx, rid: int) -> dict:
    r = ctx.store.get_request(rid)
    if r is None:
        raise HTTPException(404, f"request {rid} not found")
    return r


def _req_out(ctx: Ctx, r: dict, open_esc: dict) -> dict:
    r = dict(r)
    r["has_audio"] = ctx.inside_data_dir(r.pop("audio_path", None)) is not None
    r["escalations"] = open_esc.get(str(r["id"]), [])
    r["contact"] = "yes" if r.get("contact") else None          # never ship PII to the browser
    r.pop("display_name", None)
    return r


def _open_escalations(ctx: Ctx) -> dict:
    out: dict[str, list] = {}
    for e in ctx.store.escalations(open_only=True):
        if e["source"] == "request" and e["ref_id"]:
            out.setdefault(e["ref_id"], []).append({"id": e["id"], "category": e["category"]})
    return out


@router.get("/requests")
def requests_(status: str | None = None, limit: int = Query(100, ge=1, le=500), ctx: Ctx = Depends(get_ctx)):
    st = status.split(",") if status and "," in status else status
    esc = _open_escalations(ctx)
    return [_req_out(ctx, r, esc) for r in ctx.store.requests(status=st, limit=limit)]


@router.post("/requests/{rid}/approve")
def approve_request(rid: int, body: Note | None = None, ctx: Ctx = Depends(get_ctx),
                    actor: str = Depends(require_admin)):
    r = _req(ctx, rid)
    if _open_escalations(ctx).get(str(rid)):
        raise HTTPException(409, "resolve the open escalation for this request before approving it")
    if not (r.get("message") or "").strip() and not r.get("song_query"):
        raise HTTPException(409, "request has no text yet (voice note without transcript): edit it first")
    try:
        ctx.store.set_request_status(rid, "approved", actor=actor, note=body.note if body else None)
    except (KeyError, ValueError) as e:
        _status_error(e)
    return _req_out(ctx, _req(ctx, rid), {})


@router.post("/requests/{rid}/reject")
def reject_request(rid: int, body: Note | None = None, ctx: Ctx = Depends(get_ctx),
                   actor: str = Depends(require_admin)):
    _req(ctx, rid)
    try:
        ctx.store.set_request_status(rid, "rejected", actor=actor, note=body.note if body else None)
    except (KeyError, ValueError) as e:
        _status_error(e)
    return _req_out(ctx, _req(ctx, rid), _open_escalations(ctx))


@router.patch("/requests/{rid}")
def edit_request(rid: int, body: RequestEdit, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    r = _req(ctx, rid)
    if r["status"] not in ("pending", "escalated", "approved"):
        raise HTTPException(409, f"request {rid} is {r['status']} and can no longer be edited")
    vals = {}
    if body.name is not None:
        vals["name"] = sanitize(body.name, 40) or "A listener"
    if body.message is not None:
        vals["message"] = sanitize(body.message, 280)
    if body.song is not None:
        vals["song"] = sanitize(body.song, 120) or None
    update_request_fields(ctx.store, rid, **vals)
    ctx.store.audit(actor, "request.edit", {"request_id": rid, "fields": sorted(vals)})
    if "message" in vals and r["channel"] == "voice":      # moderator typed the transcript: screen it now
        from api_intake import screen
        screen(ctx.store, rid, body.message or "")
    return _req_out(ctx, _req(ctx, rid), _open_escalations(ctx))


@router.get("/requests/{rid}/audio")
def request_audio(rid: int, ctx: Ctx = Depends(get_ctx)):
    from models.db import listener_requests as t
    with ctx.store.lock, ctx.store.engine.connect() as c:
        path = c.execute(sa.select(t.c.audio_path).where(t.c.id == rid)).scalar()
    p = ctx.inside_data_dir(path)
    if p is None:
        raise HTTPException(404, "no voice note for this request")
    return FileResponse(p)


@router.get("/escalations")
def escalations_(all: bool = False, ctx: Ctx = Depends(get_ctx)):
    return ctx.store.escalations(open_only=not all)


@router.post("/escalations/{eid}/resolve")
def resolve_escalation(eid: int, body: Note | None = None, ctx: Ctx = Depends(get_ctx),
                       actor: str = Depends(require_admin)):
    try:
        ctx.store.resolve_escalation(eid, actor, body.note if body else None)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'\""))
    return {"id": eid, "status": "resolved"}


# --------------------------------------------------------------------------- #
# Content editor (ENG-061, ENG-111): programs, personas, voices, sponsors, clocks, guardrails
# --------------------------------------------------------------------------- #

CONTENT_EXT = {".yaml", ".yml"}


def _content_path(ctx: Ctx, rel: str) -> Path:
    root = ctx.settings.content_dir.resolve()
    rel = (rel or "").replace("\\", "/").lstrip("/")
    p = (root / rel).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise HTTPException(400, "path outside CONTENT_DIR")
    if p.suffix.lower() not in CONTENT_EXT or p == root:
        raise HTTPException(400, "only .yaml/.yml files can be edited")
    return p


def _registry_problems(root: Path) -> list[str]:
    from programs.registry import ContentRegistry
    return ContentRegistry(root).validate()


def validate_content(ctx: Ctx, rel: str, text: str) -> dict:
    """Parse the YAML, then load the whole content tree with the change applied (in a temp copy).
    Only problems the edit introduces block the save; pre-existing ones come back as warnings."""
    errors: list[str] = []
    try:
        yaml.safe_load(text)
    except yaml.YAMLError as e:
        return {"ok": False, "errors": [f"YAML does not parse: {e}"], "warnings": []}
    root = ctx.settings.content_dir
    try:
        baseline = set(_registry_problems(root)) if root.exists() else set()
    except Exception as e:
        baseline = {f"current content does not load: {e}"}
    rel = _content_path(ctx, rel).relative_to(root.resolve()).as_posix()
    with tempfile.TemporaryDirectory() as w:
        tmp = Path(w) / "content"
        if root.exists():
            shutil.copytree(root, tmp)
        target = tmp / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        try:
            after = _registry_problems(tmp)
        except Exception as e:
            errors.append(f"content registry failed to load: {type(e).__name__}: {e}")
            after = []
        errors += [p for p in after if p not in baseline]
        if rel.startswith("clocks/"):
            try:
                from clock.format_clock import FormatClock
                FormatClock.from_dir(tmp / "clocks")
            except ImportError:
                pass
            except Exception as e:
                errors.append(f"clocks invalid: {e}")
        if rel.startswith("guardrails/"):
            try:
                from guardrails.blocklists import Blocklist
                Blocklist.load(tmp / "guardrails")
            except ImportError:
                pass
            except Exception as e:
                errors.append(f"guardrail lists invalid: {e}")
    return {"ok": not errors, "errors": errors, "warnings": sorted(baseline)}


@router.get("/content")
def content_files(ctx: Ctx = Depends(get_ctx)):
    root = ctx.settings.content_dir
    files = []
    if root.exists():
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix.lower() in CONTENT_EXT:
                files.append({"path": p.relative_to(root).as_posix(), "size": p.stat().st_size,
                              "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")})
    try:
        problems = _registry_problems(root) if root.exists() else ["CONTENT_DIR does not exist"]
    except Exception as e:
        problems = [f"content does not load: {e}"]
    return {"root": str(root), "files": files, "problems": problems}


@router.get("/content/file")
def content_get(path: str, ctx: Ctx = Depends(get_ctx)):
    p = _content_path(ctx, path)
    if not p.exists():
        raise HTTPException(404, "no such content file")
    return {"path": path, "content": p.read_text(encoding="utf-8")}


@router.post("/content/validate")
def content_validate(path: str, body: ContentBody, ctx: Ctx = Depends(get_ctx)):
    return validate_content(ctx, path, body.content)


def _history_name(rel: str, stamp: str) -> str:
    return f"{stamp}__{rel.replace('/', '__')}"


@router.put("/content/file")
def content_put(path: str, body: ContentBody, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    p = _content_path(ctx, path)
    rel = p.relative_to(ctx.settings.content_dir.resolve()).as_posix()
    if rel == "programs.yaml":
        from programs.repo import ProgramRepo
        if ProgramRepo.from_store(ctx.store).migrated():
            raise HTTPException(409, "programs.yaml is read-only: programs live in the database since the "
                                     "migration. Edit them in the Programs tab (/api/admin/programs).")
    res = validate_content(ctx, rel, body.content)
    if not res["ok"]:
        raise HTTPException(422, {"message": "content rejected", **res})
    backup = None
    if p.exists():
        hist = ctx.data_dir / "content_history"
        hist.mkdir(parents=True, exist_ok=True)
        stamp = ctx.now_fn().strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        backup = hist / _history_name(rel, stamp)
        shutil.copy2(p, backup)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(body.content, encoding="utf-8")
    os.replace(tmp, p)
    ctx.store.audit(actor, "content.save", {"path": rel, "backup": backup.name if backup else None,
                                            "bytes": len(body.content.encode())})
    cmd = ctx.command("reload_content", actor, path=rel)
    return {"saved": rel, "backup": backup.name if backup else None, "command": cmd.name,
            "warnings": res["warnings"]}


# ---- pronunciation lexicon (AIRJ-132): content/lexicon/<name>.yaml as a simple table ---------------- #

LEXICON_NAME = "^[a-z0-9_-]{1,32}$"


def _lexicon_path(ctx: Ctx, name: str) -> Path:
    return ctx.settings.content_dir / "lexicon" / f"{name}.yaml"


@router.get("/lexicon")
def lexicon_get(name: str = Query("ta", pattern=LEXICON_NAME), ctx: Ctx = Depends(get_ctx)):
    """A lexicon as {written: spoken} (entries with SSML options show their `sub` text), plus the lexicon names."""
    p = _lexicon_path(ctx, name)
    data = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    if not isinstance(data, dict):
        data = {}
    entries = {str(k): (v if isinstance(v, str) else str((v or {}).get("sub", ""))) for k, v in data.items()}
    d = ctx.settings.content_dir / "lexicon"
    return {"name": name, "entries": entries, "exists": p.exists(),
            "names": sorted(x.stem for x in d.glob("*.yaml")) if d.exists() else []}


class LexiconBody(BaseModel):
    entries: dict[str, str] = Field(..., max_length=1000)


@router.put("/lexicon")
def lexicon_put(body: LexiconBody, name: str = Query("ta", pattern=LEXICON_NAME), ctx: Ctx = Depends(get_ctx),
                actor: str = Depends(require_admin)):
    """Replace a lexicon. Same safety as content saves: backup in content_history, audit, reload command."""
    clean = {}
    for k, v in body.entries.items():
        k, v = str(k).strip(), str(v).strip()
        if not k or not v:
            continue
        if len(k) > 80 or len(v) > 200 or any(c in k + v for c in "\r\n"):
            raise HTTPException(422, f"entry too long or multi-line: {k[:40]!r}")
        clean[k] = v
    p = _lexicon_path(ctx, name)
    header = (f"# Pronunciation lexicon {name!r}: written form -> how the voice says it. Saved from the admin "
              "console; one entry per line, whole words, longest match wins.\n")
    text = header + yaml.safe_dump(clean, allow_unicode=True, sort_keys=False, width=100_000)
    backup = None
    if p.exists():
        hist = ctx.data_dir / "content_history"
        hist.mkdir(parents=True, exist_ok=True)
        stamp = ctx.now_fn().strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        backup = hist / _history_name(f"lexicon/{name}.yaml", stamp)
        shutil.copy2(p, backup)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)
    ctx.store.audit(actor, "lexicon.save", {"name": name, "entries": len(clean),
                                             "backup": backup.name if backup else None})
    ctx.command("reload_content", actor, path=f"lexicon/{name}.yaml")
    return {"name": name, "entries": clean, "backup": backup.name if backup else None}


@router.get("/content/history")
def content_history(path: str | None = None, ctx: Ctx = Depends(get_ctx)):
    hist = ctx.data_dir / "content_history"
    suffix = None if not path else "__" + path.replace("\\", "/").lstrip("/").replace("/", "__")
    out = []
    if hist.exists():
        for p in sorted(hist.iterdir(), reverse=True):
            if suffix is None or p.name.endswith(suffix):
                out.append({"name": p.name, "size": p.stat().st_size})
    return out[:200]


@router.get("/content/history/{name}")
def content_history_file(name: str, ctx: Ctx = Depends(get_ctx)):
    p = ctx.inside_data_dir(ctx.data_dir / "content_history" / Path(name).name)
    if p is None:
        raise HTTPException(404, "no such backup")
    return {"name": p.name, "content": p.read_text(encoding="utf-8")}


# --------------------------------------------------------------------------- #
# Library + clocks (ENG-061)
# --------------------------------------------------------------------------- #

def _licence_status(expires, today: date) -> str:
    if not expires:
        return "unknown"
    try:
        d = date.fromisoformat(str(expires)[:10])
    except ValueError:
        return "invalid"
    if d < today:
        return "expired"
    return "expiring" if d <= today + timedelta(days=30) else "ok"


@router.get("/library")
def library(ctx: Ctx = Depends(get_ctx)):
    tracks = ctx.store.tracks()
    source = "db"
    if not tracks:
        source = "music_dir"
        try:
            from library import scan_library
            tracks = []
            for t in scan_library(ctx.settings.music_dir):
                d = dataclasses.asdict(t)
                d["path"] = str(t.path)
                tracks.append(d)
        except Exception as e:
            log.warning("library scan failed: %s", e)
            tracks = []
    today = ctx.now_fn().date()
    keep = ("id", "path", "title", "artist", "album", "year", "language", "genre", "mood", "bpm", "energy",
            "popularity", "explicit", "duration_s", "intro_ms", "outro_ms", "lufs", "licence", "licence_expires",
            "facts", "tags", "active")
    out = []
    for t in tracks:
        row = {k: t.get(k) for k in keep if k in t}
        row["path"] = Path(str(row.get("path", ""))).name
        row["licence_status"] = "missing" if not t.get("licence") else _licence_status(t.get("licence_expires"), today)
        row["analysed"] = t.get("bpm") is not None and t.get("duration_s") not in (None, 0, 0.0)
        job = _upload_jobs.get(str(t.get("path")))
        row["analysis_status"] = job if job else ("done" if row["analysed"] else "not analysed")
        out.append(row)
    return {"source": source, "count": len(out), "tracks": out}


# Upload (ENG-061): file -> MUSIC_DIR/uploads/ + sidecar with the operator's metadata/licence ->
# tracks row at once (so it shows up) -> background analysis with orchestrator/ingest.py.
_upload_jobs: dict[str, str] = {}          # track path -> "analysing" | "done" | "failed: ..."


def _txt(v: str, limit: int) -> str:
    """Operator-entered metadata: no markup/control characters, single spaces."""
    text = "".join(" " if ord(ch) < 32 or ch in "<>{}`" else ch for ch in (v or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _safe_name(filename: str) -> tuple[str, str]:
    p = Path((filename or "").replace("\\", "/").rsplit("/", 1)[-1])
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", p.stem).strip("._")[:80] or "upload"
    return stem, p.suffix.lower()


def _analyse_upload(ctx: Ctx, path: Path, allow_unlicensed: bool, track_id: int) -> None:
    """Background job: ingest_file (analysis + sidecar merge + upsert + embedding), embedded cover art,
    and an upload to object storage when STORAGE_BACKEND=s3. Never raises."""
    key = str(path)
    try:
        from ingest import ingest_file
        storage = None
        if (os.environ.get("STORAGE_BACKEND") or "local").strip().lower() == "s3":
            from storage import get_storage
            storage = get_storage()
        rep = ingest_file(path, write=True, store=ctx.store, allow_unlicensed=allow_unlicensed, storage=storage,
                          root=ctx.settings.music_dir)
        if rep["status"] == "error":
            _upload_jobs[key] = "failed: " + "; ".join(rep["issues"])[:200]
        else:
            _upload_jobs[key] = "done"
            from api_art import extract_embedded_art
            extract_embedded_art(path, ctx.data_dir / "art" / f"{track_id}.jpg")
        ctx.store.audit("ingest", "library.analysed", {"track_id": track_id, "status": rep["status"],
                                                       "issues": rep["issues"][:5]})
    except Exception as e:
        log.exception("analysis of upload %s failed", path.name)
        _upload_jobs[key] = f"failed: {type(e).__name__}: {e}"[:200]


@router.post("/library/upload", status_code=201)
async def library_upload(background: BackgroundTasks, file: UploadFile = File(...), title: str = Form(""),
                         artist: str = Form(""), album: str = Form(""), year: str = Form(""),
                         language: str = Form(""), mood: str = Form(""), genre: str = Form(""),
                         licence: str = Form(""), licence_expires: str = Form(""),
                         allow_unlicensed: bool = Form(False), ctx: Ctx = Depends(get_ctx),
                         actor: str = Depends(require_admin)):
    from ingest import AUDIO_EXT
    stem, ext = _safe_name(file.filename)
    if ext not in AUDIO_EXT:
        raise HTTPException(415, f"audio files only ({', '.join(sorted(AUDIO_EXT))})")
    licence_expires = licence_expires.strip()
    if licence_expires:
        try:
            licence_expires = date.fromisoformat(licence_expires).isoformat()
        except ValueError:
            raise HTTPException(422, "licence_expires must be a date (YYYY-MM-DD)")
    year_v = None
    if year.strip():
        if not year.strip().isdigit() or not 1800 <= int(year) <= 2200:
            raise HTTPException(422, "year must be a 4-digit year")
        year_v = int(year)
    d = ctx.settings.music_dir / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    path, n = d / f"{stem}{ext}", 1
    while path.exists() or path.with_suffix(".json").exists():
        n += 1
        path = d / f"{stem}-{n}{ext}"
    limit, size = ctx.settings.library_upload_max_bytes, 0
    tmp = path.with_name(path.name + ".part")
    try:
        with tmp.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"file too large (max {limit // (1024 * 1024)} MB)")
                out.write(chunk)
        if size < 1024:
            raise HTTPException(422, "file is empty")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    meta = {"title": _txt(title, 200) or stem.replace("_", " ").title(), "artist": _txt(artist, 200) or "Unknown",
            "album": _txt(album, 200) or None, "year": year_v, "language": language.strip()[:16] or "en",
            "mood": mood.strip()[:32] or "upbeat", "genre": [g.strip() for g in genre.split(",") if g.strip()][:8] or None,
            "licence": licence.strip()[:200] or None, "licence_expires": licence_expires or None, "facts": [],
            "uploaded_by": actor, "uploaded_at": ctx.now_fn().isoformat(timespec="seconds")}
    meta = {k: v for k, v in meta.items() if v is not None}
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    row = {k: v for k, v in meta.items() if k not in ("uploaded_by", "uploaded_at")}
    tid = ctx.store.upsert_track({**row, "path": str(path), "active": bool(meta.get("licence")) or allow_unlicensed})
    _upload_jobs[str(path)] = "analysing"
    ctx.store.audit(actor, "library.upload", {"track_id": tid, "file": path.name, "bytes": size,
                                              "licence": meta.get("licence"), "licence_expires": meta.get("licence_expires")})
    background.add_task(_analyse_upload, ctx, path, allow_unlicensed, tid)
    return {"id": tid, "file": path.name, "bytes": size, "analysis_status": "analysing",
            "active": bool(meta.get("licence")) or allow_unlicensed,
            "licence_status": "missing" if not meta.get("licence")
            else _licence_status(meta.get("licence_expires"), ctx.now_fn().date())}


@router.get("/clocks")
def clocks(ctx: Ctx = Depends(get_ctx)):
    d = ctx.settings.content_dir / "clocks"
    files = {}
    if d.exists():
        for p in sorted(d.glob("*.y*ml")):
            try:
                files[p.stem] = yaml.safe_load(p.read_text(encoding="utf-8"))
            except yaml.YAMLError as e:
                files[p.stem] = {"error": str(e)}
    out = {"files": files, "active": None, "preview": [], "error": None}
    try:
        from clock.format_clock import FormatClock
        now = ctx.now_fn()
        fc = FormatClock.from_dir(d, now_fn=ctx.now_fn)
        out["active"] = fc.active_clock(now)
        for _ in range(12):
            s = fc.next_slot(now, {"weather_available": True, "has_dedication": False})
            out["preview"].append({"kind": s.kind, "params": getattr(s, "params", {})})
    except ImportError:
        out["error"] = "clock package not available"
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    try:
        from clock.format_clock import DAYPARTS, SLOT_KINDS, WHEN_KEYS
        out["schema"] = {"slot_kinds": sorted(SLOT_KINDS), "when_keys": sorted(WHEN_KEYS), "dayparts": list(DAYPARTS)}
    except ImportError:
        out["schema"] = None
    return out


# Drag-and-drop clock editor (ENG-061): the console edits slots as JSON; the API writes YAML and saves
# it through content_put (registry + FormatClock validation, history backup, audit, reload command).

class ClockEdit(BaseModel):
    name: str | None = Field(None, max_length=120)
    slots: list[dict] = Field(..., min_length=1, max_length=200)


CLOCK_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _flow(v) -> str:
    text = yaml.safe_dump(v, default_flow_style=True, sort_keys=False, allow_unicode=True, width=100_000).strip()
    return text[:-3].rstrip() if text.endswith("\n...") else text       # scalars get a document-end marker


def clock_yaml(existing: str | None, cid: str, body: ClockEdit) -> str:
    """Rebuild a clock file: keeps the leading comment block and any other top-level keys; one
    flow-style mapping per slot (comments inside the slot list are not kept)."""
    data, header = {}, []
    if existing:
        for line in existing.splitlines():
            if line.startswith("#") or (not line.strip() and header):
                header.append(line)
            else:
                break
        try:
            data = yaml.safe_load(existing) or {}
        except yaml.YAMLError:
            data = {}
        if not isinstance(data, dict):
            data = {}
    while header and not header[-1].strip():
        header.pop()
    title = (body.name or data.get("name") or cid).strip()
    lines = header + [f"id: {_flow(str(data.get('id') or cid))}", f"name: {_flow(title)}"]
    extra = {k: v for k, v in data.items() if k not in ("id", "name", "slots", "hour")}
    if extra:
        lines.append(yaml.safe_dump(extra, sort_keys=False, allow_unicode=True).rstrip())
    lines.append("slots:")
    for s in body.slots:
        s = {k: v for k, v in s.items() if v not in (None, "", {}, [])}
        ordered = {"kind": s.pop("kind", None), **{k: v for k, v in s.items() if k != "when"}}
        if s.get("when"):
            ordered["when"] = s["when"]
        lines.append(f"  - {_flow(ordered)}")
    return "\n".join(lines) + "\n"


def _clock_rel(ctx: Ctx, name: str) -> tuple[str, str | None]:
    if not CLOCK_NAME.match(name or "") or name == "schedule":
        raise HTTPException(400, "clock name: lowercase letters, digits, _ and - (schedule.yaml is edited in Content)")
    d = ctx.settings.content_dir / "clocks"
    for ext in (".yaml", ".yml"):
        if (d / f"{name}{ext}").exists():
            return f"clocks/{name}{ext}", (d / f"{name}{ext}").read_text(encoding="utf-8")
    return f"clocks/{name}.yaml", None


@router.post("/clocks/{name}/validate")
def clock_validate(name: str, body: ClockEdit, ctx: Ctx = Depends(get_ctx)):
    rel, existing = _clock_rel(ctx, name)
    text = clock_yaml(existing, name, body)
    return {**validate_content(ctx, rel, text), "path": rel, "yaml": text}


@router.put("/clocks/{name}")
def clock_save(name: str, body: ClockEdit, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    rel, existing = _clock_rel(ctx, name)
    text = clock_yaml(existing, name, body)
    res = content_put(rel, ContentBody(content=text), ctx, actor)
    ctx.store.audit(actor, "clock.save", {"path": rel, "slots": len(body.slots), "new": existing is None})
    return {**res, "yaml": text}


# --------------------------------------------------------------------------- #
# Analytics + usage (ENG-074, ENG-105), audit, privacy (ENG-113)
# --------------------------------------------------------------------------- #

def _listener_series(ctx: Ctx, since: datetime, buckets: int = 48) -> tuple[list, list]:
    from models.db import analytics_samples as a
    with ctx.store.lock, ctx.store.engine.connect() as c:
        rows = c.execute(sa.select(a.c.at, a.c.listeners).where(a.c.at >= since, a.c.mount == "all")
                         .order_by(a.c.at)).all()
    if not rows:
        return [], []
    span = max(1.0, (ctx.now_fn() - since).total_seconds())
    sums = [[0, 0] for _ in range(buckets)]
    for at, n in rows:
        i = min(buckets - 1, max(0, int((at - since).total_seconds() / span * buckets)))
        sums[i][0] += n
        sums[i][1] += 1
    series = [{"at": (since + timedelta(seconds=span * i / buckets)).isoformat(timespec="minutes"),
               "listeners": round(s / k, 1) if k else None} for i, (s, k) in enumerate(sums)]
    return series, rows


def _listeners_by_kind(ctx: Ctx, since: datetime, samples) -> dict:
    """Average audience while songs vs RJ segments were on air (drop-off proxy: Icecast has no
    per-listener sessions, so compare audience size by what was airing)."""
    from models.db import play_log as p
    with ctx.store.lock, ctx.store.engine.connect() as c:
        plays = c.execute(sa.select(p.c.aired_at, p.c.kind).where(p.c.aired_at >= since - timedelta(hours=1))
                          .order_by(p.c.aired_at)).all()
    if not plays or not samples:
        return {}
    starts = [r.aired_at for r in plays]
    agg: dict[str, list] = {}
    for at, n in samples:
        i = bisect.bisect_right(starts, at) - 1
        if i >= 0:
            a = agg.setdefault(plays[i].kind, [0, 0])
            a[0] += n
            a[1] += 1
    return {k: round(s / c, 2) for k, (s, c) in agg.items() if c}


@router.get("/analytics")
def analytics(hours: float = Query(24, gt=0, le=24 * 90), ctx: Ctx = Depends(get_ctx)):
    store = ctx.store
    since = ctx.now_fn() - timedelta(hours=hours)
    stats = store.listener_stats(hours=hours, mount="all")
    series, samples = _listener_series(ctx, since)
    from models.db import play_log as p
    with store.lock, store.engine.connect() as c:
        plays = {k: n for k, n in c.execute(sa.select(p.c.kind, sa.func.count()).where(p.c.aired_at >= since)
                                            .group_by(p.c.kind))}
    return {
        "hours": hours, "listeners": stats, "listener_series": series,
        # each sample stands for ANALYTICS_INTERVAL_S of listening by every connected listener
        "listener_hours": round(sum(n for _, n in samples) * ctx.settings.analytics_interval_s / 3600, 2),
        "avg_listeners_by_kind": _listeners_by_kind(ctx, since, samples),
        "plays_by_kind": plays, "requests": store.request_stats(hours=hours),
        "usage": store.usage_summary(hours), "last_poll": ctx.last_poll,
        "sessions": _listen_sessions(store, since),
    }


def _listen_sessions(store, since: datetime) -> dict | None:
    """Per-session listening from the player beacons (ENG-074): average session, total listening
    time, skip rate, sessions by client. None when the Store predates listen_sessions."""
    if not hasattr(store, "listen_stats"):
        return None
    try:
        # until: a second ahead, because Store timestamps are whole seconds and `until` is exclusive
        # (a session that started this second would otherwise be left out)
        return store.listen_stats(since=since, until=datetime.now() + timedelta(seconds=1), limit=20)
    except Exception as e:                  # table missing on an un-migrated database
        log.warning("listen_stats unavailable: %s", e)
        return None


@router.get("/usage")
def usage(hours: float = Query(24, gt=0, le=24 * 90), ctx: Ctx = Depends(get_ctx)):
    return ctx.store.usage_summary(hours)


@router.get("/audit")
def audit(limit: int = Query(100, ge=1, le=1000), ctx: Ctx = Depends(get_ctx)):
    return ctx.store.audit_log(limit)


@router.get("/consents")
def consents(ctx: Ctx = Depends(get_ctx)):
    return ctx.store.consents()


def consent_audio_dir(ctx: Ctx) -> Path:
    """Recorded spoken consent (realtime calls): CONSENT_AUDIO_DIR, else DATA_DIR/consent_audio."""
    env = os.environ.get("CONSENT_AUDIO_DIR")
    return Path(env) if env else ctx.data_dir / "consent_audio"


def purge(ctx: Ctx, days: float, actor: str = "system") -> dict:
    """Retention purge (ENG-113): listener requests + voice notes + consent records and consent audio
    (Store.purge_listener_data), then orphaned voice-note files. Used by the daily job and the console."""
    rows = ctx.store.purge_listener_data(days, consent_audio_dir=consent_audio_dir(ctx))
    breakdown = dict(getattr(ctx.store, "last_purge", None) or {})
    files = 0
    vn = ctx.data_dir / "voice_notes"
    if vn.exists():                       # orphaned voice notes (upload whose row never got created)
        cutoff = time.time() - days * 86400
        for f in vn.iterdir():
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
                files += 1
    if actor != "system":
        ctx.store.audit(actor, "privacy.purge.manual", {"older_than_days": days, "rows": rows, "files": files,
                                                         "breakdown": breakdown})
    return {"older_than_days": days, "rows_deleted": rows, "orphan_files_deleted": files, "last_purge": breakdown}


@router.post("/privacy/purge")
def privacy_purge(body: Purge | None = Body(None), ctx: Ctx = Depends(get_ctx),
                  actor: str = Depends(require_admin)):
    days = body.older_than_days if body and body.older_than_days is not None else ctx.settings.purge_days
    return purge(ctx, days, actor)
