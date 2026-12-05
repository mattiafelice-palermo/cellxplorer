"""Review 4 of Spec 126: the Time/Capacity answer cache never freezes badges; exports keep more points."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CELLXPLORER_DATA", tempfile.mkdtemp(prefix="cellxplorer-review4-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from unittest import mock  # noqa: E402

from app.services import mcp_access, mcp_families, mcp_library_tools, mcp_task_tools, mcp_time_capacity  # noqa: E402


def _result(badges: list[dict]) -> dict:
    trace = {
        "cell_id": 1, "cell_name": "SecretCell", "label": "SecretCell", "group_id": None, "group_name": None,
        "cycle": [1] * 10, "display_x": list(range(10)), "voltage_v": [3.5] * 10, "current_ma": [1.0] * 10,
        "nominal_capacity_mah": 2.0, "electrode_area_cm2": None, "display_sampled": False,
        "display_cycle_spans": {"1": [0.0, 9.0]},
    }
    return {"cell_traces": [trace], "badges": badges, "data_signature": "sig-review4"}


OFFLINE = {"kind": "source_offline", "cell_id": None, "cell_name": "SecretCell", "file": "SecretCell_run2.ndax",
           "detail": "SecretCell_run2.ndax is offline"}


class CachedBadgesTests(unittest.TestCase):
    def setUp(self):
        mcp_time_capacity.clear_cache()
        self.addCleanup(mcp_time_capacity.clear_cache)
        self.settings = mcp_families.TimeCapacitySettings()

    def shape(self, badges):
        return mcp_time_capacity.shape_values(_result(badges), {"selection": {}}, self.settings, 2000, db=object())

    def test_turning_on_hidden_names_between_two_identical_calls_hides_the_file(self):
        shown = self.shape([OFFLINE])
        self.assertEqual(shown["badges"][0].get("file"), "SecretCell_run2.ndax")
        hidden = mcp_access.Access(hide_names=True, mapping={"SecretCell": "Cell 1"})
        with mcp_access.use(hidden):
            again = hidden.scrub(self.shape([OFFLINE]))
        self.assertNotIn("SecretCell", repr(again["badges"]))

    def test_badges_follow_the_current_result_not_the_cached_one(self):
        self.assertTrue(self.shape([OFFLINE])["badges"])
        self.assertEqual(self.shape([])["badges"], [])

    def test_an_export_sized_answer_is_not_kept(self):
        """R5-F2: only answer-sized results stay in memory."""
        big = mcp_time_capacity.MAX_TOTAL_POINTS
        mcp_time_capacity.shape_values(_result([]), {"selection": {}}, self.settings, 2000, db=object(), max_total_points=big)
        self.assertEqual(len(mcp_time_capacity._shaped_cache), 0)
        self.shape([])
        self.assertEqual(len(mcp_time_capacity._shaped_cache), 1)


class ExportBudgetTests(unittest.TestCase):
    def test_an_export_keeps_far_more_points_than_an_answer(self):
        field = mcp_library_tools.ExportValuesInput.model_fields["max_total_points"]
        self.assertIsNone(field.default)
        self.assertIn(str(mcp_time_capacity.MAX_TOTAL_POINTS), field.description)

    def test_the_marker_names_the_total_budget(self):
        markers = mcp_library_tools._reduction_markers(
            {"downsampled": True, "total_budget_applied": True, "max_total_points": 15000}
        )
        self.assertTrue(markers["total_budget_applied"])
        self.assertIn("15000 points over all curves", markers["note"])


class ExportPassesItsBudgetTests(unittest.TestCase):
    def test_export_values_asks_for_the_export_budget(self):
        seen = {}

        def fake_values(_db, args):
            seen["total"] = args.max_total_points
            raise RuntimeError("stop here")

        view = {"family": "time_capacity", "title": "t", "name": "n", "multi": False, "plot_key": "p1"}
        with mock.patch.object(mcp_library_tools.mcp_tasks, "current_plot", return_value=view),                 mock.patch.object(mcp_task_tools, "_get_task_values", side_effect=fake_values):
            with self.assertRaises(RuntimeError):
                mcp_library_tools._export_values(None, mcp_library_tools.ExportValuesInput(task_id="t_x"))
        self.assertEqual(seen["total"], mcp_time_capacity.MAX_TOTAL_POINTS)


def _derivative_result(cycles: int, rows_per_phase: int = 50) -> dict:
    cycle, phase, dx, dy = [], [], [], []
    for c in range(1, cycles + 1):
        for name in ("charge", "rest", "discharge"):
            for i in range(rows_per_phase):
                cycle.append(c)
                phase.append(name)
                finite = name != "rest"  # a rest phase has no derivative
                dx.append(3.0 + i / rows_per_phase if finite else None)
                dy.append(float(i) if finite else None)
    trace = {
        "cell_id": 1, "cell_name": "Cell A", "label": "Cell A", "group_id": None, "group_name": None,
        "cycle": cycle, "phase": phase, "derivative_x": dx, "derivative_y": dy,
        "display_x": list(range(len(cycle))), "voltage_v": [3.5] * len(cycle), "current_ma": [1.0] * len(cycle),
        "nominal_capacity_mah": 2.0, "electrode_area_cm2": None, "display_sampled": False,
    }
    return {"cell_traces": [trace], "badges": []}


class DerivativeBudgetTests(unittest.TestCase):
    """R5-F1: rest phases must not push later dQ/dV series onto the 4-point floor."""

    def test_every_returned_series_gets_its_share(self):
        settings = mcp_families.TimeCapacitySettings(view="dqdv")
        shaped = mcp_time_capacity.shape_values(_derivative_result(200), {"selection": {}}, settings, 2000, None, 200000)
        series = [s for cell in shaped["cells"] for s in cell["series"]]
        self.assertEqual(len(series), 400)  # charge and discharge of 200 cycles; rests return nothing
        self.assertTrue(all(s["n_points"] == 50 for s in series), {s["n_points"] for s in series})
        self.assertNotIn("total_budget_applied", shaped)

    def test_a_tight_budget_is_shared_evenly_over_returned_series(self):
        settings = mcp_families.TimeCapacitySettings(view="dqdv")
        shaped = mcp_time_capacity.shape_values(_derivative_result(200), {"selection": {}}, settings, 2000, None, 8000)
        counts = {s["n_points"] for cell in shaped["cells"] for s in cell["series"]}
        self.assertEqual(counts, {20})
        self.assertTrue(shaped["total_budget_applied"])


class AllotmentTests(unittest.TestCase):
    def test_the_budget_is_shared_only_over_returned_series(self):
        shares = mcp_time_capacity.allocate_points([5000] * mcp_time_capacity.MAX_SERIES, 2000, 40000)
        self.assertEqual(sum(shares), 40000)


if __name__ == "__main__":
    unittest.main()
