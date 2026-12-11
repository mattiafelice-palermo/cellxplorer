"""Spec 131 E: nothing downloads an online-only (OneDrive/SharePoint) file without the user's say.

The Windows placeholder attributes are faked through ``cloud_files.stat_cloud_only``; nothing
touches OneDrive. The MCP tests run on the disposable library of the MCP source-tool tests.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.routers import files as files_router
from app.routers import settings as settings_router
from app.services import cloud_files, import_inspection, mcp_file_inspect, parsing
from tests import test_mcp_sources_imports as sources
from tests.db_template import copy_schema  # noqa: E402

def memory_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    copy_schema(engine, Base.metadata)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)(), engine


class SettingTests(unittest.TestCase):
    def test_download_without_asking_is_off_by_default_and_stored_on_the_server(self):
        db, engine = memory_session()
        try:
            self.assertFalse(cloud_files.auto_download_enabled(db))
            self.assertEqual(settings_router.get_online_only_file_settings(db).auto_download, False)
            saved = settings_router.update_online_only_file_settings(
                settings_router.OnlineOnlyFileSettings(auto_download=True), db,
            )
            self.assertTrue(saved.auto_download)
            self.assertTrue(cloud_files.auto_download_enabled(db))
            settings_router.update_online_only_file_settings(
                settings_router.OnlineOnlyFileSettings(auto_download=False), db,
            )
            self.assertFalse(cloud_files.auto_download_enabled(db))
        finally:
            db.close()
            engine.dispose()

    def test_an_unreadable_setting_means_off(self):
        broken = mock.Mock()
        broken.get.side_effect = RuntimeError("database locked")
        self.assertFalse(cloud_files.auto_download_enabled(broken))

    def test_sizes_use_the_import_dialog_wording(self):
        self.assertEqual(cloud_files.format_download_size(0), "0 B")
        self.assertEqual(cloud_files.format_download_size(1023), "1023 B")
        self.assertEqual(cloud_files.format_download_size(2048), "2 KB")
        self.assertEqual(cloud_files.format_download_size(1536), "1.5 KB")
        self.assertEqual(cloud_files.format_download_size(25 * 1024 * 1024), "25 MB")


class InspectionGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "run.ndax"
        self.path.write_bytes(b"x" * 2048)

    def test_an_online_only_file_is_refused_before_anything_reads_it(self):
        unread = AssertionError("the file was read")
        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True), \
                mock.patch.object(cloud_files, "auto_download_enabled", return_value=False), \
                mock.patch.object(parsing, "capture_source_fingerprint", side_effect=unread), \
                mock.patch.object(parsing, "compute_hash", side_effect=unread), \
                mock.patch.object(parsing, "read_header_metadata", side_effect=unread):
            with self.assertRaises(import_inspection.OnlineOnlyDownloadRefused) as caught:
                import_inspection.inspect_file(str(self.path), allow_online_only=False)
        refusal = caught.exception
        self.assertIsInstance(refusal, import_inspection.SourceInspectionRejection)
        self.assertEqual(refusal.kind, "online_only")
        self.assertEqual(refusal.size, 2048)
        self.assertIn("run.ndax", str(refusal))
        self.assertIn("2 KB", str(refusal))
        self.assertIn("Download without asking", str(refusal))
        self.assertNotIn(self.tmp.name, str(refusal))

    def test_it_is_allowed_by_the_request_or_by_the_setting(self):
        sentinel = object()
        for allow, setting in ((True, False), (False, True)):
            with self.subTest(allow=allow, setting=setting), \
                    mock.patch.object(cloud_files, "stat_cloud_only", return_value=True), \
                    mock.patch.object(cloud_files, "auto_download_enabled", return_value=setting), \
                    mock.patch.object(import_inspection, "_inspect_file", return_value=sentinel) as inspected:
                self.assertIs(import_inspection.inspect_file(str(self.path), allow_online_only=allow), sentinel)
                inspected.assert_called_once()

    def test_an_allowed_request_costs_no_stat_and_a_local_file_is_inspected(self):
        with mock.patch.object(import_inspection.os, "stat", side_effect=AssertionError("stat")):
            self.assertIsNone(import_inspection.online_only_refusal(str(self.path), allow_download=True))
        with mock.patch.object(cloud_files, "auto_download_enabled", side_effect=AssertionError("setting read")):
            self.assertIsNone(import_inspection.online_only_refusal(str(self.path), allow_download=False))
        self.assertIsNone(import_inspection.online_only_refusal(str(self.path) + ".missing", allow_download=False))

    def test_a_network_path_is_not_stated_by_the_guard(self):
        """Review round 6 (L4): placeholders are local, so the guard makes no stat
        of a network path (in the inspection and in the AI tools' refusal)."""
        from app.services import network_paths

        no_stat = AssertionError("network path stat'ed by the online-only guard")
        with network_paths.treat_as_network(self.tmp.name),                 mock.patch.object(import_inspection.os, "stat", side_effect=no_stat),                 mock.patch.object(mcp_file_inspect.os, "stat", side_effect=no_stat),                 mock.patch.object(cloud_files, "stat_cloud_only", return_value=True),                 mock.patch.object(cloud_files, "auto_download_enabled", return_value=False):
            self.assertIsNone(import_inspection.online_only_refusal(str(self.path), allow_download=False))
            for before_approval in (False, True):
                mcp_file_inspect.refuse_online_only(None, [str(self.path)], before_approval=before_approval)
        # A local path still gets its one stat and is refused.
        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True),                 mock.patch.object(cloud_files, "auto_download_enabled", return_value=False):
            self.assertIsNotNone(import_inspection.online_only_refusal(str(self.path), allow_download=False))

    def test_batch_inspection_reports_the_refusal_as_a_failure(self):
        sentinel = import_inspection.FileInspection(str(self.path), "run.ndax", 2048, 1, "ndax", "a" * 64, {})
        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True), \
                mock.patch.object(cloud_files, "auto_download_enabled", return_value=False), \
                mock.patch.object(import_inspection, "_inspect_file", return_value=sentinel):
            refused = import_inspection.inspect_files([str(self.path)], allow_online_only=False)
            allowed = import_inspection.inspect_files([str(self.path)])
        self.assertIsNone(refused[0].inspection)
        self.assertEqual(refused[0].error_kind, "online_only")
        self.assertIn("2 KB", refused[0].error)
        self.assertIs(allowed[0].inspection, sentinel)


class InspectRouteTests(unittest.TestCase):
    """The import inspection route refuses unless the request allows it (Load cells does, after asking)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "run.ndax"
        self.path.write_bytes(b"x" * 2048)
        self.db, self.engine = memory_session()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def inspect(self, **extra):
        inspected = import_inspection.FileInspection(str(self.path), "run.ndax", 2048, 1, "ndax", "a" * 64, {})
        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True), \
                mock.patch.object(import_inspection, "_inspect_file", return_value=inspected) as read, \
                mock.patch.object(files_router, "_inspect_import_path", return_value={"source_path": str(self.path), "size": 2048}):
            result = files_router.inspect_import_paths(
                files_router.ImportPathInspectRequest(paths=[str(self.path)], **extra), self.db,
            )
        return result, read

    def test_refused_by_default_with_the_size(self):
        result, read = self.inspect()
        read.assert_not_called()
        self.assertEqual(result["files"], [])
        failure = result["failures"][0]
        self.assertEqual(failure["source_error_kind"], "online_only")
        self.assertIn("2 KB", failure["error"])
        # Review round 2 (L3): the size travels with the refusal for the app's question.
        self.assertEqual(failure["size"], 2048)

    def test_allowed_by_the_request(self):
        result, read = self.inspect(allow_online_only_download=True)
        read.assert_called_once()
        self.assertEqual(result["failures"], [])

    def test_allowed_by_download_without_asking(self):
        cloud_files.set_auto_download(self.db, True)
        self.db.commit()
        result, read = self.inspect()
        read.assert_called_once()
        self.assertEqual(result["failures"], [])


class AgreedPathsTests(unittest.TestCase):
    """Review round 7 (L1): the user's agreement covers the files they agreed to, not every
    file of the request; a file the listing thought local but that is online only is refused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.agreed = Path(self.tmp.name) / "agreed.ndax"
        self.stale = Path(self.tmp.name) / "thought-local.ndax"
        for path in (self.agreed, self.stale):
            path.write_bytes(b"x" * 4096)
        self.db, self.engine = memory_session()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def inspect(self, **extra):
        def read(path_string, *_args, **_kwargs):
            path = Path(path_string)
            return import_inspection.FileInspection(str(path), path.name, 4096, 1, "ndax", "a" * 64, {})

        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True),                 mock.patch.object(import_inspection, "_inspect_file", side_effect=read) as reads,                 mock.patch.object(files_router, "_inspect_import_path",
                                  side_effect=lambda path, *_a, **_k: {"source_path": str(path), "size": 4096}):
            result = files_router.inspect_import_paths(
                files_router.ImportPathInspectRequest(paths=[str(self.agreed), str(self.stale)], **extra), self.db,
            )
        return result, [Path(call.args[0]).name for call in reads.call_args_list]

    def test_only_the_agreed_files_are_downloaded(self):
        result, read = self.inspect(allow_online_only_paths=[str(self.agreed)])
        self.assertEqual(read, ["agreed.ndax"])
        self.assertEqual([item["source_path"] for item in result["files"]], [str(self.agreed)])
        [failure] = result["failures"]
        self.assertEqual((failure["path"], failure["source_error_kind"], failure["size"]),
                         (str(self.stale), "online_only", 4096))

    def test_an_agreed_path_matches_whatever_its_case_or_separators(self):
        variant = str(self.agreed).upper() if os.name == "nt" else str(self.agreed)
        _result, read = self.inspect(allow_online_only_paths=[variant.replace("\\", "/")])
        self.assertEqual(read, ["agreed.ndax"])

    def test_the_older_boolean_and_the_setting_still_allow_every_file(self):
        _result, read = self.inspect(allow_online_only_download=True)
        self.assertEqual(sorted(read), ["agreed.ndax", "thought-local.ndax"])
        cloud_files.set_auto_download(self.db, True)
        self.db.commit()
        _result, read = self.inspect()
        self.assertEqual(sorted(read), ["agreed.ndax", "thought-local.ndax"])

    def test_no_agreement_reads_nothing(self):
        result, read = self.inspect()
        self.assertEqual(read, [])
        self.assertEqual(len(result["failures"]), 2)


class McpOnlineOnlyTests(sources.SourcesBase):
    """check_files and import_cells refuse online-only files, naming the size, and reveal no hidden name."""

    def setUp(self):
        super().setUp()
        self.files_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.files_dir.cleanup)
        self.cloud = Path(self.files_dir.name) / "cloud-secret-run.ndax"
        self.cloud.write_bytes(b"x" * 3072)
        real_stat_cloud_only = cloud_files.stat_cloud_only
        cloud_size = self.cloud.stat().st_size

        def stat_cloud_only(value):
            # The fake placeholder is the one file of that size in the folder.
            return getattr(value, "st_size", None) == cloud_size or real_stat_cloud_only(value)

        patcher = mock.patch.object(cloud_files, "stat_cloud_only", side_effect=stat_cloud_only)
        patcher.start()
        self.addCleanup(patcher.stop)
        unread = mock.patch.object(parsing, "capture_source_fingerprint", side_effect=AssertionError("downloaded"))
        unread.start()
        self.addCleanup(unread.stop)

    def test_check_files_reports_it_not_read_with_its_size_and_the_advice(self):
        result = sources.structured(sources.call(self.db, "check_files", paths=[str(self.cloud)]))
        row = result["files"][0]
        self.assertTrue(row["failed"])
        self.assertEqual(row["reason_kind"], "online_only")
        self.assertIn("3 KB", row["reason"])
        self.assertEqual(result["online_only"], 1)
        self.assertIn("Download without asking", result["online_only_note"])
        self.assertIn("download", result["online_only_note"])

    def test_import_cells_is_refused_before_the_scientist_is_asked(self):
        from app.services import mcp_connector

        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        accepted = mock.patch.object(files_router, "_accept_imported_cells", side_effect=AssertionError("imported"))
        with accepted:
            result, asked = sources.ask(self.db, "import_cells", cells=[{"name": "Cloud", "files": [str(self.cloud)]}])
        text = sources.error_text(result)
        self.assertEqual(asked.asked, [])
        self.assertIn("online only", text)
        self.assertIn("3 KB", text)
        self.assertIn("Download without asking", text)

    def test_hidden_names_are_not_revealed(self):
        self.share(hide_names=True)
        label = f"File {mcp_file_inspect.make_ref(str(self.cloud))[2:14]}.ndax"
        checked = sources.structured(sources.call(self.db, "check_files", paths=[str(self.cloud)]))
        imported = sources.call(self.db, "import_cells", cells=[{"name": "Cloud", "files": [str(self.cloud)]}])
        for text in (sources.dump(checked), sources.error_text(imported)):
            self.assertNotIn("secret", text)
            self.assertNotIn(self.files_dir.name.replace("\\", "\\\\"), text)
            self.assertNotIn(self.files_dir.name, text)
        self.assertEqual(checked["files"][0]["filename"], label)
        self.assertIn(label, sources.error_text(imported))

    def test_download_without_asking_lets_the_ai_read_it(self):
        with mock.patch.object(cloud_files, "auto_download_enabled", return_value=True), \
                mock.patch.object(files_router, "inspect_import_paths", return_value={"files": [], "failures": []}) as route:
            sources.call(self.db, "check_files", paths=[str(self.cloud)])
            sources.call(self.db, "import_cells", cells=[{"name": "Cloud", "files": [str(self.cloud)]}])
        self.assertTrue(route.called)


if __name__ == "__main__":
    unittest.main()
