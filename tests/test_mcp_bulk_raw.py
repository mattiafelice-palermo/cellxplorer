"""MCP bulk calls, step table, lifetime thresholds and raw data files (Spec 126.16)."""

import json
import os
import subprocess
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

import pandas as pd
import pyarrow.parquet as pq
from sqlalchemy.orm import Session

from app.models import ActivityEvent, Cell, Folder, FolderCell, SourceFile, Test, TestFile
from app.services import (
    analysis_engine as engine,
    background_jobs,
    cache,
    mcp_access,
    mcp_calls,
    mcp_connector,
    mcp_cycle_metrics,
    mcp_raw_data,
    mcp_sent_record,
    mcp_step_table,
    mcp_task_tools,
    mcp_tasks,
    mcp_tools,
    parsing,
    process_priority,
    stitch,
    time_capacity_path,
)
from tests import cache_assets  # noqa: E402
from app.services.filesystem_cleanup import remove_tree
from tests import test_mcp_tasks as tasks_base
from tests.test_analysis_engine import analysis_protocol_header, synth_raw

structured = tasks_base.structured


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments)


def text_of(result):
    return " ".join(str(item.get("text", "")) for item in result.get("content", []))


def rich_raw(n_cycles: int, start: str = "2026-01-01 00:00:00") -> pd.DataFrame:
    """A realistic cycle: Rest, CC charge, CV charge, Rest, CC discharge; irregular sampling; one null-status
    row in cycle 1; timestamps with nanosecond digits (Spec 126.16 review 1)."""
    plan = [
        (1, "Rest", 0.0, [0, 60, 540], 3.40),
        (2, "CC_Chg", 1000.0, [10, 100, 400, 1800], 3.5),
        (3, "CV_Chg", None, [5, 300, 1300, 2500], 4.2),
        (4, "Rest", 0.0, [0, 600], 4.1),
        (5, "CC_DChg", -1000.0, [10, 700, 1900], 4.0),
    ]
    rows, index, step, clock = [], 0, 0, 0.0
    origin = pd.Timestamp(start)
    for cycle in range(1, n_cycles + 1):
        for step_index, status, current, times, volts in plan:
            step += 1
            capacity, previous = 0.0, 0.0
            for k, elapsed in enumerate(times):
                index += 1
                amps = 1000.0 * (1 - elapsed / 3000.0) if status == "CV_Chg" else current
                capacity += abs(amps) * (elapsed - previous) / 3600.0
                clock += elapsed - previous
                previous = elapsed
                charging = status.endswith("Chg") and not status.endswith("DChg")
                discharging = status.endswith("DChg")
                rows.append({
                    "record_index": index, "cycle": cycle, "step": step, "step_index": step_index,
                    "status": None if (cycle == 1 and step_index == 5 and k == 1) else status,
                    "time_s": float(elapsed),
                    "voltage_v": volts + (0.05 * k if charging else -0.1 * k if discharging else 0.0),
                    "current_ma": float(amps),
                    "charge_capacity_mah": capacity if charging else 0.0,
                    "discharge_capacity_mah": capacity if discharging else 0.0,
                    "charge_energy_mwh": capacity * 3.7 if charging else 0.0,
                    "discharge_energy_mwh": capacity * 3.6 if discharging else 0.0,
                    "timestamp": origin + pd.Timedelta(seconds=clock) + pd.Timedelta(nanoseconds=index * 7 + 123),
                })
    return pd.DataFrame(rows)


class BulkBase(tasks_base.TasksBase):
    """The Spec 126.2 library plus a two-source cell (5 cycles) and a cell without nominal capacity."""

    EXTRA = {"m1": "11" * 32, "m2": "22" * 32, "n1": "33" * 32, "r1": "44" * 32, "r2": "55" * 32}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.FRAMES[cls.EXTRA["m1"]] = synth_raw(3, 2.0, 0.005)
        cls.FRAMES[cls.EXTRA["m2"]] = synth_raw(2, 2.0, 0.005)
        cls.FRAMES[cls.EXTRA["n1"]] = synth_raw(4, 2.0, 0.005)
        cls.FRAMES[cls.EXTRA["r1"]] = rich_raw(3)
        cls.FRAMES[cls.EXTRA["r2"]] = rich_raw(2, "2026-02-01 00:00:00")
        for source_hash in cls.EXTRA.values():
            directory = cache.raw_path(source_hash).parent
            if directory.exists():
                remove_tree(directory)
            cache_assets.build_synthetic(cache, source_hash, cls.FRAMES[source_hash])

    @classmethod
    def tearDownClass(cls):
        for source_hash in cls.EXTRA.values():
            remove_tree(cache.raw_path(source_hash).parent, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask"})
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})
        mcp_raw_data.reset_for_tests()
        mcp_sent_record.reset_for_tests()
        mcp_calls.reset_for_tests()
        background_jobs.clear_jobs()
        self.addCleanup(mcp_raw_data.reset_for_tests)
        self.addCleanup(mcp_calls.reset_for_tests)
        patch = mock.patch.object(mcp_raw_data, "RUN_IN_PROCESS", False)
        patch.start()
        self.addCleanup(patch.stop)
        self.multi = self.db.query(Cell).filter_by(name="cell-multi").one()
        self.nonom = self.db.query(Cell).filter_by(name="cell-nonom").one()

    def _seed_library(self, db):
        super()._seed_library(db)
        self.make_cell("cell-multi", ["m1", "m2"], 2.0)
        self.make_cell("cell-nonom", ["n1"], None)

    def make_cell(self, name, keys, nominal):
        cell = Cell(name=name, description="PRIVATE-NOTE-TEXT")
        self.db.add(cell)
        self.db.flush()
        test = Test(cell_id=cell.id, name="t")
        self.db.add(test)
        self.db.flush()
        for position, key in enumerate(keys):
            source = SourceFile(
                hash=self.EXTRA[key], path=f"{tasks_base.base.SECRET_PATH}{key}.ndax", filename=f"{key}.ndax",
                size=1, ext="ndax", parse_status="parsed", parser_version=parsing.PARSER_VERSION,
                header_meta=analysis_protocol_header(), nominal_capacity_mah=nominal, row_count=12, cycle_count=3,
            )
            self.db.add(source)
            self.db.flush()
            self.db.add(TestFile(test_id=test.id, file_id=source.id, position=position))
        self.db.commit()
        return cell

    def sample(self, name):
        return {"kind": "cell", "id": self.cells[name].id}

    def three_plots(self):
        return [
            {"family": "cycles", "name": "Capacity", "settings": {"cycle_end": 10}},
            {"family": "cycles", "name": "Retention", "settings": {"quantity": "capacity_retention", "cycle_end": 10}},
            {"family": "time_capacity", "name": "Curves", "settings": {"cycles": [1, 2]}},
        ]


# ------------------------------------------------------------------ batch plots


class BatchPlotTests(BulkBase):
    def test_start_task_with_three_plots_is_one_revision(self):
        task = structured(call(self.db, "start_task", title="Bulk", samples=[self.sample("c1")], plots=self.three_plots()))
        self.assertEqual(task["revision"], 1)
        self.assertEqual([(p["plot_key"], p["name"]) for p in task["plots"]],
                         [("p1", "Capacity"), ("p2", "Retention"), ("p3", "Curves")])
        texts = [a["text"] for a in task["actions"]]
        self.assertEqual(sum("Started with 3 plots" in t for t in texts), 1)
        self.assertIn("Retention", [t for t in texts if "Started with" in t][0])

    def test_one_invalid_plot_refuses_everything_and_lists_every_problem(self):
        plots = [
            {"family": "cycles", "name": "Good"},
            {"family": "steps", "name": "Bad steps"},
            {"family": "cycles", "name": "Bad quantity", "settings": {"quantity": "bogus"}},
        ]
        result = call(self.db, "start_task", title="x", samples=[self.sample("c1")], plots=plots)
        self.assertTrue(result["isError"])
        text = text_of(result)
        self.assertIn("nothing was created", text)
        self.assertIn("Plot 2 ('Bad steps')", text)
        self.assertIn("Plot 3 ('Bad quantity')", text)
        self.assertNotIn("Plot 1", text)
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"], [])

    def test_duplicate_names_and_exclusive_fields_and_limit(self):
        duplicate = call(self.db, "start_task", title="x", samples=[self.sample("c1")],
                         plots=[{"family": "cycles", "name": "A"}, {"family": "cycles", "name": "a"}])
        self.assertTrue(duplicate["isError"])
        self.assertIn("same name", text_of(duplicate))
        both = call(self.db, "start_task", title="x", samples=[self.sample("c1")], family="cycles",
                    plots=[{"family": "cycles"}])
        self.assertTrue(both["isError"])
        self.assertIn("not both", text_of(both))
        too_many = call(self.db, "start_task", title="x", samples=[self.sample("c1")],
                        plots=[{"family": "cycles", "name": f"p{i}"} for i in range(9)])
        self.assertTrue(too_many["isError"])
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"], [])

    def test_add_task_plots_is_one_revision_and_all_or_nothing(self):
        task = structured(call(self.db, "start_task", title="x", samples=[self.sample("c1")]))
        bad = call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1,
                   plots=[{"family": "cycles", "name": "Ok"}, {"family": "steps", "name": "Nope"},
                          {"family": "cycles", "settings": {"quantity": "bogus"}}])
        self.assertTrue(bad["isError"])
        self.assertIn("Plot 2 ('Nope')", text_of(bad))
        self.assertIn("Plot 3", text_of(bad))
        self.assertEqual(structured(call(self.db, "get_task", task_id=task["task_id"]))["revision"], 1)
        added = structured(call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1,
                                plots=self.three_plots()))
        self.assertEqual(added["revision"], 2)
        self.assertEqual(len(added["plots"]), 4)
        batch_actions = [a for a in added["actions"] if a["text"].startswith("Added 3 plots")]
        self.assertEqual(len(batch_actions), 1)
        for name in ("Capacity", "Retention", "Curves"):
            self.assertIn(name, batch_actions[0]["text"])
        full = call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=2,
                    plots=[{"family": "cycles", "name": f"more{i}"} for i in range(5)])
        self.assertTrue(full["isError"])
        self.assertIn("4 more fit", text_of(full))
        mixed = call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=2, family="cycles",
                     plots=[{"family": "cycles"}])
        self.assertTrue(mixed["isError"])
        neither = call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=2)
        self.assertTrue(neither["isError"])

    def test_single_forms_still_work_and_schema_names_family_settings(self):
        task = structured(call(self.db, "start_task", title="x", samples=[self.sample("c1")]))
        one = structured(call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="cycles", name="One"))
        self.assertEqual(one["revision"], 2)
        tool = next(t for t in mcp_tools.list_tools() if t["name"] == "start_task")
        plot_def = tool["inputSchema"]["$defs"]["PlotSpec"]
        self.assertIn("anyOf", plot_def["properties"]["settings"])
        add = next(t for t in mcp_tools.list_tools() if t["name"] == "add_task_plot")
        self.assertNotIn("family", add["inputSchema"].get("required", []))


# ------------------------------------------------------------ several quantities


class MultiQuantityTests(BulkBase):
    QUANTITIES = ["discharge_capacity", "capacity_retention", "coulombic_efficiency"]

    def test_blocks_equal_single_calls_over_the_same_cycles(self):
        samples = [{"kind": "group", "id": self.group.id}, self.sample("c2")]
        settings = {"cycle_end": 12}
        many = structured(call(self.db, "get_cycle_values", samples=samples, settings=settings, quantities=self.QUANTITIES))
        self.assertEqual([b["key"] for b in many["quantities"]], self.QUANTITIES)
        for block in many["quantities"]:
            single = structured(call(self.db, "get_cycle_values", samples=samples,
                                     settings={**settings, "quantity": block["key"]}))
            self.assertEqual(block["samples"], single["samples"], block["key"])
            self.assertEqual((block["label"], block["unit"]), (single["quantity"]["label"], single["quantity"]["unit"]))
        self.assertNotIn("quantity", many["settings"])
        cycles = [[p["cycle"] for p in s.get("points", s.get("mean", {}).get("points", []))] for s in many["quantities"][0]["samples"]]
        cycles_again = [[p["cycle"] for p in s.get("points", s.get("mean", {}).get("points", []))] for s in many["quantities"][1]["samples"]]
        self.assertEqual(cycles, cycles_again)

    def test_one_cycle_calculation_serves_all_quantities(self):
        from app.services import cycles_compute

        with mock.patch.object(cycles_compute, "compute_cycles_result", wraps=cycles_compute.compute_cycles_result) as spy:
            structured(call(self.db, "get_cycle_values", samples=[self.sample("c1")], settings={"cycle_end": 5},
                            quantities=self.QUANTITIES))
        self.assertEqual(spy.call_count, 1)

    def test_limits_and_exclusivity(self):
        sample = [self.sample("c1")]
        self.assertTrue(call(self.db, "get_cycle_values", samples=sample, quantities=[])["isError"])
        nine = list(mcp_cycles_keys())[:9]
        self.assertTrue(call(self.db, "get_cycle_values", samples=sample, quantities=nine)["isError"])
        dup = call(self.db, "get_cycle_values", samples=sample, quantities=["fec", "fec"])
        self.assertIn("distinct", text_of(dup))
        both = call(self.db, "get_cycle_values", samples=sample, settings={"quantity": "fec"}, quantities=["capacity_retention"])
        self.assertIn("not both", text_of(both))
        unknown = call(self.db, "get_cycle_values", samples=sample, quantities=["discharge_capacity", "nonsense"])
        self.assertIn("Unknown quantity 'nonsense'", text_of(unknown))
        eight = structured(call(self.db, "get_cycle_values", samples=sample, settings={"cycle_end": 3}, quantities=nine[:8]))
        self.assertEqual(len(eight["quantities"]), 8)

    def test_each_block_keeps_its_own_cap(self):
        with mock.patch("app.services.mcp_cycles.MAX_VALUES_PER_SAMPLE", 3):
            many = structured(call(self.db, "get_cycle_values", samples=[self.sample("c1")], settings={"cycle_end": 10},
                                   quantities=["discharge_capacity", "charge_capacity"]))
        for block in many["quantities"]:
            series = block["samples"][0]
            self.assertTrue(series["truncated"])
            self.assertEqual(len(series["points"]), 3)
        self.assertIn("capped", many["summary"])


def mcp_cycles_keys():
    from app.services import mcp_cycles

    return mcp_cycles.quantity_catalog().keys()


# --------------------------------------------------------------- several plots


class MultiValuesTests(BulkBase):
    def start(self):
        return structured(call(self.db, "start_task", title="Bulk", samples=[self.sample("c1")], plots=self.three_plots()))

    def test_parity_with_single_plot_calls(self):
        task = self.start()
        many = structured(call(self.db, "get_task_values", task_id=task["task_id"], all_plots=True))
        self.assertEqual([p["plot_key"] for p in many["plots"]], ["p1", "p2", "p3"])
        for entry in many["plots"]:
            single = structured(call(self.db, "get_task_values", task_id=task["task_id"], plot_key=entry["plot_key"]))
            # Each entry is exactly the single call's result, plus the plot's name and family.
            self.assertEqual({k: v for k, v in entry.items() if k not in ("name", "family")},
                             {k: v for k, v in single.items() if k not in ("name", "family")})
            self.assertEqual(entry["family"], {"p1": "cycles", "p2": "cycles", "p3": "time_capacity"}[entry["plot_key"]])
        some = structured(call(self.db, "get_task_values", task_id=task["task_id"], plot_keys=["p3", "p1"]))
        self.assertEqual([p["plot_key"] for p in some["plots"]], ["p1", "p3"])  # task order

    def test_exclusive_and_unknown_keys(self):
        task = self.start()
        both = call(self.db, "get_task_values", task_id=task["task_id"], plot_key="p1", plot_keys=["p2"])
        self.assertTrue(both["isError"])
        both = call(self.db, "get_task_values", task_id=task["task_id"], plot_keys=["p2"], all_plots=True)
        self.assertTrue(both["isError"])
        unknown = call(self.db, "get_task_values", task_id=task["task_id"], plot_keys=["p9"])
        self.assertIn("no plot 'p9'", text_of(unknown))

    def test_time_capacity_plots_share_one_point_budget(self):
        task = structured(call(self.db, "start_task", title="Bulk", samples=[self.sample("c1")], plots=[
            {"family": "time_capacity", "name": "A", "settings": {"cycles": [1]}},
            {"family": "cycles", "name": "B"},
            {"family": "time_capacity", "name": "C", "settings": {"cycles": [2]}},
        ]))
        seen = []

        def fake(db, view, max_points=None, max_total_points=None):
            seen.append((view["plot_key"], max_total_points))
            return {"summary": "x", "family": view["family"], "data_signature": "s"}

        with mock.patch.object(mcp_task_tools, "_family_values", fake), \
                mock.patch.object(mcp_task_tools, "_prepare_values", lambda *a, **k: None):
            structured(call(self.db, "get_task_values", task_id=task["task_id"], all_plots=True, max_total_points=1000))
            structured(call(self.db, "get_task_values", task_id=task["task_id"], plot_keys=["p1", "p3"]))
        self.assertEqual(seen[:2], [("p1", 500), ("p3", 500)])
        default_share = mcp_task_tools.mcp_time_capacity.DEFAULT_TOTAL_POINTS // 2
        self.assertEqual(seen[2:], [("p1", default_share), ("p3", default_share)])

    def test_a_failing_plot_is_an_entry_with_its_error(self):
        task = self.start()
        real = mcp_task_tools._family_values

        def flaky(db, view, *args, **kwargs):
            if view["family"] == "time_capacity":
                raise mcp_task_tools.ToolInputError("Cannot calculate: no recorded voltage.")
            return real(db, view, *args, **kwargs)

        with mock.patch.object(mcp_task_tools, "_family_values", flaky):
            many = structured(call(self.db, "get_task_values", task_id=task["task_id"], all_plots=True))
        bad = many["plots"][2]
        self.assertEqual((bad["plot_key"], bad["error"]), ("p3", "Cannot calculate: no recorded voltage."))
        self.assertIn("samples", many["plots"][0])
        shown = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(shown["state"], "failed")
        self.assertTrue(any("Calculation failed" in a["text"] for a in shown["actions"]))


# -------------------------------------------------------------------- batch style


class BatchStyleTests(BulkBase):
    def start(self):
        return structured(call(self.db, "start_task", title="Bulk", samples=[self.sample("c1"), self.sample("c2")],
                               plots=self.three_plots()))

    def test_one_revision_and_parity_with_per_plot_calls(self):
        task = self.start()
        style = {"palette": "tableau", "x_title": "Cycle number"}
        done = structured(call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1,
                               all_plots=True, style=style))
        self.assertEqual(done["revision"], 2)
        self.assertEqual(done["styled_plots"], ["p1", "p2", "p3"])
        styled = [a for a in done["actions"] if a["text"].startswith("Styled 3 plots")]
        self.assertEqual(len(styled), 1)
        other = self.start()
        revision = 1
        for key in ("p1", "p2", "p3"):
            revision = structured(call(self.db, "set_figure_style", task_id=other["task_id"], expected_revision=revision,
                                       plot_key=key, style=style))["revision"]
        self.assertEqual(revision, 4)
        for key in ("p1", "p2", "p3"):
            a = structured(call(self.db, "get_figure_style", task_id=task["task_id"], plot_key=key))["style"]
            b = structured(call(self.db, "get_figure_style", task_id=other["task_id"], plot_key=key))["style"]
            self.assertEqual(a, b, key)

    def test_a_series_missing_in_some_plots_refuses_naming_them(self):
        task = self.start()
        series = {"series": [{"sample": self.sample("c1"), "part": "ce", "color": "#ff0000"}]}
        refused = call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1,
                       plot_keys=["p1", "p3"], style=series)
        self.assertTrue(refused["isError"])
        text = text_of(refused)
        self.assertIn("nothing was changed", text)
        self.assertIn("'Curves' (p3)", text)
        self.assertNotIn("'Capacity'", text)
        self.assertEqual(structured(call(self.db, "get_task", task_id=task["task_id"]))["revision"], 1)
        outside = call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1, all_plots=True,
                       style={"series": [{"sample": self.sample("c3"), "color": "#00ff00"}]})
        self.assertTrue(outside["isError"])
        self.assertIn("is not a sample of this plot", text_of(outside))
        fine = structured(call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1,
                               plot_keys=["p1", "p2"], style=series))
        self.assertEqual(fine["revision"], 2)

    def test_exclusive_selectors(self):
        task = self.start()
        for extra in ({"plot_key": "p1", "plot_keys": ["p2"]}, {"plot_keys": ["p2"], "all_plots": True},
                      {"plot_key": "p1", "all_plots": True}):
            result = call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1,
                          style={"x_title": "x"}, **extra)
            self.assertTrue(result["isError"], extra)


# --------------------------------------------------------------------- step table


class StepTableTests(BulkBase):
    def rows(self, **extra):
        result = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id], **extra))
        return result, result["cells"][0]["rows"]

    def test_multi_source_rows_durations_currents_and_c_rates(self):
        result, rows = self.rows()
        self.assertEqual([(r["cycle"], r["kind"]) for r in rows], [
            (1, "charge"), (1, "discharge"), (2, "charge"), (2, "discharge"), (3, "charge"),
            (3, "discharge"), (4, "charge"), (4, "discharge"), (5, "charge"), (5, "discharge"),
        ])
        first, second = rows[0], rows[1]
        self.assertEqual((first["step_index"], first["mode"], first["duration_s"]), (1, "CC", 1800.0))
        self.assertEqual((first["start_voltage_v"], first["end_voltage_v"]), (3.5, 3.5))
        self.assertAlmostEqual(first["mean_current_ma"], 1000.0)
        self.assertAlmostEqual(first["max_abs_current_ma"], 1000.0)
        # 1000 mA over a 2.0 mAh nominal capacity.
        self.assertAlmostEqual(first["c_rate"], 500.0)
        self.assertAlmostEqual(second["mean_current_ma"], -1000.0)
        self.assertAlmostEqual(second["c_rate"], 500.0)
        # The app's per-step rule (max - min of the counter): the same 1.0 / 0.99 mAh that
        # get_cycle_values reports for cycle 1 (this synthetic source has no row at a step's start).
        self.assertAlmostEqual(first["capacity_mah"], 1.0)
        self.assertAlmostEqual(second["capacity_mah"], 0.99)
        self.assertAlmostEqual(first["energy_mwh"], 3.5)
        # Every step lasts 1800 s on a continuous clock; the second source continues the first.
        self.assertEqual([r["start_time_h"] for r in rows], [0.5 * i for i in range(10)])
        self.assertEqual(rows[6]["cycle"], 4)  # the second source's first cycle follows the first's last
        self.assertEqual(result["cells"][0]["nominal_capacity_mah"], 2.0)
        self.assertIn("nominal capacity of 2", result["cells"][0]["note"])
        self.assertFalse(result["truncated"])

    def test_step_capacities_add_up_to_the_apps_cycle_capacities(self):
        _result, rows = self.rows()
        values = structured(call(
            self.db, "get_cycle_values", samples=[{"kind": "cell", "id": self.multi.id}],
            quantities=["charge_capacity", "discharge_capacity"],
        ))
        for block in values["quantities"]:
            kind = block["key"].split("_")[0]
            for point in block["samples"][0]["points"]:
                total = sum(r["capacity_mah"] for r in rows if r["cycle"] == point["cycle"] and r["kind"] == kind)
                self.assertAlmostEqual(total, point["value"], places=9, msg=f"{kind} cycle {point['cycle']}")

    def test_cycle_range_and_kind_filter_and_partial_reads_keep_the_clock(self):
        _result, rows = self.rows(cycle_start=4, cycle_end=5)
        self.assertEqual([r["cycle"] for r in rows], [4, 4, 5, 5])
        self.assertEqual(rows[0]["start_time_h"], 3.0)
        _result, discharges = self.rows(step_kinds=["discharge"])
        self.assertEqual({r["kind"] for r in discharges}, {"discharge"})
        self.assertEqual(len(discharges), 5)

    def test_selective_and_whole_record_paths_agree(self):
        _r, indexed = self.rows()
        with mock.patch.object(time_capacity_path, "load_indexed_time_capacity_raw", return_value=None):
            _r, whole = self.rows()
        self.assertEqual(indexed, whole)
        with mock.patch.object(stitch, "stitch_raw", wraps=stitch.stitch_raw) as spy:
            self.rows(cycle_start=2, cycle_end=3)
        spy.assert_not_called()  # the indexed read serves a bounded range without the whole record

    def test_no_nominal_capacity_means_no_c_rate_and_a_note(self):
        result = structured(call(self.db, "get_step_table", cell_ids=[self.nonom.id], cycle_end=1))
        block = result["cells"][0]
        self.assertTrue(block["rows"])
        self.assertTrue(all("c_rate" not in row for row in block["rows"]))
        self.assertIsNone(block["nominal_capacity_mah"])
        self.assertIn("no nominal capacity", block["note"])

    def test_truncation_returns_whole_cycles_and_names_the_next(self):
        with mock.patch.object(mcp_step_table, "MAX_ROWS", 4):
            result, rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["first_cycle_not_returned"], {"cell_id": self.multi.id, "cycle": 3})
        with mock.patch.object(mcp_step_table, "MAX_ROWS", 3):
            result, rows = self.rows()
        self.assertEqual([r["cycle"] for r in rows], [1, 1])  # cycle 2 would be cut: not returned at all
        self.assertEqual(result["first_cycle_not_returned"]["cycle"], 2)

    def test_limits_and_unknown_cell(self):
        self.assertTrue(call(self.db, "get_step_table", cell_ids=[])["isError"])
        ids = [self.multi.id, self.nonom.id, self.cells["c1"].id, self.cells["c2"].id, self.cells["c3"].id]
        self.assertTrue(call(self.db, "get_step_table", cell_ids=ids)["isError"])
        self.assertIn("distinct", text_of(call(self.db, "get_step_table", cell_ids=[self.multi.id, self.multi.id])))
        self.assertIn("No cell with ID 99999", text_of(call(self.db, "get_step_table", cell_ids=[99999])))
        self.assertTrue(call(self.db, "get_step_table", cell_ids=[self.multi.id], cycle_start=5, cycle_end=2)["isError"])
        both = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id, self.nonom.id], cycle_end=1))
        self.assertEqual(len(both["cells"]), 2)

    def test_scope_and_hidden_names(self):
        folder = Folder(name="Shared-folder")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=self.multi.id))
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id])
        self.db.commit()
        refused = call(self.db, "get_step_table", cell_ids=[self.nonom.id])
        self.assertTrue(refused["isError"])
        self.assertIn(f"No cell with ID {self.nonom.id}", text_of(refused))
        shown = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id], cycle_end=1))
        self.assertEqual(shown["cells"][0]["name"], "cell-multi")
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        hidden = call(self.db, "get_step_table", cell_ids=[self.multi.id], cycle_end=1)
        self.assertNotIn("cell-multi", json.dumps(hidden))
        self.assertNotIn("PRIVATE", json.dumps(hidden))
        self.assertNotIn(tasks_base.base.SECRET_PATH.replace("\\", "\\\\"), json.dumps(hidden))


# -------------------------------------------------------------------- thresholds


class ThresholdTests(BulkBase):
    def metrics(self, **extra):
        return structured(call(self.db, "get_cycle_metrics", samples=[self.sample("c1")], **extra))

    def test_80_matches_the_existing_metric_and_others_follow_the_dip_rule(self):
        base = self.metrics()["samples"][0]["metrics"]
        both = self.metrics(retention_thresholds_pct=[80, 90, 97.5], retention_at_cycles=[1, 10, 9999])["samples"][0]["metrics"]
        self.assertEqual(both["cycles_to_80_pct"], base["cycles_to_80_pct"])
        self.assertIn("cycles_to_90_pct", both)
        self.assertIn("cycles_to_97.5_pct", both)
        self.assertIsNone(both["retention_at_cycle_9999_pct"])
        self.assertAlmostEqual(both["retention_at_cycle_1_pct"], 100.0 * 0.99 / 0.99, delta=2.0)
        # The rule itself: stays below for good, brief dips ignored, never extrapolated.
        rule = mcp_cycle_metrics.cycles_to_threshold
        cycles = list(range(1, 11))
        self.assertEqual(rule(cycles, [100, 95, 85, 79, 82, 78, 77, 76, 75, 74], 80), 6)
        self.assertEqual(rule(cycles, [100, 99, 98, 97, 96, 95, 94, 93, 92, 91], 80), None)
        self.assertEqual(rule(cycles, [70] * 10, 80), 1)
        self.assertEqual(rule(cycles, [100, None, 90, 85, 70, 60, 60, 60, 60, 60], 65), 6)
        self.assertEqual(rule(cycles, [100, 99, 98, 97, 96, 95, 94, 93, 92, 91], 95), 7)

    def test_80_equals_the_metric_on_a_fading_cell_and_definitions_are_given(self):
        fading = self.metrics(retention_thresholds_pct=[80, 99], settings={"cycle_end": 50})
        row = fading["samples"][0]["metrics"]
        self.assertIn("cycles_to_99_pct", row)
        self.assertIn("cycles_to_99_pct", fading["definitions"])
        self.assertIn("99 %", fading["definitions"]["cycles_to_99_pct"]["definition"])

    def test_value_checks(self):
        for bad in ([0.5], [101], [10, 20, 30, 40, 50, 60]):
            self.assertTrue(call(self.db, "get_cycle_metrics", samples=[self.sample("c1")],
                                 retention_thresholds_pct=bad)["isError"], bad)
        self.assertTrue(call(self.db, "get_cycle_metrics", samples=[self.sample("c1")],
                             retention_at_cycles=list(range(1, 12)))["isError"])

    def test_group_rows_aggregate_and_compare_groups_accepts_the_names(self):
        result = structured(call(self.db, "get_cycle_metrics", samples=[{"kind": "group", "id": self.group.id}],
                                 retention_thresholds_pct=[90], retention_at_cycles=[5]))
        block = result["samples"][0]
        self.assertIn("retention_at_cycle_5_pct", block["group"]["metrics"])
        self.assertEqual(block["group"]["metrics"]["retention_at_cycle_5_pct"]["n"], 2)
        for member in block["members"]:
            self.assertIn("retention_at_cycle_5_pct", member["metrics"])
        other = mcp_replicate_group(self)
        compared = structured(call(self.db, "compare_groups", groups=[self.group.id, other.id],
                                   metrics=["retention_at_cycle_5_pct", "cycles_to_90_pct"],
                                   retention_thresholds_pct=[90], retention_at_cycles=[5]))
        self.assertEqual(set(compared["metrics"]), {"retention_at_cycle_5_pct", "cycles_to_90_pct"})
        refused = call(self.db, "compare_groups", groups=[self.group.id, other.id], metrics=["cycles_to_90_pct"])
        self.assertTrue(refused["isError"])
        self.assertIn("only with the matching", text_of(refused))


def mcp_replicate_group(test):
    from app.models import ReplicateGroup, ReplicateGroupCell

    group = ReplicateGroup(name="Group-H")
    test.db.add(group)
    test.db.flush()
    test.db.add(ReplicateGroupCell(group_id=group.id, cell_id=test.cells["c1"].id, position=0))
    test.db.add(ReplicateGroupCell(group_id=group.id, cell_id=test.cells["c3"].id, position=1))
    test.db.commit()
    return group


# -------------------------------------------------------------------- raw data


class RawFileTests(BulkBase):
    def raw(self, cell=None, **extra):
        return call(self.db, "get_raw_data_file", cell_id=(cell or self.multi).id, **extra)

    def refs_of(self, cell):
        return engine.current_source_refs([link.file for link in engine.ordered_cell_source_links(cell)])

    def test_content_equals_the_stitched_record(self):
        answer = structured(self.raw())
        self.assertFalse(answer["reused"])
        path = Path(answer["path"])
        self.assertEqual(path.parent, mcp_raw_data.data_dir())
        self.assertRegex(path.name, rf"^cell-{self.multi.id}-[0-9a-f]{{12}}\.parquet$")
        frame = pd.read_parquet(path)
        stitched, _segments, _missing = stitch.stitch_raw(self.refs_of(self.multi))
        self.assertEqual((answer["rows"], len(frame)), (len(stitched), len(stitched)))
        self.assertEqual((answer["first_cycle"], answer["last_cycle"]), (1, 5))
        self.assertEqual(sorted(frame["cycle"].unique()), [1, 2, 3, 4, 5])  # numbered across both sources
        self.assertEqual(frame["source_position"].tolist(), [1] * 12 + [2] * 8)
        self.assertEqual(frame["voltage_v"].tolist(), stitched["voltage_v"].tolist())
        self.assertEqual(frame["current_ma"].tolist(), stitched["current_ma"].tolist())
        self.assertEqual(frame["discharge_capacity_mah"].tolist(), stitched["discharge_capacity_mah"].tolist())
        self.assertEqual(frame["step_index"].tolist(), stitched["step_index"].tolist())
        self.assertEqual(set(frame["kind"]), {"charge", "discharge"})
        self.assertEqual(set(frame["mode"]), {"CC"})
        self.assertTrue(frame["test_time_s"].is_monotonic_increasing)
        self.assertEqual(frame["test_time_s"].iloc[0], 900.0)
        self.assertEqual(frame["test_time_s"].iloc[-1], 18000.0)
        # The step table's start of cycle 4 is the file's clock at that cycle's first row, less its step time.
        first_of_4 = frame[frame["cycle"] == 4].iloc[0]
        self.assertEqual((first_of_4["test_time_s"] - first_of_4["step_time_s"]) / 3600.0, 3.0)
        self.assertEqual([c["name"] for c in answer["columns"]], list(frame.columns))
        self.assertIn("voltage_v", [c["name"] for c in answer["columns"]])
        self.assertIn("filters=", answer["read_example"])
        self.assertTrue(answer["size_bytes"] > 0)

    def test_clock_matches_the_time_capacity_test_start_axis(self):
        # The file counts from the first step's start; the app's consecutive "from test start" axis
        # from the first recorded row. They differ by exactly the first row's step time, in every
        # cycle of both sources.
        task = structured(call(
            self.db, "start_task", title="clock", samples=[{"kind": "cell", "id": self.multi.id}],
            family="time_capacity",
            settings={"view": "voltage_current", "x_axis": "time", "display_mode": "consecutive",
                      "time_reference": "test_start", "time_unit": "min", "cycles": [1, 2, 3, 4, 5]},
        ))
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"], max_points=1000))
        app_minutes = [x for series in values["cells"][0]["series"] for x in series["x"]]
        frame = pd.read_parquet(structured(self.raw())["path"])
        offset = frame["step_time_s"].iloc[0]
        self.assertEqual(len(app_minutes), len(frame))
        for app, file_s in zip(app_minutes, frame["test_time_s"]):
            self.assertAlmostEqual(app * 60.0, file_s - offset, places=6)

    def test_file_carries_no_names_paths_or_notes(self):
        answer = structured(self.raw())
        parquet = pq.ParquetFile(answer["path"])
        meta = {k.decode(): v.decode() for k, v in parquet.schema_arrow.metadata.items()}
        self.assertEqual(meta["cellxplorer_cell_id"], str(self.multi.id))
        self.assertEqual(len(meta["cellxplorer_data_signature"]), 64)
        self.assertEqual(json.loads(meta["cellxplorer_units"])["voltage_v"], "V")
        blob = Path(answer["path"]).read_bytes() + json.dumps(answer).encode()
        for secret in (b"cell-multi", b"PRIVATE", b"PrivateLab", b"m1.ndax", b"Secret.Key"):
            self.assertNotIn(secret, blob)
        self.assertNotIn("cell-multi", json.dumps(meta))

    def test_row_groups_end_at_cycle_boundaries(self):
        with mock.patch.object(mcp_raw_data, "ROW_GROUP_ROWS", 5):
            answer = structured(self.raw())
        parquet = pq.ParquetFile(answer["path"])
        self.assertGreater(parquet.num_row_groups, 1)
        seen = []
        for index in range(parquet.num_row_groups):
            cycles = set(parquet.read_row_group(index, columns=["cycle"]).column("cycle").to_pylist())
            for cycle in cycles:
                self.assertNotIn(cycle, seen)  # a cycle never spans two groups
            seen += sorted(cycles)
        filtered = pd.read_parquet(answer["path"], columns=["cycle"], filters=[("cycle", ">=", 4), ("cycle", "<=", 5)])
        self.assertEqual(sorted(filtered["cycle"].unique()), [4, 5])

    def test_reuse_does_not_open_the_file_or_a_cache_or_write(self):
        first = structured(self.raw())
        path = Path(first["path"])
        before = path.stat().st_mtime_ns
        with mock.patch("pyarrow.parquet.ParquetFile", side_effect=AssertionError("opened")), \
                mock.patch("pyarrow.parquet.read_table", side_effect=AssertionError("opened")), \
                mock.patch("pandas.read_parquet", side_effect=AssertionError("opened")), \
                mock.patch.object(cache, "load_raw", side_effect=AssertionError("cache")), \
                mock.patch.object(cache, "raw_path", side_effect=AssertionError("cache")), \
                mock.patch.object(stitch, "stitch_raw", side_effect=AssertionError("stitched")), \
                mock.patch.object(mcp_raw_data, "write_raw_file", side_effect=AssertionError("written")), \
                mock.patch("builtins.open", side_effect=AssertionError("opened a file")):
            second = structured(self.raw())
        self.assertTrue(second["reused"])
        self.assertEqual(path.stat().st_mtime_ns, before)
        self.assertEqual((second["path"], second["rows"], second["size_bytes"]), (first["path"], first["rows"], first["size_bytes"]))

    def test_reuse_after_a_restart_reads_only_the_small_sidecar(self):
        first = structured(self.raw())
        with mcp_raw_data._cond:
            mcp_raw_data._known.clear()
        with mock.patch("pyarrow.parquet.ParquetFile", side_effect=AssertionError("opened")), \
                mock.patch("pandas.read_parquet", side_effect=AssertionError("opened")):
            again = structured(self.raw())
        self.assertTrue(again["reused"])
        self.assertEqual(again["rows"], first["rows"])

    def test_a_changed_cell_writes_a_new_file_and_removes_the_old_one(self):
        first = structured(self.raw())
        old = Path(first["path"])
        again = structured(self.raw())
        self.assertTrue(again["reused"])
        # Putting the second source first changes the cell's ordered sources, so its record changes.
        first_link, second_link = engine.ordered_cell_source_links(self.db.get(Cell, self.multi.id))
        first_link.position, second_link.position = 1, 0
        self.db.commit()
        second = structured(self.raw())
        self.assertNotEqual(second["path"], first["path"])
        self.assertFalse(second["reused"])
        self.assertFalse(old.exists())
        self.assertFalse(mcp_raw_data.sidecar_path(old).exists())
        self.assertEqual([p.name for p in mcp_raw_data.data_dir().glob("cell-*.parquet")], [Path(second["path"]).name])
        self.assertEqual(second["rows"], 20)

    def test_the_write_is_atomic(self):
        directory = mcp_raw_data.data_dir()
        seen = []
        real = mcp_raw_data.write_raw_file

        def watch(refs, out_path, meta, rows, progress=None):
            seen.append((out_path.name, out_path.parent))
            result = real(refs, out_path, meta, rows, progress)
            # While being written the final name does not exist yet.
            self.assertFalse(any(p.suffix == ".parquet" for p in directory.iterdir()))
            return result

        with mock.patch.object(mcp_raw_data, "write_raw_file", watch):
            answer = structured(self.raw())
        self.assertIn(".tmp-", seen[0][0])
        self.assertTrue(Path(answer["path"]).exists())
        self.assertEqual([p.name for p in directory.iterdir() if ".tmp-" in p.name], [])

    def test_a_failed_build_leaves_no_file(self):
        def boom(*args, **kwargs):
            Path(args[1]).write_bytes(b"half")
            raise RuntimeError("secret C:\\path")

        with mock.patch.object(mcp_raw_data, "write_raw_file", boom):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertNotIn("secret", text_of(result))
        self.assertEqual(list(mcp_raw_data.data_dir().iterdir()), [])

    def test_scope_refusal_and_hidden_names(self):
        folder = Folder(name="Shared-folder")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=self.multi.id))
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id], hide_names=True)
        self.db.commit()
        refused = self.raw(self.nonom)
        self.assertTrue(refused["isError"])
        self.assertIn(f"No cell with ID {self.nonom.id}", text_of(refused))
        self.assertFalse(mcp_raw_data.data_dir().exists())
        ok = self.raw()
        self.assertNotIn("cell-multi", json.dumps(ok))
        self.assertNotIn("PRIVATE", json.dumps(ok))

    def test_oversize_cell_is_refused_naming_its_size(self):
        with mock.patch.object(mcp_raw_data, "FOLDER_BYTES", 10):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertRegex(text_of(result), r"about \d+\.\d MB, larger than the 0\.0 MB")
        self.assertFalse(mcp_raw_data.data_dir().exists())
        # A file that turns out over the folder's size after writing is refused and removed.
        real = mcp_raw_data.write_raw_file

        def fat(refs, out_path, meta, rows, progress=None):
            facts = real(refs, out_path, meta, rows, progress)
            out_path.write_bytes(out_path.read_bytes() + b"0" * 200_000)
            return facts

        with mock.patch.object(mcp_raw_data, "write_raw_file", fat), mock.patch.object(mcp_raw_data, "FOLDER_BYTES", 100_000):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertIn("larger than", text_of(result))
        self.assertEqual(list(mcp_raw_data.data_dir().glob("*.parquet")), [])

    def test_tool_description_and_registration(self):
        tools = {t["name"]: t for t in mcp_tools.list_tools()}
        raw, steps = tools["get_raw_data_file"], tools["get_step_table"]
        self.assertIn("never paste", raw["description"])
        self.assertIn("cloud sandbox", raw["description"])
        self.assertFalse(raw["annotations"]["readOnlyHint"])
        self.assertEqual(raw["inputSchema"]["required"], ["cell_id"])
        self.assertEqual(steps["inputSchema"]["properties"]["cell_ids"]["maxItems"], 4)


class RawCleanupTests(BulkBase):
    def make(self, name, size=10, age_days=0.0, returned_days=None):
        directory = mcp_raw_data.data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        path.write_bytes(b"x" * size)
        mcp_raw_data.sidecar_path(path).write_text("{}", encoding="utf-8")
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
        if returned_days is not None:
            mcp_raw_data._returned[name] = time.time() - returned_days * 86400
        return path

    def test_files_not_returned_for_14_days_go_at_the_next_build(self):
        old = self.make("cell-901-aaaaaaaaaaaa.parquet", age_days=20)
        recent = self.make("cell-902-bbbbbbbbbbbb.parquet", age_days=20, returned_days=2)
        fresh = self.make("cell-903-cccccccccccc.parquet", age_days=1)
        stale_tmp = mcp_raw_data.data_dir() / "cell-904-dddddddddddd.parquet.tmp-abc"
        stale_tmp.write_bytes(b"x")
        self.assertTrue(old.exists())  # nothing sweeps on its own
        structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
        self.assertFalse(old.exists())
        self.assertFalse(mcp_raw_data.sidecar_path(old).exists())
        self.assertTrue(recent.exists())
        self.assertTrue(fresh.exists())
        self.assertFalse(stale_tmp.exists())

    def test_the_folder_stays_under_budget_least_recently_returned_first(self):
        a = self.make("cell-911-aaaaaaaaaaaa.parquet", size=100, returned_days=5)
        b = self.make("cell-912-bbbbbbbbbbbb.parquet", size=100, returned_days=3)
        c = self.make("cell-913-cccccccccccc.parquet", size=100, returned_days=1)
        mcp_raw_data.enforce_budget(mcp_raw_data.data_dir(), keep=b, budget=250)
        self.assertEqual([p.exists() for p in (a, b, c)], [False, True, True])
        mcp_raw_data.enforce_budget(mcp_raw_data.data_dir(), keep=b, budget=1)
        self.assertEqual([p.exists() for p in (a, b, c)], [False, True, False])  # never the one just built

    def test_a_build_enforces_the_budget_but_keeps_its_own_file(self):
        old = self.make("cell-921-aaaaaaaaaaaa.parquet", size=39000, returned_days=1)
        with mock.patch.object(mcp_raw_data, "FOLDER_BYTES", 10 ** 7):
            structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
            self.assertTrue(old.exists())  # room enough: nothing is removed
        with mock.patch.object(mcp_raw_data, "FOLDER_BYTES", 41000):
            first = structured(call(self.db, "get_raw_data_file", cell_id=self.nonom.id))
        self.assertTrue(Path(first["path"]).exists())
        self.assertFalse(old.exists())

    def test_connection_off_deletes_the_folder_and_stops_a_build(self):
        structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
        self.assertTrue(any(mcp_raw_data.data_dir().glob("*.parquet")))
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertFalse(mcp_raw_data.data_dir().exists())
        mcp_connector.set_connector(self.db, enabled=True)

    def test_connection_off_cancels_a_running_build(self):
        started, release = threading.Event(), threading.Event()
        real = mcp_raw_data.write_raw_file

        def slow(refs, out_path, meta, rows, progress=None):
            started.set()
            release.wait(10)
            progress(1, 2)  # raises once cancelled
            return real(refs, out_path, meta, rows, progress)

        results = []
        with mock.patch.object(mcp_raw_data, "write_raw_file", slow):
            worker = threading.Thread(target=lambda: results.append(
                call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=self.multi.id)))
            worker.start()
            self.assertTrue(started.wait(10))
            mcp_connector.set_connector(self.db, enabled=False)
            release.set()
            worker.join(20)
        self.assertTrue(results[0]["isError"])
        self.assertFalse(mcp_raw_data.data_dir().exists() and any(mcp_raw_data.data_dir().glob("*.parquet")))
        mcp_connector.set_connector(self.db, enabled=True)


class RawVisibilityTests(BulkBase):
    def test_activity_and_sent_record_once_per_cell_per_session(self):
        def call_in(session_id):
            return mcp_tools.call_tool(self.db, "get_raw_data_file", {"cell_id": self.multi.id}, "Client", session_id)

        def events():
            return self.db.query(ActivityEvent).filter(ActivityEvent.action == "raw_data_file_for_ai").count()

        structured(call_in("session-one-0001"))
        session = "session-two-0002"
        built = structured(mcp_tools.call_tool(self.db, "get_raw_data_file", {"cell_id": self.multi.id}, "Client", session))
        self.assertTrue(built["reused"])
        self.assertEqual(events(), 2)  # the first return in each session is logged
        record = mcp_sent_record.session_record(session)
        self.assertEqual([e["tool"] for e in record["entries"]], ["get_raw_data_file"])
        self.assertEqual(record["entries"][0]["detail"], f"raw data file for cell {self.multi.id}")
        for _ in range(3):
            structured(mcp_tools.call_tool(self.db, "get_raw_data_file", {"cell_id": self.multi.id}, "Client", session))
        self.assertEqual(events(), 2)
        self.assertEqual(len(mcp_sent_record.session_record(session)["entries"]), 1)
        other = structured(mcp_tools.call_tool(self.db, "get_raw_data_file", {"cell_id": self.nonom.id}, "Client", session))
        self.assertEqual(events(), 3)
        self.assertEqual(len(mcp_sent_record.session_record(session)["entries"]), 2)
        self.assertFalse(other["reused"])


class RawLoadOnAppTests(BulkBase):
    """Owner requirement: the assistant never makes the app slow."""

    def test_no_work_at_import_or_idle(self):
        code = (
            "import os, sys, threading\n"
            f"sys.path[:0] = [r'{ROOT / 'backend'}', r'{ROOT}']\n"
            "import app.services.mcp_raw_data as raw, app.services.mcp_step_table as steps, app.services.mcp_tools\n"
            "names = sorted(t.name for t in threading.enumerate())\n"
            "assert names == ['MainThread'], names\n"
            "assert not raw.data_dir().exists(), raw.data_dir()\n"
            "assert not raw._builds and not raw._known\n"
            "import multiprocessing\n"
            "assert not multiprocessing.active_children()\n"
            "print('quiet')\n"
        )
        import tempfile

        with tempfile.TemporaryDirectory() as data:
            done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                                  env={**os.environ, "CELLXPLORER_DATA": data})
        self.assertEqual(done.stdout.strip(), "quiet", done.stderr[-800:])

    def test_nothing_runs_after_a_call_finishes(self):
        structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
        deadline = time.time() + 10
        while time.time() < deadline and any(t.name == "mcp-raw-data" for t in threading.enumerate()):
            time.sleep(0.05)
        self.assertFalse(any(t.name == "mcp-raw-data" for t in threading.enumerate()))
        files = sorted(p.name for p in mcp_raw_data.data_dir().iterdir())
        stamps = {p: p.stat().st_mtime_ns for p in mcp_raw_data.data_dir().iterdir()}
        time.sleep(0.3)
        # No timer rewrote, refreshed or swept anything; a second call reuses.
        self.assertEqual(sorted(p.name for p in mcp_raw_data.data_dir().iterdir()), files)
        self.assertEqual({p: p.stat().st_mtime_ns for p in mcp_raw_data.data_dir().iterdir()}, stamps)
        self.assertEqual([t for t in threading.enumerate() if t.name.startswith("mcp-")], [])

    def test_a_changed_cell_is_rebuilt_only_when_asked_again(self):
        structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
        with mock.patch.object(mcp_raw_data, "write_raw_file", side_effect=AssertionError("built on its own")) as writer:
            time.sleep(0.2)
        writer.assert_not_called()

    def test_the_worker_asks_for_below_normal_priority_and_a_parent_watchdog(self):
        class Pipe:
            def __init__(self):
                self.sent = []

            def send(self, message):
                self.sent.append(message)

            def close(self):
                pass

        out = mcp_raw_data.data_dir() / "worker.parquet.tmp-1"
        pairs = [(r.file_hash, r.parser_version) for r in engine.current_source_refs(
            [link.file for link in engine.ordered_cell_source_links(self.cells["c1"])])]
        conn = Pipe()
        with mock.patch.object(process_priority, "apply_background_process_priority", return_value=True) as priority, \
                mock.patch.object(process_priority, "install_parent_death_watchdog", return_value=True) as watchdog:
            mcp_raw_data._worker_main(conn, pairs, str(out), {"cellxplorer_cell_id": "1"}, 100)
        priority.assert_called_once_with()
        watchdog.assert_called_once_with()
        self.assertEqual(conn.sent[-1][0], "done")
        self.assertTrue(any(m[0] == "progress" for m in conn.sent))
        self.assertTrue(out.exists())
        # The platform helper itself is a no-op away from Windows and uses BELOW_NORMAL on Windows.
        self.assertEqual(process_priority.BELOW_NORMAL_PRIORITY_CLASS, 0x00004000)
        with mock.patch.object(process_priority.os, "name", "posix"):
            self.assertFalse(process_priority.apply_background_process_priority())

    def test_a_worker_error_reaches_the_parent_as_an_error_message(self):
        class Pipe:
            sent = []

            def send(self, message):
                self.sent.append(message)

            def close(self):
                pass

        conn = Pipe()
        with mock.patch.object(process_priority, "apply_background_process_priority"), \
                mock.patch.object(process_priority, "install_parent_death_watchdog"):
            mcp_raw_data._worker_main(conn, [("00" * 32, "nb:none")], str(mcp_raw_data.data_dir() / "x.tmp-1"), {}, 100)
        self.assertEqual(conn.sent[-1][0], "error")
        self.assertNotIn("Traceback", conn.sent[-1][1])

    def test_the_real_spawned_process_builds_the_file(self):
        with mock.patch.object(mcp_raw_data, "RUN_IN_PROCESS", True):
            answer = structured(call(self.db, "get_raw_data_file", cell_id=self.multi.id))
        self.assertEqual(len(pd.read_parquet(answer["path"])), 20)
        self.assertEqual(answer["rows"], 20)

    def test_a_second_cell_waits_for_the_one_running_build(self):
        gate, started = threading.Event(), threading.Event()
        active = {"now": 0, "max": 0}
        real = mcp_raw_data.write_raw_file

        def tracked(refs, out_path, meta, rows, progress=None):
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            started.set()
            gate.wait(20)
            try:
                return real(refs, out_path, meta, rows, progress)
            finally:
                active["now"] -= 1

        results = {}

        def run(label, cell):
            results[label] = call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=cell.id)

        with mock.patch.object(mcp_raw_data, "write_raw_file", tracked), mock.patch.object(mcp_raw_data, "WAIT_SECONDS", 20.0):
            first = threading.Thread(target=run, args=("a", self.multi))
            first.start()
            self.assertTrue(started.wait(10))
            # Another cell asks while the first builds: it must wait, then run after it, never beside it.
            with mock.patch.object(mcp_raw_data, "WAIT_SECONDS", 0.6):
                refused = call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=self.nonom.id)
            self.assertTrue(refused["isError"])
            self.assertEqual(refused["structuredContent"]["state"], "preparing")
            self.assertIn("one at a time", text_of(refused))
            second = threading.Thread(target=run, args=("b", self.nonom))
            second.start()
            time.sleep(0.5)
            self.assertEqual(active["now"], 1)
            gate.set()
            first.join(30)
            second.join(30)
        self.assertEqual(active["max"], 1)
        self.assertFalse(results["a"]["isError"], results["a"])
        self.assertFalse(results["b"]["isError"], results["b"])

    def test_two_calls_for_one_cell_share_one_build(self):
        gate, started = threading.Event(), threading.Event()
        count = {"n": 0}
        real = mcp_raw_data.write_raw_file

        def counted(refs, out_path, meta, rows, progress=None):
            count["n"] += 1
            started.set()
            gate.wait(20)
            return real(refs, out_path, meta, rows, progress)

        results = []
        lock = threading.Lock()

        def run():
            result = call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=self.multi.id)
            with lock:
                results.append(result)

        with mock.patch.object(mcp_raw_data, "write_raw_file", counted):
            threads = [threading.Thread(target=run), threading.Thread(target=run)]
            threads[0].start()
            self.assertTrue(started.wait(10))
            threads[1].start()
            time.sleep(0.4)
            gate.set()
            for thread in threads:
                thread.join(30)
        self.assertEqual(count["n"], 1)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(not r["isError"] for r in results), results)
        self.assertEqual(results[0]["structuredContent"]["path"], results[1]["structuredContent"]["path"])

    def test_a_build_shows_in_processing_and_cancelling_it_stops_the_call(self):
        started, release = threading.Event(), threading.Event()
        real = mcp_raw_data.write_raw_file

        def slow(refs, out_path, meta, rows, progress=None):
            started.set()
            release.wait(20)
            progress(1, 4)
            return real(refs, out_path, meta, rows, progress)

        results = []
        with mock.patch.object(mcp_raw_data, "write_raw_file", slow):
            worker = threading.Thread(target=lambda: results.append(
                call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=self.multi.id)))
            worker.start()
            self.assertTrue(started.wait(10))
            jobs = [j for j in background_jobs.list_jobs() if j["kind"] == mcp_raw_data.JOB_KIND]
            self.assertEqual(len(jobs), 1)
            self.assertIn(f"cell {self.multi.id}", jobs[0]["title"])
            self.assertEqual(jobs[0]["status"], "running")
            background_jobs.cancel_job_by_token(jobs[0]["token"])
            release.set()
            worker.join(30)
        self.assertTrue(results[0]["isError"])
        self.assertIn("cancelled", text_of(results[0]))
        self.assertEqual(list(mcp_raw_data.data_dir().glob("*.parquet")), [])

    def test_still_preparing_when_the_wait_runs_out_then_a_repeat_collects_it(self):
        gate, started = threading.Event(), threading.Event()
        real = mcp_raw_data.write_raw_file

        def gated(refs, out_path, meta, rows, progress=None):
            started.set()
            gate.wait(20)
            return real(refs, out_path, meta, rows, progress)

        with mock.patch.object(mcp_raw_data, "write_raw_file", gated), mock.patch.object(mcp_raw_data, "WAIT_SECONDS", 0.5):
            waiting = call(self.db, "get_raw_data_file", cell_id=self.multi.id)
            self.assertTrue(waiting["isError"])
            self.assertEqual(waiting["structuredContent"]["state"], "preparing")
            gate.set()
            deadline = time.time() + 20
            done = None
            while time.time() < deadline:
                done = call(self.db, "get_raw_data_file", cell_id=self.multi.id)
                if not done["isError"]:
                    break
                time.sleep(0.1)
        self.assertFalse(done["isError"], done)


# ------------------------------------------------------------ review 1 fixes


class RichFixtureTests(BulkBase):
    """Rest, CV charge, a null status row and nanosecond timestamps (review 1: R1-F1, F2, F8, test gaps)."""

    def setUp(self):
        super().setUp()
        self.rich = self.make_cell("cell-rich", ["r1", "r2"], 2.0)

    def stitched(self):
        refs = engine.current_source_refs([link.file for link in engine.ordered_cell_source_links(self.rich)])
        return stitch.stitch_raw(refs)[0]

    def test_the_worker_builds_a_cell_with_rest_cv_null_status_and_nanoseconds(self):
        # The build code is the same in a spawned process; RawLoadOnAppTests keeps the
        # one real-process smoke (Spec 134 Part E).
        answer = structured(call(self.db, "get_raw_data_file", cell_id=self.rich.id))
        frame = pd.read_parquet(answer["path"])
        stitched = self.stitched()
        self.assertEqual(len(frame), len(stitched))
        self.assertEqual(set(frame["kind"]), {"charge", "discharge", "rest"})
        self.assertEqual(set(frame["mode"].dropna()), {"CC", "CV"})
        self.assertTrue(frame.loc[frame["kind"] == "rest", "mode"].isna().all())
        nulls = frame[frame["status"].isna()]
        self.assertEqual(len(nulls), 2)  # cycle 1 of each source
        self.assertEqual(set(nulls["kind"]), {"discharge"})
        self.assertTrue(nulls["mode"].isna().all())
        self.assertEqual(str(frame["timestamp"].dtype), "datetime64[us]")
        self.assertEqual(frame["timestamp"].tolist(), stitched["timestamp"].dt.floor("us").tolist())
        self.assertEqual(
            frame["test_time_s"].tolist(), mcp_step_table.test_clock_s(stitched).tolist()
        )

    def test_selective_and_whole_record_paths_agree_on_an_irregular_two_source_cell(self):
        def rows():
            return structured(call(self.db, "get_step_table", cell_ids=[self.rich.id]))["cells"][0]["rows"]

        indexed = rows()
        with mock.patch.object(time_capacity_path, "load_indexed_time_capacity_raw", return_value=None):
            whole = rows()
        self.assertEqual(indexed, whole)
        self.assertEqual({r["kind"] for r in indexed}, {"charge", "discharge", "rest"})
        self.assertIn("CV", {r.get("mode") for r in indexed})
        self.assertEqual(max(r["cycle"] for r in indexed), 5)
        # a partial range anchors the clock the same way
        with mock.patch.object(stitch, "stitch_raw", wraps=stitch.stitch_raw) as spy:
            part = structured(call(self.db, "get_step_table", cell_ids=[self.rich.id], cycle_start=3, cycle_end=5))
        spy.assert_not_called()
        self.assertEqual(part["cells"][0]["rows"], [r for r in indexed if r["cycle"] >= 3])
        # and it is the file's clock: a step starts at its first row's clock less its step time
        frame = pd.read_parquet(structured(call(self.db, "get_raw_data_file", cell_id=self.rich.id))["path"])
        for row in indexed:
            group = frame[(frame["cycle"] == row["cycle"]) & (frame["step_index"] == row["step_index"])]
            start = (group["test_time_s"].iloc[0] - group["step_time_s"].iloc[0]) / 3600.0
            self.assertAlmostEqual(row["start_time_h"], start, places=9, msg=str(row))

    def test_only_the_four_documented_kinds_leave_the_step_table_and_the_file(self):
        frame = pd.DataFrame({"status": ["Unverified", "CC_Chg", "CC_DChg", "Rest"], "current_ma": [0.0, 1.0, -1.0, 0.0]})
        self.assertEqual(mcp_step_table.row_kinds(frame).tolist(), ["other", "charge", "discharge", "rest"])
        with mock.patch("app.services.time_capacity_derived.phase_from_raw", return_value=["weird", "charge", "rest", "unverified"]):
            self.assertEqual(
                mcp_step_table.row_kinds(frame.assign(status=["a", "b", "c", "d"])).tolist(),
                ["other", "charge", "rest", "other"],
            )

    def test_arrow_conversion_of_missing_strings_and_timestamps(self):
        import numpy as np

        strings = mcp_raw_data.to_arrow(np.array(["CC", None, pd.NA, float("nan")], dtype=object), "string")
        self.assertEqual(strings.to_pylist(), ["CC", None, None, None])
        nanos = pd.Series([pd.Timestamp("2026-01-01 00:00:01.123456789"), pd.NaT])
        self.assertEqual(
            mcp_raw_data.to_arrow(nanos.to_numpy(), "timestamp").to_pylist(),
            [pd.Timestamp("2026-01-01 00:00:01.123456").to_pydatetime(), None],
        )
        aware = pd.Series(pd.to_datetime(["2026-01-01T02:00:00.123456789+02:00"]))
        self.assertEqual(
            mcp_raw_data.to_arrow(aware, "timestamp").to_pylist(),
            [pd.Timestamp("2026-01-01 00:00:00.123456").to_pydatetime()],  # naive UTC
        )
        self.assertIn("UTC", dict((c[0], c[2]) for c in mcp_raw_data.COLUMNS)["timestamp"])

    def test_hidden_names_never_rewrite_the_path_even_for_cells_named_data_and_mcp(self):
        for name in ("data", "mcp"):
            self.db.add(Cell(name=name))
        self.db.commit()
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        answer = structured(call(self.db, "get_raw_data_file", cell_id=self.rich.id))
        path = Path(answer["path"])
        self.assertTrue(path.exists())
        self.assertEqual(path.parent, mcp_raw_data.data_dir())
        self.assertIn(str(path), answer["read_example"])
        again = structured(call(self.db, "get_raw_data_file", cell_id=self.rich.id))
        self.assertEqual(again["path"], str(path))
        self.assertNotIn("cell-rich", json.dumps(answer))
        self.assertNotIn("PRIVATE", json.dumps(answer))


class StepTableBoundsTests(BulkBase):
    def test_a_cancelled_call_stops_between_chunks(self):
        fake = mock.Mock()
        fake.check.side_effect = mcp_calls.CallCancelled()
        with mock.patch.object(mcp_calls, "current", return_value=fake), mcp_access.use(mcp_access.build(self.db)):
            with self.assertRaises(mcp_calls.CallCancelled):
                mcp_step_table._get_step_table(self.db, mcp_step_table.StepTableInput(cell_ids=[self.multi.id]))
        fake.check.assert_called()

    def test_the_scan_is_bounded_and_names_the_next_cycle(self):
        with mock.patch.object(mcp_step_table, "MAX_SCAN_CYCLES", 2):
            result = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id, self.nonom.id], step_kinds=["rest"]))
        self.assertTrue(result["truncated"])
        self.assertEqual(result["first_cycle_not_returned"], {"cell_id": self.multi.id, "cycle": 3})
        first, second = result["cells"]
        self.assertEqual(first["rows"], [])  # no rest steps: the cut is by cycles looked at, not rows
        self.assertTrue(first["truncated"])
        self.assertEqual(first["first_cycle_not_returned"], 3)
        self.assertTrue(second["truncated"])
        self.assertEqual((second["rows"], second["first_cycle_not_returned"]), ([], 1))
        self.assertIn("ask again from cycle 3", result["summary"])

    def test_cells_after_a_row_truncation_carry_their_own_marker(self):
        with mock.patch.object(mcp_step_table, "MAX_ROWS", 4):
            result = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id, self.nonom.id]))
        first, second = result["cells"]
        self.assertEqual((first["truncated"], first["first_cycle_not_returned"]), (True, 3))
        self.assertEqual((second["truncated"], second["first_cycle_not_returned"], second["n_rows"]), (True, 1, 0))
        whole = structured(call(self.db, "get_step_table", cell_ids=[self.multi.id, self.nonom.id]))
        self.assertFalse(whole["truncated"])
        self.assertFalse(any(block["truncated"] for block in whole["cells"]))


class MetricNitTests(BulkBase):
    def test_thresholds_keep_two_decimals_and_cycles_start_at_one(self):
        refused = call(self.db, "get_cycle_metrics", samples=[self.sample("c1")], retention_thresholds_pct=[79.999999])
        self.assertTrue(refused["isError"])
        self.assertIn("at most 2 decimals", text_of(refused))
        ok = structured(call(self.db, "get_cycle_metrics", samples=[self.sample("c1")], retention_thresholds_pct=[79.99, 80]))
        names = {key for sample in ok["samples"] for key in sample.get("metrics", {})}
        self.assertIn("cycles_to_79.99_pct", names)
        self.assertIn("cycles_to_80_pct", names)
        for bad in ([0], [-3]):
            self.assertTrue(call(self.db, "get_cycle_metrics", samples=[self.sample("c1")], retention_at_cycles=bad)["isError"])
        schema = {t["name"]: t for t in mcp_tools.list_tools()}["get_cycle_metrics"]["inputSchema"]
        branches = schema["properties"]["retention_at_cycles"]["anyOf"]
        self.assertEqual(next(b for b in branches if b.get("type") == "array")["items"]["minimum"], 1)


class PlotErrorLoggingTests(BulkBase):
    def test_an_unexpected_plot_error_is_logged_with_its_traceback(self):
        task = structured(call(self.db, "start_task", title="logs", samples=[self.sample("c1")], plots=self.three_plots()))
        real = mcp_task_tools._family_values

        def broken(db, view, *args, **kwargs):
            if view["family"] == "time_capacity":
                raise RuntimeError("boom-in-plot")
            return real(db, view, *args, **kwargs)

        with mock.patch.object(mcp_task_tools, "_family_values", broken), \
                self.assertLogs("app.services.mcp_task_tools", level="ERROR") as logs:
            many = structured(call(self.db, "get_task_values", task_id=task["task_id"], all_plots=True))
        self.assertEqual(many["plots"][2]["error"], "internal error")
        self.assertIn("boom-in-plot", "\n".join(logs.output))


class RawReviewTests(BulkBase):
    def raw(self, cell=None):
        return call(self.db, "get_raw_data_file", cell_id=(cell or self.multi).id)

    def test_a_row_group_never_exceeds_twice_the_target_even_inside_one_cycle(self):
        with mock.patch.object(mcp_raw_data, "ROW_GROUP_ROWS", 1):
            answer = structured(self.raw())
        parquet = pq.ParquetFile(answer["path"])
        sizes = [parquet.metadata.row_group(i).num_rows for i in range(parquet.num_row_groups)]
        self.assertEqual(sum(sizes), 20)
        self.assertLessEqual(max(sizes), 2)

    def test_the_sidecar_is_in_place_before_the_file_is_renamed(self):
        seen = []
        real = os.replace

        def spy(source, target, *a, **k):
            if str(target).endswith(".parquet"):
                seen.append(mcp_raw_data.sidecar_path(Path(target)).exists())
            return real(source, target, *a, **k)

        with mock.patch.object(mcp_raw_data.os, "replace", spy):
            structured(self.raw())
        self.assertEqual(seen, [True])

    def test_a_missing_sidecar_means_rebuild_not_a_degraded_answer(self):
        first = structured(self.raw())
        sidecar = mcp_raw_data.sidecar_path(Path(first["path"]))
        self.assertTrue(sidecar.exists())
        sidecar.unlink()
        mcp_raw_data._known.clear()
        again = structured(self.raw())
        self.assertFalse(again["reused"])
        self.assertEqual(again["rows"], 20)
        self.assertTrue(sidecar.exists())
        self.assertTrue(structured(self.raw())["reused"])

    def test_a_job_cancelled_between_the_write_and_the_rename_leaves_nothing(self):
        real = mcp_raw_data.write_raw_file

        def then_cancel(refs, out_path, meta, rows, progress=None):
            facts = real(refs, out_path, meta, rows, progress)
            # only the job is cancelled (Activity Center): the connection stays on
            background_jobs.cancel_job_by_token(mcp_raw_data._builds[self.multi.id].token)
            return facts

        with mock.patch.object(mcp_raw_data, "write_raw_file", then_cancel):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertIn("cancelled", text_of(result))
        directory = mcp_raw_data.data_dir()
        left = lambda: [p.name for p in directory.glob("*") if p.name != mcp_raw_data.LEDGER_NAME]  # noqa: E731
        deadline = time.time() + 5
        while left() and time.time() < deadline:
            time.sleep(0.05)  # the supervisor removes its temporary file just after answering
        self.assertEqual(left(), [])
        self.assertEqual(mcp_raw_data._failures, {})  # a cancellation is not a failure

    def test_a_purge_around_the_rename_answers_like_a_cancelled_build_and_leaves_no_folder(self):
        with mock.patch.object(mcp_raw_data, "remove_other_versions", side_effect=lambda *a: mcp_raw_data.purge_all()):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertIn("cancelled", text_of(result))
        self.assertFalse(mcp_raw_data.data_dir().exists())

    def test_a_deterministic_failure_is_answered_for_a_minute_without_a_new_build(self):
        calls = []
        now = [1000.0]

        def failing(refs, out_path, meta, rows, progress=None):
            calls.append(1)
            raise mcp_raw_data.BuildError("This cell cannot be written.")

        with mock.patch.object(mcp_raw_data, "write_raw_file", failing), \
                mock.patch.object(mcp_raw_data, "_clock", lambda: now[0]):
            first = self.raw()
            second = self.raw()
            self.assertEqual(len(calls), 1)
            self.assertIn("cannot be written", text_of(first))
            self.assertEqual(text_of(first), text_of(second))
            now[0] += 61
            self.raw()
        self.assertEqual(len(calls), 2)

    def test_a_build_finished_by_another_call_is_used_not_repeated(self):
        structured(self.raw())
        mcp_raw_data._builds.clear()  # the finished record is gone, the file and its facts are not
        refs = self.refs_of(self.multi)
        signature = mcp_raw_data.signature_of(self.multi.id, refs)
        path = mcp_raw_data.file_path(self.multi.id, signature)
        pairs = [(r.file_hash, r.parser_version) for r in refs]
        with mock.patch.object(mcp_raw_data, "_start_build", side_effect=AssertionError("built twice")):
            build = mcp_raw_data._obtain_build(self.multi.id, signature, path, pairs, {})
        self.assertEqual((build.state, build.facts["rows"]), ("done", 20))

    def refs_of(self, cell):
        return engine.current_source_refs([link.file for link in engine.ordered_cell_source_links(cell)])

    def test_the_ledger_keeps_only_files_that_exist(self):
        first = Path(structured(self.raw())["path"])
        ledger = first.parent / mcp_raw_data.LEDGER_NAME
        ledger.write_text(json.dumps({first.name: 9.0, "cell-7-gone.parquet": 5.0}))
        mcp_raw_data.reset_for_tests()
        mcp_raw_data._load_ledger(first.parent)
        self.assertEqual(set(mcp_raw_data._returned), {first.name})
        # a deleted file's entry leaves the saved ledger at the next save
        mcp_raw_data._delete(first)
        other = first.parent / "cell-8-aaaaaaaaaaaa.parquet"
        other.write_bytes(b"x")
        mcp_raw_data.mark_returned(other)
        self.assertEqual(set(json.loads(ledger.read_text())), {other.name})

    def test_every_timestamp_is_converted_to_naive_utc_and_int_columns_null_what_is_not_whole(self):
        import numpy as np

        mixed = pd.Series([
            pd.Timestamp("2026-01-01 10:00:00.5"),
            pd.Timestamp("2026-01-01 10:00:00.5+02:00"),
            pd.Timestamp("2026-01-01 10:00:00.5-05:00"),
        ], dtype=object)
        got = mcp_raw_data.to_arrow(mixed, "timestamp").to_pylist()
        self.assertEqual([g.hour for g in got], [10, 8, 15])  # naive as written; the others in UTC
        ints = mcp_raw_data.to_arrow(np.array([1.0, 2.5, np.inf, np.nan, 3e19, -4.0]), "int64").to_pylist()
        self.assertEqual(ints, [1, None, None, None, None, -4])

    def test_the_result_is_never_scrubbed_even_with_cells_named_like_its_columns(self):
        for name in ("cycle", "kind", "mode", "path", "data", "mcp", "voltage_v", "read_example"):
            self.db.add(Cell(name=name))
        self.db.commit()
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        answer = structured(self.raw())
        frame = pd.read_parquet(answer["path"])
        self.assertEqual([c["name"] for c in answer["columns"]], list(frame.columns))
        self.assertTrue(Path(answer["path"]).exists())
        self.assertIn(answer["path"], answer["read_example"])
        self.assertIn('"cycle"', answer["read_example"])
        self.assertNotIn("cell-multi", json.dumps(answer))

    @unittest.skipUnless(os.name == "nt", "an open file blocks deletion on Windows only")
    def test_a_file_held_open_through_off_and_on_is_refused_clearly_then_rebuilt_and_kept(self):
        path = Path(structured(self.raw())["path"])
        name = path.name
        reader = open(path, "rb")
        try:
            with self.assertLogs("app.services.mcp_raw_data", level="WARNING"):
                mcp_connector.set_connector(self.db, enabled=False)
            with self.assertLogs("app.services.mcp_raw_data", level="WARNING"):
                mcp_connector.set_connector(self.db, enabled=True)  # still open: still pending
            self.assertIn(name, mcp_raw_data._pending(path.parent))
            with mock.patch.object(mcp_raw_data, "_start_build", side_effect=AssertionError("spawned a build")):
                refused = self.raw()
            self.assertTrue(refused["isError"])
            self.assertIn("still open in another program", text_of(refused))
        finally:
            reader.close()
        again = structured(self.raw())  # the reader let go: the name is cleared and the file rebuilt
        self.assertFalse(again["reused"])
        self.assertEqual(mcp_raw_data._pending(path.parent), [])
        structured(self.raw(self.nonom))  # a later build
        mcp_connector.set_connector(self.db, policies={"work": "allow"})
        mcp_raw_data.retry_pending_purge()
        self.assertTrue(path.exists())
        self.assertTrue(structured(self.raw())["reused"])

    @unittest.skipUnless(os.name == "nt", "an open file blocks deletion on Windows only")
    def test_a_name_still_listed_after_a_successful_rename_is_taken_off_the_list(self):
        path = Path(structured(self.raw())["path"])
        mcp_raw_data._write_pending(path.parent, [path.name])
        path.unlink()
        mcp_raw_data.sidecar_path(path).unlink()
        mcp_raw_data._known.clear()
        mcp_raw_data._builds.clear()
        with mock.patch.object(mcp_raw_data, "_pending", return_value=[]):  # skip the early clean-up
            structured(self.raw())
        self.assertEqual(mcp_raw_data._pending(path.parent), [])
        structured(self.raw(self.nonom))
        mcp_raw_data.retry_pending_purge()
        self.assertTrue(path.exists())

    def test_a_rename_refused_because_the_old_file_is_open_says_so(self):
        real = os.replace

        def refuse(source, target, *a, **k):
            if str(target).endswith(".parquet"):
                raise PermissionError("in use")
            return real(source, target, *a, **k)

        with mock.patch.object(mcp_raw_data.os, "replace", refuse):
            result = self.raw()
        self.assertTrue(result["isError"])
        self.assertIn("still open in another program", text_of(result))
        self.assertNotIn("internal error", text_of(result))
        self.assertEqual(mcp_raw_data._failures, {})  # transient: asking again may work

    @unittest.skipUnless(os.name == "nt", "an open file blocks deletion on Windows only")
    def test_connection_off_during_a_build_leaves_no_pending_entry_for_the_temp_file(self):
        started, release = threading.Event(), threading.Event()
        held = []

        def slow(refs, out_path, meta, rows, progress=None):
            held.append(open(out_path, "wb"))  # the worker's open temporary file
            started.set()
            release.wait(10)
            held.pop().close()
            raise mcp_raw_data._Cancelled()

        results = []
        with mock.patch.object(mcp_raw_data, "write_raw_file", slow):
            worker = threading.Thread(target=lambda: results.append(
                call(Session(bind=self.db.get_bind()), "get_raw_data_file", cell_id=self.multi.id)))
            worker.start()
            self.assertTrue(started.wait(10))
            with self.assertLogs("app.services.mcp_raw_data", level="WARNING"):
                mcp_connector.set_connector(self.db, enabled=False)
            self.assertTrue(any(".tmp-" in n for n in mcp_raw_data._pending(mcp_raw_data.data_dir())))
            release.set()
            worker.join(20)
        directory = mcp_raw_data.data_dir()
        deadline = time.time() + 5
        while directory.exists() and list(directory.glob("*")) and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(list(directory.glob("*")) if directory.exists() else [], [])
        mcp_connector.set_connector(self.db, enabled=True)

    def test_the_ledger_survives_a_restart_and_is_written_atomically(self):
        first = Path(structured(self.raw())["path"])
        directory = first.parent
        ledger = directory / mcp_raw_data.LEDGER_NAME
        self.assertIn(first.name, json.loads(ledger.read_text()))
        stamp = json.loads(ledger.read_text())[first.name]
        # a restart: the memory is empty, the ledger holds an older entry too
        (directory / "cell-7-aaaaaaaaaaaa.parquet").write_bytes(b"x")
        ledger.write_text(json.dumps({first.name: stamp, "cell-7-aaaaaaaaaaaa.parquet": 5.0}))
        mcp_raw_data.reset_for_tests()
        structured(self.raw())  # a reuse: must merge, not overwrite
        saved = json.loads(ledger.read_text())
        self.assertIn("cell-7-aaaaaaaaaaaa.parquet", saved)
        self.assertGreaterEqual(saved[first.name], stamp)
        # and a build after another restart keeps both entries
        mcp_raw_data.reset_for_tests()
        second = Path(structured(self.raw(self.nonom))["path"])
        saved = json.loads(ledger.read_text())
        self.assertTrue({first.name, second.name, "cell-7-aaaaaaaaaaaa.parquet"} <= set(saved))
        self.assertEqual([p.name for p in directory.glob("*.tmp-*")], [])

    def test_logged_pairs_are_bounded(self):
        token = mcp_tasks.CURRENT_SESSION.set("bound-session")
        self.addCleanup(mcp_tasks.CURRENT_SESSION.reset, token)
        with mock.patch.object(mcp_raw_data, "LOGGED_LIMIT", 3):
            for cell_id in range(1, 8):
                mcp_raw_data._log_first(self.db, cell_id)
        self.assertEqual(len(mcp_raw_data._logged), 3)
        self.assertIn(("bound-session", 7), mcp_raw_data._logged)

    @unittest.skipUnless(os.name == "nt", "an open file blocks deletion on Windows only")
    def test_a_file_still_open_survives_the_purge_is_logged_and_goes_at_the_next_connection_on(self):
        path = Path(structured(self.raw())["path"])
        other = path.parent / "cell-9-aaaaaaaaaaaa.parquet"
        other.write_bytes(b"x")
        with open(path, "rb"):
            with self.assertLogs("app.services.mcp_raw_data", level="WARNING") as logs:
                mcp_connector.set_connector(self.db, enabled=False)
            self.assertTrue(path.exists())  # an assistant is still reading it
            self.assertFalse(other.exists())  # the others went
            self.assertTrue((path.parent / mcp_raw_data.PENDING_NAME).exists())
            self.assertIn(path.name, "\n".join(logs.output))
        mcp_connector.set_connector(self.db, enabled=True)  # retry
        self.assertFalse(path.exists())
        self.assertFalse(mcp_raw_data.data_dir().exists())

    @unittest.skipUnless(os.name == "nt", "an open file blocks deletion on Windows only")
    def test_a_left_over_file_is_retried_at_the_next_build_without_touching_new_files(self):
        path = Path(structured(self.raw())["path"])
        with open(path, "rb"):
            with self.assertLogs("app.services.mcp_raw_data", level="WARNING"):
                mcp_raw_data.purge_all()
            self.assertTrue(path.exists())
        # connection still on in this test: a build for another cell runs the retry first
        newer = Path(structured(self.raw(self.nonom))["path"])
        self.assertFalse(path.exists())
        self.assertTrue(newer.exists())
        self.assertFalse((newer.parent / mcp_raw_data.PENDING_NAME).exists())


if __name__ == "__main__":
    unittest.main()
