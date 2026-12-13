"""Spec 132.1: lean source reads, one network request fewer per open.

The lean reader must read the same bytes, report the same identity a path
``stat`` reports, and fail the way ``open()`` fails, while never building an
``io.FileIO`` (whose open queries the handle: a round trip on a share).
"""
from __future__ import annotations

import builtins
import hashlib
import io
import os
import random
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import cache, fast_neware, import_inspection, lean_reads, network_paths, parsing  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden_analysis" / "sources"


class _NoFileIO:
    """Fails the test if anything builds an ``io.FileIO`` for ``path``."""

    def __init__(self, test: unittest.TestCase, path: Path):
        self.test = test
        self.key = os.path.normcase(os.path.abspath(path))
        self.os_opens = 0
        self.stats = 0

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
        real_open, real_os_open, real_stat = builtins.open, os.open, os.stat

        def guarded_open(file, *args, **kwargs):
            if self._matches(file):
                self.test.fail("the source was opened with open(), which queries the handle")
            return real_open(file, *args, **kwargs)

        def counting_os_open(file, *args, **kwargs):
            if self._matches(file):
                self.os_opens += 1
            return real_os_open(file, *args, **kwargs)

        def counting_stat(path, *args, **kwargs):
            if self._matches(path):
                self.stats += 1
            return real_stat(path, *args, **kwargs)

        self._patches = [
            mock.patch.object(builtins, "open", guarded_open),
            mock.patch.object(io, "open", guarded_open),
            mock.patch.object(os, "open", counting_os_open),
            mock.patch.object(os, "stat", counting_stat),
        ]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *_exc):
        for item in reversed(self._patches):
            item.stop()
        return False


class LeanSourceFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_handle_identity_equals_a_path_stat(self):
        rng = random.Random(132)
        for index, size in enumerate((0, 1, 4095, 1 << 20, (1 << 20) + 17)):
            with self.subTest(size=size):
                path = self.root / f"source-{index}.bin"
                path.write_bytes(rng.randbytes(size))
                # A sub-second write time: the conversion must keep every 100 ns tick.
                mtime_ns = 1_733_700_000_123_456_700 + index * 1_000_000_100
                os.utime(path, ns=(mtime_ns, mtime_ns))
                expected = os.stat(path)
                with lean_reads.LeanSourceFile(path) as reader:
                    identity = reader.identity()
                self.assertEqual((identity.st_size, identity.st_mtime_ns), (expected.st_size, expected.st_mtime_ns))
                self.assertTrue(identity.is_regular)

    def test_reads_the_same_bytes_as_open(self):
        path = self.root / "data.bin"
        payload = random.Random(7).randbytes(300_001)
        path.write_bytes(payload)
        with lean_reads.LeanSourceFile(path) as reader:
            self.assertEqual(reader.readall(), payload)
            self.assertEqual(reader.seek(10), 10)
            self.assertEqual(reader.read(5), payload[10:15])
            self.assertEqual(reader.tell(), 15)
            self.assertEqual(reader.seek(-3, os.SEEK_END), len(payload) - 3)
            self.assertEqual(reader.read(), payload[-3:])
            self.assertEqual(reader.read(10), b"")
        with lean_reads.open_source_buffered(path) as buffered:
            self.assertEqual(buffered.read(), payload)
            self.assertEqual(buffered.name, str(path))

    def test_errors_match_an_unbuffered_open(self):
        path = self.root / "data.bin"
        path.write_bytes(b"abc")
        with open(path, "rb", buffering=0) as plain, lean_reads.LeanSourceFile(path) as lean:
            for reader in (plain, lean):
                with self.assertRaises(OSError) as negative:
                    reader.seek(-1)
                self.assertEqual(negative.exception.errno, 22)
                with self.assertRaises(OverflowError):
                    reader.seek(1 << 64)
        missing = self.root / "missing.bin"
        with self.assertRaises(FileNotFoundError) as plain_missing:
            open(missing, "rb", buffering=0)
        with self.assertRaises(FileNotFoundError) as lean_missing:
            lean_reads.LeanSourceFile(missing)
        self.assertEqual(str(lean_missing.exception), str(plain_missing.exception))
        with self.assertRaises(OSError):
            lean_reads.LeanSourceFile(self.root)
        closed = lean_reads.LeanSourceFile(path)
        closed.close()
        closed.close()  # closing twice is harmless, as for a file
        with self.assertRaises(ValueError):
            closed.read(1)

    def test_a_zip_over_the_lean_reader_reads_the_same_archive(self):
        for source in sorted(GOLDEN.glob("*.ndax")):
            with self.subTest(source=source.name):
                with zipfile.ZipFile(source) as plain:
                    expected = {info.filename: plain.read(info) for info in plain.infolist()}
                with lean_reads.open_source_buffered(source) as handle, zipfile.ZipFile(handle) as lean:
                    actual = {info.filename: lean.read(info) for info in lean.infolist()}
                self.assertEqual(actual, expected)


class StagingCopyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.source = self.root / "share" / "source.ndax"
        self.source.parent.mkdir()
        shutil.copyfile(next(iter(sorted(GOLDEN.glob("*.ndax")))), self.source)
        self.staging = self.root / "staging"
        self.staging.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_copy_makes_one_lean_open_and_one_stat_and_matches_the_fingerprint(self):
        target = self.staging / "copy.ndax"
        with _NoFileIO(self, self.source) as counts:
            fingerprint = cache.copy_source_to_staging(self.source, target)
        self.assertEqual((counts.os_opens, counts.stats), (1, 1))
        self.assertEqual(target.read_bytes(), self.source.read_bytes())
        self.assertEqual(fingerprint, parsing.capture_source_fingerprint(self.source))
        self.assertEqual(fingerprint.hash, hashlib.sha256(self.source.read_bytes()).hexdigest())

    def test_refusals_match_the_previous_messages(self):
        with self.assertRaisesRegex(cache.SourceChangedDuringBuild, "missing or unreadable"):
            cache.copy_source_to_staging(self.root / "absent.ndax", self.staging / "a")
        with self.assertRaisesRegex(cache.SourceChangedDuringBuild, "not a regular file"):
            cache.copy_source_to_staging(self.source.parent, self.staging / "b")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_over_the_cap_or_without_room_nothing_is_read(self):
        size = self.source.stat().st_size
        asked = []

        def no_room(requested: int) -> bool:
            asked.append(requested)
            return False

        with mock.patch.object(lean_reads.LeanSourceFile, "readinto", side_effect=AssertionError("read")):
            self.assertIsNone(cache.copy_source_to_staging(self.source, self.staging / "a", max_bytes=size - 1))
            self.assertIsNone(cache.copy_source_to_staging(self.source, self.staging / "b", reserve_room=no_room))
        self.assertEqual(asked, [size])
        self.assertEqual(list(self.staging.iterdir()), [])


class InspectionRoomTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cache_patch = mock.patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.cache_patch.start()
        self.source = self.root / "share" / "source.ndax"
        self.source.parent.mkdir()
        shutil.copyfile(next(iter(sorted(GOLDEN.glob("*.ndax")))), self.source)
        import_inspection._header_cache.clear()

    def tearDown(self):
        self.cache_patch.stop()
        import_inspection._header_cache.clear()
        self._tmp.cleanup()

    def test_each_copy_reserves_its_own_size_and_releases_it(self):
        reserved = []
        real_reserve = import_inspection._reserve_staging_room

        def watching(size, held):
            reserved.append((size, import_inspection._staging_room_reserved))
            return real_reserve(size, held)

        with network_paths.treat_as_network(self.source.parent), \
                mock.patch.object(import_inspection, "_reserve_staging_room", watching):
            import_inspection.inspect_file(str(self.source))
        self.assertEqual(reserved, [(self.source.stat().st_size, 0)])
        self.assertEqual(import_inspection._staging_room_reserved, 0)

    def test_without_room_the_source_is_read_directly_with_the_same_result(self):
        direct = import_inspection.inspect_file(str(self.source))
        import_inspection._header_cache.clear()
        full = shutil._ntuple_diskusage(10**12, 10**12, 1024)
        with network_paths.treat_as_network(self.source.parent), \
                mock.patch.object(shutil, "disk_usage", return_value=full), \
                mock.patch.object(parsing, "read_header_metadata", wraps=parsing.read_header_metadata) as header:
            networked = import_inspection.inspect_file(str(self.source))
        self.assertEqual(Path(header.call_args.args[0]), self.source)
        self.assertEqual((networked.hash, networked.size, networked.mtime_ns, networked.metadata),
                         (direct.hash, direct.size, direct.mtime_ns, direct.metadata))
        self.assertEqual(import_inspection._staging_room_reserved, 0)


class PreviewOpenTests(unittest.TestCase):
    def test_ready_preview_does_not_wait_for_the_warmup_lock(self):
        from backend.app.routers import files

        with mock.patch.object(files, "_quick_preview_ready") as ready, \
                mock.patch.object(files, "_quick_preview_warm_lock") as lock:
            ready.is_set.return_value = True
            files.warm_quick_preview_dependencies()
            ready.is_set.assert_called_once_with()
            lock.__enter__.assert_not_called()

    def test_the_quick_preview_opens_each_source_once(self):
        for source in sorted(GOLDEN.glob("*.ndax")):
            with self.subTest(source=source.name), TemporaryDirectory() as directory:
                path = Path(directory) / source.name
                shutil.copyfile(source, path)
                expected = fast_neware.read_recent_ndax_raw_for_preview(source)
                with _NoFileIO(self, path) as counts:
                    actual = fast_neware.read_recent_ndax_raw_for_preview(path)
                self.assertEqual(counts.os_opens, 1)  # was two open() calls before Spec 132.1
                if expected is None:
                    self.assertIsNone(actual)
                    continue
                self.assertEqual(actual.cycle_count, expected.cycle_count)
                self.assertTrue(actual.raw.equals(expected.raw))

    def test_the_split_layout_preview_also_opens_the_source_once(self):
        from tests.test_fast_neware import _write_split_v11_ndax

        with TemporaryDirectory() as directory:
            path = Path(directory) / "split-v11.ndax"
            _write_split_v11_ndax(path)
            self.assertIsNone(fast_neware._read_simple_ndax_records(path, max_member_bytes=1 << 30))
            with _NoFileIO(self, path) as counts:
                selected = fast_neware.read_recent_ndax_raw_for_preview(path, recent_cycle_count=1)
            self.assertIsNotNone(selected)
            self.assertEqual(counts.os_opens, 1)  # was two before the review fix


if __name__ == "__main__":
    unittest.main()
