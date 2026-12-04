"""SQLite engine setup and the one write-transaction helper.

Read this module top to bottom once; the comments are the tutorial.

The short version:

    from loom.db.engine import create_engine_for, write_tx

    engine = create_engine_for(project.resolve_db_path(settings))

    with write_tx(engine) as conn:          # holds the DB's write lock
        current = conn.exec_driver_sql("SELECT ...").scalar_one()
        conn.exec_driver_sql("UPDATE ...", (new_value,))
    # committed here, or rolled back if the block raised
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import Connection
from sqlalchemy.exc import OperationalError

from loom.core.errors import LoomError

__all__ = ["DbBusyError", "create_engine_for", "write_tx"]

DEFAULT_BUSY_TIMEOUT_S = 5.0


class DbBusyError(LoomError):
    """The database stayed locked longer than the caller was willing to wait."""

    code = "db_busy"


def create_engine_for(path: Path) -> Engine:
    """Open ``path`` and configure every connection the pool hands out.

    ``path`` is an absolute path (``LoomProject.resolve_db_path`` guarantees
    that); the parent directory is created if needed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(f"sqlite:///{path}", future=True)

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]

        # WAL lets readers run while one writer commits. It is a property of
        # the *file*, not the connection, but re-stating it is harmless.
        cursor.execute("PRAGMA journal_mode=WAL")

        cursor.execute("PRAGMA synchronous=NORMAL")

        cursor.execute("PRAGMA foreign_keys=ON")

        busy_ms = int(DEFAULT_BUSY_TIMEOUT_S * 1000)
        cursor.execute(f"PRAGMA busy_timeout={busy_ms}")

        cursor.close()

    return engine


@contextmanager
def write_tx(
    engine: Engine, *, busy_timeout: float = DEFAULT_BUSY_TIMEOUT_S
) -> Iterator[Connection]:
    """Run ``with``-block code inside one ``BEGIN IMMEDIATE`` transaction.

    Why IMMEDIATE matters: a plain ``BEGIN`` takes SQLite's write lock only at
    the first INSERT/UPDATE. Two callers could both read ``status='todo'``,
    both decide to claim it, and one would silently overwrite the other. Taking
    the write lock up front makes the second caller wait until this block
    commits, so it reads the new state.

    The yielded object is a SQLAlchemy ``Connection`` (autocommit), so callers
    can use ORM ``select()``/``update()`` or ``exec_driver_sql``.

    Raises:
        DbBusyError: when the lock does not become available within
            ``busy_timeout`` seconds.
    """
    # AUTOCOMMIT stops SQLAlchemy from emitting its own deferred BEGIN, so the
    # BEGIN we issue below is the only one.
    connection = engine.connect()
    autocommit = connection.execution_options(isolation_level="AUTOCOMMIT")

    try:
        _begin_immediate(autocommit, busy_timeout)
        try:
            yield autocommit
        except BaseException:
            autocommit.exec_driver_sql("ROLLBACK")
            raise
        else:
            autocommit.exec_driver_sql("COMMIT")
    finally:
        autocommit.close()
        connection.close()


def _begin_immediate(conn: Connection, busy_timeout: float) -> None:
    """Issue ``BEGIN IMMEDIATE``, translating lock timeouts into DbBusyError."""
    # Per-write override of the connection default; SQLite's own busy handler
    # then blocks internally for this long before reporting "database is locked".
    conn.exec_driver_sql(f"PRAGMA busy_timeout={int(max(busy_timeout, 0) * 1000)}")

    started = time.monotonic()
    try:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
    except OperationalError as exc:
        message = str(exc)
        if "database is locked" not in message and "locked" not in message:
            raise
        waited = time.monotonic() - started
        raise DbBusyError(
            f"The database stayed locked for {waited:.2f}s.",
            hint=("Another process is writing to the same .loom/loom.db. Wait a moment and retry."),
        ) from exc
