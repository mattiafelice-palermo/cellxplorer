import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.services import analysis_engine as engine
from app.services.cycle_sampling import cycle_rows


class TimeSamplingTests(unittest.TestCase):
    def test_expanded_margin_is_shared_across_resident_cells(self):
        budget = engine.time_capacity_display_budget
        self.assertEqual(budget(48000, 28800, 6, detail=True), 48000)
        self.assertEqual(budget(96000, 30000, 184, detail=True), 1956)
        self.assertEqual(budget(48000, 9600, 184, detail=True), 800)

    def test_six_cell_budget_and_turns(self):
        cycles = np.repeat(np.arange(1, 651), 100)
        t = np.arange(len(cycles))
        y = np.tile(np.r_[np.linspace(2.8, 3.65, 75), np.linspace(3.55, 2.85, 25)], 650)
        current = np.tile(np.r_[np.ones(75), -np.ones(25)], 650)
        cfg = dict(view="voltage_current", x_axis="time", display_mode="consecutive", cycles=[])
        self.assertEqual(engine.time_capacity_display_budget(4000, 1200, 6), 2400)
        for limit, width in [(4000, 2400), (8000, 4800), (16000, 9600)]:
            self.assertEqual(engine.time_capacity_display_budget(limit, width, 6), limit)
            take = engine.time_overview_indices(cfg, cycles, t, limit, np.ones_like(t, bool), [y, current])
            self.assertTrue(np.all(np.diff(take) > 0))
            self.assertLessEqual(len(take), limit)
            self.assertEqual((take[0], take[-1]), (0, len(t) - 1))
            self.assertTrue(np.isin(t[t % 100 == 74], take).all())
            self.assertTrue(np.isin(t[t % 100 == 0], take).all())
            self.assertTrue(np.isin(t[t % 100 == 75], take).all())

    def test_balance_repeated_clocks_pulses_and_unequal_cycles(self):
        c = np.repeat([1, 4, 8], [31, 78, 201])
        t = np.arange(len(c)) // 2
        y = np.sin(t)
        amps = np.zeros(len(c))
        amps[[17, 44, 301]] = 10
        take = cycle_rows(c, t, y, amps, 60)
        np.testing.assert_array_equal(take, cycle_rows(c, t, y, amps, 60))
        self.assertTrue(np.isin([16, 17, 18, 43, 44, 45, 300, 301, 302], take).all())
        balance = cycle_rows(c, t, y, None, 12)
        for i in np.unique(c):
            shown = y[balance][c[balance] == i]
            self.assertEqual((shown.min(), shown.max()), (y[c == i].min(), y[c == i].max()))

    def test_ambiguous_data_falls_back_to_general_envelope(self):
        c = np.repeat([1, 2, 3], 40)
        t = np.arange(len(c))
        y = np.cos(t)
        self.assertIsNone(cycle_rows(c, t[::-1], y, None, 10))
        self.assertIsNone(cycle_rows(c, t, y, None, 5))
        self.assertIsNone(cycle_rows(c - 1, t, y, None, 20))
        y[12] = np.nan
        self.assertIsNone(cycle_rows(c, t, y, None, 20))
        cfg = dict(view="voltage_current", x_axis="time", display_mode="consecutive", cycles=[])
        mask = np.isfinite(y)
        np.testing.assert_array_equal(
            engine.time_overview_indices(cfg, c, t, 40, mask, [y, y]),
            engine._downsample_indices(len(t), 40, mask, [y, y]),
        )
