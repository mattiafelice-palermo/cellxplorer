"""Electrolyte Desk ``cellxplorer://new-analysis`` links (Spec 139).

A link comes from a web page, so everything in it is untrusted. This module decodes it within fixed
limits, matches its cells to the library, and looks for the remaining files in the folders the user
has already given CellXplorer. It imports, creates and downloads nothing; the dialog does that after
the user confirms, through the ordinary import and analysis routes.
"""
from __future__ import annotations

import base64
import binascii
import json
import ntpath
import os
import re
import stat as stat_module
import threading
import time
import unicodedata
import zlib
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import AppSetting, Cell, CellFolderWatch, SourceFile
from . import cloud_files
from .import_search_catalog import path_key
from .source_paths import source_io_path
from .source_registration import cell_owned_sources

MAX_LINK_CHARS = 32_768
MAX_JSON_BYTES = 1024 * 1024
MAX_CELLS = 200
MAX_FOLDERS = 64
MAX_PATH_CHARS = 1024
MAX_PATH_PARTS = 32
# How many of the last names of ``path`` may help to find a file.
PATH_TAIL_PARTS = 4
MAX_HEADER_READS = 4

FOLDER_ANSWER_SECONDS = 4.0
LOCATE_SECONDS = 12.0
LOCATE_THREADS = 12
MAX_WAITING_FOLDERS = 32

FOLDER_KEY = "electrolyte_desk_folder"
SCHEMES = frozenset({"cellxplorer", "cellxplorer-beta", "cellxplorer-alpha"})

IN_LIBRARY = "in_library"
WILL_IMPORT = "will_import"
ONLINE_ONLY = "online_only"
NOT_FOUND = "not_found"
AMBIGUOUS = "ambiguous"
SEARCHING = "searching"

DAMAGED_LINK = "This link is damaged or incomplete. Open it again from Electrolyte Desk."
NEWER_LINK = "This link needs a newer CellXplorer."
UNSAFE_PATH = "The link gives a file path that cannot be used."

Identity = tuple[int, int, int, int, int]


class DeskLinkError(ValueError):
    """A link that cannot be used; the message is shown to the user."""


# ------------------------------------------------------------------ decoding


@dataclass(frozen=True)
class LinkCell:
    sample: str
    formulation: str | None
    batch: str | None
    file: str
    rel: tuple[str, ...] | None
    # The last names of the Desk's own path, longest first. Never a full path.
    tails: tuple[tuple[str, ...], ...]
    identity: Identity
    unsafe: bool = False


@dataclass(frozen=True)
class DeskRequest:
    name: str
    cells: tuple[LinkCell, ...]


_BASE64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}\Z")
_FORBIDDEN = re.compile(r'[<>:"|?*\x00-\x1f]')
_DEVICE_NAMES = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])\Z", re.IGNORECASE)


def _payload(link: str) -> bytes:
    if not isinstance(link, str) or not link or len(link) > MAX_LINK_CHARS:
        raise DeskLinkError(DAMAGED_LINK)
    try:
        parts = urlsplit(link)
        query = parse_qs(parts.query, keep_blank_values=True, max_num_fields=16)
    except ValueError:
        raise DeskLinkError(DAMAGED_LINK) from None
    if parts.scheme.lower() not in SCHEMES or parts.netloc.lower() != "new-analysis" or parts.path not in ("", "/"):
        raise DeskLinkError("This is not a link to a new analysis.")
    if any(len(query.get(key, ())) > 1 for key in ("v", "z", "d")) or "v" not in query:
        raise DeskLinkError(DAMAGED_LINK)
    if query["v"][0] != "1":
        raise DeskLinkError(NEWER_LINK)
    if ("z" in query) == ("d" in query):
        raise DeskLinkError(DAMAGED_LINK)
    text = query["z" if "z" in query else "d"][0]
    if not _BASE64URL.match(text):
        raise DeskLinkError(DAMAGED_LINK)
    text = text.rstrip("=")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise DeskLinkError(DAMAGED_LINK) from None
    if "d" in query:
        return data
    stream = zlib.decompressobj(-15)
    try:
        # The limit holds while decompressing, so a small link cannot fill the memory.
        plain = stream.decompress(data, MAX_JSON_BYTES + 1)
    except zlib.error:
        raise DeskLinkError(DAMAGED_LINK) from None
    if len(plain) > MAX_JSON_BYTES or not stream.eof or stream.unused_data:
        raise DeskLinkError(DAMAGED_LINK)
    return plain


def _clean(text: str) -> str:
    """Without control, text-direction and other invisible format characters."""
    kept = "".join(" " if c in "\t\r\n" else c for c in text
                   if c in "\t\r\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    return " ".join(kept.split())


def _text(value: object, limit: int, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise DeskLinkError(DAMAGED_LINK)
    return _clean(value) or None


def safe_part(part: str) -> bool:
    """One folder or file name Windows would keep exactly as written, inside its folder."""
    return (
        0 < len(part) <= 255
        and not part.endswith((".", " "))
        and not part.startswith(" ")
        and not _FORBIDDEN.search(part)
        and not _DEVICE_NAMES.match(part.split(".", 1)[0].rstrip())
        and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in part)
    )


def safe_parts(value: str) -> tuple[str, ...] | None:
    """A relative path as names, or ``None`` when it is absolute, climbs or is not a plain path."""
    if not value or len(value) > MAX_PATH_CHARS:
        return None
    parts = tuple(value.replace("\\", "/").split("/"))
    return parts if len(parts) <= MAX_PATH_PARTS and all(safe_part(part) for part in parts) else None


def _identity(value: object) -> Identity:
    if not isinstance(value, dict):
        raise DeskLinkError(DAMAGED_LINK)
    _text(value.get("server"), 200, optional=True)
    numbers = tuple(value.get(key) for key in ("devType", "devID", "unit", "channel", "test"))
    if any(type(number) is not int or not 0 <= number < 2**53 for number in numbers):
        raise DeskLinkError(DAMAGED_LINK)
    return numbers  # type: ignore[return-value]


def _cell(value: object) -> LinkCell:
    if not isinstance(value, dict):
        raise DeskLinkError(DAMAGED_LINK)
    file, path, rel = value.get("file"), value.get("path"), value.get("rel")
    if not isinstance(file, str) or not isinstance(path, str) or not (rel is None or isinstance(rel, str)):
        raise DeskLinkError(DAMAGED_LINK)
    if max(len(file), len(path), len(rel or "")) > 4 * MAX_PATH_CHARS:
        raise DeskLinkError(DAMAGED_LINK)
    _text(value.get("started"), 40, optional=True)
    shown_file = _clean(file)[:255] or "Unnamed file"
    details = dict(
        sample=_text(value.get("sample"), 255, optional=True) or os.path.splitext(shown_file)[0],
        formulation=_text(value.get("formulation"), 100, optional=True),
        batch=_text(value.get("batch"), 100, optional=True),
        identity=_identity(value.get("cycler")),
    )
    rel_parts = safe_parts(rel) if rel is not None else None
    usable = (
        safe_part(file) and "/" not in file and "\\" not in file
        and file.casefold().endswith(".ndax")
        and (rel is None or (rel_parts is not None and rel_parts[-1].casefold() == file.casefold()))
    )
    if not usable:
        return LinkCell(file=shown_file, rel=None, tails=(), unsafe=True, **details)
    names = path.replace("\\", "/").split("/")[-PATH_TAIL_PARTS:]
    tails: list[tuple[str, ...]] = []
    if names[-1].casefold() == file.casefold():
        for count in range(1, len(names) + 1):
            if not safe_part(names[-count]):
                break
            tails.insert(0, tuple(names[-count:]))
    return LinkCell(file=file, rel=rel_parts, tails=tuple(tails), **details)


def decode_link(link: str) -> DeskRequest:
    try:
        document = json.loads(_payload(link).decode("utf-8"))
    except DeskLinkError:
        raise
    except (ValueError, RecursionError):
        raise DeskLinkError(DAMAGED_LINK) from None
    if not isinstance(document, dict) or "v" not in document:
        raise DeskLinkError(DAMAGED_LINK)
    if type(document["v"]) is not int or document["v"] != 1:
        raise DeskLinkError(NEWER_LINK)
    if document.get("source") != "electrolyte-desk":
        raise DeskLinkError(DAMAGED_LINK)
    cells = document.get("cells")
    if not isinstance(cells, list) or not cells:
        raise DeskLinkError("This link has no cells.")
    if len(cells) > MAX_CELLS:
        raise DeskLinkError(f"This link has {len(cells)} cells. A link can open at most {MAX_CELLS}.")
    return DeskRequest(name=_text(document.get("name"), 200) or "", cells=tuple(_cell(cell) for cell in cells))


# ------------------------------------------------------------------- results


@dataclass
class CellResult:
    cell: LinkCell
    status: str = SEARCHING
    reason: str | None = None
    cell_id: int | None = None
    cell_name: str | None = None
    path: str | None = None
    size: int | None = None
    new_cell_name: str | None = None

    def as_dict(self, index: int) -> dict:
        return {
            "index": index,
            "sample": self.cell.sample,
            "formulation": self.cell.formulation,
            "batch": self.cell.batch,
            "file": self.cell.file,
            "status": self.status,
            "reason": self.reason,
            "cell_id": self.cell_id,
            "cell_name": self.cell_name,
            "path": self.path,
            "size": self.size,
            "new_cell_name": self.new_cell_name,
        }


def _ends_with(path: str, parts: tuple[str, ...]) -> bool:
    names = path.replace("\\", "/").casefold().split("/")
    return names[-len(parts):] == [part.casefold() for part in parts]


_IDENTITY_FIELDS = tuple(f"TestInfo.TestInfo.{name}" for name in ("DevType", "DevID", "UnitID", "ChlID", "TestID"))


def _recorded_identity(values) -> Identity | None:
    try:
        return tuple(int(str(value).strip()) for value in values)  # type: ignore[return-value]
    except ValueError:
        return None


def _quoted_names(names: list[str]) -> str:
    shown = ", ".join(f"“{name}”" for name in names[:3])
    return shown + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def match_library(db: Session, cells: tuple[LinkCell, ...]) -> list[CellResult]:
    """Step 1: the Cells that already hold the files, from the database alone."""
    results = [CellResult(cell) for cell in cells]
    wanted: dict[str, list[CellResult]] = {}
    for result in results:
        if result.cell.unsafe:
            result.status, result.reason = NOT_FOUND, UNSAFE_PATH
        else:
            wanted.setdefault(result.cell.file.casefold(), []).append(result)
    if not wanted:
        return results
    sources: dict[int, tuple[str, str, int, str, bool]] = {}
    for source_id, path, filename, cell_id, cell_name, archived in cell_owned_sources(
        db, SourceFile.id, SourceFile.path, SourceFile.filename, Cell.id, Cell.name, Cell.archived
    ):
        name = ntpath.basename(path.replace("/", "\\")).casefold()
        if name not in wanted:
            name = filename.casefold()
        if name in wanted:
            sources[source_id] = (name, path, cell_id, cell_name, bool(archived))
    if not sources:
        return results
    # Only the five recorded numbers leave the large header document.
    recorded = {}
    ids = list(sources)
    for start in range(0, len(ids), 500):
        for source_id, *values in db.query(
            SourceFile.id, *(func.json_extract(SourceFile.header_meta, f'$."{key}"') for key in _IDENTITY_FIELDS)
        ).filter(SourceFile.id.in_(ids[start:start + 500])):
            recorded[source_id] = _recorded_identity(values)
    by_name: dict[str, list[tuple]] = {}
    for source_id, (name, path, cell_id, cell_name, archived) in sources.items():
        by_name.setdefault(name, []).append((path, cell_id, cell_name, archived, recorded.get(source_id)))
    for name, found in by_name.items():
        for result in wanted[name]:
            _match_one(result, found)
    return results


def _match_one(result: CellResult, sources: list[tuple]) -> None:
    link = result.cell
    same_path = [row for row in sources if link.rel is not None and _ends_with(row[0], link.rel)]
    same_test = [row for row in sources if row[4] == link.identity]
    matches = [row for row in same_path if row[4] in (None, link.identity)] or same_test
    if not matches:
        if same_path:
            result.status = NOT_FOUND
            result.reason = f"The Cell with this file, {_quoted_names([same_path[0][2]])}, records another test."
        return
    cells = {row[1]: row for row in matches}
    if len(cells) > 1:
        cells = {row[1]: row for row in matches if row[4] == link.identity} or cells
    if len(cells) > 1:
        result.status = AMBIGUOUS
        result.reason = f"Several Cells hold this file: {_quoted_names(sorted(row[2] for row in cells.values()))}."
        return
    _path, cell_id, cell_name, archived, _recorded = next(iter(cells.values()))
    if archived:
        result.status = NOT_FOUND
        result.reason = f"Its Cell {_quoted_names([cell_name])} is archived. Restore it to use it."
        return
    result.status, result.cell_id, result.cell_name = IN_LIBRARY, cell_id, cell_name


# -------------------------------------------------------------- known folders


def desk_folder(db: Session) -> str | None:
    row = db.get(AppSetting, FOLDER_KEY)
    return row.value if row is not None and row.value else None


def set_desk_folder(db: Session, value: str | None) -> str | None:
    folder = (value or "").strip().strip('"').strip()
    if folder:
        if len(folder) > MAX_PATH_CHARS or "\0" in folder:
            raise DeskLinkError("This folder path is too long.")
        folder = ntpath.normpath(folder) if os.name == "nt" else os.path.normpath(folder)
        if not os.path.isabs(folder) or (os.name == "nt" and not ntpath.splitdrive(folder)[0]):
            raise DeskLinkError("Give the full path of the folder, with a drive or a network name.")
    row = db.get(AppSetting, FOLDER_KEY)
    if row is None:
        db.add(AppSetting(key=FOLDER_KEY, value=folder or None))
    else:
        row.value = folder or None
    db.commit()
    return folder or None


@dataclass(frozen=True)
class KnownFolder:
    path: str
    # Folders the user gave for finding files; a tracked folder that is gone is not worth a message.
    reported: bool = True


def known_folders(db: Session, search_config: dict) -> list[KnownFolder]:
    folders = [KnownFolder(path) for path in [desk_folder(db)] if path]
    folders += [KnownFolder(root["path"]) for root in search_config["roots"] if root.get("enabled", True)]
    folders += [
        KnownFolder(path, reported=False)
        for (path,) in db.query(CellFolderWatch.folder_path).filter(CellFolderWatch.enabled.is_(True)).distinct()
    ]
    unique: dict[str, KnownFolder] = {}
    for folder in folders:
        unique.setdefault(path_key(folder.path), folder)
    return list(unique.values())[:MAX_FOLDERS]


def _is_folder(path: str) -> bool:
    return os.path.isdir(source_io_path(path))


_waiting: dict[str, "_FolderQuestion"] = {}
_waiting_lock = threading.Lock()


@dataclass
class _FolderQuestion:
    done: threading.Event = field(default_factory=threading.Event)
    answer: bool = False


def _ask_folder(folder: KnownFolder) -> _FolderQuestion | None:
    """Ask on a daemon thread: an unreachable share can hold a call for 40 seconds.

    A folder still being asked shares that question, so repeated tries never pile up.
    """
    key = path_key(folder.path)
    with _waiting_lock:
        if key in _waiting:
            return _waiting[key]
        if len(_waiting) >= MAX_WAITING_FOLDERS:
            return None
        question = _waiting[key] = _FolderQuestion()

    def run() -> None:
        try:
            question.answer = _is_folder(folder.path)
        except (OSError, ValueError):
            question.answer = False
        finally:
            with _waiting_lock:
                _waiting.pop(key, None)
            question.done.set()

    try:
        threading.Thread(target=run, name="desk-folder-check", daemon=True).start()
    except RuntimeError:
        with _waiting_lock:
            _waiting.pop(key, None)
        return None
    return question


def answering_folders(folders: list[KnownFolder], seconds: float) -> tuple[list[KnownFolder], list[KnownFolder]]:
    deadline = time.monotonic() + seconds
    answered, silent = [], []
    # Whole batches, so more folders than slots are still all asked.
    for start in range(0, len(folders), MAX_WAITING_FOLDERS):
        asked = [(folder, _ask_folder(folder)) for folder in folders[start:start + MAX_WAITING_FOLDERS]]
        for folder, question in asked:
            ok = question is not None and question.done.wait(max(0.0, deadline - time.monotonic())) and question.answer
            (answered if ok else silent).append(folder)
    return answered, silent


# ------------------------------------------------------------ finding a file


@dataclass(frozen=True)
class FoundFile:
    path: str
    size: int
    mtime_ns: int
    online_only: bool


def join_inside(folder: str, parts: tuple[str, ...]) -> list[str]:
    """``parts`` below ``folder``; names the folder's end repeats are used once, first."""
    base = folder.replace("\\", "/").rstrip("/").split("/")
    shared = [
        count for count in range(min(len(parts) - 1, len(base)), 0, -1)
        if [name.casefold() for name in base[-count:]] == [name.casefold() for name in parts[:count]]
    ]
    joined = []
    inside = path_key(folder).rstrip("\\/")
    for skip in [*shared, 0]:
        path = os.path.join(folder, *parts[skip:])
        if path_key(path).startswith((inside + "\\", inside + "/")):
            joined.append(path)
    return joined


def _look(path: str) -> FoundFile | None:
    try:
        info = os.stat(source_io_path(path))
    except (OSError, ValueError):
        return None
    if not stat_module.S_ISREG(info.st_mode):
        return None
    return FoundFile(path, info.st_size, info.st_mtime_ns, cloud_files.stat_cloud_only(info))


def _header_identity(path: str) -> Identity | None:
    from . import parsing

    try:
        raw = parsing.read_header_metadata(Path(path), include_protocol=False).get("raw") or {}
    except Exception:
        return None  # an unreadable header proves nothing; the file is not used
    return _recorded_identity(raw.get(key) for key in _IDENTITY_FIELDS)


def find_file(cell: LinkCell, folders: list[KnownFolder], indexed: list[str]) -> tuple[FoundFile | None, str, str | None]:
    """``(file, status, reason)`` for one cell; runs on a worker thread and never opens an online-only file."""
    tried: set[str] = set()

    def look(paths):
        for path in paths:
            key = path_key(path)
            if key not in tried:
                tried.add(key)
                found = _look(path)
                if found is not None:
                    yield found

    if cell.rel is not None:
        for folder in folders:
            for found in look(join_inside(folder.path, cell.rel)):
                return found, ONLINE_ONLY if found.online_only else WILL_IMPORT, None
    # By name only: the same name and test, or nothing. A copy with the same size and time is one file.
    named = {}
    for folder in folders:
        for tail in cell.tails:
            for found in look(join_inside(folder.path, tail)):
                named.setdefault((found.size, found.mtime_ns), found)
    for found in look(indexed):
        named.setdefault((found.size, found.mtime_ns), found)
    if not named:
        return None, NOT_FOUND, None
    readable = [found for found in named.values() if not found.online_only]
    if not readable:
        return None, NOT_FOUND, "A file with this name is online only, so its test could not be compared."
    if len(readable) > MAX_HEADER_READS:
        return None, AMBIGUOUS, f"{len(readable)} different files have this name."
    same = [found for found in readable if _header_identity(found.path) == cell.identity]
    if len(same) > 1:
        return None, AMBIGUOUS, f"{len(same)} different files have this name and test."
    if not same:
        return None, NOT_FOUND, "A file with this name records another test."
    return same[0], WILL_IMPORT, None


def indexed_paths(search_config: dict, names: set[str], folders: list[KnownFolder]) -> dict[str, list[str]]:
    """Files of these names the search catalog knows, inside folders that answered. Local database only."""
    roots = [root["id"] for root in search_config["roots"] if root.get("enabled", True)]
    if not roots or not names or not folders:
        return {}
    from .import_search_index import get_indexer

    inside = tuple(path_key(folder.path).rstrip("\\/") + "\\" for folder in folders)
    found: dict[str, list[str]] = {}
    wanted = sorted(names)
    with get_indexer().catalog.connect() as catalog:
        for name, path in catalog.execute(
            f"SELECT e.name_fold, e.path FROM entries e WHERE e.name_fold IN ({','.join('?' * len(wanted))}) "
            "AND EXISTS (SELECT 1 FROM memberships m WHERE m.canonical=e.canonical "
            f"AND m.root_id IN ({','.join('?' * len(roots))})) ORDER BY e.name_fold, e.canonical",
            [*wanted, *roots],
        ):
            if path_key(path).startswith(inside):
                found.setdefault(name, []).append(path)
    return found


def _missing_reason(folders: list[KnownFolder], silent: list[KnownFolder]) -> str:
    if not folders:
        return "There is no folder to look in yet."
    unheard = [folder.path for folder in silent if folder.reported]
    if unheard:
        return f"This folder did not answer: {unheard[0]}" + (f" (and {len(unheard) - 1} more)" if len(unheard) > 1 else "")
    return "Not in the folders CellXplorer knows."


def locate_files(db: Session, results: list[CellResult], search_config: dict) -> list[KnownFolder]:
    """Step 2, for the cells the library does not have. Returns the folders that did not answer."""
    open_results = [result for result in results if result.status == SEARCHING]
    if not open_results:
        return []
    deadline = time.monotonic() + LOCATE_SECONDS
    folders = known_folders(db, search_config)
    allow_download = cloud_files.auto_download_enabled(db)
    # The disk may keep this call for seconds; no database transaction stays open meanwhile.
    db.rollback()
    answered, silent = answering_folders(folders, FOLDER_ANSWER_SECONDS)
    indexed = indexed_paths(search_config, {result.cell.file.casefold() for result in open_results}, answered)
    outcomes: dict[int, tuple] = {}
    if answered:
        queue = deque(enumerate(open_results))
        stop = threading.Event()

        def work() -> None:
            while not stop.is_set():
                try:
                    number, result = queue.popleft()
                except IndexError:
                    return
                try:
                    outcomes[number] = find_file(
                        result.cell, answered, indexed.get(result.cell.file.casefold(), [])
                    )
                except Exception:
                    outcomes[number] = (None, NOT_FOUND, "This file could not be checked.")

        threads = [
            threading.Thread(target=work, name="desk-file-check", daemon=True)
            for _ in range(min(LOCATE_THREADS, len(open_results)))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        stop.set()
    missing = _missing_reason(folders, silent)
    for number, result in enumerate(open_results):
        if answered and number not in outcomes:
            result.status, result.reason = NOT_FOUND, "Looking for this file took too long. Check again."
            continue
        found, status, reason = outcomes.get(number, (None, NOT_FOUND, None))
        result.status = WILL_IMPORT if status == ONLINE_ONLY and allow_download else status
        result.reason = reason or (missing if status == NOT_FOUND else None)
        if found is not None:
            result.path, result.size = found.path, found.size
    return [folder for folder in silent if folder.reported]


def name_new_cells(db: Session, results: list[CellResult]) -> None:
    """The names of the Cells an import would create, numbered where a Cell already has the name."""
    new = [result for result in results if result.path]
    if not new:
        return
    taken = {name for (name,) in db.query(Cell.name)}
    named: dict[str, str] = {}
    for result in new:
        key = path_key(result.path)
        if key not in named:
            base = os.path.splitext(ntpath.basename(result.path.replace("/", "\\")))[0]
            name, number = base, 2
            while name in taken:
                name, number = f"{base} ({number})", number + 1
            taken.add(name)
            named[key] = name
        result.new_cell_name = named[key]
