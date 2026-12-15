"""Spec 127 catalog-parity harness: one synthetic corpus, one full indexed pass.

`scripts/capture_import_search_parity.py` ran this on `main` before Spec 127 and
committed the snapshot to `tests/fixtures/import_search_parity_expected.json`.
`tests/test_import_search_parity.py` runs the same pass on the current code and
requires an identical snapshot. Volatile values (temporary root, file creation
time, first-indexed time, row ids, generation ids) are normalized or left out.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import queue
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
EXPECTED = REPOSITORY / "tests" / "fixtures" / "import_search_parity_expected.json"
FIXED_MTIME_NS = 1_780_000_000_000_000_000
CHANGED_MTIME_NS = FIXED_MTIME_NS + 7_000_000_000
QUERIES = ("cell", "synthetic", "maccor", "neware", "record", "cp", "garbage", "changed", "2026", "pn-1", "lfp", "zzz-none")
ENTRY_COLUMNS = ("canonical", "path", "name", "name_fold", "extension", "size", "mtime_ns", "modified_at",
                 "recognition", "metadata_state", "metadata_json", "metadata_version", "supplier", "technique",
                 "search_text", "folder_key")


def build_corpus(root: Path) -> None:
    from openpyxl import Workbook
    from backend.app.services import maccor_records
    from tests.biologic_mpr_fixture import write_cp_mpr, write_raw_mpr_layout, encode_gcpl_log
    from tests.test_maccor_binary import channel_file
    from tests.test_maccor_text import export_text
    from tests.test_neware_excel import _write_metadata_workbook
    from tests.test_maccor_record_formats import record_export

    sources = REPOSITORY / "tests" / "fixtures" / "golden_analysis" / "sources"
    neware = root / "neware"
    neware.mkdir(parents=True)
    shutil.copyfile(sources / "cycles_time_steps.ndax", neware / "cell_a.ndax")
    shutil.copyfile(sources / "dcir_source.ndax", neware / "cell_b.ndax")
    shutil.copyfile(sources / "cycles_time_steps.ndax", neware / "changed.ndax")
    (neware / "garbage.ndax").write_bytes(b"not a neware file" * 64)
    _write_metadata_workbook(neware / "neware_export.xlsx")
    maccor = root / "maccor"
    maccor.mkdir()
    (maccor / "record.txt").write_bytes(export_text().encode("cp1252"))
    (maccor / "synthetic.003").write_bytes(channel_file())
    (maccor / "unrelated.047").write_bytes(b"\x00" * 300)
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["Today''s Date", datetime(2026, 11, 22), "Date of Test:", datetime(2026, 11, 22),
                  "Filename:", "record.001", "Procedure", "cycling.000", "LFP", "SCap", .0123, "C Rate", 12.3])
    sheet.append(maccor_records.COLUMNS)
    for row in record_export():
        row[11] = datetime.strptime(row[11], "%m/%d/%Y %H:%M:%S")
        sheet.append(row)
    stats = book.create_sheet("Statistics")
    stats.append(["TesterID:", "Maccor #1"])
    stats.append(["Channel Number:", 7])
    stats.append(["Active material mass (mg):", 10])
    book.save(maccor / "maccor_trace.xlsx")
    other = root / "other"
    other.mkdir()
    Workbook().save(other / "unrelated.xlsx")
    (other / "garbage.xlsx").write_bytes(b"not a zip archive")
    write_cp_mpr(other / "cp.mpr")
    write_raw_mpr_layout(other / "ocv.mpr", technique_id=0x0B, column_ids=(1, 3, 4, 174), record_stride=13,
                         log_payload=encode_gcpl_log())
    write_raw_mpr_layout(other / "unsupported.mpr", technique_id=0x63, column_ids=(1, 3, 4), record_stride=9)
    (other / "notes.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    for path in root.rglob("*.xlsx"):
        if path.name != "garbage.xlsx":
            _deterministic_workbook(path)
    for path in root.rglob("*"):
        if path.is_file():
            os.utime(path, ns=(FIXED_MTIME_NS, FIXED_MTIME_NS))


def _deterministic_workbook(path: Path) -> None:
    """openpyxl stamps save times into docProps and member dates; fix both so sizes repeat."""
    import re
    import zipfile

    with zipfile.ZipFile(path) as archive:
        members = [(info, archive.read(info.filename)) for info in archive.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in members:
            if info.filename == "docProps/core.xml":
                data = re.sub(rb"(<dcterms:(?:created|modified)[^>]*>)[^<]*", rb"\g<1>2026-01-01T00:00:00Z", data)
            fixed = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(fixed, data)


class ScanEvents:
    """Observe committed single-root transitions without polling the catalog."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.transferring = threading.Event()
        self.finished = queue.Queue()
        publish = catalog.root_state

        def observe(root_id, **changes):
            result = publish(root_id, **changes)
            if changes.get("discovered"):
                self.transferring.set()
            if changes.get("status") in {"ready", "offline", "needs_attention"}:
                self.finished.put(changes["status"])
            return result

        catalog.root_state = observe

    def terminal(self, timeout=120):
        try:
            status = self.finished.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("indexing pass did not finish") from None
        state = self.catalog.roots()[0]
        assert state["status"] == status
        return state


def run_pass(directory: Path, *, readers: int = 4, flush_size: int | None = None, threads: int | None = None,
             corpus: Path | None = None) -> dict:
    """Index the corpus once and return the normalized catalog snapshot."""
    from backend.app.services.import_search_catalog import Catalog
    from backend.app.services.import_search_index import SearchIndexer

    root = directory / "sources"
    if corpus is None:
        build_corpus(root)
    else:
        shutil.copytree(corpus, root)
    catalog = Catalog(directory / "catalog.sqlite")
    events = ScanEvents(catalog)
    settings = dict(roots=[dict(id="root", path=str(root), enabled=True)],
                    formats=[".ndax", ".mpr", ".xlsx", ".txt", ".csv", ".NNN"],
                    metadata_enabled=True, refresh_hours=24, paused=False)
    indexer = SearchIndexer(catalog, monitoring=False, timeout=45, header_readers=readers)
    if threads is not None:
        indexer.header_threads = threads
    if flush_size is not None:
        indexer.header_flush_size = flush_size
    original = indexer._enrich_headers

    def change_then_enrich(*args, **kwargs):
        # "Changed during the pass": discovered with one fingerprint, read with another.
        changed = root / "neware" / "changed.ndax"
        with changed.open("ab") as stream:
            stream.write(b"\0" * 16)
        os.utime(changed, ns=(CHANGED_MTIME_NS, CHANGED_MTIME_NS))
        return original(*args, **kwargs)

    indexer._enrich_headers = change_then_enrich
    try:
        indexer.start(settings)
        indexer.configure(settings)
        state = events.terminal()
        progress = indexer.root_snapshots()[0]
    finally:
        indexer.stop()
    return snapshot(catalog, settings, root, state, progress)


def comparable(snapshot: dict) -> dict:
    """The snapshot with each entry's search text reduced to its distinct lines, in order.

    Spec 138.2 S4 stores the folded path, path key and canonical once each when
    they are equal. A search term holds no line break, so the distinct lines
    decide every match; the searches and full-text results stay compared as they are.
    """
    entries = [dict(entry, search_text="\n".join(dict.fromkeys(entry["search_text"].split("\n"))))
               for entry in snapshot["entries"]]
    return dict(snapshot, entries=entries)


def snapshot(catalog, settings: dict, root: Path, state: dict, progress: dict) -> dict:
    from backend.app.services.import_search_catalog import path_key

    replacements = [(str(root), "<ROOT>"), (path_key(str(root)), "<root>")]

    def normalize(value):
        if isinstance(value, str):
            for old, new in replacements:
                value = value.replace(old, new)
        return value

    with closing(sqlite3.connect(catalog.path)) as db:
        db.row_factory = sqlite3.Row
        entries = [{column: normalize(row[column]) for column in ENTRY_COLUMNS}
                   for row in db.execute("SELECT * FROM entries ORDER BY canonical")]
        generation = db.execute("SELECT generation FROM roots WHERE id='root'").fetchone()[0]
        memberships = [[row[0], normalize(row[1]), row[2] == generation]
                       for row in db.execute("SELECT root_id, canonical, generation FROM memberships ORDER BY canonical")]
        fts = {}
        if catalog.fts:
            db.execute("INSERT INTO search_fts(search_fts) VALUES('integrity-check')")
            for term in QUERIES:
                if len(term) >= 3:
                    fts[term] = [normalize(row[0]) for row in db.execute(
                        "SELECT e.canonical FROM search_fts f JOIN entries e ON e.id=f.rowid "
                        "WHERE search_fts MATCH ? ORDER BY e.canonical", ('"' + term + '"',))]
    searches = {}
    for term in ("", *QUERIES):
        result = catalog.search(settings, query=term, limit=500)
        searches[term] = dict(total=result["total"], items=sorted(normalize(item["canonical"]) for item in result["items"]))
    return dict(
        entries=entries, memberships=memberships, fts=fts, searches=searches,
        root=dict(status=state["status"], message=state["message"]),
        progress=dict(scan_phase=progress.get("scan_phase"), headers_completed=progress.get("headers_completed"),
                      headers_total=progress.get("headers_total")),
    )
