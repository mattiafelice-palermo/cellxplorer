"""Spec 131 E: nothing downloads an online-only (OneDrive/SharePoint) file without the user's say.

The Windows placeholder attributes are faked through ``cloud_files.stat_cloud_only``; nothing
touches OneDrive. The MCP tests run on the disposable library of the MCP source-tool tests.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import ActivityEvent, Analysis, AppSetting, Cell, SourceFile, Test, TestFile
from app.routers import analysis_links as routes
from app.routers import files as files_router
from app.routers import plugins as plugin_routes
from app.routers import settings as settings_router
from app.services import analysis_links, cloud_files, import_inspection, import_search_index, mcp_file_inspect, parsing, plugins
from app.services.import_search_catalog import Catalog
from tests import test_mcp_sources_imports as sources
from tests.db_template import copy_schema  # noqa: E402
from tests.synthetic_neware import write_ndax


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


# Spec 139: plugins and new-analysis links. Synthetic names and paths only. A link comes from another
# program, so like the cases above nothing may be read, imported or downloaded without the user.
FILE = "XY_ABC-LE_10101_01.ndax"
REL = f"ABC-LE/2026/10101/{FILE}"
NO_SEARCH = {"roots": []}


def cell(**changes) -> dict:
    return {
        "path": f"/mnt/share/{REL}", "rel": REL, "file": FILE, "sample": "XY sample",
        "formulation": "ABC-LE-101", "batch": "01", "started": "2026-01-02 16:45:00",
        "cycler": {"server": "PC-A", "devType": 24, "devID": 59, "unit": 7, "channel": 7, "test": 1748},
        **changes,
    }


def document(*cells, **changes) -> dict:
    return {"v": 1, "source": "lab-monitor", "name": "ABC-LE-101 · 2026-01-02", "cells": list(cells) or [cell()], **changes}


def encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def deflated(data: bytes) -> bytes:
    stream = zlib.compressobj(9, zlib.DEFLATED, -15)
    return stream.compress(data) + stream.flush()


def link(value=None, *, plain=False, scheme="cellxplorer-alpha") -> str:
    data = json.dumps(value or document(), ensure_ascii=False).encode()
    return f"{scheme}://new-analysis?v=1&" + (f"d={encoded(data)}" if plain else f"z={encoded(deflated(data))}")


def one(**changes) -> analysis_links.LinkCell:
    return analysis_links.decode_link(link(document(cell(**changes)))).cells[0]


class LinkDecodeTests(unittest.TestCase):
    def refused(self, text: str, message: str = analysis_links.DAMAGED_LINK):
        with self.assertRaises(analysis_links.AnalysisLinkError) as caught:
            analysis_links.decode_link(text)
        self.assertEqual(str(caught.exception), message)

    def test_compressed_and_plain_links_read_the_same_with_accents(self):
        value = document(cell(sample="Électrolyte à 25 °C"), name="Électrolyte · 2026-01-02")
        request = analysis_links.decode_link(link(value))
        self.assertEqual(request, analysis_links.decode_link(link(value, plain=True, scheme="cellxplorer")))
        self.assertEqual((request.name, request.cells[0].sample), ("Électrolyte · 2026-01-02", "Électrolyte à 25 °C"))
        self.assertEqual(request.cells[0].identity, (24, 59, 7, 7, 1748))

    def test_other_versions_ask_for_a_newer_app(self):
        self.refused(link().replace("v=1", "v=2"), analysis_links.NEWER_LINK)
        self.refused(link(document(v=2)), analysis_links.NEWER_LINK)

    def test_damaged_links_are_refused(self):
        good = link()
        head = "cellxplorer://new-analysis?v=1&"
        for text in (
            good[:-9], good + "!", good + "&d=e30", good + "&z=e30", good.replace("v=1&", ""), head, head + "z=",
            head + "z=A", head + f"d={encoded(b'not json')}", head + f"d={encoded(b'[' * 50_000)}"[:32_000],
            head + f"d={encoded(bytes([0xff, 0xfe]))}", head + f"z={encoded(deflated(b'{}') + b'tail')}",
            head + "z=" + "A" * analysis_links.MAX_LINK_CHARS,
        ):
            with self.subTest(text=text[:60]):
                self.refused(text)

    def test_a_small_link_cannot_expand_without_limit(self):
        # Several MB of spaces compress to a few kB: refused while decompressing.
        self.refused(f"cellxplorer://new-analysis?v=1&z={encoded(deflated(b' ' * 4 * analysis_links.MAX_JSON_BYTES))}")

    def test_only_new_analysis_links_are_read(self):
        for text in ("https://new-analysis?v=1&d=e30", "cellxplorer://import-analysis?v=1&d=e30", "cellxplorer://new-analysis/x?v=1&d=e30"):
            self.refused(text, "This is not a link to a new analysis.")

    def test_every_field_is_checked(self):
        cycler = cell()["cycler"]
        for value in (
            document(cell(sample=5)), document(cell(formulation="x" * 101)), document(cell(file=None)), document(cell(path=None)),
            document(cell(rel=3)), document(cell(cycler=None)), document(cell(cycler={**cycler, "test": "1748"})),
            document(cell(cycler={**cycler, "unit": -1})), document(cell(cycler={**cycler, "unit": True})),
            document("text"), document(name=None), document(name="n" * 201), document(source="Not an id"), document(cells={}), [1],
        ):
            with self.subTest(value=str(value)[:80]):
                with self.assertRaises(analysis_links.AnalysisLinkError):
                    analysis_links.decode_link(link(value))
        self.refused(link(document(cells=[])), "This link has no cells.")
        self.refused(link(document(*[cell()] * 201)), "This link has 201 cells. A link can open at most 200.")

    def test_shown_texts_lose_invisible_characters(self):
        self.assertEqual(one(sample="a\u202eb\x07 c\n d").sample, "ab c d")


class LinkPathTests(unittest.TestCase):
    def test_a_path_that_could_leave_its_folder_is_unsafe(self):
        for rel in (
            f"../{FILE}", f"a/../../{FILE}", f"a\\..\\{FILE}", f"/etc/{FILE}", f"\\\\server\\share\\{FILE}", f"C:/{FILE}",
            f"C:{FILE}", f"a/.. /{FILE}", f"a/.../{FILE}", f"a//{FILE}", f"a/./{FILE}", f"NUL/{FILE}", f"a/com1.x/{FILE}",
            f"a/b:stream/{FILE}", f"a\x00/{FILE}", "a/other.ndax", "", "a/" * 40 + FILE,
        ):
            with self.subTest(rel=rel):
                found = one(rel=rel)
                self.assertTrue(found.unsafe)
                self.assertEqual((found.rel, found.tails), (None, ()))
        for file in ("..", "a/b.ndax", "a.exe", "CON.ndax", "a.ndax ", "a.ndax:x"):
            with self.subTest(file=file):
                self.assertTrue(one(file=file, rel=None, path=f"/x/{file}").unsafe)

    def test_separators_and_the_senders_own_path(self):
        found = one(rel=REL.replace("/", "\\"))
        self.assertEqual(found.rel, tuple(REL.split("/")))
        self.assertEqual(found.tails[0], ("ABC-LE", "2026", "10101", FILE))
        self.assertEqual(found.tails[-1], (FILE,))
        # Names above an unsafe one are never used.
        self.assertEqual(one(rel=None, path=f"/a/../b/{FILE}").tails, (("b", FILE), (FILE,)))

    def test_joining_uses_a_repeated_folder_name_once(self):
        root = os.path.abspath(os.sep + "share")
        parts = ("ABC", "2026", FILE)
        self.assertEqual(analysis_links.join_inside(root, parts), [os.path.join(root, *parts)])
        deep = os.path.join(root, "abc", "2026")
        self.assertEqual(analysis_links.join_inside(deep, parts), [os.path.join(deep, FILE), os.path.join(deep, *parts)])


class LinkLibraryCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        cls.addClassCleanup(cls.engine.dispose)
        copy_schema(cls.engine, Base.metadata)
        cls.sessions = sessionmaker(bind=cls.engine, autoflush=False, expire_on_commit=False)

    def setUp(self):
        # One empty database per class; every test leaves it empty again.
        self.db = self.sessions()
        self.addCleanup(self._empty)

    def _empty(self):
        self.db.rollback()
        for model in (TestFile, Test, Cell, SourceFile, Analysis, AppSetting, ActivityEvent):
            self.db.query(model).delete()
        self.db.commit()
        self.db.close()

    def add(self, name: str, path: str, identity=None, archived=False) -> int:
        meta = dict(zip(analysis_links._IDENTITY_FIELDS, map(str, identity))) if identity else None
        source = SourceFile(hash=name + path, path=path, filename=path.replace("/", "\\").split("\\")[-1], size=1, ext="ndax", header_meta=meta)
        owner = Cell(name=name, archived=archived)
        self.db.add_all([source, owner])
        self.db.flush()
        chain = Test(cell_id=owner.id, name="T")
        self.db.add(chain)
        self.db.flush()
        self.db.add(TestFile(test_id=chain.id, file_id=source.id, position=0))
        self.db.commit()
        return owner.id

    def match(self, **changes) -> analysis_links.CellResult:
        return analysis_links.match_library(self.db, (one(**changes),))[0]


SAME_TEST = (24, 59, 7, 7, 1748)
OTHER_TEST = (24, 59, 7, 7, 1749)


class LinkLibraryMatchTests(LinkLibraryCase):
    def test_a_path_suffix_matches_in_any_case_and_separator(self):
        owner = self.add("C1", f"X:\\Lab\\{REL}".replace("/", "\\").upper())
        found = self.match()
        self.assertEqual((found.status, found.cell_id, found.cell_name), ("in_library", owner, "C1"))

    def test_only_whole_folder_names_match(self):
        self.add("C1", f"X:/Lab/zz{REL}")
        self.assertEqual(self.match().status, "searching")

    def test_the_same_name_matches_by_test(self):
        self.add("C1", f"X:/elsewhere/{FILE}", OTHER_TEST)
        self.assertEqual(self.match().status, "searching")
        owner = self.add("C2", f"X:/copy/{FILE}", SAME_TEST)
        for changes in ({}, {"rel": None}):
            self.assertEqual(self.match(**changes).cell_id, owner)

    def test_several_cells_are_narrowed_by_test_or_shown(self):
        self.add("C1", f"X:/{REL}")
        second = self.add("C2", f"Y:/{REL}", SAME_TEST)
        self.assertEqual(self.match().cell_id, second)
        self.add("C3", f"Z:/{REL}", SAME_TEST)
        found = self.match()
        self.assertEqual((found.status, found.cell_id), ("ambiguous", None))
        self.assertIn("“C2”, “C3”", found.reason)

    def test_another_test_at_the_path_and_archived_cells_are_not_used(self):
        self.add("C1", f"X:/{REL}", OTHER_TEST)
        found = self.match()
        self.assertEqual(found.status, "not_found")
        self.assertIn("records another test", found.reason)
        self.add("C2", f"X:/old/{FILE}", SAME_TEST, archived=True)
        self.assertIn("archived", self.match().reason)

    def test_an_unsafe_path_is_listed_and_never_looked_for(self):
        with mock.patch.object(analysis_links, "_look", side_effect=AssertionError("touched the disk")):
            results = analysis_links.match_library(self.db, (one(rel=f"../{FILE}"),))
            analysis_links.locate_files(self.db, results, NO_SEARCH)
        self.assertEqual((results[0].status, results[0].reason), ("not_found", analysis_links.UNSAFE_PATH))


class LinkLocateTests(LinkLibraryCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "share"
        self.root.mkdir()
        self.folders = [str(self.root)]

    def put(self, rel: str, content=b"x") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def locate(self, *changes, config=NO_SEARCH):
        cells = tuple(one(**change) for change in (changes or ({},)))
        results = analysis_links.match_library(self.db, cells)
        silent = analysis_links.locate_files(self.db, results, config, self.folders)
        analysis_links.name_new_cells(self.db, results)
        return results, silent

    def test_a_file_below_the_folder_will_be_imported_and_nothing_is_read(self):
        path = self.put(REL)
        with mock.patch.object(analysis_links, "_header_identity", side_effect=AssertionError("read")):
            (found, missing), silent = self.locate({}, {"file": "other.ndax", "rel": "ABC-LE/other.ndax"})
        self.assertEqual((found.status, Path(found.path), found.size, found.new_cell_name), ("will_import", path, 1, path.stem))
        self.assertEqual((missing.status, missing.reason, silent), ("not_found", "Not in the folders CellXplorer knows.", []))

    def test_a_search_location_below_the_shares_top_works(self):
        self.folders = []
        path = self.put(REL)
        config = {"roots": [{"id": "r", "path": str(self.root / "ABC-LE"), "enabled": True}]}
        with mock.patch.object(analysis_links, "indexed_paths", return_value={}):
            (found,), _ = self.locate(config=config)
        self.assertEqual(Path(found.path), path)

    def test_without_rel_the_name_counts_only_with_the_same_test(self):
        path = self.put(f"10101/{FILE}")
        for recorded, status in ((SAME_TEST, "will_import"), (OTHER_TEST, "not_found"), (None, "not_found")):
            with mock.patch.object(analysis_links, "_header_identity", return_value=recorded):
                (found,), _ = self.locate({"rel": None})
            self.assertEqual(found.status, status)
            self.assertEqual(found.path, str(path) if status == "will_import" else None)

    def test_the_search_catalog_finds_a_name_and_the_header_confirms_the_test(self):
        path = write_ndax(self.root / "deep" / "er" / FILE, rows=[])
        config = {"roots": [{"id": "r", "path": str(self.root), "enabled": True}]}
        catalog = Catalog(self.root.parent / "catalog.sqlite3")
        with catalog.connect() as rows:
            for name in (path, self.root / "gone" / FILE):
                rows.execute("INSERT INTO entries(canonical,path,name,name_fold,extension,size,mtime_ns,modified_at,"
                             "recognition,metadata_state,supplier,search_text) VALUES(?,?,?,?,'.ndax',1,1,'','supported','ready','','')",
                             (str(name).casefold(), str(name), name.name, name.name.casefold()))
                rows.execute("INSERT INTO memberships VALUES('r',?,'g')", (str(name).casefold(),))
        cycler = {"server": "PC-A", "devType": 24, "devID": 1, "unit": 1, "channel": 1, "test": 1}
        with mock.patch.object(import_search_index, "get_indexer", return_value=mock.Mock(catalog=catalog)):
            (found, other), _ = self.locate({"rel": None, "cycler": cycler}, {"rel": None}, config=config)
        self.assertEqual((found.status, found.path), ("will_import", str(path)))
        self.assertIn("records another test", other.reason)

    def test_two_files_of_one_name_and_test_are_ambiguous(self):
        self.put(f"10101/{FILE}")
        self.put(FILE, b"longer")
        with mock.patch.object(analysis_links, "_header_identity", return_value=SAME_TEST):
            (found,), _ = self.locate({"rel": None})
        self.assertEqual((found.status, found.path), ("ambiguous", None))

    def test_online_only_files_are_named_with_their_size_and_never_read(self):
        self.put(REL, b"12345")
        read = mock.patch.object(analysis_links, "_header_identity", side_effect=AssertionError("read"))
        with mock.patch.object(cloud_files, "stat_cloud_only", return_value=True), read:
            (found, by_name), _ = self.locate({}, {"rel": None, "path": f"/x/10101/{FILE}"})
            self.assertEqual((found.status, found.size), ("online_only", 5))
            self.assertEqual(by_name.status, "not_found")
            cloud_files.set_auto_download(self.db, True)
            self.db.commit()
            self.assertEqual(self.locate()[0][0].status, "will_import")

    def test_a_folder_that_does_not_answer_is_named_within_the_deadline(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        with mock.patch.object(analysis_links, "_is_folder", side_effect=lambda path: hold.wait(5)) as asked, \
                mock.patch.object(analysis_links, "FOLDER_ANSWER_SECONDS", 0.01):
            for _ in range(2):
                (found,), silent = self.locate()
                self.assertEqual([folder.path for folder in silent], [str(self.root)])
                self.assertIn("did not answer", found.reason)
        self.assertEqual(asked.call_count, 1)  # the second try shares the question still being asked

    def test_without_a_folder_the_reason_says_so(self):
        self.folders = []
        self.assertEqual(self.locate()[0][0].reason, "There is no folder to look in yet.")

    def test_a_new_cell_gets_a_free_name(self):
        self.put(REL)
        self.add(Path(FILE).stem, "X:/unrelated/file.ndax")
        self.assertEqual(self.locate()[0][0].new_cell_name, f"{Path(FILE).stem} (2)")


PLUGIN = {"cellxplorer_plugin": 1, "id": "lab-monitor", "name": "Lab monitor",
          "new_analysis_links": {"folders": ["\\\\server.test\\share\\cells"]}}


class PluginFileTests(unittest.TestCase):
    def test_a_plugin_file_is_read_and_stays_the_same_when_stored(self):
        value = {**PLUGIN, "description": "Opens\u202e cells"}
        plugin = plugins.read_plugin_file("\ufeff" + json.dumps(value))
        self.assertEqual((plugin.id, plugin.name, plugin.description), ("lab-monitor", "Lab monitor", "Opens cells"))
        self.assertEqual(plugin.folders, ("\\\\server.test\\share\\cells",))
        self.assertEqual(plugins.parse_plugin(plugin.as_file()), plugin)

    def test_anything_else_is_refused(self):
        for text in ("", "not json", "[]", "{}", "[" * 60_000, json.dumps({**PLUGIN, "cellxplorer_plugin": True})):
            with self.subTest(text=text[:20]), self.assertRaisesRegex(plugins.PluginError, "not a CellXplorer plugin"):
                plugins.read_plugin_file(text)
        with self.assertRaisesRegex(plugins.PluginError, "newer CellXplorer"):
            plugins.parse_plugin({**PLUGIN, "cellxplorer_plugin": 2})
        for change in ({"id": "Lab Monitor"}, {"id": "a" * 65}, {"id": None}, {"name": " "}, {"name": "n" * 61}, {"description": 5},
                       {"command": "x"}, {"new_analysis_links": None}, {"new_analysis_links": {"folders": "C:/x"}},
                       {"new_analysis_links": {"folders": ["C:/x"] * 9}}, {"new_analysis_links": {"folders": [], "run": "x"}}):
            with self.subTest(change=str(change)[:60]), self.assertRaises(plugins.PluginError):
                plugins.parse_plugin({**PLUGIN, **change})

    def test_a_folder_needs_a_drive_or_a_network_address(self):
        def folder(path):
            return plugins.parse_plugin({**PLUGIN, "new_analysis_links": {"folders": [path]}}).folders[0]

        for given, used in (("X:/data/cells/", "X:\\data\\cells"), ("//server/share", "\\\\server\\share"),
                            ("\\\\192.0.2.4\\share\\a) b", "\\\\192.0.2.4\\share\\a) b")):
            self.assertEqual(folder(given).rstrip("\\"), used)
        for path in ("cells", "..\\cells", "X:cells", "\\cells", "\\\\server", "\\\\?\\X:\\cells", "\\\\.\\pipe\\x",
                     "\\\\server@80\\share", "https://server.test/share", "X:\\" + "x" * 1100, "X:\\a\u202eb", 5):
            with self.subTest(path=str(path)[:30]), self.assertRaises(plugins.PluginError):
                folder(path)


class LinkRouteTests(LinkLibraryCase):
    def setUp(self):
        super().setUp()
        self.file = plugin_routes.PluginFile(text=json.dumps(PLUGIN))

    def test_a_plugin_is_confirmed_installed_replaced_and_removed(self):
        self.assertEqual(plugin_routes.check_plugin(self.file, self.db)["replaces"], False)
        self.assertEqual(plugin_routes.list_plugins(self.db), [])
        plugin_routes.install_plugin(self.file, self.db)
        renamed = plugin_routes.PluginFile(text=json.dumps({**PLUGIN, "name": "Lab monitor 2"}))
        self.assertEqual(plugin_routes.check_plugin(renamed, self.db)["replaces"], True)
        plugin_routes.install_plugin(renamed, self.db)
        self.assertEqual([plugin["name"] for plugin in plugin_routes.list_plugins(self.db)], ["Lab monitor 2"])
        plugin_routes.remove_plugin("lab-monitor", self.db)
        self.assertEqual(plugin_routes.list_plugins(self.db), [])
        # The activity log names the plugin, never its folders.
        self.assertNotIn("server.test", str([(row.message, row.details) for row in self.db.query(ActivityEvent)]))
        with self.assertRaises(HTTPException):
            plugin_routes.remove_plugin("lab-monitor", self.db)

    def test_a_link_without_its_plugin_is_refused_before_anything_is_looked_up(self):
        with mock.patch.object(analysis_links, "match_library", side_effect=AssertionError("looked up")):
            for route in (routes.read_link, routes.locate_link_files):
                with self.assertRaises(HTTPException) as caught:
                    route(routes.LinkRequest(link=link()), self.db)
                self.assertEqual(caught.exception.status_code, 409)
                self.assertIn("lab-monitor", caught.exception.detail)

    def test_locating_uses_the_folders_of_the_links_own_plugin(self):
        plugin_routes.install_plugin(self.file, self.db)
        with mock.patch.object(routes, "load_config", return_value=NO_SEARCH), \
                mock.patch.object(analysis_links, "locate_files", return_value=[]) as locate:
            routes.locate_link_files(routes.LinkRequest(link=link()), self.db)
        self.assertEqual(locate.call_args.args[3], ("\\\\server.test\\share\\cells",))

    def test_reading_reports_the_library_and_changes_nothing(self):
        owner = self.add("C1", f"X:/{REL}")
        plugin_routes.install_plugin(self.file, self.db)
        with mock.patch.object(analysis_links, "_look", side_effect=AssertionError("touched the disk")):
            answer = routes.read_link(routes.LinkRequest(link=link(document(cell(), cell(file="n.ndax", rel="a/n.ndax")))), self.db)
        self.assertEqual([row["status"] for row in answer["cells"]], ["in_library", "searching"])
        self.assertEqual((answer["cells"][0]["cell_id"], answer["name"], answer["plugin"]), (owner, "ABC-LE-101 · 2026-01-02", "Lab monitor"))
        self.assertEqual((self.db.query(Cell).count(), self.db.query(Analysis).count()), (1, 0))

    def test_a_bad_link_is_a_clear_400(self):
        with self.assertRaises(HTTPException) as caught:
            routes.read_link(routes.LinkRequest(link="cellxplorer://new-analysis?v=9&z=AA"), self.db)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (400, analysis_links.NEWER_LINK))

    def test_the_name_check_follows_analysis_names(self):
        self.db.add(Analysis(title="Taken", spec={}))
        self.db.commit()
        for title, available in ((" taken ", False), ("Free", True)):
            self.assertEqual(routes.check_name(routes.NameCheck(title=title), self.db), {"available": available})


if __name__ == "__main__":
    unittest.main()
