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


class CellFolderWatchTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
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


class OnlineOnlyFolderWatchTests(unittest.TestCase):
    """Spec 131 E: a new online-only file waits for the user's Append; nothing downloads it before."""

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

    def test_a_new_online_only_file_waits_with_its_size_until_append(self):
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
                    fingerprint,
                    digest,
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(files, "inspect_cell_continuation_sources", inspect_chain),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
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
                    self.assertIn("online only", candidate.message)
                    self.assertIn("2 KB", candidate.message)
                    payload = cell_folder_watch.watch_payload(_watch, global_monitor_enabled=True)["candidates"][0]
                    self.assertEqual((payload["status"], payload["size"]), ("online_only", 2048))

                    # Retry is not an Append: the file waits again.
                    cell_folder_watch.reset_candidate(db, cell.id, candidate.id)
                    db.commit()
                    self.run_twice(db, datetime.now(timezone.utc) + timedelta(seconds=1))
                    inspect.assert_not_called()
                    self.assertEqual(candidate.status, cell_folder_watch.ONLINE_ONLY_STATUS)

                    cell_folder_watch.approve_candidate_download(db, cell.id, candidate.id)
                    db.commit()
                    self.assertEqual(candidate.status, cell_folder_watch.DOWNLOAD_APPROVED_STATUS)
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

    def test_only_a_waiting_file_can_be_appended_and_append_checks_the_folder_at_once(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                candidate = CellFolderWatchCandidate(
                    watch_id=watch.id, path=str(folder / "part-02.ndax"), filename="part-02.ndax",
                    status="malformed", message="Bad header",
                )
                db.add(candidate)
                db.commit()
                with self.assertRaises(PermissionError):
                    cell_folder_watch.approve_candidate_download(db, cell.id, candidate.id)
                with self.assertRaises(ValueError):
                    cell_folder_watch.approve_candidate_download(db, cell.id, candidate.id + 99)
                candidate.status = cell_folder_watch.ONLINE_ONLY_STATUS
                db.commit()
                with patch.object(cell_folder_watch, "start_watch_now") as start:
                    response = files.append_cell_folder_watch_candidate(cell.id, candidate.id, db)
                start.assert_called_once_with(watch.id)
                self.assertEqual(response["watch"]["candidates"][0]["status"], "download_approved")
        finally:
            engine.dispose()

    def test_append_runs_the_folder_check_even_when_tracking_is_not_active(self):
        """Spec 131 review L1: Append is the user's request; it never waits for monitoring."""
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                candidate = CellFolderWatchCandidate(
                    watch_id=watch.id, path=str((folder / "part-02.ndax").resolve()), filename="part-02.ndax",
                    status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                )
                db.add(candidate)
                db.commit()
                from app import db as app_db
                from app.services import automation, source_monitor

                config = {**source_monitor.DEFAULT_CONFIG, "enabled": True, "stability_value": 0}
                attached = {"status": "attached", "attached": 1, "pending": 0}
                with (
                    patch.object(app_db, "SessionLocal", factory),
                    patch.object(source_monitor, "load_config", return_value=config),
                    patch.object(automation, "is_paused", return_value=False),
                    patch.object(cell_folder_watch, "_scan_one_watch", return_value=attached) as scan,
                ):
                    self.assertEqual(cell_folder_watch.run_watch_now(watch.id)["status"], "attached")
                    self.assertIsNone(scan.call_args.kwargs["only_paths"], "active tracking checks the whole folder")
                    for paused, enabled in ((True, True), (False, False)):
                        # The mocked check appended nothing, so the approval went back to waiting.
                        db.expire_all()
                        db.get(CellFolderWatchCandidate, candidate.id).status = cell_folder_watch.DOWNLOAD_APPROVED_STATUS
                        db.commit()
                        with (
                            patch.object(automation, "is_paused", return_value=paused),
                            patch.object(source_monitor, "load_config", return_value={**config, "enabled": enabled}),
                        ):
                            self.assertEqual(cell_folder_watch.run_watch_now(watch.id)["status"], "attached")
                            self.assertEqual(scan.call_args.kwargs["only_paths"], {candidate.path})
                    self.assertEqual(scan.call_count, 3)
                    # Nothing approved and tracking not active: nothing to do.
                    db.expire_all()
                    self.assertEqual(db.get(CellFolderWatchCandidate, candidate.id).status,
                                     cell_folder_watch.ONLINE_ONLY_STATUS)
                    with patch.object(automation, "is_paused", return_value=True):
                        self.assertIsNone(cell_folder_watch.run_watch_now(watch.id))
                    self.assertEqual(scan.call_count, 3)
        finally:
            engine.dispose()

    def test_append_with_monitoring_off_appends_only_the_approved_file(self):
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                approved_path = folder / "part-02.ndax"
                approved_path.write_bytes(b"c" * 2048)
                other_path = folder / "part-03.ndax"
                other_path.write_bytes(b"d" * 4096)
                candidate = CellFolderWatchCandidate(
                    watch_id=watch.id, path=str(approved_path.resolve()), filename=approved_path.name,
                    status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                    observed_size=2048, observed_mtime_ns=approved_path.stat().st_mtime_ns,
                    first_seen_at=datetime(2026, 8, 20, tzinfo=timezone.utc),
                )
                db.add(candidate)
                db.commit()
                from app import db as app_db
                from app.services import automation, source_monitor

                inspection = self.inspection(approved_path, hash_value="b" * 64)
                attach = Mock()
                config = {**source_monitor.DEFAULT_CONFIG, "enabled": False, "stability_value": 0}
                with (
                    patch.object(app_db, "SessionLocal", factory),
                    patch.object(source_monitor, "load_config", return_value=config),
                    patch.object(automation, "is_paused", return_value=False),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file", return_value=inspection) as inspect,
                    patch.object(
                        files, "inspect_cell_continuation_sources",
                        return_value={"inspection_complete": True, "findings": [], "can_submit": True},
                    ),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    result = cell_folder_watch.run_watch_now(watch.id)
                self.assertEqual(result["status"], "attached")
                inspect.assert_called_once_with(str(approved_path.resolve()))
                attach.assert_called_once()
                db.expire_all()
                remaining = db.query(CellFolderWatchCandidate).all()
                self.assertEqual(remaining, [], "the other new file was not even recorded")
        finally:
            engine.dispose()

    def test_an_append_the_check_cannot_reach_returns_to_waiting_with_the_reason(self):
        """The panel stops showing Appending once the check ends, whatever its outcome."""
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                _cell, watch = self.add_watch(db, folder)
                candidate = CellFolderWatchCandidate(
                    watch_id=watch.id, path=str((folder / "gone.ndax").resolve()), filename="gone.ndax",
                    status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                )
                db.add(candidate)
                db.commit()
                from app import db as app_db
                from app.services import automation, source_monitor

                config = {**source_monitor.DEFAULT_CONFIG, "enabled": False, "stability_value": 0}
                cases = (
                    ({}, "not found in the folder"),
                    ({"return_value": {"status": "folder_missing", "attached": 0, "pending": 0}}, "folder is not available"),
                    ({"side_effect": RuntimeError("disk error.")}, "disk error."),
                )
                for scan_behaviour, reason in cases:
                    with self.subTest(reason=reason):
                        with factory() as reset:
                            reset.get(CellFolderWatchCandidate, candidate.id).status = cell_folder_watch.DOWNLOAD_APPROVED_STATUS
                            reset.commit()
                        scan_patch = (
                            patch.object(cell_folder_watch, "_scan_one_watch", **scan_behaviour)
                            if scan_behaviour else patch.object(cell_folder_watch, "_iter_files", return_value=[])
                        )
                        with (
                            patch.object(app_db, "SessionLocal", factory),
                            patch.object(source_monitor, "load_config", return_value=config),
                            patch.object(automation, "is_paused", return_value=False),
                            scan_patch,
                        ):
                            cell_folder_watch.run_watch_now(watch.id)
                        db.expire_all()
                        row = db.get(CellFolderWatchCandidate, candidate.id)
                        self.assertEqual(row.status, cell_folder_watch.ONLINE_ONLY_STATUS)
                        self.assertIn(reason, row.message)
                        self.assertIn("Append again", row.message)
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
                        cell, watch = self.add_watch(db, folder)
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
                            payload = {
                                item["filename"]: item
                                for item in cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"]
                            }
                            self.assertTrue(payload["part-02.ndax"]["can_append"])
                            self.assertFalse(payload["part-03.ndax"]["can_append"])

                            cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-02.ndax"].id)
                            db.commit()
                            result = self.scan(db, 2)
                        self.assertEqual(result[0]["status"], "attached")
                        # Both in one attachment, the waiting file first.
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
                        cell, watch = self.add_watch(db, folder)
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
                            attach.assert_not_called()
                            # Settled: it waits for its Append again, the later file still behind it.
                            self.scan(db, 3)
                            rows = self.by_name(db)
                            self.assertEqual(rows["part-02.ndax"].status, cell_folder_watch.ONLINE_ONLY_STATUS)
                            self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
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
                    # Settled (Retry restarted its wait at the real clock): it waits for its Append.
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

    def test_a_file_held_by_a_settling_waiting_file_is_held_in_a_narrow_check_too(self):
        """Review round 5 (L1): an Append's narrow check counts a waiting file now
        settling (not in the check) among the files that hold the others."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                watch.ordering_rule = "filename"
                db.commit()
                settling = folder / "part-02.ndax"
                settling.write_bytes(b"c" * 2048)
                later = folder / "part-03.ndax"
                later.write_bytes(b"d" * 3072)
                self.cloud_sizes = {2048, 3072}
                inspections = {
                    settling.name: self.inspection(settling, hash_value="b" * 64),
                    later.name: self.inspection(later, hash_value="c" * 64),
                }
                attach = Mock()
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    rows = self.by_name(db)
                    # part-02 was waiting and now waits to settle; part-03 is appended.
                    cell_folder_watch._mark_candidate(
                        rows["part-02.ndax"], status="pending_stability", message="settling", holds_order=True,
                    )
                    rows["part-03.ndax"].status = cell_folder_watch.DOWNLOAD_APPROVED_STATUS
                    db.commit()
                    cell_folder_watch._scan_one_watch(
                        db, watch, now=datetime(2026, 8, 20, tzinfo=timezone.utc) + timedelta(minutes=2),
                        stability_seconds=0, retry_count=3, only_paths={rows["part-03.ndax"].path},
                    )
                    db.commit()
                    attach.assert_not_called()
                    rows = self.by_name(db)
                    self.assertEqual(rows["part-03.ndax"].status, cell_folder_watch.READ_WAITING_STATUS)
                    self.assertIn("part-02.ndax", rows["part-03.ndax"].message)
        finally:
            engine.dispose()

    def test_only_the_earliest_waiting_file_can_be_appended(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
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
                    rows = self.by_name(db)
                    self.assertEqual(
                        {name: row.status for name, row in rows.items()},
                        {"part-02.ndax": "online_only", "part-03.ndax": "online_only"},
                    )
                    payload = {
                        item["filename"]: item["can_append"]
                        for item in cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"]
                    }
                    self.assertEqual(payload, {"part-02.ndax": True, "part-03.ndax": False})
                    with self.assertRaisesRegex(PermissionError, "Append part-02.ndax first"):
                        cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-03.ndax"].id)
                    with patch.object(cell_folder_watch, "start_watch_now") as start:
                        with self.assertRaises(files.HTTPException) as refused:
                            files.append_cell_folder_watch_candidate(cell.id, rows["part-03.ndax"].id, db)
                    self.assertEqual(refused.exception.status_code, 409)
                    start.assert_not_called()
                    db.rollback()
                    self.assertEqual(rows["part-03.ndax"].status, "online_only")

                    cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-02.ndax"].id)
                    db.commit()
                    self.scan(db, 2)
                    self.assertEqual(self.attached_names(attach), [["part-02.ndax"]])
                    remaining = self.by_name(db)
                    self.assertEqual(list(remaining), ["part-03.ndax"])
                    self.assertEqual(remaining["part-03.ndax"].status, "online_only")
                    payload = cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"]
                    self.assertTrue(payload[0]["can_append"])
        finally:
            engine.dispose()

    def test_append_with_monitoring_off_lets_the_held_back_files_follow(self):
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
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
                inspections = {
                    waiting.name: self.inspection(waiting, hash_value="b" * 64),
                    later.name: self.inspection(later, hash_value="c" * 64),
                }
                attach = Mock()
                from app import db as app_db
                from app.services import automation, source_monitor

                config = {**source_monitor.DEFAULT_CONFIG, "enabled": False, "stability_value": 0}
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    self.assertEqual(self.by_name(db)["part-03.ndax"].status, cell_folder_watch.WAITING_FOR_EARLIER_STATUS)
                    cell_folder_watch.approve_candidate_download(db, cell.id, self.by_name(db)["part-02.ndax"].id)
                    db.commit()
                    stack.enter_context(patch.object(app_db, "SessionLocal", factory))
                    stack.enter_context(patch.object(source_monitor, "load_config", return_value=config))
                    stack.enter_context(patch.object(automation, "is_paused", return_value=False))
                    result = cell_folder_watch.run_watch_now(watch.id)
                self.assertEqual(result["status"], "attached")
                self.assertEqual(self.attached_names(attach), [["part-02.ndax", "part-03.ndax"]])
                db.expire_all()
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
                        cell, watch = self.add_watch(db, folder)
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
                            cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-02.ndax"].id)
                            db.commit()
                            result = self.scan(db, 4)
                        self.assertEqual(result[0]["status"], "attached")
                        self.assertEqual(sorted(read), ["part-02.ndax", "part-03.ndax"])
                        self.assertEqual(self.attached_names(attach), [["part-02.ndax", "part-03.ndax"]])
                finally:
                    engine.dispose()

    def test_a_renamed_waiting_file_no_longer_blocks_append(self):
        """Review round 3 (L3): a waiting entry the folder no longer lists is dropped."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                watch.ordering_rule = "filename"
                db.commit()
                first = folder / "part-02.ndax"
                first.write_bytes(b"c" * 2048)
                second = folder / "part-04.ndax"
                second.write_bytes(b"d" * 3072)
                self.cloud_sizes = {2048, 3072}
                attach = Mock()
                with ExitStack() as stack:
                    for item in self.patches({}, attach):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    rows = self.by_name(db)
                    with self.assertRaisesRegex(PermissionError, "Append part-02.ndax first"):
                        cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-04.ndax"].id)
                    first.rename(folder / "part-05.ndax")
                    self.scan(db, 2)
                    rows = self.by_name(db)
                    self.assertNotIn("part-02.ndax", rows)
                    payload = {
                        item["filename"]: item["can_append"]
                        for item in cell_folder_watch.watch_payload(watch, global_monitor_enabled=True)["candidates"]
                    }
                    self.assertTrue(payload["part-04.ndax"])
                    approved = cell_folder_watch.approve_candidate_download(db, cell.id, rows["part-04.ndax"].id)
                    self.assertEqual(approved.status, cell_folder_watch.DOWNLOAD_APPROVED_STATUS)
                    db.rollback()
                    # An incomplete listing drops nothing.
                    with patch.object(cell_folder_watch, "_iter_files", return_value=[]):
                        self.scan(db, 3)
                    self.assertIn("part-04.ndax", self.by_name(db))
                attach.assert_not_called()
        finally:
            engine.dispose()

    def test_an_append_left_unfinished_waits_again_after_a_restart(self):
        """Review round 3 (L2): startup puts an approved file back to waiting, and an
        approved file can be appended again."""
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                candidate = CellFolderWatchCandidate(
                    watch_id=watch.id, path=str((folder / "part-02.ndax").resolve()), filename="part-02.ndax",
                    status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                    message=cell_folder_watch.DOWNLOAD_APPROVED_MESSAGE,
                )
                db.add(candidate)
                db.commit()
                payload = cell_folder_watch.watch_payload(watch, global_monitor_enabled=False)["candidates"]
                self.assertTrue(payload[0]["can_append"])
                again = cell_folder_watch.approve_candidate_download(db, cell.id, candidate.id)
                self.assertEqual(again.status, cell_folder_watch.DOWNLOAD_APPROVED_STATUS)
                db.commit()
                self.assertEqual(cell_folder_watch.reset_interrupted_appends(db), 1)
                db.commit()
                db.expire_all()
                row = db.get(CellFolderWatchCandidate, candidate.id)
                self.assertEqual(row.status, cell_folder_watch.ONLINE_ONLY_STATUS)
                self.assertIn("Append again", row.message)
                self.assertEqual(cell_folder_watch.reset_interrupted_appends(db), 0)
        finally:
            engine.dispose()


class OnlineOnlyStartTimeOrderTests(unittest.TestCase):
    """Review round 4 (H1): several online-only files with the default start-time order.

    An appended file is read even while others wait unread, keeps its Append,
    and every file is attached in start-time order once all are read.
    """

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)
    scan = OnlineOnlyFolderWatchOrderTests.scan
    attached_names = staticmethod(OnlineOnlyFolderWatchOrderTests.attached_names)
    by_name = OnlineOnlyFolderWatchOrderTests.by_name

    def online_only(self):
        real = cloud_files.stat_cloud_only
        return patch.object(
            cloud_files,
            "stat_cloud_only",
            side_effect=lambda value: getattr(value, "st_size", None) in self.cloud_sizes or real(value),
        )

    def make_files(self, folder: Path, count: int, *, reverse: bool):
        """part-02, part-03, ...; start times follow the names, or run against them."""
        inspections = {}
        names = []
        for index in range(count):
            path = folder / f"part-{index + 2:02d}.ndax"
            path.write_bytes(bytes([99 + index]) * (2048 + 1024 * index))
            day = (count - index) if reverse else (index + 1)
            inspections[path.name] = self.inspection(
                path, hash_value=chr(98 + index) * 64, start_time=f"2026-08-{10 + day:02d}T10:00:00",
            )
            names.append(path.name)
        self.cloud_sizes = {2048 + 1024 * index for index in range(count)}
        expected = sorted(names, key=lambda name: inspections[name].metadata["start_time"])
        return inspections, expected

    def patches(self, inspections, attach, reads, *, hydrate):
        def inspect(path):
            name = Path(path).name
            reads.append(name)
            if hydrate:
                # Reading downloads it: the file is local from now on.
                self.cloud_sizes.discard(Path(path).stat().st_size)
            return inspections[name]

        return (
            self.online_only(),
            patch.object(cell_folder_watch.import_inspection, "inspect_file", side_effect=inspect),
            patch.object(
                files, "inspect_cell_continuation_sources",
                return_value={"inspection_complete": True, "findings": [], "can_submit": True},
            ),
            patch.object(files, "attach_cell_continuations", attach),
        )

    def appendable(self, db, watch):
        db.expire_all()
        return [
            item["filename"]
            for item in cell_folder_watch.watch_payload(
                db.get(CellFolderWatch, watch.id), global_monitor_enabled=True,
            )["candidates"]
            if item["can_append"]
        ]

    def run_appends(self, *, count, reverse, hydrate, monitoring):
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                self.assertEqual(watch.ordering_rule, cell_folder_watch.DEFAULT_ORDERING)
                inspections, expected = self.make_files(folder, count, reverse=reverse)
                attach = Mock()
                reads: list[str] = []
                from app import db as app_db
                from app.services import automation, source_monitor

                config = {**source_monitor.DEFAULT_CONFIG, "enabled": False, "stability_value": 0}
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach, reads, hydrate=hydrate):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    self.assertEqual(reads, [])
                    if not monitoring:
                        stack.enter_context(patch.object(app_db, "SessionLocal", factory))
                        stack.enter_context(patch.object(source_monitor, "load_config", return_value=config))
                        stack.enter_context(patch.object(automation, "is_paused", return_value=False))
                    appended: list[str] = []
                    for step in range(count + 2):
                        target = self.appendable(db, watch)
                        if not target:
                            break
                        self.assertEqual(len(target), 1)
                        name = target[0]
                        self.assertNotIn(name, appended, "Append offered again on an appended file")
                        appended.append(name)
                        cell_folder_watch.approve_candidate_download(db, cell.id, self.by_name(db)[name].id)
                        db.commit()
                        if monitoring:
                            self.scan(db, 2 + step)
                        else:
                            cell_folder_watch.run_watch_now(watch.id, now=datetime(2026, 8, 20, 1, step, tzinfo=timezone.utc))
                        db.expire_all()
                        if len(appended) < count:
                            # Only appended files were read; each waits with its approval.
                            self.assertEqual(sorted(set(reads)), sorted(appended))
                            rows = self.by_name(db)
                            for done in appended:
                                self.assertEqual(rows[done].status, cell_folder_watch.READ_WAITING_STATUS)
                                self.assertIsNotNone(rows[done].hash)
                            attach.assert_not_called()
                self.assertEqual(appended, sorted(expected, key=lambda n: int(n[5:7])))
                self.assertEqual(self.attached_names(attach), [expected])
                db.expire_all()
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
                # Read once when appended, once more in the final ordered pass at most.
                for name in expected:
                    self.assertLessEqual(reads.count(name), 2)
        finally:
            engine.dispose()

    def test_every_online_only_file_is_attached_in_start_time_order(self):
        for count in (2, 3):
            for reverse in (False, True):
                for hydrate in (False, True):
                    for monitoring in (True, False):
                        with self.subTest(count=count, reverse=reverse, hydrate=hydrate, monitoring=monitoring):
                            self.run_appends(count=count, reverse=reverse, hydrate=hydrate, monitoring=monitoring)

    def test_a_read_file_waits_with_a_clear_message_and_is_not_offered_again(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                cell, watch = self.add_watch(db, folder)
                inspections, _expected = self.make_files(folder, 2, reverse=True)
                attach = Mock()
                reads: list[str] = []
                with ExitStack() as stack:
                    for item in self.patches(inspections, attach, reads, hydrate=False):
                        stack.enter_context(item)
                    self.scan(db, 0)
                    self.scan(db, 1)
                    cell_folder_watch.approve_candidate_download(db, cell.id, self.by_name(db)["part-02.ndax"].id)
                    db.commit()
                    self.scan(db, 2)
                    # Later checks keep it waiting without reading it again.
                    self.scan(db, 3)
                    self.scan(db, 4)
                self.assertEqual(reads, ["part-02.ndax"])
                rows = self.by_name(db)
                read = rows["part-02.ndax"]
                self.assertEqual(read.status, cell_folder_watch.READ_WAITING_STATUS)
                self.assertIn("part-03.ndax", read.message)
                self.assertEqual(self.appendable(db, watch), ["part-03.ndax"])
                with self.assertRaises(PermissionError):
                    cell_folder_watch.approve_candidate_download(db, cell.id, read.id)
                db.rollback()
                # A restart keeps the approval of a file already read.
                self.assertEqual(cell_folder_watch.reset_interrupted_appends(db), 0)
                attach.assert_not_called()
        finally:
            engine.dispose()


class FolderWatchPassLockTests(unittest.TestCase):
    """Review round 4 (L1): an Append's check never delays the scheduled pass."""

    def test_the_scheduled_pass_skips_while_an_append_holds_the_lock(self):
        import threading

        with patch.object(cell_folder_watch, "_run_folder_watch_pass", return_value=[{"watch_id": 1}]) as run:
            self.assertTrue(cell_folder_watch._pass_lock.acquire(timeout=5))
            results: list = []
            try:
                worker = threading.Thread(
                    target=lambda: results.append(cell_folder_watch.run_folder_watch_pass(
                        Mock(), monitor_enabled=True, automation_paused=False,
                        stability_seconds=0, retry_count=1,
                    )),
                    daemon=True,
                )
                worker.start()
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive(), "the scheduled pass waited for the Append")
            finally:
                cell_folder_watch._pass_lock.release()
            worker.join(timeout=5)
            self.assertEqual(results, [[]])
            run.assert_not_called()
            self.assertEqual(
                cell_folder_watch.run_folder_watch_pass(
                    Mock(), monitor_enabled=True, automation_paused=False,
                    stability_seconds=0, retry_count=1,
                ),
                [{"watch_id": 1}],
            )
            run.assert_called_once()
            self.assertFalse(cell_folder_watch._pass_lock.locked())



class FolderWatchWriteTransactionTests(unittest.TestCase):
    """Review round 7 (M1): no write transaction is open while a file is read (downloaded)
    or the chain is inspected, so other writers never get "database is locked"."""

    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)

    def file_session(self, directory: Path):
        engine = create_engine(
            f"sqlite:///{(directory / 'library.db').as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 0.2},
        )
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        return factory, engine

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

    def run_check(self, *, append: bool):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "watched"
            folder.mkdir()
            factory, engine = self.file_session(root)
            try:
                db = factory()
                _cell, watch = self.add_watch(db, folder)
                candidate_path = folder / "part-02.ndax"
                candidate_path.write_bytes(b"c" * 2048)
                if append:
                    db.add(CellFolderWatchCandidate(
                        watch_id=watch.id, path=str(candidate_path.resolve()), filename=candidate_path.name,
                        status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                        observed_size=candidate_path.stat().st_size,
                        observed_mtime_ns=candidate_path.stat().st_mtime_ns,
                        first_seen_at=datetime(2026, 8, 19, tzinfo=timezone.utc),
                    ))
                    db.commit()
                inspection = self.inspection(candidate_path, hash_value="b" * 64)
                writes: list[tuple[str, bool]] = []
                database = root / "library.db"

                def slow_download(*_args, **_kwargs):
                    writes.append(("inspect_file", self.other_writer_can_write(database, f"w{len(writes)}")))
                    return inspection

                def chain_inspection(*_args, **_kwargs):
                    writes.append(("chain", self.other_writer_can_write(database, f"w{len(writes)}")))
                    return {"inspection_complete": True, "findings": [], "can_submit": True}

                from app import db as app_db
                from app.services import automation, source_monitor

                config = {**source_monitor.DEFAULT_CONFIG, "enabled": True, "stability_value": 0}
                with (
                    patch.object(import_inspection, "inspect_file", side_effect=slow_download),
                    patch.object(files, "inspect_cell_continuation_sources", side_effect=chain_inspection),
                    patch.object(files, "attach_cell_continuations"),
                    patch.object(app_db, "SessionLocal", factory),
                    patch.object(source_monitor, "load_config", return_value=config),
                    patch.object(automation, "is_paused", return_value=False),
                ):
                    if append:
                        with patch.object(cloud_files, "stat_cloud_only", return_value=True):
                            result = cell_folder_watch.run_watch_now(watch.id)
                    else:
                        now = datetime(2026, 8, 20, tzinfo=timezone.utc)
                        for offset in (0, 1):
                            [result] = cell_folder_watch.run_folder_watch_pass(
                                db, monitor_enabled=True, automation_paused=False,
                                stability_seconds=0, retry_count=3, now=now + timedelta(seconds=offset),
                            )
                watch_row = db.get(CellFolderWatch, watch.id)
                db.refresh(watch_row)
                result = {**result, "error": watch_row.last_error}
                db.close()
            finally:
                engine.dispose()
        return result, writes

    def test_the_scheduled_pass_reads_with_no_write_transaction_open(self):
        result, writes = self.run_check(append=False)
        self.assertEqual(result["status"], "attached", result)
        self.assertEqual(writes, [("inspect_file", True), ("chain", True)])

    def test_an_append_downloads_with_no_write_transaction_open(self):
        result, writes = self.run_check(append=True)
        self.assertEqual(result["status"], "attached", result)
        self.assertEqual(writes, [("inspect_file", True), ("chain", True)])



class AppendWaitsForPreparationTests(unittest.TestCase):
    """Review round 9 (M1): an Append's check waits for the cache builds its own
    continuation inspection started, so a file is not left "still preparing" for
    a watcher that never runs (source monitoring off)."""

    make_session = CellFolderWatchTests.make_session
    add_watch = CellFolderWatchTests.add_watch
    inspection = staticmethod(CellFolderWatchTests.inspection)

    def monitoring_off(self, factory):
        from app import db as app_db
        from app.services import automation, source_monitor

        config = {**source_monitor.DEFAULT_CONFIG, "enabled": False, "stability_value": 0}
        stack = ExitStack()
        stack.enter_context(patch.object(app_db, "SessionLocal", factory))
        stack.enter_context(patch.object(source_monitor, "load_config", return_value=config))
        stack.enter_context(patch.object(automation, "is_paused", return_value=False))
        return stack

    def test_append_with_monitoring_off_waits_for_the_new_file_cache_and_appends_it(self):
        # Un-mocked: real inspection, real continuation inspection and a real cache build.
        import shutil

        from app.services import scanner

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        db = factory()
        try:
            with TemporaryDirectory() as directory:
                root = Path(directory)
                existing_dir = root / "existing"
                watched = root / "watched"
                existing_dir.mkdir()
                watched.mkdir()
                sources = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
                first = existing_dir / "part-01.ndax"
                shutil.copy2(sources / "dcir_source.ndax", first)
                new_file = watched / "part-02.ndax"
                shutil.copy2(sources / "chargeability_source.ndax", new_file)
                source = scanner.ingest_path(db, first, parse_now=True)
                cell = Cell(name="append-wait")
                test = Test(cell=cell, name="internal")
                db.add_all([cell, test, TestFile(test=test, file=source, position=0)])
                watch = CellFolderWatch(
                    cell=cell, folder_path=str(watched), enabled=True, pattern_kind="glob", pattern="*.ndax",
                    extensions=["ndax"], source_formats=[], ordering_rule="timestamp_filename_hash",
                )
                db.add(watch)
                db.commit()
                db.add(CellFolderWatchCandidate(
                    watch_id=watch.id, path=str(new_file.resolve()), filename=new_file.name,
                    status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                    observed_size=new_file.stat().st_size, observed_mtime_ns=new_file.stat().st_mtime_ns,
                    first_seen_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                ))
                db.commit()
                from app.services import cache

                # The new file has no cache yet, so the first inspection starts its build.
                cache.remove_hash_cache(import_inspection.inspect_file(str(new_file.resolve())).hash)
                with self.monitoring_off(factory):
                    result = cell_folder_watch.run_watch_now(watch.id)
                check = factory()
                try:
                    remaining = [(row.status, row.message) for row in check.query(CellFolderWatchCandidate).all()]
                    self.assertEqual(result["status"], "attached", remaining)
                    self.assertEqual(remaining, [])
                    self.assertEqual(check.query(TestFile).count(), 2)
                finally:
                    check.close()
        finally:
            db.close()
            engine.dispose()

    def approved_setup(self, folder: Path, db, names=("part-02.ndax",)):
        _cell, watch = self.add_watch(db, folder)
        inspections = {}
        for index, name in enumerate(names):
            path = folder / name
            path.write_bytes(bytes([99 + index]) * 2048)
            db.add(CellFolderWatchCandidate(
                watch_id=watch.id, path=str(path.resolve()), filename=name,
                status=cell_folder_watch.DOWNLOAD_APPROVED_STATUS,
                observed_size=2048, observed_mtime_ns=path.stat().st_mtime_ns,
                first_seen_at=datetime(2026, 8, 20, tzinfo=timezone.utc),
            ))
            inspections[str(path.resolve())] = self.inspection(
                path, hash_value=chr(ord("b") + index) * 64, start_time=f"2026-08-20T1{index}:00:00",
            )
        db.commit()
        return watch, inspections

    PREPARING = {
        "inspection_complete": False, "findings": [], "can_submit": False,
        "sources": [{"inspection_status": "pending", "cache_build_status": "building"}],
    }
    READY = {"inspection_complete": True, "findings": [], "can_submit": True, "sources": []}

    def test_an_append_still_preparing_when_the_wait_ends_is_appended_by_retry(self):
        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                folder = Path(directory)
                watch, inspections = self.approved_setup(folder, db, ("part-02.ndax", "part-03.ndax"))
                attach = Mock()
                with (
                    self.monitoring_off(factory),
                    patch.object(cell_folder_watch, "APPEND_PREPARE_WAIT_SECONDS", 0.2),
                    patch.object(cell_folder_watch, "APPEND_PREPARE_POLL_SECONDS", 0.02),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file",
                                 side_effect=lambda path: inspections[path]),
                    patch.object(files, "inspect_cell_continuation_sources", return_value=self.PREPARING) as chain,
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    result = cell_folder_watch.run_watch_now(watch.id)
                self.assertEqual(result["status"], "candidates_pending")
                self.assertGreater(chain.call_count, 1, "the check inspected again while the build ran")
                attach.assert_not_called()
                db.expire_all()
                rows = {row.filename: row for row in db.query(CellFolderWatchCandidate).all()}
                self.assertEqual(
                    {name: (row.status, row.stability_state) for name, row in rows.items()},
                    {name: ("attach_failed", cell_folder_watch.APPEND_PREPARING_STATE) for name in rows},
                )
                self.assertIn("Retry", rows["part-02.ndax"].message)

                # Retry (the route) puts them back to an Append and checks at once.
                with patch.object(cell_folder_watch, "start_watch_now") as start:
                    response = files.retry_cell_folder_watch_candidate(
                        watch.cell_id, rows["part-03.ndax"].id, db,
                    )
                start.assert_called_once_with(watch.id)
                self.assertEqual(
                    sorted(item["status"] for item in response["watch"]["candidates"]),
                    [cell_folder_watch.DOWNLOAD_APPROVED_STATUS] * 2,
                )
                with (
                    self.monitoring_off(factory),
                    patch.object(cell_folder_watch.import_inspection, "inspect_file",
                                 side_effect=lambda path: inspections[path]),
                    patch.object(files, "inspect_cell_continuation_sources", return_value=self.READY),
                    patch.object(files, "attach_cell_continuations", attach),
                ):
                    result = cell_folder_watch.run_watch_now(watch.id)
                self.assertEqual(result["status"], "attached")
                self.assertEqual(result["attached"], 2)
                db.expire_all()
                self.assertEqual(db.query(CellFolderWatchCandidate).count(), 0)
        finally:
            db.close()
            engine.dispose()

    def test_append_on_a_file_left_preparing_approves_it_again(self):
        db, engine = self.make_session()
        try:
            with TemporaryDirectory() as directory:
                watch, _inspections = self.approved_setup(Path(directory), db)
                candidate = db.query(CellFolderWatchCandidate).one()
                candidate.status = "attach_failed"
                candidate.stability_state = cell_folder_watch.APPEND_PREPARING_STATE
                db.commit()
                cell_folder_watch.approve_candidate_download(db, watch.cell_id, candidate.id)
                self.assertEqual(candidate.status, cell_folder_watch.DOWNLOAD_APPROVED_STATUS)
                # An ordinary failure still refuses Append.
                candidate.status = "attach_failed"
                candidate.stability_state = "stable"
                with self.assertRaises(PermissionError):
                    cell_folder_watch.approve_candidate_download(db, watch.cell_id, candidate.id)
        finally:
            db.close()
            engine.dispose()

    def test_shutdown_ends_an_append_wait_at_once(self):
        import time as time_module

        db, engine = self.make_session()
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:
            with TemporaryDirectory() as directory:
                watch, inspections = self.approved_setup(Path(directory), db)
                cell_folder_watch.stop_append_waits()
                try:
                    started = time_module.monotonic()
                    with (
                        self.monitoring_off(factory),
                        patch.object(cell_folder_watch, "APPEND_PREPARE_WAIT_SECONDS", 60.0),
                        patch.object(cell_folder_watch.import_inspection, "inspect_file",
                                     side_effect=lambda path: inspections[path]),
                        patch.object(files, "inspect_cell_continuation_sources", return_value=self.PREPARING),
                        patch.object(files, "attach_cell_continuations"),
                    ):
                        cell_folder_watch.run_watch_now(watch.id)
                    self.assertLess(time_module.monotonic() - started, 10.0)
                finally:
                    cell_folder_watch._append_stop.clear()
                db.expire_all()
                self.assertEqual(db.query(CellFolderWatchCandidate).one().stability_state,
                                 cell_folder_watch.APPEND_PREPARING_STATE)
        finally:
            db.close()
            engine.dispose()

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
