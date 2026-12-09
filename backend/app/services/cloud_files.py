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


# Spec 131 E: nothing downloads an online-only file without the user's say.
# Settings → File search → **Download without asking** is stored on the server
# so folder tracking and the AI connection, which have no dialog to ask in,
# follow it too. Off by default.
AUTO_DOWNLOAD_SETTING_KEY = "online_only_auto_download"
ONLINE_ONLY_ERROR_KIND = "online_only"


def auto_download_enabled(db: Any | None = None) -> bool:
    """Whether **Download without asking** is on; any failure to read it means off."""
    from ..models import AppSetting

    try:
        if db is not None:
            row = db.get(AppSetting, AUTO_DOWNLOAD_SETTING_KEY)
            return row is not None and row.value == "1"
        from ..db import SessionLocal

        with SessionLocal() as session:
            row = session.get(AppSetting, AUTO_DOWNLOAD_SETTING_KEY)
            return row is not None and row.value == "1"
    except Exception:
        return False


def set_auto_download(db: Any, value: bool) -> None:
    from ..models import AppSetting

    row = db.get(AppSetting, AUTO_DOWNLOAD_SETTING_KEY)
    text = "1" if value else "0"
    if row is None:
        db.add(AppSetting(key=AUTO_DOWNLOAD_SETTING_KEY, value=text))
    else:
        row.value = text


def format_download_size(size: int | float | None) -> str:
    """The same KB/MB/GB wording as the import dialog (``formatImportBytes``)."""
    try:
        amount = float(size or 0)
    except (TypeError, ValueError):
        amount = 0.0
    amount = round(amount) if amount >= 0 else 0
    if amount < 1024:
        return f"{int(amount)} B"
    units = ["KB", "MB", "GB", "TB"]
    unit = -1
    while amount >= 1024 and unit < len(units) - 1:
        amount /= 1024
        unit += 1
    text = f"{amount:.0f}" if amount >= 10 else f"{amount:.1f}".removesuffix(".0")
    return f"{text} {units[unit]}"


def online_only_refusal_text(filename: str, size: int | float | None) -> str:
    return (
        f"{filename} is stored online only (OneDrive or SharePoint, {format_download_size(size)}). "
        "Reading it would download it to this computer, so it was not read. Download it first "
        "(Always keep on this device), or turn on Download without asking in Settings → File search."
    )
