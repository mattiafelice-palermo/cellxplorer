"""Spec 138 D5: faster analysis compute with unchanged results.

The column-wise energy pass must equal the original row loop, a one-source
stitch must equal the concatenation it replaces, and a compute must read its
selection once, in one query per kind, with the same units and missing refs.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
from app.db import Base  # noqa: E402
from app.models import Cell, ReplicateGroup, ReplicateGroupCell, Test  # noqa: E402
from app.services import analysis_engine as engine  # noqa: E402
from app.services import chargeability, cycle_energy, rate_capability, stitch  # noqa: E402
from tests.db_template import memory_engine  # noqa: E402

NAN, INF = np.nan, np.inf


def _summary(**columns):
    frame = pd.DataFrame({"cycle": [1, 2, 3, 4, 5, 6], **columns})
    for direction in cycle_energy.DIRECTIONS:
        if f"{direction}_capacity_mah" not in frame:
            frame[f"{direction}_capacity_mah"] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    return frame


class ColumnarEnergyTests(unittest.TestCase):
    def both(self, frame, cumulative, candidates=None, durations=None, cross_source=()):
        """Run the column-wise pass and the original loop on identical copies."""
        outputs = []
        for run in (cycle_energy._resolve_columnar, cycle_energy._resolve_rows):
            outputs.append(run(frame, frame.copy(), cumulative.copy(),
                               {direction: [] for direction in cycle_energy.DIRECTIONS},
                               dict(candidates or {}), dict(durations or {}), set(cross_source)))
        (result, prefix, provenance), (expected, expected_prefix, expected_provenance) = outputs
        pd.testing.assert_frame_equal(result, expected)
        pd.testing.assert_frame_equal(prefix, expected_prefix)
        self.assertEqual(provenance, expected_provenance)
        return provenance

    def test_summary_only_rows_match_the_row_loop(self):
        frame = _summary(charge_energy_mwh=[1.0, NAN, INF, 2.0, -INF, 3.0],
                         discharge_energy_mwh=[0.5, 0.4, NAN, NAN, 0.2, 0.1],
                         energy_efficiency_pct=[50.0] * 6, cycle_duration_h=[1.0] * 6)
        frame.index = [10, 11, 12, 13, 14, 15]
        # Prefix inputs in another order, with an extra row and a hole of their own.
        cumulative = frame.loc[[15, 13, 11, 10, 12, 14]].copy()
        cumulative.loc[13, "charge_energy_mwh"] = 7.0
        cumulative.loc[10, "discharge_energy_mwh"] = NAN
        cumulative.loc[99] = cumulative.loc[15]
        provenance = self.both(frame, cumulative)
        self.assertEqual([p["basis"] for p in provenance["charge"]],
                         ["measured", "unavailable", "unavailable", "measured", "unavailable", "measured"])

    def test_nullable_object_and_absent_columns_match_the_row_loop(self):
        frame = _summary(charge_energy_mwh=pd.array([1.0, None, 2.0, 3.0, None, 4.0], dtype="Float64"),
                         discharge_energy_mwh=pd.Series([1.0, None, 2.0, NAN, 3.0, 4.0], dtype=object))
        self.both(frame, frame)
        # A prefix without one direction's column is unknown for every row.
        self.both(frame, frame.drop(columns=["discharge_energy_mwh"]))

    def test_verified_evidence_writes_match_the_row_loop(self):
        frame = _summary(charge_energy_mwh=[NAN, 1.0, NAN, NAN, NAN, 2.0],
                         discharge_energy_mwh=[NAN, NAN, 0.5, NAN, NAN, 1.0],
                         energy_efficiency_pct=[NAN] * 6, cycle_duration_h=[NAN, 2.0, NAN, NAN, NAN, NAN])
        calculated = {"basis": "calculated", "reason": None}
        candidates = {
            (1, "charge"): [{**calculated, "value": 3.0, "capacity": 1.0}],
            (1, "discharge"): [{**calculated, "value": 2.0, "capacity": 1.0}],
            # Reconciliation fails against the recorded capacity.
            (2, "charge"): [{**calculated, "value": 3.0, "capacity": 9.0}],
            # Negative net energy is rejected.
            (3, "discharge"): [{**calculated, "value": -1.0, "capacity": 3.0}],
            # Measured and calculated halves make a mixed cycle.
            (4, "charge"): [{"basis": "measured", "reason": None, "value": 1.0, "capacity": 2.0},
                            {**calculated, "value": 1.0, "capacity": 2.0}],
            # Recorded evidence absent.
            (5, "discharge"): [{**calculated, "value": None, "capacity": None,
                                "reason": "recorded energy evidence unavailable"}],
            # Measured-only phases leave the native value.
            (6, "charge"): [{"basis": "measured", "reason": None, "value": 9.0, "capacity": 6.0}],
        }
        durations = {1: [0.5], 2: [0.25], 3: [None], 4: [0.1, 0.2], 5: [0.75]}
        provenance = self.both(frame, frame, candidates, durations, cross_source={5})
        self.assertEqual([p["basis"] for p in provenance["charge"]][:4],
                         ["calculated", "unavailable", "unavailable", "mixed"])

    def test_resolve_keeps_the_row_loop_for_frames_it_cannot_read_column_wise(self):
        frame = _summary(charge_energy_mwh=[1.0] * 6, discharge_energy_mwh=[1.0] * 6)
        duplicated = frame.set_axis([0, 0, 1, 1, 2, 2])
        self.assertFalse(cycle_energy._columnar_safe(duplicated, duplicated, writes=False))
        self.assertTrue(cycle_energy._columnar_safe(frame, frame, writes=False))
        # A write into a column the frame lacks: the row loop's .at adds it.
        self.assertFalse(cycle_energy._columnar_safe(frame, frame, writes=True))
        candidates = {(1, "charge"): [{"basis": "calculated", "reason": None, "value": 2.0, "capacity": 1.0}]}
        with patch.object(cycle_energy, "_resolve_columnar", side_effect=AssertionError("column-wise")):
            result, _prefix, provenance = cycle_energy.resolve(frame, [], frame, candidates=candidates)
        self.assertEqual(result.energy_efficiency_pct.iloc[0], 50.0)
        self.assertEqual(provenance["charge"][0]["basis"], "calculated")


class SingleSourceStitchTests(unittest.TestCase):
    def stitch(self, cycles):
        loaded = pd.DataFrame({"cycle": cycles, "discharge_capacity_mah": [float(c) for c in cycles]},
                              index=[7 + i for i in range(len(cycles))])
        loaded.attrs["_raw_timestamp_start"] = "2026-01-02T03:04:05"
        before = dict(loaded.attrs)
        result, segments, missing = stitch._stitch_ordered(
            [stitch.CachedSourceRef("h", "nx:1:r8")], lambda _ref: loaded, sort_output=True)
        self.assertEqual(loaded.attrs, before)
        self.assertEqual(missing, [])
        self.assertEqual(len(segments), 1)
        return loaded, result

    def test_one_source_equals_the_concatenated_and_sorted_frame(self):
        for cycles in ([1, 2, 3, 4], [3, 1, 2, 4]):
            with self.subTest(cycles=cycles):
                loaded, result = self.stitch(cycles)
                mapped = stitch.apply_cycle_mapping(loaded, segment=0, source_hash="h",
                    local_labels=[1, 2, 3, 4], cycle_map={1: 1, 2: 2, 3: 3, 4: 4})
                expected = pd.concat([mapped], ignore_index=True).sort_values(
                    ["segment", "source_cycle"], kind="stable").reset_index(drop=True)
                pd.testing.assert_frame_equal(result, expected)
                self.assertIsInstance(result.index, pd.RangeIndex)
                self.assertEqual(result.cycle.tolist(), [1, 2, 3, 4])


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.engine = memory_engine(Base.metadata)
        self.addCleanup(self.engine.dispose)
        self.db = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)()
        self.addCleanup(self.db.close)
        self.cells = [Cell(name=f"c{i}") for i in range(5)]
        self.db.add_all(self.cells)
        self.db.flush()
        self.db.add_all(Test(cell_id=cell.id, name="t") for cell in self.cells)
        self.group = ReplicateGroup(name="g")
        self.db.add(self.group)
        self.db.flush()
        for position, cell in enumerate(reversed(self.cells[2:])):
            self.db.add(ReplicateGroupCell(group_id=self.group.id, cell_id=cell.id, position=position))
        self.db.commit()
        ids = [cell.id for cell in self.cells]
        self.spec = {"computation": {}, "aggregation": {}, "selection": {"entries": [
            {"kind": "cell", "ref_id": ids[0]},
            {"kind": "replicate_group", "ref_id": self.group.id, "label_override": "Group"},
            {"kind": "cell", "ref_id": 999},
            {"kind": "replicate_group", "ref_id": 998},
            {"kind": "cell", "ref_id": ids[0]},
            {"kind": "cell", "ref_id": ids[1], "label_override": "solo"},
            {"kind": "cell", "ref_id": ids[2]},
        ]}}

    def selects(self):
        """Every statement as (SQL, parameters), in order."""
        statements = []
        listener = lambda *args: statements.append((args[2], tuple(args[3])))  # noqa: E731
        event.listen(self.engine, "before_cursor_execute", listener)
        self.addCleanup(event.remove, self.engine, "before_cursor_execute", listener)
        return statements

    def test_selection_loads_each_kind_once_with_unchanged_units(self):
        self.db.expire_all()
        statements = self.selects()
        units, missing = engine.resolve_selection(self.db, self.spec)
        # Groups with their links, then every Cell: one query each, not one per
        # row. A missing reference is still looked up by itself, as before.
        self.assertEqual(len(statements), 5, statements)
        self.assertEqual(sum(" IN " in sql for sql, _ in statements), 3, statements)
        ids = [cell.id for cell in self.cells]
        self.assertEqual(
            [(u["cell"].id, u["label"], u["group_id"], u["group_name"], u["entry_kind"]) for u in units],
            [(ids[0], "c0", None, None, "cell"),
             (ids[4], "c4", self.group.id, "Group", "replicate_group"),
             (ids[3], "c3", self.group.id, "Group", "replicate_group"),
             (ids[2], "c2", self.group.id, "Group", "replicate_group"),
             (ids[1], "solo", None, None, "cell"),
             (ids[2], "c2", None, None, "cell")])
        self.assertEqual(missing, [{"kind": "cell", "ref_id": 999}, {"kind": "replicate_group", "ref_id": 998}])
        # Cells already current are not selected again; only the missing one is.
        statements.clear()
        engine.resolve_selection(self.db, self.spec)
        cell_reads = [parameters for sql, parameters in statements if "FROM cells" in sql]
        self.assertEqual(cell_reads, [(999,), (999,)])

    def test_every_family_compute_walks_the_selection_once(self):
        computes = {
            "cycles": lambda spec: engine.compute(self.db, spec, None),
            "steps": lambda spec: engine.compute_steps(self.db, spec, None),
            "dcir": lambda spec: engine.compute_dcir(self.db, spec, None),
            "time_capacity": lambda spec: engine.compute_time_capacity(self.db, spec, None),
            "chargeability": lambda spec: chargeability.compute(self.db, spec, None),
            "rate_capability": lambda spec: rate_capability.compute(self.db, spec, None),
        }
        spec = {**self.spec, "selection": {"entries": [{"kind": "cell", "ref_id": self.cells[0].id}]}}
        for family, run in computes.items():
            with self.subTest(family=family), patch.object(
                    engine, "resolve_selection", wraps=engine.resolve_selection) as walk:
                run(spec)
                self.assertEqual(walk.call_count, 1)


if __name__ == "__main__":
    unittest.main()
