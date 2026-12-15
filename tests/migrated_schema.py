"""An empty library migrated by the real migration path, built once per code version.

Bootstrap tests need a database produced by ``migrate_database`` itself (the
Alembic stamp and the production schema), not one made from the metadata. The
migration takes about a second, so it runs once for each backend code version
and package set (``producer_digest``) and is published under
``.test-cellxplorer/schema-assets``. Each caller gets the bytes of its own copy.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from backend.app.services.filesystem_cleanup import TemporaryDirectory
from tests.reference_assets import ROOT, materialize, producer_digest

SCHEMA_ASSETS = ROOT / ".test-cellxplorer" / "schema-assets"


def migrated_library_bytes(create: Callable[[Path], tuple[object, object]]) -> bytes:
    """``create(root)`` migrates a new library in ``root`` and returns ``(factory, engine)``."""
    key = {"kind": "migrated-empty-library", "version": 1, "producer": producer_digest()}
    with TemporaryDirectory(prefix="cx-migrated-library-") as folder:
        target = Path(folder) / "library"

        def build() -> dict:
            _, engine = create(target)
            engine.dispose()
            return {}

        materialize(SCHEMA_ASSETS, key, target, build)
        return (target / "cellxplorer.db").read_bytes()
