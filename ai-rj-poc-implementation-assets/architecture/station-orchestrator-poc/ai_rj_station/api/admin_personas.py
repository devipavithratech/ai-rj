"""Persona versions and A/B selection (ENG-061, /api/admin/personas*, Bearer ADMIN_TOKEN).

Files: content/personas/<id>.yaml is the base version (v1 unless it says `version:`); further versions
are content/personas/<id>@<version>.yaml. programs.yaml picks per program either one version
(`persona_version: v2`) or an A/B split (`persona_ab: {v1: 50, v2: 50}`); the station assigns each new
script a version deterministically (program + air time) and records it on the segment row
(context_json.program.persona_version and info_json.persona_version), so results can be compared here.

Every write goes through admin_routes.content_put: whole-registry validation, history backup, audit
entry and a reload command (the station hot-reloads; no restart)."""
from __future__ import annotations

import json
import re
from collections import defaultdict

import sqlalchemy as sa
import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from admin_routes import ContentBody, content_put, get_ctx, require_admin
from api_state import Ctx

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

PERSONA_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
TOP_KEYS = ("version", "based_on", "notes")


class NewVersion(BaseModel):
    from_version: str | None = Field(None, max_length=32)   # default: the base file
    version: str | None = Field(None, max_length=32)        # default: next free vN
    notes: str | None = Field(None, max_length=300)


class Selection(BaseModel):
    version: str | None = Field(None, max_length=32)        # pin one version (None/"" = base file)
    ab: dict[str, float] | None = None                      # {version: weight}; overrides `version`


def _registry(ctx: Ctx):
    """Content registry with programs from the DB once they are migrated (platform phase 1)."""
    from admin_programs import ensure_programs_in_db
    from programs.registry import ContentRegistry
    return ContentRegistry(ctx.settings.content_dir, ensure_programs_in_db(ctx))


def _persona_file(ctx: Ctx, pid: str, ver: str | None, reg) -> str:
    """Relative path of a persona version's file."""
    base = reg.personas.get(pid)
    if base is None:
        raise HTTPException(404, f"unknown persona {pid!r}")
    if ver in (None, "", base.version):
        for ext in (".yaml", ".yml"):
            if (ctx.settings.content_dir / "personas" / f"{pid}{ext}").exists():
                return f"personas/{pid}{ext}"
        return f"personas/{pid}@{base.version}.yaml"        # persona defined only by @version files
    if ver not in (reg.persona_versions.get(pid) or {}):
        raise HTTPException(404, f"persona {pid} has no version {ver!r}")
    return f"personas/{pid}@{ver}.yaml"


@router.get("/personas")
def personas(ctx: Ctx = Depends(get_ctx)):
    reg = _registry(ctx)
    out = []
    for pid, base in sorted(reg.personas.items()):
        versions = []
        for ver, p in sorted(reg.persona_versions.get(pid, {}).items()):
            versions.append({"version": ver, "base": ver == base.version, "name": p.name, "based_on": p.based_on,
                             "notes": p.notes, "file": _persona_file(ctx, pid, ver, reg)})
        out.append({"id": pid, "name": base.name, "base_version": base.version, "versions": versions})
    progs = [{"id": p.id, "name": p.name, "persona": p.persona, "persona_version": p.persona_version,
              "persona_ab": p.persona_ab or None,
              "mode": "ab" if p.persona_ab else "pinned" if p.persona_version else "base"} for p in reg.programs]
    return {"personas": out, "programs": progs, "problems": reg.validate()}


def version_yaml(source: str, pid: str, ver: str, based_on: str, notes: str | None) -> str:
    """The source persona file as a new version: keeps comments and layout, sets id/version/based_on/notes."""
    flow = lambda v: yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10_000).strip() \
        .removesuffix("...").strip()
    lines = [ln for ln in source.splitlines() if not re.match(rf"^({'|'.join(TOP_KEYS)}):", ln)]
    meta = [f"version: {flow(ver)}", f"based_on: {flow(based_on)}"] + ([f"notes: {flow(notes)}"] if notes else [])
    idx = next((i for i, ln in enumerate(lines) if re.match(r"^id:", ln)), None)
    if idx is None:
        idx = next((i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("#")), len(lines))
        lines[idx:idx] = [f"id: {flow(pid)}"] + meta
    else:
        lines[idx] = f"id: {flow(pid)}"
        lines[idx + 1:idx + 1] = meta
    text = "\n".join(lines) + "\n"
    try:
        d = yaml.safe_load(text)
        ok = isinstance(d, dict) and d.get("version") == ver and d.get("id") == pid
    except yaml.YAMLError:
        ok = False
    if not ok:                         # unusual layout: rewrite as plain YAML (comments are lost)
        d = yaml.safe_load(source) or {}
        d.update({"id": pid, "version": ver, "based_on": based_on, **({"notes": notes} if notes else {})})
        text = yaml.safe_dump(d, sort_keys=False, allow_unicode=True)
    return text


def _next_version(existing) -> str:
    nums = [int(m.group(1)) for v in existing if (m := re.fullmatch(r"v(\d+)", v))]
    return f"v{max(nums, default=1) + 1}"


@router.post("/personas/{pid}/versions", status_code=201)
def create_version(pid: str, body: NewVersion, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    if not PERSONA_ID.match(pid):
        raise HTTPException(400, "bad persona id")
    reg = _registry(ctx)
    src_rel = _persona_file(ctx, pid, body.from_version, reg)
    existing = reg.persona_versions.get(pid, {})
    ver = (body.version or "").strip() or _next_version(existing)
    if not VERSION.match(ver):
        raise HTTPException(400, "version: letters, digits, . _ - (max 32)")
    if ver in existing:
        raise HTTPException(409, f"persona {pid} already has version {ver!r}")
    src_ver = body.from_version or reg.personas[pid].version
    source = (ctx.settings.content_dir / src_rel).read_text(encoding="utf-8")
    rel = f"personas/{pid}@{ver}.yaml"
    res = content_put(rel, ContentBody(content=version_yaml(source, pid, ver, src_ver, body.notes)), ctx, actor)
    ctx.store.audit(actor, "persona.version.create", {"persona": pid, "version": ver, "from": src_ver, "path": rel})
    return {**res, "persona": pid, "version": ver, "path": rel}


def set_program_keys(text: str, prog_id: str, values: dict) -> str:
    """Rewrite `persona_version` / `persona_ab` of one program in programs.yaml, keeping comments and
    the rest of the file. None removes a key. Falls back to a plain YAML dump if the layout is unusual."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if re.match(rf"^(\s*)-\s+id:\s*['\"]?{re.escape(prog_id)}['\"]?\s*(#.*)?$", ln)), None)
    if start is not None:
        item_indent = len(lines[start]) - len(lines[start].lstrip())
        key_indent = lines[start].index("id:")
        end = len(lines)
        for k in range(start + 1, len(lines)):
            ln = lines[k]
            if ln.strip() and not ln.lstrip().startswith("#") and len(ln) - len(ln.lstrip()) <= item_indent:
                end = k
                break
        block, k = [], start + 1
        while k < end:                                      # drop the old keys (incl. nested lines)
            ln = lines[k]
            if re.match(rf"^\s{{{key_indent}}}({'|'.join(values)}):", ln):
                k += 1
                while k < end and (not lines[k].strip() or len(lines[k]) - len(lines[k].lstrip()) > key_indent) \
                        and not re.match(rf"^\s{{{key_indent}}}\S", lines[k]):
                    k += 1
                continue
            block.append(ln)
            k += 1
        new = []
        for key, v in values.items():
            if v is not None:
                dumped = yaml.safe_dump(v, default_flow_style=True, width=10_000).strip().removesuffix("...").strip()
                new.append(" " * key_indent + f"{key}: {dumped}")
        at = next((n + 1 for n, ln in enumerate(block) if re.match(rf"^\s{{{key_indent}}}persona:", ln)), 0)
        block[at:at] = new
        out = "\n".join(lines[:start + 1] + block + lines[end:]) + "\n"
        try:
            prog = next(p for p in (yaml.safe_load(out) or {}).get("programs", []) if p.get("id") == prog_id)
            if all(prog.get(k) == v for k, v in values.items()):
                return out
        except (yaml.YAMLError, StopIteration, AttributeError):
            pass
    data = yaml.safe_load(text) or {}
    for p in data.get("programs", []):
        if p.get("id") == prog_id:
            for k, v in values.items():
                if v is None:
                    p.pop(k, None)
                else:
                    p[k] = v
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


@router.put("/programs/{prog_id}/persona")
def set_selection(prog_id: str, body: Selection, ctx: Ctx = Depends(get_ctx), actor: str = Depends(require_admin)):
    reg = _registry(ctx)
    prog = reg.program(prog_id)
    if prog is None:
        raise HTTPException(404, f"unknown program {prog_id!r}")
    known = reg.persona_versions.get(prog.persona, {})
    ab = {str(k): float(v) for k, v in (body.ab or {}).items() if float(v) > 0}
    if body.ab is not None and len(ab) < 2:
        raise HTTPException(422, "an A/B split needs at least two versions with a weight above 0")
    if any(v < 0 or v > 1000 for v in (body.ab or {}).values()):
        raise HTTPException(422, "weights must be between 0 and 1000")
    for v in list(ab) + ([body.version] if body.version else []):
        if v not in known:
            raise HTTPException(422, f"persona {prog.persona} has no version {v!r} (have {', '.join(sorted(known))})")
    base = reg.personas[prog.persona].version
    pinned = None if ab or not body.version or body.version == base else body.version
    ab_val = {k: (int(v) if v == int(v) else v) for k, v in sorted(ab.items())} or None
    if reg.program_repo is not None and reg.program_repo.migrated():
        reg.program_repo.update(prog_id, {"persona_version": pinned, "persona_ab": ab_val}, actor)
        cmd = ctx.command("reload_content", actor, reason=f"persona selection {prog_id}")
        res = {"saved": "database", "command": cmd.name}
    else:                                   # programs still on programs.yaml (not migrated yet)
        path = ctx.settings.content_dir / "programs.yaml"
        text = path.read_text(encoding="utf-8") if path.exists() else "programs: []\n"
        res = content_put("programs.yaml", ContentBody(content=set_program_keys(
            text, prog_id, {"persona_version": pinned, "persona_ab": ab_val})), ctx, actor)
    ctx.store.audit(actor, "persona.selection", {"program": prog_id, "persona": prog.persona,
                                                  "version": pinned or (None if ab_val else base), "ab": ab_val})
    return {**res, "program": prog_id, "persona_version": pinned, "persona_ab": ab_val}


def _json(v) -> dict:
    if isinstance(v, dict):
        return v
    try:
        d = json.loads(v) if v else {}
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


@router.get("/personas/ab-stats")
def ab_stats(program: str | None = None, limit: int = Query(1000, ge=1, le=5000), ctx: Ctx = Depends(get_ctx)):
    """Recent segments grouped by program + persona version: counts by status, moderation flags,
    producer rejections, aired count and script length, to compare A/B persona versions."""
    from models.db import play_log, segments as t
    q = sa.select(t.c.id, t.c.program, t.c.status, t.c.script_text, t.c.duration_s, t.c.context_json,
                  t.c.info_json, t.c.moderation_json).order_by(t.c.id.desc()).limit(limit)
    if program:
        q = q.where(t.c.program == program)
    with ctx.store.lock, ctx.store.engine.connect() as c:
        rows = c.execute(q).all()
        ids = [r.id for r in rows]
        aired = set(c.execute(sa.select(play_log.c.segment_id).where(play_log.c.segment_id.in_(ids))).scalars()) \
            if ids else set()
    groups: dict = defaultdict(lambda: {"segments": 0, "by_status": defaultdict(int), "aired": 0, "words": 0,
                                        "duration_s": 0.0, "moderation_flagged": 0})
    for r in rows:
        info, context, mod = _json(r.info_json), _json(r.context_json), _json(r.moderation_json)
        ver = info.get("persona_version") or (context.get("program") or {}).get("persona_version") or "unrecorded"
        g = groups[(r.program or "-", ver)]
        g["segments"] += 1
        g["by_status"][r.status] += 1
        g["aired"] += r.id in aired
        g["words"] += len((r.script_text or "").split())
        g["duration_s"] += r.duration_s or 0.0
        g["moderation_flagged"] += bool(mod.get("flagged"))
    out = []
    for (prog, ver), g in sorted(groups.items()):
        n = g["segments"]
        out.append({"program": prog, "persona_version": ver, "segments": n, "by_status": dict(g["by_status"]),
                    "aired": g["aired"], "rejected": g["by_status"].get("rejected", 0),
                    "moderation_flagged": g["moderation_flagged"], "avg_words": round(g["words"] / n, 1),
                    "avg_duration_s": round(g["duration_s"] / n, 1)})
    return {"rows": out, "sampled": len(rows)}
