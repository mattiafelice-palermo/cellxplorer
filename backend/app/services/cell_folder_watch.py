"""Per-Cell folder discovery for continued imports.

The watcher owns candidate discovery and durable failure state. Scientific source
registration remains in the continuation lifecycle endpoints; this service only
hands those endpoints a stable, inspected source batch.
"""
from __future__ import annotations

import fnmatch
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from ..models import CellFolderWatch, CellFolderWatchCandidate, SourceFile, Test, TestFile
from . import cloud_files, import_inspection, parsing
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
# Spec 131 E: a new online-only (OneDrive/SharePoint) file waits for the user's
# Append, because inspecting it downloads it. Append marks it approved; the next
# folder check downloads, inspects and appends it. Download without asking skips
# the wait. Neither status is terminal: a waiting file is looked at (by stat
# only) on every pass, so one the user downloads goes ahead on its own.
ONLINE_ONLY_STATUS = "online_only"
DOWNLOAD_APPROVED_STATUS = "download_approved"
DOWNLOAD_APPROVED_MESSAGE = "Waiting to download and append."
# Spec 131 review round 2 (M2): a file that waits because it is online only
# keeps its place in the order. Every later new file of the same folder waits
# for it (with the default timestamp ordering, whose key needs the unread
# file's start time, every other new file), and Append is offered only on the
# earliest waiting file, so sources are never appended out of order.
WAITING_FOR_EARLIER_STATUS = "waiting_for_earlier"
UNREAD_WAITING_STATUSES = frozenset({ONLINE_ONLY_STATUS, DOWNLOAD_APPROVED_STATUS})
# Review round 4 (H1): with the start-time order, an appended (approved)
# online-only file is read even while other online-only files still wait
# unread: only reading it makes its start time known. It then waits, keeping
# its approval, until every waiting file is read, and they are appended
# together in start-time order. Append moves on to the next unread file.
READ_WAITING_STATUS = "read_waiting_for_order"
APPROVED_STATUSES = frozenset({DOWNLOAD_APPROVED_STATUS, READ_WAITING_STATUS})
# Review round 3 (L3): waiting entries whose file a complete folder listing no
# longer shows (deleted or renamed) are dropped, so they hold nothing back. An
# Append's check lists the whole folder too, so appending a vanished file drops
# it and Append moves on to the next file.
PRUNABLE_WAITING_STATUSES = frozenset(
    {ONLINE_ONLY_STATUS, DOWNLOAD_APPROVED_STATUS, WAITING_FOR_EARLIER_STATUS, READ_WAITING_STATUS}
)
# Review round 5 (L1): a waiting file whose size or modified time moves goes
# back to a stability wait, but it still holds every file it held before, so a
# later file is never appended ahead of it. The wait is marked in
# `stability_state` (no schema change); it ends when the file settles and is
# either refused as online only again (and waits) or read.
HOLDING_STABILITY_STATE = "pending_holds_order"
# Spec 131 review round 9 (M1): an Append's check waits for the cache builds its
# continuation inspection started (bounded, and cut short at shutdown) instead
# of leaving the file "still preparing" for a watcher that may never run (with
# source monitoring off, paused or this tracking turned off). A file still
# preparing when the wait ends is marked with this `stability_state` (no schema
# change); Retry or Append on it runs the Append's check again at once.
APPEND_PREPARE_WAIT_SECONDS = 180.0
APPEND_PREPARE_POLL_SECONDS = 1.0
APPEND_PREPARING_STATE = "append_preparing"
logger = logging.getLogger(__name__)
# One folder pass at a time: the scheduler's and an Append's.
_pass_lock = threading.Lock()
# Set at shutdown: an Append's wait for cache builds ends at once.
_append_stop = threading.Event()


def stop_append_waits() -> None:
    """Ends any Append's wait for cache preparation (backend shutdown)."""
    _append_stop.set()


def _builds_in_flight(analysis: dict[str, Any]) -> bool:
    """Whether the inspection is incomplete only because a cache build it started is still running."""
    return any(
        source.get("inspection_status") == "pending"
        and source.get("cache_build_status") in {"started", "building"}
        for source in analysis.get("sources") or []
    )


def append_preparing_message(minutes: float) -> str:
    return (
        f"Still preparing this file for the Cell after {max(1, round(minutes))} minutes. "
        "Retry to append it."
    )


def append_preparing_follower_message(filename: str) -> str:
    return f"Waiting for {filename} to finish preparing. Retry appends these files in order."


def waiting_for_earlier_message(filename: str, ordering_rule: str) -> str:
    if ordering_rule == "filename":
        return (
            f"Waiting for {filename}, which comes first and is stored online only. "
            "Append it first; this file follows on its own."
        )
    return (
        f"Waiting for {filename}, which is stored online only: its place in the order is "
        "known only once it is read. Append it first; this file follows on its own."
    )


def read_waiting_message(filename: str) -> str:
    return (
        f"Read. Waiting for {filename}, which is stored online only: the order of these files "
        f"is known only once each is read. Append {filename}; this file follows in order."
    )


def online_only_candidate_message(size: int | None) -> str:
    return (
        f"Stored online only (OneDrive or SharePoint, {cloud_files.format_download_size(size)}). "
        "Append downloads it to this computer and adds it to this Cell."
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


def _iter_files(watch: CellFolderWatch, listing: dict[str, bool] | None = None) -> Iterable[Path]:
    """The folder's files; ``listing["complete"]`` is set once the whole listing was read."""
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


def earliest_waiting_candidate(
    candidates: Iterable[CellFolderWatchCandidate],
) -> CellFolderWatchCandidate | None:
    waiting = [candidate for candidate in candidates if candidate.status in UNREAD_WAITING_STATUSES]
    return min(waiting, key=_waiting_order_key) if waiting else None


def _candidate_payload(
    candidate: CellFolderWatchCandidate,
    earliest_waiting: CellFolderWatchCandidate | None = None,
) -> dict[str, Any]:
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
        "size": candidate.observed_size,
        # Review round 2 (M2): Append only on the earliest waiting file.
        # Review round 3 (L2): an approved file is offered again too; the
        # panel shows it only once its Append has stalled.
        "can_append": (
            candidate.status in UNREAD_WAITING_STATUSES
            and earliest_waiting is not None
            and earliest_waiting.id == candidate.id
        ),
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
    earliest_waiting = earliest_waiting_candidate(watch.candidates)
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
            _candidate_payload(candidate, earliest_waiting)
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
    for path in _iter_files(watch):
        normalized = str(path.resolve())
        if normalized in existing_paths:
            continue
        if not _matches_extension(path, watch.extensions):
            continue
        if not matches_filename(path.name, watch.pattern_kind, watch.pattern):
            continue
        existing = (
            db.query(CellFolderWatchCandidate)
            .filter(
                CellFolderWatchCandidate.watch_id == watch.id,
                CellFolderWatchCandidate.path == normalized,
            )
            .one_or_none()
        )
        if existing is not None:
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
    real files back (and Append on them would find nothing). Names only; no
    file is touched.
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


def _candidate_for(db: Session, watch_id: int, path: str) -> CellFolderWatchCandidate:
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

    Called before a file is read (an Append's read is a download) and before the
    chain is inspected: SQLite holds one writer at a time, so an open write
    transaction there would make every other writer wait and fail with
    "database is locked" for the whole download. The session neither autoflushes
    nor expires on commit, so what follows writes in short transactions only.
    """
    db.commit()


def _scan_one_watch(
    db: Session,
    watch: CellFolderWatch,
    *,
    now: datetime,
    stability_seconds: float,
    retry_count: int,
    only_paths: set[str] | None = None,
    prepare_wait_seconds: float = 0.0,
) -> dict[str, int | str]:
    """Check one tracked folder; ``only_paths`` limits it to those candidates (an Append).

    ``prepare_wait_seconds`` (an Append's check only) is the shared budget for
    waiting on the cache builds the continuation inspection starts.
    """
    prepare_deadline = time.monotonic() + prepare_wait_seconds if prepare_wait_seconds > 0 else None
    root = source_io_path(watch.folder_path)
    if not root.is_dir():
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
    checked_paths: set[str] = set()
    to_inspect: list[tuple[Path, str, CellFolderWatchCandidate, bool]] = []
    listing = {"complete": False}
    pending = 0
    unresolved = 0

    for path in _iter_files(watch, listing):
        normalized = str(path.resolve())
        listed_paths.add(normalized)
        if only_paths is not None and normalized not in only_paths:
            continue
        checked_paths.add(normalized)
        if normalized in existing_paths:
            db.query(CellFolderWatchCandidate).filter(
                CellFolderWatchCandidate.watch_id == watch.id,
                CellFolderWatchCandidate.path == normalized,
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
        candidate = _candidate_for(db, watch.id, normalized)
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
        # file is not opened, hashed or downloaded until the user appends it.
        # Review round 4 (H1): a file read while waiting for the others keeps
        # the user's approval, so it is never refused again.
        download_approved = candidate.status in APPROVED_STATUSES
        refusal = import_inspection.online_only_refusal(
            normalized, allow_download=download_approved, stat=stat, db=db,
        )
        if refusal is not None:
            _mark_candidate(candidate, status=ONLINE_ONLY_STATUS, message=online_only_candidate_message(refusal.size))
            waiting_unread.append(candidate)
            unresolved += 1
            continue
        to_inspect.append((path, normalized, candidate, download_approved))

    # Review round 2 (M2): files of the folder still waiting unread (also the
    # ones an Append's narrow check skipped) hold back every later new file.
    # Review round 5 (L1): so does a waiting file now waiting to settle.
    listed_waiting = [
        candidate
        for candidate in db.query(CellFolderWatchCandidate)
        .filter(
            CellFolderWatchCandidate.watch_id == watch.id,
            CellFolderWatchCandidate.status.in_(sorted({*UNREAD_WAITING_STATUSES, "pending_stability"})),
        )
        .all()
        if candidate.path in listed_paths
        and candidate.path not in checked_paths
        and (candidate.status in UNREAD_WAITING_STATUSES or holds_later_files(candidate))
    ]
    waiting_unread.extend(listed_waiting)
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
    # Review round 3 (L1): the hold is decided before a file is read, so a held
    # file is not hashed, opened or copied until it can follow. Filename order
    # needs names only; with the start-time order every other new file waits.
    # Review round 4 (H1): except an approved file, which is read (downloaded)
    # first and held after reading, so its approval is never lost.
    earliest = min(waiting_unread, key=_waiting_order_key) if waiting_unread else None
    earliest_key = _natural_filename_key(earliest.filename or "") if earliest is not None else None
    late_holders: list[CellFolderWatchCandidate] = []
    for path, normalized, candidate, approved in to_inspect:
        held = earliest is not None and (
            watch.ordering_rule != "filename"
            or _natural_filename_key(candidate.filename or "") > earliest_key
        )
        if held and approved and candidate.status == READ_WAITING_STATUS and candidate.hash:
            # Already read in an earlier check: not read again until it can follow.
            _mark_candidate(candidate, status=READ_WAITING_STATUS, message=read_waiting_message(earliest.filename))
            pending += 1
            continue
        if held and not approved:
            candidate.hash = None
            _mark_candidate(
                candidate,
                status=WAITING_FOR_EARLIER_STATUS,
                message=waiting_for_earlier_message(earliest.filename, watch.ordering_rule),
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
        if held:
            _mark_candidate(candidate, status=READ_WAITING_STATUS, message=read_waiting_message(earliest.filename))
            pending += 1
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
            if candidate.status in APPROVED_STATUSES:
                # Read with the user's approval: it keeps the approval and hash.
                _mark_candidate(candidate, status=READ_WAITING_STATUS, message=read_waiting_message(late.filename))
                pending += 1
                continue
            candidate.hash = None
            _mark_candidate(
                candidate,
                status=WAITING_FOR_EARLIER_STATUS,
                message=waiting_for_earlier_message(late.filename, watch.ordering_rule),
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
    preparing_stop: CellFolderWatchCandidate | None = None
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
        was_preparing = candidate.stability_state == APPEND_PREPARING_STATE
        try:
            analysis = files.inspect_cell_continuation_sources(
                watch.cell_id,
                files.ContinuationInspectRequest(sources=list(requests)),
                db,
            )
            # Review round 9 (M1): an Append's check waits for the builds it
            # started, then inspects again, rather than ending "still preparing".
            while (
                prepare_deadline is not None
                and not analysis.get("inspection_complete")
                and _builds_in_flight(analysis)
            ):
                remaining = prepare_deadline - time.monotonic()
                if remaining <= 0 or _append_stop.wait(min(APPEND_PREPARE_POLL_SECONDS, remaining)):
                    break
                _end_write_transaction(db)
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
            if prepare_deadline is not None or was_preparing:
                # Left for a Retry or Append, which runs this check again at once.
                _mark_candidate(
                    candidate,
                    status="attach_failed",
                    message=append_preparing_message(prepare_wait_seconds / 60.0)
                    if prepare_deadline is not None
                    else "Continuation inspection is still preparing; Retry to append it now.",
                    attempt=True,
                )
                candidate.stability_state = APPEND_PREPARING_STATE
                preparing_stop = candidate
            else:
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
            if preparing_stop is not None:
                # They follow it in order once a Retry runs the check again.
                _mark_candidate(
                    candidate,
                    status="attach_failed",
                    message=append_preparing_follower_message(preparing_stop.filename),
                )
                candidate.stability_state = APPEND_PREPARING_STATE
                continue
            if candidate.status != "ambiguous_order":
                _mark_candidate(
                    candidate,
                    status="blocked_by_finding",
                    message="Attachment stopped at an earlier candidate; resolve it before continuing.",
                )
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

    for candidate, _inspection in attachable:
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
    # Review round 4 (L1): an Append's check (which may be downloading) holds
    # the lock; the scheduled pass skips this round rather than delaying the
    # scheduler's source checks. The Append checks the folder itself.
    if not _pass_lock.acquire(blocking=False):
        logger.debug("folder tracking pass skipped: an Append is checking a folder")
        return []
    try:
        return _run_folder_watch_pass(
            db, stability_seconds=stability_seconds, retry_count=retry_count, now=now,
        )
    finally:
        _pass_lock.release()


def _run_folder_watch_pass(
    db: Session,
    *,
    stability_seconds: float,
    retry_count: int,
    now: datetime | None,
) -> list[dict[str, Any]]:
    current = now or utcnow()
    watches = db.query(CellFolderWatch).filter(CellFolderWatch.enabled == True).all()  # noqa: E712
    results: list[dict[str, Any]] = []
    for watch in watches:
        try:
            result = _scan_one_watch(
                db,
                watch,
                now=current,
                stability_seconds=stability_seconds,
                retry_count=max(1, int(retry_count)),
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
    if _append_preparing(candidate):
        # Review round 9 (M1): the file (and the ones it stopped) were read in an
        # Append's check that ended while still preparing: Retry runs that
        # check again at once (the caller starts it), even with monitoring off.
        _approve_preparing(db, candidate.watch_id)
        return candidate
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


def approve_candidate_download(db: Session, cell_id: int, candidate_id: int) -> CellFolderWatchCandidate:
    """Spec 131 E: the user's Append of a waiting online-only file.

    Only the approval is stored here; nothing is read. The next folder check
    downloads, inspects and appends it like any other new file.
    """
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
    if _append_preparing(candidate):
        # Review round 9 (M1): an Append that ended while still preparing.
        _approve_preparing(db, candidate.watch_id)
        return candidate
    # Review round 3 (L2): an approved file can be appended again, for an
    # Append that stalled; a second check waits for the first one.
    if candidate.status not in UNREAD_WAITING_STATUSES:
        raise PermissionError("Only a file waiting because it is stored online only can be appended this way.")
    earliest = earliest_waiting_candidate(
        db.query(CellFolderWatchCandidate)
        .filter(CellFolderWatchCandidate.watch_id == candidate.watch_id)
        .all()
    )
    if earliest is not None and earliest.id != candidate.id:
        # Review round 2 (M2): appending it now would put it before a file
        # that comes earlier.
        raise PermissionError(
            f"Append {earliest.filename} first: files from a tracked folder are appended in order."
        )
    candidate.status = DOWNLOAD_APPROVED_STATUS
    candidate.stability_state = "stable"
    candidate.message = DOWNLOAD_APPROVED_MESSAGE
    candidate.attempt_count = 0
    return candidate


def _append_preparing(candidate: CellFolderWatchCandidate) -> bool:
    return candidate.status == "attach_failed" and candidate.stability_state == APPEND_PREPARING_STATE


def _approve_preparing(db: Session, watch_id: int) -> None:
    for row in (
        db.query(CellFolderWatchCandidate)
        .filter(
            CellFolderWatchCandidate.watch_id == watch_id,
            CellFolderWatchCandidate.status == "attach_failed",
            CellFolderWatchCandidate.stability_state == APPEND_PREPARING_STATE,
        )
        .all()
    ):
        row.status = DOWNLOAD_APPROVED_STATUS
        row.stability_state = "stable"
        row.message = DOWNLOAD_APPROVED_MESSAGE
        row.attempt_count = 0


INTERRUPTED_APPEND_MESSAGE = "The Append did not finish before CellXplorer closed. Append again to retry."


def reset_interrupted_appends(db: Session) -> int:
    """At startup, an approved file goes back to waiting (review round 3, L2).

    An Append's check runs in this process only, so an approval left by a run
    that closed or crashed mid-Append would otherwise show "Appending" for
    ever while monitoring is off. Nothing is read; Append is offered again.
    """
    rows = (
        db.query(CellFolderWatchCandidate)
        .filter(CellFolderWatchCandidate.status == DOWNLOAD_APPROVED_STATUS)
        .all()
    )
    for candidate in rows:
        _mark_candidate(candidate, status=ONLINE_ONLY_STATUS, message=INTERRUPTED_APPEND_MESSAGE)
    return len(rows)


def _approved_candidates(db: Session, watch_id: int) -> list[CellFolderWatchCandidate]:
    return (
        db.query(CellFolderWatchCandidate)
        .filter(
            CellFolderWatchCandidate.watch_id == watch_id,
            CellFolderWatchCandidate.status == DOWNLOAD_APPROVED_STATUS,
        )
        .all()
    )


def _append_not_reached_message(result: dict[str, Any], error: str | None) -> str:
    if result.get("status") == "folder_missing":
        return "The folder is not available, so the file was not appended. Append again when it is."
    if error:
        return f"The file was not appended: {error} Append again to retry."
    return "The file was not found in the folder, so it was not appended. Append again to retry."


def run_watch_now(watch_id: int, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Spec 131 E: check one Cell's folder at once after the user's Append.

    The Append is the user's explicit request, so it runs even while source
    monitoring is off, automation is paused or this tracking is turned off
    (Spec 131 review L1). Then only the approved files are checked: no other
    file of the folder is inspected, appended or downloaded. An approved file
    the check could not reach goes back to waiting with the reason, so the
    panel never shows "Appending" for ever.
    """
    from ..db import SessionLocal
    from . import automation, source_monitor

    with _pass_lock:
        db = SessionLocal()
        try:
            watch = db.get(CellFolderWatch, watch_id)
            if watch is None:
                return None
            config = source_monitor.load_config(db)
            active = watch.enabled and config["enabled"] and not automation.is_paused(db)
            approved = _approved_candidates(db, watch_id)
            if not active and not approved:
                return None
            only_paths = None
            if not active:
                # The approved files, and the files they held back, which can
                # follow them in order in this same check (review round 2, M2).
                held = (
                    db.query(CellFolderWatchCandidate)
                    .filter(
                        CellFolderWatchCandidate.watch_id == watch_id,
                        CellFolderWatchCandidate.status.in_(
                            sorted({WAITING_FOR_EARLIER_STATUS, READ_WAITING_STATUS})
                        ),
                    )
                    .all()
                )
                only_paths = {candidate.path for candidate in [*approved, *held]}
            error: str | None = None
            try:
                result = _scan_one_watch(
                    db,
                    watch,
                    now=now or utcnow(),
                    stability_seconds=source_monitor.stability_seconds(config),
                    retry_count=max(1, int(config["retry_count"])),
                    only_paths=only_paths,
                    prepare_wait_seconds=APPEND_PREPARE_WAIT_SECONDS,
                )
            except Exception as exc:
                db.rollback()
                watch = db.get(CellFolderWatch, watch_id)
                if watch is None:
                    return None
                error = str(exc)
                watch.last_scan_at = now or utcnow()
                watch.last_status = "failed"
                watch.last_error = error
                watch.consecutive_failures += 1
                result = {"status": "failed", "attached": 0, "pending": 0}
            db.flush()
            for candidate in _approved_candidates(db, watch_id):
                _mark_candidate(
                    candidate,
                    status=ONLINE_ONLY_STATUS,
                    message=_append_not_reached_message(result, error),
                )
            db.commit()
            return {"watch_id": watch_id, **result}
        finally:
            db.close()


def start_watch_now(watch_id: int) -> None:
    """Run ``run_watch_now`` off the request thread: the download can take a while."""

    def run() -> None:
        try:
            run_watch_now(watch_id)
        except Exception:
            logger.exception("folder tracking Append failed")

    threading.Thread(target=run, name=f"folder-watch-append-{watch_id}", daemon=True).start()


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
