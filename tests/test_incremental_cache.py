"""Spec 132.4: an incremental build of a grown Neware source equals a full rebuild, byte for byte.

A "grown" file is made from a golden ``.ndax`` by keeping only its first
records (later record slots zeroed, later pages dropped), so the earlier
records are the same bytes in every version, as when a running test's file
grows. Each version is built in one cache folder after the previous one
(incremental), and from scratch in another; every cache file must match.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from app.services import cache, cache_maintenance, incremental_build, network_paths, parsing  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
PAGE, PAGE_LO, PAGE_HI, REC = 4096, 125, 4096 - 56, 87
SLOTS = (PAGE_HI - PAGE_LO) // REC


def _distinct_golden() -> list[Path]:
    seen, out = set(), []
    for path in sorted(GOLDEN.glob("*.ndax")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest not in seen:
            seen.add(digest)
            out.append(path)
    return out


def _members(path: Path) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(path) as archive:
        return [(info.filename, archive.read(info.filename)) for info in archive.infolist()]


def _slots(member: bytes) -> np.ndarray:
    pages = (len(member) - PAGE) // PAGE
    view = np.frombuffer(member, dtype=np.uint8, count=pages * PAGE, offset=PAGE)
    return view.reshape(pages, PAGE)[:, PAGE_LO:PAGE_HI].reshape(-1, REC)


def _record_count(member: bytes) -> int:
    return int(np.count_nonzero(_slots(member)[:, 7] == 0x55))


def _truncated(member: bytes, keep: int, *, edit: int | None = None) -> bytes:
    """The member after ``keep`` records; ``edit`` changes one earlier record's voltage."""
    pages = -(-keep // SLOTS)
    data = np.frombuffer(member, dtype=np.uint8, count=PAGE * (pages + 1)).copy()
    body = data[PAGE:].reshape(pages, PAGE)
    slots = body[:, PAGE_LO:PAGE_HI].reshape(-1, REC)
    assert (slots[:keep, 7] == 0x55).all()
    slots[keep:] = 0
    if edit is not None:
        slots[edit, 31] ^= 1  # lowest voltage byte
    body[:, PAGE_LO:PAGE_HI] = slots.reshape(pages, -1)
    return data.tobytes()


def _write(target: Path, members, data: bytes, label: str) -> Path:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.comment = label.encode("ascii")
        for name, payload in members:
            archive.writestr(name, data if name == "data.ndc" else payload)
    return target


class _Corpus:
    """Versions of one golden source, written as one growing file."""

    def __init__(self, source: Path, folder: Path):
        self.members = _members(source)
        self.member = dict(self.members)["data.ndc"]
        self.count = _record_count(self.member)
        self.folder = folder
        self.serial = 0

    def version(self, keep: int, *, edit: int | None = None) -> Path:
        self.serial += 1
        target = self.folder / f"v{self.serial:03d}.ndax"
        return _write(target, self.members, _truncated(self.member, keep, edit=edit), f"v{self.serial}")


def _cycle_starts(path: Path) -> np.ndarray:
    cycles = parsing.parse_timeseries(path)["cycle"].to_numpy()
    return np.flatnonzero(np.r_[True, cycles[1:] != cycles[:-1]])


class IncrementalCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.live_cache = self.root / "cache-incremental"
        self.fresh_cache = self.root / "cache-full"
        self.live_cache.mkdir()
        self.fresh_cache.mkdir()
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.live_cache)
        self.cache_patch.start()
        self.sources = self.root / "share"
        self.sources.mkdir()
        incremental_build.reset_statistics()

    def tearDown(self) -> None:
        self.cache_patch.stop()
        incremental_build.reset_statistics()
        self.temp.cleanup()

    # ------------------------------------------------------------------ helpers

    def _grow(self, version: Path, live: Path, **build) -> str:
        """Replace the live file with ``version`` and build its cache, as an update does."""
        shutil.copyfile(version, live)
        file_hash = parsing.compute_hash(live)
        cache.build(file_hash, live, **build)
        return file_hash

    def _fresh(self, version: Path, file_hash: str) -> None:
        other = self.root / "fresh-source" / version.name
        other.parent.mkdir(exist_ok=True)
        shutil.copyfile(version, other)
        # A fresh build of a path never built before; its outcome is not counted.
        with patch.object(cache, "CACHE_DIR", self.fresh_cache), \
                patch.object(incremental_build, "_count", lambda outcome: None):
            cache.build(file_hash, other)
        self.assertFalse(incremental_build.pointer_path(other).with_name("x").exists())

    def assertSameCache(self, file_hash: str) -> None:
        live = self.live_cache / file_hash[:2] / file_hash
        fresh = self.fresh_cache / file_hash[:2] / file_hash
        live_names = sorted(path.name for path in live.iterdir())
        self.assertEqual(live_names, sorted(path.name for path in fresh.iterdir()))
        self.assertTrue(any(name.startswith("time_capacity_derived__") for name in live_names))
        for name in live_names:
            self.assertEqual((live / name).read_bytes(), (fresh / name).read_bytes(), name)

    def _counts(self) -> dict[str, int]:
        return incremental_build.statistics()

    # ------------------------------------------------------------------ parity

    def _chain_points(self, corpus: _Corpus, starts: np.ndarray) -> list[int]:
        """Growth points: a joint inside a page, a new cycle right after the old end,
        one more record, growth inside the last cycle only, and a joint on a page boundary."""
        n = corpus.count
        inner = [int(s) for s in starts if 0 < s < n]
        boundary = next((s for s in inner if s % SLOTS == 0 and s > n * 0.5 and s < n * 0.9), None)
        mid_cycle = inner[len(inner) // 3] + 7
        cycle_edge = inner[len(inner) // 2]  # the old file ends right before a cycle starts
        points = [mid_cycle, cycle_edge, cycle_edge + 1]
        last_start = inner[len(inner) * 2 // 3]
        points += [last_start + 3, last_start + 40]  # the same last cycle, grown inside it
        if boundary is not None:
            points.append(boundary + 5)
        points.append(n)
        return sorted(set(points))

    def _check_chain(self, source: Path, *, record_reads: bool) -> dict[str, int]:
        corpus = _Corpus(source, self.sources / f"{source.stem}-{record_reads}")
        corpus.folder.mkdir()
        full = corpus.version(corpus.count)
        points = self._chain_points(corpus, _cycle_starts(full))
        live = corpus.folder / "running-test.ndax"
        with patch.object(incremental_build, "RECORD_READS_ENABLED", record_reads):
            for keep in points:
                version = corpus.version(keep)
                file_hash = self._grow(version, live)
                self._fresh(version, file_hash)
                self.assertSameCache(file_hash)
                self.assertEqual(parsing.read_header_metadata(live), parsing.read_header_metadata(version))
        return self._counts()

    def test_every_golden_source_grows_byte_identical_with_record_reads(self) -> None:
        for source in _distinct_golden():
            with self.subTest(source=source.stem):
                incremental_build.reset_statistics()
                counts = self._check_chain(source, record_reads=True)
                self.assertEqual(counts.get("full:no_previous"), 1, counts)
                self.assertEqual(counts.get("incremental:A:no_record_digest"), 1, counts)
                self.assertGreaterEqual(counts.get("incremental:B", 0), 3, counts)
                self.assertNotIn("part:cycles:full", counts)
                self.assertNotIn("part:time_capacity:full", counts)

    def test_every_golden_source_grows_byte_identical_parsing_everything(self) -> None:
        for source in _distinct_golden():
            with self.subTest(source=source.stem):
                incremental_build.reset_statistics()
                counts = self._check_chain(source, record_reads=False)
                self.assertNotIn("incremental:B", counts)
                self.assertGreaterEqual(counts.get("incremental:A:record_reads_off", 0), 4, counts)
                self.assertNotIn("part:cycles:full", counts)
                self.assertNotIn("part:time_capacity:full", counts)

    def test_staged_network_build_grows_incrementally(self) -> None:
        corpus = _Corpus(_distinct_golden()[0], self.sources / "network")
        corpus.folder.mkdir()
        live = corpus.folder / "running-test.ndax"
        with network_paths.treat_as_network(corpus.folder):
            for keep in (corpus.count // 3, corpus.count // 2, corpus.count):
                version = corpus.version(keep)
                shutil.copyfile(version, live)
                fingerprint = parsing.capture_source_fingerprint(live)
                cache.build(fingerprint.hash, live, expected_fingerprint=fingerprint, network_source=True)
                self._fresh(version, fingerprint.hash)
                self.assertSameCache(fingerprint.hash)
        self.assertGreaterEqual(cache.staging_statistics().get("staged", 0), 3)
        counts = self._counts()
        self.assertEqual(counts.get("incremental:A:no_record_digest"), 1, counts)
        self.assertEqual(counts.get("incremental:B"), 1, counts)

    # ------------------------------------------------------------------ fall-backs

    def _small(self) -> tuple[_Corpus, Path]:
        corpus = _Corpus(_distinct_golden()[0], self.sources / "small")
        corpus.folder.mkdir()
        return corpus, corpus.folder / "running-test.ndax"

    def _two_growths(self, corpus: _Corpus, live: Path) -> None:
        self._grow(corpus.version(corpus.count // 3), live)
        self._grow(corpus.version(corpus.count // 2), live)  # A, records digest kept

    def _last_then_compare(self, version: Path, live: Path, **build) -> dict[str, int]:
        incremental_build.reset_statistics()
        file_hash = self._grow(version, live, **build)
        self._fresh(version, file_hash)
        self.assertSameCache(file_hash)
        return self._counts()

    def test_changed_earlier_record_falls_back_to_full_build(self) -> None:
        corpus, live = self._small()
        self._two_growths(corpus, live)
        counts = self._last_then_compare(corpus.version(corpus.count, edit=10), live)
        self.assertEqual(counts, {"full:earlier_rows_differ": 1})

    def test_changed_record_past_the_first_row_group_falls_back(self) -> None:
        # Record 5000 lies after the first Parquet row group (4096 rows), which is
        # all the cheap first check reads, and before the joint: only the row
        # comparison of A can see it, with or without record reads.
        for reads in (True, False):
            with self.subTest(record_reads=reads), \
                    patch.object(incremental_build, "RECORD_READS_ENABLED", reads):
                corpus, live = self._small()
                self._two_growths(corpus, live)
                counts = self._last_then_compare(corpus.version(corpus.count, edit=5000), live)
                self.assertEqual(counts, {"full:earlier_rows_differ": 1})
                shutil.rmtree(corpus.folder)
                shutil.rmtree(self.live_cache / incremental_build.POINTER_DIR_NAME)

    def test_record_reads_check_the_overlap_with_the_previous_cache(self) -> None:
        # Rows from the joint to the old end are decoded again and must equal the
        # previous cache; a difference there falls back to A.
        corpus, live = self._small()
        self._two_growths(corpus, live)
        decode = incremental_build._decode_from

        def perturbed(member, joint, previous_raw):
            tail = decode(member, joint, previous_raw)
            tail.loc[0, "voltage_v"] += 1.0
            return tail

        with patch.object(incremental_build, "_decode_from", perturbed):
            counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts.get("incremental:A:joint_rows_differ"), 1, counts)

    def test_digest_is_not_kept_when_the_file_changes_after_its_parse(self) -> None:
        # Review finding 1: after an A build the digest needs a second read. A
        # file rewritten between the last guard and that read must not leave a
        # digest of the new bytes beside the cache of the old ones.
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        edited = corpus.version(corpus.count // 2, edit=5000)
        shutil.copyfile(corpus.version(corpus.count // 2), live)
        file_hash = parsing.compute_hash(live)
        record_view = incremental_build._record_view

        def rewritten_first(read_path):
            shutil.copyfile(edited, live)
            stamp = live.stat().st_mtime + 5
            os.utime(live, (stamp, stamp))
            return record_view(read_path)

        with patch.object(incremental_build, "_record_view", rewritten_first), \
                self.assertRaises(cache.SourceChangedDuringBuild):
            cache.build(file_hash, live)
        value = json.loads(incremental_build.pointer_path(live).read_text(encoding="utf-8"))
        self.assertEqual(value["file_hash"], file_hash)
        self.assertIsNone(value["record_digest"])
        counts = self._last_then_compare(corpus.version(corpus.count, edit=5000), live)
        self.assertEqual(counts, {"full:earlier_rows_differ": 1})

    def test_digest_needs_the_parsed_record_indexes(self) -> None:
        corpus, live = self._small()
        version = corpus.version(corpus.count // 2)
        raw = parsing.parse_timeseries(version)
        digest = incremental_build._digest_of_parsed
        self.assertIsNotNone(digest(version, raw, source_path=version, expected_fingerprint=None, staged=True))
        self.assertIsNone(digest(version, raw.iloc[:-1], source_path=version, expected_fingerprint=None, staged=True))
        shifted = raw.assign(record_index=raw["record_index"] + 1)
        self.assertIsNone(digest(version, shifted, source_path=version, expected_fingerprint=None, staged=True))
        # A direct read without the build's fingerprint keeps no digest.
        self.assertIsNone(digest(version, raw, source_path=version, expected_fingerprint=None, staged=False))

    def test_changed_record_near_the_end_uses_parse_but_not_record_reads(self) -> None:
        # A change after the joint is recomputed anyway; B refuses it, A proves the rest.
        corpus, live = self._small()
        self._two_growths(corpus, live)
        counts = self._last_then_compare(corpus.version(corpus.count, edit=corpus.count // 2 - 1), live)
        self.assertEqual(counts.get("incremental:A:earlier_records_changed"), 1, counts)

    def test_unrelated_file_at_the_same_path_does_not_read_the_previous_cache(self) -> None:
        corpus, live = self._small()
        self._two_growths(corpus, live)
        other = _Corpus(_distinct_golden()[1], self.sources / "other")
        other.folder.mkdir()
        with patch.object(incremental_build.Previous, "load", autospec=True,
                          side_effect=AssertionError("loaded")) as load:
            counts = self._last_then_compare(other.version(other.count), live)
        self.assertEqual(counts, {"full:earlier_rows_differ": 1})
        load.assert_not_called()

    def test_shrunk_file_never_uses_record_reads(self) -> None:
        corpus, live = self._small()
        self._two_growths(corpus, live)
        counts = self._last_then_compare(corpus.version(corpus.count // 2 - 30), live)
        self.assertNotIn("incremental:B", counts)

    def test_other_parser_identity_or_versions_fall_back(self) -> None:
        corpus, live = self._small()
        self._two_growths(corpus, live)
        pointer = incremental_build.pointer_path(live)
        value = json.loads(pointer.read_text(encoding="utf-8"))
        pointer.write_text(json.dumps({**value, "parser_identity": "nb:older:r1"}), encoding="utf-8")
        counts = self._last_then_compare(corpus.version(corpus.count * 2 // 3), live)
        self.assertEqual(counts, {"full:parser_identity_changed": 1})
        value = json.loads(pointer.read_text(encoding="utf-8"))
        pointer.write_text(json.dumps({**value, "versions": {**value["versions"], "calc_version": "0"}}),
                           encoding="utf-8")
        counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts, {"full:versions_changed": 1})

    def test_missing_previous_cache_falls_back(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        previous = json.loads(incremental_build.pointer_path(live).read_text(encoding="utf-8"))["file_hash"]
        cache.remove_hash_cache(previous)
        counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts, {"full:previous_cache_missing": 1})

    def test_missing_previous_time_capacity_data_is_computed_in_full(self) -> None:
        corpus, live = self._small()
        old = self._grow(corpus.version(corpus.count // 3), live)
        identity = parsing.parser_identity(live)
        cache.time_capacity_derived_path(old, identity).unlink()
        counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts.get("part:time_capacity:full"), 1, counts)
        self.assertEqual(counts.get("part:cycles:incremental"), 1, counts)

    def test_forced_build_is_full(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        counts = self._last_then_compare(corpus.version(corpus.count), live, force=True)
        self.assertEqual(counts, {"full:forced": 1})

    def test_single_cycle_previous_cache_has_nothing_to_reuse(self) -> None:
        corpus, live = self._small()
        first_cycle_end = int(_cycle_starts(corpus.version(corpus.count))[1])
        self._grow(corpus.version(first_cycle_end - 5), live)
        counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts, {"full:nothing_to_reuse": 1})

    def test_source_changed_during_build_is_still_rejected(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        shutil.copyfile(corpus.version(corpus.count // 2), live)
        stale = parsing.capture_source_fingerprint(live)
        shutil.copyfile(corpus.version(corpus.count), live)  # changed after the check
        with self.assertRaises(parsing.SourceIdentityError):
            cache.build(stale.hash, live, expected_fingerprint=stale)
        self.assertFalse(cache.raw_path(stale.hash, parsing.parser_identity(live)).exists())

    def test_non_neware_source_is_never_incremental(self) -> None:
        marker = object()
        raw, extension = incremental_build.parse(
            self.root / "x.mpr", source_path=self.root / "x.mpr", file_hash="0" * 64,
            parser_identity="bm:gcpl23:r1", read_mode="safe", force=False, full_parse=lambda: marker,
        )
        self.assertIs(raw, marker)
        self.assertIsNone(extension)
        incremental_build.remember(self.root / "x.mpr", "0" * 64, "bm:gcpl23:r1", None, None,
                                   self.root / "x.mpr", staged=False)
        self.assertFalse(incremental_build.pointer_path(self.root / "x.mpr").exists())
        self.assertEqual(self._counts(), {"full:not_neware": 1})

    # ------------------------------------------------------------------ pointer

    def test_pointer_holds_no_path_or_name(self) -> None:
        corpus, live = self._small()
        self._two_growths(corpus, live)
        text = incremental_build.pointer_path(live).read_text(encoding="utf-8")
        for fragment in (str(live), live.name, live.stem, corpus.folder.name):
            self.assertNotIn(fragment, text)
        value = json.loads(text)
        self.assertEqual(value["record_layout"], incremental_build.RECORD_LAYOUT_NDC5)
        self.assertEqual(len(value["record_digest"]), 64)

    def test_direct_network_read_is_not_repeated_for_the_digest(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        with patch.object(incremental_build, "_network_path", return_value=True), \
                patch.object(incremental_build, "_digest_of_parsed", side_effect=AssertionError("read again")):
            self._grow(corpus.version(corpus.count // 2), live)
        value = json.loads(incremental_build.pointer_path(live).read_text(encoding="utf-8"))
        self.assertIsNone(value["record_digest"])

    def test_reading_the_previous_cache_keeps_another_protection(self) -> None:
        # Review finding 2: the incremental read protects the previous hash from
        # cleanup; ending it must not end another thread's protection of it.
        file_hash = "ab" * 32
        with cache.protect_hash_from_cleanup(file_hash):
            with cache.protect_hash_from_cleanup(file_hash):
                pass
            self.assertIn(file_hash, cache.pending_hashes())
        self.assertNotIn(file_hash, cache.pending_hashes())

    def test_cache_inventory_ignores_the_pointer_folder(self) -> None:
        corpus, live = self._small()
        file_hash = self._grow(corpus.version(corpus.count // 3), live)
        (self.live_cache / incremental_build.POINTER_DIR_NAME / "sub").mkdir()
        with patch.object(cache_maintenance, "CACHE_DIR", self.live_cache):
            names = {directory.name for directory in cache_maintenance._scientific_directories()}
        self.assertEqual(names, {file_hash})


if __name__ == "__main__":
    unittest.main()
