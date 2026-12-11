from backend.app.services.filesystem_cleanup import TemporaryDirectory, remove_tree
import sys
import tempfile
import unittest
import os
import shutil
import json
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
from fastapi import HTTPException
from openpyxl import Workbook
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base
from app.models import Cell, CellMetadata, ImportSubmission, SourceFile, Test, TestFile
from app.routers import activity
from app.routers import files
from app.routers import library
from app.services import cache, parsing
from app.services import canonical_cycling
from app.services import background_jobs
from app.services import import_inspection
from app.services import scanner
from app.services.biologic_mpr import MPR_MAGIC
from tests.biologic_mpr_fixture import encode_gcpl_log, encode_gcpl_settings, write_gcpl_mpr
from tests.db_template import copy_schema  # noqa: E402


IMPORT_RECORD_HEADERS = [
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


def _write_importable_neware_workbook(path: Path) -> None:
    workbook = Workbook()
    record = workbook.active
    record.title = "record"
    record.append(IMPORT_RECORD_HEADERS)
    start = datetime(2026, 1, 1, 12, 0, 0)
    rows = [
        (1, 1, 1, "Rest", 0.0, 0.0, 0.0, 3.5, 0.0, 0.0),
        (2, 1, 1, "Rest", 1.0, 1.0, 0.0, 3.5, 0.0, 0.0),
        (3, 1, 2, "CC Chg", 0.0, 1.0, 1.0, 3.5, 0.0, 0.0),
        (4, 1, 2, "CC Chg", 1.0, 2.0, 1.0, 3.7, 1.0, 0.0),
        (5, 1, 3, "CC DChg", 0.0, 2.0, -1.0, 3.7, 0.0, 0.0),
        (6, 1, 3, "CC DChg", 1.0, 3.0, -1.0, 3.0, 0.0, 1.0),
        (7, 2, 1, "Rest", 0.0, 3.0, 0.0, 3.0, 0.0, 0.0),
        (8, 2, 1, "Rest", 1.0, 4.0, 0.0, 3.0, 0.0, 0.0),
    ]
    for data_point, cycle, step_index, status, time_min, total_time_min, current, voltage, charge, discharge in rows:
        record.append(
            [
                data_point,
                cycle,
                step_index,
                status,
                time_min,
                total_time_min,
                current,
                voltage,
                charge,
                discharge,
                start + timedelta(minutes=total_time_min),
                voltage * current / 1000.0,
            ]
        )
    workbook.save(path)


def _write_importable_biologic_mpr(path: Path) -> None:
    write_gcpl_mpr(
        path,
        [{"total_time_s": 0.0, "ns": 0, "control": -1.0}],
        settings_payload=encode_gcpl_settings(
            [
                {
                    "set_i_c": 0,
                    "current": -1.0,
                    "t1_s": 10.0,
                    "voltage_limit_v": 2.8,
                    "record_interval_s": 1.0,
                }
            ],
            reference_electrode="Ag/AgCl",
        ),
        log_payload=encode_gcpl_log(),
        include_log=True,
    )


def _write_ambiguous_loop_mpr(path: Path) -> None:
    """Write an ambiguous repeating-shaped MPR that lacks a verified loop."""
    write_gcpl_mpr(
        path,
        [
            {"total_time_s": 0.0, "ns": 0, "control": 1.0},
            {"total_time_s": 1.0, "ns": 1, "control": -1.0},
            {"total_time_s": 2.0, "ns": 2, "control": 1.0},
        ],
        settings_payload=encode_gcpl_settings(
            [
                {"set_i_c": 0, "current": 1.0},
                {"set_i_c": 0, "current": -1.0},
                {"set_i_c": 0, "current": 1.0},
            ],
            reference_electrode="Ag/AgCl",
        ),
        log_payload=encode_gcpl_log(),
        include_log=True,
    )


def _continuation_preview_request(paths: list[Path], order: list[str] | None = None):
    sources = []
    for path in paths:
        fingerprint = parsing.capture_source_fingerprint(path)
        sources.append(
            files.ContinuationInspectSourceRequest(
                staged_name=path.name,
                source_path=str(path),
                inspection={
                    "hash": fingerprint.hash,
                    "size": fingerprint.size,
                    "mtime_ns": str(fingerprint.mtime_ns),
                },
            )
        )
    return files.ContinuationPreviewRequest(
        sources=sources,
        proposed_order=order or [path.name for path in paths],
    )


class ImportFlowTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def test_import_filename_allows_supported_cycler_files(self):
        self.assertTrue(files.import_filename_allowed("formation.ndax"))
        self.assertTrue(files.import_filename_allowed("cycling.NDA"))
        self.assertTrue(files.import_filename_allowed("formation.xlsx"))
        self.assertTrue(files.import_filename_allowed("cycling.XLSX"))
        self.assertTrue(files.import_filename_allowed("cycling.mpr"))
        self.assertTrue(files.import_filename_allowed("export.csv"))
        self.assertFalse(files.import_filename_allowed("notes.md"))
        self.assertFalse(files.import_filename_allowed("legacy.xls"))
        self.assertFalse(files.import_filename_allowed("legacy.xlsm"))
        self.assertFalse(files.import_filename_allowed("cycling.mpt"))
        self.assertFalse(files.import_filename_allowed(""))

    def test_biologic_mpr_inspection_is_header_only_and_preview_is_bounded(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "known.mpr"
            _write_importable_biologic_mpr(path)
            with patch.object(parsing, "parse_timeseries", side_effect=AssertionError("full parse")):
                inspected = import_inspection.inspect_file(str(path))
            preview = files._inspect_import_path(path, db, inspected=inspected)

        self.assertEqual(inspected.ext, "mpr")
        self.assertEqual(preview["source_format"], "biologic_mpr")
        self.assertEqual(preview["technique"], "GCPL")
        self.assertEqual(preview["reference_electrode"], "Ag/AgCl")
        self.assertTrue(preview["parser_version"].startswith("bm:"))
        self.assertNotIn("settings", preview["raw_metadata"])
        self.assertNotIn("log", preview["raw_metadata"])
        self.assertNotIn("protocol", preview["raw_metadata"])
        self.assertEqual(preview["raw_metadata"]["modules.count"], "3")
        self.assertEqual(preview["raw_metadata"]["data.n_datapoints"], "1")

    def test_repeated_mpr_inspection_rechecks_bytes_and_reuses_only_matching_reader_facts(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "repeat.mpr"
            _write_importable_biologic_mpr(path)
            with patch.object(parsing, "capture_source_fingerprint", wraps=parsing.capture_source_fingerprint) as digest, patch.object(
                parsing, "read_header_metadata", wraps=parsing.read_header_metadata
            ) as header, patch.object(parsing, "staged_mpr_measurements", wraps=parsing.staged_mpr_measurements) as times:
                first = import_inspection.inspect_file(str(path))
                second = import_inspection.inspect_file(str(path))
                self.assertEqual(first, second)
                self.assertEqual((digest.call_count, header.call_count, times.call_count), (2, 1, 1))
                import_inspection.inspect_file(str(path), read_mode="permissive")
                self.assertEqual((digest.call_count, header.call_count, times.call_count), (3, 2, 2))

    def test_import_uses_characteristic_mass_in_recorded_units_and_preserves_override(self):
        import struct

        db = self.make_session()
        with TemporaryDirectory() as tmp:
            for code, value, expected, override in [(1, 1.5, 1500, None), (2, 125, 125, 99), (255, 5, 143, None)]:
                path = Path(tmp) / f"mass-{code}.mpr"
                settings = bytearray(encode_gcpl_settings([{"set_i_c": 0, "current": -1}], active_mass_mg=143))
                struct.pack_into("<f", settings, 0x024C, value)
                settings[0x0251] = code
                write_gcpl_mpr(path, [{"total_time_s": 0, "ns": 0, "control": -1}],
                               settings_payload=bytes(settings))
                preview = files._inspect_import_path(path, db)
                self.assertEqual(preview["active_mass_mg"], expected)
                request = files.ImportCellsRequest(cells=[files.ImportCellDraft(
                    cell_name=path.stem, filename=path.name, source_path=str(path),
                    staged_name=path.name, active_mass_mg_override=override,
                )])
                with patch.object(files, "start_import_cache_jobs", return_value={}):
                    files._create_imported_cells_impl(request, db)
                cell = db.query(Cell).filter_by(name=path.stem).one()
                mass = library.cell_scientific_metadata(cell)["active_mass_mg"]
                self.assertEqual(mass["effective_value"], override or expected)
                self.assertEqual(mass["legacy_value"], expected)

    def test_complete_staged_preview_bounds_all_metadata_facts(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "large-header.mpr"
            path.write_bytes(b"header-only")
            huge = "header-value " * 20_000
            inspected = import_inspection.FileInspection(
                path=str(path),
                filename=path.name,
                size=path.stat().st_size,
                mtime_ns=path.stat().st_mtime_ns,
                ext="mpr",
                hash="a" * 64,
                metadata={
                    "remarks": huge,
                    "device_info": huge,
                    "capabilities": {f"capability-{index}-{huge}": True for index in range(40)},
                    "protocol_warnings": [huge for _ in range(20)],
                    "voltage_capabilities": {
                        "voltage_roles": {f"role-{huge}": huge for _ in range(12)},
                        "reference_electrode": huge,
                    },
                    "raw": {"comment": huge, "settings": {"secret": huge}},
                },
            )
            preview = files._inspect_import_path(path, db, inspected=inspected)

        fact_keys = {
            "barcode",
            "remarks",
            "device_info",
            "channel",
            "start_time",
            "active_mass_mg",
            "nominal_capacity_mah",
            "nda_version",
            "source_format",
            "software_version",
            "reference_electrode",
            "capability_warning",
            "metadata",
            "raw_metadata",
            "metadata_error",
            "voltage_capabilities",
            "protocol_capabilities",
            "protocol_warnings",
        }
        facts = {key: preview[key] for key in fact_keys}
        self.assertLessEqual(
            len(json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            files._STAGED_METADATA_FACTS_MAX_BYTES,
        )
        self.assertLessEqual(len(preview["remarks"]), files._STAGED_PREVIEW_MAX_VALUE_CHARS)
        self.assertLessEqual(
            len(preview["voltage_capabilities"].get("reference_electrode", "")),
            files._STAGED_PREVIEW_MAX_VALUE_CHARS,
        )

    def test_biologic_mpr_unsupported_and_corrupt_sources_have_distinct_rejections(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            unsupported_settings = bytearray(
                encode_gcpl_settings([{"set_i_c": 0, "current": -1.0}])
            )
            unsupported_settings[0] = 0x04
            # Signed technique-04 with selector zero is now verified. Selector
            # one combined with negative Is remains semantically ambiguous.
            unsupported_settings[6219 + 14] = 1
            unsupported = root / "unsupported.mpr"
            write_gcpl_mpr(unsupported, [{"total_time_s": 0.0}], settings_payload=bytes(unsupported_settings))
            with self.assertRaisesRegex(ValueError, r"Unsupported BioLogic \.mpr"):
                import_inspection.inspect_file(str(unsupported))

            corrupt = root / "corrupt.mpr"
            corrupt.write_bytes(MPR_MAGIC + b"truncated")
            with self.assertRaisesRegex(ValueError, r"Incomplete BioLogic \.mpr.*complete block header"):
                import_inspection.inspect_file(str(corrupt))

            wrong_container = root / "wrong-container.mpr"
            wrong_container.write_bytes(b"not an MPR container")
            with self.assertRaisesRegex(ValueError, r"not a BioLogic MPR container"):
                import_inspection.inspect_file(str(wrong_container))

    def test_unexpected_biologic_adapter_failure_is_not_reclassified_as_bad_input(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "unexpected.mpr"
            _write_importable_biologic_mpr(path)
            with patch.object(
                parsing.biologic_gcpl,
                "read_gcpl_header_metadata",
                side_effect=RuntimeError("adapter defect"),
            ):
                with self.assertRaisesRegex(RuntimeError, "adapter defect"):
                    parsing.read_header_metadata(path)

    def test_ambiguous_gcpl_header_keeps_source_cycles_unknown_and_displays_detected_pair(self):
        with TemporaryDirectory() as tmp, patch.object(files.cache, "CACHE_DIR", Path(tmp) / "cache"):
            path = Path(tmp) / "preview.mpr"
            _write_ambiguous_loop_mpr(path)
            file_hash = parsing.compute_hash(path)
            info = files.cache.build(file_hash, path)
            preview, error = files.build_capacity_preview(path, file_hash=file_hash)
            self.assertIsNone(error)
            self.assertEqual(preview["x"], [])
            result = files._build_stitched_continuation_preview(
                [{"hash": file_hash, "filename": path.name, "source_key": path.name,
                  "parser_version": info["parser_version"]}],
                quantity="voltage", voltage_x_axis="time", cycle_start=None, cycle_end=None,
            )
            self.assertEqual(result["cycle_count"], 1)
            self.assertEqual(result["detected_order"], "charge_discharge")
            segment = result["segments"][0]
            self.assertEqual(segment["source_cycle_count"], 0)
            self.assertEqual(segment["global_cycle_start"], 1)
            self.assertEqual(segment["current_ma"], [1, -1, 1])
            self.assertEqual(segment["x"], [0, 1, 2])
            request = _continuation_preview_request([path])
            request.interpretation = "stitched"
            request.quantity = "capacity_bundle"
            request.discharge_first = True
            detected = files.preview_continuation_sources(request)
            self.assertEqual(detected["detected_order"], "discharge_charge")
            self.assertEqual(detected["cycle_count"], 1)


    def test_biologic_mpr_synthetic_preview_builds_without_mpt(self):
        """A verified single-direction MPR can build a preview without an MPT."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "preview-without-explicit-cycle-field.mpr"
            _write_importable_biologic_mpr(path)
            fingerprint = parsing.capture_source_fingerprint(path)
            cycles = pd.DataFrame(
                {"cycle": [1], "discharge_capacity_mah": [1.0]}
            )
            with patch.object(
                files.cache,
                "build_write_behind",
                return_value=cycles,
            ) as build:
                preview, error = files.build_capacity_preview(
                    path,
                    file_hash=fingerprint.hash,
                    expected_size=fingerprint.size,
                    expected_mtime_ns=fingerprint.mtime_ns,
                )

        self.assertEqual(preview["x"], [1])
        self.assertEqual(preview["y"], [1.0])
        self.assertIsNone(error)
        build.assert_called_once()

    def test_biologic_registration_persists_source_header_and_metadata_capability(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "register.mpr"
            _write_importable_biologic_mpr(path)
            inspected = import_inspection.inspect_file(str(path))
            prepared = files._prepare_import_source_file(
                db,
                source_path=path,
                filename=path.name,
                expected_hash=inspected.hash,
                inspection={
                    "hash": inspected.hash,
                    "size": inspected.size,
                    "mtime_ns": str(inspected.mtime_ns),
                },
                allow_metadata_only=True,
            )
            source_file = files._persist_prepared_import_source_file(db, prepared)
            db.flush()

        self.assertEqual(source_file.ext, "mpr")
        self.assertEqual(source_file.hash, inspected.hash)
        self.assertEqual(source_file.parse_status, "parsing")
        self.assertEqual(source_file.capacity_summary_status, "pending")
        self.assertIsNone(source_file.parser_version)
        self.assertIn("settings", source_file.header_meta)
        self.assertIn("log", source_file.header_meta)
        capabilities = source_file.header_meta[canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY]
        self.assertEqual(capabilities["voltage_roles"]["voltage_v"], "cell")
        self.assertTrue(capabilities["voltage_v_derived"])
        self.assertFalse(source_file.header_meta["capabilities"]["metadata_only"])
        # The normalized capability block remains available even if the
        # original source later goes offline.
        path.unlink(missing_ok=True)
        self.assertEqual(
            source_file.header_meta[canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY]["reference_electrode"],
            "Ag/AgCl",
        )
        self.assertEqual(db.query(SourceFile).count(), 1)

    def test_biologic_registration_does_not_require_acknowledgement_for_single_direction(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "requires-ack.mpr"
            _write_importable_biologic_mpr(path)
            inspected = import_inspection.inspect_file(str(path))
            prepared = files._prepare_import_source_file(
                db,
                source_path=path,
                filename=path.name,
                expected_hash=inspected.hash,
                inspection={
                    "hash": inspected.hash,
                    "size": inspected.size,
                    "mtime_ns": str(inspected.mtime_ns),
                },
            )
        self.assertFalse(prepared["metadata_only"])

    def test_scanner_discovers_and_registers_biologic_source(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scan.mpr"
            _write_importable_biologic_mpr(path)
            source_file = scanner.ingest_path(db, path)

        self.assertEqual(source_file.ext, "mpr")
        self.assertEqual(source_file.location_status, "online")
        self.assertEqual(source_file.parse_status, "unparsed")
        self.assertFalse(source_file.header_meta["capabilities"]["metadata_only"])

    def test_xlsx_inspection_requires_the_neware_record_contract(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = root / "formation.xlsx"
            _write_importable_neware_workbook(valid)
            inspected = import_inspection.inspect_file(str(valid))

            self.assertEqual(inspected.ext, "xlsx")
            self.assertEqual(inspected.metadata["source_format"], "Neware Excel")
            self.assertIsNotNone(
                import_inspection.cached_header_metadata(
                    inspected.hash,
                    inspected.size,
                    inspected.mtime_ns,
                )
            )

            unrelated = root / "unrelated.xlsx"
            Workbook().save(unrelated)
            with self.assertRaisesRegex(ValueError, "Not a recognized Neware Excel export"):
                import_inspection.inspect_file(str(unrelated))

    def test_folder_listing_is_recursive_and_filters_non_neware_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / "batch" / "nested"
            nested.mkdir(parents=True)
            (root / "root.nda").write_bytes(b"root")
            (root / "export.xlsx").write_bytes(b"export")
            (root / "bio.mpr").write_bytes(b"bio")
            (root / "bio.mpt").write_bytes(b"exclude")
            (nested / "cell.ndax").write_bytes(b"nested")
            (nested / "notes.csv").write_text("ignore", encoding="ascii")

            result = files.list_import_folder_files(root)

        self.assertEqual(
            [item["relative_path"] for item in result["files"]],
            ["bio.mpr", "export.xlsx", "root.nda", "batch/nested/cell.ndax"],
        )
        self.assertTrue(all(item["selection_root"]["kind"] == "folder" for item in result["files"]))
        self.assertEqual(result["files"][0]["selection_root"]["path"], str(root.resolve()))

    def test_source_listing_combines_multiple_folders_and_loose_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first"
            second = root / "second"
            first.mkdir()
            second.mkdir()
            loose = root / "loose.nda"
            loose.write_bytes(b"loose")
            (first / "export.xlsx").write_bytes(b"export")
            (first / "one.ndax").write_bytes(b"one")
            (second / "two.nda").write_bytes(b"two")

            result = files.list_import_sources(
                [str(loose)],
                [str(first), str(second)],
            )

        self.assertEqual(
            [item["relative_path"] for item in result["files"]],
            ["loose.nda", "export.xlsx", "one.ndax", "two.nda"],
        )
        self.assertEqual(result["files"][0]["selection_root"]["label"], "Loose files")
        self.assertEqual(result["files"][1]["selection_root"]["path"], str(first.resolve()))
        self.assertEqual(result["files"][3]["selection_root"]["path"], str(second.resolve()))

    def test_source_listing_job_reports_roots_without_inspection(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "batch"
            root.mkdir()
            loose = Path(tmp) / "loose.ndax"
            loose.write_bytes(b"loose")
            (root / "one.nda").write_bytes(b"one")
            with patch.object(parsing, "compute_hash", side_effect=AssertionError("hash called")):
                result = files.list_import_source_paths(
                    files.ImportSourceListRequest(
                        file_paths=[str(loose)],
                        folder_paths=[str(root)],
                        job_token="scan-test",
                    )
                )
        job = background_jobs.find_by_token("scan-test")
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual(job["kind"], "import_scan")
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["completed"], 2)
        self.assertEqual(job["discovered_files"], 2)
        self.assertIsNone(job["current_item_id"])
        background_jobs.clear_jobs()

    def test_source_listing_screens_unsupported_xlsx_peis_and_registered_while_keeping_permissive_mpr(self):
        from tests.biologic_mpr_fixture import encode_gcpl_settings, write_gcpl_mpr

        background_jobs.clear_jobs()
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mixed"
            root.mkdir()
            valid_nda = root / "valid_cell.nda"
            valid_nda.write_bytes(b"nda-data")
            registered_ndax = root / "already_imported.ndax"
            registered_ndax.write_bytes(b"ndax-data")
            wb = Workbook()
            wb.active["A1"] = "Random spreadsheet"
            wb.save(root / "notes.xlsx")
            peis_mpr = write_gcpl_mpr(root / "impedance_peis.mpr", [{}], settings_payload=b"\x1d")
            permissive_mpr = write_gcpl_mpr(
                root / "exploratory_only.mpr",
                [{}],
                settings_payload=encode_gcpl_settings([{}]),
            )

            cell = Cell(name="Existing Cell")
            test_row = Test(cell=cell, name="internal")
            sf = SourceFile(
                hash="d" * 64,
                path=str(registered_ndax.resolve()),
                filename=registered_ndax.name,
                size=8,
                ext="ndax",
            )
            db.add_all([test_row, sf])
            db.flush()
            db.add(TestFile(test_id=test_row.id, file_id=sf.id, position=0))
            db.commit()

            def fake_screen(path_string: str) -> dict:
                target = Path(path_string)
                if target.name == "exploratory_only.mpr":
                    return {
                        "path": path_string,
                        "source_format": "BioLogic EC-Lab",
                        "supplier": "BioLogic",
                        "technique": "CP",
                        "cycle_count": None,
                        "compatible": False,
                        "registered": False,
                        "error": "Unresolved program",
                        "source_error_kind": "unsupported",
                    }
                return files.import_file_hints.inspect_header_hint(path_string)

            with patch.object(files.import_file_hints, "screen_source_candidate", side_effect=fake_screen):
                result = files.list_import_source_paths(
                    files.ImportSourceListRequest(
                        folder_paths=[str(root)],
                        job_token="screen-test",
                        screen_sources=True,
                    ),
                    db=db,
                )

        kept_names = [item["filename"] for item in result["files"]]
        self.assertEqual(kept_names, ["exploratory_only.mpr", "valid_cell.nda"])
        self.assertEqual(result["files"][0]["read_mode"], "permissive")
        self.assertEqual(result["skipped"]["registered"], 1)
        self.assertEqual(result["skipped"]["unsupported"], 2)
        self.assertEqual(len(result["skipped"]["items"]), 3)
        skipped_by_name = {item["filename"]: item for item in result["skipped"]["items"]}
        self.assertEqual(skipped_by_name["already_imported.ndax"]["reason"], "registered")
        self.assertEqual(skipped_by_name["notes.xlsx"]["reason"], "unsupported")
        self.assertEqual(skipped_by_name["impedance_peis.mpr"]["reason"], "unsupported")

        job = background_jobs.find_by_token("screen-test")
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["phase"], "screening")
        self.assertEqual(job["phase_total"], 3)
        self.assertEqual(job["phase_current"], 3)
        background_jobs.clear_jobs()
        db.close()

    def test_review_scan_opens_no_file_and_marks_what_needs_a_check(self):
        """Spec 129.1 B: the Review panel only finds files; checks wait for Continue."""
        background_jobs.clear_jobs()
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mixed"
            root.mkdir()
            (root / "cell.nda").write_bytes(b"nda-data")
            registered = root / "already_imported.ndax"
            registered.write_bytes(b"ndax-data")
            (root / "notes.xlsx").write_bytes(b"workbook")
            (root / "run.mpr").write_bytes(b"mpr")
            cell = Cell(name="Existing Cell")
            test_row = Test(cell=cell, name="internal")
            sf = SourceFile(hash="e" * 64, path=str(registered.resolve()), filename=registered.name, size=9, ext="ndax")
            db.add_all([test_row, sf])
            db.flush()
            db.add(TestFile(test_id=test_row.id, file_id=sf.id, position=0))
            db.commit()
            with patch.object(files.import_file_hints, "screen_source_candidate",
                              side_effect=AssertionError("the Review opened a file")):
                result = files.list_import_source_paths(
                    files.ImportSourceListRequest(
                        folder_paths=[str(root)], job_token="review-test",
                        screen_sources=True, check_contents=False,
                    ),
                    db=db,
                )
        by_name = {item["filename"]: item for item in result["files"]}
        self.assertEqual(sorted(by_name), ["cell.nda", "notes.xlsx", "run.mpr"])
        self.assertTrue(by_name["notes.xlsx"]["needs_check"])
        self.assertTrue(by_name["run.mpr"]["needs_check"])
        self.assertNotIn("needs_check", by_name["cell.nda"])
        self.assertEqual(result["skipped"]["registered"], 1)
        self.assertEqual(result["skipped"]["unsupported"], 0)
        background_jobs.clear_jobs()
        db.close()

    def test_continue_uses_the_reviews_file_records_instead_of_looking_files_up(self):
        """Spec 129.1 B: Continue after a Review does not stat each file again."""
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            known = root / "known.nda"
            known.write_bytes(b"12345")
            other = root / "other.nda"
            other.write_bytes(b"123")
            looked_up: list[str] = []
            real_stat = files._import_file_stat

            def counting_stat(path):
                looked_up.append(Path(path).name)
                return real_stat(path)

            with patch.object(files, "_import_file_stat", side_effect=counting_stat):
                result = files.list_import_source_paths(
                    files.ImportSourceListRequest(
                        file_paths=[str(known), str(other)],
                        known_files=[{"path": str(known), "size": 777, "online_only": True}],
                    ),
                )
        by_name = {item["filename"]: item for item in result["files"]}
        self.assertEqual(looked_up, ["other.nda"])
        self.assertEqual((by_name["known.nda"]["size"], by_name["known.nda"]["online_only"]), (777, True))
        self.assertEqual(by_name["other.nda"]["size"], 3)

    def test_local_process_pool_answers_remembered_files_without_dispatching(self):
        """Spec 129.1 C: worker processes do not share memory, so the parent answers known files."""
        from concurrent.futures import ThreadPoolExecutor

        files.import_file_hints.forget_remembered_hints()
        with TemporaryDirectory() as tmp:
            items = []
            for index in range(files.import_file_hints.SCREEN_PROCESS_POOL_THRESHOLD):
                path = Path(tmp) / f"book_{index:02d}.xlsx"
                path.write_bytes(b"book")
                stat = path.stat()
                files.import_file_hints.remember_hint({
                    "path": str(path), "compatible": index != 0, "error": None if index else "Not a cycling workbook.",
                    "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                })
                items.append({"path": str(path), "relative_path": path.name, "filename": path.name})
            with patch("os.cpu_count", return_value=8),                  patch.object(files, "process_pool_executor", side_effect=lambda workers: ThreadPoolExecutor(workers)),                  patch.object(files.import_file_hints, "screen_source_candidate",
                              side_effect=AssertionError("a remembered file was opened")):
                kept, skipped = files._screen_import_source_candidates(items)
        files.import_file_hints.forget_remembered_hints()
        self.assertEqual(len(kept), len(items) - 1)
        self.assertEqual(skipped["unsupported"], 1)

    def test_source_screening_uses_process_pool_above_threshold_with_thread_fallback(self):
        items = [
            {
                "path": f"C:/data/file_{i:02d}.xlsx",
                "relative_path": f"file_{i:02d}.xlsx",
                "filename": f"file_{i:02d}.xlsx",
            }
            for i in range(files.import_file_hints.SCREEN_PROCESS_POOL_THRESHOLD)
        ]
        pool_calls: list[int] = []

        def fake_process_pool(max_workers: int):
            pool_calls.append(max_workers)
            raise PermissionError("spawn blocked")

        with patch("os.cpu_count", return_value=8), \
             patch.object(files, "process_pool_executor", side_effect=fake_process_pool), \
             patch.object(
                 files.import_file_hints,
                 "screen_source_candidate",
                 side_effect=lambda p: {"path": p, "compatible": Path(p).stem.endswith("00")},
             ):
            kept, skipped = files._screen_import_source_candidates(items)

        self.assertEqual(len(pool_calls), 1)
        self.assertGreaterEqual(pool_calls[0], 2)
        self.assertEqual([entry["filename"] for entry in kept], ["file_00.xlsx"])
        self.assertEqual(skipped["unsupported"], len(items) - 1)

    def test_inspection_job_reports_file_and_byte_progress(self):
        background_jobs.clear_jobs()
        preview = {"staged_name": "x", "size": 12, "filename": "x.ndax"}
        inspected = import_inspection.FileInspection(
            path="C:/data/x.ndax",
            filename="x.ndax",
            size=12,
            mtime_ns=1,
            ext="ndax",
            hash="hash",
            metadata={},
        )
        with patch.object(files.import_inspection, "build_identity_snapshot", return_value=Mock()), \
            patch.object(
                files.import_inspection,
                "inspect_files",
                return_value=[import_inspection.FileInspectionOutcome(
                    path=inspected.path,
                    inspection=inspected,
                    error=None,
                )],
            ), \
            patch.object(files, "_inspect_import_path", return_value=preview):
            result = files.inspect_import_paths(
                files.ImportPathInspectRequest(
                    paths=["C:/data/x.ndax"],
                    job_token="inspect-test",
                ),
                db=Mock(),
            )
        job = background_jobs.find_by_token("inspect-test")
        self.assertEqual(result["files"], [preview])
        self.assertEqual(result["failures"], [])
        self.assertEqual(job["kind"], "import_inspect")
        self.assertEqual(job["completed"], 1)
        self.assertEqual(job["completed_bytes"], 12)
        self.assertEqual(job["phase"], "completed")
        self.assertEqual(job["progress_percent"], 100.0)
        self.assertIsNone(job["current_item_label"])
        background_jobs.clear_jobs()

    def test_inspection_job_returns_successes_and_failures_without_aborting_batch(self):
        background_jobs.clear_jobs()
        good = import_inspection.FileInspection(
            path="C:/data/good.ndax",
            filename="good.ndax",
            size=12,
            mtime_ns=1,
            ext="ndax",
            hash="hash",
            metadata={},
        )
        outcomes = [
            import_inspection.FileInspectionOutcome("C:/data/good.ndax", good, None),
            import_inspection.FileInspectionOutcome("C:/data/broken.ndax", None, "Unreadable source"),
        ]
        preview = {"staged_name": "x", "size": 12, "filename": "good.ndax"}
        with patch.object(files.import_inspection, "build_identity_snapshot", return_value=Mock()), \
            patch.object(files.import_inspection, "inspect_files", return_value=outcomes), \
            patch.object(files, "_inspect_import_path", return_value=preview):
            result = files.inspect_import_paths(
                files.ImportPathInspectRequest(
                    paths=["C:/data/good.ndax", "C:/data/broken.ndax"],
                    job_token="inspect-partial-test",
                ),
                db=Mock(),
            )
        job = background_jobs.find_by_token("inspect-partial-test")
        self.assertEqual(result["files"], [preview])
        self.assertEqual(result["failures"], [{
            "path": "C:/data/broken.ndax",
            "filename": "broken.ndax",
            "error": "Unreadable source",
        }])
        failed_item = next(item for item in job["items"] if item["id"] == "C:/data/broken.ndax")
        self.assertEqual(failed_item["status"], "failed")
        self.assertEqual(failed_item["error"], "Unreadable source")
        self.assertEqual(job["status"], "completed")
        background_jobs.clear_jobs()

    def test_concurrent_subfolder_listing_preserves_alphabetical_dfs_order_and_progress(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "2026"
            (root / "Alpha" / "Sub").mkdir(parents=True)
            (root / "Beta").mkdir(parents=True)
            (root / "z_root.nda").write_bytes(b"123")
            (root / "Alpha" / "b_alpha.nda").write_bytes(b"1234")
            (root / "Alpha" / "Sub" / "a_sub.nda").write_bytes(b"12345")
            (root / "Beta" / "c_beta.ndax").write_bytes(b"123456")

            progress_events = []
            listed = files.list_import_folder_files(
                root,
                max_subdir_workers=4,
                on_progress=lambda count, nbytes: progress_events.append((count, nbytes)),
            )

        self.assertEqual(
            [item["relative_path"] for item in listed["files"]],
            [
                "z_root.nda",
                "Alpha/b_alpha.nda",
                "Alpha/Sub/a_sub.nda",
                "Beta/c_beta.ndax",
            ],
        )
        self.assertEqual(sum(c for c, _ in progress_events), 4)
        self.assertEqual(sum(b for _, b in progress_events), 18)

    def test_network_screening_uses_thread_pool_and_supports_job_cancellation(self):
        background_jobs.clear_jobs()
        items = [
            {
                "path": f"\\\\faraday\\share\\folder\\file_{i:02d}.xlsx",
                "relative_path": f"file_{i:02d}.xlsx",
                "filename": f"file_{i:02d}.xlsx",
            }
            for i in range(files.import_file_hints.SCREEN_PROCESS_POOL_THRESHOLD + 2)
        ]
        with patch("os.cpu_count", return_value=8), \
             patch.object(files, "process_pool_executor", side_effect=AssertionError("process pool should not spawn for network files")), \
             patch.object(
                 files.import_file_hints,
                 "screen_source_candidate",
                 side_effect=lambda p: {"path": p, "compatible": True},
             ):
            kept, skipped = files._screen_import_source_candidates(items)

        self.assertEqual(len(kept), len(items))
        self.assertEqual(skipped["unsupported"], 0)

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "cancel-scan"
            root.mkdir()
            for idx in range(5):
                (root / f"cell_{idx}.nda").write_bytes(b"abc")

            cancel_response = activity.cancel_background_job_by_token("scan-cancel-token")
            self.assertEqual(cancel_response, {"cancelled": True, "token": "scan-cancel-token", "job": None})

            with self.assertRaises(HTTPException) as ctx:
                files.list_import_source_paths(
                    files.ImportSourceListRequest(
                        folder_paths=[str(root)],
                        job_token="scan-cancel-token",
                    )
                )
            self.assertEqual(ctx.exception.status_code, 499)
            job = background_jobs.find_by_token("scan-cancel-token")
            self.assertEqual(job["status"], "cancelled")
        background_jobs.clear_jobs()

    def test_inspect_import_paths_uses_known_sizes_without_pre_job_stat_and_cancels(self):
        background_jobs.clear_jobs()
        inspected = import_inspection.FileInspection(
            path="C:/data/x.ndax",
            filename="x.ndax",
            size=4096,
            mtime_ns=1,
            ext="ndax",
            hash="hash",
            metadata={},
        )
        preview = {"staged_name": "x", "size": 4096, "filename": "x.ndax"}
        real_create_job = background_jobs.create_job
        stat_calls_before_create: list[bool] = []
        job_created = False

        def tracked_stat(self, *args, **kwargs):
            if not job_created:
                stat_calls_before_create.append(True)
            raise OSError("unexpected stat")

        def tracked_create_job(*args, **kwargs):
            nonlocal job_created
            job_created = True
            return real_create_job(*args, **kwargs)

        with patch.object(Path, "stat", tracked_stat), \
            patch.object(files.background_jobs, "create_job", side_effect=tracked_create_job), \
            patch.object(files.import_inspection, "build_identity_snapshot", return_value=Mock()), \
            patch.object(
                files.import_inspection,
                "inspect_files",
                return_value=[import_inspection.FileInspectionOutcome(path="C:/data/x.ndax", inspection=inspected, error=None)],
            ), \
            patch.object(files, "_inspect_import_path", return_value=preview):
            files.inspect_import_paths(
                files.ImportPathInspectRequest(
                    paths=["C:/data/x.ndax"],
                    job_token="known-size-test",
                    known_sizes={"C:/data/x.ndax": 4096},
                ),
                db=Mock(),
            )
        self.assertEqual(stat_calls_before_create, [])
        job = background_jobs.find_by_token("known-size-test")
        self.assertEqual(job["total_bytes"], 4096)

        with TemporaryDirectory() as tmp:
            first = Path(tmp) / "first.ndax"
            first.write_bytes(b"first")

            def cancel_during_inspect(*args, **kwargs):
                activity.cancel_background_job_by_token("inspect-cancel-test")
                raise import_inspection.ImportInspectionCancelled("cancelled")

            with patch.object(files.import_inspection, "build_identity_snapshot", return_value=Mock()), \
                patch.object(files.import_inspection, "inspect_files", side_effect=cancel_during_inspect):
                with self.assertRaises(HTTPException) as ctx:
                    files.inspect_import_paths(
                        files.ImportPathInspectRequest(
                            paths=[str(first)],
                            job_token="inspect-cancel-test",
                            known_sizes={str(first): 5},
                        ),
                        db=Mock(),
                    )
            self.assertEqual(ctx.exception.status_code, 499)
            cancelled_job = background_jobs.find_by_token("inspect-cancel-test")
            self.assertEqual(cancelled_job["status"], "cancelled")
        background_jobs.clear_jobs()

    def test_build_identity_snapshot_loads_scalar_columns_without_header_meta(self):
        from sqlalchemy import event

        db = self.make_session()
        cell = Cell(name="Scalar Cell")
        test_row = Test(cell=cell, name="internal")
        sf = SourceFile(
            hash="f" * 64,
            path="C:/data/scalar.ndax",
            filename="scalar.ndax",
            size=100,
            ext="ndax",
            barcode="BC-1",
            channel="CH-2",
            header_meta={"huge": "payload"},
        )
        db.add_all([test_row, sf])
        db.flush()
        db.add(TestFile(test_id=test_row.id, file_id=sf.id, position=0))
        db.commit()

        queries: list[str] = []

        def capture_sql(_conn, _cursor, statement, *_args):
            queries.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", capture_sql)
        try:
            snapshot = import_inspection.build_identity_snapshot(db)
        finally:
            event.remove(engine, "before_cursor_execute", capture_sql)

        self.assertTrue(any("FROM source_files" in q for q in queries))
        self.assertFalse(any("header_meta" in q for q in queries))
        exact = import_inspection.match_import(snapshot, "f" * 64, "other.ndax", {})
        self.assertEqual(exact["kind"], "exact_duplicate")
        soft = import_inspection.match_import(snapshot, "0" * 64, "scalar.ndax", {"barcode": "BC-1"})
        self.assertEqual(soft["kind"], "possible_update")
        db.close()

    def test_registration_job_failure_is_failed_and_rolls_back(self):
        background_jobs.clear_jobs()
        job_id = background_jobs.create_job(
            kind="import_register",
            title="Registering imported cells",
            description="Validating and registering Cells",
            total=1,
            token="register-test",
        )
        db = Mock()
        with patch.object(files, "SessionLocal", return_value=db), patch.object(
            files, "_create_imported_cells_impl", side_effect=RuntimeError("injected failure")
        ):
            files.run_import_registration_job(
                files.ImportCellsRequest(
                    cells=[files.ImportCellDraft(cell_name="Broken import", staged_name="x.ndax", filename="x.ndax")],
                    job_token="register-test",
                ),
                job_id,
            )
        job = background_jobs.find_by_token("register-test")
        self.assertEqual(job["kind"], "import_register")
        self.assertEqual(job["status"], "failed")
        self.assertIn("injected failure", job["error"])
        self.assertFalse(job.get("created_cell_ids"))
        db.rollback.assert_called_once()
        background_jobs.clear_jobs()

    def test_registration_publishes_only_new_cell_ids_before_cache_handoff(self):
        db = self.make_session()
        existing = Cell(name="Existing")
        db.add(Test(cell=existing, name="internal"))
        db.commit()
        job_id = background_jobs.create_job(kind="import_register", title="Import", description="", total=2)
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "A.mpr", Path(tmp) / "B.xlsx"]
            _write_importable_biologic_mpr(paths[0])
            _write_importable_neware_workbook(paths[1])
            request = files.ImportCellsRequest(cells=[
                files.ImportCellDraft(staged_name=p.name, source_path=str(p), filename=p.name, cell_name=p.stem)
                for p in paths
            ])
            def inspect_handoff(*args):
                job = background_jobs.get_job(job_id)
                self.assertTrue(job["registration_committed"])
                self.assertEqual(job["created_cell_ids"], [c.id for c in db.query(Cell).filter(
                    Cell.id != existing.id).order_by(Cell.id)])
                self.assertEqual(len(job["created_cell_ids"]), 2)
                return {}
            with patch.object(files, "start_import_cache_jobs", side_effect=inspect_handoff):
                files._create_imported_cells_impl(request, db, job_id=job_id)
        db.close()
        background_jobs.clear_jobs()

    def test_post_commit_registration_failure_cannot_unlock_duplicate_retry(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            database_path = Path(tmp) / "committed-import.db"
            engine = create_engine(
                f"sqlite:///{database_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            db = factory()
            request = files.ImportCellsRequest(
                cells=[files.ImportCellDraft(staged_name="x.mpr", filename="x.mpr", cell_name="Committed")],
                job_token="committed-failure-test",
            )
            submission = ImportSubmission(
                token=request.job_token,
                fingerprint="c" * 64,
                submitted_cells=1,
                submitted_sources=1,
                status="accepted",
            )
            db.add(submission)
            db.commit()
            job_id = background_jobs.create_job(
                kind="import_register",
                title="Registering imported cells",
                description="Validating and registering Cells",
                total=1,
                token=request.job_token,
                fingerprint="c" * 64,
            )
            submission.job_id = job_id
            db.commit()
            submission_id = submission.id
            db.close()

            def commit_then_fail(_request, worker_db, *, job_id, submission_id):
                worker_db.add(Cell(name="Committed despite finalization failure"))
                worker_db.get(ImportSubmission, submission_id).status = "committed"
                worker_db.commit()
                raise RuntimeError("post-commit bookkeeping failed")

            with patch.object(files, "SessionLocal", side_effect=factory), patch.object(
                files, "_create_imported_cells_impl", side_effect=commit_then_fail
            ):
                files.run_import_registration_job(request, job_id, submission_id)

            observer = factory()
            try:
                self.assertEqual(observer.query(Cell).count(), 1)
                stored = observer.get(ImportSubmission, submission_id)
                self.assertEqual(stored.status, "failed_committed")
                durable = files._import_submission_response(stored)
                self.assertEqual(durable["status"], "failed")
                self.assertTrue(durable["registration_committed"])
            finally:
                observer.close()
                engine.dispose()
        live_job = background_jobs.get_job(job_id)
        self.assertEqual(live_job["status"], "failed")
        self.assertTrue(live_job["registration_committed"])
        background_jobs.clear_jobs()

    def test_duplicate_cell_names_are_rejected_before_parsing_or_continuation_checks(self):
        db = self.make_session()
        request = files.ImportCellsRequest(
            cells=[
                files.ImportCellDraft(
                    cell_name=" Same Cell ", staged_name="first.ndax", filename="first.ndax"
                ),
                files.ImportCellDraft(
                    cell_name="Same Cell", staged_name="second.ndax", filename="second.ndax"
                ),
            ]
        )
        with patch.object(
            files.continuations,
            "validate_staged_keys",
            side_effect=AssertionError("continuation validation must not run"),
        ), patch.object(
            parsing,
            "compute_hash",
            side_effect=AssertionError("hashing must not run"),
        ):
            with self.assertRaises(files.HTTPException) as raised:
                files._create_imported_cells_impl(request, db)

        self.assertEqual(raised.exception.status_code, 409)
        detail = raised.exception.detail
        self.assertEqual(detail["code"], "duplicate_submitted_cell_names")
        self.assertEqual(detail["conflicts"][0]["name"], "Same Cell")
        self.assertEqual(
            detail["conflicts"][0]["filenames"], ["first.ndax", "second.ndax"]
        )
        self.assertEqual(
            detail["conflicts"][0]["staged_names"], ["first.ndax", "second.ndax"]
        )

    def test_existing_cell_name_conflict_is_structured_and_precedes_parsing(self):
        db = self.make_session()
        db.add(Cell(name="Already there"))
        db.commit()
        request = files.ImportCellsRequest(
            cells=[
                files.ImportCellDraft(
                    cell_name=" Already there ", staged_name="candidate.ndax", filename="candidate.ndax"
                )
            ]
        )
        with patch.object(
            files.continuations,
            "validate_staged_keys",
            side_effect=AssertionError("continuation validation must not run"),
        ):
            with self.assertRaises(files.HTTPException) as raised:
                files._create_imported_cells_impl(request, db)

        self.assertEqual(raised.exception.detail["code"], "cell_name_already_exists")
        conflict = raised.exception.detail["conflicts"][0]
        self.assertEqual(conflict["cell_name"], "Already there")
        self.assertEqual(conflict["filenames"], ["candidate.ndax"])
        self.assertEqual(conflict["staged_names"], ["candidate.ndax"])
        # Spec 129 J: the message names the staged file and the existing Cell.
        existing = db.query(Cell).filter(Cell.name == "Already there").one()
        self.assertEqual(conflict["cell_id"], existing.id)
        message = raised.exception.detail["message"]
        self.assertIn("candidate.ndax", message)
        self.assertIn('"Already there"', message)

    def test_existing_name_conflict_message_names_every_file_and_cell(self):
        db = self.make_session()
        for index in range(5):
            db.add(Cell(name=f"Cell {index}"))
        db.commit()
        request = files.ImportCellsRequest(
            cells=[
                files.ImportCellDraft(
                    cell_name=f"Cell {index}", staged_name=f"f{index}.ndax", filename=f"f{index}.ndax"
                )
                for index in range(5)
            ]
            + [files.ImportCellDraft(cell_name="Fresh", staged_name="fresh.ndax", filename="fresh.ndax")]
        )
        with self.assertRaises(files.HTTPException) as raised:
            files._validate_import_cell_names(request, db)
        detail = raised.exception.detail
        self.assertEqual([item["cell_name"] for item in detail["conflicts"]], [f"Cell {i}" for i in range(5)])
        self.assertIn('f0.ndax would become "Cell 0"', detail["message"])
        self.assertIn("and 2 more", detail["message"])
        self.assertNotIn("fresh.ndax", detail["message"])

    def test_duplicate_submitted_names_message_names_the_files(self):
        db = self.make_session()
        request = files.ImportCellsRequest(
            cells=[
                files.ImportCellDraft(cell_name="A", staged_name="a.ndax", filename="a.ndax"),
                files.ImportCellDraft(cell_name=" A ", staged_name="b.ndax", filename="b.ndax"),
            ],
        )
        with self.assertRaises(files.HTTPException) as raised:
            files._validate_import_cell_names(request, db)
        self.assertIn('a.ndax, b.ndax would all become "A"', raised.exception.detail["message"])

    def test_endpoint_rejects_duplicate_names_before_queueing_registration(self):
        db = self.make_session()
        background_jobs.clear_jobs()
        request = files.ImportCellsRequest(
            job_token="duplicate-before-queue",
            cells=[
                files.ImportCellDraft(cell_name="A", staged_name="a.ndax", filename="a.ndax"),
                files.ImportCellDraft(cell_name=" A ", staged_name="b.ndax", filename="b.ndax"),
            ],
        )
        with self.assertRaises(files.HTTPException) as raised:
            files._accept_imported_cells(request, db=db)

        self.assertEqual(raised.exception.detail["code"], "duplicate_submitted_cell_names")
        self.assertIsNone(background_jobs.find_by_token(request.job_token))
        self.assertEqual(db.query(ImportSubmission).count(), 0)
        background_jobs.clear_jobs()

    def test_integrity_error_is_translated_to_existing_name_conflict(self):
        db = self.make_session()
        db.add(Cell(name="Raced name"))
        db.commit()
        request = files.ImportCellsRequest(
            cells=[
                files.ImportCellDraft(
                    cell_name="Raced name", staged_name="raced.ndax", filename="raced.ndax"
                )
            ]
        )
        integrity_error = IntegrityError("INSERT", {}, RuntimeError("UNIQUE constraint failed"))
        with patch.object(files, "_create_imported_cells_impl_raw", side_effect=integrity_error):
            with self.assertRaises(files.HTTPException) as raised:
                files._create_imported_cells_impl(request, db)

        self.assertEqual(raised.exception.detail["code"], "cell_name_already_exists")
        self.assertNotIn("UNIQUE constraint", raised.exception.detail["message"])

    def test_registration_worker_setup_failure_marks_job_failed(self):
        background_jobs.clear_jobs()
        job_id = background_jobs.create_job(
            kind="import_register",
            title="Registering imported cells",
            description="Validating and registering Cells",
            total=1,
            token="setup-failure",
        )
        with patch.object(files, "SessionLocal", side_effect=RuntimeError("session unavailable")):
            files.run_import_registration_job(
                files.ImportCellsRequest(
                    cells=[files.ImportCellDraft(staged_name="x.ndax", filename="x.ndax", cell_name="Broken")],
                    job_token="setup-failure",
                ),
                job_id,
            )
        job = background_jobs.get_job(job_id)
        self.assertEqual(job["status"], "failed")
        self.assertIn("session unavailable", job["error"])
        background_jobs.clear_jobs()

    def test_cache_worker_setup_failure_marks_job_failed(self):
        background_jobs.clear_jobs()
        job_id = background_jobs.create_job(
            kind="import_cache",
            title="Preparing imported cells",
            description="Building cycling caches",
            total=1,
            items=[{"id": "x.ndax", "label": "x.ndax"}],
        )
        with patch.object(files, "SessionLocal", side_effect=RuntimeError("session unavailable")):
            files.run_import_cache_jobs(
                {"x.ndax": 1},
                [{"staged_name": "x.ndax", "hash": "hash", "path": "C:/data/x.ndax"}],
                job_id,
            )
        job = background_jobs.get_job(job_id)
        self.assertEqual(job["status"], "failed")
        self.assertIn("session unavailable", job["error"])
        # No database session was available, so the worker could not confirm
        # that the SourceFile was deleted. Preserve the worker error as a
        # failed/unclassified item rather than claiming the row is missing.
        self.assertEqual(job["items"][0]["status"], "failed")
        self.assertIn("session unavailable", job["items"][0]["error"])
        background_jobs.clear_jobs()

    def test_import_submission_returns_before_registration_worker_finishes(self):
        background_jobs.clear_jobs()
        request = files.ImportCellsRequest(
            cells=[files.ImportCellDraft(staged_name="x.ndax", filename="x.ndax", cell_name="Queued")],
            job_token="queued-import",
        )
        with patch.object(files, "run_import_registration_job") as worker:
            response = files.create_imported_cells(request)

        self.assertEqual(response["accepted"], True)
        self.assertEqual(response["submitted_cells"], 1)
        self.assertEqual(response["submitted_sources"], 1)
        self.assertEqual(response["status"], "running")
        worker.assert_called_once()
        self.assertEqual(background_jobs.find_by_token("queued-import")["status"], "running")
        background_jobs.clear_jobs()

    def test_import_submission_token_rejects_a_different_payload(self):
        background_jobs.clear_jobs()
        first = files.ImportCellsRequest(
            cells=[files.ImportCellDraft(staged_name="x.ndax", filename="x.ndax", cell_name="First")],
            job_token="single-use-token",
        )
        with patch.object(files, "run_import_registration_job"):
            files.create_imported_cells(first)

        changed = files.ImportCellsRequest(
            cells=[files.ImportCellDraft(staged_name="x.ndax", filename="x.ndax", cell_name="Changed")],
            job_token="single-use-token",
        )
        with self.assertRaises(files.HTTPException) as raised:
            files.create_imported_cells(changed)
        self.assertEqual(raised.exception.status_code, 409)
        background_jobs.clear_jobs()

    def test_durable_import_submission_is_idempotent_across_live_job_loss(self):
        background_jobs.clear_jobs()
        db = self.make_session()
        request = files.ImportCellsRequest(
            cells=[files.ImportCellDraft(staged_name="x.ndax", filename="x.ndax", cell_name="Durable")],
            job_token="durable-submission",
        )
        with patch.object(files, "run_import_registration_job") as worker:
            first = files._accept_imported_cells(request, db=db)
        original_job_id = first["job_id"]
        background_jobs.clear_jobs()

        second = files._accept_imported_cells(request, db=db)

        self.assertEqual(second["job_id"], original_job_id)
        self.assertEqual(second["status"], "accepted")
        self.assertEqual(db.query(ImportSubmission).count(), 1)
        worker.assert_called_once()
        background_jobs.clear_jobs()

    def test_real_registration_worker_commits_cells_before_cache_handoff(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database_path = root / "worker.db"
            engine = create_engine(
                f"sqlite:///{database_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            source_path = root / "cold.ndax"
            source_path.write_bytes(b"cold-cache-registration")
            request = files.ImportCellsRequest(
                cells=[files.ImportCellDraft(
                    staged_name="cold.ndax",
                    source_path=str(source_path),
                    filename="cold.ndax",
                    cell_name="Cold worker cell",
                )],
                job_token="real-worker-import",
            )
            request_db = factory()
            submission = ImportSubmission(
                token=request.job_token,
                fingerprint="b" * 64,
                job_id=1,
                submitted_cells=1,
                submitted_sources=1,
                status="accepted",
            )
            request_db.add(submission)
            request_db.commit()
            job_id = background_jobs.create_job(
                kind="import_register",
                title="Registering imported cells",
                description="Validating and registering Cells",
                total=1,
                token=request.job_token,
                fingerprint="b" * 64,
                items=[{"id": "0", "label": "cold.ndax"}],
            )
            submission.job_id = job_id
            request_db.commit()
            committed_counts = []

            def capture_cache_handoff(file_ids, jobs):
                self.assertFalse(background_jobs.get_job(job_id)["cache_handoff_complete"])
                observer = factory()
                try:
                    committed_counts.append(observer.query(Cell).count())
                finally:
                    observer.close()
                return {"queued": True, "count": len(jobs), "job_id": 99, "status": "running"}

            with patch.object(files, "SessionLocal", side_effect=factory), \
                patch.object(files, "start_import_cache_jobs", side_effect=capture_cache_handoff), \
                patch.object(files.parsing, "read_header_metadata", return_value={}):
                files.run_import_registration_job(request, job_id, submission.id)

            observer = factory()
            try:
                self.assertEqual(observer.query(Cell).count(), 1)
                self.assertEqual(observer.query(SourceFile).one().parse_status, "parsing")
                stored_submission = observer.get(ImportSubmission, submission.id)
                self.assertEqual(stored_submission.status, "completed")
            finally:
                observer.close()
            self.assertEqual(committed_counts, [1])
            self.assertEqual(background_jobs.get_job(job_id)["status"], "completed")
            self.assertTrue(background_jobs.get_job(job_id)["cache_handoff_complete"])
            self.assertEqual(background_jobs.get_job(job_id)["cache_job_id"], 99)
            request_db.close()
            engine.dispose()
        background_jobs.clear_jobs()

    def test_registration_commits_all_cells_before_blocked_cache_worker(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database_path = root / "atomic-import.db"
            engine = create_engine(
                f"sqlite:///{database_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            first = root / "first.ndax"
            second = root / "second.ndax"
            first.write_bytes(b"first-source")
            second.write_bytes(b"second-source")
            request = files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        staged_name=first.name,
                        source_path=str(first),
                        filename=first.name,
                        cell_name="First atomic cell",
                    ),
                    files.ImportCellDraft(
                        staged_name=second.name,
                        source_path=str(second),
                        filename=second.name,
                        cell_name="Second atomic cell",
                    ),
                ]
            )
            request_db = factory()
            prepared_jobs = []
            committed_snapshots = []

            def capture_cache_handoff(file_ids, jobs):
                prepared_jobs.extend(jobs)
                observer = factory()
                try:
                    committed_snapshots.append(
                        {
                            "cells": observer.query(Cell).count(),
                            "sources": [
                                (source.parse_status, source.capacity_summary_status)
                                for source in observer.query(SourceFile).order_by(SourceFile.id).all()
                            ],
                        }
                    )
                finally:
                    observer.close()
                return {"queued": True, "count": len(jobs), "job_id": 99, "status": "running"}

            with patch.object(files, "start_import_cache_jobs", side_effect=capture_cache_handoff), \
                patch.object(files.parsing, "read_header_metadata", return_value={}), \
                patch.object(files.cache, "build", side_effect=AssertionError("cache worker ran before commit")):
                result = files._create_imported_cells_impl(request, request_db)

            self.assertTrue(result["parsing_started"])
            self.assertEqual(len(prepared_jobs), 2)
            self.assertEqual(committed_snapshots, [{
                "cells": 2,
                "sources": [("parsing", "pending"), ("parsing", "pending")],
            }])

            cache_job_id = background_jobs.create_job(
                kind="import_cache",
                title="Preparing imported cells",
                description="Building cycling caches",
                total=len(prepared_jobs),
                items=[{"id": item["staged_name"], "label": item["staged_name"]} for item in prepared_jobs],
            )
            incremental_snapshots = []

            def fake_cache_builder(jobs, progress_callback=None, **_kwargs):
                results = {}
                for index, cache_job in enumerate(jobs):
                    result = {
                        "staged_name": cache_job["staged_name"],
                        "ok": index == 0,
                        "parser_version": parsing.PARSER_VERSION,
                        "rows": 12,
                        "cycles": 2,
                        "total_charge_capacity_mah": 3.0,
                        "total_discharge_capacity_mah": 2.5,
                        "max_discharge_capacity_mah": 2.5,
                    }
                    if not result["ok"]:
                        result["error"] = "blocked cache worker"
                    results[cache_job["staged_name"]] = result
                    if progress_callback:
                        progress_callback(cache_job, result)
                        observer = factory()
                        try:
                            incremental_snapshots.append([
                                (source.parse_status, source.capacity_summary_status)
                                for source in observer.query(SourceFile).order_by(SourceFile.id).all()
                            ])
                        finally:
                            observer.close()
                return results

            with patch.object(files, "SessionLocal", side_effect=factory), patch.object(
                files, "build_import_caches_parallel", side_effect=fake_cache_builder
            ):
                files.run_import_cache_jobs(
                    {item["staged_name"]: source_id for item, source_id in zip(
                        prepared_jobs,
                        [row[0] for row in request_db.query(TestFile.file_id).all()],
                    )},
                    prepared_jobs,
                    cache_job_id,
                )

            observer = factory()
            try:
                self.assertEqual(observer.query(Cell).count(), 2)
                final_sources = observer.query(SourceFile).order_by(SourceFile.id).all()
                self.assertEqual(final_sources[0].parse_status, "parsed")
                self.assertEqual(final_sources[1].parse_status, "error")
            finally:
                observer.close()
            self.assertEqual(incremental_snapshots[0], [("parsed", "ready"), ("parsing", "pending")])
            self.assertEqual(incremental_snapshots[1], [("parsed", "ready"), ("error", "error")])
            request_db.close()
            engine.dispose()
        background_jobs.clear_jobs()

    def test_committed_import_rejects_same_source_on_retry(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database_path = root / "duplicate-import.db"
            engine = create_engine(
                f"sqlite:///{database_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            source_path = root / "already-loaded.ndax"
            source_path.write_bytes(b"already-loaded-source")
            first_request = files.ImportCellsRequest(
                cells=[files.ImportCellDraft(
                    staged_name=source_path.name,
                    source_path=str(source_path),
                    filename=source_path.name,
                    cell_name="First loaded cell",
                )]
            )
            db = factory()
            try:
                with patch.object(files, "start_import_cache_jobs", return_value={"queued": False}), \
                    patch.object(files.parsing, "read_header_metadata", return_value={}):
                    files._create_imported_cells_impl(first_request, db)

                self.assertEqual(db.query(Cell).count(), 1)
                retry_request = files.ImportCellsRequest(
                    cells=[files.ImportCellDraft(
                        staged_name=source_path.name,
                        source_path=str(source_path),
                        filename=source_path.name,
                        cell_name="Retry loaded cell",
                    )]
                )
                with patch.object(files.parsing, "read_header_metadata", return_value={}):
                    with self.assertRaises(files.HTTPException) as raised:
                        files._create_imported_cells_impl(retry_request, db)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertIn("already registered", str(raised.exception.detail))
                self.assertEqual(db.query(Cell).count(), 1)
            finally:
                db.close()
                engine.dispose()
        background_jobs.clear_jobs()

    def test_registration_consumes_inspection_identity_and_server_header_cache_without_reopening_source(self):
        background_jobs.clear_jobs()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            database_path = root / "inspection-backed-import.db"
            engine = create_engine(
                f"sqlite:///{database_path.as_posix()}",
                connect_args={"check_same_thread": False},
            )
            copy_schema(engine, Base.metadata)
            factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            source_path = root / "inspection-backed.ndax"
            source_path.write_bytes(b"inspection-backed-source")
            source_stat = source_path.stat()
            inspected_hash = parsing.compute_hash(source_path)
            import_inspection.remember_header_metadata(
                inspected_hash,
                source_stat.st_size,
                source_stat.st_mtime_ns,
                {
                    "barcode": "INSPECTED-BARCODE",
                    "raw": {"Config.Barcode": "INSPECTED-BARCODE"},
                },
            )
            request = files.ImportCellsRequest(
                cells=[files.ImportCellDraft(
                    staged_name=source_path.name,
                    source_path=str(source_path),
                    filename=source_path.name,
                    inspection={
                        "hash": inspected_hash,
                        "size": source_stat.st_size,
                        "mtime_ns": str(source_stat.st_mtime_ns),
                    },
                    cell_name="Inspection-backed cell",
                )]
            )
            db = factory()
            try:
                with patch.object(files, "start_import_cache_jobs", return_value={"queued": False}), \
                    patch.object(files.parsing, "read_header_metadata", side_effect=AssertionError("header reopened")), \
                    patch.object(files.parsing, "compute_hash", wraps=parsing.compute_hash) as compute_hash:
                    files._create_imported_cells_impl(request, db)
                source = db.query(SourceFile).one()
                self.assertEqual(source.hash, inspected_hash)
                self.assertEqual(source.barcode, "INSPECTED-BARCODE")
                self.assertEqual(db.query(Cell).count(), 1)
                # The inspection receipt established identity; registration
                # performs only the final full fingerprint pass.
                self.assertEqual(compute_hash.call_count, 1)
            finally:
                db.close()
                engine.dispose()
        background_jobs.clear_jobs()

    def test_inspection_receipt_rejects_client_header_injection(self):
        with self.assertRaises(ValidationError):
            files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        staged_name="injected.ndax",
                        source_path="C:/data/injected.ndax",
                        filename="injected.ndax",
                        cell_name="Injected header",
                        inspection={
                            "hash": "a" * 64,
                            "size": 10,
                            "mtime_ns": 1,
                            "header_metadata": {"barcode": "not-server-owned"},
                        },
                    )
                ]
            )

    def test_final_import_fingerprint_pass_rejects_source_mutation(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mutated.ndax"
            path.write_bytes(b"before-registration")
            fingerprint = parsing.capture_source_fingerprint(path)
            prepared = {
                "source_path": path,
                "filename": path.name,
                "hash": fingerprint.hash,
                "size": fingerprint.size,
                "observed_mtime_ns": fingerprint.mtime_ns,
            }
            path.write_bytes(b"after-registration")
            with self.assertRaises(files.HTTPException) as raised:
                files._validate_prepared_source_fingerprints([prepared])

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "source_identity_unstable")

    def test_continuation_endpoint_rejects_source_mutated_in_commit_window(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_path = root / "old.ndax"
            old_path.write_bytes(b"old source")
            staged_path = root / "continued.ndax"
            staged_path.write_bytes(b"continued source")
            old_fingerprint = parsing.capture_source_fingerprint(old_path)
            staged_fingerprint = parsing.capture_source_fingerprint(staged_path)
            cell = Cell(name="Continuation identity")
            test = Test(cell=cell, name="Imported file")
            old_source = SourceFile(
                hash=old_fingerprint.hash,
                path=str(old_path),
                filename=old_path.name,
                size=old_fingerprint.size,
                ext="ndax",
                observed_size=old_fingerprint.size,
                observed_mtime_ns=old_fingerprint.mtime_ns,
                parse_status="parsed",
                parser_version=parsing.PARSER_VERSION,
                capacity_summary_status="ready",
            )
            db.add_all([cell, test, old_source])
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=old_source.id, position=0))
            db.commit()

            analysis = {
                "sources": [{
                    "kind": "staged",
                    "key": staged_path.name,
                    "hash": staged_fingerprint.hash,
                    "inspection_status": "ready",
                }],
                "findings": [],
                "inspection_complete": True,
                "can_submit": True,
            }
            request = files.AttachContinuationsRequest(
                sources=[files.ContinuationInspectSourceRequest(
                    staged_name=staged_path.name,
                    source_path=str(staged_path),
                    inspection={
                        "hash": staged_fingerprint.hash,
                        "size": staged_fingerprint.size,
                        "mtime_ns": str(staged_fingerprint.mtime_ns),
                    },
                )]
            )
            original_register = files._register_or_refresh_source_file

            def register_then_mutate(*args, **kwargs):
                result = original_register(*args, **kwargs)
                staged_path.write_bytes(b"mutated after registration")
                return result

            try:
                with patch.object(files, "_inspect_test_chain", return_value=analysis), \
                    patch.object(files.parsing, "read_header_metadata", return_value={}), \
                    patch.object(files, "_register_or_refresh_source_file", side_effect=register_then_mutate), \
                    patch.object(files, "start_import_cache_jobs") as start_cache, \
                    patch.object(files.parsing, "compute_hash", wraps=parsing.compute_hash) as compute_hash:
                    with self.assertRaises(files.HTTPException) as raised:
                        files.attach_continuations(test.id, request, db)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertIn("changed before commit", str(raised.exception.detail))
                start_cache.assert_not_called()
                self.assertEqual(compute_hash.call_count, 1)
                self.assertEqual(db.query(TestFile).count(), 1)
                self.assertIsNone(
                    db.query(SourceFile).filter(SourceFile.hash == staged_fingerprint.hash).one_or_none()
                )
            finally:
                db.close()

    def test_persisted_metadata_only_source_has_stable_no_parse_capability(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "metadata-only.mpr"
            path.write_bytes(b"metadata-only source")
            source = SourceFile(
                hash="m" * 64,
                path=str(path),
                filename=path.name,
                size=path.stat().st_size,
                ext="mpr",
                parse_status="metadata_only",
                parse_error="metadata-only warning",
                parser_version="bm:gcpl2:r1",
                capacity_summary_status="unavailable",
                header_meta={"capabilities": {"canonical_cycling": False}},
            )
            cell = Cell(name="Metadata-only cell")
            test = Test(cell=cell, name="Imported file")
            db.add_all([cell, test, source])
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
            db.commit()

            with patch.object(files.scanner, "parse_file") as parse_file:
                with self.assertRaises(files.HTTPException) as parse_error:
                    files.parse_file(source.id, db)
                with self.assertRaises(files.HTTPException) as preview_error:
                    files.preview_file(source.id, db=db)
            parse_file.assert_not_called()
            self.assertEqual(parse_error.exception.detail["code"], "canonical_cycling_unavailable")
            self.assertEqual(preview_error.exception.detail["status"], "metadata_only")

            with patch.object(scanner, "parse_file") as cell_parse:
                cycles = library.cell_cycles(cell.id, db)
            cell_parse.assert_not_called()
            self.assertEqual(cycles["capability"]["status"], "metadata_only")
            self.assertEqual(cycles["rows"], [])
        db.close()

    def test_continuation_proposal_reuses_inspection_receipt_without_rehashing(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt.ndax"
            path.write_bytes(b"continuation receipt")
            fingerprint = parsing.capture_source_fingerprint(path)
            request = files.ContinuationInspectSourceRequest(
                staged_name=path.name,
                source_path=str(path),
                inspection={
                    "hash": fingerprint.hash,
                    "size": fingerprint.size,
                    "mtime_ns": str(fingerprint.mtime_ns),
                },
            )
            with patch.object(files.parsing, "compute_hash", side_effect=AssertionError("rehash")), \
                patch.object(files.parsing, "read_header_metadata", return_value={}), \
                patch.object(files.continuations, "enrich_source_timing", side_effect=lambda source, **_: source):
                source = files._continuation_staged_source(
                    request,
                    db,
                    existing_test_id=None,
                    input_order=0,
                )
        self.assertEqual(source["hash"], fingerprint.hash)
        self.assertEqual(source["inspection_status"], "pending")
        db.close()

    def test_metadata_only_continuation_requires_ack_and_queues_no_cache_job(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_path = root / "old.mpr"
            old_path.write_bytes(b"old metadata-only source")
            staged_path = root / "continued.mpr"
            staged_path.write_bytes(b"continued metadata-only source")
            old_fingerprint = parsing.capture_source_fingerprint(old_path)
            staged_fingerprint = parsing.capture_source_fingerprint(staged_path)
            metadata = {
                "raw": {"capabilities": {"canonical_cycling": False}},
                "capabilities": {"canonical_cycling": False},
                "protocol_warnings": ["Canonical cycling rows are unavailable."],
            }
            cell = Cell(name="Metadata-only continuation")
            test = Test(cell=cell, name="Imported file")
            old_source = SourceFile(
                hash=old_fingerprint.hash,
                path=str(old_path),
                filename=old_path.name,
                size=old_fingerprint.size,
                ext="mpr",
                observed_size=old_fingerprint.size,
                observed_mtime_ns=old_fingerprint.mtime_ns,
                parse_status="metadata_only",
                parse_error="Canonical cycling rows are unavailable.",
                parser_version="bm:gcpl2:r1",
                capacity_summary_status="unavailable",
                header_meta=metadata["raw"],
            )
            db.add_all([cell, test, old_source])
            db.flush()
            db.add(TestFile(test_id=test.id, file_id=old_source.id, position=0))
            db.commit()
            source_request = files.ContinuationInspectSourceRequest(
                staged_name=staged_path.name,
                source_path=str(staged_path),
                inspection={
                    "hash": staged_fingerprint.hash,
                    "size": staged_fingerprint.size,
                    "mtime_ns": str(staged_fingerprint.mtime_ns),
                },
                allow_metadata_only=True,
            )
            with patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.continuations, "_maybe_schedule_cache_build") as schedule:
                proposal = files._inspect_test_chain(db, test, [source_request])
            self.assertTrue(proposal["inspection_complete"])
            self.assertTrue(proposal["can_submit"])
            finding_ids = [
                finding["id"]
                for finding in proposal["findings"]
                if finding["code"] == "metadata_only_source"
            ]
            self.assertEqual(len(finding_ids), 2)
            schedule.assert_not_called()
            request = files.AttachContinuationsRequest(
                sources=[source_request],
            )
            with patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.continuations, "_maybe_schedule_cache_build") as schedule, \
                patch.object(files, "start_import_cache_jobs") as start_cache:
                result = files.attach_continuations(test.id, request, db)
            schedule.assert_not_called()
            start_cache.assert_called_once()
            self.assertEqual(start_cache.call_args.args[1], [])
            self.assertEqual(result["cache_jobs"]["parsing_started"], False)
            self.assertEqual(db.query(TestFile).count(), 2)
        db.close()

    def test_initial_continued_import_includes_single_direction_mpr_cache_job(self):
        """A canonical single-direction MPR follows the normal cache path."""
        background_jobs.clear_jobs()
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            neware_path = root / "part-01.ndax"
            neware_path.write_bytes(b"neware-shaped continuation source")
            mpr_path = root / "part-02.mpr"
            _write_importable_biologic_mpr(mpr_path)

            neware_metadata = {
                "raw": {"Protocol": "continued-neware"},
                "source_format": "Neware binary",
                "start_time": "2026-01-01T00:00:00+00:00",
                "device_info": "Neware",
                "channel": "1-1",
                "nominal_capacity_mah": 1.0,
                "active_mass_mg": 1.0,
            }
            original_read_header = parsing.read_header_metadata

            def metadata_for(path):
                if Path(path).suffix.casefold() == ".mpr":
                    return original_read_header(path)
                return neware_metadata

            def ready_non_mpr(source, *, source_path=None):
                if source.get("metadata_only"):
                    source["inspection_status"] = "ready"
                    source["cache_build_status"] = "unavailable"
                    return source
                source.update(
                    {
                        "inspection_status": "ready",
                        "cache_build_status": "ready",
                        "local_cycle_start": 1,
                        "local_cycle_end": 1,
                        "local_cycle_count": 1,
                        "first_record_timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc),
                        "end_timestamp": datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
                        "end_time": "2026-01-01T00:01:00+00:00",
                    }
                )
                return source

            draft = files.ImportCellDraft(
                cell_name="Initial continued MPR cell",
                sources=[
                    files.ImportSourceDraft(
                        staged_name=neware_path.name,
                        source_path=str(neware_path),
                        filename=neware_path.name,
                    ),
                    files.ImportSourceDraft(
                        staged_name=mpr_path.name,
                        source_path=str(mpr_path),
                        filename=mpr_path.name,
                    ),
                ],
            )
            request = files.ImportCellsRequest(cells=[draft])

            with patch.object(files.parsing, "read_header_metadata", side_effect=metadata_for), \
                patch.object(files.continuations, "enrich_source_timing", side_effect=ready_non_mpr):
                analysis = files._inspect_cell_draft_chain(draft, db)
            self.assertFalse(
                any(
                    finding["code"] == "metadata_only_source"
                    for finding in analysis["findings"]
                )
            )
            with patch.object(files.parsing, "read_header_metadata", side_effect=metadata_for), \
                patch.object(files.continuations, "enrich_source_timing", side_effect=ready_non_mpr), \
                patch.object(files, "start_import_cache_jobs", return_value={}) as start_cache:
                result = files._create_imported_cells_impl(request, db)

            self.assertEqual(len(result["created"]), 1)
            self.assertEqual(db.query(Cell).count(), 1)
            test = db.query(Test).one()
            links = sorted(test.file_links, key=lambda link: link.position)
            self.assertEqual([link.file.ext for link in links], ["ndax", "mpr"])
            self.assertEqual(links[1].file.parse_status, "parsing")
            self.assertFalse(links[1].file.header_meta["capabilities"]["metadata_only"])
            jobs = start_cache.call_args.args[1]
            self.assertEqual(
                [job["staged_name"] for job in jobs],
                [neware_path.name, mpr_path.name],
            )
        db.close()
        background_jobs.clear_jobs()

    def test_stale_import_cache_success_and_failure_do_not_mutate_new_source_identity(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            rows = []
            old_results = {}
            for index, ok in enumerate((True, False)):
                path = Path(tmp) / f"stale-{index}.ndax"
                path.write_bytes(f"old-{index}".encode())
                old = parsing.capture_source_fingerprint(path)
                source = SourceFile(
                    hash=old.hash,
                    path=str(path),
                    filename=path.name,
                    size=old.size,
                    ext="ndax",
                    observed_size=old.size,
                    observed_mtime_ns=old.mtime_ns,
                    parse_status="parsing",
                    capacity_summary_status="pending",
                    parse_error=None,
                )
                db.add(source)
                db.flush()
                rows.append(source)
                old_results[path.name] = {
                    "source_path": str(path),
                    "source_hash": old.hash,
                    "source_fingerprint": {
                        "hash": old.hash,
                        "size": old.size,
                        "mtime_ns": old.mtime_ns,
                    },
                    "ok": ok,
                    "parser_version": "old-parser",
                    "rows": 10,
                    "cycles": 2,
                    "error": "old worker failure" if not ok else None,
                }
            db.commit()

            for index, source in enumerate(rows):
                path = Path(source.path)
                path.write_bytes(f"new-{index}".encode())
                current = parsing.capture_source_fingerprint(path)
                source.hash = current.hash
                source.size = current.size
                source.observed_size = current.size
                source.observed_mtime_ns = current.mtime_ns
                source.parse_status = "parsing"
                source.parse_error = "keep current state"
                source.capacity_summary_status = "pending"
            db.commit()

            dispositions = files.apply_import_cache_results(
                db,
                {source.filename: source.id for source in rows},
                old_results,
            )
            self.assertEqual(dispositions, {"stale-0.ndax": "stale", "stale-1.ndax": "stale"})
            for source in rows:
                db.refresh(source)
                self.assertEqual(source.parse_status, "parsing")
                self.assertEqual(source.parse_error, "keep current state")
                self.assertEqual(source.capacity_summary_status, "pending")
        db.close()

    def test_inspection_response_does_not_ship_the_parsed_header(self):
        """~56 KB per file to the browser and back is ~58 MB each way at 1,000
        files. Inspection already stored the header server-side."""
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "inspect.ndax"
            path.write_bytes(b"inspection-payload-content")
            with patch.object(files.parsing, "compute_hash", return_value="c" * 64), \
                patch.object(
                    files.parsing,
                    "read_header_metadata",
                    return_value={"barcode": "B1", "raw": {f"F{n}": "v" for n in range(200)}},
                ):
                payload = files._inspect_import_path(path, db, staged_name="inspect.ndax")

        self.assertNotIn("header_metadata", payload["inspection"])
        self.assertEqual(
            sorted(payload["inspection"]), ["hash", "mtime_ns", "size"]
        )
        # The curated display fields the modal actually shows still travel.
        self.assertEqual(payload["barcode"], "B1")

    def test_registration_reads_the_header_from_the_inspection_cache(self):
        """With no header in the payload, registration must not reopen the file."""
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cached.ndax"
            path.write_bytes(b"cached-header-content")
            stat = path.stat()
            file_hash = parsing.compute_hash(path)
            import_inspection.remember_header_metadata(
                file_hash,
                stat.st_size,
                stat.st_mtime_ns,
                {"barcode": "FROM-CACHE", "raw": {"Config.Barcode": "FROM-CACHE"}},
            )
            request = files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        staged_name=path.name,
                        source_path=str(path),
                        filename=path.name,
                        cell_name="Cache-backed cell",
                        inspection={
                            "hash": file_hash,
                            "size": stat.st_size,
                            "mtime_ns": str(stat.st_mtime_ns),
                        },
                    )
                ]
            )
            with patch.object(files, "start_import_cache_jobs", return_value={"queued": False}), \
                patch.object(files.parsing, "read_header_metadata", side_effect=AssertionError("header reopened")):
                files._create_imported_cells_impl(request, db)

            source = db.query(SourceFile).one()
            self.assertEqual(source.barcode, "FROM-CACHE")
            self.assertEqual(source.header_meta, {"Config.Barcode": "FROM-CACHE"})
        background_jobs.clear_jobs()

    def test_registration_rereads_the_header_when_the_cache_evicted_it(self):
        """A batch larger than the header cache arrives with its earliest
        entries gone. Registration must still succeed by reopening the file."""
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "evicted.ndax"
            path.write_bytes(b"evicted-header-content")
            stat = path.stat()
            file_hash = parsing.compute_hash(path)
            import_inspection._header_cache.clear()
            request = files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        staged_name=path.name,
                        source_path=str(path),
                        filename=path.name,
                        cell_name="Evicted-header cell",
                        inspection={
                            "hash": file_hash,
                            "size": stat.st_size,
                            "mtime_ns": str(stat.st_mtime_ns),
                        },
                    )
                ]
            )
            with patch.object(files, "start_import_cache_jobs", return_value={"queued": False}), \
                patch.object(
                    files.parsing, "read_header_metadata", return_value={"barcode": "REREAD"}
                ) as read_header:
                files._create_imported_cells_impl(request, db)

            # The bytes are never rehashed — only the header is reopened.
            read_header.assert_called_once()
            self.assertEqual(db.query(SourceFile).one().barcode, "REREAD")
        background_jobs.clear_jobs()

    def test_source_listing_keeps_same_named_roots_distinguishable(self):
        with TemporaryDirectory() as tmp:
            outer = Path(tmp)
            first = outer / "one" / "batch"
            second = outer / "two" / "batch"
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            (first / "a.ndax").write_bytes(b"a")
            (second / "b.ndax").write_bytes(b"b")

            result = files.list_import_sources([], [str(first), str(second)])

        roots = [item["selection_root"] for item in result["files"]]
        self.assertEqual([root["label"] for root in roots], ["batch", "batch"])
        self.assertNotEqual(roots[0]["path"], roots[1]["path"])

    def test_import_directory_browser_lists_candidate_files_by_suffix(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nested").mkdir()
            (root / "cell.ndax").write_bytes(b"cell")
            (root / "export.xlsx").write_bytes(b"export")
            (root / "older.nda").write_bytes(b"older")
            (root / "notes.csv").write_text("ignore", encoding="ascii")

            result = files.browse_import_directory(str(root))

        self.assertEqual(result["current_path"], str(root.resolve()))
        self.assertEqual(
            [(entry["name"], entry["kind"]) for entry in result["entries"]],
            [
                ("nested", "folder"),
                ("cell.ndax", "file"),
                ("export.xlsx", "file"),
                ("notes.csv", "file"),
                ("older.nda", "file"),
            ],
        )
        self.assertEqual(result["parent_path"], str(root.resolve().parent))

    def test_reimport_retained_source_after_cell_deletion(self):
        self.enterContext(patch.object(files, "start_import_cache_jobs", return_value={}))
        with TemporaryDirectory() as tmp, self.make_session() as db:
            path = Path(tmp).resolve() / "run.mpr"
            _write_importable_biologic_mpr(path)
            source_paths = [str(path)]
            hint_request = files.ImportHeaderHintsRequest(paths=source_paths)
            def import_request(name):
                return files.ImportCellsRequest(cells=[files.ImportCellDraft(
                    staged_name=path.name, source_path=str(path), filename=path.name, cell_name=name,
                )])

            files._create_imported_cells_impl(import_request("Original"), db)
            original = db.query(SourceFile).one()
            original_id = original.id
            original.location_status = "offline"
            db.commit()
            db.expunge_all()
            deleted = library.delete_cell_from_library(db, db.query(Cell).one())
            db.commit()
            self.assertEqual(deleted["preserved_source_file_ids"], [original_id])
            db.expire_all()

            self.assertFalse(files.inspect_import_header_hints(hint_request, db)["files"][0]["registered"])
            scan = files.list_import_sources([], [tmp], db=db, screen_sources=True)
            self.assertEqual([row["path"] for row in scan["files"]], source_paths)
            inspected = files.inspect_import_paths(files.ImportPathInspectRequest(paths=source_paths), db)
            self.assertFalse(inspected["files"][0]["import_match"]["registered"])

            copy = path.with_name("copy.mpr")
            shutil.copyfile(path, copy)
            repeated = import_request("First copy")
            repeated.cells.append(files.ImportCellDraft(
                staged_name=copy.name, source_path=str(copy), filename=copy.name, cell_name="Second copy",
            ))
            with self.assertRaises(HTTPException) as duplicate:
                files._create_imported_cells_impl(repeated, db)
            self.assertEqual(duplicate.exception.detail["code"], "duplicate_submitted_source")
            self.assertEqual(db.query(Cell).count(), 0)
            files._create_imported_cells_impl(import_request("Recovered"), db)
            self.assertEqual(db.query(SourceFile).one().id, original_id)
            self.assertEqual(db.query(TestFile).one().file_id, original_id)
            hint, = files.inspect_import_header_hints(hint_request, db)["files"]
            self.assertTrue(hint["registered"])
            self.assertEqual(hint["cells"], [{"id": db.query(Cell).one().id, "name": "Recovered"}])
            self.assertEqual(files.list_import_sources(source_paths, [], db=db, screen_sources=True)["skipped"]["registered"], 1)

    def test_long_source_paths_survive_browsing_screening_inspection_and_registration(self):
        from app.services.source_paths import display_source_path, source_io_path

        with TemporaryDirectory() as tmp, self.make_session() as db:
            root = Path(tmp).resolve()
            folder = root / ("experiment-" * 9) / ("relaunch-" * 10) / ("channel-" * 10)
            io_folder = source_io_path(folder)
            io_folder.mkdir(parents=True)
            try:
                good = folder / "cell.mpr"
                peis = folder / "impedance.mpr"
                loop = folder / "loop.txt"
                _write_importable_biologic_mpr(source_io_path(good))
                write_gcpl_mpr(source_io_path(peis), [{}], settings_payload=b"\x1d")
                source_io_path(loop).write_text("Number of loops : 1\n")
                listing = files.browse_import_directory(str(folder))
                paths = [row["path"] for row in listing["entries"]]
                self.assertEqual(listing["current_path"], str(folder))
                self.assertCountEqual(paths, [str(good), str(peis), str(loop)])
                hints = files.inspect_import_header_hints(files.ImportHeaderHintsRequest(paths=paths), db)["files"]
                self.assertEqual({h["path"]: h["compatible"] for h in hints},
                                 {str(good): True, str(peis): False, str(loop): False})
                self.assertTrue(next(h for h in hints if h["path"] == str(peis))["permissive_error"])
                scan = files.list_import_sources([str(good)], [str(folder)], screen_sources=True)
                self.assertEqual([row["path"] for row in scan["files"]], [str(good)])
                reviewed = files.inspect_import_paths(files.ImportPathInspectRequest(
                    paths=[str(good)], read_mode="permissive"), db)
                self.assertEqual(reviewed["failures"], [])
                source, = reviewed["files"]
                self.assertEqual(source["source_path"], str(good))
                draft = files.ImportCellDraft(cell_name="Long source", staged_name=source["staged_name"],
                                             source_path=str(good), filename=good.name, read_mode="permissive")
                files._create_imported_cells_impl(files.ImportCellsRequest(cells=[draft]), db)
                registered = db.query(SourceFile).one()
                self.assertEqual(display_source_path(registered.path), str(good))
                self.assertEqual(parsing.compute_hash(registered.path), source["hash"])
                repeated = files.list_import_sources([str(good)], [], db=db, screen_sources=True)
                self.assertEqual(repeated["skipped"]["registered"], 1)
            finally:
                remove_tree(io_folder)

    @unittest.skipUnless(os.name == "nt", "Windows path namespaces")
    def test_extended_unc_source_path_round_trips_without_accessing_share(self):
        from app.services.source_paths import display_source_path, source_io_path

        folder = Path(r"\\server\share") / ("x" * 120) / ("y" * 120)
        filename = folder / "recording.mpr"
        native = source_io_path(filename)
        self.assertTrue(str(native).startswith("\\\\?\\UNC\\server\\share\\"))
        self.assertEqual(source_io_path(native), native)
        self.assertEqual(display_source_path(native), str(filename))

    def test_import_directory_browser_avoids_per_entry_resolve_and_handles_missing_and_file_paths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx in range(15):
                (root / f"folder_{idx:02d}").mkdir()
                (root / f"cell_{idx:02d}.ndax").write_bytes(b"cell")
            regular_file = root / "single.ndax"
            regular_file.write_bytes(b"single")

            resolved_targets: list[str] = []
            original_resolve = Path.resolve

            def tracking_resolve(self_path, *args, **kwargs):
                resolved_targets.append(str(self_path))
                return original_resolve(self_path, *args, **kwargs)

            with patch.object(Path, "resolve", tracking_resolve):
                result = files.browse_import_directory(str(root))

            self.assertEqual(len(result["entries"]), 31)
            root_str = str(root.resolve())
            self.assertFalse(
                any(
                    target.startswith(root_str) and target != root_str and target != str(root)
                    for target in resolved_targets
                )
            )

            with self.assertRaises(HTTPException) as missing_exc:
                files.browse_import_directory(str(root / "does-not-exist"))
            self.assertEqual(missing_exc.exception.status_code, 404)

            with self.assertRaises(HTTPException) as file_exc:
                files.browse_import_directory(str(regular_file))
            self.assertEqual(file_exc.exception.status_code, 400)

    def test_remembered_folder_that_hangs_opens_the_default_folder_within_the_bound(self):
        # Spec 129 D: a stat on an unreachable UNC path blocks for about 40 s.
        db = self.make_session()
        release = threading.Event()
        self.addCleanup(release.set)
        unreachable = r"\\10.255.255.1\cycler-data\exports"

        def hanging_state(_path):
            release.wait(30)
            return None

        with TemporaryDirectory() as tmp, \
             patch.object(files, "_remembered_folder_state", hanging_state), \
             patch.object(files, "REMEMBERED_FOLDER_PROBE_SECONDS", 0.2), \
             patch.object(files, "_default_import_directory", return_value=Path(tmp)):
            started = time.monotonic()
            result = files.browse_import_source_paths(
                files.ImportBrowseRequest(path=unreachable, remembered=True), db
            )
            elapsed = time.monotonic() - started
            current = Path(result["current_path"])
            self.assertEqual(current, Path(tmp).resolve())
        self.assertLess(elapsed, 5)
        self.assertEqual(result["unreachable_path"], unreachable)
        self.assertEqual(result["unreachable_reason"], "timeout")
        self.assertIn("quick_access", result)

    def test_stuck_probes_never_delay_another_folder_and_share_one_thread_per_folder(self):
        # A Retry on an unreachable share must not make the next, local folder
        # wait behind the stuck probes and time out.
        release = threading.Event()
        self.addCleanup(release.set)
        calls = []
        real_state = files._remembered_folder_state

        def state(path):
            calls.append(path)
            if path.startswith("\\\\"):
                release.wait(30)
                return "unreachable"
            return real_state(path)

        share = r"\\10.255.255.1\cycler-data\exports"
        with TemporaryDirectory() as tmp, patch.object(files, "_remembered_folder_state", state):
            for _ in range(3):
                self.assertEqual(files.probe_remembered_import_folder(share, timeout=0.1), "timeout")
            self.assertEqual(files.probe_remembered_import_folder(r"\\other\share", timeout=0.1), "timeout")
            started = time.monotonic()
            self.assertIsNone(files.probe_remembered_import_folder(tmp, timeout=2))
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual(files.probe_remembered_import_folder(str(Path(tmp) / "gone"), timeout=2), "missing")
        # The share was probed once although it was asked for three times.
        self.assertEqual(calls.count(share), 1)
        release.set()

    def test_remembered_folder_probe_reports_missing_and_passes_reachable_folders(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp, \
             patch.object(files, "_default_import_directory", return_value=Path(tmp)):
            folder = Path(tmp) / "runs"
            folder.mkdir()
            (folder / "a.ndax").write_bytes(b"cell")
            reached = files.browse_import_source_paths(
                files.ImportBrowseRequest(path=str(folder), remembered=True), db
            )
            self.assertNotIn("unreachable_path", reached)
            self.assertEqual([entry["name"] for entry in reached["entries"]], ["a.ndax"])

            gone = files.browse_import_source_paths(
                files.ImportBrowseRequest(path=str(Path(tmp) / "gone"), remembered=True), db
            )
            self.assertEqual(gone["unreachable_reason"], "missing")
            self.assertEqual(Path(gone["current_path"]), Path(tmp).resolve())

            # A folder the user asks for explicitly is never swapped for the default.
            with self.assertRaises(HTTPException) as missing:
                files.browse_import_source_paths(
                    files.ImportBrowseRequest(path=str(Path(tmp) / "gone")), db
                )
            self.assertEqual(missing.exception.status_code, 404)

    def test_remembered_folder_state_tells_unreachable_from_missing(self):
        # A share that fails fast is unreachable, not gone; a file is not a folder.
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.ndax").write_bytes(b"cell")
            self.assertIsNone(files._remembered_folder_state(str(folder)))
            self.assertEqual(files._remembered_folder_state(str(folder / "gone")), "missing")
            self.assertEqual(files._remembered_folder_state(str(folder / "a.ndax")), "not_a_folder")
            # Windows raises these network errors as FileNotFoundError.
            for winerror in (53, 67):
                refused = OSError(0, "The network path was not found", None, winerror)
                self.assertIsInstance(refused, FileNotFoundError)
                with patch.object(files.os, "stat", side_effect=refused):
                    self.assertEqual(files._remembered_folder_state(r"\\nas\share\runs"), "unreachable")
            # A cached failed host answers "path not found" (winerror 3) at once.
            cached = OSError(0, "The system cannot find the path specified", None, 3)
            with patch.object(files.os, "stat", side_effect=cached):
                self.assertEqual(files._remembered_folder_state(r"\\nas\share\runs"), "unreachable")
            with patch.object(files.os, "stat", side_effect=PermissionError(13, "Access is denied")):
                self.assertEqual(files._remembered_folder_state(str(folder)), "unreachable")

    def test_quick_access_skips_network_probes_and_exposes_roots_and_default_path(self):
        unc_path = Path(r"\\offline-nas\cycler-share\data")
        with patch.object(Path, "is_dir", side_effect=AssertionError("is_dir probed network path")), \
             patch("os.access", side_effect=AssertionError("os.access probed network path")):
            entry = files._quick_access_entry(unc_path, "data", "recent")
        self.assertTrue(entry["available"])
        self.assertEqual(entry["path"], str(unc_path))

        with patch("os.name", "nt"), \
             patch.object(files, "_windows_logical_drive_letters", return_value=["C", "Z"]), \
             patch.object(files, "_windows_drive_type", side_effect=lambda root: 4 if root.startswith("Z:") else 3), \
             patch.object(Path, "exists", side_effect=AssertionError("exists probed remote drive")), \
             patch.object(Path, "home", return_value=Path(tempfile.gettempdir())):
            roots = files.import_browse_roots()
        self.assertIn({"path": "Z:\\", "name": "Z:"}, roots)
        self.assertIn({"path": "C:\\", "name": "C:"}, roots)

        db = self.make_session()
        try:
            payload = files.get_import_quick_access(db=db)
        finally:
            db.close()
        self.assertIn("items", payload)
        self.assertIn("roots", payload)
        self.assertIn("default_path", payload)
        self.assertTrue(payload["default_path"])

    def test_quick_access_pins_and_recent_folders_are_persistent(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            files.remember_import_folder(db, folder)
            files.update_import_pinned_folders(
                files.ImportPinnedFoldersRequest(paths=[str(folder)]),
                db=db,
            )
            items = files.import_quick_access(db)

        match = next(item for item in items if item["path"] == str(folder))
        self.assertTrue(match["pinned"])

    def test_browsing_nested_folders_and_refreshing_does_not_change_recents(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            inner = root / "outer" / "inner"
            inner.mkdir(parents=True)
            for path in (root, inner.parent, inner, inner, root):
                files.browse_import_directory(str(path), db=db)
            self.assertEqual(files._path_setting(db, files.IMPORT_RECENT_FOLDERS_KEY), [])
            files.remember_import_folder(db, inner)
            files.browse_import_directory(str(root), db=db)
            db.expire_all()
            self.assertEqual(files._path_setting(db, files.IMPORT_RECENT_FOLDERS_KEY), [str(inner)])
        db.close()

    def test_recent_import_folders_are_bounded_deduplicated_and_rollback_with_registration(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / str(i) for i in range(12)]
            files._remember_import_folders(db, [*paths, paths[-1]])
            db.commit()
            expected = [str(p) for p in reversed(paths[-8:])]
            self.assertEqual(files._path_setting(db, files.IMPORT_RECENT_FOLDERS_KEY), expected)
            files._remember_import_folders(db, [paths[0]])
            db.flush()
            db.rollback()
            self.assertEqual(files._path_setting(db, files.IMPORT_RECENT_FOLDERS_KEY), expected)
        db.close()

    def test_staged_path_rejects_directory_escape(self):
        with self.assertRaises(ValueError):
            files.resolve_import_staged_path("../outside.ndax")

    def test_source_path_takes_precedence_over_staged_import_path(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "example.ndax"
            source.write_bytes(b"example")
            resolved = files.resolve_import_source_path(
                "missing-staged-file.ndax",
                str(source),
            )

            self.assertEqual(resolved, source.resolve())

    def test_capacity_preview_uses_cycle_capacity_points(self):
        cycles = pd.DataFrame(
            {
                "cycle": [1, 2, 3],
                "discharge_capacity_mah": [1.2, None, 1.4],
                "charge_capacity_mah": [1.3, 1.35, 1.45],
            }
        )

        preview = files.capacity_preview_from_cycles(cycles)

        self.assertEqual(
            preview,
            {
                "x": [1, 3],
                "y": [1.2, 1.4],
                "quantity": "discharge_capacity_mah",
                "label": "Discharge capacity (mAh)",
            },
        )

    def test_capacity_efficiency_preview_preserves_global_extrema_when_downsampled(self):
        cycles = pd.DataFrame(
            {
                "cycle": list(range(1, 11)),
                "coulombic_efficiency_pct": [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 101.0],
            }
        )

        preview = files.capacity_efficiency_preview_from_cycles(cycles, max_points=3)

        self.assertEqual(preview["x"][0], 1)
        self.assertEqual(preview["x"][-1], 10)
        self.assertIn(101.0, preview["y"])
        self.assertIn(92.0, preview["y"])

    def test_continuation_preview_stitches_ordered_segments_with_source_parser_identities(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "part-a.ndax"
            second = root / "part-b.ndax"
            first.write_bytes(b"first continuation source")
            second.write_bytes(b"second continuation source")
            request = _continuation_preview_request(
                [first, second],
                order=[second.name, first.name],
            )
            fingerprints = {
                path.name: parsing.capture_source_fingerprint(path).hash
                for path in (first, second)
            }
            frames = {
                (fingerprints[first.name], "parser-a"): pd.DataFrame(
                    {
                        "cycle": [1, 3, 7],
                        "discharge_capacity_mah": [1.2, 1.1, 1.0],
                        "coulombic_efficiency_pct": [100.0, 98.0, 96.0],
                    }
                ),
                (fingerprints[second.name], "parser-b"): pd.DataFrame(
                    {
                        "cycle": [2, 4],
                        "discharge_capacity_mah": [2.2, 2.1],
                        "coulombic_efficiency_pct": [101.0, 99.0],
                    }
                ),
            }
            parser_calls = []
            cache_load_calls = []

            def parser_for(path):
                parser_calls.append(Path(path).name)
                return "parser-a" if Path(path).name == first.name else "parser-b"

            def load_cycles(file_hash, parser_version, calc_version):
                cache_load_calls.append((file_hash, parser_version, calc_version))
                return frames[(file_hash, parser_version)]

            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", side_effect=parser_for), \
                patch.object(files.cache, "has_cycles", return_value=True), \
                patch.object(files.cache, "load_cycles", side_effect=load_cycles):
                response = files.preview_continuation_sources(request)
                filtered_response = files.preview_continuation_sources(
                    files.ContinuationPreviewRequest(
                        sources=request.sources,
                        proposed_order=request.proposed_order,
                        quantity=request.quantity,
                        interpretation=request.interpretation,
                        cycle_start=3,
                        cycle_end=4,
                    )
                )

        self.assertEqual([segment["source_key"] for segment in response["segments"]], [second.name, first.name])
        self.assertEqual(response["quantity"], "discharge_capacity_mah")
        self.assertEqual(response["cycle_count"], 5)
        self.assertEqual(response["segments"][0]["x"], [1, 2])
        self.assertEqual(response["segments"][0]["y"], [2.2, 2.1])
        self.assertEqual(response["segments"][0]["global_cycle_start"], 1)
        self.assertEqual(response["segments"][0]["global_cycle_end"], 2)
        self.assertEqual(response["segments"][0]["source_cycle_start"], 2)
        self.assertEqual(response["segments"][0]["source_cycle_end"], 4)
        self.assertEqual(response["segments"][1]["x"], [3, 4, 5])
        self.assertEqual(response["segments"][1]["y"], [1.2, 1.1, 1.0])
        self.assertEqual(response["segments"][1]["global_cycle_start"], 3)
        self.assertEqual(response["segments"][1]["global_cycle_end"], 5)
        self.assertEqual(response["segments"][1]["source_cycle_start"], 1)
        self.assertEqual(response["segments"][1]["source_cycle_end"], 7)
        self.assertEqual(response["segments"][0]["coulombic_efficiency_x"], [1, 2])
        self.assertEqual(response["segments"][0]["coulombic_efficiency_pct"], [101.0, 99.0])
        self.assertEqual(response["segments"][1]["coulombic_efficiency_x"], [3, 4, 5])
        self.assertEqual(response["segments"][1]["coulombic_efficiency_pct"], [100.0, 98.0, 96.0])
        self.assertEqual(parser_calls, [second.name, first.name, second.name, first.name])
        self.assertEqual([call[1] for call in cache_load_calls], ["parser-b", "parser-a", "parser-b", "parser-a"])
        self.assertEqual([segment["x"] for segment in filtered_response["segments"]], [[], [3, 4]])
        self.assertEqual([segment["y"] for segment in filtered_response["segments"]], [[], [1.2, 1.1]])
        self.assertEqual(filtered_response["cycle_count"], 5)
        self.assertEqual([segment["coulombic_efficiency_x"] for segment in filtered_response["segments"]], [[], [3, 4]])

    def test_preview_resolves_sibling_paths_once_and_checks_the_live_target(self):
        from app.services import source_paths

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first, second = root / "first.mpr", root / "second.mpr"
            first.touch()
            second.touch()
            with patch.object(source_paths, "resolved_source_io_path", wraps=source_paths.resolved_source_io_path) as resolve:
                self.assertEqual(source_paths.preview_source_io_path(first), first)
                self.assertEqual(source_paths.preview_source_io_path(second), second)
                self.assertEqual(resolve.call_count, 1)
            other = root / "other"
            other.mkdir()
            (other / second.name).write_bytes(b"different recording")
            with patch.object(source_paths, "_resolved_preview_parent", return_value=other):
                self.assertEqual(source_paths.preview_source_io_path(second), second)

    def test_continued_preview_shares_validated_headers_only_for_the_same_identity_and_mode(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "continued.mpr"
            path.write_bytes(b"preview header reader fixture")
            original = parsing.capture_source_fingerprint(path)
            header = {"raw": {"mpr_read_mode": "permissive"}}
            with patch.object(parsing, "read_header_metadata", return_value={}) as read, patch.object(
                parsing, "metadata_for_read_mode", side_effect=lambda _p, meta, mode: header if mode == "permissive" else meta,
            ) as interpret, patch.object(parsing, "ensure_supported_source_metadata") as validate:
                self.assertEqual(files._continuation_header(path, original, "permissive"), header)
                self.assertEqual(files._continuation_header(path, original, "permissive"), header)
                self.assertEqual(files._continuation_header(path, original, "safe"), {})
                path.write_bytes(b"updated preview header")
                updated = parsing.capture_source_fingerprint(path)
                self.assertEqual(files._continuation_header(path, updated, "permissive"), header)
                self.assertEqual((read.call_count, interpret.call_count, validate.call_count), (3, 3, 4))

    def test_stitched_ranges_reuse_exact_rows_and_only_complete_bundles_filter_locally(self):
        from app.services import continuation_preview

        sources = [dict(source_key=name, filename=name, hash=name, parser_version="parser") for name in ("aa", "bb")]
        frame = pd.DataFrame({
            "record_index": range(12), "cycle": [n for n in range(1, 7) for _ in range(2)],
            "step": [1, 2] * 6, "status": ["CC Chg", "CC DChg"] * 6,
            "voltage_v": [3.8, 3.2] * 6, "current_ma": [1., -1.] * 6,
            "charge_capacity_mah": [1., 0.] * 6, "discharge_capacity_mah": [0., 0.9] * 6,
        })
        with TemporaryDirectory() as tmp, patch.object(cache, "CACHE_DIR", Path(tmp)), patch.object(
            continuation_preview, "prepare_stitched_raw", wraps=continuation_preview.prepare_stitched_raw,
        ) as prepare:
            paths = [cache.raw_path(s["hash"], "parser") for s in sources]
            for path in paths:
                path.parent.mkdir(parents=True)
                frame.to_parquet(path)
            build = files._build_stitched_continuation_preview
            overview = build(sources, quantity="capacity_bundle")
            self.assertTrue(overview["cycle_points_complete"])
            voltage = build(sources, quantity="voltage", cycle_start=8, cycle_end=9)
            self.assertEqual([s["y"] for s in voltage["segments"]], [[], [3.8, 3.2] * 2])
            with patch.object(files, "_CONTINUATION_PREVIEW_MAX_POINTS", 4):
                sampled = build(sources, quantity="capacity_bundle")
                self.assertFalse(sampled.get("cycle_points_complete", False))
                window = build(sources, quantity="capacity_bundle", cycle_start=8, cycle_end=9)
                self.assertEqual(window["segments"][1]["charge_capacity_x"], [8, 9])
            self.assertEqual(prepare.call_count, 1)
            build(sources[::-1], quantity="voltage")
            build(sources[::-1], quantity="voltage", discharge_first=True)
            self.assertEqual(prepare.call_count, 3)
            build(sources, quantity="voltage")
            replacement = paths[1].with_suffix(".replacement")
            frame.assign(voltage_v=2.5).to_parquet(replacement)
            replacement.replace(paths[1])
            rebuilt = build(sources, quantity="voltage", cycle_start=8, cycle_end=9)
            self.assertEqual(rebuilt["segments"][1]["y"], [2.5] * 4)
            self.assertEqual(prepare.call_count, 5)
            paths[1].unlink()
            with self.assertRaises(HTTPException) as missing:
                build(sources, quantity="voltage")
            self.assertEqual(missing.exception.status_code, 409)

    def test_time_window_preserves_uncounted_acquisitions_in_their_recorded_positions(self):
        from app.services.time_capacity_derived import recorded_cycle_window

        cycles = pd.Series([0, 0, 1, 1, None, 0, 2, 2, 0, 3, 3, 0])
        def positions(first, last):
            return cycles.index[recorded_cycle_window(cycles, first, last)].tolist()

        self.assertEqual(positions(1, 2), list(range(8)))
        self.assertEqual(positions(2, 3), list(range(6, 12)))
        self.assertEqual(positions(2, 2), [6, 7])
        self.assertEqual(positions(1, 3), list(range(12)))
        self.assertEqual(positions(4, 5), [])

    def test_continuation_preview_stitched_interpretation_infers_contiguous_file_fragments(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "fragment-a.ndax"
            second = root / "fragment-b.ndax"
            first.write_bytes(b"first stitched fragment")
            second.write_bytes(b"second stitched fragment")
            base_request = _continuation_preview_request([first, second])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="discharge_capacity_mah",
                interpretation="stitched",
            )
            hashes = {
                path.name: parsing.capture_source_fingerprint(path).hash
                for path in (first, second)
            }
            raw_frames = {
                (hashes[first.name], "parser"): pd.DataFrame(
                    {
                        "record_index": [1, 2],
                        "cycle": [1, 1],
                        "step": [1, 1],
                        "status": ["CC DChg", "CC DChg"],
                        "voltage_v": [4.1, 3.9],
                        "discharge_capacity_mah": [0.0, 1.0],
                    }
                ),
                (hashes[second.name], "parser"): pd.DataFrame(
                    {
                        "record_index": [1, 2],
                        "cycle": [1, 1],
                        "step": [1, 1],
                        "status": ["CC DChg", "CC DChg"],
                        "voltage_v": [3.8, 3.7],
                        "discharge_capacity_mah": [0.0, 2.0],
                    }
                ),
            }

            def load_raw(file_hash, parser_version):
                return raw_frames[(file_hash, parser_version)]

            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", return_value=True), \
                patch.object(files.cache, "load_raw", side_effect=load_raw):
                response = files.preview_continuation_sources(request)
                filtered_response = files.preview_continuation_sources(
                    files.ContinuationPreviewRequest(
                        sources=request.sources,
                        proposed_order=request.proposed_order,
                        quantity=request.quantity,
                        interpretation=request.interpretation,
                        cycle_start=2,
                        cycle_end=2,
                    )
                )

        self.assertEqual(response["interpretation"], "stitched")
        self.assertEqual(response["quantity"], "discharge_capacity_mah")
        self.assertEqual(response["cycle_count"], 1)
        # infer_contiguous_cycle_ids assigns one cycle id (1) across the file
        # join, so the aggregated cycle is attributed once, to the segment
        # that holds its first row (segment 0). It carries the whole cycle's
        # discharge capacity (1.0 + 2.0 mAh across the two step deltas), not
        # two independent partial values at the same x.
        self.assertEqual([segment["x"] for segment in response["segments"]], [[1], []])
        self.assertEqual([segment["y"] for segment in response["segments"]], [[3.0], []])
        self.assertEqual([segment["global_cycle_start"] for segment in response["segments"]], [1, 1])
        self.assertEqual([segment["x"] for segment in filtered_response["segments"]], [[], []])
        self.assertEqual([segment["y"] for segment in filtered_response["segments"]], [[], []])
        self.assertEqual(filtered_response["cycle_count"], 1)

    def test_continuation_preview_stitched_interpretation_attributes_boundary_cycle_to_one_segment(self):
        """R11 regression: a cycle that charges in file A and discharges in file B.

        infer_contiguous_cycle_ids deliberately keeps this as one logical
        cycle spanning the join. Before the fix, per-segment aggregation
        split it and calc.per_cycle's fillna(0.0) reported a false 0.0
        discharge point in the charge-only segment. The fix aggregates once
        over the merged chain and attributes the cycle to the segment
        holding its first row, so no segment reports a false 0.0.
        """
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "boundary-a.ndax"
            second = root / "boundary-b.ndax"
            first.write_bytes(b"first boundary fragment")
            second.write_bytes(b"second boundary fragment")
            base_request = _continuation_preview_request([first, second])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="discharge_capacity_mah",
                interpretation="stitched",
            )
            hashes = {
                path.name: parsing.capture_source_fingerprint(path).hash
                for path in (first, second)
            }
            raw_frames = {
                (hashes[first.name], "parser"): pd.DataFrame(
                    {
                        "record_index": [1, 2],
                        "cycle": [1, 1],
                        "step": [1, 1],
                        "status": ["CC Chg", "CC Chg"],
                        "voltage_v": [3.0, 4.0],
                        "charge_capacity_mah": [0.0, 1.5],
                    }
                ),
                (hashes[second.name], "parser"): pd.DataFrame(
                    {
                        "record_index": [1, 2],
                        "cycle": [1, 1],
                        "step": [1, 1],
                        "status": ["CC DChg", "CC DChg"],
                        "voltage_v": [4.0, 3.0],
                        "discharge_capacity_mah": [0.0, 1.5],
                    }
                ),
            }

            def load_raw(file_hash, parser_version):
                return raw_frames[(file_hash, parser_version)]

            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", return_value=True), \
                patch.object(files.cache, "load_raw", side_effect=load_raw):
                response = files.preview_continuation_sources(request)

        self.assertEqual(response["interpretation"], "stitched")
        self.assertEqual(response["quantity"], "discharge_capacity_mah")
        segment_x = [segment["x"] for segment in response["segments"]]
        segment_y = [segment["y"] for segment in response["segments"]]
        # No segment reports a false 0.0 for the boundary-spanning cycle: the
        # charge-only segment (0) carries the single aggregated point and the
        # discharge-only segment (1) reports no point for it at all.
        self.assertEqual(segment_x, [[1], []])
        self.assertEqual(segment_y, [[1.5], []])
        for segment in response["segments"]:
            self.assertNotIn(0.0, segment["y"])

    def test_continuation_preview_supports_voltage_quantity_from_raw_cache(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "voltage-a.ndax"
            second = root / "voltage-b.ndax"
            first.write_bytes(b"first voltage source")
            second.write_bytes(b"second voltage source")
            base_request = _continuation_preview_request([first, second])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="voltage",
                interpretation="source_chain",
            )
            hashes = {
                path.name: parsing.capture_source_fingerprint(path).hash
                for path in (first, second)
            }
            raw_frames = {
                (hashes[first.name], "parser"): pd.DataFrame(
                    {
                        "cycle": [1, 1, 2],
                        "status": ["CC DChg", "CC DChg", "CC DChg"],
                        "total_time_s": [0.0, 10.0, 20.0],
                        "voltage_v": [4.0, 3.8, 3.7],
                    }
                ),
                (hashes[second.name], "parser"): pd.DataFrame(
                    {
                        "cycle": [1, 1],
                        "status": ["CC DChg", "CC DChg"],
                        "total_time_s": [0.0, 5.0],
                        "voltage_v": [3.6, 3.4],
                    }
                ),
            }

            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", side_effect=AssertionError("voltage must not require cycle cache")), \
                patch.object(files.cache, "load_raw", side_effect=lambda file_hash, parser_version: raw_frames[(file_hash, parser_version)]):
                response = files.preview_continuation_sources(request)

        self.assertEqual(response["quantity"], "voltage")
        self.assertEqual(response["label"], "Voltage (V)")
        self.assertEqual(response["x_label"], "Time (s)")
        self.assertEqual(response["segments"][0]["x"], [0.0, 10.0, 20.0])
        self.assertEqual(response["segments"][0]["y"], [4.0, 3.8, 3.7])
        self.assertEqual(response["segments"][1]["x"], [20.0, 25.0])
        self.assertEqual(response["segments"][1]["y"], [3.6, 3.4])
        self.assertEqual(response["segments"][0]["display_x_start"], 0.0)
        self.assertEqual(response["segments"][1]["display_x_end"], 25.0)

    def test_single_source_voltage_preview_reads_only_the_selected_indexed_cycles(self):
        source = {
            "hash": "a" * 64,
            "parser_version": "parser",
            "source_key": "staged-a",
            "filename": "sample.ndax",
        }
        cycle_rows = pd.DataFrame(
            {
                "segment": [0] * 6,
                "source_cycle": [10, 11, 12, 13, 14, 15],
                "cycle": [1, 2, 3, 4, 5, 6],
            }
        )
        selected_raw = pd.DataFrame(
            {
                "record_index": [9, 10, 11, 12],
                "cycle": [14, 14, 15, 15],
                "status": ["CC Chg"] * 4,
                "total_time_s": [40.0, 41.0, 50.0, 51.0],
                "capacity_mah": [10.0, 11.0, 20.0, 21.0],
                "voltage_v": [3.1, 3.2, 3.3, 3.4],
            }
        )
        raw_index = {
            "observed_source_cycles": [10, 11, 12, 13, 14, 15],
            "raw_column_names": list(selected_raw.columns),
            "preview_time_origin_s": 5.0,
        }

        with (
            patch.object(files.stitch, "stitch_cycles", return_value=(cycle_rows, [], [])),
            patch.object(files.cache, "load_raw_layout_index", return_value=raw_index),
            patch.object(files.cache, "load_raw_cycles", return_value=selected_raw) as load_selected,
            patch.object(files.cache, "load_raw", side_effect=AssertionError("indexed preview must not read all raw rows")),
        ):
            response = files._build_continuation_preview(
                [source],
                quantity="voltage",
                cycle_start=5,
                cycle_end=6,
            )

        self.assertEqual(response["cycle_count"], 6)
        self.assertEqual(response["segments"][0]["x"], [35.0, 36.0, 45.0, 46.0])
        self.assertEqual(response["segments"][0]["y"], [3.1, 3.2, 3.3, 3.4])
        self.assertEqual(set(load_selected.call_args.args[2]), {14, 15})

    def test_single_source_capacity_axis_uses_selected_indexed_cycles(self):
        source = {
            "hash": "a" * 64,
            "parser_version": "parser",
            "source_key": "staged-a",
            "filename": "sample.ndax",
        }
        cycle_rows = pd.DataFrame(
            {
                "segment": [0] * 6,
                "source_cycle": [10, 11, 12, 13, 14, 15],
                "cycle": [1, 2, 3, 4, 5, 6],
            }
        )
        selected_raw = pd.DataFrame(
            {
                "record_index": [9, 10, 11, 12],
                "cycle": [14, 14, 15, 15],
                "status": ["CC Chg"] * 4,
                "capacity_mah": [10.0, 11.0, 20.0, 21.0],
                "total_time_s": [40.0, 41.0, 50.0, 51.0],
                "voltage_v": [3.1, 3.2, 3.3, 3.4],
            }
        )
        raw_index = {
            "observed_source_cycles": [10, 11, 12, 13, 14, 15],
            "raw_column_names": list(selected_raw.columns),
            "preview_time_origin_s": 5.0,
        }
        with (
            patch.object(files.stitch, "stitch_cycles", return_value=(cycle_rows, [], [])),
            patch.object(files.cache, "load_raw_layout_index", return_value=raw_index),
            patch.object(files.cache, "load_raw_cycles", return_value=selected_raw) as load_selected,
            patch.object(files.cache, "load_raw", side_effect=AssertionError("indexed preview must not read all raw rows")),
        ):
            response = files._build_continuation_preview(
                [source],
                quantity="voltage",
                voltage_x_axis="capacity",
                cycle_start=5,
                cycle_end=6,
            )

        self.assertEqual(response["cycle_count"], 6)
        self.assertEqual(response["segments"][0]["x"], [10.0, 11.0, 20.0, 21.0])
        self.assertEqual(set(load_selected.call_args.args[2]), {14, 15})

    def test_stitched_voltage_cycle_extent_stays_full_for_a_bounded_window(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stitched-voltage.ndax"
            path.write_bytes(b"stitched voltage source with three cycles")
            base_request = _continuation_preview_request([path])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="voltage",
                interpretation="stitched",
            )
            bounded_request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="voltage",
                interpretation="stitched",
                cycle_start=2,
                cycle_end=2,
            )
            source_hash = parsing.capture_source_fingerprint(path).hash
            raw = pd.DataFrame(
                {
                    "record_index": [1, 2, 3, 4, 5, 6],
                    "cycle": [1, 1, 2, 2, 3, 3],
                    "status": ["CC Chg", "CC DChg", "CC Chg", "CC DChg", "CC Chg", "CC DChg"],
                    "total_time_s": [0, 1, 2, 3, 4, 5],
                    "voltage_v": [3.0, 2.9, 3.1, 2.8, 3.2, 2.7],
                }
            )
            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "load_raw", return_value=raw):
                full = files.preview_continuation_sources(request)
                bounded = files.preview_continuation_sources(bounded_request)

        self.assertEqual(full["cycle_count"], 3)
        self.assertEqual(bounded["cycle_count"], 3)
        self.assertEqual(full["segments"][0]["global_cycle_end"], 3)
        self.assertEqual(bounded["segments"][0]["global_cycle_end"], 3)
        self.assertEqual(len(full["segments"][0]["x"]), 6)
        self.assertEqual(len(bounded["segments"][0]["x"]), 2)

    def test_empty_stitched_voltage_segment_has_no_cycle_numbers_as_time_bounds(self):
        sources = [
            {"hash": "a" * 64, "parser_version": "parser", "source_key": "part-a", "filename": "part-a.ndax"},
            {"hash": "b" * 64, "parser_version": "parser", "source_key": "part-b", "filename": "part-b.ndax"},
        ]
        frames = [
            pd.DataFrame(
                {
                    "record_index": [1, 2],
                    "cycle": [1, 1],
                    "status": ["CC Chg", "CC DChg"],
                    "total_time_s": [0.0, 10.0],
                    "voltage_v": [3.1, 2.9],
                }
            ),
            pd.DataFrame(
                {
                    "record_index": [1, 2],
                    "cycle": [1, 1],
                    "status": ["CC Chg", "CC DChg"],
                    "total_time_s": [0.0, 10.0],
                    "voltage_v": [3.2, 2.8],
                }
            ),
        ]

        with patch.object(files.cache, "load_raw", side_effect=frames):
            response = files._build_stitched_continuation_preview(
                sources,
                quantity="voltage",
                voltage_x_axis="time",
                cycle_start=2,
                cycle_end=2,
            )

        self.assertEqual(response["cycle_count"], 2)
        self.assertEqual(response["segments"][0]["x"], [])
        self.assertIsNone(response["segments"][0]["display_x_start"])
        self.assertIsNone(response["segments"][0]["display_x_end"])
        self.assertEqual(response["segments"][1]["x"], [10.0, 20.0])

    def test_voltage_preview_remains_available_for_metadata_only_raw_source(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "metadata-voltage.ndax"
            path.write_bytes(b"metadata-only raw voltage source")
            base_request = _continuation_preview_request([path])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="voltage",
                interpretation="source_chain",
            )
            raw = pd.DataFrame(
                {
                    "total_time_s": [0.0, 2.0],
                    "voltage_v": [4.2, 4.0],
                }
            )
            metadata = {
                "capabilities": {"canonical_cycling": False, "metadata_only": True},
                "protocol_warnings": ["Canonical cycle interpretation is unavailable."],
            }
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", side_effect=AssertionError("raw voltage must not require cycle cache")), \
                patch.object(files.cache, "load_raw", return_value=raw):
                response = files.preview_continuation_sources(request)

        self.assertEqual(response["quantity"], "voltage")
        self.assertEqual(response["segments"][0]["x"], [0.0, 2.0])
        self.assertEqual(response["segments"][0]["y"], [4.2, 4.0])

    def test_continuation_preview_sampling_is_bounded_and_preserves_segment_boundaries(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "large-a.ndax"
            second = root / "large-b.ndax"
            first.write_bytes(b"large first continuation source")
            second.write_bytes(b"large second continuation source")
            request = _continuation_preview_request(
                [first, second],
                order=[second.name, first.name],
            )
            hashes = {
                path.name: parsing.capture_source_fingerprint(path).hash
                for path in (first, second)
            }
            frames = {
                (hashes[first.name], "parser"): pd.DataFrame(
                    {
                        "cycle": list(range(1, 401)),
                        "discharge_capacity_mah": [float(value) for value in range(1, 401)],
                    }
                ),
                (hashes[second.name], "parser"): pd.DataFrame(
                    {
                        "cycle": list(range(1, 401)),
                        "discharge_capacity_mah": [float(value) for value in range(401, 801)],
                    }
                ),
            }

            def load_cycles(file_hash, parser_version, _calc_version):
                return frames[(file_hash, parser_version)]

            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", return_value=True), \
                patch.object(files.cache, "load_cycles", side_effect=load_cycles):
                response = files.preview_continuation_sources(request)

        self.assertEqual(sum(len(segment["x"]) for segment in response["segments"]), 600)
        self.assertEqual(response["segments"][0]["x"][0], 1)
        self.assertEqual(response["segments"][0]["x"][-1], 400)
        self.assertEqual(response["segments"][1]["x"][0], 401)
        self.assertEqual(response["segments"][1]["x"][-1], 800)

    def test_continuation_preview_fails_closed_when_cache_is_not_ready(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cold.ndax"
            path.write_bytes(b"cold continuation source")
            request = _continuation_preview_request([path])
            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files.cache, "has_cycles", return_value=False), \
                patch.object(files.stitch, "stitch_cycles", side_effect=AssertionError("preview must not stitch a cold cache")):
                with self.assertRaises(files.HTTPException) as raised:
                    files.preview_continuation_sources(request)

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "continuation_preview_unavailable")
        self.assertIn("inspect continuity again", raised.exception.detail["message"])

    def test_stitched_preview_construction_failure_returns_a_bounded_recovery_error(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview-failure.ndax"
            path.write_bytes(b"stitched preview failure source")
            base_request = _continuation_preview_request([path])
            request = files.ContinuationPreviewRequest(
                sources=base_request.sources,
                proposed_order=base_request.proposed_order,
                quantity="voltage",
                interpretation="stitched",
            )
            metadata = {"capabilities": {"canonical_cycling": True}, "raw": {}}
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", return_value="parser"), \
                patch.object(files, "_build_stitched_continuation_preview", side_effect=RuntimeError("mock stitch failure")):
                with self.assertRaises(files.HTTPException) as raised:
                    files.preview_continuation_sources(request)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "continuation_preview_failed")
        self.assertIn("switch off continuous cycles", raised.exception.detail["message"])
        self.assertEqual(len(raised.exception.detail["sources"]), 1)

    def test_continuation_preview_rejects_metadata_only_sources_without_science(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "metadata-only.ndax"
            path.write_bytes(b"metadata-only continuation source")
            request = _continuation_preview_request([path])
            metadata = {
                "capabilities": {"canonical_cycling": False, "metadata_only": True},
                "protocol_warnings": ["Canonical cycling rows are unavailable."],
            }
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", side_effect=AssertionError("metadata-only source must not parse")), \
                patch.object(files.cache, "has_cycles", side_effect=AssertionError("metadata-only source must not query cache")):
                with self.assertRaises(files.HTTPException) as raised:
                    files.preview_continuation_sources(request)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "continuation_preview_unavailable")
        self.assertIn("Canonical cycling", raised.exception.detail["sources"][0]["reason"])

    def test_continuation_preview_classifies_production_biologic_downgrade_as_metadata_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "failed-single-direction.mpr"
            path.write_bytes(b"failed single-direction continuation source")
            request = _continuation_preview_request([path])
            persisted = SimpleNamespace(header_meta={"capabilities": {}})
            parsing.mark_biologic_mpr_cycle_verification_failed(
                persisted,
                detail="declared direction mismatch",
            )
            metadata = persisted.header_meta
            with patch.object(files.import_inspection, "cached_header_metadata", return_value=None), \
                patch.object(files.parsing, "read_header_metadata", return_value=metadata), \
                patch.object(files.parsing, "parser_identity", side_effect=AssertionError("metadata-only source must not parse")), \
                patch.object(files.cache, "has_cycles", side_effect=AssertionError("metadata-only source must not query cache")):
                with self.assertRaises(files.HTTPException) as raised:
                    files.preview_continuation_sources(request)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "continuation_preview_unavailable")
        self.assertEqual(raised.exception.detail["sources"][0]["kind"], "metadata_only")
        self.assertIn("logical-cycle reconstruction contract", raised.exception.detail["sources"][0]["reason"])

    def test_continuation_preview_requires_reinspection_after_source_change(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "changed.ndax"
            path.write_bytes(b"original continuation source")
            request = _continuation_preview_request([path])
            path.write_bytes(b"changed continuation source with a new identity")
            with patch.object(files.import_inspection, "cached_header_metadata", side_effect=AssertionError("changed source must stop before metadata")):
                with self.assertRaises(files.HTTPException) as raised:
                    files.preview_continuation_sources(request)

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "source_changed")
        self.assertIn("inspect it again", raised.exception.detail["message"])

    def test_xlsx_capacity_preview_and_raw_table_use_normal_cache_path(self):
        with TemporaryDirectory() as tmp:
            with patch.object(cache, "CACHE_DIR", Path(tmp) / "cache"):
                path = Path(tmp) / "preview.xlsx"
                _write_importable_neware_workbook(path)
                file_hash = parsing.compute_hash(path)
                cache_dir = cache.raw_path(file_hash, parsing.PARSER_VERSION).parent
                try:
                    preview, error = files.build_capacity_preview(path, file_hash=file_hash)
                    self.assertIsNone(error)
                    self.assertIsNotNone(preview)
                    self.assertEqual(preview["x"], [1, 2])
                    self.assertEqual(preview["quantity"], "discharge_capacity_mah")

                    cache.wait_for_pending(file_hash)
                    raw = files.raw_import_file_data(
                        files.ImportRawDataRequest(
                            staged_name=path.name,
                            source_path=str(path),
                            limit=20,
                        )
                    )
                finally:
                    cache.wait_for_pending(file_hash)
                    if cache_dir.exists():
                        remove_tree(cache_dir, ignore_errors=True)

        self.assertEqual(raw["total_rows"], 8)
        self.assertTrue(
            {
                "record_index",
                "cycle",
                "step",
                "step_index",
                "status",
                "time_s",
                "total_time_s",
                "voltage_v",
                "current_ma",
                "charge_capacity_mah",
                "discharge_capacity_mah",
                "charge_energy_mwh",
                "discharge_energy_mwh",
                "timestamp",
                "power_w",
            }.issubset(raw["columns"])
        )

    def test_xlsx_registration_preserves_one_full_source_header_and_curated_cell_metadata(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "registered.xlsx"
            _write_importable_neware_workbook(path)
            request = files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        cell_name="Excel source",
                        staged_name=path.name,
                        source_path=str(path),
                        filename=path.name,
                    )
                ]
            )
            with patch.object(files, "start_import_cache_jobs", return_value={}):
                result = files._create_imported_cells_impl(request, db)

        source = db.query(SourceFile).one()
        header = source.header_meta or {}
        cell_metadata = db.query(CellMetadata).all()
        self.assertEqual(result["created"][0]["filename"], "registered.xlsx")
        self.assertEqual(source.ext, "xlsx")
        self.assertEqual(source.parse_status, "parsing")
        self.assertTrue(header)
        self.assertEqual(header["Excel.SourceFormat.Value"], "neware_excel")
        self.assertLess(len(cell_metadata), 20)
        self.assertTrue(all(not item.key.startswith("Excel.") for item in cell_metadata))

    def test_structured_xlsx_continuation_uses_the_normal_source_chain_path(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "continuation.xlsx"
            _write_importable_neware_workbook(path)
            with patch.object(
                files.continuations.cache,
                "schedule_build",
                return_value={"status": "scheduled", "error": None},
            ):
                source = files._continuation_staged_source(
                    files.ContinuationInspectSourceRequest(
                        staged_name=path.name,
                        source_path=str(path),
                    ),
                    db,
                    existing_test_id=None,
                    input_order=0,
                )

        self.assertFalse(source["unsupported_extension"])
        self.assertEqual(source["inspection_status"], "pending")
        self.assertEqual(source["filename"], "continuation.xlsx")

    def test_mixed_binary_and_xlsx_continuation_persists_one_ordered_internal_test(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary_path = root / "part-01.ndax"
            excel_path = root / "part-02.xlsx"
            binary_path.write_bytes(b"controlled binary-shaped Neware fixture")
            _write_importable_neware_workbook(excel_path)

            first = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
            second = first + timedelta(minutes=1)
            third = second + timedelta(minutes=1)
            hashes = {
                parsing.compute_hash(binary_path): "binary",
                parsing.compute_hash(excel_path): "excel",
            }
            raw_by_kind = {
                "binary": pd.DataFrame({"timestamp": pd.to_datetime([first, second], utc=True)}),
                "excel": pd.DataFrame({"timestamp": pd.to_datetime([second, third], utc=True)}),
            }
            cycles_by_kind = {
                "binary": pd.DataFrame({"cycle": [1]}),
                "excel": pd.DataFrame({"cycle": [2]}),
            }
            shared_header = {
                "Protocol": "controlled-continuation",
                "Excel.SourceFormat.Value": "neware_excel",
            }

            def metadata_for(path):
                kind = "excel" if Path(path).suffix.casefold() == ".xlsx" else "binary"
                return {
                    "raw": shared_header,
                    "source_format": "Neware Excel" if kind == "excel" else None,
                    "start_time": first.isoformat() if kind == "binary" else second.isoformat(),
                    "device_info": "NEWARE",
                    "channel": "1-1",
                    "barcode": "CELL-1",
                    "remarks": None,
                    "nominal_capacity_mah": 3.0,
                    "active_mass_mg": 10.0,
                }

            request = files.ImportCellsRequest(
                cells=[
                    files.ImportCellDraft(
                        cell_name="Mixed source chain",
                        sources=[
                            files.ImportSourceDraft(
                                staged_name=binary_path.name,
                                source_path=str(binary_path),
                                filename=binary_path.name,
                            ),
                            files.ImportSourceDraft(
                                staged_name=excel_path.name,
                                source_path=str(excel_path),
                                filename=excel_path.name,
                            ),
                        ],
                    )
                ]
            )
            raw_path = SimpleNamespace(is_file=lambda: True)
            with (
                patch.object(files.parsing, "read_header_metadata", side_effect=metadata_for),
                patch.object(files.continuations.cache, "has_cycles", return_value=True),
                patch.object(files.continuations.cache, "raw_path", return_value=raw_path),
                patch.object(
                    files.continuations.cache,
                    "load_raw",
                    side_effect=lambda file_hash, *_: raw_by_kind[hashes[file_hash]],
                ),
                patch.object(
                    files.continuations.cache,
                    "load_cycles",
                    side_effect=lambda file_hash, *_: cycles_by_kind[hashes[file_hash]],
                ),
                patch.object(files, "start_import_cache_jobs", return_value={}),
            ):
                analysis = files._inspect_cell_draft_chain(request.cells[0], db)
                files.continuations.ensure_submittable_chain(analysis)
                result = files._create_imported_cells_impl(request, db)

            cell = db.get(Cell, result["created"][0]["cell_id"])
            tests = db.query(Test).filter(Test.cell_id == cell.id).all()
            self.assertEqual(len(tests), 1)
            links = sorted(tests[0].file_links, key=lambda link: link.position)
            self.assertEqual([link.position for link in links], [0, 1])
            self.assertEqual([link.file.ext for link in links], ["ndax", "xlsx"])
            self.assertEqual([link.file.filename for link in links], [binary_path.name, excel_path.name])

            duplicate_sources = [dict(source) for source in analysis["sources"]]
            duplicate_sources[1]["hash"] = duplicate_sources[0]["hash"]
            blocked = files.continuations.analyze_continuation_chain(
                duplicate_sources,
                staged_keys=[binary_path.name, excel_path.name],
                proposed_staged_order=[binary_path.name, excel_path.name],
            )
            self.assertFalse(blocked["can_submit"])
            self.assertIn("duplicate_hash", {finding["code"] for finding in blocked["findings"]})

    def test_preview_matching_fingerprint_reuses_inspected_hash(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview.ndax"
            path.write_bytes(b"preview")
            stat = path.stat()
            with patch.object(files.parsing, "compute_hash") as compute_hash, patch.object(
                files,
                "build_capacity_preview",
                return_value=({"x": [1], "y": [2.0]}, None),
            ) as build_preview:
                response = files.preview_import_file(
                    files.ImportPreviewRequest(
                        staged_name=path.name,
                        source_path=str(path),
                        expected_hash="a" * 64,
                        expected_size=stat.st_size,
                        expected_mtime_ns=stat.st_mtime_ns,
                    )
                )

        compute_hash.assert_not_called()
        build_preview.assert_called_once_with(
            path.resolve(),
            file_hash="a" * 64,
            expected_size=stat.st_size,
            expected_mtime_ns=stat.st_mtime_ns,
        )
        self.assertEqual(response["verified_hash"], "a" * 64)

    def test_preview_fingerprint_mismatch_rehashes_and_rejects_changed_source(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "changed.ndax"
            path.write_bytes(b"changed")
            stat = path.stat()
            with patch.object(files.parsing, "compute_hash", return_value="b" * 64) as compute_hash:
                with self.assertRaises(Exception) as raised:
                    files.preview_import_file(
                        files.ImportPreviewRequest(
                            staged_name=path.name,
                            source_path=str(path),
                            expected_hash="a" * 64,
                            expected_size=stat.st_size + 1,
                            expected_mtime_ns=stat.st_mtime_ns,
                        )
                    )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "source_changed")
        compute_hash.assert_called_once_with(path.resolve())

    def test_preview_rehashed_matching_source_uses_fresh_verified_hash(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "touched.ndax"
            path.write_bytes(b"touched")
            stat = path.stat()
            with patch.object(files.parsing, "compute_hash", return_value="a" * 64) as compute_hash, patch.object(
                files,
                "build_capacity_preview",
                return_value=(None, None),
            ) as build_preview:
                response = files.preview_import_file(
                    files.ImportPreviewRequest(
                        staged_name=path.name,
                        source_path=str(path),
                        expected_hash="a" * 64,
                        expected_size=stat.st_size + 1,
                        expected_mtime_ns=stat.st_mtime_ns,
                    )
                )

        compute_hash.assert_called_once_with(path.resolve())
        build_preview.assert_called_once_with(
            path.resolve(),
            file_hash="a" * 64,
            expected_size=stat.st_size,
            expected_mtime_ns=stat.st_mtime_ns,
        )
        self.assertEqual(response["verified_hash"], "a" * 64)

    def test_capacity_preview_uses_verified_hash_without_recomputing(self):
        cycles = pd.DataFrame(
            {"cycle": [1], "discharge_capacity_mah": [1.5]},
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cached.ndax"
            path.write_bytes(b"cached")
            with patch.object(files.parsing, "compute_hash") as compute_hash, patch.object(
                files.cache,
                "build_write_behind",
                return_value=cycles,
            ) as build_write_behind:
                preview, error = files.build_capacity_preview(path, file_hash="c" * 64)

        compute_hash.assert_not_called()
        build_write_behind.assert_called_once_with("c" * 64, path)
        self.assertIsNone(error)
        self.assertEqual(preview["x"], [1])

    def test_start_import_cache_jobs_reports_background_handoff(self):
        with patch.object(files.background_jobs, "create_job", return_value=41), patch.object(
            files.threading,
            "Thread",
        ) as thread_cls:
            info = files.start_import_cache_jobs(
                {"a.ndax": 7},
                [{"staged_name": "a.ndax", "hash": "a" * 64, "path": "C:/a.ndax"}],
            )

        self.assertEqual(info, {"queued": True, "count": 1, "job_id": 41, "status": "running"})
        thread_cls.return_value.start.assert_called_once_with()
        self.assertEqual(
            files.start_import_cache_jobs({}, []),
            {"queued": False, "count": 0, "job_id": None, "status": "ready"},
        )

    def test_cache_worker_failure_marks_registered_source_error(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "failing.ndax"
            path.write_bytes(b"registered source")
            fingerprint = parsing.capture_source_fingerprint(path)
            source = SourceFile(
                hash=fingerprint.hash,
                path=str(path),
                filename=path.name,
                size=fingerprint.size,
                ext="ndax",
                observed_size=fingerprint.size,
                observed_mtime_ns=fingerprint.mtime_ns,
                parse_status="parsing",
                capacity_summary_status="pending",
            )
            db.add(source)
            db.commit()
            background_jobs.clear_jobs()
            job_id = background_jobs.create_job(
                kind="import_cache",
                title="Preparing imported cells",
                description="Building cycling caches",
                total=1,
                items=[{"id": "failing.ndax", "label": "failing.ndax"}],
            )
            try:
                db_worker = Mock(wraps=db)
                db_worker.close = Mock()
                with patch.object(files, "SessionLocal", return_value=db_worker), patch.object(
                    files,
                    "build_import_caches_parallel",
                    side_effect=RuntimeError("worker unavailable"),
                ):
                    files.run_import_cache_jobs(
                        {"failing.ndax": source.id},
                        [{
                            "staged_name": "failing.ndax",
                            "hash": source.hash,
                            "path": source.path,
                            "source_fingerprint": {
                                "hash": fingerprint.hash,
                                "size": fingerprint.size,
                                "mtime_ns": fingerprint.mtime_ns,
                            },
                        }],
                        job_id,
                    )
            finally:
                background_jobs.clear_jobs()

            db.refresh(source)
            self.assertEqual(source.parse_status, "error")
            self.assertEqual(source.capacity_summary_status, "error")
            self.assertIn("registration succeeded", source.parse_error)

    def test_cache_worker_outer_failure_discards_result_after_cross_session_replacement(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        copy_schema(engine, Base.metadata)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        db = factory()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "replaced.ndax"
            path.write_bytes(b"original cache source")
            fingerprint = parsing.capture_source_fingerprint(path)
            source = SourceFile(
                hash=fingerprint.hash,
                path=str(path),
                filename=path.name,
                size=fingerprint.size,
                ext="ndax",
                observed_size=fingerprint.size,
                observed_mtime_ns=fingerprint.mtime_ns,
                parse_status="parsing",
                capacity_summary_status="pending",
            )
            db.add(source)
            db.commit()
            job_id = background_jobs.create_job(
                kind="import_cache",
                title="Preparing imported cells",
                description="Building cycling caches",
                total=1,
                items=[{"id": path.name, "label": path.name}],
            )
            cache_job = {
                "staged_name": path.name,
                "hash": fingerprint.hash,
                "path": str(path),
                "source_fingerprint": {
                    "hash": fingerprint.hash,
                    "size": fingerprint.size,
                    "mtime_ns": fingerprint.mtime_ns,
                },
            }

            def fail_after_replacement(*_args, **_kwargs):
                replacement_db = factory()
                replacement = replacement_db.get(SourceFile, source.id)
                replacement.hash = "e" * 64
                replacement.parse_status = "parsed"
                replacement.parse_error = "current replacement"
                replacement.capacity_summary_status = "ready"
                replacement_db.commit()
                replacement_db.close()
                raise RuntimeError("worker unavailable")

            try:
                with patch.object(files, "SessionLocal", factory), patch.object(
                    files,
                    "build_import_caches_parallel",
                    side_effect=fail_after_replacement,
                ):
                    files.run_import_cache_jobs(
                        {path.name: source.id},
                        [cache_job],
                        job_id,
                    )
                current = factory().get(SourceFile, source.id)
                self.assertEqual(current.hash, "e" * 64)
                self.assertEqual(current.parse_status, "parsed")
                self.assertEqual(current.parse_error, "current replacement")
                self.assertEqual(
                    background_jobs.get_job(job_id)["items"][0]["status"],
                    "stale",
                )
            finally:
                background_jobs.clear_jobs()
                db.close()
                engine.dispose()

    def test_header_metadata_prefers_neware_head_remark(self):
        with patch.object(
            parsing,
            "_read_ndax_metadata_flat",
            side_effect=parsing._NdaxXmlFallback,
        ), patch.object(
            parsing.NewareNDA,
            "read_metadata",
            return_value={
                "Step": {
                    "Head_Info": {"Remark": {"Value": "actual-cell-remark"}},
                    "User_Info": {"VAR1": {"User_Remark": "Voltage"}},
                }
            },
        ):
            meta = parsing.read_header_metadata("fake.ndax")

        self.assertEqual(meta["remarks"], "actual-cell-remark")

    def test_header_metadata_extracts_neware_test_information_units(self):
        with patch.object(
            parsing,
            "_read_ndax_metadata_flat",
            side_effect=parsing._NdaxXmlFallback,
        ), patch.object(
            parsing.NewareNDA,
            "read_metadata",
            return_value={
                "Step": {
                    "Head_Info": {
                        "Start_Step": {"Value": "1"},
                        "PN": {"Value": "2026-03-17 14-04-28"},
                        "Creator": {"Value": "CY"},
                        "Remark": {"Value": "NG_20260317_LFP_LP_MoL_530_FM+CY"},
                        "SCQ": {"Value": "333770"},
                        "MultCap": {"Value": "185040"},
                    },
                    "Step_Info": {
                        "Step1": {
                            "Record": {"Main": {"Time": {"Value": "1000"}}},
                            "Protect": {
                                "Main": {
                                    "Volt": {
                                        "Upper": {"Value": "38500"},
                                        "Lower": {"Value": "27500"},
                                    }
                                }
                            },
                        }
                    },
                }
            },
        ):
            meta = parsing.read_header_metadata("fake.ndax")

        self.assertEqual(meta["start_step_id"], "1")
        self.assertEqual(meta["part_number"], "2026-03-17 14-04-28")
        self.assertEqual(meta["builder"], "CY")
        self.assertAlmostEqual(meta["active_mass_mg"], 333.77, places=6)
        self.assertAlmostEqual(meta["active_material_mg"], 333.77, places=6)
        self.assertAlmostEqual(meta["nominal_capacity_mah"], 51.4, places=6)
        self.assertAlmostEqual(meta["voltage_upper_v"], 3.85, places=6)
        self.assertAlmostEqual(meta["voltage_lower_v"], 2.75, places=6)
        self.assertAlmostEqual(meta["record_interval_s"], 1.0, places=6)

    def test_metadata_preview_includes_normalized_capacity_fields(self):
        preview = files._metadata_preview(
            {
                "active_mass_mg": 333.77,
                "nominal_capacity_mah": 51.4,
                "builder": "CY",
                "part_number": "P-1",
                "voltage_upper_v": 3.85,
                "voltage_lower_v": 2.75,
            }
        )

        self.assertEqual(preview["active_material_mg"], "333.77")
        self.assertEqual(preview["nominal_capacity_mah"], "51.4")
        self.assertEqual(preview["builder"], "CY")
        self.assertEqual(preview["part_number"], "P-1")

    def test_staged_metadata_previews_bound_scalar_and_total_payload_size(self):
        huge = "header-value " * 20_000
        preview = files._metadata_preview({"remarks": huge, "builder": huge})
        raw_preview = files._raw_metadata_preview(
            {"comment": huge, "nested": {"ignored": huge}}
        )

        self.assertLessEqual(
            len(json.dumps(preview, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            files._STAGED_PREVIEW_MAX_BYTES,
        )
        self.assertLessEqual(
            len(json.dumps(raw_preview, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            files._STAGED_PREVIEW_MAX_BYTES,
        )
        self.assertLessEqual(len(preview["remarks"]), files._STAGED_PREVIEW_MAX_VALUE_CHARS)
        self.assertLessEqual(len(raw_preview["comment"]), files._STAGED_PREVIEW_MAX_VALUE_CHARS)

    def test_imported_cell_metadata_excludes_the_raw_header(self):
        """The raw header belongs to SourceFile.header_meta, not to the Cell.

        Expanding it here produced ~977 CellMetadata rows per Cell inside the
        relational write transaction, which is what delayed Cell visibility for
        a large import. The curated summary and user entries stay.
        """
        meta = {
            "active_mass_mg": 333.77,
            "builder": "CY",
            "raw": {
                "Step.Head_Info.Creator.Value": "CY",
                "Step.User_Info.Custom.Field": "all metadata survives",
            },
        }
        metadata = files.cell_metadata_from_header(meta, {"operator_note": "checked"})

        self.assertEqual(metadata["active_material_mg"], "333.77")
        self.assertEqual(metadata["builder"], "CY")
        self.assertEqual(metadata["operator_note"], "checked")
        self.assertEqual([key for key in metadata if key.startswith("raw.")], [])

    def test_raw_table_from_frame_returns_json_safe_page(self):
        raw = pd.DataFrame(
            {
                "record_index": [1, 2, 3],
                "voltage_v": [3.1, None, 3.3],
                "timestamp": pd.to_datetime(
                    ["2026-01-01 00:00:00", "2026-01-01 00:00:01", "2026-01-01 00:00:02"]
                ),
            }
        )

        table = files.raw_table_from_frame(raw, offset=1, limit=2)

        self.assertEqual(table["columns"], ["record_index", "voltage_v", "timestamp"])
        self.assertEqual(table["total_rows"], 3)
        self.assertEqual(table["offset"], 1)
        self.assertEqual(table["limit"], 2)
        self.assertEqual(
            table["rows"],
            [
                {"record_index": 2, "voltage_v": None, "timestamp": "2026-01-01T00:00:01"},
                {"record_index": 3, "voltage_v": 3.3, "timestamp": "2026-01-01T00:00:02"},
            ],
        )

    def test_import_match_finds_exact_hash_duplicate(self):
        class FakeDb:
            def __init__(self):
                cell = Cell(id=10, name="Cell A")
                test = Test(id=20, name="Imported file", cell=cell)
                sf = SourceFile(
                    id=30,
                    hash="abc123",
                    path="C:/data/cell_a.ndax",
                    filename="cell_a.ndax",
                    size=100,
                    ext="ndax",
                    location_status="online",
                    parse_status="parsed",
                )
                sf.test_link = TestFile(test=test, file=sf)
                self.rows = [sf]

            def query(self, model):
                return FakeQuery(self.rows)

        duplicate = files.import_match_info(
            FakeDb(),
            file_hash="abc123",
            filename="cell_a_copy.ndax",
            meta={},
        )

        self.assertEqual(duplicate["kind"], "exact_duplicate")
        self.assertEqual(duplicate["cell_name"], "Cell A")
        self.assertEqual(duplicate["source_file_id"], 30)

    def test_import_match_finds_possible_update_from_soft_identity(self):
        class FakeDb:
            def __init__(self):
                sf = SourceFile(
                    id=31,
                    hash="oldhash",
                    path="C:/data/cycling.ndax",
                    filename="cycling.ndax",
                    size=100,
                    ext="ndax",
                    barcode="B-7",
                    channel="1-2",
                    start_time="2026-01-01 10:00:00",
                    location_status="online",
                    parse_status="parsed",
                )
                self.rows = [sf]

            def query(self, model):
                return FakeQuery(self.rows)

        match = files.import_match_info(
            FakeDb(),
            file_hash="newhash",
            filename="cycling.ndax",
            meta={"barcode": "B-7", "channel": "1-2", "start_time": "2026-01-01 10:00:00"},
        )

        self.assertEqual(match["kind"], "possible_update")
        self.assertEqual(match["source_file_id"], 31)
        self.assertIn("filename", match["matched_on"])
        self.assertIn("barcode", match["matched_on"])

    def test_source_file_needs_cache_when_unparsed_or_counts_missing(self):
        unparsed = SourceFile(parse_status="unparsed", parser_version=None, cycle_count=None)
        parsed_missing_counts = SourceFile(
            parse_status="parsed",
            parser_version=parsing.PARSER_VERSION,
            cycle_count=None,
        )
        parsed_ready = SourceFile(
            hash="hash-with-cache",
            parse_status="parsed",
            parser_version=parsing.PARSER_VERSION,
            row_count=100,
            cycle_count=10,
        )

        original = library.cache.has_cycles
        library.cache.has_cycles = lambda *args: True
        try:
            self.assertTrue(library.source_file_needs_cache(unparsed))
            self.assertTrue(library.source_file_needs_cache(parsed_missing_counts))
            self.assertFalse(library.source_file_needs_cache(parsed_ready))
        finally:
            library.cache.has_cycles = original

    def test_import_replicate_plan_files_groups_and_unassigned_cells(self):
        cells = [
            files.ImportCellDraft(staged_name="a.ndax", filename="a.ndax", cell_name="A"),
            files.ImportCellDraft(staged_name="b.ndax", filename="b.ndax", cell_name="B"),
            files.ImportCellDraft(staged_name="c.ndax", filename="c.ndax", cell_name="C"),
        ]
        groups = [
            files.ImportReplicateGroupDraft(
                name="Replicate A",
                staged_names=["a.ndax", "b.ndax"],
            )
        ]

        plan = files.import_replicate_plan(cells, groups)

        self.assertEqual(plan["groups"][0]["name"], "Replicate A")
        self.assertEqual(plan["groups"][0]["staged_names"], ["a.ndax", "b.ndax"])
        self.assertEqual(plan["unassigned_staged_names"], ["c.ndax"])

    def test_import_replicate_plan_rejects_single_cell_group(self):
        cells = [files.ImportCellDraft(staged_name="a.ndax", filename="a.ndax", cell_name="A")]
        groups = [files.ImportReplicateGroupDraft(name="Too small", staged_names=["a.ndax"])]

        with self.assertRaises(files.ImportPlanError):
            files.import_replicate_plan(cells, groups)

    def test_parallel_cache_builder_uses_multiple_workers_for_multiple_files(self):
        class FakeExecutor:
            calls = []

            def __init__(self, max_workers=None):
                self.max_workers = max_workers
                FakeExecutor.calls.append(("init", max_workers))

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def submit(self, fn, job):
                FakeExecutor.calls.append(("submit", job["staged_name"]))
                future = Future()
                future.set_result(
                    {
                        "staged_name": job["staged_name"],
                        "hash": job["hash"],
                        "rows": 10,
                        "cycles": 2,
                        "parser_version": "parser-test",
                        "calc_version": "calc-test",
                    }
                )
                return future

        jobs = [
            {"staged_name": f"file-{index}.ndax", "hash": f"hash-{index}", "path": f"C:/data/{index}.ndax"}
            for index in range(26)
        ]

        reported = []
        with patch.object(files.os, "cpu_count", return_value=8):
            results = files.build_import_caches_parallel(
                jobs,
                executor_cls=FakeExecutor,
                max_workers=8,
                progress_callback=lambda job, result: reported.append(
                    (job["staged_name"], result["staged_name"])
                ),
            )

        self.assertEqual(FakeExecutor.calls[0], ("init", 4))
        self.assertEqual(FakeExecutor.calls[1:], [("submit", f"file-{index}.ndax") for index in range(26)])
        self.assertEqual(results["file-0.ndax"]["rows"], 10)
        self.assertEqual(results["file-25.ndax"]["parser_version"], "parser-test")
        self.assertEqual(
            sorted(reported),
            sorted(
                (f"file-{index}.ndax", f"file-{index}.ndax")
                for index in range(26)
            ),
        )

    def test_import_cache_worker_count_uses_serial_threshold(self):
        with patch.object(files.os, "cpu_count", return_value=8):
            self.assertEqual(files.import_cache_worker_count(25, max_workers=8), 1)
            self.assertEqual(files.import_cache_worker_count(26, max_workers=8), 4)

    def test_create_imported_cells_starts_cache_jobs_after_committing_import(self):
        db = self.make_session()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "large.ndax"
            path.write_bytes(b"fake-import-test-content")
            # Windows TEMP may use an 8.3 alias. Registration resolves source
            # paths; capture that identity before temporary-folder cleanup.
            expected_recent_folder = str(path.parent.resolve())
            started = []
            original_start = files.start_import_cache_jobs
            original_hash = parsing.compute_hash
            original_meta = parsing.read_header_metadata
            original_inspect = files._inspect_cell_draft_chain
            def capture_cache_jobs(file_ids, jobs):
                started.append((file_ids, jobs))
                return {"queued": True, "count": len(jobs), "job_id": 99, "status": "running"}

            files.start_import_cache_jobs = capture_cache_jobs
            files._inspect_cell_draft_chain = Mock(
                side_effect=AssertionError("separate-cell import must not inspect continuation timing")
            )
            parsing.compute_hash = lambda _path: "import-test-hash"
            parsing.read_header_metadata = lambda _path: {"builder": "test"}
            try:
                result = files._create_imported_cells_impl(
                    files.ImportCellsRequest(
                        cells=[
                            files.ImportCellDraft(
                                staged_name="large.ndax",
                                source_path=str(path),
                                filename=path.name,
                                cell_name="Async import cell",
                                test_name="Imported file",
                                active_mass_mg_override=25,
                                nominal_capacity_mah_override=4.25,
                                electrode_area_cm2_override=1.539,
                                active_material_preset_id="lfp-reference",
                                active_material_name="LFP",
                                active_material_specific_capacity_mah_g=170,
                                electrode_area_preset_id="coin-14mm",
                                electrode_area_preset_name="14 mm circular electrode",
                            )
                        ]
                    ),
                    db=db,
                )
                files._inspect_cell_draft_chain.assert_not_called()
            finally:
                files.start_import_cache_jobs = original_start
                files._inspect_cell_draft_chain = original_inspect
                parsing.compute_hash = original_hash
                parsing.read_header_metadata = original_meta

        self.assertEqual(result["created"][0]["cell_name"], "Async import cell")
        self.assertEqual(files._path_setting(db, files.IMPORT_RECENT_FOLDERS_KEY), [expected_recent_folder])
        self.assertTrue(result["parsing_started"])
        self.assertEqual(
            result["cache_jobs"],
            {"queued": True, "count": 1, "job_id": 99, "status": "running"},
        )
        self.assertEqual(len(started), 1)
        imported_cell = db.get(Cell, result["created"][0]["cell_id"])
        self.assertIsNotNone(imported_cell)
        self.assertEqual(len(imported_cell.tests), 1)
        self.assertEqual(imported_cell.tests[0].name, "Imported file")
        source_file = db.query(SourceFile).filter(SourceFile.filename == path.name).one()
        self.assertEqual(source_file.parse_status, "parsing")
        self.assertEqual(started[0][0], {"large.ndax": source_file.id})
        metadata = {
            row.key: row.value
            for row in db.query(CellMetadata)
            .filter(CellMetadata.cell_id == result["created"][0]["cell_id"])
            .all()
        }
        self.assertEqual(metadata["override.active_material_name"], "LFP")
        self.assertEqual(
            metadata["override.active_material_specific_capacity_mah_g"],
            "170.0",
        )
        self.assertEqual(
            metadata["override.electrode_area_preset_name"],
            "14 mm circular electrode",
        )

    def test_cache_job_reaches_a_terminal_state_even_if_its_handler_fails(self):
        """A job left 'running' is counted by the UI forever.

        The failure handler does its own database work, so it can raise a second
        time on an already-broken session. When that happened the thread died
        silently and a large import stayed frozen at a partial count.
        """
        background_jobs.clear_jobs()
        job_id = background_jobs.create_job(
            kind="import_cache",
            title="Preparing imported cells",
            description="test",
            total=1,
            items=[{"id": "a.ndax", "label": "a.ndax"}],
        )
        broken = Mock()
        broken.query.side_effect = RuntimeError("session unusable")
        broken.get.side_effect = RuntimeError("session unusable")
        broken.commit.side_effect = RuntimeError("session unusable")
        broken.rollback.side_effect = RuntimeError("session unusable")

        with patch.object(files, "SessionLocal", return_value=broken), \
            patch.object(
                files,
                "build_import_caches_parallel",
                side_effect=RuntimeError("worker pool died"),
            ):
            # Must not raise: the thread has no caller to handle it.
            files.run_import_cache_jobs({"a.ndax": 1}, [{"staged_name": "a.ndax", "hash": "a" * 64, "path": "a"}], job_id)

        self.assertEqual(background_jobs.get_job(job_id)["status"], "failed")
        background_jobs.clear_jobs()

    def test_cache_job_stops_when_every_imported_cell_was_deleted(self):
        """Deleting the Cells mid-import must stop the work, not carry on
        building caches only to delete each one it just wrote."""
        background_jobs.clear_jobs()
        db = self.make_session()
        jobs = [
            {"staged_name": f"f{index}.ndax", "hash": f"{index:064d}", "path": f"f{index}.ndax"}
            for index in range(5)
        ]
        job_id = background_jobs.create_job(
            kind="import_cache",
            title="Preparing imported cells",
            description="test",
            total=len(jobs),
            items=[{"id": job["staged_name"], "label": job["staged_name"]} for job in jobs],
        )
        built = []

        def fake_parallel(cache_jobs, progress_callback=None, should_continue=None, **kwargs):
            results = {}
            for job in cache_jobs:
                built.append(job["staged_name"])
                result = {"staged_name": job["staged_name"], "ok": True,
                          "parser_version": "1", "rows": 1, "cycles": 1}
                results[job["staged_name"]] = result
                if progress_callback:
                    progress_callback(job, result)
                if should_continue is not None and not should_continue():
                    break
            return results

        # No SourceFile rows exist, so the very first result proves the import
        # was deleted and the run must abandon the rest.
        with patch.object(files, "SessionLocal", return_value=db), \
            patch.object(files, "build_import_caches_parallel", side_effect=fake_parallel), \
            patch.object(files.cache, "remove_hash_cache", return_value=0):
            files.run_import_cache_jobs(
                {job["staged_name"]: index + 1 for index, job in enumerate(jobs)},
                jobs,
                job_id,
            )

        self.assertEqual(built, ["f0.ndax"])
        job = background_jobs.get_job(job_id)
        self.assertEqual(job["status"], "completed")
        self.assertIn("deleted", job["description"])
        self.assertEqual(job["items"][0]["status"], "missing")
        self.assertIn("source record is gone", job["items"][0]["detail"])
        self.assertEqual(job["counters"].get("missing"), 1)
        self.assertNotIn("stale", job["counters"])
        background_jobs.clear_jobs()

    def test_registration_stores_the_raw_header_only_on_the_source_file(self):
        """The header is one JSON document per source, not N CellMetadata rows.

        Expanding a ~977-field header into relational rows put ~993k inserts
        inside the Stage B write transaction, which is what kept imported Cells
        invisible until an entire large batch finished.
        """
        db = self.make_session()
        raw_header = {f"Step.Head_Info.Field_{n:04d}": f"value-{n}" for n in range(120)}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "header.ndax"
            path.write_bytes(b"fake-import-test-content")
            original_start = files.start_import_cache_jobs
            original_hash = parsing.compute_hash
            original_meta = parsing.read_header_metadata
            files.start_import_cache_jobs = lambda *_: {"queued": False, "count": 0}
            parsing.compute_hash = lambda _path: "header-test-hash"
            parsing.read_header_metadata = lambda _path: {
                "builder": "CY",
                "active_mass_mg": 12.5,
                "raw": raw_header,
            }
            try:
                result = files._create_imported_cells_impl(
                    files.ImportCellsRequest(
                        cells=[
                            files.ImportCellDraft(
                                staged_name="header.ndax",
                                source_path=str(path),
                                filename=path.name,
                                cell_name="Header ownership cell",
                                test_name="Imported file",
                                metadata={"operator_note": "checked"},
                            )
                        ]
                    ),
                    db=db,
                )
            finally:
                files.start_import_cache_jobs = original_start
                parsing.compute_hash = original_hash
                parsing.read_header_metadata = original_meta

        cell_id = result["created"][0]["cell_id"]
        metadata = {
            row.key: row.value
            for row in db.query(CellMetadata).filter(CellMetadata.cell_id == cell_id).all()
        }
        self.assertEqual([key for key in metadata if key.startswith("raw.")], [])
        # The curated summary and the user's own entry are Cell-level and stay.
        self.assertEqual(metadata["builder"], "CY")
        self.assertEqual(metadata["operator_note"], "checked")
        self.assertLess(len(metadata), 30)

        source_file = db.query(SourceFile).filter(SourceFile.filename == path.name).one()
        self.assertEqual(source_file.header_meta, raw_header)

    def test_cell_source_header_endpoint_serves_the_stored_header(self):
        db = self.make_session()
        cell = Cell(name="Header endpoint cell")
        source = SourceFile(
            hash="header-endpoint-hash",
            path="C:/data/header.ndax",
            filename="header.ndax",
            size=10,
            ext="ndax",
            header_meta={"Step.Head_Info.Creator.Value": "CY"},
        )
        test = Test(cell=cell, name="Imported file")
        test.file_links = [TestFile(file=source, position=0)]
        db.add(cell)
        db.flush()

        payload = library.get_cell_source_header(cell.id, source.id, db=db)
        self.assertEqual(payload["header"], {"Step.Head_Info.Creator.Value": "CY"})
        self.assertEqual(payload["filename"], "header.ndax")

        with self.assertRaises(HTTPException) as unknown_source:
            library.get_cell_source_header(cell.id, source.id + 999, db=db)
        self.assertEqual(unknown_source.exception.status_code, 404)

        with self.assertRaises(HTTPException) as unknown_cell:
            library.get_cell_source_header(cell.id + 999, source.id, db=db)
        self.assertEqual(unknown_cell.exception.status_code, 404)

    def test_cell_source_header_endpoint_is_empty_for_sources_without_a_header(self):
        """Sources registered before header capture are empty, not an error."""
        db = self.make_session()
        cell = Cell(name="Headerless cell")
        source = SourceFile(
            hash="headerless-hash",
            path="C:/data/old.ndax",
            filename="old.ndax",
            size=10,
            ext="ndax",
            header_meta=None,
        )
        test = Test(cell=cell, name="Imported file")
        test.file_links = [TestFile(file=source, position=0)]
        db.add(cell)
        db.flush()

        self.assertEqual(library.get_cell_source_header(cell.id, source.id, db=db)["header"], {})

    def test_cell_dict_reports_parsing_sources(self):
        db = self.make_session()
        cell = Cell(name="Parsing cell")
        source = SourceFile(
            hash="hash-parsing",
            path="C:/data/parsing.ndax",
            filename="parsing.ndax",
            size=10,
            ext="ndax",
            location_status="online",
            parse_status="parsing",
        )
        test = Test(cell=cell, name="Imported file")
        test.file_links = [TestFile(file=source, position=0)]
        db.add(cell)
        db.flush()

        payload = library.cell_dict(db, cell)

        self.assertTrue(payload["has_parsing"])


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.predicates = []

    def filter(self, predicate):
        self.predicates.append(predicate)
        return self

    def first(self):
        if not self.predicates:
            return self.rows[0] if self.rows else None
        for row in self.rows:
            if all(predicate(row) for predicate in self.predicates):
                return row
        return None

    def all(self):
        return list(self.rows)


if __name__ == "__main__":
    unittest.main()
