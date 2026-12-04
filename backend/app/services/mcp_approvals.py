"""Pending approvals for AI tool calls (Spec 126.5, D10).

When a create/change/work call needs the scientist's say-so, ``mcp_tools``
asks this module for a decision. The approval is shown by the app (Activity
Center, header badge, notification) and answered through the app routes. The
waiting call blocks on a condition for up to ``WAIT_SECONDS``; if nobody has
answered, the call returns a "waiting for approval" tool error and the approval
stays for ten minutes, so that an answer given later is applied, once, to the
next call from the same session with the same tool and arguments.

All state is in memory. The decision is the only thing that grants anything:
nothing here reads a language model's opinion (D11).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from . import mcp_sessions

WAIT_SECONDS = 60.0
PENDING_TTL_SECONDS = 10 * 60
MAX_PENDING_PER_SESSION = 5
MAX_PENDING_TOTAL = 20

DECISIONS = ("once", "category", "all", "deny")

# Outcomes of ``await_decision``.
RUN = "run"
DENIED = "denied"
PENDING = "pending"
CANCELLED = "cancelled"
LIMIT = "limit"

_cond = threading.Condition(threading.RLock())
_approvals: dict[str, "Approval"] = {}


@dataclass
class Approval:
    approval_id: str
    session_id: str
    client_name: str | None
    tool: str
    category: str
    summary: str
    args_hash: str
    reason: str  # "policy" (the category asks) or "bulk" (the bulk guard tripped)
    created: float
    state: str = "pending"  # pending | approved | denied | cancelled
    decision: str | None = None
    consumed: bool = False


def reset_for_tests() -> None:
    with _cond:
        _approvals.clear()
        _cond.notify_all()
    mcp_sessions.reset_for_tests()


def args_hash(arguments: Any) -> str:
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _purge_locked() -> None:
    cutoff = mcp_sessions.now() - PENDING_TTL_SECONDS
    for approval_id in [a.approval_id for a in _approvals.values() if a.created < cutoff]:
        approval = _approvals.pop(approval_id)
        if approval.state == "pending":
            approval.state = "cancelled"
    # A session that ended (idle expiry) cannot answer for its pending requests.
    for approval in _approvals.values():
        if approval.state == "pending":
            session = mcp_sessions.get(approval.session_id)
            if session is None or session.ended:
                approval.state = "cancelled"
    _cond.notify_all()


def _pending_locked() -> list[Approval]:
    return [a for a in _approvals.values() if a.state == "pending"]


def limit_message() -> str:
    return (
        f"Too many approvals are waiting in CellXplorer (at most {MAX_PENDING_PER_SESSION} per "
        f"client session and {MAX_PENDING_TOTAL} overall). Ask the scientist to answer them in "
        "Activity Center → AI activity."
    )


def await_decision(
    session: mcp_sessions.Session,
    tool: str,
    category: str,
    summary: str,
    arguments_hash: str,
    reason: str,
    wait_seconds: float | None = None,
) -> tuple[str, Approval | None]:
    """Wait for the scientist's answer to a call; ``(outcome, approval)``.

    ``run`` consumes a one-time approval. A repeat call with the same tool and
    arguments joins the approval that is already waiting (or already answered)
    instead of creating another one.
    """
    deadline = time.monotonic() + (WAIT_SECONDS if wait_seconds is None else wait_seconds)
    with _cond:
        while True:
            _purge_locked()
            approval = next(
                (
                    a
                    for a in _approvals.values()
                    if a.session_id == session.id
                    and a.tool == tool
                    and a.args_hash == arguments_hash
                    and not a.consumed
                    and a.state != "cancelled"
                ),
                None,
            )
            if approval is None:
                pending = _pending_locked()
                if (
                    len(pending) >= MAX_PENDING_TOTAL
                    or sum(1 for a in pending if a.session_id == session.id) >= MAX_PENDING_PER_SESSION
                ):
                    return LIMIT, None
                approval = Approval(
                    approval_id="a_" + secrets.token_urlsafe(10),
                    session_id=session.id,
                    client_name=session.client_name,
                    tool=tool,
                    category=category,
                    summary=summary,
                    args_hash=arguments_hash,
                    reason=reason,
                    created=mcp_sessions.now(),
                )
                _approvals[approval.approval_id] = approval
            while approval.state == "pending":
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return PENDING, approval
                _cond.wait(remaining)
                _purge_locked()
            if approval.consumed:
                continue  # another waiting call took it; look again
            if approval.state == "cancelled":
                _approvals.pop(approval.approval_id, None)
                return CANCELLED, approval
            approval.consumed = True
            _approvals.pop(approval.approval_id, None)
            return (RUN if approval.state == "approved" else DENIED), approval


def decide(approval_id: str, decision: str) -> Approval:
    """Record the scientist's answer. Raises ``KeyError`` (unknown) or ``ValueError``."""
    if decision not in DECISIONS:
        raise ValueError("Unknown decision.")
    with _cond:
        _purge_locked()
        approval = _approvals.get(approval_id)
        if approval is None:
            raise KeyError(approval_id)
        if approval.state != "pending":
            raise ValueError("This approval was already answered or is no longer waiting.")
        if decision == "deny":
            approval.state = "denied"
        else:
            approval.state = "approved"
            if decision == "category":
                mcp_sessions.grant(approval.session_id, approval.category)
                mcp_sessions.reset_bulk(approval.session_id)
            elif decision == "all":
                mcp_sessions.grant_everything(approval.session_id)
                mcp_sessions.reset_bulk(approval.session_id)
        approval.decision = decision
        _cond.notify_all()
        return approval


def pending_count() -> int:
    with _cond:
        _purge_locked()
        return len(_pending_locked())


def pending_list() -> list[dict]:
    with _cond:
        _purge_locked()
        rows = []
        for approval in sorted(_pending_locked(), key=lambda a: a.created):
            rows.append(
                {
                    "approval_id": approval.approval_id,
                    "session_id": approval.session_id,
                    "client_name": approval.client_name,
                    "tool": approval.tool,
                    "category": approval.category,
                    "summary": approval.summary,
                    "reason": approval.reason,
                    "created_at": mcp_sessions.iso(approval.created),
                }
            )
        return rows


def cancel_session(session_id: str) -> int:
    with _cond:
        count = 0
        for approval in list(_approvals.values()):
            if approval.session_id == session_id:
                if approval.state == "pending":
                    approval.state = "cancelled"
                    count += 1
                else:
                    _approvals.pop(approval.approval_id, None)
        _cond.notify_all()
        return count


def revoke_session(session_id: str) -> bool:
    """Take a session's grants away, including grants hidden in answered approvals.

    An approval answered "for this session" after its call stopped waiting stays
    until the next identical call consumes it; without this, that call would
    still run after the scientist revoked the grant. "Allow once" answers stay:
    they cover exactly the one call the scientist saw.
    """
    revoked = mcp_sessions.revoke(session_id)
    with _cond:
        for approval in list(_approvals.values()):
            if (
                approval.session_id == session_id
                and approval.state == "approved"
                and approval.decision in ("category", "all")
            ):
                _approvals.pop(approval.approval_id, None)
        _cond.notify_all()
    return revoked


def end_session(session_id: str) -> bool:
    """End a session: its grants go and its pending approvals are cancelled."""
    ended = mcp_sessions.end(session_id)
    cancel_session(session_id)
    return ended


def end_all_sessions() -> None:
    """The connection was turned off."""
    mcp_sessions.end_all()
    with _cond:
        for approval in list(_approvals.values()):
            if approval.state == "pending":
                approval.state = "cancelled"
        _cond.notify_all()
