"""Admin console accounts and sessions

AIRJ-107/108: `admin_users` (email, name, role, scrypt password hash, lockout and forced password
change fields) and `admin_sessions` (SHA-256 of the session cookie token, idle/absolute expiry,
revocation). Replaces the single shared ADMIN_TOKEN as the normal way to sign in; the token stays
available as a switchable break-glass login (ADMIN_TOKEN_ENABLED).

Idempotent: a database whose tables were already created by Store.create_all keeps them.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-26
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if not _has_table("admin_users"):
        op.create_table(
            "admin_users",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("name", sa.Text, nullable=False),
            sa.Column("role", sa.String(32), nullable=False),
            sa.Column("password_hash", sa.Text, nullable=False),
            sa.Column("is_active", sa.Boolean, nullable=False),
            sa.Column("must_change_password", sa.Boolean, nullable=False),
            sa.Column("failed_logins", sa.Integer, nullable=False),
            sa.Column("locked_until", sa.DateTime),
            sa.Column("last_login_at", sa.DateTime),
            sa.Column("password_changed_at", sa.DateTime),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("created_by", sa.Text),
            sa.Column("updated_at", sa.DateTime),
        )
    if not _has_table("admin_sessions"):
        op.create_table(
            "admin_sessions",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("user_id", sa.Integer, sa.ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("last_seen_at", sa.DateTime, nullable=False),
            sa.Column("expires_at", sa.DateTime, nullable=False),
            sa.Column("ip", sa.String(64)),
            sa.Column("ua_family", sa.String(32)),
            sa.Column("revoked_at", sa.DateTime),
        )
    if not _has_index("admin_sessions", "ix_admin_sessions_user_id"):
        op.create_index("ix_admin_sessions_user_id", "admin_sessions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_admin_sessions_user_id", table_name="admin_sessions")
    op.drop_table("admin_sessions")
    op.drop_table("admin_users")
