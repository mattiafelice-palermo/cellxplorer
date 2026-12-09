"""The EC-Lab CV-current comparison script against a synthetic export (Spec 131 Part A).

No real EC-Lab export exists in the repository; parity with EC-Lab itself stays pending until the
owner supplies one. These tests prove the script reads an EC-Lab-shaped text export, aligns it by
record time, counts matched and unmatched intervals per hold, and detects a one-record shift.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import compare_eclab_cv_current as compare_script  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from tests.biologic_mpr_fixture import (  # noqa: E402
    CELL_217_LIKE_HOLDS,
    CELL_217_LIKE_INTERVALS,
    encode_gcpl_log,
    gcpl_cv_hold_rows,
    gcpl_cv_hold_settings,
    write_gcpl_mpr,
)


def _export(rows: list[dict], path: Path, *, shift: int = 0, drop: tuple[int, ...] = (),
            label: str = "<I>/mA", comma: bool = False) -> Path:
    """An EC-Lab-shaped text export of ``rows``: '<I>/mA' is the interval average EC-Lab shows."""
    times = np.array([row["total_time_s"] for row in rows])
    dq = np.array([row["raw_dq_mAh"] for row in rows])
    modes = [row["mode"] for row in rows]
    current = []
    for index, row in enumerate(rows):
        if modes[index] == 2 and index:
            current.append(3600.0 * dq[index] / (times[index] - times[index - 1]))
        else:
            current.append(float(row["control"]) if modes[index] == 1 else 0.0)
    current = np.array(current)
    if shift:
        cv = np.array(modes) == 2
        shifted = np.roll(current, shift)
        current = np.where(cv, shifted, current)
    headers = ["mode", "ox/red", "error", "Ns", "time/s", "control/V/mA", "Ewe/V", "dq/mA.h", label]
    lines = ["EC-Lab ASCII FILE", f"Nb header lines : 4", "", "\t".join(headers)]
    for index, row in enumerate(rows):
        if index in drop:
            continue
        cells = [str(row["mode"]), "1", "0", str(row["ns"]), f"{row['total_time_s']:.7f}",
                 f"{row['control']:.6f}", f"{row['ewe_v']:.6f}", f"{dq[index]:.9e}",
                 f"{current[index]:.9e}"]
        text = "\t".join(cells)
        lines.append(text.replace(".", ",") if comma else text)
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    return path


class CompareEclabCvCurrentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.rows = gcpl_cv_hold_rows(CELL_217_LIKE_HOLDS, interval_s=CELL_217_LIKE_INTERVALS, discharge_rows=0)
        cls.mpr = write_gcpl_mpr(
            cls.root / "cell-217-like.mpr", cls.rows,
            settings_payload=gcpl_cv_hold_settings(len(CELL_217_LIKE_HOLDS), discharge=False),
            log_payload=encode_gcpl_log(ole_timestamp=45000.0), include_log=True,
        )
        cls.cellxplorer = compare_script.cellxplorer_cv_current(cls.mpr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_matching_export_passes_per_hold(self) -> None:
        eclab = compare_script.read_eclab_export(_export(self.rows, self.root / "match.txt"))
        self.assertEqual(eclab["current_label"], "<I>/mA")
        report = compare_script.compare(self.cellxplorer, eclab)
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["holds"]), 10)
        self.assertEqual(report["matched"], 20)
        self.assertEqual(report["unmatched"], 0)
        self.assertLess(report["max_abs_difference_ma"], 1e-9)
        # The CC-to-CV transition record has an EC-Lab value but no derived one.
        self.assertEqual(report["eclab_cv_records_without_derived_value"], 10)
        self.assertAlmostEqual(report["holds"][1]["first_interval"]["eclab_ma"], 0.733, places=9)
        self.assertAlmostEqual(report["holds"][9]["last_interval"]["cellxplorer_ma"], 0.187, places=6)
        self.assertFalse(report["one_record_shift"]["systematic_shift_suspected"])

    def test_one_record_shift_is_detected(self) -> None:
        eclab = compare_script.read_eclab_export(_export(self.rows, self.root / "shift.txt", shift=1))
        report = compare_script.compare(self.cellxplorer, eclab)
        self.assertFalse(report["passed"])
        self.assertTrue(report["one_record_shift"]["systematic_shift_suspected"])
        self.assertEqual(report["one_record_shift"]["better_shift"], "1")

    def test_missing_records_are_counted_unmatched(self) -> None:
        derived_rows = np.flatnonzero(np.isfinite(self.cellxplorer["derived_ma"]))
        eclab = compare_script.read_eclab_export(
            _export(self.rows, self.root / "drop.txt", drop=(int(derived_rows[3]),)))
        report = compare_script.compare(self.cellxplorer, eclab)
        self.assertEqual(report["unmatched"], 1)
        self.assertEqual(report["holds"][1]["unmatched"], 1)
        self.assertFalse(report["passed"])

    def test_units_and_decimal_comma(self) -> None:
        eclab = compare_script.read_eclab_export(
            _export(self.rows, self.root / "comma.txt", comma=True, label="I/mA"))
        self.assertEqual(eclab["current_label"], "I/mA")
        self.assertTrue(compare_script.compare(self.cellxplorer, eclab)["passed"])

    def test_export_without_current_column_is_refused(self) -> None:
        path = self.root / "nocurrent.txt"
        path.write_text("mode\ttime/s\tdq/mA.h\n2\t0.0\t0.0\n", encoding="latin-1")
        with self.assertRaises(compare_script.ExportError):
            compare_script.read_eclab_export(path)
        self.assertEqual(compare_script.main(["--mpr", str(self.mpr), "--eclab", str(path)]), 2)

    def test_main_writes_json(self) -> None:
        out = self.root / "report.json"
        status = compare_script.main([
            "--mpr", str(self.mpr), "--eclab", str(_export(self.rows, self.root / "cli.txt")), "--json", str(out),
        ])
        self.assertEqual(status, 0)
        self.assertIn('"matched": 20', out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
