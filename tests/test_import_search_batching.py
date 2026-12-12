"""Spec 127 D3: short candidate snapshot and batched header publication."""
from __future__ import annotations

import os
import sqlite3
from unittest.mock import Mock
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import background_jobs
from backend.app.services.filesystem_cleanup import TemporaryDirectory
from backend.app.services.import_search_catalog import Catalog, METADATA_VERSION
from backend.app.services.import_search_index import SearchIndexer


def source(n):
    path = f"C:\\fixture\\{n:04d}.ndax"
    return dict(canonical=path.casefold(), path=path, name=f"{n:04d}.ndax", extension=".ndax", size=1, mtime_ns=1,
                modified_at="2026-01-01", recognition="recognized", metadata_state="pending", metadata={},
                metadata_version=0, supplier="Neware")


class HeaderBatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.catalog = Catalog(Path(self.temporary.name) / "catalog.sqlite")
        self.root = dict(id="root", path="C:\\fixture", enabled=True, generation="one")
        self.catalog.sync_roots([self.root])
        self.catalog.root_state("root", generation="one")
        self.catalog.apply_batch("root", "one", [source(n) for n in range(600)])
        self.indexer = SearchIndexer(self.catalog, monitoring=False)
        self.job = background_jobs.create_job(kind="source_search_index", title="test", description="test", total=0)
        self.batches = []
        original = self.catalog.apply_batch
        def apply(root_id, generation, facts):
            self.batches.append([fact["canonical"] for fact in facts])
            return original(root_id, generation, facts)
        self.catalog.apply_batch = apply

    def tearDown(self):
        background_jobs.update_job(self.job, status="completed")
        self.temporary.cleanup()

    def enrich(self, fake):
        progress = {}
        with patch("backend.app.services.import_search_index.read_headers", fake):
            finished, warnings = self.indexer._enrich_headers(self.root, dict(metadata_enabled=True), 0, self.job, progress)
        return finished, warnings, progress

    def states(self):
        with closing(sqlite3.connect(self.catalog.path)) as db:
            return dict(db.execute("SELECT canonical, metadata_state FROM entries"))

    def test_no_catalog_transaction_is_open_while_headers_are_read(self):
        checkpoints = []
        def fake(facts, **kwargs):
            for index, fact in enumerate(facts):
                if index in (0, 300, 599):
                    with closing(sqlite3.connect(self.catalog.path)) as db:
                        checkpoints.append(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0])
                yield dict(fact, metadata_state="ready", metadata_version=METADATA_VERSION)
        finished, warnings, progress = self.enrich(fake)
        self.assertTrue(finished)
        self.assertEqual(checkpoints, [0, 0, 0])  # 0: not blocked by any reader snapshot
        self.assertEqual(progress["headers_completed"], 600)
        self.assertEqual(set(self.states().values()), {"ready"})

    def test_flush_size_bound_and_one_revision_per_flush(self):
        def fake(facts, **kwargs):
            for fact in list(facts)[:70]:
                yield dict(fact, metadata_state="unavailable")
        before = self.batches[:] if self.batches else []
        finished, warnings, progress = self.enrich(fake)
        sizes = [len(batch) for batch in self.batches[len(before):]]
        self.assertEqual(sizes, [32, 32, 6])
        self.assertEqual(self.indexer.revision, 3)
        self.assertEqual(warnings, 70)
        self.assertEqual(progress["headers_completed"], 70)
        self.assertEqual(progress["headers_total"], 600)

    def test_time_bound_flushes_while_no_result_arrives(self):
        self.indexer.header_flush_seconds = 0.05
        clock = Mock()
        clock.monotonic.return_value = 10.0
        published = []
        def fake(facts, *, tick, **kwargs):
            facts = iter(facts)
            yield dict(next(facts), metadata_state="ready")
            clock.monotonic.return_value += 0.06
            tick()
            published.append(len(self.batches))
            yield dict(next(facts), metadata_state="ready")
        with patch("backend.app.services.import_search_index.time", clock):
            self.enrich(fake)
        self.assertEqual(published, [1])
        self.assertEqual([len(batch) for batch in self.batches], [1, 1])

    def test_cancellation_publishes_earlier_results_only(self):
        def fake(facts, **kwargs):
            facts = iter(facts)
            for _ in range(3):
                yield dict(next(facts), metadata_state="ready")
            self.indexer.epoch += 1
            yield dict(next(facts), metadata_state="ready")
        finished, warnings, progress = self.enrich(fake)
        self.assertFalse(finished)
        states = self.states()
        self.assertEqual(sum(state == "ready" for state in states.values()), 3)
        self.assertEqual(states[source(3)["canonical"]], "pending")
        self.assertEqual(progress["headers_completed"], 3)
        self.assertEqual(self.indexer.revision, 1)

    def test_candidate_removed_mid_pass_is_skipped_and_counted(self):
        def fake(facts, **kwargs):
            facts = iter(facts)
            first = next(facts)
            with closing(sqlite3.connect(self.catalog.path)) as db, db:
                db.execute("DELETE FROM memberships WHERE canonical=?", (source(300)["canonical"],))
            for fact in [first, *facts]:
                yield dict(fact, metadata_state="ready")
        finished, warnings, progress = self.enrich(fake)
        self.assertTrue(finished)
        self.assertEqual(progress["headers_completed"], 600)
        self.assertNotIn(source(300)["canonical"], {c for batch in self.batches for c in batch})


if __name__ == "__main__":
    unittest.main()
