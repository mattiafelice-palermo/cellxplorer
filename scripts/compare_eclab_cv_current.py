"""Compare CellXplorer's BioLogic CV current with an EC-Lab text export (Spec 131 Part A).

CellXplorer derives the current inside a GCPL constant-voltage hold, where the MPR records no
current, as the signed interval average ``3600 * dq (mA.h) / elapsed (s)``, assigned to the
interval's ending record (``biologic_gcpl.derived_cv_current_ma``). This script reads the same
``.mpr`` read-only through the production adapter, reads an EC-Lab text export of that file, aligns
the two by recorded time and compares every derived interval, per hold:

* matched and unmatched counts (a derived interval with no EC-Lab current at the same record, and
  EC-Lab CV records that CellXplorer leaves without a value, such as the CC-to-CV transition);
* the maximum absolute current difference, the transition into CV (each hold's first derived
  interval) and each hold's last interval reported separately;
* a one-record shift check: the same comparison with the EC-Lab column moved one record earlier
  and one later. A shifted alignment that fits clearly better reveals a systematic offset.

The EC-Lab export needed (one per source file; for a restarted Cell, one per ``.mpr``):

* In EC-Lab, open the original ``.mpr`` and use *Export as text* (``.mpt``/``.txt``), all records,
  no averaging or decimation, tab separated.
* Columns: ``mode``, ``Ns``, ``time/s``, ``dq/mA.h`` and the current variable the researcher
  sees in the CV phase, with its exact EC-Lab label and unit, typically ``<I>/mA`` (or ``I/mA``).
  ``control/V/mA`` and ``Ewe/V`` are useful but optional.
* Precision: ``time/s`` with at least 6 decimals (cell 217's last intervals are about 0.0002 s;
  4 decimals would quantise them by 25 %), ``dq/mA.h`` and the current in full or scientific
  notation with at least 6 significant digits.
* Record the EC-Lab version and the export settings (variables, decimal separator, header lines)
  next to the file: the tolerance below assumes them.

Usage::

    python scripts\\compare_eclab_cv_current.py --mpr <source.mpr> --eclab <export.txt> [--json out.json]

The source and the export are only read. The script runs the adapter in a temporary data folder
and never touches a real CellXplorer library. Exit status 0 means every matched interval is within
the tolerance and no hold has unmatched derived intervals; 1 means a difference was found; 2 means
the inputs could not be read.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Iterable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]

_CURRENT_UNITS = {"a": 1000.0, "ma": 1.0, "ua": 1e-3, "µa": 1e-3, "μa": 1e-3, "na": 1e-6}
_CURRENT_LABEL = re.compile(r"^\s*(<\s*i\s*>|i)\s*/\s*(a|ma|ua|µa|μa|na)\s*$", re.IGNORECASE)
_TIME_LABEL = re.compile(r"^\s*time\s*/\s*s\s*$", re.IGNORECASE)
_DQ_LABEL = re.compile(r"^\s*d\s*q\s*/\s*ma\.?h\s*$", re.IGNORECASE)
_MODE_LABEL = re.compile(r"^\s*mode\s*$", re.IGNORECASE)
_NS_LABEL = re.compile(r"^\s*ns\s*$", re.IGNORECASE)
_HEADER_LINES = re.compile(r"Nb\s+header\s+lines\s*:\s*(\d+)", re.IGNORECASE)


class ExportError(ValueError):
    """The EC-Lab export cannot be read as needed."""


def _number(text: str) -> float:
    value = text.strip().replace(",", ".")
    if not value:
        return math.nan
    try:
        return float(value)
    except ValueError:
        return math.nan


def _decimals(text: str) -> int | None:
    value = text.strip().replace(",", ".")
    if "e" in value.lower():
        mantissa, _, exponent = value.lower().partition("e")
        digits = len(mantissa.partition(".")[2])
        try:
            return digits - int(exponent)
        except ValueError:
            return None
    if "." in value:
        return len(value.partition(".")[2])
    return 0 if value else None


def read_eclab_export(path: str | Path) -> dict[str, Any]:
    """Read the columns this comparison needs from an EC-Lab text export.

    Returns times (s), current (mA, converted from its labelled unit), dq (mA.h, when present),
    mode and Ns (when present), the current column's label and the smallest number of decimals
    seen in the current column (to justify the tolerance).
    """

    lines = Path(path).read_text(encoding="latin-1").splitlines()
    if not lines:
        raise ExportError("the export is empty")
    header_index = 0
    for line in lines[:5]:
        match = _HEADER_LINES.search(line)
        if match:
            header_index = int(match.group(1)) - 1
            break
    if header_index >= len(lines):
        raise ExportError("the export's header line count is beyond the file")
    headers = [name.strip() for name in lines[header_index].split("\t")]

    def find(pattern: re.Pattern[str]) -> int | None:
        return next((index for index, name in enumerate(headers) if pattern.match(name)), None)

    time_column, current_column = find(_TIME_LABEL), find(_CURRENT_LABEL)
    if time_column is None:
        raise ExportError("no 'time/s' column")
    if current_column is None:
        raise ExportError("no current column labelled '<I>/mA' or 'I/mA' (or another current unit)")
    unit = _CURRENT_LABEL.match(headers[current_column]).group(2).lower()
    scale = _CURRENT_UNITS[unit]
    dq_column, mode_column, ns_column = find(_DQ_LABEL), find(_MODE_LABEL), find(_NS_LABEL)
    times, current, dq, mode, ns = [], [], [], [], []
    decimals: int | None = None
    for line in lines[header_index + 1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) <= max(time_column, current_column):
            continue
        times.append(_number(cells[time_column]))
        current.append(_number(cells[current_column]) * scale)
        places = _decimals(cells[current_column])
        if places is not None:
            decimals = places if decimals is None else min(decimals, places)
        dq.append(_number(cells[dq_column]) if dq_column is not None and dq_column < len(cells) else math.nan)
        mode.append(_number(cells[mode_column]) if mode_column is not None and mode_column < len(cells) else math.nan)
        ns.append(_number(cells[ns_column]) if ns_column is not None and ns_column < len(cells) else math.nan)
    if not times:
        raise ExportError("the export has no data rows")
    return {
        "time_s": np.asarray(times, dtype=float),
        "current_ma": np.asarray(current, dtype=float),
        "dq_mah": np.asarray(dq, dtype=float),
        "mode": np.asarray(mode, dtype=float),
        "ns": np.asarray(ns, dtype=float),
        "current_label": headers[current_column],
        "current_decimals": decimals,
    }


def cellxplorer_cv_current(mpr_path: str | Path) -> dict[str, np.ndarray]:
    """The adapter's recorded time and derived CV current for one ``.mpr``, read-only."""

    # Always a disposable data folder, whatever CELLXPLORER_DATA says (it only matters if the
    # backend is not imported yet; the adapter itself writes nothing).
    if "app.config" not in sys.modules:
        os.environ["CELLXPLORER_DATA"] = tempfile.mkdtemp(prefix="cellxplorer-eclab-compare-")
    sys.path.insert(0, str(ROOT / "backend"))
    from app.services import biologic_gcpl, canonical_cycling  # noqa: E402

    frame = biologic_gcpl.parse_timeseries(mpr_path)
    column = canonical_cycling.DERIVED_CV_CURRENT_COLUMN
    derived = (frame[column].to_numpy(dtype=float) if column in frame.columns
               else np.full(len(frame), np.nan))
    return {"time_s": frame["total_time_s"].to_numpy(dtype=float), "derived_ma": derived,
            "record_index": frame["record_index"].to_numpy()}


def _holds(derived: np.ndarray) -> list[np.ndarray]:
    rows = np.flatnonzero(np.isfinite(derived))
    if not rows.size:
        return []
    return np.split(rows, np.flatnonzero(np.diff(rows) != 1) + 1)


def _align(cx_time: np.ndarray, ec_time: np.ndarray, tolerance_s: float) -> np.ndarray:
    """EC-Lab row for each CellXplorer row at the same recorded time, or -1."""
    order = np.argsort(ec_time, kind="stable")
    sorted_time = ec_time[order]
    position = np.clip(np.searchsorted(sorted_time, cx_time), 1, max(1, len(sorted_time) - 1))
    left, right = sorted_time[position - 1], sorted_time[np.minimum(position, len(sorted_time) - 1)]
    nearest = np.where(np.abs(cx_time - left) <= np.abs(cx_time - right), position - 1, position)
    nearest = np.minimum(nearest, len(sorted_time) - 1)
    matched = np.abs(sorted_time[nearest] - cx_time) <= tolerance_s
    return np.where(matched, order[nearest], -1)


def _max_abs(values: Iterable[float]) -> float | None:
    finite = [abs(value) for value in values if math.isfinite(value)]
    return max(finite) if finite else None


def compare(
    cellxplorer: dict[str, np.ndarray],
    eclab: dict[str, Any],
    *,
    time_tolerance_s: float = 2e-5,
    current_tolerance_ma: float | None = None,
) -> dict[str, Any]:
    """Per-hold and per-interval comparison of derived CV current with the EC-Lab column."""

    decimals = eclab.get("current_decimals")
    if current_tolerance_ma is None:
        # Half a unit in the export's last current digit, plus a relative 1e-4 for EC-Lab's own
        # float32 storage of the averaged current.
        current_tolerance_ma = 0.5 * 10.0 ** (-(decimals if decimals is not None else 6))
    derived = cellxplorer["derived_ma"]

    def within(difference: float, reference: float) -> bool:
        return abs(difference) <= current_tolerance_ma + 1e-4 * abs(reference)

    agreeing = {-1: 0, 0: 0, 1: 0}
    to_eclab = _align(cellxplorer["time_s"], eclab["time_s"], time_tolerance_s)
    ec_current = eclab["current_ma"]
    holds = []
    all_diffs: dict[int, list[float]] = {-1: [], 0: [], 1: []}
    out_of_tolerance = 0
    unmatched_total = 0
    for number, rows in enumerate(_holds(derived), start=1):
        diffs: dict[int, list[float]] = {-1: [], 0: [], 1: []}
        unmatched = 0
        for row in rows:
            target = to_eclab[row]
            if target < 0 or not math.isfinite(ec_current[target]):
                unmatched += 1
                continue
            for shift in (-1, 0, 1):
                other = target + shift
                if 0 <= other < len(ec_current) and math.isfinite(ec_current[other]):
                    diffs[shift].append(float(derived[row] - ec_current[other]))
                    agreeing[shift] += within(diffs[shift][-1], ec_current[other])
            if not within(diffs[0][-1], ec_current[target]):
                out_of_tolerance += 1
        for shift in diffs:
            all_diffs[shift].extend(diffs[shift])
        unmatched_total += unmatched

        def at(row: int) -> dict[str, Any]:
            target = to_eclab[row]
            value = float(ec_current[target]) if target >= 0 else None
            return {"record_index": int(cellxplorer["record_index"][row]),
                    "time_s": float(cellxplorer["time_s"][row]),
                    "cellxplorer_ma": float(derived[row]), "eclab_ma": value,
                    "difference_ma": None if value is None or not math.isfinite(value)
                    else float(derived[row]) - value}

        holds.append({
            "hold": number, "intervals": int(len(rows)), "matched": int(len(rows) - unmatched),
            "unmatched": int(unmatched), "max_abs_difference_ma": _max_abs(diffs[0]),
            "first_interval": at(int(rows[0])), "last_interval": at(int(rows[-1])),
        })
    # EC-Lab CV records CellXplorer leaves without a value (the transition record, gaps).
    matched_rows = {int(to_eclab[row]) for rows in _holds(derived) for row in rows if to_eclab[row] >= 0}
    cv_rows = np.flatnonzero((eclab["mode"] == 2) & np.isfinite(ec_current))
    eclab_only = int(sum(1 for row in cv_rows if int(row) not in matched_rows))
    shift_max = {str(shift): _max_abs(values) for shift, values in all_diffs.items()}
    zero = shift_max["0"]
    # A shift is suspected when moving the EC-Lab column by one record makes clearly more of the
    # matched intervals agree within the tolerance than the unshifted alignment does.
    better = [str(shift) for shift in (-1, 1)
              if agreeing[shift] > agreeing[0] and agreeing[shift] >= max(1, len(all_diffs[shift])) // 2]
    return {
        "current_label": eclab.get("current_label"),
        "current_decimals": decimals,
        "time_tolerance_s": time_tolerance_s,
        "current_tolerance_ma": current_tolerance_ma,
        "holds": holds,
        "derived_intervals": int(sum(hold["intervals"] for hold in holds)),
        "matched": int(sum(hold["matched"] for hold in holds)),
        "unmatched": int(unmatched_total),
        "eclab_cv_records_without_derived_value": eclab_only,
        "max_abs_difference_ma": zero,
        "out_of_tolerance": int(out_of_tolerance),
        "one_record_shift": {
            "max_abs_difference_ma": shift_max,
            "intervals_within_tolerance": {str(shift): int(count) for shift, count in agreeing.items()},
            "systematic_shift_suspected": bool(better),
            "better_shift": better[0] if better else None,
        },
        "passed": bool(holds) and out_of_tolerance == 0 and unmatched_total == 0 and not better,
    }


def _print_report(report: dict[str, Any]) -> None:
    print(f"EC-Lab current column: {report['current_label']} "
          f"({report['current_decimals']} decimals; tolerance {report['current_tolerance_ma']:.3g} mA)")
    print(f"{'hold':>4} {'intervals':>9} {'matched':>7} {'unmatched':>9} {'max |diff| mA':>14} "
          f"{'first CX/EC mA':>22} {'last CX/EC mA':>22}")
    for hold in report["holds"]:
        first, last = hold["first_interval"], hold["last_interval"]

        def pair(item: dict[str, Any]) -> str:
            eclab = "-" if item["eclab_ma"] is None else f"{item['eclab_ma']:.6g}"
            return f"{item['cellxplorer_ma']:.6g}/{eclab}"

        maximum = "-" if hold["max_abs_difference_ma"] is None else f"{hold['max_abs_difference_ma']:.3g}"
        print(f"{hold['hold']:>4} {hold['intervals']:>9} {hold['matched']:>7} {hold['unmatched']:>9} "
              f"{maximum:>14} {pair(first):>22} {pair(last):>22}")
    shift = report["one_record_shift"]
    print(f"matched {report['matched']} of {report['derived_intervals']} derived intervals; "
          f"unmatched {report['unmatched']}; EC-Lab CV records without a derived value "
          f"{report['eclab_cv_records_without_derived_value']}")
    print(f"max |difference| {report['max_abs_difference_ma']}; shift -1/0/+1: "
          f"{shift['max_abs_difference_ma']}; systematic shift suspected: {shift['systematic_shift_suspected']}")
    print("PASS" if report["passed"] else "DIFFERENCES FOUND")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mpr", required=True, help="the original BioLogic .mpr (read only)")
    parser.add_argument("--eclab", required=True, help="EC-Lab text export of the same file")
    parser.add_argument("--json", help="also write the report as JSON here")
    parser.add_argument("--time-tolerance-s", type=float, default=2e-5)
    parser.add_argument("--current-tolerance-ma", type=float, default=None)
    args = parser.parse_args(argv)
    try:
        eclab = read_eclab_export(args.eclab)
        cellxplorer = cellxplorer_cv_current(args.mpr)
    except (OSError, ExportError, ValueError) as exc:
        print(f"Cannot compare: {exc}", file=sys.stderr)
        return 2
    report = compare(cellxplorer, eclab, time_tolerance_s=args.time_tolerance_s,
                     current_tolerance_ma=args.current_tolerance_ma)
    _print_report(report)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
