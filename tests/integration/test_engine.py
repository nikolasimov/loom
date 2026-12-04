"""Spec for slice P1b: the SQLite engine, its pragmas, and `write_tx`.

Read these tests as the contract for `loom/db/engine.py`:

    create_engine_for(path: Path) -> Engine
    write_tx(engine) -> ContextManager[Connection]   # BEGIN IMMEDIATE ... COMMIT

Why the engine exists at all (rather than calling `sqlite3` directly):

- One place sets the four pragmas from PLAN.md section 5 (WAL, foreign_keys,
  busy_timeout, synchronous). Forgetting one of them is the classic SQLite bug.
- One place implements the write transaction. Every caller that "reads, decides,
  then writes" must hold the same lock for the whole decision, or two callers
  can both decide and both write. That is the bug `BEGIN IMMEDIATE` prevents.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from loom.db.engine import create_engine_for, write_tx


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "loom.db"


@pytest.fixture
def engine(db_path: Path) -> object:
    eng = create_engine_for(db_path)
    yield eng
    eng.dispose()


# --- pragmas ---------------------------------------------------------------


def test_pragmas_are_set_on_connect(engine: object) -> None:
    """PLAN.md section 5: WAL, foreign keys on, busy timeout, synchronous NORMAL.

    Read them through the same connection the rest of the code uses, so this
    also proves they survive the connection pool.
    """
    with engine.connect() as conn:  # type: ignore[attr-defined]
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        assert conn.exec_driver_sql("PRAGMA synchronous").scalar_one() == 1  # NORMAL


def test_pragmas_survive_a_new_connection(engine: object) -> None:
    """The pragmas are per-connection in SQLite. If they are set with a raw
    `PRAGMA` in `create_engine_for`, the *second* connection from the pool
    will silently lack them. An event listener is how they stay applied."""
    with engine.connect():  # type: ignore[attr-defined]
        pass

    pool = engine.pool  # type: ignore[attr-defined]
    with pool.connect():
        pass

    with engine.connect() as conn:  # type: ignore[attr-defined]
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_db_file_is_created_on_first_use(db_path: Path) -> None:
    """SQLite creates the file on the first connection, not at create_engine().

    Asserting the file exists right after `create_engine(...).dispose()` would
    be wrong: SQLAlchemy never opened it. The contract is that the engine is
    usable, so the meaningful assertion follows a real connection.
    """
    assert not db_path.exists()
    engine = create_engine_for(db_path)
    with engine.connect():
        pass
    engine.dispose()
    assert db_path.exists()


# --- write_tx: the happy path ----------------------------------------------


def test_write_tx_commits(engine: object) -> None:
    with write_tx(engine) as conn:  # type: ignore[arg-type]
        conn.exec_driver_sql("CREATE TABLE t (x INTEGER)")
        conn.exec_driver_sql("INSERT INTO t (x) VALUES (1)")

    with engine.connect() as conn:  # type: ignore[attr-defined]
        assert conn.exec_driver_sql("SELECT count(*) FROM t").scalar_one() == 1


def test_write_tx_rolls_back_on_exception(engine: object) -> None:
    with engine.connect() as conn:  # type: ignore[attr-defined]
        conn.exec_driver_sql("CREATE TABLE t (x INTEGER)")
        conn.commit()

    with pytest.raises(RuntimeError), write_tx(engine) as conn:  # type: ignore[arg-type]
        conn.exec_driver_sql("INSERT INTO t (x) VALUES (1)")
        raise RuntimeError("boom")

    with engine.connect() as conn:  # type: ignore[attr-defined]
        assert conn.exec_driver_sql("SELECT count(*) FROM t").scalar_one() == 0


# --- the whole point: the write lock is taken before the first read ---------


def test_write_tx_takes_the_write_lock_immediately(engine: object) -> None:
    """BEGIN IMMEDIATE, not a deferred BEGIN.

    Inside the block, before any write, a *second* connection must not be able
    to start writing. With a plain `BEGIN`, SQLite grants the write lock only on
    the first INSERT/UPDATE, so two read-then-write transactions can both read
    the same value and then one blindly overwrites the other.

    The contender uses `write_tx(..., busy_timeout=0)` so it reports the
    conflict at once instead of waiting out the 5 s default.
    """
    other = create_engine_for(Path(engine.url.database))  # type: ignore[attr-defined]
    try:
        with engine.connect() as conn:  # type: ignore[attr-defined]
            conn.exec_driver_sql("CREATE TABLE t (x INTEGER)")
            conn.commit()

        from loom.db.engine import DbBusyError

        with (
            write_tx(engine),  # type: ignore[arg-type]
            pytest.raises(DbBusyError),
            write_tx(other, busy_timeout=0),
        ):
            # No INSERT yet: a deferred BEGIN would still be readable here.
            pass
    finally:
        other.dispose()


def test_two_connections_cannot_interleave_read_then_write(engine: object) -> None:
    """The actual data-loss scenario P1b exists to prevent.

    Both workers read `counter`, then both write `counter + 1`. Without a lock
    held across the read, the final value is 1 (one increment lost) instead of
    2. `write_tx` must make the second worker wait and see the first's write.
    """
    with engine.connect() as conn:  # type: ignore[attr-defined]
        conn.exec_driver_sql("CREATE TABLE counter (n INTEGER)")
        conn.exec_driver_sql("INSERT INTO counter (n) VALUES (0)")
        conn.commit()

    barrier = threading.Barrier(2, timeout=10)
    observed: list[int] = []

    def bump() -> None:
        barrier.wait()
        with write_tx(engine) as conn:  # type: ignore[arg-type]
            current = conn.exec_driver_sql("SELECT n FROM counter").scalar_one()
            observed.append(current)
            conn.exec_driver_sql("UPDATE counter SET n = ?", (current + 1,))

    threads = [threading.Thread(target=bump) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    with engine.connect() as conn:  # type: ignore[attr-defined]
        final = conn.exec_driver_sql("SELECT n FROM counter").scalar_one()

    assert sorted(observed) == [0, 1], "second writer must read the first writer's value"
    assert final == 2


# --- busy handling ---------------------------------------------------------


def test_write_tx_waits_for_a_short_lock_instead_of_failing(engine: object) -> None:
    """A writer that blocks briefly is normal; `write_tx` must wait, not crash.

    Holds the lock from another connection for ~100 ms, well inside the 5 s
    busy_timeout, and asserts the write transaction still succeeds.
    """
    other = create_engine_for(Path(engine.url.database))  # type: ignore[attr-defined]
    try:
        with engine.connect() as conn:  # type: ignore[attr-defined]
            conn.exec_driver_sql("CREATE TABLE t (x INTEGER)")
            conn.commit()

        holder = other.connect()
        holder.exec_driver_sql("BEGIN IMMEDIATE")
        revert = threading.Timer(0.2, lambda: (holder.rollback(), holder.close()))
        revert.start()

        started = time.monotonic()
        with write_tx(engine) as conn:  # type: ignore[arg-type]
            conn.exec_driver_sql("INSERT INTO t (x) VALUES (1)")
        waited = time.monotonic() - started
        revert.join()

        assert waited >= 0.1, "should have blocked on the other writer"
    finally:
        other.dispose()


def test_write_tx_raises_a_loom_error_when_the_lock_never_frees(engine: object) -> None:
    """When the lock is held longer than the retry budget, the failure must be
    a typed LoomError with a hint, not a raw sqlalchemy/sqlite exception.

    The retry budget is passed in as a keyword so the test does not wait 5 s;
    the default is the 5 s busy_timeout.
    """
    from loom.core.errors import LoomError

    other = create_engine_for(Path(engine.url.database))  # type: ignore[attr-defined]
    try:
        with engine.connect() as conn:  # type: ignore[attr-defined]
            conn.exec_driver_sql("CREATE TABLE t (x INTEGER)")
            conn.commit()

        holder = other.connect()
        holder.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            with (
                pytest.raises(LoomError) as excinfo,
                write_tx(engine, busy_timeout=0.2),  # type: ignore[arg-type]
            ):
                pass
        finally:
            holder.rollback()
            holder.close()

        assert excinfo.value.code
        assert excinfo.value.hint
    finally:
        other.dispose()
