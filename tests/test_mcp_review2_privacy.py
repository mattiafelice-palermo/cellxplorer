"""Review 2 privacy and folder-scope fixes (Spec 126.14): short strings, numbers, file names, figures."""

import json
import tempfile
import unittest
from pathlib import Path

from tests.test_mcp_access_scope import AccessBase, call, structured, text_of
from app.models import Analysis, Cell, SourceFile
from app.services import analysis_engine as engine, mcp_access, mcp_render_queue, mcp_resources, mcp_tasks


class ShortStringTests(AccessBase):
    def setUp(self):
        super().setUp()
        self.setting(hide_names=True)

    def names(self):
        return [s["name"] for s in structured(call(self.db, "find_samples", limit=50, include_archived=True))["samples"]]

    def test_a_short_task_title_does_not_shield_real_names(self):
        started = structured(call(self.db, "start_task", title="ll", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
        self.assertEqual(started["title"], "ll")
        found = structured(call(self.db, "find_samples", limit=50, include_archived=True))
        self.assertIn(f"Cell {self.c1}", [s["name"] for s in found["samples"]])
        self.assertNotIn("cell-c", json.dumps(found))
        self.assertNotIn("cell-c", text_of(call(self.db, "find_samples", limit=50)))

    def test_a_title_equal_to_a_real_name_hides_it_outside_the_title(self):
        started = structured(call(self.db, "start_task", title="cell-c1", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
        self.assertEqual(started["title"], "cell-c1")
        found = call(self.db, "find_samples", limit=50, include_archived=True)
        self.assertNotIn("cell-c1", json.dumps(found))
        task = call(self.db, "get_task", task_id=started["task_id"])
        data = structured(task)
        self.assertEqual(data["title"], "cell-c1")
        self.assertNotIn("cell-c1", json.dumps({k: v for k, v in data.items() if k != "title"}))

    def test_numeric_names_never_rewrite_timestamps_or_numbers(self):
        access = mcp_access.Access(hide_names=True, mapping={"12": "Cell 1", "1": "Cell 2", "cell-x": "Cell 3"})
        stamp = {"created_at": "2026-12-05T12:01:00", "n": 1, "note": "2026-12-05 and 1.5 and 12:30"}
        self.assertEqual(access.scrub(stamp), stamp)
        self.assertEqual(access.scrub({"name": "12"}), {"name": "Cell 1"})
        self.assertEqual(access.scrub({"name": "1"}), {"name": "Cell 2"})
        self.assertEqual(access.scrub_text("see cell-x now"), "see Cell 3 now")

    def test_numeric_cell_names_in_a_real_result(self):
        self.db.get(Cell, self.c1).name = "12"
        self.db.get(Cell, self.c2).name = "1"
        self.db.commit()
        data = structured(call(self.db, "find_samples", limit=50, include_archived=True))
        self.assertIn(f"Cell {self.c1}", [s["name"] for s in data["samples"]])
        for sample in data["samples"]:
            for value in sample.values():
                if isinstance(value, str) and value[:2] == "20":
                    self.assertNotIn("Cell", value)


class SourceNameTests(AccessBase):
    def setUp(self):
        super().setUp()
        self.db.query(SourceFile).filter_by(hash="d1" * 32).update({"filename": "cell-c4_restart.mpr"})
        self.db.commit()

    def test_source_names_are_labelled_while_names_are_hidden(self):
        shown = structured(call(self.db, "inspect_sample", kind="cell", id=self.c4_id))
        self.assertEqual(shown["sources"][0]["filename"], "cell-c4_restart.mpr")
        self.setting(hide_names=True)
        data = structured(call(self.db, "inspect_sample", kind="cell", id=self.c4_id))
        self.assertEqual(data["sources"][0]["filename"], "Source 1.mpr")
        proto = structured(call(self.db, "get_protocol", cell_id=self.c4_id))
        self.assertEqual(proto["source"]["filename"], "Source 1.mpr")
        for text in (json.dumps(data), json.dumps(proto)):
            self.assertNotIn("cell-c4", text)
        contents = mcp_resources.read_resource(self.db, f"cellxplorer://cell/{self.c4_id}", "Codex", "session-aaaaaaaa")
        self.assertNotIn("cell-c4", json.dumps(contents))


class SharedAnalysisFigureTests(AccessBase):
    def setUp(self):
        super().setUp()
        spec = engine.default_spec("Mixed")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": self.c1}, {"kind": "cell", "ref_id": self.c3}]
        spec["saved_plots"] = [{"id": "p1", "name": "P", "tab": "cycles"}]
        self.mixed = Analysis(title="Mixed", spec=spec, folder_id=self.folder.id)
        self.db.add(self.mixed)
        self.db.commit()
        self.scope(self.folder.id)

    def test_the_figure_of_a_partly_shared_analysis_is_refused(self):
        result = call(self.db, "get_saved_plot", analysis_id=self.mixed.id, plot_id="p1", include_figure=True)
        data = structured(result)
        self.assertFalse(data["figure"]["cached"])
        self.assertIn("outside the folders", data["figure"]["note"])
        self.assertNotIn("_extra_content", result)
        # The outside sample keeps no ID.
        outside = [s for s in data["samples"] if s.get("outside_shared_folders")]
        self.assertEqual(len(outside), 1)
        self.assertNotIn("id", outside[0])

    def test_render_saved_plot_is_refused(self):
        refused = call(self.db, "render_saved_plot", analysis_id=self.mixed.id, plot_id="p1")
        self.assertTrue(refused["isError"])
        self.assertIn("outside the folders", text_of(refused))
        self.assertIsNone(mcp_render_queue.try_claim())

    def test_the_figure_resources_are_refused(self):
        for ext in ("png", "svg"):
            with self.assertRaises(mcp_resources.ResourceNotFound) as caught:
                mcp_resources.read_resource(
                    self.db, f"cellxplorer://analysis/{self.mixed.id}/plot/p1.{ext}", "Codex", "session-aaaaaaaa"
                )
            self.assertIn("outside the folders", str(caught.exception))

    def test_get_analysis_rows_drop_ids(self):
        data = structured(call(self.db, "get_analysis", analysis_id=self.mixed.id))
        outside = [s for s in data["samples"] if s.get("outside_shared_folders")]
        self.assertEqual(len(outside), 1)
        self.assertNotIn("id", outside[0])


class OldTaskFigureTests(AccessBase):
    def test_a_figure_drawn_with_real_names_is_not_served_once_names_are_hidden(self):
        started = structured(call(self.db, "start_task", title="t", samples=[{"kind": "cell", "id": self.c1}], family="cycles"))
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
        contents = mcp_resources.read_resource(self.db, uri, "Codex", "session-aaaaaaaa")
        self.assertTrue(contents["contents"][0]["blob"])
        self.setting(hide_names=True)
        with self.assertRaises(mcp_resources.ResourceNotFound) as caught:
            mcp_resources.read_resource(self.db, uri, "Codex", "session-aaaaaaaa")
        self.assertIn("draw it again", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
