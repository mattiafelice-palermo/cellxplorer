"""Read and calculate tools for the MCP bridge (Spec 126.2).

Handlers never write to the library database and never return source paths,
raw headers (``SourceFile.header_meta``), cell notes, non-curated metadata or
activity entries. ``mcp_tools`` registers ``READ_TOOLS``; this module does not
import it so the two can be imported in either order.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import Analysis, Cell, Folder, FolderCell, ReplicateGroup, ReplicateGroupCell
from . import mcp_access, mcp_cycle_metrics, mcp_cycles, mcp_discovery, mcp_explain, mcp_families
from .mcp_cycles import CycleSettings, SampleRef, ToolInputError, _Strict

# Cell-level facts the app already shows that are safe to return. Everything
# else in CellMetadata (user entries, notes, override.*) stays private.
CURATED_METADATA_KEYS = (
    "charge_cutoff_v",
    "discharge_cutoff_v",
    "record_interval_s",
    "source_format",
    "technique",
)


# next_offset is the offset of the next page, or None on the last page.
_page = mcp_discovery.page
_escape_like = mcp_discovery.escape_like


# ----------------------------------------------------------------- find_samples


class FindSamplesInput(_Strict):
    query: str | None = Field(None, max_length=200, description="Case-insensitive part of a cell or group name.")
    kind: Literal["cell", "group", "any"] = "any"
    include_archived: bool = False
    filters: mcp_discovery.SampleFilters | None = Field(
        None,
        description=(
            "Scientific facts a cell must have (all must hold). Filters describe cells, so when "
            "any filter is given only cells are returned."
        ),
    )
    path_contains: str | None = Field(
        None,
        min_length=1,
        max_length=300,
        description=(
            "Case-insensitive part of any source file's path. Only accepted when the scientist shares "
            "'File paths and checksums' in Settings → AI connection. Only cells are returned."
        ),
    )
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0)


def _cell_summary(db: Session, cell: Cell, info: dict | None = None) -> dict:
    from ..routers import library

    try:
        listing = library.cell_dict(db, cell, tag_names=[], include_metadata=False)
        sources, cycles = listing["n_files"], (listing["total_cycles"] if listing["cycle_count_ready"] else None)
    except Exception:  # a Cell without its single source chain must not break a listing
        sources, cycles = 0, None
    summary = {
        "kind": "cell",
        "id": cell.id,
        "name": cell.name,
        "archived": bool(cell.archived),
        "n_sources": sources,
        "n_cycles": cycles,
    }
    if info is None:
        info = mcp_discovery.cell_facts(db, [cell.id])[cell.id]
    summary["facts"] = mcp_discovery.public_facts(info)
    return summary


def _find_samples(db: Session, args: FindSamplesInput) -> dict:
    access = mcp_access.current()
    filters = args.filters
    has_filters = filters is not None and bool(filters.model_dump(exclude_none=True))
    path_cells: set[int] | None = None
    if args.path_contains:
        if not access.share_paths:
            raise ToolInputError(
                "path_contains needs 'File paths and checksums' to be shared; the scientist can tick it in "
                "Settings → AI connection."
            )
        from . import mcp_sources

        path_cells = mcp_sources.cells_with_path(db, args.path_contains)
        has_filters = True
    cell_rows: list[tuple[int, str]] = []
    loaded: dict[int, dict] = {}
    # Hidden names: the text matches the labels ("Cell 17"), never the real names, so a guess
    # cannot be confirmed; the order is by ID because the real names' order would reveal them.
    sql_query = None if access.hide_names else args.query
    if args.kind in ("cell", "any"):
        cell_rows, loaded = mcp_discovery.find_cell_ids(
            db, sql_query, args.include_archived, filters if filters is not None and filters.model_dump(exclude_none=True) else None
        )
        cell_rows = [(cid, name) for cid, name in cell_rows if access.cell_ok(cid)]
        if path_cells is not None:
            cell_rows = [(cid, name) for cid, name in cell_rows if cid in path_cells]
    needle = (args.query or "").strip().lower()
    pattern = f"%{_escape_like(needle)}%" if needle and not access.hide_names else None
    rows: list[tuple[str, str, int]] = [("cell", name, cid) for cid, name in cell_rows]
    if args.kind in ("group", "any") and not has_filters:
        query = select(ReplicateGroup.id, ReplicateGroup.name)
        if pattern:
            query = query.where(func.lower(ReplicateGroup.name).like(pattern, escape="\\"))
        rows += [("group", name, gid) for gid, name in db.execute(query) if access.group_ok(gid)]
    if access.hide_names:
        if needle:
            rows = [
                row for row in rows
                if needle in (mcp_access.cell_label(row[2]) if row[0] == "cell" else mcp_access.group_label(row[2])).lower()
            ]
        rows.sort(key=lambda row: (row[0], row[2]))
    else:
        rows.sort(key=lambda row: (row[1].lower(), row[0], row[2]))
    page = rows[args.offset : args.offset + args.limit]
    missing = [ident for kind, _name, ident in page if kind == "cell" and ident not in loaded]
    if missing:
        loaded.update(mcp_discovery.cell_facts(db, missing))
    cells = mcp_discovery.load_cells(db, [ident for kind, _name, ident in page if kind == "cell"])
    group_ids = [ident for kind, _name, ident in page if kind == "group"]
    groups = {
        group.id: group
        for group in db.scalars(
            select(ReplicateGroup).where(ReplicateGroup.id.in_(group_ids)).options(selectinload(ReplicateGroup.cell_links))
        )
    } if group_ids else {}
    items: list[dict] = []
    for kind, name, ident in page:
        if kind == "cell":
            cell = cells.get(ident) or db.get(Cell, ident)
            items.append(_cell_summary(db, cell, loaded[ident]))
        else:
            group = groups.get(ident) or db.get(ReplicateGroup, ident)
            items.append(
                {"kind": "group", "id": group.id, "name": group.name, "n_members": len(group.cell_links)}
            )
    result = {
        "summary": f"{len(rows)} sample(s) matched; showing {len(items)}.",
        **_page(args.limit, args.offset, len(rows)),
        "samples": items,
    }
    if has_filters:
        result["note"] = "Filters describe cells, so replicate groups are not listed."
    return result


# --------------------------------------------------------------- inspect_sample


class InspectSampleInput(_Strict):
    kind: Literal["cell", "group"]
    id: int = Field(ge=1)


def _inspect_cell(db: Session, cell: Cell) -> dict:
    from ..routers import library
    from . import analysis_engine as engine

    info = library.cell_dict(db, cell, tag_names=[], include_metadata=False)
    from . import mcp_sources

    sources = []
    for position, link in enumerate(engine.ordered_cell_source_links(cell), start=1):
        source = link.file
        sources.append(
            {
                **mcp_sources.source_fields(source, position),
                "record_count": source.row_count,
                "parse_status": source.parse_status,
                "file_status": source.location_status,
            }
        )
    scientific = info["scientific_metadata"]
    metadata: dict[str, Any] = {
        key: {"value": value["effective_value"], "origin": _origin(value)}
        for key, value in scientific.items()
        if value["effective_value"] is not None
    }
    stored = {
        entry.key: entry.value
        for entry in cell.metadata_entries
        if entry.key in CURATED_METADATA_KEYS
    }
    metadata.update({key: {"value": value, "origin": "source file"} for key, value in stored.items()})
    access = mcp_access.current()
    groups = [
        {"id": group.id, "name": group.name}
        for group in db.scalars(
            select(ReplicateGroup)
            .join(ReplicateGroupCell, ReplicateGroupCell.group_id == ReplicateGroup.id)
            .where(ReplicateGroupCell.cell_id == cell.id)
            .order_by(ReplicateGroup.name)
        )
        if access.group_ok(group.id)
    ]
    detail = mcp_discovery.cell_facts(db, [cell.id])[cell.id]
    by_position = {i: src for i, src in enumerate(detail["sources"], start=1)}
    for source in sources:
        extra = by_position.get(source["position"]) or {}
        source["system"] = extra.get("system")
        source["technique"] = extra.get("technique")
        source["start_time"] = extra.get("start_time")
    folders = [
        {"id": fid, "name": name}
        for fid, name in db.execute(
            select(Folder.id, Folder.name)
            .join(FolderCell, FolderCell.folder_id == Folder.id)
            .where(FolderCell.cell_id == cell.id)
            .order_by(Folder.name)
        )
        if access.folder_ok(fid)
    ]
    facts = mcp_discovery.public_facts(detail)
    result = {
        "summary": f"Cell '{cell.name}' with {len(sources)} source(s).",
        "kind": "cell",
        "id": cell.id,
        "name": cell.name,
        "archived": bool(cell.archived),
        "cycling_status": cell.cycling_status,
        "monitoring": mcp_sources.monitoring_of(db, cell),
        "n_cycles": info["total_cycles"] if info["cycle_count_ready"] else None,
        "sources": sources,
        "facts": facts,
        "tags": detail["tags"],
        "folders": folders,
        "metadata": metadata,
        "replicate_groups": groups,
    }
    _add_shared_fields(result, cell, access)
    return result


MAX_SHARED_NOTE_CHARS = 4000
MAX_SHARED_METADATA = 50
MAX_SHARED_VALUE_CHARS = 500
# Entries that identify equipment or a person's own tracking number are never shared, ticked or not.
NEVER_SHARED_KEY_WORDS = ("barcode", "remark", "device", "serial")


def shareable_metadata_key(key: str) -> bool:
    """Whether a metadata entry is the scientist's own entry that may be shared once ticked.

    Everything the import writes from a source file's header (the whole curated summary: barcode,
    channel, device, remarks, start time, ...) is excluded, as are raw copies, overrides, the curated
    facts and keys that name equipment or a tracking number.
    """
    from .cell_merge import HEADER_SUMMARY_KEYS

    return (
        not key.startswith(("override.", "raw."))
        and not any(word in key.lower() for word in NEVER_SHARED_KEY_WORDS)
        and key not in CURATED_METADATA_KEYS
        and key not in mcp_discovery._FACT_METADATA_KEYS
        and key not in HEADER_SUMMARY_KEYS
    )


def _add_shared_fields(result: dict, cell: Cell, access: "mcp_access.Access") -> None:
    """Fields the scientist ticked in Settings -> AI connection (Spec 126.14); all off by default."""
    if access.share_channel:
        from . import analysis_engine as engine

        for source, link in zip(result["sources"], engine.ordered_cell_source_links(cell)):
            source["channel"] = link.file.channel
    if access.share_notes:
        notes = (cell.description or "").strip()
        result["notes"] = notes[:MAX_SHARED_NOTE_CHARS] if notes else None
    if access.share_metadata:
        entries = {
            entry.key: entry.value[:MAX_SHARED_VALUE_CHARS]
            for entry in sorted(cell.metadata_entries, key=lambda e: e.key)
            if shareable_metadata_key(entry.key)
        }
        result["user_metadata"] = dict(list(entries.items())[:MAX_SHARED_METADATA])


def _origin(value: dict) -> str:
    if value["override_value"]:
        return "user override"
    if value["legacy_value"]:
        return "user entry"
    return "source file"


def _inspect_group(db: Session, group: ReplicateGroup) -> dict:
    members = []
    links = sorted(group.cell_links, key=lambda item: item.position)
    loaded = mcp_discovery.load_cells(db, [link.cell_id for link in links])
    ordered = [loaded.get(link.cell_id) for link in links]
    ordered = [cell for cell in ordered if cell is not None]
    infos = mcp_discovery.cell_facts(db, [cell.id for cell in ordered])
    for cell in ordered:
        brief = mcp_discovery.public_facts(infos[cell.id])
        members.append(
            {
                "id": cell.id,
                "name": cell.name,
                "archived": bool(cell.archived),
                "active_mass_mg": brief["active_mass_mg"],
                "nominal_capacity_mah": brief["nominal_capacity_mah"],
                "n_cycles": brief["cycle_count"],
                "source_formats": brief["source_formats"],
            }
        )
    return {
        "summary": f"Replicate group '{group.name}' with {len(members)} member(s).",
        "kind": "group",
        "id": group.id,
        "name": group.name,
        "n_members": len(members),
        "members": members,
    }


def _inspect_sample(db: Session, args: InspectSampleInput) -> dict:
    if args.kind == "cell":
        cell = db.get(Cell, args.id)
        if cell is None:
            raise ToolInputError(f"No cell with ID {args.id}.")
        return _inspect_cell(db, cell)
    group = db.get(ReplicateGroup, args.id)
    if group is None:
        raise ToolInputError(f"No replicate group with ID {args.id}.")
    return _inspect_group(db, group)


# -------------------------------------------------------------- list_analyses


class ListAnalysesInput(_Strict):
    query: str | None = Field(None, max_length=200, description="Case-insensitive part of the analysis title.")
    folder_id: int | None = Field(None, ge=1, description="Only analyses filed in this folder.")
    unfiled_only: bool = Field(False, description="Only analyses that are in no folder.")
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0)


_plot_family = mcp_discovery.plot_family


def _list_analyses(db: Session, args: ListAnalysesInput) -> dict:
    where = []
    needle = (args.query or "").strip().lower()
    if needle and not mcp_access.current().hide_names:
        where.append(func.lower(Analysis.title).like(f"%{_escape_like(needle)}%", escape="\\"))
    if args.folder_id is not None and args.unfiled_only:
        raise ToolInputError("Use either folder_id or unfiled_only, not both.")
    if args.folder_id is not None:
        where.append(Analysis.folder_id == args.folder_id)
    if args.unfiled_only:
        where.append(Analysis.folder_id.is_(None))
    access = mcp_access.current()
    if access.restricted:
        where.append(Analysis.id.in_(access.analyses or [0]))
    if access.hide_names and needle:
        # Hidden names: match the labels ("Analysis 8"), not the real titles.
        ids = [i for (i,) in db.execute(select(Analysis.id).where(*where)) if needle in mcp_access.analysis_label(i).lower()]
        where.append(Analysis.id.in_(ids or [0]))
    total = int(db.scalar(select(func.count()).select_from(Analysis).where(*where)) or 0)
    rows = db.scalars(
        select(Analysis)
        .where(*where)
        .order_by(Analysis.modified_at.desc(), Analysis.id.desc())
        .offset(args.offset)
        .limit(args.limit)
    ).all()
    folder_ids = {row.folder_id for row in rows if row.folder_id is not None}
    folders = (
        {folder.id: folder.name for folder in db.scalars(select(Folder).where(Folder.id.in_(folder_ids)))}
        if folder_ids
        else {}
    )
    items = []
    for row in rows:
        spec = row.spec or {}
        items.append(
            {
                "id": row.id,
                "title": row.title,
                "folder": folders.get(row.folder_id),
                "sample_count": len((spec.get("selection") or {}).get("entries") or []),
                "saved_plots": [
                    {"id": str(plot.get("id")), "name": str(plot.get("name") or "Saved plot"), "family": _plot_family(plot)}
                    for plot in (spec.get("saved_plots") or [])
                    if plot.get("id")
                ],
            }
        )
    return {
        "summary": f"{total} analysis(es) matched; showing {len(items)}.",
        **_page(args.limit, args.offset, total),
        "analyses": items,
    }


# ------------------------------------------------------------- get_saved_plot


class GetSavedPlotInput(_Strict):
    analysis_id: int = Field(ge=1)
    plot_id: str = Field(min_length=1, max_length=200)
    include_figure: bool = True


def _entry_names(db: Session, entries: list[dict]) -> list[dict]:
    out = []
    access = mcp_access.current()
    for entry in entries:
        kind = entry.get("kind")
        ref_id = entry.get("ref_id")
        if not mcp_access.entry_sample_ok(access, entry):
            # A sample outside the shared folders: its identity stays private (Spec 126.14).
            out.append({"kind": "group" if kind == "replicate_group" else "cell", "name": None, "outside_shared_folders": True})
        elif kind == "replicate_group":
            row = db.get(ReplicateGroup, ref_id)
            out.append({"kind": "group", "id": ref_id, "name": row.name if row else None})
        else:
            row = db.get(Cell, ref_id)
            out.append({"kind": "cell", "id": ref_id, "name": row.name if row else None})
    return out


def _plot_settings_in_plain_terms(plot: dict) -> dict:
    family = _plot_family(plot)
    presentation = plot.get("presentation") or {}
    computation = plot.get("computation") or {}
    aggregation = plot.get("aggregation") or {}
    settings: dict[str, Any] = {"family": family}
    if family != "cycles":
        return mcp_discovery.plain_settings(plot)
    catalog = mcp_cycles.quantity_catalog()
    quantity = presentation.get("quantity") or mcp_cycles.DEFAULT_QUANTITY
    entry = catalog.get(quantity)
    cycle_range = computation.get("cycle_range") or {}
    reference = computation.get("retention_reference") or {}
    settings.update(
        {
            "quantity": quantity,
            "quantity_label": entry["label"] if entry else None,
            "per_gram": bool(presentation.get("normalize_by_mass")),
            "cycle_start": cycle_range.get("start", 1),
            "cycle_end": cycle_range.get("end"),
            "retention_reference": {
                "mode": reference.get("mode", "max_first_n"),
                "n": reference.get("n"),
                "cycle": reference.get("cycle"),
            },
            "aggregate_replicates": aggregation.get("mode", "replicate_mean") == "replicate_mean",
            "show_individual_cells": bool(presentation.get("show_individual_cells", True)),
            "x_axis": presentation.get("cycles_x_axis") or "cycle",
            "fec_convention": (computation.get("fec") or {}).get("convention", "combined_throughput"),
            "hide_diagnostic_cycles": bool(presentation.get("hide_diagnostic_cycles", False)),
            "reindex_diagnostic_cycles": bool(presentation.get("reindex_diagnostic_cycles", False)),
            "diagnostic_tolerance": presentation.get("diagnostic_tolerance", mcp_cycles.DEFAULT_DIAGNOSTIC_TOLERANCE),
            "ce_overlay": bool(presentation.get("ce_overlay", True)),
            "dispersion": aggregation.get("dispersion", "std"),
            "min_n_for_band": aggregation.get("min_n_for_band", 2),
            "exclude_check_cycles_every_n": computation.get("exclude_check_cycles_every_n", 0),
            "cycle_pairing": computation.get("cycle_pairing") or "programmed",
        }
    )
    return settings


def _direct_cell_hidden(exclusions: list[dict], cell_id: int) -> bool:
    """Whether the plot hides the cell's own selection entry.

    Exclusions name the entry they apply to (``analysis_engine.exclusion_for_unit``);
    hiding the cell inside a group entry does not hide its direct entry.
    """
    return any(
        item.get("cell_id") == cell_id
        and item.get("entry_kind") in (None, "cell")
        and item.get("entry_ref_id") in (None, cell_id)
        for item in exclusions
    )


def _get_saved_plot(db: Session, args: GetSavedPlotInput) -> dict:
    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    spec = analysis.spec or {}
    plot = next(
        (item for item in spec.get("saved_plots") or [] if str(item.get("id")) == args.plot_id), None
    )
    if plot is None:
        raise ToolInputError(f"Analysis {args.analysis_id} has no saved plot '{args.plot_id}'.")
    entries = (spec.get("selection") or {}).get("entries") or []
    plot_selection = plot.get("selection") or {}
    hidden_groups = set(plot_selection.get("hidden_replicate_group_ids") or [])
    exclusions = plot_selection.get("exclusions") or []
    samples = _entry_names(db, entries)
    for sample in samples:
        sample["hidden_in_plot"] = (
            sample.get("id") in hidden_groups
            if sample["kind"] == "group"
            else _direct_cell_hidden(exclusions, sample.get("id"))
        )
    result: dict[str, Any] = {
        "summary": f"Saved plot '{plot.get('name') or 'Saved plot'}' of analysis '{analysis.title}'.",
        "analysis": {"id": analysis.id, "title": analysis.title},
        "plot": {
            "id": str(plot.get("id")),
            "name": str(plot.get("name") or "Saved plot"),
            "family": _plot_family(plot),
            "subtitle": plot.get("subtitle") or None,
        },
        "samples": samples,
        "settings": _plot_settings_in_plain_terms(plot),
    }
    if not args.include_figure:
        return result
    outside = mcp_access.figure_problem(mcp_access.current(), spec, plot)
    if outside is not None:
        result["figure"] = {"cached": False, "note": outside}
        return result
    figure = None if mcp_access.current().hide_names else _cached_figure(db, analysis, plot)
    if figure is None and mcp_access.current().hide_names:
        result["figure"] = {
            "cached": False,
            "note": (
                "Real names are hidden from the AI provider, and a saved figure shows them. "
                "Draw this plot from a task (start_task_from_analysis, then render_figure) to get a labelled figure."
            ),
        }
        return result
    if figure is None:
        result["figure"] = {
            "cached": False,
            "note": "No cached figure exists for this plot's current data and settings.",
        }
        return result
    result["figure"] = {"cached": True, "has_image": figure["image"] is not None, "has_svg": figure["svg"] is not None}
    extra: list[dict] = []
    if figure["image"] is not None:
        mime, data = figure["image"]
        extra.append({"type": "image", "data": data, "mimeType": mime})
    if figure["svg"] is not None:
        extra.append(
            {
                "type": "resource",
                "resource": {
                    "uri": f"cellxplorer://analysis/{analysis.id}/plot/{plot.get('id')}.svg",
                    "mimeType": "image/svg+xml",
                    "text": figure["svg"],
                },
            }
        )
    result["_extra_content"] = extra
    return result


def _cached_figure(db: Session, analysis: Analysis, plot: dict) -> dict | None:
    """The already-rendered thumbnail/SVG for the plot's current data, if any."""
    from . import analysis_cache, analysis_refresh

    try:
        revision = analysis_refresh.require_current(db, analysis.spec)
        data_signature = analysis_cache.saved_plot_data_signature(db, analysis, plot)
    except Exception:
        return None
    plot_id = str(plot.get("id"))
    thumbnail = analysis_cache.load_latest_thumbnail(
        analysis.id, plot_id, "saved", expected_data_signature=data_signature
    )
    svg = analysis_cache.load_latest_svg(analysis.id, plot_id, expected_data_signature=data_signature)
    if thumbnail is None and svg is None:
        return None
    image = None
    if thumbnail is not None and thumbnail.startswith("data:") and ";base64," in thumbnail:
        header, data = thumbnail.split(";base64,", 1)
        image = (header[len("data:"):], data)
    current = analysis_refresh.snapshot(db, analysis.spec)
    if current["status"] or current["revision"] != revision:
        return None
    return {"image": image, "svg": svg}


# ---------------------------------------------------- cycle values / validation


MAX_QUANTITIES = 8


class CycleValuesInput(_Strict):
    samples: list[SampleRef] = Field(min_length=1, max_length=mcp_cycles.MAX_SAMPLES)
    settings: CycleSettings = Field(default_factory=CycleSettings)
    quantities: list[str] | None = Field(
        None,
        min_length=1,
        max_length=MAX_QUANTITIES,
        description=(
            f"Several quantities in one call (1-{MAX_QUANTITIES}, distinct Cycles-tab keys). Exclusive with "
            "settings.quantity. One calculation serves all of them: every block has the same samples, "
            "cycle range and settings, and carries its own key, label, unit and caps."
        ),
    )


def _get_many_cycle_values(db: Session, args: CycleValuesInput, kept: dict | None) -> dict:
    """Several quantities from ONE cycle calculation (Spec 126.16)."""
    from . import analysis_engine as engine
    from .cycles_compute import compute_cycles_result

    if "quantity" in args.settings.model_fields_set:
        raise ToolInputError("Give either quantities or settings.quantity, not both.")
    quantities = list(args.quantities or [])
    if len(set(quantities)) != len(quantities):
        raise ToolInputError("quantities must be distinct.")
    per_quantity: list[tuple[CycleSettings, dict]] = []
    problems: list[str] = []
    resolved: list[dict] = []
    for key in quantities:
        settings = args.settings.model_copy(update={"quantity": key})
        effective, found, resolved = mcp_cycles.validate(db, args.samples, settings)
        for problem in found:
            problems.append(problem)
        per_quantity.append((settings, effective))
    problems = list(dict.fromkeys(problems))
    if problems:
        raise ToolInputError("Cannot calculate: " + " ".join(problems))
    first_settings = per_quantity[0][0]
    spec = mcp_cycles.cycles_spec(args.samples, first_settings, "MCP cycle values", kept)
    try:
        result = compute_cycles_result(db, spec, None, background=True)
    except engine.CanonicalCyclingUnavailable as error:
        raise ToolInputError(str(error)) from error
    first_effective = per_quantity[0][1]
    hidden = mcp_cycles.hidden_diagnostic_cycles(result, spec)
    shown = mcp_cycles.without_diagnostic_cycles(result, set(hidden), bool(first_effective["reindex_diagnostic_cycles"]))
    blocks: list[dict] = []
    capped = False
    for settings, effective in per_quantity:
        shaped = mcp_cycles.shape_result(shown, resolved, effective, settings)
        capped = capped or any(
            block.get("truncated")
            for sample in shaped["samples"]
            for block in [sample, sample.get("mean") or {}, *(sample.get("members") or [])]
        )
        blocks.append(
            {
                "key": effective["quantity"],
                "label": effective["quantity_label"],
                "unit": effective["unit"],
                **shaped,
            }
        )
    common = {
        key: value
        for key, value in first_effective.items()
        if key not in ("quantity", "quantity_label", "unit", "column")
    }
    out: dict[str, Any] = {
        "summary": (
            f"{len(blocks)} quantities for {len(resolved)} sample(s), cycles "
            f"{first_effective['cycle_start']}-{first_effective['cycle_end'] or 'last'}."
            + (" Some series were capped; narrow the cycle range." if capped else "")
        ),
        "quantities": blocks,
        "settings": common,
        "data_signature": result.get("data_signature"),
        "badges": mcp_cycles.plain_badges(result),
    }
    if args.settings.hide_diagnostic_cycles:
        out["diagnostic_cycles_hidden"] = hidden
    return out


def _get_cycle_values(db: Session, args: CycleValuesInput, kept: dict | None = None) -> dict:
    from . import analysis_engine as engine
    from .cycles_compute import compute_cycles_result

    if args.quantities is not None:
        return _get_many_cycle_values(db, args, kept)
    effective, problems, resolved = mcp_cycles.validate(db, args.samples, args.settings)
    if problems:
        raise ToolInputError("Cannot calculate: " + " ".join(problems))
    spec = mcp_cycles.cycles_spec(args.samples, args.settings, "MCP cycle values", kept)
    try:
        result = compute_cycles_result(db, spec, None, background=True)
    except engine.CanonicalCyclingUnavailable as error:
        raise ToolInputError(str(error)) from error
    hidden = mcp_cycles.hidden_diagnostic_cycles(result, spec)
    shown = mcp_cycles.without_diagnostic_cycles(result, set(hidden), bool(effective["reindex_diagnostic_cycles"]))
    shaped = mcp_cycles.shape_result(shown, resolved, effective, args.settings)
    if args.settings.hide_diagnostic_cycles:
        shaped["diagnostic_cycles_hidden"] = hidden
    capped = any(
        block.get("truncated")
        for sample in shaped["samples"]
        for block in [sample, sample.get("mean") or {}, *(sample.get("members") or [])]
    )
    return {
        "summary": (
            f"{effective['quantity_label']} for {len(resolved)} sample(s), cycles "
            f"{effective['cycle_start']}-{effective['cycle_end'] or 'last'}."
            + (" Some series were capped; narrow the cycle range." if capped else "")
        ),
        "quantity": {
            "key": effective["quantity"],
            "label": effective["quantity_label"],
            "unit": effective["unit"],
        },
        "settings": effective,
        "data_signature": result.get("data_signature"),
        **shaped,
        "badges": mcp_cycles.plain_badges(result),
    }


class ValidateCycleSettingsInput(_Strict):
    samples: list[SampleRef] = Field(min_length=1, max_length=mcp_cycles.MAX_SAMPLES)
    settings: CycleSettings = Field(default_factory=CycleSettings)


def _validate_cycle_settings(db: Session, args: ValidateCycleSettingsInput) -> dict:
    effective, problems, resolved = mcp_cycles.validate(db, args.samples, args.settings)
    return {
        "summary": "Settings are valid." if not problems else f"{len(problems)} problem(s) found.",
        "valid": not problems,
        "problems": problems,
        "effective_settings": effective,
        "samples": [{"kind": item["kind"], "id": item["id"], "name": item["name"]} for item in resolved],
    }


# ------------------------------------------------------------------- registry

READ_TOOLS: list[dict[str, Any]] = [
    {
        "name": "find_samples",
        "read_only": True,
        "category": "read",
        "description": (
            "Find cells and replicate groups by part of their name and/or scientific facts (filters: "
            "active material, active mass, nominal capacity, electrode area, cycle count, source "
            "format, system, technique, start and update dates, cycling status, tags, folder, "
            "replicate group, same protocol as another cell). Returns IDs, names, archived state, "
            "number of sources and cycles and each cell's facts; member count for groups. Paged. path_contains finds "
            "cells by part of a source file's path (only when the scientist shares file paths)."
        ),
        "input_model": FindSamplesInput,
        "handler": _find_samples,
    },
    {
        "name": "inspect_sample",
        "read_only": True,
        "category": "read",
        "description": (
            "Describe one cell (ordered source files by file name with source_id, format, size, modified "
            "time, first and last point times, system, technique, start time, cycle and record counts and "
            "availability; scientific facts such as active mass and nominal capacity; tags, folders, "
            "replicate groups; monitoring) or one replicate group (members with brief facts). Source paths "
            "and checksums only when the scientist shares them; never raw headers, barcodes, remarks or "
            "device information. monitoring.status 'active' means CellXplorer re-checks the cell's last "
            "source file for new data; it does not mean the cycler is running."
        ),
        "input_model": InspectSampleInput,
        "handler": _inspect_sample,
    },
    {
        "name": "list_analyses",
        "read_only": True,
        "category": "read",
        "description": "List analyses with their folder, number of samples and saved plots; filter by title, folder or unfiled. Paged.",
        "input_model": ListAnalysesInput,
        "handler": _list_analyses,
    },
    {
        "name": "get_saved_plot",
        "read_only": True,
        "category": "read",
        "description": (
            "Describe one saved plot of an analysis (family, samples, main settings) and, when a "
            "figure is already cached for its current data, return it as a PNG image and an SVG "
            "resource. The cached figure is the app's small card preview; to inspect the plot "
            "itself at a readable size, use render_saved_plot."
        ),
        "input_model": GetSavedPlotInput,
        "handler": _get_saved_plot,
    },
    {
        "name": "get_cycle_values",
        "read_only": True,
        "category": "read",
        "description": (
            "Calculate per-cycle values of one Cycles-tab quantity for 1-20 cells or replicate "
            "groups, exactly as the Cycles tab does (replicate mean with spread, optional "
            "individual cells, retention reference, coulombic efficiency). Pass quantities (1-8 keys) "
            "instead of settings.quantity to get several quantities from one calculation, one block each. At most "
            f"{mcp_cycles.MAX_VALUES_PER_SAMPLE} values per series; narrow the cycle range if capped."
        ),
        "input_model": CycleValuesInput,
        "handler": _get_cycle_values,
    },
    {
        "name": "validate_cycle_settings",
        "read_only": True,
        "category": "read",
        "description": (
            "Check Cycles settings without calculating: returns the effective settings after "
            "defaults and the exact problems (unknown quantity, end before start, missing mass)."
        ),
        "input_model": ValidateCycleSettingsInput,
        "handler": _validate_cycle_settings,
    },
    *mcp_discovery.DISCOVERY_TOOLS,
    *mcp_cycle_metrics.CYCLE_TOOLS,
    *mcp_explain.EXPLAIN_TOOLS,
    *mcp_families.FAMILY_TOOLS,
]
