"""What each AI session was sent through the connector (Spec 126.12).

For every tool result CellXplorer returns to an AI client it records, locally, when, which tool, how
many bytes, which sample and analysis names the result contained, how many numbers it carried and
how many figures of which format. **Never the values themselves, nor any text of the result.** The
record of a task lives with the task (``mcp_tasks.Task.sent``, kept as long as the task and saved
with it); the record of a session is kept in memory for 24 hours after its last entry. Both are
bounded: 200 entries each, 20 names per entry.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from . import mcp_sessions

MAX_ENTRIES = 200
MAX_NAMES = 20
NAME_LIMIT = 80
KEEP_SECONDS = 24 * 3600
MAX_SESSIONS = 50
# Result keys that hold a library name: a cell, group, analysis, plot or task title.
NAME_KEYS = ("name", "title")
LIST_NAME_KEYS = ("sample_names",)
# A walk visits at most this many nodes, so a very large result costs little to describe.
MAX_NODES = 50_000

FIGURE_FORMATS = {"image/png": "png", "image/svg+xml": "svg", "application/pdf": "pdf"}

_lock = threading.RLock()
_sessions: dict[str, dict[str, Any]] = {}


def reset_for_tests() -> None:
    with _lock:
        _sessions.clear()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _clean_name(value: str) -> str:
    text = " ".join(value.split())
    return text if len(text) <= NAME_LIMIT else text[: NAME_LIMIT - 1] + "…"


def _walk(node: Any) -> tuple[list[str], int]:
    """``(names, how many numbers)`` a structured result carries; numbers are only counted, never kept."""
    names: list[str] = []
    seen: set[str] = set()
    count = 0
    stack = [node]
    visited = 0

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip() and len(names) < MAX_NAMES:
            clean = _clean_name(value)
            if clean not in seen:
                seen.add(clean)
                names.append(clean)

    while stack and visited < MAX_NODES:
        current = stack.pop()
        visited += 1
        if isinstance(current, dict):
            for key, value in current.items():
                if key in NAME_KEYS:
                    add(value)
                elif key in LIST_NAME_KEYS and isinstance(value, list):
                    for item in value:
                        add(item)
                if _is_number(value):
                    count += 1
                elif isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(current, list):
            if current and _is_number(current[0]) and _is_number(current[-1]):
                count += len(current)
            else:
                count += sum(1 for item in current if _is_number(item))
                stack.extend(item for item in current if isinstance(item, (dict, list)))
    return names, count


_PLAIN_TEXT = re.compile(r"[A-Za-z0-9+/=._-]*")
_LONG = 4096


def json_size(value: Any) -> int:
    """``len(json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=str))`` (Spec 138.4 M3).

    ensure_ascii keeps one character to one byte. Long strings JSON writes
    unchanged (base64 figures, mostly) are measured, not serialised: each is
    replaced by an empty string and its length added back, which is exact
    because such a string's JSON form is the string itself between quotes.
    """
    removed = 0

    def reduce(item: Any) -> Any:
        nonlocal removed
        if isinstance(item, str):
            if len(item) > _LONG and type(item) is str and _PLAIN_TEXT.fullmatch(item):
                removed += len(item)
                return ""
            return item
        if type(item) is dict:
            return {key: reduce(entry) for key, entry in item.items()}
        if type(item) is list:
            return [reduce(entry) for entry in item]
        return item

    reduced = reduce(value)
    return removed + len(json.dumps(reduced, ensure_ascii=True, separators=(",", ":"), default=str))


def describe_result(tool: str, result: dict, *, session_id: str, client_name: str | None, task_id: str | None) -> dict:
    """One record entry for a result about to be returned to the client."""
    structured = result.get("structuredContent")
    names, values = _walk(structured) if isinstance(structured, (dict, list)) else ([], 0)
    formats = []
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "image":
            formats.append(FIGURE_FORMATS.get(str(item.get("mimeType")), "image"))
        elif item.get("type") == "resource":
            mime = (item.get("resource") or {}).get("mimeType")
            if mime in FIGURE_FORMATS:
                formats.append(FIGURE_FORMATS[mime])
    size = json_size(result)
    return {
        "at": mcp_sessions.iso(mcp_sessions.now()),
        "tool": tool,
        "session_id": session_id,
        "client_name": client_name,
        "task_id": task_id,
        "bytes": size,
        "names": names,
        "value_count": values,
        "figures": len(formats),
        "figure_format": formats[0] if len(set(formats)) == 1 else ("mixed" if formats else None),
        "error": bool(result.get("isError")),
    }


# ------------------------------------------------------------------- sessions


def _purge_locked() -> None:
    cutoff = mcp_sessions.now() - KEEP_SECONDS
    for session_id in [k for k, v in _sessions.items() if v["last_at"] < cutoff]:
        del _sessions[session_id]
    while len(_sessions) > MAX_SESSIONS:
        oldest = min(_sessions, key=lambda k: _sessions[k]["last_at"])
        del _sessions[oldest]


def add_session_entry(entry: dict) -> None:
    with _lock:
        _purge_locked()
        row = _sessions.setdefault(
            entry["session_id"],
            {"entries": [], "dropped": 0, "client_name": entry.get("client_name"), "last_at": 0.0},
        )
        row["entries"].append(entry)
        row["client_name"] = entry.get("client_name") or row["client_name"]
        row["last_at"] = mcp_sessions.now()
        overflow = len(row["entries"]) - MAX_ENTRIES
        if overflow > 0:
            del row["entries"][:overflow]
            row["dropped"] += overflow


def session_record(session_id: str) -> dict | None:
    with _lock:
        _purge_locked()
        row = _sessions.get(session_id)
        if row is None:
            return None
        return {
            "session_id": session_id,
            "client_name": row["client_name"],
            "entries": [dict(e) for e in row["entries"]],
            "dropped": row["dropped"],
        }


def session_summary(session_id: str) -> dict:
    """Count and bytes for the session list."""
    with _lock:
        _purge_locked()
        row = _sessions.get(session_id)
        entries = row["entries"] if row else []
        return {
            "count": len(entries) + (row["dropped"] if row else 0),
            "bytes": sum(e["bytes"] for e in entries),
        }


def export_document(scope: str, record: dict, *, task_title: str | None = None) -> bytes:
    """The JSON file "Export record" writes: the entries and a plain statement of what they are."""
    document = {
        "format": "cellxplorer-ai-sent-record",
        "version": 1,
        "scope": scope,
        "task_title": task_title,
        "client_name": record.get("client_name"),
        "exported_at": mcp_sessions.iso(mcp_sessions.now()),
        "earlier_entries_dropped": record.get("dropped", 0),
        "note": (
            "Each entry lists what CellXplorer returned to the AI client: when, which tool, how many "
            "bytes, which sample and analysis names it contained, how many numbers and how many figures. "
            "The values themselves are not stored."
        ),
        "entries": record["entries"],
    }
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
