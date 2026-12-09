"""Spec 131 D: damaged files apart from unreadable ones in "Files not fully indexed"."""
from __future__ import annotations

import os
import shutil
import sqlite3
import time
import unittest
import zipfile
import zlib
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from xml.etree.ElementTree import ParseError

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import import_search_worker as worker
from backend.app.services import neware_excel, parsing
from backend.app.services.filesystem_cleanup import TemporaryDirectory
from backend.app.services.import_search_catalog import Catalog, path_key
from backend.app.services.import_search_headers import read_headers
from backend.app.services.import_search_index import SearchIndexer
from backend.app.services.source_format_errors import (
    InvalidSourceFormatError, SourceFormatError, UnsupportedSourceFormatError, source_format_damage,
)
from tests.test_import_search_headers import controlled_reader

SOURCES = Path(__file__).resolve().parent / "fixtures" / "golden_analysis" / "sources"


def _fact(path: Path, **values) -> dict:
    stat = path.stat() if path.exists() else None
    fact = dict(canonical=path_key(str(path)), path=str(path), name=path.name, extension=path.suffix,
                size=stat.st_size if stat else 1, mtime_ns=stat.st_mtime_ns if stat else 1,
                modified_at="2026-01-01T00:00:00Z",
                recognition=worker._initial_recognition(path.suffix), metadata_state="pending",
                metadata_version=0, metadata={}, supplier="Neware")
    fact.update(values)
    return fact


def _wrapped(error: BaseException, cause: BaseException) -> BaseException:
    try:
        try:
            raise cause
        except BaseException as inner:
            raise error from inner
    except BaseException as outer:
        return outer


class FailureClassificationTests(unittest.TestCase):
    def test_format_errors_are_damage(self):
        for error in (zipfile.BadZipFile("File is not a zip file"), zlib.error("truncated"), EOFError("eof"),
                      ParseError("bad xml"), InvalidSourceFormatError("broken"), UnsupportedSourceFormatError("no"),
                      neware_excel.InvalidNewareExcelError("broken workbook"),
                      _wrapped(neware_excel.InvalidNewareExcelError("x"), zipfile.BadZipFile("x"))):
            with self.subTest(error=repr(error)):
                self.assertTrue(source_format_damage(error))

    def test_io_timeouts_and_unknown_errors_stay_retryable(self):
        for error in (OSError("share gone"), PermissionError("locked"), FileNotFoundError("missing"),
                      TimeoutError("slow"), ValueError("unexpected"), KeyError("member"), RuntimeError("bug"),
                      SourceFormatError("adapter base may wrap an open failure"),
                      # Adapters wrap access failures in format errors.
                      _wrapped(neware_excel.InvalidNewareExcelError("x"), PermissionError("locked")),
                      _wrapped(InvalidSourceFormatError("x"), TimeoutError("slow"))):
            with self.subTest(error=repr(error)):
                self.assertFalse(source_format_damage(error))

    def test_parser_header_reports_damage_only_for_format_failures(self):
        with TemporaryDirectory() as directory:
            garbage = Path(directory) / "garbage.ndax"
            garbage.write_bytes(b"not a neware file" * 64)
            self.assertTrue(parsing.read_header_metadata(garbage)["error_damaged"])
            missing = parsing.read_header_metadata(Path(directory) / "missing.ndax")
            self.assertTrue(missing.get("error"))
            self.assertFalse(missing["error_damaged"])


class InspectFactTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def inspect(self, path: Path, **values) -> dict:
        with patch.object(worker, "path_cloud_only", return_value=False):
            return worker.inspect_fact(_fact(path, **values), True)

    def test_not_a_zip_and_truncated_archives_are_damaged(self):
        garbage = self.root / "garbage.ndax"
        garbage.write_bytes(b"not a neware file" * 64)
        truncated = self.root / "truncated.ndax"
        data = (SOURCES / "cycles_time_steps.ndax").read_bytes()
        truncated.write_bytes(data[: len(data) // 2])
        workbook = self.root / "garbage.xlsx"
        workbook.write_bytes(b"not a zip archive")
        for path, recognition in ((garbage, "recognized"), (truncated, "recognized"), (workbook, "pending")):
            with self.subTest(path=path.name):
                result = self.inspect(path)
                self.assertEqual((result["recognition"], result["metadata_state"]), (recognition, "unavailable"))
                self.assertEqual(result["failure_kind"], worker.FAILURE_FORMAT)
                self.assertFalse(worker.counts_as_warning(result))

    def test_io_failures_are_retryable(self):
        workbook = self.root / "locked.xlsx"
        workbook.write_bytes(b"PK")
        wrapped = _wrapped(neware_excel.InvalidNewareExcelError("Could not read"), PermissionError("locked"))
        with patch.object(parsing, "index_workbook", side_effect=wrapped):
            result = self.inspect(workbook)
        self.assertEqual((result["metadata_state"], result["failure_kind"]), ("unavailable", worker.FAILURE_IO))
        self.assertTrue(worker.counts_as_warning(result))

        source = self.root / "share.ndax"
        source.write_bytes(b"x")
        with patch.object(parsing, "read_header_metadata", side_effect=OSError("network name no longer available")):
            result = self.inspect(source)
        self.assertEqual(result["failure_kind"], worker.FAILURE_IO)
        missing = self.inspect(self.root / "gone.ndax")
        self.assertEqual((missing["metadata_state"], missing["failure_kind"]), ("unavailable", worker.FAILURE_IO))

    def test_change_during_read_is_retryable_even_for_a_broken_file(self):
        garbage = self.root / "garbage.ndax"
        garbage.write_bytes(b"not a neware file" * 64)
        result = self.inspect(garbage, size=1)
        self.assertEqual((result["metadata_state"], result["failure_kind"]), ("unavailable", worker.FAILURE_IO))

    def test_a_workbook_written_during_its_read_is_retryable_not_damaged(self):
        """Review round 6 (L1): the exception path makes the same after-read
        stat comparison as the normal path; a changed file is a read failure."""
        workbook = self.root / "saving.xlsx"
        workbook.write_bytes(b"PK half written")
        listed = _fact(workbook)

        def half_saved(path, metadata=True):
            Path(path).write_bytes(b"PK half written, now longer")
            raise zipfile.BadZipFile("File is not a zip file")

        with patch.object(worker, "path_cloud_only", return_value=False),                 patch.object(parsing, "index_workbook", side_effect=half_saved):
            result = worker.inspect_fact(listed, True)
        self.assertEqual((result["metadata_state"], result["failure_kind"]), ("unavailable", worker.FAILURE_IO))
        self.assertTrue(worker.counts_as_warning(result))
        # Unchanged, the same exception is damage, as before.
        with patch.object(parsing, "index_workbook", side_effect=zipfile.BadZipFile("File is not a zip file")):
            result = self.inspect(workbook)
        self.assertEqual(result["failure_kind"], worker.FAILURE_FORMAT)

    def test_success_and_exclusion_clear_an_earlier_failure(self):
        source = self.root / "cell.ndax"
        shutil.copyfile(SOURCES / "cycles_time_steps.ndax", source)
        result = self.inspect(source, failure_kind=worker.FAILURE_FORMAT, metadata_state="unavailable")
        self.assertEqual(result["metadata_state"], "ready")
        self.assertIsNone(result["failure_kind"])
        unrelated = self.root / "unrelated.xlsx"
        from openpyxl import Workbook
        Workbook().save(unrelated)
        result = self.inspect(unrelated, failure_kind=worker.FAILURE_IO)
        self.assertEqual(result["recognition"], "unsupported")
        self.assertIsNone(result["failure_kind"])


class ReaderFailureTests(unittest.TestCase):
    def test_reader_timeout_and_exit_are_retryable(self):
        facts = [dict(canonical=name, recognition="recognized", metadata_state="pending", metadata={}) for name in ("crash", "stall", "ok")]
        results = {result["canonical"]: result for result in read_headers(
            iter(facts), readers=2, metadata_enabled=True, timeout=6, cancelled=lambda: False, reader=controlled_reader)}
        self.assertEqual(results["stall"]["failure_kind"], worker.FAILURE_TIMEOUT)
        self.assertEqual(results["crash"]["failure_kind"], worker.FAILURE_IO)
        self.assertEqual(results["ok"]["metadata_state"], "ready")
        self.assertTrue(all(worker.counts_as_warning(results[name]) for name in ("stall", "crash")))


def _catalog_fact(path: str, **values) -> dict:
    fact = dict(canonical=path_key(path), path=path, name=path.rsplit("\\", 1)[-1], extension=Path(path).suffix,
                size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00Z", recognition="recognized",
                metadata_state="ready", metadata_version=1, supplier="Neware", metadata={})
    fact.update(values)
    return fact


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.catalog = Catalog(Path(self.temporary.name) / "catalog.sqlite")
        self.catalog.sync_roots([dict(id="root", path="C:\\cycling", enabled=True)])
        self.catalog.root_state("root", generation="one")

    def tearDown(self):
        self.temporary.cleanup()

    def kinds(self):
        with self.catalog.connect() as db:
            return {row["name"]: row["failure_kind"] for row in db.execute("SELECT name, failure_kind FROM entries")}

    def test_catalog_stores_kind_and_groups_damaged_files_apart(self):
        self.catalog.apply_batch("root", "one", [
            _catalog_fact("C:\\cycling\\broken.xlsx", recognition="pending", metadata_state="unavailable", failure_kind="format"),
            _catalog_fact("C:\\cycling\\broken.ndax", metadata_state="unavailable", failure_kind="format"),
            _catalog_fact("C:\\cycling\\locked.xlsx", recognition="pending", metadata_state="unavailable", failure_kind="io"),
            _catalog_fact("C:\\cycling\\slow.ndax", metadata_state="unavailable", failure_kind="timeout"),
            # Older rows (and anything else unknown) stay retryable.
            _catalog_fact("C:\\cycling\\unknown.ndax", metadata_state="unavailable"),
            _catalog_fact("C:\\cycling\\ready.ndax", failure_kind="format"),
        ])
        self.assertEqual(self.kinds(), {"broken.xlsx": "format", "broken.ndax": "format", "locked.xlsx": "io",
                                        "slow.ndax": "timeout", "unknown.ndax": None, "ready.ndax": None})
        totals = self.catalog.attention("root")["totals"]
        self.assertEqual(totals, {"unreadable": 1, "metadata_unavailable": 2, "damaged": 2, "excluded": 0,
                                  "pending": 0, "online_only": 0})
        page = self.catalog.attention("root", "damaged")
        self.assertEqual([item["name"] for item in page["files"]], ["broken.ndax", "broken.xlsx"])
        self.assertEqual(set(page["files"][0]), {"path", "name", "extension", "size", "modified_at"})
        state = self.catalog.roots()[0]
        self.assertEqual((state["damaged"], state["metadata_unavailable"], state["pending"]), (2, 3, 0))

        # A later successful read clears the kind; the file leaves every group.
        self.catalog.apply_batch("root", "one", [_catalog_fact("C:\\cycling\\broken.ndax")])
        self.assertIsNone(self.kinds()["broken.ndax"])
        self.assertEqual(self.catalog.attention("root")["totals"]["damaged"], 1)

    def test_search_results_do_not_expose_the_kind(self):
        self.catalog.apply_batch("root", "one", [
            _catalog_fact("C:\\cycling\\broken.ndax", metadata_state="unavailable", failure_kind="format")])
        settings = dict(roots=[dict(id="root", path="C:\\cycling", enabled=True)], formats=[".ndax"],
                        metadata_enabled=True)
        items = self.catalog.search(settings)["items"]
        self.assertEqual(len(items), 1)
        self.assertNotIn("failure_kind", items[0])

    def test_version_seven_catalog_upgrades_in_place_and_old_failures_stay_retryable(self):
        path = Path(self.temporary.name) / "old.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE entries (
                    id INTEGER PRIMARY KEY, canonical TEXT UNIQUE NOT NULL, path TEXT NOT NULL,
                    name TEXT NOT NULL, name_fold TEXT NOT NULL, extension TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, modified_at TEXT NOT NULL,
                    recognition TEXT NOT NULL, metadata_state TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}', metadata_version INTEGER NOT NULL DEFAULT 0,
                    supplier TEXT NOT NULL, technique TEXT, search_text TEXT NOT NULL,
                    file_created_at TEXT, first_indexed_at TEXT, folder_key TEXT
                );
                CREATE INDEX entry_search_state ON entries(canonical,recognition,metadata_state);
                CREATE TABLE memberships (root_id TEXT NOT NULL, canonical TEXT NOT NULL, generation TEXT NOT NULL,
                    PRIMARY KEY(root_id, canonical));
                CREATE TABLE roots (id TEXT PRIMARY KEY, path TEXT NOT NULL, canonical_root TEXT,
                    status TEXT NOT NULL DEFAULT 'queued', last_attempt TEXT, last_success TEXT,
                    message TEXT, generation TEXT, discovered INTEGER NOT NULL DEFAULT 0);
                INSERT INTO roots(id,path,generation) VALUES('root','C:\\cycling','one');
                INSERT INTO entries(canonical,path,name,name_fold,extension,size,mtime_ns,modified_at,recognition,
                    metadata_state,supplier,search_text)
                    VALUES('c:\\cycling\\old.xlsx','C:\\cycling\\old.xlsx','old.xlsx','old.xlsx','.xlsx',1,1,'x',
                    'pending','unavailable','Neware','old');
                INSERT INTO memberships VALUES('root','c:\\cycling\\old.xlsx','one');
                PRAGMA user_version=7;
            """)
        upgraded = Catalog(path)
        with upgraded.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
            index = db.execute("SELECT sql FROM sqlite_master WHERE name='entry_search_state'").fetchone()[0]
            self.assertIn("failure_kind", index)
        totals = upgraded.attention("root")["totals"]
        self.assertEqual((totals["unreadable"], totals["damaged"]), (1, 0))


class IndexedPassTests(unittest.TestCase):
    def test_only_damaged_files_leave_the_location_ready_and_listed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "sources"
            root.mkdir()
            shutil.copyfile(SOURCES / "cycles_time_steps.ndax", root / "cell.ndax")
            (root / "garbage.ndax").write_bytes(b"not a neware file" * 64)
            (root / "garbage.xlsx").write_bytes(b"not a zip archive")
            catalog = Catalog(Path(directory) / "catalog.sqlite")
            settings = dict(roots=[dict(id="root", path=str(root), enabled=True)], formats=[".ndax", ".xlsx"],
                            metadata_enabled=True, refresh_hours=24, paused=False)
            indexer = SearchIndexer(catalog, monitoring=False, timeout=45, header_readers=1)
            try:
                indexer.start(settings)
                indexer.configure(settings)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    state = catalog.roots()[0]
                    if state["status"] not in ("queued", "scanning"):
                        break
                    time.sleep(0.05)
                else:
                    self.fail("indexing pass did not finish")
            finally:
                indexer.stop()
            totals = catalog.attention("root")["totals"]
        # Damaged files do not make "Some files need attention"; they are listed.
        self.assertEqual(state["status"], "ready")
        self.assertIsNone(state["message"])
        self.assertEqual(state["damaged"], 2)
        self.assertEqual(totals["damaged"], 2)
        self.assertEqual(totals["unreadable"] + totals["metadata_unavailable"], 0)


if __name__ == "__main__":
    unittest.main()
