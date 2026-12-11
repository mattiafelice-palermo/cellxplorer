"""Specs 126.19 and 126.20: the working guide, and approvals asked only in the AI client.

The guide at connect, as a tool and as a resource; a deletion asked in the client's own question
with its consequences; the refusal when the client cannot ask (every category); allow, a session
grant, deny, dismiss; withdrawal when unanswered; repeated and concurrent calls; the binding to
the analysis's state; accepted findings listed in the client's question. Bridge pieces are at the end.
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
from app.services import mcp_approvals, mcp_calls, mcp_connector, mcp_resources, mcp_sessions, mcp_sources, mcp_tools
from tests import test_mcp_saved_analysis as saved
from tests.mcp_client_answer import ClientAnswers, client_call

SESSION = "client-approvals-session-1"
OTHER = "another-session-0001"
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

    def test_the_guide_says_what_an_unanswered_or_refused_result_means(self):
        guide = mcp_guide.GUIDE
        for rule in (
            "asks only in this client's own question, never in its window",
            "nothing ran",
            "repeat the same call once to ask again",
            "never retry it",
            "Never repeat a call in a loop",
            "never start a connection of your own",
        ):
            self.assertIn(rule, guide)
        for gone in ("waiting for approval", "card in CellXplorer", "first answer counts"):
            self.assertNotIn(gone, guide)
            self.assertNotIn(gone, mcp_guide.INSTRUCTIONS)
        self.assertIn("asks only in this client's own question", mcp_guide.INSTRUCTIONS)


class ClientApprovalBase(saved.SavedAnalysisBase):
    """Change allowed; deletion always asks, only in the client's own question."""

    def setUp(self):
        super().setUp()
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
        self.answers = None

    def delete(self, answer=None, session=SESSION, **kwargs):
        """A deletion from a client that asks; ``answer`` is the scientist's in the client's question."""
        with ClientAnswers(answer) as answers:
            result = client_call(
                self.db, "delete_analysis", {"analysis_id": self.analysis_id, "title": "Six-cell"}, "Codex", session,
                **kwargs,
            )
        self.answers = answers
        return result

    def start_delete(self, key, *, elicitation=True, parent=None, title="Six-cell", session=SESSION):
        """A deletion in a thread, left waiting for the client's answer."""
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

    def exists(self, ident=None):
        self.db.expire_all()
        return self.db.get(Analysis, ident or self.analysis_id) is not None

    def deletions(self):
        return self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count()

    def short_waits(self, seconds=0.05):
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", seconds)
        patcher.start()
        self.addCleanup(patcher.stop)

    def change_analysis(self):
        db = self.factory()
        try:
            analysis = db.get(Analysis, self.analysis_id)
            spec = copy.deepcopy(analysis.spec)
            spec["saved_plots"].append({**copy.deepcopy(spec["saved_plots"][0]), "id": "added-later", "name": "Added later"})
            analysis.spec = spec
            db.commit()
        finally:
            db.close()


class DeletionInTheClientTests(ClientApprovalBase):
    def test_the_question_shows_the_consequences_and_an_allow_deletes_only_that_analysis(self):
        seen = {}

        def answer(event):
            seen["event"] = event
            seen["server_details"] = list(mcp_approvals._approvals[event["approval_id"]].details)
            for grant in ("category", "all"):
                with self.assertRaises(ValueError):
                    mcp_approvals.decide(event["approval_id"], grant, session_id=SESSION)
            return "once"

        result = self.delete(answer)
        asked = seen["event"]
        self.assertTrue(asked["once_only"])
        self.assertIn("Delete analysis 'Six-cell'", asked["summary"])
        details = asked["consequences"]
        self.assertIn(f"Analysis {self.analysis_id}: 'Six-cell'", details)
        self.assertIn("Saved plots removed: 2 (2 Cycles)", details)
        self.assertIn("Kept: every cell, source file, replicate group and other analysis", details)
        self.assertIn("This cannot be undone.", details)
        # Folder and tag names stay on the server (the audit trail); they are never sent to the client.
        self.assertFalse([line for line in details if line.startswith(("Folder", "Tags"))])
        self.assertTrue(any(line.startswith("Folder") for line in seen["server_details"]))
        self.assertEqual(self.answers.errors, [])
        self.assertTrue(structured(result)["deleted"])
        self.assertFalse(self.exists())
        self.assertTrue(self.exists(self.keep_id))
        self.assertEqual(self.deletions(), 1)
        self.assertEqual(mcp_approvals._approvals, {})
        # Gone: the same call again asks nothing and deletes nothing more.
        again = self.delete("once")
        self.assertTrue(again["isError"])
        self.assertEqual(self.answers.asked, [])
        self.assertEqual(self.deletions(), 1)

    def test_a_deny_in_the_client_deletes_nothing_and_says_where_it_was_answered(self):
        result = self.delete("deny")
        self.assertEqual(len(self.answers.asked), 1)
        summary = self.answers.asked[0]["summary"]
        self.assertIn("Delete analysis 'Six-cell'", summary)
        self.assertEqual(
            text(result),
            f"The scientist declined (answered in this AI client's question): {summary.rstrip('.')}. "
            "Nothing ran; ask them what they want instead.",
        )
        self.assertTrue(self.exists())
        self.assertEqual(mcp_approvals._approvals, {})

    def test_a_question_closed_in_the_client_withdraws_it(self):
        started = time.monotonic()
        result = self.delete("dismiss")
        self.assertLess(time.monotonic() - started, 10)
        state = result["structuredContent"]
        approval_id = self.answers.asked[0]["approval_id"]
        self.assertEqual(
            state, {"approval_id": approval_id, "state": "unanswered", "client_question": "dismissed", "withdrawn": True}
        )
        self.assertIn("closed without an answer", text(result))
        self.assertTrue(self.exists())
        self.assertEqual(mcp_approvals._approvals, {})
        # Nothing is left to answer later.
        with self.assertRaises(KeyError):
            mcp_approvals.decide(approval_id, "once", session_id=SESSION)
        # The one repeat asks again, with a new question.
        self.assertTrue(structured(self.delete("once"))["deleted"])
        self.assertNotEqual(self.answers.asked[0]["approval_id"], approval_id)

    def test_only_the_session_it_was_asked_in_can_answer_or_close_it(self):
        def foreign(event):
            approval_id = event["approval_id"]
            self.assertFalse(mcp_approvals.dismiss_in_client(approval_id, OTHER))
            self.assertFalse(mcp_approvals.dismiss_in_client("a_unknown", SESSION))
            with self.assertRaises(KeyError):
                mcp_approvals.decide(approval_id, "once", session_id=OTHER)
            return "deny"

        result = self.delete(foreign)
        self.assertIn("declined", text(result))
        self.assertTrue(self.exists())

    def test_a_session_grant_never_covers_a_deletion(self):
        # Spec 126.20: "Allow for this session" from the client grants the category, not deletions.
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        task = self.hide_ce_legend(self.task_from_plot())
        with ClientAnswers("category") as answers:
            first = client_call(
                self.db, "update_saved_plot",
                {"task_id": task["task_id"], "expected_revision": task["revision"], "analysis_id": self.analysis_id,
                 "plot_id": self.plot_id, "apply": "style"},
                "Codex", SESSION,
            )
        self.assertTrue(structured(first)["changed"])
        self.assertEqual(len(answers.asked), 1)
        self.assertIn("change", mcp_sessions.get(SESSION).grants)
        result = self.delete("dismiss")
        self.assertEqual(len(self.answers.asked), 1)
        self.assertTrue(self.answers.asked[0]["once_only"])
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertTrue(self.exists())


class RefusalTests(ClientApprovalBase):
    """Spec 126.20: CellXplorer never asks in its own window; a client that cannot ask is refused at once."""

    def setUp(self):
        super().setUp()
        # Prepared while every category is allowed; then each one asks.
        self.task = self.hide_ce_legend(self.task_from_plot())
        self.save_task = self.start()
        mcp_connector.set_connector(self.db, policies={"work": "ask", "create": "ask", "change": "ask"})
        self.analyses = self.db.query(Analysis).count()

    def calls(self):
        """One call of every kind that asks: (category, tool, arguments)."""
        return [
            ("work", "start_task", {"title": "Refused", "samples": self.samples(), "settings": {"cycle_end": 10}}),
            ("create", "save_as_new_analysis",
             {"task_id": self.save_task["task_id"], "title": "Refused", "request_id": "refused-save-1"}),
            ("change", "update_saved_plot",
             {"task_id": self.task["task_id"], "expected_revision": self.task["revision"],
              "analysis_id": self.analysis_id, "plot_id": self.plot_id, "apply": "style"}),
            ("change", "delete_analysis", {"analysis_id": self.analysis_id, "title": "Six-cell"}),
        ]

    def assert_refused(self, result, reason, tool):
        self.assertTrue(result["isError"], tool)
        self.assertEqual(
            result["structuredContent"],
            {"state": "refused", "reason": reason, "asked_in_client": False, "nothing_ran": True},
            tool,
        )
        self.assertTrue(text(result).startswith("Not run: "), tool)
        self.assertIn("Nothing ran and nothing is waiting", text(result))
        self.assertNotIn("Activity Center", text(result))
        self.assertEqual(mcp_approvals._approvals, {}, tool)
        if tool == "delete_analysis":
            self.assertIn("this action is only ever done from a client that can ask", text(result))
            self.assertNotIn("turned to Allow", text(result))
        else:
            self.assertIn("setting turned to Allow in CellXplorer's Settings → AI connection", text(result))

    def assert_nothing_changed(self):
        self.assertTrue(self.exists())
        self.assertEqual(self.db.query(Analysis).count(), self.analyses)
        self.assertEqual(self.spec(), self.before)
        self.assertEqual(self.deletions(), 0)

    def test_there_is_no_setting_for_asking_in_the_client(self):
        for gone in ("approve_in_client", "APPROVE_IN_CLIENT_KEY"):
            self.assertFalse(hasattr(mcp_connector, gone), gone)
        with self.assertRaises(TypeError):
            mcp_connector.set_connector(self.db, approve_in_client_too=True)
        self.assertNotIn("approve_in_client", mcp_connector.connector_state(self.db))
        for gone in ("pending_list", "pending_count", "ELICITED_WAIT_FACTOR", "PENDING", "ANSWER_IN"):
            self.assertFalse(hasattr(mcp_approvals, gone), gone)
        self.assertFalse(hasattr(mcp_tools, "_pending"))
        self.assertEqual(set(mcp_tools.NOT_IN_CLIENT), {"client_cannot_ask", "started_by_script"})

    def test_a_client_without_form_elicitation_is_refused_in_every_category(self):
        for category, tool, arguments in self.calls():
            with self.subTest(tool=tool):
                started = time.monotonic()
                with ClientAnswers("once") as answers:
                    result = client_call(self.db, tool, arguments, "Codex", SESSION, elicitation_form=False)
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual(answers.asked, [])
                self.assert_refused(result, "client_cannot_ask", tool)
                self.assertIn("did not offer to show CellXplorer's questions", text(result))
        self.assert_nothing_changed()

    def test_a_call_without_a_call_id_is_refused(self):
        for category, tool, arguments in self.calls():
            with self.subTest(tool=tool), ClientAnswers("once") as answers:
                result = mcp_tools.call_tool(self.db, tool, arguments, "Codex", SESSION, elicitation_form=True)
                self.assertEqual(answers.asked, [])
                self.assert_refused(result, "client_cannot_ask", tool)
        self.assert_nothing_changed()

    def test_a_bridge_started_by_a_script_is_refused_in_every_category(self):
        for parent in ("python", "powershell", "cmd", "node"):
            session = f"script-session-{parent}"
            mcp_sessions.touch(session, "Codex", True, bridge_parent=parent)
            for category, tool, arguments in self.calls():
                with self.subTest(parent=parent, tool=tool):
                    with ClientAnswers("once") as answers:
                        result = client_call(self.db, tool, arguments, "Codex", session)
                    self.assertEqual(answers.asked, [])
                    self.assert_refused(result, "started_by_script", tool)
                    self.assertIn("started by a script or shell", text(result))
        self.assert_nothing_changed()

    def test_allow_still_runs_for_a_script_bridge_but_a_deletion_never_does(self):
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        mcp_sessions.touch("script-session-allow", "Codex", True, bridge_parent="python")
        _category, tool, arguments = self.calls()[2]
        with ClientAnswers("once") as answers:
            changed = client_call(self.db, tool, arguments, "Codex", "script-session-allow")
            deleted = client_call(self.db, *self.calls()[3][1:], "Codex", "script-session-allow")
        self.assertTrue(structured(changed)["changed"])
        self.assertEqual(answers.asked, [])
        self.assert_refused(deleted, "started_by_script", "delete_analysis")
        self.assertTrue(self.exists())

    def test_the_ai_client_itself_is_asked(self):
        self.short_waits()
        mcp_sessions.touch(SESSION, "Codex", True, bridge_parent="codex")
        result = self.delete(None)
        self.assertEqual(len(self.answers.asked), 1)
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(result["structuredContent"]["client_question"], "timeout")
        self.assertTrue(self.exists())


class BindingTests(ClientApprovalBase):
    def test_repeated_calls_join_one_question(self):
        self.short_waits(3.0)
        ids = [self.start_delete("j0")]
        approval_id = self.asked(ids[0])["approval_id"]
        # One at a time into the wait: the test database is one shared connection.
        for index in (1, 2):
            ids.append(self.start_delete(f"j{index}"))
            wait_for(lambda: mcp_approvals._approvals[approval_id].waiters == index + 1)
        self.assertEqual(len(mcp_approvals._approvals), 1)
        self.assertEqual({self.asked(call_id)["approval_id"] for call_id in ids}, {approval_id})
        # Nobody answers: every call is told so, and the one question is withdrawn.
        for index in range(3):
            state = self.finish(f"j{index}")["structuredContent"]
            self.assertEqual((state["approval_id"], state["state"], state["withdrawn"]), (approval_id, "unanswered", True))
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertTrue(self.exists())

    def test_a_change_to_the_analysis_withdraws_the_waiting_question(self):
        first_call = self.start_delete("w")
        first = self.asked(first_call)["approval_id"]
        self.change_analysis()
        seen = {}

        def answer(event):
            seen["id"] = event["approval_id"]
            seen["consequences"] = event["consequences"]
            old = mcp_approvals._approvals.get(first)
            seen["old_state"] = (old.state, old.cancel_reason) if old else None
            return "deny"

        result = self.delete(answer)
        self.assertNotEqual(seen["id"], first)
        self.assertIn("Saved plots removed: 3 (3 Cycles)", seen["consequences"])
        self.assertIn(seen["old_state"], (None, ("cancelled", mcp_approvals.TARGET_CHANGED)))
        self.assertIn("declined", text(result))
        self.assertIn("changed after the scientist was asked", text(self.finish("w")))
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertTrue(self.exists())

    def test_an_answer_after_the_question_was_withdrawn_deletes_nothing(self):
        self.short_waits()
        first = self.delete(None)["structuredContent"]["approval_id"]
        self.change_analysis()
        with self.assertRaises(KeyError):
            mcp_approvals.decide(first, "once", session_id=SESSION)
        result = self.delete("deny")
        self.assertNotEqual(self.answers.asked[0]["approval_id"], first)
        self.assertIn("Saved plots removed: 3 (3 Cycles)", self.answers.asked[0]["consequences"])
        self.assertIn("declined", text(result))
        self.assertTrue(self.exists())

    def test_a_change_while_the_call_waits_runs_nothing_after_the_allow(self):
        def change_then_allow(event):
            self.change_analysis()
            return "once"

        result = self.delete(change_then_allow)
        self.assertEqual(self.answers.errors, [])
        self.assertIn("changed after the scientist was asked", text(result))
        self.assertTrue(self.exists())
        self.assertEqual(self.deletions(), 0)

    def test_two_calls_waiting_on_one_question_delete_once(self):
        one = self.start_delete("one")
        approval_id = self.asked(one)["approval_id"]
        self.start_delete("two")
        wait_for(lambda: mcp_approvals._approvals[approval_id].waiters == 2)
        mcp_approvals.decide(approval_id, "once", session_id=SESSION)
        results = [self.finish("one"), self.finish("two")]
        deleted = [r for r in results if not r.get("isError") and structured(r).get("deleted")]
        self.assertEqual(len(deleted), 1)
        self.assertEqual(len([r for r in results if "has already run with it" in text(r)]), 1)
        self.assertFalse(self.exists())
        self.assertEqual(self.deletions(), 1)
        self.assertEqual(mcp_approvals._approvals, {})

    def test_an_unanswered_question_is_withdrawn(self):
        self.short_waits()
        result = self.delete(None)
        state = result["structuredContent"]
        self.assertEqual((state["state"], state["client_question"], state["withdrawn"]), ("unanswered", "timeout", True))
        self.assertIn("was not answered in time", text(result))
        self.assertEqual(mcp_approvals._approvals, {})
        with self.assertRaises(KeyError):
            mcp_approvals.decide(state["approval_id"], "once", session_id=SESSION)
        self.delete(None)
        self.assertNotEqual(self.answers.asked[0]["approval_id"], state["approval_id"])
        self.assertTrue(self.exists())


class WaitTests(ClientApprovalBase):
    def test_a_call_waits_only_while_the_client_asks(self):
        self.short_waits(0.6)
        timings = {}
        for key, elicitation in (("asked", True), ("not-asked", False)):
            mcp_approvals.reset_for_tests()
            started = time.monotonic()
            self.start_delete(key, elicitation=elicitation, session=f"wait-session-{key}")
            timings[key] = (self.finish(key), time.monotonic() - started)
        self.assertEqual(timings["asked"][0]["structuredContent"]["state"], "unanswered")
        self.assertGreaterEqual(timings["asked"][1], 0.55)
        self.assertEqual(timings["not-asked"][0]["structuredContent"]["state"], "refused")
        self.assertLess(timings["not-asked"][1], 0.5)


class WaitConstantTests(unittest.TestCase):
    def test_the_real_wait_is_140_seconds_inside_the_call_deadline(self):
        self.assertEqual(mcp_approvals.WAIT_SECONDS, 140.0)
        self.assertLess(mcp_approvals.WAIT_SECONDS, mcp_calls.CALL_DEADLINE_SECONDS)
        self.assertFalse(hasattr(mcp_approvals, "ELICITED_WAIT_FACTOR"))
        self.assertEqual(mcp_approvals.DECISIONS, ("once", "category", "deny"))
        self.assertEqual(mcp_approvals.CLIENT_DECISIONS, ("once", "category", "deny"))
        self.assertEqual(mcp_approvals.ONCE_ONLY_DECISIONS, ("once", "deny"))


# ------------------------------------------------------------------ accepted findings


class FindingsInput(mcp_tools._StrictInput):
    name: str = "x"
    accept_findings: list[str] = []


FINDINGS = [
    {"id": "f_gap", "code": "time_gap", "severity": "confirmation", "message": "A 3-day gap between the two sources"},
    {"id": "f_info", "code": "note", "severity": "info", "message": "Informational only"},
]


class AcceptedFindingsTests(ClientApprovalBase):
    """A call that accepts findings asks every time; the client's question lists them (Spec 126.20)."""

    def setUp(self):
        super().setUp()
        self.ran = []

        def handler(db, args):
            self.ran.append((args.name, mcp_sources.SHOWN_FINDING_IDS.get()))
            return {"ran": args.name}

        tool = mcp_tools.ToolSpec(
            "probe_findings", "d", FindingsInput, handler, read_only=False, category="change",
            describe=lambda args: f"Attach {args.name}",
            findings=lambda db, args: FINDINGS,
            details=lambda db, args: [r"Source: C:\private\run-b.nda"],
            client_details=lambda db, args: ["Continues the cell's last source"],
        )
        patcher = mock.patch.dict(mcp_tools._TOOLS, {"probe_findings": tool})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_probe(self, answer, accept=("time_gap",), session=SESSION, **kwargs):
        with ClientAnswers(answer) as answers:
            result = client_call(
                self.db, "probe_findings", {"name": "b", "accept_findings": list(accept)}, "Codex", session, **kwargs
            )
        self.answers = answers
        return result

    def test_the_question_lists_the_accepted_findings_and_offers_once_or_deny(self):
        # Change is Allow, yet a call that accepts findings is asked.
        # ClientAnswers submits the invalid choice synchronously during emit.
        # Only the unanswered wait after rejection needs to expire here.
        self.short_waits(0.0)
        result = self.run_probe(["category"])
        self.assertEqual(len(self.answers.asked), 1)
        event = self.answers.asked[0]
        self.assertTrue(event["once_only"])
        self.assertEqual(
            event["consequences"],
            [
                "Findings the assistant accepts on your behalf:",
                "  - A 3-day gap between the two sources",
                "Continues the cell's last source",
            ],
        )
        self.assertNotIn("run-b.nda", repr(event))  # the server-side details are never sent
        # "Allow for this session" is not offered for it.
        self.assertEqual(len(self.answers.errors), 1)
        self.assertIsInstance(self.answers.errors[0], ValueError)
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(self.ran, [])
        self.assertNotIn("change", mcp_sessions.get(SESSION).grants)

    def test_allow_once_runs_with_the_findings_the_question_showed(self):
        result = self.run_probe("once")
        self.assertFalse(result["isError"])
        self.assertEqual(self.ran, [("b", [mcp_sources.finding_token(FINDINGS[0])])])
        # Once means once: the same call asks again.
        self.run_probe("deny")
        self.assertEqual(len(self.answers.asked), 1)
        self.assertEqual(len(self.ran), 1)

    def test_a_client_that_cannot_ask_is_refused_without_suggesting_allow(self):
        mcp_sessions.touch("script-session-findings", "Codex", True, bridge_parent="powershell")
        for kwargs, session, reason in (
            ({"elicitation_form": False}, SESSION, "client_cannot_ask"),
            ({}, "script-session-findings", "started_by_script"),
        ):
            with self.subTest(reason=reason):
                result = self.run_probe("once", session=session, **kwargs)
                self.assertEqual(self.answers.asked, [])
                self.assertEqual(result["structuredContent"]["reason"], reason)
                self.assertNotIn("turned to Allow", text(result))
        self.assertEqual(self.ran, [])
        self.assertEqual(mcp_approvals._approvals, {})


class GuideToolAndResourceTests(saved.SavedAnalysisBase):
    def test_the_tool_and_the_resource_return_the_guide(self):
        result = structured(call(self.db, "get_working_guide"))
        self.assertEqual(result["guide"], mcp_guide.GUIDE)
        self.assertTrue(mcp_tools._TOOLS["get_working_guide"].read_only)
        read = mcp_resources.read_resource(self.db, mcp_guide.GUIDE_URI, "Codex", SESSION)
        self.assertEqual(read["contents"][0]["text"], mcp_guide.GUIDE)
        listed = mcp_resources.list_resources(self.db, "Codex", SESSION)["resources"]
        self.assertEqual(listed[0]["uri"], mcp_guide.GUIDE_URI)

    def test_the_delete_tool_says_the_client_asks(self):
        description = mcp_tools._TOOLS["delete_analysis"].description
        self.assertIn("in this client's own question", description)
        self.assertIn("a client that cannot show the question cannot delete", description)


# ------------------------------------------------------------------ bridge


class BridgeQuestionTests(unittest.TestCase):
    def test_the_question_lists_the_consequences(self):
        message = mcp_bridge._question_text(
            "Delete analysis 'Draft'", ["Saved plots removed: 3 (3 Cycles)", "This cannot be undone.", 7, ""], True
        )
        self.assertIn("Delete analysis 'Draft'", message)
        self.assertIn("- Saved plots removed: 3 (3 Cycles)", message)
        self.assertIn("- This cannot be undone.", message)
        self.assertIn("CellXplorer asks every time for this; Allow once applies to this one call.", message)
        self.assertTrue(message.endswith("If you close this question, nothing runs."))
        self.assertNotIn("for this session", message)
        self.assertNotIn("the first answer counts", message)
        self.assertNotIn("CellXplorer window", message)
        self.assertNotIn("- 7", message)
        lines = [f"line {i}" for i in range(40)]
        self.assertEqual(mcp_bridge._question_text("x", lines, False).count("\n- "), mcp_bridge.MAX_QUESTION_LINES)

    def test_an_ordinary_question_says_what_the_session_answer_covers(self):
        message = mcp_bridge._question_text("Rename cell 'A'", [], False)
        self.assertIn("Allow for this session covers this kind of action until this connection ends.", message)
        self.assertTrue(message.endswith("If you close this question, nothing runs."))
        self.assertNotIn("Allow once applies to this one call", message)

    def test_accepted_findings_keep_their_heading(self):
        message = mcp_bridge._question_text(
            "Attach run B",
            ["Findings the assistant accepts on your behalf:", "  - A 3-day gap", "Continues the last source"],
            True,
        )
        self.assertIn("\nFindings the assistant accepts on your behalf:\n- A 3-day gap\n- Continues the last source\n", message)

    def test_answers(self):
        decide = mcp_bridge._decision_of
        self.assertEqual(decide({"result": {"action": "accept", "content": {"decision": "once"}}}), "once")
        self.assertEqual(decide({"result": {"action": "accept", "content": {"decision": "category"}}}), "category")
        self.assertEqual(decide({"result": {"action": "accept", "content": {"decision": "deny"}}}), "deny")
        self.assertEqual(decide({"result": {"action": "decline"}}), "deny")
        self.assertEqual(decide({"result": {"action": "cancel"}}), "dismiss")
        self.assertEqual(decide({"error": {"code": -32601, "message": "no"}}), "dismiss")
        self.assertIsNone(decide({"result": {"action": "accept", "content": {"decision": "all"}}}))
        self.assertIsNone(decide({"result": {"action": "accept"}}))
        self.assertEqual(mcp_bridge.DECISIONS, ("once", "category", "deny"))
        self.assertEqual(mcp_bridge.ONCE_ONLY_DECISIONS, ("once", "deny"))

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
