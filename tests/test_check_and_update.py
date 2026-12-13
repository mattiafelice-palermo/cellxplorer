"""Spec 132.2: Check and update reads each changed network source once.

Network behaviour is exercised on local temporary files through the
``network_paths.treat_as_network`` seam, as in ``test_network_import``.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.db import Base  # noqa: E402
from app.models import Analysis, Cell, SourceFile, Test, TestFile  # noqa: E402
from app.routers import library  # noqa: E402
from app.services import background_jobs, cache, cache_maintenance, network_paths, parsing, scanner  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from tests.test_network_import import _SourceIO  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402

SETTLED_AGO_S = 600


# Spec 134 Part D: the tests need distinct valid recordings, not real data, so each
# golden name stands for a small synthetic recording, written once per process.
_SYNTHETIC_PLANS = {
    "cycles_time_steps.ndax": dict(cycles=6, points=12),
    "dcir_source.ndax": dict(cycles=4, points=9, current_ma=2.0),
    "chargeability_source.ndax": dict(cycles=5, points=10, rest_v=3.1),
}
_synthetic_bases: dict[str, Path] = {}
_synthetic_folder = None


def _base_source(base: str) -> Path:
    global _synthetic_folder
    if base not in _synthetic_bases:
        from tests import synthetic_neware

        if _synthetic_folder is None:
            _synthetic_folder = TemporaryDirectory()
        target = Path(_synthetic_folder.name) / base
        _synthetic_bases[base] = synthetic_neware.write_ndax(target, synthetic_neware.Plan(**_SYNTHETIC_PLANS[base]))
    return _synthetic_bases[base]


def tearDownModule():
    if _synthetic_folder is not None:
        _synthetic_folder.cleanup()


def _write_source(path: Path, base: str, comment: str, *, age_s: float = SETTLED_AGO_S) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_base_source(base), path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.comment = comment.encode("utf-8")
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


class _UpdateCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.share = self.root / "share"
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.cache_patch.start()
        cache.clear_raw_layout_index_cache()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        copy_schema(engine, Base.metadata)
        self.db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def tearDown(self):
        self.db.close()
        self.cache_patch.stop()
        cache.clear_raw_layout_index_cache()
        self._tmp.cleanup()

    def staging_entries(self) -> list[Path]:
        root = cache.staging_root()
        return list(root.iterdir()) if root.exists() else []

    def register(self, path: Path) -> SourceFile:
        """A registered Cell whose source then grew (new content at the same path)."""
        fingerprint = parsing.capture_source_fingerprint(path)
        cell = Cell(name=path.stem)
        self.registered = getattr(self, "registered", 0) + 1
        source = SourceFile(
            hash=f"{self.registered - 1:064d}", path=str(path), filename=path.name, size=fingerprint.size, ext="ndax",
            parse_status="parsed", location_status="online",
            observed_size=fingerprint.size - 1, observed_mtime_ns=fingerprint.mtime_ns,
        )
        self.db.add_all([cell, source])
        self.db.flush()
        test = Test(cell_id=cell.id, name=path.stem)
        self.db.add(test)
        self.db.flush()
        self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        self.db.commit()
        return source

    def published(self, file_hash: str) -> dict[str, pd.DataFrame]:
        directory = cache.CACHE_DIR / file_hash[:2] / file_hash
        return {path.name: pd.read_parquet(path) for path in sorted(directory.glob("*.parquet"))}


class CheckCopyUpdateTests(_UpdateCase):
    def check_copy(self, path: Path) -> scanner.CheckCopy:
        fingerprint, copy = cache.hash_into_staging_copy(path)
        return scanner.CheckCopy(fingerprint, copy, time.time_ns())

    def test_a_settled_check_copy_is_parsed_without_reading_the_share_again(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-1")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            with _SourceIO(path) as io_count:
                updated = scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(updated.hash, held.fingerprint.hash)
        self.assertEqual(io_count.opens, 0, "the share must not be opened again")
        self.assertLessEqual(io_count.stats, 4)
        self.assertEqual(self.staging_entries(), [])

    def test_a_check_copy_held_over_an_hour_survives_the_staging_sweep(self):
        # Spec 132.2 review L4a: the sweep used to be able to remove a reused
        # copy between the reuse decision and the header read.
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-old")
        source = self.register(path)
        real_header = parsing.read_header_metadata

        def sweep_then_read(header_path, *args, **kwargs):
            cache.sweep_staging()
            return real_header(header_path, *args, **kwargs)

        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            two_hours_ago = time.time() - 7200
            os.utime(held.path, (two_hours_ago, two_hours_ago))
            os.utime(held.path.parent, (two_hours_ago, two_hours_ago))
            with patch.object(parsing, "read_header_metadata", sweep_then_read), _SourceIO(path) as io_count:
                updated = scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(updated.hash, held.fingerprint.hash)
        self.assertEqual(io_count.opens, 0, "the claimed copy is parsed; the share is not read again")
        self.assertEqual(self.staging_entries(), [])

    def test_a_check_copy_the_sweep_already_removed_is_copied_again(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-gone")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            cache.discard_registration_copy(held.path)
            updated = scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(updated.hash, parsing.compute_hash(path))
        self.assertEqual(self.staging_entries(), [])

    def test_a_confirmed_check_copy_asks_the_share_only_after_the_writes(self):
        """Spec 132.3 P2: with the source just confirmed by the caller, the update
        reuses the copy without a stat and the build skips its pre-write guard;
        only the post-write guard asks the share."""
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-2")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            confirmed = scanner.CheckCopy(held.fingerprint, held.path, held.copied_at_ns, source_confirmed=True)
            with _SourceIO(path) as io_count:
                updated = scanner.update_source_from_path(self.db, source, check_copy=confirmed)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(updated.hash, held.fingerprint.hash)
        self.assertEqual(io_count.opens, 0)
        self.assertEqual(io_count.stats, 1, f"only the post-write guard: {io_count.stat_callers}")
        self.assertEqual(self.staging_entries(), [])

    def test_a_change_after_a_confirmed_copy_is_still_caught_after_the_writes(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-3")
        source = self.register(path)
        old_hash = source.hash
        real_write = cache._write_atomic

        def write_then_grow(frame, target):
            real_write(frame, target)
            if target.name.startswith("cycles__"):
                with open(path, "ab") as handle:
                    handle.write(b"grew-again")

        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            confirmed = scanner.CheckCopy(held.fingerprint, held.path, held.copied_at_ns, source_confirmed=True)
            with patch.object(cache, "_write_atomic", side_effect=write_then_grow):
                with self.assertRaises((ValueError, scanner.SourceChangedDuringRead)):
                    scanner.update_source_from_path(self.db, source, check_copy=confirmed)
        self.db.rollback()
        self.db.refresh(source)
        self.assertEqual(source.hash, old_hash, "the build must not be adopted for the moved original")
        self.assertEqual(self.staging_entries(), [])

    def test_the_update_from_the_copy_publishes_the_same_cache_as_a_direct_update(self):
        path = _write_source(self.share / "cell.ndax", "dcir_source.ndax", "grown-2")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            staged = scanner.update_source_from_path(self.db, source, check_copy=self.check_copy(path))
        staged_hash, staged_meta = staged.hash, dict(staged.header_meta or {})
        staged_rows, staged_cycles = staged.row_count, staged.cycle_count
        from_copy = self.published(staged_hash)
        shutil.rmtree(cache.CACHE_DIR)
        cache.clear_raw_layout_index_cache()
        source.hash = "1" * 64
        self.db.commit()
        direct = scanner.update_source_from_path(self.db, source)
        self.assertEqual(direct.hash, staged_hash)
        self.assertEqual((direct.row_count, direct.cycle_count), (staged_rows, staged_cycles))
        self.assertEqual(dict(direct.header_meta or {}), staged_meta)
        direct_files = self.published(direct.hash)
        self.assertEqual(sorted(direct_files), sorted(from_copy))
        for name, frame in direct_files.items():
            pd.testing.assert_frame_equal(frame, from_copy[name], check_like=False, obj=name)

    def test_an_unsettled_copy_is_not_trusted_and_the_update_reads_once(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-3", age_s=30)
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            with _SourceIO(path) as io_count:
                updated = scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(io_count.opens, 1, "one hash-while-copy read, nothing more")
        self.assertFalse(held.path.exists())
        self.assertEqual(self.staging_entries(), [])

    def test_a_copy_whose_source_moved_on_is_discarded_and_the_new_bytes_adopted(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-4")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            _write_source(path, "dcir_source.ndax", "grown-again", age_s=SETTLED_AGO_S - 60)
            updated = scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(updated.hash, parsing.compute_hash(path))
        self.assertNotEqual(updated.hash, held.fingerprint.hash)
        self.assertEqual(self.staging_entries(), [])

    def test_a_local_source_keeps_the_direct_update(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-5")
        source = self.register(path)
        updated = scanner.update_source_from_path(self.db, source)
        self.assertEqual(updated.parse_status, "parsed", updated.parse_error)
        self.assertEqual(self.staging_entries(), [])

    def test_a_failed_update_removes_the_copy(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "grown-6")
        source = self.register(path)
        with network_paths.treat_as_network(self.share):
            held = self.check_copy(path)
            with patch.object(scanner.cache, "build", side_effect=RuntimeError("parse broke")):
                with self.assertRaises(ValueError):
                    scanner.update_source_from_path(self.db, source, check_copy=held)
        self.assertEqual(self.db.get(SourceFile, source.id).hash, "0" * 64)
        self.assertEqual(self.staging_entries(), [])


class CheckWorkerTests(_UpdateCase):
    def job(self, source: SourceFile, **extra) -> dict:
        return {
            "id": source.id, "path": source.path, "hash": source.hash,
            "observed_size": source.observed_size, "observed_mtime_ns": source.observed_mtime_ns,
            "location_status": source.location_status, **extra,
        }

    def test_unchanged_size_and_date_are_not_read(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "same")
        stat = path.stat()
        source = self.register(path)
        source.observed_size, source.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
        with _SourceIO(path) as io_count:
            result = library._source_check_worker(self.job(source, skip_unchanged=True))
        self.assertEqual(result["location_status"], "online")
        self.assertNotIn("hashed", result)
        self.assertTrue(result["not_read"])
        self.assertEqual(io_count.opens, 0)

    def test_a_recorded_stat_that_is_not_the_registered_contents_is_hashed(self):
        # Spec 132.2 review L3: the stored stat must agree with the registered size.
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "other")
        stat = path.stat()
        source = self.register(path)
        source.observed_size, source.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
        result = library._source_check_worker(
            self.job(source, skip_unchanged=True, registered_size=stat.st_size + 1)
        )
        self.assertTrue(result["hashed"])
        self.assertNotIn("not_read", result)

    def test_a_moved_date_is_hashed(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "moved")
        source = self.register(path)  # observed size differs from the file
        result = library._source_check_worker(self.job(source, skip_unchanged=True))
        self.assertEqual(result["location_status"], "changed")
        self.assertTrue(result["hashed"])

    def test_a_source_marked_changed_is_hashed_even_with_its_recorded_stat(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "marked")
        stat = path.stat()
        source = self.register(path)
        source.observed_size, source.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
        source.location_status = "changed"
        result = library._source_check_worker(self.job(source, skip_unchanged=True))
        self.assertTrue(result["hashed"])

    def test_a_changed_network_source_leaves_one_copy_and_an_unchanged_one_none(self):
        changed = _write_source(self.share / "a.ndax", "cycles_time_steps.ndax", "a")
        same = _write_source(self.share / "b.ndax", "cycles_time_steps.ndax", "b")
        changed_source = self.register(changed)
        same_source = self.register(same)
        same_source.hash = parsing.compute_hash(same)
        result = library._source_check_worker(self.job(changed_source, stage_copy=True))
        self.assertEqual(result["location_status"], "changed")
        self.assertEqual(result["hash"], parsing.compute_hash(changed))
        self.assertEqual(parsing.compute_hash(result["check_copy"]), result["hash"])
        unchanged = library._source_check_worker(self.job(same_source, stage_copy=True))
        self.assertEqual(unchanged["location_status"], "online")
        self.assertNotIn("check_copy", unchanged)
        self.assertEqual(len(self.staging_entries()), 1)
        cache.discard_registration_copy(result["check_copy"])

    def test_held_copies_stay_within_the_budget_and_are_discarded_with_the_job(self):
        path = _write_source(self.share / "a.ndax", "cycles_time_steps.ndax", "budget")
        results = []
        for _ in range(2):
            fingerprint, copy = cache.hash_into_staging_copy(path)
            results.append({"hash": fingerprint.hash, "size": fingerprint.size, "mtime_ns": fingerprint.mtime_ns,
                            "check_copy": str(copy), "copied_at_ns": time.time_ns()})
        with patch.object(cache, "REGISTRATION_COPY_BUDGET_BYTES", results[0]["size"]):
            library._keep_check_copy(9001, 1, results[0])
            library._keep_check_copy(9001, 2, results[1])
        self.assertEqual(len(self.staging_entries()), 1, "the copy over the budget is removed")
        self.assertIsNone(library._take_check_copy(9001, 2))
        library._discard_check_copies(9001)
        self.assertEqual(self.staging_entries(), [])


class ReviewFixTests(_UpdateCase):
    """Spec 132.2 review M1 and M3."""

    def grow_after_hash(self, path: Path):
        real = parsing.compute_hash

        def hash_then_grow(target, *args, **kwargs):
            digest = real(target, *args, **kwargs)
            with open(path, "ab") as handle:
                handle.write(b"appended after the hash")
            return digest

        return hash_then_grow

    def test_a_check_that_saw_the_file_move_during_the_hash_records_no_stat(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "race")
        source = self.register(path)
        job = {"id": source.id, "path": str(path), "hash": parsing.compute_hash(path),
               "observed_size": None, "observed_mtime_ns": None, "location_status": "online",
               "skip_unchanged": True}
        with patch.object(library.parsing, "compute_hash", self.grow_after_hash(path)):
            result = library._source_check_worker(job)
        self.assertEqual(result["location_status"], "deferred")
        self.assertNotIn("size", result)

    def test_check_location_marks_a_moving_file_changing_without_recording_its_stat(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "race-2")
        source = self.register(path)
        source.hash, source.size = parsing.compute_hash(path), path.stat().st_size
        source.observed_size = source.observed_mtime_ns = None
        self.db.commit()
        with patch.object(scanner.parsing, "compute_hash", self.grow_after_hash(path)):
            scanner.check_location(self.db, source)
        self.assertEqual(source.location_status, "changing")
        self.assertIsNone(source.observed_size)

    def test_parallel_copies_need_room_for_each_other(self):
        path = _write_source(self.share / "cell.ndax", "cycles_time_steps.ndax", "room")
        size = path.stat().st_size
        free = size * 2 + cache.STAGING_FREE_SPACE_MARGIN_BYTES - 1

        class Usage:
            def __init__(self, free):
                self.free = free

        with patch.object(cache.shutil, "disk_usage", lambda _path: Usage(free)):
            self.assertIsNone(cache.hash_into_staging_copy(path, peers=2))
            self.assertEqual(self.staging_entries(), [])
            fingerprint, copy = cache.hash_into_staging_copy(path, peers=1)
        self.assertEqual(fingerprint.hash, parsing.compute_hash(path))
        cache.discard_registration_copy(copy)


class _JobCase(_UpdateCase):
    """The real job over a network folder (review L7/M2)."""

    def setUp(self):
        super().setUp()
        self.paths = [_write_source(self.share / f"c{index}.ndax", "chargeability_source.ndax", f"old{index}")
                      for index in range(3)]
        self.sources = []
        for path in self.paths:
            fingerprint = parsing.capture_source_fingerprint(path)
            source = self.register(path)
            source.hash, source.size = fingerprint.hash, fingerprint.size
            source.observed_size, source.observed_mtime_ns = fingerprint.size, fingerprint.mtime_ns
            self.sources.append(source)
        self.db.commit()
        cell_ids = [source.test_link.test.cell_id for source in self.sources]
        self.analysis = Analysis(title="Job", spec={
            "selection": {"entries": [{"kind": "cell", "ref_id": cell_id} for cell_id in cell_ids]},
            "saved_plots": [{"id": "p", "name": "P", "tab": "cycles"}],
        })
        self.db.add(self.analysis)
        self.db.commit()
        # Two Cells grow; the third keeps its size and date (D4: not read).
        for index in (0, 1):
            _write_source(self.paths[index], "cycles_time_steps.ndax", f"new{index}")

    def run_job(self, extra_patches=(), **job_kwargs):
        from concurrent.futures import ThreadPoolExecutor

        class ImmediateThread:
            def __init__(self, *, target, args=(), kwargs=None, **_):
                self.target, self.args, self.kwargs = target, args, kwargs or {}

            def start(self):
                self.target(*self.args, **self.kwargs)

        factory = sessionmaker(bind=self.db.get_bind(), autoflush=False, expire_on_commit=False)
        coordinator = cache_maintenance.WarmupCoordinator()
        background_jobs.clear_jobs()
        with library._source_check_job_lock:
            library._source_check_jobs.clear()
            library._latest_source_check_job_id = None
        patches = [
            patch.object(library, "_JobThread", ImmediateThread),
            patch.object(library, "SessionLocal", factory),
            patch.object(library, "process_pool_executor", lambda workers: ThreadPoolExecutor(workers)),
            patch.object(cache_maintenance, "warmup", coordinator),
            *extra_patches,
        ]
        for item in patches:
            item.start()
        try:
            with network_paths.treat_as_network(self.share), _SourceIO(self.paths[2]) as unchanged_io, \
                    patch.object(coordinator, "enqueue_analyses", wraps=coordinator.enqueue_analyses) as enqueue:
                job = library.start_source_check_job(self.db, **({"update_after_check": True} | job_kwargs))
        finally:
            for item in reversed(patches):
                item.stop()
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()
        return job, enqueue, unchanged_io


class CheckAndUpdateJobTests(_JobCase):
    def test_the_unchanged_file_says_it_was_not_read(self):
        # Spec 132.2 review L2: Activity does not claim a checksum that was not computed.
        with patch.object(background_jobs, "record_result", wraps=background_jobs.record_result) as record:
            job, _enqueue, _io = self.run_job()
        self.assertEqual(job["status"], "completed", job.get("error"))
        details = {call.args[1]: call.kwargs.get("detail") for call in record.call_args_list}
        self.assertEqual(details[self.sources[2].id], library.UNCHANGED_NOT_READ_DETAIL)
        self.assertNotEqual(details.get(self.sources[0].id), library.UNCHANGED_NOT_READ_DETAIL)

    def test_each_grown_file_is_read_once_and_plots_are_queued_once(self):
        reads = []
        real_copy = cache.copy_source_to_staging

        def counting_copy(source_path, *args, **kwargs):
            reads.append(Path(source_path).name)
            return real_copy(source_path, *args, **kwargs)

        with patch.object(cache, "copy_source_to_staging", counting_copy):
            job, enqueue, unchanged_io = self.run_job()
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual(job["updated"], 2)
        self.assertEqual(sorted(reads), ["c0.ndax", "c1.ndax"], "one copy per grown file, none for the unchanged one")
        self.assertEqual(unchanged_io.opens, 0)
        self.assertEqual(enqueue.call_count, 1)
        self.assertEqual(library._check_copies, {})
        self.assertEqual(self.staging_entries(), [])
        self.db.expire_all()
        for index in (0, 1):
            self.assertEqual(self.db.get(SourceFile, self.sources[index].id).hash, parsing.compute_hash(self.paths[index]))

    def test_a_grown_file_is_asked_about_four_times_in_the_whole_job(self):
        """Spec 132.3 P2: the check's stat, the copy's closing stat, the adoption
        check and the build's post-write guard (it was six), and no separate
        existence checks (review L6: two more reached the share before)."""
        with _SourceIO(self.paths[0]) as grown_io:
            job, _enqueue, _unchanged = self.run_job()
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual(job["updated"], 2)
        self.assertEqual(grown_io.opens, 1)
        self.assertEqual(grown_io.stats, 4, grown_io.stat_callers)
        self.assertEqual(grown_io.exists, 0)

    def test_a_scheduled_check_asked_to_stop_updates_nothing_and_says_so(self):
        """Spec 132.3 P3: the automatic check stops at its next boundary."""
        def stop_on_first_wait(_seconds):
            with library._source_check_job_lock:
                for live in library._source_check_jobs.values():
                    live["stop_requested"] = True

        job, _enqueue, _unchanged = self.run_job(
            [patch.object(library, "_sleep", stop_on_first_wait)],
            scan_mode="metadata", trigger="scheduled", source_scope="tracked_tails",
        )
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertTrue(job.get("superseded"))
        self.assertEqual(job["updated"], 0)
        self.assertTrue(any(row["error"] == library.SUPERSEDED_MESSAGE for row in job["files"]))
        self.db.expire_all()
        for index in (0, 1):
            self.assertNotEqual(self.db.get(SourceFile, self.sources[index].id).hash,
                                parsing.compute_hash(self.paths[index]))

    def test_a_manual_check_takes_over_from_a_running_scheduled_one(self):
        """Spec 132.3 P3: the manual check asks the scheduled one to stop, waits,
        then checks the library as it is, so each grown file is updated once."""
        with library._source_check_job_lock:
            library._source_check_jobs.clear()
        scheduled = {"id": 900, "status": "running", "trigger": "scheduled", "files": [], "contract": "other"}

        def scheduled_stops_when_asked(_seconds):
            if scheduled.get("stop_requested"):
                scheduled["status"] = "completed"

        def install_scheduled():
            with library._source_check_job_lock:
                library._source_check_jobs[900] = scheduled

        real_request = library._request_scheduled_source_check_stop

        def request_after_install(params=None):
            install_scheduled()
            return real_request(params)

        reads = []
        real_copy = cache.copy_source_to_staging

        def counting_copy(source_path, *args, **kwargs):
            reads.append(Path(source_path).name)
            return real_copy(source_path, *args, **kwargs)

        with patch.object(cache, "copy_source_to_staging", counting_copy):
            job, _enqueue, _unchanged = self.run_job([
                patch.object(library, "_sleep", scheduled_stops_when_asked),
                patch.object(library, "_waiter_pause", scheduled_stops_when_asked),
                patch.object(library, "_request_scheduled_source_check_stop", request_after_install),
            ])
        self.assertTrue(scheduled.get("stop_requested"))
        self.assertEqual(scheduled["status"], "completed")
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual(job["updated"], 2)
        self.assertEqual(sorted(reads), ["c0.ndax", "c1.ndax"])

    def _order_of_checks_and_updates(self, boost: bool):
        events: list[str] = []
        real_worker = library._source_check_worker
        real_update = scanner.update_source_from_path
        slow = str(self.paths[2])

        import threading

        release_slow_check = threading.Event()
        observed = []
        from app.services import analysis_refresh

        # Both recordings carry identical measurements in different ZIPs.
        # Keep both real source reads, registrations and publications, but
        # calculate the same summary only once for this ordering test.
        calculate = cache.calc.per_cycle
        summaries = []

        def summarize(raw):
            if not summaries:
                summaries.append((raw.copy(), calculate(raw)))
            frame, summary = summaries[0]
            pd.testing.assert_frame_equal(raw, frame)
            return summary.copy()

        def allow_overlap():
            # The scheduler has a changed file and a check still in flight.
            # On battery the decision itself releases that check.
            if not boost:
                release_slow_check.set()
            return boost

        def worker(source_job):
            if source_job["path"] == slow:
                self.assertTrue(release_slow_check.wait(30))
            result = real_worker(source_job)
            events.append(f"checked {Path(source_job['path']).name}")
            return result

        def update(db, sf, **kwargs):
            events.append(f"update {sf.filename}")
            release_slow_check.set()
            result = real_update(db, sf, **kwargs)
            observed.append(analysis_refresh.snapshot(db, self.analysis.spec)["status"])
            return result

        job, _enqueue, _unchanged = self.run_job([
            patch.object(library, "_source_check_worker", worker),
            patch.object(scanner, "update_source_from_path", update),
            patch.object(cache.calc, "per_cycle", summarize),
            patch.object(library.power_state, "boost_allowed", allow_overlap),
            patch.object(library, "cell_source_check_worker_count", lambda *a, **k: 3),
        ])
        self.assertEqual(observed, ["preparing_data", "preparing_data"])
        self.assertIsNone(analysis_refresh.snapshot(self.db, self.analysis.spec)["status"])
        return job, events

    def test_changed_files_are_updated_while_others_are_still_checked(self):
        """Spec 132.3 P1: on mains power and idle, a changed file whose copy
        has arrived is updated before the slower check finishes."""
        job, events = self._order_of_checks_and_updates(boost=True)
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual(job["updated"], 2)
        self.assertEqual(job["update_total"], 2)
        self.assertEqual(job["update_completed"], 2)
        first = min(i for i, event in enumerate(events) if event.startswith("update"))
        self.assertLess(first, events.index("checked c2.ndax"), events)
        self.assertEqual(sum(event.startswith("update") for event in events), 2)

    def test_without_spare_capacity_updates_wait_for_the_check(self):
        """Spec 132.3 P1 / 132.2 D3: on battery or a busy processor nothing overlaps."""
        job, events = self._order_of_checks_and_updates(boost=False)
        self.assertEqual(job["updated"], 2)
        first_update = min(i for i, event in enumerate(events) if event.startswith("update"))
        self.assertGreater(first_update, events.index("checked c2.ndax"), events)

    def test_only_a_check_that_covers_the_scheduled_one_takes_over(self):
        """Spec 132.3 review M1: a check of some Cells, or one that does not
        update while the scheduled one would, leaves it running."""
        scheduled = {"id": 902, "status": "running", "trigger": "scheduled", "files": [],
                     "update_after_check": True}
        cases = [
            ({"cell_ids": None, "source_scope": "all_ordered_sources", "update_after_check": True}, True),
            ({"cell_ids": None, "source_scope": "tracked_tails", "update_after_check": True}, True),
            ({"cell_ids": [1], "source_scope": "all_ordered_sources", "update_after_check": True}, False),
            ({"cell_ids": None, "source_scope": "all_ordered_sources", "update_after_check": False}, False),
        ]
        for params, takes_over in cases:
            with self.subTest(params=params):
                live = dict(scheduled)
                with library._source_check_job_lock:
                    library._source_check_jobs[902] = live
                try:
                    stopped = library._request_scheduled_source_check_stop(params)
                finally:
                    with library._source_check_job_lock:
                        library._source_check_jobs.pop(902, None)
                self.assertEqual(stopped == 902, takes_over)
                self.assertEqual(bool(live.get("stop_requested")), takes_over)
        # A plain Check covers a scheduled check that would not update.
        live = {**scheduled, "update_after_check": False}
        with library._source_check_job_lock:
            library._source_check_jobs[902] = live
        try:
            self.assertEqual(library._request_scheduled_source_check_stop(
                {"cell_ids": None, "source_scope": "all_ordered_sources", "update_after_check": False}), 902)
        finally:
            with library._source_check_job_lock:
                library._source_check_jobs.pop(902, None)

    def test_a_stop_request_wakes_a_waiting_scheduled_check(self):
        """Spec 132.3 P3: a scheduled check waiting (stability or retry delay)
        wakes as soon as a check the user started asks it to stop."""
        import threading

        with library._source_check_job_lock:
            library._source_check_jobs[901] = {"id": 901, "status": "running", "trigger": "scheduled", "files": []}
        try:
            timer = threading.Timer(0.2, library._request_scheduled_source_check_stop)
            started = time.monotonic()
            timer.start()
            stopped = library._sleep_unless_stopped(901, 30)
            elapsed = time.monotonic() - started
            timer.join()
        finally:
            with library._source_check_job_lock:
                library._source_check_jobs.pop(901, None)
        self.assertTrue(stopped)
        self.assertLess(elapsed, 5)

    def test_plots_already_invalidated_are_queued_when_the_loop_stops(self):
        real = library._source_adoption_skip_reason
        calls = []

        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("database is locked")
            return real(*args, **kwargs)

        job, enqueue, _ = self.run_job(extra_patches=[patch.object(library, "_source_adoption_skip_reason", fail_second)])
        self.assertEqual(job["status"], "failed")
        self.assertEqual(enqueue.call_count, 1)
        self.assertEqual(enqueue.call_args.args[1], {self.analysis.id})
        self.assertEqual(library._check_copies, {})
        self.assertEqual(self.staging_entries(), [])


class ReviewLowFixTests(_JobCase):
    """Spec 132.3 review round 1, Low findings fixed at the owner's request."""

    def _params(self, **overrides):
        params = dict(
            cell_ids=None, include_complete=False, update_after_check=True, scan_mode="checksum",
            batch_size=100, stability_seconds=5.0, trigger="manual", source_scope="all_ordered_sources",
            low_impact=True, retry_count=0, retry_delay_seconds=300, retry_deadline_at=None, contract="mine",
        )
        params.update(overrides)
        return params

    def _install_scheduled(self, **values):
        scheduled = {"id": 900, "status": "running", "trigger": "scheduled", "files": [],
                     "update_after_check": True, **values}
        with library._source_check_job_lock:
            library._source_check_jobs.clear()
            library._source_check_jobs[900] = scheduled
        return scheduled

    def tearDown(self):
        with library._source_check_job_lock:
            library._source_check_jobs.clear()
            library._latest_source_check_job_id = None
        background_jobs.clear_jobs()
        super().tearDown()

    def test_l1_a_waiting_check_says_it_waits_and_activity_shows_the_handover(self):
        background_jobs.clear_jobs()
        background_id = background_jobs.create_job(
            kind="source_check_update", title="Checking and updating sources",
            description="Checking current source for 3 cells", total=3,
        )
        scheduled = self._install_scheduled(background_job_id=background_id)

        class NotStarted:
            def __init__(self, **_):
                pass

            def start(self):
                pass

        params = self._params()
        with patch.object(library, "_JobThread", NotStarted):
            stopped = library._request_scheduled_source_check_stop(params)
            waiting = library._start_after_scheduled_check_stops(stopped, params)
        self.assertTrue(scheduled["stop_requested"])
        self.assertEqual(waiting["waiting_for_job_id"], 900)
        self.assertEqual(background_jobs.get_job(background_id)["description"], library.STOPPING_MESSAGE)

    def test_l2_a_stop_request_missed_by_a_sleeper_is_repeated(self):
        """The sleeper read its generation after the wake: it would sleep its
        whole delay. The waiting check wakes it again within a step."""
        import threading
        import time as _time

        scheduled = self._install_scheduled(stop_requested=True)
        slept: list[float] = []

        def sleeper():
            started = _time.monotonic()
            library._sleep(30)  # began after the first wake: misses it
            slept.append(_time.monotonic() - started)
            scheduled["status"] = "completed"

        thread = threading.Thread(target=sleeper, daemon=True)
        thread.start()
        _time.sleep(0.05)
        library._wait_for_source_check_to_stop(900, 10.0)
        thread.join(5)
        self.assertTrue(slept, "the sleeper was never woken")
        self.assertLess(slept[0], 5.0)

    def test_l3_a_check_that_fails_after_early_updates_keeps_their_follow_up(self):
        real_record = library._record_source_check_result
        slow = str(self.paths[2])

        def record(job_id, db, source_job, result):
            if source_job["path"] == slow:
                raise RuntimeError("database is locked")
            return real_record(job_id, db, source_job, result)

        import threading

        first_update = threading.Event()
        real_worker = library._source_check_worker
        real_update = scanner.update_source_from_path

        def worker(source_job):
            if source_job["path"] == slow:
                first_update.wait(30)
            return real_worker(source_job)

        def update(db, sf, **kwargs):
            try:
                return real_update(db, sf, **kwargs)
            finally:
                first_update.set()

        job, enqueue, _unchanged = self.run_job([
            patch.object(library, "_source_check_worker", worker),
            patch.object(scanner, "update_source_from_path", update),
            patch.object(library, "_record_source_check_result", record),
            patch.object(library.power_state, "boost_allowed", lambda: True),
            patch.object(library, "cell_source_check_worker_count", lambda *a, **k: 3),
        ])
        self.assertEqual(job["status"], "failed")
        self.assertGreaterEqual(len(job["updated_file_ids"]), 1, job)
        self.assertTrue(job["ready_cell_ids"])
        self.assertEqual(enqueue.call_count, 1, "plots of the early updates are still queued")

    def test_two_waiting_checks_do_not_cut_each_others_wait_short(self):
        """Round 2 L-a: each waiter's pause is its own; wakes are for sleepers."""
        import threading
        import time as _time

        self._install_scheduled(stop_requested=True)  # never stops
        took: list[float] = []

        def waiter():
            started = _time.monotonic()
            library._wait_for_source_check_to_stop(900, 1.0)
            took.append(_time.monotonic() - started)

        threads = [threading.Thread(target=waiter, daemon=True) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(took), 2)
        self.assertGreaterEqual(min(took), 0.9, took)

    def test_a_stop_between_the_first_pass_and_a_retry_is_still_a_stopped_run(self):
        """Round 2 M-a: a still-changing file with retries left is unfinished
        work, so the scheduler runs the check again instead of waiting a whole
        interval."""
        scheduled = self._install_scheduled(
            stop_requested=True, retry_count=3, retry_attempt=0, deferred_file_ids=[1],
            files=[{"file_id": 1, "status": "deferred", "error": None}],
        )
        library._close_stopped_source_check(900)
        self.assertTrue(scheduled.get("superseded"))
        # Without retries left the deferral is final: a finished run.
        finished = self._install_scheduled(
            stop_requested=True, retry_count=3, retry_attempt=3, deferred_file_ids=[1],
            files=[{"file_id": 1, "status": "deferred", "error": None}],
        )
        library._close_stopped_source_check(900)
        self.assertFalse(finished.get("superseded"))

    def test_l7_a_check_that_finished_before_the_request_is_not_called_stopped(self):
        scheduled = self._install_scheduled(
            stop_requested=True,
            files=[{"file_id": 1, "status": "ready", "error": None}],
        )
        library._close_stopped_source_check(900)
        self.assertFalse(scheduled.get("superseded"))
        library._close_stopped_source_check(900, updates_stopped=True)
        self.assertTrue(scheduled.get("superseded"))

    def test_l7_unfinished_activity_items_say_why(self):
        background_jobs.clear_jobs()
        background_id = background_jobs.create_job(
            kind="source_check", title="Checking sources", description="Checking", total=2,
            items=[{"id": 1, "label": "a"}, {"id": 2, "label": "b"}],
        )
        background_jobs.update_item(background_id, 2, status="processing")
        scheduled = self._install_scheduled(
            stop_requested=True, background_job_id=background_id,
            files=[{"file_id": 1, "status": "ready", "error": None},
                   {"file_id": 2, "status": "checking", "error": None}],
        )
        library._close_stopped_source_check(900)
        self.assertTrue(scheduled["superseded"])
        items = {item["id"]: item for item in background_jobs.get_job(background_id)["items"]}
        self.assertEqual(items["2"]["status"], "skipped")
        self.assertEqual(items["2"]["detail"], library.SUPERSEDED_MESSAGE)
        self.assertNotEqual(items["1"]["status"], "skipped")


class PowerAndStatPoolTests(unittest.TestCase):
    def test_l4_an_old_processor_sample_is_replaced_by_a_fresh_one(self):
        from app.services import power_state

        clock = [1000.0]
        times = iter([(500, 1000), (500, 2000)])  # idle, total ticks

        from types import SimpleNamespace

        fake_time = SimpleNamespace(
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )
        # Only power_state's view of time: other threads keep the real one.
        with patch.object(power_state, "time", fake_time), \
                patch.object(power_state, "_system_times", lambda: next(times)), \
                patch.object(power_state, "_previous", (0.0, 0, 0)), \
                patch.object(power_state, "_last_busy", 0.0):
            # The previous sample is 1000 s old: averaging since then would say
            # 50 % busy; a fresh sample over the last 0.25 s sees 100 % busy.
            busy = power_state.processor_busy_share()
        self.assertEqual(busy, 1.0)

    def test_l5_each_share_has_its_own_stat_threads(self):
        from app.services import source_location

        first = source_location._pool(os.path.normcase(r"\\server-a\share\x.ndax"))
        same = source_location._pool(os.path.normcase(r"\\server-a\share\y.ndax"))
        other = source_location._pool(os.path.normcase(r"\\server-b\share\x.ndax"))
        drive = source_location._pool(os.path.normcase(r"Z:\data\x.ndax"))
        self.assertIs(first, same)
        self.assertIsNot(first, other)
        self.assertIsNot(first, drive)


class DeferredWarmupTests(_UpdateCase):
    def test_a_batch_of_updates_queues_each_saved_plot_once(self):
        paths = [_write_source(self.share / f"c{index}.ndax", "cycles_time_steps.ndax", f"w{index}")
                 for index in range(3)]
        sources = [self.register(path) for path in paths]
        cell_ids = [source.test_link.test.cell_id for source in sources]
        analysis = Analysis(
            title="Batch",
            spec={
                "selection": {"entries": [{"kind": "cell", "ref_id": cell_id} for cell_id in cell_ids]},
                "saved_plots": [{"id": f"p{index}", "name": f"P{index}", "tab": "cycles"} for index in range(4)],
            },
        )
        self.db.add(analysis)
        self.db.commit()
        background_jobs.clear_jobs()
        coordinator = cache_maintenance.WarmupCoordinator()
        deferred: set[int] = set()
        with patch.object(cache_maintenance, "warmup", coordinator), \
                patch.object(coordinator, "enqueue_analyses", wraps=coordinator.enqueue_analyses) as enqueue:
            for source in sources:
                scanner.update_source_from_path(self.db, source, deferred_warmup=deferred)
            self.assertEqual(enqueue.call_count, 0)
            queued = cache_maintenance.queue_warmup_for_analyses(self.db, deferred)
        self.assertEqual(deferred, {analysis.id})
        self.assertEqual(enqueue.call_count, 1)
        self.assertEqual(queued["plots"], 4)
        background_jobs.clear_jobs()


if __name__ == "__main__":
    unittest.main()
