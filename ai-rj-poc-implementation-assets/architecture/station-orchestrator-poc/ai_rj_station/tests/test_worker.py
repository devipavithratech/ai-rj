"""Optional out-of-process rendering (ENG-003). The queue path is tested with a fake Arq pool (no Redis);
the real Arq + Redis round trip runs only when arq is installed and AIRJ_TEST_REDIS_URL is set:

    docker run -d --rm --name airj-redis -p 127.0.0.1:56379:6379 redis:7-alpine
    AIRJ_TEST_REDIS_URL=redis://127.0.0.1:56379/0 python -m pytest -q tests/test_worker.py
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))

import storage as st  # noqa: E402
import worker  # noqa: E402

HAS_ARQ = importlib.util.find_spec("arq") is not None
REDIS_URL = os.environ.get("AIRJ_TEST_REDIS_URL", "")


class FakeRenderer:
    """Stands in for station.Renderer: writes small files into <root>/rendered."""

    def __init__(self, root: Path):
        self.root, self.calls = root, []
        (root / "rendered").mkdir(parents=True, exist_ok=True)
        self.cfg = "cfg"

    def _file(self, name):
        p = self.root / "rendered" / f"{name}.flac"
        p.write_bytes(b"audio")
        return p

    def link(self, track, ctx):
        self.calls.append(("link", track, ctx))
        return self._file(f"link_{track}"), 12.5, {"script": f"Up next, {track}", "ctx": ctx}

    def brk(self, ctx):
        self.calls.append(("brk", ctx))
        return self._file("break"), 20.0, {"script": "break"}

    def spoken(self, kind, ctx, *, verbatim=None, bed=False, stinger=False):
        self.calls.append(("spoken", kind, verbatim, bed, stinger))
        return self._file(kind), 8.0, {"seconds": 8.0, "verbatim": verbatim}

    def jingle(self):
        self.calls.append(("jingle",))
        return self._file("jingle"), 3.0

    def plain(self, track):
        return Path("/cache") / track, 180.0


class FakeJob:
    def __init__(self, coro):
        self.coro = coro

    async def result(self, timeout=None):
        return await asyncio.wait_for(self.coro, timeout)


class FakePool:
    """enqueue_job runs worker.render_segment directly with a worker ctx (what Arq would do remotely)."""

    def __init__(self, ctx, fail=False):
        self.ctx, self.fail, self.enqueued, self.closed = ctx, fail, [], 0

    async def enqueue_job(self, name, *args, _queue_name=None):
        if self.fail:
            raise ConnectionError("redis down")
        self.enqueued.append((name, _queue_name, args))
        return FakeJob(getattr(worker, name)(self.ctx, *args))

    async def aclose(self):
        self.closed += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.local = FakeRenderer(self.tmp / "orch")            # orchestrator's own renderer (fallback)
        self.remote = FakeRenderer(self.tmp / "data")           # the worker's renderer
        self.ctx = {"renderer": self.remote, "storage": st.LocalStorage(self.tmp / "data")}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def client(self, pool, **kw):
        async def factory():
            return pool
        return worker.RenderClient(self.local, pool_factory=factory, queue_name="q-test", timeout_s=5, **kw)


class RenderModeTests(Base):
    def test_mode_parsing(self):
        self.assertEqual(worker.render_mode({}), "inline")
        self.assertEqual(worker.render_mode({"RENDER_MODE": " Queue "}), "queue")
        with self.assertRaises(ValueError):
            worker.render_mode({"RENDER_MODE": "celery"})

    def test_inline_returns_renderer_unchanged(self):
        self.assertIs(worker.make_render_client(self.local, {"RENDER_MODE": "inline"}), self.local)

    @unittest.skipIf(HAS_ARQ, "arq installed")
    def test_queue_without_arq_falls_back_to_inline(self):
        self.assertIs(worker.make_render_client(self.local, {"RENDER_MODE": "queue"}), self.local)

    def test_worker_settings_need_arq_only_when_used(self):
        if HAS_ARQ:
            self.assertEqual(worker.WorkerSettings.functions, [worker.render_segment])
        else:
            with self.assertRaises(ImportError):
                worker.WorkerSettings  # noqa: B018
            self.assertEqual(worker.main(), 2)


class QueueTests(Base):
    def test_queued_methods_round_trip(self):
        pool = FakePool(self.ctx)
        c = self.client(pool)
        path, dur, rep = c.link("Neon", {"daypart": "morning"})
        self.assertEqual((path, dur, rep["script"]), (self.tmp / "data" / "rendered" / "link_Neon.flac", 12.5,
                                                      "Up next, Neon"))
        self.assertEqual(c.spoken("promo", {}, verbatim="Hi", bed=True)[2]["verbatim"], "Hi")
        self.assertEqual(c.jingle(), (self.tmp / "data" / "rendered" / "jingle.flac", 3.0))   # 2-tuple kept
        self.assertEqual(c.brk({"x": 1})[1], 20.0)
        self.assertEqual([e[0] for e in pool.enqueued], ["render_segment"] * 4)
        self.assertEqual({e[1] for e in pool.enqueued}, {"q-test"})
        self.assertEqual(self.local.calls, [])                  # nothing rendered in-process
        self.assertEqual((c.queued, c.fallbacks, pool.closed), (4, 0, 4))
        self.assertEqual(c.plain("t.flac"), (Path("/cache") / "t.flac", 180.0))   # not queued: local
        self.assertEqual(c.cfg, "cfg")

    def test_falls_back_inline_when_queue_down(self):
        c = self.client(FakePool(self.ctx, fail=True))
        path, _, _ = c.link("A", {})
        self.assertEqual(path, self.tmp / "orch" / "rendered" / "link_A.flac")
        self.assertEqual(c.fallbacks, 1)
        strict = self.client(FakePool(self.ctx, fail=True), fallback_inline=False)
        with self.assertRaises(ConnectionError):
            strict.link("A", {})

    def test_result_fetched_through_storage_when_not_local(self):
        storage = st.LocalStorage(self.tmp / "data")
        c = worker.RenderClient(self.local, storage=storage, pool_factory=None)
        (self.tmp / "data" / "rendered").mkdir(parents=True, exist_ok=True)
        (self.tmp / "data" / "rendered" / "x.flac").write_bytes(b"a")
        path, dur, rep = c._result({"kind": "link", "path": "/elsewhere/x.flac", "key": "rendered/x.flac",
                                    "duration_s": 1.0, "report": {}})
        self.assertEqual(path, self.tmp / "data" / "rendered" / "x.flac")

    def test_render_segment_rejects_unknown_method(self):
        with self.assertRaises(ValueError):
            asyncio.run(worker.render_segment(self.ctx, "show", [], {}))


@unittest.skipUnless(HAS_ARQ and REDIS_URL, "needs arq installed and AIRJ_TEST_REDIS_URL")
class ArqRedisTests(Base):
    def test_real_queue(self):
        from arq.worker import Worker

        async def run():
            settings = worker._redis_settings(REDIS_URL)
            w = Worker(functions=[worker.render_segment], redis_settings=settings, queue_name="airj:test",
                       ctx=dict(self.ctx), handle_signals=False, poll_delay=0.05)
            task = asyncio.create_task(w.async_run())
            try:
                c = worker.RenderClient(self.local, redis_url=REDIS_URL, queue_name="airj:test", timeout_s=20,
                                        fallback_inline=False)
                return await c.arender("link", "Neon", {"daypart": "night"})
            finally:
                task.cancel()                     # Worker.close() needs SIGUSR1: not on Windows
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                if w.pool is not None:
                    await w.pool.aclose()

        path, dur, rep = asyncio.run(run())
        self.assertEqual((path.name, dur, rep["ctx"]), ("link_Neon.flac", 12.5, {"daypart": "night"}))
        self.assertEqual(self.local.calls, [])
        self.assertEqual(self.remote.calls[0][0], "link")


if __name__ == "__main__":
    unittest.main()
