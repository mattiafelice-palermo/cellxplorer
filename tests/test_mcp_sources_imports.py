"""MCP source files, imports, continuations and the file index (Spec 126.17).

Every test runs on disposable data: an in-memory library, caches under the test data folder and a
throw-away search catalog. Nothing here touches a real library, a real AI client configuration or
a running CellXplorer.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import (
    ActivityEvent,
    Analysis,
    Cell,
    CellMetadata,
    Folder,
    FolderCell,
    ReplicateGroup,
    ReplicateGroupCell,
    SourceFile,
    Test,
    TestFile,
)
from app.routers import files as files_router
from app.routers import import_search as import_search_router
from app.services import (
    background_jobs,
    cache,
    cell_merge,
    import_search_index,
    mcp_access,
    mcp_approvals,
    mcp_connector,
    mcp_file_inspect,
    mcp_import_tools,
    mcp_tools,
    parsing,
)
from tests import cache_assets  # noqa: E402
from app.services.filesystem_cleanup import remove_tree
from app.services.import_search_catalog import Catalog
from tests import test_mcp_tasks as tasks_base
from tests.mcp_client_answer import ClientAnswers, client_call
from tests.test_analysis_engine import analysis_protocol_header, synth_raw
from tests.test_import_search import config as index_config
from tests.test_import_search import fact as index_fact

structured = tasks_base.structured
REAL_ACCEPT = files_router._accept_imported_cells  # before any test patches it
HASH_A = "d1" * 32
HASH_B = "e2" * 32
HASH_C = "f3" * 32
BARCODE = "BARCODE-SECRET-77"
REMARK = "REMARK-SECRET-77"
DEVICE = "DEVICE-SECRET-77"


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments)


def call_asking(db, tool, /, **arguments):
    """A call that must ask (it carries accepted findings): the scientist allows it once in the client's question."""
    with ClientAnswers("once"):
        return client_call(db, tool, arguments)


class Asked(ClientAnswers):
    """``ClientAnswers`` that also keeps each question's stored approval (its server-side ``details``)."""

    def __init__(self, answer=None):
        super().__init__(answer)
        self.approvals = []

    def _next(self, event):
        self.approvals.append(mcp_approvals._approvals[event["approval_id"]])
        return super()._next(event)


def ask(db, tool, answer=None, /, **arguments):
    """The call from a client that asks; the scientist answers ``answer`` (None: leaves it open). ``(result, asked)``."""
    with mock.patch("app.services.mcp_approvals.WAIT_SECONDS", 0.01), Asked(answer) as asked:
        result = client_call(db, tool, arguments)
    return result, asked


def unanswered(result):
    """The question was asked in the client and left open: withdrawn, nothing ran (Spec 126.20)."""
    assert result["isError"], result
    data = result["structuredContent"]
    assert (data["state"], data["client_question"], data["withdrawn"]) == ("unanswered", "timeout", True), data
    return data


def error_text(result):
    assert result["isError"], result
    return result["content"][0]["text"]


def dump(value):
    return json.dumps(value, default=str)


class SourcesBase(tasks_base.TasksBase):
    """The standard three cells plus A (10 cycles) and B (6 cycles, a day later) built for continuation tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        later = synth_raw(6, 2.0, 0.005)
        later["timestamp"] = later["timestamp"] + pd.Timedelta(days=1)
        cls.EXTRA = {HASH_A: synth_raw(10, 2.0, 0.005), HASH_B: later}
        cls.FRAMES.update(cls.EXTRA)
        for source_hash in cls.EXTRA:
            directory = cache.raw_path(source_hash).parent
            if directory.exists():
                remove_tree(directory)
            cache_assets.build_synthetic(cache, source_hash, cls.FRAMES[source_hash])

    @classmethod
    def tearDownClass(cls):
        for source_hash in cls.EXTRA:
            remove_tree(cache.raw_path(source_hash).parent, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow", "change": "allow"})
        self.addCleanup(
            lambda: mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "ask", "change": "ask"})
        )
        mcp_file_inspect.reset_for_tests()
        self.addCleanup(mcp_file_inspect.reset_for_tests)

    def share(self, **fields):
        mcp_access.update_settings(self.db, **{k: v for k, v in fields.items() if k == "hide_names"},
                                   share={k: v for k, v in fields.items() if k != "hide_names"} or None)
        self.db.commit()

    def make_cell(self, name, source_hash, cycles=10, nominal=2.0, path=None, folder=None):
        cell = Cell(name=name)
        self.db.add(cell)
        self.db.flush()
        source = SourceFile(
            hash=source_hash,
            path=path or f"C:\\Data\\{name}.ndax",
            filename=f"{name}.ndax",
            size=123,
            ext="ndax",
            observed_size=123,
            observed_mtime_ns=1_767_225_600_000_000_000,
            parse_status="parsed",
            parser_version=parsing.PARSER_VERSION,
            header_meta=analysis_protocol_header(),
            nominal_capacity_mah=nominal,
            row_count=10,
            cycle_count=cycles,
            barcode=BARCODE,
            remarks=REMARK,
            device_info=DEVICE,
        )
        self.db.add(source)
        self.db.flush()
        test = Test(cell_id=cell.id, name="t")
        self.db.add(test)
        self.db.flush()
        self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        if folder is not None:
            self.db.add(FolderCell(folder_id=folder.id, cell_id=cell.id))
        self.db.commit()
        return cell

    def source_of(self, cell):
        return self.db.query(SourceFile).join(TestFile, TestFile.file_id == SourceFile.id).join(
            Test, Test.id == TestFile.test_id).filter(Test.cell_id == cell.id).order_by(TestFile.position).all()


# --------------------------------------------------------------- paths and checksums


class PathsAndChecksumsTests(SourcesBase):
    def test_nothing_about_paths_or_checksums_unless_ticked(self):
        for name, args in (
            ("list_sources", {"cell_ids": [self.cells["c1"].id, self.cells["c2"].id]}),
            ("list_sources", {"all": True}),
            ("inspect_sample", {"kind": "cell", "id": self.cells["c1"].id}),
        ):
            result = call(self.db, name, **args)
            text = dump(structured(result))
            self.assertNotIn("PrivateLab", text, name)
            self.assertNotIn(self.HASHES["c1"], text, name)
            self.assertNotIn('"path"', text, name)
            self.assertNotIn('"checksum"', text, name)
            self.assert_private(structured(result))
        self.assertTrue(call(self.db, "find_samples", path_contains="x")["isError"])
        self.assertIn("File paths and checksums", error_text(call(self.db, "find_samples", path_contains="x")))

    def test_ticked_paths_and_checksums_reach_every_result_including_bulk(self):
        self.share(paths=True)
        listed = structured(call(self.db, "list_sources", cell_ids=[self.cells["c1"].id, self.cells["c2"].id]))
        self.assertEqual({r["cell_id"] for r in listed["sources"]}, {self.cells["c1"].id, self.cells["c2"].id})
        for row in listed["sources"]:
            self.assertTrue(row["path"].startswith("C:\\PrivateLab\\secret-folder\\"))
            self.assertEqual(len(row["checksum"]), 64)
        bulk = structured(call(self.db, "list_sources", all=True))
        self.assertTrue(all("path" in r and "checksum" in r for r in bulk["sources"]))
        inspected = structured(call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id))
        self.assertEqual(inspected["sources"][0]["checksum"], self.HASHES["c1"])
        self.assertIn("path", inspected["sources"][0])

    def test_barcode_remarks_and_device_info_are_never_returned(self):
        self.share(paths=True, channel=True, notes=True, user_metadata=True)
        c = self.make_cell("Barcoded", HASH_A)
        for name, args in (
            ("list_sources", {"all": True}),
            ("inspect_sample", {"kind": "cell", "id": c.id}),
            ("find_samples", {"path_contains": "Barcoded"}),
        ):
            text = dump(call(self.db, name, **args))
            for secret in (BARCODE, REMARK, DEVICE):
                self.assertNotIn(secret, text, name)

    def test_hidden_names_never_rewrite_a_shared_path(self):
        c = self.make_cell("Cell-X7", HASH_A, path="C:\\Data\\Cell-X7_run1.ndax")
        self.share(hide_names=True)
        hidden = structured(call(self.db, "list_sources", cell_ids=[c.id]))
        self.assertEqual(hidden["sources"][0]["filename"], "Source 1.ndax")
        self.assertNotIn("Cell-X7", dump(hidden))
        self.share(paths=True)
        shared = structured(call(self.db, "list_sources", cell_ids=[c.id]))
        row = shared["sources"][0]
        self.assertEqual(row["path"], "C:\\Data\\Cell-X7_run1.ndax")
        self.assertEqual(row["filename"], f"Cell {c.id}.ndax")  # the bare file name is still rewritten; the path is not
        # The text copy of the result is the same, not rewritten either.
        self.assertIn("C:\\\\Data\\\\Cell-X7_run1.ndax", call(self.db, "list_sources", cell_ids=[c.id])["content"][0]["text"])
        self.assertEqual(shared["sources"][0]["cell_name"], f"Cell {c.id}")  # the cell's own name is still hidden

    def test_find_samples_path_contains(self):
        self.make_cell("Pathy", HASH_A, path="C:\\Data\\Batch9\\pathy.ndax")
        self.share(paths=True)
        found = structured(call(self.db, "find_samples", path_contains="batch9"))
        self.assertEqual([s["name"] for s in found["samples"]], ["Pathy"])
        self.assertEqual(structured(call(self.db, "find_samples", path_contains="no-such-folder"))["samples"], [])

    def test_times_come_from_the_layout_index_and_null_when_not_prepared(self):
        ready = self.make_cell("Ready", HASH_A)
        unprepared = self.make_cell("Unprepared", "ab" * 32)
        with mock.patch("pandas.read_parquet", side_effect=AssertionError("no parquet")), \
                mock.patch("pyarrow.parquet.ParquetFile", side_effect=AssertionError("no parquet")), \
                mock.patch("pyarrow.parquet.read_table", side_effect=AssertionError("no parquet")):
            rows = {r["cell_id"]: r for r in structured(call(self.db, "list_sources", cell_ids=[ready.id, unprepared.id]))["sources"]}
        self.assertEqual(rows[ready.id]["times"], "ready")
        self.assertTrue(rows[ready.id]["first_point_at"] < rows[ready.id]["last_point_at"])
        self.assertEqual(rows[unprepared.id]["times"], "not prepared")
        self.assertIsNone(rows[unprepared.id]["first_point_at"])
        self.assertIsNone(rows[unprepared.id]["last_point_at"])
        self.assertEqual(rows[ready.id]["cycle_count"], 10)
        self.assertEqual(rows[ready.id]["modified"][:4], "2026")

    def test_list_sources_pages_and_validates(self):
        data = structured(call(self.db, "list_sources", all=True, limit=1))
        self.assertEqual((data["total"], len(data["sources"]), data["has_more"]), (2, 1, True))
        self.assertEqual(structured(call(self.db, "list_sources", all=True, limit=1, offset=1))["has_more"], False)
        self.assertTrue(call(self.db, "list_sources")["isError"])
        self.assertTrue(call(self.db, "list_sources", cell_ids=[1], all=True)["isError"])
        self.assertTrue(call(self.db, "list_sources", cell_ids=[99999])["isError"])
        self.assertTrue(call(self.db, "list_sources", all=True, limit=501)["isError"])

    def test_monitoring_field_and_the_word_active(self):
        inspected = structured(call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id))
        self.assertEqual(inspected["monitoring"]["status"], "active")
        self.assertIn("does not mean the cycler is running", inspected["monitoring"]["meaning"])
        self.cells["c1"].cycling_status = "complete"
        self.db.commit()
        done = structured(call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id))
        self.assertEqual(done["monitoring"]["status"], "complete")
        for tool in ("inspect_sample", "find_samples", "list_sources"):
            self.assertTrue(mcp_tools._TOOLS[tool].description)
        self.assertIn("does not mean the cycler is running", mcp_tools._TOOLS["inspect_sample"].description)

    def test_the_settings_know_the_new_field(self):
        payload = mcp_access.settings_payload(self.db)
        self.assertIn("paths", payload["share"])
        self.assertFalse(payload["share"]["paths"])
        self.assertEqual(mcp_access.SHARE_LABELS["paths"], "File paths and checksums")


class CategoriesTests(SourcesBase):
    def test_every_tool_has_the_specified_category(self):
        expected = {
            "list_sources": "read", "get_index_status": "read", "search_indexed_files": "read", "get_import_job": "read",
            "check_files": "work", "check_continuation": "work", "refresh_index": "work",
            "import_cells": "create",
            "attach_continuation": "change", "merge_continuation_cell": "change", "reorder_sources": "change",
            "add_index_folder": "change",
        }
        for name, category in expected.items():
            self.assertEqual(mcp_tools._TOOLS[name].category, category, name)
            self.assertEqual(mcp_tools._TOOLS[name].read_only, category == "read", name)
        # Sources are never detached or deleted; the only deleting tool removes an analysis (Spec 126.18).
        self.assertFalse([n for n in mcp_tools._TOOLS if "detach" in n])
        self.assertEqual([n for n in mcp_tools._TOOLS if n.startswith("delete")], ["delete_analysis"])


# ----------------------------------------------------------------------- the index


class IndexBase(SourcesBase):
    def setUp(self):
        super().setUp()
        self.index_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.index_dir.cleanup)
        self.catalog = Catalog(Path(self.index_dir.name) / "catalog.sqlite")
        self.indexer = import_search_index.SearchIndexer(self.catalog, monitoring=False)
        for target in (
            "app.services.import_search_index.get_indexer",
            "app.routers.import_search.get_indexer",
        ):
            patcher = mock.patch(target, return_value=self.indexer)
            patcher.start()
            self.addCleanup(patcher.stop)

    def set_index(self, files, status="ready"):
        cfg = index_config()
        import_search_index.save_config(self.db, cfg)
        self.indexer.config = import_search_index.load_config(self.db)
        self.catalog.sync_roots(cfg["roots"])
        self.catalog.root_state("root", generation="one", status=status)
        self.catalog.apply_batch("root", "one", files)
        return cfg


class IndexSearchTests(IndexBase):
    def setUp(self):
        super().setUp()
        first, second, third = (index_fact(f"C:\\cycling\\{n}") for n in ("alpha_one.ndax", "beta_two.ndax", "gamma.mpr"))
        first.update(size=1000, metadata={"cycle_count": "200", "active_mass_mg": "10", "barcode": BARCODE, "remarks": REMARK, "part_number": "PN-SECRET"})
        second.update(size=2000, metadata={"cycle_count": "350", "start_time": "2026-01-02T00:00:00Z", "device_info": DEVICE})
        third.update(size=3000, metadata={})
        self.files = [first, second, third]
        self.set_index(self.files)

    def search(self, **args):
        return call(self.db, "search_indexed_files", **args)

    def test_cycle_range_with_unknowns_and_counts(self):
        data = structured(self.search(ranges={"cycle_count": {"min": 300}}, unknown_counts=True))
        self.assertEqual([r["filename"] for r in data["files"]], ["beta_two.ndax"])
        self.assertEqual(data["unknown_values"], {"cycle_count": 1})  # only the .mpr has no known count
        self.assertEqual(structured(self.search(ranges={"cycle_count": {"min": 300, "unknown": "include"}}))["total"], 2)
        only = structured(self.search(ranges={"cycle_count": {"unknown": "only"}}))
        self.assertEqual([r["filename"] for r in only["files"]], ["gamma.mpr"])
        self.assertNotIn("unknown_values", only)
        row = structured(self.search(text="gamma"))["files"][0]
        self.assertIsNone(row["cycle_count"])

    def test_imported_yes_no_and_the_cells_it_belongs_to(self):
        self.make_cell("Imported-alpha", HASH_A, path="C:\\cycling\\alpha_one.ndax")
        yes = structured(self.search(imported="yes"))
        self.assertEqual([r["filename"] for r in yes["files"]], ["alpha_one.ndax"])
        self.assertEqual(yes["files"][0]["imported_as"][0]["name"], "Imported-alpha")
        self.assertTrue(yes["files"][0]["imported"])
        no = structured(self.search(imported="no"))
        self.assertEqual(sorted(r["filename"] for r in no["files"]), ["beta_two.ndax", "gamma.mpr"])
        self.assertFalse(any(r["imported"] for r in no["files"]))

    def test_paging_count_only_and_sort(self):
        first = structured(self.search(limit=2, sort="cycle_count_desc"))
        self.assertEqual((first["total"], len(first["files"]), first["has_more"], first["next_offset"]), (3, 2, True, 2))
        self.assertEqual(first["files"][0]["filename"], "beta_two.ndax")
        rest = structured(self.search(limit=2, offset=2, sort="cycle_count_desc"))
        self.assertEqual((len(rest["files"]), rest["has_more"]), (1, False))
        counted = structured(self.search(count_only=True, ranges={"cycle_count": {"min": 100}}))
        self.assertEqual(counted["total"], 2)
        self.assertNotIn("files", counted)
        self.assertTrue(self.search(limit=201)["isError"])
        self.assertTrue(self.search(sort="drop table")["isError"])

    def test_the_index_state_is_named(self):
        self.catalog.root_state("root", status="scanning")
        data = structured(self.search())
        self.assertIn("still scanning", data["note"])
        self.assertIn("results may be incomplete", data["note"])

    def test_withheld_fields_are_never_returned_nor_searchable(self):
        data = self.search()
        text = dump(data)
        for secret in (BARCODE, REMARK, DEVICE, "PN-SECRET", "CELL_2370"):
            self.assertNotIn(secret, text)
        for field in ("barcode", "remarks", "part_number", "device_info", "any"):
            refused = self.search(conditions=[{"field": field, "operator": "contains", "value": "SECRET"}])
            self.assertIn("refused", error_text(refused), field)
        self.assertEqual(structured(self.search(text="SECRET"))["total"], 0)  # free text reaches names only
        self.assertEqual(structured(self.search(text="alpha"))["total"], 1)

    def test_paths_only_when_shared_and_file_refs_are_opaque(self):
        data = structured(self.search())
        self.assertNotIn("cycling", dump(data).lower().replace("filename", ""))
        self.assertTrue(all("path" not in r for r in data["files"]))
        refs = [r["file_ref"] for r in data["files"]]
        self.assertTrue(all(mcp_file_inspect.REF_PATTERN.match(r) for r in refs))
        for ref in refs:
            self.assertNotIn("alpha", ref)
        self.assertEqual(refs, [r["file_ref"] for r in structured(self.search())["files"]])  # stable
        self.assertTrue(call(self.db, "search_indexed_files", text="cycling", conditions=[{"field": "path", "value": "x"}])["isError"])
        self.share(paths=True)
        shared = structured(self.search(text="cycling"))
        self.assertEqual(shared["total"], 3)  # the path is searched only when shared
        self.assertTrue(all(r["path"].startswith("C:\\cycling\\") for r in shared["files"]))

    def test_hidden_names_label_every_file_and_refuse_name_oracles(self):
        self.make_cell("Imported-alpha", HASH_A, path="C:\\cycling\\alpha_one.ndax")
        self.share(hide_names=True)
        data = structured(self.search())
        names = [r["filename"] for r in data["files"]]
        label = lambda path, ext: f"File {mcp_file_inspect.make_ref(path)[2:14]}.{ext}"
        self.assertEqual(
            sorted(names),
            sorted([label("C:\\cycling\\alpha_one.ndax", "ndax"), label("C:\\cycling\\beta_two.ndax", "ndax"), label("C:\\cycling\\gamma.mpr", "mpr")]),
        )
        self.assertNotIn("alpha", dump(data))
        imported = structured(self.search(imported="yes"))["files"][0]
        self.assertEqual(imported["imported_as"][0]["name"], f"Cell {imported['imported_as'][0]['id']}")
        for refused in (
            dict(text="alpha"),
            dict(conditions=[{"field": "filename", "operator": "contains", "value": "alpha"}]),
            dict(conditions=[{"field": "cell_name", "operator": "contains", "value": "Imported"}]),
            dict(conditions=[{"field": "analysis", "operator": "contains", "value": "x"}]),
            dict(conditions=[{"field": "replicate", "operator": "contains", "value": "x"}]),
            dict(sort="name"),
            dict(sort="filename_desc"),
        ):
            self.assertIn("refused", error_text(self.search(**refused)), refused)
        self.assertEqual(structured(self.search(sort="cycle_count_desc"))["files"][0]["filename"], label("C:\\cycling\\beta_two.ndax", "ndax"))
        # With the paths shared the real names are part of the path.
        self.share(paths=True)
        shared = structured(self.search(text="alpha"))
        self.assertEqual(shared["files"][0]["filename"], "alpha_one.ndax")

    def test_withheld_and_unshared_sort_fields_are_refused(self):
        for sort in ("barcode_asc", "remarks_desc", "part_number_asc", "device_info_desc", "path_asc", "folder_desc", "channel_asc"):
            self.assertIn("Sorting by", error_text(self.search(sort=sort)), sort)
        self.assertFalse(self.search(sort="modified")["isError"])
        self.assertIn("Unknown condition field", error_text(self.search(conditions=[{"field": "nonsense", "value": "x"}])))

    def test_restricted_reach_counts_only_reachable_cells_as_imported(self):
        mine = self.make_cell("Mine", HASH_A, path="C:\\cycling\\alpha_one.ndax")
        self.make_cell("Theirs", HASH_B, path="C:\\cycling\\beta_two.ndax")
        folder = Folder(name="Scope")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=mine.id))
        self.db.commit()
        everything = structured(self.search(imported="yes"))
        self.assertEqual(sorted(r["filename"] for r in everything["files"]), ["alpha_one.ndax", "beta_two.ndax"])
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id])
        self.db.commit()
        reach = structured(self.search(imported="yes"))
        # A file held by a cell the assistant cannot see still counts as imported (the import refusal says so
        # anyway), but no such cell is named.
        rows = {r["filename"]: r for r in reach["files"]}
        self.assertEqual(sorted(rows), ["alpha_one.ndax", "beta_two.ndax"])
        self.assertEqual([c["name"] for c in rows["alpha_one.ndax"]["imported_as"]], ["Mine"])
        self.assertEqual(rows["beta_two.ndax"]["imported_as"], [])
        self.assertIn("cannot see", rows["beta_two.ndax"]["imported_note"])
        self.assertEqual([r["filename"] for r in structured(self.search(imported="no"))["files"]], ["gamma.mpr"])
        self.assertNotIn("Theirs", dump(self.search()))

    def test_date_bounds_keep_their_offset_and_unknown_formats_are_reported(self):
        from app.services import mcp_index_tools

        self.assertEqual(
            mcp_index_tools._bound("start_time", "2026-01-02T00:00:00+02:00") - mcp_index_tools._bound("start_time", "2026-01-02T00:00:00Z"),
            -7200,
        )
        self.assertEqual(mcp_index_tools._bound("start_time", "2026-01-02"), mcp_index_tools._bound("start_time", "2026-01-02T00:00:00Z"))
        data = structured(self.search(formats=[".xyz"]))
        self.assertEqual(data["formats_not_indexed"], [".xyz"])
        self.assertIn("not enabled", data["formats_note"])

    def test_unknown_counts_are_only_computed_on_request(self):
        data = structured(self.search(ranges={"cycle_count": {"min": 300}}))
        self.assertNotIn("unknown_values", data)
        self.assertIn("unknown_counts", data["unknown_note"])

    def test_no_folders_says_so(self):
        import_search_index.save_config(self.db, index_config())
        fresh = structured(call(self.db, "get_index_status"))  # config saved above, nothing indexed yet
        self.assertEqual(len(fresh["folders"]), 1)
        empty = {**index_config(), "roots": []}
        import_search_index.save_config(self.db, empty)
        self.indexer.config = import_search_index.load_config(self.db)
        self.catalog.sync_roots([])
        status = structured(call(self.db, "get_index_status"))
        self.assertEqual(status["folders"], [])
        self.assertIn("add_index_folder", status["note"])
        self.assertIn("add_index_folder", structured(self.search())["note"])


class IndexStatusAndSettingsTests(IndexBase):
    def test_status_names_and_hides_folder_paths(self):
        one = index_fact("C:\\cycling\\a.ndax")
        self.set_index([one], status="scanning")
        status = structured(call(self.db, "get_index_status"))
        folder = status["folders"][0]
        self.assertEqual((folder["label"], folder["status"], folder["files_found"]), ("Folder 1", "scanning", 1))
        self.assertNotIn("cycling", dump(status).lower())
        self.assertIn("still scanning", status["note"])
        self.assertFalse(status["indexing_paused"])
        self.share(paths=True)
        self.assertEqual(structured(call(self.db, "get_index_status"))["folders"][0]["path"], "C:\\cycling")

    def test_add_folder_and_refresh_on_a_disposable_root(self):
        folder = Path(self.index_dir.name) / "new-root"
        folder.mkdir()
        self.set_index([index_fact("C:\\cycling\\a.ndax")])
        added = structured(call(self.db, "add_index_folder", path=str(folder)))
        self.assertEqual(added["label"], "Folder 2")
        self.assertEqual(len(import_search_index.load_config(self.db)["roots"]), 2)
        self.assertNotIn("new-root", dump(added))
        again = call(self.db, "add_index_folder", path=str(folder))
        self.assertIn("already in the file index", error_text(again))
        self.assertIn("does not exist", error_text(call(self.db, "add_index_folder", path=str(folder / "missing"))))
        self.indexer.pending.clear()
        queued = structured(call(self.db, "refresh_index", root_id=added["root_id"]))
        self.assertTrue(queued["queued"])
        self.assertIn(added["root_id"], self.indexer.pending)
        self.assertIn("Unknown root_id", error_text(call(self.db, "refresh_index", root_id="nope")))
        self.indexer.pending.clear()
        structured(call(self.db, "refresh_index"))
        self.assertEqual(len(self.indexer.pending), 2)
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_add_index_folder").count(), 1)

    def test_add_folder_asks_first_and_shows_the_path(self):
        folder = Path(self.index_dir.name) / "ask-root"
        folder.mkdir()
        self.set_index([index_fact("C:\\cycling\\a.ndax")])
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = ask(self.db, "add_index_folder", path=str(folder))
        unanswered(result)
        self.assertEqual(len(asked.asked), 1)  # asked in the client's question
        self.assertEqual(len(import_search_index.load_config(self.db)["roots"]), 1)
        self.assertIn("ask-root", "\n".join(asked.approvals[0].details))  # the real path, kept on the server
        self.assertIn("ask-root", "\n".join(asked.asked[0]["consequences"]))  # the folder the assistant itself gave

    def test_refresh_without_folders_is_refused(self):
        self.assertIn("add_index_folder", error_text(call(self.db, "refresh_index")))


# ----------------------------------------------------------------------- check_files


def make_files(directory, *names):
    paths = []
    for name in names:
        path = Path(directory) / name
        path.write_bytes(b"x" * 10)
        paths.append(str(path))
    return paths


def fake_preview(path, digest, *, match=None, mtime="1", start="2026-01-01 00:00:00"):
    return {
        "staged_name": f"path:{digest[:6]}",
        "source_path": path,
        "filename": Path(path).name,
        "size": 10,
        "ext": Path(path).suffix.lstrip("."),
        "hash": digest,
        "barcode": BARCODE,
        "remarks": REMARK,
        "device_info": DEVICE,
        "channel": "CH-4",
        "start_time": start,
        "active_mass_mg": 5.0,
        "nominal_capacity_mah": 1.5,
        "canonical_cycling": True,
        "import_match": match,
        "inspection": {"hash": digest, "size": 10, "mtime_ns": mtime},
    }


class FileCheckBase(SourcesBase):
    def setUp(self):
        super().setUp()
        self.files_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.files_dir.cleanup)
        self.hashes = {}
        self.inspect_calls = []
        self.keep_copies = []
        self.failures = {}
        self.matches = {}
        patcher = mock.patch.object(files_router, "inspect_import_paths", side_effect=self.fake_inspect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_inspect(self, req, db):
        self.inspect_calls.append(list(req.paths))
        self.keep_copies.append(req.keep_copies)
        previews, failures = [], []
        for path in req.paths:
            name = Path(path).name
            if name in self.failures:
                failures.append({"path": path, "filename": name, "error": self.failures[name]})
                continue
            digest = self.hashes.setdefault(name, (name.encode().hex() * 4).ljust(64, "0")[:64])
            previews.append(fake_preview(path, digest, match=self.matches.get(name)))
        return {"files": previews, "failures": failures}

    def paths(self, *names):
        return make_files(self.files_dir.name, *names)


class CheckFilesTests(FileCheckBase):
    def test_only_import_checks_keep_inspection_copies(self):
        # Spec 128.2 P4: check_files and a new chain lead to import_cells,
        # whose registration reuses the network inspection copies; a check
        # for a continuation of an existing cell never registers.
        a, b, c = self.paths("keep-a.ndax", "keep-b.ndax", "keep-c.ndax")
        call(self.db, "check_files", paths=[a])
        self.assertEqual(self.keep_copies, [True])
        call(self.db, "check_continuation", paths=[b])
        self.assertEqual(self.keep_copies, [True, True])
        from app.services import mcp_sources

        mcp_sources._inspect_files(self.db, [c], "safe")
        self.assertEqual(self.keep_copies, [True, True, False])

    def test_check_files_reports_without_importing_and_withholds_identifiers(self):
        a, b, c = self.paths("one.ndax", "two.ndax", "bad.ndax")
        self.failures["bad.ndax"] = f"Cannot read {c}: truncated"
        self.matches["two.ndax"] = {"kind": "exact_duplicate", "cell_id": self.cells["c1"].id, "cell_name": "cell-c1"}
        before = self.db.query(Cell).count()
        result = structured(call(self.db, "check_files", paths=[a, b, c]))
        self.assertEqual((result["readable"], result["failed"]), (2, 1))
        rows = {r["filename"]: r for r in result["files"]}
        self.assertEqual(rows["two.ndax"]["already_imported"]["name"], "cell-c1")
        self.assertTrue(rows["bad.ndax"]["failed"])
        text = dump(result)
        for secret in (BARCODE, REMARK, DEVICE, self.files_dir.name.replace("\\", "\\\\"), "CH-4"):
            self.assertNotIn(secret, text)
        self.assertNotIn("path", rows["one.ndax"])
        self.assertEqual(self.db.query(Cell).count(), before)
        self.share(paths=True, channel=True)
        shared = structured(call(self.db, "check_files", paths=[a]))["files"][0]
        self.assertEqual(shared["path"], a)
        self.assertEqual(len(shared["checksum"]), 64)
        self.assertEqual(shared["channel"], "CH-4")

    def test_file_refs_resolve_and_limits_hold(self):
        a, = self.paths("one.ndax")
        ref = mcp_file_inspect.make_ref(a)
        self.assertEqual(structured(call(self.db, "check_files", file_refs=[ref]))["readable"], 1)
        self.assertIn("Unknown file_ref", error_text(call(self.db, "check_files", file_refs=["f_" + "0" * 20])))
        self.assertTrue(call(self.db, "check_files")["isError"])
        self.assertTrue(call(self.db, "check_files", paths=[a] * 201)["isError"])
        self.assertIn("does not exist", error_text(call(self.db, "check_files", paths=[str(Path(a).with_name("nope.ndax"))])))


# ------------------------------------------------------------------------- import


def chain(sources, suggested=None, findings=(), complete=True):
    return {
        "sources": [{"key": k, "kind": "staged", "filename": k, "inspection_status": "ready"} for k in sources],
        "suggested_order": list(suggested or sources),
        "findings": list(findings),
        "inspection_complete": complete,
        "can_submit": complete and not any(f["severity"] == "blocking" for f in findings),
    }


def finding(code, severity):
    return {"id": f"{code}-id", "code": code, "severity": severity, "title": code, "message": f"{code} text", "source_keys": [], "details": {}}


class ImportCellsTests(FileCheckBase):
    def setUp(self):
        super().setUp()
        self.accepted = []
        self.chains = []

        def accept(req, *, db=None):
            self.accepted.append(req)
            return {"accepted": True, "job_id": 41, "job_token": req.job_token, "submitted_cells": len(req.cells),
                    "submitted_sources": sum(len(files_router.normalize_import_cell_sources(c)) for c in req.cells),
                    "status": "running"}

        patcher = mock.patch.object(files_router, "_accept_imported_cells", side_effect=accept)
        patcher.start()
        self.addCleanup(patcher.stop)

        def inspect_chain(draft, db, *, existing_test_id=None):
            keys = [s.staged_name for s in draft.sources]
            if getattr(self, "suggest_last_first", False) and len(keys) == 3:
                return chain(keys, suggested=[keys[2], keys[0], keys[1]])
            if self.chains:
                item = self.chains.pop(0)
                return item(keys) if callable(item) else item
            return chain(keys)

        patcher = mock.patch.object(files_router, "_inspect_cell_draft_chain", side_effect=inspect_chain)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_import(self, **args):
        return call(self.db, "import_cells", **args)

    def test_an_off_category_is_refused_before_any_file_is_read(self):
        a, = self.paths("a.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "off"})
        with mock.patch.object(files_router, "inspect_import_paths", side_effect=AssertionError("no file read")):
            result = self.run_import(cells=[{"name": "Single", "files": [a]}])
        self.assertTrue(result["isError"])
        self.assertIn("off", error_text(result).lower())
        self.assertEqual(self.accepted, [])

    def test_import_cells_keeps_inspection_copies(self):
        a, b = self.paths("fresh-a.ndax", "fresh-b.ndax")
        self.run_import(cells=[{"name": "Kept", "files": [a, b]}], request_id="import-keep")
        self.assertTrue(self.keep_copies)
        self.assertTrue(all(self.keep_copies))

    def test_single_and_multi_file_cells_become_the_apps_own_request(self):
        a, b, c, d = self.paths("a.ndax", "b.ndax", "c.ndax", "d.ndax")
        self.suggest_last_first = True
        data = structured(self.run_import(
            cells=[{"name": "Single", "files": [a]}, {"name": "Chained", "files": [b, c, d], "read_mode": "safe"}],
            replicate_group={"name": "Pair", "cells": [0, 1]},
            request_id="import-0001",
        ))
        self.assertEqual((data["job_id"], data["status"]), (41, "running"))
        self.assertEqual([c["name"] for c in data["cells"]], ["Single", "Chained"])
        req = self.accepted[0]
        single, multi = req.cells
        self.assertEqual((single.cell_name, single.source_path, single.sources), ("Single", a, []))
        self.assertEqual([Path(s.source_path).name for s in multi.sources], ["d.ndax", "b.ndax", "c.ndax"])  # suggested order
        self.assertEqual(req.replicate_groups[0].name, "Pair")
        self.assertEqual(len(req.replicate_groups[0].staged_names), 2)
        self.assertEqual(Path(a).read_bytes(), b"x" * 10)  # the source file was not touched
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_import_cells").count(), 1)

    def test_refusals_come_before_the_approval_is_asked(self):
        a, b = self.paths("a.ndax", "b.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        self.failures["b.ndax"] = f"Cannot read {b}"
        existing = self.make_cell("Taken", HASH_A)
        self.hashes["a.ndax"] = HASH_A
        call(self.db, "check_files", paths=[a, b])  # reading the files first is what lets the refusals come before the approval
        cases = {
            "used by more than one": dict(cells=[{"name": "Same", "files": [a]}, {"name": "Same", "files": [b]}]),
            "already exists": dict(cells=[{"name": "Taken", "files": [b]}]),
            "already in the library": dict(cells=[{"name": "Fresh", "files": [a]}]),
        }
        for expected, args in cases.items():
            result, asked = ask(self.db, "import_cells", **args)
            text = error_text(result)
            self.assertIn(expected, text)
            self.assertNotIn("state", result.get("structuredContent") or {})
            self.assertEqual(asked.asked, [], expected)  # refused before the client was asked
        self.assertEqual(self.accepted, [])
        self.assertIn(existing.name, error_text(self.run_import(cells=[{"name": "Fresh", "files": [a]}])))
        # An unreadable file is only found by reading it, which waits for the approval.
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        self.assertIn("cannot be imported", error_text(self.run_import(cells=[{"name": "Fresh", "files": [b]}])))

    def test_a_blocking_chain_finding_is_refused_before_asking(self):
        a, b = self.paths("a.ndax", "b.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        call(self.db, "check_files", paths=[a, b])
        self.chains.append(chain(["mcp-0-0", "mcp-0-1"], findings=[finding("hash_already_linked", "blocking")]))
        result, asked = ask(self.db, "import_cells", cells=[{"name": "Chain", "files": [a, b]}])
        self.assertIn("hash_already_linked text", error_text(result))
        self.assertEqual(asked.asked, [])

    def test_confirmation_findings_need_accept_findings(self):
        a, b = self.paths("a.ndax", "b.ndax")
        gap = finding("nominal_capacity_mismatch", "confirmation")
        self.chains.extend([chain(["mcp-0-0", "mcp-0-1"], findings=[gap]), chain(["mcp-0-0", "mcp-0-1"], findings=[gap]),
                            chain(["mcp-0-0", "mcp-0-1"], findings=[gap]), chain(["mcp-0-0", "mcp-0-1"], findings=[gap])])
        refused = self.run_import(cells=[{"name": "Chain", "files": [a, b]}])
        self.assertIn("accept_findings", error_text(refused))
        # Accepted findings always ask, even with the category on Allow; the client's question shows each finding.
        accepted, asked = ask(self.db, "import_cells", "once", cells=[{"name": "Chain", "files": [a, b]}],
                              accept_findings=["nominal_capacity_mismatch"])
        self.assertFalse(accepted["isError"], accepted)
        lines = asked.asked[0]["consequences"]
        self.assertEqual(lines[0], "Findings the assistant accepts on your behalf:")
        self.assertIn("  - nominal_capacity_mismatch text", lines)
        self.assertTrue(asked.asked[0]["once_only"])
        self.assertFalse(any(str(Path(a).parent) in line for line in lines))  # no folder path in the question

    def test_bounds_and_folder_rules(self):
        files = self.paths(*[f"f{i}.ndax" for i in range(3)])
        self.assertTrue(self.run_import(cells=[{"name": f"c{i}", "files": [files[0]]} for i in range(51)])["isError"])
        self.assertTrue(self.run_import(cells=[{"name": "x", "files": files}], replicate_group={"name": "g", "cells": [0, 3]})["isError"])
        folder = Folder(name="Imports")
        self.db.add(folder)
        self.db.commit()
        data = structured(self.run_import(cells=[{"name": "InFolder", "files": [files[0]], "folder_id": folder.id}]))
        self.assertEqual(self.accepted[-1].folder_id, folder.id)
        self.assertIn("same folder", error_text(self.run_import(cells=[
            {"name": "p", "files": [files[1]], "folder_id": folder.id}, {"name": "q", "files": [files[2]]}])))
        self.assertIn("No folder with ID", error_text(self.run_import(cells=[{"name": "z", "files": [files[1]], "folder_id": 999}])))

    def test_the_same_request_id_never_imports_twice(self):
        (a,) = self.paths("a.ndax")
        self.run_import(cells=[{"name": "Once", "files": [a]}], request_id="retry-0001")
        self.run_import(cells=[{"name": "Once", "files": [a]}], request_id="retry-0001")
        self.run_import(cells=[{"name": "Once", "files": [a]}], request_id="retry-0002")
        tokens = [r.job_token for r in self.accepted]
        self.assertEqual(tokens[0], tokens[1])
        self.assertNotEqual(tokens[0], tokens[2])
        self.assertTrue(tokens[0].startswith("mcp-"))

    def test_the_apps_own_idempotency_returns_the_same_job(self):
        from app.models import ImportSubmission

        (a,) = self.paths("a.ndax")
        with mock.patch.object(files_router, "run_import_registration_job"):
            first = REAL_ACCEPT(self._request(a, "idem-0001"), db=self.db)
            second = REAL_ACCEPT(self._request(a, "idem-0001"), db=self.db)
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(self.db.query(ImportSubmission).count(), 1)

    def _request(self, path, request_id):
        digest = self.hashes.setdefault("a.ndax", "ab" * 32)
        draft = files_router.ImportCellDraft(
            cell_name="Idem", staged_name="mcp-0-0", source_path=path, filename="a.ndax",
            inspection=files_router.ImportIdentityReceipt(hash=digest, size=10, mtime_ns="1"),
        )
        from app.services import mcp_import_tools

        args = mcp_import_tools.ImportCellsInput(cells=[{"name": "Idem", "files": [path]}], request_id=request_id)
        return files_router.ImportCellsRequest(cells=[draft], job_token=mcp_import_tools._token(args))

    def test_job_progress_and_created_ids(self):
        job_id = background_jobs.create_job(kind="import_register", title="t", description="d", total=2,
                                            items=[{"id": "0", "label": "One"}, {"id": "1", "label": "Two"}],
                                            token=mcp_import_tools._client_prefix() + "progress")
        background_jobs.update_job(job_id, completed=1, phase="register", registration_committed=True, created_cell_ids=[7, 8])
        background_jobs.record_result(job_id, "1", status="failed", error=f"Broken at C:\\Secret\\two.ndax")
        data = structured(call(self.db, "get_import_job", job_id=job_id))
        self.assertEqual(data["created_cell_ids"], [7, 8])
        self.assertEqual(data["files_done"], 2)  # the app counts failed items as done
        self.assertEqual(data["failures"][0]["reason"], "The details are withheld because they contain a file path.")
        self.assertIn("No such import job", error_text(call(self.db, "get_import_job", job_id=987654)))
        self.assertTrue(call(self.db, "get_import_job")["isError"])
        background_jobs.clear_jobs()


# --------------------------------------------------------- continuations and merge


class ContinuationBase(SourcesBase):
    def _seed_library(self, db):
        super()._seed_library(db)
        self.make_cell("A-cell", HASH_A, cycles=10)
        self.make_cell("B-cell-Continue", HASH_B, cycles=6)

    def setUp(self):
        super().setUp()
        self.a = self.db.query(Cell).filter_by(name="A-cell").one()
        self.b = self.db.query(Cell).filter_by(name="B-cell-Continue").one()

    def merge(self, **args):
        return call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id, **args)


class CheckContinuationTests(ContinuationBase):
    def test_check_another_cell_reports_order_gap_and_findings(self):
        data = structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertTrue(data["ready"])
        self.assertEqual([s["kind"] for s in data["sources"]], ["in the cell", "in the cell"])
        self.assertTrue(data["sources"][0]["first_point_at"] and data["sources"][1]["last_point_at"])
        self.assertAlmostEqual(data["gaps"][0]["gap_s"], 16200.0, delta=1)
        self.assertEqual(data["blocking"], [])
        self.assertTrue(data["can_merge"])
        self.assertNotIn("C:\\Data", dump(data))

    def test_arguments_are_checked(self):
        self.assertTrue(call(self.db, "check_continuation", cell_id=self.a.id)["isError"])
        self.assertTrue(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id, paths=["C:\\x.ndax"])["isError"])
        self.assertTrue(call(self.db, "check_continuation", cell_id=99999, from_cell_id=self.b.id)["isError"])

    def test_files_not_ready_return_retry_after_instead_of_waiting(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        (path,) = make_files(directory.name, "later.ndax")
        analysis = {
            "sources": [{"key": "mcp-1", "kind": "staged", "filename": "later.ndax", "inspection_status": "pending"}],
            "suggested_order": ["mcp-1"], "findings": [], "inspection_complete": False, "can_submit": False,
        }
        with mock.patch.object(files_router, "inspect_import_paths", return_value={"files": [fake_preview(path, "cd" * 32)], "failures": []}), \
                mock.patch.object(files_router, "inspect_cell_continuation_sources", return_value=analysis):
            data = structured(call(self.db, "check_continuation", cell_id=self.a.id, paths=[path]))
        self.assertFalse(data["ready"])
        self.assertEqual(data["retry_after_s"], 5)
        self.assertFalse(data["can_attach"])


class AttachAndReorderTests(ContinuationBase):
    def setUp(self):
        super().setUp()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        (self.path,) = make_files(self.directory.name, "next.ndax")
        self.analysis = {
            "sources": [{"key": "mcp-1", "kind": "staged", "filename": "next.ndax", "inspection_status": "ready"}],
            "suggested_order": ["mcp-1"], "findings": [], "inspection_complete": True, "can_submit": True,
        }
        self.attached = []
        self.patches = [
            mock.patch.object(files_router, "inspect_import_paths", return_value={"files": [fake_preview(self.path, "cd" * 32)], "failures": []}),
            mock.patch.object(files_router, "inspect_cell_continuation_sources", side_effect=lambda *a, **k: self.analysis),
            mock.patch.object(files_router, "attach_cell_continuations", side_effect=self.fake_attach),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_attach(self, cell_id, req, db):
        self.attached.append((cell_id, req))
        return {"cell": {"id": cell_id, "name": "A-cell"}, "sources": [{"file_id": 1, "filename": "A-cell.ndax"}, {"file_id": 9, "filename": "next.ndax"}],
                "invalidated_analysis_ids": []}

    def test_attach_matches_the_apps_route_request(self):
        data = structured(call(self.db, "attach_continuation", cell_id=self.a.id, files=[self.path]))
        self.assertEqual(data["attached"], 1)
        cell_id, req = self.attached[0]
        self.assertEqual(cell_id, self.a.id)
        self.assertEqual(req.sources[0].source_path, self.path)
        self.assertEqual(req.sources[0].inspection.hash, "cd" * 32)
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_attach_continuation").count(), 1)

    def test_blocking_refuses_and_confirmation_needs_accept_findings(self):
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        self.analysis["findings"] = [finding("hash_already_linked", "blocking")]
        call(self.db, "check_continuation", cell_id=self.a.id, paths=[self.path])
        result, asked = ask(self.db, "attach_continuation", cell_id=self.a.id, files=[self.path])
        self.assertIn("hash_already_linked text", error_text(result))
        self.assertEqual(asked.asked, [])
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        self.analysis["findings"] = [finding("nominal_capacity_mismatch", "confirmation")]
        text = error_text(call(self.db, "attach_continuation", cell_id=self.a.id, files=[self.path]))
        self.assertIn("accept_findings", text)
        self.assertIn("nominal_capacity_mismatch", text)
        self.assertEqual(self.attached, [])
        done = structured(call_asking(self.db, "attach_continuation", cell_id=self.a.id, files=[self.path],
                                      accept_findings=["nominal_capacity_mismatch"]))
        self.assertEqual(done["accepted_findings"], ["nominal_capacity_mismatch"])
        self.assertEqual(len(self.attached), 1)

    def test_reorder_is_the_apps_reorder_with_the_chain_check(self):
        self.patches[-1].stop()  # real attach is not needed; reorder runs for real below
        merged = cell_merge.merge(self.db, self.a.id, self.b.id, [])
        ids = [s["file_id"] for s in merged["sources"]]
        self.assertEqual(len(ids), 2)
        self.assertIn("duplicate source IDs", error_text(call(self.db, "reorder_sources", cell_id=self.a.id, source_ids=[ids[0], ids[0]])))
        text = error_text(call(self.db, "reorder_sources", cell_id=self.a.id, source_ids=ids[::-1]))
        # Reversed order puts the later recording first: the app's own findings decide.
        reversed_ok = not text
        self.assertFalse(reversed_ok)


class MergeTests(ContinuationBase):
    def stamp(self):
        sources = self.source_of(self.a) + self.source_of(self.b)
        return {s.id: (s.hash, s.path) for s in sources}

    def cache_files(self):
        return sorted(
            str(p.relative_to(cache.raw_path(HASH_A).parent.parent.parent))
            for h in (HASH_A, HASH_B) for p in cache.raw_path(h).parent.rglob("*")
        )

    def test_merge_keeps_sources_hashes_and_caches_and_removes_b(self):
        before_sources, before_cache = self.stamp(), self.cache_files()
        b_id = self.b.id
        with mock.patch.object(parsing, "parse_timeseries", side_effect=AssertionError("no re-parse")):
            data = structured(self.merge())
        self.db.expire_all()
        self.assertIsNone(self.db.get(Cell, b_id))
        self.assertEqual(data["removed_cell"]["id"], b_id)
        self.assertEqual(self.stamp(), before_sources)
        self.assertEqual(self.cache_files(), before_cache)
        a_sources = self.source_of(self.a)
        self.assertEqual([s.hash for s in a_sources], [HASH_A, HASH_B])
        tests = self.db.query(Test).filter_by(cell_id=self.a.id).all()
        self.assertEqual(len(tests), 1)  # still exactly one internal Test row
        self.assertEqual(self.db.query(Test).filter(Test.cell_id == b_id).count(), 0)
        self.assertEqual(sorted(link.position for link in tests[0].file_links), [0, 1])

    def test_one_activity_entry_names_the_removed_cell(self):
        self.merge()
        entries = self.db.query(ActivityEvent).filter_by(action="cell_merged").all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].details["merged_cell_name"], "B-cell-Continue")
        self.assertEqual(len(entries[0].details["moved_source_ids"]), 1)
        self.assertEqual(self.db.query(ActivityEvent).filter(ActivityEvent.action.like("%delete%")).count(), 0)

    def test_the_merged_cell_reads_as_both_files_stitched(self):
        from app.services import analysis_engine as engine

        self.merge()
        self.db.expire_all()
        merged = self.db.get(Cell, self.a.id)
        links = engine.ordered_cell_source_links(merged)
        self.assertEqual([link.file.hash for link in links], [HASH_A, HASH_B])
        # The app's own per-cycle values: dense stitching numbers B's 6 cycles after A's 10 (Spec 034.1).
        values = structured(call(self.db, "get_cycle_values", samples=[{"kind": "cell", "id": self.a.id}],
                                 settings={"quantity": "discharge_capacity"}))
        cycles = [point["cycle"] for point in values["samples"][0]["points"]]
        self.assertEqual(cycles, list(range(1, 17)))

    def test_refused_when_b_is_used_anywhere_and_lists_what_uses_it(self):
        folder = Folder(name="Shelf")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=self.b.id))
        group = ReplicateGroup(name="Pair")
        self.db.add(group)
        self.db.flush()
        self.db.add(ReplicateGroupCell(group_id=group.id, cell_id=self.b.id, position=0))
        self.db.add(Analysis(title="Study", spec={"selection": {"entries": [{"kind": "cell", "ref_id": self.b.id}]}, "saved_plots": []}))
        self.b.description = "a note"
        self.db.add(CellMetadata(cell_id=self.b.id, key="lab_book", value="mine"))
        self.db.commit()
        text = error_text(self.merge())
        for expected in ("analysis 'Study'", "replicate group 'Pair'", "user metadata"):
            self.assertIn(expected, text)
        self.assertNotIn("notes", text)  # notes never block a merge (Amendment 1)
        self.assertNotIn("folder", text)  # a plain folder reference never blocks a merge
        used_by = self.merge()["structuredContent"]["used_by"]
        self.assertEqual(len(used_by), 3)  # analysis, replicate group, user metadata; not the notes
        self.db.expire_all()
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        self.assertEqual([s.hash for s in self.source_of(self.b)], [HASH_B])  # nothing moved
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="cell_merged").count(), 0)

    def test_the_refusal_is_before_the_approval(self):
        self.db.add(CellMetadata(cell_id=self.b.id, key="lab_book", value="keep me"))
        self.db.commit()
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = ask(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        self.assertIn("user metadata", error_text(result))
        self.assertNotIn("state", result.get("structuredContent") or {})
        self.assertEqual(asked.asked, [])

    def test_blocking_and_confirmation_findings(self):
        self.source_of(self.b)[0].nominal_capacity_mah = 3.5
        self.db.commit()
        text = error_text(self.merge())
        self.assertIn("accept_findings", text)
        self.assertIn("nominal_capacity_mismatch", text)
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        structured(call_asking(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id,
                               accept_findings=["nominal_capacity_mismatch"]))
        self.db.expire_all()
        self.assertIsNone(self.db.get(Cell, self.b.id))

    def test_a_blocking_finding_refuses(self):
        self.source_of(self.b)[0].location_status = "offline"
        self.db.commit()
        self.assertTrue(self.merge()["isError"])
        self.db.expire_all()
        self.assertIsNotNone(self.db.get(Cell, self.b.id))

    def test_a_cell_cannot_be_merged_into_itself_or_archived(self):
        self.assertTrue(call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.a.id)["isError"])
        self.b.archived = True
        self.db.commit()
        self.assertIn("archived", error_text(self.merge()))

    def test_merge_asks_first_and_shows_what_removal_means(self):
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = ask(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        unanswered(result)
        summary = asked.asked[0]["summary"]  # what the client's question says
        self.assertIn("remove cell", summary)
        self.assertIn("empty", summary)
        self.db.expire_all()
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        self.assertTrue(mcp_tools._TOOLS["merge_continuation_cell"].annotations()["destructiveHint"])

    def test_the_apps_route_and_preview(self):
        from app.routers import files

        preview = files.preview_cell_merge(self.a.id, self.b.id, self.db)
        self.assertTrue(preview["can_merge"])
        self.assertEqual(preview["other"]["name"], "B-cell-Continue")
        self.assertEqual([s["filename"] for s in preview["moves_sources"]], ["B-cell-Continue.ndax"])
        self.assertEqual(self.db.get(Cell, self.b.id).name, "B-cell-Continue")  # a preview changes nothing
        result = files.merge_cell_from(self.a.id, self.b.id, None, self.db)
        self.assertEqual(result["removed_cell"]["name"], "B-cell-Continue")
        self.assertEqual(len(result["sources"]), 2)
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            files.merge_cell_from(self.a.id, self.a.id, None, self.db)
        self.assertEqual(caught.exception.status_code, 400)


class ScopeAndRegistryTests(ContinuationBase):
    def test_folder_scope_hides_out_of_scope_cells_in_the_new_tools(self):
        folder = Folder(name="Shared")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=self.a.id))
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id])
        self.db.commit()
        self.assertTrue(call(self.db, "list_sources", cell_ids=[self.b.id])["isError"])
        self.assertTrue(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id)["isError"])
        self.assertTrue(call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)["isError"])
        rows = structured(call(self.db, "list_sources", all=True))["sources"]
        self.assertEqual({r["cell_id"] for r in rows}, {self.a.id})
        self.assertIsNotNone(self.db.get(Cell, self.b.id))


if __name__ == "__main__":
    unittest.main()
