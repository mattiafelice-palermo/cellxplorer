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
from dataclasses import dataclass, field
from typing import Any

from . import mcp_calls, mcp_sessions

WAIT_SECONDS = 60.0
# While the AI client shows the question itself, the call waits longer (Spec 126.19): 140 s for the
# 60 s wait, always inside the call deadline. A factor, so a shorter wait scales with it.
ELICITED_WAIT_FACTOR = 140.0 / 60.0
PENDING_TTL_SECONDS = 10 * 60
MAX_PENDING_PER_SESSION = 5
MAX_PENDING_TOTAL = 20

DECISIONS = ("once", "category", "all", "deny")
# What the AI client's own prompt may answer (Review 2 R2-F1): a client key must never be able to
# grant itself a session or category; those grants come from the app window only.
CLIENT_DECISIONS = ("once", "deny")

# Outcomes of ``await_decision``.
RUN = "run"
DENIED = "denied"
PENDING = "pending"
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
    # The AI client was asked to show it too (Spec 126.13); only then may the client answer it.
    elicited: bool = False
    answered_via: str | None = None  # "app" | "client"
    # A task-bound approval is for one revision of that task; it is withdrawn when the task moves on.
    task_id: str | None = None
    task_revision: int | None = None
    cancel_reason: str | None = None
    # Real names and paths for the card in CellXplorer; never sent to the assistant or the client (Spec 126.17).
    details: list[str] = field(default_factory=list)
    # What the assistant accepts on the scientist's behalf, one line each; the card shows it in full, above the details.
    accepted: list[str] = field(default_factory=list)
    # IDs (with a hash of the message) of the confirmation findings the card showed (server side only): the handler runs only with these.
    shown_findings: list[str] | None = None
    # Spec 126.18: answered once (an always-ask tool such as delete_analysis); never a grant.
    once_only: bool = False
    # Spec 126.19: lines for the client's own question (no paths; labels when names are hidden).
    client_details: list[str] = field(default_factory=list)
    # The client's question was closed without an answer; the card in CellXplorer stays.
    client_dismissed: bool = False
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
        f"Too many approvals are waiting in CellXplorer (at most {MAX_PENDING_PER_SESSION} per "
        f"client session and {MAX_PENDING_TOTAL} overall). Ask the scientist to answer them in "
        "Activity Center → AI activity."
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
    ask_client: bool = True,
    client_details: list[str] | None = None,
    supersede_key: str | None = None,
) -> tuple[str, Approval | None]:
    """Wait for the scientist's answer to a call; ``(outcome, approval)``.

    ``run`` consumes a one-time approval. A repeat call with the same tool and
    arguments joins the approval that is already waiting (or already answered)
    instead of creating another one. A cancelled ``call`` (Spec 126.13) stops
    waiting at once and withdraws the approval when it was the last to wait.

    Spec 126.19: ``ask_client`` false keeps the question in CellXplorer only. A new approval with a
    ``supersede_key`` withdraws the session's waiting approvals of the same tool and key whose
    binding differs (the target changed). While the client shows the question the call waits up to
    ``WAIT_SECONDS * ELICITED_WAIT_FACTOR``; a question dismissed there ends the wait (``PENDING``).
    """
    wait = WAIT_SECONDS if wait_seconds is None else wait_seconds
    started = time.monotonic()
    if call is not None:
        wait = min(wait, call.deadline_left())  # the call's one deadline is shared with the preparation waits
    deadline = started + wait
    hook_id = call.add_hook(_wake) if call is not None else None
    announced: Approval | None = None
    timed_out = False
    try:
        with _cond:
            while True:
                _purge_locked()
                if call is not None and call.cancelled:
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
                        once_only=once_only,
                        client_details=list(client_details or []),
                        supersede_key=supersede_key,
                    )
                    if supersede_key is not None:
                        _supersede_locked(approval)
                    _approvals[approval.approval_id] = approval
                approval.waiters += 1
                try:
                    # An approval that accepts findings is answered in CellXplorer only: the client's prompt cannot show them.
                    if (
                        call is not None
                        and call.elicitation
                        and ask_client
                        and not approval.accepted
                        and approval.state == "pending"
                        and announced is not approval
                    ):
                        # The client may show it too; whichever answer arrives first wins.
                        approval.elicited = True
                        approval.client_dismissed = False
                        announced = approval
                        scrub = call.scrub or (lambda text: text)
                        mcp_calls.emit(
                            call,
                            {
                                "type": "approval_wait",
                                "approval_id": approval.approval_id,
                                "tool": approval.tool,
                                "category": approval.category,
                                # The client is the provider's software: it sees labels, the app real names.
                                "summary": scrub(approval.summary),
                                "once_only": approval.once_only,
                                "reason": approval.reason,
                                # The consequences for the client's question (Spec 126.19); never the card's details.
                                **(
                                    {"consequences": [scrub(line) for line in approval.client_details]}
                                    if approval.client_details
                                    else {}
                                ),
                            },
                        )
                        # The scientist is being asked in the conversation: give them longer to answer.
                        longer = (WAIT_SECONDS if wait_seconds is None else wait_seconds) * ELICITED_WAIT_FACTOR
                        if call is not None:
                            longer = min(longer, call.deadline_left() + (time.monotonic() - started))
                        deadline = max(deadline, started + longer)
                    while approval.state == "pending":
                        if call is not None and call.cancelled:
                            return CALL_CANCELLED, approval
                        if announced is approval and approval.client_dismissed:
                            # Closed in the client without an answer: stop waiting; the card stays.
                            timed_out = True
                            return PENDING, approval
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            # Still unanswered: the client's prompt stays valid for a retry of this call.
                            timed_out = True
                            return PENDING, approval
                        _cond.wait(remaining)
                        _purge_locked()
                finally:
                    approval.waiters -= 1
                    if (
                        call is not None
                        and call.cancelled
                        and approval.waiters <= 0
                        and approval.state == "pending"
                    ):
                        # Nobody is left to run it: the card must not stay in the scientist's list.
                        approval.state = "cancelled"
                        _approvals.pop(approval.approval_id, None)
                        _cond.notify_all()
                if call is not None and call.cancelled:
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
        if hook_id is not None and call is not None:
            call.remove_hook(hook_id)
        if announced is not None and call is not None and not timed_out:
            # Answered or withdrawn (a wait that only timed out leaves it pending): the client's prompt can go.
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
    """The client's question was closed without an answer (Spec 126.19): its call stops waiting.

    The approval stays pending, so the scientist can still answer the card in CellXplorer.
    """
    with _cond:
        _purge_locked()
        approval = _approvals.get(approval_id)
        if approval is None or approval.state != "pending" or not approval.elicited or approval.session_id != session_id:
            return False
        approval.client_dismissed = True
        _cond.notify_all()
        return True


def decide(approval_id: str, decision: str, *, via: str = "app", session_id: str | None = None) -> Approval:
    """Record the scientist's answer. Raises ``KeyError`` (unknown) or ``ValueError``.

    ``via="client"`` is the answer typed into the AI client's own prompt (Spec 126.13): it counts
    only for an approval that was offered there, of the same session. The first answer wins; a
    later one finds the approval already answered.
    """
    if decision not in DECISIONS:
        raise ValueError("Unknown decision.")
    if via == "client" and decision not in CLIENT_DECISIONS:
        raise ValueError("The AI client can only answer Allow once or Deny.")
    with _cond:
        _purge_locked()
        approval = _approvals.get(approval_id)
        if approval is None:
            raise KeyError(approval_id)
        if via == "client" and (not approval.elicited or approval.session_id != session_id):
            raise KeyError(approval_id)
        if approval.state != "pending":
            raise ValueError("This approval was already answered or is no longer waiting.")
        if approval.once_only and decision not in ("once", "deny"):
            raise ValueError("This request can only be allowed once or denied.")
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
        approval.answered_via = via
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
                    "details": list(approval.details),
                    "accepted_findings": list(approval.accepted),
                    "once_only": approval.once_only,
                    "reason": approval.reason,
                    "asked_in_client": approval.elicited,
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
    # Calls still running for it (waiting for a figure or a calculation) are stopped too.
    mcp_calls.cancel_session(session_id)
    return ended


def end_client_sessions(client_id: str) -> int:
    """A client key was revoked: its sessions end, their approvals and running calls are cancelled."""
    ids = mcp_sessions.end_client(client_id)
    for session_id in ids:
        cancel_session(session_id)
        mcp_calls.cancel_session(session_id)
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
