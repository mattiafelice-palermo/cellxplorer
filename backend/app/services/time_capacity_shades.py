"""Full-Cell domains and row-aligned quantities for Time/Capacity line colours."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import canonical_cycling, time_capacity_derived


def requested_quantities(spec: dict) -> list[str]:
    presentation = spec.get("presentation") or {}
    scoped = (presentation.get("plot_styles") or {}).get("time_capacity")
    style = scoped if isinstance(scoped, dict) else presentation.get("plot_style") or {}
    overrides = style.get("series_overrides") or {}
    if not any(isinstance(s, dict) and s.get("shades") for s in overrides.values()):
        return []
    cfg = (spec.get("computation") or {}).get("time_capacity") or {}
    view = cfg.get("view", "voltage_current")
    channels = cfg.get("voltage_channels") or []
    suffixes = set(channels) if view == "voltage_current" and len(channels) > 1 else {""}
    if view == "charge_balance" and (cfg.get("balance") or {}).get("show_voltage"):
        suffixes.add("balance_voltage")
    if cfg.get("stacked") and view in {"voltage_current", "charge_balance"}:
        left = cfg.get("current_left") or "current_ma"
        suffixes.add("current_left|" + ("current_ma" if view == "charge_balance" else left))
        if view == "voltage_current" and cfg.get("current_right") not in {None, "none"}:
            suffixes.add("current_right|" + cfg["current_right"])
    selected = {
        ("g" if entry.get("kind") == "replicate_group" else "c") + str(entry.get("ref_id"))
        for entry in (spec.get("selection") or {}).get("entries", [])
    }
    drivers = set()
    for key, override in overrides.items():
        source, _, suffix = key.partition("|")
        if source not in selected or suffix not in suffixes:
            continue
        shade = override.get("shades") if isinstance(override, dict) else None
        if isinstance(shade, dict) and shade.get("enabled") is True:
            driver = shade.get("quantity", "cycle")
            if isinstance(driver, str) and 0 < len(driver) <= 128:
                drivers.add(driver)
    return sorted(drivers)


VOLTAGES = canonical_cycling.VOLTAGE_QUANTITIES
TIME_DIVISORS = {"time_s": 1, "time_min": 60, "time_h": 3600, "time_d": 86400}
INVENTORY = {"half_cycle_mah", "charge_throughput_mah", "charge_balance_mah", "estimated_soc_pct"}
DERIVATIVES = {"dqdv", "dvdq", "dqdv_specific", "dvdq_specific"}
CAPACITIES = {"capacity_mah", "capacity_mah_g", "capacity_mah_cm2"}
CATEGORIES = {"cycle", "source_cycle", "source_position", "step"}


def transition_rows(frame, columns, budget):
    """Retain both sides of measured category changes and missing-data runs when sampling."""
    changes = np.zeros(max(0, len(frame) - 1), dtype=bool)
    for quantity, col in columns.items():
        v = frame[col].to_numpy(dtype=float)
        finite = np.isfinite(v)
        changes |= finite[:-1] != finite[1:]
        if quantity in CATEGORIES:
            changes |= finite[:-1] & finite[1:] & (v[:-1] != v[1:])
        if quantity == "half_cycle_mah":
            changes |= v[1:] < v[:-1]
    rows = np.flatnonzero(changes) + 1
    if len(rows) > budget:
        rows = rows[np.linspace(0, len(rows) - 1, budget, dtype=int)]
    return rows


def unknown_intervals(frame, columns, take):
    """A skipped missing driver must not become an interpolated colour after decimation."""
    gaps = {}
    for q, col in columns.items():
        valid = np.isfinite(frame[col].to_numpy(dtype=float))
        if valid.all():
            continue
        missing = np.cumsum(~valid)
        skipped = valid[take[1:]] & valid[take[:-1]] & (np.diff(missing[take]) > 0)
        if skipped.any():
            gaps[q] = (np.flatnonzero(skipped) + 1).tolist()
    return gaps


def project(raw, quantities, *, clock, derivative, display_coordinate, settings, mass_mg, area_cm2, nominal_mah):
    """Attach only requested columns before any cycle filter, viewport or decimation.

    The catalogue keeps the native names of additional numeric acquisition columns.
    Private stitching columns and nonnumeric provenance never become measurements.
    """
    known = {*VOLTAGES.values(), *INVENTORY, "cycle", "source_cycle", "step", "segment", "time_s", "current_ma"}
    recorded = {
        "raw." + name: name for name, dtype in raw.dtypes.items()
        if isinstance(name, str) and not name.startswith("_") and name not in known
        and pd.api.types.is_numeric_dtype(dtype) and not pd.api.types.is_bool_dtype(dtype)
    }
    catalogue = list(recorded)
    def numeric(name):
        if name not in raw:
            return np.full(len(raw), np.nan)
        return pd.to_numeric(raw[name], errors="coerce").to_numpy(dtype=float, na_value=np.nan)

    def divide(values, denominator):
        return values / denominator if denominator and denominator > 0 else np.full(len(raw), np.nan)

    requested = set(quantities)
    coordinates = {}
    for q in requested:
        parts = q.split(":")
        if len(parts) == 3 and parts[0] == "coord" and parts[1] in {"consecutive", "overlap_reset", "overlap_mirror"}:
            if parts[2] in CAPACITIES or parts[2] in TIME_DIVISORS:
                coordinates[q] = (parts[1], parts[2])
    axes = {axis for _, axis in coordinates.values()}
    elapsed = None
    if (requested | axes).intersection(TIME_DIVISORS):
        timed = clock(raw)
        elapsed = timed["time_s"].to_numpy(dtype=float) if "time_s" in timed else numeric("time_s")
        finite = np.flatnonzero(np.isfinite(elapsed))
        if len(finite):
            elapsed = elapsed - elapsed[finite[0]]
    phases, capacity, specific = [], None, None
    if coordinates or requested.intersection(CAPACITIES | DERIVATIVES):
        phases = time_capacity_derived.phase_from_raw(raw)
    if (requested | axes).intersection(CAPACITIES | DERIVATIVES):
        capacity = time_capacity_derived.phase_capacity(raw, phases)
        specific = divide(capacity, mass_mg / 1000 if mass_mg else None)

    domains, columns = {}, {}
    for key in quantities:
        if key in coordinates:
            mode, axis = coordinates[key]
            is_time = axis in TIME_DIVISORS
            values = display_coordinate(
                timed if is_time else raw, phases, capacity, specific,
                divide(capacity, area_cm2) if axis == "capacity_mah_cm2" else None,
                {**settings, "display_mode": mode, "x_axis": "time" if is_time else axis,
                 "time_unit": axis.removeprefix("time_") if is_time else "s", "view": "voltage_current"},
            )
        elif key in TIME_DIVISORS:
            values = elapsed / TIME_DIVISORS[key]
        elif key in DERIVATIVES:
            _, values = derivative(raw, phases, capacity, specific, {
                **settings, "view": key.split("_")[0], "derivative_specific": key.endswith("_specific"),
            })
        elif key in CAPACITIES:
            values = capacity if key == "capacity_mah" else specific if key == "capacity_mah_g" else divide(capacity, area_cm2)
        elif key == "cycle":
            values = numeric("cycle").copy()
            values[values <= 0] = np.nan
            if "display_only_cycle" in raw:
                values[raw["display_only_cycle"].fillna(False).to_numpy(dtype=bool)] = np.nan
        elif key in {"current_density", "c_rate"}:
            values = divide(numeric("current_ma"), area_cm2 if key == "current_density" else nominal_mah)
        elif key == "source_position":
            values = numeric("segment") + 1
        elif key in VOLTAGES or key in recorded:
            values = numeric(VOLTAGES.get(key) or recorded[key])
        elif key in INVENTORY or key in {"current_ma", "source_cycle", "step"}:
            values = numeric(key)
        else:
            continue
        values = np.where(np.isfinite(values), values, np.nan)
        columns["_shade:" + key] = values
        finite = values[np.isfinite(values)]
        if len(finite):
            domains[key] = [float(finite.min()), float(finite.max())]
    return raw.assign(**columns), domains, catalogue
