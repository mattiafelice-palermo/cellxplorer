"""BioLogic charge-CV current reconstructed from ΔQ/Δt (Spec 131 Part A).

The derived current is display and export only. These tests pin the adapter rule
(recorded current wins; one signed interval average per CV interval, assigned to its
ending record; gaps at CC-to-CV, rests, source starts, invalid increments and
non-positive elapsed time), the synthetic landmark shapes of cells 217 and 219, the
Time/Capacity trace in both compute paths (decimation keeps each hold's final value and
the rebound), the origin label in the data export and MCP values, and that no other
family reads the column.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from app.models import Cell, Test, TestFile  # noqa: E402
from app.services import (  # noqa: E402
    analysis_engine,
    background_jobs,
    cache,
    calc,
    canonical_cycling,
    mcp_exports,
    mcp_time_capacity,
    parsing,
    scanner,
    time_capacity_path,
    time_capacity_reusable,
    time_capacity_workers,
)
from app.services.biologic_gcpl import (  # noqa: E402
    MPR_MODE_GALVANOSTATIC,
    MPR_MODE_POTENTIOSTATIC,
    MPR_MODE_REST,
    derived_cv_current_ma,
)
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from tests.biologic_mpr_fixture import (  # noqa: E402
    CELL_217_LIKE_HOLDS,
    CELL_217_LIKE_INTERVALS,
    cell_219_like_holds,
    encode_gcpl_log,
    gcpl_cv_hold_rows,
    gcpl_cv_hold_settings,
    write_gcpl_mpr,
)
from tests.test_biologic_gcpl import _map_rows, _row  # noqa: E402

COLUMN = canonical_cycling.DERIVED_CV_CURRENT_COLUMN
P = MPR_MODE_POTENTIOSTATIC


def _write_217_like(path: Path) -> Path:
    return write_gcpl_mpr(
        path,
        gcpl_cv_hold_rows(CELL_217_LIKE_HOLDS, interval_s=CELL_217_LIKE_INTERVALS, discharge_rows=0),
        settings_payload=gcpl_cv_hold_settings(len(CELL_217_LIKE_HOLDS), discharge=False),
        log_payload=encode_gcpl_log(ole_timestamp=45000.0),
        include_log=True,
    )


def _write_219_like(path: Path) -> Path:
    holds = cell_219_like_holds()
    return write_gcpl_mpr(
        path,
        gcpl_cv_hold_rows(holds, interval_s=[[120.0] * len(hold) for hold in holds],
                          discharge_rows=0, cc_current_ma=25.0),
        settings_payload=gcpl_cv_hold_settings(len(holds), discharge=False, cc_current_ma=25.0),
        log_payload=encode_gcpl_log(ole_timestamp=45000.0),
        include_log=True,
    )


def _runs(values) -> list[list[tuple[int, float]]]:
    """Runs of consecutive finite values as (row, value) pairs."""
    runs: list[list[tuple[int, float]]] = []
    previous = None
    for index, value in enumerate(values):
        if value is None or not np.isfinite(value):
            previous = None
            continue
        if previous is None:
            runs.append([])
        runs[-1].append((index, float(value)))
        previous = index
    return runs


def _independent_holds(path: Path) -> list[list[float]]:
    """Reconstruct hold averages straight from the MPR records, independently of the adapter."""
    from app.services.biologic_mpr import read_mpr

    with read_mpr(path) as document:
        records = document.vmp_data.records
        mode = np.asarray(document.vmp_data.flags["mode"]) if hasattr(document.vmp_data, "flags") else None
        times = np.asarray(records["elapsed_time_s"], dtype=float)
        dq = np.asarray(records["raw_dq_mAh"], dtype=float)
        control = np.asarray(records["raw_control_v_or_mA"], dtype=float)
    holds: list[list[float]] = []
    inside = False
    for index in range(1, len(times)):
        # In these fixtures only CV records carry the 1.9 V set point as their control value.
        cv_now = control[index] == np.float32(1.9) and (mode is None or mode[index] == P)
        cv_before = control[index - 1] == np.float32(1.9) and (mode is None or mode[index - 1] == P)
        if cv_now and cv_before:
            if not inside:
                holds.append([])
                inside = True
            holds[-1].append(3600.0 * dq[index] / (times[index] - times[index - 1]))
        else:
            inside = False
    return holds


class AdapterRuleTests(unittest.TestCase):
    def _hold(self, *, extra=None, dedicated=False):
        rows = [
            _row(0.0, ns_changed=True),
            _row(10.0, q_mAh=1.0, dq_mAh=1.0),
            _row(20.0, mode=P, control=3.7, q_mAh=2.0, dq_mAh=1.0, measured_current_ma=3600.0),
            _row(30.0, mode=P, control=3.7, q_mAh=2.5, dq_mAh=0.5, measured_current_ma=180.0),
            _row(30.0002, mode=P, control=3.7, q_mAh=2.5 + 1e-7, dq_mAh=1e-7, measured_current_ma=1.8),
        ]
        rows.extend(extra or [])
        return _map_rows(rows, dedicated_current=dedicated)

    def test_interval_average_is_assigned_to_the_ending_record(self) -> None:
        frame = self._hold()
        self.assertEqual(frame["status"].unique().tolist(), ["CCCV_Chg"])
        derived = frame[COLUMN].to_numpy()
        # CC rows and the CC-to-CV transition record have no derived value.
        self.assertTrue(np.isnan(derived[:3]).all())
        self.assertAlmostEqual(derived[3], 3600.0 * 0.5 / 10.0)
        # The genuine 0.2 ms interval is kept at the original timestamp precision.
        self.assertAlmostEqual(derived[4], 3600.0 * 1e-7 / 0.0002, places=6)
        # Recorded current is never overwritten: the CV rows stay without current_ma.
        self.assertTrue(np.isnan(frame["current_ma"].to_numpy()[2:]).all())
        self.assertEqual(frame.attrs["biologic_gcpl"]["derived_cv_current"]["rows"], 2)

    def test_recorded_current_always_wins(self) -> None:
        frame = self._hold(dedicated=True)
        np.testing.assert_allclose(frame["current_ma"].to_numpy()[2:], [3600.0, 180.0, 1.8])
        self.assertNotIn(COLUMN, frame.columns)

    def test_rest_ends_the_hold_and_is_never_derived(self) -> None:
        frame = self._hold(extra=[
            _row(31.0, ns=1, mode=MPR_MODE_REST, control=0.0, q_mAh=2.5 + 1e-7, ns_changed=True),
            _row(41.0, ns=1, mode=MPR_MODE_REST, control=0.0, q_mAh=2.5 + 1e-7),
        ])
        self.assertTrue(np.isnan(frame[COLUMN].to_numpy()[5:]).all())

    def test_a_source_that_starts_inside_a_hold_has_no_value_on_its_first_record(self) -> None:
        rows = [
            _row(0.0, mode=P, control=3.7, q_mAh=0.0, ns_changed=True),
            _row(10.0, mode=P, control=3.7, q_mAh=0.5, dq_mAh=0.5),
            _row(20.0, mode=P, control=3.7, q_mAh=0.75, dq_mAh=0.25),
        ]
        frame = _map_rows(rows)
        self.assertEqual(frame["status"].unique().tolist(), ["CV_Chg"])
        derived = frame[COLUMN].to_numpy()
        self.assertTrue(np.isnan(derived[0]))
        np.testing.assert_allclose(derived[1:], [180.0, 90.0])

    def test_invalid_increment_leaves_no_value(self) -> None:
        # A non-finite increment cannot verify the hold's direction: nothing is derived.
        rows = [
            _row(0.0, ns_changed=True),
            _row(10.0, q_mAh=1.0, dq_mAh=1.0),
            _row(20.0, mode=P, control=3.7, q_mAh=2.0, dq_mAh=1.0),
            _row(30.0, mode=P, control=3.7, q_mAh=2.5, dq_mAh=float("nan")),
            _row(40.0, mode=P, control=3.7, q_mAh=2.6, dq_mAh=0.1),
        ]
        frame = _map_rows(rows)
        self.assertNotIn(COLUMN, frame.columns)

    def test_rule_gaps_on_the_record_level(self) -> None:
        """The pure rule: elapsed time, increments, omitted records and acquisition breaks."""
        mode = np.array([1, 2, 2, 2, 2, 2, 2])
        times = np.array([0.0, 10.0, 20.0, 20.0, 30.0, 40.0, 50.0])
        dq = np.array([0.0, 1.0, 0.5, 0.0, np.inf, 0.25, -0.1])
        records = np.zeros(7, dtype=[("raw_dq_mAh", "<f8")])
        records["raw_dq_mAh"] = dq
        current = np.array([1.0] + [np.nan] * 6)
        derived = derived_cv_current_ma(records, mode, current, times, [(0, 7)], ["CCCV_Chg"], [1])
        self.assertTrue(np.isnan(derived[[0, 1]]).all())  # CC row and CC-to-CV transition
        self.assertAlmostEqual(derived[2], 180.0)
        self.assertTrue(np.isnan(derived[3]))  # zero elapsed time
        self.assertTrue(np.isnan(derived[4]))  # non-finite increment
        self.assertAlmostEqual(derived[5], 90.0)
        self.assertTrue(np.isnan(derived[6]))  # increment against the verified charge direction
        omitted = derived_cv_current_ma(
            records, mode, current, times, [(0, 7)], ["CCCV_Chg"], [1],
            source_positions=np.array([0, 1, 2, 3, 4, 6, 7]),
        )
        self.assertTrue(np.isnan(omitted[5]))  # a replayed record was omitted before it
        breaks = np.zeros(7, dtype=bool)
        breaks[2] = True
        self.assertTrue(np.isnan(derived_cv_current_ma(
            records, mode, current, times, [(0, 7)], ["CCCV_Chg"], [1], breaks=breaks,
        )[2]))
        # An unverified block or a CC-only block never receives a value.
        for status in ("Unverified", "CC_Chg", "Rest"):
            self.assertTrue(np.isnan(derived_cv_current_ma(
                records, mode, current, times, [(0, 7)], [status], [1],
            )).all())

    def test_other_families_ignore_the_column(self) -> None:
        frame = self._hold(extra=[
            _row(31.0, ns=1, mode=MPR_MODE_GALVANOSTATIC, control=-3600.0, q_mAh=0.0, ns_changed=True),
            _row(32.0, ns=1, mode=MPR_MODE_GALVANOSTATIC, control=-3600.0, q_mAh=-1.0, dq_mAh=-1.0),
        ])
        without = frame.drop(columns=[COLUMN])
        self.assertTrue(calc.per_cycle(frame).equals(calc.per_cycle(without)))
        # Only the voltage/current view projects it; derivative views do not.
        available = list(frame.columns)
        self.assertIn(COLUMN, time_capacity_path.time_capacity_request_columns(
            available, {"view": "voltage_current", "x_axis": "time"}, precision="standard", compact=True))
        self.assertNotIn(COLUMN, time_capacity_path.time_capacity_request_columns(
            available, {"view": "dqdv"}, precision="standard", compact=True))


class LandmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = TemporaryDirectory()
        root = Path(cls.tempdir.name)
        cls.path_217 = _write_217_like(root / "cell-217-like.mpr")
        cls.path_219 = _write_219_like(root / "cell-219-like.mpr")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_cell_217_like_landmarks(self) -> None:
        frame = parsing.parse_timeseries(self.path_217)
        self.assertFalse(frame["cycle_complete"].any())  # zero summarized cycles
        self.assertTrue(calc.per_cycle(frame).empty)
        runs = _runs(frame[COLUMN].tolist())
        self.assertEqual(len(runs), 10)
        self.assertTrue(all(len(run) == 2 for run in runs))
        finals = [run[-1][1] for run in runs]
        self.assertTrue(all(value < 0.512 for value in finals))
        self.assertAlmostEqual(runs[1][0][1], 0.733, places=6)
        self.assertAlmostEqual(runs[1][1][1], 0.490, places=6)
        self.assertAlmostEqual(finals[9], 0.187, places=5)
        times = frame["total_time_s"].to_numpy()
        last_row = runs[9][-1][0]
        self.assertAlmostEqual(times[last_row] - times[last_row - 1], 0.0002, places=9)
        independent = _independent_holds(self.path_217)
        np.testing.assert_allclose([value for _, value in sum(runs, [])], sum(independent, []), rtol=1e-12)

    def test_cell_219_like_landmarks(self) -> None:
        frame = parsing.parse_timeseries(self.path_219)
        self.assertFalse(frame["cycle_complete"].any())
        runs = _runs(frame[COLUMN].tolist())
        self.assertEqual(len(runs), 4)
        times = frame["total_time_s"].to_numpy()
        hours = [(times[run[-1][0]] - times[run[0][0] - 1]) / 3600.0 for run in runs]
        np.testing.assert_allclose(hours, [9.43, 10.00, 10.00, 4.71], atol=0.02)
        np.testing.assert_allclose([run[-1][1] for run in runs], [5.77, 3.72, 4.26, 5.09], rtol=1e-9)
        for index in (0, 2):
            values = np.array([value for _, value in runs[index]])
            trough = int(np.argmin(values))
            self.assertLess(trough, len(values) - 10)
            self.assertGreater(values[-1] - values[trough], 0.5)


class TimeCapacityTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.path_217 = _write_217_like(cls.root / "cell-217-like.mpr")
        cls.path_219 = _write_219_like(cls.root / "cell-219-like.mpr")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def setUp(self) -> None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
        self.old_cache_dir = cache.CACHE_DIR
        cache.CACHE_DIR = self.root / f"cache-{id(self)}"
        time_capacity_reusable.clear_memory()

    def tearDown(self) -> None:
        cache.CACHE_DIR = self.old_cache_dir
        background_jobs.clear_jobs()
        self.db.close()

    def _spec(self, path: Path, **settings) -> dict:
        source = scanner.ingest_path(self.db, path, parse_now=True)
        self.assertEqual(source.parse_status, "parsed")
        cell = Cell(name=path.stem)
        test = Test(name="internal", cell=cell)
        self.db.add_all([test, TestFile(test=test, file=source, position=0)])
        self.db.commit()
        spec = analysis_engine.default_spec("CV current")
        spec["family"] = "time_capacity"
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id}]
        spec["computation"]["time_capacity"] = {
            "view": "voltage_current", "x_axis": "time", "time_unit": "s",
            "display_mode": "consecutive", "time_reference": "test_start", "stacked": True,
            **settings,
        }
        return spec

    def test_full_trace_keeps_recorded_and_derived_apart(self) -> None:
        spec = self._spec(self.path_217)
        trace = analysis_engine.compute_time_capacity(self.db, spec, None)["cell_traces"][0]
        derived = trace[COLUMN]
        self.assertEqual(len(derived), len(trace["current_ma"]))
        runs = _runs(derived)
        self.assertEqual(len(runs), 10)
        for run in runs:
            for row, _value in run:
                self.assertIsNone(trace["current_ma"][row])
        self.assertAlmostEqual(runs[1][0][1], 0.733, places=4)
        self.assertAlmostEqual(runs[9][-1][1], 0.187, places=4)

    def test_compact_overview_and_figure_rows_keep_each_hold_final_value_and_rebound(self) -> None:
        spec = self._spec(self.path_219, max_points_per_cell=300)
        frame = parsing.parse_timeseries(self.path_219)
        finals = [run[-1][1] for run in _runs(frame[COLUMN].tolist())]
        compact = analysis_engine.compute_time_capacity(
            self.db, spec, None, compact=True, viewport_width=320)["cell_traces"][0]
        figure = analysis_engine.compute_time_capacity(
            self.db, spec, None, compact=True, display_max_points=150)["cell_traces"][0]
        for name, trace in (("compact", compact), ("figure", figure)):
            with self.subTest(path=name):
                self.assertTrue(trace["display_sampled"])
                runs = _runs(trace[COLUMN])
                # Never joined across the rows between holds, and every hold keeps its final value.
                self.assertEqual(len(runs), 4)
                np.testing.assert_allclose([run[-1][1] for run in runs], finals, rtol=1e-4)
                for index in (0, 2):
                    values = [value for _, value in runs[index]]
                    self.assertGreater(values[-1] - min(values), 0.5)

    def test_zoom_inside_one_hold_returns_the_derived_current(self) -> None:
        spec = self._spec(self.path_217)
        full = analysis_engine.compute_time_capacity(self.db, spec, None)["cell_traces"][0]
        rows = [row for row, _ in _runs(full[COLUMN])[1]]
        low, high = full["display_x"][rows[0] - 1], full["display_x"][rows[-1]]
        window = analysis_engine.compute_time_capacity(
            self.db, spec, None, compact=True, refinement=True,
            refinement_viewport_x_min=low, refinement_viewport_x_max=high,
        )["cell_traces"][0]
        values = [value for value in window[COLUMN] if value is not None]
        np.testing.assert_allclose(values, [0.733, 0.490], rtol=1e-4)
        self.assertTrue(all(value is None for value in window["current_ma"]))

    def test_native_export_and_mcp_values_carry_the_origin_label(self) -> None:
        spec = self._spec(self.path_217)
        result = analysis_engine.compute_time_capacity(self.db, spec, None)
        settings = analysis_engine.time_capacity_settings(spec["computation"])
        trace = result["cell_traces"][0]
        plan = {"x_title": "Time (s)", "traces": [{
            "cell_id": trace["cell_id"], "group_id": None, "current_name": "S",
            "current_series": [{"panel": "left", "name": "S Current (mA)"}],
            "voltage_series": [{"channel": "voltage", "name": "S", "y_title": "Voltage (V)"}],
        }]}
        columns = dict(time_capacity_workers._time_capacity_export_columns(result, plan, settings, None, 1))
        header = "S Current (mA) | CV current, interval average from ΔQ/Δt (mA)"
        self.assertIn(header, columns)
        exported = [value for value in columns[header] if value is not None]
        self.assertEqual(len(exported), 20)
        self.assertAlmostEqual(exported[-1], 0.187, places=4)
        # The recorded column is unchanged: no derived value fills its CV gaps.
        recorded = columns["S Current (mA) | Current (mA)"]
        self.assertTrue(all(recorded[i] is None for i, v in enumerate(columns[header]) if v is not None))

        mcp_settings = mcp_time_capacity_settings()
        shaped = mcp_time_capacity._shape(result, spec, mcp_settings, 2000, self.db, 15000)
        self.assertEqual(shaped["y"]["derived_cv_current"]["label"], canonical_cycling.DERIVED_CV_CURRENT_LABEL)
        self.assertEqual(shaped["y"]["derived_cv_current"]["unit"], "mA")
        self.assertIn("not recorded by the instrument", shaped["note"])
        entries = [entry for cell in shaped["cells"] for entry in cell["series"]]
        derived = [v for entry in entries for v in entry.get("derived_cv_current", []) if v is not None]
        self.assertEqual(len(derived), 20)
        table = mcp_exports.values_table("time_capacity", shaped)
        self.assertTrue(any("CV current, interval average from ΔQ/Δt (mA)" in str(header)
                            for header in _table_headers(table)))

    def test_mcp_downsampling_keeps_hold_ends_within_the_cap(self) -> None:
        values = np.full(1000, np.nan)
        values[100:300] = np.linspace(10, 4, 200)
        values[500:900] = np.linspace(9, 3, 400)
        take = np.arange(0, 1000, 50)
        kept = mcp_time_capacity._with_hold_ends(take, values, 20)
        self.assertLessEqual(len(kept), 20)
        self.assertIn(299, kept)
        self.assertIn(899, kept)

    def test_reusable_navigation_arrays_leave_derived_sources_on_the_indexed_path(self) -> None:
        class Ref:
            file_hash, parser_version = "h", "p"

        class Source:
            ref = Ref()
            index = {"raw_column_names": ["cycle", COLUMN], "complete_source_cycles": [1],
                     "observed_source_cycles": [1], "raw_row_count": 10}

        class Plan:
            sources = [Source()]
            complete = True

        class Descriptor:
            source_names = [("h", "f")]

        class Job:
            plan, descriptor, cell_id = Plan(), Descriptor(), 1

        class Request:
            settings = {"view": "voltage_current", "x_axis": "time", "display_mode": "consecutive",
                        "time_reference": "selected_range", "voltage_channels": ["voltage"]}
            precision, compact, refinement = "standard", True, False

        self.assertIsNone(time_capacity_reusable.artifact_key(Job(), Request()))


def mcp_time_capacity_settings():
    from app.services import mcp_families

    return mcp_families.TimeCapacitySettings(view="voltage_current", x_axis="time", time_unit="s",
                                             display_mode="consecutive")


def _table_headers(table) -> list[str]:
    headers = getattr(table, "headers", None)
    if headers is not None:
        return list(headers)
    columns = getattr(table, "columns", None)
    if columns is not None:
        return [column[0] if isinstance(column, tuple) else str(column) for column in columns]
    return [str(item) for item in vars(table).values()]


if __name__ == "__main__":
    unittest.main()
