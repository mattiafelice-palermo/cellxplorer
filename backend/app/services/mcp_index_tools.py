"""The file index through the MCP bridge (Spec 126.17).

Files on disk that are not imported yet are found through the import browser's own indexed search
(``import_search_filters.filtered_search``). The assistant reads how far indexing has got, adds a
folder to the index and starts a refresh through the same routes the app's settings page uses.
Folder paths and file paths are returned only when the scientist ticked *File paths and checksums*;
barcodes, remarks, part numbers and device information are never returned or searched.
"""

from __future__ import annotations

import ntpath
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from . import import_search_filters, import_search_index, mcp_access, mcp_file_inspect
from .mcp_cycles import ToolInputError, _Strict
from .mcp_library_tools import _http_text, _quoted, log_ai

WITHHELD_TEXT_FIELDS = ("any", "barcode", "remarks", "part_number", "device_info")
PRIVATE_LIBRARY_FIELDS = ("cell_notes", "cell_metadata")
# Fields whose text is a name of something in the library (hidden with the real names).
NAME_FIELDS = ("cell_name", "analysis", "replicate")
WITHHELD_SORT_FIELDS = ("barcode", "remarks", "part_number", "device_info")
MAX_SEARCH_ROWS = 200
STATUS_TEXT = {
    "queued": "queued",
    "scanning": "scanning",
    "ready": "ready",
    "needs_attention": "needs attention",
    "offline": "offline",
    "paused": "paused",
}


def _service():
    return import_search_index.get_indexer()


# --------------------------------------------------------------- get_index_status


class GetIndexStatusInput(_Strict):
    pass


def _folder_rows(db: Session) -> tuple[list[dict], dict]:
    service = _service()
    config = import_search_index.load_config(db)
    enabled = {r["id"]: r for r in config["roots"]}
    access = mcp_access.current()
    rows = []
    order = {r["id"]: i for i, r in enumerate(config["roots"])}
    snapshots = sorted(service.root_snapshots(), key=lambda state: order.get(state["id"], len(order)))
    for number, state in enumerate(snapshots, start=1):
        root = enabled.get(state["id"], {})
        row = {
            "root_id": state["id"],
            "label": f"Folder {number}",
            "enabled": bool(root.get("enabled", True)),
            "status": STATUS_TEXT.get(state.get("status"), str(state.get("status") or "unknown")),
            "files_found": int(state.get("count") or 0),
            "pending": int(state.get("pending") or 0),
            "details_ready": int(state.get("metadata_ready") or 0),
            "last_successful_scan": state.get("last_success"),
            "refresh_hours": root.get("refresh_hours"),
        }
        if access.share_paths:
            row["path"] = state.get("path") or root.get("path")
        rows.append(row)
    return rows, config


def _state_note(rows: list[dict], config: dict) -> str | None:
    if not rows:
        return "The file index has no folders yet; add one with add_index_folder."
    notes = []
    busy = [r for r in rows if r["status"] in ("queued", "scanning")]
    if busy:
        notes.append(f"{len(busy)} folder{'s' if len(busy) != 1 else ''} still scanning; results may be incomplete")
    pending = sum(r["pending"] for r in rows)
    if pending:
        notes.append(f"details of {pending} file{'s' if pending != 1 else ''} are still being read, so ranges may miss them")
    bad = [r for r in rows if r["status"] in ("needs attention", "offline")]
    if bad:
        notes.append(f"{len(bad)} folder{'s' if len(bad) != 1 else ''} need attention or are offline")
    if config.get("paused"):
        notes.append("indexing is paused")
    return "; ".join(notes) + "." if notes else None


def _get_index_status(db: Session, _args: GetIndexStatusInput) -> dict:
    rows, config = _folder_rows(db)
    result: dict[str, Any] = {
        "summary": f"The file index covers {len(rows)} folder(s) and {sum(r['files_found'] for r in rows)} file(s).",
        "folders": rows,
        "total_files": sum(r["files_found"] for r in rows),
        "total_pending": sum(r["pending"] for r in rows),
        "indexing_paused": bool(config.get("paused")),
        "refresh_hours": config.get("refresh_hours"),
        "paths_shared": mcp_access.current().share_paths,
    }
    note = _state_note(rows, config)
    if note:
        result["note"] = note
    return result


# ------------------------------------------------------------ search_indexed_files


class RangeInput(_Strict):
    min: float | str | None = None
    max: float | str | None = None
    unknown: Literal["exclude", "include", "only"] = Field(
        "exclude", description="What to do with files whose value is unknown: exclude, include or only."
    )


class RangesInput(_Strict):
    cycle_count: RangeInput | None = None
    active_mass_mg: RangeInput | None = None
    nominal_capacity_mah: RangeInput | None = None
    duration_s: RangeInput | None = None
    size: RangeInput | None = Field(None, description="Bytes.")
    start_time: RangeInput | None = Field(None, description="ISO dates or times.")
    modified_at: RangeInput | None = Field(None, description="ISO dates or times.")


class ConditionInput(_Strict):
    field: str = Field(max_length=40, description="filename, path (only when paths are shared), folder, technique, channel, ...")
    operator: Literal["contains", "not_contains", "equals", "not_equals", "starts", "ends", "present", "missing"] = "contains"
    value: str = Field("", max_length=256)


class SearchIndexedFilesInput(_Strict):
    text: str | None = Field(None, max_length=512, description="Words that must all appear in the file name (or path, when paths are shared).")
    formats: list[str] | None = Field(None, max_length=10, description="Extensions such as .ndax, .mpr, .xlsx.")
    ranges: RangesInput | None = None
    conditions: list[ConditionInput] | None = Field(None, max_length=8, description="Extra text conditions (all must hold).")
    imported: Literal["any", "yes", "no"] = "any"
    unknown_counts: bool = Field(
        False, description="Also count, per range, the files whose value is unknown (one extra query per range)."
    )
    sort: str = Field("relevance", max_length=40, description="relevance, name, modified, started or <field>_asc / <field>_desc (cycle_count_desc).")
    offset: int = Field(0, ge=0)
    limit: int = Field(50, ge=1, le=MAX_SEARCH_ROWS)
    count_only: bool = False


_DATE_RANGES = ("start_time", "modified_at")


def _bound(field: str, value: float | str | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("/", "-").replace("Z", "+00:00").replace(" ", "T", 1))
        except ValueError:
            try:
                return float(text)
            except ValueError:
                raise ToolInputError(f"ranges.{field}: '{value}' is not a number or an ISO date.") from None
        # A date with an offset keeps it; one without is read as UTC.
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    return float(value)


def _name_hidden(access: "mcp_access.Access") -> bool:
    """File names are withheld while real names are hidden and paths are not shared."""
    return access.hide_names and not access.share_paths


def _sort_allowed(sort: str, access: "mcp_access.Access") -> None:
    if sort == "relevance":
        return
    field = sort.rsplit("_", 1)[0] if sort.endswith(("_asc", "_desc")) else sort
    named = {"name": "filename", "modified": "modified_at", "created": "file_created_at", "indexed": "first_indexed_at", "started": "start_time"}
    field = named.get(field, field)
    if field in WITHHELD_SORT_FIELDS:
        raise ToolInputError(f"Sorting by '{field}' is refused: barcodes, remarks, part numbers and device information are never shared.")
    if field in ("path", "folder") and not access.share_paths:
        raise ToolInputError(f"Sorting by '{field}' needs 'File paths and checksums' to be shared in Settings → AI connection.")
    if field == "channel" and not access.share_channel:
        raise ToolInputError("Sorting by 'channel' needs the instrument channel to be shared in Settings → AI connection.")
    if field == "filename" and _name_hidden(access):
        raise ToolInputError("Sorting by file name is refused while real names are hidden: the order would reveal them.")


def _filters_of(args: SearchIndexedFilesInput) -> dict:
    access = mcp_access.current()
    filters: dict[str, Any] = {}
    ranges: dict[str, dict] = {}
    for field, item in (args.ranges.model_dump(exclude_none=True) if args.ranges else {}).items():
        entry: dict[str, Any] = {"unknown": item.get("unknown", "exclude")}
        for key in ("min", "max"):
            if item.get(key) is not None:
                entry[key] = _bound(field, item[key])
        ranges[field] = entry
    if ranges:
        filters["ranges"] = ranges
    conditions: list[dict] = []
    if args.text and _name_hidden(access):
        raise ToolInputError("Searching text in file names is refused while real names are hidden; use ranges, formats or imported.")
    _sort_allowed(args.sort, access)
    for term in (args.text or "").split()[:8]:
        conditions.append({"field": "path" if access.share_paths else "filename", "operator": "contains", "value": term})
    for item in args.conditions or []:
        if item.field in WITHHELD_TEXT_FIELDS:
            raise ToolInputError(
                f"Text conditions on '{item.field}' are refused: barcodes, remarks, part numbers and device "
                "information are never shared with the assistant."
            )
        if item.field not in import_search_filters.TEXT_FIELDS:
            raise ToolInputError(f"Unknown condition field '{item.field}'.")
        if item.field in NAME_FIELDS and access.hide_names:
            raise ToolInputError(f"Text conditions on '{item.field}' are refused while real names are hidden.")
        if item.field == "filename" and _name_hidden(access):
            raise ToolInputError("Text conditions on the file name are refused while real names are hidden.")
        if item.field in PRIVATE_LIBRARY_FIELDS and not (
            (item.field == "cell_notes" and access.share_notes) or (item.field == "cell_metadata" and access.share_metadata)
        ):
            raise ToolInputError(f"Text conditions on '{item.field}' need that field to be shared in Settings → AI connection.")
        if item.field in ("path", "folder") and not access.share_paths:
            raise ToolInputError(f"Text conditions on '{item.field}' need 'File paths and checksums' to be shared in Settings → AI connection.")
        if item.field == "channel" and not access.share_channel:
            raise ToolInputError("Text conditions on 'channel' need the instrument channel to be shared in Settings → AI connection.")
        conditions.append({"field": item.field, "operator": item.operator, "value": item.value})
    if conditions:
        filters["conditions"] = conditions
    if args.imported != "any":
        filters["registered"] = args.imported
    if args.sort != "relevance":
        filters["sort"] = args.sort
    elif _name_hidden(access):
        # The default order is by file name, which would reveal the names: order by modified time instead.
        filters["sort"] = "modified"
    if _name_hidden(access):
        filters["neutral_key"] = mcp_file_inspect.neutral_order_key()  # ties never fall back to the name
    return filters


def _number(value: Any) -> float | int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number) if number.is_integer() else number


def _assistant_library(db: Session, library: dict, access: "mcp_access.Access") -> dict:
    """The library facts the assistant's search may match against.

    A file is imported when any cell holds it (the import refusal says so anyway), but what can be
    searched is only what the assistant may read: the names of the cells it can reach, their notes
    only with the notes tick, user metadata entries (never header-summary keys) only with the
    metadata tick, and the analyses and replicate groups within its reach.
    """
    from ..models import Cell, CellMetadata
    from . import mcp_read_tools

    cells = {cid: (name, notes or "") for cid, name, notes in db.query(Cell.id, Cell.name, Cell.description)}
    lines: dict[int, list[str]] = {}
    if access.share_metadata:
        for cid, key, value in db.query(CellMetadata.cell_id, CellMetadata.key, CellMetadata.value).order_by(CellMetadata.key):
            if mcp_read_tools.shareable_metadata_key(key) and len(lines.setdefault(cid, [])) < mcp_read_tools.MAX_SHARED_METADATA:
                lines[cid].append(f"{key}: {str(value)[: mcp_read_tools.MAX_SHARED_VALUE_CHARS]}")
    shaped: dict[str, dict] = {}
    for key, fact in library.items():
        reachable = [c for c in fact.get("cells") or [] if access.cell_ok(c["id"])]
        shaped[key] = {
            **fact,
            "cell_name": "\n".join(cells[c["id"]][0] for c in reachable if c["id"] in cells),
            "cell_notes": "\n".join(cells[c["id"]][1] for c in reachable if c["id"] in cells) if access.share_notes else "",
            "cell_metadata": "\n".join("\n".join(lines.get(c["id"], [])) for c in reachable),
            "analyses": [a for a in fact.get("analyses") or [] if access.analysis_ok(a["id"])],
            "replicates": [g for g in fact.get("replicates") or [] if access.group_ok(g["id"])],
        }
    return shaped


def _search(db: Session, args: SearchIndexedFilesInput, filters: dict, offset: int, limit: int) -> tuple[dict, dict]:
    service = _service()
    config = import_search_index.load_config(db)
    if args.formats:
        wanted = {f.casefold() if f.startswith(".") else "." + f.casefold() for f in args.formats}
        config = {**config, "formats": [f for f in config["formats"] if f.casefold() in wanted]}
    states = service.catalog.roots(counts=False)
    library, _options = import_search_filters.library_snapshot(db, states)
    library = _assistant_library(db, library, mcp_access.current())
    try:
        result = import_search_filters.filtered_search(
            service.catalog, config, "", filters, offset, limit, library
        )
    except ValueError as error:
        raise ToolInputError(str(error)) from None
    return result, config


def _row(item: dict, access: "mcp_access.Access") -> dict:
    values = item.get("indexed_values") or {}
    metadata = item.get("metadata") or {}
    imported_in = list(item.get("cells") or [])
    cells = [c for c in imported_in if access.cell_ok(c["id"])]
    shown = mcp_file_inspect.file_label(access, item.get("path"), item.get("name"), item.get("extension"))
    mcp_file_inspect.note_name(item.get("name"), shown)
    mcp_file_inspect.note_path(item.get("path"), shown)
    row: dict[str, Any] = {
        "file_ref": mcp_file_inspect.make_ref(item["path"], item.get("canonical")),
        "filename": shown,
        "format": str(item.get("extension") or "").lstrip(".").lower(),
        "size": item.get("size"),
        "modified": item.get("modified_at"),
        "start_time": metadata.get("start_time") or None,
        "cycle_count": _number(values.get("cycle_count")),
        "active_mass_mg": _number(values.get("active_mass_mg")),
        "nominal_capacity_mah": _number(values.get("nominal_capacity_mah")),
        "duration_s": _number(values.get("duration_s")),
        "imported": bool(imported_in),
        "imported_as": [{"id": c["id"], "name": access.display("cell", c["id"], c["name"])} for c in cells],
    }
    if imported_in and not cells:
        row["imported_note"] = "Already imported, in a cell the assistant cannot see; importing it again would be refused."
    if access.share_channel:
        row["channel"] = metadata.get("channel") or None
    if access.share_paths:
        row["path"] = item.get("path")
    return row


def _search_indexed_files(db: Session, args: SearchIndexedFilesInput) -> dict:
    access = mcp_access.current()
    filters = _filters_of(args)
    rows_status, config = _folder_rows(db)
    note = _state_note(rows_status, config)
    if not rows_status:
        return {"summary": "The file index has no folders yet.", "total": 0, "files": [], "note": note}
    limit = 1 if args.count_only else args.limit
    result, _config = _search(db, args, filters, 0 if args.count_only else args.offset, limit)
    unknown: dict[str, int] = {}
    for field, bounds in (filters.get("ranges") or {}).items() if args.unknown_counts else []:
        if bounds.get("unknown") == "only":
            continue
        only = {**filters, "ranges": {**filters["ranges"], field: {"unknown": "only"}}}
        unknown[field] = int(_search(db, args, only, 0, 1)[0]["total"])
    out: dict[str, Any] = {
        "summary": f"{result['total']} indexed file(s) matched.",
        "total": result["total"],
        "paths_shared": access.share_paths,
    }
    if unknown:
        out["unknown_values"] = unknown
        out["unknown_note"] = (
            "Files whose value is unknown for a range are counted per field in unknown_values; set that range's "
            "unknown to include or only to see them."
        )
    if args.ranges and not args.unknown_counts:
        out["unknown_note"] = (
            "Files whose value is unknown for a range are left out; pass unknown_counts true to count them per range."
        )
    if args.formats:
        enabled = {f.casefold() for f in import_search_index.load_config(db)["formats"]}
        missing = sorted(f for f in {x if x.startswith(".") else "." + x for x in args.formats} if f.casefold() not in enabled)
        if missing:
            out["formats_not_indexed"] = missing
            out["formats_note"] = (
                "These formats are not enabled in the file index, so no file of them can be found: " + ", ".join(missing) + "."
            )
    if note:
        out["note"] = note
    if args.count_only:
        return out
    end = args.offset + len(result["items"])
    out.update(
        offset=args.offset,
        has_more=end < result["total"],
        next_offset=end if end < result["total"] else None,
        files=[_row(item, access) for item in result["items"]],
    )
    return out


# ------------------------------------------------------------ add / refresh


class AddIndexFolderInput(_Strict):
    path: str = Field(min_length=3, max_length=1000, description="An existing folder on this computer or network.")


def _precheck_add_folder(db: Session, args: AddIndexFolderInput, *, before_approval: bool = True) -> None:
    path = args.path.strip()
    if not os.path.isabs(path) and not mcp_file_inspect.is_network_path(path):
        raise ToolInputError("Give an absolute folder path.")
    mcp_file_inspect.note_path(path, "the folder")
    # A network path is not touched before the scientist agreed; the handler checks it afterwards.
    if not (before_approval and mcp_file_inspect.is_network_path(path)) and not Path(path).is_dir():
        raise ToolInputError("That folder does not exist.")
    config = import_search_index.load_config(db)
    if any(import_search_index.path_key(root["path"]) == import_search_index.path_key(path) for root in config["roots"]):
        raise ToolInputError("This folder is already in the file index.")
    if len(config["roots"]) >= 32:
        raise ToolInputError("The file index holds at most 32 folders.")


def _add_index_folder(db: Session, args: AddIndexFolderInput) -> dict:
    import uuid

    from ..routers import import_search

    _precheck_add_folder(db, args, before_approval=False)
    from .mcp_sources import ensure_call_still_wanted

    ensure_call_still_wanted()  # a cancelled or late call saves nothing (refresh_index only queues a rescan)
    config = import_search_index.load_config(db)
    folder = args.path.strip()
    if mcp_file_inspect.is_network_path(folder):
        folder = ntpath.normpath(folder.replace("/", chr(92)))  # one spelling, whatever the assistant typed
    root = {
        "id": str(uuid.uuid4()),
        "path": folder,
        "enabled": True,
        "refresh_hours": 24,
        "network_load_acknowledged": False,
    }
    try:
        saved = import_search.update_settings({**config, "roots": [*config["roots"], root]}, db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(_http_text(error)) from None
    log_ai(
        db,
        "ai_add_index_folder",
        "An AI client added a folder to the file index.",
        category="settings",
        folders=len(saved["config"]["roots"]),
    )
    number = next((i for i, r in enumerate(saved["config"]["roots"], start=1) if r["id"] == root["id"]), len(saved["config"]["roots"]))
    return {
        "summary": f"Added Folder {number} to the file index; CellXplorer is scanning it. get_index_status shows progress.",
        "root_id": root["id"],
        "label": f"Folder {number}",
        "folders": len(saved["config"]["roots"]),
    }


class RefreshIndexInput(_Strict):
    root_id: str | None = Field(None, max_length=100, description="One folder's root_id from get_index_status; omit for all folders.")


def _refresh_index(db: Session, args: RefreshIndexInput) -> dict:
    from ..routers import import_search

    config = import_search_index.load_config(db)
    if not config["roots"]:
        raise ToolInputError("The file index has no folders yet; add one with add_index_folder.")
    if args.root_id is not None and args.root_id not in {r["id"] for r in config["roots"]}:
        raise ToolInputError("Unknown root_id; get_index_status lists the folders.")
    import_search.refresh({"root_id": args.root_id})
    return {
        "summary": "A rescan was queued"
        + (" for that folder" if args.root_id else " for every enabled folder")
        + ("; indexing is paused, so it starts when indexing resumes" if config.get("paused") else "")
        + ". get_index_status shows progress.",
        "queued": True,
        "indexing_paused": bool(config.get("paused")),
    }


# ------------------------------------------------------------------ registry


def _describe_add_folder(args: AddIndexFolderInput) -> str:
    return "Add a folder to CellXplorer's file index and scan it for source files"


def _detail_add_folder(db: Session, args: AddIndexFolderInput) -> list[str]:
    return [f"Folder: {args.path.strip()}", "Rescanned every 24 hours; the files inside are only read, never changed."]


INDEX_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_index_status",
        "category": "read",
        "read_only": True,
        "description": (
            "How far the file index has got: per chosen folder its status (queued, scanning, ready, needs attention, "
            "offline, paused), files found, files still waiting for their details (pending), details ready and the "
            "last successful scan; whether indexing is paused and the refresh interval. Folder paths only when "
            "the scientist shares file paths; otherwise 'Folder 1', 'Folder 2'."
        ),
        "input_model": GetIndexStatusInput,
        "handler": _get_index_status,
    },
    {
        "name": "search_indexed_files",
        "category": "read",
        "read_only": True,
        "description": (
            "Search the file index (source files on disk, imported or not) the way the import browser does: text in "
            "the file name, formats, ranges on cycle_count, active_mass_mg, nominal_capacity_mah, duration_s, size, "
            "start_time and modified_at (each with unknown exclude/include/only), imported yes/no, sort, paging "
            "(limit up to 200) and count_only. Each file has a file_ref for import_cells, check_files and "
            "check_continuation, and says which cells it is already imported as. Unknown values are null and counted "
            "per range. The answer names the index state (for example folders still scanning). Barcodes, remarks, "
            "part numbers and device information are never returned or searchable. Paths only when shared."
        ),
        "input_model": SearchIndexedFilesInput,
        "handler": _search_indexed_files,
    },
    {
        "name": "add_index_folder",
        "category": "change",
        "read_only": False,
        "describe": _describe_add_folder,
        "details": _detail_add_folder,
        # The assistant named this folder itself, so the client's question may show it (Spec 126.20).
        "client_details": _detail_add_folder,
        "precheck": _precheck_add_folder,
        "description": "Add an existing folder to the file index (this changes CellXplorer's file-search settings and starts a scan).",
        "input_model": AddIndexFolderInput,
        "handler": _add_index_folder,
    },
    {
        "name": "refresh_index",
        "category": "work",
        "read_only": False,
        "describe": lambda args: "Rescan the file index" + (" folder" if args.root_id else " folders"),
        "description": (
            "Start a rescan of one index folder (root_id from get_index_status) or all of them, as the app's own "
            "refresh. Returns at once; get_index_status shows the progress."
        ),
        "input_model": RefreshIndexInput,
        "handler": _refresh_index,
    },
]
