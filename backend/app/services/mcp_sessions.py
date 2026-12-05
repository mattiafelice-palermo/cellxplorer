"""In-memory AI client sessions and their approval grants (Spec 126.5, D10).

A session is one running bridge process, that is, one client connection. It
keeps the grants the scientist gave for the rest of the session ("Allow
<category> for this session", "Allow everything for this session") and the
timestamps of its recent create/change calls for the bulk guard. Nothing is
stored in the library database: a restart of CellXplorer, the end of the
bridge, two hours without calls or turning the connection off all end the
grants. The clock is injectable so expiry can be tested without waiting.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from .. import process_identity

CATEGORIES = ("read", "work", "create", "change")
# Categories whose calls count towards the bulk guard.
BULK_CATEGORIES = ("create", "change")

SESSION_IDLE_SECONDS = 2 * 3600
MAX_SESSIONS = 50
# A bridge killed by its client never says goodbye; its process is checked this often (D2).
LIVENESS_INTERVAL_SECONDS = 5.0
BULK_LIMIT = 20
BULK_WINDOW_SECONDS = 10 * 60

_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{8,100}$")

_lock = threading.RLock()
_sessions: dict[str, "Session"] = {}
_clock: Callable[[], float] = time.time
_liveness: Callable[[int, int | None], str] = process_identity.check


def set_clock_for_tests(clock: Callable[[], float] | None) -> None:
    global _clock
    _clock = clock or time.time


def set_liveness_for_tests(check: Callable[[int, int | None], str] | None) -> None:
    global _liveness
    _liveness = check or process_identity.check


def reset_for_tests() -> None:
    with _lock:
        _sessions.clear()
    set_clock_for_tests(None)
    set_liveness_for_tests(None)


def now() -> float:
    return _clock()


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


@dataclass
class Session:
    id: str
    client_name: str | None
    started_at: float
    last_call_at: float
    grants: set[str] = field(default_factory=set)
    grant_all: bool = False
    ended: bool = False
    # Times of the create/change calls that ran, for the bulk guard.
    recent_runs: list[float] = field(default_factory=list)
    # What the client said it can do (Spec 126.13); only booleans, set by the bridge.
    elicitation_form: bool = False
    # The connected client (Spec 126.14); a session belongs to one client and nobody else can use it.
    client_id: str | None = None
    # The bridge process that owns this session (loopback only); None for older bridges and tests.
    bridge_pid: int | None = None
    bridge_started: int | None = None
    # Spec 126.19: the program that started the bridge, as the bridge reports it (lower case, no .exe).
    bridge_parent: str | None = None
    last_liveness_check: float = 0.0

    def covers(self, category: str) -> bool:
        return not self.ended and (self.grant_all or category in self.grants)


class SessionOwnedByAnotherClient(Exception):
    """A session ID that already belongs to a different client key."""


def normalise_id(session_id: str | None, client_name: str | None) -> str:
    """The session ID, or the one anonymous session of this client name.

    Older bridges and direct callers send no ID. An ID that does not look like
    the bridge's own (URL-safe, 8-100 characters) is treated the same way, so
    the ID can always be used in a URL path.
    """
    candidate = (session_id or "").strip()
    if _SESSION_ID.match(candidate):
        return candidate
    digest = hashlib.sha256((client_name or "").strip().encode("utf-8")).hexdigest()[:12]
    return f"anonymous-{digest}"


def _expire_locked() -> list[str]:
    """End sessions idle for two hours; returns their IDs."""
    cutoff = _clock() - SESSION_IDLE_SECONDS
    expired = [s.id for s in _sessions.values() if not s.ended and s.last_call_at < cutoff]
    for session_id in expired:
        _end_locked(_sessions[session_id])
    return expired


def _sweep_dead_bridges() -> None:
    """End sessions whose bridge process is gone, exactly as an explicit end would.

    The check itself runs outside the lock and at most once per interval per session; only a
    clear ``GONE`` ends a session. Cleanup of approvals and calls follows outside the lock.
    """
    current = _clock()
    with _lock:
        due = [
            (s.id, s.bridge_pid, s.bridge_started)
            for s in _sessions.values()
            if not s.ended
            and s.bridge_pid is not None
            and current - s.last_liveness_check >= LIVENESS_INTERVAL_SECONDS
        ]
        for session_id, _pid, _started in due:
            _sessions[session_id].last_liveness_check = current
    gone = []
    for session_id, pid, started in due:
        try:
            verdict = _liveness(pid, started)
        except Exception:
            continue
        if verdict == process_identity.GONE:
            gone.append(session_id)
    if not gone:
        return
    with _lock:
        gone = [i for i in gone if i in _sessions and not _sessions[i].ended]
    if not gone:
        return
    # Imported here: the approval and call modules import this one.
    from . import mcp_approvals

    for session_id in gone:
        mcp_approvals.end_session(session_id)


def _end_locked(session: Session) -> None:
    session.ended = True
    session.grants.clear()
    session.grant_all = False
    session.recent_runs.clear()


def _trim_locked() -> None:
    while len(_sessions) > MAX_SESSIONS:
        ended = [s for s in _sessions.values() if s.ended]
        pool = ended or list(_sessions.values())
        oldest = min(pool, key=lambda s: s.last_call_at)
        del _sessions[oldest.id]


def touch(
    session_id: str | None,
    client_name: str | None,
    elicitation_form: bool | None = None,
    client_id: str | None = None,
    bridge_pid: int | None = None,
    bridge_started: int | None = None,
    bridge_parent: str | None = None,
) -> Session:
    """The live session for a call, created on first use; refreshes its idle time.

    Raises ``SessionOwnedByAnotherClient`` when the session belongs to another client key.
    """
    clean_client = (client_name or "").strip()[:80] or None
    key = normalise_id(session_id, clean_client)
    _sweep_dead_bridges()
    with _lock:
        _expire_locked()
        session = _sessions.get(key)
        if session is None or session.ended:
            current = _clock()
            session = Session(key, clean_client, current, current, client_id=client_id)
            _sessions[key] = session
            _trim_locked()
        elif client_id is not None and session.client_id not in (None, client_id):
            raise SessionOwnedByAnotherClient()
        elif client_id is not None:
            session.client_id = client_id
        session.last_call_at = _clock()
        if clean_client:
            session.client_name = clean_client
        if elicitation_form is not None:
            session.elicitation_form = bool(elicitation_form)
        if bridge_pid is not None:
            session.bridge_pid = bridge_pid
            session.bridge_started = bridge_started
        if bridge_parent is not None:
            session.bridge_parent = bridge_parent.strip().lower()[:64] or None
        return session


def get(session_id: str) -> Session | None:
    _sweep_dead_bridges()
    with _lock:
        _expire_locked()
        return _sessions.get(session_id)


def end(session_id: str) -> bool:
    """End a session and drop its grants; True when a live session was ended."""
    with _lock:
        session = _sessions.get(session_id)
        if session is None or session.ended:
            return False
        _end_locked(session)
        return True


def owned_by(session_id: str, client_id: str | None) -> bool:
    """The session is unknown (nothing to protect) or belongs to ``client_id``."""
    with _lock:
        session = _sessions.get(session_id)
        return session is None or session.client_id in (None, client_id)


def end_client(client_id: str) -> list[str]:
    """End every live session of a client (its key was revoked); returns their IDs."""
    with _lock:
        live = [s.id for s in _sessions.values() if not s.ended and s.client_id == client_id]
        for session_id in live:
            _end_locked(_sessions[session_id])
        return live


def end_all() -> list[str]:
    with _lock:
        live = [s.id for s in _sessions.values() if not s.ended]
        for session_id in live:
            _end_locked(_sessions[session_id])
        return live


def expire_idle() -> list[str]:
    _sweep_dead_bridges()
    with _lock:
        return _expire_locked()


def revoke(session_id: str) -> bool:
    """Drop the grants of a live session (the session itself continues)."""
    with _lock:
        session = _sessions.get(session_id)
        if session is None or session.ended:
            return False
        session.grants.clear()
        session.grant_all = False
        return True


def grant(session_id: str, category: str) -> bool:
    if category not in CATEGORIES or category == "read":
        return False
    with _lock:
        session = _sessions.get(session_id)
        if session is None or session.ended:
            return False
        session.grants.add(category)
        return True


def grant_everything(session_id: str) -> bool:
    with _lock:
        session = _sessions.get(session_id)
        if session is None or session.ended:
            return False
        session.grant_all = True
        return True


# ------------------------------------------------------------------ bulk guard


def _prune_runs_locked(session: Session) -> None:
    cutoff = _clock() - BULK_WINDOW_SECONDS
    session.recent_runs[:] = [at for at in session.recent_runs if at > cutoff]


def bulk_tripped(session: Session) -> bool:
    """The next create/change call would be the 21st within ten minutes."""
    with _lock:
        _prune_runs_locked(session)
        return len(session.recent_runs) >= BULK_LIMIT


def claim_run(session: Session) -> bool:
    """Check the bulk guard and record the run in one step (Review 2 R2-F19).

    False when the guard has tripped (nothing is recorded); concurrent workers cannot overshoot.
    """
    with _lock:
        _prune_runs_locked(session)
        if len(session.recent_runs) >= BULK_LIMIT:
            return False
        session.recent_runs.append(_clock())
        return True


def release_run(session: Session) -> None:
    """Give back the run ``claim_run`` counted for a call that was refused afterwards."""
    with _lock:
        if session.recent_runs:
            session.recent_runs.pop()


def record_run(session: Session) -> None:
    with _lock:
        _prune_runs_locked(session)
        session.recent_runs.append(_clock())


def reset_bulk(session_id: str) -> None:
    with _lock:
        session = _sessions.get(session_id)
        if session is not None:
            session.recent_runs.clear()


# ------------------------------------------------------------------- snapshots


def snapshot() -> list[dict]:
    """Live sessions for the app; no ended ones."""
    _sweep_dead_bridges()
    with _lock:
        _expire_locked()
        rows = []
        for session in sorted(_sessions.values(), key=lambda s: s.last_call_at, reverse=True):
            if session.ended:
                continue
            rows.append(
                {
                    "session_id": session.id,
                    "client_name": session.client_name,
                    "client_id": session.client_id,
                    "started_at": iso(session.started_at),
                    "last_call_at": iso(session.last_call_at),
                    "grants": "all" if session.grant_all else sorted(session.grants),
                }
            )
        return rows
