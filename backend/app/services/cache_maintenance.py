"""Cache budgets, inventory, cleanup, and idle saved-plot warmup coordination."""
from __future__ import annotations

import json
import logging
import shutil
import threading
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..config import CACHE_DIR
from ..db import SessionLocal
from ..models import (
    Analysis,
    AppSetting,
    Cell,
    ReplicateGroupCell,
    SourceFile,
    Test,
    TestFile,
)
from . import background_jobs
from .activity_log import record_activity
from .analysis_updates import record_analysis_update
from .lazy_module import LazyModule


def _load_analysis_cache():
    from . import analysis_cache

    return analysis_cache


def _load_cache():
    from . import cache

    return cache


def _load_analysis_engine():
    from . import analysis_engine

    return analysis_engine


# main.py imports this module at startup to spawn the maintenance thread, and the
# thread only touches these caches later. Keeping them lazy stops that import from
# pulling pandas/pyarrow before uvicorn can bind (spec 031).
analysis_cache = LazyModule(_load_analysis_cache)
cache = LazyModule(_load_cache)
logger = logging.getLogger(__name__)
analysis_engine = LazyModule(_load_analysis_engine)

CACHE_SETTINGS_KEY = "cache_settings"


@dataclass(frozen=True)
class CachePolicy:
    warmup_enabled: bool = True
    only_when_hidden: bool = False
    idle_seconds: int = 15
    scientific_limit_bytes: int | None = 10 * 1024**3
    analysis_limit_bytes: int | None = 1024**3


def _setting_row(db: Session) -> AppSetting | None:
    return db.get(AppSetting, CACHE_SETTINGS_KEY)


def load_policy(db: Session) -> CachePolicy:
    row = _setting_row(db)
    if not row or not row.value:
        return CachePolicy()
    try:
        value = json.loads(row.value)
        return CachePolicy(
            warmup_enabled=bool(value.get("warmup_enabled", True)),
            only_when_hidden=bool(value.get("only_when_hidden", False)),
            idle_seconds=max(5, min(3600, int(value.get("idle_seconds", 15)))),
            scientific_limit_bytes=_optional_limit(value.get("scientific_limit_bytes"), 10 * 1024**3),
            analysis_limit_bytes=_optional_limit(value.get("analysis_limit_bytes"), 1024**3),
        )
    except (TypeError, ValueError, json.JSONDecodeError):
        return CachePolicy()


def _optional_limit(value: Any, default: int) -> int | None:
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def save_policy(db: Session, policy: CachePolicy) -> CachePolicy:
    row = _setting_row(db)
    value = json.dumps(asdict(policy), separators=(",", ":"))
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=CACHE_SETTINGS_KEY, value=value))
    db.commit()
    analysis_cache.configure_limit(policy.analysis_limit_bytes)
    return policy


def configure_from_database() -> None:
    db = SessionLocal()
    try:
        policy = load_policy(db)
    finally:
        db.close()
    analysis_cache.configure_limit(policy.analysis_limit_bytes)
    _enforce_in_own_session(policy.scientific_limit_bytes)


def _enforce_in_own_session(limit_bytes: int | None) -> None:
    """Spec 138 D2: the budget scan holds no database connection.

    The policy read's session is closed first; this one opens a connection only
    when the cache is over its budget and enforcement must ask about sources.
    """
    db = SessionLocal()
    try:
        enforce_scientific_limit(db, limit_bytes)
    finally:
        db.close()


def _directory_stats(directory: Path) -> tuple[int, int, float | None]:
    if not directory.exists():
        return 0, 0, None
    files = [path for path in directory.rglob("*") if path.is_file()]
    if not files:
        return 0, 0, None
    stats = [(path, path.stat()) for path in files]
    return (
        len(stats),
        sum(stat.st_size for _, stat in stats),
        max(stat.st_mtime for _, stat in stats),
    )


def _iso_timestamp(value: float | None) -> str | None:
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value else None


def _scientific_directories() -> list[Path]:
    if not CACHE_DIR.exists():
        return []
    return [
        directory
        for prefix in CACHE_DIR.iterdir()
        # "tmp" holds Spec 128 staging copies (cache.STAGING_DIR_NAME) and
        # "incremental" Spec 132.4's previous-cache pointers, not hashes.
        if prefix.is_dir() and prefix.name not in {"analysis", "tmp", "incremental"}
        for directory in prefix.iterdir()
        if directory.is_dir()
    ]


def _state_from_stat(source_stat) -> tuple[bool, bool]:
    import stat as stat_module

    from . import cloud_files

    if source_stat is None or not stat_module.S_ISREG(source_stat.st_mode):
        return False, False
    return True, cloud_files.stat_cloud_only(source_stat)


def _source_file_state(path: str | None) -> tuple[bool, bool]:
    """(file is here, file is an online-only placeholder) from one stat.

    Spec 131 review round 7 (L3): rebuilding an online-only OneDrive/SharePoint
    placeholder's cache would download it, and a render never does that unasked,
    so its cache is protected from cleanup and the size limit like an offline
    source's. The one stat is the one the availability check already made.
    """
    from . import source_location

    if not path:
        return False, False
    return _state_from_stat(source_location.stat_or_none(path))


# Spec 138 D2: hashes per SourceFile.hash IN (...) query, under SQLite's
# variable limit with room to spare.
_HASH_BATCH = 400


def _source_rows(db: Session, hashes: set[str] | None) -> list[tuple]:
    """Scalar source rows (never ``header_meta``), optionally only ``hashes``.

    One row per SourceFile, joined to its Cell when it has one, in the same
    order as the former entity query.
    """
    columns = (
        SourceFile.id,
        SourceFile.hash,
        SourceFile.path,
        SourceFile.filename,
        SourceFile.location_status,
        Cell.id,
        Cell.name,
    )

    def query():
        return (
            db.query(*columns)
            .outerjoin(TestFile, TestFile.file_id == SourceFile.id)
            .outerjoin(Test, Test.id == TestFile.test_id)
            .outerjoin(Cell, Cell.id == Test.cell_id)
        )

    if hashes is None:
        return query().all()
    ordered = sorted(hashes)
    rows: list[tuple] = []
    for start in range(0, len(ordered), _HASH_BATCH):
        rows.extend(query().filter(SourceFile.hash.in_(ordered[start:start + _HASH_BATCH])).all())
    return sorted(rows, key=lambda row: row[0])


def _source_states(paths: list[str | None]) -> list[tuple[bool, bool]]:
    """Availability of each online source: network stats concurrently, local ones inline.

    Network paths use ``source_location.recent_network_stat`` (a bounded pool per
    share, shared with recent askers), so 300 network sources no longer cost
    300 serial round trips; local paths keep the plain one-stat check.
    """
    from . import network_paths, source_location

    futures = {
        index: source_location.recent_network_stat(path)
        for index, path in enumerate(paths)
        if path and network_paths.is_network_path(path)
    }
    states: list[tuple[bool, bool]] = []
    for index, path in enumerate(paths):
        future = futures.get(index)
        if future is None:
            states.append(_source_file_state(path))
            continue
        try:
            states.append(_state_from_stat(future.result()))
        except Exception:
            states.append((False, False))
    return states


def _source_labels(db: Session, *, hashes: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """What each cached hash belongs to and whether its source can rebuild it.

    Spec 138 D2: scalar columns only, and with ``hashes`` only the sources of
    those cache folders are read and checked (none when the set is empty).
    """
    rows = [] if hashes is not None and not hashes else _source_rows(db, hashes)
    states = _source_states([
        path if location_status == "online" else None
        for _id, _hash, path, _filename, location_status, _cell_id, _cell_name in rows
    ])
    labels: dict[str, dict[str, Any]] = {}
    for (source_id, digest, path, filename, location_status, cell_id, cell_name), state in zip(rows, states):
        present, online_only = state if location_status == "online" else (False, False)
        labels[digest] = {
            "source_id": source_id,
            "cell_id": cell_id,
            "label": cell_name if cell_id is not None else filename,
            "source_path": path,
            "source_available": present and not online_only,
            "source_online_only": online_only,
        }
    # A previous revision is still in use, even after its live SourceFile
    # moves on. Give inventory, automatic cleanup and the budget the same view.
    from .analysis_refresh import retained_hashes

    for digest in retained_hashes(db):
        entry = labels.setdefault(digest, {"label": "Previous analysis data"})
        entry["source_available"] = False
    return labels


def _scan_scientific() -> list[tuple[Path, int, int, float | None]]:
    """(directory, files, bytes, last modified) for every scientific cache folder."""
    return [(directory, *_directory_stats(directory)) for directory in _scientific_directories()]


def inventory(db: Session, *, offender_limit: int = 20) -> dict[str, Any]:
    policy = load_policy(db)
    categories: dict[str, dict[str, Any]] = {}
    category_paths = {
        "analysis_results": CACHE_DIR / "analysis" / "results",
        "analysis_artifacts": CACHE_DIR / "analysis" / "artifacts",
        "thumbnails": CACHE_DIR / "analysis" / "thumbnails",
        "thumbnail_indexes": CACHE_DIR / "analysis" / "thumbnail-index",
    }
    for key, directory in category_paths.items():
        count, size, modified = _directory_stats(directory)
        categories[key] = {
            "files": count,
            "bytes": size,
            "last_used_at": _iso_timestamp(modified),
        }

    scanned = _scan_scientific()
    labels = _source_labels(db, hashes={directory.name for directory, *_ in scanned})
    scientific: list[dict[str, Any]] = []
    scientific_files = scientific_bytes = 0
    for directory, count, size, modified in scanned:
        scientific_files += count
        scientific_bytes += size
        metadata = labels.get(directory.name, {})
        scientific.append(
            {
                "kind": "scientific",
                "id": directory.name,
                "label": metadata.get("label", directory.name[:12]),
                "bytes": size,
                "files": count,
                "last_used_at": _iso_timestamp(modified),
                "source_available": bool(metadata.get("source_available", False)),
                "source_online_only": bool(metadata.get("source_online_only", False)),
                "source_path": metadata.get("source_path"),
                "cell_id": metadata.get("cell_id"),
            }
        )
    categories["scientific"] = {
        "files": scientific_files,
        "bytes": scientific_bytes,
        "last_used_at": max((item["last_used_at"] for item in scientific if item["last_used_at"]), default=None),
    }

    analysis_titles = {row.id: row.title for row in db.query(Analysis.id, Analysis.title).all()}
    visual: list[dict[str, Any]] = []
    artifacts_root = category_paths["analysis_artifacts"]
    if artifacts_root.exists():
        for directory in artifacts_root.iterdir():
            if not directory.is_dir() or not directory.name.isdigit():
                continue
            count, size, modified = _directory_stats(directory)
            visual.append(
                {
                    "kind": "analysis_artifacts",
                    "id": directory.name,
                    "label": analysis_titles.get(int(directory.name), f"Analysis {directory.name}"),
                    "bytes": size,
                    "files": count,
                    "last_used_at": _iso_timestamp(modified),
                    "source_available": True,
                    "analysis_id": int(directory.name),
                }
            )

    offenders = sorted(scientific + visual, key=lambda item: item["bytes"], reverse=True)
    total = sum(category["bytes"] for category in categories.values())
    return {
        "policy": asdict(policy),
        "categories": categories,
        "total_bytes": total,
        "free_bytes": shutil.disk_usage(CACHE_DIR.parent).free,
        "offenders": offenders[: max(1, min(offender_limit, 100))],
        "path_length": _data_path_length(),
    }


def _data_path_length() -> dict | None:
    from . import data_path_length

    try:
        return data_path_length.check(CACHE_DIR.parent)
    except Exception:
        logger.exception("could not check the data folder path length")
        return None


def _remove_directory(directory: Path) -> int:
    _, size, _ = _directory_stats(directory)
    shutil.rmtree(directory, ignore_errors=True)
    return size


def cleanup_category(category: str) -> int:
    if category == "thumbnails":
        removed = _remove_directory(CACHE_DIR / "analysis" / "thumbnails")
        removed += _remove_directory(CACHE_DIR / "analysis" / "thumbnail-index")
        analysis_cache.clear_prepared_markers()
        analysis_cache.invalidate_size_tracker()
        return removed
    targets = {
        "analysis_results": CACHE_DIR / "analysis" / "results",
        "analysis_artifacts": CACHE_DIR / "analysis" / "artifacts",
        "thumbnail_indexes": CACHE_DIR / "analysis" / "thumbnail-index",
    }
    if category not in targets:
        raise ValueError("Unknown cache category")
    removed = _remove_directory(targets[category])
    if category != "analysis_results":
        # Visual caches were removed: drop the prepared markers so idle
        # warmup rebuilds them instead of considering the plots done.
        analysis_cache.clear_prepared_markers()
    analysis_cache.invalidate_size_tracker()
    return removed


def cleanup_eligible_scientific(db: Session) -> dict[str, int]:
    """Remove caches that can be regenerated, preserving offline-only data."""
    scanned = _scan_scientific()
    labels = _source_labels(db, hashes={directory.name for directory, *_ in scanned})
    pending = cache.pending_hashes()
    removed = 0
    protected_bytes = 0
    protected = 0
    cleaned = 0
    for directory, _count, size, _modified in scanned:
        source = labels.get(directory.name)
        if directory.name in pending:
            protected += 1
            protected_bytes += size
            continue
        if source and not source.get("source_available"):
            protected += 1
            protected_bytes += size
            continue
        removed += cache.remove_hash_cache(directory.name, cache_dir=CACHE_DIR)
        cleaned += 1
    _prune_incremental_pointers()
    return {
        "bytes_removed": removed,
        "items_removed": cleaned,
        "protected_items": protected,
        "protected_bytes": protected_bytes,
    }


def cleanup_offender(db: Session, kind: str, identifier: str, *, force: bool = False) -> int:
    if kind == "scientific":
        from .analysis_refresh import retained_hashes
        if identifier in retained_hashes(db):
            raise PermissionError("This cache is in use by an analysis update.")
        source = db.query(SourceFile).filter(SourceFile.hash == identifier).one_or_none()
        present, online_only = _source_file_state(source.path) if source else (True, False)
        if source and (not present or online_only) and not force:
            raise PermissionError(
                "The original source is unavailable. Confirm forced cleanup before removing its only local cache."
            )
        return cache.remove_hash_cache(identifier, cache_dir=CACHE_DIR)
    if kind == "analysis_artifacts" and identifier.isdigit():
        removed = _remove_directory(CACHE_DIR / "analysis" / "artifacts" / identifier)
        analysis_cache.clear_prepared_markers(int(identifier))
        analysis_cache.invalidate_size_tracker()
        return removed
    raise ValueError("Unknown cache item")


def enforce_scientific_limit(db: Session, limit_bytes: int | None) -> int:
    """Evict the least recently used rebuildable caches down to 90 % of the budget.

    Spec 138 D2: the cache folders are measured first; under the budget this
    returns without a database query or a source stat. Over it, only the sources
    of the cache folders the walk actually reaches are checked, oldest first, so
    evictions match checking every source up front. A cache is kept while it is
    being built (``pending``), for a retained previous revision, and when its
    source is offline or an online-only placeholder (it could not be rebuilt
    without downloading).
    """
    if limit_bytes is None:
        return 0
    scanned = _scan_scientific()
    total = sum(size for _directory, _count, size, _modified in scanned)
    if total <= limit_bytes:
        return 0
    pending = cache.pending_hashes()
    ordered = sorted(
        (modified or 0, size, directory)
        for directory, _count, size, modified in scanned
        if directory.name not in pending
    )
    from .analysis_refresh import retained_hashes

    retained = retained_hashes(db)
    rows = {
        row[1]: row
        for row in _source_rows(db, {directory.name for *_rest, directory in ordered} - retained)
    }
    target = int(limit_bytes * 0.9)
    removed = 0
    walk = _availability_walk(ordered, rows, retained)
    while total > target:
        # Ask for the next evictable entry only while still over the target, so
        # no source past the stopping point is checked.
        entry = next(walk, None)
        if entry is None:
            break
        directory = entry[2]
        actual_removed = cache.remove_hash_cache(directory.name, cache_dir=CACHE_DIR)
        total -= actual_removed
        removed += actual_removed
    return removed


_PREFETCH = 16


def _availability_walk(ordered, rows: dict[str, tuple], retained: set[str]):
    """Yield the evictable entries of ``ordered``, checking sources only as reached.

    Orphaned checksum folders are always disposable. A referenced cache is
    protected when its source is unavailable and therefore cannot be rebuilt.
    Network stats for the next few online sources start together.
    """
    from . import network_paths, source_location

    def online_path(entry) -> str | None:
        row = rows.get(entry[2].name)
        return row[2] if row is not None and row[4] == "online" else None

    futures: dict[int, Any] = {}
    for index, entry in enumerate(ordered):
        name = entry[2].name
        if name in retained:
            continue
        row = rows.get(name)
        if row is None:
            yield entry
            continue
        path = online_path(entry)
        if path is None:
            continue  # offline or missing: the only local copy
        for ahead in range(index, min(len(ordered), index + _PREFETCH)):
            candidate = online_path(ordered[ahead])
            if ahead not in futures and candidate and network_paths.is_network_path(candidate):
                futures[ahead] = source_location.recent_network_stat(candidate)
        future = futures.pop(index, None)
        if future is None:
            present, online_only = _source_file_state(path)
        else:
            try:
                present, online_only = _state_from_stat(future.result())
            except Exception:
                present, online_only = False, False
        if present and not online_only:
            yield entry


class WarmupCoordinator:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: list[dict[str, Any]] = []
        self._next_index = 0
        self._active: dict[str, Any] | None = None
        self._job_id: int | None = None
        self._fingerprint: str | None = None
        self._probe: str | None = None
        # Idle preparation must not recreate a failed job on every browser poll.
        # A manual rebuild or an invalidation can retry the same plot immediately.
        self._failures: dict[tuple, int] = {}
        self._generation_lock = threading.Lock()
        self._generation = 0
        self._paused = False
        self._pause_requested = False

    def cancel_pending_for_rebuild(self) -> bool:
        """Supersede queued idle work, but never interrupt an active render."""
        with self._lock:
            if self._active is not None:
                return False
            if self._job_id is not None:
                current = background_jobs.get_job(self._job_id)
                if current and current.get("status") in {"running", "paused"}:
                    background_jobs.update_job(
                        self._job_id,
                        status="completed",
                        description="Superseded by a manual cache rebuild",
                        completed=current.get("total", current.get("completed", 0)),
                    )
            self._failures.clear()
            self._tasks = []
            self._next_index = 0
            self._job_id = None
            self._fingerprint = None
            self._probe = None
            self._paused = False
            self._pause_requested = False
            return True

    def _tasks_for_analyses(
        self,
        db: Session,
        analyses: list[Analysis],
    ) -> list[dict[str, Any]]:
        with self._generation_lock:
            self._generation += 1
            generation = self._generation
        tasks: list[dict[str, Any]] = []
        for analysis in analyses:
            analysis_spec = analysis.spec or {}
            if analysis_engine.canonical_cycling_capability(db, analysis_spec) is not None:
                # Retired/metadata-only sources may still have old artifact
                # bytes and ready markers on disk, but neither is live truth.
                # Remove only the marker so a future capability restoration
                # cannot adopt the retired artifact by identity alone.
                for plot in analysis_spec.get("saved_plots") or []:
                    if plot.get("id"):
                        analysis_cache.clear_prepared_marker(
                            analysis.id, str(plot.get("id"))
                        )
                continue
            for plot in (analysis_spec.get("saved_plots") or []):
                if not plot.get("id"):
                    continue
                tab = str(plot.get("tab") or "cycles")
                plot_family = "rate_capability" if tab == "crate" else tab
                if (
                    plot_family in analysis_engine.PROTOCOL_DERIVED_FAMILIES
                    and analysis_engine.multi_source_cells_for_spec(db, analysis.spec or {})
                ):
                    continue
                expected_signature = analysis_cache.saved_plot_data_signature(db, analysis, plot)
                # A plot whose prepared marker still matches its current data
                # signature and revision needs no work: keep it out of the
                # queue entirely so saving one new plot produces a one-item
                # job instead of a walk over every saved plot.
                marker = analysis_cache.load_prepared_marker(analysis.id, str(plot.get("id")))
                if (
                    marker
                    and marker.get("data_signature") == expected_signature
                    and marker.get("plot_modified_at") == plot.get("modified_at")
                    and marker.get("thumbnail_cache_version")
                    == analysis_cache.THUMBNAIL_CACHE_VERSION
                    and marker.get("disposition") == "unavailable"
                ):
                    continue
                if (
                    marker
                    and marker.get("data_signature") == expected_signature
                    and marker.get("plot_modified_at") == plot.get("modified_at")
                    and marker.get("thumbnail_cache_version")
                    == analysis_cache.THUMBNAIL_CACHE_VERSION
                    and analysis_cache.load_latest_thumbnail(
                        analysis.id,
                        str(plot.get("id")),
                        "saved",
                        expected_data_signature=expected_signature,
                    )
                    is not None
                ):
                    # Spec 132.6 D2: the row thumbnail is the prepared state;
                    # the hover thumbnail is made on first hover.
                    continue
                tasks.append(
                    {
                        "id": f"{analysis.id}:{plot.get('id')}:{generation}",
                        "analysis_id": analysis.id,
                        "analysis_title": analysis.title,
                        "analysis_modified_at": (
                            analysis.modified_at.isoformat() if analysis.modified_at else None
                        ),
                        "expected_data_signature": expected_signature,
                        "plot_id": str(plot.get("id")),
                        "plot_title": str(plot.get("name") or "Saved plot"),
                        "plot_modified_at": plot.get("modified_at"),
                        "tab": tab,
                    }
                )
        return tasks

    @staticmethod
    def _job_items(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "id": task["id"],
                "label": f"{task['analysis_title']} — {task['plot_title']}",
                "status": "queued",
            }
            for task in tasks[:200]
        ]

    @staticmethod
    def _analysis_probe(db: Session) -> str:
        """Cheap change indicator: avoids re-fingerprinting every plot on
        every idle poll. Source/cell changes bypass this via direct
        enqueue_analyses calls, so analysis count + latest modification is a
        sufficient trigger for a full rescan. Include the thumbnail renderer
        version so an application upgrade cannot reuse an all-ready probe
        created for an obsolete preview format."""
        from sqlalchemy import func

        count, latest = db.query(func.count(Analysis.id), func.max(Analysis.modified_at)).one()
        return (
            f"thumbnail-v{analysis_cache.THUMBNAIL_CACHE_VERSION}:"
            f"{count}:{latest.isoformat() if latest else ''}"
        )

    @staticmethod
    def _identity(task):
        return (task["analysis_id"], task["plot_id"], task.get("plot_modified_at"), task["expected_data_signature"])

    def start(self, db: Session, *, force: bool = False) -> dict[str, Any]:
        probe = self._analysis_probe(db)
        with self._lock:
            if self._job_id is not None:
                current = background_jobs.get_job(self._job_id)
                if current and current.get("status") in {"running", "paused"}:
                    return current
                if not force and current and probe == self._probe:
                    return current

        analyses = db.query(Analysis).order_by(Analysis.id).all()
        tasks = self._tasks_for_analyses(db, analyses)
        # Plot-level identity: an analysis autosave that does not touch any
        # saved plot must not spawn a fresh warmup job over all plots.
        with self._lock:
            wanted = {self._identity(task) for task in tasks}
            self._failures = {} if force else {k: v for k, v in self._failures.items() if k in wanted}
            tasks = [task for task in tasks if self._failures.get(self._identity(task), 0) < 2]
        fingerprint = json.dumps(
            [
                (
                    task["analysis_id"],
                    task["plot_id"],
                    task["plot_title"],
                    task["plot_modified_at"],
                    task["expected_data_signature"],
                )
                for task in tasks
            ]
        )
        with self._lock:
            if self._job_id is not None:
                current = background_jobs.get_job(self._job_id)
                if current and current.get("status") in {"running", "paused"}:
                    return current
                if not force and fingerprint == self._fingerprint:
                    self._probe = probe
                    return current or {"status": "completed", "total": len(tasks), "completed": len(tasks)}
                if not tasks and current:
                    # Everything is prepared: refresh the bookkeeping without
                    # spawning an empty job on each analysis edit.
                    self._fingerprint = fingerprint
                    self._probe = probe
                    return current
            self._tasks = tasks
            self._next_index = 0
            self._active = None
            self._paused = False
            self._pause_requested = False
            self._fingerprint = fingerprint
            self._probe = probe
            self._job_id = background_jobs.create_job(
                kind="cache_warmup",
                title="Preparing analysis cache",
                description="Checking saved plots",
                total=len(tasks),
                items=self._job_items(tasks),
            )
            if not tasks:
                background_jobs.update_job(self._job_id, status="completed", description="Analysis cache is ready")
            return background_jobs.get_job(self._job_id) or {}

    def enqueue_analyses(self, db: Session, analysis_ids: set[int]) -> dict[str, int]:
        if not analysis_ids:
            return {"analyses": 0, "plots": 0}
        analyses = (
            db.query(Analysis)
            .filter(Analysis.id.in_(sorted(analysis_ids)))
            .order_by(Analysis.id)
            .all()
        )
        fresh = self._tasks_for_analyses(db, analyses)
        if not fresh:
            return {"analyses": len(analyses), "plots": 0}
        with self._lock:
            for task in fresh:
                self._failures.pop(self._identity(task), None)
            pending_revisions = {
                (
                    task["analysis_id"],
                    task["plot_id"],
                    task["analysis_modified_at"],
                    task["expected_data_signature"],
                )
                for task in self._tasks[self._next_index :]
            }
            active_revision = (
                (
                    self._active["analysis_id"],
                    self._active["plot_id"],
                    self._active["analysis_modified_at"],
                    self._active["expected_data_signature"],
                )
                if self._active is not None
                else None
            )
            additions = [
                task
                for task in fresh
                if (
                    task["analysis_id"],
                    task["plot_id"],
                    task["analysis_modified_at"],
                    task["expected_data_signature"],
                )
                not in pending_revisions
                and (
                    task["analysis_id"],
                    task["plot_id"],
                    task["analysis_modified_at"],
                    task["expected_data_signature"],
                )
                != active_revision
            ]
            if not additions:
                return {"analyses": len(analyses), "plots": 0}

            current = background_jobs.get_job(self._job_id) if self._job_id is not None else None
            if current and current.get("status") in {"running", "paused"}:
                # Spec 132.2 U4: an older queued revision of the same plot is
                # retired now, not walked again (a signature each) when reached.
                replaced = {(task["analysis_id"], task["plot_id"]) for task in additions}
                for task in self._tasks[self._next_index :]:
                    if task.get("cancelled") or (task["analysis_id"], task["plot_id"]) not in replaced:
                        continue
                    task["cancelled"] = True
                    task["activity_state"] = "superseded"
                    background_jobs.record_result(
                        self._job_id,
                        task["id"],
                        status="skipped",
                        detail="Superseded by newer source or analysis data",
                        error=None,
                        counter="skipped",
                    )
                self._tasks.extend(additions)
                background_jobs.append_items(
                    self._job_id,
                    self._job_items(additions),
                    total_increment=len(additions),
                )
                background_jobs.update_job(
                    self._job_id,
                    description=f"Queued {len(additions)} refreshed plot{'s' if len(additions) != 1 else ''}",
                )
            else:
                pause_requested = self._pause_requested
                self._tasks = additions
                self._next_index = 0
                self._active = None
                self._paused = pause_requested
                self._job_id = background_jobs.create_job(
                    kind="cache_warmup",
                    title="Refreshing analysis cache",
                    description="Source data changed",
                    total=len(additions),
                    items=self._job_items(additions),
                )
                if pause_requested:
                    background_jobs.update_job(
                        self._job_id,
                        status="paused",
                        description="Paused until CellXplorer is idle",
                    )
            return {"analyses": len(analyses), "plots": len(additions)}

    def request_pause(self) -> dict[str, Any]:
        with self._lock:
            self._pause_requested = True
            if self._active is None:
                self._paused = True
                if self._job_id is not None:
                    current = background_jobs.get_job(self._job_id)
                    if current and current.get("status") == "running":
                        background_jobs.update_job(
                            self._job_id,
                            status="paused",
                            description="Paused until CellXplorer is idle",
                        )
            return {
                "paused": self._paused,
                "finishing_current": self._active is not None,
                "job_id": self._job_id,
            }

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self._pause_requested = False
            was_paused = self._paused
            self._paused = False
            if was_paused and self._job_id is not None:
                current = background_jobs.get_job(self._job_id)
                if current and current.get("status") == "paused":
                    background_jobs.update_job(
                        self._job_id,
                        status="running",
                        description="Resuming analysis cache preparation",
                    )
            return {"paused": False, "job_id": self._job_id}

    @staticmethod
    def _is_current(task: dict[str, Any], db: Session | None = None) -> bool:
        owns_session = db is None
        session = db or SessionLocal()
        try:
            analysis = session.get(Analysis, task["analysis_id"])
            if analysis is None:
                return False
            modified_at = analysis.modified_at.isoformat() if analysis.modified_at else None
            if modified_at != task["analysis_modified_at"]:
                return False
            plot = next(
                (
                    candidate
                    for candidate in ((analysis.spec or {}).get("saved_plots") or [])
                    if str(candidate.get("id")) == task["plot_id"]
                ),
                None,
            )
            if plot is None:
                return False
            tab = str(plot.get("tab") or "cycles")
            plot_family = "rate_capability" if tab == "crate" else tab
            if analysis_engine.canonical_cycling_capability(session, analysis.spec or {}) is not None:
                return False
            if (
                plot_family in analysis_engine.PROTOCOL_DERIVED_FAMILIES
                and analysis_engine.multi_source_cells_for_spec(session, analysis.spec or {})
            ):
                return False
            return (
                analysis_cache.saved_plot_data_signature(session, analysis, plot)
                == task["expected_data_signature"]
            )
        finally:
            if owns_session:
                session.close()

    def authorize_task(
        self,
        task_id: str,
        analysis_id: int,
        plot_id: str,
        expected_data_signature: str,
        expected_analysis_modified_at: str | None,
    ) -> bool:
        with self._lock:
            task = self._active
            return bool(
                task
                and task["id"] == task_id
                and task["analysis_id"] == analysis_id
                and task["plot_id"] == plot_id
                and task["expected_data_signature"] == expected_data_signature
                and task["analysis_modified_at"] == expected_analysis_modified_at
            )

    def analysis_activity_states(self, analysis_ids: set[int]) -> dict[int, str]:
        """Cheap current preparation state; no cache or source-file probes."""
        with self._lock:
            job = background_jobs.get_job(self._job_id) if self._job_id is not None else None
            if not job:
                return {}
            items = {item["id"]: item for item in job.get("items", [])}
            # Processing details are capped at 200; task outcomes are compact
            # queue bookkeeping and cover every plot, including omitted rows.
            latest = {}
            for task in self._tasks:
                if task["analysis_id"] in analysis_ids:
                    latest[(task["analysis_id"], task.get("plot_id", task["id"]))] = task
            result = {}
            for analysis_id in analysis_ids:
                states = [task.get("activity_state", items.get(task["id"], {}).get("status", "queued"))
                          for task in latest.values() if task["analysis_id"] == analysis_id]
                if not states:
                    continue
                if any(state in {"failed", "skipped"} for state in states):
                    result[analysis_id] = "needs_attention"
                elif any(state in {"queued", "processing"} for state in states):
                    result[analysis_id] = "paused" if job["status"] == "paused" else "refreshing"
                elif "superseded" in states:
                    result[analysis_id] = "changed_since_update"
                else:
                    result[analysis_id] = "ready"
            return result

    def foreground_ready(self, analysis_id: int, plot_id: str) -> int:
        """Retire matching idle work after the user has generated this plot."""
        retired = 0
        with self._lock:
            job_id = self._job_id
            if self._active is not None and (
                self._active["analysis_id"], self._active["plot_id"]
            ) == (analysis_id, plot_id):
                self._active["activity_state"] = "ready"
                if job_id is not None:
                    background_jobs.record_result(
                        job_id,
                        self._active["id"],
                        status="skipped",
                        detail="Prepared while the plot was open",
                        error=None,
                        counter="skipped",
                    )
                self._active = None
                retired += 1
            for task in self._tasks[self._next_index :]:
                if task.get("cancelled") or (
                    task["analysis_id"], task["plot_id"]
                ) != (analysis_id, plot_id):
                    continue
                task["cancelled"] = True
                task["activity_state"] = "ready"
                if job_id is not None:
                    background_jobs.record_result(
                        job_id,
                        task["id"],
                        status="skipped",
                        detail="Prepared while the plot was open",
                        error=None,
                        counter="skipped",
                    )
                retired += 1
            if (
                retired
                and job_id is not None
                and self._active is None
                and all(task.get("cancelled") for task in self._tasks[self._next_index :])
            ):
                background_jobs.update_job(
                    job_id,
                    status="completed",
                    description="Analysis cache preparation finished",
                )
        return retired

    def next_task(self, db: Session | None = None) -> dict[str, Any] | None:
        while True:
            with self._lock:
                if self._active is not None:
                    return dict(self._active)
                if self._pause_requested or self._paused:
                    return None
                if self._next_index >= len(self._tasks):
                    return None
                self._active = self._tasks[self._next_index]
                self._next_index += 1
                task = dict(self._active)
            if not task.get("cancelled") and self._is_current(task, db):
                with self._lock:
                    if self._active is None or self._active["id"] != task["id"]:
                        continue
                    self._active["activity_state"] = "processing"
                    if self._job_id is not None:
                        background_jobs.update_item(
                            self._job_id,
                            task["id"],
                            status="processing",
                            detail="Preparing cached plot",
                        )
                        background_jobs.update_job(
                            self._job_id,
                            description=f"Preparing {task['analysis_title']} — {task['plot_title']}",
                        )
                    return task
            with self._lock:
                if self._active is not None and self._active["id"] == task["id"]:
                    if not task.get("cancelled"):
                        self._active["activity_state"] = "superseded"
                    if not task.get("cancelled") and self._job_id is not None:
                        background_jobs.record_result(
                            self._job_id,
                            task["id"],
                            status="skipped",
                            detail="Superseded by newer source or analysis data",
                            error=None,
                            counter="skipped",
                        )
                    self._active = None
                    if self._job_id is not None and self._next_index >= len(self._tasks):
                        background_jobs.update_job(
                            self._job_id,
                            status="completed",
                            description="Analysis cache preparation finished",
                        )

    def complete(
        self,
        task_id: str,
        *,
        status: str,
        detail: str | None,
        error: str | None,
        db: Session | None = None,
    ) -> dict[str, Any]:
        finished = False
        capability_unavailable = False
        job_id: int | None
        with self._lock:
            if self._active is None or self._active["id"] != task_id:
                return {"ok": False, "detail": "Task is no longer active"}
            job_id = self._job_id
            completed_task = self._active
            self._active = None
        # Spec 138.5 U4: the capability check reads the database and the
        # thumbnail check reads the disk, so they run without the lock. The task
        # is no longer active, so a second report for it is refused above.
        if status == "ready" and not error and db is not None:
            analysis = db.get(Analysis, completed_task["analysis_id"])
            if analysis is None or analysis_engine.canonical_cycling_capability(
                db, analysis.spec or {}
            ) is not None:
                # A source can be withdrawn after _is_current() admits a
                # task but before the browser reports its render. Do not
                # inspect old thumbnails or record a marker in that race.
                capability_unavailable = True
                status = "skipped"
                detail = "Canonical cycling data is unavailable for this saved plot"
                error = None
                analysis_cache.clear_prepared_marker(
                    completed_task["analysis_id"], completed_task["plot_id"]
                )
        if status == "ready" and not error:
            has_saved = analysis_cache.load_latest_thumbnail(
                completed_task["analysis_id"],
                completed_task["plot_id"],
                "saved",
                expected_data_signature=completed_task["expected_data_signature"],
            )
            # Spec 132.6 D2: the hover thumbnail is made on first hover.
            if has_saved is None:
                status = "failed"
                detail = "Thumbnail was not persisted"
                error = "The saved-row thumbnail is required"
        with self._lock:
            identity = self._identity(completed_task)
            if error:
                # A missing write may be transient. Give it one retry. A refused
                # computation waits for new inputs or a deliberate retry.
                attempts = self._failures.get(identity, 0) + 1
                self._failures[identity] = attempts if error == "The saved-row thumbnail is required" else 2
                if self._failures[identity] < 2:
                    self._fingerprint = None
                    self._probe = None
            else:
                self._failures.pop(identity, None)
            completed_task["activity_state"] = "failed" if error else status
            if job_id is not None:
                background_jobs.record_result(
                    job_id,
                    task_id,
                    status=status,
                    detail=detail,
                    error=error,
                    counter="failed" if error else status,
                )
                # The queue may have moved on while the lock was released: a
                # rebuild can replace the job, and the next task can already be
                # active. Only this job's own end is recorded here.
                if self._job_id != job_id:
                    pass
                elif self._next_index >= len(self._tasks) and self._active is None:
                    finished = True
                    background_jobs.update_job(
                        job_id,
                        status="completed",
                        description="Analysis cache preparation finished",
                    )
                elif self._pause_requested and self._active is None:
                    self._paused = True
                    background_jobs.update_job(
                        job_id,
                        status="paused",
                        description="Paused until CellXplorer is idle",
                    )
        if status in {"ready", "skipped"} and not error and not capability_unavailable:
            # Record what this plot was prepared for, so the next queue
            # build can skip it. Covers both fresh renders and tasks that
            # completed straight from an existing cache entry. A skipped
            # result is durable only for the exact scientific identity and
            # plot revision; if a later source gains the requested capability,
            # the signature changes and the plot is queued again.
            analysis_cache.store_prepared_marker(
                completed_task["analysis_id"],
                completed_task["plot_id"],
                completed_task["expected_data_signature"],
                completed_task.get("plot_modified_at"),
                disposition="unavailable" if status == "skipped" else "ready",
            )
        if finished:
            activity_db = db if db is not None else SessionLocal()
            try:
                record_activity(
                    activity_db,
                    category="system",
                    action="cache_warmup_completed",
                    message="Background analysis cache preparation finished.",
                    details={"plots": len(self._tasks)},
                )
                activity_db.commit()
            finally:
                if db is None:
                    activity_db.close()
        return {"ok": True, "finished": finished, "job_id": job_id}


warmup = WarmupCoordinator()


def _analysis_references_cell(
    analysis: Analysis,
    cell_id: int,
    replicate_group_ids: set[int],
) -> bool:
    return _spec_references_cell(analysis.spec, cell_id, replicate_group_ids)


def _spec_references_cell(spec: dict | None, cell_id: int, replicate_group_ids: set[int]) -> bool:
    spec = spec or {}
    selections = [spec.get("selection") or {}]
    selections.extend(
        (plot.get("selection") or {})
        for plot in (spec.get("saved_plots") or [])
    )
    for selection in selections:
        for entry in selection.get("entries") or []:
            kind = entry.get("kind")
            ref_id = entry.get("ref_id")
            if kind == "cell" and ref_id == cell_id:
                return True
            if kind == "replicate_group" and ref_id in replicate_group_ids:
                return True
    return False


def _analysis_title_summary(titles: list[str], limit: int = 3) -> str:
    quoted = [f"'{title}'" for title in titles[:limit]]
    if len(titles) > limit:
        quoted.append(f"{len(titles) - limit} more")
    return ", ".join(quoted)


def _analysis_selections(db: Session) -> list[tuple[int, str, dict | None]]:
    """``(id, title, spec)`` of every analysis (Spec 138.5 U4).

    Only these columns are read, so no Analysis object is built. An analysis
    changed in this session but not yet flushed is read from the session, as
    the full-object query returned it.
    """
    unflushed = [obj for obj in (*db.new, *db.dirty) if isinstance(obj, Analysis)]
    if unflushed:
        return [(analysis.id, analysis.title, analysis.spec) for analysis in db.query(Analysis).all()]
    return [tuple(row) for row in db.query(Analysis.id, Analysis.title, Analysis.spec).all()]


def _replicate_groups_by_cell(db: Session, cell_ids: set[int]) -> dict[int, set[int]]:
    """Each cell's replicate groups, from one ``IN (...)`` query."""
    groups: dict[int, set[int]] = {cell_id: set() for cell_id in cell_ids}
    if cell_ids:
        for cell_id, group_id in (
            db.query(ReplicateGroupCell.cell_id, ReplicateGroupCell.group_id)
            .filter(ReplicateGroupCell.cell_id.in_(sorted(cell_ids)))
            .all()
        ):
            groups[cell_id].add(group_id)
    return groups


def dependent_analysis_ids(db: Session, cell_ids: Iterable[int]) -> list[int]:
    """Return every analysis whose live or saved selection references the cells."""
    requested = {int(cell_id) for cell_id in cell_ids}
    if not requested:
        return []
    analyses = _analysis_selections(db)
    groups = _replicate_groups_by_cell(db, requested)
    affected: set[int] = set()
    for cell_id in requested:
        affected.update(
            analysis_id
            for analysis_id, _title, spec in analyses
            if _spec_references_cell(spec, cell_id, groups[cell_id])
        )
    return sorted(affected)


def invalidate_cell_dependents(
    db: Session,
    cell_id: int,
    *,
    source_id: int | None = None,
    source_ids: list[int] | None = None,
    queue_warmup: bool = True,
    reason: str = "source_update",
    update_batch_key: str | None = None,
    added_cycles: int | None = None,
    defer_warmup: bool = False,
) -> dict[str, Any]:
    """Invalidate visual caches after the cell's data-affecting inputs changed.

    Covers both newly adopted source bytes and edits to cell properties that
    enter the cache key (name, archived flag, mass/capacity/area overrides).

    ``defer_warmup`` (Spec 132.2 U4): the caller queues the affected analyses'
    saved plots once, with ``queue_warmup_for_analyses``, after a batch of
    updates, instead of once per updated source.
    """
    replicate_group_ids = _replicate_groups_by_cell(db, {cell_id})[cell_id]
    affected_titles: dict[int, str] = {
        analysis_id: title
        for analysis_id, title, spec in _analysis_selections(db)
        if _spec_references_cell(spec, cell_id, replicate_group_ids)
    }
    affected = set(affected_titles)
    for analysis_id in affected:
        analysis_cache.delete_analysis_artifacts(analysis_id)

    queued = {"analyses": len(affected), "plots": 0}
    if affected and queue_warmup and not defer_warmup and load_policy(db).warmup_enabled:
        queued = warmup.enqueue_analyses(db, affected)
    if affected:
        if reason in {"source_update", "continuation_attached"}:
            record_analysis_update(
                db, cell_id=cell_id, source_id=source_id, source_ids=source_ids,
                analysis_titles=affected_titles, batch_key=update_batch_key,
                added_cycles=added_cycles,
            )
        cause_labels = {
            "source_update": "Source update",
            "cell_edit": "Cell property change",
            "continuation_attached": "Continuation attached",
            "source_order_changed": "Source order changed",
            "continuation_detached": "Continuation detached",
        }
        cause = cause_labels.get(reason, "Cell data change")
        titles = _analysis_title_summary(
            [affected_titles[analysis_id] for analysis_id in sorted(affected)]
        )
        message = (
            f"{cause} invalidated cached plots of {titles}; "
            f"queued {queued['plots']} saved plot"
            f"{'s' if queued['plots'] != 1 else ''} for refresh."
            if queued["plots"]
            else f"{cause} invalidated cached plots of {titles}; their refresh is queued after the update."
            if defer_warmup and queue_warmup
            else f"{cause} invalidated cached plots of {titles}; their refresh is already queued."
        )
        record_activity(
            db,
            category="cache",
            action="analysis_cache_invalidated",
            message=message,
            entity_type="cell",
            entity_id=cell_id,
            details={
                "source_id": source_id,
                "reason": reason,
                "analysis_ids": sorted(affected),
                "analysis_titles": [affected_titles[a] for a in sorted(affected)],
                "queued_plots": queued["plots"],
            },
        )
    return {
        "cell_id": cell_id,
        "analysis_ids": sorted(affected),
        "queued_plots": queued["plots"],
    }

def queue_warmup_for_analyses(db: Session, analysis_ids: set[int]) -> dict[str, int]:
    """Queue the saved plots of analyses a batch of updates invalidated (Spec 132.2 U4)."""
    if not analysis_ids or not load_policy(db).warmup_enabled:
        return {"analyses": len(analysis_ids), "plots": 0}
    return warmup.enqueue_analyses(db, set(analysis_ids))


_maintenance_stop = threading.Event()
_maintenance_thread: threading.Thread | None = None


def _sweep_staging_copies() -> None:
    """Remove staging copies left by a crashed or killed build (Spec 128)."""
    try:
        removed = cache.sweep_staging()
    except Exception:
        logger.exception("could not sweep cache staging copies")
        return
    if removed:
        logger.info("removed %d stale cache staging copies", removed)
    # Spec 128.2 P4: inspection copies expire after 15 minutes; folders a
    # crashed process left are removed once that old.
    try:
        from . import import_inspection

        expired = import_inspection.sweep_inspection_copies()
    except Exception:
        logger.exception("could not sweep inspection copies")
        return
    if expired:
        logger.info("removed %d expired inspection copies", expired)


def _prune_incremental_pointers() -> None:
    """Spec 132.4: pointers of grown sources whose cache is gone, and crash leftovers."""
    try:
        from . import incremental_build

        pruned = incremental_build.prune_pointers()
    except Exception:
        logger.exception("could not prune incremental build pointers")
        return
    if pruned:
        logger.info("removed %d stale incremental build pointers", pruned)


def _idle_database_maintenance() -> None:
    """Bounded incremental vacuum once auto_vacuum is incremental (Spec 128)."""
    from ..db import engine
    from .database_maintenance import run_idle_maintenance

    run_idle_maintenance(engine)


def _maintenance_loop() -> None:
    from .process_priority import apply_background_thread_priority

    apply_background_thread_priority()
    _sweep_staging_copies()
    _prune_incremental_pointers()
    configure_from_database()
    while not _maintenance_stop.wait(300):
        _sweep_staging_copies()
        _prune_incremental_pointers()
        _idle_database_maintenance()
        db = SessionLocal()
        try:
            policy = load_policy(db)
        finally:
            db.close()
        analysis_cache.configure_limit(policy.analysis_limit_bytes)
        _enforce_in_own_session(policy.scientific_limit_bytes)


def start_cache_maintenance() -> None:
    global _maintenance_thread
    if _maintenance_thread is not None and _maintenance_thread.is_alive():
        return
    _maintenance_stop.clear()
    _maintenance_thread = threading.Thread(
        target=_maintenance_loop,
        name="cache-maintenance",
        daemon=True,
    )
    _maintenance_thread.start()


def stop_cache_maintenance() -> None:
    _maintenance_stop.set()
