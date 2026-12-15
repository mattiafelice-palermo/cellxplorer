"""Shared exact phase/capacity transforms for Time/Capacity requests.

The request path and the optional prepared-derived cache must use the same
scientific implementation.  This module intentionally has no cache or ORM
dependencies so it can be used while a canonical raw frame is being
published and while an interactive request is using the exact fallback.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import calc


SECONDS_PER_PLOT_TIME_UNIT = {"s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}


def recorded_cycle_window(cycles: pd.Series, start: int, end: int) -> np.ndarray:
    """Select a chronological cycle window including its uncounted measurements."""
    labels = pd.to_numeric(cycles, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    selected = (labels >= start) & (labels <= end)
    positions = np.flatnonzero(selected)
    if positions.size:
        # Retain the lead-in at the first cycle and the run-out at the last.
        left = 0 if start == 1 else positions[0]
        right = len(labels) if not (labels > end).any() else positions[-1] + 1
        selected[left:right] |= ~(labels[left:right] > 0)
    return selected


PHASE_CODE_REST = 0
PHASE_CODE_CHARGE = 1
PHASE_CODE_DISCHARGE = 2
PHASE_CODE_UNVERIFIED = 3
PHASE_TO_CODE = {
    "rest": PHASE_CODE_REST,
    "charge": PHASE_CODE_CHARGE,
    "discharge": PHASE_CODE_DISCHARGE,
    "unverified": PHASE_CODE_UNVERIFIED,
}
CODE_TO_PHASE = {
    PHASE_CODE_REST: "rest",
    PHASE_CODE_CHARGE: "charge",
    PHASE_CODE_DISCHARGE: "discharge",
    PHASE_CODE_UNVERIFIED: "unverified",
}


@dataclass(frozen=True)
class TimeCapacityTransformNeeds:
    """Minimum exact transforms consumed by one Time/Capacity projection."""

    continuous_time: bool
    phase: bool
    phase_capacity: bool
    specific_capacity: bool
    areal_capacity: bool

    @classmethod
    def for_request(
        cls,
        settings: dict,
        *,
        precision: str,
        compact: bool,
    ) -> "TimeCapacityTransformNeeds":
        # Precision controls rounding/downsampling; compact controls which
        # scientific arrays the caller consumes. A full-precision compact
        # export still needs every selected point and retains the established
        # phase labels, but it must not calculate unrelated capacity transforms
        # for a time-axis voltage export.
        full_response = not compact
        normal_view = settings.get("view") == "voltage_current"
        x_axis = settings.get("x_axis")
        derivative = settings.get("view") in {"dqdv", "dvdq"}
        compact_consecutive_time = (
            compact
            and normal_view
            and x_axis == "time"
            and settings.get("display_mode") == "consecutive"
        )
        capacity_axis = normal_view and x_axis in {
            "capacity_mah",
            "capacity_mah_g",
            "capacity_mah_cm2",
        }
        return cls(
            continuous_time=full_response or (normal_view and x_axis == "time"),
            # The shared transform contract retains phase for the established
            # engine and all alternate display modes. The narrow production
            # worker path applies its stricter consecutive-only omission after
            # resolving this common request shape.
            phase=precision == "full" or not compact_consecutive_time,
            phase_capacity=full_response or derivative or capacity_axis,
            specific_capacity=(
                full_response
                or (derivative and bool(settings.get("derivative_specific")))
                or (normal_view and x_axis == "capacity_mah_g")
            ),
            areal_capacity=full_response or (normal_view and x_axis == "capacity_mah_cm2"),
        )


NATIVE_TIME_COLUMNS = ("mpr_elapsed_time_s", "biologic_mb_time_s")


def continued_source_time(frame: pd.DataFrame, offset: float) -> np.ndarray:
    """Place a complete acquisition block on the Cell clock, preserving measured intervals."""
    names = ("preview_time_s", *NATIVE_TIME_COLUMNS, "total_time_s", "time_s", "record_index")
    column = next((name for name in names if name in frame), None)
    if column is None:
        return np.arange(len(frame), dtype=float) + offset
    values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
    present = np.isfinite(values)
    times = values[present]
    if not len(times):
        return np.arange(len(frame), dtype=float) + offset
    # A reset begins a new acquisition. Keep any real forward gap within the
    # file; the duration of a stop across independent clocks is unknown.
    deltas = np.diff(times)
    if column == "time_s":
        deltas = np.where(deltas < 0, times[1:], deltas)
    coordinates = np.full(len(frame), np.nan)
    coordinates[present] = offset + np.r_[0., np.cumsum(np.maximum(deltas, 0.))]
    return coordinates


def source_clock(frame: pd.DataFrame) -> pd.Series:
    """Choose the recorded Maccor test clock, including in mixed-source Cells."""
    if "maccor_mode" in frame and "total_time_s" in frame:
        return frame["time_s"].where(frame["maccor_mode"].isna(), frame["total_time_s"])
    return frame["time_s"]


def phase_from_raw(frame: pd.DataFrame) -> list[str]:
    """Return charge/discharge/rest per row using the canonical phase rule."""

    n = len(frame)
    if "status" in frame.columns:
        status = frame["status"]
        has_dchg = pd.Series(calc.status_matches(status, "dchg", "discharge"), index=frame.index)
        has_chg = pd.Series(calc.status_matches(status, "chg", "charge"), index=frame.index)
    else:
        has_dchg = pd.Series(False, index=frame.index)
        has_chg = pd.Series(False, index=frame.index)
    if "current_ma" in frame.columns:
        cur = frame["current_ma"].to_numpy(dtype="float64")
    else:
        cur = np.full(n, np.nan)
    with np.errstate(invalid="ignore"):
        is_dchg = has_dchg.to_numpy() | (cur < 0)
        is_chg = ~is_dchg & (has_chg.to_numpy() | (cur > 0))
    # Share the four canonical strings. A fixed-width Unicode array followed by
    # tolist() otherwise creates a separate Python string per acquisition row.
    phases = np.full(n, "rest", dtype=object)
    phases[is_dchg] = "discharge"
    phases[is_chg] = "charge"
    if "status" in frame.columns:
        # The acquisition clock is also valid for GCPL measurements with
        # known phase polarity and unresolved full-cycle boundaries.
        unverified = frame["status"].eq("Unverified").fillna(False).to_numpy(dtype=bool)
        phases[unverified] = "unverified"
    return phases.tolist()


def capacity_phases(frame: pd.DataFrame, phases: list[str]) -> list[str] | np.ndarray:
    """Keep a witnessed Maccor standby on the counter it continues to measure."""
    if "maccor_standby_phase" in frame:
        standby = frame["maccor_standby_phase"]
        return np.where(standby.notna(), standby, np.asarray(phases, dtype=object))
    return phases


def half_cycle_overlap(frame: pd.DataFrame, phases: list[str], values: np.ndarray, *, mirror: bool) -> np.ndarray:
    """Align measured charge/discharge halves. Uncounted halves have only a local origin."""
    direction = np.asarray(phases, dtype=object)
    is_discharge = direction == "discharge"
    rows = np.flatnonzero(is_discharge | (direction == "charge"))
    output = np.full(len(frame), np.nan)
    if not len(rows):
        return output

    cycles = (frame["cycle"].to_numpy(dtype=float, na_value=np.nan)[rows]
              if "cycle" in frame else np.zeros(len(rows)))
    uncounted = ~np.isfinite(cycles) | (cycles <= 0)
    if "display_only_cycle" in frame:
        uncounted |= frame["display_only_cycle"].fillna(False).to_numpy(dtype=bool)[rows]
    discharge = is_discharge[rows]
    cycles[uncounted] = 0
    block_start = np.r_[True, cycles[1:] != cycles[:-1]]
    if uncounted.any():
        # Cycle zero can recur across unrelated files and incomplete executions.
        # Rests can separate steps of a half. A reversal or acquisition break ends it.
        from .exploratory_plotting import break_before

        breaks = direction == "unverified"
        if "segment" in frame:
            source = frame["segment"].to_numpy()
            breaks[1:] |= source[1:] != source[:-1]
        breaks[break_before(frame)] = True
        blocks = np.cumsum(breaks)[rows]
        block_start[1:] |= uncounted[1:] & (blocks[1:] != blocks[:-1])

    # A programmed cycle may reverse several times. Keep adjacent halves in
    # acquisition order inside its label, including discharge-first pairs.
    starts = np.flatnonzero(block_start | np.r_[False, discharge[1:] != discharge[:-1]])
    bounds = np.r_[starts, len(rows)]
    lengths = np.diff(bounds)
    coordinates = np.asarray(values, dtype=float)[rows]
    finite = np.isfinite(coordinates)
    if finite.all():
        origins, ends = coordinates[starts], coordinates[bounds[1:] - 1]
    else:
        # Locate the first and last real reading in each half, including empty halves.
        coordinates[~finite] = np.nan
        present = np.flatnonzero(finite)
        offsets = np.searchsorted(present, bounds)
        measured = np.diff(offsets) > 0
        origins, ends = np.full(len(starts), np.nan), np.full(len(starts), np.nan)
        origins[measured] = coordinates[present[offsets[:-1][measured]]]
        ends[measured] = coordinates[present[offsets[1:][measured] - 1]]
    coordinates -= np.repeat(origins, lengths)
    if mirror:
        half = np.arange(len(starts))
        first_half = np.maximum.accumulate(np.where(block_start[starts], half, 0))
        pair = half - (half - first_half) % 2
        discharge_half = discharge[starts]
        charge_half = ~discharge_half & ~uncounted[starts]
        anchors = np.full(len(half), np.nan)
        anchors[pair[charge_half]] = ends[charge_half] - origins[charge_half]
        np.negative(coordinates, out=coordinates, where=discharge)
        coordinates += np.repeat(np.where(discharge_half, anchors[pair], 0.), lengths)
    output[rows] = coordinates
    return output


def phase_capacity(frame: pd.DataFrame, phases: list[str]) -> np.ndarray:
    """Return exact cumulative phase capacity across counter resets."""

    n = len(frame)
    charge = (
        frame["charge_capacity_mah"].to_numpy(dtype="float64")
        if "charge_capacity_mah" in frame.columns
        else np.full(n, np.nan)
    )
    discharge = (
        frame["discharge_capacity_mah"].to_numpy(dtype="float64")
        if "discharge_capacity_mah" in frame.columns
        else np.full(n, np.nan)
    )
    phase_arr = np.asarray(capacity_phases(frame, phases), dtype=object)
    with np.errstate(invalid="ignore"):
        best = np.where(
            np.isnan(charge),
            discharge,
            np.where(np.isnan(discharge), charge, np.maximum(charge, discharge)),
        )
    raw_cap = np.where(
        (phase_arr == "discharge") & ~np.isnan(discharge),
        discharge,
        np.where((phase_arr == "charge") & ~np.isnan(charge), charge, best),
    )

    cycles = (
        frame["cycle"].to_numpy() if "cycle" in frame.columns else np.zeros(n, dtype="int64")
    )
    columnar = _phase_capacity_columnar(raw_cap, cycles, phase_arr)
    if columnar is not None:
        return columnar
    return _phase_capacity_rows(raw_cap, cycles, phase_arr)


def _phase_capacity_columnar(raw_cap: np.ndarray, cycles: np.ndarray, phase_arr: np.ndarray) -> np.ndarray | None:
    """``_phase_capacity_rows`` without the row loop, or None when unsure.

    A row continues its segment only when ``(cycle, phase)`` equals the
    previous row's under Python tuple equality. Numeric cycles are boxed afresh
    on each access, so a NaN cycle never continues one. Other cycle types and
    non-string phases keep the row loop.
    """
    n = len(raw_cap)
    if n < 2 or cycles.dtype.kind not in "biuf" or cycles.shape != (n,) or phase_arr.shape != (n,):
        return None
    codes, uniques = pd.factorize(phase_arr, use_na_sentinel=True)
    if (codes < 0).any() or not all(type(value) is str for value in uniques):
        return None
    continues = (cycles[1:] == cycles[:-1]) & (codes[1:] == codes[:-1])
    segment = np.concatenate(([0], np.cumsum(~continues)))
    out = raw_cap.copy()
    rows = np.flatnonzero(~np.isnan(raw_cap))
    if not len(rows):
        return out
    values = raw_cap[rows]
    segments = segment[rows]
    with np.errstate(invalid="ignore"):
        resets = np.flatnonzero((segments[1:] == segments[:-1]) & (values[1:] < values[:-1])
                                & (values[1:] < values[:-1] * 0.5)) + 1
    if not len(resets):
        out[rows] = values + 0.0
        return out
    # Add each segment's carries in row order, exactly as the loop does, so
    # every sum rounds the same way. Then each row takes the running carry of
    # the last reset at or before it in its own segment, or 0.0.
    running_after = np.empty(len(resets))
    running, current = 0.0, None
    for index, position in enumerate(resets.tolist()):
        if segments[position] != current:
            running, current = 0.0, segments[position]
        running += values[position - 1]
        running_after[index] = running
    last = np.searchsorted(resets, np.arange(len(values)), side="right") - 1
    reached = last >= 0
    reached[reached] = segments[resets[last[reached]]] == segments[reached]
    carry = np.where(reached, running_after[np.maximum(last, 0)], 0.0)
    out[rows] = values + carry
    return out


def _phase_capacity_rows(raw_cap: np.ndarray, cycles: np.ndarray, phase_arr: np.ndarray) -> np.ndarray:
    n = len(raw_cap)
    out = raw_cap.copy()
    carry = 0.0
    prev_val = np.nan
    prev_key: tuple | None = None
    for i in range(n):
        key = (cycles[i], phase_arr[i])
        val = raw_cap[i]
        if key != prev_key:
            carry = 0.0
            prev_val = np.nan
            prev_key = key
        if not np.isnan(val):
            # A large decrease is a step-counter reset; small noisy decreases
            # remain part of the original counter semantics.
            if not np.isnan(prev_val) and val < prev_val and val < prev_val * 0.5:
                carry += prev_val
            prev_val = val
            out[i] = val + carry
    return out


def consecutive_capacity_display(
    values: np.ndarray,
    phases: list[str] | np.ndarray,
    *,
    reset_ids: list[object] | np.ndarray | None = None,
    initial_offset: float = 0.0,
    capacity_verified: pd.Series | None = None,
) -> np.ndarray:
    """Concatenate capacity progress in acquisition order.

    ``phase_capacity`` is intentionally cycle/phase-local scientific data:
    counters can restart at every active phase.  A consecutive plot needs a
    separate display coordinate, so each contiguous active run is translated
    to the end of the preceding run while preserving its internal shape.
    Neutral rows hold the current coordinate.  Same-direction rows remain in
    one run even when the source step/segment changes; when ``reset_ids`` is
    supplied, a change in the scientific reset identity (normally the global
    cycle) starts a new local-origin segment without resetting the running
    display offset.  Source boundaries that retain the same identity remain
    one segment.

    ``initial_offset`` carries an owner-resolved prefix for bounded
    refinement requests whose selected rows begin after the overview origin.
    It is display-only and never changes the scientific capacity vector.
    """

    source = np.asarray(values, dtype="float64")
    phase_values = np.asarray(phases, dtype=object)
    if source.ndim != 1 or len(source) != len(phase_values):
        raise ValueError("capacity values and phases must be one-dimensional and aligned")
    reset_values = None if reset_ids is None else np.asarray(reset_ids, dtype=object)
    if reset_values is not None and (reset_values.ndim != 1 or len(reset_values) != len(source)):
        raise ValueError("capacity reset identities must be one-dimensional and aligned")
    try:
        offset = float(initial_offset)
    except (TypeError, ValueError):
        offset = 0.0
    if not np.isfinite(offset):
        offset = 0.0

    output = np.full(len(source), np.nan, dtype="float64")
    active_phase: str | None = None
    active_reset_id: object = None
    segment_origin = np.nan
    segment_has_value = False
    segment_base = offset
    segment_last = offset
    for index, (value, phase) in enumerate(zip(source, phase_values, strict=True)):
        phase_name = str(phase)
        if phase_name not in {"charge", "discharge"}:
            # A neutral row does not consume capacity and therefore preserves
            # the last active endpoint, including the initial zero origin.
            if active_phase is not None:
                offset = segment_last
            output[index] = offset
            active_phase = None
            active_reset_id = None
            segment_origin = np.nan
            segment_has_value = False
            continue

        reset_id = None
        if reset_values is not None:
            candidate = reset_values[index]
            try:
                numeric = float(candidate)
            except (TypeError, ValueError):
                numeric = np.nan
            if np.isfinite(numeric) and numeric.is_integer():
                reset_id = int(numeric)
            elif candidate is not None and not (isinstance(candidate, float) and np.isnan(candidate)):
                reset_id = str(candidate)

        reset_boundary = reset_values is not None and active_reset_id != reset_id
        if active_phase != phase_name or reset_boundary:
            if active_phase is not None:
                offset = segment_last
            active_phase = phase_name
            active_reset_id = reset_id
            segment_origin = np.nan
            segment_has_value = False
            segment_base = offset
            segment_last = offset

        if not np.isfinite(value):
            # Preserve the established NaN behavior for an active row with no
            # capacity sample; the next finite sample still starts this same
            # active segment.
            continue
        if not segment_has_value:
            segment_origin = float(value)
            segment_has_value = True
        coordinate = segment_base + float(value) - segment_origin
        output[index] = coordinate
        # Keep the last finite point, rather than a maximum, so small genuine
        # within-segment decreases are not smoothed away at a boundary.
        segment_last = coordinate

    if active_phase is not None:
        offset = segment_last

    if capacity_verified is not None:
        # Neutral rows can hold a known endpoint only for a usable capacity counter.
        output[capacity_verified.eq(False).fillna(False).to_numpy(dtype=bool)] = np.nan
    return output


def encode_phases(phases: list[str]) -> np.ndarray:
    """Encode canonical phase strings into the stable sidecar code mapping."""

    return np.asarray([PHASE_TO_CODE.get(str(value), PHASE_CODE_REST) for value in phases], dtype="int8")


def decode_phases(values: object) -> list[str] | None:
    """Decode and validate prepared phase codes, failing closed on bad data."""

    try:
        numeric = np.asarray(values)
    except (TypeError, ValueError):
        return None
    decoded: list[str] = []
    for value in numeric:
        try:
            integer = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if integer not in CODE_TO_PHASE:
            return None
        decoded.append(CODE_TO_PHASE[integer])
    return decoded
