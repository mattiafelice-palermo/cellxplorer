"""MCP permissions, approvals and session grants (Spec 126.5)."""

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
from app.services import mcp_approvals, mcp_clients, mcp_connector, mcp_sessions, mcp_tasks, mcp_tools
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

    def call(self, category, name="x", session=SESSION, client="Codex"):
        return mcp_tools.call_tool(self.db, f"probe_{category}", {"name": name}, client, session)

    def text(self, result):
        return result["content"][0]["text"]

    def pending(self):
        return mcp_approvals.pending_list()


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

    def test_work_allow_runs_and_ask_waits(self):
        self.assertFalse(self.call("work")["isError"])
        mcp_connector.set_connector(self.db, policies={"work": "ask"})
        result = self.call("work", "y")
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["state"], "pending")
        self.assertEqual(self.calls, ["x"])

    def test_off_refuses_with_where_to_change_it(self):
        mcp_connector.set_connector(self.db, policies={"create": "off", "change": "off"})
        self.assertEqual(self.text(self.call("create")), "Creating new things is off in Settings → AI connection.")
        self.assertEqual(self.text(self.call("change")), "Changing existing things is off in Settings → AI connection.")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.pending(), [])

    def test_allow_policy_runs_without_asking(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        self.assertFalse(self.call("create")["isError"])
        self.assertEqual(self.pending(), [])

    def test_ask_times_out_to_a_pending_result(self):
        result = self.call("create", "one")
        self.assertTrue(result["isError"])
        self.assertIn("Waiting for approval; nothing ran yet", self.text(result))
        approval_id = result["structuredContent"]["approval_id"]
        rows = self.pending()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["approval_id"], approval_id)
        self.assertEqual(rows[0]["summary"], "Probe one")
        self.assertEqual(rows[0]["category"], "create")
        self.assertEqual(rows[0]["client_name"], "Codex")
        self.assertEqual(mcp_approvals.pending_count(), 1)
        # A repeat of the same call joins the same approval instead of adding one.
        again = self.call("create", "one")
        self.assertEqual(again["structuredContent"]["approval_id"], approval_id)
        self.assertEqual(len(self.pending()), 1)

    def test_decision_while_waiting_allow_once(self):
        outcome = {}
        mcp_approvals.WAIT_SECONDS = 5

        def run():
            outcome["result"] = self.call("create", "w")

        thread = threading.Thread(target=run)
        thread.start()
        for _ in range(100):
            if self.pending():
                break
            time.sleep(0.02)
        mcp_approvals.decide(self.pending()[0]["approval_id"], "once")
        thread.join(5)
        self.assertFalse(outcome["result"]["isError"], outcome)
        self.assertEqual(self.calls, ["w"])
        # Once means once: the next call asks again.
        self.assertTrue(self.call("create", "w")["isError"])

    def test_late_once_applies_to_the_same_args_only_once(self):
        first = self.call("create", "same")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "once")
        other = self.call("create", "different")
        self.assertEqual(other["structuredContent"]["state"], "pending")
        self.assertEqual(self.calls, [])
        ran = self.call("create", "same")
        self.assertFalse(ran["isError"])
        self.assertEqual(self.calls, ["same"])
        self.assertTrue(self.call("create", "same")["isError"])
        self.assertEqual(self.calls, ["same"])

    def test_deny(self):
        first = self.call("create", "d")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "deny")
        result = self.call("create", "d")
        self.assertTrue(result["isError"])
        self.assertEqual(self.text(result), "The scientist declined: Probe d. Nothing ran; ask them what they want instead.")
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
                mock.patch.object(mcp_tasks, "add_action") as add:
            pending = mcp_tools.call_tool(self.db, "probe_task", {"task_id": "t_1"}, "Codex", SESSION)
            mcp_approvals.decide(pending["structuredContent"]["approval_id"], "deny")
            mcp_tools.call_tool(self.db, "probe_task", {"task_id": "t_1"}, "Codex", SESSION)
        add.assert_called_once_with("t_1", "The scientist declined: Change the task", "failed")

    def test_category_grant_covers_that_category_only(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.assertFalse(self.call("create", "b")["isError"])
        self.assertFalse(self.call("create", "c")["isError"])
        self.assertTrue(self.call("change", "b")["isError"])
        # Another session does not share it.
        self.assertTrue(self.call("create", "b", session=OTHER)["isError"])
        self.assertEqual(self.calls, ["b", "c"])

    def test_all_grant_covers_every_configured_category(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "all")
        self.assertFalse(self.call("change", "b")["isError"])
        self.assertFalse(self.call("create", "c")["isError"])
        mcp_connector.set_connector(self.db, policies={"change": "ask"}, enabled=None)
        self.assertFalse(self.call("change", "d")["isError"])

    def test_a_grant_never_covers_an_off_category(self):
        first = self.call("change", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "all")
        mcp_connector.set_connector(self.db, policies={"change": "off", "create": "off"})
        self.assertIn("off in Settings", self.text(self.call("change", "b")))
        self.assertIn("off in Settings", self.text(self.call("create", "b")))

    def test_work_ask_with_session_grant(self):
        mcp_connector.set_connector(self.db, policies={"work": "ask"})
        first = self.call("work", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.assertFalse(self.call("work", "b")["isError"])

    def test_revoke_removes_grants(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.assertFalse(self.call("create", "b")["isError"])
        self.assertTrue(mcp_sessions.revoke(SESSION))
        self.assertTrue(self.call("create", "c")["isError"])
        self.assertFalse(mcp_sessions.revoke("no-such-session"))

    def test_revoke_also_drops_late_session_answers(self):
        # Answered "for this session" after the call stopped waiting: the
        # answer must not run the repeated call once the grant is revoked.
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.assertTrue(mcp_approvals.revoke_session(SESSION))
        repeat = self.call("create", "a")
        self.assertTrue(repeat["isError"])
        self.assertEqual(repeat["structuredContent"]["state"], "pending")

    def test_revoke_keeps_late_allow_once(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "once")
        mcp_approvals.revoke_session(SESSION)
        self.assertFalse(self.call("create", "a")["isError"])

    def test_session_end_cancels_pending_and_drops_grants(self):
        mcp_approvals.WAIT_SECONDS = 5
        out = {}
        thread = threading.Thread(target=lambda: out.update(r=self.call("create", "p")))
        thread.start()
        for _ in range(100):
            if self.pending():
                break
            time.sleep(0.02)
        self.assertTrue(mcp_approvals.end_session(SESSION))
        thread.join(5)
        self.assertTrue(out["r"]["isError"])
        self.assertIn("cancelled", self.text(out["r"]))
        self.assertEqual(self.pending(), [])
        self.assertFalse(mcp_approvals.end_session(SESSION))

    def test_ended_session_loses_grants(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        mcp_approvals.end_session(SESSION)
        self.assertTrue(self.call("create", "b")["isError"])

    def test_idle_session_expires_after_two_hours(self):
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.now[0] += 2 * 3600 - 1
        self.assertFalse(self.call("create", "b")["isError"])  # a call refreshes the idle time
        self.now[0] += 2 * 3600 + 1
        self.assertTrue(self.call("create", "c")["isError"])

    def test_pending_approval_expires_after_ten_minutes(self):
        self.call("create", "a")
        self.now[0] += 601
        self.assertEqual(self.pending(), [])

    def test_decision_errors(self):
        with self.assertRaises(KeyError):
            mcp_approvals.decide("a_missing", "once")
        first = self.call("create", "a")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "once")
        with self.assertRaises(ValueError):
            mcp_approvals.decide(first["structuredContent"]["approval_id"], "once")
        with self.assertRaises(ValueError):
            mcp_approvals.decide("x", "maybe")

    def test_pending_limits(self):
        for index in range(mcp_approvals.MAX_PENDING_PER_SESSION):
            self.assertEqual(self.call("create", f"n{index}")["structuredContent"]["state"], "pending")
        over = self.call("create", "over")
        self.assertIn("at most 5", self.text(over))
        self.assertNotIn("structuredContent", over)
        mcp_approvals.reset_for_tests()
        mcp_sessions.set_clock_for_tests(lambda: self.now[0])
        for index in range(mcp_approvals.MAX_PENDING_TOTAL):
            session = f"session-{index:08d}"
            self.assertEqual(self.call("create", "n", session=session)["structuredContent"]["state"], "pending")
        self.assertIn("20 overall", self.text(self.call("create", "n", session="session-zzzzzzzz")))

    def test_calls_without_a_session_share_one_anonymous_session_per_client(self):
        first = mcp_tools.call_tool(self.db, "probe_create", {"name": "a"}, "Codex")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.assertFalse(mcp_tools.call_tool(self.db, "probe_create", {"name": "b"}, "Codex")["isError"])
        self.assertTrue(mcp_tools.call_tool(self.db, "probe_create", {"name": "b"}, "Claude")["isError"])
        # A malformed ID is also anonymous.
        self.assertFalse(mcp_tools.call_tool(self.db, "probe_create", {"name": "c"}, "Codex", "../x")["isError"])

    def test_session_table_is_bounded_ended_first(self):
        for index in range(mcp_sessions.MAX_SESSIONS + 5):
            mcp_sessions.touch(f"session-{index:08d}", "c")
            self.now[0] += 1
        self.assertLessEqual(len(mcp_sessions._sessions), mcp_sessions.MAX_SESSIONS)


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
        self.assertEqual(result["structuredContent"]["state"], "pending")
        self.assertEqual(self.pending()[0]["reason"], "bulk")
        self.assertIn("many changes in a short time", self.pending()[0]["summary"])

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
        first = self.call("create", "g")
        mcp_approvals.decide(first["structuredContent"]["approval_id"], "category")
        self.run_calls(20)
        tripped = self.call("create", "t")
        self.assertEqual(tripped["structuredContent"]["state"], "pending")
        mcp_approvals.decide(tripped["structuredContent"]["approval_id"], "category")
        self.assertFalse(self.call("create", "t")["isError"])  # consumes the answered request
        self.run_calls(19)
        self.assertEqual(self.call("create", "u")["structuredContent"]["state"], "pending")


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

    def tool(self, name, session=SESSION):
        return self.request(
            "POST", "/api/mcp/tools/call", {"name": name, "arguments": {"name": "r"}, "client_name": "Codex", "session_id": session},
            token=self.token,
        )[2]

    def test_settings_policies_roundtrip_and_validation(self):
        status, _, body = self.request("PUT", "/api/mcp/settings", {"policies": {"change": "off", "work": "ask"}})
        self.assertEqual(status, 200)
        self.assertEqual(body["policies"], {"work": "ask", "create": "ask", "change": "off"})
        self.assertNotIn("allow_save", body)
        self.assertEqual(self.request("PUT", "/api/mcp/settings", {"policies": {"work": "off"}})[0], 422)
        self.assertEqual(self.request("PUT", "/api/mcp/settings", {"allow_save": True})[0], 422)

    def test_tasks_list_carries_pending_approvals(self):
        self.assertEqual(self.request("GET", "/api/mcp/tasks")[2]["pending_approvals"], 0)
        self.tool("probe_create")
        self.assertEqual(self.request("GET", "/api/mcp/tasks")[2]["pending_approvals"], 1)

    def test_approval_flow_through_routes(self):
        pending = self.tool("probe_create")
        approval_id = pending["structuredContent"]["approval_id"]
        status, _, body = self.request("GET", "/api/mcp/approvals")
        self.assertEqual(status, 200)
        self.assertEqual(body["pending"][0]["approval_id"], approval_id)
        self.assertEqual(body["sessions"][0]["session_id"], SESSION)
        self.assertEqual(body["sessions"][0]["grants"], [])
        status, _, _ = self.request("POST", f"/api/mcp/approvals/{approval_id}/decision", {"decision": "category"})
        self.assertEqual(status, 200)
        self.assertEqual(self.request("POST", f"/api/mcp/approvals/{approval_id}/decision", {"decision": "once"})[0], 409)
        self.assertEqual(self.request("POST", "/api/mcp/approvals/a_nope/decision", {"decision": "once"})[0], 404)
        self.assertEqual(self.request("POST", f"/api/mcp/approvals/{approval_id}/decision", {"decision": "bogus"})[0], 422)
        self.assertEqual(self.request("GET", "/api/mcp/approvals")[2]["sessions"][0]["grants"], ["create"])
        self.assertFalse(self.tool("probe_create")["isError"])
        event = self.db.query(ActivityEvent).filter_by(action="mcp_approval").one()
        self.assertEqual(
            event.details, {"client": "Default", "tool": "probe_create", "category": "create", "decision": "category"}
        )
        self.assertIn("Probe r", event.message)
        status, _, _ = self.request("POST", f"/api/mcp/sessions/{SESSION}/revoke", {})
        self.assertEqual(status, 200)
        self.assertEqual(self.request("GET", "/api/mcp/approvals")[2]["sessions"][0]["grants"], [])
        self.assertEqual(self.request("POST", "/api/mcp/sessions/nope/revoke", {})[0], 404)

    def test_end_route_needs_the_client_key_and_ends_the_session(self):
        self.tool("probe_create")
        self.assertEqual(self.request("POST", f"/api/mcp/sessions/{SESSION}/end", {})[0], 401)
        status, _, body = self.request("POST", f"/api/mcp/sessions/{SESSION}/end", {}, token=self.token)
        self.assertEqual((status, body), (200, {"ended": True}))
        self.assertEqual(self.request("GET", "/api/mcp/approvals")[2], {"pending": [], "sessions": []})

    def test_turning_the_connection_off_ends_sessions_and_pending(self):
        self.tool("probe_create")
        self.request("PUT", "/api/mcp/settings", {"enabled": False})
        self.assertEqual(self.request("GET", "/api/mcp/approvals")[2], {"pending": [], "sessions": []})


class OriginTests(unittest.TestCase):
    def test_approval_routes_refuse_a_foreign_origin(self):
        from app.main import app

        mcp_approvals.reset_for_tests()
        self.addCleanup(mcp_approvals.reset_for_tests)
        for method, path in [
            ("GET", "/api/mcp/approvals"),
            ("POST", "/api/mcp/approvals/a_1/decision"),
            ("POST", "/api/mcp/sessions/s_1/revoke"),
        ]:
            status = asgi_request(
                app, method, path, headers={"Origin": "https://evil.example"}, body={"decision": "once"}
            )[0]
            self.assertEqual(status, 403, path)
        self.assertEqual(
            asgi_request(app, "GET", "/api/mcp/approvals", headers={"Origin": "http://tauri.localhost"})[0], 200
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
