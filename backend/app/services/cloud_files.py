"""Spec 129 I: cloud-only placeholders from OneDrive, SharePoint and other
Windows Cloud Files providers.

A placeholder lists like a normal file, with its real size and modified time,
but its bytes stay in the cloud. Reading any of them makes Windows download the
whole file. ``os.stat`` and ``os.scandir`` report the attributes below without
touching the bytes, so these checks never trigger a download.

Findings recorded in Spec 129: on the owner's machine almost every OneDrive
file carries ``RECALL_ON_DATA_ACCESS``; none carried ``RECALL_ON_OPEN`` or
``OFFLINE``. Hydrating ("Always keep on this device") or freeing up space
changes only these attributes and the pinned/unpinned bits, never the size or
the modified time.
"""
from __future__ import annotations

import os
from typing import Any

FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_PINNED = 0x80000
FILE_ATTRIBUTE_UNPINNED = 0x100000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000

CLOUD_ONLY_ATTRIBUTES = (
    FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_OFFLINE
)


def attributes_cloud_only(attributes: int | None) -> bool:
    return bool((attributes or 0) & CLOUD_ONLY_ATTRIBUTES)


def stat_cloud_only(value: Any) -> bool:
    """True when a ``stat`` result (or ``DirEntry.stat()``) is a cloud-only placeholder."""
    return attributes_cloud_only(getattr(value, "st_file_attributes", 0))


def path_cloud_only(path: str | os.PathLike[str]) -> bool:
    """Stat-only check; a missing or unreadable path is not cloud-only."""
    try:
        return stat_cloud_only(os.stat(path))
    except OSError:
        return False
