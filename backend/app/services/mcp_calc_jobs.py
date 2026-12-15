"""Long task calculations as background jobs (Spec 126.13).

A task calculation over many cells whose source caches are cold can take minutes, longer than an
AI client waits for one call. When the estimate says a calculation will exceed ``LONG_ESTIMATE_SECONDS``
it runs as a background job (visible and cancellable in Activity Center → Processing); the call
waits for it with progress up to ``WAIT_SECONDS`` and then answers "still calculating". A later
identical call finds the same job (or, once it finished, the warm caches), so nothing is computed
twice. A short calculation runs inline, as before, but still reports progress and honours
cancellation.

The estimate is a heuristic, not a promise: the bytes of the sources whose cycle cache is missing,
at ``COLD_BYTES_PER_SECOND``. It only chooses between "wait inline" and "run as a job"; the result
is the same either way. Nothing here computes science: ``mcp_families.compute_family`` does.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy.orm import Session

from . import background_jobs, mcp_calls
from .mcp_cycles import ToolInputError

logger = logging.getLogger(__name__)

JOB_KIND = "mcp_calculation"
LONG_ESTIMATE_SECONDS = 60.0
WAIT_SECONDS = 150.0
# Reading and parsing one source file for the first time, an order-of-magnitude figure.
COLD_BYTES_PER_SECOND = 5 * 1024 * 1024
MAX_JOBS = 2
KEEP_FINISHED_SECONDS = 30.0
POLL_SECONDS = 0.5

STILL_CALCULATING = "calculating"
FAMILY_TITLES = {
    "cycles": "cycles",
    "steps": "steps",
    "dcir": "DCIR",
    "chargeability": "chargeability",
    "rate_capability": "rate capability",
    "time_capacity": "time/capacity",
    "time_capacity_exact": "time/capacity full detail",
}

_cond = threading.Condition()
_runs: "dict[str, Run]" = {}
_clock: Callable[[], float] = time.monotonic
# Tests replace these; production uses the estimate and the compute below.
_estimator: Callable[[Session, list], float] | None = None


class JobCancelled(Exception):
    """The job was cancelled from the Processing tab or by its call."""


@dataclass
class Run:
    key: str
    job_id: int
    token: str
    family: str
    state: str = "running"  # running | done | failed | cancelled
    result: dict | None = None
    error: str | None = None
    completed: float = 0.0
    total: float = 0.0
    label: str = ""
    finished_at: float | None = None
    waiters: int = 0  # calls waiting for this job; a cancelled call stops it only when it waits alone
    thread: threading.Thread | None = field(default=None, repr=False)


def reset_for_tests() -> None:
    global _estimator, _clock
    with _cond:
        _runs.clear()
        _cond.notify_all()
    _estimator = None
    _clock = time.monotonic


# ------------------------------------------------------------------ estimate


def estimate_seconds(db: Session, samples: list) -> float:
    """Seconds to read the sources of ``samples`` whose cycle cache is missing (0 when all are warm)."""
    if _estimator is not None:
        return float(_estimator(db, samples))
    # Imported here: the science stack stays out of the backend's startup.
    from ..routers import library
    from . import mcp_cycles

    resolved, _problems = mcp_cycles._resolve_samples(db, samples)
    seen: set[int] = set()
    cold_bytes = 0
    for item in resolved:
        for cell in item["cells"]:
            for source in library._ordered_cell_source_files(cell):
                if source.id in seen:
                    continue
                seen.add(source.id)
                if library.source_file_needs_cache(source):
                    cold_bytes += int(source.size or 0)
    return cold_bytes / COLD_BYTES_PER_SECOND


# ----------------------------------------------------------------------- run


def _key(family: str, spec: dict) -> str:
    canonical = json.dumps({"family": family, "spec": spec}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _progress_callback(run: Run, call: "mcp_calls.Call | None" = None) -> Callable[[int, int, str, str], None]:
    def report(completed: int, total: int, label: str, detail: str) -> None:
        if run.state != "running" or background_jobs.is_cancelled(job_id=run.job_id):
            raise JobCancelled()
        safe_total = max(1, int(total))
        safe_completed = max(0, min(int(completed), safe_total))
        background_jobs.update_job(
            run.job_id,
            completed=safe_completed,
            total=safe_total,
            description=f"{detail} ({safe_completed}/{safe_total})",
        )
        with _cond:
            run.completed, run.total, run.label = safe_completed, safe_total, str(detail)
            _cond.notify_all()

    return report


def _finish(run: Run, state: str, *, result: dict | None = None, error: str | None = None) -> None:
    with _cond:
        run.state, run.result, run.error = state, result, error
        run.finished_at = _clock()
        _cond.notify_all()
    status = {"done": "completed", "failed": "failed", "cancelled": "cancelled"}[state]
    values: dict[str, Any] = {"status": status}
    if state == "done":
        values.update(description="Calculation finished", completed=run.total or 1, total=run.total or 1)
    elif state == "failed":
        values.update(error=error, description="Calculation failed")
    background_jobs.update_job(run.job_id, **values)


def _body(run: Run, family: str, spec: dict) -> None:
    from ..db import SessionLocal
    from . import mcp_families

    db = SessionLocal()
    try:
        result = mcp_families.compute_family(db, family, spec, progress=_progress_callback(run))
        _finish(run, "done", result=result)
    except JobCancelled:
        _finish(run, "cancelled")
    except ToolInputError as error:
        _finish(run, "failed", error=str(error))
    except Exception:  # the model gets a fixed message; details stay in the log
        logger.exception("MCP background calculation failed")
        _finish(run, "failed", error="The calculation failed because of an internal error; the details are in the CellXplorer log.")
    finally:
        db.close()


def _purge_locked() -> None:
    cutoff = _clock() - KEEP_FINISHED_SECONDS
    for key in [k for k, r in _runs.items() if r.state != "running" and (r.finished_at or 0) < cutoff]:
        del _runs[key]


def _start(family: str, spec: dict, key: str) -> Run:
    token = f"mcp-calc-{key[:16]}"
    job_id = background_jobs.create_job(
        kind=JOB_KIND,
        title=f"AI calculation ({FAMILY_TITLES.get(family, family)})",
        description="Preparing data for an AI client",
        total=1,
        token=token,
    )
    run = Run(key=key, job_id=job_id, token=token, family=family)
    run.thread = threading.Thread(target=_body, args=(run, family, spec), name="mcp-calc-job", daemon=True)
    _runs[key] = run
    run.thread.start()
    return run


def cancel_for_call(run: Run) -> None:
    """The call that waits for ``run`` was cancelled: stop the job at its next step.

    Calls with the same spec share one job; while another call still waits for it, the job keeps
    running for that call and only the cancelled call stops waiting (Spec 126.13 review).
    """
    with _cond:
        alone = run.waiters <= 1
        _cond.notify_all()
    if alone:
        background_jobs.cancel_job_by_token(run.token)


def calculate(
    db: Session,
    family: str,
    spec: dict,
    samples: list,
    *,
    reserve: float = 0.0,
    still_calculating_label: str = "get_task_values",
    only_if_needed: bool = False,
) -> dict | None:
    """The family's result for ``spec``: inline when short, as a background job when long.

    ``reserve`` is the time the caller still needs after the calculation (a figure), so that the
    whole call stays inside the bridge's budget. With ``only_if_needed`` a short calculation is left
    to the caller's own path (returning ``None``) unless the client asked for progress. Raises ``mcp_calls.CallCancelled`` when the call
    was cancelled and ``StillCalculating`` when the job outlasted this call's wait.
    Spec 138.4 M5: the task file is written first, since this may wait.

    Warning: this closes ``db`` (``db.close()``) before a background job runs, which detaches every ORM
    instance loaded through it. Callers must not hold ORM instances across the call; keep ids or
    plain values and reload afterwards.
    """
    from . import mcp_tasks

    mcp_tasks.flush_writes()
    from . import mcp_families

    call = mcp_calls.current()
    if call is not None:
        call.check()
    long_run = estimate_seconds(db, samples) > LONG_ESTIMATE_SECONDS
    # A completed background run can outlive a source adoption. The recipe
    # alone is therefore insufficient to identify a reusable calculation.
    from . import analysis_refresh, analysis_engine

    def current(expected=None):
        try:
            return analysis_refresh.require_current(db, spec, expected)
        except analysis_engine.CanonicalCyclingUnavailable as exc:
            raise ToolInputError(str(exc)) from exc

    revision = current() if (spec.get("selection") or {}).get("entries") else None
    key = _key(family, spec) if revision is None else _key(family, spec) + revision
    with _cond:
        _purge_locked()
        existing = _runs.get(key)
    if not long_run and existing is None:
        if only_if_needed and not (call is not None and call.wants_progress):
            return None
        return _inline(db, family, spec, call)
    # Do not hold a pooled database connection while the job runs.
    db.close()
    with _cond:
        _purge_locked()
        run = _runs.get(key)
        if run is not None and run.state in ("failed", "cancelled") and run.finished_at is not None:
            # A finished failure is reported once to the call that waited; a new call starts afresh.
            if _clock() - run.finished_at > 1.0:
                del _runs[key]
                run = None
        if run is None:
            if sum(1 for r in _runs.values() if r.state == "running") >= MAX_JOBS:
                raise ToolInputError(
                    f"{MAX_JOBS} calculations are already running in CellXplorer; try again when one has "
                    "finished (see Activity Center → Processing)."
                )
            run = _start(family, spec, key)
        run.waiters += 1
    hook_id = call.add_hook(lambda: cancel_for_call(run)) if call is not None else None
    wait_limit = WAIT_SECONDS if call is None else min(WAIT_SECONDS, call.budget_left(reserve))
    deadline = _clock() + wait_limit
    last_sent = (-1.0, -1.0)
    try:
        with _cond:
            while run.state == "running":
                if call is not None and call.cancelled:
                    break
                if (run.completed, run.total) != last_sent and call is not None:
                    last_sent = (run.completed, run.total)
                    mcp_calls.progress(call, run.label or "Preparing data", run.completed, run.total)
                remaining = deadline - _clock()
                if remaining <= 0:
                    break
                _cond.wait(min(remaining, POLL_SECONDS))
    finally:
        if hook_id is not None and call is not None:
            call.remove_hook(hook_id)
        with _cond:
            run.waiters -= 1
    if call is not None and call.cancelled:
        raise mcp_calls.CallCancelled()
    if run.state == "done" and run.result is not None:
        if revision is not None:
            current(revision)
        return run.result
    if run.state == "cancelled":
        raise ToolInputError("The calculation was cancelled in CellXplorer (Activity Center → Processing).")
    if run.state == "failed":
        raise ToolInputError(run.error or "The calculation failed.")
    raise StillCalculating(run.job_id, still_calculating_label, run.completed, run.total)


def _inline(db: Session, family: str, spec: dict, call: "mcp_calls.Call | None") -> dict:
    from . import mcp_families

    if call is None:
        return mcp_families.compute_family(db, family, spec)

    def report(completed: int, total: int, label: str, detail: str) -> None:
        call.check()
        mcp_calls.progress(call, str(detail), completed, total)

    return mcp_families.compute_family(db, family, spec, progress=report)


def run_inline(db: Session, family: str, spec: dict) -> dict:
    """Compute in the calling thread with the call's progress and cancellation (no background job).

    For a step that follows a calculation which already warmed the caches (Spec 126 review 3).
    """
    call = mcp_calls.current()
    if call is not None:
        call.check()
    return _inline(db, family, spec, call)


class StillCalculating(ToolInputError):
    """The background job is still running; the call can be repeated."""

    def __init__(self, job_id: int, tool: str, completed: float, total: float):
        super().__init__(
            f"Still calculating (job {job_id}); call {tool} again later.",
            {"state": STILL_CALCULATING, "job_id": job_id, "progress": {"completed": completed, "total": total}},
        )
