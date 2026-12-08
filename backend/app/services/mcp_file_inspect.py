"""Opaque file references and bounded file inspection for the MCP source tools (Spec 126.17).

``file_ref`` values name a file of the search index without carrying its path: the reference is a
keyed digest of the file's canonical path, so it cannot be guessed or reversed, and a bounded
in-memory table (process lifetime) maps it back to the path. Inspection of a file goes through the
app's own import inspection (``files.inspect_import_paths``); a short-lived memo keeps the result
between a tool's pre-approval check and its handler so a file is not read twice.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import ntpath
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

from . import cloud_files, import_inspection, mcp_access, network_paths
from .import_search_catalog import path_key
from .mcp_cycles import ToolInputError

# What this call has named, so error and finding text can be cleaned exactly (Spec 126.17 review 1):
# real path -> the text that replaces it, and real file name -> its label.
_known_paths: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mcp_known_paths", default=None)
_known_names: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mcp_known_names", default=None)


_PATH_LEFT_OVER = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[^\s\\]|(?<![:/])//[^\s/]")


def _loose(path: str) -> "re.Pattern[str]":
    """The path as a pattern: either slash form matches, case ignored."""
    parts = re.split(r"[\\/]+", path)
    return re.compile(r"[\\/]+".join(re.escape(part) for part in parts), re.IGNORECASE)


def clean_text(text: str, code: str | None = None) -> str:
    """Message text for the assistant.

    Paths this call has named are replaced exactly (by the file name, or its label while names are
    hidden); real file names that are hidden become their labels. When a drive-letter or network
    path still remains the whole message is replaced by a generic one that keeps the finding code.
    """
    if mcp_access.current().share_paths:
        return text
    for path, label in sorted(known_paths().items(), key=lambda item: len(item[0]), reverse=True):
        text = _loose(path).sub(lambda _m, label=label: label, text)
    for name, label in sorted(known_names().items(), key=lambda item: len(item[0]), reverse=True):
        text = re.sub(re.escape(name), lambda _m, label=label: label, text, flags=re.IGNORECASE)
    if _PATH_LEFT_OVER.search(text):
        return "The details are withheld because they contain a file path" + (f" (finding {code})." if code else ".")
    return text


def reset_call_context() -> None:
    _known_paths.set({})
    _known_names.set({})


def known_paths() -> dict:
    value = _known_paths.get()
    if value is None:
        value = {}
        _known_paths.set(value)
    return value


def known_names() -> dict:
    value = _known_names.get()
    if value is None:
        value = {}
        _known_names.set(value)
    return value


def note_path(path: str | None, label: str | None = None) -> None:
    """Remember a real path of this call; its text becomes ``label`` (default: the file name)."""
    if path:
        known_paths()[str(path)] = label or Path(str(path)).name or "file"


def note_name(filename: str | None, label: str | None) -> None:
    """Remember a real file name and the label that stands for it while real names are hidden."""
    if filename and label and filename != label:
        known_names()[str(filename)] = label

REF_PATTERN = re.compile(r"^f_[0-9a-f]{20}$")
MAX_REFS = 20_000
MEMO_SECONDS = 600
MEMO_LIMIT = 400

_SECRET = secrets.token_bytes(16)
_lock = threading.Lock()
_refs: "OrderedDict[str, str]" = OrderedDict()
_memo: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
# For network files, which memo entry belongs to a path: they are found by path alone before an approval.
_path_memo: dict[tuple[str, str], tuple] = {}


def reset_for_tests() -> None:
    with _lock:
        _refs.clear()
        _memo.clear()
        _path_memo.clear()


def make_ref(path: str, canonical: str | None = None) -> str:
    """The opaque reference of a file; one file has one reference, however it was named (``canonical`` is unused)."""
    digest = hmac.new(_SECRET, path_key(path).encode("utf-8", "replace"), hashlib.sha256)
    ref = "f_" + digest.hexdigest()[:20]
    with _lock:
        _refs[ref] = path
        _refs.move_to_end(ref)
        while len(_refs) > MAX_REFS:
            _refs.popitem(last=False)
    return ref


def neutral_order_key() -> str:
    """A process-lifetime key for ordering files by something that is not their name."""
    return hmac.new(_SECRET, b"neutral-order", hashlib.sha256).hexdigest()


def resolve_ref(ref: str) -> str:
    with _lock:
        path = _refs.get(ref)
    if path is None:
        raise ToolInputError(
            f"Unknown file_ref '{ref}'. References come from search_indexed_files, last until CellXplorer "
            f"restarts and only the most recent {MAX_REFS} are remembered; search again to get a fresh one."
        )
    return path


def is_network_path(path: str) -> bool:
    """Whether a path names a network location, in any slash spelling (backslashes, slashes or a mix).

    Decided by text on the normalised path; nothing is opened. Deliberately the text-only UNC check
    of the shared ``network_paths`` helper: a mapped drive is not refused here, as before.
    """
    return network_paths.is_unc_path(path)


_is_unc = is_network_path


UNC_REFUSAL = (
    "Network (UNC) paths are only read when they lie inside a folder of the file index, which the "
    "scientist chooses. Add the folder with add_index_folder (the scientist is asked) and use the file_ref "
    "values from search_indexed_files, or give a path inside that folder."
)


def in_index_folder(db: Session, path: str) -> bool:
    """Whether ``path`` lies inside an enabled folder of the file index; decided by text only."""
    from . import import_search_index

    key = path_key(path)
    for root in import_search_index.load_config(db)["roots"]:
        if not root.get("enabled", True):
            continue
        base = path_key(root["path"]).rstrip("\\/")
        if base and (key == base or key.startswith(base + "\\") or key.startswith(base + "/")):
            return True
    return False


def to_paths(db: Session, items: list[str], *, before_approval: bool = False) -> list[str]:
    """Normalised file paths for a mix of ``file_ref`` values and paths, without duplicates.

    Each file must exist and be a supported source. A network path is accepted only inside a folder
    of the file index (text comparison, nothing is opened) and, before an approval, is not looked at
    at all: the handler checks it once the scientist agreed.
    """
    from . import parsing

    paths: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        is_ref = bool(REF_PATTERN.match(text))
        raw = resolve_ref(text) if is_ref else text
        if not os.path.isabs(raw) and not _is_unc(raw):
            raise ToolInputError("Give absolute file paths (or file_ref values from search_indexed_files).")
        path = ntpath.normpath(raw.replace("/", chr(92))) if is_network_path(raw) else str(Path(raw))
        candidate = Path(path)
        note_path(path)
        if is_network_path(path) and not in_index_folder(db, path):
            raise ToolInputError(UNC_REFUSAL)
        if not (before_approval and _is_unc(path)) and not candidate.is_file():
            raise ToolInputError(
                "The file does not exist or is not a file." if is_ref else f"'{candidate.name}' does not exist or is not a file."
            )
        if not parsing.source_filename_allowed(candidate.name):
            raise ToolInputError(f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {candidate.name}")
        if path.casefold() not in seen:
            seen.add(path.casefold())
            paths.append(path)
    return paths


ONLINE_ONLY_ADVICE = (
    "Ask the scientist to download the file(s) first (in File Explorer: Always keep on this device) or to turn on "
    "Download without asking in CellXplorer's Settings → File search, then call again."
)


def refuse_online_only(db: Session, paths: list[str], *, before_approval: bool = False, action: str = "importing") -> None:
    """Spec 131 E: refuse online-only (OneDrive/SharePoint) files before anything reads them.

    Reading such a file downloads it, so unless **Download without asking** is on the call is refused
    with the total size to download. Only a stat is made (it never downloads). A network file is not
    looked at (review round 6, L4): placeholders are local OneDrive/SharePoint files, and a stat of a
    share could wait on it.
    The first file is named as the assistant may see it.
    """
    waiting: list[tuple[str, int]] = []
    for path in paths:
        if is_network_path(path) or network_paths.is_network_path(path):
            continue
        try:
            info = os.stat(path)
        except OSError:
            continue
        if cloud_files.stat_cloud_only(info):
            waiting.append((path, int(info.st_size)))
    if not waiting or cloud_files.auto_download_enabled(db):
        return
    access = mcp_access.current()
    first_path = waiting[0][0]
    real = Path(first_path).name
    shown = file_label(access, first_path, real) or real
    note_name(real, shown)
    note_path(first_path, shown)
    total = cloud_files.format_download_size(sum(size for _path, size in waiting))
    who = f"'{shown}' is" if len(waiting) == 1 else f"'{shown}' and {len(waiting) - 1} more file(s) are"
    raise ToolInputError(
        f"{who} stored online only (OneDrive or SharePoint, {total} to download). {action.capitalize()} would "
        f"download {'it' if len(waiting) == 1 else 'them'} to this computer, so nothing was done. {ONLINE_ONLY_ADVICE}"
    )


def _stat_key(path: str, read_mode: str) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (path, info.st_size, info.st_mtime_ns, read_mode)


def _lookup_key(path: str, read_mode: str, *, before_approval: bool) -> tuple | None:
    """The memo key of a file. Before an approval a network file is found by its path alone (no stat)."""
    if before_approval and is_network_path(path):
        return _path_memo.get((path.casefold(), read_mode))
    return _stat_key(path, read_mode)


def memoised(paths: list[str], read_mode: str = "safe") -> bool:
    """True when every path has a recent inspection in the memo (a check tool already read it).

    Nothing is touched: a network file is looked up by its path only, so a file that changed since the
    check is noticed by the handler, which compares its findings with those the card showed.
    """
    now = time.monotonic()
    with _lock:
        for path in paths:
            key = _lookup_key(path, read_mode, before_approval=True)
            hit = _memo.get(key) if key else None
            if hit is None or now - hit[0] >= MEMO_SECONDS:
                return False
    return True


def _fresh_matches(db: Session, previews: list[dict], read_mode: str) -> None:
    """Only the file's identity is memoised; whether it is already in the library is asked every time."""
    try:
        snapshot = import_inspection.build_identity_snapshot(db)
        for preview in previews:
            inspection = preview.get("inspection") or {}
            try:
                meta = import_inspection.cached_header_metadata(
                    inspection["hash"], int(inspection["size"]), int(inspection["mtime_ns"]),
                    **({"read_mode": read_mode} if read_mode != "safe" else {}),
                )
            except (KeyError, TypeError, ValueError):
                meta = None
            preview["import_match"] = import_inspection.match_import(
                snapshot, inspection.get("hash"), preview.get("filename"), meta if isinstance(meta, dict) else {}
            )
    except Exception:  # a stale answer is not worse than none, but never fail the check for it
        pass


def inspect(
    db: Session,
    paths: list[str],
    read_mode: str = "safe",
    *,
    memo_only: bool = False,
    keep_copies: bool = False,
) -> tuple[dict[str, dict], dict[str, dict]]:
    """``(previews by path, failures by path)`` through the app's import inspection.

    A recent result is reused for the file's identity; its library match is computed again. With
    ``memo_only`` nothing is read: a file without a recent result is simply absent from both.
    ``keep_copies`` keeps network inspection copies for an import that follows (Spec 128.2 P4).
    """
    from ..routers import files

    previews: dict[str, dict] = {}
    failures: dict[str, dict] = {}
    todo: list[str] = []
    reused: list[dict] = []
    now = time.monotonic()
    with _lock:
        for path in paths:
            key = _lookup_key(path, read_mode, before_approval=memo_only)
            hit = _memo.get(key) if key else None
            if hit is not None and now - hit[0] < MEMO_SECONDS:
                previews[path] = dict(hit[1])
                reused.append(previews[path])
            else:
                todo.append(path)
    if reused:
        _fresh_matches(db, reused, read_mode)
    if todo and not memo_only:
        try:
            result = files.inspect_import_paths(
                files.ImportPathInspectRequest(paths=todo, read_mode=read_mode, keep_copies=keep_copies), db,
            )
        except HTTPException as error:
            detail = error.detail
            raise ToolInputError(clean_text(str(detail.get("message") if isinstance(detail, dict) else detail))) from None
        for preview in result["files"]:
            path = preview["source_path"]
            previews[path] = preview
            key = _stat_key(path, read_mode)
            if key:
                with _lock:
                    _memo[key] = (time.monotonic(), dict(preview))
                    _path_memo[(path.casefold(), read_mode)] = key
                    while len(_memo) > MEMO_LIMIT:
                        evicted, _ = _memo.popitem(last=False)
                        for name in [n for n, value in _path_memo.items() if value == evicted]:
                            del _path_memo[name]  # the path index is pruned with the memo it points into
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


def file_label(access: "mcp_access.Access", path: str | None, filename: str | None, ext: str | None = None) -> str | None:
    """A file's name for the assistant: "File <id>.ext" while real names are hidden and paths are not shared.

    The id is the start of the file's ``file_ref`` hash, so one file keeps one label in every tool.
    """
    if filename is None or not access.hide_names or access.share_paths:
        return filename
    suffix = str(ext or "").lower().lstrip(".") or os.path.splitext(filename)[1].lstrip(".").lower()
    ident = make_ref(path or filename)[2:14]  # 12 hex digits: labels of different files do not collide
    return f"File {ident}.{suffix}" if suffix else f"File {ident}"


def public_file(preview: dict, read_mode: str, ref: str | None = None) -> dict:
    """What the assistant may read about an inspected file; barcodes, remarks and device info never."""
    access = mcp_access.current()
    match = preview.get("import_match")
    real_name = preview.get("filename")
    shown = file_label(access, preview.get("source_path"), real_name, preview.get("ext"))
    note_name(real_name, shown)
    note_path(preview.get("source_path"), shown)
    row: dict[str, Any] = {
        "filename": shown,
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
        cell = {"id": match.get("cell_id"), "name": access.display("cell", match.get("cell_id") or 0, match.get("cell_name"))}
        if not access.cell_ok(match.get("cell_id") or 0):
            cell = {"id": None, "name": None}  # out of the shared folders: indistinguishable from "no such cell"
        if match.get("kind") == "exact_duplicate":
            row["already_imported"] = cell
            if cell["id"] is None:
                row["imported_note"] = "Already imported, in a cell the assistant cannot see; importing it again would be refused."
        else:
            row["possible_update"] = {**cell, "matched_on": match.get("matched_on")}
    if access.share_channel:
        row["channel"] = preview.get("channel") or None
    if access.share_paths:
        row["path"] = preview.get("source_path")
        row["checksum"] = preview.get("hash")
    return row
