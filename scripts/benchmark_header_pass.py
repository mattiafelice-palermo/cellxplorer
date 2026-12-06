"""Spec 127 D6: one full header pass on a local synthetic corpus, in disposable data.

A background thread imitates the import picker's automatic search refresh every
two seconds while a location is scanning. On code without the Spec 127 marker the
refresh is foreground work, as it was before; with the marker it is exempt. The
script reports wall time, headers/s, reader process starts, peak catalog WAL size
and catalog write transactions. It never opens the user's catalog or library.

    python scripts\\benchmark_header_pass.py --files 400
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_corpus(directory: Path, files: int) -> None:
    from openpyxl import Workbook
    sources = sorted((ROOT / "tests" / "fixtures" / "golden_analysis" / "sources").glob("*.ndax"))
    for index in range(files):
        folder = directory / f"group-{index % 20:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        if index % 25 == 24:
            Workbook().save(folder / f"workbook_{index:05d}.xlsx")
        else:
            shutil.copyfile(sources[index % len(sources)], folder / f"cell_{index:05d}.ndax")


def run(files: int, refresh_seconds: float) -> dict:
    from backend.app.services import import_search_headers as headers
    from backend.app.services.import_search_catalog import Catalog, FORMATS
    from backend.app.services.import_search_index import SearchIndexer
    from backend.app.services.index_admission import IndexAdmission, foreground_request

    marked = "refresh" in inspect.signature(foreground_request).parameters
    with tempfile.TemporaryDirectory(prefix="cellxplorer-header-pass-") as temporary:
        directory = Path(temporary)
        build_corpus(directory / "sources", files)
        catalog = Catalog(directory / "catalog.sqlite")
        wal = Path(str(catalog.path) + "-wal")
        settings = dict(roots=[dict(id="bench", path=str(directory / "sources"), enabled=True)],
                        formats=list(FORMATS), metadata_enabled=True, refresh_hours=0, paused=False)
        admission = IndexAdmission(startup_grace=0)
        indexer = SearchIndexer(catalog, monitoring=False, admission=admission.allowed)
        transactions, reader_pids = [0], set()
        original_apply = catalog.apply_batch

        def apply(*args, **kwargs):
            transactions[0] += 1
            return original_apply(*args, **kwargs)

        catalog.apply_batch = apply
        original_trace = headers.trace

        def trace(event, **values):
            if event == "header_dispatch":
                reader_pids.add(values.get("reader_pid"))
            return original_trace(event, **values)

        headers.trace = trace
        done = threading.Event()
        peak_wal, refreshes = [0], [0]

        def refresh_loop():
            path = "/api/import-search/query"
            while not done.wait(refresh_seconds):
                foreground = foreground_request(path, refresh=True) if marked else foreground_request(path)
                if foreground:
                    with admission.foreground():
                        catalog.search(settings, query="")
                else:
                    catalog.search(settings, query="")
                refreshes[0] += 1

        def wal_loop():
            while not done.wait(0.05):
                try:
                    peak_wal[0] = max(peak_wal[0], wal.stat().st_size)
                except OSError:
                    pass

        threads = [threading.Thread(target=refresh_loop, daemon=True), threading.Thread(target=wal_loop, daemon=True)]
        for thread in threads:
            thread.start()
        started = time.monotonic()
        try:
            indexer.start(settings)
            indexer.configure(settings)
            header_started = None
            while True:
                state = catalog.roots()[0]
                progress = indexer.root_snapshots()[0]
                if header_started is None and progress.get("scan_phase") == "metadata":
                    header_started = time.monotonic()
                if state["status"] not in ("queued", "scanning"):
                    break
                time.sleep(0.05)
            finished = time.monotonic()
        finally:
            done.set()
            indexer.stop()
            headers.trace = original_trace
        header_seconds = finished - (header_started or started)
        return dict(
            code="Spec 127" if marked else "before Spec 127", files=files, refresh_seconds=refresh_seconds,
            status=state["status"], headers=progress.get("headers_completed"),
            wall_seconds=round(finished - started, 2), header_seconds=round(header_seconds, 2),
            headers_per_second=round((progress.get("headers_completed") or 0) / header_seconds, 2),
            reader_process_starts=len(reader_pids), peak_wal_bytes=peak_wal[0],
            catalog_header_transactions=transactions[0], refreshes=refreshes[0],
        )


if __name__ == "__main__":
    os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--files", type=int, default=400)
    parser.add_argument("--refresh-seconds", type=float, default=2.0)
    args = parser.parse_args()
    print(json.dumps(run(args.files, args.refresh_seconds), indent=2))
