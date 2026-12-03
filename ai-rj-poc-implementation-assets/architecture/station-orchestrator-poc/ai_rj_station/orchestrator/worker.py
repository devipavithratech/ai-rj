"""Out-of-process segment rendering on Redis with Arq (ENG-003). Optional: inline is the default.

    RENDER_MODE=inline   (default) the orchestrator renders in its own process, as before
    RENDER_MODE=queue    link / break / spoken / jingle renders are enqueued on Redis (REDIS_URL) and run
                         by `python worker.py` (or `arq worker.WorkerSettings`); the orchestrator waits
                         for the result. If the queue is unreachable or a job times out
                         (RENDER_TIMEOUT_S, default 180) the render falls back to inline unless
                         RENDER_QUEUE_FALLBACK=false, so the station stays on air.
    RENDER_QUEUE         Arq queue name (default airj:render)

The worker builds the same Renderer as the station (LLM, TTS router, guardrails) from the same
environment and writes into its DATA_DIR/rendered, which must be shared with the orchestrator and
Liquidsoap (compose: ./data:/data). With STORAGE_BACKEND=s3 the worker uploads the result
(storage.publish) and the orchestrator fetches it into its local cache before the push.
Limitation: the worker's guardrail repetition memory is its own (not the orchestrator's).

Station wiring (one line in create_station): `renderer = make_render_client(Renderer(...))`. Inline mode
returns the Renderer unchanged; queue mode returns a RenderClient with the same methods.
arq is imported lazily: without it, inline mode works and queue mode is reported as unavailable.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("worker")

QUEUED_METHODS = ("link", "brk", "spoken", "jingle")      # show() takes callables: always inline
DEFAULT_QUEUE = "airj:render"


def render_mode(env=None) -> str:
    env = os.environ if env is None else env
    mode = (env.get("RENDER_MODE") or "inline").strip().lower()
    if mode not in ("inline", "queue"):
        raise ValueError(f"RENDER_MODE must be inline or queue, not {mode!r}")
    return mode


def _redis_settings(url: str):
    from arq.connections import RedisSettings
    return RedisSettings.from_dsn(url)


class RenderClient:
    """Drop-in for station.Renderer: QUEUED_METHODS go through the Arq queue, everything else
    (plain, show, bed, jingle_file, generic_fallback, attributes) is served by the local renderer.

    `render` methods are synchronous like Renderer's, because the station calls them from worker
    threads (asyncio.to_thread); each call runs its own short event loop to enqueue and await."""

    def __init__(self, renderer, *, redis_url: str | None = None, queue_name: str | None = None,
                 timeout_s: float | None = None, fallback_inline: bool | None = None, pool_factory=None,
                 storage=None):
        self._renderer = renderer
        self.redis_url = redis_url or os.environ.get("REDIS_URL", "redis://localhost:6379/0")
        self.queue_name = queue_name or os.environ.get("RENDER_QUEUE", DEFAULT_QUEUE)
        self.timeout_s = float(timeout_s if timeout_s is not None else os.environ.get("RENDER_TIMEOUT_S", "180"))
        if fallback_inline is None:
            fallback_inline = os.environ.get("RENDER_QUEUE_FALLBACK", "true").lower() not in ("0", "false", "no")
        self.fallback_inline = fallback_inline
        self._pool_factory = pool_factory          # async () -> pool with enqueue_job (tests); default arq
        self._storage = storage
        self.queued = self.fallbacks = 0

    def __getattr__(self, name):
        if name in QUEUED_METHODS:
            return lambda *a, **kw: self.render(name, *a, **kw)
        return getattr(self._renderer, name)

    async def _pool(self):
        if self._pool_factory is not None:
            return await self._pool_factory()
        from arq import create_pool
        return await create_pool(_redis_settings(self.redis_url), default_queue_name=self.queue_name)

    async def arender(self, method: str, *args, **kwargs):
        """Enqueue one render and wait for it. Returns what Renderer.<method> returns."""
        if method not in QUEUED_METHODS:
            raise ValueError(f"{method!r} cannot be queued (allowed: {QUEUED_METHODS})")
        pool = await self._pool()
        try:
            job = await pool.enqueue_job("render_segment", method, list(args), kwargs, _queue_name=self.queue_name)
            res = await job.result(timeout=self.timeout_s)
        finally:
            close = getattr(pool, "aclose", None) or getattr(pool, "close", None)
            if close is not None:
                r = close()
                if asyncio.iscoroutine(r):
                    await r
        self.queued += 1
        return self._result(res)

    def _result(self, res: dict):
        path = Path(res["path"])
        if res.get("key") and not path.is_file():           # rendered on another host: fetch via storage
            from storage import get_storage
            path = (self._storage or get_storage()).get_local_path(res["key"])
        if res.get("report") is None and res.get("kind") == "jingle":
            return path, res["duration_s"]
        return path, res["duration_s"], res.get("report")

    def render(self, method: str, *args, **kwargs):
        try:
            return asyncio.run(self.arender(method, *args, **kwargs))
        except Exception as e:
            if not self.fallback_inline:
                raise
            self.fallbacks += 1
            log.warning("render queue failed for %s (%s: %s) -> rendering inline", method, type(e).__name__, e)
            return getattr(self._renderer, method)(*args, **kwargs)


def make_render_client(renderer, env=None):
    """RENDER_MODE=inline -> `renderer` itself; queue -> RenderClient(renderer) (needs arq, else inline)."""
    if render_mode(env) == "inline":
        return renderer
    try:
        import arq  # noqa: F401
    except ImportError:
        log.error("RENDER_MODE=queue but arq is not installed (pip install arq) -> rendering inline")
        return renderer
    log.info("rendering via Arq queue %s", os.environ.get("RENDER_QUEUE", DEFAULT_QUEUE))
    return RenderClient(renderer)


# --------------------------------------------------------------------------- #
# Worker side
# --------------------------------------------------------------------------- #

def build_renderer():
    """The same Renderer the station builds (station.create_station), from the environment."""
    from station import Config, Guard, Renderer
    cfg = Config.from_env()
    for d in ("rendered", "cache", "tmp"):
        (cfg.data_dir / d).mkdir(parents=True, exist_ok=True)
    registry = None
    if cfg.content_dir and (cfg.content_dir / "programs.yaml").exists():
        from programs.registry import ContentRegistry
        registry = ContentRegistry.load(cfg.content_dir)
    from llm.factory import make_script_llm
    llm = make_script_llm(cfg.llm, cfg.language, registry)
    router = None
    try:
        from tts.router import make_router
        router = make_router(cfg.tts if cfg.tts != "auto" else "auto", fallback_dir=cfg.data_dir / "fallback",
                             consent_validator=(registry.consent_valid if registry is not None else None))
    except Exception as e:
        log.warning("TTS router unavailable (%s) -> global voice only", e)
    return Renderer(cfg, llm, registry, router, Guard(cfg.content_dir))


async def render_segment(ctx: dict, method: str, args: list, kwargs: dict) -> dict:
    """Arq job: run Renderer.<method>(*args, **kwargs) and publish the file through media storage.
    Returns {kind, path, key, duration_s, report} (report None for jingle)."""
    if method not in QUEUED_METHODS:
        raise ValueError(f"unsupported render method {method!r}")
    renderer = ctx["renderer"]
    out = await asyncio.to_thread(getattr(renderer, method), *args, **kwargs)
    path, dur = Path(out[0]), float(out[1])
    report = out[2] if len(out) > 2 else None
    key = None
    storage = ctx.get("storage")
    if storage is not None:
        try:
            key = storage.key_for(path)
            path = await asyncio.to_thread(storage.publish, path, key)
        except ValueError:
            log.warning("rendered file %s is outside media storage: returning the path only", path)
    return {"kind": method, "path": str(path), "key": key, "duration_s": dur, "report": report}


async def startup(ctx: dict) -> None:
    ctx["renderer"] = await asyncio.to_thread(build_renderer)
    from storage import get_storage
    ctx["storage"] = get_storage()
    log.info("render worker ready (queue %s)", os.environ.get("RENDER_QUEUE", DEFAULT_QUEUE))


def worker_settings():
    """Arq WorkerSettings built from the environment (import-time arq dependency avoided)."""
    return type("WorkerSettings", (), {
        "functions": [render_segment], "on_startup": startup,
        "redis_settings": _redis_settings(os.environ.get("REDIS_URL", "redis://localhost:6379/0")),
        "queue_name": os.environ.get("RENDER_QUEUE", DEFAULT_QUEUE),
        "max_jobs": int(os.environ.get("RENDER_WORKER_JOBS", "2")),
        "job_timeout": int(float(os.environ.get("RENDER_TIMEOUT_S", "180"))) + 60,
        "keep_result": 600,
    })


def __getattr__(name):                     # `arq worker.WorkerSettings` works without arq at import time
    if name == "WorkerSettings":
        return worker_settings()
    raise AttributeError(name)


def main() -> int:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), stream=sys.stdout,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        from arq.worker import run_worker
    except ImportError:
        log.error("arq is not installed: pip install arq (RENDER_MODE=inline needs no worker)")
        return 2
    run_worker(worker_settings())
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
