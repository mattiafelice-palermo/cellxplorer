"""Figure style, presets and saved-plot redraw tools (Spec 126.10).

``mcp_tools`` registers ``STYLE_TOOLS``. A style the assistant sets is stored on the task's plot
as the app's own ``PlotStyle`` (see ``mcp_style``), so the figure the app draws, a saved copy and
an opened copy all show exactly what was set. A saved plot of an existing analysis is redrawn by
the open app window with its own saved-plot export path (queue request kind ``saved_plot``).
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from .. import config
from . import mcp_access, mcp_families, mcp_render_queue, mcp_style, mcp_task_tools, mcp_tasks
from .mcp_cycles import ToolInputError, _Strict

PLOT_KEY_NOTE = mcp_task_tools.PLOT_KEY_NOTE
STYLE_NOTE = (
    "Fields are the app's own style terms (see the schema); omitted fields are left as they are. "
    "A figure style is part of the plot, so it is kept when the task is saved or opened as a copy."
)


def _tab_of(view: dict) -> str:
    return mcp_families.FAMILY_TAB[view["family"]]


def _check_series_exist(db: Session, style: mcp_style.FigureStyle) -> None:
    from ..models import Cell, ReplicateGroup

    for entry in style.series or []:
        model = Cell if entry.sample.kind == "cell" else ReplicateGroup
        if db.get(model, entry.sample.id) is None:
            kind = "cell" if entry.sample.kind == "cell" else "replicate group"
            raise ToolInputError(f"series: there is no {kind} with ID {entry.sample.id} in the library.")


# ----------------------------------------------------------------- set / get


class SetFigureStyleInput(_Strict):
    task_id: str
    expected_revision: int = Field(ge=1, description="The revision you last saw; a stale one is refused.")
    plot_key: str | None = Field(None, max_length=40, description=mcp_task_tools.PLOT_KEY_NOTE)
    plot_keys: list[str] | None = Field(
        None,
        min_length=1,
        max_length=mcp_families.MAX_PLOTS,
        description=(
            "Apply the same style to several plots in ONE revision (their plot_keys). Exclusive with plot_key "
            "and all_plots. Every series entry must name a line that exists in every targeted plot; "
            "otherwise nothing is applied and the plots that lack it are named."
        ),
    )
    all_plots: bool = Field(False, description="Every plot of the task, as plot_keys does.")
    style: mcp_style.FigureStyle = Field(description=STYLE_NOTE)
    clear: bool = Field(False, description="true: start from the app's default style instead of the plot's current one.")


def _series_problems(db: Session, style: mcp_style.FigureStyle, plot: dict, samples: list) -> list[str]:
    """Why a style's series entries do not name a line of ``plot`` (Spec 126.16); empty when they all do."""
    from ..models import ReplicateGroupCell
    from sqlalchemy import select

    ids = {("cell", s.id) for s in samples if s.kind == "cell"}
    groups = [s.id for s in samples if s.kind == "group"]
    ids |= {("group", gid) for gid in groups}
    if groups:
        ids |= {
            ("cell", cid)
            for (cid,) in db.execute(select(ReplicateGroupCell.cell_id).where(ReplicateGroupCell.group_id.in_(groups)))
        }
    problems = []
    for entry in style.series or []:
        ref = (entry.sample.kind, entry.sample.id)
        if ref not in ids:
            problems.append(f"{entry.sample.kind} {entry.sample.id} is not a sample of this plot")
        elif entry.part == "ce" and plot["family"] != "cycles":
            problems.append("the coulombic-efficiency line exists only in Cycles plots")
        elif entry.part in ("voltage", "working_potential", "counter_potential") and plot["family"] != "time_capacity":
            problems.append(f"the {entry.part} line exists only in Time/Capacity plots")
    return problems


def _set_figure_style_many(db: Session, args: SetFigureStyleInput) -> dict:
    if args.plot_key is not None or (args.plot_keys is not None and args.all_plots):
        raise ToolInputError("Give one of plot_key, plot_keys or all_plots.")
    everything = mcp_tasks.all_plots(args.task_id)
    known = [entry["plot_key"] for entry in everything["plots"]]
    if args.plot_keys is not None:
        unknown = [key for key in args.plot_keys if key not in known]
        if unknown:
            raise ToolInputError(
                f"This task has no plot {', '.join(repr(k) for k in unknown)}. Its plots: {', '.join(known)}."
            )
        keys = [key for key in known if key in set(args.plot_keys)]
    else:
        keys = known
    _check_series_exist(db, args.style)
    problems = []
    for key in keys:
        plot = next(p for p in everything["plots"] if p["plot_key"] == key)
        for problem in _series_problems(db, args.style, plot, everything["samples"]):
            problems.append(f"Plot '{plot['name']}' ({key}): {problem}.")
    if problems:
        raise ToolInputError("Cannot apply the style; nothing was changed. " + " ".join(problems))
    styles: dict[str, dict] = {}
    changed_all: list[str] = []
    for key in keys:
        view = mcp_tasks.current_plot(args.task_id, key)
        base = view["style"] or mcp_task_tools.stored_style(db, _tab_of(view), view["kept"])
        new, changed = mcp_style.apply_figure_style(base, args.style, clear=args.clear)
        styles[key] = new
        changed_all += changed
    changed_all = list(dict.fromkeys(changed_all))
    snapshot = mcp_tasks.set_plots_style(
        args.task_id, args.expected_revision, styles, mcp_style.describe_changes(changed_all)
    )
    return {
        "summary": (
            f"Styled {len(keys)} plot(s); task is now at revision {snapshot['revision']}; "
            f"changed: {', '.join(changed_all) or 'nothing'}."
        ),
        "changed": changed_all,
        "styled_plots": keys,
        **snapshot,
    }


def _set_figure_style(db: Session, args: SetFigureStyleInput) -> dict:
    if not args.style.model_fields_set and not args.clear:
        raise ToolInputError("The style has no fields; give at least one field to change.")
    if args.plot_keys is not None or args.all_plots:
        return _set_figure_style_many(db, args)
    _check_series_exist(db, args.style)
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    tab = _tab_of(view)
    base = view["style"] or mcp_task_tools.stored_style(db, tab, view["kept"])
    new, changed = mcp_style.apply_figure_style(base, args.style, clear=args.clear)
    snapshot = mcp_tasks.set_plot_style(
        args.task_id, args.expected_revision, args.plot_key, new, mcp_style.describe_changes(changed)
    )
    return {
        "summary": f"Task is now at revision {snapshot['revision']}; changed: {', '.join(dict.fromkeys(changed)) or 'nothing'}.",
        "changed": list(dict.fromkeys(changed)),
        **snapshot,
    }


class GetFigureStyleInput(_Strict):
    task_id: str
    plot_key: str | None = Field(None, max_length=40, description=mcp_task_tools.PLOT_KEY_NOTE)


def _get_figure_style(db: Session, args: GetFigureStyleInput) -> dict:
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    base = view["style"] or mcp_task_tools.stored_style(db, _tab_of(view), view["kept"])
    return {
        "summary": "The plot's effective style (defaults filled in).",
        "task_id": args.task_id,
        "revision": view["revision"],
        "plot_key": view["plot_key"],
        "family": view["family"],
        "set_by_assistant": view["style"] is not None,
        "style": mcp_style.view_style(base),
    }


# ------------------------------------------------------------------ presets


class ListStylePresetsInput(_Strict):
    pass


def _presets(db: Session):
    from ..routers import settings as settings_router

    return settings_router._plot_style_presets(db).presets


def _list_style_presets(db: Session, _args: ListStylePresetsInput) -> dict:
    presets = _presets(db)
    return {
        "summary": f"{len(presets)} style preset(s).",
        "presets": [
            {
                "preset_id": preset.id,
                "name": preset.name,
                "plot_family": preset.plot_family,
                "is_default": preset.is_default,
            }
            for preset in presets
        ],
        "groups": [
            {"id": group["id"], "label": group["label"], "description": group["description"]}
            for group in mcp_style.model()["groups"]
        ],
        "default_groups": mcp_style.default_group_ids(),
        "note": (
            "plot_family is the kind of plot a preset belongs to ('all' fits every kind). Names are the "
            "scientist's own text. Axis ranges and tick spacing are not applied unless their group is chosen."
        ),
    }


class ApplyStylePresetInput(_Strict):
    task_id: str
    expected_revision: int = Field(ge=1, description="The revision you last saw; a stale one is refused.")
    plot_key: str | None = Field(None, max_length=40, description=mcp_task_tools.PLOT_KEY_NOTE)
    preset_id: str = Field(min_length=1, max_length=200, description="From list_style_presets.")
    groups: list[str] | None = Field(
        None,
        max_length=20,
        description="Which groups of the preset to apply (see list_style_presets); omit for the app's default groups.",
    )


def _apply_style_preset(db: Session, args: ApplyStylePresetInput) -> dict:
    preset = next((p for p in _presets(db) if p.id == args.preset_id), None)
    if preset is None:
        raise ToolInputError("There is no style preset with this ID; list them with list_style_presets.")
    chosen = list(dict.fromkeys(args.groups)) if args.groups is not None else mcp_style.default_group_ids()
    unknown = [group for group in chosen if group not in mcp_style.group_ids()]
    if unknown:
        raise ToolInputError(
            f"Unknown style group(s): {', '.join(unknown)}. Groups: {', '.join(mcp_style.group_ids())}."
        )
    if not chosen:
        raise ToolInputError("Choose at least one style group to apply.")
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    tab = _tab_of(view)
    if preset.plot_family not in ("all", tab):
        raise ToolInputError("This preset is for another kind of plot; list_style_presets shows each preset's plot_family.")
    base = view["style"] or mcp_task_tools.stored_style(db, tab, view["kept"])
    current = mcp_style.normalize_style(base)
    source = mcp_style.normalize_style(copy.deepcopy(preset.style))
    new = mcp_style.apply_groups(current, source, set(chosen))
    new["export_settings_version"] = mcp_style.EXPORT_VERSION
    text = f"Applied style preset '{preset.name[:60]}' ({', '.join(chosen)})"
    snapshot = mcp_tasks.set_plot_style(args.task_id, args.expected_revision, args.plot_key, new, text)
    return {
        "summary": f"Applied the preset; task is now at revision {snapshot['revision']}.",
        "applied_groups": chosen,
        **snapshot,
    }


# ---------------------------------------------------------- saved-plot redraw


class RenderSavedPlotInput(_Strict):
    analysis_id: int = Field(ge=1)
    plot_id: str = Field(min_length=1, max_length=200, description="ID of the saved plot, from get_analysis.")
    format: Literal["png", "svg", "pdf"] = "png"
    width_px: int = Field(1600, ge=320, le=mcp_render_queue.MAX_SIDE_PX)
    height_px: int | None = Field(
        None, ge=240, le=mcp_render_queue.MAX_SIDE_PX, description="Omit for the plot's own aspect ratio."
    )


def _render_saved_plot(db: Session, args: RenderSavedPlotInput) -> dict:
    from ..models import Analysis
    from .mcp_discovery import plot_family

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    spec = copy.deepcopy(analysis.spec or {})
    plot = next((p for p in spec.get("saved_plots") or [] if str(p.get("id")) == args.plot_id), None)
    if plot is None:
        raise ToolInputError(f"Analysis {args.analysis_id} has no saved plot '{args.plot_id}'.")
    outside = mcp_access.figure_problem(mcp_access.current(), spec, plot)
    if outside is not None:
        raise ToolInputError(outside)
    if mcp_access.current().hide_names:
        raise ToolInputError(
            "Real names are hidden from the AI provider, and a redrawn saved plot shows them. Start a "
            "task from this plot (start_task_from_analysis) and draw it with render_figure; its figure uses labels."
        )
    family = plot_family(plot)
    if family not in mcp_families.TASK_FAMILIES:
        raise ToolInputError("This kind of plot cannot be drawn as an image.")
    if family == "time_capacity" and not config.MCP_TIME_CAPACITY_FIGURES:
        raise ToolInputError(mcp_task_tools.TIME_CAPACITY_FIGURES_OFF)
    # The window needs the analysis-level sections, not the other plots.
    spec["saved_plots"] = []
    request = mcp_render_queue.submit(
        task_id="",
        revision=0,
        spec=spec,
        plot=plot,
        family=family,
        result_key=None,
        fmt=args.format,
        width=args.width_px,
        height=args.height_px,
        kind="saved_plot",
        analysis_id=analysis.id,
        plot_id=args.plot_id,
    )
    # The wait can last 80 s; do not hold a pooled database connection through it.
    db.close()
    finished = mcp_render_queue.wait(request)
    if finished.state != "done":
        raise ToolInputError(finished.message or "The figure could not be drawn.")
    width = finished.pixel_width or args.width_px
    height = finished.pixel_height or args.height_px
    files = mcp_render_queue.read_files(finished)
    if files["full"] is None:
        raise ToolInputError("The figure was drawn but its file is no longer available; ask again.")
    structured: dict[str, Any] = {
        "analysis_id": args.analysis_id,
        "plot_id": args.plot_id,
        "family": family,
        "format": args.format,
        "width_px": width,
        "height_px": height,
        "bytes": len(files["full"]),
    }
    mcp_task_tools.attach_figure(
        structured, args.format, files, f"cellxplorer://analysis/{args.analysis_id}/plot/{args.plot_id}"
    )
    structured["summary"] = f"Drew {args.format.upper()} {width} × {height or '?'} px of the saved plot."
    mcp_task_tools.report_outside_range(structured, finished)
    return structured


# ------------------------------------------------------------------ registry


def _describe_set(args: SetFigureStyleInput) -> str:
    return "Change the style of the assistant's figure"


def _describe_apply(args: ApplyStylePresetInput) -> str:
    return "Apply one of your style presets to the assistant's figure"


STYLE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "set_figure_style",
        "category": "work",
        "describe": _describe_set,
        "read_only": False,
        "description": (
            "Style one plot of a task the way the scientist does in the app: colours and palette, line "
            "widths, markers, per-sample line overrides, fonts, legend, plot and axis titles, axis range "
            "and linear or logarithmic scale, grid and frame. Fields not given keep their value. Counts as "
            "a task change (the revision increases). plot_keys or all_plots apply the same style to several plots in one "
            "revision. A log axis cannot show zero or negative data; the "
            "figure then says so. Pass the revision you last saw."
        ),
        "input_model": SetFigureStyleInput,
        "handler": _set_figure_style,
    },
    {
        "name": "get_figure_style",
        "category": "read",
        "read_only": True,
        "description": "Return one task plot's effective figure style in the same terms set_figure_style takes (defaults filled in).",
        "input_model": GetFigureStyleInput,
        "handler": _get_figure_style,
    },
    {
        "name": "list_style_presets",
        "category": "read",
        "read_only": True,
        "description": (
            "List the scientist's saved plot style presets (name, kind of plot, default flag) and the "
            "style groups a preset can be applied by."
        ),
        "input_model": ListStylePresetsInput,
        "handler": _list_style_presets,
    },
    {
        "name": "apply_style_preset",
        "category": "work",
        "describe": _describe_apply,
        "read_only": False,
        "description": (
            "Apply one of the scientist's style presets to a task plot, by style group as the app does "
            "(by default everything except axis ranges and tick spacing). Counts as a task change."
        ),
        "input_model": ApplyStylePresetInput,
        "handler": _apply_style_preset,
    },
    {
        "name": "render_saved_plot",
        "category": "read",
        "read_only": True,
        "description": (
            "Redraw a saved plot of an existing analysis as a PNG, SVG or PDF at a chosen size, with its "
            "own style, drawn by the open CellXplorer window (CellXplorer must be running). The analysis "
            "is not changed. get_saved_plot still returns the cached image without redrawing."
        ),
        "input_model": RenderSavedPlotInput,
        "handler": _render_saved_plot,
    },
]
