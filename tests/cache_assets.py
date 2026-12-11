"""Caches of synthetic (and real) sources, built once per process and copied after that (Spec 134 Part C).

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
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

import pandas as pd

from backend.app.services.filesystem_cleanup import remove_tree

_lock = threading.Lock()
_built: dict[tuple, tuple[Path, dict]] = {}
_root: Path | None = None


def _templates() -> Path:
    global _root
    if _root is None:
        _root = Path(tempfile.mkdtemp(prefix="cx-cache-assets-"))
        atexit.register(shutil.rmtree, _root, True)
    return _root


def frame_digest(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update(repr([(str(name), str(dtype)) for name, dtype in frame.dtypes.items()]).encode())
    digest.update(repr(frame.attrs).encode())
    digest.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return digest.hexdigest()


def build_synthetic(cache, file_hash: str, frame: pd.DataFrame, source_path: str | None = None) -> dict:
    """The cache of ``file_hash`` parsed as ``frame``, as ``cache.build`` makes it.

    ``cache`` is the caller's cache module (see the module note).
    """
    parsing = sys.modules[cache.__name__.rsplit(".", 1)[0] + ".parsing"]
    source_path = source_path or f"{file_hash}.ndax"
    key = (
        file_hash,
        source_path,
        frame_digest(frame),
        parsing.parser_identity(source_path),
        cache.CALC_VERSION,
        cache.RAW_CACHE_LAYOUT_VERSION,
        cache.TIME_CAPACITY_DERIVED_CACHE_VERSION,
    )
    target = cache.raw_path(file_hash).parent
    with _lock:
        entry = _built.get(key)
        if target.exists():
            remove_tree(target)
        if entry is not None and entry[0].exists():
            shutil.copytree(entry[0], target)
            return dict(entry[1])
        with mock.patch.object(parsing, "parse_timeseries", lambda _path: frame):
            result = cache.build(file_hash, source_path)
        template = _templates() / f"{len(_built):04d}-{file_hash[:16]}"
        shutil.copytree(target, template)
        _built[key] = (template, dict(result))
        return result


def build_source(cache, file_hash: str, source_path: str | Path) -> None:
    """Make sure ``file_hash`` has its cache, as ``cache.build(file_hash, source_path)`` would.

    For tests where the build stands in for the app's background hand-off. A
    real source's cache folder holds no path, so one built for a copy of the
    same bytes elsewhere is the same folder; only the incremental-build pointer
    of the path is not written, which costs a later growth of that path one
    full build.
    """
    parsing = sys.modules[cache.__name__.rsplit(".", 1)[0] + ".parsing"]
    key = ("source", file_hash, parsing.parser_identity(source_path), cache.CALC_VERSION)
    target = cache.raw_path(file_hash).parent
    with _lock:
        if target.exists():
            return
        entry = _built.get(key)
        if entry is not None and entry[0].exists():
            shutil.copytree(entry[0], target)
            return
        result = cache.build(file_hash, str(source_path))
        template = _templates() / f"{len(_built):04d}-{file_hash[:16]}"
        shutil.copytree(target, template)
        _built[key] = (template, dict(result))
