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

from ..models import SourceFile

STATUSES_THAT_FORGET_A_CHANGED_SNAPSHOT = frozenset({"offline", "changing"})


def set_location_status(source: SourceFile, status: str) -> None:
    """Store ``status``, forgetting a changed file's stat when leaving ``changed``."""
    if source.location_status == "changed" and status in STATUSES_THAT_FORGET_A_CHANGED_SNAPSHOT:
        source.observed_size = None
        source.observed_mtime_ns = None
    source.location_status = status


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
