"""MCP permissions, approvals and session grants (Spec 126.5), asked only in the AI client (Spec 126.20)."""

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config, mcp_bridge
from app.db import get_db
from app.models import ActivityEvent, AppSetting
from app.routers import mcp as mcp_router
from app.services import mcp_approvals, mcp_calls, mcp_clients, mcp_connector, mcp_sessions, mcp_tasks, mcp_tools
from tests.mcp_client_answer import ClientAnswers, call_id, client_call
from tests.test_mcp_connector import ConnectorTestBase, FakeBackend, asgi_request

SESSION = "session-aaaaaaaa"
OTHER = "session-bbbbbbbb"


class Echo(mcp_tools._StrictInput):
    name: str = "x"


def make_tool(category, calls):
    def handler(db, args):
        calls.append(args.name)
        return {"ran": args.name}

    return mcp_tools.ToolSpec(
        "probe_" + category, "d", Echo, handler, read_only=category == "read", category=category,
        describe=lambda args: f"Probe {args.name}",
    )


class ApprovalBase(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.tools = {f"probe_{c}": make_tool(c, self.calls) for c in ("read", "work", "create", "change")}
        patcher = mock.patch.dict(mcp_tools._TOOLS, self.tools)
        patcher.start()
        self.addCleanup(patcher.stop)
        wait = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 0.05)
        wait.start()
        self.addCleanup(wait.stop)
        self.now = [1000.0]
        mcp_sessions.set_clock_for_tests(lambda: self.now[0])
        self.asked = []

    def call(self, category, name="x", session=SESSION, client="Codex", answer=None):
        """A call from a client that shows CellXplorer's question; ``answer`` is the scientist's (Spec 126.20)."""
        with ClientAnswers(answer) as answers:
            result = client_call(self.db, f"probe_{category}", {"name": name}, client, session)
        self.asked = answers.asked
        self.answer_errors = answers.errors
        return result

    def text(self, result):
        return result["content"][0]["text"]

    def waiting(self):
        return [a for a in mcp_approvals._approvals.values() if a.state == "pending"]


class CategoryAndPolicyTests(ApprovalBase):
    def test_every_registered_tool_has_a_category(self):
        for name, spec in mcp_tools._TOOLS.items():
            if name.startswith("probe_"):
                continue
            self.assertIn(spec.category, mcp_sessions.CATEGORIES, name)
            self.assertEqual(spec.category == "read", spec.read_only, name)
            if spec.category != "read":
                self.assertIsNotNone(spec.describe, name)
        expected = {
            "start_task": "work", "update_task": "work", "get_task_values": "work",
            "render_figure": "work", "finish_task": "work", "save_as_new_analysis": "create",
            "start_task_from_analysis": "work",
        }
        for name, category in expected.items():
            self.assertEqual(mcp_tools._TOOLS[name].category, category)
        self.assertIn("approve", mcp_tools._TOOLS["save_as_new_analysis"].description)
        self.assertIn("never in CellXplorer", mcp_tools._TOOLS["save_as_new_analysis"].description)

    def test_defaults_and_validation(self):
        self.assertEqual(mcp_connector.get_policies(self.db), {"work": "allow", "create": "ask", "change": "ask"})
        with self.assertRaises(ValueError):
            mcp_connector.set_connector(self.db, policies={"work": "off"})
        with self.assertRaises(ValueError):
            mcp_connector.set_connector(self.db, policies={"read": "ask"})
        self.assertEqual(mcp_connector.policy_for(self.db, "read"), "allow")

    def test_legacy_allow_save_carries_over_once(self):
        self.db.add(AppSetting(key="mcp.allow_save", value="1"))
        self.db.commit()
        self.assertEqual(mcp_connector.get_policies(self.db)["create"], "allow")
        mcp_connector.set_connector(self.db, policies={"change": "off"})
        self.assertIsNone(self.db.get(AppSetting, "mcp.allow_save"))
        self.assertEqual(mcp_connector.get_policies(self.db), {"work": "allow", "create": "allow", "change": "off"})

    def test_legacy_zero_is_ignored(self):
        self.db.add(AppSetting(key="mcp.allow_save", value="0"))
        self.db.commit()
        self.assertEqual(mcp_connector.get_policies(self.db)["create"], "ask")

    def test_stored_approve_in_client_value_is_ignored(self):
        # Spec 126.20: the old "Approve in the AI client too" switch is gone; asking in the client is the only way.
        self.db.add(AppSetting(key="mcp.approve_in_client", value="0"))
        self.db.commit()
        self.assertNotIn("approve_in_client", mcp_connector.connector_state(self.db))
        self.assertFalse(self.call("create", "a", answer="once")["isError"])
        self.assertEqual(self.calls, ["a"])

    def test_policy_change_is_logged_once(self):
        mcp_connector.set_connector(self.db, policies={"create": "off"})
        mcp_connector.set_connector(self.db, policies={"create": "off"})
        events = [e.action for e in self.db.query(ActivityEvent)]
        self.assertEqual(events, ["mcp_policy_changed"])

    def test_library_info_reports_policies(self):
        result = mcp_tools.call_tool(self.db, "get_library_info", {})
        self.assertEqual(result["structuredContent"]["policies"]["create"], "ask")
        self.assertNotIn("saving_allowed", result["structuredContent"])


class DecisionTests(ApprovalBase):
    def test_read_always_runs(self):
        mcp_connector.set_connector(self.db, policies={"create": "off", "change": "off"})
        self.assertFalse(self.call("read")["isError"])
        self.assertEqual(self.calls, ["x"])
        self.assertEqual(self.asked, [])

    def test_work_allow_runs_and_ask_asks_in_the_client(self):
        self.assertFalse(self.call("work")["isError"])
        self.assertEqual(self.asked, [])
        mcp_connector.set_connector(self.db, policies={"work": "ask"})
        result = self.call("work", "y")
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual([e["category"] for e in self.asked], ["work"])
        self.assertEqual(self.calls, ["x"])

    def test_off_refuses_with_where_to_change_it(self):
        mcp_connector.set_connector(self.db, policies={"create": "off", "change": "off"})
        self.assertEqual(self.text(self.call("create")), "Creating new things is off in Settings → AI connection.")
        self.assertEqual(self.text(self.call("change")), "Changing existing things is off in Settings → AI connection.")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.asked, [])

    def test_allow_policy_runs_without_asking(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        self.assertFalse(self.call("create")["isError"])
        self.assertEqual(self.asked, [])

    def test_the_question_names_the_call(self):
        self.call("create", "one")
        self.assertEqual(len(self.asked), 1)
        event = self.asked[0]
        self.assertEqual(
            {k: event[k] for k in ("tool", "category", "summary", "once_only", "reason")},
            {"tool": "probe_create", "category": "create", "summary": "Probe one", "once_only": False, "reason": "policy"},
        )
        self.assertNotIn("consequences", event)

    def test_an_unanswered_question_is_withdrawn_and_nothing_runs(self):
        result = self.call("create", "one")
        self.assertTrue(result["isError"])
        structured = result["structuredContent"]
        self.assertEqual(
            {k: structured[k] for k in ("state", "client_question", "withdrawn")},
            {"state": "unanswered", "client_question": "timeout", "withdrawn": True},
        )
        self.assertIn("(Probe one) was not answered in time, so nothing ran", self.text(result))
        self.assertIn("repeat the same call once to ask again", self.text(result))
        self.assertNotIn("CellXplorer window", self.text(result))
        self.assertEqual(self.waiting(), [])
        self.assertEqual(mcp_approvals._approvals, {})
        # Nothing is left to answer late: the answer finds no question.
        with self.assertRaises(KeyError):
            mcp_approvals.decide(structured["approval_id"], "once")
        # A repeat asks again, with a new question.
        again = self.call("create", "one", answer="once")
        self.assertFalse(again["isError"])
        self.assertNotEqual(self.asked[0]["approval_id"], structured["approval_id"])
        self.assertEqual(self.calls, ["one"])

    def test_a_dismissed_question_is_withdrawn_at_once(self):
        mcp_approvals.WAIT_SECONDS = 5
        started = time.monotonic()
        result = self.call("create", "d", answer="dismiss")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(result["structuredContent"]["client_question"], "dismissed")
        self.assertIn("was closed without an answer, so nothing ran", self.text(result))
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertEqual(self.calls, [])

    def test_allow_once_runs_once(self):
        self.assertFalse(self.call("create", "w", answer="once")["isError"])
        self.assertEqual(self.calls, ["w"])
        # Once means once: the next call asks again.
        self.assertTrue(self.call("create", "w")["isError"])
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.calls, ["w"])

    def test_answer_while_a_concurrent_call_waits(self):
        mcp_approvals.WAIT_SECONDS = 5
        outcome = {}

        def run():
            with mock.patch.object(mcp_calls, "emit", mcp_calls.emit):
                outcome["result"] = client_call(self.db, "probe_create", {"name": "w"}, "Codex", SESSION)

        thread = threading.Thread(target=run)
        thread.start()
        for _ in range(250):
            if self.waiting():
                break
            time.sleep(0.02)
        mcp_approvals.decide(self.waiting()[0].approval_id, "once", session_id=SESSION)
        thread.join(5)
        self.assertFalse(outcome["result"]["isError"], outcome)
        self.assertEqual(self.calls, ["w"])

    def test_deny(self):
        result = self.call("create", "d", answer="deny")
        self.assertTrue(result["isError"])
        self.assertEqual(
            self.text(result),
            "The scientist declined (answered in this AI client's question): Probe d. "
            "Nothing ran; ask them what they want instead.",
        )
        self.assertEqual(self.calls, [])

    def test_deny_is_noted_in_the_task_action_log(self):
        class WithTask(mcp_tools._StrictInput):
            task_id: str

        tool = mcp_tools.ToolSpec(
            "probe_task", "d", WithTask, lambda db, a: {}, read_only=False, category="change",
            describe=lambda a: "Change the task",
        )
        mcp_tasks.reset_for_tests()
        self.addCleanup(mcp_tasks.reset_for_tests)
        with mock.patch.dict(mcp_tools._TOOLS, {"probe_task": tool}), \
                mock.patch.object(mcp_tasks, "add_action") as add, ClientAnswers("deny"):
            client_call(self.db, "probe_task", {"task_id": "t_1"}, "Codex", SESSION)
        add.assert_called_once_with("t_1", "The scientist declined: Change the task", "failed")

    def test_category_grant_from_the_client_covers_that_category_only(self):
        # Spec 126.20 (reversing Review 2 R2-F1 by owner decision): the client's question grants the session.
        self.assertFalse(self.call("create", "a", answer="category")["isError"])
        self.assertFalse(self.call("create", "b")["isError"])
        self.assertFalse(self.call("create", "c")["isError"])
        self.assertEqual(self.asked, [])
        self.assertTrue(self.call("change", "b")["isError"])
        self.assertEqual(len(self.asked), 1)
        # Another session does not share it.
        self.assertTrue(self.call("create", "b", session=OTHER)["isError"])
        self.assertEqual(self.calls, ["a", "b", "c"])

    def test_everything_is_never_offered(self):
        self.assertNotIn("all", mcp_approvals.DECISIONS)
        result = self.call("create", "a", answer="all")
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(len(self.answer_errors), 1)
        self.assertIsInstance(self.answer_errors[0], ValueError)
        self.assertEqual(self.calls, [])

    def test_a_grant_never_covers_an_off_category(self):
        self.call("change", "a", answer="category")
        mcp_connector.set_connector(self.db, policies={"change": "off", "create": "off"})
        self.assertIn("off in Settings", self.text(self.call("change", "b")))
        self.assertIn("off in Settings", self.text(self.call("create", "b")))

    def test_work_ask_with_session_grant(self):
        mcp_connector.set_connector(self.db, policies={"work": "ask"})
        self.call("work", "a", answer="category")
        self.assertFalse(self.call("work", "b")["isError"])
        self.assertEqual(self.asked, [])

    def test_revoke_removes_grants(self):
        self.call("create", "a", answer="category")
        self.assertFalse(self.call("create", "b")["isError"])
        self.assertTrue(mcp_approvals.revoke_session(SESSION))
        self.assertTrue(self.call("create", "c")["isError"])
        self.assertEqual(len(self.asked), 1)
        self.assertFalse(mcp_sessions.revoke("no-such-session"))

    def test_session_end_cancels_the_waiting_question_and_drops_grants(self):
        mcp_approvals.WAIT_SECONDS = 5
        out = {}
        thread = threading.Thread(target=lambda: out.update(r=client_call(self.db, "probe_create", {"name": "p"}, "Codex", SESSION)))
        thread.start()
        for _ in range(250):
            if self.waiting():
                break
            time.sleep(0.02)
        self.assertTrue(mcp_approvals.end_session(SESSION))
        thread.join(5)
        self.assertTrue(out["r"]["isError"])
        self.assertIn("cancelled", self.text(out["r"]))
        self.assertEqual(self.waiting(), [])
        self.assertFalse(mcp_approvals.end_session(SESSION))

    def test_ended_session_loses_grants(self):
        self.call("create", "a", answer="category")
        mcp_approvals.end_session(SESSION)
        self.assertTrue(self.call("create", "b")["isError"])

    def test_idle_session_expires_after_two_hours(self):
        self.call("create", "a", answer="category")
        self.now[0] += 2 * 3600 - 1
        self.assertFalse(self.call("create", "b")["isError"])  # a call refreshes the idle time
        self.now[0] += 2 * 3600 + 1
        self.assertTrue(self.call("create", "c")["isError"])

    def test_decision_errors(self):
        with self.assertRaises(KeyError):
            mcp_approvals.decide("a_missing", "once")
        with self.assertRaises(ValueError):
            mcp_approvals.decide("x", "maybe")

        def twice(event):
            mcp_approvals.decide(event["approval_id"], "once", session_id=SESSION)
            return "once"

        self.assertFalse(self.call("create", "a", answer=twice)["isError"])
        self.assertEqual(len(self.answer_errors), 1)
        self.assertIn("already answered", str(self.answer_errors[0]))
        self.assertEqual(self.calls, ["a"])

    def test_another_session_cannot_answer(self):
        def foreign(event):
            with self.assertRaises(KeyError):
                mcp_approvals.decide(event["approval_id"], "once", session_id=OTHER)
            return None

        result = self.call("create", "a", answer=foreign)
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(self.calls, [])

    def test_question_limits(self):
        with mock.patch.object(mcp_approvals, "MAX_PENDING_PER_SESSION", 0):
            over = self.call("create", "over")
        self.assertIn("at most 0 per client session", self.text(over))
        self.assertIn("Nothing ran", self.text(over))
        self.assertNotIn("Activity Center", self.text(over))
        self.assertNotIn("structuredContent", over)
        self.assertEqual(self.asked, [])
        with mock.patch.object(mcp_approvals, "MAX_PENDING_TOTAL", 0):
            self.assertIn("0 overall", self.text(self.call("create", "n")))

    def test_calls_without_a_session_share_one_anonymous_session_per_client(self):
        with ClientAnswers("category"):
            client_call(self.db, "probe_create", {"name": "a"}, "Codex")
        with ClientAnswers(None):
            self.assertFalse(client_call(self.db, "probe_create", {"name": "b"}, "Codex")["isError"])
            self.assertTrue(client_call(self.db, "probe_create", {"name": "b"}, "Claude")["isError"])
            # A malformed ID is also anonymous.
            self.assertFalse(client_call(self.db, "probe_create", {"name": "c"}, "Codex", "../x")["isError"])

    def test_session_table_is_bounded_ended_first(self):
        for index in range(mcp_sessions.MAX_SESSIONS + 5):
            mcp_sessions.touch(f"session-{index:08d}", "c")
            self.now[0] += 1
        self.assertLessEqual(len(mcp_sessions._sessions), mcp_sessions.MAX_SESSIONS)


class RefusalTests(ApprovalBase):
    """Spec 126.20: CellXplorer never asks in its own window; a client that cannot ask is refused at once."""

    def setUp(self):
        super().setUp()
        mcp_approvals.WAIT_SECONDS = 5

    def assert_refused(self, result, reason):
        self.assertTrue(result["isError"])
        self.assertEqual(
            result["structuredContent"], {"state": "refused", "reason": reason, "asked_in_client": False, "nothing_ran": True}
        )
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertEqual(self.calls, [])

    def test_a_call_without_a_call_id_is_refused_at_once(self):
        started = time.monotonic()
        with ClientAnswers("once") as answers:
            result = mcp_tools.call_tool(self.db, "probe_create", {"name": "x"}, "Codex", SESSION)
        self.assertLess(time.monotonic() - started, 2)
        self.assert_refused(result, "client_cannot_ask")
        self.assertEqual(answers.asked, [])
        text = self.text(result)
        self.assertIn("Not run: Probe x.", text)
        self.assertIn("did not offer to show CellXplorer's questions", text)
        self.assertIn("the 'Create' setting turned to Allow", text)
        self.assertIn("Nothing ran and nothing is waiting", text)
        self.assertNotIn("Activity Center", text)

    def test_a_client_without_form_elicitation_is_refused(self):
        for category in ("work", "create", "change"):
            mcp_connector.set_connector(self.db, policies={category: "ask"})
            with ClientAnswers("once") as answers:
                result = client_call(self.db, f"probe_{category}", {"name": "x"}, "Codex", SESSION, elicitation_form=False)
            self.assert_refused(result, "client_cannot_ask")
            self.assertEqual(answers.asked, [])

    def test_a_script_bridge_is_refused_in_every_category(self):
        for parent in ("python", "powershell", "cmd", "node"):
            mcp_sessions.touch(SESSION, "Codex", True, bridge_parent=parent)
            for category in ("work", "create", "change"):
                mcp_connector.set_connector(self.db, policies={category: "ask"})
                with ClientAnswers("once") as answers:
                    result = client_call(self.db, f"probe_{category}", {"name": "x"}, "Codex", SESSION)
                self.assert_refused(result, "started_by_script")
                self.assertEqual(answers.asked, [])
                self.assertIn("started by a script or shell", self.text(result))

    def test_allow_still_runs_for_a_client_that_cannot_ask(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        self.assertFalse(mcp_tools.call_tool(self.db, "probe_create", {"name": "x"}, "Codex", SESSION)["isError"])
        self.assertEqual(self.calls, ["x"])

    def test_a_tripped_bulk_guard_does_not_suggest_allow(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        for index in range(mcp_sessions.BULK_LIMIT):
            mcp_tools.call_tool(self.db, "probe_create", {"name": f"n{index}"}, "Codex", SESSION)
        result = mcp_tools.call_tool(self.db, "probe_create", {"name": "over"}, "Codex", SESSION)
        self.assertEqual(result["structuredContent"]["state"], "refused")
        self.assertNotIn("turned to Allow", self.text(result))


class BulkGuardTests(ApprovalBase):
    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, policies={"create": "allow", "change": "allow"})

    def run_calls(self, count, category="create"):
        for index in range(count):
            self.assertFalse(self.call(category, f"n{index}")["isError"], index)
            self.now[0] += 1

    def test_twenty_run_and_the_twenty_first_asks(self):
        self.run_calls(20)
        result = self.call("create", "21")
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(self.asked[0]["reason"], "bulk")
        self.assertIn("many changes in a short time", self.asked[0]["summary"])

    def test_create_and_change_count_together(self):
        self.run_calls(10)
        self.run_calls(10, "change")
        self.assertTrue(self.call("change", "x")["isError"])

    def test_window_passes(self):
        self.run_calls(20)
        self.now[0] += 601
        self.assertFalse(self.call("create", "later")["isError"])

    def test_work_calls_do_not_count(self):
        self.run_calls(25, "work")
        self.assertFalse(self.call("create", "x")["isError"])

    def test_grant_covered_calls_trip_it_and_a_session_grant_resets_it(self):
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        self.call("create", "g", answer="category")  # runs, and counts as the first of twenty
        self.run_calls(19)
        tripped = self.call("create", "t", answer="category")
        self.assertFalse(tripped["isError"])
        self.assertEqual(self.asked[0]["reason"], "bulk")
        self.run_calls(19)
        self.assertEqual(self.call("create", "u")["structuredContent"]["state"], "unanswered")


class RouteTests(ApprovalBase):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        self.app.include_router(mcp_router.router)

        def override():
            yield self.db

        self.app.dependency_overrides[get_db] = override
        mcp_connector.set_connector(self.db, enabled=True)
        self.token = mcp_clients.create_client(self.db, "Default")[1]
        self.db.commit()

    def request(self, method, path, body=None, token=None, headers=None):
        merged = dict(headers or {})
        if token:
            merged["Authorization"] = f"Bearer {token}"
        return asgi_request(self.app, method, path, headers=merged, body=body)

    def tool(self, name, session=SESSION, **extra):
        return self.request(
            "POST", "/api/mcp/tools/call",
            {"name": name, "arguments": {"name": "r"}, "client_name": "Codex", "session_id": session, **extra},
            token=self.token,
        )[2]

    def test_settings_policies_roundtrip_and_validation(self):
        status, _, body = self.request("PUT", "/api/mcp/settings", {"policies": {"change": "off", "work": "ask"}})
        self.assertEqual(status, 200)
        self.assertEqual(body["policies"], {"work": "ask", "create": "ask", "change": "off"})
        self.assertNotIn("allow_save", body)
        self.assertNotIn("approve_in_client", body)
        self.assertEqual(self.request("PUT", "/api/mcp/settings", {"policies": {"work": "off"}})[0], 422)
        self.assertEqual(self.request("PUT", "/api/mcp/settings", {"allow_save": True})[0], 422)
        self.assertEqual(self.request("PUT", "/api/mcp/settings", {"approve_in_client": True})[0], 422)

    def test_nothing_waits_for_an_answer_in_the_window(self):
        # Spec 126.20: no pending list, no count and no decision route in the app.
        self.assertNotIn("pending_approvals", self.request("GET", "/api/mcp/tasks")[2])
        self.assertEqual(self.request("GET", "/api/mcp/approvals")[0], 404)
        self.assertIn(self.request("POST", "/api/mcp/approvals/a_x/decision", {"decision": "once"})[0], (404, 405))
        self.assertFalse(hasattr(mcp_approvals, "pending_list"))
        self.assertFalse(hasattr(mcp_approvals, "pending_count"))
        # A call from a client that cannot ask is refused, not left waiting.
        refused = self.tool("probe_create")
        self.assertEqual(refused["structuredContent"]["state"], "refused")

    def answer_through_route(self, decision):
        mcp_approvals.WAIT_SECONDS = 5
        out = {}
        thread = threading.Thread(
            target=lambda: out.update(r=self.tool("probe_create", call_id=call_id(), elicitation_form=True))
        )
        thread.start()
        for _ in range(250):
            if self.waiting():
                break
            time.sleep(0.02)
        approval_id = self.waiting()[0].approval_id
        status, _, body = self.request(
            "POST", f"/api/mcp/approvals/{approval_id}/client-decision",
            {"decision": decision, "session_id": SESSION}, token=self.token,
        )
        thread.join(5)
        return status, body, out["r"], approval_id

    def test_session_grant_through_the_client_route_and_sessions_list(self):
        status, body, result, approval_id = self.answer_through_route("category")
        self.assertEqual((status, body), (200, {"approval_id": approval_id, "decision": "category"}))
        self.assertFalse(result["isError"])
        status, _, sessions = self.request("GET", "/api/mcp/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(sessions["sessions"][0]["session_id"], SESSION)
        self.assertEqual(sessions["sessions"][0]["grants"], ["create"])
        self.assertIn("sent", sessions["sessions"][0])
        event = self.db.query(ActivityEvent).filter_by(action="mcp_approval").one()
        self.assertEqual(
            event.details,
            {"client": "Default", "tool": "probe_create", "category": "create", "decision": "category", "via": "ai_client"},
        )
        self.assertIn("Probe r", event.message)
        self.assertEqual(self.request("POST", f"/api/mcp/sessions/{SESSION}/revoke", {})[0], 200)
        self.assertEqual(self.request("GET", "/api/mcp/sessions")[2]["sessions"][0]["grants"], [])
        self.assertEqual(self.request("POST", "/api/mcp/sessions/nope/revoke", {})[0], 404)

    def test_client_route_refuses_everything_and_unknown_answers(self):
        self.assertEqual(
            self.request(
                "POST", "/api/mcp/approvals/a_x/client-decision", {"decision": "all", "session_id": SESSION}, token=self.token
            )[0],
            422,
        )
        self.assertEqual(
            self.request(
                "POST", "/api/mcp/approvals/a_x/client-decision", {"decision": "once", "session_id": SESSION}, token=self.token
            )[0],
            404,
        )

    def test_end_route_needs_the_client_key_and_ends_the_session(self):
        self.tool("probe_create")
        self.assertEqual(self.request("POST", f"/api/mcp/sessions/{SESSION}/end", {})[0], 401)
        status, _, body = self.request("POST", f"/api/mcp/sessions/{SESSION}/end", {}, token=self.token)
        self.assertEqual((status, body), (200, {"ended": True}))
        self.assertEqual(self.request("GET", "/api/mcp/sessions")[2], {"sessions": []})

    def test_turning_the_connection_off_ends_sessions(self):
        self.tool("probe_create")
        self.request("PUT", "/api/mcp/settings", {"enabled": False})
        self.assertEqual(self.request("GET", "/api/mcp/sessions")[2], {"sessions": []})


class OriginTests(unittest.TestCase):
    def test_session_routes_refuse_a_foreign_origin(self):
        from app.main import app

        mcp_approvals.reset_for_tests()
        self.addCleanup(mcp_approvals.reset_for_tests)
        for method, path in [
            ("GET", "/api/mcp/sessions"),
            ("POST", "/api/mcp/sessions/s_1/revoke"),
        ]:
            status = asgi_request(
                app, method, path, headers={"Origin": "https://evil.example"}, body={"decision": "once"}
            )[0]
            self.assertEqual(status, 403, path)
        self.assertEqual(
            asgi_request(app, "GET", "/api/mcp/sessions", headers={"Origin": "http://tauri.localhost"})[0], 200
        )


class BridgeSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "mcp" / "connector.json"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"version": 2, "port": 9555}), encoding="utf-8")

    def test_session_id_is_sent_on_every_call_and_is_stable(self):
        backend = FakeBackend((200, {"content": [], "isError": False}))
        bridge = mcp_bridge.Bridge(self.file, backend, client_key="cxk_tok")
        for _ in range(2):
            bridge.tools_call({"name": "get_library_info"})
        ids = {request[3]["session_id"] for request in backend.requests}
        self.assertEqual(ids, {bridge.session_id})
        self.assertGreaterEqual(len(bridge.session_id), 16)
        self.assertNotEqual(bridge.session_id, mcp_bridge.Bridge(self.file, backend).session_id)

    def test_end_call_on_eof(self):
        backend = FakeBackend((200, {"ended": True}))
        bridge = mcp_bridge.Bridge(self.file, backend, client_key="cxk_tok")
        bridge.serve(io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n'), io.StringIO())
        method, url, headers, _, timeout = backend.requests[-1]
        self.assertEqual((method, url), ("POST", f"http://127.0.0.1:9555/api/mcp/sessions/{bridge.session_id}/end"))
        self.assertEqual(headers["Authorization"], "Bearer cxk_tok")
        self.assertLessEqual(timeout, 5)

    def test_end_call_failure_is_silent(self):
        bridge = mcp_bridge.Bridge(self.file, FakeBackend(ConnectionRefusedError()))
        bridge.serve(io.StringIO(""), io.StringIO())  # must not raise


if __name__ == "__main__":
    unittest.main()
