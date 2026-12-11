from backend.app.services.filesystem_cleanup import TemporaryDirectory
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import Cell, CellFolderWatch, CellFolderWatchCandidate, SourceFile, Test, TestFile
from app.routers import files
from app.services import cell_folder_watch, cloud_files, import_inspection, parsing
from tests.db_template import copy_schema  # noqa: E402


class CellFolderWatchTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        return factory(), engine

    def add_watch(self, db, folder: Path):
        source_path = folder / "part-01.ndax"
        source_path.write_bytes(b"existing")
        source = SourceFile(
            hash="a" * 64,
            path=str(source_path),
            filename=source_path.name,
            size=source_path.stat().st_size,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        cell = Cell(name=f"Cell {folder.name}")
        test = Test(cell=cell, name="Imported file")
        link = TestFile(test=test, file=source, position=0)
        watch = CellFolderWatch(
            cell=cell,
            folder_path=str(folder),
            enabled=True,
            pattern_kind="glob",
            pattern="*.ndax",
            extensions=["ndax"],
            source_formats=[],
            ordering_rule="timestamp_filename_hash",
        )
        db.add_all([cell, source, test, link, watch])
        db.commit()
        return cell, watch

    @staticmethod
    def inspection(path: Path, *, hash_value: str, start_time: str = "2026-08-20T10:00:00"):
        stat = path.stat()
        return import_inspection.FileInspection(
            path=str(path),
            filename=path.name,
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
            ext=path.suffix.lower().lstrip("."),
            hash=hash_value,
            metadata={"source_format": "neware_ndax", "start_time": start_time},
        )

    def run_twice(self, db, now, *, stability_seconds=0, retry_count=3):
        first = cell_folder_watch.run_folder_watch_pass(
            db,
            monitor_enabled=True,
            automation_paused=False,
            stability_seconds=stability_seconds,
            retry_count=retry_count,
            now=now,
        )
        second = cell_folder_watch.run_folder_watch_pass(
            db,
            monitor_enabled=True,
            automation_paused=False,
            stability_seconds=stability_seconds,
            retry_count=retry_count,
            now=now + timedelta(seconds=max(1, stability_seconds)),
        )
        return first, second

    def test_validation_and_ordering_are_deterministic(self):
        with TemporaryDirectory() as directory:
            clean = cell_folder_watch.validate_watch_config(
                {
                    "folder_path": directory,
                    "pattern_kind": "glob",
                    "pattern": "*.ndax",
                    "extensions": [".ndax"],
                    "ordering_rule": "filename",
                }
            )
            self.assertEqual(clean["extensions"], ["ndax"])
            self.assertEqual(clean["ordering_rule"], "filename")
            with self.assertRaisesRegex(ValueError, "regular expression"):
                cell_folder_watch.validate_watch_config(
                    {
                        "folder_path": directory,
                        "pattern_kind": "regex",
                        "pattern": "[",
                        "extensions": ["ndax"],
                    }
                )
        self.assertLess(
            cell_folder_watch.candidate_order_key("part-2.ndax", "2026-08-20T10:00:00", "b" * 64),
            cell_folder_watch.candidate_order_key("part-10.ndax", "2026-08-20T10:00:00", "a" * 64),
        )

    def test_settings_preview_ignores_subfolders_and_filters_extensions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "part-01.ndax").write_bytes(b"one")
            (root / "ignore.mpr").write_bytes(b"other")
            nested = root / "nested"
            nested.mkdir()
            (nested / "part-02.ndax").write_bytes(b"two")
            preview = cell_folder_watch.preview_watch_files(
                {
                    "folder_path": str(root),
                    "pattern_kind": "glob",
                    "pattern": "part-*.ndax",
                    "extensions": ["ndax"],
                }
            )
            self.assertEqual(
                [item["relative_path"] for item in preview["files"]],
                ["part-01.ndax"],
            )

    def test_settings_preview_accepts_multiple_supported_extensions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "part-01.ndax").write_bytes(b"one")
            (root / "part-02.mpr").write_bytes(b"two")
            preview = cell_folder_watch.preview_watch_files(
                {
                    "folder_path": str(root),
                    "pattern_kind": "glob",
                    "pattern": "part-*",
                    "extensions": ["ndax", ".mpr", "ndax"],
                }
            )
            self.assertEqual(
                [item["filename"] for item in preview["files"]],
                ["part-01.ndax", "part-02.mpr"],
            )

    def test_stable_candidate_is_inspected_and_attached_through_existing_lifecycle(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"candidate")
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                inspect_chain = Mock(
                    return_value={"inspection_complete": True, "findings": [], "can_submit": True}
                )
                attach = Mock()
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection),
                    patch.object(files, "inspect_cell_continuation_sources", inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    first, second = self.run_twice(
                        db,
                        datetime(2026, 8, 20, tzinfo=timezone.utc),
                    )
                self.assertEqual(first[0]["status"], "waiting_for_stability")
                self.assertEqual(second[0]["status"], "attached")
                self.assertEqual(second[0]["attached"], 1)
                attach.assert_called_once()
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
                self.assertEqual(inspect_chain.call_count, 1)
        finally:
            engine.dispose()

    def test_baseline_file_is_ignored_until_explicit_retry(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                baseline_path = folder / "part-02.ndax"
                baseline_path.write_bytes(b"already present")
                cell_folder_watch.initialize_watch_baseline(db, watch)
                db.commit()

                baseline = db.query(CellFolderWatchCandidate).one()
                self.assertEqual(baseline.status, "ignored")
                self.assertIn("not selected", baseline.message or "")
                self.assertEqual(
                    cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"][0]["status"],
                    "ignored",
                )

                inspection = self.inspection(baseline_path, hash_value="b" * 64)
                inspect_chain = Mock(
                    return_value={"inspection_complete": True, "findings": [], "can_submit": True}
                )
                attach = Mock()
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(files, "inspect_cell_continuation_sources", inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    result = cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=False,
                        stability_seconds=0,
                        retry_count=3,
                        now=datetime(2026, 8, 20, tzinfo=timezone.utc),
                    )
                self.assertEqual(result[0]["status"], "ready")
                inspect.assert_not_called()
                attach.assert_not_called()

                cell_folder_watch.reset_candidate(db, cell.id, baseline.id)
                db.commit()
                retry_now = datetime.now(timezone.utc) + timedelta(seconds=1)
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection),
                    patch.object(files, "inspect_cell_continuation_sources", inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    result = cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=False,
                        stability_seconds=0,
                        retry_count=3,
                        now=retry_now,
                    )
                self.assertEqual(result[0]["status"], "attached")
                self.assertEqual(result[0]["attached"], 1)
                inspect_chain.assert_called()
                attach.assert_called_once()
        finally:
            engine.dispose()

    def test_unstable_candidate_is_not_inspected_until_stability_window_elapses(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, _watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"candidate")
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                attach = Mock()
                now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(
                        files,
                        "inspect_cell_continuation_sources",
                        return_value={"inspection_complete": True, "findings": [], "can_submit": True},
                    ),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    first = cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=False,
                        now=now,
                        stability_seconds=10,
                        retry_count=3,
                    )
                    second = cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=False,
                        stability_seconds=10,
                        retry_count=3,
                        now=now + timedelta(seconds=5),
                    )
                    self.assertEqual(first[0]["status"], "waiting_for_stability")
                    self.assertEqual(second[0]["status"], "waiting_for_stability")
                    inspect.assert_not_called()
                    attach.assert_not_called()
                    third = cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=False,
                        stability_seconds=10,
                        retry_count=3,
                        now=now + timedelta(seconds=10),
                    )
                self.assertEqual(third[0]["status"], "attached")
                inspect.assert_called_once()
        finally:
            engine.dispose()

    def test_duplicate_content_in_this_chain_is_skipped_silently(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, _watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"duplicate")
                inspection = self.inspection(candidate_path, hash_value="a" * 64)
                with patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect:
                    _first, second = self.run_twice(
                        db,
                        datetime(2026, 8, 20, tzinfo=timezone.utc),
                    )
                self.assertEqual(second[0]["status"], "ready")
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
                inspect.assert_called_once()
        finally:
            engine.dispose()

    def test_duplicate_content_in_another_cell_is_actionable(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                watch_folder = folder / "watch"
                watch_folder.mkdir()
                _cell, _watch = self.add_watch(db, watch_folder)
                other_source_path = folder / "other.ndax"
                other_source_path.write_bytes(b"other")
                other_cell = Cell(name="Other cell")
                other_test = Test(cell=other_cell, name="Imported file")
                other_source = SourceFile(
                    hash="b" * 64,
                    path=str(other_source_path),
                    filename=other_source_path.name,
                    size=other_source_path.stat().st_size,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                )
                db.add_all([other_cell, other_source, other_test, TestFile(test=other_test, file=other_source, position=0)])
                db.commit()
                candidate_path = watch_folder / "part-02.ndax"
                candidate_path.write_bytes(b"candidate")
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                with patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection):
                    _first, second = self.run_twice(
                        db,
                        datetime(2026, 8, 20, tzinfo=timezone.utc),
                    )
                self.assertEqual(second[0]["status"], "candidates_pending")
                candidate = db.query(CellFolderWatchCandidate).one()
                self.assertEqual(candidate.status, "duplicate")
                self.assertIn("Other cell", candidate.message)
        finally:
            engine.dispose()

    def test_blocking_candidate_attaches_only_the_valid_prefix(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, _watch = self.add_watch(db, folder)
                first_path = folder / "part-02.ndax"
                second_path = folder / "part-03.ndax"
                first_path.write_bytes(b"first")
                second_path.write_bytes(b"second")
                inspections = {
                    str(first_path.resolve()): self.inspection(first_path, hash_value="b" * 64),
                    str(second_path.resolve()): self.inspection(second_path, hash_value="c" * 64),
                }
                def inspect(path):
                    return inspections[str(Path(path).resolve())]

                def inspect_chain(_cell_id, request, _db):
                    if len(request.sources) == 1:
                        return {"inspection_complete": True, "findings": [], "can_submit": True}
                    return {
                        "inspection_complete": True,
                        "findings": [{"severity": "blocking", "message": "Protocol gap"}],
                        "can_submit": False,
                    }

                attach = Mock()
                now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", side_effect=inspect),
                    patch.object(files, "inspect_cell_continuation_sources", side_effect=inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    self.run_twice(db, now)
                self.assertEqual(attach.call_count, 1)
                remaining = db.query(CellFolderWatchCandidate).one()
                self.assertEqual(remaining.filename, second_path.name)
                self.assertEqual(remaining.status, "blocked_by_finding")
        finally:
            engine.dispose()

    def test_confirmation_candidate_is_parked_without_acknowledgement_or_attach(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, _watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"candidate")
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                attach = Mock()
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection),
                    patch.object(
                        files,
                        "inspect_cell_continuation_sources",
                        return_value={
                            "inspection_complete": True,
                            "findings": [{"severity": "confirmation", "message": "Review timestamp overlap"}],
                            "can_submit": False,
                        },
                    ),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    self.run_twice(db, datetime(2026, 8, 20, tzinfo=timezone.utc))
                candidate = db.query(CellFolderWatchCandidate).one()
                self.assertEqual(candidate.status, "needs_confirmation")
                attach.assert_not_called()
        finally:
            engine.dispose()

    def test_ambiguous_ordering_attaches_nothing(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, _watch = self.add_watch(db, folder)
                first_path = folder / "one" / "same.ndax"
                second_path = folder / "two" / "same.ndax"
                first_path.parent.mkdir()
                second_path.parent.mkdir()
                first_path.write_bytes(b"one")
                second_path.write_bytes(b"two")
                first = self.inspection(first_path, hash_value="b" * 64)
                second = self.inspection(second_path, hash_value="b" * 64)
                inspect_by_path = {
                    str(first_path.resolve()): first,
                    str(second_path.resolve()): second,
                }
                attach = Mock()
                with (
                    patch.object(
                        cell_folder_watch,
                        "_iter_files",
                        return_value=[first_path, second_path],
                    ),
                    patch.object(
                        cell_folder_watch.import_inspection,
                        "inspect_file",
                        side_effect=lambda path: inspect_by_path[str(Path(path).resolve())],
                    ),
                    patch.object(files, "inspect_cell_continuation_sources") as inspect_chain,
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    self.run_twice(db, datetime(2026, 8, 20, tzinfo=timezone.utc))
                self.assertEqual(inspect_chain.call_count, 0)
                attach.assert_not_called()
                self.assertEqual(
                    {candidate.status for candidate in db.query(CellFolderWatchCandidate).all()},
                    {"ambiguous_order"},
                )
        finally:
            engine.dispose()

    def test_missing_folder_does_not_disable_watch_and_scheduler_gates_are_fail_closed(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory) / "missing"
                folder.mkdir()
                _cell, watch = self.add_watch(db, folder)
                (folder / "part-01.ndax").unlink()
                folder.rmdir()
                now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                self.assertEqual(
                    cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=False,
                        automation_paused=False,
                        stability_seconds=0,
                        retry_count=3,
                        now=now,
                    ),
                    [],
                )
                self.assertEqual(
                    cell_folder_watch.run_folder_watch_pass(
                        db,
                        monitor_enabled=True,
                        automation_paused=True,
                        stability_seconds=0,
                        retry_count=3,
                        now=now,
                    ),
                    [],
                )
                result = cell_folder_watch.run_folder_watch_pass(
                    db,
                    monitor_enabled=True,
                    automation_paused=False,
                    stability_seconds=0,
                    retry_count=3,
                    now=now,
                )
                self.assertEqual(result[0]["status"], "folder_missing")
                db.refresh(watch)
                self.assertTrue(watch.enabled)
                self.assertEqual(watch.last_status, "folder_missing")
                payload = cell_folder_watch.watch_payload(
                    watch,
                    global_monitor_enabled=False,
                )
                self.assertEqual(payload["status"], "paused")
                self.assertIn("source monitoring is disabled", payload["status_message"])
        finally:
            engine.dispose()

    def test_ignored_candidate_remains_visible_until_retry(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                candidate = CellFolderWatchCandidate(
                    watch=watch,
                    path=str(folder / "part-02.ndax"),
                    filename="part-02.ndax",
                    status="needs_confirmation",
                    stability_state="stable",
                )
                db.add(candidate)
                db.commit()
                self.assertTrue(cell_folder_watch.delete_candidate(db, cell.id, candidate.id))
                db.commit()
                self.assertEqual(
                    cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"][0]["status"],
                    "ignored",
                )
                cell_folder_watch.reset_candidate(db, cell.id, candidate.id)
                db.commit()
                self.assertEqual(
                    cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"][0]["status"],
                    "pending_stability",
                )
        finally:
            engine.dispose()


class IgnoreDuringCheckTests(unittest.TestCase):
    """Owner item (Spec 131 review): an Ignore that lands while a check reads wins."""

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)
    run_twice = CellFolderWatchTests.run_twice

    def test_a_file_ignored_while_the_chain_is_inspected_is_not_attached(self):
        db, engine = self.make_session()
        other = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, _watch = self.add_watch(db, folder)
                path = folder / "part-02.ndax"
                path.write_bytes(b"candidate")

                def ignore_meanwhile(*_args, **_kwargs):
                    # The user presses Ignore in the app between the check's commit and its attach.
                    [row] = other.query(CellFolderWatchCandidate).all()
                    self.assertTrue(cell_folder_watch.delete_candidate(other, cell.id, row.id))
                    other.commit()
                    return {"inspection_complete": True, "findings": [], "can_submit": True}

                attach = Mock()
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file",
                                 return_value=self.inspection(path, hash_value="b" * 64)),
                    patch.object(files, "inspect_cell_continuation_sources", side_effect=ignore_meanwhile),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    _first, second = self.run_twice(db, datetime(2026, 8, 20, tzinfo=timezone.utc))
                attach.assert_not_called()
                self.assertEqual(second[0]["attached"], 0)
                [row] = db.query(CellFolderWatchCandidate).all()
                db.refresh(row)
                self.assertEqual(row.status, "ignored")
        finally:
            other.close()
            engine.dispose()


class OnlineOnlyFolderWatchTests(unittest.TestCase):
    """Spec 131 E / 131.1: a new online-only file waits unread; it is added once it is local."""

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)
    run_twice = CellFolderWatchTests.run_twice

    def online_only(self):
        """Fake placeholder attributes for the named files; nothing touches OneDrive."""
        real = cloud_files.stat_cloud_only
        return patch.object(
            cloud_files,
            "stat_cloud_only",
            side_effect=lambda value: getattr(value, "st_size", None) in self.cloud_sizes or real(value),
        )

    def unread(self):
        """Any read of the file's content fails the test."""
        error = AssertionError("the online-only file was read")
        return (
            patch.object(parsing, "capture_source_fingerprint", side_effect=error),
            patch.object(parsing, "compute_hash", side_effect=error),
        )

    def test_a_new_online_only_file_waits_unread_and_is_added_once_downloaded(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, _watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"c" * 2048)
                self.cloud_sizes = {2048}
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                inspect_chain = Mock(return_value={"inspection_complete": True, "findings": [], "can_submit": True})
                attach = Mock()
                fingerprint, digest = self.unread()
                now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                with (
                    self.online_only(),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(files, "inspect_cell_continuation_sources", inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    with fingerprint, digest:
                        _first, second = self.run_twice(db, now)
                        third = cell_folder_watch.run_folder_watch_pass(
                            db, monitor_enabled=True, automation_paused=False,
                            stability_seconds=0, retry_count=3, now=now + timedelta(minutes=5),
                        )
                        inspect.assert_not_called()
                        attach.assert_not_called()
                        self.assertEqual(second[0]["status"], "candidates_pending")
                        self.assertEqual(third[0]["status"], "candidates_pending")
                        candidate = db.query(CellFolderWatchCandidate).one()
                        self.assertEqual(candidate.status, cell_folder_watch.ONLINE_ONLY_STATUS)
                        self.assertEqual(candidate.attempt_count, 0)
                        self.assertIn("Stored online only (2 KB)", candidate.message)
                        self.assertIn("Download it in OneDrive and tracking will add it.", candidate.message)
                        payload = cell_folder_watch.watch_payload(_watch, global_monitor_enabled=True)["candidates"][0]
                        self.assertEqual(payload["status"], "online_only")
                        self.assertNotIn("can_append", payload)

                        # Retry does not download it: the file waits again.
                        cell_folder_watch.reset_candidate(db, cell.id, candidate.id)
                        db.commit()
                        self.run_twice(db, datetime.now(timezone.utc) + timedelta(seconds=1))
                        inspect.assert_not_called()
                        self.assertEqual(candidate.status, cell_folder_watch.ONLINE_ONLY_STATUS)

                    # The user downloads it in OneDrive: ordinary tracking adds it.
                    self.cloud_sizes = set()
                    result = cell_folder_watch.run_folder_watch_pass(
                        db, monitor_enabled=True, automation_paused=False,
                        stability_seconds=0, retry_count=3, now=datetime.now(timezone.utc) + timedelta(minutes=10),
                    )
                self.assertEqual(result[0]["status"], "attached")
                inspect.assert_called_once()
                attach.assert_called_once()
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
        finally:
            engine.dispose()

    def test_download_without_asking_appends_without_waiting(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"c" * 2048)
                self.cloud_sizes = {2048}
                cloud_files.set_auto_download(db, True)
                db.commit()
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                attach = Mock()
                with (
                    self.online_only(),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(
                        files, "inspect_cell_continuation_sources",
                        return_value={"inspection_complete": True, "findings": [], "can_submit": True},
                    ),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    _first, second = self.run_twice(db, datetime(2026, 8, 20, tzinfo=timezone.utc))
                self.assertEqual(second[0]["status"], "attached")
                inspect.assert_called_once()
                attach.assert_called_once()
        finally:
            engine.dispose()


class OnlineOnlyFolderWatchOrderTests(unittest.TestCase):
    """Spec 131 review round 2 (M2): a waiting online-only file keeps its place in the order."""

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)
    run_twice = CellFolderWatchTests.run_twice
    online_only = OnlineOnlyFolderWatchTests.online_only

    def scan(self, db, minutes):
        return cell_folder_watch.run_folder_watch_pass(
            db, monitor_enabled=True, automation_paused=False, stability_seconds=0, retry_count=3,
            now=datetime(2026, 8, 20, tzinfo=timezone.utc) + timedelta(minutes=minutes),
        )

    def patches(self, inspections, attach):
        return (
            self.online_only(),
            patch.object(
                cell_folder_watch.import_inspection, "inspect_file",
                side_effect=lambda path: inspections[Path(path).name],
            ),
            patch.object(
                files, "inspect_cell_continuation_sources",
                return_value={"inspection_complete": True, "findings": [], "can_submit": True},
            ),
            patch.object(files, "attach_cell_continuations", attach),
        )

    @staticmethod
    def attached_names(attach):
        return [
            [Path(source.source_path).name for source in call.args[1].sources]
            for call in attach.call_args_list
        ]

    def by_name(self, db):
        return {row.filename: row for row in db.query(CellFolderWatchCandidate).all()}

    def test_a_later_local_file_waits_for_an_earlier_online_only_file(self):
        for ordering_rule in ("filename", "timestamp_filename_hash"):
            with self.subTest(ordering_rule=ordering_rule):
                db, engine = self.make_session()
                try:
                    with TemporaryDirectory() as directory:
                        folder = Path(directory)
                        _cell, watch = self.add_watch(db, folder)
                        watch.ordering_rule = ordering_rule
                        db.commit()
                        waiting = folder / "part-02.ndax"
                        waiting.write_bytes(b"c" * 2048)
                        later = folder / "part-03.ndax"
                        later.write_bytes(b"d" * 4096)
                        self.cloud_sizes = {2048}
                        inspections = {
                            waiting.name: self.inspection(waiting, hash_value="b" * 64, start_time="2026-08-20T10:00:00"),
                            later.name: self.inspection(later, hash_value="c" * 64, start_time="2026-08-21T10:00:00"),
                        }
                        attach = Mock()
                        with ExitStack() as stack:
                            for item in self.patches(inspections, attach):
                                stack.enter_context(item)
                            self.scan(db, 0)
                            self.scan(db, 1)
                            attach.assert_not_called()
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            self.assertIn("part-02.ndax", rows["part-03.ndax"].message)

                            # Downloaded in OneDrive: both follow in one attachment, the waiting file first.
                            self.cloud_sizes = set()
                            result = self.scan(db, 2)
                        self.assertEqual(result[0]["status"], "attached")
                        self.assertEqual(self.attached_names(attach), [["part-02.ndax", "part-03.ndax"]])
                        self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
                finally:
                    engine.dispose()

    def test_a_waiting_file_that_changes_still_holds_later_files(self):
        """Review round 5 (L1): a waiting online-only file whose size or modified
        time moves waits to settle again, and still holds the later files."""
        for ordering_rule in ("filename", "timestamp_filename_hash"):
            with self.subTest(ordering_rule=ordering_rule):
                db, engine = self.make_session()
                try:
                    with TemporaryDirectory() as directory:
                        folder = Path(directory)
                        _cell, watch = self.add_watch(db, folder)
                        watch.ordering_rule = ordering_rule
                        db.commit()
                        waiting = folder / "part-02.ndax"
                        waiting.write_bytes(b"c" * 2048)
                        later = folder / "part-03.ndax"
                        later.write_bytes(b"d" * 4096)
                        self.cloud_sizes = {2048, 2560}
                        inspections = {
                            waiting.name: self.inspection(waiting, hash_value="b" * 64, start_time="2026-08-20T10:00:00"),
                            later.name: self.inspection(later, hash_value="c" * 64, start_time="2026-08-21T10:00:00"),
                        }
                        attach = Mock()
                        with ExitStack() as stack:
                            for item in self.patches(inspections, attach):
                                stack.enter_context(item)
                            self.scan(db, 0)
                            self.scan(db, 1)
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            # The waiting file changes in the cloud (still online only).
                            waiting.write_bytes(b"e" * 2560)
                            self.scan(db, 2)
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, "pending_stability")
                            self.assertTrue(cell_folder_watch.holds_later_files(rows["part-02.ndax"]))
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            # The message names the holder's actual state.
                            self.assertIn("is still changing", rows["part-03.ndax"].message)
                            self.assertNotIn("online only", rows["part-03.ndax"].message)
                            attach.assert_not_called()
                            # Settled: it waits again as online only, the later file still behind it.
                            self.scan(db, 3)
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            self.assertIn("is stored online only", rows["part-03.ndax"].message)
                            attach.assert_not_called()
                finally:
                    engine.dispose()

    def test_retry_on_a_settling_waiting_file_keeps_holding_later_files(self):
        """Review round 6 (L2): Retry on a waiting file that waits to settle again
        keeps its hold, so the later file is not appended ahead of it."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                watch.ordering_rule = "filename"
                db.commit()
                waiting = folder / "part-02.ndax"
                waiting.write_bytes(b"c" * 2048)
                later = folder / "part-03.ndax"
                later.write_bytes(b"d" * 4096)
                self.cloud_sizes = {2048, 2560}
                inspections = {
                    waiting.name: self.inspection(waiting, hash_value="b" * 64),
                    later.name: self.inspection(later, hash_value="c" * 64),
                }
                attach = Mock()
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    waiting.write_bytes(b"e" * 2560)
                    self.scan(db, 2)
                    rows = self.by_name(db)
                    self.assertTrue(cell_folder_watch.holds_later_files(rows["part-02.ndax"]))
                    retried = cell_folder_watch.reset_candidate(db, cell.id, rows["part-02.ndax"].id)
                    db.commit()
                    self.assertEqual(retried.status, "pending_stability")
                    self.assertEqual(retried.stability_state, cell_folder_watch.HOLDING_STABILITY_STATE)
                    self.assertTrue(cell_folder_watch.holds_later_files(retried))
                    # While it waits to settle after the Retry, the later file stays behind it.
                    self.scan(db, 3)
                    rows = self.by_name(db)
                    self.assertEqual(rows["part-02.ndax"].status, "pending_stability")
                    self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                    attach.assert_not_called()
                    # Settled (Retry restarted its wait at the real clock): it waits as online only.
                    cell_folder_watch.run_folder_watch_pass(
                        db, monitor_enabled=True, automation_paused=False, stability_seconds=0, retry_count=3,
                        now=cell_folder_watch.utcnow() + timedelta(minutes=1),
                    )
                    rows = self.by_name(db)
                    self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                    self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                    attach.assert_not_called()
        finally:
            engine.dispose()

    def test_waiting_entries_the_watch_no_longer_matches_are_dropped(self):
        """Review round 6 (L3): after the watch's pattern or extensions change, a
        waiting entry the check now filters out holds nothing back."""
        for how in ("settings saved", "watch changed, then checked"):
            with self.subTest(how=how):
                db, engine = self.make_session()
                try:
                    with TemporaryDirectory() as directory:
                        folder = Path(directory)
                        cell, watch = self.add_watch(db, folder)
                        watch.ordering_rule = "filename"
                        db.commit()
                        waiting = folder / "part-02.ndax"
                        waiting.write_bytes(b"c" * 2048)
                        later = folder / "part-03.ndax"
                        later.write_bytes(b"d" * 4096)
                        self.cloud_sizes = {2048}
                        inspections = {later.name: self.inspection(later, hash_value="c" * 64)}
                        attach = Mock()
                        with ExitStack() as stack:
                            for item in self.patches(inspections, attach):
                                stack.enter_context(item)
                            self.scan(db, 0)
                            self.scan(db, 1)
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            if how == "settings saved":
                                cell_folder_watch.create_or_update_watch(db, cell.id, {
                                    "folder_path": str(folder), "pattern_kind": "glob", "pattern": "part-03*",
                                    "extensions": ["ndax"], "ordering_rule": "filename",
                                })
                                db.commit()
                                self.assertNotIn("part-02.ndax", self.by_name(db))
                            else:
                                watch.pattern = "part-03*"
                                db.commit()
                            result = self.scan(db, 2)
                        self.assertEqual(result[0]["status"], "attached")
                        self.assertEqual(self.attached_names(attach), [["part-03.ndax"]])
                        self.assertNotIn("part-02.ndax", self.by_name(db))
                finally:
                    engine.dispose()

    def test_online_only_files_are_added_in_order_as_they_are_downloaded(self):
        """A later file downloaded first still waits for the earlier one that is online only."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                watch.ordering_rule = "filename"
                db.commit()
                first = folder / "part-02.ndax"
                first.write_bytes(b"c" * 2048)
                second = folder / "part-03.ndax"
                second.write_bytes(b"d" * 3072)
                self.cloud_sizes = {2048, 3072}
                inspections = {
                    first.name: self.inspection(first, hash_value="b" * 64),
                    second.name: self.inspection(second, hash_value="c" * 64),
                }
                attach = Mock()
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    self.assertEqual(
                        {name: row.status for name, row in self.by_name(db).items()},
                        {"part-02.ndax": "online_only", "part-03.ndax": "online_only"},
                    )
                    # The later file is downloaded first: it waits for part-02.
                    self.cloud_sizes = {2048}
                    self.scan(db, 2)
                    rows = self.by_name(db)
                    self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                    self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                    attach.assert_not_called()
                    # Then the earlier one: both follow in order.
                    self.cloud_sizes = set()
                    self.scan(db, 3)
                self.assertEqual(self.attached_names(attach), [["part-02.ndax", "part-03.ndax"]])
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
        finally:
            engine.dispose()

    def test_a_held_file_is_not_read_until_it_can_follow(self):
        """Review round 3 (L1): the hold is decided before inspection."""
        for ordering_rule in ("filename", "timestamp_filename_hash"):
            with self.subTest(ordering_rule=ordering_rule):
                db, engine = self.make_session()
                try:
                    with TemporaryDirectory() as directory:
                        folder = Path(directory)
                        _cell, watch = self.add_watch(db, folder)
                        watch.ordering_rule = ordering_rule
                        db.commit()
                        waiting = folder / "part-02.ndax"
                        waiting.write_bytes(b"c" * 2048)
                        later = folder / "part-03.ndax"
                        later.write_bytes(b"d" * 4096)
                        self.cloud_sizes = {2048}
                        inspections = {
                            waiting.name: self.inspection(waiting, hash_value="b" * 64),
                            later.name: self.inspection(later, hash_value="c" * 64, start_time="2026-08-21T10:00:00"),
                        }
                        read: list[str] = []

                        def inspect(path):
                            read.append(Path(path).name)
                            return inspections[Path(path).name]

                        attach = Mock()
                        with ExitStack() as stack:
                            for item in self.patches(inspections, attach):
                                stack.enter_context(item)
                            stack.enter_context(patch.object(
                                cell_folder_watch.import_inspection, "inspect_file", side_effect=inspect,
                            ))
                            for minute in range(3):
                                self.scan(db, minute)
                            self.assertEqual(read, [])
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                            self.assertIsNone(rows["part-03.ndax"].hash)
                            self.cloud_sizes = set()
                            result = self.scan(db, 4)
                        self.assertEqual(result[0]["status"], "attached")
                        self.assertEqual(sorted(read), ["part-02.ndax", "part-03.ndax"])
                        self.assertEqual(self.attached_names(attach), [["part-02.ndax", "part-03.ndax"]])
                finally:
                    engine.dispose()

    def test_a_renamed_waiting_file_no_longer_holds_later_files(self):
        """Review round 3 (L3): a waiting entry the folder no longer lists is dropped."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                watch.ordering_rule = "filename"
                db.commit()
                first = folder / "part-02.ndax"
                first.write_bytes(b"c" * 2048)
                second = folder / "part-04.ndax"
                second.write_bytes(b"d" * 3072)
                self.cloud_sizes = {2048}
                inspections = {second.name: self.inspection(second, hash_value="c" * 64)}
                attach = Mock()
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    self.assertEqual(
                        self.by_name(db)["part-04.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS,
                    )
                    first.rename(folder / "part-05.ndax")
                    # An incomplete listing drops nothing.
                    with patch.object(cell_folder_watch, "_iter_files", return_value=[]):
                        self.scan(db, 2)
                    self.assertIn("part-02.ndax", self.by_name(db))
                    # The whole listing: the entry is dropped, and part-05 comes after part-04.
                    self.scan(db, 3)
                    self.scan(db, 4)
                    rows = self.by_name(db)
                    self.assertNotIn("part-02.ndax", rows)
                    self.assertEqual(self.attached_names(attach), [["part-04.ndax"]])
                    self.assertEqual(rows["part-05.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
        finally:
            engine.dispose()


class OnlineOnlyStartTimeOrderTests(unittest.TestCase):
    """Review round 4 (H1), 131.1: several online-only files with the default start-time order.

    Nothing is read while any of them is still online only (the order needs every
    start time); once the last is downloaded they are attached in start-time order.
    """

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)
    scan = OnlineOnlyFolderWatchOrderTests.scan
    attached_names = staticmethod(OnlineOnlyFolderWatchOrderTests.attached_names)
    online_only = OnlineOnlyFolderWatchTests.online_only

    def run_downloads(self, *, count, reverse):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                self.assertEqual(watch.ordering_rule, cell_folder_watch.DEFAULT_ORDERING)
                inspections = {}
                sizes = {}
                for index in range(count):
                    path = folder / f"part-{index + 2:02d}.ndax"
                    sizes[path.name] = 2048 + 1024 * index
                    path.write_bytes(bytes([99 + index]) * sizes[path.name])
                    day = (count - index) if reverse else (index + 1)
                    inspections[path.name] = self.inspection(
                        path, hash_value=chr(98 + index) * 64, start_time=f"2026-08-{10 + day:02d}T10:00:00",
                    )
                self.cloud_sizes = set(sizes.values())
                expected = sorted(inspections, key=lambda name: inspections[name].metadata["start_time"])
                reads: list[str] = []

                def inspect(path):
                    reads.append(Path(path).name)
                    return inspections[Path(path).name]

                attach = Mock()
                with (
                    self.online_only(),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", side_effect=inspect),
                    patch.object(
                        files, "inspect_cell_continuation_sources",
                        return_value={"inspection_complete": True, "findings": [], "can_submit": True},
                    ),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    self.scan(db, 0)
                    self.scan(db, 1)
                    for step, name in enumerate(sorted(inspections)):
                        self.cloud_sizes.discard(sizes[name])
                        self.scan(db, 2 + step)
                        if self.cloud_sizes:
                            self.assertEqual(reads, [], "a file was read while another was still online only")
                            attach.assert_not_called()
                self.assertEqual(self.attached_names(attach), [expected])
                self.assertEqual(sorted(reads), sorted(expected))
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
        finally:
            engine.dispose()

    def test_online_only_files_are_attached_in_start_time_order_once_all_are_downloaded(self):
        for count in (2, 3):
            for reverse in (False, True):
                with self.subTest(count=count, reverse=reverse):
                    self.run_downloads(count=count, reverse=reverse)


class FolderWatchWriteTransactionTests(unittest.TestCase):
    """Review round 7 (M1): no write transaction is open while a file is read (with
    Download without asking on, downloaded) or the chain is inspected, so other
    writers never get "database is locked"."""

    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)

    @staticmethod
    def other_writer_can_write(database: Path, key: str) -> bool:
        import sqlite3

        connection = sqlite3.connect(str(database), timeout=0.2, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("CREATE TABLE IF NOT EXISTS other_writer (key TEXT)")
            connection.execute("INSERT INTO other_writer(key) VALUES (?)", (key,))
            connection.execute("COMMIT")
            return True
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            return False
        finally:
            connection.close()

    def test_the_scheduled_pass_reads_with_no_write_transaction_open(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "watched"
            folder.mkdir()
            database = root / "library.db"
            engine = create_engine(
                f"sqlite:///{database.as_posix()}",
                connect_args={"check_same_thread": False, "timeout": 0.2},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            try:
                db = factory()
                _cell, watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"c" * 2048)
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                writes: list[tuple[str, bool]] = []

                def slow_read(*_args, **_kwargs):
                    writes.append(("inspect_file", self.other_writer_can_write(database, f"w{len(writes)}")))
                    return inspection

                def chain_inspection(*_args, **_kwargs):
                    writes.append(("chain", self.other_writer_can_write(database, f"w{len(writes)}")))
                    return {"inspection_complete": True, "findings": [], "can_submit": True}

                with (
                    patch.object(import_inspection, "inspect_file", side_effect=slow_read),
                    patch.object(files, "inspect_cell_continuation_sources", side_effect=chain_inspection),
                    patch.object(files, "attach_cell_continuations"),
                ):
                    now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                    for offset in (0, 1):
                        [result] = cell_folder_watch.run_folder_watch_pass(
                            db, monitor_enabled=True, automation_paused=False,
                            stability_seconds=0, retry_count=3, now=now + timedelta(seconds=offset),
                        )
                watch_row = db.get(CellFolderWatch, watch.id)
                db.refresh(watch_row)
                error = watch_row.last_error
                db.close()
            finally:
                engine.dispose()
        self.assertEqual(result["status"], "attached", error)
        self.assertEqual(writes, [("inspect_file", True), ("chain", True)])


class StillPreparingTests(unittest.TestCase):
    """A new file whose cache is still being prepared is left for the next check."""

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)

    PREPARING = {
        "inspection_complete": False, "findings": [], "can_submit": False,
        "sources": [{"inspection_status": "pending", "cache_build_status": "building"}],
    }

    def test_the_scheduled_pass_does_not_wait(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                path = folder / "part-02.ndax"
                path.write_bytes(b"c" * 2048)
                with (
                    patch.object(cell_folder_watch.import_inspection, "inspect_file",
                                 return_value=self.inspection(path, hash_value="b" * 64)),
                    patch.object(files, "inspect_cell_continuation_sources", return_value=self.PREPARING) as chain,
                ):
                    now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                    for offset in (0, 1):
                        cell_folder_watch.run_folder_watch_pass(
                            db, monitor_enabled=True, automation_paused=False,
                            stability_seconds=0, retry_count=3, now=now + timedelta(seconds=offset),
                        )
                self.assertEqual(chain.call_count, 1)
                candidate = db.query(CellFolderWatchCandidate).one()
                self.assertEqual((candidate.status, candidate.stability_state), ("attach_failed", "stable"))
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
