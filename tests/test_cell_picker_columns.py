"""Spec 133 Part A: optional Cell picker columns, batched and only when asked for."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402
from app.migrations.versions import v0008_source_list_index, v0009_source_picker_index  # noqa: E402
from app.models import (  # noqa: E402
    Analysis,
    Cell,
    Folder,
    FolderCell,
    ReplicateGroup,
    ReplicateGroupCell,
    SourceFile,
    Test,
    TestFile,
)
from app.routers import library  # noqa: E402
from app.services import database_maintenance  # noqa: E402
from backend.app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402

NEW_KEYS = {
    "instrument", "channel", "barcode", "test_start",
    "folder_names", "replicate_group_names", "analysis_count",
}


class CellPickerColumnTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        path = Path(self._tmp.name).resolve() / "library.db"
        self.engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})
        copy_schema(self.engine, Base.metadata)
        with self.engine.begin() as connection:
            connection.exec_driver_sql(
                f"CREATE INDEX {database_maintenance.SOURCE_LIST_INDEX} ON source_files "
                f"({', '.join(v0008_source_list_index.COLUMNS)})"
            )
            connection.exec_driver_sql(
                f"CREATE INDEX {database_maintenance.SOURCE_PICKER_INDEX} ON source_files "
                f"({', '.join(v0009_source_picker_index.KEY_COLUMNS)}, {v0009_source_picker_index.TECHNIQUE_EXPRESSION})"
            )
        self.Session = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        self.statements: list[str] = []
        event.listen(self.engine, "before_cursor_execute", self._capture)

    def tearDown(self):
        event.remove(self.engine, "before_cursor_execute", self._capture)
        self.engine.dispose()
        self._tmp.cleanup()

    def _capture(self, _conn, _cursor, statement, _parameters, _context, _many):
        self.statements.append(statement)

    def _populate(self, cells: int) -> list[int]:
        with self.Session() as db:
            folder_a, folder_b = Folder(name="Batch B"), Folder(name="Batch a")
            group = ReplicateGroup(name="Replicates 1")
            db.add_all([folder_a, folder_b, group])
            db.flush()
            identifier = 0
            ids = []
            for index in range(cells):
                cell = Cell(name=f"Cell {index:03d}", description=f"First line {index}\nsecond")
                test = Test(cell=cell, name="internal")
                db.add_all([cell, test])
                for position in range(2):
                    identifier += 1
                    db.add(TestFile(test=test, position=position, file=SourceFile(
                        hash=f"{identifier:064d}", path=f"C:/missing/{identifier}.ndax",
                        filename=f"{identifier}.ndax", size=1, ext="ndax",
                        device_info=f" Device {position} ", channel=f"{index}-{position}",
                        barcode=f"BC{index}-{position}" if position else None,
                        start_time=f"2026-0{position + 1}-01 10:00:00",
                        header_meta={"pad": "x" * 2000},
                    )))
                db.flush()
                ids.append(cell.id)
            db.add_all([
                FolderCell(folder_id=folder_a.id, cell_id=ids[0]),
                FolderCell(folder_id=folder_b.id, cell_id=ids[0]),
                ReplicateGroupCell(group_id=group.id, cell_id=ids[1]),
            ])
            db.flush()
            db.add_all([
                Analysis(title="A", spec={"selection": {"entries": [
                    {"kind": "cell", "ref_id": ids[0]}, {"kind": "cell", "ref_id": ids[0]},
                ]}}),
                Analysis(title="B", spec={"selection": {"entries": [
                    {"kind": "cell", "ref_id": ids[1]}, {"kind": "replicate_group", "ref_id": group.id},
                ]}}),
                Analysis(title="C", spec={"selection": {"entries": [
                    {"kind": "replicate_group", "ref_id": group.id}, {"kind": "cell", "ref_id": "bad"},
                ]}}),
                Analysis(title="D", spec={"selection": {}}),
            ])
            db.commit()
            return ids

    def _list(self, picker_columns: str | None = None) -> list[dict]:
        self.statements.clear()
        with self.Session() as db:
            return library.list_cells(
                search=None, tag=None, folder_id=None, project_id=None, include_archived=True,
                include_picker_metadata=True, picker_columns=picker_columns, db=db,
            )

    def test_every_optional_column_has_its_value(self):
        ids = self._populate(3)
        rows = {row["id"]: row for row in self._list(",".join(library.CELL_PICKER_COLUMN_SETS))}
        first = rows[ids[0]]
        self.assertEqual(first["instrument"], "Device 1")  # the tail source, trimmed
        self.assertEqual(first["channel"], "0-1")
        self.assertEqual(first["barcode"], "BC0-1")
        self.assertEqual(first["test_start"], "2026-01-01 10:00:00")  # the first source
        self.assertEqual(first["folder_names"], ["Batch a", "Batch B"])
        self.assertEqual(first["replicate_group_names"], [])
        self.assertEqual(first["analysis_count"], 1)  # listed twice in one analysis
        second = rows[ids[1]]
        self.assertEqual(second["replicate_group_names"], ["Replicates 1"])
        self.assertEqual(second["analysis_count"], 2)  # directly in B, through the group in B and C
        self.assertEqual(rows[ids[2]]["analysis_count"], 0)
        # Columns that need no set come from fields the list already carries.
        self.assertEqual(first["n_files"], 2)
        self.assertTrue(first["description"].startswith("First line 0"))
        self.assertIn("active_mass_mg", first["scientific_metadata"])
        self.assertEqual([facet["format"] for facet in first["source_facets"]], [".ndax", ".ndax"])

    def test_the_default_list_adds_nothing_and_reads_no_new_columns(self):
        self._populate(3)
        rows = self._list()
        self.assertFalse(NEW_KEYS & set(rows[0]))
        joined = "\n".join(self.statements)
        for column in ("device_info", "barcode", "start_time", "replicate_group_cells", "analyses"):
            self.assertNotIn(column, joined)

    def test_each_set_is_one_batched_query_whatever_the_number_of_cells(self):
        self._populate(3)
        self._list()
        base_small = len(self.statements)
        self._list(",".join(library.CELL_PICKER_COLUMN_SETS))
        with_sets_small = len(self.statements) - base_small
        self.tearDown()
        self.setUp()
        self._populate(30)
        self._list()
        base_large = len(self.statements)
        self._list(",".join(library.CELL_PICKER_COLUMN_SETS))
        with_sets_large = len(self.statements) - base_large
        self.assertEqual(with_sets_small, with_sets_large)
        # source details 1, membership 2, analysis use 2 (analyses, then the groups they name)
        self.assertEqual(with_sets_large, 5)

    def test_one_set_alone_queries_only_its_own_tables(self):
        self._populate(2)
        rows = self._list("membership")
        self.assertIn("folder_names", rows[0])
        self.assertNotIn("instrument", rows[0])
        self.assertNotIn("analysis_count", rows[0])
        self.assertNotIn("device_info", "\n".join(self.statements))

    def test_an_unknown_set_is_refused(self):
        with self.assertRaises(HTTPException) as raised:
            library._parse_picker_column_sets("source_details,everything")
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(library._parse_picker_column_sets(" , "), set())

    def test_the_source_details_query_never_reads_header_meta(self):
        ids = self._populate(2)
        self.statements.clear()
        with self.Session() as db:
            library._cell_picker_source_details(db, ids)
        statement = next(item for item in self.statements if "device_info" in item)
        self.assertNotIn("header_meta", statement)


if __name__ == "__main__":
    unittest.main()
