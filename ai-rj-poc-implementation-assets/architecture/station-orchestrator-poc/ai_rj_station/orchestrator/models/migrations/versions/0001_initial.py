"""Initial station schema

ENG-003/020/045: schedule, tracks, segments, play_log, listener_requests, moderation_events,
escalations, analytics_samples, audit_log, consent_records, usage_events.

Frozen copy of models/db.py at revision 0001 (tests/test_models.py checks they match).

Revision ID: 0001
Revises:
Create Date: 2026-10-07
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _id():
    return sa.Column("id", sa.Integer, primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.create_table(
        "schedule", _id(),
        sa.Column("scheduled_at", sa.Text), sa.Column("air_at", sa.Text), sa.Column("kind", sa.Text),
        sa.Column("track_path", sa.Text), sa.Column("title", sa.Text), sa.Column("artist", sa.Text),
        sa.Column("duration_s", sa.Float), sa.Column("file", sa.Text), sa.Column("script", sa.Text),
        sa.Column("info", sa.Text),
    )
    op.create_table(
        "tracks", _id(),
        sa.Column("path", sa.Text, nullable=False, unique=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("artist", sa.Text, nullable=False),
        sa.Column("album", sa.Text), sa.Column("year", sa.Integer), sa.Column("language", sa.String(16)),
        sa.Column("genre", sa.Text), sa.Column("mood", sa.String(32)), sa.Column("bpm", sa.Float),
        sa.Column("energy", sa.Float), sa.Column("valence", sa.Float), sa.Column("popularity", sa.Float),
        sa.Column("explicit", sa.Boolean, nullable=False),
        sa.Column("duration_ms", sa.Integer), sa.Column("intro_ms", sa.Integer), sa.Column("outro_ms", sa.Integer),
        sa.Column("lufs", sa.Float), sa.Column("mbid", sa.String(36)),
        sa.Column("license_ref", sa.Text), sa.Column("license_expires", sa.String(10)),
        sa.Column("facts_json", sa.Text), sa.Column("tags_json", sa.Text), sa.Column("extra_json", sa.Text),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime),
    )
    op.create_table(
        "segments", _id(),
        sa.Column("kind", sa.String(32), nullable=False), sa.Column("program", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("script_text", sa.Text, nullable=False), sa.Column("ssml", sa.Text),
        sa.Column("context_json", sa.Text, nullable=False), sa.Column("info_json", sa.Text),
        sa.Column("moderation_json", sa.Text), sa.Column("audio_path", sa.Text),
        sa.Column("duration_s", sa.Float), sa.Column("air_at", sa.DateTime),
        sa.Column("llm_model", sa.String(64)), sa.Column("tts_voice", sa.String(64)),
        sa.Column("created_at", sa.DateTime), sa.Column("updated_at", sa.DateTime),
    )
    op.create_index("ix_segments_status", "segments", ["status"])
    op.create_table(
        "play_log", _id(),
        sa.Column("rid", sa.String(64)), sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.Text), sa.Column("artist", sa.Text), sa.Column("track_path", sa.Text),
        sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="SET NULL")),
        sa.Column("segment_id", sa.Integer, sa.ForeignKey("segments.id", ondelete="SET NULL")),
        sa.Column("aired_at", sa.DateTime, nullable=False), sa.Column("ended_at", sa.DateTime),
        sa.Column("duration_ms", sa.Integer),
    )
    op.create_index("ix_play_log_aired_at", "play_log", ["aired_at"])
    op.create_index("ix_play_log_rid", "play_log", ["rid"])
    op.create_table(
        "listener_requests", _id(),
        sa.Column("channel", sa.String(16), nullable=False), sa.Column("display_name", sa.Text),
        sa.Column("message", sa.Text), sa.Column("song_query", sa.Text), sa.Column("contact", sa.Text),
        sa.Column("audio_path", sa.Text),
        sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(16), nullable=False), sa.Column("moderation_json", sa.Text),
        sa.Column("created_at", sa.DateTime, nullable=False), sa.Column("updated_at", sa.DateTime),
    )
    op.create_index("ix_listener_requests_status", "listener_requests", ["status"])
    op.create_index("ix_listener_requests_created_at", "listener_requests", ["created_at"])
    op.create_table(
        "moderation_events", _id(),
        sa.Column("target_type", sa.String(16), nullable=False), sa.Column("target_id", sa.String(64)),
        sa.Column("flagged", sa.Boolean, nullable=False), sa.Column("categories_json", sa.Text),
        sa.Column("provider", sa.String(64)), sa.Column("text", sa.Text),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_moderation_events_target", "moderation_events", ["target_type", "target_id"])
    op.create_table(
        "escalations", _id(),
        sa.Column("category", sa.String(32), nullable=False), sa.Column("text", sa.Text),
        sa.Column("source", sa.String(32), nullable=False), sa.Column("ref_id", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False), sa.Column("resolved_at", sa.DateTime),
        sa.Column("resolved_by", sa.Text), sa.Column("note", sa.Text),
    )
    op.create_index("ix_escalations_status", "escalations", ["status"])
    op.create_table(
        "analytics_samples", _id(),
        sa.Column("at", sa.DateTime, nullable=False), sa.Column("mount", sa.String(64), nullable=False),
        sa.Column("listeners", sa.Integer, nullable=False),
    )
    op.create_index("ix_analytics_samples_at", "analytics_samples", ["at"])
    op.create_table(
        "audit_log", _id(),
        sa.Column("at", sa.DateTime, nullable=False), sa.Column("actor", sa.Text, nullable=False),
        sa.Column("action", sa.String(64), nullable=False), sa.Column("details_json", sa.Text),
    )
    op.create_index("ix_audit_log_at", "audit_log", ["at"])
    op.create_table(
        "consent_records", _id(),
        sa.Column("subject", sa.Text, nullable=False), sa.Column("scope", sa.Text, nullable=False),
        sa.Column("document_ref", sa.Text, nullable=False), sa.Column("granted_by", sa.Text, nullable=False),
        sa.Column("granted_at", sa.DateTime, nullable=False), sa.Column("expires", sa.String(10)),
    )
    op.create_table(
        "usage_events", _id(),
        sa.Column("at", sa.DateTime, nullable=False), sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False), sa.Column("units", sa.Float, nullable=False),
        sa.Column("cost_usd", sa.Float, nullable=False),
    )
    op.create_index("ix_usage_events_at", "usage_events", ["at"])


def downgrade() -> None:
    for name in ("usage_events", "consent_records", "audit_log", "analytics_samples", "escalations",
                 "moderation_events", "listener_requests", "play_log", "segments", "tracks", "schedule"):
        op.drop_table(name)
