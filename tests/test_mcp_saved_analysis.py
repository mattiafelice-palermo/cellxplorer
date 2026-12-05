"""Spec 126.18: finishing a saved analysis through the connection.

CE-line styles under the app's key, updating one saved plot from a task plot, Time/Capacity figures,
the out-of-range point report and deleting an analysis.
"""

import copy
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

from app.models import ActivityEvent, Analysis
from app.routers import analyses as analyses_router
from app.services import mcp_approvals, mcp_connector, mcp_render_queue, mcp_style, mcp_task_tools, mcp_tasks
from app.services.mcp_cycles import SampleRef
from tests import test_mcp_figure_style as style_base
from tests.mcp_client_answer import ClientAnswers, client_call
from tests.test_mcp_figure_style import NODE, node_json

CE = mcp_style.CE_KEY_PREFIX


def ref(kind: str, ident: int) -> SampleRef:
    return SampleRef(kind=kind, id=ident)


class CeLegendKeyTests(unittest.TestCase):
    def test_every_line_key_is_the_apps_own(self):
        if NODE is None:
            self.skipTest("node is not installed")
        case = {"style": None, "cells": [{"cell_id": 12, "label": "A"}], "groups": [{"group_id": 3, "group_name": "G"}]}
        keys = node_json("--series", payload={"cases": [case]})[0]["keys"]
        for kind, ident in (("cell", 12), ("group", 3)):
            for part in (None, "ce", "voltage", "working_potential", "counter_potential"):
                ours, _color_key = mcp_style.series_key(ref(kind, ident), part)
                self.assertEqual(ours, keys[f"{kind}:{ident}:{part or ''}"], (kind, part))

    def test_hiding_the_ce_legend_entries_keeps_the_capacity_entries_and_the_ce_points(self):
        if NODE is None:
            self.skipTest("node is not installed")
        patch = mcp_style.FigureStyle(series=[
            *({"sample": {"kind": "cell", "id": i}, "part": "ce", "show_in_legend": False} for i in (1, 2)),
            {"sample": {"kind": "cell", "id": 1}, "name": "AI SK-01"},
        ])
        style, _changed = mcp_style.apply_figure_style(None, patch)
        case = {"style": style, "cells": [{"cell_id": 1, "label": "long name one"}, {"cell_id": 2, "label": "long name two"}]}
        resolved = node_json("--series", payload={"cases": [case]})[0]["resolved"]
        for ident in (1, 2):
            self.assertFalse(resolved[f"{CE}c{ident}"]["show_in_legend"])
            self.assertFalse(resolved[f"{CE}c{ident}"]["hidden"])  # the CE points are still drawn
            self.assertTrue(resolved[f"c{ident}"]["show_in_legend"])
        self.assertEqual(resolved["c1"]["name"], "AI SK-01")

    def test_old_ce_entries_move_to_the_apps_key(self):
        stored = {
            "series_overrides": {
                "c65": {"name": "AI SK-01"},
                "ce:c65": {"show_in_legend": True, "name": "AI SK-01 CE", "opacity": 0.5},
                f"{CE}c65": {"show_in_legend": False},
                "ce:g4": {"marker_open": True},
            },
            "series_order": ["c65", "ce:c65", f"{CE}c65"],
        }
        full = mcp_style.normalize_style(stored)
        overrides = full["series_overrides"]
        self.assertNotIn("ce:c65", overrides)
        self.assertNotIn("ce:g4", overrides)
        # The entry under the app's key is what the app shows today, so it wins field by field.
        self.assertEqual(overrides[f"{CE}c65"], {"show_in_legend": False, "name": "AI SK-01 CE", "opacity": 0.5})
        self.assertEqual(overrides[f"{CE}g4"], {"marker_open": True})
        self.assertEqual(overrides["c65"], {"name": "AI SK-01"})
        self.assertEqual(full["series_order"], ["c65", f"{CE}c65"])
        self.assertIn("ce:c65", stored["series_overrides"])  # the input is not changed in place

    def test_a_write_repairs_a_stored_style_and_the_view_reads_it(self):
        stored = {"series_overrides": {"ce:c65": {"show_in_legend": True, "name": "AI SK-01 CE"}}}
        patch = mcp_style.FigureStyle(series=[{"sample": {"kind": "cell", "id": 65}, "part": "ce", "show_in_legend": False}])
        style, _changed = mcp_style.apply_figure_style(stored, patch)
        self.assertEqual(style["series_overrides"], {f"{CE}c65": {"show_in_legend": False, "name": "AI SK-01 CE"}})
        view = mcp_style.view_style(stored)["series"]
        self.assertEqual(view, [{"sample": {"kind": "cell", "id": 65}, "part": "ce", "show_in_legend": True, "name": "AI SK-01 CE"}])


class CeLegendTaskTests(style_base.StyleBase):
    def test_set_figure_style_stores_the_ce_line_under_the_apps_key(self):
        task = self.start()
        cell = self.cells["c2"].id
        call = style_base.call
        result = style_base.structured(self.set_style(task, {"series": [
            {"sample": {"kind": "cell", "id": cell}, "part": "ce", "show_in_legend": False},
        ]}))
        self.assertGreater(result["revision"], task["revision"])
        style = style_base.structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        ce_entries = [e for e in style["series"] if e.get("part") == "ce"]
        self.assertEqual(ce_entries, [{"sample": {"kind": "cell", "id": cell}, "part": "ce", "show_in_legend": False}])
        from app.services import mcp_task_tools

        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]["series_overrides"]
        self.assertEqual(stored, {f"{CE}c{cell}": {"show_in_legend": False}})


# ------------------------------------------------------------------ update_saved_plot

call = style_base.call
structured = style_base.structured


def text(result):
    return result["content"][0]["text"]


class SavedAnalysisBase(style_base.StyleBase):
    """An analysis with two saved plots, as the scientist made it; change is allowed unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow", "change": "allow"})
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"change": "ask"})
        task = self.start()
        saved = structured(call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Six-cell", request_id="six-cell-1"))
        self.analysis_id, self.plot_id = saved["analysis_id"], saved["plot_id"]
        analysis = self.db.get(Analysis, self.analysis_id)
        spec = copy.deepcopy(analysis.spec)
        second = copy.deepcopy(spec["saved_plots"][0])
        second.update(id="second-plot", name="Second")
        second.setdefault("presentation", {}).setdefault("plot_styles", {})["cycles"] = {"plot_title": "Untouched", "line_width": 5}
        spec["saved_plots"].append(second)
        # The scientist hid one sample in the first plot; an update must keep that.
        spec["saved_plots"][0]["selection"] = {**(spec["saved_plots"][0].get("selection") or {}), "hidden_keys": ["c999"]}
        analysis.spec = spec
        self.db.commit()
        self.before = copy.deepcopy(self.db.get(Analysis, self.analysis_id).spec)

    def spec(self):
        self.db.expire_all()
        return self.db.get(Analysis, self.analysis_id).spec

    def task_from_plot(self):
        return structured(call(self.db, "start_task_from_analysis", analysis_id=self.analysis_id, plot_id=self.plot_id))

    def hide_ce_legend(self, task):
        cell = self.cells["c2"].id
        return structured(self.set_style(task, {"series": [
            {"sample": {"kind": "cell", "id": cell}, "part": "ce", "show_in_legend": False},
        ]}))

    def update(self, task, **extra):
        return call(
            self.db, "update_saved_plot", task_id=task["task_id"], expected_revision=task["revision"],
            analysis_id=self.analysis_id, plot_id=extra.pop("plot_id", self.plot_id), **extra,
        )


DELETE_SESSION = "saved-analysis-session-1"


class UpdateSavedPlotTests(SavedAnalysisBase):
    def test_style_only_changes_that_plot_and_nothing_else(self):
        task = self.hide_ce_legend(self.task_from_plot())
        result = structured(self.update(task, apply="style"))
        self.assertTrue(result["changed"])
        spec = self.spec()
        first, second = spec["saved_plots"]
        old_first, old_second = self.before["saved_plots"]
        cell = self.cells["c2"].id
        self.assertEqual(
            first["presentation"]["plot_styles"]["cycles"]["series_overrides"],
            {f"{CE}c{cell}": {"show_in_legend": False}},
        )
        for key in ("id", "name", "tab", "selection", "computation", "aggregation", "created_at"):
            self.assertEqual(first.get(key), old_first.get(key), key)
        self.assertEqual(second, old_second)
        self.assertEqual(spec["selection"], self.before["selection"])
        self.assertEqual(spec["title"], self.before["title"])
        # The first plot is what the editor opens with, so the analysis-level view follows it.
        self.assertEqual(spec["presentation"], first["presentation"])
        events = self.db.query(ActivityEvent).filter_by(action="ai_update_saved_plot").all()
        self.assertEqual(len(events), 1)
        self.assertIn("Updated the style of plot", structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"][-1]["text"])

    def test_the_same_update_twice_changes_nothing_the_second_time(self):
        task = self.hide_ce_legend(self.task_from_plot())
        self.assertTrue(structured(self.update(task))["changed"])
        modified = self.db.get(Analysis, self.analysis_id).modified_at
        again = structured(self.update(task))
        self.assertFalse(again["changed"])
        self.assertIn("nothing changed", again["summary"])
        self.db.expire_all()
        self.assertEqual(self.db.get(Analysis, self.analysis_id).modified_at, modified)

    def test_settings_mode_takes_the_task_settings(self):
        task = self.task_from_plot()
        task = structured(call(
            self.db, "update_task", task_id=task["task_id"], expected_revision=task["revision"],
            settings={"cycle_end": 4},
        ))
        structured(self.update(task, apply="style_and_settings"))
        first = self.spec()["saved_plots"][0]
        self.assertNotEqual(first["computation"], self.before["saved_plots"][0]["computation"])
        self.assertEqual(first["selection"], self.before["saved_plots"][0]["selection"])
        self.assertEqual(self.spec()["saved_plots"][1], self.before["saved_plots"][1])

    def test_a_second_plot_leaves_the_analysis_level_view(self):
        task = self.hide_ce_legend(self.task_from_plot())
        structured(self.update(task, apply="style", plot_id="second-plot"))
        spec = self.spec()
        self.assertEqual(spec["presentation"], self.before["presentation"])
        self.assertEqual(spec["saved_plots"][0], self.before["saved_plots"][0])
        second = spec["saved_plots"][1]["presentation"]["plot_styles"]["cycles"]
        self.assertNotIn("plot_title", second)  # the task's style replaces the plot's style

    def test_refusals_change_nothing(self):
        task = self.hide_ce_legend(self.task_from_plot())
        stale = call(
            self.db, "update_saved_plot", task_id=task["task_id"], expected_revision=task["revision"] - 1,
            analysis_id=self.analysis_id, plot_id=self.plot_id,
        )
        self.assertIn("pass the revision you checked", text(stale))
        self.assertIn("no saved plot 'nope'", text(self.update(task, plot_id="nope")))
        self.assertIn("No analysis with ID", text(call(
            self.db, "update_saved_plot", task_id=task["task_id"], expected_revision=task["revision"],
            analysis_id=999999, plot_id=self.plot_id,
        )))
        # A plot of another kind.
        analysis = self.db.get(Analysis, self.analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["saved_plots"][1]["tab"] = "dcir"
        analysis.spec = spec
        self.db.commit()
        before = copy.deepcopy(self.spec())
        self.assertIn("only be updated from a task plot of its own kind", text(self.update(task, plot_id="second-plot")))
        self.assertEqual(self.spec(), before)
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_update_saved_plot").count(), 0)

    def test_settings_never_add_samples(self):
        samples = [*self.samples(), {"kind": "cell", "id": self.cells["c3"].id}]
        task = structured(call(self.db, "start_task", title="more", samples=samples, settings={"cycle_end": 10}))
        refused = self.update(task, apply="style_and_settings")
        self.assertIn("never adds samples", text(refused))
        self.assertEqual(self.spec(), self.before)
        # The style alone may still be applied.
        self.assertTrue(structured(self.update(task, apply="style"))["changed"])
        self.assertEqual(self.spec()["selection"], self.before["selection"])

    def test_a_concurrent_change_is_retried_once_then_refused(self):
        task = self.hide_ce_legend(self.task_from_plot())
        real = analyses_router.update_analysis
        changed = HTTPException(409, {"code": "analysis_changed", "message": "changed"})
        with mock.patch.object(analyses_router, "update_analysis", side_effect=[changed, mock.DEFAULT]) as update:
            update.side_effect = [changed, lambda *a, **k: real(*a, **k)]
            self.assertTrue(structured(self.update(task, apply="style"))["changed"])
        self.assertEqual(update.call_count, 2)
        task2 = self.hide_ce_legend(structured(call(self.db, "get_task", task_id=task["task_id"])))
        before = copy.deepcopy(self.spec())
        with mock.patch.object(analyses_router, "update_analysis", side_effect=[changed, changed]):
            refused = self.update(task2, apply="style", plot_id="second-plot")
        self.assertIn("twice in a row; nothing was changed", text(refused))
        self.assertEqual(self.spec(), before)

    def test_the_approval_names_the_plot_and_what_stays(self):
        # Spec 126.20: asked in the client's own question; the real names stay with the approval on the server.
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        task = self.hide_ce_legend(self.task_from_plot())
        seen = {}

        def answer(event):
            seen["event"] = event
            seen["details"] = list(mcp_approvals._approvals[event["approval_id"]].details)
            return "deny"

        with mock.patch.object(mcp_approvals, "WAIT_SECONDS", 5), ClientAnswers(answer):
            declined = client_call(
                self.db, "update_saved_plot",
                {"task_id": task["task_id"], "expected_revision": task["revision"], "analysis_id": self.analysis_id,
                 "plot_id": self.plot_id, "apply": "style"},
                "Codex", DELETE_SESSION,
            )
        self.assertIn("The scientist declined", text(declined))
        self.assertEqual(seen["event"]["category"], "change")
        self.assertFalse(seen["event"]["once_only"])
        details = "\n".join(seen["details"])
        self.assertIn("Analysis: 'Six-cell'", details)
        self.assertIn("Applies: the figure style only", details)
        self.assertIn("Unchanged: the other plots", details)
        self.assertEqual(self.spec(), self.before)


# ------------------------------------------------------------------ deletion


class DeleteAnalysisTests(SavedAnalysisBase):
    def setUp(self):
        super().setUp()
        other = structured(call(
            self.db, "save_as_new_analysis", task_id=self.start()["task_id"], title="Keep me", request_id="keep-me-1"))
        self.keep_id = other["analysis_id"]
        wait = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 0.05)
        wait.start()
        self.addCleanup(wait.stop)

    def delete(self, title="Six-cell", analysis_id=None, answer=None):
        """A deletion from a client that asks; ``answer`` is the scientist's in the client's question (Spec 126.20)."""
        with ClientAnswers(answer) as answers:
            result = client_call(
                self.db, "delete_analysis", {"analysis_id": analysis_id or self.analysis_id, "title": title},
                "Codex", DELETE_SESSION,
            )
        self.asked = answers.asked
        self.answer_errors = answers.errors
        return result

    def test_the_preview_says_what_goes_and_what_stays(self):
        task = self.task_from_plot()
        preview = structured(call(self.db, "preview_analysis_deletion", analysis_id=self.analysis_id))
        self.assertTrue(preview["can_delete"])
        self.assertEqual(preview["saved_plots"], 2)
        self.assertEqual(preview["saved_plots_by_kind"], {"Cycles": 2})
        # The task that saved it and the task started from it.
        self.assertEqual(
            sorted(t["links"][0] for t in preview["tasks"]), ["saved_into", "started_from"]
        )
        self.assertIn({"task_id": task["task_id"], "title": task["title"], "links": ["started_from"]}, preview["tasks"])
        self.assertIn("no cell data is touched", preview["summary"])
        self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))

    def test_deletion_always_asks_and_only_once(self):
        # Change is set to Allow, yet deleting still asks, and only "Allow once" or "Deny" are offered.
        seen = {}

        def answer(event):
            seen["event"] = event
            for choice in ("category", "all"):
                with self.assertRaises(ValueError):
                    mcp_approvals.decide(event["approval_id"], choice, session_id=DELETE_SESSION)
            self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))
            return "once"

        done = structured(self.delete(answer=answer))
        self.assertEqual(self.answer_errors, [])
        event = seen["event"]
        self.assertTrue(event["once_only"])
        self.assertIn("This cannot be undone.", event["consequences"])
        self.assertIn("Saved plots removed: 2 (2 Cycles)", event["consequences"])
        self.assertTrue(done["deleted"])
        self.db.expire_all()
        self.assertIsNone(self.db.get(Analysis, self.analysis_id))
        self.assertIsNotNone(self.db.get(Analysis, self.keep_id))
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="ai_delete_analysis").count(), 1)

    def test_a_session_grant_does_not_cover_a_deletion(self):
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        task = self.hide_ce_legend(self.task_from_plot())
        arguments = {
            "task_id": task["task_id"], "expected_revision": task["revision"], "analysis_id": self.analysis_id,
            "plot_id": self.plot_id, "apply": "style",
        }
        with ClientAnswers("category") as granted:
            self.assertTrue(structured(client_call(self.db, "update_saved_plot", arguments, "Codex", DELETE_SESSION))["changed"])
        self.assertEqual(len(granted.asked), 1)
        with ClientAnswers(None) as covered:
            # The grant covers ordinary changes ...
            self.assertFalse(client_call(self.db, "update_saved_plot", arguments, "Codex", DELETE_SESSION)["isError"])
        self.assertEqual(covered.asked, [])
        # ... but a deletion still asks, and nobody answered.
        pending = self.delete()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(pending["structuredContent"]["state"], "unanswered")
        self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))

    def test_off_refuses(self):
        mcp_connector.set_connector(self.db, policies={"change": "off"})
        self.assertIn("off in Settings", text(self.delete(answer="once")))
        self.assertEqual(self.asked, [])
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))

    def test_a_wrong_title_is_refused_before_asking(self):
        refused = self.delete(title="Keep me", answer="once")
        self.assertIn("is titled 'Six-cell', not 'Keep me'", text(refused))
        self.assertEqual(self.asked, [])
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))

    def test_a_held_copy_cannot_be_deleted(self):
        task = self.task_from_plot()
        mcp_tasks.take_over(task["task_id"], task["revision"], self.analysis_id)
        preview = structured(call(self.db, "preview_analysis_deletion", analysis_id=self.analysis_id))
        self.assertFalse(preview["can_delete"])
        self.assertIn("cannot be deleted while", text(self.delete()))
        self.assertIsNotNone(self.db.get(Analysis, self.analysis_id))

    def test_tasks_lose_the_link_to_a_deleted_analysis(self):
        task = self.task_from_plot()
        self.assertEqual(structured(self.delete(answer="once"))["tasks_unlinked"], 2)  # the saving task and this one
        self.assertEqual(mcp_tasks.tasks_linked_to_analysis(self.analysis_id), [])
        self.assertFalse(call(self.db, "get_task", task_id=task["task_id"])["isError"])


# ------------------------------------------------------------------ points outside an axis range


class OutsideRangeTests(unittest.TestCase):
    def test_the_report_names_the_axis_and_keeps_the_points(self):
        structured_result = {"summary": "Drew the plot."}
        finished = mock.Mock(outside_range=[{
            "axis": "y", "title": "Voltage (V)", "range": [2.7, 3.7], "below": 1, "above": 0,
            "min": 0.1624, "max": 0.1624, "lines": ["LRC SK-07"],
        }])
        mcp_task_tools.report_outside_range(structured_result, finished)
        self.assertEqual(structured_result["outside_axis_range"][0]["below"], 1)
        self.assertIn("1 point outside the y axis range", structured_result["summary"])
        self.assertIn("LRC SK-07", structured_result["summary"])
        self.assertIn("widen or clear the range", structured_result["summary"])

    def test_nothing_is_added_when_every_point_is_drawn(self):
        structured_result = {"summary": "Drew the plot."}
        mcp_task_tools.report_outside_range(structured_result, mock.Mock(outside_range=None))
        self.assertEqual(structured_result, {"summary": "Drew the plot."})

    def test_notes_are_kept_only_while_the_request_is_being_drawn(self):
        mcp_render_queue.reset_for_tests()
        self.addCleanup(mcp_render_queue.reset_for_tests)
        request = mcp_render_queue.submit(
            task_id="t_1", revision=1, spec={}, plot={"id": "p", "tab": "cycles"}, family="cycles",
            result_key=None, fmt="png", width=800, height=None,
        )
        note = [{"axis": "y", "below": 1}]
        self.assertFalse(mcp_render_queue.set_outside_range(request.id, note))
        mcp_render_queue.try_claim()
        self.assertTrue(mcp_render_queue.set_outside_range(request.id, note))
        self.assertEqual(mcp_render_queue.get(request.id).outside_range, note)


if __name__ == "__main__":
    unittest.main()
