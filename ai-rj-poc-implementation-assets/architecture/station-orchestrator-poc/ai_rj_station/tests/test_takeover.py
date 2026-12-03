"""AIRJ-127: automatic AI-RJ takeover when the human RJ is unavailable.

1. The state machine (orchestrator/takeover.py): every trigger, SUSPECT debounce, handback at the song
   boundary vs immediately, the slot end as a hard stop, manual override, console actions, restore.
2. The orchestrator on a mirror station: the live stream drops -> listener_source flips to "onair", the
   pre-rendered bridge line airs first (urgent queue), audit + persisted state, restart restore, handback.
3. The API: POST /api/admin/onair/takeover, the takeover block in /onair/state, the manual-override command
   from /onair/source, and the airj_takeover_* metrics."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "tests"))

from takeover import (AI_TAKEOVER, HANDBACK, HUMAN_LIVE, SUSPECT, Signals, Takeover,  # noqa: E402
                      TakeoverConfig, TakeoverState)

import test_mirror  # noqa: E402  (module import: pytest must not collect its tests here)
from test_station import FakePlayout  # noqa: E402

SLOT_START = 10_000.0


def machine(**cfg) -> Takeover:
    to = Takeover(TakeoverConfig(**{"silence_s": 20, "start_grace_min": 10, "songs_only_max_s": 1800, **cfg}))
    to.enter_slot("prog@18:00", SLOT_START, start=SLOT_START, end=SLOT_START + 3600, program="Prog")
    return to


def ok(t, **kw) -> Signals:
    """The RJ is fine: stream reachable, RJ heard at `t`."""
    return Signals(**{"reachable": True, "rj_talking": False, "last_rj_at": t, **kw})


def run(to, sig, start, end, every=5):
    events, t = [], start
    while t <= end:
        events += to.step(sig, t)
        t += every
    return events


class StateMachineTests(unittest.TestCase):
    def test_unreachable_needs_silence_s_and_a_blip_does_not_take_over(self):
        to = machine()
        t = SLOT_START + 60
        to.step(ok(t, rj_talking=True), t)
        self.assertEqual(to.step(Signals(reachable=False, last_rj_at=t), t + 1), [])
        self.assertEqual(to.st.state, SUSPECT)
        to.step(ok(t + 10), t + 10)                          # back within 20 s: no takeover
        self.assertEqual(to.st.state, HUMAN_LIVE)
        events = run(to, Signals(reachable=False, last_rj_at=t), t + 20, t + 45)
        self.assertEqual([e[0] for e in events], ["takeover.start"])
        self.assertEqual((to.st.state, to.st.reason, to.desired_source()), (AI_TAKEOVER, "unreachable", "onair"))
        self.assertTrue(to.st.bridge_pending)
        self.assertEqual(events[0][1]["program"], "Prog")

    def test_silent_input_takes_over_after_silence_s(self):
        to = machine()
        t = SLOT_START + 60
        to.step(ok(t, rj_talking=True), t)
        run(to, ok(t, silent=True), t + 1, t + 25)
        self.assertEqual((to.st.state, to.st.reason), (AI_TAKEOVER, "silent"))

    def test_no_rj_talk_for_songs_only_max_takes_over_at_once(self):
        to = machine()
        t = SLOT_START + 60
        to.step(ok(t, rj_talking=True), t)
        self.assertEqual(to.step(ok(t), t + 1799), [])
        self.assertEqual(to.st.state, HUMAN_LIVE)
        events = to.step(ok(t), t + 1800)                    # SUSPECT ...
        events += to.step(ok(t), t + 1801)                   # ... and no extra wait for "no RJ"
        self.assertEqual([e[0] for e in events], ["takeover.start"])
        self.assertEqual(to.st.reason, "no_rj")

    def test_no_rj_within_start_grace(self):
        to = machine()
        run(to, ok(None), SLOT_START, SLOT_START + 599)
        self.assertEqual(to.st.state, HUMAN_LIVE)
        run(to, ok(None), SLOT_START + 600, SLOT_START + 605)
        self.assertEqual((to.st.state, to.st.reason), (AI_TAKEOVER, "no_rj_at_start"))

    def test_rj_heard_within_grace_means_no_takeover(self):
        to = machine()
        to.step(ok(SLOT_START + 120, rj_talking=True), SLOT_START + 120)
        run(to, ok(SLOT_START + 120), SLOT_START + 125, SLOT_START + 900)
        self.assertEqual(to.st.state, HUMAN_LIVE)

    def test_boundary_handback_waits_for_our_item_to_end(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        self.assertEqual(to.st.state, AI_TAKEOVER)
        t = SLOT_START + 100
        self.assertEqual(to.step(ok(t, rj_talking=True, at_boundary=False), t), [])
        self.assertEqual((to.st.state, to.desired_source()), (HANDBACK, "onair"))   # our song plays on
        events = to.step(ok(t + 5, rj_talking=True, at_boundary=True), t + 5)
        self.assertEqual([e[0] for e in events], ["takeover.handback"])
        self.assertEqual((to.st.state, to.desired_source()), (HUMAN_LIVE, "live"))

    def test_immediate_handback(self):
        to = machine(handback="immediate")
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        t = SLOT_START + 100
        events = to.step(ok(t, rj_talking=True, at_boundary=False), t)
        self.assertEqual([e[0] for e in events], ["takeover.handback"])
        self.assertEqual(to.st.state, HUMAN_LIVE)

    def test_rj_leaving_again_during_handback_keeps_the_ai(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        to.step(ok(SLOT_START + 100, rj_talking=True, at_boundary=False), SLOT_START + 100)
        self.assertEqual(to.st.state, HANDBACK)
        to.step(Signals(reachable=False), SLOT_START + 105)
        self.assertEqual(to.st.state, AI_TAKEOVER)

    def test_slot_end_is_a_hard_stop(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        end = SLOT_START + 3600
        events = to.enter_slot("next@19:00", end, start=end, end=end + 3600, program="Next")
        self.assertEqual([e[0] for e in events], ["takeover.end"])
        self.assertEqual((to.st.state, to.st.slot, to.desired_source()), (HUMAN_LIVE, "next@19:00", "live"))
        self.assertEqual(to.enter_slot("next@19:00", end + 5), [])          # same slot: nothing

    def test_emergency_holds_until_handback_now_and_no_instant_retakeover(self):
        to = machine()
        t = SLOT_START + 60
        to.step(ok(t, rj_talking=True), t)
        events = to.emergency(t + 1, "admin:devi")
        self.assertEqual(events[0][0], "takeover.start")
        self.assertEqual((to.st.state, to.st.reason, to.st.auto, to.st.keep_ai), (AI_TAKEOVER, "emergency", False, True))
        to.step(ok(t + 50, rj_talking=True), t + 50)        # the RJ talking does not end an emergency
        self.assertEqual(to.st.state, AI_TAKEOVER)
        self.assertEqual(to.handback_now(t + 60, "admin:devi")[0][0], "takeover.handback")
        self.assertEqual((to.st.state, to.desired_source()), (HUMAN_LIVE, "live"))
        run(to, Signals(reachable=False), t + 61, t + 200)  # automation is off for the rest of the slot
        self.assertEqual(to.st.state, HUMAN_LIVE)

    def test_keep_until_end_ignores_the_rj_return(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        self.assertEqual(to.keep_until_end("admin")[0][0], "takeover.keep")
        to.step(ok(SLOT_START + 100, rj_talking=True), SLOT_START + 100)
        self.assertEqual(to.st.state, AI_TAKEOVER)
        self.assertEqual(machine().keep_until_end("admin"), [])   # nothing to keep without a takeover

    def test_manual_switch_overrides_automation_until_the_slot_ends(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        events = to.manual("live", SLOT_START + 40, "rj:usha")
        self.assertEqual(events[0][0], "takeover.manual")
        self.assertEqual((to.st.state, to.desired_source()), (HUMAN_LIVE, "live"))
        run(to, Signals(reachable=False), SLOT_START + 41, SLOT_START + 300)
        self.assertEqual(to.st.state, HUMAN_LIVE)            # still the operator's choice
        to.manual("onair", SLOT_START + 400)
        self.assertEqual(to.desired_source(), "onair")
        to.enter_slot("next@19:00", SLOT_START + 3600, start=SLOT_START + 3600)
        self.assertIsNone(to.st.manual_source)               # automation again for the next program
        with self.assertRaises(ValueError):
            to.manual("radio", SLOT_START + 3601)

    def test_disabled_means_buttons_only(self):
        to = machine(enabled=False)
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 300)
        self.assertEqual(to.st.state, HUMAN_LIVE)
        to.emergency(SLOT_START + 301)
        self.assertEqual(to.st.state, AI_TAKEOVER)

    def test_state_round_trips_for_restart_restore(self):
        to = machine()
        run(to, Signals(reachable=False), SLOT_START + 1, SLOT_START + 30)
        again = Takeover(to.cfg, TakeoverState.from_dict(json.loads(json.dumps(to.st.to_dict()))))
        self.assertEqual((again.st.state, again.st.reason, again.st.slot, again.desired_source()),
                         (AI_TAKEOVER, "unreachable", "prog@18:00", "onair"))
        self.assertEqual(TakeoverState.from_dict({"state": SUSPECT, "unknown_key": 1}).state, SUSPECT)

    def test_config_from_env(self):
        c = TakeoverConfig.from_env({"TAKEOVER_ENABLED": "false", "TAKEOVER_SILENCE_S": "30",
                                     "TAKEOVER_START_GRACE_MIN": "5", "MIRROR_SONGS_ONLY_MAX_S": "0",
                                     "TAKEOVER_HANDBACK": "immediate"})
        self.assertEqual((c.enabled, c.silence_s, c.start_grace_min, c.songs_only_max_s, c.handback),
                         (False, 30.0, 5.0, 0.0, "immediate"))
        self.assertEqual(TakeoverConfig.from_env({"TAKEOVER_HANDBACK": "bogus"}).handback, "boundary")


class RelayPlayout(FakePlayout):
    """FakePlayout + the AIRJ-131/127 Liquidsoap commands (relay, inputs, urgent queue, skip)."""

    def __init__(self):
        super().__init__()
        self.relay_calls, self.urgent, self.skips = [], [], 0
        self.ls_inputs = {"relay_ready": True, "relay_silent": False}

    async def push(self, item, queue=None):
        if queue == "urgent":
            self.urgent.append(item)
            self._rid += 1
            return self._rid
        return await super().push(item)

    async def relay(self, on=True):
        self.relay_calls.append(on)
        return "on" if on else "off"

    async def inputs(self):
        return dict(self.ls_inputs)

    async def skip(self):
        self.skips += 1
        return ["skipped"]


class OrchestratorTakeoverTests(unittest.IsolatedAsyncioTestCase):
    """Borrows the mirror-flow fixture (fake live stream, store, programs) from test_mirror.py, not its tests."""
    make = test_mirror.MirrorFlowTests.make
    tick = test_mirror.MirrorFlowTests.tick

    def station(self, renderer=None, **cfg_kw):
        st = test_mirror.MirrorFlowTests.station(self, renderer, **cfg_kw)
        st.playout = RelayPlayout()
        st._to_clock = self.live.clock
        return st

    async def ticks(self, st, n, advance=3.0):
        for _ in range(n):
            await self.tick(st, advance)
            if st._bridge and st._bridge.get("task") is not None:
                await asyncio.gather(st._bridge["task"], return_exceptions=True)

    def audit_actions(self):
        return [r["action"] for r in self.store.audit_log(200)]

    async def test_stream_drop_switches_listeners_plays_bridge_and_persists(self):
        st = self.make()
        self.live.title = "RJ Usha"                          # the live RJ is on air
        await self.ticks(st, 4)
        self.assertEqual(st.takeover.st.state, HUMAN_LIVE)
        self.assertIsNotNone(st._bridge and st._bridge.get("items"))       # bridge rendered ahead
        self.live.down = True                                # the live stream drops
        await self.ticks(st, 12)                             # 36 s > TAKEOVER_SILENCE_S (20 s)
        self.assertEqual((st.takeover.st.state, st.takeover.st.reason), (AI_TAKEOVER, "unreachable"))
        self.assertEqual(self.onair.get_setting("listener_source"), "onair")
        self.assertIn(False, st.playout.relay_calls)        # Liquidsoap: our station on air
        self.assertEqual(len(st.playout.urgent), 1)          # the bridge line first ...
        bridge = st.playout.urgent[0]
        self.assertTrue(bridge.info.get("takeover_bridge"))
        self.assertIn("Kadhal Nila", bridge.script)
        self.assertIn("takeover.start", self.audit_actions())
        self.assertEqual(self.onair.get_setting("takeover_state")["state"], AI_TAKEOVER)
        self.assertNotEqual(st._mx_phase, "intro")           # ... then a song and a link, not a second hello

    async def test_bridge_still_rendering_airs_when_ready(self):
        st = self.make()
        self.live.down = True
        gate = asyncio.Event()
        real = st._build_bridge

        def slow(program):                                   # the bridge is still rendering at takeover
            import time as _t
            while not gate.is_set():
                _t.sleep(0.01)
            return real(program)
        st._build_bridge = slow
        for _ in range(12):
            await self.tick(st)
        self.assertEqual(st.takeover.st.state, AI_TAKEOVER)
        self.assertEqual(st.playout.urgent, [])
        gate.set()
        await asyncio.gather(st._bridge["task"], return_exceptions=True)
        await self.tick(st)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(len(st.playout.urgent), 1)
        self.assertTrue(st.playout.urgent[0].info.get("takeover_bridge"))

    async def test_restart_restores_the_takeover_without_a_second_bridge(self):
        st = self.make()
        self.live.down = True
        await self.ticks(st, 12)
        self.assertEqual(st.takeover.st.state, AI_TAKEOVER)
        st2 = self.station()                                 # orchestrator restart, same DB
        await self.ticks(st2, 2)
        self.assertEqual((st2.takeover.st.state, st2.takeover.st.reason), (AI_TAKEOVER, "unreachable"))
        self.assertEqual(st2.playout.urgent, [])             # no bridge again after a restart
        self.assertEqual(self.onair.get_setting("listener_source"), "onair")

    async def test_rj_return_hands_back_at_the_boundary(self):
        st = self.make()
        self.live.down = True
        await self.ticks(st, 12)
        self.assertEqual(st.takeover.st.state, AI_TAKEOVER)
        st.playout.items.clear()                             # our item ended: at the song boundary
        self.live.down, self.live.title = False, "RJ Usha"
        await self.ticks(st, 5)                              # debounce (5 s) then hand back
        self.assertEqual(st.takeover.st.state, HUMAN_LIVE)
        self.assertEqual(self.onair.get_setting("listener_source"), "live")
        self.assertIn("takeover.handback", self.audit_actions())

    async def test_console_emergency_and_manual_commands(self):
        st = self.make()
        self.live.title = "RJ Usha"
        await self.ticks(st, 3)
        cdir = self.tmp / "commands"
        cdir.mkdir(exist_ok=True)
        (cdir / "1_takeover.json").write_text(json.dumps({"cmd": "takeover", "action": "emergency",
                                                          "actor": "admin:devi"}), encoding="utf-8")
        await self.ticks(st, 1)
        self.assertEqual((st.takeover.st.state, st.takeover.st.reason), (AI_TAKEOVER, "emergency"))
        self.assertEqual(self.onair.get_setting("listener_source"), "onair")
        (cdir / "2_takeover.json").write_text(json.dumps({"cmd": "takeover", "action": "manual", "source": "live",
                                                          "actor": "rj:usha"}), encoding="utf-8")
        await self.ticks(st, 1)
        self.assertEqual((st.takeover.st.state, st.takeover.st.manual_source), (HUMAN_LIVE, "live"))
        self.assertIn("takeover.manual", self.audit_actions())

    async def test_slot_change_ends_the_takeover(self):
        st = self.make()
        self.live.down = True
        await self.ticks(st, 12)
        self.assertEqual(st.takeover.st.state, AI_TAKEOVER)
        from test_mirror import program
        self.prog = program("next_show", "Next Show", "19:00", "20:00")
        self.now = dt.datetime(2026, 11, 27, 19, 0, 5)
        self.live.down = False
        self.live.title = "RJ Arun"
        await self.ticks(st, 1)
        self.assertEqual((st.takeover.st.state, st.takeover.st.slot.split("@")[0]), (HUMAN_LIVE, "next_show"))
        self.assertIn("takeover.end", self.audit_actions())
        self.assertEqual(self.onair.get_setting("listener_source"), "live")


try:
    import test_api
    AUTH, HAVE_API, ApiTestBase = test_api.AUTH, test_api.HAVE_API, test_api.ApiTestBase
except Exception:                                            # API extras not installed
    HAVE_API = False
    ApiTestBase, AUTH = unittest.TestCase, {}


@unittest.skipUnless(HAVE_API, "API dependencies not installed")
class TakeoverApiTests(ApiTestBase):
    def commands(self):
        d = self.data / "commands"
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.exists() else []

    def test_takeover_actions_drop_commands_and_validate(self):
        for action in ("emergency", "keep", "handback"):
            r = self.c.post("/api/admin/onair/takeover", json={"action": action}, headers=AUTH)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([c["action"] for c in self.commands() if c["cmd"] == "takeover"],
                         ["emergency", "keep", "handback"])
        self.assertEqual(self.c.post("/api/admin/onair/takeover", json={"action": "explode"},
                                     headers=AUTH).status_code, 422)
        self.assertIn(self.c.post("/api/admin/onair/takeover", json={"action": "emergency"}).status_code, (401, 403))

    def test_source_switch_is_a_manual_override(self):
        self.c.post("/api/admin/onair/source", json={"source": "onair"}, headers=AUTH)
        cmd = [c for c in self.commands() if c["cmd"] == "takeover"][-1]
        self.assertEqual((cmd["action"], cmd["source"]), ("manual", "onair"))

    def test_state_banner_block_and_metrics(self):
        from programs.onair import OnAirRepo
        repo = OnAirRepo.from_store(self.store)
        st = self.c.get("/api/admin/onair/state", headers=AUTH).json()
        self.assertEqual((st["takeover"]["state"], st["takeover"]["active"]), ("HUMAN_LIVE", False))
        repo.set_setting("takeover_state", {"state": AI_TAKEOVER, "reason": "unreachable", "started_at": 1.0,
                                            "slot_end": 2.0, "program": "Prog", "auto": True})
        t = self.c.get("/api/admin/onair/state", headers=AUTH).json()["takeover"]
        self.assertEqual((t["active"], t["reason"], t["program"], t["until"]), (True, "unreachable", "Prog", 2.0))
        self.assertIn("unreachable", t["reason_text"])
        m = self.c.get("/metrics").text
        self.assertIn("airj_takeover_active 1", m)
        self.assertIn("airj_takeover_seconds", m)


if __name__ == "__main__":
    unittest.main()
