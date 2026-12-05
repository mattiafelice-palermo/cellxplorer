"""Review 6 of Spec 126: the Time/Capacity series cap is reported truthfully and never hidden in a file."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("CELLXPLORER_DATA", tempfile.mkdtemp(prefix="cellxplorer-review6-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services import mcp_families, mcp_library_tools, mcp_task_tools, mcp_time_capacity  # noqa: E402
from app.services.mcp_cycles import ToolInputError  # noqa: E402


def _cell(cell_id: int, cycles: int, rows: int = 10, nominal: float | None = 2.0) -> dict:
    n = cycles * rows
    return {
        "cell_id": cell_id, "cell_name": f"Cell {cell_id}", "label": f"Cell {cell_id}",
        "group_id": None, "group_name": None,
        "cycle": [c for c in range(1, cycles + 1) for _ in range(rows)],
        "display_x": [float(i) for i in range(n)], "voltage_v": [3.5] * n, "current_ma": [1.0] * n,
        "nominal_capacity_mah": nominal, "electrode_area_cm2": None, "display_sampled": False,
        "display_cycle_spans": {str(c): [0.0, 1.0] for c in range(1, cycles + 1)},
    }


def _derivative(cycles: int, order: tuple[str, ...], rows: int = 20) -> dict:
    cycle, phase, dx, dy = [], [], [], []
    for c in range(1, cycles + 1):
        for name in order:
            for i in range(rows):
                cycle.append(c)
                phase.append(name)
                finite = name != "rest"
                dx.append(3.0 + i / rows if finite else None)
                dy.append(float(i) if finite else None)
    trace = _cell(1, 1)
    trace.update(cycle=cycle, phase=phase, derivative_x=dx, derivative_y=dy,
                 display_x=list(range(len(cycle))), voltage_v=[3.5] * len(cycle), current_ma=[1.0] * len(cycle))
    return {"cell_traces": [trace], "badges": []}


def _shape(result: dict, settings, total: int = 200000) -> dict:
    return mcp_time_capacity.shape_values(result, {"selection": {}}, settings, 2000, None, total)


class SeriesCapTests(unittest.TestCase):
    def test_a_capped_answer_says_so_and_how_much_is_left_out(self):
        result = {"cell_traces": [_cell(1, 193), _cell(2, 193), _cell(3, 193)], "badges": []}
        shaped = _shape(result, mcp_families.TimeCapacitySettings())
        self.assertEqual(sum(len(cell["series"]) for cell in shaped["cells"]), 400)
        self.assertTrue(shaped["series_capped"])
        self.assertEqual(shaped["series_omitted"], 3 * 193 - 400)
        self.assertIn("400 of 579", shaped["note"])
        # Cells returned whole keep their own cycle bookkeeping; the cut cell claims none.
        self.assertNotIn("cycles_without_values", shaped["cells"][0])

    def test_exactly_400_returned_series_are_not_reported_as_capped(self):
        settings = mcp_families.TimeCapacitySettings(view="dqdv")
        shaped = _shape(_derivative(200, ("charge", "discharge", "rest")), settings)
        self.assertEqual(sum(len(cell["series"]) for cell in shaped["cells"]), 400)
        self.assertNotIn("series_capped", shaped)
        self.assertNotIn("Only the first", shaped.get("note", ""))

    def test_notes_describe_only_returned_cells(self):
        result = {"cell_traces": [_cell(1, 400), _cell(2, 400, nominal=None)], "badges": []}
        shaped = _shape(result, mcp_families.TimeCapacitySettings(current_left="c_rate"))
        self.assertEqual([cell["cell"]["id"] for cell in shaped["cells"]], [1])
        self.assertNotIn("nominal capacity", shaped.get("note", ""))

    def test_a_returned_cell_without_nominal_capacity_is_still_noted(self):
        result = {"cell_traces": [_cell(1, 5, nominal=None)], "badges": []}
        shaped = _shape(result, mcp_families.TimeCapacitySettings(current_left="c_rate"))
        self.assertIn("c_rate needs a nominal capacity", shaped["note"])


class Review7Tests(unittest.TestCase):
    def test_a_cell_ending_exactly_at_the_cap_keeps_its_empty_cycles(self):
        """R7-F1: a valueless group after the 400th series does not make the cell 'cut'."""
        second = _cell(2, 202)
        for i, cycle in enumerate(second["cycle"]):
            if cycle > 200:
                second["voltage_v"][i] = None
        shaped = _shape({"cell_traces": [_cell(1, 200), second], "badges": []}, mcp_families.TimeCapacitySettings())
        self.assertNotIn("series_capped", shaped)
        self.assertEqual(shaped["cells"][1]["cycles_without_values"], [201, 202])

    def test_continuous_time_advice_names_time_reference(self):
        """R7-F2: in Continuous time the cycle window is ignored, so the advice says how to leave it."""
        continuous = mcp_families.TimeCapacitySettings(time_reference="test_start")
        self.assertIn("time_reference to selected_range", mcp_time_capacity.cap_advice(continuous))
        self.assertNotIn("time_reference", mcp_time_capacity.cap_advice(mcp_families.TimeCapacitySettings()))

    def test_derivative_advice_counts_phases(self):
        """R7-F3: a dQ/dV curve is per sample, cycle and phase."""
        advice = mcp_time_capacity.cap_advice(mcp_families.TimeCapacitySettings(view="dqdv"))
        self.assertIn("cycle and phase", advice)


class ExportCapTests(unittest.TestCase):
    def _export(self, values: dict):
        view = {"family": "time_capacity", "title": "t", "name": "n", "multi": False, "plot_key": "p1"}
        with mock.patch.object(mcp_library_tools.mcp_tasks, "current_plot", return_value=view), \
                mock.patch.object(mcp_task_tools, "_get_task_values", return_value=values), \
                mock.patch.object(mcp_library_tools, "save_export") as save:
            try:
                return mcp_library_tools._export_values(None, mcp_library_tools.ExportValuesInput(task_id="t_x"))
            finally:
                self.saved = save.called

    def test_a_capped_export_is_refused_before_any_file_is_written(self):
        values = {"series_capped": True, "series_omitted": 179, "cells": [], "revision": 1, "plot_key": "p1",
                  "series_cap_advice": mcp_time_capacity.cap_advice(mcp_families.TimeCapacitySettings())}
        with self.assertRaises(ToolInputError) as caught:
            self._export(values)
        self.assertIn("179", str(caught.exception))
        self.assertIn("cycle_start", str(caught.exception))
        self.assertFalse(self.saved)

    def test_markers_carry_empty_values_and_cycles_without_values(self):
        values = {
            "cells": [{"series": [], "cycles_without_values": [3]}],
            "note": "Curves are downsampled. Some values are empty: c_rate needs a nominal capacity.",
        }
        markers = mcp_library_tools._reduction_markers(values)
        self.assertTrue(markers["cycles_without_values"])
        self.assertIn("c_rate needs a nominal capacity", markers["note"])


if __name__ == "__main__":
    unittest.main()
