"""Review 3: timed-out approval waits, task revisions during approval, sent-record ownership (Spec 126)."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.services import mcp_approvals, mcp_calls, mcp_connector, mcp_sessions, mcp_tasks, mcp_tools
from tests import test_mcp_tasks as tasks_base
from tests.mcp_client_answer import client_call

SA, SB = "session-aaaaaaaa", "session-bbbbbbbb"


def text_of(result):
    return " ".join(str(item.get("text", "")) for item in result.get("content", []))


def as_client(db, client, session, tool, **arguments):
    return mcp_tools.call_tool(db, tool, arguments, client, session, client_id=f"id-{client}")


class TimedOutWaitTests(unittest.TestCase):
    def setUp(self):
        mcp_calls.reset_for_tests()
        mcp_approvals.reset_for_tests()
        self.addCleanup(mcp_calls.reset_for_tests)
        self.addCleanup(mcp_approvals.reset_for_tests)
        self.session = mcp_sessions.touch(SA, "Codex", True, None)

    def types(self, call):
        return [e["type"] for e in mcp_calls.events_after(call.call_id, 0, 0)["events"]]

    def test_a_wait_that_timed_out_withdraws_its_question_and_the_retry_asks_again(self):
        # Spec 126.20 (replacing Review 3 R3-F3's "the card stays, so do not close the prompt"): an
        # approval lives only while its call waits, so a timed-out wait closes the client's prompt.
        call = mcp_calls.open_call("call-r3f30001", SA, "Codex", elicitation=True)
        outcome, approval = mcp_approvals.await_decision(
            self.session, "probe", "work", "Probe", "h1", "policy", wait_seconds=0.05, call=call
        )
        self.assertEqual(outcome, mcp_approvals.UNANSWERED)
        self.assertEqual(approval.unanswered, "timeout")
        self.assertEqual(self.types(call), ["approval_wait", "approval_resolved"])
        self.assertEqual(mcp_approvals._approvals, {})
        # The retry asks a new question and announces it again.
        retry = mcp_calls.open_call("call-r3f30002", SA, "Codex", elicitation=True)
        outcome2, approval2 = mcp_approvals.await_decision(
            self.session, "probe", "work", "Probe", "h1", "policy", wait_seconds=0.05, call=retry
        )
        self.assertEqual(outcome2, mcp_approvals.UNANSWERED)
        self.assertNotEqual(approval2.approval_id, approval.approval_id)
        self.assertEqual(self.types(retry), ["approval_wait", "approval_resolved"])

    def test_an_answered_wait_still_announces_the_resolution(self):
        call = mcp_calls.open_call("call-r3f30003", SA, "Codex", elicitation=True)
        import threading

        result = {}

        def wait():
            result["r"] = mcp_approvals.await_decision(
                self.session, "probe", "work", "Probe", "h2", "policy", wait_seconds=5, call=call
            )

        thread = threading.Thread(target=wait)
        thread.start()
        deadline = __import__("time").monotonic() + 5
        while not mcp_approvals._approvals and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        approval_id = next(iter(mcp_approvals._approvals))
        mcp_approvals.decide(approval_id, "once", session_id=self.session.id)
        thread.join(5)
        self.assertEqual(result["r"][0], mcp_approvals.RUN)
        self.assertIn("approval_resolved", self.types(call))


class TaskRevisionApprovalTests(tasks_base.TasksBase):
    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})
        mcp_calls.reset_for_tests()
        self.addCleanup(mcp_calls.reset_for_tests)

    def test_a_task_that_changed_during_the_wait_is_not_run_and_stale_approvals_are_withdrawn(self):
        task = self.start()
        task_id = task["task_id"]
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        # The scientist answers "Allow once" while a concurrent call changes the task.
        def answering(*args, **kwargs):
            tasks_base.call(self.db, "update_task", task_id=task_id, expected_revision=1, settings={"cycle_end": 20})
            return mcp_approvals.RUN, None

        with mock.patch.object(mcp_approvals, "await_decision", answering):
            # From a client that shows CellXplorer's question (Spec 126.20); another one is refused before any wait.
            result = client_call(
                self.db, "save_as_new_analysis", {"task_id": task_id, "title": "T", "request_id": "request-0100"}, "Codex", SA
            )
        self.assertTrue(result["isError"])
        self.assertIn("changed while waiting for approval", text_of(result))
        self.assertEqual(mcp_tasks.get_task(task_id, touch=False)["revision"], 2)

    def test_a_waiting_approval_of_an_old_revision_is_withdrawn_when_the_task_changes(self):
        task = self.start()
        task_id = task["task_id"]
        session = mcp_sessions.touch(SA, "Codex", True, None)
        call = mcp_calls.open_call("call-r3f60001", session.id, "Codex", elicitation=True)
        approval_ids = []
        import threading

        def ask():
            approval_ids.append(
                mcp_approvals.await_decision(
                    session, "save_as_new_analysis", "create", "Save", "hh", "policy", wait_seconds=5, task=(task_id, 1),
                    call=call,
                )
            )

        def waiting():
            return [a for a in mcp_approvals._approvals.values() if a.state == "pending"]

        thread = threading.Thread(target=ask)
        thread.start()
        deadline = __import__("time").monotonic() + 5
        while not waiting() and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        self.assertEqual(len(waiting()), 1)
        approval_id = waiting()[0].approval_id
        tasks_base.call(self.db, "update_task", task_id=task_id, expected_revision=1, settings={"cycle_end": 20})
        # An "Allow once" for the old revision is refused, and the waiting call ends at once.
        started = __import__("time").monotonic()
        with self.assertRaises(ValueError):
            mcp_approvals.decide(approval_id, "once", session_id=session.id)
        thread.join(5)
        self.assertLess(__import__("time").monotonic() - started, 4)
        self.assertEqual(waiting(), [])
        outcome, approval = approval_ids[0]
        self.assertEqual(outcome, mcp_approvals.CANCELLED)
        self.assertEqual(approval.cancel_reason, mcp_approvals.TASK_CHANGED)
        self.assertEqual(mcp_approvals._approvals, {})

    def test_a_refused_call_after_the_claim_gives_its_bulk_slot_back(self):
        task = self.start()
        session = mcp_sessions.touch(SA, "Codex", None, None)
        before = len(session.recent_runs)
        with mock.patch.object(mcp_tasks, "is_held", side_effect=[False, True]):
            result = mcp_tools.call_tool(
                self.db, "save_as_new_analysis",
                {"task_id": task["task_id"], "title": "T", "request_id": "request-0101"}, "Codex", SA,
            )
        self.assertTrue(result["isError"])
        self.assertEqual(len(session.recent_runs), before)


class SentRecordOwnerTests(tasks_base.TasksBase):
    def test_another_clients_refused_or_read_call_is_not_recorded_on_the_task(self):
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})
        started = as_client(
            self.db, "A", SA, "start_task", title="Mine", samples=self.samples(), settings={"cycle_end": 10}
        )["structuredContent"]
        task_id = started["task_id"]
        before = len(mcp_tasks.sent_record(task_id)["entries"])
        refused = as_client(self.db, "B", SB, "get_task_values", task_id=task_id)
        self.assertTrue(refused["isError"])
        self.assertEqual(len(mcp_tasks.sent_record(task_id)["entries"]), before)
        self.assertFalse(as_client(self.db, "A", SA, "get_task", task_id=task_id)["isError"])
        self.assertEqual(len(mcp_tasks.sent_record(task_id)["entries"]), before + 1)


if __name__ == "__main__":
    unittest.main()
