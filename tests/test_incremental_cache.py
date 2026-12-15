"""Spec 132.4: an incremental build of a grown Neware source equals a full rebuild, byte for byte.

A "grown" file is made from a golden ``.ndax`` by keeping only its first
records (later record slots zeroed, later pages dropped), so the earlier
records are the same bytes in every version, as when a running test's file
grows. Each version is built in one cache folder after the previous one
(incremental), and from scratch in another; every cache file must match.

Spec 134 Part D: one golden source keeps the byte-identity chain with record
reads as the real-data guard; every other test grows a small synthetic
recording (``tests/synthetic_neware.py``) the same way.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

sys.path.insert(0, str(ROOT / "tests"))

import synthetic_neware  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from app.services import cache, cache_maintenance, incremental_build, network_paths, parsing  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402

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


# Synthetic recordings (Spec 134 Part D). A cycle is rest, charge, discharge of POINTS
# records each, and the parser starts a cycle at its charge, so cycles start at
# POINTS + 3 * POINTS * k. SMALL (594 records) is chosen so every growth point of
# ``_chain_points`` exists: cycles longer than 40 records (growth inside the last
# cycle), a cycle start on a 45-record page boundary (180 and 450), and a third and
# a half of the file ending mid-cycle, as a running test's file does. In LARGE
# (10,800 records) half the file already passes the first Parquet row group (4096
# rows), which the two row-group tests need.
SMALL = synthetic_neware.Plan(cycles=11, points=18, efficiency=(0.99, 0.98, 0.97))
LARGE = synthetic_neware.Plan(cycles=80, points=45, efficiency=(0.99, 0.98))
OTHER = synthetic_neware.Plan(cycles=11, points=18, current_ma=2.0, rest_v=3.1)


def _synthetic(folder: Path, plan: synthetic_neware.Plan, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return synthetic_neware.write_ndax(folder / f"{name}.ndax", plan)


class _Corpus:
    """Versions of one source, written as one growing file."""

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
    _small_prefix = None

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
        # Its own folder per content, so no earlier fresh build left a pointer for it.
        other = self.root / "fresh-source" / file_hash[:16] / version.name
        other.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(version, other)
        # A fresh build of a path never built before: a full build, counted apart.
        outcomes: list[str] = []
        already_built = (self.fresh_cache / file_hash[:2] / file_hash).exists()
        with patch.object(cache, "CACHE_DIR", self.fresh_cache), \
                patch.object(incremental_build, "_count", outcomes.append):
            cache.build(file_hash, other)
        self.assertEqual(outcomes[:1], [] if already_built else ["full:no_previous"])
        self.assertFalse(incremental_build.pointer_path(other).exists(), "no pointer in the live cache")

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

    def test_a_golden_source_grows_byte_identical_with_record_reads(self) -> None:
        """The real-data guard: a real recording, every growth point, every cache byte."""
        source = min(_distinct_golden(), key=lambda path: path.stat().st_size)
        counts = self._check_chain(source, record_reads=True)
        self.assertEqual(counts.get("full:no_previous"), 1, counts)
        self.assertEqual(counts.get("incremental:A:no_record_digest"), 1, counts)
        self.assertGreaterEqual(counts.get("incremental:B", 0), 3, counts)
        self.assertNotIn("part:cycles:full", counts)
        self.assertNotIn("part:time_capacity:full", counts)

    def test_a_synthetic_source_grows_byte_identical_with_record_reads(self) -> None:
        counts = self._check_chain(_synthetic(self.root / "made", SMALL, "small"), record_reads=True)
        self.assertEqual(counts.get("full:no_previous"), 1, counts)
        self.assertEqual(counts.get("incremental:A:no_record_digest"), 1, counts)
        self.assertGreaterEqual(counts.get("incremental:B", 0), 3, counts)
        self.assertNotIn("part:cycles:full", counts)
        self.assertNotIn("part:time_capacity:full", counts)

    def test_a_synthetic_source_grows_byte_identical_parsing_everything(self) -> None:
        counts = self._check_chain(_synthetic(self.root / "made", SMALL, "small"), record_reads=False)
        self.assertNotIn("incremental:B", counts)
        self.assertGreaterEqual(counts.get("incremental:A:record_reads_off", 0), 4, counts)
        self.assertNotIn("part:cycles:full", counts)
        self.assertNotIn("part:time_capacity:full", counts)

    def test_staged_network_build_grows_incrementally(self) -> None:
        corpus = _Corpus(_synthetic(self.root / "made", SMALL, "small"), self.sources / "network")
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

    def _small(self, plan: synthetic_neware.Plan = SMALL) -> tuple[_Corpus, Path]:
        name = "large" if plan is LARGE else "small"
        corpus = _Corpus(_synthetic(self.root / "made", plan, name), self.sources / name)
        corpus.folder.mkdir()
        return corpus, corpus.folder / "running-test.ndax"

    def _two_growths(self, corpus: _Corpus, live: Path) -> None:
        self._grow(corpus.version(corpus.count // 3), live)
        self._grow(corpus.version(corpus.count // 2), live)  # A, records digest kept

    def _after_two_growths(self) -> tuple[_Corpus, Path]:
        """Give each fault injection its own copy of the same two real builds."""
        if self._small_prefix is None:
            corpus, live = self._small()
            self._two_growths(corpus, live)
            self.assertEqual(self._counts().get("incremental:A:no_record_digest"), 1)
            pointer = incremental_build.pointer_path(live)
            self.assertTrue(json.loads(pointer.read_bytes())["record_digest"])
            files = tuple((path.relative_to(self.root), path.read_bytes())
                          for path in self.root.rglob("*") if path.is_file())
            self.addClassCleanup(setattr, type(self), "_small_prefix", None)
            type(self)._small_prefix = (files, pointer.relative_to(self.root), corpus.serial)
            return corpus, live

        files, pointer, serial = self._small_prefix
        folder = self.sources / "small"
        live = folder / "running-test.ndax"
        for name, data in files:
            # Only the pointer's filename depends on the temporary path.
            target = incremental_build.pointer_path(live) if name == pointer else self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        corpus = _Corpus(self.root / "made" / "small.ndax", folder)
        corpus.serial = serial
        return corpus, live

    def _last_then_compare(self, version: Path, live: Path, **build) -> dict[str, int]:
        incremental_build.reset_statistics()
        file_hash = self._grow(version, live, **build)
        self._fresh(version, file_hash)
        self.assertSameCache(file_hash)
        return self._counts()

    def test_changed_earlier_record_falls_back_to_full_build(self) -> None:
        corpus, live = self._after_two_growths()
        counts = self._last_then_compare(corpus.version(corpus.count, edit=10), live)
        self.assertEqual(counts, {"full:earlier_rows_differ": 1})

    def test_changed_record_past_the_first_row_group_falls_back(self) -> None:
        # Record 5000 lies after the first Parquet row group (4096 rows), which is
        # all the cheap first check reads, and before the joint: only the row
        # comparison of A can see it, with or without record reads.
        for reads in (True, False):
            with self.subTest(record_reads=reads), \
                    patch.object(incremental_build, "RECORD_READS_ENABLED", reads):
                corpus, live = self._small(LARGE)
                self._two_growths(corpus, live)
                counts = self._last_then_compare(corpus.version(corpus.count, edit=5000), live)
                self.assertEqual(counts, {"full:earlier_rows_differ": 1})
                # The next round builds the same files again, from an empty cache.
                shutil.rmtree(corpus.folder)
                shutil.rmtree(self.live_cache)
                self.live_cache.mkdir()

    def test_record_reads_check_the_overlap_with_the_previous_cache(self) -> None:
        # Rows from the joint to the old end are decoded again and must equal the
        # previous cache; a difference there falls back to A.
        corpus, live = self._after_two_growths()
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
        edited = corpus.version(corpus.count // 2, edit=10)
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
        counts = self._last_then_compare(corpus.version(corpus.count, edit=10), live)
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

    def test_each_refusal_of_the_joined_rows_has_its_own_reason(self) -> None:
        import pandas as pd

        old = pd.DataFrame({"record_index": [1, 2, 3, 4], "cycle": [1, 1, 2, 2], "voltage_v": [3.0] * 4})
        previous = incremental_build.Previous("a" * 64, "nb:x:r1", 4, None, None, raw=old, joint=2)
        grown = pd.DataFrame({"record_index": [1, 2, 3, 4, 5], "cycle": [1, 1, 2, 2, 3], "voltage_v": [3.0] * 5})
        self.assertIsNone(incremental_build._checked(grown, previous))
        self.assertEqual(incremental_build._checked(grown.iloc[:2], previous), "ends_before_joint")
        self.assertEqual(incremental_build._checked(grown.drop(columns="voltage_v"), previous), "columns_differ")
        self.assertEqual(incremental_build._checked(grown.assign(cycle=[1, 1, 1, 2, 3]), previous), "cycle_order")
        self.assertEqual(incremental_build._checked(grown.assign(record_index=[1, 2, 2, 4, 5]), previous),
                         "record_order")
        self.assertEqual(incremental_build._level_a(grown.assign(voltage_v=[3.1] + [3.0] * 4), previous),
                         "earlier_rows_differ")

    def test_an_error_in_the_joint_check_is_counted_as_such(self) -> None:
        corpus, live = self._after_two_growths()
        with patch.object(incremental_build, "RECORD_READS_ENABLED", False), \
                patch.object(incremental_build, "_level_a", side_effect=RuntimeError("broken")):
            counts = self._last_then_compare(corpus.version(corpus.count), live)
        self.assertEqual(counts, {"full:joint_check_failed": 1})

    def test_changed_record_near_the_end_uses_parse_but_not_record_reads(self) -> None:
        # A change after the joint is recomputed anyway; B refuses it, A proves the rest.
        # The cheap first check reads the whole first row group (4096 rows), so the
        # joint must lie past it, as in a real recording: LARGE.
        corpus, live = self._small(LARGE)
        self._two_growths(corpus, live)
        counts = self._last_then_compare(corpus.version(corpus.count, edit=corpus.count // 2 - 1), live)
        self.assertEqual(counts.get("incremental:A:earlier_records_changed"), 1, counts)

    def test_unrelated_file_at_the_same_path_does_not_read_the_previous_cache(self) -> None:
        corpus, live = self._after_two_growths()
        other = _Corpus(_synthetic(self.root / "made", OTHER, "other"), self.sources / "other")
        other.folder.mkdir()
        with patch.object(incremental_build.Previous, "load", autospec=True,
                          side_effect=AssertionError("loaded")) as load:
            counts = self._last_then_compare(other.version(other.count), live)
        self.assertEqual(counts, {"full:earlier_rows_differ": 1})
        load.assert_not_called()

    def test_shrunk_file_never_uses_record_reads(self) -> None:
        corpus, live = self._after_two_growths()
        counts = self._last_then_compare(corpus.version(corpus.count // 2 - 30), live)
        self.assertNotIn("incremental:B", counts)

    def test_other_parser_identity_or_versions_fall_back(self) -> None:
        corpus, live = self._after_two_growths()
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

    def test_source_changed_during_the_record_read_is_still_rejected(self) -> None:
        # The file grows again while B reads it: the guard after the read rejects
        # the build, nothing is published and the pointer keeps the previous cache.
        corpus, live = self._after_two_growths()
        before = json.loads(incremental_build.pointer_path(live).read_text(encoding="utf-8"))
        shutil.copyfile(corpus.version(corpus.count * 2 // 3), live)
        expected = parsing.capture_source_fingerprint(live)
        grown_again = corpus.version(corpus.count)
        record_view = incremental_build._record_view

        def grows_while_read(read_path):
            shutil.copyfile(grown_again, live)
            stamp = live.stat().st_mtime + 5
            os.utime(live, (stamp, stamp))
            return record_view(read_path)

        incremental_build.reset_statistics()
        with patch.object(incremental_build, "_record_view", grows_while_read), \
                self.assertRaises(cache.SourceChangedDuringBuild):
            cache.build(expected.hash, live, expected_fingerprint=expected)
        self.assertEqual(self._counts(), {"incremental:B": 1}, "B read the file")
        self.assertFalse(cache.raw_path(expected.hash, parsing.parser_identity(live)).exists())
        after = json.loads(incremental_build.pointer_path(live).read_text(encoding="utf-8"))
        self.assertEqual(after, before)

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

    def test_malformed_pointer_hash_counts_as_no_pointer(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        pointer = incremental_build.pointer_path(live)
        value = json.loads(pointer.read_text(encoding="utf-8"))
        for bad in ("..\\..\\x", value["file_hash"].upper(), value["file_hash"][:63], 7):
            with self.subTest(file_hash=bad):
                pointer.write_text(json.dumps({**value, "file_hash": bad}), encoding="utf-8")
                self.assertEqual(incremental_build._find_previous(live, "f" * 64, value["parser_identity"]),
                                 "no_previous")

    def test_cleanup_prunes_pointers_whose_cache_is_gone(self) -> None:
        corpus, live = self._small()
        kept = self._grow(corpus.version(corpus.count // 3), live)
        folder = self.live_cache / incremental_build.POINTER_DIR_NAME
        kept_pointer = incremental_build.pointer_path(live)
        gone = corpus.folder / "removed-test.ndax"
        shutil.copyfile(corpus.version(corpus.count // 2), gone)
        gone_hash = parsing.compute_hash(gone)
        cache.build(gone_hash, gone)
        gone_pointer = incremental_build.pointer_path(gone)
        cache.remove_hash_cache(gone_hash)
        malformed = folder / ("0" * 40 + ".json")
        malformed.write_text("{not json", encoding="utf-8")
        fresh_temporary = folder / ".fresh.tmp"
        old_temporary = folder / ".crashed.tmp"
        for path in (fresh_temporary, old_temporary):
            path.write_text("{}", encoding="utf-8")
        stamp = old_temporary.stat().st_mtime - 2 * incremental_build._STALE_TEMPORARY_SECONDS
        os.utime(old_temporary, (stamp, stamp))
        unrelated = folder / "notes.txt"
        unrelated.write_text("x", encoding="utf-8")

        with patch.object(cache_maintenance, "CACHE_DIR", self.live_cache):
            cache_maintenance._prune_incremental_pointers()
        self.assertEqual(
            sorted(path.name for path in folder.iterdir()),
            sorted([kept_pointer.name, fresh_temporary.name, unrelated.name]),
        )
        self.assertEqual(json.loads(kept_pointer.read_text(encoding="utf-8"))["file_hash"], kept)
        self.assertFalse(gone_pointer.exists())

    def test_removing_eligible_caches_also_prunes_their_pointers(self) -> None:
        corpus, live = self._small()
        self._grow(corpus.version(corpus.count // 3), live)
        with patch.object(cache_maintenance, "CACHE_DIR", self.live_cache), \
                patch.object(cache_maintenance, "_source_labels", lambda db, **_: {}):
            result = cache_maintenance.cleanup_eligible_scientific(None)
        self.assertEqual(result["items_removed"], 1)
        self.assertFalse(incremental_build.pointer_path(live).exists())

    def test_cache_inventory_ignores_the_pointer_folder(self) -> None:
        corpus, live = self._small()
        file_hash = self._grow(corpus.version(corpus.count // 3), live)
        (self.live_cache / incremental_build.POINTER_DIR_NAME / "sub").mkdir()
        with patch.object(cache_maintenance, "CACHE_DIR", self.live_cache):
            names = {directory.name for directory in cache_maintenance._scientific_directories()}
        self.assertEqual(names, {file_hash})


class CheckAndUpdateGrowthTests(unittest.TestCase):
    """Review L1: a running test's file grows twice and the real Check and update
    job (``library.start_source_check_job``) takes A, then B, and publishes the
    same cache bytes as a full build."""

    def setUp(self) -> None:
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app.db import Base

        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.live_cache = self.root / "cache"
        self.fresh_cache = self.root / "cache-full"
        self.cache_patch = patch.object(cache, "CACHE_DIR", self.live_cache)
        self.cache_patch.start()
        cache.clear_raw_layout_index_cache()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        copy_schema(engine, Base.metadata)
        self.factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        self.db = self.factory()
        self.share = self.root / "share"
        self.share.mkdir()
        incremental_build.reset_statistics()

    def tearDown(self) -> None:
        self.db.close()
        self.cache_patch.stop()
        cache.clear_raw_layout_index_cache()
        incremental_build.reset_statistics()
        self.temp.cleanup()

    def _place(self, version: Path, live: Path) -> None:
        """The instrument's file at the share path, settled ten minutes ago."""
        shutil.copyfile(version, live)
        stamp = time.time() - 600
        os.utime(live, (stamp, stamp))

    def _register(self, live: Path):
        from app.models import Cell, SourceFile, Test, TestFile

        fingerprint = parsing.capture_source_fingerprint(live)
        cache.build(fingerprint.hash, live, expected_fingerprint=fingerprint, network_source=True)
        cell = Cell(name="running")
        source = SourceFile(
            hash=fingerprint.hash, path=str(live), filename=live.name, size=fingerprint.size, ext="ndax",
            parse_status="parsed", location_status="online",
            observed_size=fingerprint.size, observed_mtime_ns=fingerprint.mtime_ns,
        )
        self.db.add_all([cell, source])
        self.db.flush()
        test = Test(cell_id=cell.id, name="running")
        self.db.add(test)
        self.db.flush()
        self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        self.db.commit()
        return source

    def _check_and_update(self) -> dict:
        from concurrent.futures import ThreadPoolExecutor

        from app.routers import library
        from app.services import background_jobs

        class ImmediateThread:
            def __init__(self, *, target, args=(), kwargs=None, **_):
                self.target, self.args, self.kwargs = target, args, kwargs or {}

            def start(self):
                self.target(*self.args, **self.kwargs)

        background_jobs.clear_jobs()
        with library._source_check_job_lock:
            library._source_check_jobs.clear()
            library._latest_source_check_job_id = None
        try:
            with patch.object(library, "_JobThread", ImmediateThread), \
                    patch.object(library, "SessionLocal", self.factory), \
                    patch.object(library, "process_pool_executor", lambda workers: ThreadPoolExecutor(workers)), \
                    patch.object(cache_maintenance, "warmup", cache_maintenance.WarmupCoordinator()):
                return library.start_source_check_job(self.db, update_after_check=True)
        finally:
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()

    def _same_as_full_build(self, version: Path, file_hash: str) -> None:
        other = self.root / "fresh-source" / version.name
        other.parent.mkdir(exist_ok=True)
        shutil.copyfile(version, other)
        with patch.object(cache, "CACHE_DIR", self.fresh_cache), \
                patch.object(incremental_build, "_count", lambda outcome: None):
            cache.build(file_hash, other)
        live = self.live_cache / file_hash[:2] / file_hash
        fresh = self.fresh_cache / file_hash[:2] / file_hash
        names = sorted(path.name for path in live.iterdir())
        self.assertEqual(names, sorted(path.name for path in fresh.iterdir()))
        for name in names:
            self.assertEqual((live / name).read_bytes(), (fresh / name).read_bytes(), name)

    def test_two_growths_through_check_and_update(self) -> None:
        corpus = _Corpus(_synthetic(self.root / "made", SMALL, "small"), self.root / "versions")
        corpus.folder.mkdir()
        live = self.share / "running-test.ndax"
        with network_paths.treat_as_network(self.share):
            self._place(corpus.version(corpus.count // 3), live)
            source = self._register(live)
            for keep, outcome in ((corpus.count // 2, "incremental:A:no_record_digest"),
                                  (corpus.count, "incremental:B")):
                with self.subTest(outcome=outcome):
                    version = corpus.version(keep)
                    self._place(version, live)
                    incremental_build.reset_statistics()
                    job = self._check_and_update()
                    self.assertEqual(job["status"], "completed", job.get("error"))
                    self.assertEqual(job["updated"], 1, job)
                    self.db.expire_all()
                    self.db.refresh(source)
                    self.assertEqual(source.hash, parsing.compute_hash(version))
                    self.assertEqual(source.parse_status, "parsed", source.parse_error)
                    counts = incremental_build.statistics()
                    self.assertEqual(counts.get(outcome), 1, counts)
                    self.assertEqual(counts.get("part:cycles:incremental"), 1, counts)
                    self.assertEqual(counts.get("part:time_capacity:incremental"), 1, counts)
                    self._same_as_full_build(version, source.hash)


if __name__ == "__main__":
    unittest.main()
