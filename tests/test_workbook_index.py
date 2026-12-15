"""Spec 130 Part C: index each Excel workbook with one open of the file.

C-1 counts opens and read requests on the indexing path (`inspect_fact`) per
workbook kind, before (`workbook_format` then `read_header_metadata(...,
fast_excel_hint=True)`) and after (`parsing.index_workbook`). The gate: the
same recognition, supplier, metadata state, metadata fields, raw map, errors
and error kinds for every workbook the tests build.
"""
from __future__ import annotations

import builtins
import io
import os
import re
import shutil
import unittest
import zipfile
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import import_search_worker, lean_reads, maccor_records, neware_excel, parsing
from backend.app.services.filesystem_cleanup import TemporaryDirectory


# ---------------------------------------------------------------------------
# I/O accounting
# ---------------------------------------------------------------------------


class IOCount:
    def __init__(self, target: Path):
        self.target = os.path.normcase(os.path.abspath(target))
        self.opens = 0
        self.calamine_opens = 0
        self.requests = 0


class _CountingFileIO(io.FileIO):
    account: IOCount | None = None

    def readinto(self, buffer):
        self.account.requests += 1
        return super().readinto(buffer)

    def readall(self):
        self.account.requests += 1
        return super().readall()


@contextmanager
def count_io(target: Path):
    """Count Python opens and OS read requests of ``target``, and calamine loads.

    python-calamine opens and reads in Rust, so its loads count as one open
    each and their reads are not counted.
    """
    account = IOCount(target)
    real_open = io.open

    def counting_open(file, mode="r", buffering=-1, *args, **kwargs):
        if (isinstance(file, (str, os.PathLike)) and "r" in mode and "b" in mode and "+" not in mode
                and os.path.normcase(os.path.abspath(os.fspath(file))) == account.target):
            account.opens += 1
            counting = type("CountingFileIO", (_CountingFileIO,), {"account": account})
            raw = counting(os.fspath(file), "rb")
            if buffering == 0:
                return raw
            return io.BufferedReader(raw, buffer_size=io.DEFAULT_BUFFER_SIZE if buffering < 0 else buffering)
        return real_open(file, mode, buffering, *args, **kwargs)

    calamine = neware_excel._python_calamine
    real_load = calamine.load_workbook if calamine is not None else None

    def counting_load(source, *args, **kwargs):
        if isinstance(source, (str, os.PathLike)) and \
                os.path.normcase(os.path.abspath(os.fspath(source))) == account.target:
            account.calamine_opens += 1
        return real_load(source, *args, **kwargs)

    # Spec 132.1: the read-through reader opens sources with
    # ``lean_reads.LeanSourceFile`` (``os.open``), which counts the same way.
    real_lean_init = lean_reads.LeanSourceFile.__init__
    real_lean_readinto = lean_reads.LeanSourceFile.readinto

    def counting_lean_init(self, path):
        real_lean_init(self, path)
        self._counted = os.path.normcase(os.path.abspath(self.name)) == account.target
        if self._counted:
            account.opens += 1

    def counting_lean_readinto(self, buffer):
        if getattr(self, "_counted", False):
            account.requests += 1
        return real_lean_readinto(self, buffer)

    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(io, "open", counting_open))
        stack.enter_context(mock.patch.object(builtins, "open", counting_open))
        stack.enter_context(mock.patch.object(lean_reads.LeanSourceFile, "__init__", counting_lean_init))
        stack.enter_context(mock.patch.object(lean_reads.LeanSourceFile, "readinto", counting_lean_readinto))
        if calamine is not None:
            stack.enter_context(mock.patch.object(calamine, "load_workbook", counting_load))
        yield account


# ---------------------------------------------------------------------------
# Reference (pre-130) indexing of a workbook
# ---------------------------------------------------------------------------


def reference_index(path: Path, metadata: bool = False, include_protocol: bool = True):
    kind = parsing.workbook_format(path)
    return kind, (parsing.read_header_metadata(path, fast_excel_hint=True, include_protocol=include_protocol)
                  if metadata else None)


def new_index(path: Path, metadata: bool):
    return parsing.index_workbook(path, metadata=metadata)


def outcome(function, *args):
    try:
        return "ok", function(*args)
    except Exception as exc:  # noqa: BLE001 - compare whatever is raised
        return type(exc), str(exc)


@contextmanager
def reference_inspect_fact():
    """`inspect_fact` with the pre-130 workbook branch (and without Spec 138.2 S3's archive reading)."""
    with mock.patch.object(parsing, "index_workbook", reference_index), \
            mock.patch.object(neware_excel, "_read_archive_metadata_inputs",
                              side_effect=neware_excel._ArchiveRowsUnsure("reference")):
        yield


def fact_for(path: Path) -> dict:
    stat = path.stat()
    return {"path": str(path), "extension": ".xlsx", "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "recognition": "pending", "supplier": None}


# ---------------------------------------------------------------------------
# Workbooks
# ---------------------------------------------------------------------------


def build_workbooks(root: Path) -> dict[str, Path]:
    from openpyxl import Workbook

    from tests import test_neware_excel as neware_tests
    from tests.import_search_parity_support import build_corpus
    from tests.test_maccor_record_formats import record_export

    corpus = root / "corpus"
    build_corpus(corpus)
    books = {path.relative_to(corpus).as_posix(): path for path in corpus.rglob("*.xlsx")}

    def add(name: str, writer) -> None:
        path = root / f"{name}.xlsx"
        writer(path)
        books[name] = path

    add("metadata_with_cycle", lambda path: neware_tests._write_metadata_workbook(path, include_cycle=True))
    add("synthetic_records", lambda path: neware_tests._write_synthetic_workbook(path))

    def shared_strings(path):
        neware_tests._write_metadata_workbook(path)
        neware_tests._convert_inline_strings_to_shared_strings(path)

    add("metadata_shared_strings", shared_strings)

    def duration_dialect(path):
        neware_tests._write_metadata_workbook(path)
        neware_tests._convert_plan_to_duration_dialect(path)

    add("plan_duration_dialect", duration_dialect)

    def record_sheet_only(path):
        book = Workbook()
        book.active.title = "record"
        book.active.append(["DataPoint", "Voltage(V)"])
        book.save(path)

    add("record_missing_columns", record_sheet_only)

    def empty_record(path):
        book = Workbook()
        book.active.title = "record"
        book.save(path)

    add("record_empty", empty_record)

    def maccor_without_statistics(path):
        book = Workbook()
        book.active.title = "Data"
        book.active.append(["Today''s Date", datetime(2026, 11, 22), "Date of Test:", datetime(2026, 11, 22),
                            "Filename:", "x.001", "Procedure", "p.000"])
        book.active.append(maccor_records.COLUMNS)
        book.save(path)

    add("maccor_data_only", maccor_without_statistics)

    def maccor_bad_header(path):
        book = Workbook()
        book.active.title = "Data"
        book.active.append(["Something else"])
        book.active.append(maccor_records.COLUMNS)
        book.create_sheet("Statistics").append(["TesterID:", "x"])
        book.save(path)

    add("maccor_bad_header", maccor_bad_header)

    def maccor_full(path):
        book = Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet.append(["Today''s Date", 46000.5, "Date of Test:", 46001.25, "Filename:", "rec.001",
                      "Procedure", "cyc.000", "A cell", "SCap", 0.5])
        sheet.append(maccor_records.COLUMNS)
        for row in record_export():
            row[11] = datetime.strptime(row[11], "%m/%d/%Y %H:%M:%S")
            sheet.append(row)
        stats = book.create_sheet("Statistics")
        stats.append(["TesterID:", "Maccor #2"])
        stats.append(["Channel Number:", 4])
        stats.append(["TestDesc:", "described"])
        stats.append(["Cycle", "Capacity"])
        book.save(path)

    add("maccor_serial_dates", maccor_full)

    def truncated(path):
        neware_tests._write_metadata_workbook(path)
        data = path.read_bytes()
        path.write_bytes(data[: len(data) - 40])

    add("truncated", truncated)

    def bad_member_crc(path):
        neware_tests._write_metadata_workbook(path)
        neware_tests._rewrite_member_central_crc(path, "xl/workbook.xml")

    add("bad_workbook_crc", bad_member_crc)

    def no_workbook_xml(path):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("hello.txt", "not a workbook")

    add("zip_not_workbook", no_workbook_xml)
    return books


class WorkbookIndexParityTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls._directory = TemporaryDirectory()
        cls.root = Path(cls._directory.__enter__())
        cls.books = build_workbooks(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._directory.__exit__(None, None, None)

    def test_index_workbook_matches_the_pre_130_calls(self):
        self.assertGreaterEqual(len(self.books), 15)
        for name, path in sorted(self.books.items()):
            for metadata in (True, False):
                with self.subTest(name, metadata=metadata):
                    expected = outcome(reference_index, path, metadata)
                    self.assertEqual(outcome(new_index, path, metadata), expected)

    def test_inspect_fact_matches_the_pre_130_fact(self):
        for name, path in sorted(self.books.items()):
            for metadata in (True, False):
                with self.subTest(name, metadata=metadata):
                    with reference_inspect_fact():
                        expected = import_search_worker.inspect_fact(fact_for(path), metadata)
                    actual = import_search_worker.inspect_fact(fact_for(path), metadata)
                    self.assertEqual(actual, expected)

    def test_import_header_read_is_unchanged(self):
        """Import keeps calling `read_header_metadata(path)` with no shared archive."""
        for name, path in sorted(self.books.items()):
            with self.subTest(name):
                first = parsing.read_header_metadata(path)
                with mock.patch.object(parsing.range_reads, "open_read_through",
                                       side_effect=AssertionError("import must not use the indexing open")):
                    self.assertEqual(parsing.read_header_metadata(path), first)

    def test_missing_workbook_raises_what_it_raised_before(self):
        missing = self.root / "missing.xlsx"
        expected = outcome(reference_index, missing, True)
        self.assertEqual(expected[0], neware_excel.InvalidNewareExcelError)
        self.assertEqual(outcome(new_index, missing, True), expected)

    def test_a_whole_shared_string_read_streams_within_the_budget(self):
        """A `record` header with no shared strings reads the whole table (Spec 130 C)."""
        import random

        from backend.app.services import range_reads

        path = self.root / "numeric_header.xlsx"
        rng = random.Random(1)
        table = (b'<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 + b"".join(b"<si><t>" + rng.randbytes(24).hex().encode() + b"</t></si>" for _ in range(120_000))
                 + b"</sst>")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml",
                             '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                             '<sheets><sheet name="record" sheetId="1" r:id="rId1"/></sheets></workbook>')
            archive.writestr("xl/_rels/workbook.xml.rels",
                             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                             '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
            archive.writestr("xl/worksheets/sheet1.xml",
                             '<worksheet><sheetData><row r="1"><c r="A1"><v>1</v></c></row>'
                             '<row r="2"><c r="A2" t="s"><v>0</v></c></row></sheetData></worksheet>')
            archive.writestr("xl/sharedStrings.xml", table)
        budget = 256 << 10
        # The budget, the chunk being read, the next fetch and the tail.
        bound = budget + 2 * range_reads.MAX_SEQUENTIAL_FETCH_BYTES + range_reads.DEFAULT_TAIL_BYTES
        # Larger than the bound, so a reader that kept every byte would fail it.
        self.assertGreater(path.stat().st_size, bound)
        opened = []
        real = range_reads.open_read_through

        def spy(source_path, **options):
            source = real(source_path, **options)
            opened.append(source)
            return source

        peak = [0]
        real_read_range = range_reads.ReadThroughFile._read_range

        def tracking_read_range(source, start, end):
            data = real_read_range(source, start, end)
            peak[0] = max(peak[0], source.held_bytes())
            return data

        for metadata in (True, False):
            with self.subTest(metadata=metadata):
                expected = outcome(reference_index, path, metadata)
                with mock.patch.object(range_reads, "WORKBOOK_MAX_HELD_BYTES", budget),                         mock.patch.object(parsing.range_reads, "open_read_through", spy),                         mock.patch.object(range_reads.ReadThroughFile, "_read_range", tracking_read_range):
                    self.assertEqual(outcome(new_index, path, metadata), expected)
        self.assertTrue(opened and all(source.closed for source in opened))
        self.assertLessEqual(peak[0], bound)

    def test_file_is_closed_on_every_path(self):
        from backend.app.services import range_reads

        opened = []
        real = range_reads.open_read_through

        def spy(path, **options):
            source = real(path, **options)
            opened.append(source)
            return source

        with mock.patch.object(parsing.range_reads, "open_read_through", spy):
            for path in self.books.values():
                outcome(new_index, path, True)
        self.assertGreaterEqual(len(opened), len(self.books) - 1)
        self.assertTrue(all(source.closed for source in opened))


class WorkbookIndexIOCountTests(unittest.TestCase):
    """C-1: opens and read requests per workbook kind (Spec 130's table)."""

    @classmethod
    def setUpClass(cls):
        cls._directory = TemporaryDirectory()
        root = Path(cls._directory.__enter__())
        books = build_workbooks(root)
        cls.kinds = {
            "neware": books["neware/neware_export.xlsx"],
            "maccor": books["maccor/maccor_trace.xlsx"],
            "unsupported": books["other/unrelated.xlsx"],
        }

    @classmethod
    def tearDownClass(cls):
        cls._directory.__exit__(None, None, None)

    def big_workbook(self) -> Path:
        """A Neware export with a multi-megabyte record sheet, like real ones."""
        from tests.test_neware_excel import _write_metadata_workbook

        path = Path(self._directory.name) / "large_neware.xlsx"
        if not path.exists():
            _write_metadata_workbook(path)
            # Repeat the already encoded row instead of constructing a million
            # openpyxl Cell objects. Keep every absolute row and cell address.
            with zipfile.ZipFile(path) as book:
                parts = {name: book.read(name) for name in book.namelist()}
            sheet = parts["xl/worksheets/sheet1.xml"]
            row = re.search(rb'<row r="2".*?</row>', sheet).group()
            template = re.sub(rb' r="([A-Z]*)2"', rb' r="\1#"', row)
            n = sheet.count(b"<row ")
            extra = b"".join(template.replace(b"#", str(i).encode()) for i in range(n + 1, n + 60_001))
            sheet = re.sub(rb'(<dimension ref="A1:[A-Z]+)\d+"', lambda m: m[1]+str(n+60_000).encode()+b'"', sheet)
            parts["xl/worksheets/sheet1.xml"] = sheet.replace(b"</sheetData>", extra + b"</sheetData>")
            self.assertEqual(parts["xl/worksheets/sheet1.xml"].count(b"<row "), n + 60_000)
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
                for name, data in parts.items():
                    book.writestr(name, data)
            self.assertGreater(path.stat().st_size, 2_500_000)
        return path

    def measure(self, path: Path, metadata: bool, *, before: bool):
        with ExitStack() as stack:
            if before:
                stack.enter_context(reference_inspect_fact())
            account = stack.enter_context(count_io(path))
            import_search_worker.inspect_fact(fact_for(path), metadata)
        return account.opens, account.calamine_opens, account.requests

    def test_counts(self):
        # (python opens, calamine opens, read requests) through inspect_fact.
        expected = {
            ("neware", True): ((2, 1, None), (1, 1, None)),
            ("neware", False): ((1, 0, None), (1, 0, None)),
            ("maccor", True): ((4, 1, None), (1, 1, None)),
            ("maccor", False): ((2, 0, None), (1, 0, None)),
            ("unsupported", True): ((2, 0, None), (1, 0, None)),
            ("unsupported", False): ((2, 0, None), (1, 0, None)),
        }
        report = {}
        for (kind, metadata), (want_before, want_after) in expected.items():
            path = self.kinds[kind]
            before = self.measure(path, metadata, before=True)
            after = self.measure(path, metadata, before=False)
            report[(kind, metadata)] = (before, after)
            with self.subTest(kind, metadata=metadata):
                self.assertEqual(before[:2], want_before[:2])
                self.assertEqual(after[:2], want_after[:2])
                self.assertLessEqual(after[2], before[2])
        big = self.big_workbook()
        for metadata in (True, False):
            before = self.measure(big, metadata, before=True)
            after = self.measure(big, metadata, before=False)
            report[("neware_2.7MB", metadata)] = (before, after)
            with self.subTest("large neware", metadata=metadata):
                self.assertEqual(after[:2], (1, 1 if metadata else 0))
                self.assertLessEqual(after[2], 3)
                self.assertGreater(before[2], after[2])
        print("\nSpec 130 C-1 (opens, calamine loads, read requests) before -> after:")
        for key, (before, after) in report.items():
            print(f"  {key}: {before} -> {after}")


if __name__ == "__main__":
    unittest.main()
