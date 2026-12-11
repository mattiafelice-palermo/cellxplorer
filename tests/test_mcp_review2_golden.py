"""Review 2 Time/Capacity and metrics fixes over the committed golden library (Spec 126).

R2-F5: the overview of golden cell 101 (71,190 raw rows) is decimated by the engine, yet the values
must describe every row and lose no cycle. R2-F6: the capacity fact of a cycle is its span. R2-F11:
metrics refuse settings they ignore; compare_groups keeps member counts.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_PRIOR_DATA = os.environ.get("CELLXPLORER_DATA")
_MODULE_DATA_ROOT = Path(tempfile.mkdtemp(prefix="cellxplorer-review2-golden-")).resolve()
os.environ["CELLXPLORER_DATA"] = str(_MODULE_DATA_ROOT)
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

import golden_analysis_support  # noqa: E402
from app.services import (  # noqa: E402
    mcp_approvals,
    mcp_connector,
    mcp_cycle_metrics,
    mcp_families,
    mcp_render_queue,
    mcp_task_tools,
    mcp_tasks,
    mcp_time_capacity,
    mcp_tools,
    time_capacity_compute,
)
from app.services.filesystem_cleanup import remove_tree  # noqa: E402

CLIENT = "Review 2 golden tests"


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments, CLIENT)


def structured(result):
    assert not result.get("isError"), result
    return result["structuredContent"]


def message(result):
    return result["content"][0]["text"]


class GoldenScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.env = golden_analysis_support.GoldenFixtureEnvironment.create(data_root=_MODULE_DATA_ROOT, prepared=True)
        except Exception:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)
            raise
        cls.db = cls.env.db
        for reset in (mcp_tasks, mcp_render_queue, mcp_approvals):
            reset.reset_for_tests()
        mcp_connector.set_connector(cls.db, enabled=True, policies={"work": "allow", "create": "allow"})

    @classmethod
    def tearDownClass(cls):
        try:
            cls.env.close()
        finally:
            for reset in (mcp_tasks, mcp_render_queue, mcp_approvals):
                reset.reset_for_tests()
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)

    def start(self, cell_id=101, **settings):
        task = structured(call(
            self.db, "start_task", title="Review 2", family="time_capacity",
            samples=[{"kind": "cell", "id": cell_id}], settings=settings,
        ))
        return task["task_id"]

    def values(self, task_id, **extra):
        return structured(call(self.db, "get_task_values", task_id=task_id, **extra))

    def exact_traces(self, task_id):
        spec = mcp_task_tools.task_spec_and_plot(self.db, task_id)[0]
        result = time_capacity_compute.compute_figure_result(
            self.db, spec, None, x_range=None, max_points_per_cell=3_000_000
        )
        return spec, result["cell_traces"][0]

    # ---- R2-F5

    def test_the_overview_is_decimated_but_the_values_describe_every_row(self):
        task_id = self.start(cycle_start=1, cycle_end=193)
        spec = mcp_task_tools.task_spec_and_plot(self.db, task_id)[0]
        overview = mcp_families.compute_family(self.db, "time_capacity", spec)["cell_traces"][0]
        self.assertTrue(overview["display_sampled"], "this test needs data above the overview budget")
        self.assertLess(len(overview["cycle"]), 71_190)
        _spec, exact = self.exact_traces(task_id)
        self.assertEqual(len(exact["cycle"]), 71_190)
        cycles = np.array(exact["cycle"])
        voltage = np.array([np.nan if v is None else v for v in exact["voltage_v"]])
        for max_points in (None, 800):
            values = self.values(task_id, **({} if max_points is None else {"max_points": max_points}))
            series = values["cells"][0]["series"]
            self.assertEqual(len(series), 193, "no cycle may vanish")
            self.assertNotIn("cycles_without_values", values["cells"][0])
            self.assertFalse(values.get("engine_sampled", False))
            by_cycle = {s["cycle"]: s for s in series}
            for cycle in (1, 11, 150):
                rows = cycles == cycle
                self.assertEqual(by_cycle[cycle]["n_source_points"], int(rows.sum()))
                self.assertAlmostEqual(by_cycle[cycle]["voltage_range"]["min"], float(np.nanmin(voltage[rows])))
                self.assertAlmostEqual(by_cycle[cycle]["voltage_range"]["max"], float(np.nanmax(voltage[rows])))
            self.assertGreater(by_cycle[1]["n_source_points"], 2000)
            self.assertAlmostEqual(by_cycle[11]["voltage_range"]["min"], 2.8, places=2)
            self.assertAlmostEqual(by_cycle[11]["voltage_range"]["max"], 3.65, places=2)
            for entry in series:
                self.assertLessEqual(entry["n_points"], values["max_points"])
        self.assertTrue(self.values(task_id, max_points=800)["downsampled"])

    def test_an_unrecoverable_decimation_is_flagged_not_hidden(self):
        trace = {
            "cell_id": 1, "cell_name": "Cell A", "label": "Cell A", "group_id": None, "group_name": None,
            "cycle": [1] * 10 + [2] * 10, "display_x": list(range(20)), "voltage_v": [3.5] * 20,
            "current_ma": [1.0] * 20, "nominal_capacity_mah": 2.0, "electrode_area_cm2": None,
            "display_sampled": True,
            "display_cycle_spans": {"1": [0.0, 9.0], "2": [10.0, 19.0], "3": [20.0, 29.0]},
        }
        shaped = mcp_time_capacity.shape_values(
            {"cell_traces": [trace], "badges": []}, {"selection": {}}, mcp_families.TimeCapacitySettings(), 2000
        )
        self.assertTrue(shaped["engine_sampled"])
        self.assertTrue(shaped["downsampled"])
        self.assertTrue(all(s["engine_sampled"] and s["downsampled"] for s in shaped["cells"][0]["series"]))
        self.assertEqual(shaped["cells"][0]["cycles_without_values"], [3])
        self.assertIn("decimated sample", shaped["note"])
        self.assertIn("cycles_without_values", shaped["note"])

    # ---- R2-F6

    def test_capacity_span_is_the_capacity_of_the_cycle_not_the_running_total(self):
        task_id = self.start(cycle_start=1, cycle_end=3, x_axis="capacity_mah")
        series = self.values(task_id)["cells"][0]["series"]
        charge = structured(call(
            self.db, "get_cycle_values", samples=[{"kind": "cell", "id": 101}],
            settings={"cycle_end": 3, "quantity": "charge_capacity"},
        ))["samples"][0]["points"]
        discharge = structured(call(
            self.db, "get_cycle_values", samples=[{"kind": "cell", "id": 101}],
            settings={"cycle_end": 3, "quantity": "discharge_capacity"},
        ))["samples"][0]["points"]
        for entry, c, d in zip(series, charge, discharge):
            self.assertNotIn("capacity_reached", entry)
            span = entry["capacity_span"]
            self.assertEqual(span["unit"], "mAh")
            # Charge and discharge both add to the consecutive axis: the span is their sum.
            self.assertAlmostEqual(span["value"], c["value"] + d["value"], delta=0.01 * span["value"])
            self.assertAlmostEqual(span["value"], entry["x_range"]["max"] - entry["x_range"]["min"])
        self.assertLess(series[2]["capacity_span"]["value"], 1.2 * series[0]["capacity_span"]["value"])
        self.assertGreater(series[2]["x_range"]["max"], 2.5 * series[0]["capacity_span"]["value"])

    # ---- R2-F11

    def test_metrics_refuse_settings_they_do_not_use(self):
        samples = [{"kind": "cell", "id": 101}]
        for setting in (
            {"hide_diagnostic_cycles": True}, {"diagnostic_tolerance": 0.4}, {"normalize_by_mass": True},
            {"quantity": "charge_capacity"}, {"x_axis": "fec"}, {"dispersion": "sem"},
        ):
            result = call(self.db, "get_cycle_metrics", samples=samples, settings=setting)
            self.assertTrue(result["isError"], setting)
            self.assertIn(next(iter(setting)), message(result))
        again = call(self.db, "get_cycle_metrics", samples=samples, settings={"hide_diagnostic_cycles": False, "cycle_end": 50})
        self.assertFalse(again["isError"])
        one = call(self.db, "get_cycle_metrics", samples=samples, settings={"exclude_check_cycles_every_n": 1})
        self.assertTrue(one["isError"])
        self.assertIn("skip nothing", message(one))
        two = call(self.db, "get_cycle_metrics", samples=samples, settings={"exclude_check_cycles_every_n": 2})
        self.assertFalse(two["isError"])

    def test_compare_groups_keeps_member_counts_and_notes(self):
        made = {}
        for name, ids in (("R2 A", [101, 102]), ("R2 B", [101, 103])):
            made[name] = structured(call(self.db, "create_replicate_group", name=name, cell_ids=ids))["group_id"]
        result = structured(call(
            self.db, "compare_groups", groups=list(made.values()),
            metrics=["cycles_to_80_pct", "fade_pct_per_100_cycles"], settings={"cycle_end": 220},
        ))
        self.assertEqual([g["n_members"] for g in result["groups"]], [2, 2])
        for entries in result["metrics"].values():
            for entry in entries:
                self.assertEqual(entry["n_members"], 2)
                if entry["n"] < 2:
                    self.assertIn("members have a value", entry["n_note"])
                else:
                    self.assertNotIn("n_note", entry)

    def test_cycles_to_80_definition_is_truthful(self):
        definition = mcp_cycle_metrics.METRICS["cycles_to_80_pct"][1]
        self.assertIn("already below 80 %", definition)
        self.assertNotIn("absent when not reached", definition)


if __name__ == "__main__":
    unittest.main()
