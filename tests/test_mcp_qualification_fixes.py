"""Defects found while qualifying Spec 126 on the installed test build (2026-12-05)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", tempfile.mkdtemp(prefix="cellxplorer-qualification-"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.models import AppSetting  # noqa: E402
from app import process_identity  # noqa: E402
from app.services import (  # noqa: E402
    mcp_approvals, mcp_calls, mcp_clients, mcp_connector, mcp_families, mcp_sessions, mcp_task_tools, mcp_tasks,
)
from tests.test_mcp_connector import ConnectorTestBase  # noqa: E402
from tests.test_mcp_family_tasks import FamilyBase, call, structured  # noqa: E402
from tests.test_mcp_time_capacity import TimeCapacityBase  # noqa: E402


class LegacySavingSwitchTests(ConnectorTestBase):
    """A library that used the 126.4 saving switch could not change any policy afterwards."""

    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, enabled=True)
        self.db.add(AppSetting(key=mcp_connector.LEGACY_ALLOW_SAVE_KEY, value="1"))
        self.db.commit()

    def test_changing_every_policy_after_the_legacy_switch_is_one_clean_write(self):
        state = mcp_connector.set_connector(
            self.db, policies={"work": "allow", "create": "allow", "change": "allow"}
        )
        self.db.commit()
        self.assertEqual(state["policies"], {"work": "allow", "create": "allow", "change": "allow"})
        self.assertIsNone(self.db.get(AppSetting, mcp_connector.LEGACY_ALLOW_SAVE_KEY))
        rows = self.db.query(AppSetting).filter(AppSetting.key == mcp_connector.POLICY_KEYS["create"]).count()
        self.assertEqual(rows, 1)

    def test_the_legacy_switch_still_becomes_the_create_policy(self):
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        self.db.commit()
        self.assertEqual(mcp_connector.get_policies(self.db)["create"], "allow")


class ClientListWriteTests(ConnectorTestBase):
    def test_two_clients_created_in_one_session_are_one_row(self):
        mcp_clients.create_client(self.db, "First")
        mcp_clients.create_client(self.db, "Second")
        self.db.commit()
        names = [client["name"] for client in mcp_clients.list_clients(self.db)]
        self.assertEqual(names, ["First", "Second"])


class DeadBridgeTests(ConnectorTestBase):
    """D2: a bridge killed by its client never says goodbye; its session must not stay active."""

    def setUp(self):
        super().setUp()
        mcp_sessions.reset_for_tests()
        self.addCleanup(mcp_sessions.reset_for_tests)
        self.now = 1000.0
        mcp_sessions.set_clock_for_tests(lambda: self.now)
        self.verdicts: dict[int, str] = {}
        mcp_sessions.set_liveness_for_tests(lambda pid, started: self.verdicts.get(pid, process_identity.ALIVE))

    def open(self, session_id, pid=None):
        return mcp_sessions.touch(session_id, "Codex", client_id="c1", bridge_pid=pid, bridge_started=5 if pid else None)

    def test_a_dead_bridge_ends_its_session_and_withdraws_its_approval(self):
        session = self.open("session-dead-1", 4242)
        # The question is asked in the client (Spec 126.20): the call shows it through form elicitation.
        call = mcp_calls.open_call("call-dead-0001", session.id, "Codex", elicitation=True)
        self.addCleanup(mcp_calls.close_call, call)
        outcome: list = []
        waiter = threading.Thread(
            target=lambda: outcome.append(
                mcp_approvals.await_decision(
                    session, "create_analysis", "create", "Make a thing", "h1", "ask", 20, call=call
                )
            )
        )
        waiter.start()
        self.addCleanup(waiter.join, 5)

        def waiting():
            return [a for a in mcp_approvals._approvals.values() if a.state == "pending"]

        for _ in range(100):
            if waiting():
                break
            time.sleep(0.02)
        self.assertEqual(len(waiting()), 1)
        self.assertEqual(len(mcp_sessions.snapshot()), 1)
        self.verdicts[4242] = process_identity.GONE
        self.now += mcp_sessions.LIVENESS_INTERVAL_SECONDS + 1
        withdraw = mcp_approvals.cancel_session

        def withdraw_and_let_the_call_answer(session_id):
            withdrawn = withdraw(session_id)
            waiter.join(5)  # The waiting call wakes before anything else happens.
            return withdrawn

        with mock.patch.object(mcp_approvals, "cancel_session", withdraw_and_let_the_call_answer):
            self.assertEqual(mcp_sessions.snapshot(), [])
        waiter.join(5)
        self.assertFalse(waiter.is_alive(), "the waiting call stops waiting")
        self.assertEqual(outcome[0][0], mcp_approvals.CALL_CANCELLED)
        self.assertEqual(waiting(), [])
        self.assertEqual(mcp_approvals._approvals, {})

    def test_a_live_bridge_and_a_session_without_pid_stay(self):
        self.open("session-live-1", 4243)
        self.open("session-old-01")
        self.verdicts[4243] = process_identity.ALIVE
        self.now += 60
        self.assertEqual(len(mcp_sessions.snapshot()), 2)

    def test_an_unknown_verdict_or_a_failing_check_never_ends_a_session(self):
        self.open("session-unk-01", 4244)
        self.verdicts[4244] = process_identity.UNKNOWN
        self.now += 60
        self.assertEqual(len(mcp_sessions.snapshot()), 1)
        mcp_sessions.set_liveness_for_tests(lambda pid, started: 1 / 0)
        self.now += 60
        self.assertEqual(len(mcp_sessions.snapshot()), 1)

    def test_a_bridge_found_dead_while_approvals_are_checked_does_not_break_the_answer(self):
        # Answering looks up each waiting request's session; that lookup may end another session
        # whose bridge is gone, which removes that session's answered approvals.
        self.open("session-dead-2", 4246)
        live = self.open("session-live-2", 4247)
        with mcp_approvals._cond:
            mcp_approvals._approvals["a-answered"] = mcp_approvals.Approval(
                "a-answered", "session-dead-2", "Codex", "rename_cell", "change", "Rename", "h2",
                "policy", self.now, state="approved", decision="once", elicited=True,
            )
            mcp_approvals._approvals["a-pending"] = mcp_approvals.Approval(
                "a-pending", live.id, "Codex", "create_analysis", "create", "Make", "h3",
                "policy", self.now, elicited=True,
            )
        self.verdicts[4246] = process_identity.GONE
        self.now += mcp_sessions.LIVENESS_INTERVAL_SECONDS + 1
        answered = mcp_approvals.decide("a-pending", "once", session_id=live.id)
        self.assertEqual((answered.approval_id, answered.state), ("a-pending", "approved"))
        self.assertNotIn("a-answered", mcp_approvals._approvals)
        self.assertEqual(list(mcp_approvals._approvals), ["a-pending"])
        self.assertEqual([s["session_id"] for s in mcp_sessions.snapshot()], [live.id])

    def test_the_check_is_throttled(self):
        calls = []
        mcp_sessions.set_liveness_for_tests(lambda pid, started: calls.append(pid) or process_identity.ALIVE)
        self.open("session-thr-01", 4245)
        for _ in range(5):
            mcp_sessions.snapshot()
        self.assertEqual(len(calls), 1)
        self.now += mcp_sessions.LIVENESS_INTERVAL_SECONDS + 1
        mcp_sessions.snapshot()
        self.assertEqual(len(calls), 2)

    def test_a_really_killed_process_ends_the_session(self):
        mcp_sessions.set_liveness_for_tests(None)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(child.kill)
        started = process_identity.start_token(child.pid)
        mcp_sessions.touch("session-real-01", "Codex", client_id="c1", bridge_pid=child.pid, bridge_started=started)
        self.assertEqual(process_identity.check(child.pid, started), process_identity.ALIVE)
        self.assertEqual(len(mcp_sessions.snapshot()), 1)
        child.kill()
        child.wait()
        self.now += mcp_sessions.LIVENESS_INTERVAL_SECONDS + 1
        self.assertEqual(mcp_sessions.snapshot(), [])

    @unittest.skipUnless(sys.platform == "win32", "creation time is read on Windows")
    def test_a_reused_pid_with_another_creation_time_is_gone(self):
        token = process_identity.start_token()
        self.assertIsNotNone(token)
        self.assertEqual(process_identity.check(os.getpid(), token), process_identity.ALIVE)
        self.assertEqual(process_identity.check(os.getpid(), token + 10_000_000), process_identity.GONE)


class StepsDirectionAndNamesTests(FamilyBase):
    """D3 and D5."""

    def kinds(self):
        return {s["index"]: s["direction"] for s in self.protocol_of()["steps"]}

    def segment(self, index, **extra):
        return {"targets": [{"protocol_signature": self.protocol_of()["signature"], "step_indices": [index]}], **extra}

    def start(self, segments, **extra):
        return call(
            self.db, "start_task", title="t", samples=self.cell_ids("c1"), family="steps",
            settings={"segments": segments, **extra},
        )

    def one_step_of(self, kind):
        return next(i for i, k in self.kinds().items() if k == kind)

    def test_an_omitted_direction_is_taken_from_the_chosen_discharge_step(self):
        result = self.start([self.segment(self.one_step_of("discharge"))])
        self.assertFalse(result["isError"], result)
        self.assertEqual(structured(result)["plots"][0]["settings"]["direction"], "discharge")

    def test_an_omitted_direction_is_taken_from_the_chosen_charge_step(self):
        result = self.start([self.segment(self.one_step_of("charge"))])
        self.assertEqual(structured(result)["plots"][0]["settings"]["direction"], "charge")

    def test_a_direction_contradicting_every_chosen_step_is_refused_with_the_step_kind(self):
        result = self.start([self.segment(self.one_step_of("discharge"))], direction="charge")
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("discharge steps", text)
        self.assertIn("direction 'discharge'", text)

    def test_total_and_matching_directions_are_accepted(self):
        step = self.one_step_of("discharge")
        self.assertFalse(self.start([self.segment(step)], direction="total")["isError"])
        self.assertFalse(self.start([self.segment(step)], direction="discharge")["isError"])

    def test_the_direction_does_not_matter_for_block_duration(self):
        step = self.one_step_of("discharge")
        self.assertFalse(self.start([self.segment(step)], direction="charge", quantity="block_duration")["isError"])

    def test_unnamed_segments_get_a_name_from_their_steps_and_it_reaches_the_saved_spec(self):
        signature = self.protocol_of()["signature"]
        result = self.start([
            {"targets": [{"protocol_signature": signature, "step_indices": [2]}]},
            {"targets": [{"protocol_signature": signature, "step_indices": [2]}]},
            {"targets": [{"protocol_signature": signature, "step_indices": [1, 2]}], "name": "Mine"},
        ])
        self.assertFalse(result["isError"], result)
        segments = structured(result)["plots"][0]["settings"]["segments"]
        self.assertEqual([s["name"] for s in segments], ["Step 2", "Step 2 (2)", "Mine"])
        settings = mcp_families.settings_model("steps").model_validate(
            {"segments": [{"targets": segments[0]["targets"]}, {"name": "Step 2", "targets": segments[0]["targets"]}]}
        )
        self.assertEqual([s.name for s in settings.segments], ["Step 2 (2)", "Step 2"], "an explicit name keeps its place")

    def test_step_ranges_read_naturally(self):
        model = mcp_families.settings_model("steps").model_validate(
            {"segments": [{"targets": [{"protocol_signature": "x", "step_indices": [29, 28, 40]}]}]}
        )
        self.assertEqual(model.segments[0].name, "Steps 28\u201329, 40")

    def test_unnamed_dcir_segments_are_named_pulse(self):
        target = {"protocol_signature": "x", "rest_step_index": 28, "pulse_step_index": 29, "direction": "discharge"}
        model = mcp_families.settings_model("dcir").model_validate({"segments": [{"targets": [target]}]})
        self.assertEqual(model.segments[0].name, "Pulse 28\u201329")
        with self.assertRaises(Exception):
            mcp_families.settings_model("dcir").model_validate({"segments": [{"name": "", "targets": [target]}]})

    def test_the_tool_schema_says_what_the_default_name_is(self):
        schema = str(mcp_families.settings_model("steps").model_json_schema())
        self.assertIn("Omit for a name made from the steps", schema)


class RefusedFigureActivityTests(TimeCapacityBase):
    """D4."""

    def test_a_refused_time_capacity_figure_is_recorded_as_failed(self):
        task = structured(self.start_tc(("c1",)))
        with mock.patch.object(config, "MCP_TIME_CAPACITY_FIGURES", False):
            result = call(self.db, "render_figure", task_id=task["task_id"])
        self.assertTrue(result["isError"])
        action = structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"][-1]
        self.assertIn("Time/Capacity figures are not available yet", action["text"])
        self.assertEqual(action["outcome"], "failed")


if __name__ == "__main__":
    unittest.main()


class UnknownFieldHintTests(unittest.TestCase):
    """Qualification (alpha.67): Codex sent style.font_size; the refusal names the real fields."""

    def test_an_unknown_nested_field_names_the_nearest_real_ones(self):
        from pydantic import ValidationError

        from app.services import mcp_style_tools, mcp_tools

        with self.assertRaises(ValidationError) as caught:
            mcp_style_tools.SetFigureStyleInput.model_validate(
                {"task_id": "t", "expected_revision": 1, "style": {"font_size": 14, "grid": False}}
            )
        text = mcp_tools._format_validation_error(caught.exception, mcp_style_tools.SetFigureStyleInput)
        self.assertIn("style.font_size: Extra inputs are not permitted (did you mean tick_font_size", text)
        self.assertIn("style.grid: Extra inputs are not permitted (did you mean show_grid?)", text)

    def test_no_hint_without_a_close_name_or_a_model(self):
        from pydantic import ValidationError

        from app.services import mcp_style_tools, mcp_tools

        with self.assertRaises(ValidationError) as caught:
            mcp_style_tools.SetFigureStyleInput.model_validate(
                {"task_id": "t", "expected_revision": 1, "style": {"zzqq": 1}}
            )
        self.assertNotIn("did you mean", mcp_tools._format_validation_error(caught.exception, mcp_style_tools.SetFigureStyleInput))
        self.assertNotIn("did you mean", mcp_tools._format_validation_error(caught.exception))


class UnknownToolHintTests(unittest.TestCase):
    def test_a_wrong_tool_name_names_the_nearest_tools(self):
        from app.services import mcp_tools

        names = list(mcp_tools._TOOLS)
        self.assertIn("set_figure_style", mcp_tools._nearest_names("set_plot_style", names))
        self.assertIn("get_raw_data_file", mcp_tools._nearest_names("raw_data", names))
        self.assertIn("get_cycle_values", mcp_tools._nearest_names("get_cycle_value", names))
        self.assertEqual(mcp_tools._nearest_names("zzz", names), "")
        result = mcp_tools.call_tool(None, "set_plot_style", {})
        self.assertTrue(result["isError"])
        self.assertIn("Unknown tool: set_plot_style. (did you mean set_figure_style", result["content"][0]["text"])
        self.assertIn("tools/list", result["content"][0]["text"])
