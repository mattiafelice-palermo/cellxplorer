"""Background folder scanning & file registration.

Scan a directory for supported cycler files (.nda/.ndax/.xlsx/.mpr) → hash → header parse → upsert
SourceFile rows. Relinking is automatic: if a hash is already known but the
path moved, the path attribute is updated (identity is the hash).

Single-user app: one background thread, simple in-memory job registry.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import traceback
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import SourceFile
from . import background_jobs, cache, cloud_files, maccor_metadata, parsing
from . import scientific_preparation
from . import network_paths, reader_identity, source_location

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_jobs: dict[int, dict] = {}
_next_id = 1
_capacity_backfill_lock = threading.Lock()
# Review round 2 (L5): the summary state each source had before a preparation
# job marked it pending, keyed by (job id, source id), so a source the job skips
# without reading (online only) gets exactly its earlier state back.
_capacity_prior_summary_status: dict[tuple[int, int], str | None] = {}
_capacity_backfill_running = False
_capacity_backfill_job_id: int | None = None
_capacity_backfill_adaptive = False
_capacity_backfill_foreground_active = False
_capacity_backfill_background_requested = threading.Event()


class SourceChangedDuringRead(RuntimeError):
    """Raised when a source keeps growing while an automatic update reads it."""


def source_signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _require_signature(path: Path, expected: tuple[int, int]) -> None:
    try:
        current = source_signature(path)
    except OSError as exc:
        raise SourceChangedDuringRead("Source became unavailable while it was being read") from exc
    if current != expected:
        raise SourceChangedDuringRead("Source is still changing; update deferred")


def _assert_stable_fingerprint(
    path: Path,
    fingerprint: parsing.SourceFingerprint,
) -> None:
    try:
        parsing.assert_source_fingerprint(path, fingerprint, verify_hash=False)
    except parsing.SourceIdentityError as exc:
        raise SourceChangedDuringRead("Source is still changing; update deferred") from exc


def _refresh_gcpl_dimensions(sf: SourceFile, settings: dict | None) -> None:
    if not settings or "active_material_mass_unit" not in settings:
        return
    header = sf.header_meta or {}
    stored = header.get("settings") or {}
    if "active_material_mass_g" not in stored or "active_material_mass_unit" in stored:
        return
    old_mass = sf.active_mass_mg
    sf.active_mass_mg = settings["active_material_mass_mg"]
    sf.header_meta = {**header, "settings": {**stored, **settings}}
    # Only refresh the copied primary-source summary. Explicit overrides,
    # user-entered values, and masses from other sources retain their owner.
    link = sf.test_link
    if old_mass is not None and link and link.test.file_links[0] is link:
        for entry in link.test.cell.metadata_entries:
            if entry.key == "active_material_mg" and entry.value == str(old_mass):
                if sf.active_mass_mg is None:
                    link.test.cell.metadata_entries.remove(entry)
                else:
                    entry.value = str(sf.active_mass_mg)
                break


def _needs_maccor_header_refresh(sf: SourceFile) -> bool:
    return maccor_metadata.stored_fields(sf) is not None and "maccor_normalization" not in sf.header_meta


def _read_maccor_upgrade_header(path: Path, fingerprint: parsing.SourceFingerprint | None) -> dict:
    meta = parsing.read_header_metadata(path)
    parsing.ensure_supported_source_metadata(path, meta)
    if fingerprint is not None:
        _assert_stable_fingerprint(path, fingerprint)
    return meta


def apply_capacity_summary(sf: SourceFile, info: dict) -> None:
    sf.total_charge_capacity_mah = info.get("total_charge_capacity_mah")
    sf.total_discharge_capacity_mah = info.get("total_discharge_capacity_mah")
    sf.max_discharge_capacity_mah = info.get("max_discharge_capacity_mah")
    sf.capacity_summary_status = "ready"
    _refresh_gcpl_dimensions(sf, info.get("gcpl_cell_dimensions"))
    if (meta := info.get("maccor_upgrade_header")) is not None:
        sf.header_meta = {**(sf.header_meta or {}), **meta["raw"]}
        sf.active_mass_mg = meta["active_mass_mg"]
        for key in ("device_info", "channel", "remarks", "start_time"):
            if meta.get(key) is not None:
                setattr(sf, key, meta[key])
    parsing.record_source_interpretation(sf, info)


def _has_current_scientific_cache(sf: SourceFile) -> bool:
    """Cheap "is this source's cache at its current expected identity" check.

    Resolves the expected parser identity from the source's stored extension
    alone (Spec 040.3) — no file I/O, no parser import — so this stays safe
    to call from list/backfill paths for many sources at once.
    """
    expected = parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    return cache.raw_path(sf.hash, expected).is_file() and cache.has_cycles(
        sf.hash,
        expected,
        cache.CALC_VERSION,
    )


def _needs_raw_layout_preparation(sf: SourceFile) -> bool:
    """Return a bounded cache-metadata predicate for legacy raw layout.

    Checking the sidecar/footer only inspects compact Parquet metadata.  The
    expensive raw conversion is left to the existing background preparation
    worker and is never performed while a list endpoint or startup renderer is
    waiting on this predicate.
    """
    expected = parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    if not cache.raw_path(sf.hash, expected).is_file():
        return False
    return not cache.raw_layout_is_current(sf.hash, expected)


def _needs_time_capacity_derived_preparation(sf: SourceFile) -> bool:
    """Return true only for an existing current raw layout without its sidecar."""

    expected = parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    if not cache.raw_path(sf.hash, expected).is_file():
        # A deliberately cleaned raw cache must not be recreated solely for
        # this optional optimization.
        return False
    if not cache.raw_layout_is_current(sf.hash, expected):
        # The existing layout predicate owns the raw -> indexed conversion;
        # the worker prepares the derived artifact after that boundary.
        return False
    return not cache.time_capacity_derived_is_current(sf.hash, expected)


def _needs_identity_bring_forward(sf: SourceFile) -> bool:
    """True when an upgrade — not a deliberate cache clean — left this
    source's own registration behind its format's current parser identity.

    Spec 042. `cache_maintenance.py` never writes `SourceFile.parser_version`
    (verified: no reference to it anywhere in that module), so the two
    situations Spec 040.3's on-demand gate deliberately leaves unresolved are
    separable relationally, with no file I/O and no cache-existence check:

    - the user deliberately cleaned this source's cache: `parser_version`
      still equals the current expected identity, cache files are simply
      absent — this function returns False, and the startup backfill's
      other criteria (which key on `capacity_summary_status`, not on cache
      presence for an already-current source) correctly leave it alone;
    - an application upgrade changed the expected identity for this source's
      format: `parser_version` no longer matches — this function returns
      True, and the source belongs in the startup preparation work set so
      the library recovers without the user discovering Settings > Cache.

    This only brings the SourceFile's OWN registration forward to a fresh
    build at the current identity. It has nothing to do with — and must
    never be confused with — 040.3's `analysis_engine` reparse gate, which
    protects a saved analysis pinned to an older identity from ever being
    silently recomputed under a newer one. Both caches (old pinned, new
    current) coexist on disk under different identity-keyed filenames
    (`cache.raw_path`/`cache.cycles_path`); rebuilding the source's own
    current-identity cache here neither deletes nor relabels the pinned one.

    `location_status` excludes sources already proven unreachable or changed
    (by this backfill's own failed attempts, by `analysis_engine`, or by
    scan/monitor activity) so a permanently offline source is retried once —
    the failed attempt sets `location_status`, per `_apply_capacity_source_result`
    — and then skipped on every later startup without repeated retry churn.
    """
    if sf.location_status != "online":
        return False
    if sf.parser_version is None:
        return False
    expected = parsing.current_parser_identity_for_source(sf) or parsing.PARSER_VERSION
    return sf.parser_version != expected


def reconcile_retired_biologic_sources(db: Session) -> int:
    """Reconcile persisted BioLogic MPR identities without source I/O.

    The query is deliberately bounded by extension and the explicit
    pre-current identity list. It does not inspect source paths or cache
    files, and it includes offline rows so a disconnected library receives
    the same truthful capability state as an online one. The gcpl3 retirement
    and the post-R8 gcpl4 layout reconciliation have separate state rules in
    ``parsing``; the previous gcpl5/gcpl6/gcpl7 identities are handled by the
    source-reading upgrade pass below.
    """

    reconciliation_identities = parsing.BIOLOGIC_MPR_RECONCILIATION_IDENTITIES
    if not reconciliation_identities:
        return 0
    sources = (
        db.query(SourceFile)
        .filter(
            SourceFile.ext == "mpr",
            SourceFile.parser_version.in_(reconciliation_identities),
        )
        .all()
    )
    changed = 0
    for source in sources:
        if parsing.source_uses_retired_biologic_parser(source):
            changed += int(parsing.reclassify_retired_biologic_source(source))
        elif parsing.source_uses_pre_r8_biologic_parser(source):
            changed += int(parsing.reclassify_pre_r8_biologic_source(source))
    if changed:
        db.commit()
    return changed


def reinspect_legacy_biologic_sources(db: Session) -> int:
    """Rebuild registrations from the immediately prior BioLogic identity.

    Previous BioLogic identities were registered before the current
    candidate/verified boundary. The single-direction fallback, the
    gcpl7-to-gcpl8 neutral-preamble widening, the gcpl9 registry-layout change,
    the gcpl10 protocol-cycle reconstruction change, gcpl11 settings-profile
    support, gcpl12 capacity-counter interpretation, gcpl13 CP/OCV layout
    admission with narrow counter-parity precision, and gcpl14 complete
    charge/discharge cycle accounting change the canonical
    capability contract, so an online source must pass the current
    header/full-parse path before it can become usable. Offline rows are
    downgraded database-only so their old relational summaries cannot remain
    live; they stay relinkable and are retried when the user restores the
    source.
    """

    identities = parsing.LEGACY_BIOLOGIC_MPR_PARSER_IDENTITIES
    if not identities:
        return 0
    sources = (
        db.query(SourceFile)
        .filter(
            SourceFile.ext == "mpr",
            SourceFile.parser_version.in_(identities),
        )
        .all()
    )
    refreshed = 0
    for source in sources:
        if source.location_status != "online":
            parsing.mark_biologic_mpr_reinspection_required(
                source,
                detail="the previous BioLogic parser identity is offline and cannot be re-inspected",
            )
            db.commit()
            refreshed += 1
            continue
        if not Path(source.path).exists():
            source_location.set_location_status(source, "offline")
            parsing.mark_biologic_mpr_reinspection_required(
                source,
                detail="the previous BioLogic parser identity has no readable source path",
            )
            db.commit()
            refreshed += 1
            continue
        try:
            update_source_from_path(db, source)
            refreshed += 1
        except Exception as exc:
            parsing.mark_biologic_mpr_reinspection_required(
                source,
                detail=str(exc),
            )
            db.commit()
            logger.warning(
                "BioLogic parser upgrade reinspection failed for %s: %s",
                source.filename,
                exc,
            )
    return refreshed


def scientific_preparation_worker_count(
    n_jobs: int,
    *,
    logical_cpus: int | None = None,
) -> int:
    """Conservative foreground worker count for copied-library preparation."""
    available = logical_cpus if logical_cpus is not None else (os.cpu_count() or 1)
    half_cpus = max(1, int(available) // 2)
    return max(1, min(max(1, int(n_jobs)), 4, half_cpus))


def request_capacity_backfill_background() -> dict[str, Any] | None:
    """Make the active copied-library preparation drain into serial background work."""
    with _capacity_backfill_lock:
        if (
            not _capacity_backfill_running
            or not _capacity_backfill_adaptive
            or _capacity_backfill_job_id is None
        ):
            return None
        _capacity_backfill_background_requested.set()
        job_id = _capacity_backfill_job_id
        transition_pending = _capacity_backfill_foreground_active
    background_jobs.update_job(
        job_id,
        resource_mode="background",
        workers=1,
        transition_pending=transition_pending,
        description=(
            "Finishing active files, then continuing serially in the background"
            if transition_pending
            else "Continuing scientific preparation serially in the background"
        ),
    )
    return {
        "jobId": job_id,
        "resourceMode": "background",
        "workers": 1,
        "transitionPending": transition_pending,
    }


def start_capacity_summary_backfill(
    *,
    prepare_missing: bool = False,
) -> dict:
    """Populate missing summaries and optionally prepare every missing cache.

    A Stable-to-Beta copy carries a durable preparation marker, so its first
    post-activation pass prepares all current-version scientific caches. Normal
    startups only repair incomplete summaries and therefore do not recreate
    caches that the user deliberately cleaned.
    """
    global _capacity_backfill_adaptive
    global _capacity_backfill_job_id
    global _capacity_backfill_foreground_active
    global _capacity_backfill_running
    with _capacity_backfill_lock:
        if _capacity_backfill_running:
            return (
                background_jobs.get_job(_capacity_backfill_job_id)
                if _capacity_backfill_job_id is not None
                else {"id": None, "status": "running", "total": 0}
            ) or {"id": _capacity_backfill_job_id, "status": "running", "total": 0}
        _capacity_backfill_running = True

    db = SessionLocal()
    try:
        # Do this before selecting parsed sources. A withdrawn or pre-R8 row
        # can otherwise enter the normal identity path with stale capability
        # state when the current gcpl14 build fails closed.
        reconcile_retired_biologic_sources(db)
        reinspect_legacy_biologic_sources(db)
        preparation_state = scientific_preparation.get_state(db)
        copied_library_preparation = scientific_preparation.is_pending(preparation_state)
        prepare_all_missing = prepare_missing or copied_library_preparation
        parsed_sources = (
            db.query(SourceFile)
            .filter(SourceFile.parse_status == "parsed")
            .all()
        )
        parsed_sources = [
            source
            for source in parsed_sources
            if not parsing.source_record_metadata_only(source)
        ]
        # Spec 042: bring an identity-mismatched source's own registration
        # forward unconditionally — independent of `prepare_missing` — so an
        # upgrade that changes the expected parser identity self-heals on the
        # next normal startup rather than requiring the user to find
        # Settings > Cache > Prepare missing. This never widens to sources
        # that are merely missing a cache at their still-current identity
        # (a deliberate clean); see `_needs_identity_bring_forward`.
        identity_bring_forward_ids = {
            sf.id for sf in parsed_sources if _needs_identity_bring_forward(sf)
        }
        # Spec 131 review H1: never read (download) an online-only source to
        # bring its identity forward; `reader_identity` decides, with a stat only.
        identity_bring_forward_ids = reader_identity.bring_forward_without_download(
            db, parsed_sources, identity_bring_forward_ids,
        )
        sources = [
            sf
            for sf in parsed_sources
            if sf.capacity_summary_status != "ready"
            or (prepare_all_missing and not _has_current_scientific_cache(sf))
            or sf.id in identity_bring_forward_ids
            or _needs_raw_layout_preparation(sf)
            or _needs_time_capacity_derived_preparation(sf)
        ]

        if not sources:
            if scientific_preparation.is_pending(preparation_state):
                scientific_preparation.set_state(
                    db,
                    "complete",
                    total=0,
                    completed=0,
                    failed=0,
                )
                db.commit()
            with _capacity_backfill_lock:
                _capacity_backfill_running = False
                _capacity_backfill_job_id = None
                _capacity_backfill_adaptive = False
                _capacity_backfill_foreground_active = False
                _capacity_backfill_background_requested.clear()
            return {"id": None, "status": "completed", "total": 0, "completed": 0}

        # A source pulled in only because it needs its identity brought
        # forward keeps its "ready" summary untouched here rather than being
        # flipped to "pending" and possibly back to "error" on a permanently
        # unreachable source: `cell_capacity_totals` withholds ALL of a
        # cell's totals while any one source is not "ready", and this
        # source's already-computed numbers remain truthful throughout the
        # rebuild (only its per-cycle preview cache is being refreshed at
        # the new identity, not its capacity totals). Downgrading a working
        # "ready" summary to "error" purely because a permanently offline
        # source cannot be reparsed would blank a cell's totals that were
        # correctly showing a moment before the upgrade. `location_status`
        # already carries the truthful "source unreachable" signal for that
        # source; `capacity_summary_status` is deliberately left alone.
        layout_preparation_ids = {
            sf.id for sf in sources if _needs_raw_layout_preparation(sf)
        }
        derived_preparation_ids = {
            sf.id
            for sf in sources
            if _needs_time_capacity_derived_preparation(sf)
        }
        prepare_effective = (
            prepare_all_missing
            or bool(identity_bring_forward_ids)
            or bool(layout_preparation_ids)
            or bool(derived_preparation_ids)
        )
        prior_summary_status = {
            sf.id: sf.capacity_summary_status
            for sf in sources
            if sf.capacity_summary_status != "ready"
        }
        for sf in sources:
            if sf.capacity_summary_status != "ready":
                sf.capacity_summary_status = "pending"
        title = (
            "Preparing copied library"
            if scientific_preparation.is_pending(preparation_state)
            else "Preparing scientific data"
            if prepare_effective
            else "Capacity totals"
        )
        description = (
            f"Preparing scientific data for {len(sources)} source files"
            if prepare_effective
            else f"Calculating cached capacity totals for {len(sources)} cells"
        )
        job_id = background_jobs.create_job(
            kind="scientific_preparation" if prepare_effective else "capacity_summary",
            title=title,
            description=description,
            total=len(sources),
            items=[{"id": sf.id, "label": sf.filename} for sf in sources],
        )
        with _capacity_backfill_lock:
            _capacity_backfill_job_id = job_id
            for source_id, prior in prior_summary_status.items():
                _capacity_prior_summary_status[(job_id, source_id)] = prior
            _capacity_backfill_adaptive = copied_library_preparation
            _capacity_backfill_foreground_active = False
            _capacity_backfill_background_requested.clear()
        initial_workers = (
            scientific_preparation_worker_count(len(sources))
            if copied_library_preparation
            else 1
        )
        background_jobs.update_job(
            job_id,
            resource_mode="foreground" if copied_library_preparation else "background",
            workers=initial_workers,
            transition_pending=False,
        )
        if scientific_preparation.is_pending(preparation_state):
            scientific_preparation.set_state(
                db,
                "running",
                jobId=job_id,
                total=len(sources),
                completed=0,
                failed=0,
            )
        db.commit()
        source_ids = [sf.id for sf in sources]
    except Exception:
        with _capacity_backfill_lock:
            _capacity_backfill_running = False
            _capacity_backfill_job_id = None
            _capacity_backfill_adaptive = False
            _capacity_backfill_foreground_active = False
            _capacity_backfill_background_requested.clear()
        raise
    finally:
        db.close()

    threading.Thread(
        target=_run_capacity_summary_backfill,
        args=(
            source_ids,
            job_id,
            prepare_all_missing,
            copied_library_preparation,
        ),
        daemon=True,
        name="capacity-summary-backfill",
    ).start()
    return background_jobs.get_job(job_id) or {
        "id": job_id,
        "status": "running",
        "total": len(source_ids),
        "completed": 0,
    }


def _capacity_source_job(
    sf: SourceFile,
    *,
    prepare_all_missing: bool,
) -> dict[str, Any]:
    observed_size = sf.observed_size if sf.observed_size is not None else sf.size
    observed_mtime_ns = sf.observed_mtime_ns
    # Very old SourceFile rows predate the stored stat snapshot. Establish the
    # cheap stat half of the identity before dispatching the worker; the worker
    # still hashes once and rejects bytes that do not match sf.hash.
    if observed_mtime_ns is None:
        try:
            source_stat = Path(sf.path).stat()
        except OSError:
            source_stat = None
        if source_stat is not None:
            observed_size = source_stat.st_size
            observed_mtime_ns = source_stat.st_mtime_ns
            if sf.location_status == "online":
                # Review round 2 (M1): stored only for an online source; an
                # offline or changing one's stat is not known to be the
                # registered content's (see source_location).
                sf.observed_size = observed_size
                sf.observed_mtime_ns = observed_mtime_ns
    return {
        "id": sf.id,
        "hash": sf.hash,
        "path": sf.path,
        "size": observed_size,
        "filename": sf.filename,
        "ext": sf.ext,
        "read_mode": parsing.source_read_mode(sf),
        "expected_parser_version": parsing.current_parser_identity_for_source(sf),
        "registered_parser_version": sf.parser_version,
        "refresh_maccor_header": _needs_maccor_header_refresh(sf),
        "source_fingerprint": {
            "hash": sf.hash,
            "size": observed_size,
            "mtime_ns": observed_mtime_ns,
        },
        "summary_was_ready": sf.capacity_summary_status == "ready",
        "prepare_all_missing": prepare_all_missing,
        "prepare_layout": _needs_raw_layout_preparation(sf),
        "prepare_derived": (
            prepare_all_missing or _needs_time_capacity_derived_preparation(sf)
        ),
    }


def _prepare_capacity_source_worker(job: dict[str, Any]) -> dict[str, Any]:
    """Build one source cache without touching SQLite or process-local job state."""
    location_status: str | None = None
    layout_only = False
    source_fingerprint = job.get("source_fingerprint")
    try:
        if not isinstance(source_fingerprint, dict):
            source_fingerprint = {
                "hash": job["hash"],
                "size": job["size"],
                "mtime_ns": job.get("mtime_ns"),
            }
        expected_hash = str(source_fingerprint["hash"])
        expected_size = int(source_fingerprint["size"])
        expected_mtime_ns = source_fingerprint.get("mtime_ns")
        expected_fingerprint = (
            parsing.SourceFingerprint(
                expected_hash,
                expected_size,
                int(expected_mtime_ns),
            )
            if expected_mtime_ns is not None
            else None
        )
        expected = (
            job.get("expected_parser_version")
            or parsing.current_parser_identity_for_extension(job.get("ext"), read_mode=job.get("read_mode", "safe"))
            or parsing.PARSER_VERSION
        )
        cycles = cache.load_cycles(
            job["hash"],
            expected,
            cache.CALC_VERSION,
        )
        raw_ready = cache.raw_path(job["hash"], expected).is_file()
        identity_bring_forward = (
            job.get("registered_parser_version") is not None
            and job["registered_parser_version"] != expected
        )
        if cycles is None or (job["prepare_all_missing"] and not raw_ready) or identity_bring_forward or job.get("refresh_maccor_header"):
            source_path = Path(job["path"])
            try:
                source_stat = source_path.stat()
            except OSError as exc:
                location_status = "offline"
                raise FileNotFoundError("Original source file is unavailable") from exc
            if cloud_files.stat_cloud_only(source_stat) and not job.get("allow_online_only"):
                # Spec 131 review H1: background preparation never downloads an
                # online-only file. Nothing about the source changes; its
                # existing cache stays in use.
                return {
                    "ok": False,
                    "online_only": True,
                    "error": cloud_files.online_only_refusal_text(
                        job.get("filename") or source_path.name, source_stat.st_size
                    ),
                    "layout_only": False,
                    "location_status": None,
                    "source_fingerprint": source_fingerprint,
                }
            if expected_fingerprint is None:
                expected_fingerprint = parsing.SourceFingerprint(
                    expected_hash,
                    source_stat.st_size,
                    source_stat.st_mtime_ns,
                )
                source_fingerprint = {
                    "hash": expected_fingerprint.hash,
                    "size": expected_fingerprint.size,
                    "mtime_ns": expected_fingerprint.mtime_ns,
                }
            try:
                _assert_stable_fingerprint(source_path, expected_fingerprint)
            except SourceChangedDuringRead:
                location_status = "changed"
                raise
            location_status = "online"
            try:
                info = cache.build(
                    job["hash"],
                    source_path,
                    expected_fingerprint=expected_fingerprint,
                    **({"read_mode": job["read_mode"]} if job.get("read_mode", "safe") != "safe" else {}),
                )
                if job.get("refresh_maccor_header"):
                    info["maccor_upgrade_header"] = _read_maccor_upgrade_header(source_path, expected_fingerprint)
            except cache.SourceChangedDuringBuild as exc:
                location_status = "changed"
                raise SourceChangedDuringRead(str(exc)) from exc
            _assert_stable_fingerprint(source_path, expected_fingerprint)
            return {
                "ok": True,
                "built": True,
                "info": info,
                "location_status": location_status,
                "source_fingerprint": source_fingerprint,
            }
        if raw_ready and not cache.raw_layout_is_current(job["hash"], expected):
            # Existing raw bytes are sufficient.  This is deliberately kept
            # separate from source parsing so offline caches can be converted
            # without changing their SourceFile lifecycle state.
            layout_only = True
            cache.prepare_raw_layout(job["hash"], expected)
        derived_error: str | None = None
        derived_prepared = False
        if raw_ready and (job.get("prepare_derived") or layout_only):
            try:
                derived_result = cache.prepare_time_capacity_derived(job["hash"], expected)
                derived_prepared = derived_result.get("status") == "ready"
                if not derived_prepared:
                    derived_error = str(derived_result.get("error") or derived_result.get("status"))
            except Exception as exc:
                # The sidecar is optional performance state.  Keep the valid
                # raw/cycle cache and its relational lifecycle usable when
                # preparation fails.
                derived_error = str(exc)
                logger.exception(
                    "prepared Time/Capacity cache upgrade failed for %s",
                    job["hash"][:12],
                )
        return {
            "ok": True,
            "built": False,
            "layout_prepared": layout_only,
            "layout_only": layout_only and not derived_prepared,
            "derived_prepared": derived_prepared,
            "derived_error": derived_error,
            "info": cache.capacity_totals(cycles),
            "location_status": location_status,
            "source_fingerprint": source_fingerprint,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "layout_only": layout_only,
            "location_status": location_status,
            "source_fingerprint": source_fingerprint,
        }


def _capacity_source_job_matches(sf: SourceFile, source_job: dict[str, Any]) -> bool:
    fingerprint = source_job.get("source_fingerprint") or {}
    expected_mtime = fingerprint.get("mtime_ns")
    current_mtime = sf.observed_mtime_ns
    try:
        expected_size = int(fingerprint.get("size", source_job.get("size", -1)))
        expected_mtime_value = int(expected_mtime) if expected_mtime is not None else None
    except (TypeError, ValueError):
        return False
    mtime_matches = (
        current_mtime is None
        if expected_mtime_value is None
        else current_mtime is not None and int(current_mtime) == expected_mtime_value
    )
    return (
        sf.path == source_job.get("path")
        and sf.hash.casefold() == str(source_job.get("hash") or "").casefold()
        and int(sf.observed_size if sf.observed_size is not None else sf.size) == expected_size
        and mtime_matches
        and (not source_job.get("expected_parser_version")
             or parsing.current_parser_identity_for_source(sf) == source_job["expected_parser_version"])
    )


def _load_capacity_source_job(
    db: Session,
    source_id: int,
    job_id: int,
    prepare_all_missing: bool,
) -> dict[str, Any] | None:
    sf = db.get(SourceFile, source_id)
    if sf is None:
        background_jobs.record_result(
            job_id,
            source_id,
            status="missing",
            detail="Scientific preparation skipped because the source record is gone",
            counter="missing",
        )
        return None
    background_jobs.update_item(job_id, sf.id, status="processing")
    source_job = _capacity_source_job(sf, prepare_all_missing=prepare_all_missing)
    source_job["allow_online_only"] = cloud_files.auto_download_enabled(db)
    with _capacity_backfill_lock:
        if (job_id, sf.id) in _capacity_prior_summary_status:
            source_job["prior_capacity_summary_status"] = _capacity_prior_summary_status[(job_id, sf.id)]
    # Persist a legacy row's newly established stat half before the worker is
    # dispatched. Otherwise the publication session quite correctly sees the
    # old NULL snapshot and classifies every result as stale.
    db.commit()
    return source_job


def _apply_capacity_source_result(
    db: Session,
    job_id: int,
    source_job: dict[str, Any],
    result: dict[str, Any],
) -> tuple[int, int]:
    # Do not trust the session identity map: a source can be relinked or
    # replaced by another request while the worker is reading bytes.
    sf = (
        db.query(SourceFile)
        .populate_existing()
        .filter(SourceFile.id == source_job["id"])
        .one_or_none()
    )
    if sf is None:
        background_jobs.record_result(
            job_id,
            source_job["id"],
            status="missing",
            detail="Scientific preparation result discarded because the source record is gone",
            counter="missing",
        )
        return 0, 1
    if not _capacity_source_job_matches(sf, source_job):
        background_jobs.record_result(
            job_id,
            source_job["id"],
            status="stale",
            detail="Scientific preparation result discarded because the source identity changed",
            counter="stale",
        )
        db.commit()
        return 0, 0
    if result.get("location_status"):
        source_location.set_location_status(sf, result["location_status"])
    if result.get("online_only"):
        # Spec 131 review H1: skipped, not failed: the file is stored online
        # only and was not downloaded. Its lifecycle, summary and registered
        # cache are left exactly as they were: the job's "pending" mark goes
        # back to the summary state it replaced (review round 2, L5).
        if "prior_capacity_summary_status" in source_job:
            sf.capacity_summary_status = source_job["prior_capacity_summary_status"]
        background_jobs.record_result(
            job_id,
            sf.id,
            status="skipped",
            detail=(
                "Stored online only (OneDrive or SharePoint); not downloaded. "
                "Its existing data stays in use."
            ),
            counter="online_only",
        )
        db.commit()
        return 0, 0
    if parsing.source_uses_retired_biologic_parser(sf):
        parsing.reclassify_retired_biologic_source(sf)
        warning = parsing.RETIRED_BIOLOGIC_MPR_WARNING
        logger.warning(
            "scientific preparation skipped for retired parser %s: %s",
            sf.filename,
            warning,
        )
        background_jobs.record_result(
            job_id,
            sf.id,
            status="failed",
            detail=warning,
            error=warning,
            counter="failed",
        )
        db.commit()
        return 0, 1
    if parsing.source_uses_pre_r8_biologic_parser(sf):
        parsing.reclassify_pre_r8_biologic_source(sf)
        warning = parsing.source_record_metadata_only_message(sf)
        logger.warning(
            "scientific preparation skipped for pre-R8 parser %s: %s",
            sf.filename,
            warning,
        )
        background_jobs.record_result(
            job_id,
            sf.id,
            status="failed",
            detail=warning,
            error=warning,
            counter="failed",
        )
        db.commit()
        return 0, 1
    if parsing.source_uses_legacy_biologic_parser(sf):
        parsing.mark_biologic_mpr_reinspection_required(
            sf,
            detail="a previous BioLogic parser identity cannot publish its cache",
        )
        warning = parsing.source_record_metadata_only_message(sf)
        background_jobs.record_result(
            job_id,
            sf.id,
            status="failed",
            detail=warning,
            error=warning,
            counter="failed",
        )
        db.commit()
        return 0, 1
    pending_biologic_candidate = parsing.source_has_pending_biologic_cycle_verification(sf)
    if result.get("ok"):
        info = result["info"]
        if result.get("built"):
            sf.parser_version = info["parser_version"]
            sf.row_count = info["rows"]
            sf.cycle_count = info["cycles"]
            sf.parse_error = None
            if pending_biologic_candidate:
                parsing.mark_biologic_mpr_canonical(
                    sf,
                    cycle_identity_source=info.get("cycle_identity_source"),
                )
        if result.get("built") or not source_job["summary_was_ready"]:
            apply_capacity_summary(sf, info)
        background_jobs.record_result(
            job_id,
            sf.id,
            status="ready",
            detail=(
                "Raw cache access layout ready"
                if result.get("layout_only")
                else "Scientific cache and capacity totals ready"
            ),
            counter="ready",
        )
        db.commit()
        return 1, 0

    error = str(result.get("error") or "Scientific cache preparation failed")
    if result.get("layout_only"):
        # A layout-only conversion is allowed to operate on an offline raw
        # cache.  Its failure must not rewrite SourceFile lifecycle/scientific
        # state or turn a readable legacy cache into a parse error.
        logger.error("raw cache layout preparation failed for %s: %s", sf.filename, error)
        background_jobs.record_result(
            job_id,
            sf.id,
            status="failed",
            detail="Raw cache layout preparation failed; the existing raw cache was retained",
            error=error,
            counter="failed",
        )
        db.commit()
        return 0, 1
    if result.get("location_status") == "offline":
        background_jobs.record_result(
            job_id,
            sf.id,
            status="missing",
            detail="The original source file is unavailable; no cache was published",
            counter="missing",
        )
        db.commit()
        return 0, 1
    if pending_biologic_candidate:
        parsing.mark_biologic_mpr_cycle_verification_failed(sf, detail=error)
    else:
        if not source_job["summary_was_ready"]:
            sf.capacity_summary_status = "error"
        sf.parse_error = error
    logger.error("capacity summary backfill failed for %s: %s", sf.filename, error)
    background_jobs.record_result(
        job_id,
        sf.id,
        status="failed",
        error=error,
        counter="failed",
    )
    db.commit()
    return 0, 1


def _prepare_capacity_source_serial(
    db: Session,
    source_id: int,
    job_id: int,
    prepare_all_missing: bool,
    *,
    low_priority: bool,
) -> tuple[int, int]:
    from .process_priority import background_thread_priority

    global _capacity_backfill_foreground_active

    source_job = _load_capacity_source_job(
        db,
        source_id,
        job_id,
        prepare_all_missing,
    )
    if source_job is None:
        return 0, 1
    cache.wait_for_pending(source_job["hash"])
    if not low_priority:
        with _capacity_backfill_lock:
            _capacity_backfill_foreground_active = True
    try:
        with (
            cache.protect_hash_from_cleanup(source_job["hash"]),
            background_thread_priority(low_priority),
        ):
            result = _prepare_capacity_source_worker(source_job)
    finally:
        if not low_priority:
            with _capacity_backfill_lock:
                _capacity_backfill_foreground_active = False
    return _apply_capacity_source_result(db, job_id, source_job, result)


class _ForegroundPreparationPoolUnavailable(RuntimeError):
    pass


def _run_adaptive_capacity_preparation(
    db: Session,
    source_ids: list[int],
    job_id: int,
    prepare_all_missing: bool,
) -> tuple[int, int]:
    """Run foreground workers until requested to drain into serial background work."""
    global _capacity_backfill_foreground_active

    remaining = deque(source_ids)
    ready = 0
    failed = 0
    worker_count = scientific_preparation_worker_count(len(source_ids))

    if worker_count > 1 and not _capacity_backfill_background_requested.is_set():
        futures: dict[Any, tuple[dict[str, Any], Any]] = {}
        retry_ids: list[int] = []
        executor: ProcessPoolExecutor | None = None
        try:
            try:
                # Normal priority by design, but never outliving a killed backend (review 1, F1).
                from .process_priority import install_parent_death_watchdog

                executor = ProcessPoolExecutor(max_workers=worker_count, initializer=install_parent_death_watchdog)
            except Exception as exc:
                raise _ForegroundPreparationPoolUnavailable from exc
            with _capacity_backfill_lock:
                _capacity_backfill_foreground_active = True
            background_jobs.update_job(
                job_id,
                resource_mode="foreground",
                workers=worker_count,
                transition_pending=False,
                description=f"Preparing scientific data with up to {worker_count} foreground workers",
            )
            while remaining or futures:
                while (
                    remaining
                    and len(futures) < worker_count
                    and not _capacity_backfill_background_requested.is_set()
                ):
                    source_id = remaining.popleft()
                    source_job = _load_capacity_source_job(
                        db,
                        source_id,
                        job_id,
                        prepare_all_missing,
                    )
                    if source_job is None:
                        failed += 1
                        continue
                    cache.wait_for_pending(source_job["hash"])
                    protection = cache.protect_hash_from_cleanup(source_job["hash"])
                    protection.__enter__()
                    try:
                        future = executor.submit(_prepare_capacity_source_worker, source_job)
                    except Exception as exc:
                        protection.__exit__(None, None, None)
                        remaining.appendleft(source_id)
                        raise _ForegroundPreparationPoolUnavailable from exc
                    futures[future] = (source_job, protection)

                if not futures:
                    break
                done, _ = wait(tuple(futures), return_when=FIRST_COMPLETED)
                for future in done:
                    source_job, protection = futures.pop(future)
                    try:
                        try:
                            result = future.result()
                        except Exception as exc:
                            remaining.appendleft(source_job["id"])
                            raise _ForegroundPreparationPoolUnavailable from exc
                    finally:
                        protection.__exit__(None, None, None)
                    ready_delta, failed_delta = _apply_capacity_source_result(
                        db,
                        job_id,
                        source_job,
                        result,
                    )
                    ready += ready_delta
                    failed += failed_delta
        except _ForegroundPreparationPoolUnavailable:
            logger.exception(
                "foreground scientific preparation pool failed; continuing serially"
            )
            retry_ids.extend(source_job["id"] for source_job, _ in futures.values())
            retry_ids.extend(remaining)
            remaining = deque(dict.fromkeys(retry_ids))
        finally:
            if executor is not None:
                for future in futures:
                    future.cancel()
                executor.shutdown(wait=True, cancel_futures=True)
            for _, protection in futures.values():
                protection.__exit__(None, None, None)
            with _capacity_backfill_lock:
                _capacity_backfill_foreground_active = False

    if remaining:
        background_mode = _capacity_backfill_background_requested.is_set()
        background_jobs.update_job(
            job_id,
            resource_mode="background" if background_mode else "foreground",
            workers=1,
            transition_pending=False,
            description=(
                "Continuing scientific preparation serially in the background"
                if background_mode
                else "Preparing scientific data one file at a time"
            ),
        )
        while remaining:
            source_id = remaining.popleft()
            ready_delta, failed_delta = _prepare_capacity_source_serial(
                db,
                source_id,
                job_id,
                prepare_all_missing,
                low_priority=background_mode,
            )
            ready += ready_delta
            failed += failed_delta
            background_mode = (
                background_mode or _capacity_backfill_background_requested.is_set()
            )
            if background_mode:
                background_jobs.update_job(
                    job_id,
                    resource_mode="background",
                    workers=1,
                    transition_pending=False,
                )
    return ready, failed


def _run_capacity_summary_backfill(
    source_ids: list[int],
    job_id: int,
    prepare_all_missing: bool,
    adaptive_foreground: bool = False,
) -> None:
    global _capacity_backfill_adaptive
    global _capacity_backfill_job_id
    global _capacity_backfill_foreground_active
    global _capacity_backfill_running

    db = SessionLocal()
    ready = 0
    failed = 0
    try:
        if adaptive_foreground:
            ready, failed = _run_adaptive_capacity_preparation(
                db,
                source_ids,
                job_id,
                prepare_all_missing,
            )
        else:
            for source_id in source_ids:
                ready_delta, failed_delta = _prepare_capacity_source_serial(
                    db,
                    source_id,
                    job_id,
                    prepare_all_missing,
                    low_priority=True,
                )
                ready += ready_delta
                failed += failed_delta
        background_jobs.update_job(
            job_id,
            status="completed",
            workers=0,
            transition_pending=False,
            description=(
                f"Prepared {ready} source files; {failed} could not be prepared"
                if prepare_all_missing
                else f"Calculated {ready} capacity summaries; {failed} failed"
            ),
        )
        preparation_state = scientific_preparation.get_state(db)
        if scientific_preparation.is_pending(preparation_state):
            scientific_preparation.set_state(
                db,
                "complete",
                jobId=job_id,
                total=len(source_ids),
                completed=ready + failed,
                failed=failed,
            )
            db.commit()
    except Exception as exc:
        background_jobs.update_job(
            job_id,
            status="failed",
            workers=0,
            transition_pending=False,
            error=str(exc),
        )
        preparation_state = scientific_preparation.get_state(db)
        if scientific_preparation.is_pending(preparation_state):
            scientific_preparation.set_state(
                db,
                "failed",
                jobId=job_id,
                total=len(source_ids),
                completed=ready + failed,
                failed=failed,
                error=str(exc),
            )
            db.commit()
        logger.exception("capacity summary backfill failed")
    finally:
        db.close()
        with _capacity_backfill_lock:
            for key in [key for key in _capacity_prior_summary_status if key[0] == job_id]:
                del _capacity_prior_summary_status[key]
            _capacity_backfill_running = False
            _capacity_backfill_job_id = None
            _capacity_backfill_adaptive = False
            _capacity_backfill_foreground_active = False
            _capacity_backfill_background_requested.clear()


def get_job(job_id: int) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def list_jobs() -> list[dict]:
    with _lock:
        return [dict(j) for j in _jobs.values()]


def start_scan(root: str, parse_now: bool = False) -> dict:
    """Kick off a background scan of `root`. Returns the job record."""
    global _next_id
    with _lock:
        job_id = _next_id
        _next_id += 1
        job = {
            "id": job_id,
            "kind": "scan",
            "root": root,
            "status": "running",
            "found": 0,
            "done": 0,
            "new": 0,
            "relinked": 0,
            "changed": 0,
            "errors": [],
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        _jobs[job_id] = job
    threading.Thread(target=_run_scan, args=(job_id, root, parse_now), daemon=True).start()
    return dict(job)


def _update(job_id: int, **kw) -> None:
    with _lock:
        _jobs[job_id].update(kw)


def _bump(job_id: int, key: str, n: int = 1) -> None:
    with _lock:
        _jobs[job_id][key] += n


def _run_scan(job_id: int, root: str, parse_now: bool) -> None:
    from .process_priority import apply_background_thread_priority

    apply_background_thread_priority()
    try:
        paths = sorted(
            p for p in Path(root).rglob("*")
            if parsing.source_filename_allowed(p.name) and p.is_file() and parsing.discoverable_source_path(p)
        )
        _update(job_id, found=len(paths))
        db = SessionLocal()
        try:
            for p in paths:
                try:
                    ingest_path(db, p, parse_now=parse_now, job_id=job_id)
                except Exception as exc:
                    logger.error("scan error for %s\n%s", p, traceback.format_exc())
                    with _lock:
                        _jobs[job_id]["errors"].append(f"{p}: {exc}")
                _bump(job_id, "done")
            _update(job_id, status="completed")
        finally:
            db.close()
    except Exception as exc:
        _update(job_id, status="failed")
        with _lock:
            _jobs[job_id]["errors"].append(str(exc))


def ingest_path(db: Session, path: Path, parse_now: bool = False, job_id: int | None = None, *, read_mode: str = "safe") -> SourceFile:
    """Hash + header-parse one supported source and upsert its SourceFile row."""
    if not parsing.source_filename_allowed(path.name):
        raise ValueError(
            f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {path.name}"
        )
    fingerprint = parsing.capture_source_fingerprint(path)
    file_hash = fingerprint.hash
    existing = db.query(SourceFile).filter(SourceFile.hash == file_hash).first()
    if existing:
        parsing.assert_source_fingerprint(path, fingerprint, verify_hash=False)
        if existing.parse_status == "metadata_only" and maccor_metadata.stored_fields(existing) is not None:
            _read_maccor_upgrade_header(path, fingerprint)
        target_ext = parsing.source_suffix(path).lstrip(".")
        header = existing.header_meta
        target_family = parsing.source_parser_family(path, header_meta=header)
        registered_family = parsing.source_parser_family(existing.path or existing.ext or "", header_meta=header)
        persisted_family = parsing.source_parser_family(existing.ext or existing.path or "", header_meta=header)
        if (
            target_family is None
            or registered_family is None
            or persisted_family is None
            or registered_family != persisted_family
            or target_family != registered_family
        ):
            raise ValueError(
                "A known source cannot be relinked across parser families: "
                f"{existing.filename} -> {path.name}"
            )
        # same content seen again: relink path if it moved, mark online
        if (
            existing.path != str(path)
            or existing.location_status != "online"
            or existing.ext != target_ext
        ):
            existing.path = str(path)
            existing.filename = path.name
            existing.ext = target_ext
            existing.location_status = "online"
            existing.observed_size = fingerprint.size
            existing.observed_mtime_ns = fingerprint.mtime_ns
            db.commit()
            if job_id is not None:
                _bump(job_id, "relinked")
        if (
            target_ext == "mpr"
            and (
                parsing.source_uses_legacy_biologic_parser(existing)
                or (
                    existing.parse_status == "metadata_only"
                    and existing.parser_version
                    and existing.parser_version != parsing.current_parser_identity_for_source(existing)
                    and not parsing.source_uses_retired_biologic_parser(existing)
                    and not parsing.source_uses_pre_r8_biologic_parser(existing)
                    and (existing.header_meta or {}).get("settings", {}).get("technique") == "GCPL"
                )
                or (
                    existing.parser_version is None
                    and parsing.source_requires_biologic_mpr_reinspection(existing)
                )
            )
        ):
            return update_source_from_path(db, existing)
        return existing

    # Mark an already-registered path as changed before validating the new
    # header. Invalid replacement bytes must not leave the old identity falsely
    # online, but the old SourceFile row and its cache remain recoverable.
    at_path = db.query(SourceFile).filter(SourceFile.path == str(path)).first()
    if at_path is not None:
        at_path.location_status = "changed"
        if job_id is not None:
            _bump(job_id, "changed")
        db.commit()

    meta = parsing.metadata_for_read_mode(path, parsing.read_header_metadata(path), read_mode)
    parsing.ensure_supported_source_metadata(path, meta)
    parsing.assert_source_fingerprint(path, fingerprint, verify_hash=False)
    metadata_only = parsing.source_metadata_only(meta)

    # New content is now safe to adopt; the prior same-path identity is kept
    # in place (and already marked changed) so its caches remain untouched.
    sf = SourceFile(
        hash=file_hash,
        path=str(path),
        filename=path.name,
        size=fingerprint.size,
        ext=parsing.source_suffix(path).lstrip("."),
        observed_size=fingerprint.size,
        observed_mtime_ns=fingerprint.mtime_ns,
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
        parser_version=(
            parsing.current_parser_identity_for_extension(parsing.source_suffix(path), header_meta=meta)
            if metadata_only
            else None
        ),
        parse_status="metadata_only" if metadata_only else "unparsed",
        parse_error=(parsing.source_metadata_only_message(meta) if metadata_only else None),
        capacity_summary_status="unavailable" if metadata_only else "pending",
    )
    db.add(sf)
    db.commit()
    if job_id is not None:
        _bump(job_id, "new")
    if parse_now and not metadata_only:
        parse_file(db, sf)
    return sf


def parse_file(db: Session, sf: SourceFile) -> SourceFile:
    """Full parse → build Parquet caches at current versions."""
    pending_biologic_candidate = parsing.source_has_pending_biologic_cycle_verification(sf)
    refresh_maccor_header = _needs_maccor_header_refresh(sf)
    if parsing.source_record_metadata_only(sf) and not pending_biologic_candidate and not refresh_maccor_header:
        if parsing.source_uses_retired_biologic_parser(sf):
            parsing.reclassify_retired_biologic_source(sf)
        elif parsing.source_uses_pre_r8_biologic_parser(sf):
            parsing.reclassify_pre_r8_biologic_source(sf)
        metadata_only_message = parsing.source_record_metadata_only_message(sf)
        if (
            not parsing.source_uses_retired_biologic_parser(sf)
            and not parsing.source_requires_biologic_mpr_reinspection(sf)
        ):
            sf.parser_version = parsing.current_parser_identity_for_source(sf)
        sf.parse_status = "metadata_only"
        sf.parse_error = metadata_only_message
        sf.capacity_summary_status = "unavailable"
        db.commit()
        return sf
    sf.parse_status = "parsing"
    sf.capacity_summary_status = "pending"
    db.commit()
    try:
        expected = (
            parsing.SourceFingerprint(
                sf.hash,
                int(sf.observed_size if sf.observed_size is not None else sf.size),
                int(sf.observed_mtime_ns),
            )
            if sf.observed_mtime_ns is not None
            else None
        )
        info = cache.build(sf.hash, sf.path, expected_fingerprint=expected, **({"read_mode": parsing.source_read_mode(sf)} if parsing.source_read_mode(sf) != "safe" else {}))
        if refresh_maccor_header:
            info["maccor_upgrade_header"] = _read_maccor_upgrade_header(Path(sf.path), expected)
        sf.parse_status = "parsed"
        sf.parse_error = None
        sf.parser_version = info["parser_version"]
        sf.row_count = info["rows"]
        sf.cycle_count = info["cycles"]
        apply_capacity_summary(sf, info)
        if pending_biologic_candidate:
            parsing.mark_biologic_mpr_canonical(
                sf,
                cycle_identity_source=info.get("cycle_identity_source"),
            )
    except Exception as exc:
        if pending_biologic_candidate:
            parsing.mark_biologic_mpr_cycle_verification_failed(
                sf,
                detail=str(exc),
            )
        else:
            sf.parse_status = "error"
            sf.parse_error = str(exc)
            sf.capacity_summary_status = "error"
        logger.error("parse failed for %s\n%s", sf.path, traceback.format_exc())
    db.commit()
    return sf


def _remove_replaced_cache(db: Session, previous_hash: str, current_hash: str) -> int:
    """Discard an old scientific cache only when no source still references it."""
    from .analysis_refresh import retained_hashes

    if previous_hash == current_hash or previous_hash in retained_hashes(db):
        return 0
    referenced = db.query(SourceFile.id).filter(SourceFile.hash == previous_hash).first()
    if referenced is not None:
        return 0
    try:
        return cache.remove_hash_cache(previous_hash)
    except (OSError, ValueError):
        logger.warning("could not remove replaced cache %s", previous_hash, exc_info=True)
        return 0


@dataclass(frozen=True)
class CheckCopy:
    """A local copy the source check hashed a network source into (Spec 132.2 U1)."""

    fingerprint: parsing.SourceFingerprint
    path: Path
    copied_at_ns: int
    # Spec 132.3 P2: the caller stat'ed the source just before the update and
    # found this fingerprint's size and date, so the reuse test need not ask
    # the share again. The build's final guard still checks the original.
    source_confirmed: bool = False


def _check_copy_reusable(source: Path, check_copy: CheckCopy) -> bool:
    """Whether the update may parse the check's copy instead of reading again.

    The rule of Spec 128.2 P4 for inspection copies: the source was settled
    (its date at least ``cache.COPY_SETTLED_NS`` older than the copy), the
    copy has its size, and the source still has the size and date the copy
    was hashed with. The build hashes the copy again, locally.
    """
    fingerprint = check_copy.fingerprint
    if check_copy.copied_at_ns - fingerprint.mtime_ns < cache.COPY_SETTLED_NS:
        return False
    try:
        if check_copy.path.stat().st_size != fingerprint.size:
            return False
        if check_copy.source_confirmed:
            return True
        current = source.stat()
    except OSError:
        return False
    return (current.st_size, current.st_mtime_ns) == (fingerprint.size, fingerprint.mtime_ns)


def _claim_check_copy(copy: Path) -> Path | None:
    """Move a reused check copy where the staging sweep cannot remove it.

    Spec 132.2 review L4a: the sweep removes staging folders untouched for an
    hour, so a copy held that long could vanish between the reuse decision and
    the header read, failing the update. As the build does with a
    registration copy, the folder is touched and the file moved into a fresh
    folder; when either fails (the sweep got there first) the update makes a
    fresh copy instead. Returns the copy's new path, or None.
    """
    folder = cache.registration_copy_owner(copy)
    if folder is None:
        return None
    try:
        os.utime(folder)
        claimed = cache.move_into_new_staging_dir(copy)
    except OSError:
        return None
    shutil.rmtree(folder, ignore_errors=True)
    return claimed


def _copy_network_source(source: Path) -> tuple[parsing.SourceFingerprint, Path] | None:
    """Hash a network source into a local copy; None to hash it in place."""
    if not network_paths.is_network_path(source):
        return None
    return cache.hash_into_staging_copy(source)


def update_source_from_path(
    db: Session,
    sf: SourceFile,
    *,
    update_batch_key: str | None = None,
    check_copy: CheckCopy | None = None,
    deferred_warmup: set[int] | None = None,
) -> SourceFile:
    """Replace a SourceFile identity/cache with the current bytes at its path.

    A network source is read once (Spec 132.2 U1): hashed into a local copy
    whose header and records are then read, or ``check_copy``, the copy the
    source check already made, is used when ``_check_copy_reusable`` allows.

    With ``deferred_warmup``, the analyses whose saved plots need preparing are
    added to that set for the caller to queue once (Spec 132.2 U4).
    """
    try:
        return _update_source_from_path(db, sf, update_batch_key, check_copy, deferred_warmup)
    finally:
        source_location.forget_recent_stats(sf.path)  # Spec 132.3 P5
        if check_copy is not None:
            cache.discard_registration_copy(check_copy.path)


def _update_source_from_path(
    db: Session,
    sf: SourceFile,
    update_batch_key: str | None,
    check_copy: CheckCopy | None,
    deferred_warmup: set[int] | None,
) -> SourceFile:
    previous_hash = sf.hash
    previous_cycles = sf.cycle_count
    p = Path(sf.path)
    # Review L6: when the adoption check has just found the source at the
    # copy's size and date, asking the share again whether it exists is a
    # wasted round trip; a file gone since then still fails the guards.
    confirmed = check_copy is not None and check_copy.source_confirmed
    if not confirmed and not p.exists():
        source_location.set_location_status(sf, "offline")
        db.commit()
        return sf

    if not parsing.source_filename_allowed(p.name):
        raise ValueError(
            f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {p.name}"
        )
    copy: Path | None = None
    try:
        claimed = (
            _claim_check_copy(check_copy.path)
            if check_copy is not None and _check_copy_reusable(p, check_copy)
            else None
        )
        if claimed is not None:
            fingerprint, copy = check_copy.fingerprint, claimed
        else:
            staged = _copy_network_source(p)
            if staged is not None:
                fingerprint, copy = staged
            else:
                fingerprint = parsing.capture_source_fingerprint(p)
    except parsing.SourceIdentityError as exc:
        raise ValueError(str(exc)) from exc
    try:
        new_hash = fingerprint.hash
        duplicate = db.query(SourceFile).filter(SourceFile.hash == new_hash, SourceFile.id != sf.id).first()
        if duplicate is not None:
            raise ValueError("Another source file already has this content hash")

        header_path = copy if copy is not None else p
        try:
            header = parsing.read_header_metadata(header_path)
        except BaseException as exc:
            if copy is not None:
                parsing.rename_paths_in_exception(exc, [(copy, p), (copy.parent, p.parent)])
            raise
        meta = parsing.metadata_for_read_mode(p, header, parsing.source_read_mode(sf))
        parsing.ensure_supported_source_metadata(p, meta)
        metadata_only = parsing.source_metadata_only(meta)
        pending_biologic_candidate = parsing.source_metadata_cycling_pending(meta)
        read_mode = {"read_mode": parsing.source_read_mode(sf)} if parsing.source_read_mode(sf) != "safe" else {}
        handed_over: Path | None = None
        try:
            if metadata_only:
                info = None
            elif copy is not None:
                # The build verifies the copy against the fingerprint, parses
                # it, and checks the original before publishing; it removes
                # the copy (Spec 128.1).
                handed_over, copy = copy, None
                info = cache.build(
                    new_hash, p, expected_fingerprint=fingerprint, network_source=True,
                    registration_copy=handed_over, **read_mode,
                )
            else:
                parsing.assert_source_fingerprint(p, fingerprint, verify_hash=False)
                info = cache.build(new_hash, p, expected_fingerprint=fingerprint, **read_mode)
        except Exception as exc:
            # The build removes the copy it was handed; a build that failed
            # before taking it (or a claimed copy's new folder) must not leak.
            if handed_over is not None:
                cache.discard_registration_copy(handed_over)
            # Do not replace a usable SourceFile identity until its replacement
            # cache was built against the same stable fingerprint.
            logger.error("update parse failed for %s\n%s", sf.path, traceback.format_exc())
            raise ValueError(str(exc)) from exc
    finally:
        if copy is not None:
            cache.discard_registration_copy(copy)

    if new_hash != previous_hash:
        from .analysis_refresh import retain_before_replacement
        retain_before_replacement(db, sf)
    sf.hash = new_hash
    sf.filename = p.name
    sf.size = fingerprint.size
    sf.observed_mtime_ns = fingerprint.mtime_ns
    sf.observed_size = fingerprint.size
    sf.last_source_check_at = datetime.now(timezone.utc)
    sf.ext = parsing.source_suffix(p).lstrip(".")
    sf.nda_version = meta.get("nda_version")
    sf.device_info = meta.get("device_info")
    sf.channel = meta.get("channel")
    sf.barcode = meta.get("barcode")
    sf.remarks = meta.get("remarks")
    sf.start_time = meta.get("start_time")
    _refresh_gcpl_dimensions(sf, (meta.get("raw") or {}).get("settings"))
    sf.active_mass_mg = meta.get("active_mass_mg")
    sf.nominal_capacity_mah = meta.get("nominal_capacity_mah")
    sf.header_meta = meta.get("raw") or None
    sf.location_status = "online"
    sf.parse_status = "metadata_only" if metadata_only else "parsed"
    sf.parse_error = (
        parsing.source_metadata_only_message(meta) if metadata_only else None
    )
    sf.parser_version = (
        parsing.current_parser_identity_for_source(sf) if metadata_only else info["parser_version"]
    )
    sf.row_count = None if metadata_only else info["rows"]
    sf.cycle_count = None if metadata_only else info["cycles"]
    if metadata_only:
        sf.capacity_summary_status = "unavailable"
        sf.total_charge_capacity_mah = None
        sf.total_discharge_capacity_mah = None
        sf.max_discharge_capacity_mah = None
    else:
        apply_capacity_summary(sf, info)
        if pending_biologic_candidate:
            parsing.mark_biologic_mpr_canonical(
                sf,
                cycle_identity_source=info.get("cycle_identity_source"),
            )
    db.commit()
    if sf.hash != previous_hash:
        from . import cache_maintenance

        cell_id = sf.test_link.test.cell_id if sf.test_link and sf.test_link.test else None
        if cell_id is not None:
            result = cache_maintenance.invalidate_cell_dependents(
                db,
                cell_id,
                source_id=sf.id,
                queue_warmup=sf.parse_status == "parsed",
                update_batch_key=update_batch_key,
                added_cycles=(max(0, sf.cycle_count - previous_cycles)
                              if sf.cycle_count is not None and previous_cycles is not None else None),
                defer_warmup=deferred_warmup is not None,
            )
            if deferred_warmup is not None and sf.parse_status == "parsed":
                deferred_warmup.update(result["analysis_ids"])
            db.commit()
        _remove_replaced_cache(db, previous_hash, sf.hash)
    return sf


def update_source_from_path_if_stable(
    db: Session,
    sf: SourceFile,
    *,
    expected_size: int,
    expected_mtime_ns: int,
    update_batch_key: str | None = None,
    deferred_warmup: set[int] | None = None,
) -> SourceFile:
    """Adopt a source only if it remains unchanged throughout the full read.

    ``deferred_warmup`` as in ``update_source_from_path`` (Spec 132.2 U4).
    """
    previous_hash = sf.hash
    previous_cycles = sf.cycle_count
    p = Path(sf.path)
    expected = (expected_size, expected_mtime_ns)
    if not parsing.source_filename_allowed(p.name):
        raise ValueError(
            f"{parsing.SUPPORTED_SOURCE_DESCRIPTION}; unsupported file: {p.name}"
        )
    _require_signature(p, expected)
    new_hash = parsing.compute_hash(p)
    expected_fingerprint = parsing.SourceFingerprint(
        new_hash,
        int(expected_size),
        int(expected_mtime_ns),
    )
    _assert_stable_fingerprint(p, expected_fingerprint)

    duplicate = db.query(SourceFile).filter(
        SourceFile.hash == new_hash,
        SourceFile.id != sf.id,
    ).first()
    if duplicate is not None:
        raise ValueError("Another source file already has this content hash")

    meta = parsing.metadata_for_read_mode(p, parsing.read_header_metadata(p), parsing.source_read_mode(sf))
    parsing.ensure_supported_source_metadata(p, meta)
    metadata_only = parsing.source_metadata_only(meta)
    pending_biologic_candidate = parsing.source_metadata_cycling_pending(meta)
    _assert_stable_fingerprint(p, expected_fingerprint)
    try:
        info = (
            None
            if metadata_only
            else cache.build(new_hash, p, expected_fingerprint=expected_fingerprint, **({"read_mode": parsing.source_read_mode(sf)} if parsing.source_read_mode(sf) != "safe" else {}))
        )
    except cache.SourceChangedDuringBuild as exc:
        raise SourceChangedDuringRead(str(exc)) from exc
    _assert_stable_fingerprint(p, expected_fingerprint)

    if new_hash != previous_hash:
        from .analysis_refresh import retain_before_replacement
        retain_before_replacement(db, sf)
    sf.hash = new_hash
    sf.filename = p.name
    sf.size = expected_size
    sf.ext = parsing.source_suffix(p).lstrip(".")
    sf.observed_size = expected_size
    sf.observed_mtime_ns = expected_mtime_ns
    sf.last_source_check_at = datetime.now(timezone.utc)
    sf.nda_version = meta.get("nda_version")
    sf.device_info = meta.get("device_info")
    sf.channel = meta.get("channel")
    sf.barcode = meta.get("barcode")
    sf.remarks = meta.get("remarks")
    sf.start_time = meta.get("start_time")
    _refresh_gcpl_dimensions(sf, (meta.get("raw") or {}).get("settings"))
    sf.active_mass_mg = meta.get("active_mass_mg")
    sf.nominal_capacity_mah = meta.get("nominal_capacity_mah")
    sf.header_meta = meta.get("raw") or None
    sf.location_status = "online"
    sf.parse_status = "metadata_only" if metadata_only else "parsed"
    sf.parse_error = (
        parsing.source_metadata_only_message(meta) if metadata_only else None
    )
    sf.parser_version = (
        parsing.current_parser_identity_for_source(sf) if metadata_only else info["parser_version"]
    )
    sf.row_count = None if metadata_only else info["rows"]
    sf.cycle_count = None if metadata_only else info["cycles"]
    if metadata_only:
        sf.capacity_summary_status = "unavailable"
        sf.total_charge_capacity_mah = None
        sf.total_discharge_capacity_mah = None
        sf.max_discharge_capacity_mah = None
    else:
        apply_capacity_summary(sf, info)
        if pending_biologic_candidate:
            parsing.mark_biologic_mpr_canonical(
                sf,
                cycle_identity_source=info.get("cycle_identity_source"),
            )
    db.commit()
    if sf.hash != previous_hash:
        from . import cache_maintenance

        cell_id = sf.test_link.test.cell_id if sf.test_link and sf.test_link.test else None
        if cell_id is not None:
            result = cache_maintenance.invalidate_cell_dependents(
                db,
                cell_id,
                source_id=sf.id,
                update_batch_key=update_batch_key,
                added_cycles=(max(0, sf.cycle_count - previous_cycles)
                              if sf.cycle_count is not None and previous_cycles is not None else None),
                defer_warmup=deferred_warmup is not None,
            )
            if deferred_warmup is not None:
                deferred_warmup.update(result["analysis_ids"])
            db.commit()
        _remove_replaced_cache(db, previous_hash, sf.hash)
    return sf


def check_location(db: Session, sf: SourceFile) -> SourceFile:
    """On-demand location/change check for one file (cheap: stat, then hash
    only if size or mtime suggests change is possible)."""
    p = Path(sf.path)
    if not p.exists():
        source_location.set_location_status(sf, "offline")
    else:
        try:
            initial = p.stat()
            changed = initial.st_size != sf.size or parsing.compute_hash(p) != sf.hash
            confirmed = None if changed else p.stat()
            if changed:
                sf.location_status = "changed"
            elif (confirmed.st_size, confirmed.st_mtime_ns) != (initial.st_size, initial.st_mtime_ns):
                # Spec 132.2 review M1: the file moved during the read; its new
                # stat must not be recorded for content that was not hashed.
                source_location.set_location_status(sf, "changing")
            else:
                # Review round 2 (M1): the hash matched, so this stat is the
                # registered content's.
                sf.location_status = "online"
                sf.observed_size = confirmed.st_size
                sf.observed_mtime_ns = confirmed.st_mtime_ns
        except OSError:
            source_location.set_location_status(sf, "offline")
    db.commit()
    return sf
