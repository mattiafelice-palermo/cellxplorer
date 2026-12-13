"""Cycles-family computation without an ``Analysis`` row (Spec 126.2).

The Cycles compute route and the MCP read tools share the same miss path and the
same result cache. The route keeps everything request-shaped (job entries, HTTP
errors, the byte-splicing fast path, provenance saving); this module owns only
"given a spec and provenance, produce the result and store it".
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.orm import Session

FAMILY = "cycles"
ProgressCallback = Callable[[int, int, str, str], None]


def _engine():
    from . import analysis_engine

    return analysis_engine


def compute_cycles_miss(
    db: Session,
    spec: dict,
    provenance: dict | None,
    *,
    recompute: bool = False,
    background: bool = False,
    progress: ProgressCallback | None = None,
    engine_module: Any = None,
) -> dict:
    """Compute one Cycles result (cache already known to have missed).

    ``engine_module`` is the seam the compute route uses to keep its own
    ``engine`` binding authoritative; callers without one get the real engine.
    """
    from . import analysis_family_workers
    from .process_priority import background_thread_priority

    engine = engine_module if engine_module is not None else _engine()
    with background_thread_priority(background):
        # Resolve the owner context once and reuse it for the promoted
        # threshold decision, the worker helper and the serial fallback.
        request_context = engine.build_analysis_request_context(
            db,
            spec,
            provenance,
            use_current_versions=recompute,
        )
        result = analysis_family_workers.try_compute_family(
            db,
            spec,
            provenance,
            family=FAMILY,
            use_current_versions=recompute,
            request_context=request_context,
            progress=progress,
        )
        if result is None:
            result = engine.compute(
                db,
                spec,
                provenance,
                use_current_versions=recompute,
                request_context=request_context,
                progress=progress,
            )
    return result


def compute_cycles_result(
    db: Session,
    spec: dict,
    provenance: dict | None = None,
    *,
    background: bool = True,
    recompute: bool = False,
    progress: ProgressCallback | None = None,
) -> dict:
    """Return the Cycles result for ``spec`` through the shared result cache.

    Mirrors the route's non-fast-path: same cache key, same refresh of
    availability badges on a hit, same store on a miss. The returned dict carries
    ``data_signature``. Raises ``CanonicalCyclingUnavailable`` when a selected
    source has no canonical cycling rows.
    """
    from . import analysis_cache, analysis_refresh

    revision = analysis_refresh.require_current(db, spec)
    engine = _engine()
    detail = engine.canonical_cycling_capability(db, spec)
    if detail is not None:
        raise engine.CanonicalCyclingUnavailable(detail)
    key = analysis_cache.result_key(
        db, FAMILY, spec, provenance, use_current_versions=recompute
    )
    result = None if recompute else analysis_cache.load_result(FAMILY, key)
    if result is not None:
        engine.refresh_availability_badges(db, spec, result)
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.upgrade_result_format(FAMILY, key, result)
    else:
        result = compute_cycles_miss(
            db,
            spec,
            provenance,
            recompute=recompute,
            background=background,
            progress=progress,
        )
        result["cache_status"] = "miss"
        result["data_signature"] = key
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.store_result(FAMILY, key, result)
    result["data_signature"] = key
    return result
