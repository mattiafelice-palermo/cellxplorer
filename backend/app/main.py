from __future__ import annotations

import os

# Spec 138 D1: a single-threaded BLAS before anything can import NumPy. OpenBLAS
# otherwise reserves a thread pool and ~480 MB of commit per process (the
# backend and each warm Time/Capacity worker, which inherit this environment);
# the app does vector work, not dense linear algebra. Never OMP_NUM_THREADS:
# Arrow sizes its CPU pool from it, which would make every Parquet read
# single-threaded. setdefault keeps an explicit caller value.
BLAS_THREAD_DEFAULTS = {"OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
for _name, _value in BLAS_THREAD_DEFAULTS.items():
    os.environ.setdefault(_name, _value)

import logging
import re
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import api_guard
from .config import APP_VERSION, CALC_VERSION, FRONTEND_DIST
from .db import SessionLocal, initialize_database
from . import models  # noqa: F401 — register tables
from .routers import activity, analyses, analysis_links, automation, beta_bootstrap, cache_management, diagnostics, files, import_search, library, mcp, plugins, replicates, settings, tree
from .services.activity_log import record_activity
from .services import cache_maintenance, database_identity, import_search_index, mcp_connector, mcp_render_queue, mcp_tasks, sessions, source_monitor

logging.basicConfig(level=logging.INFO)

DATABASE_STATUS = initialize_database()


def _load_database_instance_id() -> str | None:
    if not DATABASE_STATUS.compatible:
        return None
    db = SessionLocal()
    try:
        return database_identity.ensure_database_instance_id(db)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).exception("Could not load database instance identity")
        return None
    finally:
        db.close()


DATABASE_INSTANCE_ID = _load_database_instance_id()


def _rotate_mcp_connector_token() -> None:
    """Publish this process's port for the AI bridge (Specs 126.1, 126.14)."""
    db = SessionLocal()
    try:
        mcp_connector.rotate_on_startup(db)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).exception("Could not prepare the AI connector file")
    finally:
        db.close()


def _load_mcp_tasks() -> None:
    """Bring back the AI tasks of the last run (Spec 126.12); a problem never stops the app."""
    try:
        mcp_tasks.load_from_disk()
    except Exception:
        logging.getLogger(__name__).exception("Could not load the saved AI tasks")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Start and stop the background services around the serving window.

    Uses the lifespan protocol rather than ``add_event_handler``/``on_event``:
    those are deprecated and have been removed from recent Starlette, which
    made the packaged backend abort during import with
    ``AttributeError: 'FastAPI' object has no attribute 'add_event_handler'``
    whenever CI resolved a newer release than the pinned one. Lifespan is
    supported across every version we build against.

    The callables below are synchronous and return promptly (they spawn
    daemon threads), which matches how Starlette invoked them before.
    """
    api_guard.warn_if_unprotected()
    from .config import APP_DATA_DIR
    from .services import data_path_length

    # Measuring the cache path tail imports the cache and parser modules
    # (about 0.9 s), so the advisory check runs beside startup, not before it.
    threading.Thread(
        target=data_path_length.warn_if_too_long,
        args=(APP_DATA_DIR,),
        name="data-path-length-check",
        daemon=True,
    ).start()
    if DATABASE_STATUS.compatible:
        from .services import index_admission
        index_admission.start_runtime()
        sessions.start_runtime_session()
        _start_scientific_service_warmup()
        from .services import time_capacity_workers

        time_capacity_workers.start_time_capacity_worker_pool()
        source_monitor.start_source_monitor()
        cache_maintenance.start_cache_maintenance()
        import_search_index.start_search_index()
        mcp_render_queue.cleanup_on_startup()
        _rotate_mcp_connector_token()
        _load_mcp_tasks()
    try:
        yield
    finally:
        # `finally` so a failure while serving still releases the monitor
        # threads and closes the session, which the shutdown events did not
        # guarantee.
        if DATABASE_STATUS.compatible:
            from .services import time_capacity_workers

            time_capacity_workers.shutdown_time_capacity_worker_pool()
            source_monitor.stop_source_monitor()
            cache_maintenance.stop_cache_maintenance()
            import_search_index.stop_search_index()
            # Spec 128.2 P4: inspection copies are only useful to this process.
            from .services import import_inspection

            import_inspection.inspection_copies.discard_all()
            sessions.finish_runtime_session("backend_shutdown")
        mcp_connector.release_on_shutdown()
        mcp_tasks.stop_persistence()


ALLOWED_ORIGIN_REGEX = (
    r"^(tauri://localhost|https?://tauri\.localhost|https?://(localhost|127\.0\.0\.1)(:\d+)?)$"
)

app = FastAPI(title="CellXplorer", version=APP_VERSION, lifespan=_lifespan)
app.add_middleware(GZipMiddleware, minimum_size=4096, compresslevel=5)


@app.middleware("http")
async def _foreground_index_admission(request: Request, call_next):
    from .services.index_admission import foreground_request_scope, refresh_marked
    with foreground_request_scope(request.url.path, refresh_marked(request.headers)):
        return await call_next(request)

_ALLOWED_ORIGIN = re.compile(ALLOWED_ORIGIN_REGEX)


@app.middleware("http")
async def _refuse_foreign_origins(request: Request, call_next):
    """Refuse requests a page on another site sends (Spec 126 review F4).

    CORS only hides responses; a browser still delivers simple requests, such as
    a ``no-cors`` POST with no content type, which FastAPI parses as JSON. Every
    browser request that is not a same-origin GET carries ``Origin``, so refusing
    a foreign one stops those requests before they run. Requests without an
    ``Origin`` (the MCP bridge, tests, same-origin pages) are unaffected;
    preflights are answered by the CORS middleware.
    """
    origin = request.headers.get("origin")
    if origin is not None and request.method != "OPTIONS" and not _ALLOWED_ORIGIN.match(origin):
        return JSONResponse({"detail": "Requests from other sites are not accepted."}, status_code=403)
    return await call_next(request)


# Spec 126.14: the local API answers only the CellXplorer window (host check, then per-launch token).
# Added after the origin refusal and before CORS, so refusals still carry the CORS headers a window reads.
app.middleware("http")(api_guard.token_guard)
app.middleware("http")(api_guard.host_guard)

app.add_middleware(
    CORSMiddleware,
    # Only the app's own origins (Tauri window, local dev servers) may call the
    # local API from a browser context. Requests without an Origin header (the
    # MCP bridge, tests, the backend-served page) are not CORS requests.
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_methods=["*"],
    allow_headers=["*"],
)

_COMPATIBILITY_API_PATHS = {
    "/api/health",
    "/api/meta",
    "/api/database/status",
    "/api/diagnostics/health",
    "/api/diagnostics/resources",
    "/api/diagnostics/logs",
    "/api/beta-bootstrap/status",
    "/api/beta-bootstrap/stage-copy",
    "/api/beta-bootstrap/discard-stage",
    "/api/beta-bootstrap/start-empty",
    "/api/beta-bootstrap/use-current",
}


@app.middleware("http")
async def database_compatibility_guard(request: Request, call_next):
    if (
        not DATABASE_STATUS.compatible
        and request.url.path.startswith("/api/")
        and request.url.path not in _COMPATIBILITY_API_PATHS
    ):
        return JSONResponse(
            status_code=503,
            content={
                "detail": DATABASE_STATUS.message,
                "database": DATABASE_STATUS.as_dict(),
            },
        )
    return await call_next(request)


def _record_migration_activity() -> None:
    if not DATABASE_STATUS.migration_performed:
        return
    db = SessionLocal()
    try:
        action = (
            "database_initialized"
            if DATABASE_STATUS.backup_path is None
            else "database_migrated"
        )
        record_activity(
            db,
            category="system",
            action=action,
            message=DATABASE_STATUS.message,
            details={
                "from_revision": DATABASE_STATUS.previous_revision,
                "to_revision": DATABASE_STATUS.schema_revision,
                "legacy_database": DATABASE_STATUS.legacy_database,
                "backup_created": DATABASE_STATUS.backup_path is not None,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        logging.getLogger(__name__).exception(
            "Could not record database migration activity"
        )
    finally:
        db.close()


def _warm_scientific_services() -> None:
    """Warm the data stack after the API is listening, then start backfills."""
    from .services.process_priority import apply_background_thread_priority

    apply_background_thread_priority()
    try:
        # First import-picker clicks can arrive before any scientific cache
        # work. Prepare the direct NDAX preview stack while the UI opens. A
        # request arriving during this work joins the same lock in files.py.
        files.warm_quick_preview_dependencies()
        import pandas  # noqa: F401
        import NewareNDA  # noqa: F401
        import pyarrow  # noqa: F401
        import python_calamine  # noqa: F401
        import openpyxl  # noqa: F401

        from .services import biologic_gcpl, biologic_mpr, scanner  # noqa: F401

        scanner.start_capacity_summary_backfill()
    except Exception:
        # The real import site will still surface a failure with full context.
        logging.getLogger(__name__).exception("Scientific service warm-up failed")


def _start_scientific_service_warmup() -> None:
    threading.Thread(
        target=_warm_scientific_services,
        name="scientific-service-warmup",
        daemon=True,
    ).start()


if DATABASE_STATUS.compatible:
    # Recorded at import, as before. Starting and stopping the background
    # services now happens in `_lifespan` above.
    _record_migration_activity()

app.include_router(files.router)
app.include_router(import_search.router)
app.include_router(analysis_links.router)
app.include_router(plugins.router)
app.include_router(library.router)
app.include_router(tree.router)
app.include_router(analyses.router)
app.include_router(replicates.router)
app.include_router(activity.router)
app.include_router(settings.router)
app.include_router(automation.router)
app.include_router(mcp.router)
app.include_router(cache_management.router)
app.include_router(diagnostics.router)
app.include_router(beta_bootstrap.router)
app.include_router(beta_bootstrap.alpha_router)


@app.get("/api/health")
def health():
    return {
        "status": "ok" if DATABASE_STATUS.compatible else "degraded",
        "database": DATABASE_STATUS.as_dict(),
        "capabilities": {"analysis_cache_only": True, "time_capacity_days": True, "discharge_charge_pairing": True, "charge_discharge_pairing": True},
    }


@app.get("/api/database/status")
def database_status():
    return {
        **DATABASE_STATUS.as_dict(),
        "database_instance_id": DATABASE_INSTANCE_ID,
    }


@app.get("/api/meta")
def meta():
    from .services import calc, parsing

    return {
        "app_version": APP_VERSION,
        "database_schema_revision": DATABASE_STATUS.schema_revision,
        "supported_database_schema_revision": DATABASE_STATUS.supported_revision,
        "parser_version": parsing.PARSER_VERSION,
        "calc_version": CALC_VERSION,
        "quantities": [
            {"value": key, "label": label} for key, (_, label) in calc.QUANTITIES.items()
        ],
        "source_extensions": sorted(
            extension.lstrip(".") for extension in parsing.SUPPORTED_SOURCE_EXTENSIONS
        ),
    }


# serve the built frontend (clean seam for a Tauri wrapper later)
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    # index.html must never be cached: it references content-hashed bundles
    # that stop existing after a rebuild, and a cached shell then 404s on
    # its own script (blank page until a hard reload). Hashed assets under
    # /assets are immutable and safe to cache.
    _NO_CACHE = {"Cache-Control": "no-cache, must-revalidate"}

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        target = FRONTEND_DIST / full_path
        if full_path and target.is_file():
            if target.suffix in (".html", ""):
                return FileResponse(target, headers=_NO_CACHE)
            return FileResponse(target)
        return FileResponse(FRONTEND_DIST / "index.html", headers=_NO_CACHE)
