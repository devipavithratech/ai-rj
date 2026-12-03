"""Alembic + Store on a real PostgreSQL 16 (ENG-020/045/074/103). Skipped unless AIRJ_TEST_PG_URL is set.

    docker run -d --rm --name airj-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 pgvector/pgvector:pg16
    AIRJ_TEST_PG_URL=postgresql+psycopg2://postgres:test@127.0.0.1:55432/postgres python -m pytest -q tests/test_models_postgres.py

The URL's role needs CREATEDB: every test runs in its own throwaway database (created and dropped
here), so the database named in the URL is never modified. With plain postgres:16 (no pgvector)
the embedding column is skipped and the Python cosine fallback is exercised instead.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import unittest
import uuid
import warnings
from pathlib import Path
from unittest import mock

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))
import sqlalchemy as sa  # noqa: E402

PG_URL = os.environ.get("AIRJ_TEST_PG_URL", "")


@unittest.skipUnless(PG_URL, "set AIRJ_TEST_PG_URL to run the PostgreSQL tests")
class PostgresMigrationTests(unittest.TestCase):
    def setUp(self):
        self.admin = sa.create_engine(PG_URL, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)
        self.dbname = f"airj_test_{uuid.uuid4().hex[:10]}"
        with self.admin.connect() as c:
            c.execute(sa.text(f'CREATE DATABASE "{self.dbname}"'))
        self.url = sa.engine.make_url(PG_URL).set(database=self.dbname).render_as_string(hide_password=False)
        self.eng = sa.create_engine(self.url, poolclass=sa.pool.NullPool)

    def tearDown(self):
        self.eng.dispose()
        with self.admin.connect() as c:
            c.execute(sa.text(f'DROP DATABASE IF EXISTS "{self.dbname}" WITH (FORCE)'))
        self.admin.dispose()

    def _alembic(self, fn, rev):
        from alembic import command
        from alembic.config import Config
        cfg = Config(str(ORCH / "alembic.ini"))
        cfg.attributes["configure_logger"] = False
        with mock.patch.dict(os.environ, {"DATABASE_URL": self.url}):
            getattr(command, fn)(cfg, rev)

    def _pgvector_available(self) -> bool:
        with self.eng.connect() as c:
            return bool(c.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name='vector'")).scalar())

    def test_upgrade_converts_data_and_downgrade_restores_it(self):
        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext
        from models import db
        from models.store import Store

        self._alembic("upgrade", "0001")
        now = dt.datetime(2026, 10, 1, 8, 0)
        with self.eng.begin() as c:                       # legacy (0001) rows: comma genre, JSON as text
            c.execute(sa.text("INSERT INTO tracks (path, title, artist, genre, facts_json, explicit, active) VALUES "
                              "('/m/a.flac', 'A', 'X', 'pop, indie', '[\"fact\"]', false, true), "
                              "('/m/b.flac', 'B', 'Y', '', NULL, false, true)"))
            c.execute(sa.text("INSERT INTO audit_log (at, actor, action, details_json) VALUES "
                              "(:t, 'op', 'x', '{\"a\": 1}'), (:t, 'op', 'y', 'not json')"), {"t": now})
        self._alembic("upgrade", "head")

        insp = sa.inspect(self.eng)
        cols = {c["name"]: c["type"] for c in insp.get_columns("tracks")}
        self.assertIsInstance(cols["genre"], sa.ARRAY)
        self.assertEqual(type(cols["facts_json"]).__name__, "JSONB")
        with self.eng.connect() as c:
            self.assertIn("gin", c.execute(sa.text(
                "SELECT indexdef FROM pg_indexes WHERE indexname='ix_tracks_genre'")).scalar().lower())
            self.assertEqual(c.execute(sa.text("SELECT genre FROM tracks ORDER BY id")).scalars().all(),
                             [["pop", "indie"], None])
            self.assertEqual(c.execute(sa.text("SELECT details_json FROM audit_log ORDER BY id")).scalars().all(),
                             [{"a": 1}, "not json"])     # invalid JSON kept as a JSON string
            with_vector = c.execute(sa.text("SELECT 1 FROM information_schema.columns WHERE "
                                            "table_name='track_embeddings' AND column_name='embedding'")).scalar()
        self.assertEqual(bool(with_vector), self._pgvector_available())

        unmanaged = {("column", "embedding"), ("index", "ix_track_embeddings_hnsw")}
        with self.eng.connect() as conn, warnings.catch_warnings():
            warnings.simplefilter("ignore", sa.exc.SAWarning)        # reflected pgvector type is unknown to SA
            mc = MigrationContext.configure(conn, opts={
                "include_object": lambda o, n, t, r, ct: not (r and ct is None and (t, n) in unmanaged)})
            self.assertEqual(compare_metadata(mc, db.metadata), [])

        s = Store(self.url)
        try:
            self.assertEqual(s.vector_backend, "pgvector" if with_vector else "python")
            (a, b) = s.tracks()
            self.assertEqual((a["genre"], a["genres"], a["facts"], b["genre"]), ("pop,indie", ["pop", "indie"],
                                                                                 ["fact"], None))
            s.upsert_track({"path": "/m/c.flac", "title": "C", "artist": "Z", "genre": ["rock", "indie"],
                            "tags": ["x"], "foo": {"n": 1}})
            self.assertEqual([t["path"] for t in s.tracks_by_genre("indie")], ["/m/a.flac", "/m/c.flac"])
            sid = s.create_segment("link", "hi", context={"k": [1, "two"]}, ssml="<speak>hi</speak>",
                                   llm_model="claude-opus-5-5", tts_voice="en-IN-NeerjaNeural")
            seg = s.get_segment(sid)
            self.assertEqual((seg["context"], seg["ssml"], seg["llm_model"]),
                             ({"k": [1, "two"]}, "<speak>hi</speak>", "claude-opus-5-5"))
            s.log_moderation("segment", sid, flagged=False, categories={"x": 0.1}, provider="h")
            self.assertEqual(s.get_segment(sid)["moderation"]["categories"], {"x": 0.1})
            self.assertEqual(s.audit_log()[-1]["details"], {"a": 1})
            # listen sessions
            t0 = dt.datetime.now().replace(microsecond=0) - dt.timedelta(minutes=10)
            s.record_listen_event("s1", "start", t0, client_type="web", user_agent="Mozilla/5.0 Firefox/130.0")
            s.record_listen_event("s1", "stop", t0 + dt.timedelta(seconds=90))
            st = s.listen_stats(t0 - dt.timedelta(minutes=1))
            self.assertEqual((st["sessions"], st["avg_session_s"]), (1, 90.0))
            # embeddings: <=> on pgvector, Python cosine otherwise; same ranking either way
            from selector.similarity import DIM
            vecs = {"/m/a.flac": [1.0, 0.0], "/m/b.flac": [0.9, 0.1], "/m/c.flac": [0.0, 1.0]}
            for p, v in vecs.items():
                s.upsert_embedding(p, v + [0.0] * (DIM - 2))
            got = s.similar_tracks("/m/a.flac", k=2)
            self.assertEqual([p for p, _ in got], ["/m/b.flac", "/m/c.flac"])
            self.assertAlmostEqual(got[0][1], 0.9939, places=3)
            if with_vector:
                with self.eng.connect() as c:
                    self.assertEqual(c.execute(sa.text("SELECT count(*) FROM track_embeddings "
                                                       "WHERE embedding IS NOT NULL")).scalar(), 3)
        finally:
            s.close()

        self._alembic("downgrade", "0001")
        with self.eng.connect() as c:
            self.assertEqual(c.execute(sa.text("SELECT genre FROM tracks ORDER BY id")).scalars().all(),
                             ["pop,indie", None, "rock,indie"])
            self.assertEqual(c.execute(sa.text("SELECT facts_json FROM tracks WHERE id=1")).scalar(), '["fact"]')
        self._alembic("downgrade", "base")
        self.assertEqual(set(sa.inspect(self.eng).get_table_names()) - {"alembic_version"}, set())

    def test_fresh_upgrade_head(self):
        self._alembic("upgrade", "head")
        from models import db
        self.assertEqual(set(sa.inspect(self.eng).get_table_names()) - {"alembic_version"}, set(db.metadata.tables))

    def _genre_type(self):
        with self.eng.connect() as c:
            return c.execute(sa.text("SELECT data_type FROM information_schema.columns WHERE "
                                     "table_name='tracks' AND column_name='genre'")).scalar()

    def _version(self):
        with self.eng.connect() as c:
            return c.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()

    def test_store_migrates_on_start(self):
        """Store() runs `alembic upgrade head` on PostgreSQL: a fresh database ends at head."""
        from models.store import Store
        Store(self.url).engine.dispose()
        self.assertEqual((self._version(), self._genre_type()), ("0002", "ARRAY"))
        Store(self.url).engine.dispose()                       # second start: no-op
        self.assertEqual(self._version(), "0002")

    def test_store_upgrades_a_create_all_database_without_alembic_version(self):
        """Live-stack bug: an earlier release built the schema with create_all (genre TEXT, no
        alembic_version) and the current one added track_embeddings/listen_sessions the same way, so
        `alembic upgrade head` failed on 0001 (DuplicateTable). Store stamps 0001 and upgrades."""
        from models import db
        from models.store import Store
        self._alembic("upgrade", "0001")
        with self.eng.begin() as c:
            c.execute(sa.text("DROP TABLE alembic_version"))
            c.execute(sa.text("INSERT INTO tracks (path, title, artist, genre, facts_json, explicit, active) "
                              "VALUES ('/m/a.flac', 'A', 'X', 'pop, indie', '[\"f\"]', false, true)"))
        db.metadata.create_all(self.eng, tables=[db.metadata.tables["track_embeddings"],
                                                 db.metadata.tables["listen_sessions"]])
        with self.assertLogs("store", "WARNING") as logs:
            store = Store(self.url)
        store.engine.dispose()
        self.assertTrue(any("stamping 0001" in m for m in logs.output), logs.output)
        self.assertEqual((self._version(), self._genre_type()), ("0002", "ARRAY"))
        with self.eng.connect() as c:
            row = c.execute(sa.text("SELECT genre, facts_json FROM tracks")).one()
        self.assertEqual((row[0], row[1]), (["pop", "indie"], ["f"]))

    def test_store_stamps_head_when_create_all_built_current_types(self):
        from models import db
        from models.store import Store
        db.metadata.create_all(self.eng)                       # current types, no alembic_version
        Store(self.url).engine.dispose()
        self.assertEqual((self._version(), self._genre_type()), ("0002", "ARRAY"))


if __name__ == "__main__":
    unittest.main()
