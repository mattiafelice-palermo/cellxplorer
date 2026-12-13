"""Cache inputs built once per test invocation, with private copies for every consumer.

Many test classes build the same caches in ``setUpClass`` from the same
synthetic frames, then delete them. ``build_synthetic`` builds a source's cache
with the real ``cache.build`` the first time a frame is seen and keeps a copy of
the finished cache folder; later calls with the same frame, path and versions
copy that folder into the current cache instead of building again.

The key holds everything the build depends on: the source hash and path, the
frame's content (values, index, columns and dtypes), the source's parser
identity and the calc version. Anything else changes the key and builds anew.

Tests import the app both as ``app.services`` and as ``backend.app.services``,
which are separate module objects with their own ``CACHE_DIR``. Callers pass
their own ``cache`` module so the build lands where their patches point.
"""

from __future__ import annotations

import atexit
import hashlib
import os
import pickle
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

import pandas as pd

from backend.app.services.filesystem_cleanup import remove_tree
from tests.reference_assets import materialize, unpatched

_lock = threading.Lock()
_root: Path | None = None


def _templates() -> Path:
    global _root
    shared = os.environ.get("CELLXPLORER_TEST_FIXTURES")
    if shared:
        return Path(shared)
    if _root is None:
        _root = Path(tempfile.mkdtemp(prefix="cx-cache-assets-"))
        atexit.register(shutil.rmtree, _root, True)
    return _root


def frame_digest(frame: pd.DataFrame) -> str:
    # Hash the complete frame including attrs, index names, dtypes and
    # object types. The bytes are never stored or deserialized.
    return hashlib.sha256(pickle.dumps(frame, protocol=5)).hexdigest()


def _key(cache, file_hash, identity):
    return dict(module=cache.__name__, sha256=file_hash, parser=identity, calc=cache.CALC_VERSION,
                layout=cache.RAW_CACHE_LAYOUT_VERSION, derived=cache.TIME_CAPACITY_DERIVED_CACHE_VERSION)


def _materialize_cache(cache, key, target, build):
    result, copied = materialize(_templates(), key, target, build)
    if copied:
        # A real build validates the raw index against the Parquet footer.
        # Copies have new file identities, so validate the consumer's pair
        # too. A later metadata-only request must not need an earlier test
        # to have populated the process-local index memo.
        if not cache.raw_layout_is_current(key["sha256"], result["parser_version"]):
            raise AssertionError("Copied cache has no valid raw layout index")
    return result


def build_synthetic(cache, file_hash: str, frame: pd.DataFrame, source_path: str | None = None) -> dict:
    """The cache of ``file_hash`` parsed as ``frame``, as ``cache.build`` makes it.

    ``cache`` is the caller's cache module (see the module note).
    """
    parsing = sys.modules[cache.__name__.rsplit(".", 1)[0] + ".parsing"]
    source_path = source_path or f"{file_hash}.ndax"
    key = _key(cache, file_hash, parsing.parser_identity(source_path))
    key.update(frame=frame_digest(frame), path=str(source_path))
    target = cache.raw_path(file_hash).parent

    def build():
        with mock.patch.object(parsing, "parse_timeseries", lambda _path: frame):
            return cache.build(file_hash, source_path)

    with _lock:
        if target.exists():
            remove_tree(target)
        if not unpatched(cache.build, cache.calc.per_cycle, parsing.parser_identity):
            return build()
        return _materialize_cache(cache, key, target, build)


def build_source(cache, file_hash: str, source_path: str | Path) -> None:
    """Make sure ``file_hash`` has its cache, as ``cache.build(file_hash, source_path)`` would.

    For tests where the build stands in for the app's background hand-off. A
    real source's cache folder holds no path, so one built for a copy of the
    same bytes elsewhere is the same folder; only the incremental-build pointer
    of the path is not written, which costs a later growth of that path one
    full build.
    """
    parsing = sys.modules[cache.__name__.rsplit(".", 1)[0] + ".parsing"]
    key = _key(cache, file_hash, parsing.parser_identity(source_path))
    key.update(extension=Path(source_path).suffix.casefold(), fast_ndax=os.environ.get("CELLXPLORER_FAST_NDAX", "1"))
    target = cache.raw_path(file_hash).parent
    with _lock:
        if target.exists():
            return
        if not unpatched(cache.build, cache.calc.per_cycle, parsing.parser_identity, parsing.parse_timeseries):
            cache.build(file_hash, str(source_path))
            return
        with Path(source_path).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != file_hash:
                raise ValueError("The test input changed after registration")
        _materialize_cache(cache, key, target, lambda: cache.build(file_hash, str(source_path)))
