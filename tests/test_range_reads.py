"""Spec 130 Part B: `.ndax` headers through the read-through reader.

Parity is against the pre-130 reader: the same walk over `zipfile.ZipFile`
opened by path through Python's buffered file.
"""
from __future__ import annotations

import io
import os
import random
import struct
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import parsing, range_reads
from backend.app.services.filesystem_cleanup import TemporaryDirectory

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden_analysis" / "sources"

_TEST_INFO = b"""<?xml version="1.0" encoding="UTF-8"?>
<root><config><TestInfo Barcode="B-7" Remark="cell  one"><Channel DevID="12" UnitID="3"/>
<Item>first</Item><Item>second</Item></TestInfo></config></root>"""
_STEP = b"""<?xml version="1.0" encoding="UTF-8"?>
<root><config><Head_Info><SCQ Value="1500"/><MultCap Value="3600"/></Head_Info>
<Step_Info Num="2"><Step1 Step_ID="1" Step_Type="7"/><Step2 Step_ID="2" Step_Type="1"/></Step_Info></config></root>"""
_NAMESPACED = b"""<?xml version="1.0" encoding="UTF-8"?>
<x:root xmlns:x="urn:x"><x:config><x:Item>1</x:Item></x:config></x:root>"""


class _CountingFileIO(io.FileIO):
    requests = 0

    def readinto(self, buffer):  # noqa: D401 - one OS read request
        type(self).requests += 1
        return super().readinto(buffer)

    def readall(self):
        type(self).requests += 1
        return super().readall()


class _BufferedSource:
    """The pre-130 file: zipfile's own buffered open by path."""

    def __init__(self, path):
        self._file = io.BufferedReader(_CountingFileIO(str(path), "rb"))

    def prefetch(self, ranges):
        return None

    def __getattr__(self, name):
        return getattr(self._file, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._file.close()


def reference_flat(path):
    """`_read_ndax_metadata_flat` exactly as before Spec 130."""
    with mock.patch.object(parsing.range_reads, "open_read_through", _BufferedSource), \
            mock.patch.object(parsing.range_reads, "zip_member_extents", lambda archive, names: []):
        return parsing._read_ndax_metadata_flat(path)


def reference_outcome(path):
    try:
        return "ok", reference_flat(path)
    except Exception as exc:  # noqa: BLE001 - comparing whatever was raised
        return type(exc), str(exc)


class _Spy:
    """Record every ReadThroughFile the reader opens."""

    def __init__(self):
        self.opened: list[range_reads.ReadThroughFile] = []
        self._real = range_reads.open_read_through

    def __call__(self, path, **options):
        source = self._real(path, **options)
        self.opened.append(source)
        return source


def read_new(path):
    spy = _Spy()
    with mock.patch.object(parsing.range_reads, "open_read_through", spy):
        try:
            outcome = "ok", parsing._read_ndax_metadata_flat(path)
        except Exception as exc:  # noqa: BLE001
            outcome = type(exc), str(exc)
    return outcome, spy.opened


def write_ndax(path: Path, members, *, comment=b"", force_zip64=False):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data, method in members:
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 2, 3, 4, 5))
            info.compress_type = method
            with archive.open(info, "w", force_zip64=force_zip64) as stream:
                stream.write(data)
        archive.comment = comment
    return path


def data_block(size, seed=0):
    return random.Random(seed).randbytes(size)


class ReadThroughFileTests(unittest.TestCase):
    def test_random_reads_match_the_file_and_memory_never_exceeds_its_size(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            payload = data_block(700_000, seed=3)
            path.write_bytes(payload)
            rng = random.Random(9)
            with range_reads.open_read_through(path, tail_bytes=1000, min_fetch_bytes=4096) as source:
                self.assertEqual(source.size, len(payload))
                for _ in range(400):
                    start = rng.randrange(0, len(payload) + 50)
                    count = rng.choice([0, 1, 7, 300, 5000, 90_000, -1])
                    source.seek(start)
                    expected = payload[start:] if count < 0 else payload[start:start + count]
                    self.assertEqual(source.read(count), expected)
                    self.assertEqual(source.tell(), start + len(expected))
                    self.assertLessEqual(source.held_bytes(), len(payload))
                self.assertLessEqual(source.bytes_fetched, len(payload) * 2)

    def test_tail_is_one_request_and_held_bytes_are_never_fetched_again(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            payload = data_block(400_000)
            path.write_bytes(payload)
            with range_reads.open_read_through(path) as source:
                self.assertEqual(source.requests, 1)
                self.assertEqual(source.bytes_fetched, range_reads.DEFAULT_TAIL_BYTES)
                source.seek(-100, os.SEEK_END)
                self.assertEqual(source.read(), payload[-100:])
                self.assertEqual(source.requests, 1)
                source.seek(0)
                self.assertEqual(source.read(10), payload[:10])
                self.assertEqual(source.requests, 2)  # one minimum-size miss
                self.assertEqual(source.read(1000), payload[10:1010])
                self.assertEqual(source.requests, 2)

    def test_prefetch_merges_close_ranges_into_one_request(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            payload = data_block(2_000_000)
            path.write_bytes(payload)
            with range_reads.open_read_through(path, tail_bytes=0) as source:
                source.prefetch([(100, 200), (5000, 9000), (60_000, 61_000), (1_500_000, 1_500_010)])
                self.assertEqual(source.requests, 2)
                for start, end in ((100, 200), (5000, 9000), (60_000, 61_000), (1_500_000, 1_500_010)):
                    source.seek(start)
                    self.assertEqual(source.read(end - start), payload[start:end])
                self.assertEqual(source.requests, 2)
                source.prefetch([(150, 8000)])  # already held
                self.assertEqual(source.requests, 2)

    def test_prefetch_over_the_budget_is_left_to_lazy_reads(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            path.write_bytes(b"\0" * (range_reads.PREFETCH_MAX_BYTES + 10))
            with range_reads.open_read_through(path, tail_bytes=0) as source:
                source.prefetch([(0, range_reads.PREFETCH_MAX_BYTES + 10)])
                self.assertEqual(source.requests, 0)

    def test_sequential_misses_grow_the_fetch(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            payload = data_block(4_000_000)
            path.write_bytes(payload)
            with range_reads.open_read_through(path, tail_bytes=0) as source:
                chunks = []
                while chunk := source.read(4096):
                    chunks.append(chunk)
                self.assertEqual(b"".join(chunks), payload)
                # 128 KiB, 256 KiB, 512 KiB, then 1 MiB steps: 6 requests.
                self.assertEqual(source.requests, 6)
                # Touching fetches are kept apart, not re-copied into one chunk
                # on every fetch, so a long sequential read stays linear.
                self.assertEqual(len(source._chunks), source.requests)
                source.seek(100_000)
                self.assertEqual(source.read(3_000_000), payload[100_000:3_100_000])

    def test_max_held_bytes_bounds_a_long_sequential_read_and_keeps_the_tail(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            payload = data_block(6_000_000, seed=5)
            path.write_bytes(payload)
            budget = 1 << 20
            with range_reads.open_read_through(path, max_held_bytes=budget) as source:
                tail_requests = source.requests
                chunks = []
                peak = 0
                while chunk := source.read(16_384):
                    chunks.append(chunk)
                    peak = max(peak, source.held_bytes())
                self.assertEqual(b"".join(chunks), payload)
                # The budget, the chunk being read, the next fetch and the tail.
                self.assertLessEqual(peak, budget + 2 * range_reads.MAX_SEQUENTIAL_FETCH_BYTES
                                     + range_reads.DEFAULT_TAIL_BYTES)
                requests = source.requests
                source.seek(len(payload) - 1000)
                self.assertEqual(source.read(), payload[-1000:])
                self.assertEqual(source.requests, requests)  # the tail was kept
                self.assertGreaterEqual(tail_requests, 1)

    def test_seek_and_close_follow_file_semantics(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tiny.bin"
            path.write_bytes(b"abc")
            source = range_reads.open_read_through(path)
            with self.assertRaises(OSError):
                source.seek(-22, os.SEEK_END)
            self.assertEqual(source.read(), b"abc")
            source.close()
            source.close()
            with self.assertRaises(ValueError):
                source.read(1)
            empty = Path(directory) / "empty.bin"
            empty.write_bytes(b"")
            with range_reads.open_read_through(empty) as source:
                self.assertEqual((source.size, source.requests, source.read()), (0, 0, b""))

    def test_missing_file_raises_the_same_error_as_a_plain_open(self):
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.ndax"
            with self.assertRaises(FileNotFoundError) as plain:
                zipfile.ZipFile(str(missing))
            with self.assertRaises(FileNotFoundError) as ours:
                range_reads.open_read_through(missing)
            self.assertEqual(str(ours.exception), str(plain.exception))

    def test_handle_is_closed_when_the_tail_read_fails(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blob.bin"
            path.write_bytes(b"x" * 1000)
            raw_handles = []
            real_lean = range_reads.LeanSourceFile

            def tracking_open(*args, **kwargs):
                # Spec 132.1: the raw handle is a LeanSourceFile, not open().
                handle = real_lean(*args, **kwargs)
                raw_handles.append(handle)
                return handle

            with mock.patch.object(range_reads, "LeanSourceFile", tracking_open), \
                    mock.patch.object(range_reads.ReadThroughFile, "_fetch", side_effect=OSError(5, "gone")):
                with self.assertRaises(OSError):
                    range_reads.open_read_through(path)
            self.assertEqual(len(raw_handles), 1)
            self.assertTrue(raw_handles[0].closed)


class NdaxHeaderParityTests(unittest.TestCase):
    def assert_parity(self, path, *, max_requests=3):
        expected = reference_outcome(path)
        actual, opened = read_new(path)
        self.assertEqual(actual, expected)
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].closed)
        self.assertLessEqual(opened[0].requests, max_requests)
        return actual, opened[0]

    def test_golden_ndax_fixtures_give_identical_flat_maps_in_two_requests(self):
        fixtures = sorted(GOLDEN.glob("*.ndax"))
        self.assertGreaterEqual(len(fixtures), 4)
        for path in fixtures:
            with self.subTest(path.name):
                outcome, source = self.assert_parity(path, max_requests=2)
                self.assertEqual(outcome[0], "ok")
                self.assertGreater(len(outcome[1]), 100)
                self.assertEqual(source.requests, 2)

    def test_golden_full_header_metadata_is_unchanged(self):
        for path in sorted(GOLDEN.glob("*.ndax")):
            with self.subTest(path.name):
                with mock.patch.object(parsing.range_reads, "open_read_through", _BufferedSource), \
                        mock.patch.object(parsing.range_reads, "zip_member_extents", lambda a, n: []):
                    before = parsing.read_header_metadata(path)
                self.assertEqual(parsing.read_header_metadata(path), before)

    def test_pre_130_reader_used_more_requests(self):
        _CountingFileIO.requests = 0
        reference_flat(GOLDEN / "dcir_source.ndax")
        self.assertEqual(_CountingFileIO.requests, 4)

    def test_synthetic_layouts_match_the_reference(self):
        big = data_block(600_000, seed=1)
        layouts = {
            "xml_first_deflated": [("Step.xml", _STEP, zipfile.ZIP_DEFLATED),
                                   ("TestInfo.xml", _TEST_INFO, zipfile.ZIP_DEFLATED),
                                   ("data.ndc", big, zipfile.ZIP_DEFLATED)],
            "xml_after_data_stored": [("data.ndc", big, zipfile.ZIP_STORED),
                                      ("Step.xml", _STEP, zipfile.ZIP_STORED),
                                      ("TestInfo.xml", _TEST_INFO, zipfile.ZIP_STORED)],
            "xml_both_sides": [("Step.xml", _STEP, zipfile.ZIP_DEFLATED),
                               ("data.ndc", big, zipfile.ZIP_STORED),
                               ("TestInfo.xml", _TEST_INFO, zipfile.ZIP_STORED),
                               ("data_log.ndc", big[:200_000], zipfile.ZIP_DEFLATED)],
        }
        with TemporaryDirectory() as directory:
            for name, members in layouts.items():
                for comment in (b"", b"c" * 65_000):
                    for zip64 in (False, True):
                        with self.subTest(name, comment=len(comment), zip64=zip64):
                            path = write_ndax(Path(directory) / f"{name}-{len(comment)}-{zip64}.ndax",
                                              members, comment=comment, force_zip64=zip64)
                            outcome, _source = self.assert_parity(path)
                            self.assertEqual(outcome[0], "ok")
                            self.assertEqual(outcome[1]["TestInfo.TestInfo.Barcode"], "B-7")
                            self.assertEqual(outcome[1]["TestInfo.TestInfo.Item.1"], "second")

    def test_namespaced_xml_still_falls_back_to_newarenda_and_closes(self):
        with TemporaryDirectory() as directory:
            path = write_ndax(Path(directory) / "ns.ndax", [("Step.xml", _NAMESPACED, zipfile.ZIP_DEFLATED),
                                                            ("data.ndc", b"\0" * 100, zipfile.ZIP_STORED)])
            outcome, opened = read_new(path)
            self.assertEqual(outcome[0], parsing._NdaxXmlFallback)
            self.assertTrue(opened[0].closed)
            spy = _Spy()
            with mock.patch.object(parsing.range_reads, "open_read_through", spy), \
                    mock.patch.object(parsing.NewareNDA, "read_metadata", return_value={"a": {"b": "1"}}) as fallback:
                self.assertEqual(parsing._read_neware_binary_header_flat(path), {"a.b": "1"})
            fallback.assert_called_once_with(str(path))
            self.assertTrue(spy.opened[0].closed)

    def test_corrupt_and_truncated_archives_raise_what_they_raised_before(self):
        with TemporaryDirectory() as directory:
            good = write_ndax(Path(directory) / "good.ndax",
                              [("Step.xml", _STEP, zipfile.ZIP_DEFLATED),
                               ("TestInfo.xml", _TEST_INFO, zipfile.ZIP_DEFLATED),
                               ("data.ndc", data_block(300_000), zipfile.ZIP_DEFLATED)]).read_bytes()
            cases = {
                "garbage": b"not a neware file" * 64,
                "empty": b"",
                "tiny": b"PK",
                "truncated_tail": good[:-10],
                "truncated_half": good[: len(good) // 2],
                "bad_member_crc": _flip_member_byte(good, "TestInfo.xml"),
                "bad_local_magic": _break_local_header(good, "Step.xml"),
                "missing_config": None,
                # A ZIP64 header offset past what a file offset can hold, then
                # one that fits but lies past the end of the file.
                "zip64_offset_overflow_first": _zip64_header_offset(good, 2**63 + 5, member=0),
                "zip64_offset_overflow_second": _zip64_header_offset(good, 2**64 - 2, member=1),
                "zip64_offset_past_end": _zip64_header_offset(good, 2**62, member=0),
                # Fits an offset, but a buffered read there cannot: the OS refuses it.
                "zip64_offset_just_under_limit": _zip64_header_offset(good, 2**63 - 1, member=0),
                "zip64_offset_a_page_under_limit": _zip64_header_offset(good, 2**63 - 4096, member=1),
            }
            for name, data in cases.items():
                with self.subTest(name):
                    path = Path(directory) / f"{name}.ndax"
                    if data is None:
                        write_ndax(path, [("Step.xml", b"<root><other/></root>", zipfile.ZIP_DEFLATED)])
                    else:
                        path.write_bytes(data)
                    expected = reference_outcome(path)
                    self.assertNotEqual(expected[0], "ok")
                    actual, opened = read_new(path)
                    self.assertEqual(actual, expected)
                    self.assertTrue(all(source.closed for source in opened))

    def test_missing_file_error_is_unchanged(self):
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.ndax"
            self.assertEqual(read_new(missing)[0], reference_outcome(missing))
            self.assertEqual(reference_outcome(missing)[0], FileNotFoundError)


def _member_info(data: bytes, name: str) -> zipfile.ZipInfo:
    return zipfile.ZipFile(io.BytesIO(data)).getinfo(name)


def _flip_member_byte(data: bytes, name: str) -> bytes:
    info = _member_info(data, name)
    name_length, extra_length = struct.unpack_from("<HH", data, info.header_offset + 26)
    offset = info.header_offset + 30 + name_length + extra_length + info.compress_size // 2
    mutable = bytearray(data)
    mutable[offset] ^= 0xFF
    return bytes(mutable)


def _break_local_header(data: bytes, name: str) -> bytes:
    info = _member_info(data, name)
    mutable = bytearray(data)
    mutable[info.header_offset] = 0
    return bytes(mutable)


def _zip64_header_offset(data: bytes, offset: int, *, member: int) -> bytes:
    """Give one central-directory entry a ZIP64 local-header offset."""
    end = data.rfind(b"PK")
    signature, disk, cd_disk, disk_entries, entries, cd_size, cd_offset, _ = struct.unpack(
        "<4s4H2LH", data[end:end + 22])
    directory = data[cd_offset:cd_offset + cd_size]
    rebuilt = bytearray()
    position = index = 0
    while position < len(directory):
        header = bytearray(directory[position:position + 46])
        name_length, extra_length, comment_length = struct.unpack_from("<3H", header, 28)
        rest = directory[position + 46:position + 46 + name_length + extra_length + comment_length]
        name, extra, comment = (rest[:name_length], rest[name_length:name_length + extra_length],
                                rest[name_length + extra_length:])
        if index == member:
            struct.pack_into("<L", header, 42, 0xFFFFFFFF)
            extra += struct.pack("<HHQ", 1, 8, offset)
            struct.pack_into("<H", header, 30, len(extra))
        rebuilt += header + name + extra + comment
        position += 46 + name_length + extra_length + comment_length
        index += 1
    record = struct.pack("<4s4H2LH", signature, disk, cd_disk, disk_entries, entries, len(rebuilt), cd_offset, 0)
    return data[:cd_offset] + bytes(rebuilt) + record


if __name__ == "__main__":
    unittest.main()
