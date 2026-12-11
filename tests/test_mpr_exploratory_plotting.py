"""Exploratory plots retain clock regressions without inventing scientific phases."""
from backend.app.services.filesystem_cleanup import TemporaryDirectory
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))

import numpy as np
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.db import Base
from backend.app.models import Cell, Test, TestFile
from backend.app.services import analysis_cycle_pairing, analysis_engine, cache, calc, continuation_preview, parsing, scanner
from backend.app.services import time_capacity_derived, time_capacity_path, time_capacity_shades
from backend.app.routers import library
from tests.biologic_mpr_fixture import encode_gcpl_settings, write_gcpl_mpr
from tests.db_template import copy_schema  # noqa: E402


class ExploratoryPlottingTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(cache, "CACHE_DIR", self.root / "cache")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.engine = create_engine("sqlite://")
        copy_schema(self.engine, Base.metadata)
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        rows = [dict(total_time_s=t, ns=0, mode=1, control=1.,
                     ewe_v=3.+i/10., ece_v=.1, q_mAh=i/10., raw_dq_mAh=.1 if i else 0.)
                for i,t in enumerate((100.,110.,105.,115.))]
        self.path = write_gcpl_mpr(self.root / "clock.mpr", rows,
                                  settings_payload=encode_gcpl_settings([{"current":1.}]))

    def test_preview_preserves_order_native_clock_and_break(self):
        raw = parsing.parse_timeseries(self.path, read_mode="permissive")
        self.assertTrue(calc.per_cycle(raw).empty)
        self.assertEqual(time_capacity_derived.phase_from_raw(raw), ["unverified"] * 4)
        prepared = continuation_preview.prepare_segmented_raw([raw])
        preview = continuation_preview.voltage_preview_from_raw(prepared)
        self.assertEqual(preview["x"], [100.,110.,105.,115.])
        np.testing.assert_allclose(preview["y"], raw.voltage_v, rtol=0, atol=0)
        self.assertEqual(preview["display_break_before"], [2])
        sampled = continuation_preview.voltage_preview_from_raw(prepared, max_points=3)
        self.assertEqual(sampled["x"], [100.,105.,115.])
        self.assertEqual(sampled["display_break_before"], [1])

    def test_native_clock_survives_import_cache_exact_and_compact_analysis(self):
        source = scanner.ingest_path(self.db, self.path, parse_now=True, read_mode="permissive")
        self.assertEqual(source.parse_status, "parsed", source.parse_error)
        prepared = cache.load_time_capacity_derived(source.hash, source.parser_version, [1,2], ["phase_code"])
        self.assertIsNotNone(prepared)
        self.assertEqual(time_capacity_derived.decode_phases(prepared["phase_code"]), ["unverified"]*4)
        cell = Cell(name="Exploratory clock")
        self.db.add(cell)
        self.db.flush()
        internal = Test(cell_id=cell.id, name="internal")
        self.db.add(internal)
        self.db.flush()
        self.db.add(TestFile(test_id=internal.id, file_id=source.id, position=0))
        self.db.commit()
        detail = library.get_cell(cell.id, self.db)
        self.assertEqual(detail["sources"][0]["read_mode"], "permissive")
        self.assertTrue(detail["sources"][0]["exploratory"])
        self.assertEqual(detail["sources"][0]["scientific_interpretation"], "exploratory")
        self.assertTrue(detail["sources"][0]["interpretation_warnings"])
        overview = library.cell_voltage_preview(cell.id, self.db)
        self.assertEqual(overview["cycle_count"], 0)
        self.assertEqual(overview["segments"][0]["x"], [100.,110.,105.,115.])
        self.assertEqual(overview["segments"][0]["display_break_before"], [2])
        spec = analysis_engine.default_spec("Clock evidence")
        spec["selection"]["entries"] = [{"kind":"cell", "ref_id":cell.id}]
        spec["computation"]["time_capacity"] = {"x_axis":"time", "time_unit":"s", "display_mode":"consecutive"}
        for precision, compact in (("full", False), ("full", True), ("standard", True)):
            with self.subTest(precision=precision, compact=compact):
                result = analysis_engine.compute_time_capacity(self.db, spec, None,
                                                               use_current_versions=True,
                                                               precision=precision, compact=compact)
                trace = result["cell_traces"][0]
                self.assertEqual(trace["display_x"], [100.,110.,105.,115.])
                self.assertEqual(trace["display_break_before"], [2])
                self.assertEqual(trace["cycle"], [0]*4)
                self.assertTrue(all(trace["display_only_cycle"]))
                self.assertTrue(all(x is None for x in trace["current_ma"]))
                # Ordinary compact Time views omit unused phase arrays; full
                # scientific exports retain an explicit unverified phase.
                self.assertEqual(trace["phase"], [] if precision == "standard" and compact else ["unverified"]*4)
        with patch.object(cache, "try_load_raw_layout_index", return_value=None):
            trace = analysis_engine.compute_time_capacity(self.db, spec, None, use_current_versions=True,
                                                           precision="full")["cell_traces"][0]
            self.assertEqual(trace["display_x"], [100.,110.,105.,115.])
            self.assertEqual(trace["display_break_before"], [2])

        cfg = spec["computation"]["time_capacity"]
        for mode in ("overlap_reset", "overlap_mirror"):
            cfg["display_mode"] = mode
            driver = f"coord:{mode}:time_s"
            spec.setdefault("presentation", {}).setdefault("plot_styles", {})["time_capacity"] = {
                "series_overrides": {f"c{cell.id}": {"shades": {"enabled": True, "quantity": driver}}}}
            for precision, compact in (("full", False), ("standard", True)):
                with self.subTest(mode=mode, precision=precision):
                    trace = analysis_engine.compute_time_capacity(self.db, spec, None,
                        use_current_versions=True, precision=precision, compact=compact)["cell_traces"][0]
                    self.assertEqual(trace["display_x"], [None] * 4)
                    self.assertEqual(trace["shade_values"][driver], [None] * 4)
                    self.assertIsNone(trace["shade_domains"].get(driver))

    def test_continued_cell_uses_one_clock_for_verified_and_native_recordings(self):
        ordinary = [dict(total_time_s=t, ns=0, mode=1, control=1.,
                         ewe_v=3.0, ece_v=.1, q_mAh=i, raw_dq_mAh=float(i > 0))
                    for i, t in enumerate((0., 200.))]
        paths = [write_gcpl_mpr(self.root / "start.mpr", ordinary,
                                settings_payload=encode_gcpl_settings([{"current": 1.}])),
                 self.path,
                 write_gcpl_mpr(self.root / "end.mpr", [dict(r, ewe_v=3.1) for r in ordinary],
                                settings_payload=encode_gcpl_settings([{"current": 1.}]))]
        cell = Cell(name="Continued clock")
        self.db.add(cell)
        self.db.flush()
        internal = Test(cell_id=cell.id, name="internal")
        self.db.add(internal)
        self.db.flush()
        frames = []
        for position, path in enumerate(paths):
            source = scanner.ingest_path(self.db, path, parse_now=True, read_mode="permissive")
            self.assertEqual(source.parse_status, "parsed", source.parse_error)
            self.db.add(TestFile(test_id=internal.id, file_id=source.id, position=position))
            frames.append(cache.load_raw(source.hash, source.parser_version))
        self.db.commit()
        self.assertNotIn("mpr_elapsed_time_s", frames[0])
        expected = [0., 200., 200., 210., 210., 220., 220., 420.]
        preview = continuation_preview.prepare_segmented_raw(frames)
        np.testing.assert_array_equal(preview.preview_time_s, expected)
        spec = analysis_engine.default_spec("Continued")
        spec["selection"]["entries"] = [{"kind":"cell", "ref_id":cell.id}]
        spec["computation"]["time_capacity"] = {
            "time_reference":"test_start", "x_axis":"time", "time_unit":"s",
            "display_mode":"consecutive", "voltage_channels":["voltage","working_potential","counter_potential"],
        }
        for precision, compact in (("full", False), ("standard", True)):
            with self.subTest(precision=precision):
                trace = analysis_engine.compute_time_capacity(
                    self.db, spec, None, precision=precision, compact=compact)["cell_traces"][0]
                np.testing.assert_array_equal(trace["display_x"], expected)
                self.assertIn(4, trace["display_break_before"])
                for channel, column in (("voltage","voltage_v"), ("working_potential","working_potential_v"),
                                        ("counter_potential","counter_potential_v")):
                    np.testing.assert_allclose(trace["voltage_v_by_channel"][channel],
                                               pd.concat([f[column] for f in frames]), atol=1e-5)
        np.testing.assert_array_equal(frames[1].mpr_elapsed_time_s, [100.,110.,105.,115.])

    def test_index_projection_retains_native_clock_fields(self):
        raw = parsing.parse_timeseries(self.path, read_mode="permissive")
        settings = analysis_engine.time_capacity_settings({"time_capacity":{"x_axis":"time", "time_unit":"s"}})
        columns = time_capacity_path.time_capacity_request_columns(raw.columns, settings,
                                                                  precision="standard", compact=True)
        self.assertIn("mpr_elapsed_time_s", columns)
        self.assertIn("mpr_acquisition_segment", columns)
        transformed = analysis_engine._continuous_time(raw)
        np.testing.assert_array_equal(transformed.time_s, [100.,110.,105.,115.])
        for display, expected in (("consecutive", [100.,110.,105.,115.]),
                                  ("overlap_reset", [np.nan] * 4), ("overlap_mirror", [np.nan] * 4)):
            settings["display_mode"] = display
            x = analysis_engine._time_capacity_display_x(transformed, ["unverified"]*4,
                                                         None,None,None,settings,origin_time_s=100.)
            np.testing.assert_array_equal(x, expected)

    def test_mixed_frame_keeps_source_order_and_unverified_phase(self):
        raw = parsing.parse_timeseries(self.path, read_mode="permissive")
        raw["segment"] = 1
        ordinary = raw.iloc[:2].drop(columns=[c for c in raw if c.startswith("mpr_")]).copy()
        ordinary["segment"] = 0
        ordinary["status"] = "CC_Chg"
        ordinary["current_ma"] = 1.
        ordinary["cycle"] = 1
        mixed = pd.concat([ordinary,raw], ignore_index=True)
        ordered = mixed.sort_values(analysis_engine._time_capacity_sort_columns(mixed), kind="stable")
        self.assertEqual(ordered.segment.tolist(), [0,0,1,1,1,1])
        phases = time_capacity_derived.phase_from_raw(ordered)
        self.assertEqual(phases, ["charge","charge"] + ["unverified"]*4)
        ordered["source_hash"] = ["ordinary"]*2 + ["exploratory"]*4
        ordered["source_cycle"] = ordered["cycle"]
        prepared = ordered.copy()
        prepared["phase_code"] = time_capacity_derived.encode_phases(phases)
        prepared["phase_capacity_mah"] = np.arange(len(prepared), dtype=float)
        self.assertIsNone(analysis_engine._aligned_prepared_transform_values(ordered, prepared, need_capacity=True))

    def test_overlap_uses_measured_halves_even_with_an_mpr_clock(self):
        # Two unpaired discharges in different files precede two counted cycles.
        # The first counted discharge continues across a rest in the same half.
        raw = pd.DataFrame({
            "segment": [0, 0, 1, 1] + [2] * 11,
            "cycle": [0] * 4 + [1] * 7 + [2] * 4,
            "display_only_cycle": [True] * 4 + [False] * 11,
            "time_s": [10, 13, 40, 46, 100, 112, 115, 120, 127, 134, 140, 200, 209, 218, 237],
        })
        raw["mpr_elapsed_time_s"] = raw.time_s + 500
        phases = (["discharge"] * 4 + ["charge", "charge", "discharge", "discharge", "rest",
                  "discharge", "discharge", "charge", "charge", "discharge", "discharge"])
        raw["status"] = [{"charge": "Chg", "discharge": "DChg", "rest": "Rest"}[p] for p in phases]
        for mode, expected in (
            ("overlap_reset", [0, 3, 0, 6, 0, 12, 0, 5, np.nan, 19, 25, 0, 9, 0, 19]),
            ("overlap_mirror", [np.nan] * 4 + [0, 12, 12, 7, np.nan, -7, -13, 0, 9, 9, -10]),
        ):
            settings = {"view": "voltage_current", "x_axis": "time", "time_unit": "s", "display_mode": mode}
            result = analysis_engine._time_capacity_display_x(raw, phases, None, None, None, settings)
            np.testing.assert_allclose(result, expected)
            # The same transform owns the projection used for a shade-by-overlap coordinate.
            driver = f"coord:{mode}:time_s"
            shaded, domains, _ = time_capacity_shades.project(
                raw, [driver], clock=analysis_engine._continuous_time, derivative=analysis_engine._derivative_curve,
                display_coordinate=analysis_engine._time_capacity_display_x, settings=settings,
                mass_mg=None, area_cm2=None, nominal_mah=None,
            )
            np.testing.assert_allclose(shaded["_shade:" + driver], expected)
            self.assertEqual(domains[driver], [0, 25] if mode == "overlap_reset" else [-13, 12])

    def test_mirror_uses_the_selected_pairs_charge_even_when_it_follows_discharge(self):
        phases = ["discharge"] * 3 + ["charge"] * 2 + ["discharge"] * 2
        raw = pd.DataFrame({"cycle": [7] * 5 + [8, 8]})
        # The second cycle has no charge. Nonzero initial counters are not transferred.
        values = np.array([2., 4., 8., 11., 15., 2., 3.])
        projected = time_capacity_derived.half_cycle_overlap(raw, phases, values, mirror=True)
        np.testing.assert_allclose(projected, [4, 2, -2, 0, 4, np.nan, np.nan])

    def test_each_reversal_in_one_programmed_cycle_gets_its_own_pair(self):
        phases = np.repeat(["charge", "discharge", "charge", "discharge"], 2)
        raw = pd.DataFrame({"cycle": [7] * len(phases)})
        values = np.array([0, 5, 8, 15, 24, 27, 32, 33])
        np.testing.assert_allclose(time_capacity_derived.half_cycle_overlap(raw, phases, values, mirror=False),
                                   [0, 5, 0, 7, 0, 3, 0, 1])
        np.testing.assert_allclose(time_capacity_derived.half_cycle_overlap(raw, phases, values, mirror=True),
                                   [0, 5, 5, -2, 0, 3, 3, 2])

    def test_mirror_uses_last_finite_reading_and_skips_an_entirely_missing_charge(self):
        phases = ["charge"] * 5 + ["discharge"] * 3 + ["charge"] * 2 + ["discharge"] * 2
        raw = pd.DataFrame({"cycle": [1] * 8 + [2] * 4})
        values = np.array([np.nan, 2., 8., 7., np.nan, 9., np.nan, 16., np.nan, np.nan, 0., 4.])
        result = time_capacity_derived.half_cycle_overlap(raw, phases, values, mirror=True)
        np.testing.assert_allclose(result, [np.nan, 0, 6, 5, np.nan, 5, np.nan, -2,
                                            np.nan, np.nan, np.nan, np.nan])

    def test_detected_pair_order_selects_the_correct_charge_anchor(self):
        phases = np.repeat(["discharge", "charge", "discharge", "charge"], 2)
        raw = pd.DataFrame({"cycle": [1] * 4 + [2] * 4, "segment": 0,
                            "status": phases, "current_ma": np.where(phases == "charge", 1, -1)})
        time = np.array([0., 5., 6., 10., 11., 17., 18., 21.])
        for charge_first, expected in (
            (True, [np.nan, np.nan, 0, 4, 4, -2, 0, 3]),
            (False, [4, -1, 0, 4, 3, -3, 0, 3]),
        ):
            paired = analysis_cycle_pairing.label_pairs(raw, charge_first=charge_first)
            np.testing.assert_allclose(time_capacity_derived.half_cycle_overlap(paired, phases, time, mirror=True),
                                       expected)

    def test_sampled_overlap_keeps_actual_endpoints_with_a_bounded_overhead(self):
        cycles = np.repeat(np.arange(1, 52), 10)
        phases = np.tile(["charge"] * 5 + ["discharge"] * 5, 51)
        x = np.tile([0, 1, 2, 3, 4], 102)
        visible = np.ones(len(x), dtype=bool)
        keep = analysis_engine.time_capacity_overlap_endpoints(cycles, phases, x, visible, 1000)
        np.testing.assert_array_equal(keep.reshape(-1, 2), np.arange(510).reshape(-1, 5)[:, [0, -1]])
        keep = analysis_engine.time_capacity_overlap_endpoints(cycles, phases, x, visible, 80)
        self.assertEqual(len(keep), 20)
        self.assertEqual((keep[0], keep[-1]), (0, 509))


if __name__ == "__main__":
    unittest.main()
