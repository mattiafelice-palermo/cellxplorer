from __future__ import annotations

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import ActivityEvent, Analysis, Cell, ReplicateGroup, ReplicateGroupCell, SourceFile, Test, TestFile
from app.routers import analyses
from app.services import analysis_refresh, analysis_updates, background_jobs, cache_maintenance
from tests.db_template import copy_schema  # noqa: E402


class AnalysisUpdatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sqlite3

        # A fresh SQLite image and identity map for each test, with one
        # engine so the identical readiness queries compile only once.
        cls.engine = create_engine("sqlite://")
        cls.addClassCleanup(cls.engine.dispose)
        cls.factory = sessionmaker(bind=cls.engine, expire_on_commit=False)
        copy_schema(cls.engine, Base.metadata)
        with cls.engine.begin() as conn:
            conn.execute(Cell.__table__.insert(), [{"id": 1, "name": "Cell A"}, {"id": 2, "name": "Cell B"}])
            conn.execute(Analysis.__table__.insert(), [
                {"id": 1, "title": "Cycling", "spec": {}}, {"id": 2, "title": "Bump", "spec": {}}])
            conn.execute(Test.__table__.insert(), [
                dict(id=i, cell_id=i, name=f"internal {i}") for i in (1, 2)])
            conn.execute(SourceFile.__table__.insert(), [
                dict(id=i, hash=str(i) * 64, path=f"missing-{i}.ndax", filename=f"{i}.ndax",
                     size=10, ext="ndax", parse_status="parsed") for i in (1, 2)])
            conn.execute(TestFile.__table__.insert(), [
                dict(test_id=i, file_id=i, position=0) for i in (1, 2)])
        cls.seed = sqlite3.connect(":memory:")
        cls.addClassCleanup(cls.seed.close)
        with cls.engine.connect() as conn:
            conn.connection.driver_connection.backup(cls.seed)

    def setUp(self):
        with self.engine.connect() as conn:
            self.seed.backup(conn.connection.driver_connection)
        self.db = self.factory()
        self.addCleanup(self.db.close)

    def record(self, cell_id=1, source_id=1, titles=None, batch="first", cycles=5):
        analysis_updates.record_analysis_update(self.db, cell_id=cell_id, source_id=source_id,
            analysis_titles=titles if titles is not None else {1: "Cycling"}, batch_key=batch, added_cycles=cycles)
        self.db.commit()

    def read(self):
        with patch.object(cache_maintenance.warmup, "analysis_activity_states", return_value={}):
            return analysis_updates.list_analysis_updates(self.db)

    def _begin(self, *ids):
        batch = analysis_refresh.RefreshBatch()
        batch.begin(self.db, [{"id": i, "cell_id": i, "hash": self.db.get(SourceFile, i).hash} for i in ids])
        self.addCleanup(batch.finish, self.db, set(ids))
        return batch

    def test_first_notice_cannot_publish_half_of_a_two_cell_update(self):
        spec = {"selection": {"entries": [{"kind": "cell", "ref_id": i} for i in (1, 2)]}}
        analysis = self.db.get(Analysis, 1)
        analysis.spec = spec
        self.db.commit()
        first = self._begin(1, 2)
        self.db.get(SourceFile, 1).hash = "a" * 64
        self.record()
        notice = self.read()[0]["analyses"][0]
        self.assertEqual(notice["status"], "preparing_data")
        self.assertIsNone(notice["added_cycles"])
        req = SimpleNamespace(spec=spec)
        for endpoint, args in (
            (analyses.compute_time_capacity_analysis, (1, req)),
            (analyses.export_time_capacity_data, (1, req)),
            (analyses.time_capacity_figure_export_data, (1, req)),
            (analyses.export_portable_analysis, (1, SimpleNamespace())),
            (analyses.store_plot_artifact, (1, "plot", SimpleNamespace())),
            (analyses.update_analysis, (1, analyses.AnalysisUpdate(spec=spec, title="Unsafe"))),
        ):
            with self.subTest(endpoint=endpoint.__name__), self.assertRaises(HTTPException) as caught:
                endpoint(*args, db=self.db)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail["code"], "source_update_pending")
        from app.services import analysis_engine, cycles_compute, time_capacity_compute
        for service in (cycles_compute.compute_cycles_result, time_capacity_compute.compute_overview_result):
            with self.assertRaises(analysis_engine.CanonicalCyclingUnavailable):
                service(self.db, spec)
        self.db.refresh(analysis)
        self.assertEqual(analysis.title, "Cycling")
        second = self.db.get(SourceFile, 2)
        second.hash = "b" * 64
        second.cycle_count = 45
        self.db.commit()
        first.finish(self.db, {1, 2})
        self.assertEqual(self.read()[0]["analyses"][0]["status"], "ready")
        self.assertEqual(analysis_refresh.snapshot(self.db, spec)["maximum"], 45)

    def test_replicate_failure_survives_restart_and_retry_cannot_release_another_batch(self):
        self.db.add(ReplicateGroup(id=1, name="Pair"))
        self.db.add(ReplicateGroupCell(group_id=1, cell_id=2))
        self.db.commit()
        group = {"selection": {"entries": [{"kind": "replicate_group", "ref_id": 1}]}}
        unrelated = {"selection": {"entries": [{"kind": "cell", "ref_id": 1}]}}
        batch = self._begin(2)
        self.assertIsNone(analysis_refresh.snapshot(self.db, unrelated)["status"])
        self.assertEqual(analysis_refresh.snapshot(self.db, group)["status"], "preparing_data")
        batch.finish(self.db, set())
        with self.factory() as reopened:
            self.assertEqual(analysis_refresh.snapshot(reopened, group)["status"], "needs_attention")
            self.assertEqual(analysis_refresh.snapshot(reopened, group, explain=True)["issues"], [
                {"cell_id": 2, "name": "Cell B", "reason": "unfinished_update"},
            ])
        retry = self._begin(2)
        peer = self._begin(2)
        retry.finish(self.db, {2})
        self.assertEqual(analysis_refresh.snapshot(self.db, group)["status"], "preparing_data")
        peer.finish(self.db, {2})
        self.assertIsNone(analysis_refresh.snapshot(self.db, group)["status"])

    def test_older_request_finishing_after_a_second_update_cannot_publish(self):
        spec = {"selection": {"entries": [{"kind": "cell", "ref_id": 1}]}}
        start = analysis_refresh.snapshot(self.db, spec)["revision"]

        @analyses._stable_output
        def delayed(req, db):
            for digest in ("a", "b"):
                batch = self._begin(1)
                db.get(SourceFile, 1).hash = digest * 64
                db.commit()
                batch.finish(db, {1})
            return "obsolete"

        with self.assertRaises(HTTPException) as late:
            delayed(SimpleNamespace(spec=spec), self.db)
        self.assertEqual(late.exception.status_code, 409)
        with self.assertRaises(HTTPException) as stale:
            analyses.update_analysis(1, analyses.AnalysisUpdate(spec=spec, expected_source_revision=start), self.db)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertNotEqual(start, analyses._require_ready(self.db, spec))

    def test_worker_withheld_a_source_after_the_registration_was_ready(self):
        from app.services import analysis_engine

        # A local cache can be complete even when the network file is offline.
        analysis_refresh.require_complete({"badges": [{"kind": "source_offline"}]})
        for kind in ("cache_missing", "continuation_source_missing", "source_online_only", "missing_reference"):
            result = {"badges": [{"kind": kind}], "cell_traces": [{"cycle": [1, 2, 3]}]}
            with self.assertRaises(analysis_engine.CanonicalCyclingUnavailable) as caught:
                analysis_refresh.require_complete(result)
            self.assertEqual(caught.exception.detail["code"], "source_data_incomplete")

    def test_interactive_view_recomputes_complete_entries_and_withholds_publication(self):
        import json
        from app.services import cycles_compute

        self.db.add(ReplicateGroup(id=7, name="Pair"))
        self.db.add_all([ReplicateGroupCell(group_id=7, cell_id=i) for i in (1, 2)])
        self.db.commit()
        spec = analyses.engine.default_spec("Study")
        entries = [{"kind": "cell", "ref_id": 1}, {"kind": "replicate_group", "ref_id": 7},
                   {"kind": "cell", "ref_id": 999, "label_override": "Deleted"}]
        spec["selection"]["entries"] = entries
        revision = analyses._require_ready(self.db, spec)
        request = analyses.ComputeRequest(spec=spec, expected_source_revision=revision, display_available=True)
        seen = []

        def compute(db, selected, *args, **kwargs):
            active = selected["selection"]["entries"]
            seen.append(active)
            if len(active) > 1:
                return {"badges": [{"kind": "cache_missing", "cell_id": 2}, {"kind": "missing_reference"}],
                        "series": ["unfinished"]}
            return {"badges": [{"kind": "source_offline", "cell_id": 1}], "series": ["complete"]}

        with (patch.object(analyses.analysis_cache, "load_result_body", return_value=None),
              patch.object(analyses.analysis_cache, "load_result", return_value=None),
              patch.object(analyses.analysis_cache, "store_result") as store,
              patch.object(cycles_compute, "compute_cycles_miss", side_effect=compute)):
            result = json.loads(analyses.compute_analysis(1, request, self.db).body)
            self.assertEqual(seen, [entries, entries[:1]])
            self.assertEqual(result["series"], ["complete"])
            self.assertNotIn("data_signature", result)
            self.assertEqual([b["kind"] for b in result["badges"]],
                             ["source_offline", "sample_unavailable", "sample_unavailable"])
            self.assertEqual(result["badges"][1]["cell_id"], 2)
            self.assertEqual(result["badges"][2]["cell_name"], "Deleted")
            self.assertEqual(store.call_count, 1)
            for option in ({"display_available": False}, {"save_provenance": True}, {"background": True}):
                with self.assertRaises(HTTPException) as exc:
                    analyses.compute_analysis(1, request.model_copy(update=option), self.db)
                self.assertEqual(exc.exception.status_code, 409)
            self.assertEqual(store.call_count, 1)

    def test_dcir_protocols_can_read_previous_revision_after_a_failed_update(self):
        from app.services import family_compute

        spec = analyses.engine.default_spec("DCIR")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": 1}]
        revision = analyses._require_ready(self.db, spec)
        self._begin(1).finish(self.db, set())
        request = analyses.DcirProtocolRequest(spec=spec, expected_source_revision=revision)
        with patch.object(family_compute, "dcir_protocol_candidates", return_value={"protocols": []}):
            self.assertEqual(analyses.get_dcir_protocols(1, request, self.db).status_code, 200)
            with self.assertRaises(HTTPException):
                analyses.get_dcir_protocols(1, request.model_copy(update={"expected_source_revision": None}), self.db)

    def test_check_only_releases_failed_update_only_for_a_matching_checksum(self):
        from app.routers import library

        spec = {"selection": {"entries": [{"kind": "cell", "ref_id": 1}]}}
        self._begin(1).finish(self.db, set())
        with (patch.object(library, "_source_check_jobs", {}),
              patch.object(library, "_latest_source_check_job_id", None),
              patch.object(library, "_next_source_check_job_id", 1),
              patch.object(library, "SessionLocal", self.factory),
              patch.object(library, "_JobThread") as thread,
              patch.object(library, "_source_check_worker") as check):
            for hashed, expected in ((False, "needs_attention"), (True, None)):
                check.return_value = {"id": 1, "location_status": "online", "hashed": hashed, "hash": "1" * 64}
                job = library.start_source_check_job(self.db, cell_ids=[1], include_complete=True)
                self.addCleanup(background_jobs.clear_jobs)
                opts = thread.call_args.kwargs
                opts["target"](*opts.get("args", ()), **opts.get("kwargs", {}))
                self.assertEqual(library._source_check_job_snapshot(job["id"])["status"], "completed")
                self.assertEqual(analysis_refresh.snapshot(self.db, spec)["status"], expected)

    def test_refinement_requires_complete_inputs_even_with_an_unchanged_overview(self):
        import json

        spec = analyses.engine.default_spec("Detail")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": 1}]
        spec["computation"]["time_capacity"] = {"x_axis": "time", "display_mode": "consecutive"}
        request = analyses.TimeCapacityRefinementRequest(
            spec=spec, viewport_x_min=0, viewport_x_max=10, cycle_start=1, cycle_end=3,
            request_generation="zoom", expected_source_revision=analyses._require_ready(self.db, spec))
        missing = {"badges": [{"kind": "continuation_source_missing"}], "cell_traces": []}
        complete = {"badges": [], "cell_traces": [{"cycle": [1, 2, 3]}]}
        # Both requests target one known overview. Check its exact identity
        # survives the retry and is never attached to the incomplete result.
        with (patch.object(analyses.analysis_cache, "time_capacity_keys", return_value=("source", "overview")),
              patch.object(analyses.engine, "compute_time_capacity", side_effect=[missing, complete])):
            with self.assertRaises(HTTPException) as caught:
                analyses.refine_time_capacity_analysis(1, request, self.db)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail["code"], "source_data_incomplete")
            self.assertNotIn("overview_data_signature", missing)
            result = json.loads(analyses.refine_time_capacity_analysis(1, request, self.db).body)
        self.assertEqual(result["overview_data_signature"], "overview")
        self.assertEqual(result["data_signature"], "overview")
        self.assertEqual(result["source_data_signature"], "source")
        self.assertEqual(result["request_generation"], "zoom")
        self.assertEqual(result["cell_traces"], complete["cell_traces"])

    def test_provisional_checks_cannot_create_or_clear_an_offline_failure(self):
        for participants in ((1,), (1, 2)):  # offline before or after the first adoption
            batch = self._begin(*participants)
            batch.finish(self.db, {1}, confirmed={1})
            self.assertEqual(analysis_refresh.blocked_cells(self.db), {})
        cancelled = self._begin(1, 2)
        cancelled.finish(self.db, {1}, confirmed={1, 2})
        retry = self._begin(1, 2)
        retry.finish(self.db, {1}, confirmed={1})
        with self.factory() as reopened:
            self.assertEqual(analysis_refresh.blocked_cells(reopened), {2: "needs_attention"})

    def test_split_body_requires_evidence_and_reuses_only_verified_legacy_results(self):
        import gzip
        import json
        from app.services import analysis_cache as cache

        with tempfile.TemporaryDirectory() as temp, patch.object(cache, "_RESULTS", Path(temp)):
            old = "a" * 64
            key = cache._PUBLICATION + old
            path = cache._result_path("cycles", old)
            path.parent.mkdir(parents=True)
            data = {"data_signature": old, "rows": [1, 2, 3]}
            path.write_bytes(gzip.compress(cache._json_bytes(data)))
            meta = cache._sidecar_path("cycles", old)
            for raw in (None, b"", b"{}", b"\xff", b'{"badges":null}', b'{"badges":[{}]}',
                        b'{"badges":[{"kind":"cache_missing"}]}',
                        b'{"badges":[{"kind":"protocol_mapping_cache_missing"}]}'):
                if raw is not None:
                    meta.write_bytes(raw)
                self.assertIsNone(cache.load_result_body("cycles", key))
                self.assertIsNone(cache.load_result("cycles", key))
            meta.write_bytes(b'{"badges":[]}')
            self.assertEqual(cache.load_result("cycles", key)["data_signature"], key)
            body, badges = cache.load_result_body("cycles", key)
            self.assertEqual(json.loads(body), {**data, "data_signature": key})
            self.assertEqual(badges, [])
            meta.unlink()
            path.write_bytes(gzip.compress(cache._json_bytes({**data, "badges": []})))
            self.assertEqual(cache.load_result("cycles", key)["data_signature"], key)

    def test_export_rejects_an_image_from_before_completeness_validation(self):
        from app.services import analysis_cache as cache, portable_analysis

        plot = {"id": "p", "tab": "cycles"}
        analysis = self.db.get(Analysis, 1)
        analysis.spec = {"saved_plots": [plot], "selection": {"entries": []}}
        signature = cache.saved_plot_data_signature(self.db, analysis, plot)
        view = {**plot, "data_signature": signature.removeprefix(cache._PUBLICATION)}
        with self.assertRaises(HTTPException) as stale:
            portable_analysis._validate_portable_view_identity(self.db, analysis, view)
        self.assertEqual(stale.exception.status_code, 409)
        view["data_signature"] = signature
        portable_analysis._validate_portable_view_identity(self.db, analysis, view)

    def test_missing_raw_cannot_turn_protocol_filters_into_negative_matches(self):
        from app.services import analysis_engine as engine

        source, cell = self.db.get(SourceFile, 1), self.db.get(Cell, 1)
        for mode, exists in (("only", False), ("excluded", True)):
            badges = []
            with (patch.object(engine.cache, "load_raw_columns", return_value=None),
                  patch.object(engine.cache, "raw_path", return_value=SimpleNamespace(exists=lambda: exists))):
                engine._protocol_cycle_sets([source], [{"segment": 0}], {source.hash: "v"},
                                            {0: {mode: {1}}}, {"badge_keys": set()}, badges, cell)
            with self.assertRaises(engine.CanonicalCyclingUnavailable):
                analysis_refresh.require_complete({"badges": badges})
        badges = []
        engine.record_missing_raw(cell, badges)
        with self.assertRaises(engine.CanonicalCyclingUnavailable):
            analysis_refresh.require_complete({"badges": badges})

    def test_revision_bound_default_uses_stitched_extent_despite_stale_three_cycle_hint(self):
        import json
        from app.services import analysis_engine as engine, time_capacity_compute

        spec = engine.default_spec("Window")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": 1}]
        spec["computation"]["time_capacity"] = {"cycle_start": 1, "cycle_end": 3}
        revision = analyses._require_ready(self.db, spec)
        plan = SimpleNamespace(complete=True, segments=[{"cycle_end": 50}])

        def compute(db, resolved, *args, **kwargs):
            settings = resolved["computation"]["time_capacity"]
            return {"window": [settings["cycle_start"], settings["cycle_end"]]}

        def read(**kwargs):
            req = analyses.ComputeRequest(spec=spec, expected_source_revision=revision, **kwargs)
            return json.loads(analyses.compute_time_capacity_analysis(1, req, self.db).body)

        with (patch.object(engine.time_capacity_path, "build_time_capacity_stitch_plan", return_value=plan),
              patch.object(engine.analysis_cycle_pairing, "needs_cycle_check", return_value=False),
              patch.object(time_capacity_compute, "compute_time_capacity_miss", compute),
              patch.object(analyses.analysis_cache, "load_result_body", return_value=None),
              patch.object(analyses.analysis_cache, "load_result", return_value=None),
              patch.object(analyses.analysis_cache, "store_result")):
            first = read(default_window={"latest": 30, "maximum": 3})
            subset = read()
        self.assertEqual(first["window"], [21, 50])
        self.assertEqual(first["resolved_window"], {"start": 21, "end": 50})
        self.assertEqual(subset["window"], [1, 3])
        self.assertNotIn("resolved_window", subset)

        req = analyses.TimeCapacityFigureExportRequest(
            spec=spec, expected_source_data_signature="superseded-overview", max_points_per_cell=1000)
        with patch.object(time_capacity_compute, "compute_figure_rows", return_value={"cell_traces": []}) as rows:
            with self.assertRaises(HTTPException) as changed:
                analyses.time_capacity_figure_export_data(1, req, self.db)
            self.assertEqual(changed.exception.status_code, 409)
            rows.assert_not_called()
            req.expected_source_data_signature = analyses.analysis_cache.time_capacity_data_signature(
                self.db, spec, None, use_current_versions=False)
            analyses.time_capacity_figure_export_data(1, req, self.db)
            rows.assert_called_once()

    def test_programmed_extent_keeps_a_real_three_cycle_run_and_its_continuation(self):
        spec = {"selection": {"entries": [{"kind": "cell", "ref_id": 1}]}}
        self.db.get(SourceFile, 1).cycle_count = 3
        self.db.commit()
        self.assertEqual(analysis_refresh.snapshot(self.db, spec)["maximum"], 3)
        tail = SourceFile(id=3, hash="3" * 64, path="tail.ndax", filename="tail.ndax", size=1,
                          ext="ndax", cycle_count=9, parse_status="parsing")
        self.db.add_all([tail, TestFile(test_id=1, file_id=3, position=1)])
        self.db.commit()
        self.assertEqual(analysis_refresh.snapshot(self.db, spec)["status"], "preparing_data")
        tail.parse_status = "parsed"
        self.db.commit()
        self.assertEqual(analysis_refresh.snapshot(self.db, spec)["maximum"], 12)

    def test_batch_deduplicates_cells_sources_and_analysis_membership(self):
        self.record(titles={1: "Cycling", 2: "Bump"})
        self.record(cell_id=2, source_id=2, cycles=8)
        self.record(titles={1: "Cycling", 2: "Bump"})
        notice, = self.read()
        self.assertEqual(notice["cell_count"], 2)
        self.assertEqual(notice["analyses"][0]["cell_ids"], [1, 2])
        self.assertEqual(notice["analyses"][0]["added_cycles"], 13)
        self.assertEqual(notice["analyses"][1]["added_cycles"], 5)

    def test_separate_runs_never_merge_and_survive_session_restart(self):
        self.record()
        self.record(batch="second")
        self.db.close()
        self.db = self.factory()
        self.addCleanup(self.db.close)
        notices = self.read()
        self.assertEqual(len(notices), 2)
        self.assertGreater(notices[0]["id"], notices[1]["id"])

    def test_unknown_delta_omits_partial_total(self):
        self.record()
        self.record(cell_id=2, source_id=2, cycles=None)
        self.assertIsNone(self.read()[0]["analyses"][0]["added_cycles"])

    def test_unreferenced_update_creates_no_notice(self):
        self.record(titles={})
        self.assertEqual(self.read(), [])

    def test_status_tracks_data_preparation_error_rename_and_removal(self):
        self.record()
        source = self.db.get(SourceFile, 1)
        source.parse_status = "pending"
        self.db.commit()
        self.assertEqual(self.read()[0]["analyses"][0]["status"], "preparing_data")
        source.parse_status = "error"
        self.db.commit()
        self.assertEqual(self.read()[0]["analyses"][0]["status"], "needs_attention")
        source.parse_status = "parsed"
        self.db.get(Analysis, 1).title = "Renamed"
        self.db.commit()
        self.assertEqual(self.read()[0]["analyses"][0]["title"], "Renamed")
        self.db.delete(self.db.get(Analysis, 1))
        self.db.commit()
        row = self.read()[0]["analyses"][0]
        self.assertEqual(row["status"], "removed")
        self.assertEqual(row["title"], "Cycling")

    def test_invalidation_emits_only_for_new_source_data(self):
        self.db.get(Analysis, 1).spec = {"selection": {"entries": [{"kind": "cell", "ref_id": 1}]}}
        self.db.commit()
        with patch.object(cache_maintenance.analysis_cache, "delete_analysis_artifacts"):
            for reason in ("cell_edit", "source_order_changed", "continuation_detached"):
                cache_maintenance.invalidate_cell_dependents(self.db, 1, queue_warmup=False, reason=reason)
            self.assertEqual(self.db.query(ActivityEvent).filter(ActivityEvent.action == analysis_updates.ACTION).count(), 0)
            cache_maintenance.invalidate_cell_dependents(self.db, 1, queue_warmup=False, reason="continuation_attached")
            self.db.commit()
            self.assertEqual(len(self.read()), 1)

    def test_cheap_read_never_probes_caches(self):
        self.record()
        with patch.object(cache_maintenance.analysis_cache, "saved_plot_data_signature", side_effect=AssertionError("Cache probe")):
            self.assertEqual(self.read()[0]["analyses"][0]["status"], "ready")
        self.assertEqual(len(analysis_updates.list_analysis_updates(self.db, limit=0)), 1)

    def test_detached_source_detected_even_when_original_remains(self):
        self.db.add(SourceFile(id=3, hash="3" * 64, path="tail.ndax", filename="tail.ndax", size=1, ext="ndax", parse_status="parsed"))
        self.db.flush()
        link = TestFile(test_id=1, file_id=3, position=1)
        self.db.add(link)
        analysis_updates.record_analysis_update(self.db, cell_id=1, source_id=3, source_ids=[1, 3], analysis_titles={1: "Cycling"})
        self.db.commit()
        self.assertEqual(self.read()[0]["analyses"][0]["status"], "ready")
        self.db.delete(link)
        self.db.commit()
        self.assertEqual(self.read()[0]["analyses"][0]["status"], "changed_since_update")

    def test_all_task_outcomes_survive_processing_detail_cap(self):
        coordinator = cache_maintenance.WarmupCoordinator()
        tasks = [{"id": f"1:p{i}:1", "analysis_id": 1, "analysis_title": "Cycling", "plot_id": f"p{i}", "plot_title": "Plot", "expected_data_signature": "signature"} for i in range(205)]
        coordinator._tasks = tasks
        coordinator._job_id = background_jobs.create_job(kind="cache_warmup", title="Cache", description="Preparing", total=len(tasks), items=coordinator._job_items(tasks))
        try:
            with patch.object(coordinator, "_is_current", return_value=True), patch.object(cache_maintenance.analysis_cache, "load_latest_thumbnail", return_value=b"image"), patch.object(cache_maintenance.analysis_cache, "store_prepared_marker"):
                for task in tasks:
                    coordinator.next_task(self.db)
                    coordinator.complete(task["id"], status="ready", detail=None, error=None, db=self.db)
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "ready")
            self.assertLessEqual(len(background_jobs.get_job(coordinator._job_id)["items"]), 200)
        finally:
            background_jobs.clear_jobs()

    def test_latest_generation_and_foreground_ready_override_old_failure(self):
        coordinator = cache_maintenance.WarmupCoordinator()
        coordinator._tasks = [{"id": "old", "analysis_id": 1, "plot_id": "p", "activity_state": "failed"}, {"id": "new", "analysis_id": 1, "plot_id": "p"}]
        coordinator._next_index = 1
        coordinator._job_id = background_jobs.create_job(kind="cache_warmup", title="Cache", description="Preparing", total=2, items=[])
        try:
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "refreshing")
            coordinator.foreground_ready(1, "p")
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "ready")
            self.assertIsNone(coordinator.next_task(self.db))
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "ready")
            coordinator._tasks[-1]["activity_state"] = "skipped"
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "needs_attention")
            coordinator._tasks[-1]["activity_state"] = "superseded"
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "changed_since_update")
        finally:
            background_jobs.clear_jobs()

    def test_current_queue_paused_failed_and_ready_states(self):
        coordinator = cache_maintenance.WarmupCoordinator()
        background_jobs.clear_jobs()
        try:
            coordinator._tasks = [{"id": "1:p:1", "analysis_id": 1}]
            coordinator._job_id = background_jobs.create_job(kind="cache_warmup", title="Cache", description="Preparing", total=1,
                                                            items=[{"id": "1:p:1", "label": "Plot", "status": "queued"}])
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "refreshing")
            background_jobs.update_job(coordinator._job_id, status="paused")
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "paused")
            background_jobs.update_item(coordinator._job_id, "1:p:1", status="failed")
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "needs_attention")
            background_jobs.update_item(coordinator._job_id, "1:p:1", status="ready")
            self.assertEqual(coordinator.analysis_activity_states({1})[1], "ready")
        finally:
            background_jobs.clear_jobs()


class RecipeSaveTests(unittest.TestCase):
    def test_configuration_only_save_preserves_provenance_and_export_guard(self):
        # Exercise the route boundary without loading the scientific engine.
        # The two-Cell notice test above exercises the real pending batch.
        from datetime import datetime
        from unittest.mock import Mock

        row = SimpleNamespace(id=1, title="Original", folder_id=None, modified_at=datetime(2026, 1, 1),
                              provenance={"calc_version": "prior"}, spec={})
        db = Mock(info={})
        db.get.return_value = row
        plot = {"id": "p", "tab": "cycles", "name": "Edited", "presentation": {"cycles_x_axis": "fec"}}
        edit = analyses.AnalysisUpdate(configuration_only=True, expected_modified_at=row.modified_at.isoformat(),
                                       title="Renamed", spec={"saved_plots": [plot]})
        pending = HTTPException(409, detail={"code": "source_update_pending"})
        with (patch.object(analyses, "analysis_name_exists", return_value=False),
              patch.object(analyses, "engine", SimpleNamespace(now_iso=lambda: "2026-01-02", CanonicalCyclingUnavailable=RuntimeError)),
              patch.object(analyses, "analysis_dict", return_value={}),
              patch.object(analyses, "_require_ready", side_effect=pending) as require):
            analyses.update_analysis(1, edit, db)
            db.commit.assert_called_once()
            require.assert_not_called()
            self.assertEqual(row.title, "Renamed")
            self.assertEqual(row.spec["saved_plots"], [plot])
            self.assertEqual(row.provenance, {"calc_version": "prior"})
            with self.assertRaises(HTTPException) as conflict:
                analyses.update_analysis(1, edit, db)
            self.assertEqual(conflict.exception.detail["code"], "analysis_changed")
            for endpoint, args in (
                (analyses.export_time_capacity_data, (1, SimpleNamespace(spec=row.spec))),
                (analyses.export_portable_analysis, (1, SimpleNamespace())),
                (analyses.store_plot_artifact, (1, "p", SimpleNamespace())),
                (analyses.update_analysis, (1, analyses.AnalysisUpdate(
                    spec=row.spec, configuration_only=True, expected_source_revision="older"))),
            ):
                with self.subTest(endpoint=endpoint.__name__), self.assertRaises(HTTPException) as blocked:
                    endpoint(*args, db=db)
                self.assertIs(blocked.exception, pending)
            db.commit.assert_called_once()

    def test_obsolete_previous_plot_route_is_absent(self):
        self.assertFalse(any("/previous-plot/" in route.path for route in analyses.router.routes))


if __name__ == "__main__":
    unittest.main()
