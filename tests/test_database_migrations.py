from backend.app.services.filesystem_cleanup import TemporaryDirectory
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app import models  # noqa: F401
from app.db import Base
from app.migrations.registry import CURRENT_SCHEMA_REVISION
from app.services.database_migrations import migrate_database


class DatabaseMigrationTests(unittest.TestCase):
    def make_database(self, root: Path):
        path = root / "cellxplorer.db"
        engine = create_engine(
            f"sqlite:///{path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        return path, engine

    def test_fresh_database_is_created_and_versioned(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertTrue(status.compatible)
            self.assertEqual(status.status, "ready")
            self.assertEqual(status.schema_revision, CURRENT_SCHEMA_REVISION)
            self.assertTrue(status.migration_performed)
            self.assertIsNone(status.backup_path)
            self.assertIn("cells", inspect(engine).get_table_names())
            with closing(sqlite3.connect(path)) as connection:
                revision = connection.execute(
                    "SELECT version_num FROM alembic_version"
                ).fetchone()[0]
            self.assertEqual(revision, CURRENT_SCHEMA_REVISION)
            columns = {column["name"] for column in inspect(engine).get_columns("source_files")}
            self.assertIn("max_discharge_capacity_mah", columns)
            engine.dispose()

    def test_migration_0002_marks_parsed_sources_pending_for_backfill(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        from app.migrations.versions import v0002_max_discharge_summary

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            with engine.begin() as connection:
                Base.metadata.create_all(connection)
                connection.exec_driver_sql(
                    "CREATE TABLE alembic_version "
                    "(version_num VARCHAR(32) PRIMARY KEY NOT NULL)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO source_files "
                    "(hash, path, filename, size, ext, location_status, parse_status, "
                    "capacity_summary_status, max_discharge_capacity_mah, created_at) "
                    "VALUES (?, 'C:/data/x.ndax', 'x.ndax', 1, 'ndax', 'online', "
                    "'parsed', 'ready', NULL, CURRENT_TIMESTAMP)",
                    ("a" * 64,),
                )
                connection.exec_driver_sql(
                    "INSERT INTO alembic_version (version_num) VALUES ('0001')"
                )
                connection.exec_driver_sql(
                    "ALTER TABLE source_files DROP COLUMN max_discharge_capacity_mah"
                )

            with engine.begin() as connection:
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                v0002_max_discharge_summary.upgrade(operations, connection)

            with closing(sqlite3.connect(path)) as connection:
                status = connection.execute(
                    "SELECT capacity_summary_status FROM source_files"
                ).fetchone()[0]
                columns = {
                    row[1]
                    for row in connection.execute('PRAGMA table_info("source_files")')
                }
            engine.dispose()
            self.assertEqual(status, "pending")
            self.assertIn("max_discharge_capacity_mah", columns)

    def test_migration_0004_creates_folder_watch_tables_from_0003(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        from app.migrations.versions import (
            v0001_initial,
            v0002_max_discharge_summary,
            v0003_import_submissions,
        )
        from app.migrations.versions import (
            v0004_cell_folder_watch,
            v0005_folder_watch_multi_format,
        )

        with TemporaryDirectory() as directory:
            root = Path(directory)
            _path, engine = self.make_database(root)
            with engine.begin() as connection:
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                v0001_initial.upgrade(operations, connection)
                connection.exec_driver_sql("DROP TABLE cell_folder_watch_candidates")
                connection.exec_driver_sql("DROP TABLE cell_folder_watches")
                v0002_max_discharge_summary.upgrade(operations, connection)
                v0003_import_submissions.upgrade(operations, connection)
                v0004_cell_folder_watch.upgrade(operations, connection)

            # 0004 shipped the single-extension shape to real databases before the
            # 047.4 review retired it, so a database stamped 0004 still carries the
            # retired columns and must be upgraded forward rather than rewritten.
            inspector = inspect(engine)
            stamped_0004 = {column["name"] for column in inspector.get_columns("cell_folder_watches")}
            self.assertIn("extension", stamped_0004)
            self.assertIn("recursive", stamped_0004)
            self.assertIn("cadence_value", stamped_0004)

            with engine.begin() as connection:
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                v0005_folder_watch_multi_format.upgrade(operations, connection)

            inspector = inspect(engine)
            self.assertIn("cell_folder_watches", inspector.get_table_names())
            self.assertIn("cell_folder_watch_candidates", inspector.get_table_names())
            watch_columns = {column["name"] for column in inspector.get_columns("cell_folder_watches")}
            self.assertIn("folder_path", watch_columns)
            self.assertIn("extensions", watch_columns)
            self.assertIn("source_formats", watch_columns)
            self.assertNotIn("extension", watch_columns)
            self.assertNotIn("source_format", watch_columns)
            self.assertNotIn("recursive", watch_columns)
            self.assertNotIn("recursion_depth", watch_columns)
            self.assertNotIn("cadence_value", watch_columns)
            self.assertNotIn("cadence_unit", watch_columns)
            self.assertIn("stability_state", {column["name"] for column in inspector.get_columns("cell_folder_watch_candidates")})
            engine.dispose()

    def test_migration_0005_carries_single_extension_watches_into_lists(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        from app.migrations.versions import (
            v0001_initial,
            v0002_max_discharge_summary,
            v0003_import_submissions,
            v0004_cell_folder_watch,
            v0005_folder_watch_multi_format,
        )

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            with engine.begin() as connection:
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                v0001_initial.upgrade(operations, connection)
                connection.exec_driver_sql("DROP TABLE cell_folder_watch_candidates")
                connection.exec_driver_sql("DROP TABLE cell_folder_watches")
                v0002_max_discharge_summary.upgrade(operations, connection)
                v0003_import_submissions.upgrade(operations, connection)
                v0004_cell_folder_watch.upgrade(operations, connection)

            # Seed a configured 0004-era watch. Only the watch row matters here,
            # and SQLite does not enforce the foreign key unless asked, so this
            # avoids depending on the full NOT NULL shape of `cells`.
            with closing(sqlite3.connect(path)) as seed:
                seed.execute(
                    "INSERT INTO cell_folder_watches (cell_id, folder_path, enabled, pattern_kind,"
                    " pattern, extension, source_format, ordering_rule, recursive, recursion_depth,"
                    " consecutive_failures, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                    (1, r"C:\Data", 1, "glob", "*.mpr", "MPR", "biologic_mpr", "start_time", 0, 0, 0),
                )
                seed.commit()

            with engine.begin() as connection:
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                v0005_folder_watch_multi_format.upgrade(operations, connection)
            engine.dispose()

            with closing(sqlite3.connect(path)) as reader:
                rows = reader.execute(
                    "SELECT extensions, source_formats FROM cell_folder_watches"
                ).fetchall()

            # The configured watch keeps matching exactly what it matched before.
            extensions, source_formats = rows[0]
            self.assertEqual(json.loads(extensions), ["mpr"])
            self.assertEqual(json.loads(source_formats), ["biologic_mpr"])

    def test_0007_resolves_offline_maccor_masses_and_preserves_cell_overrides(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            Base.metadata.create_all(engine)
            fields = {"SCap": .0125, "C Rate": .003}
            header = {"Maccor": fields, "maccor_normalization": {"active_mass_mg": None, "maccor_scap": .0125}}
            cases = [
                ("offline.060", header, None, 12.5),
                ("labelled.txt", {"Maccor": {**fields, "Active mass [mg]": 6}}, 6, 6),
                ("conflict.061", {"Maccor": {"Sections": [fields, {"SCap": 1}]}}, None, None),
                ("earlier.txt", {"Maccor": fields}, None, 12.5),
                ("unrelated.ndax", {"SCap": .004}, None, None),
            ]
            with Session(engine) as db:
                cell = models.Cell(name="Offline cell")
                cell.metadata_entries.append(models.CellMetadata(key="override.active_mass_mg", value="8.5"))
                for i, (name, raw, previous, _) in enumerate(cases):
                    sf = models.SourceFile(hash=f"{i:064x}", path=str(root / name), filename=name, size=256,
                                           ext=name.split(".")[-1], header_meta=raw, active_mass_mg=previous,
                                           location_status="offline", parse_status="parsed")
                    db.add(sf)
                    if i == 0:
                        db.add(models.TestFile(test=models.Test(cell=cell, name="internal"), file=sf, position=0))
                db.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY NOT NULL)")
                connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('0006')")
            status = migrate_database(engine, path, backup_dir=root / "backups")
            self.assertTrue(status.compatible, status)
            with Session(engine) as db:
                sources = db.query(models.SourceFile).order_by(models.SourceFile.id).all()
                self.assertEqual([s.active_mass_mg for s in sources], [row[3] for row in cases])
                self.assertEqual(sources[0].header_meta["Maccor"], fields)
                self.assertTrue(sources[0].header_meta["maccor_normalization"]["maccor_mass_from_scap"])
                self.assertEqual(sources[3].header_meta, {"Maccor": fields})
                self.assertEqual(db.query(models.CellMetadata).one().value, "8.5")
                self.assertEqual(sources[0].test_link.test.cell.name, "Offline cell")
                self.assertTrue(all(s.location_status == "offline" and s.parse_status == "parsed" for s in sources))
            engine.dispose()

    @staticmethod
    def _database_at_0009():
        """A 0009 library in memory: today's schema without the 0010 activity index."""
        from tests.db_template import memory_engine

        engine = memory_engine(Base.metadata)
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP INDEX ix_activity_events_action_created_id")
        return engine

    def test_0010_adds_the_activity_index_and_keeps_every_event(self):
        from app.migrations.registry import revisions_after

        engine = self._database_at_0009()
        rows = [("analyses_received_data" if i % 2 else "cell_renamed", f"Event {i}",
                 json.dumps({"n": i}), f"2026-12-{1 + i % 9:02d} 10:00:00") for i in range(40)]
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO activity_events (category, action, message, severity, details, created_at) "
                "VALUES ('system', ?, ?, 'info', ?, ?)", rows)
            before = connection.exec_driver_sql("SELECT * FROM activity_events ORDER BY id").fetchall()
        # The registry applies exactly this revision to a 0009 library.
        pending = revisions_after("0009")
        self.assertEqual([item.revision for item in pending], ["0010"])
        with engine.begin() as connection:
            pending[0].module.upgrade(None, connection)
            after = connection.exec_driver_sql("SELECT * FROM activity_events ORDER BY id").fetchall()
            columns = [row[2] for row in connection.exec_driver_sql(
                "PRAGMA index_info('ix_activity_events_action_created_id')")]
        self.assertEqual(after, before)
        self.assertEqual(len(after), 40)
        self.assertEqual(columns, ["action", "created_at", "id"])
        engine.dispose()

    def test_analysis_update_notices_read_the_activity_index_without_sorting(self):
        from sqlalchemy import event as sa_event

        from app.migrations.versions import v0010_activity_action_index
        from app.services import analysis_updates

        engine = self._database_at_0009()
        with engine.begin() as connection:
            v0010_activity_action_index.upgrade(None, connection)
        statements = []
        sa_event.listen(engine, "before_cursor_execute",
                        lambda _c, _cur, sql, params, *_a: statements.append((sql, params)))
        with Session(engine) as db:
            analysis_updates.list_analysis_updates(db, limit=30)
        sql, params = next(item for item in statements if "FROM activity_events" in item[0])
        with engine.connect() as connection:
            plan = [row[3] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]
        self.assertTrue(any("ix_activity_events_action_created_id" in step for step in plan), plan)
        self.assertFalse(any("TEMP B-TREE" in step for step in plan), plan)
        engine.dispose()

    def test_unversioned_cellxplorer_database_is_backed_up_and_stamped(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            Base.metadata.create_all(engine)
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "INSERT INTO cells "
                    "(name, archived, cycling_status, created_at) "
                    "VALUES ('Legacy cell', 0, 'active', CURRENT_TIMESTAMP)"
                )

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertTrue(status.compatible)
            self.assertTrue(status.legacy_database)
            self.assertTrue(status.migration_performed)
            self.assertIsNotNone(status.backup_path)
            self.assertTrue(Path(status.backup_path).exists())
            with closing(sqlite3.connect(status.backup_path)) as backup:
                row = backup.execute(
                    "SELECT name FROM cells WHERE name = 'Legacy cell'"
                ).fetchone()
                version_table = backup.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'alembic_version'"
                ).fetchone()
            self.assertEqual(row[0], "Legacy cell")
            self.assertIsNone(version_table)
            engine.dispose()

    def test_baseline_adds_columns_from_the_old_runtime_schema(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            Base.metadata.create_all(engine)
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE cells DROP COLUMN cycling_status"
                )

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertTrue(status.compatible)
            columns = {
                column["name"]
                for column in inspect(engine).get_columns("cells")
            }
            self.assertIn("cycling_status", columns)
            engine.dispose()

    def test_current_database_opens_without_another_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            first = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )
            # Spec 138.3 B1: a current database never reaches Alembic or a
            # revision module. Recorded at the import statement, because
            # another test in this worker may have loaded Alembic already.
            import builtins
            import importlib
            from unittest.mock import patch

            imported = []
            real_import, real_import_module = builtins.__import__, importlib.import_module

            def recording_import(name, *args, **kwargs):
                imported.append(name)
                return real_import(name, *args, **kwargs)

            def recording_import_module(name, *args, **kwargs):
                imported.append(name)
                return real_import_module(name, *args, **kwargs)

            with patch.object(builtins, "__import__", recording_import), \
                    patch.object(importlib, "import_module", recording_import_module):
                second = migrate_database(
                    engine,
                    path,
                    backup_dir=root / "backups",
                )
            self.assertEqual([name for name in imported if "alembic" in name or "versions" in name], [])
            from app.migrations import registry
            from app.services import database_migrations

            # Nor does importing either module bind Alembic or a revision.
            self.assertFalse({"MigrationContext", "Operations"} & set(vars(database_migrations)))
            self.assertFalse([name for name in vars(registry) if name.startswith("v000")])

            self.assertTrue(first.migration_performed)
            self.assertFalse(second.migration_performed)
            self.assertTrue(second.compatible)
            self.assertEqual(second.message, "The database schema is current.")
            engine.dispose()

    def test_registry_identifiers_equal_the_revision_modules(self):
        """The registry names each revision without importing it (Spec 138.3 B1)."""
        from app.migrations.registry import REVISIONS

        for migration in REVISIONS:
            module = migration.module
            self.assertEqual((migration.revision, migration.down_revision),
                             (module.revision, module.down_revision), migration.module_name)
        versions = Path(ROOT / "backend" / "app" / "migrations" / "versions")
        self.assertEqual(sorted(item.stem for item in versions.glob("v[0-9]*.py")),
                         [migration.module_name for migration in REVISIONS])

    def test_future_database_revision_is_refused_without_changes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("BEGIN")
                connection.execute(
                    "CREATE TABLE alembic_version "
                    "(version_num VARCHAR(32) PRIMARY KEY NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO alembic_version VALUES ('9999')"
                )
                connection.commit()

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertFalse(status.compatible)
            self.assertEqual(status.status, "database_too_new")
            self.assertEqual(status.schema_revision, "9999")
            self.assertFalse((root / "backups").exists())
            engine.dispose()

    def test_unknown_nonempty_database_is_refused(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE unrelated (id INTEGER)")
                connection.commit()

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertFalse(status.compatible)
            self.assertEqual(status.status, "database_unrecognized")
            self.assertFalse((root / "backups").exists())
            engine.dispose()

    def test_corrupt_database_is_refused(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path, engine = self.make_database(root)
            path.write_bytes(b"this is not sqlite")

            status = migrate_database(
                engine,
                path,
                backup_dir=root / "backups",
            )

            self.assertFalse(status.compatible)
            self.assertEqual(status.status, "database_corrupt")
            self.assertFalse((root / "backups").exists())
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
