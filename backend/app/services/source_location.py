"""Spec 131 review round 2 (M1): a source's stored location status and the
stat snapshot that proves it is still the registered file.

``SourceFile.observed_size`` / ``observed_mtime_ns`` hold the last stat a source
check or registration saw. While the status is ``changed`` that stat belongs to
the *changed* bytes, not the registered ones. ``offline`` and ``changing`` say
nothing about the bytes, so once a ``changed`` source becomes one of them the
snapshot would later look like the registered file's and a cheap stat
comparison could silently put it back online, losing the change. This module
keeps one invariant instead:

    On a source whose status is not ``changed``, a non-null observed stat is a
    stat of the registered content.

Leaving ``changed`` for ``offline`` or ``changing`` therefore forgets the
snapshot; only a check that hashes the file (which finds the change again) can
record a new one. There is no separate registered modified time in the schema,
so a source with no snapshot is never put back online from a stat alone.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from ..models import SourceFile

STATUSES_THAT_FORGET_A_CHANGED_SNAPSHOT = frozenset({"offline", "changing"})


def set_location_status(source: SourceFile, status: str) -> None:
    """Store ``status``, forgetting a changed file's stat when leaving ``changed``."""
    if source.location_status == "changed" and status in STATUSES_THAT_FORGET_A_CHANGED_SNAPSHOT:
        source.observed_size = None
        source.observed_mtime_ns = None
    source.location_status = status
    forget_recent_stats(source.path)


def snapshot_matches_registered(
    *,
    status: str | None,
    observed_size: int | None,
    observed_mtime_ns: int | None,
    registered_size: int | None,
    size: int,
    mtime_ns: int,
) -> bool:
    """True when ``(size, mtime_ns)`` equals the stored stat of the registered content.

    Holds only for a source not marked ``changed`` whose snapshot exists and
    agrees with the registered size; anything else needs a hashing check.
    """
    if status == "changed":
        return False
    if observed_size is None or observed_mtime_ns is None:
        return False
    if registered_size is not None and observed_size != registered_size:
        return False
    return observed_size == size and observed_mtime_ns == mtime_ns


def stat_matches_registered(source: SourceFile, stat: os.stat_result) -> bool:
    return snapshot_matches_registered(
        status=source.location_status,
        observed_size=source.observed_size,
        observed_mtime_ns=source.observed_mtime_ns,
        registered_size=source.size,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )


def stat_or_none(path: str | os.PathLike[str]) -> os.stat_result | None:
    try:
        return os.stat(path)
    except (OSError, ValueError):
        return None


# Spec 132.3 P5: opening an analysis checks the same network sources once per
# saved plot, each a round trip to the share. A network stat asked for while
# one for the same path is in flight, or within RECENT_STAT_SECONDS of its
# answer, shares that answer. Any status change, source check or source update
# forgets it, so the reuse only spans one opening.
RECENT_STAT_SECONDS = 5.0
NETWORK_STAT_WORKERS = 8

_recent_lock = threading.Lock()
_recent_stats: dict[str, tuple[Future, list[float | None]]] = {}
_stat_pools: dict[str, ThreadPoolExecutor] = {}


def _pool(key: str) -> ThreadPoolExecutor:
    """The stat pool of one share or drive (review L5).

    A hung share then holds only its own threads: badge checks of files on
    other shares never queue behind its stuck stats. Called with
    ``_recent_lock`` held.
    """
    root = os.path.splitdrive(key)[0] or key[:1]
    pool = _stat_pools.get(root)
    if pool is None:
        pool = ThreadPoolExecutor(max_workers=NETWORK_STAT_WORKERS, thread_name_prefix="source-stat")
        _stat_pools[root] = pool
    return pool


def recent_network_stat(path: str) -> Future:
    """A future for ``stat_or_none(path)``, shared with recent askers of the same path.

    A stat stuck on an unreachable share keeps being shared until it ends,
    rather than queueing another behind it.
    """
    key = os.path.normcase(str(path))
    now = time.monotonic()
    with _recent_lock:
        entry = _recent_stats.get(key)
        if entry is not None:
            future, answered_at = entry
            if answered_at[0] is None or now - answered_at[0] <= RECENT_STAT_SECONDS:
                return future
        answered: list[float | None] = [None]
        future = _pool(key).submit(stat_or_none, path)
        _recent_stats[key] = (future, answered)
        if len(_recent_stats) > 4096:
            for old in [k for k, (f, at) in _recent_stats.items() if at[0] is not None][:2048]:
                _recent_stats.pop(old, None)

    def mark_answered(_future: Future) -> None:
        answered[0] = time.monotonic()

    future.add_done_callback(mark_answered)
    return future


def forget_recent_stats(path: str | None = None) -> None:
    """Forget shared stats: one path's, or all (a source check or update)."""
    with _recent_lock:
        if path is None:
            _recent_stats.clear()
        else:
            _recent_stats.pop(os.path.normcase(str(path)), None)
