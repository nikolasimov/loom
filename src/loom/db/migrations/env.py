"""Alembic environment.

Two entry points share this file:

1. **Programmatic** (the normal case). ``loom.db.migrations.upgrade_to_head``
   builds a ``Config`` and passes an open :class:`sqlalchemy.engine.Connection`
   in ``config.attributes["connection"]``. Migrations then run on Loom's own
   connection, so they inherit its pragmas (WAL, ``foreign_keys=ON``) and
   participate in the same transaction instead of opening a second write path.

2. **CLI** (``alembic upgrade head``). No connection is supplied, so the URL
   from ``alembic.ini`` / the ``sqlalchemy.url`` main option is used. This is
   what developers use to author and inspect migrations.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, engine_from_config, pool

from loom.db.models import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of executing it (``alembic upgrade --sql``)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_with_connection(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table via create-copy-drop-rename, which is what makes future
        # migrations on SQLite possible at all.
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    supplied = config.attributes.get("connection")
    if isinstance(supplied, Connection):
        _run_with_connection(supplied)
        return

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        _run_with_connection(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
