"""Bounded process-local knowledge of confirmed canonical source rejection.

Only concrete invalid/unsupported adapter outcomes belong here. A failed cache write,
network request, cancelled preview or absence of complete cycles is not a source
rejection. Cheap header inspection remains header-only, but cannot contradict a
semantic rejection already established for this exact on-disk identity.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import os
from pathlib import Path
import threading

from .source_format_errors import SourceFormatError, source_rejection_kind
from .source_error_messages import source_error_message
from .source_paths import display_source_path, resolved_source_io_path

MAX_REJECTIONS = 1024


@dataclass(frozen=True)
class FileIdentity:
    path: str
    size: int
    mtime_ns: int
    ctime_ns: int
    inode: int


@dataclass(frozen=True)
class SourceRejection:
    identity: FileIdentity
    error: str
    kind: str
    diagnostic: str


_rejections: OrderedDict[str, SourceRejection] = OrderedDict()
_aliases: dict[str, str] = {}
_rejection_aliases: dict[str, set[str]] = {}
_lock = threading.Lock()


def _key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(display_source_path(path)))


def file_identity(path: str | Path) -> FileIdentity | None:
    try:
        resolved = resolved_source_io_path(path, strict=True)
        stat = resolved.stat()
        return FileIdentity(_key(resolved), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    except (OSError, RuntimeError, ValueError):
        return None


def _drop_rejection_locked(path_key: str) -> None:
    _rejections.pop(path_key, None)
    for alias in _rejection_aliases.pop(path_key, set()):
        if _aliases.get(alias) == path_key:
            _aliases.pop(alias, None)


def _forget_alias_locked(alias: str) -> None:
    path_key = _aliases.pop(alias, None)
    if path_key is None:
        return
    aliases = _rejection_aliases.get(path_key)
    if aliases is None:
        return
    aliases.discard(alias)
    if not aliases:
        _drop_rejection_locked(path_key)


def _remember_alias_locked(alias: str, path_key: str) -> None:
    previous = _aliases.get(alias)
    if previous is not None and previous != path_key:
        _forget_alias_locked(alias)
    _aliases[alias] = path_key
    _rejection_aliases.setdefault(path_key, set()).add(alias)


def remember_rejection(path: str | Path, before: FileIdentity | None, error: SourceFormatError) -> None:
    kind = source_rejection_kind(error)
    if kind is None or before is None or file_identity(path) != before:
        return
    value = SourceRejection(before, source_error_message(path, error)[:1000] or "This source cannot be read.",
                            kind, str(error).strip()[:2000])
    with _lock:
        _drop_rejection_locked(before.path)
        _rejections[before.path] = value
        _rejections.move_to_end(before.path)
        _rejection_aliases[before.path] = set()
        # Keep the caller's cheap lexical lookup and the resolved identity key
        # together. No alias resolution is needed for an unrelated lookup miss.
        _remember_alias_locked(before.path, before.path)
        _remember_alias_locked(_key(path), before.path)
        while len(_rejections) > MAX_REJECTIONS:
            oldest, _ = next(iter(_rejections.items()))
            _drop_rejection_locked(oldest)


def remember_staged_rejection(original: str | Path, fingerprint, error: SourceFormatError) -> None:
    """Remember a staging-copy rejection for its original source (Spec 128).

    The copied bytes are the original's only while it keeps the fingerprint
    the copy was verified against, so a changed original is not marked.
    """
    if source_rejection_kind(error) is None:
        return
    current = file_identity(original)
    if current is None or (current.size, current.mtime_ns) != (fingerprint.size, fingerprint.mtime_ns):
        return
    remember_rejection(original, current, error)


def clear_staged_success(original: str | Path) -> None:
    """Forget a rejection after a staging copy of ``original`` parsed.

    Reads nothing while no rejection is remembered at all, so a network source
    costs no extra round trip in the ordinary case. Otherwise it matches like
    ``clear_success``, including by the resolved identity of another spelling.
    """
    with _lock:
        if not _rejections:
            return
    clear_success(original, file_identity(original))


def known_rejection(path: str | Path) -> SourceRejection | None:
    key = _key(path)
    with _lock:
        path_key = _aliases.get(key)
        value = _rejections.get(path_key) if path_key is not None else None
    # Most calls take no extra stat, including large indexed search pages.
    if value is None:
        return None
    current = file_identity(path)
    with _lock:
        # Another parse may have replaced this entry or rebound the lexical
        # alias while identity was checked outside the lock.
        if _aliases.get(key) != path_key or _rejections.get(path_key) is not value:
            return None
        if current != value.identity:
            _drop_rejection_locked(path_key)
            return None
        _rejections.move_to_end(path_key)
    return value


def clear_success(path: str | Path, identity: FileIdentity | None) -> None:
    if identity is None:
        return
    with _lock:
        # The resolved identity is authoritative even when this successful
        # parse used a new lexical alias that was never recorded as a rejection.
        path_key = identity.path
        value = _rejections.get(path_key)
        if value is None or value.identity != identity:
            path_key = _aliases.get(_key(path))
            value = _rejections.get(path_key) if path_key is not None else None
        if value is not None and value.identity == identity:
            _drop_rejection_locked(path_key)


def clear() -> None:
    with _lock:
        _rejections.clear()
        _aliases.clear()
        _rejection_aliases.clear()


def reset_for_tests() -> None:
    """Forget every remembered rejection, as a new process starts (test workers, Spec 134)."""
    with _lock:
        _rejections.clear()
        _aliases.clear()
        _rejection_aliases.clear()
