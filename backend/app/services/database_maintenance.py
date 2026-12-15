"""SQLite freelist reclamation and planner statistics (Spec 128 P4).

Nothing here runs on a request path:

- ``run_startup_maintenance`` runs once, after migrations and before the API
  accepts requests. It makes sure the Cell-list and sample-picker covering
  indexes have their fixed planner statistics (migrations 0008 and 0009), and runs ``VACUUM`` when the freelist is at least 25 % of the file
  and at least 32 MB, and the disk has room for a full copy. In the same pass
  it switches ``auto_vacuum`` to ``INCREMENTAL``; SQLite applies that only if
  the pragma is set *before* ``VACUUM``.
- ``run_idle_maintenance`` runs from the cache maintenance thread. Once
  ``auto_vacuum`` is incremental it returns free pages in bounded steps with
  ``PRAGMA incremental_vacuum(N)``.

This is not a schema change, so the migration backup rules do not apply.
``VACUUM`` is atomic: an interrupted run leaves the previous database intact.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

VACUUM_MIN_FREELIST_RATIO = 0.25
VACUUM_MIN_FREELIST_BYTES = 32 * 1024 * 1024
VACUUM_FREE_DISK_MARGIN_BYTES = 256 * 1024 * 1024
INCREMENTAL_VACUUM_PAGES = 2048
INCREMENTAL_VACUUM_MIN_FREE_PAGES = 256
AUTO_VACUUM_INCREMENTAL = 2
SOURCE_LIST_INDEX = "ix_source_files_cell_list"
# SQLite's own row estimate for a table without statistics, as in migration
# 0008. A measured count would make small libraries scan source_files for
# ``hash IN (...)`` lookups, reading every header_meta.
FIXED_TABLE_ROWS = 1048576
# Spec 128.1: the sample picker's covering expression index (migration 0009).
SOURCE_PICKER_INDEX = "ix_source_files_picker"
PICKER_TECHNIQUE_PATHS = (
    "$.settings.technique",
    "$.technique",
    "$.technique_family",
    "$.protocol.technique",
    "$.protocol.name",
)
FIXED_STATISTIC_INDEXES = (SOURCE_LIST_INDEX, SOURCE_PICKER_INDEX)


def picker_technique_sql(column: str = "header_meta") -> str:
    """The picker's technique expression, spelled exactly as migration 0009 indexes it.

    SQLite uses an index on an expression only for an identical expression,
    with literal paths rather than bound parameters.
    """
    return (
        f"CASE WHEN json_valid({column}, 2) THEN coalesce("
        + ", ".join(f"json_extract({column}, '{path}')" for path in PICKER_TECHNIQUE_PATHS)
        + ") END"
    )


@dataclass(frozen=True)
class DatabaseFacts:
    page_size: int
    page_count: int
    freelist_count: int
    auto_vacuum: int

    @property
    def freelist_bytes(self) -> int:
        return self.freelist_count * self.page_size

    @property
    def freelist_ratio(self) -> float:
        return self.freelist_count / self.page_count if self.page_count else 0.0


@dataclass(frozen=True)
class MaintenanceReport:
    action: str
    reason: str | None
    before: DatabaseFacts | None
    after: DatabaseFacts | None = None
    duration_s: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def database_facts(connection) -> DatabaseFacts:
    """Read the page facts through a DB-API or SQLAlchemy connection."""
    values = []
    for pragma in ("page_size", "page_count", "freelist_count", "auto_vacuum"):
        if hasattr(connection, "exec_driver_sql"):
            values.append(int(connection.exec_driver_sql(f"PRAGMA {pragma}").scalar_one()))
        else:
            values.append(int(connection.execute(f"PRAGMA {pragma}").fetchone()[0]))
    return DatabaseFacts(*values)


def vacuum_skip_reason(facts: DatabaseFacts, *, free_disk_bytes: int) -> str | None:
    """None when a startup VACUUM is due, otherwise why it is skipped."""
    if facts.freelist_ratio < VACUUM_MIN_FREELIST_RATIO:
        return "freelist_below_ratio"
    if facts.freelist_bytes < VACUUM_MIN_FREELIST_BYTES:
        return "freelist_below_size"
    database_bytes = facts.page_count * facts.page_size
    if free_disk_bytes < 2 * database_bytes + VACUUM_FREE_DISK_MARGIN_BYTES:
        return "free_disk"
    return None


def _index_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _recorded_statistic(connection: sqlite3.Connection, name: str) -> str | None:
    try:
        row = connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (name,)).fetchone()
    except sqlite3.OperationalError:
        return None  # no sqlite_stat1 in this database yet
    return None if row is None else str(row[0])


def _has_statistic(connection: sqlite3.Connection, name: str) -> bool:
    return _recorded_statistic(connection, name) is not None


def source_list_statistic(connection: sqlite3.Connection, index: str = SOURCE_LIST_INDEX) -> str:
    """The fixed statistic: the default table size, one entry per key prefix."""
    columns = len(connection.execute(f"PRAGMA index_info({index})").fetchall())
    return " ".join([str(FIXED_TABLE_ROWS)] + ["1"] * columns)


def picker_index_sql() -> str:
    """The picker index as migration 0009 creates it."""
    return (
        f"CREATE INDEX IF NOT EXISTS {SOURCE_PICKER_INDEX} ON source_files "
        f"(id, ext, parser_version, path, observed_mtime_ns, {picker_technique_sql()})"
    )


def _picker_index_is_stale(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (SOURCE_PICKER_INDEX,)
    ).fetchone()
    return row is not None and picker_technique_sql() not in str(row[0] or "")


def repair_picker_index(connection: sqlite3.Connection) -> bool:
    """Recreate a picker index whose expression is not the one the query spells.

    SQLite uses an expression index only for the identical expression. Builds
    made during Spec 128.1's development created the index with
    ``json_valid(header_meta)``; their databases already record migration 0009,
    so the migration never runs again and the picker would silently read every
    header. Run it inside a transaction (``ensure_source_list_statistics``
    does), so a failed CREATE cannot leave the index dropped. Returns whether
    the index was recreated.
    """
    if not _picker_index_is_stale(connection):
        return False
    connection.execute(f"DROP INDEX {SOURCE_PICKER_INDEX}")
    connection.execute(picker_index_sql())
    return True


def _statistics_to_restore(connection: sqlite3.Connection) -> list[tuple[str, str]]:
    missing = []
    for index in FIXED_STATISTIC_INDEXES:
        if not _index_exists(connection, index):
            continue
        expected = source_list_statistic(connection, index)
        if _recorded_statistic(connection, index) != expected:
            missing.append((index, expected))
    return missing


def ensure_source_list_statistics(connection: sqlite3.Connection) -> bool:
    """Keep the fixed planner statistics of the Cell-list and picker covering indexes.

    Without a row SQLite keeps the rowid lookup for the list join and walks
    ``header_meta``. The row is fixed, never measured: a measured row count
    would replace SQLite's default table-size estimate for every query on
    ``source_files``. A manual ANALYZE replaces it; this restores it. A picker
    index with a stale expression is recreated first. Returns whether an
    index or a statistic changed.

    ``connection`` must be in autocommit mode (``isolation_level=None``). All
    changes are one transaction: a failure leaves the database as it was.
    """
    if not _picker_index_is_stale(connection) and not _statistics_to_restore(connection):
        return False  # the usual case: no write lock taken
    connection.execute("BEGIN IMMEDIATE")
    try:
        repaired = repair_picker_index(connection)
        restore = _statistics_to_restore(connection)
        if restore and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
        ).fetchone() is None:
            connection.execute(f"ANALYZE {restore[0][0]}")  # creates sqlite_stat1
        for index, expected in restore:
            connection.execute("DELETE FROM sqlite_stat1 WHERE idx = ?", (index,))
            connection.execute(
                "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('source_files', ?, ?)",
                (index, expected),
            )
        if repaired or restore:
            # A connection that creates an index, or measures one to create
            # sqlite_stat1, keeps those statistics until it reloads them;
            # idle maintenance returns this connection to the pool. The
            # reload keeps the fixed rows but needs the write lock, so it
            # belongs inside this transaction: after COMMIT an import taking
            # the lock would leave it undone. Only this connection reloads;
            # others reload when the schema changes (a repair, or creating
            # sqlite_stat1), or when they are next opened.
            connection.execute("ANALYZE sqlite_schema")
        connection.execute("COMMIT")
    except BaseException:
        # SQLite itself rolls back the whole transaction on some errors (an
        # interrupt, a failed COMMIT); a second ROLLBACK would then replace the
        # real error with "no transaction is active".
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    return repaired or bool(restore)


def run_startup_maintenance(
    engine: Engine,
    db_path: str | Path,
    *,
    disk_usage=shutil.disk_usage,
) -> MaintenanceReport:
    """Statistics and, when the freelist is large, VACUUM. Never raises."""
    # VACUUM must be the only connection. A checked-out connection means
    # someone is using the database; idle pooled ones are released. (Check
    # first: dispose() replaces the pool, which forgets checked-out ones.)
    if engine.pool.checkedout():
        logger.info("database maintenance skipped: another connection is open")
        return MaintenanceReport("skipped", "connections_open", None)
    engine.dispose()
    path = Path(db_path)
    try:
        connection = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    except sqlite3.Error:
        logger.exception("database maintenance could not open the database")
        return MaintenanceReport("error", "open_failed", None)
    try:
        connection.execute("PRAGMA busy_timeout=5000")
        try:
            ensure_source_list_statistics(connection)
        except sqlite3.Error:
            logger.exception("could not restore the source index statistics")
        before = database_facts(connection)
        try:
            free_disk = int(disk_usage(path.parent).free)
        except OSError:
            free_disk = 0
        reason = vacuum_skip_reason(before, free_disk_bytes=free_disk)
        if reason is not None:
            return MaintenanceReport("skipped", reason, before)
        started = perf_counter()
        # Order matters: auto_vacuum changes only take effect through a VACUUM.
        connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
        connection.execute("VACUUM")
        duration = perf_counter() - started
        after = database_facts(connection)
        logger.info(
            "database VACUUM took %.2f s: pages %d -> %d, free pages %d -> %d, auto_vacuum %d -> %d",
            duration, before.page_count, after.page_count,
            before.freelist_count, after.freelist_count, before.auto_vacuum, after.auto_vacuum,
        )
        return MaintenanceReport("vacuumed", None, before, after, duration)
    except sqlite3.Error as exc:
        logger.warning("database maintenance did not complete: %s", exc)
        return MaintenanceReport("error", type(exc).__name__, None)
    finally:
        connection.close()
        # A raw writer outside the session factory (Spec 138.2 S5).
        from . import library_generation

        library_generation.bump()


def run_idle_maintenance(engine: Engine, *, pages: int = INCREMENTAL_VACUUM_PAGES) -> MaintenanceReport:
    """Bounded incremental vacuum and a missing statistic. Never raises."""
    try:
        raw = engine.raw_connection()
    except Exception:
        logger.exception("idle database maintenance could not connect")
        return MaintenanceReport("error", "connect_failed", None)
    try:
        dbapi = raw.driver_connection
        previous_isolation = dbapi.isolation_level
        dbapi.isolation_level = None
        try:
            ensure_source_list_statistics(dbapi)
            before = database_facts(dbapi)
            if before.auto_vacuum != AUTO_VACUUM_INCREMENTAL:
                return MaintenanceReport("skipped", "auto_vacuum_not_incremental", before)
            if before.freelist_count < INCREMENTAL_VACUUM_MIN_FREE_PAGES:
                return MaintenanceReport("skipped", "freelist_small", before)
            started = perf_counter()
            dbapi.execute(f"PRAGMA incremental_vacuum({int(pages)})").fetchall()
            duration = perf_counter() - started
            after = database_facts(dbapi)
        finally:
            dbapi.isolation_level = previous_isolation
        logger.info(
            "incremental vacuum took %.3f s: pages %d -> %d, free pages %d -> %d",
            duration, before.page_count, after.page_count, before.freelist_count, after.freelist_count,
        )
        return MaintenanceReport("incremental_vacuum", None, before, after, duration)
    except sqlite3.Error as exc:
        logger.warning("idle database maintenance did not complete: %s", exc)
        return MaintenanceReport("error", type(exc).__name__, None)
    finally:
        raw.close()
