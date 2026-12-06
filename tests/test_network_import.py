"""Spec 128: faster imports from network locations.

Network behaviour is exercised on local temporary files through the
``network_paths.treat_as_network`` seam (decision 3).
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from app.models import Cell, SourceFile, Test, TestFile  # noqa: E402
from app.routers import files  # noqa: E402
from app.services import import_inspection, mcp_file_inspect, network_paths, parsing  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources" / "chargeability_source.ndax"


def _make_sources(root: Path, count: int) -> list[Path]:
    """Distinct-hash copies of one golden NDAX (a ZIP comment changes only the hash)."""
    root.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = root / f"cell_{index:02d}.ndax"
        shutil.copyfile(GOLDEN, path)
        with zipfile.ZipFile(path, "a") as archive:
            archive.comment = f"spec-128-{root.name}-{index}".encode("utf-8")
        paths.append(path)
    return paths


def _file_session(root: Path):
    engine = create_engine(f"sqlite:///{(root / 'library.db').as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _request(paths: list[Path], prefix: str = "Network cell") -> files.ImportCellsRequest:
    cells = []
    for index, path in enumerate(paths):
        inspected = import_inspection.inspect_file(str(path))
        cells.append(
            files.ImportCellDraft(
                staged_name=f"{index:02d}-{path.name}",
                source_path=str(path),
                filename=path.name,
                inspection={"hash": inspected.hash, "size": inspected.size, "mtime_ns": inspected.mtime_ns},
                cell_name=f"{prefix} {index:02d}",
            )
        )
    return files.ImportCellsRequest(cells=cells)


def _same_size_rewrite(path: Path) -> None:
    """Change the bytes but keep size and mtime, so only a full hash notices."""
    stat = path.stat()
    data = bytearray(path.read_bytes())
    data[-1] ^= 0xFF
    path.write_bytes(bytes(data))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


class NetworkPathClassificationTests(unittest.TestCase):
    def test_unc_and_extended_unc_spellings_are_network(self):
        for path in (r"\\nas\share\cells\a.ndax", "//nas/share/a.ndax", r"\\?\UNC\nas\share\a.ndax"):
            self.assertTrue(network_paths.is_network_path(path), path)
            self.assertTrue(network_paths.is_unc_path(path), path)

    def test_mapped_network_drive_uses_the_drive_type(self):
        if os.name != "nt":
            self.skipTest("drive letters are Windows-only")
        remote = lambda root: 4 if root.upper().startswith("Z:") else 3  # noqa: E731
        self.assertTrue(network_paths.is_network_path(r"Z:\cells\a.ndax", drive_type=remote))
        self.assertFalse(network_paths.is_network_path(r"C:\cells\a.ndax", drive_type=remote))
        self.assertTrue(network_paths.is_network_path(r"\\?\Z:\cells\a.ndax", drive_type=remote))
        # The MCP refusal stays the text-only UNC decision: a mapped drive is not refused there.
        self.assertFalse(mcp_file_inspect.is_network_path(r"Z:\cells\a.ndax"))

    def test_seam_classifies_a_local_folder_and_is_removed_afterwards(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "sub" / "a.ndax"
            self.assertFalse(network_paths.is_network_path(source))
            with network_paths.treat_as_network(root):
                self.assertTrue(network_paths.is_network_path(source))
                self.assertTrue(files._is_likely_network_path(source))
                self.assertFalse(network_paths.is_network_path(Path(str(root) + "-sibling") / "a.ndax"))
            self.assertFalse(network_paths.is_network_path(source))


class _RegistrationCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.engine, self.Session = _file_session(self.root)
        self.sources_root = self.root / "share"
        self.sources_root.mkdir()
        self.start_cache = patch.object(files, "start_import_cache_jobs", return_value={"queued": False})
        self.start_cache.start()

    def tearDown(self):
        self.start_cache.stop()
        self.engine.dispose()
        self._tmp.cleanup()

    def register(self, request, *, network: bool):
        db = self.Session()
        try:
            if network:
                with network_paths.treat_as_network(self.sources_root):
                    return files._create_imported_cells_impl(request, db)
            return files._create_imported_cells_impl(request, db)
        finally:
            db.close()

    def registered_cells(self) -> int:
        db = self.Session()
        try:
            return db.query(Cell).count()
        finally:
            db.close()


class ParallelStageATests(_RegistrationCase):
    def _error(self, request, network):
        with self.assertRaises(files.HTTPException) as raised:
            self.register(request, network=network)
        return raised.exception.status_code, raised.exception.detail

    def test_parallel_errors_match_the_serial_earliest_source(self):
        paths = _make_sources(self.sources_root, 6)
        request = _request(paths)
        paths[2].unlink()
        with paths[4].open("ab") as handle:
            handle.write(b"appended by the cycler")
        serial = self._error(request, network=False)
        parallel = self._error(request, network=True)
        self.assertEqual(serial, parallel)
        self.assertEqual(serial, (404, f"Source file is missing: {paths[2].name}"))
        self.assertEqual(self.registered_cells(), 0)

    def test_parallel_reports_an_earlier_identity_change_before_a_later_missing_file(self):
        paths = _make_sources(self.sources_root, 6)
        request = _request(paths)
        with paths[1].open("ab") as handle:
            handle.write(b"appended by the cycler")
        paths[3].unlink()
        serial = self._error(request, network=False)
        parallel = self._error(request, network=True)
        self.assertEqual(serial, parallel)
        self.assertEqual(serial[0], 409)
        self.assertEqual(serial[1]["code"], "source_identity_unstable")
        self.assertEqual(serial[1]["filename"], paths[1].name)

    def test_parallel_stage_a_registers_the_same_rows_as_serial(self):
        paths = _make_sources(self.sources_root, 5)
        result = self.register(_request(paths), network=True)
        self.assertEqual([item["cell_name"] for item in result["created"]], [f"Network cell {i:02d}" for i in range(5)])
        db = self.Session()
        try:
            rows = {row.filename: row for row in db.query(SourceFile).all()}
            for path in paths:
                row = rows[path.name]
                self.assertEqual(row.hash, parsing.compute_hash(path))
                self.assertEqual((row.observed_size, row.observed_mtime_ns), (path.stat().st_size, path.stat().st_mtime_ns))
                self.assertTrue(row.header_meta)
        finally:
            db.close()


class FinalFingerprintTests(_RegistrationCase):
    def _mutating(self, name, mutate, target):
        original = getattr(files, name)

        def wrapper(*args, **kwargs):
            mutate(target)
            return original(*args, **kwargs)

        return patch.object(files, name, wrapper)

    def _assert_rejected(self, request, network):
        with self.assertRaises(files.HTTPException) as raised:
            self.register(request, network=network)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "source_identity_unstable")
        self.assertEqual(self.registered_cells(), 0)

    def test_hash_pass_catches_a_same_size_same_mtime_rewrite(self):
        for network in (False, True):
            with self.subTest(network=network):
                paths = _make_sources(self.sources_root / f"hash-{network}", 5)
                request = _request(paths)
                with network_paths.treat_as_network(self.sources_root) if network else _nothing(), \
                        self._mutating("_validate_prepared_source_fingerprints", _same_size_rewrite, paths[3]):
                    self._assert_rejected(request, network=False)

    def test_commit_guard_catches_a_change_during_the_relational_write(self):
        def append(path):
            with path.open("ab") as handle:
                handle.write(b"x")

        for network in (False, True):
            with self.subTest(network=network):
                paths = _make_sources(self.sources_root / f"guard-{network}", 5)
                request = _request(paths)
                with network_paths.treat_as_network(self.sources_root) if network else _nothing(), \
                        self._mutating("_stat_guard_prepared_sources", append, paths[2]):
                    self._assert_rejected(request, network=False)

    def test_no_write_transaction_is_open_during_the_hash_pass(self):
        for network in (False, True):
            with self.subTest(network=network):
                paths = _make_sources(self.sources_root / f"lock-{network}", 5)
                request = _request(paths, prefix=f"Lock {network}")
                original = files._validate_prepared_source_fingerprints
                observed = []
                db = self.Session()

                def wrapper(*args, **kwargs):
                    observed.append(db.in_transaction())
                    other = sqlite3.connect(str(self.root / "library.db"), timeout=0.2)
                    try:
                        other.execute("BEGIN IMMEDIATE")
                        other.execute("ROLLBACK")
                    finally:
                        other.close()
                    return original(*args, **kwargs)

                try:
                    with network_paths.treat_as_network(self.sources_root) if network else _nothing(), \
                            patch.object(files, "_validate_prepared_source_fingerprints", wrapper):
                        files._create_imported_cells_impl(request, db)
                finally:
                    db.close()
                self.assertEqual(observed, [False])


class RegistrationIOBudgetTests(_RegistrationCase):
    """Per network source: 1 stat in Stage A on a header-cache hit, 1 full hash, 1 commit-guard stat."""

    def test_network_registration_io_budget(self):
        paths = _make_sources(self.sources_root, 5)
        request = _request(paths)
        tracked = {os.path.normcase(str(path)) for path in paths}
        local = threading.local()
        counts: dict[tuple[str, str], int] = {}
        lock = threading.Lock()
        real_stat, real_hash = os.stat, parsing.compute_hash

        def count(path, kind):
            key = os.path.normcase(os.fspath(path)) if not isinstance(path, int) else None
            if key in tracked:
                phase = getattr(local, "phase", "other")
                with lock:
                    counts[(phase, kind)] = counts.get((phase, kind), 0) + 1

        def counting_stat(path, *args, **kwargs):
            count(path, "stat")
            return real_stat(path, *args, **kwargs)

        def counting_hash(path, *args, **kwargs):
            count(path, "hash")
            return real_hash(path, *args, **kwargs)

        def phased(name, phase):
            original = getattr(files, name)

            def wrapper(*args, **kwargs):
                previous = getattr(local, "phase", "other")
                local.phase = phase
                try:
                    return original(*args, **kwargs)
                finally:
                    local.phase = previous

            return patch.object(files, name, wrapper)

        with phased("_prepare_import_source_filesystem", "stage_a"), \
                phased("_validate_prepared_source_fingerprint", "hash_pass"), \
                phased("_stat_guard_prepared_source", "commit_guard"), \
                patch.object(os, "stat", counting_stat), \
                patch.object(parsing, "compute_hash", counting_hash):
            self.register(request, network=True)
        n = len(paths)
        self.assertEqual(counts.get(("stage_a", "stat")), n)
        self.assertIsNone(counts.get(("stage_a", "hash")))
        self.assertEqual(counts.get(("hash_pass", "hash")), n)
        self.assertEqual(counts.get(("commit_guard", "stat")), n)
        self.assertIsNone(counts.get(("commit_guard", "hash")))

    def test_header_cache_miss_keeps_the_pre_and_post_read_stats(self):
        paths = _make_sources(self.sources_root, 4)
        request = _request(paths)
        import_inspection._header_cache.clear()
        reads = []
        original = parsing.read_header_metadata
        guards = []
        original_guard = parsing.assert_source_fingerprint

        def reading(path, *args, **kwargs):
            reads.append(Path(path).name)
            return original(path, *args, **kwargs)

        def guard(path, *args, **kwargs):
            guards.append(Path(path).name)
            return original_guard(path, *args, **kwargs)

        with patch.object(parsing, "read_header_metadata", reading), \
                patch.object(parsing, "assert_source_fingerprint", guard):
            self.register(request, network=True)
        self.assertEqual(sorted(reads), sorted(path.name for path in paths))
        self.assertEqual(sorted(guards), sorted(path.name for path in paths))


class NetworkContinuationAttachTests(unittest.TestCase):
    def test_network_attach_hashes_before_the_write_lock_and_stat_guards_the_commit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            engine, Session = _file_session(root)
            db = Session()
            old_path = root / "old.ndax"
            old_path.write_bytes(b"old source")
            staged_path = root / "continued.ndax"
            staged_path.write_bytes(b"continued source")
            old_fingerprint = parsing.capture_source_fingerprint(old_path)
            staged_fingerprint = parsing.capture_source_fingerprint(staged_path)
            cell = Cell(name="Network continuation")
            test = Test(cell=cell, name="Imported file")
            old_source = SourceFile(
                hash=old_fingerprint.hash, path=str(old_path), filename=old_path.name,
                size=old_fingerprint.size, ext="ndax", observed_size=old_fingerprint.size,
                observed_mtime_ns=old_fingerprint.mtime_ns, parse_status="parsed",
                parser_version=parsing.PARSER_VERSION, capacity_summary_status="ready",
            )
            db.add_all([cell, test, old_source])
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=old_source.id, position=0))
            db.commit()
            analysis = {
                "sources": [{"kind": "staged", "key": staged_path.name, "hash": staged_fingerprint.hash,
                             "inspection_status": "ready"}],
                "findings": [], "inspection_complete": True, "can_submit": True,
            }
            request = files.AttachContinuationsRequest(sources=[files.ContinuationInspectSourceRequest(
                staged_name=staged_path.name, source_path=str(staged_path),
                inspection={"hash": staged_fingerprint.hash, "size": staged_fingerprint.size,
                            "mtime_ns": str(staged_fingerprint.mtime_ns)},
            )])
            events = []
            original_register = files._register_or_refresh_source_file
            original_execute = db.execute

            def register_then_mutate(*args, **kwargs):
                result = original_register(*args, **kwargs)
                staged_path.write_bytes(b"mutated after registration")
                return result

            def hashing(path, *args, **kwargs):
                events.append("hash")
                return parsing_hash(path, *args, **kwargs)

            def executing(statement, *args, **kwargs):
                if "UPDATE tests" in str(statement):
                    events.append("write lock")
                return original_execute(statement, *args, **kwargs)

            parsing_hash = parsing.compute_hash
            try:
                with network_paths.treat_as_network(root), \
                        patch.object(files, "_inspect_test_chain", return_value=analysis), \
                        patch.object(files.parsing, "read_header_metadata", return_value={}), \
                        patch.object(files, "_register_or_refresh_source_file", side_effect=register_then_mutate), \
                        patch.object(files, "start_import_cache_jobs") as start_cache, \
                        patch.object(files.parsing, "compute_hash", hashing), \
                        patch.object(db, "execute", executing):
                    with self.assertRaises(files.HTTPException) as raised:
                        files.attach_continuations(test.id, request, db)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertIn("changed before commit", str(raised.exception.detail))
                start_cache.assert_not_called()
                self.assertEqual(events, ["hash", "write lock"])
                self.assertEqual(db.query(TestFile).count(), 1)
            finally:
                db.close()
                engine.dispose()


class _nothing:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


if __name__ == "__main__":
    unittest.main()
