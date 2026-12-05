"""Answer CellXplorer's approval questions as the scientist would in the AI client (Spec 126.20).

CellXplorer asks only in the client's own question (MCP form elicitation). In tests the question is
the ``approval_wait`` event a waiting call emits; ``ClientAnswers`` answers it the moment it is
asked, through the same ``mcp_approvals`` functions the ``client-decision`` route uses.

    with ClientAnswers("once") as answers:
        result = client_call(db, "rename_cell", {...}, session_id=SESSION)
    answers.asked  # the approval_wait events, in order

An answer is ``"once"``, ``"category"``, ``"deny"``, ``"dismiss"`` (closed without an answer) or
``None`` (left open: the call waits out ``WAIT_SECONDS``). Give one answer for every question, a
list (one per question; ``None`` once it runs out) or a function of the event.
"""

from __future__ import annotations

import itertools
from typing import Any, Callable
from unittest import mock

from app.services import mcp_approvals, mcp_calls, mcp_tools

_ids = itertools.count(1)


def call_id() -> str:
    return f"c-test-{next(_ids):08d}"


def client_call(
    db,
    name: str,
    arguments: dict | None,
    client_name: str | None = "Codex",
    session_id: str | None = None,
    **kwargs: Any,
) -> dict:
    """A tool call as an asking client makes it: with a call ID and form elicitation."""
    kwargs.setdefault("call_id", call_id())
    kwargs.setdefault("elicitation_form", True)
    return mcp_tools.call_tool(db, name, arguments, client_name, session_id, **kwargs)


class ClientAnswers:
    def __init__(self, answer: "str | list | Callable[[dict], str | None] | None" = "once"):
        self.answer = list(answer) if isinstance(answer, list) else answer
        self.asked: list[dict] = []
        self.errors: list[Exception] = []
        self._patch = None

    def _next(self, event: dict) -> "str | None":
        if callable(self.answer):
            return self.answer(event)
        if isinstance(self.answer, list):
            return self.answer.pop(0) if self.answer else None
        return self.answer

    def __enter__(self) -> "ClientAnswers":
        original = mcp_calls.emit

        def emit(call, event):
            original(call, event)
            if call is None or event.get("type") != "approval_wait":
                return
            self.asked.append(event)
            answer = self._next(event)
            try:
                if answer == "dismiss":
                    mcp_approvals.dismiss_in_client(event["approval_id"], call.session_id)
                elif answer is not None:
                    mcp_approvals.decide(event["approval_id"], answer, session_id=call.session_id)
            except (KeyError, ValueError) as error:
                # Kept for the test to inspect (e.g. "category" on a one-time approval); the call waits on.
                self.errors.append(error)

        self._patch = mock.patch.object(mcp_calls, "emit", emit)
        self._patch.start()
        return self

    def __exit__(self, *exc) -> None:
        self._patch.stop()
