"""Alembic environment (async). Migrations run as the database OWNER role, never as
pitchfund_app, because they create tables, roles, policies and trigger functions.

Several API containers may start at the same moment (docker-entrypoint.sh runs
`alembic upgrade head` in each). The upgrade therefore takes a PostgreSQL advisory lock
inside its transaction: the second container waits, then finds the database already at
head and does nothing, instead of running the same migration twice."""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import settings
from app.db import models  # noqa: F401  (registers every table on Base.metadata)
from app.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Allow tests to point Alembic at a different database.
config.set_main_option("sqlalchemy.url", os.environ.get("ALEMBIC_DATABASE_URL", settings.database_url))
target_metadata = Base.metadata

# pg_advisory_xact_lock(namespace, key). Namespaces 4242-4245 are used by the application
# (audit chain, wallets, funding events, rate limits); 4246 is the migration lock.
MIGRATION_LOCK = (4246, 1)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        # Taken INSIDE the migration transaction, before Alembic reads alembic_version, and
        # released automatically when that transaction commits or rolls back (SC3).
        connection.execute(text("SELECT pg_advisory_xact_lock(:ns, :key)"), {"ns": MIGRATION_LOCK[0], "key": MIGRATION_LOCK[1]})
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args={"statement_cache_size": settings.db_statement_cache_size},
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
