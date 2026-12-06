"""Windows long-path support for source files, independent of machine policy."""
from __future__ import annotations

import os
import stat
import threading
from functools import lru_cache
from pathlib import Path


def source_io_path(value: str | Path) -> Path:
    """Use the extended Win32 spelling only where legacy path limits apply."""
    path = Path(value)
    if os.name != "nt":
        return path
    raw = str(path)
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    absolute = raw if path.is_absolute() else os.path.abspath(raw)
    # Leave room for the search pattern added to directory enumeration.
    # Windows counts UTF-16 code units, including surrogate pairs.
    if len(absolute.encode("utf-16-le", errors="surrogatepass")) < 2 * (260 - 12):
        return path
    absolute = os.path.normpath(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def display_source_path(value: str | Path) -> str:
    """Return the ordinary drive/share spelling for picker rows and comparisons."""
    raw = str(value)
    if os.name == "nt":
        if raw[:8].upper() == "\\\\?\\UNC\\":
            return "\\\\" + raw[8:]
        if raw.startswith("\\\\?\\") and raw[5:7] == ":\\":
            return raw[4:]
    return raw


def resolved_source_io_path(value: str | Path, *, strict: bool = False) -> Path:
    # Resolving a mapped drive may produce a longer UNC name.
    return source_io_path(source_io_path(Path(value).expanduser()).resolve(strict=strict))


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class _ResolvedFolder:
    __slots__ = ("ready", "value")

    def __init__(self) -> None:
        self.ready = threading.Event()
        self.value: tuple[Path, frozenset[str], dict[str, str | None]] | None = None


def _lexical_source(value: str | Path) -> Path:
    return source_io_path(Path(value).expanduser())


def _folder_key(lexical: Path) -> str | None:
    # The exact spelling, not normcase: on a case-sensitive share ``Run`` and
    # ``run`` are two folders, so one listing must never stand for both. A
    # folder typed in two spellings is only listed twice.
    if lexical.is_absolute() and lexical.name and lexical.parent != lexical:
        return str(lexical.parent)
    return None


class ParentFolderResolver:
    """Resolve many sources that share folders with one resolution per folder (Spec 128.2 P1).

    ``Path.resolve()`` of a file on a share opens it twice and a stat follows,
    each a round trip. Imports take hundreds of files from a few folders, so
    each folder is resolved and listed once, and a file costs one ``lstat``
    inside the resolved folder; that stat is returned for the caller to reuse.

    The result equals ``resolved_source_io_path``: the resolved folder joined
    with the name's on-disk spelling, which is what resolving the file gives
    for a regular file. The name is the listing's exact name, or else its only
    case-insensitive match; a folder that holds names differing only in case
    (a case-sensitive folder, a Samba share) never maps one to another, and
    folders are told apart by their exact spelling for the same reason. A leaf
    that is a link or reparse point, a name the listing does not hold
    (missing, an 8.3 short name), an ambiguous name, or any error falls back
    to ``resolved_source_io_path`` with no stat, so errors are unchanged.

    With ``sources``, only folders holding at least ``min_shared`` of them are
    listed: listing a large folder for one file would cost more than resolving
    the file. Safe to share between threads.
    """

    def __init__(self, sources=None, *, min_shared: int = 3) -> None:
        self._lock = threading.Lock()
        self._folders: dict[str, _ResolvedFolder] = {}
        self._shared: set[str] | None = None
        if sources is not None:
            counts: dict[str, int] = {}
            for value in sources:
                if not value:
                    continue
                try:
                    key = _folder_key(_lexical_source(value))
                except (OSError, ValueError):
                    continue
                if key is not None:
                    counts[key] = counts.get(key, 0) + 1
            self._shared = {key for key, count in counts.items() if count >= min_shared}

    def _folder(self, key: str, parent: Path) -> tuple[Path, frozenset[str], dict[str, str | None]] | None:
        with self._lock:
            entry = self._folders.get(key)
            owner = entry is None
            if owner:
                entry = self._folders[key] = _ResolvedFolder()
        if not owner:
            entry.ready.wait()
            return entry.value
        try:
            resolved = resolved_source_io_path(parent)
            exact: set[str] = set()
            folded: dict[str, str | None] = {}
            with os.scandir(resolved) as entries:
                for item in entries:
                    exact.add(item.name)
                    key_name = os.path.normcase(item.name)
                    # None marks names that differ only in case: never guess.
                    folded[key_name] = item.name if key_name not in folded else None
            entry.value = (resolved, frozenset(exact), folded)
        except (OSError, ValueError):
            entry.value = None
        finally:
            entry.ready.set()
        return entry.value

    def resolve(self, value: str | Path) -> tuple[Path, os.stat_result | None]:
        """The resolved source path, and its ``lstat`` when one was taken."""
        lexical = _lexical_source(value)
        key = _folder_key(lexical)
        if key is not None and (self._shared is None or key in self._shared):
            folder = self._folder(key, lexical.parent)
            name = None
            if folder is not None:
                name = lexical.name if lexical.name in folder[1] else folder[2].get(os.path.normcase(lexical.name))
            if name is not None:
                candidate = source_io_path(folder[0] / name)
                try:
                    source_stat = os.lstat(candidate)
                except (OSError, ValueError):
                    source_stat = None
                if (
                    source_stat is not None
                    and stat.S_ISREG(source_stat.st_mode)
                    and not getattr(source_stat, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    return candidate, source_stat
        return resolved_source_io_path(value), None


def _path_spelling_pairs(old: str | Path, new: str | Path) -> list[tuple[str, str]]:
    old_text, new_text = str(old), str(new)
    forward = (lambda value: value.replace("\\", "/"))
    doubled = (lambda value: value.replace("\\", "\\\\"))
    pairs = [
        (old_text, new_text),
        (forward(old_text), forward(new_text)),
        (doubled(old_text), doubled(new_text)),
        (os.path.normcase(old_text), new_text),
        (forward(os.path.normcase(old_text)), forward(new_text)),
    ]
    extended = str(source_io_path(old))
    if extended != old_text:
        pairs += [(extended, new_text), (doubled(extended), doubled(new_text))]
    # Longest first, so a shorter spelling never splits a longer one.
    unique = {old_spelling: new_spelling for old_spelling, new_spelling in reversed(pairs) if old_spelling}
    return sorted(unique.items(), key=lambda pair: len(pair[0]), reverse=True)


def _path_rewriter(replacements: list[tuple[str | Path, str | Path]]):
    pairs = [pair for old, new in replacements for pair in _path_spelling_pairs(old, new)]

    def rewrite(value):
        if not isinstance(value, str):
            return value
        for old, new in pairs:
            if old in value:
                value = value.replace(old, new)
        return value

    return rewrite


def rename_paths_in_value(value, replacements: list[tuple[str | Path, str | Path]]):
    """A copy of a JSON-like value with staging path text renamed (Spec 128)."""
    rewrite = _path_rewriter(replacements)

    def walk(item):
        if isinstance(item, str):
            return rewrite(item)
        if isinstance(item, dict):
            return {walk(key): walk(child) for key, child in item.items()}
        if isinstance(item, list):
            return [walk(child) for child in item]
        if isinstance(item, tuple):
            return tuple(walk(child) for child in item)
        return item

    return walk(value)


def rename_paths_in_exception(error: BaseException, replacements: list[tuple[str | Path, str | Path]]) -> None:
    """Rewrite path text in an exception's message, in place.

    Spec 128 parses a local staging copy of a network source. An error from
    that parse must still name the original file, never the staging folder.
    ``replacements`` pairs each staging path with the path to show instead;
    list a file before its folder.
    """
    rewrite = _path_rewriter(replacements)
    try:
        error.args = tuple(rewrite(argument) for argument in error.args)
        if isinstance(error, OSError):
            if error.filename is not None:
                error.filename = rewrite(error.filename)
            if error.filename2 is not None:
                error.filename2 = rewrite(error.filename2)
    except (AttributeError, TypeError):
        pass


@lru_cache(maxsize=256)
def _resolved_preview_parent(parent: Path) -> Path:
    return resolved_source_io_path(parent)


def preview_source_io_path(value: str | Path) -> Path:
    """Reuse a resolved name only while the selected path and target still identify the same file."""
    path = source_io_path(Path(value).expanduser())
    if path.is_absolute() and ".." not in path.parts:
        try:
            if not path.is_symlink():
                resolved = source_io_path(_resolved_preview_parent(path.parent) / path.name)
                if path == resolved:
                    return path
                identity = path.stat()
                if identity.st_ino:
                    if os.path.samestat(identity, resolved.stat()):
                        return resolved
                    _resolved_preview_parent.cache_clear()
        except OSError:
            _resolved_preview_parent.cache_clear()
    return resolved_source_io_path(path)
