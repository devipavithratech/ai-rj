"""Play queue for the select flow

`play_queue`: songs the admin or the program's RJ picked to play after the AI RJ talk
(docs/platform/ARCHITECTURE.md, select flow). Idempotent like the earlier revisions.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _insp():
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    if not _insp().has_table("play_queue"):
        op.create_table(
            "play_queue",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("track_id", sa.Integer, sa.ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("program_slug", sa.String(64)),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("position", sa.Integer, nullable=False),
            sa.Column("requested_by", sa.Text),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("started_at", sa.DateTime),
            sa.Column("ended_at", sa.DateTime),
        )
    if not any(ix["name"] == "ix_play_queue_status" for ix in _insp().get_indexes("play_queue")):
        op.create_index("ix_play_queue_status", "play_queue", ["status"])


def downgrade() -> None:
    op.drop_index("ix_play_queue_status", table_name="play_queue")
    op.drop_table("play_queue")
