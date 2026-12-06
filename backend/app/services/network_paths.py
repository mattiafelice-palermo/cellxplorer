"""Whether a source path is on a network location (Spec 128 decision 3).

Two questions, kept apart on purpose:

- ``is_unc_path`` decides by text alone: a UNC name in any slash spelling. It
  opens nothing, so it is safe before an AI client's approval (Spec 126.17).
- ``is_network_path`` also recognises a mapped network drive through
  ``GetDriveTypeW``. That is a local query of the drive table, not network I/O.
  The import paths use it to pick the network-only behaviour of Spec 128:
  bounded thread pools for registration and staging copies for cache builds.

``treat_as_network`` is the test and profiling seam: it classifies a local
folder as a network location, so tests can exercise the network code path on
temporary files.
"""
from __future__ import annotations

import ntpath
import os
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

DRIVE_REMOTE = 4

_seam_lock = threading.Lock()
_seam_roots: list[str] = []


def windows_drive_type(drive_root: str) -> int | None:
    if os.name != "nt":
        return None
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(str(drive_root)))
    except (OSError, AttributeError, ValueError):
        return None


def is_unc_path(path: str | os.PathLike) -> bool:
    """A network location in any slash spelling, decided by text on the normalised path."""
    text = str(path).strip().replace("/", chr(92))
    return text.startswith(chr(92) * 2) or ntpath.normpath(text).startswith(chr(92) * 2)


def _seam_key(path: str | os.PathLike) -> str:
    text = str(path).replace("/", "\\")
    if text[:8].upper() == "\\\\?\\UNC\\":
        text = "\\\\" + text[8:]
    elif text.startswith(("\\\\?\\", "\\\\.\\")):
        text = text[4:]
    return ntpath.normcase(ntpath.normpath(text)).rstrip("\\")


def _seam_match(path: str | os.PathLike) -> bool:
    with _seam_lock:
        roots = tuple(_seam_roots)
    if not roots:
        return False
    key = _seam_key(path)
    return any(key == root or key.startswith(root + "\\") for root in roots)


def is_network_path(path: str | os.PathLike, *, drive_type=None) -> bool:
    """UNC names, extended-length UNC names and mapped network drives.

    ``drive_type`` lets a caller keep its own patchable drive-type lookup.
    """
    if _seam_match(path):
        return True
    lookup = drive_type or windows_drive_type
    raw = str(path)
    if raw.startswith(("\\\\", "//")):
        if os.name == "nt" and len(raw) >= 6 and raw[1:4] in ("\\?\\", "\\.\\", "//?/", "//./"):
            if raw[4:8].upper() == "UNC\\":
                return True
            drive_root = raw[4:7]
            return len(drive_root) == 3 and drive_root[1] == ":" and lookup(drive_root) == DRIVE_REMOTE
        return True
    if os.name == "nt":
        drive = Path(raw).drive
        if len(drive) == 2 and drive[1] == ":":
            return lookup(f"{drive}\\") == DRIVE_REMOTE
    return False


def any_network_path(paths: Iterable[str | os.PathLike | None]) -> bool:
    return any(path and is_network_path(path) for path in paths)


@contextmanager
def treat_as_network(root: str | os.PathLike) -> Iterator[None]:
    """Classify ``root`` and everything below it as a network location (tests, profiling)."""
    key = _seam_key(root)
    with _seam_lock:
        _seam_roots.append(key)
    try:
        yield
    finally:
        with _seam_lock:
            _seam_roots.remove(key)
