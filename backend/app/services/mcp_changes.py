"""Create and change actions of the AI client, for desktop notifications (Spec 126.12).

``mcp_tools.call_tool`` records one event per create/change call that succeeded and actually did
something. The app polls ``GET /api/mcp/changes`` and raises its ``ai_change`` notification for the
events it has not announced. Events are short sentences about library objects (names are data), kept in
memory only, at most 50.
"""

from __future__ import annotations

import threading
from typing import Any

from . import mcp_sessions

MAX_EVENTS = 50
TEXT_LIMIT = 200

_lock = threading.RLock()
_events: list[dict] = []
_next_seq = 1


def reset_for_tests() -> None:
    global _next_seq
    with _lock:
        _events.clear()
        _next_seq = 1


def _clean(value: Any, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def describe(tool: str, arguments: dict, result: dict) -> tuple[str, str, str] | None:
    """``(sentence, target kind, target id)`` for a call that changed something, else None.

    The sentence follows the client's name: "<client> saved analysis 'X'".
    """
    analysis = result.get("analysis_id")
    task = arguments.get("task_id")
    if tool == "save_as_new_analysis":
        if result.get("already_saved") or analysis is None:
            return None
        return f"saved analysis '{_clean(result.get('title', ''))}'", "analysis", str(analysis)
    if tool == "add_plots_to_analysis":
        added = result.get("added_plots") or []
        if not added or analysis is None:
            return None
        return (
            f"added {_plural(len(added), 'plot')} to analysis '{_clean(result.get('title', ''))}'",
            "analysis",
            str(analysis),
        )
    if tool == "update_saved_plot":
        if not result.get("changed") or analysis is None:
            return None
        return (
            f"updated plot '{_clean(result.get('plot_name', ''))}' in analysis '{_clean(result.get('title', ''))}'",
            "analysis",
            str(analysis),
        )
    if tool == "delete_analysis":
        if not result.get("deleted"):
            return None
        return f"deleted analysis '{_clean(result.get('title', ''))}'", "", ""
    if tool == "file_analysis":
        if analysis is None:
            return None
        return f"filed analysis '{_clean(result.get('title', ''))}'", "analysis", str(analysis)
    if tool == "create_replicate_group":
        if result.get("already_existed"):
            return None
        return f"created replicate group '{_clean(result.get('name', ''))}'", "", ""
    if tool == "rename_cell":
        if not result.get("changed"):
            return None
        return (
            f"renamed cell '{_clean(result.get('previous_name', ''))}' to '{_clean(result.get('name', ''))}'",
            "",
            "",
        )
    if tool == "import_cells":
        if result.get("already_started"):
            return None
        cells = result.get("cells") or []
        return f"started importing {_plural(len(cells), 'cell')} from files", "", ""
    if tool == "attach_continuation":
        if not result.get("attached"):
            return None
        return (
            f"attached {_plural(int(result['attached']), 'file')} to cell '{_clean(result.get('cell_name', ''))}'",
            "",
            "",
        )
    if tool == "merge_continuation_cell":
        removed = (result.get("removed_cell") or {}).get("name", "")
        return f"merged cell '{_clean(removed)}' into cell '{_clean(result.get('cell_name', ''))}'", "", ""
    if tool == "reorder_sources":
        return f"reordered the source files of cell '{_clean(result.get('cell_name', ''))}'", "", ""
    if tool == "add_index_folder":
        return "added a folder to the file index", "", ""
    if tool in ("export_values", "export_figure", "export_portable_report"):
        file_name = result.get("file_name")
        what = {"export_values": "values", "export_figure": "a figure", "export_portable_report": "a report"}[tool]
        text = f"exported {what} to {_clean(file_name)}" if file_name else f"exported {what}"
        if isinstance(task, str):
            return text, "task", task
        return text, "analysis" if analysis is not None else "", str(analysis) if analysis is not None else ""
    return None


def record(tool: str, arguments: dict, result: dict, client_name: str | None) -> dict | None:
    global _next_seq
    described = describe(tool, arguments, result)
    if described is None:
        return None
    text, kind, target = described
    with _lock:
        event = {
            "seq": _next_seq,
            "at": mcp_sessions.iso(mcp_sessions.now()),
            "client_name": _clean(client_name or "", 80) or None,
            "text": text[:TEXT_LIMIT],
            "target_kind": kind,
            "target_id": target,
        }
        _next_seq += 1
        _events.append(event)
        del _events[: max(0, len(_events) - MAX_EVENTS)]
        return event


def since(after: int) -> list[dict]:
    with _lock:
        return [dict(e) for e in _events if e["seq"] > after]


def latest_seq() -> int:
    with _lock:
        return _next_seq - 1
