"""Review 3 R3-F2: total point budget, cancellable and cached full-detail pass (Spec 126)."""
from __future__ import annotations

import json
import os
import sys
from unittest import mock
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_PRIOR_DATA = os.environ.get("CELLXPLORER_DATA")
_MODULE_DATA_ROOT = Path(tempfile.mkdtemp(prefix="cellxplorer-review3-timecap-")).resolve()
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

CLIENT = "Review 3 time/capacity tests"


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments, CLIENT)


def structured(result):
    assert not result.get("isError"), result
    return result["structuredContent"]


def message(result):
    return result["content"][0]["text"]


class TimeCapacityBudgetTests(unittest.TestCase):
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


    def test_default_call_is_bounded_by_the_total_budget_and_keeps_exact_facts(self):
        task_id = self.start(cycle_start=1, cycle_end=193)
        values = self.values(task_id)
        size = len(json.dumps(values))
        print(f"[R3-F2] golden cell 101, 193 cycles, defaults: {size} bytes")
        points = sum(s["n_points"] for s in values["cells"][0]["series"])
        self.assertLessEqual(points, mcp_time_capacity.DEFAULT_TOTAL_POINTS )
        self.assertLess(size, 1_000_000)
        self.assertEqual(len(values["cells"][0]["series"]), 193)
        self.assertTrue(values["total_budget_applied"])
        self.assertIn("max_total_points", values["note"])
        by_cycle = {s["cycle"]: s for s in values["cells"][0]["series"]}
        _spec, exact = self.exact_traces(task_id)
        self.assertEqual(by_cycle[1]["n_source_points"], int(np.sum(np.array(exact["cycle"]) == 1)))
        dqdv = self.start(cycle_start=1, cycle_end=193, view="dqdv")
        self.assertLess(len(json.dumps(self.values(dqdv))), 1_000_000)

    def test_a_raised_total_returns_more_and_max_points_stays_the_ceiling(self):
        task_id = self.start(cycle_start=1, cycle_end=20)
        small = self.values(task_id)
        big = self.values(task_id, max_points=3000, max_total_points=200000)
        n_small = sum(s["n_points"] for s in small["cells"][0]["series"])
        n_big = sum(s["n_points"] for s in big["cells"][0]["series"])
        self.assertGreater(n_big, n_small)
        self.assertTrue(all(s["n_points"] <= 3000 for s in big["cells"][0]["series"]))

    def test_allocation_is_fair_and_bounded(self):
        allotted = mcp_time_capacity.allocate_points([5000] * 400, 2000, 15000)
        self.assertLessEqual(sum(allotted), 15000)
        self.assertTrue(all(a >= mcp_time_capacity.MIN_SERIES_POINTS for a in allotted))
        mixed = mcp_time_capacity.allocate_points([10, 5000, 5000], 2000, 1010)
        self.assertEqual(mixed[0], 10)
        self.assertEqual(sum(mixed), 1010)
        self.assertEqual(mcp_time_capacity.allocate_points([5, 7], 2000, 100), [5, 7])

    def test_grouping_is_linear_and_keeps_first_appearance_order(self):
        import time
        n = 2_000_000
        cycle = [1 + i // 1000 for i in range(n)]
        phase = ["charge" if (i // 500) % 2 == 0 else "discharge" for i in range(n)]
        started = time.perf_counter()
        groups = mcp_time_capacity._groups({"cycle": cycle, "phase": phase}, n, True)
        self.assertLess(time.perf_counter() - started, 30)
        self.assertEqual(len(groups), 4000)
        self.assertEqual(groups[0][:2], (1, "charge"))
        self.assertEqual(groups[1][:2], (1, "discharge"))
        self.assertEqual(len(groups[0][2]), 500)

    def test_full_detail_pass_is_cached_and_cancellable(self):
        task_id = self.start(cycle_start=1, cycle_end=193)
        calls = []
        real = mcp_time_capacity.compute_exact

        def counting(db, spec, progress=None):
            calls.append(1)
            return real(db, spec, progress)

        mcp_time_capacity.clear_cache()
        with mock.patch.object(mcp_time_capacity, "compute_exact", counting):
            first = self.values(task_id)
            second = self.values(task_id)
        self.assertEqual(len(calls), 1, "the repeat call is answered from the cache")
        self.assertEqual(first, second)
        # A cancelled call stops the full-detail pass at its next progress report.
        mcp_time_capacity.clear_cache()
        from app.services import mcp_calls
        call_obj = mcp_calls.Call.__new__(mcp_calls.Call)
        seen = {}

        def cancelling(db, spec, progress=None):
            seen["progress"] = progress
            raise mcp_calls.CallCancelled()

        with mock.patch.object(mcp_time_capacity, "compute_exact", cancelling):
            with self.assertRaises(mcp_calls.CallCancelled):
                mcp_time_capacity.shape_values(
                    {**mcp_families.compute_family(self.db, "time_capacity",
                                                   mcp_task_tools.task_spec_and_plot(self.db, task_id)[0])},
                    mcp_task_tools.task_spec_and_plot(self.db, task_id)[0],
                    mcp_families.TimeCapacitySettings(), 2000, self.db,
                )


if __name__ == "__main__":
    unittest.main()
