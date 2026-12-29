"""Spec 139: Electrolyte Desk links. Synthetic names and paths only."""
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
from app.models import Analysis, AppSetting, Cell, SourceFile, Test, TestFile
from app.routers import desk_links as routes
from app.services import cloud_files, desk_links, import_search_index, parsing
from app.services.import_search_catalog import Catalog
from tests.db_template import copy_schema
from tests.synthetic_neware import write_ndax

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
    return {"v": 1, "source": "electrolyte-desk", "name": "ABC-LE-101 · 2026-01-02", "cells": list(cells) or [cell()], **changes}


def encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def deflated(data: bytes) -> bytes:
    stream = zlib.compressobj(9, zlib.DEFLATED, -15)
    return stream.compress(data) + stream.flush()


def link(value=None, *, plain=False, scheme="cellxplorer-alpha") -> str:
    data = json.dumps(value or document(), ensure_ascii=False).encode()
    return f"{scheme}://new-analysis?v=1&" + (f"d={encoded(data)}" if plain else f"z={encoded(deflated(data))}")


def one(**changes) -> desk_links.LinkCell:
    return desk_links.decode_link(link(document(cell(**changes)))).cells[0]


class DecodeTests(unittest.TestCase):
    def refused(self, text: str, message: str = desk_links.DAMAGED_LINK):
        with self.assertRaises(desk_links.DeskLinkError) as caught:
            desk_links.decode_link(text)
        self.assertEqual(str(caught.exception), message)

    def test_compressed_and_plain_links_read_the_same_with_accents(self):
        value = document(cell(sample="Électrolyte à 25 °C"), name="Électrolyte · 2026-01-02")
        request = desk_links.decode_link(link(value))
        self.assertEqual(request, desk_links.decode_link(link(value, plain=True, scheme="cellxplorer")))
        self.assertEqual((request.name, request.cells[0].sample), ("Électrolyte · 2026-01-02", "Électrolyte à 25 °C"))
        self.assertEqual(request.cells[0].identity, (24, 59, 7, 7, 1748))

    def test_other_versions_ask_for_a_newer_app(self):
        self.refused(link().replace("v=1", "v=2"), desk_links.NEWER_LINK)
        self.refused(link(document(v=2)), desk_links.NEWER_LINK)

    def test_damaged_links_are_refused(self):
        good = link()
        head = "cellxplorer://new-analysis?v=1&"
        for text in (
            good[:-9], good + "!", good + "&d=e30", good + "&z=e30", good.replace("v=1&", ""), head, head + "z=",
            head + "z=A", head + f"d={encoded(b'not json')}", head + f"d={encoded(b'[' * 50_000)}"[:32_000],
            head + f"d={encoded(bytes([0xff, 0xfe]))}", head + f"z={encoded(deflated(b'{}') + b'tail')}",
            head + "z=" + "A" * desk_links.MAX_LINK_CHARS,
        ):
            with self.subTest(text=text[:60]):
                self.refused(text)

    def test_a_small_link_cannot_expand_without_limit(self):
        # Several MB of spaces compress to a few kB: refused while decompressing.
        self.refused(f"cellxplorer://new-analysis?v=1&z={encoded(deflated(b' ' * 4 * desk_links.MAX_JSON_BYTES))}")

    def test_only_new_analysis_links_are_read(self):
        for text in ("https://new-analysis?v=1&d=e30", "cellxplorer://import-analysis?v=1&d=e30", "cellxplorer://new-analysis/x?v=1&d=e30"):
            self.refused(text, "This is not a link to a new analysis.")

    def test_every_field_is_checked(self):
        cycler = cell()["cycler"]
        for value in (
            document(cell(sample=5)), document(cell(formulation="x" * 101)), document(cell(file=None)), document(cell(path=None)),
            document(cell(rel=3)), document(cell(cycler=None)), document(cell(cycler={**cycler, "test": "1748"})),
            document(cell(cycler={**cycler, "unit": -1})), document(cell(cycler={**cycler, "unit": True})),
            document("text"), document(name=None), document(name="n" * 201), document(source="elsewhere"), document(cells={}), [1],
        ):
            with self.subTest(value=str(value)[:80]):
                with self.assertRaises(desk_links.DeskLinkError):
                    desk_links.decode_link(link(value))
        self.refused(link(document(cells=[])), "This link has no cells.")
        self.refused(link(document(*[cell()] * 201)), "This link has 201 cells. A link can open at most 200.")

    def test_shown_texts_lose_invisible_characters(self):
        self.assertEqual(one(sample="a\u202eb\x07 c\n d").sample, "ab c d")


class PathTests(unittest.TestCase):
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

    def test_separators_and_the_desks_own_path(self):
        found = one(rel=REL.replace("/", "\\"))
        self.assertEqual(found.rel, tuple(REL.split("/")))
        self.assertEqual(found.tails[0], ("ABC-LE", "2026", "10101", FILE))
        self.assertEqual(found.tails[-1], (FILE,))
        # Names above an unsafe one are never used.
        self.assertEqual(one(rel=None, path=f"/a/../b/{FILE}").tails, (("b", FILE), (FILE,)))

    def test_joining_uses_a_repeated_folder_name_once(self):
        root = os.path.abspath(os.sep + "share")
        parts = ("ABC", "2026", FILE)
        self.assertEqual(desk_links.join_inside(root, parts), [os.path.join(root, *parts)])
        deep = os.path.join(root, "abc", "2026")
        self.assertEqual(desk_links.join_inside(deep, parts), [os.path.join(deep, FILE), os.path.join(deep, *parts)])


class LibraryCase(unittest.TestCase):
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
        for model in (TestFile, Test, Cell, SourceFile, Analysis, AppSetting):
            self.db.query(model).delete()
        self.db.commit()
        self.db.close()

    def add(self, name: str, path: str, identity=None, archived=False) -> int:
        meta = dict(zip(desk_links._IDENTITY_FIELDS, map(str, identity))) if identity else None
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

    def match(self, **changes) -> desk_links.CellResult:
        return desk_links.match_library(self.db, (one(**changes),))[0]


SAME_TEST = (24, 59, 7, 7, 1748)
OTHER_TEST = (24, 59, 7, 7, 1749)


class LibraryMatchTests(LibraryCase):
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
        with mock.patch.object(desk_links, "_look", side_effect=AssertionError("touched the disk")):
            results = desk_links.match_library(self.db, (one(rel=f"../{FILE}"),))
            desk_links.locate_files(self.db, results, NO_SEARCH)
        self.assertEqual((results[0].status, results[0].reason), ("not_found", desk_links.UNSAFE_PATH))


class LocateTests(LibraryCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "share"
        self.root.mkdir()
        desk_links.set_desk_folder(self.db, str(self.root))

    def put(self, rel: str, content=b"x") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def locate(self, *changes, config=NO_SEARCH):
        cells = tuple(one(**change) for change in (changes or ({},)))
        results = desk_links.match_library(self.db, cells)
        silent = desk_links.locate_files(self.db, results, config)
        desk_links.name_new_cells(self.db, results)
        return results, silent

    def test_a_file_below_the_folder_will_be_imported_and_nothing_is_read(self):
        path = self.put(REL)
        with mock.patch.object(desk_links, "_header_identity", side_effect=AssertionError("read")):
            (found, missing), silent = self.locate({}, {"file": "other.ndax", "rel": "ABC-LE/other.ndax"})
        self.assertEqual((found.status, Path(found.path), found.size, found.new_cell_name), ("will_import", path, 1, path.stem))
        self.assertEqual((missing.status, missing.reason, silent), ("not_found", "Not in the folders CellXplorer knows.", []))

    def test_a_search_location_below_the_shares_top_works(self):
        desk_links.set_desk_folder(self.db, "")
        path = self.put(REL)
        config = {"roots": [{"id": "r", "path": str(self.root / "ABC-LE"), "enabled": True}]}
        with mock.patch.object(desk_links, "indexed_paths", return_value={}):
            (found,), _ = self.locate(config=config)
        self.assertEqual(Path(found.path), path)

    def test_without_rel_the_name_counts_only_with_the_same_test(self):
        path = self.put(f"10101/{FILE}")
        for recorded, status in ((SAME_TEST, "will_import"), (OTHER_TEST, "not_found"), (None, "not_found")):
            with mock.patch.object(desk_links, "_header_identity", return_value=recorded):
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
        with mock.patch.object(desk_links, "_header_identity", return_value=SAME_TEST):
            (found,), _ = self.locate({"rel": None})
        self.assertEqual((found.status, found.path), ("ambiguous", None))

    def test_online_only_files_are_named_with_their_size_and_never_read(self):
        self.put(REL, b"12345")
        read = mock.patch.object(desk_links, "_header_identity", side_effect=AssertionError("read"))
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
        with mock.patch.object(desk_links, "_is_folder", side_effect=lambda path: hold.wait(5)) as asked, \
                mock.patch.object(desk_links, "FOLDER_ANSWER_SECONDS", 0.01):
            for _ in range(2):
                (found,), silent = self.locate()
                self.assertEqual([folder.path for folder in silent], [str(self.root)])
                self.assertIn("did not answer", found.reason)
        self.assertEqual(asked.call_count, 1)  # the second try shares the question still being asked

    def test_without_a_folder_the_reason_says_so(self):
        desk_links.set_desk_folder(self.db, None)
        self.assertEqual(self.locate()[0][0].reason, "There is no folder to look in yet.")

    def test_a_new_cell_gets_a_free_name(self):
        self.put(REL)
        self.add(Path(FILE).stem, "X:/unrelated/file.ndax")
        self.assertEqual(self.locate()[0][0].new_cell_name, f"{Path(FILE).stem} (2)")

    def test_the_folder_setting_needs_a_full_path(self):
        for value in ("share", "..\\x", "x" * 2000):
            with self.assertRaises(desk_links.DeskLinkError):
                desk_links.set_desk_folder(self.db, value)
        self.assertEqual(desk_links.desk_folder(self.db), str(self.root))


class RouteTests(LibraryCase):
    def test_reading_reports_the_library_and_changes_nothing(self):
        owner = self.add("C1", f"X:/{REL}")
        with mock.patch.object(desk_links, "_look", side_effect=AssertionError("touched the disk")):
            answer = routes.read_link(routes.LinkRequest(link=link(document(cell(), cell(file="n.ndax", rel="a/n.ndax")))), self.db)
        self.assertEqual([row["status"] for row in answer["cells"]], ["in_library", "searching"])
        self.assertEqual((answer["cells"][0]["cell_id"], answer["name"]), (owner, "ABC-LE-101 · 2026-01-02"))
        self.assertEqual((self.db.query(Cell).count(), self.db.query(Analysis).count()), (1, 0))

    def test_a_bad_link_is_a_clear_400(self):
        with self.assertRaises(HTTPException) as caught:
            routes.read_link(routes.LinkRequest(link="cellxplorer://new-analysis?v=9&z=AA"), self.db)
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (400, desk_links.NEWER_LINK))

    def test_the_name_check_follows_analysis_names(self):
        self.db.add(Analysis(title="Taken", spec={}))
        self.db.commit()
        for title, available in ((" taken ", False), ("Free", True)):
            self.assertEqual(routes.check_name(routes.NameCheck(title=title), self.db), {"available": available})


if __name__ == "__main__":
    unittest.main()
