"""Approvals for AI tool calls (Spec 126.5, D10; Spec 126.20).

When a create/change/work call needs the scientist's say-so, ``mcp_tools`` asks this module for a
decision. The question is shown only in the AI client's own prompt (MCP form elicitation): the
call emits an ``approval_wait`` event, the bridge asks the client, and the scientist's answer comes
back through the session-bound ``client-decision`` route. CellXplorer itself never asks (owner
decision, Spec 126.20). The call waits up to ``WAIT_SECONDS``; an approval lives only while a call
waits on it, so an unanswered or dismissed question is withdrawn and nothing runs.

All state is in memory. The decision is the only thing that grants anything: nothing here reads a
language model's opinion (D11).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from . import mcp_calls, mcp_sessions

# How long a call waits for the scientist's answer in the client (Spec 126.19/126.20): inside the
# 150 s call deadline.
WAIT_SECONDS = 140.0
# A safety net only: an approval normally ends with the call that waits on it.
PENDING_TTL_SECONDS = 10 * 60
MAX_PENDING_PER_SESSION = 5
MAX_PENDING_TOTAL = 20

DECISIONS = ("once", "category", "deny")
# What the AI client's question offers (Spec 126.20, reversing Review 2 R2-F1 by owner decision):
# once, this category for the session, or deny; never "everything". A one-time approval
# (deletion) offers only once or deny.
CLIENT_DECISIONS = DECISIONS
ONCE_ONLY_DECISIONS = ("once", "deny")

# Outcomes of ``await_decision``.
RUN = "run"
DENIED = "denied"
# Not answered in time, or the question was closed in the client: withdrawn, nothing ran (Spec 126.20).
UNANSWERED = "unanswered"
# The call has no client question to ask with (no call or no form elicitation): refused, nothing waits.
UNASKABLE = "unaskable"
CANCELLED = "cancelled"
LIMIT = "limit"
# The client cancelled the call while it waited (Spec 126.13); the approval was withdrawn.
CALL_CANCELLED = "call_cancelled"
# An identical call already ran with this one-time approval (Spec 126.19); this call did nothing.
DUPLICATE = "duplicate"
# Why an approval was withdrawn without an answer: its task moved to a newer revision.
TASK_CHANGED = "task_changed"
# ... or what the call acts on changed (Spec 126.19), so a newer approval replaced it.
TARGET_CHANGED = "target_changed"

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
    # Calls currently waiting on this approval; a cancelled call withdraws it only when it was the last.
    waiters: int = 0
    # The AI client was asked to show it (Spec 126.13); only then may it be answered.
    elicited: bool = False
    answered_via: str | None = None  # "client"
    # A task-bound approval is for one revision of that task; it is withdrawn when the task moves on.
    task_id: str | None = None
    task_revision: int | None = None
    cancel_reason: str | None = None
    # Real names and paths, kept on the server for the audit trail only; never sent anywhere (Spec 126.17).
    details: list[str] = field(default_factory=list)
    # What the assistant accepts on the scientist's behalf, one line each; the client's question lists them.
    accepted: list[str] = field(default_factory=list)
    # IDs (with a hash of the message) of the confirmation findings the question showed (server side only): the handler runs only with these.
    shown_findings: list[str] | None = None
    # Spec 126.18: answered once (an always-ask tool such as delete_analysis); never a grant.
    once_only: bool = False
    # Spec 126.19: lines for the client's own question (no paths; labels when names are hidden).
    client_details: list[str] = field(default_factory=list)
    # The client's question was closed without an answer: the approval is withdrawn.
    client_dismissed: bool = False
    # Why it ended without an answer: "timeout" or "dismissed" (Spec 126.20).
    unanswered: str | None = None
    # The same call on another state of its target (for a deletion: the analysis); see ``await_decision``.
    supersede_key: str | None = None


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
    # An approval asked for one revision of a task is stale once the task changed (Review 3 R3-F6).
    for approval in [a for a in _approvals.values() if a.state == "pending" and a.task_id]:
        from . import mcp_tasks

        if mcp_tasks.revision_of(approval.task_id) != approval.task_revision:
            approval.state = "cancelled"
            approval.cancel_reason = TASK_CHANGED
            if approval.waiters <= 0:
                _approvals.pop(approval.approval_id, None)
    # A session that ended (idle expiry) cannot answer for its pending requests. A snapshot: the
    # session lookup may end a session whose bridge is gone, which removes answered approvals.
    for approval in list(_approvals.values()):
        if approval.state == "pending":
            session = mcp_sessions.get(approval.session_id)
            if session is None or session.ended:
                approval.state = "cancelled"
    _cond.notify_all()


def _pending_locked() -> list[Approval]:
    return [a for a in _approvals.values() if a.state == "pending"]


def limit_message() -> str:
    return (
        f"Too many questions are already open for the scientist (at most {MAX_PENDING_PER_SESSION} per "
        f"client session and {MAX_PENDING_TOTAL} overall). Nothing ran. Wait for the open ones to be "
        "answered, then repeat this call."
    )


def _wake() -> None:
    with _cond:
        _cond.notify_all()


def await_decision(
    session: mcp_sessions.Session,
    tool: str,
    category: str,
    summary: str,
    arguments_hash: str,
    reason: str,
    wait_seconds: float | None = None,
    call: "mcp_calls.Call | None" = None,
    task: "tuple[str, int | None] | None" = None,
    details: list[str] | None = None,
    shown_findings: list[str] | None = None,
    accepted: list[str] | None = None,
    once_only: bool = False,
    client_details: list[str] | None = None,
    supersede_key: str | None = None,
) -> tuple[str, Approval | None]:
    """Ask the scientist in the AI client and wait for the answer; ``(outcome, approval)``.

    Spec 126.20: the question is only ever shown by the client. A call without a client question
    (no ``call`` or no form elicitation) is ``UNASKABLE`` at once. ``run`` consumes the approval. A
    repeat call with the same tool and arguments while one waits joins it instead of asking again.
    Not answered within the wait, or closed in the client: ``UNANSWERED``, and the approval is
    withdrawn once no call waits on it. A cancelled ``call`` (Spec 126.13) stops waiting at once.
    A new approval with a ``supersede_key`` withdraws the session's waiting approvals of the same
    tool and key whose binding differs (the target changed, Spec 126.19).
    """
    from . import mcp_tasks

    mcp_tasks.flush_writes()  # Spec 138.4 M5: the task file is current before the scientist is asked
    if call is None or not call.elicitation:
        return UNASKABLE, None
    wait = WAIT_SECONDS if wait_seconds is None else wait_seconds
    wait = min(wait, call.deadline_left())  # the call's one deadline is shared with the preparation waits
    deadline = time.monotonic() + wait
    hook_id = call.add_hook(_wake)
    announced: Approval | None = None
    try:
        with _cond:
            while True:
                _purge_locked()
                if call.cancelled:
                    return CALL_CANCELLED, None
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
                        task_id=task[0] if task else None,
                        task_revision=task[1] if task else None,
                        details=list(details or []),
                        shown_findings=list(shown_findings) if shown_findings is not None else None,
                        accepted=list(accepted or []),
                        # A call that accepts findings is answered for that one call only.
                        once_only=once_only or bool(accepted),
                        client_details=list(client_details or []),
                        supersede_key=supersede_key,
                    )
                    if supersede_key is not None:
                        _supersede_locked(approval)
                    _approvals[approval.approval_id] = approval
                approval.waiters += 1
                try:
                    if approval.state == "pending" and announced is not approval:
                        approval.elicited = True
                        announced = approval
                        scrub = call.scrub or (lambda text: text)
                        lines = [*approval.accepted, *approval.client_details]
                        mcp_calls.emit(
                            call,
                            {
                                "type": "approval_wait",
                                "approval_id": approval.approval_id,
                                "tool": approval.tool,
                                "category": approval.category,
                                # The client is the provider's software: it sees labels when names are hidden.
                                "summary": scrub(approval.summary),
                                "once_only": approval.once_only,
                                "reason": approval.reason,
                                # The accepted findings and consequences for the question (Specs 126.19/126.20).
                                **({"consequences": [scrub(line) for line in lines]} if lines else {}),
                            },
                        )
                    while approval.state == "pending":
                        if call.cancelled:
                            return CALL_CANCELLED, approval
                        if approval.client_dismissed:
                            approval.unanswered = "dismissed"
                            return UNANSWERED, approval
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            if approval.unanswered is None:
                                approval.unanswered = "timeout"
                            return UNANSWERED, approval
                        _cond.wait(remaining)
                        _purge_locked()
                finally:
                    approval.waiters -= 1
                    if approval.waiters <= 0 and approval.state == "pending" and (
                        call.cancelled or approval.client_dismissed or time.monotonic() >= deadline
                    ):
                        # Nobody waits on it any more: withdrawn, so a late answer cannot run anything.
                        approval.state = "cancelled"
                        _approvals.pop(approval.approval_id, None)
                        _cond.notify_all()
                if call.cancelled:
                    # Answered just as the call was cancelled: the answer must not apply to a later call.
                    if approval.state != "pending":
                        _approvals.pop(approval.approval_id, None)
                    return CALL_CANCELLED, approval
                if approval.consumed:
                    if approval.once_only:
                        # Allowed once and already used by an identical call: never ask again for it (Spec 126.19).
                        return DUPLICATE, approval
                    continue  # another waiting call took it; look again
                if approval.state == "cancelled":
                    _approvals.pop(approval.approval_id, None)
                    return CANCELLED, approval
                approval.consumed = True
                _approvals.pop(approval.approval_id, None)
                return (RUN if approval.state == "approved" else DENIED), approval
    finally:
        call.remove_hook(hook_id)
        if announced is not None:
            # Answered, withdrawn or given up: the client's prompt can go.
            mcp_calls.emit(call, {"type": "approval_resolved", "approval_id": announced.approval_id})


def _supersede_locked(new: Approval) -> None:
    """Withdraw the session's waiting approvals of the same call on an earlier state of its target."""
    for old in list(_approvals.values()):
        if (
            old.session_id == new.session_id
            and old.tool == new.tool
            and old.supersede_key == new.supersede_key
            and old.args_hash != new.args_hash
            and old.state == "pending"
        ):
            old.state = "cancelled"
            old.cancel_reason = TARGET_CHANGED
            if old.waiters <= 0:
                _approvals.pop(old.approval_id, None)
    _cond.notify_all()


def dismiss_in_client(approval_id: str, session_id: str) -> bool:
    """The client's question was closed without an answer (Spec 126.19): its calls stop waiting
    and the approval is withdrawn (Spec 126.20)."""
    with _cond:
        _purge_locked()
        approval = _approvals.get(approval_id)
        if approval is None or approval.state != "pending" or not approval.elicited or approval.session_id != session_id:
            return False
        approval.client_dismissed = True
        _cond.notify_all()
        return True


def decide(approval_id: str, decision: str, *, session_id: str | None = None) -> Approval:
    """Record the scientist's answer from the client's question. Raises ``KeyError`` or ``ValueError``.

    It counts only for an approval that was asked in the client, of the session given (the route
    always gives one). The first answer wins; a later one finds the approval already answered.
    """
    if decision not in DECISIONS:
        raise ValueError("Unknown decision.")
    with _cond:
        _purge_locked()
        approval = _approvals.get(approval_id)
        if approval is None or not approval.elicited:
            raise KeyError(approval_id)
        if session_id is not None and approval.session_id != session_id:
            raise KeyError(approval_id)
        if approval.state != "pending":
            raise ValueError("This approval was already answered or is no longer waiting.")
        if approval.once_only and decision not in ONCE_ONLY_DECISIONS:
            raise ValueError("This request can only be allowed once or denied.")
        if decision == "deny":
            approval.state = "denied"
        else:
            approval.state = "approved"
            if decision == "category":
                mcp_sessions.grant(approval.session_id, approval.category)
                mcp_sessions.reset_bulk(approval.session_id)
        approval.decision = decision
        approval.answered_via = "client"
        _cond.notify_all()
        return approval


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
    """Take a session's grants away, including a grant just given to a call that has not run yet."""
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
    # Its running calls first: a call waiting for an answer must find itself cancelled
    # when it wakes, not only its question withdrawn.
    mcp_calls.cancel_session(session_id)
    cancel_session(session_id)
    return ended


def end_client_sessions(client_id: str) -> int:
    """A client key was revoked: its sessions end, their approvals and running calls are cancelled."""
    ids = mcp_sessions.end_client(client_id)
    for session_id in ids:
        mcp_calls.cancel_session(session_id)
        cancel_session(session_id)
    return len(ids)


def end_all_sessions() -> None:
    """The connection was turned off."""
    mcp_sessions.end_all()
    mcp_calls.cancel_all()
    with _cond:
        for approval in list(_approvals.values()):
            if approval.state == "pending":
                approval.state = "cancelled"
        _cond.notify_all()
