"""Spec 129 I: cloud-only placeholders are never read by indexing, import
hints or the folder listing, and source monitoring ignores placeholder-only
state changes. The Windows attributes are faked; nothing touches OneDrive."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from backend.app.services.filesystem_cleanup import TemporaryDirectory
from backend.app.services import cloud_files
from backend.app.services import import_file_hints
from backend.app.services import import_search_worker as worker
from backend.app.services.import_search_catalog import Catalog, path_key


def _fact(path: str, **values) -> dict:
    fact = dict(canonical=path_key(path), path=path, name=Path(path).name, extension=Path(path).suffix,
                size=4, mtime_ns=1, modified_at="2026-01-01T00:00:00Z", recognition="recognized",
                metadata_state="pending", metadata_version=0, supplier="Neware", metadata={})
    fact.update(values)
    return fact


class CloudFileAttributeTests(unittest.TestCase):
    def test_recall_and_offline_attributes_mark_a_placeholder(self):
        self.assertTrue(cloud_files.attributes_cloud_only(0x400000))  # RECALL_ON_DATA_ACCESS
        self.assertTrue(cloud_files.attributes_cloud_only(0x40000))   # RECALL_ON_OPEN
        self.assertTrue(cloud_files.attributes_cloud_only(0x1000))    # OFFLINE
        self.assertTrue(cloud_files.attributes_cloud_only(0x400000 | 0x100000))
        # Pinned, unpinned-but-local, archive and normal files are local.
        for attributes in (0, 0x20, 0x80, 0x80000, 0x100000, None):
            self.assertFalse(cloud_files.attributes_cloud_only(attributes))
        self.assertTrue(cloud_files.stat_cloud_only(SimpleNamespace(st_file_attributes=0x400020)))
        self.assertFalse(cloud_files.stat_cloud_only(SimpleNamespace()))

    def test_missing_path_is_not_cloud_only(self):
        self.assertFalse(cloud_files.path_cloud_only(ROOT / "does-not-exist.ndax"))


class CloudFileReadTests(unittest.TestCase):
    def test_indexing_skips_the_header_of_a_cloud_only_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.xlsx"
            path.write_bytes(b"data")
            from backend.app.services import parsing
            with patch.object(worker, "path_cloud_only", return_value=True), \
                 patch.object(parsing, "read_header_metadata", side_effect=AssertionError("header read")), \
                 patch.object(parsing, "workbook_format", side_effect=AssertionError("workbook read")):
                result = worker.inspect_fact(_fact(str(path), recognition="pending"), True)
        self.assertEqual(result["metadata_state"], "online_only")
        self.assertEqual(result["recognition"], "pending")
        self.assertEqual(result["metadata"], {})

    def test_import_hint_reports_online_only_without_reading(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.ndax"
            path.write_bytes(b"data")
            with patch.object(cloud_files, "path_cloud_only", return_value=True), \
                 patch.object(import_file_hints.parsing, "read_header_metadata", side_effect=AssertionError("header read")):
                hint = import_file_hints.inspect_header_hint(str(path))
        self.assertTrue(hint["online_only"])
        self.assertIsNone(hint["error"])
        self.assertIsNone(hint["compatible"])
        self.assertEqual(hint["supplier"], "Neware")

    def test_folder_listing_marks_only_files_with_placeholder_attributes(self):
        from backend.app.routers import files
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "local.ndax").write_bytes(b"data")
            (Path(tmp) / "cloud.ndax").write_bytes(b"cloud data")
            with patch.object(files, "stat_cloud_only", side_effect=lambda value: value.st_size == 10):
                listing = files.browse_import_directory(tmp)
        flags = {entry["name"]: entry["online_only"] for entry in listing["entries"]}
        self.assertEqual(flags, {"cloud.ndax": True, "local.ndax": False})


class CloudFileCatalogTests(unittest.TestCase):
    def test_online_only_files_are_counted_on_their_own_and_never_as_pending_or_warnings(self):
        with TemporaryDirectory() as tmp:
            catalog = Catalog(Path(tmp) / "catalog.sqlite")
            catalog.sync_roots([{"id": "root", "path": "C:\\cycling", "enabled": True}])
            catalog.root_state("root", generation="one")
            cloud = _fact("C:\\cycling\\cloud.xlsx", )
            cloud.update(recognition="pending", metadata_state="online_only")
            local = _fact("C:\\cycling\\local.ndax")
            local.update(metadata_state="ready", metadata_version=1)
            catalog.apply_batch("root", "one", [cloud, local])
            state = catalog.roots()[0]
            totals = catalog.attention("root")["totals"]
        self.assertEqual(state["online_only"], 1)
        self.assertEqual(state["pending"], 0)
        self.assertEqual(state["count"], 2)
        self.assertEqual(totals["online_only"], 1)
        self.assertEqual(totals["pending"], 0)
        self.assertEqual(totals["unreadable"], 0)


class CloudFileSourceMonitoringTests(unittest.TestCase):
    def test_placeholder_state_change_alone_never_hashes_or_reports_a_change(self):
        """Hydrating or freeing up a OneDrive file changes only its attributes."""
        from backend.app.routers import library
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.ndax"
            path.write_bytes(b"cell data")
            stat = path.stat()
            job = {"id": 7, "path": str(path), "hash": "abc", "observed_size": stat.st_size,
                   "observed_mtime_ns": stat.st_mtime_ns, "location_status": "online"}
            recorded = []
            with patch.object(library, "_update_source_check_file"), \
                 patch.object(library, "_record_source_check_result",
                              side_effect=lambda job_id, db, source_job, result: recorded.append(result)), \
                 patch.object(library.parsing, "compute_hash", side_effect=AssertionError("content read")), \
                 patch.object(library, "_sleep", side_effect=AssertionError("stability wait")):
                library._run_metadata_source_checks(1, None, [job], batch_size=8, worker_count=1, stability_seconds=0)
        self.assertEqual([result["location_status"] for result in recorded], ["online"])

    def test_monitor_keeps_a_freed_up_changed_source_changed_unread(self):
        """Automatic checks must not download a changed source again on every pass."""
        from backend.app.routers import library
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.ndax"
            path.write_bytes(b"edited cell data")
            stat = path.stat()
            job = {"id": 8, "path": str(path), "hash": "registered", "observed_size": stat.st_size,
                   "observed_mtime_ns": stat.st_mtime_ns, "location_status": "changed"}

            def run(cloud_only, compute_hash):
                recorded = []
                with patch.object(library, "_update_source_check_file"),                      patch.object(library, "stat_cloud_only", return_value=cloud_only),                      patch.object(library, "_record_source_check_result",
                                  side_effect=lambda job_id, db, source_job, result: recorded.append(result)),                      patch.object(library.parsing, "compute_hash", side_effect=compute_hash),                      patch.object(library, "_sleep"):
                    library._run_metadata_source_checks(1, None, [job], batch_size=8, worker_count=1, stability_seconds=0)
                return [result["location_status"] for result in recorded]

            self.assertEqual(run(True, AssertionError("content read")), ["changed"])
            # A local changed file is verified again, as on main.
            self.assertEqual(run(False, lambda _path: "edited"), ["changed"])

    def test_checksum_check_leaves_an_unchanged_placeholder_unread(self):
        """An explicit Check sources run must not download a whole OneDrive library."""
        from backend.app.routers import library
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.ndax"
            path.write_bytes(b"cell data")
            stat = path.stat()
            job = {"id": 3, "path": str(path), "hash": "abc", "observed_size": stat.st_size,
                   "observed_mtime_ns": stat.st_mtime_ns, "location_status": "online"}
            unread = patch.object(library.parsing, "compute_hash", side_effect=AssertionError("content read"))
            with patch.object(library, "stat_cloud_only", return_value=True), unread:
                result = library._source_check_worker(job)
            self.assertEqual(result["location_status"], "online")
            self.assertEqual(result["hash"], "abc")
            self.assertNotIn("hashed", result)
            # Spec 131 review M1: a placeholder whose size or time moved is not
            # read either (that would download it); its status is left alone.
            with patch.object(library, "stat_cloud_only", return_value=True), unread:
                result = library._source_check_worker({**job, "observed_size": stat.st_size + 1})
            self.assertEqual(result["location_status"], library.ONLINE_ONLY_CHECK_STATUS)
            self.assertNotIn("hashed", result)
            # With Download without asking on it is read, and a local file is
            # always hashed.
            for extra, cloud in (({"observed_size": stat.st_size + 1, "allow_online_only": True}, True), ({}, False)):
                with patch.object(library, "stat_cloud_only", return_value=cloud),                         patch.object(library.parsing, "compute_hash", return_value="new") as hashed:
                    result = library._source_check_worker({**job, **extra})
                hashed.assert_called_once()
                self.assertEqual(result["location_status"], "changed")

    def test_freed_up_changed_source_stays_changed(self):
        """A change found while the file was local survives OneDrive freeing up space."""
        from backend.app.routers import library
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.ndax"
            path.write_bytes(b"edited cell data")
            stat = path.stat()
            job = {"id": 4, "path": str(path), "hash": "registered", "observed_size": stat.st_size,
                   "observed_mtime_ns": stat.st_mtime_ns, "location_status": "changed"}
            unread = patch.object(library.parsing, "compute_hash", side_effect=AssertionError("content read"))
            with patch.object(library, "stat_cloud_only", return_value=True), unread:
                result = library._source_check_worker(job)
            self.assertEqual(result["location_status"], "changed")
            self.assertNotIn("hashed", result)
            # Spec 131 review M1: any other earlier state (offline, changing,
            # never checked) is decided from the stat alone: a placeholder whose
            # size and time match the registered file is that file, so it is
            # online again, unread.
            for prior in ("offline", "changing", None):
                with (
                    patch.object(library, "stat_cloud_only", return_value=True),
                    patch.object(library.parsing, "compute_hash", side_effect=AssertionError("content read")),
                ):
                    result = library._source_check_worker({**job, "location_status": prior})
                self.assertEqual(result["location_status"], "online")
                self.assertEqual(result["hash"], "registered")
                self.assertNotIn("hashed", result)


if __name__ == "__main__":
    unittest.main()
