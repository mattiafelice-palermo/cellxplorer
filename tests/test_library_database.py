"""Spec 128 P4: the Cell list query, its covering index, and freelist maintenance."""
from __future__ import annotations

import os
import random
from contextlib import closing
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import case, create_engine, event, func
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app import models  # noqa: E402
from app.db import Base  # noqa: E402
from app.migrations.versions import v0008_source_list_index  # noqa: E402
from app.models import Cell, CellMetadata, SourceFile, Test, TestFile  # noqa: E402
from app.routers import library  # noqa: E402
from app.services import database_maintenance  # noqa: E402
from app.services.database_migrations import migrate_database  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

INDEX = database_maintenance.SOURCE_LIST_INDEX


def _create_schema(engine) -> None:
    """The current schema as production has it: create_all plus migration 0008's index."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"CREATE INDEX {INDEX} ON source_files ({', '.join(v0008_source_list_index.COLUMNS)})"
        )


def _engine(path: Path):
    engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def _former_file_summaries(db: Session, cell_ids: list[int]) -> dict[int, dict]:
    """The SQL aggregate GET /api/cells used before Spec 128, kept as the parity oracle."""
    rows = (
        db.query(
            Test.cell_id.label("cell_id"),
            func.count(SourceFile.id).label("n_files"),
            func.coalesce(func.sum(case(
                ((SourceFile.parse_status == "parsed") & SourceFile.cycle_count.is_not(None),
                 func.coalesce(SourceFile.cycle_count, 0)), else_=0)), 0).label("total_cycles"),
            func.sum(case((SourceFile.id.is_not(None) & (
                (func.coalesce(SourceFile.parse_status, "") != "parsed") | SourceFile.cycle_count.is_(None)), 1),
                else_=0)).label("cycle_count_not_ready"),
            func.sum(SourceFile.total_charge_capacity_mah).label("total_charge"),
            func.sum(SourceFile.total_discharge_capacity_mah).label("total_discharge"),
            func.max(SourceFile.max_discharge_capacity_mah).label("max_discharge"),
            func.sum(case((SourceFile.id.is_not(None) & (
                func.coalesce(SourceFile.capacity_summary_status, "") != "ready"), 1), else_=0)).label("not_ready"),
            func.max(case((SourceFile.location_status == "offline", 1), else_=0)).label("has_offline"),
            func.max(case((SourceFile.location_status == "changed", 1), else_=0)).label("has_changed"),
            func.max(case((SourceFile.location_status == "changing", 1), else_=0)).label("has_changing"),
            func.max(case((SourceFile.parse_status == "parsing", 1), else_=0)).label("has_parsing"),
            func.max(case(((SourceFile.parse_status == "parsed")
                           & (SourceFile.capacity_summary_status == "pending"), 1), else_=0)).label("has_summary_pending"),
            func.max(case(((SourceFile.parse_status == "parsed")
                           & (SourceFile.capacity_summary_status == "error"), 1), else_=0)).label("has_summary_error"),
        )
        .outerjoin(TestFile, TestFile.test_id == Test.id)
        .outerjoin(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .group_by(Test.cell_id)
        .all()
    )
    summaries = {}
    for row in rows:
        all_ready = int(row.n_files or 0) > 0 and int(row.not_ready or 0) == 0
        summaries[int(row.cell_id)] = {
            "n_files": int(row.n_files or 0),
            "total_cycles": int(row.total_cycles or 0),
            "cycle_count_ready": int(row.n_files or 0) > 0 and int(row.cycle_count_not_ready or 0) == 0,
            "summary_ready": all_ready,
            "total_charge_capacity_mah": round(float(row.total_charge), 6) if all_ready and row.total_charge is not None else None,
            "total_discharge_capacity_mah": round(float(row.total_discharge), 6) if all_ready and row.total_discharge is not None else None,
            "max_discharge_capacity_mah": round(float(row.max_discharge), 6) if all_ready and row.max_discharge is not None else None,
            "has_offline": bool(row.has_offline),
            "has_changed": bool(row.has_changed),
            "has_changing": bool(row.has_changing),
            "has_parsing": bool(row.has_parsing),
            "has_summary_pending": bool(row.has_summary_pending),
            "has_summary_error": bool(row.has_summary_error),
        }
    library._add_cross_source_cp_cycles(db, summaries, cell_ids)
    return summaries


def _populate(db: Session, *, cells: int, seed: int, header_bytes: int = 0) -> list[int]:
    rng = random.Random(seed)
    statuses = ["parsed", "parsed", "parsing", "error", "metadata_only", None]
    summaries = ["ready", "ready", "pending", "error", "unavailable", None]
    locations = ["online", "online", "offline", "changed", "changing"]
    numbers = [None, 0.0, -1.0, 0.1, 0.2, 1e-7, 3.3333333, 120.5, 7.0]
    identifier = 0
    for index in range(cells):
        cell = Cell(name=f"cell {seed}-{index:03d}")
        test = Test(cell=cell, name="internal")
        db.add_all([cell, test])
        for position in range(rng.choice([0, 1, 1, 2, 3])):
            identifier += 1
            source = SourceFile(
                hash=f"{seed:04d}{identifier:060d}", path=f"C:/data/{identifier}.ndax", filename=f"{identifier}.ndax",
                size=1, ext=rng.choice(["ndax", "xlsx", "mpr"]),
                header_meta={"pad": "x" * header_bytes} if header_bytes else None,
                parse_status=rng.choice(statuses), cycle_count=rng.choice([None, 0, 3, 41]),
                capacity_summary_status=rng.choice(summaries), location_status=rng.choice(locations),
                total_charge_capacity_mah=rng.choice(numbers), total_discharge_capacity_mah=rng.choice(numbers),
                max_discharge_capacity_mah=rng.choice(numbers), active_mass_mg=rng.choice(numbers),
                nominal_capacity_mah=rng.choice(numbers),
            )
            db.add(TestFile(test=test, file=source, position=position))
    db.commit()
    return [cell_id for (cell_id,) in db.query(Cell.id).order_by(Cell.id)]


class CellListQueryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.engine = _engine(self.root / "library.db")
        _create_schema(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

    def tearDown(self):
        self.engine.dispose()
        self._tmp.cleanup()

    def write_statistic(self) -> None:
        self.engine.dispose()
        with closing(sqlite3.connect(self.root / "library.db", isolation_level=None)) as connection:
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))

    def test_merged_query_matches_the_former_queries(self):
        for seed in range(4):
            with self.subTest(seed=seed):
                db = self.Session()
                try:
                    cell_ids = _populate(db, cells=40, seed=seed)
                    summaries, values = library._cell_list_source_summaries(db, cell_ids)
                    self.assertEqual(summaries, _former_file_summaries(db, cell_ids))
                    self.assertEqual(values, library._cell_source_scientific_values(db, cell_ids))
                finally:
                    db.close()

    def test_list_cells_issues_one_source_query_through_the_covering_index(self):
        with self.Session() as db:
            _populate(db, cells=30, seed=7, header_bytes=6000)
        self.write_statistic()
        db = self.Session()
        try:
            statements: list[tuple[str, object]] = []

            def capture(_conn, _cursor, statement, parameters, _context, _many):
                statements.append((statement, parameters))

            event.listen(self.engine, "before_cursor_execute", capture)
            try:
                library.list_cells(db=db)
            finally:
                event.remove(self.engine, "before_cursor_execute", capture)
        finally:
            db.close()
        # One query serves both former helpers. The split-CP candidate check
        # that follows reads header_meta only for MPR rows, by design.
        summary_queries = [item for item in statements if "source_files.parse_status" in item[0]]
        self.assertEqual(len(summary_queries), 1, [" ".join(s.split())[:120] for s, _ in summary_queries])
        statement, parameters = summary_queries[0]
        self.assertNotIn("header_meta", statement)
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
        self.assertTrue(any(f"COVERING INDEX {INDEX}" in step for step in plan), plan)

    def test_hash_lookups_keep_their_index_with_the_statistic(self):
        # Review 1: a measured row count made SQLite scan source_files, and so
        # every header_meta, for registration's ``hash IN (...)`` lookup on a
        # small library. The fixed statistic keeps the default table size.
        from sqlalchemy.dialects import sqlite as sqlite_dialect
        from sqlalchemy.orm import joinedload

        db = self.Session()
        try:
            _populate(db, cells=300, seed=2, header_bytes=200)
            hashes = [source.hash for source in db.query(SourceFile).limit(283)]
            registration_lookup = (
                db.query(SourceFile)
                .options(joinedload(SourceFile.test_link).joinedload(TestFile.test).joinedload(Test.cell))
                .filter(SourceFile.hash.in_(hashes))
            )
            statements = [
                str(query.statement.compile(dialect=sqlite_dialect.dialect(), compile_kwargs={"literal_binds": True}))
                for query in (registration_lookup, db.query(SourceFile).filter(SourceFile.hash.in_(hashes)))
            ]
        finally:
            db.close()
        self.write_statistic()
        with self.engine.connect() as connection:
            for statement in statements:
                plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement)]
                self.assertFalse(any(step.startswith("SCAN source_files") for step in plan), plan)

    def test_cell_metadata_lookup_uses_its_index(self):
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN SELECT cell_id, key, value FROM cell_metadata "
                "WHERE cell_id IN (1, 2, 3) AND key IN ('a', 'b')")]
        self.assertFalse(any(step.startswith("SCAN cell_metadata") for step in plan), plan)


class ConnectionPragmaTests(unittest.TestCase):
    def test_application_connections_use_a_32_mib_cache_and_memory_temp_store(self):
        from app import db as app_db

        connection = app_db.engine.raw_connection()
        try:
            cursor = connection.cursor()
            self.assertEqual(cursor.execute("PRAGMA cache_size").fetchone()[0], -32768)
            self.assertEqual(cursor.execute("PRAGMA temp_store").fetchone()[0], 2)
            cursor.close()
        finally:
            connection.close()


class SourceListIndexMigrationTests(unittest.TestCase):
    def test_0008_adds_the_index_and_its_statistic_and_preserves_rows(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "cellxplorer.db"
            engine = _engine(path)
            Base.metadata.create_all(engine)
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
                connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('0007')")
            with Session(engine) as db:
                _populate(db, cells=12, seed=3, header_bytes=3000)
                db.add(CellMetadata(cell_id=1, key="override.active_mass_mg", value="8.5"))
                db.commit()
            with engine.connect() as connection:
                before = {
                    table: connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY 1").all()
                    for table in ("cells", "tests", "test_files", "source_files", "cell_metadata")
                }
            status = migrate_database(engine, path, backup_dir=root / "backups")
            self.assertTrue(status.compatible, status)
            with engine.connect() as connection:
                for table, rows in before.items():
                    self.assertEqual(connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY 1").all(), rows, table)
                self.assertEqual(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(), "0008")
                columns = [row[2] for row in connection.exec_driver_sql(f"PRAGMA index_info({INDEX})")]
                self.assertEqual(tuple(columns), v0008_source_list_index.COLUMNS)
                stat = connection.exec_driver_sql("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (INDEX,)).scalar_one()
                self.assertEqual(stat, v0008_source_list_index.FIXED_STATISTIC)
            engine.dispose()

    def test_a_new_library_gets_the_fixed_statistic_that_selects_the_covering_index(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "cellxplorer.db"
            engine = _engine(path)
            status = migrate_database(engine, path, backup_dir=root / "backups")
            self.assertTrue(status.compatible, status)
            with engine.connect() as connection:
                stat = connection.exec_driver_sql("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (INDEX,)).scalar_one()
            self.assertEqual(stat, v0008_source_list_index.FIXED_STATISTIC)
            engine.dispose()
            with Session(engine) as db:
                cell_ids = _populate(db, cells=30, seed=5, header_bytes=2000)
            engine.dispose()
            statements = []

            def capture(_conn, _cursor, statement, parameters, _context, _many):
                statements.append((statement, parameters))

            event.listen(engine, "before_cursor_execute", capture)
            with Session(engine) as db:
                library._cell_list_source_summaries(db, cell_ids)
            event.remove(engine, "before_cursor_execute", capture)
            statement, parameters = next(item for item in statements if "source_files.parse_status" in item[0])
            with engine.connect() as connection:
                plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
            self.assertTrue(any(f"COVERING INDEX {INDEX}" in step for step in plan), plan)
            # Maintenance keeps the fixed row and restores it after a manual
            # ANALYZE has measured the table.
            with closing(sqlite3.connect(path, isolation_level=None)) as connection:
                self.assertEqual(
                    database_maintenance.source_list_statistic(connection), v0008_source_list_index.FIXED_STATISTIC
                )
                self.assertFalse(database_maintenance.ensure_source_list_statistics(connection))
                connection.execute("ANALYZE")
                stat = connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (INDEX,)).fetchone()[0]
                self.assertNotEqual(stat, v0008_source_list_index.FIXED_STATISTIC)
                self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
                stat = connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (INDEX,)).fetchone()[0]
                self.assertEqual(stat, v0008_source_list_index.FIXED_STATISTIC)
                self.assertFalse(database_maintenance.ensure_source_list_statistics(connection))
            engine.dispose()


class _MaintenanceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.path = self.root / "cellxplorer.db"
        self.engine = _engine(self.path)
        _create_schema(self.engine)
        with Session(self.engine) as db:
            _populate(db, cells=20, seed=11, header_bytes=200)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE ballast (id INTEGER PRIMARY KEY, blob BLOB)")
            for index in range(600):
                connection.exec_driver_sql("INSERT INTO ballast (blob) VALUES (?)", (os.urandom(4000),))
            connection.exec_driver_sql("DROP TABLE ballast")
        self.rows = self.snapshot()

    def tearDown(self):
        self.engine.dispose()
        self._tmp.cleanup()

    def snapshot(self):
        with closing(sqlite3.connect(self.path)) as connection:
            return [connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in ("cells", "source_files", "test_files")]

    def facts(self) -> database_maintenance.DatabaseFacts:
        with closing(sqlite3.connect(self.path)) as connection:
            return database_maintenance.database_facts(connection)

    def integrity(self) -> str:
        with closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("PRAGMA integrity_check").fetchone()[0]

    def small_thresholds(self):
        return patch.object(database_maintenance, "VACUUM_MIN_FREELIST_BYTES", 64 * 1024)


class StartupMaintenanceTests(_MaintenanceCase):
    def test_skip_reasons(self):
        facts = database_maintenance.DatabaseFacts(4096, 100_000, 30_000, 0)
        roomy = 10**12
        self.assertIsNone(database_maintenance.vacuum_skip_reason(facts, free_disk_bytes=roomy))
        self.assertEqual(database_maintenance.vacuum_skip_reason(
            database_maintenance.DatabaseFacts(4096, 100_000, 20_000, 0), free_disk_bytes=roomy), "freelist_below_ratio")
        self.assertEqual(database_maintenance.vacuum_skip_reason(
            database_maintenance.DatabaseFacts(4096, 1_000, 900, 0), free_disk_bytes=roomy), "freelist_below_size")
        database_bytes = 100_000 * 4096
        self.assertEqual(database_maintenance.vacuum_skip_reason(
            facts, free_disk_bytes=2 * database_bytes + database_maintenance.VACUUM_FREE_DISK_MARGIN_BYTES - 1), "free_disk")

    def test_vacuum_reclaims_the_freelist_and_switches_to_incremental(self):
        before = self.facts()
        self.assertGreaterEqual(before.freelist_ratio, 0.25)
        self.assertEqual(before.auto_vacuum, 0)
        with self.small_thresholds():
            report = database_maintenance.run_startup_maintenance(self.engine, self.path)
        self.assertEqual(report.action, "vacuumed", report)
        after = self.facts()
        self.assertEqual(after.freelist_count, 0)
        self.assertLess(after.page_count, before.page_count)
        # INCREMENTAL took effect, which it only does when set before VACUUM.
        self.assertEqual(after.auto_vacuum, database_maintenance.AUTO_VACUUM_INCREMENTAL)
        self.assertEqual(self.snapshot(), self.rows)
        self.assertEqual(self.integrity(), "ok")

    def test_too_little_free_disk_skips_the_vacuum(self):
        class Usage:
            free = 1

        with self.small_thresholds():
            report = database_maintenance.run_startup_maintenance(self.engine, self.path, disk_usage=lambda _path: Usage())
        self.assertEqual((report.action, report.reason), ("skipped", "free_disk"))
        self.assertGreater(self.facts().freelist_count, 0)

    def test_an_open_connection_skips_maintenance(self):
        connection = self.engine.connect()
        try:
            with self.small_thresholds():
                report = database_maintenance.run_startup_maintenance(self.engine, self.path)
        finally:
            connection.close()
        self.assertEqual((report.action, report.reason), ("skipped", "connections_open"))
        self.assertGreater(self.facts().freelist_count, 0)

    def test_an_interrupted_vacuum_leaves_the_database_valid_and_unchanged(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            database_maintenance.ensure_source_list_statistics(connection)
        before = self.facts()
        real_connect = sqlite3.connect

        def interrupting_connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            calls = {"n": 0}

            def progress():
                calls["n"] += 1
                return 1 if calls["n"] > 50 else 0

            original_execute = connection.execute

            class Wrapper:
                def __getattr__(self, name):
                    return getattr(connection, name)

                def execute(self, sql, *rest):
                    if sql == "VACUUM":
                        connection.set_progress_handler(progress, 100)
                    return original_execute(sql, *rest)

            return Wrapper()

        with self.small_thresholds(), patch.object(database_maintenance.sqlite3, "connect", side_effect=interrupting_connect):
            report = database_maintenance.run_startup_maintenance(self.engine, self.path)
        self.assertEqual(report.action, "error", report)
        self.assertEqual(self.integrity(), "ok")
        self.assertEqual(self.snapshot(), self.rows)
        after = self.facts()
        self.assertEqual((after.page_count, after.freelist_count), (before.page_count, before.freelist_count))

    def test_vacuum_switches_a_wal_database_to_incremental(self):
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        with self.small_thresholds():
            report = database_maintenance.run_startup_maintenance(self.engine, self.path)
        self.assertEqual(report.action, "vacuumed", report)
        after = self.facts()
        self.assertEqual((after.freelist_count, after.auto_vacuum), (0, database_maintenance.AUTO_VACUUM_INCREMENTAL))
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(self.integrity(), "ok")
        self.assertEqual(self.snapshot(), self.rows)

    def test_startup_adds_the_missing_index_statistic(self):
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertFalse(database_maintenance._has_statistic(connection, INDEX))
        database_maintenance.run_startup_maintenance(self.engine, self.path)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertTrue(database_maintenance._has_statistic(connection, INDEX))


class IdleMaintenanceTests(_MaintenanceCase):
    def test_incremental_vacuum_returns_a_bounded_number_of_pages(self):
        with self.small_thresholds():
            database_maintenance.run_startup_maintenance(self.engine, self.path)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE ballast (id INTEGER PRIMARY KEY, blob BLOB)")
            for _ in range(400):
                connection.exec_driver_sql("INSERT INTO ballast (blob) VALUES (?)", (os.urandom(4000),))
            connection.exec_driver_sql("DROP TABLE ballast")
        before = self.facts()
        self.assertGreater(before.freelist_count, 300)
        report = database_maintenance.run_idle_maintenance(self.engine, pages=100)
        self.assertEqual(report.action, "incremental_vacuum", report)
        after = self.facts()
        self.assertEqual(before.freelist_count - after.freelist_count, 100)
        self.assertEqual(before.page_count - after.page_count, 100)
        self.assertEqual(self.integrity(), "ok")

    def test_idle_maintenance_waits_for_incremental_mode(self):
        report = database_maintenance.run_idle_maintenance(self.engine)
        self.assertEqual((report.action, report.reason), ("skipped", "auto_vacuum_not_incremental"))


if __name__ == "__main__":
    unittest.main()
