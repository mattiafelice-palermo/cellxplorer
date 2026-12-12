"""Source identity, integrity and worker isolation for the routine reference matrix."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from tests import cache_assets, reference_assets as assets
from tests.cache_assets import frame_digest


class ReferenceAssetTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.store = self.root / "shared"
        self.key = dict(parser="A", recipe="prefix", limit=30)
        self.builds = []

    def prepare(self, name, **options):
        target = self.root / name

        def build():
            self.builds.append(name)
            target.mkdir()
            (target / "input").write_bytes(b"prepared")
            return {"rows": 15}

        return assets.materialize(self.store, {**self.key, **options}, target, build)

    def test_isolated_copies_and_invalidation(self):
        mapping, hit = self.prepare("cold")
        self.assertFalse(hit)
        (self.root / "cold/input").write_bytes(b"edited")
        self.assertEqual(self.prepare("warm"), (mapping, True))
        self.assertEqual((self.root / "warm/input").read_bytes(), b"prepared")
        self.assertFalse(self.prepare("reader", parser="B")[1])
        self.assertFalse(self.prepare("recipe", recipe="whole")[1])
        self.assertFalse(self.prepare("boundary", limit=29)[1])

    def test_damaged_or_incomplete_publication_rebuilds(self):
        self.prepare("cold")
        folder = self.store / assets.digest(self.key)[:32]
        (folder / "files/input").write_bytes(b"tampered")
        self.assertFalse(self.prepare("repair")[1])
        (folder / "manifest.json").write_bytes(b"{")
        self.assertFalse(self.prepare("repair2")[1])
        self.assertTrue(self.prepare("warm")[1])
        self.assertEqual((self.root / "warm/input").read_bytes(), b"prepared")

    def test_concurrent_consumers_publish_once(self):
        barrier = threading.Barrier(2, timeout=10)

        def worker(name):
            barrier.wait()
            return self.prepare(name)

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(worker, ("a", "b")))
        lock = self.store / (assets.digest(self.key)[:32] + ".lock")
        self.assertEqual(lock.stat().st_size, 0, "consumers must lock without writing a shared byte")
        self.assertEqual(len(self.builds), 1)
        self.assertCountEqual([hit for _, hit in outcomes], [True, False])
        self.assertEqual(outcomes[0][0], outcomes[1][0])
        for name in ("a", "b"):
            self.assertEqual((self.root / name / "input").read_bytes(), b"prepared")

    def test_failed_build_is_never_published(self):
        with self.assertRaises(RuntimeError):
            assets.materialize(self.store, self.key, self.root / "bad", Mock(side_effect=RuntimeError))
        self.assertFalse(self.prepare("retry")[1])

    def test_publication_retries_only_transient_windows_conflicts(self):
        stage = Mock()
        conflict = PermissionError()
        conflict.winerror = 32
        stage.rename.side_effect = [conflict, None]
        with patch.object(assets, "time") as clock:
            clock.monotonic.side_effect = [0, .1, 1, 3.1, 5]
            assets.publish(stage, self.store)
            self.assertEqual(stage.rename.call_count, 2)
            stage.rename.side_effect = conflict
            with self.assertRaises(PermissionError):
                assets.publish(stage, self.store)
            stage.rename.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                assets.publish(stage, self.store)
            clock.sleep.assert_called_once()

    def test_source_labels_and_incomplete_rows_are_preserved(self):
        frame = pd.DataFrame(dict(cycle=[2, 2, 5, 6, 6, 7, 9],
                                  cycle_complete=[True, True, False, True, True, False, True]))
        frame.attrs["mode"] = "verified"
        selected, count = assets.prefix(frame, 2)
        self.assertEqual(count, 3)
        pd.testing.assert_frame_equal(selected, frame.iloc[:5])
        self.assertEqual(selected.attrs, frame.attrs)
        self.assertIs(assets.prefix(frame, 3)[0], frame)
        frame["cycle_complete"] = False
        uncounted, count = assets.prefix(frame, 1)
        self.assertIs(uncounted, frame)
        self.assertEqual(count, 0)
        frame["cycle_complete"] = True
        with self.assertRaisesRegex(ValueError, "nonmonotone"):
            assets.prefix(frame.iloc[::-1], 2)

    def test_attributes_and_patches_cannot_share_science(self):
        frame = pd.DataFrame(dict(cycle=[1]))
        original = frame_digest(frame)
        frame.attrs["biologic_gcpl"] = {"cycle_source": "exploratory_unverified"}
        self.assertNotEqual(frame_digest(frame), original)
        self.assertFalse(assets.unpatched(lambda: None))
        self.assertFalse(assets.unpatched(Mock()))

    def test_synthetic_inputs_distinguish_types_order_and_index_names(self):
        frame = pd.DataFrame(dict(status=pd.Series([1, 2], dtype=object)))
        original = frame_digest(frame)
        self.assertEqual(frame_digest(frame.copy()), original)
        self.assertNotEqual(frame_digest(frame.iloc[::-1]), original)
        self.assertNotEqual(frame_digest(frame.rename_axis("record")), original)
        frame.loc[0, "status"] = "1"
        self.assertNotEqual(frame_digest(frame), original)

    def test_synthetic_builds_share_only_clean_inputs_within_one_invocation(self):
        from tests.test_analysis_engine import cache, synth_raw

        hits = []

        def observe(*args):
            mapping, hit = assets.materialize(*args)
            hits.append(hit)
            return mapping, hit

        source_hash = "19" * 32

        def build(folder, run):
            with patch.dict(os.environ, CELLXPLORER_TEST_FIXTURES=str(self.root / run)), \
                    patch.object(cache, "CACHE_DIR", self.root / folder):
                result = cache_assets.build_synthetic(cache, source_hash, synth_raw(3, 2.0, 0.005))
                with patch("pyarrow.parquet.ParquetFile", side_effect=AssertionError("reopened raw file")):
                    self.assertIsNotNone(cache.try_load_raw_layout_index(source_hash, result["parser_version"]))
                return cache.raw_path(source_hash).parent

        with patch.object(cache_assets, "materialize", observe):
            first = build("first", "run1")
            original = assets.inventory(first)
            next(first.glob("raw__*.parquet")).write_bytes(b"edited")
            self.assertEqual(assets.inventory(build("second", "run1")), original)
            with patch.object(cache, "build", side_effect=RuntimeError("instrumented")):
                with self.assertRaisesRegex(RuntimeError, "instrumented"):
                    build("probe", "run1")
            build("third", "run2")
        self.assertEqual(hits, [False, True, False])

    def test_real_cache_cannot_publish_after_source_replacement(self):
        from backend.app.services import cache

        source = self.root / "source.ndax"
        source.write_bytes(b"changed")
        with patch.object(cache, "CACHE_DIR", self.root / "consumer"), \
                patch.dict(os.environ, CELLXPLORER_TEST_FIXTURES=str(self.store)):
            with self.assertRaisesRegex(ValueError, "changed after registration"):
                cache_assets.build_source(cache, "00" * 32, source)
        self.assertFalse(self.store.exists())
