"""Spec 134 Part D: the synthetic Neware writer makes sources the production parser reads correctly.

Tests that need "some valid Neware source" use ``tests/synthetic_neware.py``.
This module is the parity check that justifies it: the parsed rows, per-cycle
values and header facts are the ones the plan describes, and the parsed frame
has the same columns and types as a real golden recording.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic_neware as sn  # noqa: E402
from app.services import calc, parsing  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources" / "chargeability_source.ndax"


class SyntheticNewareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.plan = sn.Plan(efficiency=(0.98, 0.97, 0.96))
        cls.path = sn.write_ndax(Path(cls.temp.name) / "cell.ndax", cls.plan)
        cls.frame = parsing.parse_timeseries(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_the_file_is_small(self):
        self.assertLess(self.path.stat().st_size, 4096)

    def test_parsed_rows_follow_the_plan(self):
        frame = self.frame
        per_cycle = 3 * self.plan.points
        self.assertEqual(len(frame), self.plan.cycles * per_cycle)
        self.assertEqual(frame["record_index"].tolist(), list(range(1, len(frame) + 1)))
        self.assertEqual(sorted(frame["cycle"].unique()), [1, 2, 3])
        self.assertEqual(frame["status"].iloc[:per_cycle].tolist(),
                         ["Rest"] * 6 + ["CC_Chg"] * 6 + ["CC_DChg"] * 6)
        charge = frame[frame["status"] == "CC_Chg"]
        self.assertAlmostEqual(charge["voltage_v"].min(), self.plan.rest_v)
        self.assertAlmostEqual(charge["voltage_v"].max(), self.plan.top_v)
        self.assertAlmostEqual(charge["current_ma"].iloc[0], self.plan.current_ma)
        self.assertEqual(frame["time_s"].iloc[: self.plan.points].tolist(),
                         [point * self.plan.step_seconds for point in range(self.plan.points)])
        self.assertEqual(frame["timestamp"].iloc[0], self.plan.start)

    def test_per_cycle_capacities_and_efficiency_are_the_planned_ones(self):
        cycles = calc.per_cycle(self.frame)
        self.assertEqual(cycles["cycle"].tolist(), [1, 2, 3])
        for position in range(3):
            row = cycles.iloc[position]
            self.assertAlmostEqual(row["charge_capacity_mah"], self.plan.charge_mah(position), places=5)
            self.assertAlmostEqual(row["discharge_capacity_mah"], self.plan.discharge_mah(position), places=5)
            self.assertAlmostEqual(row["coulombic_efficiency_pct"], self.plan.efficiency[position] * 100, places=3)
            self.assertAlmostEqual(row["charge_time_h"], 5 / 60, places=6)

    def test_header_facts(self):
        header = parsing.read_header_metadata(self.path)
        self.assertEqual(header["remarks"], "synthetic")
        self.assertEqual(header["active_mass_mg"], 10.0)
        self.assertEqual(header["start_time"], "2026-01-01 08:00:00")
        self.assertEqual(header["channel"], "1-1")

    def test_same_columns_and_types_as_a_golden_recording(self):
        golden = parsing.parse_timeseries(GOLDEN)
        self.assertEqual(list(golden.columns), list(self.frame.columns))
        self.assertEqual(dict(golden.dtypes), dict(self.frame.dtypes))
        self.assertEqual(sorted(parsing.read_header_metadata(GOLDEN)), sorted(parsing.read_header_metadata(self.path)))

    def test_padded_slots_and_explicit_rows(self):
        rows = sn.records(sn.Plan(cycles=1, points=3))
        path = sn.write_ndax(Path(self.temp.name) / "short.ndax", rows=rows[:5],
                             slots=sn.RECORDS_PER_PAGE * 2)
        frame = parsing.parse_timeseries(path)
        self.assertEqual(len(frame), 5)
        self.assertEqual(frame["record_index"].tolist(), [1, 2, 3, 4, 5])


if __name__ == "__main__":
    unittest.main()
