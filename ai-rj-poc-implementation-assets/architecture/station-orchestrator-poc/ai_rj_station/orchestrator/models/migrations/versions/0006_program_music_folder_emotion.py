"""Program music folder + script emotion; talk scripts become intro scripts

Mirror / select flows (docs/platform/ARCHITECTURE.md): `programs.music_folder` (was a key in extra_json)
and `programs.script_emotion` become columns; program_scripts kind "talk" is renamed "intro" (the talk at
program start; "link" and "outro" are new kinds). Backfill is idempotent: a second run changes nothing.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-28
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _has_column(table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(op.get_bind()).get_columns(table))


def _loads(v):
    if v in (None, ""):
        return {}
    if isinstance(v, dict):
        return v
    try:
        out = json.loads(v)
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def upgrade() -> None:
    with op.batch_alter_table("programs") as b:
        if not _has_column("programs", "music_folder"):
            b.add_column(sa.Column("music_folder", sa.String(64)))
        if not _has_column("programs", "script_emotion"):
            b.add_column(sa.Column("script_emotion", sa.String(16)))
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    rows = bind.execute(sa.text("SELECT id, music_folder, extra_json FROM programs")).fetchall()
    for pid, folder, extra in rows:
        data = _loads(extra)
        if "music_folder" not in data:
            continue
        moved = str(data.pop("music_folder") or "").strip().lower() or None
        new_extra = json.dumps(data, ensure_ascii=False) if data else None
        stmt = ("UPDATE programs SET music_folder = COALESCE(music_folder, :f), extra_json = CAST(:e AS JSONB) "
                "WHERE id = :i") if is_pg else \
            "UPDATE programs SET music_folder = COALESCE(music_folder, :f), extra_json = :e WHERE id = :i"
        bind.execute(sa.text(stmt), {"f": moved, "e": new_extra, "i": pid})
    bind.execute(sa.text("UPDATE program_scripts SET kind = 'intro' WHERE kind = 'talk'"))


def downgrade() -> None:
    op.get_bind().execute(sa.text("UPDATE program_scripts SET kind = 'talk' WHERE kind = 'intro'"))
    with op.batch_alter_table("programs") as b:
        b.drop_column("script_emotion")
        b.drop_column("music_folder")
