"""Programmatic Alembic: upgrade the database to head.

Decision (P1): the *engine* owns schema creation, not the CLI. Any command that
opens a project runs :func:`ensure_schema` first, so a freshly cloned repo with
no ``loom.db`` (D-03: the DB is gitignored) works immediately — which matters
most for agents, who may start in a checkout that has never seen `loom init`.

Migrations run on a connection from Loom's own engine, so they inherit the
pragmas (WAL, ``foreign_keys=ON``) and there is a single code path that can
write the schema.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine

__all__ = [
    "HEAD",
    "MIGRATIONS_DIR",
    "alembic_config",
    "current_revision",
    "downgrade_to",
    "ensure_schema",
    "upgrade_to_head",
]

#: The revision every install must be on. A unit test asserts this matches the
#: newest script in ``migrations/versions``, so forgetting to bump it fails CI.
HEAD: str = "0001"

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(engine: Engine) -> Config:
    """Build an Alembic config bound to ``engine`` for programmatic use.

    ``Config()`` without a filename skips ``alembic.ini`` entirely, so an
    installed Loom does not depend on the repo checkout it was installed from.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(hide_password=False))
    # env.py honours this to avoid reconfiguring logging in library code.
    config.attributes["configure_logger"] = False
    return config


def current_revision(engine: Engine) -> str | None:
    """The revision recorded in ``alembic_version``, or ``None`` if unmigrated."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        return context.get_current_revision()


def upgrade_to_head(engine: Engine) -> None:
    """Run every pending migration on ``engine``'s database."""
    config = alembic_config(engine)
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def ensure_schema(engine: Engine) -> None:
    """Upgrade only when the database is behind head.

    Idempotent and cheap after the first call: one ``SELECT * FROM
    alembic_version`` when already current.
    """
    current = current_revision(engine)
    if current == HEAD:
        return
    if current is None:
        upgrade_to_head(engine)
        return
    if current != HEAD:
        upgrade_to_head(engine)


def downgrade_to(engine: Engine, revision: str) -> None:
    """Downgrade for tests and recovery tooling."""
    config = alembic_config(engine)
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)
