"""Persona versions + A/B selection (ENG-061): registry loading/validation, deterministic split,
station wiring (version recorded on the segment row, hot reload), PersonaLLM system prompt, admin API.
python -m pytest -q tests/test_persona_versions.py   (no network)."""
import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "tests"))
from demo_content import demo_content  # noqa: E402
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from programs.registry import ContentRegistry  # noqa: E402

MON_14 = dt.datetime(2026, 10, 12, 14, 0, 0)    # all_day (approval: auto)


def add_v2(content: Path, *, tone="dry, deadpan, understated", name=None) -> None:
    base = yaml.safe_load((content / "personas" / "rj_nila.yaml").read_text(encoding="utf-8"))
    base.update(version="v2", based_on="v1", tone=tone, catchphrases=["Keep it locked, keep it calm"])
    if name:
        base["name"] = name
    (content / "personas" / "rj_nila@v2.yaml").write_text(yaml.safe_dump(base, sort_keys=False), encoding="utf-8")


def set_program(content: Path, prog_id: str, **keys) -> None:
    data = yaml.safe_load((content / "programs.yaml").read_text(encoding="utf-8"))
    for p in data["programs"]:
        if p["id"] == prog_id:
            for k, v in keys.items():
                if v is None:
                    p.pop(k, None)
                else:
                    p[k] = v
    (content / "programs.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class RegistryVersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.content = demo_content(self.tmp / "content")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_base_file_is_v1_and_versions_load_without_replacing_it(self):
        add_v2(self.content)
        reg = ContentRegistry(self.content)
        self.assertEqual(sorted(reg.persona_versions["rj_nila"]), ["v1", "v2"])
        self.assertEqual(reg.personas["rj_nila"].version, "v1")            # base is still the plain file
        prog = reg.program("all_day")
        self.assertNotIn("deadpan", reg.system_prompt(prog))
        self.assertIn("deadpan", reg.system_prompt(prog, "v2"))
        self.assertEqual(reg.persona_version_for(prog, "x"), "v1")
        self.assertEqual([e for e in reg.validate() if "persona" in e], [])

    def test_pinned_version_and_deterministic_ab_split(self):
        add_v2(self.content)
        set_program(self.content, "all_day", persona_version="v2")
        reg = ContentRegistry(self.content)
        prog = reg.program("all_day")
        self.assertEqual(reg.persona_version_for(prog, "a"), "v2")
        self.assertIn("deadpan", reg.system_prompt(prog))                  # pinned version is the default
        set_program(self.content, "all_day", persona_version=None, persona_ab={"v1": 50, "v2": 50})
        reg.reload()
        prog = reg.program("all_day")
        keys = [(MON_14 + dt.timedelta(minutes=3 * i)).isoformat() for i in range(400)]
        picks = [reg.persona_version_for(prog, k) for k in keys]
        self.assertEqual(picks, [reg.persona_version_for(prog, k) for k in keys])      # deterministic
        share = Counter(picks)["v2"] / len(picks)
        self.assertTrue(0.4 < share < 0.6, share)
        set_program(self.content, "all_day", persona_ab={"v1": 0, "v2": 1})
        reg.reload()
        self.assertEqual({reg.persona_version_for(reg.program("all_day"), k) for k in keys}, {"v2"})

    def test_validation_catches_bad_versions(self):
        add_v2(self.content)
        set_program(self.content, "all_day", persona_version="v9", persona_ab={"v1": 50, "v7": 50})
        errs = ContentRegistry(self.content).validate()
        self.assertTrue(any("unknown persona version 'v9'" in e for e in errs), errs)
        self.assertTrue(any("unknown version 'v7'" in e for e in errs), errs)
        bad = yaml.safe_load((self.content / "personas" / "rj_nila@v2.yaml").read_text(encoding="utf-8"))
        bad["version"] = "v3"
        (self.content / "personas" / "rj_nila@v2.yaml").write_text(yaml.safe_dump(bad), encoding="utf-8")
        set_program(self.content, "all_day", persona_version=None, persona_ab=None)
        errs = ContentRegistry(self.content).validate()
        self.assertTrue(any("does not match the file name" in e for e in errs), errs)


class PersonaLLMTests(unittest.TestCase):
    def test_system_prompt_follows_the_segment_version(self):
        from llm.factory import PersonaLLM
        with tempfile.TemporaryDirectory() as tmp:
            content = demo_content(Path(tmp) / "content")
            add_v2(content)
            reg = ContentRegistry(content)

            class Capture:
                name = "anthropic"

                def __init__(self):
                    self.systems = []

                def generate(self, ctx, max_words, feedback=None, system=None):
                    self.systems.append(system)
                    return {"text": "Hi.", "used_facts": []}

            inner = Capture()
            llm = PersonaLLM(inner, reg)
            llm.generate({"program": {"id": "all_day", "persona_version": "v2"}}, 20)
            llm.generate({"program": {"id": "all_day", "persona_version": "v1"}}, 20)
            llm.generate({"program": {"id": "all_day"}}, 20)
            self.assertIn("deadpan", inner.systems[0])
            self.assertNotIn("deadpan", inner.systems[1])
            self.assertNotIn("deadpan", inner.systems[2])


class StationVersionTests(unittest.IsolatedAsyncioTestCase):
    async def test_ab_split_is_recorded_per_segment_and_switch_applies_without_restart(self):
        from test_station_programs import make
        with tempfile.TemporaryDirectory() as tmp:
            st = make(tmp, MON_14, preload=0.0, target=6000)
            content = Path(tmp) / "content"
            try:
                add_v2(content, name="RJ Nila (B)")
                set_program(content, "all_day", persona_ab={"v1": 50, "v2": 50})
                st.registry.reload()
                while await st.tick() != "idle":
                    pass
                segs = st.store.segments(limit=500)
                self.assertTrue(len(segs) >= 6, len(segs))
                versions = [s["context"]["program"]["persona_version"] for s in segs]
                self.assertEqual({s["info"]["persona_version"] for s in segs}, set(versions))
                self.assertEqual(set(versions), {"v1", "v2"}, Counter(versions))
                for s in segs:                                       # persona name follows the version
                    want = "RJ Nila (B)" if s["context"]["program"]["persona_version"] == "v2" else "RJ Nila"
                    self.assertEqual(s["context"]["persona_name"], want)
                seen = {s["id"] for s in segs}
                set_program(content, "all_day", persona_ab=None, persona_version="v2")
                st.playout.items.clear()
                while await st.tick() != "idle":                      # tick() hot-reloads changed content
                    pass
                new = [s for s in st.store.segments(limit=500) if s["id"] not in seen]
                self.assertTrue(new)
                self.assertEqual({s["context"]["program"]["persona_version"] for s in new}, {"v2"})
            finally:
                st.close()


try:
    from fastapi.testclient import TestClient  # noqa: F401
    from test_api import AUTH, ApiTestBase
    HAVE_API = True
except ImportError:
    HAVE_API = False


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class PersonaApiTests(ApiTestBase if HAVE_API else unittest.TestCase):
    def test_create_edit_select_ab_and_stats(self):
        r = self.c.get("/api/admin/personas", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        nila = next(p for p in r.json()["personas"] if p["id"] == "rj_nila")
        self.assertEqual([v["version"] for v in nila["versions"]], ["v1"])
        r = self.c.post("/api/admin/personas/rj_nila/versions", json={"notes": "calmer tone test"}, headers=AUTH)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["version"], "v2")
        text = (self.content / "personas" / "rj_nila@v2.yaml").read_text(encoding="utf-8")
        self.assertIn("# Persona Bible", text)                                    # comments kept
        d = yaml.safe_load(text)
        self.assertEqual((d["id"], d["version"], d["based_on"], d["notes"]), ("rj_nila", "v2", "v1", "calmer tone test"))
        self.assertEqual(self.c.post("/api/admin/personas/rj_nila/versions", json={"version": "v2"},
                                     headers=AUTH).status_code, 409)
        self.assertEqual(self.c.post("/api/admin/personas/rj_nila/versions", json={"version": "../x"},
                                     headers=AUTH).status_code, 400)
        # edit the new version through the normal content editor (validated + backed up)
        r = self.c.put("/api/admin/content/file?path=personas/rj_nila@v2.yaml",
                       json={"content": text.replace("tone: warm, upbeat", "tone: dry, deadpan")}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        # A/B 50/50 on one program: saved in the DB (programs are migrated there on first use)
        from programs.repo import ProgramRepo
        repo = ProgramRepo.from_store(self.store)
        yaml_before = (self.content / "programs.yaml").read_text(encoding="utf-8")
        r = self.c.put("/api/admin/programs/all_day/persona", json={"ab": {"v1": 50, "v2": 50}}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["saved"], "database")
        self.assertEqual((self.content / "programs.yaml").read_text(encoding="utf-8"), yaml_before)   # legacy untouched
        prog = repo.get("all_day")
        self.assertEqual(prog["persona_ab"], {"v1": 50, "v2": 50})
        self.assertNotIn("persona_version", prog)
        listing = self.c.get("/api/admin/personas", headers=AUTH).json()
        self.assertEqual(next(p for p in listing["programs"] if p["id"] == "all_day")["mode"], "ab")
        self.assertEqual(listing["problems"], [e for e in listing["problems"] if "persona" not in e])
        # invalid selections are refused and change nothing
        for body in ({"ab": {"v1": 100}}, {"version": "v9"}, {"ab": {"v1": 50, "v9": 50}}):
            self.assertEqual(self.c.put("/api/admin/programs/all_day/persona", json=body, headers=AUTH).status_code,
                             422, body)
        self.assertEqual(self.c.put("/api/admin/programs/nope/persona", json={"version": "v1"},
                                    headers=AUTH).status_code, 404)
        # pin v2, then back to the base file
        self.c.put("/api/admin/programs/all_day/persona", json={"version": "v2"}, headers=AUTH)
        prog = repo.get("all_day")
        self.assertEqual((prog.get("persona_version"), prog.get("persona_ab")), ("v2", None))
        self.c.put("/api/admin/programs/all_day/persona", json={"version": "v1"}, headers=AUTH)
        self.assertNotIn("persona_version", repo.get("all_day"))
        actions = [a["action"] for a in self.store.audit_log()]
        for a in ("persona.version.create", "persona.selection", "content.save"):
            self.assertIn(a, actions)
        # stats grouped by version
        for ver in ("v1", "v2", "v2"):
            self.store.create_segment("link", "Hello there friends.", program="all_day", status="approved",
                                      context={"program": {"id": "all_day", "persona_version": ver}},
                                      info={"persona_version": ver})
        rows = self.c.get("/api/admin/personas/ab-stats?program=all_day", headers=AUTH).json()["rows"]
        self.assertEqual({r["persona_version"]: r["segments"] for r in rows}, {"v1": 1, "v2": 2})
        self.assertEqual(self.c.get("/api/admin/personas").status_code, 401)


if __name__ == "__main__":
    unittest.main()
