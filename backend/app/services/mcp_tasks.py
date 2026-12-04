"""In-memory AI assistant tasks and their action log (Spec 126.3).

A task is one assistant working session: a sample set, Cycles settings, a
revision that grows on every accepted change, a state and an action history.
Tasks live in the running backend only (nothing is stored in the library
database). Limits come from Spec 126 D7. The clock is injectable so expiry can
be tested without waiting.
"""

from __future__ import annotations

import contextvars
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy.orm import Session

from . import mcp_cycles
from .mcp_cycles import CycleSettings, SampleRef, ToolInputError

MAX_TASKS = 20
MAX_ACTIONS = 200
IDLE_EXPIRY_SECONDS = 24 * 3600
SNAPSHOT_ACTIONS = 20

_lock = threading.RLock()
_tasks: dict[str, "Task"] = {}
_clock: Callable[[], float] = time.time

# The AI client behind the current tool call; set by ``mcp_tools.call_tool``.
CURRENT_CLIENT: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_current_client", default=None
)


def set_clock_for_tests(clock: Callable[[], float] | None) -> None:
    global _clock
    _clock = clock or time.time


def reset_for_tests() -> None:
    with _lock:
        _tasks.clear()
    set_clock_for_tests(None)


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class TaskConflict(ToolInputError):
    """``expected_revision`` was stale; ``structured`` is the current snapshot."""


@dataclass
class Task:
    id: str
    title: str
    client_name: str | None
    samples: list[SampleRef]
    sample_names: list[str]
    settings: CycleSettings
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
    saved_analysis_id: int | None = None
    last_result_key: str | None = None
    # Settings of an analysis's plot the MCP model cannot express (Spec 126.6),
    # laid under the task's own settings in every spec built for it.
    kept: dict | None = None
    kept_names: list[str] = field(default_factory=list)
    source_analysis_id: int | None = None

    @property
    def state(self) -> str:
        if self.finished:
            return "finished"
        if self.busy > 0:
            return "working"
        return "failed" if self.failed else "ready"


# ----------------------------------------------------------------- lifecycle


def _purge_locked() -> None:
    now = _clock()
    for task_id in [t.id for t in _tasks.values() if now - t.touched > IDLE_EXPIRY_SECONDS]:
        del _tasks[task_id]


def _require_locked(task_id: str, touch: bool = True) -> Task:
    _purge_locked()
    task = _tasks.get(task_id)
    if task is None:
        raise ToolInputError(
            f"Unknown task '{task_id}'. It may have expired after 24 hours without use; "
            "start a new task with start_task."
        )
    if touch:
        task.touched = _clock()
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
    return action


def _conflict(task: "Task", expected_revision: int) -> TaskConflict:
    return TaskConflict(
        f"Task changed: expected revision {expected_revision} but it is {task.revision}. "
        f"The current task is in the structured result; retry with expected_revision "
        f"{task.revision}.",
        structured=_snapshot_locked(task),
    )


def _snapshot_locked(task: Task, after_seq: int | None = None) -> dict:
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
        "settings": task.settings.model_dump(),
        "saved_analysis_id": task.saved_analysis_id,
        "source_analysis_id": task.source_analysis_id,
        "kept_from_analysis": list(task.kept_names),
        "created_at": _iso(task.created),
        "updated_at": _iso(task.changed),
        "n_actions": task.next_seq - 1,
        "earlier_actions_dropped": task.dropped,
        "actions": [dict(a) for a in shown],
    }


# ---------------------------------------------------------------- public API


def create_task(
    db: Session,
    title: str,
    samples: list[SampleRef],
    settings: CycleSettings,
    client_name: str | None,
    *,
    kept: dict | None = None,
    kept_names: list[str] | None = None,
    source_analysis_id: int | None = None,
) -> dict:
    _effective, problems, resolved = mcp_cycles.validate(db, samples, settings)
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
        task = Task(
            id="t_" + secrets.token_urlsafe(12),
            title=title.strip() or "AI task",
            client_name=client_name,
            samples=list(samples),
            sample_names=[item["name"] for item in resolved],
            settings=settings,
            created=now,
            touched=now,
            changed=now,
            kept=kept,
            kept_names=list(kept_names or []),
            source_analysis_id=source_analysis_id,
        )
        _tasks[task.id] = task
        _append_locked(task, f"Started task '{task.title}'")
        _append_locked(task, describe_samples(resolved))
        return _snapshot_locked(task)


def update_task(
    db: Session,
    task_id: str,
    expected_revision: int,
    settings_patch: dict | None,
    samples: list[SampleRef] | None,
) -> dict:
    with _lock:
        task = _require_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if expected_revision != task.revision:
            raise _conflict(task, expected_revision)
        old_settings = task.settings
        new_samples = list(samples) if samples is not None else list(task.samples)
        merged = {**old_settings.model_dump(), **(settings_patch or {})}
        try:
            new_settings = CycleSettings.model_validate(merged)
        except Exception as error:  # pydantic ValidationError: say what is wrong
            raise ToolInputError(f"Invalid settings. {error}") from error
    # Validation reads the library, so it runs outside the task lock.
    _effective, problems, resolved = mcp_cycles.validate(db, new_samples, new_settings)
    if problems:
        raise ToolInputError("Cannot apply the change: " + " ".join(problems))
    with _lock:
        task = _require_locked(task_id)
        if task.finished:
            raise ToolInputError("This task is finished; start a new task.")
        if task.revision != expected_revision:
            raise _conflict(task, expected_revision)
        texts = []
        if samples is not None and new_samples != task.samples:
            texts.append(describe_samples(resolved))
        texts += describe_settings_change(old_settings, new_settings)
        task.samples = new_samples
        task.sample_names = [item["name"] for item in resolved]
        task.settings = new_settings
        task.revision += 1
        task.failed = False
        task.last_result_key = None
        _append_locked(task, "; ".join(texts) if texts else "Updated the task (no visible change)")
        return _snapshot_locked(task)


def get_task(task_id: str, after_seq: int | None = None, touch: bool = True) -> dict:
    """A snapshot. The app reads with ``touch=False`` so viewing never keeps a task alive."""
    with _lock:
        return _snapshot_locked(_require_locked(task_id, touch), after_seq)


def list_tasks() -> list[dict]:
    with _lock:
        _purge_locked()
        return [_snapshot_locked(t) for t in sorted(_tasks.values(), key=lambda t: t.created)]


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
                }
            )
        return rows


def working_count() -> int:
    with _lock:
        return sum(1 for t in _tasks.values() if t.state == "working")


def finish_task(task_id: str) -> dict:
    with _lock:
        task = _require_locked(task_id)
        if not task.finished:
            task.finished = True
            _append_locked(task, "Finished the task")
        return _snapshot_locked(task)


def current(task_id: str) -> tuple[list[SampleRef], CycleSettings, int, str]:
    """``(samples, settings, revision, title)`` for a calculation or figure."""
    with _lock:
        task = _require_locked(task_id)
        return list(task.samples), task.settings, task.revision, task.title


def kept_of(task_id: str) -> dict | None:
    """The kept plot settings of a task started from an analysis, or None."""
    with _lock:
        task = _tasks.get(task_id)
        return task.kept if task else None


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


def end_work(task_id: str, ok: bool) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task:
            task.busy = max(0, task.busy - 1)
            task.failed = not ok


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


def full_task(task_id: str) -> dict[str, Any] | None:
    """Raw fields for the app's Open a copy and the save path; None when gone."""
    with _lock:
        _purge_locked()
        task = _tasks.get(task_id)
        if task is None:
            return None
        return {
            "samples": list(task.samples),
            "settings": task.settings,
            "revision": task.revision,
            "title": task.title,
            "client_name": task.client_name,
            "last_result_key": task.last_result_key,
            "kept": task.kept,
        }
