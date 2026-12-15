"""Background-automation pause state (source monitor, cache warmup and search indexing)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..models import AppSetting

PAUSE_KEY = "automation_paused_until"
MAX_PAUSE_MINUTES = 7 * 24 * 60

# Spec 138.5 U4: the background threads ask about the pause twice a second. They
# read the stored deadline once per library state (``library_generation``: any
# commit, or a change of the database files) and otherwise compare the clock.
_cache_lock = threading.Lock()
_cached_until: tuple[tuple, datetime | None] | None = None
_pause_listeners: list[Callable[[], None]] = []


def _get(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))


def _parse_until(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def pause_state(db: Session) -> dict:
    """Return the current pause state. Expiry is implicit from the timestamp."""
    until = _parse_until(_get(db, PAUSE_KEY))
    now = datetime.now(timezone.utc)
    if until is None or until <= now:
        return {"paused": False, "paused_until": None, "seconds_remaining": None}
    remaining = max(0, int((until - now).total_seconds()))
    return {
        "paused": True,
        "paused_until": until.isoformat(),
        "seconds_remaining": remaining,
    }


def is_paused(db: Session) -> bool:
    return bool(pause_state(db)["paused"])


def set_pause(db: Session, minutes: int | None) -> dict:
    """Pause for `minutes` from now, or resume when minutes is None/0."""
    if minutes is None or int(minutes) <= 0:
        _set(db, PAUSE_KEY, None)
        db.commit()
        _pause_changed()
        return pause_state(db)
    safe = max(1, min(int(minutes), MAX_PAUSE_MINUTES))
    until = datetime.now(timezone.utc) + timedelta(minutes=safe)
    _set(db, PAUSE_KEY, until.isoformat())
    db.commit()
    _pause_changed()
    return pause_state(db)


def add_pause_listener(listener: Callable[[], None]) -> None:
    """Call ``listener`` (for example a thread's ``Event.set``) after every pause write."""
    with _cache_lock:
        if listener not in _pause_listeners:
            _pause_listeners.append(listener)


def remove_pause_listener(listener: Callable[[], None]) -> None:
    with _cache_lock:
        if listener in _pause_listeners:
            _pause_listeners.remove(listener)


def _pause_changed() -> None:
    global _cached_until
    with _cache_lock:
        _cached_until = None
        listeners = list(_pause_listeners)
    for listener in listeners:
        listener()


def reset_for_tests() -> None:
    global _cached_until
    with _cache_lock:
        _cached_until = None
        _pause_listeners.clear()


def _default_factory():
    from ..db import SessionLocal

    return SessionLocal


def library_key(session_factory) -> tuple:
    """Changes whenever the factory's database may have changed (``library_generation``)."""
    from . import library_generation

    bind = getattr(session_factory, "kw", {}).get("bind")
    path = getattr(getattr(bind, "url", None), "database", None)
    return (id(bind), *library_generation.database_key(path))


def cached_paused_until(session_factory=None) -> datetime | None:
    """The stored pause deadline, read from the database only when the library changed."""
    global _cached_until
    factory = session_factory or _default_factory()
    key = library_key(factory)  # Taken before reading, so a write during the read is not hidden.
    with _cache_lock:
        if _cached_until is not None and _cached_until[0] == key:
            return _cached_until[1]
    with factory() as db:
        until = _parse_until(_get(db, PAUSE_KEY))
    with _cache_lock:
        _cached_until = (key, until)
    return until


def is_paused_cached(session_factory=None) -> bool:
    """``is_paused`` for background threads: no database read while nothing changed."""
    until = cached_paused_until(session_factory)
    return until is not None and until > datetime.now(timezone.utc)
