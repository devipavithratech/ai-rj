"""Programs: the seeded station schedule, the YAML -> DB migration, programs CRUD in the DB
(/api/admin/programs) and the public schedule (/api/schedule)."""
from __future__ import annotations

import datetime as dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "tests"))

from demo_content import STATION_PROGRAMS, station_content  # noqa: E402
from models.store import Store  # noqa: E402
from programs.registry import ContentRegistry  # noqa: E402
from programs.repo import ProgramRepo  # noqa: E402
from test_api import AUTH, HAVE_API, ApiTestBase  # noqa: E402

if HAVE_API:
    import admin_programs as ap

TAMIL_NAME = "காலை வணக்கம்"      # a Tamil program name


def body(**kw):
    b = {"name": "Test Show", "host": "RJ Test", "schedule": [{"days": ["mon", "tue"], "start": "05:00", "end": "06:00"}]}
    b.update(kw)
    return b


class SeededScheduleTests(unittest.TestCase):
    """content/programs.yaml holds the station's real schedule (the migration's input)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.reg = ContentRegistry.load(station_content(cls.tmp / "content"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_registry_is_clean_and_has_the_station_shows(self):
        self.assertFalse([p for p in self.reg.validate() if p.startswith("program")])
        listed = [p for p in self.reg.programs if p.enabled and p.schedule]
        self.assertEqual(len(listed), 18)

    def test_active_program(self):
        at = lambda *a: self.reg.active_program(dt.datetime(*a))   # noqa: E731
        self.assertEqual(at(2026, 11, 27, 12, 30).host, "RJ JANET")            # Fri
        self.assertEqual(at(2026, 11, 29, 10, 15).id, "nanbargalin_viruppam")   # Sun
        self.assertEqual(at(2026, 11, 23, 10, 15).id, "enniya_thunika")         # Mon
        self.assertEqual(at(2026, 11, 28, 2, 0).id, "nallirvu_paadalgal")       # Sat 02:00
        self.assertEqual(at(2026, 11, 27, 5, 30).id, "all_day")                 # gap -> fallback
        self.assertEqual(at(2026, 11, 29, 10, 30).id, "nanbargalin_viruppam")   # disabled talk_hour never airs

    @unittest.skipUnless(HAVE_API, "fastapi missing")
    def test_public_schedule_matches_the_station_page(self):
        s = ap.build_schedule(self.reg, dt.datetime(2026, 11, 27, 12, 30))
        counts = {d["day"]: len(d["programs"]) for d in s["days"]}
        self.assertEqual(counts, {"sun": 9, "mon": 16, "tue": 16, "wed": 16, "thu": 16, "fri": 16, "sat": 12})
        self.assertEqual([d["day"] for d in s["days"]][0], "sun")
        self.assertEqual(s["now"]["id"], "chinnanjiru_kiliye")
        self.assertEqual((s["now"]["elapsed_s"], s["now"]["duration_s"]), (30 * 60, 60 * 60))   # 12:30 in 12-13
        night = ap.build_schedule(self.reg, dt.datetime(2026, 11, 28, 2, 0))["now"]          # overnight show
        self.assertEqual(night["id"], "nallirvu_paadalgal")
        self.assertTrue(0 < night["elapsed_s"] < night["duration_s"])
        live =[(d["day"], p["start"]) for d in s["days"] for p in d["programs"] if p["live"]]
        self.assertEqual(live, [("fri", "12:00")])
        self.assertIsNone(ap.build_schedule(self.reg, dt.datetime(2026, 11, 27, 5, 30))["now"])   # gap
        names = {p["id"] for d in s["days"] for p in d["programs"]}
        self.assertNotIn("all_day", names)
        self.assertNotIn("talk_hour", names)

    @unittest.skipUnless(HAVE_API, "fastapi missing")
    def test_next_change_is_the_next_program_boundary(self):
        at = lambda *a: ap.next_change_s(self.reg, dt.datetime(*a))   # noqa: E731
        self.assertEqual(at(2026, 11, 27, 12, 30), 30 * 60)           # Fri: 12-13 show ends at 13:00
        self.assertEqual(at(2026, 11, 27, 13, 15), 45 * 60)           # gap: 14:00 show starts
        self.assertEqual(at(2026, 11, 27, 23, 30), 90 * 60)           # 23:00 gap -> 01:00 next day
        self.assertEqual(at(2026, 11, 27, 4, 59, 30), 30)             # 05:00 end of the midnight show


class MigrationScriptTests(unittest.TestCase):
    """orchestrator/migrate_programs.py: validation, dry run, idempotent apply, round trip."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.content = station_content(self.tmp / "content")
        self.store = Store(self.tmp / "t.db")
        self.repo = ProgramRepo.from_store(self.store)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, programs):
        (self.content / "programs.yaml").write_text(yaml.safe_dump({"programs": programs}, allow_unicode=True),
                                                    encoding="utf-8")

    def test_validation_errors_abort_before_writing(self):
        from migrate_programs import migrate
        good = {"id": "ok", "name": "Ok", "persona": "rj_nila", "voice": "nila_ta",
                "schedule": [{"days": ["mon"], "start": "01:00", "end": "02:00"}]}
        cases = [
            {**good, "id": "Bad Id"},
            {**good, "schedule": [{"days": ["mon"], "start": "1 am", "end": "02:00"}]},
            {**good, "schedule": [{"days": ["xyz"], "start": "01:00", "end": "02:00"}]},
            {**good, "schedule": [{"days": ["mon"], "start": "02:00", "end": "02:00"}]},
            {**good, "persona": "nobody"},
            {**good, "voice": "no_voice"},
            {**good, "mode": "robot"},
        ]
        for bad in cases:
            self._write([good, bad])
            report = migrate(self.content, self.repo, apply=True)
            self.assertTrue(report["errors"], bad)
            self.assertEqual(self.repo.load_dicts(), [])
            self.assertFalse(self.repo.migrated())
        self._write([good, {**good}])                        # duplicate id
        self.assertIn("duplicate", " ".join(migrate(self.content, self.repo, apply=True)["errors"]))

    def test_dry_run_apply_idempotent_and_update(self):
        from migrate_programs import migrate
        dry = migrate(self.content, self.repo, apply=False)
        self.assertEqual((len(dry["created"]), dry["errors"]), (22, []))
        self.assertEqual(self.repo.load_dicts(), [])         # dry run writes nothing
        self.assertFalse(self.repo.migrated())
        first = migrate(self.content, self.repo, apply=True)
        self.assertEqual(len(first["created"]), 22)
        self.assertTrue(self.repo.migrated())
        rev = self.repo.rev()
        again = migrate(self.content, self.repo, apply=True)
        self.assertEqual((again["created"], again["updated"], len(again["unchanged"])), ([], [], 22))
        self.assertEqual(self.repo.rev(), rev)                # an idempotent run changes nothing
        # a program edited in the YAML is updated; one created only in the DB is left alone
        data = yaml.safe_load((self.content / "programs.yaml").read_text(encoding="utf-8"))
        data["programs"][0]["host"] = "RJ Changed"
        (self.content / "programs.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        self.repo.create({"id": "db_only", "name": "DB only", "persona": "rj_nila", "voice": "nila_ta",
                          "schedule": [{"days": ["mon"], "start": "05:00", "end": "06:00"}]}, "test")
        third = migrate(self.content, self.repo, apply=True)
        self.assertEqual((third["updated"], third["db_only"]), (["nallirvu_paadalgal"], ["db_only"]))
        self.assertEqual(self.repo.get("nallirvu_paadalgal")["host"], "RJ Changed")

    def test_round_trip_keeps_every_yaml_field_and_the_same_schedule(self):
        from migrate_programs import migrate, read_yaml
        migrate(self.content, self.repo, apply=True)
        yaml_progs = {p["id"]: p for p in read_yaml(self.content)[0]}
        talk = self.repo.get("talk_hour")
        self.assertEqual(talk["show"], yaml_progs["talk_hour"]["show"])
        self.assertEqual((talk["approval"], talk["enabled"]), ("required", False))
        reg_db = ContentRegistry.load(self.content, self.repo)
        reg_yaml = ContentRegistry.load(self.content)
        self.assertEqual(reg_db.programs_source, "db")
        for day in range(23, 30):                             # every hour of a week
            for h in range(24):
                t = dt.datetime(2026, 11, day, h, 30)
                self.assertEqual(reg_db.active_program(t).id, reg_yaml.active_program(t).id, t)

    def test_cli_exit_codes(self):
        import migrate_programs
        url = f"sqlite:///{(self.tmp / 'cli.db').as_posix()}"
        self.assertEqual(migrate_programs.main(["--content", str(self.content), "--db", url]), 0)
        self.assertEqual(migrate_programs.main(["--apply", "--content", str(self.content), "--db", url]), 0)
        self._write([{"id": "x", "persona": "nobody", "voice": "nila_ta", "schedule": []}])
        self.assertEqual(migrate_programs.main(["--apply", "--content", str(self.content), "--db", url]), 1)


class ProgramsApiTests(ApiTestBase):
    """Programs live in the DB: migrated from programs.yaml on first use (PROGRAMS_AUTO_MIGRATE)."""

    def setUp(self):
        super().setUp()
        shutil.copyfile(STATION_PROGRAMS, self.content / "programs.yaml")   # the input of the migration

    def repo(self):
        return ProgramRepo.from_store(self.store)

    def programs(self):
        return self.repo().load_dicts()

    def test_first_use_migrates_programs_yaml_into_the_db(self):
        self.assertFalse(self.repo().migrated())
        r = self.c.get("/api/admin/programs", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["source"], "db")
        self.assertTrue(self.repo().migrated())
        self.assertEqual(len(self.programs()), 22)
        st = self.c.get("/api/admin/programs/migration", headers=AUTH).json()
        self.assertEqual((st["source"], st["programs_in_db"], st["yaml_changed_since_migration"]), ("db", 22, False))

    def test_list_hides_the_fallback_and_reports_the_overlaps(self):
        r = self.c.get("/api/admin/programs", headers=AUTH)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        ids = [p["id"] for p in d["programs"]]
        self.assertNotIn("all_day", ids)
        self.assertEqual(d["fallback"]["id"], "all_day")
        self.assertEqual(len(d["overlaps"]), 6)               # Mon-Fri 21:00 + Sat 20:00
        self.assertIn("nila_ta", d["voices"])

    def test_create_update_delete(self):
        r = self.c.post("/api/admin/programs", json=body(name=TAMIL_NAME), headers=AUTH)
        self.assertEqual(r.status_code, 201, r.text)
        pid = r.json()["program"]["id"]
        self.assertTrue(pid.startswith("program"))           # Tamil name -> generated id
        created = next(p for p in self.programs() if p["id"] == pid)
        self.assertEqual(created["name"], TAMIL_NAME)
        self.assertEqual(created["voice"], "nila_ta")
        reg = ContentRegistry.load(self.content, self.repo())
        self.assertEqual(reg.programs_source, "db")
        self.assertEqual(reg.active_program(dt.datetime(2026, 11, 23, 5, 30)).id, pid)        # Mon 05:30
        self.assertEqual(reg.active_program(dt.datetime(2026, 11, 23, 7, 30)).id, "all_day")  # gap -> fallback

        r = self.c.put(f"/api/admin/programs/{pid}", headers=AUTH, json=body(
            name=TAMIL_NAME, host="RJ New", enabled=False,
            schedule=[{"days": ["sun"], "start": "7:00", "end": "08:00"}]))
        self.assertEqual(r.status_code, 200, r.text)
        p = next(p for p in self.programs() if p["id"] == pid)
        self.assertEqual((p["host"], p["enabled"], p["schedule"]),
                         ("RJ New", False, [{"days": ["sun"], "start": "07:00", "end": "08:00"}]))
        self.assertEqual(p["persona"], "rj_nila")             # untouched keys kept
        self.assertTrue(reg.reload_if_changed())              # the registry follows the DB revision

        self.assertEqual(self.c.delete(f"/api/admin/programs/{pid}", headers=AUTH).status_code, 200)
        self.assertNotIn(pid, [p["id"] for p in self.programs()])
        self.assertEqual(self.c.get(f"/api/admin/programs/{pid}", headers=AUTH).status_code, 404)
        actions = [a["action"] for a in self.c.get("/api/admin/audit", headers=AUTH).json()]
        for a in ("programs.migrate", "program.create", "program.update", "program.delete"):
            self.assertIn(a, actions)

    def test_untouched_program_keys_survive_an_edit(self):
        self.c.get("/api/admin/programs", headers=AUTH)        # migrate
        r = self.c.put("/api/admin/programs/kadhal_nila", headers=AUTH, json=body(name="Kadhal Nila"))
        self.assertEqual(r.status_code, 200, r.text)
        p = next(p for p in self.programs() if p["id"] == "kadhal_nila")
        self.assertEqual((p["clock"], p["bed"], p["language"]), ("default_hour", "warm", "Tamil"))

    def test_overlap_is_saved_with_a_warning(self):
        r = self.c.post("/api/admin/programs", headers=AUTH, json=body(
            name="Clash", schedule=[{"days": ["fri"], "start": "12:30", "end": "13:30"}]))
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(r.json()["overlaps"]), 1)
        self.assertIn("Fri 12:30-13:00", r.json()["overlaps"][0])

    def test_validation(self):
        bad = [body(name=""), body(schedule=[]), body(schedule=[{"days": ["xyz"], "start": "01:00", "end": "02:00"}]),
               body(schedule=[{"days": ["mon"], "start": "25:00", "end": "02:00"}]),
               body(schedule=[{"days": ["mon"], "start": "02:00", "end": "02:00"}]),
               body(voice="no_such_voice"), body(id="Bad Id!"), body(mode="robot")]
        for b in bad:
            r = self.c.post("/api/admin/programs", json=b, headers=AUTH)
            self.assertIn(r.status_code, (409, 422), b)
        self.assertEqual(self.c.post("/api/admin/programs", json=body(id="kadhal_nila"), headers=AUTH).status_code, 409)

    def test_overnight_window(self):
        r = self.c.post("/api/admin/programs", headers=AUTH, json=body(
            name="Late Night", schedule=[{"days": ["sun"], "start": "23:00", "end": "01:30"}]))
        self.assertEqual(r.status_code, 201)
        # Sun 23:00 - Mon 01:30 overlaps the 01:00 midnight show on Monday
        self.assertTrue(any("Mon 01:00-01:30" in o for o in r.json()["overlaps"]))

    def test_fallback_cannot_be_edited_or_deleted(self):
        self.assertEqual(self.c.delete("/api/admin/programs/all_day", headers=AUTH).status_code, 409)
        self.assertEqual(self.c.put("/api/admin/programs/all_day", json=body(), headers=AUTH).status_code, 409)

    def test_public_schedule_endpoint_reads_the_db(self):
        r = self.c.get("/api/schedule")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(len(d["days"]), 7)
        self.assertEqual(d["timezone"], "Asia/Kolkata")
        self.c.post("/api/admin/programs", headers=AUTH, json=body(
            name="DB Only Show", schedule=[{"days": ["wed"], "start": "03:00", "end": "04:00"}]))
        wed = next(x for x in self.c.get("/api/schedule").json()["days"] if x["day"] == "wed")
        self.assertIn("DB Only Show", [p["name"] for p in wed["programs"]])
        small = self.c.get("/api/schedule?view=now").json()           # what the player polls: no week
        self.assertEqual(set(small), {"timezone", "now", "today", "next_change_s", "updated"})
        self.assertGreater(small["next_change_s"], 0)
        self.assertEqual(self.c.get("/api/schedule?view=bogus").status_code, 422)

    def test_programs_yaml_is_read_only_after_the_migration(self):
        before = (self.content / "programs.yaml").read_text(encoding="utf-8")
        self.c.post("/api/admin/programs", json=body(), headers=AUTH)
        self.assertEqual((self.content / "programs.yaml").read_text(encoding="utf-8"), before)   # legacy untouched
        r = self.c.put("/api/admin/content/file?path=programs.yaml", json={"content": before}, headers=AUTH)
        self.assertEqual(r.status_code, 409)

    def test_migration_endpoint_dry_run_and_idempotent_apply(self):
        r = self.c.post("/api/admin/programs/migration", headers=AUTH)            # dry run
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["apply"], len(r.json()["created"])), (False, 22))
        self.assertFalse(self.repo().migrated())                                  # nothing written
        r = self.c.post("/api/admin/programs/migration?apply=true", headers=AUTH)
        self.assertEqual(len(r.json()["created"]), 22)
        r = self.c.post("/api/admin/programs/migration?apply=true", headers=AUTH)
        self.assertEqual((len(r.json()["created"]), len(r.json()["unchanged"])), (0, 22))


if __name__ == "__main__":
    unittest.main()
