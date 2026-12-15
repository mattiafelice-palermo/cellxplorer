"""What an AI client may reach and see (Spec 126.14).

Three settings of Settings -> AI connection shape every path from the library to an AI client:

* **Folder scope.** "Whole library" (default) or chosen folders, recursively. In folder scope a
  cell, replicate group or analysis the client may use is one referenced in those folders (the
  members of such a group come with it). Everything else is "not found", for every tool, MCP
  resource, task, background calculation, figure and export.
* **Hide real names.** Cell, group and analysis names that leave CellXplorer towards the client
  are replaced by labels built from the ID ("Cell 17", "Group 3", "Analysis 8"): tool results,
  resource contents, figures, progress messages and the approval text sent to the client. Text the
  assistant wrote itself (titles, plot names, notes) is kept. The app's own screens show real names.
* **Extra fields.** Channel, cell notes and user metadata entries are never returned unless the
  scientist ticks them. Barcodes, remarks and device identifiers are never available.

Settings are stored in ``AppSetting``. ``build(db)`` reads them once per call into an
:class:`Access`; the call's handlers find it through :func:`current`. Outside an AI call
:func:`current` is the unrestricted default, so the app's own routes are unaffected.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Analysis,
    Cell,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    ReplicateGroup,
    ReplicateGroupCell,
)
from ..models import AppSetting

SCOPE_KEY = "mcp.scope.folders"
HIDE_NAMES_KEY = "mcp.hide_names"
SHARE_KEYS = {
    "channel": "mcp.share.channel",
    "notes": "mcp.share.notes",
    "user_metadata": "mcp.share.metadata",
    "paths": "mcp.share.paths",
}
SHARE_LABELS = {
    "channel": "Instrument channel of each source",
    "notes": "Cell notes",
    "user_metadata": "User metadata entries",
    "paths": "File paths and checksums",
}

# Result keys whose values are protocol words, never names.
_STRUCTURAL_KEYS = frozenset(
    {
        "kind", "family", "state", "tool", "category", "type", "mimeType", "format", "quantity", "status", "uri",
        # Shared file paths and checksums are never rewritten (Spec 126.17); they are only present when ticked.
        "path", "checksum", "file_ref",
    }
)
# Argument fields whose text is the assistant's own and is kept as written.
_ASSISTANT_RESULT_KEYS = frozenset({"title", "plot_name", "subtitle", "note", "comment"})
_ASSISTANT_TEXT_FIELDS = frozenset({"title", "name", "plot_name", "subtitle", "text", "note", "comment", "label"})

# Tool input fields that name a library object, by what they name. A new tool with another
# spelling fails ``test_every_id_field_of_every_tool_is_scoped``.
CELL_FIELDS = ("cell_id", "same_protocol_as_cell", "from_cell_id")
CELL_LIST_FIELDS = ("cell_ids",)
GROUP_FIELDS = ("replicate_group_id",)
GROUP_LIST_FIELDS = ("groups",)
ANALYSIS_FIELDS = ("analysis_id",)
FOLDER_FIELDS = ("folder_id",)
FOLDER_LIST_FIELDS = ("folder_ids",)
SCOPED_ID_FIELDS = frozenset(
    CELL_FIELDS + CELL_LIST_FIELDS + GROUP_FIELDS + GROUP_LIST_FIELDS + ANALYSIS_FIELDS + FOLDER_FIELDS + FOLDER_LIST_FIELDS
)
# Fields that look like IDs but name something other than a library cell, group, analysis or folder.
NON_LIBRARY_ID_FIELDS = frozenset(
    {
        "task_id", "plot_id", "request_id", "segment_id", "series_id", "preset_id", "approval_id", "session_id",
        "call_id", "job_id", "source_id", "source_ids", "root_id",
    }
)


class OutOfScope(Exception):
    """A library object the client may not reach; shown to the client as 'not found'."""


def cell_label(cell_id: int) -> str:
    return f"Cell {cell_id}"


def group_label(group_id: int) -> str:
    return f"Group {group_id}"


def analysis_label(analysis_id: int) -> str:
    return f"Analysis {analysis_id}"


_LABEL = re.compile(r"^(Cell|Group|Analysis) (\d{1,12})$")


def parse_label(text: str) -> tuple[str, int] | None:
    match = _LABEL.match(text or "")
    return (match.group(1).lower(), int(match.group(2))) if match else None


# ----------------------------------------------------------------- settings


def _get(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if value is None:
        if row is not None:
            db.delete(row)
            db.flush()
        return
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.flush()  # later reads in the same change (and the activity messages) must see it


def _settings_values(db: Session) -> dict[str, str]:
    """Every ``mcp.*`` access setting in one query (Spec 138.4 M6). Writes flush, so it sees them."""
    keys = [SCOPE_KEY, HIDE_NAMES_KEY, *SHARE_KEYS.values()]
    return {key: value for key, value in db.execute(select(AppSetting.key, AppSetting.value).where(AppSetting.key.in_(keys)))}


def scope_folder_ids(db: Session, values: dict[str, str] | None = None) -> list[int] | None:
    """The chosen folder IDs in the scientist's order, or ``None`` for the whole library."""
    raw = _get(db, SCOPE_KEY) if values is None else values.get(SCOPE_KEY)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [i for i in data if isinstance(i, int) and not isinstance(i, bool)] if isinstance(data, list) else []


def settings_payload(db: Session, *, values: dict[str, str] | None = None, folders: dict | None = None) -> dict:
    """``values`` and ``folders`` (``_folder_parents``), when given, spare their queries (Spec 138.4 M6)."""
    if values is None:
        values = _settings_values(db)
    chosen = scope_folder_ids(db, values)
    if not chosen:
        existing: set[int] = set()
    elif folders is not None:
        existing = {fid for kids in folders.values() for fid in kids}
    else:
        existing = {fid for (fid,) in db.execute(select(Folder.id))}
    return {
        "scope": {
            "mode": "library" if chosen is None else "folders",
            "folder_ids": [i for i in (chosen or []) if i in existing],
        },
        "hide_names": values.get(HIDE_NAMES_KEY) == "1",
        "share": {field_name: values.get(key) == "1" for field_name, key in SHARE_KEYS.items()},
    }


def update_settings(
    db: Session,
    *,
    scope_mode: str | None = None,
    folder_ids: list[int] | None = None,
    hide_names: bool | None = None,
    share: dict[str, bool | None] | None = None,
) -> list[tuple[str, str]]:
    """Apply changes; returns ``(action, message)`` pairs for the activity log. Validates folder IDs."""
    events: list[tuple[str, str]] = []
    before = settings_payload(db)
    if scope_mode is not None or folder_ids is not None:
        mode = scope_mode or before["scope"]["mode"]
        if mode == "library":
            _set(db, SCOPE_KEY, None)
        elif mode == "folders":
            chosen = list(dict.fromkeys(folder_ids if folder_ids is not None else before["scope"]["folder_ids"]))
            if len(chosen) > 200:
                raise ValueError("Choose at most 200 folders.")
            known = {fid for (fid,) in db.execute(select(Folder.id))}
            missing = [i for i in chosen if i not in known]
            if missing:
                raise ValueError(f"No folder with ID {missing[0]}.")
            _set(db, SCOPE_KEY, json.dumps(chosen))
        else:
            raise ValueError("Unknown scope.")
        after = settings_payload(db)["scope"]
        if after != before["scope"]:
            events.append(
                (
                    "mcp_scope_changed",
                    "AI connection: the assistant can see the whole library."
                    if after["mode"] == "library"
                    else f"AI connection: the assistant can see {len(after['folder_ids'])} chosen folder(s).",
                )
            )
    if hide_names is not None and hide_names != before["hide_names"]:
        _set(db, HIDE_NAMES_KEY, "1" if hide_names else "0")
        events.append(
            (
                "mcp_hide_names_changed",
                "AI connection: real names are hidden from the AI provider."
                if hide_names
                else "AI connection: real names are sent to the AI provider.",
            )
        )
    for name, value in (share or {}).items():
        if value is None:
            continue
        if name not in SHARE_KEYS:
            raise ValueError(f"Unknown field '{name}'.")
        if value != before["share"][name]:
            _set(db, SHARE_KEYS[name], "1" if value else "0")
            events.append(
                (
                    "mcp_share_changed",
                    f"AI connection: {SHARE_LABELS[name].lower()} {'may' if value else 'may no longer'} be read by the assistant.",
                )
            )
    return events


# ------------------------------------------------------------------- scope


def _folder_parents(db: Session) -> dict[int | None, list[int]]:
    parents: dict[int | None, list[int]] = {}
    for folder_id, parent_id in db.execute(select(Folder.id, Folder.parent_id)):
        parents.setdefault(parent_id, []).append(folder_id)
    return parents


def folder_closure(db: Session, chosen: Iterable[int], parents: dict | None = None) -> set[int]:
    """The chosen folders and everything below them."""
    if parents is None:
        parents = _folder_parents(db)
    known = {fid for kids in parents.values() for fid in kids}
    found: set[int] = set()
    stack = [i for i in chosen if i in known]
    while stack:
        current = stack.pop()
        if current in found:
            continue
        found.add(current)
        stack.extend(parents.get(current, []))
    return found


@dataclass
class Access:
    restricted: bool = False
    chosen: list[int] = field(default_factory=list)
    folders: frozenset[int] = frozenset()
    cells: frozenset[int] = frozenset()
    groups: frozenset[int] = frozenset()
    analyses: frozenset[int] = frozenset()
    hide_names: bool = False
    share_channel: bool = False
    share_notes: bool = False
    share_metadata: bool = False
    share_paths: bool = False
    # real name -> label, for cells, groups and analyses; only when names are hidden.
    mapping: dict[str, str] = field(default_factory=dict)
    # Assistant-written strings that stay as written.
    keep: tuple[str, ...] = ()
    _regex: "re.Pattern[str] | None" = None

    # ---- scope checks (cheap set lookups)

    def cell_ok(self, cell_id: int) -> bool:
        return not self.restricted or cell_id in self.cells

    def group_ok(self, group_id: int) -> bool:
        return not self.restricted or group_id in self.groups

    def analysis_ok(self, analysis_id: int) -> bool:
        return not self.restricted or analysis_id in self.analyses

    def folder_ok(self, folder_id: int) -> bool:
        return not self.restricted or folder_id in self.folders

    def sample_ok(self, kind: str, sample_id: int) -> bool:
        return self.group_ok(sample_id) if kind in ("group", "replicate_group") else self.cell_ok(sample_id)

    @property
    def default_folder_id(self) -> int | None:
        """Where a new analysis or group goes when the assistant names no folder (folder scope only)."""
        return next((i for i in self.chosen if i in self.folders), None) if self.restricted else None

    # ---- names

    def display(self, kind: str, ident: int, real: str | None) -> str | None:
        """The name to send for a library object: its label when names are hidden."""
        if real is None:
            return None
        if not self.hide_names:
            return real
        return {"cell": cell_label, "group": group_label, "replicate_group": group_label}.get(
            kind, analysis_label
        )(ident)

    def source_name(self, position: int, filename: str | None, ext: str | None = None) -> str | None:
        """A source file's name; "Source N.ext" while real names are hidden (a file name carries the cell's name).

        When the scientist shares file paths the real file name is shared too: it is part of the path (Spec 126.17).
        """
        if filename is None or not self.hide_names or self.share_paths:
            return filename
        suffix = str(ext or "").lower().lstrip(".") or os.path.splitext(filename)[1].lstrip(".").lower()
        return f"Source {position}.{suffix}" if suffix else f"Source {position}"

    def _pattern(self) -> "re.Pattern[str] | None":
        if self._regex is None and self.mapping:
            # A short name without letters ("1", "12") is only ever replaced as a whole value: inside
            # text it would rewrite dates, counts and other numbers.
            names = sorted((n for n in self.mapping if _in_text_ok(n)), key=len, reverse=True)
            if names:
                self._regex = _compile(tuple(names))
        return self._regex

    def scrub_text(self, text: str) -> str:
        """``text`` with every real library name replaced by its label.

        Names are matched on the whole text; a match is left alone only when it lies fully inside a
        string the assistant wrote, so a short assistant string never shields a longer real name.
        """
        if not self.hide_names or not text:
            return text
        exact = self.mapping.get(text)
        if exact is not None:
            return exact
        pattern = self._pattern()
        if pattern is None:
            return text
        spans = _keep_spans(text, tuple(k for k in self.keep if k not in self.mapping))

        def replace(match: "re.Match[str]") -> str:
            name = match.group(0)
            if not any(c.isalpha() for c in name) and _numeric_context(text, match):
                return name
            if any(start <= match.start() and match.end() <= end for start, end in spans):
                return name
            return self.mapping.get(name, name)

        return pattern.sub(replace, text)

    def scrub(self, value: Any, key: str | None = None) -> Any:
        """A copy of a JSON-like value with names replaced; numbers and structural words untouched."""
        if not self.hide_names:
            return value
        if isinstance(value, str):
            if key in _STRUCTURAL_KEYS or _is_machine_key(key):
                return value
            if value in self.keep and (
                key in _ASSISTANT_RESULT_KEYS or (key == "name" and value not in self.mapping)
            ):
                return value  # the assistant's own title or plot name, exactly as written
            return self.scrub_text(value)
        if isinstance(value, dict):
            return {k: self.scrub(v, k if isinstance(k, str) else None) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            if value and isinstance(value[0], (int, float)) and not isinstance(value[0], bool):
                return value  # a numeric array: nothing to rename
            if len(value) > 8 and isinstance(value[0], (list, tuple)) and value[0] and isinstance(value[0][0], (int, float)):
                return value  # a table of numbers (points, pairs)
            return [self.scrub(item, key) for item in value]
        return value


def _is_machine_key(key: str | None) -> bool:
    """Timestamps, ids and versions are never names."""
    return bool(key) and (key in ("id", "ids") or key.endswith(("_at", "_id", "_ids", "_ms", "_s")))


def _in_text_ok(name: str) -> bool:
    return any(c.isalpha() for c in name) or len(name) >= 4


def _numeric_context(text: str, match: "re.Match[str]") -> bool:
    """True when a number-only name sits inside a date, time, decimal or longer number."""
    before = text[match.start() - 1] if match.start() > 0 else ""
    after = text[match.end()] if match.end() < len(text) else ""
    after2 = text[match.end() + 1] if match.end() + 1 < len(text) else ""
    if before and (before.isdigit() or before in "-:./+,"):
        return True
    return bool(after and (after in "-:/+" or (after in ".," and after2.isdigit())))


_REGEX_CACHE: dict[tuple[str, ...], "re.Pattern[str]"] = {}


def _compile(names: tuple[str, ...]) -> "re.Pattern[str]":
    cached = _REGEX_CACHE.get(names)
    if cached is None:
        if len(_REGEX_CACHE) > 4:
            _REGEX_CACHE.clear()
        cached = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)")
        _REGEX_CACHE[names] = cached
    return cached


def _keep_spans(text: str, keeps: tuple[str, ...]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for keep in keeps:
        start = 0
        while keep and (index := text.find(keep, start)) >= 0:
            spans.append((index, index + len(keep)))
            start = index + len(keep)
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


UNRESTRICTED = Access()
_CURRENT: "contextvars.ContextVar[Access | None]" = contextvars.ContextVar("mcp_access", default=None)


def current() -> Access:
    return _CURRENT.get() or UNRESTRICTED


@contextlib.contextmanager
def use(access: Access):
    token = _CURRENT.set(access)
    try:
        yield access
    finally:
        _CURRENT.reset(token)


_SHARED: "contextvars.ContextVar[dict | None]" = contextvars.ContextVar("mcp_access_shared", default=None)


@contextlib.contextmanager
def shared():
    """Calls inside build the access policy once and each use a copy of it (Spec 138.4 M6)."""
    token = _SHARED.set({})
    try:
        yield
    finally:
        _SHARED.reset(token)


def build(db: Session) -> Access:
    """The policy for one call; inside ``shared()`` a copy of the one built first."""
    import dataclasses

    holder = _SHARED.get()
    if holder is None:
        return _build(db)
    if "access" not in holder:
        holder["access"] = _build(db)
    return dataclasses.replace(holder["access"], keep=(), _regex=None)


def _build(db: Session) -> Access:
    """Read the settings and, in folder scope, the objects they reach. One short set of queries per call."""
    values = _settings_values(db)
    parents = _folder_parents(db) if scope_folder_ids(db, values) else None
    settings = settings_payload(db, values=values, folders=parents)
    chosen = settings["scope"]["folder_ids"] if settings["scope"]["mode"] == "folders" else None
    access = Access(
        hide_names=settings["hide_names"],
        share_channel=settings["share"]["channel"],
        share_notes=settings["share"]["notes"],
        share_metadata=settings["share"]["user_metadata"],
        share_paths=settings["share"]["paths"],
    )
    if chosen is not None:
        folders = folder_closure(db, chosen, parents)
        group_ids = {gid for (gid,) in db.execute(select(FolderReplicateGroup.group_id).where(FolderReplicateGroup.folder_id.in_(folders)))} if folders else set()
        cell_ids = {cid for (cid,) in db.execute(select(FolderCell.cell_id).where(FolderCell.folder_id.in_(folders)))} if folders else set()
        if group_ids:
            cell_ids |= {
                cid for (cid,) in db.execute(select(ReplicateGroupCell.cell_id).where(ReplicateGroupCell.group_id.in_(group_ids)))
            }
        analysis_ids = {aid for (aid,) in db.execute(select(Analysis.id).where(Analysis.folder_id.in_(folders)))} if folders else set()
        access.restricted = True
        access.chosen = list(chosen)
        access.folders = frozenset(folders)
        access.cells = frozenset(cell_ids)
        access.groups = frozenset(group_ids)
        access.analyses = frozenset(analysis_ids)
    if access.hide_names:
        access.mapping = _name_mapping(db)
    return access


_mapping_lock = threading.Lock()
_mapping_cache: "dict[str, tuple[tuple, dict[str, str]]]" = {}


def _name_mapping(db: Session) -> dict[str, str]:
    """Real name -> label for every analysis, group and cell (shared; callers only read it).

    Spec 138.4 M6: about 15 ms at 5,000 Cells, so it is kept until the library
    changes, keyed only on the library generation (``library_generation``).
    A session with edits it has not committed always reads afresh.
    """
    from . import library_generation

    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    connection = db.connection().connection.driver_connection
    key = None
    if library_generation.tracks(engine) and not connection.in_transaction and not (db.new or db.dirty or db.deleted):
        key = library_generation.database_key(engine.url.database)
        with _mapping_lock:
            hit = _mapping_cache.get("names")
        if hit is not None and hit[0] == key:
            return hit[1]
    mapping: dict[str, str] = {}
    # Later writes win for a name used twice; any of the labels hides it.
    for analysis_id, title in db.execute(select(Analysis.id, Analysis.title)):
        if title:
            mapping[title] = analysis_label(analysis_id)
    for group_id, name in db.execute(select(ReplicateGroup.id, ReplicateGroup.name)):
        if name:
            mapping[name] = group_label(group_id)
    for cell_id, name in db.execute(select(Cell.id, Cell.name)):
        if name:
            mapping[name] = cell_label(cell_id)
    if key is not None:
        with _mapping_lock:
            _mapping_cache["names"] = (key, mapping)
    return mapping


def with_keep(access: Access, arguments: Any, assistant_texts: Iterable[str] = ()) -> None:
    """Strings the assistant wrote (titles, names, notes) stay as written in what comes back."""
    keeps: set[str] = {t for t in assistant_texts if isinstance(t, str) and len(t.strip()) >= 2}

    def walk(node: Any, key: str | None) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for item in node:
                walk(item, key)
        elif isinstance(node, str) and key in _ASSISTANT_TEXT_FIELDS and len(node.strip()) >= 2:
            keeps.add(node)

    walk(arguments, None)
    access.keep = tuple(sorted(keeps, key=len, reverse=True))


# ------------------------------------------------------------ input checks


def _not_found(kind: str, ident: int) -> str:
    return {
        "cell": f"No cell with ID {ident}.",
        "group": f"No replicate group with ID {ident}.",
        "analysis": f"No analysis with ID {ident}.",
        "folder": f"No folder with ID {ident}.",
    }[kind]


def _int_list(value: Any) -> list[int]:
    return [v for v in value if isinstance(v, int) and not isinstance(v, bool)] if isinstance(value, list) else []


def find_problem(access: Access, arguments: Any) -> str | None:
    """The first library ID in a call's arguments that the client may not reach, as a not-found message."""
    if not access.restricted:
        return None
    stack = [arguments]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        kind, ident = node.get("kind"), node.get("id")
        if kind in ("cell", "group") and isinstance(ident, int) and not isinstance(ident, bool):
            if not access.sample_ok(kind, ident):
                return _not_found(kind, ident)
        for name, value in node.items():
            if isinstance(value, bool):
                continue
            if name in CELL_FIELDS and isinstance(value, int) and not access.cell_ok(value):
                return _not_found("cell", value)
            if name in CELL_LIST_FIELDS:
                bad = next((i for i in _int_list(value) if not access.cell_ok(i)), None)
                if bad is not None:
                    return _not_found("cell", bad)
            if name in GROUP_FIELDS and isinstance(value, int) and not access.group_ok(value):
                return _not_found("group", value)
            if name in GROUP_LIST_FIELDS:
                bad = next((i for i in _int_list(value) if not access.group_ok(i)), None)
                if bad is not None:
                    return _not_found("group", bad)
            if name in ANALYSIS_FIELDS and isinstance(value, int) and not access.analysis_ok(value):
                return _not_found("analysis", value)
            if name in FOLDER_FIELDS and isinstance(value, int) and not access.folder_ok(value):
                return _not_found("folder", value)
            if name in FOLDER_LIST_FIELDS:
                bad = next((i for i in _int_list(value) if not access.folder_ok(i)), None)
                if bad is not None:
                    return _not_found("folder", bad)
            if isinstance(value, (dict, list)):
                stack.append(value)
    return None


def task_problem(access: Access, task_samples: Iterable[Any]) -> str | None:
    """A task is out of scope when any of its samples is."""
    if not access.restricted:
        return None
    for sample in task_samples:
        kind = getattr(sample, "kind", None) or (sample.get("kind") if isinstance(sample, dict) else None)
        ident = getattr(sample, "id", None) if not isinstance(sample, dict) else sample.get("id")
        if kind in ("cell", "group") and isinstance(ident, int) and not access.sample_ok(kind, ident):
            return "That task is not available: it uses samples outside the folders shared with the assistant."
    return None


def figure_problem(access: Access, spec: dict, plot: dict) -> str | None:
    """A saved plot's figure shows every sample of the analysis: refuse it when any is outside the scope."""
    if not access.restricted:
        return None
    entries = list((spec.get("selection") or {}).get("entries") or [])
    entries += list((plot.get("selection") or {}).get("entries") or [])
    if any(isinstance(e, dict) and not entry_sample_ok(access, e) for e in entries):
        return "This analysis uses samples outside the folders shared with the assistant."
    return None


def entry_sample_ok(access: Access, entry: dict) -> bool:
    """Whether a stored analysis selection entry (``kind``/``ref_id``) is inside the scope."""
    ident = entry.get("ref_id")
    if not isinstance(ident, int):
        return True
    return access.sample_ok("group" if entry.get("kind") == "replicate_group" else "cell", ident)
