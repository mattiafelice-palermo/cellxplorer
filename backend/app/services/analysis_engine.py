"""Cycling-comparison analysis engine (spec type "cycling").

An analysis is a persistent recipe: explicit references to cells and
replicate groups, per-analysis exclusions, computation choices and pinned
provenance. Compute renders everything from the versioned per-cycle caches
— per-cell series for ALL quantities plus replicate aggregation and a
metrics table, calculated at render time and never stored.

Analysis types beyond "cycling" (rate capability, chargeability, …) plug in
later with their own computation; selection/exclusion/provenance stay shared.

THE INVARIANT: an analysis never changes unless the user changes it.
Rendering uses the parser/calc versions pinned in provenance; anything
newer is a badge, never a silent recompute.
"""
from __future__ import annotations

import json
import warnings
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from time import perf_counter
from typing import Any, Callable

import numpy as np
import pandas as pd
from sqlalchemy import func, inspect as sa_inspect, select
from sqlalchemy.orm import Session, defer, joinedload, object_session, selectinload

from ..config import CALC_VERSION
from ..models import Cell, CellMetadata, ReplicateGroup, SourceFile, Test, TestFile
from . import (
    cache,
    calc,
    analysis_cycle_pairing,
    cycle_throughput,
    cycle_energy,
    canonical_cycling,
    charge_balance,
    time_capacity_shades,
    parsing,
    protocol,
    source_location,
    stitch,
    time_capacity_derived,
    time_capacity_path,
)

SPEC_VERSION = 9
ProgressCallback = Callable[[int, int, str, str], None]

# quantities served to the client: every cached per-cycle column plus
# derived ones computed here at render time
DERIVED_QUANTITIES = {
    "voltaic_efficiency": ("voltaic_efficiency_pct", "Voltaic efficiency (%)"),
    "polarization": ("polarization_v", "Polarization ΔV (V)"),
    "polarization_pct": ("polarization_pct", "Polarization ΔV/V (%)"),
    "capacity_retention": ("capacity_retention_pct", "Capacity retention / SoH (%)"),
    "discharge_capacity_loss": ("discharge_capacity_loss_mah", "Discharge capacity loss (mAh/cycle)"),
    "charge_capacity_loss": ("charge_capacity_loss_mah", "Charge capacity loss (mAh/cycle)"),
}

SPECIFIC_QUANTITIES = {
    "discharge_capacity_specific": ("discharge_capacity_mah_g", "Discharge capacity (mAh/g)"),
    "charge_capacity_specific": ("charge_capacity_mah_g", "Charge capacity (mAh/g)"),
    "discharge_energy_specific": ("discharge_energy_mwh_g", "Discharge energy (mWh/g)"),
    "charge_energy_specific": ("charge_energy_mwh_g", "Charge energy (mWh/g)"),
    "discharge_capacity_loss_specific": (
        "discharge_capacity_loss_mah_g_cycle",
        "Discharge capacity loss (mAh/g/cycle)",
    ),
    "charge_capacity_loss_specific": (
        "charge_capacity_loss_mah_g_cycle",
        "Charge capacity loss (mAh/g/cycle)",
    ),
    "cv_charge_capacity_specific": ("cv_charge_capacity_mah_g", "CV charge capacity (mAh/g)"),
}

ALL_QUANTITIES: dict[str, tuple[str, str]] = {
    **calc.QUANTITIES,
    **DERIVED_QUANTITIES,
    **SPECIFIC_QUANTITIES,
    **cycle_throughput.QUANTITIES,
    **cycle_throughput.SPECIFIC,
}
SELECTABLE_QUANTITIES: dict[str, tuple[str, str]] = {
    **calc.QUANTITIES,
    **DERIVED_QUANTITIES,
    **cycle_throughput.QUANTITIES,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dcir_profile_started(
    profiling: dict[str, Any] | None,
):
    """Start an opt-in direct compute_dcir boundary without normal-path timing."""
    return perf_counter() if profiling is not None else None


def _dcir_profile_finished(
    profiling: dict[str, Any] | None,
    name: str,
    started: float | None,
) -> None:
    if profiling is None or started is None:
        return
    elapsed_ms = (perf_counter() - started) * 1000.0
    stages = profiling.setdefault("direct_stages_ms", {})
    stages[name] = stages.get(name, 0.0) + elapsed_ms
    calls = profiling.setdefault("direct_stage_calls", {})
    calls[name] = calls.get(name, 0) + 1


def _cycles_profile_started(
    profiling: dict[str, Any] | None,
):
    """Start an opt-in direct compute_cycles boundary without normal timing."""
    return perf_counter() if profiling is not None else None


def _cycles_profile_finished(
    profiling: dict[str, Any] | None,
    name: str,
    started: float | None,
) -> None:
    if profiling is None or started is None:
        return
    elapsed_ms = (perf_counter() - started) * 1000.0
    stages = profiling.setdefault("direct_stages_ms", {})
    stages[name] = stages.get(name, 0.0) + elapsed_ms
    calls = profiling.setdefault("direct_stage_calls", {})
    calls[name] = calls.get(name, 0) + 1


def default_spec(title: str) -> dict:
    now = now_iso()
    return {
        "spec_version": SPEC_VERSION,
        "type": "cycling",
        "title": title,
        "created_at": now,
        "modified_at": now,
        "selection": {"entries": [], "exclusions": [], "hidden_replicate_group_ids": []},
        "protocol_segments": [],
        "dcir_segments": [],
        "computation": {
            "cycle_range": {"start": 1, "end": None},
            "exclude_check_cycles_every_n": 0,
            # SoH reference: max discharge capacity within the first n cycles
            # (mode "cycle" pins an explicit reference cycle instead)
            "retention_reference": {"mode": "max_first_n", "n": 5, "cycle": None},
            # cycles treated as formation and excluded from steady-state means
            "formation_cycles": 3,
            "polarization": {
                "method": "mean",
                "direction": "charge_minus_discharge",
            },
            "protocol_filter": {"excluded_segment_ids": [], "only_segment_ids": []},
            "steps": {"series": [], "mode": "union"},
            "dcir": {"series": []},
            "chargeability": {
                "initial_soc_max_pct": 20.0,
                "final_soc_min_pct": 80.0,
                "min_current_ceiling_c": 7.0,
                "soc_tolerance_pct": 2.0,
            },
            "rate_capability": {
                "min_points": 3,
                "cutoff_tolerance_v": 0.03,
                "rate_tolerance_fraction": 0.03,
                "families": {
                    "charge": {
                        "enabled": True,
                        "charge_structure": "auto",
                        "fixed_rate_c": None,
                        "selected_rates_c": [],
                        "monotonic": "prefer",
                        "scaffold": "prefer",
                    },
                    "discharge": {
                        "enabled": True,
                        "charge_structure": "auto",
                        "fixed_rate_c": None,
                        "selected_rates_c": [],
                        "monotonic": "prefer",
                        "scaffold": "prefer",
                    },
                },
            },
        },
        "aggregation": {"mode": "replicate_mean", "dispersion": "std", "min_n_for_band": 2},
        "presentation": {
            "quantity": "discharge_capacity",
            "ce_overlay": True,
            "show_individual_cells": True,
            "legend": True,
            "hidden_protocol_segment_ids": [],
            "steps_view": {
                "quantity": "time",
                "direction": "charge",
                "include_rest": False,
                "x_axis": "occurrence",
            },
            "dcir_view": {
                "quantity": "absolute",
                "x_axis": "occurrence",
                "candidate_filter": {
                    "min_rest_s": 600,
                    "max_pulse_s": 120,
                    "min_ratio": 10,
                },
            },
            "chargeability_view": {
                "x_axis": "soc_pct",
                "y_axis": "c_rate",
                "time_unit": "min",
            },
            "rate_capability_view": {
                "x_axis": "c_rate",
                "y_axis": "capacity_mah",
                "show_charge": True,
                "show_discharge": True,
                "x_spacing": "equal",
                "visualization": "line",
            },
        },
        "saved_plots": [],
    }


# ------------------------------------------------------------- resolution


class CellSourceChainInvariantError(ValueError):
    """A Cell cannot participate in scientific work without one Test row."""

    def __init__(self, cell: Cell, test_count: int):
        self.detail = {
            "code": "single_internal_test_required",
            "message": "This Cell must have exactly one internal source-chain row.",
            "cell_id": cell.id,
            "cell_name": cell.name,
            "test_count": test_count,
        }
        super().__init__(self.detail["message"])


@dataclass(frozen=True)
class AnalysisRequestContext:
    """One request-local owner-side resolution shared by keying and compute.

    The context deliberately contains only the ORM objects owned by the
    current request and immutable-shaped tuples/maps around them.  It is never
    retained across requests and is not passed to worker processes.
    """

    units: tuple[dict[str, Any], ...]
    missing_refs: tuple[dict[str, Any], ...]
    cells: tuple[Cell, ...]
    files_by_cell: dict[int, tuple[SourceFile, ...]]
    hashes_by_cell: dict[int, tuple[str, ...]]
    parser_versions_by_cell: dict[int, dict[str, str]]
    scalar_metadata: dict[int, dict[str, str]]
    labels_by_cell: dict[int, str]


def require_single_internal_test(cell: Cell) -> Test:
    """Resolve the compatibility row that owns the Cell's ordered sources."""
    tests = sorted(cell.tests, key=lambda item: item.id)
    if len(tests) != 1:
        raise CellSourceChainInvariantError(cell, len(tests))
    return tests[0]


def ordered_cell_source_links(cell: Cell) -> list[TestFile]:
    """Return the one Cell source chain in canonical position order."""
    test = require_single_internal_test(cell)
    return sorted(test.file_links, key=lambda item: (item.position, item.id))


def preload_cell_sources(db: Session, cells: list[Cell]) -> None:
    """Load tests, file links and source files for many cells in one round trip.

    ``cell_ordered_hashes`` walks ``cell.tests -> test.file_links -> link.file``.
    Through lazy loading that is roughly seven queries per cell, so building a
    cache key for 25 cells issued 175 queries before a single cached byte was
    read, and refreshing availability badges issued 100 more. Warming the
    session's identity map first makes those walks free.

    This is purely a loading strategy: the walks still sort in Python exactly as
    before, so the resulting hash order — and therefore every cache key — is
    unchanged.

    ``header_meta`` is deferred. It holds the raw instrument header (~3 MB across
    this database) and is only read when reconstructing protocols during an
    actual compute, never on the cache-hit path; leaving it in meant decoding
    all of it as JSON on every request that touched a source file.
    """
    ids = {cell.id for cell in cells if cell.id is not None}
    if not ids:
        return
    db.execute(
        select(Cell)
        .where(Cell.id.in_(ids))
        .options(
            selectinload(Cell.tests)
            .selectinload(Test.file_links)
            .joinedload(TestFile.file)
            .defer(SourceFile.header_meta)
        )
    ).unique().all()


def current_cell_hashes(db: Session) -> dict[int, list[str]]:
    """Ordered source-file hashes for every cell, in one query.

    Same ordering as :func:`cell_ordered_hashes` (tests by id, files by
    position) so the lists can be compared directly against the ``file_hashes``
    an analysis recorded in its provenance. Built in bulk because the callers
    are list endpoints: resolving this per analysis would reintroduce the
    per-cell query walk that ``preload_cell_sources`` exists to avoid.
    """
    invalid = db.execute(
        select(Cell.id, func.count(Test.id))
        .outerjoin(Test, Test.cell_id == Cell.id)
        .group_by(Cell.id)
        .having(func.count(Test.id) != 1)
    ).all()
    if invalid:
        cells = {
            cell.id: cell
            for cell in db.query(Cell).filter(Cell.id.in_([row[0] for row in invalid])).all()
        }
        cell_id, count = invalid[0]
        cell = cells.get(cell_id) or Cell(id=cell_id, name="Unknown")
        raise CellSourceChainInvariantError(cell, int(count))

    rows = db.execute(
        select(Test.cell_id, SourceFile.hash)
        .select_from(Test)
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
        .order_by(Test.cell_id, TestFile.position, TestFile.id)
    ).all()
    hashes: dict[int, list[str]] = {}
    for cell_id, file_hash in rows:
        hashes.setdefault(cell_id, []).append(file_hash)
    return hashes


def sources_changed_since_compute(
    provenance: dict | None, current: dict[int, list[str]]
) -> bool:
    """Whether an analysis's sources differ from what it was computed against.

    Derived rather than stored: it clears itself when the analysis is
    recomputed, so there is no "seen" state to maintain and no way for the
    flag to drift from reality.
    """
    for source in (provenance or {}).get("sources") or []:
        cell_id = source.get("cell_id")
        if cell_id is None:
            continue
        if list(source.get("file_hashes") or []) != current.get(cell_id, []):
            return True
    return False


def cell_ordered_hashes(db: Session, cell: Cell) -> tuple[list[str], list[SourceFile]]:
    """All source files of a Cell's one ordered source chain."""
    hashes: list[str] = []
    files: list[SourceFile] = []
    for link in ordered_cell_source_links(cell):
        hashes.append(link.file.hash)
        files.append(link.file)
    return hashes, files


class CanonicalCyclingUnavailable(ValueError):
    """The selected sources cannot produce scientific cycling rows."""

    def __init__(self, detail: dict[str, object]):
        self.detail = detail
        super().__init__(str(detail.get("message") or "Canonical cycling data is unavailable."))


def canonical_cycling_capability(
    db: Session,
    spec: dict,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> dict[str, object] | None:
    """Return a stable capability response when selection contains metadata-only sources."""

    if request_context is None:
        units, _missing = resolve_selection(db, spec)
        cells = list({unit["cell"].id: unit["cell"] for unit in units}.values())
        # Saved-artifact and warmup callers use this same capability boundary as
        # compute endpoints. Warm the relational source chain once so the guard
        # does not turn a multi-cell analysis into a per-cell relationship walk.
        preload_cell_sources(db, cells)
    else:
        units = list(request_context.units)
        cells = list(request_context.cells)
    sources: list[dict[str, object]] = []
    seen: set[int] = set()
    for unit in units:
        files = (
            list(request_context.files_by_cell[unit["cell"].id])
            if request_context is not None
            else cell_ordered_hashes(db, unit["cell"])[1]
        )
        for source in files:
            if source.id in seen or not parsing.source_record_metadata_only(
                source,
                include_header=False,
            ):
                continue
            seen.add(source.id)
            # Capability guards run on cache-hit, artifact, and warmup paths.
            # Use only persisted scalar state here; header_meta is intentionally
            # deferred and belongs to an actual protocol reconstruction.
            capability = parsing.source_record_capability(source, include_header=False)
            sources.append(
                {
                    "source_file_id": source.id,
                    "filename": source.filename,
                    "cell_id": unit["cell"].id,
                    "cell_name": unit["cell"].name,
                    "warning": capability["warning"],
                }
            )
    if not sources:
        return None
    return {
        "code": "canonical_cycling_unavailable",
        "status": "metadata_only",
        "metadata_only": True,
        "canonical_cycling": False,
        "message": (
            "This analysis includes metadata-only sources. Canonical cycling rows are not "
            "available for these sources, so cache-backed analysis and recompute are disabled."
        ),
        "sources": sources,
    }


def ensure_canonical_cycling_available(
    db: Session,
    spec: dict,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> None:
    detail = canonical_cycling_capability(
        db,
        spec,
        request_context=request_context,
    )
    if detail is not None:
        raise CanonicalCyclingUnavailable(detail)


# --------------------------------------------------- per-source parser identity


def current_parser_identity(source_file: SourceFile) -> str:
    """Cheap current expected parser identity for one registered source.

    Resolved from the source's stored extension and CP electrode evidence — no file I/O, no
    parser import (see `parsing.current_parser_identity_for_extension`).
    Falls back to the legacy transitional bundle only for an extension the
    format registry does not recognize, which should not happen for a
    successfully registered source.
    """
    return parsing.current_parser_identity_for_source(source_file) or parsing.PARSER_VERSION


def usable_parser_identity(source_file: SourceFile) -> str:
    """The identity an unpinned render reads a source at (Spec 131 review H1).

    The current identity, except while a source has no cache there yet but its
    registered cache is at a science-equivalent predecessor
    (`parsing.science_equivalent_predecessor_identity`): then the registered
    cache keeps the source in new analyses, recompute and the Cell Database
    preview instead of the source dropping out or being re-read (an online-only
    file would download; an unreachable one cannot be read). The mismatch with
    the current identity still raises the newer-parser notice. Costs no I/O for
    a source already at its current identity; otherwise two cache-file checks
    and one stat, never a read of the source file.

    Review round 2 (L6): only a source that cannot be read now without a
    download keeps the earlier reading; a local, readable one is rendered at
    the current identity, so the render (and Recompute) reads it again as
    before.

    Review round 3 (M1): these are request paths (result-cache keys, previews,
    navigation), so the decision never waits on a share. A source whose stored
    `location_status` is ``offline`` keeps the earlier reading without a stat,
    and a network path is never stat'ed here. Review round 6 (M1): a network
    path keeps the earlier reading whatever its stored status, since only a
    fingerprint check can say the share file is still the registered one; the
    background identity bring-forward or an update from source moves it to
    the current identity. Only a local path pays the one stat. The answer
    changes only when the stored status, the caches or the local file change.

    Review round 5 (H1): the current identity is used only for a source whose
    stored status is ``online`` and, for a local path, whose size and modified
    time still equal its recorded stat of the registered content
    (`source_location.stat_matches_registered`). A ``changed`` or ``changing``
    source, or an online one whose stat moved or was never recorded, keeps the
    earlier reading until a source check or an update from source decides:
    reparsing it on the request path would hash bytes that no longer match and
    turn the source into a parse error.
    """
    current = current_parser_identity(source_file)
    registered = getattr(source_file, "parser_version", None)
    if not registered or registered == current:
        return current
    if registered != parsing.science_equivalent_predecessor_identity(current):
        return current
    if cache.raw_path(source_file.hash, current).is_file():
        return current
    if not cache.raw_path(source_file.hash, registered).is_file():
        return current
    if source_readable_without_download_on_request(source_file):
        return current
    return registered


def inspection_parser_identity(source_file: SourceFile) -> str:
    """The identity a continuation inspection reads a registered chain source at.

    Spec 131 review round 7 (H1). An inspection needs only the source's timing
    and cycle range, which a science-equivalent predecessor cache gives exactly
    (`parsing.science_equivalent_predecessor_identity`). So while there is no
    cache at the current identity, the registered cache there counts as
    present, whatever the file's state (local, online only, on a share,
    changed, missing): no stat, no header read, no cache build, no download.
    Broader than `usable_parser_identity` (which re-reads a local readable
    file for a render) because nothing is drawn from it but timing.
    """
    current = current_parser_identity(source_file)
    registered = getattr(source_file, "parser_version", None)
    if not registered or registered == current:
        return current
    if registered != parsing.science_equivalent_predecessor_identity(current):
        return current
    if cache.raw_path(source_file.hash, current).is_file():
        return current
    if cache.raw_path(source_file.hash, registered).is_file():
        return registered
    return current


# Spec 131 review round 9 (L1): families that read only the prepared caches and
# never reparse a source on a miss.
NON_REPARSING_FAMILIES = frozenset({"steps", "dcir"})


def non_reparsing_parser_identity(source_file: SourceFile, resolved: str) -> str:
    """The identity a family that never reparses reads a source at.

    Review round 9 (L1): ``resolved`` is the render identity
    (`resolve_source_parser_versions`). Where that is the current identity but
    no cache exists there yet, a registered cache at the science-equivalent
    predecessor is read instead (`inspection_parser_identity`): Steps and DCIR
    would otherwise read nothing, since they never rebuild a cache. The
    identity returned is the one read, so it is also the result-cache key's;
    the result refreshes once the current-identity cache exists. Two
    cache-file checks, no source I/O.
    """
    if resolved != current_parser_identity(source_file):
        return resolved
    return inspection_parser_identity(source_file)


def family_parser_versions(family: str | None, files, versions: dict[str, str]) -> dict[str, str]:
    """``versions`` with the non-reparsing rule applied for Steps and DCIR (review round 9, L1)."""
    if family not in NON_REPARSING_FAMILIES:
        return versions
    return {f.hash: non_reparsing_parser_identity(f, versions[f.hash]) for f in files}


def source_readable_without_download_on_request(source_file: SourceFile) -> bool:
    """`source_readable_without_download` without touching a share (review round 3, M1).

    An ``offline`` source is unreadable and a network path always keeps the
    registered reading (review round 6, M1), both without file-system I/O; a
    local path gets the one stat (online-only placeholders are local files).
    """
    from . import network_paths

    status = getattr(source_file, "location_status", None)
    if status != "online":
        # Review round 5 (H1): a `changed` or `changing` source is never
        # re-read on a request path (its bytes no longer match the hash, so a
        # reparse would fail and mark the source as a parse error); it keeps
        # the registered reading until it is updated from source.
        return False
    path = getattr(source_file, "path", None)
    if not path:
        return False
    if network_paths.is_network_path(path):
        # Review round 6 (M1): a network source keeps the registered reading
        # whatever its stored status. The status says nothing about whether
        # the file grew since its last check, and a request path may not stat
        # a share; reparsing it here would hash over SMB on the request
        # thread and turn a grown file into a parse error. The background
        # identity bring-forward (which checks the fingerprint first) or an
        # update from source builds the current-identity cache.
        return False
    source_stat = source_location.stat_or_none(path)
    if source_stat is None:
        return False
    # Review round 5 (H1): an online local file whose size or modified time
    # moved since its last check may have changed; only a source check (which
    # hashes it) decides, so the render keeps the registered reading.
    if not source_location.stat_matches_registered(source_file, source_stat):
        return False
    return _stat_readable_without_download(source_file, source_stat)


def source_readable_without_download(source_file: SourceFile) -> bool:
    """True when the source's file is here and reading it downloads nothing.

    A stat only. An online-only placeholder counts as readable when Download
    without asking is on (Spec 131 E).
    """
    source_stat = source_location.stat_or_none(source_file.path)
    if source_stat is None:
        return False
    return _stat_readable_without_download(source_file, source_stat)


def _stat_readable_without_download(source_file: SourceFile, source_stat) -> bool:
    from . import cloud_files

    if not cloud_files.stat_cloud_only(source_stat):
        return True
    return cloud_files.auto_download_enabled(object_session(source_file))


def source_online_only_badge(cell, source) -> dict:
    """A Cell left out because its source is stored online only and has no cache (review round 5, L4)."""
    return {
        "kind": "source_online_only",
        "cell_id": cell.id,
        "cell_name": cell.name,
        "file": source.filename,
        "detail": "Stored online only (OneDrive or SharePoint); reading it would download it, so it "
        "was not read. Download it or turn on Download without asking in Settings → File search, then Recompute.",
    }


def _reparse_or_record_unreadable(
    source_file: SourceFile,
    cell,
    badges: list,
    online_only_hashes: set[str],
    unreadable_hashes: set[str],
) -> bool:
    """:func:`request_reparse_allowed`, recording why a source was not read.

    Review round 8 (L1): a source stored online only gets its own notice; one
    that can't be found has the offline notice. Neither gets a "Recompute
    prepares it" notice, which would be untrue.
    """
    before = len(badges)
    if request_reparse_allowed(source_file, cell, badges):
        return True
    if len(badges) > before:
        online_only_hashes.add(source_file.hash)
    else:
        unreadable_hashes.add(source_file.hash)
    return False


def left_out_only_online(missing, online_only_hashes: set[str]) -> bool:
    """Whether every missing source of an incomplete chain is online only.

    Review round 8 (L1): the online-only notice already says the Cell is left
    out, so the chain notice would repeat the same cause.
    """
    return bool(missing) and all(h in online_only_hashes for h in missing)


def missing_cache_notices(missing, online_only_hashes: set[str], unreadable_hashes: set[str]) -> list[str]:
    """Missing-cache hashes that get the "Recompute prepares it" notice.

    Review round 8 (L1): not a source Recompute would refuse to read (online
    only) or can't find; those have their own notices.
    """
    return [h for h in missing if h not in online_only_hashes and h not in unreadable_hashes]


def request_reparse_allowed(source_file: SourceFile, cell=None, badges: list | None = None) -> bool:
    """Whether a request path may read a source to rebuild its missing cache.

    Review round 5 (L4): a local online-only placeholder is not read (reading
    downloads it) unless Download without asking is on; the Cell is left out
    and, when ``badges`` is given, gets a ``source_online_only`` badge. A
    network path keeps its earlier existence check (placeholders are local).
    """
    from . import network_paths

    path = getattr(source_file, "path", None)
    if not path:
        return False
    if network_paths.is_network_path(path):
        return Path(path).exists()
    source_stat = source_location.stat_or_none(path)
    if source_stat is None:
        return False
    if _stat_readable_without_download(source_file, source_stat):
        return True
    if badges is not None and cell is not None:
        badges.append(source_online_only_badge(cell, source_file))
    return False


def resolve_source_parser_versions(
    files: list[SourceFile],
    provenance: dict | None,
    cell_id: int,
    use_current_versions: bool,
) -> dict[str, str]:
    """Effective parser identity to render each of a cell's ordered sources at.

    New-shape provenance (Spec 040.3) pins an identity per contributing
    source: ``provenance["sources"]`` entries carry a ``files`` array of
    ``{"hash", "position", "parser_version"}``. Legacy provenance (pre-040.3)
    pinned a single scalar ``provenance["parser_version"]`` for the whole
    analysis; this is normalized here by applying that one historical value
    to every source the legacy entry's ``file_hashes`` covered — the only
    truthful historical information available; it is never invented, and it
    is never applied to a source the legacy provenance did not cover.

    A source with no pinned identity — a fresh compute
    (``use_current_versions=True``), an analysis with no provenance yet, or
    a source attached to the cell since the analysis was last computed —
    resolves to the CURRENT identity for its own extension/format, never
    another source's pinned identity. This is what makes a mixed-format
    Cell chain resolve correctly: each source's identity is independent.
    While such a source has no cache at its current identity yet, a registered
    cache at a science-equivalent predecessor is used instead
    (`usable_parser_identity`, Spec 131 review H1).
    """
    pinned: dict[str, str] = {}
    if provenance and not use_current_versions:
        legacy_value = provenance.get("parser_version")
        for source_entry in provenance.get("sources") or []:
            if not isinstance(source_entry, dict) or source_entry.get("cell_id") != cell_id:
                continue
            entry_files = source_entry.get("files")
            if isinstance(entry_files, list) and entry_files:
                for file_entry in entry_files:
                    if not isinstance(file_entry, dict):
                        continue
                    file_hash = file_entry.get("hash")
                    identity = file_entry.get("parser_version")
                    if file_hash and identity:
                        pinned[file_hash] = identity
            elif legacy_value:
                for file_hash in source_entry.get("file_hashes") or []:
                    pinned.setdefault(file_hash, legacy_value)
    return {f.hash: pinned.get(f.hash) or usable_parser_identity(f) for f in files}


def cell_source_refs(
    files: list[SourceFile],
    provenance: dict | None,
    cell_id: int,
    use_current_versions: bool,
) -> list["stitch.CachedSourceRef"]:
    """Ordered `stitch.CachedSourceRef`s for one cell, at their resolved identities."""
    versions = resolve_source_parser_versions(files, provenance, cell_id, use_current_versions)
    return [stitch.CachedSourceRef(f.hash, versions[f.hash]) for f in files]


def current_source_refs(files: list[SourceFile]) -> list["stitch.CachedSourceRef"]:
    """Ordered `stitch.CachedSourceRef`s at each source's CURRENT identity.

    For callers that always render "as of now" with no pinned provenance
    (e.g. the Cell Database's live cycle preview) rather than a saved
    analysis render. A source without a cache at its current identity yet reads
    its science-equivalent registered cache (`usable_parser_identity`).
    """
    return [stitch.CachedSourceRef(f.hash, usable_parser_identity(f)) for f in files]


def source_file_entries(
    files: list[SourceFile], versions: dict[str, str]
) -> list[dict[str, str | int]]:
    """Per-source provenance entries: ``{hash, position, parser_version}``.

    ``position`` is 1-based to match the source-descriptor/UI convention
    used elsewhere in this module.
    """
    return [
        {"hash": f.hash, "position": index, "parser_version": versions[f.hash],
         **({"read_mode": "permissive", "exploratory": parsing.source_is_exploratory(f), "scientific_interpretation": parsing.source_interpretation(f)} if versions[f.hash].endswith(":p1") else {})}
        for index, f in enumerate(files, start=1)
    ]


def display_parser_version(identities: set[str] | list[str]) -> str:
    """One human-facing string summarizing a set of per-source identities.

    Different contributing sources may legitimately carry different parser
    identities (Spec 040.3), so a single scalar can misrepresent the render.
    When every source shares one identity, show it plainly (the common
    case today); otherwise show an explicit "mixed" sentinel rather than
    picking one source's value and implying it describes them all.
    """
    unique = {value for value in identities if value}
    if not unique:
        return parsing.PARSER_VERSION
    if len(unique) == 1:
        return next(iter(unique))
    return "mixed"


PROTOCOL_DERIVED_FAMILIES = frozenset(
    {"steps", "dcir", "chargeability", "rate_capability"}
)


def multi_source_cells_for_spec(
    db: Session,
    spec: dict,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> list[dict]:
    """Return selected Cells whose ordered source chain has more than one file.

    Protocol-derived analysis must not infer semantic step mappings across a
    continuation boundary. Keep this selection expansion in one helper so
    every guarded endpoint and background path applies the same rule.
    """
    if request_context is None:
        units, _missing = resolve_selection(db, spec)
        cells = list({unit["cell"].id: unit["cell"] for unit in units}.values())
        if not cells:
            return []
        preload_cell_sources(db, cells)
    else:
        cells = list(request_context.cells)
        if not cells:
            return []
    unsupported: list[dict] = []
    for cell in sorted(cells, key=lambda item: (item.name.casefold(), item.id)):
        files = (
            list(request_context.files_by_cell[cell.id])
            if request_context is not None
            else cell_ordered_hashes(db, cell)[1]
        )
        if len(files) > 1:
            unsupported.append(
                {
                    "id": cell.id,
                    "name": cell.name,
                    "source_count": len(files),
                }
            )
    return unsupported


def protocol_analysis_guard(
    db: Session,
    spec: dict,
    plot_family: str,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> dict | None:
    """Build the structured fail-closed response for protocol plot families."""
    if plot_family not in PROTOCOL_DERIVED_FAMILIES:
        return None
    if request_context is None:
        selected_units, _missing = resolve_selection(db, spec)
        preload_cell_sources(db, [unit["cell"] for unit in selected_units])
    else:
        selected_units = list(request_context.units)
    exploratory = []
    for unit in selected_units:
        cell = unit["cell"]
        files = list(request_context.files_by_cell[cell.id]) if request_context is not None else cell_ordered_hashes(db, cell)[1]
        if any(parsing.source_read_mode(source) == "permissive" and parsing.source_interpretation(source) != "verified" for source in files):
            exploratory.append({"id": cell.id, "name": cell.name})
    if exploratory:
        return {"code": "exploratory_mpr_protocol_unavailable", "plot_family": plot_family,
                "unsupported_cells": exploratory, "supported_alternatives": ["cycles", "time_capacity"],
                "message": "Permissive MPR sources do not establish verified protocol mappings. Use Time / capacity to inspect recordings, or import in Safe mode for protocol analyses."}
    unsupported = multi_source_cells_for_spec(
        db,
        spec,
        request_context=request_context,
    )
    if not unsupported:
        return None
    return {
        "code": "multi_source_protocol_mapping_required",
        "plot_family": plot_family,
        "unsupported_cells": unsupported,
        "supported_alternatives": ["cycles", "time_capacity"],
        "message": (
            "This plot uses source-local protocol steps. Restarted source files can "
            "renumber steps, so CellXplorer refuses to guess how a continuation chain "
            "maps across files. Use Cycles or Time / capacity instead."
        ),
    }


def source_descriptors(
    files: list[SourceFile],
    segments: list[dict],
    missing: list[str],
    frame: pd.DataFrame | None = None,
    parser_versions: dict[str, str] | None = None,
    source_facts: dict[str, dict] | None = None,
) -> list[dict]:
    """Describe the one ordered Cell source chain without exposing paths.

    ``segments`` only contains sources that were successfully stitched.  The
    descriptor list deliberately covers every ordered source so a missing or
    invalid cache is visible to callers instead of silently disappearing.
    """
    by_segment = {int(segment.get("segment", -1)): segment for segment in segments}
    missing_hashes = set(missing)
    timestamp_column = None
    if frame is not None:
        timestamp_column = next(
            (column for column in ("start_timestamp", "timestamp") if column in frame.columns),
            None,
        )
    descriptors: list[dict] = []
    for position, source_file in enumerate(files, start=1):
        segment = by_segment.get(position - 1) or {}
        start_timestamp = None
        end_timestamp = None
        indexed_facts = source_facts.get(source_file.hash) if source_facts else None
        if indexed_facts is not None:
            start_timestamp = indexed_facts.get("timestamp_start")
            end_timestamp = indexed_facts.get("timestamp_end")
        elif timestamp_column and frame is not None and not frame.empty and "segment" in frame.columns:
            values = pd.to_datetime(
                frame.loc[frame["segment"] == position - 1, timestamp_column],
                errors="coerce",
            ).dropna()
            if not values.empty:
                start_timestamp = values.min().isoformat()
                end_timestamp = values.max().isoformat()
        descriptor = {
            "source_file_id": source_file.id,
            "source_position": position,
            "filename": source_file.filename,
            "source_hash": source_file.hash,
            **({"read_mode": "permissive", "exploratory": parsing.source_is_exploratory(source_file), "scientific_interpretation": parsing.source_interpretation(source_file)} if parsing.source_read_mode(source_file) == "permissive" else {}),
            **(
                {"parser_version": parser_versions[source_file.hash]}
                if parser_versions and source_file.hash in parser_versions
                else {}
            ),
            "status": "missing" if source_file.hash in missing_hashes else "ready",
            "tracked_tail": position == len(files),
            "local_cycle_start": segment.get("source_cycle_start"),
            "local_cycle_end": segment.get("source_cycle_end"),
            "local_cycle_count": segment.get("source_cycle_count", 0),
            **(
                {"display_only_source_cycles": list(segment["display_only_source_cycles"])}
                if segment.get("display_only_source_cycles")
                else {}
            ),
            "global_cycle_start": segment.get("cycle_start"),
            "global_cycle_end": segment.get("cycle_end"),
            "start_timestamp": start_timestamp,
            "end_timestamp": end_timestamp,
        }
        descriptors.append(descriptor)
    return descriptors


def source_columns(frame: pd.DataFrame, files: list[SourceFile]) -> dict[str, list]:
    """Return source provenance columns aligned to a stitched frame."""
    by_hash = {source_file.hash: source_file for source_file in files}
    positions = {source_file.hash: index for index, source_file in enumerate(files, start=1)}
    hashes = (
        frame["source_hash"].tolist()
        if "source_hash" in frame.columns
        else [None] * len(frame)
    )
    source_cycles = (
        frame["source_cycle"].tolist()
        if "source_cycle" in frame.columns
        else [None] * len(frame)
    )
    display_only_cycles = (
        frame["display_only_cycle"].fillna(False).astype(bool).tolist()
        if "display_only_cycle" in frame.columns
        else [False] * len(frame)
    )

    def safe_int(value):
        if value is None or pd.isna(value):
            return None
        return int(value)

    source_cycle: list[int | None] = []
    source_position: list[int | None] = []
    source_filename: list[str | None] = []
    source_hash: list[str | None] = []
    for value, cycle in zip(hashes, source_cycles):
        source_file = by_hash.get(value)
        source_cycle.append(safe_int(cycle))
        source_position.append(positions.get(value))
        source_filename.append(source_file.filename if source_file is not None else None)
        source_hash.append(value if source_file is not None else None)
    result = {
        "source_cycle": source_cycle,
        "source_position": source_position,
        "source_filename": source_filename,
        "source_hash": source_hash,
    }
    if any(display_only_cycles):
        result["display_only_cycle"] = display_only_cycles
    return result


def compact_source_columns(
    frame: pd.DataFrame,
    files: list[SourceFile] | tuple[SourceFile, ...],
) -> dict[str, list]:
    """Return deduplicated provenance for compact ordinary Time/Capacity rows."""

    by_hash = {source_file.hash: source_file for source_file in files}
    hashes = (
        frame["source_hash"].tolist()
        if "source_hash" in frame.columns
        else [None] * len(frame)
    )
    contributing_hashes = {value for value in hashes if value in by_hash}
    ordered_sources = [
        {
            "position": position,
            "filename": source_file.filename,
            "hash": source_file.hash,
        }
        for position, source_file in enumerate(files, start=1)
        if source_file.hash in contributing_hashes
    ]
    source_indexes = {
        source["hash"]: index for index, source in enumerate(ordered_sources)
    }
    source_cycles = (
        frame["source_cycle"].tolist()
        if "source_cycle" in frame.columns
        else [None] * len(frame)
    )
    display_only_cycles = (
        frame["display_only_cycle"].fillna(False).astype(bool).tolist()
        if "display_only_cycle" in frame.columns
        else [False] * len(frame)
    )

    def safe_int(value):
        if value is None or pd.isna(value):
            return None
        return int(value)

    result = {
        "source_cycle": [safe_int(value) for value in source_cycles],
        "sources": ordered_sources,
        "source_index": [
            source_indexes.get(value)
            for value in hashes
        ],
    }
    if any(display_only_cycles):
        result["display_only_cycle"] = display_only_cycles
    return result


# NOTE (Spec 052.5): reading `header_meta` here defeats the deliberate
# `defer(SourceFile.header_meta)` in `preload_cell_sources` -- it fires a lazy
# load and a full JSON decode per source file, once per request, to retrieve
# one small dict. That costs roughly 4-5 ms on a six-Cell request.
#
# Memoizing the extracted value across requests was tried and REJECTED: there
# is no safe key. `header_meta` is rewritten in place by
# `parsing.py` (see `source.header_meta = header` near the BioLogic MPR cycle
# verification helpers) WITHOUT changing `parser_version`, `hash`, or any other
# observable column, so no available token proves freshness. Serving a stale
# capability would mis-resolve voltage roles and references -- a scientific
# labelling error, which is not worth 4 ms.
#
# The safe fix is to persist the small capabilities dict in its own column,
# written wherever `header_meta` is written, leaving the deferral intact. That
# needs a migration and is deliberately left for a separate child.
def _persisted_voltage_capabilities(source_file: SourceFile) -> dict:
    header = source_file.header_meta
    if not isinstance(header, dict):
        return {}
    value = header.get(canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY)
    if not isinstance(value, dict):
        value = header.get("voltage_capabilities")
    return value if isinstance(value, dict) else {}


def _resolve_time_capacity_voltage_context(
    files: list[SourceFile],
    matched_files_by_quantity: dict[str, list[SourceFile]],
    *,
    unknown_sources_by_quantity: set[str] | None = None,
    parser_versions: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str | None]]:
    """Resolve roles/references from source-level finite-data facts."""

    default_roles = {
        "voltage": "cell",
        "working_potential": "working_vs_reference",
        "counter_potential": "counter_vs_reference",
    }
    role_candidates: dict[str, set[str]] = {
        quantity: set() for quantity in canonical_cycling.VOLTAGE_QUANTITIES
    }
    reference_candidates: dict[str, set[str | None]] = {
        quantity: set() for quantity in canonical_cycling.VOLTAGE_QUANTITIES
    }
    unknown_sources_by_quantity = unknown_sources_by_quantity or set()
    for quantity, column in canonical_cycling.VOLTAGE_QUANTITIES.items():
        matched_files = matched_files_by_quantity.get(quantity, [])
        if quantity in unknown_sources_by_quantity:
            reference_candidates[quantity].add(None)
        if not matched_files:
            continue
        for source_file in matched_files:
            capability = _persisted_voltage_capabilities(source_file)
            resolved = (parser_versions or {}).get(source_file.hash)
            if (resolved and parsing._has_cp_electrodes(source_file.header_meta)
                    and not parsing.biologic_cp_ocv.has_corrected_electrode_mapping(resolved)):
                # Historical CP artifacts contain Ewe in voltage_v. The live
                # header may already describe a newer corrected cache.
                capability = canonical_cycling.voltage_capabilities(
                    voltage_role="working_vs_reference", voltage_origin="measured",
                )
            roles = capability.get("voltage_roles")
            role = roles.get(column) if isinstance(roles, dict) else None
            if isinstance(role, str) and role in {
                "cell",
                "working_vs_reference",
                "counter_vs_reference",
            }:
                role_candidates[quantity].add(role)
            else:
                role_candidates[quantity].add(default_roles[quantity])
            reference = canonical_cycling.normalized_voltage_reference(
                capability.get("reference_electrode")
            )
            reference_candidates[quantity].add(reference)

    resolved_roles: dict[str, str] = {}
    for quantity, candidates in role_candidates.items():
        if not candidates:
            resolved_roles[quantity] = default_roles[quantity]
        elif len(candidates) == 1:
            resolved_roles[quantity] = next(iter(candidates))
        else:
            resolved_roles[quantity] = canonical_cycling.MIXED_VOLTAGE_ROLE
    resolved_references: dict[str, str | None] = {}
    for quantity, candidates in reference_candidates.items():
        if len(candidates) == 1:
            resolved_references[quantity] = next(iter(candidates))
        else:
            resolved_references[quantity] = None
    return resolved_roles, resolved_references


def _time_capacity_voltage_context(
    raw: pd.DataFrame,
    files: list[SourceFile],
    *,
    parser_versions: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str | None]]:
    """Resolve truthful role/reference context for the selected raw channels.

    Availability is still data-driven from the stitched frame. Reference text
    is appended only when every source contributing finite values for a given
    auxiliary channel declares the same short, explicit reference. Mixed or
    missing source metadata therefore falls back to the generic ``vs ref``
    label instead of guessing from the experiment or filename.
    """

    files_by_hash = {source_file.hash: source_file for source_file in files}
    matched_files_by_quantity: dict[str, list[SourceFile]] = {}
    unknown_sources_by_quantity: set[str] = set()

    for quantity, column in canonical_cycling.VOLTAGE_QUANTITIES.items():
        if column not in raw.columns:
            continue
        values = pd.to_numeric(raw[column], errors="coerce").to_numpy(dtype="float64")
        finite = np.isfinite(values)
        if not finite.any():
            continue

        matched_files: list[SourceFile] = []
        if "source_hash" in raw.columns:
            hashes = raw.loc[finite, "source_hash"].dropna().unique().tolist()
            matched_files_by_quantity[quantity] = [
                files_by_hash[value]
                for value in hashes
                if value in files_by_hash
            ]
            if (
                not matched_files_by_quantity[quantity]
                or len(matched_files_by_quantity[quantity]) != len(hashes)
            ):
                unknown_sources_by_quantity.add(quantity)
        elif len(files) == 1:
            matched_files_by_quantity[quantity] = list(files)
        else:
            unknown_sources_by_quantity.add(quantity)

    return _resolve_time_capacity_voltage_context(
        files,
        matched_files_by_quantity,
        unknown_sources_by_quantity=unknown_sources_by_quantity,
        parser_versions=parser_versions,
    )


PROTOCOL_SEGMENT_MODES = ("excluded", "only", "hidden")


def _protocol_filter_context(spec: dict) -> tuple[dict, list[dict]]:
    """Resolve configured segment IDs while treating stale IDs as inactive."""
    segments: dict[str, dict] = {}
    configured_segments = spec.get("protocol_segments") or []
    for segment in configured_segments if isinstance(configured_segments, list) else []:
        if isinstance(segment, dict) and segment.get("id") is not None:
            segments.setdefault(str(segment["id"]), segment)

    computation_filter = spec.get("computation", {}).get("protocol_filter") or {}
    configured = {
        "excluded": computation_filter.get("excluded_segment_ids", []),
        "only": computation_filter.get("only_segment_ids", []),
        "hidden": spec.get("presentation", {}).get("hidden_protocol_segment_ids", []),
    }
    selected: dict[str, list[dict]] = {mode: [] for mode in PROTOCOL_SEGMENT_MODES}
    badges: list[dict] = []
    selected_ids: set[str] = set()
    for mode, ids in configured.items():
        seen: set[str] = set()
        for value in ids if isinstance(ids, list) else []:
            segment_id = str(value)
            if segment_id in seen:
                continue
            seen.add(segment_id)
            segment = segments.get(segment_id)
            if segment is None:
                badges.append(
                    {
                        "kind": "protocol_segment_missing",
                        "segment_id": value,
                        "detail": f"Protocol segment {value!r} no longer exists and was ignored.",
                    }
                )
                continue
            selected[mode].append(segment)
            selected_ids.add(segment_id)
    return (
        {
            "selected": selected,
            "selected_ids": selected_ids,
            "matched_ids": set(),
            "badge_keys": set(),
            "active": any(selected.values()),
            "only_active": bool(selected["only"]),
        },
        badges,
    )


def _add_protocol_badge(
    context: dict,
    badges: list[dict],
    kind: str,
    detail: str,
    *,
    cell: Cell | None = None,
    source_file: SourceFile | None = None,
) -> None:
    key = (kind, cell.id if cell else None, source_file.hash if source_file else None, detail)
    if key in context["badge_keys"]:
        return
    context["badge_keys"].add(key)
    badge = {"kind": kind, "detail": detail}
    if cell is not None:
        badge.update({"cell_id": cell.id, "cell_name": cell.name})
    if source_file is not None:
        badge.update({"file": source_file.filename, "source_hash": source_file.hash})
    badges.append(badge)


def _target_step_indices(target: object) -> set[int]:
    if not isinstance(target, dict):
        return set()
    result: set[int] = set()
    values = target.get("step_indices") or []
    for value in values if isinstance(values, list) else []:
        if isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number) and number.is_integer():
            result.add(int(number))
    return result


def _protocol_step_targets(
    files: list[SourceFile],
    context: dict,
    badges: list[dict],
    cell: Cell,
    *,
    protocol_by_source: dict[str, dict] | None = None,
) -> dict[int, dict[str, set[int]]]:
    by_segment: dict[int, dict[str, set[int]]] = {}
    if not context["active"]:
        return by_segment
    for segment_index, source_file in enumerate(files):
        reconstructed = (protocol_by_source or {}).get(source_file.hash)
        if reconstructed is None:
            reconstructed = protocol.reconstruct_protocol(
                source_file.header_meta,
                source_file.nominal_capacity_mah,
            )
        if not reconstructed.get("n_steps"):
            _add_protocol_badge(
                context,
                badges,
                "protocol_missing",
                "Protocol metadata is unavailable; active protocol-segment filters cannot be mapped for this file.",
                cell=cell,
                source_file=source_file,
            )
            continue
        modes = {mode: set() for mode in PROTOCOL_SEGMENT_MODES}
        for mode, selected_segments in context["selected"].items():
            for segment in selected_segments:
                segment_matches = False
                targets = segment.get("targets") or []
                for target in targets if isinstance(targets, list) else []:
                    if not isinstance(target, dict) or not protocol.protocol_signature_matches(
                        reconstructed, target.get("protocol_signature")
                    ):
                        continue
                    segment_matches = True
                    modes[mode].update(_target_step_indices(target))
                if segment_matches:
                    context["matched_ids"].add(str(segment["id"]))
        by_segment[segment_index] = modes
    return by_segment


def _append_unmatched_protocol_badges(context: dict, badges: list[dict]) -> None:
    for segment_id in sorted(context["selected_ids"] - context["matched_ids"]):
        _add_protocol_badge(
            context,
            badges,
            "protocol_segment_unmatched",
            "No selected source file has the protocol signature targeted by "
            f"segment {segment_id!r}.",
        )


def _protocol_cycle_sets(
    files: list[SourceFile],
    stitched_segments: list[dict],
    source_versions: dict[str, str],
    targets: dict[int, dict[str, set[int]]],
    context: dict,
    badges: list[dict],
    cell: Cell,
) -> dict[str, set[int]]:
    matched = {mode: set() for mode in PROTOCOL_SEGMENT_MODES}
    segment_by_index = {segment["segment"]: segment for segment in stitched_segments}
    for segment_index, source_file in enumerate(files):
        modes = targets.get(segment_index)
        if not modes or not any(modes.values()):
            continue
        parser_version = source_versions[source_file.hash]
        raw = cache.load_raw_columns(source_file.hash, parser_version, ["cycle", "step_index"])
        step_column = "step_index"
        if raw is None and cache.raw_path(source_file.hash, parser_version).exists():
            raw = cache.load_raw_columns(source_file.hash, parser_version, ["cycle", "Step_Index"])
            step_column = "Step_Index"
        if raw is None:
            cache_exists = cache.raw_path(source_file.hash, parser_version).exists()
            _add_protocol_badge(
                context,
                badges,
                "protocol_mapping_unavailable" if cache_exists else "protocol_mapping_cache_missing",
                (
                    "Raw cycle or step-index data is unavailable; protocol-segment cycle mapping could not be applied."
                    if cache_exists
                    else f"Raw cache at parser {parser_version} is unavailable; protocol-segment cycle mapping could not be applied."
                ),
                cell=cell,
                source_file=source_file,
            )
            continue
        stitched_segment = segment_by_index.get(segment_index)
        if stitched_segment is None:
            _add_protocol_badge(
                context,
                badges,
                "protocol_mapping_unavailable",
                "Raw cycle or step-index data is unavailable; protocol-segment cycle mapping could not be applied.",
                cell=cell,
                source_file=source_file,
            )
            continue
        cycles = pd.to_numeric(raw["cycle"], errors="coerce")
        steps = pd.to_numeric(raw[step_column], errors="coerce")
        if not cycles.notna().any():
            continue
        first_cycle = int(cycles.min())
        offset = int(stitched_segment["cycle_start"]) - first_cycle
        for mode, step_indices in modes.items():
            if not step_indices:
                continue
            local_cycles = cycles.loc[steps.isin(step_indices)].dropna().astype("int64").unique()
            matched[mode].update(int(cycle) + offset for cycle in local_cycles)
    return matched


def _protocol_row_mask(
    frame: pd.DataFrame, targets: dict[int, dict[str, set[int]]], mode: str
) -> np.ndarray:
    mask = np.zeros(len(frame), dtype=bool)
    step_column = "step_index" if "step_index" in frame.columns else "Step_Index" if "Step_Index" in frame.columns else None
    if step_column is None or "segment" not in frame.columns:
        return mask
    steps = pd.to_numeric(frame[step_column], errors="coerce")
    segments = pd.to_numeric(frame["segment"], errors="coerce")
    for segment_index, modes in targets.items():
        step_indices = modes.get(mode, set())
        if step_indices:
            mask |= (segments.eq(segment_index) & steps.isin(step_indices)).to_numpy()
    return mask


def _downsample_indices(
    length: int,
    max_points: int,
    visible: np.ndarray,
    series: list[np.ndarray] | None = None,
) -> np.ndarray:
    """Pixel-friendly min/max envelope sampling.

    Uniform strides erase narrow voltage/current excursions.  For every
    bucket we retain extrema from each supplied series, then fill any spare
    budget uniformly. Visibility transitions are always kept so filtered
    protocol regions remain disconnected.
    """
    if length <= max_points:
        return np.arange(length, dtype="int64")
    transitions = np.flatnonzero(visible[1:] != visible[:-1]) + 1
    mandatory = np.array([0, length - 1], dtype="int64")
    if len(transitions):
        mandatory = np.unique(
            np.concatenate((mandatory, np.maximum(0, transitions - 1), transitions))
        )
    usable_series = [
        np.asarray(values, dtype="float64")
        for values in (series or [])
        if len(values) == length and np.isfinite(values).any()
    ]
    if not usable_series:
        usable_series = [np.arange(length, dtype="float64")]

    remaining = max(1, max_points - len(mandatory))
    # Keep one neighbour on either side of an extremum. A lone retained
    # extremum is scientifically useful but renders as an isolated marker
    # when an adjacent source row is masked; the three-point micro-segment
    # preserves the local line shape without materially increasing the
    # display budget.
    points_per_bucket = max(2, len(usable_series) * 2) * 3
    bucket_count = max(1, remaining // points_per_bucket)
    edges = np.linspace(0, length, bucket_count + 1).astype("int64")
    extrema_indices = [mandatory]
    widths = np.diff(edges)
    # Linspace buckets have at most two widths. Batch each width so NumPy
    # selects first-occurrence extrema without a Python loop per bucket.
    # The sliding windows are views. Copy only bounded batches of bucket
    # rows to avoid large temporary arrays and poor cache locality.
    for width in np.unique(widths):
        if width <= 0:
            continue
        starts = edges[:-1][widths == width]
        for values in usable_series:
            batch_size = max(1, 65_536 // int(width))
            for offset in range(0, len(starts), batch_size):
                batch_starts = starts[offset:offset + batch_size]
                if len(batch_starts) == 1:
                    buckets = values[batch_starts[0]:batch_starts[0] + width][None, :]
                elif np.all(np.diff(batch_starts) == width):
                    buckets = values[batch_starts[0]:batch_starts[-1] + width].reshape(-1, width)
                else:
                    buckets = np.lib.stride_tricks.sliding_window_view(values, width)[batch_starts]
                finite = np.isfinite(buckets)
                if finite.all():
                    minima = np.argmin(buckets, axis=1)
                    maxima = np.argmax(buckets, axis=1)
                    valid = slice(None)
                else:
                    # Both infinities, like NaNs, are excluded by the original
                    # sampler. Sentinel infinities cannot tie a finite extremum.
                    valid = finite.any(axis=1)
                    minima = np.argmin(np.where(finite, buckets, np.inf), axis=1)
                    maxima = np.argmax(np.where(finite, buckets, -np.inf), axis=1)
                points = np.concatenate(((batch_starts + minima)[valid],
                                         (batch_starts + maxima)[valid]))
                extrema_indices.extend((np.maximum(0, points - 1), points,
                                        np.minimum(length - 1, points + 1)))

    selected = np.unique(np.concatenate(extrema_indices))

    if len(selected) < max_points:
        fill = np.linspace(0, length - 1, max_points - len(selected) + 2).astype("int64")
        selected = np.union1d(selected, fill)
    return selected


def time_capacity_boundary_sample_rows(raw: pd.DataFrame, source_boundaries: np.ndarray) -> np.ndarray:
    """Retain both sides of explicit boundaries before display decimation."""
    boundaries = np.asarray(source_boundaries, dtype="int64")
    if ("mpr_acquisition_segment" in raw or "acquisition_segment" in raw):
        from . import exploratory_plotting
        boundaries = np.union1d(boundaries, exploratory_plotting.break_before(raw))
    boundaries = boundaries[(boundaries > 0) & (boundaries < len(raw))]
    return np.union1d(boundaries - 1, boundaries).astype("int64")


def time_capacity_derived_cv_current(raw: pd.DataFrame) -> np.ndarray | None:
    """The display-only CV interval-average current column, or None (Spec 131 Part A).

    Kept apart from the recorded ``current_ma``; only the voltage/current view reads it.
    """
    column = canonical_cycling.DERIVED_CV_CURRENT_COLUMN
    if column not in raw.columns:
        return None
    return pd.to_numeric(raw[column], errors="coerce").to_numpy(dtype="float64").copy()


def time_capacity_cv_hold_rows(derived: np.ndarray | None, point_budget: int) -> np.ndarray:
    """Rows that keep derived CV holds findable after display decimation.

    Each kept uninterrupted run of derived values keeps its final row (the
    hold's last interval average) and the gap row after it. These extra rows
    take at most an eighth of the point budget, like
    ``time_capacity_overlap_endpoints`` (Spec 131 review M4): while every hold
    fits, every hold's final value is kept, and run starts with the gap row
    before them are added if they fit too; with more holds, an even spread of
    hold ends is kept and zooming in (a narrower window) refines to all of them.
    ``time_capacity_cv_hold_separators`` keeps holds from being joined.
    """
    if derived is None:
        return np.array([], dtype="int64")
    rows = np.flatnonzero(np.isfinite(derived))
    if not rows.size:
        return rows.astype("int64")
    breaks = np.flatnonzero(np.diff(rows) != 1) + 1
    first = rows[np.r_[0, breaks]]
    last = rows[np.r_[breaks - 1, len(rows) - 1]]
    share = max(2, int(point_budget) // 8)
    max_holds = max(1, share // 2)
    if len(last) > max_holds:
        keep = np.unique(np.linspace(0, len(last) - 1, max_holds).astype("int64"))
        first, last = first[keep], last[keep]
    limit = len(derived) - 1
    kept = np.union1d(last, np.minimum(last + 1, limit))
    if len(kept) + 2 * len(first) <= share:
        kept = np.union1d(kept, np.union1d(first, np.maximum(first - 1, 0)))
    return kept.astype("int64")


def time_capacity_window_cv_hold_rows(
    derived: np.ndarray | None,
    point_budget: int,
    window: np.ndarray | None,
) -> np.ndarray:
    """``time_capacity_cv_hold_rows`` for the rows of a window only.

    Review round 2 (L2): a figure or export window spends the hold share on
    its own holds; spreading it over the whole Cell first and then keeping
    the rows inside the window could leave a narrow window with none.
    """
    if derived is None or window is None:
        return time_capacity_cv_hold_rows(derived, point_budget)
    inside = np.asarray(window, dtype=bool)
    return time_capacity_cv_hold_rows(np.where(inside, derived, np.nan), point_budget)


def time_capacity_cv_hold_separators(derived: np.ndarray | None, take: np.ndarray) -> np.ndarray:
    """Gap rows that stop a decimated line from joining two different CV holds.

    For each pair of consecutive kept rows that hold derived values from two
    different uninterrupted runs, returns the (valueless) row right after the
    first run, so the drawn line breaks there. Only rows already kept can need
    one, so this adds at most one row per kept hold.
    """
    take = np.asarray(take, dtype="int64")
    if derived is None or len(take) < 2:
        return np.array([], dtype="int64")
    finite = np.isfinite(derived)
    if not finite.any():
        return np.array([], dtype="int64")
    starts = finite & ~np.r_[False, finite[:-1]]
    run_id = np.cumsum(starts)
    ends = np.flatnonzero(finite & ~np.r_[finite[1:], False])
    take = np.unique(take)
    in_run = finite[take]
    a, b = take[:-1], take[1:]
    split = in_run[:-1] & in_run[1:] & (run_id[a] != run_id[b])
    if not split.any():
        return np.array([], dtype="int64")
    gaps = ends[run_id[a[split]] - 1] + 1
    return np.unique(gaps[gaps < len(derived)]).astype("int64")


def time_capacity_overlap_endpoints(cycles, phases, display_x, visible, point_budget):
    """Keep the two real endpoints of each half together, including on short final cycles."""
    phases = np.asarray(phases, dtype=object)
    rows = np.flatnonzero(visible & np.isfinite(display_x) & np.isin(phases, ("charge", "discharge")))
    if not len(rows):
        return rows
    labels = np.asarray(cycles)[rows]
    directions = phases[rows]
    breaks = np.flatnonzero((np.diff(rows) != 1) | (labels[1:] != labels[:-1])
                            | (directions[1:] != directions[:-1])) + 1
    first, last = np.r_[0, breaks], np.r_[breaks - 1, len(rows) - 1]
    max_halves = max(1, point_budget // 8)
    if len(first) > max_halves:
        keep = np.linspace(0, len(first) - 1, max_halves, dtype=int)
        first, last = first[keep], last[keep]
    return rows[np.union1d(first, last)]


def time_capacity_sampling_metadata(
    row_indices: np.ndarray | None,
    selected_count: int,
    window_break_rows: np.ndarray | None = None,
    *, raw: pd.DataFrame | None = None,
) -> dict:
    """Keep sampling density separate from explicitly clipped-out x intervals.

    Decimation skips rows on a continuous curve; that is not a discontinuity.
    Only boundaries observed BEFORE sampling, when an x-window excludes an
    interval and the curve later re-enters it, require a separator here.
    Existing masks and phase/cycle segmentation remain owned by their renderer.
    """
    breaks = []
    if window_break_rows is not None:
        positions = np.searchsorted(row_indices, window_break_rows) if row_indices is not None else window_break_rows
        length = len(row_indices) if row_indices is not None else selected_count
        breaks = np.unique(positions[(positions > 0) & (positions < length)]).tolist()
    if raw is not None and ("mpr_acquisition_segment" in raw or "acquisition_segment" in raw):
        from . import exploratory_plotting
        breaks = sorted(set(breaks).union(exploratory_plotting.break_before(raw)))
    return {
        "display_sampled": row_indices is not None and len(row_indices) < selected_count,
        "display_break_before": breaks,
    }


def time_capacity_cycle_spans(cycles: np.ndarray, display_x: np.ndarray) -> dict[str, list[float]]:
    """Exact pre-sampling cycle extents, including wholly omitted overview cycles."""
    if not len(cycles):
        return {}
    starts = np.r_[0, np.flatnonzero(cycles[1:] != cycles[:-1]) + 1]
    minima = np.fmin.reduceat(display_x, starts)
    maxima = np.fmax.reduceat(display_x, starts)
    result: dict[str, list[float]] = {}
    for cycle, low, high in zip(cycles[starts], minima, maxima):
        if not np.isfinite(cycle) or not np.isfinite(low) or not np.isfinite(high):
            continue
        key = str(int(cycle))
        previous = result.get(key)
        result[key] = [float(low), float(high)] if previous is None else [min(previous[0], float(low)), max(previous[1], float(high))]
    return result


def resolve_selection(db: Session, spec: dict) -> tuple[list[dict], list[dict]]:
    """Expand selection entries into per-cell units.

    Group membership resolves at compute time (groups are references);
    drift against provenance is reported as a badge by compute().
    Returns (units, missing_refs)."""
    units: list[dict] = []
    missing: list[dict] = []
    seen: set[tuple[str, int, int]] = set()
    for entry in spec.get("selection", {}).get("entries", []):
        kind, ref_id = entry.get("kind"), entry.get("ref_id")
        label_override = entry.get("label_override")
        if kind == "cell":
            cell = db.get(Cell, ref_id)
            if cell is None:
                missing.append({"kind": kind, "ref_id": ref_id})
                continue
            key = ("cell", ref_id, cell.id)
            if key in seen:
                continue
            seen.add(key)
            units.append(
                {"cell": cell, "group_id": None, "group_name": None,
                 "label": label_override or cell.name,
                 "entry_kind": kind, "entry_ref_id": ref_id}
            )
        elif kind == "replicate_group":
            group = db.get(ReplicateGroup, ref_id)
            if group is None:
                missing.append({"kind": kind, "ref_id": ref_id})
                continue
            for link in sorted(group.cell_links, key=lambda l: l.position):
                cell = db.get(Cell, link.cell_id)
                if cell is None:
                    continue
                key = ("replicate_group", ref_id, cell.id)
                if key in seen:
                    continue
                seen.add(key)
                units.append(
                    {"cell": cell, "group_id": group.id,
                     "group_name": label_override or group.name, "label": cell.name,
                     "entry_kind": kind, "entry_ref_id": ref_id}
                )
    return units, missing


def exclusion_for_unit(exclusions: list[dict], unit: dict) -> dict | None:
    """Return a matching visibility exclusion, including legacy cell-wide entries."""
    for exclusion in exclusions:
        if exclusion.get("cell_id") != unit["cell"].id:
            continue
        entry_kind = exclusion.get("entry_kind")
        entry_ref_id = exclusion.get("entry_ref_id")
        if entry_kind is not None and entry_kind != unit["entry_kind"]:
            continue
        if entry_ref_id is not None and entry_ref_id != unit["entry_ref_id"]:
            continue
        return exclusion
    return None


# ------------------------------------------------------ per-cell quantities


def _retention_reference(frame: pd.DataFrame, computation: dict) -> float:
    """Reference capacity for retention/SoH, from the UNfiltered record
    (cycle-range filters must not move the reference)."""
    ref_cfg = computation.get("retention_reference") or {}
    dchg = frame.get("discharge_capacity_mah")
    if dchg is None or frame.empty:
        return float("nan")
    cycle_values = frame["cycle"].to_numpy(dtype="float64", copy=False)
    discharge_values = dchg.to_numpy(dtype="float64", copy=False)
    if ref_cfg.get("mode") == "cycle":
        configured_cycle = ref_cfg.get("cycle")
        # A specific baseline must never silently fall back to the historical
        # first-N rule: that would make an invalid saved setting look valid.
        if isinstance(configured_cycle, bool) or not isinstance(
            configured_cycle, (int, float, np.integer, np.floating)
        ):
            return float("nan")
        cycle_number = float(configured_cycle)
        if not np.isfinite(cycle_number) or cycle_number < 1 or not cycle_number.is_integer():
            return float("nan")
        matching = np.flatnonzero(cycle_values == cycle_number)
        return float(discharge_values[matching[0]]) if len(matching) else float("nan")
    n = int(ref_cfg.get("n") or 5)
    order = np.argsort(cycle_values, kind="stable")[:n]
    first_n = discharge_values[order]
    valid = first_n[~np.isnan(first_n)]
    return float(valid.max()) if len(valid) else float("nan")


POLARIZATION_METHOD_COLUMNS = {
    "mean": ("mean_charge_voltage_v", "mean_discharge_voltage_v"),
    "first_first": ("first_charge_voltage_v", "first_discharge_voltage_v"),
    "last_last": ("last_charge_voltage_v", "last_discharge_voltage_v"),
    "last_charge_first_discharge": ("last_charge_voltage_v", "first_discharge_voltage_v"),
    "first_charge_last_discharge": ("first_charge_voltage_v", "last_discharge_voltage_v"),
}


def _metadata_float(value: object) -> float | None:
    if value is None:
        return None
    match = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(value))
    if not match:
        return None
    try:
        number = float(match.group(0))
    except ValueError:
        return None
    return number if number > 0 else None


#: Every key the three scalar helpers below can read, so they can be fetched
#: for a whole selection in one query.
SCALAR_METADATA_KEYS = (
    "override.active_mass_mg", "active_material_mg", "active_mass_mg",
    "override.nominal_capacity_mah", "nominal_capacity_mah", "nominal_capacity",
    "override.electrode_area_cm2", "electrode_area_cm2",
)


def load_scalar_metadata(db: Session, cells: list[Cell]) -> dict[int, dict[str, str]]:
    """Fetch the scalar metadata keys for many cells in a single query.

    Pass the result to the ``cell_*`` helpers to avoid three small queries per
    cell. Returned explicitly rather than cached on the session so there is no
    chance of serving a stale value after an edit.
    """
    ids = {cell.id for cell in cells if cell.id is not None}
    if not ids:
        return {}
    rows = db.execute(
        select(CellMetadata.cell_id, CellMetadata.key, CellMetadata.value).where(
            CellMetadata.cell_id.in_(ids), CellMetadata.key.in_(SCALAR_METADATA_KEYS)
        )
    ).all()
    found: dict[int, dict[str, str]] = {cell_id: {} for cell_id in ids}
    for cell_id, key, value in rows:
        found[cell_id][key] = value
    return found


def build_analysis_request_context(
    db: Session,
    spec: dict,
    provenance: dict | None,
    *,
    use_current_versions: bool,
    family: str | None = None,
) -> AnalysisRequestContext:
    """Resolve owner-side request state once for a family cache miss/hit.

    ``family`` (review round 9, L1): Steps and DCIR resolve each source at the
    identity they actually read (`family_parser_versions`).

    The result-key builder and the four protocol-derived compute services need
    the same selection expansion, source chain, parser identities, and scalar
    metadata.  Keeping that work in one request-local object avoids repeating
    it while preserving the existing direct-service fallback when no context
    is supplied.
    """

    units, missing_refs = resolve_selection(db, spec)
    cells: list[Cell] = []
    seen_cells: set[int] = set()
    for unit in units:
        cell = unit["cell"]
        if cell.id in seen_cells:
            continue
        seen_cells.add(cell.id)
        cells.append(cell)
    preload_cell_sources(db, cells)
    scalar_metadata = load_scalar_metadata(db, cells)
    files_by_cell: dict[int, tuple[SourceFile, ...]] = {}
    hashes_by_cell: dict[int, tuple[str, ...]] = {}
    parser_versions_by_cell: dict[int, dict[str, str]] = {}
    labels_by_cell = {unit["cell"].id: unit["label"] for unit in units}
    for cell in cells:
        hashes, files = cell_ordered_hashes(db, cell)
        versions = family_parser_versions(family, files, resolve_source_parser_versions(
            files,
            provenance,
            cell.id,
            use_current_versions,
        ))
        files_by_cell[cell.id] = tuple(files)
        hashes_by_cell[cell.id] = tuple(hashes)
        parser_versions_by_cell[cell.id] = dict(versions)
    return AnalysisRequestContext(
        units=tuple(units),
        missing_refs=tuple(missing_refs),
        cells=tuple(cells),
        files_by_cell=files_by_cell,
        hashes_by_cell=hashes_by_cell,
        parser_versions_by_cell=parser_versions_by_cell,
        scalar_metadata=scalar_metadata,
        labels_by_cell=labels_by_cell,
    )


def _cell_metadata_values(cell: Cell, keys: tuple[str, ...]) -> dict[str, str]:
    """Read a few metadata values without materializing the whole collection.

    Cells accumulate thousands of metadata rows (one per source-file field;
    ~3,900 for the busiest cell here), but these lookups need at most three
    keys. Touching ``cell.metadata_entries`` instantiated every row as an ORM
    object on each analysis request — including pure cache hits, where it
    dominated the response time. ``(cell_id, key)`` is unique, so selecting the
    wanted keys is equivalent to building the full dict and indexing into it.
    """
    if "metadata_entries" not in sa_inspect(cell).unloaded:
        # Already in memory (another code path loaded it) — no query needed.
        return {e.key: e.value for e in cell.metadata_entries if e.key in keys}
    session = object_session(cell)
    if session is None:
        return {e.key: e.value for e in cell.metadata_entries if e.key in keys}
    rows = session.execute(
        select(CellMetadata.key, CellMetadata.value).where(
            CellMetadata.cell_id == cell.id, CellMetadata.key.in_(keys)
        )
    ).all()
    return dict(rows)


def cell_active_mass_mg(cell: Cell, metadata: dict[str, str] | None = None) -> float | None:
    keys = ("override.active_mass_mg", "active_material_mg", "active_mass_mg")
    if metadata is None:
        metadata = _cell_metadata_values(cell, keys)
    for key in keys:
        value = _metadata_float(metadata.get(key))
        if value is not None:
            return value
    source_values: list[float] = []
    for test in cell.tests:
        for link in test.file_links:
            value = _metadata_float(link.file.active_mass_mg)
            if value is not None:
                source_values.append(value)
    return source_values[0] if source_values else None


def cell_nominal_capacity_mah(cell: Cell, metadata: dict[str, str] | None = None) -> float | None:
    keys = ("override.nominal_capacity_mah", "nominal_capacity_mah", "nominal_capacity")
    if metadata is None:
        metadata = _cell_metadata_values(cell, keys)
    for key in keys:
        value = _metadata_float(metadata.get(key))
        if value is not None:
            return value
    source_values: list[float] = []
    for test in cell.tests:
        for link in test.file_links:
            value = _metadata_float(link.file.nominal_capacity_mah)
            if value is not None:
                source_values.append(value)
    return source_values[0] if source_values else None


def cell_electrode_area_cm2(cell: Cell, metadata: dict[str, str] | None = None) -> float | None:
    keys = ("override.electrode_area_cm2", "electrode_area_cm2")
    if metadata is None:
        metadata = _cell_metadata_values(cell, keys)
    for key in keys:
        value = _metadata_float(metadata.get(key))
        if value is not None:
            return value
    return None


def _polarization_values(
    frame: pd.DataFrame,
    computation: dict,
    numeric_values: dict[str, np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    cfg = computation.get("polarization") or {}
    method = cfg.get("method") or "mean"
    charge_col, discharge_col = POLARIZATION_METHOD_COLUMNS.get(
        method, POLARIZATION_METHOD_COLUMNS["mean"]
    )
    charge = frame.get(charge_col)
    discharge = frame.get(discharge_col)
    if charge is None or discharge is None:
        empty = np.full(len(frame), np.nan)
        return empty, empty.copy()
    if numeric_values is None:
        charge_v = charge.to_numpy(dtype="float64")
        discharge_v = discharge.to_numpy(dtype="float64")
    else:
        charge_v = numeric_values.get(charge_col)
        discharge_v = numeric_values.get(discharge_col)
        if charge_v is None:
            charge_v = charge.to_numpy(dtype="float64", copy=False)
            numeric_values[charge_col] = charge_v
        if discharge_v is None:
            discharge_v = discharge.to_numpy(dtype="float64", copy=False)
            numeric_values[discharge_col] = discharge_v
    delta = charge_v - discharge_v
    denominator = discharge_v
    if cfg.get("direction") == "discharge_minus_charge":
        delta = -delta
        denominator = charge_v
    with np.errstate(divide="ignore", invalid="ignore"):
        pct = np.where(denominator != 0, delta / denominator * 100.0, np.nan)
    return delta, pct


def add_derived_columns(
    frame: pd.DataFrame, computation: dict, active_mass_mg: float | None = None
) -> tuple[pd.DataFrame, float]:
    """Add render-time derived columns; returns (frame, retention_ref)."""
    ref = _retention_reference(frame, computation)
    numeric_values: dict[str, np.ndarray] = {}

    def values(column: str) -> np.ndarray:
        cached = numeric_values.get(column)
        if cached is not None:
            return cached
        series = frame.get(column)
        if series is None:
            cached = np.full(len(frame), np.nan)
        else:
            cached = series.to_numpy(dtype="float64", copy=False)
        numeric_values[column] = cached
        return cached

    derived: dict[str, np.ndarray] = {}

    mcv = frame.get("mean_charge_voltage_v")
    mdv = frame.get("mean_discharge_voltage_v")
    if mcv is not None and mdv is not None:
        mcv_v = values("mean_charge_voltage_v")
        mdv_v = values("mean_discharge_voltage_v")
        with np.errstate(divide="ignore", invalid="ignore"):
            ve = np.where(mcv_v != 0, mdv_v / mcv_v * 100.0, np.nan)
    else:
        ve = np.full(len(frame), np.nan)
    derived["voltaic_efficiency_pct"] = ve
    polarization_v, polarization_pct = _polarization_values(
        frame,
        computation,
        numeric_values,
    )
    derived["polarization_v"] = polarization_v
    derived["polarization_pct"] = polarization_pct

    dchg = frame.get("discharge_capacity_mah")
    if dchg is not None and ref and not np.isnan(ref):
        derived["capacity_retention_pct"] = values("discharge_capacity_mah") / ref * 100.0
    else:
        derived["capacity_retention_pct"] = np.full(len(frame), np.nan)

    for src, dst in (
        ("discharge_capacity_mah", "discharge_capacity_loss_mah"),
        ("charge_capacity_mah", "charge_capacity_loss_mah"),
    ):
        col = frame.get(src)
        # positive value = capacity lost versus the previous cycle
        if col is None:
            derived[dst] = np.full(len(frame), np.nan)
        else:
            current = values(src)
            loss = np.empty(len(current), dtype="float64")
            if len(loss):
                loss[0] = np.nan
            if len(loss) > 1:
                loss[1:] = -(current[1:] - current[:-1])
            derived[dst] = loss
    active_mass_g = active_mass_mg / 1000.0 if active_mass_mg and active_mass_mg > 0 else None
    for src, dst in (
        ("discharge_capacity_mah", "discharge_capacity_mah_g"),
        ("charge_capacity_mah", "charge_capacity_mah_g"),
        ("discharge_energy_mwh", "discharge_energy_mwh_g"),
        ("charge_energy_mwh", "charge_energy_mwh_g"),
        ("discharge_capacity_loss_mah", "discharge_capacity_loss_mah_g_cycle"),
        ("charge_capacity_loss_mah", "charge_capacity_loss_mah_g_cycle"),
        ("cv_charge_capacity_mah", "cv_charge_capacity_mah_g"),
    ):
        col = frame.get(src)
        source_values = values(src) if col is not None else derived.get(src)
        if active_mass_g and source_values is not None:
            derived[dst] = source_values / active_mass_g
        else:
            derived[dst] = np.full(len(frame), np.nan)

    derived_frame = pd.DataFrame(derived, index=frame.index)
    base_frame = frame.drop(columns=derived_frame.columns, errors="ignore")
    return pd.concat([base_frame, derived_frame], axis=1), ref


def apply_filters(frame: pd.DataFrame, computation: dict) -> pd.DataFrame:
    rng = computation.get("cycle_range") or {}
    if rng.get("start") is not None:
        frame = frame[frame["cycle"] >= int(rng["start"])]
    if rng.get("end") is not None:
        frame = frame[frame["cycle"] <= int(rng["end"])]
    every_n = int(computation.get("exclude_check_cycles_every_n") or 0)
    if every_n > 1:
        frame = frame[frame["cycle"] % every_n != 0]
    return frame


def time_capacity_settings(computation: dict, *, preserve_cycle_window: bool = False) -> dict:
    cfg = computation.get("time_capacity") or {}
    current_options = {"current_ma", "current_density", "c_rate"}
    current_left = cfg.get("current_left") if cfg.get("current_left") in current_options else "current_ma"
    current_right = cfg.get("current_right") if cfg.get("current_right") in current_options | {"none"} else "none"
    legacy_voltage_channel = (
        cfg.get("voltage_channel")
        if cfg.get("voltage_channel") in canonical_cycling.VOLTAGE_QUANTITIES
        else canonical_cycling.DEFAULT_VOLTAGE_QUANTITY
    )
    configured_voltage_channels = cfg.get("voltage_channels")
    if isinstance(configured_voltage_channels, list):
        # Keep the canonical primary-first order regardless of how a client
        # serialized the checkbox selection. Empty selections recover to the
        # primary cell-voltage channel so a voltage/current plot always has a
        # scientifically meaningful voltage series to request.
        voltage_channels = [
            quantity
            for quantity in canonical_cycling.VOLTAGE_QUANTITIES
            if quantity in configured_voltage_channels
        ]
        if not voltage_channels:
            voltage_channels = [canonical_cycling.DEFAULT_VOLTAGE_QUANTITY]
    else:
        voltage_channels = [legacy_voltage_channel]
    voltage_channel = voltage_channels[0]
    time_reference = "test_start" if cfg.get("time_reference") == "test_start" else "selected_range"
    continuous_test_time = (
        (cfg.get("x_axis") or "time") == "time"
        and (cfg.get("display_mode") or "consecutive") == "consecutive"
        and (cfg.get("view") or "voltage_current") == "voltage_current"
        and time_reference == "test_start"
        and not preserve_cycle_window
    )
    return {
        "cycle_start": None if continuous_test_time else cfg.get("cycle_start", computation.get("cycle_range", {}).get("start", 1)),
        "cycle_end": None if continuous_test_time else cfg.get("cycle_end", computation.get("cycle_range", {}).get("end")),
        "cycles": [] if continuous_test_time else [int(c) for c in cfg.get("cycles", []) if c is not None],
        "x_axis": cfg.get("x_axis") or "time",
        "time_unit": cfg.get("time_unit") or "min",
        "display_mode": cfg.get("display_mode") or "consecutive",
        # Keep older saved-spec response shapes intact; an omitted reference
        # means selected_range throughout the calculation path.
        **({"time_reference": time_reference} if "time_reference" in cfg else {}),
        "stacked": bool(cfg.get("stacked", False)),
        "current_left": current_left,
        "current_right": current_right,
        "electrode_area_cm2": _metadata_float(cfg.get("electrode_area_cm2")),
        "view": cfg.get("view") if cfg.get("view") in {"voltage_current", "dqdv", "dvdq", "charge_balance"} else "voltage_current",
        "derivative_phase": cfg.get("derivative_phase") if cfg.get("derivative_phase") in {"both", "charge", "discharge"} else "both",
        "derivative_specific": bool(cfg.get("derivative_specific", False)),
        "derivative_absolute_discharge": bool(cfg.get("derivative_absolute_discharge", True)),
        "smoothing_window": max(1, min(101, int(cfg.get("smoothing_window") or 7))),
        "max_points_per_cell": int(cfg.get("max_points_per_cell") or 4000),
        # Spec 040.4: stable internal quantity ID selecting which canonical
        # voltage column populates the legacy `voltage_v` array — see
        # `canonical_cycling.VOLTAGE_QUANTITIES`. Multi-voltage selections
        # additionally populate `voltage_v_by_channel`; derivative views
        # intentionally continue to use the primary `voltage_v` array.
        "voltage_channel": voltage_channel,
        "voltage_channels": voltage_channels,
        **({
            "balance": cfg.get("balance") if isinstance(cfg.get("balance"), dict) else {},
            "display_mode": "consecutive",
            "time_reference": "test_start",
            "x_axis": "capacity_mah" if cfg.get("x_axis") == "capacity_mah" else "time",
            "voltage_channel": "voltage",
            "voltage_channels": ["voltage"],
        } if cfg.get("view") == "charge_balance" else {}),
    }


def time_capacity_default_window(
    spec: dict,
    request_context: AnalysisRequestContext,
    *,
    latest: int,
    maximum: int,
) -> dict[str, int] | None:
    """The last ``latest`` cycles of ``maximum``, or ``None`` when that may not be the final window.

    Spec 122: a new plot asks for its default window in one request. The client sends the selection's
    recorded maximum, which is the extent it would otherwise use. That extent is final only when no
    Cell can report a different, paired extent (``paired_cycle_max``). Pairing is decided from the
    source plans alone (memoized, no raw rows), so any doubt returns ``None`` and the client keeps
    its two-step behaviour. The returned window never depends on anything the client cannot see.
    A ``maximum`` beyond the last cycle in the source plans (a stale library total) is declined too
    (review 1, F2): adopting it would produce an empty window.
    """
    computation = spec.get("computation", {})
    if latest < 1 or maximum < 1 or analysis_cycle_pairing.enabled(computation):
        return None
    settings = time_capacity_settings(computation)
    if settings["cycles"] or settings["cycle_start"] is None:
        return None
    data_maximum = 0
    for unit in request_context.units:
        cell = unit["cell"]
        versions = request_context.parser_versions_by_cell.get(cell.id)
        files = request_context.files_by_cell.get(cell.id, ())
        if versions is None or any(source.hash not in versions for source in files):
            return None
        plan = time_capacity_path.build_time_capacity_stitch_plan(
            [stitch.CachedSourceRef(source.hash, versions[source.hash]) for source in files]
        )
        # An incomplete cache is reparsed by the compute path, which may then find paired cycles.
        if not plan.complete or analysis_cycle_pairing.needs_cycle_check(plan):
            return None
        # The same per-Cell extent the indexed compute path reports as its navigation maximum.
        data_maximum = max(data_maximum, max((segment.get("cycle_end") or 0 for segment in plan.segments), default=0))
    if maximum > data_maximum:
        return None
    width = min(latest, maximum)
    return {"start": maximum - width + 1, "end": maximum}


def time_capacity_spec_with_window(spec: dict, window: dict[str, int]) -> dict:
    """A copy of ``spec`` whose Time/Capacity cycle range is ``window``."""
    computation = dict(spec.get("computation") or {})
    computation["time_capacity"] = {
        **(computation.get("time_capacity") or {}),
        "cycle_start": int(window["start"]),
        "cycle_end": int(window["end"]),
    }
    return {**spec, "computation": computation}


def time_capacity_origin_cycle(settings: dict) -> int:
    """Resolve the overview origin; refinements retain this same anchor."""
    if settings.get("time_reference") == "test_start":
        return 1
    return min(settings["cycles"]) if settings["cycles"] else int(settings["cycle_start"] or 1)


def _jsonsafe(arr) -> list:
    out = []
    for v in np.asarray(arr, dtype="float64"):
        out.append(None if np.isnan(v) else float(v))
    return out


def _jsonsafe_columns(frame: pd.DataFrame, columns: list[str]) -> dict[str, list]:
    """Project several numeric columns in one conversion while preserving NaN nulls."""

    if not columns:
        return {}
    values = frame.reindex(columns=columns).to_numpy(dtype="float64", copy=False)
    safe = np.where(np.isnan(values), None, values).T.tolist()
    return dict(zip(columns, safe))


def _jsonsafe_plot(arr, digits: int | None) -> list:
    values = np.asarray(arr, dtype="float64")
    if digits is not None:
        values = np.round(values, digits)
    # Bulk conversion avoids a Python/NumPy scalar call for every display point.
    # Preserve infinities (the response encoder handles them) and signed zero.
    if values.ndim == 1:
        missing = np.isnan(values)
        return np.where(missing, None, values).tolist() if missing.any() else values.tolist()
    return [None if np.isnan(value) else float(value) for value in values]


def _jsonsafe_int(arr) -> list:
    values = np.asarray(arr, dtype="float64")
    # int(float) supports integers beyond int64; keep that compatibility path.
    if (values.ndim == 1 and np.isfinite(values).all()
            and (values >= -(2.0 ** 63)).all() and (values < 2.0 ** 63).all()):
        return values.astype("int64").tolist()
    out = []
    for v in values:
        out.append(None if np.isnan(v) else int(v))
    return out


def _textsafe(series: pd.Series) -> list[str | None]:
    out: list[str | None] = []
    for v in series:
        out.append(None if pd.isna(v) else str(v))
    return out


def _phase_from_raw(frame: pd.DataFrame) -> list[str]:
    """Compatibility wrapper for the shared exact phase transform."""

    return time_capacity_derived.phase_from_raw(frame)


def _time_capacity_sort_columns(frame: pd.DataFrame) -> list[str]:
    if "_stitch_order" in frame.columns:
        return ["_stitch_order"]
    # A display-only partial cycle has stitched label zero even at the end of
    # a recording. Its instrument rows must keep their acquisition order.
    if (any(name in frame for name in (*time_capacity_derived.NATIVE_TIME_COLUMNS, "maccor_mode"))
            or ("display_only_cycle" in frame and frame["display_only_cycle"].any())):
        return [column for column in ("segment", "record_index") if column in frame.columns]
    return ["cycle", "segment", "record_index"] if "record_index" in frame.columns else ["cycle", "segment"]


def _continuous_time(frame: pd.DataFrame) -> pd.DataFrame:
    """Make time_s monotonic across Neware step resets (vectorized).

    The raw Time column restarts at 0 at every step boundary (CC→CV, new
    cycle, file boundary). Plotted directly — especially in overlap mode,
    which offsets x per half-cycle — a CV hold re-drew from x=0 as a flat
    line at the cutoff voltage. Each drop adds the pre-drop value as a
    running offset, turning per-step time into cumulative elapsed time."""
    if "_stitch_time_s" in frame.columns:
        return frame.assign(time_s=frame["_stitch_time_s"].to_numpy(dtype=float))
    if "biologic_mb_time_s" in frame.columns:
        ordinary = _continuous_time(frame.drop(columns="biologic_mb_time_s"))
        native = pd.to_numeric(frame["biologic_mb_time_s"], errors="coerce").to_numpy(dtype=float)
        values = ordinary["time_s"].to_numpy(dtype=float).copy()
        present = np.isfinite(native)
        values[present] = native[present]
        return frame.assign(time_s=values)
    if "mpr_elapsed_time_s" in frame.columns:
        from . import exploratory_plotting
        # Preserve native clocks only for exploratory rows. Ordinary sources in
        # the same Cell keep their established step-clock transformation.
        ordinary = _continuous_time(frame.drop(columns="mpr_elapsed_time_s"))
        native = exploratory_plotting.native_time(frame)
        values = ordinary["time_s"].to_numpy(dtype=float).copy()
        present = np.isfinite(native)
        values[present] = native[present]
        return frame.assign(time_s=values)
    if "maccor_mode" in frame.columns:
        frame = frame.assign(time_s=time_capacity_derived.source_clock(frame))
    if "time_s" not in frame.columns or len(frame) < 2:
        return frame
    t = frame["time_s"].to_numpy(dtype="float64")
    d = np.diff(t)
    resets = np.flatnonzero(~np.isnan(d) & (d < 0))
    if len(resets) == 0:
        return frame
    offsets = np.zeros(len(t))
    offsets[resets + 1] = t[resets]
    return frame.assign(time_s=t + np.cumsum(offsets))


def _restore_time_capacity_cycle_times(
    frame: pd.DataFrame, cycle_starts: dict[int, float],
) -> pd.DataFrame:
    """Place selected cycle rows on the canonical timeline, preserving skipped gaps.

    The frame already has continuous time within each selected cycle. Indexed
    first-row coordinates restore its prefix without reading preceding raw rows.
    """
    if frame.empty or "time_s" not in frame.columns:
        return frame
    values = frame["time_s"].to_numpy(dtype="float64")
    first = frame.groupby("cycle", sort=False)["time_s"].transform("first").to_numpy(dtype="float64")
    expected = frame["cycle"].map(cycle_starts).to_numpy(dtype="float64")
    restored = np.where(np.isfinite(expected), values + expected - first, values)
    if "mpr_elapsed_time_s" in frame.columns:
        from . import exploratory_plotting
        native = exploratory_plotting.native_time(frame)
        present = np.isfinite(native)
        restored[present] = native[present]
    if "biologic_mb_time_s" in frame.columns:
        native = pd.to_numeric(frame["biologic_mb_time_s"], errors="coerce").to_numpy(dtype=float)
        restored[np.isfinite(native)] = native[np.isfinite(native)]
    return frame.assign(time_s=restored)


def _time_capacity_display_cycle_origins(
    raw: pd.DataFrame,
    display_x: np.ndarray,
) -> dict[int, float]:
    """Return exact first display coordinates for each selected cycle.

    The map is computed from the full exact transformed rows, before compact
    downsampling.  Refinement can therefore carry the coordinate of a late
    cycle without treating an arbitrary retained envelope point as its
    origin or replaying the preceding raw rows.
    """

    if "cycle" not in raw.columns:
        return {}
    values = np.asarray(display_x, dtype="float64")
    if values.ndim != 1 or len(values) != len(raw):
        return {}
    cycles = raw["cycle"].to_numpy()
    origins: dict[int, float] = {}
    for index in np.flatnonzero(np.isfinite(values)):
        candidate = cycles[index]
        try:
            numeric = float(candidate)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(numeric) or not numeric.is_integer():
            continue
        cycle = int(numeric)
        if cycle not in origins:
            origins[cycle] = float(values[index])
    return origins


def _time_capacity_display_x(
    raw: pd.DataFrame,
    phases: list[str],
    capacity: np.ndarray | None,
    capacity_g: np.ndarray | None,
    capacity_area: np.ndarray | None,
    settings: dict,
    *,
    origin_cycle_start: int | None = None,
    origin_time_s: float | None = None,
    origin_capacity: float | None = None,
) -> np.ndarray:
    factor = time_capacity_derived.SECONDS_PER_PLOT_TIME_UNIT.get(settings.get("time_unit"), 1.0)
    if settings["x_axis"] == "capacity_mah_g":
        values = capacity_g.copy() if capacity_g is not None else np.full(len(raw), np.nan)
    elif settings["x_axis"] == "capacity_mah_cm2":
        values = capacity_area.copy() if capacity_area is not None else np.full(len(raw), np.nan)
    elif settings["x_axis"] == "capacity_mah":
        values = capacity.copy() if capacity is not None else np.full(len(raw), np.nan)
    else:
        values = (
            raw["time_s"].to_numpy(dtype="float64") / factor
            if "time_s" in raw.columns
            else np.full(len(raw), np.nan)
        )
    capacity_axis = settings["x_axis"] in {
        "capacity_mah",
        "capacity_mah_g",
        "capacity_mah_cm2",
    }
    if settings["display_mode"] != "consecutive":
        return time_capacity_derived.half_cycle_overlap(
            raw, phases, values, mirror=settings["display_mode"] == "overlap_mirror",
        )
    native = None
    if not capacity_axis and "mpr_elapsed_time_s" in raw.columns:
        from . import exploratory_plotting
        native = exploratory_plotting.native_time(raw) / factor
    if not capacity_axis and "biologic_mb_time_s" in raw.columns:
        mb_native = pd.to_numeric(raw["biologic_mb_time_s"], errors="coerce").to_numpy(dtype=float) / factor
        native = mb_native if native is None else np.where(np.isfinite(mb_native), mb_native, native)
    if capacity_axis and settings.get("view") == "voltage_current":
        return time_capacity_derived.consecutive_capacity_display(
            values, time_capacity_derived.capacity_phases(raw, phases),
            reset_ids=(raw["cycle"].to_numpy() if "cycle" in raw.columns else None),
            initial_offset=origin_capacity if origin_capacity is not None else 0.0,
            capacity_verified=raw.get("capacity_verified"),
        )
    if origin_time_s is not None:
        output = values - float(origin_time_s) / factor
    else:
        finite_mask = np.isfinite(values)
        if origin_cycle_start is not None and "cycle" in raw.columns:
            finite_mask &= raw["cycle"].to_numpy() >= int(origin_cycle_start)
        finite = np.flatnonzero(finite_mask)
        output = values - values[finite[0]] if len(finite) else values.copy()
    if native is not None and "_stitch_time_s" not in raw:
        present = np.isfinite(native)
        output[present] = native[present]
    return output


def time_capacity_display_budget(
    configured_max: int,
    viewport_width: int,
    visible_cell_count: int,
) -> int:
    """Return the deterministic interactive point budget for one Cell.

    The budget is display-only. Full-resolution and non-compact responses
    bypass it entirely. Keeping the rule here gives the serial and process
    implementations one shared production contract.
    """

    ceiling = max(100, int(configured_max))
    width = max(320, min(10000, int(viewport_width or 1200)))
    visible = max(1, int(visible_cell_count))
    candidate = int((2 * width * 6) // visible)
    return min(ceiling, max(800, candidate))


def _phase_capacity(frame: pd.DataFrame, phases: list[str]) -> np.ndarray:
    """Compatibility wrapper for the shared exact capacity transform."""

    return time_capacity_derived.phase_capacity(frame, phases)


def _record_transform_profile(
    diagnostics: dict[str, Any] | None,
    name: str,
    *,
    input_rows: int,
    output_rows: int,
    consumed_by: tuple[str, ...],
) -> None:
    """Record safe row/dependency facts for the opt-in 050.5 profiler."""

    if diagnostics is None:
        return
    diagnostics.setdefault("transform_profile", {})[name] = {
        "input_rows": int(input_rows),
        "output_rows": int(output_rows),
        "consumed_by": list(consumed_by),
    }


def _aligned_prepared_transform_values(
    raw: pd.DataFrame,
    prepared: pd.DataFrame,
    *,
    need_capacity: bool,
) -> tuple[list[str], np.ndarray | None] | None:
    """Validate prepared identity/order and return exact phase/capacity values."""

    if "mpr_elapsed_time_s" in raw.columns:
        from . import exploratory_plotting
        if np.isfinite(exploratory_plotting.native_time(raw)).any():
            # Scientific-cycle sidecars sort by cycle. Exploratory rows retain
            # acquisition order and must use the exact transform on that order.
            return None

    identity_columns = (
        "source_hash",
        "segment",
        "source_cycle",
        "record_index",
        "cycle",
    )
    if len(raw) != len(prepared) or any(
        column not in raw.columns or column not in prepared.columns
        for column in identity_columns
    ):
        return None
    sort_columns = [
        column
        for column in _time_capacity_sort_columns(raw)
        if column in raw.columns and column in prepared.columns
    ]
    if not sort_columns:
        return None
    left = raw.sort_values(sort_columns, kind="stable").reset_index(drop=True)
    right = prepared.sort_values(sort_columns, kind="stable").reset_index(drop=True)
    for column in identity_columns:
        left_values = left[column]
        right_values = right[column]
        if column in {"source_hash"}:
            if left_values.astype(str).tolist() != right_values.astype(str).tolist():
                return None
            continue
        left_numeric = pd.to_numeric(left_values, errors="coerce").to_numpy(dtype="float64")
        right_numeric = pd.to_numeric(right_values, errors="coerce").to_numpy(dtype="float64")
        if not np.array_equal(left_numeric, right_numeric, equal_nan=True):
            return None

    phases = time_capacity_derived.decode_phases(right["phase_code"].to_numpy())
    if phases is None:
        return None
    capacity: np.ndarray | None = None
    if need_capacity:
        if "phase_capacity_mah" not in right.columns:
            return None
        try:
            capacity = right["phase_capacity_mah"].to_numpy(dtype="float64")
        except (TypeError, ValueError):
            return None
    return phases, capacity


def _derivative_curve(
    frame: pd.DataFrame,
    phases: list[str],
    capacity_mah: np.ndarray,
    capacity_mah_g: np.ndarray,
    settings: dict,
    diagnostics: dict[str, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return x/y arrays for ICA (dQ/dV) or DVA (dV/dQ)."""
    n = len(frame)
    x_out = np.full(n, np.nan)
    y_out = np.full(n, np.nan)
    mode = settings.get("view")
    if mode not in {"dqdv", "dvdq"} or "voltage_v" not in frame.columns:
        return x_out, y_out
    capacity = capacity_mah_g if settings.get("derivative_specific") else capacity_mah
    voltage = frame["voltage_v"].to_numpy(dtype="float64")
    cycles = frame["cycle"].to_numpy() if "cycle" in frame.columns else np.zeros(n)
    segments = frame["segment"].to_numpy() if "segment" in frame.columns else np.zeros(n)
    phase_arr = np.asarray(phases)
    window = int(settings.get("smoothing_window") or 1)
    if window % 2 == 0:
        window += 1
    selected_phase = settings.get("derivative_phase") or "both"
    derivative_profile: dict[str, Any] | None = None
    if diagnostics is not None:
        derivative_profile = {
            "input_rows": n,
            "segments_processed": 0,
            "eligible_segments": 0,
            "finite_input_rows": 0,
            "output_finite_rows": 0,
            "output_segments": 0,
            "phase_rows": {"charge": 0, "discharge": 0, "rest": 0},
        }
        diagnostics["derivative_profile"] = derivative_profile

    if "status" in frame.columns:
        with time_capacity_path.timed_stage(diagnostics, "derivative_status_classification"):
            explicit_cv_only = calc.status_matches(frame["status"], "cv") & ~calc.status_matches(
                frame["status"], "cccv"
            )
    else:
        explicit_cv_only = np.zeros(n, dtype=bool)

    with time_capacity_path.timed_stage(diagnostics, "derivative_segment_scan"):
        if n:
            changed = (
                (cycles[1:] != cycles[:-1])
                | (segments[1:] != segments[:-1])
                | (phase_arr[1:] != phase_arr[:-1])
            )
            if ("mpr_acquisition_segment" in frame or "acquisition_segment" in frame):
                from . import exploratory_plotting
                breaks = exploratory_plotting.break_before(frame)
                changed[np.asarray(breaks, dtype=int) - 1] = True
            starts = np.concatenate((np.array([0], dtype=int), np.flatnonzero(changed) + 1))
            ends = np.concatenate((starts[1:], np.array([n], dtype=int)))
        else:
            starts = np.empty(0, dtype=int)
            ends = np.empty(0, dtype=int)

    for start, end in zip(starts.tolist(), ends.tolist()):
        phase = phase_arr[start]
        if derivative_profile is not None:
            derivative_profile["segments_processed"] += 1
            phase_rows = derivative_profile["phase_rows"]
            phase_rows[phase] = phase_rows.get(phase, 0) + end - start
        eligible = phase in {"charge", "discharge"} and (
            selected_phase == "both" or selected_phase == phase
        )
        if eligible:
            if derivative_profile is not None:
                derivative_profile["eligible_segments"] += 1
            with time_capacity_path.timed_stage(diagnostics, "derivative_segment_prepare"):
                q = capacity[start:end]
                v = voltage[start:end]
                finite = np.isfinite(q) & np.isfinite(v)
                finite_count = int(finite.sum())
            if finite_count >= 2:
                if derivative_profile is not None:
                    derivative_profile["finite_input_rows"] += finite_count
                min_periods = min(window, 3, finite_count)
                with time_capacity_path.timed_stage(diagnostics, "derivative_rolling"):
                    q_s = pd.Series(q).rolling(window, center=True, min_periods=min_periods).mean().to_numpy()
                    v_s = pd.Series(v).rolling(window, center=True, min_periods=min_periods).mean().to_numpy()
                with time_capacity_path.timed_stage(diagnostics, "derivative_gradient"):
                    dq = np.gradient(q_s)
                    dv = np.gradient(v_s)
                with time_capacity_path.timed_stage(diagnostics, "derivative_ratio_filter"):
                    with np.errstate(divide="ignore", invalid="ignore"):
                        derivative = np.divide(dq, dv) if mode == "dqdv" else np.divide(dv, dq)
                    denominator = dv if mode == "dqdv" else dq
                    derivative[np.abs(denominator) < 1e-10] = np.nan
                    derivative[~np.isfinite(derivative)] = np.nan
                with time_capacity_path.timed_stage(diagnostics, "derivative_postprocess"):
                    # Explicit CV-only steps have dV ~= 0 by design and therefore
                    # no finite ICA/DVA interpretation. Combined CCCV steps cannot
                    # be split from status alone, so reject values far beyond the
                    # local Q/V scale rather than allowing a near-zero denominator
                    # to dominate the plot axis.
                    derivative[explicit_cv_only[start:end]] = np.nan
                    q_finite = q_s[np.isfinite(q_s)]
                    v_finite = v_s[np.isfinite(v_s)]
                    if len(q_finite) >= 2 and len(v_finite) >= 2:
                        q_span = float(np.nanpercentile(q_finite, 95) - np.nanpercentile(q_finite, 5))
                        v_span = float(np.nanpercentile(v_finite, 95) - np.nanpercentile(v_finite, 5))
                        scale = q_span / max(v_span, 1e-9) if mode == "dqdv" else v_span / max(q_span, 1e-9)
                        if scale > 0 and np.isfinite(scale):
                            derivative[np.abs(derivative) > scale * 50.0] = np.nan
                    if phase == "discharge" and settings.get("derivative_absolute_discharge", True):
                        derivative = np.abs(derivative)
                    x_values = v_s if mode == "dqdv" else q_s
                    x_out[start:end] = x_values
                    y_out[start:end] = derivative
                    if derivative_profile is not None:
                        output_finite = int(np.isfinite(derivative).sum())
                        derivative_profile["output_finite_rows"] += output_finite
                        if output_finite:
                            derivative_profile["output_segments"] += 1
    return x_out, y_out


def _linfit_slope(x: np.ndarray, y: np.ndarray) -> float | None:
    ok = ~np.isnan(y)
    if ok.sum() < 3:
        return None
    slope = np.polyfit(x[ok], y[ok], 1)[0]
    return float(slope)


def cell_metrics(
    unfiltered: pd.DataFrame, filtered: pd.DataFrame, computation: dict, retention_ref: float
) -> dict:
    """Summary metrics for one cell.

    Windows: first-cycle CE and the retention reference come from the full
    record; means and fade fits use the filtered cycle range; steady-state
    means additionally skip the configured formation cycles."""
    m: dict[str, float | int | None] = {}
    if filtered.empty:
        return {"n_cycles": 0}

    x = filtered["cycle"].to_numpy(dtype="float64")
    formation = int(computation.get("formation_cycles") or 0)
    steady_mask = x > formation

    def numeric_column(frame: pd.DataFrame, col: str, mask: np.ndarray | None = None) -> np.ndarray | None:
        vals = frame.get(col)
        if vals is None:
            return None
        values = vals.to_numpy(dtype="float64", copy=False)
        return values if mask is None else values[mask]

    def fmean(frame: pd.DataFrame, col: str, mask: np.ndarray | None = None) -> float | None:
        values = numeric_column(frame, col, mask)
        if values is None or not len(values):
            return None
        valid = ~np.isnan(values)
        if not valid.any():
            return None
        v = float(values[valid].mean())
        return None if np.isnan(v) else v

    def fmedian(frame: pd.DataFrame, col: str, mask: np.ndarray | None = None) -> float | None:
        values = numeric_column(frame, col, mask)
        if values is None or not len(values):
            return None
        valid = values[~np.isnan(values)]
        if not len(valid):
            return None
        return fval(np.median(valid))

    def fmax(frame: pd.DataFrame, col: str) -> float | None:
        values = numeric_column(frame, col)
        if values is None or not len(values):
            return None
        valid = values[~np.isnan(values)]
        if not len(valid):
            return None
        return fval(valid.max())

    def first_cycle_index(frame: pd.DataFrame) -> int | None:
        values = numeric_column(frame, "cycle")
        if values is None:
            return None
        valid = ~np.isnan(values)
        if not valid.any():
            return None
        indexes = np.flatnonzero(valid)
        return int(indexes[np.argmin(values[valid])])

    def last_cycle_index(frame: pd.DataFrame) -> int | None:
        values = numeric_column(frame, "cycle")
        if values is None:
            return None
        valid = ~np.isnan(values)
        if not valid.any():
            return None
        indexes = np.flatnonzero(valid)
        return int(indexes[np.argmax(values[valid])])

    def fval(v) -> float | None:
        v = float(v)
        return None if np.isnan(v) else v

    m["n_cycles"] = int(len(filtered))
    m["max_discharge_capacity_mah"] = fmax(filtered, "discharge_capacity_mah")
    m["mean_discharge_capacity_mah"] = fmean(filtered, "discharge_capacity_mah")

    first_index = first_cycle_index(unfiltered)
    m["first_cycle_ce_pct"] = (
        fval(unfiltered["coulombic_efficiency_pct"].iloc[first_index])
        if first_index is not None
        else None
    )
    m["mean_ce_pct"] = fmean(filtered, "coulombic_efficiency_pct", steady_mask)
    m["mean_ee_pct"] = fmean(filtered, "energy_efficiency_pct", steady_mask)
    m["mean_ve_pct"] = fmean(filtered, "voltaic_efficiency_pct", steady_mask)

    last_index = last_cycle_index(filtered)
    if last_index is None:
        m["last_cycle"] = None
        m["retention_last_pct"] = None
    else:
        m["last_cycle"] = int(filtered["cycle"].iloc[last_index])
        m["retention_last_pct"] = fval(filtered["capacity_retention_pct"].iloc[last_index])

    # fade rates: linear fit over the filtered range (loss reported positive)
    for col, key in (
        ("discharge_capacity_mah", "discharge_loss_mah_per_cycle"),
        ("charge_capacity_mah", "charge_loss_mah_per_cycle"),
    ):
        slope = _linfit_slope(x, filtered[col].to_numpy(dtype="float64"))
        m[key] = None if slope is None else -slope
    if m["discharge_loss_mah_per_cycle"] is not None and retention_ref and not np.isnan(retention_ref):
        m["discharge_loss_pct_per_cycle"] = m["discharge_loss_mah_per_cycle"] / retention_ref * 100.0
    else:
        m["discharge_loss_pct_per_cycle"] = None

    # cycles to 80% SoH — sustained: the first cycle after which retention
    # never recovers above 80% (transient dips from rate/check cycles don't
    # count). Only if actually reached, never extrapolated.
    ret = filtered["capacity_retention_pct"].to_numpy(dtype="float64")
    above = np.flatnonzero(~np.isnan(ret) & (ret >= 80.0))
    if len(above) == 0:
        valid = np.flatnonzero(~np.isnan(ret))
        m["cycles_to_80_pct"] = int(filtered["cycle"].iloc[valid[0]]) if len(valid) else None
    else:
        tail = ret[above[-1] + 1 :]
        crossing = np.flatnonzero(~np.isnan(tail) & (tail < 80.0))
        m["cycles_to_80_pct"] = (
            int(filtered["cycle"].iloc[above[-1] + 1 + crossing[0]]) if len(crossing) else None
        )

    # time metrics (NaN-safe: columns are all-NaN on pre-1.2.0 caches)
    dur = unfiltered.get("cycle_duration_h")
    duration_values = dur.to_numpy(dtype="float64", copy=False) if dur is not None else None
    if duration_values is not None and (~np.isnan(duration_values)).any():
        m["total_duration_h"] = fval(duration_values[~np.isnan(duration_values)].sum())
    else:
        m["total_duration_h"] = None
    m["mean_cycle_duration_h"] = fmean(filtered, "cycle_duration_h", steady_mask)
    m["mean_charge_time_h"] = fmean(filtered, "charge_time_h", steady_mask)
    m["mean_discharge_time_h"] = fmean(filtered, "discharge_time_h", steady_mask)
    cv_reached = filtered.get("cv_reached")
    if cv_reached is not None:
        reached_values = cv_reached.to_numpy(dtype="float64", copy=False)
        reached = np.where(np.isnan(reached_values), 0.0, reached_values) > 0
        m["cv_reached_cycles"] = int(reached.sum())
        m["cv_reached_pct"] = float(reached.mean() * 100.0) if len(reached) else None
        events = filtered.get("cv_charge_event_count")
        if events is not None:
            event_values = events.to_numpy(dtype="float64", copy=False)
            m["cv_charge_event_count"] = int(np.where(np.isnan(event_values), 0.0, event_values).sum())
        else:
            m["cv_charge_event_count"] = int(reached.sum())
        m["mean_cv_charge_time_h"] = fmean(filtered, "cv_charge_time_h", reached)
        m["median_cv_charge_time_h"] = fmedian(filtered, "cv_charge_time_h", reached)
        m["mean_cv_charge_capacity_mah"] = fmean(filtered, "cv_charge_capacity_mah", reached)
        m["median_cv_charge_capacity_mah"] = fmedian(filtered, "cv_charge_capacity_mah", reached)
        m["mean_cv_charge_fraction_pct"] = fmean(filtered, "cv_charge_fraction_pct", reached)
    return m


def aggregate_metrics(rows: list[dict]) -> dict:
    """mean ± SD across member cells for every numeric metric."""
    out: dict[str, dict | int] = {"n_members": len(rows)}
    keys = {k for r in rows for k in r if isinstance(r.get(k), (int, float))}
    for k in sorted(keys):
        vals = np.array([r[k] for r in rows if isinstance(r.get(k), (int, float))], dtype="float64")
        if len(vals) == 0:
            continue
        out[k] = {
            "mean": float(np.mean(vals)),
            "sd": float(np.std(vals, ddof=1)) if len(vals) > 1 else None,
            "n": int(len(vals)),
        }
    return out


# ------------------------------------------------------------ aggregation


DISPERSIONS = ("std", "sem", "minmax", "percentile")


def aggregate_series(members: list[dict], quantity_cols: list[str], aggregation: dict, cumulative_members: list[dict] | None = None) -> dict:
    """Replicate mean ± band per cycle index for every quantity, over member
    cells minus exclusions. n(cycle) is tracked per quantity; the band is
    only emitted where n >= min_n_for_band. A rendering — never stored."""
    dispersion = aggregation.get("dispersion") or "std"
    min_n = int(aggregation.get("min_n_for_band") or 2)

    frames = [
        pd.DataFrame({"cycle": m["x"], **{f"{c}__{i}": m["quantities"][c] for c in quantity_cols}})
        .set_index("cycle")
        for i, m in enumerate(members)
    ]
    wide = pd.concat(frames, axis=1).sort_index()
    x = [int(c) for c in wide.index]

    result: dict[str, dict] = {}
    n_overall = np.zeros(len(wide), dtype="int64")
    for col in quantity_cols:
        full_prefix_complete = None
        if cumulative_members is not None and col in cycle_throughput.STRICT_COLUMNS:
            full = pd.concat([
                pd.Series(m["quantities"][col], index=pd.Index(m["x"], name="cycle"), name=i, dtype=float)
                for i, m in enumerate(cumulative_members)
            ], axis=1).sort_index()
            complete_prefix = np.logical_and.accumulate(full.notna().all(axis=1).to_numpy())
            full_prefix_complete = pd.Series(complete_prefix, index=full.index).reindex(wide.index, fill_value=False).to_numpy()
            vals = full.reindex(wide.index).to_numpy(dtype=float)
        else:
            vals = wide[[f"{col}__{i}" for i in range(len(members))]].to_numpy(dtype="float64")
        n = (~np.isnan(vals)).sum(axis=1)
        n_overall = np.maximum(n_overall, n)
        with np.errstate(invalid="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            mean = np.nanmean(vals, axis=1)
            if dispersion == "sem":
                sd = np.nanstd(vals, axis=1, ddof=1)
                half = sd / np.sqrt(np.maximum(n, 1))
                lo, hi = mean - half, mean + half
            elif dispersion == "minmax":
                lo, hi = np.nanmin(vals, axis=1), np.nanmax(vals, axis=1)
            elif dispersion == "percentile":
                lo, hi = np.nanpercentile(vals, 10, axis=1), np.nanpercentile(vals, 90, axis=1)
            else:
                sd = np.nanstd(vals, axis=1, ddof=1)
                lo, hi = mean - sd, mean + sd
        band_ok = n >= min_n
        if col in cycle_throughput.STRICT_COLUMNS:
            # Fixed included cohort: never average around an unknown member.
            complete = np.logical_and.accumulate(n == len(members))
            if full_prefix_complete is not None:
                complete &= full_prefix_complete
            mean = np.where(complete, mean, np.nan)
            band_ok &= complete
        result[col] = {
            "mean": _jsonsafe(mean),
            "band_low": _jsonsafe(np.where(band_ok, lo, np.nan)),
            "band_high": _jsonsafe(np.where(band_ok, hi, np.nan)),
            "n": [int(v) for v in n],
        }
    return {"x": x, "quantities": result, "max_n": int(n_overall.max()) if len(n_overall) else 0,
            "dispersion": dispersion, "min_n_for_band": min_n}


# ------------------------------------------------------------- computation


def refresh_availability_badges(
    db: Session,
    spec: dict,
    result: dict,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> None:
    """Replace source-availability badges on a cached result with fresh ones.

    Availability is deliberately not part of the cache key (transient
    offline/changed flips do not change the Parquet the numbers came from),
    so a cached result may carry badges from another availability state.
    This rebuilds the two availability badge kinds from the database status
    fields only — no disk probing on the hot path; the source-check jobs and
    fresh computes keep ``location_status`` current.
    """
    availability_kinds = {"source_offline", "source_changed", "exploratory_mpr"}
    kept = [
        badge
        for badge in (result.get("badges") or [])
        if badge.get("kind") not in availability_kinds
    ]
    result["badges"] = kept + availability_badges(
        db,
        spec,
        request_context=request_context,
    )


AVAILABILITY_BADGE_KINDS = {"source_offline", "source_changed", "exploratory_mpr"}


def _source_offline_badge(cell, source) -> dict:
    """The badge for a source file that is not at its last known path.

    ``path`` feeds the analysis header's notice (Spec 131 B); the MCP badge
    view keeps only names, never a path.
    """
    return {
        "kind": "source_offline",
        "cell_id": cell.id,
        "cell_name": cell.name,
        "file": source.filename,
        "path": source.path,
        "detail": "Source file not found at its last known location. Plots use the "
        "saved data, which is unchanged.",
    }


# Spec 131 review round 9 (M2): the request-path source check never waits long
# on a network share. A network source already marked offline is not stat'ed
# (it stays offline until a source check); the other network sources are
# stat'ed together on a small pool, and the waiting is bounded per request.
# A source not answered in time keeps its stored status and badge. Local paths
# are stat'ed inline as before.
SOURCE_STAT_BUDGET_SECONDS = 2.0
SOURCE_STAT_WORKERS = 4
_STAT_UNANSWERED = object()


class SourceStatBudget:
    """The time one request may spend waiting on network source stats, shared by every Cell."""

    def __init__(self, seconds: float | None = None) -> None:
        self.remaining = SOURCE_STAT_BUDGET_SECONDS if seconds is None else float(seconds)


def _bounded_source_stats(files, budget: SourceStatBudget) -> list[Any]:
    """Each source's stat, ``None`` when it can't be found, or ``_STAT_UNANSWERED``."""
    from concurrent.futures import ThreadPoolExecutor, wait as wait_futures

    from . import network_paths

    results: list[Any] = [_STAT_UNANSWERED] * len(files)
    remote: list[int] = []
    for index, f in enumerate(files):
        if network_paths.is_network_path(f.path):
            if f.location_status != "offline":
                remote.append(index)
            continue
        results[index] = source_location.stat_or_none(f.path)
    if not remote or budget.remaining <= 0:
        return results
    pool = ThreadPoolExecutor(
        max_workers=min(SOURCE_STAT_WORKERS, len(remote)), thread_name_prefix="source-stat",
    )
    try:
        futures = {pool.submit(source_location.stat_or_none, files[index].path): index for index in remote}
        started = perf_counter()
        done, _pending = wait_futures(futures, timeout=budget.remaining)
        budget.remaining = max(0.0, budget.remaining - (perf_counter() - started))
        for future in done:
            results[futures[future]] = future.result()
    finally:
        # A stat stuck on an unreachable share is left to finish on its own.
        pool.shutdown(wait=False, cancel_futures=True)
    return results


def source_status_badges(
    db: Session, cell, files, budget: SourceStatBudget | None = None,
) -> tuple[list[dict], set[str]]:
    """Check each source's file and return its availability badges.

    Needs the owner's session and its real source rows (with their paths): a
    file that can't be found is marked offline, and an offline mark whose file
    is back with its registered stat is cleared (Spec 131 B). Returns the
    badges and the hashes of the sources that can't be found. Review round 9
    (M2): network stats are bounded by ``budget``; an unanswered source keeps
    its stored status.
    """
    badges: list[dict] = []
    offline: set[str] = set()
    files = list(files)
    stats = _bounded_source_stats(files, budget if budget is not None else SourceStatBudget())
    for f, source_stat in zip(files, stats):
        if source_stat is _STAT_UNANSWERED:
            # Not answered in time (or a network source already offline): the
            # stored status stands, with its badge.
            if f.location_status == "offline":
                badges.append(_source_offline_badge(cell, f))
                offline.add(f.hash)
            elif f.location_status == "changed":
                badges.append(_source_changed_badge(cell, f))
            continue
        if source_stat is None:
            if f.location_status != "offline":
                source_location.set_location_status(f, "offline")
                db.commit()
            badges.append(_source_offline_badge(cell, f))
            offline.add(f.hash)
            continue
        if (
            f.location_status == "offline"
            and source_location.stat_matches_registered(f, source_stat)
        ):
            # Spec 131 B: the file is reachable again, so the stale mark
            # goes. "changed" and "changing" are a source check's
            # findings and stay until a check or an update clears them.
            # Review round 2 (M1): only when its stat is the registered
            # file's; otherwise a hashing source check decides.
            f.location_status = "online"
            db.commit()
        if f.location_status == "offline":
            # Found again but not yet confirmed to be the registered file:
            # the notice stays, as in cached views, until a source check.
            badges.append(_source_offline_badge(cell, f))
            offline.add(f.hash)
            continue
        if f.location_status == "changed":
            badges.append(_source_changed_badge(cell, f))
    return badges, offline


def _source_changed_badge(cell, source) -> dict:
    return {"kind": "source_changed", "cell_id": cell.id, "cell_name": cell.name,
            "file": source.filename,
            "detail": "Source data changed since computed. Showing cached result — "
            "recompute explicitly to update."}


def apply_source_status(db: Session, request_context: Any, result: dict) -> None:
    """Owner-side source check for a Cycles result merged from family workers.

    Review round 8 (H1): workers hold path-less copies of the sources and
    never check them, so the owner runs the same check and offline→online
    rule as the serial path and adds the same badges.
    """
    badges = [
        badge for badge in (result.get("badges") or [])
        if badge.get("kind") not in {"source_offline", "source_changed"}
    ]
    seen: set[int] = set()
    budget = SourceStatBudget()
    for unit in request_context.units:
        cell = unit["cell"]
        if cell.id in seen:
            continue
        seen.add(cell.id)
        status, _offline = source_status_badges(
            db, cell, list(request_context.files_by_cell[cell.id]), budget,
        )
        badges.extend(status)
    result["badges"] = badges


def availability_badges(
    db: Session,
    spec: dict,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> list[dict]:
    """Build source-availability badges from current database status.

    Split out from :func:`refresh_availability_badges` so a cached response can
    be served without parsing its payload: the badges are the only part of a
    cached result that must not be reused as stored.
    """
    fresh: list[dict] = []
    if request_context is None:
        units, _missing = resolve_selection(db, spec)
        preload_cell_sources(db, [unit["cell"] for unit in units])
    else:
        units = list(request_context.units)
    for unit in units:
        cell = unit["cell"]
        files = (
            list(request_context.files_by_cell[cell.id])
            if request_context is not None
            else cell_ordered_hashes(db, cell)[1]
        )
        for f in files:
            if str(f.ext or "").lower().lstrip(".") == "mpr":
                interpretation = parsing.source_interpretation(f)
                source_warnings = parsing.source_interpretation_warnings(f)
                recorded = cache.load_parser_warnings(f.hash, f.parser_version or current_parser_identity(f))
                source_warnings = list({(w.get("code"), w.get("message")): w for w in [*source_warnings, *recorded] if isinstance(w, dict) and w.get("message")}.values())
                if interpretation in {"exploratory", "pending"} or source_warnings:
                    detail = ("Cycle identity is unverified. Capacity, energy, efficiency and FEC are unavailable for this source."
                        if interpretation == "exploratory" else "Scientific interpretation is pending; cycle-based results are not yet available for this source."
                        if interpretation == "pending" else " ".join(w["message"] for w in source_warnings))
                    fresh.append({"kind": "exploratory_mpr", "cell_id": cell.id, "cell_name": cell.name,
                        "source_id": f.id, "file": f.filename, "exploratory": interpretation == "exploratory",
                        "scientific_interpretation": interpretation, "detail": detail,
                        "limitations": source_warnings})
            if f.location_status == "offline":
                fresh.append(_source_offline_badge(cell, f))
            elif f.location_status == "changed":
                fresh.append(
                    {"kind": "source_changed", "cell_id": cell.id, "cell_name": cell.name,
                     "file": f.filename,
                     "detail": "Source data changed since computed. Showing cached result — "
                     "recompute explicitly to update."})
    return fresh


def compute(
    db: Session,
    spec: dict,
    provenance: dict | None,
    use_current_versions: bool = False,
    progress: ProgressCallback | None = None,
    *,
    profiling: dict[str, Any] | None = None,
    request_context: Any = None,
) -> dict:
    ensure_canonical_cycling_available(
        db,
        spec,
        request_context=request_context,
    )
    compute_setup_started = _cycles_profile_started(profiling)
    calc_version = CALC_VERSION
    if provenance and not use_current_versions:
        calc_version = provenance.get("calc_version") or calc_version

    computation = spec.get("computation", {})
    aggregation = spec.get("aggregation", {})
    selection = spec.get("selection", {})
    exclusions = selection.get("exclusions", [])
    hidden_group_ids = set(selection.get("hidden_replicate_group_ids", []))
    _cycles_profile_finished(profiling, "cycles_compute_setup", compute_setup_started)
    if request_context is None:
        units, missing_refs = resolve_selection(db, spec)
    else:
        units = list(request_context.units)
        missing_refs = list(request_context.missing_refs)
    protocol_setup_started = _cycles_profile_started(profiling)
    protocol_context, protocol_badges = _protocol_filter_context(spec)

    quantity_cols = [col for col, _ in ALL_QUANTITIES.values()]
    cell_series: list[dict] = []
    cumulative_series: list[dict] = []
    sources: list[dict] = []
    badges: list[dict] = list(protocol_badges)
    all_pinned_versions: list[str] = []
    all_current_versions: list[str] = []

    from . import scanner  # local import to avoid a module cycle

    calc_at_current = calc_version == CALC_VERSION

    total_units = len(units)
    # Review round 9 (M2): one bounded wait on network source stats per request,
    # as in the family-worker path (apply_source_status).
    stat_budget = SourceStatBudget()
    _cycles_profile_finished(
        profiling,
        "cycles_protocol_and_output_setup",
        protocol_setup_started,
    )
    for unit_index, unit in enumerate(units, start=1):
        cell: Cell = unit["cell"]
        if progress:
            progress(unit_index - 1, total_units, cell.name, "Reading cached cycle data")
        if request_context is None:
            hashes, files = cell_ordered_hashes(db, cell)
            source_versions = resolve_source_parser_versions(
                files, provenance, cell.id, use_current_versions
            )
        else:
            hashes = list(request_context.hashes_by_cell[cell.id])
            files = list(request_context.files_by_cell[cell.id])
            source_versions = request_context.parser_versions_by_cell[cell.id]
        source_bookkeeping_started = _cycles_profile_started(profiling)
        refs = [stitch.CachedSourceRef(f.hash, source_versions[f.hash]) for f in files]
        all_pinned_versions.extend(source_versions[f.hash] for f in files)
        all_current_versions.extend(current_parser_identity(f) for f in files)
        # stale/newer-parser detection compares source-by-source (Spec
        # 040.3): a newer adapter revision for ONE format must not report as
        # "newer available" for a cell whose sources are a different format
        # already at their own current identity.
        for f in files:
            current_identity = current_parser_identity(f)
            if source_versions[f.hash] != current_identity:
                badges.append(
                    {
                        "kind": "newer_parser",
                        "cell_id": cell.id,
                        "cell_name": cell.name,
                        "file": f.filename,
                        "detail": (
                            f"{f.filename} computed with parser {source_versions[f.hash]}; "
                            f"{current_identity} available — recompute?"
                        ),
                    }
                )
        # caches are regenerable from source at any time — but only for a
        # source whose pinned identity IS its current identity; a render
        # pinned to an older identity uses whatever cache exists at that
        # identity and never reparses the current source under it (Spec
        # 040.3: pinned historical caches must not be silently relabeled).
        reparsed = False
        # Review round 8 (L1): sources whose missing cache could not be
        # rebuilt because they are online only or can't be found.
        online_only_hashes: set[str] = set()
        unreadable_hashes: set[str] = set()
        if calc_at_current:
            for f, ref in zip(files, refs):
                if (
                    ref.parser_version == current_parser_identity(f)
                    and not cache.has_cycles(f.hash, ref.parser_version, calc_version)
                    and not cache.raw_path(f.hash, ref.parser_version).exists()
                ):
                    if _reparse_or_record_unreadable(
                        f, cell, badges, online_only_hashes, unreadable_hashes
                    ):
                        if db is not None:
                            scanner.parse_file(db, f)
                        reparsed = True

        _cycles_profile_finished(
            profiling,
            "cycles_source_bookkeeping",
            source_bookkeeping_started,
        )
        paired_raw = None
        mixed_runs = None
        explicit_pairing = analysis_cycle_pairing.enabled(computation)
        charge_first = computation.get("cycle_pairing") == "charge_discharge"
        if not explicit_pairing:
            stitched, segments, missing = stitch.stitch_cycles(refs, calc_version)
            missing_cycles, initial_discharge, mixed_runs = analysis_cycle_pairing.standard_fallback(
                refs, stitched, segments, missing
            )
            if mixed_runs is not None:
                programmed = stitched
                stitched, segments, paired_raw = mixed_runs.cycles, mixed_runs.segments, mixed_runs.raw
                badges.append({"kind": "cycles_detected", "cell_id": cell.id,
                               "cell_name": cell.name, "detail": mixed_runs.note})
            elif missing_cycles or (initial_discharge and not stitched.empty):
                charge_first = stitched.empty
                if not charge_first:
                    detail = ("The initial discharge is excluded from programmed cycle totals and remains in the time plot."
                              if initial_discharge else "Some measured phases have no programmed cycle.")
                    badges.append({"kind": "cycle_detection_available", "cell_id": cell.id,
                                   "cell_name": cell.name, "detail": detail})
        if explicit_pairing or charge_first:
            paired_raw, segments, missing = analysis_cycle_pairing.measurements(
                refs, charge_first=charge_first,
            )
            stitched = analysis_cycle_pairing.summary(paired_raw) if not missing else pd.DataFrame()
            stitched.attrs.update(paired_raw.attrs)
            if charge_first and not missing:
                kind = "cycles_detected" if not stitched.empty else "no_charge_first_pairs"
                detail = (analysis_cycle_pairing.detection_note(paired_raw) if not stitched.empty else
                          "No charge followed by discharge was found. Try discharge followed by charge.")
                badges.append({"kind": kind, "cell_id": cell.id, "cell_name": cell.name, "detail": detail})
        post_stitch_started = _cycles_profile_started(profiling)
        descriptors = source_descriptors(files, segments, missing, stitched)
        complete = stitch.stitch_metadata(stitched)["complete"]
        if complete:
            step_targets = _protocol_step_targets(
                files,
                protocol_context,
                badges,
                cell,
                protocol_by_source=dict(getattr(request_context, "protocol_by_source", ())),
            )
            if paired_raw is not None:
                protocol_cycles = {
                    mode: set(paired_raw.loc[_protocol_row_mask(paired_raw, step_targets, mode), "cycle"])
                    if "cycle" in paired_raw else set()
                    for mode in PROTOCOL_SEGMENT_MODES
                }
            else:
                protocol_cycles = _protocol_cycle_sets(
                    files, segments, source_versions, step_targets, protocol_context, badges, cell,
                )
        else:
            protocol_cycles = {"only": set(), "excluded": set(), "hidden": set()}
            continuation_badge = (
                {
                    "kind": "continuation_source_missing",
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "missing_source_hashes": missing,
                    "missing_source_positions": stitch.stitch_metadata(stitched)[
                        "missing_positions"
                    ],
                    "detail": (
                        "The ordered Cell source chain is incomplete; the scientific series "
                        "was withheld until every source cache is available."
                    ),
                }
            )
        _cycles_profile_finished(
            profiling,
            "cycles_post_stitch_projection",
            post_stitch_started,
        )

        source_status_started = _cycles_profile_started(profiling)
        if db is not None:
            # Review round 8 (H1): a family worker (no session) holds copies
            # of the sources without their paths, so it cannot check them;
            # the owner checks them after merging (apply_source_status).
            badges.extend(source_status_badges(db, cell, files, stat_budget)[0])
        if not complete and not left_out_only_online(missing, online_only_hashes):
            badges.append(continuation_badge)
        for h in missing_cache_notices(missing, online_only_hashes, unreadable_hashes):
            missing_identity = source_versions.get(h, "unknown")
            badges.append(
                {"kind": "cache_missing", "cell_id": cell.id, "cell_name": cell.name,
                 "detail": f"No cache at parser {missing_identity} / calc {calc_version} for "
                 f"file {h[:12]}…; recompute to regenerate."})
        if cell.archived:
            badges.append(
                {"kind": "cell_archived", "cell_id": cell.id, "cell_name": cell.name,
                 "detail": "Cell is archived (soft-deleted); still rendering from cache."})
        _cycles_profile_finished(
            profiling,
            "cycles_source_status_badges",
            source_status_started,
        )

        exclusion = exclusion_for_unit(exclusions, unit)
        group_hidden = unit["group_id"] in hidden_group_ids
        excluded = exclusion is not None or group_hidden
        active_mass_started = _cycles_profile_started(profiling)
        active_mass_mg = cell_active_mass_mg(
            cell,
            request_context.scalar_metadata.get(cell.id)
            if request_context is not None
            else None,
        )
        fec_reference = cell_nominal_capacity_mah(
            cell,
            request_context.scalar_metadata.get(cell.id)
            if request_context is not None else None,
        )
        if fec_reference is not None and (not np.isfinite(fec_reference) or fec_reference <= 0):
            fec_reference = None
        _cycles_profile_finished(
            profiling,
            "cycles_active_mass_resolution",
            active_mass_started,
        )
        energy_provenance = {"charge": [], "discharge": []}
        if stitched.empty or not complete:
            cumulative_series.append({"x": [], "quantities": {c: [] for c in quantity_cols}})
            x: list[int] = []
            quantities = {c: [] for c in quantity_cols}
            metrics = {"n_cycles": 0}
            ref = None
            source_values = {key: [] for key in ("source_cycle", "source_position", "source_filename", "source_hash")}
        else:
            protocol_mask_started = _cycles_profile_started(profiling)
            if mixed_runs is not None:
                qualified = cycle_throughput.proven_increments(programmed, refs)
                qualified["cycle"] = qualified.cycle.map(mixed_runs.programmed_ids)
                inferred = stitched.loc[~stitched.cycle.isin(qualified.cycle)]
                qualified = pd.concat([qualified, inferred], ignore_index=True).sort_values("cycle").reset_index(drop=True)
                detected_rows = paired_raw.loc[paired_raw.segment.isin(mixed_runs.detected_segments)]
                resolved_energy, cumulative_inputs, energy_provenance = cycle_energy.resolve(
                    stitched, refs, qualified, segments, paired_segments=mixed_runs.detected_segments,
                    candidates=cycle_energy.paired_candidates(detected_rows, refs),
                )
            elif paired_raw is None:
                resolved_energy, cumulative_inputs, energy_provenance = cycle_energy.resolve(
                    stitched, refs, cycle_throughput.proven_increments(stitched, refs), segments,
                )
            else:
                resolved_energy, cumulative_inputs, energy_provenance = cycle_energy.resolve_pairs(
                    stitched, paired_raw, refs,
                )
            energy_by_cycle = {int(c): i for i, c in enumerate(stitched.cycle)}
            full_history = cycle_throughput.add_columns(
                cumulative_inputs, fec_reference, active_mass_mg,
                (computation.get("fec") or {}).get("convention", "combined_throughput"),
            )
            cumulative_series.append({"x": [int(c) for c in full_history.cycle], "quantities": _jsonsafe_columns(full_history, list(cycle_throughput.STRICT_COLUMNS)), "energy_provenance": energy_provenance})
            # Resolve only energy here; other primitive metrics retain their definitions.
            metric_frame = stitched.copy()
            for column in ("charge_energy_mwh", "discharge_energy_mwh", "energy_efficiency_pct"):
                if column in resolved_energy:
                    metric_frame[column] = resolved_energy[column]
            for column in cycle_throughput.STRICT_COLUMNS:
                metric_frame[column] = full_history[column]
            if protocol_context["only_active"]:
                metric_frame = metric_frame[metric_frame["cycle"].isin(protocol_cycles["only"])]
            if protocol_cycles["excluded"]:
                metric_frame = metric_frame[~metric_frame["cycle"].isin(protocol_cycles["excluded"])]
            _cycles_profile_finished(
                profiling,
                "cycles_protocol_masking",
                protocol_mask_started,
            )
            derived_started = _cycles_profile_started(profiling)
            derived, ref_val = add_derived_columns(metric_frame, computation, active_mass_mg)
            _cycles_profile_finished(
                profiling,
                "cycles_derived_columns",
                derived_started,
            )
            filtering_started = _cycles_profile_started(profiling)
            metric_filtered = apply_filters(derived, computation).sort_values("cycle")
            plot_filtered = metric_filtered
            if protocol_cycles["hidden"]:
                plot_filtered = plot_filtered[
                    ~plot_filtered["cycle"].isin(protocol_cycles["hidden"])
                ]
            _cycles_profile_finished(
                profiling,
                "cycles_filtering",
                filtering_started,
            )
            series_projection_started = _cycles_profile_started(profiling)
            x = [int(v) for v in plot_filtered["cycle"]]
            energy_provenance = {direction: [entries[energy_by_cycle[c]] for c in x] for direction, entries in energy_provenance.items()}
            quantities = _jsonsafe_columns(plot_filtered, quantity_cols)
            _cycles_profile_finished(
                profiling,
                "cycles_series_projection",
                series_projection_started,
            )
            metrics = cell_metrics(derived, metric_filtered, computation, ref_val)
            source_projection_started = _cycles_profile_started(profiling)
            ref = None if np.isnan(ref_val) else float(ref_val)
            source_values = source_columns(plot_filtered, files)
            _cycles_profile_finished(
                profiling,
                "cycles_source_projection",
                source_projection_started,
            )

        response_assembly_started = _cycles_profile_started(profiling)
        cell_series.append(
            {"cell_id": cell.id, "cell_name": cell.name, "label": unit["label"],
             "group_id": unit["group_id"], "group_name": unit["group_name"],
             "excluded": excluded,
             "exclusion_reason": "Replicate hidden" if group_hidden else (exclusion or {}).get("reason"),
             "archived": cell.archived, "x": x, "quantities": quantities,
             "metrics": metrics, "retention_reference_mah": ref,
             "active_mass_mg": active_mass_mg,
             "fec_reference_mah": fec_reference,
             "energy_provenance": energy_provenance,
             "energy_policy": cycle_energy.POLICY,
             "segments": segments, "source_descriptors": descriptors,
             **source_values})
        sources.append(
            {
                "cell_id": cell.id,
                "file_hashes": hashes,
                "source_descriptors": descriptors,
                "files": source_file_entries(files, source_versions),
            }
        )
        if progress:
            progress(
                unit_index,
                total_units,
                cell.name,
                "Re-parsed from source" if reparsed else "Read from cache",
            )
        _cycles_profile_finished(
            profiling,
            "cycles_cell_response_assembly",
            response_assembly_started,
        )

    badge_provenance_started = _cycles_profile_started(profiling)
    _append_unmatched_protocol_badges(protocol_context, badges)

    for miss in missing_refs:
        badges.append({"kind": "missing_reference",
                       "detail": f"Selection references {miss['kind']} #{miss['ref_id']}, which no longer exists."})

    # version badges — reactive information, never silent mutation. Per-source
    # newer_parser badges are appended inside the per-unit loop above; only
    # calc_version stays a single scalar (it applies uniformly to the whole
    # scientific computation, not per contributing source).
    if calc_version != CALC_VERSION:
        badges.append({"kind": "newer_calc",
                       "detail": f"Computed with calc {calc_version}; {CALC_VERSION} available — recompute?"})

    # membership drift vs provenance (badge only)
    if provenance and provenance.get("sources") is not None:
        prev = {s["cell_id"] for s in provenance["sources"]}
        cur = {s["cell_id"] for s in sources}
        added, removed = sorted(cur - prev), sorted(prev - cur)
        prev_hashes = {h for s in provenance["sources"] for h in s.get("file_hashes", [])}
        cur_hashes = {h for s in sources for h in s.get("file_hashes", [])}
        if added or removed:
            badges.append({"kind": "selection_drift",
                           "detail": f"Referenced groups resolve differently than when last saved "
                           f"(+{len(added)} cell(s), −{len(removed)}). Save to accept.",
                           "added_cell_ids": added, "removed_cell_ids": removed})
        elif prev_hashes != cur_hashes:
            badges.append({"kind": "new_data",
                           "detail": "New source files are attached to selected cells since last computed."})
    _cycles_profile_finished(
        profiling,
        "cycles_badge_provenance_assembly",
        badge_provenance_started,
    )

    # replicate aggregation (rendering only)
    aggregates: list[dict] = []
    by_group: dict[int, list[dict]] = {}
    group_names: dict[int, str] = {}
    aggregation_setup_started = _cycles_profile_started(profiling)
    if (aggregation.get("mode") or "replicate_mean") == "replicate_mean":
        for s in cell_series:
            if s["group_id"] is not None and not s["excluded"]:
                by_group.setdefault(s["group_id"], []).append(s)
                group_names[s["group_id"]] = s["group_name"]
    _cycles_profile_finished(
        profiling,
        "cycles_aggregation_setup",
        aggregation_setup_started,
    )
    for gid, members in by_group.items():
        if not any(m["x"] for m in members):
            continue
        full_members = [cumulative_series[index] for index, s in enumerate(cell_series) if s["group_id"] == gid and not s["excluded"]]
        agg = aggregate_series(members, quantity_cols, aggregation, full_members)
        agg["energy_provenance"] = cycle_energy.aggregate_provenance(members, full_members, agg["x"])
        agg["energy_quantity_provenance"] = cycle_energy.aggregate_quantity_provenance(members, full_members, agg)
        agg["group_id"] = gid
        agg["group_name"] = group_names[gid]
        aggregates.append(agg)

    # group metric rows
    group_metrics_started = _cycles_profile_started(profiling)
    group_metrics: list[dict] = []
    seen_groups: list[int] = []
    for s in cell_series:
        if s["group_id"] is not None and s["group_id"] not in seen_groups:
            seen_groups.append(s["group_id"])
    for gid in seen_groups:
        members = [s for s in cell_series if s["group_id"] == gid and not s["excluded"] and s["metrics"].get("n_cycles")]
        if members:
            group_metrics.append(
                {"group_id": gid, "group_name": members[0]["group_name"],
                 "metrics": aggregate_metrics([m["metrics"] for m in members])})

    _cycles_profile_finished(
        profiling,
        "cycles_group_metrics_assembly",
        group_metrics_started,
    )
    final_response_started = _cycles_profile_started(profiling)
    response = {
        "computed_at": now_iso(),
        "type": spec.get("type", "cycling"),
        "parser_version": display_parser_version(all_pinned_versions),
        "calc_version": calc_version,
        "current_parser_version": display_parser_version(all_current_versions),
        "current_calc_version": CALC_VERSION,
        "quantities": [
            {"key": key, "column": col, "label": label}
            for key, (col, label) in SELECTABLE_QUANTITIES.items()
        ],
        "cell_series": cell_series,
        "aggregates": aggregates,
        "group_metrics": group_metrics,
        "badges": badges,
        "sources": sources,
    }
    _cycles_profile_finished(
        profiling,
        "cycles_final_response_assembly",
        final_response_started,
    )
    return response


def _step_segments(spec: dict) -> dict[str, dict]:
    return {
        str(segment["id"]): segment
        for segment in (spec.get("protocol_segments") or [])
        if isinstance(segment, dict) and segment.get("id") is not None
    }


def _step_series_config(spec: dict, cells: dict[int, Cell]) -> list[dict]:
    """Normalize explicit step series, including the legacy single-segment form."""
    steps_cfg = (spec.get("computation", {}) or {}).get("steps", {}) or {}
    configured = steps_cfg.get("series")
    legacy_segment_id = steps_cfg.get("segment_id")
    if isinstance(configured, list) and (configured or not legacy_segment_id):
        series: list[dict] = []
        seen_ids: set[str] = set()
        for index, item in enumerate(configured):
            if not isinstance(item, dict):
                continue
            try:
                cell_id = int(item.get("cell_id"))
            except (TypeError, ValueError):
                continue
            segment_id = str(item.get("segment_id") or "")
            series_id = str(item.get("id") or f"steps-{cell_id}-{segment_id}-{index}")
            if cell_id not in cells or not segment_id or series_id in seen_ids:
                continue
            seen_ids.add(series_id)
            series.append(
                {"id": series_id, "cell_id": cell_id, "segment_id": segment_id}
            )
        return series

    # Analyses saved before the series-builder redesign selected one segment
    # globally. Preserve that view by expanding it to every unique selected cell.
    if not legacy_segment_id:
        return []
    return [
        {
            "id": f"legacy-{cell_id}-{legacy_segment_id}",
            "cell_id": cell_id,
            "segment_id": str(legacy_segment_id),
        }
        for cell_id in sorted(cells)
    ]


def compute_steps(
    db: Session,
    spec: dict,
    provenance: dict | None,
    use_current_versions: bool = False,
    progress: ProgressCallback | None = None,
    *,
    request_context: AnalysisRequestContext | None = None,
) -> dict:
    """One point per execution of a chosen step block, rather than per cycle.

    A protocol segment defines the steps; each occurrence of that block becomes
    a point, so a sub-cycle quantity — CV time inside fast charge — can be
    plotted in isolation, which the cycle path cannot do. See
    ``services/step_blocks.py`` for the block definitions.
    """
    ensure_canonical_cycling_available(
        db,
        spec,
        request_context=request_context,
    )
    from . import protocol as protocol_service
    from . import step_blocks

    calc_version = CALC_VERSION
    if provenance and not use_current_versions:
        calc_version = provenance.get("calc_version") or calc_version
    all_pinned_versions: list[str] = []
    all_current_versions: list[str] = []

    steps_cfg = (spec.get("computation", {}) or {}).get("steps", {}) or {}
    mode = (
        steps_cfg.get("mode")
        if steps_cfg.get("mode") in step_blocks.BLOCK_MODES
        else "union"
    )
    if request_context is None:
        units, missing_refs = resolve_selection(db, spec)
    else:
        units = list(request_context.units)
        missing_refs = list(request_context.missing_refs)
    cell_by_id = {unit["cell"].id: unit["cell"] for unit in units}
    if request_context is None:
        preload_cell_sources(db, list(cell_by_id.values()))
    configured_series = _step_series_config(spec, cell_by_id)
    segments = _step_segments(spec)
    quantity_cols = [
        column
        for column in step_blocks.BLOCK_COLUMNS
        if column
        not in {
            "block",
            "occurrence",
            "cycle_start",
            "cycle_end",
            "step_start",
            "step_end",
            "n_steps",
        }
    ]

    cell_series: list[dict] = []
    sources_by_cell: dict[int, dict] = {}
    badges: list[dict] = []
    if not configured_series:
        badges.append(
            {
                "kind": "steps_no_series",
                "detail": "Add a cell and protocol segment to define a step series.",
            }
        )

    total_units = len(configured_series)
    protocol_cache_entries: list[tuple[str, float | None, dict, dict]] = list(
        getattr(request_context, "protocol_cache_entries", ())
    )

    def reconstruct_protocol_for_request(
        source_file: SourceFile,
        parser_version: str,
        nominal_capacity: float | None,
    ) -> dict:
        reconstructed_by_source = dict(
            getattr(request_context, "protocol_by_source", ())
        )
        reconstructed = reconstructed_by_source.get(source_file.hash)
        if reconstructed is not None:
            return reconstructed
        header_meta = source_file.header_meta or {}
        for (
            cached_parser_version,
            cached_nominal_capacity,
            cached_header_meta,
            cached_protocol,
        ) in protocol_cache_entries:
            if (
                cached_parser_version == parser_version
                and cached_nominal_capacity == nominal_capacity
                and cached_header_meta == header_meta
            ):
                return cached_protocol
        reconstructed = protocol_service.reconstruct_protocol(
            header_meta,
            nominal_capacity,
        )
        protocol_cache_entries.append(
            (
                parser_version,
                nominal_capacity,
                header_meta,
                reconstructed,
            )
        )
        return reconstructed

    for unit_index, series_cfg in enumerate(configured_series, start=1):
        cell = cell_by_id[series_cfg["cell_id"]]
        segment_id = series_cfg["segment_id"]
        segment = segments.get(segment_id)
        segment_name = (
            str(segment.get("name") or segment_id) if segment else segment_id
        )
        if progress:
            progress(unit_index - 1, total_units, cell.name, "Reading step data")
        if request_context is None:
            hashes, files = cell_ordered_hashes(db, cell)
            source_versions = family_parser_versions("steps", files, resolve_source_parser_versions(
                files, provenance, cell.id, use_current_versions
            ))
        else:
            hashes = list(request_context.hashes_by_cell[cell.id])
            files = list(request_context.files_by_cell[cell.id])
            source_versions = request_context.parser_versions_by_cell[cell.id]
        refs = [stitch.CachedSourceRef(f.hash, source_versions[f.hash]) for f in files]
        all_pinned_versions.extend(source_versions[f.hash] for f in files)
        all_current_versions.extend(current_parser_identity(f) for f in files)
        nominal = cell_nominal_capacity_mah(
            cell,
            request_context.scalar_metadata.get(cell.id)
            if request_context is not None
            else None,
        )
        targets = {
            str(target.get("protocol_signature")): {
                int(step) for step in (target.get("step_indices") or [])
            }
            for target in ((segment or {}).get("targets") or [])
            if target.get("protocol_signature")
        }

        x_occurrence: list[int] = []
        x_cycle: list[int | None] = []
        x_time: list[float | None] = []
        quantities: dict[str, list] = {c: [] for c in quantity_cols}
        block_meta: list[dict] = []
        block_frames: list[pd.DataFrame] = []
        selected_by_source: dict[int, set[int]] = {}
        selective_used = False
        if segment:
            for source_index, source_file in enumerate(files):
                reconstructed = reconstruct_protocol_for_request(
                    source_file,
                    source_versions[source_file.hash],
                    nominal,
                )
                selected = protocol_service.protocol_steps_for_protocol(
                    targets, reconstructed
                )
                if selected:
                    selected_by_source[source_index] = selected
        if segment and selected_by_source:
            step_columns = [
                "record_index",
                "cycle",
                "step",
                "step_index",
                "status",
                "time_s",
                "voltage_v",
                "current_ma",
                "charge_capacity_mah",
                "discharge_capacity_mah",
                "timestamp",
            ]
            selected_by_hash = {
                files[source_index].hash: selected
                for source_index, selected in selected_by_source.items()
            }
            selective = stitch.stitch_raw_steps(refs, selected_by_hash, step_columns)
            if selective is None:
                raw, _raw_segments, _missing = stitch.stitch_raw(refs)
            else:
                raw, _raw_segments, _missing = selective
                selective_used = True
        else:
            raw, _raw_segments, _missing = stitch.stitch_raw(refs)
        if segment and not raw.empty:
            raw_start = raw.attrs.get("raw_timestamp_start")
            if raw_start is None:
                raw_timestamps = (
                    pd.to_datetime(raw["timestamp"], errors="coerce").dropna()
                    if "timestamp" in raw.columns
                    else pd.Series(dtype="datetime64[ns]")
                )
                raw_start = raw_timestamps.min() if len(raw_timestamps) else None
            for source_index, source_file in enumerate(files):
                selected = selected_by_source.get(source_index)
                if not selected:
                    continue
                source_raw = raw.loc[raw["segment"] == source_index].copy()
                if source_raw.empty:
                    continue
                source_raw = source_raw.reset_index(drop=True)
                if not selective_used:
                    source_raw["record_index"] = np.arange(len(source_raw))
                source_blocks = step_blocks.per_block(
                    source_raw,
                    selected,
                    mode,
                    origin_timestamp=raw_start,
                )
                if not source_blocks.empty:
                    block_frames.append(source_blocks)

        if block_frames:
            blocks_df = pd.concat(block_frames, ignore_index=True)
            blocks_df["block"] = np.arange(1, len(blocks_df) + 1)
            blocks_df["occurrence"] = np.arange(1, len(blocks_df) + 1)
            x_occurrence = list(range(1, len(blocks_df) + 1))
            x_cycle = [
                int(value) if pd.notna(value) else None
                for value in blocks_df["cycle_start"]
            ]
            x_time = _jsonsafe(blocks_df["start_time_h"].to_numpy(dtype="float64"))
            quantities = {
                column: _jsonsafe(blocks_df[column].to_numpy(dtype="float64"))
                if column in blocks_df.columns
                else [None] * len(blocks_df)
                for column in quantity_cols
            }
            block_meta = blocks_df[
                [
                    "block",
                    "occurrence",
                    "cycle_start",
                    "cycle_end",
                    "step_start",
                    "step_end",
                ]
            ].to_dict("records")
        else:
            badges.append(
                {
                    "kind": "steps_no_match",
                    "series_id": series_cfg["id"],
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "segment_id": segment_id,
                    "segment_name": segment_name,
                    "detail": (
                        f"{cell.name} has no source matching the protocol targets "
                        f"for {segment_name}."
                    ),
                }
            )

        cell_series.append(
            {
                "series_id": series_cfg["id"],
                "cell_id": cell.id,
                "cell_name": cell.name,
                "segment_id": segment_id,
                "segment_name": segment_name,
                "label": f"{cell.name} \u2014 {segment_name}",
                "x_occurrence": x_occurrence,
                "x_cycle": x_cycle,
                "x_time": x_time,
                "quantities": quantities,
                "n_blocks": len(x_occurrence),
                "block_meta": block_meta,
            }
        )
        sources_by_cell.setdefault(
            cell.id,
            {
                "cell_id": cell.id,
                "file_hashes": hashes,
                "files": source_file_entries(files, source_versions),
            },
        )
        if progress:
            progress(unit_index, total_units, cell.name, "Grouped step blocks")

    for miss in missing_refs:
        badges.append(
            {
                "kind": "missing_reference",
                "detail": f"Selection references {miss['kind']} #{miss['ref_id']}, which no longer exists.",
            }
        )

    return {
        "computed_at": now_iso(),
        "type": "steps",
        "parser_version": display_parser_version(all_pinned_versions),
        "calc_version": calc_version,
        "current_parser_version": display_parser_version(all_current_versions),
        "current_calc_version": CALC_VERSION,
        "steps": {"series": configured_series, "mode": mode},
        "cell_series": cell_series,
        "badges": badges,
        "sources": list(sources_by_cell.values()),
    }


def _dcir_segments(spec: dict) -> dict[str, dict]:
    return {
        str(segment["id"]): segment
        for segment in (spec.get("dcir_segments") or [])
        if isinstance(segment, dict) and segment.get("id") is not None
    }


def _dcir_series_config(spec: dict, cells: dict[int, Cell]) -> list[dict]:
    configured = (
        ((spec.get("computation") or {}).get("dcir") or {}).get("series") or []
    )
    series: list[dict] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(configured if isinstance(configured, list) else []):
        if not isinstance(item, dict):
            continue
        try:
            cell_id = int(item.get("cell_id"))
        except (TypeError, ValueError):
            continue
        segment_id = str(item.get("segment_id") or "")
        series_id = str(item.get("id") or f"dcir-{cell_id}-{segment_id}-{index}")
        if cell_id not in cells or not segment_id or series_id in seen_ids:
            continue
        seen_ids.add(series_id)
        series.append({"id": series_id, "cell_id": cell_id, "segment_id": segment_id})
    return series


def compute_dcir(
    db: Session,
    spec: dict,
    provenance: dict | None,
    use_current_versions: bool = False,
    progress: ProgressCallback | None = None,
    *,
    request_context: AnalysisRequestContext | None = None,
    profiling: dict[str, Any] | None = None,
) -> dict:
    """Compute one DCIR line for every explicit (cell, DCIR segment) pair."""
    dcir_profile_started = _dcir_profile_started(profiling)
    ensure_canonical_cycling_available(
        db,
        spec,
        request_context=request_context,
    )
    from . import dcir
    from . import protocol as protocol_service

    calc_version = CALC_VERSION
    if provenance and not use_current_versions:
        calc_version = provenance.get("calc_version") or calc_version
    all_pinned_versions: list[str] = []
    all_current_versions: list[str] = []

    if request_context is None:
        units, missing_refs = resolve_selection(db, spec)
    else:
        units = list(request_context.units)
        missing_refs = list(request_context.missing_refs)
    cell_by_id = {unit["cell"].id: unit["cell"] for unit in units}
    if request_context is None:
        preload_cell_sources(db, list(cell_by_id.values()))
    configured_series = _dcir_series_config(spec, cell_by_id)
    segments = _dcir_segments(spec)
    _dcir_profile_finished(profiling, "dcir_compute_setup", dcir_profile_started)
    badges: list[dict] = []
    cell_series: list[dict] = []
    sources_by_cell: dict[int, dict] = {}
    dcir_cell_contexts: dict[int, dict[str, Any]] = {}
    dcir_protocol_cache: dict[tuple[str, float | None], dict] = dict(
        getattr(request_context, "dcir_protocol_cache", ())
    )
    dcir_protocol_header_cache: list[tuple[dict, float | None, dict]] = list(
        getattr(request_context, "dcir_protocol_header_cache", ())
    )
    if not configured_series:
        badges.append(
            {
                "kind": "dcir_no_series",
                "detail": "Add a cell and DCIR segment to define a resistance series.",
            }
        )

    for series_index, series_cfg in enumerate(configured_series, start=1):
        cell = cell_by_id[series_cfg["cell_id"]]
        segment = segments.get(series_cfg["segment_id"])
        segment_name = str(
            (segment or {}).get("name") or series_cfg["segment_id"]
        )
        if progress:
            progress(
                series_index - 1,
                len(configured_series),
                cell.name,
                "Reading DCIR pulse data",
            )
        context = dcir_cell_contexts.get(cell.id)
        if context is None:
            if request_context is None:
                hashes, files = cell_ordered_hashes(db, cell)
                source_versions = family_parser_versions("dcir", files, resolve_source_parser_versions(
                    files, provenance, cell.id, use_current_versions
                ))
            else:
                hashes = list(request_context.hashes_by_cell[cell.id])
                files = list(request_context.files_by_cell[cell.id])
                source_versions = request_context.parser_versions_by_cell[cell.id]
            refs = [
                stitch.CachedSourceRef(f.hash, source_versions[f.hash])
                for f in files
            ]
            context_metadata_started = _dcir_profile_started(profiling)
            all_pinned_versions.extend(source_versions[f.hash] for f in files)
            all_current_versions.extend(current_parser_identity(f) for f in files)
            nominal = cell_nominal_capacity_mah(
                cell,
                request_context.scalar_metadata.get(cell.id)
                if request_context is not None
                else None,
            )
            reconstructed_by_source = []
            _dcir_profile_finished(
                profiling,
                "dcir_context_metadata_setup",
                context_metadata_started,
            )
            for source_file in files:
                cache_hit = False
                reconstructed = None
                protocol_cache_started = _dcir_profile_started(profiling)
                header_meta = source_file.header_meta or {}
                for (
                    cached_header,
                    cached_nominal,
                    cached_protocol,
                ) in dcir_protocol_header_cache:
                    if (
                        cached_nominal == nominal
                        and cached_header == header_meta
                    ):
                        reconstructed = cached_protocol
                        cache_hit = True
                        break
                if reconstructed is None:
                    protocol_key = (
                        json.dumps(
                            header_meta,
                            sort_keys=True,
                            separators=(",", ":"),
                            default=str,
                        ),
                        nominal,
                    )
                    reconstructed = dict(
                        getattr(request_context, "protocol_by_source", ())
                    ).get(source_file.hash)
                    if reconstructed is None:
                        reconstructed = dcir_protocol_cache.get(protocol_key)
                    cache_hit = reconstructed is not None
                _dcir_profile_finished(
                    profiling,
                    "dcir_protocol_cache_bookkeeping",
                    protocol_cache_started,
                )
                if reconstructed is None:
                    reconstructed = protocol_service.reconstruct_protocol(
                        header_meta,
                        nominal,
                    )
                    dcir_protocol_cache[protocol_key] = reconstructed
                dcir_protocol_header_cache.append(
                    (header_meta, nominal, reconstructed)
                )
                if cache_hit and profiling is not None:
                    profiling.setdefault("counts", {})[
                        "protocol_reconstruction_cache_hits"
                    ] = profiling.setdefault("counts", {}).get(
                        "protocol_reconstruction_cache_hits",
                        0,
                    ) + 1
                reconstructed_by_source.append(reconstructed)
            target_resolution_started = _dcir_profile_started(profiling)
            targets_by_series: dict[str, dict[int, dict]] = {}
            selected_by_hash: dict[str, set[int]] = {}
            for candidate_series in configured_series:
                if candidate_series["cell_id"] != cell.id:
                    continue
                candidate_segment = segments.get(candidate_series["segment_id"])
                candidate_targets = {
                    str(target.get("protocol_signature")): target
                    for target in ((candidate_segment or {}).get("targets") or [])
                    if isinstance(target, dict) and target.get("protocol_signature")
                }
                targets_for_series: dict[int, dict] = {}
                for source_index, reconstructed in enumerate(reconstructed_by_source):
                    target = protocol_service.protocol_target_for_protocol(
                        candidate_targets,
                        reconstructed,
                    )
                    if target:
                        targets_for_series[source_index] = target
                        selected_by_hash.setdefault(files[source_index].hash, set()).update(
                            {
                                int(target["rest_step_index"]),
                                int(target["pulse_step_index"]),
                            }
                        )
                targets_by_series[candidate_series["id"]] = targets_for_series
            _dcir_profile_finished(
                profiling,
                "dcir_context_target_resolution",
                target_resolution_started,
            )

            read_plan_started = _dcir_profile_started(profiling)
            step_columns = [
                "record_index",
                "cycle",
                "step",
                "step_index",
                "time_s",
                "voltage_v",
                "current_ma",
                "timestamp",
            ]
            _dcir_profile_finished(
                profiling,
                "dcir_context_read_plan",
                read_plan_started,
            )
            if selected_by_hash:
                selective = stitch.stitch_raw_steps(refs, selected_by_hash, step_columns)
                if selective is None:
                    raw, _raw_segments, _missing = stitch.stitch_raw(refs)
                else:
                    raw, _raw_segments, _missing = selective
            else:
                raw, _raw_segments, _missing = stitch.stitch_raw(refs)
            source_context_started = _dcir_profile_started(profiling)
            raw_start = raw.attrs.get("raw_timestamp_start")
            if raw_start is None:
                raw_timestamps = (
                    pd.to_datetime(raw["timestamp"], errors="coerce").dropna()
                    if not raw.empty and "timestamp" in raw.columns
                    else pd.Series(dtype="datetime64[ns]")
                )
                raw_start = raw_timestamps.min() if len(raw_timestamps) else None
            required_source_indices = sorted(
                {
                    source_index
                    for targets_for_series in targets_by_series.values()
                    for source_index in targets_for_series
                }
            )
            _dcir_profile_finished(
                profiling,
                "dcir_source_context_bookkeeping",
                source_context_started,
            )
            prepared_by_source = {}
            for source_index in required_source_indices:
                source_partition_started = _dcir_profile_started(profiling)
                source_raw = raw.loc[raw["segment"] == source_index].copy()
                _dcir_profile_finished(
                    profiling,
                    "dcir_source_frame_partition",
                    source_partition_started,
                )
                prepared = dcir.prepare_dcir_frame(
                    source_raw,
                    profiling=profiling,
                )
                if prepared is not None:
                    prepared_by_source[source_index] = prepared
            context_assembly_started = _dcir_profile_started(profiling)
            context = {
                "hashes": hashes,
                "files": files,
                "source_versions": source_versions,
                "nominal": nominal,
                "raw": raw,
                "raw_start": raw_start,
                "targets_by_series": targets_by_series,
                "prepared_by_source": prepared_by_source,
            }
            _dcir_profile_finished(
                profiling,
                "dcir_context_assembly",
                context_assembly_started,
            )
            dcir_cell_contexts[cell.id] = context

        series_context_started = _dcir_profile_started(profiling)
        hashes = context["hashes"]
        files = context["files"]
        source_versions = context["source_versions"]
        nominal = context["nominal"]
        raw = context["raw"]
        raw_start = context["raw_start"]
        prepared_by_source = context["prepared_by_source"]
        targets_by_source = context["targets_by_series"].get(series_cfg["id"], {})
        occurrence_frames: list[pd.DataFrame] = []
        matched_target: dict | None = None
        _dcir_profile_finished(
            profiling,
            "dcir_series_context_setup",
            series_context_started,
        )
        for source_index, source_file in enumerate(files):
            target_validation_started = _dcir_profile_started(profiling)
            target = targets_by_source.get(source_index)
            valid_target = bool(target) and not raw.empty
            rest_step = pulse_step = 0
            direction = ""
            prepared = None
            if valid_target:
                try:
                    rest_step = int(target.get("rest_step_index"))
                    pulse_step = int(target.get("pulse_step_index"))
                except (TypeError, ValueError):
                    valid_target = False
            if valid_target:
                direction = str(target.get("direction") or "")
                if direction not in {"charge", "discharge"}:
                    valid_target = False
            if valid_target:
                prepared = prepared_by_source.get(source_index)
                if prepared is None:
                    valid_target = False
            _dcir_profile_finished(
                profiling,
                "dcir_series_target_validation",
                target_validation_started,
            )
            if not valid_target:
                continue
            occurrences = dcir.per_occurrence(
                raw,
                rest_step_index=rest_step,
                pulse_step_index=pulse_step,
                direction=direction,
                nominal_capacity_mah=nominal,
                origin_timestamp=raw_start,
                profiling=profiling,
                prepared=prepared,
            )
            result_collection_started = _dcir_profile_started(profiling)
            if not occurrences.empty:
                occurrence_frames.append(occurrences)
                matched_target = target
            _dcir_profile_finished(
                profiling,
                "dcir_occurrence_result_collection",
                result_collection_started,
            )

        if occurrence_frames:
            occurrence_concat_started = _dcir_profile_started(profiling)
            occurrences = pd.concat(occurrence_frames, ignore_index=True)
            occurrences["occurrence"] = np.arange(1, len(occurrences) + 1)
            _dcir_profile_finished(
                profiling,
                "dcir_occurrence_concatenation",
                occurrence_concat_started,
            )
            relative_started = _dcir_profile_started(profiling)
            absolute = occurrences["dcir_mohm"].to_numpy(dtype="float64")
            relative = np.full(len(absolute), np.nan, dtype="float64")
            finite = np.flatnonzero(np.isfinite(absolute))
            if len(finite) and abs(absolute[finite[0]]) > 1e-12:
                reference = absolute[finite[0]]
                relative = 100.0 * (absolute - reference) / reference
            _dcir_profile_finished(
                profiling,
                "dcir_relative_calculation",
                relative_started,
            )
            projection_started = _dcir_profile_started(profiling)
            x_occurrence = list(range(1, len(occurrences) + 1))
            x_cycle = _jsonsafe_int(occurrences["cycle"])
            x_time = _jsonsafe(occurrences["start_time_h"])
            dcir_mohm = _jsonsafe(absolute)
            dcir_change_pct = _jsonsafe(relative)
            _dcir_profile_finished(
                profiling,
                "dcir_output_projection",
                projection_started,
            )
            measurement_meta_started = _dcir_profile_started(profiling)
            measurement_columns = [
                "occurrence",
                "cycle",
                "start_time_h",
                "v_rest_v",
                "v_pulse_v",
                "current_ma",
                "c_rate",
                "rest_duration_s",
                "pulse_duration_s",
            ]
            measurement_meta = [
                dict(zip(measurement_columns, row))
                for row in occurrences[measurement_columns].itertuples(
                    index=False,
                    name=None,
                )
            ]
            _dcir_profile_finished(
                profiling,
                "dcir_measurement_meta_assembly",
                measurement_meta_started,
            )
        else:
            no_match_started = _dcir_profile_started(profiling)
            x_occurrence = []
            x_cycle = []
            x_time = []
            dcir_mohm = []
            dcir_change_pct = []
            measurement_meta = []
            badges.append(
                {
                    "kind": "dcir_no_match",
                    "series_id": series_cfg["id"],
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "segment_id": series_cfg["segment_id"],
                    "segment_name": segment_name,
                    "detail": (
                        f"{cell.name} has no valid adjacent rest/pulse occurrences "
                        f"for {segment_name}."
                    ),
                }
            )
            _dcir_profile_finished(
                profiling,
                "dcir_no_match_badge",
                no_match_started,
            )

        response_assembly_started = _dcir_profile_started(profiling)
        direction = str((matched_target or {}).get("direction") or "")
        c_rate = (matched_target or {}).get("c_rate")
        current_ma = (matched_target or {}).get("current_ma")
        cell_series.append(
            {
                "series_id": series_cfg["id"],
                "cell_id": cell.id,
                "cell_name": cell.name,
                "segment_id": series_cfg["segment_id"],
                "segment_name": segment_name,
                "label": f"{cell.name} \u2014 {segment_name}",
                "direction": direction or None,
                "c_rate": c_rate,
                "current_ma": current_ma,
                "x_occurrence": x_occurrence,
                "x_cycle": x_cycle,
                "x_time": x_time,
                "quantities": {
                    "dcir_mohm": dcir_mohm,
                    "dcir_change_pct": dcir_change_pct,
                },
                "n_measurements": len(x_occurrence),
                "measurement_meta": measurement_meta,
            }
        )
        sources_by_cell.setdefault(
            cell.id,
            {
                "cell_id": cell.id,
                "file_hashes": hashes,
                "files": source_file_entries(files, source_versions),
            },
        )
        _dcir_profile_finished(
            profiling,
            "dcir_series_response_assembly",
            response_assembly_started,
        )
        if progress:
            progress(
                series_index,
                len(configured_series),
                cell.name,
                "Calculated DCIR measurements",
            )

    final_response_started = _dcir_profile_started(profiling)
    for miss in missing_refs:
        badges.append(
            {
                "kind": "missing_reference",
                "detail": (
                    f"Selection references {miss['kind']} #{miss['ref_id']}, "
                    "which no longer exists."
                ),
            }
        )
    response = {
        "computed_at": now_iso(),
        "type": "dcir",
        "parser_version": display_parser_version(all_pinned_versions),
        "calc_version": calc_version,
        "current_parser_version": display_parser_version(all_current_versions),
        "current_calc_version": CALC_VERSION,
        "dcir": {"series": configured_series},
        "cell_series": cell_series,
        "badges": badges,
        "sources": list(sources_by_cell.values()),
    }
    _dcir_profile_finished(
        profiling,
        "dcir_final_response_assembly",
        final_response_started,
    )
    return response


_TIME_CAPACITY_EXCLUSIVE_CELL_STAGES = (
    "relational_selection_source_resolution",
    "protocol_target_resolution",
    "index_stitch_plan",
    "indexed_raw_access",
    "legacy_full_raw_read",
    "voltage_capability_context",
    "source_descriptors",
    "prepared_derived_read",
    "exact_cycle_filter_and_sort",
    "continuous_time_phase_capacity",
    "derivative",
    "protocol_masking",
    "display_coordinate",
    "display_downsampling",
    "display_post_downsample_materialization",
    "transform_source_provenance",
    "compact_trace_object_projection",
)


def _finish_time_capacity_cell_profile(
    diagnostics: dict[str, Any] | None,
    started: float | None,
) -> None:
    """Close one cell's exclusive partition without summing nested timers."""

    if diagnostics is None or started is None:
        return
    wall_ms = (perf_counter() - started) * 1000.0
    diagnostics["cell_job_wall_ms"] = wall_ms
    stages = diagnostics.get("stages") or {}
    exclusive: dict[str, float] = {}
    for name in _TIME_CAPACITY_EXCLUSIVE_CELL_STAGES:
        value = stages.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            exclusive[name] = max(0.0, float(value) * 1000.0)
    residual = max(0.0, wall_ms - sum(exclusive.values()))
    exclusive["cell_residual"] = residual
    diagnostics["exclusive_stages_ms"] = exclusive

    def stage_ms(name: str) -> float:
        value = stages.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return max(0.0, float(value) * 1000.0)
        return 0.0

    detailed: dict[str, float] = {}
    for name in (
        "relational_selection_source_resolution",
        "protocol_target_resolution",
        "voltage_capability_context",
        "source_descriptors",
        "prepared_derived_read",
        "exact_cycle_filter_and_sort",
        "derivative",
        "protocol_masking",
        "display_coordinate",
        "display_downsampling",
        "display_post_downsample_materialization",
        "transform_source_provenance",
        "transform_plot_array_materialization",
        "compact_trace_object_projection",
        "legacy_full_raw_read",
    ):
        value = stage_ms(name)
        if value:
            detailed[name] = value

    plan_validation = stage_ms("raw_index_plan_validation")
    if plan_validation:
        detailed["raw_index_plan_validation"] = plan_validation
    detailed["index_stitch_plan_residual"] = max(
        0.0,
        stage_ms("index_stitch_plan") - plan_validation,
    )

    raw_children: dict[str, float] = {}
    raw_read_stages = diagnostics.get("raw_read_stages_ms")
    if isinstance(raw_read_stages, dict):
        for name, value in raw_read_stages.items():
            if isinstance(name, str) and isinstance(value, (int, float)):
                raw_children[name] = max(0.0, float(value))
    for name in ("raw_record_index_sort", "raw_cycle_mapping", "raw_frame_concat"):
        value = stage_ms(name)
        if value:
            raw_children[name] = value
    detailed.update(raw_children)
    detailed["indexed_raw_access_residual"] = max(
        0.0,
        stage_ms("indexed_raw_access") - sum(raw_children.values()),
    )

    transform_children = {
        name: stage_ms(name)
        for name in (
            "transform_continuous_time",
            "transform_source_boundaries",
            "transform_phase_classification",
            "transform_phase_capacity",
            "transform_capacity_metadata",
            "transform_specific_capacity",
            "transform_areal_capacity",
        )
        if stage_ms(name)
    }
    detailed.update(transform_children)
    detailed["continuous_time_phase_capacity_residual"] = max(
        0.0,
        stage_ms("continuous_time_phase_capacity") - sum(transform_children.values()),
    )
    detailed["cell_residual"] = max(0.0, wall_ms - sum(detailed.values()))
    diagnostics["exclusive_partition_ms"] = detailed


def compute_time_capacity(
    db: Session,
    spec: dict,
    provenance: dict | None,
    use_current_versions: bool = False,
    *,
    viewport_width: int | None = None,
    precision: str = "standard",
    compact: bool = False,
    progress: ProgressCallback | None = None,
    access_diagnostics: dict[str, Any] | None = None,
    display_origin_cycle_start: int | None = None,
    display_origin_capacity_by_cell: dict[int, float] | None = None,
    refinement: bool = False,
    refinement_viewport_x_min: float | None = None,
    refinement_viewport_x_max: float | None = None,
    request_context: AnalysisRequestContext | None = None,
    display_x_range: tuple[float, float] | None = None,
    display_max_points: int | None = None,
) -> dict:
    # Spec 123 D8: an image export asks for the rows drawn inside its x range,
    # with a per-Cell point budget sized to the output image instead of the screen.
    if display_x_range is not None:
        display_x_range = (float(min(display_x_range)), float(max(display_x_range)))
    # Capacity-axis refinement is display-only and must remain bounded to the
    # requested cycle window.  The exact per-cycle origin is supplied by the
    # owner-resolved overview response; replaying a large raw prefix here
    # would defeat the indexed refinement contract.
    refinement_settings = time_capacity_settings(spec.get("computation", {}), preserve_cycle_window=refinement)
    if (
        display_origin_cycle_start is None
        and refinement_settings["x_axis"] == "time"
        and refinement_settings["display_mode"] == "consecutive"
    ):
        display_origin_cycle_start = time_capacity_origin_cycle(refinement_settings)
    if (
        refinement
        and refinement_settings["view"] == "voltage_current"
        and refinement_settings["display_mode"] == "consecutive"
        and refinement_settings["x_axis"]
        in {"capacity_mah", "capacity_mah_g", "capacity_mah_cm2"}
        and display_origin_capacity_by_cell is None
    ):
        from . import time_capacity_workers

        raise time_capacity_workers.RefinementUnavailable(
            "exact capacity refinement origins are unavailable; recompute the overview"
        )

    # Spec 050.14: ordinary compact requests and full-resolution interactive
    # export requests may use the owner-resolved indexed path and bounded
    # persistent process pool. The service returns ``None`` for every
    # unsupported or unsafe case, leaving this established implementation as
    # the exact serial/legacy fallback.
    full_voltage_current_export = (
        precision == "full"
        and not refinement
        and time_capacity_settings(spec.get("computation", {}))["view"]
        == "voltage_current"
    )
    shade_quantities = time_capacity_shades.requested_quantities(spec)
    # An image export (Spec 123 D8) uses the exact serial path, which honours its range and budget.
    figure_export = display_x_range is not None or display_max_points is not None
    if not shade_quantities and not figure_export and ((precision == "standard" and compact) or full_voltage_current_export):
        from . import time_capacity_workers

        optimized = time_capacity_workers.try_compute_time_capacity(
            db,
            spec,
            provenance,
            use_current_versions=use_current_versions,
            viewport_width=viewport_width,
            precision=precision,
            compact=compact,
            progress=progress,
            access_diagnostics=access_diagnostics,
            display_origin_cycle_start=display_origin_cycle_start,
            display_origin_capacity_by_cell=display_origin_capacity_by_cell,
            refinement=refinement,
            refinement_viewport_x_min=refinement_viewport_x_min,
            refinement_viewport_x_max=refinement_viewport_x_max,
            request_context=request_context,
        )
        if optimized is not None:
            return optimized
        if refinement and not analysis_cycle_pairing.enabled(spec.get("computation", {})):
            raise time_capacity_workers.RefinementUnavailable(
                "refinement is unavailable for this request"
            )

    engine_started = perf_counter()
    ensure_canonical_cycling_available(db, spec)
    calc_version = CALC_VERSION
    if provenance and not use_current_versions:
        calc_version = provenance.get("calc_version") or calc_version
    all_pinned_versions: list[str] = []
    all_current_versions: list[str] = []

    computation = spec.get("computation", {})
    settings = time_capacity_settings(computation, preserve_cycle_window=refinement)
    balance_view = settings["view"] == "charge_balance"
    compact_ordinary_time = (
        compact
        and settings["view"] == "voltage_current"
        and settings["x_axis"] == "time"
        and settings["display_mode"] == "consecutive"
    )
    selection = spec.get("selection", {})
    exclusions = selection.get("exclusions", [])
    hidden_group_ids = set(selection.get("hidden_replicate_group_ids", []))
    units, missing_refs = resolve_selection(db, spec)
    protocol_context, protocol_badges = _protocol_filter_context(spec)

    from . import scanner

    traces: list[dict] = []
    badges: list[dict] = list(protocol_badges)

    configured_max = max(100, settings["max_points_per_cell"])
    width = max(320, min(10000, int(viewport_width or 1200)))
    total_units = len(units)
    visible_cell_count = sum(
        1
        for unit in units
        if exclusion_for_unit(exclusions, unit) is None
        and unit["group_id"] not in hidden_group_ids
    )
    display_max = (
        configured_max
        if precision == "full" or not compact or refinement
        else time_capacity_display_budget(
            configured_max,
            width,
            visible_cell_count,
        )
    )
    if display_max_points is not None:
        display_max = max(100, int(display_max_points))
    navigation_maximum = 0
    has_paired_navigation = analysis_cycle_pairing.enabled(computation)
    total_returned_points = 0
    if access_diagnostics is not None:
        access_diagnostics.setdefault("cells", [])
    previous_cell_diagnostics: dict[str, Any] | None = None
    previous_cell_started: float | None = None
    # Spec 040.4: which voltage quantities have real (non-fabricated) data
    # anywhere in the current selection, independent of the currently chosen
    # `voltage_channel` — this is what lets the frontend offer working/counter
    # potential as options at all without advertising a channel no selected
    # source actually has. True two-electrode sources never populate the
    # aux columns, while the BioLogic GCPL adapter populates them only for its
    # verified Ewe/Ece layout. Indexed caches use their full-source facts;
    # legacy caches retain the full stitched-frame check before cycle-range
    # filtering so the offered options do not flicker as filters change.
    channel_availability = {quantity: False for quantity in canonical_cycling.VOLTAGE_QUANTITIES}
    channel_role_candidates: dict[str, set[str]] = {
        quantity: set() for quantity in canonical_cycling.VOLTAGE_QUANTITIES
    }
    channel_reference_candidates: dict[str, set[str | None]] = {
        quantity: set() for quantity in canonical_cycling.VOLTAGE_QUANTITIES
    }

    owner_setup_ms = (perf_counter() - engine_started) * 1000.0

    for unit_index, unit in enumerate(units, start=1):
        if previous_cell_diagnostics is not None and previous_cell_started is not None:
            _finish_time_capacity_cell_profile(
                previous_cell_diagnostics,
                previous_cell_started,
            )
        cell: Cell = unit["cell"]
        cell_started = perf_counter() if access_diagnostics is not None else None
        cell_diagnostics: dict[str, Any] = {
            "cell_id": cell.id,
            "cell_name": cell.name,
        }
        profile_diagnostics = cell_diagnostics if access_diagnostics is not None else None
        if access_diagnostics is not None:
            access_diagnostics["cells"].append(cell_diagnostics)
            previous_cell_diagnostics = cell_diagnostics
            previous_cell_started = cell_started
        if progress:
            progress(unit_index - 1, total_units, cell.name, "Reading raw cache")
        with time_capacity_path.timed_stage(
            cell_diagnostics, "relational_selection_source_resolution"
        ):
            hashes, files = cell_ordered_hashes(db, cell)
            source_versions = resolve_source_parser_versions(
                files, provenance, cell.id, use_current_versions
            )
            refs = [stitch.CachedSourceRef(f.hash, source_versions[f.hash]) for f in files]
        all_pinned_versions.extend(source_versions[f.hash] for f in files)
        all_current_versions.extend(current_parser_identity(f) for f in files)
        reparsed = False
        online_only_hashes: set[str] = set()
        unreadable_hashes: set[str] = set()
        for f, ref in zip(files, refs):
            if (
                ref.parser_version == current_parser_identity(f)
                and not cache.raw_path(f.hash, ref.parser_version).exists()
                and _reparse_or_record_unreadable(
                    f, cell, badges, online_only_hashes, unreadable_hashes
                )
            ):
                scanner.parse_file(db, f)
                reparsed = True

        with time_capacity_path.timed_stage(
            cell_diagnostics, "protocol_target_resolution"
        ):
            step_targets = _protocol_step_targets(files, protocol_context, badges, cell)

        with time_capacity_path.timed_stage(cell_diagnostics, "index_stitch_plan"):
            plan = time_capacity_path.build_time_capacity_stitch_plan(
                refs,
                diagnostics=cell_diagnostics,
            )

        canonical_time = settings["x_axis"] == "time" and settings["display_mode"] == "consecutive"
        time_facts = time_capacity_path.consecutive_time_cycle_facts(plan) if canonical_time else {}
        time_cycle_starts = {cycle: fact[0] for cycle, fact in time_facts.items()}
        display_origin_time_s = time_capacity_path.consecutive_time_origin(
            plan, time_facts, display_origin_cycle_start, settings.get("time_reference", "selected_range"),
        )
        time_prepared_before_filter = False
        source_facts: dict[str, dict] | None = None
        paired = analysis_cycle_pairing.enabled(computation)
        mixed_runs = None
        charge_first = computation.get("cycle_pairing") == "charge_discharge"
        if not paired and analysis_cycle_pairing.needs_cycle_check(plan):
            cycles, cycle_segments, cycle_missing = stitch.stitch_cycles(refs, calc_version)
            uncounted, _, mixed_runs = analysis_cycle_pairing.standard_fallback(
                refs, cycles, cycle_segments, cycle_missing
            )
            charge_first = uncounted and cycles.empty
            paired = charge_first or mixed_runs is not None
        has_paired_navigation |= paired
        # The balance needs every preceding executed step, including uncounted halves.
        indexed_path = not (balance_view or paired or shade_quantities) and plan.path in {"indexed", "missing"}
        # A legacy index without time prefixes must use the complete timeline;
        # silently zeroing the selected range would produce false coordinates.
        if canonical_time and plan.complete and display_origin_time_s is None:
            indexed_path = False
        requested_cycles: tuple[int, ...] = ()
        include_display_only_rows = False
        if indexed_path:
            requested_cycles = time_capacity_path.requested_global_cycles(
                plan,
                explicit_cycles=settings["cycles"],
                cycle_start=settings["cycle_start"],
                cycle_end=settings["cycle_end"],
            )
            include_display_only_rows = time_capacity_path.should_include_display_only_rows(
                plan,
                requested_cycles,
            )
            indexed_available_columns = {
                column
                for source in plan.sources
                for column in source.index.get("raw_column_names", ())
            }
            requested_raw_columns = time_capacity_path.time_capacity_request_columns(
                indexed_available_columns,
                settings,
                precision=precision,
                compact=compact,
                protocol_active=protocol_context["active"],
            )
            with time_capacity_path.timed_stage(cell_diagnostics, "indexed_raw_access"):
                raw = time_capacity_path.load_indexed_time_capacity_raw(
                    plan,
                    requested_cycles,
                    requested_columns=requested_raw_columns,
                    diagnostics=cell_diagnostics,
                )
            if raw is None:
                indexed_path = False
                cell_diagnostics["path"] = "legacy"
                cell_diagnostics["fallback_reason"] = "indexed_read_unavailable"
                with time_capacity_path.timed_stage(cell_diagnostics, "legacy_full_raw_read"):
                    raw, segments, missing = stitch.stitch_raw(refs)
            else:
                segments = plan.segments
                missing = plan.missing
                source_facts = plan.source_facts
        else:
            with time_capacity_path.timed_stage(cell_diagnostics, "legacy_full_raw_read"):
                if mixed_runs is not None:
                    raw, segments, missing = mixed_runs.raw, mixed_runs.segments, []
                elif paired:
                    raw, segments, missing = analysis_cycle_pairing.measurements(refs, charge_first=charge_first)
                else:
                    raw, segments, missing = stitch.stitch_raw(refs)

        cell_diagnostics["raw_rows_loaded_before_filter"] = len(raw)
        if not indexed_path:
            # The compatibility reader has no row-group selection boundary;
            # record its full-frame materialization explicitly for the profiler.
            cell_diagnostics["raw_rows_materialized"] = len(raw)
            cell_diagnostics["row_groups_read"] = "full"
            cell_diagnostics["row_groups_total"] = "full"
            cycle_values = pd.to_numeric(raw.get("cycle", pd.Series(dtype="float64")), errors="coerce")
            if "display_only_cycle" in raw.columns:
                complete_row_mask = ~raw["display_only_cycle"].fillna(False).astype(bool)
            else:
                complete_row_mask = pd.Series(True, index=raw.index)
            complete_cycles = tuple(sorted({
                int(value)
                for value in cycle_values.loc[complete_row_mask].unique()
                if pd.notna(value) and int(value) > 0
            }))
            requested_cycles = time_capacity_path.requested_cycles_for_labels(
                complete_cycles,
                explicit_cycles=settings["cycles"],
                cycle_start=settings["cycle_start"],
                cycle_end=settings["cycle_end"],
            )
            include_display_only_rows = time_capacity_path.should_include_display_only_rows(
                plan,
                requested_cycles,
                available_cycles=complete_cycles,
            )
        cell_maximum = (max((segment.get("cycle_end") or 0 for segment in segments), default=0)
                        if indexed_path else max(complete_cycles, default=0))
        navigation_maximum = max(navigation_maximum, cell_maximum)
        if indexed_path:
            matched_files_by_quantity = {
                quantity: [] for quantity in canonical_cycling.VOLTAGE_QUANTITIES
            }
            source_by_hash = {source_file.hash: source_file for source_file in files}
            for source in plan.sources:
                availability = source.voltage_data_availability
                for quantity, column in canonical_cycling.VOLTAGE_QUANTITIES.items():
                    if availability.get(column) is True:
                        channel_availability[quantity] = True
                        source_file = source_by_hash.get(source.ref.file_hash)
                        if source_file is not None:
                            matched_files_by_quantity[quantity].append(source_file)
            local_roles, local_references = time_capacity_path.timed_call(
                cell_diagnostics,
                "voltage_capability_context",
                _resolve_time_capacity_voltage_context,
                files,
                matched_files_by_quantity,
                parser_versions=source_versions,
            )
        else:
            for quantity, column in canonical_cycling.VOLTAGE_QUANTITIES.items():
                if channel_availability[quantity] or column not in raw.columns:
                    continue
                if np.isfinite(
                    pd.to_numeric(raw[column], errors="coerce").to_numpy(dtype="float64")
                ).any():
                    channel_availability[quantity] = True
            local_roles, local_references = time_capacity_path.timed_call(
                cell_diagnostics,
                "voltage_capability_context",
                _time_capacity_voltage_context,
                raw,
                files,
                parser_versions=source_versions,
            )
        for quantity, column in canonical_cycling.VOLTAGE_QUANTITIES.items():
            has_data = (
                any(
                    source.voltage_data_availability.get(column) is True
                    for source in plan.sources
                )
                if indexed_path
                else column in raw.columns
                and np.isfinite(
                    pd.to_numeric(raw[column], errors="coerce").to_numpy(dtype="float64")
                ).any()
            )
            if has_data:
                channel_role_candidates[quantity].add(local_roles[quantity])
                channel_reference_candidates[quantity].add(local_references[quantity])
        descriptors = time_capacity_path.timed_call(
            cell_diagnostics,
            "source_descriptors",
            source_descriptors,
            files,
            segments,
            missing,
            raw,
            parser_versions=source_versions,
            source_facts=source_facts,
        )
        for h in missing_cache_notices(missing, online_only_hashes, unreadable_hashes):
            missing_identity = source_versions.get(h, "unknown")
            badges.append(
                {
                    "kind": "cache_missing",
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "detail": f"No raw cache at parser {missing_identity} for file {h[:12]}...",
                }
            )
        complete = stitch.stitch_metadata(raw)["complete"]
        if not complete and not left_out_only_online(missing, online_only_hashes):
            badges.append(
                {
                    "kind": "continuation_source_missing",
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "missing_source_hashes": missing,
                    "missing_source_positions": stitch.stitch_metadata(raw)[
                        "missing_positions"
                    ],
                    "detail": (
                        "The ordered Cell source chain is incomplete; the scientific "
                        "time/capacity trace was withheld until every source cache is available."
                    ),
                }
            )
        if raw.empty or "cycle" not in raw.columns or not complete:
            traces.append(
                {
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "label": unit["label"],
                    "group_id": unit["group_id"],
                    "group_name": unit["group_name"],
                    "excluded": exclusion_for_unit(exclusions, unit) is not None
                    or unit["group_id"] in hidden_group_ids,
                    "active_mass_mg": cell_active_mass_mg(cell),
                    "nominal_capacity_mah": cell_nominal_capacity_mah(cell),
                    "electrode_area_cm2": cell_electrode_area_cm2(cell),
                    "cycle": [],
                    "display_x": [],
                    "time_s": [],
                    "capacity_mah": [],
                    "capacity_mah_g": [],
                    "capacity_mah_cm2": [],
                    "voltage_v": [],
                    "current_ma": [],
                    "phase": [],
                    "status": [],
                    "derivative_x": [],
                    "derivative_y": [],
                    "segments": segments,
                    "source_descriptors": descriptors,
                    "source_cycle": [],
                    "source_boundary_indices": [],
                    "display_sampled": False,
                    "display_break_before": [],
                    "display_cycle_spans": {},
                    **(
                        {"display_x_cycle_origins": {}}
                        if (
                            settings["view"] == "voltage_current"
                            and settings["display_mode"] == "consecutive"
                            and settings["x_axis"]
                            in {"capacity_mah", "capacity_mah_g", "capacity_mah_cm2"}
                        )
                        else {}
                    ),
                }
            )
            if compact_ordinary_time:
                traces[-1].update({"sources": [], "source_index": []})
            else:
                traces[-1].update(
                    {
                        "source_position": [],
                        "source_filename": [],
                        "source_hash": [],
                    }
                )
            continue

        balance_badge, balance_stop_row = None, None
        if balance_view or time_capacity_shades.INVENTORY.intersection(shade_quantities):
            raw = charge_balance.trajectory(raw, include_half_cycle="half_cycle_mah" in shade_quantities)
            balance_settings = (computation.get("time_capacity") or {}).get("balance") or {}
            start_soc, reference_mah = charge_balance.calibration(balance_settings, cell.id)
            raw["estimated_soc_pct"] = (
                start_soc + 100 * raw["charge_balance_mah"] / reference_mah
                if start_soc is not None and reference_mah is not None else np.nan
            )
            if balance_view and raw["charge_balance_mah"].isna().any():
                balance_badge = {
                    "kind": "charge_balance_incomplete", "cell_id": cell.id, "cell_name": cell.name,
                    "detail": "Charge balance ends where recorded charge transfer can no longer be established.",
                }
                badges.append(balance_badge)
                # The balance is cumulative: it is unknown from its first gap on (Spec 123 D2).
                first_unknown = int(np.flatnonzero(raw["charge_balance_mah"].isna().to_numpy())[0])
                balance_stop_row = first_unknown - 1 if first_unknown > 0 else None
                if first_unknown == 0:
                    balance_badge["unknown_from_start"] = True

        if shade_quantities:
            raw, shade_domains, shade_catalogue = time_capacity_shades.project(
                raw, shade_quantities, clock=_continuous_time, derivative=_derivative_curve,
                display_coordinate=_time_capacity_display_x,
                settings=settings, mass_mg=cell_active_mass_mg(cell),
                area_cm2=settings["electrode_area_cm2"] or cell_electrode_area_cm2(cell),
                nominal_mah=cell_nominal_capacity_mah(cell),
            )
            shade_columns = {q: "_shade:" + q for q in shade_quantities if "_shade:" + q in raw}

        if (canonical_time or balance_view) and not indexed_path:
            raw = raw.sort_values(["_balance_row"] if balance_view else _time_capacity_sort_columns(raw), kind="stable")
            raw = _continuous_time(raw)
            time_prepared_before_filter = True
            origin_rows = raw["time_s"]
            if settings.get("time_reference") != "test_start":
                origin_rows = origin_rows[raw["cycle"] >= int(display_origin_cycle_start or 1)]
            finite_origin = origin_rows[np.isfinite(origin_rows)]
            display_origin_time_s = float(finite_origin.iloc[0]) if len(finite_origin) else None

        transform_needs = time_capacity_derived.TimeCapacityTransformNeeds.for_request(
            settings,
            precision=precision,
            compact=compact,
        )
        prepared_derived: pd.DataFrame | None = None
        if (
            indexed_path
            and plan.path == "indexed"
            and requested_cycles
            and calc_version == CALC_VERSION
            and transform_needs.phase_capacity
        ):
            with time_capacity_path.timed_stage(
                profile_diagnostics,
                "prepared_derived_read",
            ):
                prepared_derived = time_capacity_path.load_indexed_time_capacity_derived(
                    plan,
                    requested_cycles,
                    [
                        "phase_code",
                        *(["phase_capacity_mah"] if transform_needs.phase_capacity else []),
                    ],
                    diagnostics=cell_diagnostics,
                )

        with time_capacity_path.timed_stage(
            cell_diagnostics, "exact_cycle_filter_and_sort"
        ):
            balance_window = balance_view and not settings["cycles"] and bool(complete_cycles)
            if paired and not include_display_only_rows and not balance_window:
                raw = raw.loc[~raw["display_only_cycle"]]
            if balance_window:
                raw = raw.loc[time_capacity_derived.recorded_cycle_window(
                    raw["cycle"], int(settings["cycle_start"] or 1),
                    int(settings["cycle_end"] if settings["cycle_end"] is not None else complete_cycles[-1]),
                )]
            elif settings["cycles"]:
                raw = raw[
                    raw["cycle"].isin(settings["cycles"])
                    | (raw.get("display_only_cycle", False) & include_display_only_rows)
                ]
            else:
                if settings["cycle_start"] is not None:
                    raw = raw[
                        (raw["cycle"] >= int(settings["cycle_start"]))
                        | (raw.get("display_only_cycle", False) & include_display_only_rows)
                    ]
                if settings["cycle_end"] is not None:
                    raw = raw[
                        (raw["cycle"] <= int(settings["cycle_end"]))
                        | (raw.get("display_only_cycle", False) & include_display_only_rows)
                    ]

            raw = raw.sort_values(["_balance_row"] if balance_view else _time_capacity_sort_columns(raw), kind="stable")
            cell_diagnostics["selected_rows_before_transforms"] = len(raw)

        with time_capacity_path.timed_stage(
            cell_diagnostics, "continuous_time_phase_capacity"
        ):
            transform_rows = len(raw)
            if transform_needs.continuous_time:
                with time_capacity_path.timed_stage(
                    profile_diagnostics, "transform_continuous_time"
                ):
                    if not time_prepared_before_filter:
                        raw = _continuous_time(raw)
                    if canonical_time and indexed_path:
                        raw = _restore_time_capacity_cycle_times(raw, time_cycle_starts)
            _record_transform_profile(
                profile_diagnostics,
                "continuous_time",
                input_rows=transform_rows,
                output_rows=len(raw) if transform_needs.continuous_time else 0,
                consumed_by=tuple(
                    [
                        *(
                            ["time_axis"]
                            if settings["view"] == "voltage_current"
                            and settings["x_axis"] == "time"
                            else []
                        ),
                        *(["full_export"] if precision == "full" or not compact else []),
                    ]
                ),
            )

            with time_capacity_path.timed_stage(
                profile_diagnostics, "transform_source_boundaries"
            ):
                source_boundary_indices = (
                    np.flatnonzero(
                        raw["segment"].to_numpy()[1:]
                        != raw["segment"].to_numpy()[:-1]
                    )
                    + 1
                    if "segment" in raw.columns and len(raw) > 1
                    else np.array([], dtype="int64")
                )
            _record_transform_profile(
                profile_diagnostics,
                "source_boundaries",
                input_rows=len(raw),
                output_rows=len(source_boundary_indices),
                consumed_by=("provenance_output", "display_downsampling"),
            )

            if transform_needs.phase:
                aligned_prepared = (
                    _aligned_prepared_transform_values(
                        raw,
                        prepared_derived,
                        need_capacity=transform_needs.phase_capacity,
                    )
                    if prepared_derived is not None
                    else None
                )
                if aligned_prepared is not None:
                    phases, prepared_capacity = aligned_prepared
                    phase_source = "prepared"
                    capacity_source = "prepared" if transform_needs.phase_capacity else "not_needed"
                    cell_diagnostics["derived_access"] = "prepared"
                else:
                    cell_diagnostics["derived_access"] = (
                        "fallback" if transform_needs.phase_capacity else "not_needed"
                    )
                    with time_capacity_path.timed_stage(
                        profile_diagnostics, "transform_phase_classification"
                    ):
                        phases = _phase_from_raw(raw)
                    phase_source = "computed"
                    prepared_capacity = None
                    capacity_source = "computed" if transform_needs.phase_capacity else "not_needed"
            else:
                phases = []
                prepared_capacity = None
                phase_source = "not_needed"
                capacity_source = "not_needed"
                cell_diagnostics["derived_access"] = "not_needed"
            _record_transform_profile(
                profile_diagnostics,
                "phase_classification",
                input_rows=len(raw),
                output_rows=len(phases),
                consumed_by=("phase_output", "display_coordinate", "derivative")
                if transform_needs.phase
                else (),
            )

            if transform_needs.phase_capacity:
                if prepared_capacity is not None:
                    capacity = prepared_capacity
                else:
                    with time_capacity_path.timed_stage(
                        profile_diagnostics, "transform_phase_capacity"
                    ):
                        capacity = _phase_capacity(raw, phases)
            else:
                capacity = None
            capacity_consumers: list[str] = []
            if transform_needs.phase_capacity:
                if settings["view"] != "voltage_current":
                    capacity_consumers.append("derivative")
                elif settings["x_axis"] in {
                    "capacity_mah",
                    "capacity_mah_g",
                    "capacity_mah_cm2",
                }:
                    capacity_consumers.append("capacity_axis")
                if precision == "full" or not compact:
                    capacity_consumers.append("full_export")
            _record_transform_profile(
                profile_diagnostics,
                "phase_capacity",
                input_rows=len(raw),
                output_rows=len(capacity) if capacity is not None else 0,
                consumed_by=tuple(capacity_consumers),
            )
            if profile_diagnostics is not None:
                profile_diagnostics["phase_source"] = phase_source
                profile_diagnostics["phase_capacity_source"] = capacity_source

            with time_capacity_path.timed_stage(
                profile_diagnostics, "transform_capacity_metadata"
            ):
                active_mass_mg = cell_active_mass_mg(cell)
                nominal_capacity_mah = cell_nominal_capacity_mah(cell)
                electrode_area_cm2 = cell_electrode_area_cm2(cell)
            _record_transform_profile(
                profile_diagnostics,
                "capacity_metadata",
                input_rows=len(raw),
                output_rows=1,
                consumed_by=("capacity_normalization", "trace_metadata"),
            )

            active_mass_g = active_mass_mg / 1000.0 if active_mass_mg else None
            if transform_needs.specific_capacity:
                with time_capacity_path.timed_stage(
                    profile_diagnostics, "transform_specific_capacity"
                ):
                    capacity_g = (
                        capacity / active_mass_g
                        if capacity is not None and active_mass_g and active_mass_g > 0
                        else np.full(len(raw), np.nan)
                    )
            else:
                capacity_g = None
            _record_transform_profile(
                profile_diagnostics,
                "specific_capacity",
                input_rows=len(raw),
                output_rows=len(capacity_g) if capacity_g is not None else 0,
                consumed_by=tuple(
                    [
                        *(["derivative"] if settings["view"] != "voltage_current" and settings["derivative_specific"] else []),
                        *(
                            ["capacity_axis"]
                            if settings["view"] == "voltage_current" and settings["x_axis"] == "capacity_mah_g"
                            else []
                        ),
                        *(["full_export"] if precision == "full" or not compact else []),
                    ]
                ),
            )

            # A user-supplied area overrides the metadata; areal capacity is
            # area-normalised here so switching to it needs no client-side area.
            area_cm2 = settings["electrode_area_cm2"] or electrode_area_cm2
            if transform_needs.areal_capacity:
                with time_capacity_path.timed_stage(
                    profile_diagnostics, "transform_areal_capacity"
                ):
                    capacity_area = (
                        capacity / area_cm2
                        if capacity is not None and area_cm2 and area_cm2 > 0
                        else np.full(len(raw), np.nan)
                    )
            else:
                capacity_area = None
            _record_transform_profile(
                profile_diagnostics,
                "areal_capacity",
                input_rows=len(raw),
                output_rows=len(capacity_area) if capacity_area is not None else 0,
                consumed_by=tuple(
                    [
                        *(
                            ["capacity_axis"]
                            if settings["view"] == "voltage_current" and settings["x_axis"] == "capacity_mah_cm2"
                            else []
                        ),
                        *(["full_export"] if precision == "full" or not compact else []),
                    ]
                ),
            )

        with time_capacity_path.timed_stage(cell_diagnostics, "derivative"):
            derivative_x, derivative_y = _derivative_curve(
                raw, phases, capacity, capacity_g, settings, profile_diagnostics
            )

        with time_capacity_path.timed_stage(cell_diagnostics, "protocol_masking"):
            if protocol_context["active"]:
                has_step_column = "step_index" in raw.columns or "Step_Index" in raw.columns
                if not has_step_column and any(
                    step_indices
                    for modes in step_targets.values()
                    for step_indices in modes.values()
                ):
                    _add_protocol_badge(
                        protocol_context,
                        badges,
                        "protocol_mapping_unavailable",
                        "Raw step-index data is unavailable; protocol-segment row masking could not be applied.",
                        cell=cell,
                    )
                only_match = _protocol_row_mask(raw, step_targets, "only")
                plot_mask = _protocol_row_mask(raw, step_targets, "excluded")
                plot_mask |= _protocol_row_mask(raw, step_targets, "hidden")
                if protocol_context["only_active"]:
                    plot_mask |= ~only_match
            else:
                plot_mask = np.zeros(len(raw), dtype=bool)

        if shade_quantities and plot_mask.any() and shade_columns:
            raw = raw.copy()
            raw.loc[plot_mask, list(shade_columns.values())] = np.nan
        if balance_view:
            raw = raw.copy()
            raw.loc[plot_mask, ["charge_balance_mah", "estimated_soc_pct"]] = np.nan
            # A sparse cycle or protocol selection must not draw a line over omitted rows.
            balance_breaks = np.flatnonzero((np.diff(raw["_balance_row"]) != 1) | (plot_mask[1:] != plot_mask[:-1])) + 1

        materialized_voltage_channels = (
            settings["voltage_channels"]
            if settings["view"] == "voltage_current"
            else [settings["voltage_channel"]]
        )
        voltage_by_channel = {}
        for quantity in materialized_voltage_channels:
            voltage_column = canonical_cycling.VOLTAGE_QUANTITIES[quantity]
            voltage_by_channel[quantity] = (
                raw[voltage_column].to_numpy(dtype="float64").copy()
                if voltage_column in raw.columns
                else np.full(len(raw), np.nan)
            )
        voltage = voltage_by_channel.get(
            settings["voltage_channel"],
            np.full(len(raw), np.nan),
        )
        current = (
            raw["current_ma"].to_numpy(dtype="float64").copy()
            if "current_ma" in raw.columns
            else np.full(len(raw), np.nan)
        )
        derived_cv_current = (
            time_capacity_derived_cv_current(raw)
            if settings["view"] == "voltage_current"
            else None
        )
        # Hidden protocol steps still establish the physical end of their charge.
        # The arrays below are copied before exclusions are applied for presentation.
        overlap_capacities = (capacity, capacity_g, capacity_area)
        with time_capacity_path.timed_stage(
            profile_diagnostics, "transform_plot_array_materialization"
        ):
            capacity = capacity.copy() if capacity is not None else None
            capacity_g = capacity_g.copy() if capacity_g is not None else None
            capacity_area = capacity_area.copy() if capacity_area is not None else None
            derivative_x = derivative_x.copy()
            derivative_y = derivative_y.copy()
            for values in (
                *voltage_by_channel.values(),
                voltage,
                current,
                derived_cv_current,
                capacity,
                capacity_g,
                capacity_area,
                derivative_x,
                derivative_y,
            ):
                if values is None:
                    continue
                values[plot_mask] = np.nan
        _record_transform_profile(
            profile_diagnostics,
            "plot_array_materialization",
            input_rows=len(raw),
            output_rows=len(raw),
            consumed_by=("response_projection",),
        )
        with time_capacity_path.timed_stage(cell_diagnostics, "display_coordinate"):
            if balance_view:
                if settings["x_axis"] == "capacity_mah":
                    display_x = raw["charge_throughput_mah"].to_numpy(dtype=float)
                else:
                    factor = time_capacity_derived.SECONDS_PER_PLOT_TIME_UNIT.get(settings.get("time_unit"), 1.0)
                    display_x = (raw["time_s"].to_numpy(dtype=float) - (display_origin_time_s or 0.)) / factor
                if balance_badge is not None and balance_stop_row is not None:
                    # Where the last supported sample is drawn, when it is inside the shown window.
                    stop = np.flatnonzero((raw["_balance_row"].to_numpy() == balance_stop_row) & ~plot_mask)
                    if stop.size and np.isfinite(display_x[stop[0]]):
                        balance_badge["stop_x"] = float(display_x[stop[0]])
            else:
                coordinate_capacities = (
                    (capacity, capacity_g, capacity_area)
                    if settings["display_mode"] == "consecutive" else overlap_capacities
                )
                display_x = _time_capacity_display_x(
                    raw, phases, *coordinate_capacities, settings,
                    origin_cycle_start=display_origin_cycle_start,
                    origin_time_s=display_origin_time_s,
                    origin_capacity=(display_origin_capacity_by_cell or {}).get(cell.id),
                )
                if settings["display_mode"] != "consecutive" and settings["x_axis"] != "time":
                    display_x[plot_mask] = np.nan
        display_x_cycle_origins = (
            {
                str(cycle): float(value)
                for cycle, value in _time_capacity_display_cycle_origins(
                    raw, display_x
                ).items()
            }
            if (
                settings["view"] == "voltage_current"
                and settings["display_mode"] == "consecutive"
                and settings["x_axis"]
                in {"capacity_mah", "capacity_mah_g", "capacity_mah_cm2"}
            )
            else {}
        )
        display_cycle_spans = time_capacity_cycle_spans(raw["cycle"].to_numpy(), display_x) if not refinement else {}
        display_row_indices = None
        window_break_rows = balance_breaks if balance_view else None
        if (
            refinement
            and refinement_viewport_x_min is not None
            and refinement_viewport_x_max is not None
        ):
            window = np.isfinite(display_x)
            window &= display_x >= float(refinement_viewport_x_min)
            window &= display_x <= float(refinement_viewport_x_max)
            take = np.flatnonzero(window)
            raw = raw.iloc[take].reset_index(drop=True)
            display_row_indices = take
            window_break_rows = take[np.flatnonzero(np.diff(take) != 1) + 1]
            display_x = display_x[take]
            phases = [phases[i] for i in take] if phases else []
            plot_mask = plot_mask[take]
            voltage_by_channel = {
                quantity: values[take]
                for quantity, values in voltage_by_channel.items()
            }
            voltage = voltage[take]
            current = current[take]
            derived_cv_current = derived_cv_current[take] if derived_cv_current is not None else None
            capacity = capacity[take] if capacity is not None else None
            capacity_g = capacity_g[take] if capacity_g is not None else None
            capacity_area = capacity_area[take] if capacity_area is not None else None
            derivative_x = derivative_x[take]
            derivative_y = derivative_y[take]
            source_boundary_indices = (
                np.flatnonzero(
                    raw["segment"].to_numpy()[1:]
                    != raw["segment"].to_numpy()[:-1]
                )
                + 1
                if "segment" in raw.columns and len(raw) > 1
                else np.array([], dtype="int64")
            )
        # Full precision is used by scientific data export. It must retain
        # every selected-channel row even when the compact response shape
        # omits arrays that the exporter does not consume.
        selected_display_count = len(raw)
        shade_unknown_before = {}
        export_rows = None
        if display_x_range is not None and not (precision == "full" or not compact):
            # Keep one neighbour outside the range on each side so lines reach the frame.
            inside = np.isfinite(display_x) & (display_x >= display_x_range[0]) & (display_x <= display_x_range[1])
            export_rows = inside.copy()
            export_rows[1:] |= inside[:-1]
            export_rows[:-1] |= inside[1:]
            # A curve that leaves the range and re-enters it must not be joined
            # across the omitted rows, as in viewport refinement.
            kept = np.flatnonzero(export_rows)
            reentries = kept[1:][np.diff(kept) != 1]
            if reentries.size:
                window_break_rows = (
                    reentries if window_break_rows is None
                    else np.union1d(np.asarray(window_break_rows, dtype="int64"), reentries)
                )
        if (len(raw) > display_max or export_rows is not None) and not (precision == "full" or not compact):
            envelope_series = (
                [derivative_x, derivative_y]
                if settings["view"] != "voltage_current"
                else [*(list(voltage_by_channel.values()) or [voltage]), current]
            )
            if derived_cv_current is not None:
                envelope_series.append(derived_cv_current)
            primary_values = derivative_y if settings["view"] != "voltage_current" else voltage
            if balance_view:
                primary_values = raw["charge_balance_mah"].to_numpy(dtype=float)
                envelope_series = [primary_values, voltage, current]
            if shade_quantities:
                envelope_series.extend(raw[col].to_numpy(dtype=float) for col in shade_columns.values())
            if settings["view"] == "voltage_current" and voltage_by_channel:
                visible_voltage_values = np.zeros(len(raw), dtype=bool)
                for values in voltage_by_channel.values():
                    visible_voltage_values |= np.isfinite(values)
                visible_values = ~plot_mask & visible_voltage_values
            else:
                visible_values = ~plot_mask & np.isfinite(primary_values)
            with time_capacity_path.timed_stage(cell_diagnostics, "display_downsampling"):
                if export_rows is None:
                    take = _downsample_indices(
                        len(raw), display_max, visible_values, envelope_series
                    )
                else:
                    rows = np.flatnonzero(export_rows)
                    take = rows[_downsample_indices(
                        len(rows), display_max, visible_values[rows],
                        [np.asarray(values)[rows] for values in envelope_series],
                    )] if rows.size else rows
            with time_capacity_path.timed_stage(
                profile_diagnostics, "display_post_downsample_materialization"
            ):
                boundaries = source_boundary_indices
                if shade_quantities:
                    boundaries = np.union1d(boundaries, time_capacity_shades.transition_rows(
                        raw, shade_columns, max(1, display_max // 4),
                    ))
                if balance_view:
                    measured_current = np.isfinite(current)
                    current_edges = np.flatnonzero(measured_current[1:] != measured_current[:-1]) + 1
                    boundaries = np.union1d(np.union1d(boundaries, balance_breaks), current_edges)
                extra = np.asarray(time_capacity_boundary_sample_rows(raw, boundaries), dtype="int64")
                if settings["view"] == "voltage_current" and settings["display_mode"] != "consecutive":
                    extra = np.union1d(extra, time_capacity_overlap_endpoints(
                        raw["cycle"], phases, display_x, visible_values, display_max,
                    ))
                extra = np.union1d(extra, time_capacity_window_cv_hold_rows(
                    derived_cv_current, display_max, export_rows,
                ))
                if export_rows is not None:
                    extra = extra[export_rows[extra]]
                take = np.union1d(take, extra).astype("int64")
                separators = time_capacity_cv_hold_separators(derived_cv_current, take)
                if export_rows is not None:
                    separators = separators[export_rows[separators]]
                take = np.union1d(take, separators).astype("int64")
                if shade_quantities:
                    shade_unknown_before = time_capacity_shades.unknown_intervals(raw, shade_columns, take)
                raw = raw.iloc[take]
                display_row_indices = take if display_row_indices is None else display_row_indices[take]
                display_x = display_x[take]
                phases = [phases[i] for i in take] if phases else []
                voltage_by_channel = {
                    quantity: values[take]
                    for quantity, values in voltage_by_channel.items()
                }
                voltage = voltage[take]
                current = current[take]
                derived_cv_current = derived_cv_current[take] if derived_cv_current is not None else None
                capacity = capacity[take] if capacity is not None else None
                capacity_g = capacity_g[take] if capacity_g is not None else None
                capacity_area = capacity_area[take] if capacity_area is not None else None
                derivative_x = derivative_x[take]
                derivative_y = derivative_y[take]
                source_boundary_indices = np.flatnonzero(
                    raw["segment"].to_numpy()[1:] != raw["segment"].to_numpy()[:-1]
                ) + 1
        else:
            source_boundary_indices = np.flatnonzero(
                raw["segment"].to_numpy()[1:] != raw["segment"].to_numpy()[:-1]
            ) + 1 if "segment" in raw.columns and len(raw) > 1 else np.array([], dtype="int64")

        # Compact interactive responses only return the bounded display frame.
        # Build row-aligned provenance after downsampling so discarded raw rows
        # do not pay for list construction that cannot reach the client.
        with time_capacity_path.timed_stage(
            profile_diagnostics, "transform_source_provenance"
        ):
            source_values = (
                compact_source_columns(raw, files)
                if compact_ordinary_time
                else source_columns(raw, files)
            )
        _record_transform_profile(
            profile_diagnostics,
            "source_provenance",
            input_rows=len(raw),
            output_rows=len(raw),
            consumed_by=("provenance_output",),
        )

        full_precision = precision == "full" or not compact
        is_derivative = settings["view"] in {"dqdv", "dvdq"}
        x_axis = settings["x_axis"]
        include_time = (
            not compact
            or (balance_view and full_precision)
            or not is_derivative
            and x_axis == "time"
            and settings["display_mode"] != "consecutive"
        )
        total_returned_points += len(raw)

        trace_projection_started = perf_counter() if profile_diagnostics is not None else None
        exclusion = exclusion_for_unit(exclusions, unit)
        group_hidden = unit["group_id"] in hidden_group_ids
        traces.append(
            {
                "cell_id": cell.id,
                "cell_name": cell.name,
                "label": unit["label"],
                "group_id": unit["group_id"],
                "group_name": unit["group_name"],
                "excluded": exclusion is not None or group_hidden,
                "active_mass_mg": active_mass_mg,
                "nominal_capacity_mah": nominal_capacity_mah,
                "electrode_area_cm2": electrode_area_cm2,
                "cycle": _jsonsafe_int(raw["cycle"].to_numpy()),
                "display_x": _jsonsafe_plot(display_x, None if full_precision else 6),
                **({
                    "shade_values": {q: _jsonsafe_plot(raw[col], None) for q, col in shade_columns.items()},
                    "shade_domains": shade_domains,
                    "shade_recorded": shade_catalogue,
                    **({"shade_unknown_before": shade_unknown_before} if shade_unknown_before else {}),
                } if shade_quantities else {}),
                **({
                    "charge_balance_mah": _jsonsafe_plot(raw["charge_balance_mah"], None if full_precision else 8),
                    "estimated_soc_pct": _jsonsafe_plot(raw["estimated_soc_pct"], None if full_precision else 7),
                    "charge_throughput_mah": _jsonsafe_plot(raw["charge_throughput_mah"], None if full_precision else 8),
                    "balance_reference_mah": reference_mah,
                    "balance_start_soc_pct": start_soc,
                } if balance_view else {}),
                **time_capacity_sampling_metadata(display_row_indices, selected_display_count, window_break_rows, raw=raw),
                **({"display_cycle_spans": display_cycle_spans} if not refinement else {}),
                **(
                    {"display_x_cycle_origins": display_x_cycle_origins}
                    if (
                        settings["view"] == "voltage_current"
                        and settings["display_mode"] == "consecutive"
                        and settings["x_axis"]
                        in {"capacity_mah", "capacity_mah_g", "capacity_mah_cm2"}
                    )
                    else {}
                ),
                "time_s": (
                    _jsonsafe_plot(raw["time_s"].to_numpy(), None if full_precision else 3)
                    if include_time and "time_s" in raw.columns
                    else []
                ),
                "capacity_mah": (
                    _jsonsafe_plot(capacity, None if full_precision else 6)
                    if not compact or (not is_derivative and not balance_view and x_axis == "capacity_mah")
                    else []
                ),
                "capacity_mah_g": (
                    _jsonsafe_plot(capacity_g, None if full_precision else 5)
                    if not compact or (not is_derivative and x_axis == "capacity_mah_g")
                    else []
                ),
                "capacity_mah_cm2": (
                    _jsonsafe_plot(capacity_area, None if full_precision else 5)
                    if not compact or (not is_derivative and x_axis == "capacity_mah_cm2")
                    else []
                ),
                "voltage_v": _jsonsafe_plot(voltage, None if full_precision else 5) if not compact or not is_derivative else [],
                **(
                    {
                        "voltage_v_by_channel": {
                            quantity: _jsonsafe_plot(values, None if full_precision else 5)
                            for quantity, values in voltage_by_channel.items()
                        }
                    }
                    if not is_derivative and len(settings["voltage_channels"]) > 1
                    else {}
                ),
                "current_ma": _jsonsafe_plot(current, None if full_precision else 5) if not compact or not is_derivative else [],
                **(
                    {"derived_cv_current_ma": _jsonsafe_plot(derived_cv_current, None if full_precision else 5)}
                    if derived_cv_current is not None
                    else {}
                ),
                "phase": phases,
                "status": _textsafe(raw["status"]) if not compact and "status" in raw.columns else [],
                "derivative_x": _jsonsafe_plot(derivative_x, None if full_precision else 7) if not compact or is_derivative else [],
                "derivative_y": _jsonsafe_plot(derivative_y, None if full_precision else 7) if not compact or is_derivative else [],
                "segments": segments,
                "source_descriptors": descriptors,
                **source_values,
                "source_boundary_indices": [int(index) for index in source_boundary_indices],
            }
        )
        if trace_projection_started is not None:
            profile_diagnostics.setdefault("stages", {})["compact_trace_object_projection"] = (
                profile_diagnostics.setdefault("stages", {}).get(
                    "compact_trace_object_projection", 0.0
                )
                + perf_counter() - trace_projection_started
            )
        if progress:
            progress(
                unit_index,
                total_units,
                cell.name,
                "Re-parsed from source" if reparsed else "Read from cache",
            )

    if previous_cell_diagnostics is not None and previous_cell_started is not None:
        _finish_time_capacity_cell_profile(
            previous_cell_diagnostics,
            previous_cell_started,
        )

    finalization_started = perf_counter()
    _append_unmatched_protocol_badges(protocol_context, badges)

    for miss in missing_refs:
        badges.append(
            {
                "kind": "missing_reference",
                "detail": f"Selection references {miss['kind']} #{miss['ref_id']}, which no longer exists.",
            }
        )

    default_roles = {
        "voltage": "cell",
        "working_potential": "working_vs_reference",
        "counter_potential": "counter_vs_reference",
    }
    voltage_channels = {}
    for quantity in canonical_cycling.VOLTAGE_QUANTITIES:
        role_candidates = channel_role_candidates[quantity]
        if not role_candidates:
            role = default_roles[quantity]
        elif len(role_candidates) == 1:
            role = next(iter(role_candidates))
        else:
            role = canonical_cycling.MIXED_VOLTAGE_ROLE
        references = channel_reference_candidates[quantity]
        reference = (
            next(iter(references))
            if len(references) == 1 and next(iter(references)) is not None
            else None
        )
        item = {
            "available": channel_availability[quantity],
            "label": canonical_cycling.voltage_quantity_label(
                quantity,
                role=role,
                reference_electrode=reference,
            ),
            "role": role,
        }
        if reference is not None and role != canonical_cycling.MIXED_VOLTAGE_ROLE:
            item["reference_electrode"] = reference
        voltage_channels[quantity] = item

    result = {
        "computed_at": now_iso(),
        "type": spec.get("type", "cycling"),
        "parser_version": display_parser_version(all_pinned_versions),
        "calc_version": calc_version,
        "current_parser_version": display_parser_version(all_current_versions),
        "current_calc_version": CALC_VERSION,
        "settings": settings,
        "cell_traces": traces,
        **({"paired_cycle_max": navigation_maximum} if has_paired_navigation else {}),
        "badges": badges,
        # Spec 040.4: data-driven, per-selection availability — never a
        # static per-format declaration — so the frontend can offer exactly
        # the electrode potentials that actually have data for the samples
        # currently selected, and nothing else.
        "voltage_channels": voltage_channels,
        "rendering": {
            "viewport_width": width,
            "configured_max_points_per_cell": configured_max,
            "max_points_per_cell": display_max,
            "total_points": total_returned_points,
            "precision": precision,
            "compact": compact,
        },
    }
    global_finalization_ms = (perf_counter() - finalization_started) * 1000.0
    if access_diagnostics is not None:
        cell_jobs_ms = sum(
            float(cell.get("cell_job_wall_ms", 0.0))
            for cell in access_diagnostics.get("cells", [])
            if isinstance(cell, dict)
            and isinstance(cell.get("cell_job_wall_ms"), (int, float))
            and not isinstance(cell.get("cell_job_wall_ms"), bool)
        )
        engine_total_ms = (perf_counter() - engine_started) * 1000.0
        residual_ms = max(
            0.0,
            engine_total_ms - owner_setup_ms - cell_jobs_ms - global_finalization_ms,
        )
        access_diagnostics["engine"] = {
            "total_ms": engine_total_ms,
            "owner_setup_ms": owner_setup_ms,
            "cell_jobs_ms": cell_jobs_ms,
            "global_finalization_ms": global_finalization_ms,
            "residual_ms": residual_ms,
        }
    return result


def build_provenance(result: dict) -> dict:
    return {
        "computed_at": result["computed_at"],
        "parser_version": result["parser_version"],
        "calc_version": result["calc_version"],
        "sources": result["sources"],
    }
