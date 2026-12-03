"""Alembic environment. URL precedence: `-x url=...`, DATABASE_URL, sqlite:///<DATA_DIR>/station.db."""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

import sqlalchemy as sa
from alembic import context

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))     # orchestrator/ (flat imports)
from models.db import default_url, metadata  # noqa: E402

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.confdig_file_name, disable_existing_loggers=False)
target_metadata = metadata


# Created by revision 0002 only where pgvector exists; not in metadata, so autogenerate must not drop it.
_UNMANAGED = {("column", "embedding"), ("index", "ix_track_embeddings_hnsw")}


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    return not (reflected and compare_to is None and (type_, name) in _UNMANAGED)


def _url() -> str:
    return context.get_x_argument(as_dictionary=True).get("url") or default_url()


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"}, render_as_batch=True,
                      include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = sa.create_engine(_url(), poolclass=sa.pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True,
                          include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
