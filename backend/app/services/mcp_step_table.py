"""The step table and the shared test clock for the MCP bridge (Spec 126.16).

``get_step_table`` returns one row per recorded step of the chosen cycles. Rows come from the
cell's stitched record, so a multi-source cell numbers cycles and steps exactly as the app does
(``stitch`` owns that; nothing here re-stitches). Only the needed cycles are read when the
indexed raw layout is available (``time_capacity_path``); otherwise the whole stitched record is
read, as every other analysis does. Nothing runs unless a tool call asks.

The test clock (``test_clock_s``) places every row on the cell's continuous clock with the rule
the Time/Capacity "consecutive" axis uses (``time_capacity_derived.continued_source_time`` per
source, a reset of the source clock continuing after the previous source's last time). The raw data
file uses the same function, so a step's ``start_time_h`` and the file's ``test_time_s`` agree.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterator, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from . import mcp_access, mcp_calls
from .lazy_module import LazyModule
from .mcp_cycles import ToolInputError, _Strict


def _load_numpy():
    import numpy

    return numpy


def _load_pandas():
    import pandas

    return pandas


np = LazyModule(_load_numpy)  # keep the science stack out of application start-up
pd = LazyModule(_load_pandas)

MAX_CELLS = 4
MAX_ROWS = 2000
# Cycles looked at per call, matching steps or not, so a narrow step_kinds filter cannot scan a whole record.
MAX_SCAN_CYCLES = 500
# Cycles read per indexed request, which bounds memory while the table fills up.
CYCLE_CHUNK = 25
STEP_KINDS = ("charge", "discharge", "rest", "other")
TIME_COLUMNS = ("preview_time_s", "mpr_elapsed_time_s", "biologic_mb_time_s", "total_time_s", "time_s", "record_index")
STEP_COLUMNS = (
    "cycle",
    "step",
    "step_index",
    "status",
    "time_s",
    "voltage_v",
    "current_ma",
    "charge_capacity_mah",
    "discharge_capacity_mah",
    "charge_energy_mwh",
    "discharge_energy_mwh",
    *TIME_COLUMNS,
)
_MODE_TOKENS = {"cccv": "CCCV", "cc": "CC", "cv": "CV", "cp": "CP", "ocv": "OCV", "pulse": "pulse"}
_REST_WORDS = ("rest", "ocv", "pause", "wait")


# ----------------------------------------------------------------- the clock


def _time_column(frame: pd.DataFrame) -> str | None:  # the column time_capacity_derived.continued_source_time uses
    return next((name for name in TIME_COLUMNS if name in frame), None)


def segment_codes(frame: pd.DataFrame) -> np.ndarray:
    if "segment" in frame:
        return pd.to_numeric(frame["segment"], errors="coerce").fillna(-1).to_numpy(dtype="int64")
    return np.zeros(len(frame), dtype="int64")


def test_clock_s(frame: pd.DataFrame, facts: dict[int, tuple[float, float]] | None = None) -> np.ndarray:
    """Seconds on the cell's continuous clock for every row of a stitched frame.

    ``facts`` (``time_capacity_path.consecutive_time_cycle_facts``) anchor a partial frame that does
    not start at the beginning of the record: each source's first loaded cycle sits at the
    coordinate the index recorded for it. Without facts the frame must be the whole record, and the
    clock is built from the first row.
    """
    from .time_capacity_derived import continued_source_time

    n = len(frame)
    clock = np.full(n, np.nan)
    if not n:
        return clock
    segments = segment_codes(frame)
    column = _time_column(frame)
    cycles = pd.to_numeric(frame["cycle"], errors="coerce").to_numpy(dtype="float64") if "cycle" in frame else None
    # Only the clock column is needed: a copy of the whole frame per source is never made.
    times = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype="float64") if column is not None else None
    running = 0.0
    previous_last: float | None = None
    for segment in pd.unique(segments):
        positions = np.flatnonzero(segments == segment)
        if times is None:
            part = pd.DataFrame(index=range(len(positions)))
        else:
            part = pd.DataFrame({column: times[positions]})
        relative = continued_source_time(part, 0.0)
        if facts and cycles is not None:
            first_cycle = cycles[positions[0]]
            anchor = facts.get(int(first_cycle)) if np.isfinite(first_cycle) else None
            if anchor is not None:
                clock[positions] = relative + float(anchor[0])
                continue
        if column is None:
            clock[positions] = relative
            continue
        raw = times[positions]
        finite = np.flatnonzero(np.isfinite(raw) & np.isfinite(relative))
        if not len(finite):
            clock[positions] = relative + running
            continue
        first_raw, last_raw = float(raw[finite[0]]), float(raw[finite[-1]])
        if previous_last is not None and first_raw < previous_last:
            running += previous_last
        clock[positions] = relative + first_raw + running
        running += float(relative[finite[-1]]) + first_raw - last_raw
        previous_last = last_raw
    return clock


def step_start_s(frame: pd.DataFrame, clock: np.ndarray, first: int) -> float:
    """Clock second at which the step whose first row is ``first`` began (row clock minus its own step time)."""
    elapsed = 0.0
    if "time_s" in frame:
        value = pd.to_numeric(frame["time_s"].iloc[first : first + 1], errors="coerce").to_numpy(dtype="float64")
        if len(value) and np.isfinite(value[0]):
            elapsed = float(value[0])
    return float(clock[first]) - elapsed


# ---------------------------------------------------------- row classification


def row_kinds(frame: pd.DataFrame) -> np.ndarray:
    """``charge``/``discharge``/``rest``/``other`` per row, by the app's phase rule (status, then current sign)."""
    from .time_capacity_derived import phase_from_raw

    kinds = np.array(phase_from_raw(frame), dtype=object)
    if "current_ma" in frame and "status" in frame:
        current = pd.to_numeric(frame["current_ma"], errors="coerce").to_numpy(dtype="float64")
        status = frame["status"].astype("string").fillna("").str.lower()
        restlike = status.str.contains("|".join(_REST_WORDS), regex=True).to_numpy(dtype=bool)
        other = (kinds == "rest") & ~np.isfinite(current) & ~restlike
        kinds[other] = "other"
    # Only the four documented kinds leave this module ("unverified" and anything else is "other").
    kinds[~np.isin(kinds, STEP_KINDS)] = "other"
    return kinds


def row_modes(status: pd.Series) -> np.ndarray:
    """``CC``/``CV``/``CCCV``/``CP``/``OCV``/``pulse`` per row where the status names one, else None."""
    cache: dict[str, Any] = {}
    out = np.empty(len(status), dtype=object)
    for index, text in enumerate(status.astype("string").fillna("").tolist()):
        if text not in cache:
            tokens = [t for t in re.split(r"[^a-z]+", text.lower()) if t]
            cache[text] = next((_MODE_TOKENS[t] for t in tokens if t in _MODE_TOKENS), None)
        out[index] = cache[text]
    return out


def _finite(value: float | None) -> float | None:
    return float(value) if value is not None and math.isfinite(float(value)) else None


def _weighted(values: np.ndarray, elapsed: np.ndarray) -> float | None:
    """Time-weighted mean of ``values`` sampled at step times ``elapsed`` (the first sample covers the time since the step began)."""
    ok = np.isfinite(values)
    if not ok.any():
        return None
    if np.isfinite(elapsed).all() and len(elapsed):
        weights = np.diff(np.r_[0.0, elapsed])
        weights = np.where(weights > 0, weights, 0.0)
        weights = np.where(ok, weights, 0.0)
        if weights.sum() > 0:
            return float(np.sum(np.where(ok, values, 0.0) * weights) / weights.sum())
    return float(np.mean(values[ok]))


def _step_delta(values: np.ndarray) -> float | None:
    finite = values[np.isfinite(values)]
    return _finite(max(0.0, float(finite.max() - finite.min()))) if len(finite) else None


def build_steps(
    frame: pd.DataFrame,
    clock: np.ndarray,
    nominal_mah: float | None,
    *,
    cycles: set[int] | None = None,
    kinds_wanted: set[str] | None = None,
    limit: int | None = None,
) -> Iterator[dict]:
    """One dict per recorded step of ``frame`` in time order; stops after ``limit`` rows."""
    n = len(frame)
    if not n:
        return
    cycle = pd.to_numeric(frame["cycle"], errors="coerce").to_numpy(dtype="float64")
    step = pd.to_numeric(frame["step"], errors="coerce").to_numpy(dtype="float64") if "step" in frame else np.zeros(n)
    segments = segment_codes(frame)
    keep = np.isfinite(cycle)
    if "display_only_cycle" in frame:
        keep &= ~frame["display_only_cycle"].fillna(False).astype(bool).to_numpy()
    if cycles is not None:
        keep &= np.isin(cycle, list(cycles))
    change = np.r_[
        True,
        (segments[1:] != segments[:-1]) | (cycle[1:] != cycle[:-1]) | ~(step[1:] == step[:-1]),
    ]
    starts = np.flatnonzero(change)
    ends = np.r_[starts[1:], n]
    kinds = row_kinds(frame)
    modes = row_modes(frame["status"]) if "status" in frame else np.full(n, None, dtype=object)
    elapsed_all = pd.to_numeric(frame["time_s"], errors="coerce").to_numpy(dtype="float64") if "time_s" in frame else np.full(n, np.nan)
    voltage = pd.to_numeric(frame["voltage_v"], errors="coerce").to_numpy(dtype="float64") if "voltage_v" in frame else np.full(n, np.nan)
    current = pd.to_numeric(frame["current_ma"], errors="coerce").to_numpy(dtype="float64") if "current_ma" in frame else np.full(n, np.nan)
    step_index = pd.to_numeric(frame["step_index"], errors="coerce").to_numpy(dtype="float64") if "step_index" in frame else np.full(n, np.nan)

    def column(name: str) -> np.ndarray | None:
        return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype="float64") if name in frame else None

    charge_q, discharge_q = column("charge_capacity_mah"), column("discharge_capacity_mah")
    charge_e, discharge_e = column("charge_energy_mwh"), column("discharge_energy_mwh")
    produced = 0
    for begin, end in zip(starts, ends):
        if not keep[begin]:
            continue
        sl = slice(begin, end)
        counts: dict[str, int] = {}
        for value in kinds[sl]:
            counts[value] = counts.get(value, 0) + 1
        kind = max(counts, key=lambda k: (counts[k], k == "rest"))
        if kinds_wanted is not None and kind not in kinds_wanted:
            continue
        elapsed = elapsed_all[sl]
        finite_elapsed = elapsed[np.isfinite(elapsed)]
        if len(finite_elapsed):
            duration = float(finite_elapsed.max())
        else:
            duration = float(clock[end - 1] - clock[begin]) if np.isfinite(clock[end - 1]) and np.isfinite(clock[begin]) else 0.0
        start = step_start_s(frame, clock, begin)
        amps = current[sl]
        mean_current = _weighted(amps, elapsed)
        mean_abs = _weighted(np.abs(amps), elapsed)
        row: dict[str, Any] = {
            "cycle": int(cycle[begin]),
            "step_index": int(step_index[begin]) if np.isfinite(step_index[begin]) else None,
            "kind": kind,
        }
        mode = modes[begin]
        if mode:
            row["mode"] = mode
        row["start_time_h"] = _finite(start / 3600.0) if math.isfinite(start) else None
        row["duration_s"] = _finite(duration)
        row["start_voltage_v"] = _finite(voltage[begin])
        row["end_voltage_v"] = _finite(voltage[end - 1])
        row["mean_current_ma"] = _finite(mean_current)
        finite_amps = np.abs(amps[np.isfinite(amps)])
        row["max_abs_current_ma"] = _finite(finite_amps.max()) if len(finite_amps) else None
        if nominal_mah and nominal_mah > 0 and mean_abs is not None:
            row["c_rate"] = _finite(mean_abs / nominal_mah)
        capacity = {"charge": charge_q, "discharge": discharge_q}.get(kind)
        energy = {"charge": charge_e, "discharge": discharge_e}.get(kind)
        if kind == "rest":
            row["capacity_mah"] = 0.0
            if charge_e is not None or discharge_e is not None:
                row["energy_mwh"] = 0.0
        else:
            # The app's per-step rule (calc.phase_total, step_blocks._sum_step_capacity): max - min,
            # right whether the counter resets at each step or keeps counting across steps.
            if capacity is not None and np.isfinite(capacity[sl]).any():
                row["capacity_mah"] = _step_delta(capacity[sl])
            if energy is not None and np.isfinite(energy[sl]).any():
                row["energy_mwh"] = _step_delta(energy[sl])
        yield row
        produced += 1
        if limit is not None and produced >= limit:
            return


# -------------------------------------------------------------------- loading


def _source_refs(cell) -> list:
    from . import analysis_engine as engine

    files = [link.file for link in engine.ordered_cell_source_links(cell)]
    return engine.current_source_refs(files)


NOT_READY = (
    "Some of this cell's cached data is not ready. Open the cell in CellXplorer so it is prepared, "
    "then ask again."
)


def iter_cell_frames(
    cell, cycle_start: int, cycle_end: int | None
) -> Iterator[tuple[pd.DataFrame, np.ndarray, set[int]]]:
    """``(frame, clock_s, cycles in it)`` for the requested cycles, in chunks when the index allows.

    Reads only the needed cycles through the Time/Capacity indexed layout; any unavailable index
    falls back to the whole stitched record, which is then returned as one frame.
    """
    from . import stitch, time_capacity_path

    refs = _source_refs(cell)
    if not refs:
        raise ToolInputError("This cell has no source files.")
    plan = time_capacity_path.build_time_capacity_stitch_plan(refs)
    facts = time_capacity_path.consecutive_time_cycle_facts(plan) if plan.path == "indexed" else {}
    if plan.path == "indexed" and plan.complete and facts:
        requested = list(
            time_capacity_path.requested_global_cycles(
                plan, explicit_cycles=(), cycle_start=cycle_start, cycle_end=cycle_end
            )
        )
        available = {
            name for source in plan.sources for name in source.index.get("raw_column_names", ())
        }
        columns = [name for name in STEP_COLUMNS if name in available]
        resume_from: int | None = None
        for offset in range(0, len(requested), CYCLE_CHUNK):
            chunk = requested[offset : offset + CYCLE_CHUNK]
            frame = time_capacity_path.load_indexed_time_capacity_raw(plan, chunk, requested_columns=columns)
            if frame is None:
                # The index became unreadable: the rest comes from the whole stitched record.
                resume_from = chunk[0]
                break
            yield frame, test_clock_s(frame, facts), set(chunk)
        if resume_from is None:
            return
        cycle_start = max(cycle_start, resume_from)
    raw, _segments, missing = stitch.stitch_raw(refs)
    if missing:
        raise ToolInputError(NOT_READY)
    clock = test_clock_s(raw)
    cycle = pd.to_numeric(raw["cycle"], errors="coerce")
    wanted = cycle.ge(cycle_start) & cycle.notna()
    if cycle_end is not None:
        wanted &= cycle.le(cycle_end)
    yield raw, clock, {int(c) for c in cycle[wanted].unique()}


# ------------------------------------------------------------------ the tool


class StepTableInput(_Strict):
    cell_ids: list[int] = Field(min_length=1, max_length=MAX_CELLS, description=f"1-{MAX_CELLS} cell IDs.")
    cycle_start: int = Field(1, ge=1, description="First cycle, as the app numbers cycles.")
    cycle_end: int | None = Field(None, ge=1, description="Last cycle; omit for the last recorded cycle.")
    step_kinds: list[Literal["charge", "discharge", "rest", "other"]] | None = Field(
        None, min_length=1, max_length=4, description="Only steps of these kinds; omit for all."
    )


COLUMN_DOCS = {
    "cycle": "Cycle number as the app numbers it (multi-source cells are numbered across the whole chain).",
    "step_index": "Protocol step number.",
    "kind": "charge, discharge, rest or other, by the app's phase rule.",
    "mode": "CC, CV, CCCV, CP, OCV or pulse where the source records it; absent otherwise.",
    "start_time_h": "Hours from the start of the test (the cell's continuous clock).",
    "duration_s": "Seconds the step lasted.",
    "start_voltage_v": "Voltage at the first record of the step.",
    "end_voltage_v": "Voltage at the last record of the step.",
    "mean_current_ma": "Time-weighted mean current in mA (charge positive, discharge negative).",
    "max_abs_current_ma": "Largest absolute current in mA.",
    "c_rate": "Mean absolute current divided by the cell's nominal capacity; absent without a nominal capacity.",
    "capacity_mah": "Capacity of the step in mAh (0 for a rest).",
    "energy_mwh": "Energy of the step in mWh where recorded.",
}


def _get_step_table(db: Session, args: StepTableInput) -> dict:
    from ..models import Cell
    from . import analysis_engine as engine

    if len(set(args.cell_ids)) != len(args.cell_ids):
        raise ToolInputError("cell_ids must be distinct.")
    if args.cycle_end is not None and args.cycle_end < args.cycle_start:
        raise ToolInputError(f"cycle_end ({args.cycle_end}) is before cycle_start ({args.cycle_start}).")
    access = mcp_access.current()
    cells = []
    for cell_id in args.cell_ids:
        cell = db.get(Cell, cell_id)
        if cell is None:
            raise ToolInputError(f"No cell with ID {cell_id}.")
        cells.append(cell)
    wanted = set(args.step_kinds) if args.step_kinds else None
    remaining = MAX_ROWS
    scan_left = MAX_SCAN_CYCLES
    truncated = False
    first_missing: dict | None = None
    blocks: list[dict] = []
    call = mcp_calls.current()
    for cell in cells:
        nominal = engine.cell_nominal_capacity_mah(cell)
        name = access.display("cell", cell.id, cell.name)
        block: dict[str, Any] = {
            "cell_id": cell.id,
            "name": name,
            "nominal_capacity_mah": nominal,
            "note": (
                f"c_rate uses this cell's nominal capacity of {nominal:g} mAh."
                if nominal
                else "This cell has no nominal capacity, so c_rate is absent."
            ),
            "rows": [],
            "truncated": False,
        }
        blocks.append(block)
        if truncated:
            # An earlier cell used up the rows or the scan: this one was not read at all.
            block["truncated"] = True
            block["first_cycle_not_returned"] = args.cycle_start
            block["n_rows"] = 0
            continue
        done = False
        for frame, clock, cycles in iter_cell_frames(cell, args.cycle_start, args.cycle_end):
            if call is not None:
                call.check()  # a cancelled call stops between chunks
            ordered = sorted(cycles)
            allowed = set(ordered[:scan_left])
            scan_left -= len(allowed)
            for row in build_steps(frame, clock, nominal, cycles=allowed, kinds_wanted=wanted, limit=remaining + 1):
                if remaining <= 0:
                    # One row beyond the limit proves there is more; its cycle is the first not returned.
                    truncated = True
                    first_missing = {"cell_id": cell.id, "cycle": row["cycle"]}
                    done = True
                    break
                block["rows"].append(row)
                remaining -= 1
            if done:
                break
            if len(allowed) < len(ordered):
                # The scan bound stopped here (cycles with no matching step count too).
                truncated = True
                first_missing = {"cell_id": cell.id, "cycle": ordered[len(allowed)]}
                break
        block["n_rows"] = len(block["rows"])
        if truncated:
            block["truncated"] = True
            block["first_cycle_not_returned"] = first_missing["cycle"] if first_missing else args.cycle_start
    if truncated and first_missing is not None:
        for block in blocks:
            if block["cell_id"] == first_missing["cell_id"] and block["rows"] and block["rows"][-1]["cycle"] == first_missing["cycle"]:
                # The cut fell inside this cycle: return only whole cycles, so the cycle named below is wholly absent.
                kept = [r for r in block["rows"] if r["cycle"] != first_missing["cycle"]]
                if kept or len(block["rows"]) < MAX_ROWS:
                    block["rows"] = kept
                    block["n_rows"] = len(kept)
    total = sum(block["n_rows"] for block in blocks)
    result: dict[str, Any] = {
        "summary": (
            f"{total} step row(s) for {len(blocks)} cell(s), cycles {args.cycle_start}-{args.cycle_end or 'last'}."
            + (
                f" Truncated (at most {MAX_ROWS} rows and {MAX_SCAN_CYCLES} cycles per call); "
                f"ask again from cycle {first_missing['cycle']}"
                + (f" of cell {first_missing['cell_id']}" if len(blocks) > 1 else "")
                + "."
                if truncated and first_missing
                else ""
            )
        ),
        "cells": blocks,
        "truncated": truncated,
        "first_cycle_not_returned": first_missing if truncated else None,
        "columns": COLUMN_DOCS,
    }
    return result


def _describe(args: StepTableInput) -> str:
    return f"Read the step table of {len(args.cell_ids)} cell{'' if len(args.cell_ids) == 1 else 's'}"


STEP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_step_table",
        "category": "work",
        "read_only": False,
        "describe": _describe,
        "description": (
            f"One row per recorded step of 1-{MAX_CELLS} cells' chosen cycles, in time order: cycle, step_index, "
            "kind (charge, discharge, rest, other), mode (CC, CV, CCCV, CP, OCV, pulse where recorded), start_time_h, "
            "duration_s, start and end voltage, mean and maximum absolute current, c_rate (mean |current| over the "
            "cell's nominal capacity; absent without one), capacity_mah and energy_mwh. Calculated from the stitched "
            f"record, so multi-source cells number cycles and steps as the app does. At most {MAX_ROWS} rows per call, "
            "cut at a cycle boundary, and at most "
            f"{MAX_SCAN_CYCLES} cycles looked at: truncated and first_cycle_not_returned say where to continue."
        ),
        "input_model": StepTableInput,
        "handler": _get_step_table,
    }
]
