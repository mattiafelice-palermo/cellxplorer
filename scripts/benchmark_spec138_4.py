"""Spec 138.4: AI connection tool latency and statement counts on a disposable synthetic library.

Builds a 5,000-Cell library (1-2 BioLogic-like sources each, 8 KB header
documents, curated metadata, 300 replicate groups) in a temporary data folder
and times tools through ``mcp_tools.call_tool`` in process: ``find_samples``
without and with a technique filter, ``inspect_sample`` of a cell and of a
group, and a ``find_samples`` page with real names hidden. Each tool is run
once to warm up, then ``--repeats`` times; the median is printed with the
number of SQL statements.

``CX_BENCH_TREE`` runs the same measurement on another checkout's backend
(for example an exported base commit), so before and after use one script.

    python scripts/benchmark_spec138_4.py [--cells 5000] [--repeats 7]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TREE = Path(os.environ.get("CX_BENCH_TREE") or ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", type=int, default=5000)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    scratch = ROOT / "tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bench138-4-", dir=scratch) as directory:
        os.environ["CELLXPLORER_DATA"] = directory
        sys.path.insert(0, str(TREE / "backend"))
        from sqlalchemy import event
        from sqlalchemy.orm import Session

        from app.db import SessionLocal, engine
        from app.models import Cell, CellMetadata, ReplicateGroup, ReplicateGroupCell, SourceFile, Test, TestFile
        from app.services import mcp_access, mcp_tools
        from app.services.database_migrations import migrate_database
        from app.config import DB_PATH

        migrate_database(engine, Path(DB_PATH), backup_dir=Path(directory) / "backups")
        rng = random.Random(138)
        with Session(engine) as db:
            identifier = 0
            cells = []
            for index in range(args.cells):
                cell = Cell(name=f"bench cell {index:05d}")
                test = Test(cell=cell, name="internal")
                db.add_all([cell, test, CellMetadata(cell=cell, key="override.active_mass_mg", value="1.5")])
                for position in range(rng.choice([1, 1, 2])):
                    identifier += 1
                    header = {"settings": {"technique": rng.choice(["GCPL", "CP", "OCV"])}, "pad": "x" * 8000}
                    db.add(TestFile(test=test, position=position, file=SourceFile(
                        hash=f"{identifier:064d}", path=f"C:/bench/{identifier}.mpr", filename=f"{identifier}.mpr",
                        size=1, ext="mpr", header_meta=header, parse_status="parsed", cycle_count=40,
                        location_status="online", capacity_summary_status="ready", row_count=1000)))
                cells.append(cell)
            db.flush()
            for group_index in range(300):
                group = ReplicateGroup(name=f"bench group {group_index:03d}")
                db.add(group)
                db.flush()
                members = rng.sample(cells, 8)
                db.add_all([ReplicateGroupCell(group_id=group.id, cell_id=c.id, position=i) for i, c in enumerate(members)])
            db.commit()
            first_cell, first_group = cells[0].id, group.id
        engine.dispose()

        statements: list[str] = []
        event.listen(engine, "before_cursor_execute", lambda *a: statements.append(a[2]))

        def measure(name: str, tool: str, arguments: dict) -> dict:
            times, counts = [], []
            for repeat in range(args.repeats + 1):
                statements.clear()
                db = SessionLocal()
                try:
                    started = time.perf_counter()
                    result = mcp_tools.call_tool(db, tool, arguments, "bench", "bench-session")
                    elapsed = time.perf_counter() - started
                finally:
                    db.close()
                if result.get("isError"):
                    raise RuntimeError(f"{name}: {result}")
                if repeat:
                    times.append(elapsed * 1000)
                    counts.append(len(statements))
            return {"case": name, "median_ms": round(statistics.median(times), 1), "statements": counts[-1]}

        rows = [
            measure("find_samples", "find_samples", {"kind": "cell", "limit": 25}),
            measure("find_samples technique filter", "find_samples",
                    {"kind": "cell", "limit": 25, "filters": {"technique": "GCPL"}}),
            measure("inspect_sample cell", "inspect_sample", {"kind": "cell", "id": first_cell}),
            measure("inspect_sample group (8 members)", "inspect_sample", {"kind": "group", "id": first_group}),
        ]
        with Session(engine) as db:
            mcp_access.update_settings(db, hide_names=True)
            db.commit()
        rows.append(measure("find_samples, names hidden", "find_samples", {"kind": "cell", "limit": 25}))
        engine.dispose()
    print(json.dumps({"tree": "base" if TREE != ROOT else "current", "cells": args.cells, "results": rows}, indent=2))


if __name__ == "__main__":
    main()
