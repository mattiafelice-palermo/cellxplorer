"""Figure render queue between the backend and the open app (Spec 126.3, D5).

Python cannot run the Plotly figure builders, so ``render_figure`` queues a
request that the running CellXplorer window serves with a long poll: it claims
the oldest request, draws it with the production saved-plot export path and
uploads the bytes. The backend only queues, hands out and stores; it never
draws. Rendered files live under ``<data root>/mcp/renders/`` within Spec 126
D7's limits and are removed on startup.
"""

from __future__ import annotations

import asyncio
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import config
from . import mcp_access, mcp_calls, mcp_tasks
from .mcp_cycles import ToolInputError

WAIT_FOR_WINDOW_SECONDS = 20.0
CLAIM_TIMEOUT_SECONDS = 60.0
# A window that polled this recently is serving; its queue may be busy with an
# earlier figure, so a queued request waits up to one more draw before giving up.
WINDOW_SEEN_SECONDS = 35.0
# A window that claims a request fetches its Cycles result at once. A claim
# nobody follows up (a reloaded window whose poll a proxy kept open) goes back
# to the queue after this long; waiting polls re-check this often.
ACK_SECONDS = 5.0
RECHECK_SECONDS = 1.0
MAX_QUEUED = 4
MAX_FILES = 50
MAX_TOTAL_BYTES = 200 * 1024 * 1024
MAX_UPLOAD_BYTES = 150 * 1024 * 1024
MAX_SIDE_PX = 4000

NO_WINDOW_MESSAGE = (
    "Open CellXplorer to draw figures. The values are available with get_task_values."
)
BUSY_MESSAGE = "CellXplorer is busy drawing other figures; try again shortly."
CANCELLED_MESSAGE = "The figure request was cancelled by the client."

FORMATS = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf", "html": "text/html"}

_monotonic: Callable[[], float] = time.monotonic
_cond = threading.Condition()
_requests: dict[str, "RenderRequest"] = {}
_waiters: list[tuple[asyncio.AbstractEventLoop, "asyncio.Future[None]"]] = []
_last_poll: float | None = None

TERMINAL = {"done", "failed", "withdrawn"}


class RenderUploadRejected(Exception):
    """An upload that cannot be accepted; ``status`` is the HTTP status to answer."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class RenderRequest:
    id: str
    task_id: str
    revision: int
    spec: dict
    plot: dict
    result_key: str | None
    format: str
    width: int
    height: int | None
    created: float
    # The analysis family of the plot (Spec 126.8); the app draws it with that family's builders.
    family: str = "cycles"
    # "task" draws a task's plot; "saved_plot" redraws an existing analysis's plot (Spec 126.10),
    # identified by IDs and drawn with the app's own saved-plot export path. "portable_report"
    # (Spec 126.11) asks the window to build an analysis's portable HTML report and upload it.
    kind: str = "task"
    analysis_id: int | None = None
    plot_id: str | None = None
    state: str = "queued"
    claimed_at: float | None = None
    acknowledged: bool = False
    message: str | None = None
    full_path: Path | None = None
    model_path: Path | None = None
    nbytes: int = 0
    pixel_width: int | None = None
    pixel_height: int | None = None
    extra: dict = field(default_factory=dict)
    # The client cancelled the call that asked for it (Spec 126.13).
    cancelled: bool = False
    # What the call that asked for it was allowed to see (Spec 126.14): with real names hidden, the
    # window draws from labels, so the figure that goes back to the client carries none.
    access: Any = None
    # Points the drawn figure leaves outside an axis range, as the window counted them (Spec 126.18).
    outside_range: list[dict] | None = None

    def app_payload(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "analysis_id": self.analysis_id,
            "plot_id": self.plot_id,
            "task_id": self.task_id,
            "revision": self.revision,
            "spec": self.spec,
            "plot": self.plot,
            "family": self.family,
            "result_key": self.result_key,
            "format": self.format,
            "width": self.width,
            "height": self.height,
        }


def render_dir() -> Path:
    return Path(config.APP_DATA_DIR) / "mcp" / "renders"


def set_monotonic_for_tests(clock: Callable[[], float] | None) -> None:
    global _monotonic
    _monotonic = clock or time.monotonic


def reset_for_tests() -> None:
    global _last_poll
    with _cond:
        _requests.clear()
        _waiters.clear()
        _last_poll = None
    set_monotonic_for_tests(None)


# ------------------------------------------------------------------ wake-ups


def _release(future: "asyncio.Future[None]") -> None:
    if not future.done():
        future.set_result(None)


def _wake_waiters_locked() -> None:
    for loop, future in list(_waiters):
        try:
            loop.call_soon_threadsafe(_release, future)
        except RuntimeError:  # that loop has closed
            pass


# --------------------------------------------------------------------- queue


def _active_locked() -> list[RenderRequest]:
    return [r for r in _requests.values() if r.state in ("queued", "claimed")]


def _sweep_locked() -> None:
    now = _monotonic()
    for request in list(_requests.values()):
        if (
            request.state == "claimed"
            and not request.acknowledged
            and now - (request.claimed_at or now) >= ACK_SECONDS
        ):
            request.state = "queued"
            request.claimed_at = None
            continue
        if request.state == "claimed" and now - (request.claimed_at or now) >= CLAIM_TIMEOUT_SECONDS:
            request.state = "failed"
            request.message = (
                f"CellXplorer did not return the figure within {CLAIM_TIMEOUT_SECONDS:g} s."
            )
    # Finished entries are only bookkeeping; keep the newest few for late uploads.
    done = [r for r in _requests.values() if r.state in TERMINAL]
    for stale in sorted(done, key=lambda r: r.created)[:-20]:
        del _requests[stale.id]


def submit(
    *,
    task_id: str,
    revision: int,
    spec: dict,
    plot: dict,
    result_key: str | None,
    fmt: str,
    width: int,
    height: int | None,
    family: str = "cycles",
    kind: str = "task",
    analysis_id: int | None = None,
    plot_id: str | None = None,
) -> RenderRequest:
    if width > MAX_SIDE_PX or (height is not None and height > MAX_SIDE_PX):
        raise ToolInputError(f"A figure is at most {MAX_SIDE_PX} x {MAX_SIDE_PX} px.")
    with _cond:
        _sweep_locked()
        active = _active_locked()
        if kind == "saved_plot":
            if any(r.kind == "saved_plot" and (r.analysis_id, r.plot_id) == (analysis_id, plot_id) for r in active):
                raise ToolInputError(
                    "This saved plot already has a figure being drawn; wait for it to finish."
                )
        elif kind == "portable_report":
            if any(r.kind == "portable_report" and r.analysis_id == analysis_id for r in active):
                raise ToolInputError(
                    "A report of this analysis is already being built; wait for it to finish."
                )
        elif any(r.kind == "task" and r.task_id == task_id for r in active):
            raise ToolInputError(
                "This task already has a figure being drawn; wait for it to finish (one figure "
                "request at a time per task)."
            )
        if len(active) >= MAX_QUEUED:
            raise ToolInputError(
                f"{MAX_QUEUED} figures are already waiting to be drawn (the queue limit); try again shortly."
            )
        request = RenderRequest(
            id="r_" + secrets.token_urlsafe(12),
            task_id=task_id,
            revision=revision,
            spec=spec,
            plot=plot,
            family=family,
            kind=kind,
            analysis_id=analysis_id,
            plot_id=plot_id,
            result_key=result_key,
            format=fmt,
            width=width,
            height=height,
            created=_monotonic(),
            access=mcp_access.current(),
        )
        _requests[request.id] = request
        _cond.notify_all()
        _wake_waiters_locked()
        return request


def get(request_id: str) -> RenderRequest | None:
    with _cond:
        _sweep_locked()
        return _requests.get(request_id)


def _try_claim_locked() -> RenderRequest | None:
    _sweep_locked()
    queued = sorted((r for r in _requests.values() if r.state == "queued"), key=lambda r: r.created)
    if not queued:
        return None
    request = queued[0]
    request.state = "claimed"
    request.claimed_at = _monotonic()
    _cond.notify_all()
    # Other waiting polls re-time their wait to this claim's return (Spec 138.4 M7).
    _wake_waiters_locked()
    return request


def _recheck_in_locked() -> float | None:
    """Seconds until the next unacknowledged claim returns to the queue; None when none can."""
    now = _monotonic()
    times = [
        (request.claimed_at or now) + ACK_SECONDS - now
        for request in _requests.values()
        if request.state == "claimed" and not request.acknowledged
    ]
    return max(0.0, min(times)) if times else None


def try_claim() -> RenderRequest | None:
    with _cond:
        return _try_claim_locked()


def acknowledge(request_id: str) -> bool:
    """The claiming window is working on the request (it fetched the result or uploaded)."""
    with _cond:
        request = _requests.get(request_id)
        if request is None or request.state != "claimed":
            return False
        request.acknowledged = True
        return True


def release_claim(request_id: str) -> bool:
    """Put back a request whose claiming window went away before receiving it."""
    with _cond:
        request = _requests.get(request_id)
        if request is None or request.state != "claimed":
            return False
        request.state = "queued"
        request.claimed_at = None
        request.acknowledged = False
        _cond.notify_all()
        _wake_waiters_locked()
        return True


def _window_seen_locked(now: float) -> bool:
    """A window polled recently or is drawing a figure now."""
    if any(r.state == "claimed" for r in _requests.values()):
        return True
    return _last_poll is not None and now - _last_poll <= WINDOW_SEEN_SECONDS


async def claim_next(wait_seconds: float) -> RenderRequest | None:
    """Claim the oldest queued request, waiting up to ``wait_seconds`` without a thread.

    The waiter is a future on the running loop, completed from whichever thread
    submits a request, so a pending long poll costs no threadpool thread.
    """
    global _last_poll
    loop = asyncio.get_running_loop()
    end = loop.time() + max(0.0, wait_seconds)
    while True:
        future: asyncio.Future[None] = loop.create_future()
        with _cond:
            _last_poll = _monotonic()
            # Register before looking, so a request submitted in between wakes us.
            _waiters.append((loop, future))
            request = _try_claim_locked()
            recheck = _recheck_in_locked()
        try:
            if request is not None:
                return request
            remaining = end - loop.time()
            if remaining <= 0:
                return None
            try:
                # Wake when an unacknowledged claim goes back to the queue (at most every
                # RECHECK_SECONDS); with no such claim, only a submit or a claim wakes us
                # (Spec 138.4 M7: no wake-up every second on an idle queue).
                timeout = remaining if recheck is None else min(remaining, max(recheck, 0.01), RECHECK_SECONDS)
                await asyncio.wait_for(future, timeout)
            except asyncio.TimeoutError:
                if loop.time() < end:
                    continue
                with _cond:
                    _last_poll = _monotonic()
                    return _try_claim_locked()
        finally:
            with _cond:
                try:
                    _waiters.remove((loop, future))
                except ValueError:
                    pass


# ------------------------------------------------------------------- waiting


def _status_locked(request: RenderRequest) -> tuple[str, str]:
    if request.state == "queued":
        position = 1 + sum(
            1 for other in _requests.values() if other.state == "queued" and other.created < request.created
        )
        return "queued", f"Waiting for the CellXplorer window to draw the figure (queue position {position})."
    return "claimed", "CellXplorer is drawing the figure."


def withdraw_for_cancel(request_id: str) -> bool:
    """The call that asked for a figure was cancelled: it must not be drawn or kept (Spec 126.13)."""
    with _cond:
        request = _requests.get(request_id)
        if request is None or request.state not in ("queued", "claimed"):
            return False
        request.state = "withdrawn"
        request.cancelled = True
        request.message = CANCELLED_MESSAGE
        _cond.notify_all()
        _wake_waiters_locked()
        return True


def wait(request: RenderRequest) -> RenderRequest:
    """Block until the request is finished, failed or withdrawn (tool thread).

    A cancelled call (``mcp_calls``) withdraws its request at once; progress events say where it is.
    """
    from . import mcp_tasks

    mcp_tasks.flush_writes()  # Spec 138.4 M5: current before the app draws
    call = mcp_calls.current()
    hook_id = call.add_hook(lambda: withdraw_for_cancel(request.id)) if call is not None else None
    last_status: tuple[str, str] | None = None
    try:
        with _cond:
            while request.state not in TERMINAL:
                now = _monotonic()
                if call is not None:
                    status = _status_locked(request)
                    if status != last_status:
                        last_status = status
                        mcp_calls.progress(call, status[1])
                if request.state == "queued":
                    limit = request.created + WAIT_FOR_WINDOW_SECONDS
                    if now >= limit and _window_seen_locked(now):
                        # A window is serving but busy with an earlier figure.
                        limit = request.created + WAIT_FOR_WINDOW_SECONDS + CLAIM_TIMEOUT_SECONDS
                else:
                    limit = (request.claimed_at or now) + CLAIM_TIMEOUT_SECONDS
                if now >= limit:
                    if request.state == "queued":
                        request.state = "withdrawn"
                        request.message = BUSY_MESSAGE if _window_seen_locked(now) else NO_WINDOW_MESSAGE
                    else:
                        request.state = "failed"
                        request.message = (
                            f"CellXplorer did not return the figure within {CLAIM_TIMEOUT_SECONDS:g} s."
                        )
                    break
                _cond.wait(min(limit - now, 0.5))
            return request
    finally:
        if hook_id is not None and call is not None:
            call.remove_hook(hook_id)


def cancel_all(reason: str) -> None:
    with _cond:
        for request in _active_locked():
            request.state = "failed"
            request.message = reason
        _cond.notify_all()


# ------------------------------------------------------------------- uploads


def _extension(content_type: str) -> str | None:
    base = content_type.split(";")[0].strip().lower()
    for extension, mime in FORMATS.items():
        if mime == base:
            return extension
    return None


def _check_current_locked(request: RenderRequest) -> None:
    if request.state != "claimed":
        raise RenderUploadRejected(409, "This figure request is no longer waiting for an image.")
    if request.kind == "task" and mcp_tasks.revision_of(request.task_id) != request.revision:
        request.state = "failed"
        request.message = "The task changed while the figure was being drawn; ask for it again."
        _cond.notify_all()
        raise RenderUploadRejected(409, request.message)


def store_image(
    request_id: str,
    *,
    variant: str,
    data: bytes,
    content_type: str,
    width: int | None,
    height: int | None,
) -> None:
    if len(data) > MAX_UPLOAD_BYTES:
        raise RenderUploadRejected(413, "The image is larger than 150 MB.")
    if not data:
        raise RenderUploadRejected(422, "The image is empty.")
    extension = _extension(content_type)
    if extension is None:
        raise RenderUploadRejected(415, f"Unsupported image type '{content_type}'.")
    with _cond:
        request = _requests.get(request_id)
        if request is None:
            raise RenderUploadRejected(404, "No such figure request.")
        _check_current_locked(request)
        if extension != request.format:
            raise RenderUploadRejected(
                422, f"The request asked for {request.format}, but {extension} was uploaded."
            )
    directory = render_dir()
    directory.mkdir(parents=True, exist_ok=True)
    if variant == "model":
        if extension != "png":
            raise RenderUploadRejected(422, "Only PNG figures have a reduced model copy.")
        path = directory / f"{request_id}.model.png"
    else:
        path = directory / f"{request_id}.{extension}"
    temp = path.with_name(path.name + ".part")
    temp.write_bytes(data)
    temp.replace(path)
    with _cond:
        request = _requests.get(request_id)
        # The task may have changed while the bytes were written.
        if request is None:
            path.unlink(missing_ok=True)
            raise RenderUploadRejected(404, "No such figure request.")
        try:
            _check_current_locked(request)
        except RenderUploadRejected:
            path.unlink(missing_ok=True)
            raise
        if variant == "model":
            request.model_path = path
            return
        request.full_path = path
        request.nbytes = len(data)
        request.pixel_width = width
        request.pixel_height = height
        request.state = "done"
        _cond.notify_all()
    enforce_file_limits(keep={request_id})


def set_outside_range(request_id: str, outside: list[dict]) -> bool:
    """Record what the window counted outside the figure's axis ranges; only while it is drawing."""
    with _cond:
        request = _requests.get(request_id)
        if request is None or request.state != "claimed":
            return False
        request.outside_range = [dict(entry) for entry in outside]
        return True


def fail(request_id: str, message: str) -> bool:
    with _cond:
        request = _requests.get(request_id)
        if request is None or request.state not in ("queued", "claimed"):
            return False
        request.state = "failed"
        request.message = (message or "CellXplorer could not draw the figure.")[:500]
        _cond.notify_all()
        return True


# ------------------------------------------------------------------- storage


def enforce_file_limits(keep: set[str] | None = None) -> None:
    """Remove the oldest rendered files beyond 50 files or 200 MB in total."""
    directory = render_dir()
    if not directory.is_dir():
        return
    keep = keep or set()
    entries = []
    for path in directory.iterdir():
        try:
            stat = path.stat()
        except OSError:
            continue
        if path.is_file():
            entries.append((stat.st_mtime, path, stat.st_size))
    entries.sort(key=lambda item: item[0])
    total = sum(size for _m, _p, size in entries)
    count = len(entries)
    for _mtime, path, size in entries:
        if count <= MAX_FILES and total <= MAX_TOTAL_BYTES:
            break
        if any(path.name.startswith(f"{request_id}.") for request_id in keep):
            continue
        try:
            path.unlink()
        except OSError:
            continue
        count -= 1
        total -= size


def cleanup_on_startup() -> None:
    directory = render_dir()
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def find_task_figure(task_id: str, revision: int, fmt: str) -> RenderRequest | None:
    """The newest drawn figure of a task's revision, for ``resources/read`` (Spec 126.13)."""
    with _cond:
        found = [
            r
            for r in _requests.values()
            if r.kind == "task"
            and r.task_id == task_id
            and r.revision == revision
            and r.format == fmt
            and r.state == "done"
            and r.full_path is not None
        ]
        return max(found, key=lambda r: r.created) if found else None


def read_files(request: RenderRequest) -> dict[str, Any]:
    """The stored bytes: ``{"full": bytes | None, "model": bytes | None}``."""
    def read(path: Path | None) -> bytes | None:
        try:
            return path.read_bytes() if path else None
        except OSError:
            return None

    return {"full": read(request.full_path), "model": read(request.model_path)}
