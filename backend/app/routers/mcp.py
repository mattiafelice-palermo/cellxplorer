"""AI connection settings (app) and tool endpoints (bridge) — Spec 126.1."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..db import get_db
from ..responses import fast_json
from ..services import (
    mcp_approvals,
    mcp_calls,
    mcp_changes,
    mcp_connector,
    mcp_families,
    mcp_prompts,
    mcp_render_queue,
    mcp_resources,
    mcp_sent_record,
    mcp_sessions,
    mcp_task_tools,
    mcp_tasks,
    mcp_tools,
)
from ..services.activity_log import record_activity
from ..services.mcp_cycles import ToolInputError

router = APIRouter(prefix="/api/mcp", tags=["mcp"])

_DECISION_WORDS = {
    "once": "allowed once",
    "category": "allowed for the session (category)",
    "all": "allowed for the session (everything)",
    "deny": "declined",
}


class McpPoliciesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work: Literal["allow", "ask"] | None = None
    create: Literal["allow", "ask", "off"] | None = None
    change: Literal["allow", "ask", "off"] | None = None


class McpSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    policies: McpPoliciesUpdate | None = None
    approve_in_client: bool | None = None


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["once", "category", "all", "deny"]


class ToolCallRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)
    client_name: str | None = Field(default=None, max_length=200)
    # One bridge process (Spec 126.5); absent for older bridges.
    session_id: str | None = Field(default=None, max_length=200)
    # Spec 126.13: the bridge's ID for this call (events, cancellation), whether the client can show
    # approvals itself (MCP elicitation) and whether it sent a progress token.
    call_id: str | None = Field(default=None, max_length=100)
    elicitation_form: bool | None = None
    progress: bool = False


def _settings_payload(db: Session) -> dict:
    return {**mcp_connector.connector_state(db), "bridge": mcp_connector.bridge_command()}


def require_connector(request: Request, db: Session = Depends(get_db)) -> None:
    if not mcp_connector.is_enabled(db):
        raise HTTPException(403, mcp_connector.OFF_MESSAGE)
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not mcp_connector.verify_token(db, presented.strip()):
        raise HTTPException(401, "Missing or invalid CellXplorer connector token.")


@router.get("/settings")
def get_mcp_settings(db: Session = Depends(get_db)):
    return _settings_payload(db)


@router.put("/settings")
def put_mcp_settings(req: McpSettingsUpdate, db: Session = Depends(get_db)):
    policies = req.policies.model_dump(exclude_none=True) if req.policies else None
    state = mcp_connector.set_connector(
        db, enabled=req.enabled, policies=policies, approve_in_client_too=req.approve_in_client
    )
    if not state["enabled"]:
        mcp_render_queue.cancel_all(mcp_connector.OFF_MESSAGE)
    return _settings_payload(db)


@router.get("/tools", dependencies=[Depends(require_connector)])
def list_mcp_tools():
    mcp_connector.record_contact(None)
    return {"tools": mcp_tools.list_tools()}


@router.post("/tools/call", dependencies=[Depends(require_connector)])
def call_mcp_tool(req: ToolCallRequest, db: Session = Depends(get_db)):
    mcp_connector.record_contact(req.client_name)
    return mcp_tools.call_tool(
        db,
        req.name,
        req.arguments,
        req.client_name,
        req.session_id,
        call_id=req.call_id,
        elicitation_form=req.elicitation_form,
        progress=req.progress,
    )


@router.get("/calls/{call_id}/events", dependencies=[Depends(require_connector)])
def call_events(call_id: str, after: int = Query(0, ge=0), wait: float = Query(10, ge=0, le=15)):
    """Progress and approval events of one running call, long-polled by the bridge (Spec 126.13)."""
    return mcp_calls.events_after(call_id, after, wait)


class CallCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(default=None, max_length=200)


@router.post("/calls/{call_id}/cancel", dependencies=[Depends(require_connector)])
def cancel_call(call_id: str, body: CallCancel):
    """The client cancelled a call: its approval, queued figure and background calculation are withdrawn."""
    return {"cancelled": mcp_calls.cancel(call_id, body.session_id)}


class ClientDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["once", "category", "all", "deny"]
    session_id: str = Field(min_length=1, max_length=200)


@router.post("/approvals/{approval_id}/client-decision", dependencies=[Depends(require_connector)])
def client_decision(approval_id: str, body: ClientDecision, db: Session = Depends(get_db)):
    """The scientist answered in the AI client's own prompt (MCP elicitation, Spec 126.13).

    Only the bridge, with the connector token, can post it, and only for an approval of its own
    session that was offered to the client. The first answer, here or in the app, wins.
    """
    if not mcp_connector.approve_in_client(db):
        raise HTTPException(403, "Approving in the AI client is off in Settings → AI connection.")
    try:
        approval = mcp_approvals.decide(approval_id, body.decision, via="client", session_id=body.session_id)
    except KeyError:
        raise HTTPException(404, "This approval is no longer waiting.") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    record_activity(
        db,
        category="settings",
        action="mcp_approval",
        message=f"AI approval {_DECISION_WORDS[body.decision]} in the AI client: {approval.summary}",
        details={
            "client": approval.client_name,
            "tool": approval.tool,
            "category": approval.category,
            "decision": body.decision,
            "via": "ai_client",
        },
    )
    db.commit()
    return {"approval_id": approval.approval_id, "decision": body.decision}


class ResourceListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_name: str | None = Field(default=None, max_length=200)
    session_id: str | None = Field(default=None, max_length=200)


class ResourceReadRequest(ResourceListRequest):
    uri: str = Field(min_length=1, max_length=600)


@router.get("/resources/templates", dependencies=[Depends(require_connector)])
def resource_templates():
    return mcp_resources.templates()


@router.post("/resources/list", dependencies=[Depends(require_connector)])
def list_mcp_resources(req: ResourceListRequest, db: Session = Depends(get_db)):
    mcp_connector.record_contact(req.client_name)
    return mcp_resources.list_resources(db, req.client_name, req.session_id)


@router.post("/resources/read", dependencies=[Depends(require_connector)])
def read_mcp_resource(req: ResourceReadRequest, db: Session = Depends(get_db)):
    mcp_connector.record_contact(req.client_name)
    try:
        return mcp_resources.read_resource(db, req.uri, req.client_name, req.session_id)
    except mcp_resources.ResourceInvalid as error:
        raise HTTPException(422, str(error)) from error
    except mcp_resources.ResourceNotFound as error:
        raise HTTPException(404, str(error)) from error


class PromptGetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


@router.get("/prompts", dependencies=[Depends(require_connector)])
def list_mcp_prompts():
    return mcp_prompts.list_prompts()


@router.post("/prompts/get", dependencies=[Depends(require_connector)])
def get_mcp_prompt(req: PromptGetRequest):
    try:
        return mcp_prompts.get_prompt(req.name, req.arguments)
    except mcp_prompts.PromptError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/sessions/{session_id}/end", dependencies=[Depends(require_connector)])
def end_mcp_session(session_id: str):
    """The bridge's last act: the session's grants and waiting approvals go."""
    return {"ended": mcp_approvals.end_session(session_id)}


# ------------------------------------------------------------ AI activity (app)
# App-side routes take no token, like the rest of the UI API (Spec 126 D1).


@router.get("/tasks")
def list_ai_tasks():
    return {
        "tasks": mcp_tasks.summaries(),
        "working": mcp_tasks.working_count(),
        "pending_approvals": mcp_approvals.pending_count(),
        "latest_change_seq": mcp_changes.latest_seq(),
    }


def _task_error(error: ToolInputError) -> HTTPException:
    status = error.status if isinstance(error, mcp_tasks.TaskRefused) else 404
    return HTTPException(status, str(error))


@router.get("/tasks/{task_id}")
def get_ai_task(task_id: str, db: Session = Depends(get_db)):
    try:
        snapshot = mcp_tasks.get_task(task_id, touch=False)
        spec, plots, _task, _specs = mcp_task_tools.task_specs_and_plots(db, task_id)
    except ToolInputError as error:
        raise HTTPException(404, str(error)) from error
    # ``plot`` stays the first plot (the single-plot contract); ``spec.saved_plots`` holds them all.
    return {**snapshot, "spec": spec, "plot": plots[0]}


@router.get("/tasks/{task_id}/plots/{plot_key}/figure")
def get_ai_task_figure(task_id: str, plot_key: str, db: Session = Depends(get_db)):
    """The inputs of the live figure in the Watch panel (Spec 126.12): one plot's spec, saved-plot view and result.

    Viewing never changes the task or keeps it alive. Time/Capacity follows the figure gate (Spec 126 D9).
    """
    from .. import config

    try:
        spec, plots, task, specs = mcp_task_tools.task_specs_and_plots(db, task_id)
        index = next((i for i, entry in enumerate(task["plots"]) if entry["plot_key"] == plot_key), None)
        if index is None:
            raise ToolInputError(f"This task has no plot '{plot_key}'.")
        entry = task["plots"][index]
        base = {"family": entry["family"], "plot_key": plot_key, "name": entry["name"], "revision": task["revision"]}
        if entry["family"] == "time_capacity" and not config.MCP_TIME_CAPACITY_FIGURES:
            return {**base, "figure_available": False, "reason": "Figures for Time/Capacity are not available yet."}
        _effective, problems, _resolved = mcp_families.validate(db, entry["family"], task["samples"], entry["settings"])
        if problems:
            raise mcp_tasks.TaskRefused("Cannot draw: " + " ".join(problems))
        result = mcp_families.compute_family(db, entry["family"], specs[index])
    except ToolInputError as error:
        raise _task_error(error) from error
    finally:
        db.close()
    return fast_json({**base, "figure_available": True, "spec": specs[index], "plot": plots[index], "result": result})


class TakeOver(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: int = Field(ge=1)
    expected_revision: int = Field(ge=1)


class TaskComment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=mcp_tasks.MAX_NOTE_CHARS)


def _log_task_event(db: Session, action: str, message: str, task_id: str, **details: Any) -> None:
    # Task IDs and counts only: never comments, notes or values.
    record_activity(
        db, category="settings", action=action, message=message, details={"task": task_id, **details}
    )
    db.commit()


@router.post("/tasks/{task_id}/take-over")
def take_over_ai_task(task_id: str, body: TakeOver, db: Session = Depends(get_db)):
    from ..models import Analysis

    if db.get(Analysis, body.analysis_id) is None:
        raise HTTPException(404, "The copy to work in no longer exists.")
    try:
        snapshot = mcp_tasks.take_over(task_id, body.expected_revision, body.analysis_id)
    except ToolInputError as error:
        raise _task_error(error) from error
    _log_task_event(db, "mcp_task_take_over", "The scientist took over an AI task.", task_id, copy=body.analysis_id)
    return snapshot


@router.post("/tasks/{task_id}/release")
def release_ai_task(task_id: str, db: Session = Depends(get_db)):
    try:
        snapshot = mcp_tasks.release(task_id)
    except ToolInputError as error:
        raise _task_error(error) from error
    _log_task_event(db, "mcp_task_release", "The scientist released an AI task.", task_id)
    return snapshot


@router.post("/tasks/{task_id}/hand-back")
def hand_back_ai_task(task_id: str, db: Session = Depends(get_db)):
    try:
        snapshot = mcp_task_tools.hand_back_task(db, task_id)
    except ToolInputError as error:
        raise _task_error(error) from error
    _log_task_event(
        db, "mcp_task_hand_back", "The scientist handed an AI task back.", task_id, revision=snapshot["revision"]
    )
    return snapshot


@router.post("/tasks/{task_id}/comments")
def comment_on_ai_task(task_id: str, body: TaskComment):
    try:
        return mcp_tasks.add_comment(task_id, body.text)
    except ToolInputError as error:
        raise _task_error(error) from error


# -------------------------------------------- what was sent (app, Spec 126.12)


def _export_record(db: Session, scope: str, record: dict, stem: str, title: str | None) -> dict:
    from ..services import mcp_library_tools

    data = mcp_sent_record.export_document(scope, record, task_title=title)
    try:
        saved = mcp_library_tools.save_export(db, mcp_library_tools._stem("AI sent record", stem) + ".json", data)
    except ToolInputError as error:
        raise HTTPException(409, str(error)) from error
    record_activity(
        db,
        category="settings",
        action="mcp_sent_record_export",
        message="The record of what an AI client was sent was exported.",
        details={"scope": scope, "entries": len(record["entries"]), "file": saved["file_name"]},
    )
    db.commit()
    # The file name only, never a path (D13).
    return {"file_name": saved["file_name"], "entries": len(record["entries"])}


@router.get("/tasks/{task_id}/sent-record")
def get_task_sent_record(task_id: str):
    try:
        return mcp_tasks.sent_record(task_id)
    except ToolInputError as error:
        raise _task_error(error) from error


@router.post("/tasks/{task_id}/sent-record/export")
def export_task_sent_record(task_id: str, db: Session = Depends(get_db)):
    try:
        record = mcp_tasks.sent_record(task_id)
    except ToolInputError as error:
        raise _task_error(error) from error
    return _export_record(db, "task", record, record["title"], record["title"])


@router.get("/sessions/{session_id}/sent-record")
def get_session_sent_record(session_id: str):
    record = mcp_sent_record.session_record(session_id)
    if record is None:
        raise HTTPException(404, "No record is kept for this session (records last 24 hours).")
    return record


@router.post("/sessions/{session_id}/sent-record/export")
def export_session_sent_record(session_id: str, db: Session = Depends(get_db)):
    record = mcp_sent_record.session_record(session_id)
    if record is None:
        raise HTTPException(404, "No record is kept for this session (records last 24 hours).")
    return _export_record(db, "session", record, record.get("client_name") or "session", None)


@router.get("/changes")
def list_ai_changes(after: int = Query(0, ge=0)):
    """Create/change events for desktop notifications; the app asks for those after the last it announced."""
    return {"events": mcp_changes.since(after), "latest": mcp_changes.latest_seq()}


# ---------------------------------------------------------- approvals (app)


@router.get("/approvals")
def list_approvals():
    sessions = mcp_sessions.snapshot()
    for row in sessions:
        row["sent"] = mcp_sent_record.session_summary(row["session_id"])
    return {"pending": mcp_approvals.pending_list(), "sessions": sessions}


@router.post("/approvals/{approval_id}/decision")
def decide_approval(approval_id: str, body: ApprovalDecision, db: Session = Depends(get_db)):
    try:
        approval = mcp_approvals.decide(approval_id, body.decision)
    except KeyError:
        raise HTTPException(404, "This approval is no longer waiting.") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    # The summary is the only detail kept; arguments never enter the activity log.
    record_activity(
        db,
        category="settings",
        action="mcp_approval",
        message=f"AI approval {_DECISION_WORDS[body.decision]}: {approval.summary}",
        details={
            "client": approval.client_name,
            "tool": approval.tool,
            "category": approval.category,
            "decision": body.decision,
        },
    )
    db.commit()
    return {"approval_id": approval.approval_id, "decision": body.decision}


@router.post("/sessions/{session_id}/revoke")
def revoke_session(session_id: str):
    if not mcp_approvals.revoke_session(session_id):
        raise HTTPException(404, "This session is no longer active.")
    return {"revoked": True}


# ------------------------------------------------------------ render queue (app)


def _require_enabled(db: Session) -> None:
    enabled = mcp_connector.is_enabled(db)
    # A long poll must not hold a database connection while it waits.
    db.close()
    if not enabled:
        raise HTTPException(403, mcp_connector.OFF_MESSAGE)


@router.post("/render-queue/next")
async def next_render_request(
    http_request: Request, wait: float = Query(25, ge=0, le=30), db: Session = Depends(get_db)
):
    # A claim changes state, so it is a POST that needs a JSON body: a page on
    # another site cannot send it without a CORS preflight, which is refused.
    if not http_request.headers.get("content-type", "").lower().startswith("application/json"):
        raise HTTPException(415, "Send the claim as JSON.")
    # Consume the (empty) body now, so the disconnect check below sees the
    # connection's next event rather than the request body.
    await http_request.body()
    await run_in_threadpool(_require_enabled, db)
    request = await mcp_render_queue.claim_next(wait)
    if request is None:
        return Response(status_code=204)
    if await http_request.is_disconnected():
        # The window that waited went away (reload, toggle); let the next one draw it.
        mcp_render_queue.release_claim(request.id)
        return Response(status_code=204)
    return request.app_payload()


def _claimed(request_id: str) -> mcp_render_queue.RenderRequest:
    request = mcp_render_queue.get(request_id)
    if request is None or request.state != "claimed":
        raise HTTPException(404, "This figure request is no longer waiting.")
    return request


@router.get("/render-queue/{request_id}/result")
def render_request_result(request_id: str, db: Session = Depends(get_db)):
    _require_enabled(db)
    request = _claimed(request_id)
    # The window is working on it; an unacknowledged claim would go back to the queue.
    mcp_render_queue.acknowledge(request_id)
    if request.kind in ("saved_plot", "portable_report"):
        # The window computes a saved plot, or builds a report, through the app's own analysis
        # routes (Specs 126.10, 126.11).
        db.close()
        return {request.kind: True}
    try:
        result = mcp_families.compute_family(db, request.family, request.spec)
    except ToolInputError as error:
        raise HTTPException(409, str(error)) from error
    finally:
        db.close()
    return fast_json(result)


class FigureDataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x_range: tuple[float, float] | None = None
    max_points_per_cell: int = Field(ge=1_000, le=250_000)


@router.post("/render-queue/{request_id}/figure-data")
def render_request_figure_data(request_id: str, body: FigureDataRequest, db: Session = Depends(get_db)):
    """Time/Capacity only (Spec 126.9): the full-detail rows of the claimed request's figure.

    The MCP-scoped twin of ``POST /analyses/{id}/time-capacity/figure``: the window draws the
    overview first, then asks for the rows inside its x range at its image's resolution.
    """
    import math

    from ..services import analysis_engine, time_capacity_compute

    _require_enabled(db)
    request = _claimed(request_id)
    if request.family != "time_capacity":
        raise HTTPException(409, "Only Time/Capacity figures use full-detail rows.")
    if body.x_range is not None and not all(math.isfinite(value) for value in body.x_range):
        raise HTTPException(422, "The figure's x range is not finite.")
    mcp_render_queue.acknowledge(request_id)
    try:
        result = time_capacity_compute.compute_figure_result(
            db, request.spec, None, x_range=body.x_range, max_points_per_cell=body.max_points_per_cell
        )
    except analysis_engine.CanonicalCyclingUnavailable as error:
        raise HTTPException(409, str(error)) from error
    finally:
        db.close()
    return fast_json(result)


@router.post("/render-queue/{request_id}/image")
async def upload_render_image(
    request_id: str,
    request: Request,
    variant: str = Query("full", pattern="^(full|model)$"),
    width: int | None = Query(None, ge=1, le=20000),
    height: int | None = Query(None, ge=1, le=20000),
    db: Session = Depends(get_db),
):
    await run_in_threadpool(_require_enabled, db)
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > mcp_render_queue.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The figure file is too large.")
    data = await request.body()
    try:
        await run_in_threadpool(
            lambda: mcp_render_queue.store_image(
                request_id,
                variant=variant,
                data=data,
                content_type=request.headers.get("content-type", ""),
                width=width,
                height=height,
            )
        )
    except mcp_render_queue.RenderUploadRejected as error:
        raise HTTPException(error.status, str(error)) from error
    return {"accepted": True}


class RenderFailure(BaseModel):
    message: str = Field(default="", max_length=2000)


@router.post("/render-queue/{request_id}/failed")
def fail_render_request(request_id: str, body: RenderFailure, db: Session = Depends(get_db)):
    _require_enabled(db)
    if not mcp_render_queue.fail(request_id, body.message):
        raise HTTPException(404, "This figure request is no longer waiting.")
    return {"accepted": True}
