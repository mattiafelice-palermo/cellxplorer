"""Spec 138.2: faster search discovery, catalog writes and queries.

S1/S2: network discovery lists folders in parallel and looks up the previous
catalog in batches, with the serial walk's entries and errors. S4: unchanged
entries leave the full-text index alone, and pooled connections stay private
to one caller and are all closed with the indexer. S5: the query route reuses
the library snapshot until the library changes, and its page-only folder counts
and library rows give what the whole-catalog tables gave.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))

from backend.app.services import import_search_worker as worker, network_paths, process_priority  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
import sqlite3  # noqa: E402

from backend.app.services.import_search_catalog import FORMATS, METADATA_VERSION, Catalog, search_text  # noqa: E402


class DiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Creating a catalog commits its schema many times; copy one instead.
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        path = Path(folder.name) / "catalog.sqlite"
        Catalog(path)
        cls.empty_catalog = path.read_bytes()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / "root"
        for name in ("a", "a/deep", "b", "denied"):
            (self.root / name).mkdir(parents=True)
            (self.root / name / f"{name.replace('/', '_')}.ndax").write_bytes(b"x")
            (self.root / name / "notes.docx").write_bytes(b"x")
        (self.root / "top.mpr").write_bytes(b"x")
        (self.base / "catalog.sqlite").write_bytes(self.empty_catalog)
        self.catalog = Catalog(self.base / "catalog.sqlite")

    def scan(self, *, network: bool, denied: str | None = None, metadata=True):
        spool = self.base / "spool"
        spool.mkdir(exist_ok=True)
        messages: list[dict] = []
        real_scandir = os.scandir

        def scandir(path):
            if denied is not None and Path(path) == self.root / denied:
                raise PermissionError("denied")
            return real_scandir(path)

        def publish(message):
            messages.append(message)
            if message["kind"] == "traversed":
                (spool / "traversal.ack").touch()

        config = dict(formats=list(FORMATS), metadata_enabled=metadata, _discovery_only=True)
        with patch.object(process_priority, "install_parent_death_watchdog"), \
                patch.object(process_priority, "apply_background_process_priority"), \
                patch.object(worker, "logging"), patch.object(worker.os, "scandir", scandir), \
                patch.object(worker, "BatchSpool", lambda _: SimpleNamespace(put=publish)), \
                (network_paths.treat_as_network(self.root) if network else patch.object(worker, "_DISCOVERY_THREADS", 8)):
            worker.scan_root(dict(id="a", path=str(self.root), generation="g"), config, str(self.catalog.path), str(spool))
        (spool / "traversal.ack").unlink(missing_ok=True)
        facts = sorted((fact for message in messages if message["kind"] == "batch" for fact in message["facts"]),
                       key=lambda fact: fact["canonical"])
        traversed = next(message for message in messages if message["kind"] == "traversed")
        return facts, traversed, messages

    def test_network_listing_equals_the_serial_walk(self):
        for denied in (None, "denied", ""):
            with self.subTest(denied=denied):
                serial = self.scan(network=False, denied=denied)
                parallel = self.scan(network=True, denied=denied)
                self.assertEqual(parallel[:2], serial[:2])
        facts, traversed, _ = self.scan(network=True)
        self.assertEqual([fact["name"] for fact in facts], ["a.ndax", "a_deep.ndax", "b.ndax", "denied.ndax", "top.mpr"])
        self.assertTrue(traversed["complete"])
        _, traversed, _ = self.scan(network=True, denied="")
        self.assertFalse(traversed["complete"])
        self.assertIn("denied", traversed["root_error"])

    def test_network_listing_runs_on_several_threads(self):
        threads = set()
        real = worker._list_directory

        def listing(directory, formats):
            import threading
            threads.add(threading.current_thread().name)
            return real(directory, formats)

        with patch.object(worker, "_list_directory", listing):
            self.scan(network=True)
        self.assertTrue(all(name.startswith("discovery") for name in threads))
        with patch.object(worker, "_list_directory", listing):
            threads.clear()
            self.scan(network=False)
        self.assertEqual(threads, {"MainThread"})

    def test_previous_facts_are_reused_through_batched_lookups(self):
        facts, _, _ = self.scan(network=True)
        self.catalog.sync_roots([dict(id="a", path=str(self.root))])
        self.catalog.root_state("a", generation="g")
        self.catalog.apply_batch("a", "g", [dict(fact, metadata_state="ready", metadata_version=METADATA_VERSION,
                                                 recognition="recognized", metadata={"barcode": "B"}) for fact in facts])
        statements: list[str] = []
        real_connect = worker.sqlite3.connect

        def connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        with patch.object(worker.sqlite3, "connect", connect):
            again, _, messages = self.scan(network=True)
        self.assertTrue(all(fact["metadata"] == {"barcode": "B"} and fact["metadata_state"] == "ready" for fact in again))
        lookups = [sql for sql in statements if "FROM entries" in sql and "IN (" in sql]
        self.assertEqual(len(lookups), 1)
        self.assertNotIn("search_text", lookups[0])
        self.assertLessEqual(sum(message["kind"] == "progress" for message in messages), 2)



def _fact(index: int, **changes) -> dict:
    return {**dict(canonical=f"c:\\data\\f{index}.ndax", path=f"C:\\data\\f{index}.ndax", name=f"f{index}.ndax",
                extension=".ndax", size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00+00:00", recognition="recognized",
                metadata_state="ready", metadata_version=METADATA_VERSION, metadata={"barcode": f"B{index}"},
                supplier="Neware", file_created_at=None), **changes}


class CatalogWriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        path = Path(folder.name) / "catalog.sqlite"
        catalog = Catalog(path)
        catalog.sync_roots([dict(id="a", path="C:\\data")])
        catalog.root_state("a", generation="g")
        cls.template = path.read_bytes()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "catalog.sqlite"
        self.path.write_bytes(self.template)

    def fts_rows(self, catalog):
        with catalog.connect() as db:
            return [tuple(row) for row in db.execute("SELECT * FROM search_fts_data ORDER BY id")]

    def test_unchanged_entries_leave_the_full_text_index_alone(self):
        catalog = Catalog(self.path)
        facts = [_fact(index) for index in range(200)]
        catalog.apply_batch("a", "g", facts)
        before = self.fts_rows(catalog)
        with catalog.connect() as db:
            first_indexed = db.execute("SELECT first_indexed_at FROM entries WHERE canonical=?", (facts[0]["canonical"],)).fetchone()[0]
        catalog.apply_batch("a", "g", [dict(fact, failure_kind="io", metadata_state="unavailable") for fact in facts])
        self.assertEqual(self.fts_rows(catalog), before)
        with catalog.connect() as db:
            row = db.execute("SELECT first_indexed_at, failure_kind, folder_key FROM entries WHERE canonical=?",
                             (facts[0]["canonical"],)).fetchone()
        self.assertEqual(tuple(row), (first_indexed, "io", "c:\\data"))
        catalog.apply_batch("a", "g", [_fact(0, metadata={"barcode": "NEW"})])
        self.assertEqual([item["canonical"] for item in catalog.search(
            dict(roots=[dict(id="a", enabled=True)], formats=[".ndax"], metadata_enabled=True), query="new")["items"]],
            [facts[0]["canonical"]])

    def test_search_text_keeps_each_location_form_once(self):
        self.assertEqual(search_text("C:\\Data\\x.ndax", {"barcode": "B"}, "c:\\data\\x.ndax"), "c:\\data\\x.ndax\nb")
        self.assertEqual(search_text("C:/Data/x.ndax", {}, "d:\\x.ndax").split("\n"), ["c:/data/x.ndax", "c:\\data\\x.ndax", "d:\\x.ndax", ""])

    def test_older_catalog_gets_the_guarded_trigger_and_shorter_search_text(self):
        catalog = Catalog(self.path)
        catalog.apply_batch("a", "g", [_fact(1)])
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER entries_au")
            db.execute("""CREATE TRIGGER entries_au AFTER UPDATE OF search_text ON entries BEGIN
                INSERT INTO search_fts(search_fts,rowid,search_text) VALUES('delete',old.id,old.search_text);
                INSERT INTO search_fts(rowid,search_text) VALUES(new.id,new.search_text); END""")
            db.execute("UPDATE entries SET search_text=search_text || char(10) || canonical")
            db.execute("PRAGMA user_version=8")
        db.close()
        upgraded = Catalog(self.path)
        with upgraded.connect() as db:
            trigger = db.execute("SELECT sql FROM sqlite_master WHERE name='entries_au'").fetchone()[0]
            text = db.execute("SELECT search_text FROM entries").fetchone()[0]
            db.execute("INSERT INTO search_fts(search_fts) VALUES('integrity-check')")
        self.assertIn("old.search_text IS NOT new.search_text", trigger)
        self.assertEqual(text, search_text("C:\\data\\f1.ndax", {"barcode": "B1"}, "c:\\data\\f1.ndax"))

    def test_pooled_connections_are_private_reset_and_closed(self):
        catalog = Catalog(self.path, pooled=True)
        with catalog.connect() as first:
            first.execute("CREATE TEMP TABLE scratch(x)")
            with catalog.connect() as nested:
                self.assertIsNot(nested, first)
        with catalog.connect() as again:
            self.assertIn(again, (first, nested))
            self.assertEqual(again.execute("SELECT count(*) FROM temp.sqlite_master").fetchone()[0], 0)
        catalog.close()
        self.path.rename(self.path.with_suffix(".moved"))  # No handle is left open.
        self.path.with_suffix(".moved").rename(self.path)
        with catalog.connect() as db:
            db.execute("SELECT 1")
        self.path.rename(self.path.with_suffix(".moved"))

    def test_replaced_file_is_not_read_through_an_old_connection(self):
        catalog = Catalog(self.path, pooled=True)
        catalog.apply_batch("a", "g", [_fact(1)])
        with catalog.connect() as db:
            db.execute("SELECT 1")
        catalog.close()
        catalog = Catalog(self.path, pooled=True)
        with catalog.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 1)
        self.assertEqual(len(catalog._pool), 1)
        catalog._pool_identity = ("another", "file")
        with catalog.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 1)
        self.assertEqual(len(catalog._pool), 1)
        catalog.close()



class LibraryGenerationTests(unittest.TestCase):
    """Spec 138.2 S5: every kind of library change gives the next search a new snapshot."""

    @classmethod
    def setUpClass(cls):
        from sqlalchemy import create_engine
        from backend.app import models  # noqa: F401 - registers the tables
        from backend.app.db import Base
        from tests.db_template import copy_schema

        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.template = Path(folder.name) / "template.sqlite"
        engine = create_engine(f"sqlite:///{cls.template}")
        copy_schema(engine, Base.metadata)
        engine.dispose()

    def setUp(self):
        import shutil
        from sqlalchemy import create_engine
        from backend.app.services import library_generation

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "library.sqlite"
        shutil.copyfile(self.template, self.path)
        self.engine = create_engine(f"sqlite:///{self.path}")
        self.addCleanup(self.engine.dispose)
        with self.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        library_generation.install(self.engine)

    def snapshot(self):
        from sqlalchemy.orm import Session
        from backend.app.services.import_search_filters import library_snapshot

        with Session(self.engine) as db:
            return library_snapshot(db, [])

    def test_commits_and_raw_writers_change_the_key(self):
        from backend.app.services import library_generation
        from backend.app.models import Cell
        from sqlalchemy.orm import Session

        key = library_generation.database_key(str(self.path))
        with Session(self.engine) as db:
            db.add(Cell(name="One")); db.commit()
        self.assertNotEqual(library_generation.database_key(str(self.path)), key)
        key = library_generation.database_key(str(self.path))
        with sqlite3.connect(self.path) as raw:  # Another process or a raw connection.
            raw.execute("UPDATE cells SET name='Two'")
        raw.close()
        self.assertNotEqual(library_generation.database_key(str(self.path)), key)
        key = library_generation.database_key(str(self.path))
        library_generation.bump()
        self.assertNotEqual(library_generation.database_key(str(self.path)), key)
        self.assertTrue(library_generation.tracks(self.engine))

    def test_snapshot_is_kept_until_the_library_changes(self):
        from sqlalchemy.orm import Session
        from backend.app.models import Analysis, Cell, SourceFile, Test, TestFile
        from backend.app.services.import_search_catalog import path_key
        from backend.app.services.import_search_filters import library_snapshot

        key = path_key("C:\\data\\a.ndax")
        self.snapshot()  # The first read creates the write-ahead log, which ends that snapshot.
        self.assertIs(self.snapshot(), self.snapshot())
        with Session(self.engine) as db:  # Import: a Cell with a source.
            source = SourceFile(hash="a", path="C:\\data\\a.ndax", filename="a.ndax", size=1, ext="ndax")
            test = Test(cell=Cell(name="Imported"), name="internal")
            db.add_all([source, test]); db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0)); db.commit()
            cell_id = test.cell_id
        self.assertEqual(self.snapshot()[0][key]["cell_name"], "Imported")
        with Session(self.engine) as db:
            db.get(Cell, cell_id).name = "Renamed"; db.commit()
        self.assertEqual(self.snapshot()[0][key]["cell_name"], "Renamed")
        with Session(self.engine) as db:
            db.add(Analysis(title="Study", spec={"selection": {"entries": [{"kind": "cell", "ref_id": cell_id}]}})); db.commit()
        self.assertEqual([item["name"] for item in self.snapshot()[0][key]["analyses"]], ["Study"])
        with Session(self.engine) as db:
            db.delete(db.get(Test, test.id)); db.delete(db.get(Cell, cell_id)); db.commit()
        self.assertNotIn(key, self.snapshot()[0])
        with Session(self.engine) as db:  # A caller's own transaction may hold uncommitted edits.
            db.add(Cell(name="Pending")); db.flush()
            first, second = library_snapshot(db, [])[0], library_snapshot(db, [])[0]
            self.assertIsNot(first, second)

    def test_selection_entries_are_read_as_before(self):
        from sqlalchemy.orm import Session
        from backend.app.models import Analysis, Cell, SourceFile, Test, TestFile

        with Session(self.engine) as db:
            source = SourceFile(hash="a", path="C:\\data\\a.ndax", filename="a.ndax", size=1, ext="ndax")
            test = Test(cell=Cell(name="Cell"), name="internal")
            db.add_all([source, test]); db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            ref = test.cell_id
            for title, spec in (("listed", {"selection": {"entries": [{"kind": "cell", "ref_id": ref}, 3, None]}}),
                                ("float id", {"selection": {"entries": [{"kind": "cell", "ref_id": float(ref)}]}}),
                                ("text entries", {"selection": {"entries": "x"}}), ("list selection", {"selection": [1]}),
                                ("list spec", [1]), ("null", None), ("no entries", {"selection": {}}),
                                # Python writes these as NaN and Infinity, which strict JSON has no words for.
                                ("not a number", {"plot": {"min": float("nan")}, "selection": {"entries": [
                                    {"kind": "cell", "ref_id": ref, "offset": float("-inf")}]}})):
                db.add(Analysis(title=title, spec=spec))
            db.commit()
        names = [item["name"] for item in self.snapshot()[0]["c:\\data\\a.ndax"]["analyses"]]
        self.assertEqual(names, ["listed", "float id", "not a number"])


class QueryPathTests(unittest.TestCase):
    """Page-only folder counts and library rows equal the whole-catalog tables."""

    def test_page_paths_match_the_whole_catalog_paths(self):
        from backend.app.services import import_search_filters as filters_module

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        catalog = Catalog(Path(folder.name) / "catalog.sqlite", pooled=True)
        self.addCleanup(catalog.close)
        catalog.sync_roots([dict(id="a", path="C:\\data"), dict(id="b", path="C:\\data\\f1")])
        catalog.root_state("a", generation="g", status="ready")
        catalog.root_state("b", generation="g", status="ready")
        facts = [_fact(index, canonical=f"c:\\data\\f{index % 3}\\r{index}.ndax", path=f"C:\\data\\f{index % 3}\\r{index}.ndax",
                       name=f"r{index}.ndax", size=10 + index, metadata={"cycle_count": index} if index % 2 else {})
                 for index in range(30)]
        catalog.apply_batch("a", "g", facts)
        catalog.apply_batch("b", "g", [fact for fact in facts if "\\f1\\" in fact["canonical"]])
        library = {facts[index]["canonical"]: dict(registered=True, size=10 + index, mtime=1, cycle_count=100 + index,
                                                   cells=[dict(id=index, name=f"C{index}")], cell_name=f"C{index}",
                                                   cell_notes="", cell_metadata="", analyses=[], replicates=[])
                   for index in (2, 5, 9)}
        config = dict(roots=[dict(id="a", enabled=True), dict(id="b", enabled=True)], formats=list(FORMATS),
                      metadata_enabled=True)

        def search(**filters):
            return filters_module.filtered_search(catalog, config, "", filters, 3, 20, library)

        plain = search(sort="name")
        # Reads the library in its order (whole table) and counts every folder (whole table).
        whole = search(sort="name", ranges={"cycle_count": {"unknown": "include"}, "folder_count": {"unknown": "include"}})
        self.assertEqual(plain, whole)
        self.assertEqual([item["folder_count"] for item in plain["items"]][:3], [10, 10, 10])
        self.assertEqual({item["root_id"] for item in plain["items"] if "\\f1\\" in item["canonical"]}, {"b"})
        self.assertTrue(any(item["registered"] for item in plain["items"]))
        catalog.apply_batch("a", "g", [_fact(99, canonical="c:\\data\\f0\\new.ndax", path="C:\\data\\f0\\new.ndax", name="new.ndax")])
        self.assertEqual(search(sort="name")["total"], 31)  # A write ends the kept total.
        self.assertEqual(catalog.techniques(config), [])
        catalog.apply_batch("a", "g", [_fact(98, metadata={"technique": "GCPL"})])
        self.assertEqual(catalog.techniques(config), ["GCPL"])

        # The indexer commits between the folder counts and the total of one
        # search: the next search must not reuse that older total.
        indexer = Catalog(Path(folder.name) / "catalog.sqlite")
        by_folder = dict(sort="folder_count_desc")
        kept, calls = catalog._cached, []

        def cached(key, *arguments):
            value = kept(key, *arguments)
            if key[0] == "folder_counts" and not calls:
                calls.append(key)
                indexer.apply_batch("a", "g", [_fact(97)])
            return value

        with patch.object(catalog, "_cached", cached):
            before = search(**by_folder)["total"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(search(**by_folder)["total"], before + 1)


if __name__ == "__main__":
    unittest.main()
