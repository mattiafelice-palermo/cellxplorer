"""Spec 127: the faster header pass leaves exactly the catalog `main` produced."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services.filesystem_cleanup import TemporaryDirectory
from tests.import_search_parity_support import EXPECTED, run_pass


class CatalogParityTests(unittest.TestCase):
    maxDiff = None

    def test_batched_pass_matches_reference_snapshot(self):
        expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
        # Default batching, one result per transaction, a single reader, and
        # single- and multi-flight reader processes (Spec 127.1).
        for options in (dict(), dict(flush_size=1), dict(readers=1, flush_size=5), dict(threads=1),
                        dict(readers=2, threads=6, flush_size=3)):
            with self.subTest(**options), TemporaryDirectory() as directory:
                actual = json.loads(json.dumps(run_pass(Path(directory), **options), sort_keys=True))
                self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
