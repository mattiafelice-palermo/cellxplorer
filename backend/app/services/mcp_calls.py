"""In-flight MCP tool calls: events, progress and cancellation (Spec 126.13).

The bridge gives every ``tools/call`` an opaque ``call_id``. While the call runs, the backend
publishes events for it (progress, "this call waits for an approval the client may show itself")
that the bridge long-polls, and the bridge can cancel it. Cancelling a call wakes whatever it is
waiting for and withdraws what it queued: its pending approval, its queued figure, its
background calculation. Each of those registers a hook here when it starts waiting.

All state is in memory and bounded. Nothing here decides an approval or touches the library.
"""

from __future__ import annotations

import contextvars
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

CALL_ID = re.compile(r"^[A-Za-z0-9_-]{8,100}$")
MAX_EVENTS = 200
MAX_CALLS = 200
MAX_TOMBSTONES = 200
KEEP_DONE_SECONDS = 60.0
# One call may run about this long before a bridge gives up (the bridge's call timeout is 180 s).
CALL_BUDGET_SECONDS = 175.0
# The one deadline of a call that changes something: the approval wait and every preparation wait share it,
# so the action is never started after the bridge (180 s) has given up on the call (Spec 126.17).
CALL_DEADLINE_SECONDS = 150.0

_cond = threading.Condition()
_calls: "dict[str, Call]" = {}
# A cancel that arrives before its call has registered (the bridge cancels in parallel with its POST).
_tombstones: "OrderedDict[str, float]" = OrderedDict()
_clock: Callable[[], float] = time.monotonic

CURRENT: "contextvars.ContextVar[Call | None]" = contextvars.ContextVar("mcp_current_call", default=None)
# Event-loop waiters of events_waiting (Spec 138.4 M4): (loop, future), woken with the threads.
_async_waiters: "list[tuple[Any, Any]]" = []


def _notify_locked() -> None:
    _cond.notify_all()
    waiters = _async_waiters[:]
    _async_waiters.clear()
    for loop, future in waiters:
        try:
            loop.call_soon_threadsafe(_wake, future)
        except RuntimeError:  # that loop has closed
            pass


def _wake(future: Any) -> None:
    if not future.done():
        future.set_result(None)


class CallCancelled(Exception):
    """The client cancelled the call; nothing further may be applied."""


class Call:
    def __init__(
        self,
        call_id: str,
        session_id: str,
        client_name: str | None,
        *,
        elicitation: bool = False,
        progress: bool = False,
        client_id: str | None = None,
    ):
        self.call_id = call_id
        self.client_id = client_id
        # Replaces real library names by labels in text sent to the client (Spec 126.14); None when names are shown.
        self.scrub: Callable[[str], str] | None = None
        self.session_id = session_id
        self.client_name = client_name
        # May the client be asked to show approvals itself? (Client support and the app setting.)
        self.elicitation = elicitation
        # Did the client send a progress token? Events are only kept when someone will read them.
        self.wants_progress = progress
        self.started = _clock()
        self.cancelled = False
        self.done = False
        self.finished_at: float | None = None
        self.events: list[dict] = []
        self.seq = 0
        self.progress_value = 0.0
        self._hooks: "dict[int, Callable[[], None]]" = {}
        self._hook_ids = 0

    # -------------------------------------------------------------- budget

    def elapsed(self) -> float:
        return _clock() - self.started

    def budget_left(self, reserve: float = 0.0) -> float:
        """Seconds of the bridge's 180 s call budget still unused, less ``reserve``."""
        return max(0.0, CALL_BUDGET_SECONDS - self.elapsed() - reserve)

    def deadline_left(self) -> float:
        """Seconds until the call's one deadline (``CALL_DEADLINE_SECONDS`` after it started)."""
        return max(0.0, CALL_DEADLINE_SECONDS - self.elapsed())

    # -------------------------------------------------------------- hooks

    def add_hook(self, hook: Callable[[], None]) -> int:
        """Register what to do if the call is cancelled; runs at once when it already was."""
        with _cond:
            self._hook_ids += 1
            hook_id = self._hook_ids
            self._hooks[hook_id] = hook
            already = self.cancelled
        if already:
            _run_hook(hook)
        return hook_id

    def remove_hook(self, hook_id: int) -> None:
        with _cond:
            self._hooks.pop(hook_id, None)

    def check(self) -> None:
        if self.cancelled:
            raise CallCancelled()


def _run_hook(hook: Callable[[], None]) -> None:
    try:
        hook()
    except Exception:  # a failing hook must not stop the others
        import logging

        logging.getLogger(__name__).exception("MCP call cancel hook failed")


def set_clock_for_tests(clock: Callable[[], float] | None) -> None:
    global _clock
    _clock = clock or time.monotonic


def reset_for_tests() -> None:
    with _cond:
        _calls.clear()
        _tombstones.clear()
        _notify_locked()
    set_clock_for_tests(None)


def current() -> "Call | None":
    return CURRENT.get()


def valid_id(call_id: str | None) -> bool:
    return bool(call_id and CALL_ID.match(call_id))


def _purge_locked() -> None:
    cutoff = _clock() - KEEP_DONE_SECONDS
    for call_id in [c.call_id for c in _calls.values() if c.done and (c.finished_at or 0) < cutoff]:
        del _calls[call_id]
    while len(_calls) > MAX_CALLS:
        oldest = min(_calls.values(), key=lambda c: c.started)
        del _calls[oldest.call_id]


def open_call(
    call_id: str | None,
    session_id: str,
    client_name: str | None,
    *,
    elicitation: bool = False,
    progress: bool = False,
    client_id: str | None = None,
) -> "Call | None":
    """Register a call; ``None`` when the bridge sent no usable ID (an older bridge or a direct caller)."""
    if not valid_id(call_id):
        return None
    with _cond:
        _purge_locked()
        call = Call(
            str(call_id), session_id, client_name, elicitation=elicitation, progress=progress, client_id=client_id
        )
        if _tombstones.pop(call.call_id, None) is not None:
            call.cancelled = True
        _calls[call.call_id] = call
        _notify_locked()
        return call


def close_call(call: "Call | None") -> None:
    if call is None:
        return
    with _cond:
        call.done = True
        call.finished_at = _clock()
        _append_locked(call, {"type": "done"})
        _notify_locked()


def get(call_id: str) -> "Call | None":
    with _cond:
        _purge_locked()
        return _calls.get(call_id)


# --------------------------------------------------------------------- events


def _append_locked(call: Call, event: dict) -> None:
    call.seq += 1
    call.events.append({**event, "seq": call.seq})
    overflow = len(call.events) - MAX_EVENTS
    if overflow > 0:
        del call.events[:overflow]


def emit(call: "Call | None", event: dict) -> None:
    if call is None:
        return
    with _cond:
        _append_locked(call, event)
        _notify_locked()


def progress(call: "Call | None", message: str, completed: float | None = None, total: float | None = None) -> None:
    """A progress event. The value always increases, as MCP requires."""
    if call is None or not call.wants_progress or call.done:
        return
    with _cond:
        value = float(completed) if completed is not None and completed > call.progress_value else call.progress_value + 1.0
        call.progress_value = value
        text = call.scrub(str(message)) if call.scrub is not None else str(message)
        event: dict[str, Any] = {"type": "progress", "progress": value, "message": text[:200]}
        if total is not None and total >= value:
            event["total"] = float(total)
        _append_locked(call, event)
        _notify_locked()


def events_after(call_id: str, after: int, wait_seconds: float) -> dict:
    """Events with ``seq > after``, waiting up to ``wait_seconds`` for one (a long poll)."""
    deadline = _clock() + max(0.0, wait_seconds)
    with _cond:
        while True:
            call = _calls.get(call_id)
            if call is None:
                return {"state": "unknown", "events": [], "done": False, "cancelled": False}
            fresh = [dict(e) for e in call.events if e["seq"] > after]
            if fresh or call.done:
                return {"state": "known", "events": fresh, "done": call.done, "cancelled": call.cancelled}
            remaining = deadline - _clock()
            if remaining <= 0:
                return {"state": "known", "events": [], "done": False, "cancelled": False}
            _cond.wait(min(remaining, 1.0))


async def events_waiting(call_id: str, after: int, wait_seconds: float) -> dict:
    """``events_after`` for an event loop: waits on a future, holding no thread (Spec 138.4 M4)."""
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, wait_seconds)
    while True:
        future = loop.create_future()
        with _cond:
            reply = events_after(call_id, after, 0)
            if reply["events"] or reply["done"] or reply["state"] == "unknown":
                return reply
            remaining = deadline - loop.time()
            if remaining <= 0:
                return reply
            _async_waiters.append((loop, future))
        try:
            await asyncio.wait_for(future, remaining)
        except asyncio.TimeoutError:
            pass
        finally:
            with _cond:
                if (loop, future) in _async_waiters:
                    _async_waiters.remove((loop, future))


# --------------------------------------------------------------- cancellation


def cancel(call_id: str, session_id: str | None = None) -> bool:
    """Cancel a call; True when a running call was cancelled or the cancel was remembered.

    A cancel for a call that has not registered yet is remembered, so a cancel that overtakes its
    own request still stops it. A call of another session is not touched.
    """
    with _cond:
        call = _calls.get(call_id)
        if call is None:
            if not valid_id(call_id):
                return False
            _tombstones[call_id] = _clock()
            while len(_tombstones) > MAX_TOMBSTONES:
                _tombstones.popitem(last=False)
            return True
        if session_id is not None and call.session_id != session_id:
            return False
        if call.done or call.cancelled:
            return False
        call.cancelled = True
        _append_locked(call, {"type": "cancelled"})
        hooks = list(call._hooks.values())
        _notify_locked()
    for hook in hooks:
        _run_hook(hook)
    return True


def cancel_session(session_id: str) -> int:
    """Cancel every running call of a session (the bridge went away)."""
    with _cond:
        ids = [c.call_id for c in _calls.values() if c.session_id == session_id and not c.done]
    return sum(1 for call_id in ids if cancel(call_id, session_id))


def cancel_all() -> int:
    """The connection was turned off: stop every running call."""
    with _cond:
        ids = [c.call_id for c in _calls.values() if not c.done]
    return sum(1 for call_id in ids if cancel(call_id))


def active_count() -> int:
    with _cond:
        return sum(1 for c in _calls.values() if not c.done)
