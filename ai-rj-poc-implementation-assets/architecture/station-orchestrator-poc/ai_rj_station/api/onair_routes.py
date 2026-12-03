"""On-air control for the select flow, and the AI RJ script per program.

/api/admin/onair/*   (permission onair.control: admins, operators and the `rj` role)
  GET    state                    flow state (talking / song / waiting / preparing_talk), rj_talking, the
                                  program on air, the play queue, whether this user may control it
  GET    songs?q=&folder=         the song library (active tracks) and its mood folders
  POST   queue {track_id, next_up}            pick a song (end of the queue, or next)
  DELETE queue/{id}                           take a song out of the queue
  POST   queue/{id}/move {direction: -1|1}    reorder
  POST   talk                     "AI RJ talk now": a talk airs after the current item
  POST   skip                     skip the item on air
  POST   scan                     import MUSIC_DIR into the library (library.manage)

An `rj` account controls only while a program it is assigned to (programs.rj_user_id) is on air;
admin roles always can.

/api/admin/programs/{id}/script and /api/admin/scripts/default  (content.view / content.edit)
  GET / PUT / DELETE              the talk script: guidance for the AI writer, tone, language style
  POST .../script/preview         write a talk from (unsaved) guidance; with voice=true also render it
                                  with TTS and return a URL to listen to it
The orchestrator reads the script each time it renders a talk, so a saved change applies to the next talk."""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import auth
from admin_routes import get_ctx, require_admin
from api_state import Ctx
from tts.prosody import EMOTIONS   # emotion presets (orchestrator/tts/prosody.py)

log = logging.getLogger("api.onair")

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

LANGUAGE_STYLES = ("tamil", "english", "tanglish")


def _repo(ctx: Ctx):
    from programs.onair import OnAirRepo
    return OnAirRepo.from_store(ctx.store)


def _program_now(ctx: Ctx):
    """(program on air per the schedule, its DB dict) - the fallback program counts as "no program"."""
    import admin_programs as ap
    reg = ap._registry(ctx)
    prog = reg.active_program(ap._station_now(ctx))
    if prog is None or prog.id == reg.station.get("default_program"):
        return prog, None
    return prog, ap.ensure_programs_in_db(ctx).get(prog.id)


def _slot(prog, now: dt.datetime) -> tuple[str | None, str | None]:
    """Start / end (HH:MM) of the program's window that is on air at `now`."""
    for w in getattr(prog, "schedule", []) or []:
        if w.contains(now):
            return f"{w.start:%H:%M}", f"{w.end:%H:%M}"
    return None, None


def _may_control(ctx: Ctx, p: auth.Principal) -> tuple[bool, str]:
    if p.role != "rj":
        return True, ""
    prog, row = _program_now(ctx)
    if row is not None and row.get("rj_user_id") == p.id:
        return True, ""
    name = prog.name if prog is not None else "no program"
    return False, f"Only the RJ assigned to the program on air ({name}) can control it right now."


def _require_control(request: Request, ctx: Ctx = Depends(get_ctx)) -> auth.Principal:
    p = auth.current_principal(request)
    ok, why = _may_control(ctx, p)
    if not ok:
        raise HTTPException(403, {"message": why, "code": "not_your_program"})
    return p


# --------------------------------------------------------------------------- #
# On-air state and control
# --------------------------------------------------------------------------- #

@router.get("/onair/state")
def onair_state(request: Request, ctx: Ctx = Depends(get_ctx)):
    import admin_programs as ap
    now = ap._station_now(ctx)
    repo = _repo(ctx)
    st = repo.get_state()
    prog, row = _program_now(ctx)
    p = auth.current_principal(request)
    may, why = _may_control(ctx, p)
    stale = True
    if st.get("state_updated_at"):
        try:
            stale = (dt.datetime.now() - dt.datetime.fromisoformat(st["state_updated_at"])).total_seconds() > 90
        except ValueError:
            pass
    return {
        "flow": st.get("flow") or os.environ.get("MUSIC_SOURCE", "library"),
        "state": st.get("state", "unknown"), "rj_talking": bool(st.get("rj_talking")),
        "now": st.get("now"), "talk_ready": st.get("talk_ready"), "talk_rendering": st.get("talk_rendering"),
        "force_talk": st.get("force_talk"), "safe_mode": st.get("safe_mode"), "mute_rj": st.get("mute_rj"),
        "orchestrator_stale": stale, "updated": st.get("at"),
        "program": ({"id": prog.id, "name": prog.name, "host": prog.host, "rj_user_id": (row or {}).get("rj_user_id"),
                     "music_folder": (row or {}).get("music_folder") or None,
                     "talk_every_n_songs": (row or {}).get("talk_every_n_songs"), "start": _slot(prog, now)[0],
                     "end": _slot(prog, now)[1]} if row is not None else None),
        "songs_since_talk": st.get("songs_since_talk"), "talk_every": st.get("talk_every"),
        "phase": st.get("phase"), "signal": st.get("signal"), "live_rj_talking": st.get("live_rj_talking"),
        "signal_source": st.get("signal_source"), "sync": st.get("sync"), "last_song": st.get("last_song"),
        "listener_source": listener_source(repo), "takeover": takeover_view(repo),
        "queue": repo.queue(), "can_control": may, "why_not": why or None,
        "me": {"id": p.id, "role": p.role, "name": p.name},
    }


SOURCES = ("live", "onair")


def listener_source(repo) -> str:
    """What the listener page and RJ consoles show as "now playing" in mirror flow (setting
    `listener_source`): "live" = the live station's stream (its RJ is on air), "onair" = our own on-air item
    (switched by an admin / the program's RJ when the live RJ is not available). Default "live"."""
    v = repo.get_setting("listener_source", "live")
    return v if v in SOURCES else "live"


class SourceIn(BaseModel):
    source: str = Field(..., pattern="^(live|onair)$")


@router.post("/onair/source")
async def onair_source(body: SourceIn, ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    _repo(ctx).set_setting("listener_source", body.source, actor=p.actor)
    ctx.store.audit(p.actor, "onair.source", {"source": body.source})
    ctx.command("takeover", p.actor, action="manual", source=body.source)   # overrides automation for the slot
    applied = True
    try:                                   # switch the audio now; the orchestrator re-applies it anyway
        await ctx.liquidsoap("relay", body.source == "live")
    except Exception as e:
        log.info("relay switch deferred to the orchestrator: %s", e)
        applied = False
    return {"listener_source": body.source, "audio_switched": applied}


def takeover_view(repo) -> dict:
    """The orchestrator's takeover state (settings takeover_state, AIRJ-127) for the console banner."""
    st = repo.get_setting("takeover_state") or {}
    if not isinstance(st, dict):
        st = {}
    from takeover import AI_STATES, REASONS
    active = st.get("state") in AI_STATES
    return {"state": st.get("state") or "HUMAN_LIVE", "active": active, "reason": st.get("reason"),
            "reason_text": REASONS.get(st.get("reason") or "", st.get("reason")) if active else None,
            "since": st.get("started_at") if active else None, "until": st.get("slot_end"),
            "auto": st.get("auto", True), "keep_ai": bool(st.get("keep_ai")), "manual": st.get("manual_source"),
            "program": st.get("program"), "suspect": st.get("state") == "SUSPECT"}


class TakeoverIn(BaseModel):
    action: str = Field(..., pattern="^(emergency|handback|keep)$")


@router.post("/onair/takeover")
def onair_takeover(body: TakeoverIn, ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    """Console actions on the AI-RJ takeover: emergency (hand over to AI now), handback (hand back to the RJ now),
    keep (keep the AI until the program ends). Applied by the orchestrator on its next tick."""
    cmd = ctx.command("takeover", p.actor, action=body.action)
    ctx.store.audit(p.actor, f"takeover.request.{body.action}", {})
    return {"action": body.action, "command": cmd.name}


@router.get("/onair/songs")
def onair_songs(q: str = Query("", max_length=100), folder: str | None = Query(None, max_length=64),
                limit: int = Query(500, ge=1, le=2000), ctx: Ctx = Depends(get_ctx)):
    repo = _repo(ctx)
    return {"folders": repo.folders(), "songs": repo.songs(q, folder, limit)}


class QueueIn(BaseModel):
    track_id: int
    next_up: bool = False


@router.post("/onair/queue", status_code=201)
def onair_queue_add(body: QueueIn, ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    prog, _row = _program_now(ctx)
    try:
        item = _repo(ctx).add(body.track_id, program_slug=prog.id if prog else None, actor=p.actor,
                              next_up=body.next_up)
    except KeyError:
        raise HTTPException(404, "unknown or inactive song")
    ctx.store.audit(p.actor, "onair.queue", {"track_id": body.track_id, "title": item["title"], "next_up": body.next_up})
    return item


@router.delete("/onair/queue/{qid}")
def onair_queue_remove(qid: int, ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    if not _repo(ctx).remove(qid, p.actor):
        raise HTTPException(404, "not in the queue (already playing or played)")
    ctx.store.audit(p.actor, "onair.unqueue", {"queue_id": qid})
    return {"removed": qid}


class MoveIn(BaseModel):
    direction: int = Field(..., ge=-1, le=1)


@router.post("/onair/queue/{qid}/move")
def onair_queue_move(qid: int, body: MoveIn, ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    if body.direction == 0 or not _repo(ctx).move(qid, body.direction):
        raise HTTPException(409, "cannot move that song")
    return {"moved": qid}


@router.post("/onair/talk")
def onair_talk(ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    cmd = ctx.command("talk_now", p.actor)
    ctx.store.audit(p.actor, "onair.talk", {})
    return {"command": cmd.name, "note": "The AI RJ talks after the item on air (skip it to talk now)."}


@router.post("/onair/skip")
def onair_skip(ctx: Ctx = Depends(get_ctx), p: auth.Principal = Depends(_require_control)):
    cmd = ctx.command("skip", p.actor)
    ctx.store.audit(p.actor, "onair.skip", {})
    return {"command": cmd.name}


@router.post("/onair/scan")
def onair_scan(ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    from library_scan import scan
    music_dir = Path(os.environ.get("MUSIC_DIR") or (ctx.data_dir / "music"))
    if not music_dir.exists():
        raise HTTPException(409, f"music folder {music_dir} does not exist (set MUSIC_HOST_DIR in .env)")
    report = scan(music_dir, ctx.store.engine, path_prefix=os.environ.get("MUSIC_PATH_PREFIX") or None)
    ctx.store.audit(actor, "library.scan", {k: report[k] for k in ("found", "added", "updated", "deactivated")})
    return report


# --------------------------------------------------------------------------- #
# Talk scripts
# --------------------------------------------------------------------------- #

KIND_QUERY = Query("intro", pattern="^(intro|link|outro)$")
SEGMENT_KIND = {"intro": "program_intro", "link": "program_link", "outro": "program_outro"}


class ScriptIn(BaseModel):
    guidance: str = Field(..., min_length=10, max_length=24000)   # a link script may hold a talk per song break
    tone: str = Field("warm, friendly", max_length=64)
    language_style: str = Field("tamil", pattern="^(tamil|english|tanglish)$")
    emotion: str = Field("warm", pattern="^(" + "|".join(EMOTIONS) + ")$")
    enabled: bool = True
    read_as_written: bool = False           # read the script word for word (no AI writer needed)


class PreviewIn(ScriptIn):
    voice: bool = False                     # also render the audio (slower: LLM + TTS)
    voice_id: str | None = Field(None, max_length=64)   # render in this voice instead of the program's (AIRJ-132)
    part: int | None = Field(None, ge=1, le=50)          # link script with several talks ("---"): preview this one


def _ai_writer_name() -> str:
    """'anthropic' when an AI writer is configured, else 'template' (scripts are then only read word for word
    or replaced by the generic template line)."""
    if os.environ.get("LLM", "auto") in ("auto", "anthropic") and os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    return os.environ.get("LLM", "auto") if os.environ.get("LLM", "auto") not in ("auto", "anthropic") else "template"


def _script_out(ctx: Ctx, d: dict) -> dict:
    from programs.onair import EMOTIONS, TALK_KINDS, VARIABLES
    return {**d, "variables": list(VARIABLES) + ["live_title"], "talk_seconds": d.get("seconds"),
            "ai_writer": _ai_writer_name(),
            "language_styles": list(LANGUAGE_STYLES), "emotions": list(EMOTIONS), "kinds": list(TALK_KINDS)}


def _known_program(ctx: Ctx, prog_id: str, request: Request | None = None) -> dict:
    """The program's DB dict; 404 when unknown, 403 when an RJ asks for a program not assigned to them."""
    import admin_programs as ap
    row = ap.ensure_programs_in_db(ctx).get(prog_id)
    if row is None:
        raise HTTPException(404, f"unknown program {prog_id!r}")
    if request is not None:
        p = auth.current_principal(request)
        if p.role == "rj" and row.get("rj_user_id") != p.id:
            raise HTTPException(403, {"message": "You can only edit the scripts of the programs assigned to you.",
                                      "code": "not_your_program"})
    return row


@router.get("/programs/{prog_id}/script")
def get_script(prog_id: str, request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx)):
    _known_program(ctx, prog_id, request)
    return _script_out(ctx, _repo(ctx).get_script(prog_id, kind))


@router.put("/programs/{prog_id}/script")
def put_script(prog_id: str, body: ScriptIn, request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx),
               actor: str = Depends(require_admin)):
    _known_program(ctx, prog_id, request)
    out = _repo(ctx).set_script(prog_id, guidance=body.guidance.strip(), tone=body.tone.strip(),
                                language_style=body.language_style, emotion=body.emotion, enabled=body.enabled,
                                kind=kind, read_as_written=body.read_as_written, actor=actor)
    ctx.store.audit(actor, "script.save", {"program": prog_id, "kind": kind, "chars": len(body.guidance),
                                           "read_as_written": body.read_as_written})
    return _script_out(ctx, out)


@router.delete("/programs/{prog_id}/script")
def reset_script(prog_id: str, request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx),
                 actor: str = Depends(require_admin)):
    _known_program(ctx, prog_id, request)
    out = _repo(ctx).reset_script(prog_id, actor, kind)
    ctx.store.audit(actor, "script.reset", {"program": prog_id, "kind": kind})
    return _script_out(ctx, out)


def _me_id(request: Request) -> int:
    p = auth.current_principal(request)
    if p.id is None:
        raise HTTPException(409, "sign in with a named account to keep your own default scripts")
    return p.id


@router.get("/scripts/my-default")
def get_my_default(request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx)):
    """The signed-in user's own default script (used by the programs assigned to them that have no script)."""
    d = _repo(ctx).get_rj_default(_me_id(request), kind)
    return {"kind": kind, "set": d is not None, **(d or {})}


@router.put("/scripts/my-default")
def put_my_default(body: ScriptIn, request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx),
                   actor: str = Depends(require_admin)):
    """Save my default script: applies to every program assigned to me that has no script of its own
    (other RJs' programs are not affected)."""
    uid = _me_id(request)
    d = _repo(ctx).set_rj_default(uid, guidance=body.guidance.strip(), read_as_written=body.read_as_written,
                                  kind=kind, actor=actor)
    ctx.store.audit(actor, "script.my_default", {"kind": kind, "chars": len(body.guidance)})
    return {"kind": kind, "set": True, **d}


@router.delete("/scripts/my-default")
def delete_my_default(request: Request, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx),
                      actor: str = Depends(require_admin)):
    _repo(ctx).clear_rj_default(_me_id(request), kind)
    ctx.store.audit(actor, "script.my_default_clear", {"kind": kind})
    return {"kind": kind, "set": False}


@router.get("/scripts/default")
def get_default_script(kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx)):
    return _script_out(ctx, _repo(ctx).get_script(None, kind))


@router.put("/scripts/default")
def put_default_script(body: ScriptIn, kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx),
                       actor: str = Depends(require_admin)):
    out = _repo(ctx).set_script(None, guidance=body.guidance.strip(), tone=body.tone.strip(),
                                language_style=body.language_style, emotion=body.emotion, enabled=body.enabled,
                                kind=kind, read_as_written=body.read_as_written, actor=actor)
    ctx.store.audit(actor, "script.save", {"program": None, "kind": kind, "chars": len(body.guidance)})
    return _script_out(ctx, out)


@router.delete("/scripts/default")
def delete_default_script(kind: str = KIND_QUERY, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    """Remove the station default script of `kind`: programs without their own script use the built-in text."""
    _repo(ctx).reset_default_script(kind)
    ctx.store.audit(actor, "script.default_clear", {"kind": kind})
    return _script_out(ctx, _repo(ctx).get_script(None, kind))


class GenerateIn(BaseModel):
    brief: str = Field("", max_length=600)          # the producer's idea; empty = the program description
    tone: str = Field("warm, friendly", max_length=64)
    language_style: str = Field("tamil", pattern="^(tamil|english|tanglish)$")
    emotion: str = Field("warm", pattern="^(" + "|".join(EMOTIONS) + ")$")
    read_as_written: bool = True                    # True: a spoken script; False: guidance for the AI writer
    length: str = Field("medium", pattern="^(short|medium|long)$")
    seed: int | None = None


@router.post("/programs/{prog_id}/script/generate")
def generate_script_draft(prog_id: str, body: GenerateIn, request: Request, kind: str = KIND_QUERY,
                          ctx: Ctx = Depends(get_ctx)):
    """Draft a script (or AI guidance) from a short idea. Nothing is saved. Offline phrase banks always work;
    when an AI writer is configured, a word-for-word draft is written by it instead (falls back to the banks)."""
    from programs import script_gen
    row = _known_program(ctx, prog_id, request)
    topic = body.brief.strip() or (row.get("description") or "")
    guidance = script_gen.draft_guidance(kind, topic=topic, tone=body.tone, emotion=body.emotion,
                                         language_style=body.language_style, length=body.length)
    about, avoid = script_gen.split_brief(topic)
    meta = {"language_style": body.language_style, "length": body.length, "topic": about, "avoid": avoid}
    if not body.read_as_written:
        return {"text": guidance, "source": "offline writer", "mode": "guidance", **meta}
    text = script_gen.draft_script(kind, topic=topic, language_style=body.language_style, emotion=body.emotion,
                                   length=body.length, seed=body.seed)
    source = "offline writer"
    if _ai_writer_name() != "template":
        try:
            r = preview_script(prog_id, PreviewIn(guidance=guidance, tone=body.tone or "warm, friendly",
                                                  language_style=body.language_style, emotion=body.emotion),
                               request, kind, ctx)
            if r.get("text") and r.get("llm") not in (None, "template", "template-fallback"):
                text, source = f"[{body.emotion}] {r['text']}", f"AI ({r['llm']})"
        except Exception as e:                       # the offline draft is still a good draft
            log.warning("AI script draft failed, using the offline writer: %s", e)
    return {"text": text, "source": source, "mode": "script", **meta}


class ShowGenerateIn(GenerateIn):
    talk_every: int = Field(1, ge=1, le=6)          # an AI RJ talk after every N songs


def _slot_minutes(program) -> float:
    """Length of the program's (first) schedule window in minutes; 60 when it has none."""
    import datetime as _dt
    for w in getattr(program, "schedule", None) or []:
        a = _dt.datetime.combine(_dt.date.today(), w.start)
        b = _dt.datetime.combine(_dt.date.today(), w.end)
        if b <= a:
            b += _dt.timedelta(days=1)
        return (b - a).total_seconds() / 60.0
    return 60.0


@router.post("/programs/{prog_id}/script/generate-show")
def generate_show(prog_id: str, body: ShowGenerateIn, request: Request, ctx: Ctx = Depends(get_ctx)):
    """Draft the whole program word for word: the intro, one talk after every song break (each about a minute,
    carrying the topic on and naming the song that just played) and a thank-you outro. Nothing is saved.
    The number of talks follows the program's slot length (songs of ~4.5 min + the talk)."""
    import admin_programs as ap
    from programs import script_gen
    row = _known_program(ctx, prog_id, request)
    program = ap._registry(ctx).program(prog_id)
    minutes = _slot_minutes(program)
    talk_s = script_gen.TALK_SECONDS_BY_LENGTH.get(body.length, 60)
    count = script_gen.talks_for_slot(minutes, talk_s=talk_s, every=body.talk_every)
    topic = body.brief.strip() or (row.get("description") or "")
    show = script_gen.draft_show(topic=topic, language_style=body.language_style, emotion=body.emotion,
                                 length=body.length, count=count, seed=body.seed)
    about, avoid = script_gen.split_brief(topic)
    return {**show, "count": count, "slot_minutes": round(minutes), "talk_seconds": talk_s,
            "talk_every": body.talk_every, "source": "offline writer", "language_style": body.language_style,
            "length": body.length, "topic": about, "avoid": avoid}


class ShowIn(BaseModel):
    intro: str = Field(..., min_length=10, max_length=4000)
    links: list[str] = Field(..., min_length=1, max_length=40)
    outro: str = Field(..., min_length=10, max_length=4000)
    tone: str = Field("warm, friendly", max_length=64)
    language_style: str = Field("tamil", pattern="^(tamil|english|tanglish)$")
    emotion: str = Field("warm", pattern="^(" + "|".join(EMOTIONS) + ")$")
    talk_every: int = Field(1, ge=1, le=6)


@router.put("/programs/{prog_id}/script/show")
def save_show(prog_id: str, body: ShowIn, request: Request, ctx: Ctx = Depends(get_ctx),
              actor: str = Depends(require_admin)):
    """Save the whole program as this program's own scripts (read word for word): intro, the talks after songs
    (in order, one per song break) and the outro; and make the AI RJ talk after every `talk_every` songs.
    They stay the program's default until changed."""
    import admin_programs as ap
    from programs import script_gen
    _known_program(ctx, prog_id, request)
    links = [x.strip() for x in body.links if x and x.strip()]
    if not links or any(len(x) < 10 or len(x) > 4000 for x in links):
        raise HTTPException(422, "every talk needs 10-4000 characters")
    repo = _repo(ctx)
    common = {"tone": body.tone.strip(), "language_style": body.language_style, "emotion": body.emotion,
              "enabled": True, "read_as_written": True, "actor": actor}
    repo.set_script(prog_id, guidance=body.intro.strip(), kind="intro", **common)
    repo.set_script(prog_id, guidance=script_gen.join_parts(links), kind="link", **common)
    repo.set_script(prog_id, guidance=body.outro.strip(), kind="outro", **common)
    every_saved = False
    try:                                              # programs from the DB; a programs.yaml-only program keeps its own
        ap._repo(ctx).update(prog_id, {"talk_every_n_songs": body.talk_every}, actor)
        every_saved = True
    except Exception as e:
        log.warning("could not set talk_every_n_songs for %s: %s", prog_id, e)
    ctx.store.audit(actor, "script.show_save", {"program": prog_id, "talks": len(links), "talk_every": body.talk_every})
    ctx.command("reload_content", actor)
    return {"saved": ["intro", "link", "outro"], "talks": len(links), "talk_every": body.talk_every,
            "talk_every_saved": every_saved}


_renderer_lock = threading.Lock()
_renderer_cache: dict[str, object] = {}


def _renderer(ctx: Ctx, registry):
    """A station Renderer (LLM + TTS + guardrails) in the API process, for previews."""
    key = str(ctx.settings.content_dir)
    with _renderer_lock:
        r = _renderer_cache.get(key)
        if r is not None:
            r.registry = registry
            return r
        from llm.factory import make_script_llm
        from station import Config, Guard, Renderer
        cfg = Config.from_env()
        cfg.data_dir = ctx.data_dir
        cfg.content_dir = ctx.settings.content_dir
        for d in ("rendered", "cache", "tmp"):
            (cfg.data_dir / d).mkdir(parents=True, exist_ok=True)
        router_ = None
        try:
            from tts.router import make_router
            router_ = make_router(cfg.tts if cfg.tts != "auto" else "auto", fallback_dir=cfg.data_dir / "fallback",
                                  consent_validator=registry.consent_valid)
        except Exception as e:
            log.warning("TTS router unavailable for previews (%s)", e)
        r = Renderer(cfg, make_script_llm(cfg.llm, cfg.language, registry), registry, router_, Guard(cfg.content_dir))
        _renderer_cache[key] = r
        return r


@router.post("/programs/{prog_id}/script/preview")
def preview_script(prog_id: str, body: PreviewIn, request: Request, kind: str = KIND_QUERY,
                   ctx: Ctx = Depends(get_ctx)):
    """Write (and optionally voice) one talk from the given guidance without saving anything."""
    import admin_programs as ap
    import rj_poc as rj
    from context import builder
    from programs.onair import TALK_SECONDS_BY_KIND, render_guidance, spoken_text
    from segments.spoken import budget
    _known_program(ctx, prog_id, request)
    reg = ap._registry(ctx)
    program = reg.program(prog_id)
    now = ap._station_now(ctx)
    host = reg.persona_for(program).name
    seg_kind = SEGMENT_KIND[kind]
    sample = (_repo(ctx).songs(folder=getattr(program, "music_folder", None), limit=1)
              or _repo(ctx).songs(limit=1) or [{}])[0]          # a real song, so a link preview can name one
    values = {"program_name": program.name, "rj_name": program.host or host, "time": now.strftime("%I:%M %p").lstrip("0"),
              "day": now.strftime("%A"), "station_name": reg.station_name, "mood": sample.get("folder") or "",
              "song_title": sample.get("title") or "", "artist": sample.get("artist") or "", "live_title": ""}
    extra = {"script_guidance": render_guidance(body.guidance, values), "tone": body.tone,
             "language_style": body.language_style, "emotion": body.emotion}
    prev = None
    if seg_kind == "program_link" and sample.get("title"):
        prev = rj.Track(title=sample["title"], artist=sample.get("artist") or "", path=Path("song"), intro_ms=0)
    tctx = builder.build(seg_kind, air_at=now, station=reg.station, program=program, persona_name=host,
                         prev_track=prev, extra=extra)
    tctx["program"] = {**(tctx.get("program") or {}), "id": program.id, "name": program.name}
    if body.voice_id:
        if body.voice_id not in reg.voices:
            raise HTTPException(422, f"unknown voice {body.voice_id!r}")
        tctx["voice_override"] = body.voice_id
    renderer = _renderer(ctx, reg)
    if body.read_as_written:                  # word for word: no AI writer, the text is what airs
        from programs.script_gen import split_parts
        parts = split_parts(body.guidance) if kind == "link" else []
        source_text = parts[min(len(parts), body.part or 1) - 1] if len(parts) > 1 else body.guidance
        text = spoken_text(source_text, values)
        try:
            if not body.voice:
                voice = renderer.voice(tctx)
                return {"text": text, "llm": "read as written", "words": rj.wc(text),
                        "estimated_s": round(rj.wc(text) / max(0.1, voice.wps), 1), "guidance_used": text}
            path, seconds, rep = renderer.spoken(seg_kind, tctx, verbatim=text, bed=seg_kind != "program_link")
        except ValueError as e:               # verbatim text rejected by the safety checks
            raise HTTPException(422, f"the script was rejected: {e}")
        except Exception as e:
            log.exception("script preview failed")
            raise HTTPException(502, f"preview failed: {type(e).__name__}: {e}")
        return {"text": text, "llm": "read as written", "seconds": round(float(seconds), 1),
                "tts_engine": rep.get("tts_engine"), "guidance_used": text,
                "audio_url": f"/api/admin/scripts/preview-audio/{Path(path).name}"}
    try:
        if not body.voice:
            voice = renderer.voice(tctx)
            words = budget(sum(TALK_SECONDS_BY_KIND[kind]) / 2, voice.wps)
            script, source = rj.generate_script(renderer.llm, tctx, words, log=log.debug, **renderer._checks())
            return {"text": script["text"], "llm": source, "words": rj.wc(script["text"]),
                    "estimated_s": round(rj.wc(script["text"]) / max(0.1, voice.wps), 1), "guidance_used": extra["script_guidance"]}
        path, seconds, rep = renderer.spoken(seg_kind, tctx, bed=seg_kind != "program_link")
    except Exception as e:
        log.exception("script preview failed")
        raise HTTPException(502, f"preview failed: {type(e).__name__}: {e}")
    return {"text": rep.get("script"), "llm": rep.get("llm"), "seconds": round(float(seconds), 1),
            "tts_engine": rep.get("tts_engine"), "guidance_used": extra["script_guidance"], "voice_id": body.voice_id,
            "audio_url": f"/api/admin/scripts/preview-audio/{Path(path).name}"}


@router.get("/scripts/preview-audio/{name}")
def preview_audio(name: str, ctx: Ctx = Depends(get_ctx)):
    p = ctx.inside_data_dir(ctx.data_dir / "rendered" / Path(name).name)
    if p is None or not p.exists():
        raise HTTPException(404, "no such preview")
    return FileResponse(p, media_type="audio/flac" if p.suffix == ".flac" else "audio/mpeg")


# --------------------------------------------------------------------------- #
# AI RJ list, songs list, program scripts overview
# --------------------------------------------------------------------------- #

def _read_yaml(path: Path) -> dict:
    import yaml
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


@router.get("/airjs")
def airjs(ctx: Ctx = Depends(get_ctx)):
    """The AI RJs (personas): name, gender, tone, languages, the voices their programs use, and the programs."""
    import admin_programs as ap
    reg = ap._registry(ctx)
    voices = _read_yaml(ctx.settings.content_dir / "voices.yaml").get("voices") or {}
    fallback = reg.station.get("default_program")
    sarvam_ready = bool(os.environ.get("SARVAM_API_KEY") or os.environ.get("SARVAM_API_KEY_FILE"))
    all_voices = [{"id": vid, "voice": (v or {}).get("voice"), "language": (v or {}).get("language"),
                   "gender": (v or {}).get("gender") or "", "provider": (v or {}).get("provider"),
                   "ready": (v or {}).get("provider") != "sarvam" or sarvam_ready}
                  for vid, v in sorted(voices.items()) if isinstance(v, dict)]
    out = []
    for pid, persona in sorted(reg.personas.items()):
        raw = _read_yaml(ctx.settings.content_dir / "personas" / f"{pid}.yaml")
        progs = [p for p in reg.programs if p.persona == pid and p.enabled]
        used_voices = sorted({p.voice for p in progs})
        out.append({
            "id": pid, "name": persona.name, "gender": raw.get("gender") or "", "tagline": raw.get("tagline") or "",
            "tone": raw.get("tone") or "", "languages": raw.get("languages") or [],
            "voices": [{"id": v, "voice": (voices.get(v) or {}).get("voice"), "language": (voices.get(v) or {}).get("language"),
                        "gender": (voices.get(v) or {}).get("gender") or "", "provider": (voices.get(v) or {}).get("provider")}
                       for v in used_voices],
            "programs": [{"id": p.id, "name": p.name, "host": p.host, "fallback": p.id == fallback, "voice": p.voice,
                          "slots": [{"days": sorted(w.days, key=ap.DAYS.index), "start": f"{w.start:%H:%M}",
                                     "end": f"{w.end:%H:%M}"} for w in p.schedule]} for p in progs],
        })
    return {"airjs": out, "voices": all_voices}


@router.get("/songs")
def songs_list(q: str = Query("", max_length=100), folder: str | None = Query(None, max_length=64),
               ctx: Ctx = Depends(get_ctx)):
    import admin_programs as ap
    repo = _repo(ctx)
    by_folder: dict[str, list[str]] = {}
    for d in ap.ensure_programs_in_db(ctx).load_dicts():
        if d.get("enabled", True) is not False and d.get("music_folder"):
            by_folder.setdefault(d["music_folder"], []).append(d.get("name") or d["id"])
    in_lists = _playlists_by_track(ctx)
    default_folder = repo.get_setting("default_music_folder")
    songs = repo.songs(q, folder, 5000)
    uploaders = _uploader_names(ctx)
    for s_ in songs:
        m = re.search(r"/music_uploads/u(\d+|admin)/", s_["path"] or "")
        if m:
            s_["source"] = "uploaded"
            s_["added_by"] = uploaders.get(m.group(1), "admin" if m.group(1) == "admin" else f"user {m.group(1)}")
        else:
            s_["source"], s_["added_by"] = "default", "station folder"
        used = [f"{n} (folder)" for n in by_folder.get(s_["folder"], [])]
        used += [f"{n} (playlist)" for n in in_lists.get(s_["id"], [])]
        if not by_folder.get(s_["folder"]) and (not default_folder or default_folder == s_["folder"]):
            used.append("default pool")
        s_["used_in"] = used
    return {"folders": repo.folders(), "songs": songs, "default_music_folder": default_folder,
            "music_dir": os.environ.get("MUSIC_DIR") or str(ctx.data_dir / "music")}


def _uploader_names(ctx: Ctx) -> dict[str, str]:
    import sqlalchemy as sa
    from models.db import admin_users
    with ctx.store.engine.connect() as c:
        return {str(r.id): r.name for r in c.execute(sa.select(admin_users.c.id, admin_users.c.name))}


UPLOAD_EXT = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus"}


def _upload_root(ctx: Ctx, p: auth.Principal) -> Path:
    """data/music_uploads/u<user id>/ (break-glass token: .../uadmin/). Liquidsoap reads ./data at /data."""
    return ctx.data_dir / "music_uploads" / f"u{p.id if p.id is not None else 'admin'}"


def _safe_name(s: str, default: str) -> str:
    s = re.sub(r"[^\w\s().,&'-]+", "", (s or "").strip(), flags=re.UNICODE).strip(" .")
    return (s or default)[:120]


@router.post("/songs/upload", status_code=201)
async def songs_upload(request: Request, file: UploadFile = File(...), relpath: str = Form("", max_length=500),
                       ctx: Ctx = Depends(get_ctx)):
    """One song from a folder picked on the user's own computer ("Scan local folder"). The folder that
    contains the file becomes its mood folder (Love/song.mp3 -> love). Call /songs/scan-uploads when done."""
    p = auth.current_principal(request)
    name = Path((file.filename or "").replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    if ext not in UPLOAD_EXT:
        raise HTTPException(415, f"not an audio file: {name} (use {', '.join(sorted(UPLOAD_EXT))})")
    parts = [x for x in (relpath or name).replace("\\", "/").split("/") if x not in ("", ".", "..")]
    mood = _safe_name(parts[-2], "unsorted").lower() if len(parts) >= 2 else "unsorted"
    max_bytes = int(os.environ.get("LIBRARY_UPLOAD_MAX_MB", "200")) * 1024 * 1024
    dest_dir = _upload_root(ctx, p) / mood
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (_safe_name(Path(name).stem, "song") + ext)
    tmp = dest.with_name(dest.name + ".part")
    size = 0
    try:
        with tmp.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, f"{name} is larger than {max_bytes // (1024 * 1024)} MB")
                out.write(chunk)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"saved": dest.relative_to(ctx.data_dir).as_posix(), "folder": mood, "bytes": size}


@router.post("/songs/scan-uploads")
def songs_scan_uploads(request: Request, ctx: Ctx = Depends(get_ctx)):
    """Import the songs this user uploaded (same as Scan folder, for data/music_uploads/u<id>/)."""
    from library_scan import scan
    p = auth.current_principal(request)
    root = _upload_root(ctx, p)
    root.mkdir(parents=True, exist_ok=True)
    report = scan(root, ctx.store.engine)
    ctx.store.audit(p.actor, "library.scan_uploads", {k: report[k] for k in ("found", "added", "updated", "deactivated")})
    return report


def _playlists_by_track(ctx: Ctx) -> dict[int, list[str]]:
    import sqlalchemy as sa
    from models.db import playlist_songs, playlists
    out: dict[int, list[str]] = {}
    with ctx.store.engine.connect() as c:
        for r in c.execute(sa.select(playlist_songs.c.track_id, playlists.c.name)
                           .join(playlists, playlists.c.id == playlist_songs.c.playlist_id)):
            out.setdefault(r.track_id, []).append(r.name)
    return out


def _script_summary(sc: dict) -> dict:
    """One script for the overview: where it comes from, how it airs, its talks, length and full text."""
    from programs import script_gen
    from programs.tamil_style import TA_CHARS_PER_SEC, tamil_chars
    text = sc.get("guidance") or ""
    parts = script_gen.split_parts(text) if sc.get("kind") == "link" and sc.get("read_as_written") else [text]
    parts = parts or [text]

    def seconds(t: str) -> int:
        t = re.sub(r"\[[^\]]*\]|\{\w+\}", " ", t)
        ta = tamil_chars(t)
        return round(ta / TA_CHARS_PER_SEC + len(re.findall(r"[A-Za-z']+", t)) / 2.6) if ta else round(len(t.split()) / 2.6)
    return {"source": sc["source"], "read_as_written": bool(sc.get("read_as_written")), "talks": len(parts),
            "seconds_each": round(sum(seconds(p) for p in parts) / len(parts)) if sc.get("read_as_written") else None,
            "chars": len(text), "text": text, "parts": parts if len(parts) > 1 else None,
            "updated_at": sc.get("updated_at"), "updated_by": sc.get("updated_by")}


@router.get("/program-scripts")
def program_scripts(request: Request, ctx: Ctx = Depends(get_ctx)):
    """Programs with their AI RJ and script status (an RJ sees only the programs assigned to them)."""
    import admin_programs as ap
    repo = ap.ensure_programs_in_db(ctx)
    reg = ap._registry(ctx)
    p = auth.current_principal(request)
    scripts = _repo(ctx)
    fallback = reg.station.get("default_program")
    out = []
    for d in repo.load_dicts():
        if d.get("enabled", True) is False or d["id"] == fallback:
            continue
        if p.role == "rj" and d.get("rj_user_id") != p.id:
            continue
        prog = reg.program(d["id"])
        sc = scripts.get_script(d["id"], "intro")
        out.append({"id": d["id"], "name": d.get("name"), "host": d.get("host") or "",
                    "ai_rj": reg.persona_for(prog).name if prog else d.get("persona"), "persona": d.get("persona"),
                    "voice": d.get("voice"),
                    "music_folder": d.get("music_folder") or "", "talk_every_n_songs": d.get("talk_every_n_songs"),
                    "slots": [{"days": w["days"], "start": w["start"], "end": w["end"]} for w in d.get("schedule") or []],
                    "script_source": sc["source"], "script_sources": scripts.script_sources(d["id"]),
                    "tone": sc["tone"], "language_style": sc["language_style"], "emotion": sc.get("emotion"),
                    "guidance_preview": (sc["guidance"] or "")[:160],
                    "scripts": {k: _script_summary(scripts.get_script(d["id"], k)) for k in ("intro", "link", "outro")}})
    personas = [{"id": pid, "name": per.name,
                 "gender": _read_yaml(ctx.settings.content_dir / "personas" / f"{pid}.yaml").get("gender") or ""}
                for pid, per in sorted(reg.personas.items())]
    defaults = {k: _script_summary(scripts.get_script(None, k)) for k in ("intro", "link", "outro")}
    return {"programs": out, "personas": personas, "defaults": defaults}


class AirjIn(BaseModel):
    persona: str = Field(..., min_length=1, max_length=64)
    voice: str | None = Field(None, max_length=64)       # default: that AI RJ's voice in the program's language


def _matching_voice(voices: dict, persona: str, current_voice: str | None) -> str | None:
    """The new AI RJ's voice in the same language as the current one: nila_ta -> arjun_ta (voice ids are
    <rj>_<lang>). None when there is no such voice (the current voice is kept)."""
    short = persona.split("_", 1)[1] if persona.startswith("rj_") else persona
    lang = (current_voice or "").rsplit("_", 1)[-1] if current_voice and "_" in current_voice else ""
    for cand in ([f"{short}_{lang}"] if lang else []) + [f"{short}_ta", f"{short}_en"]:
        if cand in voices:
            return cand
    return None


@router.put("/programs/{prog_id}/airj")
def set_program_airj(prog_id: str, body: AirjIn, request: Request, ctx: Ctx = Depends(get_ctx),
                     actor: str = Depends(require_admin)):
    """Choose the AI RJ (persona) of a program; its voice follows (same language) unless one is given.
    A pinned persona version / A/B split belonged to the old AI RJ and is cleared."""
    import admin_programs as ap
    row = _known_program(ctx, prog_id, request)
    reg = ap._registry(ctx)
    if body.persona not in reg.personas:
        raise HTTPException(422, f"unknown AI RJ {body.persona!r} (have {', '.join(sorted(reg.personas))})")
    voice = body.voice or _matching_voice(reg.voices, body.persona, row.get("voice")) or row.get("voice")
    if voice not in reg.voices:
        raise HTTPException(422, f"unknown voice {voice!r}")
    changes = {"persona": body.persona, "voice": voice}
    if body.persona != row.get("persona"):
        changes.update({"persona_version": None, "persona_ab": None})
    updated = ap.ensure_programs_in_db(ctx).update(prog_id, changes, actor)
    ctx.store.audit(actor, "program.airj", {"id": prog_id, "persona": body.persona, "voice": voice})
    ctx.command("reload_content", actor, reason=f"AI RJ of {prog_id}")
    return {"id": prog_id, "persona": updated.get("persona"), "voice": updated.get("voice"),
            "ai_rj": reg.personas[body.persona].name}
