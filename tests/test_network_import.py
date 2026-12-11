"""Spec 128: faster imports from network locations.

Network behaviour is exercised on local temporary files through the
``network_paths.treat_as_network`` seam (decision 3).
"""
from __future__ import annotations

import builtins
import contextlib
import importlib.util
import io
import json
import os
import shutil
import time
import sqlite3
import sys
import threading
import traceback
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402
from app.models import Cell, SourceFile, Test, TestFile  # noqa: E402
from app.routers import files  # noqa: E402
from app.services import cache, cache_maintenance, import_inspection, lean_reads, mcp_file_inspect, network_paths, parsing, source_paths, source_readability  # noqa: E402
from app.services.source_format_errors import InvalidSourceFormatError  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

_base_folder = None


def _base_source() -> Path:
    """A small synthetic recording, written once per module (Spec 134 Part D).

    The registration, staging and guard tests need valid sources with distinct
    hashes, not real data; every golden source still builds identically staged
    and direct in ``test_every_golden_source_builds_identically_staged_and_direct``.
    """
    global _base_folder
    from tests import synthetic_neware

    if _base_folder is None:
        _base_folder = TemporaryDirectory()
    path = Path(_base_folder.name) / "base.ndax"
    if not path.exists():
        synthetic_neware.write_ndax(path, synthetic_neware.Plan(cycles=5, points=10))
    return path


def tearDownModule():
    if _base_folder is not None:
        _base_folder.cleanup()


def _make_sources(root: Path, count: int) -> list[Path]:
    """Distinct-hash copies of one recording (a ZIP comment changes only the hash)."""
    root.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = root / f"cell_{index:02d}.ndax"
        shutil.copyfile(_base_source(), path)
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

    copy_schema(engine, Base.metadata)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _request(paths: list[Path], prefix: str = "Network cell", *, keep_copy: bool = False) -> files.ImportCellsRequest:
    cells = []
    for index, path in enumerate(paths):
        inspected = import_inspection.inspect_file(str(path), keep_copy=keep_copy)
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


def _open_windows_handle(path: Path, *, access: int, share: int) -> int:
    """A raw handle with the given access and sharing, as another program would hold."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    handle = kernel32.CreateFileW(str(path), access, share, None, 3, 0x80, None)  # OPEN_EXISTING
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _close_windows_handle(handle: int) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle(handle)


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
        # Registration copies (Spec 128.1) go to this test's own cache folder.
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.cache_patch.start()
        self.start_cache = patch.object(files, "start_import_cache_jobs", return_value={"queued": False})
        self.start_cache.start()
        import_inspection.inspection_copies.discard_all()

    def tearDown(self):
        import_inspection.inspection_copies.discard_all()
        self.start_cache.stop()
        self.cache_patch.stop()
        self.engine.dispose()
        self._tmp.cleanup()

    def staging_entries(self) -> list[Path]:
        root = cache.staging_root()
        return list(root.iterdir()) if root.exists() else []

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

        real_copy = cache.copy_source_to_staging

        def counting_copy(path, *args, **kwargs):
            # Spec 128.1: the hash pass may hash a network source into a local
            # copy for the cache build; that is its one full read.
            count(path, "hash")
            return real_copy(path, *args, **kwargs)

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

        real_lstat, real_realpath = os.lstat, os.path.realpath

        def counting_lstat(path, *args, **kwargs):
            count(path, "stat")
            return real_lstat(path, *args, **kwargs)

        def counting_realpath(path, *args, **kwargs):
            count(path, "resolve")
            return real_realpath(path, *args, **kwargs)

        with phased("_resolve_stage_a_source", "resolve"), \
                phased("_prepare_import_source_filesystem", "stage_a"), \
                phased("_validate_prepared_source_fingerprint", "hash_pass"), \
                phased("_stat_guard_prepared_source", "commit_guard"), \
                patch.object(os, "stat", counting_stat), \
                patch.object(os, "lstat", counting_lstat), \
                patch.object(os.path, "realpath", counting_realpath), \
                patch.object(parsing, "compute_hash", counting_hash), \
                patch.object(cache, "copy_source_to_staging", counting_copy):
            self.register(request, network=True)
        n = len(paths)
        # Spec 128.2 P1: each folder is resolved once, so no file is; the
        # resolver's one lstat per file is Stage A's stat, reused by it.
        self.assertIsNone(counts.get(("resolve", "resolve")))
        self.assertEqual(counts.get(("resolve", "stat")), n)
        self.assertIsNone(counts.get(("stage_a", "stat")))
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


    def test_network_attach_without_a_receipt_binds_the_row_to_the_hashed_bytes(self):
        # Review 1: with no inspection receipt, registration's own stat was
        # compared with nothing, so a change after the pre-lock digest became
        # the row's identity and passed the commit stat guard.
        for network in (True, False):
            with self.subTest(network=network), TemporaryDirectory() as tmp:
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
                    staged_name=staged_path.name, source_path=str(staged_path), inspection=None,
                )])
                original_register = files._register_or_refresh_source_file

                def mutate_then_register(*args, **kwargs):
                    staged_path.write_bytes(b"the cycler appended data after the digest")
                    return original_register(*args, **kwargs)

                classification = network_paths.treat_as_network(root) if network else contextlib.nullcontext()
                try:
                    with classification, \
                            patch.object(files, "_inspect_test_chain", return_value=analysis), \
                            patch.object(files.parsing, "read_header_metadata", return_value={}), \
                            patch.object(files, "_register_or_refresh_source_file", side_effect=mutate_then_register), \
                            patch.object(files, "start_import_cache_jobs") as start_cache:
                        with self.assertRaises(files.HTTPException) as raised:
                            files.attach_continuations(test.id, request, db)
                    self.assertEqual(raised.exception.status_code, 409)
                    self.assertIn("changed before commit", str(raised.exception.detail))
                    start_cache.assert_not_called()
                    self.assertEqual(db.query(TestFile).count(), 1)
                finally:
                    db.close()
                    engine.dispose()


def _assert_no_path(case: unittest.TestCase, path_text: str, value, label=None) -> None:
    """Fail when ``value`` names ``path_text`` in any spelling, JSON-escaped included."""
    spellings = {path_text, path_text.replace("\\", "\\\\"), path_text.replace("\\", "/")}
    if isinstance(value, bytes):
        haystack = value
        spellings = {spelling.encode() for spelling in spellings}
    else:
        haystack = value if isinstance(value, str) else json.dumps(value, default=str)
    for spelling in spellings:
        case.assertNotIn(spelling, haystack, label)


def _profiler_module():
    spec = importlib.util.spec_from_file_location("profile_network_import", ROOT / "scripts" / "profile_network_import.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _SourceIO:
    """Counts stat and open calls on one source path, from any module."""

    def __init__(self, source: Path):
        self.key = os.path.normcase(os.path.abspath(source))
        self.stats = 0
        self.opens = 0
        self.lean_opens = 0
        # Spec 132.3 review L6: on Python 3.14 Path.exists() does not go
        # through os.stat, so existence checks are counted on their own.
        self.exists = 0
        # Who asked: the thread and the nearest app frames, so a surprise count names its caller.
        self.stat_callers: list[str] = []
        self._patches = []

    def _matches(self, value) -> bool:
        if isinstance(value, int):
            return False
        text = os.fspath(value)
        if isinstance(text, bytes):
            return False
        if text.startswith("\\\\?\\"):
            text = text[4:]
        return os.path.normcase(os.path.abspath(text)) == self.key

    def __enter__(self):
        real_stat, real_open, real_os_open = os.stat, builtins.open, os.open
        real_exists = os.path.exists

        def counting_exists(path, *args, **kwargs):
            if self._matches(path):
                self.exists += 1
            return real_exists(path, *args, **kwargs)

        def counting_stat(path, *args, **kwargs):
            if self._matches(path):
                self.stats += 1
                frames = [
                    f"{Path(frame.filename).name}:{frame.lineno} {frame.name}"
                    for frame in traceback.extract_stack()[:-1]
                    if "backend" in frame.filename
                ][-3:]
                self.stat_callers.append(f"{threading.current_thread().name}: {' <- '.join(reversed(frames))}")
            return real_stat(path, *args, **kwargs)

        def counting_open(file, *args, **kwargs):
            if self._matches(file):
                self.opens += 1
            return real_open(file, *args, **kwargs)

        def counting_os_open(file, *args, **kwargs):
            # Spec 132.1: the lean reads open with os.open (no handle query).
            if self._matches(file):
                self.opens += 1
                self.lean_opens += 1
            return real_os_open(file, *args, **kwargs)

        self._patches = [
            patch.object(os, "stat", counting_stat),
            patch.object(builtins, "open", counting_open),
            patch.object(io, "open", counting_open),
            patch.object(os, "open", counting_os_open),
            patch.object(os.path, "exists", counting_exists),
        ]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *_exc):
        for item in reversed(self._patches):
            item.stop()
        return False


class _StagedBuildCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.cache_patch.start()
        cache.clear_raw_layout_index_cache()
        cache.reset_staging_statistics()
        import_inspection.inspection_copies.discard_all()

    def tearDown(self):
        import_inspection.inspection_copies.discard_all()
        self.cache_patch.stop()
        cache.clear_raw_layout_index_cache()
        self._tmp.cleanup()

    def assert_only_the_inspection_copy(self, path: Path, inspection) -> None:
        """Spec 128.2 P4: a network inspection leaves its copy, and only that, in the pool."""
        fingerprint = parsing.SourceFingerprint(inspection.hash, inspection.size, inspection.mtime_ns)
        entries = self.staging_entries()
        self.assertEqual(len(entries), 1, entries)
        self.assertTrue(entries[0].name.startswith(import_inspection.INSPECTION_COPY_PREFIX))
        self.assertEqual(len(import_inspection.inspection_copies), 1)
        self.assertEqual(import_inspection.inspection_copies.discard_all(), 1)
        self.assertEqual(self.staging_entries(), [])

    def source(self, name: str = "a") -> tuple[Path, parsing.SourceFingerprint]:
        path = _make_sources(self.root / "share" / name, 1)[0]
        return path, parsing.capture_source_fingerprint(path)

    def staging_entries(self) -> list[Path]:
        root = cache.staging_root()
        return list(root.iterdir()) if root.exists() else []

    def build(self, path: Path, fingerprint: parsing.SourceFingerprint, **kwargs):
        kwargs.setdefault("prepare_time_capacity", False)
        return cache.build(fingerprint.hash, path, expected_fingerprint=fingerprint, network_source=True, **kwargs)


class StagedCacheParityTests(unittest.TestCase):
    """Staged and direct builds publish the same caches (Spec 128 P2)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = TemporaryDirectory()
        root = Path(cls._tmp.name).resolve()
        profiler = _profiler_module()
        sources = sorted((ROOT / "tests" / "fixtures" / "golden_analysis" / "sources").glob("*.ndax"))
        cls.sources = list(sources)
        excel = root / "bases" / "neware_export.xlsx"
        mpr = root / "bases" / "gcpl_channel.mpr"
        excel.parent.mkdir(parents=True)
        profiler._write_xlsx(excel)
        profiler._write_mpr(mpr)
        cls.sources += [excel, mpr]
        cls.root = root

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _published(self, cache_dir: Path, file_hash: str) -> dict[str, object]:
        directory = cache_dir / file_hash[:2] / file_hash
        published: dict[str, object] = {}
        for path in sorted(directory.iterdir()):
            if path.suffix == ".parquet":
                published[path.name] = pd.read_parquet(path)
            elif path.suffix == ".json":
                published[path.name] = json.loads(path.read_text(encoding="utf-8"))
            else:
                published[path.name] = path.read_bytes()
        return published

    def test_every_golden_source_builds_identically_staged_and_direct(self):
        for source in self.sources:
            with self.subTest(source=source.name):
                fingerprint = parsing.capture_source_fingerprint(source)
                outcomes = {}
                for mode in ("direct", "staged"):
                    cache_dir = self.root / f"cache-{mode}-{source.stem}"
                    with patch.object(cache, "CACHE_DIR", cache_dir):
                        cache.clear_raw_layout_index_cache()
                        info = cache.build(
                            fingerprint.hash, source,
                            expected_fingerprint=fingerprint,
                            network_source=(mode == "staged"),
                        )
                        self.assertFalse(cache.staging_root().exists() and any(cache.staging_root().iterdir()))
                        outcomes[mode] = (info, self._published(cache_dir, fingerprint.hash))
                cache.clear_raw_layout_index_cache()
                direct_info, direct_files = outcomes["direct"]
                staged_info, staged_files = outcomes["staged"]
                self.assertEqual(direct_info, staged_info)
                self.assertEqual(sorted(direct_files), sorted(staged_files))
                for name, direct_value in direct_files.items():
                    staged_value = staged_files[name]
                    if isinstance(direct_value, pd.DataFrame):
                        pd.testing.assert_frame_equal(direct_value, staged_value, check_exact=True)
                        self.assertEqual(direct_value.attrs, staged_value.attrs, name)
                    else:
                        self.assertEqual(direct_value, staged_value, name)
                staging_text = "cache-staged-" + source.stem + os.sep + cache.STAGING_DIR_NAME
                for name, value in staged_files.items():
                    if not isinstance(value, pd.DataFrame):
                        _assert_no_path(self, staging_text, value, name)


class StagedCacheBuildTests(_StagedBuildCase):
    def test_staged_build_reads_the_original_once_and_hashes_once(self):
        path, fingerprint = self.source()
        original_hash = parsing.compute_hash
        with patch.object(parsing, "compute_hash", wraps=original_hash) as digest, _SourceIO(path) as io_count:
            info = self.build(path, fingerprint)
        self.assertFalse(info.get("cached"))
        # The copy computes the digest; nothing else hashes the original.
        self.assertEqual(digest.call_count, 0)
        self.assertEqual(io_count.opens, 1)
        self.assertEqual(io_count.lean_opens, 1)
        # Copy post stat (Spec 132.1: the pre-read identity comes from the open
        # handle) and the post-write guard. Spec 132.3 P2: a staged build no
        # longer asks the share before its writes; its cache is keyed by the
        # copy's hash, and the post-write guard decides for the original.
        self.assertEqual(io_count.stats, 2)
        self.assertEqual(cache.staging_statistics(), {"staged": 1})
        self.assertEqual(self.staging_entries(), [])

    def test_warm_staged_build_reads_once_and_reports_cached(self):
        path, fingerprint = self.source()
        self.build(path, fingerprint)
        with _SourceIO(path) as io_count:
            info = self.build(path, fingerprint)
        self.assertTrue(info["cached"])
        self.assertEqual(io_count.opens, 1)
        self.assertEqual(io_count.lean_opens, 1)
        # Copy post stat (Spec 132.1: no pre-read stat), the warm-hit guard,
        # and the check after the derived preparation that replaces the
        # publication stat.
        self.assertEqual(io_count.stats, 3)

    def test_change_during_warm_derived_preparation_is_rejected(self):
        # Review 1: the warm-cache branch's last check of the original ran
        # before the derived preparation, yet the job skipped its own stat.
        path, fingerprint = self.source()
        self.build(path, fingerprint)
        real_prepare = cache._CacheBuild.prepare_derived

        def prepare_then_change(work, *args, **kwargs):
            real_prepare(work, *args, **kwargs)
            with open(path, "ab") as handle:
                handle.write(b"changed-during-derived-preparation")

        with patch.object(cache._CacheBuild, "prepare_derived", prepare_then_change):
            with self.assertRaises(cache.SourceChangedDuringBuild):
                self.build(path, fingerprint)
        self.assertEqual(self.staging_entries(), [])

    def test_change_during_the_copy_is_rejected(self):
        path, fingerprint = self.source()
        real_io_path = cache.source_io_path

        def append_then_open(value):
            with open(path, "ab") as handle:
                handle.write(b"appended")
            return real_io_path(value)

        with patch.object(cache, "source_io_path", side_effect=append_then_open):
            with self.assertRaises(cache.SourceChangedDuringBuild):
                self.build(path, fingerprint)
        self.assertFalse(cache.raw_path(fingerprint.hash, parsing.parser_identity(path)).exists())
        self.assertEqual(self.staging_entries(), [])

    def test_same_size_rewrite_before_the_copy_fails_the_digest(self):
        path, fingerprint = self.source()
        _same_size_rewrite(path)
        with self.assertRaisesRegex(cache.SourceChangedDuringBuild, "do not match the inspected content hash"):
            self.build(path, fingerprint)
        self.assertEqual(self.staging_entries(), [])

    def test_change_during_parsing_is_rejected_before_publication(self):
        path, fingerprint = self.source()
        real_parse = parsing.parse_timeseries

        def parse_and_change(parse_path, **kwargs):
            frame = real_parse(parse_path, **kwargs)
            with open(path, "ab") as handle:
                handle.write(b"changed")
            return frame

        with patch.object(parsing, "parse_timeseries", side_effect=parse_and_change):
            with self.assertRaises(cache.SourceChangedDuringBuild):
                self.build(path, fingerprint)
        identity = parsing.parser_identity(path)
        self.assertFalse(cache.raw_path(fingerprint.hash, identity).exists())
        self.assertFalse(cache.cycles_path(fingerprint.hash, identity).exists())
        self.assertEqual(self.staging_entries(), [])

    def test_change_after_the_write_removes_new_outputs(self):
        path, fingerprint = self.source()
        identity = parsing.parser_identity(path)
        real_write = cache._write_atomic

        def write_then_change(frame, target):
            real_write(frame, target)
            if target.name.startswith("cycles__"):
                with open(path, "ab") as handle:
                    handle.write(b"changed-after-write")

        with patch.object(cache, "_write_atomic", side_effect=write_then_change):
            with self.assertRaises(cache.SourceChangedDuringBuild):
                self.build(path, fingerprint)
        self.assertFalse(cache.raw_path(fingerprint.hash, identity).exists())
        self.assertFalse(cache.cycles_path(fingerprint.hash, identity).exists())
        self.assertEqual(self.staging_entries(), [])

    def test_cancellation_and_errors_remove_the_staging_copy(self):
        class Cancelled(BaseException):
            pass

        path, fingerprint = self.source()
        for error in (Cancelled(), RuntimeError("parse failed")):
            with self.subTest(error=type(error).__name__):
                with patch.object(parsing, "parse_timeseries", side_effect=error):
                    with self.assertRaises(type(error)):
                        self.build(path, fingerprint)
                self.assertEqual(self.staging_entries(), [])

    def test_errors_name_the_original_file_not_the_staging_copy(self):
        path, fingerprint = self.source()

        def reject(parse_path):
            raise InvalidSourceFormatError(f"Cannot read {parse_path} in {Path(parse_path).parent}")

        with patch.object(parsing, "_parse_source_timeseries", side_effect=reject):
            with self.assertRaises(InvalidSourceFormatError) as caught:
                self.build(path, fingerprint)
        message = str(caught.exception)
        self.assertIn(str(path), message)
        self.assertIn(str(path.parent), message)
        self.assertNotIn(str(cache.staging_root()), message)
        # The rejection is remembered for the original source, as a direct parse would.
        remembered = source_readability.known_rejection(path)
        self.assertIsNotNone(remembered)
        self.assertNotIn(str(cache.staging_root()), remembered.diagnostic)
        source_readability.clear()

    def test_fallback_rules_keep_the_direct_read(self):
        cases = {
            "direct_size_cap": patch.object(cache, "STAGING_MAX_BYTES", 10),
            "direct_free_space": patch.object(cache.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10**12, 10**12, 1024)),
            "direct_path_length": patch.object(cache, "_STAGING_MAX_PATH_UNITS", 10),
        }
        for index, (outcome, context) in enumerate(cases.items()):
            with self.subTest(outcome=outcome):
                cache.reset_staging_statistics()
                path, fingerprint = self.source(f"fallback-{index}")
                with context, patch.object(parsing, "compute_hash", wraps=parsing.compute_hash) as digest:
                    self.build(path, fingerprint)
                self.assertEqual(cache.staging_statistics(), {outcome: 1})
                self.assertEqual(digest.call_count, 1)

    def test_a_staging_write_failure_falls_back_without_touching_other_folders(self):
        path, fingerprint = self.source()
        taken = cache.staging_root() / "deadbeef"
        taken.mkdir(parents=True)
        (taken / "keep.txt").write_text("another build", encoding="utf-8")

        class FixedId:
            hex = "deadbeef" + "0" * 24

        with patch.object(cache.uuid, "uuid4", return_value=FixedId()):
            info = self.build(path, fingerprint)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"direct_staging_write_failed": 1})
        self.assertTrue((taken / "keep.txt").exists())

    def test_sweep_removes_only_stale_staging_folders(self):
        root = cache.staging_root()
        stale, fresh = root / "0badf00d", root / "f00dfeed"
        for folder in (stale, fresh):
            folder.mkdir(parents=True)
            (folder / "cell.ndax").write_bytes(b"x")
        old = time.time() - 2 * cache.STAGING_STALE_SECONDS
        os.utime(stale / "cell.ndax", (old, old))
        os.utime(stale, (old, old))
        self.assertEqual(cache.sweep_staging(), 1)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())

    def test_staging_folder_is_not_a_scientific_cache_directory(self):
        (cache.staging_root() / "0badf00d").mkdir(parents=True)
        with patch.object(cache_maintenance, "CACHE_DIR", cache.CACHE_DIR):
            self.assertEqual(cache_maintenance._scientific_directories(), [])


class ImportCacheJobTests(_StagedBuildCase):
    def test_network_job_stages_and_skips_the_publication_stat(self):
        path, fingerprint = self.source()
        job = {
            "staged_name": "00-a",
            "hash": fingerprint.hash,
            "path": str(path),
            "source_fingerprint": {"hash": fingerprint.hash, "size": fingerprint.size, "mtime_ns": fingerprint.mtime_ns},
            "network_source": True,
        }
        result = files._build_import_cache_worker(job)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["source_verified_after_write"])
        self.assertEqual(cache.staging_statistics(), {"staged": 1})
        local = files._build_import_cache_worker({key: value for key, value in job.items() if key != "network_source"})
        self.assertNotIn("source_verified_after_write", local)

    def test_apply_stats_only_results_not_verified_after_write(self):
        engine, Session = _file_session(self.root)
        path, fingerprint = self.source()
        db = Session()
        try:
            source = SourceFile(
                filename=path.name, path=str(path), ext=".ndax", hash=fingerprint.hash, size=fingerprint.size,
                observed_size=fingerprint.size, observed_mtime_ns=fingerprint.mtime_ns,
                parse_status="parsing",
            )
            db.add(source)
            db.commit()
            base = {
                "ok": True, "source_path": str(path), "source_hash": fingerprint.hash,
                "source_fingerprint": {"hash": fingerprint.hash, "size": fingerprint.size, "mtime_ns": fingerprint.mtime_ns},
                "parser_version": parsing.parser_identity(path), "rows": 1, "cycles": 1,
            }
            for verified, expected_calls in ((True, 0), (False, 1)):
                with self.subTest(verified=verified):
                    result = {**base, **({"source_verified_after_write": True} if verified else {})}
                    with patch.object(parsing, "assert_source_fingerprint", wraps=parsing.assert_source_fingerprint) as guard:
                        dispositions = files.apply_import_cache_results(db, {"a": source.id}, {"a": result})
                    self.assertEqual(dispositions, {"a": "applied"})
                    self.assertEqual(guard.call_count, expected_calls)
        finally:
            db.close()
            engine.dispose()


class NetworkCacheJobFlagTests(_RegistrationCase):
    def test_registration_marks_network_cache_jobs(self):
        for network in (False, True):
            with self.subTest(network=network):
                paths = _make_sources(self.sources_root / f"flag-{network}", 2)
                self.start_cache.target.start_import_cache_jobs.reset_mock()
                self.register(_request(paths, prefix=f"Flag {network}"), network=network)
                jobs = self.start_cache.target.start_import_cache_jobs.call_args.args[1]
                self.assertEqual([job.get("network_source", False) for job in jobs], [network, network])


class InspectionTests(_StagedBuildCase):
    """Spec 128 P3: header reuse for every format and the single-read header."""

    def test_only_an_inspection_asked_to_keep_its_copy_keeps_it(self):
        # Previews, folder-watch and continuation inspections never reach a
        # registration that takes the copy, so they must not fill the pool
        # (reviews 3 and 4).
        paths = _make_sources(self.root / "share" / "keep", 3)
        share = paths[0].parent
        with network_paths.treat_as_network(share):
            import_inspection.inspect_file(str(paths[0]))
        self.assertEqual(self.staging_entries(), [])
        self.assertEqual(len(import_inspection.inspection_copies), 0)
        # Every path through inspect_files: the sampled first file, then the
        # network thread pool (network_io) or the serial loop.
        for network_io in (True, False):
            for keep in (False, True):
                with self.subTest(network_io=network_io, keep_copies=keep), \
                        network_paths.treat_as_network(share):
                    import_inspection.inspection_copies.discard_all()
                    import_inspection._header_cache.clear()
                    outcomes = import_inspection.inspect_files(
                        [str(path) for path in paths], network_io=network_io, keep_copies=keep,
                    )
                    self.assertTrue(all(outcome.inspection is not None for outcome in outcomes))
                    self.assertEqual(len(import_inspection.inspection_copies), 3 if keep else 0)
        import_inspection.inspection_copies.discard_all()
        self.assertEqual(self.staging_entries(), [])

    def test_the_inspection_route_keeps_copies_only_when_asked(self):
        seen = []

        def capture(paths, **kwargs):
            seen.append(kwargs.get("keep_copies"))
            return []

        with patch.object(import_inspection, "inspect_files", side_effect=capture):
            for keep in (None, False, True):
                extra = {} if keep is None else {"keep_copies": keep}
                request = files.ImportPathInspectRequest(paths=[str(self.root / "a.ndax")], **extra)
                try:
                    files.inspect_import_paths(request, MagicMock())
                except Exception:
                    pass  # only the inspection call matters here
        self.assertEqual(seen, [False, False, True])

    def setUp(self):
        super().setUp()
        import_inspection._header_cache.clear()
        profiler = _profiler_module()
        self.excel = self.root / "share" / "excel" / "export.xlsx"
        self.excel.parent.mkdir(parents=True)
        profiler._write_xlsx(self.excel)

    def tearDown(self):
        import_inspection._header_cache.clear()
        super().tearDown()

    def test_second_inspection_of_unchanged_ndax_and_xlsx_reads_no_header(self):
        ndax, _ = self.source()
        for path in (ndax, self.excel):
            with self.subTest(source=path.suffix):
                first = import_inspection.inspect_file(str(path))
                with patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header, \
                        _SourceIO(path) as io_count:
                    second = import_inspection.inspect_file(str(path))
                self.assertEqual(header.call_count, 0)
                self.assertEqual(second.metadata, first.metadata)
                # One digest between two stats; no header read, so no guard.
                self.assertEqual((io_count.opens, io_count.stats), (1, 2))

    def test_a_cached_header_for_another_path_is_not_reused(self):
        ndax, _ = self.source()
        twin = ndax.with_name("twin.ndax")
        shutil.copy2(ndax, twin)
        import_inspection.inspect_file(str(ndax))
        with patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header:
            import_inspection.inspect_file(str(twin))
        self.assertEqual(header.call_count, 1)

    def test_network_single_read_header_matches_the_direct_header(self):
        sources = sorted((ROOT / "tests" / "fixtures" / "golden_analysis" / "sources").glob("*.ndax")) + [self.excel]
        share = self.root / "share" / "parity"
        share.mkdir(parents=True)
        for source in sources:
            with self.subTest(source=source.name):
                path = share / source.name
                shutil.copyfile(source, path)
                import_inspection._header_cache.clear()
                direct = import_inspection.inspect_file(str(path))
                import_inspection._header_cache.clear()
                with network_paths.treat_as_network(share), \
                        patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header, \
                        _SourceIO(path) as io_count:
                    staged = import_inspection.inspect_file(str(path), keep_copy=True)
                self.assertEqual(staged.metadata, direct.metadata)
                self.assertEqual((staged.hash, staged.size, staged.mtime_ns), (direct.hash, direct.size, direct.mtime_ns))
                self.assertEqual(header.call_count, 1)
                self.assertNotEqual(Path(header.call_args.args[0]), path)
                # Spec 132.1: one lean open and one stat (after the read).
                self.assertEqual((io_count.opens, io_count.lean_opens, io_count.stats), (1, 1, 1))
                _assert_no_path(self, str(cache.staging_root()), staged.metadata)
                self.assert_only_the_inspection_copy(path, staged)

    def test_network_header_over_the_cap_reads_the_source_directly(self):
        ndax, _ = self.source()
        with network_paths.treat_as_network(ndax.parent), \
                patch.object(import_inspection, "SINGLE_READ_HEADER_MAX_BYTES", 10), \
                patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header:
            import_inspection.inspect_file(str(ndax))
        self.assertEqual(Path(header.call_args.args[0]), ndax)
        self.assertEqual(self.staging_entries(), [])

    def test_network_header_with_a_long_staging_path_reads_the_source_directly(self):
        ndax, _ = self.source()
        with network_paths.treat_as_network(ndax.parent), \
                patch.object(cache, "_STAGING_MAX_PATH_UNITS", 10), \
                patch.object(import_inspection, "_reserve_staging_room") as reserve, \
                patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header:
            import_inspection.inspect_file(str(ndax))
        self.assertEqual(Path(header.call_args.args[0]), ndax)
        reserve.assert_not_called()
        self.assertEqual(self.staging_entries(), [])

    def test_network_change_during_the_copy_is_rejected(self):
        ndax, _ = self.source()
        real_readinto = lean_reads.LeanSourceFile.readinto
        appended = []

        def read_then_append(reader, buffer):
            # Spec 132.1: the identity before the read is taken when the file
            # opens, so the change goes in after the first read.
            count = real_readinto(reader, buffer)
            if not appended:
                with open(ndax, "ab") as handle:
                    handle.write(b"appended")
                appended.append(True)
            return count

        with network_paths.treat_as_network(ndax.parent), \
                patch.object(lean_reads.LeanSourceFile, "readinto", read_then_append):
            with self.assertRaisesRegex(import_inspection.SourceInspectionRejection, "changed during inspection"):
                import_inspection.inspect_file(str(ndax))
        self.assertEqual(appended, [True])
        self.assertEqual(self.staging_entries(), [])

    def test_network_change_just_before_the_open_reads_the_new_version(self):
        # Spec 132.1 D2: a change before the open is read whole, with the new
        # version's identity, instead of being refused.
        ndax, _ = self.source()
        real_io_path = cache.source_io_path

        def append_then_open(value):
            with open(ndax, "ab") as handle:
                handle.write(b"appended")
            return real_io_path(value)

        with network_paths.treat_as_network(ndax.parent), \
                patch.object(cache, "source_io_path", side_effect=append_then_open):
            inspected = import_inspection.inspect_file(str(ndax))
        after = ndax.stat()
        self.assertEqual((inspected.size, inspected.mtime_ns), (after.st_size, after.st_mtime_ns))
        self.assertEqual(inspected.hash, parsing.compute_hash(ndax).lower())
        self.assertEqual(self.staging_entries(), [])

    def test_network_cancellation_during_the_copy_cleans_up(self):
        ndax, _ = self.source()
        with network_paths.treat_as_network(ndax.parent):
            with self.assertRaises(import_inspection.ImportInspectionCancelled):
                import_inspection.inspect_file(str(ndax), is_cancelled=iter([False, True, True, True]).__next__)
        self.assertEqual(self.staging_entries(), [])

    def mpr(self, name: str = "cell.mpr") -> Path:
        path = self.root / "share" / "mpr" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _profiler_module()._write_mpr(path)
        return path

    def mpr_opens(self, path: Path):
        """Counts MPR container opens of ``path`` (the reader opens through a handle)."""
        key = os.path.normcase(os.path.abspath(path))
        calls = []
        real = parsing.biologic_mpr.read_mpr

        def counting(source, *args, **kwargs):
            calls.append(os.path.normcase(os.path.abspath(os.fspath(source))) == key)
            return real(source, *args, **kwargs)

        return calls, patch.object(parsing.biologic_mpr, "read_mpr", side_effect=counting)

    def test_network_mpr_is_read_once_from_a_staging_copy(self):
        path = self.mpr()
        for read_mode in ("safe", "permissive"):
            with self.subTest(read_mode=read_mode):
                import_inspection._header_cache.clear()
                direct = import_inspection.inspect_file(str(path), read_mode=read_mode)
                import_inspection._header_cache.clear()
                calls, counting = self.mpr_opens(path)
                with network_paths.treat_as_network(path.parent), counting, _SourceIO(path) as io_count:
                    staged = import_inspection.inspect_file(str(path), read_mode=read_mode, keep_copy=True)
                self.assertEqual(staged.metadata, direct.metadata)
                self.assertEqual(staged.measurement_times, direct.measurement_times)
                self.assertEqual((staged.hash, staged.size, staged.mtime_ns), (direct.hash, direct.size, direct.mtime_ns))
                # The copy is the only read of the original: one open between two
                # stats. The header, read mode and measurement times use the copy,
                # opened once.
                # Spec 132.1: one lean open and one stat (after the read).
                self.assertEqual((io_count.opens, io_count.lean_opens, io_count.stats), (1, 1, 1))
                self.assertEqual(calls, [False])
                _assert_no_path(self, str(cache.staging_root()), staged.metadata)
                self.assert_only_the_inspection_copy(path, staged)
        self.assertTrue(direct.measurement_times)

    def test_mpr_header_reads_share_one_opened_document(self):
        path = self.mpr()
        cases = (
            ("local", _nothing),
            ("network over the copy cap", lambda: _stacked(
                network_paths.treat_as_network(path.parent),
                patch.object(import_inspection, "SINGLE_READ_HEADER_MAX_BYTES", 10),
            )),
        )
        for label, context in cases:
            for read_mode in ("safe", "permissive"):
                with self.subTest(case=label, read_mode=read_mode):
                    import_inspection._header_cache.clear()
                    calls, counting = self.mpr_opens(path)
                    with context(), counting:
                        inspection = import_inspection.inspect_file(str(path), read_mode=read_mode)
                    # Metadata, read mode and measurement times: one open, not two or three.
                    self.assertEqual(calls, [True])
                    self.assertTrue(inspection.measurement_times)

    def test_shared_header_documents_close_at_the_end_and_retry_failed_opens(self):
        path = self.mpr()
        mpr = parsing.biologic_mpr
        with mpr.shared_header_documents():
            with mpr.read_mpr_header(path) as first:
                pass
            with mpr.read_mpr_header(path) as second:
                self.assertIs(second, first)
            self.assertFalse(first._closed)
        self.assertTrue(first._closed)
        with mpr.read_mpr_header(path) as outside:
            self.assertIsNot(outside, first)
        self.assertTrue(outside._closed)
        missing = path.with_name("missing.mpr")
        with mpr.shared_header_documents():
            with self.assertRaises(mpr.MprError):
                mpr.read_mpr_header(missing)
            shutil.copyfile(path, missing)
            # The failed open was not remembered: the file now opens.
            with mpr.read_mpr_header(missing) as reopened:
                self.assertEqual(reopened.path, missing)
            # A borrower's close leaves the shared document open.
            mpr.read_mpr_header(missing).close()
            with mpr.read_mpr_header(missing) as again:
                self.assertIs(again, reopened)
                self.assertFalse(again._closed)
        self.assertTrue(reopened._closed)

    def test_shared_header_scope_keeps_the_block_error_when_closing_fails(self):
        path = self.mpr()
        mpr = parsing.biologic_mpr
        with patch.object(mpr.MprDocument, "close", side_effect=mpr.MprError("view still held")):
            with self.assertRaisesRegex(ValueError, "the block's own error"):
                with mpr.shared_header_documents():
                    with mpr.read_mpr_header(path):
                        pass
                    raise ValueError("the block's own error")
            with self.assertRaisesRegex(mpr.MprError, "view still held"):
                with mpr.shared_header_documents():
                    with mpr.read_mpr_header(path):
                        pass


class _stacked:
    def __init__(self, *contexts):
        self.contexts = contexts
        self.stack = None

    def __enter__(self):
        self.stack = contextlib.ExitStack()
        for context in self.contexts:
            self.stack.enter_context(context)
        return None

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)


class _nothing:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


class RegistrationCopyTests(_RegistrationCase):
    """Spec 128.1 P2: the final hash pass copies network sources for the cache job."""

    def jobs(self) -> list[dict]:
        return self.start_cache.target.start_import_cache_jobs.call_args.args[1]

    def test_network_registration_hands_each_cache_job_a_verified_copy(self):
        paths = _make_sources(self.sources_root, 5)
        self.register(_request(paths), network=True)
        jobs = self.jobs()
        self.assertEqual(len(jobs), 5)
        for job in jobs:
            copy = Path(job["registration_copy"])
            self.assertEqual(copy.parent.parent, cache.staging_root().resolve())
            self.assertEqual(copy.name, Path(job["path"]).name)
            self.assertEqual(copy.read_bytes(), Path(job["path"]).read_bytes())
            self.assertEqual(parsing.compute_hash(copy), job["hash"])
        self.assertEqual(len(self.staging_entries()), 5)

    def test_local_registration_makes_no_copy(self):
        paths = _make_sources(self.sources_root, 5)
        self.register(_request(paths), network=False)
        self.assertTrue(all("registration_copy" not in job for job in self.jobs()))
        self.assertEqual(self.staging_entries(), [])

    def test_only_sources_that_get_a_cache_job_are_copied(self):
        with network_paths.treat_as_network(self.sources_root):
            path = str(self.sources_root / "a.ndax")
            self.assertTrue(files._wants_registration_copy({"source_path": path, "cache_ready": False, "metadata_only": False}))
            self.assertFalse(files._wants_registration_copy({"source_path": path, "cache_ready": True, "metadata_only": False}))
            self.assertFalse(files._wants_registration_copy({"source_path": path, "cache_ready": False, "metadata_only": True}))
        self.assertFalse(files._wants_registration_copy({"source_path": path, "cache_ready": False, "metadata_only": False}))

    def test_a_change_during_the_copying_hash_pass_fails_and_leaves_no_copy(self):
        paths = _make_sources(self.sources_root, 5)
        real_copy = cache.copy_source_to_staging

        def change_one(source, *args, **kwargs):
            if Path(source).name == paths[2].name:
                with open(source, "ab") as handle:
                    handle.write(b"appended by the cycler")
            return real_copy(source, *args, **kwargs)

        with patch.object(cache, "copy_source_to_staging", change_one):
            with self.assertRaises(files.HTTPException) as raised:
                self.register(_request(paths), network=True)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "source_identity_unstable")
        self.assertEqual(raised.exception.detail["filename"], paths[2].name)
        self.assertEqual(self.registered_cells(), 0)
        self.assertEqual(self.staging_entries(), [])

    def test_a_same_size_rewrite_before_the_hash_pass_still_fails_the_digest(self):
        paths = _make_sources(self.sources_root, 4)
        request = _request(paths)
        real_validate = files._validate_prepared_source_fingerprints

        def rewrite_then_validate(*args, **kwargs):
            _same_size_rewrite(paths[1])
            return real_validate(*args, **kwargs)

        with patch.object(files, "_validate_prepared_source_fingerprints", rewrite_then_validate):
            with self.assertRaises(files.HTTPException) as raised:
                self.register(request, network=True)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(self.staging_entries(), [])

    def test_a_failure_after_the_hash_pass_removes_every_copy(self):
        paths = _make_sources(self.sources_root, 5)

        def fail(*_args, **_kwargs):
            self.assertEqual(len(self.staging_entries()), 5)
            raise files.HTTPException(409, "changed before commit")

        with patch.object(files, "_stat_guard_prepared_sources", fail):
            with self.assertRaises(files.HTTPException):
                self.register(_request(paths), network=True)
        self.assertEqual(self.registered_cells(), 0)
        self.assertEqual(self.staging_entries(), [])

    def test_a_failed_cache_handoff_removes_every_copy(self):
        paths = _make_sources(self.sources_root, 4)
        self.start_cache.target.start_import_cache_jobs.side_effect = RuntimeError("no thread")
        try:
            with self.assertRaises(RuntimeError):
                self.register(_request(paths), network=True)
        finally:
            self.start_cache.target.start_import_cache_jobs.side_effect = None
        self.assertEqual(self.staging_entries(), [])

    def test_the_budget_limits_the_copies_and_the_rest_are_only_hashed(self):
        paths = _make_sources(self.sources_root, 5)
        size = paths[0].stat().st_size
        with patch.object(cache, "REGISTRATION_COPY_BUDGET_BYTES", size * 2 + size // 2):
            self.register(_request(paths), network=True)
        copies = [job for job in self.jobs() if job.get("registration_copy")]
        self.assertEqual(len(copies), 2)
        self.assertEqual(len(self.staging_entries()), 2)
        self.assertEqual(self.registered_cells(), 5)

    def test_a_staging_write_failure_hashes_without_a_copy(self):
        paths = _make_sources(self.sources_root, 4)

        def cannot_write(*_args, **_kwargs):
            raise cache.StagingWriteError("disk full")

        with patch.object(cache, "copy_source_to_staging", cannot_write):
            self.register(_request(paths), network=True)
        self.assertTrue(all("registration_copy" not in job for job in self.jobs()))
        self.assertEqual(self.staging_entries(), [])
        self.assertEqual(self.registered_cells(), 4)

    def test_copies_being_written_count_against_free_space(self):
        # Review of 128.1: parallel hash-pass threads each saw the same free
        # space before any copy was on disk.
        size = 10 * 1024 * 1024
        free = [cache.STAGING_FREE_SPACE_MARGIN_BYTES + 2 * size + size // 2]
        usage = lambda _path: shutil._ntuple_diskusage(10**12, 0, free[0])  # noqa: E731
        first, second = files.RegistrationCopies(disk_usage=usage), files.RegistrationCopies(disk_usage=usage)
        self.assertTrue(first.reserve(size))
        self.assertTrue(second.reserve(size))  # another registration shares the disk
        self.assertFalse(first.reserve(size))
        # The first copy is now on disk: free space shows it, the in-flight count no longer does.
        free[0] -= size
        first.written(size)
        self.assertFalse(second.reserve(size))
        second.release(size)  # a copy that failed is no longer in flight
        self.assertTrue(second.reserve(size))
        second.release(size)
        first.release(0)
        self.assertEqual(files._registration_copy_inflight_bytes, 0)

    def test_a_nearly_full_disk_limits_the_copies_of_a_registration(self):
        paths = _make_sources(self.sources_root, 6)
        size = paths[0].stat().st_size
        start_free = cache.STAGING_FREE_SPACE_MARGIN_BYTES + 2 * size + size // 2

        def usage(path):
            root = cache.staging_root()
            used = sum(item.stat().st_size for item in root.rglob("*") if item.is_file()) if root.exists() else 0
            return shutil._ntuple_diskusage(10**12, 0, start_free - used)

        # The registration's own RegistrationCopies sees this disk; the
        # per-file staging check (real disk) is not what is under test.
        with patch.object(files.RegistrationCopies.__init__, "__kwdefaults__", {"budget_bytes": None, "disk_usage": usage}), \
                patch.object(cache, "staging_fallback_reason", return_value=None):
            self.register(_request(paths), network=True)
        copies = [job for job in self.jobs() if job.get("registration_copy")]
        self.assertEqual(len(copies), 2)
        self.assertEqual(self.registered_cells(), 6)
        self.assertEqual(files._registration_copy_inflight_bytes, 0)

    def test_a_fallback_reason_hashes_without_a_copy(self):
        paths = _make_sources(self.sources_root, 4)
        with patch.object(cache, "STAGING_MAX_BYTES", 10):
            self.register(_request(paths), network=True)
        self.assertTrue(all("registration_copy" not in job for job in self.jobs()))
        self.assertEqual(self.staging_entries(), [])


class RegistrationCopyBuildTests(_StagedBuildCase):
    """Spec 128.1 P2: the cache build parses registration's copy."""

    def registration_copy(self, path: Path, fingerprint: parsing.SourceFingerprint) -> Path:
        folder = cache.new_staging_dir()
        copy = folder / path.name
        cache.copy_source_to_staging(path, copy, expected=fingerprint, file_hash=fingerprint.hash)
        return copy

    def frames(self, fingerprint: parsing.SourceFingerprint, identity: str):
        return (
            pd.read_parquet(cache.raw_path(fingerprint.hash, identity)),
            pd.read_parquet(cache.cycles_path(fingerprint.hash, identity)),
        )

    def test_build_parses_the_copy_without_opening_the_original(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        with patch.object(parsing, "compute_hash", wraps=parsing.compute_hash) as digest, _SourceIO(path) as io_count:
            info = self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(info.get("cached"))
        # Checked first so a failure names the path the build took (a claim a
        # busy machine blocked falls back to the share and stats it again).
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})
        self.assertEqual(io_count.opens, 0)
        # Only the post-write guard touches the original (Spec 132.3 P2: the
        # pre-publish guard of a staged build was dropped).
        self.assertEqual(io_count.stats, 1)
        # One hash, of the local copy (moved to its claimed folder).
        hashed = [Path(call.args[0]) for call in digest.call_args_list]
        self.assertEqual(len(hashed), 1)
        self.assertEqual(hashed[0].name, copy.name)
        self.assertEqual(hashed[0].parent.parent, cache.staging_root())
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})
        self.assertEqual(self.staging_entries(), [])
        identity = info["parser_version"]
        raw, cycles = self.frames(fingerprint, identity)
        # Same output as a direct build of the original.
        cache.remove_hash_cache(fingerprint.hash)
        direct = cache.build(fingerprint.hash, path, expected_fingerprint=fingerprint, prepare_time_capacity=False)
        self.assertEqual(direct["parser_version"], identity)
        direct_raw, direct_cycles = self.frames(fingerprint, identity)
        pd.testing.assert_frame_equal(raw, direct_raw)
        pd.testing.assert_frame_equal(cycles, direct_cycles)
        self.assertEqual(
            {key: info[key] for key in ("rows", "cycles", "total_charge_capacity_mah", "total_discharge_capacity_mah")},
            {key: direct[key] for key in ("rows", "cycles", "total_charge_capacity_mah", "total_discharge_capacity_mah")},
        )

    def test_an_altered_copy_falls_back_to_the_share(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        _same_size_rewrite(copy)
        info = self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_altered": 1, "staged": 1})
        self.assertEqual(self.staging_entries(), [])

    def test_a_missing_copy_falls_back_to_the_share(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        cache.discard_registration_copy(copy)
        info = self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_missing": 1, "staged": 1})

    def test_a_change_to_the_original_before_the_build_is_rejected(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        with open(path, "ab") as handle:
            handle.write(b"appended after registration")
        with self.assertRaises(cache.SourceChangedDuringBuild):
            self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(cache.raw_path(fingerprint.hash, parsing.parser_identity(copy)).exists())
        self.assertEqual(self.staging_entries(), [])

    def test_a_change_during_parsing_of_the_copy_is_rejected(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        real_parse = parsing.parse_timeseries

        def parse_and_change(parse_path, **kwargs):
            frame = real_parse(parse_path, **kwargs)
            with open(path, "ab") as handle:
                handle.write(b"changed")
            return frame

        with patch.object(parsing, "parse_timeseries", side_effect=parse_and_change):
            with self.assertRaises(cache.SourceChangedDuringBuild):
                self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(cache.raw_path(fingerprint.hash, parsing.parser_identity(copy)).exists())
        self.assertEqual(self.staging_entries(), [])

    def test_a_path_outside_the_staging_folder_is_neither_used_nor_removed(self):
        path, fingerprint = self.source()
        foreign = self.root / "elsewhere" / path.name
        foreign.parent.mkdir()
        shutil.copyfile(path, foreign)
        self.assertIsNone(cache.registration_copy_owner(foreign))
        self.assertIsNone(cache.registration_copy_owner(cache.staging_root() / path.name))
        self.build(path, fingerprint, registration_copy=foreign)
        self.assertTrue(foreign.exists())
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_foreign": 1, "staged": 1})

    def test_a_copy_with_another_name_is_not_used(self):
        path, fingerprint = self.source()
        folder = cache.new_staging_dir()
        renamed = folder / ("other" + path.suffix)
        shutil.copyfile(path, renamed)
        self.build(path, fingerprint, registration_copy=renamed)
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_name": 1, "staged": 1})
        self.assertEqual(self.staging_entries(), [])

    def test_a_local_build_removes_a_copy_it_does_not_use(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        cache.build(fingerprint.hash, path, expected_fingerprint=fingerprint, prepare_time_capacity=False, registration_copy=copy)
        self.assertEqual(cache.staging_statistics(), {})
        self.assertEqual(self.staging_entries(), [])

    def test_the_claimed_copy_survives_the_staging_sweep(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        old = time.time() - 2 * cache.STAGING_STALE_SECONDS
        os.utime(copy, (old, old))
        os.utime(copy.parent, (old, old))
        verified, reason = cache._usable_registration_copy(fingerprint.hash, path, copy, fingerprint)
        self.assertIsNone(reason)
        # Claimed by moving the file into a fresh folder, the old one touched first.
        self.assertNotEqual(verified.parent, copy.parent)
        self.assertEqual(verified.name, copy.name)
        self.assertFalse(copy.exists())
        self.assertEqual(cache.sweep_staging(), 0)
        self.assertTrue(verified.exists())

    def test_a_sweep_deleting_by_the_old_name_after_the_claim_removes_nothing(self):
        # Review of 128.1: the sweep decides by age, then deletes by name.
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        verified, reason = cache._usable_registration_copy(fingerprint.hash, path, copy, fingerprint)
        self.assertIsNone(reason)
        shutil.rmtree(copy.parent, ignore_errors=True)  # what a late sweep does
        self.assertTrue(verified.exists())
        info = cache._build_staged(
            fingerprint.hash, path, False, read_mode="safe", expected_fingerprint=fingerprint,
            prepare_time_capacity=False, verified_copy=verified,
        )
        self.assertFalse(info.get("cached"))
        self.assertEqual(self.staging_entries(), [])

    def test_a_copy_the_sweep_removed_first_falls_back_to_the_share(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        old = time.time() - 2 * cache.STAGING_STALE_SECONDS
        os.utime(copy, (old, old))
        os.utime(copy.parent, (old, old))
        self.assertEqual(cache.sweep_staging(), 1)
        info = self.build(path, fingerprint, registration_copy=copy)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_missing": 1, "staged": 1})
        self.assertEqual(self.staging_entries(), [])

    @unittest.skipUnless(os.name == "nt", "Windows sharing modes")
    def test_a_handle_another_program_holds_on_the_copy_does_not_stop_the_claim(self):
        # Review 2 of 128.1: Windows refuses to rename a folder while any handle
        # is open inside it, even an attributes-only one that allows deletion
        # (an indexer reading properties); moving the file itself succeeds.
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        handle = _open_windows_handle(copy, access=0x80, share=7)  # FILE_READ_ATTRIBUTES, share R|W|D
        try:
            info = self.build(path, fingerprint, registration_copy=copy)
        finally:
            _close_windows_handle(handle)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})

    @unittest.skipUnless(os.name == "nt", "Windows sharing modes")
    def test_the_claim_waits_for_a_short_hold_that_blocks_the_move(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        handle = _open_windows_handle(copy, access=0x80000000, share=3)  # read, no delete sharing
        releaser = threading.Timer(0.2, _close_windows_handle, args=(handle,))
        releaser.start()
        try:
            info = self.build(path, fingerprint, registration_copy=copy)
        finally:
            releaser.join()
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})

    @unittest.skipUnless(os.name == "nt", "Windows sharing modes")
    def test_a_hold_longer_than_the_wait_falls_back_to_the_share(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        handle = _open_windows_handle(copy, access=0x80000000, share=3)
        try:
            with patch.object(cache, "REGISTRATION_COPY_CLAIM_WAIT_SECONDS", 0.1), \
                    self.assertLogs("app.services.cache", level="INFO") as logs:
                info = self.build(path, fingerprint, registration_copy=copy)
        finally:
            _close_windows_handle(handle)
        self.assertFalse(info.get("cached"))
        self.assertEqual(cache.staging_statistics(), {"registration_copy_unusable": 1, "registration_copy_claim_failed": 1, "staged": 1})
        self.assertTrue(any("claim_failed" in line for line in logs.output))
        # The held copy could not be removed either; the staging sweep takes
        # it later. The claim's own fresh folder is gone.
        self.assertEqual(self.staging_entries(), [copy.parent])

    def test_a_failure_after_the_move_names_its_reason_and_removes_the_claim(self):
        # Review 4 of 128.1: reasons after the move, and no folder left behind.
        for error, reason in (
            (FileNotFoundError("gone"), "missing"),
            (PermissionError("sharing violation"), "claim_failed"),
        ):
            with self.subTest(reason=reason):
                path, fingerprint = self.source(reason)
                copy = self.registration_copy(path, fingerprint)
                with patch.object(parsing, "compute_hash", side_effect=error):
                    verified, found = cache._usable_registration_copy(fingerprint.hash, path, copy, fingerprint)
                self.assertIsNone(verified)
                self.assertEqual(found, reason)
                cache.discard_registration_copy(copy)
                self.assertEqual(self.staging_entries(), [])
        path, fingerprint = self.source("unexpected")
        copy = self.registration_copy(path, fingerprint)
        with patch.object(parsing, "compute_hash", side_effect=RuntimeError("unexpected")):
            with self.assertRaises(RuntimeError):
                cache._usable_registration_copy(fingerprint.hash, path, copy, fingerprint)
        cache.discard_registration_copy(copy)
        self.assertEqual(self.staging_entries(), [])

    def test_the_import_worker_passes_the_copy(self):
        path, fingerprint = self.source()
        copy = self.registration_copy(path, fingerprint)
        job = {
            "staged_name": "00-a",
            "hash": fingerprint.hash,
            "path": str(path),
            "source_fingerprint": {"hash": fingerprint.hash, "size": fingerprint.size, "mtime_ns": fingerprint.mtime_ns},
            "network_source": True,
            "registration_copy": str(copy),
        }
        result = files._build_import_cache_worker(job)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["source_verified_after_write"])
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})
        self.assertEqual(self.staging_entries(), [])

    def test_the_cache_job_removes_copies_it_never_reached(self):
        paths = [self.source(name)[0] for name in ("a", "b", "c")]
        copies = []
        jobs = []
        for index, path in enumerate(paths):
            fingerprint = parsing.capture_source_fingerprint(path)
            copy = self.registration_copy(path, fingerprint)
            copies.append(copy)
            jobs.append({
                "staged_name": f"{index:02d}", "hash": fingerprint.hash, "path": str(path),
                "source_fingerprint": {"hash": fingerprint.hash, "size": fingerprint.size, "mtime_ns": fingerprint.mtime_ns},
                "network_source": True, "registration_copy": str(copy),
            })
        for failure in (RuntimeError("pool broke"), None):
            with self.subTest(failure=failure):
                for job, copy, path in zip(jobs, copies, paths):
                    if not copy.exists():
                        copy.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(path, copy)

                def stop_early(*_args, **_kwargs):
                    if failure is not None:
                        raise failure
                    return {}

                with patch.object(files, "build_import_caches_parallel", stop_early), \
                        patch.object(files, "SessionLocal"), \
                        patch.object(files.background_jobs, "update_item"), \
                        patch.object(files.background_jobs, "update_job"), \
                        patch.object(files, "record_activity"):
                    files.run_import_cache_jobs({job["staged_name"]: index for index, job in enumerate(jobs)}, jobs, 1)
                self.assertEqual(self.staging_entries(), [])


class ParentFolderResolverTests(unittest.TestCase):
    """Spec 128.2 P1: one resolution and one listing per folder, one lstat per file."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.folder = self.root / "share" / "Cycler A"
        self.paths = _make_sources(self.folder, 3)

    def tearDown(self):
        self._tmp.cleanup()

    def assert_same_as_full_resolution(self, value, *, stat_expected: bool):
        resolver = source_paths.ParentFolderResolver()
        path, source_stat = resolver.resolve(value)
        self.assertEqual(path, source_paths.resolved_source_io_path(value))
        if stat_expected:
            self.assertIsNotNone(source_stat)
            real = os.stat(path)
            self.assertEqual((source_stat.st_size, source_stat.st_mtime_ns), (real.st_size, real.st_mtime_ns))
        else:
            self.assertIsNone(source_stat)

    def test_regular_files_resolve_as_before_with_their_stat(self):
        for path in self.paths:
            self.assert_same_as_full_resolution(str(path), stat_expected=True)

    def test_a_name_in_another_case_falls_back_to_full_resolution(self):
        # Only a name the listing holds exactly takes the fast path: in a
        # case-sensitive folder another case may be another file, or none.
        if os.name != "nt":
            self.skipTest("case-insensitive names")
        value = str(self.folder).upper() + os.sep + self.paths[0].name.upper()
        self.assert_same_as_full_resolution(value, stat_expected=False)
        self.assertEqual(source_paths.ParentFolderResolver().resolve(value)[0].name, self.paths[0].name)
        # The folder may be typed in another case; the name is exact.
        value = str(self.folder).upper() + os.sep + self.paths[0].name
        self.assert_same_as_full_resolution(value, stat_expected=True)

    def test_a_missing_file_falls_back_with_no_stat(self):
        self.assert_same_as_full_resolution(str(self.folder / "missing.ndax"), stat_expected=False)
        self.assert_same_as_full_resolution(str(self.root / "no folder" / "x.ndax"), stat_expected=False)

    @unittest.skipUnless(os.name == "nt", "junctions")
    def test_a_folder_reached_through_a_junction_resolves_to_its_target(self):
        import _winapi

        link = self.root / "junction"
        _winapi.CreateJunction(str(self.folder), str(link))
        value = str(link / self.paths[1].name)
        self.assert_same_as_full_resolution(value, stat_expected=True)
        self.assertEqual(source_paths.ParentFolderResolver().resolve(value)[0].parent, self.folder)

    def test_a_leaf_link_falls_back_to_full_resolution(self):
        link = self.folder / "link.ndax"
        try:
            os.symlink(self.paths[0], link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links need a privilege here")
        self.assert_same_as_full_resolution(str(link), stat_expected=False)

    @unittest.skipUnless(os.name == "nt", "trailing dots and spaces")
    def test_a_name_with_a_trailing_dot_or_space_falls_back(self):
        # Only the \\?\ spelling can create these; unprefixed, Win32 strips
        # the dot or space and opens the plain name instead.
        plain = self.paths[0]
        for suffix in (".", " "):
            with self.subTest(suffix=repr(suffix)):
                odd = Path("\\\\?\\" + str(plain) + suffix)
                # An unprefixed cleanup would remove the plain name instead.
                self.addCleanup(lambda odd=odd: odd.unlink(missing_ok=True))
                odd.write_bytes(b"another file" * 3)
                try:
                    value = str(plain) + suffix
                    path, source_stat = source_paths.ParentFolderResolver().resolve(value)
                    self.assertIsNone(source_stat)
                    self.assertEqual(str(path), str(source_paths.resolved_source_io_path(value)))
                finally:
                    odd.unlink()
        # A folder ending in a dot or space, next to the folder without it:
        # resolved on its own, Win32 would strip it and list the other one.
        for suffix in (" ", "..", ". "):
            with self.subTest(folder_suffix=repr(suffix)):
                plain_folder = self.root / "run"
                plain_folder.mkdir(exist_ok=True)
                (plain_folder / "c0.ndax").write_bytes(b"plain folder")
                odd_folder = "\\\\?\\" + str(self.root / "run") + suffix
                os.mkdir(odd_folder)
                # Registered before anything else can fail: TemporaryDirectory
                # cleans up with unprefixed paths, which cannot reach it.
                self.addCleanup(shutil.rmtree, odd_folder, ignore_errors=True)
                odd_file = odd_folder + "\\c0.ndax"
                with open(odd_file, "wb") as handle:
                    handle.write(b"the folder with a trailing dot or space")
                try:
                    value = str(self.root / "run") + suffix + os.sep + "c0.ndax"
                    path, source_stat = source_paths.ParentFolderResolver().resolve(value)
                    self.assertIsNone(source_stat)
                    self.assertEqual(str(path), str(source_paths.resolved_source_io_path(value)))
                finally:
                    os.unlink(odd_file)
                    os.rmdir(odd_folder)

    @unittest.skipUnless(os.name == "nt", "8.3 names")
    def test_a_short_name_falls_back_to_full_resolution(self):
        import ctypes

        long_name = self.folder / "a rather long file name for a short alias.ndax"
        shutil.copyfile(self.paths[0], long_name)
        buffer = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(long_name), buffer, 1024)
        short = Path(buffer.value)
        if not buffer.value or short.name == long_name.name:
            self.skipTest("this volume has no 8.3 names")
        self.assert_same_as_full_resolution(str(short), stat_expected=False)

    def test_names_differing_only_in_case_are_never_mapped_to_each_other(self):
        # A listing as a case-sensitive folder or a Samba share returns it.
        class Entry:
            def __init__(self, name):
                self.name = name

        class Listing(list):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        names = ["Cell.ndax", "cell.ndax", "Other.ndax"]
        regular = os.stat(self.paths[0])
        with patch.object(source_paths.os, "scandir", lambda _path: Listing(Entry(name) for name in names)), \
                patch.object(source_paths.os, "lstat", return_value=regular), \
                patch.object(source_paths, "resolved_source_io_path", side_effect=lambda value, **_: Path(str(value))):
            resolver = source_paths.ParentFolderResolver()
            for value in ("Cell.ndax", "cell.ndax", "Other.ndax"):
                with self.subTest(value=value):
                    path, source_stat = resolver.resolve(str(self.folder / value))
                    self.assertEqual(path.name, value)
                    self.assertIsNotNone(source_stat)
            # Any other spelling, ambiguous or not, is never matched to a listed name.
            for value in ("CELL.ndax", "other.ndax"):
                with self.subTest(value=value):
                    path, source_stat = resolver.resolve(str(self.folder / value))
                    self.assertEqual((path.name, source_stat), (value, None))

    @unittest.skipUnless(os.name == "nt", "per-folder case sensitivity")
    def test_a_case_sensitive_folder_resolves_each_exact_name(self):
        import subprocess

        folder = self.root / "case sensitive"
        folder.mkdir()
        done = subprocess.run(
            ["fsutil.exe", "file", "setCaseSensitiveInfo", str(folder), "enable"],
            capture_output=True,
        )
        if done.returncode != 0:
            self.skipTest("this volume cannot enable per-folder case sensitivity")
        try:
            upper, lower, other = folder / "Cell.ndax", folder / "cell.ndax", folder / "Other.ndax"
            upper.write_bytes(b"upper")
            lower.write_bytes(b"lower bytes")
            other.write_bytes(b"other")
            resolver = source_paths.ParentFolderResolver()
            for path in (upper, lower):
                with self.subTest(name=path.name):
                    resolved, source_stat = resolver.resolve(str(path))
                    self.assertEqual(resolved.name, path.name)
                    self.assertEqual(resolved, source_paths.resolved_source_io_path(path))
                    self.assertEqual(source_stat.st_size, path.stat().st_size)
            # Another spelling falls back to full resolution, which gives 404
            # here: no such file exists in this case-sensitive folder.
            for value in ("CELL.ndax", "other.ndax"):
                with self.subTest(name=value):
                    path, source_stat = resolver.resolve(str(folder / value))
                    self.assertIsNone(source_stat)
                    self.assertEqual(str(path), str(source_paths.resolved_source_io_path(folder / value)))
                    self.assertFalse(os.path.exists(path))
        finally:
            for path in folder.iterdir():
                path.unlink()

    @unittest.skipUnless(os.name == "nt", "per-folder case sensitivity")
    def test_folders_differing_only_in_case_are_never_mapped_to_each_other(self):
        import subprocess

        root = self.root / "case sensitive folders"
        root.mkdir()
        done = subprocess.run(
            ["fsutil.exe", "file", "setCaseSensitiveInfo", str(root), "enable"],
            capture_output=True,
        )
        if done.returncode != 0:
            self.skipTest("this volume cannot enable per-folder case sensitivity")
        upper, lower = root / "Run", root / "run"
        try:
            upper.mkdir()
            lower.mkdir()
            for index in range(3):
                (upper / f"cell_{index:02d}.ndax").write_bytes(b"upper" * (index + 1))
            (lower / "cell_00.ndax").write_bytes(b"lower bytes")
            values = [str(upper / f"cell_{index:02d}.ndax") for index in range(3)] + [str(lower / "cell_00.ndax")]
            for order in (values, list(reversed(values))):
                resolver = source_paths.ParentFolderResolver(values, min_shared=1)
                results = {value: resolver.resolve(value) for value in order}
                for value, (path, source_stat) in results.items():
                    with self.subTest(value=value, first=order[0]):
                        # str(): Path equality ignores case on Windows.
                        self.assertEqual(str(path), str(source_paths.resolved_source_io_path(value)))
                        self.assertEqual(str(path.parent), str(Path(value).parent))
                        self.assertEqual(source_stat.st_size, os.stat(value).st_size)
        finally:
            for folder in (upper, lower):
                if folder.exists():
                    for path in folder.iterdir():
                        path.unlink()
                    folder.rmdir()

    def test_a_folder_with_few_of_the_sources_is_not_listed(self):
        other = _make_sources(self.root / "share" / "Single", 1)
        values = [str(path) for path in self.paths + other]
        listed = []
        real_scandir = os.scandir

        def counting_scandir(value=".", *args, **kwargs):
            listed.append(os.path.normcase(str(value)))
            return real_scandir(value, *args, **kwargs)

        resolver = source_paths.ParentFolderResolver(values)
        with patch.object(source_paths.os, "scandir", side_effect=counting_scandir):
            results = [resolver.resolve(value) for value in values]
        self.assertEqual(listed, [os.path.normcase(str(self.folder))])
        self.assertTrue(all(source_stat is not None for _, source_stat in results[:3]))
        self.assertEqual(results[3], (source_paths.resolved_source_io_path(other[0]), None))

    def test_each_folder_is_resolved_and_listed_once_across_threads(self):
        other = _make_sources(self.root / "share" / "Cycler B", 3)
        values = [str(path) for path in self.paths + other] * 6
        resolver = source_paths.ParentFolderResolver()
        real_resolve, real_scandir = source_paths.resolved_source_io_path, os.scandir
        resolved, listed = [], []

        def counting_resolve(value, *args, **kwargs):
            resolved.append(os.path.normcase(str(value)))
            return real_resolve(value, *args, **kwargs)

        def counting_scandir(value=".", *args, **kwargs):
            listed.append(os.path.normcase(str(value)))
            time.sleep(0.01)  # widen the race between threads
            return real_scandir(value, *args, **kwargs)

        from concurrent.futures import ThreadPoolExecutor

        with patch.object(source_paths, "resolved_source_io_path", side_effect=counting_resolve), \
                patch.object(source_paths.os, "scandir", side_effect=counting_scandir), \
                ThreadPoolExecutor(8) as pool:
            results = list(pool.map(resolver.resolve, values))
        self.assertEqual(sorted(resolved), sorted({os.path.normcase(str(self.folder)), os.path.normcase(str(other[0].parent))}))
        self.assertEqual(len(listed), 2)
        self.assertTrue(all(source_stat is not None for _, source_stat in results))

    def test_network_registration_stores_the_paths_full_resolution_gives(self):
        case = _RegistrationCase()
        case.setUp()
        try:
            paths = _make_sources(case.sources_root / "Upper Folder", 5)
            request = _request(paths)
            for draft in request.cells:
                draft.source_path = draft.source_path.upper() if os.name == "nt" else draft.source_path
            case.register(request, network=True)
            db = case.Session()
            try:
                stored = sorted(row.path for row in db.query(SourceFile).all())
            finally:
                db.close()
            self.assertEqual(stored, sorted(str(source_paths.resolved_source_io_path(path)) for path in paths))
        finally:
            case.tearDown()


class ImportCacheWorkerCountTests(unittest.TestCase):
    """Spec 128.2 P3: up to 8 parse workers when every input is a local copy."""

    def test_the_cap_is_8_only_for_local_inputs(self):
        with patch.object(files.os, "cpu_count", return_value=16):
            self.assertEqual(files.import_cache_worker_count(283, local_inputs=True), 8)
            self.assertEqual(files.import_cache_worker_count(283), 4)
            self.assertEqual(files.import_cache_worker_count(25, local_inputs=True), 1)
            self.assertEqual(files.import_cache_worker_count(283, max_workers=3, local_inputs=True), 3)
        with patch.object(files.os, "cpu_count", return_value=6):
            self.assertEqual(files.import_cache_worker_count(283, local_inputs=True), 3)

    def test_a_batch_counts_as_local_only_when_every_job_has_a_copy(self):
        jobs = [{"staged_name": f"{index}", "hash": f"{index:064d}", "registration_copy": "x"} for index in range(30)]
        seen = []

        def capture(n_jobs, max_workers=None, *, local_inputs=False):
            seen.append(local_inputs)
            return 1

        with patch.object(files, "import_cache_worker_count", side_effect=capture), \
                patch.object(files, "_build_import_cache_worker", side_effect=lambda job: {"staged_name": job["staged_name"]}):
            files.build_import_caches_parallel(jobs)
            jobs[7] = {key: value for key, value in jobs[7].items() if key != "registration_copy"}
            files.build_import_caches_parallel(jobs)
        self.assertEqual(seen, [True, False])


def _age(paths: list[Path], seconds: float = 3600) -> None:
    """Make sources look settled: modified well before they are inspected."""
    past = time.time() - seconds
    for path in paths:
        os.utime(path, (past, past))


def _network_request(case, paths: list[Path], prefix: str = "Network cell") -> files.ImportCellsRequest:
    # As the import inspection does: it keeps its copies for registration.
    with network_paths.treat_as_network(case.sources_root):
        return _request(paths, prefix, keep_copy=True)


class InspectionCopyRegistrationTests(_RegistrationCase):
    """Spec 128.2 P4: registration trusts a settled, unchanged inspection copy."""

    def jobs(self) -> list[dict]:
        return self.start_cache.target.start_import_cache_jobs.call_args.args[1]

    def register_counting(self, request):
        hashed, copied = [], []
        real_hash, real_copy = parsing.compute_hash, cache.copy_source_to_staging

        def counting_hash(path, *args, **kwargs):
            hashed.append(path)
            return real_hash(path, *args, **kwargs)

        def counting_copy(path, *args, **kwargs):
            copied.append(path)
            return real_copy(path, *args, **kwargs)

        with patch.object(parsing, "compute_hash", counting_hash), \
                patch.object(cache, "copy_source_to_staging", counting_copy):
            result = self.register(request, network=True)
        return result, hashed, copied

    def test_a_trusted_copy_skips_the_rehash_and_becomes_the_registration_copy(self):
        paths = _make_sources(self.sources_root, 5)
        _age(paths)
        request = _network_request(self, paths)
        self.assertEqual(len(import_inspection.inspection_copies), 5)
        _, hashed, copied = self.register_counting(request)
        self.assertEqual((hashed, copied), ([], []))  # no source read at registration
        self.assertEqual(self.registered_cells(), 5)
        self.assertEqual(len(import_inspection.inspection_copies), 0)
        jobs = self.jobs()
        self.assertEqual(len(jobs), 5)
        for job in jobs:
            copy = Path(job["registration_copy"])
            # Adopted copies move into fresh folders, which the staging sweep
            # ages from the adoption, not from the inspection.
            self.assertFalse(copy.parent.name.startswith(import_inspection.INSPECTION_COPY_PREFIX))
            self.assertEqual(parsing.compute_hash(copy), job["hash"])
        self.assertEqual(len(self.staging_entries()), 5)  # no emptied inspection folders

    def test_a_trusted_copy_over_the_registration_budget_is_rehashed(self):
        paths = _make_sources(self.sources_root, 4)
        _age(paths)
        request = _network_request(self, paths)
        checked = []
        real_capture = parsing.capture_source_fingerprint

        def counting_capture(path, *args, **kwargs):
            checked.append(path)
            return real_capture(path, *args, **kwargs)

        with patch.object(cache, "REGISTRATION_COPY_BUDGET_BYTES", 1), \
                patch.object(parsing, "capture_source_fingerprint", counting_capture):
            _, _hashed, copied = self.register_counting(request)
        self.assertEqual(copied, [])  # nothing fits the budget
        self.assertEqual(len(checked), 4)  # so every source is re-hashed in full
        self.assertEqual(self.registered_cells(), 4)
        self.assertTrue(all("registration_copy" not in job for job in self.jobs()))
        self.assertEqual(self.staging_entries(), [])

    def test_a_change_after_stage_a_is_rejected_with_source_identity_unstable(self):
        # The dedicated mutation test: Spec 128 invariant 1 as relaxed by P4.
        for change in ("append", "touch"):
            with self.subTest(change=change):
                import_inspection.inspection_copies.discard_all()
                paths = _make_sources(self.sources_root / change, 4)
                _age(paths)
                request = _network_request(self, paths)
                real = files._validate_prepared_source_fingerprint
                target = paths[2]

                def change_then_check(prepared, *args, **kwargs):
                    if Path(prepared["source_path"]).name == target.name and target.exists():
                        if change == "append":
                            with target.open("ab") as handle:
                                handle.write(b"written after inspection")
                        else:
                            os.utime(target, None)
                    return real(prepared, *args, **kwargs)

                with patch.object(files, "_validate_prepared_source_fingerprint", side_effect=change_then_check):
                    with self.assertRaises(files.HTTPException) as raised:
                        self.register(request, network=True)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertEqual(raised.exception.detail["code"], "source_identity_unstable")
                self.assertEqual(self.registered_cells(), 0)
                self.assertEqual(self.staging_entries(), [])

    def test_a_same_size_same_mtime_rewrite_is_the_accepted_trade_off(self):
        # Recorded, not hidden: such a rewrite is not caught before commit,
        # and the cache build parses the inspected bytes it hashed.
        paths = _make_sources(self.sources_root, 4)
        _age(paths)
        request = _network_request(self, paths)
        inspected = parsing.compute_hash(paths[1])
        _same_size_rewrite(paths[1])
        self.register(request, network=True)
        self.assertEqual(self.registered_cells(), 4)
        job = next(job for job in self.jobs() if Path(job["path"]).name == paths[1].name)
        self.assertEqual(job["hash"], inspected)
        self.assertEqual(parsing.compute_hash(Path(job["registration_copy"])), inspected)

    def test_a_source_modified_close_to_its_inspection_is_rehashed(self):
        paths = _make_sources(self.sources_root, 4)
        _age(paths, seconds=1)  # still possibly being written
        request = _network_request(self, paths)
        self.assertEqual(len(import_inspection.inspection_copies), 4)
        _, hashed, copied = self.register_counting(request)
        self.assertEqual(len(copied), 4)  # hashed into fresh registration copies
        self.assertEqual(self.registered_cells(), 4)
        self.assertEqual(len(import_inspection.inspection_copies), 0)
        for job in self.jobs():
            self.assertFalse(Path(job["registration_copy"]).parent.name.startswith(import_inspection.INSPECTION_COPY_PREFIX))
        self.assertEqual(len(self.staging_entries()), 4)  # the inspection copies are gone

    def test_a_source_modified_within_five_minutes_of_its_inspection_is_rehashed(self):
        # The owner's window: clock skew up to Kerberos's 5 minutes.
        self.assertEqual(files.INSPECTION_COPY_SETTLED_NS, 300 * 1_000_000_000)
        paths = _make_sources(self.sources_root, 3)
        _age(paths, seconds=60)
        request = _network_request(self, paths)
        _, _hashed, copied = self.register_counting(request)
        self.assertEqual(len(copied), 3)
        self.assertEqual(self.registered_cells(), 3)

    def test_a_copy_that_cannot_be_adopted_is_rehashed_and_leaves_nothing(self):
        for error in (FileNotFoundError, PermissionError):
            with self.subTest(error=error.__name__):
                import_inspection.inspection_copies.discard_all()
                paths = _make_sources(self.sources_root / error.__name__, 3)
                _age(paths)
                request = _network_request(self, paths, error.__name__)
                # Another registration's copies being written: a failed
                # adoption must leave that process-wide count alone.
                before = 64 * 1024**2
                inflight = patch.object(files, "_registration_copy_inflight_bytes", before)
                inflight.start()
                self.addCleanup(inflight.stop)
                made = []
                real_new = cache.new_staging_dir

                def tracking_new(*args, **kwargs):
                    folder = real_new(*args, **kwargs)
                    made.append(folder)
                    return folder

                def failing_move(source, destination):
                    raise error("held by another program")

                adopted = []
                real_adopt = files.RegistrationCopies.adopt

                def tracking_adopt(copies, copy, size):
                    result = real_adopt(copies, copy, size)
                    adopted.append((result, copies))
                    return result

                with patch.object(cache, "_move_when_released", failing_move), \
                        patch.object(cache, "new_staging_dir", tracking_new), \
                        patch.object(files.RegistrationCopies, "adopt", tracking_adopt):
                    _, _hashed, copied = self.register_counting(request)
                self.assertEqual([result for result, _ in adopted], [None] * 3)
                # The failed adoptions' reservations were undone: only the 3
                # re-hashed registration copies are reserved.
                self.assertEqual(adopted[0][1]._reserved, sum(path.stat().st_size for path in paths))
                self.assertEqual(files._registration_copy_inflight_bytes, before)
                inflight.stop()
                self.assertEqual(len(copied), 3)  # re-hashed into fresh registration copies
                self.assertEqual(self.registered_cells(), 3 * (1 + (error is PermissionError)))
                # The failed moves' folders are gone; only the 3 new registration copies remain.
                self.assertEqual(len(self.staging_entries()), 3)
                for job in self.jobs():
                    self.assertTrue(Path(job["registration_copy"]).exists())
                kept = {Path(job["registration_copy"]).parent for job in self.jobs()}
                self.assertEqual({folder for folder in made if folder.exists()}, kept)
                self.assertEqual(len(made), 6)  # 3 failed moves, 3 registration copies
                for job in self.jobs():
                    cache.discard_registration_copy(job["registration_copy"])

    def test_an_evicted_or_expired_copy_is_rehashed(self):
        for case in ("evicted", "expired", "missing", "local"):
            with self.subTest(case=case):
                import_inspection.inspection_copies.discard_all()
                paths = _make_sources(self.sources_root / case, 4)
                _age(paths)
                request = _network_request(self, paths, case) if case != "local" else _request(paths, case)
                if case == "evicted":
                    import_inspection.inspection_copies.discard_all()
                elif case == "expired":
                    clock = time.monotonic() + import_inspection.INSPECTION_COPY_TTL_SECONDS + 1
                    patcher = patch.object(import_inspection.inspection_copies, "_clock", lambda: clock)
                    patcher.start()
                    self.addCleanup(patcher.stop)
                elif case == "missing":
                    import_inspection.inspection_copies._entries[next(iter(import_inspection.inspection_copies._entries))].path.unlink()
                _, hashed, copied = self.register_counting(request)
                expected = 1 if case == "missing" else 4
                if case == "expired":
                    patcher.stop()
                self.assertEqual(len(copied), expected)
                self.assertEqual(self.registered_cells(), 4 * (1 + ["evicted", "expired", "missing", "local"].index(case)))

    def test_the_trust_check_needs_the_same_size_and_mtime_and_a_settled_file(self):
        # The pre-commit stat guard would also catch most of these; this
        # checks P4's own conditions directly.
        path = _make_sources(self.sources_root, 1)[0]
        _age([path])
        current = path.stat()
        copy = cache.new_staging_dir(import_inspection.INSPECTION_COPY_PREFIX) / path.name
        shutil.copyfile(path, copy)
        prepared = {"source_path": path}

        def entry(copied_at_ns):
            return import_inspection.InspectionCopy(copy, "k", None, copied_at_ns, 0.0)

        expected = parsing.SourceFingerprint("0" * 64, current.st_size, current.st_mtime_ns)
        settled = current.st_mtime_ns + files.INSPECTION_COPY_SETTLED_NS
        self.assertTrue(files._inspection_copy_is_trusted(prepared, expected, entry(settled)))
        self.assertFalse(files._inspection_copy_is_trusted(prepared, expected, entry(settled - 1)))
        for changed in (
            parsing.SourceFingerprint(expected.hash, expected.size + 1, expected.mtime_ns),
            parsing.SourceFingerprint(expected.hash, expected.size, expected.mtime_ns + 1),
        ):
            self.assertFalse(files._inspection_copy_is_trusted(prepared, changed, entry(settled + 10)))
        copy.unlink()
        self.assertFalse(files._inspection_copy_is_trusted(prepared, expected, entry(settled)))

    def test_the_cache_build_parses_the_inspection_copy_without_opening_the_original(self):
        paths = _make_sources(self.sources_root, 1)
        _age(paths)
        request = _network_request(self, paths)
        self.register(request, network=True)
        job = self.jobs()[0]
        cache.reset_staging_statistics()
        with _SourceIO(paths[0]) as io_count:
            result = files._build_import_cache_worker(job)
        self.assertTrue(result["ok"], result)
        self.assertEqual(io_count.opens, 0)
        self.assertEqual(cache.staging_statistics(), {"registration_copy": 1})
        self.assertEqual(self.staging_entries(), [])


class InspectionCopyPoolTests(unittest.TestCase):
    """Spec 128.2 P4: the pool stays within 1 GiB and 15 minutes."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.cache_patch.start()
        self.now = 1000.0
        self.pool = import_inspection.InspectionCopyPool(max_bytes=100, ttl_seconds=60, clock=lambda: self.now)

    def tearDown(self):
        self.pool.discard_all()
        self.cache_patch.stop()
        self._tmp.cleanup()

    def copy(self, name: str, size: int) -> tuple[Path, parsing.SourceFingerprint]:
        folder = cache.new_staging_dir(import_inspection.INSPECTION_COPY_PREFIX)
        path = folder / name
        path.write_bytes(b"x" * size)
        return path, parsing.SourceFingerprint(f"{size:064d}", size, 1)

    def test_the_oldest_copies_are_evicted_to_stay_within_the_cap(self):
        kept = []
        for index in range(4):
            path, fingerprint = self.copy(f"{index}.ndax", 30)
            self.assertTrue(self.pool.add(f"//srv/share/{index}.ndax", fingerprint, path, 0))
            kept.append(path)
            self.now += 1
        self.assertEqual(len(self.pool), 3)
        self.assertEqual(self.pool.total_bytes(), 90)
        self.assertFalse(kept[0].exists())
        self.assertTrue(all(path.exists() for path in kept[1:]))
        too_big, fingerprint = self.copy("big.ndax", 101)
        self.assertFalse(self.pool.add("//srv/share/big.ndax", fingerprint, too_big, 0))

    def test_only_the_expired_copies_go_when_live_ones_follow(self):
        old, old_fingerprint = self.copy("old.ndax", 10)
        self.pool.add("//srv/share/old.ndax", old_fingerprint, old, 0)
        self.now += 30
        live, live_fingerprint = self.copy("live.ndax", 10)
        self.pool.add("//srv/share/live.ndax", live_fingerprint, live, 0)
        self.now += 31  # the first is 61 s old, the second 31 s
        self.assertEqual(self.pool.expire(), 1)
        self.assertFalse(old.exists())
        self.assertTrue(live.exists())
        self.assertEqual(len(self.pool), 1)
        self.now += 30
        self.assertEqual(self.pool.expire(), 1)
        self.assertEqual(len(self.pool), 0)

    def test_copies_expire_after_the_ttl(self):
        path, fingerprint = self.copy("a.ndax", 10)
        self.pool.add("//srv/share/a.ndax", fingerprint, path, 0)
        self.now += 59
        self.assertEqual(self.pool.expire(), 0)
        self.now += 2
        self.assertEqual(self.pool.expire(), 1)
        self.assertFalse(path.exists())
        self.assertIsNone(self.pool.take(["//srv/share/a.ndax"], fingerprint))

    def test_a_new_inspection_replaces_the_copy_and_another_identity_is_not_taken(self):
        first, fingerprint = self.copy("a.ndax", 10)
        self.pool.add("//srv/share/a.ndax", fingerprint, first, 0)
        second, fingerprint = self.copy("a.ndax", 10)
        self.pool.add("//SRV/share/A.ndax" if os.name == "nt" else "//srv/share/a.ndax", fingerprint, second, 0)
        self.assertFalse(first.exists())
        self.assertEqual(len(self.pool), 1)
        other = parsing.SourceFingerprint("f" * 64, 10, 1)
        self.assertIsNone(self.pool.take(["//srv/share/a.ndax"], other))
        self.assertFalse(second.exists())  # a copy of another identity is removed
        third, fingerprint = self.copy("a.ndax", 10)
        self.pool.add("//srv/share/a.ndax", fingerprint, third, 0)
        taken = self.pool.take([None, "//srv/share/a.ndax"], fingerprint)
        self.assertEqual(taken.path, third)
        self.assertTrue(third.exists())  # the taker owns it now
        self.assertEqual(len(self.pool), 0)

    def test_discard_all_empties_the_pool_and_removes_the_copies(self):
        paths = []
        for index in range(3):
            path, fingerprint = self.copy(f"{index}.ndax", 10)
            self.pool.add(f"//srv/share/{index}.ndax", fingerprint, path, 0)
            paths.append(path)
        self.assertEqual(self.pool.discard_all(), 3)
        self.assertEqual((len(self.pool), self.pool.total_bytes()), (0, 0))
        self.assertFalse(any(path.parent.exists() for path in paths))

    def test_the_sweep_removes_only_stale_inspection_folders(self):
        stale_inspection = cache.new_staging_dir(import_inspection.INSPECTION_COPY_PREFIX)
        fresh_inspection = cache.new_staging_dir(import_inspection.INSPECTION_COPY_PREFIX)
        build = cache.new_staging_dir()
        old = time.time() - import_inspection.INSPECTION_COPY_TTL_SECONDS - 5
        for folder in (stale_inspection, build):
            os.utime(folder, (old, old))
        self.assertFalse(build.name.startswith(import_inspection.INSPECTION_COPY_PREFIX))
        removed = import_inspection.sweep_inspection_copies()
        self.assertEqual(removed, 1)
        self.assertFalse(stale_inspection.exists())
        self.assertTrue(fresh_inspection.exists())
        self.assertTrue(build.exists())  # a build's folder keeps its one-hour rule


if __name__ == "__main__":
    unittest.main()
