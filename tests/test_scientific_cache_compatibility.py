"""Compatible Neware upgrades reuse bytes; BioLogic invalidation stays scoped."""
from __future__ import annotations
from backend.app.services.filesystem_cleanup import TemporaryDirectory

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import SourceFile
from app.services import analysis_cache, analysis_engine, background_jobs, cache, calc, parsing, reader_identity, scanner
from app.services.scientific_cache_compatibility import compatible_calculation_versions
from tests.test_time_capacity_derived import derived_frame
from tests.db_template import copy_schema  # noqa: E402


class ScientificCacheCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sequence = 0
        self.patcher = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                                    poolclass=StaticPool)
        copy_schema(self.engine, Base.metadata)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        scanner._capacity_backfill_running = False
        scanner._capacity_backfill_job_id = None
        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)

    def seed(self, ext, versions=("1.6.4",)):
        self.sequence += 1
        path = self.root / f"source-{self.sequence}-{ext}-{'-'.join(versions)}.{ext}"
        path.write_bytes(path.name.encode())
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        parser = parsing.current_parser_identity_for_extension(ext)
        raw = derived_frame()
        cache._publish_optimized_raw(raw, cache.raw_path(file_hash, parser), parser)
        cycles = calc.per_cycle(raw)
        for version in versions:
            cycles.to_parquet(cache.cycles_path(file_hash, parser, version), index=False)
        # Represent an old, fully valid prepared cache without changing its science.
        cache.prepare_time_capacity_derived(file_hash, parser)
        if "1.6.5" not in versions:
            current_payload = cache.time_capacity_derived_path(file_hash, parser)
            current_index = cache.time_capacity_derived_index_path(file_hash, parser)
            old_index = cache.time_capacity_derived_index_path(file_hash, parser, "1.6.4")
            data = json.loads(current_index.read_text(encoding="utf-8"))
            data["calc_version"] = "1.6.4"
            current_payload.replace(cache.time_capacity_derived_path(file_hash, parser, "1.6.4"))
            current_index.unlink()
            old_index.write_text(json.dumps(data), encoding="utf-8")
        source = SourceFile(hash=file_hash, path=str(path), filename=path.name,
                            size=path.stat().st_size, ext=ext, parser_version=parser,
                            parse_status="parsed", capacity_summary_status="ready",
                            location_status="online")
        with self.factory() as db:
            db.add(source)
            db.commit()
        return source, cycles

    def snapshot(self, source):
        directory = cache.raw_path(source.hash, source.parser_version).parent
        return {p.name: (p.read_bytes(), p.stat().st_ino) for p in directory.iterdir()}

    def forbid_rebuild(self):
        stack = ExitStack()
        for owner, name in [(parsing, "parse_timeseries"), (calc, "per_cycle"),
                            (cache, "_write_atomic"), (cache, "_publish_optimized_raw"),
                            (cache.time_capacity_derived, "phase_capacity")]:
            stack.enter_context(patch.object(owner, name, side_effect=AssertionError(f"unexpected {name}")))
        return stack

    def test_existing_neware_artifacts_are_reused_in_place_at_either_version(self):
        # All nine source/version fixtures describe the same input rows.
        # Reuse only the calculation during seeding, never during admission.
        frame = derived_frame()
        summary = calc.per_cycle(frame)

        def fixture_summary(raw):
            pd.testing.assert_frame_equal(raw, frame)
            return summary.copy()

        for ext in ("nda", "ndax", "xlsx"):
            for versions in (("1.6.4",), ("1.6.5",), ("1.6.4", "1.6.5")):
                with self.subTest(ext=ext, versions=versions):
                    with patch.object(calc, "per_cycle", fixture_summary):
                        source, expected = self.seed(ext, versions)
                    before = self.snapshot(source)
                    with self.forbid_rebuild(), patch.object(parsing.neware_excel, "is_supported_workbook", return_value=True):
                        self.assertTrue(scanner._has_current_scientific_cache(source))
                        self.assertFalse(scanner._needs_raw_layout_preparation(source))
                        self.assertFalse(scanner._needs_time_capacity_derived_preparation(source))
                        self.assertFalse(scanner._needs_identity_bring_forward(source))
                        pd.testing.assert_frame_equal(cache.load_cycles(source.hash, source.parser_version, "1.6.5"), expected)
                        pd.testing.assert_frame_equal(cache.build_write_behind(source.hash, source.path), expected)
                        self.assertTrue(cache.build(source.hash, source.path)["cached"])
                        self.assertEqual(cache.schedule_build(source.hash, source.path)["status"], "ready")
                        self.assertFalse(cache.prepare_time_capacity_derived(source.hash, source.parser_version)["prepared"])
                        selected = cache.load_time_capacity_derived(source.hash, source.parser_version, [2], ["phase_code", "phase_capacity_mah"])
                        self.assertEqual(selected.record_index.tolist(), [4, 5, 6, 7])
                        # Reopen the existing current NDAX fixture across the plot
                        # schema transition, then once more at the same schema.
                        if ext == "ndax" and versions == (cache.CALC_VERSION,):
                            for schema in (20, 21, 21):
                                cache.clear_raw_layout_index_cache()
                                with patch.dict(analysis_cache.RESULT_SCHEMA_VERSIONS, time_capacity=schema):
                                    self.assertTrue(cache.build(source.hash, source.path)["cached"])
                            with self.assertLogs(cache.logger, "DEBUG") as records:
                                missing = cache.load_raw_columns(source.hash, source.parser_version, ["cycle", "optional"])
                            self.assertIsNone(missing)
                            self.assertIn("missing columns ['optional']", records.output[-1])
                            self.assertNotIn(str(self.root), records.output[-1])
                    self.assertEqual(self.snapshot(source), before)

    def test_startup_does_not_queue_compatible_sources_even_after_biologic_upgrade(self):
        sources = [self.seed(ext)[0] for ext in ("ndax", "xlsx")]
        before = {source.id: self.snapshot(source) for source in sources}
        bumped = parsing.SourceFormatDescriptor(parsing.FORMAT_BIOLOGIC_MPR,
                                                frozenset({".mpr"}), "gcpl999cpocv1")
        with (self.forbid_rebuild(), patch.object(scanner, "SessionLocal", self.factory),
              patch.dict(parsing._FORMAT_DESCRIPTORS, {parsing.FORMAT_BIOLOGIC_MPR: bumped}),
              patch.object(scanner.threading, "Thread") as thread):
            result = scanner.start_capacity_summary_backfill()
            self.assertEqual(result["total"], 0)
            thread.assert_not_called()
        self.assertEqual({source.id: self.snapshot(source) for source in sources}, before)

    def test_exact_cycles_take_precedence_and_unknown_versions_never_alias(self):
        source, expected = self.seed("ndax", ("1.6.4", "1.6.5"))
        old = expected.copy()
        old["charge_capacity_mah"] = -123.0
        old.to_parquet(cache.cycles_path(source.hash, source.parser_version, "1.6.4"), index=False)
        with self.forbid_rebuild():
            pd.testing.assert_frame_equal(cache.load_cycles(source.hash, source.parser_version, "1.6.5"), expected)
            self.assertFalse(cache.has_cycles(source.hash, source.parser_version, "1.6.6"))
            self.assertIsNone(cache.load_cycles(source.hash, source.parser_version, "1.6.6"))
            self.assertFalse(cache.has_cycles("f" * 64, source.parser_version, "1.6.5"))
            self.assertFalse(cache.has_cycles(source.hash, "nb:changed:r1", "1.6.5"))

    def test_biologic_and_unknown_formats_never_reuse_old_calculations(self):
        for parser in ("bm:gcpl18cpocv1:r1", "bm:gcpl18cpocv1:r1:p1", "legacy", "nx:test:r1", "nb::r1"):
            self.assertEqual(compatible_calculation_versions(parser, "1.6.5"), ("1.6.5",))
            file_hash = hashlib.sha256(parser.encode()).hexdigest()
            target = cache.cycles_path(file_hash, parser, "1.6.4")
            target.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"cycle": [1]}).to_parquet(target)
            self.assertFalse(cache.has_cycles(file_hash, parser, "1.6.5"))
            self.assertIsNone(cache.load_cycles(file_hash, parser, "1.6.5"))

    def test_bad_preferred_prepared_cache_can_use_valid_equivalent_without_publication(self):
        source, expected = self.seed("xlsx")
        current = cache.time_capacity_derived_path(source.hash, source.parser_version)
        current_index = cache.time_capacity_derived_index_path(source.hash, source.parser_version)
        current.write_bytes(b"incomplete payload")
        current_index.write_text("{}", encoding="utf-8")
        before = self.snapshot(source)
        with self.forbid_rebuild():
            self.assertTrue(cache.time_capacity_derived_is_current(source.hash, source.parser_version))
            self.assertFalse(cache.prepare_time_capacity_derived(source.hash, source.parser_version)["prepared"])
            selected = cache.load_time_capacity_derived(source.hash, source.parser_version, [2], ["phase_code"])
            self.assertEqual(selected.record_index.tolist(), [4, 5, 6, 7])
            pd.testing.assert_frame_equal(cache.load_cycles(source.hash, source.parser_version, "1.6.4"), expected)
        self.assertEqual(self.snapshot(source), before)

    def test_prepared_compatibility_does_not_accept_mismatched_metadata_or_raw(self):
        for field, value in (("calc_version", "1.6.3"), ("parser_version", "nx:999:r1"),
                             ("raw_shape_fingerprint", "changed"), ("raw_layout_version", 999)):
            with self.subTest(field=field):
                source, _ = self.seed("ndax", ("1.6.4",))
                path = cache.time_capacity_derived_index_path(source.hash, source.parser_version, "1.6.4")
                original = path.read_text(encoding="utf-8")
                metadata = json.loads(original)
                metadata[field] = value
                path.write_text(json.dumps(metadata), encoding="utf-8")
                self.assertFalse(cache.time_capacity_derived_is_current(source.hash, source.parser_version))
                self.assertIsNone(cache.load_time_capacity_derived(source.hash, source.parser_version, [1], ["phase_code"]))
                path.write_text(original, encoding="utf-8")

    def test_biologic_upgrade_changes_only_affected_source_selection_and_result_keys(self):
        neware, _ = self.seed("ndax")
        mpr = SourceFile(hash="e" * 64, path="unopened.mpr", filename="unopened.mpr", size=1,
                         ext="mpr", parser_version=parsing.current_parser_identity_for_extension("mpr"),
                         parse_status="parsed", capacity_summary_status="ready", location_status="online")
        with self.factory() as db:
            db.add(mpr)
            db.commit()
        from app.models import Cell
        cell = Cell(id=7, name="sample")
        unit = {"cell": cell, "entry_kind": "cell", "entry_ref_id": 7, "label": "sample",
                "group_id": None, "group_name": None}
        def key(source):
            with (patch.object(analysis_engine, "resolve_selection", return_value=([unit], [])),
                  patch.object(analysis_engine, "preload_cell_sources"),
                  patch.object(analysis_engine, "load_scalar_metadata", return_value={7: {}}),
                  patch.object(analysis_engine, "cell_ordered_hashes", return_value=([source.hash], [source]))):
                return analysis_cache.result_key(object(), "cycles", {}, None, use_current_versions=True)
        before_neware, before_mpr = key(neware), key(mpr)
        bumped = parsing.SourceFormatDescriptor(parsing.FORMAT_BIOLOGIC_MPR,
                                                frozenset({".mpr"}), "gcpl999cpocv1")
        with patch.dict(parsing._FORMAT_DESCRIPTORS, {parsing.FORMAT_BIOLOGIC_MPR: bumped}):
            self.assertEqual(key(neware), before_neware)
            self.assertNotEqual(key(mpr), before_mpr)
            self.assertFalse(scanner._needs_identity_bring_forward(neware))
            self.assertTrue(scanner._needs_identity_bring_forward(mpr))
            with (patch.object(scanner, "SessionLocal", self.factory),
                  patch.object(scanner.threading, "Thread")):
                result = scanner.start_capacity_summary_backfill()
                self.assertEqual(result["total"], 1)
                self.assertEqual([item["id"] for item in background_jobs.get_job(result["id"])["items"]], [str(mpr.id)])


class OnlineOnlyIdentityBringForwardTests(unittest.TestCase):
    """Spec 131 review H1: the gcpl22 -> gcpl23 bump never downloads an online-only
    BioLogic source, and such a source (or one on an offline share) keeps rendering
    from its registered, science-equivalent cache."""

    setUp = ScientificCacheCompatibilityTests.setUp

    def seed_registered_predecessor(self, *, exists: bool = True):
        current = parsing.current_parser_identity_for_extension("mpr")
        previous = reader_identity.science_equivalent_predecessor_identity(current)
        self.assertIsNotNone(previous)
        self.sequence += 1
        path = self.root / f"cv-source-{self.sequence}.mpr"
        if exists:
            path.write_bytes(path.name.encode())
        file_hash = hashlib.sha256(path.name.encode()).hexdigest()
        raw = derived_frame()
        cache._publish_optimized_raw(raw, cache.raw_path(file_hash, previous), previous)
        cycles = calc.per_cycle(raw)
        cycles.to_parquet(cache.cycles_path(file_hash, previous, cache.CALC_VERSION), index=False)
        source = SourceFile(hash=file_hash, path=str(path), filename=path.name, size=len(path.name),
                            ext="mpr", parser_version=previous, parse_status="parsed",
                            capacity_summary_status="ready", location_status="online")
        if exists:
            # Registration records the file's stat (review round 5, H1 relies on it).
            stat = path.stat()
            source.observed_size = stat.st_size
            source.observed_mtime_ns = stat.st_mtime_ns
        with self.factory() as db:
            db.add(source)
            db.commit()
        return source, current, previous, cycles

    def test_predecessor_is_only_the_display_only_gcpl_bump(self):
        current = parsing.current_parser_identity_for_extension("mpr")
        self.assertIn("gcpl23", current)
        self.assertEqual(reader_identity.science_equivalent_predecessor_identity(current),
                         current.replace("gcpl23", "gcpl22", 1))
        self.assertEqual(reader_identity.science_equivalent_predecessor_identity(current + ":p1"),
                         current.replace("gcpl23", "gcpl22", 1) + ":p1")
        for other in ("bm:gcpl22cpocv1:r1", "bm:gcpl999cpocv1:r1", "nb:1:r1", "legacy", None):
            self.assertIsNone(reader_identity.science_equivalent_predecessor_identity(other))

    def test_startup_never_brings_an_online_only_source_forward(self):
        source, _current, previous, _cycles = self.seed_registered_predecessor()
        self.assertTrue(scanner._needs_identity_bring_forward(source))
        with (patch.object(scanner, "SessionLocal", self.factory),
              patch.object(scanner.cloud_files, "path_cloud_only", return_value=True),
              patch.object(scanner.threading, "Thread") as thread):
            result = scanner.start_capacity_summary_backfill()
        self.assertEqual(result["total"], 0)
        thread.assert_not_called()
        # A local source still is.
        scanner._capacity_backfill_running = False
        with (patch.object(scanner, "SessionLocal", self.factory),
              patch.object(scanner.cloud_files, "path_cloud_only", return_value=False),
              patch.object(scanner.threading, "Thread")):
            self.assertEqual(scanner.start_capacity_summary_backfill()["total"], 1)
        with self.factory() as db:
            self.assertEqual(db.get(SourceFile, source.id).parser_version, previous)

    def test_startup_never_stats_a_network_source_for_the_online_only_check(self):
        """Review round 2 (L1): the pre-filter runs on the startup thread and in
        the prepare request; a network path is left to the background worker."""
        from app.services import network_paths

        source, _current, _previous, _cycles = self.seed_registered_predecessor()

        def refuse_stat(path):
            raise AssertionError(f"network source stat'ed synchronously: {path}")

        with (network_paths.treat_as_network(self.root),
              patch.object(scanner, "SessionLocal", self.factory),
              patch.object(scanner.cloud_files, "path_cloud_only", side_effect=refuse_stat),
              patch.object(scanner.threading, "Thread")):
            result = scanner.start_capacity_summary_backfill()
        # Still brought forward; the worker checks it off the request thread.
        self.assertEqual(result["total"], 1)
        self.assertEqual([item["id"] for item in background_jobs.get_job(result["id"])["items"]], [str(source.id)])

    def test_preparation_worker_skips_an_online_only_file_without_reading_it(self):
        source, _current, previous, _cycles = self.seed_registered_predecessor()
        background_jobs.clear_jobs()
        job_id = background_jobs.create_job(kind="scientific_preparation", title="t", description="d",
                                            total=1, items=[{"id": source.id, "label": source.filename}])
        with self.factory() as db:
            source_job = scanner._load_capacity_source_job(db, source.id, job_id, False)
            self.assertFalse(source_job["allow_online_only"])
            with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True),
                  patch.object(cache, "build", side_effect=AssertionError("online-only file read")),
                  patch.object(parsing, "compute_hash", side_effect=AssertionError("online-only file read"))):
                result = scanner._prepare_capacity_source_worker(source_job)
            self.assertTrue(result["online_only"])
            self.assertIn("online only", result["error"])
            self.assertEqual(scanner._apply_capacity_source_result(db, job_id, source_job, result), (0, 0))
            row = db.get(SourceFile, source.id)
            self.assertEqual((row.parser_version, row.location_status, row.capacity_summary_status, row.parse_error),
                             (previous, "online", "ready", None))
        item = background_jobs.get_job(job_id)["items"][0]
        self.assertEqual(item["status"], "skipped")

    def test_skipped_online_only_source_gets_its_earlier_summary_state_back(self):
        """Review round 2 (L5): the job's "pending" mark never outlives a skip,
        so an "error" summary does not turn into a "pending" one for ever."""
        source, _current, _previous, _cycles = self.seed_registered_predecessor()
        with self.factory() as db:
            db.get(SourceFile, source.id).capacity_summary_status = "error"
            db.commit()
        background_jobs.clear_jobs()
        with (patch.object(scanner, "SessionLocal", self.factory),
              patch.object(scanner.cloud_files, "path_cloud_only", return_value=False),
              patch.object(scanner.threading, "Thread")):
            result = scanner.start_capacity_summary_backfill()
        job_id = result["id"]
        try:
            with self.factory() as db:
                self.assertEqual(db.get(SourceFile, source.id).capacity_summary_status, "pending")
                source_job = scanner._load_capacity_source_job(db, source.id, job_id, False)
                with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True),
                      patch.object(cache, "build", side_effect=AssertionError("online-only file read"))):
                    worker_result = scanner._prepare_capacity_source_worker(source_job)
                self.assertTrue(worker_result["online_only"])
                scanner._apply_capacity_source_result(db, job_id, source_job, worker_result)
                self.assertEqual(db.get(SourceFile, source.id).capacity_summary_status, "error")
        finally:
            scanner._capacity_prior_summary_status.clear()
            scanner._capacity_backfill_running = False

    def test_unpinned_renders_keep_using_the_registered_equivalent_cache(self):
        for exists in (True, False):  # online-only placeholder, or a source on an offline share
            # Review round 2 (L6): the file that is there is an online-only placeholder.
            with self.subTest(exists=exists),                     patch.object(scanner.cloud_files, "stat_cloud_only", return_value=exists):
                source, current, previous, cycles = self.seed_registered_predecessor(exists=exists)
                self.assertEqual(reader_identity.usable_parser_identity(source), previous)
                versions = analysis_engine.resolve_source_parser_versions([source], None, 1, True)
                self.assertEqual(versions[source.hash], previous)
                refs = analysis_engine.current_source_refs([source])
                self.assertEqual(refs[0].parser_version, previous)
                stitched, _segments, missing = analysis_engine.stitch.stitch_cycles(refs, cache.CALC_VERSION)
                self.assertEqual(missing, [])
                self.assertEqual(len(stitched), len(cycles))
                # Once the current cache exists, the current identity wins.
                raw = derived_frame()
                cache._publish_optimized_raw(raw, cache.raw_path(source.hash, current), current)
                self.assertEqual(reader_identity.usable_parser_identity(source), current)

    def test_a_local_readable_source_is_read_again_at_the_current_identity(self):
        """Review round 2 (L6): the earlier reading is kept only for a file that
        cannot be read now without a download; a local file is read again, and
        an online-only one too once Download without asking is on."""
        source, current, previous, _cycles = self.seed_registered_predecessor()
        with patch.object(scanner.cloud_files, "stat_cloud_only", return_value=False):
            self.assertEqual(reader_identity.usable_parser_identity(source), current)
        with self.factory() as db:
            row = db.get(SourceFile, source.id)
            with patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True):
                self.assertEqual(reader_identity.usable_parser_identity(row), previous)
                scanner.cloud_files.set_auto_download(db, True)
                db.commit()
                self.assertEqual(reader_identity.usable_parser_identity(row), current)

    def test_request_paths_never_stat_an_offline_or_network_source(self):
        """Review round 3 (M1): an offline source keeps the earlier reading and
        a network source is decided without a stat. Review round 6 (M1, a
        deliberate change of the round-3 decision): a network source keeps the
        earlier reading whatever its stored status, `online` included."""
        from app.services import network_paths

        source, current, previous, _cycles = self.seed_registered_predecessor()
        no_stat = patch.object(analysis_engine.source_location, "stat_or_none",
                               side_effect=AssertionError("source stat on a request path"))
        source.location_status = "offline"
        with no_stat:
            for _ in range(3):
                self.assertEqual(reader_identity.usable_parser_identity(source), previous)
                versions = analysis_engine.resolve_source_parser_versions([source], None, 1, True)
                self.assertEqual(versions[source.hash], previous)
                self.assertEqual(analysis_engine.current_source_refs([source])[0].parser_version, previous)
        with network_paths.treat_as_network(self.root), no_stat:
            for status, expected in (("offline", previous), ("changed", previous), ("online", previous)):
                source.location_status = status
                for _ in range(3):
                    self.assertEqual(reader_identity.usable_parser_identity(source), expected, status)
        # A local, online source still pays its one stat (round 2, L6).
        source.location_status = "online"
        with patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True):
            self.assertEqual(reader_identity.usable_parser_identity(source), previous)

    def test_a_changed_or_unconfirmed_local_source_keeps_the_registered_reading(self):
        """Review round 5 (H1): a local file is read again at the current
        identity only while it is `online` and its stat is the registered one."""
        source, current, previous, cycles = self.seed_registered_predecessor()
        path = Path(source.path)
        with patch.object(scanner.cloud_files, "stat_cloud_only", return_value=False):
            self.assertEqual(reader_identity.usable_parser_identity(source), current)
            for status in ("changed", "changing"):
                source.location_status = status
                self.assertEqual(reader_identity.usable_parser_identity(source), previous, status)
                refs = analysis_engine.current_source_refs([source])
                stitched, _segments, missing = analysis_engine.stitch.stitch_cycles(refs, cache.CALC_VERSION)
                self.assertEqual((missing, len(stitched)), ([], len(cycles)))
            # Online, but the bytes moved since the last check: a check decides, not the render.
            source.location_status = "online"
            path.write_bytes(path.read_bytes() + b"appended")
            self.assertEqual(reader_identity.usable_parser_identity(source), previous)
            # Online with no recorded stat: not known to be the registered file.
            stat = path.stat()
            source.observed_size, source.observed_mtime_ns = None, None
            self.assertEqual(reader_identity.usable_parser_identity(source), previous)
            source.size = source.observed_size = stat.st_size
            source.observed_mtime_ns = stat.st_mtime_ns
            self.assertEqual(reader_identity.usable_parser_identity(source), current)

    def test_no_fallback_for_other_identities_or_without_a_registered_cache(self):
        source, current, previous, _cycles = self.seed_registered_predecessor()
        source.parser_version = current.replace("gcpl23", "gcpl21", 1)
        self.assertEqual(reader_identity.usable_parser_identity(source), current)
        source.parser_version = previous
        cache.raw_path(source.hash, previous).unlink()
        self.assertEqual(reader_identity.usable_parser_identity(source), current)



class RequestPathReparseTests(unittest.TestCase):
    """Review round 5: a render never turns a changed source into a parse error
    (H1) and never downloads an online-only file to rebuild a missing cache (L4)."""

    setUp = ScientificCacheCompatibilityTests.setUp

    def seed_cell(self):
        from app.models import Cell, Test, TestFile
        from tests.biologic_mpr_fixture import (
            CELL_217_LIKE_HOLDS, CELL_217_LIKE_INTERVALS, encode_gcpl_log, gcpl_cv_hold_rows,
            gcpl_cv_hold_settings, write_gcpl_mpr,
        )

        self.sequence += 1
        path = write_gcpl_mpr(
            self.root / f"cell-{self.sequence}.mpr",
            gcpl_cv_hold_rows(CELL_217_LIKE_HOLDS, interval_s=CELL_217_LIKE_INTERVALS, discharge_rows=0),
            settings_payload=gcpl_cv_hold_settings(len(CELL_217_LIKE_HOLDS), discharge=False),
            log_payload=encode_gcpl_log(ole_timestamp=45000.0 + self.sequence),
            include_log=True,
        )
        db = self.factory()
        self.addCleanup(db.close)
        source = scanner.ingest_path(db, path, parse_now=True)
        cell = Cell(name=f"cell {self.sequence}")
        test = Test(name="internal", cell=cell)
        db.add_all([cell, test, TestFile(test=test, file=source, position=0)])
        db.commit()
        return db, cell, source, path

    def registered_at_predecessor(self, source):
        """A library registered before the gcpl22 -> gcpl23 bump: caches and registration at gcpl22."""
        import shutil

        current = source.parser_version
        previous = reader_identity.science_equivalent_predecessor_identity(current)
        shutil.copy(cache.raw_path(source.hash, current), cache.raw_path(source.hash, previous))
        shutil.copy(cache.cycles_path(source.hash, current), cache.cycles_path(source.hash, previous))
        for item in list(cache.raw_path(source.hash, current).parent.iterdir()):
            if "gcpl23" in item.name:
                item.unlink()
        self.assertFalse(cache.raw_path(source.hash, current).exists())
        self.assertTrue(cache.raw_path(source.hash, previous).exists())
        source.parser_version = previous
        return current, previous

    def compute(self, db, cell, *, cloud_only=False):
        spec = analysis_engine.default_spec("probe")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id}]
        with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=cloud_only),
              patch.object(scanner, "parse_file", wraps=scanner.parse_file) as parse_file):
            result = analysis_engine.compute(db, spec, None)
        return result, parse_file

    def test_a_changed_local_source_renders_from_the_registered_cache(self):
        for scenario in ("changed", "changing", "online, bytes moved"):
            with self.subTest(scenario=scenario):
                db, cell, source, path = self.seed_cell()
                _current, previous = self.registered_at_predecessor(source)
                with open(path, "ab") as handle:
                    handle.write(b"\0" * 16)
                if scenario == "online, bytes moved":
                    source.location_status = "online"  # its recorded stat is the registered file's
                else:
                    stat = path.stat()
                    source.location_status = scenario
                    source.observed_size, source.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
                db.commit()
                result, parse_file = self.compute(db, cell)
                parse_file.assert_not_called()
                db.refresh(source)
                self.assertEqual((source.parse_status, source.capacity_summary_status, source.parser_version),
                                 ("parsed", "ready", previous))
                kinds = {badge["kind"] for badge in result["badges"]}
                self.assertNotIn("continuation_source_missing", kinds)
                self.assertNotIn("cache_missing", kinds)
                self.assertIn("newer_parser", kinds)
                self.assertTrue(result["cell_series"])

    def test_an_online_network_source_that_grew_renders_from_the_registered_cache(self):
        """Review round 6 (M1): a network source stored as `online` whose file grew
        since its last check renders from its gcpl22 cache: no reparse on the
        request thread (which would hash over SMB and mark the source an error)."""
        from app.services import network_paths

        db, cell, source, path = self.seed_cell()
        _current, previous = self.registered_at_predecessor(source)
        source.location_status = "online"
        db.commit()
        with open(path, "ab") as handle:
            handle.write(b"\0" * 16)
        no_stat = patch.object(analysis_engine.source_location, "stat_or_none",
                               side_effect=AssertionError("source stat on a request path"))
        with network_paths.treat_as_network(self.root):
            with no_stat:
                self.assertEqual(reader_identity.usable_parser_identity(source), previous)
            result, parse_file = self.compute(db, cell)
        parse_file.assert_not_called()
        db.refresh(source)
        self.assertEqual((source.parse_status, source.capacity_summary_status, source.parser_version,
                          source.location_status),
                         ("parsed", "ready", previous, "online"))
        kinds = {badge["kind"] for badge in result["badges"]}
        self.assertNotIn("continuation_source_missing", kinds)
        self.assertNotIn("cache_missing", kinds)
        self.assertIn("newer_parser", kinds)
        self.assertTrue(result["cell_series"])

    def test_a_render_never_downloads_an_online_only_file_to_rebuild_its_cache(self):
        db, cell, source, _path = self.seed_cell()
        cache.remove_hash_cache(source.hash)
        self.assertFalse(cache.raw_path(source.hash, source.parser_version).exists())
        result, parse_file = self.compute(db, cell, cloud_only=True)
        parse_file.assert_not_called()
        badges = [badge for badge in result["badges"] if badge["kind"] == "source_online_only"]
        self.assertEqual([badge["file"] for badge in badges], [source.filename])
        self.assertIn("Download without asking", badges[0]["detail"])
        self.assertNotIn("path", badges[0])
        db.refresh(source)
        self.assertEqual(source.parse_status, "parsed")
        # With Download without asking on, the render reads it as before.
        scanner.cloud_files.set_auto_download(db, True)
        db.commit()
        result, parse_file = self.compute(db, cell, cloud_only=True)
        parse_file.assert_called_once()
        self.assertNotIn("source_online_only", {badge["kind"] for badge in result["badges"]})
        # A local file is read as before.
        cache.remove_hash_cache(source.hash)
        scanner.cloud_files.set_auto_download(db, False)
        db.commit()
        _result, parse_file = self.compute(db, cell, cloud_only=False)
        parse_file.assert_called_once()

    def test_chargeability_rate_capability_and_preview_paths_use_the_same_guard(self):
        from app.routers import library, replicates
        from app.services import chargeability, rate_capability

        for module in (chargeability, rate_capability):
            source_text = Path(module.__file__).read_text(encoding="utf-8")
            self.assertIn("engine.request_reparse_allowed(source, cell, badges)", source_text)
        for module in (library, replicates):
            self.assertIn("request_reparse_allowed(", Path(module.__file__).read_text(encoding="utf-8"))
        db, cell, source, _path = self.seed_cell()
        source.parse_status = "error"
        db.commit()
        cache.remove_hash_cache(source.hash)
        with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True),
              patch.object(scanner, "parse_file", side_effect=AssertionError("online-only file read"))):
            replicates.cell_cycle_frame(db, cell)


class ContinuationInspectionBumpTests(unittest.TestCase):
    """Review round 7 (H1): inspecting a Cell's source chain after the gcpl22 -> gcpl23
    bump uses the registered science-equivalent cache, never schedules a build that
    would download an online-only file, and never reads a network file's header on
    the request thread."""

    setUp = ScientificCacheCompatibilityTests.setUp
    seed_cell = RequestPathReparseTests.seed_cell
    registered_at_predecessor = RequestPathReparseTests.registered_at_predecessor

    def inspect_chain(self, db, cell, *, cloud_only=False):
        from app.routers import files

        no_header = patch.object(parsing, "parser_identity",
                                 side_effect=AssertionError("source header read on the request thread"))
        with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=cloud_only),
              no_header,
              patch.object(cache, "schedule_build", wraps=cache.schedule_build) as schedule_build,
              patch.object(cache, "build", side_effect=AssertionError("cache build of the source"))):
            result = files.inspect_cell_continuation_sources(cell.id, files.ContinuationInspectRequest(sources=[]), db)
        return result, schedule_build

    def test_an_online_only_or_network_source_at_the_predecessor_is_complete_without_a_build(self):
        from app.services import network_paths

        for scenario in ("online only", "network", "local", "changed"):
            with self.subTest(scenario=scenario):
                db, cell, source, path = self.seed_cell()
                _current, previous = self.registered_at_predecessor(source)
                if scenario == "changed":
                    with open(path, "ab") as handle:
                        handle.write(b"\0" * 16)
                    source.location_status = "changed"
                db.commit()
                if scenario == "network":
                    with network_paths.treat_as_network(self.root):
                        result, schedule_build = self.inspect_chain(db, cell)
                else:
                    result, schedule_build = self.inspect_chain(db, cell, cloud_only=scenario == "online only")
                schedule_build.assert_not_called()
                self.assertTrue(result["inspection_complete"], result)
                [entry] = result["sources"]
                self.assertEqual(entry["inspection_status"], "ready")
                self.assertIsNotNone(entry["last_measurement"])
                db.refresh(source)
                self.assertEqual((source.parse_status, source.parser_version), ("parsed", previous))

    def test_an_online_only_source_with_no_cache_is_not_downloaded(self):
        db, cell, source, _path = self.seed_cell()
        cache.remove_hash_cache(source.hash)
        result, schedule_build = self.inspect_chain(db, cell, cloud_only=True)
        schedule_build.assert_not_called()
        [entry] = result["sources"]
        self.assertEqual(entry["inspection_status"], "error")
        self.assertEqual(entry["source_error_kind"], "online_only")
        self.assertIn("Download without asking", entry["inspection_error"])
        self.assertFalse(result["inspection_complete"])
        # Download without asking on: the build is scheduled, keyed on the stored identity.
        scanner.cloud_files.set_auto_download(db, True)
        db.commit()
        _result, schedule_build = self.inspect_chain_allowing_build(db, cell, cloud_only=True)
        schedule_build.assert_called_once()
        self.assertEqual(schedule_build.call_args.kwargs.get("parser_identity"), source.parser_version)

    def inspect_chain_allowing_build(self, db, cell, *, cloud_only=None):
        from app.routers import files

        with ExitStack() as stack:
            if cloud_only is not None:
                stack.enter_context(patch.object(scanner.cloud_files, "stat_cloud_only", return_value=cloud_only))
            stack.enter_context(patch.object(parsing, "parser_identity",
                           side_effect=AssertionError("source header read on the request thread")))
            schedule_build = stack.enter_context(
                patch.object(cache, "schedule_build", return_value={"status": "started", "error": None}))
            result = files.inspect_cell_continuation_sources(cell.id, files.ContinuationInspectRequest(sources=[]), db)
        return result, schedule_build

    def test_a_network_source_with_no_cache_is_built_in_the_background_without_a_header_read(self):
        from app.services import network_paths

        db, cell, source, _path = self.seed_cell()
        cache.remove_hash_cache(source.hash)
        stat_calls = patch.object(scanner.cloud_files, "stat_cloud_only",
                                  side_effect=AssertionError("online-only check of a network path"))
        with network_paths.treat_as_network(self.root), stat_calls:
            result, schedule_build = self.inspect_chain_allowing_build(db, cell)
        schedule_build.assert_called_once()
        self.assertEqual(schedule_build.call_args.kwargs.get("parser_identity"), source.parser_version)
        self.assertEqual(result["sources"][0]["inspection_status"], "pending")

    def test_folder_tracking_attach_is_not_held_back_by_the_bump(self):
        """The watcher's chain inspection is complete at once, so a new file is not
        marked attach_failed ("still preparing") and burns no retry."""
        from datetime import datetime, timedelta, timezone

        from app.models import CellFolderWatch, CellFolderWatchCandidate
        from app.routers import files
        from app.services import cell_folder_watch, import_inspection

        db, cell, source, path = self.seed_cell()
        self.registered_at_predecessor(source)
        db.commit()
        watch = CellFolderWatch(cell=cell, folder_path=str(self.root), enabled=True, pattern_kind="glob",
                                pattern="*.mpr", extensions=["mpr"], source_formats=[],
                                ordering_rule="filename")
        db.add(watch)
        db.commit()
        new_path = self.root / "cell-zz-next.mpr"
        new_path.write_bytes(b"next part")
        stat = new_path.stat()
        inspection = import_inspection.FileInspection(
            path=str(new_path), filename=new_path.name, size=stat.st_size, mtime_ns=stat.st_mtime_ns,
            ext="mpr", hash="f" * 64, metadata={},
        )
        real_existing = files._continuation_existing_source

        def staged(draft, _db, *, existing_test_id, input_order):
            # A ready staged file after the existing one (its own inspection is not under test).
            existing = real_existing(source.test_link, existing_test_id=existing_test_id, input_order=0)
            return {**existing, "key": draft.staged_name, "kind": "staged", "source_file_id": None,
                    "filename": new_path.name, "source_path": str(new_path), "hash": "f" * 64,
                    "input_order": input_order, "linked_test_id": None, "inspection_status": "ready"}

        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        with (patch.object(scanner.cloud_files, "stat_cloud_only",
                           side_effect=lambda value: getattr(value, "st_size", None) == source.size),
              patch.object(cache, "build", side_effect=AssertionError("cache build of the source")),
              patch.object(import_inspection, "inspect_file", return_value=inspection),
              patch.object(files, "_continuation_staged_source", side_effect=staged),
              patch.object(files, "attach_cell_continuations") as attach):
            for offset in (0, 1):
                cell_folder_watch.run_folder_watch_pass(
                    db, monitor_enabled=True, automation_paused=False, stability_seconds=0,
                    retry_count=3, now=now + timedelta(seconds=offset),
                )
        candidates = db.query(CellFolderWatchCandidate).all()
        self.assertEqual([(c.status, c.message) for c in candidates], [])
        attach.assert_called_once()


class ReviewRoundEightTests(unittest.TestCase):
    """Review round 8: worker results check sources in the owner (H1), one
    notice per cause (L1) and MCP source times at the inspection identity (L2)."""

    setUp = ScientificCacheCompatibilityTests.setUp
    seed_cell = RequestPathReparseTests.seed_cell
    registered_at_predecessor = RequestPathReparseTests.registered_at_predecessor

    def seed_cells(self, count):
        from app.models import Cell, CellMetadata, Test, TestFile
        from tests.biologic_mpr_fixture import (
            CELL_217_LIKE_HOLDS, CELL_217_LIKE_INTERVALS, encode_gcpl_log, gcpl_cv_hold_rows,
            gcpl_cv_hold_settings, write_gcpl_mpr,
        )

        db = self.factory()
        self.addCleanup(db.close)
        cells, sources = [], []
        for index in range(count):
            path = write_gcpl_mpr(
                self.root / f"multi-{index}.mpr",
                gcpl_cv_hold_rows(CELL_217_LIKE_HOLDS, interval_s=CELL_217_LIKE_INTERVALS, discharge_rows=0),
                settings_payload=gcpl_cv_hold_settings(len(CELL_217_LIKE_HOLDS), discharge=False),
                log_payload=encode_gcpl_log(ole_timestamp=46000.0 + index),
                include_log=True,
            )
            source = scanner.ingest_path(db, path, parse_now=True)
            cell = Cell(name=f"multi {index}")
            test = Test(name="internal", cell=cell)
            db.add_all([cell, test, TestFile(test=test, file=source, position=0),
                        CellMetadata(cell=cell, key="active_mass_mg", value="10"),
                        CellMetadata(cell=cell, key="nominal_capacity_mah", value="1")])
            db.commit()
            cells.append(cell)
            sources.append(source)
        spec = analysis_engine.default_spec("multi")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id} for cell in cells]
        return db, cells, sources, spec

    def worker_result(self, db, spec):
        from types import SimpleNamespace
        from app.services import analysis_family_workers, time_capacity_workers

        class InProcessPool:
            def submit(self, function, job):
                value = function(job)
                return SimpleNamespace(result=lambda timeout=None: value)

        context = analysis_engine.build_analysis_request_context(db, spec, None, use_current_versions=False)
        with (patch.object(time_capacity_workers, "_ready_pool", return_value=InProcessPool()),
              patch.object(scanner.cloud_files, "stat_cloud_only", return_value=False)):
            result = analysis_family_workers.try_compute_family(
                db, spec, None, family="cycles", request_context=context,
            )
        self.assertIsNotNone(result, "the worker path must run for this many Cells")
        return result

    def serial_result(self, db, spec):
        context = analysis_engine.build_analysis_request_context(db, spec, None, use_current_versions=False)
        with patch.object(scanner.cloud_files, "stat_cloud_only", return_value=False):
            return analysis_engine.compute(db, spec, None, request_context=context)

    @staticmethod
    def availability(result):
        return sorted(
            (badge["kind"], badge.get("cell_id"), badge.get("file"), badge.get("path"))
            for badge in result["badges"]
            if badge["kind"] in {"source_offline", "source_changed"}
        )

    def test_h1_worker_and_serial_results_agree_on_online_sources(self):
        db, _cells, _sources, spec = self.seed_cells(4)
        worker = self.worker_result(db, spec)
        serial = self.serial_result(db, spec)
        self.assertEqual(self.availability(worker), [])
        self.assertEqual(self.availability(worker), self.availability(serial))
        self.assertEqual(len(worker["cell_series"]), 4)

    def test_h1_worker_path_resets_a_found_offline_source_and_keeps_findings(self):
        db, cells, sources, spec = self.seed_cells(4)
        sources[0].location_status = "offline"  # its file is back with its registered stat
        sources[1].location_status = "changed"
        db.commit()
        worker = self.worker_result(db, spec)
        db.refresh(sources[0])
        self.assertEqual(sources[0].location_status, "online")
        self.assertEqual(self.availability(worker),
                         [("source_changed", cells[1].id, sources[1].filename, None)])
        serial = self.serial_result(db, spec)
        self.assertEqual(self.availability(worker), self.availability(serial))
        # A file that is really gone is marked offline by the owner, with its path.
        missing = Path(sources[2].path)
        missing.rename(missing.with_suffix(".away"))
        worker = self.worker_result(db, spec)
        db.refresh(sources[2])
        self.assertEqual(sources[2].location_status, "offline")
        self.assertIn(("source_offline", cells[2].id, sources[2].filename, sources[2].path),
                      self.availability(worker))
        self.assertEqual(self.availability(worker), self.availability(self.serial_result(db, spec)))

    def kinds(self, result):
        return [badge["kind"] for badge in result["badges"]]

    def test_l1_an_online_only_source_without_cache_has_one_notice(self):
        db, cell, source, _path = self.seed_cell()
        cache.remove_hash_cache(source.hash)
        result, parse_file = RequestPathReparseTests.compute(self, db, cell, cloud_only=True)
        parse_file.assert_not_called()
        kinds = self.kinds(result)
        self.assertEqual(kinds.count("source_online_only"), 1)
        self.assertNotIn("continuation_source_missing", kinds)
        self.assertNotIn("cache_missing", kinds)
        spec = analysis_engine.default_spec("probe")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id}]
        with (patch.object(scanner.cloud_files, "stat_cloud_only", return_value=True),
              patch.object(scanner, "parse_file", side_effect=AssertionError("online-only file read"))):
            timecap = analysis_engine.compute_time_capacity(db, spec, None)
        kinds = self.kinds(timecap)
        self.assertEqual(kinds.count("source_online_only"), 1)
        self.assertNotIn("continuation_source_missing", kinds)
        self.assertNotIn("cache_missing", kinds)

    def test_l1_a_missing_source_without_cache_never_promises_recompute(self):
        db, cell, source, path = self.seed_cell()
        cache.remove_hash_cache(source.hash)
        path.rename(path.with_suffix(".away"))
        result, parse_file = RequestPathReparseTests.compute(self, db, cell)
        parse_file.assert_not_called()
        kinds = self.kinds(result)
        self.assertIn("source_offline", kinds)
        self.assertEqual(kinds.count("continuation_source_missing"), 1)
        self.assertNotIn("cache_missing", kinds)

    def test_l2_mcp_source_times_use_the_registered_predecessor_cache(self):
        from app.services import mcp_sources

        db, _cell, source, _path = self.seed_cell()
        current = source.parser_version
        ready = mcp_sources.source_timing(source)
        self.assertEqual(ready["times"], "ready")
        raw = cache.load_raw(source.hash, current)
        _current, previous = self.registered_at_predecessor(source)
        # A library registered by the earlier reader has that reader's layout index too.
        cache._publish_optimized_raw(raw, cache.raw_path(source.hash, previous), previous)
        self.assertIsNotNone(cache.try_load_raw_layout_index(source.hash, previous))
        self.assertEqual(reader_identity.inspection_parser_identity(source), previous)
        self.assertNotEqual(previous, current)
        self.assertEqual(mcp_sources.source_timing(source), ready)


class ReviewRoundNineTests(unittest.TestCase):
    """Review round 9: bounded request-path source stats (M2) and the identity
    Steps and DCIR read (L1)."""

    setUp = ScientificCacheCompatibilityTests.setUp
    seed_cell = RequestPathReparseTests.seed_cell
    registered_at_predecessor = RequestPathReparseTests.registered_at_predecessor
    seed_cells = ReviewRoundEightTests.seed_cells
    worker_result = ReviewRoundEightTests.worker_result
    serial_result = ReviewRoundEightTests.serial_result
    availability = staticmethod(ReviewRoundEightTests.availability)

    def test_m2_network_source_stats_are_bounded_and_keep_the_stored_status(self):
        import threading
        import time

        from app.services import network_paths

        db, cells, sources, spec = self.seed_cells(4)
        sources[0].location_status = "offline"  # on the share, file present: not stat'ed, stays offline
        sources[1].location_status = "changed"  # its stat never answers: keeps the changed notice
        db.commit()
        blocked = {sources[1].path, sources[2].path}
        release = threading.Event()
        self.addCleanup(release.set)
        real_stat = analysis_engine.source_location.stat_or_none
        stated: list[str] = []

        def slow_stat(path):
            stated.append(str(path))
            if str(path) in blocked and threading.current_thread().name.startswith("source-stat"):
                release.wait(20)
                return None  # had it answered, the source would have gone offline
            return real_stat(path)

        expected = [
            ("source_changed", cells[1].id, sources[1].filename, None),
            ("source_offline", cells[0].id, sources[0].filename, sources[0].path),
        ]
        with (network_paths.treat_as_network(self.root),
              patch.object(analysis_engine, "SOURCE_STAT_BUDGET_SECONDS", 0.3),
              patch.object(analysis_engine.source_location, "stat_or_none", side_effect=slow_stat)):
            for name, compute in (("worker", self.worker_result), ("serial", self.serial_result)):
                with self.subTest(path=name):
                    stated.clear()
                    started = time.monotonic()
                    result = compute(db, spec)
                    self.assertLess(time.monotonic() - started, 15.0, "no request waits on a blocked stat")
                    self.assertEqual(sorted(self.availability(result)), sorted(expected))
                    self.assertNotIn(sources[0].path, stated)
                    db.expire_all()
                    self.assertEqual([db.get(type(item), item.id).location_status for item in sources],
                                     ["offline", "changed", "online", "online"])

    def test_p5_plots_of_one_opening_share_each_network_stat(self):
        """Spec 132.3 P5: three plots opened together stat each network source
        once; a source check, update or status change makes the next one ask."""
        from types import SimpleNamespace

        from app.services import network_paths, source_location

        paths = [str(Path(self.root) / f"p5-{index}.ndax") for index in range(3)]
        for path in paths:
            Path(path).write_bytes(b"x")
        files = [SimpleNamespace(path=path, location_status="online") for path in paths]
        real_stat = source_location.stat_or_none
        stated: list[str] = []

        def counting_stat(path):
            stated.append(str(path))
            return real_stat(path)

        source_location.forget_recent_stats()
        self.addCleanup(source_location.forget_recent_stats)
        with (network_paths.treat_as_network(self.root),
              patch.object(source_location, "stat_or_none", side_effect=counting_stat)):
            for _plot in range(3):
                stats = analysis_engine._bounded_source_stats(files, analysis_engine.SourceStatBudget())
                self.assertEqual([stat.st_size for stat in stats], [1, 1, 1])
            self.assertEqual(sorted(stated), sorted(paths))

            source_location.forget_recent_stats()  # a source check started or ended
            Path(paths[0]).write_bytes(b"grown")
            stats = analysis_engine._bounded_source_stats(files, analysis_engine.SourceStatBudget())
            self.assertEqual(stats[0].st_size, 5)
            self.assertEqual(len(stated), 6)

            row = SimpleNamespace(path=paths[1], location_status="online",
                                  observed_size=None, observed_mtime_ns=None)
            source_location.set_location_status(row, "changed")  # forgets that path only
            analysis_engine._bounded_source_stats(files, analysis_engine.SourceStatBudget())
            self.assertEqual(len(stated), 7)
            self.assertEqual(stated[-1], paths[1])

            with patch.object(source_location, "RECENT_STAT_SECONDS", 0.0):
                import time
                time.sleep(0.01)
                analysis_engine._bounded_source_stats(files, analysis_engine.SourceStatBudget())
            self.assertEqual(len(stated), 10, "an old answer is asked again")

    def test_m2_local_sources_are_checked_as_before(self):
        db, cells, sources, spec = self.seed_cells(4)
        missing = Path(sources[3].path)
        missing.rename(missing.with_suffix(".away"))
        for compute in (self.worker_result, self.serial_result):
            result = compute(db, spec)
            self.assertIn(("source_offline", cells[3].id, sources[3].filename, sources[3].path),
                          self.availability(result))

    def test_l1_steps_and_dcir_read_the_registered_cache_until_the_current_one_exists(self):
        import shutil

        from app.services import analysis_cache

        db, cell, source, path = self.seed_cell()
        current, previous = self.registered_at_predecessor(source)
        stat = path.stat()
        source.location_status = "online"
        source.observed_size, source.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
        db.commit()
        # A local, readable source: a render (Cycles) reads it at the current identity...
        self.assertEqual(reader_identity.usable_parser_identity(source), current)
        spec = analysis_engine.default_spec("probe")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id}]

        def identities(family):
            context = analysis_engine.build_analysis_request_context(
                db, spec, None, use_current_versions=False, family=family,
            )
            key = analysis_cache.result_key(db, family, spec, None, use_current_versions=False,
                                            request_context=context)
            plain = analysis_cache.result_key(db, family, spec, None, use_current_versions=False)
            self.assertEqual(key, plain, "the key is the same with or without a request context")
            return context.parser_versions_by_cell[cell.id][source.hash], key

        self.assertEqual(identities("cycles")[0], current)
        # ...but Steps and DCIR never reparse, so they read the registered cache.
        steps_identity, steps_key = identities("steps")
        dcir_identity, dcir_key = identities("dcir")
        self.assertEqual((steps_identity, dcir_identity), (previous, previous))
        files = [source]
        self.assertEqual(
            reader_identity.family_parser_versions("steps", files, {source.hash: current}),
            {source.hash: previous},
        )
        # A pinned identity is kept.
        self.assertEqual(
            reader_identity.family_parser_versions("dcir", files, {source.hash: "pinned"}),
            {source.hash: "pinned"},
        )
        # Once the current-identity cache exists, they read it, under a new key.
        shutil.copy(cache.raw_path(source.hash, previous), cache.raw_path(source.hash, current))
        new_steps_identity, new_steps_key = identities("steps")
        new_dcir_identity, new_dcir_key = identities("dcir")
        self.assertEqual((new_steps_identity, new_dcir_identity), (current, current))
        self.assertNotEqual(new_steps_key, steps_key)
        self.assertNotEqual(new_dcir_key, dcir_key)
