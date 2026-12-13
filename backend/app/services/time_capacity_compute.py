"""Time/Capacity computation without an ``Analysis`` row (Spec 126.9).

The Time/Capacity compute route keeps everything request-shaped (job entries, the
byte-splicing cache fast path, profiling, HTTP errors). This module owns the part
the MCP tools share with it: the scientific request spec the card sends, the
cache keys of an ordinary overview request, the engine call of a cache miss, and
the full-detail rows of an image export. It adds no scientific code; the route's
miss branch and ``/time-capacity/figure`` call these functions, so the assistant
and the card cannot drift apart. Sibling of ``family_compute`` and ``cycles_compute``.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

from sqlalchemy.orm import Session

ProgressCallback = Callable[[int, int, str, str], None]
# The card's ordinary overview request (savedPlotExportSource.timeCapacitySource, the saved-plot
# data signature): sharing these options shares the result cache with the app.
OVERVIEW_OPTIONS = {"viewport_width": 1200, "precision": "standard", "compact": True}


def _engine():
    from . import analysis_engine

    return analysis_engine


def uses_continuous_time(config: dict) -> bool:
    """``timeCapacityUsesContinuousTime`` (``timeCapacityQueryPolicy.ts``)."""
    return (
        (config.get("x_axis") or "time") == "time"
        and (config.get("view") or "voltage_current") == "voltage_current"
        and (config.get("display_mode") or "consecutive") == "consecutive"
        and config.get("time_reference") == "test_start"
    )


def scientific_spec(spec: dict) -> dict:
    """The spec the card sends for the scientific query (``timeCapacityScientificRequestSpec``).

    Sample visibility is a display filter: the exclusions and hidden groups are cleared so
    hiding a sample does not change the result or its cache key, and continuous test time
    uses every cycle without overwriting the saved navigation range.
    """
    out = copy.deepcopy(spec)
    selection = out.setdefault("selection", {})
    selection["exclusions"] = []
    selection["hidden_replicate_group_ids"] = []
    config = (out.get("computation") or {}).get("time_capacity")
    if isinstance(config, dict) and uses_continuous_time(config):
        config.update(cycle_start=None, cycle_end=None, cycles=[])
    return out


def compute_time_capacity_miss(
    db: Session,
    spec: dict,
    provenance: dict | None,
    *,
    request_context: Any,
    recompute: bool = False,
    viewport_width: int | None = None,
    precision: str = "standard",
    compact: bool = False,
    background: bool = False,
    progress: ProgressCallback | None = None,
    display_origin_cycle_start: int | None = None,
    access_diagnostics: dict | None = None,
    engine_module: Any = None,
) -> dict:
    """Compute one Time/Capacity result (the cache is already known to have missed).

    ``engine_module`` is the seam the compute route uses to keep its own ``engine``
    binding authoritative; callers without one get the real engine.
    """
    from . import cache
    from .process_priority import background_thread_priority

    engine = engine_module if engine_module is not None else _engine()
    options: dict[str, Any] = {
        "use_current_versions": recompute,
        "viewport_width": viewport_width,
        "precision": precision,
        "compact": compact,
        "progress": progress,
        "request_context": request_context,
        "display_origin_cycle_start": display_origin_cycle_start,
    }
    if access_diagnostics is not None:
        options["access_diagnostics"] = access_diagnostics
    with background_thread_priority(background), cache.background_layout_reads(background):
        return engine.compute_time_capacity(db, spec, provenance, **options)


def compute_figure_rows(
    db: Session,
    spec: dict,
    provenance: dict | None,
    *,
    x_range: tuple[float, float] | None,
    max_points_per_cell: int,
    request_context: Any = None,
    engine_module: Any = None,
) -> dict:
    """The drawn rows inside an image export's x range at the image's resolution (Spec 123 D8).

    Shared by ``POST /analyses/{id}/time-capacity/figure`` and the AI figure request. The
    caller has run the canonical-cycling guard; the result is never cached.
    """
    engine = engine_module if engine_module is not None else _engine()
    return engine.compute_time_capacity(
        db,
        spec,
        provenance,
        precision="standard",
        compact=True,
        request_context=request_context,
        display_x_range=x_range,
        display_max_points=max_points_per_cell,
    )


def compute_overview_result(
    db: Session,
    spec: dict,
    provenance: dict | None = None,
    *,
    background: bool = True,
    recompute: bool = False,
    progress: ProgressCallback | None = None,
) -> dict:
    """The card's overview result for ``spec`` through the shared result cache.

    ``spec`` is the plot's full spec; the scientific request spec is derived here. Mirrors
    the route's non-fast-path: the same guard, request context, cache keys (ordinary compact
    request), refresh of the availability badges on a hit and store on a miss. The result
    carries ``data_signature``. Raises ``CanonicalCyclingUnavailable`` when a selected source
    has no canonical cycling rows.
    """
    from . import analysis_cache, analysis_refresh

    revision = analysis_refresh.require_current(db, spec)
    engine = _engine()
    spec = scientific_spec(spec)
    request_context = engine.build_analysis_request_context(
        db, spec, provenance, use_current_versions=recompute
    )
    detail = engine.canonical_cycling_capability(db, spec, request_context=request_context)
    if detail is not None:
        raise engine.CanonicalCyclingUnavailable(detail)
    source_signature, key = analysis_cache.time_capacity_keys(
        db,
        spec,
        provenance,
        use_current_versions=recompute,
        request_options=dict(OVERVIEW_OPTIONS),
        request_context=request_context,
    )
    result = None if recompute else analysis_cache.load_result("time_capacity", key)
    if result is not None:
        engine.refresh_availability_badges(db, spec, result, request_context=request_context)
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.upgrade_result_format("time_capacity", key, result)
    else:
        result = compute_time_capacity_miss(
            db,
            spec,
            provenance,
            request_context=request_context,
            recompute=recompute,
            viewport_width=OVERVIEW_OPTIONS["viewport_width"],
            precision=OVERVIEW_OPTIONS["precision"],
            compact=OVERVIEW_OPTIONS["compact"],
            background=background,
            progress=progress,
        )
        result["cache_status"] = "miss"
        result["data_signature"] = key
        result["source_data_signature"] = source_signature
        analysis_refresh.require_complete(result)
        analysis_refresh.require_current(db, spec, revision)
        analysis_cache.store_result("time_capacity", key, result)
    result["data_signature"] = key
    result["source_data_signature"] = source_signature
    return result


def compute_figure_result(
    db: Session,
    spec: dict,
    provenance: dict | None = None,
    *,
    x_range: tuple[float, float] | None,
    max_points_per_cell: int,
) -> dict:
    """Image-export rows for a plot's full spec: the scientific spec, the guard, then the rows.

    The AI figure request's equivalent of ``POST /analyses/{id}/time-capacity/figure`` (the
    host needs no analysis ID). Raises ``CanonicalCyclingUnavailable`` like the overview.
    """
    from . import analysis_refresh

    revision = analysis_refresh.require_current(db, spec)
    engine = _engine()
    spec = scientific_spec(spec)
    request_context = engine.build_analysis_request_context(db, spec, provenance, use_current_versions=False)
    detail = engine.canonical_cycling_capability(db, spec, request_context=request_context)
    if detail is not None:
        raise engine.CanonicalCyclingUnavailable(detail)
    result = compute_figure_rows(
        db,
        spec,
        provenance,
        x_range=x_range,
        max_points_per_cell=max_points_per_cell,
        request_context=request_context,
    )
    analysis_refresh.require_complete(result)
    analysis_refresh.require_current(db, spec, revision)
    return result
