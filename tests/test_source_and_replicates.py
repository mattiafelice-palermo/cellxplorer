from backend.app.services.filesystem_cleanup import TemporaryDirectory
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import ActivityEvent, Cell, CellMetadata, Folder, FolderCell, FolderReplicateGroup, ReplicateGroup, ReplicateGroupCell, SourceFile, Test, TestFile
from app.services import background_jobs, cache, parsing, scanner, analysis_usage
from app.services.analysis_engine import CellSourceChainInvariantError
from app.routers import files, library, replicates
from tests.db_template import copy_schema  # noqa: E402


class SourceAndReplicateTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def test_split_cp_pair_count_does_not_reuse_a_half(self):
        summary = lambda direction: {"source_cycle": 1, "direction": direction}

        self.assertEqual(
            library._count_non_overlapping_cp_pairs(
                [summary("charge"), summary("discharge"), summary("charge")]
            ),
            1,
        )
        self.assertEqual(
            library._count_non_overlapping_cp_pairs(
                [
                    summary("charge"),
                    summary("discharge"),
                    summary("charge"),
                    summary("discharge"),
                ]
            ),
            2,
        )

    def test_cp_summary_cache_retries_transient_misses(self):
        key = ("transient-cp-summary-test", "parser-1")
        library._memoized_cp_half_cycle_summary.cache_clear()
        with patch.object(
            library.cache,
            "load_biologic_cp_half_cycle_summary",
            side_effect=[None, {"source_cycle": 1, "direction": "charge"}],
        ):
            self.assertIsNone(library._cached_cp_half_cycle_summary(*key))
            self.assertEqual(
                library._cached_cp_half_cycle_summary(*key),
                {"source_cycle": 1, "direction": "charge"},
            )
        library._memoized_cp_half_cycle_summary.cache_clear()

    def test_update_source_file_from_path_replaces_hash_metadata_and_cache_counts(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.ndax"
            path.write_bytes(b"new content")
            sf = SourceFile(
                hash="oldhash",
                path=str(path),
                filename="cell.ndax",
                size=3,
                ext="ndax",
                location_status="changed",
                parse_status="parsed",
            )
            db.add(sf)
            db.commit()

            original_hash = parsing.compute_hash
            original_meta = parsing.read_header_metadata
            original_build = cache.build
            parsing.compute_hash = lambda _: "newhash"
            parsing.read_header_metadata = lambda _: {
                "nda_version": "17",
                "device_info": "24 #62",
                "channel": "2-1",
                "barcode": "B-1",
                "remarks": "updated",
                "start_time": "2026-01-01 10:00:00",
                "active_mass_mg": 4.2,
                "raw": {"hello": "world"},
            }
            cache.build = lambda file_hash, file_path, **_kwargs: {
                "parser_version": "parser-x",
                "rows": 123,
                "cycles": 45,
            }
            try:
                with patch.object(cache, "remove_hash_cache") as remove_old:
                    updated = scanner.update_source_from_path(db, sf)
            finally:
                parsing.compute_hash = original_hash
                parsing.read_header_metadata = original_meta
                cache.build = original_build

            self.assertEqual(updated.hash, "newhash")
            self.assertEqual(updated.location_status, "online")
            self.assertEqual(updated.parse_status, "parsed")
            self.assertEqual(updated.parser_version, "parser-x")
            self.assertEqual(updated.row_count, 123)
            self.assertEqual(updated.cycle_count, 45)
            self.assertEqual(updated.remarks, "updated")
            remove_old.assert_called_once_with("oldhash")

    def test_scanner_ingests_structured_xlsx_through_shared_source_policy(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.xlsx"
            path.write_bytes(b"structured Neware workbook")
            metadata = {
                "raw": {"Excel.SourceFormat.Value": "neware_excel"},
                "source_format": "Neware Excel",
            }
            with patch.object(parsing, "compute_hash", return_value="x" * 64), \
                patch.object(parsing, "read_header_metadata", return_value=metadata):
                source = scanner.ingest_path(db, path, parse_now=False)

        self.assertEqual(source.ext, "xlsx")
        self.assertEqual(source.filename, "cell.xlsx")
        self.assertEqual(source.header_meta, metadata["raw"])

    def test_scanner_rejects_exact_hash_cross_family_relink_without_mutating_source(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            original_path = Path(tmp) / "source.ndax"
            renamed_path = Path(tmp) / "source.xlsx"
            original_path.write_bytes(b"binary-shaped Neware source")
            renamed_path.write_bytes(original_path.read_bytes())
            stat = original_path.stat()
            source = SourceFile(
                hash="h" * 64,
                path=str(original_path),
                filename=original_path.name,
                size=stat.st_size,
                ext="ndax",
                observed_size=stat.st_size,
                observed_mtime_ns=stat.st_mtime_ns,
                location_status="online",
                parse_status="parsed",
            )
            db.add(source)
            db.commit()

            with patch.object(parsing, "compute_hash", return_value="h" * 64), \
                patch.object(parsing, "read_header_metadata") as read_metadata:
                with self.assertRaisesRegex(ValueError, "parser families"):
                    scanner.ingest_path(db, renamed_path, parse_now=False)

            db.expire_all()
            refreshed = db.query(SourceFile).one()
            self.assertEqual(refreshed.path, str(original_path))
            self.assertEqual(refreshed.ext, "ndax")
            self.assertEqual(refreshed.location_status, "online")
            self.assertEqual(db.query(SourceFile).count(), 1)
            read_metadata.assert_not_called()

    def test_scanner_relinks_known_structured_xlsx_and_keeps_extension_coherent(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            original_path = Path(tmp) / "source.xlsx"
            renamed_path = Path(tmp) / "renamed.xlsx"
            workbook = Workbook()
            record = workbook.active
            record.title = "record"
            record.append(
                [
                    "DataPoint",
                    "Cycle Index",
                    "Step Index",
                    "Step Type",
                    "Time(min)",
                    "Total Time(min)",
                    "Current(mA)",
                    "Voltage(V)",
                    "Chg. Cap.(mAh)",
                    "DChg. Cap.(mAh)",
                    "Date",
                    "Power(W)",
                ]
            )
            record.append(
                [
                    1,
                    1,
                    1,
                    "Rest",
                    0.0,
                    0.0,
                    0.0,
                    3.5,
                    0.0,
                    0.0,
                    "2026-01-01 12:00:00",
                    0.0,
                ]
            )
            workbook.save(original_path)
            renamed_path.write_bytes(original_path.read_bytes())
            stat = original_path.stat()
            source_hash = parsing.compute_hash(original_path)
            source = SourceFile(
                hash=source_hash,
                path=str(original_path),
                filename=original_path.name,
                size=stat.st_size,
                ext="xlsx",
                observed_size=stat.st_size,
                observed_mtime_ns=stat.st_mtime_ns,
                location_status="offline",
                parse_status="parsed",
            )
            db.add(source)
            db.commit()

            relinked = scanner.ingest_path(db, renamed_path, parse_now=False)

            self.assertIs(relinked, source)
            self.assertEqual(relinked.path, str(renamed_path))
            self.assertEqual(relinked.filename, renamed_path.name)
            self.assertEqual(relinked.ext, "xlsx")
            self.assertEqual(relinked.location_status, "online")
            self.assertEqual(db.query(SourceFile).count(), 1)

    def test_scanner_same_binary_family_relink_updates_extension(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            original_path = Path(tmp) / "source.nda"
            renamed_path = Path(tmp) / "renamed.ndax"
            original_path.write_bytes(b"binary-shaped Neware source")
            renamed_path.write_bytes(original_path.read_bytes())
            stat = original_path.stat()
            source = SourceFile(
                hash=parsing.compute_hash(original_path),
                path=str(original_path),
                filename=original_path.name,
                size=stat.st_size,
                ext="nda",
                observed_size=stat.st_size,
                observed_mtime_ns=stat.st_mtime_ns,
                location_status="online",
                parse_status="parsed",
            )
            db.add(source)
            db.commit()

            relinked = scanner.ingest_path(db, renamed_path, parse_now=False)

            self.assertEqual(relinked.path, str(renamed_path))
            self.assertEqual(relinked.ext, "ndax")
            self.assertEqual(relinked.location_status, "online")
            self.assertEqual(db.query(SourceFile).count(), 1)

    def test_scanner_discovers_xlsx_without_opening_workbooks_during_enumeration(self):
        job_id = 902039
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx = root / "cell.xlsx"
            nda = root / "binary.nda"
            xlsx.write_bytes(b"xlsx")
            nda.write_bytes(b"nda")
            (root / "notes.csv").write_text("ignore", encoding="ascii")
            scanner._jobs[job_id] = {
                "id": job_id,
                "status": "running",
                "found": 0,
                "done": 0,
                "new": 0,
                "relinked": 0,
                "changed": 0,
                "errors": [],
            }
            try:
                mock_db = Mock()
                with patch.object(scanner, "SessionLocal", return_value=mock_db), \
                    patch.object(scanner, "ingest_path") as ingest:
                    scanner._run_scan(job_id, str(root), parse_now=False)
            finally:
                scanner._jobs.pop(job_id, None)

        self.assertEqual([call.args[1].name for call in ingest.call_args_list], ["binary.nda", "cell.xlsx"])
        self.assertEqual(scanner.get_job(job_id), None)

    def test_invalid_xlsx_scan_does_not_create_or_dirty_a_source(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "invalid.xlsx"
            path.write_bytes(b"not a Neware workbook")
            invalid_meta = {
                "raw": {},
                "error": "Not a recognized Neware Excel export: required record sheet is missing.",
            }
            with patch.object(parsing, "compute_hash", return_value="y" * 64), \
                patch.object(parsing, "read_header_metadata", return_value=invalid_meta):
                with self.assertRaisesRegex(ValueError, "Not a recognized Neware Excel export"):
                    scanner.ingest_path(db, path, parse_now=False)

        self.assertEqual(db.query(SourceFile).count(), 0)

    def test_invalid_xlsx_replacement_preserves_existing_source_identity(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.xlsx"
            path.write_bytes(b"invalid replacement")
            source = SourceFile(
                hash="a" * 64,
                path=str(path),
                filename=path.name,
                size=1,
                ext="xlsx",
                location_status="changed",
                parse_status="parsed",
            )
            db.add(source)
            db.commit()
            invalid_meta = {
                "raw": {},
                "error": "Not a recognized Neware Excel export: required record sheet is missing.",
            }
            with patch.object(parsing, "compute_hash", return_value="b" * 64), \
                patch.object(parsing, "read_header_metadata", return_value=invalid_meta):
                with self.assertRaisesRegex(ValueError, "Not a recognized Neware Excel export"):
                    scanner.update_source_from_path(db, source)

        self.assertEqual(source.hash, "a" * 64)
        self.assertEqual(source.location_status, "changed")
        self.assertEqual(source.parse_status, "parsed")

    def test_invalid_xlsx_scan_replacement_marks_existing_source_changed_without_adopting(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.xlsx"
            path.write_bytes(b"invalid replacement")
            source = SourceFile(
                hash="a" * 64,
                path=str(path),
                filename=path.name,
                size=1,
                ext="xlsx",
                parser_version="parser-old",
                row_count=8,
                cycle_count=2,
                location_status="online",
                parse_status="parsed",
                capacity_summary_status="ready",
            )
            db.add(source)
            db.commit()

            invalid_meta = {
                "raw": {},
                "error": "Not a recognized Neware Excel export: required record sheet is missing.",
            }
            with patch.object(parsing, "compute_hash", return_value="b" * 64), \
                patch.object(parsing, "read_header_metadata", return_value=invalid_meta), \
                patch.object(cache, "remove_hash_cache") as remove_old:
                with self.assertRaisesRegex(ValueError, "Not a recognized Neware Excel export"):
                    scanner.ingest_path(db, path, parse_now=False)

            db.expire_all()
            refreshed = db.query(SourceFile).one()
            self.assertEqual(refreshed.hash, "a" * 64)
            self.assertEqual(refreshed.parser_version, "parser-old")
            self.assertEqual(refreshed.row_count, 8)
            self.assertEqual(refreshed.cycle_count, 2)
            self.assertEqual(refreshed.location_status, "changed")
            self.assertEqual(refreshed.parse_status, "parsed")
            self.assertEqual(db.query(SourceFile).count(), 1)
            remove_old.assert_not_called()

    def test_failed_source_update_preserves_previous_cache(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cell.ndax"
            path.write_bytes(b"new content")
            source = SourceFile(
                hash="a" * 64,
                path=str(path),
                filename=path.name,
                size=3,
                ext="ndax",
                location_status="changed",
                parse_status="parsed",
            )
            db.add(source)
            db.commit()

            with (
                patch.object(parsing, "compute_hash", return_value="b" * 64),
                patch.object(parsing, "read_header_metadata", return_value={}),
                patch.object(cache, "build", side_effect=ValueError("parse failed")),
                patch.object(cache, "remove_hash_cache") as remove_old,
            ):
                with self.assertRaisesRegex(ValueError, "parse failed"):
                    scanner.update_source_from_path(db, source)

            self.assertEqual(source.hash, "a" * 64)
            self.assertEqual(source.parse_status, "parsed")
            remove_old.assert_not_called()

    def test_replicate_preview_aggregates_aligned_cycle_values_and_stats(self):
        frames = [
            {
                "cell_id": 1,
                "cell_name": "A",
                "rows": pd.DataFrame(
                    {"cycle": [1, 2, 3], "discharge_capacity_mah": [10.0, 9.0, 8.0]}
                ),
            },
            {
                "cell_id": 2,
                "cell_name": "B",
                "rows": pd.DataFrame(
                    {"cycle": [1, 2], "discharge_capacity_mah": [12.0, 10.0]}
                ),
            },
        ]

        preview = replicates.preview_from_cycle_frames(frames, "discharge_capacity_mah")

        self.assertEqual(preview["stats"]["n_cells"], 2)
        self.assertEqual(preview["stats"]["average_cycle_count"], 2.5)
        self.assertEqual(preview["aggregate"]["cycle"], [1, 2, 3])
        self.assertEqual(preview["aggregate"]["mean"], [11.0, 9.5, 8.0])
        self.assertEqual(preview["aggregate"]["median"], [11.0, 9.5, 8.0])
        self.assertEqual(preview["aggregate"]["q1"], [10.5, 9.25, 8.0])
        self.assertEqual(preview["aggregate"]["q3"], [11.5, 9.75, 8.0])
        self.assertEqual(preview["aggregate"]["count"], [2, 2, 1])
        self.assertEqual(preview["aggregate"]["min"], [10.0, 9.0, 8.0])
        self.assertEqual(preview["aggregate"]["max"], [12.0, 10.0, 8.0])
        self.assertEqual(preview["series"][0]["cell_name"], "A")

    def test_replicate_search_matches_description_and_member_cell_names(self):
        db = self.make_session()
        cell_a = Cell(name="NMC pouch A")
        cell_b = Cell(name="NMC pouch B")
        cell_a.tests = [Test(name="A")]
        cell_b.tests = [Test(name="B")]
        group = ReplicateGroup(name="Formulation Alpha", description="High salt control")
        db.add_all([cell_a, cell_b, group])
        db.flush()
        db.add_all(
            [
                ReplicateGroupCell(group_id=group.id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group.id, cell_id=cell_b.id, position=1),
            ]
        )
        db.flush()

        by_description = replicates.list_replicate_groups(search="salt", db=db)
        by_member = replicates.list_replicate_groups(search="pouch b", db=db)

        self.assertEqual([row["id"] for row in by_description], [group.id])
        self.assertEqual([row["id"] for row in by_member], [group.id])

    def test_replicate_edit_allows_one_cell_but_rejects_empty_group(self):
        db = self.make_session()
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        cell_a.tests = [Test(name="A")]
        cell_b.tests = [Test(name="B")]
        group = ReplicateGroup(name="Replicate")
        db.add_all([cell_a, cell_b, group])
        db.flush()
        db.add_all(
            [
                ReplicateGroupCell(group_id=group.id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group.id, cell_id=cell_b.id, position=1),
            ]
        )
        db.commit()

        updated = replicates.update_replicate_group(
            group.id,
            replicates.ReplicateGroupUpdate(
                name="Edited replicate",
                description="One member remains",
                cell_ids=[cell_b.id],
            ),
            db=db,
        )

        self.assertEqual(updated["name"], "Edited replicate")
        self.assertEqual(updated["cell_ids"], [cell_b.id])
        with self.assertRaises(HTTPException) as empty:
            replicates.update_replicate_group(
                group.id,
                replicates.ReplicateGroupUpdate(cell_ids=[]),
                db=db,
            )
        self.assertEqual(empty.exception.status_code, 400)

    def test_create_replicate_group_files_group_and_removes_cell_refs_atomically(self):
        db = self.make_session()
        folder = Folder(name="Batch A")
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        cell_a.tests = [Test(name="A")]
        cell_b.tests = [Test(name="B")]
        db.add_all([folder, cell_a, cell_b])
        db.flush()
        db.add_all(
            [
                FolderCell(folder_id=folder.id, cell_id=cell_a.id, position=0),
                FolderCell(folder_id=folder.id, cell_id=cell_b.id, position=1),
            ]
        )
        db.commit()

        result = replicates.create_replicate_group(
            replicates.ReplicateGroupCreate(
                name="A replicates",
                cell_ids=[cell_a.id, cell_b.id],
                folder_ids=[folder.id],
                remove_folder_cells=[
                    replicates.FolderCellRef(folder_id=folder.id, cell_id=cell_a.id),
                    replicates.FolderCellRef(folder_id=folder.id, cell_id=cell_b.id),
                ],
            ),
            db=db,
        )

        self.assertEqual(result["cell_ids"], [cell_a.id, cell_b.id])
        self.assertEqual(result["folder_ids"], [folder.id])
        self.assertEqual(db.query(FolderCell).count(), 0)
        self.assertEqual(
            db.query(FolderReplicateGroup)
            .filter(
                FolderReplicateGroup.folder_id == folder.id,
                FolderReplicateGroup.group_id == result["id"],
            )
            .count(),
            1,
        )

    def test_create_replicate_group_validation_leaves_no_partial_group(self):
        db = self.make_session()
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        db.add_all([cell_a, cell_b])
        db.commit()

        with self.assertRaises(HTTPException) as missing_folder:
            replicates.create_replicate_group(
                replicates.ReplicateGroupCreate(
                    name="Should not exist",
                    cell_ids=[cell_a.id, cell_b.id],
                    folder_ids=[999],
                ),
                db=db,
            )

        self.assertEqual(missing_folder.exception.status_code, 404)
        self.assertEqual(db.query(ReplicateGroup).count(), 0)
        self.assertEqual(db.query(ReplicateGroupCell).count(), 0)

    def test_explode_replicate_refiles_cells_and_deletes_group_atomically(self):
        db = self.make_session()
        folder = Folder(name="Batch A")
        other_folder = Folder(name="Batch B")
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        group = ReplicateGroup(name="A replicates")
        db.add_all([folder, other_folder, cell_a, cell_b, group])
        db.flush()
        group_id = group.id
        db.add_all(
            [
                ReplicateGroupCell(group_id=group_id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group_id, cell_id=cell_b.id, position=1),
                FolderReplicateGroup(folder_id=folder.id, group_id=group_id, position=0),
                FolderReplicateGroup(folder_id=other_folder.id, group_id=group_id, position=0),
            ]
        )
        db.commit()

        result = replicates.explode_replicate_groups(
            replicates.ReplicateExplodeRequest(
                groups=[
                    replicates.ReplicateExplodeTarget(
                        group_id=group_id,
                        folder_ids=[folder.id],
                    )
                ]
            ),
            db=db,
        )

        self.assertEqual(result["deleted_empty_groups"], [group_id])
        self.assertIsNone(db.get(ReplicateGroup, group_id))
        self.assertEqual(
            [
                row.cell_id
                for row in db.query(FolderCell)
                .filter(FolderCell.folder_id == folder.id)
                .order_by(FolderCell.position)
                .all()
            ],
            [cell_a.id, cell_b.id],
        )
        self.assertEqual(
            {
                row.cell_id
                for row in db.query(FolderCell)
                .filter(FolderCell.folder_id == other_folder.id)
                .all()
            },
            {cell_a.id, cell_b.id},
        )

    def test_explode_validation_leaves_group_untouched(self):
        db = self.make_session()
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        group = ReplicateGroup(name="A replicates")
        db.add_all([cell_a, cell_b, group])
        db.flush()
        group_id = group.id
        db.add_all(
            [
                ReplicateGroupCell(group_id=group_id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group_id, cell_id=cell_b.id, position=1),
            ]
        )
        db.commit()

        with self.assertRaises(HTTPException) as missing_folder:
            replicates.explode_replicate_groups(
                replicates.ReplicateExplodeRequest(
                    groups=[
                        replicates.ReplicateExplodeTarget(
                            group_id=group_id,
                            folder_ids=[999],
                        )
                    ]
                ),
                db=db,
            )

        self.assertEqual(missing_folder.exception.status_code, 404)
        self.assertIsNotNone(db.get(ReplicateGroup, group_id))
        self.assertEqual(
            db.query(ReplicateGroupCell)
            .filter(ReplicateGroupCell.group_id == group_id)
            .count(),
            2,
        )
        self.assertEqual(db.query(FolderCell).count(), 0)

    def test_delete_cell_removes_folder_refs_but_keeps_nonempty_replicates(self):
        db = self.make_session()
        folder = Folder(name="Batch A")
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        cell_c = Cell(name="C")
        group_two = ReplicateGroup(name="Two-cell replicate")
        group_three = ReplicateGroup(name="Three-cell replicate")
        db.add_all([folder, cell_a, cell_b, cell_c, group_two, group_three])
        db.flush()
        db.add_all(
            [
                FolderCell(folder_id=folder.id, cell_id=cell_a.id, position=0),
                FolderReplicateGroup(folder_id=folder.id, group_id=group_two.id, position=0),
                FolderReplicateGroup(folder_id=folder.id, group_id=group_three.id, position=1),
                ReplicateGroupCell(group_id=group_two.id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group_two.id, cell_id=cell_b.id, position=1),
                ReplicateGroupCell(group_id=group_three.id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group_three.id, cell_id=cell_b.id, position=1),
                ReplicateGroupCell(group_id=group_three.id, cell_id=cell_c.id, position=2),
            ]
        )
        db.flush()

        result = library.delete_cell_from_library(db, cell_a)
        db.flush()

        self.assertIsNone(db.get(Cell, cell_a.id))
        self.assertEqual(db.query(FolderCell).filter(FolderCell.cell_id == cell_a.id).count(), 0)
        single_remaining_group = db.get(ReplicateGroup, group_two.id)
        self.assertIsNotNone(single_remaining_group)
        self.assertEqual(result["deleted_replicate_group_ids"], [])
        self.assertEqual([link.cell_id for link in single_remaining_group.cell_links], [cell_b.id])
        remaining_group = db.get(ReplicateGroup, group_three.id)
        self.assertIsNotNone(remaining_group)
        self.assertEqual(
            [link.cell_id for link in remaining_group.cell_links],
            [cell_b.id, cell_c.id],
        )

    def test_delete_cell_removes_empty_replicate_group(self):
        db = self.make_session()
        cell = Cell(name="A")
        group = ReplicateGroup(name="Empty after delete")
        db.add_all([cell, group])
        db.flush()
        db.add(ReplicateGroupCell(group_id=group.id, cell_id=cell.id, position=0))
        db.flush()

        result = library.delete_cell_from_library(db, cell)
        db.flush()

        self.assertIsNone(db.get(ReplicateGroup, group.id))
        self.assertEqual(result["deleted_replicate_group_ids"], [group.id])

    def test_delete_cell_preserves_offline_source_and_cache_for_reimport(self):
        db = self.make_session()
        cell = Cell(name="A")
        sf = SourceFile(
            hash="hash-a",
            path="C:/data/a.ndax",
            filename="a.ndax",
            size=10,
            ext="ndax",
            location_status="offline",
            parse_status="parsed",
        )
        db.add_all([cell, sf])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=sf.id, position=0))
        db.flush()

        result = library.delete_cell_from_library(db, cell)
        db.flush()
        db.expire(sf, ["test_link"])

        self.assertIsNone(sf.test_link)
        self.assertIsNotNone(db.get(SourceFile, sf.id))
        self.assertEqual(result["deleted_source_file_ids"], [])
        self.assertEqual(result["preserved_source_file_ids"], [sf.id])

    def test_delete_cell_removes_online_source_and_cache_after_commit(self):
        db = self.make_session()
        with TemporaryDirectory() as folder:
            source_path = Path(folder) / "a.ndax"
            source_path.write_bytes(b"original source")
            source_hash = "a" * 64
            cell = Cell(name="A")
            sf = SourceFile(
                hash=source_hash,
                path=str(source_path),
                filename=source_path.name,
                size=source_path.stat().st_size,
                ext="ndax",
                location_status="online",
                parse_status="parsed",
            )
            db.add_all([cell, sf])
            db.flush()
            test = Test(cell_id=cell.id, name="Imported file")
            db.add(test)
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=sf.id, position=0))
            db.flush()

            with patch.object(cache, "remove_hash_cache", return_value=123) as remove_cache:
                result = library.delete_cell_from_library(db, cell)
                db.commit()
                cleanup = library.remove_deleted_source_caches(
                    result.pop("_cache_hashes_to_remove")
                )

            self.assertIsNone(db.get(Cell, cell.id))
            self.assertIsNone(db.get(SourceFile, sf.id))
            self.assertEqual(result["deleted_source_file_ids"], [sf.id])
            self.assertEqual(result["preserved_source_file_ids"], [])
            self.assertEqual(cleanup["cache_bytes_removed"], 123)
            self.assertEqual(cleanup["cache_cleanup_failed"], 0)
            remove_cache.assert_called_once_with(source_hash)
            self.assertTrue(source_path.is_file())
            self.assertEqual(source_path.read_bytes(), b"original source")

    def test_delete_cells_from_library_removes_many_and_empty_groups(self):
        db = self.make_session()
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        cell_c = Cell(name="C")
        group = ReplicateGroup(name="Rep")
        folder = Folder(name="Folder")
        db.add_all([cell_a, cell_b, cell_c, group, folder])
        db.flush()
        db.add_all(
            [
                ReplicateGroupCell(group_id=group.id, cell_id=cell_a.id, position=0),
                ReplicateGroupCell(group_id=group.id, cell_id=cell_b.id, position=1),
                FolderCell(folder_id=folder.id, cell_id=cell_a.id, position=0),
                FolderCell(folder_id=folder.id, cell_id=cell_b.id, position=1),
            ]
        )
        db.flush()

        result = library.delete_cells_from_library(db, [cell_a.id, cell_b.id])
        db.flush()

        self.assertEqual(result["deleted_cell_ids"], [cell_a.id, cell_b.id])
        self.assertEqual(result["deleted_replicate_group_ids"], [group.id])
        self.assertIsNone(db.get(Cell, cell_a.id))
        self.assertIsNone(db.get(Cell, cell_b.id))
        self.assertIsNotNone(db.get(Cell, cell_c.id))
        self.assertEqual(db.query(FolderCell).count(), 0)

    def test_delete_cells_batches_dependent_table_deletes(self):
        """Deleting N cells must not cost work proportional to N x groups.

        The per-cell implementation called delete_empty_replicate_groups inside
        the loop, and that function ran one COUNT per replicate group, so
        deleting 1,000 cells issued ~55,000 statements.
        """
        db = self.make_session()
        n_cells = 60
        n_groups = 10
        for index in range(n_groups):
            db.add(ReplicateGroup(name=f"group-{index}"))
        cells = [Cell(name=f"cell-{index:03d}") for index in range(n_cells)]
        db.add_all(cells)
        db.flush()
        # One group keeps a member so it must survive the batch.
        surviving = db.query(ReplicateGroup).first()
        db.add(ReplicateGroupCell(group_id=surviving.id, cell_id=cells[0].id, position=0))
        db.flush()

        statements = []
        engine = db.get_bind()

        @event.listens_for(engine, "before_cursor_execute")
        def record(conn, cursor, statement, params, context, executemany):
            statements.append(statement)

        try:
            result = library.delete_cells_from_library(db, [cell.id for cell in cells])
            db.flush()
        finally:
            event.remove(engine, "before_cursor_execute", record)

        self.assertEqual(len(result["deleted_cell_ids"]), n_cells)
        # Nine groups were already empty and the tenth lost its only member, so
        # one collection pass at the end removes all of them.
        self.assertEqual(len(result["deleted_replicate_group_ids"]), n_groups)
        self.assertEqual(db.query(Cell).count(), 0)
        self.assertEqual(db.query(ReplicateGroup).count(), 0)
        # Generous ceiling: the point is that cost is not per-cell-times-groups.
        self.assertLess(len(statements), n_cells * 5)

    def test_small_cache_cleanup_stays_on_the_request(self):
        with patch.object(cache, "remove_hash_cache", return_value=50) as remove_cache:
            result = library.start_source_cache_cleanup(["a" * 64, "b" * 64])

        self.assertIsNone(result["cache_cleanup_job"])
        self.assertEqual(result["cache_bytes_removed"], 100)
        self.assertEqual(result["cache_cleanup_failed"], 0)
        self.assertEqual(remove_cache.call_count, 2)

    def test_large_cache_cleanup_is_handed_to_a_background_job(self):
        hashes = [f"{index:064d}" for index in range(library.CACHE_CLEANUP_BACKGROUND_THRESHOLD + 5)]
        started = {}

        class FakeThread:
            def __init__(self, target=None, args=(), daemon=None):
                started["target"] = target
                started["args"] = args

            def start(self):
                started["started"] = True

        with patch.object(cache, "remove_hash_cache") as remove_cache:
            with patch.object(library.threading, "Thread", FakeThread):
                result = library.start_source_cache_cleanup(hashes)

        # The deletion has already committed; nothing is removed on the request.
        remove_cache.assert_not_called()
        self.assertTrue(started["started"])
        self.assertEqual(result["cache_cleanup_job"]["count"], len(hashes))
        self.assertIsNotNone(result["cache_cleanup_job"]["job_id"])

    def test_cache_cleanup_job_reports_totals_and_survives_failures(self):
        hashes = [f"{index:064d}" for index in range(6)]
        failing = hashes[2]

        def remove(source_hash):
            if source_hash == failing:
                raise OSError("locked by another process")
            return 1_000

        job_id = background_jobs.create_job(
            kind="cache_cleanup",
            title="Removing cached cycling data",
            description="test",
            total=len(hashes),
            items=[{"id": h, "label": h[:12]} for h in hashes],
        )
        # The job records its own activity through a worker session; this test
        # is about the cleanup totals, not the application database.
        with patch.object(cache, "remove_hash_cache", side_effect=remove):
            with patch.object(library, "record_activity"):
                library.run_source_cache_cleanup_job(hashes, job_id)

        job = background_jobs.get_job(job_id)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["cache_bytes_removed"], 5_000)
        self.assertEqual(job["cache_cleanup_failed"], 1)

    def test_import_cleanup_removes_archived_cell_blocking_existing_source(self):
        db = self.make_session()
        cell = Cell(name="Archived A", archived=True)
        sf = SourceFile(
            hash="hash-a",
            path="C:/data/a.ndax",
            filename="a.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        db.add_all([cell, sf])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=sf.id, position=0))
        db.flush()

        self.assertIsNone(files.import_match_info(db, "hash-a", "a.ndax", {}))
        files.remove_archived_cell_blocking_source(db, sf)
        db.flush()
        db.expire(sf, ["test_link"])

        self.assertIsNone(db.get(Cell, cell.id))
        self.assertIsNone(sf.test_link)

    def test_replicate_group_dict_averages_cell_capacity_totals(self):
        cell_a = Cell(id=1, name="A")
        cell_b = Cell(id=2, name="B")
        cell_a.tests = [Test(name="A")]
        cell_b.tests = [Test(name="B")]
        cell_a.total_charge_capacity_mah = 10.0
        cell_a.total_discharge_capacity_mah = 8.0
        cell_b.total_charge_capacity_mah = 14.0
        cell_b.total_discharge_capacity_mah = 10.0
        group = ReplicateGroup(id=3, name="Rep")
        group.cell_links = [
            ReplicateGroupCell(group=group, cell=cell_a, position=0),
            ReplicateGroupCell(group=group, cell=cell_b, position=1),
        ]

        payload = replicates.group_dict(group)

        self.assertEqual(payload["average_total_charge_capacity_mah"], 12.0)
        self.assertEqual(payload["average_total_discharge_capacity_mah"], 9.0)

    def test_add_cells_to_existing_replicate_skips_existing_members(self):
        db = self.make_session()
        cell_a = Cell(name="A")
        cell_b = Cell(name="B")
        cell_c = Cell(name="C")
        cell_a.tests = [Test(name="A")]
        cell_b.tests = [Test(name="B")]
        cell_c.tests = [Test(name="C")]
        group = ReplicateGroup(name="Rep")
        db.add_all([cell_a, cell_b, cell_c, group])
        db.flush()
        db.add(ReplicateGroupCell(group_id=group.id, cell_id=cell_a.id, position=0))
        db.flush()

        result = replicates.add_cells_to_replicate_group(
            group.id,
            replicates.ReplicateGroupCellsAdd(cell_ids=[cell_a.id, cell_b.id, cell_c.id]),
            db=db,
        )

        self.assertEqual(result["added_cell_ids"], [cell_b.id, cell_c.id])
        self.assertEqual(result["skipped_cell_ids"], [cell_a.id])
        self.assertEqual(result["cell_ids"], [cell_a.id, cell_b.id, cell_c.id])

    def test_cell_capacity_totals_use_persisted_source_summaries(self):
        cell = Cell(name="A")
        sf = SourceFile(
            hash="hash-a",
            path="C:/data/a.ndax",
            filename="a.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
            parser_version=parsing.PARSER_VERSION,
            total_charge_capacity_mah=7.0,
            total_discharge_capacity_mah=6.0,
            max_discharge_capacity_mah=6.0,
            capacity_summary_status="ready",
        )
        test = Test(cell=cell, name="Imported file")
        test.file_links = [TestFile(file=sf, position=0)]
        original = library.cache.load_cycles
        library.cache.load_cycles = lambda *_: self.fail("library totals read the cycle cache")
        try:
            totals = library.cell_capacity_totals(cell)
        finally:
            library.cache.load_cycles = original

        self.assertEqual(totals["total_charge_capacity_mah"], 7.0)
        self.assertEqual(totals["total_discharge_capacity_mah"], 6.0)
        self.assertEqual(totals["max_discharge_capacity_mah"], 6.0)

    def test_listing_cells_does_not_touch_sources_or_cycle_caches(self):
        db = self.make_session()
        cell = Cell(name="Fast library row", cycling_status="active")
        source = SourceFile(
            hash="hash-fast-row",
            path="C:/data/large.ndax",
            filename="large.ndax",
            size=10_000_000,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
            parser_version=parsing.PARSER_VERSION,
            row_count=100_000,
            cycle_count=250,
            total_charge_capacity_mah=25.0,
            total_discharge_capacity_mah=24.0,
            capacity_summary_status="ready",
        )
        test = Test(cell=cell, name="Imported file")
        test.file_links = [TestFile(file=source, position=0)]
        cell.metadata_entries = [
            CellMetadata(key="raw.large.header", value="x" * 20_000),
            CellMetadata(key="active_material_mg", value="12.5"),
        ]
        db.add(cell)
        db.commit()

        originals = (
            library.cache.load_cycles,
            library.scanner.check_location,
            library.scanner.parse_file,
        )
        library.cache.load_cycles = lambda *_: self.fail("cycle cache was read")
        library.scanner.check_location = lambda *_: self.fail("source file was checked")
        library.scanner.parse_file = lambda *_: self.fail("source file was parsed")
        try:
            payload = library.list_cells(db=db)
        finally:
            (
                library.cache.load_cycles,
                library.scanner.check_location,
                library.scanner.parse_file,
            ) = originals

        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["total_cycles"], 250)
        self.assertEqual(payload[0]["total_charge_capacity_mah"], 25.0)
        self.assertNotIn("metadata", payload[0])
        detail = library.get_cell(cell.id, db=db)
        self.assertEqual(detail["metadata"]["raw.large.header"], "x" * 20_000)

    def test_cell_picker_source_summary_uses_ordered_tail_file_mtime_and_compact_facets(self):
        db = self.make_session()
        cell = Cell(name="Picker source summary")
        first_source = SourceFile(
            hash="picker-first-source",
            path="C:/data/first.ndax",
            filename="first.ndax",
            size=10,
            ext="ndax",
            observed_mtime_ns=1_600_000_000_000_000_000,
            last_source_check_at=datetime(2026, 1, 1),
            header_meta={"technique": "Neware protocol"},
            parse_status="parsed",
            cycle_count=3,
            capacity_summary_status="ready",
        )
        tail_source = SourceFile(
            hash="picker-tail-source",
            path="C:/data/tail.mpr",
            filename="tail.mpr",
            size=10,
            ext="mpr",
            observed_mtime_ns=1_600_000_000_000_000_000,
            last_source_check_at=datetime(2026, 9, 1),
            header_meta={"settings": {"technique": "GCPL"}},
            parse_status="parsed",
            cycle_count=4,
            capacity_summary_status="ready",
        )
        with TemporaryDirectory() as tmp:
            tail_path = Path(tmp) / "tail.mpr"
            tail_path.write_bytes(b"source")
            tail_mtime_ns = 1_700_000_000_000_000_000
            os.utime(tail_path, ns=(tail_mtime_ns, tail_mtime_ns))
            tail_source.path = str(tail_path)
            cell.tests = [Test(name="Imported file", file_links=[
                TestFile(file=tail_source, position=1),
                TestFile(file=first_source, position=0),
            ])]
            db.add(cell)
            db.commit()

            payload = library.list_cells(db=db, include_picker_metadata=True)[0]

            self.assertEqual(payload["last_modified_at"], "2023-11-14T22:13:20+00:00")
            self.assertEqual(
                payload["source_facets"],
                [
                    {"system": "neware", "format": ".ndax", "technique": "Neware protocol"},
                    {"system": "biologic", "format": ".mpr", "technique": "GCPL"},
                ],
            )
            with patch.object(
                library,
                "wait",
                side_effect=lambda futures, timeout: (set(), set(futures)),
            ):
                fallback_payload = library.list_cells(
                    db=db,
                    include_picker_metadata=True,
                )[0]
            self.assertEqual(
                fallback_payload["last_modified_at"],
                "2020-09-13T12:26:40+00:00",
            )

    def test_cell_cycle_count_includes_opposite_cp_halves_on_all_library_surfaces(self):
        db = self.make_session()
        cell = Cell(name="Split CP cycle")
        charge = SourceFile(
            hash="split-cp-charge",
            path="C:/data/charge.mpr",
            filename="charge.mpr",
            size=10,
            ext="mpr",
            parser_version="cp-parser-1",
            parse_status="parsed",
            cycle_count=0,
            capacity_summary_status="ready",
            header_meta={"settings": {"technique": "CP"}},
        )
        discharge = SourceFile(
            hash="split-cp-discharge",
            path="C:/data/discharge.mpr",
            filename="discharge.mpr",
            size=10,
            ext="mpr",
            parser_version="cp-parser-1",
            parse_status="parsed",
            cycle_count=0,
            capacity_summary_status="ready",
            header_meta={"settings": {"technique": "CP"}},
        )
        cell.tests = [Test(name="Imported file", file_links=[
            TestFile(file=charge, position=0),
            TestFile(file=discharge, position=1),
        ])]
        db.add(cell)
        db.commit()
        with TemporaryDirectory() as temporary:
            cache_dir = Path(temporary)
            (cache_dir / "split-cp-charge").touch()
            (cache_dir / "split-cp-discharge").touch()

            def source_cache_path(file_hash, parser_version):
                return cache_dir / file_hash

            def half_summary(file_hash, parser_version):
                return {
                    "source_cycle": 1,
                    "direction": "charge"
                    if file_hash == "split-cp-charge"
                    else "discharge",
                    "charge_capacity_mah": 10.0 if file_hash == "split-cp-charge" else None,
                    "discharge_capacity_mah": 9.5 if file_hash == "split-cp-discharge" else None,
                }

            with (
                patch.object(library.cache, "raw_path", side_effect=source_cache_path),
                patch.object(library, "_cached_cp_half_cycle_summary", side_effect=half_summary),
            ):
                payload = library.list_cells(db=db, include_picker_metadata=True)[0]
                ordinary_payload = library.list_cells(db=db)[0]
                detail = library.get_cell(cell.id, db=db)

        self.assertEqual(payload["total_cycles"], 1)
        self.assertEqual(ordinary_payload["total_cycles"], 1)
        self.assertEqual(detail["total_cycles"], 1)
        self.assertTrue(payload["cycle_count_ready"])
        self.assertEqual(payload["total_charge_capacity_mah"], 10.0)
        self.assertEqual(payload["total_discharge_capacity_mah"], 9.5)
        self.assertEqual(detail["total_charge_capacity_mah"], 10.0)
        self.assertEqual(detail["total_discharge_capacity_mah"], 9.5)

    def test_library_rejects_zero_internal_test_rows_in_list_and_detail(self):
        db = self.make_session()
        cell = Cell(name="Invalid zero-row Cell")
        db.add(cell)
        db.commit()

        with self.assertRaises(CellSourceChainInvariantError) as listing:
            library.list_cells(db=db)
        self.assertEqual(listing.exception.detail["code"], "single_internal_test_required")
        self.assertEqual(listing.exception.detail["cell_id"], cell.id)
        self.assertEqual(listing.exception.detail["cell_name"], cell.name)
        self.assertEqual(listing.exception.detail["test_count"], 0)

        with self.assertRaises(CellSourceChainInvariantError) as detail:
            library.get_cell(cell.id, db=db)
        self.assertEqual(detail.exception.detail["code"], "single_internal_test_required")
        self.assertEqual(detail.exception.detail["cell_id"], cell.id)
        self.assertEqual(detail.exception.detail["cell_name"], cell.name)
        self.assertEqual(detail.exception.detail["test_count"], 0)

    def test_optimized_cell_listing_matches_detail_summary_semantics(self):
        db = self.make_session()
        ready = Cell(name="Ready summary", cycling_status="active")
        ready.metadata_entries = [
            CellMetadata(key="override.active_mass_mg", value="9.5"),
            CellMetadata(key="override.electrode_area_cm2", value="1.54"),
        ]
        ready_test = Test(cell=ready, name="Ready files")
        ready_test.file_links = [
            TestFile(
                position=0,
                file=SourceFile(
                    hash="summary-ready-1",
                    path="C:/data/ready-1.ndax",
                    filename="ready-1.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                    cycle_count=10,
                    active_mass_mg=8.0,
                    nominal_capacity_mah=2.0,
                    total_charge_capacity_mah=3.25,
                    total_discharge_capacity_mah=3.0,
                    max_discharge_capacity_mah=3.0,
                    capacity_summary_status="ready",
                ),
            ),
            TestFile(
                position=1,
                file=SourceFile(
                    hash="summary-ready-2",
                    path="C:/data/ready-2.ndax",
                    filename="ready-2.ndax",
                    size=100,
                    ext="ndax",
                    location_status="changed",
                    parse_status="parsed",
                    cycle_count=12,
                    active_mass_mg=8.5,
                    nominal_capacity_mah=2.1,
                    total_charge_capacity_mah=4.5,
                    total_discharge_capacity_mah=4.25,
                    max_discharge_capacity_mah=4.25,
                    capacity_summary_status="ready",
                ),
            ),
        ]
        pending = Cell(name="Pending summary", cycling_status="complete")
        pending_test = Test(cell=pending, name="Pending file")
        pending_test.file_links = [
            TestFile(
                position=0,
                file=SourceFile(
                    hash="summary-pending",
                    path="C:/data/pending.ndax",
                    filename="pending.ndax",
                    size=100,
                    ext="ndax",
                    location_status="offline",
                    parse_status="parsed",
                    cycle_count=4,
                    total_charge_capacity_mah=1.0,
                    total_discharge_capacity_mah=0.9,
                    capacity_summary_status="pending",
                ),
            )
        ]
        empty = Cell(name="No files", cycling_status="active")
        empty.tests = [Test(name="Empty cell")]
        db.add_all([ready, pending, empty])
        db.commit()

        payload = {row["id"]: row for row in library.list_cells(db=db)}

        self.assertNotIn("n_tests", payload[ready.id])
        self.assertEqual(payload[ready.id]["n_files"], 2)
        self.assertEqual(payload[ready.id]["total_cycles"], 22)
        self.assertTrue(payload[ready.id]["cycle_count_ready"])
        self.assertTrue(payload[ready.id]["summary_ready"])
        self.assertEqual(payload[ready.id]["total_charge_capacity_mah"], 7.75)
        self.assertEqual(payload[ready.id]["total_discharge_capacity_mah"], 7.25)
        self.assertAlmostEqual(
            payload[ready.id]["max_specific_discharge_capacity_mah_g"],
            447.368421,
            places=6,
        )
        self.assertTrue(payload[ready.id]["has_changed"])
        self.assertEqual(
            payload[ready.id]["scientific_metadata"]["active_mass_mg"],
            {
                "source_value": 8.0,
                "override_value": 9.5,
                "legacy_value": None,
                "effective_value": 9.5,
            },
        )
        self.assertTrue(library.get_cell(ready.id, db=db)["summary_ready"])
        self.assertIsNone(payload[pending.id]["total_charge_capacity_mah"])
        self.assertIsNone(payload[pending.id]["max_specific_discharge_capacity_mah_g"])
        self.assertEqual(payload[pending.id]["total_cycles"], 4)
        self.assertTrue(payload[pending.id]["cycle_count_ready"])
        self.assertTrue(payload[pending.id]["has_offline"])
        self.assertTrue(payload[pending.id]["has_summary_pending"])
        self.assertFalse(payload[pending.id]["summary_ready"])
        pending_detail = library.get_cell(pending.id, db=db)
        self.assertFalse(pending_detail["summary_ready"])
        self.assertEqual(pending_detail["total_cycles"], 4)
        self.assertTrue(pending_detail["cycle_count_ready"])
        self.assertNotIn("n_tests", payload[empty.id])
        self.assertEqual(payload[empty.id]["n_files"], 0)
        self.assertFalse(payload[empty.id]["cycle_count_ready"])
        self.assertFalse(payload[empty.id]["summary_ready"])
        self.assertIsNone(payload[empty.id]["total_discharge_capacity_mah"])

    def test_cell_source_check_skips_completed_cells_and_marks_changed_active_sources(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            active_path = Path(tmp) / "active.ndax"
            complete_path = Path(tmp) / "complete.ndax"
            active_path.write_bytes(b"active updated")
            complete_path.write_bytes(b"complete updated")
            active_cell = Cell(name="Active", cycling_status="active")
            complete_cell = Cell(name="Complete", cycling_status="complete")
            active_file = SourceFile(
                hash="old-active",
                path=str(active_path),
                filename="active.ndax",
                size=10,
                ext="ndax",
                location_status="online",
                parse_status="parsed",
            )
            complete_file = SourceFile(
                hash="old-complete",
                path=str(complete_path),
                filename="complete.ndax",
                size=10,
                ext="ndax",
                location_status="online",
                parse_status="parsed",
            )
            db.add_all([active_cell, complete_cell, active_file, complete_file])
            db.flush()
            active_test = Test(cell_id=active_cell.id, name="Imported file")
            complete_test = Test(cell_id=complete_cell.id, name="Imported file")
            db.add_all([active_test, complete_test])
            db.flush()
            db.add_all(
                [
                    TestFile(test_id=active_test.id, file_id=active_file.id, position=0),
                    TestFile(test_id=complete_test.id, file_id=complete_file.id, position=0),
                ]
            )
            db.flush()

            original_hash = library.parsing.compute_hash
            library.parsing.compute_hash = lambda path: f"new-{Path(path).stem}"
            try:
                result = library.check_cell_sources(
                    db,
                    cell_ids=[active_cell.id, complete_cell.id],
                    max_workers=1,
                )
            finally:
                library.parsing.compute_hash = original_hash

            self.assertEqual(result["checked"], 1)
            self.assertEqual(result["skipped_complete"], 1)
            self.assertEqual(result["changed"], 1)
            self.assertEqual(active_file.location_status, "changed")
            self.assertEqual(complete_file.location_status, "online")
            event = db.query(ActivityEvent).filter(ActivityEvent.action == "check_sources").one()
            self.assertEqual(event.category, "source")
            self.assertEqual(event.severity, "warning")
            self.assertEqual(event.details["changed"], 1)
            self.assertEqual(event.details["skipped_complete"], 1)

    def test_source_check_job_exposes_files_and_parallel_worker_count_immediately(self):
        db = self.make_session()
        cell = Cell(name="Active", cycling_status="active")
        source = SourceFile(
            hash="old-hash",
            path="C:/data/active.ndax",
            filename="active.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        db.add_all([cell, source])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        db.flush()

        class DeferredThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                pass

        original_thread = library._JobThread
        live_jobs = []
        try:
            background_jobs.clear_jobs()
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
                library._next_source_check_job_id = 1
            library._JobThread = DeferredThread
            job = library.start_source_check_job(db, cell_ids=[cell.id])
            upgraded = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                update_after_check=True,
            )
            coalesced = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                update_after_check=True,
            )
            live_jobs = background_jobs.list_jobs()
        finally:
            library._JobThread = original_thread
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()

        self.assertEqual(job["status"], "running")
        self.assertEqual(job["total"], 1)
        self.assertEqual(job["workers"], 1)
        self.assertEqual(job["requested_cell_ids"], [cell.id])
        self.assertEqual(job["files"][0]["filename"], "active.ndax")
        self.assertEqual(job["files"][0]["status"], "queued")
        self.assertNotEqual(upgraded["id"], job["id"])
        self.assertEqual(coalesced["id"], upgraded["id"])
        self.assertFalse(job["update_after_check"])
        self.assertTrue(upgraded["update_after_check"])
        jobs_by_id = {item["id"]: item for item in live_jobs}
        self.assertEqual(jobs_by_id[job["background_job_id"]]["kind"], "source_check")
        self.assertEqual(jobs_by_id[upgraded["background_job_id"]]["kind"], "source_check_update")
        self.assertEqual(jobs_by_id[upgraded["background_job_id"]]["title"], "Checking and updating sources")
        self.assertEqual(jobs_by_id[upgraded["background_job_id"]]["items"][0]["label"], "active.ndax")

    def test_incompatible_manual_and_scheduled_scopes_start_separate_immutable_jobs(self):
        db = self.make_session()
        cell, _ = self._add_cell_with_source(db, name="scope-contract")
        db.commit()

        class DeferredThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                pass

        original_thread = library._JobThread
        try:
            background_jobs.clear_jobs()
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
                library._next_source_check_job_id = 1
            library._JobThread = DeferredThread
            manual = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="all_ordered_sources",
                trigger="manual",
            )
            scheduled = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="tracked_tails",
                trigger="scheduled",
            )
            scheduled_again = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="tracked_tails",
                trigger="scheduled",
            )
            metadata_a = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="all_ordered_sources",
                scan_mode="metadata",
                stability_seconds=1,
                retry_count=1,
                retry_delay_seconds=10,
            )
            metadata_b = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="all_ordered_sources",
                scan_mode="metadata",
                stability_seconds=2,
                retry_count=1,
                retry_delay_seconds=10,
            )
            scheduled_first = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="tracked_tails",
                scan_mode="metadata",
                stability_seconds=2,
                retry_count=1,
                retry_delay_seconds=10,
                trigger="scheduled",
            )
            manual_after_scheduled = library.start_source_check_job(
                db,
                cell_ids=[cell.id],
                source_scope="all_ordered_sources",
                scan_mode="metadata",
                stability_seconds=2,
                retry_count=1,
                retry_delay_seconds=10,
                trigger="manual",
            )
        finally:
            library._JobThread = original_thread
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()

        self.assertNotEqual(manual["id"], scheduled["id"])
        self.assertEqual(scheduled_again["id"], scheduled["id"])
        self.assertEqual(manual["source_scope"], "all_ordered_sources")
        self.assertEqual(scheduled["source_scope"], "tracked_tails")
        self.assertFalse(manual["update_after_check"])
        self.assertNotEqual(metadata_a["id"], metadata_b["id"])
        self.assertNotEqual(scheduled_first["id"], manual_after_scheduled["id"])

    def _start_deferred_source_job(self, db, starter):
        class DeferredThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                pass

        original_thread = library._JobThread
        try:
            background_jobs.clear_jobs()
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
                library._next_source_check_job_id = 1
            library._JobThread = DeferredThread
            return starter()
        finally:
            library._JobThread = original_thread
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()

    def _add_cell_with_source(self, db, *, name: str, cycling_status: str = "active"):
        cell = Cell(name=name, cycling_status=cycling_status)
        source = SourceFile(
            hash=f"hash-{name}",
            path=f"C:/data/{name}.ndax",
            filename=f"{name}.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        db.add_all([cell, source])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        db.flush()
        return cell, source

    def test_check_update_job_without_body_targets_all_active_cells(self):
        db = self.make_session()
        self._add_cell_with_source(db, name="active")
        self._add_cell_with_source(db, name="complete", cycling_status="complete")
        db.commit()

        job = self._start_deferred_source_job(
            db,
            lambda: library.create_source_check_update_job(db=db),
        )

        self.assertTrue(job["update_after_check"])
        self.assertEqual(job["total"], 1)
        self.assertEqual(job["requested_cell_ids"], [])

    def test_check_update_job_with_cell_ids_forwards_selected_scope(self):
        db = self.make_session()
        active_cell, _ = self._add_cell_with_source(db, name="active")
        self._add_cell_with_source(db, name="other")
        db.commit()

        job = self._start_deferred_source_job(
            db,
            lambda: library.create_source_check_update_job(
                req=library.CellSourceCheckRequest(cell_ids=[active_cell.id]),
                db=db,
            ),
        )

        self.assertTrue(job["update_after_check"])
        self.assertEqual(job["requested_cell_ids"], [active_cell.id])
        self.assertEqual(job["total"], 1)

    def test_check_update_job_skips_completed_cells_by_default(self):
        db = self.make_session()
        active_cell, _ = self._add_cell_with_source(db, name="active")
        complete_cell, _ = self._add_cell_with_source(db, name="complete", cycling_status="complete")
        db.commit()

        job = self._start_deferred_source_job(
            db,
            lambda: library.create_source_check_update_job(
                req=library.CellSourceCheckRequest(cell_ids=[active_cell.id, complete_cell.id]),
                db=db,
            ),
        )

        self.assertTrue(job["update_after_check"])
        self.assertEqual(job["skipped_complete"], 1)
        self.assertEqual(job["total"], 1)

    def test_check_only_job_endpoint_leaves_update_after_check_false(self):
        db = self.make_session()
        cell, _ = self._add_cell_with_source(db, name="active")
        db.commit()

        job = self._start_deferred_source_job(
            db,
            lambda: library.create_source_check_job(
                req=library.CellSourceCheckRequest(cell_ids=[cell.id]),
                db=db,
            ),
        )

        self.assertFalse(job["update_after_check"])

    def test_combined_source_job_adopts_changed_file_and_marks_it_ready(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "active.ndax"
            path.write_bytes(b"new bytes")
            cell = Cell(name="Active", cycling_status="active")
            source = SourceFile(
                hash="old-hash",
                path=str(path),
                filename=path.name,
                size=3,
                ext="ndax",
                location_status="online",
                parse_status="parsed",
            )
            db.add_all([cell, source])
            db.flush()
            test = Test(cell_id=cell.id, name="Imported file")
            db.add(test)
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            db.commit()

            class ImmediateThread:
                def __init__(self, *, target, args=(), kwargs=None, **_):
                    self.target = target
                    self.args = args
                    self.kwargs = kwargs or {}

                def start(self):
                    self.target(*self.args, **self.kwargs)

            factory = sessionmaker(
                bind=db.get_bind(),
                autoflush=False,
                expire_on_commit=False,
            )
            original_thread = library._JobThread
            original_session_local = library.SessionLocal
            original_hash = library.parsing.compute_hash
            original_update = library.scanner.update_source_from_path

            def adopt_source(update_db, update_source, **_):
                update_source.hash = "new-hash"
                update_source.location_status = "online"
                update_source.parse_status = "parsed"
                update_db.commit()
                return update_source

            try:
                background_jobs.clear_jobs()
                with library._source_check_job_lock:
                    library._source_check_jobs.clear()
                    library._latest_source_check_job_id = None
                    library._next_source_check_job_id = 1
                library._JobThread = ImmediateThread
                library.SessionLocal = factory
                library.parsing.compute_hash = lambda _: "new-hash"
                library.scanner.update_source_from_path = adopt_source
                job = library.start_source_check_job(db, update_after_check=True)
            finally:
                library._JobThread = original_thread
                library.SessionLocal = original_session_local
                library.parsing.compute_hash = original_hash
                library.scanner.update_source_from_path = original_update

            try:
                self.assertEqual(job["status"], "completed")
                self.assertEqual(job["phase"], "completed")
                self.assertEqual(job["changed"], 1)
                self.assertEqual(job["updated"], 1)
                self.assertEqual(job["ready_cell_ids"], [cell.id])
                self.assertEqual(job["files"][0]["status"], "ready")
                db.expire_all()
                self.assertEqual(db.get(SourceFile, source.id).location_status, "online")
                event = (
                    db.query(ActivityEvent)
                    .filter(ActivityEvent.action == "check_update_sources")
                    .one()
                )
                self.assertEqual(event.details["updated"], 1)
            finally:
                with library._source_check_job_lock:
                    library._source_check_jobs.clear()
                    library._latest_source_check_job_id = None
                background_jobs.clear_jobs()

    def _add_complete_case(self, db, tmp: Path, name: str, *, status: str, exists: bool, content: bytes = b"same"):
        path = tmp / f"{name}.ndax"
        if exists:
            path.write_bytes(content)
        cell = Cell(name=name, cycling_status="complete")
        source = SourceFile(
            hash=f"hash-{name}",
            path=str(path),
            filename=path.name,
            size=4,
            ext="ndax",
            location_status=status,
            parse_status="parsed",
        )
        db.add_all([cell, source])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        db.flush()
        return cell, source

    def test_source_check_rechecks_only_offline_sources_of_complete_cells(self):
        # Spec 131 B: a check clears a stale offline mark on a complete Cell
        # without rechecking every complete Cell.
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            _found_cell, found = self._add_complete_case(db, tmp, "found", status="offline", exists=True)
            _missing_cell, missing = self._add_complete_case(db, tmp, "missing", status="offline", exists=False)
            _other_cell, other = self._add_complete_case(db, tmp, "other", status="online", exists=True)
            db.commit()
            hashed: list[str] = []
            original_hash = library.parsing.compute_hash

            def fake_hash(path):
                hashed.append(Path(path).stem)
                return f"hash-{Path(path).stem}"

            library.parsing.compute_hash = fake_hash
            try:
                result = library.check_cell_sources(db, max_workers=1)
            finally:
                library.parsing.compute_hash = original_hash

            self.assertEqual(result["checked"], 2)
            self.assertEqual(found.location_status, "online")
            self.assertEqual(missing.location_status, "offline")
            self.assertEqual(other.location_status, "online")
            self.assertEqual(hashed, ["found"])

            files, _skipped = library._cell_source_files(db, source_scope="tracked_tails")
            self.assertEqual({f.id for f in files}, {missing.id})
            files, _skipped = library._cell_source_files(db, changed_only=True)
            self.assertEqual(files, [])

    def test_update_job_never_adopts_a_rechecked_complete_cell_source(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            _cell, source = self._add_complete_case(
                db, Path(tmp_name), "edited", status="offline", exists=True, content=b"edited"
            )
            db.commit()

            class ImmediateThread:
                def __init__(self, *, target, args=(), kwargs=None, **_):
                    self.target, self.args, self.kwargs = target, args, kwargs or {}

                def start(self):
                    self.target(*self.args, **self.kwargs)

            factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
            original_thread = library._JobThread
            original_session_local = library.SessionLocal
            original_hash = library.parsing.compute_hash
            original_update = library.scanner.update_source_from_path

            def refuse_update(*_args, **_kwargs):
                raise AssertionError("a complete Cell's source must not be adopted")

            try:
                background_jobs.clear_jobs()
                with library._source_check_job_lock:
                    library._source_check_jobs.clear()
                    library._latest_source_check_job_id = None
                    library._next_source_check_job_id = 1
                library._JobThread = ImmediateThread
                library.SessionLocal = factory
                library.parsing.compute_hash = lambda _: "new-hash"
                library.scanner.update_source_from_path = refuse_update
                job = library.start_source_check_job(db, update_after_check=True)
            finally:
                library._JobThread = original_thread
                library.SessionLocal = original_session_local
                library.parsing.compute_hash = original_hash
                library.scanner.update_source_from_path = original_update
                with library._source_check_job_lock:
                    library._source_check_jobs.clear()
                    library._latest_source_check_job_id = None
                background_jobs.clear_jobs()

            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["total"], 1)
            self.assertEqual(job["changed"], 1)
            self.assertEqual(job["updated"], 0)
            db.expire_all()
            self.assertEqual(db.get(SourceFile, source.id).location_status, "changed")

    def _run_source_check_now(self, db, **kwargs):
        class ImmediateThread:
            def __init__(self, *, target, args=(), kwargs=None, **_):
                self.target, self.args, self.kwargs = target, args, kwargs or {}

            def start(self):
                self.target(*self.args, **self.kwargs)

        factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
        original_thread = library._JobThread
        original_session_local = library.SessionLocal
        original_sleep = library._sleep
        try:
            background_jobs.clear_jobs()
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
                library._next_source_check_job_id = 1
            library._JobThread = ImmediateThread
            library.SessionLocal = factory
            library._sleep = lambda _seconds: None
            return library.start_source_check_job(db, **kwargs)
        finally:
            library._JobThread = original_thread
            library.SessionLocal = original_session_local
            library._sleep = original_sleep
            with library._source_check_job_lock:
                library._source_check_jobs.clear()
                library._latest_source_check_job_id = None
            background_jobs.clear_jobs()

    def test_offline_online_only_source_is_never_hashed_by_source_checks(self):
        """Spec 131 review M1: a complete Cell's offline source that is now an
        online-only placeholder is decided from its stat alone, never hashed."""
        for scan_mode in ("metadata", "checksum"):
            with self.subTest(scan_mode=scan_mode):
                db = self.make_session()
                with TemporaryDirectory() as tmp_name:
                    tmp = Path(tmp_name)
                    _cell, same = self._add_complete_case(db, tmp, "same", status="offline", exists=True)
                    _cell2, moved = self._add_complete_case(db, tmp, "moved", status="offline", exists=True)
                    stat = Path(same.path).stat()
                    same.observed_size, same.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
                    moved.observed_size, moved.observed_mtime_ns = 999, 123
                    db.commit()

                    def refuse_hash(path):
                        raise AssertionError(f"online-only file read: {path}")

                    with (
                        patch.object(library, "stat_cloud_only", return_value=True),
                        patch.object(library.parsing, "compute_hash", side_effect=refuse_hash),
                    ):
                        if scan_mode == "metadata":
                            job = self._run_source_check_now(db, scan_mode="metadata", stability_seconds=0)
                            self.assertEqual(job["status"], "completed")
                            self.assertEqual(job["hashed"], 0)
                            self.assertEqual(job["online_only"], 1)
                        else:
                            library.check_cell_sources(db, max_workers=1)
                            db.commit()
                    db.expire_all()
                    # Same size and time as registered: the registered file, online again.
                    self.assertEqual(db.get(SourceFile, same.id).location_status, "online")
                    # Moved: not read, status and recorded stat left as they were.
                    unchanged = db.get(SourceFile, moved.id)
                    self.assertEqual(unchanged.location_status, "offline")
                    self.assertEqual((unchanged.observed_size, unchanged.observed_mtime_ns), (999, 123))

    def test_online_only_placeholder_needs_the_registered_stat_to_go_online(self):
        """Review round 2 (M1): a placeholder goes online from its stat only
        when the stored stat is the registered content's; a changed file's
        stat, forgotten when it went offline, never counts."""
        from app.services import source_location

        job = {"id": 1, "hash": "h", "location_status": "offline", "registered_size": 4,
               "observed_size": 4, "observed_mtime_ns": 7}
        self.assertEqual(library._online_only_unread_result(job, 4, 7)["location_status"], "online")
        for override in ({"observed_size": None, "observed_mtime_ns": None},
                         {"registered_size": 5},
                         {"observed_mtime_ns": 8}):
            with self.subTest(override=override):
                result = library._online_only_unread_result({**job, **override}, 4, 7)
                self.assertEqual(result["location_status"], library.ONLINE_ONLY_CHECK_STATUS)
        changed = library._online_only_unread_result({**job, "location_status": "changed"}, 4, 7)
        self.assertEqual((changed["location_status"], changed["hash"]), ("changed", None))

        source = SourceFile(hash="h", path="x", filename="x", size=4, ext="ndax",
                            location_status="changed", observed_size=4, observed_mtime_ns=7)
        source_location.set_location_status(source, "offline")
        self.assertEqual((source.observed_size, source.observed_mtime_ns), (None, None))
        source.location_status, source.observed_size, source.observed_mtime_ns = "online", 4, 7
        source_location.set_location_status(source, "offline")
        self.assertEqual((source.observed_size, source.observed_mtime_ns), (4, 7))

    def test_update_after_check_never_adopts_a_tail_that_became_online_only(self):
        """Spec 131 review round 3 (L4): adopting would hash and parse the
        placeholder, so it is skipped (left "changed") unless Download without
        asking is on."""
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "active.ndax"
            path.write_bytes(b"new bytes")
            cell = Cell(name="Active", cycling_status="active")
            source = SourceFile(hash="old-hash", path=str(path), filename=path.name, size=3, ext="ndax",
                                location_status="changed", parse_status="parsed")
            db.add_all([cell, source])
            db.flush()
            test = Test(cell_id=cell.id, name="Imported file")
            db.add(test)
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            db.commit()
            stat = path.stat()
            job = {"cell_id": cell.id, "hash": "old-hash", "path": str(path)}
            signature = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            with patch.object(library, "stat_cloud_only", return_value=False):
                self.assertIsNone(library._source_adoption_skip_reason(db, job, source, signature))
            with patch.object(library, "stat_cloud_only", return_value=True):
                reason = library._source_adoption_skip_reason(db, job, source, signature)
                self.assertEqual(reason[0], "online_only")
                self.assertIn("stored online only", reason[1])
                library.cloud_files.set_auto_download(db, True)
                db.commit()
                self.assertIsNone(library._source_adoption_skip_reason(db, job, source, signature))

    def test_download_without_asking_lets_source_checks_read_online_only_files(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            _cell, moved = self._add_complete_case(db, Path(tmp_name), "moved", status="offline", exists=True)
            moved.observed_size, moved.observed_mtime_ns = 999, 123
            library.cloud_files.set_auto_download(db, True)
            db.commit()
            with (
                patch.object(library, "stat_cloud_only", return_value=True),
                patch.object(library.parsing, "compute_hash", return_value="hash-moved") as hashed,
            ):
                job = self._run_source_check_now(db, scan_mode="metadata", stability_seconds=0)
            hashed.assert_called_once()
            self.assertEqual(job["online"], 1)

    def test_complete_cell_recheck_includes_changing_and_counts_skipped_truthfully(self):
        """Spec 131 review L4."""
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            offline_cell, offline = self._add_complete_case(db, tmp, "offline", status="offline", exists=True)
            changing_cell, changing = self._add_complete_case(db, tmp, "changing", status="changing", exists=True)
            quiet_cell, _quiet = self._add_complete_case(db, tmp, "quiet", status="online", exists=True)
            db.commit()
            files, skipped = library._cell_source_files(
                db, cell_ids=[offline_cell.id, changing_cell.id, quiet_cell.id]
            )
            self.assertEqual({f.id for f in files}, {offline.id, changing.id})
            # Only the complete Cell with nothing to recheck was skipped.
            self.assertEqual(skipped, 1)
            files, skipped = library._cell_source_files(db, cell_ids=[quiet_cell.id])
            self.assertEqual((files, skipped), ([], 1))

    def test_scheduled_checks_recheck_complete_cells_sources_daily_and_in_bounded_rounds(self):
        """Spec 131 review round 5 (L3)."""
        from datetime import timedelta, timezone

        db = self.make_session()
        now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            sources = []
            for index in range(library.SCHEDULED_COMPLETE_RECHECK_LIMIT + 10):
                _cell, source = self._add_complete_case(
                    db, tmp, f"gone-{index:03d}", status="offline" if index % 2 else "changing", exists=False,
                )
                sources.append(source)
            # Checked within the day: not due. Never checked or checked long ago: due, oldest first.
            recent = sources[0]
            recent.last_source_check_at = (now - timedelta(hours=2)).replace(tzinfo=None)
            old = sources[1]
            old.last_source_check_at = (now - timedelta(days=3)).replace(tzinfo=None)
            for source in sources[2:]:
                source.last_source_check_at = (now - timedelta(days=1, minutes=source.id)).replace(tzinfo=None)
            sources[-1].last_source_check_at = None
            db.commit()

            files, _skipped = library._cell_source_files(
                db, source_scope="tracked_tails", scheduled=True, now=now,
            )
            ids = {f.id for f in files}
            self.assertEqual(len(files), library.SCHEDULED_COMPLETE_RECHECK_LIMIT)
            self.assertNotIn(recent.id, ids)
            self.assertIn(sources[-1].id, ids, "never checked comes first")
            self.assertIn(old.id, ids)
            # Manual checks still recheck every one of them.
            files, _skipped = library._cell_source_files(db, source_scope="tracked_tails")
            self.assertEqual({f.id for f in files}, {source.id for source in sources})

            # The scheduled job passes the limit through.
            seen = {}
            original = library._cell_source_files

            def recording(*args, **kwargs):
                seen.update(kwargs)
                return [], 0

            with patch.object(library, "_cell_source_files", side_effect=recording):
                try:
                    library.start_source_check_job(db, scan_mode="metadata", source_scope="tracked_tails",
                                                   trigger="scheduled")
                finally:
                    with library._source_check_job_lock:
                        library._source_check_jobs.clear()
                        library._latest_source_check_job_id = None
                    background_jobs.clear_jobs()
            self.assertTrue(seen.get("scheduled"))
            self.assertIs(library._cell_source_files, original)

    def test_an_online_only_or_failed_recheck_is_stamped_and_keeps_its_status(self):
        """Owner item 4: such sources rotate behind the others instead of taking every slot."""
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            for status in (library.ONLINE_ONLY_CHECK_STATUS, "error"):
                with self.subTest(status=status):
                    _cell, source = self._add_complete_case(db, tmp, f"gone-{status}", status="offline", exists=False)
                    db.commit()
                    with library._source_check_job_lock:
                        library._source_check_jobs[999] = {"completed": 0, "errors": 0, "hashed": 0, "files": []}
                    try:
                        library._record_source_check_result(999, db, {"id": source.id}, {"location_status": status})
                    finally:
                        with library._source_check_job_lock:
                            library._source_check_jobs.pop(999, None)
                    db.refresh(source)
                    self.assertIsNotNone(source.last_source_check_at)
                    self.assertEqual(source.location_status, "offline")

    def _add_ongoing_chain(self, db, tmp: Path, name: str, statuses: list[str]):
        cell = Cell(name=name, cycling_status="active")
        db.add(cell)
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        sources = []
        for position, status in enumerate(statuses):
            path = tmp / f"{name}-{position}.ndax"
            path.write_bytes(b"same")
            source = SourceFile(hash=f"hash-{name}-{position}", path=str(path), filename=path.name, size=4,
                                ext="ndax", location_status=status, parse_status="parsed")
            db.add(source)
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=position))
            sources.append(source)
        db.flush()
        return cell, sources

    def test_scheduled_checks_recheck_an_ongoing_cells_offline_earlier_sources(self):
        """Spec 131 review round 9 (L3): like a complete Cell's, with the same limits."""
        from datetime import timedelta, timezone

        db = self.make_session()
        now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            _cell, (offline, changing, quiet, tail) = self._add_ongoing_chain(
                db, tmp, "running", ["offline", "changing", "online", "online"],
            )
            _done, complete_offline = self._add_complete_case(db, tmp, "done", status="offline", exists=True)
            db.commit()
            files, _skipped = library._cell_source_files(db, source_scope="tracked_tails", scheduled=True, now=now)
            self.assertEqual({f.id for f in files}, {offline.id, changing.id, tail.id, complete_offline.id})
            self.assertNotIn(quiet.id, {f.id for f in files})
            # Once a day: checked an hour ago, not due.
            offline.last_source_check_at = (now - timedelta(hours=1)).replace(tzinfo=None)
            db.commit()
            files, _skipped = library._cell_source_files(db, source_scope="tracked_tails", scheduled=True, now=now)
            self.assertNotIn(offline.id, {f.id for f in files})
            # The limit is shared with complete Cells' rechecks.
            with patch.object(library, "SCHEDULED_COMPLETE_RECHECK_LIMIT", 1):
                files, _skipped = library._cell_source_files(
                    db, source_scope="tracked_tails", scheduled=True, now=now,
                )
            self.assertEqual(len([f for f in files if f.id != tail.id]), 1)
            # An earlier source is rechecked only: never adopted by an automatic update.
            self.assertTrue(library._is_complete_cell_recheck(offline, False, "tracked_tails"))
            self.assertFalse(library._is_complete_cell_recheck(tail, False, "tracked_tails"))
            self.assertFalse(library._is_complete_cell_recheck(offline, False, "all_ordered_sources"))
            # The scheduled job clears the stale mark of a file that is back.
            offline.last_source_check_at = None
            stat = Path(offline.path).stat()
            offline.observed_size, offline.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
            db.commit()
            with patch.object(library.parsing, "compute_hash", side_effect=lambda path: f"hash-{Path(path).stem}"):
                job = self._run_source_check_now(
                    db, scan_mode="metadata", source_scope="tracked_tails", trigger="scheduled",
                    stability_seconds=0, update_after_check=True,
                )
            self.assertEqual(job["status"], "completed")
            db.expire_all()
            self.assertEqual(db.get(SourceFile, offline.id).location_status, "online")

    def test_a_found_offline_source_with_its_registered_stat_is_online_without_hashing(self):
        """Spec 131 review round 9 (L4): the rule of decisions 31 and 36 in the metadata check."""
        db = self.make_session()
        with TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            _cell, same = self._add_complete_case(db, tmp, "same", status="offline", exists=True)
            _cell2, moved = self._add_complete_case(db, tmp, "moved", status="offline", exists=True)
            _cell3, unknown = self._add_complete_case(db, tmp, "unknown", status="offline", exists=True)
            stat = Path(same.path).stat()
            same.observed_size, same.observed_mtime_ns = stat.st_size, stat.st_mtime_ns
            moved.observed_size, moved.observed_mtime_ns = stat.st_size, stat.st_mtime_ns + 1
            db.commit()
            hashed: list[str] = []

            def fake_hash(path):
                hashed.append(Path(path).stem)
                return f"hash-{Path(path).stem}"

            with patch.object(library.parsing, "compute_hash", side_effect=fake_hash):
                job = self._run_source_check_now(db, scan_mode="metadata", stability_seconds=0)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(sorted(hashed), ["moved", "unknown"])
            db.expire_all()
            self.assertEqual(
                [db.get(SourceFile, item.id).location_status for item in (same, moved, unknown)],
                ["online", "online", "online"],
            )

    def test_tracked_tail_adoption_revalidates_current_chain_and_identity(self):
        def run_case(case):
            db = self.make_session()
            factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
            with TemporaryDirectory() as tmp:
                first_path = Path(tmp) / "first.ndax"
                tail_path = Path(tmp) / "tail.ndax"
                first_path.write_bytes(b"first")
                tail_path.write_bytes(b"tail changed")
                first_stat = first_path.stat()
                tail_stat = tail_path.stat()
                cell = Cell(name=f"Adoption {case}", cycling_status="active")
                first = SourceFile(
                    hash="first-hash",
                    path=str(first_path),
                    filename=first_path.name,
                    size=first_stat.st_size,
                    ext="ndax",
                    observed_size=first_stat.st_size,
                    observed_mtime_ns=first_stat.st_mtime_ns,
                    location_status="online",
                    parse_status="parsed",
                )
                tail = SourceFile(
                    hash="tail-hash",
                    path=str(tail_path),
                    filename=tail_path.name,
                    size=1,
                    ext="ndax",
                    observed_size=1,
                    observed_mtime_ns=1,
                    location_status="online",
                    parse_status="parsed",
                )
                db.add_all([cell, first, tail])
                db.flush()
                internal = Test(cell_id=cell.id, name="Imported file")
                db.add(internal)
                db.flush()
                first_link = TestFile(test_id=internal.id, file_id=first.id, position=0)
                tail_link = TestFile(test_id=internal.id, file_id=tail.id, position=1)
                db.add_all([first_link, tail_link] if case == "historical" else [tail_link])
                db.commit()

                captured = {}
                update_calls = []

                class CapturingThread:
                    def __init__(self, *, target, args=(), kwargs=None, **_):
                        captured["target"] = target
                        captured["args"] = args

                    def start(self):
                        pass

                originals = (
                    library._JobThread,
                    library.SessionLocal,
                    library.parsing.compute_hash,
                    library.scanner.update_source_from_path,
                )
                try:
                    background_jobs.clear_jobs()
                    with library._source_check_job_lock:
                        library._source_check_jobs.clear()
                        library._latest_source_check_job_id = None
                        library._next_source_check_job_id = 1
                    library._JobThread = CapturingThread
                    library.SessionLocal = factory
                    library.parsing.compute_hash = lambda _: "monitored-tail-hash"
                    library.scanner.update_source_from_path = (
                        lambda update_db, source: update_calls.append(source.id) or source
                    )
                    job = library.start_source_check_job(
                        db,
                        source_scope="tracked_tails",
                        scan_mode="metadata",
                        batch_size=1,
                        stability_seconds=0,
                        update_after_check=True,
                        trigger="scheduled",
                    )
                    if case == "historical":
                        first_link.position = 1
                        tail_link.position = 0
                        db.commit()
                    elif case == "detached":
                        db.delete(tail_link)
                        db.commit()
                    elif case == "registered":
                        tail.hash = "manual-update-hash"
                        tail.location_status = "online"
                        db.commit()
                    captured["target"](*captured["args"])
                    snapshot = library._source_check_job_snapshot(job["id"])
                    event = db.query(ActivityEvent).filter(ActivityEvent.action == "check_update_sources").one()
                    return snapshot, update_calls, event.details, tail.id
                finally:
                    (
                        library._JobThread,
                        library.SessionLocal,
                        library.parsing.compute_hash,
                        library.scanner.update_source_from_path,
                    ) = originals
                    with library._source_check_job_lock:
                        library._source_check_jobs.clear()
                        library._latest_source_check_job_id = None
                    background_jobs.clear_jobs()
                    db.close()

        historical, calls, details, tail_id = run_case("historical")
        self.assertEqual(calls, [])
        self.assertEqual(historical["updated"], 0)
        self.assertEqual(historical["skipped_adoption_sources"][0]["file_id"], tail_id)
        self.assertEqual(historical["skipped_adoption_sources"][0]["reason"], "became_historical")
        self.assertEqual(details["skipped_adoption_sources"][0]["reason"], "became_historical")

        detached, calls, details, tail_id = run_case("detached")
        self.assertEqual(calls, [])
        self.assertEqual(detached["skipped_detached_source_ids"], [tail_id])
        self.assertEqual(detached["skipped_adoption_sources"][0]["reason"], "detached")
        self.assertEqual(details["skipped_adoption_sources"][0]["reason"], "detached")

        registered, calls, details, tail_id = run_case("registered")
        self.assertEqual(calls, [])
        self.assertEqual(registered["updated"], 0)
        self.assertEqual(registered["skipped_adoption_sources"][0]["file_id"], tail_id)
        self.assertEqual(registered["skipped_adoption_sources"][0]["reason"], "registered_identity_changed")
        self.assertEqual(details["skipped_adoption_sources"][0]["reason"], "registered_identity_changed")

    def test_update_changed_sources_returns_cells_that_are_ready(self):
        db = self.make_session()
        cell = Cell(name="Active", cycling_status="active")
        source = SourceFile(
            hash="old-hash",
            path="C:/data/active.ndax",
            filename="active.ndax",
            size=10,
            ext="ndax",
            location_status="changed",
            parse_status="parsed",
        )
        db.add_all([cell, source])
        db.flush()
        test = Test(cell_id=cell.id, name="Imported file")
        db.add(test)
        db.flush()
        db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        db.flush()

        original_update = scanner.update_source_from_path
        scanner.update_source_from_path = lambda session, sf, **_: (
            setattr(sf, "location_status", "online") or sf
        )
        try:
            result = library.update_changed_cell_sources(
                library.CellSourceUpdateRequest(cell_ids=[cell.id]),
                db=db,
            )
        finally:
            scanner.update_source_from_path = original_update

        self.assertEqual(result["updated_file_ids"], [source.id])
        self.assertEqual(result["ready_cell_ids"], [cell.id])
        self.assertEqual(source.location_status, "online")

    def test_set_cells_status_marks_selected_cells(self):
        db = self.make_session()
        cell_a = Cell(name="A", cycling_status="active")
        cell_b = Cell(name="B", cycling_status="active")
        db.add_all([cell_a, cell_b])
        db.flush()

        result = library.set_cells_status(
            library.CellStatusRequest(cell_ids=[cell_a.id, cell_b.id], cycling_status="complete"),
            db=db,
        )

        self.assertEqual(result["updated"], 2)
        self.assertEqual(cell_a.cycling_status, "complete")
        self.assertEqual(cell_b.cycling_status, "complete")
        event = db.query(ActivityEvent).filter(ActivityEvent.action == "set_status").one()
        self.assertEqual(event.message, "Marked 2 cells as complete")


class MaxSpecificDischargeTests(unittest.TestCase):
    def make_session(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app.db import Base

        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def test_helper_rejects_missing_or_invalid_mass(self):
        self.assertIsNone(
            library.max_specific_discharge_capacity(4.0, None)
        )
        self.assertIsNone(
            library.max_specific_discharge_capacity(4.0, 0)
        )
        self.assertIsNone(
            library.max_specific_discharge_capacity(None, 10.0)
        )
        self.assertIsNone(
            library.max_specific_discharge_capacity(4.0, float("inf"))
        )

    def test_finite_max_rejects_infinite_cached_values(self):
        self.assertIsNone(library._finite_max([float("inf"), float("nan")]))
        self.assertEqual(library._finite_max([1.0, float("inf"), 3.0]), 3.0)

    def test_helper_uses_override_mass_precedence_via_list_cells(self):
        db = self.make_session()
        cell = Cell(name="Specific discharge", cycling_status="active")
        cell.metadata_entries = [
            CellMetadata(key="override.active_mass_mg", value="10"),
        ]
        test = Test(cell=cell, name="Imported file")
        test.file_links = [
            TestFile(
                position=0,
                file=SourceFile(
                    hash="specific-discharge",
                    path="C:/data/specific.ndax",
                    filename="specific.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                    active_mass_mg=20.0,
                    total_charge_capacity_mah=5.0,
                    total_discharge_capacity_mah=4.0,
                    max_discharge_capacity_mah=4.0,
                    capacity_summary_status="ready",
                ),
            )
        ]
        db.add(cell)
        db.commit()

        payload = library.list_cells(db=db)[0]
        self.assertEqual(payload["max_specific_discharge_capacity_mah_g"], 400.0)

    def test_multiple_files_use_maximum_not_sum(self):
        db = self.make_session()
        cell = Cell(name="Two files", cycling_status="active")
        cell.metadata_entries = [CellMetadata(key="active_material_mg", value="5")]
        test = Test(cell=cell, name="Imported file")
        test.file_links = [
            TestFile(
                position=0,
                file=SourceFile(
                    hash="file-one",
                    path="C:/data/one.ndax",
                    filename="one.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                    max_discharge_capacity_mah=2.0,
                    total_charge_capacity_mah=2.0,
                    total_discharge_capacity_mah=2.0,
                    capacity_summary_status="ready",
                ),
            ),
            TestFile(
                position=1,
                file=SourceFile(
                    hash="file-two",
                    path="C:/data/two.ndax",
                    filename="two.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                    max_discharge_capacity_mah=3.5,
                    total_charge_capacity_mah=3.5,
                    total_discharge_capacity_mah=3.5,
                    capacity_summary_status="ready",
                ),
            ),
        ]
        db.add(cell)
        db.commit()

        payload = library.list_cells(db=db)[0]
        self.assertEqual(payload["max_specific_discharge_capacity_mah_g"], 700.0)

    def test_summary_error_returns_null(self):
        db = self.make_session()
        cell = Cell(name="Failed summary", cycling_status="active")
        cell.metadata_entries = [CellMetadata(key="active_material_mg", value="5")]
        test = Test(cell=cell, name="Imported file")
        test.file_links = [
            TestFile(
                position=0,
                file=SourceFile(
                    hash="failed-summary",
                    path="C:/data/failed.ndax",
                    filename="failed.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                    max_discharge_capacity_mah=3.0,
                    capacity_summary_status="error",
                ),
            )
        ]
        db.add(cell)
        db.commit()

        payload = library.list_cells(db=db)[0]
        self.assertIsNone(payload["max_specific_discharge_capacity_mah_g"])


class MultiSourceLifecycleApiTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def _seed_test_with_sources(self, db, count: int = 2):
        cell = Cell(name="Lifecycle cell")
        test = Test(cell=cell, name="Main test")
        links = []
        for index in range(count):
            source = SourceFile(
                hash=f"hash-{index}" + "a" * 58,
                path=f"C:/data/source-{index}.ndax",
                filename=f"source-{index}.ndax",
                size=10,
                ext="ndax",
                location_status="online",
                parse_status="parsed",
            )
            links.append(TestFile(position=index, file=source))
        test.file_links = links
        db.add(cell)
        db.commit()
        return cell, test, [link.file for link in links]

    def _ready_analysis(self, analysis):
        sources = [
            {**source, "inspection_status": "ready"}
            for source in analysis.get("sources") or []
        ]
        findings = [
            finding
            for finding in analysis.get("findings") or []
            if finding.get("code") != "cache_build_failed"
        ]
        return {
            **analysis,
            "sources": sources,
            "findings": findings,
            "inspection_complete": True,
            "can_submit": not any(
                finding.get("severity") == "blocking"
                for finding in findings
            ),
        }

    def test_reorder_requires_exact_permutation(self):
        db = self.make_session()
        _cell, test, sources = self._seed_test_with_sources(db)
        with self.assertRaises(HTTPException) as ctx:
            files.reorder_files(
                test.id,
                files.ReorderRequest(file_ids=[sources[0].id]),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)

    def test_reorder_updates_dense_positions(self):
        db = self.make_session()
        cell, test, sources = self._seed_test_with_sources(db)
        sources[0].start_time = "2026-01-01 00:00:00"
        sources[1].start_time = "2026-01-03 00:00:00"
        db.commit()
        analysis = files._inspect_existing_order(
            db,
            test,
            [sources[1].id, sources[0].id],
        )
        ready_analysis = self._ready_analysis(analysis)
        with patch.object(files, "_inspect_test_chain", return_value=ready_analysis), patch.object(
            files.cache_maintenance,
            "invalidate_cell_dependents",
            return_value={"analysis_ids": [], "queued_plots": 0},
        ):
            result = files.reorder_files(
                test.id,
                files.ReorderRequest(
                    file_ids=[sources[1].id, sources[0].id],
                ),
                db=db,
            )
        self.assertEqual(
            [item["file_id"] for item in result["test"]["sources"]],
            [sources[1].id, sources[0].id],
        )
        self.assertEqual(result["tracked_source_id"], sources[0].id)

    def test_cell_level_lifecycle_returns_one_flat_source_chain(self):
        db = self.make_session()
        cell, test, sources = self._seed_test_with_sources(db)
        sources[0].start_time = "2026-01-01 00:00:00"
        sources[1].start_time = "2026-01-03 00:00:00"
        db.commit()
        analysis = self._ready_analysis(
            files._inspect_existing_order(db, test, [sources[1].id, sources[0].id])
        )
        with patch.object(files, "_inspect_test_chain", return_value=analysis), patch.object(
            files.cache_maintenance,
            "invalidate_cell_dependents",
            return_value={"analysis_ids": [], "queued_plots": 0},
        ):
            result = files.reorder_cell_sources(
                cell.id,
                files.ReorderRequest(
                    file_ids=[sources[1].id, sources[0].id],
                ),
                db=db,
            )
        self.assertNotIn("test", result)
        self.assertEqual(
            [item["file_id"] for item in result["sources"]],
            [sources[1].id, sources[0].id],
        )

    def test_cell_level_lifecycle_rejects_multiple_internal_rows(self):
        db = self.make_session()
        cell, _test, _sources = self._seed_test_with_sources(db)
        db.add(Test(cell_id=cell.id, name="Unexpected second row"))
        db.commit()
        with self.assertRaises(HTTPException) as ctx:
            files.preview_cell_source_change(
                cell.id,
                files.SourceChangeImpactRequest(
                    operation="reorder",
                    file_ids=[1, 2],
                ),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "single_internal_test_required")

    def test_new_library_cell_gets_one_internal_source_row(self):
        db = self.make_session()
        library.create_cell(library.CellCreate(name="New cell"), db=db)
        cell = db.query(Cell).filter(Cell.name == "New cell").one()
        self.assertEqual(len(cell.tests), 1)

    def test_reorder_reverse_is_allowed_with_warning_only(self):
        db = self.make_session()
        _cell, test, sources = self._seed_test_with_sources(db)
        sources[0].start_time = "2026-01-01 00:00:00"
        sources[1].start_time = "2026-01-03 00:00:00"
        db.commit()
        analysis = files._inspect_existing_order(
            db,
            test,
            [sources[1].id, sources[0].id],
        )
        ready_analysis = self._ready_analysis(analysis)
        with patch.object(files, "_inspect_test_chain", return_value=ready_analysis), patch.object(
            files.cache_maintenance,
            "invalidate_cell_dependents",
            return_value={"analysis_ids": [], "queued_plots": 0},
        ):
            result = files.reorder_files(
                test.id,
                files.ReorderRequest(
                    file_ids=[sources[1].id, sources[0].id],
                ),
                db=db,
            )
        self.assertEqual(result["tracked_source_id"], sources[0].id)

    def test_attach_impact_preview_reports_proposed_tracked_tail(self):
        db = self.make_session()
        _cell, test, _sources = self._seed_test_with_sources(db)
        impact = files.preview_test_source_change(
            test.id,
            files.SourceChangeImpactRequest(
                operation="attach",
                sources=[
                    files.ContinuationInspectSourceRequest(staged_name="continue.ndax"),
                ],
            ),
            db=db,
        )
        self.assertTrue(impact["tracked_tail_changes"])
        self.assertEqual(impact["new_tracked_staged_name"], "continue.ndax")
        self.assertEqual(impact["new_tracked_filename"], "continue.ndax")
        self.assertIsNone(impact["new_tracked_source_id"])

    def test_impact_preview_rejects_later_internal_test(self):
        db = self.make_session()
        cell, first_test, _sources = self._seed_test_with_sources(db)
        later_source = SourceFile(
            hash="later-hash" + "a" * 55,
            path="C:/data/later.ndax",
            filename="later.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        later_test = Test(cell_id=cell.id, name="Later test")
        later_test.file_links = [TestFile(position=0, file=later_source)]
        db.add(later_test)
        db.commit()
        db.expire(cell, ["tests"])

        with self.assertRaises(HTTPException) as ctx:
            files.preview_test_source_change(
                first_test.id,
                files.SourceChangeImpactRequest(
                    operation="attach",
                    sources=[
                        files.ContinuationInspectSourceRequest(staged_name="earlier.ndax"),
                    ],
                ),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "single_internal_test_required")

    def test_final_test_detach_rejects_multiple_internal_rows(self):
        db = self.make_session()
        cell, _first_test, _first_sources = self._seed_test_with_sources(db)
        later_source_a = SourceFile(
            hash="later-a" + "a" * 58,
            path="C:/data/later-a.ndax",
            filename="later-a.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        later_source_b = SourceFile(
            hash="later-b" + "b" * 58,
            path="C:/data/later-b.ndax",
            filename="later-b.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        later_test = Test(cell_id=cell.id, name="Later test")
        later_test.file_links = [
            TestFile(position=0, file=later_source_a),
            TestFile(position=1, file=later_source_b),
        ]
        db.add(later_test)
        db.commit()
        db.expire(cell, ["tests"])

        with self.assertRaises(HTTPException) as ctx:
            files.preview_test_source_change(
                later_test.id,
                files.SourceChangeImpactRequest(
                    operation="detach",
                    detach_file_id=later_source_b.id,
                ),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "single_internal_test_required")

    def test_register_rejects_appending_to_existing_test_lifecycle(self):
        db = self.make_session()
        cell, test, _sources = self._seed_test_with_sources(db)
        unregistered = SourceFile(
            hash="unregistered-hash" + "a" * 47,
            path="C:/data/unregistered.ndax",
            filename="unregistered.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsed",
        )
        db.add(unregistered)
        db.commit()

        with self.assertRaises(HTTPException) as ctx:
            files.register_files(
                files.RegisterRequest(file_ids=[unregistered.id], test_id=test.id),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "continuation_lifecycle_required")

    def test_duplicate_staged_keys_are_rejected_before_source_inspection(self):
        db = self.make_session()
        with patch.object(files, "_continuation_staged_source") as staged_source:
            with self.assertRaises(HTTPException) as ctx:
                files.inspect_continuation_sources(
                    files.ContinuationInspectRequest(
                        sources=[
                            files.ContinuationInspectSourceRequest(staged_name="same.ndax"),
                            files.ContinuationInspectSourceRequest(staged_name="same.ndax"),
                        ]
                    ),
                    db=db,
                )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "duplicate_staged_source_key")
        staged_source.assert_not_called()

    def test_final_source_identity_read_rejects_changed_source_before_write(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "changing.ndax"
            path.write_bytes(b"source")
            first_hash = "1" * 64
            second_hash = "2" * 64
            with patch.object(parsing, "compute_hash", return_value=second_hash) as compute_hash, patch.object(
                parsing,
                "read_header_metadata",
                return_value={},
            ):
                source = files._register_or_refresh_source_file(
                    db,
                    source_path=path,
                    filename=path.name,
                    expected_hash=first_hash,
                )
                with self.assertRaises(HTTPException) as ctx:
                    # Registration establishes the identity once; the
                    # continuation transaction performs the final full
                    # fingerprint pass immediately before commit.
                    files._validate_registered_source_fingerprints(db, [source.id])
                compute_hash.assert_called_once()
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("changed", str(ctx.exception.detail))
        db.rollback()
        self.assertEqual(db.query(SourceFile).count(), 0)

    def test_detach_last_source_is_rejected(self):
        db = self.make_session()
        _cell, test, sources = self._seed_test_with_sources(db, count=1)
        with self.assertRaises(HTTPException) as ctx:
            files.preview_test_source_change(
                test.id,
                files.SourceChangeImpactRequest(operation="detach", detach_file_id=sources[0].id),
                db=db,
            )
        self.assertEqual(ctx.exception.status_code, 409)

    def test_detach_requires_confirmation_token(self):
        db = self.make_session()
        cell, test, sources = self._seed_test_with_sources(db)
        ready_analysis = self._ready_analysis(
            files._inspect_existing_order(db, test, [sources[1].id])
        )
        with self.assertRaises(HTTPException) as ctx:
            with patch.object(files, "_inspect_test_chain", return_value=ready_analysis):
                files.detach_file(test.id, sources[0].id, db=db)
        self.assertEqual(ctx.exception.status_code, 422)

    def test_detach_keeps_source_file_row(self):
        db = self.make_session()
        cell, test, sources = self._seed_test_with_sources(db)
        impact = files.preview_test_source_change(
            test.id,
            files.SourceChangeImpactRequest(operation="detach", detach_file_id=sources[0].id),
            db=db,
        )
        analysis = files._inspect_existing_order(db, test, [sources[1].id])
        ready_analysis = self._ready_analysis(analysis)
        with patch.object(files, "_inspect_test_chain", return_value=ready_analysis), patch.object(
            files.cache_maintenance,
            "invalidate_cell_dependents",
            return_value={"analysis_ids": [], "queued_plots": 0},
        ):
            files.detach_file(
                test.id,
                sources[0].id,
                files.DetachSourceRequest(
                    confirm=True,
                    confirmation_token=impact["confirmation_token"],
                ),
                db=db,
            )
        self.assertIsNotNone(db.get(SourceFile, sources[0].id))
        remaining = analysis_usage.ordered_test_file_ids(test)
        self.assertEqual(remaining, [sources[1].id])

    def test_multi_source_import_normalizes_legacy_flat_draft(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.ndax"
            second = Path(tmp) / "b.ndax"
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            started = []
            original_start = files.start_import_cache_jobs
            original_hash = parsing.compute_hash
            original_meta = parsing.read_header_metadata
            files.start_import_cache_jobs = lambda file_ids, jobs: started.append((file_ids, jobs))
            original_inspect = files._inspect_cell_draft_chain
            files._inspect_cell_draft_chain = lambda draft, db, **kwargs: {
                "can_submit": True,
                "inspection_complete": True,
                "findings": [],
                "sources": [
                    {
                        "key": source.staged_name,
                        "kind": "staged",
                        "hash": hash_by_name[source.staged_name],
                        "inspection_status": "ready",
                    }
                    for source in files.normalize_import_cell_sources(draft)
                ],
            }
            hash_by_name = {
                "a.ndax": "hash-a" + "0" * 58,
                "b.ndax": "hash-b" + "0" * 58,
            }
            parsing.compute_hash = lambda path: hash_by_name[Path(path).name]
            parsing.read_header_metadata = lambda _path: {"builder": "test"}
            try:
                result = files.create_imported_cells(
                    files.ImportCellsRequest(
                        cells=[
                            files.ImportCellDraft(
                                cell_name="Multi cell",
                                test_name="Interrupted",
                                sources=[
                                    files.ImportSourceDraft(
                                        staged_name="a.ndax",
                                        source_path=str(first),
                                        filename=first.name,
                                    ),
                                    files.ImportSourceDraft(
                                        staged_name="b.ndax",
                                        source_path=str(second),
                                        filename=second.name,
                                    ),
                                ],
                            )
                        ]
                    ),
                    db=db,
                )
            finally:
                files.start_import_cache_jobs = original_start
                files._inspect_cell_draft_chain = original_inspect
                parsing.compute_hash = original_hash
                parsing.read_header_metadata = original_meta

        self.assertEqual(len(result["created"][0]["sources"]), 2)
        self.assertEqual(len(started[0][1]), 2)


if __name__ == "__main__":
    unittest.main()
