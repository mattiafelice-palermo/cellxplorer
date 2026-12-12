"""MCP read and calculate tools (Spec 126.2)."""

import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.db import Base
from app.models import (
    ActivityEvent,
    Analysis,
    Cell,
    CellMetadata,
    Folder,
    ReplicateGroup,
    ReplicateGroupCell,
    SourceFile,
    Test,
    TestFile,
)
from app.routers import analyses as analyses_router
from app.services import analysis_cache
from app.services import analysis_engine as engine
from app.services import cache, mcp_cycles, mcp_tools, parsing
from app.services.filesystem_cleanup import remove_tree
from tests.test_analysis_engine import analysis_protocol_header, synth_raw
from tests import cache_assets  # noqa: E402
from tests.db_template import PopulatedDatabase  # noqa: E402

SECRET_PATH = "C:\\PrivateLab\\secret-folder\\"
NOTE = "PRIVATE-NOTE-TEXT"
USER_ENTRY = "USER-ENTRY-SECRET"
HEADER_SECRET = "RAW-HEADER-SECRET"
ACTIVITY_SECRET = "ACTIVITY-SECRET"
TINY_PNG = base64.b64encode(b"\x89PNG-test").decode()


def call(db, name, **arguments):
    return mcp_tools.call_tool(db, name, arguments)


def structured(result):
    assert not result["isError"], result
    return result["structuredContent"]


class ReadToolsBase(unittest.TestCase):
    HASHES = {"c1": "a7" * 32, "c2": "b8" * 32, "c3": "c9" * 32}

    @classmethod
    def setUpClass(cls):
        cls.library = PopulatedDatabase(Base.metadata, cls()._seed_library)
        cls.addClassCleanup(cls.library.close)
        cls._orig_parse = parsing.parse_timeseries
        cls.FRAMES = {
            cls.HASHES["c1"]: synth_raw(50, 2.0, 0.005),
            cls.HASHES["c2"]: synth_raw(30, 2.0, 0.002),
            cls.HASHES["c3"]: synth_raw(12, 2.0, 0.003),
        }
        parsing.parse_timeseries = lambda path: cls.FRAMES[Path(str(path)).stem]
        for source_hash in cls.HASHES.values():
            directory = cache.raw_path(source_hash).parent
            if directory.exists():
                remove_tree(directory)
            cache_assets.build_synthetic(cache, source_hash, cls.FRAMES[source_hash])

    @classmethod
    def tearDownClass(cls):
        parsing.parse_timeseries = cls._orig_parse
        for source_hash in cls.HASHES.values():
            remove_tree(cache.raw_path(source_hash).parent, ignore_errors=True)

    def setUp(self):
        self.db = self.library.session(self)
        cells = {c.name: c for c in self.db.query(Cell)}
        self.cells = {name: cells[f"cell-{name}"] for name in self.HASHES}
        self.group = self.db.query(ReplicateGroup).filter_by(name="Group-G").one()

    def _seed_library(self, db):
        self.db = db
        self.cells = {}
        for name, source_hash in self.HASHES.items():
            cell = Cell(name=f"cell-{name}", description=f"{NOTE} for {name}")
            self.db.add(cell)
            self.db.flush()
            header = {**analysis_protocol_header(), "Secret.Key": HEADER_SECRET}
            source = SourceFile(
                hash=source_hash,
                path=f"{SECRET_PATH}{name}.ndax",
                filename=f"{name}.ndax",
                size=1,
                ext="ndax",
                parse_status="parsed",
                parser_version=parsing.PARSER_VERSION,
                header_meta=header,
                nominal_capacity_mah=2.0,
                row_count=100,
                cycle_count={"c1": 50, "c2": 30, "c3": 12}[name],
            )
            self.db.add(source)
            test = Test(cell_id=cell.id, name="t")
            self.db.add(test)
            self.db.flush()
            self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            self.cells[name] = cell
        # c1 has an active mass and curated/user metadata; c2 and c3 have no mass.
        self.db.add_all(
            [
                CellMetadata(cell_id=self.cells["c1"].id, key="override.active_mass_mg", value="10"),
                CellMetadata(cell_id=self.cells["c1"].id, key="charge_cutoff_v", value="4.2"),
                CellMetadata(cell_id=self.cells["c1"].id, key="lab_book", value=USER_ENTRY),
            ]
        )
        self.cells["c3"].archived = True
        self.group = ReplicateGroup(name="Group-G", description=NOTE)
        self.db.add(self.group)
        self.db.flush()
        for position, name in enumerate(("c1", "c2")):
            self.db.add(
                ReplicateGroupCell(
                    group_id=self.group.id, cell_id=self.cells[name].id, position=position
                )
            )
        self.db.add(
            ActivityEvent(category="cells", action="x", message=ACTIVITY_SECRET)
        )
        self.db.commit()

    def assert_private(self, value):
        text = json.dumps(value)
        for secret in (SECRET_PATH.replace("\\", "\\\\"), "PrivateLab", NOTE, USER_ENTRY, HEADER_SECRET, ACTIVITY_SECRET, "override.active_mass_mg"):
            self.assertNotIn(secret, text)


class FindAndInspectTests(ReadToolsBase):
    def test_committed_changes_stay_in_one_library_copy(self):
        original = self.cells["c1"]
        original.name = "renamed"
        self.db.commit()
        other = self.library.session(self)
        untouched = other.get(Cell, original.id)
        self.assertIsNot(untouched, original)
        self.assertEqual(untouched.name, "cell-c1")
        self.assertEqual(original.name, "renamed")

    def test_find_pages_and_filters(self):
        data = structured(call(self.db, "find_samples", query="CELL-"))
        self.assertEqual(data["total"], 2)  # archived c3 hidden
        self.assertEqual([s["name"] for s in data["samples"]], ["cell-c1", "cell-c2"])
        first = data["samples"][0]
        self.assertEqual((first["n_sources"], first["n_cycles"]), (1, 50))
        data = structured(call(self.db, "find_samples", query="cell-", include_archived=True))
        self.assertEqual(data["total"], 3)
        page = structured(call(self.db, "find_samples", include_archived=True, limit=2, offset=2))
        self.assertEqual((page["total"], len(page["samples"]), page["next_offset"]), (4, 2, None))
        first_page = structured(call(self.db, "find_samples", include_archived=True, limit=2))
        self.assertEqual(first_page["next_offset"], 2)
        groups = structured(call(self.db, "find_samples", kind="group", query="group"))
        self.assertEqual(groups["samples"][0]["n_members"], 2)
        self.assertEqual(structured(call(self.db, "find_samples", query="%"))["total"], 0)
        self.assert_private(data)
        self.assert_private(groups)

    def test_inspect_cell_and_group(self):
        data = structured(call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id))
        self.assertEqual(data["sources"][0]["filename"], "c1.ndax")
        self.assertEqual(data["sources"][0]["position"], 1)
        self.assertEqual(data["sources"][0]["record_count"], 100)
        self.assertEqual(data["metadata"]["active_mass_mg"]["value"], 10.0)
        self.assertEqual(data["metadata"]["charge_cutoff_v"]["value"], "4.2")
        self.assertEqual(data["replicate_groups"], [{"id": self.group.id, "name": "Group-G"}])
        self.assert_private(data)
        group = structured(call(self.db, "inspect_sample", kind="group", id=self.group.id))
        self.assertEqual([m["name"] for m in group["members"]], ["cell-c1", "cell-c2"])
        self.assert_private(group)

    def test_unknown_ids_are_tool_errors_naming_the_id(self):
        for name, args in (
            ("inspect_sample", {"kind": "cell", "id": 999}),
            ("inspect_sample", {"kind": "group", "id": 998}),
            ("get_saved_plot", {"analysis_id": 997, "plot_id": "p"}),
        ):
            result = mcp_tools.call_tool(self.db, name, args)
            self.assertTrue(result["isError"])
            self.assertIn(str(list(args.values())[1] if name != "get_saved_plot" else 997), result["content"][0]["text"])


class AnalysisToolTests(ReadToolsBase):
    def _seed_library(self, db):
        super()._seed_library(db)
        folder = Folder(name="Folder-F")
        self.db.add(folder)
        self.db.flush()
        spec = engine.default_spec("Analysis-A")
        spec["selection"]["entries"] = [
            {"kind": "replicate_group", "ref_id": self.group.id},
            {"kind": "cell", "ref_id": self.cells["c2"].id},
        ]
        spec["saved_plots"] = [
            {
                "id": "plot1",
                "tab": "cycles",
                "name": "Plot-One",
                "subtitle": "",
                "selection": {"entries": [], "exclusions": [], "hidden_replicate_group_ids": []},
                "computation": {**spec["computation"], "cycle_range": {"start": 2, "end": 9}},
                "aggregation": spec["aggregation"],
                "presentation": {**spec["presentation"], "quantity": "capacity_retention"},
            }
        ]
        analysis = Analysis(title="Analysis-A", spec=spec, folder_id=folder.id)
        self.db.add(analysis)
        self.db.commit()

    def make_analysis(self):
        return self.db.query(Analysis).one()

    def test_list_analyses(self):
        analysis = self.make_analysis()
        data = structured(call(self.db, "list_analyses", query="analysis-a"))
        item = data["analyses"][0]
        self.assertEqual((item["id"], item["folder"], item["sample_count"]), (analysis.id, "Folder-F", 2))
        self.assertEqual(item["saved_plots"], [{"id": "plot1", "name": "Plot-One", "family": "cycles"}])
        self.assertEqual(structured(call(self.db, "list_analyses", query="zzz"))["total"], 0)
        self.assert_private(data)

    def test_saved_plot_without_and_with_cached_artifact(self):
        analysis = self.make_analysis()
        data = structured(call(self.db, "get_saved_plot", analysis_id=analysis.id, plot_id="plot1"))
        self.assertFalse(data["figure"]["cached"])
        self.assertEqual(data["settings"]["quantity"], "capacity_retention")
        self.assertEqual((data["settings"]["cycle_start"], data["settings"]["cycle_end"]), (2, 9))
        self.assertEqual([s["name"] for s in data["samples"]], ["Group-G", "cell-c2"])
        self.assertEqual(
            mcp_tools.call_tool(self.db, "get_saved_plot", {"analysis_id": analysis.id, "plot_id": "plot1"})["content"][1:],
            [],
        )
        self.assertTrue(mcp_tools.call_tool(self.db, "get_saved_plot", {"analysis_id": analysis.id, "plot_id": "nope"})["isError"])

        plot = analysis.spec["saved_plots"][0]
        data_signature = analysis_cache.saved_plot_data_signature(self.db, analysis, plot)
        svg = "<svg xmlns='http://www.w3.org/2000/svg'><text>plot</text></svg>"
        self.addCleanup(analysis_cache.delete_analysis_artifacts, analysis.id)
        analysis_cache.store_artifact(
            analysis.id,
            "plot1",
            f"client-signature:{data_signature}",
            {"svg": svg, "thumbnail": f"data:image/png;base64,{TINY_PNG}",
             "preview_thumbnail": f"data:image/png;base64,{TINY_PNG}", "figure": {}, "summary": []},
            client_signature="client-signature",
            data_signature=data_signature,
        )
        result = mcp_tools.call_tool(
            self.db, "get_saved_plot", {"analysis_id": analysis.id, "plot_id": "plot1"}
        )
        self.assertFalse(result["isError"])
        image, resource = result["content"][1], result["content"][2]
        self.assertEqual(image, {"type": "image", "data": TINY_PNG, "mimeType": "image/png"})
        self.assertEqual(resource["type"], "resource")
        self.assertEqual(resource["resource"]["mimeType"], "image/svg+xml")
        self.assertEqual(resource["resource"]["uri"], f"cellxplorer://analysis/{analysis.id}/plot/plot1.svg")
        self.assertEqual(resource["resource"]["text"], svg)
        self.assertNotIn("_extra_content", result["structuredContent"])
        self.assertNotIn(TINY_PNG, result["content"][0]["text"])
        no_figure = mcp_tools.call_tool(
            self.db, "get_saved_plot",
            {"analysis_id": analysis.id, "plot_id": "plot1", "include_figure": False},
        )
        self.assertEqual(len(no_figure["content"]), 1)
        # Changing the plot's data identity (settings) hides the old artifact.
        plot["computation"]["cycle_range"] = {"start": 3, "end": 9}
        analysis.spec = {**analysis.spec, "saved_plots": [plot]}
        self.db.commit()
        stale = structured(call(self.db, "get_saved_plot", analysis_id=analysis.id, plot_id="plot1"))
        self.assertFalse(stale["figure"]["cached"])


class CycleToolTests(ReadToolsBase):
    def samples(self):
        return [
            {"kind": "group", "id": self.group.id},
            {"kind": "cell", "id": self.cells["c1"].id},
        ]

    def route_result(self, samples, settings):
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(**s) for s in samples], mcp_cycles.CycleSettings(**settings), "Parity"
        )
        analysis = Analysis(title="Parity", spec=spec)
        self.db.add(analysis)
        self.db.commit()
        # recompute: the route calculates on its own instead of serving the bytes
        # the tool just stored under the shared key (review F10).
        response = analyses_router.compute_analysis(
            analysis.id, analyses_router.ComputeRequest(recompute=True), self.db
        )
        return json.loads(response.body)

    def test_parity_with_compute_route_for_group_and_range(self):
        settings = {"quantity": "discharge_capacity", "cycle_start": 5, "cycle_end": 40}
        data = structured(call(self.db, "get_cycle_values", samples=self.samples(), settings=settings))
        route = self.route_result(self.samples(), settings)
        column = "discharge_capacity_mah"
        group, cell = data["samples"]
        aggregate = route["aggregates"][0]
        self.assertEqual(
            [p["cycle"] for p in group["mean"]["points"]], aggregate["x"]
        )
        self.assertEqual(aggregate["x"][0], 5)
        self.assertEqual(aggregate["x"][-1], 40)
        self.assertEqual(
            [p["value"] for p in group["mean"]["points"]], aggregate["quantities"][column]["mean"]
        )
        self.assertEqual(
            [p["band_high"] for p in group["mean"]["points"]], aggregate["quantities"][column]["band_high"]
        )
        by_name = {m["name"]: m for m in group["members"]}
        for series in route["cell_series"]:
            if series["group_id"] == self.group.id:
                member = by_name[series["cell_name"]]
                self.assertEqual([p["cycle"] for p in member["points"]], series["x"])
                self.assertEqual([p["value"] for p in member["points"]], series["quantities"][column])
            elif series["cell_id"] == self.cells["c1"].id:
                self.assertEqual([p["cycle"] for p in cell["points"]], series["x"])
                self.assertEqual([p["value"] for p in cell["points"]], series["quantities"][column])
                self.assertEqual(
                    [p["value"] for p in cell["coulombic_efficiency_pct"]],
                    series["quantities"]["coulombic_efficiency_pct"],
                )
        self.assertEqual(data["data_signature"], route["data_signature"])
        self.assertEqual(data["quantity"]["unit"], "mAh")
        self.assert_private(data)

    def test_parity_with_engine_for_retention_and_per_gram(self):
        settings = {
            "quantity": "capacity_retention",
            "cycle_start": 2,
            "cycle_end": 20,
            "retention_reference": {"mode": "cycle", "cycle": 2},
            "show_individual_cells": False,
        }
        samples = [{"kind": "group", "id": self.group.id}]
        data = structured(call(self.db, "get_cycle_values", samples=samples, settings=settings))
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(**s) for s in samples], mcp_cycles.CycleSettings(**settings), "x"
        )
        direct = engine.compute(self.db, spec, None)
        aggregate = direct["aggregates"][0]
        self.assertEqual(
            [p["value"] for p in data["samples"][0]["mean"]["points"]],
            aggregate["quantities"]["capacity_retention_pct"]["mean"],
        )
        self.assertNotIn("members", data["samples"][0])
        # Per gram: only c1 has a mass, so a one-cell request works and the group is refused.
        per_gram = structured(
            call(
                self.db, "get_cycle_values",
                samples=[{"kind": "cell", "id": self.cells["c1"].id}],
                settings={"quantity": "discharge_capacity", "normalize_by_mass": True, "cycle_end": 3},
            )
        )
        self.assertEqual(per_gram["quantity"]["unit"], "mAh/g")
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(kind="cell", id=self.cells["c1"].id)],
            mcp_cycles.CycleSettings(quantity="discharge_capacity", normalize_by_mass=True, cycle_end=3),
            "x",
        )
        series = engine.compute(self.db, spec, None)["cell_series"][0]
        self.assertEqual(
            [p["value"] for p in per_gram["samples"][0]["points"]],
            series["quantities"]["discharge_capacity_mah_g"],
        )
        refused = mcp_tools.call_tool(
            self.db, "get_cycle_values",
            {"samples": self.samples(), "settings": {"normalize_by_mass": True}},
        )
        self.assertTrue(refused["isError"])
        self.assertIn("cell-c2", refused["content"][0]["text"])

    def test_aggregation_off_lists_members_only(self):
        data = structured(
            call(
                self.db, "get_cycle_values",
                samples=[{"kind": "group", "id": self.group.id}],
                settings={"aggregate_replicates": False, "cycle_end": 4},
            )
        )
        group = data["samples"][0]
        self.assertNotIn("mean", group)
        self.assertEqual(len(group["members"]), 2)

    def test_a_cell_hidden_only_inside_a_group_is_shown_directly(self):
        from app.services.mcp_read_tools import _direct_cell_hidden

        in_group = [{"cell_id": 5, "entry_kind": "replicate_group", "entry_ref_id": 2}]
        self.assertFalse(_direct_cell_hidden(in_group, 5))
        self.assertTrue(_direct_cell_hidden([{"cell_id": 5, "entry_kind": "cell", "entry_ref_id": 5}], 5))
        self.assertTrue(_direct_cell_hidden([{"cell_id": 5}], 5))  # legacy cell-wide exclusion
        self.assertFalse(_direct_cell_hidden([{"cell_id": 6}], 5))

    def test_value_cap(self):
        with mock.patch.object(mcp_cycles, "MAX_VALUES_PER_SAMPLE", 7):
            blocks = mcp_cycles._series_block(list(range(1, 21)), [1.0] * 20, None)
            data = structured(
                call(self.db, "get_cycle_values", samples=self.samples(), settings={"cycle_end": 40})
            )
        self.assertEqual((len(blocks["points"]), blocks["n_values"], blocks["truncated"]), (7, 20, True))
        self.assertIn("narrow", blocks["note"])
        # Through the tool: the group mean, its members and a cell are all capped.
        group, cell = data["samples"]
        for block in [group["mean"], *group["members"], cell]:
            self.assertEqual((len(block["points"]), block["truncated"]), (7, True))
            self.assertGreater(block["n_values"], 7)
        self.assertIn("capped", data["summary"])
        full = mcp_cycles._series_block([1, 2], [1.0, 2.0], None)
        self.assertFalse(full["truncated"])
        self.assertEqual(mcp_cycles.MAX_VALUES_PER_SAMPLE, 5000)

    def test_validate_reports_exact_problems(self):
        result = structured(
            call(
                self.db, "validate_cycle_settings",
                samples=[{"kind": "cell", "id": 777}, {"kind": "group", "id": self.group.id}],
                settings={
                    "quantity": "bogus", "cycle_start": 10, "cycle_end": 3,
                    "retention_reference": {"mode": "cycle"}, "normalize_by_mass": True,
                },
            )
        )
        self.assertFalse(result["valid"])
        text = " ".join(result["problems"])
        self.assertIn("Unknown cell ID 777", text)
        self.assertIn("Unknown quantity 'bogus'", text)
        self.assertIn("cycle_end (3) is before cycle_start (10)", text)
        self.assertIn("needs a cycle number", text)
        valid = structured(
            call(self.db, "validate_cycle_settings", samples=self.samples(), settings={"quantity": "charge_capacity"})
        )
        self.assertTrue(valid["valid"])
        self.assertEqual(valid["effective_settings"]["column"], "charge_capacity_mah")
        self.assertEqual(valid["effective_settings"]["retention_reference"]["mode"], "max_first_n")
        missing_mass = structured(
            call(self.db, "validate_cycle_settings", samples=self.samples(), settings={"normalize_by_mass": True})
        )
        self.assertEqual(len(missing_mass["problems"]), 1)
        self.assertIn("Active mass is missing for cell 'cell-c2'", missing_mass["problems"][0])
        no_gram = structured(
            call(self.db, "validate_cycle_settings", samples=self.samples(),
                 settings={"quantity": "coulombic_efficiency", "normalize_by_mass": True})
        )
        self.assertIn("no per-gram form", no_gram["problems"][0])

    def test_quantity_list_matches_the_cycles_tab(self):
        keys = mcp_cycles.quantity_keys()
        self.assertEqual(keys, list(engine.SELECTABLE_QUANTITIES))
        for key in ("discharge_capacity", "capacity_retention", "polarization", "fec", "capacity_throughput"):
            self.assertIn(key, keys)
        tools = {tool["name"]: tool for tool in mcp_tools.list_tools()}
        self.assertEqual(
            set(tools),
            {"get_library_info", "find_samples", "inspect_sample", "list_analyses",
             "get_saved_plot", "get_cycle_values", "validate_cycle_settings", "browse_folders", "get_protocol",
             "get_analysis", "get_cycle_metrics", "compare_groups", "explain_quantity",
             "find_dcir_pulses",
             "start_task", "start_task_from_analysis", "update_task", "add_task_plot", "remove_task_plot",
             "get_task", "list_tasks", "add_task_note",
             "get_task_values", "render_figure", "save_as_new_analysis", "finish_task",
             "set_figure_style", "get_figure_style", "list_style_presets", "apply_style_preset", "render_saved_plot",
             "get_step_table", "get_raw_data_file",
             "add_plots_to_analysis", "file_analysis", "create_replicate_group", "rename_cell",
             "export_values", "export_figure", "export_portable_report",
             "update_saved_plot", "preview_analysis_deletion", "delete_analysis",
             "list_sources", "check_continuation", "attach_continuation", "merge_continuation_cell",
             "reorder_sources", "get_index_status", "search_indexed_files", "add_index_folder", "refresh_index",
             "check_files", "import_cells", "get_import_job", "get_working_guide"},
        )
        schema = tools["get_cycle_values"]["inputSchema"]
        self.assertEqual(schema["$defs"]["CycleSettings"]["properties"]["quantity"]["enum"], keys)

    def test_spec_matches_a_new_analysis_apart_from_the_chosen_fields(self):
        settings = mcp_cycles.CycleSettings(
            quantity="charge_energy", cycle_start=3, cycle_end=9,
            retention_reference=mcp_cycles.RetentionReference(mode="cycle", cycle=4),
            aggregate_replicates=False, show_individual_cells=False,
        )
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(kind="group", id=1), mcp_cycles.SampleRef(kind="cell", id=2)], settings, "T"
        )
        base = engine.default_spec("T")
        for key in ("created_at", "modified_at"):
            spec.pop(key), base.pop(key)
        base["selection"]["entries"] = [{"kind": "replicate_group", "ref_id": 1}, {"kind": "cell", "ref_id": 2}]
        base["computation"]["cycle_range"] = {"start": 3, "end": 9}
        base["computation"]["retention_reference"] = {"mode": "cycle", "n": 5, "cycle": 4}
        base["aggregation"]["mode"] = "none"
        base["presentation"]["quantity"] = "charge_energy"
        base["presentation"]["show_individual_cells"] = False
        self.assertEqual(spec, base)

    def test_reads_do_not_write_the_database(self):
        # Any INSERT/UPDATE/DELETE on any table, not only analyses and activity (review F10).
        from sqlalchemy import event

        writes = []

        def record(conn, cursor, statement, *args):
            if statement.lstrip().split(" ", 1)[0].upper() not in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
                return
            # The shared Cycles compute path refreshes whether each source file is
            # present, exactly as opening the analysis in the editor does; that is
            # availability bookkeeping, not library data.
            if statement.startswith("UPDATE source_files SET location_status=?"):
                return
            writes.append(statement)

        engine = self.db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        self.addCleanup(event.remove, engine, "before_cursor_execute", record)
        call(self.db, "get_library_info")
        call(self.db, "get_cycle_values", samples=self.samples(), settings={"cycle_end": 3})
        call(self.db, "find_samples")
        call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id)
        call(self.db, "list_analyses")
        call(self.db, "validate_cycle_settings", samples=self.samples(), settings={"cycle_end": 3})
        self.assertEqual(writes, [])

    def test_background_priority_is_requested(self):
        from app.services import process_priority

        with mock.patch.object(
            process_priority, "background_thread_priority", wraps=process_priority.background_thread_priority
        ) as spy:
            with mock.patch.object(analysis_cache, "load_result", return_value=None), mock.patch.object(
                analysis_cache, "store_result"
            ):
                call(self.db, "get_cycle_values", samples=[{"kind": "cell", "id": self.cells["c2"].id}],
                     settings={"cycle_end": 2})
        spy.assert_called_with(True)


if __name__ == "__main__":
    unittest.main()
