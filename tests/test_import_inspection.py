from backend.app.services.filesystem_cleanup import TemporaryDirectory
import tempfile
import time
import unittest
import sys
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services import import_inspection


class ImportInspectionTests(unittest.TestCase):
    def test_worker_bound_is_one_to_four(self):
        self.assertEqual(import_inspection.inspection_worker_count(0), 1)
        self.assertEqual(import_inspection.inspection_worker_count(1), 1)
        self.assertEqual(import_inspection.inspection_worker_count(3), 3)
        self.assertEqual(import_inspection.inspection_worker_count(1000), 4)

    def test_strategy_keeps_small_batches_serial(self):
        self.assertEqual(import_inspection.inspection_strategy(25), "serial")
        self.assertEqual(import_inspection.inspection_strategy(26), "multiprocessing")

    def test_sampled_estimate_uses_selected_worker_count(self):
        self.assertAlmostEqual(
            import_inspection.inspection_estimate_seconds(1.0, 10, "serial", 1),
            10.0,
        )
        self.assertAlmostEqual(
            import_inspection.inspection_estimate_seconds(1.0, 100, "multiprocessing", 4),
            25.75,
        )

    def test_small_batch_reuses_first_sample_and_reports_reading_phases(self):
        paths = [f"file-{index}.ndax" for index in range(3)]
        calls = []
        phases = []

        def fake_inspect(path: str):
            calls.append(path)
            index = int(Path(path).stem.split("-")[1])
            return import_inspection.FileInspection(path, Path(path).name, index, index, "ndax", str(index), {})

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
            result = import_inspection.inspect_files(paths, on_phase=phases.append)

        self.assertEqual([item.path for item in result], paths)
        self.assertEqual(calls, paths)
        self.assertEqual([event["phase"] for event in phases], ["sampling", "sampling", "reading", "reading", "reading"])
        self.assertFalse(any(event["phase"] == "starting_workers" for event in phases))
        self.assertEqual(
            [event["progress_percent"] for event in phases],
            sorted(event["progress_percent"] for event in phases),
        )

    def test_large_batch_reports_worker_startup_before_reads(self):
        paths = [f"file-{index}.ndax" for index in range(26)]
        phases = []

        def fake_inspect(path: str):
            index = int(Path(path).stem.split("-")[1])
            return import_inspection.FileInspection(path, Path(path).name, index, index, "ndax", str(index), {})

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect), \
            patch.object(import_inspection.time, "sleep") as sleep:
            result = import_inspection.inspect_files(
                paths,
                on_phase=phases.append,
                executor_cls=ThreadPoolExecutor,
            )

        self.assertEqual(len(result), len(paths))
        startup = [event for event in phases if event["phase"] == "starting_workers"]
        self.assertEqual([event["phase_current"] for event in startup], [1, 2, 3, 4])
        self.assertEqual(startup[-1]["strategy"], "multiprocessing")
        self.assertEqual(startup[-1]["worker_count"], 4)
        self.assertTrue(any(event["phase"] == "reading" for event in phases))
        self.assertEqual(sleep.call_count, 4)
        self.assertEqual(
            [event["progress_percent"] for event in phases],
            sorted(event["progress_percent"] for event in phases),
        )
        self.assertTrue(
            all(
                import_inspection.cached_header_metadata(str(index), index, index) == {}
                for index in range(1, 26)
            )
        )

    def test_parallel_results_restore_input_order(self):
        paths = [f"file-{index}.ndax" for index in range(8)]

        def fake_inspect(path: str):
            index = int(Path(path).stem.split("-")[1])
            time.sleep((7 - index) * 0.001)
            return import_inspection.FileInspection(path, Path(path).name, index, index, "ndax", str(index), {})

        completed = []
        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
            result = import_inspection.inspect_files(
                paths,
                on_completed=completed.append,
                executor_cls=ThreadPoolExecutor,
            )

        self.assertEqual([item.path for item in result], paths)
        self.assertCountEqual(completed, paths)

    def test_inspection_returns_one_outcome_per_path_when_one_file_fails(self):
        paths = ["good-0.ndax", "broken.ndax", "good-2.ndax"]

        def fake_inspect(path: str):
            if path == paths[1]:
                raise import_inspection.SourceInspectionRejection("broken source")
            index = int(Path(path).stem.split("-")[-1])
            return import_inspection.FileInspection(
                path,
                Path(path).name,
                index,
                index,
                "ndax",
                str(index),
                {},
            )

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
            result = import_inspection.inspect_files(paths)

        self.assertEqual([item.path for item in result], paths)
        self.assertEqual([item.inspection is not None for item in result], [True, False, True])
        self.assertEqual(result[1].error, "broken source")

    def test_parallel_inspection_keeps_later_files_after_failure(self):
        paths = [f"file-{index}.ndax" for index in range(26)]

        def fake_inspect(path: str):
            if path == paths[9]:
                raise import_inspection.SourceInspectionRejection("parallel failure")
            index = int(Path(path).stem.split("-")[1])
            return import_inspection.FileInspection(
                path,
                Path(path).name,
                index,
                index,
                "ndax",
                str(index),
                {},
            )

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
            result = import_inspection.inspect_files(paths, executor_cls=ThreadPoolExecutor)

        self.assertEqual(len(result), len(paths))
        self.assertEqual(result[9].error, "parallel failure")
        self.assertIsNotNone(result[25].inspection)

    def test_inspection_establishes_one_digest_then_uses_stat_guard(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "one-digest.ndax"
            path.write_bytes(b"one digest source")
            original_hash = import_inspection.parsing.compute_hash
            expected_hash = original_hash(path)
            with patch.object(
                import_inspection.parsing,
                "compute_hash",
                wraps=original_hash,
            ) as digest, patch.object(
                import_inspection.parsing,
                "read_header_metadata",
                return_value={},
            ):
                result = import_inspection.inspect_file(str(path))

        self.assertEqual(result.hash, expected_hash)
        self.assertEqual(digest.call_count, 1)

    def test_unexpected_adapter_defect_escapes_batch_inspection(self):
        paths = ["good.ndax", "defect.mpr"]

        def fake_inspect(path: str):
            if path == paths[1]:
                raise RuntimeError("adapter defect")
            return import_inspection.FileInspection(
                path,
                Path(path).name,
                1,
                1,
                "ndax",
                "hash",
                {},
            )

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
            with self.assertRaisesRegex(RuntimeError, "adapter defect"):
                import_inspection.inspect_files(paths)

    def test_moving_file_is_rejected_between_stat_snapshots(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.ndax"
            path.write_bytes(b"data")
            first = SimpleNamespace(st_mode=stat.S_IFREG, st_size=4, st_mtime_ns=1)
            second = SimpleNamespace(st_mode=stat.S_IFREG, st_size=5, st_mtime_ns=1)
            with patch.object(Path, "stat", side_effect=[first, second]):
                with patch.object(import_inspection.parsing, "compute_hash", return_value="hash"), \
                    patch.object(import_inspection.parsing, "read_header_metadata", return_value={}):
                    with self.assertRaisesRegex(ValueError, "changed during inspection"):
                        import_inspection.inspect_file(str(path))

    def test_xlsx_inspection_rejects_a_source_that_changes_during_metadata_read(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.xlsx"
            path.write_bytes(b"data")
            first = SimpleNamespace(st_mode=stat.S_IFREG, st_size=4, st_mtime_ns=1)
            second = SimpleNamespace(st_mode=stat.S_IFREG, st_size=5, st_mtime_ns=1)
            with patch.object(Path, "stat", side_effect=[first, second]):
                with patch.object(import_inspection.parsing, "compute_hash", return_value="hash"), \
                    patch.object(
                        import_inspection.parsing,
                        "read_header_metadata",
                        return_value={"source_format": "Neware Excel"},
                    ):
                    with self.assertRaisesRegex(ValueError, "changed during inspection"):
                        import_inspection.inspect_file(str(path))

    def test_exact_and_soft_match_rules_are_pure(self):
        candidate = import_inspection.ImportMatchCandidate(
            source_file_id=7,
            hash="exact",
            filename="old.ndax",
            barcode="barcode",
            channel="3",
            start_time="2025-01-01",
            remarks="remark",
            registered=True,
            archived=False,
            cell_id=9,
            cell_name="Cell 9",
            test_id=10,
            test_name="Imported file",
            path="C:/old.ndax",
            location_status="online",
            parse_status="unparsed",
        )
        snapshot = import_inspection.ImportIdentitySnapshot(
            exact_by_hash={candidate.hash: candidate},
            soft_candidates=(candidate,),
        )
        exact = import_inspection.match_import(snapshot, "exact", "new.ndax", {})
        self.assertEqual(exact["kind"], "exact_duplicate")
        soft = import_inspection.match_import(
            snapshot,
            "new-hash",
            "old.ndax",
            {"barcode": "barcode", "channel": "3"},
        )
        self.assertEqual(soft["kind"], "possible_update")

    def test_archived_exact_match_is_not_a_duplicate(self):
        candidate = import_inspection.ImportMatchCandidate(
            source_file_id=1, hash="archived", filename="old.ndax", barcode=None,
            channel=None, start_time=None, remarks=None, registered=False, archived=True,
            cell_id=2, cell_name="Archived", test_id=3, test_name="Imported file",
            path="C:/old.ndax", location_status="online", parse_status="unparsed",
        )
        snapshot = import_inspection.ImportIdentitySnapshot({"archived": candidate}, (candidate,))
        self.assertIsNone(import_inspection.match_import(snapshot, "archived", "old.ndax", {}))

    def test_assert_source_fingerprint_without_verify_hash_uses_single_stat(self):
        path = Path("C:/data/cell.ndax")
        fingerprint = import_inspection.parsing.SourceFingerprint("abc", 100, 12345)
        ok_stat = SimpleNamespace(st_mode=stat.S_IFREG, st_size=100, st_mtime_ns=12345)
        with patch.object(Path, "stat", return_value=ok_stat) as stat_mock:
            import_inspection.parsing.assert_source_fingerprint(path, fingerprint, verify_hash=False)
        self.assertEqual(stat_mock.call_count, 1)

    def test_inspect_files_network_io_uses_threaded_strategy_without_worker_sleep(self):
        paths = [f"file-{index}.ndax" for index in range(80)]
        phases = []

        def fake_inspect(path: str, *, is_cancelled=None):
            index = int(Path(path).stem.split("-")[1])
            return import_inspection.FileInspection(path, Path(path).name, index + 1, index + 1, "ndax", str(index), {})

        with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect), \
            patch.object(import_inspection.time, "sleep") as sleep:
            result = import_inspection.inspect_files(
                paths,
                on_phase=phases.append,
                network_io=True,
            )

        self.assertEqual([item.path for item in result], paths)
        self.assertEqual(sleep.call_count, 0)
        self.assertFalse(any(event["phase"] == "starting_workers" for event in phases))
        reading_events = [event for event in phases if event["phase"] == "reading"]
        self.assertEqual(reading_events[-1]["strategy"], "threaded")
        # Spec 128 P3 raised the network thread cap from 8 to 16, Spec 132.1 to 64.
        self.assertEqual(reading_events[-1]["worker_count"], 64)

    def test_inspect_files_cancellation_stops_remaining_work_and_hashing(self):
        with TemporaryDirectory() as tmp:
            first = Path(tmp) / "first.ndax"
            second = Path(tmp) / "second.ndax"
            first.write_bytes(b"first-content")
            second.write_bytes(b"second-content")
            cancelled = False
            calls = []

            def fake_inspect(path: str, *, is_cancelled=None):
                nonlocal cancelled
                calls.append(path)
                if len(calls) == 1:
                    cancelled = True
                    return import_inspection.FileInspection(path, Path(path).name, 10, 1, "ndax", "h1", {})
                if is_cancelled is not None and is_cancelled():
                    raise import_inspection.ImportInspectionCancelled("cancelled")
                return import_inspection.FileInspection(path, Path(path).name, 10, 1, "ndax", "h2", {})

            with patch.object(import_inspection, "inspect_file", side_effect=fake_inspect):
                with self.assertRaises(import_inspection.ImportInspectionCancelled):
                    import_inspection.inspect_files(
                        [str(first), str(second)],
                        is_cancelled=lambda: cancelled,
                    )
            self.assertEqual(calls, [str(first)])

            with self.assertRaises(import_inspection.parsing.SourceReadCancelled):
                import_inspection.parsing.compute_hash(first, cancel_check=lambda: True)


if __name__ == "__main__":
    unittest.main()
