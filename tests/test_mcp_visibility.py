"""MCP scientist visibility: hold and hand back, notes, what was sent, notifications, persistence (Spec 126.12)."""

import copy
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import ActivityEvent
from app.routers import mcp as mcp_router
from app.services import (
    mcp_approvals,
    mcp_changes,
    mcp_connector,
    mcp_families,
    mcp_sent_record,
    mcp_sessions,
    mcp_tasks,
    mcp_tools,
)
from tests import test_mcp_library_changes as library_base
from tests.test_mcp_library_changes import call, error_text, structured


class VisibilityBase(library_base.LibraryBase):
    def setUp(self):
        super().setUp()
        mcp_sent_record.reset_for_tests()
        mcp_changes.reset_for_tests()
        mcp_sessions.reset_for_tests()
        self.addCleanup(mcp_sent_record.reset_for_tests)
        self.addCleanup(mcp_changes.reset_for_tests)
        self.addCleanup(mcp_sessions.reset_for_tests)

    def held_task(self):
        """A saved task with its analysis as the scientist's copy, taken over."""
        task = self.start_for(self.group_sample())
        saved = self.save_task(task, "visibility-0001")
        mcp_router.take_over_ai_task(
            task["task_id"], mcp_router.TakeOver(analysis_id=saved["analysis_id"], expected_revision=1), self.db
        )
        return task, saved["analysis_id"]

    def set_copy_cycle_end(self, analysis_id, end):
        analysis = self.analysis(analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["saved_plots"][0]["computation"]["cycle_range"] = {"start": 1, "end": end}
        analysis.spec = spec
        self.db.commit()


class HoldTests(VisibilityBase):
    def test_a_held_task_refuses_work_and_change_calls_but_reads_work(self):
        task, analysis_id = self.held_task()
        task_id = task["task_id"]
        mcp_connector.set_connector(self.db, policies={"work": "ask", "create": "ask", "change": "ask"})
        refused = {
            "update_task": {"expected_revision": 1, "settings": {"cycle_end": 5}},
            "get_task_values": {},
            "render_figure": {},
            "finish_task": {},
            "add_task_note": {"text": "hello"},
            "save_as_new_analysis": {"title": "again", "request_id": "visibility-0002"},
            "add_plots_to_analysis": {"analysis_id": analysis_id},
            "export_values": {},
        }
        for tool, extra in refused.items():
            with self.subTest(tool):
                self.assertEqual(error_text(call(self.db, tool, task_id=task_id, **extra)), mcp_tasks.HELD_MESSAGE)
        # Nothing was put in front of the scientist for a held task.
        self.assertEqual(mcp_approvals.pending_count(), 0)
        got = structured(call(self.db, "get_task", task_id=task_id))
        self.assertEqual((got["state"], got["held"], got["revision"]), ("held", True, 1))
        self.assertEqual(got["actions"][-1]["text"], "The scientist took over this task")
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"][0]["state"], "held")

    def test_a_take_over_during_the_approval_wait_still_refuses_the_call(self):
        task = self.start_for(self.group_sample())
        saved = self.save_task(task, "visibility-0009")
        task_id = task["task_id"]
        real_gate = mcp_tools._gate

        def approved_after_take_over(*args, **kwargs):
            # The scientist takes the task over while the call waits; then the approval arrives.
            mcp_router.take_over_ai_task(
                task_id, mcp_router.TakeOver(analysis_id=saved["analysis_id"], expected_revision=1), self.db
            )
            self.assertIsNone(real_gate(*args, **kwargs)[0])
            return None, False

        with mock.patch.object(mcp_tools, "_gate", side_effect=approved_after_take_over):
            result = call(self.db, "update_task", task_id=task_id, expected_revision=1, settings={"cycle_end": 5})
        self.assertEqual(error_text(result), mcp_tasks.HELD_MESSAGE)
        self.assertEqual(mcp_tasks.get_task(task_id, touch=False)["revision"], 1)

    def test_release_returns_the_task_unchanged(self):
        task, _analysis_id = self.held_task()
        snapshot = mcp_router.release_ai_task(task["task_id"], self.db)
        self.assertEqual((snapshot["state"], snapshot["revision"], snapshot["held"]), ("ready", 1, False))
        self.assertEqual(snapshot["actions"][-1]["text"], "The scientist released this task")
        updated = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=1, settings={"cycle_end": 5})
        )
        self.assertEqual(updated["revision"], 2)

    def test_hand_back_copies_the_settings_as_a_new_revision(self):
        task, analysis_id = self.held_task()
        self.set_copy_cycle_end(analysis_id, 7)
        snapshot = mcp_router.hand_back_ai_task(task["task_id"], self.db)
        self.assertEqual((snapshot["state"], snapshot["revision"]), ("ready", 2))
        self.assertEqual(snapshot["settings"]["cycle_end"], 7)
        self.assertEqual(snapshot["actions"][-1]["text"], "Scientist handed back their settings")
        self.assertEqual(snapshot["actions"][-1]["revision"], 2)
        # The samples stay the task's and the assistant can work again.
        self.assertEqual(len(snapshot["samples"]), 1)
        self.assertEqual(
            structured(
                call(self.db, "update_task", task_id=task["task_id"], expected_revision=2, settings={"cycle_end": 8})
            )["revision"],
            3,
        )

    def test_hand_back_without_a_matching_plot_or_with_a_deleted_copy_is_refused(self):
        task, analysis_id = self.held_task()
        analysis = self.analysis(analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["saved_plots"][0]["tab"] = "steps"
        analysis.spec = spec
        self.db.commit()
        with self.assertRaises(HTTPException) as caught:
            mcp_router.hand_back_ai_task(task["task_id"], self.db)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("matches a plot", caught.exception.detail)
        self.db.delete(self.analysis(analysis_id))
        self.db.commit()
        with self.assertRaises(HTTPException) as caught:
            mcp_router.hand_back_ai_task(task["task_id"], self.db)
        self.assertIn("deleted", caught.exception.detail)
        # Still held: nothing changed.
        self.assertEqual(mcp_tasks.get_task(task["task_id"], touch=False)["revision"], 1)
        self.assertTrue(mcp_tasks.is_held(task["task_id"]))

    def test_take_over_guards(self):
        task = self.start_for(self.group_sample())
        saved = self.save_task(task, "visibility-0003")

        def body(revision):
            return mcp_router.TakeOver(analysis_id=saved["analysis_id"], expected_revision=revision)

        with self.assertRaises(HTTPException) as caught:
            mcp_router.take_over_ai_task(task["task_id"], body(5), self.db)
        self.assertEqual(caught.exception.status_code, 409)
        with self.assertRaises(HTTPException) as caught:
            mcp_router.take_over_ai_task(
                task["task_id"], mcp_router.TakeOver(analysis_id=9999, expected_revision=1), self.db
            )
        self.assertEqual(caught.exception.status_code, 404)
        mcp_router.take_over_ai_task(task["task_id"], body(1), self.db)
        with self.assertRaises(HTTPException) as caught:
            mcp_router.take_over_ai_task(task["task_id"], body(1), self.db)
        self.assertEqual(caught.exception.status_code, 409)
        with self.assertRaises(HTTPException) as caught:
            mcp_router.release_ai_task("t_unknown", self.db)
        self.assertEqual(caught.exception.status_code, 404)
        other = self.start_for(self.group_sample(), title="other")
        with self.assertRaises(HTTPException) as caught:
            mcp_router.release_ai_task(other["task_id"], self.db)
        self.assertEqual(caught.exception.status_code, 409)
        structured(call(self.db, "finish_task", task_id=other["task_id"]))
        with self.assertRaises(HTTPException) as caught:
            mcp_router.take_over_ai_task(other["task_id"], body(1), self.db)
        self.assertEqual(caught.exception.status_code, 409)

    def test_the_activity_log_names_the_events_without_comments(self):
        task, _analysis_id = self.held_task()
        mcp_router.comment_on_ai_task(task["task_id"], mcp_router.TaskComment(text="PRIVATE-COMMENT-TEXT"))
        mcp_router.release_ai_task(task["task_id"], self.db)
        rows = self.db.query(ActivityEvent).filter(ActivityEvent.action.like("mcp_task_%")).all()
        self.assertEqual(sorted(row.action for row in rows), ["mcp_task_release", "mcp_task_take_over"])
        logged = json.dumps([r.details for r in rows]) + "".join(r.message for r in rows)
        self.assertNotIn("PRIVATE-COMMENT-TEXT", logged)


class NoteTests(VisibilityBase):
    def test_notes_and_comments_are_labelled_and_limited_together(self):
        task = self.start_for(self.group_sample())
        task_id = task["task_id"]
        added = structured(call(self.db, "add_task_note", task_id=task_id, text="  Retention fades after cycle 8.  "))
        self.assertEqual(added["note_id"], 1)
        comment = mcp_router.comment_on_ai_task(task_id, mcp_router.TaskComment(text="Check the C-rate."))
        self.assertIn("scientist", comment["label"])
        got = structured(call(self.db, "get_task", task_id=task_id))
        self.assertEqual([n["text"] for n in got["notes"]], ["Retention fades after cycle 8."])
        self.assertEqual([c["text"] for c in got["comments"]], ["Check the C-rate."])
        self.assertEqual(got["comments"][0]["label"], mcp_tasks.COMMENT_LABEL)
        self.assertNotIn("label", got["notes"][0])
        # The text never enters the action log.
        texts = [a["text"] for a in got["actions"]]
        self.assertIn("Added a note", texts)
        self.assertIn("The scientist added a comment", texts)
        self.assertFalse(any("Retention fades" in t or "C-rate" in t for t in texts))
        # list_tasks and the other snapshots carry counts, not text.
        listed = structured(call(self.db, "list_tasks"))["tasks"][0]
        self.assertEqual((listed["n_notes"], listed["n_comments"]), (1, 1))
        self.assertNotIn("notes", listed)
        for index in range(mcp_tasks.MAX_NOTES - 2):
            structured(call(self.db, "add_task_note", task_id=task_id, text=f"note {index}"))
        self.assertIn("at most 50", error_text(call(self.db, "add_task_note", task_id=task_id, text="one too many")))
        with self.assertRaises(HTTPException) as caught:
            mcp_router.comment_on_ai_task(task_id, mcp_router.TaskComment(text="too many"))
        self.assertEqual(caught.exception.status_code, 409)

    def test_length_and_blank_text(self):
        task = self.start_for(self.group_sample())
        task_id = task["task_id"]
        self.assertIn("Invalid arguments", error_text(call(self.db, "add_task_note", task_id=task_id, text="x" * 2001)))
        self.assertFalse(call(self.db, "add_task_note", task_id=task_id, text="x" * 2000)["isError"])
        self.assertIn("Invalid arguments", error_text(call(self.db, "add_task_note", task_id=task_id, text="")))
        self.assertIn("contain something", error_text(call(self.db, "add_task_note", task_id=task_id, text="   ")))
        with self.assertRaises(HTTPException) as caught:
            mcp_router.comment_on_ai_task(task_id, mcp_router.TaskComment(text="   "))
        self.assertEqual(caught.exception.status_code, 422)
        with self.assertRaises(HTTPException) as caught:
            mcp_router.comment_on_ai_task("t_gone", mcp_router.TaskComment(text="hi"))
        self.assertEqual(caught.exception.status_code, 404)

    def test_a_note_is_a_work_call_with_a_plain_approval_text(self):
        spec = mcp_tools._TOOLS["add_task_note"]
        self.assertEqual((spec.category, spec.read_only), ("work", False))
        self.assertEqual(
            spec.describe(spec.input_model(task_id="t_x", text="PRIVATE")), "Add a note to the assistant's task"
        )


def _floats(node, found):
    if isinstance(node, dict):
        for item in node.values():
            _floats(item, found)
    elif isinstance(node, list):
        for item in node:
            _floats(item, found)
    elif isinstance(node, float):
        found.append(node)


class SentRecordTests(VisibilityBase):
    def test_every_result_is_recorded_without_values(self):
        task = self.start_for(self.group_sample())
        task_id = task["task_id"]
        values = structured(call(self.db, "get_task_values", task_id=task_id))
        call(self.db, "get_task", task_id=task_id)
        call(self.db, "update_task", task_id=task_id, expected_revision=9)  # an error result is a result too
        record = mcp_tasks.sent_record(task_id)
        self.assertEqual(
            [e["tool"] for e in record["entries"]], ["start_task", "get_task_values", "get_task", "update_task"]
        )
        by_tool = {e["tool"]: e for e in record["entries"]}
        self.assertGreater(by_tool["get_task_values"]["bytes"], 1000)
        self.assertGreater(by_tool["get_task_values"]["value_count"], 20)
        self.assertIn("Group-G", by_tool["get_task_values"]["names"])
        self.assertTrue(by_tool["update_task"]["error"])
        self.assertEqual(by_tool["get_task"]["figures"], 0)
        # Only counts and names: no value of the result, and no text of the result, is in the record.
        text = json.dumps(record)
        numbers = []
        _floats(values, numbers)
        long_numbers = [repr(n) for n in numbers if len(repr(n)) > 6]
        self.assertGreater(len(long_numbers), 10)
        for number in long_numbers[:30]:
            self.assertNotIn(number, text)
        self.assertNotIn("Calculated", text)
        for entry in record["entries"]:
            self.assertEqual(
                set(entry),
                {"at", "tool", "session_id", "client_name", "task_id", "bytes", "names", "value_count",
                 "figures", "figure_format", "error"},
            )

    def test_the_session_record_follows_the_session(self):
        mcp_tools.call_tool(self.db, "get_library_info", {}, "Codex", "session-aaaa1111")
        mcp_tools.call_tool(self.db, "find_samples", {"query": "cell"}, "Codex", "session-aaaa1111")
        mcp_tools.call_tool(self.db, "get_library_info", {}, "Other", "session-bbbb2222")
        record = mcp_sent_record.session_record("session-aaaa1111")
        self.assertEqual([e["tool"] for e in record["entries"]], ["get_library_info", "find_samples"])
        self.assertEqual(record["client_name"], "Codex")
        self.assertTrue(any("cell-c1" in e["names"] for e in record["entries"]))
        summary = mcp_sent_record.session_summary("session-aaaa1111")
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["bytes"], sum(e["bytes"] for e in record["entries"]))
        rows = mcp_router.list_approvals()["sessions"]
        self.assertEqual(
            {r["session_id"]: r["sent"]["count"] for r in rows},
            {"session-aaaa1111": 2, "session-bbbb2222": 1},
        )

    def test_unknown_tools_leave_no_record_and_bad_arguments_do(self):
        mcp_tools.call_tool(self.db, "no_such_tool", {}, "Codex", "session-cccc3333")
        self.assertIsNone(mcp_sent_record.session_record("session-cccc3333"))
        result = mcp_tools.call_tool(self.db, "get_task", {"nope": 1}, "Codex", "session-cccc3333")
        self.assertTrue(result["isError"])
        self.assertEqual(len(mcp_sent_record.session_record("session-cccc3333")["entries"]), 1)

    def test_figures_are_counted_by_format(self):
        image = {
            "content": [{"type": "text", "text": "{}"}, {"type": "image", "data": "AAAA", "mimeType": "image/png"}],
            "structuredContent": {"a": 1},
            "isError": False,
        }
        entry = mcp_sent_record.describe_result("render_figure", image, session_id="s", client_name=None, task_id="t")
        self.assertEqual((entry["figures"], entry["figure_format"]), (1, "png"))
        pdf = {
            "content": [{"type": "resource", "resource": {"uri": "u", "mimeType": "application/pdf", "blob": "AA"}}],
            "isError": False,
        }
        entry = mcp_sent_record.describe_result("render_figure", pdf, session_id="s", client_name=None, task_id="t")
        self.assertEqual(
            (entry["figures"], entry["figure_format"], entry["value_count"], entry["names"]), (1, "pdf", 0, [])
        )
        none = mcp_sent_record.describe_result(
            "get_task", {"content": [], "isError": False}, session_id="s", client_name=None, task_id=None
        )
        self.assertEqual((none["figures"], none["figure_format"]), (0, None))

    def test_names_and_counts_are_bounded(self):
        body = {
            "samples": [{"name": f"cell {i}"} for i in range(100)],
            "title": "T" * 500,
            "series": [{"values": [1.5] * 50_000}],
        }
        result = {"content": [], "structuredContent": body, "isError": False}
        entry = mcp_sent_record.describe_result("x", result, session_id="s", client_name=None, task_id=None)
        self.assertLessEqual(len(entry["names"]), mcp_sent_record.MAX_NAMES)
        self.assertTrue(all(len(n) <= mcp_sent_record.NAME_LIMIT for n in entry["names"]))
        self.assertEqual(entry["value_count"], 50_000)

    def test_entry_limits_and_session_expiry(self):
        with mock.patch.object(mcp_tasks, "MAX_SENT", 3), mock.patch.object(mcp_sent_record, "MAX_ENTRIES", 3):
            task = self.start_for(self.group_sample())
            for _ in range(5):
                mcp_tools.call_tool(self.db, "get_task", {"task_id": task["task_id"]}, "Codex", "session-dddd4444")
            record = mcp_tasks.sent_record(task["task_id"])
            self.assertEqual((len(record["entries"]), record["dropped"]), (3, 3))
            session = mcp_sent_record.session_record("session-dddd4444")
            self.assertEqual((len(session["entries"]), session["dropped"]), (3, 2))
        now = [1_000_000.0]
        mcp_sessions.set_clock_for_tests(lambda: now[0])
        mcp_tools.call_tool(self.db, "get_library_info", {}, "Codex", "session-eeee5555")
        now[0] += 23 * 3600
        self.assertIsNotNone(mcp_sent_record.session_record("session-eeee5555"))
        now[0] += 2 * 3600
        self.assertIsNone(mcp_sent_record.session_record("session-eeee5555"))

    def test_export_writes_json_into_downloads_and_returns_only_the_file_name(self):
        task = self.start_for(self.group_sample())
        call(self.db, "get_task_values", task_id=task["task_id"])
        result = mcp_router.export_task_sent_record(task["task_id"], self.db)
        self.assertEqual(set(result), {"file_name", "entries"})
        self.assertNotIn(str(self.downloads), json.dumps(result))
        written = json.loads((self.downloads / result["file_name"]).read_text(encoding="utf-8"))
        self.assertEqual(written["format"], "cellxplorer-ai-sent-record")
        self.assertEqual(written["scope"], "task")
        self.assertEqual([e["tool"] for e in written["entries"]], ["start_task", "get_task_values"])
        self.assertIn("values themselves are not stored", written["note"])
        again = mcp_router.export_task_sent_record(task["task_id"], self.db)
        self.assertNotEqual(again["file_name"], result["file_name"])
        mcp_tools.call_tool(self.db, "get_library_info", {}, "Codex", "session-ffff6666")
        session = mcp_router.export_session_sent_record("session-ffff6666", self.db)
        document = json.loads((self.downloads / session["file_name"]).read_text(encoding="utf-8"))
        self.assertEqual(document["scope"], "session")
        with self.assertRaises(HTTPException) as caught:
            mcp_router.export_session_sent_record("session-nothere", self.db)
        self.assertEqual(caught.exception.status_code, 404)
        logged = self.db.query(ActivityEvent).filter_by(action="mcp_sent_record_export").all()
        self.assertEqual(len(logged), 3)
        self.assertNotIn("get_task_values", json.dumps([row.details for row in logged]))


class ChangeEventTests(VisibilityBase):
    def test_create_and_change_calls_record_events_with_targets(self):
        task = self.start_for(self.group_sample())
        saved = self.save_task(task, "visibility-0004", title="Fade study")
        events = mcp_changes.since(0)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["text"], "saved analysis 'Fade study'")
        self.assertEqual((events[0]["target_kind"], events[0]["target_id"]), ("analysis", str(saved["analysis_id"])))
        # A repeat of the same save is not a second event.
        self.save_task(task, "visibility-0004", title="Fade study")
        self.assertEqual(len(mcp_changes.since(0)), 1)
        cell = self.cells["c2"]
        structured(call(self.db, "rename_cell", cell_id=cell.id, name="Renamed c2"))
        structured(call(self.db, "rename_cell", cell_id=cell.id, name="Renamed c2"))  # no change
        cell_ids = [self.cells["c1"].id, self.cells["c2"].id]
        group = structured(call(self.db, "create_replicate_group", name="Pair", cell_ids=cell_ids))
        structured(call(self.db, "create_replicate_group", name="Pair", cell_ids=cell_ids))
        texts = [e["text"] for e in mcp_changes.since(0)]
        self.assertEqual(
            texts,
            ["saved analysis 'Fade study'", "renamed cell 'cell-c2' to 'Renamed c2'", "created replicate group 'Pair'"],
        )
        self.assertFalse(group["already_existed"])
        exported = structured(call(self.db, "export_values", task_id=task["task_id"]))
        last = mcp_changes.since(0)[-1]
        self.assertIn(exported["file_name"], last["text"])
        self.assertEqual((last["target_kind"], last["target_id"]), ("task", task["task_id"]))
        self.assertEqual(mcp_changes.since(mcp_changes.latest_seq()), [])
        self.assertEqual(mcp_router.list_ai_changes(0)["latest"], mcp_changes.latest_seq())

    def test_refused_and_failed_calls_make_no_event(self):
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "off", "change": "off"})
        task = self.start_for(self.group_sample())
        call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="x", request_id="visibility-0005")
        call(self.db, "rename_cell", cell_id=self.cells["c1"].id, name="nope")
        self.assertEqual(mcp_changes.since(0), [])
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow", "change": "allow"})
        call(self.db, "rename_cell", cell_id=9999, name="nope")
        self.assertEqual(mcp_changes.since(0), [])

    def test_the_task_list_carries_the_latest_change_number(self):
        before = mcp_router.list_ai_tasks()["latest_change_seq"]
        task = self.start_for(self.group_sample())
        self.save_task(task, "visibility-0006")
        self.assertEqual(mcp_router.list_ai_tasks()["latest_change_seq"], before + 1)

    def test_events_are_bounded_and_texts_cleaned(self):
        for index in range(mcp_changes.MAX_EVENTS + 5):
            mcp_changes.record(
                "rename_cell", {}, {"changed": True, "previous_name": f"a\n{index}", "name": "b" * 300}, "C" * 200
            )
        events = mcp_changes.since(0)
        self.assertEqual(len(events), mcp_changes.MAX_EVENTS)
        self.assertNotIn("\n", events[0]["text"])
        self.assertLessEqual(len(events[0]["text"]), mcp_changes.TEXT_LIMIT)
        self.assertLessEqual(len(events[0]["client_name"]), 80)


class FigureRouteTests(VisibilityBase):
    def test_the_watch_inputs_for_a_plot_and_errors(self):
        task = self.start_for(self.group_sample())
        data = json.loads(mcp_router.get_ai_task_figure(task["task_id"], "p1", self.db).body)
        self.assertTrue(data["figure_available"])
        self.assertEqual((data["family"], data["plot_key"], data["revision"]), ("cycles", "p1", 1))
        self.assertEqual(data["plot"]["tab"], "cycles")
        self.assertTrue(data["result"])
        with self.assertRaises(HTTPException) as caught:
            mcp_router.get_ai_task_figure(task["task_id"], "p9", self.db)
        self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(HTTPException) as caught:
            mcp_router.get_ai_task_figure("t_gone", "p1", self.db)
        self.assertEqual(caught.exception.status_code, 404)

    def test_time_capacity_follows_the_figure_gate(self):
        entry = {
            "plot_key": "p1", "family": "time_capacity", "name": "x", "settings": None, "kept": None, "style": None,
        }
        data = {"samples": [], "title": "t", "revision": 1, "plots": [entry]}
        # The gate is on since Spec 126.18; switched off, the Watch panel says why.
        with mock.patch(
            "app.services.mcp_task_tools.task_specs_and_plots", return_value=({}, [{}], data, [{}])
        ), mock.patch("app.config.MCP_TIME_CAPACITY_FIGURES", False):
            answer = mcp_router.get_ai_task_figure("t_x", "p1", self.db)
        self.assertFalse(answer["figure_available"])
        self.assertIn("not available yet", answer["reason"])


class PersistenceTests(VisibilityBase):
    def restart(self):
        """What a new process does: nothing in memory, then the file is loaded."""
        with mcp_tasks._lock:
            mcp_tasks._tasks.clear()
            mcp_tasks._persist = False
        return mcp_tasks.load_from_disk()

    def test_nothing_is_written_until_the_tasks_are_loaded(self):
        self.start_for(self.group_sample())
        self.assertFalse(mcp_tasks.tasks_file_path().exists())

    def test_round_trip_keeps_everything_that_matters(self):
        mcp_tasks.load_from_disk()
        task = self.start_for(self.group_sample())
        task_id = task["task_id"]
        structured(call(self.db, "update_task", task_id=task_id, expected_revision=1, settings={"cycle_end": 12}))
        structured(call(self.db, "add_task_note", task_id=task_id, text="finding"))
        mcp_router.comment_on_ai_task(task_id, mcp_router.TaskComment(text="comment"))
        structured(call(self.db, "get_task_values", task_id=task_id))
        saved = self.save_task(mcp_tasks.get_task(task_id, touch=False), "visibility-0007")
        before = mcp_tasks.get_task(task_id, touch=False)
        sent_before = mcp_tasks.sent_record(task_id)
        self.assertEqual(self.restart(), 1)
        after = mcp_tasks.get_task(task_id, touch=False)
        for key in ("title", "revision", "settings", "plots", "samples", "actions", "notes", "comments",
                    "saved_analysis_id", "created_at", "updated_at", "state"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["saved_analysis_id"], saved["analysis_id"])
        self.assertEqual(mcp_tasks.sent_record(task_id), sent_before)
        # It works afterwards.
        self.assertEqual(structured(call(self.db, "get_task_values", task_id=task_id))["revision"], 2)
        structured(call(self.db, "update_task", task_id=task_id, expected_revision=2, settings={"cycle_end": 9}))

    def test_every_family_settings_model_round_trips(self):
        for family in mcp_families.TASK_FAMILIES:
            settings = mcp_families.parse_settings(family, None)
            plot = mcp_tasks.TaskPlot("p1", family, "plot", settings, style={"line_width": 2})
            task = mcp_tasks.Task(
                id="t_x", title="t", client_name=None, samples=[], sample_names=[], plots=[plot],
                created=1.0, touched=1.0,
            )
            again = mcp_tasks._task_from_dict(json.loads(json.dumps(mcp_tasks._task_to_dict(task))))
            self.assertEqual(again.plots[0].settings, settings, family)
            self.assertEqual(again.plots[0].style, {"line_width": 2})

    def test_a_working_task_loads_as_failed_and_expiry_still_counts(self):
        now = [5_000_000.0]
        mcp_tasks.set_clock_for_tests(lambda: now[0])
        mcp_tasks.load_from_disk()
        task = self.start_for(self.group_sample())
        mcp_tasks.begin_work(task["task_id"])
        now[0] += 3600
        self.restart()
        loaded = mcp_tasks.get_task(task["task_id"], touch=False)
        self.assertEqual(loaded["state"], "failed")
        last = loaded["actions"][-1]
        self.assertEqual((last["text"], last["outcome"]), ("Interrupted by a restart", "failed"))
        # The restart did not extend the task's life: 24 hours after its last use it is gone.
        now[0] += 23 * 3600 + 1
        self.assertEqual(mcp_tasks.list_tasks(), [])
        self.assertEqual(self.restart(), 0)

    def test_a_task_idle_for_a_day_does_not_load(self):
        now = [5_000_000.0]
        mcp_tasks.set_clock_for_tests(lambda: now[0])
        mcp_tasks.load_from_disk()
        self.start_for(self.group_sample())
        now[0] += 25 * 3600
        self.assertEqual(self.restart(), 0)
        self.assertEqual(json.loads(mcp_tasks.tasks_file_path().read_text(encoding="utf-8"))["tasks"], [])

    def test_held_state_survives_and_sessions_and_approvals_do_not(self):
        mcp_tasks.load_from_disk()
        task, _analysis_id = self.held_task()
        mcp_tools.call_tool(self.db, "get_task", {"task_id": task["task_id"]}, "Codex", "session-gggg7777")
        self.restart()
        self.assertTrue(mcp_tasks.is_held(task["task_id"]))
        self.assertEqual(mcp_tasks.hold_info(task["task_id"])["revision"], 1)
        text = mcp_tasks.tasks_file_path().read_text(encoding="utf-8")
        for word in ("grants", "grant_all", "approval"):
            self.assertNotIn(word, text)

    def test_a_corrupt_file_is_set_aside_and_never_fatal(self):
        path = mcp_tasks.tasks_file_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(mcp_tasks.load_from_disk(), 0)
        aside = list(path.parent.glob("tasks.corrupt-*.json"))
        self.assertEqual(len(aside), 1)
        self.assertEqual(aside[0].read_text(encoding="utf-8"), "{not json")
        # The next change writes a fresh file.
        self.start_for(self.group_sample())
        self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["tasks"]), 1)
        path.write_text(json.dumps({"version": 99, "tasks": []}), encoding="utf-8")
        self.assertEqual(self.restart(), 0)

    def test_one_bad_task_is_skipped_and_the_rest_load(self):
        mcp_tasks.load_from_disk()
        good = self.start_for(self.group_sample(), title="good")
        path = mcp_tasks.tasks_file_path()
        payload = json.loads(path.read_text(encoding="utf-8"))
        broken = copy.deepcopy(payload["tasks"][0])
        broken["id"] = "t_broken"
        broken["plots"][0]["settings"] = {"cycle_start": "not a number"}
        payload["tasks"].append(broken)
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(self.restart(), 1)
        self.assertEqual([t["task_id"] for t in mcp_tasks.list_tasks()], [good["task_id"]])

    def test_at_most_twenty_tasks_load_and_a_failed_write_is_not_fatal(self):
        mcp_tasks.load_from_disk()
        for index in range(3):
            self.start_for(self.group_sample(), title=f"t{index}")
        with mock.patch.object(mcp_tasks, "MAX_TASKS", 2):
            self.assertEqual(self.restart(), 2)
        with mock.patch.object(mcp_tasks.os, "replace", side_effect=OSError("disk full")):
            structured(call(self.db, "start_task", title="more", samples=self.group_sample()))
        self.assertEqual(len(list(mcp_tasks.tasks_file_path().parent.glob("*.tmp-*"))), 0)


if __name__ == "__main__":
    unittest.main()
