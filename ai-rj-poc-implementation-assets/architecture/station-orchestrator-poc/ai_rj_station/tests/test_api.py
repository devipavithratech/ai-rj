"""Tests for the FastAPI service (api/). No network: Icecast polling and the purge loop are off,
the Store is a temp SQLite file, DATA_DIR / CONTENT_DIR are temp directories.
Run: cd tests && python -m unittest test_api -v"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "api"))
os.environ["ANALYTICS_POLL"] = "0"
logging.getLogger("httpx").setLevel(logging.WARNING)

try:
    from fastapi.testclient import TestClient
    import app as api_app
    from api_state import Settings
    from models.store import Store
    HAVE_API = True
except ImportError as e:          # fastapi/httpx missing
    HAVE_API, IMPORT_ERROR = False, e

try:
    import guardrails.escalation  # noqa: F401
    HAVE_ESCALATION = True
except ImportError:
    HAVE_ESCALATION = False

TOKEN = "test-admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@unittest.skipUnless(HAVE_API, "fastapi/httpx not installed")
class ApiTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.content = self.tmp / "content"
        shutil.copytree(ROOT / "content", self.content)
        # content/programs.yaml is legacy (programs live in the DB) and may be commented out: tests start
        # from the station's schedule fixture, which the API migrates into the test DB on first use.
        shutil.copyfile(ROOT / "tests" / "data" / "programs_station.yaml", self.content / "programs.yaml")
        self.store = Store(self.tmp / "test.db")
        s = Settings.from_env(self.data, self.content)
        s.admin_token, s.internal_token, s.analytics_poll, s.requests_per_hour = TOKEN, "", False, 5
        s.telegram_secret, s.turnstile_secret, s.voice_asr = "tg-secret", "", ""
        self.settings = s
        self.app = api_app.create_app(store=self.store, settings=s, background=False)
        self.ctx = self.app.state.ctx
        self.c = TestClient(self.app)

    def tearDown(self):
        self.c.close()
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post_req(self, ip="1.1.1.1", **body):
        body = {"name": "Priya", "message": "Happy birthday to my sister!", **body}
        return self.c.post("/api/requests", json=body, headers={"X-Real-IP": ip})


class TestAuth(ApiTestBase):
    def test_admin_requires_token(self):
        self.assertEqual(self.c.get("/api/admin/status").status_code, 401)
        self.assertEqual(self.c.get("/api/admin/status", headers={"Authorization": "Bearer nope"}).status_code, 401)
        self.assertEqual(self.c.post("/api/admin/skip").status_code, 401)
        r = self.c.get("/api/admin/status", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("counts", r.json())

    def test_admin_disabled_without_token(self):
        self.ctx.settings.admin_token = ""
        self.assertEqual(self.c.get("/api/admin/status", headers=AUTH).status_code, 503)

    def test_public_endpoints(self):
        self.assertTrue(self.c.get("/api/health").json()["ok"])
        st = self.c.get("/api/station").json()
        self.assertEqual(st["name"], "AI-RJ Radio")
        self.assertIn("AI", st["disclosure_line"])
        self.assertEqual(st["streams"]["mp3"], "/live.mp3")
        self.assertIn("/api/requests", self.c.get("/openapi.json").json()["paths"])


class TestRequests(ApiTestBase):
    def test_intake_sanitizes_and_stays_pending(self):
        r = self.post_req(message="Call me on +91 98765 43210 <b>now</b> http://spam.example great show")
        self.assertEqual(r.status_code, 201, r.text)
        row = self.store.get_request(r.json()["id"])
        self.assertIn(row["status"], ("pending", "escalated"))
        for bad in ("98765", "<b>", "http", "spam.example"):
            self.assertNotIn(bad, row["message"])
        self.assertEqual(row["channel"], "web")

    def test_honeypot_stores_nothing(self):
        r = self.post_req(website="http://bot.example")
        self.assertEqual(r.status_code, 201)
        self.assertIsNone(r.json()["id"])
        self.assertEqual(self.store.requests(), [])

    def test_rate_limit(self):
        codes = [self.post_req(ip="9.9.9.9").status_code for _ in range(6)]
        self.assertEqual(codes[:5], [201] * 5)
        self.assertEqual(codes[5], 429)
        self.assertEqual(self.post_req(ip="8.8.8.8").status_code, 201)      # other listeners unaffected

    def test_empty_request_rejected(self):
        self.assertEqual(self.post_req(message="   ").status_code, 422)

    def test_consent_recorded(self):
        rid = self.post_req(consent=True).json()["id"]
        self.assertTrue(any(c["subject"] == f"request:{rid}" for c in self.store.consents()))

    @unittest.skipUnless(HAVE_ESCALATION, "guardrails.escalation not available")
    def test_self_harm_escalates_and_cannot_be_approved(self):
        r = self.post_req(message="I want to kill myself tonight, nobody cares")
        rid = r.json()["id"]
        self.assertEqual(r.json()["status"], "escalated")
        self.assertEqual(self.store.get_request(rid)["status"], "escalated")
        esc = self.c.get("/api/admin/escalations", headers=AUTH).json()
        self.assertTrue(any(e["ref_id"] == str(rid) for e in esc))
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid}/approve", headers=AUTH).status_code, 409)

    def test_moderation_flags_logged_when_available(self):
        try:
            import guardrails.moderation  # noqa: F401
        except ImportError:
            self.skipTest("guardrails.moderation not available")
        rid = self.post_req().json()["id"]
        self.assertTrue(self.store.moderation_events("request", rid))

    def test_admin_request_flow(self):
        rid = self.post_req().json()["id"]
        self.assertEqual(self.store.get_request(rid)["status"], "pending")
        lst = self.c.get("/api/admin/requests?status=pending", headers=AUTH).json()
        self.assertEqual([x["id"] for x in lst], [rid])
        r = self.c.patch(f"/api/admin/requests/{rid}", json={"message": "Happy birthday Anu <script>"},
                         headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("<script>", r.json()["message"])
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid}/approve", headers=AUTH).json()["status"],
                         "approved")
        rid2 = self.post_req(ip="2.2.2.2").json()["id"]
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid2}/reject", headers=AUTH).json()["status"],
                         "rejected")
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid2}/approve", headers=AUTH).status_code, 409)
        self.assertEqual(self.c.post("/api/admin/requests/9999/approve", headers=AUTH).status_code, 404)

    def test_voice_note(self):
        files = {"audio": ("note.webm", b"\x1aE\xdf\xa3" + b"0" * 2048, "audio/webm")}
        r = self.c.post("/api/requests/voice", files=files, data={"name": "Ravi"}, headers={"X-Real-IP": "3.3.3.3"})
        self.assertEqual(r.status_code, 201, r.text)
        row = self.store.get_request(r.json()["id"])
        self.assertEqual(row["channel"], "voice")
        self.assertTrue(Path(row["audio_path"]).exists())
        self.assertEqual(len(list((self.data / "voice_notes").iterdir())), 1)
        rid = row["id"]
        self.assertEqual(self.c.get(f"/api/admin/requests/{rid}/audio", headers=AUTH).status_code, 200)
        # no transcript yet -> cannot approve until a moderator types it
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid}/approve", headers=AUTH).status_code, 409)
        self.c.patch(f"/api/admin/requests/{rid}", json={"message": "Hello from Ravi"}, headers=AUTH)
        self.assertEqual(self.c.post(f"/api/admin/requests/{rid}/approve", headers=AUTH).status_code, 200)
        bad = {"audio": ("x.txt", b"hello" * 200, "text/plain")}
        self.assertEqual(self.c.post("/api/requests/voice", files=bad, headers={"X-Real-IP": "4.4.4.4"}).status_code,
                         415)
        big = {"audio": ("big.webm", b"0" * (2 * 1024 * 1024 + 10), "audio/webm")}
        self.assertEqual(self.c.post("/api/requests/voice", files=big, headers={"X-Real-IP": "5.5.5.5"}).status_code,
                         413)

    def test_telegram_webhook(self):
        upd = {"message": {"text": "Play something happy for Meena", "from": {"first_name": "Kavin"},
                           "chat": {"id": 42}}}
        self.assertEqual(self.c.post("/api/requests/telegram", json=upd).status_code, 401)
        r = self.c.post("/api/requests/telegram", json=upd,
                        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"})
        self.assertEqual(r.status_code, 200, r.text)
        row = self.store.get_request(r.json()["id"])
        self.assertEqual((row["channel"], row["name"]), ("telegram", "Kavin"))


class TestSegments(ApiTestBase):
    def test_approve_reject_edit_and_illegal_transition(self):
        sid = self.store.create_segment("link", "Here is Neon Monsoon!", status="pending_review",
                                        info={"program": "all_day"})
        lst = self.c.get("/api/admin/segments?status=pending_review", headers=AUTH).json()
        self.assertEqual([s["id"] for s in lst], [sid])
        r = self.c.post(f"/api/admin/segments/{sid}/edit", json={"script": "Coming up, Neon Monsoon."},
                        headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        seg = self.store.get_segment(sid)
        self.assertEqual(seg["script"], "Coming up, Neon Monsoon.")
        self.assertEqual(seg["status"], "pending_review")
        self.assertTrue(seg["info"]["needs_render"])
        self.assertEqual(seg["info"]["program"], "all_day")             # existing info kept
        self.assertEqual(seg["info"]["edited_by"], "admin")
        self.assertEqual(self.c.post(f"/api/admin/segments/{sid}/approve", headers=AUTH).json()["status"],
                         "approved")
        sid2 = self.store.create_segment("break", "x", status="pending_review")
        self.assertEqual(self.c.post(f"/api/admin/segments/{sid2}/reject", json={"note": "off brand"},
                                     headers=AUTH).json()["status"], "rejected")
        self.assertEqual(self.c.post(f"/api/admin/segments/{sid2}/approve", headers=AUTH).status_code, 409)
        self.assertEqual(self.c.post(f"/api/admin/segments/{sid2}/edit", json={"script": "y"},
                                     headers=AUTH).status_code, 409)
        self.assertEqual(self.c.post("/api/admin/segments/999/approve", headers=AUTH).status_code, 404)
        actions = [a["action"] for a in self.store.audit_log()]
        self.assertIn("segment.status", actions)

    def test_regenerate_with_feedback(self):
        sid = self.store.create_segment("link", "meh", status="pending_review")
        r = self.c.post(f"/api/admin/segments/{sid}/regenerate", json={"feedback": "more energy"}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        seg = self.store.get_segment(sid)
        self.assertEqual(seg["status"], "draft")
        self.assertEqual(seg["info"]["feedback"], "more energy")

    def test_audio_only_inside_data_dir(self):
        inside = self.data / "rendered" / "a.flac"
        inside.parent.mkdir()
        inside.write_bytes(b"fLaC" + b"0" * 100)
        outside = self.tmp / "secret.flac"
        outside.write_bytes(b"secret")
        s1 = self.store.create_segment("link", "a", status="pending_review", file=inside)
        s2 = self.store.create_segment("link", "b", status="pending_review", file=outside)
        r = self.c.get(f"/api/admin/segments/{s1}/audio", headers=AUTH)
        self.assertEqual((r.status_code, r.content[:4]), (200, b"fLaC"))
        self.assertEqual(self.c.get(f"/api/admin/segments/{s2}/audio", headers=AUTH).status_code, 404)


class TestControls(ApiTestBase):
    def test_safe_mode_file(self):
        f = self.data / "SAFE_MODE"
        self.assertTrue(self.c.post("/api/admin/safe-mode", json={"on": True}, headers=AUTH).json()["safe_mode"])
        self.assertTrue(f.exists())
        self.assertIn("airj_safe_mode 1", self.c.get("/metrics").text)
        self.c.post("/api/admin/safe-mode", json={"on": False}, headers=AUTH)
        self.assertFalse(f.exists())

    def test_command_files(self):
        self.c.post("/api/admin/skip", headers={**AUTH, "X-Actor": "devi"})
        self.c.post("/api/admin/reload-content", headers=AUTH)
        files = sorted((self.data / "commands").glob("*.json"))
        cmds = [json.loads(p.read_text()) for p in files]
        self.assertEqual(sorted(c["cmd"] for c in cmds), ["reload_content", "skip"])
        skip = next(c for c in cmds if c["cmd"] == "skip")
        self.assertEqual(skip["actor"], "admin:devi")
        self.assertIn("at", skip)
        self.assertTrue(all(p.name.split("_", 1)[0].isdigit() for p in files))

    def test_urgent_segment(self):
        r = self.c.post("/api/admin/urgent", json={"text": "Heavy rain alert: stay indoors."}, headers=AUTH)
        seg = self.store.get_segment(r.json()["id"])
        self.assertEqual((seg["kind"], seg["status"], seg["info"]["priority"]), ("urgent", "approved", "urgent"))


class TestContent(ApiTestBase):
    def test_put_rejects_broken_yaml_and_backs_up(self):
        files = self.c.get("/api/admin/content", headers=AUTH).json()["files"]
        self.assertIn("programs.yaml", [f["path"] for f in files])
        orig = self.c.get("/api/admin/content/file?path=station.yaml", headers=AUTH).json()["content"]
        r = self.c.put("/api/admin/content/file?path=station.yaml", json={"content": "name: [unclosed"},
                       headers=AUTH)
        self.assertEqual(r.status_code, 422)
        self.assertEqual((self.content / "station.yaml").read_text(encoding="utf-8"), orig)
        new = orig.replace("name: AI-RJ Radio", "name: Test FM")
        r = self.c.put("/api/admin/content/file?path=station.yaml", json={"content": new}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Test FM", (self.content / "station.yaml").read_text(encoding="utf-8"))
        backups = list((self.data / "content_history").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), orig)
        self.assertTrue(any(json.loads(p.read_text())["cmd"] == "reload_content"
                            for p in (self.data / "commands").glob("*.json")))
        self.assertEqual(self.c.get("/api/station").json()["name"], "Test FM")
        self.assertIn("content.save", [a["action"] for a in self.store.audit_log()])

    def test_put_rejects_semantic_error(self):
        progs = (self.content / "programs.yaml").read_text(encoding="utf-8")
        import yaml
        data = yaml.safe_load(progs)
        data["programs"][0]["persona"] = "nobody_here"
        r = self.c.put("/api/admin/content/file?path=programs.yaml", json={"content": yaml.safe_dump(data)},
                       headers=AUTH)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("unknown persona", json.dumps(r.json()))

    def test_path_traversal_blocked(self):
        for p in ("../secret.yaml", "station.py", "/etc/passwd"):
            self.assertIn(self.c.get(f"/api/admin/content/file?path={p}", headers=AUTH).status_code, (400, 404))

    def test_library_and_clocks(self):
        self.store.upsert_track({"path": "/m/a.flac", "title": "A", "artist": "B", "duration_s": 200,
                                 "licence": "CC-BY", "licence_expires": "2000-01-01"})
        lib = self.c.get("/api/admin/library", headers=AUTH).json()
        self.assertEqual(lib["tracks"][0]["licence_status"], "expired")
        clocks = self.c.get("/api/admin/clocks", headers=AUTH).json()
        self.assertIn("schedule", clocks["files"])


class TestNowPlayingMetricsPrivacy(ApiTestBase):
    def test_now_playing_post_get_sse(self):
        r = self.c.post("/internal/now-playing", json={"title": "Neon Monsoon", "artist": "X", "rj_kind": "link",
                                                       "rid": "7"})
        self.assertEqual(r.status_code, 200, r.text)
        np_ = self.c.get("/api/now-playing").json()
        self.assertEqual(np_["current"]["title"], "Neon Monsoon")
        self.assertTrue(np_["current"]["rj_talking"])
        self.assertEqual(len(np_["history"]), 1)
        with self.c.stream("GET", "/api/now-playing/stream?max_events=1") as s:
            self.assertTrue(s.headers["content-type"].startswith("text/event-stream"))
            body = "".join(s.iter_text())
        self.assertIn("event: now_playing", body)
        data = json.loads(body.split("data: ", 1)[1].split("\n", 1)[0])
        self.assertEqual(data["current"]["title"], "Neon Monsoon")
        with self.c.websocket_connect("/ws/nowplaying") as ws:
            self.assertEqual(ws.receive_json()["current"]["rid"], "7")

    def test_internal_token_enforced(self):
        self.ctx.settings.internal_token = "s3cret"
        self.assertEqual(self.c.post("/internal/now-playing", json={"title": "a"}).status_code, 401)
        self.assertEqual(self.c.post("/internal/now-playing", json={"title": "a"},
                                     headers={"X-Internal-Token": "s3cret"}).status_code, 200)

    def test_now_playing_falls_back_to_status_json(self):
        (self.data / "status.json").write_text(json.dumps({
            "updated": "2026-10-07T10:00:00", "now_playing": {"kind": "plain", "title": "Tidal Static",
                                                              "artist": "Y", "script": None}}))
        self.store.log_play(rid="5", kind="link", title="Glass Horizons", artist="Z")
        np_ = self.c.get("/api/now-playing").json()
        self.assertEqual(np_["current"]["title"], "Tidal Static")
        self.assertEqual(np_["history"][0]["title"], "Glass Horizons")
        self.assertTrue(np_["history"][0]["rj_talking"])

    def test_metrics(self):
        (self.data / "status.json").write_text(json.dumps({
            "buffered_s": 420.5, "target_buffer_s": 600, "errors": 2, "aired_total": 10, "vanished_total": 0, "lost_total": 0,
            "liquidsoap_reachable": True, "template_fallbacks": 3, "rendered_by_kind": {"link": 4, "break": 1}}))
        (self.data / "probe.json").write_text(json.dumps({"ok": True, "at": "2026-10-07T10:00:00"}))
        self.post_req()
        self.store.create_segment("link", "x", status="pending_review")
        self.store.record_listeners(12, mount="all")
        self.store.record_usage("tts_chars", "edge", 1000, cost_usd=0.25)
        text = self.c.get("/metrics").text
        for name in ("airj_buffered_seconds 420.5", "airj_target_buffer_seconds 600", "airj_status_age_seconds",
                     "airj_liquidsoap_reachable 1", "airj_safe_mode 0", "airj_errors_total 2", "airj_aired_total 10",
                     "airj_vanished_total 0", "airj_template_fallbacks_total 3",
                     'airj_segments_rendered_total{kind="link"} 4', 'airj_requests{status="pending"} 1',
                     "airj_escalations_open 0", "airj_listeners 12", 'airj_segments{status="pending_review"} 1',
                     "airj_usage_cost_usd_24h 0.25", "airj_probe_last_ok 1", "airj_queue_lost_total",
                     # exported at 0 before the first emergency, so increase() alerts on the first one
                     'airj_now_playing_total{rj_kind="emergency"} 0', 'airj_now_playing_total{rj_kind="live"} 0'):
            self.assertIn(name, text)

    def test_analytics_and_audit(self):
        self.store.record_listeners(5, mount="all")
        self.store.record_listeners(9, mount="all")
        a = self.c.get("/api/admin/analytics?hours=24", headers=AUTH).json()
        self.assertEqual(a["listeners"]["peak"], 9)
        self.assertTrue(a["listener_series"])
        self.c.post("/api/admin/safe-mode", json={"on": True}, headers=AUTH)
        self.assertEqual(self.c.get("/api/admin/audit", headers=AUTH).json()[0]["action"], "safe_mode.on")

    def test_privacy_purge(self):
        rid = self.post_req().json()["id"]
        import datetime as dt
        from models.db import listener_requests as t
        with self.store.engine.begin() as c:       # make it 2 days old
            c.execute(t.update().where(t.c.id == rid).values(created_at=dt.datetime.now() - dt.timedelta(days=2)))
        vn = self.data / "voice_notes"
        vn.mkdir()
        orphan = vn / "old.webm"
        orphan.write_bytes(b"x")
        os.utime(orphan, (0, 0))
        r = self.c.post("/api/admin/privacy/purge", json={"older_than_days": 1}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(r.json()["rows_deleted"], 1)
        self.assertIsNone(self.store.get_request(rid))
        self.assertFalse(orphan.exists())
        # default retention keeps fresh data
        rid = self.post_req(ip="7.7.7.7").json()["id"]
        self.c.post("/api/admin/privacy/purge", headers=AUTH)
        self.assertIsNotNone(self.store.get_request(rid))

    def test_icecast_poll_parsing(self):
        import urllib.request
        payload = json.dumps({"icestats": {"source": [
            {"listenurl": "http://icecast:8000/live.mp3", "listeners": 3},
            {"listenurl": "http://icecast:8000/live.aac", "listeners": 2, "audio_info": "channels=2;bitrate=64"}]}}).encode()

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return payload
        orig, orig_mono = urllib.request.urlopen, api_app.time.monotonic
        urllib.request.urlopen = lambda *a, **k: Resp()
        clock = iter([1000.0, 1060.0])
        api_app.time.monotonic = lambda: next(clock)
        try:
            res = api_app.poll_icecast(self.ctx)
            self.assertEqual(res["bandwidth_mb"], {})               # first sample: no interval yet
            res = api_app.poll_icecast(self.ctx)
        finally:
            urllib.request.urlopen, api_app.time.monotonic = orig, orig_mono
        self.assertEqual(res["listeners"], 5)
        self.assertEqual(self.store.listener_stats(hours=1, mount="all")["current"], 5)
        self.assertEqual(self.store.listener_stats(hours=1, mount="live.mp3")["current"], 3)
        # ENG-105: 60 s x 3 listeners x 128 kbps (default) and 2 x 64 kbps (from audio_info)
        self.assertEqual(res["bandwidth_mb"], {"live.mp3": 2.88, "live.aac": 0.96})
        self.assertAlmostEqual(self.store.usage_summary(1)["by_kind"]["bandwidth_mb"]["units"], 3.84)


# --------------------------------------------------------------------------- #
# ENG-058/059/085: mute RJ, emergency jingle, dump (Liquidsoap telnet via the playout client)
# --------------------------------------------------------------------------- #

class FakeLiquidsoap:
    """Minimal Liquidsoap telnet: answers the airj.* operator commands like station.liq does."""

    def __init__(self):
        import socketserver
        import threading
        self.lines: list[str] = []
        self.state = {"emergency": False, "live_dumped": False}
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for raw in self.rfile:
                    line = raw.decode().strip()
                    if line == "quit":
                        return
                    fake.lines.append(line)
                    cmd, _, arg = line.partition(" ")
                    if cmd == "airj.emergency":
                        if arg in ("on", "off"):
                            fake.state["emergency"] = arg == "on"
                        out = "on" if fake.state["emergency"] else "off"
                    elif cmd == "airj.dump":
                        fake.state["live_dumped"], out = True, "dumped"
                    elif cmd == "airj.rearm":
                        fake.state["live_dumped"], out = False, "armed"
                    elif cmd == "airj.status":
                        out = (f"role=primary safe_mode=false emergency={str(fake.state['emergency']).lower()} "
                               f"live_dumped={str(fake.state['live_dumped']).lower()} delay_s=7. harbor=true")
                    else:
                        out = "ERROR: unknown command"
                    self.wfile.write(f"{out}\nEND\n".encode())

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestOperatorControls(ApiTestBase):
    def setUp(self):
        super().setUp()
        self.ls = FakeLiquidsoap()
        self.ctx.settings.ls_host, self.ctx.settings.ls_port = "127.0.0.1", self.ls.port

    def tearDown(self):
        self.ls.close()
        super().tearDown()

    def actions(self):
        return [a["action"] for a in self.store.audit_log()]

    def test_mute_rj_flag_file_status_and_audit(self):
        f = self.data / "MUTE_RJ"
        r = self.c.post("/api/admin/mute-rj", json={"on": True}, headers={**AUTH, "X-Actor": "devi"})
        self.assertEqual(r.json(), {"mute_rj": True})
        self.assertTrue(f.exists())
        self.assertTrue(self.c.get("/api/admin/status", headers=AUTH).json()["mute_rj"])
        self.assertIn("airj_mute_rj 1", self.c.get("/metrics").text)
        self.assertFalse((self.data / "SAFE_MODE").exists())          # independent of safe mode
        self.c.post("/api/admin/mute-rj", json={"on": False}, headers=AUTH)
        self.assertFalse(f.exists())
        self.assertEqual(self.actions()[:2], ["mute_rj.off", "mute_rj.on"])
        self.assertEqual(self.store.audit_log()[1]["actor"], "admin:devi")
        self.assertEqual(self.c.post("/api/admin/mute-rj", json={"on": True}).status_code, 401)

    def test_emergency_jingle_on_off(self):
        r = self.c.post("/api/admin/emergency", headers=AUTH)               # no body = on
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["emergency"], True)
        self.assertEqual(self.ls.lines[-1], "airj.emergency on")
        st = self.c.get("/api/admin/playout", headers=AUTH).json()
        self.assertEqual((st["reachable"], st["emergency"], st["delay_s"], st["role"]), (True, True, 7.0, "primary"))
        r = self.c.post("/api/admin/emergency", json={"on": False}, headers=AUTH)
        self.assertEqual(r.json()["emergency"], False)
        self.assertEqual(self.ls.lines[-1], "airj.emergency off")
        self.assertIn("emergency.on", self.actions())
        self.assertEqual(self.actions()[0], "emergency.off")

    def test_dump_and_rearm(self):
        r = self.c.post("/api/admin/dump", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"dumped": True, "liquidsoap": "dumped"})
        self.assertTrue(self.ls.state["live_dumped"])
        self.assertTrue(self.c.get("/api/admin/playout", headers=AUTH).json()["live_dumped"])
        self.assertEqual(self.c.post("/api/admin/rearm", headers=AUTH).json()["dumped"], False)
        self.assertEqual(self.actions()[:2], ["live.rearm", "live.dump"])
        self.assertEqual(self.c.post("/api/admin/dump").status_code, 401)

    def test_liquidsoap_unreachable_is_502_and_audited(self):
        self.ls.close()
        self.ctx.settings.ls_timeout_s = 1.0
        r = self.c.post("/api/admin/dump", headers=AUTH)
        self.assertEqual(r.status_code, 502)
        self.assertEqual(self.actions()[0], "live.dump.failed")
        self.assertFalse(self.c.get("/api/admin/playout", headers=AUTH).json()["reachable"])
        self.ls = FakeLiquidsoap()            # tearDown closes it


# --------------------------------------------------------------------------- #
# ENG-061: library upload + drag-and-drop clock editor
# --------------------------------------------------------------------------- #

def _wav_bytes(seconds: float = 3.0, rate: int = 22050) -> bytes:
    import io
    import math
    import struct
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            beat = 1.0 if (i % (rate // 2)) < rate // 20 else 0.3          # 120 BPM pulse
            frames += struct.pack("<h", int(12000 * beat * math.sin(2 * math.pi * 440 * i / rate)))
        w.writeframes(bytes(frames))
    return buf.getvalue()


class TestLibraryUploadAndClockEditor(ApiTestBase):
    def upload(self, name="My Song.wav", data=None, **form):
        form = {"title": "Monsoon Drive", "artist": "Test Band", "licence": "CC-BY-4.0",
                "licence_expires": "2099-12-31", "genre": "pop, indie", **form}
        return self.c.post("/api/admin/library/upload", headers=AUTH, data=form,
                           files={"file": (name, data if data is not None else _wav_bytes(), "audio/wav")})

    def test_upload_saves_sidecar_and_analyses(self):
        r = self.upload()
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual((body["file"], body["licence_status"], body["active"]), ("My_Song.wav", "ok", True))
        path = self.settings.music_dir / "uploads" / "My_Song.wav"
        self.assertTrue(path.exists())
        side = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((side["title"], side["licence"], side["licence_expires"]),
                         ("Monsoon Drive", "CC-BY-4.0", "2099-12-31"))
        self.assertEqual(side["genre"], ["pop", "indie"])
        lib = self.c.get("/api/admin/library", headers=AUTH).json()
        row = next(t for t in lib["tracks"] if t["id"] == body["id"])
        self.assertEqual(row["title"], "Monsoon Drive")
        # TestClient runs background tasks before returning: the ingest analysis has finished
        self.assertEqual(row["analysis_status"], "done", row)
        self.assertTrue(row["analysed"])
        self.assertAlmostEqual(row["duration_s"], 3.0, delta=0.2)
        self.assertIn("analysis", json.loads(path.with_suffix(".json").read_text(encoding="utf-8")))
        self.assertIn("library.upload", [a["action"] for a in self.store.audit_log()])
        # same name again -> new file, never overwrites
        self.assertEqual(self.upload().json()["file"], "My_Song-2.wav")

    def test_upload_without_licence_is_inactive(self):
        r = self.upload(name="x.wav", licence="", licence_expires="")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertFalse(r.json()["active"])
        self.assertEqual(r.json()["licence_status"], "missing")

    def test_upload_validation(self):
        self.assertEqual(self.upload(name="evil.exe").status_code, 415)
        self.assertEqual(self.upload(licence_expires="next year").status_code, 422)
        self.assertEqual(self.upload(year="19x9").status_code, 422)
        self.assertEqual(self.upload(data=b"RIFF").status_code, 422)
        self.ctx.settings.library_upload_max_bytes = 10_000
        self.assertEqual(self.upload().status_code, 413)
        self.assertEqual(list((self.settings.music_dir / "uploads").glob("*")), [])
        r = self.c.post("/api/admin/library/upload", files={"file": ("a.wav", _wav_bytes(), "audio/wav")})
        self.assertEqual(r.status_code, 401)

    def test_clock_editor_reorder_add_remove(self):
        orig = (self.content / "clocks" / "default_hour.yaml").read_text(encoding="utf-8")
        clocks = self.c.get("/api/admin/clocks", headers=AUTH).json()
        self.assertIn("link", clocks["schema"]["slot_kinds"])
        slots = clocks["files"]["default_hour"]["slots"]
        new = [slots[2], slots[0], {"kind": "jingle"}] + slots[3:-1]          # reorder, add, remove last
        r = self.c.put("/api/admin/clocks/default_hour", json={"slots": new}, headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        text = (self.content / "clocks" / "default_hour.yaml").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Default hour"))                     # header comment kept
        import yaml
        saved = yaml.safe_load(text)
        self.assertEqual((saved["id"], saved["name"]), ("default_hour", "Default hour"))
        self.assertEqual(saved["slots"], new)
        self.assertEqual(r.json()["backup"].split("__", 1)[1], "clocks__default_hour.yaml")
        backups = list((self.data / "content_history").iterdir())
        self.assertEqual(backups[0].read_text(encoding="utf-8"), orig)
        self.assertIn("clock.save", [a["action"] for a in self.store.audit_log()])
        from clock.format_clock import FormatClock
        FormatClock.from_dir(self.content / "clocks")                         # still loads

    def test_clock_editor_rejects_invalid(self):
        before = (self.content / "clocks" / "night.yaml").read_text(encoding="utf-8")
        r = self.c.put("/api/admin/clocks/night", json={"slots": [{"kind": "karaoke"}]}, headers=AUTH)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("unknown slot kind", json.dumps(r.json()))
        self.assertEqual((self.content / "clocks" / "night.yaml").read_text(encoding="utf-8"), before)
        v = self.c.post("/api/admin/clocks/night/validate", json={"slots": [{"kind": "link", "when":
                        {"weather_available": True}}]}, headers=AUTH).json()
        self.assertFalse(v["ok"])                                             # no unconditional slot
        self.assertIn("slots:", v["yaml"])
        for bad in ("schedule", "../x", "Night"):
            self.assertIn(self.c.put(f"/api/admin/clocks/{bad}", json={"slots": [{"kind": "plain"}]},
                                     headers=AUTH).status_code, (400, 404))

    def test_clock_editor_creates_new_clock(self):
        r = self.c.put("/api/admin/clocks/weekend_brunch", json={"name": "Weekend brunch",
                       "slots": [{"kind": "station_id"}, {"kind": "link", "category": "A"}, {"kind": "plain"}]},
                       headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["backup"])
        self.assertIn("weekend_brunch", self.c.get("/api/admin/clocks", headers=AUTH).json()["files"])


# --------------------------------------------------------------------------- #
# ENG-074: player session beacons -> listen_stats in Analytics
# --------------------------------------------------------------------------- #

class TestListenEvents(ApiTestBase):
    UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

    def beacon(self, body, ip="6.6.6.6", raw=False):
        data = body if raw else json.dumps(body)
        return self.c.post("/api/listen/events", content=data, headers={"Content-Type": "text/plain;charset=UTF-8",
                                                                         "User-Agent": self.UA, "X-Real-IP": ip})

    def test_session_flow_and_analytics(self):
        sid = "s_" + "a" * 20
        for ev in ("start", "heartbeat", "skip", "pause", "resume", "stop"):
            r = self.beacon({"session_id": sid, "event": ev, "client_type": "web"})
            self.assertEqual(r.status_code, 204, r.text)
        self.assertEqual(self.beacon({"events": [{"session_id": "b" * 16, "event": "start", "client_type": "pwa"},
                                                 {"session_id": "b" * 16, "event": "stop"}]}).status_code, 204)
        a = self.c.get("/api/admin/analytics?hours=24", headers=AUTH).json()
        s = a["sessions"]
        self.assertEqual(s["sessions"], 2)
        self.assertEqual((s["skips"], s["pauses"]), (1, 1))
        self.assertEqual(s["skip_rate"], 0.5)
        self.assertEqual(s["by_client"], {"web": 1, "pwa": 1})
        for k in ("avg_session_s", "total_listen_s", "median_session_s"):
            self.assertIn(k, s)
        from models.db import listen_sessions as t
        with self.store.engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(t.select())]
        self.assertEqual({r["ua_family"] for r in rows}, {"Chrome"})          # family only, never the raw UA
        self.assertNotIn("Mozilla", json.dumps(rows, default=str))
        self.assertNotIn("6.6.6.6", json.dumps(rows, default=str))

    def test_validation(self):
        self.assertEqual(self.beacon({"session_id": "short", "event": "start"}).status_code, 422)
        self.assertEqual(self.beacon({"session_id": "x" * 20, "event": "rewind"}).status_code, 422)
        self.assertEqual(self.beacon({"session_id": "x" * 20, "event": "start", "email": "a@b.c"}).status_code, 204)
        self.assertEqual(self.beacon("not json", raw=True).status_code, 422)
        self.assertEqual(self.beacon({"events": []}).status_code, 422)
        self.assertEqual(self.beacon({"session_id": "x" * 20, "event": "start", "pad": "y" * 5000}).status_code, 413)

    def test_rate_limited_per_ip(self):
        self.ctx.listen_limiter.capacity = 3
        codes = [self.beacon({"session_id": "r" * 20, "event": "heartbeat"}, ip="7.7.7.7").status_code
                 for _ in range(4)]
        self.assertEqual(codes, [204, 204, 204, 429])
        self.assertEqual(self.beacon({"session_id": "q" * 20, "event": "start"}, ip="8.8.4.4").status_code, 204)


# --------------------------------------------------------------------------- #
# ENG-092 album art, ENG-051 moderation metrics, ENG-095 playlists, ENG-113 purge, ENG-063 Sentry
# --------------------------------------------------------------------------- #

class TestArtMetricsDistribution(ApiTestBase):
    def test_placeholder_and_now_playing_art(self):
        r = self.c.get("/api/art/placeholder.svg?seed=Neon%20Monsoon&kind=plain")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("image/svg+xml"))
        self.assertIn(">N</text>", r.text)
        self.assertIn(">RJ</text>", self.c.get("/api/art/placeholder.svg?seed=x&kind=link").text)
        tid = self.store.upsert_track({"path": str(self.tmp / "nm.mp3"), "title": "Neon Monsoon", "artist": "X"})
        self.c.post("/internal/now-playing", json={"title": "Neon Monsoon", "artist": "X", "rj_kind": "plain",
                                                   "rid": "1"})
        cur = self.c.get("/api/now-playing").json()["current"]
        self.assertEqual((cur["track_id"], cur["art"]), (tid, f"/api/art/{tid}"))
        self.c.post("/internal/now-playing", json={"title": "Morning link", "rj_kind": "link", "rid": "2"})
        cur = self.c.get("/api/now-playing").json()["current"]
        self.assertIsNone(cur["track_id"])
        self.assertTrue(cur["art"].startswith("/api/art/placeholder.svg?"))

    def test_track_art_sources(self):
        music = self.tmp / "music"
        music.mkdir()
        a = music / "a.mp3"
        a.write_bytes(b"0" * 100)
        (music / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
        t1 = self.store.upsert_track({"path": str(a), "title": "A", "artist": "B"})
        r = self.c.get(f"/api/art/{t1}")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"))
        self.assertEqual(r.content, b"\xff\xd8\xff\xe0fakejpeg")
        t2 = self.store.upsert_track({"path": str(self.tmp / "gone.mp3"), "title": "C", "artist": "D",
                                      "release_mbid": "12345678-1234-1234-1234-123456789abc"})
        r = self.c.get(f"/api/art/{t2}", follow_redirects=False)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["location"],
                         "https://coverartarchive.org/release/12345678-1234-1234-1234-123456789abc/front-500")
        t3 = self.store.upsert_track({"path": str(self.tmp / "none.mp3"), "title": "Zed", "artist": "E"})
        r = self.c.get(f"/api/art/{t3}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(">Z</text>", r.text)
        self.assertEqual(self.c.get("/api/art/99999").status_code, 404)

    def test_moderation_reject_rate_metric(self):
        self.store.log_moderation("segment", None, flagged=True, categories={"hate": 0.9}, provider="heuristic")
        self.store.log_moderation("segment", None, flagged=False, categories={}, provider="heuristic")
        self.store.log_moderation("request", None, flagged=False, categories={}, provider="heuristic")
        text = self.c.get("/metrics").text
        for line in ('moderation_reject_rate{side="script",window="1h"} 0.5',
                     'moderation_reject_rate{side="listener",window="24h"} 0',
                     'airj_moderation_checks{result="flagged",side="script",window="24h"} 1',
                     'airj_moderation_flags{category="hate",side="script",window="1h"} 1'):
            self.assertIn(line, text)

    def test_playlists_and_directory(self):
        r = self.c.get("/listen.pls")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("audio/x-scpls"))
        self.assertIn("File1=http://testserver/live.mp3", r.text)
        self.assertIn("NumberOfEntries=2", r.text)
        m3u = self.c.get("/listen.m3u").text
        self.assertTrue(m3u.startswith("#EXTM3U"))
        self.assertIn("http://testserver/live.aac", m3u)
        import xml.etree.ElementTree as ET
        root = ET.fromstring(self.c.get("/listen.xspf").content)
        ns = {"x": "http://xspf.org/ns/0/"}
        self.assertEqual(root.find("x:title", ns).text, "AI-RJ Radio")
        self.assertEqual(len(root.findall("x:trackList/x:track", ns)), 2)
        self.ctx.settings.public_url = "https://radio.example.com"
        d = self.c.get("/api/station").json()["directory"]
        self.assertEqual(d["streams"][0]["url"], "https://radio.example.com/live.mp3")
        self.assertEqual(d["playlists"]["pls"], "https://radio.example.com/listen.pls")
        self.assertTrue(d["ai_hosted"])
        self.assertIn("File1=https://radio.example.com/live.mp3", self.c.get("/listen.pls").text)
        paths = self.c.get("/openapi.json").json()["paths"]
        for p in ("/listen.pls", "/api/listen/events", "/api/art/{track_id}", "/api/admin/emergency",
                  "/api/admin/dump", "/api/admin/mute-rj", "/api/admin/library/upload", "/api/admin/clocks/{name}"):
            self.assertIn(p, paths)

    def test_purge_includes_consent_audio_and_breakdown(self):
        ca = self.data / "consent_audio"
        ca.mkdir()
        old = ca / "call-1.wav"
        old.write_bytes(b"x")
        os.utime(old, (0, 0))
        fresh = ca / "call-2.wav"
        fresh.write_bytes(b"x")
        r = self.c.post("/api/admin/privacy/purge", json={"older_than_days": 1}, headers=AUTH).json()
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertGreaterEqual(r["last_purge"]["files"], 1)
        self.assertIn("consents", r["last_purge"])

    def test_sentry_optional(self):
        import types
        import error_tracking
        self.assertFalse(error_tracking.init_sentry("api", dsn=""))
        calls = []
        fake = types.SimpleNamespace(init=lambda **kw: calls.append(kw), set_tag=lambda *a: None,
                                     capture_exception=lambda e=None: calls.append(("exc", e)))
        saved = sys.modules.get("sentry_sdk")
        sys.modules["sentry_sdk"] = fake
        try:
            error_tracking._enabled = None
            self.assertTrue(error_tracking.init_sentry("api", dsn="https://k@sentry.example/1", env={}))
            self.assertFalse(calls[0]["send_default_pii"])
            error_tracking.capture_exception(RuntimeError("boom"))
            self.assertEqual(calls[-1][0], "exc")
        finally:
            error_tracking._enabled = None
            if saved is None:
                sys.modules.pop("sentry_sdk", None)
            else:
                sys.modules["sentry_sdk"] = saved
        st = self.c.get("/api/station").json()
        self.assertIsNone(st["sentry"])
        self.ctx.settings.sentry_dsn_web = "https://pub@sentry.example/2"
        self.assertEqual(self.c.get("/api/station").json()["sentry"]["dsn"], "https://pub@sentry.example/2")


# --------------------------------------------------------------------------- #
# ENG-100: CAPTCHA (Cloudflare Turnstile) required on request submission
# --------------------------------------------------------------------------- #

class _FakeSiteverify:
    """Local stand-in for Cloudflare siteverify: token "good" passes; records what the API sent."""

    def __init__(self):
        import http.server
        import threading
        import urllib.parse
        calls = self.calls = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                calls.append(body)
                ok = body.get("secret") == ["s3cret"] and body.get("response") == ["good"]
                out = json.dumps({"success": ok, "error-codes": [] if ok else ["invalid-input-response"]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/siteverify"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class TestCaptcha(ApiTestBase):
    def setUp(self):
        super().setUp()
        self.verify = _FakeSiteverify()
        self.settings.turnstile_verify_url = self.verify.url
        self.settings.requests_per_hour = 100

    def tearDown(self):
        self.verify.close()
        super().tearDown()

    def voice(self, captcha=None):
        files = {"audio": ("note.wav", _wav_bytes(2.5), "audio/wav")}
        data = {"name": "Ravi", **({"captcha": captcha} if captcha else {})}
        return self.c.post("/api/requests/voice", files=files, data=data, headers={"X-Real-IP": "7.7.7.7"})

    def test_off_by_default(self):
        self.assertFalse(Settings.from_env(self.data, self.content).require_captcha)
        self.assertEqual(self.post_req().status_code, 201)
        st = self.c.get("/api/station").json()["requests"]
        self.assertEqual((st["captcha"], st["captcha_required"]), (False, False))
        self.assertEqual(self.verify.calls, [])

    def test_required_without_secret_fails_closed(self):
        self.settings.require_captcha = True
        r = self.post_req(captcha="good")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(self.voice("good").status_code, 503)
        self.assertEqual(self.store.requests(limit=10), [])
        self.assertTrue(self.c.get("/api/station").json()["requests"]["captcha_required"])

    def test_required_with_secret_verifies_server_side(self):
        self.settings.require_captcha = True
        self.settings.turnstile_secret, self.settings.turnstile_sitekey = "s3cret", "site-key"
        st = self.c.get("/api/station").json()["requests"]
        self.assertEqual((st["captcha"], st["captcha_required"], st["captcha_sitekey"]), (True, True, "site-key"))
        self.assertEqual(self.post_req().status_code, 400)                       # no token: no network call
        self.assertEqual(self.verify.calls, [])
        self.assertEqual(self.post_req(captcha="forged").status_code, 400)
        self.assertEqual(self.voice("forged").status_code, 400)
        self.assertEqual(self.store.requests(limit=10), [])
        r = self.post_req(ip="9.9.9.9", captcha="good")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.voice("good").status_code, 201)
        self.assertEqual(self.verify.calls[-2]["remoteip"], ["9.9.9.9"])
        self.assertEqual(len(self.store.requests(limit=10)), 2)

    def test_unreachable_siteverify_fails_closed(self):
        self.settings.turnstile_secret = "s3cret"
        self.settings.turnstile_verify_url = "http://127.0.0.1:9/siteverify"
        self.assertEqual(self.post_req(captcha="good").status_code, 400)

    @unittest.skipUnless(os.environ.get("AIRJ_NETWORK_TESTS") == "1", "set AIRJ_NETWORK_TESTS=1 (calls Cloudflare)")
    def test_cloudflare_test_keys(self):
        """Real siteverify call with Cloudflare's documented test secrets (always pass / always fail)."""
        self.settings.require_captcha = True
        self.settings.turnstile_verify_url = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
        self.settings.turnstile_secret = "1x0000000000000000000000000000000AA"
        self.assertEqual(self.post_req(captcha="XXXX.DUMMY.TOKEN.XXXX").status_code, 201)
        self.settings.turnstile_secret = "2x0000000000000000000000000000000AA"
        self.assertEqual(self.post_req(captcha="XXXX.DUMMY.TOKEN.XXXX").status_code, 400)


if __name__ == "__main__":
    unittest.main()
