"""The library as MCP resources (Spec 126.13).

A resource is a read: ``cellxplorer://cell/{id}``, ``group/{id}``, ``analysis/{id}`` and a saved
plot's cached figure are served by calling the **same read tools** an AI client could call
(``inspect_sample``, ``get_analysis``, ``get_saved_plot``). They therefore apply the same privacy
rules (no paths, barcodes, remarks, device identifiers or notes; names are data) and the same
session and what-was-sent recording, and a resource can never show more than a tool does. A task's
large figure (``cellxplorer://task/{id}/figure-r{n}.{ext}``) is read from the render store and
recorded as a figure sent.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import quote, unquote

from sqlalchemy.orm import Session

from . import mcp_access, mcp_render_queue, mcp_sent_record, mcp_sessions, mcp_tasks, mcp_tools
from .mcp_cycles import ToolInputError

LIST_LIMIT = 25
NAME_LIMIT = 100
SCHEME = "cellxplorer://"
FIGURE_MIME = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}

_CELL = re.compile(r"^cellxplorer://cell/(\d{1,12})$")
_GROUP = re.compile(r"^cellxplorer://group/(\d{1,12})$")
_ANALYSIS = re.compile(r"^cellxplorer://analysis/(\d{1,12})$")
_PLOT = re.compile(r"^cellxplorer://analysis/(\d{1,12})/plot/([^/]{1,300})\.(png|svg)$")
_TASK_FIGURE = re.compile(r"^cellxplorer://task/([A-Za-z0-9_-]{1,64})/figure-r(\d{1,9})\.(png|svg|pdf)$")

TEMPLATES = [
    {
        "uriTemplate": "cellxplorer://cell/{id}",
        "name": "cell",
        "title": "A cell",
        "description": "One cell: scientific facts, sources by file name, tags and folders, as inspect_sample returns it.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "cellxplorer://group/{id}",
        "name": "replicate-group",
        "title": "A replicate group",
        "description": "One replicate group and its members, as inspect_sample returns it.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "cellxplorer://analysis/{id}",
        "name": "analysis",
        "title": "An analysis",
        "description": "One analysis with its samples and saved plots, as get_analysis returns it.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "cellxplorer://analysis/{id}/plot/{plot_id}.png",
        "name": "saved-plot-png",
        "title": "A saved plot's cached figure (PNG)",
        "description": "The figure already cached for a saved plot's current data. Not drawn on demand.",
        "mimeType": "image/png",
    },
    {
        "uriTemplate": "cellxplorer://analysis/{id}/plot/{plot_id}.svg",
        "name": "saved-plot-svg",
        "title": "A saved plot's cached figure (SVG)",
        "description": "The SVG already cached for a saved plot's current data. Not drawn on demand.",
        "mimeType": "image/svg+xml",
    },
    {
        "uriTemplate": "cellxplorer://task/{task_id}/figure-r{revision}.{ext}",
        "name": "task-figure",
        "title": "A task figure",
        "description": "A figure drawn for a task (png, svg or pdf); render_figure links it when it is over 2 MB.",
        "mimeType": "image/png",
    },
]


class ResourceNotFound(Exception):
    """No such resource, or nothing to show for it."""


class ResourceInvalid(Exception):
    """The URI is not one of CellXplorer's."""


def templates() -> dict:
    return {"resourceTemplates": TEMPLATES}


def _name(text: Any) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= NAME_LIMIT else clean[: NAME_LIMIT - 1] + "…"


def _read_tool(
    db: Session, tool: str, arguments: dict, client_name: str | None, session_id: str | None, client_id: str | None = None
) -> dict:
    # The same read tool, so the same folder scope, hidden names and recording apply (Spec 126.14).
    result = mcp_tools.call_tool(db, tool, arguments, client_name, session_id, client_id=client_id)
    if result.get("isError"):
        message = (result.get("content") or [{}])[0].get("text") or "No such resource."
        raise ResourceNotFound(message)
    return result


def _json_contents(uri: str, result: dict) -> dict:
    structured = result.get("structuredContent") or {}
    return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(structured, ensure_ascii=False)}]}


def list_resources(db: Session, client_name: str | None, session_id: str | None, client_id: str | None = None) -> dict:
    """The working guide, then recent analyses, replicate groups and cells (a bounded page of each), by name."""
    from .. import mcp_guide

    resources: list[dict] = [
        {
            "uri": mcp_guide.GUIDE_URI,
            "name": "CellXplorer working guide",
            "description": "How to work with CellXplorer through this connection (Spec 126.19).",
            "mimeType": "text/markdown",
        }
    ]
    with mcp_access.shared():  # one access policy for the three reads (Spec 138.4 M6)
        return _list_resources(db, client_name, session_id, client_id, resources)


def _list_resources(db, client_name, session_id, client_id, resources: list[dict]) -> dict:
    analyses = _read_tool(db, "list_analyses", {"limit": LIST_LIMIT}, client_name, session_id, client_id)["structuredContent"]
    for item in analyses.get("analyses", []):
        resources.append(
            {
                "uri": f"cellxplorer://analysis/{item['id']}",
                "name": _name(f"Analysis: {item['title']}"),
                "description": f"Analysis with {item['sample_count']} sample(s) and {len(item['saved_plots'])} saved plot(s).",
                "mimeType": "application/json",
            }
        )
        for plot in item["saved_plots"]:
            quoted = quote(str(plot["id"]), safe="")
            resources.append(
                {
                    "uri": f"cellxplorer://analysis/{item['id']}/plot/{quoted}.png",
                    "name": _name(f"Figure: {item['title']} / {plot['name']}"),
                    "description": "Cached figure of a saved plot (PNG), when one exists.",
                    "mimeType": "image/png",
                }
            )
    for kind, label, uri_kind in (("group", "Replicate group", "group"), ("cell", "Cell", "cell")):
        found = _read_tool(
            db, "find_samples", {"kind": kind, "limit": LIST_LIMIT}, client_name, session_id, client_id
        )["structuredContent"]
        for item in found.get("samples", []):
            resources.append(
                {
                    "uri": f"cellxplorer://{uri_kind}/{item['id']}",
                    "name": _name(f"{label}: {item['name']}"),
                    "mimeType": "application/json",
                }
            )
    return {"resources": resources}


def _plot_contents(
    uri: str, db: Session, analysis_id: int, plot_id: str, extension: str, client_name, session_id, client_id=None
) -> dict:
    result = _read_tool(
        db,
        "get_saved_plot",
        {"analysis_id": analysis_id, "plot_id": plot_id, "include_figure": True},
        client_name,
        session_id,
        client_id,
    )
    note = ((result.get("structuredContent") or {}).get("figure") or {}).get("note")
    if note and not result.get("content", [{}])[1:]:
        raise ResourceNotFound(note)
    for item in result.get("content") or []:
        if extension == "png" and item.get("type") == "image" and item.get("mimeType") == "image/png":
            return {"contents": [{"uri": uri, "mimeType": "image/png", "blob": item["data"]}]}
        if extension == "svg" and item.get("type") == "resource":
            resource = item.get("resource") or {}
            if resource.get("mimeType") == "image/svg+xml":
                return {"contents": [{"uri": uri, "mimeType": "image/svg+xml", "text": resource.get("text", "")}]}
    raise ResourceNotFound(
        "No cached figure exists for this plot's current data. Open the analysis in CellXplorer, or draw a "
        "figure with a task."
    )


def _task_figure_contents(
    db: Session,
    uri: str,
    task_id: str,
    revision: int,
    extension: str,
    client_name: str | None,
    session_id: str | None,
    client_id: str | None = None,
) -> dict:
    if not mcp_tasks.visible_to(task_id, client_id):
        # Someone else's task looks exactly like a missing one (this read runs outside the tool dispatch).
        raise ResourceNotFound(f"Unknown task '{task_id}'.")
    try:
        mcp_tasks.get_task(task_id, touch=False)
    except ToolInputError as error:
        raise ResourceNotFound(str(error)) from error
    # A task figure is a figure of the task's samples: outside the shared folders it does not exist (Spec 126.14).
    task = mcp_tasks.full_task(task_id)
    access = mcp_access.build(db)
    problem = mcp_access.task_problem(access, task["samples"]) if task else None
    if problem is not None:
        raise ResourceNotFound(f"Unknown task '{task_id}'.")
    request = mcp_render_queue.find_task_figure(task_id, revision, extension)
    if request is not None and access.hide_names and not getattr(request.access, "hide_names", False):
        # Drawn while real names were sent: it may show them (Spec 126.14).
        raise ResourceNotFound("That figure was drawn before real names were hidden; draw it again with render_figure.")
    data = mcp_render_queue.read_files(request)["full"] if request is not None else None
    if not data:
        raise ResourceNotFound(
            "That figure is no longer available; draw it again with render_figure."
        )
    mime = FIGURE_MIME[extension]
    encoded = base64.b64encode(data).decode("ascii")
    # A figure read is a figure sent: it enters the same record as the tool that returned its link.
    try:
        session = mcp_sessions.touch(session_id, client_name, client_id=client_id)
    except mcp_sessions.SessionOwnedByAnotherClient:
        raise ResourceNotFound("This session belongs to another client.") from None
    entry = mcp_sent_record.describe_result(
        "resources/read",
        {"content": [{"type": "resource", "resource": {"uri": uri, "mimeType": mime, "blob": encoded}}], "isError": False},
        session_id=session.id,
        client_name=session.client_name,
        task_id=task_id,
    )
    mcp_sent_record.add_session_entry(entry)
    mcp_tasks.add_sent(task_id, entry)
    return {"contents": [{"uri": uri, "mimeType": mime, "blob": encoded}]}


def read_resource(
    db: Session, uri: str, client_name: str | None, session_id: str | None, client_id: str | None = None
) -> dict:
    if not isinstance(uri, str) or not uri.startswith(SCHEME) or len(uri) > 600:
        raise ResourceInvalid("Unknown resource URI; CellXplorer resources start with cellxplorer://.")
    from .. import mcp_guide

    if uri == mcp_guide.GUIDE_URI:
        return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": mcp_guide.GUIDE}]}
    if match := _CELL.match(uri):
        result = _read_tool(db, "inspect_sample", {"kind": "cell", "id": int(match.group(1))}, client_name, session_id, client_id)
        return _json_contents(uri, result)
    if match := _GROUP.match(uri):
        result = _read_tool(db, "inspect_sample", {"kind": "group", "id": int(match.group(1))}, client_name, session_id, client_id)
        return _json_contents(uri, result)
    if match := _ANALYSIS.match(uri):
        result = _read_tool(db, "get_analysis", {"analysis_id": int(match.group(1))}, client_name, session_id, client_id)
        return _json_contents(uri, result)
    if match := _PLOT.match(uri):
        return _plot_contents(
            uri, db, int(match.group(1)), unquote(match.group(2)), match.group(3), client_name, session_id, client_id
        )
    if match := _TASK_FIGURE.match(uri):
        return _task_figure_contents(
            db, uri, match.group(1), int(match.group(2)), match.group(3), client_name, session_id, client_id
        )
    raise ResourceInvalid("Unknown resource URI; see resources/templates/list.")
