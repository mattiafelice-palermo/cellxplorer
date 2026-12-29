"""Spec 138.2 S3: search reads Neware Excel headers from the open archive.

The archive reading must give python-calamine's rows exactly, or hand the
workbook to calamine. Import keeps the calamine reading.
"""
from __future__ import annotations

import io
import os
import unittest
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))

import python_calamine  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402

from backend.app.services import neware_excel  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from tests import test_neware_excel as neware_tests  # noqa: E402

_STYLED_TEMPLATE: bytes | None = None


def _template() -> bytes:
    global _STYLED_TEMPLATE
    if _STYLED_TEMPLATE is None:
        book = Workbook()
        book.active.title = "test"
        book.active["A1"] = "x"
        book.active["B1"] = datetime(2026, 1, 1)
        buffer = io.BytesIO()
        book.save(buffer)
        _STYLED_TEMPLATE = buffer.getvalue()
    return _STYLED_TEMPLATE


def _book(folder: Path, sheet_xml: bytes, shared: list[bytes] | None = None) -> Path:
    """A one-sheet workbook whose ``test`` sheet data is ``sheet_xml``. Style 1 is a date format."""
    source = zipfile.ZipFile(io.BytesIO(_template()))
    path = folder / f"book{len(list(folder.iterdir()))}.xlsx"
    with zipfile.ZipFile(path, "w") as out:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                start, end = data.index(b"<sheetData"), data.index(b"</sheetData>") + len(b"</sheetData>")
                data = data[:start] + b"<sheetData>" + sheet_xml + b"</sheetData>" + data[end:]
            if info.filename != "xl/sharedStrings.xml":
                out.writestr(info, data)
        out.writestr("xl/sharedStrings.xml", b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                     + b"".join(shared or []) + b"</sst>")
    return path


def _archive_rows(path: Path):
    with zipfile.ZipFile(path) as archive:
        cells = neware_excel._archive_sheet_cells(archive.read("xl/worksheets/sheet1.xml"))
        count = max([value for kind, value in cells.values() if kind == "s"], default=-1) + 1
        return neware_excel._archive_rows(cells, neware_excel._archive_shared_strings(archive, count),
                                          neware_excel._archive_plain_number_styles(archive))


def _calamine_rows(path: Path):
    workbook = python_calamine.load_workbook(str(path))
    try:
        return [tuple(row) for row in workbook.get_sheet_by_name("test").iter_rows()]
    finally:
        workbook.close()


def _text(value: str) -> bytes:
    return f"<si><t>{value}</t></si>".encode()


class ArchiveRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        # Build the template and load both readers once, outside the timed tests.
        path = _book(Path(folder.name), b'<row r="1"><c r="A1"><v>1</v></c></row>')
        _archive_rows(path)
        _calamine_rows(path)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_rows_equal_calamine(self):
        cases = {
            "offset start, booleans": (b'<row r="3"><c r="C3" t="s"><v>0</v></c><c r="E3"><v>1</v></c></row>'
                                       b'<row r="5"><c r="D5" t="b"><v>1</v></c><c r="E5" t="b"><v>0</v></c></row>', [_text("a")]),
            "empty strings": (b'<row r="1"><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>0</v></c></row>'
                              b'<row r="2"><c r="D2" t="inlineStr"><is><t></t></is></c></row>', [_text("a"), b"<si><t/></si>"]),
            "inline and rich text": (b'<row r="1"><c r="A1" t="inlineStr"><is><r><t>a</t></r><r><t xml:space="preserve"> b </t></r>'
                                     b'</is></c><c r="B1" t="s"><v>0</v></c></row>',
                                     [b"<si><r><rPr><b/></rPr><t>x</t></r><r><t>&amp;&#233;\xc2\xb5</t></r></si>"]),
            "styled empty edges, numbers": (b'<row r="1"><c r="A1" s="0"/><c r="B1"><v>2.50</v></c><c r="C1" t="n"><v>1E3</v></c>'
                                            b'<c r="D1"><v>-0.1</v></c><c r="F1" s="1"/></row><row r="9"><c r="A9" s="0"/></row>', []),
            "rows without numbers": (b'<row><c r="A1"><v>1</v></c></row><row><c r="A2"><v>4.2000000000000002</v></c></row>', []),
        }
        for name, (sheet_xml, shared) in cases.items():
            with self.subTest(name):
                path = _book(self.folder, sheet_xml, shared)
                self.assertEqual(_archive_rows(path), _calamine_rows(path))

    def test_unsure_cells_hand_over_to_calamine(self):
        cases = {
            "date format": (b'<row r="1"><c r="A1" s="1"><v>46000</v></c></row>', []),
            "error": (b'<row r="1"><c r="A1" t="e"><v>#N/A</v></c></row>', []),
            "formula": (b'<row r="1"><c r="A1" t="str"><f>B1</f><v>x</v></c></row>', []),
            "spaced number": (b'<row r="1"><c r="A1"><v> 1</v></c></row>', []),
            "phonetic text": (b'<row r="1"><c r="A1" t="s"><v>0</v></c></row>', [b"<si><t>a</t><rPh><t>b</t></rPh></si>"]),
            "carriage return": (b'<row r="1"><c r="A1" t="s"><v>0</v></c></row>', [b"<si><t>a\r\nb</t></si>"]),
            "empty sheet": (b"", []),
        }
        for name, (sheet_xml, shared) in cases.items():
            with self.subTest(name), self.assertRaises(neware_excel._ArchiveRowsUnsure):
                _archive_rows(_book(self.folder, sheet_xml, shared))

    def test_a_redefined_builtin_number_format_hands_over_to_calamine(self):
        path = _book(self.folder, b'<row r="1"><c r="A1" s="1"><v>46000</v></c></row>')
        source = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
        styles = source.read("xl/styles.xml")
        self.assertIn(b'numFmtId="164"', styles)
        with zipfile.ZipFile(path, "w") as out:
            for info in source.infolist():
                # Id 2 is the built-in "0.00"; this workbook gives it the date format.
                out.writestr(info, styles.replace(b'numFmtId="164"', b'numFmtId="2"')
                             if info.filename == "xl/styles.xml" else source.read(info.filename))
        self.assertIsInstance(_calamine_rows(path)[0][0], date)
        with self.assertRaises(neware_excel._ArchiveRowsUnsure):
            _archive_rows(path)


class SearchMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        # Real exports write the start times as text; the test builder writes dates.
        cls.dated = cls.folder / "dated.xlsx"
        cls.dated.write_bytes(neware_tests._metadata_bytes())
        book = load_workbook(cls.dated)
        for sheet in (book["test"], book["unit"]):
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, datetime):
                        cell.value = cell.value.strftime("%Y-%m-%d %H:%M:%S")
                        cell.number_format = "General"
        cls.textual = cls.folder / "textual.xlsx"
        book.save(cls.textual)

    def calamine_result(self, path):
        with patch.object(neware_excel, "_read_archive_metadata_inputs", side_effect=neware_excel._ArchiveRowsUnsure("off")):
            return neware_excel.read_metadata_fast(path)

    def test_text_dates_read_from_the_archive_without_calamine(self):
        expected = self.calamine_result(self.textual)
        with patch.object(neware_excel._python_calamine, "load_workbook", side_effect=AssertionError("calamine")), \
                patch.object(zipfile, "ZipFile", wraps=zipfile.ZipFile) as opens, neware_excel.shared_workbook(self.textual):
            self.assertEqual(neware_excel.read_metadata_fast(self.textual), expected)
        self.assertEqual(opens.call_count, 1)

    def test_dated_workbook_takes_calamine_and_equals_it(self):
        with patch.object(neware_excel, "_read_calamine_metadata_inputs",
                          wraps=neware_excel._read_calamine_metadata_inputs) as calamine:
            result = neware_excel.read_metadata_fast(self.dated)
        calamine.assert_called_once()
        self.assertEqual(result, self.calamine_result(self.dated))

    def test_import_keeps_the_calamine_reading(self):
        with patch.object(neware_excel, "_read_archive_metadata_inputs", side_effect=AssertionError("archive")):
            neware_excel.read_metadata(self.textual)


if __name__ == "__main__":
    unittest.main()
