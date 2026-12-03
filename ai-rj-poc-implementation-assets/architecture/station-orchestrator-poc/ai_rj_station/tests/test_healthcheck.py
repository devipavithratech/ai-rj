"""Tests for orchestrator/healthcheck.py and the orchestrator's heartbeat behaviour.
Run: python -m unittest tests.test_healthcheck -v   (from the repo root; no network, no Docker)
"""
import asyncio
import datetime as dt
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "tests"))

from healthcheck import check  # noqa: E402

NOW = dt.datetime(2026, 9, 27, 12, 0, 0)


def write_status(path: Path, age_s: float, **extra):
    data = {"updated": (NOW - dt.timedelta(seconds=age_s)).isoformat(timespec="seconds"), **extra}
    path.write_text(json.dumps(data))


class HealthcheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.p = Path(self._tmp.name) / "status.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_missing_file_is_unhealthy(self):
        ok, msg = check(self.p, 120, now=NOW)
        self.assertFalse(ok)
        self.assertIn("does not exist", msg)

    def test_fresh_status_is_healthy(self):
        write_status(self.p, 30)
        self.assertTrue(check(self.p, 120, now=NOW)[0])

    def test_stale_status_is_unhealthy(self):
        write_status(self.p, 300)
        ok, msg = check(self.p, 120, now=NOW)
        self.assertFalse(ok)
        self.assertIn("stuck", msg)

    def test_malformed_files_are_unhealthy(self):
        self.p.write_text("not json")
        self.assertFalse(check(self.p, 120, now=NOW)[0])
        self.p.write_text(json.dumps({"no_updated_field": True}))
        self.assertFalse(check(self.p, 120, now=NOW)[0])
        self.p.write_text(json.dumps({"updated": "yesterday-ish"}))
        self.assertFalse(check(self.p, 120, now=NOW)[0])

    def test_liveness_ignores_liquidsoap_outage_but_readiness_does_not(self):
        write_status(self.p, 10, liquidsoap_reachable=False)
        self.assertTrue(check(self.p, 120, now=NOW)[0], "liveness must not fail on a Liquidsoap outage")
        ok, msg = check(self.p, 120, now=NOW, require_liquidsoap=True)
        self.assertFalse(ok)
        self.assertIn("cannot reach Liquidsoap", msg)

    def test_readiness_passes_when_liquidsoap_reachable_or_field_absent(self):
        write_status(self.p, 10, liquidsoap_reachable=True)
        self.assertTrue(check(self.p, 120, now=NOW, require_liquidsoap=True)[0])
        write_status(self.p, 10)   # older status.json without the field: don't fail readiness on it
        self.assertTrue(check(self.p, 120, now=NOW, require_liquidsoap=True)[0])


class HeartbeatTests(unittest.IsolatedAsyncioTestCase):
    """The bug this guards against: while Liquidsoap was unreachable, tick() raised before it ever
    wrote status.json, so the file went stale and a liveness probe would have restarted a healthy
    orchestrator over a problem a restart cannot fix."""

    async def test_status_keeps_updating_while_liquidsoap_is_down(self):
        from library import Clock, Selector, Store
        from station import Config, Station
        from test_station import FakeRenderer, LIB
        from weather import Weather

        class DownPlayout:
            aired_total = vanished_total = 0
            async def refresh(self): raise ConnectionRefusedError("liquidsoap is down")
            def buffered_seconds(self): return 0.0
            def now_playing(self): return None
            def queued_items(self): return []
            def protected_paths(self): return set()

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(data_dir=Path(tmp), target_buffer_s=100, min_buffer_s=10, poll_s=0.05)
            clock_now = [dt.datetime(2026, 9, 27, 12, 0, 0)]
            st = Station(cfg, DownPlayout(), Selector(LIB, rng=random.Random(1)), Store(Path(tmp) / "s.db"),
                         Clock(["plain"]), FakeRenderer(), Weather(), None, now_fn=lambda: clock_now[0])
            stop = asyncio.Event()
            with self.assertLogs("station", level="ERROR"):
                task = asyncio.create_task(st.run(stop))
                await asyncio.sleep(0.3)
                first = json.loads((Path(tmp) / "status.json").read_text())
                clock_now[0] += dt.timedelta(seconds=45)
                await asyncio.sleep(1.5)          # backoff is 1s then 2s; allow at least one more retry
                second = json.loads((Path(tmp) / "status.json").read_text())
                stop.set()
                await task
            st.close()
            self.assertFalse(first["liquidsoap_reachable"])
            self.assertNotEqual(first["updated"], second["updated"], "status.json must keep being refreshed")

    async def test_flag_recovers_when_liquidsoap_comes_back(self):
        from library import Clock, Selector, Store
        from station import Config, Station
        from test_station import FakePlayout, FakeRenderer, LIB
        from weather import Weather

        class FlakyPlayout(FakePlayout):
            calls = 0
            async def refresh(self):
                FlakyPlayout.calls += 1
                if FlakyPlayout.calls == 1:
                    raise ConnectionRefusedError("down at first")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(data_dir=Path(tmp), target_buffer_s=1, min_buffer_s=0, poll_s=0.05)
            st = Station(cfg, FlakyPlayout(), Selector(LIB, rng=random.Random(1)), Store(Path(tmp) / "s.db"),
                         Clock(["plain"]), FakeRenderer(), Weather(), None)
            stop = asyncio.Event()
            with self.assertLogs("station", level="ERROR"):
                task = asyncio.create_task(st.run(stop))
                await asyncio.sleep(1.6)
                stop.set()
                await task
            st.close()
            self.assertTrue(json.loads((Path(tmp) / "status.json").read_text())["liquidsoap_reachable"])


if __name__ == "__main__":
    unittest.main()
