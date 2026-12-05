"""AI connection settings (app) and tool endpoints (bridge) — Specs 126.1, 126.14.

Two kinds of route, never mixed:

* **Connector routes** (``require_connector``): used by the stdio bridge with a client key. They are
  the tool, resource, prompt, call-event and session-end routes and one approval route, the
  scientist answering inside the AI client's own prompt (``client-decision``, session-bound and
  gated by "Approve in the AI client too"). ``api_guard.CONNECTOR_PATTERNS`` lists exactly these
  paths, and a test checks the two agree.
* **App routes** (everything else): used by the CellXplorer window. When the desktop shell set a
  per-launch ``CELLXPLORER_API_TOKEN`` they need it (``api_guard``), so an AI client, which only has
  a client key, cannot decide approvals, revoke sessions or change settings.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..db import get_db
from ..models import Analysis, Cell, ReplicateGroup
from ..responses import fast_json
from ..services import (
    mcp_access,
    mcp_approvals,
    mcp_calls,
    mcp_changes,
    mcp_client_config,
    mcp_client_test,
    mcp_clients,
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
logger = logging.getLogger(__name__)

_DECISION_WORDS = {
    "once": "allowed once",
    "category": "allowed for the session (category)",
    "all": "allowed for the session (everything)",
    "deny": "declined",
}


def _log_approval(db: Session, message: str, approval: Any, decision: str, via: str | None = None) -> None:
    """The audit entry of an answer; it must never fail an answer that is already applied."""
    details = {
        "client": approval.client_name,
        "tool": approval.tool,
        "category": approval.category,
        "decision": decision,
    }
    if via:
        details["via"] = via
    try:
        record_activity(db, category="settings", action="mcp_approval", message=message, details=details)
        db.commit()
    except Exception:
        logger.exception("The AI approval answer could not be logged")
        try:
            db.rollback()
        except Exception:
            pass


class McpPoliciesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work: Literal["allow", "ask"] | None = None
    create: Literal["allow", "ask", "off"] | None = None
    change: Literal["allow", "ask", "off"] | None = None


class McpScopeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["library", "folders"]
    folder_ids: list[int] | None = Field(default=None, max_length=200)


class McpShareUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: bool | None = None
    notes: bool | None = None
    user_metadata: bool | None = None
    paths: bool | None = None


class McpSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    policies: McpPoliciesUpdate | None = None
    approve_in_client: bool | None = None
    scope: McpScopeUpdate | None = None
    hide_names: bool | None = None
    share: McpShareUpdate | None = None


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
    # The bridge's own process (loopback only), so a bridge killed by its client ends its session.
    bridge_pid: int | None = Field(default=None, ge=1, le=2**31)
    bridge_started: int | None = Field(default=None, ge=0, le=2**63)
    # Spec 126.19: the program that started the bridge (a client, or a script or shell).
    bridge_parent: str | None = Field(default=None, max_length=64)


def _bridge_info() -> dict:
    """The bridge facts the Settings page needs; the copyable commands exist only with a fresh key."""
    command = mcp_connector.bridge_command()
    return {"server_name": command["server_name"], "installed": command["installed"], "has_key": False}


def _settings_payload(db: Session) -> dict:
    return {**mcp_connector.connector_state(db), "bridge": _bridge_info()}


def _issued_payload(db: Session, client: dict, key: str) -> dict:
    """The one-time view of a new key: the client and the commands that carry it."""
    return {"client": client, "key": key, "bridge": mcp_connector.bridge_command(client_key=key)}


def require_connector(request: Request, db: Session = Depends(get_db)) -> dict:
    """The AI client behind the request's key (Spec 126.14); the bridge sends it as a bearer token."""
    if not mcp_connector.is_enabled(db):
        raise HTTPException(403, mcp_connector.OFF_MESSAGE)
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    client = mcp_connector.verify_key(db, presented.strip()) if scheme.lower() == "bearer" else None
    if client is None:
        raise HTTPException(401, "Missing or invalid CellXplorer client key.")
    mcp_clients.note_call(client["id"])
    request.state.mcp_client = client
    return client


@router.get("/settings")
def get_mcp_settings(db: Session = Depends(get_db)):
    return _settings_payload(db)


@router.put("/settings")
def put_mcp_settings(req: McpSettingsUpdate, db: Session = Depends(get_db)):
    policies = req.policies.model_dump(exclude_none=True) if req.policies else None
    access = None
    if req.scope is not None or req.hide_names is not None or req.share is not None:
        access = {
            "scope_mode": req.scope.mode if req.scope else None,
            "folder_ids": req.scope.folder_ids if req.scope else None,
            "hide_names": req.hide_names,
            "share": req.share.model_dump() if req.share else None,
        }
    try:
        state = mcp_connector.set_connector(
            db, enabled=req.enabled, policies=policies, approve_in_client_too=req.approve_in_client, access=access
        )
    except ValueError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from error
    if not state["enabled"]:
        mcp_render_queue.cancel_all(mcp_connector.OFF_MESSAGE)
    payload = _settings_payload(db)
    issued = state.get("issued_key")
    if issued is not None:
        payload["issued_key"] = _issued_payload(db, issued["client"], issued["key"])
    return payload


@router.get("/tools")
def list_mcp_tools(client: dict = Depends(require_connector)):
    mcp_connector.record_contact(client["name"])
    return {"tools": mcp_tools.list_tools()}


def _note_bridge(req, client: dict) -> None:
    """Remember which bridge process owns the session (a session of another client is left to the call)."""
    if req.bridge_pid is None:
        return
    try:
        mcp_sessions.touch(
            req.session_id, client["name"], client_id=client["id"],
            bridge_pid=req.bridge_pid, bridge_started=req.bridge_started, bridge_parent=req.bridge_parent,
        )
    except mcp_sessions.SessionOwnedByAnotherClient:
        pass


@router.post("/tools/call")
def call_mcp_tool(req: ToolCallRequest, client: dict = Depends(require_connector), db: Session = Depends(get_db)):
    # The client is named by its key, never by what it says about itself (Spec 126.14).
    mcp_connector.record_contact(client["name"])
    _note_bridge(req, client)
    return mcp_tools.call_tool(
        db,
        req.name,
        req.arguments,
        client["name"],
        req.session_id,
        call_id=req.call_id,
        elicitation_form=req.elicitation_form,
        progress=req.progress,
        client_id=client["id"],
    )


@router.get("/calls/{call_id}/events")
def call_events(
    call_id: str,
    after: int = Query(0, ge=0),
    wait: float = Query(10, ge=0, le=15),
    client: dict = Depends(require_connector),
):
    """Progress and approval events of one running call, long-polled by the bridge (Spec 126.13)."""
    call = mcp_calls.get(call_id)
    if call is not None and call.client_id not in (None, client["id"]):
        return {"state": "unknown", "events": [], "done": False, "cancelled": False}
    return mcp_calls.events_after(call_id, after, wait)


class CallCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(default=None, max_length=200)


@router.post("/calls/{call_id}/cancel")
def cancel_call(call_id: str, body: CallCancel, client: dict = Depends(require_connector)):
    """The client cancelled a call: its approval, queued figure and background calculation are withdrawn."""
    call = mcp_calls.get(call_id)
    if call is not None and call.client_id not in (None, client["id"]):
        return {"cancelled": False}
    return {"cancelled": mcp_calls.cancel(call_id, body.session_id)}


class ClientDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # "dismiss": the client's question was closed without an answer (Spec 126.19); the card stays.
    decision: Literal["once", "category", "all", "deny", "dismiss"]
    session_id: str = Field(min_length=1, max_length=200)


@router.post("/approvals/{approval_id}/client-decision")
def client_decision(
    approval_id: str, body: ClientDecision, client: dict = Depends(require_connector), db: Session = Depends(get_db)
):
    """The scientist answered in the AI client's own prompt (MCP elicitation, Spec 126.13).

    THE ONE EXCEPTION (Spec 126.14): every other approval and session route belongs to the app window
    and needs the window token; a client key is refused there. This route stays connector-
    authenticated because the answer is typed into the client's own prompt. It is bound to the
    session (and so the client key) the approval was offered to, is gated by "Approve in the AI
    client too", and the first answer, here or in the app, wins.
    """
    if not mcp_connector.approve_in_client(db):
        raise HTTPException(403, "Approving in the AI client is off in Settings → AI connection.")
    if body.decision == "dismiss":
        if not mcp_sessions.owned_by(body.session_id, client["id"]):
            raise HTTPException(404, "This approval is no longer waiting.")
        if not mcp_approvals.dismiss_in_client(approval_id, body.session_id):
            raise HTTPException(404, "This approval is no longer waiting.")
        return {"approval_id": approval_id, "decision": "dismiss"}
    if body.decision not in mcp_approvals.CLIENT_DECISIONS:
        # Session and category grants come from the app window only (Review 2 R2-F1).
        raise HTTPException(422, "The AI client can only answer Allow once or Deny.")
    if not mcp_sessions.owned_by(body.session_id, client["id"]):
        raise HTTPException(404, "This approval is no longer waiting.")
    try:
        approval = mcp_approvals.decide(approval_id, body.decision, via="client", session_id=body.session_id)
    except KeyError:
        raise HTTPException(404, "This approval is no longer waiting.") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    _log_approval(
        db,
        f"AI approval {_DECISION_WORDS[body.decision]} in the AI client: {approval.summary}",
        approval,
        body.decision,
        via="ai_client",
    )
    return {"approval_id": approval.approval_id, "decision": body.decision}


class ResourceListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_name: str | None = Field(default=None, max_length=200)
    session_id: str | None = Field(default=None, max_length=200)
    bridge_pid: int | None = Field(default=None, ge=1, le=2**31)
    bridge_started: int | None = Field(default=None, ge=0, le=2**63)
    # Spec 126.19: the program that started the bridge (a client, or a script or shell).
    bridge_parent: str | None = Field(default=None, max_length=64)


class ResourceReadRequest(ResourceListRequest):
    uri: str = Field(min_length=1, max_length=600)


@router.get("/resources/templates", dependencies=[Depends(require_connector)])
def resource_templates():
    return mcp_resources.templates()


@router.post("/resources/list")
def list_mcp_resources(req: ResourceListRequest, client: dict = Depends(require_connector), db: Session = Depends(get_db)):
    mcp_connector.record_contact(client["name"])
    _note_bridge(req, client)
    return mcp_resources.list_resources(db, client["name"], req.session_id, client["id"])


@router.post("/resources/read")
def read_mcp_resource(req: ResourceReadRequest, client: dict = Depends(require_connector), db: Session = Depends(get_db)):
    mcp_connector.record_contact(client["name"])
    _note_bridge(req, client)
    try:
        return mcp_resources.read_resource(db, req.uri, client["name"], req.session_id, client["id"])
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


@router.post("/sessions/{session_id}/end")
def end_mcp_session(session_id: str, client: dict = Depends(require_connector)):
    """The bridge's last act: the session's grants and waiting approvals go (only its own client's)."""
    if not mcp_sessions.owned_by(session_id, client["id"]):
        return {"ended": False}
    return {"ended": mcp_approvals.end_session(session_id)}


# ------------------------------------------------------------ AI activity (app)
# App routes: the window's own. With a per-launch API token they need it; a client key never works here
# (Spec 126.14).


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


def _with_real_names(db: Session, record: dict) -> dict:
    """The app shows real names next to the labels the client was sent (Spec 126.14)."""
    labels: dict[str, str] = {}
    for entry in record.get("entries") or []:
        for name in entry.get("names") or []:
            parsed = mcp_access.parse_label(name)
            if parsed is None or name in labels:
                continue
            kind, ident = parsed
            row = db.get({"cell": Cell, "group": ReplicateGroup, "analysis": Analysis}[kind], ident)
            real = getattr(row, "title" if kind == "analysis" else "name", None) if row is not None else None
            if real:
                labels[name] = real
    return {**record, "real_names": labels}


@router.get("/tasks/{task_id}/sent-record")
def get_task_sent_record(task_id: str, db: Session = Depends(get_db)):
    try:
        return _with_real_names(db, mcp_tasks.sent_record(task_id))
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
def get_session_sent_record(session_id: str, db: Session = Depends(get_db)):
    record = mcp_sent_record.session_record(session_id)
    if record is None:
        raise HTTPException(404, "No record is kept for this session (records last 24 hours).")
    return _with_real_names(db, record)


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
    _log_approval(db, f"AI approval {_DECISION_WORDS[body.decision]}: {approval.summary}", approval, body.decision)
    return {"approval_id": approval.approval_id, "decision": body.decision}


@router.post("/sessions/{session_id}/revoke")
def revoke_session(session_id: str):
    if not mcp_approvals.revoke_session(session_id):
        raise HTTPException(404, "This session is no longer active.")
    return {"revoked": True}


# ------------------------------------------------------- clients and setup (app, Spec 126.14)


class ClientCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=mcp_clients.NAME_LIMIT)


def _require_on(db: Session) -> None:
    if not mcp_connector.is_enabled(db):
        raise HTTPException(409, "Turn on the AI connection first.")


def _client_or_404(db: Session, client_id: str) -> dict:
    client = mcp_clients.get_client(db, client_id)
    if client is None:
        raise HTTPException(404, "This client no longer exists.")
    return client


@router.post("/clients")
def create_client(body: ClientCreate, db: Session = Depends(get_db)):
    """A new client with its own key, shown once inside the returned setup commands."""
    _require_on(db)
    try:
        client, key = mcp_clients.create_client(db, body.name)
    except mcp_clients.ClientError as error:
        raise HTTPException(409, str(error)) from error
    record_activity(
        db, category="settings", action="mcp_client_created", message=f"AI client '{client['name']}' was created."
    )
    db.commit()
    return _issued_payload(db, client, key)


@router.post("/clients/{client_id}/new-key")
def new_client_key(client_id: str, db: Session = Depends(get_db)):
    """Replace a client's key (for example after losing it). The old key stops working and its sessions end."""
    _require_on(db)
    _client_or_404(db, client_id)
    client, key = mcp_clients.rotate_key(db, client_id)
    mcp_approvals.end_client_sessions(client_id)
    record_activity(
        db, category="settings", action="mcp_client_new_key", message=f"AI client '{client['name']}' got a new key."
    )
    db.commit()
    return _issued_payload(db, client, key)


@router.post("/clients/{client_id}/revoke")
def revoke_client(client_id: str, db: Session = Depends(get_db)):
    """Invalidate a client's key at once and end its sessions."""
    client = mcp_clients.remove_client(db, client_id)
    if client is None:
        raise HTTPException(404, "This client no longer exists.")
    ended = mcp_approvals.end_client_sessions(client_id)
    record_activity(
        db,
        category="settings",
        action="mcp_client_revoked",
        message=f"AI client '{client['name']}' was revoked.",
        details={"sessions_ended": ended},
    )
    db.commit()
    return {"revoked": True, "sessions_ended": ended}


def _test_command(db: Session, client_id: str) -> dict:
    """The command a client runs, with a short-lived test key for that client (a seam for tests)."""
    return mcp_connector.bridge_command(client_key=mcp_clients.issue_test_key(db, client_id))


@router.post("/clients/{client_id}/test")
def test_client(client_id: str, db: Session = Depends(get_db)):
    """Start the client's bridge and run initialize, tools/list and get_library_info against it."""
    _require_on(db)
    _client_or_404(db, client_id)
    command = _test_command(db, client_id)
    db.close()  # the test takes seconds; do not hold a pooled connection
    try:
        return mcp_client_test.run(command)
    finally:
        mcp_clients.revoke_test_keys(client_id)


class ClientConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["claude_desktop", "codex"]
    client_id: str = Field(min_length=1, max_length=40)
    key: str = Field(min_length=8, max_length=200)
    confirm: bool = False


def _config_bridge(db: Session, body: ClientConfigRequest) -> tuple[dict, dict]:
    """The commands for a freshly issued key: the key must belong to the named client (it is checked, never stored)."""
    _require_on(db)
    client = mcp_connector.verify_key(db, body.key)
    if client is None or client["id"] != body.client_id:
        raise HTTPException(409, "This key is not current. Create a new key for the client and try again.")
    return (
        mcp_connector.bridge_command(client_key=body.key),
        mcp_connector.bridge_command(client_key=mcp_client_config.mask(body.key)),
    )


@router.get("/client-config/detect")
def detect_client_config():
    """Which clients look installed (existence only; nothing is read)."""
    return mcp_client_config.detect()


@router.post("/client-config/preview")
def preview_client_config(body: ClientConfigRequest, db: Session = Depends(get_db)):
    bridge, masked = _config_bridge(db, body)
    try:
        return mcp_client_config.preview(body.target, bridge, masked)
    except mcp_client_config.ConfigRefused as error:
        raise HTTPException(409, str(error)) from error


@router.post("/client-config/apply")
def apply_client_config(body: ClientConfigRequest, db: Session = Depends(get_db)):
    """Write the entry after the scientist confirmed the preview. Needs ``confirm: true``."""
    if not body.confirm:
        raise HTTPException(422, "Confirm the change first.")
    bridge, _masked = _config_bridge(db, body)
    try:
        result = mcp_client_config.apply(body.target, bridge)
    except mcp_client_config.ConfigRefused as error:
        raise HTTPException(409, str(error)) from error
    record_activity(
        db,
        category="settings",
        action="mcp_client_config_written",
        message=f"CellXplorer was added to the {result['client']} configuration.",
        details={"target": body.target, "replaced": result["replaced"]},
    )
    db.commit()
    return result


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


def _figure_names(request: mcp_render_queue.RenderRequest, result):
    access = request.access
    if access is not None and access.hide_names and request.kind == "task":
        return access.scrub(result)
    return result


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
    # The figure goes back to the AI client (the provider's software): with real names hidden it is
    # drawn from labels (Spec 126.14).
    return fast_json(_figure_names(request, result))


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
    return fast_json(_figure_names(request, result))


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


class OutsideAxisRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    axis: str = Field(pattern=r"^[xy][0-9]{0,2}$")
    title: str | None = Field(default=None, max_length=200)
    range: list[float] = Field(min_length=2, max_length=2)
    below: int = Field(ge=0)
    above: int = Field(ge=0)
    min: float
    max: float
    lines: list[str] = Field(default_factory=list, max_length=10)


class RenderNotes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outside_range: list[OutsideAxisRange] = Field(default_factory=list, max_length=40)


@router.post("/render-queue/{request_id}/notes")
def note_render_request(request_id: str, body: RenderNotes, db: Session = Depends(get_db)):
    """Spec 126.18: what the drawn figure leaves outside its axis ranges, sent before the image."""
    _require_enabled(db)
    outside = [{**entry.model_dump(), "lines": [line[:200] for line in entry.lines]} for entry in body.outside_range]
    if not mcp_render_queue.set_outside_range(request_id, outside):
        raise HTTPException(404, "This figure request is no longer being drawn.")
    return {"accepted": True}


class RenderFailure(BaseModel):
    message: str = Field(default="", max_length=2000)


@router.post("/render-queue/{request_id}/failed")
def fail_render_request(request_id: str, body: RenderFailure, db: Session = Depends(get_db)):
    _require_enabled(db)
    if not mcp_render_queue.fail(request_id, body.message):
        raise HTTPException(404, "This figure request is no longer waiting.")
    return {"accepted": True}
