"""MCP family values against the app's compute routes on the golden corpus (Specs 126.8 and 126.9).

For each of Steps, DCIR, chargeability and rate capability, the committed golden spec is saved as an
analysis plot, a task is started from it (``start_task_from_analysis``, as the assistant does), and
``get_task_values`` must report the numbers the route computes for the golden spec.
"""
from __future__ import annotations

import copy
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_PRIOR_DATA = os.environ.get("CELLXPLORER_DATA")
_MODULE_DATA_ROOT = Path(tempfile.mkdtemp(prefix="cellxplorer-golden-mcp-")).resolve()
os.environ["CELLXPLORER_DATA"] = str(_MODULE_DATA_ROOT)
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

import golden_analysis_support  # noqa: E402
from app import config  # noqa: E402
from app.models import Analysis  # noqa: E402
from app.routers import analyses as analyses_router  # noqa: E402
from app.services import (  # noqa: E402
    analysis_engine,
    family_compute,
    mcp_approvals,
    mcp_connector,
    mcp_families,
    mcp_render_queue,
    mcp_task_tools,
    mcp_tasks,
    mcp_tools,
    time_capacity_compute,
)
from app.services.filesystem_cleanup import TemporaryDirectory, remove_tree  # noqa: E402

TOLERANCE = 1e-9


def structured(result: dict) -> dict:
    assert not result.get("isError"), result
    return result["structuredContent"]


def close(a, b) -> bool:
    return math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE)


class GoldenFamilyParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = golden_analysis_support.fixture_root()
        try:
            cls.env = golden_analysis_support.GoldenFixtureEnvironment.create(data_root=_MODULE_DATA_ROOT, prepared=True)
        except Exception:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)
            raise
        cls.db = cls.env.db
        cls.manifest_cases = {c["id"]: c for c in cls.env.manifest["cases"]}

    @classmethod
    def tearDownClass(cls):
        try:
            cls.env.close()
        finally:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = mock.patch.object(config, "APP_DATA_DIR", Path(temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        for reset in (mcp_tasks, mcp_render_queue, mcp_approvals):
            reset.reset_for_tests()
            self.addCleanup(reset.reset_for_tests)
        mcp_connector.set_connector(self.db, enabled=True, policies={"work": "allow", "create": "allow"})

    def route_result_and_values(self, family: str):
        """The route's result for the golden spec, and the MCP values for a task started from it."""
        case = self.manifest_cases[f"{family}_baseline"]
        spec = golden_analysis_support.load_case_spec(self.root, case)
        route = family_compute.compute_family_result(self.db, family, copy.deepcopy(spec), None, background=False)
        # The same result the case's own dispatcher (the engine) gives, uncached.
        direct = json.loads(json.dumps(golden_analysis_support.dispatch_case(self.db, case, copy.deepcopy(spec))))
        # Only the cache layer's signature, status and the computation time may differ.
        volatile = {"data_signature", "computed_at", "cache_status"}
        self.assertEqual(
            {k: v for k, v in json.loads(json.dumps(route)).items() if k not in volatile},
            {k: v for k, v in direct.items() if k not in volatile},
        )
        plot = mcp_task_tools.build_plot(self.db, spec, "Golden", f"golden-{family}", family)
        saved = Analysis(title=f"Golden {family}", spec={**copy.deepcopy(spec), "saved_plots": [plot]})
        self.db.add(saved)
        self.db.commit()
        self.addCleanup(lambda: (self.db.delete(saved), self.db.commit()))
        started = structured(
            mcp_tools.call_tool(
                self.db, "start_task_from_analysis", {"analysis_id": saved.id, "plot_id": plot["id"]}
            )
        )
        values = structured(mcp_tools.call_tool(self.db, "get_task_values", {"task_id": started["task_id"]}))
        return route, values, started

    def test_steps_values_equal_the_route(self):
        route, values, started = self.route_result_and_values("steps")
        self.assertEqual(started["plots"][0]["family"], "steps")
        expected = [s for s in route["cell_series"] if s["n_blocks"] > 0]
        self.assertTrue(expected, "the golden Steps result is empty")
        self.assertEqual(len(values["lines"]), len(expected))
        for item, line in zip(expected, values["lines"]):
            want = [v for v in item["quantities"]["charge_time_h"] if v is not None and math.isfinite(v)]
            self.assertTrue(want)
            self.assertEqual(line["n_values"], len(want))
            self.assertEqual(line["cell"]["id"], item["cell_id"])
            self.assertEqual(line["segment"], item["segment_name"])
            got = [p["value"] for p in line["points"]]
            self.assertEqual(len(got), min(len(want), mcp_families.MAX_VALUES))
            self.assertTrue(all(close(a, b) for a, b in zip(got, want)))
            self.assertEqual([p["x"] for p in line["points"]], [
                o for o, v in zip(item["x_occurrence"], item["quantities"]["charge_time_h"])
                if v is not None and math.isfinite(v)
            ][: len(got)])

    def test_dcir_values_equal_the_route(self):
        route, values, _started = self.route_result_and_values("dcir")
        expected = [s for s in route["cell_series"] if s["n_measurements"] > 0]
        self.assertTrue(expected, "the golden DCIR result is empty")
        self.assertEqual(len(values["lines"]), len(expected))
        self.assertEqual(values["quantity"]["unit"], "mΩ")
        for item, line in zip(expected, values["lines"]):
            want = [(c, v) for c, v in zip(item["x_cycle"], item["quantities"]["dcir_mohm"])
                    if v is not None and math.isfinite(v)]
            self.assertTrue(want)
            self.assertEqual(line["segment"], item["segment_name"])
            self.assertEqual(line["n_values"], len(want))
            self.assertEqual(len(line["points"]), len(want))
            for point, (cycle, value) in zip(line["points"], want):
                self.assertTrue(close(point["value"], value))
                self.assertEqual(point["x"], cycle)  # the golden view's x axis is the cycle

    def test_chargeability_values_equal_the_route(self):
        route, values, _started = self.route_result_and_values("chargeability")
        matches = [m for m in route["matches"] if any(v is not None for v in m["y"]["c_rate"])]
        self.assertTrue(matches, "the golden chargeability result is empty")
        self.assertEqual(len(values["curves"]), len(matches))
        for match, curve in zip(matches, values["curves"]):
            want = [(x, y) for x, y in zip(match["x"]["soc_pct"], match["y"]["c_rate"])
                    if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)]
            self.assertEqual(curve["n_values"], len(want))
            self.assertEqual(len(curve["points"]), min(len(want), mcp_families.MAX_VALUES))
            for point, (x, y) in zip(curve["points"], want):
                self.assertTrue(close(point["x"], x) and close(point["y"], y))
            self.assertEqual(curve["cycle"], match.get("cycle"))
            self.assertEqual(curve["cell"]["id"], match["cell_id"])

    def test_rate_capability_values_equal_the_route(self):
        route, values, _started = self.route_result_and_values("rate_capability")
        expected = [b for b in route["blocks"] if b["points"]]
        self.assertTrue(expected, "the golden rate-capability result is empty")
        self.assertEqual(len(values["blocks"]), len(expected))
        for block, shaped in zip(expected, values["blocks"]):
            self.assertEqual(shaped["direction"], block["family"])
            self.assertEqual(shaped["n_values"], len(block["points"]))
            for point, want in zip(shaped["points"], block["points"]):
                self.assertEqual(point["cycle"], want["cycle"])
                self.assertTrue(close(point["rate_c"], want["rate_c"]))
                self.assertTrue(close(point["capacity_mah"], want["capacity_mah"]))
        comparison = route.get("comparison") or {}
        self.assertEqual(values["comparison"]["available"], comparison.get("available"))
        self.assertEqual(values["comparison"]["common_rates_c"], comparison.get("common_rates_c"))

    # ------------------------------------------------------------- Time/Capacity (Spec 126.9)

    def time_capacity_case(self, case_id: str):
        """``(task, values, route, expected)`` for a golden Time/Capacity case started from its saved plot."""
        case = self.manifest_cases[case_id]
        spec = golden_analysis_support.load_case_spec(self.root, case)
        plot = mcp_task_tools.build_plot(self.db, spec, "Golden", f"golden-{case_id}", "time_capacity")
        saved = Analysis(title=f"Golden {case_id}", spec={**copy.deepcopy(spec), "saved_plots": [plot]})
        self.db.add(saved)
        self.db.commit()
        self.addCleanup(lambda: (self.db.delete(saved), self.db.commit()))
        started = structured(
            mcp_tools.call_tool(
                self.db, "start_task_from_analysis", {"analysis_id": saved.id, "plot_id": plot["id"]}
            )
        )
        self.assertEqual(started["plots"][0]["family"], "time_capacity")
        values = structured(
            mcp_tools.call_tool(self.db, "get_task_values", {"task_id": started["task_id"], "max_points": 10000})
        )
        # The card's overview request for the task's own spec.
        task_spec, _plot, _task = mcp_task_tools.task_spec_and_plot(self.db, started["task_id"])
        scientific = time_capacity_compute.scientific_spec(task_spec)
        route = json.loads(
            analyses_router.compute_time_capacity_analysis(
                saved.id,
                analyses_router.ComputeRequest(
                    spec=scientific, viewport_width=1200, precision="standard", compact=True
                ),
                self.db,
            ).body
        )
        # The same overview the engine gives the golden spec itself.
        direct = json.loads(
            json.dumps(
                analysis_engine.compute_time_capacity(
                    self.db, copy.deepcopy(spec), None, viewport_width=1200, precision="standard", compact=True
                )
            )
        )
        expected = golden_analysis_support.load_case_expected(self.root, case)
        return started, values, route, direct, expected

    def assert_series_equal_golden(self, values, route, direct, expected, columns):
        """``columns`` maps a series key to ``(result trace column, tolerance)``."""
        self.assertEqual(values["data_signature"], route["data_signature"])
        want_trace, got_trace, golden_trace = route["cell_traces"][0], direct["cell_traces"][0], expected["cell_traces"][0]
        # The MCP spec computes exactly what the golden spec computes.
        for name in ("cycle", "display_x", "voltage_v", "current_ma", "derivative_x", "derivative_y", "phase"):
            self.assertEqual(want_trace[name], got_trace[name], name)
        self.assertEqual(len(values["cells"]), 1)
        cell = values["cells"][0]
        self.assertEqual(cell["cell"]["id"], golden_trace["cell_id"])
        by_cycle: dict = {}
        for index, cycle in enumerate(golden_trace["cycle"]):
            key = (cycle, golden_trace["phase"][index] if "phase" in columns else None)
            by_cycle.setdefault(key, []).append(index)
        checked = 0
        for series in cell["series"]:
            rows = by_cycle[(series["cycle"], series.get("phase"))]
            for key, (column, tolerance) in columns.items():
                if key == "phase":
                    continue
                if key in ("x", "y") and column.startswith("derivative"):
                    pairs = [
                        (golden_trace["derivative_x"][i], golden_trace["derivative_y"][i]) for i in rows
                        if golden_trace["derivative_x"][i] is not None and golden_trace["derivative_y"][i] is not None
                    ]
                    want = [p[0 if key == "x" else 1] for p in pairs]
                else:
                    want = [golden_trace[column][i] for i in rows]
                got = series[key]
                self.assertEqual(len(got), len(want), (series["cycle"], key))
                for a, b in zip(got, want):
                    if b is None:
                        self.assertIsNone(a)
                    else:
                        self.assertTrue(math.isclose(a, b, rel_tol=tolerance, abs_tol=tolerance), (key, a, b))
                checked += len(got)
            self.assertFalse(series["downsampled"])
        self.assertGreater(checked, 100, "the golden Time/Capacity result is empty")

    def test_time_capacity_voltage_current_values_equal_the_route_and_the_golden_result(self):
        started, values, route, direct, expected = self.time_capacity_case("time_capacity_baseline")
        settings = started["plots"][0]["settings"]
        self.assertEqual((settings["view"], settings["x_axis"], settings["electrode_area_cm2"]), ("voltage_current", "time", 1.96))
        self.assertEqual(settings["max_points_per_cell"], 500000)
        self.assertEqual(values["view"], "voltage_current")
        # The overview is rounded for the screen (display_x 6 decimals, voltage and current 5).
        self.assert_series_equal_golden(
            values, route, direct, expected,
            {"x": ("display_x", 2e-6), "voltage_v": ("voltage_v", 2e-5), "current": ("current_ma", 2e-5)},
        )
        self.assertEqual([s["cycle"] for s in values["cells"][0]["series"]], [1, 2, 3])
        self.assertTrue(all(s["duration"]["unit"] == "min" for s in values["cells"][0]["series"]))

    def test_time_capacity_derivative_values_equal_the_route_and_the_golden_result(self):
        started, values, route, direct, expected = self.time_capacity_case("time_capacity_derivative")
        self.assertEqual(started["plots"][0]["settings"]["view"], "dqdv")
        self.assertEqual(values["y"], {"label": "dQ/dV", "unit": "mAh/V"})
        self.assertEqual(values["smoothing_window"], 7)
        self.assert_series_equal_golden(
            values, route, direct, expected,
            {"x": ("derivative_x", 2e-7), "y": ("derivative_y", 2e-7), "phase": ("phase", 0)},
        )
        phases = {(s["cycle"], s["phase"]) for s in values["cells"][0]["series"]}
        self.assertTrue({"charge", "discharge"} <= {p for _c, p in phases})
        self.assertTrue(any(s["y_range"] for s in values["cells"][0]["series"]))


if __name__ == "__main__":
    unittest.main()
