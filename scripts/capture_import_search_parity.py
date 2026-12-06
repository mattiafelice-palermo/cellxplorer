r"""Capture the Spec 127 catalog-parity snapshot in disposable data.

Run from the repository root on the reference commit (``main`` before Spec 127):

    python scripts\capture_import_search_parity.py

It indexes the synthetic corpus of ``tests/import_search_parity_support.py`` in a
temporary directory and writes ``tests/fixtures/import_search_parity_expected.json``.
It never opens the user's catalog or library.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(REPOSITORY / ".test-cellxplorer"))
sys.path.insert(0, str(REPOSITORY))


def main() -> int:
    from backend.app.services.filesystem_cleanup import TemporaryDirectory
    from tests.import_search_parity_support import EXPECTED, run_pass

    with TemporaryDirectory() as directory:
        result = run_pass(Path(directory))
    EXPECTED.write_text(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {EXPECTED.relative_to(REPOSITORY)}: {len(result['entries'])} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
