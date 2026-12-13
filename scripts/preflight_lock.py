"""One full preflight at a time on this machine (Spec 134 Part H).

Two full suites at once on one machine double each other's time and made
time-sensitive tests fail under load. ``preflight.py`` and a bare
``run_backend_tests.py`` (the whole suite) take this lock; a second one waits:

    Another preflight is running in C:\\...\\Cellxplorer (process 1234); waiting.

The lock is an OS file lock in the temporary folder, so it is released when its
process ends however it ends. A run of named test modules takes no lock. A child
started by a lock holder inherits ``HELD_ENV`` and does not lock again.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

HELD_ENV = "CELLXPLORER_PREFLIGHT_LOCK_HELD"
PATH_ENV = "CELLXPLORER_PREFLIGHT_LOCK_PATH"  # tests use their own lock file
POLL_SECONDS = 0.5


def lock_path() -> Path:
    override = os.environ.get(PATH_ENV)
    return Path(override) if override else Path(tempfile.gettempdir()) / "cellxplorer-preflight.lock"


def _owner_path(path: Path) -> Path:
    return path.with_name(path.name + ".owner.json")


def _try_lock(handle) -> bool:
    """Lock even an empty file. Windows permits byte-range locks past EOF.

    Never initialize byte zero before acquiring it. Another opener may
    already have locked that range by the time the write is flushed.
    """
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def describe_owner(path: Path) -> str:
    try:
        owner = json.loads(_owner_path(path).read_text(encoding="utf-8"))
        return f"{owner['root']} (process {owner['pid']})"
    except (OSError, ValueError, KeyError, TypeError):
        return "another checkout"


@contextmanager
def preflight_lock(
    root: Path,
    *,
    announce: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    path: Path | None = None,
) -> Iterator[bool]:
    """Hold the machine-wide lock for the block; yields False when a parent already holds it."""
    if os.environ.get(HELD_ENV) == "1":
        yield False
        return
    path = path or lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if not _try_lock(handle):
            announce(f"Another preflight is running in {describe_owner(path)}; waiting.")
            while not _try_lock(handle):
                sleep(POLL_SECONDS)
            announce("The other preflight finished; starting.")
        _owner_path(path).write_text(json.dumps({"root": str(root), "pid": os.getpid()}), encoding="utf-8")
        previous = os.environ.get(HELD_ENV)
        os.environ[HELD_ENV] = "1"
        try:
            yield True
        finally:
            if previous is None:
                os.environ.pop(HELD_ENV, None)
            else:
                os.environ[HELD_ENV] = previous
            try:
                _owner_path(path).unlink()
            except OSError:
                pass
            _unlock(handle)
    finally:
        handle.close()
