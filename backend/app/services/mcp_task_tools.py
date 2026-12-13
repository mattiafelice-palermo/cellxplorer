"""Task, figure and save tools for the MCP bridge (Spec 126.3).

``mcp_tools`` registers ``TASK_TOOLS``. A figure is drawn by the open app
through ``mcp_render_queue``; the backend only queues the request and returns
the uploaded bytes. Saving creates a new analysis exactly as ``POST
/api/analyses`` does and never touches an existing one.
"""

from __future__ import annotations

import base64
import copy
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from .. import config
from . import mcp_access, mcp_calc_jobs, mcp_calls, mcp_cycles, mcp_families, mcp_render_queue, mcp_tasks, mcp_time_capacity
from .mcp_cycles import CycleSettings, RetentionReference, SampleRef, ToolInputError, _Strict

logger = logging.getLogger(__name__)

# Beyond this a figure is kept as a file but not sent inline to the client.
MAX_INLINE_BYTES = 8 * 1024 * 1024
# A task figure over this size is returned as a resource link the client reads on demand (Spec 126.13).
LINK_OVER_BYTES = 2 * 1024 * 1024
_save_lock = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------- plot / spec construction


def default_style(db: Session, tab: str) -> dict | None:
    """The user's default style preset for a new plot of ``tab``, if one is set.

    The editor's New plot applies ``defaultPlotStyleForTab(tab, preset.style)``;
    with no preset that is the built-in default, which a plot with no stored
    style resolves to as well, so only a real preset needs writing. A preset of
    family "all" applies to every tab.
    """
    from ..routers import settings as settings_router

    presets = settings_router._plot_style_presets(db).presets
    for family in (tab, "all"):
        for preset in presets:
            if preset.is_default and preset.plot_family == family:
                return copy.deepcopy(preset.style)
    return None


def default_cycles_style(db: Session) -> dict | None:
    return default_style(db, "cycles")


def stored_style(db: Session, tab: str, kept: dict | None) -> dict | None:
    """The style a task plot has before the assistant sets one, as the app would store it.

    A plot started from an analysis keeps its own (the app reads ``plot_styles[tab]`` first, then the
    legacy shared ``plot_style``); a new plot gets the scientist's default preset, if any; otherwise
    None, which every reader resolves to the built-in default.
    """
    presentation = (kept or {}).get("presentation") or {}
    own = (presentation.get("plot_styles") or {}).get(tab) or presentation.get("plot_style")
    if own:
        return copy.deepcopy(own)
    return default_style(db, tab)


def build_plot(
    db: Session,
    spec: dict,
    name: str,
    plot_id: str,
    family: str = "cycles",
    style_set: dict | None = None,
) -> dict:
    """A ``SavedAnalysisPlot`` of ``family``'s tab built from ``spec``.

    No style is invented: a preset the scientist made default is applied as the
    editor does for a new plot; otherwise the plot stores none and every reader
    (``savedPlotStyle``, ``currentPlotStyle``) resolves the built-in default. A style
    the assistant set (``mcp_style``, Spec 126.10) is stored as the plot's own.
    """
    tab = mcp_families.FAMILY_TAB[family]
    presentation = copy.deepcopy(spec["presentation"])
    if style_set is not None:
        presentation["plot_style"] = copy.deepcopy(style_set)
        presentation["plot_styles"] = {
            **(presentation.get("plot_styles") or {}),
            tab: copy.deepcopy(style_set),
        }
        style = None
    else:
        # A plot started from an analysis keeps its own style; a new one gets the preset.
        style = None if presentation.get("plot_style") else default_style(db, tab)
    if style is not None:
        presentation["plot_style"] = style
        presentation["plot_styles"] = {tab: copy.deepcopy(style)}
    now = _now_iso()
    return {
        "id": plot_id,
        "tab": tab,
        "name": name,
        "subtitle": "",
        "description": None,
        "selection": {
            "entries": copy.deepcopy(spec["selection"]["entries"]),
            "exclusions": copy.deepcopy(spec["selection"].get("exclusions") or []),
            "hidden_replicate_group_ids": copy.deepcopy(
                spec["selection"].get("hidden_replicate_group_ids") or []
            ),
        },
        "computation": copy.deepcopy(spec["computation"]),
        "aggregation": copy.deepcopy(spec["aggregation"]),
        "presentation": presentation,
        "created_at": now,
        "modified_at": now,
    }


def plot_id_for(task_id: str, revision: int, plot_key: str | None = None) -> str:
    """The first plot ("p1") keeps the single-plot ID; later plots add their key."""
    if plot_key in (None, "p1"):
        return f"mcp-{task_id}-r{revision}"
    return f"mcp-{task_id}-{plot_key}-r{revision}"


def _bundle(db: Session, view: dict, task_id: str, title: str, revision: int) -> tuple[dict, dict]:
    """``(spec, plot)`` for one plot view (``mcp_tasks.current_plot``/``all_plots`` entry)."""
    spec = mcp_families.family_spec(
        db, view["family"], view["samples"], view["settings"], title, view["kept"], view["plot_key"]
    )
    plot = build_plot(
        db,
        spec,
        view["name"],
        plot_id_for(task_id, revision, view["plot_key"]),
        view["family"],
        view.get("style"),
    )
    return spec, plot


def task_specs_and_plots(db: Session, task_id: str) -> tuple[dict, list[dict], dict, list[dict]]:
    """``(analysis spec, plots, task, per-plot specs)`` for every plot at the task's current revision.

    The analysis-level spec carries the first plot's sections and every plot's
    Steps and DCIR segments, as the editor stores a multi-plot analysis.
    """
    data = mcp_tasks.all_plots(task_id)
    specs, plots = [], []
    for entry in data["plots"]:
        spec, plot = _bundle(
            db, {**entry, "samples": data["samples"]}, task_id, data["title"], data["revision"]
        )
        specs.append(spec)
        plots.append(plot)
    spec = copy.deepcopy(specs[0])
    # The editor opens a tab by copying its first saved plot's presentation over the analysis's
    # (``applySavedPlotToSpec``) and marks the analysis edited when that changes anything, so the
    # analysis-level presentation is the first plot's own, style included (Spec 126.10 review).
    spec["presentation"] = copy.deepcopy(plots[0]["presentation"])
    spec["protocol_segments"], spec["dcir_segments"] = mcp_families.merge_segments(specs)
    spec["saved_plots"] = plots
    return spec, plots, data, specs


def task_spec_and_plot(db: Session, task_id: str) -> tuple[dict, dict, dict]:
    """``(spec, plot, task)`` for the task's first plot at its current revision."""
    task = mcp_tasks.full_task(task_id)
    if task is None:
        raise ToolInputError(f"Unknown task '{task_id}'.")
    first = task["plots"][0]
    spec, plot = _bundle(
        db, {**first, "samples": task["samples"]}, task_id, task["title"], task["revision"]
    )
    return spec, plot, task


def _client() -> str | None:
    return mcp_tasks.CURRENT_CLIENT.get()


# ------------------------------------------------------------------ the tools


FAMILY_NAMES = Literal["cycles", "steps", "dcir", "chargeability", "rate_capability", "time_capacity"]


def _settings_schema(schema: dict) -> None:
    mcp_families.settings_schema(schema, patch=False)
    # A batch call's plots name the same family settings (Spec 126.16).
    plot = (schema.get("$defs") or {}).get("PlotSpec")
    if plot is not None:
        mcp_families.settings_schema({"$defs": schema["$defs"], "properties": plot["properties"]}, patch=False)


def _patch_schema(schema: dict) -> None:
    mcp_families.settings_schema(schema, patch=True)


SETTINGS_NOTE = (
    "Settings of the plot's family (see the schema); omit for the family's defaults. Steps and DCIR "
    "need segments built from get_protocol / find_dcir_pulses."
)


class PlotSpec(_Strict):
    """One plot of a batch call (Spec 126.16)."""

    family: FAMILY_NAMES
    name: str | None = Field(None, min_length=1, max_length=200, description="Name of the saved plot; unique in the task.")
    settings: dict[str, Any] | None = Field(None, description=SETTINGS_NOTE)


PLOTS_NOTE = (
    "Several plots in one call, each {family, name?, settings?}. Mutually exclusive with the single-plot "
    "fields. Every plot is checked first; any problem refuses the whole call and lists every problem. "
    f"A task holds at most {mcp_families.MAX_PLOTS} plots."
)


class StartTaskInput(_Strict):
    title: str = Field(min_length=1, max_length=120, description="Short title shown to the scientist.")
    samples: list[SampleRef] = Field(min_length=1, max_length=mcp_cycles.MAX_SAMPLES)
    family: FAMILY_NAMES = Field("cycles", description="Family of the task's first plot.")
    settings: dict[str, Any] | None = Field(None, description=SETTINGS_NOTE)
    plots: list[PlotSpec] | None = Field(
        None, min_length=1, max_length=mcp_families.MAX_PLOTS, description=PLOTS_NOTE
    )


def _batch_plots(db: Session, plots: list[PlotSpec], room: int) -> list[tuple[str, str | None, Any]]:
    """Parsed ``(family, name, settings)`` of a batch; every settings problem is listed together."""
    if len(plots) > room:
        raise ToolInputError(
            f"A task holds at most {mcp_families.MAX_PLOTS} plots; {room} more fit, but {len(plots)} were given."
        )
    parsed: list[tuple[str, str | None, Any]] = []
    problems: list[str] = []
    for index, plot in enumerate(plots):
        try:
            parsed.append((plot.family, plot.name, mcp_families.parse_settings(plot.family, plot.settings)))
        except ToolInputError as error:
            label = f" ('{plot.name}')" if plot.name else ""
            problems.append(f"Plot {index + 1}{label}: {error}")
    if problems:
        raise ToolInputError("Cannot use these plots; nothing was created. " + " ".join(problems))
    return parsed


def _start_task(db: Session, args: StartTaskInput) -> dict:
    if args.plots is not None:
        if {"family", "settings"} & args.model_fields_set:
            raise ToolInputError("Give either plots or the single-plot fields family and settings, not both.")
        parsed = _batch_plots(db, args.plots, mcp_families.MAX_PLOTS)
        problems: list[str] = []
        for index, (family, name, settings) in enumerate(parsed):
            label = (name or "").strip() or (args.title.strip() if index == 0 else f"{mcp_families.FAMILY_LABEL[family]} plot {index + 1}")
            _effective, found, _resolved = mcp_families.validate(db, family, args.samples, settings)
            problems.extend(f"Plot {index + 1} ('{label}'): {problem}" for problem in found)
        names = [((n or "").strip() or (args.title.strip() if i == 0 else f"{mcp_families.FAMILY_LABEL[f]} plot {i + 1}")).casefold() for i, (f, n, _s) in enumerate(parsed)]
        for index, name in enumerate(names):
            if name in names[:index]:
                problems.append(f"Plot {index + 1}: another plot of this call has the same name; choose another name.")
        if problems:
            raise ToolInputError("Cannot start the task; nothing was created. " + " ".join(problems))
        first_family, first_name, first_settings = parsed[0]
        snapshot = mcp_tasks.create_task(
            db, args.title, args.samples, first_settings, _client(),
            family=first_family, plot_name=first_name, extra_plots=parsed[1:],
        )
        return {
            "summary": f"Started task {snapshot['task_id']} (revision 1) with {len(parsed)} plot(s).",
            **snapshot,
        }
    settings = mcp_families.parse_settings(args.family, args.settings)
    snapshot = mcp_tasks.create_task(
        db, args.title, args.samples, settings, _client(), family=args.family
    )
    return {"summary": f"Started task {snapshot['task_id']} (revision 1).", **snapshot}


class StartFromAnalysisInput(_Strict):
    analysis_id: int = Field(ge=1)
    plot_id: str = Field(min_length=1, max_length=200, description="ID of the saved plot, from get_analysis.")
    title: str | None = Field(None, min_length=1, max_length=120, description="Task title; default names the plot.")


def _settings_from_plot(plot: dict) -> CycleSettings:
    computation = plot.get("computation") or {}
    presentation = plot.get("presentation") or {}
    cycle_range = computation.get("cycle_range") or {}
    reference = computation.get("retention_reference")
    try:
        return CycleSettings(
            quantity=presentation.get("quantity") or mcp_cycles.DEFAULT_QUANTITY,
            cycle_start=cycle_range.get("start") or 1,
            cycle_end=cycle_range.get("end"),
            retention_reference=RetentionReference.model_validate(reference) if reference else None,
            aggregate_replicates=(plot.get("aggregation") or {}).get("mode", "replicate_mean") == "replicate_mean",
            show_individual_cells=bool(presentation.get("show_individual_cells", True)),
            normalize_by_mass=bool(presentation.get("normalize_by_mass", False)),
            x_axis=presentation.get("cycles_x_axis") or "cycle",
            fec_convention=(computation.get("fec") or {}).get("convention") or "combined_throughput",
            hide_diagnostic_cycles=bool(presentation.get("hide_diagnostic_cycles", False)),
            # The card ignores reindexing with the FEC axis and offers it only with hiding on.
            reindex_diagnostic_cycles=bool(
                presentation.get("reindex_diagnostic_cycles", False)
                and presentation.get("hide_diagnostic_cycles", False)
                and (presentation.get("cycles_x_axis") or "cycle") != "fec"
            ),
            diagnostic_tolerance=presentation.get("diagnostic_tolerance", mcp_cycles.DEFAULT_DIAGNOSTIC_TOLERANCE),
            ce_overlay=bool(presentation.get("ce_overlay", True)),
            dispersion=(plot.get("aggregation") or {}).get("dispersion") or "std",
            min_n_for_band=(plot.get("aggregation") or {}).get("min_n_for_band") or 2,
            exclude_check_cycles_every_n=computation.get("exclude_check_cycles_every_n") or 0,
            cycle_pairing=computation.get("cycle_pairing") or "programmed",
        )
    except ValueError as error:  # pydantic ValidationError
        raise ToolInputError(
            "This plot's settings cannot be expressed as an assistant task: "
            + "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
        ) from None


def settings_from_saved_plot(family: str, plot: dict, spec: dict, samples: list[SampleRef]) -> Any:
    """Task settings equal to a saved plot's own (any task family); raises ``ToolInputError`` when inexpressible."""
    if family == "cycles":
        return _settings_from_plot(plot)
    return mcp_families.settings_from_plot(family, plot, spec, samples)


def _start_task_from_analysis(db: Session, args: StartFromAnalysisInput) -> dict:
    from ..models import Analysis
    from .mcp_discovery import plot_family

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    spec = analysis.spec or {}
    plot = next((p for p in spec.get("saved_plots") or [] if str(p.get("id")) == args.plot_id), None)
    if plot is None:
        raise ToolInputError(f"Analysis {args.analysis_id} has no saved plot '{args.plot_id}'.")
    family = plot_family(plot)
    if family not in mcp_families.TASK_FAMILIES:
        raise ToolInputError(
            "This family's tasks arrive in a later update. Only "
            + ", ".join(mcp_families.FAMILY_LABEL[f] for f in mcp_families.TASK_FAMILIES)
            + " plots can start a task now."
        )
    plot_entries = (plot.get("selection") or {}).get("entries") or []
    # The analysis owns one shared sample set; a plot's own entries are only a fallback.
    entries = (spec.get("selection") or {}).get("entries") or plot_entries
    samples = [
        SampleRef(kind="group" if e.get("kind") == "replicate_group" else "cell", id=e.get("ref_id"))
        for e in entries
        if isinstance(e, dict) and isinstance(e.get("ref_id"), int)
    ]
    if not samples:
        raise ToolInputError("This plot has no samples.")
    access = mcp_access.current()
    if any(not access.sample_ok(s.kind, s.id) for s in samples):
        raise ToolInputError("This analysis uses samples outside the folders shared with the assistant.")
    if len(samples) > mcp_cycles.MAX_SAMPLES:
        raise ToolInputError(
            f"This analysis has {len(samples)} samples; a task takes at most {mcp_cycles.MAX_SAMPLES}."
        )
    settings = settings_from_saved_plot(family, plot, spec, samples)
    kept, names = mcp_cycles.kept_from_plot(plot, family)
    shown_title = access.display("analysis", analysis.id, analysis.title)
    title = (args.title or f"{shown_title} - {plot.get('name') or 'Saved plot'}").strip()[:120] or "AI task"
    snapshot = mcp_tasks.create_task(
        db,
        title,
        samples,
        settings,
        _client(),
        family=family,
        kept=kept,
        kept_names=names,
        source_analysis_id=analysis.id,
    )
    mcp_tasks.add_action(snapshot["task_id"], f"Started from saved plot of analysis {analysis.id}")
    snapshot = mcp_tasks.get_task(snapshot["task_id"], touch=False)
    return {
        "summary": (
            f"Started task {snapshot['task_id']} (revision 1) from the saved plot."
            + (f" {len(names)} setting(s) are kept from the analysis." if names else "")
        ),
        **snapshot,
    }


PLOT_KEY_NOTE = "Which plot (its plot_key from the task snapshot); required when the task has several plots."


class UpdateTaskInput(_Strict):
    task_id: str
    expected_revision: int = Field(ge=1, description="The revision you last saw; a stale one is refused.")
    plot_key: str | None = Field(None, max_length=40, description=PLOT_KEY_NOTE)
    settings: dict[str, Any] | None = Field(
        None,
        description=(
            "Only the settings to change, in the plot's family; omitted ones keep their value "
            "(nested objects merge). Cycles keeps its settings object as before."
        ),
    )
    samples: list[SampleRef] | None = Field(
        None, min_length=1, max_length=mcp_cycles.MAX_SAMPLES, description="Replaces the whole sample list."
    )


def _update_task(db: Session, args: UpdateTaskInput) -> dict:
    snapshot = mcp_tasks.update_task(
        db, args.task_id, args.expected_revision, args.settings, args.samples, args.plot_key
    )
    return {"summary": f"Task is now at revision {snapshot['revision']}.", **snapshot}


class AddTaskPlotInput(_Strict):
    task_id: str
    expected_revision: int = Field(ge=1, description="The revision you last saw; a stale one is refused.")
    family: FAMILY_NAMES | None = Field(None, description="Family of the plot (omit when giving plots).")
    name: str | None = Field(None, min_length=1, max_length=200, description="Name of the saved plot; unique in the task.")
    settings: dict[str, Any] | None = Field(None, description=SETTINGS_NOTE)
    plots: list[PlotSpec] | None = Field(
        None, min_length=1, max_length=mcp_families.MAX_PLOTS, description=PLOTS_NOTE
    )


def _add_task_plot(db: Session, args: AddTaskPlotInput) -> dict:
    if args.plots is not None:
        if {"family", "name", "settings"} & args.model_fields_set:
            raise ToolInputError("Give either plots or the single-plot fields family, name and settings, not both.")
        task = mcp_tasks.all_plots(args.task_id)
        parsed = _batch_plots(db, args.plots, mcp_families.MAX_PLOTS - len(task["plots"]))
        snapshot = mcp_tasks.add_plots(db, args.task_id, args.expected_revision, parsed)
        return {
            "summary": f"Task is now at revision {snapshot['revision']} with {len(snapshot['plots'])} plot(s).",
            **snapshot,
        }
    if args.family is None:
        raise ToolInputError("Give family (one plot) or plots (several).")
    settings = mcp_families.parse_settings(args.family, args.settings)
    snapshot = mcp_tasks.add_plot(db, args.task_id, args.expected_revision, args.family, args.name, settings)
    return {
        "summary": f"Task is now at revision {snapshot['revision']} with {len(snapshot['plots'])} plot(s).",
        **snapshot,
    }


class RemoveTaskPlotInput(_Strict):
    task_id: str
    expected_revision: int = Field(ge=1, description="The revision you last saw; a stale one is refused.")
    plot_key: str = Field(max_length=40, description="The plot to remove (its plot_key); a task keeps at least one.")


def _remove_task_plot(db: Session, args: RemoveTaskPlotInput) -> dict:
    snapshot = mcp_tasks.remove_plot(args.task_id, args.expected_revision, args.plot_key)
    return {
        "summary": f"Task is now at revision {snapshot['revision']} with {len(snapshot['plots'])} plot(s).",
        **snapshot,
    }


class GetTaskInput(_Strict):
    task_id: str
    after_seq: int | None = Field(None, ge=0, description="Return only actions after this sequence number.")


def _get_task(db: Session, args: GetTaskInput) -> dict:
    return mcp_tasks.get_task(args.task_id, args.after_seq)


class ListTasksInput(_Strict):
    pass


def _list_tasks(db: Session, _args: ListTasksInput) -> dict:
    access = mcp_access.current()
    tasks = [
        task
        for task in mcp_tasks.list_tasks()
        if mcp_access.task_problem(access, task["samples"]) is None
    ]
    return {"summary": f"{len(tasks)} task(s).", "tasks": tasks}


class TaskIdInput(_Strict):
    task_id: str


def _finish_task(db: Session, args: TaskIdInput) -> dict:
    return mcp_tasks.finish_task(args.task_id)


class AddTaskNoteInput(_Strict):
    task_id: str
    text: str = Field(
        min_length=1,
        max_length=mcp_tasks.MAX_NOTE_CHARS,
        description="A short note for the scientist, shown in the task in CellXplorer: what you found or concluded.",
    )


def _add_task_note(db: Session, args: AddTaskNoteInput) -> dict:
    note = mcp_tasks.add_note(args.task_id, args.text)
    return {
        "summary": f"Added note {note['id']} ({note['n_notes']} of {mcp_tasks.MAX_NOTES} notes and comments).",
        "task_id": args.task_id,
        "note_id": note["id"],
    }


def hand_back_task(db: Session, task_id: str) -> dict:
    """Copy the scientist's plot settings from their copy into the held task as a new revision (Spec 126.12).

    Plots match by order and family; a task plot with no matching plot in the copy keeps its settings.
    The task's samples and every setting a task cannot express stay as they were.
    """
    from ..models import Analysis
    from .mcp_discovery import plot_family

    info = mcp_tasks.hold_info(task_id)
    analysis = db.get(Analysis, info["copy_id"])
    if analysis is None:
        raise mcp_tasks.TaskRefused("Your copy has been deleted. Use Release to give the task back unchanged.")
    spec = analysis.spec or {}
    copy_plots = spec.get("saved_plots") or []
    new_settings: dict[str, Any] = {}
    for index, entry in enumerate(info["plots"]):
        if index >= len(copy_plots):
            continue
        plot = copy_plots[index]
        if plot_family(plot) != entry["family"]:
            continue
        try:
            settings = settings_from_saved_plot(entry["family"], plot, spec, info["samples"])
            _effective, problems, _resolved = mcp_families.validate(db, entry["family"], info["samples"], settings)
        except ToolInputError as error:
            raise mcp_tasks.TaskRefused(f"Plot '{entry['name']}': {error}") from None
        if problems:
            raise mcp_tasks.TaskRefused(f"Plot '{entry['name']}': " + " ".join(problems))
        new_settings[entry["plot_key"]] = settings
    if not new_settings:
        raise mcp_tasks.TaskRefused(
            "No plot of your copy matches a plot of the task (plots match by order and family). "
            "Use Release to give the task back unchanged."
        )
    return mcp_tasks.apply_hand_back(task_id, info["revision"], new_settings)


class TaskValuesInput(_Strict):
    task_id: str
    plot_key: str | None = Field(None, max_length=40, description=PLOT_KEY_NOTE)
    plot_keys: list[str] | None = Field(
        None,
        min_length=1,
        max_length=mcp_families.MAX_PLOTS,
        description=(
            "Several plots in one call (their plot_keys). Returns one entry per plot in task order, each "
            "exactly what the single-plot call returns; a plot that cannot be calculated is an entry with "
            "its error. Time/Capacity plots share one max_total_points budget, split evenly. "
            "Exclusive with plot_key and all_plots."
        ),
    )
    all_plots: bool = Field(False, description="Every plot of the task, as plot_keys does.")
    max_points: int | None = Field(
        None,
        ge=2,
        le=mcp_time_capacity.MAX_POINTS,
        description=(
            "Time/Capacity only: the most points returned per curve (one sample, one cycle); default "
            f"{mcp_time_capacity.DEFAULT_MAX_POINTS}, at most {mcp_time_capacity.MAX_POINTS}. Longer curves are "
            "downsampled with the app's own min/max envelope sampler."
        ),
    )
    max_total_points: int | None = Field(
        None,
        ge=2,
        le=mcp_time_capacity.MAX_TOTAL_POINTS,
        description=(
            "Time/Capacity only: the most points returned over all curves together; default "
            f"{mcp_time_capacity.DEFAULT_TOTAL_POINTS}. Each curve gets a share of it (max_points stays the "
            "ceiling of one curve); raise it, or ask for fewer cycles, for more detail."
        ),
    )


def _family_values(
    db: Session, view: dict, max_points: int | None = None, max_total_points: int | None = None
) -> dict:
    family, settings = view["family"], view["settings"]
    effective, problems, resolved = mcp_families.validate(db, family, view["samples"], settings)
    if problems:
        raise ToolInputError("Cannot calculate: " + " ".join(problems))
    spec = mcp_families.family_spec(
        db, family, view["samples"], settings, "MCP family values", view["kept"], view["plot_key"]
    )
    result = mcp_families.compute_family(db, family, spec)
    shaped = mcp_families.shape_values(family, result, spec, settings, max_points, db, max_total_points)
    return {
        "summary": mcp_families.values_summary(family, shaped, len(resolved)),
        "family": family,
        "settings": effective,
        "data_signature": result.get("data_signature"),
        **shaped,
    }


def _prepare_values(db: Session, view: dict, tool: str) -> None:
    """Run the calculation a values call is about to need, as a background job when it will be long.

    The result lands in the shared result cache, so the ordinary path below it is then instant
    (Spec 126.13). An invalid selection is left to that path, which reports it.
    """
    family = view["family"]
    if family == "cycles":
        _effective, problems, _resolved = mcp_cycles.validate(db, view["samples"], view["settings"])
        if problems:
            return
        spec = mcp_cycles.cycles_spec(view["samples"], view["settings"], "MCP cycle values", view["kept"])
    else:
        _effective, problems, _resolved = mcp_families.validate(db, family, view["samples"], view["settings"])
        if problems:
            return
        spec = mcp_families.family_spec(
            db, family, view["samples"], view["settings"], "MCP family values", view["kept"], view["plot_key"]
        )
    mcp_calc_jobs.calculate(
        db, family, spec, view["samples"], still_calculating_label=tool, only_if_needed=True
    )


# Text of mcp_calc_jobs' "all calculation slots are taken" refusal.
BUSY_MARKER = "calculations are already running in CellXplorer"


def _get_task_values(db: Session, args: TaskValuesInput) -> dict:
    if args.plot_keys is not None or args.all_plots:
        if args.plot_key is not None or (args.plot_keys is not None and args.all_plots):
            raise ToolInputError("Give one of plot_key, plot_keys or all_plots.")
        return _get_values_of_plots(db, args)
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    mcp_tasks.begin_work(args.task_id)
    data = _calculate_plot_values(db, args.task_id, view, args.max_points, args.max_total_points, end=True)
    return {"task_id": args.task_id, "revision": view["revision"], "plot_key": view["plot_key"], **data}


def _calculate_plot_values(
    db: Session,
    task_id: str,
    view: dict,
    max_points: int | None,
    max_total_points: int | None,
    *,
    end: bool,
) -> dict:
    """One plot's values with the task's work state and action log kept as the single call does.

    ``end`` closes the work state (a batch closes it once, after every plot).
    """
    from . import mcp_read_tools

    revision = view["revision"]
    prefix = f"{view['name']}: " if view["multi"] else ""

    def finish(ok: bool) -> None:
        if end:
            mcp_tasks.end_work(task_id, ok)

    try:
        _prepare_values(db, view, "get_task_values")
        if view["family"] == "cycles":
            data = mcp_read_tools._get_cycle_values(
                db,
                mcp_read_tools.CycleValuesInput(samples=view["samples"], settings=view["settings"]),
                view["kept"],
            )
            label = (data.get("quantity") or {}).get("label") or view["settings"].quantity
        else:
            data = _family_values(db, view, max_points, max_total_points)
            label = mcp_families.FAMILY_LABEL[view["family"]]
    except mcp_calc_jobs.StillCalculating as error:
        # Not a failure: the job continues and a repeat call collects it.
        finish(True)
        mcp_tasks.add_action(task_id, f"{prefix}{str(error).split(';')[0]}")
        raise
    except mcp_calls.CallCancelled:
        finish(True)
        mcp_tasks.add_action(task_id, f"{prefix}Calculation cancelled")
        raise
    except Exception as error:
        if isinstance(error, ToolInputError) and BUSY_MARKER in str(error):
            # Every calculation slot is taken: retryable, not a failure of the task.
            finish(True)
            mcp_tasks.add_action(task_id, f"{prefix}Waiting for a free calculation slot")
            raise
        finish(False)
        # Only a ToolInputError's text is meant for the model; anything else may
        # carry paths or SQL and stays in the log.
        reason = str(error) if isinstance(error, ToolInputError) else "internal error"
        mcp_tasks.add_action(task_id, f"{prefix}Calculation failed: {reason}", "failed")
        raise
    finish(True)
    mcp_tasks.set_last_result_key(task_id, revision, data.get("data_signature"))
    mcp_tasks.add_action(task_id, f"{prefix}Calculated {label}")
    return data


def _get_values_of_plots(db: Session, args: TaskValuesInput) -> dict:
    """Several plots of a task in one call (Spec 126.16)."""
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
    views = [mcp_tasks.current_plot(args.task_id, key) for key in keys]
    # Every Time/Capacity plot gets an even share of one point budget.
    n_time = sum(1 for view in views if view["family"] == "time_capacity")
    total = args.max_total_points or mcp_time_capacity.DEFAULT_TOTAL_POINTS
    share = max(2, total // n_time) if n_time else None
    mcp_tasks.begin_work(args.task_id)
    entries: list[dict] = []
    failed = 0
    try:
        for view in views:
            try:
                data = _calculate_plot_values(
                    db, args.task_id, view, args.max_points,
                    share if view["family"] == "time_capacity" else None, end=False,
                )
            except (mcp_calc_jobs.StillCalculating, mcp_calls.CallCancelled):
                raise
            except ToolInputError as error:
                if BUSY_MARKER in str(error):
                    raise
                failed += 1
                entries.append(
                    {"plot_key": view["plot_key"], "name": view["name"], "family": view["family"], "error": str(error)}
                )
                continue
            except Exception:
                logger.exception("MCP get_task_values: plot %s of task %s failed", view["plot_key"], args.task_id)
                failed += 1
                entries.append(
                    {"plot_key": view["plot_key"], "name": view["name"], "family": view["family"], "error": "internal error"}
                )
                continue
            entries.append(
                {
                    "task_id": args.task_id,
                    "revision": view["revision"],
                    "plot_key": view["plot_key"],
                    "name": view["name"],
                    "family": view["family"],
                    **data,
                }
            )
    except BaseException:
        mcp_tasks.end_work(args.task_id, True)
        raise
    mcp_tasks.end_work(args.task_id, failed == 0)
    return {
        "summary": f"Values of {len(entries) - failed} of {len(entries)} plot(s)."
        + (f" {failed} could not be calculated; see their error." if failed else ""),
        "task_id": args.task_id,
        "revision": everything["revision"],
        "plots": entries,
    }


class RenderFigureInput(_Strict):
    task_id: str
    plot_key: str | None = Field(None, max_length=40, description=PLOT_KEY_NOTE)
    format: Literal["png", "svg", "pdf"] = "png"
    width_px: int = Field(1600, ge=320, le=mcp_render_queue.MAX_SIDE_PX)
    height_px: int | None = Field(
        None, ge=240, le=mcp_render_queue.MAX_SIDE_PX, description="Omit for the plot card's aspect ratio."
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


FIGURE_MIME = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}


def attach_figure(
    structured: dict[str, Any], fmt: str, files: dict[str, Any], uri_base: str, *, linkable: bool = False
) -> None:
    """Add the drawn figure to a tool result: an image the model can see, or an embedded resource.

    A ``linkable`` figure (a task's, readable through ``resources/read``) over 2 MB is returned
    as a resource link instead of inline bytes (Spec 126.13).
    """
    full = files["full"]
    shown = files["model"] if (fmt == "png" and files["model"]) else full
    if fmt == "png" and files["model"]:
        structured["note"] = "The image shown is a reduced copy; the full-size file is kept by CellXplorer."
    if linkable and len(shown) > LINK_OVER_BYTES:
        structured["note"] = (
            "The figure is larger than 2 MB, so it is returned as a resource link; read the link's URI "
            "with resources/read to get the full file."
        )
        structured["_extra_content"] = [
            {
                "type": "resource_link",
                "uri": f"{uri_base}.{fmt}",
                "name": f"figure.{fmt}",
                "mimeType": FIGURE_MIME[fmt],
                "size": len(full),
            }
        ]
    elif len(shown) > MAX_INLINE_BYTES:
        structured["note"] = (
            "The figure is too large to return inline; open a copy of the task in CellXplorer "
            "or ask for a smaller size."
        )
    elif fmt == "png":
        structured["_extra_content"] = [{"type": "image", "data": _b64(shown), "mimeType": "image/png"}]
    elif fmt == "svg":
        structured["_extra_content"] = [
            {
                "type": "resource",
                "resource": {
                    "uri": f"{uri_base}.svg",
                    "mimeType": "image/svg+xml",
                    "text": full.decode("utf-8", errors="replace"),
                },
            }
        ]
    else:
        structured["_extra_content"] = [
            {
                "type": "resource",
                "resource": {"uri": f"{uri_base}.pdf", "mimeType": "application/pdf", "blob": _b64(full)},
            }
        ]


TIME_CAPACITY_FIGURES_OFF = "Figures for Time/Capacity are not available yet; the values are."


def _draw_figure(db: Session, args: RenderFigureInput) -> tuple[dict[str, Any], dict[str, Any], Any]:
    """Draw one plot through the app window: ``(structured result, stored files, request)``.

    Shared by ``render_figure`` (returns the image) and ``export_figure`` (writes it to Downloads).
    """
    view = mcp_tasks.current_plot(args.task_id, args.plot_key)
    family, revision = view["family"], view["revision"]
    if family == "time_capacity" and not config.MCP_TIME_CAPACITY_FIGURES:
        # Spec 126.9 / D9: gated until a real recording has matched the saved-plot export.
        prefix = f"{view['name']}: " if view["multi"] else ""
        mcp_tasks.add_action(args.task_id, f"{prefix}Time/Capacity figures are not available yet", "failed")
        raise ToolInputError(TIME_CAPACITY_FIGURES_OFF + " Use get_task_values for the curves.")
    effective, problems, _resolved = mcp_families.validate(db, family, view["samples"], view["settings"])
    if problems:
        raise ToolInputError("Cannot draw: " + " ".join(problems))
    spec, plot = _bundle(db, view, args.task_id, view["title"], revision)
    try:
        # A long calculation runs as a background job; the rest of the call's budget is kept for drawing.
        result = mcp_calc_jobs.calculate(
            db,
            family,
            spec,
            view["samples"],
            reserve=mcp_render_queue.WAIT_FOR_WINDOW_SECONDS + mcp_render_queue.CLAIM_TIMEOUT_SECONDS,
            still_calculating_label="render_figure",
        )
    except mcp_calc_jobs.StillCalculating as error:
        mcp_tasks.add_action(args.task_id, f"{view['name'] + ': ' if view['multi'] else ''}{str(error).split(';')[0]}")
        raise
    key = result.get("data_signature")
    mcp_tasks.set_last_result_key(args.task_id, revision, key)
    prefix = f"{view['name']}: " if view["multi"] else ""
    size_text = f"{args.width_px} px wide" if args.height_px is None else f"{args.width_px} × {args.height_px} px"
    fmt = args.format.upper()
    request = mcp_render_queue.submit(
        task_id=args.task_id,
        revision=revision,
        spec=spec,
        plot=plot,
        family=family,
        result_key=key,
        fmt=args.format,
        width=args.width_px,
        height=args.height_px,
    )
    mcp_tasks.begin_work(args.task_id)
    mcp_tasks.add_action(args.task_id, f"{prefix}Drawing {fmt} {size_text}")
    # The wait can last 80 s; do not hold a pooled database connection through it.
    db.close()
    finished = mcp_render_queue.wait(request)
    if finished.cancelled:
        # The client cancelled: the request was withdrawn, so the task is simply ready again.
        mcp_tasks.end_work(args.task_id, True)
        mcp_tasks.add_action(args.task_id, f"{prefix}Figure request cancelled")
        raise mcp_calls.CallCancelled()
    if finished.state != "done":
        mcp_tasks.end_work(args.task_id, False)
        message = finished.message or "The figure could not be drawn."
        mcp_tasks.add_action(args.task_id, f"{prefix}Figure not drawn: {message}", "failed")
        raise ToolInputError(message)
    mcp_tasks.end_work(args.task_id, True)
    width = finished.pixel_width or args.width_px
    height = finished.pixel_height or args.height_px
    mcp_tasks.add_action(args.task_id, f"{prefix}Drew {fmt} {width} × {height or '?'} px")
    files = mcp_render_queue.read_files(finished)
    full = files["full"]
    if full is None:
        raise ToolInputError("The figure was drawn but its file is no longer available; ask again.")
    structured: dict[str, Any] = {
        "task_id": args.task_id,
        "revision": revision,
        "plot_key": view["plot_key"],
        "format": args.format,
        "width_px": width,
        "height_px": height,
        "bytes": len(full),
    }
    structured["summary"] = f"Drew {fmt} {width} × {height or '?'} px for revision {revision}."
    report_outside_range(structured, finished)
    return structured, files, finished


def report_outside_range(structured: dict[str, Any], finished: Any) -> None:
    """Say which points the figure's axis ranges leave out (Spec 126.18 D4); they are never dropped from the values."""
    outside = getattr(finished, "outside_range", None)
    if not outside:
        return
    structured["outside_axis_range"] = outside
    parts = []
    for entry in outside:
        count = entry["below"] + entry["above"]
        low, high = entry["range"]
        lines = f" ({', '.join(entry['lines'][:3])})" if entry.get("lines") else ""
        parts.append(
            f"{count} point{'s' if count != 1 else ''} outside the {entry['axis']} axis range {low:g} to {high:g}, "
            f"from {entry['min']:g} to {entry['max']:g}{lines}"
        )
    structured["summary"] += (
        " Not drawn because of the axis range: " + "; ".join(parts) + ". They are still in the values; widen or "
        "clear the range to show them."
    )


def _render_figure(db: Session, args: RenderFigureInput) -> dict:
    structured, files, _finished = _draw_figure(db, args)
    attach_figure(
        structured,
        args.format,
        files,
        f"cellxplorer://task/{args.task_id}/figure-r{structured['revision']}",
        linkable=True,
    )
    return structured


class SaveAnalysisInput(_Strict):
    task_id: str
    title: str = Field(min_length=1, max_length=200, description="Title of the new analysis.")
    plot_name: str | None = Field(None, max_length=200, description="Name of its saved plot; default the task title.")
    request_id: str = Field(
        min_length=8, max_length=100, description="Client-generated ID; repeating it returns the same analysis."
    )
    folder_id: int | None = Field(
        None, ge=1, description="File the new analysis in this folder (IDs from browse_folders); omit to leave it unfiled."
    )


def _existing_save(db: Session, task_id: str, request_id: str):
    """The analysis an earlier save of this task with this request ID created.

    Scoped to the task (task IDs are never reused), so a client that reuses a
    simple ID such as ``save-1`` in a later task still saves.
    """
    from sqlalchemy import func

    from ..models import Analysis

    rows = db.query(Analysis).filter(
        func.json_extract(Analysis.provenance, "$.mcp_save_request.request_id") == request_id
    )
    for analysis in rows:
        marker = (analysis.provenance or {}).get("mcp_save_request")
        if isinstance(marker, dict) and marker.get("task_id") == task_id:
            return analysis
    return None


def _save_payload(analysis) -> dict:
    plots = (analysis.spec or {}).get("saved_plots") or []
    payload = {
        "analysis_id": analysis.id,
        "plot_id": plots[0]["id"] if plots else None,
        "title": analysis.title,
        "folder_id": analysis.folder_id,
    }
    if len(plots) > 1:
        payload["plots"] = [{"plot_id": p["id"], "name": p["name"]} for p in plots]
    return payload


def _unique_plot_names(plots: list[dict], first_name: str | None) -> None:
    """Saved-plot names are unique within an analysis; a clash gets a number."""
    taken: set[str] = set()
    for index, plot in enumerate(plots):
        base = (first_name if index == 0 and first_name else plot["name"]).strip() or plot["name"]
        name, number = base, 1
        while name.casefold() in taken:
            number += 1
            name = f"{base} ({number})"
        taken.add(name.casefold())
        plot["name"] = name


def _merged_provenance(engine, results: list[dict]) -> dict:
    """Parser pins of every plot's result: the first result's header plus all cells' sources.

    A Time/Capacity result carries no per-cell source pins (the app never pins from it); with
    only such plots the provenance pins nothing, so every source resolves to its current parser.
    """
    sourced = [result for result in results if "sources" in result]
    provenance = engine.build_provenance(sourced[0] if sourced else {**results[0], "sources": []})
    sources = {entry["cell_id"]: entry for entry in provenance["sources"]}
    for result in sourced[1:]:
        for entry in result["sources"]:
            sources.setdefault(entry["cell_id"], entry)
    provenance["sources"] = list(sources.values())
    return provenance


def _save_as_new_analysis(db: Session, args: SaveAnalysisInput) -> dict:
    from . import analysis_engine as engine
    from .activity_log import record_activity
    from .entity_ids import next_analysis_id
    from ..models import Analysis, Folder
    from ..routers.analyses import analysis_name_exists

    title = args.title.strip()
    if not title:
        raise ToolInputError("The title must contain text.")
    if args.folder_id is not None and db.get(Folder, args.folder_id) is None:
        raise ToolInputError(f"No folder with ID {args.folder_id}.")
    # Folder scope: a new analysis lands in a shared folder, the first by default (Spec 126.14).
    folder_id = args.folder_id if args.folder_id is not None else mcp_access.current().default_folder_id
    if mcp_access.current().restricted and folder_id is None:
        raise ToolInputError("No folder is shared with the assistant, so a new analysis cannot be filed anywhere.")
    with _save_lock:
        existing = _existing_save(db, args.task_id, args.request_id)
        if existing is not None:
            return {
                "summary": f"Already saved as analysis '{existing.title}'.",
                "already_saved": True,
                **_save_payload(existing),
            }
        from . import analysis_refresh

        spec, plots, data, plot_specs = task_specs_and_plots(db, args.task_id)
        try:
            revision = analysis_refresh.require_current(db, spec)
        except engine.CanonicalCyclingUnavailable as exc:
            raise ToolInputError(str(exc)) from exc
        results = []
        for entry, plot_spec in zip(data["plots"], plot_specs):
            _effective, problems, _resolved = mcp_families.validate(
                db, entry["family"], data["samples"], entry["settings"]
            )
            if problems:
                prefix = f"{entry['name']}: " if len(plots) > 1 else ""
                raise ToolInputError("Cannot save: " + prefix + " ".join(problems))
            try:
                results.append(mcp_families.compute_family(db, entry["family"], plot_spec))
            except ToolInputError as error:
                prefix = f"{entry['name']}: " if len(plots) > 1 else ""
                raise ToolInputError(prefix + str(error)) from None
        candidate, number = title, 1
        while analysis_name_exists(db, candidate, folder_id):
            number += 1
            candidate = f"{title} ({number})"
        spec["title"] = candidate
        _unique_plot_names(plots, (args.plot_name or "").strip() or None)
        spec["saved_plots"] = plots
        provenance = _merged_provenance(engine, results)
        provenance["mcp_save_request"] = {
            "request_id": args.request_id,
            "task_id": args.task_id,
            "revision": data["revision"],
            "client_name": _client(),
            "saved_at": _now_iso(),
        }
        analysis = Analysis(
            id=next_analysis_id(db), title=candidate, spec=spec, provenance=provenance, folder_id=folder_id
        )
        db.add(analysis)
        record_activity(
            db,
            category="analysis",
            action="analysis_created_by_ai",
            message=f"Analysis '{candidate}' was created by an AI client.",
            entity_type="analysis",
            entity_id=analysis.id,
            details={
                "title": candidate,
                "folder_id": folder_id,
                "client": _client(),
                "session": mcp_tasks.CURRENT_SESSION.get(),
            },
        )
        db.flush()
        try:
            analysis_refresh.require_current(db, spec, revision)
        except engine.CanonicalCyclingUnavailable as exc:
            db.rollback()
            raise ToolInputError(str(exc)) from exc
        db.commit()
        payload = _save_payload(analysis)
    mcp_tasks.set_saved(args.task_id, analysis.id)
    mcp_tasks.add_action(args.task_id, f"Saved as analysis '{candidate}'")
    return {"summary": f"Saved as analysis '{candidate}'.", "already_saved": False, **payload}


def _quoted(text: str, limit: int = 80) -> str:
    clean = " ".join(str(text).split())
    return "'" + (clean[: limit - 1] + "…" if len(clean) > limit else clean) + "'"


def _describe_start(args: StartTaskInput) -> str:
    count = len(args.samples)
    if args.plots:
        return (
            f"Start an assistant task {_quoted(args.title)} with {len(args.plots)} plot"
            f"{'' if len(args.plots) == 1 else 's'} on {count} sample{'' if count == 1 else 's'}"
        )
    return f"Start an assistant task {_quoted(args.title)} on {count} sample{'' if count == 1 else 's'}"


def _describe_start_from_analysis(args: StartFromAnalysisInput) -> str:
    return f"Start an assistant task from saved plot {_quoted(args.plot_id)} of analysis {args.analysis_id}"


def _describe_update(args: UpdateTaskInput) -> str:
    parts = []
    if args.settings:
        parts.append("settings")
    if args.samples is not None:
        parts.append("samples")
    return f"Change the {' and '.join(parts) or 'settings'} of the assistant's task"


def _describe_values(args: TaskValuesInput) -> str:
    return "Calculate the values of the assistant's task"


def _describe_add_plot(args: AddTaskPlotInput) -> str:
    if args.plots:
        return f"Add {len(args.plots)} plot{'' if len(args.plots) == 1 else 's'} to the assistant's task"
    if args.family is None:
        return "Add a plot to the assistant's task"
    return f"Add a {mcp_families.FAMILY_LABEL[args.family]} plot to the assistant's task"


def _describe_remove_plot(args: RemoveTaskPlotInput) -> str:
    return "Remove a plot from the assistant's task"


def _describe_render(args: RenderFigureInput) -> str:
    return f"Draw a {args.format.upper()} figure of the assistant's task"


def _describe_note(args: AddTaskNoteInput) -> str:
    return "Add a note to the assistant's task"


def _describe_finish(args: TaskIdInput) -> str:
    return "Mark the assistant's task as finished"


def _describe_save(args: SaveAnalysisInput) -> str:
    count = mcp_tasks.plot_count(args.task_id) or 1
    where = f" in folder {args.folder_id}" if args.folder_id else ""
    return f"Save a new analysis {_quoted(args.title)} with {count} plot{'' if count == 1 else 's'}{where}"


TASK_TOOLS: list[dict[str, Any]] = [
    {
        "name": "start_task",
        "schema_hook": _settings_schema,
        "category": "work",
        "describe": _describe_start,
        "read_only": False,
        "description": (
            "Start an assistant task: a sample set (cells or replicate groups, 1-20) and a first plot "
            "of a family (cycles by default; steps, dcir, chargeability, rate_capability or time_capacity) with its "
            "settings, validated like validate_cycle_settings. Steps and DCIR name protocol steps by "
            "the signatures and step numbers from get_protocol / find_dcir_pulses. Returns the task "
            "snapshot with its ID, plot_key and revision 1. Give plots (up to the task limit) instead of "
            "family/settings to start with several plots in one call; all are checked and nothing is created "
            "if any is wrong. The scientist sees the task in Activity Center."
        ),
        "input_model": StartTaskInput,
        "handler": _start_task,
    },
    {
        "name": "start_task_from_analysis",
        "category": "work",
        "describe": _describe_start_from_analysis,
        "read_only": False,
        "description": (
            "Start an assistant task from a saved plot of an existing analysis (Cycles, Steps, DCIR, "
            "chargeability, rate capability or Time/Capacity): the same samples and settings. Settings the "
            "task model cannot express (style, shading, formation cycles, hidden samples...) are kept and "
            "named in kept_from_analysis, so a later save reproduces the plot. The analysis is not changed."
        ),
        "input_model": StartFromAnalysisInput,
        "handler": _start_task_from_analysis,
    },
    {
        "name": "update_task",
        "schema_hook": _patch_schema,
        "category": "work",
        "describe": _describe_update,
        "read_only": False,
        "description": (
            "Change one plot's settings and/or the task's samples. Pass the revision you last saw; a "
            "stale revision returns an error with the current task; name the plot with plot_key when "
            "the task has several. Returns the new snapshot."
        ),
        "input_model": UpdateTaskInput,
        "handler": _update_task,
    },
    {
        "name": "add_task_plot",
        "schema_hook": _settings_schema,
        "category": "work",
        "describe": _describe_add_plot,
        "read_only": False,
        "description": (
            f"Add another plot (at most {mcp_families.MAX_PLOTS} per task) of any supported family to a "
            "task; it shares the task's samples. Pass the revision you last saw. Returns the snapshot "
            "with the new plot's plot_key. Give plots instead of family/settings to add several at once, "
            "all or nothing."
        ),
        "input_model": AddTaskPlotInput,
        "handler": _add_task_plot,
    },
    {
        "name": "remove_task_plot",
        "category": "work",
        "describe": _describe_remove_plot,
        "read_only": False,
        "description": "Remove one plot from a task (a task keeps at least one). Pass the revision you last saw.",
        "input_model": RemoveTaskPlotInput,
        "handler": _remove_task_plot,
    },
    {
        "name": "get_task",
        "category": "read",
        "read_only": True,
        "description": (
            "Return one task: samples, settings, state and its last 20 actions (use after_seq for more), your "
            "notes and the scientist's comments (their words, labelled). State 'held' means the scientist took "
            "the task over: work and change calls on it are refused until they hand it back or release it."
        ),
        "input_model": GetTaskInput,
        "handler": _get_task,
    },
    {
        "name": "list_tasks",
        "category": "read",
        "read_only": True,
        "description": "List the tasks kept by CellXplorer (at most 20; idle ones expire after 24 hours).",
        "input_model": ListTasksInput,
        "handler": _list_tasks,
    },
    {
        "name": "add_task_note",
        "category": "work",
        "describe": _describe_note,
        "read_only": False,
        "description": (
            f"Add a short note (at most {mcp_tasks.MAX_NOTE_CHARS:,} characters) that the scientist reads in the "
            f"task in CellXplorer, for example a finding or a question. A task keeps at most {mcp_tasks.MAX_NOTES} "
            "notes and scientist comments together. get_task returns the notes and the scientist's comments."
        ),
        "input_model": AddTaskNoteInput,
        "handler": _add_task_note,
    },
    {
        "name": "get_task_values",
        "category": "work",
        "describe": _describe_values,
        "read_only": False,
        "description": (
            "Calculate the values of one plot of a task's current revision: per-cycle values for "
            "Cycles (same as get_cycle_values), per-occurrence lines for Steps and DCIR, curves for "
            "chargeability and capacity per rate for rate capability, at most "
            f"{mcp_families.MAX_VALUES} values per series. Time/Capacity returns voltage and current, "
            "dQ/dV, dV/dQ or charge balance and SOC per sample and cycle, downsampled to max_points "
            f"(default {mcp_time_capacity.DEFAULT_MAX_POINTS}, at most {mcp_time_capacity.MAX_POINTS}) per curve. "
            "plot_keys or all_plots returns several plots in one call, one entry each in task order."
        ),
        "input_model": TaskValuesInput,
        "handler": _get_task_values,
    },
    {
        "name": "render_figure",
        "category": "work",
        "describe": _describe_render,
        "read_only": False,
        "description": (
            "Draw one plot's figure with CellXplorer's own plot builders as a PNG, SVG or PDF "
            "(width 320-4000 px). The open CellXplorer window draws it, so CellXplorer must be "
            "running; otherwise an error says so and get_task_values still works. PNG is returned "
            "as an image the model can see. A Time/Capacity figure keeps the plot's x range and draws "
            "the rows inside it at the image's resolution, as the app's own export does."
        ),
        "input_model": RenderFigureInput,
        "handler": _render_figure,
    },
    {
        "name": "save_as_new_analysis",
        "category": "create",
        "describe": _describe_save,
        "read_only": False,
        "idempotent": True,
        "description": (
            "Save the task as a NEW analysis with all of its plots as saved plots. Repeating the same "
            "request_id returns the same analysis. Existing analyses are never changed."
        ),
        "input_model": SaveAnalysisInput,
        "handler": _save_as_new_analysis,
    },
    {
        "name": "finish_task",
        "category": "work",
        "describe": _describe_finish,
        "read_only": False,
        "description": "Mark a task finished. It stays listed until it expires.",
        "input_model": TaskIdInput,
        "handler": _finish_task,
    },
]
