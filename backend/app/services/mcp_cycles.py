"""Cycles settings model and spec builder for the MCP tools (Spec 126.2).

The model is the single source for the tool schema. ``cycles_spec`` produces an
ordinary analysis spec from ``analysis_engine.default_spec`` that differs from a
new analysis made in the app only by the fields the Cycles tab itself writes:
the selection entries, ``computation.cycle_range``, ``computation.retention_reference``,
``aggregation.mode``, ``presentation.quantity``, ``presentation.normalize_by_mass``
and ``presentation.show_individual_cells``. Importing this module does not load
pandas; the quantity list is read from the analysis engine on first use.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

DEFAULT_QUANTITY = "discharge_capacity"
MAX_VALUES_PER_SAMPLE = 5000
MAX_SAMPLES = 20

_UNIT_PATTERN = re.compile(r"\(([^()]*)\)\s*$")


class ToolInputError(Exception):
    """A tool request that cannot be served; the message goes to the client.

    ``structured`` optionally carries exact values (for example the current
    task after a revision conflict) as the error's ``structuredContent``.
    """

    def __init__(self, message: str, structured: dict | None = None):
        super().__init__(message)
        self.structured = structured


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ quantities


def quantity_catalog() -> dict[str, dict[str, Any]]:
    """Every quantity the Cycles tab offers, keyed by ``presentation.quantity``.

    The Cycles tab's Quantity select lists exactly ``result.quantities``, which
    the engine builds from ``SELECTABLE_QUANTITIES``. The per-gram form (the
    "Normalize by g" switch) is the ``<key>_specific`` entry of ``ALL_QUANTITIES``.
    """
    from . import analysis_engine as engine

    catalog: dict[str, dict[str, Any]] = {}
    for key, (column, label) in engine.SELECTABLE_QUANTITIES.items():
        specific = engine.ALL_QUANTITIES.get(f"{key}_specific")
        match = _UNIT_PATTERN.search(label)
        catalog[key] = {
            "key": key,
            "column": column,
            "label": label,
            "unit": "cycles" if key == "fec" else (match.group(1) if match else None),
            "specific_column": specific[0] if specific else None,
            "specific_label": specific[1] if specific else None,
        }
    return catalog


def quantity_keys() -> list[str]:
    return list(quantity_catalog())


def _quantity_schema(schema: dict) -> None:
    schema["enum"] = quantity_keys()


# -------------------------------------------------------------- settings model


class SampleRef(_Strict):
    kind: Literal["cell", "group"] = Field(description="'cell' or 'group' (replicate group).")
    id: int = Field(ge=1, description="Library ID of the cell or replicate group.")


class RetentionReference(_Strict):
    mode: Literal["max_first_n", "cycle"] = "max_first_n"
    n: int = Field(5, ge=1, description="mode max_first_n: maximum discharge capacity within the first n cycles.")
    cycle: int | None = Field(None, ge=1, description="mode cycle: the explicit reference cycle.")


class CycleSettings(_Strict):
    quantity: str = Field(
        DEFAULT_QUANTITY,
        json_schema_extra=_quantity_schema,
        description="Quantity key offered by the Cycles tab, for example discharge_capacity.",
    )
    cycle_start: int = Field(1, ge=1)
    cycle_end: int | None = Field(None, ge=1, description="Last cycle; omit for the last recorded cycle.")
    retention_reference: RetentionReference | None = Field(
        None, description="Baseline for capacity_retention; omit for the app default (max in first 5 cycles)."
    )
    aggregate_replicates: bool = Field(True, description="Add the replicate mean and spread for groups.")
    show_individual_cells: bool = Field(True, description="With aggregation on, also return each member cell.")
    normalize_by_mass: bool = Field(False, description="Per gram of active material where the quantity has that form.")
    x_axis: Literal["cycle", "fec"] = Field(
        "cycle",
        description=(
            "'cycle' (default) or 'fec' (equivalent full cycles; needs a nominal capacity on every "
            "selected cell). Points always carry the cycle number; with 'fec' they also carry 'fec'."
        ),
    )
    fec_convention: Literal["combined_throughput", "discharge"] = Field(
        "combined_throughput",
        description="How equivalent full cycles count capacity: charge + discharge over 2 x nominal, or discharge over nominal.",
    )
    hide_diagnostic_cycles: bool = Field(
        False, description="Drop protocol support/diagnostic cycles (low-capacity outliers) from the values, as the Cycles tab does."
    )
    reindex_diagnostic_cycles: bool = Field(
        False, description="With hide_diagnostic_cycles, renumber the remaining cycles 1..N. Not allowed with x_axis 'fec'."
    )
    diagnostic_tolerance: float = Field(
        0.25, ge=0.05, le=0.9, description="A cycle is diagnostic when its lower phase capacity is this fraction below the local median."
    )
    ce_overlay: bool = Field(True, description="Show coulombic efficiency on a second axis in figures of capacity-like quantities.")
    dispersion: Literal["std", "sem", "minmax", "percentile"] = Field(
        "std", description="Replicate band: standard deviation, standard error, min-max or 10-90 percentile."
    )
    min_n_for_band: int = Field(2, ge=1, le=1000, description="Fewest cells at a cycle for the band to be returned.")
    exclude_check_cycles_every_n: int = Field(
        0, ge=0, le=100000, description="Skip every Nth cycle (check cycles), N of 2 or more; 0 and 1 skip none."
    )
    cycle_pairing: Literal["programmed", "charge_discharge", "discharge_charge"] = Field(
        "programmed",
        description="How a cycle is formed from steps: as programmed (default), or pairing charge then discharge, or discharge then charge.",
    )


def default_settings() -> CycleSettings:
    return CycleSettings()


# ------------------------------------------------------------------ validation


def _prefetch_samples(db: Session, samples: list[SampleRef]) -> list:
    """Load every named cell and group, and the groups' members, in a few statements (Spec 138.4 M2)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from . import mcp_discovery
    from ..models import ReplicateGroup

    group_ids = sorted({sample.id for sample in samples if sample.kind != "cell"})
    members: set[int] = set()
    groups = list(db.scalars(
        select(ReplicateGroup).where(ReplicateGroup.id.in_(group_ids)).options(selectinload(ReplicateGroup.cell_links))
    )) if group_ids else []
    for group in groups:
        members.update(link.cell_id for link in group.cell_links)
    cells = mcp_discovery.load_cells(db, members | {sample.id for sample in samples if sample.kind == "cell"})
    return [groups, cells]


def _resolve_samples(db: Session, samples: list[SampleRef]) -> tuple[list[dict], list[str]]:
    from ..models import Cell, ReplicateGroup
    from . import mcp_access

    access = mcp_access.current()
    resolved: list[dict] = []
    problems: list[str] = []
    loaded = _prefetch_samples(db, samples)  # held: the session's identity map is weak
    for sample in samples:
        if not access.sample_ok(sample.kind, sample.id):
            # Outside the folders shared with the assistant: the same text as a missing ID (Spec 126.14).
            problems.append(
                f"Unknown cell ID {sample.id}." if sample.kind == "cell" else f"Unknown replicate group ID {sample.id}."
            )
            continue
        if sample.kind == "cell":
            row = db.get(Cell, sample.id)
            if row is None:
                problems.append(f"Unknown cell ID {sample.id}.")
                continue
            resolved.append({"kind": "cell", "id": row.id, "name": row.name, "cells": [row]})
        else:
            row = db.get(ReplicateGroup, sample.id)
            if row is None:
                problems.append(f"Unknown replicate group ID {sample.id}.")
                continue
            cells = []
            for link in sorted(row.cell_links, key=lambda item: item.position):
                cell = db.get(Cell, link.cell_id)
                if cell is not None:
                    cells.append(cell)
            resolved.append({"kind": "group", "id": row.id, "name": row.name, "cells": cells})
    return resolved, problems


def validate(
    db: Session, samples: list[SampleRef], settings: CycleSettings
) -> tuple[dict, list[str], list[dict]]:
    """Return ``(effective_settings, problems, resolved_samples)``; never calculates."""
    catalog = quantity_catalog()
    resolved, problems = _resolve_samples(db, samples)
    entry = catalog.get(settings.quantity)
    if entry is None:
        problems.append(
            f"Unknown quantity '{settings.quantity}'. Valid keys: {', '.join(catalog)}."
        )
    if settings.cycle_end is not None and settings.cycle_end < settings.cycle_start:
        problems.append(
            f"cycle_end ({settings.cycle_end}) is before cycle_start ({settings.cycle_start})."
        )
    reference = settings.retention_reference or RetentionReference()
    if reference.mode == "cycle" and reference.cycle is None:
        problems.append("retention_reference mode 'cycle' needs a cycle number.")

    normalized = False
    if entry is not None and settings.normalize_by_mass:
        if entry["specific_column"] is None:
            problems.append(
                f"Quantity '{settings.quantity}' has no per-gram form; set normalize_by_mass to false."
            )
        else:
            normalized = True
    named_cells = {cell.id: cell for item in resolved for cell in item["cells"]}
    if normalized and named_cells:
        from ..routers import library

        masses = library.effective_active_mass_mg(db, list(named_cells))
        for cell_id, cell in named_cells.items():
            if not masses.get(cell_id):
                problems.append(
                    f"Active mass is missing for cell '{cell.name}' (ID {cell_id}); "
                    "per-gram values need it."
                )
    if settings.x_axis == "fec" and settings.reindex_diagnostic_cycles:
        problems.append(
            "reindex_diagnostic_cycles cannot be combined with x_axis 'fec'; "
            "the FEC axis already spaces cycles by throughput."
        )
    if settings.quantity == "fec" or settings.x_axis == "fec" or (entry is not None and entry["key"] == "fec"):
        from ..routers import library

        for cell_id, cell in named_cells.items():
            nominal = library.cell_scientific_metadata(cell)["nominal_capacity_mah"]["effective_value"]
            if not nominal:
                problems.append(
                    f"Nominal capacity is missing for cell '{cell.name}' (ID {cell_id}); "
                    "equivalent full cycles need it."
                )

    effective = {
        "quantity": settings.quantity,
        "quantity_label": entry["specific_label" if normalized else "label"] if entry else None,
        "unit": (
            (_UNIT_PATTERN.search(entry["specific_label"]) or [None, None])[1]
            if normalized
            else entry["unit"]
        )
        if entry
        else None,
        "column": entry["specific_column" if normalized else "column"] if entry else None,
        "cycle_start": settings.cycle_start,
        "cycle_end": settings.cycle_end,
        "retention_reference": reference.model_dump(),
        "aggregate_replicates": settings.aggregate_replicates,
        "show_individual_cells": settings.show_individual_cells,
        "normalize_by_mass": normalized,
        "x_axis": settings.x_axis,
        "fec_convention": settings.fec_convention,
        "hide_diagnostic_cycles": settings.hide_diagnostic_cycles,
        "reindex_diagnostic_cycles": (
            settings.reindex_diagnostic_cycles
            and settings.hide_diagnostic_cycles
            and settings.x_axis != "fec"
        ),
        "diagnostic_tolerance": settings.diagnostic_tolerance,
        "ce_overlay": settings.ce_overlay,
        "dispersion": settings.dispersion,
        "min_n_for_band": settings.min_n_for_band,
        "exclude_check_cycles_every_n": settings.exclude_check_cycles_every_n,
        "cycle_pairing": settings.cycle_pairing,
    }
    return effective, problems, resolved


# ------------------------------------------------------------------- the spec


# Plot sections a Cycles plot owns besides the selection entries.
_KEPT_SECTIONS = ("computation", "aggregation", "presentation")
# What the MCP settings model writes itself (Spec 126.2); everything else of a
# saved plot is "kept" when a task starts from an analysis (Spec 126.6).
_EXPRESSED = {
    "computation": {"cycle_range", "retention_reference", "exclude_check_cycles_every_n", "fec", "cycle_pairing"},
    "aggregation": {"mode", "dispersion", "min_n_for_band"},
    "presentation": {
        "quantity", "show_individual_cells", "normalize_by_mass", "cycles_x_axis", "ce_overlay",
        "hide_diagnostic_cycles", "reindex_diagnostic_cycles", "diagnostic_tolerance",
    },
}
DEFAULT_DIAGNOSTIC_TOLERANCE = 0.25
# The family-task plots (Spec 126.8) express only their own family's sections; every other key
# of the stored plot is kept. The Series/segment ids that hidden-series lists refer to are
# preserved by the family settings themselves (``mcp_families``).
_EXPRESSED_BY_FAMILY = {
    "cycles": _EXPRESSED,
    "steps": {"computation": {"steps"}, "aggregation": set(), "presentation": {"steps_view"}},
    "dcir": {"computation": {"dcir"}, "aggregation": set(), "presentation": {"dcir_view"}},
    "chargeability": {
        "computation": {"chargeability"}, "aggregation": set(), "presentation": {"chargeability_view"},
    },
    "rate_capability": {
        "computation": {"rate_capability"}, "aggregation": set(), "presentation": {"rate_capability_view"},
    },
    # Everything of the card's own is in computation.time_capacity; styling and shading stay kept.
    "time_capacity": {"computation": {"time_capacity", "cycle_pairing"}, "aggregation": set(), "presentation": set()},
}


def kept_from_plot(plot: dict, family: str = "cycles") -> tuple[dict, list[str]]:
    """Plot settings the MCP model cannot express, and their ``section.key`` names.

    The kept values are copied as they are so a later save reproduces the plot.
    Only keys that differ from a new analysis's defaults are reported, so the
    list names real choices (style, formation cycles, exclusions...).
    """
    import copy

    from . import analysis_engine as engine

    base = engine.default_spec("x")
    kept: dict[str, Any] = {}
    names: list[str] = []
    for section in _KEPT_SECTIONS:
        values = plot.get(section) or {}
        if not isinstance(values, dict):
            continue
        expressed = _EXPRESSED_BY_FAMILY[family][section]
        extra = {key: copy.deepcopy(value) for key, value in values.items() if key not in expressed}
        if not extra:
            continue
        kept[section] = extra
        names += [
            f"{section}.{key}"
            for key, value in extra.items()
            if base.get(section, {}).get(key, object()) != value
        ]
    selection = plot.get("selection") or {}
    exclusions = copy.deepcopy(selection.get("exclusions") or [])
    hidden = copy.deepcopy(selection.get("hidden_replicate_group_ids") or [])
    if exclusions or hidden:
        kept["selection"] = {"exclusions": exclusions, "hidden_replicate_group_ids": hidden}
        if exclusions:
            names.append("selection.exclusions")
        if hidden:
            names.append("selection.hidden_replicate_group_ids")
    return kept, sorted(names)


def cycles_spec(
    samples: list[SampleRef], settings: CycleSettings, title: str, kept: dict | None = None
) -> dict:
    """An ordinary new-analysis spec for a Cycles plot of ``samples``.

    ``kept`` (from ``kept_from_plot``) lays an existing plot's other settings
    underneath the MCP-expressed fields, which always win.
    """
    import copy

    from . import analysis_engine as engine

    spec = engine.default_spec(title)
    for section in _KEPT_SECTIONS:
        spec[section].update(copy.deepcopy((kept or {}).get(section) or {}))
    spec["selection"].update(copy.deepcopy((kept or {}).get("selection") or {}))
    spec["selection"]["entries"] = [
        {"kind": "replicate_group" if sample.kind == "group" else "cell", "ref_id": sample.id}
        for sample in samples
    ]
    computation = spec["computation"]
    computation["cycle_range"] = {"start": settings.cycle_start, "end": settings.cycle_end}
    reference = settings.retention_reference
    if reference is not None:
        computation["retention_reference"] = {
            "mode": reference.mode,
            "n": reference.n,
            "cycle": reference.cycle,
        }
    spec["aggregation"]["mode"] = "replicate_mean" if settings.aggregate_replicates else "none"
    presentation = spec["presentation"]
    presentation["quantity"] = settings.quantity
    presentation["show_individual_cells"] = settings.show_individual_cells
    if settings.normalize_by_mass:
        presentation["normalize_by_mass"] = True
    # Keys the Cycles card writes only when the choice differs from the default
    # stay absent here too, so an untouched plot equals a new analysis's spec.
    computation["exclude_check_cycles_every_n"] = settings.exclude_check_cycles_every_n
    if settings.fec_convention != "combined_throughput":
        computation["fec"] = {"convention": settings.fec_convention}
    if settings.cycle_pairing != "programmed":
        computation["cycle_pairing"] = settings.cycle_pairing
    spec["aggregation"]["dispersion"] = settings.dispersion
    spec["aggregation"]["min_n_for_band"] = settings.min_n_for_band
    presentation["ce_overlay"] = settings.ce_overlay
    if settings.x_axis == "fec":
        presentation["cycles_x_axis"] = "fec"
    if settings.hide_diagnostic_cycles:
        presentation["hide_diagnostic_cycles"] = True
        if settings.reindex_diagnostic_cycles and settings.x_axis != "fec":
            presentation["reindex_diagnostic_cycles"] = True
    if settings.diagnostic_tolerance != DEFAULT_DIAGNOSTIC_TOLERANCE:
        presentation["diagnostic_tolerance"] = settings.diagnostic_tolerance
    return spec


# ------------------------------------------------------ diagnostic cycles (Spec 126.7)


def hidden_diagnostic_cycles(result: dict, spec: dict) -> list[int]:
    """Cycles the Cycles tab hides for ``spec`` (empty when the option is off).

    The tab judges this in the browser (``diagnosticCycles.ts``); the Python twin
    ``diagnostic_cycles`` is kept identical to it and a parity test enforces that.
    """
    from . import diagnostic_cycles

    presentation = spec["presentation"]
    if not presentation.get("hide_diagnostic_cycles"):
        return []
    return diagnostic_cycles.find_across(
        result,
        tolerance=presentation.get("diagnostic_tolerance", DEFAULT_DIAGNOSTIC_TOLERANCE),
        formation_cycles=int(spec["computation"].get("formation_cycles") or 0),
    )


def without_diagnostic_cycles(result: dict, hidden: set[int], reindex: bool) -> dict:
    """A copy of ``result`` without the hidden cycles; mirrors ``withoutDiagnosticCycles``.

    With ``reindex`` the surviving cycles are renumbered 1..N over the union
    across every series, and each series keeps its real numbers in ``x_original``.
    """
    if not hidden:
        return result

    def keep(x: list) -> list[int]:
        return [index for index, cycle in enumerate(x) if cycle not in hidden]

    def take(values, indices: list[int]) -> list:
        return [values[i] for i in indices] if isinstance(values, list) else []

    remap = None
    if reindex:
        surviving = {c for s in result["cell_series"] for c in s["x"] if c not in hidden}
        surviving |= {c for a in result["aggregates"] for c in a["x"] if c not in hidden}
        remap = {cycle: number for number, cycle in enumerate(sorted(surviving), start=1)}

    def renumber(x: list) -> list:
        return [remap.get(cycle, cycle) for cycle in x] if remap else x

    aggregates = []
    for agg in result["aggregates"]:
        indices = keep(agg["x"])
        original = take(agg["x"], indices)
        quantities = {
            key: {
                **q,
                "mean": take(q["mean"], indices),
                "band_low": take(q["band_low"], indices),
                "band_high": take(q["band_high"], indices),
                "n": take(q["n"], indices),
            }
            for key, q in agg["quantities"].items()
        }
        aggregates.append({**agg, "x": renumber(original), "x_original": original, "quantities": quantities})
    series = []
    for item in result["cell_series"]:
        indices = keep(item["x"])
        original = take(item["x"], indices)
        series.append(
            {
                **item,
                "x": renumber(original),
                "x_original": original,
                "quantities": {key: take(values, indices) for key, values in item["quantities"].items()},
            }
        )
    return {**result, "aggregates": aggregates, "cell_series": series}


# --------------------------------------------------------------- result shaping


def _points(x: list, values: list, limit: int, original: list | None = None, fec: list | None = None):
    points = []
    for index, (cycle, value) in enumerate(zip(x, values)):
        if value is None:
            continue
        point: dict[str, Any] = {"cycle": int(cycle), "value": value}
        if original is not None:
            point["original_cycle"] = int(original[index])
        if fec is not None:
            point["fec"] = fec[index] if index < len(fec) else None
        points.append(point)
    total = len(points)
    return points[:limit], total, total > limit


def _series_block(
    x: list,
    values: list,
    ce: list | None,
    limit: int | None = None,
    original: list | None = None,
    fec: list | None = None,
) -> dict:
    limit = MAX_VALUES_PER_SAMPLE if limit is None else limit
    points, total, truncated = _points(x, values, limit, original, fec)
    block: dict[str, Any] = {"points": points, "n_values": total, "truncated": truncated}
    if truncated:
        block["note"] = (
            f"Capped at {limit} values; narrow cycle_start/cycle_end to see the rest."
        )
    if fec is not None and any(point["fec"] is None for point in points):
        block["fec_note"] = "Points with fec null have no equivalent-full-cycle value (an earlier cycle lacks data)."
    if ce is not None:
        kept = {point["cycle"] for point in points}
        block["coulombic_efficiency_pct"] = [
            {"cycle": int(cycle), "value": value}
            for cycle, value in zip(x, ce)
            if value is not None and int(cycle) in kept
        ]
    return block


def _renumbered(settings: CycleSettings, effective: dict | None) -> bool:
    return bool(effective and effective.get("reindex_diagnostic_cycles"))


def shape_result(result: dict, resolved: list[dict], effective: dict, settings: CycleSettings) -> dict:
    """Plain per-sample values taken from a Cycles compute result."""
    column = effective["column"]
    with_ce = column != "coulombic_efficiency_pct"
    use_fec = settings.x_axis == "fec"
    renumbered = _renumbered(settings, effective)
    series = [s for s in result.get("cell_series", []) if not s.get("excluded")]
    aggregates = {a["group_id"]: a for a in result.get("aggregates", [])}
    samples: list[dict] = []
    for item in resolved:
        if item["kind"] == "cell":
            entry = next(
                (s for s in series if s["cell_id"] == item["id"] and s["group_id"] is None), None
            )
            block: dict[str, Any] = {"kind": "cell", "id": item["id"], "name": item["name"]}
            if entry is None:
                block["note"] = "No data returned for this cell; see the badges."
            else:
                block.update(_cell_block(entry, column, with_ce, use_fec, renumbered))
            samples.append(block)
            continue
        members = [s for s in series if s["group_id"] == item["id"]]
        block = {"kind": "group", "id": item["id"], "name": item["name"]}
        aggregate = aggregates.get(item["id"]) if settings.aggregate_replicates else None
        if aggregate is not None:
            q = aggregate["quantities"][column]
            fec = (aggregate["quantities"].get("fec") or {}).get("mean") or [] if use_fec else None
            mean = _series_block(
                aggregate["x"], q["mean"], None,
                original=aggregate.get("x_original") if renumbered else None,
                fec=fec,
            )
            low = dict(zip(aggregate["x"], q["band_low"]))
            high = dict(zip(aggregate["x"], q["band_high"]))
            count = dict(zip(aggregate["x"], q["n"]))
            for point in mean["points"]:
                point["band_low"] = low.get(point["cycle"])
                point["band_high"] = high.get(point["cycle"])
                point["n"] = count.get(point["cycle"])
            mean["dispersion"] = aggregate.get("dispersion")
            if with_ce:
                ce = aggregate["quantities"].get("coulombic_efficiency_pct")
                if ce is not None:
                    kept = {point["cycle"] for point in mean["points"]}
                    mean["coulombic_efficiency_pct"] = [
                        {"cycle": int(cycle), "value": value}
                        for cycle, value in zip(aggregate["x"], ce["mean"])
                        if value is not None and int(cycle) in kept
                    ]
            block["mean"] = mean
        elif settings.aggregate_replicates:
            block["note"] = "No replicate mean could be formed (no member has cycle data)."
        if aggregate is None or settings.show_individual_cells:
            block["members"] = [
                {"cell_id": s["cell_id"], "name": s["cell_name"], **_cell_block(s, column, with_ce, use_fec, renumbered)}
                for s in members
            ]
        samples.append(block)
    return {"samples": samples}


def _cell_block(entry: dict, column: str, with_ce: bool, use_fec: bool = False, renumbered: bool = False) -> dict:
    quantities = entry["quantities"]
    block = _series_block(
        entry["x"],
        quantities.get(column, []),
        quantities.get("coulombic_efficiency_pct") if with_ce else None,
        original=entry.get("x_original") if renumbered else None,
        fec=(quantities.get("fec") or []) if use_fec else None,
    )
    reference = entry.get("retention_reference_mah")
    if reference is not None:
        block["retention_reference_mah"] = reference
    return block


def _source_labels(badges: list[dict]) -> dict[tuple[Any, str], str]:
    """(cell id, real file name) -> "Source N.ext" for the badges' files (names hidden only)."""
    wanted = {(b.get("cell_id"), b["file"]) for b in badges if b.get("file") and b.get("cell_id") is not None}
    if not wanted:
        return {}
    from . import analysis_engine as engine
    from . import mcp_access, mcp_discovery
    from ..db import SessionLocal
    from ..models import Cell

    access = mcp_access.current()
    labels: dict[tuple[Any, str], str] = {}
    try:
        with SessionLocal() as db:
            loaded = mcp_discovery.load_cells(db, {c for c, _ in wanted if isinstance(c, int)})  # noqa: F841 - held: weak identity map
            for cell_id in {c for c, _ in wanted}:
                cell = db.get(Cell, cell_id)
                if cell is None:
                    continue
                for position, link in enumerate(engine.ordered_cell_source_links(cell), start=1):
                    key = (cell_id, link.file.filename)
                    if key in wanted and key not in labels:
                        labels[key] = access.source_name(position, link.file.filename, link.file.ext)
    except Exception:  # an unresolvable source is simply left unlabelled (the file field is dropped)
        return labels
    return labels


def plain_badges(result: dict) -> list[dict]:
    """Badges as short text; only names and the file name, never a path.

    While real names are hidden a file is labelled "Source N." plus its extension, and a file name inside
    the detail text is replaced the same way (an unresolved file is dropped), because a file name usually
    carries the cell's name.
    """
    from . import mcp_access

    raw = list(result.get("badges", []))
    hidden = mcp_access.current().hide_names
    labels = _source_labels(raw) if hidden else {}
    badges = []
    for badge in raw:
        detail = badge.get("detail")
        label = None
        filename = badge.get("file")
        if hidden and filename:
            label = labels.get((badge.get("cell_id"), filename))
            if isinstance(detail, str):
                detail = detail.replace(filename, label or "a source file")
        item = {"kind": badge.get("kind"), "detail": detail}
        if badge.get("cell_name"):
            item["cell"] = badge["cell_name"]
        if filename and (not hidden or label):
            item["file"] = label or filename
        badges.append(item)
    return badges
