"""MCP library changes and exports, and the analysis write guard (Spec 126.11)."""

import copy
import csv
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import timezone
from pathlib import Path
from unittest import mock

from fastapi import FastAPI, HTTPException

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from tests.mcp_client_answer import ClientAnswers, client_call
from app.models import ActivityEvent, Analysis, Cell, Folder, ReplicateGroup
from app.routers import analyses as analyses_router
from app.routers import replicates as replicates_router
from app.routers import settings as settings_router
from app.db import get_db
from app.services import (
    download_registry,
    mcp_connector,
    mcp_exports,
    mcp_library_tools,
    mcp_render_queue,
    mcp_tasks,
    mcp_tools,
    windows_known_folders,
)
from tests import test_mcp_tasks as tasks_base
from tests.test_mcp_connector import asgi_request

structured = tasks_base.structured


def call(db, tool, /, **arguments):
    """The tasks tests' ``call``, but a tool may take an argument named ``name``."""
    return mcp_tools.call_tool(db, tool, arguments)


def error_text(result):
    assert result["isError"], result
    return result["content"][0]["text"]


class LibraryBase(tasks_base.TasksBase):
    def setUp(self):
        super().setUp()
        self.downloads = Path(self.temp.name) / "downloads"
        self.downloads.mkdir()
        patcher = mock.patch.object(download_registry, "_PATH", Path(self.temp.name) / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        settings_router._set_setting(self.db, settings_router.DOWNLOAD_FOLDER_KEY, str(self.downloads))
        self.db.commit()
        self.addCleanup(self.reset_policies)
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow", "change": "allow"})

    def reset_policies(self):
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "ask", "change": "ask"})

    def start_for(self, samples, title="WP7 retention", **settings):
        return structured(
            call(self.db, "start_task", title=title, samples=samples, settings={"cycle_end": 10, **settings})
        )

    def save_task(self, task, request_id, title=None, **extra):
        return structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title=title or task["title"],
                 request_id=request_id, **extra)
        )

    def group_sample(self):
        return [{"kind": "group", "id": self.group.id}]

    def cell_sample(self, name):
        return [{"kind": "cell", "id": self.cells[name].id}]

    def analysis(self, analysis_id):
        self.db.expire_all()
        return self.db.get(Analysis, analysis_id)

    def activity(self, action):
        return self.db.query(ActivityEvent).filter_by(action=action).all()


# ----------------------------------------------------------------- the D12 guard


class WriteGuardTests(LibraryBase):
    def make(self):
        task = self.start_for(self.group_sample())
        return self.save_task(task, "guard-0001")["analysis_id"]

    def put(self, analysis_id, **fields):
        return analyses_router.update_analysis(analysis_id, analyses_router.AnalysisUpdate(**fields), self.db)

    def test_a_stale_precondition_is_refused_and_changes_nothing(self):
        analysis_id = self.make()
        analysis = self.analysis(analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["title"] = "ignored"
        spec["marker"] = "stale write"
        with self.assertRaises(HTTPException) as caught:
            self.put(analysis_id, spec=spec, expected_modified_at="2000-01-01T00:00:00")
        self.assertEqual(caught.exception.status_code, 409)
        detail = caught.exception.detail
        self.assertEqual(detail["code"], "analysis_changed")
        self.assertEqual(detail["modified_at"], analysis.modified_at.isoformat())
        self.assertNotIn("marker", self.analysis(analysis_id).spec)

    def test_an_equal_precondition_writes_and_the_response_time_can_be_sent_back(self):
        analysis_id = self.make()
        spec = copy.deepcopy(self.analysis(analysis_id).spec)
        spec["marker"] = "one"
        first = self.put(analysis_id, spec=spec, expected_modified_at=self.analysis(analysis_id).modified_at.isoformat())
        self.assertEqual(self.analysis(analysis_id).spec["marker"], "one")
        # The response carries the timestamp as just set (with an offset); the stored row has none.
        # Both name the same instant, so the editor can send back what it received.
        spec["marker"] = "two"
        self.put(analysis_id, spec=spec, expected_modified_at=first["modified_at"])
        self.assertEqual(self.analysis(analysis_id).spec["marker"], "two")
        naive = self.analysis(analysis_id).modified_at.replace(tzinfo=None).isoformat()
        spec["marker"] = "three"
        self.put(analysis_id, spec=spec, expected_modified_at=naive)
        self.assertEqual(self.analysis(analysis_id).spec["marker"], "three")
        zulu = self.analysis(analysis_id).modified_at.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        spec["marker"] = "four"
        self.put(analysis_id, spec=spec, expected_modified_at=zulu)
        self.assertEqual(self.analysis(analysis_id).spec["marker"], "four")

    def test_unreadable_preconditions_are_refused(self):
        analysis_id = self.make()
        for value in ("not a time", ""):
            with self.assertRaises(HTTPException) as caught:
                self.put(analysis_id, title="Renamed", expected_modified_at=value)
            self.assertEqual(caught.exception.status_code, 409)
        self.assertNotEqual(self.analysis(analysis_id).title, "Renamed")

    def test_requests_without_the_field_behave_as_before(self):
        analysis_id = self.make()
        spec = copy.deepcopy(self.analysis(analysis_id).spec)
        spec["marker"] = "unguarded"
        self.put(analysis_id, spec=spec)
        self.assertEqual(self.analysis(analysis_id).spec["marker"], "unguarded")
        with self.assertRaises(HTTPException) as caught:
            self.put(99999, spec=spec)
        self.assertEqual(caught.exception.status_code, 404)

    def test_a_filing_change_bumps_the_time_so_an_old_editor_is_refused(self):
        analysis_id = self.make()
        before = self.analysis(analysis_id).modified_at.isoformat()
        time.sleep(0.01)
        folder = Folder(name="F")
        self.db.add(folder)
        self.db.commit()
        self.put(analysis_id, folder_id=folder.id)
        with self.assertRaises(HTTPException):
            self.put(analysis_id, title="Late", expected_modified_at=before)

    def test_the_refusal_is_a_409_with_a_machine_readable_body_over_http(self):
        analysis_id = self.make()
        app = FastAPI()
        app.include_router(analyses_router.router)
        app.dependency_overrides[get_db] = lambda: self.db
        status, _headers, body = asgi_request(
            app, "PUT", f"/api/analyses/{analysis_id}",
            body={"title": "X", "spec": self.analysis(analysis_id).spec, "expected_modified_at": "2001-01-01T00:00:00"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["detail"]["code"], "analysis_changed")
        self.assertIn("modified_at", body["detail"])
        ok_status, _h, ok = asgi_request(
            app, "PUT", f"/api/analyses/{analysis_id}",
            body={"title": "X", "spec": self.analysis(analysis_id).spec,
                  "expected_modified_at": self.analysis(analysis_id).modified_at.isoformat()},
        )
        self.assertEqual(ok_status, 200)
        self.assertEqual(ok["title"], "X")


# ------------------------------------------------------------- add_plots_to_analysis


class AddPlotsTests(LibraryBase):
    def target(self):
        task = self.start_for(self.group_sample())
        return self.save_task(task, "target-001", title="Target")

    def second_task(self, sample, **settings):
        return self.start_for(sample, title="Extra plot", **settings)

    def add(self, task, analysis_id, **extra):
        return call(self.db, "add_plots_to_analysis", task_id=task["task_id"], analysis_id=analysis_id, **extra)

    def test_a_new_sample_is_added_hidden_in_the_earlier_plots_and_the_new_plot_shows_only_its_own(self):
        saved = self.target()
        before = copy.deepcopy(self.analysis(saved["analysis_id"]).spec)
        c3 = self.cell_sample("c3")
        task = self.second_task(c3, quantity="charge_capacity")
        result = structured(self.add(task, saved["analysis_id"]))
        self.assertEqual(result["new_samples"], 1)
        spec = self.analysis(saved["analysis_id"]).spec
        entries = [(e["kind"], e["ref_id"]) for e in spec["selection"]["entries"]]
        self.assertEqual(entries, [("replicate_group", self.group.id), ("cell", self.cells["c3"].id)])
        first, second = spec["saved_plots"]
        self.assertEqual(first["id"], before["saved_plots"][0]["id"])
        self.assertEqual(first["computation"], before["saved_plots"][0]["computation"])
        hidden = [(e["cell_id"], e["entry_kind"], e["entry_ref_id"]) for e in first["selection"]["exclusions"]]
        self.assertEqual(hidden, [(self.cells["c3"].id, "cell", self.cells["c3"].id)])
        # The analysis-level view mirrors the plot it matched, so the editor opens it unchanged.
        self.assertEqual(spec["selection"]["exclusions"], first["selection"]["exclusions"])
        self.assertEqual(spec["presentation"], first["presentation"])
        self.assertEqual(spec["computation"], first["computation"])
        self.assertEqual(spec["aggregation"], first["aggregation"])
        # The new plot hides the group the task did not ask for.
        self.assertEqual(second["selection"]["hidden_replicate_group_ids"], [self.group.id])
        self.assertEqual(second["selection"]["exclusions"], [])
        self.assertEqual(second["name"], "Extra plot")
        self.assertEqual([p["name"] for p in result["added_plots"]], ["Extra plot"])

    def test_names_are_made_unique_and_repeating_the_call_adds_nothing(self):
        saved = self.target()
        task = self.start_for(self.group_sample(), quantity="charge_capacity")
        first = structured(self.add(task, saved["analysis_id"]))
        self.assertEqual(first["added_plots"][0]["name"], "WP7 retention (2)")
        again = structured(self.add(task, saved["analysis_id"]))
        self.assertEqual(again["added_plots"], [])
        self.assertEqual(len(again["already_present"]), 1)
        self.assertEqual(len(self.analysis(saved["analysis_id"]).spec["saved_plots"]), 2)
        # A changed revision is a new plot.
        revised = structured(call(self.db, "update_task", task_id=task["task_id"],
                                  expected_revision=task["revision"], settings={"cycle_end": 5}))
        third = structured(self.add(revised, saved["analysis_id"]))
        self.assertEqual(third["added_plots"][0]["name"], "WP7 retention (3)")

    def test_plot_keys_choose_which_plots_are_added(self):
        saved = self.target()
        task = self.start_for(self.group_sample())
        two = structured(call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1,
                              family="cycles", settings={"quantity": "charge_capacity", "cycle_end": 10}))
        keys = [p["plot_key"] for p in two["plots"]]
        result = structured(self.add(task, saved["analysis_id"], plot_keys=[keys[1]]))
        self.assertEqual(len(result["added_plots"]), 1)
        self.assertIn(f"-{keys[1]}-", result["added_plots"][0]["plot_id"])
        bad = call(self.db, "add_plots_to_analysis", task_id=task["task_id"], analysis_id=saved["analysis_id"], plot_keys=["nope"])
        self.assertIn("no plot 'nope'", error_text(bad))

    def test_the_write_is_guarded_and_retried_once_after_a_change_elsewhere(self):
        saved = self.target()
        task = self.second_task(self.cell_sample("c3"))
        real = analyses_router.update_analysis
        raced = []

        def racing(analysis_id, request, db):
            if not raced:
                raced.append(request.expected_modified_at)
                real(analysis_id, analyses_router.AnalysisUpdate(title="Renamed meanwhile"), db)
            return real(analysis_id, request, db)

        with mock.patch.object(analyses_router, "update_analysis", racing):
            result = structured(self.add(task, saved["analysis_id"]))
        self.assertEqual(len(result["added_plots"]), 1)
        analysis = self.analysis(saved["analysis_id"])
        self.assertEqual(analysis.title, "Renamed meanwhile")  # the other change survived
        self.assertEqual(len(analysis.spec["saved_plots"]), 2)
        self.assertTrue(raced[0])

    def test_two_changes_in_a_row_leave_the_analysis_alone(self):
        saved = self.target()
        task = self.second_task(self.cell_sample("c3"))
        real = analyses_router.update_analysis
        count = []

        def racing(analysis_id, request, db):
            count.append(1)
            real(analysis_id, analyses_router.AnalysisUpdate(title=f"Race {len(count)}"), db)
            return real(analysis_id, request, db)

        with mock.patch.object(analyses_router, "update_analysis", racing):
            result = self.add(task, saved["analysis_id"])
        self.assertIn("changed elsewhere", error_text(result))
        self.assertEqual(len(self.analysis(saved["analysis_id"]).spec["saved_plots"]), 1)

    def test_an_analysis_without_plots_takes_the_first_plot_as_its_view(self):
        from app.services import analysis_engine as engine
        from app.services.entity_ids import next_analysis_id

        empty = Analysis(id=next_analysis_id(self.db), title="Empty", spec=engine.default_spec("Empty"))
        self.db.add(empty)
        self.db.commit()
        task = self.second_task(self.cell_sample("c2"), quantity="charge_capacity")
        structured(self.add(task, empty.id))
        spec = self.analysis(empty.id).spec
        plot = spec["saved_plots"][0]
        self.assertEqual(spec["presentation"], plot["presentation"])
        self.assertEqual(spec["computation"], plot["computation"])
        self.assertEqual([(e["kind"], e["ref_id"]) for e in spec["selection"]["entries"]], [("cell", self.cells["c2"].id)])

    def test_errors_name_the_problem_and_change_nothing(self):
        saved = self.target()
        task = self.second_task(self.cell_sample("c3"))
        self.assertIn("No analysis with ID 9999", error_text(self.add(task, 9999)))
        gone = call(self.db, "add_plots_to_analysis", task_id="t_gone", analysis_id=saved["analysis_id"])
        self.assertIn("t_gone", error_text(gone))
        self.assertEqual(len(self.analysis(saved["analysis_id"]).spec["saved_plots"]), 1)

    def test_it_logs_activity_and_the_task_action(self):
        saved = self.target()
        task = self.second_task(self.cell_sample("c3"))
        structured(self.add(task, saved["analysis_id"]))
        events = self.activity("ai_add_plots_to_analysis")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].entity_id, saved["analysis_id"])
        self.assertEqual(set(events[0].details), {"client", "session", "task", "plots", "new_samples"})
        actions = [a["text"] for a in structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"]]
        self.assertTrue(any(text.startswith("Added 1 plot to analysis 'Target'") for text in actions), actions)


# ----------------------------------------------------------------- filing and saving


class FilingTests(LibraryBase):
    def setUp(self):
        super().setUp()
        self.folder = Folder(name="Results")
        self.other = Folder(name="Other")
        self.db.add_all([self.folder, self.other])
        self.db.commit()

    def saved(self, request_id, title="Retention", **extra):
        task = self.start_for(self.group_sample())
        return self.save_task(task, request_id, title=title, **extra)

    def test_file_and_unfile(self):
        saved = self.saved("file-0001")
        result = structured(call(self.db, "file_analysis", analysis_id=saved["analysis_id"], folder_id=self.folder.id))
        self.assertEqual(result["folder"], {"id": self.folder.id, "name": "Results"})
        self.assertEqual(self.analysis(saved["analysis_id"]).folder_id, self.folder.id)
        back = structured(call(self.db, "file_analysis", analysis_id=saved["analysis_id"], unfile=True))
        self.assertIsNone(back["folder"])
        self.assertEqual(back["previous_folder_id"], self.folder.id)
        self.assertIsNone(self.analysis(saved["analysis_id"]).folder_id)
        self.assertEqual(len(self.activity("ai_file_analysis")), 2)

    def test_the_routes_rules_apply(self):
        first = self.saved("file-0002")
        structured(call(self.db, "file_analysis", analysis_id=first["analysis_id"], folder_id=self.folder.id))
        second = self.saved("file-0003")
        clash = call(self.db, "file_analysis", analysis_id=second["analysis_id"], folder_id=self.folder.id)
        self.assertIn("already exists in this folder", error_text(clash))
        self.assertIsNone(self.analysis(second["analysis_id"]).folder_id)
        self.assertIn("No such folder", error_text(call(self.db, "file_analysis", analysis_id=second["analysis_id"], folder_id=999)))
        self.assertIn("No analysis with ID 999", error_text(call(self.db, "file_analysis", analysis_id=999, folder_id=self.folder.id)))

    def test_exactly_one_target_is_required(self):
        saved = self.saved("file-0004")
        both = call(self.db, "file_analysis", analysis_id=saved["analysis_id"], folder_id=self.folder.id, unfile=True)
        neither = call(self.db, "file_analysis", analysis_id=saved["analysis_id"])
        self.assertIn("either folder_id or unfile", error_text(both))
        self.assertIn("either folder_id or unfile", error_text(neither))

    def test_save_as_new_analysis_can_file_in_a_folder(self):
        saved = self.saved("file-0005", folder_id=self.folder.id)
        self.assertEqual(saved["folder_id"], self.folder.id)
        self.assertEqual(self.analysis(saved["analysis_id"]).folder_id, self.folder.id)
        # Titles are unique per folder: the same title elsewhere needs no number.
        elsewhere = self.saved("file-0006", folder_id=self.other.id)
        self.assertEqual(elsewhere["title"], "Retention")
        clash = self.saved("file-0007", folder_id=self.folder.id)
        self.assertEqual(clash["title"], "Retention (2)")
        # A repeat returns the same analysis.
        task = self.start_for(self.group_sample())
        first = self.save_task(task, "file-0008", title="Again", folder_id=self.folder.id)
        repeat = self.save_task(task, "file-0008", title="Again", folder_id=self.folder.id)
        self.assertTrue(repeat["already_saved"])
        self.assertEqual(repeat["analysis_id"], first["analysis_id"])
        bad = call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="x", request_id="file-0009", folder_id=777)
        self.assertIn("No folder with ID 777", error_text(bad))


# ----------------------------------------------------------------- replicate groups


class ReplicateGroupTests(LibraryBase):
    def ids(self, *names):
        return [self.cells[n].id for n in names]

    def test_create_group_with_folders(self):
        folder = Folder(name="Groups")
        self.db.add(folder)
        self.db.commit()
        result = structured(call(self.db, "create_replicate_group", name="New group", cell_ids=self.ids("c1", "c2", "c3"),
                                 folder_ids=[folder.id]))
        self.assertFalse(result["already_existed"])
        group = self.db.get(ReplicateGroup, result["group_id"])
        self.assertEqual([l.cell_id for l in group.cell_links], self.ids("c1", "c2", "c3"))
        self.assertEqual([l.folder_id for l in group.folder_links], [folder.id])
        events = self.activity("ai_create_replicate_group")
        self.assertEqual((events[0].entity_type, events[0].entity_id), ("replicate_group", group.id))

    def test_a_repeat_with_the_same_cells_returns_the_group_and_other_clashes_are_refused(self):
        first = structured(call(self.db, "create_replicate_group", name="Twins", cell_ids=self.ids("c1", "c2")))
        again = structured(call(self.db, "create_replicate_group", name="Twins", cell_ids=self.ids("c2", "c1")))
        self.assertTrue(again["already_existed"])
        self.assertEqual(again["group_id"], first["group_id"])
        self.assertEqual(self.db.query(ReplicateGroup).filter_by(name="Twins").count(), 1)
        clash = call(self.db, "create_replicate_group", name="Twins", cell_ids=self.ids("c1", "c3"))
        self.assertIn("Replicate group already exists", error_text(clash))

    def test_the_services_rules_are_the_routes_rules(self):
        cases = [
            (dict(name="  ", cell_ids=self.ids("c1", "c2")), 400, "needs a name"),
            (dict(name="One", cell_ids=self.ids("c1")), 400, "at least two cells"),
            (dict(name="Ghost", cell_ids=[self.cells["c1"].id, 99999]), 404, "No such cell"),
            (dict(name="Lost", cell_ids=self.ids("c1", "c2"), folder_ids=[999]), 404, "No such folder"),
        ]
        for fields, status, text in cases:
            with self.assertRaises(HTTPException) as caught:
                replicates_router.create_replicate_group(
                    replicates_router.ReplicateGroupCreate(**{"folder_ids": [], **fields}), self.db
                )
            self.assertEqual((caught.exception.status_code, text in caught.exception.detail), (status, True), fields)
        # The tool reports the same text; blank names fail the tool's own validation first.
        self.assertIn("at least 2", error_text(call(self.db, "create_replicate_group", name="One", cell_ids=self.ids("c1"))))
        self.assertIn("No such cell", error_text(call(self.db, "create_replicate_group", name="Ghost", cell_ids=[self.cells["c1"].id, 99999])))
        self.assertIn("No such folder", error_text(call(self.db, "create_replicate_group", name="Lost", cell_ids=self.ids("c1", "c2"), folder_ids=[999])))
        self.assertIsNone(self.db.query(ReplicateGroup).filter_by(name="Lost").first())


# ----------------------------------------------------------------------- rename


class RenameCellTests(LibraryBase):
    def test_rename_keeps_the_old_name_in_the_activity_log_and_invalidates_dependents(self):
        cell = self.cells["c2"]
        with mock.patch("app.services.cache_maintenance.invalidate_cell_dependents") as invalidate:
            result = structured(call(self.db, "rename_cell", cell_id=cell.id, name="Renamed cell"))
        self.assertEqual((result["previous_name"], result["name"]), ("cell-c2", "Renamed cell"))
        invalidate.assert_called_once()
        self.db.expire_all()
        self.assertEqual(self.db.get(Cell, cell.id).name, "Renamed cell")
        ai = self.activity("ai_rename_cell")[0]
        self.assertEqual((ai.details["previous_name"], ai.details["name"]), ("cell-c2", "Renamed cell"))
        self.assertTrue(ai.details["client"] is None or isinstance(ai.details["client"], str))
        app_entry = self.activity("edit_cell")[0]
        self.assertEqual(app_entry.details["previous_name"], "cell-c2")

    def test_only_the_name_changes(self):
        cell = self.cells["c1"]
        before = cell.description
        structured(call(self.db, "rename_cell", cell_id=cell.id, name="Just a name"))
        self.db.expire_all()
        refreshed = self.db.get(Cell, cell.id)
        self.assertEqual((refreshed.description, refreshed.archived), (before, False))

    def test_refusals(self):
        self.assertIn("already exists", error_text(call(self.db, "rename_cell", cell_id=self.cells["c1"].id, name="cell-c2")))
        self.assertIn("No cell with ID 999", error_text(call(self.db, "rename_cell", cell_id=999, name="x")))
        self.assertTrue(call(self.db, "rename_cell", cell_id=self.cells["c1"].id, name="")["isError"])
        same = structured(call(self.db, "rename_cell", cell_id=self.cells["c1"].id, name="cell-c1"))
        self.assertFalse(same["changed"])
        self.assertEqual(self.activity("ai_rename_cell"), [])
        self.db.expire_all()
        self.assertEqual(self.db.get(Cell, self.cells["c1"].id).name, "cell-c1")


# ---------------------------------------------------------------------- exports


class ExportTests(LibraryBase):
    def files(self):
        return sorted(p.name for p in self.downloads.iterdir())

    def test_values_csv_has_units_one_column_per_series_and_never_overwrites(self):
        task = self.start_for(self.group_sample())
        first = structured(call(self.db, "export_values", task_id=task["task_id"]))
        second = structured(call(self.db, "export_values", task_id=task["task_id"]))
        self.assertEqual(first["file_name"], "WP7 retention.csv")
        self.assertEqual(second["file_name"], "WP7 retention (2).csv")
        self.assertEqual(self.files(), ["WP7 retention (2).csv", "WP7 retention.csv"])
        raw = (self.downloads / first["file_name"]).read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        header = rows[0]
        self.assertEqual(header[0], "Cycle")
        self.assertTrue(any("Group-G (mean)" in h and "(" in h for h in header), header)
        self.assertEqual(len(rows) - 1, first["rows"])
        self.assertEqual(rows[1][0], "1")
        # History records the file; the result names it without a path.
        history = download_registry.list_entries()
        self.assertEqual(history[0]["filename"], "WP7 retention (2).csv")
        self.assertNotIn(str(self.downloads), json.dumps(first))
        self.assertNotIn("path", first)
        self.assertEqual(len(self.activity("ai_export_values")), 2)

    def test_values_xlsx_opens_and_matches(self):
        from openpyxl import load_workbook

        task = self.start_for(self.group_sample())
        result = structured(call(self.db, "export_values", task_id=task["task_id"], format="xlsx"))
        workbook = load_workbook(self.downloads / result["file_name"])
        sheet = workbook["Values"]
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0][0], "Cycle")
        self.assertEqual(len(rows) - 1, result["rows"])
        csv_task = structured(call(self.db, "export_values", task_id=task["task_id"]))
        csv_rows = list(csv.reader(io.StringIO((self.downloads / csv_task["file_name"]).read_text("utf-8-sig"))))
        self.assertEqual([str(v) for v in rows[1][:1]], csv_rows[1][:1])
        self.assertEqual(len(rows[0]), len(csv_rows[0]))

    def test_headers_that_look_like_formulas_are_made_inert(self):
        self.assertEqual(mcp_exports.safe_text("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(mcp_exports.safe_text("  @x"), "'@x")
        self.assertEqual(mcp_exports.safe_text("fine"), "fine")
        table = mcp_exports.Table()
        table.add("=evil", [1])
        table.add("=evil", [2])
        self.assertEqual(table.headers, ["'=evil", "'=evil #2"])

    def test_a_label_that_already_names_its_unit_does_not_repeat_it(self):
        self.assertEqual(mcp_exports.with_unit("Capacity retention / SoH (%)", "%"), "Capacity retention / SoH (%)")
        self.assertEqual(mcp_exports.with_unit("Discharge capacity", "mAh"), "Discharge capacity (mAh)")
        self.assertEqual(mcp_exports.with_unit("Cell – Retention (%)", None), "Cell – Retention (%)")

    def test_other_families_are_tabulated_side_by_side(self):
        lines = {
            "x_axis": "occurrence", "quantity": {"label": "Voltage", "unit": "V"},
            "lines": [{"cell": {"id": 1, "name": "A"}, "segment": "S", "label": "L",
                       "points": [{"x": 1, "value": 3.0}, {"x": 2, "value": 3.1}]},
                      {"cell": {"id": 2, "name": "B"}, "segment": "S", "label": "L", "points": [{"x": 5, "value": 4.0}]}],
        }
        table = mcp_exports.values_table("steps", lines)
        self.assertEqual(table.headers, ["A / S / L – Occurrence", "A / S / L – Voltage (V)",
                                         "B / S / L – Occurrence", "B / S / L – Voltage (V)"])
        self.assertEqual(table.rows(), [[1, 3.0, 5, 4.0], [2, 3.1, None, None]])
        curves = {"x": {"label": "SoC", "unit": "%"}, "y": {"label": "Rate", "unit": "C"},
                  "curves": [{"cell": {"name": "A"}, "label": "c1", "points": [{"x": 1, "y": 2}]}]}
        self.assertEqual(mcp_exports.values_table("chargeability", curves).headers, ["A / c1 – SoC (%)", "A / c1 – Rate (C)"])
        blocks = {"blocks": [{"cell": {"name": "A"}, "direction": "discharge",
                              "points": [{"rate_c": 0.1, "cycle": 3, "capacity_mah_g": 150.0}]}]}
        self.assertEqual(
            mcp_exports.values_table("rate_capability", blocks).headers,
            ["A / discharge – Rate (C)", "A / discharge – Cycle", "A / discharge – Specific capacity (mAh/g)"],
        )
        tc = {"view": "voltage_current", "x": {"label": "Time", "unit": "h"},
              "y": {"voltage": [], "current": {"label": "Current", "unit": "mA"}},
              "cells": [{"cell": {"name": "A"}, "series": [{"cycle": 2, "x": [0, 1], "voltage_v": [3, 4], "current": [1, 1]}]}]}
        table = mcp_exports.values_table("time_capacity", tc)
        self.assertEqual(table.headers, ["A / cycle 2 – Time (h)", "A / cycle 2 – Voltage (V)", "A / cycle 2 – Current (mA)"])

    def test_the_downloads_folder_is_used_when_none_is_set_and_a_bad_folder_is_refused(self):
        settings_router._set_setting(self.db, settings_router.DOWNLOAD_FOLDER_KEY, None)
        self.db.commit()
        fallback = Path(self.temp.name) / "Known Downloads"
        task = self.start_for(self.group_sample())
        with mock.patch.object(
            windows_known_folders, "known_user_folders", return_value={"downloads": fallback}
        ):
            result = structured(call(self.db, "export_values", task_id=task["task_id"]))
        self.assertTrue((fallback / result["file_name"]).is_file())
        settings_router._set_setting(self.db, settings_router.DOWNLOAD_FOLDER_KEY, str(Path(self.temp.name) / "missing"))
        self.db.commit()
        refused = call(self.db, "export_values", task_id=task["task_id"])
        self.assertIn("not available", error_text(refused))
        self.assertNotIn("missing", error_text(refused))

    def test_a_file_name_never_leaves_the_folder(self):
        task = structured(call(self.db, "start_task", title="..\\..\\evil: name?*", samples=self.group_sample(),
                               settings={"cycle_end": 5}))
        result = structured(call(self.db, "export_values", task_id=task["task_id"]))
        written = self.downloads / result["file_name"]
        self.assertEqual(written.parent, self.downloads)
        self.assertNotIn("\\", result["file_name"])
        self.assertNotIn("/", result["file_name"])

    def serve(self, *, data, content_type, width=None, height=None, variant="full"):
        box = {}

        def window():
            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            box["request"] = claimed
            mcp_render_queue.store_image(
                claimed.id, variant=variant, data=data, content_type=content_type, width=width, height=height
            )

        thread = threading.Thread(target=window)
        thread.start()
        self.addCleanup(thread.join)
        return box

    def test_a_figure_is_drawn_by_the_window_and_written_to_downloads(self):
        task = self.start_for(self.group_sample())
        box = self.serve(data=b"\x89PNG-figure", content_type="image/png", width=1000, height=500)
        result = structured(call(self.db, "export_figure", task_id=task["task_id"], width_px=1000))
        self.assertEqual((self.downloads / result["file_name"]).read_bytes(), b"\x89PNG-figure")
        self.assertEqual(result["file_name"], "WP7 retention.png")
        self.assertEqual((result["width_px"], result["height_px"]), (1000, 500))
        self.assertNotIn("_extra_content", result)
        self.assertEqual(box["request"].kind, "task")
        self.assertFalse(Path(box["request"].full_path).exists())  # the temporary render is not kept
        self.assertEqual(len(self.activity("ai_export_figure")), 1)
        actions = [a["text"] for a in structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"]]
        self.assertIn("Exported figure to WP7 retention.png", actions)

    def test_no_window_means_no_file(self):
        task = self.start_for(self.group_sample())
        with mock.patch.object(mcp_render_queue, "WAIT_FOR_WINDOW_SECONDS", 0.2):
            result = call(self.db, "export_figure", task_id=task["task_id"])
        self.assertIn("Open CellXplorer", error_text(result))
        self.assertEqual(self.files(), [])

    def test_a_portable_report_is_built_by_the_window_and_written(self):
        saved = self.save_task(self.start_for(self.group_sample()), "report-001", title="Report: A/B")
        box = self.serve(data=b"<html>report</html>", content_type="text/html; charset=utf-8")
        result = structured(call(self.db, "export_portable_report", analysis_id=saved["analysis_id"]))
        self.assertEqual(result["file_name"], "Report- A-B.html")
        self.assertEqual((self.downloads / result["file_name"]).read_bytes(), b"<html>report</html>")
        request = box["request"]
        self.assertEqual((request.kind, request.analysis_id), ("portable_report", saved["analysis_id"]))
        payload = request.app_payload()
        self.assertEqual(len(payload["spec"]["saved_plots"]), 1)
        self.assertIn("Original source files are not included", result["summary"])
        self.assertNotIn(str(self.downloads), json.dumps(result))
        self.assertEqual(download_registry.list_entries()[0]["kind"], "report")
        self.assertEqual(len(self.activity("ai_export_portable_report")), 1)

    def test_a_report_needs_saved_plots_and_an_analysis(self):
        from app.services import analysis_engine as engine
        from app.services.entity_ids import next_analysis_id

        empty = Analysis(id=next_analysis_id(self.db), title="Empty", spec=engine.default_spec("Empty"))
        self.db.add(empty)
        self.db.commit()
        self.assertIn("no saved plots", error_text(call(self.db, "export_portable_report", analysis_id=empty.id)))
        self.assertIn("No analysis with ID 999", error_text(call(self.db, "export_portable_report", analysis_id=999)))

    def test_the_window_endpoint_only_acknowledges_a_report(self):
        from app.routers import mcp as mcp_router

        app = FastAPI()
        app.include_router(mcp_router.router)
        app.dependency_overrides[get_db] = lambda: self.db
        request = mcp_render_queue.submit(
            task_id="", revision=0, spec={"saved_plots": []}, plot={}, family="cycles", result_key=None,
            fmt="html", width=1, height=None, kind="portable_report", analysis_id=1,
        )
        self.assertEqual(mcp_render_queue.try_claim().id, request.id)
        with mock.patch.object(mcp_router.mcp_families, "compute_family", side_effect=AssertionError("no compute")):
            status, body = tasks_base.raw_request(app, "GET", f"/api/mcp/render-queue/{request.id}/result")
        self.assertEqual((status, json.loads(body)), (200, {"portable_report": True}))
        self.assertTrue(mcp_render_queue.get(request.id).acknowledged)
        # Only one report of an analysis is built at a time.
        again = mcp_render_queue.submit(
            task_id="", revision=0, spec={}, plot={}, family="cycles", result_key=None, fmt="html",
            width=1, height=None, kind="portable_report", analysis_id=2,
        )
        self.assertIsNotNone(again)
        with self.assertRaises(Exception) as caught:
            mcp_render_queue.submit(
                task_id="", revision=0, spec={}, plot={}, family="cycles", result_key=None, fmt="html",
                width=1, height=None, kind="portable_report", analysis_id=2,
            )
        self.assertIn("already being built", str(caught.exception))

    def test_an_upload_of_the_wrong_type_is_refused(self):
        request = mcp_render_queue.submit(
            task_id="", revision=0, spec={}, plot={}, family="cycles", result_key=None, fmt="html",
            width=1, height=None, kind="portable_report", analysis_id=3,
        )
        mcp_render_queue.try_claim()
        with self.assertRaises(mcp_render_queue.RenderUploadRejected):
            mcp_render_queue.store_image(request.id, variant="full", data=b"x", content_type="image/png", width=1, height=1)


# ---------------------------------------------------------- approvals and safety


class CategoryAndSafetyTests(LibraryBase):
    NEW = {
        "add_plots_to_analysis": "change", "file_analysis": "change", "rename_cell": "change",
        "create_replicate_group": "create", "export_values": "create", "export_figure": "create",
        "export_portable_report": "create",
    }

    def test_every_new_tool_has_a_category_a_summary_and_honest_annotations(self):
        for name, category in self.NEW.items():
            spec = mcp_tools._TOOLS[name]
            self.assertEqual(spec.category, category, name)
            self.assertFalse(spec.read_only, name)
            self.assertIsNotNone(spec.describe, name)
            self.assertEqual(spec.annotations()["destructiveHint"], name == "rename_cell", name)
            self.assertFalse(spec.annotations()["openWorldHint"], name)
        # The one deleting tool (Spec 126.18) removes an analysis, never cell data, and always asks.
        self.assertEqual(
            [n for n in mcp_tools._TOOLS if "delete" in n or "remove_" in n.replace("remove_task_plot", "")],
            ["delete_analysis"],
        )
        self.assertTrue(mcp_tools._TOOLS["delete_analysis"].always_ask)
        self.assertTrue(mcp_tools._TOOLS["preview_analysis_deletion"].read_only)

    def test_summaries_are_plain_and_quote_library_text(self):
        d = mcp_tools._TOOLS
        self.assertIn("'x y'", d["rename_cell"].describe(mcp_library_tools.RenameCellInput(cell_id=1, name="x y")))
        self.assertIn("1 plot", d["add_plots_to_analysis"].describe(
            mcp_library_tools.AddPlotsInput(task_id="t", analysis_id=2, plot_keys=["p1"])))
        self.assertIn("Downloads", d["export_values"].describe(mcp_library_tools.ExportValuesInput(task_id="t")))

    def test_with_the_ask_policy_nothing_runs_until_approved(self):
        mcp_connector.set_connector(self.db, policies={"create": "ask", "change": "ask"})
        before = self.db.query(Cell).filter_by(name="cell-c1").count()
        for name, arguments in (
            ("rename_cell", dict(cell_id=self.cells["c1"].id, name="Nope")),
            ("create_replicate_group", dict(name="Nope", cell_ids=[self.cells["c1"].id, self.cells["c2"].id])),
            ("file_analysis", dict(analysis_id=1, unfile=True)),
        ):
            # Asked in the client (Spec 126.20) and left unanswered: nothing runs.
            with mock.patch("app.services.mcp_approvals.WAIT_SECONDS", 0.01), ClientAnswers(None) as answers:
                result = client_call(self.db, name, arguments, "Codex", "session-ask00001")
            self.assertTrue(result["isError"], name)
            self.assertEqual(result["structuredContent"]["state"], "unanswered", name)
            self.assertEqual(len(answers.asked), 1, name)
            # A client that cannot ask is refused at once.
            refused = call(self.db, name, **arguments)
            self.assertEqual(refused["structuredContent"]["state"], "refused", name)
        self.db.expire_all()
        self.assertEqual(self.db.query(Cell).filter_by(name="cell-c1").count(), before)
        self.assertIsNone(self.db.query(ReplicateGroup).filter_by(name="Nope").first())

    def test_with_the_policy_off_the_tools_refuse(self):
        mcp_connector.set_connector(self.db, policies={"create": "off", "change": "off"})
        for name, arguments in (
            ("rename_cell", dict(cell_id=1, name="Nope")),
            ("export_values", dict(task_id="t_x")),
        ):
            self.assertTrue(call(self.db, name, **arguments)["isError"], name)

    def test_nothing_is_deleted_by_any_tool(self):
        cells, groups, analyses = (self.db.query(m).count() for m in (Cell, ReplicateGroup, Analysis))
        task = self.start_for(self.group_sample())
        saved = self.save_task(task, "safe-0001")
        structured(call(self.db, "add_plots_to_analysis", task_id=task["task_id"], analysis_id=saved["analysis_id"]))
        structured(call(self.db, "rename_cell", cell_id=self.cells["c3"].id, name="Other name"))
        structured(call(self.db, "create_replicate_group", name="More", cell_ids=[self.cells["c1"].id, self.cells["c3"].id]))
        self.assertEqual(self.db.query(Cell).count(), cells)
        self.assertEqual(self.db.query(ReplicateGroup).count(), groups + 1)
        self.assertEqual(self.db.query(Analysis).count(), analyses + 1)

    def test_results_carry_no_paths_notes_or_headers(self):
        task = self.start_for(self.group_sample())
        results = [
            call(self.db, "export_values", task_id=task["task_id"]),
            call(self.db, "rename_cell", cell_id=self.cells["c2"].id, name="Quiet"),
        ]
        for result in results:
            self.assert_private(result)
            self.assertNotIn(str(self.downloads), json.dumps(result))


if __name__ == "__main__":
    unittest.main()
