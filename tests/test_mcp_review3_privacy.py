"""Review 3 privacy leftovers (Spec 126): badge file names, other clients' task figures, export file names."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_mcp_access_scope import AccessBase, call, structured, text_of
from app.models import Analysis, SourceFile
from app.routers import settings as settings_router
from app.services import analysis_engine as engine, download_registry, mcp_access, mcp_connector, mcp_cycles, mcp_library_tools, mcp_render_queue, mcp_resources, mcp_tasks, mcp_tools


class BadgeFileNameTests(AccessBase):
    def setUp(self):
        super().setUp()
        source = self.db.query(SourceFile).filter_by(hash="d1" * 32).one()
        source.filename = "LFP-01_cycles.mpr"
        self.db.commit()
        # plain_badges looks sources up with the app's own session factory; point it at the test library.
        from sqlalchemy.orm import sessionmaker

        patcher = mock.patch("app.db.SessionLocal", sessionmaker(bind=self.db.get_bind(), autoflush=False, expire_on_commit=False))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.badges = {
            "badges": [
                {"kind": "source_offline", "cell_id": self.c4_id, "cell_name": "cell-c4", "file": "LFP-01_cycles.mpr",
                 "detail": "LFP-01_cycles.mpr computed with an older parser"},
                {"kind": "source_changed", "cell_id": self.c4_id, "cell_name": "cell-c4", "file": "unknown_file.mpr",
                 "detail": "Source changed"},
            ]
        }

    def test_shown_names_are_untouched(self):
        out = mcp_cycles.plain_badges(self.badges)
        self.assertEqual(out[0]["file"], "LFP-01_cycles.mpr")

    def test_hidden_names_label_the_file_and_its_detail(self):
        self.setting(hide_names=True)
        with mcp_access.use(mcp_access.build(self.db)):
            out = mcp_cycles.plain_badges(self.badges)
        self.assertEqual(out[0]["file"], "Source 1.mpr")
        self.assertEqual(out[0]["detail"], "Source 1.mpr computed with an older parser")
        self.assertNotIn("file", out[1])  # an unresolvable source is dropped, not shown
        self.assertNotIn("LFP-01", json.dumps(out))
        self.assertNotIn("unknown_file", json.dumps(out))

    def test_a_real_values_tool_call_carries_no_file_name(self):
        source = self.db.query(SourceFile).filter_by(hash="d1" * 32).one()
        source.location_status = "changed"
        self.db.commit()
        self.setting(hide_names=True)
        result = call(self.db, "get_cycle_values", samples=[{"kind": "cell", "id": self.c4_id}])
        self.assertNotIn("LFP-01", json.dumps(result))


class TaskFigureClientTests(AccessBase):
    def test_another_clients_task_figure_is_not_served(self):
        started = structured(
            mcp_tools.call_tool(
                self.db, "start_task", {"title": "t", "samples": [{"kind": "cell", "id": self.c1}], "family": "cycles"},
                "Codex", "session-aaaaaaaa", client_id="client-a",
            )
        )
        task_id = started["task_id"]
        request = mcp_render_queue.submit(
            task_id=task_id, revision=1, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None
        )
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "fig.png"
        path.write_bytes(b"\x89PNG")
        request.full_path = path
        request.state = "done"
        uri = f"cellxplorer://task/{task_id}/figure-r1.png"
        with self.assertRaises(mcp_resources.ResourceNotFound):
            mcp_resources.read_resource(self.db, uri, "Other", "session-bbbbbbbb", "client-b")
        owner = mcp_resources.read_resource(self.db, uri, "Codex", "session-aaaaaaaa", "client-a")
        self.assertTrue(owner["contents"][0]["blob"])


class ExportNameTests(AccessBase):
    def test_a_report_file_name_carries_no_title_while_names_are_hidden(self):
        analysis = Analysis(title="NMC: batch 7", spec={**engine.default_spec("NMC: batch 7"), "saved_plots": [{"key": "p1"}]})
        self.db.add(analysis)
        self.db.commit()
        self.setting(hide_names=True)
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        # Set the download folder BEFORE any export, so nothing reaches the real Downloads folder.
        settings_router._set_setting(self.db, settings_router.DOWNLOAD_FOLDER_KEY, out.name)
        self.db.commit()
        patcher = mock.patch.object(download_registry, "_PATH", Path(out.name) / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow", "change": "allow"})
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask", "change": "ask"})
        finished = SimpleNamespace(state="done", message=None, full_path=None)
        with mock.patch.object(mcp_library_tools, "download_folder", return_value=Path(out.name)), \
                mock.patch.object(mcp_render_queue, "submit", return_value=object()), \
                mock.patch.object(mcp_render_queue, "wait", return_value=finished), \
                mock.patch.object(mcp_render_queue, "read_files", return_value={"full": b"<html></html>"}):
            result = call(self.db, "export_portable_report", analysis_id=analysis.id)
        self.assertFalse(result["isError"], text_of(result))
        data = structured(result)
        self.assertEqual(data["file_name"], f"Analysis {analysis.id}.html")
        self.assertNotIn("NMC", json.dumps(result))
        self.assertEqual([p.name for p in Path(out.name).iterdir() if p.suffix == ".html"], [data["file_name"]])

    def test_task_export_names_are_label_based_while_hidden(self):
        view = {"title": "Cell cell-c1 fade", "name": "cell-c1", "multi": True, "plot_key": "p1"}
        self.assertIn("cell-c1", mcp_library_tools._export_name(view, "t_1", "csv"))
        self.setting(hide_names=True)
        with mcp_access.use(mcp_access.build(self.db)):
            name = mcp_library_tools._export_name(view, "t_1", "csv")
        self.assertNotIn("cell-c1", name)
        self.assertTrue(name.endswith(".csv"))


if __name__ == "__main__":
    unittest.main()
