"""Spec 127: the faster header pass leaves exactly the catalog `main` produced."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services.filesystem_cleanup import TemporaryDirectory
from tests.import_search_parity_support import EXPECTED, QUERIES, build_corpus, comparable, run_pass


def corpus_directory() -> TemporaryDirectory:
    """A temporary folder whose path contains no search term.

    The catalog search matches the whole path, so a random folder name that
    happened to contain a query such as "cp" made that query return every
    file and the test fail intermittently.
    """
    for _attempt in range(100):
        directory = TemporaryDirectory()
        if not any(term in str(Path(directory.name).resolve()).casefold() for term in QUERIES):
            return directory
        directory.cleanup()
    raise RuntimeError("The temporary folder's path always contains a search term")


class CatalogParityTests(unittest.TestCase):
    maxDiff = None

    def test_batched_pass_matches_reference_snapshot(self):
        expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
        corpus = TemporaryDirectory()
        self.addCleanup(corpus.cleanup)
        build_corpus(Path(corpus.name))
        # Default batching, one result per transaction, a single reader, and
        # single- and multi-flight reader processes (Spec 127.1).
        for options in (dict(), dict(flush_size=1), dict(readers=1, flush_size=5), dict(threads=1),
                        dict(readers=2, threads=6, flush_size=3)):
            with self.subTest(**options), corpus_directory() as directory:
                actual = json.loads(json.dumps(run_pass(Path(directory), corpus=Path(corpus.name), **options), sort_keys=True))
                self.assertEqual(comparable(actual), comparable(expected))


if __name__ == "__main__":
    unittest.main()
