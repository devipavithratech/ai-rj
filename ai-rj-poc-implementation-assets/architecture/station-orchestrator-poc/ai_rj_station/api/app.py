"""AI-RJ station API (ENG-058): public station info + now-playing (SSE/WebSocket), listener request
intake, the Liquidsoap now-playing hook, Prometheus metrics and the admin API (admin_routes.py).

    cd api && PYTHONPATH=../orchestrator uvicorn app:app --port 8080

The orchestrator stays the only process that talks to Liquidsoap; the API steers it through files in
DATA_DIR (SAFE_MODE, commands/*.json) and rows in the shared database (segments, requests)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import BackgroundTasks, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response,
                               StreamingResponse)
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketDisconnect

from api_state import Ctx, Settings, token_ok  # also puts orchestrator/ on sys.path
import api_intake as intake
import api_metrics
import api_art
import api_distribution as distribution
import admin_routes
import admin_personas
import admin_programs
import onair_routes
import auth
from error_tracking import capture_exception, init_sentry

log = logging.getLogger("api")


class RequestIn(BaseModel):
    name: str = Field("", max_length=80)
    message: str = Field("", max_length=600)
    song: str | None = Field(None, max_length=200)
    website: str | None = Field(None, max_length=200)          # honeypot: humans never fill it
    consent: bool = False
    captcha: str | None = Field(None, max_length=4096)


class NowPlayingIn(BaseModel):
    title: str | None = Field(None, max_length=500)
    artist: str | None = Field(None, max_length=500)
    rj_kind: str | None = Field(None, max_length=32)
    kind: str | None = Field(None, max_length=32)
    rid: str | int | None = None


class ListenEventIn(BaseModel):
    """Player session beacon (ENG-074). No PII: a random per-session id generated in the browser,
    the event name and the client type. The server adds the time and reduces the User-Agent to a
    family ("Chrome", "Safari", ...); neither the IP nor the raw User-Agent is stored."""
    session_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    event: str = Field(..., max_length=16)
    client_type: str | None = Field(None, max_length=16, pattern=r"^[a-z0-9_-]*$")


def client_ip(request: Request, ctx: Ctx) -> str:
    """nginx overwrites X-Real-IP with the real client address, so it is trustworthy behind it.
    Set TRUST_PROXY_HEADERS=0 when the API is exposed directly."""
    if ctx.settings.trust_proxy_headers:
        ip = request.headers.get("x-real-ip", "").strip()
        if ip:
            return ip
    return request.client.host if request.client else "unknown"


# --------------------------------------------------------------------------- #
# Background jobs
# --------------------------------------------------------------------------- #

def _source_kbps(s: dict) -> float:
    """Stream bitrate of one Icecast source: `bitrate` / `ice-bitrate`, else `audio_info` (bitrate=128)."""
    for k in ("bitrate", "ice-bitrate"):
        try:
            if s.get(k):
                return float(s[k])
        except (TypeError, ValueError):
            pass
    m = re.search(r"(?:^|;)\s*(?:ice-)?bitrate=(\d+(?:\.\d+)?)", str(s.get("audio_info") or ""))
    return float(m.group(1)) if m else 0.0


def poll_icecast(ctx: Ctx) -> dict:
    """One Icecast sample -> analytics_samples (per mount + mount "all"), plus the outgoing stream
    bandwidth since the previous sample -> usage_events `bandwidth_mb` per mount (ENG-105). Bandwidth
    is estimated as listeners x bitrate x elapsed time (Icecast's public status has no byte counters);
    HLS/CDN traffic is not included."""
    with urllib.request.urlopen(ctx.settings.icecast_status_url, timeout=5) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    src = (data.get("icestats") or {}).get("source") or []
    if isinstance(src, dict):
        src = [src]
    mounts, kbps = {}, {}
    for s in src:
        mount = (s.get("listenurl") or "").rsplit("/", 1)[-1] or s.get("server_name") or "unknown"
        mounts[mount] = int(s.get("listeners") or 0)
        kbps[mount] = _source_kbps(s) or ctx.settings.stream_kbps_default
    for m, n in mounts.items():
        ctx.store.record_listeners(n, mount=m)
    total = sum(mounts.values())
    ctx.store.record_listeners(total, mount="all")
    now = time.monotonic()
    last, ctx.last_poll_mono = getattr(ctx, "last_poll_mono", None), now
    bandwidth = {}
    if last is not None:          # the gap is capped so a stalled poller does not invent traffic
        elapsed = min(now - last, 2 * ctx.settings.analytics_interval_s)
        for m, n in mounts.items():
            mb = n * kbps[m] * elapsed / 8 / 1000
            if mb > 0:
                ctx.store.record_usage("bandwidth_mb", f"icecast:{m}", round(mb, 3))
                bandwidth[m] = round(mb, 3)
    ctx.last_poll = {"at": ctx.now_fn().isoformat(timespec="seconds"), "ok": True, "listeners": total,
                     "mounts": mounts, "bandwidth_mb": bandwidth}
    return ctx.last_poll


async def analytics_loop(ctx: Ctx) -> None:
    while True:
        try:
            await asyncio.to_thread(poll_icecast, ctx)
        except Exception as e:
            ctx.last_poll = {"at": ctx.now_fn().isoformat(timespec="seconds"), "ok": False, "error": str(e)[:200]}
            log.warning("icecast poll failed: %s", e)
        await asyncio.sleep(ctx.settings.analytics_interval_s)


async def purge_loop(ctx: Ctx) -> None:
    await asyncio.sleep(60)                         # let the app settle first
    while True:
        try:
            res = await asyncio.to_thread(admin_routes.purge, ctx, ctx.settings.purge_days)
            log.info("privacy purge: %s", res)
        except Exception:
            log.exception("privacy purge failed")
        await asyncio.sleep(ctx.settings.purge_interval_s)


# --------------------------------------------------------------------------- #
# App factory
# --------------------------------------------------------------------------- #

def create_app(store=None, data_dir=None, content_dir=None, now_fn: Callable | None = None, *,
               settings: Settings | None = None, background: bool | None = None) -> FastAPI:
    settings = settings or Settings.from_env(data_dir, content_dir)
    init_sentry("api")                              # no-op unless SENTRY_DSN is set (ENG-063)
    ctx = Ctx(settings, store=store, now_fn=now_fn)
    if settings.require_captcha and not (settings.turnstile_secret and settings.turnstile_sitekey):
        log.error("REQUIRE_CAPTCHA=1 but TURNSTILE_SECRET/TURNSTILE_SITEKEY are not both set: web and voice "
                  "requests will be refused until they are")
    run_background = (store is None) if background is None else background

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks, stop = [], threading.Event()
        await asyncio.to_thread(auth.bootstrap, ctx)     # first Super Admin from ADMIN_BOOTSTRAP_* (AIRJ-147)
        try:                                             # programs.yaml -> DB once (platform phase 1)
            await asyncio.to_thread(admin_programs.ensure_programs_in_db, ctx)
        except Exception:
            log.exception("program migration check failed; programs stay on programs.yaml for now")
        if not auth.admin_login_available(ctx):
            log.warning("no admin account exists and ADMIN_TOKEN is not enabled: the admin console is locked. "
                        "Create an account with `./airj admin create`")
        if settings.redis_url and ctx.hub.connect_redis(settings.redis_url):
            ctx.limiter.redis = ctx.hub.redis
            loop = asyncio.get_running_loop()
            threading.Thread(target=ctx.hub.listen_redis, args=(loop, stop), daemon=True).start()
        if run_background:
            if settings.analytics_poll:
                tasks.append(asyncio.create_task(analytics_loop(ctx)))
            if settings.purge_interval_s > 0:
                tasks.append(asyncio.create_task(purge_loop(ctx)))
        try:
            yield
        finally:
            stop.set()
            for t in tasks:
                t.cancel()

    app = FastAPI(title="AI-RJ Station API", version="1.0", lifespan=lifespan,
                  description="Now-playing, listener requests and the admin console API for the AI-RJ station.")
    app.state.ctx = ctx
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_credentials="*" not in settings.cors_origins,
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(auth.auth_router)
    app.include_router(admin_routes.router)
    app.include_router(admin_personas.router)
    app.include_router(admin_programs.router)
    app.include_router(admin_programs.public_router)
    app.include_router(onair_routes.router)
    app.include_router(auth.users_router)

    # ---- public ----------------------------------------------------------- #

    @app.get("/api/health", tags=["public"])
    def health():
        st, age = ctx.status()
        return {"ok": True, "status_age_s": None if age is None else round(age, 1), "safe_mode": ctx.safe_mode(),
                "mute_rj": ctx.mute_rj()}

    def station_cfg() -> dict:
        try:
            import yaml
            cfg = yaml.safe_load((settings.content_dir / "station.yaml").read_text(encoding="utf-8")) or {}
            return cfg if isinstance(cfg, dict) else {}
        except Exception as e:
            log.debug("station.yaml unavailable: %s", e)
            return {}

    def public_base(request: Request) -> str:
        return settings.public_url or str(request.base_url).rstrip("/")

    @app.get("/api/station", tags=["public"])
    def station(request: Request):
        cfg = station_cfg()
        name = cfg.get("name") or "AI-RJ Radio"
        return {
            "name": name, "frequency": cfg.get("frequency"),
            "disclosure_line": cfg.get("disclosure_line") or f"{name} is hosted by an AI voice.",
            "disclosure_page": cfg.get("disclosure_page") or "This station is hosted by an artificial-intelligence "
                               "radio jockey with a synthetic voice; scripts are checked before broadcast.",
            "streams": {"mp3": settings.stream_mp3, "aac": settings.stream_aac, "hls": settings.stream_hls},
            "requests": {"per_hour": settings.requests_per_hour,
                         "captcha": bool(settings.turnstile_secret) or settings.require_captcha,
                         "captcha_required": settings.require_captcha,
                         "captcha_sitekey": settings.turnstile_sitekey or None,
                         "voice_notes": True, "max_voice_bytes": settings.voice_max_bytes},
            "privacy": {"retention_days": settings.purge_days},
            "analytics": {"listen_events": settings.listen_events_per_min > 0},
            "sentry": {"dsn": settings.sentry_dsn_web,
                       "environment": os.environ.get("SENTRY_ENVIRONMENT") or "production"}
            if settings.sentry_dsn_web else None,
            "directory": distribution.directory(cfg, settings, public_base(request)),
        }

    # ---- 3rd-party distribution (ENG-095): playlists for TuneIn & co., proxied by nginx ---------- #

    def _playlist(fmt: str, request: Request) -> Response:
        render, mime = distribution.generator(fmt)
        d = distribution.directory(station_cfg(), settings, public_base(request))
        slug = "".join(c if c.isalnum() else "-" for c in d["name"].lower()).strip("-") or "station"
        return Response(render(d), media_type=mime, headers={
            "Cache-Control": "public, max-age=300",
            "Content-Disposition": f'inline; filename="{slug}.{fmt}"'})

    @app.get("/listen.pls", tags=["public"])
    def listen_pls(request: Request):
        return _playlist("pls", request)

    @app.get("/listen.m3u", tags=["public"])
    def listen_m3u(request: Request):
        return _playlist("m3u", request)

    @app.get("/listen.xspf", tags=["public"])
    def listen_xspf(request: Request):
        return _playlist("xspf", request)

    # ---- album art (ENG-092) ----------------------------------------------------------------- #

    @app.get("/api/art/placeholder.svg", tags=["public"])
    def art_placeholder(seed: str = Query("", max_length=200), kind: str = Query("", max_length=32)):
        return Response(api_art.placeholder_svg(seed, kind), media_type="image/svg+xml",
                        headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/art/{track_id}", tags=["public"])
    async def art(track_id: int):
        res = await asyncio.to_thread(api_art.resolve, ctx.store, ctx.data_dir, track_id)
        if res is None:
            raise HTTPException(404, "no such track")
        kind, val = res
        cache = {"Cache-Control": "public, max-age=3600"}
        if kind == "file":
            return FileResponse(val, media_type=api_art.MEDIA_TYPES.get(Path(val).suffix.lower(), "image/jpeg"),
                                headers=cache)
        if kind == "redirect":
            return RedirectResponse(val, status_code=302, headers=cache)
        return Response(val, media_type="image/svg+xml", headers=cache)

    # ---- listener session beacons (ENG-074) ------------------------------------------------ #

    @app.post("/api/listen/events", tags=["public"], status_code=204)
    async def listen_events(request: Request):
        """navigator.sendBeacon target: one event `{session_id, event, client_type}` or
        `{"events": [...]}` (max 10). The body is JSON (sendBeacon sends it as text/plain)."""
        if settings.listen_events_per_min <= 0:
            raise HTTPException(404, "listen analytics disabled")
        if not ctx.listen_limiter.allow(client_ip(request, ctx)):
            raise HTTPException(429, "too many events")
        raw = await request.body()
        if len(raw) > 4096:
            raise HTTPException(413, "beacon too large")
        try:
            data = json.loads(raw or b"{}")
            items = data.get("events") if isinstance(data, dict) and "events" in data else [data]
            if not isinstance(items, list) or not 1 <= len(items) <= 10:
                raise ValueError("1..10 events")
            events = [ListenEventIn.model_validate(e) for e in items]
        except (ValueError, TypeError) as e:
            raise HTTPException(422, f"bad listen event: {str(e)[:200]}")
        ua = request.headers.get("user-agent", "")[:300]
        for ev in events:
            try:
                await asyncio.to_thread(ctx.store.record_listen_event, ev.session_id, ev.event,
                                        client_type=ev.client_type or "web", user_agent=ua)
            except ValueError as e:
                raise HTTPException(422, str(e)[:200])
        return Response(status_code=204)

    @app.get("/api/now-playing", tags=["public"])
    def now_playing():
        return ctx.now_playing()

    @app.get("/api/now-playing/stream", tags=["public"])
    async def now_playing_stream(request: Request, max_events: int = 0):
        """Server-Sent Events: the current item first, then one event per change. `max_events`
        closes the stream after N events (tests / very simple clients)."""
        q = ctx.hub.subscribe()

        def view_key(onair):
            # what the listener page shows; the orchestrator rewrites its state every 30 s with only `at` changed
            o = onair or {}
            live = {k: v for k, v in (o.get("live") or {}).items() if k != "since_s"}   # since_s ticks every poll
            return json.dumps([o.get("state"), o.get("now"), o.get("program"), o.get("rj_talking"), live],
                              sort_keys=True)

        async def events():
            sent = 0
            try:
                first = ctx.now_playing()
                last_view = view_key(first.get("onair"))
                yield f"event: now_playing\ndata: {json.dumps(first)}\n\n"
                sent += 1
                quiet = 0.0
                while not (max_events and sent >= max_events):
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=3)
                    except asyncio.TimeoutError:
                        # the admin console's state changed without a new track (bed, talk, next program)
                        onair = await asyncio.to_thread(ctx.onair_view)
                        if view_key(onair) != last_view:
                            last_view = view_key(onair)
                            cur = ctx.with_art(ctx.hub.current)
                            yield f"event: now_playing\ndata: {json.dumps({'current': cur, 'onair': onair})}\n\n"
                            sent += 1
                            quiet = 0.0
                            continue
                        quiet += 3
                        if quiet >= 15:
                            yield ": keep-alive\n\n"
                            quiet = 0.0
                        continue
                    cur = ctx.with_art(item)
                    onair = await asyncio.to_thread(ctx.onair_snapshot, cur)
                    last_view = view_key(onair)
                    yield f"event: now_playing\ndata: {json.dumps({'current': cur, 'onair': onair})}\n\n"
                    sent += 1
                    quiet = 0.0
            finally:
                ctx.hub.unsubscribe(q)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.websocket("/ws/nowplaying")
    async def ws_now_playing(ws: WebSocket):
        await ws.accept()
        q = ctx.hub.subscribe()
        try:
            await ws.send_json(ctx.now_playing())
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=25)
                    await ws.send_json({"current": ctx.with_art(item)})
                except asyncio.TimeoutError:
                    await ws.send_json({"ping": int(time.time())})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            ctx.hub.unsubscribe(q)

    # ---- listener requests (ENG-070/071/073/100/113) ------------------------ #

    def _rate_limit(request: Request):
        ip = client_ip(request, ctx)
        if not ctx.limiter.allow(ip):
            raise HTTPException(429, "too many requests - please try again later",
                                headers={"Retry-After": str(int(3600 / max(1, settings.requests_per_hour)))})
        return ip

    def _captcha(token: str | None, ip: str) -> None:
        if settings.require_captcha and not settings.turnstile_secret:
            raise HTTPException(503, "requests are paused: CAPTCHA is required but not configured")
        if not intake.verify_turnstile(settings.turnstile_secret, token, ip, required=settings.require_captcha,
                                       url=settings.turnstile_verify_url):
            raise HTTPException(400, "captcha check failed - please complete the check and try again")

    @app.post("/api/requests", tags=["public"], status_code=201)
    def submit_request(body: RequestIn, request: Request):
        if body.website:                             # bot filled the honeypot: pretend success, store nothing
            return {"ok": True, "id": None, "status": "pending"}
        ip = _rate_limit(request)
        _captcha(body.captcha, ip)
        if not (body.message.strip() or (body.song or "").strip()):
            raise HTTPException(422, "say something or pick a song")
        res = intake.create_request(ctx.store, name=body.name, message=body.message, song=body.song,
                                    channel="web", consent=body.consent)
        if not res["message"] and not res["song"]:
            ctx.store.set_request_status(res["id"], "rejected", actor="intake", note="empty after sanitising")
            raise HTTPException(422, "message was empty after removing links, numbers and markup")
        return {"ok": True, "id": res["id"], "status": res["status"]}

    @app.post("/api/requests/voice", tags=["public"], status_code=201)
    async def submit_voice(request: Request, background: BackgroundTasks, audio: UploadFile = File(...),
                           name: str = Form(""), song: str = Form(""), website: str = Form(""),
                           consent: bool = Form(False), captcha: str = Form("")):
        if website:
            return {"ok": True, "id": None, "status": "pending"}
        ip = _rate_limit(request)
        _captcha(captcha, ip)
        ctype = (audio.content_type or "").split(";")[0].strip().lower()
        if not ctype.startswith("audio/"):
            raise HTTPException(415, "audio files only")
        data = await audio.read(settings.voice_max_bytes + 1)
        if len(data) > settings.voice_max_bytes:
            raise HTTPException(413, f"voice note too large (max {settings.voice_max_bytes // 1024} KB)")
        if len(data) < 512:
            raise HTTPException(422, "voice note is empty")
        d = ctx.data_dir / "voice_notes"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{int(time.time() * 1000)}{intake.AUDIO_TYPES.get(ctype, '.bin')}"
        path.write_bytes(data)
        res = intake.create_request(ctx.store, name=name, message="", song=song or None, channel="voice",
                                    consent=consent)
        intake.update_request_fields(ctx.store, res["id"], audio_path=str(path))
        if settings.voice_asr:
            background.add_task(intake.process_voice_note, ctx.store, res["id"], path, settings.voice_asr)
        return {"ok": True, "id": res["id"], "status": res["status"], "transcribing": bool(settings.voice_asr)}

    @app.post("/api/requests/telegram", tags=["public"])
    def telegram_webhook(update: dict, request: Request,
                         x_telegram_bot_api_secret_token: str | None = Header(None)):
        if not settings.telegram_secret:
            raise HTTPException(404, "telegram channel not configured")
        if not token_ok(x_telegram_bot_api_secret_token, settings.telegram_secret):
            raise HTTPException(401, "bad secret")
        msg = update.get("message") or update.get("edited_message") or {}
        text = (msg.get("text") or "").strip()
        if not text or text.startswith("/"):        # commands like /start are not requests
            return {"ok": True, "ignored": True}
        sender = msg.get("from") or {}
        chat = (msg.get("chat") or {}).get("id")
        if not ctx.limiter.allow(f"tg:{chat}"):
            return {"ok": True, "ignored": "rate limited"}  # 200 so Telegram does not retry
        res = intake.create_request(ctx.store, name=sender.get("first_name") or "", message=text, song=None,
                                    channel="telegram", contact=f"telegram:{chat}" if chat else None)
        return {"ok": True, "id": res["id"], "status": res["status"]}

    # ---- internal (Liquidsoap hook; not proxied by nginx) ------------------- #

    @app.post("/internal/now-playing", tags=["internal"])
    def internal_now_playing(body: NowPlayingIn, request: Request,
                             x_internal_token: str | None = Header(None)):
        if settings.internal_token:
            if not token_ok(x_internal_token, settings.internal_token):
                raise HTTPException(401, "bad internal token")
        elif request.headers.get("x-forwarded-for"):
            raise HTTPException(403, "INTERNAL_TOKEN not set: only direct (non-proxied) calls are accepted")
        item = ctx.hub.update(body.model_dump())
        return {"ok": True, "current": item}

    # ---- metrics (ENG-063) ------------------------------------------------- #

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return PlainTextResponse(api_metrics.render(ctx), media_type="text/plain; version=0.0.4")

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        capture_exception(exc)
        return JSONResponse({"detail": "internal error"}, status_code=500)

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
app = create_app()
