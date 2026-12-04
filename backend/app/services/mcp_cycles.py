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


def default_settings() -> CycleSettings:
    return CycleSettings()


# ------------------------------------------------------------------ validation


def _resolve_samples(db: Session, samples: list[SampleRef]) -> tuple[list[dict], list[str]]:
    from ..models import Cell, ReplicateGroup

    resolved: list[dict] = []
    problems: list[str] = []
    for sample in samples:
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
    if settings.quantity == "fec" or (entry is not None and entry["key"] == "fec"):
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
    }
    return effective, problems, resolved


# ------------------------------------------------------------------- the spec


# Plot sections a Cycles plot owns besides the selection entries.
_KEPT_SECTIONS = ("computation", "aggregation", "presentation")
# What the MCP settings model writes itself (Spec 126.2); everything else of a
# saved plot is "kept" when a task starts from an analysis (Spec 126.6).
_EXPRESSED = {
    "computation": {"cycle_range", "retention_reference"},
    "aggregation": {"mode"},
    "presentation": {"quantity", "show_individual_cells", "normalize_by_mass"},
}


def kept_from_plot(plot: dict) -> tuple[dict, list[str]]:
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
        extra = {key: copy.deepcopy(value) for key, value in values.items() if key not in _EXPRESSED[section]}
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
    return spec


# --------------------------------------------------------------- result shaping


def _points(x: list, values: list, limit: int) -> tuple[list[dict], int, bool]:
    points = [
        {"cycle": int(cycle), "value": value}
        for cycle, value in zip(x, values)
        if value is not None
    ]
    total = len(points)
    return points[:limit], total, total > limit


def _series_block(x: list, values: list, ce: list | None, limit: int | None = None) -> dict:
    limit = MAX_VALUES_PER_SAMPLE if limit is None else limit
    points, total, truncated = _points(x, values, limit)
    block: dict[str, Any] = {"points": points, "n_values": total, "truncated": truncated}
    if truncated:
        block["note"] = (
            f"Capped at {limit} values; narrow cycle_start/cycle_end to see the rest."
        )
    if ce is not None:
        kept = {point["cycle"] for point in points}
        block["coulombic_efficiency_pct"] = [
            {"cycle": int(cycle), "value": value}
            for cycle, value in zip(x, ce)
            if value is not None and int(cycle) in kept
        ]
    return block


def shape_result(result: dict, resolved: list[dict], effective: dict, settings: CycleSettings) -> dict:
    """Plain per-sample values taken from a Cycles compute result."""
    column = effective["column"]
    with_ce = column != "coulombic_efficiency_pct"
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
                block.update(_cell_block(entry, column, with_ce))
            samples.append(block)
            continue
        members = [s for s in series if s["group_id"] == item["id"]]
        block = {"kind": "group", "id": item["id"], "name": item["name"]}
        aggregate = aggregates.get(item["id"]) if settings.aggregate_replicates else None
        if aggregate is not None:
            q = aggregate["quantities"][column]
            mean = _series_block(aggregate["x"], q["mean"], None)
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
                {"cell_id": s["cell_id"], "name": s["cell_name"], **_cell_block(s, column, with_ce)}
                for s in members
            ]
        samples.append(block)
    return {"samples": samples}


def _cell_block(entry: dict, column: str, with_ce: bool) -> dict:
    quantities = entry["quantities"]
    block = _series_block(
        entry["x"],
        quantities.get(column, []),
        quantities.get("coulombic_efficiency_pct") if with_ce else None,
    )
    reference = entry.get("retention_reference_mah")
    if reference is not None:
        block["retention_reference_mah"] = reference
    return block


def plain_badges(result: dict) -> list[dict]:
    """Badges as short text; only names and the file name, never a path."""
    badges = []
    for badge in result.get("badges", []):
        item = {"kind": badge.get("kind"), "detail": badge.get("detail")}
        if badge.get("cell_name"):
            item["cell"] = badge["cell_name"]
        if badge.get("file"):
            item["file"] = badge["file"]
        badges.append(item)
    return badges
