"""Spec 133 Part A: time the analysis Cell picker's list on a disposable synthetic library.

Builds a fresh library under a temporary ``CELLXPLORER_DATA`` (never the real
data root), migrated exactly as the app migrates it, with the requested number
of Cells. Each Cell has one to three sources whose ``header_meta`` holds a
realistic large header (``--header-kb``), a share of Cells sit in library
folders and replicate groups, and a set of analyses reference some of them.

It then times ``GET /api/cells?include_archived=true&include_picker_metadata=true``
(the picker's only list request) by calling the route function directly and
serialising its result to JSON, as the app does: once on a cold connection and
``--repeats`` times warm. With ``--all-columns`` the request also asks for every
optional column set Spec 133 adds (``picker_columns``); on code without that
parameter the option is reported as unavailable.

    python scripts\\benchmark_cell_picker_columns.py
    python scripts\\benchmark_cell_picker_columns.py --cells 5000 --repeats 7 --json out.json
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import random
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _refuse_real_root(path: Path) -> None:
    home = Path.home()
    for name in (".cellxplorer", ".cellxplorer-beta", ".cellxplorer-alpha"):
        real = (home / name).resolve()
        if path.resolve() == real or real in path.resolve().parents:
            raise SystemExit(f"Refusing to use a real CellXplorer data root: {path}")


def _populate(engine, *, cells: int, header_kb: int, analyses: int, seed: int) -> None:
    rng = random.Random(seed)
    header = {"pad": "x" * (header_kb * 1024), "settings": {"technique": "GCPL"}}
    header_json = json.dumps(header)
    now = datetime(2026, 12, 1, 12, 0, 0)
    cell_rows, test_rows, source_rows, link_rows = [], [], [], []
    source_id = 0
    for index in range(1, cells + 1):
        created = now - timedelta(minutes=index)
        cell_rows.append((index, f"Cell {index:05d}", f"Note line for {index}\nsecond line" if index % 3 == 0 else None,
                          0, "active", created.isoformat(sep=" ")))
        test_rows.append((index, index, "Imported file", created.isoformat(sep=" ")))
        for position in range(rng.choice([1, 1, 2, 3])):
            source_id += 1
            ext = rng.choice(["ndax", "ndax", "xlsx", "mpr"])
            source_rows.append((
                source_id, f"{seed:04d}{source_id:060d}", f"C:/data/cells/{index}/{source_id}.{ext}",
                f"{source_id}.{ext}", 1024 * 1024, ext, 1024 * 1024, 1_700_000_000_000_000_000 + source_id,
                f"BTS-{rng.randint(1, 9)}", str(rng.randint(1, 64)), f"BC{index:06d}",
                f"2026-0{rng.randint(1, 9)}-1{rng.randint(0, 9)} 10:00:00",
                round(rng.uniform(1, 20), 3), round(rng.uniform(0.5, 5), 3), header_json,
                "online", "parsed", "nx:1", 1000, rng.randint(1, 500),
                round(rng.uniform(10, 100), 3), round(rng.uniform(10, 100), 3), round(rng.uniform(1, 5), 3),
                "ready", created.isoformat(sep=" "),
            ))
            link_rows.append((source_id, index, source_id, position))
    folders = max(1, cells // 100)
    folder_rows = [(folder, None, f"Folder {folder}", 0) for folder in range(1, folders + 1)]
    folder_cell_rows = [
        (row_id, 1 + (cell - 1) % folders, cell, 0)
        for row_id, cell in enumerate(range(1, cells + 1, 2), start=1)
    ]
    groups = max(1, cells // 20)
    group_rows = [(group, f"Group {group}", None, now.isoformat(sep=" ")) for group in range(1, groups + 1)]
    group_cell_rows = [
        (row_id, 1 + (cell - 1) % groups, cell, 0)
        for row_id, cell in enumerate(range(1, cells + 1, 3), start=1)
    ]
    analysis_rows = []
    for analysis in range(1, analyses + 1):
        entries = [{"kind": "cell", "ref_id": rng.randint(1, cells)} for _ in range(rng.randint(2, 40))]
        entries.append({"kind": "replicate_group", "ref_id": rng.randint(1, groups)})
        spec = {"spec_version": 2, "selection": {"entries": entries}, "presentation": {"pad": "y" * 4000}}
        analysis_rows.append((analysis, f"Analysis {analysis}", json.dumps(spec), now.isoformat(sep=" "), now.isoformat(sep=" ")))
    with engine.begin() as connection:
        raw = connection.connection.driver_connection
        raw.executemany(
            "INSERT INTO cells (id, name, description, archived, cycling_status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            cell_rows,
        )
        raw.executemany("INSERT INTO tests (id, cell_id, name, created_at) VALUES (?, ?, ?, ?)", test_rows)
        raw.executemany(
            "INSERT INTO source_files (id, hash, path, filename, size, ext, observed_size, observed_mtime_ns, "
            "device_info, channel, barcode, start_time, active_mass_mg, nominal_capacity_mah, header_meta, "
            "location_status, parse_status, parser_version, row_count, cycle_count, total_charge_capacity_mah, "
            "total_discharge_capacity_mah, max_discharge_capacity_mah, capacity_summary_status, created_at) "
            "VALUES (" + ", ".join(["?"] * 25) + ")",
            source_rows,
        )
        raw.executemany("INSERT INTO test_files (id, test_id, file_id, position) VALUES (?, ?, ?, ?)", link_rows)
        raw.executemany("INSERT INTO folders (id, parent_id, name, position) VALUES (?, ?, ?, ?)", folder_rows)
        raw.executemany("INSERT INTO folder_cells (id, folder_id, cell_id, position) VALUES (?, ?, ?, ?)", folder_cell_rows)
        raw.executemany("INSERT INTO replicate_groups (id, name, description, created_at) VALUES (?, ?, ?, ?)", group_rows)
        raw.executemany(
            "INSERT INTO replicate_group_cells (id, group_id, cell_id, position) VALUES (?, ?, ?, ?)", group_cell_rows
        )
        raw.executemany(
            "INSERT INTO analyses (id, title, spec, created_at, modified_at) VALUES (?, ?, ?, ?, ?)", analysis_rows
        )
    return None


def _time_request(SessionLocal, list_cells, kwargs: dict, *, repeats: int, engine) -> dict:
    def one() -> tuple[float, int]:
        started = time.perf_counter()
        with SessionLocal() as db:
            result = list_cells(
                search=None, tag=None, folder_id=None, project_id=None,
                include_archived=True, include_picker_metadata=True, db=db, **kwargs,
            )
        payload = json.dumps(result, default=str)
        return (time.perf_counter() - started) * 1000.0, len(payload)

    engine.dispose()  # a cold connection: empty SQLite page cache
    cold, size = one()
    warm = [one()[0] for _ in range(repeats)]
    return {"cold_ms": round(cold, 1), "warm_median_ms": round(statistics.median(warm), 1),
            "warm_min_ms": round(min(warm), 1), "warm_max_ms": round(max(warm), 1), "json_bytes": size}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cells", type=int, default=5000)
    parser.add_argument("--header-kb", type=int, default=100)
    parser.add_argument("--analyses", type=int, default=200)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--seed", type=int, default=133)
    parser.add_argument("--json", type=Path, help="write the results to this JSON file")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="cx-picker-bench-") as tmp:
        data_root = Path(tmp) / "data"
        _refuse_real_root(data_root)
        os.environ["CELLXPLORER_DATA"] = str(data_root)
        sys.path.insert(0, str(ROOT / "backend"))
        from app import db as app_db  # noqa: E402  (binds the temporary root)
        from app.config import DB_PATH  # noqa: E402
        from app.routers import library  # noqa: E402

        _refuse_real_root(Path(DB_PATH).parent)
        status = app_db.initialize_database()
        if not status.compatible:
            raise SystemExit(f"Migration failed: {status}")
        started = time.perf_counter()
        _populate(app_db.engine, cells=args.cells, header_kb=args.header_kb, analyses=args.analyses, seed=args.seed)
        build_s = time.perf_counter() - started
        # Startup maintenance restores the fixed index statistics after the bulk load.
        from app.services.database_maintenance import run_startup_maintenance  # noqa: E402

        app_db.engine.dispose()
        run_startup_maintenance(app_db.engine, DB_PATH)

        supports_columns = "picker_columns" in inspect.signature(library.list_cells).parameters
        results = {
            "cells": args.cells, "header_kb": args.header_kb, "analyses": args.analyses,
            "build_s": round(build_s, 1), "database_mb": round(Path(DB_PATH).stat().st_size / 1e6, 1),
            "default_columns": _time_request(
                app_db.SessionLocal, library.list_cells, {}, repeats=args.repeats, engine=app_db.engine,
            ),
        }
        if supports_columns:
            every = ",".join(library.CELL_PICKER_COLUMN_SETS)
            results["all_columns"] = _time_request(
                app_db.SessionLocal, library.list_cells, {"picker_columns": every},
                repeats=args.repeats, engine=app_db.engine,
            )
        else:
            results["all_columns"] = "unavailable on this code (no picker_columns parameter)"
        app_db.engine.dispose()
    print(json.dumps(results, indent=2))
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
