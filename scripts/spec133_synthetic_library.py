"""Spec 133: build a disposable synthetic library for previews and measurements.

The library lives under a data root the caller names (it must not be a real
CellXplorer root, and it must be empty or absent). It holds:

* ``--cells`` parsed Cells, each a copy of the committed golden NDAX
  ``tests/fixtures/golden_analysis/sources/cycles_time_steps.ndax`` with a
  unique ZIP archive comment, so every Cell has its own source hash while its
  parsed data stays identical (the ZIP comment is not read by the parser);
* ``--extra-cells`` Cells that exist only as database rows (for list timings and
  the 500-sample panel), with no source file;
* three analyses: "Spec 133 Cycles" and "Spec 133 Time capacity" over the parsed
  Cells, and "Spec 133 many samples" over ``--many-samples`` Cells (parsed ones
  first, then database-only ones).

It talks to the app only through its own modules and HTTP routes on an
in-process client, bound to the disposable root before anything is imported.

    python scripts\\spec133_synthetic_library.py --data-root %TEMP%\\cx133 --cells 72 --extra-cells 600
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources" / "cycles_time_steps.ndax"


def refuse_real_root(path: Path) -> None:
    home = Path.home()
    resolved = path.resolve()
    for name in (".cellxplorer", ".cellxplorer-beta", ".cellxplorer-alpha"):
        real = (home / name).resolve()
        if resolved == real or real in resolved.parents or resolved in real.parents:
            raise SystemExit(f"Refusing to use a real CellXplorer data root: {path}")


def _vary_zip(path: Path, index: int) -> None:
    with zipfile.ZipFile(path, "a") as archive:
        archive.comment = f"cellxplorer-spec133-{index:06d}".encode("ascii")


def build(data_root: Path, *, cells: int, extra_cells: int, many_samples: int) -> dict:
    refuse_real_root(data_root)
    marker = data_root / "spec133-library.json"
    if data_root.exists() and any(data_root.iterdir()) and not (data_root / "spec133-sources").is_dir():
        raise SystemExit(f"Data root is not empty and is not a Spec 133 library: {data_root}")
    if marker.exists():
        return json.loads(marker.read_text(encoding="utf-8"))
    data_root.mkdir(parents=True, exist_ok=True)
    os.environ["CELLXPLORER_DATA"] = str(data_root)
    os.environ.pop("CELLXPLORER_API_TOKEN", None)
    sys.path.insert(0, str(ROOT / "backend"))

    from app import db as app_db  # noqa: E402
    from app.config import DB_PATH  # noqa: E402
    from app.models import Cell, Test, TestFile  # noqa: E402
    from app.services import scanner  # noqa: E402

    refuse_real_root(Path(DB_PATH).parent)
    status = app_db.initialize_database()
    if not status.compatible:
        raise SystemExit(f"Migration failed: {status}")

    sources = data_root / "spec133-sources"
    sources.mkdir(exist_ok=True)
    started = time.perf_counter()
    parsed_ids: list[int] = []
    with app_db.SessionLocal() as db:
        # Resume a build that stopped after parsing: reuse the Cells already there.
        existing = {name: cell_id for cell_id, name in db.query(Cell.id, Cell.name).all()}
        for index in range(1, cells + 1):
            if f"Spec 133 cell {index:03d}" in existing:
                parsed_ids.append(existing[f"Spec 133 cell {index:03d}"])
                continue
            path = sources / f"spec133-cell-{index:03d}.ndax"
            shutil.copyfile(GOLDEN, path)
            _vary_zip(path, index)
            source = scanner.ingest_path(db, path, parse_now=False)
            cell = Cell(name=f"Spec 133 cell {index:03d}")
            db.add(cell)
            db.flush()
            test = Test(cell_id=cell.id, name="Imported file")
            db.add(test)
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            db.commit()
            scanner.parse_file(db, source)
            parsed_ids.append(cell.id)
        extra_ids: list[int] = []
        for index in range(1, extra_cells + 1):
            if f"Spec 133 listed cell {index:04d}" in existing:
                extra_ids.append(existing[f"Spec 133 listed cell {index:04d}"])
                continue
            cell = Cell(name=f"Spec 133 listed cell {index:04d}", description=f"Synthetic row {index}")
            db.add(cell)
            db.flush()
            db.add(Test(cell_id=cell.id, name="Imported file"))
            extra_ids.append(cell.id)
        db.commit()
    parse_s = time.perf_counter() - started

    from fastapi.testclient import TestClient  # noqa: E402
    from app.main import app  # noqa: E402

    analyses = {}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        def create(title: str, ids: list[int]) -> int:
            response = client.post("/api/analyses", json={
                "title": title, "entries": [{"kind": "cell", "ref_id": cell_id} for cell_id in ids],
            })
            response.raise_for_status()
            return int(response.json()["id"])

        analyses["cycles"] = create("Spec 133 Cycles", parsed_ids)
        analyses["time_capacity"] = create("Spec 133 Time capacity", parsed_ids)
        if many_samples:
            analyses["many_samples"] = create("Spec 133 many samples", (parsed_ids + extra_ids)[:many_samples])
    app_db.engine.dispose()
    result = {
        "data_root": str(data_root), "parsed_cells": len(parsed_ids), "extra_cells": extra_cells,
        "parsed_cell_ids": parsed_ids, "analyses": analyses, "parse_s": round(parse_s, 1),
    }
    marker.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--cells", type=int, default=72)
    parser.add_argument("--extra-cells", type=int, default=0)
    parser.add_argument("--many-samples", type=int, default=500)
    args = parser.parse_args()
    result = build(args.data_root, cells=args.cells, extra_cells=args.extra_cells, many_samples=args.many_samples)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
