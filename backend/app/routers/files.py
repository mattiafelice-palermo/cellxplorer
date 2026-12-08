"""Source files: inbox, scanning, preview, registration into Test→Cell."""
from __future__ import annotations

import logging
import os
import stat as stat_module
import re
import threading
import contextvars
import functools
import shutil
import uuid
import json
import hashlib
import time
from types import SimpleNamespace
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed, wait
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from ..services.process_priority import apply_background_thread_priority, process_pool_executor
from ..services import cloud_files
from ..services import source_location
from ..services.cloud_files import path_cloud_only, stat_cloud_only
from ..services.source_registration import cell_owned_sources
from ..services import import_inspection
from ..services import import_file_hints
from ..services import header_io
from ..services import network_paths
from ..services.source_paths import (
    ParentFolderResolver,
    display_source_path,
    preview_source_io_path,
    resolved_source_io_path,
    source_io_path,
)
from ..services.source_extensions import MACCOR_CHANNEL_FORMAT, extension_key, source_suffix

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, object_session

from ..config import CALC_VERSION, IMPORT_DIR
from ..db import SessionLocal, get_db
from ..models import (
    Cell,
    CellFolderWatch,
    CellMetadata,
    CellTag,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    GroupCell,
    ProjectCell,
    ReplicateGroup,
    ReplicateGroupCell,
    ImportSubmission,
    SourceFile,
    AppSetting,
    Test,
    TestFile,
)
from ..services import background_jobs
from ..services.activity_log import record_activity
from ..services.lazy_module import LazyModule
from ..services.windows_known_folders import known_user_folders


def _load_numpy():
    import numpy

    return numpy


def _load_pandas():
    import pandas

    return pandas


def _load_cache():
    from ..services import cache as module

    return module


def _load_calc():
    from ..services import calc as module

    return module


def _load_parsing():
    from ..services import parsing as module

    return module


def _load_scanner():
    from ..services import scanner as module

    return module


def _load_continuations():
    from ..services import continuations as module

    return module


def _load_stitch():
    from ..services import stitch as module

    return module


def _load_continuation_preview():
    from ..services import continuation_preview as module

    return module


def _load_fast_neware():
    from ..services import fast_neware as module

    return module


def _load_neware_excel():
    from ..services import neware_excel as module

    return module


def _load_cell_folder_watch():
    from ..services import cell_folder_watch as module

    return module


def _load_analysis_usage():
    from ..services import analysis_usage as module

    return module


def _load_cache_maintenance():
    from ..services import cache_maintenance as module

    return module


np = LazyModule(_load_numpy)
pd = LazyModule(_load_pandas)
cache = LazyModule(_load_cache)
calc = LazyModule(_load_calc)
parsing = LazyModule(_load_parsing)
scanner = LazyModule(_load_scanner)
continuations = LazyModule(_load_continuations)
stitch = LazyModule(_load_stitch)
continuation_preview = LazyModule(_load_continuation_preview)
fast_neware = LazyModule(_load_fast_neware)
cell_folder_watch = LazyModule(_load_cell_folder_watch)
analysis_usage = LazyModule(_load_analysis_usage)
cache_maintenance = LazyModule(_load_cache_maintenance)

_quick_preview_ready = threading.Event()
_quick_preview_warm_lock = threading.Lock()
_QUICK_EXCEL_PREVIEW_CACHE_LIMIT = 8
_quick_excel_preview_cache: OrderedDict[tuple[object, ...], dict[str, dict]] = OrderedDict()
_quick_excel_preview_cache_lock = threading.Lock()
_quick_excel_preview_inflight: dict[tuple[object, ...], threading.Event] = {}


def warm_quick_preview_dependencies() -> None:
    """Share startup preparation with a click arriving while it is running."""
    if _quick_preview_ready.is_set():
        return
    with _quick_preview_warm_lock:
        if _quick_preview_ready.is_set():
            return
        _load_fast_neware()
        _load_continuation_preview()
        _load_neware_excel()
        _quick_preview_ready.set()

router = APIRouter(prefix="/api", tags=["files"])

logger = logging.getLogger(__name__)


def import_filename_allowed(filename: str) -> bool:
    return parsing.source_filename_allowed(filename)


def _clean_filename(filename: str) -> str:
    name = Path(filename or "cell.ndax").name
    return re.sub(r"[^A-Za-z0-9_. -]", "_", name).strip() or "cell.ndax"


def resolve_import_staged_path(staged_name: str) -> Path:
    candidate = (IMPORT_DIR / staged_name).resolve()
    root = IMPORT_DIR.resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("Invalid staged file")
    return candidate


def resolve_import_source_path(staged_name: str, source_path: str | None = None) -> Path:
    if source_path:
        return resolved_source_io_path(source_path)
    return resolve_import_staged_path(staged_name)


def _resolve_stage_a_source(
    source_draft,
    resolver: "ParentFolderResolver | None",
) -> tuple[Path, os.stat_result | None]:
    """Stage A's source path and, from a folder resolver (Spec 128.2 P1), its stat."""
    try:
        if resolver is not None and source_draft.source_path:
            return resolver.resolve(source_draft.source_path)
        return resolve_import_source_path(source_draft.staged_name, source_draft.source_path), None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _continuation_read_path(draft) -> Path:
    if draft.source_path and draft.inspection:
        return preview_source_io_path(draft.source_path)
    return resolve_import_source_path(draft.staged_name, draft.source_path)


def _import_file_stat(path: Path) -> header_io.Fingerprint | os.stat_result:
    try:
        return header_io.path_fingerprint(path)
    except header_io.UnsafeSourceError:
        # Reparse points still follow the ordinary source-file contract.
        return path.stat()


def _continuation_header(path: Path, fingerprint: parsing.SourceFingerprint | None, read_mode: str) -> dict:
    """The inspection cache already contains the validated, reader-specific header."""
    meta = None
    if fingerprint is not None:
        meta = import_inspection.cached_header_metadata(
            fingerprint.hash, fingerprint.size, fingerprint.mtime_ns,
            **({"read_mode": read_mode} if read_mode != "safe" else {}),
        )
    fresh = meta is None
    if fresh:
        meta = parsing.metadata_for_read_mode(path, parsing.read_header_metadata(path), read_mode)
    parsing.ensure_supported_source_metadata(path, meta)
    if fresh and fingerprint is not None:
        import_inspection.remember_header_metadata(fingerprint.hash, fingerprint.size, fingerprint.mtime_ns, meta)
    return meta


def _inspect_import_path(
    path: Path,
    db: Session,
    staged_name: str | None = None,
    expose_source_path: bool = True,
    match_rows: list[SourceFile] | None = None,
    inspected: import_inspection.FileInspection | None = None,
    match_snapshot: import_inspection.ImportIdentitySnapshot | None = None,
    read_mode: str = "safe",
) -> dict:
    if inspected is None:
        try:
            inspected = import_inspection.inspect_file(str(path), read_mode=read_mode) if read_mode != "safe" else import_inspection.inspect_file(str(path))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    original = _clean_filename(inspected.filename)
    file_hash = inspected.hash
    selected_path = str(path)
    path = source_io_path(path)
    meta = inspected.metadata
    if read_mode != parsing.source_read_mode(meta):
        meta = parsing.metadata_for_read_mode(path, meta, read_mode)
    if (mass := parsing.characteristic_mass_mg(meta)) is not None:
        meta = {**meta, "active_mass_mg": mass}
    preview_meta = _metadata_preview(meta)
    metadata_only = parsing.source_metadata_only(meta)
    canonical_cycling_pending = parsing.source_metadata_cycling_pending(meta)
    mpr_facts = {}
    if inspected.ext == "mpr":
        mpr_facts = dict(inspected.measurement_times) if inspected.measurement_times is not None else parsing.staged_mpr_measurements(path, meta)
        mpr_facts["recorded_masses"] = parsing.recorded_biologic_masses(meta)
    metadata_facts = _bounded_staged_metadata_fields(
        {
            "barcode": _bounded_staged_text_or_none(meta.get("barcode")),
            "remarks": _bounded_staged_text_or_none(meta.get("remarks")),
            "device_info": _bounded_staged_text_or_none(meta.get("device_info")),
            "channel": _bounded_staged_text_or_none(meta.get("channel")),
            "start_time": _bounded_staged_text_or_none(meta.get("start_time")),
            **mpr_facts,
            **{key: meta[key] for key in ("maccor_scap", "maccor_mass_from_scap") if meta.get(key) is not None},
            "active_mass_mg": meta.get("active_mass_mg"),
            "nominal_capacity_mah": meta.get("nominal_capacity_mah"),
            "nda_version": _bounded_staged_text_or_none(meta.get("nda_version")),
            "source_format": _bounded_staged_text_or_none(meta.get("source_format")),
            "technique": _bounded_staged_text_or_none(meta.get("technique")),
            "software_version": _bounded_staged_text_or_none(meta.get("software_version")),
            "reference_electrode": _bounded_staged_text_or_none(meta.get("reference_electrode")),
            "capability_warning": (
                _bounded_staged_text_or_none(parsing.source_metadata_only_message(meta))
                if metadata_only
                else _bounded_staged_text_or_none(
                    parsing.source_metadata_only_message(meta)
                )
                if canonical_cycling_pending
                else None
            ),
            "metadata": preview_meta,
            "raw_metadata": _raw_metadata_preview(meta.get("raw") or {}),
            "metadata_error": _bounded_staged_text_or_none(
                meta.get("error_message") or meta.get("error")
            ),
            "voltage_capabilities": _bounded_voltage_capabilities(meta),
            "protocol_capabilities": _bounded_bool_map(meta.get("capabilities")),
            "protocol_warnings": _bounded_warnings(meta.get("protocol_warnings")),
        }
    )
    return {
        "staged_name": staged_name or f"path:{uuid.uuid4().hex}",
        "source_path": selected_path if expose_source_path else None,
        "filename": original,
        "size": inspected.size,
        "ext": inspected.ext,
        "hash": file_hash,
        **metadata_facts,
        "read_mode": read_mode,
        "exploratory": False,
        "scientific_interpretation": "pending" if read_mode == "permissive" else None,
        "parser_version": parsing.current_parser_identity_for_extension(inspected.ext, read_mode=read_mode, header_meta=meta),
        "canonical_cycling": not metadata_only and not canonical_cycling_pending,
        "canonical_cycling_pending": canonical_cycling_pending,
        "metadata_only": metadata_only,
        "import_match": (
            import_inspection.match_import(match_snapshot, file_hash, original, meta)
            if match_snapshot is not None
            else import_match_info(db, file_hash, original, meta, rows=match_rows)
        ),
        "inspection": {
            **({"read_mode": read_mode} if read_mode != "safe" else {}),
            "hash": file_hash,
            "size": inspected.size,
            # JSON numbers cannot represent Windows nanosecond timestamps
            # exactly in JavaScript; keep this fingerprint lossless.
            "mtime_ns": str(inspected.mtime_ns),
            # The parsed header is deliberately NOT returned here. Inspection
            # already stored it server-side under this exact fingerprint, so
            # sending it would ship ~56 KB per file to the browser only to have
            # the browser post the same bytes back at registration — ~58 MB in
            # each direction for a 1,000-file import.
        },
        "capacity_preview": None,
        "preview_error": None,
    }


_STAGED_PREVIEW_MAX_KEY_CHARS = 128
_STAGED_PREVIEW_MAX_VALUE_CHARS = 512
_STAGED_PREVIEW_MAX_BYTES = 16 * 1024
_STAGED_METADATA_FACTS_MAX_BYTES = 32 * 1024


def _bounded_staged_text_or_none(value: object) -> str | None:
    if value is None:
        return None
    return _bounded_preview_text(value, _STAGED_PREVIEW_MAX_VALUE_CHARS)


def _bounded_preview_text(value: object, limit: int) -> str:
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    suffix = "..."
    return text[: max(0, limit - len(suffix))] + suffix


def _bounded_preview_mapping(
    values: list[tuple[object, object]],
    *,
    max_items: int | None = None,
    max_bytes: int = _STAGED_PREVIEW_MAX_BYTES,
) -> dict[str, str]:
    """Bound both scalar size and total JSON size of staged preview facts."""

    result: dict[str, str] = {}
    serialized_bytes = 2  # the enclosing JSON object
    for key, value in values:
        if max_items is not None and len(result) >= max_items:
            break
        key_text = _bounded_preview_text(key, _STAGED_PREVIEW_MAX_KEY_CHARS)
        value_text = _bounded_preview_text(value, _STAGED_PREVIEW_MAX_VALUE_CHARS)
        candidate_bytes = len(
            json.dumps(
                {key_text: value_text},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if serialized_bytes + candidate_bytes > max_bytes:
            break
        result[key_text] = value_text
        serialized_bytes += candidate_bytes
    return result


def _bounded_staged_metadata_fields(
    fields: dict[str, object],
    *,
    max_bytes: int = _STAGED_METADATA_FACTS_MAX_BYTES,
) -> dict[str, object]:
    """Keep the complete staged metadata-fact bundle within one byte budget."""

    result: dict[str, object] = {
        key: dict(value) if isinstance(value, dict) else list(value) if isinstance(value, list) else value
        for key, value in fields.items()
    }

    def encoded_size() -> int:
        return len(
            json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str).encode(
                "utf-8"
            )
        )

    # Drop the least important tail entries first. Every nested source fact
    # has already received a scalar bound; this second pass protects the full
    # response when many otherwise-valid header keys are present together.
    while encoded_size() > max_bytes:
        changed = False
        for key in ("raw_metadata", "metadata", "protocol_capabilities"):
            value = result.get(key)
            if isinstance(value, dict) and value:
                value.pop(next(reversed(value)))
                changed = True
                break
        if changed:
            continue
        warnings = result.get("protocol_warnings")
        if isinstance(warnings, list) and warnings:
            warnings.pop()
            continue
        voltage = result.get("voltage_capabilities")
        if isinstance(voltage, dict) and voltage:
            voltage.pop(next(reversed(voltage)))
            continue
        for key, value in result.items():
            if isinstance(value, str) and len(value) > 64:
                result[key] = _bounded_preview_text(value, max(64, len(value) // 2))
                changed = True
                break
        if changed:
            continue
        # The known adapter fields are JSON scalars. If an unexpected scalar
        # is still consuming the budget, omit that optional fact rather than
        # allowing one malformed header value to defeat the aggregate bound.
        for key in ("remarks", "device_info", "barcode", "channel", "start_time"):
            if result.get(key) is not None:
                result[key] = None
                changed = True
                break
        if not changed:
            break
    return result


def _metadata_preview(meta: dict) -> dict[str, str]:
    fields = {
        "start_step_id": meta.get("start_step_id"),
        "part_number": meta.get("part_number"),
        "builder": meta.get("builder"),
        "barcode": meta.get("barcode"),
        "channel": meta.get("channel"),
        "device_info": meta.get("device_info"),
        "start_time": meta.get("start_time"),
        "active_material_mg": meta.get("active_mass_mg"),
        "nominal_capacity_mah": meta.get("nominal_capacity_mah"),
        "charge_cutoff_v": meta.get("charge_cutoff_v"),
        "discharge_cutoff_v": meta.get("discharge_cutoff_v"),
        "protection_voltage_upper_v": meta.get("protection_voltage_upper_v"),
        "protection_voltage_lower_v": meta.get("protection_voltage_lower_v"),
        "record_interval_s": meta.get("record_interval_s"),
        "nda_version": meta.get("nda_version"),
        "source_format": meta.get("source_format"),
        "technique": meta.get("technique"),
        "software_version": meta.get("software_version"),
        "reference_electrode": meta.get("reference_electrode"),
        "voltage_capabilities": _voltage_capability_label(meta),
        "protocol_capabilities": _protocol_capability_label(meta),
        "protocol_warnings": "; ".join(_bounded_warnings(meta.get("protocol_warnings"))),
        "cycling_support": (
            "Metadata only; canonical cycling rows are unavailable"
            if parsing.source_metadata_only(meta)
            else "Canonical cycling rows pending decoded verification"
            if parsing.source_metadata_cycling_pending(meta)
            else "Canonical cycling rows available"
        ),
        "remarks": meta.get("remarks"),
    }
    return _bounded_preview_mapping(
        [(key, value) for key, value in fields.items() if value not in (None, "")]
    )


def _raw_metadata_preview(raw: dict, limit: int = 80) -> dict[str, str]:
    """Return only small scalar/raw-header facts for the staged response.

    BioLogic ``raw`` also owns the complete decoded settings and LOG payloads
    for server-side persistence. Those nested documents must never be copied
    into a 1,000-file browser response.
    """
    excluded = {
        "settings",
        "log",
        "protocol",
        "_cellxplorer_voltage_capabilities",
        "_cellxplorer_declared_protocol",
    }
    candidates: list[tuple[object, object]] = []
    for key, value in (raw or {}).items():
        key_string = str(key)
        if key_string in excluded:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            candidates.append((key_string, value))
        elif key_string == "modules" and isinstance(value, (list, tuple)):
            candidates.append(("modules.count", len(value)))
        elif key_string == "data" and isinstance(value, dict):
            for name in ("n_datapoints", "n_columns", "record_stride", "record_itemsize"):
                if name in value and len(candidates) < limit:
                    candidates.append((f"data.{name}", value[name]))
        if len(candidates) >= limit:
            break
    return _bounded_preview_mapping(candidates, max_items=limit)


def _bounded_bool_map(value: object, limit: int = 24) -> dict[str, bool]:
    if not isinstance(value, dict):
        return {}
    candidates: list[tuple[object, object]] = []
    for key, item in list(value.items())[:limit]:
        if isinstance(item, bool):
            candidates.append(
                (_bounded_preview_text(key, _STAGED_PREVIEW_MAX_KEY_CHARS), bool(item))
            )
    result: dict[str, bool] = {}
    for key, item in candidates:
        if len(result) >= limit:
            break
        result[str(key)] = bool(item)
        if len(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ) > _STAGED_PREVIEW_MAX_BYTES:
            result.pop(str(key), None)
            break
    return result


def _bounded_warnings(value: object, limit: int = 8) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [
        _bounded_preview_text(item, 240)
        for item in value[:limit]
        if str(item).strip()
    ]


def _bounded_voltage_capabilities(meta: dict) -> dict:
    value = meta.get("voltage_capabilities")
    if not isinstance(value, dict):
        return {}
    capabilities = _bounded_bool_map(value.get("capabilities"), limit=8)
    roles = value.get("voltage_roles")
    bounded_roles = {}
    if isinstance(roles, dict):
        bounded_roles = {
            _bounded_preview_text(key, _STAGED_PREVIEW_MAX_KEY_CHARS): _bounded_preview_text(item, _STAGED_PREVIEW_MAX_VALUE_CHARS)
            for key, item in list(roles.items())[:8]
            if item is not None
        }
    result = {"capabilities": capabilities, "voltage_roles": bounded_roles}
    for key in ("reference_electrode", "voltage_v_origin", "voltage_v_derived"):
        if key in value and value[key] is not None:
            item = value[key]
            result[key] = (
                _bounded_preview_text(item, _STAGED_PREVIEW_MAX_VALUE_CHARS)
                if isinstance(item, str)
                else item
            )
    if len(
        json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    ) > _STAGED_PREVIEW_MAX_BYTES:
        result["voltage_roles"] = {}
    return result


def _voltage_capability_label(meta: dict) -> str | None:
    value = meta.get("voltage_capabilities")
    capabilities = value.get("capabilities") if isinstance(value, dict) else None
    if not isinstance(capabilities, dict):
        return None
    if capabilities.get("working_potential") and capabilities.get("counter_potential"):
        return "Working and counter potentials available"
    if capabilities.get("working_potential"):
        return "Working potential available"
    return "Primary voltage only"


def _protocol_capability_label(meta: dict) -> str | None:
    capabilities = _bounded_bool_map(meta.get("capabilities"))
    enabled = [key for key, value in capabilities.items() if value]
    return ", ".join(enabled) if enabled else None


def cell_metadata_from_header(meta: dict, draft_metadata: dict[str, str] | None = None) -> dict[str, str]:
    """Cell-level metadata only: the curated header summary plus user entries.

    The complete parsed header is **not** expanded into `CellMetadata` rows. It
    already lives once per source in `SourceFile.header_meta`, which is both the
    correct owner (a header describes one physical file, not the Cell) and the
    only copy a bounded read path needs. Expanding it here cost ~977 extra rows
    per Cell inside the Stage B write transaction — 395 s and 3.5 GB for a
    1,000-file import — which is what kept imported Cells invisible until the
    whole batch finished.
    """
    metadata: dict[str, str] = {}
    metadata.update(_metadata_preview(meta))
    for key, value in (draft_metadata or {}).items():
        k = key.strip()
        v = str(value).strip()
        if k and v:
            metadata[k] = v
    # The import form echoes the preview. Keep an inferred SCap mass on the
    # source so a later change to its header also changes the Cell default.
    if meta.get("maccor_mass_from_scap") and metadata.get("active_material_mg") == str(meta["active_mass_mg"]):
        del metadata["active_material_mg"]
    return metadata


def _source_file_match_payload(sf: SourceFile, kind: str, matched_on: list[str]) -> dict:
    link = sf.test_link
    registered = link is not None and not link.test.cell.archived
    return {
        "kind": kind,
        "matched_on": matched_on,
        "source_file_id": sf.id,
        "filename": sf.filename,
        "path": sf.path,
        "hash": sf.hash,
        "cell_id": link.test.cell_id if link else None,
        "cell_name": link.test.cell.name if link else None,
        "test_id": link.test_id if link else None,
        "test_name": link.test.name if link else None,
        "registered": registered,
        "location_status": sf.location_status,
        "parse_status": sf.parse_status,
    }


def _norm(value) -> str:
    return str(value or "").strip().lower()


def import_match_info(
    db: Session,
    file_hash: str,
    filename: str,
    meta: dict,
    rows: list[SourceFile] | None = None,
) -> dict | None:
    """Detect exact duplicate imports and likely updated/extended files.

    Exact identity is the SHA-256 content hash. Soft identity intentionally
    requires multiple weak signals so a shared channel or generic filename does
    not create a noisy warning on its own.
    """
    if rows is None:
        rows = db.query(SourceFile).all()
    for sf in rows:
        if sf.hash == file_hash:
            if sf.test_link is not None and sf.test_link.test.cell.archived:
                return None
            return _source_file_match_payload(sf, "exact_duplicate", ["hash"])

    filename_norm = _norm(Path(filename).name)
    meta_fields = {
        "barcode": _norm(meta.get("barcode")),
        "channel": _norm(meta.get("channel")),
        "start_time": _norm(meta.get("start_time")),
        "remarks": _norm(meta.get("remarks")),
    }
    best: tuple[int, SourceFile, list[str]] | None = None
    for sf in rows:
        matched_on = []
        if filename_norm and filename_norm == _norm(sf.filename):
            matched_on.append("filename")
        for key, value in meta_fields.items():
            if value and value == _norm(getattr(sf, key, None)):
                matched_on.append(key)

        # Strong enough to be useful without being chatty: either a filename
        # plus one metadata match, or at least three metadata-only matches.
        if ("filename" in matched_on and len(matched_on) >= 2) or len(matched_on) >= 3:
            score = len(matched_on)
            if best is None or score > best[0]:
                best = (score, sf, matched_on)
    if best is None:
        return None
    _, sf, matched_on = best
    return _source_file_match_payload(sf, "possible_update", matched_on)


def remove_archived_cell_blocking_source(db: Session, sf: SourceFile) -> None:
    link = sf.test_link
    if link is None or not link.test.cell.archived:
        return
    cell = link.test.cell
    cell_id = cell.id
    group_ids = [
        row[0]
        for row in db.query(ReplicateGroupCell.group_id)
        .filter(ReplicateGroupCell.cell_id == cell_id)
        .all()
    ]
    db.query(FolderCell).filter(FolderCell.cell_id == cell_id).delete(synchronize_session=False)
    db.query(ProjectCell).filter(ProjectCell.cell_id == cell_id).delete(synchronize_session=False)
    db.query(GroupCell).filter(GroupCell.cell_id == cell_id).delete(synchronize_session=False)
    db.query(ReplicateGroupCell).filter(ReplicateGroupCell.cell_id == cell_id).delete(
        synchronize_session=False
    )
    db.query(CellTag).filter(CellTag.cell_id == cell_id).delete(synchronize_session=False)
    db.query(CellMetadata).filter(CellMetadata.cell_id == cell_id).delete(synchronize_session=False)
    test_ids = [row[0] for row in db.query(Test.id).filter(Test.cell_id == cell_id).all()]
    if test_ids:
        db.query(TestFile).filter(TestFile.test_id.in_(test_ids)).delete(synchronize_session=False)
        db.query(Test).filter(Test.id.in_(test_ids)).delete(synchronize_session=False)
    db.delete(cell)
    for group_id in set(group_ids):
        n_cells = (
            db.query(ReplicateGroupCell)
            .filter(ReplicateGroupCell.group_id == group_id)
            .count()
        )
        if n_cells == 0:
            db.query(FolderReplicateGroup).filter(
                FolderReplicateGroup.group_id == group_id
            ).delete(synchronize_session=False)
            group = db.get(ReplicateGroup, group_id)
            if group is not None:
                db.delete(group)
    db.flush()


def _sample_preview_rows(rows, max_points: int | None):
    if max_points is None or max_points <= 0 or len(rows) <= max_points:
        return rows
    if max_points == 1:
        return rows.iloc[[0]]
    last = len(rows) - 1
    positions = sorted({round(index * last / (max_points - 1)) for index in range(max_points)})
    return rows.iloc[positions]


def _capacity_quantity_and_label(cycles, quantity: str | None = None) -> tuple[str, str]:
    """Resolve the ordinary capacity-preview quantity without materializing points."""

    selected = quantity
    if selected is None:
        selected = "discharge_capacity_mah"
        if not cycles.empty and "cycle" in cycles.columns and selected not in cycles.columns:
            selected = "charge_capacity_mah"
    if selected == "discharge_capacity_mah":
        return selected, "Discharge capacity (mAh)"
    if selected == "charge_capacity_mah":
        return selected, "Charge capacity (mAh)"
    return selected, "Capacity (mAh)"


def capacity_preview_from_cycles(
    cycles,
    *,
    max_points: int | None = None,
    quantity: str | None = None,
) -> dict:
    quantity, label = _capacity_quantity_and_label(cycles, quantity)
    if cycles.empty or "cycle" not in cycles.columns:
        return {"x": [], "y": [], "quantity": quantity, "label": label}
    if quantity not in cycles.columns:
        return {"x": [], "y": [], "quantity": quantity, "label": "Capacity (mAh)"}
    rows = _sample_preview_rows(cycles[["cycle", quantity]].dropna(), max_points)
    return {
        "x": [int(v) for v in rows["cycle"]],
        "y": [float(v) for v in rows[quantity]],
        "quantity": quantity,
        "label": label,
    }


def capacity_efficiency_preview_from_cycles(cycles, *, max_points: int | None = None) -> dict[str, list]:
    """Return bounded cycle/CE points from the authoritative cycle summary."""

    required = {"cycle", "coulombic_efficiency_pct"}
    if cycles.empty or not required.issubset(cycles.columns):
        return {"x": [], "y": []}
    rows = cycles[["cycle", "coulombic_efficiency_pct"]].copy()
    rows["cycle"] = pd.to_numeric(rows["cycle"], errors="coerce")
    rows["coulombic_efficiency_pct"] = pd.to_numeric(
        rows["coulombic_efficiency_pct"], errors="coerce"
    )
    rows = rows.dropna()
    rows = rows[
        np.isfinite(rows["cycle"])
        & np.isfinite(rows["coulombic_efficiency_pct"])
    ]
    if max_points is not None and max_points > 0 and len(rows) > max_points:
        sampled = _sample_preview_rows(rows, max_points)
        # Keep the true extrema in the preview so the padded CE axis remains
        # faithful even when a long sequence is downsampled for display.
        extrema = rows.loc[[
            rows["coulombic_efficiency_pct"].idxmin(),
            rows["coulombic_efficiency_pct"].idxmax(),
        ]]
        rows = pd.concat([sampled, extrema]).drop_duplicates(subset=["cycle"]).sort_values("cycle")
    else:
        rows = _sample_preview_rows(rows, max_points)
    return {
        "x": [int(value) for value in rows["cycle"]],
        "y": [float(value) for value in rows["coulombic_efficiency_pct"]],
    }


def build_capacity_preview(
    path: Path,
    file_hash: str | None = None,
    expected_size: int | None = None,
    expected_mtime_ns: int | None = None,
    read_mode: str = "safe",
) -> tuple[dict | None, str | None]:
    """Preview via the versioned cache: one parse per file content, ever.
    The preview responds as soon as the parse finishes; the Parquet caches
    are written behind it on a background thread, so the import confirm
    (and any later work on this file) reuses them instead of re-parsing."""
    try:
        expected_fingerprint = None
        if file_hash and expected_size is not None and expected_mtime_ns is not None:
            expected_fingerprint = parsing.SourceFingerprint(
                file_hash.casefold(), int(expected_size), int(expected_mtime_ns)
            )
        verified_hash = file_hash or parsing.capture_source_fingerprint(path).hash
        if path.suffix.casefold() == ".mpr":
            metadata = import_inspection.cached_header_metadata(
                verified_hash,
                int(expected_size) if expected_size is not None else path.stat().st_size,
                int(expected_mtime_ns) if expected_mtime_ns is not None else path.stat().st_mtime_ns,
            )
            if metadata is None:
                metadata = parsing.read_header_metadata(path)
            metadata = parsing.metadata_for_read_mode(path, metadata, read_mode)
            parsing.ensure_supported_source_metadata(path, metadata)
            if parsing.source_metadata_only(metadata):
                return None, parsing.source_metadata_only_message(metadata)
        cache_kwargs = (
            {"expected_fingerprint": expected_fingerprint}
            if expected_fingerprint is not None
            else {}
        )
        if read_mode != "safe":
            cache_kwargs["read_mode"] = read_mode
        cycles = cache.build_write_behind(verified_hash, path, **cache_kwargs)
        if cycles is None:
            raise RuntimeError("cycle cache could not be built")
        return capacity_preview_from_cycles(cycles), None
    except Exception as exc:
        return None, str(exc)


def _build_import_cache_worker(job: dict) -> dict:
    try:
        expected = job.get("source_fingerprint")
        fingerprint = (
            parsing.SourceFingerprint(
                str(expected["hash"]), int(expected["size"]), int(expected["mtime_ns"])
            )
            if isinstance(expected, dict)
            else None
        )
        network_source = bool(job.get("network_source")) and fingerprint is not None
        info = cache.build(
            job["hash"],
            job["path"],
            expected_fingerprint=fingerprint,
            **({"read_mode": job["read_mode"]} if job.get("read_mode", "safe") != "safe" else {}),
            **({"network_source": True} if network_source else {}),
            **({"registration_copy": job["registration_copy"]} if job.get("registration_copy") else {}),
        )
        return {
            "staged_name": job["staged_name"],
            "source_path": job["path"],
            "source_fingerprint": expected,
            "ok": True,
            # Spec 128: a build given the fingerprint ends with a stat guard
            # on the original path after its last write, so the publication
            # step need not stat a network source again.
            **({"source_verified_after_write": True} if network_source else {}),
            **info,
        }
    except Exception as exc:
        return {
            "staged_name": job["staged_name"],
            "source_path": job.get("path"),
            "source_fingerprint": job.get("source_fingerprint"),
            "ok": False,
            "error": str(exc),
        }


IMPORT_CACHE_MAX_WORKERS = 4
# Spec 128.2 P3: when every input is a local registration copy the build is
# CPU-bound, so it may use more of the machine.
IMPORT_CACHE_MAX_LOCAL_WORKERS = 8


def import_cache_worker_count(
    n_jobs: int,
    max_workers: int | None = None,
    *,
    local_inputs: bool = False,
) -> int:
    if n_jobs <= 25:
        return 1
    logical_cpus = os.cpu_count() or 1
    limit = IMPORT_CACHE_MAX_LOCAL_WORKERS if local_inputs else IMPORT_CACHE_MAX_WORKERS
    cap = min(limit, max(1, logical_cpus // 2), n_jobs)
    if max_workers is not None:
        cap = min(cap, max(1, int(max_workers)))
    return max(1, cap)


def build_import_caches_parallel(
    jobs: list[dict],
    executor_cls=ProcessPoolExecutor,
    max_workers: int | None = None,
    progress_callback=None,
    should_continue=None,
) -> dict[str, dict]:
    if not jobs:
        return {}
    # worker processes can't see this process's write-behind threads, so
    # settle any in-flight cache writes before dispatching
    for job in jobs:
        cache.wait_for_pending(job["hash"])
    worker_count = import_cache_worker_count(
        len(jobs),
        max_workers=max_workers,
        local_inputs=all(job.get("registration_copy") for job in jobs),
    )
    if worker_count == 1:
        results = {}
        for job in jobs:
            result = _build_import_cache_worker(job)
            results[result["staged_name"]] = result
            if progress_callback:
                progress_callback(job, result)
            if should_continue is not None and not should_continue():
                break
        return results
    pool = process_pool_executor(worker_count) if executor_cls is ProcessPoolExecutor else executor_cls(max_workers=worker_count)
    with pool as executor:
        results = {}
        futures = {
            executor.submit(_build_import_cache_worker, job): job
            for job in jobs
        }
        for future in as_completed(futures):
            job = futures[future]
            result = future.result()
            normalized = {
                **result,
                "staged_name": result.get("staged_name", job["staged_name"]),
            }
            results[job["staged_name"]] = normalized
            if progress_callback:
                progress_callback(job, normalized)
            if should_continue is not None and not should_continue():
                # Drop the queued work instead of parsing sources nobody wants.
                # Futures already running finish; their results are discarded.
                for pending in futures:
                    pending.cancel()
                break
        return results


def apply_import_cache_results(
    db: Session,
    source_file_ids_by_staged_name: dict[str, int],
    cache_results: dict[str, dict],
) -> dict[str, str]:
    """Apply only results whose complete source identity still matches.

    The disposition is explicit so callers cannot report a stale result as
    ready or as a failure of the current source row.
    """

    dispositions: dict[str, str] = {}
    for staged_name, result in cache_results.items():
        source_file_id = source_file_ids_by_staged_name.get(staged_name)
        if source_file_id is None:
            dispositions[staged_name] = "missing"
            continue
        # A cache worker can finish after another request has replaced this
        # SourceFile identity. Refresh from the database before comparing the
        # immutable job receipt; SessionLocal disables expire-on-commit.
        sf = (
            db.query(SourceFile)
            .populate_existing()
            .filter(SourceFile.id == source_file_id)
            .one_or_none()
        )
        if sf is None:
            dispositions[staged_name] = "missing"
            continue
        fingerprint_data = result.get("source_fingerprint")
        try:
            result_fingerprint = parsing.SourceFingerprint(
                str(fingerprint_data["hash"]),
                int(fingerprint_data["size"]),
                int(fingerprint_data["mtime_ns"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("discarding malformed cache result for source %s: %s", sf.id, exc)
            dispositions[staged_name] = "stale"
            continue
        expected_size = int(sf.observed_size if sf.observed_size is not None else sf.size)
        expected_mtime_ns = int(
            sf.observed_mtime_ns if sf.observed_mtime_ns is not None else -1
        )
        source_hash = result.get("source_hash")
        if (
            str(result.get("source_path") or "") != sf.path
            or (source_hash is not None and str(source_hash).casefold() != sf.hash.casefold())
            or result_fingerprint.hash.casefold() != sf.hash.casefold()
            or result_fingerprint.size != expected_size
            or result_fingerprint.mtime_ns != expected_mtime_ns
        ):
            logger.warning("discarding stale cache result for source %s", sf.id)
            dispositions[staged_name] = "stale"
            continue
        if not (result.get("ok") and result.get("source_verified_after_write") is True):
            try:
                parsing.assert_source_fingerprint(
                    Path(sf.path),
                    result_fingerprint,
                    verify_hash=False,
                )
            except (OSError, ValueError) as exc:
                logger.warning("discarding stale cache result for source %s: %s", sf.id, exc)
                dispositions[staged_name] = "stale"
                continue
        pending_biologic_candidate = parsing.source_has_pending_biologic_cycle_verification(sf)
        if result.get("ok"):
            sf.parse_status = "parsed"
            sf.parse_error = None
            sf.parser_version = result["parser_version"]
            sf.row_count = result["rows"]
            sf.cycle_count = result["cycles"]
            scanner.apply_capacity_summary(sf, result)
            if pending_biologic_candidate:
                parsing.mark_biologic_mpr_canonical(
                    sf,
                    cycle_identity_source=result.get("cycle_identity_source"),
                )
        else:
            error = result.get("error") or "Cache build failed"
            if pending_biologic_candidate:
                parsing.mark_biologic_mpr_cycle_verification_failed(
                    sf,
                    detail=error,
                )
            else:
                sf.parse_status = "error"
                sf.parse_error = error
                sf.capacity_summary_status = "error"
        dispositions[staged_name] = "applied"
    db.commit()
    return dispositions


def _ensure_terminal_background_job(background_job_id: int) -> None:
    """Guarantee a job reaches a terminal state, whatever happened to its thread."""
    try:
        job = background_jobs.get_job(background_job_id)
        if job is None or job.get("status") in {"completed", "failed"}:
            return
        background_jobs.update_job(
            background_job_id,
            status="failed",
            description="Cycling cache preparation stopped unexpectedly",
            error="The background worker exited without reporting a result.",
        )
    except Exception:
        logger.exception("could not finalize background job %s", background_job_id)


def run_import_cache_jobs(
    source_file_ids_by_staged_name: dict[str, int],
    cache_jobs: list[dict],
    background_job_id: int,
) -> None:
    try:
        _run_import_cache_jobs(source_file_ids_by_staged_name, cache_jobs, background_job_id)
    finally:
        # Spec 128.1: each build removes its registration copy; these are the
        # ones a stopped, abandoned or failed job never reached.
        for cache_job in cache_jobs:
            cache.discard_registration_copy(cache_job.get("registration_copy"))


def _run_import_cache_jobs(
    source_file_ids_by_staged_name: dict[str, int],
    cache_jobs: list[dict],
    background_job_id: int,
) -> None:
    db: Session | None = None
    try:
        apply_background_thread_priority()
        db = SessionLocal()
        for cache_job in cache_jobs:
            background_jobs.update_item(
                background_job_id,
                cache_job["staged_name"],
                status="processing",
            )

        all_source_ids = set(source_file_ids_by_staged_name.values())
        abandoned = False
        publication_counts = {"applied": 0, "stale": 0, "missing": 0}
        publication_dispositions: dict[str, str] = {}

        def report_progress(cache_job: dict, result: dict) -> None:
            nonlocal abandoned
            result = dict(result)
            # The immutable job payload is authoritative for both successes
            # and failures, including compatibility workers with sparse output.
            result.setdefault("source_path", cache_job.get("path"))
            result.setdefault("source_hash", cache_job.get("hash"))
            result.setdefault("source_fingerprint", cache_job.get("source_fingerprint"))
            dispositions = apply_import_cache_results(
                db,
                {cache_job["staged_name"]: source_file_ids_by_staged_name[cache_job["staged_name"]]},
                {cache_job["staged_name"]: result},
            )
            disposition = dispositions.get(cache_job["staged_name"], "missing")
            publication_dispositions[cache_job["staged_name"]] = disposition
            publication_counts[disposition] = publication_counts.get(disposition, 0) + 1
            source_file_id = source_file_ids_by_staged_name[cache_job["staged_name"]]
            source_is_registered = (
                db.query(SourceFile.id)
                .filter(SourceFile.id == source_file_id)
                .first()
                is not None
            )
            if not source_is_registered:
                # A user may remove the Cell while this process-pool job is
                # still finishing. The deletion request cannot see a worker's
                # process-local locks, so clean the completed worker output at
                # this durable registration check as well.
                try:
                    cache.remove_hash_cache(cache_job["hash"])
                except (OSError, ValueError) as exc:
                    logger.warning(
                        "could not remove cache for deleted imported source %s: %s",
                        cache_job["hash"][:12],
                        exc,
                    )
                # Deleting the imported Cells is an explicit instruction to stop.
                # Without this the job kept parsing hundreds of sources only to
                # delete each cache it had just written.
                if not db.query(SourceFile.id).filter(SourceFile.id.in_(all_source_ids)).first():
                    abandoned = True
            applied = disposition == "applied"
            stale = disposition == "stale"
            missing = disposition == "missing"
            background_jobs.record_result(
                background_job_id,
                cache_job["staged_name"],
                status=(
                    "ready"
                    if applied and result.get("ok")
                    else "failed"
                    if applied
                    else "stale"
                    if stale
                    else "missing"
                    if missing
                    else "failed"
                ),
                detail=(
                    "Cycling cache ready"
                    if applied and result.get("ok")
                    else "Cache result discarded because the source identity changed"
                    if stale
                    else "Cache result discarded because the source record is gone"
                    if missing
                    else None
                ),
                error=result.get("error") if applied else None,
                counter=("ready" if applied and result.get("ok") else "failed" if applied else disposition),
            )

        cache_results = build_import_caches_parallel(
            cache_jobs,
            progress_callback=report_progress,
            should_continue=lambda: not abandoned,
        )
        if abandoned:
            background_jobs.update_job(
                background_job_id,
                status="completed",
                description="Stopped preparing cycling caches; the imported Cells were deleted",
            )
            return
        ready = sum(
            1
            for staged_name, result in cache_results.items()
            if result.get("ok")
            and publication_dispositions.get(staged_name) == "applied"
        )
        failed = sum(
            1
            for staged_name, result in cache_results.items()
            if not result.get("ok")
            and publication_dispositions.get(staged_name) == "applied"
        )
        background_jobs.update_job(
            background_job_id,
            status="completed",
            description=(
                f"Prepared cycling caches for {ready} files"
                + (f"; {failed} failed" if failed else "")
                + (
                    f"; {publication_counts['stale']} stale results discarded"
                    if publication_counts["stale"]
                    else ""
                )
                + (
                    f"; {publication_counts['missing']} source records missing"
                    if publication_counts["missing"]
                    else ""
                )
            ),
        )
        record_activity(
            db,
            category="import",
            action="prepare_import_caches",
            message=(
                f"Prepared cycling caches for {ready} files"
                + (f"; {failed} failed" if failed else "")
                + (
                    f"; {publication_counts['stale']} stale results discarded"
                    if publication_counts["stale"]
                    else ""
                )
                + (
                    f"; {publication_counts['missing']} source records missing"
                    if publication_counts["missing"]
                    else ""
                )
            ),
            severity="warning" if failed or publication_counts["stale"] or publication_counts["missing"] else "info",
            details={
                "background_job_id": background_job_id,
                "source_file_ids": list(source_file_ids_by_staged_name.values()),
                "failed": failed,
                "stale": publication_counts["stale"],
                "missing": publication_counts["missing"],
            },
        )
        db.commit()
    except Exception as exc:
        # Without the traceback a failure here is undiagnosable after the fact:
        # this runs on a daemon thread whose stderr nobody keeps.
        logger.exception("import cache preparation failed for job %s", background_job_id)
        error = f"Cell registration succeeded; cycling cache preparation failed: {exc}"
        # Every step below is best-effort. The session may already be unusable —
        # that is often *why* we are here — and an exception escaping this
        # handler would kill the thread with the job still marked running, which
        # is what left a large import stuck at a partial count forever.
        failure_dispositions: dict[str, str] = {}
        if db is not None:
            try:
                db.rollback()
                for cache_job in cache_jobs:
                    staged_name = cache_job["staged_name"]
                    source_file_id = source_file_ids_by_staged_name.get(staged_name)
                    if source_file_id is None:
                        # A malformed worker mapping is not evidence that a
                        # SourceFile row was deleted. Keep it as an unknown
                        # failure so the UI does not invent a missing source.
                        failure_dispositions[staged_name] = "failed"
                        continue
                    failure_result = {
                        "ok": False,
                        "error": error,
                        "source_path": cache_job.get("path"),
                        "source_hash": cache_job.get("hash"),
                        "source_fingerprint": cache_job.get("source_fingerprint"),
                    }
                    disposition = apply_import_cache_results(
                        db,
                        {staged_name: source_file_id},
                        {staged_name: failure_result},
                    ).get(staged_name, "failed")
                    failure_dispositions[staged_name] = disposition
            except Exception:
                logger.exception("could not mark sources failed for job %s", background_job_id)
                try:
                    db.rollback()
                except Exception:
                    logger.exception("could not roll back the cache worker session")
            try:
                record_activity(
                    db,
                    category="import",
                    action="prepare_import_caches",
                    message="Cell registration succeeded; cycling cache preparation failed",
                    severity="error",
                    details={
                        "background_job_id": background_job_id,
                        "source_file_ids": list(source_file_ids_by_staged_name.values()),
                        "error": error,
                        "dispositions": failure_dispositions,
                    },
                )
                db.commit()
            except Exception:
                logger.exception("could not record the cache failure activity")
        for cache_job in cache_jobs:
            # A missing disposition is only truthful when the publication
            # query confirmed that the SourceFile is gone.  If the database
            # session itself failed, preserve the worker error as an
            # unclassified/failed item instead of claiming the row vanished.
            disposition = failure_dispositions.get(cache_job["staged_name"], "failed")
            background_jobs.update_item(
                background_job_id,
                cache_job["staged_name"],
                status="failed" if disposition == "applied" else disposition,
                error=error if disposition in {"applied", "failed"} else None,
                detail=(
                    "Cache preparation failed for the current source"
                    if disposition in {"applied", "failed"}
                    else "Cache result discarded because the source identity changed"
                    if disposition == "stale"
                    else "Source record is no longer available"
                    if disposition == "missing"
                    else "Cache result disposition could not be determined"
                ),
            )
        background_jobs.update_job(
            background_job_id,
            status="failed",
            description="Cell registration succeeded; cycling cache preparation failed",
            error=error,
        )
    finally:
        # A job left running is invisible work the UI counts forever, so the
        # thread must never exit without putting it in a terminal state.
        _ensure_terminal_background_job(background_job_id)
        if db is not None:
            try:
                db.close()
            except Exception:
                logger.exception("could not close the cache worker session")


def start_import_cache_jobs(
    source_file_ids_by_staged_name: dict[str, int],
    cache_jobs: list[dict],
) -> dict:
    if not cache_jobs:
        return {
            "queued": False,
            "count": 0,
            "job_id": None,
            "status": "ready",
        }
    background_job_id = background_jobs.create_job(
        kind="import_cache",
        title="Preparing imported cells",
        description=f"Building cycling caches for {len(cache_jobs)} files",
        total=len(cache_jobs),
        items=[
            {"id": job["staged_name"], "label": Path(job["path"]).name}
            for job in cache_jobs
        ],
    )
    thread = threading.Thread(
        target=run_import_cache_jobs,
        args=(dict(source_file_ids_by_staged_name), list(cache_jobs), background_job_id),
        daemon=True,
    )
    thread.start()
    return {
        "queued": True,
        "count": len(cache_jobs),
        "job_id": background_job_id,
        "status": "running",
    }


def _parsed_mtime_fingerprint(value: object) -> int | None:
    """Windows nanosecond mtimes travel as strings; JSON numbers would lose them."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mtime_fingerprint_matches(value: object, actual: int | None) -> bool:
    if actual is None:
        return False
    parsed = _parsed_mtime_fingerprint(value)
    return parsed is not None and parsed == actual


def _json_safe_scalar(value):
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if pd.isna(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def raw_table_from_frame(df: pd.DataFrame, offset: int = 0, limit: int = 100) -> dict:
    page_limit = min(max(int(limit), 1), 500)
    page_offset = max(int(offset), 0)
    page = df.iloc[page_offset : page_offset + page_limit]
    columns = [str(column) for column in df.columns]
    rows = [
        {str(key): _json_safe_scalar(value) for key, value in record.items()}
        for record in page.to_dict("records")
    ]
    return {
        "columns": columns,
        "rows": rows,
        "total_rows": int(len(df)),
        "offset": page_offset,
        "limit": page_limit,
    }


def file_dict(sf: SourceFile) -> dict:
    link = sf.test_link
    capability = parsing.source_record_capability(sf)
    presentation = parsing.source_presentation(sf)
    return {
        "id": sf.id,
        "hash": sf.hash,
        "path": sf.path,
        "filename": sf.filename,
        "size": sf.size,
        "ext": sf.ext,
        "nda_version": sf.nda_version,
        "device_info": sf.device_info,
        "channel": sf.channel,
        "barcode": sf.barcode,
        "remarks": sf.remarks,
        "start_time": sf.start_time,
        "active_mass_mg": sf.active_mass_mg,
        "nominal_capacity_mah": sf.nominal_capacity_mah,
        "location_status": sf.location_status,
        "parse_status": sf.parse_status,
        "parse_error": sf.parse_error,
        "parser_version": sf.parser_version,
        "canonical_cycling": capability["canonical_cycling"],
        "metadata_only": capability["metadata_only"],
        "requires_reinspection": capability["requires_reinspection"],
        "capability_warning": capability["warning"],
        "source_format": presentation["source_format"],
        "technique": presentation["technique"],
        "software_version": presentation["software_version"],
        "reference_electrode": presentation["reference_electrode"],
        "voltage_capabilities": presentation["voltage_capabilities"],
        "voltage_v_origin": presentation["voltage_v_origin"],
        "voltage_v_derived": presentation["voltage_v_derived"],
        **{key: presentation[key] for key in (
            "read_mode", "exploratory", "scientific_interpretation", "interpretation_warnings"
        ) if key in presentation},
        "row_count": sf.row_count,
        "cycle_count": sf.cycle_count,
        "registered": link is not None,
        "test_id": link.test_id if link else None,
        "test_name": link.test.name if link else None,
        "cell_id": link.test.cell_id if link else None,
        "cell_name": link.test.cell.name if link else None,
        "created_at": sf.created_at.isoformat(),
    }


class ScanRequest(BaseModel):
    path: str
    parse_now: bool = False


class ImportIdentityReceipt(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    """Server-issued inspection identity echoed by the browser at submit time."""

    hash: str
    size: int
    mtime_ns: int | str

    class Config:
        extra = "forbid"


class ImportSourceDraft(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    staged_name: str
    source_path: str | None = None
    filename: str
    inspection: ImportIdentityReceipt | None = None
    allow_metadata_only: bool = False


class FolderWatchDraft(BaseModel):
    enabled: bool = True
    folder_path: str
    pattern_kind: Literal["glob", "regex"] = "glob"
    pattern: str = "*"
    extensions: list[str]
    source_formats: list[str] = []
    ordering_rule: Literal["timestamp_filename_hash", "filename"] = "timestamp_filename_hash"


class FolderWatchPreviewRequest(FolderWatchDraft):
    pass


class ImportCellDraft(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    staged_name: str | None = None
    source_path: str | None = None
    filename: str | None = None
    inspection: ImportIdentityReceipt | None = None
    allow_metadata_only: bool = False
    sources: list[ImportSourceDraft] = []
    cell_name: str
    description: str | None = None
    metadata: dict[str, str] = {}
    active_mass_mg_override: float | None = None
    nominal_capacity_mah_override: float | None = None
    electrode_area_cm2_override: float | None = None
    active_material_preset_id: str | None = None
    active_material_name: str | None = None
    active_material_specific_capacity_mah_g: float | None = None
    electrode_area_preset_id: str | None = None
    electrode_area_preset_name: str | None = None
    folder_watch: FolderWatchDraft | None = None


class ImportReplicateGroupDraft(BaseModel):
    name: str
    description: str | None = None
    staged_names: list[str]


class ImportCellsRequest(BaseModel):
    cells: list[ImportCellDraft]
    job_token: str | None = Field(default=None, max_length=100)
    folder_id: int | None = None
    folder_ids: list[int] = []
    replicate_group_name: str | None = None
    replicate_group_description: str | None = None
    replicate_groups: list[ImportReplicateGroupDraft] = []


def normalize_import_cell_sources(draft: ImportCellDraft) -> list[ImportSourceDraft]:
    if draft.sources:
        return draft.sources
    if draft.staged_name and draft.filename:
        return [
            ImportSourceDraft(
                staged_name=draft.staged_name,
                source_path=draft.source_path,
                filename=draft.filename,
                inspection=draft.inspection,
                allow_metadata_only=draft.allow_metadata_only,
                read_mode=draft.read_mode,
            )
        ]
    raise HTTPException(400, "Each cell draft needs at least one source")


def _import_name_conflict_detail(
    code: str,
    message: str,
    conflicts: list[dict],
) -> dict:
    return {
        "code": code,
        "message": message,
        "conflicts": conflicts,
    }


def _import_name_sources(draft: ImportCellDraft) -> list[dict]:
    return [
        {
            "filename": source.filename,
            "staged_name": source.staged_name,
        }
        for source in normalize_import_cell_sources(draft)
    ]


def _validate_import_cell_names(req: ImportCellsRequest, db: Session) -> None:
    """Validate Cell names before any source identity or scientific work starts."""
    grouped: dict[str, list[dict]] = {}
    for draft in req.cells:
        name = draft.cell_name.strip()
        sources = _import_name_sources(draft)
        if not name:
            raise HTTPException(
                400,
                _import_name_conflict_detail(
                    "invalid_cell_name",
                    "Every imported Cell needs a name.",
                    [{"name": "", "filenames": [item["filename"] for item in sources],
                      "staged_names": [item["staged_name"] for item in sources]}],
                ),
            )
        grouped.setdefault(name, []).append({
            "name": name,
            "filenames": [item["filename"] for item in sources],
            "staged_names": [item["staged_name"] for item in sources],
        })

    duplicate_conflicts = [
        {
            "name": name,
            "cell_name": name,
            "filenames": [filename for item in entries for filename in item["filenames"]],
            "staged_names": [staged for item in entries for staged in item["staged_names"]],
        }
        for name, entries in grouped.items()
        if len(entries) > 1
    ]
    if duplicate_conflicts:
        raise HTTPException(
            409,
            _import_name_conflict_detail(
                "duplicate_submitted_cell_names",
                "Several staged files would get the same Cell name: "
                + "; ".join(
                    f'{_conflict_files(conflict)} would all become "{conflict["cell_name"]}"'
                    for conflict in duplicate_conflicts[:3]
                )
                + (f"; and {len(duplicate_conflicts) - 3} more" if len(duplicate_conflicts) > 3 else "")
                + ". Rename them before importing.",
                duplicate_conflicts,
            ),
        )

    # Keep this as one query, limited to names in this request. Besides being
    # cheaper than one lookup per draft, this makes the validation boundary
    # obvious: no parsing, hashing, or continuation checks precede it.
    submitted_names = list(grouped)
    existing_ids = {
        name: cell_id
        for (name, cell_id) in db.query(Cell.name, Cell.id).filter(Cell.name.in_(submitted_names)).all()
    }
    existing_conflicts = [
        {
            "name": name,
            "cell_name": name,
            "cell_id": existing_ids[name],
            "filenames": grouped[name][0]["filenames"],
            "staged_names": grouped[name][0]["staged_names"],
        }
        for name in submitted_names
        if name in existing_ids
    ]
    if existing_conflicts:
        raise HTTPException(
            409,
            _import_name_conflict_detail(
                "cell_name_already_exists",
                _existing_cell_name_conflict_message(existing_conflicts),
                existing_conflicts,
            ),
        )


def _conflict_files(conflict: dict) -> str:
    return ", ".join(conflict["filenames"]) or "A staged file"


def _existing_cell_name_conflict_message(conflicts: list[dict]) -> str:
    """Name each staged file and the existing Cell it collides with (Spec 129 J)."""
    shown = [
        f'{_conflict_files(conflict)} would become "{conflict["cell_name"]}", '
        f"which is already a Cell in the library"
        for conflict in conflicts[:3]
    ]
    more = len(conflicts) - len(shown)
    tail = f"; and {more} more" if more > 0 else ""
    noun = "it" if len(conflicts) == 1 else "them"
    return f"{'; '.join(shown)}{tail}. Rename {noun} before importing."


def _translate_import_integrity_error(
    req: ImportCellsRequest,
    db: Session,
    exc: IntegrityError,
) -> HTTPException:
    """Hide raw SQLite text and recover a structured name conflict when possible."""
    db.rollback()
    try:
        _validate_import_cell_names(req, db)
    except HTTPException as conflict:
        return conflict
    return HTTPException(
        409,
        {
            "code": "import_integrity_error",
            "message": "The import could not be committed because another change created a conflict.",
            "conflicts": [],
        },
    )


def import_cell_replicate_key(draft: ImportCellDraft) -> str:
    if draft.staged_name:
        return draft.staged_name
    sources = normalize_import_cell_sources(draft)
    return sources[0].staged_name


class ImportPlanError(ValueError):
    pass


def import_replicate_plan(
    cells: list[ImportCellDraft],
    groups: list[ImportReplicateGroupDraft],
) -> dict:
    staged_names = [import_cell_replicate_key(cell) for cell in cells]
    known = set(staged_names)
    assigned: set[str] = set()
    planned_groups = []
    group_names: set[str] = set()
    for group in groups:
        name = group.name.strip()
        if not name:
            raise ImportPlanError("Every replicate group needs a name")
        if name in group_names:
            raise ImportPlanError(f"Duplicate replicate group name: {name}")
        group_names.add(name)
        unique_staged = list(dict.fromkeys(group.staged_names))
        if len(unique_staged) < 2:
            raise ImportPlanError("A replicate group needs at least two cells")
        missing = [staged for staged in unique_staged if staged not in known]
        if missing:
            raise ImportPlanError(f"Replicate group references unknown staged files: {missing}")
        planned_groups.append(
            {
                "name": name,
                "description": (group.description or "").strip() or None,
                "staged_names": unique_staged,
            }
        )
        assigned.update(unique_staged)
    return {
        "groups": planned_groups,
        "unassigned_staged_names": [staged for staged in staged_names if staged not in assigned],
    }


class ImportPreviewRequest(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    staged_name: str
    source_path: str | None = None
    expected_hash: str | None = None
    expected_size: int | None = None
    expected_mtime_ns: int | str | None = None


class ImportQuickVoltagePreviewRequest(BaseModel):
    source_path: str
    voltage_x_axis: Literal["time", "capacity"] = "time"
    cycle_start: int | None = None
    cycle_end: int | None = None


class ImportQuickExcelPreviewRequest(BaseModel):
    source_path: str
    quantity: Literal["voltage", "capacity_bundle"] = "voltage"
    voltage_x_axis: Literal["time", "capacity"] = "time"
    cycle_start: int | None = None
    cycle_end: int | None = None


class ImportRawDataRequest(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    staged_name: str
    source_path: str | None = None
    offset: int = 0
    limit: int = 100


class ImportPathInspectRequest(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    paths: list[str]
    job_token: str | None = Field(default=None, max_length=100)
    known_sizes: dict[str, int] | None = None
    # Spec 128.2 P4: keep network inspection copies for the registration that
    # follows. Only import flows set it; previews and continuation checks
    # never register, so they would only fill the pool.
    keep_copies: bool = False
    # Spec 131 E: online-only (OneDrive/SharePoint) files are refused unless the
    # request allows the download or Download without asking is on. Load cells
    # sends it only after its ask-first dialog (or for files it knows are local).
    # Review round 7 (L1): the app sends ``allow_online_only_paths``, the files the
    # user agreed to download; any other online-only file is refused with its
    # size. The boolean (every file) is kept for older callers only.
    allow_online_only_download: bool = False
    allow_online_only_paths: list[str] = Field(default_factory=list)


class ImportHeaderHintsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=import_file_hints.MAX_HINT_PATHS)
    known_sizes: dict[str, int] | None = None


class ContinuationInspectSourceRequest(BaseModel):
    read_mode: Literal["safe", "permissive"] = "safe"
    staged_name: str
    source_path: str | None = None
    inspection: ImportIdentityReceipt | None = None
    allow_metadata_only: bool = False


class ContinuationInspectRequest(BaseModel):
    sources: list[ContinuationInspectSourceRequest]
    existing_test_id: int | None = None
    existing_cell_id: int | None = None
    proposed_order: list[str] | None = None


class ContinuationPreviewRequest(BaseModel):
    discharge_first: bool = False
    sources: list[ContinuationInspectSourceRequest]
    proposed_order: list[str]
    quantity: Literal[
        "voltage",
        "discharge_capacity_mah",
        "charge_capacity_mah",
        "capacity_bundle",
    ] | None = None
    voltage_x_axis: Literal["time", "capacity"] = "time"
    cycle_start: int | None = Field(default=None, ge=1)
    cycle_end: int | None = Field(default=None, ge=1)
    # Keep the legacy source-chain interpretation as the API compatibility
    # default.  The continued-import UI sends "stitched" explicitly because
    # that is its user-facing default.
    interpretation: Literal["source_chain", "stitched"] = "source_chain"


class ImportKnownFile(BaseModel):
    """A file record an earlier walk of this selection already returned."""

    path: str
    size: int = Field(ge=0)
    online_only: bool = False


class ImportSourceListRequest(BaseModel):
    file_paths: list[str] = []
    folder_paths: list[str] = []
    job_token: str | None = Field(default=None, max_length=100)
    screen_sources: bool = False
    # Spec 129.1 B: the Review panel only finds files. Files whose type needs
    # a look inside are returned with ``needs_check`` and checked at Continue.
    check_contents: bool = True
    # Spec 129.1 B: records the Review's walk returned for these file paths,
    # so Continue does not look each file up again over the network.
    known_files: list[ImportKnownFile] = Field(default_factory=list, max_length=200_000)


class ImportBrowseRequest(BaseModel):
    path: str | None = None
    # Spec 129 D: the folder the picker remembered from an earlier visit. It is
    # probed with a short bound first; when it does not answer, the default
    # local folder opens instead and the response names the unreachable path.
    remembered: bool = False


class ImportPinnedFoldersRequest(BaseModel):
    paths: list[str]


IMPORT_PINNED_FOLDERS_KEY = "import_pinned_folders"
IMPORT_RECENT_FOLDERS_KEY = "import_recent_folders"


def _path_setting(db: Session, key: str) -> list[str]:
    row = db.get(AppSetting, key)
    if row is None or not row.value:
        return []
    try:
        values = json.loads(row.value)
    except (TypeError, ValueError):
        return []
    return [str(value) for value in values if str(value).strip()]


def _set_path_setting(db: Session, key: str, paths: list[str]) -> None:
    row = db.get(AppSetting, key)
    value = json.dumps(paths)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def _normalized_unique_paths(paths: list[str], require_existing: bool = False) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        try:
            path = Path(display_source_path(resolved_source_io_path(raw)))
        except OSError:
            path = Path(raw).expanduser()
        if require_existing and not source_io_path(path).is_dir():
            continue
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        normalized.append(str(path))
    return normalized


def _windows_drive_type(drive_root: str) -> int | None:
    return network_paths.windows_drive_type(drive_root)


def _windows_logical_drive_letters() -> list[str] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes

        mask = int(ctypes.windll.kernel32.GetLogicalDrives())
    except (OSError, AttributeError, ValueError):
        return None
    if mask <= 0:
        return None
    return [
        letter
        for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        if mask & (1 << index)
    ]


def _is_likely_network_path(path: Path) -> bool:
    # The drive-type lookup keeps this module's name so callers can patch it.
    return network_paths.is_network_path(path, drive_type=_windows_drive_type)


def _default_import_directory() -> Path:
    default_path = Path.home() / "Documents"
    return default_path if default_path.is_dir() else Path.home()


def _quick_access_entry(
    path: Path,
    label: str,
    section: str,
    *,
    pinned: bool = False,
) -> dict:
    available = (
        True
        if _is_likely_network_path(path)
        else (path.is_dir() and os.access(path, os.R_OK))
    )
    return {
        "path": str(path),
        "label": label,
        "section": section,
        "pinned": pinned,
        "available": available,
    }


def _quick_access_path_key(path: Path) -> str:
    value = os.path.normcase(os.path.normpath(str(path)))
    return value.casefold() if os.name == "nt" else value


def import_quick_access(db: Session) -> list[dict]:
    folders = known_user_folders()
    entries: list[dict] = []
    standard = [
        (folders["home"], "Home"),
        (folders["desktop"], "Desktop"),
        (folders["documents"], "Documents"),
        (folders["downloads"], "Downloads"),
    ]
    seen: set[str] = set()
    for path, label in standard:
        key = _quick_access_path_key(path)
        if key in seen:
            continue
        seen.add(key)
        entries.append(_quick_access_entry(path, label, "quick"))
    for raw in _path_setting(db, IMPORT_PINNED_FOLDERS_KEY):
        path = Path(raw)
        key = _quick_access_path_key(path)
        if key in seen:
            for entry in entries:
                if _quick_access_path_key(Path(entry["path"])) == key:
                    entry["pinned"] = True
            continue
        seen.add(key)
        entries.append(_quick_access_entry(path, path.name or str(path), "pinned", pinned=True))
    for raw in _path_setting(db, IMPORT_RECENT_FOLDERS_KEY):
        path = Path(raw)
        key = _quick_access_path_key(path)
        if key in seen:
            continue
        seen.add(key)
        entries.append(_quick_access_entry(path, path.name or str(path), "recent"))
    return entries


def remember_import_folder(db: Session, path: Path) -> None:
    _remember_import_folders(db, [path])
    db.commit()


def _remember_import_folders(db: Session, paths: list[Path]) -> None:
    """Stage an import's actual source directories with its registration transaction."""
    if not paths:
        return
    existing = _path_setting(db, IMPORT_RECENT_FOLDERS_KEY)
    recent: list[str] = []
    seen: set[str] = set()
    for raw in [*(str(path) for path in reversed(paths)), *existing]:
        key = _quick_access_path_key(Path(raw))
        if key in seen:
            continue
        seen.add(key)
        recent.append(raw)
        if len(recent) == 8:
            break
    _set_path_setting(db, IMPORT_RECENT_FOLDERS_KEY, recent)


def import_browse_roots() -> list[dict[str, str]]:
    roots: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_root(path: Path, name: str, *, skip_probe: bool = False) -> None:
        if skip_probe:
            key = os.path.normcase(os.path.abspath(str(path)))
            if key in seen:
                return
            seen.add(key)
            roots.append({"path": str(path), "name": name})
            return
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            return
        key = os.path.normcase(str(resolved))
        if key in seen or not resolved.is_dir():
            return
        seen.add(key)
        roots.append({"path": str(resolved), "name": name})

    add_root(Path.home(), "Home")
    if os.name == "nt":
        letters = _windows_logical_drive_letters()
        if letters is not None:
            for letter in letters:
                drive_root = f"{letter}:\\"
                drive_type = _windows_drive_type(drive_root)
                # Skip blocking probes on fixed, remote (mapped SMB), and RAM drives.
                if drive_type in (3, 4, 6):
                    add_root(Path(drive_root), f"{letter}:", skip_probe=True)
                else:
                    drive = Path(drive_root)
                    if drive.exists():
                        add_root(drive, f"{letter}:")
        else:
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                drive = Path(f"{letter}:\\")
                if drive.exists():
                    add_root(drive, f"{letter}:")
    else:
        add_root(Path("/"), "/")
    return roots


REMEMBERED_FOLDER_PROBE_SECONDS = 3.0
# Windows network errors that Python raises as FileNotFoundError (ENOENT):
# bad network path/name, network unavailable or unreachable, server gone.
_UNREACHABLE_NETWORK_WINERRORS = frozenset({51, 53, 59, 64, 67, 1219, 1222, 1231, 1232})
# A stat on an unreachable UNC path can block for about 40 s. Each probe runs
# on its own daemon thread so a stuck probe never holds a request thread, and
# a later probe never queues behind a stuck one for another folder. A folder
# that is still being probed shares that probe instead of starting another,
# and the number of probes still running is capped.
_REMEMBERED_FOLDER_PROBES_MAX = 8
_remembered_folder_probes: dict[str, Future] = {}
_remembered_folder_probes_lock = threading.Lock()


def _start_remembered_folder_probe(path: str) -> Future | None:
    key = os.path.normcase(os.path.abspath(os.path.expanduser(path)))
    with _remembered_folder_probes_lock:
        for stale in [k for k, f in _remembered_folder_probes.items() if f.done()]:
            del _remembered_folder_probes[stale]
        existing = _remembered_folder_probes.get(key)
        if existing is not None:
            return existing
        if len(_remembered_folder_probes) >= _REMEMBERED_FOLDER_PROBES_MAX:
            return None
        future: Future = Future()

        def run() -> None:
            try:
                future.set_result(_remembered_folder_state(path))
            except BaseException as exc:  # pragma: no cover - reported as unreachable
                future.set_exception(exc)

        try:
            threading.Thread(target=run, name="import-folder-probe", daemon=True).start()
        except RuntimeError:
            return None
        # Registered only once its thread runs, so a failed start never holds
        # a probe slot.
        _remembered_folder_probes[key] = future
    return future


def _remembered_folder_state(path: str) -> str | None:
    target = source_io_path(Path(path).expanduser())
    # os.path.isdir/exists hide every OSError as "missing"; a share that
    # refuses quickly (network name not found, access denied) is unreachable.
    try:
        info = os.stat(target)
    except (FileNotFoundError, NotADirectoryError) as exc:
        if getattr(exc, "winerror", None) in _UNREACHABLE_NETWORK_WINERRORS:
            return "unreachable"
        # Windows caches a failed host and then answers "path not found" at
        # once; on a network location that is not proof the folder is gone.
        if _is_likely_network_path(Path(path)):
            return "unreachable"
        return "missing"
    except (OSError, ValueError):
        return "unreachable"
    return None if stat_module.S_ISDIR(info.st_mode) else "not_a_folder"


def probe_remembered_import_folder(
    path: str, timeout: float | None = None
) -> str | None:
    """Spec 129 D. ``None`` when the remembered folder answers as a folder
    within the bound; otherwise ``timeout``, ``missing``, ``not_a_folder`` or
    ``unreachable``."""
    bound = REMEMBERED_FOLDER_PROBE_SECONDS if timeout is None else timeout
    future = _start_remembered_folder_probe(path)
    if future is None:
        return "timeout"
    try:
        return future.result(timeout=bound)
    except FuturesTimeoutError:
        return "timeout"
    except Exception:
        return "unreachable"


def browse_import_directory(path: str | None = None, db: Session | None = None) -> dict:
    requested = Path(path).expanduser() if path else _default_import_directory()
    try:
        current = Path(display_source_path(source_io_path(requested).resolve()))
    except OSError as exc:
        raise HTTPException(400, f"Could not resolve directory: {exc}") from exc

    entries: list[dict] = []
    try:
        with os.scandir(source_io_path(current)) as scan:
            for entry in scan:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        kind = "folder"
                    elif entry.is_file(follow_symlinks=False) and import_filename_allowed(entry.name):
                        kind = "file"
                    else:
                        continue
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries.append(
                    {
                        "path": display_source_path(entry.path),
                        "name": entry.name,
                        "kind": kind,
                        # Spec 129 I: from the listing's own attributes; no extra I/O.
                        "online_only": kind == "file" and stat_cloud_only(stat),
                        "size": stat.st_size if kind == "file" else None,
                        "modified_at": datetime.fromtimestamp(
                            stat.st_mtime,
                            tz=timezone.utc,
                        ).isoformat(),
                    }
                )
    except FileNotFoundError as exc:
        raise HTTPException(404, f"Directory is missing: {current}") from exc
    except NotADirectoryError as exc:
        raise HTTPException(400, f"Not a directory: {current}") from exc
    except PermissionError as exc:
        raise HTTPException(403, f"Directory cannot be opened: {current}") from exc
    except OSError as exc:
        if not _is_likely_network_path(current):
            if not current.exists():
                raise HTTPException(404, f"Directory is missing: {current}") from exc
            if not current.is_dir():
                raise HTTPException(400, f"Not a directory: {current}") from exc
        raise HTTPException(422, f"Directory could not be read: {exc}") from exc

    entries.sort(key=lambda item: (item["kind"] != "folder", item["name"].casefold()))
    parent = current.parent
    return {
        "current_path": str(current),
        "parent_path": None if parent == current else str(parent),
        "roots": import_browse_roots(),
        "quick_access": import_quick_access(db) if db is not None else [],
        "entries": entries,
    }


class ImportOperationCancelled(Exception):
    """Raised when an active import scan or screening operation is cancelled."""


def _normalize_import_folder_path(raw_folder: str | Path) -> Path:
    expanded = Path(raw_folder).expanduser()
    if _is_likely_network_path(expanded):
        return Path(os.path.abspath(str(expanded)))
    return Path(display_source_path(source_io_path(expanded).resolve()))


def _shutdown_pool_cancelled(pool: object) -> None:
    if isinstance(pool, ProcessPoolExecutor):
        for process in list((getattr(pool, "_processes", None) or {}).values()):
            try:
                process.terminate()
            except Exception:
                pass
    try:
        pool.shutdown(wait=False, cancel_futures=True)  # type: ignore[attr-defined]
    except TypeError:
        pool.shutdown(wait=False)  # type: ignore[attr-defined]


def list_import_folder_files(
    root: Path,
    *,
    defer_header_recognition: bool = False,
    normalized_root: bool = False,
    max_subdir_workers: int = 8,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    if not normalized_root:
        root = _normalize_import_folder_path(root)
    root_path = str(root)
    root_name = root.name or root_path
    def accept_file(entry: os.DirEntry) -> bool:
        if defer_header_recognition:
            return parsing.source_filename_allowed(entry.name)
        return parsing.discoverable_source_path(source_io_path(entry.path))

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise ImportOperationCancelled("Import scan cancelled.")

    def scan_directory(directory: str, relative_directory: Path) -> tuple[tuple[tuple[str, str], ...], list[tuple[str, Path]], list[dict], int]:
        check_cancelled()
        directories: list[os.DirEntry[str]] = []
        filenames: list[os.DirEntry[str]] = []
        with os.scandir(source_io_path(directory)) as scan:
            for entry in scan:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        directories.append(entry)
                    elif entry.is_file(follow_symlinks=False) and accept_file(entry):
                        filenames.append(entry)
                except OSError:
                    continue

        dir_files: list[dict] = []
        dir_bytes = 0
        for entry in sorted(filenames, key=lambda item: item.name.casefold()):
            try:
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            dir_bytes += stat.st_size
            dir_files.append(
                {
                    "path": display_source_path(entry.path),
                    "relative_path": (relative_directory / entry.name).as_posix(),
                    "filename": entry.name,
                    "size": stat.st_size,
                    "online_only": stat_cloud_only(stat),
                    "selection_root": {
                        "kind": "folder",
                        "path": root_path,
                        "label": root_name,
                    },
                }
            )
        subdirectories = [
            (entry.path, relative_directory / entry.name)
            for entry in sorted(directories, key=lambda item: item.name.casefold())
        ]
        sort_key = tuple((part.casefold(), part) for part in relative_directory.parts)
        return sort_key, subdirectories, dir_files, dir_bytes

    def scan_subdir_safe(directory: str, relative_directory: Path) -> tuple[tuple[tuple[str, str], ...], list[tuple[str, Path]], list[dict], int]:
        try:
            return scan_directory(directory, relative_directory)
        except OSError:
            sort_key = tuple((part.casefold(), part) for part in relative_directory.parts)
            return sort_key, [], [], 0

    try:
        root_key, root_subdirs, root_files, root_bytes = scan_directory(root_path, Path())
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise HTTPException(400, f"Not a directory: {root}") from exc
    except OSError as exc:
        if not source_io_path(root).is_dir():
            raise HTTPException(400, f"Not a directory: {root}") from exc
        return {
            "root_path": root_path,
            "root_name": root_name,
            "files": [],
        }

    if on_progress is not None and (root_files or root_bytes):
        on_progress(len(root_files), root_bytes)

    if not root_subdirs:
        return {
            "root_path": root_path,
            "root_name": root_name,
            "files": root_files,
        }

    dir_results: list[tuple[tuple[tuple[str, str], ...], list[dict]]] = [(root_key, root_files)]
    if max_subdir_workers <= 1:
        stack = list(reversed(root_subdirs))
        while stack:
            subdir_path, relative_subdir = stack.pop()
            sort_key, children, dir_files, dir_bytes = scan_subdir_safe(subdir_path, relative_subdir)
            if dir_files:
                dir_results.append((sort_key, dir_files))
                if on_progress is not None:
                    on_progress(len(dir_files), dir_bytes)
            for child in reversed(children):
                stack.append(child)
    else:
        pool = ThreadPoolExecutor(max_workers=max_subdir_workers)
        pending: set[Future[tuple[tuple[tuple[str, str], ...], list[tuple[str, Path]], list[dict], int]]] = {
            pool.submit(scan_subdir_safe, subdir_path, relative_subdir)
            for subdir_path, relative_subdir in root_subdirs
        }
        shut_down = False
        try:
            while pending:
                check_cancelled()
                done, pending = wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
                check_cancelled()
                for future in done:
                    sort_key, children, dir_files, dir_bytes = future.result()
                    if dir_files:
                        dir_results.append((sort_key, dir_files))
                        if on_progress is not None:
                            on_progress(len(dir_files), dir_bytes)
                    for child_path, child_rel in children:
                        pending.add(pool.submit(scan_subdir_safe, child_path, child_rel))
        except Exception as exc:
            for future in pending:
                future.cancel()
            if isinstance(exc, ImportOperationCancelled):
                _shutdown_pool_cancelled(pool)
                shut_down = True
            else:
                pool.shutdown(wait=True)
                shut_down = True
            raise
        finally:
            if not shut_down:
                pool.shutdown(wait=True)

    files: list[dict] = []
    for _, dir_files in sorted(dir_results, key=lambda entry: entry[0]):
        files.extend(dir_files)
    return {
        "root_path": root_path,
        "root_name": root_name,
        "files": files,
    }


def _import_job_error(exc: Exception) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, str) and detail.strip():
        return detail
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        return detail["message"]
    return str(exc) or "Import operation failed"


def _create_import_scan_job(file_paths: list[str], folder_paths: list[str], token: str) -> int:
    root_items = []
    if file_paths:
        root_items.append({"id": "loose-files", "label": "Loose files"})
    root_items.extend(
        {"id": str(Path(path).expanduser()), "label": Path(path).name or str(path)}
        for path in folder_paths
    )
    return background_jobs.create_job(
        kind="import_scan",
        title="Discovering import sources",
        description="Scanning selected locations",
        total=len(root_items),
        token=token,
        items=root_items,
    )


def _classify_screened_hint(item: dict, hint: dict[str, object]) -> tuple[dict | None, dict | None]:
    """Classify a source header, using permissive-by-default for BioLogic."""
    ext = extension_key(source_suffix(item.get("filename") or item["path"]))
    if ext == ".mpr":
        permissive_error = hint.get("permissive_error")
        if permissive_error:
            return None, {
                "path": str(item["path"]),
                "relative_path": str(item["relative_path"]),
                "filename": str(item["filename"]),
                "reason": "unsupported",
                "detail": str(permissive_error),
            }
        kept = {**item, "read_mode": "permissive"}
        if hint.get("technique"):
            kept["technique"] = hint["technique"]
        return kept, None

    if hint.get("compatible") is False:
        fallback = "Unsupported Neware Excel workbook." if ext == ".xlsx" else "Unsupported Maccor source."
        detail = hint.get("error") or fallback
        return None, {
            "path": str(item["path"]),
            "relative_path": str(item["relative_path"]),
            "filename": str(item["filename"]),
            "reason": "unsupported",
            "detail": str(detail),
        }
    return dict(item), None


def _run_screen_hint_pool(
    to_screen: list[tuple[int, dict]],
    *,
    job_id: int | None,
    pre_kept_count: int,
    pre_skipped_count: int,
    use_process_pool: bool,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[int, tuple[dict | None, dict | None]]:
    outcomes: dict[int, tuple[dict | None, dict | None]] = {}
    worker_count = import_file_hints.screening_worker_count(
        len(to_screen),
        multiprocessing=use_process_pool,
    )
    pool = (
        process_pool_executor(worker_count)
        if use_process_pool
        else ThreadPoolExecutor(max_workers=worker_count)
    )
    checked = 0
    kept_screened = 0
    skipped_screened = 0
    remembered: list[tuple[int, dict, dict]] = []
    if use_process_pool:
        # Worker processes do not share the parent's memory of check results
        # (Spec 129.1 C). Local stats are cheap, so answer known files here.
        to_dispatch = []
        for index, item in to_screen:
            try:
                info = source_io_path(Path(str(item["path"])).expanduser()).stat()
                hint = import_file_hints.remembered_hint(
                    source_io_path(Path(str(item["path"])).expanduser()), info.st_size, info.st_mtime_ns,
                )
            except OSError:
                hint = None
            if hint is None:
                to_dispatch.append((index, item))
            else:
                remembered.append((index, item, hint))
    else:
        to_dispatch = to_screen
    future_map = {
        pool.submit(import_file_hints.screen_source_candidate, str(item["path"])): (index, item)
        for index, item in to_dispatch
    }
    for index, item, hint in remembered:
        kept_item, skipped_item = _classify_screened_hint(item, hint)
        outcomes[index] = (kept_item, skipped_item)
        checked += 1
        if kept_item is not None:
            kept_screened += 1
        else:
            skipped_screened += 1
    pending = set(future_map)
    shut_down = False
    try:
        while pending:
            if is_cancelled is not None and is_cancelled():
                raise ImportOperationCancelled("Import scan cancelled.")
            done, pending = wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
            if is_cancelled is not None and is_cancelled():
                raise ImportOperationCancelled("Import scan cancelled.")
            for future in done:
                index, item = future_map[future]
                try:
                    hint = future.result()
                except Exception:
                    hint = {}
                if use_process_pool:
                    import_file_hints.remember_hint(hint)
                kept_item, skipped_item = _classify_screened_hint(item, hint)
                outcomes[index] = (kept_item, skipped_item)
                checked += 1
                if kept_item is not None:
                    kept_screened += 1
                else:
                    skipped_screened += 1
                if job_id is not None:
                    kept_total = pre_kept_count + kept_screened
                    skipped_total = pre_skipped_count + skipped_screened
                    background_jobs.update_job(
                        job_id,
                        phase="screening",
                        phase_current=checked,
                        phase_total=len(to_screen),
                        progress_percent=min(99, int(checked * 100 / len(to_screen))),
                        phase_detail=f"{kept_total} supported · {skipped_total} skipped",
                        current_item_label=str(item.get("filename") or ""),
                    )
    except Exception as exc:
        for future in pending:
            future.cancel()
        if isinstance(exc, ImportOperationCancelled):
            _shutdown_pool_cancelled(pool)
            shut_down = True
        else:
            pool.shutdown(wait=True)
            shut_down = True
        raise
    finally:
        if not shut_down:
            pool.shutdown(wait=True)
    return outcomes


def _screen_import_source_candidates(
    files: list[dict],
    *,
    db: Session | None = None,
    job_id: int | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    check_contents: bool = True,
) -> tuple[list[dict], dict]:
    """Screen discovered folder files upfront using cheap DB and header checks.

    With ``check_contents=False`` no file is opened: files whose type needs a
    header check are kept with ``needs_check`` (Spec 129.1 B).
    """
    if not files:
        return [], {"registered": 0, "unsupported": 0, "items": []}

    registered_keys: set[str] = set()
    from ..services.import_search_catalog import path_key
    from ..services import source_readability

    if db is not None:
        requested_keys = sorted({
            key for item in files if item.get("path")
            for key in (path_key(item["path"]), str(source_io_path(item["path"])).casefold())
        })
        for start in range(0, len(requested_keys), 500):
            chunk = requested_keys[start : start + 500]
            rows = (
                cell_owned_sources(db, SourceFile.path)
                .filter(func.lower(SourceFile.path).in_(chunk))
                .all()
            )
            registered_keys.update(path_key(row[0]) for row in rows if row[0])

    results: list[tuple[dict | None, dict | None]] = [(None, None)] * len(files)
    to_screen: list[tuple[int, dict]] = []
    pre_kept_count = 0
    registered_count = 0
    pre_unsupported_count = 0

    for index, item in enumerate(files):
        raw_path = str(item.get("path") or "")
        relative_path = str(item.get("relative_path") or item.get("filename") or "")
        filename = str(item.get("filename") or Path(raw_path).name)
        if raw_path and path_key(raw_path) in registered_keys:
            registered_count += 1
            results[index] = (
                None,
                {
                    "path": raw_path,
                    "relative_path": relative_path,
                    "filename": filename,
                    "reason": "registered",
                    "detail": "Already imported in the cell library.",
                },
            )
            continue

        ext = extension_key(source_suffix(filename))
        if ext in {".xlsx", ".mpr", ".txt", ".csv", MACCOR_CHANNEL_FORMAT}:
            if check_contents:
                to_screen.append((index, item))
            else:
                pre_kept_count += 1
                results[index] = ({**item, "needs_check": True}, None)
            continue

        rejection = source_readability.known_rejection(raw_path) if raw_path else None
        if rejection is not None:
            pre_unsupported_count += 1
            results[index] = (
                None,
                {
                    "path": raw_path,
                    "relative_path": relative_path,
                    "filename": filename,
                    "reason": "unsupported",
                    "detail": rejection.error,
                },
            )
            continue

        pre_kept_count += 1
        results[index] = (dict(item), None)

    if to_screen:
        if is_cancelled is not None and is_cancelled():
            raise ImportOperationCancelled("Import scan cancelled.")
        pre_skipped_count = registered_count + pre_unsupported_count
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                phase="screening",
                phase_current=0,
                phase_total=len(to_screen),
                progress_percent=0,
                phase_detail=f"{pre_kept_count} supported · {pre_skipped_count} skipped",
                current_item_label=f"Checking {len(to_screen)} files for compatibility",
            )
        has_network = any(
            _is_likely_network_path(Path(str(item["path"])))
            for _, item in to_screen
            if item.get("path")
        )
        use_process_pool = (
            len(to_screen) >= import_file_hints.SCREEN_PROCESS_POOL_THRESHOLD
            and (os.cpu_count() or 1) >= 2
            and not has_network
        )
        try:
            screened = _run_screen_hint_pool(
                to_screen,
                job_id=job_id,
                pre_kept_count=pre_kept_count,
                pre_skipped_count=pre_skipped_count,
                use_process_pool=use_process_pool,
                is_cancelled=is_cancelled,
            )
        except (OSError, RuntimeError, PermissionError):
            if not use_process_pool:
                raise
            screened = _run_screen_hint_pool(
                to_screen,
                job_id=job_id,
                pre_kept_count=pre_kept_count,
                pre_skipped_count=pre_skipped_count,
                use_process_pool=False,
                is_cancelled=is_cancelled,
            )
        for index, outcome in screened.items():
            results[index] = outcome

    kept_files: list[dict] = []
    skipped_items: list[dict] = []
    total_registered = 0
    total_unsupported = 0
    for kept_item, skipped_item in results:
        if kept_item is not None:
            kept_files.append(kept_item)
        elif skipped_item is not None:
            skipped_items.append(skipped_item)
            if skipped_item["reason"] == "registered":
                total_registered += 1
            else:
                total_unsupported += 1

    return kept_files, {
        "registered": total_registered,
        "unsupported": total_unsupported,
        "items": skipped_items,
    }


def list_import_sources(
    file_paths: list[str],
    folder_paths: list[str],
    *,
    job_id: int | None = None,
    db: Session | None = None,
    screen_sources: bool = False,
    check_contents: bool = True,
    known_files: dict[str, tuple[int, bool]] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict:
    """List the files of a selection.

    ``known_files`` maps ``os.path.normcase`` of a normalized path to the size
    and online-only flag an earlier walk returned; those files are not looked
    up again. ``check_contents=False`` screens only what needs no file read.
    """
    files: list[dict] = []
    seen: set[str] = set()
    known_files = known_files or {}
    loose_paths = [_normalize_import_folder_path(path) for path in file_paths]
    discovered_files = 0
    total_bytes = 0
    for path in loose_paths:
        if is_cancelled is not None and is_cancelled():
            raise ImportOperationCancelled("Import scan cancelled.")
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                stage="scan",
                current_item_id="loose-files",
                current_item_label="Loose files",
            )
        io_path = source_io_path(path)
        key = os.path.normcase(str(path))
        known = known_files.get(key)
        if known is None and not io_path.is_file():
            raise HTTPException(404, f"File is missing: {path}")
        if not import_filename_allowed(path.name):
            raise HTTPException(
                400,
                f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {path.name}",
            )
        if key in seen:
            continue
        seen.add(key)
        # A file the Review's walk returned seconds ago keeps that record:
        # over a share each lookup is a round trip per file. Inspection still
        # reads the file itself and fails cleanly if it has gone since.
        size, online_only = known if known is not None else (
            _import_file_stat(io_path).st_size, path_cloud_only(io_path),
        )
        discovered_files += 1
        total_bytes += size
        files.append(
            {
                "path": str(path),
                "relative_path": path.name,
                "filename": path.name,
                "size": size,
                "online_only": online_only,
                "selection_root": {
                    "kind": "file",
                    "path": str(path),
                    "label": "Loose files",
                },
            }
        )
    if job_id is not None and loose_paths:
        background_jobs.record_result(
            job_id,
            "loose-files",
            status="ready",
            detail=f"Discovered {discovered_files} file{'s' if discovered_files != 1 else ''}",
        )
        background_jobs.update_job(job_id, discovered_files=discovered_files, total_bytes=total_bytes)

    if folder_paths:
        if is_cancelled is not None and is_cancelled():
            raise ImportOperationCancelled("Import scan cancelled.")
        folder_results: list[dict | None] = [None] * len(folder_paths)
        root_workers = min(8, max(1, len(folder_paths)))
        subdir_workers = max(1, 8 // root_workers)
        live_lock = threading.Lock()
        live_discovered = discovered_files
        live_bytes = total_bytes
        last_emit = 0.0

        def on_subdir_progress(delta_count: int, delta_bytes: int) -> None:
            nonlocal live_discovered, live_bytes, last_emit
            if job_id is None:
                return
            with live_lock:
                live_discovered += delta_count
                live_bytes += delta_bytes
                now = time.monotonic()
                if now - last_emit < 0.15:
                    return
                last_emit = now
                snapshot_count = live_discovered
                snapshot_bytes = live_bytes
            background_jobs.update_job(
                job_id,
                discovered_files=snapshot_count,
                total_bytes=snapshot_bytes,
            )

        def scan_root_task(raw_folder: str) -> dict:
            folder = _normalize_import_folder_path(raw_folder)
            return list_import_folder_files(
                folder,
                defer_header_recognition=screen_sources,
                normalized_root=True,
                max_subdir_workers=subdir_workers,
                is_cancelled=is_cancelled,
                on_progress=on_subdir_progress if job_id is not None else None,
            )

        executor = ThreadPoolExecutor(max_workers=root_workers)
        folder_futures = {
            executor.submit(scan_root_task, raw_folder): index
            for index, raw_folder in enumerate(folder_paths)
        }
        pending = set(folder_futures)
        shut_down = False
        try:
            while pending:
                if is_cancelled is not None and is_cancelled():
                    raise ImportOperationCancelled("Import scan cancelled.")
                done, pending = wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
                if is_cancelled is not None and is_cancelled():
                    raise ImportOperationCancelled("Import scan cancelled.")
                for future in done:
                    index = folder_futures[future]
                    listing = future.result()
                    folder_results[index] = listing
                    if job_id is not None:
                        root_count = len(listing["files"])
                        item_id = str(Path(folder_paths[index]).expanduser())
                        background_jobs.record_result(
                            job_id,
                            item_id,
                            status="ready",
                            detail=f"Discovered {root_count} file{'s' if root_count != 1 else ''}",
                        )
                        with live_lock:
                            snapshot_count = live_discovered
                            snapshot_bytes = live_bytes
                        background_jobs.update_job(
                            job_id,
                            discovered_files=snapshot_count,
                            total_bytes=snapshot_bytes,
                        )
        except Exception as exc:
            for future in pending:
                future.cancel()
            if isinstance(exc, ImportOperationCancelled):
                _shutdown_pool_cancelled(executor)
                shut_down = True
            else:
                executor.shutdown(wait=True)
                shut_down = True
            raise
        finally:
            if not shut_down:
                executor.shutdown(wait=True)

        for listing in folder_results:
            if listing is None:
                continue
            for item in listing["files"]:
                path = Path(item["path"])
                key = os.path.normcase(str(path))
                if key in seen:
                    continue
                seen.add(key)
                discovered_files += 1
                total_bytes += int(item["size"] or 0)
                files.append(dict(item))
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                discovered_files=discovered_files,
                total_bytes=total_bytes,
            )

    if screen_sources:
        files, skipped = _screen_import_source_candidates(
            files,
            db=db,
            job_id=job_id,
            is_cancelled=is_cancelled,
            check_contents=check_contents,
        )
        return {
            "root_path": None,
            "root_name": "Selected sources",
            "files": files,
            "skipped": skipped,
        }
    return {
        "root_path": None,
        "root_name": "Selected sources",
        "files": files,
    }


@router.post("/imports/inspect")
async def inspect_import_files(files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    previews = []
    for upload in files:
        original = _clean_filename(upload.filename or "")
        if not import_filename_allowed(original):
            raise HTTPException(
                400,
                f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {original}",
            )

        staged_name = f"{uuid.uuid4().hex}_{original}"
        staged_path = resolve_import_staged_path(staged_name)
        size = 0
        with staged_path.open("wb") as out:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                out.write(chunk)

        previews.append(
            _inspect_import_path(staged_path, db, staged_name=staged_name, expose_source_path=False)
        )
    return {"files": previews, "failures": []}


@router.post("/imports/inspect-paths")
def inspect_import_paths(req: ImportPathInspectRequest, db: Session = Depends(get_db)):
    job_id = None
    if req.job_token:
        items = [
            {"id": path, "label": Path(path).name or path}
            for path in req.paths
        ]
        known_sizes = req.known_sizes or {}
        total_bytes = 0
        for path in req.paths:
            known = known_sizes.get(path)
            if isinstance(known, int) and not isinstance(known, bool) and known >= 0:
                total_bytes += known
        job_id = background_jobs.create_job(
            kind="import_inspect",
            title="Inspecting import files",
            description="Checking identity and reading source metadata",
            total=len(req.paths),
            items=items,
            token=req.job_token,
        )
        background_jobs.update_job(
            job_id,
            stage="inspect",
            total_bytes=total_bytes,
            completed_bytes=0,
            phase="sampling",
            phase_current=0,
            phase_total=1,
            progress_percent=0.0,
            estimate_scope="total",
        )
    cancel_check = (
        (lambda: background_jobs.is_cancelled(job_id=job_id, token=req.job_token))
        if req.job_token is not None
        else None
    )
    if cancel_check is not None and cancel_check():
        if job_id is not None:
            background_jobs.update_job(job_id, status="cancelled")
        raise HTTPException(499, "Import inspection cancelled.")
    if not req.paths:
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                status="completed",
                completed=0,
                phase="completed",
                progress_percent=100.0,
            )
        return {"files": [], "failures": []}
    previews = []
    reading_completed_bytes = 0
    finalizing_bytes = 0
    completion_lock = threading.Lock()
    completed_inspections = 0
    try:
        match_snapshot = import_inspection.build_identity_snapshot(db)

        def report_outcome(outcome: import_inspection.FileInspectionOutcome) -> None:
            nonlocal reading_completed_bytes
            if job_id is None or outcome.inspection is None:
                return
            with completion_lock:
                reading_completed_bytes += max(0, int(outcome.inspection.size or 0))

        def report_completed(path_string: str) -> None:
            nonlocal completed_inspections
            if job_id is not None:
                with completion_lock:
                    completed_inspections += 1
                    completed = completed_inspections
                    current_bytes = reading_completed_bytes
                background_jobs.update_job(
                    job_id,
                    stage="inspect",
                    current_item_id=path_string,
                    current_item_label=Path(path_string).name or path_string,
                    completed=completed,
                    completed_bytes=current_bytes,
                )

        def report_phase(event: dict) -> None:
            if job_id is None:
                return
            values = {
                key: value
                for key, value in event.items()
                if key in {
                    "phase",
                    "phase_current",
                    "phase_total",
                    "completed_count",
                    "current_item_id",
                    "current_item_label",
                    "phase_detail",
                    "progress_percent",
                    "strategy",
                    "worker_count",
                    "sample_duration_seconds",
                    "estimated_total_seconds",
                    "estimate_scope",
                }
            }
            if "completed_count" in values:
                values["completed"] = values.pop("completed_count")
            background_jobs.update_job(job_id, **values)

        network_io = any(_is_likely_network_path(Path(path)) for path in req.paths)
        inspect_kwargs: dict = {
            "on_completed": report_completed,
            "on_outcome": report_outcome,
            "on_phase": report_phase,
            "is_cancelled": cancel_check,
            "network_io": network_io,
            "keep_copies": req.keep_copies,
        }
        # Spec 131 E: the setting is read once here, not in every worker.
        if not req.allow_online_only_download and not cloud_files.auto_download_enabled(db):
            inspect_kwargs["allow_online_only"] = False
            if req.allow_online_only_paths:
                inspect_kwargs["allow_online_only_paths"] = list(req.allow_online_only_paths)
        if req.read_mode != "safe":
            inspect_kwargs["read_mode"] = req.read_mode
        inspections = import_inspection.inspect_files(req.paths, **inspect_kwargs)
        if cancel_check is not None and cancel_check():
            raise import_inspection.ImportInspectionCancelled("Import inspection cancelled.")
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                phase="finalizing",
                phase_current=0,
                phase_total=len(inspections),
                phase_detail="Matching inspected identity and building the import review",
                current_item_id=None,
                current_item_label="Combining inspected identity and metadata",
                completed=len(inspections),
                progress_percent=90.0,
            )
        failures: list[dict[str, str]] = []
        for index, outcome in enumerate(inspections):
            if cancel_check is not None and cancel_check():
                raise import_inspection.ImportInspectionCancelled("Import inspection cancelled.")
            path_string = outcome.path
            from ..services import source_readability

            rejection = source_readability.known_rejection(path_string) if req.read_mode == "safe" else None
            if outcome.inspection is None or rejection is not None:
                failure_path = Path(outcome.path)
                error = rejection.error if rejection is not None else outcome.error or f"Could not inspect {failure_path.name or outcome.path}."
                failure = {
                    "path": outcome.path,
                    "filename": failure_path.name or outcome.path,
                    "error": error,
                }
                kind = rejection.kind if rejection is not None else outcome.error_kind
                if kind is not None:
                    failure["source_error_kind"] = kind
                if rejection is None and outcome.size is not None:
                    failure["size"] = outcome.size
                failures.append(failure)
                if job_id is not None:
                    background_jobs.update_item(
                        job_id,
                        outcome.path,
                        status="failed",
                        detail="File was not readable and was excluded from this import review",
                        error=error,
                    )
            else:
                inspected = outcome.inspection
                path = Path(path_string)
                preview = _inspect_import_path(
                    path,
                    db,
                    inspected=inspected,
                    match_snapshot=match_snapshot,
                    read_mode=req.read_mode,
                )
                previews.append(preview)
                finalizing_bytes += max(0, int(preview.get("size") or 0))
                if job_id is not None:
                    background_jobs.update_item(
                        job_id,
                        path_string,
                        status="ready",
                        detail="Identity and source metadata ready",
                    )
            if job_id is not None:
                background_jobs.update_job(
                    job_id,
                    completed_bytes=max(reading_completed_bytes, finalizing_bytes),
                    phase="finalizing",
                    phase_current=index + 1,
                    phase_total=len(inspections),
                    phase_detail="Matching inspected identity and building the import review",
                    current_item_id=path_string,
                    current_item_label=Path(path_string).name or path_string,
                    progress_percent=90.0 + (9.0 * (index + 1) / max(1, len(inspections))),
                )
        if job_id is not None:
            background_jobs.update_job(
                job_id,
                status="completed",
                phase="completed",
                phase_current=len(inspections),
                phase_total=len(inspections),
                phase_detail="Import review ready",
                progress_percent=100.0,
            )
        return {"files": previews, "failures": failures}
    except import_inspection.ImportInspectionCancelled as exc:
        if job_id is not None:
            background_jobs.update_job(job_id, status="cancelled")
        raise HTTPException(499, str(exc) or "Import inspection cancelled.") from exc
    except ValueError as exc:
        if job_id is not None:
            background_jobs.update_job(job_id, status="failed", error=_import_job_error(exc))
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        if job_id is not None:
            background_jobs.update_job(job_id, status="failed", error=_import_job_error(exc))
        raise


def _continuation_existing_source(
    link: TestFile,
    *,
    existing_test_id: int,
    input_order: int | None = None,
) -> dict:
    from ..services import analysis_engine

    sf = link.file
    header_meta = sf.header_meta or {}
    nominal = sf.nominal_capacity_mah
    capability = parsing.source_record_capability(sf)
    source = {
        "key": f"existing-{sf.id}",
        "kind": "existing",
        "read_mode": parsing.source_read_mode(sf),
        # Spec 131 review round 7 (H1): a registered science-equivalent cache
        # (gcpl22 after the gcpl23 bump) counts as present for an inspection.
        "expected_parser_version": analysis_engine.inspection_parser_identity(sf),
        "source_file_id": sf.id,
        "filename": sf.filename,
        "source_path": sf.path,
        "hash": sf.hash,
        "input_order": link.position if input_order is None else input_order,
        "existing_test_id": existing_test_id,
        "linked_test_id": link.test_id,
        "path_refresh_candidate": False,
        "unsupported_extension": False,
        "missing": sf.location_status == "offline",
        "unreadable": False,
        "changing": sf.location_status == "changing",
        "inspection_status": "pending",
        "start_time": sf.start_time,
        "device_info": sf.device_info,
        "channel": sf.channel,
        "barcode": sf.barcode,
        "remarks": sf.remarks,
        "nominal_capacity_mah": nominal,
        "active_mass_mg": sf.active_mass_mg,
        "protocol_signature": continuations.header_fields_from_metadata(
            {"raw": header_meta, "nominal_capacity_mah": nominal}
        ).get("protocol_signature"),
        "local_cycle_start": None,
        "local_cycle_end": None,
        "local_cycle_count": sf.cycle_count,
        "end_time": None,
        "location_status": sf.location_status,
        "parse_status": sf.parse_status,
        "row_count": sf.row_count,
        "canonical_cycling": bool(capability["canonical_cycling"]),
        "canonical_cycling_pending": capability["status"] == "pending",
        "metadata_only": bool(capability["metadata_only"]),
        "capability_warning": capability["warning"],
    }
    return continuations.enrich_source_timing(
        source,
        source_path=Path(sf.path) if sf.path else None,
        known_parser_identity=True,
        build_refusal=lambda: _existing_source_build_refusal(sf),
    )


def _existing_source_build_refusal(sf: SourceFile) -> str | None:
    """Why no cache build may start for a registered source with no cache (Spec 131 review round 7, H1).

    A build reads the whole file, so an online-only placeholder would download
    without the user's say: refused unless Download without asking is on. A
    network path is not stat'ed (placeholders are local OneDrive/SharePoint
    files); its build runs in the background as before, keyed on the stored
    identity so no header is read on the request thread.
    """
    if not sf.path or network_paths.is_network_path(sf.path):
        return None
    source_stat = source_location.stat_or_none(sf.path)
    if source_stat is None or not cloud_files.stat_cloud_only(source_stat):
        return None
    if cloud_files.auto_download_enabled(object_session(sf)):
        return None
    return cloud_files.online_only_refusal_text(sf.filename, source_stat.st_size)


def metadata_only_capability_detail(sf: SourceFile) -> dict[str, object]:
    capability = parsing.source_record_capability(sf)
    return {
        "code": "canonical_cycling_unavailable",
        "status": capability["status"],
        "metadata_only": capability["metadata_only"],
        "canonical_cycling": capability["canonical_cycling"],
        "requires_reinspection": capability["requires_reinspection"],
        "source_file_id": sf.id,
        "filename": sf.filename,
        "message": capability["warning"],
    }


def ensure_source_can_produce_canonical_cycling(sf: SourceFile) -> None:
    if parsing.source_record_metadata_only(sf):
        raise HTTPException(422, detail=metadata_only_capability_detail(sf))


def _continuation_staged_source(
    draft: ContinuationInspectSourceRequest,
    db: Session,
    *,
    existing_test_id: int | None,
    input_order: int,
) -> dict:
    filename = _clean_filename(Path(draft.source_path or draft.staged_name).name)
    unsupported = not import_filename_allowed(filename)
    source = {
        "key": draft.staged_name,
        "read_mode": draft.read_mode,
        "kind": "staged",
        "source_file_id": None,
        "filename": filename,
        "hash": None,
        "input_order": input_order,
        "existing_test_id": existing_test_id,
        "linked_test_id": None,
        "path_refresh_candidate": False,
        "unsupported_extension": unsupported,
        "missing": False,
        "unreadable": False,
        "changing": False,
        "inspection_status": "pending",
        "start_time": None,
        "end_time": None,
        "local_cycle_start": None,
        "local_cycle_end": None,
        "local_cycle_count": None,
        "protocol_signature": None,
        "device_info": None,
        "channel": None,
        "nominal_capacity_mah": None,
        "active_mass_mg": None,
        "canonical_cycling": True,
        "metadata_only": False,
        "capability_warning": None,
        "parse_status": "unparsed",
        "row_count": None,
    }
    if unsupported:
        source["inspection_status"] = "error"
        return source

    # Before an approval (Spec 126.17) a file that carries its inspection receipt is described from that
    # receipt and the cached header alone: the path is not resolved, statted or opened.
    memo_only = continuations.cache_scheduling_is_off() and bool(draft.source_path and draft.inspection)
    try:
        source_path = Path(draft.source_path) if memo_only else _continuation_read_path(draft)
    except ValueError as exc:
        source["inspection_status"] = "error"
        source["inspection_error"] = str(exc)
        source["unreadable"] = True
        source["unreadable_message"] = str(exc)
        return source

    # A browser continuation normally carries the server-issued inspection
    # receipt from the Inbox scan. Reuse that established content identity
    # with a stat-only guard while preparing the proposal; the final lifecycle
    # commit performs the one full fingerprint pass. Direct callers without a
    # receipt retain the original full identity read.
    inspection_values = _inspection_identity_values(draft.inspection)
    if memo_only and inspection_values:
        source_stat = SimpleNamespace(st_size=int(inspection_values["size"]), st_mtime_ns=int(inspection_values["mtime_ns"]))
        integrity = {"missing": False, "unreadable": False, "changing": False, "message": None,
                     "hash": inspection_values["hash"]}
    elif inspection_values:
        try:
            source_stat = _import_file_stat(source_path)
        except OSError as exc:
            integrity = {
                "missing": not source_path.exists(),
                "unreadable": True,
                "changing": False,
                "message": str(exc),
                "hash": inspection_values.get("hash"),
            }
        else:
            receipt_size = int(inspection_values["size"])
            receipt_mtime = inspection_values["mtime_ns"]
            changed_since_inspection = (
                source_stat.st_size != receipt_size
                or not _mtime_fingerprint_matches(receipt_mtime, source_stat.st_mtime_ns)
            )
            integrity = {
                "missing": False,
                "unreadable": False,
                "changing": changed_since_inspection,
                "message": None,
                "hash": inspection_values["hash"],
            }
    else:
        integrity = continuations.inspect_path_integrity(source_path)
    source["missing"] = integrity["missing"]
    source["unreadable"] = integrity["unreadable"]
    source["changing"] = integrity["changing"]
    if integrity["message"]:
        source["unreadable_message"] = integrity["message"]
    if integrity["missing"] or integrity["unreadable"] or integrity["changing"]:
        source["inspection_status"] = "error" if integrity["unreadable"] else "pending"
        if integrity.get("hash"):
            source["hash"] = integrity["hash"]
        return source

    file_hash = integrity["hash"]
    if not file_hash:
        source["inspection_status"] = "error"
        source["inspection_error"] = "Could not establish source identity"
        source["unreadable"] = True
        return source

    # A changed or unavailable receipt has already returned above.
    fingerprint = (parsing.SourceFingerprint(file_hash, source_stat.st_size, source_stat.st_mtime_ns)
                   if inspection_values else None)
    # Keep the established content identity on terminal semantic failures too;
    # the preview binds rejection notifications to this hash before pruning.
    source["hash"] = file_hash
    try:
        if memo_only:
            # The cached header alone: no support or known-rejection lookup, which would resolve and stat the file.
            meta = import_inspection.cached_header_metadata(
                fingerprint.hash, fingerprint.size, fingerprint.mtime_ns,
                **({"read_mode": draft.read_mode} if draft.read_mode != "safe" else {}),
            )
            if meta is None:
                return source  # the header was not kept: reading it is for after the approval
        else:
            meta = _continuation_header(source_path, fingerprint, draft.read_mode)
    except ValueError as exc:
        source["inspection_status"] = "error"
        source["inspection_error"] = str(exc)
        source["unreadable"] = True
        source["unreadable_message"] = str(exc)
        if (kind := parsing.source_rejection_kind(exc)) is not None:
            source["source_error_kind"] = kind
        return source
    header_fields = continuations.header_fields_from_metadata(meta)
    source.update(header_fields)
    source["expected_parser_version"] = parsing.current_parser_identity_for_extension(
        source_suffix(source_path), read_mode=draft.read_mode, header_meta=meta)
    source["hash"] = file_hash
    source["metadata_only"] = parsing.source_metadata_only(meta)
    source["canonical_cycling_pending"] = parsing.source_metadata_cycling_pending(meta)
    source["canonical_cycling"] = (
        not source["metadata_only"] and not source["canonical_cycling_pending"]
    )
    source["capability_warning"] = (
        parsing.source_metadata_only_message(meta)
        if source["metadata_only"]
        else parsing.source_metadata_only_message(meta)
        if source["canonical_cycling_pending"]
        else None
    )
    source["parse_status"] = "metadata_only" if source["metadata_only"] else "unparsed"

    existing = db.query(SourceFile).filter(SourceFile.hash == file_hash).first()
    if existing is not None:
        source["source_file_id"] = existing.id
        link = existing.test_link
        source["linked_test_id"] = link.test_id if link is not None else None
        if link is None and existing.path != str(source_path):
            source["path_refresh_candidate"] = True
        if existing.location_status == "changing":
            source["changing"] = True
            source["inspection_status"] = "error"
            return source

    if meta.get("error"):
        source["inspection_error"] = meta["error"]

    return continuations.enrich_source_timing(source, source_path=source_path)


def _ordered_continuation_sources(
    req: ContinuationInspectRequest,
    db: Session,
) -> tuple[list[dict], list[str]]:
    existing_sources: list[dict] = []
    if req.existing_test_id is not None:
        test = db.get(Test, req.existing_test_id)
        if test is None:
            raise HTTPException(404, "Existing test is missing")
        existing_sources = [
            _continuation_existing_source(link, existing_test_id=test.id)
            for link in sorted(test.file_links, key=lambda item: item.position)
        ]

    staged_sources: list[dict] = []
    staged_keys: list[str] = []
    for index, draft in enumerate(req.sources):
        staged_keys.append(draft.staged_name)
    try:
        continuations.validate_staged_keys(staged_keys)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)

    for index, draft in enumerate(req.sources):
        staged_sources.append(
            _continuation_staged_source(
                draft,
                db,
                existing_test_id=req.existing_test_id,
                input_order=index,
            )
        )

    if req.proposed_order is not None:
        existing_by_key = {source["key"]: source for source in existing_sources}
        if existing_by_key and set(req.proposed_order) == set(existing_by_key):
            existing_sources = [existing_by_key[key] for key in req.proposed_order]

    staged_by_key = {source["key"]: source for source in staged_sources}
    if req.proposed_order is not None and set(req.proposed_order) == set(staged_keys):
        ordered_staged = [staged_by_key[key] for key in req.proposed_order]
    else:
        ordered_staged = staged_sources

    return existing_sources + ordered_staged, staged_keys


def _raise_continuation_validation(exc: continuations.ContinuationValidationError) -> None:
    raise HTTPException(exc.status_code, exc.payload) from exc


def _inspect_cell_draft_chain(
    draft: ImportCellDraft,
    db: Session,
    *,
    existing_test_id: int | None = None,
) -> dict:
    sources = normalize_import_cell_sources(draft)
    inspect_req = ContinuationInspectRequest(
        sources=[
            ContinuationInspectSourceRequest(
                staged_name=source.staged_name,
                source_path=source.source_path,
                inspection=source.inspection,
                allow_metadata_only=source.allow_metadata_only,
                read_mode=source.read_mode,
            )
            for source in sources
        ],
        existing_test_id=existing_test_id,
        proposed_order=None,
    )
    ordered_sources, staged_keys = _ordered_continuation_sources(inspect_req, db)
    return continuations.analyze_continuation_chain(
        ordered_sources,
        staged_keys=staged_keys,
    )


def _test_sources_payload(test: Test) -> list[dict]:
    return [
        {
            "file_id": link.file_id,
            "position": link.position,
            "filename": link.file.filename,
            "hash_prefix": continuations.hash_prefix(link.file.hash),
        }
        for link in sorted(test.file_links, key=lambda item: item.position)
    ]


def _lifecycle_mutation_response(
    test: Test,
    cell: Cell,
    *,
    invalidated: dict,
    cache_jobs: dict | None = None,
) -> dict:
    return {
        "cell": {"id": cell.id, "name": cell.name},
        "test": {
            "id": test.id,
            "name": test.name,
            "sources": _test_sources_payload(test),
        },
        "tracked_source_id": analysis_usage.tracked_source_file_id(cell),
        "invalidated_analysis_ids": invalidated.get("analysis_ids", []),
        "queued_warmup_plots": invalidated.get("queued_plots", 0),
        "cache_jobs": cache_jobs or {},
    }


def _capture_import_source_fingerprint_or_error(
    source_path: Path,
    *,
    expected_hash: str | None,
) -> parsing.SourceFingerprint:
    try:
        return parsing.capture_source_fingerprint(
            source_path,
            expected_hash=expected_hash,
        )
    except parsing.SourceIdentityError as exc:
        raise HTTPException(
            409,
            {
                "code": "source_identity_changed" if expected_hash else "source_identity_unstable",
                "message": str(exc) or "The source changed during submission; inspect again.",
                "filename": source_path.name,
                "expected_hash_prefix": continuations.hash_prefix(expected_hash),
            },
        ) from exc


def _inspection_identity_values(inspection: object) -> dict[str, object]:
    """Return only the immutable identity receipt supplied by the client.

    Header metadata is intentionally not part of this payload.  The server
    owns the inspection cache and will reread the header when that cache has
    expired; accepting a browser-provided header would let registration bind
    scientific metadata to an identity the server never inspected.
    """

    if inspection is None:
        return {}
    if isinstance(inspection, ImportIdentityReceipt):
        return {
            "hash": inspection.hash,
            "size": int(inspection.size),
            "mtime_ns": inspection.mtime_ns,
        }
    if isinstance(inspection, dict):
        allowed = {"hash", "size", "mtime_ns", "read_mode"}
        extra = sorted(set(inspection) - allowed)
        if extra:
            raise HTTPException(
                400,
                {
                    "code": "invalid_inspection_receipt",
                    "message": "Inspection receipts may contain only source identity fields.",
                    "fields": extra,
                },
            )
        try:
            values = {
                "hash": str(inspection["hash"]),
                "size": int(inspection["size"]),
                "mtime_ns": inspection["mtime_ns"],
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                400,
                {
                    "code": "invalid_inspection_receipt",
                    "message": "Inspection receipts must contain hash, size, and mtime_ns.",
                },
            ) from exc
        if not values["hash"].strip():
            raise HTTPException(400, "Inspection receipt hash is required")
        return values
    raise HTTPException(400, "Inspection receipt is invalid")


def _established_source_fingerprint(
    source_path: Path,
    *,
    expected_hash: str | None,
    inspection: object = None,
    filename: str | None = None,
    source_stat: os.stat_result | None = None,
) -> parsing.SourceFingerprint:
    """Carry the server-established identity without rereading the bytes.

    Inspection already performed the establishment digest. Registration and
    continuation preparation therefore use the receipt hash plus a stat-only
    guard; the one full digest that follows is the final pre-commit check.
    Direct internal callers without an established hash retain the safe full
    capture fallback. ``source_stat`` reuses a stat the caller just took, so a
    network source pays one round trip instead of two (Spec 128 P1).
    """

    values = _inspection_identity_values(inspection)
    receipt_hash = str(values.get("hash") or "").strip().lower() or None
    supplied_hash = str(expected_hash or "").strip().lower() or None
    if receipt_hash and supplied_hash and receipt_hash != supplied_hash:
        raise HTTPException(
            409,
            {
                "code": "source_identity_changed",
                "message": "The inspection receipt does not match the inspected source identity.",
                "filename": filename or source_path.name,
            },
        )
    identity_hash = receipt_hash or supplied_hash
    if identity_hash is None:
        return _capture_import_source_fingerprint_or_error(
            source_path,
            expected_hash=None,
        )
    try:
        if source_stat is None:
            source_stat = source_path.stat()
    except OSError as exc:
        raise HTTPException(
            409,
            {
                "code": "source_identity_unstable",
                "message": "The source became unavailable during submission; inspect again.",
                "filename": filename or source_path.name,
            },
        ) from exc
    try:
        receipt_size = int(values["size"]) if values else None
    except (KeyError, TypeError, ValueError):
        receipt_size = None
    receipt_mtime = values.get("mtime_ns") if values else None
    if values and (
        receipt_size != source_stat.st_size
        or not _mtime_fingerprint_matches(receipt_mtime, source_stat.st_mtime_ns)
    ):
        raise HTTPException(
            409,
            {
                "code": "source_identity_unstable",
                "message": "The source changed since inspection; inspect again.",
                "filename": filename or source_path.name,
            },
        )
    return parsing.SourceFingerprint(
        identity_hash,
        source_stat.st_size,
        source_stat.st_mtime_ns,
    )


def _preview_source_fingerprint(
    source_path: Path,
    inspection: object,
) -> parsing.SourceFingerprint:
    """Resolve one preview identity using the same receipt/fingerprint rules as ordinary preview."""

    values = _inspection_identity_values(inspection)
    expected_hash = str(values.get("hash") or "").strip().lower() or None
    try:
        source_stat = _import_file_stat(source_path)
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc

    fingerprint_matches = bool(
        expected_hash
        and values.get("size") is not None
        and values.get("mtime_ns") is not None
        and int(values["size"]) == source_stat.st_size
        and _mtime_fingerprint_matches(values["mtime_ns"], source_stat.st_mtime_ns)
    )
    if fingerprint_matches:
        return parsing.SourceFingerprint(
            expected_hash,
            source_stat.st_size,
            source_stat.st_mtime_ns,
        )

    try:
        verified_hash = parsing.compute_hash(source_path).lower()
    except OSError as exc:
        raise HTTPException(422, "The source could not be hashed for preview.") from exc
    if expected_hash is not None and verified_hash != expected_hash:
        raise HTTPException(
            409,
            {
                "code": "source_changed",
                "message": "The source changed after inspection; inspect it again before previewing.",
                "filename": source_path.name,
                "expected_hash_prefix": expected_hash[:12],
                "actual_hash_prefix": verified_hash[:12],
            },
        )
    return parsing.SourceFingerprint(
        verified_hash,
        source_stat.st_size,
        source_stat.st_mtime_ns,
    )


def _continuation_preview_unavailable(
    *,
    code: str,
    message: str,
    sources: list[dict[str, str]],
    status_code: int,
) -> HTTPException:
    return HTTPException(
        status_code,
        {
            "code": code,
            "message": message,
            "sources": sources,
        },
    )


_CONTINUATION_PREVIEW_MAX_POINTS = 600


@router.post("/imports/quick-voltage-preview")
def quick_import_voltage_preview(req: ImportQuickVoltagePreviewRequest):
    """Display-only voltage plot before identity/header/cache inspection finishes."""
    source_path = resolved_source_io_path(req.source_path)
    if source_path.suffix.casefold() != ".ndax":
        raise HTTPException(400, "Quick voltage preview requires a Neware NDAX source.")
    try:
        before = source_path.stat()
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc
    if not source_path.is_file():
        raise HTTPException(404, "Source file is unavailable")
    warm_quick_preview_dependencies()
    preview = _build_fast_neware_voltage_preview(
        {
            "source_path": str(source_path),
            "source_key": str(source_path),
            "filename": source_path.name,
        },
        voltage_x_axis=req.voltage_x_axis,
        cycle_start=req.cycle_start,
        cycle_end=req.cycle_end,
    )
    try:
        after = source_path.stat()
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise HTTPException(409, "The source changed while its preview was being prepared.")
    return {"preview": preview}


@router.post("/imports/quick-excel-preview")
def quick_import_excel_preview(req: ImportQuickExcelPreviewRequest):
    """Preview a Neware workbook without waiting for identity or cache preparation."""
    source_path = resolved_source_io_path(req.source_path)
    if source_path.suffix.casefold() != ".xlsx":
        raise HTTPException(400, "Quick Excel preview requires a Neware .xlsx source.")
    try:
        before = source_path.stat()
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc
    if not source_path.is_file():
        raise HTTPException(404, "Source file is unavailable")
    warm_quick_preview_dependencies()
    try:
        source = {
            "source_path": str(source_path),
            "source_key": str(source_path),
            "filename": source_path.name,
        }
        if req.quantity == "voltage":
            excel = _load_neware_excel()
            summary = excel.read_preview_data(
                str(source_path), quantity="capacity_bundle"
            )
            if summary is None:
                preview = None
            else:
                cycle_count = int(summary["cycle_count"])
                if req.cycle_start is None and req.cycle_end is None:
                    cycle_start = max(1, cycle_count - 19)
                    cycle_end = cycle_count
                else:
                    cycle_start = max(1, int(req.cycle_start or 1))
                    cycle_end = min(
                        cycle_count,
                        max(cycle_start, int(req.cycle_end or cycle_start)),
                    )
                cache_key = (
                    str(source_path),
                    before.st_size,
                    before.st_mtime_ns,
                    "voltage-pair-v1",
                    cycle_start,
                    cycle_end,
                )
                builder = False
                while True:
                    with _quick_excel_preview_cache_lock:
                        previews = _quick_excel_preview_cache.get(cache_key)
                        if previews is not None:
                            _quick_excel_preview_cache.move_to_end(cache_key)
                            break
                        ready = _quick_excel_preview_inflight.get(cache_key)
                        if ready is None:
                            ready = threading.Event()
                            _quick_excel_preview_inflight[cache_key] = ready
                            builder = True
                            break
                    ready.wait()
                if builder:
                    try:
                        previews = _build_fast_neware_excel_voltage_preview_pair(
                            source,
                            cycle_start=cycle_start,
                            cycle_end=cycle_end,
                        )
                        if previews is not None:
                            with _quick_excel_preview_cache_lock:
                                _quick_excel_preview_cache[cache_key] = previews
                                _quick_excel_preview_cache.move_to_end(cache_key)
                                while len(_quick_excel_preview_cache) > _QUICK_EXCEL_PREVIEW_CACHE_LIMIT:
                                    _quick_excel_preview_cache.popitem(last=False)
                    finally:
                        with _quick_excel_preview_cache_lock:
                            _quick_excel_preview_inflight.pop(cache_key).set()
                preview = previews.get(req.voltage_x_axis) if previews is not None else None
        else:
            preview = _build_fast_neware_excel_preview(
                source,
                quantity=req.quantity,
                voltage_x_axis=req.voltage_x_axis,
                cycle_start=req.cycle_start,
                cycle_end=req.cycle_end,
            )
    except Exception as exc:
        logger.exception("Quick Neware Excel preview failed for %s", source_path.name)
        raise HTTPException(422, f"Neware Excel preview could not be prepared: {exc}") from exc
    try:
        after = source_path.stat()
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise HTTPException(409, "The source changed while its preview was being prepared.")
    return {"preview": preview}


def _build_fast_neware_voltage_preview(
    source: dict[str, str],
    *,
    voltage_x_axis: Literal["time", "capacity"],
    cycle_start: int | None,
    cycle_end: int | None,
) -> dict | None:
    """Build an early display-only preview from a simple Neware NDAX member."""
    selected = fast_neware.read_recent_ndax_raw_for_preview(
        source["source_path"],
        cycle_start=cycle_start,
        cycle_end=cycle_end,
    )
    if selected is None:
        return None
    prepared = continuation_preview.prepare_segmented_raw(
        [selected.raw],
        time_origins_s=[selected.time_origin_s],
    )
    preview = continuation_preview.voltage_preview_from_raw(
        prepared,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
        x_axis=voltage_x_axis,
    )
    cycle_count = selected.cycle_count
    return {
        "quantity": "voltage",
        "label": "Voltage (V)",
        "cycle_count": cycle_count,
        "x_label": "Capacity (mAh)" if voltage_x_axis == "capacity" else "Time (s)",
        "interpretation": "source_chain",
        "segments": [
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "x": preview["x"],
                "y": preview["y"],
                **({"current_ma": preview["current_ma"]} if "current_ma" in preview else {}),
                **({"display_break_before": preview["display_break_before"]} if "display_break_before" in preview else {}),
                "global_cycle_start": 1 if cycle_count else None,
                "global_cycle_end": cycle_count or None,
                "source_cycle_start": 1 if cycle_count else None,
                "source_cycle_end": cycle_count or None,
                "source_cycle_count": cycle_count,
                "display_x_start": preview["x_start"],
                "display_x_end": preview["x_end"],
                "coulombic_efficiency_x": [],
                "coulombic_efficiency_pct": [],
            }
        ],
    }


def _build_fast_neware_capacity_bundle_preview(
    source: dict[str, str],
    *,
    cycle_start: int | None,
    cycle_end: int | None,
) -> dict | None:
    """Build exact full-range charge/discharge/CE points from a simple NDAX."""
    selected = fast_neware.read_ndax_capacity_ce_for_preview(source["source_path"])
    if selected is None:
        return None
    cycles = selected.cycles
    requested_start = max(1, int(cycle_start or 1))
    requested_end = max(
        requested_start,
        int(cycle_end or selected.cycle_count),
    )
    cycles = cycles[
        pd.to_numeric(cycles["cycle"], errors="coerce").between(
            requested_start, requested_end
        )
    ]
    discharge = capacity_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
        quantity="discharge_capacity_mah",
    )
    charge = capacity_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
        quantity="charge_capacity_mah",
    )
    efficiency = capacity_efficiency_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
    )
    return {
        "quantity": "capacity_bundle",
        "label": "Capacity (mAh)",
        "cycle_count": selected.cycle_count,
        "x_label": "Cycle number (source_chain)",
        "interpretation": "source_chain",
        "segments": [
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "x": discharge["x"],
                "y": discharge["y"],
                "charge_capacity_x": charge["x"],
                "charge_capacity_y": charge["y"],
                "discharge_capacity_x": discharge["x"],
                "discharge_capacity_y": discharge["y"],
                "global_cycle_start": 1,
                "global_cycle_end": selected.cycle_count,
                "source_cycle_start": 1,
                "source_cycle_end": selected.cycle_count,
                "source_cycle_count": selected.cycle_count,
                "display_x_start": discharge["x"][0] if discharge["x"] else None,
                "display_x_end": discharge["x"][-1] if discharge["x"] else None,
                "coulombic_efficiency_x": efficiency["x"],
                "coulombic_efficiency_pct": efficiency["y"],
            }
        ],
    }


def _build_fast_neware_excel_preview(
    source: dict[str, str],
    *,
    quantity: Literal["voltage", "capacity_bundle"],
    voltage_x_axis: Literal["time", "capacity"],
    cycle_start: int | None,
    cycle_end: int | None,
) -> dict | None:
    if quantity == "voltage":
        previews = _build_fast_neware_excel_voltage_preview_pair(
            source,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
        )
        return previews.get(voltage_x_axis) if previews is not None else None
    selected = _load_neware_excel().read_preview_data(
        source["source_path"], quantity=quantity,
        cycle_start=cycle_start, cycle_end=cycle_end,
        voltage_x_axis=voltage_x_axis,
    )
    if selected is None:
        return None
    cycle_count = int(selected["cycle_count"])
    cycles = selected["cycles"]
    cycle_ids = pd.to_numeric(cycles["cycle"], errors="coerce")
    valid_cycle_ids = cycle_ids.dropna()
    cycle_id_start = int(valid_cycle_ids.min()) if not valid_cycle_ids.empty else None
    cycle_id_end = int(valid_cycle_ids.max()) if not valid_cycle_ids.empty else None
    if cycle_id_start is None or cycle_id_end is None:
        cycles = cycles.iloc[0:0]
    else:
        requested_start = max(
            cycle_id_start,
            int(cycle_start if cycle_start is not None else cycle_id_start),
        )
        requested_end = min(
            cycle_id_end,
            max(
                requested_start,
                int(cycle_end if cycle_end is not None else cycle_id_end),
            ),
        )
        cycles = cycles.loc[cycle_ids.between(requested_start, requested_end)]
    discharge = capacity_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
        quantity="discharge_capacity_mah",
    )
    charge = capacity_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
        quantity="charge_capacity_mah",
    )
    efficiency = capacity_efficiency_preview_from_cycles(
        cycles,
        max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
    )
    return {
        "quantity": "capacity_bundle",
        "label": "Capacity (mAh)",
        "cycle_count": cycle_count,
        "x_label": "Cycle number (source_chain)",
        "interpretation": "source_chain",
        "segments": [
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "x": discharge["x"],
                "y": discharge["y"],
                "charge_capacity_x": charge["x"],
                "charge_capacity_y": charge["y"],
                "discharge_capacity_x": discharge["x"],
                "discharge_capacity_y": discharge["y"],
                "global_cycle_start": cycle_id_start,
                "global_cycle_end": cycle_id_end,
                "source_cycle_start": cycle_id_start,
                "source_cycle_end": cycle_id_end,
                "source_cycle_count": cycle_count,
                "display_x_start": discharge["x"][0] if discharge["x"] else None,
                "display_x_end": discharge["x"][-1] if discharge["x"] else None,
                "coulombic_efficiency_x": efficiency["x"],
                "coulombic_efficiency_pct": efficiency["y"],
            }
        ],
    }


def _build_fast_neware_excel_voltage_preview_pair(
    source: dict[str, str],
    *,
    cycle_start: int | None,
    cycle_end: int | None,
) -> dict[str, dict] | None:
    selected = _load_neware_excel().read_preview_data(
        source["source_path"],
        quantity="voltage",
        cycle_start=cycle_start,
        cycle_end=cycle_end,
        voltage_x_axis="time",
    )
    if selected is None:
        return None
    raw = selected["raw"]
    prepared = continuation_preview.prepare_segmented_raw(
        [raw],
        time_origins_s=[selected["time_origin_s"]],
    )
    cycle_start_value = int(selected["cycle_start"])
    cycle_end_value = int(selected["cycle_end"])
    previews: dict[str, dict] = {}
    for axis in ("time", "capacity"):
        axis_preview = continuation_preview.voltage_preview_from_raw(
            prepared,
            max_points=_CONTINUATION_PREVIEW_MAX_POINTS,
            x_axis=axis,
        )
        previews[axis] = {
            "quantity": "voltage",
            "label": "Voltage (V)",
            "cycle_count": int(selected["cycle_count"]),
            "x_label": "Capacity (mAh)" if axis == "capacity" else "Time (s)",
            "interpretation": "source_chain",
            "segments": [
                {
                    "source_key": source["source_key"],
                    "filename": source["filename"],
                    "x": axis_preview["x"],
                    "y": axis_preview["y"],
                    **({"current_ma": axis_preview["current_ma"]} if "current_ma" in axis_preview else {}),
                **({"display_break_before": axis_preview["display_break_before"]} if "display_break_before" in axis_preview else {}),
                    "global_cycle_start": cycle_start_value,
                    "global_cycle_end": cycle_end_value,
                    "source_cycle_start": cycle_start_value,
                    "source_cycle_end": cycle_end_value,
                    "source_cycle_count": int(selected["cycle_count"]),
                    "display_x_start": axis_preview["x_start"],
                    "display_x_end": axis_preview["x_end"],
                    "coulombic_efficiency_x": [],
                    "coulombic_efficiency_pct": [],
                }
            ],
        }
    return previews


def _build_continuation_preview(
    ordered_sources: list[dict[str, str]],
    *,
    quantity: str | None = None,
    interpretation: Literal["source_chain", "stitched"] = "source_chain",
    voltage_x_axis: Literal["time", "capacity"] = "time",
    cycle_start: int | None = None,
    cycle_end: int | None = None,
) -> dict:
    """Build bounded source-segmented display points from prepared caches.

    ``source_chain`` delegates cycle numbering to the existing authoritative
    stitcher.  ``stitched`` is deliberately preview-only: it reads raw caches,
    infers contiguous charge/discharge cycles, and never publishes a modified
    cache or changes analysis semantics.
    """

    refs = [
        stitch.CachedSourceRef(
            file_hash=source["hash"],
            parser_version=source["parser_version"],
        )
        for source in ordered_sources
    ]
    cycle_count: int | None = None
    if stitch._has_interleaved_gcpl_pair(refs):
        # A proven interleaved acquisition has one scientific interpretation,
        # shared by import and analysis. Do not concatenate its files end to end.
        result = _build_stitched_continuation_preview(
            ordered_sources, quantity=quantity, voltage_x_axis=voltage_x_axis,
            cycle_start=cycle_start, cycle_end=cycle_end,
        )
        result["interpretation"] = interpretation
        result["cycle_identity_source"] = "acquisition_charge_discharge_pairs"
        return result
    if quantity == "voltage":
        # Voltage is a raw-measurement view and must remain available even
        # when canonical cycle summaries are absent or metadata-only.
        cycles = pd.DataFrame()
        stitched_segments = []
        missing: list[str] = []
        cycle_cache_complete = False
        try:
            voltage_cycle_rows, voltage_cycle_segments, voltage_cycle_missing = (
                stitch.stitch_cycles(refs, CALC_VERSION)
            )
            if (
                not voltage_cycle_missing
                and not voltage_cycle_rows.empty
                and "cycle" in voltage_cycle_rows.columns
            ):
                cycle_ids = pd.to_numeric(
                    voltage_cycle_rows["cycle"], errors="coerce"
                ).dropna()
                cycle_count = int(cycle_ids.max()) if not cycle_ids.empty else 0
            else:
                voltage_cycle_rows = pd.DataFrame()
                voltage_cycle_segments = []
        except Exception:
            # Raw voltage previews remain useful if cycle summaries are not
            # ready or cannot provide an authoritative source-cycle mapping.
            voltage_cycle_rows = pd.DataFrame()
            voltage_cycle_segments = []
    else:
        cycles, stitched_segments, missing = stitch.stitch_cycles(refs, CALC_VERSION)
        cycle_cache_complete = not missing and stitch.stitch_metadata(cycles)["complete"]
        voltage_cycle_rows = pd.DataFrame()
        voltage_cycle_segments = []
    cycle_note = None
    if quantity != "voltage" and cycle_cache_complete:
        from ..services import analysis_cycle_pairing

        missing_phases, initial_discharge = analysis_cycle_pairing.missing_programmed_phases(
            refs, stitched_segments, cycles.attrs.get("cross_source_cp_cycle_ids", []))
        if missing_phases and cycles.empty:
            return _build_stitched_continuation_preview(ordered_sources, quantity=quantity,
                cycle_start=cycle_start, cycle_end=cycle_end)
        mixed_runs = (analysis_cycle_pairing.supplement_programmed_runs(refs, cycles, stitched_segments)
                      if missing_phases and not cycles.empty else None)
        if mixed_runs is not None:
            cycles, stitched_segments, cycle_note = mixed_runs.cycles.copy(), mixed_runs.segments, mixed_runs.note
            # Draw pairs spanning two sources once, at their completing source.
            ends = mixed_runs.raw.loc[mixed_runs.raw.cycle.gt(0)].groupby("cycle").segment.last()
            cycles["segment"] = cycles.segment.fillna(cycles.cycle.map(ends))
        elif initial_discharge and not cycles.empty:
            cycle_note = "The initial discharge is excluded from programmed cycle totals and remains in the time plot."
        elif missing_phases:
            cycle_note = "Some measured phases have no programmed cycle."
    if quantity != "voltage" and not cycle_cache_complete:
        missing_hashes = set(missing)
        missing_sources = [
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "kind": "cache_incomplete",
                "reason": "The prepared cycle cache is missing or incomplete.",
            }
            for source in ordered_sources
            if source["hash"] in missing_hashes
        ]
        if not missing_sources:
            missing_sources = [
                {
                    "source_key": source["source_key"],
                    "filename": source["filename"],
                    "reason": "The prepared cycle cache is missing or incomplete.",
                }
                for source in ordered_sources
            ]
        raise _continuation_preview_unavailable(
            code="continuation_cache_incomplete",
            message="The combined preview is not ready; inspect continuity again before previewing.",
            sources=missing_sources,
            status_code=409,
        )

    segment_limit = max(2, _CONTINUATION_PREVIEW_MAX_POINTS // max(1, len(ordered_sources)))
    metadata_by_segment = {int(item["segment"]): item for item in stitched_segments}
    complete_bundle = quantity == "capacity_bundle" and cycle_start is None and cycle_end is None
    requested_start = max(1, int(cycle_start or 1))
    requested_end = max(requested_start, int(cycle_end or requested_start))
    if quantity != "voltage" and "cycle" in cycles.columns and not cycles.empty:
        full_cycle_ids = pd.to_numeric(cycles["cycle"], errors="coerce").dropna()
        cycle_count = int(full_cycle_ids.max()) if not full_cycle_ids.empty else 0

    if quantity == "voltage":
        global_cycle_sources: dict[int, set[int]] = {}
        has_cycle_range = cycle_start is not None or cycle_end is not None
        bounded_cycle_range = (
            has_cycle_range
            and cycle_count is not None
            and cycle_count > 0
            and not (requested_start <= 1 and requested_end >= cycle_count)
        )
        if (
            bounded_cycle_range
            and not voltage_cycle_rows.empty
            and {"segment", "source_cycle", "cycle"}.issubset(voltage_cycle_rows.columns)
        ):
            selected_cycles = voltage_cycle_rows[
                pd.to_numeric(voltage_cycle_rows["cycle"], errors="coerce").between(
                    requested_start, requested_end
                )
            ]
            global_cycle_sources = {
                int(segment): set(
                    pd.to_numeric(rows["source_cycle"], errors="coerce")
                    .dropna()
                    .astype(int)
                )
                for segment, rows in selected_cycles.groupby("segment", sort=False)
            }

        raw_frames: list[pd.DataFrame | None] = []
        time_origins: list[float | None] = []
        use_indexed_window = (
            len(refs) == 1
            and bounded_cycle_range
            and bool(global_cycle_sources.get(0))
        )
        if use_indexed_window:
            ref = refs[0]
            selected_local_cycles = set(global_cycle_sources[0])
            raw_index = cache.load_raw_layout_index(ref.file_hash, ref.parser_version)
            if raw_index is not None:
                available_cycles = set(raw_index.get("observed_source_cycles") or [])
                selected_local_cycles.intersection_update(available_cycles)
                time_origin = raw_index.get("preview_time_origin_s")
                available_columns = set(raw_index.get("raw_column_names") or [])
                preview_columns = [
                    column
                    for column in (
                        "record_index",
                        "cycle",
                        "step",
                        "step_index",
                        "status",
                        "time_s",
                        "total_time_s",
                        "measurement_type",
                        "cycle_complete",
                        "current_ma",
                        "voltage_v",
                        "charge_capacity_mah",
                        "discharge_capacity_mah",
                        "capacity_mah",
                        "maccor_standby_phase",
                        "acquisition_segment",
                        "mpr_elapsed_time_s",
                        "mpr_acquisition_segment",
                        "biologic_mb_time_s",
                    )
                    if column in available_columns
                ]
                if selected_local_cycles and time_origin is not None and preview_columns:
                    selected_raw = cache.load_raw_cycles(
                        ref.file_hash,
                        ref.parser_version,
                        selected_local_cycles,
                        preview_columns,
                    )
                    if selected_raw is not None:
                        raw_frames = [selected_raw]
                        time_origins = [float(time_origin)]

        if not raw_frames:
            raw_frames = [cache.load_raw(ref.file_hash, ref.parser_version) for ref in refs]
            time_origins = [None] * len(raw_frames)
        missing_sources = [
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "kind": "raw_cache_incomplete",
                "reason": "The prepared raw cache is missing or incomplete for the voltage preview.",
            }
            for source, frame in zip(ordered_sources, raw_frames)
            if frame is None
        ]
        if missing_sources:
            raise _continuation_preview_unavailable(
                code="continuation_cache_incomplete",
                message="The voltage preview is not ready; inspect continuity again before previewing.",
                sources=missing_sources,
                status_code=409,
            )
        prepared_raw = continuation_preview.prepare_segmented_raw(
            [frame for frame in raw_frames if frame is not None],
            time_origins_s=time_origins,
        )
        if (len(refs) > 1 and bounded_cycle_range and not voltage_cycle_rows.empty
                and {"segment", "source_cycle", "cycle"}.issubset(voltage_cycle_rows.columns)
                and "source_cycle" in prepared_raw):
            # A source may have measured voltage but no row in the cycle summary.
            mapping = voltage_cycle_rows.set_index(["segment", "source_cycle"])["cycle"]
            keys = pd.MultiIndex.from_frame(prepared_raw[["segment", "source_cycle"]])
            display_cycles = pd.Series(mapping.reindex(keys).to_numpy(), index=prepared_raw.index)
            prepared_raw = prepared_raw.iloc[continuation_preview.recorded_cycle_window(
                display_cycles, requested_start, requested_end,
            )]
            global_cycle_sources = {}
        raw_by_segment = {
            segment_index: prepared_raw[prepared_raw["segment"] == segment_index]
            for segment_index in range(len(ordered_sources))
        }
        raw_cycle_extent = sum(
            pd.to_numeric(frame.get("source_cycle", pd.Series(dtype="float64")), errors="coerce").nunique()
            for frame in raw_by_segment.values()
        )
        if cycle_count is None and raw_cycle_extent > 0:
            cycle_count = int(raw_cycle_extent)
        selected_quantity, label = "voltage", "Voltage (V)"
    else:
        selected_quantity, label = _capacity_quantity_and_label(cycles, quantity)
        raw_by_segment = {}

    response_segments = []
    for segment_index, source in enumerate(ordered_sources):
        metadata = metadata_by_segment.get(segment_index)
        if metadata is None and selected_quantity == "voltage":
            metadata = {
                "cycle_start": None,
                "cycle_end": None,
                "source_cycle_start": None,
                "source_cycle_end": None,
                "source_cycle_count": 0,
            }
        if metadata is None:
            raise _continuation_preview_unavailable(
                code="continuation_cache_incomplete",
                message="The combined preview is not ready; inspect continuity again before previewing.",
                sources=[
                    {
                        "source_key": source["source_key"],
                        "filename": source["filename"],
                        "kind": "cache_incomplete",
                        "reason": "The source segment is missing from the stitched cache.",
                    }
                ],
                status_code=409,
            )
        if selected_quantity == "voltage":
            segment_raw = raw_by_segment.get(segment_index, pd.DataFrame())
            if global_cycle_sources and "source_cycle" in segment_raw.columns:
                segment_raw = segment_raw[
                    pd.to_numeric(segment_raw["source_cycle"], errors="coerce")
                    .isin(global_cycle_sources.get(segment_index, set()))
                ]
            segment_preview = continuation_preview.voltage_preview_from_raw(
                segment_raw,
                max_points=segment_limit,
                x_axis=voltage_x_axis,
            )
            efficiency_preview = {"x": [], "y": []}
            capacity_preview_fields = {}
        else:
            segment_frame = cycles[cycles["segment"] == segment_index]
            complete_bundle = complete_bundle and len(segment_frame) <= segment_limit
            if (cycle_start is not None or cycle_end is not None) and "cycle" in segment_frame.columns:
                segment_frame = segment_frame[
                    pd.to_numeric(segment_frame["cycle"], errors="coerce").between(requested_start, requested_end)
                ]
            if quantity == "capacity_bundle":
                discharge_preview = capacity_preview_from_cycles(
                    segment_frame,
                    max_points=segment_limit,
                    quantity="discharge_capacity_mah",
                )
                charge_preview = capacity_preview_from_cycles(
                    segment_frame,
                    max_points=segment_limit,
                    quantity="charge_capacity_mah",
                )
                segment_preview = discharge_preview
                capacity_preview_fields = {
                    "charge_capacity_x": charge_preview["x"],
                    "charge_capacity_y": charge_preview["y"],
                    "discharge_capacity_x": discharge_preview["x"],
                    "discharge_capacity_y": discharge_preview["y"],
                }
            else:
                segment_preview = capacity_preview_from_cycles(
                    segment_frame,
                    max_points=segment_limit,
                    quantity=selected_quantity,
                )
                capacity_preview_fields = {}
            efficiency_preview = capacity_efficiency_preview_from_cycles(
                segment_frame,
                max_points=segment_limit,
            )
        segment_points = segment_preview.get("x") or []
        display_x_start = segment_preview.get("x_start")
        display_x_end = segment_preview.get("x_end")
        if display_x_start is None:
            display_x_start = segment_points[0] if segment_points else (
                metadata["cycle_start"] if selected_quantity != "voltage" else None
            )
        if display_x_end is None:
            display_x_end = segment_points[-1] if segment_points else (
                metadata["cycle_end"] if selected_quantity != "voltage" else None
            )
        response_segments.append(
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "x": segment_preview["x"],
                "y": segment_preview["y"],
                **capacity_preview_fields,
                **({"current_ma": segment_preview["current_ma"]} if "current_ma" in segment_preview else {}),
                **({"display_break_before": segment_preview["display_break_before"]} if "display_break_before" in segment_preview else {}),
                "global_cycle_start": metadata["cycle_start"],
                "global_cycle_end": metadata["cycle_end"],
                "source_cycle_start": metadata["source_cycle_start"],
                "source_cycle_end": metadata["source_cycle_end"],
                "source_cycle_count": metadata["source_cycle_count"],
                "display_x_start": display_x_start,
                "display_x_end": display_x_end,
                "coulombic_efficiency_x": efficiency_preview["x"],
                "coulombic_efficiency_pct": efficiency_preview["y"],
            }
        )
    return {
        "quantity": selected_quantity,
        "label": label,
        "cycle_count": cycle_count,
        "x_label": (
            "Capacity (mAh)" if selected_quantity == "voltage" and voltage_x_axis == "capacity"
            else "Time (s)"
            if selected_quantity == "voltage"
            else f"Cycle number ({interpretation})"
        ),
        "interpretation": interpretation,
        **({"cycle_points_complete": True} if complete_bundle else {}),
        **({"cycle_note": cycle_note} if cycle_note else {}),
        "segments": response_segments,
    }


def _build_stitched_continuation_preview(
    ordered_sources: list[dict[str, str]],
    *,
    quantity: str | None,
    voltage_x_axis: Literal["time", "capacity"] = "time",
    cycle_start: int | None = None,
    cycle_end: int | None = None,
    discharge_first: bool = False,
) -> dict:
    """Build the explicit preview-only contiguous-cycle interpretation."""

    refs = [
        stitch.CachedSourceRef(
            file_hash=source["hash"],
            parser_version=source["parser_version"],
        )
        for source in ordered_sources
    ]
    from ..services import analysis_cycle_pairing

    try:
        prepared = continuation_preview.load_stitched_preview(refs, discharge_first=discharge_first)
    except continuation_preview.MissingPreviewRows as exc:
        raise _continuation_preview_unavailable(
            code="continuation_cache_incomplete",
            message="The stitched preview is not ready; inspect continuity again before previewing.",
            sources=[{
                "source_key": ordered_sources[i]["source_key"],
                "filename": ordered_sources[i]["filename"],
                "kind": "raw_cache_incomplete",
                "reason": "The prepared raw cache is missing or incomplete for the stitched preview.",
            } for i in exc.positions],
            status_code=409,
        ) from exc
    if prepared.inference_error is not None and quantity != "voltage":
        raise _continuation_preview_unavailable(
            code="continuation_cycle_inference_unavailable",
            message="The stitched preview cannot infer contiguous cycles from these sources.",
            sources=[
                {
                    "source_key": source["source_key"],
                    "filename": source["filename"],
                    "kind": "cycle_inference_unavailable",
                    "reason": prepared.inference_error,
                }
                for source in ordered_sources
            ],
            status_code=422,
        )

    merged = prepared.raw
    voltage_cycle_identity_available = prepared.inference_error is None
    detected = merged.attrs.get("current_detected", False)
    merged_cycles = pd.DataFrame() if quantity == "voltage" else prepared.cycle_summary()
    if quantity == "voltage" and voltage_cycle_identity_available and "cycle" in merged.columns:
        full_cycle_ids = pd.to_numeric(merged["cycle"], errors="coerce").dropna()
        cycle_count: int | None = int(full_cycle_ids.max()) if not full_cycle_ids.empty else 0
    elif quantity == "voltage" and any(prepared.unresolved):
        cycle_count = None
    elif quantity != "voltage" and "cycle" in merged_cycles.columns and not merged_cycles.empty:
        full_cycle_ids = pd.to_numeric(merged_cycles["cycle"], errors="coerce").dropna()
        cycle_count = int(full_cycle_ids.max()) if not full_cycle_ids.empty else 0
    else:
        cycle_count = sum(count for _, _, count in prepared.local_cycles)
    if quantity == "voltage":
        selected_quantity, label = "voltage", "Voltage (V)"
    else:
        selected_quantity, label = _capacity_quantity_and_label(merged_cycles, quantity)
    requested_start = max(1, int(cycle_start or 1))
    requested_end = max(requested_start, int(cycle_end or requested_start))
    if (cycle_start is not None or cycle_end is not None) and quantity != "voltage" and "cycle" in merged_cycles.columns:
        merged_cycles = merged_cycles[
            pd.to_numeric(merged_cycles["cycle"], errors="coerce").between(requested_start, requested_end)
        ]
    segment_limit = max(2, _CONTINUATION_PREVIEW_MAX_POINTS // max(1, len(ordered_sources)))
    response_segments = []
    complete_bundle = quantity == "capacity_bundle" and cycle_start is None and cycle_end is None

    voltage_window = None
    if (quantity == "voltage" and voltage_cycle_identity_available and "cycle" in merged
            and (cycle_start is not None or cycle_end is not None)):
        voltage_window = continuation_preview.recorded_cycle_window(merged["cycle"], requested_start, requested_end)

    for segment_index, source in enumerate(ordered_sources):
        source_rows = prepared.segment_rows[segment_index]
        full_segment_frame = merged.iloc[source_rows]
        segment_frame = full_segment_frame if voltage_window is None else full_segment_frame.iloc[voltage_window[source_rows]]
        local_start, local_end, local_count = prepared.local_cycles[segment_index]
        global_cycles = (
            pd.to_numeric(full_segment_frame["cycle"], errors="coerce").dropna()
            if "cycle" in full_segment_frame.columns
            else pd.Series(dtype="float64")
        )
        if prepared.unresolved[segment_index]:
            if not detected:
                global_cycles = global_cycles.iloc[:0]
            local_start, local_end, local_count = None, None, 0
        if detected or merged.attrs.get("cross_source_gcpl_cycle_ids"):
            global_cycles = global_cycles[global_cycles.gt(0)]
        if selected_quantity == "voltage":
            segment_preview = continuation_preview.voltage_preview_from_raw(
                segment_frame,
                max_points=segment_limit,
                x_axis=voltage_x_axis,
            )
            efficiency_preview = {"x": [], "y": []}
            capacity_preview_fields = {}
        else:
            if merged_cycles.empty or "segment" not in merged_cycles.columns:
                segment_cycles = merged_cycles
            else:
                segment_cycles = merged_cycles[merged_cycles["segment"] == segment_index]
            if quantity == "capacity_bundle":
                complete_bundle = complete_bundle and len(segment_cycles) <= segment_limit
                discharge_preview = capacity_preview_from_cycles(
                    segment_cycles,
                    max_points=segment_limit,
                    quantity="discharge_capacity_mah",
                )
                charge_preview = capacity_preview_from_cycles(
                    segment_cycles,
                    max_points=segment_limit,
                    quantity="charge_capacity_mah",
                )
                segment_preview = discharge_preview
                capacity_preview_fields = {
                    "charge_capacity_x": charge_preview["x"],
                    "charge_capacity_y": charge_preview["y"],
                    "discharge_capacity_x": discharge_preview["x"],
                    "discharge_capacity_y": discharge_preview["y"],
                }
            else:
                segment_preview = capacity_preview_from_cycles(
                    segment_cycles,
                    max_points=segment_limit,
                    quantity=selected_quantity,
                )
                capacity_preview_fields = {}
            efficiency_preview = capacity_efficiency_preview_from_cycles(
                segment_cycles,
                max_points=segment_limit,
            )
        segment_points = segment_preview.get("x") or []
        display_x_start = segment_preview.get("x_start")
        display_x_end = segment_preview.get("x_end")
        if display_x_start is None:
            display_x_start = segment_points[0] if segment_points else (
                int(global_cycles.min()) if not global_cycles.empty and selected_quantity != "voltage" else None
            )
        if display_x_end is None:
            display_x_end = segment_points[-1] if segment_points else (
                int(global_cycles.max()) if not global_cycles.empty and selected_quantity != "voltage" else None
            )
        response_segments.append(
            {
                "source_key": source["source_key"],
                "filename": source["filename"],
                "x": segment_preview["x"],
                "y": segment_preview["y"],
                **capacity_preview_fields,
                **({"current_ma": segment_preview["current_ma"]} if "current_ma" in segment_preview else {}),
                **({"display_break_before": segment_preview["display_break_before"]} if "display_break_before" in segment_preview else {}),
                "global_cycle_start": int(global_cycles.min()) if not global_cycles.empty else None,
                "global_cycle_end": int(global_cycles.max()) if not global_cycles.empty else None,
                "source_cycle_start": local_start,
                "source_cycle_end": local_end,
                "source_cycle_count": local_count,
                "display_x_start": display_x_start,
                "display_x_end": display_x_end,
                "coulombic_efficiency_x": efficiency_preview["x"],
                "coulombic_efficiency_pct": efficiency_preview["y"],
            }
        )
    return {
        "quantity": selected_quantity,
        "label": label,
        "cycle_count": cycle_count,
        "x_label": (
            "Capacity (mAh)" if selected_quantity == "voltage" and voltage_x_axis == "capacity"
            else "Time (s)" if selected_quantity == "voltage"
            else "Cycle number (stitched)"
        ),
        "interpretation": "stitched",
        **({"cycle_points_complete": True} if complete_bundle else {}),
        **({"cycle_note": analysis_cycle_pairing.detection_note(merged, charge_first=not discharge_first),
            "detected_order": "discharge_charge" if discharge_first else "charge_discharge"} if detected else {}),
        "segments": response_segments,
    }


def _ensure_import_source_admitted(source_path: Path, filename: str) -> str:
    """Enforce the central extension policy at final registration."""

    actual_suffix = source_suffix(source_path)
    if not parsing.source_filename_allowed(source_path.name):
        raise HTTPException(
            400,
            f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {source_path.name}",
        )
    presented_suffix = source_suffix(filename or source_path.name)
    if presented_suffix != actual_suffix:
        raise HTTPException(
            409,
            {
                "code": "source_extension_mismatch",
                "message": "The submitted filename does not match the selected source format; inspect again.",
                "filename": source_path.name,
            },
        )
    return actual_suffix.lstrip(".")


def _validate_staged_source_snapshots(
    source_drafts: list[ImportSourceDraft | ContinuationInspectSourceRequest],
    inspected_hashes_by_staged_name: dict[str, str],
    *,
    full_digest: bool = False,
) -> dict[str, parsing.SourceFingerprint]:
    """Check every staged source against its inspection receipt.

    ``full_digest`` re-hashes the bytes as well. A network attachment uses it
    before taking the write lock, so the commit needs only a stat guard
    (Spec 128 P1); otherwise the full digest happens just before commit.
    Returns the hashed fingerprint for each staged name (empty without
    ``full_digest``); the caller binds the registered rows to it.
    """
    hashed: dict[str, parsing.SourceFingerprint] = {}
    for source_draft in source_drafts:
        try:
            source_path = resolve_import_source_path(
                source_draft.staged_name,
                source_draft.source_path,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        expected_hash = inspected_hashes_by_staged_name.get(source_draft.staged_name)
        if not expected_hash:
            raise HTTPException(
                409,
                {
                    "code": "source_identity_unavailable",
                    "message": "The source has no stable inspected identity; inspect again.",
                    "filename": source_path.name,
                },
            )
        # The continuation inspection established the content hash already.
        # Keep this pre-registration guard stat-only; the final attachment
        # validation performs the one full digest immediately before commit.
        established = _established_source_fingerprint(
            source_path,
            expected_hash=expected_hash,
            inspection=source_draft.inspection,
            filename=source_path.name,
        )
        if full_digest:
            try:
                current = parsing.capture_source_fingerprint(source_path, expected_hash=established.hash)
            except parsing.SourceIdentityError as exc:
                raise HTTPException(
                    409,
                    "A continuation source changed before commit; inspect again.",
                ) from exc
            if current != established:
                raise HTTPException(
                    409,
                    "A continuation source changed before commit; inspect again.",
                )
            hashed[source_draft.staged_name] = current
    return hashed


def _require_registered_source_matches(source: SourceFile, hashed: parsing.SourceFingerprint | None) -> None:
    """Bind a network attachment's row to the bytes hashed before the lock.

    Registration stats the source again. Without an inspection receipt that
    stat is compared with nothing, so a change between the hash and that stat
    would become the row's observed identity, and the commit stat guard would
    then compare against it. Requiring the row to equal the hashed
    fingerprint closes that window (safety invariant 1, Spec 128).
    """
    registered = (
        source.hash,
        source.observed_size if source.observed_size is not None else source.size,
        source.observed_mtime_ns,
    )
    if hashed is None or registered != (hashed.hash, hashed.size, hashed.mtime_ns):
        raise HTTPException(
            409,
            "A continuation source changed before commit; inspect again.",
        )


def _precheck_import_request(db: Session, req, replicate_plan: dict) -> None:
    """Cheap request checks the write phase repeats; see the call site."""
    for draft in req.cells:
        if not normalize_import_cell_sources(draft):
            continue
        for key, value in (
            ("override.active_mass_mg", draft.active_mass_mg_override),
            ("override.nominal_capacity_mah", draft.nominal_capacity_mah_override),
            ("override.electrode_area_cm2", draft.electrode_area_cm2_override),
            ("override.active_material_specific_capacity_mah_g", draft.active_material_specific_capacity_mah_g),
        ):
            if value is not None and value <= 0:
                raise HTTPException(422, f"{key} must be positive")
    for planned_group in replicate_plan["groups"]:
        group_name = planned_group["name"]
        if db.query(ReplicateGroup).filter(ReplicateGroup.name == group_name).first() is not None:
            raise HTTPException(409, f"Replicate group already exists: {group_name}")


def _complete_prepared_import_source_file(prepared: dict, existing: SourceFile | None) -> dict:
    if existing is not None and existing.test_link is not None:
        cell = existing.test_link.test.cell
        if not cell.archived:
            raise HTTPException(409, f"{prepared['filename']} is already registered")

    expected_parser_version = (
        parsing.current_parser_identity_for_extension(prepared["ext"], read_mode=prepared.get("read_mode", "safe"), header_meta=prepared.get("meta"))
        if existing is not None
        else None
    ) or parsing.PARSER_VERSION
    prepared["existing_source_file_id"] = existing.id if existing is not None else None
    prepared["metadata_only"] = parsing.source_metadata_only(prepared.get("meta"))
    prepared["cache_ready"] = bool(
        not prepared["metadata_only"]
        and existing is not None
        and existing.parse_status == "parsed"
        and existing.parser_version == expected_parser_version
        and existing.row_count is not None
        and existing.cycle_count is not None
        and existing.capacity_summary_status == "ready"
        and cache.has_cycles(existing.hash, existing.parser_version, CALC_VERSION)
    )
    if prepared["cache_ready"] and existing is not None and prepared.get("read_mode", "safe") == "permissive":
        outcome = parsing.source_interpretation(existing)
        if outcome in {"verified", "exploratory"}:
            prepared["meta"].setdefault("raw", {})["mpr_interpretation"] = outcome
            if outcome == "exploratory":
                prepared["meta"]["raw"]["mpr_diagnostics"] = parsing.source_interpretation_warnings(existing)
    return prepared


NETWORK_IMPORT_MAX_THREADS = 16
NETWORK_IMPORT_PARALLEL_MIN = 4


class ImportFilesystemPool:
    """One bounded thread pool per import job for network source I/O (Spec 128 decision 5).

    Every step that runs on it is filesystem-only: no SQLAlchemy session is
    shared with a worker. ``run_in_order`` waits for every item, then raises the
    error of the earliest item in request order, so a parallel run reports the
    same status, code and message as the serial loop did. Steps never submit
    work to the pool from inside it, so pools are never nested.
    """

    def __init__(self, *, parallel: bool):
        self.parallel = parallel
        self._executor: ThreadPoolExecutor | None = None

    def uses_threads(self, count: int) -> bool:
        return self.parallel and count >= NETWORK_IMPORT_PARALLEL_MIN

    def run_in_order(self, function, items: list, *, on_done=None) -> list:
        if not self.uses_threads(len(items)):
            results = []
            for index, item in enumerate(items):
                results.append(function(item))
                if on_done is not None:
                    on_done(index)
            return results
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=NETWORK_IMPORT_MAX_THREADS,
                thread_name_prefix="import-network-io",
            )
        futures = {self._executor.submit(function, item): index for index, item in enumerate(items)}
        results: list = [None] * len(items)
        errors: dict[int, Exception] = {}
        for future in as_completed(futures):
            index = futures[future]
            try:
                results[index] = future.result()
            except Exception as exc:
                errors[index] = exc
            if on_done is not None:
                on_done(index)
        if errors:
            raise errors[min(errors)]
        return results

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None


def _prepared_values(prepared_sources: object) -> list[dict]:
    values = (
        prepared_sources.values()
        if isinstance(prepared_sources, dict)
        else prepared_sources
    )
    return list(values or ())


def _source_identity_unstable(prepared: dict) -> HTTPException:
    return HTTPException(
        409,
        {
            "code": "source_identity_unstable",
            "message": "A source changed before registration could be committed; inspect again.",
            "filename": prepared["filename"],
        },
    )


# Bytes of registration copies being written now, by every registration in
# this process. The disk's free space does not show them yet, so a new copy
# must leave room for them as well as the staging margin (Spec 128.1 review).
_registration_copy_inflight_lock = threading.Lock()
_registration_copy_inflight_bytes = 0


class RegistrationCopies:
    """Local copies registration's final hash pass makes for the cache build (Spec 128.1).

    A network source that will get a cache job is hashed into a staging copy
    instead of only hashed, so the cache build parses that copy and does not
    read the share again. Registration owns the copies until it hands them to
    the cache job; ``discard_all`` removes the ones it still owns.
    """

    def __init__(self, *, budget_bytes: int | None = None, disk_usage=shutil.disk_usage):
        self.budget_bytes = cache.REGISTRATION_COPY_BUDGET_BYTES if budget_bytes is None else budget_bytes
        self._disk_usage = disk_usage
        self._lock = threading.Lock()
        self._reserved = 0
        self._copies: list[Path] = []
        self._handed_off = False

    def reserve(self, size: int) -> bool:
        """Room for one more copy: within this registration's budget, and on disk.

        Free space must cover this copy, every copy still being written in
        this process, and the staging margin.
        """
        global _registration_copy_inflight_bytes
        with self._lock:
            if self._handed_off or self._reserved + size > self.budget_bytes:
                return False
            with _registration_copy_inflight_lock:
                try:
                    free = int(self._disk_usage(cache.staging_root()).free)
                except OSError:
                    return False
                needed = _registration_copy_inflight_bytes + size + cache.STAGING_FREE_SPACE_MARGIN_BYTES
                if free < needed:
                    return False
                _registration_copy_inflight_bytes += size
            self._reserved += size
            return True

    def written(self, size: int) -> None:
        """A reserved copy is on disk (or abandoned): free space now accounts for it."""
        global _registration_copy_inflight_bytes
        with _registration_copy_inflight_lock:
            _registration_copy_inflight_bytes = max(0, _registration_copy_inflight_bytes - size)

    def release(self, size: int) -> None:
        self.written(size)
        with self._lock:
            self._reserved = max(0, self._reserved - size)

    def add(self, copy: Path) -> None:
        with self._lock:
            self._copies.append(copy)

    def adopt(self, copy: Path, size: int) -> Path | None:
        """Own a copy already on disk (an inspection copy), within the budget.

        The file moves into a fresh staging folder, so the sweep ages it as a
        registration copy from now on, not from its inspection (Spec 128.2
        P4). Returns the new path, or None when it does not fit or cannot
        move; the caller still owns ``copy`` then.
        """
        with self._lock:
            if self._handed_off or self._reserved + size > self.budget_bytes:
                return None
            self._reserved += size
        try:
            adopted = cache.move_into_new_staging_dir(copy)
        except (OSError, cache.StagingWriteError):
            # Only the reservation: an adopted copy was never counted as
            # being written, so the process-wide count stays as it is.
            with self._lock:
                self._reserved = max(0, self._reserved - size)
            return None
        cache.discard_registration_copy(copy)  # the emptied inspection folder
        with self._lock:
            self._copies.append(adopted)
        return adopted

    def hand_off(self) -> None:
        """The cache job owns the copies from now on."""
        with self._lock:
            self._handed_off = True
            self._copies = []

    def discard_all(self) -> None:
        with self._lock:
            copies, self._copies = self._copies, []
        for copy in copies:
            cache.discard_registration_copy(copy)


def _wants_registration_copy(prepared: dict) -> bool:
    return (
        not prepared.get("cache_ready")
        and not prepared.get("metadata_only")
        and _is_likely_network_path(prepared["source_path"])
    )


def _hash_into_registration_copy(
    prepared: dict,
    expected: parsing.SourceFingerprint,
    copies: RegistrationCopies,
) -> bool:
    """Hash the source into a staging copy; False to hash it without one.

    The check is the one ``capture_source_fingerprint`` makes: a stat before
    and after the read, and digest, size and mtime equal to the inspection's.
    """
    if cache.staging_fallback_reason(prepared["source_path"], expected) is not None:
        return False
    if not copies.reserve(expected.size):
        return False
    try:
        staging_dir = cache.new_staging_dir()
    except cache.StagingWriteError:
        copies.release(expected.size)
        return False
    copy = staging_dir / Path(prepared["source_path"]).name
    try:
        cache.copy_source_to_staging(
            prepared["source_path"], copy, expected=expected, file_hash=expected.hash,
        )
        copies.written(expected.size)
    except cache.StagingWriteError:
        shutil.rmtree(staging_dir, ignore_errors=True)
        copies.release(expected.size)
        return False
    except parsing.SourceIdentityError as exc:
        shutil.rmtree(staging_dir, ignore_errors=True)
        copies.release(expected.size)
        raise _source_identity_unstable(prepared) from exc
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        copies.release(expected.size)
        raise
    copies.add(copy)
    prepared["registration_copy"] = str(copy)
    return True


# Spec 128.2 P4: an inspection copy is trusted only for a source whose mtime
# was at least this much older than its inspection; a file a cycler may still
# be writing is re-hashed. The mtime comes from the file server's (or the
# cycler's) clock and the inspection time from this PC's, so the owner chose
# 5 minutes: Kerberos's clock-skew tolerance, which a domain share already
# needs to hold. The server's clock is not queried.
INSPECTION_COPY_SETTLED_NS = 300 * 1_000_000_000


def _take_inspection_copy(prepared: dict, expected: parsing.SourceFingerprint):
    if not _is_likely_network_path(prepared["source_path"]):
        return None
    return import_inspection.inspection_copies.take(
        [prepared.get("submitted_path"), str(prepared["source_path"])], expected,
    )


def _inspection_copy_is_trusted(prepared: dict, expected: parsing.SourceFingerprint, entry) -> bool:
    """The three conditions of Spec 128.2 P4 besides a live pool entry."""
    if entry.copied_at_ns - expected.mtime_ns < INSPECTION_COPY_SETTLED_NS:
        return False
    try:
        if entry.path.stat().st_size != expected.size:
            return False
        current = Path(prepared["source_path"]).stat()
    except OSError:
        return False
    return (current.st_size, current.st_mtime_ns) == (expected.size, expected.mtime_ns)


def _validate_prepared_source_fingerprint(
    prepared: dict,
    copies: RegistrationCopies | None = None,
) -> None:
    expected = parsing.SourceFingerprint(
        str(prepared["hash"]),
        int(prepared["size"]),
        int(prepared["observed_mtime_ns"]),
    )
    prepared.pop("registration_copy", None)
    prepared["identity_check"] = "hash"
    if copies is not None:
        # Spec 128.2 P4 (owner-approved relaxation of Spec 128 invariant 1):
        # a network source inspection copied, unchanged in size and mtime and
        # settled before it was inspected, gets a stat instead of a re-hash.
        # Anything else falls through to the full re-hash below.
        # A trusted source that wants a cache job but whose copy cannot be
        # adopted (over the budget) takes the full path below as well.
        entry = _take_inspection_copy(prepared, expected)
        if entry is not None:
            if _inspection_copy_is_trusted(prepared, expected, entry):
                if not _wants_registration_copy(prepared):
                    cache.discard_registration_copy(entry.path)
                    prepared["identity_check"] = "inspection_copy"
                    return
                adopted = copies.adopt(entry.path, expected.size)
                if adopted is not None:
                    prepared["registration_copy"] = str(adopted)
                    prepared["identity_check"] = "inspection_copy"
                    return
            cache.discard_registration_copy(entry.path)
    if copies is not None and _wants_registration_copy(prepared):
        if _hash_into_registration_copy(prepared, expected, copies):
            return
    try:
        current = parsing.capture_source_fingerprint(
            prepared["source_path"],
            expected_hash=expected.hash,
        )
    except parsing.SourceIdentityError as exc:
        raise _source_identity_unstable(prepared) from exc
    if current != expected:
        raise _source_identity_unstable(prepared)


def _validate_prepared_source_fingerprints(
    prepared_sources: object,
    *,
    pool: ImportFilesystemPool | None = None,
    copies: RegistrationCopies | None = None,
) -> None:
    """Re-hash every prepared source in full (safety invariant 1 of Spec 128).

    Registration runs this before its first relational write, so SQLite holds
    no write lock during the hash pass; ``_stat_guard_prepared_sources``
    covers the relational write itself. With ``copies``, network sources that
    will get a cache job are hashed into a local copy for it (Spec 128.1),
    and a network source with a trusted inspection copy gets a stat instead
    of the re-hash (Spec 128.2 P4, the owner's relaxation of invariant 1).
    """

    values = _prepared_values(prepared_sources)
    check = functools.partial(_validate_prepared_source_fingerprint, copies=copies)
    if pool is None:
        for prepared in values:
            check(prepared)
    else:
        pool.run_in_order(check, values)
    trusted = sum(prepared.get("identity_check") == "inspection_copy" for prepared in values)
    if trusted:
        logger.info(
            "registration trusted %d inspection copies and re-hashed %d sources",
            trusted, len(values) - trusted,
        )


def _stat_guard_prepared_source(prepared: dict) -> None:
    try:
        current = Path(prepared["source_path"]).stat()
    except OSError as exc:
        raise _source_identity_unstable(prepared) from exc
    if (current.st_size, current.st_mtime_ns) != (
        int(prepared["size"]),
        int(prepared["observed_mtime_ns"]),
    ):
        raise _source_identity_unstable(prepared)


def _stat_guard_prepared_sources(
    prepared_sources: object,
    *,
    pool: ImportFilesystemPool | None = None,
) -> None:
    """Size/mtime check of every prepared source immediately before commit."""

    values = _prepared_values(prepared_sources)
    if pool is None:
        for prepared in values:
            _stat_guard_prepared_source(prepared)
        return
    pool.run_in_order(_stat_guard_prepared_source, values)


def _validate_registered_source_fingerprints(
    db: Session,
    source_ids: list[int],
    *,
    verify_hash: bool = True,
) -> None:
    """Revalidate attached sources immediately before continuation commit.

    ``verify_hash=False`` keeps only the size/mtime guard. It is used for a
    network attachment, whose full digest already ran before the write lock.
    """

    for source_id in source_ids:
        source = (
            db.query(SourceFile)
            .populate_existing()
            .filter(SourceFile.id == source_id)
            .one_or_none()
        )
        if source is None:
            raise HTTPException(409, "A continuation source disappeared before commit; inspect again.")
        if source.observed_mtime_ns is None or source.observed_size is None:
            try:
                source_stat = Path(source.path).stat()
            except OSError as exc:
                raise HTTPException(
                    409,
                    "A continuation source became unavailable before commit; inspect again.",
                ) from exc
            if source.observed_size is None:
                source.observed_size = source_stat.st_size
            if source.observed_mtime_ns is None:
                source.observed_mtime_ns = source_stat.st_mtime_ns
        expected = parsing.SourceFingerprint(
            source.hash,
            int(source.observed_size if source.observed_size is not None else source.size),
            int(source.observed_mtime_ns),
        )
        try:
            if verify_hash:
                current = parsing.capture_source_fingerprint(
                    source.path,
                    expected_hash=expected.hash,
                )
            else:
                current_stat = Path(source.path).stat()
                current = parsing.SourceFingerprint(
                    expected.hash, current_stat.st_size, current_stat.st_mtime_ns
                )
        except (parsing.SourceIdentityError, OSError) as exc:
            raise HTTPException(
                409,
                "A continuation source changed before commit; inspect again.",
            ) from exc
        if current != expected:
            raise HTTPException(
                409,
                "A continuation source changed before commit; inspect again.",
            )


def _prepare_import_source_filesystem(
    *,
    source_path: Path,
    filename: str,
    expected_hash: str | None = None,
    inspection: object = None,
    allow_metadata_only: bool = False,
    read_mode: str = "safe",
    source_stat: os.stat_result | None = None,
) -> dict:
    """The filesystem half of Stage A: no session, safe to run on a worker thread.

    One stat establishes the source on a header-cache hit: no source bytes are
    read, so the established-fingerprint check reuses it and no post-read guard
    is needed. When the header is read from the source (a cache miss, or a
    Permissive MPR whose binary layout is validated from the file), the
    pre/post stat pair around that read stays (Spec 128 invariant 6).
    ``source_stat`` is a stat the caller just took of ``source_path`` (the
    folder resolver's ``lstat`` of a regular file, Spec 128.2 P1).
    """
    try:
        if source_stat is None:
            source_stat = source_path.stat()
    except FileNotFoundError as exc:
        raise HTTPException(404, f"Source file is missing: {filename}") from exc
    except OSError as exc:
        raise HTTPException(409, f"Source became unavailable: {filename}") from exc

    ext = _ensure_import_source_admitted(source_path, filename)
    inspection_values = _inspection_identity_values(inspection)
    receipt_mode = getattr(inspection, "read_mode", None) if not isinstance(inspection, dict) else inspection.get("read_mode")
    if inspection is not None and (receipt_mode or "safe") != read_mode:
        raise HTTPException(409, "MPR read mode changed after inspection; inspect again.")
    expected_hash = (
        expected_hash
        or str(inspection_values.get("hash") or "").strip().lower()
        or None
    )
    fingerprint = _established_source_fingerprint(
        source_path,
        expected_hash=expected_hash,
        inspection=inspection,
        filename=source_path.name,
        source_stat=source_stat,
    )
    file_hash = fingerprint.hash

    meta = import_inspection.cached_header_metadata(
        file_hash,
        fingerprint.size,
        fingerprint.mtime_ns,
        **({"read_mode": read_mode} if read_mode != "safe" else {}),
    )
    read_source = not isinstance(meta, dict)
    if read_source:
        meta = parsing.read_header_metadata(source_path)
    if (
        parsing.normalize_mpr_read_mode(read_mode) == "permissive"
        and source_path.suffix.casefold() == ".mpr"
    ):
        # metadata_for_read_mode validates the binary layout from the file.
        read_source = True
    meta = parsing.metadata_for_read_mode(source_path, meta, read_mode)
    parsing.ensure_supported_source_metadata(source_path, meta)
    if read_source:
        try:
            parsing.assert_source_fingerprint(source_path, fingerprint, verify_hash=False)
        except parsing.SourceIdentityError as exc:
            raise HTTPException(
                409,
                {
                    "code": "source_identity_unstable",
                    "message": "The source changed during submission; inspect again.",
                    "filename": source_path.name,
                },
            ) from exc

    return {
        "source_path": source_path,
        "filename": filename,
        "hash": file_hash,
        "size": fingerprint.size,
        "observed_mtime_ns": fingerprint.mtime_ns,
        "ext": ext,
        "meta": meta,
        "read_mode": read_mode,
    }


def _prepare_import_source_file(
    db: Session,
    *,
    source_path: Path,
    filename: str,
    expected_hash: str | None = None,
    inspection: object = None,
    allow_metadata_only: bool = False,
    existing_sources_by_hash: dict[str, SourceFile] | None = None,
    read_mode: str = "safe",
    source_stat: os.stat_result | None = None,
) -> dict:
    """Prepare immutable source facts before the relational write transaction."""
    prepared = _prepare_import_source_filesystem(
        source_path=source_path,
        filename=filename,
        expected_hash=expected_hash,
        inspection=inspection,
        allow_metadata_only=allow_metadata_only,
        read_mode=read_mode,
        source_stat=source_stat,
    )
    file_hash = prepared["hash"]
    existing = (
        db.query(SourceFile).filter(SourceFile.hash == file_hash).first()
        if existing_sources_by_hash is None
        else existing_sources_by_hash.get(file_hash)
    )
    return _complete_prepared_import_source_file(prepared, existing)


def _persist_prepared_import_source_file(db: Session, prepared: dict) -> SourceFile:
    """Persist Stage-A source facts without opening or parsing the source."""
    existing = (
        db.get(SourceFile, prepared["existing_source_file_id"])
        if prepared.get("existing_source_file_id") is not None
        else None
    )
    if existing is not None and existing.test_link is not None:
        remove_archived_cell_blocking_source(db, existing)
        db.flush()
        existing = db.query(SourceFile).filter(SourceFile.hash == prepared["hash"]).first()
    if existing is not None and existing.test_link is not None:
        raise HTTPException(409, f"{prepared['filename']} is already registered")

    meta = prepared["meta"]
    metadata_only = bool(prepared.get("metadata_only"))
    metadata_only_error = (
        parsing.source_metadata_only_message(meta) if metadata_only else None
    )
    values = {
        "hash": prepared["hash"],
        "path": str(prepared["source_path"]),
        "filename": prepared["filename"],
        "size": prepared["size"],
        "ext": prepared["ext"],
        "observed_size": prepared["size"],
        "observed_mtime_ns": prepared["observed_mtime_ns"],
        "last_source_check_at": datetime.now(timezone.utc),
        "nda_version": meta.get("nda_version"),
        "device_info": meta.get("device_info"),
        "channel": meta.get("channel"),
        "barcode": meta.get("barcode"),
        "remarks": meta.get("remarks"),
        "start_time": meta.get("start_time"),
        "active_mass_mg": meta.get("active_mass_mg"),
        "nominal_capacity_mah": meta.get("nominal_capacity_mah"),
        "header_meta": meta.get("raw") or None,
        "location_status": "online",
    }
    if existing is None:
        sf = SourceFile(
            **values,
            parse_status=(
                "metadata_only"
                if metadata_only
                else "parsed"
                if prepared["cache_ready"]
                else "parsing"
            ),
            parse_error=metadata_only_error,
            parser_version=(
                parsing.current_parser_identity_for_extension(prepared["ext"], header_meta=prepared.get("meta"))
                if metadata_only
                else parsing.current_parser_identity_for_extension(prepared["ext"], read_mode="permissive", header_meta=prepared.get("meta")) if prepared.get("read_mode", "safe") == "permissive" else None
            ),
            capacity_summary_status=(
                "unavailable"
                if metadata_only
                else "ready"
                if prepared["cache_ready"]
                else "pending"
            ),
        )
        db.add(sf)
        return sf

    for key, value in values.items():
        setattr(existing, key, value)
    if not prepared["cache_ready"]:
        existing.parser_version = parsing.current_parser_identity_for_extension(prepared["ext"], read_mode=prepared.get("read_mode", "safe"), header_meta=prepared.get("meta"))
        existing.parse_status = "metadata_only" if metadata_only else "parsing"
        existing.parse_error = metadata_only_error
        existing.capacity_summary_status = "unavailable" if metadata_only else "pending"
        if metadata_only:
            existing.parser_version = parsing.current_parser_identity_for_extension(
                prepared["ext"]
            )
    return existing


def _register_or_refresh_source_file(
    db: Session,
    *,
    source_path: Path,
    filename: str,
    expected_hash: str | None = None,
    inspection: object = None,
    allow_metadata_only: bool = False,
    read_mode: str = "safe",
) -> SourceFile:
    if not source_path.exists():
        raise HTTPException(404, f"Source file is missing: {filename}")

    ext = _ensure_import_source_admitted(source_path, filename)

    inspection_values = _inspection_identity_values(inspection)
    receipt_mode = getattr(inspection, "read_mode", None) if not isinstance(inspection, dict) else inspection.get("read_mode")
    if inspection is not None and (receipt_mode or "safe") != read_mode:
        raise HTTPException(409, "MPR read mode changed after inspection; inspect again.")
    initial_fingerprint = _established_source_fingerprint(
        source_path,
        expected_hash=(
            expected_hash
            or str(inspection_values.get("hash") or "").strip().lower()
            or None
        ),
        inspection=inspection,
        filename=source_path.name,
    )
    file_hash = initial_fingerprint.hash
    existing = db.query(SourceFile).filter(SourceFile.hash == file_hash).first()
    if existing is not None:
        remove_archived_cell_blocking_source(db, existing)
        db.flush()
        existing = db.query(SourceFile).filter(SourceFile.hash == file_hash).first()
    if existing is not None and existing.test_link is not None:
        raise HTTPException(409, f"{filename} is already registered")

    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise HTTPException(409, f"Source became unavailable: {filename}") from exc
    hint_fingerprint_matches = (
        inspection_values.get("hash") == file_hash
        and inspection_values.get("size") == initial_fingerprint.size
        and _mtime_fingerprint_matches(
            inspection_values.get("mtime_ns"), initial_fingerprint.mtime_ns
        )
    )
    meta = (
        import_inspection.cached_header_metadata(file_hash, source_stat.st_size, source_stat.st_mtime_ns)
        if hint_fingerprint_matches
        else None
    )
    if meta is None:
        meta = parsing.read_header_metadata(source_path)
    meta = parsing.metadata_for_read_mode(source_path, meta, read_mode)
    parsing.ensure_supported_source_metadata(source_path, meta)
    try:
        parsing.assert_source_fingerprint(
            source_path,
            initial_fingerprint,
            verify_hash=False,
        )
    except parsing.SourceIdentityError as exc:
        raise HTTPException(
            409,
            {
                "code": "source_identity_unstable",
                "message": "The source changed during submission; inspect again.",
                "filename": source_path.name,
            },
        ) from exc
    source_size = initial_fingerprint.size
    source_mtime_ns = initial_fingerprint.mtime_ns
    if existing is None:
        sf = SourceFile(
            hash=file_hash,
            path=str(source_path),
            filename=filename,
            size=source_size,
            ext=ext,
            observed_size=source_size,
            observed_mtime_ns=source_mtime_ns,
            last_source_check_at=datetime.now(timezone.utc),
            nda_version=meta.get("nda_version"),
            device_info=meta.get("device_info"),
            channel=meta.get("channel"),
            barcode=meta.get("barcode"),
            remarks=meta.get("remarks"),
            start_time=meta.get("start_time"),
            active_mass_mg=meta.get("active_mass_mg"),
            nominal_capacity_mah=meta.get("nominal_capacity_mah"),
            header_meta=meta.get("raw") or None,
            location_status="online",
            parse_status="metadata_only" if parsing.source_metadata_only(meta) else "unparsed",
            parse_error=(
                parsing.source_metadata_only_message(meta)
                if parsing.source_metadata_only(meta)
                else None
            ),
            parser_version=(
                parsing.current_parser_identity_for_extension(ext, header_meta=meta)
                if parsing.source_metadata_only(meta)
                else parsing.current_parser_identity_for_extension(ext, read_mode="permissive", header_meta=meta) if read_mode == "permissive" else None
            ),
            capacity_summary_status=(
                "unavailable" if parsing.source_metadata_only(meta) else "pending"
            ),
        )
        db.add(sf)
        db.flush()
        return sf

    sf = existing
    sf.parser_version = parsing.current_parser_identity_for_extension(ext, read_mode=read_mode, header_meta=meta)
    sf.path = str(source_path)
    sf.filename = filename
    sf.size = source_size
    sf.ext = ext
    sf.observed_size = source_size
    sf.observed_mtime_ns = source_mtime_ns
    sf.last_source_check_at = datetime.now(timezone.utc)
    sf.nda_version = meta.get("nda_version")
    sf.device_info = meta.get("device_info")
    sf.channel = meta.get("channel")
    sf.barcode = meta.get("barcode")
    sf.remarks = meta.get("remarks")
    sf.start_time = meta.get("start_time")
    sf.active_mass_mg = meta.get("active_mass_mg")
    sf.nominal_capacity_mah = meta.get("nominal_capacity_mah")
    sf.header_meta = meta.get("raw") or None
    sf.location_status = "online"
    if parsing.source_metadata_only(meta):
        sf.parse_status = "metadata_only"
        sf.parse_error = parsing.source_metadata_only_message(meta)
        sf.parser_version = parsing.current_parser_identity_for_extension(ext, header_meta=meta)
        sf.capacity_summary_status = "unavailable"
    elif sf.parse_status == "metadata_only":
        sf.parse_status = "unparsed"
        sf.parse_error = None
        sf.capacity_summary_status = "pending"
    return sf


def _record_source_lifecycle_activity(
    db: Session,
    *,
    action: str,
    message: str,
    cell: Cell,
    test: Test,
    details: dict,
) -> None:
    record_activity(
        db,
        category="source",
        action=action,
        message=message,
        entity_type="cell",
        entity_id=cell.id,
        details={
            **details,
            "cell_id": cell.id,
            "test_id": test.id,
            "source_order": _test_sources_payload(test),
        },
    )


def _post_commit_source_invalidation(
    db: Session,
    cell: Cell,
    *,
    reason: str,
    source_id: int | None = None,
    source_ids: list[int] | None = None,
    queue_warmup: bool = True,
) -> dict:
    invalidated = cache_maintenance.invalidate_cell_dependents(
        db,
        cell.id,
        source_id=source_id,
        source_ids=source_ids,
        reason=reason,
        queue_warmup=queue_warmup,
    )
    db.commit()
    return invalidated


@router.post("/imports/continuations/inspect")
def inspect_continuation_sources(req: ContinuationInspectRequest, db: Session = Depends(get_db)):
    if not req.sources and req.existing_test_id is None:
        raise HTTPException(400, "At least one source is required")
    ordered_sources, staged_keys = _ordered_continuation_sources(req, db)
    return continuations.analyze_continuation_chain(
        ordered_sources,
        staged_keys=staged_keys,
        proposed_staged_order=req.proposed_order,
    )


@router.post("/imports/continuations/preview")
def preview_continuation_sources(req: ContinuationPreviewRequest):
    staged_keys = [source.staged_name for source in req.sources]
    try:
        continuations.validate_staged_keys(staged_keys)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)
    if (
        len(req.proposed_order) != len(staged_keys)
        or set(req.proposed_order) != set(staged_keys)
    ):
        raise HTTPException(
            409,
            {
                "code": "invalid_continuation_preview_order",
                "message": "The proposed preview order must contain every staged source exactly once.",
                "expected": staged_keys,
                "proposed": req.proposed_order,
            },
        )

    source_by_key = {source.staged_name: source for source in req.sources}
    ordered_sources: list[dict[str, str]] = []
    unavailable: list[dict[str, str]] = []
    for source_key in req.proposed_order:
        draft = source_by_key[source_key]
        try:
            source_path = _continuation_read_path(draft)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not source_path.exists() or not source_path.is_file():
            unavailable.append(
                {
                    "source_key": source_key,
                    "filename": source_path.name,
                    "kind": "missing",
                    "reason": "The source file is missing.",
                }
            )
            continue
        if not import_filename_allowed(source_path.name):
            unavailable.append(
                {
                    "source_key": source_key,
                    "filename": source_path.name,
                    "kind": "unsupported",
                    "reason": "The source format is not supported for a combined cycling preview.",
                }
            )
            continue

        fingerprint = _preview_source_fingerprint(source_path, draft.inspection)
        try:
            meta = _continuation_header(source_path, fingerprint, draft.read_mode)
        except ValueError as exc:
            unavailable.append(
                {
                    "source_key": source_key,
                    "filename": source_path.name,
                    "kind": "unsupported",
                    "reason": str(exc),
                }
            )
            continue
        voltage_preview = req.quantity == "voltage"
        if parsing.source_metadata_only(meta) and not voltage_preview:
            unavailable.append(
                {
                    "source_key": source_key,
                    "filename": source_path.name,
                    "kind": "metadata_only",
                    "reason": parsing.source_metadata_only_message(meta),
                }
            )
            continue

        try:
            # The verified MPR header already contains the technique and electrode roles.
            if source_suffix(source_path) == ".mpr" and meta.get("raw"):
                parser_version = parsing.current_parser_identity_for_extension(
                    "mpr", read_mode=draft.read_mode, header_meta=meta,
                )
            else:
                parser_version = parsing.parser_identity(source_path, read_mode=draft.read_mode) if draft.read_mode != "safe" else parsing.parser_identity(source_path)
        except (OSError, ValueError) as exc:
            unavailable.append(
                {
                    "source_key": source_key,
                    "filename": source_path.name,
                    "kind": "parser_error",
                    "reason": str(exc),
                }
            )
            continue
        if not voltage_preview and not cache.has_cycles(fingerprint.hash, parser_version, CALC_VERSION):
            fast_capacity_candidate = (
                req.quantity == "capacity_bundle"
                and req.interpretation == "source_chain"
                and len(req.sources) == 1
                and source_path.suffix.casefold() == ".ndax"
            )
            if not fast_capacity_candidate:
                unavailable.append(
                    {
                        "source_key": source_key,
                        "filename": source_path.name,
                        "kind": "cache_not_ready",
                        "reason": "The prepared cycle cache is not ready.",
                    }
                )
                continue
        ordered_sources.append(
            {
                "source_key": source_key,
                "filename": source_path.name,
                "hash": fingerprint.hash,
                "parser_version": parser_version,
                "source_path": str(source_path),
                "source_size": str(fingerprint.size),
                "source_mtime_ns": str(fingerprint.mtime_ns),
            }
        )

    if unavailable:
        metadata_only = any(item.get("kind") == "metadata_only" for item in unavailable)
        raise _continuation_preview_unavailable(
            code="continuation_preview_unavailable",
            message=(
                "A combined cycling preview is unavailable for this source chain."
                if metadata_only
                else "The combined preview is not ready; inspect continuity again before previewing."
            ),
            sources=unavailable,
            status_code=422 if metadata_only else 409,
        )
    try:
        if (
            req.quantity == "capacity_bundle"
            and req.interpretation == "source_chain"
            and len(ordered_sources) == 1
            and Path(ordered_sources[0]["filename"]).suffix.casefold() == ".ndax"
            and not cache.has_cycles(
                ordered_sources[0]["hash"],
                ordered_sources[0]["parser_version"],
                CALC_VERSION,
            )
        ):
            source = ordered_sources[0]
            fast_preview = _build_fast_neware_capacity_bundle_preview(
                source,
                cycle_start=req.cycle_start,
                cycle_end=req.cycle_end,
            )
            if fast_preview is not None:
                try:
                    stat = Path(source["source_path"]).stat()
                except OSError as exc:
                    raise HTTPException(404, "Source file is unavailable") from exc
                if (stat.st_size, stat.st_mtime_ns) != (
                    int(source["source_size"]),
                    int(source["source_mtime_ns"]),
                ):
                    raise HTTPException(
                        409,
                        {
                            "code": "source_changed",
                            "message": "The source changed while its preview was being prepared; inspect it again.",
                            "filename": source["filename"],
                        },
                    )
                return fast_preview
        if (
            req.quantity == "voltage"
            and req.interpretation == "source_chain"
            and len(ordered_sources) == 1
            and Path(ordered_sources[0]["filename"]).suffix.casefold() == ".ndax"
            and not cache.raw_path(
                ordered_sources[0]["hash"], ordered_sources[0]["parser_version"]
            ).is_file()
        ):
            source = ordered_sources[0]
            fast_preview = _build_fast_neware_voltage_preview(
                source,
                voltage_x_axis=req.voltage_x_axis,
                cycle_start=req.cycle_start,
                cycle_end=req.cycle_end,
            )
            if fast_preview is not None:
                try:
                    stat = Path(source["source_path"]).stat()
                except OSError as exc:
                    raise HTTPException(404, "Source file is unavailable") from exc
                if (stat.st_size, stat.st_mtime_ns) != (
                    int(source["source_size"]),
                    int(source["source_mtime_ns"]),
                ):
                    raise HTTPException(
                        409,
                        {
                            "code": "source_changed",
                            "message": "The source changed while its preview was being prepared; inspect it again.",
                            "filename": source["filename"],
                        },
                    )
                return fast_preview
        if req.interpretation == "stitched":
            return _build_stitched_continuation_preview(
                ordered_sources,
                discharge_first=req.discharge_first,
                quantity=req.quantity,
                voltage_x_axis=req.voltage_x_axis,
                cycle_start=req.cycle_start,
                cycle_end=req.cycle_end,
            )
        return _build_continuation_preview(
            ordered_sources,
            quantity=req.quantity,
            interpretation=req.interpretation,
            voltage_x_axis=req.voltage_x_axis,
            cycle_start=req.cycle_start,
            cycle_end=req.cycle_end,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Continuation preview construction failed")
        raise _continuation_preview_unavailable(
            code="continuation_preview_failed",
            message=(
                "The combined preview could not be assembled. Review the source order, "
                "or switch off continuous cycles to preview each file independently."
            ),
            sources=[
                {
                    "source_key": "combined-preview",
                    "filename": "Combined preview",
                    "kind": "preview_build_failed",
                    "reason": "Preview construction failed; use per-source cycle numbering or review the source order.",
                }
            ],
            status_code=422,
        ) from exc


@router.post("/cells/{cell_id}/continuations/inspect")
def inspect_cell_continuation_sources(
    cell_id: int,
    req: ContinuationInspectRequest,
    db: Session = Depends(get_db),
):
    """Inspect the one Cell-level source chain used by lifecycle mutations."""
    _cell, test = _load_cell_single_test_or_404(db, cell_id)
    current_file_ids = analysis_usage.ordered_test_file_ids(test)
    if req.sources:
        return _inspect_test_chain(db, test, req.sources, proposed_file_ids=current_file_ids)

    proposed_file_ids = current_file_ids
    if req.proposed_order is not None:
        expected_keys = {f"existing-{file_id}" for file_id in current_file_ids}
        if set(req.proposed_order) != expected_keys or len(req.proposed_order) != len(expected_keys):
            raise HTTPException(409, "The Cell source order must contain every source exactly once.")
        try:
            proposed_file_ids = [int(key.removeprefix("existing-")) for key in req.proposed_order]
        except ValueError as exc:
            raise HTTPException(409, "The Cell source order contains an invalid source key.") from exc
    return _inspect_existing_order(db, test, proposed_file_ids)


@router.post("/imports/list-sources")
def list_import_source_paths(req: ImportSourceListRequest, db: Session = Depends(get_db)):
    session = db if isinstance(db, Session) else None
    job_id = (
        _create_import_scan_job(req.file_paths, req.folder_paths, req.job_token)
        if req.job_token
        else None
    )
    cancel_check = (
        (lambda: background_jobs.is_cancelled(job_id=job_id, token=req.job_token))
        if req.job_token is not None
        else None
    )
    try:
        if cancel_check is not None and cancel_check():
            raise ImportOperationCancelled("Import scan cancelled.")
        result = list_import_sources(
            req.file_paths,
            req.folder_paths,
            job_id=job_id,
            db=session,
            screen_sources=req.screen_sources,
            check_contents=req.check_contents,
            known_files={
                os.path.normcase(str(_normalize_import_folder_path(item.path))): (item.size, item.online_only)
                for item in req.known_files
            },
            is_cancelled=cancel_check,
        )
        if job_id is not None:
            background_jobs.update_job(job_id, status="completed", completed=background_jobs.get_job(job_id)["total"])
        return result
    except ImportOperationCancelled as exc:
        if job_id is not None:
            background_jobs.update_job(job_id, status="cancelled")
        raise HTTPException(499, str(exc) or "Import scan cancelled.") from exc
    except Exception as exc:
        if job_id is not None:
            background_jobs.update_job(job_id, status="failed", error=_import_job_error(exc))
        raise


@router.post("/imports/browse")
def browse_import_source_paths(req: ImportBrowseRequest, db: Session = Depends(get_db)):
    if req.remembered and req.path:
        reason = probe_remembered_import_folder(req.path)
        if reason is not None:
            result = browse_import_directory(None, db)
            result["unreachable_path"] = req.path
            result["unreachable_reason"] = reason
            return result
    return browse_import_directory(req.path, db)


@router.post("/imports/header-hints")
def inspect_import_header_hints(
    req: ImportHeaderHintsRequest,
    db: Session = Depends(get_db),
):
    """Return optional file metadata without delaying the import browser."""
    try:
        known_sizes = req.known_sizes or {}
        candidate_sizes: set[int] = set()
        for value in req.paths:
            known_size = known_sizes.get(value)
            if isinstance(known_size, int) and not isinstance(known_size, bool) and known_size >= 0:
                candidate_sizes.add(known_size)
                continue
            try:
                candidate_sizes.add(source_io_path(Path(value).expanduser()).stat().st_size)
            except OSError:
                continue
        # Scalar bulk lookup: never materialize SourceFile.header_meta or walk a
        # Cell graph. Hashes are supplied by the existing bounded hint inspection.
        from ..services.import_search_catalog import path_key
        requested = {path_key(os.path.abspath(os.path.expanduser(path))) for path in req.paths}
        from sqlalchemy import or_
        rows = (cell_owned_sources(db, SourceFile.size, SourceFile.hash, SourceFile.path, Cell.id, Cell.name)
            .filter(or_(SourceFile.size.in_(candidate_sizes), func.lower(SourceFile.path).in_(requested)))
            .all()) if requested else []
        hashes_by_size: dict[int, set[str]] = {}
        by_path: dict[str, dict[int, str]] = {}
        by_hash: dict[str, dict[int, str]] = {}
        for size, file_hash, path, cell_id, cell_name in rows:
            hashes_by_size.setdefault(int(size), set()).add(str(file_hash).lower())
            path_cells = by_path.setdefault(path_key(path), {})
            hash_cells = by_hash.setdefault(str(file_hash).lower(), {})
            path_cells[int(cell_id)] = cell_name
            hash_cells[int(cell_id)] = cell_name
        files = import_file_hints.inspect_header_hints(req.paths, hash_sizes=set(hashes_by_size))
        for item in files:
            item_hash = item.pop("_hash", None)
            key = path_key(str(item["path"]))
            matching_hash = str(item_hash).lower() if item_hash else None
            item["registered"] = key in by_path or matching_hash in by_hash
            cells = {**by_path.get(key, {}), **by_hash.get(matching_hash, {})}
            item["cells"] = [{"id": cell_id, "name": name} for cell_id, name in sorted(cells.items())]
        return {"files": files}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/imports/quick-access")
def get_import_quick_access(db: Session = Depends(get_db)):
    return {
        "items": import_quick_access(db),
        "roots": import_browse_roots(),
        "default_path": str(_default_import_directory()),
    }


@router.put("/imports/quick-access/pinned")
def update_import_pinned_folders(
    req: ImportPinnedFoldersRequest,
    db: Session = Depends(get_db),
):
    paths = _normalized_unique_paths(req.paths)
    _set_path_setting(db, IMPORT_PINNED_FOLDERS_KEY, paths)
    db.commit()
    return {"items": import_quick_access(db)}


@router.post("/imports/preview")
def preview_import_file(req: ImportPreviewRequest):
    try:
        source_path = resolve_import_source_path(req.staged_name, req.source_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not source_path.exists() or not source_path.is_file():
        raise HTTPException(404, "Source file is missing")
    try:
        source_stat = source_path.stat()
    except OSError as exc:
        raise HTTPException(404, "Source file is unavailable") from exc

    expected_hash = (req.expected_hash or "").strip().lower() or None
    fingerprint_matches = (
        expected_hash is not None
        and req.expected_size is not None
        and req.expected_mtime_ns is not None
        and req.expected_size == source_stat.st_size
        and _mtime_fingerprint_matches(req.expected_mtime_ns, source_stat.st_mtime_ns)
    )
    if fingerprint_matches:
        verified_hash = expected_hash
    else:
        verified_hash = parsing.compute_hash(source_path).lower()
        if expected_hash is not None and verified_hash != expected_hash:
            raise HTTPException(
                409,
                {
                    "code": "source_changed",
                    "message": "The source changed after inspection; inspect it again before previewing.",
                    "filename": source_path.name,
                    "expected_hash_prefix": expected_hash[:12],
                    "actual_hash_prefix": verified_hash[:12],
                },
            )

    capacity_preview, preview_error = build_capacity_preview(
        source_path,
        file_hash=verified_hash,
        expected_size=source_stat.st_size,
        expected_mtime_ns=source_stat.st_mtime_ns,
        **({"read_mode": req.read_mode} if req.read_mode != "safe" else {}),
    )
    return {
        "read_mode": req.read_mode,
        "capacity_preview": capacity_preview,
        "preview_error": preview_error,
        "verified_hash": verified_hash,
    }


@router.post("/imports/raw-data")
def raw_import_file_data(req: ImportRawDataRequest):
    try:
        source_path = resolve_import_source_path(req.staged_name, req.source_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not source_path.exists():
        raise HTTPException(404, "Source file is missing")
    try:
        # served from the hash-keyed raw cache; the parse happens at most
        # once per file content, not once per page view
        file_hash = parsing.compute_hash(source_path)
        info = cache.build(file_hash, source_path, **({"read_mode": req.read_mode} if req.read_mode != "safe" else {}))
        raw = cache.load_raw(file_hash, info["parser_version"])
        if raw is None:
            raise RuntimeError("raw cache could not be built")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Raw data could not be loaded: {exc}") from exc
    return raw_table_from_frame(raw, offset=req.offset, limit=req.limit)


def _create_imported_cells_impl(
    req: ImportCellsRequest,
    db: Session,
    *,
    job_id: int | None = None,
    submission_id: int | None = None,
):
    try:
        return _create_imported_cells_impl_raw(
            req, db, job_id=job_id, submission_id=submission_id
        )
    except IntegrityError as exc:
        raise _translate_import_integrity_error(req, db, exc) from exc


def _import_request_uses_network(req: ImportCellsRequest) -> bool:
    paths = [
        path
        for draft in req.cells
        for path in [draft.source_path, *(source.source_path for source in draft.sources)]
        if path
    ]
    return any(_is_likely_network_path(Path(path)) for path in paths)


def _create_imported_cells_impl_raw(
    req: ImportCellsRequest,
    db: Session,
    *,
    job_id: int | None = None,
    submission_id: int | None = None,
):
    # Network batches overlap their SMB round trips on one bounded pool for the
    # whole registration (Spec 128 P1); local batches keep the serial path.
    io_pool = ImportFilesystemPool(parallel=_import_request_uses_network(req))
    # Spec 128.1: local copies of network sources for the cache job. Until
    # the job takes them over, any failure removes them.
    copies = RegistrationCopies()
    try:
        return _register_imported_cells(
            req, db, job_id=job_id, submission_id=submission_id, io_pool=io_pool, copies=copies
        )
    finally:
        io_pool.close()
        copies.discard_all()


def _register_imported_cells(
    req: ImportCellsRequest,
    db: Session,
    *,
    job_id: int | None,
    submission_id: int | None,
    io_pool: ImportFilesystemPool,
    copies: RegistrationCopies | None = None,
):
    if not req.cells:
        raise HTTPException(400, "No files selected")
    _validate_import_cell_names(req, db)
    all_staged_keys = [
        source.staged_name
        for draft in req.cells
        for source in normalize_import_cell_sources(draft)
    ]
    try:
        continuations.validate_staged_keys(all_staged_keys)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)
    validated_folder_watches: dict[int, dict] = {}
    for draft in req.cells:
        sources = normalize_import_cell_sources(draft)
        # A non-empty `sources` list is the explicit continued-cell payload;
        # separate-cell drafts use the legacy single staged_name fields.
        if draft.sources and len(sources) == 1 and not (
            draft.folder_watch is not None and draft.folder_watch.enabled
        ):
            raise HTTPException(
                422,
                "A single-source continued Cell requires folder tracking to be enabled.",
            )
        if draft.folder_watch is not None:
            try:
                clean_watch = cell_folder_watch.validate_import_watch(
                    draft.folder_watch.model_dump(),
                    [(source.filename, source.source_path) for source in sources],
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if clean_watch["enabled"]:
                validated_folder_watches[id(draft)] = clean_watch
    target_folder_ids = list(dict.fromkeys(
        ([req.folder_id] if req.folder_id is not None else []) + req.folder_ids
    ))
    for folder_id in target_folder_ids:
        if db.get(Folder, folder_id) is None:
            raise HTTPException(404, "Import target folder is missing")
    requested_groups = list(req.replicate_groups)
    if (req.replicate_group_name or "").strip():
        requested_groups.append(
            ImportReplicateGroupDraft(
                name=(req.replicate_group_name or "").strip(),
                description=req.replicate_group_description,
                staged_names=[import_cell_replicate_key(cell) for cell in req.cells],
            )
        )
    try:
        replicate_plan = import_replicate_plan(req.cells, requested_groups)
    except ImportPlanError as exc:
        raise HTTPException(400, str(exc)) from exc
    grouped_staged_names = {
        staged_name
        for group in replicate_plan["groups"]
        for staged_name in group["staged_names"]
    }

    created = []
    created_cell_ids = []
    cell_ids_by_staged_name: dict[str, int] = {}
    source_file_ids_by_staged_name: dict[str, int] = {}
    cache_jobs: list[dict] = []
    inspected_hashes_by_staged_name: dict[str, str] = {}
    continuation_drafts = [
        draft
        for draft in req.cells
        if (draft.sources and len(normalize_import_cell_sources(draft)) > 1)
        or id(draft) in validated_folder_watches
    ]
    continuation_draft_ids = {id(draft) for draft in continuation_drafts}

    for draft_index, draft in enumerate(req.cells):
        if id(draft) not in continuation_draft_ids:
            # Separate-cell registration needs only source identity, header
            # metadata and relational validation.  Continuation analysis is
            # the path that may schedule timing/cache work, so keep it out of
            # the pre-commit separate-cell path.
            continue
        if job_id is not None:
            sources = normalize_import_cell_sources(draft)
            background_jobs.update_job(
                job_id,
                stage="register",
                phase="validation",
                phase_current=draft_index + 1,
                phase_total=len(req.cells),
                phase_detail="Checking continuation compatibility",
                current_item_id=str(draft_index),
                current_item_label=draft.cell_name.strip() or sources[0].filename,
            )
        normalize_import_cell_sources(draft)
        analysis = _inspect_cell_draft_chain(draft, db)
        for source in analysis.get("sources") or []:
            if source.get("kind") == "staged" and source.get("hash"):
                inspected_hashes_by_staged_name[source["key"]] = source["hash"]
        try:
            continuations.ensure_submittable_chain(analysis)
        except continuations.ContinuationValidationError as exc:
            _raise_continuation_validation(exc)

    # Stage A: consume the immutable inspection payload and resolve every
    # source while the session is still read-only. The first pass deliberately
    # does not query SourceFile one row at a time; the existing identity rows
    # are joined in one batch after all inspected hashes are known.
    prepared_sources_by_staged_name: dict[str, dict] = {}
    source_hashes: set[str] = set()
    stage_a_items = [
        (draft_index, draft, source_draft)
        for draft_index, draft in enumerate(req.cells)
        for source_draft in normalize_import_cell_sources(draft)
    ]
    # Spec 128.2 P1: a network batch resolves each folder that holds several of
    # its sources once, then takes one lstat per file; other sources, and
    # local batches, resolve each file as before.
    resolver = (
        ParentFolderResolver(source_draft.source_path for _index, _draft, source_draft in stage_a_items)
        if io_pool.parallel
        else None
    )
    if io_pool.uses_threads(len(stage_a_items)):
        def prepare_source_filesystem(item) -> dict:
            _draft_index, _draft, source_draft = item
            source_path, source_stat = _resolve_stage_a_source(source_draft, resolver)
            prepared = _complete_prepared_import_source_file(
                _prepare_import_source_filesystem(
                    source_path=source_path,
                    filename=source_draft.filename,
                    expected_hash=inspected_hashes_by_staged_name.get(source_draft.staged_name),
                    inspection=source_draft.inspection,
                    allow_metadata_only=source_draft.allow_metadata_only,
                    read_mode=source_draft.read_mode,
                    source_stat=source_stat,
                ),
                None,
            )
            prepared["submitted_path"] = source_draft.source_path
            return prepared

        completed_sources = 0

        def report_stage_a(index: int) -> None:
            nonlocal completed_sources
            completed_sources += 1
            if job_id is None:
                return
            draft_index, draft, source_draft = stage_a_items[index]
            background_jobs.update_job(
                job_id,
                stage="register",
                phase="validation",
                phase_current=completed_sources,
                phase_total=len(stage_a_items),
                phase_detail="Checking source identity and import constraints",
                current_item_id=str(draft_index),
                current_item_label=draft.cell_name.strip() or source_draft.filename,
            )

        prepared_in_order = io_pool.run_in_order(
            prepare_source_filesystem, stage_a_items, on_done=report_stage_a
        )
        for (_draft_index, _draft, source_draft), prepared in zip(stage_a_items, prepared_in_order):
            prepared_sources_by_staged_name[source_draft.staged_name] = prepared
            source_hashes.add(prepared["hash"])
    else:
        for draft_index, draft in enumerate(req.cells):
            if job_id is not None:
                sources = normalize_import_cell_sources(draft)
                background_jobs.update_job(
                    job_id,
                    stage="register",
                    phase="validation",
                    phase_current=draft_index + 1,
                    phase_total=len(req.cells),
                    phase_detail="Checking source identity and import constraints",
                    current_item_id=str(draft_index),
                    current_item_label=draft.cell_name.strip() or sources[0].filename,
                )
            for source_draft in normalize_import_cell_sources(draft):
                source_path, source_stat = _resolve_stage_a_source(source_draft, resolver)
                prepared_sources_by_staged_name[source_draft.staged_name] = _prepare_import_source_file(
                    db,
                    source_path=source_path,
                    filename=source_draft.filename,
                    expected_hash=inspected_hashes_by_staged_name.get(source_draft.staged_name),
                    inspection=source_draft.inspection,
                    allow_metadata_only=source_draft.allow_metadata_only,
                    read_mode=source_draft.read_mode,
                    existing_sources_by_hash={},
                    source_stat=source_stat,
                )
                prepared_sources_by_staged_name[source_draft.staged_name]["submitted_path"] = source_draft.source_path
                source_hashes.add(prepared_sources_by_staged_name[source_draft.staged_name]["hash"])

    existing_sources_by_hash: dict[str, SourceFile] = {}
    if source_hashes:
        existing_sources_by_hash = {
            source.hash: source
            for source in (
                db.query(SourceFile)
                .options(
                    joinedload(SourceFile.test_link)
                    .joinedload(TestFile.test)
                    .joinedload(Test.cell)
                )
                .filter(SourceFile.hash.in_(source_hashes))
                .all()
            )
        }

    staged_name_by_hash: dict[str, str] = {}
    for staged_name, prepared in prepared_sources_by_staged_name.items():
        file_hash = prepared["hash"]
        if file_hash in staged_name_by_hash:
            previous_name = staged_name_by_hash[file_hash]
            raise HTTPException(
                409,
                {
                    "code": "duplicate_submitted_source",
                    "message": "The same source file was submitted more than once.",
                    "filenames": [prepared_sources_by_staged_name[previous_name]["filename"], prepared["filename"]],
                    "staged_names": [previous_name, staged_name],
                },
            )
        staged_name_by_hash[file_hash] = staged_name
        existing = existing_sources_by_hash.get(file_hash)
        _complete_prepared_import_source_file(prepared, existing)

    # Request errors that need no source bytes are reported before the full
    # hash pass, in the order they had when that pass ran last (Spec 128
    # review 1). The checks in the write phase stay as the authoritative ones.
    _precheck_import_request(db, req, replicate_plan)

    # End the read transaction before Stage B starts. The prepared dictionaries
    # contain only immutable source facts and database ids, so no ORM object
    # from the validation phase is carried into the write transaction.
    db.rollback()

    # Safety invariant 1 (Spec 128, relaxed by Spec 128.2 P4): every source is
    # re-hashed in full before commit, except a settled, unchanged network
    # source with a live inspection copy. The pass runs here, before the first
    # relational write, so SQLite holds no write lock while a network share
    # streams every byte; a write-locked hash pass outlasted other writers'
    # 5 s busy timeout. The stat guard immediately before commit covers the
    # relational write.
    if job_id is not None:
        background_jobs.update_job(job_id, phase_detail="Verifying source contents")
    _validate_prepared_source_fingerprints(prepared_sources_by_staged_name, pool=io_pool, copies=copies)

    next_folder_positions = {
        folder_id: max(
            (
                row[0]
                for row in db.query(FolderCell.position)
                .filter(FolderCell.folder_id == folder_id)
                .all()
            ),
            default=-1,
        ) + 1
        for folder_id in target_folder_ids
    }
    pending_cells: list[dict] = []

    # Build the complete relational graph in memory first. Relationships let
    # SQLAlchemy order the dependent INSERTs, so the batch needs one flush
    # instead of one flush for every Cell, SourceFile, and TestFile.
    for draft_index, draft in enumerate(req.cells):
        if job_id is not None:
            sources = normalize_import_cell_sources(draft)
            background_jobs.update_job(
                job_id,
                stage="register",
                phase="registration",
                phase_current=draft_index + 1,
                phase_total=len(req.cells),
                phase_detail="Preparing relational Cell registration",
                current_item_id=str(draft_index),
                current_item_label=draft.cell_name.strip() or sources[0].filename,
            )
        sources = normalize_import_cell_sources(draft)
        replicate_key = import_cell_replicate_key(draft)

        cell = Cell(name=draft.cell_name.strip(), description=(draft.description or "").strip() or None)
        # Test is an internal compatibility container. Continued import never
        # accepts or derives a user-facing Test name and always creates exactly
        # one row for the newly created Cell.
        test = Test(cell=cell, name="Imported file")
        db.add_all([cell, test])
        if id(draft) in validated_folder_watches:
            db.add(
                CellFolderWatch(
                    cell=cell,
                    **validated_folder_watches[id(draft)],
                )
            )

        if sources:
            first_prepared = prepared_sources_by_staged_name[sources[0].staged_name]
            imported_metadata = cell_metadata_from_header(
                first_prepared["meta"],
                draft.metadata,
            )
            headers = (prepared_sources_by_staged_name[source.staged_name]["meta"] for source in sources)
            if (mass := parsing.first_characteristic_mass_mg(headers)) is not None:
                imported_metadata["active_material_mg"] = str(mass)
            override_values = {
                "override.active_mass_mg": draft.active_mass_mg_override,
                "override.nominal_capacity_mah": draft.nominal_capacity_mah_override,
                "override.electrode_area_cm2": draft.electrode_area_cm2_override,
                "override.active_material_specific_capacity_mah_g":
                    draft.active_material_specific_capacity_mah_g,
            }
            for key, value in override_values.items():
                if value is not None:
                    if value <= 0:
                        raise HTTPException(422, f"{key} must be positive")
                    imported_metadata[key] = str(float(value))
            text_overrides = {
                "override.active_material_preset_id": draft.active_material_preset_id,
                "override.active_material_name": draft.active_material_name,
                "override.electrode_area_preset_id": draft.electrode_area_preset_id,
                "override.electrode_area_preset_name": draft.electrode_area_preset_name,
            }
            for key, value in text_overrides.items():
                text = (value or "").strip()
                if text:
                    imported_metadata[key] = text
            for key, value in imported_metadata.items():
                k = key.strip()
                v = str(value).strip()
                if k and v:
                    db.add(CellMetadata(cell=cell, key=k, value=v))

        source_objects: list[tuple[ImportSourceDraft, SourceFile]] = []
        for position, source_draft in enumerate(sources):
            prepared_source = prepared_sources_by_staged_name[source_draft.staged_name]
            sf = _persist_prepared_import_source_file(db, prepared_source)
            db.add(TestFile(test=test, file=sf, position=position))
            source_objects.append((source_draft, sf))
            if not prepared_source["cache_ready"] and not prepared_source["metadata_only"]:
                cache_jobs.append(
                    {
                        "staged_name": source_draft.staged_name,
                        "hash": prepared_source["hash"],
                        "path": str(prepared_source["source_path"]),
                        "read_mode": prepared_source.get("read_mode", "safe"),
                        "source_fingerprint": {
                            "hash": prepared_source["hash"],
                            "size": prepared_source["size"],
                            "mtime_ns": prepared_source["observed_mtime_ns"],
                        },
                        **({"network_source": True} if _is_likely_network_path(prepared_source["source_path"]) else {}),
                        **(
                            {"registration_copy": prepared_source["registration_copy"]}
                            if prepared_source.get("registration_copy")
                            else {}
                        ),
                    }
                )
        pending_cells.append(
            {
                "cell": cell,
                "test": test,
                "sources": sources,
                "source_objects": source_objects,
                "replicate_key": replicate_key,
            }
        )

    db.flush()

    # A newly created watch must remember matching files that were already in
    # the selected folder but were not part of this import. They remain
    # visible as ignored candidates until the user deliberately retries one.
    for pending in pending_cells:
        watch = (
            db.query(CellFolderWatch)
            .filter(CellFolderWatch.cell_id == pending["cell"].id)
            .one_or_none()
        )
        if watch is not None:
            cell_folder_watch.initialize_watch_baseline(db, watch)

    for pending in pending_cells:
        cell = pending["cell"]
        test = pending["test"]
        sources = pending["sources"]
        replicate_key = pending["replicate_key"]
        created_source_ids = [source.id for _, source in pending["source_objects"]]
        for source_draft, source in pending["source_objects"]:
            source_file_ids_by_staged_name[source_draft.staged_name] = source.id

        if replicate_key not in grouped_staged_names:
            for folder_id in target_folder_ids:
                db.add(
                    FolderCell(
                        folder_id=folder_id,
                        cell_id=cell.id,
                        position=next_folder_positions[folder_id],
                    )
                )
                next_folder_positions[folder_id] += 1

        created.append(
            {
                "cell_id": cell.id,
                "cell_name": cell.name,
                "source_file_ids": created_source_ids,
                "file_id": created_source_ids[0] if created_source_ids else None,
                "filename": sources[0].filename,
                "sources": _test_sources_payload(test),
            }
        )
        created_cell_ids.append(cell.id)
        cell_ids_by_staged_name[replicate_key] = cell.id

    replicate_groups = []
    for planned_group in replicate_plan["groups"]:
        group_name = planned_group["name"]
        group_cell_ids = [cell_ids_by_staged_name[name] for name in planned_group["staged_names"]]
        if db.query(ReplicateGroup).filter(ReplicateGroup.name == group_name).first() is not None:
            raise HTTPException(409, f"Replicate group already exists: {group_name}")
        group = ReplicateGroup(
            name=group_name,
            description=planned_group["description"],
        )
        db.add(group)
        db.flush()
        for position, cell_id in enumerate(group_cell_ids):
            db.add(ReplicateGroupCell(group_id=group.id, cell_id=cell_id, position=position))
        for folder_id in target_folder_ids:
            position = max(
                (
                    row[0]
                    for row in db.query(FolderReplicateGroup.position)
                    .filter(FolderReplicateGroup.folder_id == folder_id)
                    .all()
                ),
                default=-1,
            )
            db.add(FolderReplicateGroup(folder_id=folder_id, group_id=group.id, position=position + 1))
        replicate_groups.append({"id": group.id, "name": group.name, "cell_ids": group_cell_ids})
    record_activity(
        db,
        category="import",
        action="import_cells",
        message=(
            f"Imported {len(created_cell_ids)} cells"
            + (f" and {len(replicate_groups)} replicate groups" if replicate_groups else "")
        ),
        details={
            "cell_ids": created_cell_ids,
            "source_file_ids": list(source_file_ids_by_staged_name.values()),
            "replicate_group_ids": [group["id"] for group in replicate_groups],
            "folder_ids": target_folder_ids,
            "parsing_started": bool(cache_jobs),
        },
    )
    _remember_import_folders(db, [
        Path(source.path).parent
        for pending in pending_cells
        for draft, source in pending["source_objects"]
        if draft.source_path
    ])
    if submission_id is not None:
        submission = db.get(ImportSubmission, submission_id)
        if submission is not None:
            # This durable marker commits atomically with the Cell rows. If
            # later job bookkeeping fails, the retry path can still tell that
            # registration already happened.
            submission.status = "committed"
            submission.error = None
    _stat_guard_prepared_sources(prepared_sources_by_staged_name, pool=io_pool)
    db.commit()
    if job_id is not None:
        background_jobs.update_job(job_id, registration_committed=True, created_cell_ids=created_cell_ids)
    if job_id is not None:
        for draft_index in range(len(req.cells)):
            background_jobs.record_result(
                job_id,
                str(draft_index),
                status="ready",
                detail="Cell registration committed",
            )
        background_jobs.update_job(
            job_id,
            phase="completed",
            phase_current=len(req.cells),
            phase_total=len(req.cells),
            phase_detail="Relational registration committed; scientific preparation continues separately",
            stage="register",
            registration_committed=True,
            status="completed",
            description="Cell registration committed",
        )
    cache_handoff = start_import_cache_jobs(source_file_ids_by_staged_name, cache_jobs)
    if copies is not None:
        copies.hand_off()
    return {
        "created": created,
        "replicate_group": replicate_groups[0] if len(replicate_groups) == 1 else None,
        "replicate_groups": replicate_groups,
        "parsing_started": bool(cache_jobs),
        "cache_jobs": cache_handoff,
    }


def _import_submission_response(
    submission: ImportSubmission,
    *,
    fallback_status: str | None = None,
) -> dict:
    live_job = background_jobs.get_job(submission.job_id) if submission.job_id is not None else None
    status = (live_job or {}).get("status") or submission.status or fallback_status or "accepted"
    if status in {"committed", "failed_committed"}:
        status = "failed"
    return {
        "accepted": True,
        "job_id": submission.job_id,
        "job_token": submission.token,
        "submitted_cells": submission.submitted_cells,
        "submitted_sources": submission.submitted_sources,
        "status": status,
        "registration_committed": bool(
            (live_job or {}).get("registration_committed")
            or submission.status in {"committed", "completed", "failed_committed"}
        ),
    }


def run_import_registration_job(
    req: ImportCellsRequest,
    background_job_id: int,
    submission_id: int | None = None,
) -> None:
    """Register an accepted import outside the request thread.

    The request payload is already copied before this worker is started. The
    worker owns its SQLAlchemy session and rolls it back on every pre-commit
    failure, while the cache handoff remains post-commit work.
    """
    db: Session | None = None
    try:
        apply_background_thread_priority()
        db = SessionLocal()
        record_activity(
            db,
            category="import",
            action="import_registration_started",
            message=f"Registering {len(req.cells)} imported cells",
            details={
                "background_job_id": background_job_id,
                "submitted_cells": len(req.cells),
            },
        )
        if submission_id is not None:
            submission = db.get(ImportSubmission, submission_id)
            if submission is not None:
                submission.status = "running"
                submission.started_at = datetime.now(timezone.utc)
        db.commit()
        result = _create_imported_cells_impl(
            req,
            db,
            job_id=background_job_id,
            submission_id=submission_id,
        )
        record_activity(
            db,
            category="import",
            action="import_registration_completed",
            message=f"Registered {len(result.get('created', []))} imported cells",
            details={
                "background_job_id": background_job_id,
                "cell_ids": [item["cell_id"] for item in result.get("created", [])],
            },
        )
        if submission_id is not None:
            submission = db.get(ImportSubmission, submission_id)
            if submission is not None:
                submission.status = "completed"
                submission.error = None
                submission.finished_at = datetime.now(timezone.utc)
        db.commit()
        background_jobs.update_job(
            background_job_id,
            registration_committed=True,
            cache_handoff_complete=True,
            cache_job_id=(result.get("cache_jobs") or {}).get("job_id"),
            status="completed",
            description=(
                f"Imported {len(result.get('created', []))} cells; "
                "scientific preparation continues separately"
                if result.get("parsing_started")
                else f"Imported {len(result.get('created', []))} cells"
            ),
        )
    except Exception as exc:
        if isinstance(exc, IntegrityError) and db is not None:
            failure = _translate_import_integrity_error(req, db, exc)
        else:
            failure = exc
        failure_detail = getattr(failure, "detail", None)
        if db is not None and failure is exc:
            db.rollback()
        registration_committed = False
        try:
            if submission_id is not None and db is not None:
                submission = db.get(ImportSubmission, submission_id)
                if submission is not None:
                    registration_committed = submission.status in {
                        "committed",
                        "completed",
                        "failed_committed",
                    }
                    submission.status = "failed_committed" if registration_committed else "failed"
                    submission.error = _import_job_error(failure)
                    submission.finished_at = datetime.now(timezone.utc)
            if db is not None:
                record_activity(
                    db,
                    category="import",
                    action="import_registration_failed",
                    message="Imported Cell registration failed",
                    severity="error",
                    details={
                        "background_job_id": background_job_id,
                        "error": _import_job_error(failure),
                        "error_code": failure_detail.get("code")
                        if isinstance(failure_detail, dict)
                        else None,
                        "conflicts": failure_detail.get("conflicts", [])
                        if isinstance(failure_detail, dict)
                        else [],
                    },
                )
                db.commit()
        except Exception:
            if db is not None:
                db.rollback()
        background_jobs.update_job(
            background_job_id,
            status="failed",
            registration_committed=registration_committed,
            error=_import_job_error(failure),
            error_code=failure_detail.get("code") if isinstance(failure_detail, dict) else None,
            error_details=failure_detail if isinstance(failure_detail, dict) else None,
            description="Cell registration failed",
        )
    finally:
        if db is not None:
            db.close()


def _accept_imported_cells(req: ImportCellsRequest, *, db: Session | None = None):
    if not req.cells:
        raise HTTPException(400, "No files selected")
    frozen_request = req.model_copy(deep=True)
    submitted_sources = sum(
        len(normalize_import_cell_sources(draft))
        for draft in frozen_request.cells
    )
    submission_fingerprint = hashlib.sha256(
        json.dumps(
            frozen_request.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    items = []
    for index, draft in enumerate(frozen_request.cells):
        sources = normalize_import_cell_sources(draft)
        items.append({
            "id": str(index),
            "label": draft.cell_name.strip() or sources[0].filename,
        })
    job_id, created = background_jobs.create_or_get_job(
        kind="import_register",
        title="Registering imported cells",
        description="Validating and registering Cells",
        total=len(frozen_request.cells),
        items=items,
        token=frozen_request.job_token,
        fingerprint=submission_fingerprint,
    )
    submission = None
    if frozen_request.job_token and db is not None:
        submission = db.query(ImportSubmission).filter(
            ImportSubmission.token == frozen_request.job_token
        ).first()
        if submission is not None:
            if submission.fingerprint != submission_fingerprint:
                if created:
                    background_jobs.discard_job(job_id)
                raise HTTPException(409, "This import submission token was already used for another payload")
            if created:
                background_jobs.discard_job(job_id)
            return _import_submission_response(submission)
        if created:
            try:
                # Reject name conflicts before claiming the durable
                # submission or starting the registration worker.
                _validate_import_cell_names(frozen_request, db)
            except HTTPException:
                background_jobs.discard_job(job_id)
                raise
        submission = ImportSubmission(
            token=frozen_request.job_token,
            fingerprint=submission_fingerprint,
            job_id=job_id,
            submitted_cells=len(frozen_request.cells),
            submitted_sources=submitted_sources,
            status="accepted",
        )
        db.add(submission)
        try:
            db.commit()
            db.refresh(submission)
        except IntegrityError:
            db.rollback()
            if created:
                background_jobs.discard_job(job_id)
            submission = db.query(ImportSubmission).filter(
                ImportSubmission.token == frozen_request.job_token
            ).first()
            if submission is None:
                raise HTTPException(
                    409,
                    {
                        "code": "import_submission_conflict",
                        "message": "This import submission could not be claimed safely. Please retry the import.",
                        "conflicts": [],
                    },
                )
            if submission.fingerprint != submission_fingerprint:
                if created:
                    background_jobs.discard_job(job_id)
                raise HTTPException(409, "This import submission token was already used for another payload")
            return _import_submission_response(submission)
    if created and db is not None and submission is None:
        try:
            # Reject name conflicts synchronously, before claiming a durable
            # submission or starting the registration worker.
            _validate_import_cell_names(frozen_request, db)
        except HTTPException:
            background_jobs.discard_job(job_id)
            raise
    existing = background_jobs.get_job(job_id)
    if not created:
        if existing and existing.get("payload_fingerprint") != submission_fingerprint:
            raise HTTPException(409, "This import submission token was already used for another payload")
        return {
            "accepted": True,
            "job_id": job_id,
            "job_token": frozen_request.job_token,
            "submitted_cells": len(frozen_request.cells),
            "submitted_sources": submitted_sources,
            "status": existing["status"] if existing else "running",
        }
    background_jobs.update_job(job_id, stage="register", total_bytes=0)
    thread = threading.Thread(
        target=run_import_registration_job,
        args=(frozen_request, job_id, submission.id if submission is not None else None),
        daemon=True,
    )
    thread.start()
    return {
        "accepted": True,
        "job_id": job_id,
        "job_token": frozen_request.job_token,
        "submitted_cells": len(frozen_request.cells),
        "submitted_sources": submitted_sources,
        "status": "running",
    }


@router.post("/imports/cells", status_code=202)
def create_imported_cells_endpoint(req: ImportCellsRequest, db: Session = Depends(get_db)):
    return _accept_imported_cells(req, db=db)


def create_imported_cells(req: ImportCellsRequest, db: Session | None = None):
    """Compatibility wrapper for direct callers of the former synchronous helper.

    HTTP callers use ``create_imported_cells_endpoint`` and receive the queued
    202 response. Focused internal callers that explicitly provide a session
    retain the old synchronous helper semantics for migration/test coverage.
    """
    if db is not None:
        return _create_imported_cells_impl(req, db, job_id=None)
    return _accept_imported_cells(req)


@router.post("/scan")
def start_scan(req: ScanRequest):
    if not Path(req.path).is_dir():
        raise HTTPException(400, f"Not a directory: {req.path}")
    return scanner.start_scan(req.path, parse_now=req.parse_now)


@router.get("/scan/jobs")
def scan_jobs():
    return scanner.list_jobs()


@router.get("/scan/jobs/{job_id}")
def scan_job(job_id: int):
    job = scanner.get_job(job_id)
    if job is None:
        raise HTTPException(404, "No such job")
    return job


@router.get("/files")
def list_files(registered: bool | None = None, db: Session = Depends(get_db)):
    files = db.query(SourceFile).order_by(SourceFile.created_at.desc()).all()
    out = [file_dict(f) for f in files]
    if registered is not None:
        out = [f for f in out if f["registered"] == registered]
    return out


@router.get("/files/{file_id}")
def get_file(file_id: int, db: Session = Depends(get_db)):
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    return file_dict(sf)


@router.post("/files/{file_id}/parse")
def parse_file(file_id: int, db: Session = Depends(get_db)):
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    ensure_source_can_produce_canonical_cycling(sf)
    if not Path(sf.path).exists():
        source_location.set_location_status(sf, "offline")
        db.commit()
        raise HTTPException(409, "Source file is offline; cannot parse")
    return file_dict(scanner.parse_file(db, sf))


@router.post("/files/{file_id}/check")
def check_file(file_id: int, db: Session = Depends(get_db)):
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    return file_dict(scanner.check_location(db, sf))


@router.post("/files/{file_id}/update-from-source")
def update_file_from_source(file_id: int, db: Session = Depends(get_db)):
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    try:
        return file_dict(scanner.update_source_from_path(db, sf))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/files/{file_id}")
def delete_file(file_id: int, db: Session = Depends(get_db)):
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    if sf.test_link is not None:
        raise HTTPException(409, "File is registered to a test; detach it first")
    db.delete(sf)
    db.commit()
    return {"ok": True}


@router.get("/files/{file_id}/preview")
def preview_file(file_id: int, kind: str = "cycles", db: Session = Depends(get_db)):
    """Quick plot data straight from a file — no registration required
    ('plot a cell seconds after import')."""
    sf = db.get(SourceFile, file_id)
    if sf is None:
        raise HTTPException(404, "No such file")
    ensure_source_can_produce_canonical_cycling(sf)
    expected = parsing.current_parser_identity_for_source(sf)
    preview_identity = None
    if (parsing._has_cp_electrodes(sf.header_meta) and sf.parser_version != expected):
        from ..services import analysis_engine

        # Review round 8 (L3): the request-path identity rules. A
        # science-equivalent registered cache is used as it is while the file
        # can't be read here without a download, a share or a check; the
        # source is read again only when a render would read it.
        usable = analysis_engine.usable_parser_identity(sf)
        if usable != expected:
            preview_identity = usable
        else:
            if not Path(sf.path).is_file():
                raise HTTPException(409, "The corrected CP voltage cache needs the original source file; restore it and prepare the cache again.")
            if analysis_engine.source_readable_without_download_on_request(sf):
                scanner.parse_file(db, sf)
                if sf.parse_status == "error":
                    raise HTTPException(422, f"Parse failed: {sf.parse_error}")
            elif cache.raw_path(sf.hash, expected).is_file():
                # Review round 9 (L2): the corrected cache is already prepared,
                # so the preview reads it; the file is not read here.
                preview_identity = expected
            else:
                raise HTTPException(
                    409,
                    "The corrected CP voltage cache isn't prepared yet, and the source file can't be read "
                    "here now: it is stored online only, on a network share, or changed since it was "
                    "last checked. Update it from source or prepare the cache again.",
                )
    if sf.parse_status != "parsed":
        if not Path(sf.path).exists():
            raise HTTPException(409, "File is offline and has no cache yet")
        scanner.parse_file(db, sf)
        if sf.parse_status == "error":
            raise HTTPException(422, f"Parse failed: {sf.parse_error}")

    pv = preview_identity or sf.parser_version or (
        parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    )
    if kind == "raw":
        df = cache.load_raw(sf.hash, pv)
        if df is None:
            raise HTTPException(409, "No raw cache available")
        step = max(1, len(df) // 5000)
        df = df.iloc[::step]
        return {
            "kind": "raw",
            "time_s": [float(v) for v in df["time_s"]],
            "voltage_v": [float(v) for v in df["voltage_v"]],
            "current_ma": [float(v) for v in df["current_ma"]],
        }
    df = cache.load_cycles(sf.hash, pv, CALC_VERSION)
    if df is None:
        raise HTTPException(409, "No cycle cache available")
    df = df.replace({np.nan: None})
    return {"kind": "cycles", "columns": list(df.columns), "rows": df.drop(columns=["start_timestamp"], errors="ignore").to_dict("records")}


class RegisterRequest(BaseModel):
    """Register files into the identity layer with minimal input.
    Either pick an existing cell/test or name new ones."""

    file_ids: list[int]
    cell_id: int | None = None
    cell_name: str | None = None
    test_id: int | None = None
    test_name: str | None = None


@router.post("/register")
def register_files(req: RegisterRequest, db: Session = Depends(get_db)):
    files = [db.get(SourceFile, fid) for fid in req.file_ids]
    if any(f is None for f in files):
        raise HTTPException(404, "One or more files not found")
    for f in files:
        if f.test_link is not None:
            raise HTTPException(409, f"{f.filename} is already registered")

    existing_cell = db.get(Cell, req.cell_id) if req.cell_id is not None else None
    if req.test_id is not None or (existing_cell is not None and existing_cell.tests):
        raise HTTPException(
            409,
            {
                "code": "continuation_lifecycle_required",
                "message": (
                    "Adding a source to an existing Cell/Test must use the continuation "
                    "inspection and lifecycle API."
                ),
            },
        )

    if req.cell_id is not None:
        cell = existing_cell
        if cell is None:
            raise HTTPException(404, "No such cell")
    else:
        name = (req.cell_name or "").strip()
        if not name:
            # sensible default from file metadata — but never forced
            name = files[0].barcode or files[0].remarks or Path(files[0].filename).stem
        cell = db.query(Cell).filter(Cell.name == name).first()
        if cell is not None and cell.tests:
            raise HTTPException(
                409,
                {
                    "code": "continuation_lifecycle_required",
                    "message": (
                        "Adding a source to an existing Cell/Test must use the continuation "
                        "inspection and lifecycle API."
                    ),
                },
            )
        if cell is None:
            cell = Cell(name=name)
            db.add(cell)
            db.flush()

    if req.test_id is not None:
        test = db.get(Test, req.test_id)
        if test is None or test.cell_id != cell.id:
            raise HTTPException(404, "No such test on that cell")
    else:
        test = Test(cell_id=cell.id, name=(req.test_name or "").strip() or f"Test {len(cell.tests) + 1}")
        db.add(test)
        db.flush()

    characteristic = parsing.first_characteristic_mass_mg(file.header_meta for file in files)
    if characteristic is not None and not any(entry.key == "active_material_mg" for entry in cell.metadata_entries):
        db.add(CellMetadata(cell=cell, key="active_material_mg", value=str(characteristic)))
    base = max((l.position for l in test.file_links), default=-1) + 1
    for i, f in enumerate(files):
        db.add(TestFile(test_id=test.id, file_id=f.id, position=base + i))
    db.commit()
    return {"cell_id": cell.id, "cell_name": cell.name, "test_id": test.id, "test_name": test.name}


class AttachContinuationsRequest(BaseModel):
    sources: list[ContinuationInspectSourceRequest]


class SourceChangeImpactRequest(BaseModel):
    operation: str
    sources: list[ContinuationInspectSourceRequest] = []
    file_ids: list[int] = []
    detach_file_id: int | None = None


class DetachSourceRequest(BaseModel):
    confirm: bool = False
    confirmation_token: str | None = None


class ReorderRequest(BaseModel):
    file_ids: list[int]


def _load_test_or_404(db: Session, test_id: int) -> Test:
    test = db.get(Test, test_id)
    if test is None:
        raise HTTPException(404, "No such test")
    tests = db.query(Test.id).filter(Test.cell_id == test.cell_id).all()
    if len(tests) != 1:
        raise HTTPException(
            409,
            {
                "code": "single_internal_test_required",
                "message": "This Cell must have exactly one internal source-chain row.",
                "cell_id": test.cell_id,
                "test_count": len(tests),
            },
        )
    return test


def _load_cell_single_test_or_404(db: Session, cell_id: int) -> tuple[Cell, Test]:
    cell = db.get(Cell, cell_id)
    if cell is None:
        raise HTTPException(404, "No such cell")
    tests = db.query(Test).filter(Test.cell_id == cell.id).order_by(Test.id).all()
    if len(tests) != 1:
        raise HTTPException(
            409,
            {
                "code": "single_internal_test_required",
                "message": "This Cell must have exactly one internal source-chain row.",
                "cell_id": cell.id,
                "test_count": len(tests),
            },
        )
    return cell, tests[0]


def _inspect_test_chain(
    db: Session,
    test: Test,
    staged_sources: list[ContinuationInspectSourceRequest],
    *,
    proposed_file_ids: list[int] | None = None,
) -> dict:
    proposed_ids = (
        analysis_usage.ordered_test_file_ids(test)
        if proposed_file_ids is None
        else list(proposed_file_ids)
    )
    ordered_sources, staged_keys = _proposed_cell_continuation_sources(
        db,
        test,
        proposed_file_ids=proposed_ids,
        staged_sources=staged_sources,
    )
    if staged_keys:
        return continuations.analyze_continuation_chain(
            ordered_sources,
            staged_keys=staged_keys,
            proposed_staged_order=staged_keys,
        )
    return continuations.analyze_existing_order_chain(ordered_sources)


def _proposed_cell_continuation_sources(
    db: Session,
    test: Test,
    *,
    proposed_file_ids: list[int],
    staged_sources: list[ContinuationInspectSourceRequest],
) -> tuple[list[dict], list[str]]:
    staged_keys = [source.staged_name for source in staged_sources]
    try:
        continuations.validate_staged_keys(staged_keys)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)

    staged_by_key = {source.staged_name: source for source in staged_sources}
    proposed_chain = analysis_usage.proposed_cell_source_chain(
        test.cell,
        test,
        proposed_file_ids=proposed_file_ids,
        staged_names=staged_keys,
        staged_filenames=[
            _clean_filename(Path(source.source_path or source.staged_name).name)
            for source in staged_sources
        ],
    )
    links_by_key = {
        (candidate_test.id, link.file_id): link
        for candidate_test in test.cell.tests
        for link in candidate_test.file_links
    }
    ordered_sources: list[dict] = []
    for input_order, entry in enumerate(proposed_chain):
        staged_name = entry.get("staged_name")
        if staged_name is not None:
            ordered_sources.append(
                _continuation_staged_source(
                    staged_by_key[staged_name],
                    db,
                    existing_test_id=test.id,
                    input_order=input_order,
                )
            )
            continue
        link = links_by_key.get((entry["test_id"], entry["file_id"]))
        if link is None:
            raise HTTPException(409, "Proposed continuation order references an unknown source")
        ordered_sources.append(
            _continuation_existing_source(
                link,
                existing_test_id=entry["test_id"],
                input_order=input_order,
            )
        )
    return ordered_sources, staged_keys


def _inspect_existing_order(
    db: Session,
    test: Test,
    proposed_file_ids: list[int],
) -> dict:
    return _inspect_test_chain(
        db,
        test,
        [],
        proposed_file_ids=proposed_file_ids,
    )


@router.post("/tests/{test_id}/source-change/impact")
def preview_test_source_change(
    test_id: int,
    req: SourceChangeImpactRequest,
    db: Session = Depends(get_db),
):
    test = _load_test_or_404(db, test_id)
    operation = req.operation.strip().lower()
    if operation not in {"attach", "reorder", "detach"}:
        raise HTTPException(400, "operation must be attach, reorder, or detach")

    current_file_ids = analysis_usage.ordered_test_file_ids(test)
    if operation == "attach":
        if not req.sources:
            raise HTTPException(400, "Attach impact preview requires staged sources")
        try:
            continuations.validate_staged_keys([source.staged_name for source in req.sources])
        except continuations.ContinuationValidationError as exc:
            _raise_continuation_validation(exc)
        staged_filenames = [
            _clean_filename(Path(source.source_path or source.staged_name).name)
            for source in req.sources
        ]
        return analysis_usage.preview_source_change_impact(
            db,
            test=test,
            operation="attach",
            proposed_file_ids=current_file_ids,
            staged_filenames=staged_filenames,
            staged_names=[source.staged_name for source in req.sources],
        )

    if operation == "reorder":
        try:
            continuations.validate_exact_file_id_permutation(current_file_ids, req.file_ids)
        except continuations.ContinuationValidationError as exc:
            _raise_continuation_validation(exc)
        return analysis_usage.preview_source_change_impact(
            db,
            test=test,
            operation="reorder",
            proposed_file_ids=req.file_ids,
        )

    if req.detach_file_id is None:
        raise HTTPException(400, "Detach impact preview requires detach_file_id")
    if req.detach_file_id not in current_file_ids:
        raise HTTPException(404, "File is not attached to that test")
    if len(current_file_ids) <= 1:
        raise HTTPException(409, "Cannot detach the last source from a test")
    proposed = [file_id for file_id in current_file_ids if file_id != req.detach_file_id]
    return analysis_usage.preview_source_change_impact(
        db,
        test=test,
        operation="detach",
        proposed_file_ids=proposed,
        detach_file_id=req.detach_file_id,
    )


# Set by the MCP attach handler (Spec 126.17): called after the final digest, immediately before the commit.
# The app's own callers leave it unset. A context variable keeps the route signature free of a callback.
ATTACH_BEFORE_COMMIT: contextvars.ContextVar = contextvars.ContextVar("attach_before_commit", default=None)


@router.post("/tests/{test_id}/continuations")
def attach_continuations(
    test_id: int,
    req: AttachContinuationsRequest,
    db: Session = Depends(get_db),
):
    if not req.sources:
        raise HTTPException(400, "At least one staged source is required")
    test = _load_test_or_404(db, test_id)
    cell = test.cell
    old_order = _test_sources_payload(test)
    old_tracked = analysis_usage.tracked_source_file_id(cell)

    analysis = _inspect_test_chain(db, test, req.sources)
    inspected_hashes_by_staged_name = {
        source["key"]: source["hash"]
        for source in analysis.get("sources") or []
        if source.get("kind") == "staged" and source.get("hash")
    }
    try:
        continuations.ensure_submittable_chain(analysis)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)
    # A network attachment hashes before the write lock (Spec 128 P1); the
    # commit then needs only a stat guard. Local attachments are unchanged.
    network_attach = any(
        _is_likely_network_path(Path(source.source_path))
        for source in req.sources
        if source.source_path
    )
    hashed_fingerprints: dict[str, parsing.SourceFingerprint] = {}
    if network_attach:
        hashed_fingerprints = _validate_staged_source_snapshots(
            req.sources, inspected_hashes_by_staged_name, full_digest=True
        )
    else:
        _validate_staged_source_snapshots(req.sources, inspected_hashes_by_staged_name)

    # Take the write lock first, then read the next position by query, so no other writer can append in between.
    db.execute(text("UPDATE tests SET id = id WHERE id = :id"), {"id": test.id})
    last_position = db.query(func.max(TestFile.position)).filter(TestFile.test_id == test.id).scalar()
    base_position = (last_position if last_position is not None else -1) + 1
    attached_ids: list[int] = []
    recent_import_folders: list[Path] = []
    cache_jobs: list[dict] = []
    source_file_ids_by_staged_name: dict[str, int] = {}
    try:
        for offset, source_draft in enumerate(req.sources):
            filename = _clean_filename(Path(source_draft.source_path or source_draft.staged_name).name)
            try:
                source_path = resolve_import_source_path(
                    source_draft.staged_name,
                    source_draft.source_path,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            sf = _register_or_refresh_source_file(
                db,
                source_path=source_path,
                filename=filename,
                expected_hash=inspected_hashes_by_staged_name.get(source_draft.staged_name),
                inspection=source_draft.inspection,
                allow_metadata_only=source_draft.allow_metadata_only,
                read_mode=source_draft.read_mode,
            )
            if network_attach:
                _require_registered_source_matches(sf, hashed_fingerprints.get(source_draft.staged_name))
            db.add(TestFile(test_id=test.id, file_id=sf.id, position=base_position + offset))
            if not parsing.source_metadata_only({"raw": sf.header_meta}):
                sf.parse_status = "parsing"
                sf.parse_error = None
                sf.capacity_summary_status = "pending"
            db.flush()
            attached_ids.append(sf.id)
            if source_draft.source_path:
                recent_import_folders.append(source_path.parent)
            source_file_ids_by_staged_name[source_draft.staged_name] = sf.id
            if sf.parse_status != "metadata_only":
                cache_jobs.append(
                    {
                        "staged_name": source_draft.staged_name,
                        "hash": sf.hash,
                        "path": str(source_path),
                        "read_mode": source_draft.read_mode,
                        "source_fingerprint": {
                            "hash": sf.hash,
                            "size": sf.observed_size if sf.observed_size is not None else sf.size,
                            "mtime_ns": sf.observed_mtime_ns,
                        },
                        **({"network_source": True} if _is_likely_network_path(source_path) else {}),
                    }
                )
        _record_source_lifecycle_activity(
            db,
            action="continuation_attached",
            message=(
                f"Attached {len(attached_ids)} continuation"
                f"{'s' if len(attached_ids) != 1 else ''} to {cell.name}"
            ),
            cell=cell,
            test=test,
            details={
                "attached_source_ids": attached_ids,
                "attached_hash_prefixes": [
                    continuations.hash_prefix(db.get(SourceFile, source_id).hash)
                    for source_id in attached_ids
                ],
                "old_tracked_source_id": old_tracked,
                "previous_source_order": old_order,
            },
        )
        if network_attach:
            _validate_registered_source_fingerprints(db, attached_ids, verify_hash=False)
        else:
            _validate_registered_source_fingerprints(db, attached_ids)
        _remember_import_folders(db, recent_import_folders)
        if (before_commit := ATTACH_BEFORE_COMMIT.get()) is not None:
            before_commit()  # an AI client's call that was cancelled or ran late during the digest stops here
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    start_import_cache_jobs(source_file_ids_by_staged_name, cache_jobs)
    invalidated = _post_commit_source_invalidation(
        db,
        cell,
        reason="continuation_attached",
        source_id=attached_ids[-1] if attached_ids else None,
        source_ids=attached_ids,
        queue_warmup=False,
    )
    db.refresh(test)
    return _lifecycle_mutation_response(
        test,
        cell,
        invalidated=invalidated,
        cache_jobs={"parsing_started": bool(cache_jobs), "attached_source_ids": attached_ids},
    )


@router.post("/tests/{test_id}/detach/{file_id}")
def detach_file(
    test_id: int,
    file_id: int,
    req: DetachSourceRequest | None = None,
    db: Session = Depends(get_db),
):
    test = _load_test_or_404(db, test_id)
    cell = test.cell
    current_file_ids = analysis_usage.ordered_test_file_ids(test)
    link = (
        db.query(TestFile).filter(TestFile.test_id == test_id, TestFile.file_id == file_id).first()
    )
    if link is None:
        raise HTTPException(404, "File is not attached to that test")
    if len(current_file_ids) <= 1:
        raise HTTPException(409, "Cannot detach the last source from a test")

    proposed = [current_id for current_id in current_file_ids if current_id != file_id]
    body = req or DetachSourceRequest()
    analysis = _inspect_test_chain(
        db,
        test,
        [],
        proposed_file_ids=proposed,
    )
    try:
        continuations.ensure_submittable_chain(analysis)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)

    impact = analysis_usage.preview_source_change_impact(
        db,
        test=test,
        operation="detach",
        proposed_file_ids=proposed,
        detach_file_id=file_id,
    )
    if not body.confirm or body.confirmation_token != impact["confirmation_token"]:
        raise HTTPException(
            422,
            {
                "message": "Impact confirmation is required before detaching a source.",
                "impact": impact,
            },
        )

    detached = db.get(SourceFile, file_id)
    old_order = _test_sources_payload(test)
    old_tracked = analysis_usage.tracked_source_file_id(cell)
    detached_filename = detached.filename if detached is not None else f"Source {file_id}"
    detached_hash_prefix = continuations.hash_prefix(detached.hash if detached else None)
    try:
        db.delete(link)
        db.flush()
        _record_source_lifecycle_activity(
            db,
            action="continuation_detached",
            message=f"Detached {detached_filename} from {cell.name}",
            cell=cell,
            test=test,
            details={
                "detached_source_id": file_id,
                "detached_hash_prefix": detached_hash_prefix,
                "old_tracked_source_id": old_tracked,
                "previous_source_order": old_order,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    invalidated = _post_commit_source_invalidation(
        db,
        cell,
        reason="continuation_detached",
        source_id=file_id,
    )
    db.refresh(test)
    response = _lifecycle_mutation_response(test, cell, invalidated=invalidated)
    response["detached_source_id"] = file_id
    return response


@router.post("/tests/{test_id}/reorder")
def reorder_files(test_id: int, req: ReorderRequest, db: Session = Depends(get_db)):
    test = _load_test_or_404(db, test_id)
    cell = test.cell
    current_file_ids = analysis_usage.ordered_test_file_ids(test)
    try:
        continuations.validate_exact_file_id_permutation(current_file_ids, req.file_ids)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)

    if req.file_ids == current_file_ids:
        invalidated = {"analysis_ids": [], "queued_plots": 0}
        return _lifecycle_mutation_response(test, cell, invalidated=invalidated)

    analysis = _inspect_existing_order(db, test, req.file_ids)
    try:
        continuations.ensure_submittable_chain(analysis)
    except continuations.ContinuationValidationError as exc:
        _raise_continuation_validation(exc)

    old_order = _test_sources_payload(test)
    old_tracked = analysis_usage.tracked_source_file_id(cell)
    pos = {fid: index for index, fid in enumerate(req.file_ids)}
    try:
        for link in test.file_links:
            link.position = pos[link.file_id]
        db.flush()
        _record_source_lifecycle_activity(
            db,
            action="source_order_changed",
            message=f"Reordered sources for {cell.name}",
            cell=cell,
            test=test,
            details={
                "old_tracked_source_id": old_tracked,
                "previous_source_order": old_order,
                "proposed_source_order": _test_sources_payload(test),
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    invalidated = _post_commit_source_invalidation(
        db,
        cell,
        reason="source_order_changed",
    )
    db.refresh(test)
    return _lifecycle_mutation_response(test, cell, invalidated=invalidated)


def _cell_level_mutation_response(result: dict) -> dict:
    """Remove the internal Test envelope from the Cell-level API contract."""
    internal = result.pop("test", None) or {}
    result["sources"] = internal.get("sources", [])
    return result


def _cell_proposal_analysis(
    db: Session,
    test: Test,
    req: SourceChangeImpactRequest,
) -> dict:
    operation = req.operation.strip().lower()
    current_file_ids = analysis_usage.ordered_test_file_ids(test)
    if operation == "attach":
        if not req.sources:
            raise HTTPException(400, "Attach impact preview requires staged sources")
        return _inspect_test_chain(db, test, req.sources, proposed_file_ids=current_file_ids)
    if operation == "reorder":
        try:
            continuations.validate_exact_file_id_permutation(current_file_ids, req.file_ids)
        except continuations.ContinuationValidationError as exc:
            _raise_continuation_validation(exc)
        return _inspect_existing_order(db, test, req.file_ids)
    if req.detach_file_id is None or req.detach_file_id not in current_file_ids:
        raise HTTPException(404, "File is not attached to this Cell")
    if len(current_file_ids) <= 1:
        raise HTTPException(409, "Cannot detach the last source from a Cell")
    proposed = [file_id for file_id in current_file_ids if file_id != req.detach_file_id]
    return _inspect_existing_order(db, test, proposed)


@router.post("/cells/{cell_id}/source-change/impact")
def preview_cell_source_change(
    cell_id: int,
    req: SourceChangeImpactRequest,
    db: Session = Depends(get_db),
):
    _cell, test = _load_cell_single_test_or_404(db, cell_id)
    impact = preview_test_source_change(test.id, req, db)
    impact["inspection"] = _cell_proposal_analysis(db, test, req)
    impact.pop("test_id", None)
    impact.pop("test_name", None)
    return impact


@router.post("/cells/{cell_id}/continuations")
def attach_cell_continuations(
    cell_id: int,
    req: AttachContinuationsRequest,
    db: Session = Depends(get_db),
):
    _cell, test = _load_cell_single_test_or_404(db, cell_id)
    return _cell_level_mutation_response(attach_continuations(test.id, req, db))


@router.post("/cells/{cell_id}/reorder")
def reorder_cell_sources(
    cell_id: int,
    req: ReorderRequest,
    db: Session = Depends(get_db),
):
    _cell, test = _load_cell_single_test_or_404(db, cell_id)
    return _cell_level_mutation_response(reorder_files(test.id, req, db))


class MergeCellRequest(BaseModel):
    accept_findings: list[str] = Field(default_factory=list, max_length=50)
    # The IDs of the confirmation findings the dialog showed; a finding not among them is refused (409).
    confirmed_finding_ids: list[str] | None = Field(default=None, max_length=200)


def _merge_http_error(error) -> HTTPException:
    return HTTPException(error.status, {"message": error.message, **error.detail})


@router.get("/cells/{cell_id}/merge-from/{other_id}/preview")
def preview_cell_merge(cell_id: int, other_id: int, db: Session = Depends(get_db)):
    """Check what merging another cell's sources into this one would do. Changes nothing (Spec 126.17)."""
    from ..services import cell_merge

    try:
        return cell_merge.preview(db, cell_id, other_id)
    except cell_merge.MergeError as error:
        raise _merge_http_error(error) from None


@router.post("/cells/{cell_id}/merge-from/{other_id}")
def merge_cell_from(
    cell_id: int,
    other_id: int,
    req: MergeCellRequest | None = None,
    db: Session = Depends(get_db),
):
    """Move every source of another cell to the end of this cell's chain and remove the empty cell."""
    from ..services import cell_merge

    try:
        return cell_merge.merge(
            db,
            cell_id,
            other_id,
            (req.accept_findings if req else []),
            confirmed_ids=(req.confirmed_finding_ids if req else None),
        )
    except cell_merge.MergeError as error:
        raise _merge_http_error(error) from None


@router.post("/cells/{cell_id}/detach/{file_id}")
def detach_cell_source(
    cell_id: int,
    file_id: int,
    req: DetachSourceRequest | None = None,
    db: Session = Depends(get_db),
):
    _cell, test = _load_cell_single_test_or_404(db, cell_id)
    return _cell_level_mutation_response(detach_file(test.id, file_id, req, db))


def _folder_watch_response(db: Session, cell_id: int) -> dict:
    from ..services import automation, source_monitor

    watch = db.query(CellFolderWatch).filter(CellFolderWatch.cell_id == cell_id).one_or_none()
    monitoring = source_monitor.monitoring_state(db)
    return {
        "watch": cell_folder_watch.watch_payload(
            watch,
            global_monitor_enabled=bool(monitoring["enabled"]),
            automation_paused=automation.is_paused(db),
        ),
        "global_monitor_enabled": bool(monitoring["enabled"]),
        "automation_paused": automation.is_paused(db),
    }


@router.get("/cells/{cell_id}/folder-watch")
def get_cell_folder_watch(cell_id: int, db: Session = Depends(get_db)):
    _load_cell_single_test_or_404(db, cell_id)
    return _folder_watch_response(db, cell_id)


@router.post("/imports/folder-watch-preview")
def preview_folder_watch(payload: FolderWatchPreviewRequest):
    try:
        return cell_folder_watch.preview_watch_files(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/cells/{cell_id}/folder-watch")
def update_cell_folder_watch(
    cell_id: int,
    payload: FolderWatchDraft,
    db: Session = Depends(get_db),
):
    cell, _test = _load_cell_single_test_or_404(db, cell_id)
    try:
        watch = cell_folder_watch.create_or_update_watch(db, cell_id, payload.model_dump())
        record_activity(
            db,
            category="cell",
            action="update_folder_watch",
            message=f"Updated folder tracking for Cell {cell.name}",
            entity_type="cell",
            entity_id=cell_id,
            details={
                "enabled": bool(watch.enabled),
                "extensions": watch.extensions,
                "ordering_rule": watch.ordering_rule,
            },
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return _folder_watch_response(db, cell_id)


@router.delete("/cells/{cell_id}/folder-watch")
def delete_cell_folder_watch(cell_id: int, db: Session = Depends(get_db)):
    cell, _test = _load_cell_single_test_or_404(db, cell_id)
    watch = db.query(CellFolderWatch).filter(CellFolderWatch.cell_id == cell_id).one_or_none()
    if watch is not None:
        db.delete(watch)
        record_activity(
            db,
            category="cell",
            action="delete_folder_watch",
            message=f"Disabled folder tracking for Cell {cell.name}",
            entity_type="cell",
            entity_id=cell_id,
        )
        db.commit()
    return _folder_watch_response(db, cell_id)


@router.post("/cells/{cell_id}/folder-watch/candidates/{candidate_id}/retry")
def retry_cell_folder_watch_candidate(
    cell_id: int,
    candidate_id: int,
    db: Session = Depends(get_db),
):
    cell, _test = _load_cell_single_test_or_404(db, cell_id)
    try:
        candidate = cell_folder_watch.reset_candidate(db, cell_id, candidate_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    record_activity(
        db,
        category="cell",
        action="retry_folder_watch_candidate",
        message=f"Retried a folder-tracking candidate for Cell {cell.name}",
        entity_type="cell",
        entity_id=cell_id,
    )
    watch_id = candidate.watch_id
    append_again = candidate.status == cell_folder_watch.DOWNLOAD_APPROVED_STATUS
    db.commit()
    if append_again:
        # Spec 131 review round 9 (M1): a file an Append left still preparing
        # is checked again at once, even with source monitoring off.
        cell_folder_watch.start_watch_now(watch_id)
    return _folder_watch_response(db, cell_id)


@router.post("/cells/{cell_id}/folder-watch/candidates/{candidate_id}/append")
def append_cell_folder_watch_candidate(
    cell_id: int,
    candidate_id: int,
    db: Session = Depends(get_db),
):
    """Spec 131 E: download and append a file that waits because it is online only."""
    cell, _test = _load_cell_single_test_or_404(db, cell_id)
    try:
        candidate = cell_folder_watch.approve_candidate_download(db, cell_id, candidate_id)
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    record_activity(
        db,
        category="cell",
        action="append_folder_watch_candidate",
        message=f"Asked to download and append an online-only file for Cell {cell.name}",
        entity_type="cell",
        entity_id=cell_id,
    )
    watch_id = candidate.watch_id
    db.commit()
    # Checked at once rather than at the next scheduled folder check.
    cell_folder_watch.start_watch_now(watch_id)
    return _folder_watch_response(db, cell_id)


@router.delete("/cells/{cell_id}/folder-watch/candidates/{candidate_id}")
def ignore_cell_folder_watch_candidate(
    cell_id: int,
    candidate_id: int,
    db: Session = Depends(get_db),
):
    cell, _test = _load_cell_single_test_or_404(db, cell_id)
    if not cell_folder_watch.delete_candidate(db, cell_id, candidate_id):
        raise HTTPException(404, "Folder-tracking candidate was not found.")
    record_activity(
        db,
        category="cell",
        action="ignore_folder_watch_candidate",
        message=f"Ignored a folder-tracking candidate for Cell {cell.name}",
        entity_type="cell",
        entity_id=cell_id,
    )
    db.commit()
    return _folder_watch_response(db, cell_id)
