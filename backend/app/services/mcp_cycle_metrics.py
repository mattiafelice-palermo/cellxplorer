"""Cycles summary metrics and group comparison for the MCP tools (Spec 126.7).

The numbers are the ones the Cycles tab's recap table shows: they come from
``analysis_engine.cell_metrics`` through the shared Cycles compute path, and group
rows follow ``analysis_engine.aggregate_metrics`` (mean, SD with n - 1, n across member
cells) and add the standard error. Two values the app does not store
are derived here from the same per-cycle values (``fade_pct_per_100_cycles`` and
``first_cycle_loss_mah``). Nothing here is a new scientific calculation except the
descriptive statistics of ``compare_groups``, which makes no significance claim.
"""

from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import Field
from sqlalchemy.orm import Session

from . import mcp_cycles
from .mcp_cycles import CycleSettings, SampleRef, ToolInputError, _Strict

# name -> (unit, one-line definition). Order is the order metrics are listed in.
METRICS: dict[str, tuple[str, str]] = {
    "n_cycles": ("cycles", "Number of cycles in the selected cycle range."),
    "last_cycle": ("cycle number", "Last cycle of the selected range that has data."),
    "max_discharge_capacity_mah": ("mAh", "Highest discharge capacity in the selected range."),
    "mean_discharge_capacity_mah": ("mAh", "Mean discharge capacity over the selected range."),
    "first_cycle_ce_pct": (
        "%", "Coulombic efficiency of the first recorded cycle (taken from the full record, not the selected range)."
    ),
    "first_cycle_loss_mah": (
        "mAh", "Charge capacity minus discharge capacity of cycle 1 (from the per-cycle values; needs cycle 1 in the range)."
    ),
    "mean_ce_pct": ("%", "Mean coulombic efficiency of the cycles after the formation cycles, within the range."),
    "mean_ee_pct": ("%", "Mean energy efficiency of the cycles after the formation cycles, within the range."),
    "mean_ve_pct": ("%", "Mean voltaic efficiency of the cycles after the formation cycles, within the range."),
    "retention_last_pct": (
        "%", "Capacity retention at the last cycle of the range, relative to the retention reference."
    ),
    "discharge_loss_mah_per_cycle": (
        "mAh/cycle",
        "Discharge capacity lost per cycle: minus the slope of a straight-line fit over the range (positive means fading; needs 3 or more values).",
    ),
    "charge_loss_mah_per_cycle": (
        "mAh/cycle", "Charge capacity lost per cycle: minus the slope of a straight-line fit over the range."
    ),
    "discharge_loss_pct_per_cycle": (
        "%/cycle", "Discharge capacity lost per cycle as a percentage of the retention reference capacity."
    ),
    "fade_pct_per_100_cycles": (
        "%/100 cycles", "discharge_loss_pct_per_cycle multiplied by 100: fade over 100 cycles by the straight-line fit."
    ),
    "cycles_to_80_pct": (
        "cycle number",
        "First cycle after which retention stays below 80 % for good (brief dips are ignored); never extrapolated, "
        "so absent when retention is still at or above 80 % at the end of the range. When every cycle of the "
        "range is already below 80 % the app reports the first cycle of the range, not an earlier crossing.",
    ),
    "total_duration_h": ("h", "Total recorded cycling time over every cycle of the cell."),
    "mean_cycle_duration_h": ("h", "Mean cycle duration after the formation cycles, within the range."),
    "mean_charge_time_h": ("h", "Mean charge time after the formation cycles, within the range."),
    "mean_discharge_time_h": ("h", "Mean discharge time after the formation cycles, within the range."),
    "cv_reached_cycles": ("cycles", "Cycles in the range in which a constant-voltage charge region was reached."),
    "cv_reached_pct": ("%", "Share of cycles in the range in which a constant-voltage charge region was reached."),
    "cv_charge_event_count": ("events", "Constant-voltage charge regions counted over the range."),
    "mean_cv_charge_time_h": ("h", "Mean constant-voltage charge time over the cycles that reached it."),
    "median_cv_charge_time_h": ("h", "Median constant-voltage charge time over the cycles that reached it."),
    "mean_cv_charge_capacity_mah": ("mAh", "Mean capacity charged in constant voltage over the cycles that reached it."),
    "median_cv_charge_capacity_mah": ("mAh", "Median capacity charged in constant voltage over the cycles that reached it."),
    "mean_cv_charge_fraction_pct": ("%", "Mean share of the charge capacity delivered in constant voltage."),
}
METRIC_NAMES = list(METRICS)

# Lifetime numbers at any threshold or cycle (Spec 126.16).
MAX_THRESHOLDS = 5
MAX_AT_CYCLES = 10
DYNAMIC_PATTERN = r"^(cycles_to_[0-9]+(\.[0-9]+)?_pct|retention_at_cycle_[0-9]+_pct)$"


def threshold_name(threshold: float) -> str:
    return f"cycles_to_{threshold:g}_pct"


def at_cycle_name(cycle: int) -> str:
    return f"retention_at_cycle_{cycle}_pct"


def dynamic_definitions(thresholds: list[float], at_cycles: list[int]) -> dict[str, tuple[str, str]]:
    """``name -> (unit, definition)`` of the requested generalised metrics."""
    out: dict[str, tuple[str, str]] = {}
    for t in thresholds:
        out[threshold_name(t)] = (
            "cycle number",
            f"First cycle after which retention stays below {t:g} % for good (brief dips are ignored); the same rule "
            "as cycles_to_80_pct, never extrapolated, so absent when retention is still at or above "
            f"{t:g} % at the end of the range. When every cycle of the range is already below {t:g} % it is the first "
            "cycle of the range.",
        )
    for n in at_cycles:
        out[at_cycle_name(n)] = (
            "%",
            f"Capacity retention at cycle {n}, relative to the retention reference; absent when cycle {n} has no "
            "value or is outside the selected range.",
        )
    return out


def cycles_to_threshold(cycles: list[int], retention: list, threshold: float) -> int | None:
    """The app's "stays below for good" rule (``analysis_engine.cell_metrics``) at ``threshold`` percent."""
    import numpy as np

    ret = np.array([np.nan if v is None else v for v in retention], dtype="float64")
    above = np.flatnonzero(~np.isnan(ret) & (ret >= threshold))
    if len(above) == 0:
        valid = np.flatnonzero(~np.isnan(ret))
        return int(cycles[valid[0]]) if len(valid) else None
    tail = ret[above[-1] + 1 :]
    crossing = np.flatnonzero(~np.isnan(tail) & (tail < threshold))
    return int(cycles[above[-1] + 1 + crossing[0]]) if len(crossing) else None


def _validated_thresholds(thresholds: list[float] | None, at_cycles: list[int] | None) -> tuple[list[float], list[int]]:
    clean_t = list(dict.fromkeys(float(t) for t in thresholds or []))
    clean_c = list(dict.fromkeys(int(c) for c in at_cycles or []))
    for t in clean_t:
        if not (1.0 <= t <= 100.0):
            raise ToolInputError(f"retention_thresholds_pct values must be between 1 and 100; got {t:g}.")
        if abs(t * 100 - round(t * 100)) > 1e-6:
            # The metric's name carries the value: 79.999999 must never be reported as the app's 80.
            raise ToolInputError(f"retention_thresholds_pct values may have at most 2 decimals; got {t!r}.")
    for c in clean_c:
        if c < 1:
            raise ToolInputError(f"retention_at_cycles values must be 1 or more; got {c}.")
    return clean_t, clean_c


def lifetime_extras(series: dict, thresholds: list[float], at_cycles: list[int]) -> dict:
    """The generalised lifetime numbers of one cell's series (None where absent)."""
    x = list(series.get("x") or [])
    retention = list((series.get("quantities") or {}).get("capacity_retention_pct") or [])
    extras: dict[str, Any] = {}
    for t in thresholds:
        if t == 80.0:
            continue  # the app's own metric, already in the row
        extras[threshold_name(t)] = cycles_to_threshold(x, retention, t) if retention else None
    for n in at_cycles:
        value = None
        if n in x:
            index = x.index(n)
            if index < len(retention) and retention[index] is not None and math.isfinite(float(retention[index])):
                value = float(retention[index])
        extras[at_cycle_name(n)] = value
    return extras


def _metric_enum(schema: dict) -> None:
    schema["items"] = {
        "anyOf": [
            {"type": "string", "enum": METRIC_NAMES},
            {"type": "string", "pattern": DYNAMIC_PATTERN},
        ]
    }


def _engine():
    from . import analysis_engine

    return analysis_engine


# Cycles settings that shape the plot or its values, not the summary metrics (``cell_metrics`` reads
# the cycle range, the retention reference, the skipped check cycles and the cycle pairing only).
# Accepting them silently would echo a setting that changed nothing.
_NOT_USED_BY_METRICS = {
    "quantity": "the metrics are fixed definitions, not a plotted quantity",
    "normalize_by_mass": "the metrics are in mAh, never per gram",
    "x_axis": "the metrics do not depend on the plot's horizontal axis",
    "fec_convention": "the metrics do not use equivalent full cycles",
    "hide_diagnostic_cycles": "the app's summary metrics include diagnostic cycles",
    "reindex_diagnostic_cycles": "the app's summary metrics include diagnostic cycles",
    "diagnostic_tolerance": "the app's summary metrics include diagnostic cycles",
    "ce_overlay": "it only changes a plot",
    "dispersion": "metrics report SD and standard error for groups, not a chosen band",
    "min_n_for_band": "it only changes a plotted replicate band",
    "aggregate_replicates": "groups are always summarised per member and as mean/SD/n",
    "show_individual_cells": "groups are always summarised per member and as mean/SD/n",
}


def _check_settings(settings: CycleSettings) -> None:
    """Refuse a setting the summary metrics do not use, and a skip interval that skips nothing."""
    defaults = CycleSettings()
    ignored = [
        name for name in _NOT_USED_BY_METRICS
        if name in settings.model_fields_set and getattr(settings, name) != getattr(defaults, name)
    ]
    if ignored:
        reasons = "; ".join(f"{name}: {_NOT_USED_BY_METRICS[name]}" for name in ignored)
        raise ToolInputError(
            "These settings have no effect on summary metrics and are not accepted: "
            f"{reasons}. Use cycle_start, cycle_end, retention_reference, exclude_check_cycles_every_n or "
            "cycle_pairing, which the metrics do use; get_cycle_values accepts the plot settings."
        )
    if settings.exclude_check_cycles_every_n == 1:
        raise ToolInputError(
            "exclude_check_cycles_every_n 1 would skip nothing in the app; use 0 for no skipping, "
            "or 2 or more to skip every Nth cycle."
        )


# ------------------------------------------------------------------ the numbers


def _value_at(series: dict, column: str, cycle: int):
    x = series.get("x") or []
    values = (series.get("quantities") or {}).get(column) or []
    if cycle in x:
        index = x.index(cycle)
        return values[index] if index < len(values) else None
    return None


def _first_cycle_loss(series: dict) -> tuple[float | None, str | None]:
    if 1 not in (series.get("x") or []):
        return None, (
            "first_cycle_loss_mah omitted: cycle 1 is not among this cell's values "
            "(outside the cycle range, skipped, or without data)."
        )
    charge = _value_at(series, "charge_capacity_mah", 1)
    discharge = _value_at(series, "discharge_capacity_mah", 1)
    if charge is None or discharge is None:
        return None, "first_cycle_loss_mah omitted: cycle 1 has no charge capacity or no discharge capacity."
    return float(charge) - float(discharge), None


# A cycle delivering less than this share of the range's median discharge capacity is flagged as
# probably partial or interrupted (Spec 126.15 question set: such cycles silently skew the summary).
SMALL_CYCLE_FRACTION = 0.2
# Mean coulombic efficiency outside this band means the cycles are not comparable charge/discharge pairs.
CE_PLAUSIBLE_PCT = (50.0, 150.0)
_MAX_LISTED_CYCLES = 10


def _comparability_notes(series: dict, metrics: dict) -> list[str]:
    """Plain warnings when the summary metrics rest on cycles that are not comparable.

    Presentation only: the numbers stay the app's own; these notes tell the assistant when a
    straight-line fade, retention at the last cycle or cycles to 80 % should not be taken at face
    value (partial cycles, an unfinished last cycle, rate tests).
    """
    notes: list[str] = []
    x = list(series.get("x") or [])
    values = list((series.get("quantities") or {}).get("discharge_capacity_mah") or [])
    pairs = [
        (cycle, float(value))
        for cycle, value in zip(x, values)
        if isinstance(value, (int, float)) and math.isfinite(float(value))
    ]
    if len(pairs) >= 3:
        ordered = sorted(value for _cycle, value in pairs)
        median = ordered[len(ordered) // 2]
        if median > 0:
            small = [cycle for cycle, value in pairs if value < SMALL_CYCLE_FRACTION * median]
            if small:
                listed = ", ".join(str(c) for c in small[:_MAX_LISTED_CYCLES])
                more = f" and {len(small) - _MAX_LISTED_CYCLES} more" if len(small) > _MAX_LISTED_CYCLES else ""
                notes.append(
                    f"{len(small)} cycle(s) delivered under {int(SMALL_CYCLE_FRACTION * 100)} % of the median "
                    f"discharge capacity ({median:.4g} mAh): cycle {listed}{more}. These are probably diagnostic "
                    "(check-up) cycles run differently, or partial or interrupted cycles. The app's summary "
                    "metrics always include them (hiding diagnostic cycles only changes a plot), so they pull "
                    "the straight-line fade and the means. Look at them with get_cycle_values, and narrow "
                    "cycle_start/cycle_end when a metric should leave them out."
                )
                if pairs[-1][0] in small:
                    last = pairs[-1][0]
                    describes = "retention_last_pct describes"
                    if metrics.get("cycles_to_80_pct") == last:
                        describes = "retention_last_pct and cycles_to_80_pct describe"
                    notes.append(
                        f"The last cycle ({last}) is one of them, so it is probably unfinished: "
                        f"{describes} that cycle, not the cell's state."
                    )
    fade = metrics.get("fade_pct_per_100_cycles")
    if isinstance(fade, (int, float)) and math.isfinite(fade) and fade < 0:
        notes.append(
            "fade_pct_per_100_cycles is negative: the straight-line fit says discharge capacity rose over "
            "this range (for example during formation or activation, or because of partial cycles). It is "
            "not a fade rate; describe it as a capacity increase or narrow the cycle range."
        )
    mean_ce = metrics.get("mean_ce_pct")
    low, high = CE_PLAUSIBLE_PCT
    if isinstance(mean_ce, (int, float)) and math.isfinite(mean_ce) and not (low <= mean_ce <= high):
        notes.append(
            f"Mean coulombic efficiency is {mean_ce:.4g} %, far from 100 %: the cycles are not comparable "
            "charge/discharge pairs (for example a rate or chargeability test, or charge and discharge counted "
            "in different cycles). Fade, retention and efficiency metrics are not meaningful here."
        )
    return notes


def cell_metric_row(series: dict, thresholds: list[float] | None = None, at_cycles: list[int] | None = None) -> tuple[dict, list[str]]:
    """The app's metrics for one cell plus the two derived values, and notes."""
    metrics = dict(series["metrics"])
    notes: list[str] = []
    loss = metrics.get("discharge_loss_pct_per_cycle")
    metrics["fade_pct_per_100_cycles"] = None if loss is None else loss * 100.0
    first_loss, note = _first_cycle_loss(series)
    metrics["first_cycle_loss_mah"] = first_loss
    if note:
        notes.append(note)
    notes.extend(_comparability_notes(series, metrics))
    if thresholds or at_cycles:
        metrics.update(lifetime_extras(series, thresholds or [], at_cycles or []))
    return metrics, notes


def _ordered(row: dict, extra: list[str] | None = None) -> dict:
    return {name: row[name] for name in [*METRIC_NAMES, *(extra or [])] if name in row}


def _stats(values: list[float]) -> dict:
    import numpy as np

    n = len(values)
    if n == 0:
        return {"mean": None, "sd": None, "n": 0, "standard_error": None}
    array = np.array(values, dtype="float64")
    sd = float(np.std(array, ddof=1)) if n > 1 else None
    return {
        "mean": float(np.mean(array)),
        "sd": sd,
        "n": n,
        "standard_error": None if sd is None else sd / math.sqrt(n),
    }


def _numbers(rows: list[dict], name: str) -> list[float]:
    return [
        float(row[name])
        for row in rows
        if isinstance(row.get(name), (int, float)) and not isinstance(row.get(name), bool)
        and math.isfinite(row[name])
    ]


def group_rows(
    result: dict, group_id: int, thresholds: list[float] | None = None, at_cycles: list[int] | None = None
) -> list[tuple[dict, dict, list[str]]]:
    """``(series, metrics, notes)`` for each included member of a group, as the app aggregates them."""
    out = []
    for series in result.get("cell_series", []):
        if series["group_id"] != group_id or series.get("excluded"):
            continue
        if not series["metrics"].get("n_cycles"):
            continue
        metrics, notes = cell_metric_row(series, thresholds, at_cycles)
        out.append((series, metrics, notes))
    return out


def group_summary(rows: list[dict], extra: list[str] | None = None) -> dict:
    """Mean, SD, n and standard error per metric across member rows (SD uses n - 1)."""
    names = [name for name in [*METRIC_NAMES, *(extra or [])] if _numbers(rows, name)]
    return {name: _stats(_numbers(rows, name)) for name in names}


# ------------------------------------------------------------------- computing


def _compute(db: Session, samples: list[SampleRef], settings: CycleSettings) -> tuple[dict, dict, list[dict]]:
    from .cycles_compute import compute_cycles_result

    _check_settings(settings)

    effective, problems, resolved = mcp_cycles.validate(db, samples, settings)
    if problems:
        raise ToolInputError("Cannot calculate: " + " ".join(problems))
    spec = mcp_cycles.cycles_spec(samples, settings, "MCP cycle metrics")
    engine = _engine()
    try:
        result = compute_cycles_result(db, spec, None, background=True)
    except engine.CanonicalCyclingUnavailable as error:
        raise ToolInputError(str(error)) from error
    return result, effective, resolved


def _used_definitions(names: set[str], extra: dict[str, tuple[str, str]] | None = None) -> dict:
    out = {
        name: {"unit": METRICS[name][0], "definition": METRICS[name][1]}
        for name in METRIC_NAMES
        if name in names
    }
    for name, (unit, definition) in (extra or {}).items():
        if name in names:
            out[name] = {"unit": unit, "definition": definition}
    return out


# ------------------------------------------------------------ get_cycle_metrics


THRESHOLDS_NOTE = (
    f"1-{MAX_THRESHOLDS} retention levels in percent (1-100). Adds cycles_to_<t>_pct to every row: the first cycle "
    "after which retention stays below t for good, by the same rule as cycles_to_80_pct, never extrapolated."
)
AT_CYCLES_NOTE = (
    f"1-{MAX_AT_CYCLES} cycle numbers. Adds retention_at_cycle_<n>_pct: the capacity retention at that cycle, "
    "absent when the cycle has no value or is outside the range."
)


class CycleMetricsInput(_Strict):
    samples: list[SampleRef] = Field(min_length=1, max_length=mcp_cycles.MAX_SAMPLES)
    settings: CycleSettings = Field(default_factory=CycleSettings)
    retention_thresholds_pct: list[float] | None = Field(None, min_length=1, max_length=MAX_THRESHOLDS, description=THRESHOLDS_NOTE)
    retention_at_cycles: list[Annotated[int, Field(ge=1)]] | None = Field(None, min_length=1, max_length=MAX_AT_CYCLES, description=AT_CYCLES_NOTE)


def _get_cycle_metrics(db: Session, args: CycleMetricsInput) -> dict:
    thresholds, at_cycles = _validated_thresholds(args.retention_thresholds_pct, args.retention_at_cycles)
    defs = dynamic_definitions([t for t in thresholds if t != 80.0], at_cycles)
    extra = list(defs)
    result, effective, resolved = _compute(db, args.samples, args.settings)
    series_list = [s for s in result.get("cell_series", []) if not s.get("excluded")]
    used: set[str] = set()
    samples: list[dict] = []
    for item in resolved:
        block: dict[str, Any] = {"kind": item["kind"], "id": item["id"], "name": item["name"]}
        if item["kind"] == "cell":
            series = next((s for s in series_list if s["cell_id"] == item["id"] and s["group_id"] is None), None)
            if series is None or not series["metrics"].get("n_cycles"):
                block["note"] = "No cycle data in the selected range for this cell; see the badges."
            else:
                metrics, notes = cell_metric_row(series, thresholds, at_cycles)
                block["metrics"] = _ordered(metrics, extra)
                used |= set(block["metrics"])
                if notes:
                    block["notes"] = notes
            samples.append(block)
            continue
        members = group_rows(result, item["id"], thresholds, at_cycles)
        if not members:
            block["note"] = "No member has cycle data in the selected range; see the badges."
            samples.append(block)
            continue
        block["members"] = []
        for series, metrics, notes in members:
            member = {"cell_id": series["cell_id"], "name": series["cell_name"], "metrics": _ordered(metrics, extra)}
            if notes:
                member["notes"] = notes
            block["members"].append(member)
            used |= set(member["metrics"])
        block["group"] = {"n_members": len(members), "metrics": group_summary([m for _s, m, _n in members], extra)}
        samples.append(block)
    return {
        "summary": f"Summary metrics for {len(resolved)} sample(s), cycles "
        f"{effective['cycle_start']}-{effective['cycle_end'] or 'last'}.",
        "settings": effective,
        "data_signature": result.get("data_signature"),
        "samples": samples,
        "definitions": _used_definitions(used, defs),
        "badges": mcp_cycles.plain_badges(result),
    }


# --------------------------------------------------------------- compare_groups


class CompareGroupsInput(_Strict):
    groups: list[int] = Field(
        min_length=2, max_length=6, description="IDs of 2-6 replicate groups; the first is the reference."
    )
    settings: CycleSettings = Field(default_factory=CycleSettings)
    metrics: list[str] = Field(
        min_length=1,
        max_length=12,
        json_schema_extra=_metric_enum,
        description=(
            "Metric names to compare, for example fade_pct_per_100_cycles. With retention_thresholds_pct or "
            "retention_at_cycles you may also name cycles_to_<t>_pct and retention_at_cycle_<n>_pct."
        ),
    )
    retention_thresholds_pct: list[float] | None = Field(None, min_length=1, max_length=MAX_THRESHOLDS, description=THRESHOLDS_NOTE)
    retention_at_cycles: list[Annotated[int, Field(ge=1)]] | None = Field(None, min_length=1, max_length=MAX_AT_CYCLES, description=AT_CYCLES_NOTE)


NO_SIGNIFICANCE_NOTE = (
    "Descriptive statistics only. No p-values or significance claims are made; the difference "
    "is each group's mean minus the first group's mean, and its standard error combines the two "
    "groups' standard errors (Welch, unequal variances)."
)


def _compare_groups(db: Session, args: CompareGroupsInput) -> dict:
    thresholds, at_cycles = _validated_thresholds(args.retention_thresholds_pct, args.retention_at_cycles)
    defs = dynamic_definitions([t for t in thresholds if t != 80.0], at_cycles)
    unknown = [name for name in args.metrics if name not in METRICS and name not in defs]
    if unknown:
        hint = (
            " Name cycles_to_<t>_pct or retention_at_cycle_<n>_pct only with the matching "
            "retention_thresholds_pct or retention_at_cycles."
        )
        raise ToolInputError(
            f"Unknown metric(s): {', '.join(unknown)}. Valid names: {', '.join([*METRIC_NAMES, *defs])}.{hint}"
        )
    if len(set(args.groups)) != len(args.groups):
        raise ToolInputError("Each group may appear once; the first group is the reference.")
    samples = [SampleRef(kind="group", id=group_id) for group_id in args.groups]
    result, effective, resolved = _compute(db, samples, args.settings)
    per_group: list[dict] = []
    for item in resolved:
        members = group_rows(result, item["id"], thresholds, at_cycles)
        rows = [metrics for _series, metrics, _notes in members]
        per_group.append(
            {
                "id": item["id"],
                "name": item["name"],
                "n_members": len(members),
                "member_notes": [
                    {"cell_id": series["cell_id"], "name": series["cell_name"], "notes": notes}
                    for series, _metrics, notes in members
                    if notes
                ],
                "stats": {name: _stats(_numbers(rows, name)) for name in args.metrics},
            }
        )
    reference = per_group[0] if per_group else None
    comparisons: dict[str, list[dict]] = {}
    for name in args.metrics:
        entries = []
        for group in per_group:
            stats = group["stats"][name]
            entry: dict[str, Any] = {
                "group_id": group["id"], "group": group["name"], "n_members": group["n_members"], **stats
            }
            if stats["n"] < group["n_members"]:
                entry["n_note"] = (
                    f"Only {stats['n']} of {group['n_members']} members have a value for this metric "
                    "(a member without one, for example one that never fell below 80 %, is left out of the mean)."
                )
            if group is not reference:
                ref = reference["stats"][name]
                if stats["mean"] is None or ref["mean"] is None:
                    entry.update({"difference": None, "difference_standard_error": None,
                                  "difference_note": "A group has no value for this metric."})
                elif stats["standard_error"] is None or ref["standard_error"] is None:
                    entry.update({"difference": stats["mean"] - ref["mean"], "difference_standard_error": None,
                                  "difference_note": "Standard error unavailable: a group has fewer than 2 values."})
                else:
                    entry.update({
                        "difference": stats["mean"] - ref["mean"],
                        "difference_standard_error": math.sqrt(stats["standard_error"] ** 2 + ref["standard_error"] ** 2),
                    })
            entries.append(entry)
        comparisons[name] = entries
    return {
        "summary": f"Compared {len(per_group)} groups on {len(args.metrics)} metric(s) against '{per_group[0]['name']}'.",
        "note": NO_SIGNIFICANCE_NOTE,
        "reference_group": {"id": per_group[0]["id"], "name": per_group[0]["name"]},
        "groups": [
            {key: group[key] for key in ("id", "name", "n_members", "member_notes") if group[key] or key != "member_notes"}
            for group in per_group
        ],
        "settings": effective,
        "data_signature": result.get("data_signature"),
        "metrics": comparisons,
        "definitions": _used_definitions(set(args.metrics), defs),
        "badges": mcp_cycles.plain_badges(result),
    }


CYCLE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_cycle_metrics",
        "read_only": True,
        "category": "read",
        "description": (
            "The Cycles tab's summary metrics for 1-20 cells or replicate groups, exactly as the app "
            "calculates them: capacity fade (also per 100 cycles), cycles to 80 % retention (or any other level with "
            "retention_thresholds_pct, and retention at chosen cycles with retention_at_cycles), first-cycle "
            "efficiency and loss, mean efficiencies, durations. Per cell, and per group the mean, SD and "
            "n across member cells. Every metric has a unit and a one-line definition. Positive fade means "
            "fading and a negative one means the capacity rose. The metrics assume repeated, comparable cycles "
            "and a finished last cycle: after a rate test, diagnostic cycles or an unfinished final cycle they "
            "can mislead, so look at the per-cycle values (get_cycle_values) before drawing a conclusion."
        ),
        "input_model": CycleMetricsInput,
        "handler": _get_cycle_metrics,
    },
    {
        "name": "compare_groups",
        "read_only": True,
        "category": "read",
        "description": (
            "Compare 2-6 replicate groups on chosen summary metrics: per group mean, SD, n and standard "
            "error, and each group's difference from the first group with the standard error of that "
            "difference (Welch). Descriptive only; no p-values or significance claims."
        ),
        "input_model": CompareGroupsInput,
        "handler": _compare_groups,
    },
]
