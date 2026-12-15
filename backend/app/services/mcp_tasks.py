"""AI assistant tasks and their action log (Spec 126.3).

A task is one assistant working session: a sample set, one or more plots (each a
family and its settings; Spec 126.8), a revision that grows on every accepted
change, a state and an action history.
Tasks live in the running backend and are saved to ``<data>/mcp/tasks.json`` so a restart keeps
them (nothing is stored in the library database). Each task remembers the client key that created
it; a client sees and changes only its own tasks, while the app sees all of them (Review 2 R2-F14).
Limits come from Spec 126 D7. The clock is injectable so expiry can
be tested without waiting.
"""

from __future__ import annotations

import contextvars
import copy
import json
import logging
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from .. import config
from . import mcp_cycles, mcp_families
from .mcp_cycles import CycleSettings, SampleRef, ToolInputError

logger = logging.getLogger(__name__)

MAX_TASKS = 20
MAX_ACTIONS = 200
IDLE_EXPIRY_SECONDS = 24 * 3600
SNAPSHOT_ACTIONS = 20
# Notes (the assistant's) and comments (the scientist's) share one limit per task (Spec 126.12).
MAX_NOTES = 50
MAX_NOTE_CHARS = 2000
# What-was-sent entries kept per task; older ones are dropped with a count.
MAX_SENT = 200
TASKS_FILE_VERSION = 1
HELD_MESSAGE = "The scientist has taken over this task."
COMMENT_LABEL = "Written by the scientist in CellXplorer."

_lock = threading.RLock()
_tasks: dict[str, "Task"] = {}
_clock: Callable[[], float] = time.time
# Tasks are written to ``<data root>/mcp/tasks.json`` only once the app has loaded them at startup
# (``load_from_disk``); tests that never load them never write the file.
_persist = False

# The AI client behind the current tool call; set by ``mcp_tools.call_tool``.
CURRENT_CLIENT: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_current_client", default=None
)
# The bridge session of the call being handled (Spec 126.11): named in the activity entries of
# the tools that change the library.
CURRENT_SESSION: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_current_session", default=None
)


# The client key behind the current tool call. None (the app, background work) sees every task.
CURRENT_CLIENT_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_current_client_id", default=None
)


def set_clock_for_tests(clock: Callable[[], float] | None) -> None:
    global _clock
    _clock = clock or time.time


def reset_for_tests() -> None:
    global _persist
    with _lock:
        _tasks.clear()
        _persist = False
    set_clock_for_tests(None)


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class TaskConflict(ToolInputError):
    """``expected_revision`` was stale; ``structured`` is the current snapshot."""


class TaskRefused(ToolInputError):
    """An app-side action the task's state does not allow; ``status`` is the HTTP answer."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


@dataclass
class TaskPlot:
    """One plot of a task: a family, its settings, and what an analysis kept (Spec 126.6/126.8)."""

    key: str
    family: str
    name: str
    settings: Any
    # Settings of an analysis's plot the MCP model cannot express, laid under the
    # plot's own settings in every spec built for it.
    kept: dict | None = None
    kept_names: list[str] = field(default_factory=list)
    # The plot's complete style (``mcp_style``) once the assistant has set one; None keeps the
    # style a new plot would get (the scientist's default preset, or the app default).
    style: dict | None = None


@dataclass
class Task:
    id: str
    title: str
    client_name: str | None
    samples: list[SampleRef]
    sample_names: list[str]
    plots: list[TaskPlot]
    created: float
    touched: float
    # Last action time: the app's ordering and "updated"; reading a task does not move it.
    changed: float = 0.0
    revision: int = 1
    busy: int = 0
    failed: bool = False
    finished: bool = False
    actions: list[dict] = field(default_factory=list)
    dropped: int = 0
    next_seq: int = 1
    next_plot: int = 2
    saved_analysis_id: int | None = None
    last_result_key: str | None = None
    source_analysis_id: int | None = None
    # The scientist has taken the task over (Spec 126.12): the assistant's work and change calls
    # are refused while this is set. ``held_copy_id`` is the analysis the scientist works in.
    held: bool = False
    held_copy_id: int | None = None
    # Assistant notes and scientist comments: {id, author, text, at}.
    notes: list[dict] = field(default_factory=list)
    next_note: int = 1
    # What was sent to the AI provider through the connector (``mcp_sent_record``): never values.
    sent: list[dict] = field(default_factory=list)
    sent_dropped: int = 0
    # The client key that created the task; None (older tasks) means no client owns it.
    client_id: str | None = None

    @property
    def settings(self):
        """The first Cycles plot's settings (the single-plot contract), else the first plot's."""
        plot = next((p for p in self.plots if p.family == "cycles"), self.plots[0])
        return plot.settings

    @property
    def kept(self) -> dict | None:
        return self.plots[0].kept

    @property
    def kept_names(self) -> list[str]:
        return [name for plot in self.plots for name in plot.kept_names]

    @property
    def state(self) -> str:
        if self.finished:
            return "finished"
        if self.held:
            return "held"
        if self.busy > 0:
            return "working"
        return "failed" if self.failed else "ready"


# ----------------------------------------------------------------- lifecycle


def _purge_locked() -> None:
    now = _clock()
    expired = [t.id for t in _tasks.values() if now - t.touched > IDLE_EXPIRY_SECONDS]
    for task_id in expired:
        del _tasks[task_id]
    if expired:
        _persist_locked()


def _owned(task: Task, client_id: str | None = None) -> bool:
    """A client sees only its own tasks; without a client (the app) every task is visible."""
    viewer = client_id if client_id is not None else CURRENT_CLIENT_ID.get()
    return viewer is None or task.client_id == viewer


def visible_to(task_id: str, client_id: str | None) -> bool:
    """False when a client asks about a task that is not its own; a missing task is left to the tool."""
    if client_id is None:
        return True
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        return task is None or _owned(task, client_id)


def _require_locked(task_id: str, touch: bool = True) -> Task:
    _purge_locked()
    task = _tasks.get(task_id)
    if task is not None and not _owned(task):
        task = None  # someone else's task looks exactly like a missing one
    if task is None:
        raise ToolInputError(
            f"Unknown task '{task_id}'. It may have expired after 24 hours without use; "
            "start a new task with start_task."
        )
    if touch:
        task.touched = _clock()
    return task


def _assistant_locked(task_id: str) -> Task:
    """The task for an assistant change: refused while the scientist holds it.

    ``mcp_tools`` refuses held tasks before and after the approval wait; this closes the last
    window, a take over that lands while the change itself runs (Spec 126.12 review).
    """
    task = _require_locked(task_id)
    if task.held:
        raise ToolInputError(HELD_MESSAGE)
    return task


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def describe_samples(resolved: list[dict]) -> str:
    groups = [item["name"] for item in resolved if item["kind"] == "group"]
    cells = [item["name"] for item in resolved if item["kind"] == "cell"]
    parts = []
    if len(groups) == 1:
        parts.append(f"group {groups[0]}")
    elif groups:
        parts.append(_plural(len(groups), "group"))
    if len(cells) == 1:
        parts.append(f"cell {cells[0]}")
    elif cells:
        parts.append(_plural(len(cells), "cell"))
    return "Selected " + " and ".join(parts) if parts else "Selected no samples"


def describe_settings_change(old: CycleSettings, new: CycleSettings) -> list[str]:
    changes: list[str] = []
    if (old.cycle_start, old.cycle_end) != (new.cycle_start, new.cycle_end):
        end = new.cycle_end if new.cycle_end is not None else "last"
        changes.append(f"Set cycles {new.cycle_start}–{end}")
    if old.quantity != new.quantity:
        changes.append(f"Set quantity {new.quantity}")
    if old.normalize_by_mass != new.normalize_by_mass:
        changes.append("Turned per-gram values " + ("on" if new.normalize_by_mass else "off"))
    if old.aggregate_replicates != new.aggregate_replicates:
        changes.append("Turned replicate mean " + ("on" if new.aggregate_replicates else "off"))
    if old.show_individual_cells != new.show_individual_cells:
        changes.append("Turned individual cells " + ("on" if new.show_individual_cells else "off"))
    if old.retention_reference != new.retention_reference:
        changes.append("Set the retention reference")
    if old.x_axis != new.x_axis:
        changes.append("Set the x axis to " + ("equivalent full cycles" if new.x_axis == "fec" else "cycle number"))
    if old.fec_convention != new.fec_convention:
        changes.append(f"Set the FEC convention to {new.fec_convention.replace('_', ' ')}")
    if (old.hide_diagnostic_cycles, old.reindex_diagnostic_cycles, old.diagnostic_tolerance) != (
        new.hide_diagnostic_cycles, new.reindex_diagnostic_cycles, new.diagnostic_tolerance
    ):
        changes.append("Changed how diagnostic cycles are hidden")
    if old.ce_overlay != new.ce_overlay:
        changes.append("Turned the coulombic efficiency overlay " + ("on" if new.ce_overlay else "off"))
    if (old.dispersion, old.min_n_for_band) != (new.dispersion, new.min_n_for_band):
        changes.append("Changed the replicate band")
    if old.exclude_check_cycles_every_n != new.exclude_check_cycles_every_n:
        changes.append("Changed which check cycles are skipped")
    if old.cycle_pairing != new.cycle_pairing:
        changes.append(f"Set cycle pairing to {new.cycle_pairing.replace('_', ' ')}")
    return changes


def _append_locked(task: Task, text: str, outcome: str = "ok") -> dict:
    action = {
        "seq": task.next_seq,
        "at": _iso(_clock()),
        "revision": task.revision,
        "text": text,
        "outcome": outcome,
    }
    task.next_seq += 1
    task.actions.append(action)
    overflow = len(task.actions) - MAX_ACTIONS
    if overflow > 0:
        del task.actions[:overflow]
        task.dropped += overflow
    task.touched = task.changed = _clock()
    _persist_locked()
    return action


def _conflict(task: "Task", expected_revision: int) -> TaskConflict:
    return TaskConflict(
        f"Task changed: expected revision {expected_revision} but it is {task.revision}. "
        f"The current task is in the structured result; retry with expected_revision "
        f"{task.revision}.",
        structured=_snapshot_locked(task),
    )


def _note_view(note: dict) -> dict:
    view = {"id": note["id"], "at": note["at"], "text": note["text"]}
    if note["author"] == "scientist":
        view["label"] = COMMENT_LABEL
    return view


def _snapshot_locked(task: Task, after_seq: int | None = None, with_notes: bool = False) -> dict:
    if after_seq is None:
        shown = task.actions[-SNAPSHOT_ACTIONS:]
    else:
        shown = [a for a in task.actions if a["seq"] > after_seq]
    return {
        "task_id": task.id,
        "title": task.title,
        "client_name": task.client_name,
        "state": task.state,
        "revision": task.revision,
        "samples": [
            {"kind": s.kind, "id": s.id, "name": name}
            for s, name in zip(task.samples, task.sample_names)
        ],
        # The first Cycles plot's settings (the single-plot contract); null without a Cycles plot.
        "settings": next((p.settings.model_dump() for p in task.plots if p.family == "cycles"), None),
        "plots": [
            {
                "plot_key": plot.key,
                "family": plot.family,
                "name": plot.name,
                "settings": plot.settings.model_dump(),
                "kept_from_analysis": list(plot.kept_names),
                "style_set": plot.style is not None,
            }
            for plot in task.plots
        ],
        "saved_analysis_id": task.saved_analysis_id,
        "source_analysis_id": task.source_analysis_id,
        "kept_from_analysis": list(task.kept_names),
        "created_at": _iso(task.created),
        "updated_at": _iso(task.changed),
        "n_actions": task.next_seq - 1,
        "earlier_actions_dropped": task.dropped,
        "actions": [dict(a) for a in shown],
        "held": task.held,
        "n_notes": sum(1 for n in task.notes if n["author"] == "assistant"),
        "n_comments": sum(1 for n in task.notes if n["author"] == "scientist"),
        **(
            {
                "notes": [_note_view(n) for n in task.notes if n["author"] == "assistant"],
                "comments": [_note_view(n) for n in task.notes if n["author"] == "scientist"],
            }
            if with_notes
            else {}
        ),
    }


# ---------------------------------------------------------------- public API


def _plot_prefix(task: Task, plot: TaskPlot) -> str:
    return f"{plot.name}: " if len(task.plots) > 1 else ""


def _validate_all(db: Session, task_plots: list[TaskPlot], samples: list[SampleRef]) -> list[dict]:
    """Validate every plot against ``samples``; the resolved samples of the last one."""
    resolved: list[dict] = []
    for plot in task_plots:
        _effective, problems, resolved = mcp_families.validate(db, plot.family, samples, plot.settings)
        if problems:
            prefix = f"{plot.name}: " if len(task_plots) > 1 else ""
            raise ToolInputError(prefix + " ".join(problems))
    return resolved


def create_task(
    db: Session,
    title: str,
    samples: list[SampleRef],
    settings: Any,
    client_name: str | None,
    *,
    family: str = "cycles",
    plot_name: str | None = None,
    kept: dict | None = None,
    kept_names: list[str] | None = None,
    source_analysis_id: int | None = None,
    extra_plots: list[tuple[str, str | None, Any]] | None = None,
) -> dict:
    """Create a task; ``extra_plots`` are further ``(family, name, settings)`` plots, already validated.

    The first plot is validated here; the caller of a batch (Spec 126.16) has validated the others and
    collected every problem before anything is created.
    """
    _effective, problems, resolved = mcp_families.validate(db, family, samples, settings)
    if problems:
        raise ToolInputError("Cannot start the task: " + " ".join(problems))
    with _lock:
        _purge_locked()
        if len(_tasks) >= MAX_TASKS:
            finished = sorted((t for t in _tasks.values() if t.finished), key=lambda t: t.touched)
            if not finished:
                raise ToolInputError(
                    f"The limit of {MAX_TASKS} tasks is reached. Finish one with finish_task "
                    "or wait for idle tasks to expire (24 hours)."
                )
            del _tasks[finished[0].id]
        now = _clock()
        task_title = title.strip() or "AI task"
        task = Task(
            id="t_" + secrets.token_urlsafe(12),
            title=task_title,
            client_name=client_name,
            samples=list(samples),
            sample_names=[item["name"] for item in resolved],
            plots=[
                TaskPlot(
                    key="p1",
                    family=family,
                    name=(plot_name or "").strip() or task_title,
                    settings=settings,
                    kept=kept,
                    kept_names=list(kept_names or []),
                )
            ],
            created=now,
            touched=now,
            changed=now,
            source_analysis_id=source_analysis_id,
            client_id=CURRENT_CLIENT_ID.get(),
        )
        _tasks[task.id] = task
        _append_locked(task, f"Started task '{task.title}'")
        if extra_plots:
            added = []
            for extra_family, extra_name, extra_settings in extra_plots:
                key = f"p{task.next_plot}"
                label = (extra_name or "").strip() or f"{mcp_families.FAMILY_LABEL[extra_family]} plot {task.next_plot}"
                task.next_plot += 1
                task.plots.append(TaskPlot(key=key, family=extra_family, name=label, settings=extra_settings))
                added.append(f"{mcp_families.FAMILY_LABEL[extra_family]} plot '{label}' ({key})")
            _append_locked(
                task,
                f"Started with {len(task.plots)} plots: "
                f"{mcp_families.FAMILY_LABEL[family]} plot '{task.plots[0].name}' (p1), " + ", ".join(added),
            )
        elif family != "cycles":
            _append_locked(task, f"Added a {mcp_families.FAMILY_LABEL[family]} plot")
        _append_locked(task, describe_samples(resolved))
        return _snapshot_locked(task)


def _plot_locked(task: Task, plot_key: str | None) -> TaskPlot:
    if plot_key is None:
        if len(task.plots) > 1:
            keys = ", ".join(f"{p.key} ({p.name})" for p in task.plots)
            raise ToolInputError(f"This task has several plots; name one with plot_key: {keys}.")
        return task.plots[0]
    for plot in task.plots:
        if plot.key == plot_key:
            return plot
    keys = ", ".join(p.key for p in task.plots)
    raise ToolInputError(f"This task has no plot '{plot_key}'. Its plots: {keys}.")


def update_task(
    db: Session,
    task_id: str,
    expected_revision: int,
    settings_patch: dict | None,
    samples: list[SampleRef] | None,
    plot_key: str | None = None,
) -> dict:
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        plot = _plot_locked(task, plot_key)
        old_settings = plot.settings
        target_key = plot.key
        new_samples = list(samples) if samples is not None else list(task.samples)
        new_settings = mcp_families.merge_settings(plot.family, old_settings, settings_patch)
        others = [p for p in task.plots if p.key != target_key]
        family = plot.family
        name = plot.name
    # Validation reads the library, so it runs outside the task lock.
    probe = [TaskPlot(p.key, p.family, p.name, p.settings) for p in others]
    probe.append(TaskPlot(target_key, family, name, new_settings))
    if samples is None:
        _effective, problems, resolved = mcp_families.validate(db, family, new_samples, new_settings)
        if problems:
            raise ToolInputError("Cannot apply the change: " + " ".join(problems))
    else:
        try:
            resolved = _validate_all(db, probe, new_samples)
        except ToolInputError as error:
            raise ToolInputError("Cannot apply the change: " + str(error)) from None
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if task.revision != expected_revision:
            raise _conflict(task, expected_revision)
        plot = _plot_locked(task, target_key)
        texts = []
        if samples is not None and new_samples != task.samples:
            texts.append(describe_samples(resolved))
        texts += mcp_families.describe_change(plot.family, old_settings, new_settings)
        task.samples = new_samples
        task.sample_names = [item["name"] for item in resolved]
        plot.settings = new_settings
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        body = "; ".join(texts) if texts else "Updated the task (no visible change)"
        _append_locked(task, _plot_prefix(task, plot) + body)
        return _snapshot_locked(task)


def add_plot(
    db: Session,
    task_id: str,
    expected_revision: int,
    family: str,
    name: str | None,
    settings: Any,
) -> dict:
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        if len(task.plots) >= mcp_families.MAX_PLOTS:
            raise ToolInputError(
                f"A task holds at most {mcp_families.MAX_PLOTS} plots; remove one with remove_task_plot first."
            )
        samples = list(task.samples)
        taken = {p.name.casefold() for p in task.plots}
        number = task.next_plot
    label = (name or "").strip() or f"{mcp_families.FAMILY_LABEL[family]} plot {number}"
    if label.casefold() in taken:
        raise ToolInputError(f"This task already has a plot named '{label}'; choose another name.")
    _effective, problems, _resolved = mcp_families.validate(db, family, samples, settings)
    if problems:
        raise ToolInputError("Cannot add the plot: " + " ".join(problems))
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if task.revision != expected_revision:
            raise _conflict(task, expected_revision)
        if task.samples != samples:
            raise _conflict(task, expected_revision)
        plot = TaskPlot(key=f"p{task.next_plot}", family=family, name=label, settings=settings)
        task.next_plot += 1
        task.plots.append(plot)
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, f"Added {mcp_families.FAMILY_LABEL[family]} plot '{plot.name}' ({plot.key})")
        return _snapshot_locked(task)


def add_plots(
    db: Session,
    task_id: str,
    expected_revision: int,
    plots: list[tuple[str, str | None, Any]],
) -> dict:
    """Add several ``(family, name, settings)`` plots in one revision; all or none (Spec 126.16).

    Every plot is checked first and every problem is listed, prefixed with the plot's position.
    """
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        if len(task.plots) + len(plots) > mcp_families.MAX_PLOTS:
            room = mcp_families.MAX_PLOTS - len(task.plots)
            raise ToolInputError(
                f"A task holds at most {mcp_families.MAX_PLOTS} plots and this one has {len(task.plots)}, "
                f"so {room} more fit; remove one with remove_task_plot first."
                if room > 0
                else f"A task holds at most {mcp_families.MAX_PLOTS} plots; remove one with remove_task_plot first."
            )
        samples = list(task.samples)
        taken = {p.name.casefold() for p in task.plots}
        number = task.next_plot
    problems: list[str] = []
    labels: list[str] = []
    for index, (family, name, settings) in enumerate(plots):
        label = (name or "").strip() or f"{mcp_families.FAMILY_LABEL[family]} plot {number + index}"
        where = f"Plot {index + 1} ('{label}')"
        if label.casefold() in taken:
            problems.append(f"{where}: the task already has a plot with this name; choose another name.")
        taken.add(label.casefold())
        labels.append(label)
        _effective, found, _resolved = mcp_families.validate(db, family, samples, settings)
        problems.extend(f"{where}: {problem}" for problem in found)
    if problems:
        raise ToolInputError("Cannot add the plots; nothing was added. " + " ".join(problems))
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if task.revision != expected_revision or task.samples != samples:
            raise _conflict(task, expected_revision)
        added = []
        for (family, _name, settings), label in zip(plots, labels):
            plot = TaskPlot(key=f"p{task.next_plot}", family=family, name=label, settings=settings)
            task.next_plot += 1
            task.plots.append(plot)
            added.append(f"{mcp_families.FAMILY_LABEL[family]} plot '{label}' ({plot.key})")
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, f"Added {len(added)} plots: " + ", ".join(added))
        return _snapshot_locked(task)


def remove_plot(task_id: str, expected_revision: int, plot_key: str) -> dict:
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        plot = _plot_locked(task, plot_key)
        if len(task.plots) == 1:
            raise ToolInputError("A task keeps at least one plot; start a new task instead.")
        task.plots.remove(plot)
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, f"Removed plot '{plot.name}' ({plot.key})")
        return _snapshot_locked(task)


def set_plot_style(
    task_id: str, expected_revision: int, plot_key: str | None, style: dict, text: str
) -> dict:
    """Store ``style`` as one plot's complete style; an accepted change like any other (Spec 126.10)."""
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        plot = _plot_locked(task, plot_key)
        plot.style = copy.deepcopy(style)
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, _plot_prefix(task, plot) + text)
        return _snapshot_locked(task)


def set_plots_style(
    task_id: str, expected_revision: int, styles: dict[str, dict], text: str
) -> dict:
    """Store a complete style on several plots in ONE revision (Spec 126.16)."""
    with _lock:
        task = _assistant_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        targets = [_plot_locked(task, key) for key in styles]
        for plot in targets:
            plot.style = copy.deepcopy(styles[plot.key])
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        names = ", ".join(f"'{plot.name}' ({plot.key})" for plot in targets)
        _append_locked(task, f"Styled {len(targets)} plots ({names}): {text}")
        return _snapshot_locked(task)


def get_task(task_id: str, after_seq: int | None = None, touch: bool = True) -> dict:
    """A snapshot with the notes and comments. The app reads with ``touch=False`` so viewing never keeps a task alive."""
    with _lock:
        return _snapshot_locked(_require_locked(task_id, touch), after_seq, with_notes=True)


def list_tasks() -> list[dict]:
    with _lock:
        _purge_locked()
        return [_snapshot_locked(t) for t in sorted(_tasks.values(), key=lambda t: t.created) if _owned(t)]


def summaries() -> list[dict]:
    """App-side rows: no values, no figures."""
    with _lock:
        _purge_locked()
        rows = []
        for task in sorted(_tasks.values(), key=lambda t: t.changed, reverse=True):
            last = task.actions[-1] if task.actions else None
            rows.append(
                {
                    "task_id": task.id,
                    "title": task.title,
                    "client_name": task.client_name,
                    "state": task.state,
                    "revision": task.revision,
                    "updated_at": _iso(task.changed),
                    "last_action": dict(last) if last else None,
                    "saved_analysis_id": task.saved_analysis_id,
                    "held": task.held,
                    "sent_count": len(task.sent) + task.sent_dropped,
                }
            )
        return rows


def working_count() -> int:
    with _lock:
        return sum(1 for t in _tasks.values() if t.state == "working")


def finish_task(task_id: str) -> dict:
    with _lock:
        task = _assistant_locked(task_id)
        if not task.finished:
            task.finished = True
            _append_locked(task, "Finished the task")
        return _snapshot_locked(task)


def current(task_id: str) -> tuple[list[SampleRef], CycleSettings, int, str]:
    """``(samples, settings, revision, title)`` of the first Cycles plot (the single-plot contract)."""
    with _lock:
        task = _require_locked(task_id)
        return list(task.samples), task.settings, task.revision, task.title


def current_plot(task_id: str, plot_key: str | None = None) -> dict[str, Any]:
    """One plot of a task for a calculation or figure: its family, settings and kept values."""
    with _lock:
        task = _require_locked(task_id)
        plot = _plot_locked(task, plot_key)
        return {
            "samples": list(task.samples),
            "plot_key": plot.key,
            "family": plot.family,
            "name": plot.name,
            "settings": plot.settings,
            "kept": plot.kept,
            "style": plot.style,
            "revision": task.revision,
            "title": task.title,
            "multi": len(task.plots) > 1,
        }


def all_plots(task_id: str) -> dict[str, Any]:
    """Every plot of a task, for saving or the app's Open a copy (reading never keeps a task alive)."""
    with _lock:
        task = _require_locked(task_id, touch=False)
        return {
            "samples": list(task.samples),
            "title": task.title,
            "revision": task.revision,
            "plots": [
                {
                    "plot_key": p.key,
                    "family": p.family,
                    "name": p.name,
                    "settings": p.settings,
                    "kept": p.kept,
                    "style": p.style,
                }
                for p in task.plots
            ],
        }


def kept_of(task_id: str, plot_key: str | None = None) -> dict | None:
    """The kept plot settings of a task started from an analysis, or None."""
    with _lock:
        task = _tasks.get(task_id)
        if task is None:
            return None
        if plot_key is None:
            return task.kept
        return next((p.kept for p in task.plots if p.key == plot_key), None)


def plot_count(task_id: str) -> int | None:
    """Number of plots, or None when the task is gone. Does not refresh idle time."""
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        return len(task.plots) if task else None


def revision_of(task_id: str) -> int | None:
    """The live revision, or None when the task is gone. Does not refresh idle time."""
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        return task.revision if task else None


def add_action(task_id: str, text: str, outcome: str = "ok") -> dict | None:
    with _lock:
        task = _tasks.get(task_id)
        return _append_locked(task, text, outcome) if task else None


def begin_work(task_id: str) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task:
            task.busy += 1
            _persist_locked()


def end_work(task_id: str, ok: bool) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task:
            task.busy = max(0, task.busy - 1)
            task.failed = not ok
            _persist_locked()


def set_last_result_key(task_id: str, revision: int, key: str | None) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task and task.revision == revision:
            task.last_result_key = key


def set_saved(task_id: str, analysis_id: int) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task:
            task.saved_analysis_id = analysis_id
            _persist_locked()


def tasks_linked_to_analysis(analysis_id: int) -> list[dict[str, Any]]:
    """Every live task that names ``analysis_id`` (Spec 126.18), whoever owns it.

    ``links`` says how: started from it, saved into it, or (``held``) the copy the scientist works in
    after taking the task over. ``own`` is true for the calling client's own tasks.
    """
    with _lock:
        _purge_locked()
        rows = []
        for task in _tasks.values():
            held = task.held and task.held_copy_id == analysis_id
            links = [
                name
                for name, value in (("started_from", task.source_analysis_id), ("saved_into", task.saved_analysis_id))
                if value == analysis_id
            ]
            if held:
                links.append("held_copy")
            if links:
                rows.append(
                    {"task_id": task.id, "title": task.title, "links": links, "held": held, "own": _owned(task)}
                )
        return rows


def unlink_analysis(analysis_id: int) -> int:
    """Forget a deleted analysis in every task that was started from or saved into it; the count of tasks."""
    with _lock:
        changed = 0
        for task in _tasks.values():
            touched = False
            if task.source_analysis_id == analysis_id:
                task.source_analysis_id, touched = None, True
            if task.saved_analysis_id == analysis_id:
                task.saved_analysis_id, touched = None, True
            changed += touched
        if changed:
            _persist_locked()
        return changed


def full_task(task_id: str) -> dict[str, Any] | None:
    """Raw fields for the app's Open a copy and the save path; None when gone."""
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        if task is None or not _owned(task):
            return None
        return {
            "samples": list(task.samples),
            "settings": task.settings,
            "revision": task.revision,
            "title": task.title,
            "client_name": task.client_name,
            "last_result_key": task.last_result_key,
            "held_copy_id": task.held_copy_id,
            "kept": task.kept,
            "plots": [
                {
                    "plot_key": p.key,
                    "family": p.family,
                    "name": p.name,
                    "settings": p.settings,
                    "kept": p.kept,
                    "style": p.style,
                }
                for p in task.plots
            ],
        }


# ------------------------------------------------- visibility (Spec 126.12)


def assistant_texts() -> list[str]:
    """Titles and plot names the assistant chose; they stay as written when real names are hidden (Spec 126.14)."""
    with _lock:
        _purge_locked()
        return [text for t in _tasks.values() for text in (t.title, *(p.name for p in t.plots))]


def is_held(task_id: str) -> bool:
    """True while the scientist has taken the task over; an unknown task is not held. Never touches the task."""
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        return bool(task and _owned(task) and task.held)


def _live_locked(task_id: str) -> Task:
    _purge_locked()
    task = _tasks.get(task_id)
    if task is not None and not _owned(task):
        task = None
    if task is None:
        raise ToolInputError(
            f"Unknown task '{task_id}'. It may have expired after 24 hours without use."
        )
    return task


def take_over(task_id: str, expected_revision: int, copy_analysis_id: int) -> dict:
    """Hold the task for the scientist, who works in ``copy_analysis_id`` (their copy of revision ``expected_revision``)."""
    with _lock:
        task = _live_locked(task_id)
        if task.finished:
            raise TaskRefused("This task is finished; open a copy instead of taking it over.")
        if task.held:
            raise TaskRefused("You have already taken over this task.")
        if task.revision != expected_revision:
            raise TaskRefused(
                "The assistant changed the task while the copy was made. Try again to copy the latest revision."
            )
        task.held = True
        task.held_copy_id = copy_analysis_id
        _append_locked(task, "The scientist took over this task")
        return _snapshot_locked(task, with_notes=True)


def release(task_id: str) -> dict:
    """Return a held task to the assistant unchanged."""
    with _lock:
        task = _live_locked(task_id)
        if not task.held:
            raise TaskRefused("This task has not been taken over.")
        task.held = False
        task.held_copy_id = None
        _append_locked(task, "The scientist released this task")
        return _snapshot_locked(task, with_notes=True)


def hold_info(task_id: str) -> dict[str, Any]:
    """What a hand back needs: the copy's analysis ID, the revision and each plot's key and family (no touch)."""
    with _lock:
        task = _live_locked(task_id)
        if not task.held or task.held_copy_id is None:
            raise TaskRefused("This task has not been taken over.")
        return {
            "copy_id": task.held_copy_id,
            "revision": task.revision,
            "samples": list(task.samples),
            "plots": [{"plot_key": p.key, "family": p.family, "name": p.name} for p in task.plots],
        }


def apply_hand_back(task_id: str, expected_revision: int, settings_by_plot: dict[str, Any]) -> dict:
    """Store the scientist's settings (validated by the caller) as a new revision and give the task back."""
    with _lock:
        task = _live_locked(task_id)
        if not task.held:
            raise TaskRefused("This task has not been taken over.")
        if task.revision != expected_revision:
            raise TaskRefused("The task changed while the settings were read. Try again.")
        for plot in task.plots:
            if plot.key in settings_by_plot:
                plot.settings = settings_by_plot[plot.key]
        task.held = False
        task.held_copy_id = None
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, "Scientist handed back their settings")
        return _snapshot_locked(task, with_notes=True)


def _add_note_locked(task: Task, author: str, text: str) -> dict:
    clean = (text or "").strip()
    if not clean:
        raise TaskRefused("The text must contain something.", 422)
    if len(clean) > MAX_NOTE_CHARS:
        raise TaskRefused(f"A note is at most {MAX_NOTE_CHARS:,} characters.", 422)
    if len(task.notes) >= MAX_NOTES:
        raise TaskRefused(f"A task keeps at most {MAX_NOTES} notes and comments.")
    note = {"id": task.next_note, "author": author, "text": clean, "at": _iso(_clock())}
    task.next_note += 1
    task.notes.append(note)
    # The text itself stays out of the action log.
    _append_locked(task, "Added a note" if author == "assistant" else "The scientist added a comment")
    return note


def add_note(task_id: str, text: str) -> dict:
    """The assistant's note (``add_task_note``)."""
    with _lock:
        task = _assistant_locked(task_id)
        try:
            note = _add_note_locked(task, "assistant", text)
        except TaskRefused as error:
            raise ToolInputError(str(error)) from None
        return {**_note_view(note), "n_notes": len(task.notes)}


def add_comment(task_id: str, text: str) -> dict:
    """The scientist's comment (app route)."""
    with _lock:
        task = _live_locked(task_id)
        return _note_view(_add_note_locked(task, "scientist", text))


def add_sent(task_id: str, entry: dict) -> None:
    """One what-was-sent entry (see ``mcp_sent_record``); the oldest are dropped past ``MAX_SENT``."""
    with _lock:
        task = _tasks.get(task_id)
        if task is None:
            return
        task.sent.append(entry)
        overflow = len(task.sent) - MAX_SENT
        if overflow > 0:
            del task.sent[:overflow]
            task.sent_dropped += overflow
        _persist_locked()


def sent_record(task_id: str) -> dict:
    """The task's what-was-sent record for the app; never touches the task."""
    with _lock:
        task = _live_locked(task_id)
        return {
            "task_id": task.id,
            "title": task.title,
            "client_name": task.client_name,
            "entries": [dict(e) for e in task.sent],
            "dropped": task.sent_dropped,
        }


# ------------------------------------------------------------- persistence


def tasks_file_path() -> Path:
    return Path(config.APP_DATA_DIR) / "mcp" / "tasks.json"


def _task_to_dict(task: Task) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "client_name": task.client_name,
        "samples": [s.model_dump(mode="json") for s in task.samples],
        "sample_names": list(task.sample_names),
        "plots": [
            {
                "key": p.key,
                "family": p.family,
                "name": p.name,
                "settings": p.settings.model_dump(mode="json"),
                "kept": p.kept,
                "kept_names": list(p.kept_names),
                "style": p.style,
            }
            for p in task.plots
        ],
        "created": task.created,
        "touched": task.touched,
        "changed": task.changed,
        "revision": task.revision,
        # Only whether it was working matters on the next start.
        "was_working": task.busy > 0,
        "failed": task.failed,
        "finished": task.finished,
        "actions": task.actions,
        "dropped": task.dropped,
        "next_seq": task.next_seq,
        "next_plot": task.next_plot,
        "saved_analysis_id": task.saved_analysis_id,
        "last_result_key": task.last_result_key,
        "source_analysis_id": task.source_analysis_id,
        "held": task.held,
        "held_copy_id": task.held_copy_id,
        "notes": task.notes,
        "next_note": task.next_note,
        "sent": task.sent,
        "sent_dropped": task.sent_dropped,
        "client_id": task.client_id,
    }


def _task_from_dict(data: dict) -> Task:
    plots = [
        TaskPlot(
            key=str(p["key"]),
            family=p["family"],
            name=str(p["name"]),
            settings=mcp_families.parse_settings(p["family"], p["settings"]),
            kept=p.get("kept"),
            kept_names=list(p.get("kept_names") or []),
            style=p.get("style"),
        )
        for p in data["plots"]
    ]
    if not plots:
        raise ValueError("a task has at least one plot")
    task = Task(
        id=str(data["id"]),
        title=str(data["title"]),
        client_name=data.get("client_name"),
        samples=[SampleRef.model_validate(s) for s in data["samples"]],
        sample_names=[str(n) for n in data["sample_names"]],
        plots=plots,
        created=float(data["created"]),
        touched=float(data["touched"]),
        changed=float(data.get("changed", data["touched"])),
        revision=int(data["revision"]),
        failed=bool(data.get("failed")),
        finished=bool(data.get("finished")),
        actions=list(data.get("actions") or []),
        dropped=int(data.get("dropped", 0)),
        next_seq=int(data["next_seq"]),
        next_plot=int(data.get("next_plot", len(plots) + 1)),
        saved_analysis_id=data.get("saved_analysis_id"),
        last_result_key=data.get("last_result_key"),
        source_analysis_id=data.get("source_analysis_id"),
        held=bool(data.get("held")),
        held_copy_id=data.get("held_copy_id"),
        notes=list(data.get("notes") or []),
        next_note=int(data.get("next_note", 1)),
        sent=list(data.get("sent") or []),
        sent_dropped=int(data.get("sent_dropped", 0)),
        client_id=data.get("client_id") if isinstance(data.get("client_id"), str) else None,
    )
    if task.held and task.held_copy_id is None:
        task.held = False
    if data.get("was_working"):
        task.failed = True
        # The restart must not extend the task's life: expiry still counts from its last real use.
        touched = task.touched
        _append_locked(task, "Interrupted by a restart", "failed")
        task.touched = touched
    return task


# Spec 138.4 M5: inside one tool call, writes collect into one at its end, or
# before it waits for the user, the client or the app (flush_writes).
_batch: "contextvars.ContextVar[dict | None]" = contextvars.ContextVar("mcp_tasks_batch", default=None)


class _Batched:
    def __enter__(self):
        state = _batch.get()
        if state is None:
            state = {"dirty": False, "depth": 0}
            self._token = _batch.set(state)
        else:
            self._token = None
        state["depth"] += 1
        return self

    def __exit__(self, *_exc):
        state = _batch.get()
        state["depth"] -= 1
        if state["depth"] == 0:
            try:
                flush_writes()
            finally:
                _batch.reset(self._token)
        return False


def batched_writes() -> _Batched:
    """Collect this context's task-file writes into one, written when the outermost batch ends."""
    return _Batched()


def flush_writes() -> None:
    """Write now what this context's batch has collected; called before any wait the user could watch."""
    state = _batch.get()
    if state is not None and state["dirty"]:
        state["dirty"] = False
        with _lock:
            _write_locked()


def _persist_locked() -> None:
    """Write every task atomically; a failure is logged and never reaches the caller."""
    if not _persist:
        return
    state = _batch.get()
    if state is not None:
        state["dirty"] = True
        return
    _write_locked()


def _write_locked() -> None:
    if not _persist:
        return
    path = tasks_file_path()
    temporary = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": TASKS_FILE_VERSION, "tasks": [_task_to_dict(t) for t in _tasks.values()]}
        temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(temporary, path)
    except Exception:
        logger.exception("The AI task file could not be written")
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _set_aside(path: Path) -> None:
    aside = path.with_name(f"tasks.corrupt-{int(time.time())}.json")
    try:
        os.replace(path, aside)
    except OSError:
        logger.exception("The unreadable AI task file could not be set aside")


def stop_persistence() -> None:
    """Stop writing the task file (shutdown); the file keeps the last saved state."""
    global _persist
    with _lock:
        _persist = False


def load_from_disk() -> int:
    """Load the saved tasks at startup, then keep them saved; returns how many tasks were loaded.

    A task that was working loads as failed ("Interrupted by a restart"); expiry applies as usual.
    An unreadable file is renamed aside and logged, never fatal.
    """
    global _persist
    path = tasks_file_path()
    loaded: list[Task] = []
    # Spec 138.4 M5: written only when loading changed what the file holds.
    changed = not path.is_file()
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") != TASKS_FILE_VERSION:
                raise ValueError("unsupported AI task file")
            rows = payload["tasks"]
            if not isinstance(rows, list):
                raise ValueError("tasks must be a list")
        except Exception:
            logger.warning("The AI task file is unreadable and was set aside", exc_info=True)
            _set_aside(path)
            rows = []
            changed = True
        for row in rows:
            try:
                with _lock:
                    loaded.append(_task_from_dict(row))
                changed = changed or bool(row.get("was_working"))
            except Exception:
                logger.warning("An AI task in the task file was skipped", exc_info=True)
                changed = True
    with _lock:
        loaded.sort(key=lambda t: t.created)
        changed = changed or len(loaded) > MAX_TASKS or bool(_tasks)
        for task in loaded[-MAX_TASKS:]:
            _tasks[task.id] = task
        _persist = True
        _purge_locked()  # writes when a task expired
        if changed:
            _persist_locked()
        return len(_tasks)


def open_tasks_using(cell_id: int, group_ids: set[int] | frozenset[int] = frozenset()) -> list[dict]:
    """Unfinished AI tasks (any client) whose samples include the cell or one of its groups (Spec 126.17).

    ``owned`` says whether the calling client made the task (the app, with no client, owns them all);
    ``samples`` are the task's samples, so the caller can tell whether the assistant may name it.
    """
    with _lock:
        _purge_locked()
        return [
            {
                "task_id": task.id,
                "title": task.title,
                "client_name": task.client_name,
                "owned": _owned(task),
                "samples": [{"kind": s.kind, "id": s.id} for s in task.samples],
            }
            for task in sorted(_tasks.values(), key=lambda t: t.created)
            if not task.finished
            and any((s.kind == "cell" and s.id == cell_id) or (s.kind == "group" and s.id in group_ids) for s in task.samples)
        ]
