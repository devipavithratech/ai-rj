"""Select flow (MUSIC_SOURCE=select): AI RJ talk from the program script -> songs picked in the On air
console -> bed while waiting -> AI talk again; the play queue, folder import, scripts and the on-air API."""
from __future__ import annotations

import datetime as dt
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "tests"))

from library import Clock, Selector  # noqa: E402
from library_scan import from_filename, scan  # noqa: E402
from models.store import Store  # noqa: E402
from programs.onair import DEFAULT_GUIDANCE, OnAirRepo, render_guidance  # noqa: E402
from station import Config, Station  # noqa: E402
from weather import Weather  # noqa: E402

from demo_content import STATION_PROGRAMS  # noqa: E402
from test_api import AUTH, HAVE_API, ApiTestBase  # noqa: E402
from test_station import LIB, FakePlayout  # noqa: E402

if HAVE_API:
    import admin_programs as ap
    import auth

CSRF = {"X-Requested-With": "airj-admin"}


def make_music(root: Path) -> Path:
    for rel in ("love/Anirudh - Kadhal Song.mp3", "love/Melody Two.mp3", "hits/Hit Song (3).mp3", "loose.mp3"):
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")
    return root


class TalkRenderer:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def plain(self, track):
        raise AssertionError("the select flow never picks library songs by itself")

    def spoken(self, kind, ctx, *, verbatim=None, bed=False, stinger=False):
        self.calls.append((kind, ctx))
        if self.fail:
            raise RuntimeError("TTS exploded")
        return Path(f"/r/{kind}_{len(self.calls)}.flac"), 90.0, {"script": verbatim or f"talk {len(self.calls)}", "llm": "template"}


class RepoAndScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = Store(self.tmp / "t.db")
        self.repo = OnAirRepo.from_store(self.store)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scan_folders_titles_and_idempotency(self):
        music = make_music(self.tmp / "music")
        r = scan(music, self.store.engine, path_prefix="/data/music")
        self.assertEqual((r["found"], r["added"]), (4, 4))
        self.assertEqual(r["folders"], {"love": 2, "hits": 1, "unsorted": 1})
        songs = {s["title"]: s for s in self.repo.songs()}
        self.assertEqual(songs["Kadhal Song"]["artist"], "Anirudh")
        self.assertEqual(songs["Kadhal Song"]["path"], "/data/music/love/Anirudh - Kadhal Song.mp3")
        self.assertIn("Hit Song", songs)                                  # "(3)" copy suffix dropped
        self.assertEqual({f["folder"] for f in self.repo.folders()}, {"love", "hits", "unsorted"})
        self.assertEqual(len(self.repo.songs(folder="love")), 2)
        self.assertEqual(len(self.repo.songs(q="kadhal")), 1)
        again = scan(music, self.store.engine, path_prefix="/data/music")
        self.assertEqual(again["added"], 0)
        (music / "loose.mp3").unlink()
        self.assertEqual(scan(music, self.store.engine, path_prefix="/data/music")["deactivated"], 1)
        self.assertEqual(len(self.repo.songs()), 3)

    def test_from_filename(self):
        self.assertEqual(from_filename(Path("A.R. Rahman - Roja (www.starmusiq.com).mp3")), ("Roja", "A.R. Rahman"))
        self.assertEqual(from_filename(Path("Megam Karukkuthu (3).mp3")), ("Megam Karukkuthu", ""))

    def test_queue_order_next_up_move_remove(self):
        scan(make_music(self.tmp / "music"), self.store.engine)
        ids = [s["id"] for s in self.repo.songs()]
        a = self.repo.add(ids[0], program_slug="p", actor="t")
        b = self.repo.add(ids[1], program_slug="p", actor="t")
        c = self.repo.add(ids[2], program_slug="p", actor="t", next_up=True)
        self.assertEqual([q["id"] for q in self.repo.queue()], [c["id"], a["id"], b["id"]])
        self.assertTrue(self.repo.move(b["id"], -1))
        self.assertEqual([q["id"] for q in self.repo.queue()], [c["id"], b["id"], a["id"]])
        self.assertTrue(self.repo.remove(a["id"], "t"))
        self.repo.mark(c["id"], "playing")
        self.assertEqual(self.repo.next_queued()["id"], b["id"])
        self.assertEqual([q["status"] for q in self.repo.queue()], ["playing", "queued"])
        self.assertFalse(self.repo.remove(c["id"], "t"))                  # playing: cannot be removed
        with self.assertRaises(KeyError):
            self.repo.add(99999, program_slug=None, actor="t")

    def test_scripts_default_and_per_program(self):
        from programs.repo import ProgramRepo
        ProgramRepo.from_store(self.store).create(
            {"id": "show", "name": "Show", "persona": "rj_nila", "voice": "nila_ta",
             "schedule": [{"days": ["mon"], "start": "01:00", "end": "02:00"}]}, "t")
        self.assertEqual((self.repo.get_script("show")["source"], self.repo.get_script("show")["guidance"]),
                         ("built-in", DEFAULT_GUIDANCE))
        self.repo.set_script(None, guidance="Default guidance {program_name}", actor="t")
        self.assertEqual(self.repo.get_script("show")["source"], "default")
        s = self.repo.set_script("show", guidance="Talk about rain", tone="calm", language_style="tanglish", actor="t")
        self.assertEqual((s["source"], s["guidance"], s["tone"], s["language_style"]),
                         ("program", "Talk about rain", "calm", "tanglish"))
        self.assertEqual(self.repo.reset_script("show")["source"], "default")
        with self.assertRaises(ValueError):
            self.repo.set_script("show", guidance="x" * 20, language_style="french")

    def test_render_guidance(self):
        self.assertEqual(render_guidance("Welcome to {program_name} at {time} ({mood}).",
                                         {"program_name": "Kadhal Nila", "time": "6 PM"}),
                         "Welcome to Kadhal Nila at 6 PM .")


class _FlowBase(unittest.IsolatedAsyncioTestCase):
    def make(self, renderer=None, **cfg_kw):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        store = Store(self.tmp / "s.db")
        self.addCleanup(store.close)
        cfg = Config(data_dir=self.tmp, music_source="select", **cfg_kw)
        (self.tmp / "rendered").mkdir()
        scan(make_music(self.tmp / "music"), store.engine)
        self.onair = OnAirRepo.from_store(store)
        st = Station(cfg, FakePlayout(), Selector(LIB, rng=random.Random(1)), store, Clock(["plain"]),
                     renderer or TalkRenderer(), Weather(static="29 degrees"), None,
                     now_fn=lambda: dt.datetime(2026, 11, 27, 18, 5), onair=self.onair)
        return st

    async def tick(self, st):
        r = await st.tick()
        if st._sel_task is not None:
            import asyncio
            await asyncio.gather(st._sel_task, return_exceptions=True)     # let the talk render finish
        return r

    def finish_current(self, st):
        """The item on air ended (Liquidsoap end-of-item)."""
        for i, it in enumerate(st.playout.items):
            st._off_air(i + 1, it)
        st.playout.items.clear()


class SelectFlowTests(_FlowBase):
    async def test_talk_first_then_wait_then_picked_songs_then_talk_again(self):
        st = self.make()
        self.assertEqual(await self.tick(st), "idle")                     # talk rendering, bed plays
        self.assertEqual(self.onair.get_state()["state"], "preparing_talk")
        self.assertEqual(await self.tick(st), "filled")
        self.assertEqual([i.kind for i in st.playout.items], ["program_talk"])
        kind, ctx = st.renderer.calls[-1]
        self.assertIn("script_guidance", ctx)
        self.assertEqual(ctx["language_style"], "tamil")
        self.finish_current(st)
        self.assertEqual(await self.tick(st), "idle")                     # nothing picked: bed, no new talk
        self.assertEqual(self.onair.get_state()["state"], "waiting")
        self.assertEqual(len(st.renderer.calls), 1)

        songs = self.onair.songs()
        q1 = self.onair.add(songs[0]["id"], program_slug=None, actor="rj")
        q2 = self.onair.add(songs[1]["id"], program_slug=None, actor="rj")
        self.assertEqual(await self.tick(st), "filled")
        self.assertEqual([(i.kind, i.info.get("queue_id")) for i in st.playout.items], [("plain", q1["id"])])
        self.finish_current(st)
        self.assertEqual(await self.tick(st), "filled")                   # queue not empty: next song, no talk
        self.assertEqual(st.playout.items[0].info["queue_id"], q2["id"])
        self.finish_current(st)
        self.assertEqual({q["status"] for q in self.onair.queue()}, set())                  # both played
        await self.tick(st)                                               # queue empty after a song -> talk
        await self.tick(st)
        self.assertEqual([i.kind for i in st.playout.items], ["program_talk"])
        self.assertEqual(len(st.renderer.calls), 2)

    async def test_talk_now_command_and_mute(self):
        st = self.make()
        await self.tick(st)
        await self.tick(st)
        self.finish_current(st)
        await self.tick(st)                                               # waiting
        (self.tmp / "commands").mkdir(exist_ok=True)
        (self.tmp / "commands" / "1_talk_now.json").write_text('{"cmd": "talk_now"}')
        await self.tick(st)
        await self.tick(st)
        self.assertEqual([i.kind for i in st.playout.items], ["program_talk"])
        self.finish_current(st)
        (self.tmp / "MUTE_RJ").touch()                                    # muted: songs only
        song = self.onair.songs()[0]
        self.onair.add(song["id"], program_slug=None, actor="admin")
        await self.tick(st)
        self.assertEqual([i.kind for i in st.playout.items], ["plain"])
        self.finish_current(st)
        self.assertEqual(await self.tick(st), "idle")                     # muted: no talk after the song
        self.assertEqual(len(st.playout.items), 0)

    async def test_failed_talk_falls_back_to_songs_without_retrying(self):
        st = self.make(renderer=TalkRenderer(fail=True))
        song = self.onair.songs()[0]
        self.onair.add(song["id"], program_slug=None, actor="admin")
        await self.tick(st)                                               # talk renders ... and fails
        self.assertEqual(await self.tick(st), "filled")                   # -> the picked song instead
        self.assertEqual([i.kind for i in st.playout.items], ["plain"])
        self.assertEqual(len(st.renderer.calls), 1)                       # tried once, not in a loop
        self.assertEqual(await self.tick(st), "idle")                     # still no retry while the song plays
        self.assertEqual(len(st.renderer.calls), 1)

    async def test_next_talk_is_prepared_while_the_last_song_plays(self):
        st = self.make()
        await self.tick(st)
        await self.tick(st)
        self.finish_current(st)
        self.onair.add(self.onair.songs()[0]["id"], program_slug=None, actor="rj")
        await self.tick(st)                                               # song pushed
        st.playout.now_playing = lambda: st.playout.items[0]
        st.playout.queued_items = lambda: []                              # the song is on air, nothing after it
        await self.tick(st)                                               # song on air, queue empty -> prepare
        st._sel_collect()
        self.assertIsNotNone(st._sel_prepared)
        calls = len(st.renderer.calls)
        st.playout.now_playing = lambda: None
        st.playout.queued_items = lambda: st.playout.items
        self.finish_current(st)
        self.assertEqual(await self.tick(st), "filled")                   # prepared talk goes straight on air
        self.assertEqual(len(st.renderer.calls), calls)
        self.assertEqual([i.kind for i in st.playout.items], ["program_talk"])


class FolderFlowTests(_FlowBase):
    """A program with a music folder: AI talk, then random songs from the folder, a talk every N songs;
    songs picked in the console go first."""

    def make_folder(self, every=2):
        from programs.registry import Program
        st = self.make()
        prog = Program(id="kadhal", name="Kadhal Nila", persona="rj_nila", voice="nila_ta", music_folder="love",
                       talk_every_n_songs=every)
        st._program = lambda t: prog
        return st

    async def test_random_folder_songs_and_a_talk_every_n_songs(self):
        st = self.make_folder(every=2)
        love = {s["path"] for s in self.onair.songs(folder="love")}
        await self.tick(st)
        await self.tick(st)
        self.assertEqual([i.kind for i in st.playout.items], ["program_talk"])
        kinds = []
        for _ in range(7):
            self.finish_current(st)
            await self.tick(st)
            if not st.playout.items:                          # talk rendering: next tick pushes it
                await self.tick(st)
            it = st.playout.items[0]
            kinds.append(it.kind)
            if it.kind == "plain":
                self.assertIn(str(it.path).replace("\\", "/"), {x.replace("\\", "/") for x in love})
                self.assertEqual(it.info.get("auto_folder"), "love")
                self.assertNotIn("queue_id", it.info)
        self.assertEqual(kinds, ["plain", "plain", "program_talk", "plain", "plain", "program_talk", "plain"])

    async def test_picked_songs_go_before_random_ones_and_count_towards_the_talk(self):
        st = self.make_folder(every=2)
        await self.tick(st)
        await self.tick(st)                                   # talk
        hit = self.onair.songs(folder="hits")[0]
        q = self.onair.add(hit["id"], program_slug="kadhal", actor="rj")
        self.finish_current(st)
        await self.tick(st)
        self.assertEqual(st.playout.items[0].info.get("queue_id"), q["id"])   # the pick, not a random song
        self.finish_current(st)
        await self.tick(st)
        self.assertEqual(st.playout.items[0].info.get("auto_folder"), "love")
        self.finish_current(st)
        await self.tick(st)
        await self.tick(st)
        self.assertEqual(st.playout.items[0].kind, "program_talk")             # 2 songs -> talk

    async def test_empty_folder_falls_back_to_waiting(self):
        from programs.registry import Program
        st = self.make()
        st._program = lambda t: Program(id="m", name="Melody", persona="rj_nila", voice="nila_ta",
                                        music_folder="melody")
        await self.tick(st)
        await self.tick(st)
        self.finish_current(st)
        self.assertEqual(await self.tick(st), "idle")         # no songs in the folder: bed, nothing pushed
        self.assertEqual(self.onair.get_state()["state"], "waiting")


@unittest.skipUnless(HAVE_API, "fastapi missing")
class OnAirApiTests(ApiTestBase):
    def setUp(self):
        super().setUp()
        shutil.copyfile(STATION_PROGRAMS, self.content / "programs.yaml")
        music = make_music(self.data / "music")
        scan(music, self.store.engine)
        self._now = ap._station_now
        ap._station_now = lambda ctx: dt.datetime(2026, 11, 27, 12, 30)   # Fri: chinnanjiru_kiliye (RJ JANET)
        self.addCleanup(setattr, ap, "_station_now", self._now)

    def test_state_queue_talk_skip_as_admin(self):
        st = self.c.get("/api/admin/onair/state", headers=AUTH).json()
        self.assertEqual(st["program"]["id"], "chinnanjiru_kiliye")
        self.assertTrue(st["can_control"])
        lib = self.c.get("/api/admin/onair/songs?folder=love", headers=AUTH).json()
        self.assertEqual(len(lib["songs"]), 2)
        self.assertIn("love", [f["folder"] for f in lib["folders"]])
        r = self.c.post("/api/admin/onair/queue", json={"track_id": lib["songs"][0]["id"]}, headers=AUTH)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["program"], "chinnanjiru_kiliye")
        self.assertEqual(len(self.c.get("/api/admin/onair/state", headers=AUTH).json()["queue"]), 1)
        self.assertEqual(self.c.delete(f"/api/admin/onair/queue/{r.json()['id']}", headers=AUTH).status_code, 200)
        self.assertEqual(self.c.post("/api/admin/onair/queue", json={"track_id": 99999}, headers=AUTH).status_code, 404)
        self.assertEqual(self.c.post("/api/admin/onair/talk", headers=AUTH).status_code, 200)
        self.assertEqual(self.c.post("/api/admin/onair/skip", headers=AUTH).status_code, 200)
        cmds = sorted(p.name for p in (self.data / "commands").glob("*.json"))
        self.assertTrue(any("talk_now" in c for c in cmds) and any("skip" in c for c in cmds))

    def test_rj_controls_only_their_own_program(self):
        rj = auth.create_user(self.ctx, email="janet@radio.fm", name="Janet", role="rj", password="Passw0rd-long!",
                              actor="test", must_change_password=False)
        other = auth.create_user(self.ctx, email="usha@radio.fm", name="Usha", role="rj", password="Passw0rd-long!",
                                 actor="test", must_change_password=False)
        listing = self.c.get("/api/admin/programs", headers=AUTH).json()
        self.assertEqual({u["email"] for u in listing["rj_users"]}, {"janet@radio.fm", "usha@radio.fm"})
        prog = next(p for p in listing["programs"] if p["id"] == "chinnanjiru_kiliye")
        body = {k: prog[k] for k in ("name", "host", "description", "enabled", "schedule")}
        r = self.c.put("/api/admin/programs/chinnanjiru_kiliye", json={**body, "rj_user_id": rj["id"]}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["program"]["rj_user_id"], rj["id"])
        bad = self.c.put("/api/admin/programs/chinnanjiru_kiliye", json={**body, "rj_user_id": 424242}, headers=AUTH)
        self.assertEqual(bad.status_code, 422)
        song = self.c.get("/api/admin/onair/songs", headers=AUTH).json()["songs"][0]

        from fastapi.testclient import TestClient
        for email, allowed in (("janet@radio.fm", True), ("usha@radio.fm", False)):
            cl = TestClient(self.app)
            self.addCleanup(cl.close)
            self.assertEqual(cl.post("/api/auth/login", json={"email": email, "password": "Passw0rd-long!"},
                                     headers=CSRF).status_code, 200)
            st = cl.get("/api/admin/onair/state", headers=CSRF).json()
            self.assertEqual(st["can_control"], allowed, email)
            r = cl.post("/api/admin/onair/queue", json={"track_id": song["id"]}, headers=CSRF)
            self.assertEqual(r.status_code, 201 if allowed else 403, (email, r.text))
            self.assertEqual(cl.get("/api/admin/programs", headers=CSRF).status_code, 403)   # RJ: on air only
        self.assertEqual(other["role"], "rj")

    def test_script_get_put_reset_default(self):
        r = self.c.get("/api/admin/programs/kadhal_nila/script", headers=AUTH).json()
        self.assertEqual(r["source"], "built-in")
        self.assertIn("program_name", r["variables"])
        body = {"guidance": "Talk about love songs and the evening mood in {program_name}.", "tone": "romantic",
                "language_style": "tanglish"}
        r = self.c.put("/api/admin/programs/kadhal_nila/script", json=body, headers=AUTH)
        self.assertEqual((r.status_code, r.json()["source"], r.json()["language_style"]), (200, "program", "tanglish"))
        self.assertEqual(self.c.put("/api/admin/programs/kadhal_nila/script", json={**body, "language_style": "x"},
                                    headers=AUTH).status_code, 422)
        self.assertEqual(self.c.put("/api/admin/programs/nope/script", json=body, headers=AUTH).status_code, 404)
        self.assertEqual(self.c.delete("/api/admin/programs/kadhal_nila/script", headers=AUTH).json()["source"],
                         "built-in")
        self.c.put("/api/admin/scripts/default", json=body, headers=AUTH)
        self.assertEqual(self.c.get("/api/admin/programs/kadhal_nila/script", headers=AUTH).json()["source"], "default")

    def test_script_text_preview_uses_the_guidance(self):
        body = {"guidance": "Welcome everyone to {program_name}; talk about the weekend.", "tone": "warm",
                "language_style": "english"}
        r = self.c.post("/api/admin/programs/kadhal_nila/script/preview", json=body, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertTrue(d["text"])
        self.assertIn("Welcome everyone to", d["guidance_used"])
        self.assertNotIn("{program_name}", d["guidance_used"])

    def test_program_music_folder_and_talk_every(self):
        listing = self.c.get("/api/admin/programs", headers=AUTH).json()
        self.assertIn("love", [f["folder"] for f in listing["music_folders"]])
        prog = next(p for p in listing["programs"] if p["id"] == "kadhal_nila")
        body = {k: prog[k] for k in ("name", "host", "description", "enabled", "schedule")}
        r = self.c.put("/api/admin/programs/kadhal_nila", headers=AUTH,
                       json={**body, "music_folder": "Love", "talk_every_n_songs": 4})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["program"]["music_folder"], r.json()["program"]["talk_every_n_songs"]), ("love", 4))
        self.assertEqual(self.c.put("/api/admin/programs/kadhal_nila", headers=AUTH,
                                    json={**body, "talk_every_n_songs": 0}).status_code, 422)
        r = self.c.put("/api/admin/programs/kadhal_nila", headers=AUTH, json={**body, "music_folder": ""})
        self.assertEqual(r.json()["program"]["music_folder"], "")

    def test_airjs_and_songs_lists(self):
        d = self.c.get("/api/admin/airjs", headers=AUTH).json()["airjs"]
        nila = next(a for a in d if a["id"] == "rj_nila")
        self.assertEqual((nila["name"], nila["gender"]), ("RJ Nila", "female"))
        self.assertIn("ta-IN-PallaviNeural", [v["voice"] for v in nila["voices"]])
        self.assertIn("kadhal_nila", [p["id"] for p in nila["programs"]])
        self.assertTrue(nila["tone"])
        songs = self.c.get("/api/admin/songs?folder=love", headers=AUTH).json()
        self.assertEqual(len(songs["songs"]), 2)

    def test_rj_sees_and_edits_only_their_own_scripts(self):
        rj = auth.create_user(self.ctx, email="sumi@radio.fm", name="Sumi", role="rj", password="Passw0rd-long!",
                              actor="test", must_change_password=False)
        prog = next(p for p in self.c.get("/api/admin/programs", headers=AUTH).json()["programs"]
                    if p["id"] == "kadhal_nila")
        body = {k: prog[k] for k in ("name", "host", "description", "enabled", "schedule")}
        self.c.put("/api/admin/programs/kadhal_nila", json={**body, "rj_user_id": rj["id"]}, headers=AUTH)
        from fastapi.testclient import TestClient
        cl = TestClient(self.app)
        self.addCleanup(cl.close)
        cl.post("/api/auth/login", json={"email": "sumi@radio.fm", "password": "Passw0rd-long!"}, headers=CSRF)
        mine = cl.get("/api/admin/program-scripts", headers=CSRF).json()["programs"]
        self.assertEqual([p["id"] for p in mine], ["kadhal_nila"])
        script = {"guidance": "Talk about evening love songs in {program_name}.", "tone": "romantic",
                  "language_style": "tamil"}
        self.assertEqual(cl.put("/api/admin/programs/kadhal_nila/script", json=script, headers=CSRF).status_code, 200)
        self.assertEqual(cl.put("/api/admin/programs/mayakkum_isai/script", json=script, headers=CSRF).status_code, 403)
        self.assertEqual(cl.get("/api/admin/airjs", headers=CSRF).status_code, 403)   # AI RJs tab: admins only
        self.assertEqual(cl.get("/api/admin/songs", headers=CSRF).status_code, 200)    # Songs tab: RJs too
        self.assertEqual(cl.get("/api/admin/segments", headers=CSRF).status_code, 403)    # no script review
        self.assertGreater(len(self.c.get("/api/admin/program-scripts", headers=AUTH).json()["programs"]), 10)

    def test_rj_default_script_applies_only_to_their_programs(self):
        rj = auth.create_user(self.ctx, email="sumi2@radio.fm", name="Sumi", role="rj", password="Passw0rd-long!",
                              actor="test", must_change_password=False)
        listing = self.c.get("/api/admin/programs", headers=AUTH).json()["programs"]
        for pid in ("kadhal_nila", "thendral_gaanam"):
            prog = next(p for p in listing if p["id"] == pid)
            body = {k: prog[k] for k in ("name", "host", "description", "enabled", "schedule")}
            self.c.put(f"/api/admin/programs/{pid}", json={**body, "rj_user_id": rj["id"]}, headers=AUTH)
        own = {"guidance": "Own script for Thendral Gaanam only.", "tone": "warm", "language_style": "tamil",
               "emotion": "warm", "read_as_written": True}
        self.c.put("/api/admin/programs/thendral_gaanam/script?kind=intro", json=own, headers=AUTH)
        from fastapi.testclient import TestClient
        cl = TestClient(self.app)
        self.addCleanup(cl.close)
        cl.post("/api/auth/login", json={"email": "sumi2@radio.fm", "password": "Passw0rd-long!"}, headers=CSRF)
        mine = {"guidance": "Vanakkam from {rj_name}! Welcome to {program_name}.", "tone": "warm",
                "language_style": "tamil", "emotion": "warm", "read_as_written": True}
        r = cl.put("/api/admin/scripts/my-default?kind=intro", json=mine, headers=CSRF)
        self.assertEqual((r.status_code, r.json()["set"]), (200, True))
        kn = cl.get("/api/admin/programs/kadhal_nila/script?kind=intro", headers=CSRF).json()
        self.assertEqual((kn["source"], kn["guidance"], kn["read_as_written"]), ("rj-default", mine["guidance"], True))
        tg = cl.get("/api/admin/programs/thendral_gaanam/script?kind=intro", headers=CSRF).json()
        self.assertEqual(tg["source"], "program")                  # its own script still wins
        other = self.c.get("/api/admin/programs/mayakkum_isai/script?kind=intro", headers=AUTH).json()
        self.assertEqual(other["source"], "built-in")              # another RJ's / unassigned program: untouched
        self.assertEqual(cl.get("/api/admin/scripts/my-default?kind=link", headers=CSRF).json()["set"], False)
        self.assertEqual(cl.delete("/api/admin/scripts/my-default?kind=intro", headers=CSRF).status_code, 200)
        self.assertEqual(cl.get("/api/admin/programs/kadhal_nila/script?kind=intro", headers=CSRF).json()["source"],
                         "built-in")
        self.assertEqual(self.c.put("/api/admin/scripts/my-default?kind=intro", json=mine, headers=AUTH).status_code,
                         409)                                        # break-glass token: no personal defaults

    def test_rj_uploads_a_local_folder_and_scans_it(self):
        auth.create_user(self.ctx, email="up@radio.fm", name="Uma", role="rj", password="Passw0rd-long!",
                         actor="test", must_change_password=False)
        from fastapi.testclient import TestClient
        cl = TestClient(self.app)
        self.addCleanup(cl.close)
        cl.post("/api/auth/login", json={"email": "up@radio.fm", "password": "Passw0rd-long!"}, headers=CSRF)
        for rel in ("MySongs/Love/Rain Song.mp3", "MySongs/Hits/Party Song.mp3"):
            r = cl.post("/api/admin/songs/upload", headers=CSRF, data={"relpath": rel},
                        files={"file": (rel.split("/")[-1], b"ID3 fake mp3", "audio/mpeg")})
            self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["folder"], "hits")
        bad = cl.post("/api/admin/songs/upload", headers=CSRF, data={"relpath": "x/readme.txt"},
                      files={"file": ("readme.txt", b"hello", "text/plain")})
        self.assertEqual(bad.status_code, 415)
        evil = cl.post("/api/admin/songs/upload", headers=CSRF, data={"relpath": "../../../etc/evil.mp3"},
                       files={"file": ("evil.mp3", b"x", "audio/mpeg")})
        self.assertEqual(evil.status_code, 201)
        self.assertTrue(evil.json()["saved"].startswith("music_uploads/u"))       # stays in the RJ's folder
        rep = cl.post("/api/admin/songs/scan-uploads", headers=CSRF).json()
        self.assertEqual(rep["found"], 3)
        songs = {s["title"]: s for s in cl.get("/api/admin/songs", headers=CSRF).json()["songs"]}
        self.assertEqual((songs["Rain Song"]["folder"], songs["Rain Song"]["source"], songs["Rain Song"]["added_by"]),
                         ("love", "uploaded", "Uma"))
        self.assertEqual(songs["Kadhal Song"]["source"], "default")              # the station folder songs
        self.assertEqual(cl.post("/api/admin/onair/scan", headers=CSRF).status_code, 200)   # RJs may scan too

    def test_scan_endpoint(self):
        import os
        os.environ["MUSIC_DIR"] = str(self.data / "music")
        self.addCleanup(os.environ.pop, "MUSIC_DIR", None)
        r = self.c.post("/api/admin/onair/scan", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["found"], 4)


if __name__ == "__main__":
    unittest.main()
