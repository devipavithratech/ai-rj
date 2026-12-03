"""Programs, playlists, script templates, settings; tracks.folder

Platform phase 1 (docs/platform/ARCHITECTURE.md): `programs` (+ `program_slots`, `program_scripts`),
`playlists` (+ `playlist_songs`) and `settings`, and a mood `folder` column on `tracks` (the song
library). Programs are filled from content/programs.yaml by orchestrator/migrate_programs.py; after
that the DB is their source of truth.

Idempotent: tables or columns that Store.create_all already made are kept.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _insp():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _insp().has_table(name)


def _has_column(table: str, col: str) -> bool:
    return any(c["name"] == col for c in _insp().get_columns(table))


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in _insp().get_indexes(table))


def _json():
    return sa.Text().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    if not _has_column("tracks", "folder"):
        with op.batch_alter_table("tracks") as b:
            b.add_column(sa.Column("folder", sa.String(64)))
    if not _has_index("tracks", "ix_tracks_folder"):
        op.create_index("ix_tracks_folder", "tracks", ["folder"])

    if not _has_table("playlists"):
        op.create_table(
            "playlists",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(120), nullable=False, unique=True),
            sa.Column("description", sa.Text),
            sa.Column("mood_folder", sa.String(64)),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime),
        )
    if not _has_table("playlist_songs"):
        op.create_table(
            "playlist_songs",
            sa.Column("playlist_id", sa.Integer, sa.ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("position", sa.Integer, nullable=False),
        )
    if not _has_index("playlist_songs", "ix_playlist_songs_track_id"):
        op.create_index("ix_playlist_songs_track_id", "playlist_songs", ["track_id"])

    if not _has_table("programs"):
        op.create_table(
            "programs",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("slug", sa.String(64), nullable=False, unique=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("description", sa.Text),
            sa.Column("host_name", sa.String(80)),
            sa.Column("rj_user_id", sa.Integer, sa.ForeignKey("admin_users.id", ondelete="SET NULL")),
            sa.Column("mode", sa.String(16), nullable=False),
            sa.Column("music_source", sa.String(16), nullable=False),
            sa.Column("playlist_id", sa.Integer, sa.ForeignKey("playlists.id", ondelete="SET NULL")),
            sa.Column("enabled", sa.Boolean, nullable=False),
            sa.Column("priority", sa.Integer, nullable=False),
            sa.Column("persona", sa.String(64), nullable=False),
            sa.Column("voice", sa.String(64), nullable=False),
            sa.Column("language", sa.String(60)),
            sa.Column("clock", sa.String(64)),
            sa.Column("approval", sa.String(16), nullable=False),
            sa.Column("topics", sa.String(64)),
            sa.Column("bed", sa.String(32)),
            sa.Column("persona_version", sa.String(32)),
            sa.Column("persona_ab_json", _json()),
            sa.Column("show_json", _json()),
            sa.Column("script_tone", sa.String(64)),
            sa.Column("script_language", sa.String(16)),
            sa.Column("talk_every_n_songs", sa.Integer),
            sa.Column("extra_json", _json()),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime),
            sa.Column("updated_by", sa.Text),
        )
    if not _has_table("program_slots"):
        op.create_table(
            "program_slots",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("program_id", sa.Integer, sa.ForeignKey("programs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("days", sa.String(32), nullable=False),
            sa.Column("start_time", sa.String(5), nullable=False),
            sa.Column("end_time", sa.String(5), nullable=False),
            sa.Column("position", sa.Integer, nullable=False),
        )
    if not _has_index("program_slots", "ix_program_slots_program_id"):
        op.create_index("ix_program_slots_program_id", "program_slots", ["program_id"])
    if not _has_table("program_scripts"):
        op.create_table(
            "program_scripts",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("program_id", sa.Integer, sa.ForeignKey("programs.id", ondelete="CASCADE")),
            sa.Column("kind", sa.String(32), nullable=False),
            sa.Column("template", sa.Text, nullable=False),
            sa.Column("enabled", sa.Boolean, nullable=False),
            sa.Column("updated_at", sa.DateTime),
            sa.Column("updated_by", sa.Text),
            sa.UniqueConstraint("program_id", "kind", name="uq_program_scripts_program_kind"),
        )
    if not _has_table("settings"):
        op.create_table(
            "settings",
            sa.Column("key", sa.String(64), primary_key=True),
            sa.Column("value_json", _json()),
            sa.Column("updated_at", sa.DateTime),
            sa.Column("updated_by", sa.Text),
        )


def downgrade() -> None:
    op.drop_table("settings")
    op.drop_table("program_scripts")
    op.drop_index("ix_program_slots_program_id", table_name="program_slots")
    op.drop_table("program_slots")
    op.drop_table("programs")
    op.drop_index("ix_playlist_songs_track_id", table_name="playlist_songs")
    op.drop_table("playlist_songs")
    op.drop_table("playlists")
    op.drop_index("ix_tracks_folder", table_name="tracks")
    with op.batch_alter_table("tracks") as b:
        b.drop_column("folder")
