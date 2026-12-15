"""Spec 128 P4: the Cell list query, its covering index, and freelist maintenance."""
from __future__ import annotations

import os
import random
import shutil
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
from app.migrations.registry import CURRENT_SCHEMA_REVISION  # noqa: E402
from app.migrations.versions import v0008_source_list_index, v0009_source_picker_index  # noqa: E402
from app.models import Cell, CellMetadata, SourceFile, Test, TestFile  # noqa: E402
from app.routers import library  # noqa: E402
from app.services import database_maintenance, network_paths  # noqa: E402
from app.services.database_migrations import migrate_database  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

INDEX = database_maintenance.SOURCE_LIST_INDEX
PICKER_INDEX = database_maintenance.SOURCE_PICKER_INDEX


def _create_schema(engine) -> None:
    """The current schema as production has it: create_all plus the indexes of migrations 0008 and 0009."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"CREATE INDEX {INDEX} ON source_files ({', '.join(v0008_source_list_index.COLUMNS)})"
        )
        connection.exec_driver_sql(
            f"CREATE INDEX {PICKER_INDEX} ON source_files "
            f"({', '.join(v0009_source_picker_index.KEY_COLUMNS)}, {v0009_source_picker_index.TECHNIQUE_EXPRESSION})"
        )


_templates: dict[str, Path] = {}
_template_folder: TemporaryDirectory | None = None


def _from_template(name: str, build, target: Path):
    """An engine on ``target``, a copy of a database ``build`` makes once per module (Spec 134 Part G).

    The templates use SQLite's default rollback journal and are closed, so a plain
    file copy is the whole database.
    """
    global _template_folder
    if name not in _templates:
        if _template_folder is None:
            _template_folder = TemporaryDirectory()
        path = Path(_template_folder.name) / f"{name}.db"
        engine = _engine(path)
        try:
            build(engine)
        finally:
            engine.dispose()
        _templates[name] = path
    shutil.copyfile(_templates[name], target)
    return _engine(target)


def tearDownModule():
    if _template_folder is not None:
        _template_folder.cleanup()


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
        self.engine = _from_template("schema", _create_schema, self.root / "library.db")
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
                self.assertEqual(
                    connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(), CURRENT_SCHEMA_REVISION
                )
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


def _former_picker_techniques(db: Session, cell_ids: list[int]) -> list[tuple]:
    """The picker's technique query before Spec 128.1 (bound json_extract paths), as the parity oracle."""
    technique = func.coalesce(
        func.json_extract(SourceFile.header_meta, "$.settings.technique"),
        func.json_extract(SourceFile.header_meta, "$.technique"),
        func.json_extract(SourceFile.header_meta, "$.technique_family"),
        func.json_extract(SourceFile.header_meta, "$.protocol.technique"),
        func.json_extract(SourceFile.header_meta, "$.protocol.name"),
    )
    return [
        tuple(row)
        for row in db.query(Test.cell_id, TestFile.position, technique)
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .order_by(Test.cell_id, TestFile.position)
        .all()
    ]


PICKER_HEADERS = [
    None,
    {},
    {"technique": "GCPL"},
    {"settings": {"technique": "CP"}, "technique": "ignored"},
    {"technique_family": "Neware protocol"},
    {"protocol": {"technique": "OCV"}},
    {"protocol": {"name": "Formation 3x C/10"}},
    {"settings": {"technique": {"technique": "MB", "name": "x"}}},
    {"technique": ["a", "b"]},
    {"technique": 7},
    {"technique": None, "technique_family": "fallback"},
    {"pad": "x" * 9000, "technique": "after padding"},
    # Python's JSON writer emits NaN and Infinity tokens (review of 128.1).
    {"technique": "GCPL", "mass_mg": float("nan")},
    {"technique_family": "Formation", "limit": float("inf"), "floor": float("-inf")},
]


class PickerTechniqueIndexTests(unittest.TestCase):
    """Spec 128.1 P3: the picker's technique facet comes from a covering expression index."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.path = self.root / "library.db"
        self.engine = _from_template("schema", _create_schema, self.path)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

    def tearDown(self):
        self.engine.dispose()
        self._tmp.cleanup()

    def populate(self, *, copies: int = 1) -> list[int]:
        with self.Session() as db:
            identifier = 0
            for repeat in range(copies):
                for index, header in enumerate(PICKER_HEADERS):
                    cell = Cell(name=f"picker {repeat}-{index:02d}")
                    test = Test(cell=cell, name="internal")
                    db.add_all([cell, test])
                    for position in range(2):
                        identifier += 1
                        db.add(TestFile(test=test, position=position, file=SourceFile(
                            hash=f"{identifier:064d}", path=f"C:/data/{identifier}.mpr", filename=f"{identifier}.mpr",
                            size=1, ext="mpr", parser_version="bl:1", observed_mtime_ns=identifier, header_meta=header,
                        )))
            db.commit()
            return [cell_id for (cell_id,) in db.query(Cell.id).order_by(Cell.id)]

    def picker_statement(self, cell_ids: list[int]) -> tuple[str, object]:
        statements: list[tuple[str, object]] = []

        def capture(_conn, _cursor, statement, parameters, _context, _many):
            statements.append((statement, parameters))

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with self.Session() as db:
                library._cell_picker_source_summaries(db, cell_ids)
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        return next(item for item in statements if "json_extract" in item[0])

    def test_the_query_spells_the_migrations_expression(self):
        self.assertEqual(database_maintenance.picker_technique_sql(), v0009_source_picker_index.TECHNIQUE_EXPRESSION)
        self.assertEqual(database_maintenance.PICKER_TECHNIQUE_PATHS, v0009_source_picker_index.TECHNIQUE_PATHS)
        self.assertEqual(database_maintenance.SOURCE_PICKER_INDEX, v0009_source_picker_index.INDEX_NAME)

    def test_the_facets_match_the_former_query(self):
        cell_ids = self.populate()
        with self.Session() as db:
            former = _former_picker_techniques(db, cell_ids)
            summaries = library._cell_picker_source_summaries(db, cell_ids)
        self.assertEqual(len(former), 2 * len(PICKER_HEADERS))
        for cell_id, position, technique in former:
            facet = summaries[cell_id]["source_facets"][position]
            label = str(technique).strip()[:64] if isinstance(technique, (str, int, float)) else ""
            if label.startswith(("{", "[")):
                import json as _json

                decoded = _json.loads(label)
                label = str(decoded.get("technique") or "").strip()[:64] if isinstance(decoded, dict) else ""
            self.assertEqual(facet["technique"], label or None, (cell_id, position, technique))
        with self.engine.connect() as connection:
            rows = connection.exec_driver_sql(
                "SELECT " + database_maintenance.picker_technique_sql("header_meta") + " FROM source_files ORDER BY id"
            ).scalars().all()
        self.assertEqual(rows, [technique for _, _, technique in former])

    def test_the_join_reads_the_covering_index_and_never_header_meta(self):
        cell_ids = self.populate(copies=20)
        self.engine.dispose()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
            self.assertEqual(
                connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (PICKER_INDEX,)).fetchone()[0],
                v0009_source_picker_index.FIXED_STATISTIC,
            )
        statement, parameters = self.picker_statement(cell_ids)
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
        self.assertTrue(any(f"COVERING INDEX {PICKER_INDEX}" in step for step in plan), plan)
        self.assertFalse(any("source_files USING INTEGER PRIMARY KEY" in step for step in plan), plan)

    def install_stale_index(self) -> str:
        """An index as development builds made it, with its fixed statistic."""
        stale = database_maintenance.picker_index_sql().replace("json_valid(header_meta, 2)", "json_valid(header_meta)")
        self.assertNotEqual(stale, database_maintenance.picker_index_sql())
        self.engine.dispose()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            connection.execute(f"DROP INDEX {PICKER_INDEX}")
            connection.execute(stale)
            # What the former maintenance did: the statistic only.
            connection.execute(f"ANALYZE {PICKER_INDEX}")
            connection.execute("DELETE FROM sqlite_stat1 WHERE idx = ?", (PICKER_INDEX,))
            connection.execute(
                "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('source_files', ?, ?)",
                (PICKER_INDEX, v0009_source_picker_index.FIXED_STATISTIC),
            )
        return stale

    def stored_index_sql(self, connection) -> str | None:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (PICKER_INDEX,)
        ).fetchone()
        return None if row is None else row[0]

    def test_maintenance_recreates_an_index_with_a_stale_expression(self):
        # Review 2 of 128.1: development builds created the index with
        # json_valid(header_meta) and already recorded 0009, so the picker
        # silently read every header again until maintenance repairs it.
        cell_ids = self.populate(copies=20)
        self.assertEqual(
            database_maintenance.picker_index_sql(),
            f"CREATE INDEX IF NOT EXISTS {PICKER_INDEX} ON source_files "
            f"({', '.join(v0009_source_picker_index.KEY_COLUMNS)}, {v0009_source_picker_index.TECHNIQUE_EXPRESSION})",
        )
        self.install_stale_index()
        statement, parameters = self.picker_statement(cell_ids)
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
        self.assertFalse(any(f"COVERING INDEX {PICKER_INDEX}" in step for step in plan), plan)
        self.engine.dispose()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            # The startup and idle maintenance entry point repairs it.
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
            self.assertFalse(database_maintenance.ensure_source_list_statistics(connection))
            self.assertFalse(database_maintenance.repair_picker_index(connection))
            self.assertEqual(
                connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (PICKER_INDEX,)).fetchone()[0],
                v0009_source_picker_index.FIXED_STATISTIC,
            )
            # Review 3: the repairing connection (a pooled one in idle
            # maintenance) plans with the new index too.
            plan = [row[-1] for row in connection.execute("EXPLAIN QUERY PLAN " + statement, tuple(parameters))]
            self.assertTrue(any(f"COVERING INDEX {PICKER_INDEX}" in step for step in plan), plan)
        statement, parameters = self.picker_statement(cell_ids)
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
        self.assertTrue(any(f"COVERING INDEX {PICKER_INDEX}" in step for step in plan), plan)

    def test_a_failed_repair_keeps_the_old_index(self):
        # Review 3 of 128.1: DROP and CREATE are one transaction, so a CREATE
        # that fails (locked database, full disk) cannot lose the index.
        self.populate()
        stale = self.install_stale_index()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            with patch.object(database_maintenance, "picker_index_sql", return_value="CREATE INDEX broken ON"):
                with self.assertRaises(sqlite3.Error):
                    database_maintenance.ensure_source_list_statistics(connection)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(
                self.stored_index_sql(connection),
                stale.replace("CREATE INDEX IF NOT EXISTS", "CREATE INDEX"),
            )
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
            self.assertIn(database_maintenance.picker_technique_sql(), self.stored_index_sql(connection))

    def test_the_connection_that_creates_the_statistics_plans_with_them(self):
        # Review 5 of 128.1: creating sqlite_stat1 measures the index on this
        # connection; without the reload it kept the measured row and scanned
        # the whole index (a pooled connection, for the life of the process).
        cell_ids = self.populate(copies=20)
        statement, parameters = self.picker_statement(cell_ids)
        self.engine.dispose()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
            ).fetchone())
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
            plan = [row[-1] for row in connection.execute("EXPLAIN QUERY PLAN " + statement, tuple(parameters))]
        self.assertTrue(any(f"COVERING INDEX {PICKER_INDEX} (id=?)" in step for step in plan), plan)
        self.assertFalse(any(step.startswith("SCAN source_files") for step in plan), plan)

    def test_the_statistics_reload_happens_before_the_lock_is_released(self):
        # Review 4 of 128.1: after COMMIT the reload would need the write lock
        # again, and a waiting import could take it and leave it undone.
        self.populate()
        self.install_stale_index()
        statements = []
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            connection.set_trace_callback(statements.append)
            self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
        normalized = [statement.strip().upper() for statement in statements]
        self.assertIn("ANALYZE SQLITE_SCHEMA", normalized)
        self.assertLess(normalized.index("ANALYZE SQLITE_SCHEMA"), normalized.index("COMMIT"))

    def test_an_error_sqlite_rolled_back_itself_is_not_hidden(self):
        # Review 4 of 128.1: an interrupt makes SQLite roll back the whole
        # transaction; a second ROLLBACK must not replace the real error.
        self.populate()
        stale = self.install_stale_index()
        real_sql = database_maintenance.picker_index_sql
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            def interrupt_the_create():
                fired = []

                def interrupt_once():
                    # Interrupt the CREATE only, not a later ROLLBACK.
                    fired.append(True)
                    return 1 if len(fired) == 1 else 0

                connection.set_progress_handler(interrupt_once, 1)
                return real_sql()

            with patch.object(database_maintenance, "picker_index_sql", side_effect=interrupt_the_create):
                with self.assertRaises(sqlite3.OperationalError) as raised:
                    database_maintenance.ensure_source_list_statistics(connection)
            connection.set_progress_handler(None, 1)
            self.assertIn("interrupt", str(raised.exception))
            self.assertFalse(connection.in_transaction)
            self.assertEqual(
                self.stored_index_sql(connection),
                stale.replace("CREATE INDEX IF NOT EXISTS", "CREATE INDEX"),
            )

    def test_a_malformed_header_gives_no_technique_and_does_not_fail_the_write(self):
        cell_ids = self.populate()
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE source_files SET header_meta = '{not json' WHERE id = 3")
        with self.Session() as db:
            summaries = library._cell_picker_source_summaries(db, cell_ids)
        cell_id = cell_ids[1]
        self.assertIsNone(summaries[cell_id]["source_facets"][0]["technique"])


class PickerIndexMigrationTests(unittest.TestCase):
    def test_0009_adds_the_expression_index_and_its_statistic_and_preserves_rows(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "cellxplorer.db"
            engine = _engine(path)
            Base.metadata.create_all(engine)
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
                connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('0008')")
                v0008_source_list_index.upgrade(None, connection)  # a real 0008 database
            with Session(engine) as db:
                _populate(db, cells=12, seed=4, header_bytes=3000)
                db.query(SourceFile).filter(SourceFile.id == 1).update({"header_meta": {"technique": "GCPL"}})
                db.commit()
            with engine.connect() as connection:
                before = {
                    table: connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY 1").all()
                    for table in ("cells", "tests", "test_files", "source_files")
                }
            status = migrate_database(engine, path, backup_dir=root / "backups")
            self.assertTrue(status.compatible, status)
            with engine.connect() as connection:
                for table, rows in before.items():
                    self.assertEqual(connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY 1").all(), rows, table)
                self.assertEqual(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(), CURRENT_SCHEMA_REVISION)
                columns = [row[2] for row in connection.exec_driver_sql(f"PRAGMA index_info({PICKER_INDEX})")]
                self.assertEqual(columns, [*v0009_source_picker_index.KEY_COLUMNS, None])
                stat = connection.exec_driver_sql("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (PICKER_INDEX,)).scalar_one()
                self.assertEqual(stat, v0009_source_picker_index.FIXED_STATISTIC)
            engine.dispose()
            with closing(sqlite3.connect(path, isolation_level=None)) as connection:
                self.assertEqual(
                    database_maintenance.source_list_statistic(connection, PICKER_INDEX),
                    v0009_source_picker_index.FIXED_STATISTIC,
                )
                self.assertFalse(database_maintenance.ensure_source_list_statistics(connection))
                connection.execute("ANALYZE")
                self.assertTrue(database_maintenance.ensure_source_list_statistics(connection))
                for name, expected in (
                    (INDEX, v0008_source_list_index.FIXED_STATISTIC),
                    (PICKER_INDEX, v0009_source_picker_index.FIXED_STATISTIC),
                ):
                    stat = connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (name,)).fetchone()[0]
                    self.assertEqual(stat, expected, name)


class NetworkTailMtimeTests(unittest.TestCase):
    """Spec 128.1 P3: a network tail never holds the picker; local tails keep the stat-and-wait."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.engine = _from_template("schema", _create_schema, self.root / "library.db")
        self.Session = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        self.share = self.root / "share"
        self.share.mkdir()
        self.local = self.root / "local"
        self.local.mkdir()
        library._reset_network_tail_mtimes()

    def tearDown(self):
        library._reset_network_tail_mtimes()
        self.engine.dispose()
        self._tmp.cleanup()

    def add_cell(self, name: str, tail: Path, stored_ns: int) -> int:
        tail.write_bytes(b"source")
        with self.Session() as db:
            cell = Cell(name=name)
            test = Test(cell=cell, name="internal")
            db.add_all([cell, test, TestFile(test=test, position=0, file=SourceFile(
                hash=name.ljust(64, "0"), path=str(tail), filename=tail.name, size=6, ext="ndax",
                observed_mtime_ns=stored_ns, header_meta={"technique": "GCPL"},
            ))])
            db.commit()
            return cell.id

    @staticmethod
    def iso(ns: int) -> str:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).isoformat()

    def summaries(self, cell_ids):
        with self.Session() as db:
            return library._cell_picker_source_summaries(db, cell_ids)

    def wait_for_refresh(self, path: Path) -> None:
        import time

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with library._network_tail_mtime_lock:
                if str(path) in library._network_tail_mtimes and str(path) not in library._network_tail_refreshing:
                    return
            time.sleep(0.01)
        self.fail("the background refresh did not finish")

    def test_a_network_tail_never_waits_and_shows_the_refreshed_value_next_time(self):
        import threading
        import time

        stored, actual = 1_600_000_000_000_000_000, 1_700_000_000_000_000_000
        tail = self.share / "tail.ndax"
        cell_id = self.add_cell("network", tail, stored)
        os.utime(tail, ns=(actual, actual))
        release = threading.Event()
        real_stat = library._cell_picker_source_mtime_ns

        def slow_share_stat(path):
            release.wait(10)
            return real_stat(path)

        with network_paths.treat_as_network(self.share), \
                patch.object(library, "_cell_picker_source_mtime_ns", slow_share_stat):
            started = time.monotonic()
            first = self.summaries([cell_id])[cell_id]
            elapsed = time.monotonic() - started
            # Asked again while the refresh is still running: no second stat is queued.
            again = self.summaries([cell_id])[cell_id]
            release.set()
            self.wait_for_refresh(tail)
            second = self.summaries([cell_id])[cell_id]
        self.assertLess(elapsed, library._CELL_PICKER_STAT_TIMEOUT_SECONDS / 2)
        self.assertEqual(first["last_modified_at"], self.iso(stored))
        self.assertEqual(again["last_modified_at"], self.iso(stored))
        self.assertEqual(second["last_modified_at"], self.iso(actual))

    def test_a_fresh_value_is_reused_and_a_stale_one_refreshed(self):
        stored, actual = 1_600_000_000_000_000_000, 1_700_000_000_000_000_000
        tail = self.share / "tail.ndax"
        cell_id = self.add_cell("network", tail, stored)
        os.utime(tail, ns=(actual, actual))
        calls = []
        real_stat = library._cell_picker_source_mtime_ns

        def counting(path):
            calls.append(path)
            return real_stat(path)

        with network_paths.treat_as_network(self.share), patch.object(library, "_cell_picker_source_mtime_ns", counting):
            self.summaries([cell_id])
            self.wait_for_refresh(tail)
            self.summaries([cell_id])
            self.assertEqual(len(calls), 1)
            with library._network_tail_mtime_lock:
                value, _checked = library._network_tail_mtimes[str(tail)]
                library._network_tail_mtimes[str(tail)] = (value, 0.0)
            result = self.summaries([cell_id])[cell_id]
            self.wait_for_refresh(tail)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["last_modified_at"], self.iso(actual))

    def test_an_unreachable_network_tail_keeps_the_stored_mtime(self):
        stored = 1_600_000_000_000_000_000
        tail = self.share / "gone.ndax"
        cell_id = self.add_cell("gone", tail, stored)
        tail.unlink()
        with network_paths.treat_as_network(self.share):
            self.summaries([cell_id])
            self.wait_for_refresh(tail)
            result = self.summaries([cell_id])[cell_id]
        self.assertEqual(result["last_modified_at"], self.iso(stored))

    def test_a_local_tail_is_still_statted_while_the_response_waits(self):
        stored, actual = 1_600_000_000_000_000_000, 1_700_000_000_000_000_000
        tail = self.local / "tail.ndax"
        cell_id = self.add_cell("local", tail, stored)
        os.utime(tail, ns=(actual, actual))
        result = self.summaries([cell_id])[cell_id]
        self.assertEqual(result["last_modified_at"], self.iso(actual))
        with library._network_tail_mtime_lock:
            self.assertEqual(dict(library._network_tail_mtimes), {})

    def test_a_newer_stored_mtime_is_not_hidden_by_a_remembered_one(self):
        stored, remembered = 1_700_000_000_000_000_000, 1_600_000_000_000_000_000
        tail = self.share / "tail.ndax"
        cell_id = self.add_cell("network", tail, stored)
        with library._network_tail_mtime_lock:
            library._network_tail_mtimes[str(tail)] = (remembered, library.monotonic())
        with network_paths.treat_as_network(self.share):
            result = self.summaries([cell_id])[cell_id]
        self.assertEqual(result["last_modified_at"], self.iso(stored))

    def test_the_memo_is_bounded(self):
        with patch.object(library, "_NETWORK_TAIL_MTIME_MAX_ENTRIES", 3):
            for index in range(5):
                library._refresh_network_tail_mtime(str(self.share / f"{index}.ndax"))
        with library._network_tail_mtime_lock:
            self.assertEqual(list(library._network_tail_mtimes), [str(self.share / f"{index}.ndax") for index in (2, 3, 4)])


def _maintenance_library(engine) -> None:
    """Twenty seeded Cells and about 600 free pages from a dropped table."""
    _create_schema(engine)
    with Session(engine) as db:
        _populate(db, cells=20, seed=11, header_bytes=200)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE ballast (id INTEGER PRIMARY KEY, blob BLOB)")
        for index in range(600):
            connection.exec_driver_sql("INSERT INTO ballast (blob) VALUES (?)", (os.urandom(4000),))
        connection.exec_driver_sql("DROP TABLE ballast")


class _MaintenanceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.path = self.root / "cellxplorer.db"
        self.engine = _from_template("maintenance", _maintenance_library, self.path)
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
