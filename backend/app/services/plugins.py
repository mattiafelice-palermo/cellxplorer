"""Plugins: small files that connect CellXplorer to another program (Spec 139).

A plugin is data, never code. It names the program and gives the settings for something CellXplorer
can already do; the only such ability so far is opening new analyses from that program's links. It
comes as a file or inside a ``cellxplorer://install-plugin`` link from a web page, is untrusted until
the user confirms it, and is checked here both when it is installed and when it is read back.
"""
from __future__ import annotations

import json
import ntpath
import os
import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..models import AppSetting
from .deep_links import clean_text, read_payload

SETTING_KEY = "plugins"
FORMAT_VERSION = 1
MAX_FILE_CHARS = 64 * 1024
MAX_PLUGINS = 20
MAX_FOLDERS = 8
MAX_FOLDER_CHARS = 1024

NOT_A_PLUGIN = "This file is not a CellXplorer plugin."
NEWER_PLUGIN = "This plugin needs a newer CellXplorer."

_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z")
_KEYS = {"cellxplorer_plugin", "id", "name", "description", "new_analysis_links"}


class PluginError(ValueError):
    """A plugin that cannot be used; the message is shown to the user."""


@dataclass(frozen=True)
class Plugin:
    # Also the ``source`` of the links it is for.
    id: str
    name: str
    description: str | None
    # Where the files its links name may be.
    folders: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description, "folders": list(self.folders)}

    def as_file(self) -> dict:
        file = {"cellxplorer_plugin": FORMAT_VERSION, "id": self.id, "name": self.name,
                "new_analysis_links": {"folders": list(self.folders)}}
        return file | ({"description": self.description} if self.description else {})


def is_plugin_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.match(value))


def _shown_text(value: object, field: str, limit: int) -> str:
    text = clean_text(value) if isinstance(value, str) else ""
    if not text or len(text) > limit:
        raise PluginError(f"The plugin's {field} is missing, not text or longer than {limit} characters.")
    return text


def _folder(value: object) -> str:
    """A full Windows path as it will be opened: a drive or a network address."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_FOLDER_CHARS or text != clean_text(text):
        raise PluginError("A folder in this plugin is not a usable path.")
    if os.name != "nt" and os.path.isabs(text):
        return os.path.normpath(text)
    folder = ntpath.normpath(text)
    drive, root, _rest = ntpath.splitroot(folder)
    server = drive[2:].split("\\", 1)[0] if drive.startswith("\\\\") else ""
    if drive.startswith("\\\\"):
        # "\\?\" and "\\.\" reach devices; "\\server@80\" is a web server, not a file share.
        usable = server not in ("", "?", ".") and "@" not in server and "\\" in drive[2:].rstrip("\\")
    else:
        usable = bool(re.fullmatch(r"[A-Za-z]:", drive)) and bool(root)
    if not usable:
        raise PluginError(f"This folder is not a full path with a drive or a network address: {text}")
    return folder


def parse_plugin(value: object) -> Plugin:
    if not isinstance(value, dict) or "cellxplorer_plugin" not in value:
        raise PluginError(NOT_A_PLUGIN)
    version = value["cellxplorer_plugin"]
    if type(version) is not int or version < 1:
        raise PluginError(NOT_A_PLUGIN)
    if version != FORMAT_VERSION:
        raise PluginError(NEWER_PLUGIN)
    unknown = sorted(set(value) - _KEYS)
    if unknown:
        raise PluginError(f"This plugin has a field CellXplorer does not know: {clean_text(unknown[0])[:60]}")
    if not is_plugin_id(value.get("id")):
        raise PluginError("The plugin's id may have only small letters, digits and hyphens, at most 64.")
    links = value.get("new_analysis_links")
    if not isinstance(links, dict) or set(links) != {"folders"} or not isinstance(links["folders"], list):
        raise PluginError("The plugin does not say which folders its links use (new_analysis_links, folders).")
    if len(links["folders"]) > MAX_FOLDERS:
        raise PluginError(f"The plugin has more than {MAX_FOLDERS} folders.")
    description = value.get("description")
    return Plugin(
        id=value["id"],
        name=_shown_text(value.get("name"), "name", 60),
        description=None if description is None else _shown_text(description, "description", 300),
        folders=tuple(dict.fromkeys(_folder(folder) for folder in links["folders"])),
    )


def read_plugin_file(text: str) -> Plugin:
    if len(text) > MAX_FILE_CHARS:
        raise PluginError(NOT_A_PLUGIN)
    try:
        value = json.loads(text.removeprefix("\ufeff"))
    except (ValueError, RecursionError):
        raise PluginError(NOT_A_PLUGIN) from None
    return parse_plugin(value)


def read_plugin_link(link: str) -> Plugin:
    """The plugin inside an ``install-plugin`` link: the text of its file, so nothing is downloaded."""
    data = read_payload(link, "install-plugin", wrong="This is not a link to a plugin.", newer=NEWER_PLUGIN)
    try:
        return read_plugin_file(data.decode("utf-8"))
    except UnicodeDecodeError:
        raise PluginError(NOT_A_PLUGIN) from None


def installed_plugins(db: Session) -> list[Plugin]:
    row = db.get(AppSetting, SETTING_KEY)
    try:
        stored = json.loads(row.value) if row is not None and row.value else []
    except ValueError:
        return []
    plugins = []
    for value in stored if isinstance(stored, list) else []:
        try:
            plugins.append(parse_plugin(value))
        except PluginError:
            continue  # written by a newer version; it stays stored until something is installed or removed
    return plugins


def find_plugin(db: Session, plugin_id: str) -> Plugin | None:
    return next((plugin for plugin in installed_plugins(db) if plugin.id == plugin_id), None)


def _store(db: Session, plugins: list[Plugin]) -> None:
    text = json.dumps([plugin.as_file() for plugin in plugins], ensure_ascii=False)
    row = db.get(AppSetting, SETTING_KEY)
    if row is None:
        db.add(AppSetting(key=SETTING_KEY, value=text))
    else:
        row.value = text


def install_plugin(db: Session, plugin: Plugin) -> None:
    """Add it, or replace the one with the same id. The caller commits."""
    others = [other for other in installed_plugins(db) if other.id != plugin.id]
    if len(others) >= MAX_PLUGINS:
        raise PluginError(f"At most {MAX_PLUGINS} plugins can be installed.")
    _store(db, sorted([*others, plugin], key=lambda each: (each.name.casefold(), each.id)))


def remove_plugin(db: Session, plugin_id: str) -> Plugin | None:
    """The removed plugin, or ``None`` when there was none. The caller commits."""
    plugins = installed_plugins(db)
    removed = next((plugin for plugin in plugins if plugin.id == plugin_id), None)
    if removed is not None:
        _store(db, [plugin for plugin in plugins if plugin is not removed])
    return removed
