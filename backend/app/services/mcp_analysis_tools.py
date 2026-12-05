"""Finishing a saved analysis through the connection (Spec 126.18).

``update_saved_plot`` applies a task plot's style (or style and settings) to one saved plot of an
existing analysis; ``preview_analysis_deletion`` and ``delete_analysis`` remove a draft analysis.
Every write goes through the app's own route functions: the update through the guarded analysis
save (``expected_modified_at``, retried once against a fresh read), the deletion through the app's
delete, which also removes the analysis's cached plot images. Cell data is never touched.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from . import mcp_access, mcp_families, mcp_style, mcp_task_tools, mcp_tasks
from .mcp_cycles import ToolInputError, _Strict
from .mcp_library_tools import _http_text, _now_iso, log_ai

_TAB_NAMES = {
    "cycles": "Cycles",
    "steps": "Steps",
    "dcir": "DCIR",
    "chargeability": "Chargeability",
    "crate": "Rate capability",
    "time_capacity": "Time/Capacity",
}


def _analysis(db: Session, analysis_id: int):
    from ..models import Analysis

    analysis = db.get(Analysis, analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {analysis_id}.")
    return analysis


def _saved_plot(spec: dict, plot_id: str, analysis_id: int) -> dict:
    plot = next((p for p in spec.get("saved_plots") or [] if str(p.get("id")) == plot_id), None)
    if plot is None:
        raise ToolInputError(
            f"Analysis {analysis_id} has no saved plot '{plot_id}'. get_analysis lists its plots and their IDs."
        )
    return plot


# ------------------------------------------------------------------ update_saved_plot


class UpdateSavedPlotInput(_Strict):
    task_id: str
    plot_key: str | None = Field(None, description="The task plot to apply; omit for the task's first plot.")
    expected_revision: int = Field(ge=1, description="The task revision you last saw; a stale one is refused.")
    analysis_id: int = Field(ge=1, description="The analysis that holds the saved plot (IDs from list_analyses).")
    plot_id: str = Field(min_length=1, max_length=200, description="The saved plot to update (IDs from get_analysis).")
    apply: Literal["style", "style_and_settings"] = Field(
        "style_and_settings",
        description=(
            "style: only the figure style (colours, legend, names, axes, fonts). style_and_settings: also the "
            "plot's calculation and display settings (cycles, quantity, view and so on)."
        ),
    )


def _task_plot(args: UpdateSavedPlotInput) -> dict:
    """The task plot's view (``mcp_tasks.all_plots`` entry), checked against the expected revision."""
    revision = mcp_tasks.revision_of(args.task_id)
    if revision is None:
        raise ToolInputError(f"Unknown task '{args.task_id}'.")
    if revision != args.expected_revision:
        raise ToolInputError(
            f"The task is at revision {revision}, not {args.expected_revision}; look at it again (get_task) and "
            "pass the revision you checked."
        )
    data = mcp_tasks.all_plots(args.task_id)
    keys = [p["plot_key"] for p in data["plots"]]
    key = args.plot_key or keys[0]
    entry = next((p for p in data["plots"] if p["plot_key"] == key), None)
    if entry is None:
        raise ToolInputError(f"The task has no plot '{key}'. Its plots are: {', '.join(keys)}.")
    return {"data": data, "entry": entry, "index": keys.index(key)}


def _family_of(plot: dict) -> str:
    from .mcp_discovery import plot_family

    return plot_family(plot)


def _check_update(db: Session, args: UpdateSavedPlotInput) -> tuple[Any, dict, dict]:
    """``(analysis, saved plot, task view)``; refuses what can never work, before any approval."""
    found = _task_plot(args)
    analysis = _analysis(db, args.analysis_id)
    saved = _saved_plot(analysis.spec or {}, args.plot_id, analysis.id)
    family = found["entry"]["family"]
    if _family_of(saved) != family:
        raise ToolInputError(
            f"The saved plot '{saved.get('name')}' is a {_TAB_NAMES.get(saved.get('tab'), saved.get('tab'))} plot and "
            f"the task plot is {family.replace('_', '/')}: a plot can only be updated from a task plot of its own kind."
        )
    if args.apply == "style_and_settings":
        have = {(e.get("kind"), e.get("ref_id")) for e in ((analysis.spec or {}).get("selection") or {}).get("entries") or []}
        missing = [e for e in mcp_families._entries(found["data"]["samples"]) if (e["kind"], e["ref_id"]) not in have]
        if missing:
            raise ToolInputError(
                f"The task has {len(missing)} sample(s) the analysis does not have; updating settings never adds "
                "samples. Use add_plots_to_analysis to add a plot with new samples, or apply only the style."
            )
    return analysis, saved, found


def _precheck_update(db: Session, args: UpdateSavedPlotInput) -> None:
    _check_update(db, args)


def _style_of(presentation: dict, tab: str) -> dict | None:
    return (presentation.get("plot_styles") or {}).get(tab) or presentation.get("plot_style")


def _with_style(presentation: dict, tab: str, style: dict | None) -> dict:
    """``presentation`` with ``style`` as the plot's own (normalised, CE lines under the app's key)."""
    out = copy.deepcopy(presentation)
    styles = dict(out.get("plot_styles") or {})
    if style is None:
        styles.pop(tab, None)
        out.pop("plot_style", None)
    else:
        full = mcp_style.normalize_style(style)
        full["export_settings_version"] = mcp_style.EXPORT_VERSION
        styles[tab] = full
        out["plot_style"] = copy.deepcopy(full)
    out["plot_styles"] = styles
    return out


def updated_plot(saved: dict, task_plot: dict, apply: str, now: str) -> dict:
    """The saved plot with the task plot's style (or settings too); identity and sample visibility kept."""
    tab = saved["tab"]
    plot = copy.deepcopy(saved)
    if apply == "style_and_settings":
        plot["computation"] = copy.deepcopy(task_plot["computation"])
        plot["aggregation"] = copy.deepcopy(task_plot["aggregation"])
        presentation = copy.deepcopy(task_plot["presentation"])
    else:
        presentation = copy.deepcopy(saved.get("presentation") or {})
    plot["presentation"] = _with_style(presentation, tab, _style_of(task_plot.get("presentation") or {}, tab))
    plot["modified_at"] = now
    return plot


def _same(a: dict, b: dict) -> bool:
    keys = ("computation", "aggregation", "presentation")
    return all(a.get(k) == b.get(k) for k in keys)


def _update_saved_plot(db: Session, args: UpdateSavedPlotInput) -> dict:
    from ..routers import analyses as analyses_router

    analysis, _saved, found = _check_update(db, args)
    entry, data = found["entry"], found["data"]
    if args.apply == "style_and_settings":
        _effective, problems, _resolved = mcp_families.validate(db, entry["family"], data["samples"], entry["settings"])
        if problems:
            raise ToolInputError("Cannot update: " + " ".join(problems))
    _spec, plots, _data, plot_specs = mcp_task_tools.task_specs_and_plots(db, args.task_id)
    task_plot, task_spec = plots[found["index"]], plot_specs[found["index"]]

    for attempt in (1, 2):
        db.expire_all()
        analysis = _analysis(db, args.analysis_id)
        expected = analysis.modified_at.isoformat()
        spec = copy.deepcopy(analysis.spec or {})
        saved = _saved_plot(spec, args.plot_id, analysis.id)
        new_plot = updated_plot(saved, task_plot, args.apply, _now_iso())
        if _same(saved, new_plot):
            return {
                "summary": f"The saved plot '{saved.get('name')}' already has this {args.apply.replace('_', ' ')}; nothing changed.",
                "analysis_id": analysis.id,
                "title": analysis.title,
                "plot_id": args.plot_id,
                "changed": False,
            }
        plots_now = spec.get("saved_plots") or []
        index = next(i for i, p in enumerate(plots_now) if str(p.get("id")) == args.plot_id)
        plots_now[index] = new_plot
        spec["saved_plots"] = plots_now
        if index == 0:
            # The editor aligns the analysis-level view to its first saved plot on opening.
            for section in ("computation", "aggregation", "presentation"):
                spec[section] = copy.deepcopy(new_plot[section])
        if args.apply == "style_and_settings":
            protocol, dcir = mcp_families.merge_segments([spec, task_spec])
            if protocol or "protocol_segments" in spec:
                spec["protocol_segments"] = protocol
            if dcir or "dcir_segments" in spec:
                spec["dcir_segments"] = dcir
        try:
            analyses_router.update_analysis(
                analysis.id, analyses_router.AnalysisUpdate(spec=spec, expected_modified_at=expected), db
            )
            break
        except HTTPException as error:
            code = error.detail.get("code") if isinstance(error.detail, dict) else None
            db.rollback()
            if code != "analysis_changed":
                raise ToolInputError(_http_text(error)) from None
            if attempt == 2:
                raise ToolInputError(
                    "The analysis was changed elsewhere while the plot was being updated, twice in a row; "
                    "nothing was changed. Try again."
                ) from None
    what = "style" if args.apply == "style" else "style and settings"
    name = str(new_plot.get("name") or args.plot_id)
    log_ai(
        db,
        "ai_update_saved_plot",
        f"An AI client updated the {what} of plot '{name}' in analysis '{analysis.title}'.",
        category="analysis",
        entity_type="analysis",
        entity_id=analysis.id,
        task=args.task_id,
        plot_id=args.plot_id,
        applied=args.apply,
    )
    mcp_tasks.add_action(args.task_id, f"Updated the {what} of plot '{name}' in analysis '{analysis.title}'")
    return {
        "summary": f"Updated the {what} of plot '{name}' in analysis '{analysis.title}'.",
        "analysis_id": analysis.id,
        "title": analysis.title,
        "plot_id": args.plot_id,
        "plot_name": name,
        "applied": args.apply,
        "changed": True,
        "note": (
            "The analysis's other plots, its samples and this plot's sample visibility are unchanged. "
            "render_saved_plot draws the updated plot; the cached thumbnail refreshes when the analysis "
            "is next opened in CellXplorer."
        ),
    }


def _describe_update(args: UpdateSavedPlotInput) -> str:
    what = "style" if args.apply == "style" else "style and settings"
    return f"Update the {what} of a saved plot in an existing analysis"


def _details_update(db: Session, args: UpdateSavedPlotInput) -> list[str]:
    try:
        analysis, saved, found = _check_update(db, args)
    except ToolInputError:
        return []
    what = "the figure style only" if args.apply == "style" else "the figure style and the plot's settings"
    return [
        f"Analysis: '{analysis.title}' (ID {analysis.id})",
        f"Plot: '{saved.get('name')}' ({_TAB_NAMES.get(saved.get('tab'), saved.get('tab'))})",
        f"From: the assistant's plot '{found['entry']['name']}' (task revision {args.expected_revision})",
        f"Applies: {what}",
        "Unchanged: the other plots, the samples and this plot's sample visibility",
    ]


# ------------------------------------------------------------------ deletion


class PreviewDeletionInput(_Strict):
    analysis_id: int = Field(ge=1)


class DeleteAnalysisInput(_Strict):
    analysis_id: int = Field(ge=1)
    title: str = Field(
        min_length=1,
        max_length=255,
        description="The analysis's current title, exactly as list_analyses or get_analysis gives it: a guard against a wrong ID.",
    )


def impact(db: Session, analysis) -> dict:
    """What deleting ``analysis`` removes and what it touches; the assistant's view (others' tasks counted)."""
    from ..models import AnalysisCollection, AnalysisTag, Folder, Tag

    plots = (analysis.spec or {}).get("saved_plots") or []
    kinds = Counter(_TAB_NAMES.get(p.get("tab"), str(p.get("tab"))) for p in plots)
    folder = db.get(Folder, analysis.folder_id) if analysis.folder_id is not None else None
    tags = [
        name
        for (name,) in db.query(Tag.name)
        .join(AnalysisTag, AnalysisTag.tag_id == Tag.id)
        .filter(AnalysisTag.analysis_id == analysis.id)
        .order_by(Tag.name)
    ]
    collections = db.query(AnalysisCollection).filter(AnalysisCollection.analysis_id == analysis.id).count()
    linked = mcp_tasks.tasks_linked_to_analysis(analysis.id)
    own = [t for t in linked if t["own"]]
    return {
        "analysis_id": analysis.id,
        "title": analysis.title,
        "saved_plots": len(plots),
        "saved_plots_by_kind": dict(sorted(kinds.items())),
        "folder": folder.name if folder is not None else None,
        "tags": tags,
        "collections": collections,
        "tasks": [{"task_id": t["task_id"], "title": t["title"], "links": t["links"]} for t in own],
        "other_tasks": len(linked) - len(own),
        "held": any(t["held"] for t in linked),
        "removes": "the analysis, its saved plots, its tag and collection links and its cached plot images",
        "keeps": "every cell, source file, replicate group and other analysis",
    }


def _held_problem(facts: dict) -> str | None:
    if facts["held"]:
        return (
            "The scientist took an AI task over and is working in this analysis; it cannot be deleted while "
            "they work in it."
        )
    return None


def _preview_deletion(db: Session, args: PreviewDeletionInput) -> dict:
    facts = impact(db, _analysis(db, args.analysis_id))
    plural = "" if facts["saved_plots"] == 1 else "s"
    problem = _held_problem(facts)
    return {
        "summary": (
            f"Deleting analysis '{facts['title']}' would remove it and its {facts['saved_plots']} saved plot{plural}; "
            "no cell data is touched."
            + (f" It cannot be deleted now: {problem}" if problem else "")
        ),
        "can_delete": problem is None,
        **facts,
    }


def _check_delete(db: Session, args: DeleteAnalysisInput):
    analysis = _analysis(db, args.analysis_id)
    if args.title.strip() != (analysis.title or "").strip():
        raise ToolInputError(
            f"Analysis {analysis.id} is titled '{analysis.title}', not '{args.title.strip()}'; nothing was deleted. "
            "Check the ID and pass its current title."
        )
    problem = _held_problem(impact(db, analysis))
    if problem:
        raise ToolInputError(problem)
    return analysis


def _precheck_delete(db: Session, args: DeleteAnalysisInput) -> None:
    _check_delete(db, args)


def _delete_analysis(db: Session, args: DeleteAnalysisInput) -> dict:
    from ..routers import analyses as analyses_router

    from . import mcp_sources

    # A cancelled or late call deletes nothing (Spec 126.17's call deadline); then read the analysis afresh.
    mcp_sources.ensure_still_wanted(db)
    analysis = _check_delete(db, args)
    facts = impact(db, analysis)
    title, ident = analysis.title, analysis.id
    try:
        analyses_router.delete_analysis(ident, db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(_http_text(error)) from None
    unlinked = mcp_tasks.unlink_analysis(ident)
    log_ai(
        db,
        "ai_delete_analysis",
        f"An AI client deleted analysis '{title}'.",
        category="analysis",
        entity_type="analysis",
        entity_id=ident,
        title=title,
        plots=facts["saved_plots"],
        tasks_unlinked=unlinked or None,
    )
    plural = "" if facts["saved_plots"] == 1 else "s"
    return {
        "summary": f"Deleted analysis '{title}' and its {facts['saved_plots']} saved plot{plural}; no cell data was touched.",
        "deleted": True,
        "analysis_id": ident,
        "title": title,
        "saved_plots": facts["saved_plots"],
        "tasks_unlinked": unlinked,
    }


def _describe_delete(args: DeleteAnalysisInput) -> str:
    return f"Delete analysis '{args.title.strip()[:80]}'"


def _details_delete(db: Session, args: DeleteAnalysisInput) -> list[str]:
    from ..models import Analysis

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        return []
    facts = impact(db, analysis)
    by_kind = ", ".join(f"{count} {kind}" for kind, count in facts["saved_plots_by_kind"].items()) or "none"
    lines = [
        f"Analysis: '{facts['title']}' (ID {facts['analysis_id']})",
        f"Saved plots removed: {facts['saved_plots']} ({by_kind})",
        f"Folder: {facts['folder'] or 'not filed'}",
    ]
    if facts["tags"]:
        lines.append("Tags: " + ", ".join(facts["tags"]))
    if facts["collections"]:
        lines.append(f"Collections it is in: {facts['collections']}")
    linked = mcp_tasks.tasks_linked_to_analysis(analysis.id)
    if linked:
        lines.append(f"AI tasks that name it (they lose the link): {len(linked)}")
    lines.append("Kept: every cell, source file, replicate group and other analysis")
    lines.append("This cannot be undone.")
    return lines


def _client_lines_delete(db: Session, args: DeleteAnalysisInput) -> list[str]:
    """The consequences for the client's own question (Spec 126.19): no folder, tag or task names."""
    from ..models import Analysis

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        return []
    facts = impact(db, analysis)
    by_kind = ", ".join(f"{count} {kind}" for kind, count in facts["saved_plots_by_kind"].items()) or "none"
    lines = [
        f"Analysis {facts['analysis_id']}: '{facts['title']}'",
        f"Saved plots removed: {facts['saved_plots']} ({by_kind})",
    ]
    linked = mcp_tasks.tasks_linked_to_analysis(analysis.id)
    if linked:
        lines.append(f"AI tasks that lose their link to it: {len(linked)}")
    lines.append("Kept: every cell, source file, replicate group and other analysis")
    lines.append("This cannot be undone.")
    return lines


def _target_delete(db: Session, args: DeleteAnalysisInput) -> str:
    """The analysis as the scientist is asked about it: title, last change and content (Spec 126.19)."""
    from ..models import Analysis

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        return "missing"
    db.refresh(analysis)  # another request may have changed it while this call waited
    state = {
        "title": analysis.title,
        "modified_at": analysis.modified_at.isoformat() if analysis.modified_at else None,
        "spec": analysis.spec,
        "folder_id": analysis.folder_id,
    }
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode("utf-8")).hexdigest()


ANALYSIS_TOOLS: list[dict[str, Any]] = [
    {
        "name": "update_saved_plot",
        "category": "change",
        "describe": _describe_update,
        "idempotent": True,
        # It replaces the plot's saved style or settings, which has no undo (as rename_cell replaces a name).
        "destructive": True,
        "description": (
            "Apply one task plot to ONE saved plot of an existing analysis, instead of saving another analysis. "
            "apply 'style' copies only the figure style; 'style_and_settings' (default) also its calculation and "
            "display settings. The saved plot keeps its ID, name and sample visibility; the analysis's other plots, "
            "its samples and title are not changed. The task plot must be of the same kind as the saved plot "
            "(start_task_from_analysis gives one). Pass the task revision you checked. The write is refused and "
            "retried once if the analysis changed meanwhile."
        ),
        "input_model": UpdateSavedPlotInput,
        "handler": _update_saved_plot,
        "precheck": _precheck_update,
        "details": _details_update,
    },
    {
        "name": "preview_analysis_deletion",
        "category": "read",
        "description": (
            "What delete_analysis would remove for one analysis, without deleting anything: its title, saved plots by "
            "kind, folder, tags, and your AI tasks that name it (other clients' tasks are counted). Call it before "
            "delete_analysis and show the scientist what goes."
        ),
        "input_model": PreviewDeletionInput,
        "handler": _preview_deletion,
    },
    {
        "name": "delete_analysis",
        "category": "change",
        "describe": _describe_delete,
        "destructive": True,
        "always_ask": True,
        "description": (
            "Delete one analysis: its spec, saved plots, tag and collection links and cached plot images. Cell data, "
            "source files, replicate groups and other analyses are never touched. title must be the analysis's "
            "current title. The scientist is ALWAYS asked (even when changes are allowed), in this client's own "
            "question, which lists what goes; a client that cannot show the question cannot delete. Only "
            "'Allow once' deletes. Call preview_analysis_deletion first. If the analysis changes before they answer, nothing "
            "is deleted. Cannot be undone."
        ),
        "input_model": DeleteAnalysisInput,
        "handler": _delete_analysis,
        "precheck": _precheck_delete,
        "client_details": _client_lines_delete,
        "target_state": _target_delete,
        "details": _details_delete,
    },
]
