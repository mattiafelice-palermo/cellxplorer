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
    mcp_connector,
    mcp_families,
    mcp_render_queue,
    mcp_sessions,
    mcp_task_tools,
    mcp_tasks,
    mcp_tools,
)
from ..services.activity_log import record_activity
from ..services.mcp_cycles import ToolInputError

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class McpPoliciesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work: Literal["allow", "ask"] | None = None
    create: Literal["allow", "ask", "off"] | None = None
    change: Literal["allow", "ask", "off"] | None = None


class McpSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    policies: McpPoliciesUpdate | None = None


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["once", "category", "all", "deny"]


class ToolCallRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)
    client_name: str | None = Field(default=None, max_length=200)
    # One bridge process (Spec 126.5); absent for older bridges.
    session_id: str | None = Field(default=None, max_length=200)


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
    state = mcp_connector.set_connector(db, enabled=req.enabled, policies=policies)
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
    return mcp_tools.call_tool(db, req.name, req.arguments, req.client_name, req.session_id)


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
    }


@router.get("/tasks/{task_id}")
def get_ai_task(task_id: str, db: Session = Depends(get_db)):
    try:
        snapshot = mcp_tasks.get_task(task_id, touch=False)
        spec, plots, _task, _specs = mcp_task_tools.task_specs_and_plots(db, task_id)
    except ToolInputError as error:
        raise HTTPException(404, str(error)) from error
    # ``plot`` stays the first plot (the single-plot contract); ``spec.saved_plots`` holds them all.
    return {**snapshot, "spec": spec, "plot": plots[0]}


# ---------------------------------------------------------- approvals (app)


@router.get("/approvals")
def list_approvals():
    return {"pending": mcp_approvals.pending_list(), "sessions": mcp_sessions.snapshot()}


_DECISION_WORDS = {
    "once": "allowed once",
    "category": "allowed for the session (category)",
    "all": "allowed for the session (everything)",
    "deny": "declined",
}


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
