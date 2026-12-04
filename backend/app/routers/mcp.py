"""AI connection settings (app) and tool endpoints (bridge) — Spec 126.1."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import mcp_connector, mcp_tools

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class McpSettingsUpdate(BaseModel):
    enabled: bool | None = None
    allow_save: bool | None = None


class ToolCallRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)
    client_name: str | None = Field(default=None, max_length=200)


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
    mcp_connector.set_connector(db, enabled=req.enabled, allow_save=req.allow_save)
    return _settings_payload(db)


@router.get("/tools", dependencies=[Depends(require_connector)])
def list_mcp_tools():
    mcp_connector.record_contact(None)
    return {"tools": mcp_tools.list_tools()}


@router.post("/tools/call", dependencies=[Depends(require_connector)])
def call_mcp_tool(req: ToolCallRequest, db: Session = Depends(get_db)):
    mcp_connector.record_contact(req.client_name)
    return mcp_tools.call_tool(db, req.name, req.arguments)
