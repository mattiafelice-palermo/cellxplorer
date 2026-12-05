"""Opaque file references and bounded file inspection for the MCP source tools (Spec 126.17).

``file_ref`` values name a file of the search index without carrying its path: the reference is a
keyed digest of the file's canonical path, so it cannot be guessed or reversed, and a bounded
in-memory table (process lifetime) maps it back to the path. Inspection of a file goes through the
app's own import inspection (``files.inspect_import_paths``); a short-lived memo keeps the result
between a tool's pre-approval check and its handler so a file is not read twice.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import import_inspection, mcp_access
from .mcp_cycles import ToolInputError

REF_PATTERN = re.compile(r"^f_[0-9a-f]{20}$")
MAX_REFS = 20_000
MEMO_SECONDS = 600
MEMO_LIMIT = 400

_SECRET = secrets.token_bytes(16)
_lock = threading.Lock()
_refs: "OrderedDict[str, str]" = OrderedDict()
_memo: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()


def reset_for_tests() -> None:
    with _lock:
        _refs.clear()
        _memo.clear()


def make_ref(path: str, canonical: str | None = None) -> str:
    digest = hmac.new(_SECRET, (canonical or path).casefold().encode("utf-8", "replace"), hashlib.sha256)
    ref = "f_" + digest.hexdigest()[:20]
    with _lock:
        _refs[ref] = path
        _refs.move_to_end(ref)
        while len(_refs) > MAX_REFS:
            _refs.popitem(last=False)
    return ref


def resolve_ref(ref: str) -> str:
    with _lock:
        path = _refs.get(ref)
    if path is None:
        raise ToolInputError(
            f"Unknown file_ref '{ref}'. References come from search_indexed_files and last until CellXplorer "
            "restarts; search again to get a fresh one."
        )
    return path


def to_paths(items: list[str]) -> list[str]:
    """File paths for a mix of ``file_ref`` values and paths; every file must exist and be a supported source."""
    from . import parsing

    paths: list[str] = []
    for item in items:
        text = str(item).strip()
        path = resolve_ref(text) if REF_PATTERN.match(text) else text
        candidate = Path(path)
        if not candidate.is_absolute():
            raise ToolInputError("Give absolute file paths (or file_ref values from search_indexed_files).")
        if not candidate.is_file():
            raise ToolInputError(
                f"{'The file' if REF_PATTERN.match(text) else path} does not exist or is not a file."
                if REF_PATTERN.match(text)
                else f"'{path}' does not exist or is not a file."
            )
        if not parsing.source_filename_allowed(candidate.name):
            raise ToolInputError(f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {candidate.name}")
        if path not in paths:
            paths.append(path)
    return paths


def _stat_key(path: str, read_mode: str) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (path, info.st_size, info.st_mtime_ns, read_mode)


def inspect(db: Session, paths: list[str], read_mode: str = "safe") -> tuple[dict[str, dict], dict[str, dict]]:
    """``(previews by path, failures by path)`` through the app's import inspection; recent results are reused."""
    from ..routers import files

    previews: dict[str, dict] = {}
    failures: dict[str, dict] = {}
    todo: list[str] = []
    now = time.monotonic()
    with _lock:
        for path in paths:
            key = _stat_key(path, read_mode)
            hit = _memo.get(key) if key else None
            if hit is not None and now - hit[0] < MEMO_SECONDS:
                previews[path] = hit[1]
            else:
                todo.append(path)
    if todo:
        try:
            result = files.inspect_import_paths(files.ImportPathInspectRequest(paths=todo, read_mode=read_mode), db)
        except HTTPException as error:
            detail = error.detail
            raise ToolInputError(str(detail.get("message") if isinstance(detail, dict) else detail)) from None
        for preview in result["files"]:
            path = preview["source_path"]
            previews[path] = preview
            key = _stat_key(path, read_mode)
            if key:
                with _lock:
                    _memo[key] = (time.monotonic(), preview)
                    while len(_memo) > MEMO_LIMIT:
                        _memo.popitem(last=False)
        for failure in result["failures"]:
            failures[failure["path"]] = failure
    return previews, failures


def cycle_count_of(preview: dict, read_mode: str) -> int | None:
    """The cycle count the header records, when it does; ``None`` when only the full data would tell."""
    from . import import_file_hints

    inspection = preview.get("inspection") or {}
    try:
        meta = import_inspection.cached_header_metadata(
            inspection["hash"], int(inspection["size"]), int(inspection["mtime_ns"]),
            **({"read_mode": read_mode} if read_mode != "safe" else {}),
        )
    except (KeyError, TypeError, ValueError):
        meta = None
    return import_file_hints._cycle_count_hint(meta) if isinstance(meta, dict) else None


def public_file(preview: dict, read_mode: str, ref: str | None = None) -> dict:
    """What the assistant may read about an inspected file; barcodes, remarks and device info never."""
    access = mcp_access.current()
    match = preview.get("import_match")
    row: dict[str, Any] = {
        "filename": preview.get("filename"),
        "format": str(preview.get("ext") or "").lower(),
        "size": preview.get("size"),
        "read_mode": read_mode,
        "start_time": preview.get("start_time") or None,
        "cycle_count": cycle_count_of(preview, read_mode),
        "active_mass_mg": preview.get("active_mass_mg"),
        "nominal_capacity_mah": preview.get("nominal_capacity_mah"),
        "can_produce_cycles": bool(preview.get("canonical_cycling")),
        "already_imported": None,
        "possible_update": None,
    }
    if ref:
        row["file_ref"] = ref
    if isinstance(match, dict):
        cell = {"id": match.get("cell_id"), "name": match.get("cell_name")}
        if not access.cell_ok(match.get("cell_id") or 0):
            cell = {"id": None, "name": None}  # out of the shared folders: indistinguishable from "no such cell"
        if match.get("kind") == "exact_duplicate":
            row["already_imported"] = cell
        else:
            row["possible_update"] = {**cell, "matched_on": match.get("matched_on")}
    if access.share_channel:
        row["channel"] = preview.get("channel") or None
    if access.share_paths:
        row["path"] = preview.get("source_path")
        row["checksum"] = preview.get("hash")
    return row
