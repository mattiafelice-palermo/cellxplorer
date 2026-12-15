"""A cheap "has the library changed?" key for read caches (Spec 138.2 S5, shared with 138.4).

The key combines a process-wide counter with the database files' identity:

- The counter is bumped by every commit made through SQLAlchemy in this
  process, once when the commit starts (engine ``commit`` event) and once after
  it has finished (session ``after_commit``). A reader that takes the key while
  a commit is under way therefore caches under a key that is already stale when
  the commit completes.
- The size and modification time of the database and its WAL file catch
  writers this process does not see: another process, or a raw ``sqlite3``
  connection. Raw writers in this process call ``bump()`` as well.

``PRAGMA data_version`` is not used: it reports only commits made by other
connections, as seen from the connection it runs on, and requests use
different pooled connections.
"""
from __future__ import annotations

import os
import threading
import weakref

from sqlalchemy import event
from sqlalchemy.orm import Session

_lock = threading.Lock()
_generation = 0
_installed: "weakref.WeakSet" = weakref.WeakSet()
_session_listener = False


def bump(*_args) -> None:
    global _generation
    with _lock:
        _generation += 1


def current() -> int:
    with _lock:
        return _generation


def install(engine) -> None:
    """Count commits on ``engine`` and on every ORM session. Safe to call twice."""
    global _session_listener
    with _lock:
        if engine in _installed:
            return
        _installed.add(engine)
        first, _session_listener = not _session_listener, True
    event.listen(engine, "commit", bump)
    if first:
        event.listen(Session, "after_commit", bump)


def tracks(engine) -> bool:
    """Whether commits on ``engine`` are counted."""
    with _lock:
        return engine in _installed


def _file_state(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def database_key(path: str | None) -> tuple:
    """Changes whenever the library database may have changed. Take it before reading."""
    generation = current()
    if not path or path == ":memory:":
        return (generation, path)
    return (generation, path, _file_state(path), _file_state(path + "-wal"))
