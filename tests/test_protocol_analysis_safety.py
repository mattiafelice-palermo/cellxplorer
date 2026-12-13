from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import Analysis, Cell, SourceFile, Test, TestFile
from app.routers import analyses
from app.services import analysis_engine, analysis_refresh, cache_maintenance, scanner
from tests.db_template import copy_schema  # noqa: E402


class ProtocolAnalysisSafetyTests(unittest.TestCase):
    def setUp(self):
        self.database = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(self.database, Base.metadata)
        self.db = sessionmaker(bind=self.database, autoflush=False, expire_on_commit=False)()

        self.multi = self._cell("Restarted cell", ["a" * 64, "b" * 64])
        self.single = self._cell("Uninterrupted cell", ["c" * 64])
        self.db.flush()
        self.analysis = Analysis(
            title="Protocol safety",
            spec={
                "selection": {
                    "entries": [
                        {"kind": "cell", "ref_id": self.multi.id},
                        {"kind": "cell", "ref_id": self.single.id},
                    ]
                }
            },
        )
        self.db.add(self.analysis)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.database.dispose()

    def _cell(self, name: str, hashes: list[str]) -> Cell:
        cell = Cell(name=name)
        self.db.add(cell)
        self.db.flush()
        test = Test(cell_id=cell.id, name=f"{name} protocol")
        self.db.add(test)
        self.db.flush()
        for position, digest in enumerate(hashes):
            source = SourceFile(
                hash=digest,
                path=digest,
                filename=f"{digest[:4]}.ndax",
                size=1,
                ext="ndax",
            )
            self.db.add(source)
            self.db.flush()
            self.db.add(TestFile(test_id=test.id, file_id=source.id, position=position))
        return cell

    def _registered_sources(self):
        sources = [
            source for cell in (self.multi, self.single)
            for source in analysis_engine.cell_ordered_hashes(self.db, cell)[1]
        ]
        for source in sources:
            source.parse_status = "parsed"
        return sources

    def test_editor_receives_registered_extent_and_specific_failure_with_its_recipe(self):
        # The editor needs the whole ordered chain, including earlier sources.
        head, tail, single = self._registered_sources()
        head.cycle_count, tail.cycle_count, single.cycle_count = 15, 30, 20
        self.db.commit()
        ready = analyses.get_analysis(self.analysis.id, self.db)["source_snapshot"]
        self.assertEqual(ready["maximum"], 45)
        self.assertIsNone(ready["status"])
        tail.parse_status = "error"
        self.db.commit()
        failed = analyses.get_analysis(self.analysis.id, self.db)["source_snapshot"]
        self.assertEqual(failed["status"], "needs_attention")
        self.assertEqual(failed["issues"], [
            {"cell_id": self.multi.id, "name": self.multi.name, "reason": "read_error"},
        ])

    def test_previous_inputs_remain_navigable_after_a_peer_fails_but_cannot_be_published(self):
        spec = self.analysis.spec
        _, peer, first = self._registered_sources()
        first.cycle_count = 45
        first.nominal_capacity_mah = 11
        self.db.commit()
        start = analysis_refresh.snapshot(self.db, spec)
        batch = analysis_refresh.RefreshBatch()
        batch.begin(self.db, [
            {"id": first.id, "cell_id": self.single.id, "hash": first.hash},
            {"id": peer.id, "cell_id": self.multi.id, "hash": peer.hash},
        ])
        try:
            analysis_refresh.retain_before_replacement(self.db, first)
            first.hash, first.cycle_count, first.nominal_capacity_mah = "d" * 64, 70, 22
            self.db.commit()
            request = SimpleNamespace(spec=spec, expected_source_revision=start["revision"])

            @analyses._stable_output(editor=True)
            def read_view(req, db):
                cell = db.get(Cell, self.single.id)
                hashes, sources = analysis_engine.cell_ordered_hashes(db, cell)
                self.assertEqual(hashes, ["c" * 64])
                self.assertEqual(sources[0].cycle_count, 45)
                self.assertEqual(analysis_engine.cell_nominal_capacity_mah(cell, {}), 11)
                self.assertFalse(analysis_engine.request_reparse_allowed(sources[0]))
                with patch.object(analysis_engine, "_bounded_source_stats", side_effect=AssertionError):
                    analysis_engine.source_status_badges(db, cell, sources)
                peer_hashes, _ = analysis_engine.cell_ordered_hashes(db, db.get(Cell, self.multi.id))
                self.assertEqual(peer_hashes, ["a" * 64, "b" * 64])

            read_view(request, self.db)
            self.assertNotIn("previous_sources", self.db.info)
        finally:
            batch.finish(self.db, {first.id})
        with sessionmaker(bind=self.database, expire_on_commit=False)() as reopened:
            previous = analysis_refresh.snapshot(reopened, spec, explain=True)
            self.assertTrue(previous["previous"])
            self.assertEqual(previous["maximum"], 45)
            self.assertEqual(previous["revision"], start["revision"])
            self.assertEqual(previous["status"], "needs_attention")
            read_view(request, reopened)
            with self.assertRaises(HTTPException):
                analyses.export_time_capacity_data(self.analysis.id, request, db=reopened)
            with self.assertRaises(HTTPException):
                write = SimpleNamespace(**vars(request), save_provenance=True)
                analyses.compute_analysis(self.analysis.id, write, db=reopened)
            self.assertIn("c" * 64, analysis_refresh.retained_hashes(reopened))
            with patch.object(cache_maintenance, "_source_file_state", return_value=(True, False)):
                labels = cache_maintenance._source_labels(reopened)
                self.assertFalse(labels["c" * 64]["source_available"])
                self.assertTrue(labels["d" * 64]["source_available"])
            with self.assertRaises(PermissionError):
                cache_maintenance.cleanup_offender(reopened, "scientific", "c" * 64, force=True)
            with patch.object(scanner, "_remove_replaced_cache") as cleanup:
                analysis_refresh.settle(reopened, {peer.id})
                cleanup.assert_called_once_with(reopened, "c" * 64, "")
            self.assertFalse(analysis_refresh.retained_hashes(reopened))
            self.assertEqual(analysis_refresh.snapshot(reopened, spec)["maximum"], 70)
            with self.assertRaises(HTTPException):
                read_view(request, reopened)

    def test_interactive_view_recomputes_complete_entries_and_withholds_publication(self):
        import json
        from app.models import ReplicateGroup, ReplicateGroupCell
        from app.services import cycles_compute

        self._registered_sources()
        self.db.add(ReplicateGroup(id=7, name="Pair"))
        self.db.add_all([ReplicateGroupCell(group_id=7, cell_id=i) for i in (self.single.id, self.multi.id)])
        self.db.commit()
        spec = analysis_engine.default_spec("Study")
        entries = [{"kind": "cell", "ref_id": self.single.id}, {"kind": "replicate_group", "ref_id": 7},
                   {"kind": "cell", "ref_id": 999, "label_override": "Deleted"}]
        spec["selection"]["entries"] = entries
        revision = analyses._require_ready(self.db, spec)
        request = analyses.ComputeRequest(spec=spec, expected_source_revision=revision, display_available=True)
        seen = []

        def compute(db, selected, *args, **kwargs):
            active = selected["selection"]["entries"]
            seen.append(active)
            if len(active) > 1:
                return {"badges": [{"kind": "cache_missing", "cell_id": self.multi.id}, {"kind": "missing_reference"}],
                        "series": ["unfinished"]}
            return {"badges": [{"kind": "source_offline", "cell_id": self.single.id}], "series": ["complete"]}

        # Exercise the actual revision guard, selection and publication paths.
        # The worker is synthetic, so use deterministic keys and avoid fetching
        # parser metadata for each of the five forced cache misses.
        def key(db, family, selected, *args, **kwargs):
            return "full" if len(selected["selection"]["entries"]) > 1 else "available"

        with (patch.object(analysis_engine, "canonical_cycling_capability", return_value=None),
              patch.object(analyses.analysis_cache, "result_key", key),
              patch.object(analyses.analysis_cache, "load_result_body", return_value=None),
              patch.object(analyses.analysis_cache, "load_result", return_value=None),
              patch.object(analyses.analysis_cache, "store_result") as store,
              patch.object(cycles_compute, "compute_cycles_miss", side_effect=compute)):
            result = json.loads(analyses.compute_analysis(self.analysis.id, request, self.db).body)
            self.assertEqual(seen, [entries, entries[:1]])
            self.assertEqual(result["series"], ["complete"])
            self.assertNotIn("data_signature", result)
            self.assertEqual([b["kind"] for b in result["badges"]],
                             ["source_offline", "sample_unavailable", "sample_unavailable"])
            self.assertEqual(result["badges"][1]["cell_id"], self.multi.id)
            self.assertEqual(result["badges"][2]["cell_name"], "Deleted")
            self.assertEqual(store.call_count, 1)
            self.assertEqual(store.call_args.args[:2], ("cycles", "available"))
            for option in ({"display_available": False}, {"save_provenance": True}, {"background": True}):
                with self.assertRaises(HTTPException) as exc:
                    analyses.compute_analysis(self.analysis.id, request.model_copy(update=option), self.db)
                self.assertEqual(exc.exception.status_code, 409)
            self.assertEqual(store.call_count, 1)

    def test_dcir_protocols_can_read_previous_revision_after_a_failed_update(self):
        from app.services import family_compute

        _, _, source = self._registered_sources()
        self.db.commit()
        spec = analysis_engine.default_spec("DCIR")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": self.single.id}]
        revision = analyses._require_ready(self.db, spec)
        batch = analysis_refresh.RefreshBatch()
        batch.begin(self.db, [{"id": source.id, "cell_id": self.single.id, "hash": source.hash}])
        batch.finish(self.db, set())
        request = analyses.DcirProtocolRequest(spec=spec, expected_source_revision=revision)
        with patch.object(family_compute, "dcir_protocol_candidates", return_value={"protocols": []}):
            self.assertEqual(analyses.get_dcir_protocols(self.analysis.id, request, self.db).status_code, 200)
            with self.assertRaises(HTTPException) as refused:
                analyses.get_dcir_protocols(self.analysis.id, request.model_copy(update={"expected_source_revision": None}), self.db)
            self.assertEqual(refused.exception.status_code, 409)
            self.assertEqual(refused.exception.detail["code"], "source_update_failed")

    def test_support_predicate_reports_only_multi_source_cells(self):
        detail = analysis_engine.protocol_analysis_guard(
            self.db,
            self.analysis.spec,
            "rate_capability",
        )
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["code"], "multi_source_protocol_mapping_required")
        self.assertEqual(detail["plot_family"], "rate_capability")
        self.assertEqual(
            detail["unsupported_cells"],
            [{"id": self.multi.id, "name": "Restarted cell", "source_count": 2}],
        )
        self.assertEqual(detail["supported_alternatives"], ["cycles", "time_capacity"])

    def test_steps_and_dcir_protocol_endpoints_fail_before_cache_or_recognition(self):
        with patch.object(analyses.analysis_cache, "result_key", side_effect=AssertionError("cache accessed")):
            for route, request in (
                (analyses.compute_steps_analysis, analyses.ComputeRequest()),
                (analyses.compute_dcir_analysis, analyses.ComputeRequest()),
                (analyses.get_dcir_protocols, analyses.DcirProtocolRequest()),
            ):
                with self.subTest(route=route.__name__):
                    with self.assertRaises(HTTPException) as context:
                        route(self.analysis.id, request, self.db)
                    self.assertEqual(context.exception.status_code, 422)
                    self.assertEqual(
                        context.exception.detail["code"],
                        "multi_source_protocol_mapping_required",
                    )

    def test_all_recognition_jobs_fail_without_opening_a_job(self):
        with patch.object(analyses.background_jobs, "create_job", side_effect=AssertionError("job opened")):
            for kind in ("steps", "dcir", "chargeability", "rate_capability"):
                with self.subTest(kind=kind):
                    with self.assertRaises(HTTPException) as context:
                        analyses.create_analysis_compute_job(
                            self.analysis.id,
                            analyses.AnalysisComputeJobCreate(kind=kind),
                            self.db,
                        )
                    self.assertEqual(context.exception.status_code, 422)
                    self.assertEqual(
                        context.exception.detail["plot_family"],
                        kind,
                    )

    def test_portable_export_fails_before_packaging_metadata_only_selection(self):
        source = self.multi.tests[0].file_links[0].file
        source.parse_status = "metadata_only"
        source.parse_error = "Canonical cycling rows are unavailable."
        source.header_meta = {"capabilities": {"canonical_cycling": False}}
        self.db.commit()

        with patch.object(
            analyses.tempfile,
            "NamedTemporaryFile",
            side_effect=AssertionError("portable packaging started"),
        ):
            with self.assertRaises(HTTPException) as context:
                analyses.export_portable_analysis(
                    self.analysis.id,
                    analyses.PortableExportRequest(),
                    self.db,
                )
        self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(context.exception.detail["code"], "canonical_cycling_unavailable")

    def test_warmup_does_not_enqueue_guarded_saved_plot(self):
        self.analysis.spec["saved_plots"] = [
            {"id": "steps-plot", "name": "Steps", "tab": "steps"}
        ]
        self.db.commit()
        coordinator = cache_maintenance.WarmupCoordinator()
        self.assertEqual(coordinator._tasks_for_analyses(self.db, [self.analysis]), [])

    def test_single_source_selection_remains_supported(self):
        spec = {
            "selection": {"entries": [{"kind": "cell", "ref_id": self.single.id}]}
        }
        for family in ("steps", "dcir", "chargeability", "rate_capability"):
            with self.subTest(family=family):
                self.assertIsNone(
                    analysis_engine.protocol_analysis_guard(self.db, spec, family)
                )


if __name__ == "__main__":
    unittest.main()
