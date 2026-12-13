"""Time/Capacity values for the MCP tools (Spec 126.9).

``shape_values`` turns the card's own overview result (``time_capacity_compute``) into plain
curves per sample and cycle. Nothing here is a new calculation: every x, voltage, current,
dQ/dV, dV/dQ, charge balance and SOC number is a number the Time/Capacity route returns,
converted only where the card converts (current to mA/cm2 or C-rate, shown time units). The
curves are downsampled to ``max_points`` per series with the engine's own sampler
(``analysis_engine._downsample_indices``), which keeps each narrow excursion.

The overview itself is decimated by the engine (a per-cell point budget, ``display_sampled``), so
cycles can lose most rows or vanish. When any trace is decimated the values are taken from the
engine's full-detail rows instead (the rows an image export uses), so ranges, point counts and
cycles are those of the data; only if even that is out of reach is the result flagged
(``engine_sampled``) and its ranges described as those of the drawn sample.

Library names are data: they appear as text only.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import threading
from collections import OrderedDict
from typing import Any

from . import mcp_cycles
from .lazy_module import LazyModule


def _load_numpy():
    import numpy

    return numpy


# numpy is deferred so importing the app stays light (Spec 031).
np = LazyModule(_load_numpy)

DEFAULT_MAX_POINTS = 2000
MAX_POINTS = 10000
MAX_SERIES = 400
# Per-cell row ceiling of the full-detail recomputation used when the overview was decimated.
EXACT_ROWS_PER_CELL = 3_000_000
# The most points returned over all series of one call (about the app's own overview budget); each
# series gets a fair share of it and ``max_points`` stays the ceiling of one series.
DEFAULT_TOTAL_POINTS = 15000
MAX_TOTAL_POINTS = 200000
MIN_SERIES_POINTS = 4
# Shaped answers kept per data signature, so a repeat call does not recompute the full-detail rows.
_SHAPED_CACHE_SIZE = 6
_shaped_cache: "OrderedDict[str, dict]" = OrderedDict()
_shaped_lock = threading.Lock()
EXACT_FAMILY = "time_capacity_exact"

_CAPACITY_UNITS = {"capacity_mah": "mAh", "capacity_mah_g": "mAh/g", "capacity_mah_cm2": "mAh/cm²"}
_CURRENT_UNITS = {
    "current_ma": ("Current", "mA"),
    "current_density": ("Current density", "mA/cm²"),
    "c_rate": ("C-rate", "C"),
}
# Spec 131 Part A: display-only BioLogic CV current, kept apart from recorded current.
DERIVED_CV_CURRENT_KEY = "derived_cv_current_ma"
DERIVED_CV_CURRENT_LABEL = "CV current, interval average from ΔQ/Δt"
DERIVED_CV_CURRENT_ORIGIN = "cv_interval_average_dq_dt"
DERIVED_CV_CURRENT_NOTE = (
    "derived_cv_current is not recorded by the instrument: inside a BioLogic constant-voltage hold "
    "with no recorded current it is 3600 x dq (mAh) / elapsed time (s) of each record interval, "
    "assigned to the interval's ending record. It is shown on the plot only; no other analysis uses it."
)
_VOLTAGE_LABEL = {
    "voltage": "Voltage",
    "working_potential": "Working-electrode potential",
    "counter_potential": "Counter-electrode potential",
}


def _array(values: Any, length: int) -> np.ndarray:
    """A float array of ``length`` (None and absent values are NaN)."""
    if not isinstance(values, list) or len(values) != length:
        return np.full(length, np.nan)
    return np.array([np.nan if v is None else v for v in values], dtype="float64")


def _out(values: np.ndarray) -> list:
    return [None if not math.isfinite(v) else float(v) for v in values]


def _range(values: np.ndarray) -> dict | None:
    finite = values[np.isfinite(values)]
    if not finite.size:
        return None
    return {"min": float(finite.min()), "max": float(finite.max())}


def x_axis_info(settings: Any) -> tuple[str, str]:
    """``(label, unit)`` of the horizontal axis for the view and axis (the card's axis titles)."""
    if settings.view == "dqdv":
        return "Voltage", "V"
    if settings.view == "dvdq":
        return ("Specific capacity", "mAh/g") if settings.derivative_specific else ("Capacity", "mAh")
    if settings.view == "charge_balance":
        if settings.x_axis == "capacity_mah":
            return "Charge throughput", "mAh"
        return "Test time", settings.time_unit
    if settings.x_axis in _CAPACITY_UNITS:
        label = {"capacity_mah": "Capacity", "capacity_mah_g": "Specific capacity", "capacity_mah_cm2": "Areal capacity"}
        return label[settings.x_axis], _CAPACITY_UNITS[settings.x_axis]
    if settings.display_mode != "consecutive":
        return "Time", settings.time_unit
    if settings.time_reference == "test_start":
        return "Test time", settings.time_unit
    return "Time from the first selected cycle", settings.time_unit


def _hidden(trace: dict, spec: dict, settings: Any) -> bool:
    from .mcp_families import cell_hidden

    selection = spec.get("selection") or {}
    group_id = trace.get("group_id")
    context = (
        {"cell_id": trace["cell_id"], "entry_kind": "replicate_group", "entry_ref_id": group_id}
        if group_id is not None
        else {"cell_id": trace["cell_id"], "entry_kind": "cell", "entry_ref_id": trace["cell_id"]}
    )
    if cell_hidden(selection, trace["cell_id"], [context]):
        return True
    hidden = set((spec.get("presentation") or {}).get("hidden_series_ids") or [])
    key = f"g{group_id}" if group_id else f"c{trace['cell_id']}"
    # With several voltage channels the card hides a channel at a time (``key|channel``).
    return len(settings.voltage_channels) == 1 and f"time_capacity:{key}" in hidden


def _current(raw: np.ndarray, kind: str, trace: dict, settings: Any, missing: set[str]) -> np.ndarray:
    area = settings.electrode_area_cm2 or trace.get("electrode_area_cm2")
    nominal = trace.get("nominal_capacity_mah")
    if kind == "current_density":
        if area and area > 0:
            return raw / area
        missing.add("current_density needs an electrode area")
        return np.full(len(raw), np.nan)
    if kind == "c_rate":
        if nominal and nominal > 0:
            return raw / nominal
        missing.add("c_rate needs a nominal capacity")
        return np.full(len(raw), np.nan)
    return raw


def _thin(take: np.ndarray, max_points: int, primary: np.ndarray | None = None) -> np.ndarray:
    """A hard cap: the sampler can overshoot its budget by a few rows.

    Each bucket of the sample keeps its two ends and the rows holding the smallest and largest
    finite ``primary`` value, so an excursion survives even on a curve dense with NaN.
    """
    if len(take) <= max_points:
        return take
    buckets = max_points // 4
    if primary is not None and buckets >= 1:
        values = primary[take]
        edges = np.linspace(0, len(take), buckets + 1).astype("int64")
        keep: set[int] = set()
        for low, high in zip(edges[:-1], edges[1:]):
            if high <= low:
                continue
            keep.update((int(low), int(high) - 1))
            finite = np.flatnonzero(np.isfinite(values[low:high]))
            if finite.size:
                segment = values[low:high][finite]
                keep.update((int(low + finite[np.argmin(segment)]), int(low + finite[np.argmax(segment)])))
        if len(keep) <= max_points:
            return take[np.array(sorted(keep), dtype="int64")]
    keep_rows = np.unique(np.linspace(0, len(take) - 1, max_points).astype("int64"))
    return take[keep_rows]


def _hold_end_rows(derived: np.ndarray | None) -> np.ndarray:
    """The final row of each uninterrupted run of derived CV current values."""
    if derived is None:
        return np.array([], dtype="int64")
    rows = np.flatnonzero(np.isfinite(derived))
    if not rows.size:
        return rows.astype("int64")
    return rows[np.r_[np.flatnonzero(np.diff(rows) != 1), len(rows) - 1]].astype("int64")


def downsample_with_hold_ends(
    columns: list[np.ndarray],
    max_points: int,
    primary: np.ndarray,
    derived: np.ndarray | None,
) -> tuple[np.ndarray, int, int]:
    """``downsample`` that also keeps each derived CV hold's final row (Spec 131 A, review M3).

    Hold ends take at most half of ``max_points``; when more holds than that exist, an
    even spread of them is kept. The rest of the allowance is the unchanged min/max envelope
    sample, so voltage and constant-current rows are never crowded out. Returns the rows to
    keep, the hold ends kept and the hold ends there are.
    """
    take = downsample(columns, max_points, primary)
    ends = _hold_end_rows(derived)
    if not ends.size or len(take) >= len(primary):
        return take, int(ends.size), int(ends.size)
    share = max(1, max_points // 2)
    kept = ends
    if len(ends) > share:
        kept = ends[np.unique(np.linspace(0, len(ends) - 1, share).astype("int64"))]
    merged = np.union1d(take, kept).astype("int64")
    if len(merged) > max_points:
        envelope = downsample(columns, max(1, max_points - len(kept)), primary)
        merged = np.union1d(envelope, kept).astype("int64")
    return merged, int(len(kept)), int(ends.size)


def downsample(columns: list[np.ndarray], max_points: int, primary: np.ndarray) -> np.ndarray:
    """Row indices to keep: all of them, or the engine's envelope sample of at most ``max_points``."""
    from . import analysis_engine as engine

    length = len(primary)
    if length <= max_points:
        return np.arange(length, dtype="int64")
    visible = np.isfinite(primary)
    take = engine._downsample_indices(length, max_points, visible, columns)
    return _thin(np.asarray(take, dtype="int64"), max_points, primary)


def _groups(trace: dict, length: int, by_phase: bool) -> list[tuple[Any, str | None, np.ndarray]]:
    """Row groups per cycle (and phase for derivatives), in order of first appearance.

    Vectorised (one sort over the trace) so a trace of millions of rows is not a Python loop.
    """
    cycles = trace.get("cycle") or []
    phases = trace.get("phase") or []
    if length == 0:
        return []
    cyc = np.array([-1e18 if (c is None or c != c) else c for c in cycles[:length]], dtype="float64")
    if len(cyc) < length:
        cyc = np.concatenate([cyc, np.full(length - len(cyc), -1e18)])
    _unique, cycle_code = np.unique(cyc, return_inverse=True)
    cycle_code = cycle_code.astype("int64").ravel()
    if by_phase:
        codes: dict[Any, int] = {}
        phase_code = np.array(
            [codes.setdefault(phases[i] if i < len(phases) else None, len(codes)) for i in range(length)],
            dtype="int64",
        )
        key = cycle_code * (len(codes) + 1) + phase_code
    else:
        key = cycle_code
    _keys, first, inverse = np.unique(key, return_index=True, return_inverse=True)
    inverse = inverse.astype("int64").ravel()
    rows_sorted = np.argsort(inverse, kind="stable")
    bounds = np.cumsum(np.bincount(inverse, minlength=len(first)))[:-1]
    pieces = np.split(rows_sorted, bounds)
    out = []
    for group in np.argsort(first, kind="stable"):
        row0 = int(first[group])
        out.append(
            (
                cycles[row0],
                (phases[row0] if by_phase and row0 < len(phases) else None),
                pieces[int(group)].astype("int64"),
            )
        )
    return out


def allocate_points(sizes: list[int], max_points: int, total: int) -> list[int]:
    """Points each series may keep: its own ceiling, or a fair share when all would exceed ``total``."""
    ceilings = [max(0, min(int(size), max_points)) for size in sizes]
    if sum(ceilings) <= total:
        return ceilings
    allotted = [0] * len(ceilings)
    remaining = total
    order = sorted(range(len(ceilings)), key=lambda i: (ceilings[i], i))
    for position, index in enumerate(order):
        share = remaining // (len(order) - position)
        allotted[index] = min(ceilings[index], max(share, MIN_SERIES_POINTS))
        remaining -= allotted[index]
    return allotted


def _span(trace: dict, cycle: Any) -> list[float] | None:
    spans = trace.get("display_cycle_spans") or {}
    return spans.get(str(int(cycle))) if isinstance(cycle, (int, float)) and cycle is not None else None


def _cycle_facts(settings: Any, trace: dict, cycle: Any, x: np.ndarray) -> dict:
    """Exact extent of the cycle on the x axis; its duration, or the capacity it spans where x is capacity.

    On the consecutive capacity axis every cycle starts where the previous one ended, so the width
    of the span is the capacity passed in the cycle (charge and discharge both add to it); the
    right-hand end alone is the running total since the first selected cycle and is not reported.
    """
    span = _span(trace, cycle)
    x_range = {"min": span[0], "max": span[1]} if span else _range(x)
    facts: dict[str, Any] = {"x_range": x_range}
    if x_range is None or settings.view != "voltage_current" or settings.display_mode != "consecutive":
        return facts
    if settings.x_axis == "time":
        facts["duration"] = {"value": x_range["max"] - x_range["min"], "unit": settings.time_unit}
    else:
        facts["capacity_span"] = {"value": x_range["max"] - x_range["min"], "unit": _CAPACITY_UNITS[settings.x_axis]}
    return facts


def _soc_basis(trace: dict, settings: Any) -> dict:
    reference = settings.balance.references.get(str(trace["cell_id"]))
    start = trace.get("balance_start_soc_pct")
    capacity = trace.get("balance_reference_mah")
    return {
        "calibrated": start is not None and capacity is not None,
        "start_soc_pct": start,
        "capacity_at_100_pct_mah": capacity,
        "basis": (reference.basis if reference is not None else None),
    }


def compute_exact(db: Any, spec: dict, progress: Any = None) -> dict:
    """The engine's undecimated rows for ``spec`` (the rows of an image export), with progress.

    Same calculation as ``time_capacity_compute.compute_figure_result`` (scientific spec, canonical
    guard, figure rows) but ``progress`` may report and stop it. Never cached by the engine.
    """
    from . import analysis_refresh, time_capacity_compute

    revision = analysis_refresh.require_current(db, spec)
    engine = time_capacity_compute._engine()
    scientific = time_capacity_compute.scientific_spec(spec)
    context = engine.build_analysis_request_context(db, scientific, None, use_current_versions=False)
    detail = engine.canonical_cycling_capability(db, scientific, request_context=context)
    if detail is not None:
        raise engine.CanonicalCyclingUnavailable(detail)
    result = engine.compute_time_capacity(
        db,
        scientific,
        None,
        precision="standard",
        compact=True,
        request_context=context,
        display_x_range=None,
        display_max_points=EXACT_ROWS_PER_CELL,
        progress=progress,
    )
    analysis_refresh.require_complete(result)
    analysis_refresh.require_current(db, spec, revision)
    return result


def _full_detail_traces(db: Any, spec: dict) -> list[dict] | None:
    """The engine's undecimated traces for ``spec`` or ``None`` when they cannot be had.

    Runs through the call's calculation path (progress, cancellation); a cancelled call or a call
    that must wait propagates, any other failure leaves the flagged decimated overview.
    """
    from . import mcp_calc_jobs, mcp_calls

    if db is None:
        return None
    try:
        result = mcp_calc_jobs.run_inline(db, EXACT_FAMILY, spec)
    except (mcp_calls.CallCancelled, mcp_calc_jobs.StillCalculating):
        raise
    except Exception:  # noqa: BLE001 - the decimated overview is still a truthful, flagged answer
        return None
    traces = result.get("cell_traces")
    return traces if isinstance(traces, list) else None


def _cache_key(result: dict, spec: dict, settings: Any, max_points: int, total_points: int) -> str | None:
    signature = result.get("data_signature")
    if not signature:
        return None
    blob = json.dumps(
        {
            "s": signature,
            "selection": spec.get("selection"),
            # Everything the engine computes from (cycle window, view, references), not only the tool settings.
            "computation": spec.get("computation"),
            "hidden": (spec.get("presentation") or {}).get("hidden_series_ids"),
            "settings": repr(settings),
            "p": max_points,
            "t": total_points,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def shape_values(
    result: dict,
    spec: dict,
    settings: Any,
    max_points: int = DEFAULT_MAX_POINTS,
    db: Any = None,
    max_total_points: int = DEFAULT_TOTAL_POINTS,
) -> dict:
    """Plain curves of a Time/Capacity overview result as the plot card would draw them.

    When the engine decimated the overview and ``db`` is given, per-cycle facts come from the
    full-detail rows (the image export's); without ``db`` the result is flagged as a sample. A
    repeat call for the same data and settings is answered from a small cache.
    """
    max_points = max(2, min(int(max_points), MAX_POINTS))
    total_points = max(2, min(int(max_total_points), MAX_TOTAL_POINTS))
    # Only answer-sized results are cached: a large export's curves would hold tens of MB (Review 5).
    cacheable = db is not None and total_points <= DEFAULT_TOTAL_POINTS
    key = _cache_key(result, spec, settings, max_points, total_points) if cacheable else None
    if key is not None:
        with _shaped_lock:
            hit = _shaped_cache.get(key)
            if hit is not None:
                _shaped_cache.move_to_end(key)
                # Badges are never cached: they follow source availability (outside the data
                # signature) and the current "Hide real names" setting (Review 4, R4-F1/F2).
                return {**copy.deepcopy(hit), "badges": mcp_cycles.plain_badges(result)}
    out = _shape(result, spec, settings, max_points, db, total_points)
    unavailable = out.pop("exact_unavailable", False)
    if key is not None and not unavailable:
        with _shaped_lock:
            _shaped_cache[key] = copy.deepcopy({k: v for k, v in out.items() if k != "badges"})
            while len(_shaped_cache) > _SHAPED_CACHE_SIZE:
                _shaped_cache.popitem(last=False)
    return out


def clear_cache() -> None:
    with _shaped_lock:
        _shaped_cache.clear()


def _shape(result: dict, spec: dict, settings: Any, max_points: int, db: Any, total_points: int) -> dict:
    exact_unavailable = False
    if any(trace.get("display_sampled") for trace in result.get("cell_traces", [])):
        full = _full_detail_traces(db, spec)
        if full is not None:
            result = {**result, "cell_traces": full}
        else:
            exact_unavailable = True
    engine_sampled = any(trace.get("display_sampled") for trace in result.get("cell_traces", []))
    view = settings.view
    balance = view == "charge_balance"
    derivative = view in ("dqdv", "dvdq")
    x_label, x_unit = x_axis_info(settings)
    channels = list(settings.voltage_channels) if view == "voltage_current" else ["voltage"]
    cells: list[dict] = []
    hidden = 0
    missing: set[str] = set()
    total = 0
    any_downsampled = False
    derived_used = False
    derived_panels_used: set[str] = set()
    hold_ends_kept = 0
    hold_ends_total = 0
    soc = settings.balance.unit == "soc"

    def arrays(trace: dict, length: int) -> dict[str, Any]:
        """The trace's columns for this view, built once and shared by sizing and shaping."""
        out: dict[str, Any] = {}
        if derivative:
            out["x_all"] = _array(trace.get("derivative_x"), length)
            out["y_all"] = _array(trace.get("derivative_y"), length)
        else:
            out["x_all"] = _array(trace.get("display_x"), length)
        if view == "voltage_current":
            by_channel = trace.get("voltage_v_by_channel") or {}
            out["voltages"] = {
                channel: _array(by_channel.get(channel) if len(channels) > 1 else trace.get("voltage_v"), length)
                for channel in channels
            }
        elif balance:
            out["primary"] = _array(trace.get(("estimated_soc_pct" if soc else "charge_balance_mah")), length)
            out["voltage"] = _array(trace.get("voltage_v"), length) if settings.balance.show_voltage else None
        return out

    def current_columns(trace: dict, length: int) -> dict[str, Any]:
        """Current columns, built only for a trace that returns series (its notes describe it)."""
        out = {"current": _current(_array(trace.get("current_ma"), length), settings.current_left, trace, settings, missing)}
        if settings.current_right != "none":
            out["current_right"] = _current(
                _array(trace.get("current_ma"), length), settings.current_right, trace, settings, missing
            )
        derived = trace.get(DERIVED_CV_CURRENT_KEY)
        if isinstance(derived, list):
            derived_raw = _array(derived, length)
            if np.isfinite(derived_raw).any():
                out["derived_cv_current"] = _current(derived_raw, settings.current_left, trace, settings, missing)
                if settings.current_right != "none":
                    out["derived_cv_current_right"] = _current(
                        derived_raw, settings.current_right, trace, settings, missing
                    )
        return out

    def returned_size(cols: dict[str, Any], rows: Any) -> int | None:
        """Points a group would return before thinning, or ``None`` when it returns no series."""
        if derivative:
            x, y = cols["x_all"][rows], cols["y_all"][rows]
            if not (np.isfinite(x).any() and np.isfinite(y).any()):
                return None
            return int((np.isfinite(x) & np.isfinite(y)).sum())
        if balance:
            return int(len(rows)) if np.isfinite(cols["primary"][rows]).any() else None
        if not any(np.isfinite(values[rows]).any() for values in cols["voltages"].values()):
            return None
        return int(len(rows))

    # The budget is shared over exactly the series that will be returned (after the finite filter
    # and the series cap), by their returned sizes (Review 5, R5-F1); rest phases and empty
    # derivative phases take no share and do not shift later series onto the floor. The same pass
    # counts every returnable series, so the cap is reported only when something is left out, with
    # how much (Review 6, R6-F1/F2), and a trace that returns nothing keeps no arrays (R6-F4).
    plans: list[tuple[dict, int, list, dict]] = []
    returned_sizes: list[int] = []
    returnable = 0
    for trace in result.get("cell_traces", []):
        length = len(trace.get("cycle") or [])
        if length == 0:
            continue
        if _hidden(trace, spec, settings):
            hidden += 1
            continue
        groups = _groups(trace, length, derivative)
        cols = arrays(trace, length)
        returns = False
        for _cycle, _phase, rows in groups:
            size = returned_size(cols, rows)
            if size is None:
                continue
            returnable += 1
            if len(returned_sizes) < MAX_SERIES:
                returned_sizes.append(size)
                returns = True
        if returns:
            plans.append((trace, length, groups, cols))
    capped = returnable > MAX_SERIES
    allotment = allocate_points(returned_sizes, max_points, total_points)
    budget_thinned = sum(min(size, max_points) for size in returned_sizes) > total_points
    for trace, length, groups, cols in plans:
        cycle_series: list[dict] = []
        x_all = cols["x_all"]
        y_all = cols.get("y_all")
        voltages = cols.get("voltages", {})
        currents = current_columns(trace, length) if view == "voltage_current" else {}
        cut = False
        primary = cols.get("primary")
        voltage = cols.get("voltage")
        for cycle, phase, rows in groups:
            if total >= MAX_SERIES:
                # Only a group that would have been returned makes this cell cut (Review 7, R7-F1).
                if returned_size(cols, rows) is not None:
                    cut = True
                    break
                continue
            # ``total`` counts returned series, the same order the allotment was made in.
            series_points = allotment[total] if total < len(allotment) else MIN_SERIES_POINTS
            x = x_all[rows]
            entry: dict[str, Any] = {"cycle": cycle}
            if derivative:
                if phase is not None:
                    entry["phase"] = phase
                y = y_all[rows]
                if not (np.isfinite(x).any() and np.isfinite(y).any()):
                    continue
                keep = np.isfinite(x) & np.isfinite(y)
                x, y = x[keep], y[keep]
                take = downsample([x, y], series_points, y)
                entry.update(
                    n_source_points=int(len(x)),
                    x=_out(x[take]),
                    y=_out(y[take]),
                    x_range=_range(x),
                    y_range=_range(y),
                )
            elif balance:
                y = primary[rows]
                if not np.isfinite(y).any():
                    continue
                columns = [y] + ([voltage[rows]] if voltage is not None else [])
                take = downsample(columns, series_points, y)
                entry.update(
                    n_source_points=int(len(rows)),
                    x=_out(x[take]),
                    balance=_out(y[take]),
                    balance_range=_range(y),
                    **_cycle_facts(settings, trace, cycle, x),
                )
                if voltage is not None:
                    entry["voltage_v"] = _out(voltage[rows][take])
                    entry["voltage_range"] = _range(voltage[rows])
            else:
                v = {channel: values[rows] for channel, values in voltages.items()}
                c = {name: values[rows] for name, values in currents.items()}
                if not any(np.isfinite(values).any() for values in v.values()):
                    continue
                primary_voltage = next(iter(v.values()))
                # Review round 2 (L4): each panel's derived values stand on their
                # own (a C-rate left panel with no nominal capacity converts to
                # nothing, while a right panel in mA still has them), and the
                # hold ends are those of whichever panel has the value.
                c = {
                    name: values for name, values in c.items()
                    if not name.startswith("derived_cv_current") or np.isfinite(values).any()
                }
                derived_panels = [c[name] for name in ("derived_cv_current", "derived_cv_current_right") if name in c]
                hold_values = None
                if derived_panels:
                    hold_values = derived_panels[0]
                    for values in derived_panels[1:]:
                        hold_values = np.where(np.isfinite(hold_values), hold_values, values)
                take, ends_kept, ends_total = downsample_with_hold_ends(
                    [*v.values(), *c.values()], series_points, primary_voltage, hold_values,
                )
                hold_ends_kept += ends_kept
                hold_ends_total += ends_total
                derived_panels_used.update(name for name in c if name.startswith("derived_cv_current"))
                derived_used |= bool(derived_panels)
                entry.update(n_source_points=int(len(rows)), x=_out(x[take]))
                if len(channels) > 1:
                    entry["voltage_v_by_channel"] = {channel: _out(values[take]) for channel, values in v.items()}
                else:
                    entry["voltage_v"] = _out(primary_voltage[take])
                for name, values in c.items():
                    entry[name] = _out(values[take])
                entry.update(_cycle_facts(settings, trace, cycle, x))
                entry["voltage_range"] = {
                    channel: _range(values) for channel, values in v.items()
                } if len(channels) > 1 else _range(primary_voltage)
            entry["n_points"] = len(take)
            entry["downsampled"] = bool(len(take) < entry["n_source_points"]) or bool(trace.get("display_sampled"))
            if trace.get("display_sampled"):
                entry["engine_sampled"] = True
            any_downsampled |= entry["downsampled"]
            cycle_series.append(entry)
            total += 1
        if cycle_series:
            if not derivative and not cut:
                present = {str(int(entry["cycle"])) for entry in cycle_series if entry["cycle"] is not None}
                absent = sorted(
                    int(key) for key in (trace.get("display_cycle_spans") or {}) if key not in present
                )
            else:
                absent = []
            item: dict[str, Any] = {
                "cell": {"id": trace["cell_id"], "name": trace["cell_name"]},
                "label": trace.get("label"),
                "series": cycle_series,
            }
            if absent:
                item["cycles_without_values"] = absent
            if trace.get("group_name"):
                item["group"] = {"id": trace.get("group_id"), "name": trace["group_name"]}
            if balance:
                item["soc_basis"] = _soc_basis(trace, settings)
            cells.append(item)
    y_meta: dict[str, Any]
    if view == "voltage_current":
        y_meta = {
            "voltage": [{"channel": c, "label": _VOLTAGE_LABEL[c], "unit": "V"} for c in channels],
            "current": dict(zip(("label", "unit"), _CURRENT_UNITS[settings.current_left])),
        }
        if settings.current_right != "none":
            y_meta["current_right"] = dict(zip(("label", "unit"), _CURRENT_UNITS[settings.current_right]))
        if "derived_cv_current" in derived_panels_used:
            y_meta["derived_cv_current"] = {
                "label": DERIVED_CV_CURRENT_LABEL,
                "unit": _CURRENT_UNITS[settings.current_left][1],
                "origin": DERIVED_CV_CURRENT_ORIGIN,
            }
        if "derived_cv_current_right" in derived_panels_used:
            if settings.current_right != "none":
                y_meta["derived_cv_current_right"] = {
                    "label": DERIVED_CV_CURRENT_LABEL,
                    "unit": _CURRENT_UNITS[settings.current_right][1],
                    "origin": DERIVED_CV_CURRENT_ORIGIN,
                }
    elif view == "dqdv":
        y_meta = {"label": "dQ/dV", "unit": "mAh/g/V" if settings.derivative_specific else "mAh/V"}
    elif view == "dvdq":
        y_meta = {"label": "dV/dQ", "unit": "V/(mAh/g)" if settings.derivative_specific else "V/mAh"}
    else:
        soc = settings.balance.unit == "soc"
        y_meta = {"label": "Estimated SOC" if soc else "Charge balance", "unit": "%" if soc else "mAh"}
    out: dict[str, Any] = {
        "view": view,
        "x": {"label": x_label, "unit": x_unit},
        "y": y_meta,
        "max_points": max_points,
        "cells": cells,
        "badges": mcp_cycles.plain_badges(result),
        "downsampled": any_downsampled or engine_sampled,
        "max_total_points": total_points,
    }
    if budget_thinned:
        out["total_budget_applied"] = True
    if engine_sampled:
        out["engine_sampled"] = True
    if derivative:
        out["smoothing_window"] = settings.smoothing_window
        out["derivative_phase"] = settings.derivative_phase
        out["derivative_specific"] = settings.derivative_specific
    if hidden:
        out["hidden_by_analysis"] = hidden
    notes: list[str] = []
    if engine_sampled:
        notes.append(
            "The app itself draws this overview from a decimated sample of the rows (its point budget per sample), "
            "and the full-detail rows were not available: n_source_points, voltage_range, balance_range and "
            "y_range describe that sample, not every recorded row, and some cycles may be missing or "
            "reduced to few points (see cycles_without_values). x_range and duration are exact. Use fewer "
            "cycles (cycle_start and cycle_end) or fewer samples to get more of each curve; max_points cannot "
            "lift the app's own sampling."
        )
    if any(item.get("cycles_without_values") for item in cells):
        notes.append("cycles_without_values lists cycles the data has but that carry no values to return here.")
    if any_downsampled:
        notes.append(
            f"Curves are downsampled to at most {max_points} points per series (the app's min/max envelope "
            "sampler keeps every narrow excursion). For more detail use fewer cycles (cycles, or cycle_start "
            f"and cycle_end), fewer samples, or a larger max_points (at most {MAX_POINTS}); ranges and "
            "n_source_points are those of the full-detail rows."
        )
    if budget_thinned:
        notes.append(
            f"The curves together are limited to {total_points} points (max_total_points, at most "
            f"{MAX_TOTAL_POINTS}), so each series got a share of that budget (total_budget_applied); ranges "
            "and n_source_points are still those of the full-detail rows. For more detail per curve use fewer "
            "cycles or samples, or raise max_total_points."
        )
    if capped:
        out["series_capped"] = True
        out["series_omitted"] = returnable - MAX_SERIES
        out["series_cap_advice"] = cap_advice(settings)
        notes.append(
            f"Only the first {MAX_SERIES} of {returnable} series are returned (series_capped). "
            + out["series_cap_advice"]
        )
    if derived_used:
        notes.append(DERIVED_CV_CURRENT_NOTE)
        if hold_ends_kept < hold_ends_total:
            out["cv_hold_ends"] = {"kept": hold_ends_kept, "total": hold_ends_total}
            notes.append(
                f"Only {hold_ends_kept} of the {hold_ends_total} CV holds keep their final current value "
                "here: hold ends may take at most half of each series' points, so an even spread of them "
                "is kept (cv_hold_ends). For every hold's final value raise max_points or ask for fewer cycles."
            )
    if missing:
        notes.append("Some values are empty: " + "; ".join(sorted(missing)) + ".")
    if exact_unavailable:
        out["exact_unavailable"] = True
    if notes:
        out["note"] = " ".join(notes)
    return out


def cap_advice(settings: Any) -> str:
    """How to bring a capped answer under ``MAX_SERIES`` with these settings (Review 7, R7-F2/F3)."""
    per = "one per sample, cycle and phase" if settings.view in ("dqdv", "dvdq") else "one per sample and cycle"
    window = "a cycle window (cycle_start and cycle_end, or cycles)"
    if (
        settings.view == "voltage_current"
        and settings.x_axis == "time"
        and settings.display_mode == "consecutive"
        and settings.time_reference == "test_start"
    ):
        narrow = (
            "These settings are Continuous time, where every cycle is used and the cycle window is "
            f"ignored: set time_reference to selected_range and {window}, or use fewer samples."
        )
    else:
        narrow = f"Use {window} with fewer cycles, or fewer samples."
    return f"At most {MAX_SERIES} series ({per}) are returned. {narrow}"


def values_summary(shaped: dict, n_samples: int) -> str:
    series = sum(len(cell["series"]) for cell in shaped["cells"])
    label = {
        "voltage_current": "voltage and current",
        "dqdv": "dQ/dV",
        "dvdq": "dV/dQ",
        "charge_balance": "charge balance",
    }[shaped["view"]]
    return f"Time/Capacity {label}: {series} series for {n_samples} sample(s)."
