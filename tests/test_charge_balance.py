"""Charge balance is anchored to the first recorded sample of each Cell."""
import os
import sys
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
from app.services import charge_balance, portable_analysis, time_capacity_shades


class ChargeBalanceTests(unittest.TestCase):
    def test_half_cycle_recovers_after_observed_reversal_and_keeps_unknown_intervals(self):
        frame = pd.DataFrame({
            "segment": [0] * 7, "step": [1, 1, 2, 3, 3, 4, 4],
            "current_ma": [1, 1, np.nan, 1, 1, -1, -1],
            "status": ["Chg", "Chg", "Unverified", "Chg", "Chg", "DChg", "DChg"],
            "charge_capacity_mah": [0, 3, np.nan, 0, 2, 0, 0],
            "discharge_capacity_mah": [0, 0, np.nan, 0, 0, 0, 1],
        })
        result = charge_balance.trajectory(frame, include_half_cycle=True)
        np.testing.assert_allclose(result.half_cycle_mah, [0, 3, np.nan, np.nan, np.nan, 0, 1], equal_nan=True)
        columns = {"half_cycle_mah": "half_cycle_mah"}
        self.assertEqual(time_capacity_shades.transition_rows(result, columns, 6).tolist(), [2, 5])
        self.assertEqual(time_capacity_shades.unknown_intervals(result, columns, np.array([0, 1, 5, 6])),
                         {"half_cycle_mah": [2]})

    def test_step_spans_standby_rest_partial_and_continued_sources(self):
        raw = pd.DataFrame({
            "segment": [0] * 7 + [1] * 3,
            "record_index": [1, 2, 3, 4, 5, 6, 7, 1, 2, 3],
            "step": [1, 1, 1, 2, 2, 3, 3, 1, 1, 2],
            "status": ["Chg", "Standby", "Chg", "CV_Chg", "CV_Chg", "Rest", "Rest", "DChg", "DChg", "OCV"],
            "maccor_standby_phase": [None, "charge"] + [None] * 8,
            "current_ma": [5, 0, 5, 4, 1, 0, 0, -5, -5, 0],
            "charge_capacity_mah": [70, 73, 80, 0, 2, 0, 0, 0, 0, 0],
            "discharge_capacity_mah": [0] * 7 + [1, 21, 0],
            "cycle": [1] * 7 + [0] * 3,
        })
        result = charge_balance.trajectory(raw)
        self.assertEqual(result.charge_balance_mah.tolist(), [0, 3, 10, 10, 12, 12, 12, 12, -8, -8])
        self.assertEqual(result.charge_throughput_mah.iloc[-1], 32)
        halves = charge_balance.trajectory(raw, include_half_cycle=True).half_cycle_mah
        np.testing.assert_allclose(halves, [0, 3, 10, 10, 12, np.nan, np.nan, 0, 20, np.nan], equal_nan=True)
        raw.loc[1, "capacity_verified"] = False
        interrupted = charge_balance.trajectory(raw, include_half_cycle=True)
        self.assertTrue(interrupted.charge_throughput_mah.iloc[-2:].isna().all())
        self.assertEqual(interrupted.half_cycle_mah.iloc[-2], 20)
        raw.loc[7, "capacity_verified"] = False
        self.assertTrue(charge_balance.trajectory(raw).charge_balance_mah.iloc[7:].isna().all())

    def test_omitted_mb_intervals_and_unverified_phase_stop_the_prefix(self):
        raw = pd.DataFrame({
            "segment": [0] * 4, "record_index": [1, 2, 10, 11], "step": [1, 1, 2, 2],
            "biologic_mb_time_s": [0, 1, 9, 10], "status": ["Chg"] * 4,
            "charge_capacity_mah": [0, 2, 0, 3],
        })
        self.assertEqual(charge_balance.trajectory(raw).charge_balance_mah.iloc[:2].tolist(), [0, 2])
        self.assertTrue(charge_balance.trajectory(raw).charge_balance_mah.iloc[2:].isna().all())
        raw.loc[0, "status"] = "Unverified"
        self.assertTrue(charge_balance.trajectory(raw).charge_balance_mah.isna().all())

    def test_mb_operation_change_carries_only_a_measured_consistent_increment(self):
        """Spec 123 D1: charge -> rest -> discharge, with the discharge tail recorded on the rest row."""
        raw = pd.DataFrame({
            "segment": [0] * 6, "record_index": range(1, 7), "step": [1, 1, 2, 2, 3, 3],
            "biologic_mb_time_s": [0, 10, 20, 30, 40, 50],
            "status": ["CC_Chg", "CC_Chg", "Rest", "Rest", "CC_DChg", "CC_DChg"],
            "current_ma": [1, 1, 0, 0, -1, -1],
            "charge_capacity_mah": [0, 2, 0, 0, 0, 0], "discharge_capacity_mah": [0, 0, 0, 0, 0, 1],
            "biologic_mb_boundary_dq_mah": [np.nan, np.nan, 0.25, np.nan, -0.5, np.nan],
        })
        result = charge_balance.trajectory(raw, include_half_cycle=True)
        self.assertEqual(result.charge_balance_mah.tolist(), [0, 2, 2.25, 2.25, 1.75, 0.75])
        self.assertEqual(result.charge_throughput_mah.tolist(), [0, 2, 2.25, 2.25, 2.75, 3.75])
        # The charge tail on the rest row is not part of any later half-cycle.
        np.testing.assert_allclose(result.half_cycle_mah, [0, 2, np.nan, np.nan, 0.5, 1.5], equal_nan=True)

        # A sign that contradicts both neighbouring operations is not a measurement of this change.
        contradicted = raw.assign(biologic_mb_boundary_dq_mah=[np.nan, np.nan, 0.25, np.nan, 0.5, np.nan])
        balance = charge_balance.trajectory(contradicted).charge_balance_mah
        self.assertEqual(balance.iloc[:4].tolist(), [0, 2, 2.25, 2.25])
        self.assertTrue(balance.iloc[4:].isna().all())
        # Without the column (older caches, other formats) the change still ends the balance.
        unmeasured = charge_balance.trajectory(raw.drop(columns="biologic_mb_boundary_dq_mah")).charge_balance_mah
        self.assertTrue(unmeasured.iloc[2:].isna().all())

    def test_mb_change_within_one_polarity_rest_changes_and_rejected_rows(self):
        """Review 1, F8: CC -> CV charge, rest -> rest, and a carried row that is otherwise invalid."""
        def frame(status, current, charge, dq, **extra):
            n = len(status)
            return pd.DataFrame({
                "segment": [0] * n, "record_index": range(1, n + 1), "step": [1, 1, 2, 2][:n],
                "biologic_mb_time_s": [0, 10, 20, 30][:n], "status": status, "current_ma": current,
                "charge_capacity_mah": charge, "discharge_capacity_mah": [0.] * n,
                "biologic_mb_boundary_dq_mah": dq, **extra,
            })

        # A charge continuing in a new operation carries its increment into the same half-cycle.
        cccv = frame(["CC_Chg"] * 4, [1, 1, 0.5, 0.5], [0, 2, 0, 0.5], [np.nan, np.nan, 0.3, np.nan])
        result = charge_balance.trajectory(cccv, include_half_cycle=True)
        np.testing.assert_allclose(result.charge_balance_mah, [0, 2, 2.3, 2.8])
        np.testing.assert_allclose(result.half_cycle_mah, [0, 2, 2.3, 2.8])

        # Between two rests no polarity confirms a non-zero increment, so the balance stops
        # (deliberately fail-closed); a zero increment is carried.
        rests = frame(["Rest"] * 4, [0] * 4, [0.] * 4, [np.nan, np.nan, 0.2, np.nan])
        self.assertTrue(charge_balance.trajectory(rests).charge_balance_mah.iloc[2:].isna().all())
        quiet = rests.assign(biologic_mb_boundary_dq_mah=[np.nan, np.nan, 0., np.nan])
        np.testing.assert_allclose(charge_balance.trajectory(quiet).charge_balance_mah, [0, 0, 0, 0])

        # A recorded increment never revives a row whose own capacity was rejected.
        rejected = cccv.assign(capacity_verified=[True, True, False, True])
        balance = charge_balance.trajectory(rejected).charge_balance_mah
        np.testing.assert_allclose(balance.iloc[:2], [0, 2])
        self.assertTrue(balance.iloc[2:].isna().all())

    def test_per_cell_calibration_mass_units_and_portable_identity(self):
        references = {"7": {"start_soc_pct": 60, "capacity_mah": 100},
                      "8": {"start_soc_pct": 0, "basis": "mass", "mass_mg": 10}}
        settings = {"references": references}
        self.assertEqual(charge_balance.calibration(settings, 7), (60, 100))
        self.assertAlmostEqual(charge_balance.calibration(settings, 8)[1], 8.2)
        self.assertEqual(charge_balance.calibration(settings, 8)[0], 0)
        self.assertEqual(charge_balance.calibration(settings, 9), (None, None))
        comp = {"time_capacity": {"balance": settings}}
        presentation = {"plot_styles": {"time_capacity": {
            "series_overrides": {"c7|balance_voltage": {"shades": {"enabled": True, "quantity": "estimated_soc_pct"}}},
            "shade_scales": {"estimated_soc_pct": {"range": [0, 100], "emphasis": "custom", "midpoint_fraction": 0.3}},
        }}}
        spec = {"computation": comp, "presentation": presentation, "saved_plots": [
            {"computation": deepcopy(comp), "presentation": deepcopy(presentation)}]}
        restored = portable_analysis._remap_spec(spec, {7: 8, 8: 7}, {})
        for recipe in (restored, restored["saved_plots"][0]):
            self.assertEqual(recipe["computation"]["time_capacity"]["balance"]["references"]["8"], references["7"])
            style = recipe["presentation"]["plot_styles"]["time_capacity"]
            self.assertEqual(style["series_overrides"]["c8|balance_voltage"]["shades"]["quantity"], "estimated_soc_pct")
            self.assertEqual(style["shade_scales"]["estimated_soc_pct"], {
                "range": [0, 100], "emphasis": "custom", "midpoint_fraction": 0.3,
            })
        for invalid in (0, -1, np.nan, np.inf):
            self.assertEqual(charge_balance.calibration({"references": {"7": {
                "capacity_mah": invalid, "start_soc_pct": 110,
            }}}, 7), (None, None))
