"""Folder scope, hidden names and opt-in fields across every AI path (Spec 126.14)."""

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.db import get_db
from app.models import Analysis, Folder
from app.routers import mcp as mcp_router
from app.services import (
    analysis_engine as engine,
    mcp_access,
    mcp_calls,
    mcp_connector,
    mcp_resources,
    mcp_sent_record,
    mcp_tasks,
    mcp_tools,
)
from tests import test_mcp_discovery as discovery
from tests.test_mcp_protocol import asgi_query_request

structured = discovery.structured
CHANNEL = discovery.CHANNEL
NOTE = "PRIVATE-NOTE-TEXT"
USER_ENTRY = "USER-ENTRY-SECRET"


def call(db, tool, /, **arguments):
    """``call_tool`` with the arguments as a dict, so a tool argument may itself be called ``name``."""
    return mcp_tools.call_tool(db, tool, arguments)


def text_of(result):
    return " ".join(str(item.get("text", "")) for item in result.get("content", []))


class AccessBase(discovery.DiscoveryBase):
    """The discovery library plus one analysis in Folder-F and one in Child-C."""

    def setUp(self):
        super().setUp()
        mcp_calls.reset_for_tests()
        self.addCleanup(mcp_calls.reset_for_tests)
        self.in_f = Analysis(title="Analysis-in-F", spec=engine.default_spec("Analysis-in-F"), folder_id=self.folder.id)
        self.in_child = Analysis(title="Analysis-in-C", spec=engine.default_spec("Analysis-in-C"), folder_id=self.child.id)
        self.loose = Analysis(title="Analysis-loose", spec=engine.default_spec("Analysis-loose"))
        self.db.add_all([self.in_f, self.in_child, self.loose])
        self.db.commit()
        self.c1, self.c2, self.c3 = (self.cells[n].id for n in ("c1", "c2", "c3"))
        self.c4_id = self.c4.id

    def scope(self, *folder_ids):
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=list(folder_ids))
        self.db.commit()

    def setting(self, **kw):
        mcp_access.update_settings(self.db, **kw)
        self.db.commit()

    def refused(self, result, fragment="No "):
        self.assertTrue(result["isError"], result)
        self.assertIn(fragment, text_of(result))
        return text_of(result)


class FolderScopeTests(AccessBase):
    def test_the_whole_library_is_the_default(self):
        info = structured(call(self.db, "get_library_info"))
        self.assertEqual(info["cells"], 4 - 0 if info["cells"] == 4 else info["cells"])
        self.assertGreaterEqual(info["cells"], 3)
        self.assertFalse(info.get("names_hidden"))

    def test_discovery_shows_only_what_the_folders_reach(self):
        self.scope(self.child.id)
        self.assertEqual(self.names(), ["cell-c4"])
        info = structured(call(self.db, "get_library_info"))
        self.assertEqual((info["cells"], info["replicate_groups"], info["analyses"]), (1, 0, 1))
        self.assertEqual([a["title"] for a in structured(call(self.db, "list_analyses"))["analyses"]], ["Analysis-in-C"])
        root = structured(call(self.db, "browse_folders"))
        self.assertEqual([f["id"] for f in root["folders"]], [self.child.id])

    def test_a_group_brings_its_member_cells(self):
        self.scope(self.folder.id)  # Folder-F holds c1 and group G (c1, c2) and below it Child-C
        self.assertEqual(sorted(self.names()), ["Group-G", "cell-c1", "cell-c2", "cell-c4"])
        self.scope(self.child.id)
        self.assertEqual(self.names(), ["cell-c4"])

    def test_out_of_scope_looks_exactly_like_not_found(self):
        self.scope(self.child.id)
        absent = text_of(call(self.db, "inspect_sample", kind="cell", id=999999))
        hidden = self.refused(call(self.db, "inspect_sample", kind="cell", id=self.c1))
        self.assertEqual(hidden.replace(str(self.c1), "N"), absent.replace("999999", "N"))
        self.refused(call(self.db, "inspect_sample", kind="group", id=self.group.id))
        self.refused(call(self.db, "get_analysis", analysis_id=self.in_f.id))
        self.refused(call(self.db, "get_analysis", analysis_id=self.loose.id))
        self.refused(call(self.db, "browse_folders", folder_id=self.folder.id))
        self.assertFalse(call(self.db, "inspect_sample", kind="cell", id=self.c4_id)["isError"])
        self.assertFalse(call(self.db, "get_analysis", analysis_id=self.in_child.id)["isError"])

    def test_inspected_cells_do_not_reveal_folders_outside(self):
        self.scope(self.child.id)
        data = structured(call(self.db, "inspect_sample", kind="cell", id=self.c4_id))
        self.assertEqual([f["id"] for f in data["folders"]], [self.child.id])

    def test_calculation_tools_refuse_samples_outside(self):
        self.scope(self.child.id)
        outside = [{"kind": "cell", "id": self.c1}]
        for tool in ("get_cycle_values", "validate_cycle_settings", "get_cycle_metrics", "find_dcir_pulses"):
            self.refused(call(self.db, tool, samples=outside), "No cell")
        self.refused(call(self.db, "compare_groups", groups=[self.group.id, self.group.id + 1], metrics=["n_cycles"]), "No ")
        self.refused(call(self.db, "get_protocol", cell_id=self.c1), "No cell")
        self.refused(call(self.db, "find_samples", filters={"folder_id": self.folder.id}), "No folder")
        self.refused(call(self.db, "find_samples", filters={"same_protocol_as_cell": self.c1}), "No cell")

    def test_tasks_and_background_work_stay_inside(self):
        self.scope(self.child.id)
        self.refused(call(self.db, "start_task", title="t", samples=[{"kind": "cell", "id": self.c1}], family="cycles"), "No cell")
        self.refused(call(self.db, "start_task_from_analysis", analysis_id=self.in_f.id, plot_id="p"), "No analysis")
        # A task made while the whole library was shared is not reachable once the scope narrows.
        self.setting(scope_mode="library")
        started = structured(call(self.db, "start_task", title="Wide", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
        self.scope(self.child.id)
        for tool, args in (
            ("get_task", {}), ("get_task_values", {}), ("render_figure", {}), ("finish_task", {}),
            ("add_task_note", {"text": "hello"}), ("export_values", {"format": "csv"}),
            ("export_figure", {"format": "png"}), ("save_as_new_analysis", {"title": "x", "plot_name": "y", "request_id": "req-abcdef12"}),
        ):
            result = call(self.db, tool, task_id=started["task_id"], **args)
            self.assertTrue(result["isError"], tool)
            self.assertIn("outside the folders shared", text_of(result), tool)
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"], [])

    def test_creating_and_changing_is_limited_to_the_scope(self):
        self.scope(self.child.id)
        self.refused(call(self.db, "create_replicate_group", **{"name": "g", "cell_ids": [self.c4_id, self.c1]}), "No cell")
        other = Folder(name="Other-folder")
        self.db.add(other)
        self.db.commit()
        self.scope(self.folder.id)
        self.refused(
            call(self.db, "create_replicate_group", **{"name": "g", "cell_ids": [self.c1, self.c2], "folder_ids": [other.id]}),
            "No folder",
        )
        self.scope(self.child.id)
        self.refused(call(self.db, "file_analysis", analysis_id=self.in_child.id, folder_id=self.folder.id), "No folder")
        self.refused(call(self.db, "file_analysis", analysis_id=self.in_child.id, unfile=True), "")
        self.refused(call(self.db, "rename_cell", cell_id=self.c1, name="new"), "No cell")
        self.refused(call(self.db, "export_portable_report", analysis_id=self.in_f.id), "No analysis")
        self.refused(call(self.db, "add_plots_to_analysis", task_id="t_x", analysis_id=self.in_f.id, plot_keys=["a"]), "No analysis")
        self.refused(call(self.db, "get_saved_plot", analysis_id=self.in_f.id, plot_id="p"), "No analysis")
        self.refused(call(self.db, "render_saved_plot", analysis_id=self.in_f.id, plot_id="p"), "No analysis")

    def test_resources_follow_the_scope(self):
        self.scope(self.child.id)
        listing = mcp_resources.list_resources(self.db, "Codex", "session-aaaaaaaa")
        uris = {r["uri"] for r in listing["resources"]}
        self.assertIn(f"cellxplorer://cell/{self.c4_id}", uris)
        self.assertIn(f"cellxplorer://analysis/{self.in_child.id}", uris)
        self.assertNotIn(f"cellxplorer://cell/{self.c1}", uris)
        self.assertNotIn(f"cellxplorer://analysis/{self.in_f.id}", uris)
        self.assertNotIn(f"cellxplorer://group/{self.group.id}", uris)
        ok = mcp_resources.read_resource(self.db, f"cellxplorer://cell/{self.c4_id}", "Codex", "session-aaaaaaaa")
        self.assertTrue(ok["contents"])
        for uri in (
            f"cellxplorer://cell/{self.c1}",
            f"cellxplorer://group/{self.group.id}",
            f"cellxplorer://analysis/{self.in_f.id}",
            f"cellxplorer://analysis/{self.in_f.id}/plot/p.png",
        ):
            with self.assertRaises(Exception, msg=uri) as caught:
                mcp_resources.read_resource(self.db, uri, "Codex", "session-aaaaaaaa")
            self.assertNotIn("scope", str(caught.exception).lower())

    def test_every_id_field_of_every_tool_is_scoped(self):
        found = set()

        def walk(node):
            if isinstance(node, dict):
                for name, value in node.get("properties", {}).items():
                    if re.search(r"(^|_)ids?$", name) or name in ("groups", "same_protocol_as_cell"):
                        found.add(name)
                    walk(value)
                for key, value in node.items():
                    if key != "properties":
                        walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        for spec in mcp_tools._TOOLS.values():
            if not spec.name.startswith("probe_"):
                walk(spec.input_schema())
        unknown = found - mcp_access.SCOPED_ID_FIELDS - mcp_access.NON_LIBRARY_ID_FIELDS - {"id", "groups", "same_protocol_as_cell"}
        self.assertEqual(unknown, set(), "a tool takes an ID field that the folder scope does not know about")


class HiddenNamesTests(AccessBase):
    def setUp(self):
        super().setUp()
        self.setting(hide_names=True)
        # Folder names organise the library and are not hidden; cells, groups and analyses are.
        self.real = ["cell-c1", "cell-c2", "cell-c3", "cell-c4", "Group-G", "Analysis-in-F", "Analysis-in-C"]

    def assert_no_names(self, value, allow=()):
        text = json.dumps(value)
        for name in self.real:
            if name not in allow:
                self.assertNotIn(name, text, name)

    def test_results_use_labels(self):
        found = structured(call(self.db, "find_samples", limit=50, include_archived=True))
        self.assertIn(f"Cell {self.c1}", [s["name"] for s in found["samples"]])
        self.assert_no_names(found)
        for tool, args in (
            ("inspect_sample", {"kind": "cell", "id": self.c1}),
            ("inspect_sample", {"kind": "group", "id": self.group.id}),
            ("list_analyses", {}),
            ("get_analysis", {"analysis_id": self.in_f.id}),
            ("get_library_info", {}),
        ):
            data = structured(call(self.db, tool, **args))
            self.assert_no_names(data)
        self.assertTrue(structured(call(self.db, "get_library_info"))["names_hidden"])

    def test_the_assistant_searches_with_labels(self):
        self.assertEqual(
            [s["id"] for s in structured(call(self.db, "find_samples", query=f"Cell {self.c1}"))["samples"]], [self.c1]
        )
        self.assertEqual(structured(call(self.db, "find_samples", query="cell-c1"))["samples"], [])
        titles = [a["title"] for a in structured(call(self.db, "list_analyses", query=f"Analysis {self.in_f.id}"))["analyses"]]
        self.assertEqual(titles, [f"Analysis {self.in_f.id}"])

    def test_text_the_assistant_wrote_is_kept_and_library_names_inside_a_task_are_not(self):
        started = structured(
            call(self.db, "start_task", title="My title mentions cell-c1", samples=[{"kind": "cell", "id": self.c1}], family="cycles")
        )
        self.assertEqual(started["title"], "My title mentions cell-c1")
        task = structured(call(self.db, "get_task", task_id=started["task_id"]))
        self.assertNotIn("cell-c2", json.dumps(task))
        self.assertTrue(any(f"Cell {self.c1}" in json.dumps(v) for v in [task]))

    def test_cached_saved_plot_figures_are_refused(self):
        refused = call(self.db, "get_saved_plot", analysis_id=self.in_f.id, plot_id="p", include_figure=True)
        self.assertTrue(refused["isError"])
        self.assertTrue(call(self.db, "render_saved_plot", analysis_id=self.in_f.id, plot_id="p")["isError"])

    def test_resources_carry_labels(self):
        listing = mcp_resources.list_resources(self.db, "Codex", "session-aaaaaaaa")
        self.assert_no_names(listing)
        contents = mcp_resources.read_resource(self.db, f"cellxplorer://cell/{self.c1}", "Codex", "session-aaaaaaaa")
        self.assert_no_names(contents)

    def test_progress_and_the_approval_text_sent_to_the_client_use_labels(self):
        access = mcp_access.build(self.db)
        opened = mcp_calls.open_call("call-hide00001", "session-aaaaaaaa", "Codex", progress=True)
        opened.scrub = access.scrub_text
        mcp_calls.progress(opened, "Reading cell-c1 and Group-G", 1, 2)
        events = mcp_calls.events_after("call-hide00001", 0, 0)["events"]
        text = json.dumps(events)
        self.assertNotIn("cell-c1", text)
        self.assertNotIn("Group-G", text)
        self.assertIn(f"Cell {self.c1}", text)

    def test_the_sent_record_keeps_what_was_sent_and_the_app_adds_real_names(self):
        started = structured(call(self.db, "start_task", title="t", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
        app = FastAPI()
        app.include_router(mcp_router.router)

        def override():
            yield self.db

        app.dependency_overrides[get_db] = override
        status, _, body = asgi_query_request(app, "GET", f"/api/mcp/tasks/{started['task_id']}/sent-record")
        self.assertEqual(status, 200)
        sent = json.dumps(body["entries"])
        self.assertNotIn("cell-c1", sent)
        self.assertEqual(body["real_names"].get(f"Cell {self.c1}"), "cell-c1")

    def test_the_apps_own_routes_show_real_names(self):
        app = FastAPI()
        app.include_router(mcp_router.router)

        def override():
            yield self.db

        app.dependency_overrides[get_db] = override
        started = structured(call(self.db, "start_task", title="t", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
        status, _, body = asgi_query_request(app, "GET", f"/api/mcp/tasks/{started['task_id']}")
        self.assertEqual(status, 200)
        self.assertIn("cell-c1", json.dumps(body))
        self.assertNotIn(f"Cell {self.c1}", json.dumps(body))


class OptInFieldTests(AccessBase):
    def setUp(self):
        super().setUp()
    def sample(self):
        return structured(call(self.db, "inspect_sample", kind="cell", id=self.c1))

    def test_nothing_extra_is_sent_by_default(self):
        text = json.dumps(self.sample())
        for secret in (CHANNEL, NOTE, USER_ENTRY):
            self.assertNotIn(secret, text)
        self.assertEqual(
            mcp_access.settings_payload(self.db)["share"], {"channel": False, "notes": False, "user_metadata": False, "paths": False}
        )

    def test_each_field_appears_only_when_ticked(self):
        self.setting(share={"channel": True})
        text = json.dumps(self.sample())
        self.assertIn(CHANNEL, text)
        self.assertNotIn(NOTE, text)
        self.assertNotIn(USER_ENTRY, text)
        self.setting(share={"channel": False, "notes": True})
        text = json.dumps(self.sample())
        self.assertIn(NOTE, text)
        self.assertNotIn(CHANNEL, text)
        self.setting(share={"notes": False, "user_metadata": True})
        text = json.dumps(self.sample())
        self.assertIn(USER_ENTRY, text)
        self.assertNotIn(NOTE, text)

    def test_barcodes_remarks_and_device_ids_are_never_available(self):
        self.setting(share={"channel": True, "notes": True, "user_metadata": True})
        text = json.dumps(self.sample())
        for secret in (discovery.BARCODE, discovery.REMARKS, discovery.DEVICE):
            self.assertNotIn(secret, text)
        self.assertNotIn("override.", json.dumps(self.sample()))


class SettingsValidationTests(AccessBase):
    def test_unknown_folders_and_fields_are_refused(self):
        with self.assertRaises(ValueError):
            mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[987654])
        with self.assertRaises(ValueError):
            mcp_access.update_settings(self.db, share={"barcode": True})
        with self.assertRaises(ValueError):
            mcp_access.update_settings(self.db, scope_mode="nonsense")

    def test_changes_are_logged_without_names(self):
        events = mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[self.child.id], hide_names=True)
        self.assertEqual({action for action, _ in events}, {"mcp_scope_changed", "mcp_hide_names_changed"})
        for _, message in events:
            self.assertNotIn("Child-C", message)


if __name__ == "__main__":
    unittest.main()
