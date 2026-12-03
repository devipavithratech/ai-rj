"""Store / schema / Alembic tests: python -m unittest test_models -v  (from tests/; SQLite only, no network)."""
from __future__ import annotations

import datetime as dt
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))
import sqlalchemy as sa  # noqa: E402

import library  # noqa: E402
from models import db  # noqa: E402
from models.store import Store  # noqa: E402
from playout import PlannedItem  # noqa: E402


def item(title, artist, track_path=None, kind="plain"):
    return PlannedItem(Path(f"/tmp/{title}.wav"), title, artist, kind, 10.0, script="hi" if kind != "plain" else None,
                       track_path=track_path, info={"n": 1})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "station.db"
        self.s = Store(self.path)

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()


class CompatTests(Base):
    def test_log_recent_count_like_library_store(self):
        now = dt.datetime(2026, 1, 1, 8, 0)
        self.s.log(air_at=now, item=item("a", "A", "/m/a.flac"))
        self.s.log(air_at=now, item=item("link", "RJ", None, kind="link"))
        self.s.log(air_at=now, item=item("b", "B", "/m/b.flac"))
        self.assertEqual(self.s.count(), 3)
        self.assertEqual(self.s.recent_tracks(), [("/m/a.flac", "A"), ("/m/b.flac", "B")])
        self.assertEqual(self.s.recent_tracks(1), [("/m/b.flac", "B")])
        a, b = self.s.recent_tracks()[0]      # tuple-unpackable like sqlite rows

    def test_reads_db_written_by_original_store_and_vice_versa(self):
        self.s.close()
        old = library.Store(self.path)
        old.log(air_at=dt.datetime(2026, 1, 1), item=item("a", "A", "/m/a.flac"))
        old.close()
        self.s = Store(self.path)
        self.assertEqual(self.s.recent_tracks(), [("/m/a.flac", "A")])
        self.s.log(air_at=dt.datetime(2026, 1, 1), item=item("b", "B", "/m/b.flac"))
        self.assertEqual(self.s.count(), 2)

    def test_url_and_memory(self):
        s = Store("sqlite://")
        s.log(air_at=dt.datetime(2026, 1, 1), item=item("a", "A", "/m/a.flac"))
        self.assertEqual(s.count(), 1)
        s.close()
        s2 = Store(f"sqlite:///{self.path.as_posix()}")
        self.assertEqual(s2.count(), 0)
        s2.close()

    def test_thread_safe_concurrent_writes(self):
        def work(k):
            for i in range(20):
                self.s.log(air_at=dt.datetime(2026, 1, 1), item=item(f"t{k}{i}", "X", f"/m/{k}{i}"))
                self.s.record_usage("tts_chars", "edge", 10)
        ts = [threading.Thread(target=work, args=(k,)) for k in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(self.s.count(), 100)
        self.assertEqual(self.s.usage_summary()["items"][0]["events"], 100)


class TrackTests(Base):
    def test_upsert_track_by_path(self):
        meta = {"path": "/m/a.flac", "title": "A", "artist": "X", "duration_s": 201.5, "intro_ms": 8000,
                "facts": ["f1"], "licence": "CC-BY", "licence_expires": "2027-01-01", "tags": ["t"], "foo": 1}
        tid = self.s.upsert_track(meta)
        self.assertEqual(self.s.upsert_track({"path": "/m/a.flac", "energy": 0.7}), tid)
        (t,) = self.s.tracks()
        self.assertEqual((t["title"], t["duration_ms"], t["duration_s"], t["energy"]), ("A", 201500, 201.5, 0.7))
        self.assertEqual((t["facts"], t["licence"], t["tags"], t["extra"]), (["f1"], "CC-BY", ["t"], {"foo": 1}))
        self.assertTrue(t["active"])
        self.assertFalse(t["explicit"])


class SegmentTests(Base):
    def test_lifecycle_and_audit(self):
        ctx = {"kind": "link", "next_track": {"title": "A"}}
        sid = self.s.create_segment("link", "Up next, A!", context=ctx, program="morning")
        seg = self.s.get_segment(sid)
        self.assertEqual((seg["status"], seg["context"], seg["script"]), ("draft", ctx, "Up next, A!"))
        for st in ("pending_review", "approved", "rendered", "queued", "aired"):
            self.s.set_segment_status(sid, st, actor="op", note=st)
        self.assertEqual(self.s.get_segment(sid)["status"], "aired")
        trail = [a["details"]["to"] for a in reversed(self.s.audit_log()) if a["action"] == "segment.status"]
        self.assertEqual(trail, ["pending_review", "approved", "rendered", "queued", "aired"])
        self.assertEqual(self.s.audit_log(1)[0]["actor"], "op")

    def test_illegal_transitions(self):
        sid = self.s.create_segment("news", "x")
        with self.assertRaises(ValueError):
            self.s.set_segment_status(sid, "aired")            # draft -> aired skips review/queue
        with self.assertRaises(ValueError):
            self.s.set_segment_status(sid, "bogus")
        self.s.set_segment_status(sid, "rejected")
        for st in ("approved", "draft", "failed"):
            with self.assertRaises(ValueError):                # terminal
                self.s.set_segment_status(sid, st)
        with self.assertRaises(KeyError):
            self.s.set_segment_status(9999, "approved")
        sid2 = self.s.create_segment("link", "y", status="queued")
        self.s.set_segment_status(sid2, "expired")             # any -> expired
        self.assertEqual([s["id"] for s in self.s.segments(status="expired")], [sid2])

    def test_update_segment_edit(self):
        sid = self.s.create_segment("dedication", "old", status="pending_review")
        self.s.update_segment(sid, script="new", file=Path("/x.wav"), duration_s=12.5, info={"a": 1},
                              air_at=dt.datetime(2026, 1, 1, 9))
        seg = self.s.get_segment(sid)
        self.assertEqual((seg["script"], seg["file"], seg["info"], seg["air_at"]),
                         ("new", str(Path("/x.wav")), {"a": 1}, "2026-01-01T09:00:00"))
        with self.assertRaises(ValueError):
            self.s.update_segment(sid, status="approved")
        with self.assertRaises(ValueError):
            self.s.update_segment(sid, nope=1)
        self.assertEqual(self.s.audit_log(1)[0]["action"], "segment.edit")


class PlayLogTests(Base):
    def test_start_end(self):
        tid = self.s.upsert_track({"path": "/m/a.flac", "title": "A", "artist": "X"})
        sid = self.s.create_segment("link", "x")
        t0 = dt.datetime(2026, 1, 1, 8, 0, 0)
        self.s.log_play(rid="7", kind="plain", title="A", artist="X", track_path="/m/a.flac", started_at=t0)
        self.s.log_play(rid=8, kind="link", title="RJ", artist="RJ", segment_id=sid, started_at=t0)
        self.s.end_play("7", t0 + dt.timedelta(seconds=185))
        self.s.end_play("missing", t0)                          # no-op
        p8, p7 = self.s.plays()
        self.assertEqual((p7["track_id"], p7["duration_ms"], p7["ended_at"]), (tid, 185000, "2026-01-01T08:03:05"))
        self.assertEqual((p8["segment_id"], p8["ended_at"]), (sid, None))


class RequestTests(Base):
    def test_flow(self):
        r1 = self.s.add_request("Asha", "Happy birthday Ravi", song_query="Song A")
        r2 = self.s.add_request("Bala", "Hi", song_query="Song A", channel="whatsapp")
        self.assertIsNone(self.s.next_approved_request())
        self.s.set_request_status(r2, "approved", actor="mod")
        self.s.set_request_status(r1, "approved", actor="mod")
        got = self.s.next_approved_request()
        self.assertEqual((got["id"], got["status"], got["name"]), (r1, "scheduled", "Asha"))
        self.assertEqual(self.s.next_approved_request()["id"], r2)
        self.assertIsNone(self.s.next_approved_request())
        self.s.set_request_status(r1, "aired")
        with self.assertRaises(ValueError):
            self.s.set_request_status(r1, "approved")
        r3 = self.s.add_request("C", "m")
        with self.assertRaises(ValueError):
            self.s.set_request_status(r3, "aired")             # pending -> aired not allowed
        self.assertEqual([r["id"] for r in self.s.requests(status="pending")], [r3])
        st = self.s.request_stats()
        self.assertEqual(st["total"], 3)
        self.assertEqual(st["by_status"], {"aired": 1, "scheduled": 1, "pending": 1})
        self.assertEqual(st["top_songs"][0], {"song": "Song A", "count": 2})


class ModerationTests(Base):
    def test_moderation_and_escalation(self):
        rid = self.s.add_request("X", "I want to hurt myself")
        self.s.log_moderation("request", rid, flagged=True, categories={"self_harm": 0.97}, provider="heuristic",
                              text="I want to hurt myself")
        self.assertEqual(self.s.get_request(rid)["moderation"]["categories"], {"self_harm": 0.97})
        self.s.set_request_status(rid, "escalated")
        eid = self.s.add_escalation("self_harm", "I want to hurt myself", source="request", ref_id=rid)
        self.assertEqual([e["id"] for e in self.s.escalations()], [eid])
        self.assertIsNone(self.s.next_approved_request())       # escalated never airs on its own
        self.s.resolve_escalation(eid, "mod1", "called helpline")
        self.assertEqual(self.s.escalations(), [])
        e = self.s.escalations(open_only=False)[0]
        self.assertEqual((e["status"], e["resolved_by"], e["ref_id"]), ("resolved", "mod1", str(rid)))
        with self.assertRaises(KeyError):
            self.s.resolve_escalation(eid, "mod1", "again")

    def test_segment_verdict_retrievable(self):
        sid = self.s.create_segment("link", "x", context={"a": 1})
        self.s.log_moderation("segment", sid, flagged=False, categories={}, provider="heuristic")
        seg = self.s.get_segment(sid)
        self.assertEqual((seg["moderation"]["flagged"], seg["context"]), (False, {"a": 1}))
        self.assertEqual(len(self.s.moderation_events("segment", sid)), 1)


class AnalyticsUsageConsentTests(Base):
    def test_listener_stats(self):
        now = dt.datetime.now()
        self.s.record_listeners(100, at=now - dt.timedelta(hours=30))    # outside window
        for i, n in enumerate((5, 20, 11)):
            self.s.record_listeners(n, at=now - dt.timedelta(minutes=30 - i))
        st = self.s.listener_stats(hours=24)
        self.assertEqual((st["current"], st["peak"], st["avg"], st["samples"]), (11, 20, 12.0, 3))
        self.assertEqual(Store("sqlite://").listener_stats()["samples"], 0)

    def test_usage_summary(self):
        self.s.record_usage("llm_tokens", "anthropic", 1200, cost_usd=0.01)
        self.s.record_usage("llm_tokens", "anthropic", 800, cost_usd=0.005)
        self.s.record_usage("tts_chars", "edge", 300)
        u = self.s.usage_summary()
        self.assertEqual(u["by_kind"]["llm_tokens"], {"units": 2000.0, "cost_usd": 0.015})
        self.assertEqual(u["total_cost_usd"], 0.015)
        self.assertEqual(len(u["items"]), 2)

    def test_consent(self):
        cid = self.s.add_consent("voice:nila", "synthetic voice for on-air use", document_ref="content/consent/nila.pdf",
                                 granted_by="legal", expires=dt.date(2000, 1, 1))
        self.s.add_consent("voice:ravi", "clone", document_ref="contract-17", granted_by="legal")
        c1, c2 = self.s.consents()
        self.assertEqual((c1["id"], c1["expires"], c1["valid"], c2["valid"]), (cid, "2000-01-01", False, True))
        self.assertEqual(len(self.s.consents("voice:ravi")), 1)
        self.assertEqual(self.s.audit_log(1)[0]["action"], "consent.add")

    def test_purge_listener_data(self):
        audio = Path(self.tmp.name) / "note.ogg"
        audio.write_bytes(b"x")
        old = self.s.add_request("Old", "old msg")
        new = self.s.add_request("New", "new msg")
        self.s.log_moderation("request", old, flagged=False, categories={}, provider="h")
        eid = self.s.add_escalation("abuse", "old", source="request", ref_id=old)
        self.s.resolve_escalation(eid, "mod", None)
        long_ago = dt.datetime.now() - dt.timedelta(days=40)
        with self.s.engine.begin() as c:
            c.execute(db.listener_requests.update().where(db.listener_requests.c.id == old)
                      .values(created_at=long_ago, audio_path=str(audio)))
            c.execute(db.escalations.update().values(created_at=long_ago))
        n = self.s.purge_listener_data(30)
        self.assertEqual(n, 3)                                   # request + moderation event + escalation
        self.assertEqual([r["id"] for r in self.s.requests()], [new])
        self.assertFalse(audio.exists())
        self.assertEqual(self.s.audit_log(1)[0]["action"], "privacy.purge")


class PlayLogHistoryTests(Base):
    """ENG-045: selector separation history comes from what aired (play_log), not what was pushed."""

    def test_recent_tracks_prefers_play_log(self):
        t0 = dt.datetime(2026, 1, 1, 8, 0)
        for t in ("a", "b", "c"):                      # pushed (schedule) but only a and c aired
            self.s.log(air_at=t0, item=item(t, t.upper(), f"/m/{t}.flac"))
        self.s.log_play(rid=1, kind="plain", title="a", artist="A", track_path="/m/a.flac", started_at=t0)
        self.s.log_play(rid=2, kind="link", title="RJ", artist="RJ", started_at=t0 + dt.timedelta(minutes=3))
        self.s.log_play(rid=3, kind="link", title="c", artist="C", track_path="/m/c.flac",
                        started_at=t0 + dt.timedelta(minutes=4))
        self.assertEqual(self.s.recent_tracks(), [("/m/a.flac", "A"), ("/m/c.flac", "C")])
        self.assertEqual(self.s.recent_tracks(1), [("/m/c.flac", "C")])

    def test_falls_back_to_schedule_when_nothing_aired(self):
        self.s.log(air_at=dt.datetime(2026, 1, 1), item=item("a", "A", "/m/a.flac"))
        self.s.log_play(rid=1, kind="link", title="RJ", artist="RJ", started_at=dt.datetime(2026, 1, 1))
        self.assertEqual(self.s.recent_tracks(), [("/m/a.flac", "A")])
        self.assertEqual(Store("sqlite://").recent_tracks(), [])

    def test_segment_audit_columns(self):
        sid = self.s.create_segment("link", "hi", ssml="<speak>hi</speak>", llm_model="claude-opus-5-5",
                                    tts_voice="en-IN-NeerjaNeural")
        seg = self.s.get_segment(sid)
        self.assertEqual((seg["ssml"], seg["llm_model"], seg["tts_voice"]),
                         ("<speak>hi</speak>", "claude-opus-5-5", "en-IN-NeerjaNeural"))
        self.s.update_segment(sid, ssml="<speak>x</speak>", llm_model="m" * 100, tts_voice="v")
        seg = self.s.get_segment(sid)
        self.assertEqual((seg["ssml"], len(seg["llm_model"]), seg["tts_voice"]), ("<speak>x</speak>", 64, "v"))


class GenreEmbeddingTests(Base):
    def test_genre_list_round_trip_and_query(self):
        self.s.upsert_track({"path": "/m/a.flac", "title": "A", "artist": "X", "genre": ["pop", " indie "]})
        self.s.upsert_track({"path": "/m/b.flac", "title": "B", "artist": "Y", "genre": "rock"})
        self.s.upsert_track({"path": "/m/c.flac", "title": "C", "artist": "Z", "genre": "indie-pop", "active": False})
        a = self.s.tracks()[0]
        self.assertEqual((a["genre"], a["genres"]), ("pop,indie", ["pop", "indie"]))
        self.assertEqual([t["path"] for t in self.s.tracks_by_genre("indie")], ["/m/a.flac"])
        self.assertEqual([t["path"] for t in self.s.tracks_by_genre("rock")], ["/m/b.flac"])
        self.assertEqual(self.s.tracks_by_genre("indie-pop"), [])                 # inactive
        self.assertEqual(len(self.s.tracks_by_genre("indie-pop", active_only=False)), 1)

    def test_embeddings_python_fallback(self):
        for p in ("a", "b", "c", "d"):
            self.s.upsert_track({"path": f"/m/{p}.flac", "title": p, "artist": p, "active": p != "d"})
        self.assertEqual(self.s.vector_backend, "python")
        self.s.upsert_embedding("/m/a.flac", [1, 0, 0])
        self.s.upsert_embedding("/m/b.flac", [0.9, 0.1, 0])
        self.s.upsert_embedding("/m/c.flac", [0, 0, 1])
        self.s.upsert_embedding("/m/d.flac", [1, 0, 0])                           # inactive
        self.s.upsert_embedding("/m/a.flac", [1, 0, 0], model="meta-v1")          # update in place
        got = self.s.similar_tracks("/m/a.flac", k=5)
        self.assertEqual([p for p, _ in got], ["/m/b.flac", "/m/c.flac"])
        self.assertAlmostEqual(got[0][1], 0.9939, places=3)
        self.assertEqual(self.s.similar_tracks(vector=[0, 0, 2], k=1), [("/m/c.flac", 1.0)])
        self.assertEqual(self.s.embedding("/m/b.flac"), [0.9, 0.1, 0.0])
        self.assertEqual(self.s.similar_tracks("/m/c.flac", vector=[1, 0, 0], k=1)[0][0], "/m/a.flac")
        with self.assertRaises(KeyError):
            self.s.upsert_embedding("/nope.flac", [1])


class ListenSessionTests(Base):
    """ENG-074 store side: per-session listening time, average session length, skip rate."""

    def test_events_and_stats(self):
        t0 = dt.datetime.now().replace(microsecond=0) - dt.timedelta(hours=1)
        ev = self.s.record_listen_event
        row = ev("s1", "start", t0, client_type="web",
                 user_agent="Mozilla/5.0 (X11) AppleWebKit/537.36 Chrome/129.0 Safari/537.36")
        self.assertEqual((row["ua_family"], row["client_type"], row["seconds_listened"]), ("Chrome", "web", 0.0))
        ev("s1", "heartbeat", t0 + dt.timedelta(seconds=60))
        ev("s1", "pause", t0 + dt.timedelta(seconds=100))
        ev("s1", "skip", t0 + dt.timedelta(seconds=110))                         # skip while paused: no time
        ev("s1", "resume", t0 + dt.timedelta(seconds=200))
        row = ev("s1", "stop", t0 + dt.timedelta(seconds=250))
        self.assertEqual((row["seconds_listened"], row["pause_count"], row["skip_count"]), (150.0, 1, 1))
        self.assertIsNotNone(row["ended_at"])
        # s2: player vanished after 30 s (no stop) -> capped at LISTEN_IDLE_S after its last event
        ev("s2", "play", t0, client_type="mobile", ua_family="Android app")
        ev("s2", "heartbeat", t0 + dt.timedelta(seconds=30))
        ev("old", "start", t0 - dt.timedelta(days=3))                            # outside the window
        st = self.s.listen_stats(t0 - dt.timedelta(minutes=5))
        from models.store import LISTEN_IDLE_S
        self.assertEqual(st["sessions"], 2)
        per = {p["session_id"]: p for p in st["per_session"]}
        self.assertEqual(per["s1"]["seconds_listened"], 150.0)
        self.assertEqual(per["s2"]["seconds_listened"], 30.0 + LISTEN_IDLE_S)
        self.assertEqual(st["total_listen_s"], 150.0 + 30.0 + LISTEN_IDLE_S)
        self.assertEqual(st["avg_session_s"], round((150.0 + 30.0 + LISTEN_IDLE_S) / 2, 1))
        self.assertEqual((st["skips"], st["skip_rate"], st["skips_per_session"], st["pauses"]), (1, 0.5, 0.5, 1))
        self.assertEqual(st["by_client"], {"web": 1, "mobile": 1})
        self.assertEqual(self.s.listen_stats(t0 - dt.timedelta(days=4), until=t0 - dt.timedelta(days=1))["sessions"], 1)

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.s.record_listen_event("s", "rewind")
        with self.assertRaises(ValueError):
            self.s.record_listen_event("", "start")
        with self.assertRaises(ValueError):
            self.s.record_listen_event("s", "start", ip="1.2.3.4")              # no personal data accepted
        self.assertEqual(self.s.listen_stats()["sessions"], 0)


class ConsentPurgeTests(Base):
    """ENG-113: the retention purge also removes listener consent records, expired consents and consent audio."""

    def test_purge_consents_and_consent_audio(self):
        cdir = Path(self.tmp.name) / "consent_audio"
        cdir.mkdir()
        call_wav, orphan_wav, fresh_wav = cdir / "call1.wav", cdir / "orphan.wav", cdir / "fresh.wav"
        for f in (call_wav, orphan_wav, fresh_wav):
            f.write_bytes(b"RIFF")
        old_t = (dt.datetime.now() - dt.timedelta(days=40)).timestamp()
        os.utime(orphan_wav, (old_t, old_t))
        rid = self.s.add_request("Old", "msg")
        c_req = self.s.add_consent(f"request:{rid}", "air_listener_message", document_ref="consent-form-v1",
                                   granted_by="listener")
        c_call = self.s.add_consent("caller:+91xxxx", "live_call_broadcast", document_ref=str(call_wav),
                                    granted_by="caller")
        c_fresh = self.s.add_consent("caller:new", "live_call_broadcast", document_ref=str(fresh_wav),
                                     granted_by="caller")
        c_voice = self.s.add_consent("voice:nila", "synthetic voice", document_ref="contract.pdf", granted_by="legal")
        c_expired = self.s.add_consent("voice:old", "clone", document_ref="c.pdf", granted_by="legal",
                                       expires=dt.date.today() - dt.timedelta(days=60))
        c_recent_exp = self.s.add_consent("voice:recent", "clone", document_ref="c2.pdf", granted_by="legal",
                                          expires=dt.date.today() - dt.timedelta(days=2))
        long_ago = dt.datetime.now() - dt.timedelta(days=40)
        with self.s.engine.begin() as c:
            c.execute(db.listener_requests.update().values(created_at=long_ago))
            c.execute(db.consent_records.update().where(db.consent_records.c.id.in_([c_call, c_voice]))
                      .values(granted_at=long_ago))
        n = self.s.purge_listener_data(30, consent_audio_dir=cdir)
        left = {r["id"] for r in self.s.consents()}
        self.assertEqual(left, {c_fresh, c_voice, c_recent_exp})
        self.assertNotIn(c_req, left)
        self.assertNotIn(c_expired, left)
        self.assertEqual(n, 4)                                   # request + 3 consents
        self.assertFalse(call_wav.exists())
        self.assertFalse(orphan_wav.exists())
        self.assertTrue(fresh_wav.exists())
        self.assertEqual((self.s.last_purge["consents"], self.s.last_purge["files"]), (3, 2))
        self.assertEqual(self.s.audit_log(1)[0]["details"]["consents"], 3)


class MigrationTests(unittest.TestCase):
    def test_upgrade_from_0001_keeps_sqlite_data(self):
        from alembic import command
        from alembic.config import Config

        with tempfile.TemporaryDirectory() as tmp:
            url = f"sqlite:///{(Path(tmp) / 'mig.db').as_posix()}"
            cfg = Config(str(ORCH / "alembic.ini"))
            cfg.attributes["configure_logger"] = False
            with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                command.upgrade(cfg, "0001")
                eng = sa.create_engine(url)
                with eng.begin() as c:
                    c.execute(sa.text("INSERT INTO tracks (path, title, artist, genre, facts_json, explicit, active) "
                                      "VALUES ('/m/a.flac', 'A', 'X', 'pop,indie', '[\"f\"]', 0, 1)"))
                command.upgrade(cfg, "head")
            try:
                s = Store(url)
                (t,) = s.tracks()
                self.assertEqual((t["genres"], t["facts"]), (["pop", "indie"], ["f"]))
                s.upsert_embedding("/m/a.flac", [1.0, 0.0])
                s.record_listen_event("x", "start")
                s.close()
                with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                    command.downgrade(cfg, "0001")
                with eng.connect() as c:
                    self.assertEqual(c.execute(sa.text("SELECT genre FROM tracks")).scalar(), "pop,indie")
                self.assertNotIn("listen_sessions", sa.inspect(eng).get_table_names())
            finally:
                eng.dispose()

    def test_alembic_upgrade_matches_metadata(self):
        from alembic import command
        from alembic.autogenerate import compare_metadata
        from alembic.config import Config
        from alembic.migration import MigrationContext

        with tempfile.TemporaryDirectory() as tmp:
            url = f"sqlite:///{(Path(tmp) / 'mig.db').as_posix()}"
            cfg = Config(str(ORCH / "alembic.ini"))
            cfg.attributes["configure_logger"] = False      # keep test output quiet
            with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                command.upgrade(cfg, "head")
            eng = sa.create_engine(url)
            try:
                insp = sa.inspect(eng)
                self.assertEqual(set(insp.get_table_names()) - {"alembic_version"}, set(db.metadata.tables))
                for name, table in db.metadata.tables.items():
                    self.assertEqual({c["name"] for c in insp.get_columns(name)}, set(table.columns.keys()), name)
                    self.assertEqual({i["name"] for i in insp.get_indexes(name) if i["name"].startswith("ix_")},
                                     {i.name for i in table.indexes}, name)
                with eng.connect() as conn:
                    diff = compare_metadata(MigrationContext.configure(conn), db.metadata)
                self.assertEqual(diff, [])
                s = Store(url)                                   # Store works on a migrated DB
                s.create_segment("link", "x")
                s.close()
                with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                    command.downgrade(cfg, "base")
                self.assertEqual(set(sa.inspect(eng).get_table_names()) - {"alembic_version"}, set())
            finally:
                eng.dispose()


if __name__ == "__main__":
    unittest.main()
