from __future__ import annotations
from backend.app.services.filesystem_cleanup import TemporaryDirectory

import hashlib
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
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
from app.services import background_jobs, cache, calc, parsing, scanner, scientific_preparation
from tests.db_template import copy_schema  # noqa: E402


class ScientificPreparationTests(unittest.TestCase):
    def setUp(self):
        background_jobs.clear_jobs()
        scanner._capacity_backfill_running = False
        scanner._capacity_backfill_job_id = None
        scanner._capacity_backfill_adaptive = False
        scanner._capacity_backfill_foreground_active = False
        scanner._capacity_backfill_background_requested.clear()
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(self.engine, Base.metadata)
        self.factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

    def tearDown(self):
        scanner._capacity_backfill_running = False
        scanner._capacity_backfill_job_id = None
        scanner._capacity_backfill_adaptive = False
        scanner._capacity_backfill_foreground_active = False
        scanner._capacity_backfill_background_requested.clear()
        background_jobs.clear_jobs()
        self.engine.dispose()

    def _source(
        self,
        db,
        path: Path,
        *,
        summary_status: str = "pending",
        parser_version: str = "1",
        location_status: str = "online",
    ) -> SourceFile:
        payload = path.read_bytes()
        source = SourceFile(
            hash=hashlib.sha256(payload).hexdigest(),
            path=str(path),
            filename=path.name,
            size=len(payload),
            ext="ndax",
            parse_status="parsed",
            parser_version=parser_version,
            capacity_summary_status=summary_status,
            location_status=location_status,
        )
        db.add(source)
        db.commit()
        return source

    def test_deleted_source_before_dispatch_is_reported_as_missing(self):
        db = self.factory()
        job_id = background_jobs.create_job(
            kind="scientific_preparation",
            title="Preparing one source",
            description="Deleted before dispatch",
            total=1,
            items=[{"id": 404, "label": "deleted.ndax"}],
        )

        self.assertIsNone(scanner._load_capacity_source_job(db, 404, job_id, True))
        job = background_jobs.get_job(job_id)
        item = job["items"][0]
        self.assertEqual(item["status"], "missing")
        self.assertEqual(job["counters"], {"missing": 1})
        self.assertIn("source record is gone", item["detail"].lower())
        db.close()

    def test_missing_cache_is_rebuilt_and_summary_becomes_ready(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "cell.ndax"
            source_path.write_bytes(b"stable source bytes")
            db = self.factory()
            source = self._source(db, source_path)
            scientific_preparation.set_state(db, "pending", reason="stable-copy")
            db.commit()
            job_id = background_jobs.create_job(
                kind="scientific_preparation",
                title="Preparing copied library",
                description="Preparing one source",
                total=1,
                items=[{"id": source.id, "label": source.filename}],
            )
            db.close()

            info = {
                "rows": 100,
                "cycles": 4,
                "parser_version": "current",
                "calc_version": "current",
                "total_charge_capacity_mah": 12.5,
                "total_discharge_capacity_mah": 12.1,
                "max_discharge_capacity_mah": 3.2,
            }
            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner.cache, "load_cycles", return_value=None),
                patch.object(scanner.cache, "raw_path") as raw_path,
                patch.object(scanner.cache, "build", return_value=info),
            ):
                raw_path.return_value.is_file.return_value = False
                scanner._capacity_backfill_running = True
                scanner._capacity_backfill_job_id = job_id
                scanner._run_capacity_summary_backfill(
                    [source.id],
                    job_id,
                    True,
                )

            verify = self.factory()
            refreshed = verify.get(SourceFile, source.id)
            self.assertEqual(refreshed.capacity_summary_status, "ready")
            self.assertEqual(refreshed.max_discharge_capacity_mah, 3.2)
            self.assertEqual(
                scientific_preparation.get_state(verify)["status"],
                "complete",
            )
            self.assertEqual(background_jobs.get_job(job_id)["counters"]["ready"], 1)
            verify.close()

    def test_normal_startup_does_not_recreate_cleaned_ready_cache(self):
        """Spec 042 test 2: a source already at the expected identity with a
        deliberately deleted cache is not rebuilt. `parser_version` is set to
        the REAL current identity for `.ndax` — not an arbitrary placeholder
        — because that equality is exactly the relational signal Spec 042
        uses to distinguish this case from an upgrade-caused mismatch; a
        placeholder value would accidentally exercise the wrong branch."""
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "cell.ndax"
            source_path.write_bytes(b"source")
            current_identity = (
                parsing.current_parser_identity_for_extension("ndax")
                or parsing.PARSER_VERSION
            )
            db = self.factory()
            self._source(
                db,
                source_path,
                summary_status="ready",
                parser_version=current_identity,
            )
            db.close()

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner, "_has_current_scientific_cache", return_value=False),
            ):
                result = scanner.start_capacity_summary_backfill()

            self.assertEqual(result["total"], 0)
            self.assertFalse(scanner._capacity_backfill_running)

    def test_offline_legacy_raw_cache_gets_layout_prepared_without_source_mutation(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "offline.ndax"
            source_path.write_bytes(b"offline source bytes")
            db = self.factory()
            current_identity = (
                parsing.current_parser_identity_for_extension("ndax")
                or parsing.PARSER_VERSION
            )
            source = self._source(
                db,
                source_path,
                summary_status="ready",
                parser_version=current_identity,
                location_status="offline",
            )
            original_location = source.location_status
            original_parser = source.parser_version
            original_summary = source.capacity_summary_status
            db.close()
            source_path.unlink()

            frame = pd.DataFrame(
                {
                    "record_index": [0, 1],
                    "cycle": [1, 1],
                    "step_index": [1, 1],
                    "step": [1, 1],
                    "status": ["CC_Chg", "CC_Chg"],
                    "time_s": [0.0, 1.0],
                    "voltage_v": [3.0, 3.1],
                    "current_ma": [1.0, 1.0],
                    "charge_capacity_mah": [0.0, 1.0],
                    "discharge_capacity_mah": [0.0, 0.0],
                }
            )
            cache_root = Path(folder) / "cache"
            with patch.object(cache, "CACHE_DIR", cache_root):
                raw_target = cache.raw_path(source.hash, current_identity)
                raw_target.parent.mkdir(parents=True, exist_ok=True)
                frame.to_parquet(raw_target, index=False)
                with (
                    patch.object(scanner, "SessionLocal", self.factory),
                    patch.object(scanner.threading, "Thread") as thread,
                ):
                    result = scanner.start_capacity_summary_backfill()
                    self.assertEqual(result["total"], 1)
                    self.assertEqual(
                        background_jobs.get_job(result["id"])["kind"],
                        "scientific_preparation",
                    )
                    scanner._run_capacity_summary_backfill(
                        [source.id],
                        result["id"],
                        False,
                        False,
                    )
                thread.return_value.start.assert_called_once_with()
                self.assertTrue(cache.raw_index_path(source.hash, current_identity).exists())
                self.assertTrue(
                    cache.time_capacity_derived_path(source.hash, current_identity).exists()
                )

            verify = self.factory()
            refreshed = verify.get(SourceFile, source.id)
            self.assertEqual(refreshed.location_status, original_location)
            self.assertEqual(refreshed.parser_version, original_parser)
            self.assertEqual(refreshed.capacity_summary_status, original_summary)
            self.assertIsNone(refreshed.parse_error)
            self.assertEqual(
                background_jobs.get_job(result["id"])["counters"]["ready"],
                1,
            )
            verify.close()

    def test_offline_current_raw_cache_gets_derived_prepared_without_source_io(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "offline-current.ndax"
            source_path.write_bytes(b"offline current source bytes")
            db = self.factory()
            current_identity = (
                parsing.current_parser_identity_for_extension("ndax")
                or parsing.PARSER_VERSION
            )
            source = self._source(
                db,
                source_path,
                summary_status="ready",
                parser_version=current_identity,
                location_status="offline",
            )
            db.close()
            source_path.unlink()

            frame = pd.DataFrame(
                {
                    "record_index": [0, 1, 2, 3],
                    "cycle": [1, 1, 2, 2],
                    "step_index": [1, 1, 1, 1],
                    "step": [1, 1, 1, 1],
                    "status": ["CC_Chg", "CC_Chg", "CC_DChg", "CC_DChg"],
                    "time_s": [0.0, 1.0, 0.0, 1.0],
                    "voltage_v": [3.0, 3.1, 3.2, 3.3],
                    "current_ma": [1.0, 1.0, -1.0, -1.0],
                    "charge_capacity_mah": [0.0, 1.0, 0.0, 0.0],
                    "discharge_capacity_mah": [0.0, 0.0, 0.0, 1.0],
                }
            )
            cache_root = Path(folder) / "cache"
            with patch.object(cache, "CACHE_DIR", cache_root):
                raw_target = cache.raw_path(source.hash, current_identity)
                cache._publish_optimized_raw(frame, raw_target, current_identity)
                cache._write_atomic(
                    calc.per_cycle(frame),
                    cache.cycles_path(source.hash, current_identity, cache.CALC_VERSION),
                )
                with (
                    patch.object(scanner, "SessionLocal", self.factory),
                    patch.object(scanner.threading, "Thread") as thread,
                ):
                    result = scanner.start_capacity_summary_backfill()
                    self.assertEqual(result["total"], 1)
                    scanner._run_capacity_summary_backfill(
                        [source.id],
                        result["id"],
                        False,
                        False,
                    )
                thread.return_value.start.assert_called_once_with()
                self.assertTrue(
                    cache.time_capacity_derived_path(source.hash, current_identity).exists()
                )

            verify = self.factory()
            refreshed = verify.get(SourceFile, source.id)
            self.assertEqual(refreshed.location_status, "offline")
            self.assertEqual(refreshed.capacity_summary_status, "ready")
            self.assertIsNone(refreshed.parse_error)
            self.assertEqual(
                background_jobs.get_job(result["id"])["counters"]["ready"],
                1,
            )
            verify.close()

    def test_identity_mismatched_reachable_source_is_prepared_at_startup(self):
        """Spec 042 test 1: an ordinary startup (no prepare_missing, no
        copied-library marker) includes a parsed source whose stored
        `parser_version` is behind the current identity for its extension,
        as long as its file is reachable."""
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "stale.ndax"
            source_path.write_bytes(b"stale identity source")
            db = self.factory()
            source = self._source(
                db,
                source_path,
                summary_status="ready",
                parser_version="nb:vOLD.00.00:r1",
            )
            db.close()

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner.threading, "Thread") as thread,
            ):
                result = scanner.start_capacity_summary_backfill()

            self.assertEqual(result["total"], 1)
            thread.return_value.start.assert_called_once_with()
            job = background_jobs.get_job(result["id"])
            self.assertEqual(job["kind"], "scientific_preparation")
            self.assertEqual(job["items"][0]["id"], str(source.id))
            # Left "ready" (not flipped to "pending"): its already-computed
            # totals stay truthful while only its preview cache rebuilds.
            verify = self.factory()
            refreshed = verify.get(SourceFile, source.id)
            self.assertEqual(refreshed.capacity_summary_status, "ready")
            verify.close()

    def test_unreachable_identity_mismatched_source_is_skipped_without_retry_churn(self):
        """Spec 042 test 3: a source at an older identity whose file is
        missing is skipped, and skipped again on the next startup — the
        first failed attempt records `location_status="offline"`, which then
        excludes it from every later startup's candidate set."""
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "stale-and-gone.ndax"
            source_path.write_bytes(b"about to disappear like the real world's 12")
            db = self.factory()
            source = self._source(
                db,
                source_path,
                summary_status="ready",
                parser_version="nb:vOLD.00.00:r1",
            )
            db.close()
            source_path.unlink()  # now genuinely unreachable, like the real 12

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner.threading, "Thread"),
            ):
                first = scanner.start_capacity_summary_backfill()
                self.assertEqual(first["total"], 1)
                scanner._run_capacity_summary_backfill(
                    [source.id], first["id"], False, False
                )

            verify = self.factory()
            refreshed = verify.get(SourceFile, source.id)
            self.assertEqual(refreshed.location_status, "offline")
            # The totals it had before the upgrade remain displayed truthfully.
            self.assertEqual(refreshed.capacity_summary_status, "ready")
            verify.close()

            scanner._capacity_backfill_running = False
            scanner._capacity_backfill_job_id = None
            with patch.object(scanner, "SessionLocal", self.factory):
                second = scanner.start_capacity_summary_backfill()
            self.assertEqual(second["total"], 0)

    def test_identity_mismatch_selection_is_resumable_across_a_restart(self):
        """Spec 042 test 9: an interrupted preparation pass resumes rather
        than restarting from zero. Only the source actually rebuilt drops
        out of the next startup's candidate set; the untouched one remains."""
        with TemporaryDirectory() as folder:
            done_path = Path(folder) / "done.ndax"
            done_path.write_bytes(b"already migrated by the interrupted pass")
            remaining_path = Path(folder) / "remaining.ndax"
            remaining_path.write_bytes(b"not yet migrated")

            current_identity = (
                parsing.current_parser_identity_for_extension("ndax")
                or parsing.PARSER_VERSION
            )
            db = self.factory()
            done = self._source(
                db,
                done_path,
                summary_status="ready",
                # Simulates a source the interrupted pass already finished:
                # its own registration was already brought forward.
                parser_version=current_identity,
            )
            remaining = self._source(
                db,
                remaining_path,
                summary_status="ready",
                parser_version="nb:vOLD.00.00:r1",
            )
            db.close()

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner.threading, "Thread") as thread,
            ):
                result = scanner.start_capacity_summary_backfill()

            self.assertEqual(result["total"], 1)
            item_ids = {item["id"] for item in background_jobs.get_job(result["id"])["items"]}
            self.assertEqual(item_ids, {str(remaining.id)})
            self.assertNotIn(str(done.id), item_ids)

    def test_pending_copy_includes_ready_sources_with_missing_cache(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "cell.ndax"
            source_path.write_bytes(b"source")
            db = self.factory()
            self._source(db, source_path, summary_status="ready")
            scientific_preparation.set_state(db, "pending", reason="stable-copy")
            db.commit()
            db.close()

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner, "_has_current_scientific_cache", return_value=False),
                patch.object(scanner.threading, "Thread") as thread,
            ):
                result = scanner.start_capacity_summary_backfill()

            self.assertEqual(result["total"], 1)
            thread.return_value.start.assert_called_once_with()
            state_db = self.factory()
            self.assertEqual(
                scientific_preparation.get_state(state_db)["status"],
                "running",
            )
            job = background_jobs.get_job(result["id"])
            self.assertEqual(job["resource_mode"], "foreground")
            self.assertEqual(job["workers"], 1)
            state_db.close()

    def test_manual_prepare_missing_stays_serial_background_work(self):
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "manual.ndax"
            source_path.write_bytes(b"manual source")
            db = self.factory()
            self._source(db, source_path, summary_status="ready")
            db.close()

            with (
                patch.object(scanner, "SessionLocal", self.factory),
                patch.object(scanner, "_has_current_scientific_cache", return_value=False),
                patch.object(scanner.threading, "Thread") as thread,
            ):
                result = scanner.start_capacity_summary_backfill(prepare_missing=True)

            thread.return_value.start.assert_called_once_with()
            job = background_jobs.get_job(result["id"])
            self.assertEqual(job["resource_mode"], "background")
            self.assertEqual(job["workers"], 1)
            self.assertFalse(scanner._capacity_backfill_adaptive)

    def test_foreground_worker_count_is_bounded_by_half_the_cpus_and_four(self):
        self.assertEqual(
            scanner.scientific_preparation_worker_count(12, logical_cpus=16),
            4,
        )
        self.assertEqual(
            scanner.scientific_preparation_worker_count(12, logical_cpus=6),
            3,
        )
        self.assertEqual(
            scanner.scientific_preparation_worker_count(12, logical_cpus=2),
            1,
        )
        self.assertEqual(
            scanner.scientific_preparation_worker_count(1, logical_cpus=16),
            1,
        )

    def test_single_source_worker_is_process_safe_and_does_not_touch_sqlite(self):
        with TemporaryDirectory() as folder:
            source_job = {
                "id": 1,
                "hash": "f" * 64,
                "path": str(Path(folder) / "missing.ndax"),
                "size": 0,
                "filename": "missing.ndax",
                "summary_was_ready": False,
                "prepare_all_missing": True,
            }
            with ProcessPoolExecutor(max_workers=1) as executor:
                result = executor.submit(
                    scanner._prepare_capacity_source_worker,
                    source_job,
                ).result(timeout=20)

        self.assertFalse(result["ok"])
        self.assertEqual(result["location_status"], "offline")

    def test_background_request_is_one_way_and_updates_job_diagnostics(self):
        job_id = background_jobs.create_job(
            kind="scientific_preparation",
            title="Preparing copied library",
            description="Preparing sources",
            total=3,
        )
        scanner._capacity_backfill_running = True
        scanner._capacity_backfill_adaptive = True
        scanner._capacity_backfill_foreground_active = True
        scanner._capacity_backfill_job_id = job_id

        result = scanner.request_capacity_backfill_background()

        self.assertEqual(
            result,
            {
                "jobId": job_id,
                "resourceMode": "background",
                "workers": 1,
                "transitionPending": True,
            },
        )
        self.assertTrue(scanner._capacity_backfill_background_requested.is_set())
        snapshot = background_jobs.get_job(job_id)
        self.assertEqual(snapshot["resource_mode"], "background")
        self.assertTrue(snapshot["transition_pending"])

    def test_non_copied_preparation_cannot_be_promoted_or_switched(self):
        scanner._capacity_backfill_running = True
        scanner._capacity_backfill_adaptive = False
        scanner._capacity_backfill_job_id = 999

        self.assertIsNone(scanner.request_capacity_backfill_background())
        self.assertFalse(scanner._capacity_backfill_background_requested.is_set())

    def test_adaptive_scheduler_drains_then_runs_remaining_sources_serially(self):
        with TemporaryDirectory() as folder:
            db = self.factory()
            sources = []
            for index in range(4):
                path = Path(folder) / f"cell-{index}.ndax"
                path.write_bytes(f"source-{index}".encode())
                sources.append(self._source(db, path))
            job_id = background_jobs.create_job(
                kind="scientific_preparation",
                title="Preparing copied library",
                description="Preparing sources",
                total=len(sources),
                items=[{"id": source.id, "label": source.filename} for source in sources],
            )
            calls: list[tuple[int, str]] = []
            foreground_barrier = threading.Barrier(2)

            def worker(source_job):
                thread_name = threading.current_thread().name
                calls.append((source_job["id"], thread_name))
                if "ThreadPoolExecutor" in thread_name:
                    foreground_barrier.wait(timeout=5)
                    scanner._capacity_backfill_background_requested.set()
                return {
                    "ok": True,
                    "built": False,
                    "info": {
                        "total_charge_capacity_mah": 1.0,
                        "total_discharge_capacity_mah": 0.9,
                        "max_discharge_capacity_mah": 0.9,
                    },
                    "location_status": None,
                }

            with (
                patch.object(scanner, "ProcessPoolExecutor", ThreadPoolExecutor),
                patch.object(scanner, "scientific_preparation_worker_count", return_value=2),
                patch.object(scanner, "_prepare_capacity_source_worker", side_effect=worker),
            ):
                ready, failed = scanner._run_adaptive_capacity_preparation(
                    db,
                    [source.id for source in sources],
                    job_id,
                    True,
                )

            self.assertEqual((ready, failed), (4, 0))
            foreground_calls = [
                source_id for source_id, name in calls if "ThreadPoolExecutor" in name
            ]
            serial_calls = [
                source_id for source_id, name in calls if "ThreadPoolExecutor" not in name
            ]
            self.assertEqual(len(foreground_calls), 2)
            self.assertEqual(len(serial_calls), 2)
            snapshot = background_jobs.get_job(job_id)
            self.assertEqual(snapshot["resource_mode"], "background")
            self.assertEqual(snapshot["workers"], 1)
            self.assertFalse(snapshot["transition_pending"])
            db.close()

    def test_foreground_pool_failure_falls_back_to_serial(self):
        with TemporaryDirectory() as folder:
            db = self.factory()
            sources = []
            for index in range(2):
                path = Path(folder) / f"fallback-{index}.ndax"
                path.write_bytes(f"fallback-{index}".encode())
                sources.append(self._source(db, path))
            job_id = background_jobs.create_job(
                kind="scientific_preparation",
                title="Preparing copied library",
                description="Preparing sources",
                total=len(sources),
                items=[{"id": source.id, "label": source.filename} for source in sources],
            )

            class BrokenExecutor:
                def __init__(self, *args, **kwargs):
                    raise RuntimeError("pool unavailable")

            result = {
                "ok": True,
                "built": False,
                "info": {
                    "total_charge_capacity_mah": 1.0,
                    "total_discharge_capacity_mah": 0.9,
                    "max_discharge_capacity_mah": 0.9,
                },
                "location_status": None,
            }
            with (
                patch.object(scanner, "ProcessPoolExecutor", BrokenExecutor),
                patch.object(scanner, "scientific_preparation_worker_count", return_value=2),
                patch.object(scanner, "_prepare_capacity_source_worker", return_value=result),
            ):
                ready, failed = scanner._run_adaptive_capacity_preparation(
                    db,
                    [source.id for source in sources],
                    job_id,
                    True,
                )

            self.assertEqual((ready, failed), (2, 0))
            self.assertEqual(background_jobs.get_job(job_id)["completed"], 2)
            db.close()

    def test_stale_scientific_worker_result_is_discarded_for_success_or_failure(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "stale-worker.ndax"
            path.write_bytes(b"source-before-worker")
            db = self.factory()
            source = self._source(db, path, summary_status="pending")
            job_id = background_jobs.create_job(
                kind="scientific_preparation",
                title="Preparing source",
                description="stale result test",
                total=1,
                items=[{"id": source.id, "label": source.filename}],
            )
            source_job = scanner._capacity_source_job(
                source,
                prepare_all_missing=True,
            )
            db.commit()

            # Publish the replacement through a different session. The
            # publication session has expire-on-commit disabled, so the
            # regression must prove that _apply_capacity_source_result
            # refreshes the row before comparing the immutable worker job.
            replacement_db = self.factory()
            replacement = replacement_db.get(SourceFile, source.id)
            replacement.hash = "f" * 64
            replacement.parse_status = "parsing"
            replacement.parse_error = "current state"
            replacement.capacity_summary_status = "pending"
            replacement_db.commit()
            replacement_db.close()
            result = {
                "ok": True,
                "built": True,
                "info": {
                    "parser_version": "new-parser",
                    "rows": 4,
                    "cycles": 2,
                    "total_charge_capacity_mah": 1.0,
                    "total_discharge_capacity_mah": 0.9,
                    "max_discharge_capacity_mah": 0.9,
                },
            }
            self.assertEqual(
                scanner._apply_capacity_source_result(db, job_id, source_job, result),
                (0, 0),
            )
            db.refresh(source)
            self.assertEqual(source.parse_status, "parsing")
            self.assertEqual(source.parse_error, "current state")
            self.assertEqual(
                background_jobs.get_job(job_id)["counters"]["stale"],
                1,
            )
            self.assertEqual(
                scanner._apply_capacity_source_result(
                    db,
                    job_id,
                    source_job,
                    {"ok": False, "error": "old worker failure"},
                ),
                (0, 0),
            )
            self.assertEqual(
                background_jobs.get_job(job_id)["counters"]["stale"],
                2,
            )
            db.close()


if __name__ == "__main__":
    unittest.main()
