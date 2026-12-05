"""Review 4 of Spec 126: the Time/Capacity answer cache never freezes badges; exports keep more points."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CELLXPLORER_DATA", tempfile.mkdtemp(prefix="cellxplorer-review4-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services import mcp_access, mcp_families, mcp_library_tools, mcp_time_capacity  # noqa: E402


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


class AllotmentTests(unittest.TestCase):
    def test_the_budget_is_shared_only_over_returned_series(self):
        shares = mcp_time_capacity.allocate_points([5000] * mcp_time_capacity.MAX_SERIES, 2000, 40000)
        self.assertEqual(sum(shares), 40000)


if __name__ == "__main__":
    unittest.main()
