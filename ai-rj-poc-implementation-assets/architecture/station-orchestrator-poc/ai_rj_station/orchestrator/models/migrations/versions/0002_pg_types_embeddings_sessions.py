"""PostgreSQL-native types, track embeddings (pgvector), listen sessions

ENG-020: on PostgreSQL `tracks.genre` becomes TEXT[] with a GIN index and every `*_json` column
becomes JSONB (existing rows converted in place; text that is not valid JSON is kept as a JSON
string, never dropped). SQLite keeps TEXT (models.db.TextList / JsonText bridge the difference)
and only gets a plain index on genre.
ENG-103: `track_embeddings` (portable `vector_json`); on PostgreSQL with the pgvector extension
available, also `embedding vector(36)` + an HNSW cosine index. Skipped (with a notice) when the
extension is not installed on the server or cannot be created by this role.
ENG-074: `listen_sessions` (per-player-session listening time, skips, pauses).

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-08
"""
from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

EMBEDDING_DIM = 36            # frozen: models.db.EMBEDDING_DIM / selector.similarity.DIM at this revision
JSON_COLUMNS = [
    ("tracks", "facts_json"), ("tracks", "tags_json"), ("tracks", "extra_json"),
    ("segments", "context_json"), ("segments", "info_json"), ("segments", "moderation_json"),
    ("listener_requests", "moderation_json"), ("moderation_events", "categories_json"),
    ("audit_log", "details_json"),
]

# Data-preserving TEXT -> JSONB cast: invalid JSON becomes a JSON string instead of failing the migration.
_TRY_JSONB = """
CREATE OR REPLACE FUNCTION pg_temp.airj_try_jsonb(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF t IS NULL THEN RETURN NULL; END IF;
  RETURN t::jsonb;
EXCEPTION WHEN others THEN
  RETURN to_jsonb(t);
END $$;
"""


def _is_pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _add_pgvector() -> None:
    bind = op.get_bind()
    if not bind.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar():
        log.warning("pgvector extension not available on this server: track_embeddings.embedding skipped "
                    "(similarity falls back to Python cosine over vector_json)")
        return
    try:
        with bind.begin_nested():                 # savepoint: a permission error must not abort the migration
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except sa.exc.DBAPIError as e:
        log.warning("could not CREATE EXTENSION vector (%s): embedding column skipped", e.orig)
        return
    op.execute(f"ALTER TABLE track_embeddings ADD COLUMN embedding vector({EMBEDDING_DIM})")
    op.execute("CREATE INDEX ix_track_embeddings_hnsw ON track_embeddings "
               "USING hnsw (embedding vector_cosine_ops)")


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(op.get_bind()).get_indexes(table))


def _pg_type(table: str, col: str) -> str | None:
    return op.get_bind().execute(sa.text(
        "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND table_name = :t AND column_name = :c"), {"t": table, "c": col}).scalar()


def upgrade() -> None:
    # Idempotent on a database that an earlier release built with Store.create_all and that was stamped
    # at 0001 (models.store.Store._migrate_postgres): columns already converted, tables and indexes
    # already created are kept as they are.
    if _is_pg():
        op.execute(_TRY_JSONB)
        for table, col in JSON_COLUMNS:
            if _pg_type(table, col) != "jsonb":
                op.execute(f"ALTER TABLE {table} ALTER COLUMN {col} TYPE JSONB USING pg_temp.airj_try_jsonb({col})")
        if _pg_type("tracks", "genre") != "ARRAY":
            op.execute(r"""ALTER TABLE tracks ALTER COLUMN genre TYPE TEXT[] USING
                           CASE WHEN genre IS NULL OR btrim(genre) = '' THEN NULL
                                ELSE array_remove(regexp_split_to_array(btrim(genre), '\s*,\s*'), '') END""")
        if _has_index("tracks", "ix_tracks_genre"):          # b-tree from create_all: GIN replaces it
            op.drop_index("ix_tracks_genre", table_name="tracks")
        op.create_index("ix_tracks_genre", "tracks", ["genre"], postgresql_using="gin")
    elif not _has_index("tracks", "ix_tracks_genre"):
        op.create_index("ix_tracks_genre", "tracks", ["genre"])

    if not _has_table("track_embeddings"):
        op.create_table(
            "track_embeddings",
            sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("model", sa.String(32), nullable=False), sa.Column("dim", sa.Integer, nullable=False),
            sa.Column("vector_json", sa.Text, nullable=False), sa.Column("updated_at", sa.DateTime),
        )
    if not _has_table("listen_sessions"):
        op.create_table(
            "listen_sessions",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.String(64), nullable=False, unique=True),
            sa.Column("client_type", sa.String(16)), sa.Column("ua_family", sa.String(32)),
            sa.Column("started_at", sa.DateTime, nullable=False), sa.Column("last_event_at", sa.DateTime, nullable=False),
            sa.Column("ended_at", sa.DateTime), sa.Column("playing_since", sa.DateTime),
            sa.Column("seconds_listened", sa.Float, nullable=False),
            sa.Column("skip_count", sa.Integer, nullable=False), sa.Column("pause_count", sa.Integer, nullable=False),
        )
    if not _has_index("listen_sessions", "ix_listen_sessions_started_at"):
        op.create_index("ix_listen_sessions_started_at", "listen_sessions", ["started_at"])
    if _is_pg() and _pg_type("track_embeddings", "embedding") is None:
        _add_pgvector()


def downgrade() -> None:
    op.drop_index("ix_listen_sessions_started_at", table_name="listen_sessions")
    op.drop_table("listen_sessions")
    op.drop_table("track_embeddings")             # takes the pgvector column + index with it
    op.drop_index("ix_tracks_genre", table_name="tracks")
    if _is_pg():
        op.execute("ALTER TABLE tracks ALTER COLUMN genre TYPE TEXT USING array_to_string(genre, ',')")
        for table, col in JSON_COLUMNS:
            op.execute(f"ALTER TABLE {table} ALTER COLUMN {col} TYPE TEXT USING {col}::text")
