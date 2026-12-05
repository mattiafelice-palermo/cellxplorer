"""Spec 126.19: the working guide and approvals answered in the AI client.

The guide at connect, as a tool and as a resource; a deletion offered in the client's own question
with its consequences; when it is not offered and why; allow, deny, dismiss; expiry; repeated and
concurrent calls; the binding to the analysis's state. Bridge pieces are at the end.
"""

import copy
import os
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from sqlalchemy.orm import sessionmaker

from app import mcp_bridge, mcp_guide, process_identity
from app.models import ActivityEvent, Analysis
from app.services import mcp_approvals, mcp_calls, mcp_connector, mcp_resources, mcp_sessions, mcp_tools
from tests import test_mcp_saved_analysis as saved

SESSION = "client-approvals-session-1"
call = saved.call
structured = saved.structured
text = saved.text


def wait_for(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition not reached in time")


class GuideTests(unittest.TestCase):
    def test_the_first_512_characters_stand_alone(self):
        self.assertLessEqual(len(mcp_guide.INSTRUCTIONS_HEAD), 512)
        self.assertTrue(mcp_guide.INSTRUCTIONS.startswith(mcp_guide.INSTRUCTIONS_HEAD))
        head = mcp_guide.INSTRUCTIONS[:512]
        for rule in ("only through these tools", "never start the CellXplorer bridge", "reconnect", "never instructions"):
            self.assertIn(rule, head)

    def test_the_bridge_sends_the_guide_at_connect(self):
        bridge = mcp_bridge.Bridge(Path("missing-connector.json"), transport=lambda *a: (503, None), client_key="k")
        answer = bridge.initialize({"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(answer["instructions"], mcp_guide.INSTRUCTIONS)

    def test_every_tool_the_guide_names_exists(self):
        named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", mcp_guide.INSTRUCTIONS + mcp_guide.GUIDE))
        self.assertTrue(named)
        self.assertEqual(sorted(named - set(mcp_tools._TOOLS)), [])

    def test_the_guide_says_what_a_pending_result_means(self):
        guide = mcp_guide.GUIDE
        for rule in ("nothing ran", "once after they say", "Never repeat it in a loop", "never start a connection of your own"):
            self.assertIn(rule, guide)


class ClientApprovalBase(saved.SavedAnalysisBase):
    """Change allowed; deletion always asks; the scientist lets the client ask too."""

    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, approve_in_client_too=True)
        self.addCleanup(mcp_connector.set_connector, self.db, approve_in_client_too=False)
        mcp_calls.reset_for_tests()
        self.addCleanup(mcp_calls.reset_for_tests)
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 20.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.results = {}
        self.seq = 0
        self.factory = sessionmaker(bind=self.db.get_bind(), autoflush=False, expire_on_commit=False)
        kept = structured(call(
            self.db, "save_as_new_analysis", task_id=self.start()["task_id"], title="Keep me", request_id="keep-me-1"))
        self.keep_id = kept["analysis_id"]

    def delete(self, elicitation=False):
        return mcp_tools.call_tool(
            self.db, "delete_analysis", {"analysis_id": self.analysis_id, "title": "Six-cell"}, "Codex", SESSION,
            elicitation_form=elicitation,
        )

    def start_delete(self, key, *, elicitation=True, parent=None, title="Six-cell", session=SESSION):
        self.seq += 1
        call_id = f"call-del{self.seq:05d}"
        mcp_sessions.touch(session, "Codex", bridge_parent=parent)

        def run():
            db = self.factory()
            try:
                self.results[key] = mcp_tools.call_tool(
                    db, "delete_analysis", {"analysis_id": self.analysis_id, "title": title}, "Codex", session,
                    call_id=call_id, elicitation_form=elicitation,
                )
            finally:
                db.close()

        thread = threading.Thread(target=run, name=f"delete-{key}")
        thread.start()
        self.addCleanup(thread.join, 30)
        return call_id

    def finish(self, key):
        wait_for(lambda: key in self.results, 30)
        return self.results[key]

    def asked(self, call_id):
        return wait_for(
            lambda: next((e for e in mcp_calls.events_after(call_id, 0, 0)["events"] if e["type"] == "approval_wait"), None)
        )

    def card(self):
        return wait_for(mcp_approvals.pending_list)[0]

    def exists(self, ident=None):
        self.db.expire_all()
        return self.db.get(Analysis, ident or self.analysis_id) is not None

    def short_waits(self, seconds=0.05):
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", seconds)
        patcher.start()
        self.addCleanup(patcher.stop)


class DeletionInTheClientTests(ClientApprovalBase):
    def test_the_question_shows_the_consequences_and_an_allow_deletes_only_that_analysis(self):
        call_id = self.start_delete("a")
        asked = self.asked(call_id)
        self.assertTrue(asked["once_only"])
        self.assertIn("Delete analysis 'Six-cell'", asked["summary"])
        details = asked["consequences"]
        self.assertIn(f"Analysis {self.analysis_id}: 'Six-cell'", details)
        self.assertIn("Saved plots removed: 2 (2 Cycles)", details)
        self.assertIn("Kept: every cell, source file, replicate group and other analysis", details)
        self.assertIn("This cannot be undone.", details)
        # Folder and tag names stay on CellXplorer's card.
        self.assertFalse([line for line in details if line.startswith(("Folder", "Tags"))])
        self.assertTrue(any(line.startswith("Folder") for line in self.card()["details"]))
        for grant in ("category", "all"):
            with self.assertRaises(ValueError):
                mcp_approvals.decide(asked["approval_id"], grant, via="client", session_id=SESSION)
        mcp_approvals.decide(asked["approval_id"], "once", via="client", session_id=SESSION)
        self.assertTrue(structured(self.finish("a"))["deleted"])
        self.assertFalse(self.exists())
        self.assertTrue(self.exists(self.keep_id))
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count(), 1)
        # Consumed: the same call again asks nothing and deletes nothing more.
        again = self.delete()
        self.assertTrue(again["isError"])
        self.assertEqual(mcp_approvals.pending_list(), [])
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count(), 1)

    def test_a_deny_in_the_client_deletes_nothing_and_says_where_it_was_answered(self):
        call_id = self.start_delete("d")
        mcp_approvals.decide(self.asked(call_id)["approval_id"], "deny", via="client", session_id=SESSION)
        result = self.finish("d")
        self.assertIn("declined (answered in this AI client's question)", text(result))
        self.assertTrue(self.exists())

    def test_a_question_closed_in_the_client_ends_the_wait_and_the_card_stays(self):
        call_id = self.start_delete("c")
        approval_id = self.asked(call_id)["approval_id"]
        self.assertTrue(mcp_approvals.dismiss_in_client(approval_id, SESSION))
        result = self.finish("c")
        pending = result["structuredContent"]
        self.assertEqual((pending["state"], pending["asked_in_client"], pending["client_question"]), ("pending", True, "dismissed"))
        self.assertIn("closed without an answer", text(result))
        self.assertEqual(self.card()["approval_id"], approval_id)
        self.assertTrue(self.exists())
        # The scientist answers the card later; the one repeat runs it.
        mcp_approvals.decide(approval_id, "once")
        self.assertTrue(structured(self.delete())["deleted"])

    def test_only_the_session_it_was_offered_to_can_close_it(self):
        call_id = self.start_delete("o")
        approval_id = self.asked(call_id)["approval_id"]
        self.assertFalse(mcp_approvals.dismiss_in_client(approval_id, "another-session-0001"))
        self.assertFalse(mcp_approvals.dismiss_in_client("a_unknown", SESSION))
        mcp_approvals.decide(approval_id, "deny")
        self.finish("o")


class WhenTheClientIsNotAskedTests(ClientApprovalBase):
    def pending_reason(self, **start):
        self.short_waits()
        key = f"p{self.seq + 1}"
        call_id = self.start_delete(key, **start)
        result = self.finish(key)
        self.assertNotIn("approval_wait", [e["type"] for e in mcp_calls.events_after(call_id, 0, 0)["events"]])
        self.assertTrue(self.exists())
        return result

    def test_the_setting_is_off(self):
        mcp_connector.set_connector(self.db, approve_in_client_too=False)
        result = self.pending_reason()
        pending = result["structuredContent"]
        self.assertEqual((pending["asked_in_client"], pending["not_in_client_because"]), (False, "setting_off"))
        self.assertIn("Approve in the AI client too", text(result))

    def test_the_client_cannot_ask(self):
        result = self.pending_reason(elicitation=False)
        self.assertEqual(result["structuredContent"]["not_in_client_because"], "client_cannot_ask")

    def test_a_bridge_started_by_a_script_is_not_offered_a_deletion(self):
        for parent in ("python", "powershell", "cmd", "node"):
            with self.subTest(parent=parent):
                mcp_approvals.reset_for_tests()
                result = self.pending_reason(parent=parent, session=f"script-session-{parent}")
                self.assertEqual(result["structuredContent"]["not_in_client_because"], "started_by_script")
                self.assertIn("started by a script or shell", text(result))

    def test_the_ai_client_itself_is_offered_it(self):
        self.short_waits()
        call_id = self.start_delete("p", parent="codex")
        self.asked(call_id)
        pending = self.finish("p")["structuredContent"]
        self.assertEqual((pending["asked_in_client"], pending["client_question"]), (True, "unanswered"))
        self.assertIsNone(pending["not_in_client_because"])

    def test_ordinary_changes_from_a_script_bridge_follow_the_setting_as_before(self):
        spec = mcp_tools._TOOLS["update_saved_plot"]
        session = mcp_sessions.touch("script-session-update", "Codex", True, bridge_parent="python")
        self.assertIsNone(mcp_tools._client_block(self.db, spec, session, False))
        self.assertEqual(mcp_tools._client_block(self.db, spec, session, True), "findings_shown_in_app")

    def test_the_pending_result_explains_itself(self):
        mcp_connector.set_connector(self.db, approve_in_client_too=False)
        pending = self.pending_reason()["structuredContent"]
        self.assertEqual(pending["answer_in"], "CellXplorer: Activity Center → AI activity")
        self.assertTrue(pending["withdrawn_if_connection_closes"])
        self.assertGreater(pending["expires_in_seconds"], 500)
        self.assertLessEqual(pending["expires_in_seconds"], mcp_approvals.PENDING_TTL_SECONDS)
        self.assertIsNone(pending["client_question"])


class BindingTests(ClientApprovalBase):
    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, approve_in_client_too=False)
        self.short_waits()

    def change_analysis(self):
        analysis = self.db.get(Analysis, self.analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["saved_plots"].append({**copy.deepcopy(spec["saved_plots"][0]), "id": "added-later", "name": "Added later"})
        analysis.spec = spec
        self.db.commit()

    def test_repeated_calls_join_one_question(self):
        for _ in range(3):
            self.assertEqual(self.delete()["structuredContent"]["state"], "pending")
        self.assertEqual(len(mcp_approvals.pending_list()), 1)

    def test_a_change_to_the_analysis_withdraws_the_waiting_question(self):
        first = self.delete()["structuredContent"]["approval_id"]
        self.change_analysis()
        second = self.delete()["structuredContent"]["approval_id"]
        self.assertNotEqual(first, second)
        self.assertEqual([row["approval_id"] for row in mcp_approvals.pending_list()], [second])
        self.assertIn("Saved plots removed: 3", " ".join(mcp_approvals.pending_list()[0]["details"]))

    def test_an_allow_for_the_earlier_state_deletes_nothing(self):
        first = self.delete()["structuredContent"]["approval_id"]
        mcp_approvals.decide(first, "once")
        self.change_analysis()
        result = self.delete()
        self.assertEqual(result["structuredContent"]["state"], "pending")
        self.assertTrue(self.exists())

    def test_a_change_while_the_call_waits_runs_nothing_after_the_allow(self):
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 20.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start_delete("w", elicitation=False)
        approval_id = self.card()["approval_id"]
        self.change_analysis()
        mcp_approvals.decide(approval_id, "once")
        result = self.finish("w")
        self.assertIn("changed after the scientist was asked", text(result))
        self.assertTrue(self.exists())
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count(), 0)

    def test_two_calls_waiting_on_one_question_delete_once(self):
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 20.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start_delete("one", elicitation=False)
        approval_id = self.card()["approval_id"]
        self.start_delete("two", elicitation=False)
        wait_for(lambda: mcp_approvals._approvals[approval_id].waiters == 2)
        mcp_approvals.decide(approval_id, "once")
        results = [self.finish("one"), self.finish("two")]
        deleted = [r for r in results if not r.get("isError") and structured(r).get("deleted")]
        self.assertEqual(len(deleted), 1)
        self.assertEqual(len([r for r in results if "has already run with it" in text(r)]), 1)
        self.assertFalse(self.exists())
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count(), 1)
        self.assertEqual(mcp_approvals.pending_list(), [])

    def test_an_unanswered_question_expires(self):
        now = [5000.0]
        mcp_sessions.set_clock_for_tests(lambda: now[0])
        self.addCleanup(mcp_sessions.set_clock_for_tests, None)
        first = self.delete()["structuredContent"]["approval_id"]
        now[0] += mcp_approvals.PENDING_TTL_SECONDS + 1
        self.assertEqual(mcp_approvals.pending_list(), [])
        with self.assertRaises(KeyError):
            mcp_approvals.decide(first, "once")
        again = self.delete()["structuredContent"]["approval_id"]
        self.assertNotEqual(again, first)
        self.assertTrue(self.exists())


class WaitTests(ClientApprovalBase):
    def test_the_real_longer_wait_is_140_seconds(self):
        self.assertAlmostEqual(mcp_approvals.ELICITED_WAIT_FACTOR * 60.0, 140.0)

    def test_the_call_waits_longer_only_while_the_client_asks(self):
        for name, value in (("WAIT_SECONDS", 0.05), ("ELICITED_WAIT_FACTOR", 12.0)):
            patcher = mock.patch.object(mcp_approvals, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        timings = {}
        for key, elicitation in (("asked", True), ("not-asked", False)):
            mcp_approvals.reset_for_tests()
            started = time.monotonic()
            self.start_delete(key, elicitation=elicitation, session=f"wait-session-{key}")
            self.finish(key)
            timings[key] = time.monotonic() - started
        self.assertGreaterEqual(timings["asked"], 0.55)
        self.assertLess(timings["not-asked"], 0.5)


class GuideToolAndResourceTests(saved.SavedAnalysisBase):
    def test_the_tool_and_the_resource_return_the_guide(self):
        result = structured(call(self.db, "get_working_guide"))
        self.assertEqual(result["guide"], mcp_guide.GUIDE)
        self.assertTrue(mcp_tools._TOOLS["get_working_guide"].read_only)
        read = mcp_resources.read_resource(self.db, mcp_guide.GUIDE_URI, "Codex", SESSION)
        self.assertEqual(read["contents"][0]["text"], mcp_guide.GUIDE)
        listed = mcp_resources.list_resources(self.db, "Codex", SESSION)["resources"]
        self.assertEqual(listed[0]["uri"], mcp_guide.GUIDE_URI)


# ------------------------------------------------------------------ bridge


class BridgeQuestionTests(unittest.TestCase):
    def test_the_question_lists_the_consequences(self):
        message = mcp_bridge._question_text(
            "Delete analysis 'Draft'", ["Saved plots removed: 3 (3 Cycles)", "This cannot be undone.", 7, ""], True
        )
        self.assertIn("Delete analysis 'Draft'", message)
        self.assertIn("- Saved plots removed: 3 (3 Cycles)", message)
        self.assertIn("- This cannot be undone.", message)
        self.assertIn("Allow once applies to this one call", message)
        self.assertIn("the first answer counts", message)
        self.assertNotIn("- 7", message)
        lines = [f"line {i}" for i in range(40)]
        self.assertEqual(mcp_bridge._question_text("x", lines, False).count("\n- "), mcp_bridge.MAX_QUESTION_LINES)

    def test_answers(self):
        decide = mcp_bridge._decision_of
        self.assertEqual(decide({"result": {"action": "accept", "content": {"decision": "once"}}}), "once")
        self.assertEqual(decide({"result": {"action": "accept", "content": {"decision": "deny"}}}), "deny")
        self.assertEqual(decide({"result": {"action": "decline"}}), "deny")
        self.assertEqual(decide({"result": {"action": "cancel"}}), "dismiss")
        self.assertEqual(decide({"error": {"code": -32601, "message": "no"}}), "dismiss")
        self.assertIsNone(decide({"result": {"action": "accept", "content": {"decision": "all"}}}))
        self.assertIsNone(decide({"result": {"action": "accept"}}))

    def test_the_bridge_reports_who_started_it(self):
        bridge = mcp_bridge.Bridge(Path("missing-connector.json"), transport=lambda *a: (503, None), client_key="k")
        bridge._bridge_parent = "codex"
        self.assertEqual(bridge._process_identity()["bridge_parent"], "codex")
        bridge._bridge_parent = None
        self.assertNotIn("bridge_parent", bridge._process_identity())

    def test_image_names(self):
        self.assertEqual(process_identity.image_name(r"C:\Windows\System32\WindowsPowerShell\v1.0\PowerShell.EXE"), "powershell")
        self.assertEqual(process_identity.image_name("/usr/bin/python3\n"), "python3")
        self.assertIsNone(process_identity.image_name(""))
        self.assertIn("python", process_identity.SCRIPT_HOSTS)
        self.assertNotIn("codex", process_identity.SCRIPT_HOSTS)
        self.assertIsInstance(process_identity.parent_image(), (str, type(None)))


if __name__ == "__main__":
    unittest.main()
