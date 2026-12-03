"""Station schema (SQLAlchemy 2.0 Core). Portable across SQLite (local/PoC) and PostgreSQL 16 (prod).

Dialect variants (ENG-020, revision 0002):
  * `*_json` columns are `JsonText`: TEXT on SQLite, JSONB on PostgreSQL. Either way the Store
    reads and writes json.dumps text, so callers see the same values on both databases.
  * `tracks.genre` is `TextList`: comma-separated TEXT on SQLite, TEXT[] (GIN-indexed) on PostgreSQL.
    Bind a list or a "pop,indie" string; reads return the comma-joined string on both.
  * `track_embeddings.embedding` (pgvector `vector(N)`) exists only on PostgreSQL with the `vector`
    extension; it is added by the migration, not declared here, and the portable `vector_json` copy is
    always written (ENG-103).
Timestamps are naive DateTime in station-local time (the same clock the station uses for air_at).
The `schedule` table keeps the exact columns of the original library.Store so existing station.db
files keep working.

Any change here needs a new Alembic revision in models/migrations/versions/."""
from __future__ import annotations

import json

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

metadata = sa.MetaData()


class JsonText(sa.types.TypeDecorator):
    """JSON stored as TEXT (SQLite) or JSONB (PostgreSQL); the Python side is always json text."""
    impl = sa.Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.JSONB())
        return dialect.type_descriptor(sa.Text())

    def process_bind_param(self, value, dialect):
        if value is None or dialect.name != "postgresql":
            return value
        if not isinstance(value, str):
            return value
        try:
            return json.loads(value)          # the JSONB bind processor serialises it again
        except ValueError:
            return value                      # plain text -> stored as a JSON string

    def process_result_value(self, value, dialect):
        if value is None or dialect.name != "postgresql":
            return value
        return json.dumps(value, ensure_ascii=False)      # the driver already decoded the JSONB value


class TextList(sa.types.TypeDecorator):
    """A list of short strings: TEXT[] on PostgreSQL, comma-separated TEXT elsewhere. Reads return the
    comma-joined string ("pop,indie") on every dialect so existing callers are unaffected."""
    impl = sa.Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.ARRAY(sa.Text()))
        return dialect.type_descriptor(sa.Text())

    @staticmethod
    def split(value) -> list[str]:
        items = value.split(",") if isinstance(value, str) else list(value)
        return [str(x).strip() for x in items if str(x).strip()]

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        items = self.split(value)
        if not items:
            return None
        return items if dialect.name == "postgresql" else ",".join(items)

    def process_result_value(self, value, dialect):
        if isinstance(value, (list, tuple)):
            return ",".join(value) or None
        return value

# What the playout scheduled (written when an item is pushed; feeds selector history).
schedule = sa.Table(
    "schedule", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("scheduled_at", sa.Text),
    sa.Column("air_at", sa.Text),
    sa.Column("kind", sa.Text),
    sa.Column("track_path", sa.Text),
    sa.Column("title", sa.Text),
    sa.Column("artist", sa.Text),
    sa.Column("duration_s", sa.Float),
    sa.Column("file", sa.Text),
    sa.Column("script", sa.Text),
    sa.Column("info", sa.Text),
)

# Music library (ENG-020/021). Keyed by file path; mirrors rj_poc.Track sidecar fields.
tracks = sa.Table(
    "tracks", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("path", sa.Text, nullable=False, unique=True),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("artist", sa.Text, nullable=False),
    sa.Column("album", sa.Text),
    sa.Column("year", sa.Integer),
    sa.Column("language", sa.String(16)),
    sa.Column("genre", TextList),                    # TEXT[] + GIN on PostgreSQL
    sa.Column("mood", sa.String(32)),
    sa.Column("bpm", sa.Float),
    sa.Column("energy", sa.Float),
    sa.Column("valence", sa.Float),
    sa.Column("popularity", sa.Float),
    sa.Column("explicit", sa.Boolean, nullable=False, default=False),
    sa.Column("duration_ms", sa.Integer),
    sa.Column("intro_ms", sa.Integer),
    sa.Column("outro_ms", sa.Integer),
    sa.Column("lufs", sa.Float),
    sa.Column("mbid", sa.String(36)),
    sa.Column("license_ref", sa.Text),
    sa.Column("license_expires", sa.String(10)),      # ISO date
    sa.Column("facts_json", JsonText),                # list of str or {fact, source_url}
    sa.Column("tags_json", JsonText),
    sa.Column("extra_json", JsonText),                # any other sidecar keys
    sa.Column("active", sa.Boolean, nullable=False, default=True),
    sa.Column("created_at", sa.DateTime),
    sa.Column("updated_at", sa.DateTime),
    sa.Column("folder", sa.String(64)),               # mood folder (love, hits, melody, ...), revision 0004
    sa.Index("ix_tracks_genre", "genre", postgresql_using="gin"),
    sa.Index("ix_tracks_folder", "folder"),
)

# Every generated spoken segment, with the exact LLM context (audit, ENG-045) and review status (ENG-054).
segments = sa.Table(
    "segments", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("program", sa.String(64)),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("script_text", sa.Text, nullable=False),
    sa.Column("ssml", sa.Text),
    sa.Column("context_json", JsonText, nullable=False),
    sa.Column("info_json", JsonText),
    sa.Column("moderation_json", JsonText),
    sa.Column("audio_path", sa.Text),
    sa.Column("duration_s", sa.Float),
    sa.Column("air_at", sa.DateTime),
    sa.Column("llm_model", sa.String(64)),
    sa.Column("tts_voice", sa.String(64)),
    sa.Column("created_at", sa.DateTime),
    sa.Column("updated_at", sa.DateTime),
    sa.Index("ix_segments_status", "status"),
)

# What actually aired (start/end from playout metadata), ENG-045.
play_log = sa.Table(
    "play_log", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("rid", sa.String(64)),
    sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("title", sa.Text),
    sa.Column("artist", sa.Text),
    sa.Column("track_path", sa.Text),
    sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="SET NULL")),
    sa.Column("segment_id", sa.Integer, sa.ForeignKey("segments.id", ondelete="SET NULL")),
    sa.Column("aired_at", sa.DateTime, nullable=False),
    sa.Column("ended_at", sa.DateTime),
    sa.Column("duration_ms", sa.Integer),
    sa.Index("ix_play_log_aired_at", "aired_at"),
    sa.Index("ix_play_log_rid", "rid"),
)

# Listener dedications / song requests (personal data -> purge_listener_data, ENG-113).
listener_requests = sa.Table(
    "listener_requests", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("channel", sa.String(16), nullable=False),
    sa.Column("display_name", sa.Text),
    sa.Column("message", sa.Text),
    sa.Column("song_query", sa.Text),
    sa.Column("contact", sa.Text),
    sa.Column("audio_path", sa.Text),
    sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="SET NULL")),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("moderation_json", JsonText),
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("updated_at", sa.DateTime),
    sa.Index("ix_listener_requests_status", "status"),
    sa.Index("ix_listener_requests_created_at", "created_at"),
)

moderation_events = sa.Table(
    "moderation_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("target_type", sa.String(16), nullable=False),     # segment | request | call | ...
    sa.Column("target_id", sa.String(64)),
    sa.Column("flagged", sa.Boolean, nullable=False),
    sa.Column("categories_json", JsonText),
    sa.Column("provider", sa.String(64)),
    sa.Column("text", sa.Text),
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Index("ix_moderation_events_target", "target_type", "target_id"),
)

escalations = sa.Table(
    "escalations", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("category", sa.String(32), nullable=False),
    sa.Column("text", sa.Text),
    sa.Column("source", sa.String(32), nullable=False),
    sa.Column("ref_id", sa.String(64)),
    sa.Column("status", sa.String(16), nullable=False),          # open | resolved
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("resolved_at", sa.DateTime),
    sa.Column("resolved_by", sa.Text),
    sa.Column("note", sa.Text),
    sa.Index("ix_escalations_status", "status"),
)

analytics_samples = sa.Table(
    "analytics_samples", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("at", sa.DateTime, nullable=False),
    sa.Column("mount", sa.String(64), nullable=False),
    sa.Column("listeners", sa.Integer, nullable=False),
    sa.Index("ix_analytics_samples_at", "at"),
)

audit_log = sa.Table(
    "audit_log", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("at", sa.DateTime, nullable=False),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("action", sa.String(64), nullable=False),
    sa.Column("details_json", JsonText),
    sa.Index("ix_audit_log_at", "at"),
)

# Voice rights / listener consent (ENG-112, ENG-113).
consent_records = sa.Table(
    "consent_records", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("subject", sa.Text, nullable=False),               # voice id, person, listener ref
    sa.Column("scope", sa.Text, nullable=False),
    sa.Column("document_ref", sa.Text, nullable=False),          # signed contract / form location
    sa.Column("granted_by", sa.Text, nullable=False),
    sa.Column("granted_at", sa.DateTime, nullable=False),
    sa.Column("expires", sa.String(10)),                         # ISO date or NULL
)

# Metered spend: LLM tokens, TTS characters, bandwidth (ENG-105).
usage_events = sa.Table(
    "usage_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("at", sa.DateTime, nullable=False),
    sa.Column("kind", sa.String(32), nullable=False),            # llm_tokens | tts_chars | bandwidth_mb | ...
    sa.Column("provider", sa.String(64), nullable=False),
    sa.Column("units", sa.Float, nullable=False),
    sa.Column("cost_usd", sa.Float, nullable=False),
    sa.Index("ix_usage_events_at", "at"),
)


# Metadata/audio embedding per track (ENG-103). `vector_json` is the portable copy (Python cosine
# fallback on SQLite); on PostgreSQL + pgvector the migration adds `embedding vector(EMBEDDING_DIM)`
# with an HNSW cosine index and the Store keeps both in sync.
EMBEDDING_DIM = 36            # == selector.similarity.DIM for model "meta-v1" (frozen in migration 0002)
track_embeddings = sa.Table(
    "track_embeddings", metadata,
    sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("model", sa.String(32), nullable=False),
    sa.Column("dim", sa.Integer, nullable=False),
    sa.Column("vector_json", sa.Text, nullable=False),    # JSON list of floats
    sa.Column("updated_at", sa.DateTime),
)

# Per-listener sessions from the web/mobile player (ENG-074): one row per session id, updated by
# Store.record_listen_event(). No IP or listener identity: only the user-agent family.
listen_sessions = sa.Table(
    "listen_sessions", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.String(64), nullable=False, unique=True),
    sa.Column("client_type", sa.String(16)),                     # web | mobile | embed | ...
    sa.Column("ua_family", sa.String(32)),                       # Chrome | Safari | Android app | ...
    sa.Column("started_at", sa.DateTime, nullable=False),
    sa.Column("last_event_at", sa.DateTime, nullable=False),
    sa.Column("ended_at", sa.DateTime),
    sa.Column("playing_since", sa.DateTime),                     # open play interval (NULL while paused)
    sa.Column("seconds_listened", sa.Float, nullable=False, default=0.0),
    sa.Column("skip_count", sa.Integer, nullable=False, default=0),
    sa.Column("pause_count", sa.Integer, nullable=False, default=0),
    sa.Index("ix_listen_sessions_started_at", "started_at"),
)


# Admin console accounts and sessions (AIRJ-107/108, revision 0003). Listeners have no accounts.
# `role` is one of api/auth.py ROLES; passwords are stored only as salted scrypt hashes and session
# tokens only as SHA-256 hashes (the raw token lives in the browser's httpOnly cookie).
admin_users = sa.Table(
    "admin_users", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("email", sa.String(254), nullable=False, unique=True),     # stored lower-case
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("role", sa.String(32), nullable=False),
    sa.Column("password_hash", sa.Text, nullable=False),
    sa.Column("is_active", sa.Boolean, nullable=False, default=True),
    sa.Column("must_change_password", sa.Boolean, nullable=False, default=False),
    sa.Column("failed_logins", sa.Integer, nullable=False, default=0),
    sa.Column("locked_until", sa.DateTime),
    sa.Column("last_login_at", sa.DateTime),
    sa.Column("password_changed_at", sa.DateTime),
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("created_by", sa.Text),
    sa.Column("updated_at", sa.DateTime),
)

admin_sessions = sa.Table(
    "admin_sessions", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("last_seen_at", sa.DateTime, nullable=False),
    sa.Column("expires_at", sa.DateTime, nullable=False),               # absolute lifetime
    sa.Column("ip", sa.String(64)),
    sa.Column("ua_family", sa.String(32)),
    sa.Column("revoked_at", sa.DateTime),
    sa.Index("ix_admin_sessions_user_id", "user_id"),
)


# Programs, playlists, script templates and settings (platform phase 1, revision 0004). After the
# YAML -> DB migration (orchestrator/migrate_programs.py) these are the source of truth for programs;
# content/programs.yaml is read-only legacy. `tracks` above is the song library ("songs").
PROGRAM_MODES = ("ai_rj", "manual", "default")
from tts.prosody import EMOTIONS as SCRIPT_EMOTIONS  # noqa: E402  (stdlib-only module, no cycle)
MUSIC_SOURCES = ("library", "feed")

playlists = sa.Table(
    "playlists", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("name", sa.String(120), nullable=False, unique=True),
    sa.Column("description", sa.Text),
    sa.Column("mood_folder", sa.String(64)),          # set: a "smart" playlist of every song in that folder
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("updated_at", sa.DateTime),
)

playlist_songs = sa.Table(
    "playlist_songs", metadata,
    sa.Column("playlist_id", sa.Integer, sa.ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("position", sa.Integer, nullable=False, default=0),
    sa.Index("ix_playlist_songs_track_id", "track_id"),
)

programs = sa.Table(
    "programs", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("slug", sa.String(64), nullable=False, unique=True),     # the legacy programs.yaml id
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("description", sa.Text),
    sa.Column("host_name", sa.String(80)),                             # RJ shown to listeners
    sa.Column("rj_user_id", sa.Integer, sa.ForeignKey("admin_users.id", ondelete="SET NULL")),
    sa.Column("mode", sa.String(16), nullable=False, default="ai_rj"),           # PROGRAM_MODES
    sa.Column("music_source", sa.String(16), nullable=False, default="library"),  # MUSIC_SOURCES
    sa.Column("playlist_id", sa.Integer, sa.ForeignKey("playlists.id", ondelete="SET NULL")),
    sa.Column("enabled", sa.Boolean, nullable=False, default=True),
    sa.Column("priority", sa.Integer, nullable=False, default=0),      # overlapping slots: lower airs
    sa.Column("persona", sa.String(64), nullable=False),
    sa.Column("voice", sa.String(64), nullable=False),
    sa.Column("language", sa.String(60)),
    sa.Column("clock", sa.String(64)),
    sa.Column("approval", sa.String(16), nullable=False, default="auto"),
    sa.Column("topics", sa.String(64)),
    sa.Column("bed", sa.String(32)),
    sa.Column("persona_version", sa.String(32)),
    sa.Column("persona_ab_json", JsonText),
    sa.Column("show_json", JsonText),
    sa.Column("script_tone", sa.String(64)),                           # phase 3
    sa.Column("script_language", sa.String(16)),                       # tamil | english | tanglish
    sa.Column("talk_every_n_songs", sa.Integer),
    sa.Column("music_folder", sa.String(64)),                          # songs for the hour (revision 0006)
    sa.Column("script_emotion", sa.String(16)),                        # a tts.prosody emotion (0006)
    sa.Column("extra_json", JsonText),                                 # any other legacy YAML keys
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("updated_at", sa.DateTime),
    sa.Column("updated_by", sa.Text),
)

program_slots = sa.Table(
    "program_slots", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("program_id", sa.Integer, sa.ForeignKey("programs.id", ondelete="CASCADE"), nullable=False),
    sa.Column("days", sa.String(32), nullable=False),                  # "mon,tue,wed"
    sa.Column("start_time", sa.String(5), nullable=False),             # HH:MM station time
    sa.Column("end_time", sa.String(5), nullable=False),               # earlier than start = overnight
    sa.Column("position", sa.Integer, nullable=False, default=0),
    sa.Index("ix_program_slots_program_id", "program_id"),
)

program_scripts = sa.Table(
    "program_scripts", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("program_id", sa.Integer, sa.ForeignKey("programs.id", ondelete="CASCADE")),   # NULL = default mode
    sa.Column("kind", sa.String(32), nullable=False),                  # intro | link | outro (0006; was "talk")
    sa.Column("template", sa.Text, nullable=False),                    # {song_title} {artist} {program_name} ...
    sa.Column("enabled", sa.Boolean, nullable=False, default=True),
    sa.Column("read_as_written", sa.Boolean, nullable=False, default=False),   # 0007: read word for word
    sa.Column("updated_at", sa.DateTime),
    sa.Column("updated_by", sa.Text),
    sa.UniqueConstraint("program_id", "kind", name="uq_program_scripts_program_kind"),
)

# Songs the admin / the program's RJ picked to play next (select flow, revision 0005). The orchestrator
# plays them in order after the AI RJ talk; status: queued -> playing -> played (or removed / skipped).
QUEUE_STATUSES = ("queued", "playing", "played", "removed", "skipped")

play_queue = sa.Table(
    "play_queue", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False),
    sa.Column("program_slug", sa.String(64)),                         # program on air when it was picked
    sa.Column("status", sa.String(16), nullable=False, default="queued"),
    sa.Column("position", sa.Integer, nullable=False, default=0),
    sa.Column("requested_by", sa.Text),
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("started_at", sa.DateTime),
    sa.Column("ended_at", sa.DateTime),
    sa.Index("ix_play_queue_status", "status"),
)

settings = sa.Table(
    "settings", metadata,
    sa.Column("key", sa.String(64), primary_key=True),
    sa.Column("value_json", JsonText),
    sa.Column("updated_at", sa.DateTime),
    sa.Column("updated_by", sa.Text),
)


def default_url() -> str:
    """DATABASE_URL, else SQLite in DATA_DIR."""
    from paths import data_dir, secret
    url = secret("DATABASE_URL").strip()
    if url:
        return url
    return f"sqlite:///{(data_dir() / 'station.db').as_posix()}"
