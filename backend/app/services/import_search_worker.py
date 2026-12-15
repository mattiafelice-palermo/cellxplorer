"""Stoppable discovery process; no scientific parsing, checksums, or DB writes."""
from __future__ import annotations

import json
import logging
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import stat as stat_module
import time

from .source_extensions import MACCOR_CHANNEL_FORMAT, extension_key, source_suffix
from .import_search_transport import BatchSpool
from .import_search_diagnostics import trace
from .import_search_catalog import METADATA_FIELDS, METADATA_VERSION, path_key
from .cloud_files import path_cloud_only
from .network_paths import is_network_path
from .source_format_errors import source_format_damage

# Spec 131 D: why a header read failed, kept with an unavailable entry.
# "format": the file's own bytes are damaged or not a supported file, so a
# retry reads the same; "timeout": the reader's deadline passed; "io": an
# access failure, a change during the read, or anything not proven a format
# error. Only "format" is shown as damaged; every other kind stays retryable.
FAILURE_FORMAT = "format"
FAILURE_TIMEOUT = "timeout"
FAILURE_IO = "io"


class _DamagedHeader(Exception):
    """A header reader reported a format failure without raising it."""


def _initial_recognition(extension: str) -> str:
    return "pending" if extension in {".xlsx", ".txt", ".csv", MACCOR_CHANNEL_FORMAT} else "recognized"


def _supplier(extension: str) -> str:
    return {".mpr": "BioLogic", ".txt": "Maccor", ".csv": "Maccor", MACCOR_CHANNEL_FORMAT: "Maccor"}.get(extension, "Neware")


def file_created_at(value):
    birth = getattr(value, "st_birthtime", None)
    if birth is None and os.name == "nt":
        birth = value.st_ctime  # Windows Python <3.12 creation-time compatibility.
    return datetime.fromtimestamp(birth, timezone.utc).isoformat() if birth is not None else None


def canonical_root(path: str) -> str:
    # Resolve mapped drives once here, never on the query/request thread.
    if os.name == "nt" and not path.startswith("\\\\"):
        import ctypes
        from ctypes import wintypes
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_string_buffer(size.value)
        if ctypes.windll.mpr.WNetGetUniversalNameW(path, 1, buffer, ctypes.byref(size)) == 0:
            return ctypes.cast(buffer, ctypes.POINTER(wintypes.LPWSTR))[0]
    return path


def _changed_since_listing(fact: dict) -> bool:
    """Whether the file's size or modified time moved since it was listed; a stat only."""
    if fact["extension"] == ".mpr":
        from .header_io import path_fingerprint
        after = path_fingerprint(fact["path"])
    else:
        after = os.stat(fact["path"])
    return (after.st_size, after.st_mtime_ns) != (fact["size"], fact["mtime_ns"])


def inspect_fact(fact: dict, metadata_enabled: bool) -> dict:
    started = time.monotonic()
    trace("header_start", path=fact["path"])
    from . import neware_excel, parsing
    fact = dict(fact)
    fact["metadata"] = {}
    fact["metadata_version"] = 0
    fact["failure_kind"] = None
    if path_cloud_only(fact["path"]):
        # Spec 129 I: reading a cloud-only placeholder downloads the whole file.
        # Keep it searchable by name; the next scan reads it once it is local.
        fact.update(recognition=_initial_recognition(fact["extension"]), metadata_state="online_only")
        trace("header_end", path=fact["path"], elapsed=time.monotonic()-started, state="online_only", metadata_fields=[])
        return fact
    try:
        header = None
        if fact["extension"] in {".txt", ".csv", MACCOR_CHANNEL_FORMAT}:
            header = parsing.read_header_metadata(fact["path"], include_protocol=False)
            if header.get("error_kind") in {"invalid", "unsupported"}:
                fact.update(recognition="unsupported", metadata_state="unavailable")
            elif header.get("error"):
                raise (_DamagedHeader if header.get("error_damaged") else OSError)(header["error"])
        elif fact["extension"] == ".xlsx":
            try:
                # Spec 130 C: recognition and the header share one open.
                kind, header = parsing.index_workbook(fact["path"], metadata=metadata_enabled, include_protocol=False)
                if kind == parsing.FORMAT_MACCOR_EXCEL:
                    fact["supplier"] = "Maccor"
            except neware_excel.UnsupportedNewareExcelError:
                fact.update(recognition="unsupported", metadata_state="unavailable")
        if fact["recognition"] != "unsupported":
            fact["recognition"] = "recognized"
        if metadata_enabled and fact["recognition"] != "unsupported":
            if header is None:
                header = parsing.read_header_metadata(fact["path"], fast_excel_hint=True, include_protocol=False)
            if header.get("error"):
                trace("header_error", path=fact["path"], error=header.get("error"), error_kind=header.get("error_kind"))
                if header.get("error_kind") == "unsupported":
                    fact["recognition"] = "unsupported"
                fact["metadata_state"] = "unavailable"
                fact["failure_kind"] = FAILURE_FORMAT if header.get("error_damaged") else FAILURE_IO
            else:
                # This is the *recorded* count in the already-read bounded Test
                # information header, not a plan loop count or a record scan.
                # Keep the shared scientific parsing facade unchanged.
                if fact["extension"] == ".xlsx":
                    recorded = (header.get("raw") or {}).get("Excel.Original.Test.CycleCount.Value")
                    if recorded is not None and str(recorded).strip().isdigit():
                        header["cycle_count"] = int(str(recorded).strip())
                fact["metadata"] = {key: str(header[key])[:512] for key in METADATA_FIELDS
                                    if header.get(key) is not None and isinstance(header[key], (str, int, float))}
                fact["metadata_state"] = "ready"
                fact["metadata_version"] = METADATA_VERSION
        elif fact["recognition"] != "unsupported":
            fact["metadata_state"] = "disabled"
        if _changed_since_listing(fact):
            # Live source changes must end in a visible retry state, not pending.
            fact.update(recognition=_initial_recognition(fact["extension"]),
                        metadata_state="unavailable", metadata={}, metadata_version=0, failure_kind=FAILURE_IO)
    except Exception as exc:
        trace("header_exception", path=fact["path"], error=repr(exc))
        # A transient I/O error must not label a workbook unsupported.
        damaged = isinstance(exc, _DamagedHeader) or source_format_damage(exc)
        # Review round 6 (L1): a file written while it was read (a workbook
        # half-saved raises BadZipFile) is not damaged; as on the normal path,
        # a size or modified time that moved since the listing makes it a
        # retryable read failure.
        if damaged:
            try:
                damaged = not _changed_since_listing(fact)
            except OSError:
                damaged = False
        fact.update(recognition=_initial_recognition(fact["extension"]),
                    metadata_state="unavailable", metadata={}, metadata_version=0,
                    failure_kind=FAILURE_FORMAT if damaged else FAILURE_IO)
    trace("header_end", path=fact["path"], elapsed=time.monotonic()-started, state=fact["metadata_state"], metadata_fields=sorted(fact["metadata"]))
    if fact["recognition"] == "unsupported":
        fact["metadata_version"] = METADATA_VERSION
    if fact["metadata_state"] != "unavailable" or fact["recognition"] == "unsupported":
        fact["failure_kind"] = None
    return fact


def counts_as_warning(fact: dict) -> bool:
    """A header failure the user can act on; damaged files are listed, not warned about."""
    return (fact["metadata_state"] == "unavailable" and fact["recognition"] != "unsupported"
            and fact.get("failure_kind") != FAILURE_FORMAT)


_DISCOVERY_THREADS = 8
_PROGRESS_SECONDS = 0.5
_FRESHNESS_COLUMNS = "canonical, size, mtime_ns, recognition, metadata_state, metadata_version, supplier, metadata_json"


def _list_directory(directory: str, formats) -> tuple[list[str], list[tuple[os.DirEntry, os.stat_result]], bool, OSError | None]:
    """One folder's subfolders and candidate source files, without following links.

    Returns ``(subfolders, files, every_entry_read, error)``. ``error`` is the
    OSError that stopped the listing itself; what was listed before it is kept.
    Safe to run on a worker thread: it only reads the file system.
    """
    subdirectories: list[str] = []
    files: list[tuple[os.DirEntry, os.stat_result]] = []
    listed_all = True
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    stat = entry.stat(follow_symlinks=False)
                    if entry.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400:
                        continue  # Do not follow Windows junctions/reparse points.
                    if entry.is_dir(follow_symlinks=False):
                        subdirectories.append(entry.path)
                        continue
                    if extension_key(source_suffix(entry.name)) not in formats or not entry.is_file(follow_symlinks=False):
                        continue
                    files.append((entry, stat))
                except OSError:
                    listed_all = False
    except OSError as exc:
        return subdirectories, files, listed_all, exc
    return subdirectories, files, listed_all, None


def scan_root(root: dict, config: dict, catalog_path: str, spool_path: str) -> None:
    """Only this process can block on a network path. Parent can terminate it."""
    from .process_priority import apply_background_process_priority, install_parent_death_watchdog
    install_parent_death_watchdog()  # never outlive a killed backend
    apply_background_process_priority()
    # Bulk failures must not flood logs with private paths. This process is isolated.
    logging.disable(logging.CRITICAL)
    messages = BatchSpool(spool_path)
    resolved = canonical_root(root["path"])
    messages.put({"kind": "root", "canonical_root": path_key(resolved)})
    previous = sqlite3.connect(f"file:{Path(catalog_path).as_posix()}?mode=ro", uri=True)
    previous.row_factory = sqlite3.Row
    stack = [] if "resume_after" in root else [root["path"]]
    complete = True
    discovered = 0
    warnings = 0
    root_error = None
    batch: list[dict] = []

    def publish():
        nonlocal batch, warnings
        if not batch:
            return
        messages.put({"kind": "batch", "facts": batch, "discovered": discovered})
        batch = []

    try:
        try:
            root_info = os.lstat(root["path"])
            if stat_module.S_ISLNK(root_info.st_mode) or getattr(root_info, "st_file_attributes", 0) & 0x400:
                stack = []
                complete = False
                root_error = "This location is a link or junction. Choose the original folder instead."
        except OSError:
            pass  # Traversal below produces the existing friendly outage message.
        network = is_network_path(root["path"])
        has_failure_kind = "failure_kind" in {row[1] for row in previous.execute("PRAGMA table_info(entries)")}
        unresolved: list[dict] = []
        reported = (time.monotonic(), 0)

        def resolve_previous():
            # Spec 138.2 S2: one lookup per batch of keys, freshness columns only.
            nonlocal unresolved
            if not unresolved:
                return
            keys = list({fact["canonical"] for fact in unresolved})
            rows = {row["canonical"]: row for row in previous.execute(
                f"SELECT {_FRESHNESS_COLUMNS}{', failure_kind' if has_failure_kind else ''} FROM entries "
                f"WHERE canonical IN ({','.join('?' * len(keys))})", keys)}
            for fact in unresolved:
                old = rows.get(fact["canonical"])
                if old and old["size"] == fact["size"] and old["mtime_ns"] == fact["mtime_ns"] and old["recognition"] != "pending" and (
                    old["recognition"] == "unsupported" and old["metadata_version"] == METADATA_VERSION or
                    not config["metadata_enabled"] or old["metadata_version"] == METADATA_VERSION and old["metadata_state"] == "ready"
                ):
                    fact.update(recognition=old["recognition"], metadata_state=old["metadata_state"], supplier=old["supplier"],
                                metadata=json.loads(old["metadata_json"]), metadata_version=old["metadata_version"],
                                failure_kind=old["failure_kind"] if has_failure_kind else None)
                batch.append(fact)
                if len(batch) >= 128:
                    publish()
            unresolved = []

        def take(directory, listing):
            nonlocal complete, discovered, root_error, reported
            subdirectories, files, listed_all, error = listing
            stack.extend(subdirectories)
            complete = complete and listed_all
            for entry, stat in files:
                try:
                    relative = os.path.relpath(entry.path, root["path"])
                    key = path_key(os.path.join(resolved, relative))
                    extension = extension_key(source_suffix(entry.name))
                    unresolved.append(dict(canonical=key, path=entry.path, name=entry.name, extension=extension,
                                           size=stat.st_size, mtime_ns=stat.st_mtime_ns, file_created_at=file_created_at(stat),
                                           modified_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                                           recognition=_initial_recognition(extension),
                                           metadata_state="pending" if config["metadata_enabled"] else "disabled",
                                           metadata_version=0, metadata={}, supplier=_supplier(extension)))
                    discovered += 1
                except OSError:
                    complete = False
                if len(unresolved) >= 128:
                    resolve_previous()
            if error is not None:
                complete = False
                if directory == root["path"]:
                    root_error = ("This folder is missing or disconnected. Reconnect the drive or choose another location, then refresh."
                        if isinstance(error, FileNotFoundError) else
                        "Access to this folder was denied. Check your permissions, then refresh." if isinstance(error, PermissionError) else
                        "This location could not be reached. Check the drive or network connection, then refresh.")
            # Spec 138.2 S1: progress at most every 0.5 s or 128 files; each one costs the parent a commit.
            now = time.monotonic()
            if now - reported[0] >= _PROGRESS_SECONDS or discovered - reported[1] >= 128:
                resolve_previous()
                messages.put({"kind": "progress", "discovered": discovered})
                reported = (now, discovered)

        formats = config["formats"]
        if not network:
            while stack:
                directory = stack.pop()
                take(directory, _list_directory(directory, formats))
        else:
            # Spec 138.2 S1: listing a network folder is one round trip per
            # request, so several folders are listed at once. Entries are still
            # handled on this thread, and lookups and publishing stay serial.
            with ThreadPoolExecutor(_DISCOVERY_THREADS, thread_name_prefix="discovery") as pool:
                running: dict = {}
                while stack or running:
                    while stack and len(running) < 2 * _DISCOVERY_THREADS:
                        directory = stack.pop()
                        running[pool.submit(_list_directory, directory, formats)] = directory
                    finished, _ = wait(running, return_when=FIRST_COMPLETED)
                    for future in finished:
                        take(running.pop(future), future.result())
        resolve_previous()
        publish()
        if "resume_after" not in root:
            messages.put({"kind": "traversed", "complete": complete, "discovered": discovered, "root_error": root_error})
            # Parent acknowledges publishing before the enrichment query. This
            # is local IPC; all filenames are visible before any slow header.
            acknowledgement = Path(spool_path) / "traversal.ack"
            while not acknowledgement.exists():
                time.sleep(0.02)
        if config.get("_discovery_only"):
            messages.put({"kind": "done", "warnings": 0})
            return
        statement = ("""SELECT e.* FROM entries e JOIN memberships m ON m.canonical=e.canonical
            WHERE m.root_id=? AND m.generation=? AND e.canonical>? AND e.recognition!='unsupported'
            AND (e.recognition='pending' OR (? AND (e.metadata_state!='ready' OR e.metadata_version!=?)))
            ORDER BY e.canonical""")
        parameters = (root["id"], root["generation"], root.get("resume_after", ""), config["metadata_enabled"], METADATA_VERSION)
        total = previous.execute("SELECT count(*) FROM (" + statement + ")", parameters).fetchone()[0]
        messages.put({"kind": "enrichment", "total": total})
        rows = previous.execute(statement, parameters)
        for row in rows:
            fact = dict(row)
            fact["metadata"] = json.loads(fact.pop("metadata_json"))
            messages.put({"kind": "header", "fact": fact})
            fact = inspect_fact(fact, config["metadata_enabled"])
            warnings += counts_as_warning(fact)
            messages.put({"kind": "batch", "facts": [fact]})
        messages.put({"kind": "done", "warnings": warnings})
    finally:
        previous.close()


def scan_changes(root: dict, config: dict, catalog_path: str, spool_path: str) -> None:
    """Inspect changed scopes only. Ambiguous access/unstable writes request recovery.

    Notifications are hints: confirm current filesystem state, never assume an event
    proves deletion. All I/O remains inside the parent's bounded, stoppable worker.
    """
    from .process_priority import apply_background_process_priority, install_parent_death_watchdog
    install_parent_death_watchdog()  # never outlive a killed backend
    apply_background_process_priority()
    logging.disable(logging.CRITICAL)
    messages = BatchSpool(spool_path)
    resolved = canonical_root(root["path"])
    base = os.path.abspath(root["path"])
    recovered = False

    def key(path):
        return path_key(os.path.join(resolved, os.path.relpath(path, base)))

    def safe_path(path):
        if os.path.commonpath((base, path)) != base:
            raise OSError("Changed path is outside the location")
        # A notification can include descendants of a newly introduced junction.
        relative = os.path.relpath(path, base)
        current = base
        for part in relative.split(os.sep):
            current = os.path.join(current, part)
            try:
                value = os.lstat(current)
            except FileNotFoundError:
                return False
            if stat_module.S_ISLNK(value.st_mode) or getattr(value, "st_file_attributes", 0) & 0x400:
                if current != path:
                    raise OSError("Changed path crosses a reparse point")
                return False
        return True

    def stable_fact(path, value, observed=None):
        extension = extension_key(source_suffix(path))
        if extension not in config["formats"]:
            return None
        # Wait for two equal size/mtime samples; recheck after header extraction too.
        observed = time.monotonic() if observed is None else observed
        for _ in range(12):
            # Subtree discovery takes first samples for <=128 files together.
            # One shared settling interval replaces a 250ms-per-file floor.
            time.sleep(max(0, 0.25 - (time.monotonic() - observed)))
            after = os.stat(path, follow_symlinks=False)
            if not stat_module.S_ISREG(after.st_mode) or getattr(after, "st_file_attributes", 0) & 0x400:
                raise OSError("Source type changed during inspection")
            if (value.st_size, value.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
                break
            value = after
            observed = time.monotonic()
        else:
            raise OSError("Source is still being written")
        fact = dict(canonical=key(path), path=path, name=Path(path).name, extension=extension,
            size=value.st_size, mtime_ns=value.st_mtime_ns, file_created_at=file_created_at(value),
            modified_at=datetime.fromtimestamp(value.st_mtime, timezone.utc).isoformat(),
            recognition=_initial_recognition(extension), metadata={}, metadata_version=0,
            metadata_state="pending" if config["metadata_enabled"] else "disabled",
            supplier=_supplier(extension))
        return fact

    def enrich(fact):
        nonlocal recovered
        if fact["recognition"] != "pending" and not config["metadata_enabled"]:
            return None  # No header work or duplicate publication.
        path = fact["path"]
        try:
            info = os.stat(path, follow_symlinks=False)
            if not stat_module.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise OSError("Source type changed before header read")
        except FileNotFoundError:
            pass  # The normal post-read absence check confirms accessible deletion.
        # Renew the coordinator's watchdog for each header. A large batch of
        # productive reads must not look like one stalled network operation.
        messages.put(dict(kind="header", canonical=fact["canonical"]))
        result = inspect_fact(fact, config["metadata_enabled"])
        if result["metadata_state"] == "unavailable" and result["recognition"] != "unsupported":
            try:
                after = os.stat(path, follow_symlinks=False)
                # Failed parsing of an unchanged known source is a visible metadata
                # warning, not evidence that notifications for the root were lost.
                recovered |= (after.st_size, after.st_mtime_ns) != (fact["size"], fact["mtime_ns"])
            except FileNotFoundError:
                with os.scandir(os.path.dirname(path)) as entries:
                    present = any(entry.name.casefold() == Path(path).name.casefold() for entry in entries)
                if not present:
                    messages.put(dict(kind="remove", canonical=key(path)))
                    return None  # File renamed after filename publication; retain the subscription.
                recovered = True
            except OSError:
                recovered = True
        return result

    scopes = sorted({os.path.abspath(os.path.join(base, name)) for name in root["changes"]}, key=len)
    completed = []
    for scope in scopes:
        if any(scope == parent or scope.startswith(parent + os.sep) for parent in completed):
            continue
        try:
            if not safe_path(scope):
                # Missing target is only a deletion if its parent can be enumerated.
                with os.scandir(os.path.dirname(scope)) as entries:
                    present = any(entry.name.casefold() == Path(scope).name.casefold() for entry in entries)
                if present:
                    # Reparse point: remove any older indexed subtree without following it.
                    value = os.lstat(scope)
                    if not (stat_module.S_ISLNK(value.st_mode) or getattr(value, "st_file_attributes", 0) & 0x400):
                        raise OSError("Source changed during inspection")
                messages.put(dict(kind="remove", canonical=key(scope)))
                completed.append(scope)
                continue
            value = os.stat(scope, follow_symlinks=False)
            if not stat_module.S_ISDIR(value.st_mode):
                fact = stable_fact(scope, value)
                if fact:
                    messages.put(dict(kind="batch", facts=[fact]))
                    result = enrich(fact)
                    if result:
                        messages.put(dict(kind="batch", facts=[result]))
                messages.put(dict(kind="subtree", canonical=key(scope)))
                continue
            stack = [scope]
            pending_files = []
            def flush_files():
                facts = [stable_fact(path, value, observed) for path, value, observed in pending_files]
                pending_files.clear()
                if facts:
                    # Publish a bounded filename batch before reading any headers.
                    # Batch catalog transactions as well as the settling interval.
                    messages.put(dict(kind="batch", facts=facts))
                    results = []
                    published = time.monotonic()
                    for fact in facts:
                        result = enrich(fact)
                        if result:
                            results.append(result)
                        if results and (len(results) >= 16 or time.monotonic() - published >= 0.5):
                            messages.put(dict(kind="batch", facts=results))
                            results = []
                            published = time.monotonic()
                    if results:
                        messages.put(dict(kind="batch", facts=results))
            while stack:
                with os.scandir(stack.pop()) as entries:
                    for entry in entries:
                        value = entry.stat(follow_symlinks=False)
                        if entry.is_symlink() or getattr(value, "st_file_attributes", 0) & 0x400:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and extension_key(source_suffix(entry.name)) in config["formats"]:
                            pending_files.append((entry.path, value, time.monotonic()))
                            if len(pending_files) >= 128:
                                flush_files()
            flush_files()
            # Avoid an unbounded IPC message for large directory additions.
            # Facts already have this generation; subtree completion is handled by
            # parent comparison against streamed canonical keys.
            messages.put(dict(kind="subtree", canonical=key(scope)))
            completed.append(scope)
        except (OSError, ValueError):
            recovered = True
    messages.put(dict(kind="done", recovery=recovered))
