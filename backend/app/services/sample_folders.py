"""Folders in an analysis's sample panel (Spec 133 Part E).

`spec["sample_folders"]` organises one analysis's sample list for display only. It lives beside
`color_slots`, outside `selection`, so it never enters the scientific cache identity:

    {"folders": [{"id": "k3f9", "name": "NMC batch", "collapsed": false, "members": ["c12", "g3"]}],
     "order": ["f:k3f9", "c7", "g4"]}

Sample keys are the `c<id>` / `g<id>` keys of `color_slots`; a folder's key in `order` is
`f:<id>`. `order` is the top level's display order; each folder lists its members in order.
Samples placed nowhere show at the end of the top level, in `selection.entries` order.
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Iterable

SAMPLE_KEY = re.compile(r"([cg])(\d+)")


def sample_key(entry: dict) -> str | None:
    """The `c<id>` / `g<id>` key of one selection entry."""
    try:
        ref_id = int(entry.get("ref_id"))
    except (TypeError, ValueError):
        return None
    kind = entry.get("kind")
    if kind == "cell":
        return f"c{ref_id}"
    if kind == "replicate_group":
        return f"g{ref_id}"
    return None


def _folders(value: Any) -> list[dict]:
    if not isinstance(value, dict):
        return []
    return [folder for folder in value.get("folders") or [] if isinstance(folder, dict)]


def strip_keys(spec: dict, keys: Iterable[str]) -> bool:
    """Remove sample keys from folders and order in place. Empty folders stay. Returns changed."""
    removed = set(keys)
    value = spec.get("sample_folders")
    if not removed or not isinstance(value, dict):
        return False
    changed = False
    for folder in _folders(value):
        members = folder.get("members")
        if isinstance(members, list):
            kept = [key for key in members if key not in removed]
            if len(kept) != len(members):
                folder["members"] = kept
                changed = True
    order = value.get("order")
    if isinstance(order, list):
        kept = [key for key in order if key not in removed]
        if len(kept) != len(order):
            value["order"] = kept
            changed = True
    return changed


def remap(value: Any, cell_map: dict[int, int], group_map: dict[int, int]) -> dict | None:
    """Sample folders with source-library ids replaced; keys of samples not imported are dropped."""
    if not isinstance(value, dict):
        return None
    result = deepcopy(value)

    def mapped(key: Any) -> str | None:
        text = str(key)
        if text.startswith("f:"):
            return text
        match = SAMPLE_KEY.fullmatch(text)
        if match is None:
            return None
        new_id = (cell_map if match[1] == "c" else group_map).get(int(match[2]))
        return f"{match[1]}{new_id}" if new_id is not None else None

    for folder in _folders(result):
        folder["members"] = [key for key in map(mapped, folder.get("members") or []) if key and not key.startswith("f:")]
    result["folders"] = _folders(result)
    result["order"] = [key for key in map(mapped, result.get("order") or []) if key]
    return result


def folder_names_by_key(spec: dict) -> dict[str, str]:
    """Each sample key's folder name, for samples that are in a folder."""
    names: dict[str, str] = {}
    for folder in _folders(spec.get("sample_folders")):
        name = str(folder.get("name") or "").strip() or "Folder"
        for key in folder.get("members") or []:
            names.setdefault(str(key), name)
    return names
