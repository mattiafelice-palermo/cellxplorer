"""Focused ownership and serialization checks for Spec 050.23 jobs; plugins and new-analysis links (Spec 139)."""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import pickle
import tempfile
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
from unittest.mock import patch
import zipfile
import zlib

import pandas as pd
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from app.db import Base
from app.models import ActivityEvent, Analysis, AppSetting, Cell, SourceFile, Test, TestFile
from app.services import analysis_links, cloud_files, deep_links, import_search_index, plugins  # noqa: E402
from app.services import parsing  # noqa: E402,F401 (loaded here, not inside the first test that reads a header)
from app.services.analysis_family_workers import (
    FamilyWorkerJob,
    WorkerCell,
    WorkerRequestContext,
    WorkerSource,
    _merge_rate_capability,
    _owner_cache_ready,
    try_compute_family,
    worker_job_has_forbidden_state,
)
from profile_analysis_family_concurrency import _dedupe_worker_rss_samples, _rss_memory_gate
from app.routers import analyses as analyses_router
from app.routers import analysis_links as routes
from app.routers import plugins as plugin_routes
from app.services.import_search_catalog import Catalog
from tests.db_template import copy_schema
from tests.synthetic_neware import Plan, step_xml, test_info_xml, version_info_xml


class AnalysisFamilyWorkerJobTests(unittest.TestCase):
    def _job(self, spec: dict | None = None) -> FamilyWorkerJob:
        cell = WorkerCell(id=7, name="Cell 7")
        source = WorkerSource(
            id=8,
            hash="a" * 64,
            path="",
            filename="cell.ndax",
            ext=".ndax",
            size=12,
            header_meta={},
            nominal_capacity_mah=1.0,
            row_count=2,
            cycle_count=1,
            parse_status="parsed",
            parser_version="neware-nda:1",
            location_status="offline",
            voltage_data_availability={},
        )
        context = WorkerRequestContext(
            units=({
                "cell": cell,
                "group_id": None,
                "group_name": None,
                "label": cell.name,
                "entry_kind": "cell",
                "entry_ref_id": cell.id,
            },),
            missing_refs=(),
            cells=(cell,),
            files_by_cell={cell.id: (source,)},
            hashes_by_cell={cell.id: (source.hash,)},
            parser_versions_by_cell={cell.id: {source.hash: "neware-nda:1"}},
            scalar_metadata={cell.id: {}},
            labels_by_cell={cell.id: cell.name},
            protocol_by_source=((source.hash, {"steps": []}),),
        )
        return FamilyWorkerJob(
            family="cycles",
            spec=spec or {"selection": {"entries": [{"kind": "cell", "ref_id": 7}]}},
            provenance=None,
            request_context=context,
            ordinal=0,
            cell_id=cell.id,
            submitted_at=0.0,
        )

    def test_compact_job_is_pickle_safe_and_has_no_forbidden_state(self):
        job = self._job()
        self.assertFalse(worker_job_has_forbidden_state(job))
        self.assertIsInstance(pickle.dumps(job, protocol=pickle.HIGHEST_PROTOCOL), bytes)
        self.assertEqual(job.request_context.files_by_cell[7][0].path, "")

    def test_complete_dataframe_payload_is_rejected(self):
        job = self._job({"frame": pd.DataFrame({"x": [1, 2]})})
        self.assertTrue(worker_job_has_forbidden_state(job))

    def test_production_helper_submits_to_the_existing_p4_pool(self):
        cells = tuple(WorkerCell(id=index, name=f"Cell {index}") for index in range(4))
        context = SimpleNamespace(
            units=tuple({"cell": cell, "label": cell.name} for cell in cells),
            cells=cells,
        )
        job = replace(self._job(), use_current_versions=False)

        class FakeFuture:
            def result(self, timeout=None):
                return {"ordinal": 0, "cell_id": 7, "result": {}}

        class FakePool:
            def __init__(self):
                self.calls = []

            def submit(self, function, submitted_job):
                self.calls.append((function, submitted_job))
                return FakeFuture()

        pool = FakePool()
        with (
            patch(
                "app.services.analysis_engine.ensure_canonical_cycling_available"
            ),
            patch(
                "app.services.analysis_family_workers._worker_jobs",
                return_value=[job],
            ),
            patch(
                "app.services.analysis_family_workers._merge_results",
                return_value={},
            ),
            patch(
                "app.services.analysis_family_workers._owner_cache_ready",
                return_value=True,
            ),
            patch(
                "app.services.analysis_family_workers._finalize_merged_result",
                return_value={"ok": True},
            ),
            patch(
                "app.services.time_capacity_workers._ready_pool",
                return_value=pool,
            ) as ready_pool,
        ):
            result = try_compute_family(
                None,
                {"selection": {"entries": []}},
                {"calc_version": "calc-old"},
                family="cycles",
                use_current_versions=False,
                request_context=context,
            )

        self.assertEqual(result, {"ok": True})
        ready_pool.assert_called_once_with(4)
        self.assertEqual(len(pool.calls), 1)
        self.assertFalse(pool.calls[0][1].use_current_versions)

    def test_scientific_worker_exception_is_not_hidden_by_serial_fallback(self):
        cells = tuple(WorkerCell(id=index, name=f"Cell {index}") for index in range(4))
        context = SimpleNamespace(
            units=tuple({"cell": cell, "label": cell.name} for cell in cells),
            cells=cells,
        )

        class BadFuture:
            def result(self, timeout=None):
                raise ValueError("scientific failure")

        class FakePool:
            def submit(self, function, submitted_job):
                return BadFuture()

        with (
            patch(
                "app.services.analysis_engine.ensure_canonical_cycling_available"
            ),
            patch(
                "app.services.analysis_family_workers._worker_jobs",
                return_value=[self._job()],
            ),
            patch(
                "app.services.analysis_family_workers._owner_cache_ready",
                return_value=True,
            ),
            patch(
                "app.services.time_capacity_workers._ready_pool",
                return_value=FakePool(),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "scientific failure"):
                try_compute_family(
                    None,
                    {"selection": {"entries": []}},
                    None,
                    family="cycles",
                    request_context=context,
                )

    def test_cycles_require_exact_cycle_cache_and_do_not_dispatch_when_missing(self):
        cell = WorkerCell(id=7, name="Cell 7")
        source = self._job().request_context.files_by_cell[7][0]
        context = SimpleNamespace(
            cells=(cell,),
            files_by_cell={7: (source,)},
            parser_versions_by_cell={7: {source.hash: "neware-nda:1"}},
        )
        with (
            patch("app.services.cache.pending_hashes", return_value=set()),
            patch("app.services.cache.raw_path", return_value=Path(__file__)),
            patch("app.services.cache.has_cycles", return_value=False),
        ):
            self.assertFalse(
                _owner_cache_ready(
                    context,
                    family="cycles",
                    calc_version="calc-current",
                )
            )

        cells = tuple(WorkerCell(id=index, name=f"Cell {index}") for index in range(4))
        request_context = SimpleNamespace(
            units=tuple({"cell": cell, "label": cell.name} for cell in cells),
            cells=cells,
        )
        with (
            patch("app.services.analysis_engine.ensure_canonical_cycling_available"),
            patch(
                "app.services.analysis_family_workers._owner_cache_ready",
                return_value=False,
            ),
            patch(
                "app.services.analysis_family_workers._worker_jobs"
            ) as worker_jobs,
            patch("app.services.time_capacity_workers._ready_pool") as ready_pool,
        ):
            result = try_compute_family(
                None,
                {"selection": {"entries": []}},
                None,
                family="cycles",
                request_context=request_context,
            )
        self.assertIsNone(result)
        worker_jobs.assert_not_called()
        ready_pool.assert_not_called()

    def test_rate_p4_merge_matches_serial_replicate_group_selection_contexts(self):
        cell_ids = [1, 2, 3, 4]
        results = []
        for ordinal, cell_id in enumerate(cell_ids):
            results.append(
                {
                    "ordinal": ordinal,
                    "result": {
                        "cells": [{"cell_id": cell_id, "cell_name": f"Cell {cell_id}"}],
                        "blocks": [],
                        "detected_blocks": [],
                        "config": {"rate_tolerance_fraction": 0.03},
                        "selection_contexts": [
                            {
                                "cell_id": cell_id,
                                "entry_kind": "replicate_group",
                                "entry_ref_id": 77,
                            }
                        ],
                        "badges": [],
                        "sources": [],
                        "invalid_execution_count": 0,
                    },
                }
            )
        spec = {
            "selection": {
                "entries": [{"kind": "replicate_group", "ref_id": 77}],
                "hidden_replicate_group_ids": [88],
                "exclusions": [
                    {
                        "cell_id": 3,
                        "entry_kind": "replicate_group",
                        "entry_ref_id": 77,
                    }
                ],
            }
        }
        serial_selection_contexts = [
            {
                "cell_id": cell_id,
                "entry_kind": "replicate_group",
                "entry_ref_id": 77,
            }
            for cell_id in cell_ids
        ]
        with patch(
            "app.services.rate_capability.build_common_rate_comparison",
            return_value=([], {}),
        ):
            merged = _merge_rate_capability(results, spec, cell_ids)
        self.assertEqual(
            merged["selection_contexts"],
            serial_selection_contexts,
        )
        self.assertGreaterEqual(len(merged["selection_contexts"]), 4)
        self.assertEqual(spec["selection"]["hidden_replicate_group_ids"], [88])
        self.assertEqual(
            spec["selection"]["exclusions"][0]["entry_kind"],
            "replicate_group",
        )
        self.assertEqual(merged["selection_contexts"][0]["entry_kind"], "replicate_group")

    def test_rss_math_deduplicates_worker_pings_and_includes_parent(self):
        samples = [(101, 100), (101, 125), (202, 200), (202, 225)]
        self.assertEqual(
            _dedupe_worker_rss_samples(samples),
            {101: 125, 202: 225},
        )
        gate = _rss_memory_gate(350, 50, 700, 100)
        self.assertEqual(gate["p4_resident_rss_bytes"], 400)
        self.assertEqual(gate["p8_resident_rss_bytes"], 800)
        self.assertEqual(gate["ratio"], 2.0)
        self.assertFalse(gate["ok"])


class CyclesRouteContextTests(unittest.TestCase):
    def test_small_cycle_misses_build_one_context_for_helper_and_serial_fallback(self):
        for cell_count in (1, 3):
            with self.subTest(cell_count=cell_count):
                context = SimpleNamespace(
                    units=[{"cell": SimpleNamespace(id=index, name=f"Cell {index}")} for index in range(cell_count)],
                    cells=[SimpleNamespace(id=index, name=f"Cell {index}") for index in range(cell_count)],
                )
                build_calls = []
                helper_calls = []
                compute_calls = []

                class FakeEngine:
                    CALC_VERSION = "calc-test"

                    def build_analysis_request_context(self, *args, **kwargs):
                        build_calls.append((args, kwargs))
                        return context

                    def compute(self, *args, **kwargs):
                        compute_calls.append((args, kwargs))
                        return {"cell_series": [], "badges": []}

                    def build_provenance(self, result):
                        return {}

                fake_cache = SimpleNamespace(
                    result_key=lambda *args, **kwargs: "route-test-key",
                    load_result_body=lambda *args, **kwargs: None,
                    load_result=lambda *args, **kwargs: None,
                    store_result=lambda *args, **kwargs: None,
                )
                analysis = SimpleNamespace(
                    spec={"selection": {"entries": []}},
                    provenance=None,
                    title="route test",
                    modified_at=None,
                )
                db = SimpleNamespace(
                    info={},
                    get=lambda *_args, **_kwargs: analysis,
                    flush=lambda: None,
                    commit=lambda: None,
                )

                def helper(*args, **kwargs):
                    helper_calls.append((args, kwargs))
                    return None

                request = analyses_router.ComputeRequest(recompute=True)
                with (
                    patch.object(analyses_router, "engine", FakeEngine()),
                    patch.object(analyses_router, "analysis_cache", fake_cache),
                    patch.object(analyses_router.analysis_refresh, "snapshot",
                                 return_value={"revision": "unchanged", "status": None}) as snapshots,
                    patch.object(analyses_router, "_guard_canonical_cycling"),
                    patch.object(analyses_router, "_finish_job"),
                    patch.object(analyses_router, "fast_json", side_effect=lambda value: value),
                    patch(
                        "app.services.analysis_family_workers.try_compute_family",
                        side_effect=helper,
                    ),
                ):
                    analyses_router.compute_analysis(1, request, db)

                self.assertGreaterEqual(snapshots.call_count, 2)
                self.assertEqual(len(build_calls), 1)
                self.assertEqual(len(helper_calls), 1)
                self.assertEqual(len(compute_calls), 1)
                self.assertIs(helper_calls[0][1]["request_context"], context)
                self.assertIs(compute_calls[0][1]["request_context"], context)


# Spec 139: plugins and new-analysis links. Synthetic names and paths only. They share this module
# because it already loads the analysis routes and has time to spare; loading the app a second time
# would cost more than all of these tests.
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
    def refused(self, text: str, message: str = deep_links.DAMAGED_LINK):
        with self.assertRaises(deep_links.DeepLinkError) as caught:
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
            head + "z=" + "A" * deep_links.MAX_LINK_CHARS,
        ):
            with self.subTest(text=text[:60]):
                self.refused(text)

    def test_a_small_link_cannot_expand_without_limit(self):
        # Several MB of spaces compress to a few kB: refused while decompressing.
        self.refused(f"cellxplorer://new-analysis?v=1&z={encoded(deflated(b' ' * 4 * deep_links.MAX_JSON_BYTES))}")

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
                with self.assertRaises(deep_links.DeepLinkError):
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
        used = (TestFile, Test, Cell, SourceFile, Analysis, AppSetting, ActivityEvent)
        cls.empty_tables = "BEGIN;" + "".join(f"DELETE FROM {model.__tablename__};" for model in used) + "COMMIT;"

    def setUp(self):
        # One empty database per class; every test leaves it empty again.
        self.db = self.sessions()
        self.addCleanup(self._empty)

    def _empty(self):
        self.db.rollback()
        self.db.connection().connection.driver_connection.executescript(self.empty_tables)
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
        archive = io.BytesIO()  # built in memory: only the header is read
        with zipfile.ZipFile(archive, "w") as members:
            for name, text in (("Step.xml", step_xml(Plan())), ("TestInfo.xml", test_info_xml(Plan())), ("VersionInfo.xml", version_info_xml())):
                members.writestr(name, text)
        path = self.put(f"deep/er/{FILE}", archive.getvalue())
        config = {"roots": [{"id": "r", "path": str(self.root), "enabled": True}]}
        catalog = Catalog(Path(":memory:"), pooled=True)  # the pool keeps the one connection, and the rows with it
        self.addCleanup(catalog.close)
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
                mock.patch.object(analysis_links, "FOLDER_ANSWER_SECONDS", 0.001):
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

    def test_an_install_link_carries_the_file(self):
        def link_to(data: bytes, name="install-plugin", version=1):
            return f"cellxplorer-alpha://{name}?v={version}&z={encoded(deflated(data))}"

        file = json.dumps(PLUGIN).encode()
        self.assertEqual(plugins.read_plugin_link(link_to(file)), plugins.parse_plugin(PLUGIN))
        self.assertEqual(plugins.read_plugin_link(f"cellxplorer://install-plugin?v=1&d={encoded(file)}"), plugins.parse_plugin(PLUGIN))
        for bad in (link_to(file, "new-analysis"), link_to(file, version=2), link_to(file)[:-9], link_to(b"\xff"), link_to(b"[]"),
                    link_to(file + b" " * plugins.MAX_FILE_CHARS), link_to(b" " * 2 * deep_links.MAX_JSON_BYTES)):
            with self.subTest(link=bad[:60]), self.assertRaises((plugins.PluginError, deep_links.DeepLinkError)):
                plugins.read_plugin_link(bad)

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
        self.file = plugin_routes.PluginSource(text=json.dumps(PLUGIN))

    def test_a_plugin_is_confirmed_installed_replaced_and_removed(self):
        self.assertIsNone(plugin_routes.check_plugin(self.file, self.db)["installed"])
        self.assertEqual(plugin_routes.list_plugins(self.db), [])
        plugin_routes.install_plugin(self.file, self.db)
        renamed = plugin_routes.PluginSource(text=json.dumps({**PLUGIN, "name": "Lab monitor 2"}))
        self.assertEqual(plugin_routes.check_plugin(renamed, self.db)["installed"]["name"], "Lab monitor")
        plugin_routes.install_plugin(renamed, self.db)
        self.assertEqual([plugin["name"] for plugin in plugin_routes.list_plugins(self.db)], ["Lab monitor 2"])
        plugin_routes.remove_plugin("lab-monitor", self.db)
        self.assertEqual(plugin_routes.list_plugins(self.db), [])
        # The activity log names the plugin, never its folders.
        self.assertNotIn("server.test", str([(row.message, row.details) for row in self.db.query(ActivityEvent)]))
        with self.assertRaises(HTTPException):
            plugin_routes.remove_plugin("lab-monitor", self.db)

    def test_an_install_link_changes_nothing_until_it_is_confirmed(self):
        source = plugin_routes.PluginSource(link=f"cellxplorer://install-plugin?v=1&d={encoded(json.dumps(PLUGIN).encode())}")
        self.assertEqual(plugin_routes.check_plugin(source, self.db)["plugin"]["id"], "lab-monitor")
        self.assertEqual(plugin_routes.list_plugins(self.db), [])
        self.assertEqual(plugin_routes.install_plugin(source, self.db), plugin_routes.list_plugins(self.db)[0])
        for empty in (plugin_routes.PluginSource(), plugin_routes.PluginSource(link="")):
            with self.assertRaises(HTTPException) as caught:
                plugin_routes.check_plugin(empty, self.db)
            self.assertEqual(caught.exception.status_code, 400)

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
