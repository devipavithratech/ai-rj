"""Talk scripts: read word for word

`program_scripts.read_as_written`: when true, the AI RJ voice reads the script exactly as written
(variables filled in) instead of the AI writer composing a talk from it as guidance. Works without an LLM.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("program_scripts")}
    if "read_as_written" not in cols:
        with op.batch_alter_table("program_scripts") as b:
            b.add_column(sa.Column("read_as_written", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("program_scripts") as b:
        b.drop_column("read_as_written")
