"""The canonical Library: Cells, source-chain compatibility rows, metadata, and tags."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from time import monotonic
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import case, func, literal_column
from sqlalchemy.orm import Session, selectinload

from ..config import CALC_VERSION
from ..db import SessionLocal, get_db
from ..models import (
    Analysis,
    Cell,
    CellMetadata,
    CellTag,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    GroupCell,
    ProjectCell,
    ReplicateGroup,
    ReplicateGroupCell,
    SourceFile,
    Tag,
    Test,
    TestFile,
)
from ..services import analysis_refresh, background_jobs
from ..services import database_maintenance, network_paths
from ..services.activity_log import record_activity
from ..services import maccor_metadata
from ..services import cloud_files
from ..services import power_state
from ..services import source_location
from ..services.cloud_files import stat_cloud_only
from ..services.source_extensions import MACCOR_CHANNEL_FORMAT, extension_key
from ..services.lazy_module import LazyModule
from ..services.process_priority import (
    apply_background_thread_priority,
    process_pool_executor,
    thread_pool_executor,
)
from .files import file_dict


def _load_numpy():
    import numpy

    return numpy


def _load_analysis_engine():
    from ..services import analysis_engine

    return analysis_engine


def _load_cache_maintenance():
    from ..services import cache_maintenance

    return cache_maintenance


def _load_cache():
    from ..services import cache as module

    return module


def _load_parsing():
    from ..services import parsing as module

    return module


def _load_protocol():
    from ..services import protocol as module

    return module


def _load_scanner():
    from ..services import scanner as module

    return module


def _load_stitch():
    from ..services import stitch as module

    return module


np = LazyModule(_load_numpy)
analysis_svc = LazyModule(_load_analysis_engine)
cache = LazyModule(_load_cache)
parsing = LazyModule(_load_parsing)
protocol = LazyModule(_load_protocol)
scanner = LazyModule(_load_scanner)
stitch = LazyModule(_load_stitch)



def _load_analysis_usage():
    # Lazy so importing this router does not pull analysis_engine -> pandas before uvicorn can
    # bind (spec 031). Only Cell deletion needs it, to strip sample folders (Spec 133).
    from ..services import analysis_usage

    return analysis_usage


analysis_usage = LazyModule(_load_analysis_usage)

router = APIRouter(prefix="/api", tags=["library"])

logger = logging.getLogger(__name__)

_source_check_job_lock = threading.Lock()
_source_check_jobs: dict[int, dict] = {}
_latest_source_check_job_id: int | None = None
_next_source_check_job_id = 1
_JobThread = threading.Thread


def source_file_needs_cache(sf: SourceFile) -> bool:
    if parsing.source_record_metadata_only(sf):
        return False
    if sf.parse_status != "parsed":
        return True
    expected = parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    if sf.parser_version != expected:
        return True
    if sf.cycle_count is None or sf.row_count is None:
        return True
    return not cache.has_cycles(sf.hash, sf.parser_version, CALC_VERSION)


def _ordered_cell_source_files(cell: Cell) -> list[SourceFile]:
    """Return one Cell's ordered sources through the canonical invariant."""
    return [link.file for link in analysis_svc.ordered_cell_source_links(cell)]


def delete_empty_replicate_groups(db: Session) -> list[int]:
    """Remove replicate groups that no longer reference any cell.

    One aggregate query, not a COUNT per group. Call this once after a batch of
    cell deletions rather than once per cell: at 20 groups the per-cell form
    issued ~21,000 reads to delete 1,000 cells.
    """
    empty_group_ids = [
        row[0]
        for row in db.query(ReplicateGroup.id)
        .outerjoin(ReplicateGroupCell, ReplicateGroupCell.group_id == ReplicateGroup.id)
        .group_by(ReplicateGroup.id)
        .having(func.count(ReplicateGroupCell.cell_id) == 0)
        .order_by(ReplicateGroup.id)
        .all()
    ]
    deleted: list[int] = []
    for chunk in _id_chunks(empty_group_ids):
        db.query(FolderReplicateGroup).filter(
            FolderReplicateGroup.group_id.in_(chunk)
        ).delete(synchronize_session=False)
    for group_id in empty_group_ids:
        group = db.get(ReplicateGroup, group_id)
        if group is not None:
            # ORM delete, not a bulk statement: callers still holding this group
            # must see it gone from the session, not just from the table.
            db.delete(group)
            deleted.append(group_id)
    return deleted


def _source_is_available(source: SourceFile) -> bool:
    """Return whether a source can safely regenerate its cache."""
    return source.location_status == "online" and Path(source.path).is_file()


def remove_deleted_source_caches(source_hashes: list[str]) -> dict:
    """Remove caches for source rows deleted after the DB transaction commits.

    The original source files are never touched. Cache removal is deliberately
    best-effort: a failed filesystem cleanup must not make a successful Cell
    deletion look like it failed. The remaining orphan is eligible for the
    normal cache cleanup action.
    """
    bytes_removed = 0
    errors: list[str] = []
    for source_hash in dict.fromkeys(source_hashes):
        try:
            bytes_removed += cache.remove_hash_cache(source_hash)
        except (OSError, ValueError) as exc:
            logger.warning(
                "could not remove cache for deleted source %s: %s",
                source_hash[:12],
                exc,
            )
            errors.append(source_hash)
    return {
        "cache_bytes_removed": bytes_removed,
        "cache_cleanup_failed": len(errors),
    }


# Removing one cache is a small rmtree, so a handful stay on the request and the
# response can report the bytes reclaimed. A large deletion is different in kind:
# 1,000 sources is roughly 11 GB of Parquet, which belongs in the background with
# the other long filesystem work rather than holding the UI.
CACHE_CLEANUP_BACKGROUND_THRESHOLD = 25


# Removing a cache directory is I/O bound — stat every file, then unlink the
# tree — so a small thread pool overlaps the syscalls. Measured on NTFS: 2.2x at
# four threads, with little beyond that. Threads, not processes: the work never
# holds the GIL, and the parent spec permits conservative filesystem thread pools.
CACHE_CLEANUP_WORKERS = 4


def _remove_one_source_cache(source_hash: str) -> tuple[str, int, str | None]:
    try:
        return source_hash, cache.remove_hash_cache(source_hash), None
    except (OSError, ValueError) as exc:
        # Best-effort, exactly as on the synchronous path: an orphaned cache is
        # reclaimable by the normal cleanup action and must never make a
        # committed Cell deletion look like it failed.
        logger.warning("could not remove cache for deleted source %s: %s", source_hash[:12], exc)
        return source_hash, 0, str(exc)


def run_source_cache_cleanup_job(source_hashes: list[str], background_job_id: int) -> None:
    apply_background_thread_priority()
    bytes_removed = 0
    failed = 0
    for source_hash in source_hashes:
        background_jobs.update_item(background_job_id, source_hash, status="processing")
    workers = min(CACHE_CLEANUP_WORKERS, len(source_hashes))
    with thread_pool_executor(max(1, workers)) as pool:
        for source_hash, removed, error in pool.map(_remove_one_source_cache, source_hashes):
            bytes_removed += removed
            if error is None:
                background_jobs.record_result(
                    background_job_id, source_hash, status="ready", counter="ready"
                )
            else:
                failed += 1
                background_jobs.record_result(
                    background_job_id,
                    source_hash,
                    status="failed",
                    error=error,
                    counter="failed",
                )
    description = f"Reclaimed {bytes_removed / 1e9:.1f} GB of cached cycling data"
    if failed:
        description += f"; {failed} could not be removed"
    background_jobs.update_job(
        background_job_id,
        status="completed",
        description=description,
        cache_bytes_removed=bytes_removed,
        cache_cleanup_failed=failed,
    )
    db = SessionLocal()
    try:
        record_activity(
            db,
            category="cell",
            action="cleanup_deleted_caches",
            message=description,
            severity="warning" if failed else "info",
            details={
                "background_job_id": background_job_id,
                "sources": len(source_hashes),
                "cache_bytes_removed": bytes_removed,
                "cache_cleanup_failed": failed,
            },
        )
        db.commit()
    finally:
        db.close()


def start_source_cache_cleanup(source_hashes: list[str]) -> dict:
    """Remove caches for deleted sources, in the background when there are many.

    The relational deletion has already committed when this runs, so the Cells
    are gone from the database either way; this only reclaims disk.
    """
    unique_hashes = list(dict.fromkeys(source_hashes))
    if len(unique_hashes) <= CACHE_CLEANUP_BACKGROUND_THRESHOLD:
        return {**remove_deleted_source_caches(unique_hashes), "cache_cleanup_job": None}
    background_job_id = background_jobs.create_job(
        kind="cache_cleanup",
        title="Removing cached cycling data",
        description=f"Reclaiming cache space for {len(unique_hashes)} deleted sources",
        total=len(unique_hashes),
        items=[{"id": source_hash, "label": source_hash[:12]} for source_hash in unique_hashes],
    )
    threading.Thread(
        target=run_source_cache_cleanup_job,
        args=(unique_hashes, background_job_id),
        daemon=True,
    ).start()
    return {
        "cache_bytes_removed": 0,
        "cache_cleanup_failed": 0,
        "cache_cleanup_job": {"job_id": background_job_id, "count": len(unique_hashes)},
    }


def delete_cell_from_library(db: Session, cell: Cell) -> dict:
    """Remove one cell and every active reference to it.

    Delegates to the batch path so the single-cell and multi-cell endpoints
    cannot drift apart in what they delete or preserve.
    """
    result = delete_cells_from_library(db, [cell.id])
    return {
        "deleted_cell_id": cell.id,
        "deleted_replicate_group_ids": result["deleted_replicate_group_ids"],
        "deleted_source_file_ids": result["deleted_source_file_ids"],
        "preserved_source_file_ids": result["preserved_source_file_ids"],
        "retained_source_file_ids": result["retained_source_file_ids"],
        "_cache_hashes_to_remove": result["_cache_hashes_to_remove"],
    }


def _id_chunks(ids: list[int], size: int = 500):
    """Yield id chunks small enough to stay well inside SQLite's variable limit."""
    for start in range(0, len(ids), size):
        yield ids[start : start + size]


def delete_cells_from_library(db: Session, cell_ids: list[int]) -> dict:
    """Remove many cells and every active reference to them, set at a time.

    Online SourceFile rows become unregistered data once their Cell is deleted,
    so they and their regenerable caches are removed after the transaction
    commits. Offline or changed sources are retained together with their cache:
    the cache may be the only locally readable copy of that data.

    Every dependent table is cleared with one statement per chunk rather than
    one per cell, and empty replicate groups are collected once at the end. The
    per-cell form issued ~55,000 statements to delete 1,000 cells. Cells,
    sources, and groups are still removed through the ORM so that callers
    holding those objects see them disappear from the session too.
    """
    unique_ids = list(dict.fromkeys(int(cell_id) for cell_id in cell_ids))
    if not unique_ids:
        return {
            "deleted_cell_ids": [],
            "deleted_replicate_group_ids": [],
            "missing_cell_ids": [],
            "deleted_source_file_ids": [],
            "preserved_source_file_ids": [],
            "retained_source_file_ids": [],
            "_cache_hashes_to_remove": [],
        }
    cells: dict[int, Cell] = {}
    for chunk in _id_chunks(unique_ids):
        for cell in db.query(Cell).filter(Cell.id.in_(chunk)).all():
            cells[cell.id] = cell
    deleted_cell_ids = [cell_id for cell_id in unique_ids if cell_id in cells]
    if not deleted_cell_ids:
        return {
            "deleted_cell_ids": [],
            "deleted_replicate_group_ids": [],
            "missing_cell_ids": list(unique_ids),
            "deleted_source_file_ids": [],
            "preserved_source_file_ids": [],
            "retained_source_file_ids": [],
            "_cache_hashes_to_remove": [],
        }

    # Sources in submitted-cell order, so the reported ids keep the order the
    # per-cell implementation produced.
    sources_by_cell: dict[int, list[SourceFile]] = {}
    for chunk in _id_chunks(deleted_cell_ids):
        rows = (
            db.query(Test.cell_id, SourceFile)
            .join(TestFile, TestFile.file_id == SourceFile.id)
            .join(Test, Test.id == TestFile.test_id)
            .filter(Test.cell_id.in_(chunk))
            .order_by(Test.cell_id, TestFile.position)
            .all()
        )
        for cell_id, source in rows:
            sources_by_cell.setdefault(int(cell_id), []).append(source)

    for chunk in _id_chunks(deleted_cell_ids):
        for model in (FolderCell, ProjectCell, GroupCell, ReplicateGroupCell, CellTag, CellMetadata):
            db.query(model).filter(model.cell_id.in_(chunk)).delete(synchronize_session=False)

    test_ids: list[int] = []
    for chunk in _id_chunks(deleted_cell_ids):
        test_ids.extend(row[0] for row in db.query(Test.id).filter(Test.cell_id.in_(chunk)).all())
    for chunk in _id_chunks(test_ids):
        db.query(TestFile).filter(TestFile.test_id.in_(chunk)).delete(synchronize_session=False)
        db.query(Test).filter(Test.id.in_(chunk)).delete(synchronize_session=False)

    all_source_ids = list(
        dict.fromkeys(
            source.id for sources in sources_by_cell.values() for source in sources
        )
    )
    remaining_source_file_ids: set[int] = set()
    for chunk in _id_chunks(all_source_ids):
        remaining_source_file_ids.update(
            source_id
            for (source_id,) in db.query(TestFile.file_id)
            .filter(TestFile.file_id.in_(chunk))
            .distinct()
            .all()
        )

    deleted_source_file_ids: list[int] = []
    preserved_source_file_ids: list[int] = []
    retained_source_file_ids: list[int] = []
    cache_hashes_to_remove: list[str] = []
    for cell_id in deleted_cell_ids:
        for source in sources_by_cell.get(cell_id, []):
            if source.id in remaining_source_file_ids:
                retained_source_file_ids.append(source.id)
            elif _source_is_available(source):
                db.delete(source)
                deleted_source_file_ids.append(source.id)
                cache_hashes_to_remove.append(source.hash)
            else:
                preserved_source_file_ids.append(source.id)
        db.delete(cells[cell_id])

    deleted_group_ids = delete_empty_replicate_groups(db)
    # Spec 133 E: deleted Cells and emptied groups leave every analysis's sample folders.
    analysis_usage.strip_samples_from_sample_folders(db, deleted_cell_ids, deleted_group_ids)
    return {
        "deleted_cell_ids": deleted_cell_ids,
        "deleted_replicate_group_ids": list(dict.fromkeys(deleted_group_ids)),
        "missing_cell_ids": [cell_id for cell_id in unique_ids if cell_id not in cells],
        "deleted_source_file_ids": deleted_source_file_ids,
        "preserved_source_file_ids": preserved_source_file_ids,
        "retained_source_file_ids": list(dict.fromkeys(retained_source_file_ids)),
        "_cache_hashes_to_remove": list(dict.fromkeys(cache_hashes_to_remove)),
    }


def _finite_sum(values) -> float | None:
    total = 0.0
    found = False
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isnan(number) or not math.isfinite(number):
            continue
        total += number
        found = True
    return round(total, 6) if found else None


def _finite_max(values) -> float | None:
    best = None
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isnan(number) or not math.isfinite(number):
            continue
        if best is None or number > best:
            best = number
    return round(best, 6) if best is not None else None


def max_specific_discharge_capacity(
    max_discharge_capacity_mah: float | None,
    active_mass_mg: float | None,
) -> float | None:
    mass = _positive_float(active_mass_mg)
    if max_discharge_capacity_mah is None or mass is None:
        return None
    try:
        max_mah = float(max_discharge_capacity_mah)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(max_mah):
        return None
    return round(max_mah * 1000 / mass, 6)


def cell_capacity_totals(cell: Cell) -> dict:
    source_files = _ordered_cell_source_files(cell)
    if any(sf.capacity_summary_status != "ready" for sf in source_files):
        return {
            "total_charge_capacity_mah": None,
            "total_discharge_capacity_mah": None,
            "max_discharge_capacity_mah": None,
        }
    totals = {
        "total_charge_capacity_mah": _finite_sum(
            sf.total_charge_capacity_mah for sf in source_files
        ),
        "total_discharge_capacity_mah": _finite_sum(
            sf.total_discharge_capacity_mah for sf in source_files
        ),
        "max_discharge_capacity_mah": _finite_max(
            sf.max_discharge_capacity_mah for sf in source_files
        ),
    }
    paired = _cp_pair_capacity_totals(
        [_source_file_cp_half_summary(source_file) for source_file in source_files]
    )
    for key in ("total_charge_capacity_mah", "total_discharge_capacity_mah"):
        if paired[key] is not None:
            totals[key] = round((totals[key] or 0.0) + paired[key], 6)
    if paired["max_discharge_capacity_mah"] is not None:
        totals["max_discharge_capacity_mah"] = _finite_max(
            [totals["max_discharge_capacity_mah"], paired["max_discharge_capacity_mah"]]
        )
    return totals


SCIENTIFIC_OVERRIDE_KEYS = {
    "active_mass_mg": "override.active_mass_mg",
    "nominal_capacity_mah": "override.nominal_capacity_mah",
    "electrode_area_cm2": "override.electrode_area_cm2",
}

SCIENTIFIC_SUMMARY_METADATA_KEYS = {
    *SCIENTIFIC_OVERRIDE_KEYS.values(),
    "active_material_mg",
    "active_mass_mg",
    "nominal_capacity_mah",
    "nominal_capacity",
    "electrode_area_cm2",
    "override.active_material_preset_id",
    "override.active_material_name",
    "override.active_material_specific_capacity_mah_g",
    "override.electrode_area_preset_id",
    "override.electrode_area_preset_name",
}


def _positive_float(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and math.isfinite(number) else None


def cell_scientific_metadata(
    cell: Cell,
    metadata: dict[str, str] | None = None,
) -> dict:
    if metadata is None:
        metadata = {entry.key: entry.value for entry in cell.metadata_entries}
    source_files = _ordered_cell_source_files(cell)
    source_mass = next(
        (value for file in source_files if (value := _positive_float(file.active_mass_mg)) is not None),
        None,
    )
    source_nominal = next(
        (value for file in source_files if (value := _positive_float(file.nominal_capacity_mah)) is not None),
        None,
    )
    return _scientific_metadata_values(metadata, source_mass, source_nominal)


def _scientific_metadata_values(
    metadata: dict[str, str],
    source_mass: float | None,
    source_nominal: float | None,
) -> dict:
    values = {
        "active_mass_mg": {
            "source_value": source_mass,
            "override_value": _positive_float(metadata.get("override.active_mass_mg")),
            "legacy_value": _positive_float(
                metadata.get("active_material_mg") or metadata.get("active_mass_mg")
            ),
        },
        "nominal_capacity_mah": {
            "source_value": source_nominal,
            "override_value": _positive_float(metadata.get("override.nominal_capacity_mah")),
            "legacy_value": _positive_float(
                metadata.get("nominal_capacity_mah") or metadata.get("nominal_capacity")
            ),
        },
        "electrode_area_cm2": {
            "source_value": None,
            "override_value": _positive_float(metadata.get("override.electrode_area_cm2")),
            "legacy_value": _positive_float(metadata.get("electrode_area_cm2")),
        },
    }
    for value in values.values():
        value["effective_value"] = (
            value["override_value"] or value["legacy_value"] or value["source_value"]
        )
    return values


def effective_active_mass_mg(db: Session, cell_ids: list[int]) -> dict[int, float | None]:
    """Active mass per cell, resolved exactly as the Cell Database resolves it.

    Public because the project explorer needs the same number: override beats the
    legacy metadata key, which beats the value read out of the source file. If the
    two views resolved mass differently they would report different specific
    capacities for the same cell.
    """
    if not cell_ids:
        return {}
    source = _cell_source_scientific_values(db, cell_ids)
    by_cell: dict[int, dict[str, str]] = {}
    for cell_id, key, value in (
        db.query(CellMetadata.cell_id, CellMetadata.key, CellMetadata.value)
        .filter(CellMetadata.cell_id.in_(cell_ids))
        .all()
    ):
        by_cell.setdefault(int(cell_id), {})[key] = value
    masses: dict[int, float | None] = {}
    for cell_id in cell_ids:
        source_mass, source_nominal = source.get(cell_id, (None, None))
        values = _scientific_metadata_values(
            by_cell.get(cell_id, {}), source_mass, source_nominal
        )
        masses[cell_id] = values["active_mass_mg"]["effective_value"]
    return masses


def _max_specific_from_summary(
    summary: dict,
    metadata: dict[str, str],
    source_mass: float | None,
    source_nominal: float | None,
) -> float | None:
    if summary.get("has_summary_pending") or summary.get("has_summary_error"):
        return None
    scientific = _scientific_metadata_values(metadata, source_mass, source_nominal)
    return max_specific_discharge_capacity(
        summary.get("max_discharge_capacity_mah"),
        scientific["active_mass_mg"]["effective_value"],
    )


def _empty_cell_file_summary() -> dict:
    return {
        "n_files": 0,
        "total_cycles": 0,
        "cycle_count_ready": False,
        "summary_ready": False,
        "total_charge_capacity_mah": None,
        "total_discharge_capacity_mah": None,
        "has_offline": False,
        "has_changed": False,
        "has_changing": False,
        "has_parsing": False,
        "has_summary_pending": False,
        "has_summary_error": False,
    }


def _require_valid_cell_test_rows(db: Session, cell_ids: list[int]) -> None:
    """Reject every selected Cell that does not have exactly one Test row."""
    invalid = (
        db.query(Cell.id, func.count(Test.id))
        .outerjoin(Test, Test.cell_id == Cell.id)
        .filter(Cell.id.in_(cell_ids))
        .group_by(Cell.id)
        .having(func.count(Test.id) != 1)
        .all()
    )
    if invalid:
        cell_id, count = invalid[0]
        cell = db.get(Cell, int(cell_id)) or Cell(id=int(cell_id), name="Unknown")
        raise analysis_svc.CellSourceChainInvariantError(cell, int(count))


class _CpHalfSummaryUnavailable(Exception):
    """A transient cache miss that should be retried on the next request."""


@lru_cache(maxsize=2048)
def _memoized_cp_half_cycle_summary(file_hash: str, parser_version: str) -> dict:
    summary = cache.load_biologic_cp_half_cycle_summary(file_hash, parser_version)
    if summary is None:
        raise _CpHalfSummaryUnavailable
    return summary


def _cached_cp_half_cycle_summary(file_hash: str, parser_version: str) -> dict | None:
    try:
        return _memoized_cp_half_cycle_summary(file_hash, parser_version)
    except _CpHalfSummaryUnavailable:
        return None


def _source_file_cp_half_summary(source_file: SourceFile) -> dict | None:
    header = source_file.header_meta or {}
    if not isinstance(header, dict):
        return None
    settings = header.get("settings")
    protocol = header.get("protocol")
    technique = settings.get("technique") if isinstance(settings, dict) else None
    technique = technique or header.get("technique") or header.get("technique_family")
    if not technique and isinstance(protocol, dict):
        technique = protocol.get("technique") or protocol.get("name")
    if (
        str(source_file.ext or "").casefold().lstrip(".") != "mpr"
        or str(technique or "").strip().casefold() != "cp"
        or not source_file.hash
        or not source_file.parser_version
    ):
        return None
    raw_path = cache.raw_path(source_file.hash, source_file.parser_version)
    if not raw_path.is_file():
        return None
    return _cached_cp_half_cycle_summary(source_file.hash, source_file.parser_version)


def _cp_pair_capacity_totals(summaries: list[dict | None]) -> dict[str, float | int | None]:
    count = 0
    charge = 0.0
    discharge = 0.0
    charge_found = False
    discharge_found = False
    max_discharge: float | None = None
    index = 0
    while index + 1 < len(summaries):
        left, right = summaries[index], summaries[index + 1]
        if (
            left is not None
            and right is not None
            and left.get("direction") != right.get("direction")
        ):
            count += 1
            pair = (left, right)
            for source in pair:
                charge_value = source.get("charge_capacity_mah")
                discharge_value = source.get("discharge_capacity_mah")
                if charge_value is not None:
                    charge += float(charge_value)
                    charge_found = True
                if discharge_value is not None:
                    discharge += float(discharge_value)
                    discharge_found = True
                    max_discharge = (
                        float(discharge_value)
                        if max_discharge is None
                        else max(max_discharge, float(discharge_value))
                    )
            index += 2
        else:
            index += 1
    return {
        "count": count,
        "total_charge_capacity_mah": round(charge, 6) if charge_found else None,
        "total_discharge_capacity_mah": round(discharge, 6) if discharge_found else None,
        "max_discharge_capacity_mah": round(max_discharge, 6) if max_discharge is not None else None,
    }


def _count_non_overlapping_cp_pairs(summaries: list[dict | None]) -> int:
    return int(_cp_pair_capacity_totals(summaries)["count"] or 0)


def _cell_list_source_summaries(
    db: Session, cell_ids: list[int]
) -> tuple[dict[int, dict], dict[int, tuple[float | None, float | None]]]:
    """Library-row file summaries and source scientific values in one query.

    Spec 128 P4: one row per source, read through the covering index
    ``ix_source_files_cell_list`` so the large ``header_meta`` JSON is never
    walked. The rollup matches the former SQL aggregate exactly; the scientific
    values match ``_cell_source_scientific_values``.
    """
    if not cell_ids:
        return {}, {}
    _require_valid_cell_test_rows(db, cell_ids)
    rows = (
        db.query(
            Test.cell_id.label("cell_id"),
            SourceFile.id.label("source_id"),
            SourceFile.parse_status,
            SourceFile.cycle_count,
            SourceFile.capacity_summary_status,
            SourceFile.location_status,
            SourceFile.total_charge_capacity_mah,
            SourceFile.total_discharge_capacity_mah,
            SourceFile.max_discharge_capacity_mah,
            SourceFile.active_mass_mg,
            SourceFile.nominal_capacity_mah,
        )
        .outerjoin(TestFile, TestFile.test_id == Test.id)
        .outerjoin(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .order_by(Test.id, TestFile.position)
        .all()
    )
    grouped: dict[int, list] = {}
    for row in rows:
        grouped.setdefault(int(row.cell_id), []).append(row)
    summaries: dict[int, dict] = {}
    values: dict[int, tuple[float | None, float | None]] = {}
    for cell_id, cell_rows in grouped.items():
        sources = [row for row in cell_rows if row.source_id is not None]
        n_files = len(sources)
        not_ready = sum(1 for row in sources if (row.capacity_summary_status or "") != "ready")
        cycle_count_not_ready = sum(
            1 for row in sources
            if (row.parse_status or "") != "parsed" or row.cycle_count is None
        )
        all_ready = n_files > 0 and not_ready == 0

        def total(column: str) -> float | None:
            present = [getattr(row, column) for row in sources if getattr(row, column) is not None]
            return sum(present) if present else None

        maxima = [row.max_discharge_capacity_mah for row in sources if row.max_discharge_capacity_mah is not None]
        total_charge = total("total_charge_capacity_mah")
        total_discharge = total("total_discharge_capacity_mah")
        max_discharge = max(maxima) if maxima else None
        statuses = {row.location_status for row in sources}
        summaries[cell_id] = {
            "n_files": n_files,
            "total_cycles": int(sum(
                row.cycle_count or 0
                for row in sources
                if row.parse_status == "parsed" and row.cycle_count is not None
            )),
            "cycle_count_ready": n_files > 0 and cycle_count_not_ready == 0,
            "summary_ready": all_ready,
            "total_charge_capacity_mah": (
                round(float(total_charge), 6) if all_ready and total_charge is not None else None
            ),
            "total_discharge_capacity_mah": (
                round(float(total_discharge), 6) if all_ready and total_discharge is not None else None
            ),
            "max_discharge_capacity_mah": (
                round(float(max_discharge), 6) if all_ready and max_discharge is not None else None
            ),
            "has_offline": "offline" in statuses,
            "has_changed": "changed" in statuses,
            "has_changing": "changing" in statuses,
            "has_parsing": any(row.parse_status == "parsing" for row in sources),
            "has_summary_pending": any(
                row.parse_status == "parsed" and row.capacity_summary_status == "pending" for row in sources
            ),
            "has_summary_error": any(
                row.parse_status == "parsed" and row.capacity_summary_status == "error" for row in sources
            ),
        }
        if sources:
            mass = nominal = None
            for row in sources:
                if mass is None:
                    mass = _positive_float(row.active_mass_mg)
                if nominal is None:
                    nominal = _positive_float(row.nominal_capacity_mah)
            values[cell_id] = (mass, nominal)
    _add_cross_source_cp_cycles(db, summaries, cell_ids)
    return summaries, values


def _add_cross_source_cp_cycles(
    db: Session, summaries: dict[int, dict], cell_ids: list[int]
) -> None:
    """Add proven split-CP cycle pairs to ready Cell-level cycle counts.

    Per-source cycle counts correctly remain zero for an unmatched CP half.
    For ready Cells containing at least two CP MPR sources, consult compact
    raw-cache index summaries so opposite-polarity adjacent halves are
    reflected in the Cell total. Large raw frames are never loaded here.
    """
    ready_ids = [
        cell_id for cell_id, summary in summaries.items() if summary["cycle_count_ready"]
    ]
    if not ready_ids:
        return
    technique = func.coalesce(
        func.json_extract(SourceFile.header_meta, "$.settings.technique"),
        func.json_extract(SourceFile.header_meta, "$.technique"),
        func.json_extract(SourceFile.header_meta, "$.technique_family"),
        func.json_extract(SourceFile.header_meta, "$.protocol.technique"),
        func.json_extract(SourceFile.header_meta, "$.protocol.name"),
    )
    candidate_rows = (
        db.query(Test.cell_id)
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(
            Test.cell_id.in_(ready_ids),
            func.lower(SourceFile.ext).in_(("mpr", ".mpr")),
            func.lower(technique).in_(("cp", "gcpl")),
        )
        .group_by(Test.cell_id)
        .having(
            func.count(SourceFile.id) >= 2,
            func.sum(case((SourceFile.cycle_count == 0, 1), else_=0)) > 0,
        )
        .all()
    )
    candidate_ids = [int(row.cell_id) for row in candidate_rows]
    if not candidate_ids:
        return
    rows = (
        db.query(
            Test.cell_id.label("cell_id"),
            TestFile.position.label("position"),
            SourceFile.hash.label("file_hash"),
            SourceFile.parser_version.label("parser_version"),
            SourceFile.ext.label("extension"),
            SourceFile.cycle_count.label("cycle_count"),
            technique.label("technique"),
        )
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(candidate_ids))
        .order_by(Test.cell_id, TestFile.position)
        .all()
    )
    by_cell: dict[int, list] = {}
    for row in rows:
        by_cell.setdefault(int(row.cell_id), []).append(row)

    for cell_id, source_rows in by_cell.items():
        source_summaries: list[dict | None] = []
        execution_summaries: list[dict | None] = []
        for row in source_rows:
            extension = str(row.extension or "").casefold().lstrip(".")
            raw_technique = row.technique
            if isinstance(raw_technique, str) and raw_technique.startswith(("{", "[")):
                try:
                    decoded = json.loads(raw_technique)
                except (TypeError, ValueError):
                    decoded = None
                if isinstance(decoded, dict):
                    raw_technique = (
                        decoded.get("technique")
                        or decoded.get("technique_family")
                        or decoded.get("name")
                        or decoded.get("type")
                    )
            is_cp = extension == "mpr" and str(raw_technique or "").strip().casefold() == "cp"
            is_gcpl = extension == "mpr" and str(raw_technique or "").strip().casefold() == "gcpl"
            execution_summaries.append(
                cache.load_biologic_gcpl_execution_summary(str(row.file_hash), str(row.parser_version))
                if is_gcpl and row.file_hash and row.parser_version else None
            )
            if is_cp and row.file_hash and row.parser_version:
                raw_path = cache.raw_path(str(row.file_hash), str(row.parser_version))
                if raw_path.is_file():
                    source_summaries.append(
                        _cached_cp_half_cycle_summary(
                            str(row.file_hash), str(row.parser_version)
                        )
                    )
                else:
                    source_summaries.append(None)
            else:
                source_summaries.append(None)
        if not any(value is not None for value in source_summaries + execution_summaries):
            continue
        paired = _cp_pair_capacity_totals(source_summaries)
        from ..services import biologic_gcpl_executions

        executions = biologic_gcpl_executions.paired_capacity_totals(execution_summaries)
        paired["count"] = int(paired["count"] or 0) + int(executions["count"] or 0)
        for key in ("total_charge_capacity_mah", "total_discharge_capacity_mah"):
            values = [value for value in (paired[key], executions[key]) if value is not None]
            paired[key] = sum(values) if values else None
        maxima = [value for value in (paired["max_discharge_capacity_mah"], executions["max_discharge_capacity_mah"]) if value is not None]
        paired["max_discharge_capacity_mah"] = max(maxima) if maxima else None
        summaries[cell_id]["total_cycles"] += int(paired["count"] or 0)
        if not summaries[cell_id]["summary_ready"]:
            continue
        for key in ("total_charge_capacity_mah", "total_discharge_capacity_mah"):
            value = paired[key]
            if value is not None:
                summaries[cell_id][key] = round(
                    float(summaries[cell_id][key] or 0.0) + float(value), 6
                )
        paired_max = paired["max_discharge_capacity_mah"]
        if paired_max is not None:
            current_max = summaries[cell_id]["max_discharge_capacity_mah"]
            summaries[cell_id]["max_discharge_capacity_mah"] = round(
                max(float(current_max or 0.0), float(paired_max)), 6
            )


_CELL_PICKER_STAT_TIMEOUT_SECONDS = 0.75
_cell_picker_stat_executor = thread_pool_executor(
    max_workers=8,
    thread_name_prefix="cell-picker-source-stat",
)


def _cell_picker_source_mtime_ns(path: str) -> int | None:
    try:
        return Path(path).stat().st_mtime_ns
    except (OSError, ValueError):
        return None


# Spec 128.1: a network tail path is never statted while the picker waits.
# The response uses the last value a background stat found, and each request
# refreshes entries older than this. The refreshes run on their own pool so
# they never delay a local tail's stat.
_NETWORK_TAIL_MTIME_FRESH_SECONDS = 30.0
_NETWORK_TAIL_MTIME_MAX_ENTRIES = 20_000
_network_tail_mtime_lock = threading.Lock()
_network_tail_mtimes: OrderedDict[str, tuple[int | None, float]] = OrderedDict()
_network_tail_refreshing: set[str] = set()
_network_tail_stat_executor = thread_pool_executor(
    max_workers=8,
    thread_name_prefix="cell-picker-network-stat",
)


def _refresh_network_tail_mtime(path: str) -> None:
    modified_ns = None
    try:
        modified_ns = _cell_picker_source_mtime_ns(path)
    finally:
        with _network_tail_mtime_lock:
            _network_tail_mtimes[path] = (modified_ns, monotonic())
            _network_tail_mtimes.move_to_end(path)
            while len(_network_tail_mtimes) > _NETWORK_TAIL_MTIME_MAX_ENTRIES:
                _network_tail_mtimes.popitem(last=False)
            _network_tail_refreshing.discard(path)


def _network_tail_mtimes_now(paths) -> dict[str, int]:
    """Known mtimes of network tail paths, without waiting; queue stale ones for a refresh."""
    now = monotonic()
    known: dict[str, int] = {}
    stale: list[str] = []
    with _network_tail_mtime_lock:
        for path in paths:
            entry = _network_tail_mtimes.get(path)
            if entry is not None and entry[0] is not None:
                known[path] = entry[0]
            if (entry is None or now - entry[1] > _NETWORK_TAIL_MTIME_FRESH_SECONDS) and path not in _network_tail_refreshing:
                _network_tail_refreshing.add(path)
                stale.append(path)
    for path in stale:
        try:
            _network_tail_stat_executor.submit(_refresh_network_tail_mtime, path)
        except RuntimeError:  # interpreter shutdown
            with _network_tail_mtime_lock:
                _network_tail_refreshing.discard(path)
    return known


def _reset_network_tail_mtimes() -> None:
    """Forget every remembered network tail mtime (tests)."""
    with _network_tail_mtime_lock:
        _network_tail_mtimes.clear()
        _network_tail_refreshing.clear()


def _cell_picker_source_summaries(db: Session, cell_ids: list[int]) -> dict[int, dict]:
    """Return compact source facets and the ordered tail file modification time.

    This is a single scalar-column query: it deliberately does not materialize
    each SourceFile or its potentially large complete header document. The
    technique expression is spelled exactly as migration 0009 indexes it, so
    SQLite reads it from that covering index and never reads ``header_meta``
    (Spec 128.1).
    """
    if not cell_ids:
        return {}
    technique = literal_column(
        database_maintenance.picker_technique_sql(f"{SourceFile.__tablename__}.header_meta")
    )
    rows = (
        db.query(
            Test.cell_id.label("cell_id"),
            TestFile.position.label("position"),
            SourceFile.ext.label("extension"),
            SourceFile.parser_version.label("parser_version"),
            SourceFile.path.label("path"),
            SourceFile.observed_mtime_ns.label("modified_ns"),
            technique.label("technique"),
        )
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .order_by(Test.cell_id, TestFile.position)
        .all()
    )
    summaries: dict[int, dict] = {
        cell_id: {
            "last_modified_at": None,
            "source_facets": [],
            "_tail_path": None,
            "_modified_ns": None,
        }
        for cell_id in cell_ids
    }
    for row in rows:
        cell_id = int(row.cell_id)
        extension = str(row.extension or "").casefold().lstrip(".")
        system = (
            "biologic" if extension == "mpr"
            else "maccor" if (extension_key("." + extension) in {MACCOR_CHANNEL_FORMAT, ".txt", ".csv"}
                             or str(row.parser_version or "").startswith("mx:"))
            else "neware" if extension in {"nda", "ndax", "xlsx"}
            else "other"
        )
        raw_technique = row.technique
        if not isinstance(raw_technique, (str, int, float)):
            raw_technique = None
        technique_label = str(raw_technique).strip()[:64] if raw_technique is not None else ""
        if technique_label.startswith(("{", "[")):
            try:
                decoded = json.loads(technique_label)
            except (TypeError, ValueError):
                decoded = None
            if isinstance(decoded, dict):
                technique_label = str(
                    decoded.get("technique")
                    or decoded.get("technique_family")
                    or decoded.get("name")
                    or decoded.get("type")
                    or ""
                ).strip()[:64]
            else:
                technique_label = ""
        summary = summaries[cell_id]
        summary["source_facets"].append(
            {
                "system": system,
                "format": f".{extension}" if extension else None,
                "technique": technique_label or None,
            }
        )
        # Rows are in TestFile.position order, so the final row is the tracked
        # source tail for this Cell. Stat that path for its current filesystem
        # mtime; retain the stored observation as a fallback when it is offline.
        summary["_tail_path"] = row.path
        summary["_modified_ns"] = row.modified_ns

    tail_paths = {
        str(summary["_tail_path"])
        for summary in summaries.values()
        if summary["_tail_path"]
    }
    network_tails = {path for path in tail_paths if network_paths.is_network_path(path)}
    tail_paths -= network_tails
    stat_futures = {
        _cell_picker_stat_executor.submit(_cell_picker_source_mtime_ns, path): path
        for path in sorted(
            tail_paths,
            key=lambda path: (path.startswith(("\\\\", "//")), path.casefold()),
        )
    }
    actual_mtimes: dict[str, int] = {}
    if stat_futures:
        completed, pending = wait(
            stat_futures,
            timeout=_CELL_PICKER_STAT_TIMEOUT_SECONDS,
        )
        for future in completed:
            modified_ns = future.result()
            if modified_ns is not None:
                actual_mtimes[stat_futures[future]] = modified_ns
        # Do not let an unavailable/network path hold this picker response.
        # Running stats may finish in the bounded shared pool; queued work is
        # cancelled, and each unfinished source keeps its last observed mtime.
        for future in pending:
            future.cancel()

    network_mtimes = _network_tail_mtimes_now(sorted(network_tails))

    for summary in summaries.values():
        tail_path = summary.pop("_tail_path")
        modified_ns = summary.pop("_modified_ns")
        if tail_path and str(tail_path) in network_mtimes:
            # A remembered stat may predate a newer observation stored since.
            remembered = network_mtimes[str(tail_path)]
            modified_ns = remembered if modified_ns is None else max(int(modified_ns), remembered)
        elif tail_path:
            modified_ns = actual_mtimes.get(str(tail_path), modified_ns)
        if modified_ns is not None:
            try:
                summary["last_modified_at"] = datetime.fromtimestamp(
                    int(modified_ns) / 1_000_000_000,
                    tz=timezone.utc,
                ).isoformat()
            except (OverflowError, OSError, ValueError):
                summary["last_modified_at"] = None
        else:
            summary["last_modified_at"] = None
    return summaries


# Spec 133 Part A: optional Cell picker columns, requested by set and only when
# shown. Each set is one batched query for every listed Cell, never one per row.
# Active mass, nominal capacity, source count, file type and notes need no set:
# the picker list already carries them.
CELL_PICKER_COLUMN_SETS = ("source_details", "membership", "analysis_use")


def _parse_picker_column_sets(value: str | None) -> set[str]:
    if not value:
        return set()
    requested = {part.strip() for part in value.split(",") if part.strip()}
    unknown = requested - set(CELL_PICKER_COLUMN_SETS)
    if unknown:
        raise HTTPException(422, f"Unknown picker column set: {', '.join(sorted(unknown))}")
    return requested


def _clean_text(value: object, limit: int = 255) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _cell_picker_source_details(db: Session, cell_ids: list[int]) -> dict[int, dict]:
    """Instrument, channel and barcode of the tail source; test start of the first.

    Reads four short text columns of ``source_files`` in one query. They are
    stored before ``header_meta`` in the row, so SQLite reads them without
    walking the header's overflow pages.
    """
    details: dict[int, dict] = {
        cell_id: {"instrument": None, "channel": None, "barcode": None, "test_start": None}
        for cell_id in cell_ids
    }
    if not cell_ids:
        return details
    rows = (
        db.query(
            Test.cell_id.label("cell_id"),
            SourceFile.device_info,
            SourceFile.channel,
            SourceFile.barcode,
            SourceFile.start_time,
        )
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .order_by(Test.cell_id, TestFile.position)
        .all()
    )
    first_seen: set[int] = set()
    for row in rows:
        cell_id = int(row.cell_id)
        entry = details[cell_id]
        if cell_id not in first_seen:
            first_seen.add(cell_id)
            entry["test_start"] = _clean_text(row.start_time, 50)
        # Rows are in source order, so the last row is the tracked tail.
        entry["instrument"] = _clean_text(row.device_info)
        entry["channel"] = _clean_text(row.channel, 50)
        entry["barcode"] = _clean_text(row.barcode)
    return details


def _cell_picker_membership(db: Session, cell_ids: list[int]) -> dict[int, dict]:
    """Library folder and replicate group names holding each Cell (two queries)."""
    membership: dict[int, dict] = {
        cell_id: {"folder_names": [], "replicate_group_names": []} for cell_id in cell_ids
    }
    if not cell_ids:
        return membership
    for cell_id, name in (
        db.query(FolderCell.cell_id, Folder.name)
        .join(Folder, Folder.id == FolderCell.folder_id)
        .filter(FolderCell.cell_id.in_(cell_ids))
        .all()
    ):
        membership[int(cell_id)]["folder_names"].append(str(name))
    for cell_id, name in (
        db.query(ReplicateGroupCell.cell_id, ReplicateGroup.name)
        .join(ReplicateGroup, ReplicateGroup.id == ReplicateGroupCell.group_id)
        .filter(ReplicateGroupCell.cell_id.in_(cell_ids))
        .all()
    ):
        membership[int(cell_id)]["replicate_group_names"].append(str(name))
    for entry in membership.values():
        entry["folder_names"] = sorted(set(entry["folder_names"]), key=str.casefold)
        entry["replicate_group_names"] = sorted(set(entry["replicate_group_names"]), key=str.casefold)
    return membership


def _cell_picker_analysis_use(db: Session, cell_ids: list[int]) -> dict[int, int]:
    """How many analyses use each Cell, directly or through a replicate group.

    One query reads only ``selection.entries`` of every analysis (SQLite
    extracts it, so the rest of each spec is not sent to Python); one more
    resolves the replicate groups those entries name.
    """
    counts = {cell_id: 0 for cell_id in cell_ids}
    if not cell_ids:
        return counts
    wanted = set(cell_ids)
    direct: dict[int, set[int]] = {}
    via_groups: dict[int, set[int]] = {}
    for analysis_id, raw_entries in db.query(
        Analysis.id, func.json_extract(Analysis.spec, "$.selection.entries")
    ).all():
        try:
            entries = json.loads(raw_entries) if isinstance(raw_entries, str) else raw_entries
        except ValueError:
            continue
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                ref_id = int(entry.get("ref_id"))
            except (TypeError, ValueError):
                continue
            if entry.get("kind") == "cell":
                direct.setdefault(int(analysis_id), set()).add(ref_id)
            elif entry.get("kind") == "replicate_group":
                via_groups.setdefault(ref_id, set()).add(int(analysis_id))
    users: dict[int, set[int]] = {}
    for analysis_id, referenced in direct.items():
        for cell_id in referenced & wanted:
            users.setdefault(cell_id, set()).add(analysis_id)
    if via_groups:
        for group_id, cell_id in (
            db.query(ReplicateGroupCell.group_id, ReplicateGroupCell.cell_id)
            .filter(ReplicateGroupCell.group_id.in_(list(via_groups)))
            .all()
        ):
            if int(cell_id) in wanted:
                users.setdefault(int(cell_id), set()).update(via_groups[int(group_id)])
    for cell_id, analyses in users.items():
        counts[cell_id] = len(analyses)
    return counts


def _cell_picker_optional_columns(db: Session, cell_ids: list[int], sets: set[str]) -> dict[int, dict]:
    columns: dict[int, dict] = {cell_id: {} for cell_id in cell_ids}
    if "source_details" in sets:
        for cell_id, values in _cell_picker_source_details(db, cell_ids).items():
            columns[cell_id].update(values)
    if "membership" in sets:
        for cell_id, values in _cell_picker_membership(db, cell_ids).items():
            columns[cell_id].update(values)
    if "analysis_use" in sets:
        for cell_id, count in _cell_picker_analysis_use(db, cell_ids).items():
            columns[cell_id]["analysis_count"] = count
    return columns


def _cell_source_scientific_values(
    db: Session, cell_ids: list[int]
) -> dict[int, tuple[float | None, float | None]]:
    if not cell_ids:
        return {}
    _require_valid_cell_test_rows(db, cell_ids)
    rows = (
        db.query(
            Test.cell_id,
            SourceFile.active_mass_mg,
            SourceFile.nominal_capacity_mah,
        )
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .filter(Test.cell_id.in_(cell_ids))
        .order_by(Test.id, TestFile.position)
        .all()
    )
    values: dict[int, list[float | None]] = {}
    for cell_id, mass, nominal in rows:
        current = values.setdefault(int(cell_id), [None, None])
        if current[0] is None:
            current[0] = _positive_float(mass)
        if current[1] is None:
            current[1] = _positive_float(nominal)
    return {cell_id: (value[0], value[1]) for cell_id, value in values.items()}


def cell_scientific_presets(
    cell: Cell,
    metadata: dict[str, str] | None = None,
) -> dict:
    if metadata is None:
        metadata = {entry.key: entry.value for entry in cell.metadata_entries}
    return {
        "active_material": {
            "preset_id": metadata.get("override.active_material_preset_id"),
            "name": metadata.get("override.active_material_name"),
            "specific_capacity_mah_g": _positive_float(
                metadata.get("override.active_material_specific_capacity_mah_g")
            ),
        },
        "electrode_area_preset_id": metadata.get("override.electrode_area_preset_id"),
        "electrode_area_preset_name": metadata.get("override.electrode_area_preset_name"),
    }


def cell_dict(
    db: Session,
    cell: Cell,
    tag_names: list[str] | None = None,
    *,
    include_metadata: bool = True,
    metadata_values: dict[str, str] | None = None,
) -> dict:
    if tag_names is None:
        tags = (
            db.query(Tag.name)
            .join(CellTag, CellTag.tag_id == Tag.id)
            .filter(CellTag.cell_id == cell.id)
            .all()
        )
        tag_names = [row[0] for row in tags]
    meta = (
        metadata_values
        if metadata_values is not None
        else {m.key: m.value for m in cell.metadata_entries}
    )
    source_files = _ordered_cell_source_files(cell)
    n_files = len(source_files)
    cycles = 0
    cycle_count_ready = n_files > 0 and all(
        source_file.parse_status == "parsed" and source_file.cycle_count is not None
        for source_file in source_files
    )
    statuses = set()
    for source_file in source_files:
        if source_file.parse_status == "parsed" and source_file.cycle_count is not None:
            cycles += source_file.cycle_count or 0
        statuses.add(source_file.location_status)
        statuses.add(source_file.parse_status)
    cycles += _count_non_overlapping_cp_pairs(
        [_source_file_cp_half_summary(source_file) for source_file in source_files]
    )
    totals = cell_capacity_totals(cell)
    cell.total_charge_capacity_mah = totals["total_charge_capacity_mah"]
    cell.total_discharge_capacity_mah = totals["total_discharge_capacity_mah"]
    scientific_metadata = cell_scientific_metadata(cell, meta)
    has_summary_pending = any(
        source_file.parse_status == "parsed"
        and source_file.capacity_summary_status == "pending"
        for source_file in source_files
    )
    has_summary_error = any(
        source_file.parse_status == "parsed"
        and source_file.capacity_summary_status == "error"
        for source_file in source_files
    )
    result = {
        "id": cell.id,
        "name": cell.name,
        "description": cell.description,
        "archived": cell.archived,
        "cycling_status": cell.cycling_status,
        "tags": sorted(tag_names),
        "scientific_metadata": scientific_metadata,
        "scientific_presets": cell_scientific_presets(cell, meta),
        "n_files": n_files,
        "total_cycles": cycles,
        "cycle_count_ready": cycle_count_ready,
        "summary_ready": n_files > 0
        and all(
            source_file.capacity_summary_status == "ready"
            for source_file in source_files
        ),
        "total_charge_capacity_mah": totals["total_charge_capacity_mah"],
        "total_discharge_capacity_mah": totals["total_discharge_capacity_mah"],
        "max_specific_discharge_capacity_mah_g": (
            None
            if has_summary_pending or has_summary_error
            else max_specific_discharge_capacity(
                totals["max_discharge_capacity_mah"],
                scientific_metadata["active_mass_mg"]["effective_value"],
            )
        ),
        "has_offline": "offline" in statuses,
        "has_changed": "changed" in statuses,
        "has_changing": "changing" in statuses,
        "has_parsing": "parsing" in statuses,
        "has_metadata_only": any(
            parsing.source_record_metadata_only(source_file)
            for source_file in source_files
        ),
        "has_summary_pending": has_summary_pending,
        "has_summary_error": has_summary_error,
        "created_at": cell.created_at.isoformat(),
        "last_data_update_at": cell.last_data_update_at.isoformat() if cell.last_data_update_at else None,
    }
    if include_metadata:
        result["metadata"] = meta
    return result


@router.get("/cells")
def list_cells(
    search: str | None = None,
    tag: str | None = None,
    folder_id: int | None = None,
    project_id: int | None = None,
    include_archived: bool = False,
    include_picker_metadata: bool = False,
    picker_columns: str | None = None,
    db: Session = Depends(get_db),
):
    column_sets = _parse_picker_column_sets(picker_columns)
    q = db.query(Cell)
    if not include_archived:
        q = q.filter(Cell.archived == False)  # noqa: E712
    if search:
        q = q.filter(Cell.name.ilike(f"%{search}%"))
    if tag:
        sub = db.query(CellTag.cell_id).join(Tag, Tag.id == CellTag.tag_id).filter(Tag.name == tag).scalar_subquery()
        q = q.filter(Cell.id.in_(sub))
    if folder_id is not None:
        sub = db.query(FolderCell.cell_id).filter(FolderCell.folder_id == folder_id).scalar_subquery()
        q = q.filter(Cell.id.in_(sub))
    if project_id is not None:
        sub = db.query(ProjectCell.cell_id).filter(ProjectCell.project_id == project_id).scalar_subquery()
        q = q.filter(Cell.id.in_(sub))
    cells = q.order_by(Cell.name).all()
    cell_ids = [cell.id for cell in cells]
    tags_by_cell: dict[int, list[str]] = {cell.id: [] for cell in cells}
    metadata_by_cell: dict[int, dict[str, str]] = {cell.id: {} for cell in cells}
    file_summaries, source_values = _cell_list_source_summaries(db, cell_ids)
    picker_source_summaries = (
        _cell_picker_source_summaries(db, cell_ids) if include_picker_metadata else {}
    )
    optional_columns = (
        _cell_picker_optional_columns(db, cell_ids, column_sets) if column_sets else {}
    )
    if cells:
        tag_rows = (
            db.query(CellTag.cell_id, Tag.name)
            .join(Tag, CellTag.tag_id == Tag.id)
            .filter(CellTag.cell_id.in_(tags_by_cell))
            .all()
        )
        for cell_id, tag_name in tag_rows:
            tags_by_cell[cell_id].append(tag_name)
        metadata_rows = (
            db.query(CellMetadata.cell_id, CellMetadata.key, CellMetadata.value)
            .filter(
                CellMetadata.cell_id.in_(metadata_by_cell),
                CellMetadata.key.in_(SCIENTIFIC_SUMMARY_METADATA_KEYS),
            )
            .all()
        )
        for cell_id, key, value in metadata_rows:
            metadata_by_cell[cell_id][key] = value
    result = []
    for cell in cells:
        metadata = metadata_by_cell[cell.id]
        source_mass, source_nominal = source_values.get(cell.id, (None, None))
        summary = file_summaries.get(cell.id, _empty_cell_file_summary())
        picker_sources = picker_source_summaries.get(cell.id)
        max_specific = _max_specific_from_summary(
            summary, metadata, source_mass, source_nominal
        )
        public_summary = {
            key: value
            for key, value in summary.items()
            if key != "max_discharge_capacity_mah"
        }
        result.append(
            {
                "id": cell.id,
                "name": cell.name,
                "description": cell.description,
                "archived": cell.archived,
                "cycling_status": cell.cycling_status,
                "tags": sorted(tags_by_cell[cell.id]),
                "scientific_metadata": _scientific_metadata_values(
                    metadata, source_mass, source_nominal
                ),
                "scientific_presets": cell_scientific_presets(cell, metadata),
                **public_summary,
                "max_specific_discharge_capacity_mah_g": max_specific,
                "created_at": cell.created_at.isoformat(),
                "last_data_update_at": cell.last_data_update_at.isoformat() if cell.last_data_update_at else None,
                **(
                    {
                        "last_modified_at": picker_sources["last_modified_at"],
                        "source_facets": picker_sources["source_facets"],
                    }
                    if picker_sources is not None
                    else {}
                ),
                **optional_columns.get(cell.id, {}),
            }
        )
    return result


class CellCreate(BaseModel):
    name: str
    description: str | None = None


@router.post("/cells")
def create_cell(req: CellCreate, db: Session = Depends(get_db)):
    if db.query(Cell).filter(Cell.name == req.name.strip()).first():
        raise HTTPException(409, "A cell with that name already exists")
    cell = Cell(name=req.name.strip(), description=req.description)
    db.add(cell)
    db.flush()
    db.add(Test(cell_id=cell.id, name="Imported file"))
    db.commit()
    return cell_dict(db, cell)


@router.get("/cells/{cell_id}")
def get_cell(cell_id: int, db: Session = Depends(get_db)):
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    d = cell_dict(db, cell)
    links = _ordered_cell_file_links(cell)
    d["sources"] = []
    for position, link in enumerate(links, start=1):
        source = file_dict(link.file)
        source.pop("test_id", None)
        source.pop("test_name", None)
        if link.file.ext == "mpr":
            source["recorded_masses"] = parsing.recorded_biologic_masses(link.file.header_meta)
        elif (fields := maccor_metadata.stored_fields(link.file)) is not None:
            values = maccor_metadata.normalization(fields)
            source["maccor_scap"] = values["maccor_scap"]
            source["maccor_mass_from_scap"] = values["maccor_mass_from_scap"]
        source["position"] = position
        source["tracked_tail"] = position == len(links)
        d["sources"].append(source)
    return d


@router.get("/cells/{cell_id}/sources/{source_file_id}/header")
def get_cell_source_header(cell_id: int, source_file_id: int, db: Session = Depends(get_db)):
    """The complete parsed header of one source, fetched on demand.

    Deliberately not folded into `GET /cells/{cell_id}`: a header is ~57 KB, so
    a continued Cell would pay several hundred kilobytes on every detail open
    for a panel the user usually leaves collapsed.
    """
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    link = next(
        (link for link in _ordered_cell_file_links(cell) if link.file_id == source_file_id),
        None,
    )
    if link is None:
        raise HTTPException(404, "No such source for this cell")
    # Sources registered before header capture, and headers that failed to
    # parse, are an empty document rather than an error: the panel says "no
    # stored header" instead of showing a failure the user cannot act on.
    return {
        "source_file_id": link.file_id,
        "filename": link.file.filename,
        "header": link.file.header_meta or {},
    }


def _observed_steps_for_source(source_file: SourceFile) -> list[dict]:
    parser_version = source_file.parser_version or (
        parsing.current_parser_identity_for_source(source_file) or parsing.PARSER_VERSION
    )
    raw = cache.load_raw_columns(
        source_file.hash,
        parser_version,
        ["cycle", "step", "step_index"],
    )
    if raw is None:
        raw = cache.load_raw_columns(
            source_file.hash,
            parser_version,
            ["cycle", "step_index"],
        )
    return protocol.observed_step_coverage(raw)


@router.get("/cells/{cell_id}/protocol")
def get_cell_protocol(
    cell_id: int,
    db: Session = Depends(get_db),
    include_observed: bool = False,
):
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    effective_nominal_capacity = cell_scientific_metadata(cell)["nominal_capacity_mah"][
        "effective_value"
    ]
    result = {
        "cell_id": cell.id,
        "cell_name": cell.name,
        "tests": [
            {
                "id": test.id,
                "name": test.name,
                "files": [
                    {
                        "id": link.file.id,
                        "filename": link.file.filename,
                        "path": link.file.path,
                        "hash": link.file.hash,
                        "observed_steps": (
                            _observed_steps_for_source(link.file) if include_observed else []
                        ),
                        "protocol": protocol.reconstruct_protocol(
                            link.file.header_meta,
                            effective_nominal_capacity,
                        ),
                    }
                    for link in sorted(test.file_links, key=lambda item: item.position)
                ],
            }
            for test in sorted(cell.tests, key=lambda item: item.id)
        ],
    }
    return result


class CellUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    archived: bool | None = None
    active_mass_mg_override: float | None = None
    nominal_capacity_mah_override: float | None = None
    electrode_area_cm2_override: float | None = None
    active_material_preset_id: str | None = None
    active_material_name: str | None = None
    active_material_specific_capacity_mah_g: float | None = None
    electrode_area_preset_id: str | None = None
    electrode_area_preset_name: str | None = None


def _set_cell_metadata_value(
    db: Session,
    cell_id: int,
    key: str,
    value: float | None,
) -> bool:
    row = (
        db.query(CellMetadata)
        .filter(CellMetadata.cell_id == cell_id, CellMetadata.key == key)
        .first()
    )
    if value is None:
        if row is None:
            return False
        db.delete(row)
        return True
    if value <= 0:
        raise HTTPException(422, f"{key} must be positive")
    text = str(float(value))
    if row is not None:
        if row.value == text:
            return False
        row.value = text
    else:
        db.add(CellMetadata(cell_id=cell_id, key=key, value=text))
    return True


def _set_cell_text_metadata_value(
    db: Session,
    cell_id: int,
    key: str,
    value: str | None,
) -> bool:
    row = (
        db.query(CellMetadata)
        .filter(CellMetadata.cell_id == cell_id, CellMetadata.key == key)
        .first()
    )
    text = (value or "").strip()
    if not text:
        if row is None:
            return False
        db.delete(row)
        return True
    if row is not None:
        if row.value == text:
            return False
        row.value = text
    else:
        db.add(CellMetadata(cell_id=cell_id, key=key, value=text))
    return True


@router.patch("/cells/{cell_id}")
def update_cell(cell_id: int, req: CellUpdate, db: Session = Depends(get_db)):
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    changed_fields: list[str] = []
    previous_name = cell.name
    if req.name is not None:
        name = req.name.strip()
        if not name:
            raise HTTPException(400, "Cell name is required")
        duplicate = (
            db.query(Cell)
            .filter(Cell.name == name, Cell.id != cell.id)
            .first()
        )
        if duplicate is not None:
            raise HTTPException(409, "A cell with that name already exists")
        if name != cell.name:
            cell.name = name
            changed_fields.append("name")
    if req.description is not None:
        description = req.description.strip() or None
        if description != cell.description:
            cell.description = description
            changed_fields.append("notes")
    if req.archived is not None:
        if req.archived != cell.archived:
            cell.archived = req.archived  # soft delete only — analyses keep working
            changed_fields.append("archived")
    override_fields = {
        "active_mass_mg_override": "active_mass_mg",
        "nominal_capacity_mah_override": "nominal_capacity_mah",
        "electrode_area_cm2_override": "electrode_area_cm2",
        "active_material_specific_capacity_mah_g": "active_material_specific_capacity_mah_g",
    }
    for request_field, scientific_field in override_fields.items():
        if request_field not in req.model_fields_set:
            continue
        key = SCIENTIFIC_OVERRIDE_KEYS.get(
            scientific_field,
            f"override.{scientific_field}",
        )
        if _set_cell_metadata_value(
            db,
            cell.id,
            key,
            getattr(req, request_field),
        ):
            changed_fields.append(scientific_field)
    text_override_fields = {
        "active_material_preset_id": "override.active_material_preset_id",
        "active_material_name": "override.active_material_name",
        "electrode_area_preset_id": "override.electrode_area_preset_id",
        "electrode_area_preset_name": "override.electrode_area_preset_name",
    }
    for request_field, key in text_override_fields.items():
        if request_field not in req.model_fields_set:
            continue
        if _set_cell_text_metadata_value(db, cell.id, key, getattr(req, request_field)):
            changed_fields.append(request_field)
    if changed_fields:
        record_activity(
            db,
            category="cell",
            action="edit_cell",
            message=f"Edited cell {cell.name}",
            entity_type="cell",
            entity_id=cell.id,
            details={
                "changed_fields": changed_fields,
                "previous_name": previous_name if "name" in changed_fields else None,
                "name": cell.name,
            },
        )
    db.commit()
    if any(
        field in changed_fields
        for field in [
            *SCIENTIFIC_OVERRIDE_KEYS,
            "active_material_specific_capacity_mah_g",
            *text_override_fields,
        ]
    ):
        db.expire(cell, ["metadata_entries"])
    # These fields enter the analysis cache key (labels, archived flag, and
    # the normalization inputs), so cached plots of dependent analyses are
    # stale from this moment. Notes and display-only preset names are not.
    cache_key_fields = {
        "name",
        "archived",
        "active_mass_mg",
        "nominal_capacity_mah",
        "electrode_area_cm2",
    }
    if cache_key_fields.intersection(changed_fields):
        from ..services import cache_maintenance

        cache_maintenance.invalidate_cell_dependents(
            db,
            cell.id,
            reason="cell_edit",
        )
        db.commit()
    return cell_dict(db, cell)


class CellStatusRequest(BaseModel):
    cell_ids: list[int]
    cycling_status: Literal["active", "complete"]


class CellSourceCheckRequest(BaseModel):
    cell_ids: list[int] | None = None
    include_complete: bool = False


class CellSourceUpdateRequest(BaseModel):
    cell_ids: list[int] | None = None
    include_complete: bool = False


SourceScope = Literal["all_ordered_sources", "tracked_tails"]


class CellDeleteRequest(BaseModel):
    cell_ids: list[int]


def _ordered_cell_file_links(cell: Cell) -> list[TestFile]:
    """Return one ordered Cell source chain for monitoring."""
    return analysis_svc.ordered_cell_source_links(cell)


# Spec 131 B / review L4: the only sources of a complete Cell a check revisits.
COMPLETE_CELL_RECHECK_STATUSES = ("offline", "changing")
# Review round 5 (L3): a scheduled check rechecks such a source at most once a
# day, and at most this many per round (least recently checked first), so a
# decommissioned share does not make every round wait on its timeouts. Manual
# checks recheck them all.
SCHEDULED_COMPLETE_RECHECK_INTERVAL = timedelta(hours=24)
SCHEDULED_COMPLETE_RECHECK_LIMIT = 50


def _scheduled_complete_rechecks(sources: list[SourceFile], now: datetime) -> list[SourceFile]:
    """The complete Cells' offline/changing sources a scheduled check revisits this round."""
    def last_checked(source: SourceFile) -> datetime | None:
        value = source.last_source_check_at
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

    due = [
        source for source in sources
        if (checked := last_checked(source)) is None or now - checked >= SCHEDULED_COMPLETE_RECHECK_INTERVAL
    ]
    due.sort(key=lambda source: (last_checked(source) is not None, last_checked(source) or now, source.id))
    return due[:SCHEDULED_COMPLETE_RECHECK_LIMIT]


def _cell_source_files(
    db: Session,
    cell_ids: list[int] | None = None,
    include_complete: bool = False,
    changed_only: bool = False,
    source_scope: SourceScope = "all_ordered_sources",
    scheduled: bool = False,
    now: datetime | None = None,
) -> tuple[list[SourceFile], int]:
    if source_scope not in {"all_ordered_sources", "tracked_tails"}:
        raise ValueError(f"Unsupported source scope: {source_scope}")
    q = db.query(Cell).filter(Cell.archived == False)  # noqa: E712
    q = q.options(selectinload(Cell.tests).selectinload(Test.file_links).selectinload(TestFile.file))
    if cell_ids is not None:
        unique_ids = list(dict.fromkeys(cell_ids))
        if not unique_ids:
            return [], 0
        q = q.filter(Cell.id.in_(unique_ids))
    if not include_complete:
        q = q.filter(Cell.cycling_status != "complete")
    cells = q.all()
    # Spec 131 B: a complete Cell is not rechecked, except the sources a
    # calculation or an earlier check marked offline, or left changing (Spec 131
    # review L4). Those alone are checked, so a file that is reachable or
    # settled again loses its stale mark without hashing every complete Cell's
    # sources.
    offline_complete_cells: list[Cell] = []
    if not include_complete and not changed_only:
        offline_q = (
            db.query(Cell)
            .filter(Cell.archived == False, Cell.cycling_status == "complete")  # noqa: E712
            .filter(
                Cell.tests.any(
                    Test.file_links.any(
                        TestFile.file.has(SourceFile.location_status.in_(COMPLETE_CELL_RECHECK_STATUSES))
                    )
                )
            )
            .options(selectinload(Cell.tests).selectinload(Test.file_links).selectinload(TestFile.file))
        )
        if cell_ids is not None:
            offline_q = offline_q.filter(Cell.id.in_(list(dict.fromkeys(cell_ids))))
        offline_complete_cells = offline_q.all()
    skipped_complete = 0
    if cell_ids is not None and not include_complete:
        # Complete Cells left out entirely; one whose stale sources are
        # rechecked below is not skipped (Spec 131 review L4).
        rechecked_ids = {cell.id for cell in offline_complete_cells}
        skipped_complete = sum(
            1
            for (complete_id,) in db.query(Cell.id)
            .filter(Cell.id.in_(list(dict.fromkeys(cell_ids))), Cell.cycling_status == "complete")
            .all()
            if complete_id not in rechecked_ids
        )
    files_by_id: dict[int, SourceFile] = {}
    rechecks: list[SourceFile] = []
    for cell in cells:
        links_in_cell = _ordered_cell_file_links(cell)
        if source_scope == "tracked_tails":
            links = links_in_cell[-1:] if links_in_cell else []
            if not changed_only:
                # Spec 131 review round 9 (L3): an ongoing Cell's earlier
                # sources marked offline or changing are rechecked like a
                # complete Cell's, with the same limits, so a stale notice
                # does not persist while the Cell keeps running.
                rechecks.extend(
                    link.file for link in links_in_cell[:-1]
                    if link.file.location_status in COMPLETE_CELL_RECHECK_STATUSES
                )
        else:
            links = links_in_cell
        for link in links:
            sf = link.file
            if changed_only and sf.location_status != "changed":
                continue
            files_by_id[sf.id] = sf
    for cell in offline_complete_cells:
        for link in _ordered_cell_file_links(cell):
            if link.file.location_status in COMPLETE_CELL_RECHECK_STATUSES:
                rechecks.append(link.file)
    rechecks = list({source.id: source for source in rechecks if source.id not in files_by_id}.values())
    if scheduled:
        rechecks = _scheduled_complete_rechecks(rechecks, now or datetime.now(timezone.utc))
    for source in rechecks:
        files_by_id.setdefault(source.id, source)
    return list(files_by_id.values()), skipped_complete


def _is_complete_cell_recheck(
    source_file: SourceFile,
    include_complete: bool,
    source_scope: SourceScope = "all_ordered_sources",
) -> bool:
    """True when a source is checked only because it is marked offline or changing.

    That is a complete Cell's source, or (review round 9, L3) an earlier, not
    tracked, source of an ongoing Cell in a tracked-tails check.
    """
    link = source_file.test_link
    if source_scope == "tracked_tails" and link is not None and link.test is not None:
        positions = [item.position for item in link.test.file_links]
        if positions and link.position != max(positions):
            return True
    if include_complete:
        return False
    cell = link.test.cell if link is not None and link.test is not None else None
    return cell is not None and cell.cycling_status == "complete"


ONLINE_ONLY_CHECK_STATUS = "online_only"
ONLINE_ONLY_CHECK_DETAIL = (
    "Stored online only (OneDrive or SharePoint); checking it would download it, so it was "
    "not read and its status is unchanged."
)


def _online_only_unread_result(source_job: dict, size: int, mtime_ns: int) -> dict:
    """The check result for an online-only placeholder, which is never read.

    Spec 129 I / Spec 131 review M1: hashing a placeholder downloads the whole
    file. OneDrive changes the size and modified time when the cloud copy
    changes, and hydrating or freeing up space never does, so a placeholder
    whose stat matches the recorded one is the registered file: it is online
    (a ``changed`` mark stays ``changed``), whatever its earlier status. One
    whose stat moved is not read and keeps its status
    (``ONLINE_ONLY_CHECK_STATUS``); the change is found once the file is local.
    """
    prior_status = source_job.get("location_status")
    if prior_status == "changed" and (
        source_job.get("observed_size") == size
        and source_job.get("observed_mtime_ns") == mtime_ns
    ):
        return {
            "id": source_job["id"],
            "location_status": "changed",
            "hash": None,
            "size": size,
            "mtime_ns": mtime_ns,
        }
    if source_job.get("hash") and source_location.snapshot_matches_registered(
        # Review round 2 (M1): the stored stat counts only when it is the
        # registered content's (never a changed file's, see source_location).
        status=prior_status,
        observed_size=source_job.get("observed_size"),
        observed_mtime_ns=source_job.get("observed_mtime_ns"),
        registered_size=source_job.get("registered_size"),
        size=size,
        mtime_ns=mtime_ns,
    ):
        return {
            "id": source_job["id"],
            "location_status": "online",
            "hash": source_job["hash"],
            "size": size,
            "mtime_ns": mtime_ns,
        }
    return {"id": source_job["id"], "location_status": ONLINE_ONLY_CHECK_STATUS, "hash": None}


# Spec 132.2 review L2: what a source skipped for an unchanged size and date shows.
UNCHANGED_NOT_READ_DETAIL = "Size and date unchanged since the last check; not read"

def _source_check_worker(job: dict) -> dict:
    path = Path(job["path"])
    # Review L6: one stat answers "is it there" too; a separate exists() was
    # another round trip to the share (Python 3.14 does not route it via stat).
    try:
        stat = path.stat()
    except OSError:
        return {"id": job["id"], "location_status": "offline", "hash": None}
    if (
        job.get("skip_unchanged")
        and job.get("location_status") not in {"offline", "changing"}
        and source_location.snapshot_matches_registered(
            # Spec 132.2 review L3: the stored stat counts only when it is the
            # registered content's (its size agrees), as for metadata checks.
            status=job.get("location_status"),
            observed_size=job.get("observed_size"),
            observed_mtime_ns=job.get("observed_mtime_ns"),
            registered_size=job.get("registered_size"),
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
        )
    ):
        # Spec 132.2 D4: the size and date the last check recorded are
        # unchanged, so the source is not read; the rule automatic checks use.
        return {
            "id": job["id"],
            "location_status": "online",
            "hash": job["hash"],
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "not_read": True,
        }
    if stat_cloud_only(stat):
        unread = _online_only_unread_result(job, stat.st_size, stat.st_mtime_ns)
        # Read only with Download without asking on, and even then a
        # placeholder already confirmed unchanged stays unread.
        if not job.get("allow_online_only") or (
            unread["location_status"] != ONLINE_ONLY_CHECK_STATUS
            and job.get("location_status") in {"online", "changed"}
        ):
            return unread
    staged = cache.hash_into_staging_copy(path, peers=int(job.get("staging_peers") or 1)) if job.get("stage_copy") else None
    if staged is not None:
        fingerprint, copy = staged
        changed = fingerprint.hash != job["hash"]
        result = {
            "id": job["id"],
            "location_status": "changed" if changed else "online",
            "hash": fingerprint.hash,
            "size": fingerprint.size,
            "mtime_ns": fingerprint.mtime_ns,
            "hashed": True,
        }
        if changed:
            # The update parses these bytes instead of reading the share again.
            result["check_copy"] = str(copy)
            result["copied_at_ns"] = time.time_ns()
        else:
            cache.discard_registration_copy(copy)
        return result
    try:
        current_hash = parsing.compute_hash(path)
        final = path.stat()
    except OSError:
        return {"id": job["id"], "location_status": "offline", "hash": None}
    if (stat.st_size, stat.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
        # Spec 132.2 review M1: the stat recorded here lets later checks skip
        # the file (D4), so it must belong to the hashed bytes. A source that
        # moved during the read is "changing" and read again next time.
        return {"id": job["id"], "location_status": "deferred", "hash": None, "hashed": True}
    return {
        "id": job["id"],
        "location_status": "changed" if current_hash != job["hash"] else "online",
        "hash": current_hash,
        "size": final.st_size,
        "mtime_ns": final.st_mtime_ns,
        "hashed": True,
    }


def _source_stat_worker(job: dict) -> dict:
    try:
        stat = Path(job["path"]).stat()
    except OSError:
        return {"id": job["id"], "location_status": "offline"}
    return {
        "id": job["id"],
        "location_status": "online",
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "cloud_only": stat_cloud_only(stat),
    }


def _source_stat_batches(
    jobs: list[dict],
    *,
    batch_size: int,
    max_workers: int,
) -> list[dict]:
    results: list[dict] = []
    with thread_pool_executor(max_workers=max_workers, thread_name_prefix="source-stat") as executor:
        for start in range(0, len(jobs), batch_size):
            results.extend(executor.map(_source_stat_worker, jobs[start : start + batch_size]))
    return results


def _make_process_executor(executor_cls, max_workers: int):
    if executor_cls is ProcessPoolExecutor:
        return process_pool_executor(max_workers)
    return executor_cls(max_workers=max_workers)


def cell_source_check_worker_count(n_jobs: int, max_workers: int | None = None) -> int:
    available = max_workers or os.cpu_count() or 1
    return max(1, min(n_jobs, available))


def _source_check_job_snapshot(job_id: int) -> dict | None:
    with _source_check_job_lock:
        job = _source_check_jobs.get(job_id)
        return deepcopy(job) if job else None


def source_check_running() -> bool:
    with _source_check_job_lock:
        return any(job.get("status") == "running" for job in _source_check_jobs.values())


def _normalised_source_check_cell_ids(cell_ids: list[int] | None) -> list[int]:
    return sorted({int(cell_id) for cell_id in (cell_ids or [])})


def _source_check_contract(
    *,
    cell_ids: list[int] | None,
    source_scope: SourceScope,
    include_complete: bool,
    update_after_check: bool,
    scan_mode: str,
    batch_size: int,
    stability_seconds: float,
    low_impact: bool,
    retry_count: int,
    retry_delay_seconds: int,
    retry_deadline_at: str | None,
) -> dict:
    metadata_scan = scan_mode == "metadata"
    return {
        "source_scope": source_scope,
        "requested_cell_ids": _normalised_source_check_cell_ids(cell_ids),
        "include_complete": bool(include_complete),
        "update_after_check": bool(update_after_check),
        "scan_mode": scan_mode,
        "batch_size": max(1, min(int(batch_size), 5000)) if metadata_scan else None,
        "stability_seconds": float(stability_seconds) if metadata_scan else None,
        "low_impact": bool(low_impact),
        "retry_count": int(retry_count) if metadata_scan else 0,
        "retry_delay_seconds": int(retry_delay_seconds) if metadata_scan else 0,
        "retry_deadline_at": retry_deadline_at if metadata_scan else None,
    }


def _update_source_check_job(job_id: int, **values) -> None:
    with _source_check_job_lock:
        if job_id in _source_check_jobs:
            _source_check_jobs[job_id].update(values)


# Spec 132.3 P3: a check the user starts while the automatic (scheduled)
# check runs takes over. The automatic one is asked to stop at its next file
# boundary or wait, and the new check starts once it has stopped, from the
# library as it then is, so no source is updated by both.
SCHEDULED_STOP_WAIT_SECONDS = 120.0
SUPERSEDED_MESSAGE = "Stopped for the check you started"
STOPPING_MESSAGE = "Stopping for the check you started"


_wake_condition = threading.Condition()
_wake_generation = 0


def _sleep(seconds: float) -> bool:
    """Sleep like ``time.sleep``; True when a stop request woke it early (Spec 132.3 P3)."""
    with _wake_condition:
        generation = _wake_generation
        return bool(_wake_condition.wait_for(lambda: _wake_generation != generation, timeout=max(0.0, seconds)))


def _waiter_pause(seconds: float) -> None:
    """One step of a check waiting for the scheduled one to stop (a test hook)."""
    time.sleep(seconds)


def _wake_sleepers() -> None:
    global _wake_generation
    with _wake_condition:
        _wake_generation += 1
        _wake_condition.notify_all()


def _start_early_update(job_id: int, update_state: dict) -> None:
    """Count an update that starts while the check is still running (Spec 132.3 P1)."""
    with _source_check_job_lock:
        live = _source_check_jobs.get(job_id)
        if live is None:
            return
        live["update_total"] = live.get("update_total", 0) + 1
        background_total = live.get("total", 0) + live["update_total"]
    if update_state.get("background_job_id") is not None:
        background_jobs.update_job(update_state["background_job_id"], total=background_total)


def _changed_source_signature(job_id: int, file_id: int) -> dict | None:
    with _source_check_job_lock:
        job = _source_check_jobs.get(job_id) or {}
        signature = (job.get("changed_source_signatures") or {}).get(file_id)
        return dict(signature) if signature else None


def _source_check_stop_requested(job_id: int) -> bool:
    with _source_check_job_lock:
        job = _source_check_jobs.get(job_id)
        return bool(job and job.get("stop_requested"))


def _sleep_unless_stopped(job_id: int, seconds: float) -> bool:
    """Wait ``seconds``, waking early when the job is asked to stop. True when stopped."""
    deadline = monotonic() + max(0.0, float(seconds))
    remaining = max(0.0, float(seconds))
    while True:
        if _source_check_stop_requested(job_id):
            return True
        if _sleep(remaining) is not True:
            # Slept the whole time (or a test's stand-in returned at once).
            return _source_check_stop_requested(job_id)
        remaining = deadline - monotonic()
        if remaining <= 0:
            return _source_check_stop_requested(job_id)


def _check_covers_scheduled(params: dict, scheduled: dict) -> bool:
    """Spec 132.3 review M1: the user's check does all the scheduled one would.

    It checks every Cell (the scheduled check's tracked tails are among all
    ordered sources) and updates when the scheduled check would update.
    Otherwise both run, as before.
    """
    if params.get("cell_ids") is not None:
        return False
    if params.get("source_scope") not in {"all_ordered_sources", "tracked_tails"}:
        return False
    return bool(params.get("update_after_check")) or not scheduled.get("update_after_check")


def _request_scheduled_source_check_stop(params: dict | None = None) -> int | None:
    """Ask a running scheduled check to stop; its id, or None when none runs.

    With ``params`` (the user's check), only when that check covers it.
    """
    with _source_check_job_lock:
        for job_id, job in _source_check_jobs.items():
            if job.get("status") == "running" and job.get("trigger") == "scheduled":
                if params is not None and not _check_covers_scheduled(params, job):
                    return None
                job["stop_requested"] = True
                if job.get("background_job_id") is not None:
                    # Review L1: Activity shows the handover while the check
                    # stops. Written under the lock while it still runs, so a
                    # check that has just finished keeps its final text.
                    background_jobs.update_job(job["background_job_id"], description=STOPPING_MESSAGE)
                break
        else:
            return None
    _wake_sleepers()
    return job_id


def _wait_for_source_check_to_stop(job_id: int, timeout: float) -> None:
    """Wait (bounded) until a source check job is no longer running."""
    waited = 0.0
    while waited < timeout:
        with _source_check_job_lock:
            job = _source_check_jobs.get(job_id)
            if not job or job.get("status") != "running":
                return
        # Wake again each step: a stop request that landed between the
        # sleeper's flag check and the start of its wait (review L2) is then
        # seen 0.2 s later instead of after its whole delay.
        _wake_sleepers()
        # Not ``_sleep``: two waiting checks would end each other's pause at
        # once and run through the 120 s cap in milliseconds (round 2 L-a).
        _waiter_pause(0.2)
        waited += 0.2  # counted, not timed: a test's stand-in returns at once


def _close_stopped_source_check(job_id: int, *, updates_stopped: bool = False) -> None:
    """Mark what a stopped check left unfinished; the check that took over covers it.

    Review L7: only a check that really left work undone counts as stopped,
    and its unfinished Activity items say so instead of staying "processing".
    """
    unfinished: list[int] = []
    with _source_check_job_lock:
        job = _source_check_jobs.get(job_id)
        if not job or not job.get("stop_requested"):
            return
        for row in job["files"]:
            if row["status"] in {"queued", "checking", "waiting_retry", "updating"}:
                row["status"] = "skipped"
                row["error"] = SUPERSEDED_MESSAGE
                unfinished.append(row["file_id"])
        # Round 2 M-a: files still changing with retries left are unfinished
        # too, even when the stop came between the first pass and a retry.
        retries_left = (
            bool(job.get("deferred_file_ids"))
            and job.get("retry_attempt", 0) < job.get("retry_count", 0)
            and job.get("retries_stopped") != "next_scheduled_check"
        )
        if not unfinished and not updates_stopped and not retries_left:
            return  # it had finished everything before the request arrived
        job["superseded"] = True
        background_job_id = job.get("background_job_id")
    if background_job_id is not None:
        for file_id in unfinished:
            background_jobs.update_item(
                background_job_id, file_id, status="skipped", detail=SUPERSEDED_MESSAGE,
            )


def _update_source_check_file(job_id: int, file_id: int, **values) -> None:
    background_job_id = None
    with _source_check_job_lock:
        job = _source_check_jobs.get(job_id)
        if not job:
            return
        background_job_id = job.get("background_job_id")
        for row in job["files"]:
            if row["file_id"] == file_id:
                row.update(values)
                break
    if background_job_id is not None:
        status = values.get("status")
        background_jobs.update_item(
            background_job_id,
            file_id,
            status="processing" if status == "checking" else status,
        )


# Spec 132.2 U1/U2: local copies the check made of changed network sources,
# by job and file, for the update to parse. Kept out of the job snapshot (the
# API never sees staging paths) and bounded like registration copies.
_check_copies_lock = threading.Lock()
_check_copies: dict[int, dict[int, dict]] = {}


def _keep_check_copy(job_id: int, file_id: int, result: dict) -> None:
    copy = result.pop("check_copy", None)
    copied_at_ns = result.pop("copied_at_ns", None)
    if copy is None:
        return
    with _check_copies_lock:
        held = _check_copies.setdefault(job_id, {})
        used = sum(int(entry["size"]) for entry in held.values())
        if file_id not in held and used + int(result["size"]) <= cache.REGISTRATION_COPY_BUDGET_BYTES:
            held[file_id] = {
                "path": copy,
                "hash": result["hash"],
                "size": int(result["size"]),
                "mtime_ns": int(result["mtime_ns"]),
                "copied_at_ns": int(copied_at_ns),
            }
            return
    cache.discard_registration_copy(copy)


def _take_check_copy(job_id: int, file_id: int) -> dict | None:
    with _check_copies_lock:
        return _check_copies.get(job_id, {}).pop(file_id, None)


def _discard_check_copies(job_id: int) -> None:
    with _check_copies_lock:
        held = _check_copies.pop(job_id, {})
    for entry in held.values():
        cache.discard_registration_copy(entry["path"])


def _record_source_check_result(job_id: int, db: Session, source_job: dict, result: dict) -> None:
    _keep_check_copy(job_id, source_job["id"], result)
    status = result.get("location_status", "error")
    sf = db.get(SourceFile, source_job["id"])
    if sf is not None and status in {"online", "changed", "offline", "deferred"}:
        source_location.set_location_status(sf, "changing" if status == "deferred" else status)
        sf.last_source_check_at = datetime.now(timezone.utc)
        if result.get("size") is not None:
            sf.observed_size = result["size"]
            sf.observed_mtime_ns = result.get("mtime_ns")
        db.commit()
    elif sf is not None:
        # An online-only or failed check keeps its status but counts as an
        # attempt, so scheduled rechecks rotate it behind the others.
        sf.last_source_check_at = datetime.now(timezone.utc)
        db.commit()

    background_job_id = None
    with _source_check_job_lock:
        job = _source_check_jobs[job_id]
        background_job_id = job.get("background_job_id")
        job["completed"] += 1
        if status in {"online", "changed", "offline", "deferred"}:
            job[status] += 1
        elif status == ONLINE_ONLY_CHECK_STATUS:
            job["online_only"] = job.get("online_only", 0) + 1
        else:
            job["errors"] += 1
        if status == "changed":
            job["changed_file_ids"].append(source_job["id"])
            if result.get("size") is not None:
                job["changed_source_signatures"][source_job["id"]] = {
                    "size": result["size"],
                    "mtime_ns": result["mtime_ns"],
                }
        if status == "deferred":
            job["deferred_file_ids"].append(source_job["id"])
        if result.get("hashed"):
            job["hashed"] += 1
        for row in job["files"]:
            if row["file_id"] == source_job["id"]:
                row["status"] = status
                if result.get("error"):
                    row["error"] = result["error"]
                break
    if background_job_id is not None:
        display_status = (
            "ready" if status == "online"
            else "failed" if status == "error"
            else "skipped" if status == ONLINE_ONLY_CHECK_STATUS
            else status
        )
        background_jobs.record_result(
            background_job_id,
            source_job["id"],
            status=display_status,
            detail=(
                # Spec 132.2 review L2: a source skipped by D4 was not read.
                UNCHANGED_NOT_READ_DETAIL
                if status == "online" and result.get("not_read")
                else "Source matches the registered checksum"
                if status == "online"
                else "Source was still changing and will be checked again"
                if status == "deferred"
                else ONLINE_ONLY_CHECK_DETAIL
                if status == ONLINE_ONLY_CHECK_STATUS
                else None
            ),
            error=result.get("error"),
            counter="failed" if status == "error" else status,
        )


def _record_source_retry_result(
    job_id: int,
    db: Session,
    source_job: dict,
    result: dict,
) -> None:
    """Replace one deferred result without counting the source twice."""
    status = result.get("location_status", "error")
    sf = db.get(SourceFile, source_job["id"])
    if sf is not None:
        if status in {"online", "changed", "offline"}:
            source_location.set_location_status(sf, status)
            sf.last_source_check_at = datetime.now(timezone.utc)
            if result.get("size") is not None:
                sf.observed_size = result["size"]
                sf.observed_mtime_ns = result.get("mtime_ns")
        elif status == "deferred":
            source_location.set_location_status(sf, "changing")
            sf.last_source_check_at = datetime.now(timezone.utc)
        db.commit()

    with _source_check_job_lock:
        job = _source_check_jobs[job_id]
        background_job_id = job.get("background_job_id")
        job["retry_completed"] += 1
        if status != "deferred":
            job["deferred"] = max(0, job["deferred"] - 1)
            job["deferred_file_ids"] = [
                file_id for file_id in job["deferred_file_ids"] if file_id != source_job["id"]
            ]
            if status in {"online", "changed", "offline"}:
                job[status] += 1
            elif status == ONLINE_ONLY_CHECK_STATUS:
                job["online_only"] = job.get("online_only", 0) + 1
            else:
                job["errors"] += 1
        if status == "changed" and source_job["id"] not in job["changed_file_ids"]:
            job["changed_file_ids"].append(source_job["id"])
            if result.get("size") is not None:
                job["changed_source_signatures"][source_job["id"]] = {
                    "size": result["size"],
                    "mtime_ns": result["mtime_ns"],
                }
        if result.get("hashed"):
            job["hashed"] += 1
        for row in job["files"]:
            if row["file_id"] == source_job["id"]:
                row["status"] = status
                row["error"] = result.get("error")
                break

    if background_job_id is not None:
        background_jobs.record_result(
            background_job_id,
            source_job["id"],
            status=(
                "ready" if status == "online"
                else "failed" if status == "error"
                else "skipped" if status == ONLINE_ONLY_CHECK_STATUS
                else status
            ),
            detail=(
                UNCHANGED_NOT_READ_DETAIL
                if status == "online" and result.get("not_read")
                else "Source is stable and matches the registered checksum"
                if status == "online"
                else "Source is still changing"
                if status == "deferred"
                else ONLINE_ONLY_CHECK_DETAIL
                if status == ONLINE_ONLY_CHECK_STATUS
                else None
            ),
            error=result.get("error"),
            counter=f"retry_{'failed' if status == 'error' else status}",
        )


def _run_metadata_source_checks(
    job_id: int,
    db: Session,
    jobs: list[dict],
    *,
    batch_size: int,
    worker_count: int,
    stability_seconds: float,
) -> None:
    """Stat everything concurrently, then hash only stable metadata changes."""
    for source_job in jobs:
        _update_source_check_file(job_id, source_job["id"], status="checking")

    first_results = _source_stat_batches(
        jobs,
        batch_size=batch_size,
        max_workers=worker_count,
    )
    first_by_id = {result["id"]: result for result in first_results}
    candidates: list[dict] = []
    for source_job in jobs:
        result = first_by_id[source_job["id"]]
        if result["location_status"] == "offline":
            _record_source_check_result(job_id, db, source_job, result)
            continue
        unchanged_metadata = (
            source_job.get("observed_size") == result["size"]
            and source_job.get("observed_mtime_ns") == result["mtime_ns"]
            and source_job.get("location_status") not in {"changed", "offline", "changing"}
        )
        if unchanged_metadata:
            _record_source_check_result(job_id, db, source_job, result)
        elif source_job.get("location_status") == "offline" and source_location.snapshot_matches_registered(
            status="offline",
            observed_size=source_job.get("observed_size"),
            observed_mtime_ns=source_job.get("observed_mtime_ns"),
            registered_size=source_job.get("registered_size"),
            size=result["size"],
            mtime_ns=result["mtime_ns"],
        ):
            # Spec 131 review round 9 (L4): an offline source found again with
            # the stored stat of its registered content is online again without
            # hashing (the rule of decisions 31 and 36); a moved stat is hashed.
            _record_source_check_result(job_id, db, source_job, result)
        elif (
            result.get("cloud_only")
            and source_job.get("location_status") == "changed"
            and source_job.get("observed_size") == result["size"]
            and source_job.get("observed_mtime_ns") == result["mtime_ns"]
        ):
            # Spec 129 I: a changed source that OneDrive has since freed up is
            # still changed; hashing it again would download it on every pass.
            _record_source_check_result(
                job_id, db, source_job, {**result, "location_status": "changed"}
            )
        elif result.get("cloud_only") and not source_job.get("allow_online_only"):
            # Spec 131 review M1: an online-only placeholder in any other state
            # (offline, changing, never checked, or with a moved stat) is never
            # hashed; that would download it.
            _record_source_check_result(
                job_id, db, source_job,
                _online_only_unread_result(source_job, result["size"], result["mtime_ns"]),
            )
        else:
            candidates.append(source_job)

    if not candidates:
        return

    background_job_id = (_source_check_job_snapshot(job_id) or {}).get("background_job_id")
    if background_job_id is not None:
        background_jobs.update_job(
            background_job_id,
            description=(
                f"Waiting {stability_seconds:g} s to confirm "
                f"{len(candidates)} possible source change"
                f"{'s' if len(candidates) != 1 else ''}"
            ),
        )
    if _sleep_unless_stopped(job_id, stability_seconds):
        return

    second_results = _source_stat_batches(
        candidates,
        batch_size=batch_size,
        max_workers=worker_count,
    )
    second_by_id = {result["id"]: result for result in second_results}
    if background_job_id is not None:
        background_jobs.update_job(
            background_job_id,
            description=f"Verifying {len(candidates)} stable source files",
        )

    for source_job in candidates:
        if _source_check_stop_requested(job_id):
            return
        first = first_by_id[source_job["id"]]
        second = second_by_id[source_job["id"]]
        if second["location_status"] == "offline":
            _record_source_check_result(job_id, db, source_job, second)
            continue
        if (first["size"], first["mtime_ns"]) != (second["size"], second["mtime_ns"]):
            _record_source_check_result(
                job_id,
                db,
                source_job,
                {
                    "id": source_job["id"],
                    "location_status": "deferred",
                },
            )
            continue
        if second.get("cloud_only") and not source_job.get("allow_online_only"):
            _record_source_check_result(
                job_id, db, source_job,
                _online_only_unread_result(source_job, second["size"], second["mtime_ns"]),
            )
            continue
        try:
            current_hash = parsing.compute_hash(Path(source_job["path"]))
            final = _source_stat_worker(source_job)
            if final.get("location_status") != "online" or (
                final.get("size"), final.get("mtime_ns")
            ) != (second["size"], second["mtime_ns"]):
                result = {"id": source_job["id"], "location_status": "deferred"}
            else:
                result = {
                    **final,
                    "location_status": (
                        "changed" if current_hash != source_job["hash"] else "online"
                    ),
                    "hash": current_hash,
                    "hashed": True,
                }
        except OSError:
            result = {"id": source_job["id"], "location_status": "offline"}
        except Exception as exc:
            result = {
                "id": source_job["id"],
                "location_status": "error",
                "error": str(exc),
            }
        _record_source_check_result(job_id, db, source_job, result)


def _retry_deferred_sources_once(
    job_id: int,
    db: Session,
    jobs: list[dict],
    *,
    batch_size: int,
    worker_count: int,
    stability_seconds: float,
) -> None:
    for source_job in jobs:
        _update_source_check_file(job_id, source_job["id"], status="checking")
    first_results = _source_stat_batches(
        jobs,
        batch_size=batch_size,
        max_workers=worker_count,
    )
    first_by_id = {result["id"]: result for result in first_results}
    stable_candidates = [
        source_job
        for source_job in jobs
        if first_by_id[source_job["id"]].get("location_status") == "online"
    ]
    if stable_candidates:
        if _sleep_unless_stopped(job_id, stability_seconds):
            return
        second_results = _source_stat_batches(
            stable_candidates,
            batch_size=batch_size,
            max_workers=worker_count,
        )
        second_by_id = {result["id"]: result for result in second_results}
    else:
        second_by_id = {}

    for source_job in jobs:
        if _source_check_stop_requested(job_id):
            return
        first = first_by_id[source_job["id"]]
        if first.get("location_status") != "online":
            _record_source_retry_result(job_id, db, source_job, first)
            continue
        second = second_by_id[source_job["id"]]
        if second.get("location_status") != "online":
            _record_source_retry_result(job_id, db, source_job, second)
            continue
        if (first["size"], first["mtime_ns"]) != (second["size"], second["mtime_ns"]):
            _record_source_retry_result(
                job_id,
                db,
                source_job,
                {"id": source_job["id"], "location_status": "deferred"},
            )
            continue
        if second.get("cloud_only") and not source_job.get("allow_online_only"):
            _record_source_retry_result(
                job_id, db, source_job,
                _online_only_unread_result(source_job, second["size"], second["mtime_ns"]),
            )
            continue
        try:
            current_hash = parsing.compute_hash(Path(source_job["path"]))
            final = _source_stat_worker(source_job)
            if final.get("location_status") != "online" or (
                final.get("size"), final.get("mtime_ns")
            ) != (second["size"], second["mtime_ns"]):
                result = {"id": source_job["id"], "location_status": "deferred"}
            else:
                result = {
                    **final,
                    "location_status": (
                        "changed" if current_hash != source_job["hash"] else "online"
                    ),
                    "hash": current_hash,
                    "hashed": True,
                }
        except OSError:
            result = {"id": source_job["id"], "location_status": "offline"}
        except Exception as exc:
            result = {
                "id": source_job["id"],
                "location_status": "error",
                "error": str(exc),
            }
        _record_source_retry_result(job_id, db, source_job, result)


def _humanised_delay(seconds: float) -> str:
    """Short human label for a retry gap, for the background-jobs description.

    Retry spacing is configurable in seconds, so the old fixed "N min" wording
    reported a 30-second gap as "in 0 min".
    """
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3_600:
        minutes = seconds / 60
        return f"{minutes:.0f} min" if minutes.is_integer() else f"{minutes:.1f} min"
    hours = seconds / 3_600
    return f"{hours:.0f} h" if hours.is_integer() else f"{hours:.1f} h"


def _run_deferred_source_retries(
    job_id: int,
    db: Session,
    jobs: list[dict],
    *,
    batch_size: int,
    worker_count: int,
    stability_seconds: float,
    retry_count: int,
    retry_delay_seconds: int,
    retry_deadline_at: str | None,
) -> None:
    jobs_by_id = {source_job["id"]: source_job for source_job in jobs}
    try:
        deadline = datetime.fromisoformat(retry_deadline_at) if retry_deadline_at else None
        if deadline and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
    except ValueError:
        deadline = None
    delay_seconds = retry_delay_seconds

    for attempt in range(1, retry_count + 1):
        snapshot = _source_check_job_snapshot(job_id)
        if not snapshot or not snapshot.get("deferred_file_ids") or snapshot.get("stop_requested"):
            break
        retry_at = datetime.now(timezone.utc).timestamp() + delay_seconds + stability_seconds
        if deadline and retry_at >= deadline.timestamp():
            _update_source_check_job(job_id, retries_stopped="next_scheduled_check")
            if snapshot.get("background_job_id") is not None:
                background_jobs.update_job(
                    snapshot["background_job_id"],
                    description=(
                        f"Leaving {snapshot['deferred']} changing source file"
                        f"{'s' if snapshot['deferred'] != 1 else ''} for the next scheduled check"
                    ),
                )
            break

        retry_jobs = [
            jobs_by_id[file_id]
            for file_id in snapshot["deferred_file_ids"]
            if file_id in jobs_by_id
        ]
        if not retry_jobs:
            break
        retry_start_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + delay_seconds,
            timezone.utc,
        ).isoformat()
        with _source_check_job_lock:
            live = _source_check_jobs[job_id]
            live["phase"] = "retry_wait"
            live["retry_attempt"] = attempt
            live["retry_next_at"] = retry_start_at
            live["retry_total"] += len(retry_jobs)
            live["background_total"] += len(retry_jobs)
            background_total = live["background_total"]
            background_job_id = live.get("background_job_id")
            for row in live["files"]:
                if row["file_id"] in live["deferred_file_ids"]:
                    row["status"] = "waiting_retry"
        if background_job_id is not None:
            background_jobs.update_job(
                background_job_id,
                total=background_total,
                description=(
                    f"Retry {attempt} of {retry_count} for {len(retry_jobs)} changing source file"
                    f"{'s' if len(retry_jobs) != 1 else ''} in {_humanised_delay(delay_seconds)}"
                ),
            )
        if _sleep_unless_stopped(job_id, delay_seconds):
            break
        _update_source_check_job(job_id, phase="retrying", retry_next_at=None)
        if background_job_id is not None:
            background_jobs.update_job(
                background_job_id,
                description=(
                    f"Retrying {len(retry_jobs)} changing source file"
                    f"{'s' if len(retry_jobs) != 1 else ''}"
                ),
            )
        _retry_deferred_sources_once(
            job_id,
            db,
            retry_jobs,
            batch_size=batch_size,
            worker_count=worker_count,
            stability_seconds=stability_seconds,
        )
    _update_source_check_job(job_id, phase="checking", retry_next_at=None)


def _run_source_check_job(
    job_id: int,
    jobs: list[dict],
    worker_count: int,
    scan_mode: str = "checksum",
    batch_size: int = 100,
    stability_seconds: float = 5.0,
    low_impact: bool = False,
    retry_count: int = 0,
    retry_delay_seconds: int = 300,
    retry_deadline_at: str | None = None,
) -> None:
    apply_background_thread_priority()
    source_location.forget_recent_stats()  # Spec 132.3 P5
    db = SessionLocal()
    ready_cell_ids: set[int] = set()
    updated_file_ids: list[int] = []
    update_errors: list[dict] = []
    update_batch_key = uuid4().hex
    # Spec 132.2 U4: the analyses whose saved plots the updates made
    # stale, queued for preparation once after the loop.
    deferred_warmup: set[int] = set()
    update_done: set[int] = set()
    refresh = analysis_refresh.RefreshBatch()
    update_state = {
        "background_job_id": (_source_check_job_snapshot(job_id) or {}).get("background_job_id"),
    }

    verified: set[int] = set()

    def record_checksum(source_job: dict, result: dict) -> None:
        _record_source_check_result(job_id, db, source_job, result)
        if (result.get("location_status") == "online" and result.get("hashed")
                and result.get("hash") == source_job["hash"]):
            verified.add(source_job["id"])

    def finish_refresh() -> None:
        snapshot = _source_check_job_snapshot(job_id) or {}
        resolved = {row["file_id"] for row in snapshot.get("files", [])
                    if row["status"] == "online" and (snapshot.get("update_after_check") or row["file_id"] in verified)}
        if refresh.inputs:
            confirmed = (update_done.union(snapshot["changed_file_ids"], snapshot["deferred_file_ids"])
                         if snapshot else None)
            refresh.finish(db, resolved.union(updated_file_ids), confirmed=confirmed)
        elif resolved and (snapshot.get("update_after_check") or scan_mode == "checksum"):
            # A retry can prove a previously deferred source is unchanged.
            analysis_refresh.settle(db, resolved)

    def queue_deferred_warmup() -> None:
        if not deferred_warmup:
            return
        try:
            _load_cache_maintenance().queue_warmup_for_analyses(db, set(deferred_warmup))
            deferred_warmup.clear()
        except Exception:  # the updates stand; preparation also runs when idle
            logger.exception("could not queue saved plots after the source update")

    def record_update_results() -> None:
        _update_source_check_job(
            job_id,
            updated=len(updated_file_ids),
            updated_file_ids=updated_file_ids,
            ready_cell_ids=sorted(ready_cell_ids),
            update_errors=update_errors,
        )

    try:

        def update_changed_source(file_id: int) -> None:
            """Adopt one changed source (Spec 132.3 P1: also while other files are still copied)."""
            if not refresh.inputs:
                # Checksum mode can overlap adoption with outstanding checks.
                # An unchecked sibling is still a potential part of this batch.
                snapshot = _source_check_job_snapshot(job_id) or {}
                targets = {row["file_id"] for row in snapshot.get("files", [])
                           if row["status"] in {"changed", "queued", "checking", "deferred", "waiting_retry"}}
                targets.add(file_id)
                refresh.begin(db, [job for job in jobs if job["id"] in targets])
            update_done.add(file_id)
            sf = db.get(SourceFile, file_id)
            source_job = next((item for item in jobs if item["id"] == file_id), None)
            signature = _changed_source_signature(job_id, file_id)
            if sf is None or source_job is None:
                _record_source_adoption_skip(
                    job_id,
                    file_id,
                    reason_code="detached",
                    message="Source was detached from the Cell before update adoption",
                )
                return
            adoption_skip = _source_adoption_skip_reason(db, source_job, sf, signature)
            if adoption_skip is not None:
                reason_code, reason = adoption_skip
                _record_source_adoption_skip(
                    job_id,
                    file_id,
                    reason_code=reason_code,
                    message=reason,
                )
                return
            _update_source_check_file(job_id, file_id, status="updating")
            error = None
            try:
                if scan_mode == "metadata" and signature:
                    updated_sf = scanner.update_source_from_path_if_stable(
                        db,
                        sf,
                        expected_size=signature["size"],
                        expected_mtime_ns=signature["mtime_ns"],
                        update_batch_key=update_batch_key,
                        deferred_warmup=deferred_warmup,
                    )
                else:
                    held = _take_check_copy(job_id, file_id)
                    updated_sf = scanner.update_source_from_path(
                        db,
                        sf,
                        update_batch_key=update_batch_key,
                        deferred_warmup=deferred_warmup,
                        check_copy=(
                            scanner.CheckCopy(
                                parsing.SourceFingerprint(held["hash"], held["size"], held["mtime_ns"]),
                                Path(held["path"]),
                                held["copied_at_ns"],
                                # Spec 132.3 P2: the adoption check just
                                # found the source at this size and date.
                                source_confirmed=bool(signature) and (
                                    signature.get("size"), signature.get("mtime_ns"),
                                ) == (held["size"], held["mtime_ns"]),
                            )
                            if held is not None
                            else None
                        ),
                    )
                if updated_sf.location_status != "online":
                    error = "Source no longer available. Check access and retry."
                elif updated_sf.parse_status == "error":
                    error = updated_sf.parse_error or "Cache rebuild failed"
                else:
                    updated_file_ids.append(updated_sf.id)
                    if source_job.get("cell_id") is not None:
                        ready_cell_ids.add(source_job["cell_id"])
            except scanner.SourceChangedDuringRead as exc:
                error = None
                source_location.set_location_status(sf, "changing")
                sf.last_source_check_at = datetime.now(timezone.utc)
                db.commit()
                with _source_check_job_lock:
                    live = _source_check_jobs.get(job_id)
                    if live is not None:
                        live["deferred"] += 1
                        live["update_completed"] += 1
                        if file_id not in live["deferred_file_ids"]:
                            live["deferred_file_ids"].append(file_id)
                        for row in live["files"]:
                            if row["file_id"] == file_id:
                                row["status"] = "deferred"
                                row["error"] = None
                                break
                if update_state["background_job_id"] is not None:
                    background_jobs.record_result(
                        update_state["background_job_id"],
                        file_id,
                        status="deferred",
                        detail=str(exc),
                        counter="deferred",
                    )
                return
            except Exception as exc:  # preserve the remaining updates
                error = str(exc)
                # Review L3: a failed commit must not leave the session
                # unusable for the check's next result or the next update.
                try:
                    db.rollback()
                except Exception:
                    logger.exception("could not roll back after a failed source update")

            with _source_check_job_lock:
                live = _source_check_jobs.get(job_id)
                if live is not None:
                    live["update_completed"] += 1
                    if error:
                        update_errors.append(
                            # Not ``sf.filename``: after the rollback that would
                            # reload the row under this lock (round 2 L-c).
                            {"file_id": file_id, "filename": source_job["filename"], "error": error}
                        )
                    for row in live["files"]:
                        if row["file_id"] == file_id:
                            row["status"] = "failed" if error else "ready"
                            row["error"] = error
                            break
            if update_state["background_job_id"] is not None:
                background_jobs.record_result(
                    update_state["background_job_id"],
                    file_id,
                    status="failed" if error else "ready",
                    detail=None if error else "Updated source and rebuilt cache",
                    error=error,
                    counter="update_failed" if error else "updated",
                )

        if not jobs:
            _update_source_check_job(
                job_id,
                status="completed",
                phase="completed",
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
            snapshot = _source_check_job_snapshot(job_id)
            if snapshot and snapshot.get("background_job_id") is not None:
                background_jobs.update_job(
                    snapshot["background_job_id"],
                    status="completed",
                    description="No active source files needed checking",
                )
        elif scan_mode == "metadata":
            _run_metadata_source_checks(
                job_id,
                db,
                jobs,
                batch_size=batch_size,
                worker_count=worker_count,
                stability_seconds=stability_seconds,
            )
            if retry_count > 0:
                _run_deferred_source_retries(
                    job_id,
                    db,
                    jobs,
                    batch_size=batch_size,
                    worker_count=worker_count,
                    stability_seconds=stability_seconds,
                    retry_count=retry_count,
                    retry_delay_seconds=retry_delay_seconds,
                    retry_deadline_at=retry_deadline_at,
                )
        elif worker_count == 1:
            for source_job in jobs:
                _update_source_check_file(job_id, source_job["id"], status="checking")
                try:
                    result = _source_check_worker(source_job)
                except Exception as exc:  # keep the remaining files moving
                    result = {
                        "id": source_job["id"],
                        "location_status": "error",
                        "error": str(exc),
                    }
                record_checksum(source_job, result)
        else:
            pending = iter(jobs)
            with _make_process_executor(ProcessPoolExecutor, worker_count) as executor:
                futures: dict = {}

                def submit_next() -> bool:
                    try:
                        source_job = next(pending)
                    except StopIteration:
                        return False
                    _update_source_check_file(job_id, source_job["id"], status="checking")
                    futures[executor.submit(_source_check_worker, source_job)] = source_job
                    return True

                # Spec 132.3 P1: with Check and update, a changed file whose copy
                # has arrived is updated while the other files are still being
                # copied. Updates stay one at a time on this thread; only the
                # transfer overlaps, and only on mains power with energy saver
                # off and the processor mostly idle (Spec 132.2 D3).
                pipeline = bool(
                    (_source_check_job_snapshot(job_id) or {}).get("update_after_check")
                ) and scan_mode == "checksum"
                ready_to_update: list[int] = []
                for _ in range(worker_count):
                    if not submit_next():
                        break
                while futures:
                    done, _ = wait(
                        tuple(futures),
                        timeout=0 if ready_to_update else None,
                        return_when=FIRST_COMPLETED,
                    )
                    for future in done:
                        source_job = futures.pop(future)
                        try:
                            result = future.result()
                        except Exception as exc:  # one broken file must not stop the batch
                            result = {
                                "id": source_job["id"],
                                "location_status": "error",
                                "error": str(exc),
                            }
                        record_checksum(source_job, result)
                        submit_next()
                        if (
                            pipeline
                            and result.get("location_status") == "changed"
                            and not source_job.get("recheck_only")
                        ):
                            ready_to_update.append(source_job["id"])
                    if ready_to_update and futures:
                        if not _source_check_stop_requested(job_id) and power_state.boost_allowed():
                            _start_early_update(job_id, update_state)
                            update_changed_source(ready_to_update.pop(0))
                        else:
                            # Left to the update pass; never wait with a zero
                            # timeout on a list that is not drained.
                            ready_to_update.clear()

        snapshot = _source_check_job_snapshot(job_id)
        if snapshot and snapshot["status"] == "running" and snapshot.get("update_after_check"):
            recheck_only_ids = {item["id"] for item in jobs if item.get("recheck_only")}
            changed_ids = [
                file_id
                for file_id in dict.fromkeys(snapshot["changed_file_ids"])
                if file_id not in recheck_only_ids
            ]
            background_job_id = snapshot.get("background_job_id")
            # Files updated while the check was still copying keep their count.
            _update_source_check_job(
                job_id,
                phase="updating",
                update_total=len(changed_ids),
            )
            if background_job_id is not None:
                background_jobs.update_job(
                    background_job_id,
                    total=snapshot["total"] + len(changed_ids),
                    description=(
                        f"Updating {len(changed_ids)} changed source file"
                        f"{'s' if len(changed_ids) != 1 else ''}"
                        if changed_ids
                        else "All active sources are already current"
                    ),
                )

            try:
                for file_id in changed_ids:
                    if _source_check_stop_requested(job_id):
                        update_state["updates_stopped"] = any(
                            pending not in update_done for pending in changed_ids
                        )
                        break
                    if file_id in update_done:
                        continue
                    update_changed_source(file_id)

            finally:
                # Spec 132.2 review M2: queued even when the loop stops early,
                # so the analyses it already invalidated are prepared.
                finish_refresh()
                queue_deferred_warmup()
            record_update_results()
            snapshot = _source_check_job_snapshot(job_id)
        if snapshot and not snapshot.get("update_after_check") and scan_mode == "checksum":
            finish_refresh()
        _close_stopped_source_check(job_id, updates_stopped=bool(update_state.get("updates_stopped")))
        snapshot = _source_check_job_snapshot(job_id)
        if snapshot and snapshot["status"] == "running":
            _update_source_check_job(
                job_id,
                status="completed",
                phase="completed",
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
            snapshot = _source_check_job_snapshot(job_id)
        if snapshot and snapshot.get("background_job_id") is not None:
            background_jobs.update_job(
                snapshot["background_job_id"],
                status="completed",
                description=(
                    SUPERSEDED_MESSAGE
                    if snapshot.get("superseded")
                    else
                    f"Checked {_source_scope_subject(snapshot)} and updated "
                    f"{snapshot.get('updated', 0)} source files"
                    if snapshot.get("update_after_check")
                    else (
                        f"Checked {_source_scope_subject(snapshot)}: "
                        f"{snapshot['changed']} changed, {snapshot['offline']} offline"
                    )
                ),
            )
        if snapshot:
            severity = (
                "warning"
                if snapshot["offline"] or snapshot["errors"] or snapshot.get("deferred") or snapshot.get("update_errors")
                else "info"
            )
            record_activity(
                db,
                category="source",
                action="check_update_sources" if snapshot.get("update_after_check") else "check_sources",
                message=(
                    f"{SUPERSEDED_MESSAGE} after checking {snapshot['completed']} and updating "
                    f"{snapshot.get('updated', 0)} sources"
                    if snapshot.get("superseded")
                    else f"Checked {_source_scope_subject(snapshot)} and updated "
                    f"{snapshot.get('updated', 0)} changed sources"
                    if snapshot.get("update_after_check")
                    else (
                        f"Checked {_source_scope_subject(snapshot)}: "
                        f"{snapshot['changed']} changed, {snapshot['offline']} offline"
                    )
                ),
                severity=severity,
                details={
                    "checked": snapshot["completed"],
                    "skipped_complete": snapshot["skipped_complete"],
                    "changed": snapshot["changed"],
                    "offline": snapshot["offline"],
                    "online": snapshot["online"],
                    "errors": snapshot["errors"],
                    "deferred": snapshot.get("deferred", 0),
                    "hashed": snapshot.get("hashed", 0),
                    "changed_file_ids": snapshot["changed_file_ids"],
                    "workers": snapshot["workers"],
                    "scan_mode": snapshot.get("scan_mode", "checksum"),
                    "trigger": snapshot.get("trigger", "manual"),
                    "batch_size": snapshot.get("batch_size"),
                    "stability_seconds": snapshot.get("stability_seconds"),
                    "retry_count": snapshot.get("retry_count", 0),
                    "retry_attempts_used": snapshot.get("retry_attempt", 0),
                    "retry_delay_seconds": snapshot.get("retry_delay_seconds"),
                    "retry_completed": snapshot.get("retry_completed", 0),
                    "retries_stopped": snapshot.get("retries_stopped"),
                    "updated": snapshot.get("updated", 0),
                    "updated_file_ids": snapshot.get("updated_file_ids", []),
                    "ready_cell_ids": snapshot.get("ready_cell_ids", []),
                    "update_errors": snapshot.get("update_errors", []),
                    "superseded": bool(snapshot.get("superseded")),
                    "source_scope": snapshot.get("source_scope", "all_ordered_sources"),
                    "source_cell_ids": snapshot.get("source_cell_ids", []),
                    "skipped_detached_source_ids": snapshot.get("skipped_detached_source_ids", []),
                    "skipped_adoption_sources": snapshot.get("skipped_adoption_sources", []),
                },
                started_at=datetime.fromisoformat(snapshot["started_at"]),
                finished_at=datetime.fromisoformat(
                    snapshot["completed_at"] or datetime.now(timezone.utc).isoformat()
                ),
            )
            db.commit()
    except Exception as exc:
        # Review L3: files updated early (Spec 132.3 P1) before the check
        # failed keep their follow-up: plots queued, updated Cells reported.
        try:
            db.rollback()
        except Exception:
            pass
        finish_refresh()
        queue_deferred_warmup()
        if updated_file_ids or update_errors:
            record_update_results()
        _update_source_check_job(
            job_id,
            status="failed",
            error=str(exc),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        snapshot = _source_check_job_snapshot(job_id)
        if snapshot and snapshot.get("background_job_id") is not None:
            background_jobs.update_job(
                snapshot["background_job_id"],
                status="failed",
                error=str(exc),
            )
    finally:
        if refresh.inputs:
            finish_refresh()
        _discard_check_copies(job_id)
        source_location.forget_recent_stats()
        db.close()


def _source_scope_subject(snapshot: dict) -> str:
    if snapshot.get("source_scope") == "tracked_tails":
        count = len(snapshot.get("source_cell_ids") or [])
        return f"current source for {count} cell{'s' if count != 1 else ''}"
    return f"all {snapshot.get('total', 0)} source file{'s' if snapshot.get('total', 0) != 1 else ''}"


def _current_cell_source_chain(db: Session, cell_id: int) -> list[TestFile]:
    cell = (
        db.query(Cell)
        .options(selectinload(Cell.tests).selectinload(Test.file_links))
        .filter(Cell.id == cell_id)
        .one_or_none()
    )
    return _ordered_cell_file_links(cell) if cell is not None else []


def _source_adoption_skip_reason(
    db: Session,
    source_job: dict,
    source_file: SourceFile,
    checked_signature: dict | None,
) -> tuple[str, str] | None:
    """Validate a monitored source before allowing a background update to adopt it."""
    cell_id = source_job.get("cell_id")
    chain = _current_cell_source_chain(db, cell_id) if cell_id is not None else []
    chain_file_ids = [link.file_id for link in chain]
    if source_file.id not in chain_file_ids:
        return "detached", "Source was detached from the Cell before update adoption"
    if not chain_file_ids or chain_file_ids[-1] != source_file.id:
        return "became_historical", "Source became historical before update adoption"
    if source_file.hash != source_job.get("captured_registered_hash", source_job.get("hash")):
        return "registered_identity_changed", "Registered source identity changed before update adoption"
    if source_file.path != source_job.get("path"):
        return "source_changed_again", "Source path changed after the monitored source state"
    if checked_signature is None:
        return "source_changed_again", "The monitored source has no stable physical signature"
    try:
        current_stat = Path(source_file.path).stat()
    except OSError:
        return "source_changed_again", "Source changed again or is no longer readable"
    if (current_stat.st_size, current_stat.st_mtime_ns) != (
        checked_signature.get("size"),
        checked_signature.get("mtime_ns"),
    ):
        return "source_changed_again", "Source changed again after the monitored stable state"
    if stat_cloud_only(current_stat) and not cloud_files.auto_download_enabled(db):
        # Spec 131 review round 3 (L4): the changed file is now an online-only
        # placeholder; adopting it would hash and parse it, a silent download.
        # It stays "changed" until it is downloaded or Download without asking is on.
        return "online_only", cloud_files.online_only_refusal_text(
            source_file.filename or Path(source_file.path).name, current_stat.st_size,
        )
    return None


def _record_source_adoption_skip(
    job_id: int,
    file_id: int,
    *,
    reason_code: str,
    message: str,
) -> None:
    _update_source_check_file(job_id, file_id, status="skipped", error=message)
    background_job_id = None
    with _source_check_job_lock:
        live = _source_check_jobs.get(job_id)
        if live is None:
            return
        background_job_id = live.get("background_job_id")
        live["update_completed"] += 1
        if reason_code == "detached" and file_id not in live["skipped_detached_source_ids"]:
            live["skipped_detached_source_ids"].append(file_id)
        live["skipped_adoption_sources"].append(
            {"file_id": file_id, "reason": reason_code, "message": message}
        )
    if background_job_id is not None:
        background_jobs.record_result(
            background_job_id,
            file_id,
            status="deferred",
            detail=message,
            error=message,
            counter=f"skipped_{reason_code}",
        )


def start_source_check_job(
    db: Session,
    cell_ids: list[int] | None = None,
    include_complete: bool = False,
    update_after_check: bool = False,
    *,
    scan_mode: Literal["checksum", "metadata"] = "checksum",
    batch_size: int = 100,
    stability_seconds: float = 5.0,
    trigger: Literal["manual", "tray", "scheduled"] = "manual",
    source_scope: SourceScope = "all_ordered_sources",
    low_impact: bool = True,
    retry_count: int = 0,
    retry_delay_seconds: int = 300,
    retry_deadline_at: str | None = None,
) -> dict:
    global _latest_source_check_job_id, _next_source_check_job_id
    contract = _source_check_contract(
        cell_ids=cell_ids,
        source_scope=source_scope,
        include_complete=include_complete,
        update_after_check=update_after_check,
        scan_mode=scan_mode,
        batch_size=batch_size,
        stability_seconds=stability_seconds,
        low_impact=low_impact,
        retry_count=retry_count,
        retry_delay_seconds=retry_delay_seconds,
        retry_deadline_at=retry_deadline_at,
    )
    with _source_check_job_lock:
        if _latest_source_check_job_id is not None:
            current = _source_check_jobs.get(_latest_source_check_job_id)
            if current and current["status"] == "running":
                if current.get("contract") == contract:
                    return deepcopy(current)

    params = dict(
        cell_ids=cell_ids,
        include_complete=include_complete,
        update_after_check=update_after_check,
        scan_mode=scan_mode,
        batch_size=batch_size,
        stability_seconds=stability_seconds,
        trigger=trigger,
        source_scope=source_scope,
        low_impact=low_impact,
        retry_count=retry_count,
        retry_delay_seconds=retry_delay_seconds,
        retry_deadline_at=retry_deadline_at,
        contract=contract,
    )
    if trigger != "scheduled":
        superseded_id = _request_scheduled_source_check_stop(params)
        if superseded_id is not None:
            return _start_after_scheduled_check_stops(superseded_id, params)
    return _launch_source_check_job(db, params)


def _start_after_scheduled_check_stops(superseded_id: int, params: dict) -> dict:
    """Spec 132.3 P3: register the new check now, run it once the scheduled one stopped."""
    global _latest_source_check_job_id, _next_source_check_job_id
    now = datetime.now(timezone.utc).isoformat()
    with _source_check_job_lock:
        job_id = _next_source_check_job_id
        _next_source_check_job_id += 1
        _source_check_jobs[job_id] = _source_check_record(
            job_id, [], params, now=now, background_job_id=None, worker_count=1,
            skipped_complete=0, source_cell_ids=[],
        )
        # Review L1: the files are counted once the automatic check stopped;
        # until then the app says it is waiting instead of "0 files".
        _source_check_jobs[job_id]["waiting_for_job_id"] = superseded_id
        _latest_source_check_job_id = job_id

    def wait_then_run() -> None:
        _wait_for_source_check_to_stop(superseded_id, SCHEDULED_STOP_WAIT_SECONDS)
        db = SessionLocal()
        try:
            _launch_source_check_job(db, params, job_id=job_id)
        except Exception as exc:
            _update_source_check_job(
                job_id, status="failed", error=str(exc),
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
        finally:
            db.close()

    _JobThread(target=wait_then_run, daemon=True, name=f"source-check-{job_id}").start()
    return _source_check_job_snapshot(job_id) or {}


def _launch_source_check_job(db: Session, params: dict, *, job_id: int | None = None) -> dict:
    """Build the file list from the library as it is now and run the check.

    With ``job_id`` (a registered check that waited) the record is filled in
    and the check runs on the calling thread; otherwise a new record and
    thread are created.
    """
    global _latest_source_check_job_id, _next_source_check_job_id
    cell_ids = params["cell_ids"]
    include_complete = params["include_complete"]
    update_after_check = params["update_after_check"]
    scan_mode = params["scan_mode"]
    batch_size = params["batch_size"]
    stability_seconds = params["stability_seconds"]
    trigger = params["trigger"]
    source_scope = params["source_scope"]
    low_impact = params["low_impact"]
    retry_count = params["retry_count"]
    retry_delay_seconds = params["retry_delay_seconds"]
    retry_deadline_at = params["retry_deadline_at"]
    waited = job_id is not None
    source_files, skipped_complete = _cell_source_files(
        db,
        cell_ids=cell_ids,
        include_complete=include_complete,
        source_scope=source_scope,
        scheduled=trigger == "scheduled",
    )
    source_cell_ids = sorted(
        {
            source_file.test_link.test.cell_id
            for source_file in source_files
            if source_file.test_link is not None and source_file.test_link.test is not None
        }
    )
    allow_online_only = cloud_files.auto_download_enabled(db)
    jobs = [
        {
            "id": sf.id,
            "path": sf.path,
            "hash": sf.hash,
            "allow_online_only": allow_online_only,
            "captured_registered_hash": sf.hash,
            "filename": sf.filename,
            "observed_size": sf.observed_size,
            "observed_mtime_ns": sf.observed_mtime_ns,
            "registered_size": sf.size,
            "location_status": sf.location_status,
            "cell_id": sf.test_link.test.cell_id if sf.test_link is not None else None,
            # Spec 131 B: rechecked to clear a stale offline mark only; a
            # complete Cell's source is never adopted by an automatic update.
            "recheck_only": _is_complete_cell_recheck(sf, include_complete, source_scope),
        }
        for sf in source_files
    ]
    if scan_mode == "checksum":
        # A previously failed update needs an actual checksum even if the
        # restored file has the original size and timestamp. Other sources
        # still benefit from the ordinary unchanged-file shortcut.
        failed = analysis_refresh.failed_inputs(db)
        for job in jobs:
            job["skip_unchanged"] = (job["cell_id"], job["id"], job["hash"]) not in failed
    if update_after_check and scan_mode == "checksum":
        # Spec 132.2 U1: a network source is hashed into a local copy, which
        # the update parses if the source changed; one read of the share.
        for job in jobs:
            job["stage_copy"] = not job["recheck_only"] and network_paths.is_network_path(job["path"])
    if scan_mode == "metadata":
        batch_size = max(1, min(int(batch_size), 5000))
        worker_count = max(1, min(len(jobs) or 1, batch_size, 16))
    else:
        worker_count = cell_source_check_worker_count(len(jobs))
    for job in jobs:
        if job.get("stage_copy"):
            job["staging_peers"] = worker_count
    now = datetime.now(timezone.utc).isoformat()
    scope_subject = (
        f"current source for {len(source_cell_ids)} cell{'s' if len(source_cell_ids) != 1 else ''}"
        if source_scope == "tracked_tails"
        else f"all {len(jobs)} source file{'s' if len(jobs) != 1 else ''}"
    )
    background_job_id = background_jobs.create_job(
        kind="source_check_update" if update_after_check else "source_check",
        title="Checking and updating sources" if update_after_check else "Checking sources",
        description=(
            f"Checking {scope_subject}"
            if scan_mode == "metadata"
            else f"Checking {scope_subject}"
        ),
        total=len(jobs),
        items=[{"id": source_job["id"], "label": source_job["filename"]} for source_job in jobs],
    )
    with _source_check_job_lock:
        if job_id is None:
            job_id = _next_source_check_job_id
            _next_source_check_job_id += 1
            started_at = now
        else:
            started_at = (_source_check_jobs.get(job_id) or {}).get("started_at") or now
        job = _source_check_record(
            job_id, jobs, params, now=started_at, background_job_id=background_job_id,
            worker_count=worker_count, skipped_complete=skipped_complete,
            source_cell_ids=source_cell_ids,
        )
        _source_check_jobs[job_id] = job
        _latest_source_check_job_id = job_id
        old_ids = sorted(_source_check_jobs)[:-20]
        for old_id in old_ids:
            _source_check_jobs.pop(old_id, None)

    run_args = (
            job_id,
            jobs,
            worker_count,
            scan_mode,
            batch_size,
            stability_seconds,
            low_impact,
            retry_count,
            retry_delay_seconds,
            retry_deadline_at,
    )
    if waited:
        _run_source_check_job(*run_args)
    else:
        _JobThread(
            target=_run_source_check_job,
            args=run_args,
            daemon=True,
            name=f"source-check-{job_id}",
        ).start()
    return _source_check_job_snapshot(job_id) or job



def _source_check_record(
    job_id: int,
    jobs: list[dict],
    params: dict,
    *,
    now: str,
    background_job_id: int | None,
    worker_count: int,
    skipped_complete: int,
    source_cell_ids: list[int],
) -> dict:
    """The live state of one source check job."""
    cell_ids = params["cell_ids"]
    source_scope = params["source_scope"]
    update_after_check = params["update_after_check"]
    scan_mode = params["scan_mode"]
    trigger = params["trigger"]
    batch_size = params["batch_size"]
    stability_seconds = params["stability_seconds"]
    low_impact = params["low_impact"]
    retry_count = params["retry_count"]
    retry_delay_seconds = params["retry_delay_seconds"]
    retry_deadline_at = params["retry_deadline_at"]
    contract = params["contract"]
    return {
        "id": job_id,
        "status": "running",
        "total": len(jobs),
        "completed": 0,
        "online": 0,
        "changed": 0,
        "offline": 0,
        "deferred": 0,
        "errors": 0,
        "online_only": 0,
        "hashed": 0,
        "skipped_complete": skipped_complete,
        "changed_file_ids": [],
        "changed_source_signatures": {},
        "requested_cell_ids": _normalised_source_check_cell_ids(cell_ids),
        "source_scope": source_scope,
        "source_cell_ids": source_cell_ids,
        "skipped_detached_source_ids": [],
        "skipped_adoption_sources": [],
        "workers": worker_count,
        "files": [
            {
                "file_id": source_job["id"],
                "filename": source_job["filename"],
                "status": "queued",
                "error": None,
            }
            for source_job in jobs
        ],
        "started_at": now,
        "completed_at": None,
        "error": None,
        "background_job_id": background_job_id,
        "phase": "checking",
        "update_after_check": update_after_check,
        "update_total": 0,
        "update_completed": 0,
        "updated": 0,
        "updated_file_ids": [],
        "ready_cell_ids": [],
        "update_errors": [],
        "scan_mode": scan_mode,
        "trigger": trigger,
        "batch_size": batch_size if scan_mode == "metadata" else None,
        "stability_seconds": stability_seconds if scan_mode == "metadata" else None,
        "low_impact": low_impact,
        "deferred_file_ids": [],
        "retry_count": retry_count,
        "retry_delay_seconds": retry_delay_seconds,
        "retry_deadline_at": retry_deadline_at,
        "contract": contract,
        "retry_attempt": 0,
        "retry_total": 0,
        "retry_completed": 0,
        "retry_next_at": None,
        "retries_stopped": None,
        "background_total": len(jobs),
    }


def check_cell_sources(
    db: Session,
    cell_ids: list[int] | None = None,
    include_complete: bool = False,
    executor_cls=ProcessPoolExecutor,
    max_workers: int | None = None,
) -> dict:
    started_at = datetime.now(timezone.utc)
    source_files, skipped_complete = _cell_source_files(
        db,
        cell_ids=cell_ids,
        include_complete=include_complete,
    )
    allow_online_only = cloud_files.auto_download_enabled(db)
    jobs = [
        {
            "id": sf.id,
            "path": sf.path,
            "hash": sf.hash,
            "observed_size": sf.observed_size,
            "observed_mtime_ns": sf.observed_mtime_ns,
            "registered_size": sf.size,
            "location_status": sf.location_status,
            "allow_online_only": allow_online_only,
        }
        for sf in source_files
    ]
    worker_count = cell_source_check_worker_count(len(jobs), max_workers=max_workers)
    if worker_count == 1:
        results = [_source_check_worker(job) for job in jobs]
    else:
        with _make_process_executor(executor_cls, worker_count) as executor:
            results = list(executor.map(_source_check_worker, jobs))

    by_id = {sf.id: sf for sf in source_files}
    counts = {"online": 0, "changed": 0, "offline": 0}
    changed_file_ids: list[int] = []
    for result in results:
        sf = by_id.get(result["id"])
        if sf is None:
            continue
        status = result["location_status"]
        if status == ONLINE_ONLY_CHECK_STATUS:
            # Spec 131 review M1: not read, so its status is left as it was.
            continue
        source_location.set_location_status(sf, status)
        if result.get("size") is not None:
            # Review round 2 (M1): keep the stored stat with the status it
            # was observed for, as the background checks do.
            sf.observed_size = result["size"]
            sf.observed_mtime_ns = result.get("mtime_ns")
        if status in counts:
            counts[status] += 1
        if status == "changed":
            changed_file_ids.append(sf.id)
    severity = "warning" if counts["changed"] or counts["offline"] else "info"
    record_activity(
        db,
        category="source",
        action="check_sources",
        message=(
            f"Checked {len(results)} source files: "
            f"{counts['changed']} changed, {counts['offline']} offline"
        ),
        severity=severity,
        details={
            "checked": len(results),
            "skipped_complete": skipped_complete,
            "changed": counts["changed"],
            "offline": counts["offline"],
            "online": counts["online"],
            "changed_file_ids": changed_file_ids,
        },
        started_at=started_at,
        finished_at=datetime.now(timezone.utc),
    )
    db.commit()
    return {
        "checked": len(results),
        "skipped_complete": skipped_complete,
        "changed": counts["changed"],
        "offline": counts["offline"],
        "online": counts["online"],
        "changed_file_ids": changed_file_ids,
    }


@router.post("/cells/status")
def set_cells_status(req: CellStatusRequest, db: Session = Depends(get_db)):
    unique_ids = list(dict.fromkeys(req.cell_ids))
    if not unique_ids:
        raise HTTPException(400, "No cells selected")
    updated = (
        db.query(Cell)
        .filter(Cell.id.in_(unique_ids), Cell.archived == False)  # noqa: E712
        .update({Cell.cycling_status: req.cycling_status}, synchronize_session="fetch")
    )
    record_activity(
        db,
        category="cell",
        action="set_status",
        message=f"Marked {updated} cells as {req.cycling_status}",
        details={"cell_ids": unique_ids, "cycling_status": req.cycling_status, "updated": updated},
    )
    db.commit()
    return {"updated": updated, "cycling_status": req.cycling_status}


@router.post("/cells/check-sources")
def check_cells_sources(req: CellSourceCheckRequest, db: Session = Depends(get_db)):
    return check_cell_sources(
        db,
        cell_ids=req.cell_ids,
        include_complete=req.include_complete,
    )


@router.post("/cells/check-sources/jobs")
def create_source_check_job(req: CellSourceCheckRequest, db: Session = Depends(get_db)):
    return start_source_check_job(
        db,
        cell_ids=req.cell_ids,
        include_complete=req.include_complete,
    )


@router.post("/cells/check-update-sources/jobs")
def create_source_check_update_job(
    db: Session = Depends(get_db),
    req: CellSourceCheckRequest | None = Body(default=None),
):
    request = req if isinstance(req, CellSourceCheckRequest) else None
    return start_source_check_job(
        db,
        cell_ids=request.cell_ids if request else None,
        include_complete=request.include_complete if request else False,
        update_after_check=True,
    )


@router.get("/source-check-jobs/latest")
def latest_source_check_job():
    with _source_check_job_lock:
        job_id = _latest_source_check_job_id
    return _source_check_job_snapshot(job_id) if job_id is not None else None


@router.get("/source-check-jobs/{job_id}")
def source_check_job(job_id: int):
    job = _source_check_job_snapshot(job_id)
    if job is None:
        raise HTTPException(404, "No such source-check job")
    return job


@router.post("/cells/update-changed-sources")
def update_changed_cell_sources(req: CellSourceUpdateRequest, db: Session = Depends(get_db)):
    source_files, skipped_complete = _cell_source_files(
        db,
        cell_ids=req.cell_ids,
        include_complete=req.include_complete,
        changed_only=True,
    )
    updated = []
    ready_cell_ids: set[int] = set()
    errors = []
    update_batch_key = uuid4().hex
    refresh = analysis_refresh.RefreshBatch()
    refresh.begin(db, [{"id": sf.id, "cell_id": sf.test_link.test.cell_id, "hash": sf.hash}
                       for sf in source_files if sf.test_link and sf.test_link.test])
    try:
        for sf in source_files:
            try:
                updated_sf = scanner.update_source_from_path(db, sf, update_batch_key=update_batch_key)
                if updated_sf.location_status != "online" or updated_sf.parse_status == "error":
                    raise ValueError("The source could not be updated. Check access and retry.")
                updated.append(updated_sf.id)
                if updated_sf.test_link and updated_sf.test_link.test:
                    ready_cell_ids.add(updated_sf.test_link.test.cell_id)
            except ValueError as exc:
                errors.append({"file_id": sf.id, "filename": sf.filename, "error": str(exc)})
    finally:
        refresh.finish(db, set(updated))
    record_activity(
        db,
        category="source",
        action="update_changed_sources",
        message=f"Updated {len(updated)} changed source files",
        severity="warning" if errors else "info",
        details={
            "updated_file_ids": updated,
            "ready_cell_ids": sorted(ready_cell_ids),
            "updated": len(updated),
            "skipped_complete": skipped_complete,
            "errors": errors,
        },
    )
    db.commit()
    return {
        "updated": len(updated),
        "updated_file_ids": updated,
        "ready_cell_ids": sorted(ready_cell_ids),
        "skipped_complete": skipped_complete,
        "errors": errors,
    }


@router.post("/cells/delete")
def delete_cells(req: CellDeleteRequest, db: Session = Depends(get_db)):
    result = delete_cells_from_library(db, req.cell_ids)
    if not result["deleted_cell_ids"] and result["missing_cell_ids"]:
        raise HTTPException(404, "No selected cells were found")
    cache_hashes_to_remove = result.pop("_cache_hashes_to_remove", [])
    record_activity(
        db,
        category="cell",
        action="delete_cells",
        message=f"Removed {len(result['deleted_cell_ids'])} cells from the database",
        severity="warning",
        details=result,
    )
    db.commit()
    cache_cleanup = start_source_cache_cleanup(cache_hashes_to_remove)
    return {"ok": True, **result, **cache_cleanup}


@router.delete("/cells/{cell_id}")
def delete_cell(cell_id: int, db: Session = Depends(get_db)):
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    result = delete_cell_from_library(db, cell)
    cache_hashes_to_remove = result.pop("_cache_hashes_to_remove", [])
    record_activity(
        db,
        category="cell",
        action="delete_cells",
        message="Removed 1 cell from the database",
        severity="warning",
        entity_type="cell",
        entity_id=cell_id,
        details=result,
    )
    db.commit()
    cache_cleanup = remove_deleted_source_caches(cache_hashes_to_remove)
    return {"ok": True, **result, **cache_cleanup}


class MetadataSet(BaseModel):
    """Bulk metadata set — supports table paste: rows of {cell (name or id), key: value...}."""

    updates: list[dict]  # [{cell_id | cell_name, values: {key: value}}]


@router.post("/cells/metadata")
def set_metadata(req: MetadataSet, db: Session = Depends(get_db)):
    applied, unknown = 0, []
    for upd in req.updates:
        cell = None
        if upd.get("cell_id") is not None:
            cell = db.get(Cell, upd["cell_id"])
        elif upd.get("cell_name"):
            cell = db.query(Cell).filter(Cell.name == str(upd["cell_name"]).strip()).first()
        if cell is None:
            unknown.append(upd.get("cell_name") or upd.get("cell_id"))
            continue
        for key, value in (upd.get("values") or {}).items():
            key = str(key).strip()
            if not key:
                continue
            row = (
                db.query(CellMetadata)
                .filter(CellMetadata.cell_id == cell.id, CellMetadata.key == key)
                .first()
            )
            if value is None or str(value).strip() == "":
                if row:
                    db.delete(row)
            elif row:
                row.value = str(value)
            else:
                db.add(CellMetadata(cell_id=cell.id, key=key, value=str(value)))
            applied += 1
    db.commit()
    return {"applied": applied, "unknown_cells": unknown}


@router.get("/metadata/keys")
def metadata_keys(db: Session = Depends(get_db)):
    rows = db.query(CellMetadata.key).distinct().all()
    return sorted(r[0] for r in rows)


class CellTagsSet(BaseModel):
    tags: list[str]


@router.put("/cells/{cell_id}/tags")
def set_cell_tags(cell_id: int, req: CellTagsSet, db: Session = Depends(get_db)):
    """Assign tags. Tags must already exist in the central registry
    (creating a tag is a deliberate act via POST /api/tags)."""
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    tags = db.query(Tag).filter(Tag.name.in_(req.tags)).all()
    if len(tags) != len(set(req.tags)):
        known = {t.name for t in tags}
        raise HTTPException(422, f"Unregistered tag(s): {sorted(set(req.tags) - known)}")
    db.query(CellTag).filter(CellTag.cell_id == cell_id).delete()
    for t in tags:
        db.add(CellTag(cell_id=cell_id, tag_id=t.id))
    db.commit()
    return cell_dict(db, cell)


@router.get("/cells/{cell_id}/voltage-preview")
def cell_voltage_preview(cell_id: int, db: Session = Depends(get_db)):
    """Bounded recorded curves remain available without complete cycles."""
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    from .files import _build_continuation_preview
    _hashes, files = analysis_svc.cell_ordered_hashes(db, cell)
    refs = analysis_svc.current_source_refs(files)
    result = _build_continuation_preview([
        {"source_key": str(source.id), "hash": source.hash,
         "parser_version": ref.parser_version, "filename": source.filename}
        for source, ref in zip(files, refs)
    ], quantity="voltage")
    complete_cycles, _segments, missing = stitch.stitch_cycles(refs, CALC_VERSION)
    # Display-only storage labels/acquisition segments are not full cycles.
    result["cycle_count"] = None if missing else len(complete_cycles)
    return result


@router.get("/cells/{cell_id}/cycles")
def cell_cycles(cell_id: int, db: Session = Depends(get_db)):
    """Stitched per-cycle record for one cell at CURRENT versions
    (parse-on-demand so a cell is plottable seconds after registration)."""
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    hashes, files = analysis_svc.cell_ordered_hashes(db, cell)
    metadata_only_sources = [
        {
            "source_file_id": source.id,
            "filename": source.filename,
            "warning": parsing.source_record_capability(source)["warning"],
        }
        for source in files
        if parsing.source_record_metadata_only(source)
    ]
    if metadata_only_sources:
        return {
            "columns": [],
            "rows": [],
            "segments": [],
            "missing": [],
            "capability": {
                "status": "metadata_only",
                "metadata_only": True,
                "canonical_cycling": False,
                "message": (
                    "Cycle data is unavailable because one or more selected sources are metadata-only."
                ),
                "sources": metadata_only_sources,
            },
        }

    from ..services import scanner

    for f in files:
        if f.parse_status in ("unparsed", "error") and analysis_svc.request_reparse_allowed(f):
            scanner.parse_file(db, f)
    refs = analysis_svc.current_source_refs(files)
    stitched, segments, missing = stitch.stitch_cycles(refs, CALC_VERSION)
    if stitched.empty:
        return {"columns": [], "rows": [], "segments": segments, "missing": missing}
    stitched = stitched.replace({np.nan: None}).drop(columns=["start_timestamp"], errors="ignore")
    return {
        "columns": list(stitched.columns),
        "rows": stitched.to_dict("records"),
        "segments": segments,
        "missing": missing,
    }


class TestUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


@router.patch("/tests/{test_id}")
def update_test(test_id: int, req: TestUpdate, db: Session = Depends(get_db)):
    test = db.get(Test, test_id)
    if test is None:
        raise HTTPException(404, "No such test")
    if req.name is not None:
        test.name = req.name.strip()
    if req.description is not None:
        test.description = req.description
    db.commit()
    return {"ok": True}


@router.delete("/tests/{test_id}")
def delete_test(test_id: int, db: Session = Depends(get_db)):
    test = db.get(Test, test_id)
    if test is None:
        raise HTTPException(404, "No such test")
    db.delete(test)  # files become unregistered again (links cascade)
    db.commit()
    return {"ok": True}
