"""Thread-safe filesystem inspection and immutable import identity matching."""
from __future__ import annotations

from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from collections import OrderedDict
from dataclasses import dataclass
import multiprocessing
import os
from pathlib import Path
import shutil
import threading
import time
from time import perf_counter
from typing import Callable

from sqlalchemy.orm import Session

from ..models import Cell, SourceFile, Test, TestFile
from .lazy_module import LazyModule
from .process_priority import process_pool_executor
from . import cloud_files, network_paths
from .source_extensions import source_suffix
from .source_paths import display_source_path, rename_paths_in_exception, rename_paths_in_value, source_io_path


def _load_parsing():
    from . import parsing as module

    return module


parsing = LazyModule(_load_parsing)

_HEADER_CACHE_LIMIT = 1024
# Spec 128: network inspection threads, and the single-read header. A network
# NDAX or Excel source up to the cap is hashed while it is copied to a local
# staging file, and its header is read from the copy instead of the share.
# Spec 132.1: each file mostly waits on a few round trips to the server, so 64
# files in flight keep the link busy (16 left it waiting on small files).
NETWORK_INSPECTION_MAX_THREADS = 64
SINGLE_READ_HEADER_SUFFIXES = frozenset({".ndax", ".xlsx", ".mpr"})
SINGLE_READ_HEADER_MAX_BYTES = 64 * 1024 * 1024
INSPECTION_PROCESS_THRESHOLD = 25
INSPECTION_READING_START_PERCENT = 10.0
INSPECTION_READING_END_PERCENT = 90.0


@dataclass(frozen=True)
class _InspectedHeader:
    metadata: dict
    path: str | None
    measurement_times: dict | None


_header_cache: OrderedDict[tuple[str, int, int, str], _InspectedHeader] = OrderedDict()
_header_cache_lock = threading.Lock()


class SourceInspectionRejection(ValueError):
    """A selected source is invalid, unsupported, or moving during inspection."""

    def __init__(self, message: str, *, kind: str | None = None):
        super().__init__(message)
        self.kind = kind


class OnlineOnlyDownloadRefused(SourceInspectionRejection):
    """Spec 131 E: an online-only file was not read, because reading it downloads it."""

    def __init__(self, filename: str, size: int):
        super().__init__(
            cloud_files.online_only_refusal_text(filename, size), kind=cloud_files.ONLINE_ONLY_ERROR_KIND,
        )
        self.filename = filename
        self.size = size


def agreed_download_key(path_string: str) -> str:
    """How a path the user agreed to download is matched (Spec 131 review round 7, L1)."""
    return os.path.normcase(os.path.normpath(str(path_string)))


def online_only_refusal(
    path_string: str,
    *,
    allow_download: bool,
    stat: os.stat_result | None = None,
    db: Session | None = None,
) -> OnlineOnlyDownloadRefused | None:
    """The shared guard (Spec 131 E): an online-only path is refused unless allowed.

    Allowed means the request allows the download (the user agreed in Load cells) or
    **Download without asking** is on. An allowed request
    costs nothing; otherwise one stat (or the caller's ``stat`` of the file), which never
    downloads. A missing file is left to the inspection, which reports it as before.

    Review round 6 (L4): a network path is not stat'ed for this guard (online-only
    placeholders are local OneDrive/SharePoint files); the inspection reads it as before.
    """
    if allow_download:
        return None
    path = source_io_path(path_string)
    if stat is None:
        if network_paths.is_network_path(path_string):
            return None
        try:
            stat = os.stat(path)
        except OSError:
            return None
    if not cloud_files.stat_cloud_only(stat) or cloud_files.auto_download_enabled(db):
        return None
    return OnlineOnlyDownloadRefused(path.name, stat.st_size)


class ImportInspectionCancelled(Exception):
    """Raised when an active import inspection batch is cancelled."""


def remember_header_metadata(
    file_hash: str, size: int, mtime_ns: int, metadata: dict, *,
    path: str | None = None, measurement_times: dict | None = None,
) -> None:
    key = (file_hash, size, mtime_ns, parsing.source_read_mode(metadata))
    with _header_cache_lock:
        _header_cache[key] = _InspectedHeader(metadata, path, measurement_times)
        _header_cache.move_to_end(key)
        while len(_header_cache) > _HEADER_CACHE_LIMIT:
            _header_cache.popitem(last=False)


def _cached_header(file_hash: str, size: int, mtime_ns: int, read_mode: str) -> _InspectedHeader | None:
    key = (file_hash, size, mtime_ns, read_mode)
    with _header_cache_lock:
        metadata = _header_cache.get(key)
        if metadata is not None:
            _header_cache.move_to_end(key)
        return metadata


def cached_header_metadata(file_hash: str, size: int, mtime_ns: int, *, read_mode: str = "safe") -> dict | None:
    entry = _cached_header(file_hash, size, mtime_ns, read_mode)
    return entry.metadata if entry is not None else None


def inspection_worker_count(path_count: int) -> int:
    """Return the deliberately small, deterministic filesystem worker bound."""
    return min(4, max(1, path_count))


def inspection_strategy(path_count: int) -> str:
    """Choose the low-overhead inspection strategy for one import batch."""
    return "multiprocessing" if path_count > INSPECTION_PROCESS_THRESHOLD else "serial"


def inspection_estimate_seconds(
    sample_seconds: float,
    path_count: int,
    strategy: str,
    worker_count: int,
) -> float:
    """Estimate the complete raw-read interval from the first inspected source."""
    if path_count <= 0:
        return 0.0
    sample = max(0.05, float(sample_seconds))
    if strategy in {"multiprocessing", "threaded"}:
        remaining = max(0, path_count - 1)
        return sample + (remaining * sample / max(1, worker_count))
    return sample * path_count


@dataclass(frozen=True)
class ImportMatchCandidate:
    source_file_id: int
    hash: str
    filename: str
    barcode: str | None
    channel: str | None
    start_time: str | None
    remarks: str | None
    registered: bool
    archived: bool
    cell_id: int | None
    cell_name: str | None
    test_id: int | None
    test_name: str | None
    path: str
    location_status: str
    parse_status: str


@dataclass(frozen=True)
class ImportIdentitySnapshot:
    exact_by_hash: dict[str, ImportMatchCandidate]
    soft_candidates: tuple[ImportMatchCandidate, ...]


@dataclass(frozen=True)
class FileInspection:
    path: str
    filename: str
    size: int
    mtime_ns: int
    ext: str
    hash: str
    metadata: dict
    measurement_times: dict | None = None


@dataclass(frozen=True)
class FileInspectionOutcome:
    """The terminal result for one selected source inspection."""

    path: str
    inspection: FileInspection | None
    error: str | None
    error_kind: str | None = None
    # Review round 2 (L3): the size of a refused online-only file, for the
    # ask-first question the app shows when its listing thought it local.
    size: int | None = None


def build_identity_snapshot(db: Session) -> ImportIdentitySnapshot:
    """Load identity scalar columns once without deserializing header_meta JSON."""
    rows = (
        db.query(
            SourceFile.id,
            SourceFile.hash,
            SourceFile.filename,
            SourceFile.barcode,
            SourceFile.channel,
            SourceFile.start_time,
            SourceFile.remarks,
            SourceFile.path,
            SourceFile.location_status,
            SourceFile.parse_status,
            Test.id,
            Test.name,
            Cell.id,
            Cell.name,
            Cell.archived,
        )
        .outerjoin(TestFile, TestFile.file_id == SourceFile.id)
        .outerjoin(Test, Test.id == TestFile.test_id)
        .outerjoin(Cell, Cell.id == Test.cell_id)
        .all()
    )
    candidates: list[ImportMatchCandidate] = []
    for (
        source_file_id,
        file_hash,
        filename,
        barcode,
        channel,
        start_time,
        remarks,
        path,
        location_status,
        parse_status,
        test_id,
        test_name,
        cell_id,
        cell_name,
        cell_archived,
    ) in rows:
        has_test = test_id is not None
        has_cell = cell_id is not None
        archived = has_cell and bool(cell_archived)
        candidates.append(
            ImportMatchCandidate(
                source_file_id=int(source_file_id),
                hash=file_hash,
                filename=filename,
                barcode=barcode,
                channel=channel,
                start_time=start_time,
                remarks=remarks,
                registered=has_test and has_cell and not archived,
                archived=archived,
                cell_id=int(cell_id) if has_test and has_cell else None,
                cell_name=cell_name if has_cell else None,
                test_id=int(test_id) if has_test else None,
                test_name=test_name if has_test else None,
                path=path,
                location_status=location_status,
                parse_status=parse_status,
            )
        )
    return ImportIdentitySnapshot(
        exact_by_hash={candidate.hash: candidate for candidate in candidates},
        soft_candidates=tuple(candidates),
    )


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def _payload(candidate: ImportMatchCandidate, kind: str, matched_on: list[str]) -> dict:
    return {
        "kind": kind,
        "matched_on": matched_on,
        "source_file_id": candidate.source_file_id,
        "filename": candidate.filename,
        "path": candidate.path,
        "hash": candidate.hash,
        "cell_id": candidate.cell_id,
        "cell_name": candidate.cell_name,
        "test_id": candidate.test_id,
        "test_name": candidate.test_name,
        "registered": candidate.registered,
        "location_status": candidate.location_status,
        "parse_status": candidate.parse_status,
    }


def match_import(snapshot: ImportIdentitySnapshot, file_hash: str, filename: str, meta: dict) -> dict | None:
    candidate = snapshot.exact_by_hash.get(file_hash)
    if candidate is not None:
        if candidate.archived:
            return None
        return _payload(candidate, "exact_duplicate", ["hash"])

    filename_norm = _norm(Path(filename).name)
    meta_fields = {
        "barcode": _norm(meta.get("barcode")),
        "channel": _norm(meta.get("channel")),
        "start_time": _norm(meta.get("start_time")),
        "remarks": _norm(meta.get("remarks")),
    }
    best: tuple[int, ImportMatchCandidate, list[str]] | None = None
    for item in snapshot.soft_candidates:
        matched_on: list[str] = []
        if filename_norm and filename_norm == _norm(item.filename):
            matched_on.append("filename")
        for key, value in meta_fields.items():
            if value and value == _norm(getattr(item, key)):
                matched_on.append(key)
        if ("filename" in matched_on and len(matched_on) >= 2) or len(matched_on) >= 3:
            score = len(matched_on)
            if best is None or score > best[0]:
                best = (score, item, matched_on)
    if best is None:
        return None
    _, item, matched_on = best
    return _payload(item, "possible_update", matched_on)


def _load_cache():
    from . import cache as module

    return module


# Room reserved on the data volume for inspection staging copies in flight.
# A copy starts only when the free space covers its size, the copies already
# reserved and the cache build's staging margin (Spec 128 review 1). Spec
# 132.1 reserves each copy's own size, known once the source is open, instead
# of the 64 MB cap, so 64 copies in flight do not need 4 GB free.
_staging_room_lock = threading.Lock()
_staging_room_reserved = 0


def _reserve_staging_room(size: int, held: dict) -> bool:
    """Reserve ``size`` bytes; ``held["bytes"]`` records it for the release."""
    global _staging_room_reserved
    import shutil

    cache = _load_cache()
    with _staging_room_lock:
        try:
            root = cache.staging_root()
            root.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(root).free
        except OSError:
            return False
        needed = _staging_room_reserved + size + cache.STAGING_FREE_SPACE_MARGIN_BYTES
        if free < needed:
            return False
        _staging_room_reserved += size
        held["bytes"] = held.get("bytes", 0) + size
        return True


# Spec 128.2 P4: a network inspection keeps the copy it hashed, so
# registration can trust it instead of downloading the source again. The pool
# lives in this process; its folders carry this prefix so the sweep can
# remove ones a crashed process left behind.
INSPECTION_COPY_PREFIX = "i"
INSPECTION_COPY_POOL_BYTES = 1024**3
INSPECTION_COPY_TTL_SECONDS = 15 * 60


@dataclass(frozen=True)
class InspectionCopy:
    """A copy inspection hashed: the bytes of ``fingerprint`` at ``copied_at_ns``."""

    path: Path
    key: str
    fingerprint: "parsing.SourceFingerprint"
    copied_at_ns: int
    added: float


def inspection_copy_key(path: str | os.PathLike) -> str:
    """One spelling for a source path: no extended prefix, normalised case."""
    return os.path.normcase(os.path.normpath(display_source_path(source_io_path(path))))


class InspectionCopyPool:
    """Bounded, expiring inspection copies, oldest evicted first (Spec 128.2 P4)."""

    def __init__(
        self,
        *,
        max_bytes: int = INSPECTION_COPY_POOL_BYTES,
        ttl_seconds: float = INSPECTION_COPY_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_bytes = max_bytes
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, InspectionCopy]" = OrderedDict()
        self._bytes = 0

    def _remove_locked(self, key: str) -> InspectionCopy | None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._bytes -= entry.fingerprint.size
        return entry

    def _expired_locked(self) -> list[InspectionCopy]:
        # Entries are in the order they were added, so the scan stops at the
        # first live one.
        cutoff = self._clock() - self.ttl_seconds
        expired = []
        for key, entry in self._entries.items():
            if entry.added > cutoff:
                break
            expired.append(key)
        return [entry for key in expired if (entry := self._remove_locked(key)) is not None]

    @staticmethod
    def _discard(entries: list[InspectionCopy]) -> None:
        if not entries:
            return
        cache = _load_cache()
        for entry in entries:
            cache.discard_registration_copy(entry.path)

    def add(self, source_path: str, fingerprint, copy: Path, copied_at_ns: int) -> bool:
        """Keep ``copy``; False when it cannot be kept (the caller removes it)."""
        if fingerprint.size > self.max_bytes:
            return False
        try:
            os.utime(copy.parent)  # the sweep's age counts from now
        except OSError:
            return False
        key = inspection_copy_key(source_path)
        with self._lock:
            # Read under the lock, so entries are always in ``added`` order.
            entry = InspectionCopy(copy, key, fingerprint, copied_at_ns, self._clock())
            dropped = self._expired_locked()
            replaced = self._remove_locked(key)
            if replaced is not None:
                dropped.append(replaced)
            while self._entries and self._bytes + fingerprint.size > self.max_bytes:
                dropped.append(self._remove_locked(next(iter(self._entries))))
            self._entries[key] = entry
            self._bytes += fingerprint.size
        self._discard([item for item in dropped if item.path != copy])
        return True

    def take(self, source_paths, fingerprint) -> InspectionCopy | None:
        """Remove and return the live copy of one of ``source_paths`` with this identity.

        A copy of another identity (the file was inspected again, or changed)
        is removed and None returned. The caller owns the returned copy.
        """
        keys = list(dict.fromkeys(inspection_copy_key(path) for path in source_paths if path))
        found: InspectionCopy | None = None
        with self._lock:
            dropped = self._expired_locked()
            for key in keys:
                entry = self._remove_locked(key)
                if entry is None:
                    continue
                if found is None and entry.fingerprint == fingerprint:
                    found = entry
                else:
                    dropped.append(entry)
        self._discard(dropped)
        return found

    def expire(self) -> int:
        with self._lock:
            dropped = self._expired_locked()
        self._discard(dropped)
        return len(dropped)

    def discard_all(self) -> int:
        with self._lock:
            dropped = list(self._entries.values())
            self._entries.clear()
            self._bytes = 0
        self._discard(dropped)
        return len(dropped)

    def total_bytes(self) -> int:
        with self._lock:
            return self._bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


inspection_copies = InspectionCopyPool()


def sweep_inspection_copies() -> int:
    """Expire pool entries and remove inspection folders a crashed process left."""
    expired = inspection_copies.expire()
    swept = _load_cache().sweep_staging(
        older_than_seconds=INSPECTION_COPY_TTL_SECONDS,
        name_prefix=INSPECTION_COPY_PREFIX,
    )
    return expired + swept


def _release_staging_room(held: dict) -> None:
    global _staging_room_reserved
    with _staging_room_lock:
        _staging_room_reserved = max(0, _staging_room_reserved - held.pop("bytes", 0))


def _capture_with_staging_copy(
    path: Path, staging_dir: Path, is_cancelled, copy_state: dict | None = None, room: dict | None = None,
):
    """Hash a network source while copying it locally (Spec 128 P3).

    Returns the fingerprint and the staging copy, or None when the source is
    over the cap, there is no room for it or the copy cannot be written; the
    caller then reads directly. ``room`` holds the bytes reserved for the copy.
    ``copy_state`` receives the copy, its fingerprint and when it finished,
    for the inspection copy pool (Spec 128.2 P4).
    """
    cache = _load_cache()
    staging_file = staging_dir / path.name
    try:
        fingerprint = cache.copy_source_to_staging(
            path, staging_file,
            cancel_check=is_cancelled,
            max_bytes=SINGLE_READ_HEADER_MAX_BYTES,
            reserve_room=lambda size: _reserve_staging_room(size, room if room is not None else {}),
        )
    except cache.StagingWriteError:
        return None
    if fingerprint is None:
        return None
    if copy_state is not None:
        copy_state.update(file=staging_file, fingerprint=fingerprint, copied_at_ns=time.time_ns())
    return fingerprint, staging_file


def inspect_file(
    path_string: str,
    *,
    read_mode: str = "safe",
    is_cancelled: Callable[[], bool] | None = None,
    keep_copy: bool = False,
    allow_online_only: bool = True,
) -> FileInspection:
    """Inspect one file using filesystem/parser work only; no DB/session.

    With ``allow_online_only=False`` an online-only (OneDrive/SharePoint) file is
    refused with ``OnlineOnlyDownloadRefused`` before anything reads it, unless
    **Download without asking** is on (Spec 131 E).

    A network NDAX, Excel or MPR source up to 64 MB is read once (Spec 128):
    hashed while copied to a local staging file, with the header (and an MPR's
    measurement times) read from the copy. Everything else, and any fallback,
    reads the source directly; an MPR header is then opened once for all its
    reads.
    """
    if is_cancelled is not None and is_cancelled():
        raise ImportInspectionCancelled("Import inspection cancelled.")
    path = source_io_path(path_string)
    filename = path.name
    refusal = online_only_refusal(path_string, allow_download=allow_online_only)
    if refusal is not None:
        raise refusal
    if not parsing.source_filename_allowed(filename):
        raise SourceInspectionRejection(
            f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {filename}"
        )
    staging_dir: Path | None = None
    copy_state: dict = {}
    kept = False
    room: dict = {}
    staged_copy_allowed = (
        source_suffix(path).casefold() in SINGLE_READ_HEADER_SUFFIXES
        and network_paths.is_network_path(path_string)
        and not _load_cache().staging_path_too_long(filename)
    )
    try:
        if staged_copy_allowed:
            try:
                staging_dir = _load_cache().new_staging_dir(INSPECTION_COPY_PREFIX)
            except OSError:
                staging_dir = None
        if source_suffix(path).casefold() == ".mpr":
            # Metadata, read mode and measurement times share one opened header.
            with parsing.biologic_mpr.shared_header_documents():
                inspection = _inspect_file(
                    path, path_string, filename, read_mode, is_cancelled, staging_dir, copy_state, room,
                )
        else:
            inspection = _inspect_file(
                path, path_string, filename, read_mode, is_cancelled, staging_dir, copy_state, room,
            )
        # Spec 128.2 P4: keep the copy for registration, when the caller is
        # the import inspection a registration follows. Only this process's
        # registrations can use it, so a worker process never keeps one.
        if (
            keep_copy
            and copy_state
            and multiprocessing.parent_process() is None
            and copy_state["fingerprint"].hash == inspection.hash
        ):
            kept = inspection_copies.add(
                path_string, copy_state["fingerprint"], copy_state["file"], copy_state["copied_at_ns"],
            )
        return inspection
    finally:
        if staging_dir is not None and not kept:
            shutil.rmtree(staging_dir, ignore_errors=True)
        _release_staging_room(room)


def _inspect_file(
    path: Path,
    path_string: str,
    filename: str,
    read_mode: str,
    is_cancelled: Callable[[], bool] | None,
    staging_dir: Path | None,
    copy_state: dict | None = None,
    room: dict | None = None,
) -> FileInspection:
    staged: tuple | None = None
    try:
        if staging_dir is not None:
            staged = _capture_with_staging_copy(path, staging_dir, is_cancelled, copy_state, room)
        if staged is not None:
            fingerprint, staging_file = staged
        else:
            staging_file = None
            fingerprint = (
                parsing.capture_source_fingerprint(path, cancel_check=is_cancelled)
                if is_cancelled is not None
                else parsing.capture_source_fingerprint(path)
            )
    except parsing.SourceReadCancelled as exc:
        raise ImportInspectionCancelled("Import inspection cancelled.") from exc
    except parsing.SourceIdentityError as exc:
        if "changed" in str(exc).casefold():
            raise SourceInspectionRejection(
                f"Source changed during inspection: {filename}"
            ) from exc
        raise SourceInspectionRejection(
            f"Could not establish a stable source identity: {filename}"
        ) from exc
    if is_cancelled is not None and is_cancelled():
        raise ImportInspectionCancelled("Import inspection cancelled.")
    is_mpr = path.suffix.lower() == ".mpr"
    cached = _cached_header(fingerprint.hash, fingerprint.size, fingerprint.mtime_ns, read_mode)
    # Reuse a remembered header for every format when the identity, the read
    # mode and the path match. An MPR also needs its measurement times. A
    # header that records a read error (an NDAX reader turns a transient
    # network error into one) is read again, as before Spec 128.
    source_read = False
    if (
        cached is not None
        and cached.path == path_string
        and (not is_mpr or cached.measurement_times is not None)
        and not (isinstance(cached.metadata, dict) and cached.metadata.get("error"))
    ):
        metadata = cached.metadata
        measurement_times = cached.measurement_times
    elif staging_file is not None:
        renames = [(staging_file, Path(path_string)), (staging_file.parent, Path(path_string).parent)]
        try:
            metadata = parsing.metadata_for_read_mode(
                staging_file, parsing.read_header_metadata(staging_file), read_mode,
            )
        except BaseException as exc:
            rename_paths_in_exception(exc, renames)
            raise
        metadata = rename_paths_in_value(metadata, renames)
        measurement_times = None
    else:
        metadata = parsing.metadata_for_read_mode(path, parsing.read_header_metadata(path), read_mode)
        measurement_times = None
        source_read = True
    if is_cancelled is not None and is_cancelled():
        raise ImportInspectionCancelled("Import inspection cancelled.")
    try:
        parsing.ensure_supported_source_metadata(path, metadata)
    except ValueError as exc:
        kind = "unsupported" if isinstance(exc, parsing.UnsupportedSourceFormatError) else "invalid" if isinstance(exc, parsing.InvalidSourceFormatError) else None
        raise SourceInspectionRejection(str(exc), kind=kind) from exc
    if is_mpr and measurement_times is None:
        if staging_file is not None:
            measurement_times = parsing.staged_mpr_measurements(staging_file, metadata)
        else:
            measurement_times = parsing.staged_mpr_measurements(path, metadata)
            source_read = True
    if source_read:
        try:
            # The fingerprint capture already performed the single digest
            # read; a later header read of the source needs a stat guard. A
            # cached header or a staging copy read nothing from the source.
            parsing.assert_source_fingerprint(path, fingerprint, verify_hash=False)
        except parsing.SourceIdentityError as exc:
            raise SourceInspectionRejection(
                f"Source changed during inspection: {filename}"
            ) from exc
    remember_header_metadata(
        fingerprint.hash, fingerprint.size, fingerprint.mtime_ns, metadata,
        path=path_string, measurement_times=measurement_times,
    )
    return FileInspection(
        path=path_string,
        filename=filename,
        size=fingerprint.size,
        mtime_ns=fingerprint.mtime_ns,
        ext=source_suffix(path).lstrip("."),
        hash=fingerprint.hash,
        metadata=metadata,
        measurement_times=measurement_times,
    )


def _inspect_file_outcome(
    path_string: str,
    read_mode: str = "safe",
    is_cancelled: Callable[[], bool] | None = None,
    keep_copy: bool = False,
    allow_online_only: bool = True,
) -> FileInspectionOutcome:
    """Convert source-level inspection errors into a picklable batch outcome."""

    try:
        kwargs: dict = {}
        if read_mode != "safe":
            kwargs["read_mode"] = read_mode
        if is_cancelled is not None:
            kwargs["is_cancelled"] = is_cancelled
        if keep_copy:
            kwargs["keep_copy"] = True
        if not allow_online_only:
            kwargs["allow_online_only"] = False
        inspection = inspect_file(path_string, **kwargs)
        return FileInspectionOutcome(
            path=path_string,
            inspection=inspection,
            error=None,
        )
    except SourceInspectionRejection as exc:
        message = str(exc).strip() or f"Could not inspect {Path(path_string).name or path_string}."
        return FileInspectionOutcome(
            path=path_string,
            inspection=None,
            error=message,
            error_kind=exc.kind,
            size=exc.size if isinstance(exc, OnlineOnlyDownloadRefused) else None,
        )


def _shutdown_executor_cancelled(executor: object) -> None:
    if isinstance(executor, ProcessPoolExecutor):
        for process in list((getattr(executor, "_processes", None) or {}).values()):
            try:
                process.terminate()
            except Exception:
                pass
    try:
        executor.shutdown(wait=False, cancel_futures=True)  # type: ignore[attr-defined]
    except TypeError:
        executor.shutdown(wait=False)  # type: ignore[attr-defined]


def inspect_files(
    paths: list[str],
    *,
    read_mode: str = "safe",
    on_completed: Callable[[str], None] | None = None,
    on_outcome: Callable[[FileInspectionOutcome], None] | None = None,
    on_phase: Callable[[dict], None] | None = None,
    executor_cls: type | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    network_io: bool = False,
    keep_copies: bool = False,
    allow_online_only: bool = True,
    allow_online_only_paths: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> list[FileInspectionOutcome]:
    """Inspect paths with an adaptive strategy, restoring input order before returning.

    One source is inspected in the caller's worker first. Its result is retained, so the sample
    both calibrates the user-facing estimate and becomes the first batch result. Small batches then
    continue serially; larger batches pay the process-pool startup cost only when there is enough
    remaining work to amortize it. Every path receives an outcome, so one unreadable source does
    not prevent the remaining files from reaching the import review.
    """
    agreed = frozenset(agreed_download_key(path) for path in (allow_online_only_paths or ()))

    def allowed(path: str) -> bool:
        # Spec 131 review round 7 (L1): with ``allow_online_only=False`` only the
        # files the user agreed to download (``allow_online_only_paths``) may be
        # downloaded; any other online-only file is refused with its size.
        return allow_online_only or agreed_download_key(path) in agreed

    if not paths:
        return []

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise ImportInspectionCancelled("Import inspection cancelled.")

    check_cancelled()

    total = len(paths)
    results: list[FileInspectionOutcome | None] = [None] * len(paths)
    use_network_threads = network_io and executor_cls is None and total > 1
    if use_network_threads:
        strategy = "threaded"
        worker_count = min(NETWORK_INSPECTION_MAX_THREADS, total)
    else:
        strategy = inspection_strategy(total)
        worker_count = inspection_worker_count(total) if strategy == "multiprocessing" else 1

    def emit_phase(**values: object) -> None:
        if on_phase is not None:
            on_phase(values)

    def reading_percent(completed: int) -> float:
        return min(
            INSPECTION_READING_END_PERCENT,
            INSPECTION_READING_START_PERCENT
            + (INSPECTION_READING_END_PERCENT - INSPECTION_READING_START_PERCENT)
            * completed / max(1, total),
        )

    emit_phase(
        phase="sampling",
        phase_current=0,
        phase_total=1,
        completed_count=0,
        current_item_id=paths[0],
        current_item_label=Path(paths[0]).name or paths[0],
        progress_percent=0.0,
    )
    sample_started = perf_counter()
    sampled = _inspect_file_outcome(paths[0], read_mode, is_cancelled, keep_copies, allowed(paths[0]))
    sample_seconds = perf_counter() - sample_started
    results[0] = sampled
    if on_outcome is not None:
        on_outcome(sampled)
    if on_completed is not None:
        on_completed(paths[0])
    check_cancelled()
    estimate_seconds = inspection_estimate_seconds(
        sample_seconds,
        total,
        strategy,
        worker_count,
    )
    emit_phase(
        phase="sampling",
        phase_current=1,
        phase_total=1,
        completed_count=1,
        current_item_id=paths[0],
        current_item_label=Path(paths[0]).name or paths[0],
        progress_percent=5.0,
        strategy=strategy,
        worker_count=worker_count,
        sample_duration_seconds=sample_seconds,
        estimated_total_seconds=estimate_seconds,
        estimate_scope="total",
    )

    remaining = paths[1:]
    if not remaining:
        emit_phase(
            phase="reading",
            phase_current=1,
            phase_total=total,
            completed_count=1,
            current_item_id=paths[0],
            current_item_label=Path(paths[0]).name or paths[0],
            progress_percent=INSPECTION_READING_END_PERCENT,
            strategy=strategy,
            worker_count=worker_count,
            sample_duration_seconds=sample_seconds,
            estimated_total_seconds=estimate_seconds,
            estimate_scope="total",
        )
        return [result for result in results if result is not None]

    if strategy == "multiprocessing":
        # This short, truthful phase gives the client a visible state while Windows starts the
        # bounded worker pool. It is deliberately skipped for serial batches.
        for core in range(1, worker_count + 1):
            check_cancelled()
            emit_phase(
                phase="starting_workers",
                phase_current=core,
                phase_total=worker_count,
                completed_count=1,
                current_item_id=None,
                current_item_label=None,
                phase_detail=f"Preparing multiprocessing worker {core} of {worker_count}",
                progress_percent=5.0 + (5.0 * core / max(1, worker_count)),
                strategy=strategy,
                worker_count=worker_count,
                sample_duration_seconds=sample_seconds,
                estimated_total_seconds=estimate_seconds,
                estimate_scope="total",
            )
            if on_phase is not None:
                time.sleep(0.12)

    emit_phase(
        phase="reading",
        phase_current=1,
        phase_total=total,
        completed_count=1,
        current_item_id=paths[0],
        current_item_label=Path(paths[0]).name or paths[0],
        progress_percent=reading_percent(1),
        strategy=strategy,
        worker_count=worker_count,
        sample_duration_seconds=sample_seconds,
        estimated_total_seconds=estimate_seconds,
        estimate_scope="total",
    )

    def store_result(index: int, outcome: FileInspectionOutcome) -> None:
        # Process workers have independent in-memory caches. Keep the parent cache authoritative
        # for the registration step and for subsequent requests in this backend process.
        if outcome.inspection is not None:
            inspected = outcome.inspection
            remember_header_metadata(
                inspected.hash,
                inspected.size,
                inspected.mtime_ns,
                inspected.metadata,
                path=inspected.path, measurement_times=inspected.measurement_times,
            )
        results[index] = outcome
        if on_outcome is not None:
            on_outcome(outcome)
        if on_completed is not None:
            on_completed(paths[index])
        completed = sum(result is not None for result in results)
        emit_phase(
            phase="reading",
            phase_current=completed,
            phase_total=total,
            completed_count=completed,
            current_item_id=paths[index],
            current_item_label=Path(paths[index]).name or paths[index],
            progress_percent=reading_percent(completed),
            strategy=strategy,
            worker_count=worker_count,
            sample_duration_seconds=sample_seconds,
            estimated_total_seconds=estimate_seconds,
            estimate_scope="total",
        )

    if strategy == "serial" and executor_cls is None:
        for index, path in enumerate(remaining, start=1):
            check_cancelled()
            store_result(index, _inspect_file_outcome(path, read_mode, is_cancelled, keep_copies, allowed(path)))
    else:
        if use_network_threads:
            executor = ThreadPoolExecutor(max_workers=worker_count)
            pass_cancel = is_cancelled
        elif executor_cls is None or executor_cls is ProcessPoolExecutor:
            executor = process_pool_executor(worker_count)
            pass_cancel = None
        else:
            executor = executor_cls(max_workers=worker_count)
            pass_cancel = is_cancelled if not isinstance(executor, ProcessPoolExecutor) else None
        futures: dict[Future[FileInspectionOutcome], int] = {
            executor.submit(_inspect_file_outcome, path, read_mode, pass_cancel, keep_copies, allowed(path)): index
            for index, path in enumerate(remaining, start=1)
        }
        shut_down = False
        try:
            for future in as_completed(futures):
                check_cancelled()
                index = futures[future]
                # Source-level errors are converted by the top-level
                # wrapper. Exceptions from the executor itself (for
                # example a broken process pool) must propagate so the
                # job is not falsely reported as a successful inspection.
                store_result(index, future.result())
        except Exception as exc:
            for future in futures:
                future.cancel()
            if isinstance(exc, ImportInspectionCancelled):
                _shutdown_executor_cancelled(executor)
                shut_down = True
            else:
                executor.shutdown(wait=True)
                shut_down = True
            raise
        finally:
            if not shut_down:
                executor.shutdown(wait=True)
    return [result for result in results if result is not None]
