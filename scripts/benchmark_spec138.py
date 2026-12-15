"""Before/after measurements for Spec 138 (D1-D5), all in disposable folders.

``python scripts/benchmark_spec138.py [d1 d2 d3 d4 d5] --out tmp/spec138/before.json``

* d1: private bytes, working set and OS threads of a fresh backend process
  (``app.main`` imported, then NumPy/PyArrow) and of one spawned
  ``time_capacity_workers`` child, plus ``pyarrow.cpu_count()`` in both.
  Any inherited BLAS/OpenMP thread variable is removed first, so the numbers
  show what the app itself sets.
* d2: SQL statements, source stats and time inside
  ``cache_maintenance.enforce_scientific_limit`` for an under- and an
  over-budget cache of 300 synthetic sources with large ``header_meta``.
* d3: time, source-database copies and integrity checks of
  ``build_status``/``build_alpha_status`` on an acknowledged install with
  ~30 MB Stable/Beta libraries that have WAL sidecars.
* d4: script and modulepreload count and bytes in ``frontend/dist/index.html``
  (build first).
* d5: warm/cold ``analysis_engine`` time for 10 Cells cloned from the golden
  ``dcir_source.ndax`` across the parity families, and SQL statements per call.

Nothing here reads a user's library or any network location: every step runs
with ``CELLXPLORER_DATA`` and the home folder pointed at a temporary directory.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
THREAD_VARIABLES = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "OMP_THREAD_LIMIT")


# ------------------------------------------------------------- process memory


def process_facts(pid: int | None = None) -> dict[str, Any]:
    """Working set, private bytes and thread count of a Windows process."""
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    class ThreadEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long), ("dwFlags", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    pid = os.getpid() if pid is None else pid
    handle = kernel32.OpenProcess(0x0400 | 0x0010, False, pid)
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    kernel32.CloseHandle(handle)
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)
    entry = ThreadEntry()
    entry.dwSize = ctypes.sizeof(ThreadEntry)
    threads = 0
    ok = kernel32.Thread32First(snapshot, ctypes.byref(entry))
    while ok:
        threads += entry.th32OwnerProcessID == pid
        ok = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return {
        "working_set_mb": round(counters.WorkingSetSize / 2**20, 1),
        "private_mb": round(counters.PrivateUsage / 2**20, 1),
        "threads": threads,
    }


def _worker_probe() -> dict[str, Any]:
    """Runs inside a spawned time_capacity_workers child."""
    import numpy  # noqa: F401
    import pyarrow

    time.sleep(0.5)
    return {
        "pid": os.getpid(),
        "pyarrow_cpu_count": pyarrow.cpu_count(),
        "env": {name: os.environ.get(name) for name in THREAD_VARIABLES},
        **process_facts(),
    }


def _d1_probe() -> None:
    """Child of ``d1``: a backend-like process and one worker child."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app import main  # noqa: F401  (applies the app's environment defaults)
    import numpy  # noqa: F401
    import pyarrow
    from app.services import time_capacity_workers

    time.sleep(0.5)
    backend = {
        "pyarrow_cpu_count": pyarrow.cpu_count(),
        "env": {name: os.environ.get(name) for name in THREAD_VARIABLES},
        **process_facts(),
    }
    pool = time_capacity_workers._new_pool(1)
    try:
        worker = pool.submit(_worker_probe).result(timeout=120)
    finally:
        pool.shutdown(wait=True)
    print(json.dumps({"backend": backend, "worker": worker}))


def measure_d1(home: Path) -> dict[str, Any]:
    env = {key: value for key, value in os.environ.items() if key not in THREAD_VARIABLES}
    env.update({"CELLXPLORER_DATA": str(home / "d1"), "USERPROFILE": str(home), "HOME": str(home)})
    runs = []
    for _ in range(3):
        output = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "_d1_probe"],
            env=env, capture_output=True, text=True, check=True, cwd=str(ROOT),
        ).stdout
        runs.append(json.loads(output.strip().splitlines()[-1]))
    def median(role: str, key: str) -> float:
        return statistics.median(run[role][key] for run in runs)
    return {
        "logical_cpus": os.cpu_count(),
        "backend": {key: median("backend", key) for key in ("working_set_mb", "private_mb", "threads", "pyarrow_cpu_count")},
        "worker": {key: median("worker", key) for key in ("working_set_mb", "private_mb", "threads", "pyarrow_cpu_count")},
        "backend_env": runs[0]["backend"]["env"],
        "worker_env": runs[0]["worker"]["env"],
    }


# ---------------------------------------------------------------- shared setup


@contextmanager
def sql_counter(engine):
    from sqlalchemy import event

    statements: list[str] = []

    def before(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before)


def _app_imports(data_root: Path) -> None:
    os.environ["CELLXPLORER_DATA"] = str(data_root)
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT / "tests"))
    sys.path.insert(0, str(ROOT))


# ------------------------------------------------------------------------- D2


def measure_d2(home: Path) -> dict[str, Any]:
    from unittest.mock import patch

    from app.db import SessionLocal, engine, initialize_database
    from app.models import Cell, SourceFile, Test, TestFile
    from app.services import cache, cache_maintenance, source_location

    initialize_database()
    db = SessionLocal()
    sources_dir = home / "d2-sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    blob = {f"header.key.{index}": "x" * 200 for index in range(250)}  # ~55 KB header_meta
    for index in range(300):
        path = sources_dir / f"source-{index}.ndax"
        path.write_bytes(b"0")
        cell = Cell(name=f"cell-{index}")
        db.add(cell)
        db.flush()
        digest = f"{index:064x}"
        source = SourceFile(hash=digest, path=str(path), filename=path.name, size=1, ext="ndax",
                            header_meta=blob, parse_status="parsed", location_status="online")
        db.add(source)
        db.flush()
        test = Test(cell_id=cell.id, name=f"t-{index}")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        if index < 120:  # cached sources: 120 directories of 64 KB
            directory = cache.raw_path(digest).parent
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "raw__p1.parquet").write_bytes(b"\0" * 65536)
    db.commit()
    db.close()

    def run(limit: int) -> dict[str, Any]:
        calls = {"stat_or_none": 0}
        original = source_location.stat_or_none

        def counting(path):
            calls["stat_or_none"] += 1
            return original(path)

        session = SessionLocal()
        try:
            with patch.object(source_location, "stat_or_none", counting), \
                    patch.object(cache, "remove_hash_cache", lambda *_a, **_k: 65536), \
                    sql_counter(engine) as statements:
                started = time.perf_counter()
                removed = cache_maintenance.enforce_scientific_limit(session, limit)
                elapsed = (time.perf_counter() - started) * 1000
        finally:
            session.close()
        return {
            "ms": round(elapsed, 1), "sql_statements": len(statements),
            "header_meta_selected": any("header_meta" in statement for statement in statements),
            "stat_calls": calls["stat_or_none"], "bytes_removed": removed,
        }

    under = [run(10 * 2**30) for _ in range(5)]
    over = [run(4 * 65536) for _ in range(5)]
    pick = lambda runs: {**runs[-1], "ms": statistics.median(run["ms"] for run in runs)}
    return {"sources": 300, "cached_directories": 120, "under_budget": pick(under), "over_budget": pick(over)}


# ------------------------------------------------------------------------- D3


def _library_database(root: Path, *, sources: int, wal: bool):
    import sqlite3

    from sqlalchemy import create_engine, event

    from app.db import _enable_write_ahead_logging, _set_sqlite_pragma
    from app.models import SourceFile
    from app.services.database_migrations import migrate_database
    from sqlalchemy.orm import sessionmaker

    root.mkdir(parents=True, exist_ok=True)
    path = root / "cellxplorer.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    event.listen(engine, "connect", _set_sqlite_pragma)
    migrate_database(engine, path)
    _enable_write_ahead_logging(engine)
    session = sessionmaker(bind=engine)()
    blob = {f"k{index}": "y" * 400 for index in range(250)}
    for index in range(sources):
        session.add(SourceFile(hash=f"{index:064x}", path=f"C:/data/{index}.ndax", filename=f"{index}.ndax",
                               size=1, ext="ndax", header_meta=blob, parse_status="parsed"))
    session.commit()
    session.close()
    engine.dispose()
    if not wal:
        return None
    connection = sqlite3.connect(path)  # held open so the -wal/-shm sidecars stay present
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE IF NOT EXISTS spec138_wal_probe (value INTEGER)")
    connection.execute("INSERT INTO spec138_wal_probe VALUES (1)")
    connection.commit()
    return connection


def measure_d3(home: Path) -> dict[str, Any]:
    from unittest.mock import patch

    from app.db import SessionLocal, initialize_database
    from app.services import beta_bootstrap

    initialize_database()
    stable_root, beta_root, destination = home / "stable", home / "beta", home / "destination"
    holders = [
        _library_database(stable_root, sources=120, wal=True),
        _library_database(beta_root, sources=120, wal=True),
    ]
    destination.mkdir(parents=True, exist_ok=True)
    counts = {"snapshots": 0, "integrity_checks": 0, "pristine_checks": 0}
    original_snapshot = beta_bootstrap._create_source_snapshot
    # Spec 138 D3 runs the integrity pragma inside one connection
    # (``_inspect_database_direct``); before it, ``_integrity_error`` opened its own.
    integrity_name = (
        "_inspect_database_direct"
        if hasattr(beta_bootstrap, "_inspect_database_direct")
        else "_integrity_error"
    )
    original_integrity = getattr(beta_bootstrap, integrity_name)
    original_pristine = beta_bootstrap._library_is_pristine

    def snapshot(*args, **kwargs):
        counts["snapshots"] += 1
        return original_snapshot(*args, **kwargs)

    def integrity(*args, **kwargs):
        counts["integrity_checks"] += 1
        return original_integrity(*args, **kwargs)

    def pristine(*args, **kwargs):
        counts["pristine_checks"] += 1
        return original_pristine(*args, **kwargs)

    results = {}
    for channel in ("beta", "alpha"):
        patches = [
            patch.object(beta_bootstrap, "APP_DATA_DIR", destination),
            patch.object(beta_bootstrap, "IMPORT_DIR", destination / "imports"),
            patch.object(beta_bootstrap, "INSTALL_INSTANCE_ID", "spec138-install"),
            patch.object(beta_bootstrap, "resolve_app_channel", return_value=channel),
            patch.object(beta_bootstrap, "stable_library_root", return_value=stable_root),
            patch.object(beta_bootstrap, "beta_library_root", return_value=beta_root),
            patch.object(beta_bootstrap, "_create_source_snapshot", snapshot),
            patch.object(beta_bootstrap, integrity_name, integrity),
            patch.object(beta_bootstrap, "_library_is_pristine", pristine),
        ]
        for item in patches:
            item.start()
        try:
            if channel == "beta":
                beta_bootstrap.write_marker("current", data_root=destination)
                build = beta_bootstrap.build_status
            else:
                beta_bootstrap.write_alpha_marker("current", data_root=destination)
                build = beta_bootstrap.build_alpha_status
            import inspect

            deferred = "defer_source_inspection" in inspect.signature(build).parameters
            db = SessionLocal()
            try:
                for mode in ("full", "deferred") if deferred else ("full",):
                    timings = []
                    for key in counts:
                        counts[key] = 0
                    for _ in range(5):
                        started = time.perf_counter()
                        status = build(db, defer_source_inspection=True) if mode == "deferred" else build(db)
                        timings.append((time.perf_counter() - started) * 1000)
                    results[f"{channel}_{mode}"] = {
                        "ms_median": round(statistics.median(timings), 1),
                        "ms_first": round(timings[0], 1),
                        "per_call": {key: value / 5 for key, value in counts.items()},
                        "setupState": status["setupState"], "needsChoice": status["needsChoice"],
                    }
            finally:
                db.close()
        finally:
            for item in reversed(patches):
                item.stop()
    for connection in holders:
        connection.close()
    database_bytes = (stable_root / "cellxplorer.db").stat().st_size
    return {"source_database_mb": round(database_bytes / 2**20, 1), **results}


# ------------------------------------------------------------------------- D4


def measure_d4() -> dict[str, Any]:
    """Measurement only; the build itself enforces the budget (vite.config.ts)."""
    import re

    dist = ROOT / "frontend" / "dist"
    html = (dist / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'<script[^>]*\bsrc="([^"]+\.js)"', html)
    preloads = re.findall(r'<link[^>]*rel="modulepreload"[^>]*href="([^"]+)"', html)
    size = lambda name: (dist / name.lstrip("/")).stat().st_size
    largest = sorted(preloads, key=size, reverse=True)[:6]
    return {
        "scripts": len(scripts),
        "modulepreloads": len(preloads),
        "boot_js_bytes": sum(size(name) for name in scripts + preloads),
        "largest_preloads": {Path(name).name: size(name) for name in largest},
        "plotly_preloaded": any("plotly" in name.lower() for name in preloads),
    }


# ------------------------------------------------------------------------- D5


def measure_d5(home: Path, *, cells: int = 10, repeats: int = 7) -> dict[str, Any]:
    from capture_analysis_parity import run_family, _golden_spec
    from golden_analysis_support import GoldenFixtureEnvironment
    from profile_analysis_families import _clone_cells, _scaled_spec

    env = GoldenFixtureEnvironment.create()
    try:
        cell_ids = _clone_cells(env, "dcir", 102, cells)
        engine = env.db.get_bind()
        base_names = {
            "cycles": "cycles_baseline", "cycle_energy": "cycles_baseline",
            "cycle_throughput": "cycles_baseline", "diagnostic_cycles": "cycles_baseline",
            "time_capacity": "time_capacity_baseline", "charge_balance": "time_capacity_baseline",
            "dcir": "dcir_baseline", "rate_capability": "rate_capability_baseline",
            "chargeability": "chargeability_baseline",
        }
        results: dict[str, Any] = {}
        for family, base in base_names.items():
            spec = _scaled_spec(_golden_spec(base), "dcir" if family == "dcir" else family, cell_ids)
            if family == "cycle_energy":
                spec["computation"]["cycle_range"] = {"start": 2, "end": None}
            if family == "cycle_throughput":
                spec["computation"]["cycle_range"] = {"start": 3, "end": 40}
            if family == "charge_balance":
                spec["computation"]["time_capacity"]["view"] = "charge_balance"
            timings = []
            statements = 0
            for repeat in range(repeats + 1):
                env.db.expire_all()
                with sql_counter(engine) as sql:
                    started = time.perf_counter()
                    run_family(env.db, family, spec)
                    timings.append((time.perf_counter() - started) * 1000)
                statements = len(sql)
            results[family] = {
                "cold_ms": round(timings[0], 1),
                "warm_ms_median": round(statistics.median(timings[1:]), 1),
                "warm_ms_min": round(min(timings[1:]), 1),
                "sql_statements": statements,
            }
        return {"cells": cells, "source": "dcir_source.ndax (78,677 rows, 221 cycles)", "families": results}
    finally:
        env.close()


# --------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_d1_probe"]:
        _d1_probe()
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("items", nargs="*", default=["d1", "d2", "d3", "d4", "d5"])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    report: dict[str, Any] = {"commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()}
    with tempfile.TemporaryDirectory(prefix="cellxplorer-spec138-", ignore_cleanup_errors=True) as temp:
        home = Path(temp)
        os.environ["USERPROFILE"] = os.environ["HOME"] = str(home)
        if "d1" in args.items:
            report["d1"] = measure_d1(home)
        _app_imports(home / "data")
        for name, measure in (("d2", measure_d2), ("d3", measure_d3)):
            if name in args.items:
                report[name] = measure(home)
        if "d4" in args.items:
            report["d4"] = measure_d4()
        if "d5" in args.items:
            sys.path.insert(0, str(ROOT / "scripts"))
            report["d5"] = measure_d5(home)
        if "app.db" in sys.modules:
            sys.modules["app.db"].engine.dispose()
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
