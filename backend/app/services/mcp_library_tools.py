"""Library change and export tools for the MCP bridge (Spec 126.11, D2 amended, D12, D13).

With the scientist's approval (D10) the assistant can add its plots to an analysis, file an
analysis, create a replicate group, rename a cell and export values, figures and portable
reports into the Downloads folder. Nothing is ever deleted. Every change goes through the same
route function or service the app itself uses, so validation, cache invalidation and uniqueness
rules are the app's, and an analysis is only written with the D12 precondition: a write that
finds the analysis changed since it was read re-reads, merges again and retries once.
"""

from __future__ import annotations

import copy
import logging
import re
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from . import (
    download_files,
    mcp_access,
    mcp_calls,
    mcp_exports,
    mcp_families,
    mcp_render_queue,
    mcp_task_tools,
    mcp_tasks,
    mcp_time_capacity,
    replicate_groups,
)
from . import windows_known_folders
from .mcp_cycles import ToolInputError, _Strict

logger = logging.getLogger(__name__)

WHERE_SAVED = "The file is in your CellXplorer download folder; the header's Downloads list shows it."


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _quoted(text: str, limit: int = 80) -> str:
    return mcp_task_tools._quoted(text, limit)


def log_ai(
    db: Session,
    action: str,
    message: str,
    *,
    category: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
    **details: Any,
) -> None:
    """One activity entry for a library change; names the client and the session, never data values."""
    from .activity_log import record_activity

    details = {k: v for k, v in details.items() if v is not None}
    details["client"] = mcp_tasks.CURRENT_CLIENT.get()
    details["session"] = mcp_tasks.CURRENT_SESSION.get()
    record_activity(
        db,
        category=category,
        action=action,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
    db.commit()


def _http_text(error: HTTPException) -> str:
    detail = error.detail
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    return str(detail)


# ----------------------------------------------------- add_plots_to_analysis


class AddPlotsInput(_Strict):
    task_id: str
    analysis_id: int = Field(ge=1, description="The analysis to add the plots to (IDs from list_analyses).")
    plot_keys: list[str] | None = Field(
        None, max_length=mcp_families.MAX_PLOTS, description="Plots of the task to add; omit for all of them."
    )


def _hide(selection: dict, entries: list[dict], stamp: str) -> None:
    """Hide ``entries`` (samples of the analysis) in one plot's selection, as the app's eye toggle does."""
    for entry in entries:
        if entry["kind"] == "replicate_group":
            hidden = selection.setdefault("hidden_replicate_group_ids", [])
            if entry["ref_id"] not in hidden:
                hidden.append(entry["ref_id"])
            continue
        exclusions = selection.setdefault("exclusions", [])
        already = any(
            e.get("cell_id") == entry["ref_id"]
            and (
                e.get("entry_kind") is None
                or (e.get("entry_kind") == "cell" and e.get("entry_ref_id") in (None, entry["ref_id"]))
            )
            for e in exclusions
        )
        if not already:
            exclusions.append(
                {
                    "cell_id": entry["ref_id"],
                    "entry_kind": "cell",
                    "entry_ref_id": entry["ref_id"],
                    "reason": None,
                    "excluded_at": stamp,
                }
            )


def _key(entry: dict) -> tuple[str, int]:
    return entry["kind"], entry["ref_id"]


def merge_plots_into_spec(analysis_spec: dict, new_plots: list[dict], new_specs: list[dict], task_entries: list[dict]) -> tuple[dict, list[dict], int]:
    """``(merged spec, plots added, samples added)``; the analysis's own plots keep their views.

    Samples belong to the analysis (``selection.entries``). A sample the task brings that the
    analysis lacks is appended and hidden in every existing plot (and in the analysis-level view, which
    mirrors a plot, so the editor opens the analysis unchanged); a sample the analysis has that
    the task lacks is hidden in the new plots.
    """
    spec = copy.deepcopy(analysis_spec)
    selection = spec.setdefault("selection", {})
    entries = selection.setdefault("entries", [])
    existing = spec.get("saved_plots") or []
    taken_ids = {p.get("id") for p in existing}
    fresh = [copy.deepcopy(p) for p in new_plots if p["id"] not in taken_ids]
    if not fresh:
        return spec, [], 0
    names = {str(p.get("name", "")).casefold() for p in existing}
    for plot in fresh:
        base, number = plot["name"], 1
        while plot["name"].casefold() in names:
            number += 1
            plot["name"] = f"{base} ({number})"
        names.add(plot["name"].casefold())

    have = {_key(e) for e in entries}
    wanted = {_key(e) for e in task_entries}
    added = [e for e in task_entries if _key(e) not in have]
    entries.extend(copy.deepcopy(added))
    now = _now_iso()
    if added:
        for plot in existing:
            _hide(plot.setdefault("selection", {}), added, now)
            plot["modified_at"] = now
        if existing:
            _hide(selection, added, now)
    others = [e for e in entries if _key(e) not in wanted]
    for plot in fresh:
        _hide(plot["selection"], others, now)

    if not existing:
        # The first saved plot defines the analysis-level view the editor aligns to on opening.
        first = fresh[0]
        spec["computation"] = copy.deepcopy(first["computation"])
        spec["aggregation"] = copy.deepcopy(first["aggregation"])
        spec["presentation"] = copy.deepcopy(first["presentation"])
        selection["exclusions"] = copy.deepcopy(first["selection"].get("exclusions") or [])
        selection["hidden_replicate_group_ids"] = copy.deepcopy(
            first["selection"].get("hidden_replicate_group_ids") or []
        )
    protocol, dcir = mcp_families.merge_segments([spec, *new_specs])
    if protocol or "protocol_segments" in spec:
        spec["protocol_segments"] = protocol
    if dcir or "dcir_segments" in spec:
        spec["dcir_segments"] = dcir
    spec["saved_plots"] = [*existing, *fresh]
    return spec, fresh, len(added)


def _add_plots_to_analysis(db: Session, args: AddPlotsInput) -> dict:
    from ..models import Analysis
    from ..routers import analyses as analyses_router

    data = mcp_tasks.all_plots(args.task_id)
    keys = [p["plot_key"] for p in data["plots"]]
    wanted_keys = list(dict.fromkeys(args.plot_keys)) if args.plot_keys else keys
    unknown = [k for k in wanted_keys if k not in keys]
    if unknown:
        raise ToolInputError(f"The task has no plot '{unknown[0]}'. Its plots are: {', '.join(keys)}.")
    _spec, plots, data, plot_specs = mcp_task_tools.task_specs_and_plots(db, args.task_id)
    chosen = [(e, p, s) for e, p, s in zip(data["plots"], plots, plot_specs) if e["plot_key"] in wanted_keys]
    for entry, _plot, _spec in chosen:
        _effective, problems, _resolved = mcp_families.validate(db, entry["family"], data["samples"], entry["settings"])
        if problems:
            prefix = f"{entry['name']}: " if len(data["plots"]) > 1 else ""
            raise ToolInputError("Cannot add: " + prefix + " ".join(problems))
    task_entries = mcp_families._entries(data["samples"])
    new_plots = [p for _e, p, _s in chosen]
    new_specs = [s for _e, _p, s in chosen]

    for attempt in (1, 2):
        db.expire_all()
        analysis = db.get(Analysis, args.analysis_id)
        if analysis is None:
            raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
        expected = analysis.modified_at.isoformat()
        merged, added, new_samples = merge_plots_into_spec(analysis.spec or {}, new_plots, new_specs, task_entries)
        if not added:
            return {
                "summary": f"Those plots are already in analysis '{analysis.title}'; nothing changed.",
                "analysis_id": analysis.id,
                "title": analysis.title,
                "added_plots": [],
                "already_present": [p["id"] for p in new_plots],
            }
        try:
            analyses_router.update_analysis(
                analysis.id, analyses_router.AnalysisUpdate(spec=merged, expected_modified_at=expected), db
            )
            break
        except HTTPException as error:
            code = error.detail.get("code") if isinstance(error.detail, dict) else None
            db.rollback()
            if code != "analysis_changed":
                raise ToolInputError(_http_text(error)) from None
            if attempt == 2:
                raise ToolInputError(
                    "The analysis was changed elsewhere while its plots were being added, twice in a row; "
                    "nothing was changed. Try again."
                ) from None
    plural = "" if len(added) == 1 else "s"
    log_ai(
        db,
        "ai_add_plots_to_analysis",
        f"An AI client added {len(added)} plot{plural} to analysis '{analysis.title}'.",
        category="analysis",
        entity_type="analysis",
        entity_id=analysis.id,
        task=args.task_id,
        plots=len(added),
        new_samples=new_samples,
    )
    mcp_tasks.add_action(args.task_id, f"Added {len(added)} plot{plural} to analysis '{analysis.title}'")
    return {
        "summary": f"Added {len(added)} plot{plural} to analysis '{analysis.title}'.",
        "analysis_id": analysis.id,
        "title": analysis.title,
        "added_plots": [{"plot_id": p["id"], "name": p["name"]} for p in added],
        "new_samples": new_samples,
        "note": (
            "New samples are hidden in the analysis's earlier plots; thumbnails refresh the next "
            "time the analysis is opened in CellXplorer."
            if new_samples
            else "Thumbnails refresh the next time the analysis is opened in CellXplorer."
        ),
    }


# ---------------------------------------------------------------- file_analysis


class FileAnalysisInput(_Strict):
    analysis_id: int = Field(ge=1)
    folder_id: int | None = Field(None, ge=1, description="The folder to file the analysis in (IDs from browse_folders).")
    unfile: bool = Field(False, description="True to take the analysis out of its folder.")

    @model_validator(mode="after")
    def _one_target(self):
        if (self.folder_id is None) == (not self.unfile):
            raise ValueError("Give either folder_id or unfile true, not both and not neither.")
        return self


def _file_analysis(db: Session, args: FileAnalysisInput) -> dict:
    from ..models import Analysis, Folder
    from ..routers import analyses as analyses_router

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    if args.unfile and mcp_access.current().restricted:
        # An analysis taken out of every folder would leave the folders shared with the assistant.
        raise ToolInputError("Only the shared folders are available; file the analysis in one of them instead.")
    before = analysis.folder_id
    try:
        analyses_router.update_analysis(
            analysis.id,
            analyses_router.AnalysisUpdate(folder_id=args.folder_id, unfile=args.unfile),
            db,
        )
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(_http_text(error)) from None
    db.expire_all()
    analysis = db.get(Analysis, args.analysis_id)
    folder = db.get(Folder, analysis.folder_id) if analysis.folder_id else None
    place = f"folder '{folder.name}'" if folder else "no folder"
    log_ai(
        db,
        "ai_file_analysis",
        f"An AI client filed analysis '{analysis.title}' in {place}.",
        category="analysis",
        entity_type="analysis",
        entity_id=analysis.id,
        previous_folder_id=before,
        folder_id=analysis.folder_id,
    )
    return {
        "summary": f"Analysis '{analysis.title}' is now in {place}.",
        "analysis_id": analysis.id,
        "title": analysis.title,
        "folder": {"id": folder.id, "name": folder.name} if folder else None,
        "previous_folder_id": before,
    }


# ------------------------------------------------------ create_replicate_group


class CreateGroupInput(_Strict):
    name: str = Field(min_length=1, max_length=200, description="Name of the new replicate group.")
    cell_ids: list[int] = Field(min_length=2, max_length=50, description="At least two cells (IDs from find_samples).")
    folder_ids: list[int] = Field(default_factory=list, max_length=20, description="Folders to place the group in.")


def _create_replicate_group(db: Session, args: CreateGroupInput) -> dict:
    from ..models import ReplicateGroup

    name = args.name.strip()
    cell_ids = list(dict.fromkeys(args.cell_ids))
    folder_ids = list(dict.fromkeys(args.folder_ids))
    if not folder_ids and mcp_access.current().default_folder_id is not None:
        # Folder scope: the new group goes into a shared folder, the first by default (Spec 126.14).
        folder_ids = [mcp_access.current().default_folder_id]
    try:
        group = replicate_groups.create_group(
            db, name=name, description=None, cell_ids=cell_ids, folder_ids=folder_ids
        )
    except replicate_groups.GroupRuleError as error:
        db.rollback()
        if error.status == 409:
            # A repeat of a lost reply: the same name with the same cells is the same request.
            existing = db.query(ReplicateGroup).filter(ReplicateGroup.name == name).first()
            if existing is not None and not mcp_access.current().group_ok(existing.id):
                # Out of the client's scope: neither its ID nor its existence is revealed.
                raise ToolInputError("A group with this name cannot be created; choose another name.") from None
            if existing is not None and {link.cell_id for link in existing.cell_links} == set(cell_ids):
                return {
                    "summary": f"Replicate group '{existing.name}' already exists with these cells.",
                    "already_existed": True,
                    "group_id": existing.id,
                    "name": existing.name,
                    "cells": len(cell_ids),
                }
        raise ToolInputError(error.detail) from None
    log_ai(
        db,
        "ai_create_replicate_group",
        f"An AI client created replicate group '{group.name}' of {len(cell_ids)} cells.",
        category="library",
        entity_type="replicate_group",
        entity_id=group.id,
        cells=len(cell_ids),
        folders=len(folder_ids),
    )
    return {
        "summary": f"Created replicate group '{group.name}' of {len(cell_ids)} cells.",
        "already_existed": False,
        "group_id": group.id,
        "name": group.name,
        "cells": len(cell_ids),
        "folder_ids": [link.folder_id for link in group.folder_links],
    }


# ------------------------------------------------------------------ rename_cell


class RenameCellInput(_Strict):
    cell_id: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200, description="The new, unique name of the cell.")


def _rename_cell(db: Session, args: RenameCellInput) -> dict:
    from ..models import Cell
    from ..routers import library

    cell = db.get(Cell, args.cell_id)
    if cell is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    previous = cell.name
    name = args.name.strip()
    if not name:
        raise ToolInputError("The name must contain text.")
    if name == previous:
        return {"summary": f"Cell {cell.id} is already named '{previous}'.", "cell_id": cell.id, "name": previous, "changed": False}
    try:
        # Only the name is sent; the route also sets notes and overrides, which no tool may touch.
        library.update_cell(cell.id, library.CellUpdate(name=name), db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(_http_text(error)) from None
    log_ai(
        db,
        "ai_rename_cell",
        f"An AI client renamed cell '{previous}' to '{name}'.",
        category="cell",
        entity_type="cell",
        entity_id=args.cell_id,
        previous_name=previous,
        name=name,
    )
    return {
        "summary": f"Renamed cell {args.cell_id} from '{previous}' to '{name}'. The old name is in the activity log.",
        "cell_id": args.cell_id,
        "previous_name": previous,
        "name": name,
        "changed": True,
    }


# ---------------------------------------------------------------------- exports


def download_folder(db: Session):
    """The configured download folder, or the Windows Downloads folder when none is set (D13)."""
    from ..routers import settings as settings_router

    configured = (settings_router._current_settings(db).download_folder or "").strip()
    if configured:
        folder = download_files.writable_folder(configured)
        if folder is None:
            raise ToolInputError(
                "The download folder chosen in CellXplorer's settings is not available. Choose another "
                "one in Settings, then ask again."
            )
        return folder
    folder = windows_known_folders.known_user_folders()["downloads"]
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise ToolInputError("The Downloads folder could not be opened.") from None
    resolved = download_files.writable_folder(str(folder))
    if resolved is None:
        raise ToolInputError("The Downloads folder is not writable.")
    return resolved


def _stem(*parts: str) -> str:
    text = " - ".join(p.strip() for p in parts if p and p.strip())
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", text).strip(" .-")
    return (text or "CellXplorer export")[:120].rstrip(" .-")


def _export_name(view: dict, task_id: str, extension: str) -> str:
    """A task export's file name; while real names are hidden it carries no library or plot name.

    The file is saved under this name too, so the name in the result is the one on disk.
    """
    if mcp_access.current().hide_names:
        return _stem("CellXplorer export", task_id, view.get("plot_key") or "") + f".{extension}"
    return _stem(view["title"], view["name"] if view["multi"] else "") + f".{extension}"


def save_export(db: Session, filename: str, data: bytes) -> dict:
    """Write one export through the app's own download path; the result carries the name, never a path."""
    call = mcp_calls.current()
    if call is not None:
        call.check()  # a cancelled call writes nothing (Spec 126.13)
    folder = download_folder(db)
    try:
        destination, _entry = download_files.write_file(folder, filename, data)
    except OSError:
        logger.exception("MCP export could not be written")
        raise ToolInputError("The file could not be saved in the download folder.") from None
    return {"file_name": destination.name, "bytes": len(data), "saved": WHERE_SAVED}


class ExportValuesInput(_Strict):
    task_id: str
    plot_key: str | None = Field(None, max_length=40, description=mcp_task_tools.PLOT_KEY_NOTE)
    format: Literal["csv", "xlsx"] = "csv"
    max_points: int | None = Field(
        None,
        ge=2,
        le=mcp_time_capacity.MAX_POINTS,
        description=(
            "Time/Capacity only: the most points per curve, as for get_task_values "
            f"(at most {mcp_time_capacity.MAX_POINTS})."
        ),
    )
    max_total_points: int | None = Field(
        None,
        ge=2,
        le=mcp_time_capacity.MAX_TOTAL_POINTS,
        description=(
            "Time/Capacity only: the most points over all curves in the file; default "
            f"{mcp_time_capacity.MAX_TOTAL_POINTS} (a file is not sent to the assistant, so it keeps far more "
            "than get_task_values returns)."
        ),
    )


def _reduction_markers(values: dict) -> dict:
    """What the file leaves out: curves downsampled for the assistant, values capped per series.

    The file holds exactly what ``get_task_values`` returned, so its own markers are carried over;
    the file has no room for a comment line without breaking the table.
    """

    def flagged(node: Any, key: str) -> bool:
        if isinstance(node, dict):
            return node.get(key) is True or any(flagged(item, key) for item in node.values())
        if isinstance(node, list):
            return any(flagged(item, key) for item in node)
        return False

    downsampled = bool(values.get("downsampled")) or flagged(values, "downsampled")
    truncated = flagged(values, "truncated")
    markers: dict[str, Any] = {}
    notes: list[str] = []
    if downsampled:
        markers["downsampled"] = True
        notes.append(
            "The file holds downsampled curves (at most max_points points per series"
            + (
                f", and {values.get('max_total_points')} points over all curves"
                if values.get("total_budget_applied")
                else ""
            )
            + "); ask for fewer cycles, or a larger max_points or max_total_points, for more detail."
        )
    if truncated:
        markers["truncated"] = True
        notes.append("Some series were capped at their value limit; the file does not hold all of their values.")
    if values.get("engine_sampled"):
        markers["engine_sampled"] = True
    if values.get("total_budget_applied"):
        markers["total_budget_applied"] = True
    if values.get("cells") and any(cell.get("cycles_without_values") for cell in values["cells"]):
        markers["cycles_without_values"] = True
        notes.append("Some cycles carry no values and have no columns in the file (cycles_without_values).")
    note = str(values.get("note") or "")
    if "Some values are empty:" in note:
        notes.append(note[note.index("Some values are empty:"):])
    if notes:
        markers["note"] = " ".join(notes)
    return markers


def _export_values(db: Session, args: ExportValuesInput) -> dict:
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    values = mcp_task_tools._get_task_values(
        db,
        mcp_task_tools.TaskValuesInput(
            task_id=args.task_id,
            plot_key=args.plot_key,
            max_points=args.max_points,
            max_total_points=args.max_total_points or mcp_time_capacity.MAX_TOTAL_POINTS,
        ),
    )
    if values.get("series_capped"):
        # A file that silently leaves curves out would read as complete (Review 6, R6-F1).
        omitted = values.get("series_omitted")
        raise ToolInputError(
            f"This export would leave out {omitted} curves: a file holds at most "
            f"{mcp_time_capacity.MAX_SERIES} curves (one per sample and cycle). Export fewer cycles or samples, "
            "in several files if needed."
        )
    table = mcp_exports.values_table(view["family"], values)
    rows = mcp_exports.row_count(table)
    if rows == 0 or not table.columns:
        raise ToolInputError("There are no values to export for this plot.")
    if rows > mcp_exports.MAX_ROWS:
        raise ToolInputError("There are too many values to export; narrow the cycle range or the samples.")
    data = mcp_exports.to_csv(table) if args.format == "csv" else mcp_exports.to_xlsx(table)
    name = _export_name(view, args.task_id, args.format)
    saved = save_export(db, name, data)
    log_ai(
        db,
        "ai_export_values",
        f"An AI client exported values to {saved['file_name']}.",
        category="export",
        task=args.task_id,
        file=saved["file_name"],
        rows=rows,
    )
    mcp_tasks.add_action(args.task_id, f"Exported values to {saved['file_name']}")
    result = {
        "summary": f"Exported {rows} rows of {len(table.columns)} columns to {saved['file_name']}.",
        "rows": rows,
        "columns": len(table.columns),
        "format": args.format,
        "task_id": args.task_id,
        "revision": values["revision"],
        "plot_key": values["plot_key"],
        **saved,
    }
    result.update(_reduction_markers(values))
    return result


class ExportFigureInput(mcp_task_tools.RenderFigureInput):
    pass


def _export_figure(db: Session, args: ExportFigureInput) -> dict:
    structured, files, finished = mcp_task_tools._draw_figure(db, args)
    data = files["full"]
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    name = _export_name(view, args.task_id, args.format)
    saved = save_export(db, name, data)
    if finished.full_path is not None:
        finished.full_path.unlink(missing_ok=True)
    log_ai(
        db,
        "ai_export_figure",
        f"An AI client exported a figure to {saved['file_name']}.",
        category="export",
        task=args.task_id,
        file=saved["file_name"],
    )
    mcp_tasks.add_action(args.task_id, f"Exported figure to {saved['file_name']}")
    return {
        "summary": f"Exported the {args.format.upper()} figure ({structured['width_px']} × {structured['height_px'] or '?'} px) to {saved['file_name']}.",
        "task_id": args.task_id,
        "revision": structured["revision"],
        "plot_key": structured["plot_key"],
        "format": args.format,
        "width_px": structured["width_px"],
        "height_px": structured["height_px"],
        **saved,
    }


class ExportReportInput(_Strict):
    analysis_id: int = Field(ge=1)


def _export_portable_report(db: Session, args: ExportReportInput) -> dict:
    from ..models import Analysis
    from ..routers.analyses import _portable_filename

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    spec = copy.deepcopy(analysis.spec or {})
    if not (spec.get("saved_plots") or []):
        raise ToolInputError(
            f"Analysis '{analysis.title}' has no saved plots; a portable report is made of saved plots."
        )
    title = analysis.title
    request = mcp_render_queue.submit(
        task_id="",
        revision=0,
        spec=spec,
        plot={},
        family="cycles",
        result_key=None,
        fmt="html",
        width=1,
        height=None,
        kind="portable_report",
        analysis_id=analysis.id,
    )
    # The wait can last a minute; do not hold a pooled database connection through it.
    db.close()
    finished = mcp_render_queue.wait(request)
    if finished.state != "done":
        raise ToolInputError(finished.message or "The report could not be built.")
    files = mcp_render_queue.read_files(finished)
    data = files["full"]
    if not data:
        raise ToolInputError("The report was built but its file is no longer available; ask again.")
    name = (
        f"Analysis {args.analysis_id}.html"
        if mcp_access.current().hide_names  # the title may carry a real name; the file is saved under the label
        else _portable_filename(title)
    )
    saved = save_export(db, name, data)
    if finished.full_path is not None:
        finished.full_path.unlink(missing_ok=True)
    log_ai(
        db,
        "ai_export_portable_report",
        f"An AI client exported a portable report of analysis '{title}'.",
        category="export",
        entity_type="analysis",
        entity_id=args.analysis_id,
        file=saved["file_name"],
    )
    return {
        "summary": f"Exported a portable report of analysis '{title}' to {saved['file_name']}. Original source files are not included.",
        "analysis_id": args.analysis_id,
        **saved,
    }


# --------------------------------------------------------------- registry


def _describe_add(args: AddPlotsInput) -> str:
    which = "all plots" if not args.plot_keys else f"{len(args.plot_keys)} plot{'' if len(args.plot_keys) == 1 else 's'}"
    return f"Add {which} of the assistant's task to the existing analysis {args.analysis_id}"


def _describe_file(args: FileAnalysisInput) -> str:
    return (
        f"Move analysis {args.analysis_id} out of its folder"
        if args.unfile
        else f"File analysis {args.analysis_id} in folder {args.folder_id}"
    )


def _describe_group(args: CreateGroupInput) -> str:
    return f"Create the replicate group {_quoted(args.name)} from {len(set(args.cell_ids))} cells"


def _describe_rename(args: RenameCellInput) -> str:
    return f"Rename cell {args.cell_id} to {_quoted(args.name)} (the old name stays in the activity log)"


def _describe_export_values(args: ExportValuesInput) -> str:
    return f"Save the values of the assistant's task as a {args.format.upper()} file in your Downloads"


def _describe_export_figure(args: ExportFigureInput) -> str:
    return f"Save a {args.format.upper()} figure of the assistant's task in your Downloads"


def _describe_export_report(args: ExportReportInput) -> str:
    return f"Save a portable HTML report of analysis {args.analysis_id} in your Downloads"


LIBRARY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "add_plots_to_analysis",
        "category": "change",
        "describe": _describe_add,
        "idempotent": True,
        "description": (
            "Add the task's plots to an EXISTING analysis (names made unique). Samples the analysis lacks "
            "are added to it and hidden in its earlier plots; samples the task lacks are hidden in the "
            "new plots. The write is refused and retried once if the analysis changed meanwhile (for "
            "example the scientist is editing it). Repeating the call adds nothing twice. Nothing is deleted."
        ),
        "input_model": AddPlotsInput,
        "handler": _add_plots_to_analysis,
    },
    {
        "name": "file_analysis",
        "category": "change",
        "describe": _describe_file,
        "idempotent": True,
        "description": "File an analysis in a folder (folder_id) or take it out of its folder (unfile true). The title must be unique in the target folder.",
        "input_model": FileAnalysisInput,
        "handler": _file_analysis,
    },
    {
        "name": "create_replicate_group",
        "category": "create",
        "describe": _describe_group,
        "idempotent": True,
        "description": (
            "Create a replicate group from at least two cells (optionally placed in folders). The name must "
            "be new; repeating a call with the same name and cells returns the existing group."
        ),
        "input_model": CreateGroupInput,
        "handler": _create_replicate_group,
    },
    {
        "name": "rename_cell",
        "category": "change",
        "describe": _describe_rename,
        "destructive": True,
        "idempotent": True,
        "description": (
            "Rename a cell (the name must be unique). This replaces the scientist's name, so it is "
            "approved like any change; the old name is kept in the activity log so it can be undone in the app. "
            "Notes and other fields are never touched."
        ),
        "input_model": RenameCellInput,
        "handler": _rename_cell,
    },
    {
        "name": "export_values",
        "category": "create",
        "describe": _describe_export_values,
        "description": (
            "Write one task plot's values (what get_task_values returns) as a CSV or XLSX file in the "
            "scientist's Downloads folder, never overwriting a file. Cycles values have one column per "
            "series; units are in the headers. Returns the file name, not a path."
        ),
        "input_model": ExportValuesInput,
        "handler": _export_values,
    },
    {
        "name": "export_figure",
        "category": "create",
        "describe": _describe_export_figure,
        "description": (
            "Draw one task plot's figure (the open CellXplorer window draws it, as render_figure) and save it as "
            "a PNG, SVG or PDF in the scientist's Downloads folder, never overwriting a file. Returns the file name, not a path."
        ),
        "input_model": ExportFigureInput,
        "handler": _export_figure,
    },
    {
        "name": "export_portable_report",
        "category": "create",
        "describe": _describe_export_report,
        "description": (
            "Build an analysis's portable HTML report (its saved plots as interactive figures; source files are "
            "not embedded) in the open CellXplorer window and save it in the scientist's Downloads folder. "
            "Returns the file name, not a path."
        ),
        "input_model": ExportReportInput,
        "handler": _export_portable_report,
    },
]
