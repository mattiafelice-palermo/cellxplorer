"""Per-Cell folder discovery for continued imports.

The watcher owns candidate discovery and durable failure state. Scientific source
registration remains in the continuation lifecycle endpoints; this service only
hands those endpoints a stable, inspected source batch.
"""
from __future__ import annotations

import fnmatch
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from ..models import CellFolderWatch, CellFolderWatchCandidate, SourceFile, Test, TestFile
from . import cloud_files, import_inspection, network_paths, parsing
from .source_extensions import MACCOR_CHANNEL_FORMAT, extension_key, source_suffix
from .source_paths import display_source_path, resolved_source_io_path, source_io_path

DEFAULT_PATTERN = "*"
DEFAULT_ORDERING = "timestamp_filename_hash"
WATCHABLE_ORDERINGS = {DEFAULT_ORDERING, "filename"}
PATTERN_KINDS = {"glob", "regex"}
TERMINAL_CANDIDATE_STATUSES = {
    "duplicate",
    "unsupported",
    "malformed",
    "ambiguous_order",
    "blocked_by_finding",
    "needs_confirmation",
    "attach_failed",
    "ignored",
}
# Spec 131 E / 131.1: a new online-only (OneDrive/SharePoint) file is never
# opened, hashed or downloaded by folder tracking unless Download without asking
# is on. It waits, with its size and plain advice; once the user downloads it in
# OneDrive it is an ordinary local file and the next check adds it. The status is
# not terminal: a waiting file is looked at (by stat only) on every pass.
ONLINE_ONLY_STATUS = "online_only"
# Spec 131 review round 2 (M2): a file that waits because it is online only
# keeps its place in the order. Every later new file of the same folder waits
# for it (with the default timestamp ordering, whose key needs the unread
# file's start time, every other new file), so sources are never appended out
# of order. The hold is decided from the listing, before any file is read.
WAITING_FOR_EARLIER_STATUS = "waiting_for_earlier"
# Review round 3 (L3): waiting entries whose file a complete folder listing no
# longer shows (deleted or renamed) are dropped, so they hold nothing back.
PRUNABLE_WAITING_STATUSES = frozenset({ONLINE_ONLY_STATUS, WAITING_FOR_EARLIER_STATUS})
# Review round 5 (L1): a waiting file whose size or modified time moves goes
# back to a stability wait, but it still holds every file it held before, so a
# later file is never appended ahead of it. The wait is marked in
# `stability_state` (no schema change); it ends when the file settles and is
# either refused as online only again (and waits) or read.
HOLDING_STABILITY_STATE = "pending_holds_order"


def waiting_for_earlier_message(filename: str, ordering_rule: str, *, online_only: bool = True) -> str:
    """Why a file waits; `online_only` is False when the holding file is a local one still settling."""
    state, until = ("is stored online only", "is downloaded") if online_only else ("is still changing", "has stopped changing")
    if ordering_rule == "filename":
        return (
            f"Waiting for {filename}, which comes first and {state}. "
            f"This file follows on its own once that one {until}."
        )
    return (
        f"Waiting for {filename}, which {state}: its place in the order is "
        f"known only once it {until}. This file follows on its own."
    )


def online_only_candidate_message(size: int | None) -> str:
    return (
        f"Stored online only ({cloud_files.format_download_size(size)}). "
        "Download it in OneDrive and tracking will add it."
    )


BASELINE_CANDIDATE_MESSAGE = (
    "Already present when folder tracking was enabled and not selected for this Cell. "
    "Retry to include it deliberately."
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def normalize_folder_path(value: str) -> str:
    path = str(value or "").strip()
    if not path:
        raise ValueError("A folder is required for folder tracking.")
    return display_source_path(resolved_source_io_path(path))


def normalize_extensions(value: object) -> list[str]:
    values = value if isinstance(value, (list, tuple, set)) else [value]
    extensions = {
        str(item or "").strip().lower().lstrip(".")
        for item in values
        if str(item or "").strip()
    }
    if not extensions:
        raise ValueError("At least one supported source extension is required for folder tracking.")
    channel_group = MACCOR_CHANNEL_FORMAT.lstrip(".")
    if channel_group.lower() in extensions:
        extensions.remove(channel_group.lower())
        extensions.add(channel_group)
    unsupported = sorted(
        extension for extension in extensions
        if extension != channel_group and not parsing.source_filename_allowed(f"source.{extension}")
    )
    if unsupported:
        raise ValueError(
            f"The source extension(s) {', '.join(f'.{item}' for item in unsupported)} "
            "are not supported by the importer."
        )
    return sorted(extensions)


def _matches_extension(path: Path, extensions: list[str]) -> bool:
    suffix = source_suffix(path)
    return suffix.lstrip(".") in extensions or extension_key(suffix).lstrip(".") in extensions


def validate_pattern(pattern_kind: str, pattern: str) -> str:
    kind = str(pattern_kind or "glob").strip().lower()
    if kind not in PATTERN_KINDS:
        raise ValueError("Filename matching must be glob or regular expression.")
    value = str(pattern or "").strip()
    if not value:
        raise ValueError("A filename matching pattern is required.")
    if kind == "regex":
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"The filename regular expression is invalid: {exc}") from exc
    return value


def validate_watch_config(config: dict[str, Any]) -> dict[str, Any]:
    folder_path = normalize_folder_path(str(config.get("folder_path") or ""))
    pattern_kind = str(config.get("pattern_kind") or "glob").strip().lower()
    pattern = validate_pattern(pattern_kind, str(config.get("pattern") or DEFAULT_PATTERN))
    extensions = normalize_extensions(config.get("extensions"))
    source_formats = sorted({
        str(item or "").strip()
        for item in (config.get("source_formats") or [])
        if str(item or "").strip()
    })
    ordering_rule = str(config.get("ordering_rule") or DEFAULT_ORDERING).strip().lower()
    if ordering_rule not in WATCHABLE_ORDERINGS:
        raise ValueError("Folder tracking has an unsupported ordering rule.")
    return {
        "folder_path": folder_path,
        "enabled": bool(config.get("enabled", True)),
        "pattern_kind": pattern_kind,
        "pattern": pattern,
        "extensions": extensions,
        "source_formats": source_formats,
        "ordering_rule": ordering_rule,
    }


def validate_import_watch(
    config: dict[str, Any],
    source_names_and_paths: Iterable[tuple[str, str | None]],
) -> dict[str, Any]:
    """Validate the import-time watch against every staged source."""
    clean = validate_watch_config(config)
    folder = Path(clean["folder_path"])
    sources = list(source_names_and_paths)
    if not sources:
        raise ValueError("Folder tracking requires at least one staged source.")
    for filename, source_path in sources:
        if not source_path:
            raise ValueError("Folder tracking requires source paths from one local folder.")
        path = Path(display_source_path(resolved_source_io_path(source_path)))
        if path.parent != folder:
            raise ValueError("All tracked sources must be in the same parent folder.")
        if not _matches_extension(path, clean["extensions"]):
            raise ValueError("All tracked sources must use one of the configured extensions.")
        if not matches_filename(filename or path.name, clean["pattern_kind"], clean["pattern"]):
            raise ValueError(f"The selected source {filename or path.name} does not match the filename pattern.")
    return clean


def matches_filename(filename: str, pattern_kind: str, pattern: str) -> bool:
    if pattern_kind == "regex":
        return re.search(pattern, filename) is not None
    return fnmatch.fnmatchcase(filename.casefold(), pattern.casefold())


def _natural_filename_key(filename: str) -> tuple[tuple[int, object], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", filename)
        if part
    )


def parse_source_timestamp(value: object) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                parsed = None
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def candidate_order_key(
    filename: str,
    source_timestamp: object,
    file_hash: str,
    ordering_rule: str = DEFAULT_ORDERING,
) -> tuple[Any, ...]:
    name_key = _natural_filename_key(filename)
    if ordering_rule == "filename":
        return name_key, file_hash.casefold()
    timestamp = parse_source_timestamp(source_timestamp)
    return (
        timestamp is None,
        timestamp if timestamp is not None else 0.0,
        name_key,
        file_hash.casefold(),
    )


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
# Above this many UTF-16 code units a path may take the extended spelling, which
# resolving keeps; such files are resolved one by one (see ``source_io_path``).
_JOIN_LIMIT_UNITS = 2 * (260 - 12)
_LISTING_THREADS = 6


@dataclass
class _FolderListing:
    """One read of a watched folder, shared by every watch on it (Spec 138.2 S6)."""

    is_dir: bool
    files: list[Path] = field(default_factory=list)
    complete: bool = False
    # The resolved path of each listed regular file, by its listed path. A
    # file not here (a link, a reparse point, a name Win32 would rewrite, a
    # long path) is resolved on its own, as before.
    resolved: dict[Path, str] = field(default_factory=dict)


def _list_folder(folder_path: str) -> _FolderListing:
    """List a folder once; the resolved folder joined with each plain name is that file's resolved path.

    Resolving the folder and the file both return the on-disk spelling, and the
    listing gives each name in it, so for a regular file the join equals
    ``resolve()`` without opening the file.
    """
    root = source_io_path(folder_path)
    if not root.is_dir():
        return _FolderListing(is_dir=False)
    listing = _FolderListing(is_dir=True)
    try:
        resolved_root = str(root.resolve())
    except (OSError, ValueError):
        resolved_root = None
    if resolved_root is not None and (resolved_root.startswith("\\\\?\\") or resolved_root.startswith("\\\\.\\")):
        resolved_root = None
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                path = source_io_path(root / entry.name)
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                listing.files.append(path)
                if resolved_root is None or str(path).startswith("\\\\?\\"):
                    continue
                name = entry.name
                if name.endswith((".", " ")):
                    continue
                try:
                    if entry.is_symlink() or getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                except OSError:
                    continue
                joined = os.path.join(resolved_root, name)
                if len(joined.encode("utf-16-le", errors="surrogatepass")) >= _JOIN_LIMIT_UNITS:
                    continue
                listing.resolved[path] = joined
    except OSError:
        return listing
    listing.complete = True
    return listing


def _list_folders(folder_paths: Iterable[str]) -> dict[str, _FolderListing]:
    """Each distinct folder once; folders on a network share or mapped network drive in parallel."""
    distinct = list(dict.fromkeys(folder_paths))
    remote = [folder for folder in distinct if network_paths.is_network_path(folder)]
    listings: dict[str, _FolderListing] = {}
    if len(remote) > 1:
        with ThreadPoolExecutor(min(_LISTING_THREADS, len(remote)), thread_name_prefix="folder-watch-list") as pool:
            listings.update(zip(remote, pool.map(_list_folder, remote)))
    for folder in distinct:
        if folder not in listings:
            listings[folder] = _list_folder(folder)
    return listings


def _resolved(path: Path, folder: _FolderListing | None) -> str:
    joined = folder.resolved.get(path) if folder is not None else None
    return joined if joined is not None else str(path.resolve())


def _iter_files(
    watch: CellFolderWatch, listing: dict[str, bool] | None = None, folder: _FolderListing | None = None,
) -> Iterable[Path]:
    """The folder's files; ``listing["complete"]`` is set once the whole listing was read."""
    if folder is not None:
        yield from folder.files
        if listing is not None and folder.complete:
            listing["complete"] = True
        return
    root = source_io_path(watch.folder_path)
    try:
        for entry in root.iterdir():
            path = source_io_path(entry)
            if path.is_file():
                yield path
    except OSError:
        return
    if listing is not None:
        listing["complete"] = True


def preview_watch_files(config: dict[str, Any], *, limit: int = 200) -> dict[str, Any]:
    """Return a bounded display-only listing for the settings dialog."""
    clean = validate_watch_config(config)
    root = source_io_path(clean["folder_path"])
    if not root.is_dir():
        return {
            "files": [],
            "truncated": False,
            "error": f"Folder is missing or unavailable: {clean['folder_path']}",
        }
    try:
        paths = [path for path in root.iterdir() if source_io_path(path).is_file()]
    except OSError:
        paths = []
    matching = sorted(
        (
            path
            for path in paths
            if _matches_extension(path, clean["extensions"])
            and matches_filename(path.name, clean["pattern_kind"], clean["pattern"])
        ),
        key=lambda path: str(path.relative_to(root)).casefold(),
    )
    bounded = matching[: max(1, int(limit))]
    return {
        "files": [
            {
                "path": display_source_path(resolved_source_io_path(path)),
                "filename": path.name,
                "relative_path": path.relative_to(root).as_posix(),
            }
            for path in bounded
        ],
        "truncated": len(matching) > len(bounded),
        "error": None,
    }


def holds_later_files(candidate: CellFolderWatchCandidate) -> bool:
    """A waiting file, or one that was waiting and now waits to settle (review round 5, L1)."""
    if candidate.status in PRUNABLE_WAITING_STATUSES:
        return True
    return candidate.status == "pending_stability" and candidate.stability_state == HOLDING_STABILITY_STATE


def _waiting_order_key(candidate: CellFolderWatchCandidate) -> tuple[Any, ...]:
    """Order among files not yet read: their names (nothing else is known)."""
    return _natural_filename_key(candidate.filename or ""), candidate.id or 0


def _candidate_payload(candidate: CellFolderWatchCandidate) -> dict[str, Any]:
    return {
        "id": candidate.id,
        "path": candidate.path,
        "filename": candidate.filename,
        "hash": candidate.hash,
        "first_seen_at": _aware(candidate.first_seen_at).isoformat() if candidate.first_seen_at else None,
        "last_seen_at": _aware(candidate.last_seen_at).isoformat() if candidate.last_seen_at else None,
        "stability_state": candidate.stability_state,
        "status": candidate.status,
        "message": candidate.message,
        "attempt_count": candidate.attempt_count,
    }


def watch_payload(
    watch: CellFolderWatch | None,
    *,
    global_monitor_enabled: bool,
    automation_paused: bool = False,
) -> dict[str, Any] | None:
    if watch is None:
        return None
    if not watch.enabled:
        status = "disabled"
        status_message = "Folder tracking is disabled."
    elif not global_monitor_enabled:
        status = "paused"
        status_message = "Tracking paused — source monitoring is disabled."
    elif automation_paused:
        status = "paused"
        status_message = "Tracking paused — background automation is paused."
    else:
        status = "active"
        status_message = None
    return {
        "id": watch.id,
        "cell_id": watch.cell_id,
        "folder_path": watch.folder_path,
        "enabled": watch.enabled,
        "pattern_kind": watch.pattern_kind,
        "pattern": watch.pattern,
        "extensions": watch.extensions,
        "source_formats": watch.source_formats,
        "ordering_rule": watch.ordering_rule,
        "status": status,
        "status_message": status_message,
        "last_scan_at": _aware(watch.last_scan_at).isoformat() if watch.last_scan_at else None,
        "last_status": watch.last_status,
        "last_error": watch.last_error,
        "folder_last_seen_at": _aware(watch.folder_last_seen_at).isoformat()
        if watch.folder_last_seen_at
        else None,
        "consecutive_failures": watch.consecutive_failures,
        "candidates": [
            _candidate_payload(candidate)
            for candidate in watch.candidates
        ],
    }


def initialize_watch_baseline(db: Session, watch: CellFolderWatch) -> int:
    """Park matching files already present when a watch is created.

    The candidate table is the durable baseline: ignored rows remain visible in
    the Cell's tracking panel and can be explicitly retried later. Existing
    source paths are excluded because they were selected and attached as part
    of the same import.
    """
    _test, links = _source_chain(db, watch.cell_id)
    existing_paths = {
        str(resolved_source_io_path(link.file.path))
        for link in links
        if link.file is not None
    }
    created = 0
    now = utcnow()
    folder = _list_folder(watch.folder_path)
    known = {
        path for (path,) in db.query(CellFolderWatchCandidate.path).filter(CellFolderWatchCandidate.watch_id == watch.id)
    }
    for path in _iter_files(watch, folder=folder):
        # Names first: an unrelated file is never resolved or read (Spec 138.2 S6).
        if not _matches_extension(path, watch.extensions):
            continue
        if not matches_filename(path.name, watch.pattern_kind, watch.pattern):
            continue
        normalized = _resolved(path, folder)
        if normalized in existing_paths or normalized in known:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        db.add(
            CellFolderWatchCandidate(
                watch_id=watch.id,
                path=normalized,
                filename=path.name,
                first_seen_at=now,
                last_seen_at=now,
                stability_state="stable",
                observed_size=stat.st_size,
                observed_mtime_ns=stat.st_mtime_ns,
                status="ignored",
                message=BASELINE_CANDIDATE_MESSAGE,
            )
        )
        known.add(normalized)
        created += 1
    if created:
        db.flush()
    return created


def create_or_update_watch(
    db: Session,
    cell_id: int,
    config: dict[str, Any],
) -> CellFolderWatch:
    clean = validate_watch_config(config)
    watch = db.query(CellFolderWatch).filter(CellFolderWatch.cell_id == cell_id).one_or_none()
    is_new = watch is None
    if watch is None:
        watch = CellFolderWatch(cell_id=cell_id)
        db.add(watch)
    for key, value in clean.items():
        setattr(watch, key, value)
    watch.last_error = None
    watch.consecutive_failures = 0
    db.flush()
    if is_new:
        initialize_watch_baseline(db, watch)
    else:
        prune_unmatched_waiting(db, watch)
    return watch


def prune_unmatched_waiting(db: Session, watch: CellFolderWatch) -> int:
    """Drop waiting entries the watch's extensions or filename pattern no longer match.

    Review round 6 (L3): after the watch's settings change, the folder check
    filters those files out and would never re-mark them, so they would hold
    real files back. Names only; no file is touched.
    """
    removed = 0
    for candidate in (
        db.query(CellFolderWatchCandidate)
        .filter(
            CellFolderWatchCandidate.watch_id == watch.id,
            CellFolderWatchCandidate.status.in_(sorted({*PRUNABLE_WAITING_STATUSES, "pending_stability"})),
        )
        .all()
    ):
        if not holds_later_files(candidate):
            continue
        path = Path(candidate.path)
        if _matches_extension(path, watch.extensions) and matches_filename(
            path.name, watch.pattern_kind, watch.pattern
        ):
            continue
        db.delete(candidate)
        removed += 1
    if removed:
        db.flush()
    return removed


def _candidate_for(
    db: Session, watch_id: int, path: str, known: dict[str, CellFolderWatchCandidate] | None = None,
) -> CellFolderWatchCandidate:
    if known is not None:
        candidate = known.get(path)
    else:
        candidate = (
            db.query(CellFolderWatchCandidate)
            .filter(
                CellFolderWatchCandidate.watch_id == watch_id,
                CellFolderWatchCandidate.path == path,
            )
            .one_or_none()
        )
    if candidate is not None:
        return candidate
    now = utcnow()
    candidate = CellFolderWatchCandidate(
        watch_id=watch_id,
        path=path,
        filename=Path(path).name,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(candidate)
    db.flush()
    if known is not None:
        known[path] = candidate
    return candidate


def _mark_candidate(
    candidate: CellFolderWatchCandidate,
    *,
    status: str,
    message: str | None = None,
    attempt: bool = False,
    holds_order: bool = False,
) -> None:
    candidate.status = status
    candidate.message = message
    if status == "pending_stability":
        candidate.stability_state = HOLDING_STABILITY_STATE if holds_order else "pending"
    else:
        candidate.stability_state = "stable"
    if attempt:
        candidate.attempt_count += 1


def _source_chain(db: Session, cell_id: int) -> tuple[Test, list[TestFile]]:
    test = db.query(Test).filter(Test.cell_id == cell_id).order_by(Test.id).one_or_none()
    if test is None:
        raise ValueError("The watched Cell no longer has its internal source chain.")
    links = (
        db.query(TestFile)
        .filter(TestFile.test_id == test.id)
        .order_by(TestFile.position)
        .all()
    )
    return test, links


def _candidate_request(candidate: CellFolderWatchCandidate, inspection: Any):
    from ..routers.files import ContinuationInspectSourceRequest, ImportIdentityReceipt

    return ContinuationInspectSourceRequest(
        staged_name=f"folder-watch-{candidate.watch_id}-{candidate.id}",
        source_path=candidate.path,
        inspection=ImportIdentityReceipt(
            hash=inspection.hash,
            size=inspection.size,
            mtime_ns=inspection.mtime_ns,
        ),
        allow_metadata_only=False,
    )


def _finding_message(analysis: dict[str, Any], severity: str) -> str | None:
    messages = [
        str(item.get("message") or item.get("title") or "Continuation validation failed.")
        for item in analysis.get("findings") or []
        if item.get("severity") == severity
    ]
    return "; ".join(messages) if messages else None


def _end_write_transaction(db: Session) -> None:
    """Commit what this check has written so far (Spec 131 review round 7, M1).

    Called before a file is read (with Download without asking on, a read may
    be a download) and before the chain is inspected: SQLite holds one writer at
    a time, so an open write transaction there would make every other writer
    wait and fail with "database is locked" for the whole read. The session neither autoflushes
    nor expires on commit, so what follows writes in short transactions only.
    """
    db.commit()


def _ignored_now(db: Session, candidates: list[CellFolderWatchCandidate]) -> set[int]:
    """Ids among `candidates` the user ignored since this check last wrote them.

    The check commits before every read (`_end_write_transaction`), so an
    Ignore can land in between; this reads the stored status, not the session's.
    """
    ids = [candidate.id for candidate in candidates if candidate.id is not None]
    if not ids:
        return set()
    rows = db.query(CellFolderWatchCandidate.id).filter(
        CellFolderWatchCandidate.id.in_(ids),
        CellFolderWatchCandidate.status == "ignored",
    )
    ignored = {row[0] for row in rows}
    for candidate in candidates:
        if candidate.id in ignored:
            db.expire(candidate)  # the session's copy must not write back the old status
    return ignored


def _scan_one_watch(
    db: Session,
    watch: CellFolderWatch,
    *,
    now: datetime,
    stability_seconds: float,
    retry_count: int,
    folder: _FolderListing | None = None,
) -> dict[str, int | str]:
    if folder is None:
        folder = _list_folder(watch.folder_path)
    if not folder.is_dir:
        watch.last_scan_at = now
        watch.last_status = "folder_missing"
        watch.last_error = f"Folder is missing or unavailable: {watch.folder_path}"
        watch.consecutive_failures += 1
        return {"status": "folder_missing", "attached": 0, "pending": 0}

    watch.folder_last_seen_at = now
    watch.last_error = None
    prune_unmatched_waiting(db, watch)
    _test, links = _source_chain(db, watch.cell_id)
    existing_paths = {
        str(resolved_source_io_path(link.file.path))
        for link in links
        if link.file is not None
    }
    existing_hashes = {link.file.hash for link in links if link.file is not None}
    candidates: list[tuple[CellFolderWatchCandidate, Any]] = []
    waiting_unread: list[CellFolderWatchCandidate] = []
    listed_paths: set[str] = set()
    to_inspect: list[tuple[Path, str, CellFolderWatchCandidate]] = []
    listing = {"complete": False}
    pending = 0
    unresolved = 0
    # Spec 138.2 S6: this watch's entries in one query, looked up by path.
    known = {
        candidate.path: candidate
        for candidate in db.query(CellFolderWatchCandidate).filter(CellFolderWatchCandidate.watch_id == watch.id)
    }

    for path in _iter_files(watch, listing, folder):
        normalized = _resolved(path, folder)
        listed_paths.add(normalized)
        if normalized in existing_paths:
            stale = known.pop(normalized, None)
            if stale is not None:
                db.query(CellFolderWatchCandidate).filter(
                    CellFolderWatchCandidate.id == stale.id,
                ).delete(synchronize_session=False)
            continue
        if not _matches_extension(path, watch.extensions):
            continue
        if not matches_filename(path.name, watch.pattern_kind, watch.pattern):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        candidate = _candidate_for(db, watch.id, normalized, known)
        candidate.filename = path.name
        if candidate.status == "ignored":
            candidate.last_seen_at = now
            continue
        signature_changed = (
            candidate.observed_size != stat.st_size
            or candidate.observed_mtime_ns != stat.st_mtime_ns
        )
        if signature_changed:
            holds = holds_later_files(candidate)
            candidate.observed_size = stat.st_size
            candidate.observed_mtime_ns = stat.st_mtime_ns
            candidate.first_seen_at = now
            candidate.last_seen_at = now
            candidate.hash = None
            candidate.attempt_count = 0
            _mark_candidate(candidate, status="pending_stability", message="Waiting for the file to stop changing.",
                            holds_order=holds)
            if holds:
                waiting_unread.append(candidate)
            pending += 1
            continue
        candidate.last_seen_at = now
        if candidate.status in TERMINAL_CANDIDATE_STATUSES and candidate.attempt_count >= retry_count:
            unresolved += 1
            continue
        first_seen = _aware(candidate.first_seen_at) or now
        if (now - first_seen).total_seconds() < max(0.0, stability_seconds):
            holds = holds_later_files(candidate)
            _mark_candidate(candidate, status="pending_stability", message="Waiting for the file to stop changing.",
                            holds_order=holds)
            if holds:
                waiting_unread.append(candidate)
            pending += 1
            continue
        # Spec 131 E: the shared guard, on the listing's stat: an online-only
        # file is not opened, hashed or downloaded unless Download without
        # asking is on. It waits until the user downloads it (131.1).
        refusal = import_inspection.online_only_refusal(
            normalized, allow_download=False, stat=stat, db=db,
        )
        if refusal is not None:
            _mark_candidate(candidate, status=ONLINE_ONLY_STATUS, message=online_only_candidate_message(refusal.size))
            waiting_unread.append(candidate)
            unresolved += 1
            continue
        to_inspect.append((path, normalized, candidate))

    if listing["complete"]:
        # Review round 3 (L3): a waiting entry whose file is gone from the
        # folder (deleted or renamed) no longer holds anything back.
        for candidate in (
            db.query(CellFolderWatchCandidate)
            .filter(
                CellFolderWatchCandidate.watch_id == watch.id,
                CellFolderWatchCandidate.status.in_(sorted(PRUNABLE_WAITING_STATUSES)),
            )
            .all()
        ):
            if candidate.path not in listed_paths:
                db.delete(candidate)
    # Review rounds 2 (M2) and 3 (L1): files still waiting unread (or settling
    # after waiting) hold back every later new file. The hold is decided before
    # a file is read, so a held file is not hashed, opened or copied until it can
    # follow. Filename order needs names only; with the start-time order every
    # other new file waits.
    earliest = min(waiting_unread, key=_waiting_order_key) if waiting_unread else None
    earliest_key = _natural_filename_key(earliest.filename or "") if earliest is not None else None
    late_holders: list[CellFolderWatchCandidate] = []
    for path, normalized, candidate in to_inspect:
        held = earliest is not None and (
            watch.ordering_rule != "filename"
            or _natural_filename_key(candidate.filename or "") > earliest_key
        )
        if held:
            candidate.hash = None
            _mark_candidate(
                candidate,
                status=WAITING_FOR_EARLIER_STATUS,
                message=waiting_for_earlier_message(
                    earliest.filename, watch.ordering_rule, online_only=earliest.status == ONLINE_ONLY_STATUS,
                ),
            )
            pending += 1
            continue
        _end_write_transaction(db)
        try:
            inspection = import_inspection.inspect_file(normalized)
        except import_inspection.SourceInspectionRejection as exc:
            candidate.last_seen_at = now
            _mark_candidate(candidate, status="malformed", message=str(exc), attempt=True)
            unresolved += 1
            continue
        try:
            post_inspection_stat = path.stat()
        except OSError:
            post_inspection_stat = None
        if (
            post_inspection_stat is None
            or post_inspection_stat.st_size != inspection.size
            or post_inspection_stat.st_mtime_ns != inspection.mtime_ns
        ):
            holds = holds_later_files(candidate)
            candidate.observed_size = post_inspection_stat.st_size if post_inspection_stat else None
            candidate.observed_mtime_ns = post_inspection_stat.st_mtime_ns if post_inspection_stat else None
            candidate.first_seen_at = now
            candidate.hash = None
            _mark_candidate(
                candidate,
                status="pending_stability",
                message="The file changed during inspection; waiting for it to settle.",
                holds_order=holds,
            )
            if holds:
                late_holders.append(candidate)
            pending += 1
            continue
        candidate.hash = inspection.hash
        candidate.last_seen_at = now
        metadata_format = str(inspection.metadata.get("source_format") or "").strip()
        if (
            watch.source_formats
            and metadata_format
            and metadata_format.casefold() not in {
                item.casefold() for item in watch.source_formats
            }
        ):
            _mark_candidate(
                candidate,
                status="unsupported",
                message=(
                    f"The file reports format {metadata_format}, but this watch expects "
                    f"{', '.join(watch.source_formats)}."
                ),
                attempt=True,
            )
            unresolved += 1
            continue
        if inspection.hash in existing_hashes:
            db.delete(candidate)
            continue
        registered = db.query(SourceFile).filter(SourceFile.hash == inspection.hash).one_or_none()
        if registered is not None and registered.test_link is not None:
            if registered.test_link.test.cell_id == watch.cell_id:
                db.delete(candidate)
                continue
            other_cell = registered.test_link.test.cell
            _mark_candidate(
                candidate,
                status="duplicate",
                message=f"This content is already registered to Cell {other_cell.name}.",
                attempt=True,
            )
            unresolved += 1
            continue
        candidates.append((candidate, inspection))

    if late_holders:
        # Review round 5 (L1): a waiting file that changed while it was read
        # in this check holds the files it would have held, here as well.
        late = min(late_holders, key=_waiting_order_key)
        late_key = _natural_filename_key(late.filename or "")
        kept: list[tuple[CellFolderWatchCandidate, Any]] = []
        for candidate, inspection in candidates:
            if watch.ordering_rule == "filename" and _natural_filename_key(candidate.filename or "") < late_key:
                kept.append((candidate, inspection))
                continue
            candidate.hash = None
            _mark_candidate(
                candidate,
                status=WAITING_FOR_EARLIER_STATUS,
                message=waiting_for_earlier_message(
                    late.filename, watch.ordering_rule, online_only=late.status == ONLINE_ONLY_STATUS,
                ),
            )
            pending += 1
        candidates = kept

    ordered = sorted(
        candidates,
        key=lambda item: candidate_order_key(
            item[0].filename,
            item[1].metadata.get("start_time"),
            item[1].hash,
            watch.ordering_rule,
        ),
    )
    if not ordered:
        watch.last_scan_at = now
        watch.last_status = (
            "candidates_pending"
            if unresolved
            else "ready" if pending == 0 else "waiting_for_stability"
        )
        watch.consecutive_failures = 0
        return {"status": watch.last_status, "attached": 0, "pending": pending}

    from ..routers import files

    requests = []
    inspected_candidates: list[tuple[CellFolderWatchCandidate, Any]] = []
    attachable: list[tuple[CellFolderWatchCandidate, Any]] = []
    stop_index: int | None = None
    ambiguous_index: int | None = None
    for index in range(len(ordered) - 1):
        first_candidate, first_inspection = ordered[index]
        second_candidate, second_inspection = ordered[index + 1]
        first_timestamp = parse_source_timestamp(first_inspection.metadata.get("start_time"))
        second_timestamp = parse_source_timestamp(second_inspection.metadata.get("start_time"))
        same_timestamp = (
            first_timestamp is None and second_timestamp is None
        ) or (
            first_timestamp is not None
            and second_timestamp is not None
            and first_timestamp == second_timestamp
        )
        same_name = first_candidate.filename.casefold() == second_candidate.filename.casefold()
        same_hash = first_inspection.hash.casefold() == second_inspection.hash.casefold()
        if same_name and same_hash and (watch.ordering_rule == "filename" or same_timestamp):
            message = (
                f"The ordering is ambiguous between {first_candidate.filename} and "
                f"{second_candidate.filename}; rename one file or choose another ordering rule."
            )
            _mark_candidate(first_candidate, status="ambiguous_order", message=message, attempt=True)
            _mark_candidate(second_candidate, status="ambiguous_order", message=message, attempt=True)
            ambiguous_index = index
            break
    for index, item in enumerate(ordered):
        candidate, inspection = item
        if index == ambiguous_index:
            inspected_candidates.append(item)
            stop_index = index
            break
        try:
            current_stat = Path(candidate.path).stat()
        except OSError:
            current_stat = None
        if (
            current_stat is None
            or current_stat.st_size != inspection.size
            or current_stat.st_mtime_ns != inspection.mtime_ns
        ):
            candidate.observed_size = current_stat.st_size if current_stat else None
            candidate.observed_mtime_ns = current_stat.st_mtime_ns if current_stat else None
            candidate.first_seen_at = now
            candidate.hash = None
            _mark_candidate(
                candidate,
                status="pending_stability",
                message="The file changed before attachment; waiting for it to settle.",
            )
            inspected_candidates.append(item)
            stop_index = index
            break
        request = _candidate_request(candidate, inspection)
        requests.append(request)
        inspected_candidates.append(item)
        _end_write_transaction(db)
        try:
            analysis = files.inspect_cell_continuation_sources(
                watch.cell_id,
                files.ContinuationInspectRequest(sources=list(requests)),
                db,
            )
        except Exception as exc:
            _mark_candidate(candidate, status="attach_failed", message=str(exc), attempt=True)
            stop_index = index
            break
        if not analysis.get("inspection_complete"):
            _mark_candidate(
                candidate,
                status="attach_failed",
                message="Continuation inspection is still preparing; the watcher will retry.",
                attempt=True,
            )
            stop_index = index
            break
        blocking = _finding_message(analysis, "blocking")
        confirmation = _finding_message(analysis, "confirmation")
        if blocking:
            _mark_candidate(candidate, status="blocked_by_finding", message=blocking, attempt=True)
            stop_index = index
            break
        if confirmation:
            _mark_candidate(candidate, status="needs_confirmation", message=confirmation, attempt=True)
            stop_index = index
            break
        if not analysis.get("can_submit"):
            _mark_candidate(candidate, status="attach_failed", message="The continuation chain is not ready for automatic attachment.", attempt=True)
            stop_index = index
            break
        attachable.append(item)

    if stop_index is not None:
        for candidate, _inspection in ordered[stop_index + 1 :]:
            if candidate.status != "ambiguous_order":
                _mark_candidate(
                    candidate,
                    status="blocked_by_finding",
                    message="Attachment stopped at an earlier candidate; resolve it before continuing.",
                )
    # An Ignore that landed while the chain was inspected wins: attach only the
    # files ahead of it; the rest are checked again next time.
    ignored = _ignored_now(db, [candidate for candidate, _inspection in attachable])
    for index, (candidate, _inspection) in enumerate(attachable):
        if candidate.id in ignored:
            attachable = attachable[:index]
            if not attachable and stop_index is None:
                remaining = len(ordered) - 1
                watch.last_scan_at = now
                watch.last_status = "ready" if remaining == 0 else "waiting_for_stability"
                watch.consecutive_failures = 0
                return {"status": watch.last_status, "attached": 0, "pending": remaining}
            break
    if not attachable:
        watch.last_scan_at = now
        watch.last_status = "candidates_pending"
        watch.last_error = "One or more matching files need attention before attachment."
        watch.consecutive_failures += 1
        return {"status": watch.last_status, "attached": 0, "pending": len(ordered)}

    attach_requests = [_candidate_request(candidate, inspection) for candidate, inspection in attachable]
    try:
        files.attach_cell_continuations(
            watch.cell_id,
            files.AttachContinuationsRequest(sources=attach_requests),
            db,
        )
    except Exception as exc:
        db.rollback()
        for candidate, _inspection in attachable:
            _mark_candidate(candidate, status="attach_failed", message=str(exc), attempt=True)
        watch.last_scan_at = now
        watch.last_status = "attach_failed"
        watch.last_error = str(exc)
        watch.consecutive_failures += 1
        return {"status": watch.last_status, "attached": 0, "pending": len(ordered)}

    ignored = _ignored_now(db, [candidate for candidate, _inspection in attachable])
    for candidate, _inspection in attachable:
        if candidate.id not in ignored:
            db.delete(candidate)
    watch.last_scan_at = now
    watch.last_status = "attached"
    watch.last_error = None
    watch.consecutive_failures = 0
    return {"status": watch.last_status, "attached": len(attachable), "pending": max(0, len(ordered) - len(attachable))}


def run_folder_watch_pass(
    db: Session,
    *,
    monitor_enabled: bool,
    automation_paused: bool,
    stability_seconds: float,
    retry_count: int,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run one pass from the existing source-monitor scheduler thread."""
    if not monitor_enabled or automation_paused:
        return []
    current = now or utcnow()
    watches = db.query(CellFolderWatch).filter(CellFolderWatch.enabled == True).all()  # noqa: E712
    results: list[dict[str, Any]] = []
    # Spec 138.2 S6: each distinct folder is listed once for every watch on it.
    listings = _list_folders(watch.folder_path for watch in watches)
    for watch in watches:
        try:
            result = _scan_one_watch(
                db,
                watch,
                now=current,
                stability_seconds=stability_seconds,
                retry_count=max(1, int(retry_count)),
                folder=listings.get(watch.folder_path),
            )
        except Exception as exc:
            db.rollback()
            watch = db.query(CellFolderWatch).filter(CellFolderWatch.id == watch.id).one_or_none()
            if watch is not None:
                watch.last_scan_at = current
                watch.last_status = "failed"
                watch.last_error = str(exc)
                watch.consecutive_failures += 1
                result = {"status": "failed", "attached": 0, "pending": 0}
            else:
                result = {"status": "failed", "attached": 0, "pending": 0}
        db.commit()
        results.append({"watch_id": watch.id, **result})
    return results


def reset_candidate(db: Session, cell_id: int, candidate_id: int) -> CellFolderWatchCandidate:
    candidate = (
        db.query(CellFolderWatchCandidate)
        .join(CellFolderWatch)
        .filter(
            CellFolderWatch.cell_id == cell_id,
            CellFolderWatchCandidate.id == candidate_id,
        )
        .one_or_none()
    )
    if candidate is None:
        raise ValueError("Folder-tracking candidate was not found.")
    now = utcnow()
    # Review round 6 (L2): a Retry on a file that holds later files back (one
    # waiting to settle after it was waiting) keeps holding them, so a later
    # file is never appended ahead of it.
    holds = holds_later_files(candidate)
    candidate.status = "pending_stability"
    candidate.stability_state = HOLDING_STABILITY_STATE if holds else "pending"
    candidate.message = None
    candidate.attempt_count = 0
    candidate.first_seen_at = now
    candidate.last_seen_at = now
    return candidate


def delete_candidate(db: Session, cell_id: int, candidate_id: int) -> bool:
    candidate = (
        db.query(CellFolderWatchCandidate)
        .join(CellFolderWatch)
        .filter(
            CellFolderWatch.cell_id == cell_id,
            CellFolderWatchCandidate.id == candidate_id,
        )
        .one_or_none()
    )
    if candidate is None:
        return False
    candidate.status = "ignored"
    candidate.stability_state = "stable"
    candidate.message = "Ignored by the user. Retry to inspect it again."
    return True
