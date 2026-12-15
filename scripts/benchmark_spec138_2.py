"""Spec 138.2 benchmark: search discovery, catalog writes and the query route.

Everything runs on disposable data in a temporary folder that is removed at the
end. Network latency is simulated by delaying ``os.scandir`` on a local tree;
nothing here touches a network location or the owner's data.

    python scripts/benchmark_spec138_2.py discovery   # serial walk vs network listing, same entries
    python scripts/benchmark_spec138_2.py catalog     # re-applying unchanged entries
    python scripts/benchmark_spec138_2.py query       # /api/import-search/query on a 20,000-entry catalog
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(os.environ.get("CX_BENCH_TREE") or Path(__file__).resolve().parents[1])
DATA = Path(tempfile.mkdtemp(prefix="cx-bench-138-2-"))
os.environ["CELLXPLORER_DATA"] = str(DATA / "data")
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from app.services import import_search_worker as worker  # noqa: E402
from app.services import network_paths, process_priority  # noqa: E402
from app.services.import_search_catalog import FORMATS, Catalog  # noqa: E402


def build_tree(root: Path, *, fanout=10, depth=3, files=5) -> int:
    """``fanout ** depth`` leaf folders (1,000 by default), each with source files and one other file."""
    count = 0
    folders = [root]
    for _ in range(depth):
        folders = [folder / f"d{index:02d}" for folder in folders for index in range(fanout)]
    for folder in folders:
        folder.mkdir(parents=True)
        for index in range(files):
            (folder / f"cell_{index}.ndax").write_bytes(b"x")
            count += 1
        (folder / "notes.docx").write_bytes(b"x")
    return count


def load_worker(path: str):
    """A copy of ``import_search_worker`` from another revision, for the "before" numbers."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("app.services._base_import_search_worker", path)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "app.services"
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_scan(root: Path, catalog: Catalog, *, network: bool, delay: float, module=worker) -> tuple[float, list[dict], list[dict]]:
    spool = DATA / f"spool-{network}-{module.__name__}"
    spool.mkdir(exist_ok=True)
    facts: list[dict] = []
    others: list[dict] = []

    def publish(message):
        if message["kind"] == "batch":
            facts.extend(message["facts"])
        else:
            others.append(message)
        if message["kind"] == "traversed":
            (spool / "traversal.ack").touch()

    real_scandir = os.scandir

    def slow_scandir(path):
        time.sleep(delay)
        return real_scandir(path)

    config = dict(formats=list(FORMATS), metadata_enabled=True, _discovery_only=True)
    with patch.object(process_priority, "install_parent_death_watchdog"), \
            patch.object(process_priority, "apply_background_process_priority"), \
            patch.object(module, "logging"), patch.object(os, "scandir", slow_scandir), \
            patch.object(module, "BatchSpool", lambda _: SimpleNamespace(put=publish)):
        context = network_paths.treat_as_network(root) if network else _nothing()
        with context:
            started = time.perf_counter()
            module.scan_root(dict(id="a", path=str(root), generation="g"), config, str(catalog.path), str(spool))
            elapsed = time.perf_counter() - started
    (spool / "traversal.ack").unlink(missing_ok=True)
    return elapsed, facts, others


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def discovery(args) -> None:
    root = DATA / "tree"
    total = build_tree(root)
    catalog = Catalog(DATA / "catalog.sqlite")
    results = {}
    runs = [(False, worker), (True, worker)]
    if args.base:
        runs.insert(0, ("before", load_worker(args.base)))
    for network, module in runs:
        elapsed, facts, others = run_scan(root, catalog, network=network is True, delay=args.delay, module=module)
        traversed = [message for message in others if message["kind"] == "traversed"][0]
        progress = sum(message["kind"] == "progress" for message in others)
        results[network] = (sorted(facts, key=lambda fact: fact["canonical"]), traversed)
        print(f"{'before' if network == 'before' else 'network' if network else 'serial':8s} {elapsed:7.2f} s  {len(facts)} of {total} files  "
              f"{progress} progress messages  complete={traversed['complete']}")
    same = all(value == results[False] for value in results.values())
    print("same entries, errors and completeness:", same)


def load_module(name: str, path: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"app.services._base_{name}", path)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "app.services"
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def catalog_writes(args) -> None:
    for label, module in ([("before", load_module("catalog", args.base_catalog))] if args.base_catalog else []) + [
            ("after", sys.modules[Catalog.__module__])]:
        _catalog_writes(args, label, module.Catalog)


def _catalog_writes(args, label, catalog_class) -> None:
    folder = Path(tempfile.mkdtemp(dir=DATA))
    catalog = catalog_class(folder / "catalog.sqlite")
    catalog.sync_roots([dict(id="a", path="C:\\data")])
    catalog.root_state("a", generation="g")
    facts = [dict(canonical=f"c:\\data\\f{index:05d}.ndax", path=f"C:\\data\\f{index:05d}.ndax", name=f"f{index:05d}.ndax",
                  extension=".ndax", size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00+00:00", recognition="recognized",
                  metadata_state="ready", metadata_version=2, metadata={"barcode": f"B{index}"}, supplier="Neware",
                  file_created_at=None) for index in range(1000)]
    catalog.apply_batch("a", "g", facts)
    with catalog.connect() as db:
        before = db.execute("SELECT count(*) FROM search_fts_data").fetchone()[0]
    started = time.perf_counter()
    for _ in range(args.repeats):
        catalog.apply_batch("a", "g", facts)
    elapsed = (time.perf_counter() - started) / args.repeats
    with catalog.connect() as db:
        after = db.execute("SELECT count(*) FROM search_fts_data").fetchone()[0]
    size = os.path.getsize(catalog.path) + (os.path.getsize(str(catalog.path) + "-wal") if os.path.exists(str(catalog.path) + "-wal") else 0)
    print(f"{label:6s} re-apply 1,000 unchanged entries: {elapsed * 1000:7.1f} ms; full-text data rows {before} -> {after}; "
          f"catalog + WAL {size / 1e6:.1f} MB")


def build_query_library(catalog_path: Path, entries=20_000, cells=2_000):
    """A 20,000-entry catalog under one root and a library registering ``cells`` of its files."""
    from app.db import SessionLocal, engine
    from app.models import Base
    from sqlalchemy import text

    try:
        catalog = Catalog(catalog_path, pooled=True)
    except TypeError:  # A revision before Spec 138.2, run with --base-tree.
        catalog = Catalog(catalog_path)
    catalog.sync_roots([dict(id="a", path="C:\\data")])
    catalog.root_state("a", generation="g", status="ready")
    facts = []
    for index in range(entries):
        folder = f"C:\\data\\group{index % 40:02d}\\cell{index % 500:03d}"
        facts.append(dict(canonical=f"{folder}\\run{index:05d}.ndax".casefold(), path=f"{folder}\\run{index:05d}.ndax",
                          name=f"run{index:05d}.ndax", extension=".ndax", size=1000 + index, mtime_ns=index,
                          modified_at="2026-01-01T00:00:00+00:00", recognition="recognized", metadata_state="ready",
                          metadata_version=2, supplier="Neware", file_created_at=None,
                          metadata={"barcode": f"BC{index:05d}", "remarks": f"remark {index % 97}", "cycle_count": index % 300,
                                    "technique": "CCCV", "active_mass_mg": 10.5, "start_time": "2026-01-01 00:00:00"}))
    for start in range(0, entries, 1000):
        catalog.apply_batch("a", "g", facts[start:start + 1000])
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for index in range(cells):
            fact = facts[index * (entries // cells)]
            connection.execute(text("INSERT INTO cells(id,name,description,archived,cycling_status,created_at) "
                                    "VALUES(:i,:n,:d,0,'active','2026-01-01')"), dict(i=index + 1, n=f"Cell {index}", d=f"notes {index}"))
            connection.execute(text("INSERT INTO tests(id,cell_id,name,created_at) VALUES(:i,:i,'t','2026-01-01')"), dict(i=index + 1))
            connection.execute(text("INSERT INTO source_files(id,hash,path,filename,size,ext,observed_mtime_ns,cycle_count,"
                                    "location_status,parse_status,capacity_summary_status,created_at) VALUES(:i,:h,:p,:f,:s,'ndax',:m,5,"
                                    "'online','parsed','ready','2026-01-01')"),
                               dict(i=index + 1, h=f"{index:064d}", p=fact["path"], f=fact["name"], s=fact["size"], m=fact["mtime_ns"]))
            connection.execute(text("INSERT INTO test_files(id,test_id,file_id,position) VALUES(:i,:i,:i,0)"), dict(i=index + 1))
        for index in range(50):
            selection = json.dumps({"selection": {"entries": [{"kind": "cell", "ref_id": ref} for ref in range(index * 10 + 1, index * 10 + 11)]}})
            connection.execute(text("INSERT INTO analyses(id,title,spec,created_at,modified_at) VALUES(:i,:t,:s,'2026-01-01','2026-01-01')"),
                               dict(i=index + 1, t=f"Analysis {index}", s=selection))
    return catalog, SessionLocal


def query(args) -> None:
    from app.routers import import_search as route

    catalog, session_factory = build_query_library(DATA / "query-catalog.sqlite")
    config = dict(roots=[dict(id="a", path="C:\\data", enabled=True)], formats=list(FORMATS), metadata_enabled=True,
                  paused=False)
    cases = {"empty": {}, "text 'run01'": {"q": "run01"}, "registered only": {"filters": {"registered": "yes"}},
             "folder count sort": {"filters": {"sort": "folder_count_desc"}}}
    with patch.object(route, "get_indexer", lambda: SimpleNamespace(catalog=catalog)), \
            patch.object(route, "load_config", lambda db: config):
        def timed(value):
            db = session_factory()
            try:
                started = time.perf_counter()
                result = route.query_sources(dict(value), db)
                return time.perf_counter() - started, result
            finally:
                db.close()

        timed({})  # Opens the connections and fills the library snapshot once.
        print("case                   new search   repeated   (ms; repeated = next keystroke or page with nothing changed)")
        for name, value in cases.items():
            new, repeated = [], []
            for _ in range(args.repeats):
                cache = getattr(catalog, "_cache", {})
                for key in [key for key in cache if key[0] == "count"]:
                    del cache[key]  # A search not seen since the last catalog change.
                elapsed, result = timed(value)
                new.append(elapsed)
                repeated.append(timed(value)[0])
            print(f"{name:20s} {min(new) * 1000:10.1f} {min(repeated) * 1000:10.1f}   total={result['total']}  "
                  f"first={result['items'][0]['name'] if result['items'] else None}")
    getattr(catalog, "close", lambda: None)()


def watch(args) -> None:
    """Continued-Cell folder watching: four watches on two network folders of 500 unrelated files each."""
    from datetime import datetime, timezone
    import ntpath
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db import Base
    from app.models import Cell, CellFolderWatch, CellFolderWatchCandidate, SourceFile, Test, TestFile
    from app.services import cell_folder_watch

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    folders = []
    for folder_index in range(2):
        folder = DATA / f"watched{folder_index}"
        folder.mkdir()
        folders.append(folder)
        for index in range(500):
            open(folder / f"other-{index:03d}.csv", "wb").close()
        for watch_index in range(2):
            prefix = f"c{folder_index}{watch_index}"
            source_path = folder / f"{prefix}-01.ndax"
            source_path.write_bytes(b"existing")
            (folder / f"{prefix}-02.ndax").write_bytes(b"new")
            cell = Cell(name=prefix)
            test = Test(cell=cell, name="internal")
            source = SourceFile(hash=prefix.ljust(64, "0"), path=str(source_path), filename=source_path.name, size=8,
                                ext="ndax", location_status="online", parse_status="parsed")
            db.add_all([cell, test, source, TestFile(test=test, file=source, position=0),
                        CellFolderWatch(cell=cell, folder_path=str(folder), enabled=True, pattern_kind="glob",
                                        pattern=f"{prefix}-*.ndax", extensions=["ndax"], source_formats=[],
                                        ordering_rule="timestamp_filename_hash")])
    db.commit()
    marker = str(DATA)
    calls = {"scandir": 0, "stat": 0, "resolve": 0}
    real_scandir, real_stat, real_realpath = os.scandir, os.stat, ntpath.realpath

    def remote(path) -> bool:
        return str(path).startswith(marker) or str(path).startswith("\\\\?\\" + marker)

    def scandir(path="."):
        if remote(path):
            calls["scandir"] += 1
            time.sleep(args.delay)
        return real_scandir(path)

    def stat(path, *a, **k):
        if remote(path):
            calls["stat"] += 1
            time.sleep(args.delay)
        return real_stat(path, *a, **k)

    def realpath(path, *a, **k):
        if remote(path):
            calls["resolve"] += 1
            time.sleep(2 * args.delay)  # Opens the file and asks for its final name.
        return real_realpath(path, *a, **k)

    stack = [patch.object(os, "scandir", scandir), patch.object(os, "stat", stat), patch.object(ntpath, "realpath", realpath)]
    if hasattr(network_paths, "is_network_path"):
        stack.append(patch.object(network_paths, "is_network_path", lambda path: remote(path)))
    for item in stack:
        item.start()
    try:
        started = time.perf_counter()
        results = cell_folder_watch.run_folder_watch_pass(
            db, monitor_enabled=True, automation_paused=False, stability_seconds=3600, retry_count=3,
            now=datetime(2026, 8, 20, tzinfo=timezone.utc))
        elapsed = time.perf_counter() - started
    finally:
        for item in reversed(stack):
            item.stop()
    rows = sorted((row.watch_id, row.filename, row.path.replace(marker, "<data>"), row.status)
                  for row in db.query(CellFolderWatchCandidate))
    print(f"one pass: {elapsed:.2f} s; listings {calls['scandir']}, stats {calls['stat']}, resolves {calls['resolve']} "
          f"(simulated {args.delay * 1000:.0f} ms per request, {2 * args.delay * 1000:.0f} ms per resolve)")
    print(f"results {[result['status'] for result in results]}; candidates {rows}")
    db.close()
    engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=("discovery", "catalog", "query", "watch"))
    parser.add_argument("--delay", type=float, default=0.035)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--base", help="import_search_worker.py of the revision to compare with")
    parser.add_argument("--base-catalog", help="import_search_catalog.py of the revision to compare with")
    args = parser.parse_args()
    try:
        {"discovery": discovery, "catalog": catalog_writes, "query": query, "watch": watch}[args.part](args)
    finally:
        shutil.rmtree(DATA, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
