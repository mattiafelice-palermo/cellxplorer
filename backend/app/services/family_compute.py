"""Protocol-derived family computation without an ``Analysis`` row (Spec 126.8).

Steps, DCIR, chargeability and rate capability each have a compute route in
``routers/analyses.py``. That route keeps everything request-shaped (job entries,
the byte-splicing cache fast path, HTTP errors); this module owns the part the
MCP tools share with it: "given a spec and provenance, run the guards, find the
result in the cache, otherwise compute and store it". It is the sibling of
``cycles_compute`` and is deliberately small: no new scientific code lives here.
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.orm import Session

FAMILIES = ("steps", "dcir", "chargeability", "rate_capability")
ProgressCallback = Callable[[int, int, str, str], None]


class ProtocolGuardRefused(Exception):
    """The protocol guard refused the selection; ``detail`` is the route's 422 body."""

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message") or "This selection cannot be analysed."))
        self.detail = detail


def _engine():
    from . import analysis_engine

    return analysis_engine


def compute_family_miss(
    db: Session,
    family: str,
    spec: dict,
    provenance: dict | None,
    *,
    request_context: Any,
    recompute: bool = False,
    background: bool = False,
    progress: ProgressCallback | None = None,
    engine_module: Any = None,
) -> dict:
    """Compute one family result (the cache is already known to have missed).

    ``engine_module`` is the seam the compute routes use to keep their own
    ``engine`` binding authoritative; callers without one get the real engine.
    """
    from . import analysis_family_workers
    from .process_priority import background_thread_priority

    if family not in FAMILIES:
        raise ValueError(f"Unsupported family '{family}'.")
    engine = engine_module if engine_module is not None else _engine()
    with background_thread_priority(background):
        if family == "chargeability":
            from . import chargeability

            return chargeability.compute(
                db,
                spec,
                provenance,
                use_current_versions=recompute,
                progress=progress,
                request_context=request_context,
            )
        result = analysis_family_workers.try_compute_family(
            db,
            spec,
            provenance,
            family=family,
            use_current_versions=recompute,
            request_context=request_context,
            progress=progress,
        )
        if result is not None:
            return result
        if family == "steps":
            return engine.compute_steps(
                db,
                spec,
                provenance,
                use_current_versions=recompute,
                progress=progress,
                request_context=request_context,
            )
        if family == "dcir":
            return engine.compute_dcir(
                db,
                spec,
                provenance,
                use_current_versions=recompute,
                progress=progress,
                request_context=request_context,
            )
        from . import rate_capability

        return rate_capability.compute(
            db,
            spec,
            provenance,
            use_current_versions=recompute,
            progress=progress,
            request_context=request_context,
        )


def compute_family_result(
    db: Session,
    family: str,
    spec: dict,
    provenance: dict | None = None,
    *,
    background: bool = True,
    recompute: bool = False,
    progress: ProgressCallback | None = None,
) -> dict:
    """Return the ``family`` result for ``spec`` through the shared result cache.

    Mirrors the route's non-fast-path: the same guards, cache key, refresh of the
    availability badges on a hit and store on a miss. The result carries
    ``data_signature``. Raises ``CanonicalCyclingUnavailable`` when a selected
    source has no canonical cycling rows and ``ProtocolGuardRefused`` for
    restarted (multi-source) or permissive-MPR Cells.
    """
    from . import analysis_cache, analysis_refresh

    revision = analysis_refresh.require_current(db, spec)
    engine = _engine()
    request_context = engine.build_analysis_request_context(
        db, spec, provenance, use_current_versions=recompute, family=family,
    )
    detail = engine.canonical_cycling_capability(db, spec, request_context=request_context)
    if detail is not None:
        raise engine.CanonicalCyclingUnavailable(detail)
    refused = engine.protocol_analysis_guard(db, spec, family, request_context=request_context)
    if refused is not None:
        raise ProtocolGuardRefused(refused)
    key = analysis_cache.result_key(
        db, family, spec, provenance, use_current_versions=recompute, request_context=request_context
    )
    result = None if recompute else analysis_cache.load_result(family, key)
    if result is not None:
        engine.refresh_availability_badges(db, spec, result, request_context=request_context)
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.upgrade_result_format(family, key, result)
    else:
        result = compute_family_miss(
            db,
            family,
            spec,
            provenance,
            request_context=request_context,
            recompute=recompute,
            background=background,
            progress=progress,
        )
        result["cache_status"] = "miss"
        result["data_signature"] = key
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.store_result(family, key, result)
    result["data_signature"] = key
    return result


def dcir_protocol_candidates(
    db: Session,
    spec: dict,
    *,
    min_rest_s: float,
    max_pulse_s: float,
    min_ratio: float,
) -> dict:
    """Selected protocol families and assisted DCIR candidates (the ``dcir-protocols`` route's body).

    The caller has already run the canonical-cycling and protocol guards.
    """
    from . import dcir
    from . import protocol as protocol_service

    engine = _engine()
    units, _missing = engine.resolve_selection(db, spec)
    cells = list({unit["cell"].id: unit["cell"] for unit in units}.values())
    engine.preload_cell_sources(db, cells)
    scalar_metadata = engine.load_scalar_metadata(db, cells)
    families: dict[str, dict] = {}
    for cell in cells:
        nominal = engine.cell_nominal_capacity_mah(cell, scalar_metadata.get(cell.id))
        _hashes, files = engine.cell_ordered_hashes(db, cell)
        for source_file in files:
            protocol = protocol_service.reconstruct_protocol(source_file.header_meta, nominal)
            signature = str(protocol.get("signature") or "")
            if not signature:
                continue
            family = families.setdefault(
                signature,
                {
                    "signature": signature,
                    "protocol": protocol,
                    "cell_ids": [],
                    "cell_names": [],
                    "files": [],
                },
            )
            if cell.id not in family["cell_ids"]:
                family["cell_ids"].append(cell.id)
                family["cell_names"].append(cell.name)
            family["files"].append(
                {
                    "cell_id": cell.id,
                    "cell_name": cell.name,
                    "filename": source_file.filename,
                }
            )
    candidates: list[dict] = []
    for family in families.values():
        for candidate in dcir.detect_candidates(
            family["protocol"],
            min_rest_s=min_rest_s,
            max_pulse_s=max_pulse_s,
            min_ratio=min_ratio,
        ):
            candidates.append(
                {
                    **candidate,
                    "compatible_cell_ids": family["cell_ids"],
                    "compatible_cell_names": family["cell_names"],
                }
            )
    return {"protocols": list(families.values()), "candidates": candidates}
